"""Read-only checks for import-path and installed-distribution conflicts."""

from __future__ import annotations

import os
import re
import sys
import sysconfig
from collections import defaultdict
from collections.abc import Mapping
from importlib import machinery, metadata
from itertools import islice
from pathlib import Path
from typing import Any

from ._registry import INTEGRATIONS, IntegrationSpec

_MAX_DISTRIBUTIONS = 20_000
_MAX_SYS_PATH_ENTRIES = 512
_MAX_DIRECTORY_ENTRIES = 100_000
_MAX_FINDINGS = 2_000
_MAX_PATHS_PER_MODULE = 10
_NAME_PATTERN = re.compile(r"[A-Za-z0-9]+(?:[-_.]+[A-Za-z0-9]+)*\Z")


def _canonical_distribution_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _path_text(path: Path) -> str:
    try:
        value = os.path.abspath(os.fspath(path))
    except (OSError, ValueError):
        value = os.fspath(path)
    return "".join(char for char in value if char.isprintable())[:2_000]


def _distribution_conflicts() -> tuple[list[dict[str, Any]], int, bool]:
    groups: dict[str, dict[str, Any]] = {}
    malformed = 0
    truncated = False
    try:
        distributions = metadata.distributions()
        for position, distribution in enumerate(islice(distributions, _MAX_DISTRIBUTIONS + 1)):
            if position == _MAX_DISTRIBUTIONS:
                truncated = True
                break
            try:
                name = distribution.metadata["Name"]
                version = distribution.version
            except Exception:
                malformed += 1
                continue
            if (
                not isinstance(name, str)
                or not name.strip()
                or len(name) > 200
                or _NAME_PATTERN.fullmatch(name) is None
                or not isinstance(version, str)
                or not version.strip()
                or len(version) > 200
                or not version.isprintable()
                or any(char.isspace() for char in version)
            ):
                malformed += 1
                continue
            key = _canonical_distribution_name(name)
            group = groups.setdefault(key, {"names": set(), "versions": set(), "records": 0})
            group["names"].add(name)
            group["versions"].add(version)
            group["records"] += 1
    except Exception:
        malformed += 1

    conflicts = [
        {
            "kind": "duplicate-distribution-metadata",
            "severity": "warning" if len(group["versions"]) > 1 else "info",
            "distribution": name,
            "metadata_names": sorted(group["names"], key=str.casefold),
            "versions": sorted(group["versions"]),
            "metadata_records": group["records"],
            "note": (
                "Multiple versions share a normalized distribution name; installed files may "
                "be ambiguous."
                if len(group["versions"]) > 1
                else "Multiple metadata records have the same version, as can occur with an "
                "editable install."
            ),
        }
        for name, group in sorted(groups.items())
        if group["records"] > 1
    ]
    return conflicts, malformed, truncated


def _stdlib_roots() -> tuple[str, ...]:
    try:
        paths = sysconfig.get_paths()
    except (OSError, TypeError, ValueError):
        return ()
    roots: list[str] = []
    for candidate in (paths.get("stdlib"), paths.get("platstdlib")):
        if not isinstance(candidate, str):
            continue
        normalized = os.path.normcase(os.path.abspath(candidate))
        roots.append(normalized)
    try:
        shared_library = sysconfig.get_config_var("DESTSHARED")
    except (OSError, TypeError, ValueError):
        shared_library = None
    if isinstance(shared_library, str) and shared_library:
        roots.append(os.path.normcase(os.path.abspath(shared_library)))
    if os.name == "nt":
        roots.append(os.path.normcase(os.path.abspath(os.path.join(sys.base_prefix, "DLLs"))))
    return tuple(dict.fromkeys(roots))


def _is_within(path: str, root: str | None) -> bool:
    if not isinstance(root, str) or not root:
        return False
    try:
        path_abs = os.path.normcase(os.path.abspath(path))
        root_abs = os.path.normcase(os.path.abspath(root))
        return os.path.commonpath((path_abs, root_abs)) == root_abs
    except (OSError, ValueError):
        return False


def _is_stdlib_path(path: str, stdlib_roots: tuple[str, ...]) -> bool:
    if not any(_is_within(path, root) for root in stdlib_roots):
        return False
    try:
        site_paths = sysconfig.get_paths()
    except (OSError, TypeError, ValueError):
        return True
    return not any(
        _is_within(path, site_root)
        for site_root in (site_paths.get("purelib"), site_paths.get("platlib"))
    )


def _module_candidates(
    module_roots: set[str],
) -> tuple[dict[str, list[dict[str, Any]]], int, int, bool]:
    candidates: dict[str, list[dict[str, Any]]] = {name: [] for name in module_roots}
    path_errors = 0
    unsupported_path_entries = 0
    truncated = False
    suffixes = tuple(dict.fromkeys(machinery.all_suffixes()))
    entry_names = {name + suffix: name for name in module_roots for suffix in suffixes}
    entry_names.update({name: name for name in module_roots})
    search_path = tuple(sys.path)
    if len(search_path) > _MAX_SYS_PATH_ENTRIES:
        truncated = True
        search_path = search_path[:_MAX_SYS_PATH_ENTRIES]

    for path_index, raw_entry in enumerate(search_path):
        if not isinstance(raw_entry, str):
            path_errors += 1
            continue
        try:
            base = Path(raw_entry or os.getcwd())
            if not base.exists():
                continue
            if not base.is_dir():
                unsupported_path_entries += 1
                continue
            with os.scandir(base) as iterator:
                for entry_index, entry in enumerate(iterator):
                    if entry_index >= _MAX_DIRECTORY_ENTRIES:
                        truncated = True
                        break
                    module_name = entry_names.get(entry.name)
                    if module_name is None:
                        continue
                    paths = candidates[module_name]
                    if len(paths) >= _MAX_PATHS_PER_MODULE:
                        truncated = True
                        continue
                    try:
                        if entry.name == module_name:
                            if not entry.is_dir(follow_symlinks=True):
                                continue
                            package_kind = "package"
                            try:
                                with os.scandir(entry.path) as children:
                                    has_initializer = any(
                                        child.is_file(follow_symlinks=True)
                                        and any(
                                            child.name == "__init__" + suffix
                                            for suffix in suffixes
                                        )
                                        for child in islice(children, _MAX_DIRECTORY_ENTRIES)
                                    )
                            except OSError:
                                path_errors += 1
                                continue
                            if not has_initializer:
                                package_kind = "namespace-package"
                            candidate_path = Path(entry.path)
                        else:
                            if not entry.is_file(follow_symlinks=True):
                                continue
                            package_kind = "module"
                            candidate_path = Path(entry.path)
                    except OSError:
                        path_errors += 1
                        continue
                    paths.append(
                        {
                            "path": _path_text(candidate_path),
                            "sys_path_index": path_index,
                            "kind": package_kind,
                        }
                    )
        except OSError:
            path_errors += 1

    for paths in candidates.values():
        paths.sort(key=lambda record: (record["sys_path_index"], record["path"].casefold()))
    return candidates, path_errors, unsupported_path_entries, truncated


def _module_owners() -> tuple[dict[str, set[str]], bool]:
    try:
        raw = metadata.packages_distributions()
    except Exception:
        return {}, False
    if not isinstance(raw, Mapping):
        return {}, False
    owners: dict[str, set[str]] = {}
    for module_name, distributions in raw.items():
        if (
            not isinstance(module_name, str)
            or not module_name
            or not isinstance(distributions, list)
        ):
            continue
        normalized = {
            _canonical_distribution_name(name)
            for name in distributions
            if isinstance(name, str) and _NAME_PATTERN.fullmatch(name)
        }
        if normalized:
            owners[module_name.casefold()] = normalized
    return owners, True


def conflicts_report() -> dict[str, Any]:
    """Inspect import-path candidates and installed distribution metadata offline.

    No AnshPy integration module or custom import finder is invoked. The path
    scan checks directories on ``sys.path``; non-directory import mechanisms
    and custom ``sys.meta_path`` finders are reported as a coverage limit.
    """
    specs = tuple(INTEGRATIONS.values())
    aliases_by_root: dict[str, list[IntegrationSpec]] = defaultdict(list)
    for spec in specs:
        aliases_by_root[spec.module_name.split(".", maxsplit=1)[0]].append(spec)

    candidates, path_errors, unsupported_paths, path_truncated = _module_candidates(
        set(aliases_by_root)
    )
    owners, owners_available = _module_owners()
    stdlib_roots = _stdlib_roots()
    findings, metadata_errors, metadata_truncated = _distribution_conflicts()

    for module_root, records in sorted(aliases_by_root.items()):
        module_candidates = candidates.get(module_root, [])
        if not module_candidates:
            continue
        expected_distributions = {
            _canonical_distribution_name(spec.distribution_name)
            for spec in records
            if spec.distribution_name is not None
        }
        standard_library = all(spec.distribution_name is None for spec in records)
        actual_owners = owners.get(module_root.casefold(), set())
        if standard_library:
            outside_stdlib = [
                candidate
                for candidate in module_candidates
                if not _is_stdlib_path(candidate["path"], stdlib_roots)
            ]
            if outside_stdlib:
                findings.append(
                    {
                        "kind": "possible-stdlib-shadowing",
                        "severity": "warning",
                        "module": module_root,
                        "aliases": sorted(spec.alias for spec in records),
                        "candidates": outside_stdlib[:_MAX_PATHS_PER_MODULE],
                        "note": (
                            "A filesystem module with this standard-library name is on sys.path "
                            "outside the standard-library directories."
                        ),
                    }
                )
            continue

        if expected_distributions and actual_owners and not expected_distributions.intersection(
            actual_owners
        ):
            findings.append(
                {
                    "kind": "import-owner-mismatch",
                    "severity": "warning",
                    "module": module_root,
                    "aliases": sorted(spec.alias for spec in records),
                    "expected_distributions": sorted(expected_distributions),
                    "metadata_owners": sorted(actual_owners),
                    "candidates": module_candidates[:_MAX_PATHS_PER_MODULE],
                    "note": (
                        "Installed package metadata associates this import name with different "
                        "distribution names than the AnshPy catalog mapping."
                    ),
                }
            )
        elif expected_distributions and not actual_owners and owners_available:
            first_path = module_candidates[0]["path"]
            if not _is_stdlib_path(first_path, stdlib_roots):
                findings.append(
                    {
                        "kind": "unattributed-import-path",
                        "severity": "info",
                        "module": module_root,
                        "aliases": sorted(spec.alias for spec in records),
                        "expected_distributions": sorted(expected_distributions),
                        "candidate": module_candidates[0],
                        "note": (
                            "No installed top-level package metadata identified this import path; "
                            "editable installs and namespace packages can be omitted here."
                        ),
                    }
                )

    findings.sort(
        key=lambda item: (
            item["severity"],
            item["kind"],
            item.get("module", item.get("distribution", "")),
        )
    )
    omitted_findings = max(0, len(findings) - _MAX_FINDINGS)
    findings = findings[:_MAX_FINDINGS]
    custom_finders = [
        f"{type(finder).__module__}.{type(finder).__qualname__}"
        for finder in sys.meta_path
        if all(
            finder is not known
            for known in (
                machinery.BuiltinImporter,
                machinery.FrozenImporter,
                machinery.PathFinder,
            )
        )
    ]
    partial = bool(
        path_errors
        or unsupported_paths
        or path_truncated
        or metadata_errors
        or metadata_truncated
        or not owners_available
        or omitted_findings
        or custom_finders
    )
    return {
        "schema": "anshpy.conflicts/v1",
        "status": "partial" if partial else "complete",
        "read_only": True,
        "modules_checked": len(aliases_by_root),
        "findings": findings,
        "summary": {
            "findings": len(findings),
            "stdlib_shadowing": sum(
                item["kind"] == "possible-stdlib-shadowing" for item in findings
            ),
            "import_owner_mismatches": sum(
                item["kind"] == "import-owner-mismatch" for item in findings
            ),
            "duplicate_distribution_metadata": sum(
                item["kind"] == "duplicate-distribution-metadata" for item in findings
            ),
            "metadata_errors": metadata_errors,
            "path_errors": path_errors,
            "unsupported_sys_path_entries": unsupported_paths,
            "custom_meta_path_finders": len(custom_finders),
            "omitted_findings": omitted_findings,
        },
        "coverage": {
            "filesystem_path_scan": "directory entries only",
            "package_owner_metadata_available": owners_available,
            "custom_meta_path_finders": custom_finders,
            "note": (
                "This reports potential filesystem conflicts. AnshPy does not invoke custom "
                "import finders or import tested modules. Multiple package owners can also "
                "be intentional for namespace packages."
            ),
        },
    }
