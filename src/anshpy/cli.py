"""Read-only command-line diagnostics and plans for AnshPy."""

from __future__ import annotations

import argparse
import contextlib
import difflib
import importlib.metadata as importlib_metadata
import io
import json
import keyword
import os
import pydoc
import re
import shlex
import shutil
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from typing import Any, Never, cast

import anshpy

from . import _loader, _stubs
from . import ecosystem as ecosystem_api
from . import lockfile as lockfile_api
from . import migration as migration_api
from . import policy as policy_api
from ._conflicts import conflicts_report
from ._diagnostics import (
    _health_check,
    diagnose_integration,
    doctor_report,
    environment_fingerprint,
    find_name_matches,
    integration_report,
)
from ._environment import compare as compare_environments
from ._environment import export as export_environment
from ._environment import read_capture
from ._probes import probe as probe_integration
from ._registry import INTEGRATIONS, IntegrationSpec
from ._remote import (
    advisory_report,
    installed_security_report,
    provenance_report,
    wheel_readiness_report,
)
from .performance import report as performance_report
from .terminal import (
    completion_script,
    install_completion,
    remove_completion,
    run_repl,
)


class _HelpfulArgumentParser(argparse.ArgumentParser):
    """Add close-match guidance while preserving argparse's usage and exit code."""

    def _check_value(self, action: argparse.Action, value: object) -> None:
        try:
            super()._check_value(action, value)
        except argparse.ArgumentError as error:
            choices = action.choices
            candidates = [str(choice) for choice in choices] if choices is not None else []
            close = difflib.get_close_matches(str(value), candidates, n=1, cutoff=0.62)
            if not close:
                raise
            suggestion = close[0]
            if action.dest == "command":
                example = f"Try: {self.prog} {shlex.quote(suggestion)} --help"
            elif action.option_strings:
                example = f"Use '{self.prog} --help' to see valid values."
            else:
                example = f"Try: {self.prog} {shlex.quote(suggestion)} --help"
            raise argparse.ArgumentError(
                action, f"{error.message}; did you mean {suggestion!r}? {example}"
            ) from None

    def error(self, message: str) -> Never:
        """Suggest a nearby option when argparse reports an unknown flag."""
        unknown_match = re.search(r"unrecognized arguments:\s+(.+)$", message)
        if unknown_match is not None:
            try:
                unknown = shlex.split(unknown_match.group(1))
            except ValueError:
                unknown = []
            if unknown and unknown[0].startswith("-"):
                options: set[str] = set()

                def collect(parser: argparse.ArgumentParser) -> None:
                    for action in parser._actions:
                        options.update(action.option_strings)
                        if isinstance(action, argparse._SubParsersAction):
                            for child in action.choices.values():
                                collect(child)

                collect(self)
                close = difflib.get_close_matches(
                    unknown[0], sorted(options), n=1, cutoff=0.62
                )
                if close:
                    message += f"; did you mean {close[0]!r}? Try: {self.prog} --help"
        super().error(message)


def _emit_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _terminal_text(value: object) -> str:
    """Strip terminal control characters from remote and plugin supplied text."""
    try:
        raw = str(value)
    except Exception:
        raw = f"<unprintable {type(value).__name__}>"
    rendered = " ".join(
        "".join(character if character.isprintable() else " " for character in raw).split()
    )
    if len(rendered) > 4_000:
        return rendered[:4_000] + "…"
    return rendered


def _tested_range_text(value: object, coverage: object) -> str:
    """Summarize the tested range without implying intermediate-version coverage."""
    if isinstance(value, str) and value:
        return value
    if (
        isinstance(coverage, dict)
        and type(coverage.get("expected_ranges")) is int
        and coverage["expected_ranges"] > 0
    ):
        status = "verified" if coverage.get("complete") is True else "incomplete"
        semantics = coverage.get("semantics")
        tested_set = (
            "minimum/sample/latest release sets"
            if semantics == "minimum-sample-latest-tested"
            else "minimum/latest endpoint pairs"
        )
        return (
            f"{status}: {coverage.get('verified_ranges', 0)}/"
            f"{coverage['expected_ranges']} {tested_set}; "
            "other intermediate versions are not exhaustive"
        )
    return "not recorded"


def _name_notes(spec: IntegrationSpec, distribution_mismatch: bool) -> list[str]:
    module_root = spec.module_name.split(".")[0]
    notes: list[str] = []
    if spec.alias != module_root:
        notes.append(
            f"Use AnshPy alias {spec.alias!r} to access import module {spec.module_name!r}."
        )
    if spec.distribution_name is not None and distribution_mismatch:
        notes.append(
            f"Install distribution {spec.distribution_name!r}; its import path starts with "
            f"{module_root!r}."
        )
    return notes


def _resolve_unique(name: str) -> tuple[IntegrationSpec | None, tuple[IntegrationSpec, ...]]:
    matches = find_name_matches(name)
    if len(matches) == 1:
        return matches[0], matches
    return None, matches


def _fuzzy_name_matches(name: str, *, limit: int = 3) -> tuple[IntegrationSpec, ...]:
    """Suggest aliases for misspelled aliases, module paths, or distributions."""
    query = name.strip().casefold()
    if len(query) < 2:
        return ()
    candidate_aliases: dict[str, str] = {}
    for spec in INTEGRATIONS.values():
        for candidate in (spec.alias, spec.module_name, spec.distribution_name):
            if candidate:
                candidate_aliases.setdefault(candidate.casefold(), spec.alias)
    close_names = difflib.get_close_matches(
        query, list(candidate_aliases), n=limit * 2, cutoff=0.62
    )
    aliases: list[str] = []
    for candidate in close_names:
        alias = candidate_aliases[candidate]
        if alias not in aliases:
            aliases.append(alias)
        if len(aliases) == limit:
            break
    return tuple(INTEGRATIONS[alias] for alias in aliases)


def _name_suggestions(
    name: str, matches: tuple[IntegrationSpec, ...]
) -> tuple[IntegrationSpec, ...]:
    return matches if matches else _fuzzy_name_matches(name)


def _resolution_error(name: str, matches: tuple[IntegrationSpec, ...], json_output: bool) -> int:
    suggestions = _name_suggestions(name, matches)
    payload = {
        "schema_version": 1,
        "ok": False,
        "query": name,
        "error": "unknown or ambiguous AnshPy alias, import name, or distribution name",
        "suggestions": [spec.alias for spec in suggestions],
    }
    if json_output:
        _emit_json(payload)
    else:
        print(f"Could not resolve {_terminal_text(name)!r} to one AnshPy integration.")
        if suggestions:
            print("Did you mean: " + ", ".join(spec.alias for spec in suggestions) + "?")
    return 2


def _plain_doctor(report: dict[str, Any]) -> None:
    environment = report["environment"]
    summary = report["summary"]
    print("AnshPy doctor (read-only)")
    print(
        "Environment: Python {python_version} / {python_implementation}, "
        "{operating_system} {operating_system_release}, {machine}".format(**environment)
    )
    print(
        "Catalog: {total} entries; {standard_library} standard-library; "
        "{installed} third-party installed; {missing} third-party missing; "
        "{experimental} experimental.".format(**summary)
    )

    missing_supported = [
        item["distribution"]
        for item in report["integrations"]
        if item["support_tier"] == "supported" and item["installation_status"] == "not-installed"
    ]
    if missing_supported:
        print("Curated packages not installed: " + ", ".join(missing_supported))

    if summary["tested_ranges_unrecorded"]:
        print(report["version_range_note"])

    health = report.get("dependency_health")
    if health is not None:
        print(
            "Dependency health ({manager}): {status}".format(
                manager=health["manager"], status=health["status"]
            )
        )
        output = health["stdout"] or health["stderr"]
        if output:
            print(_terminal_text(output))


def _doctor(args: argparse.Namespace) -> int:
    report = doctor_report(args.check)
    report["schema_version"] = 1
    if args.json:
        _emit_json(report)
    else:
        _plain_doctor(report)

    health = report.get("dependency_health")
    if health is None or health["status"] == "passed":
        return 0
    return 2 if health["status"] == "unavailable" else 1


def _catalog_installation(spec: IntegrationSpec) -> tuple[str, str | None, str | None]:
    """Read an integration's installed state without importing its module."""
    if spec.distribution_name is None:
        return "standard-library", None, None
    try:
        return "installed", importlib_metadata.version(spec.distribution_name), None
    except importlib_metadata.PackageNotFoundError:
        return "not-installed", None, None
    except Exception as error:
        return "metadata-error", None, _terminal_text(error)


def _catalog_entry(spec: IntegrationSpec, *, check_installation: bool) -> dict[str, Any]:
    status, version, error = (
        _catalog_installation(spec) if check_installation else ("not-checked", None, None)
    )
    entry = {
        **asdict(spec),
        "source_type": spec.source_type,
        "installation_status": status,
        "installed_version": version,
        "advisory_links": dict(spec.advisory_urls),
    }
    if error is not None:
        entry["installation_error"] = error
    return entry


def _display_catalog_text(text: str, *, pager: str, quiet: bool) -> None:
    if quiet:
        print(text, end="")
        return
    if pager == "always":
        pydoc.pager(text)
        return
    if sys.stdout.isatty() and pager == "auto":
        terminal_height = shutil.get_terminal_size(fallback=(80, 24)).lines
        if len(text.splitlines()) > terminal_height:
            pydoc.pager(text)
            return
    print(text, end="")


def _catalog(args: argparse.Namespace) -> int:
    if args.catalog_action == "info":
        spec, matches = _resolve_unique(args.name)
        if spec is None:
            return _resolution_error(args.name, matches, args.json)
        entry = _catalog_entry(spec, check_installation=True)
        compatibility = anshpy.catalog.passport(spec.alias)["compatibility"]
        info_payload: dict[str, Any] = {
            "schema": "anshpy.catalog/v1",
            "status": "complete",
            "entry": entry,
            "compatibility": compatibility,
        }
        if entry["installation_status"] == "metadata-error":
            info_payload["status"] = "partial"
        if args.json:
            _emit_json(info_payload)
        else:
            print(f"{spec.alias}: {_terminal_text(spec.description)}")
            print(f"Import module: {_terminal_text(spec.module_name)}")
            print(
                "Distribution: "
                f"{_terminal_text(spec.distribution_name or 'Python standard library')}"
            )
            print(f"Extra: {_terminal_text(spec.extra or 'none')}")
            print(f"Category / tier: {spec.category} / {spec.support_tier}")
            print(f"Source: {spec.source_type}")
            print(f"Installed: {_terminal_text(entry['installation_status'])}")
            if entry["installed_version"] is not None:
                print(f"Installed version: {_terminal_text(entry['installed_version'])}")
            print(
                "Tested version range: "
                + _terminal_text(
                    _tested_range_text(
                        compatibility["tested_version_range"],
                        compatibility.get("ci_version_range_coverage"),
                    )
                )
            )
            print(
                "Compatibility evidence: "
                + _terminal_text(compatibility["ci_observations_status"])
            )
            if spec.tags:
                print("Tags: " + ", ".join(spec.tags))
            print(f"Python: {_terminal_text(spec.python_note)}")
            print(f"Platforms: {_terminal_text(spec.platform_note)}")
        return 2 if info_payload["status"] == "partial" else 0

    query = args.query if args.catalog_action == "search" else None
    specs = anshpy.catalog.search(
        query,
        tags=args.tag or (),
        category=args.category,
        support_tier=args.tier,
    )
    if args.source is not None:
        specs = tuple(spec for spec in specs if spec.source_type == args.source)

    needs_installation = args.installed or args.missing
    entries: list[dict[str, Any]] = []
    partial = False
    metadata_errors: list[dict[str, str]] = []
    for spec in specs:
        entry = _catalog_entry(spec, check_installation=needs_installation)
        if entry["installation_status"] == "metadata-error":
            partial = True
            metadata_errors.append(
                {"alias": spec.alias, "error": str(entry.get("installation_error", ""))}
            )
        if args.installed and entry["installation_status"] not in {"installed", "standard-library"}:
            continue
        if args.missing and entry["installation_status"] != "not-installed":
            continue
        entries.append(entry)

    total_count = len(entries)
    offset = args.offset
    page_entries = (
        entries[offset : offset + args.limit]
        if args.limit is not None
        else entries[offset:]
    )
    has_more = offset + len(page_entries) < total_count
    filters: dict[str, object] = {
        "query": query,
        "category": args.category,
        "tags": args.tag or [],
        "support_tier": args.tier,
        "source_type": args.source,
        "installed": args.installed,
        "missing": args.missing,
        "limit": args.limit,
        "offset": offset,
    }
    payload: dict[str, Any] = {
        "schema": "anshpy.catalog/v1",
        "status": "partial" if partial else "complete",
        "count": len(page_entries),
        "total_count": total_count,
        "pagination": {
            "limit": args.limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + len(page_entries) if has_more else None,
        },
        "filters": filters,
        "metadata_errors": metadata_errors,
        "entries": page_entries,
    }
    if args.json:
        _emit_json(payload)
    elif not page_entries:
        message = (
            "No catalog integrations matched these filters."
            if total_count == 0
            else f"No entries at offset {offset}; the filtered catalog has {total_count} entries."
        )
        _display_catalog_text(message + "\n", pager=args.pager, quiet=args.quiet)
    else:
        columns = (
            ("alias", "module", "distribution", "category", "tier", "installed")
            if needs_installation
            else ("alias", "module", "distribution", "category", "tier")
        )
        rows = [
            {
                "alias": entry["alias"],
                "module": entry["module_name"],
                "distribution": entry["distribution_name"] or "stdlib",
                "category": entry["category"],
                "tier": entry["support_tier"],
                "installed": entry["installed_version"] or entry["installation_status"],
            }
            for entry in page_entries
        ]
        widths = {
            column: max(len(column), *(len(_terminal_text(row[column])) for row in rows))
            for column in columns
        }
        lines = ["  ".join(column.upper().ljust(widths[column]) for column in columns)]
        lines.append("  ".join("-" * widths[column] for column in columns))
        for row in rows:
            cells = (_terminal_text(row[column]).ljust(widths[column]) for column in columns)
            lines.append("  ".join(cells))
        lines.append(f"{len(page_entries)} integration(s) shown; {total_count} matched.")
        if has_more:
            next_offset = offset + len(page_entries)
            lines.append(
                f"Next page: add --offset {next_offset}"
                + (f" --limit {args.limit}" if args.limit is not None else "")
                + "."
            )
        lines.append("Use `anshpy catalog info ALIAS` for details.")
        _display_catalog_text("\n".join(lines) + "\n", pager=args.pager, quiet=args.quiet)
    if partial and not args.json:
        aliases = ", ".join(item["alias"] for item in metadata_errors)
        print(f"Installation metadata could not be read for: {aliases}.")
    return 2 if partial else 0


def _check(args: argparse.Namespace) -> int:
    """Run a read-only environment, conflict, and optional dependency preflight."""
    if args.policy_config is not None and not args.policy:
        payload = {
            "schema": "anshpy.check/v1",
            "status": "error",
            "ok": False,
            "error": "--policy-config requires --policy",
            "read_only": True,
            "network_accessed": False,
            "imports_attempted": False,
        }
        if args.json:
            _emit_json(payload)
        else:
            print(payload["error"])
        return 2

    unknown: list[dict[str, Any]] = []
    required: list[dict[str, Any]] = []
    seen_aliases: set[str] = set()
    for name in args.names:
        spec, matches = _resolve_unique(name)
        if spec is None:
            suggestions = _name_suggestions(name, matches)
            unknown.append(
                {"query": name, "suggestions": [item.alias for item in suggestions]}
            )
            continue
        if spec.alias in seen_aliases:
            continue
        seen_aliases.add(spec.alias)
        status, version, error = _catalog_installation(spec)
        required.append(
            {
                "requested_name": name,
                "alias": spec.alias,
                "module": spec.module_name,
                "distribution": spec.distribution_name,
                "installation_status": status,
                "installed_version": version,
                **({"error": error} if error is not None else {}),
            }
        )

    if args.policy and not required:
        payload = {
            "schema": "anshpy.check/v1",
            "status": "error",
            "ok": False,
            "error": "--policy requires at least one resolvable integration name",
            "read_only": True,
            "network_accessed": False,
            "imports_attempted": False,
        }
        if args.json:
            _emit_json(payload)
        else:
            print(payload["error"])
        return 2

    try:
        environment = doctor_report(args.check)
        conflicts = conflicts_report()
        policy_result = (
            policy_api.check(
                [item["alias"] for item in required],
                config_path=args.policy_config,
            )
            if args.policy
            else None
        )
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        payload = {
            "schema": "anshpy.check/v1",
            "status": "error",
            "ok": False,
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
            "read_only": True,
            "network_accessed": False,
            "imports_attempted": False,
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"AnshPy check could not finish: {_terminal_text(error)}")
        return 2

    issue_reasons: list[str] = []
    partial_reasons: list[str] = []
    if unknown:
        issue_reasons.append("one or more requested names could not be resolved")
    missing = [item["alias"] for item in required if item["installation_status"] == "not-installed"]
    if missing:
        issue_reasons.append("one or more requested integrations are not installed")
    if any(item["installation_status"] == "metadata-error" for item in required):
        partial_reasons.append("some installed package metadata could not be read")
    if conflicts["status"] != "complete":
        partial_reasons.append("the conflict scan has incomplete coverage")
    conflict_warnings = [
        finding
        for finding in conflicts["findings"]
        if finding.get("severity") == "warning"
    ]
    if conflict_warnings:
        issue_reasons.append("the conflict scan found warning-level findings")

    if policy_result is not None:
        if policy_result["status"] == "failed":
            issue_reasons.append("one or more requested integrations violate the active policy")
        elif policy_result["status"] != "passed":
            partial_reasons.append("the active policy could not be evaluated completely")

    dependency_health = environment.get("dependency_health")
    if dependency_health is not None:
        if dependency_health["status"] == "unavailable":
            partial_reasons.append("the selected package manager check was unavailable")
        elif dependency_health["status"] != "passed":
            issue_reasons.append("the selected package manager reported dependency problems")

    if unknown or issue_reasons:
        status = "failed"
    elif partial_reasons:
        status = "partial"
    else:
        status = "passed"
    environment_summary: dict[str, Any] = {
        "environment": environment.get("environment"),
        "summary": environment.get("summary"),
    }
    if "dependency_health" in environment:
        environment_summary["dependency_health"] = dependency_health
    payload = {
        "schema": "anshpy.check/v1",
        "status": status,
        "ok": status == "passed",
        "read_only": True,
        "network_accessed": False,
        "imports_attempted": False,
        "environment": environment_summary,
        "conflicts": conflicts,
        "policy": policy_result,
        "required_integrations": required,
        "unknown_names": unknown,
        "summary": {
            "requested": len(required) + len(unknown),
            "missing_required": len(missing),
            "conflict_warnings": len(conflict_warnings),
            "issues": issue_reasons,
            "incomplete_checks": partial_reasons,
        },
    }
    if args.json:
        _emit_json(payload)
    else:
        print(f"AnshPy check: {status}")
        env_summary = environment["summary"]
        print(
            f"Environment: {env_summary['total']} catalog entries; "
            f"{env_summary['installed']} third-party installed; "
            f"{env_summary['missing']} third-party missing."
        )
        print(
            f"Conflict scan: {conflicts['status']}; "
            f"{conflicts['summary']['findings']} finding(s)."
        )
        if policy_result is not None:
            print(
                f"Policy ({policy_result.get('profile', 'configured')}): "
                f"{policy_result['status']}"
            )
            for item in policy_result.get("results", []):
                for violation in item["violations"]:
                    print(
                        f"Policy {item['requested_alias']}: {violation['code']}: "
                        f"{_terminal_text(violation['message'])}"
                    )
        for item in required:
            print(f"Required {item['alias']}: {item['installation_status']}")
        for item in unknown:
            suffix = (
                f" Suggestions: {', '.join(item['suggestions'])}."
                if item["suggestions"]
                else ""
            )
            print(f"Unknown integration {item['query']!r}.{suffix}")
        for finding in conflict_warnings:
            print(
                f"Warning: {finding['kind']} for "
                f"{_terminal_text(finding.get('module', finding.get('distribution', '')))}"
            )
        if dependency_health is not None:
            print(
                f"Dependency check ({dependency_health['manager']}): "
                f"{dependency_health['status']}"
            )
            output = dependency_health["stdout"] or dependency_health["stderr"]
            if output:
                print(_terminal_text(output))
        for reason in (*issue_reasons, *partial_reasons):
            print(f"Note: {reason}.")
    return {"passed": 0, "failed": 1, "partial": 2}[status]


_DEMO_SCRIPT = '''"""A small AnshPy example. Access modules through the ``up`` namespace."""

import anshpy as up


def main() -> None:
    print(f"Your dice roll: {up.random.randint(1, 6)}")


if __name__ == "__main__":
    main()
'''


def _project_slug(directory: Path) -> str:
    project_name = Path(os.path.abspath(directory)).name
    slug = re.sub(r"[^a-z0-9]+", "-", project_name.casefold()).strip("-")
    return slug or "anshpy-project"


def _project_files(directory: Path) -> dict[str, str]:
    slug = _project_slug(directory)
    return {
        "main.py": _DEMO_SCRIPT,
        "pyproject.toml": (
            "[project]\n"
            f"name = {json.dumps(slug)}\n"
            'version = "0.1.0"\n'
            f"description = {json.dumps(f'{slug} AnshPy starter project')}\n"
            'requires-python = ">=3.11"\n'
            "dependencies = []\n"
        ),
        "README.md": (
            f"# {slug}\n\n"
            "A small Python project that uses AnshPy. Run it from an environment "
            "where AnshPy is installed:\n\n"
            "```console\npython main.py\n```\n\n"
            "`pyproject.toml` is a starting point for adding this project's own "
            "dependencies. AnshPy is not installed automatically.\n"
        ),
        ".gitignore": "__pycache__/\n*.py[cod]\n.venv/\n",
    }


def _project_module_name(directory: Path) -> str:
    module_name = _project_slug(directory).replace("-", "_")
    if not module_name.isidentifier() or keyword.iskeyword(module_name):
        module_name = f"project_{module_name}"
    return module_name


def _package_files(directory: Path) -> dict[str, str]:
    """Build a src-layout package starter with tests and a small CI workflow."""
    slug = _project_slug(directory)
    module_name = _project_module_name(directory)
    return {
        "pyproject.toml": (
            "[build-system]\n"
            'requires = ["setuptools>=77"]\n'
            'build-backend = "setuptools.build_meta"\n\n'
            "[project]\n"
            f"name = {json.dumps(slug)}\n"
            'version = "0.1.0"\n'
            f"description = {json.dumps(f'{slug} Python application')}\n"
            'requires-python = ">=3.11"\n'
            'dependencies = ["anshpy>=0.1"]\n\n'
            "[project.optional-dependencies]\n"
            'dev = ["pytest>=8"]\n\n'
            "[project.scripts]\n"
            f"{slug} = {json.dumps(f'{module_name}.cli:main')}\n\n"
            "[tool.setuptools.packages.find]\n"
            'where = ["src"]\n\n'
            "[tool.pytest.ini_options]\n"
            'testpaths = ["tests"]\n'
        ),
        "README.md": (
            f"# {slug}\n\n"
            "A packaged Python application using AnshPy.\n\n"
            "From the project directory, install the project and development tools:\n\n"
            "```console\npython -m pip install -e \".[dev]\"\n```\n\n"
            f"Run it as a module with `python -m {module_name}` or use the installed "
            f"`{slug}` command. Run checks with `python -m pytest`.\n"
        ),
        ".gitignore": (
            "__pycache__/\n*.py[cod]\n.venv/\nbuild/\ndist/\n"
            ".pytest_cache/\n.ruff_cache/\n"
        ),
        ".github/workflows/tests.yml": (
            "name: tests\n\n"
            "on:\n"
            "  push:\n"
            "  pull_request:\n"
            "  workflow_dispatch:\n\n"
            "jobs:\n"
            "  test:\n"
            "    runs-on: ubuntu-latest\n"
            "    strategy:\n"
            "      matrix:\n"
            "        python-version: ['3.11', '3.12', '3.13', '3.14']\n"
            "    steps:\n"
            "      - uses: actions/checkout@v4\n"
            "      - uses: actions/setup-python@v5\n"
            "        with:\n"
            "          python-version: ${{ matrix.python-version }}\n"
            "      - run: python -m pip install -e '.[dev]'\n"
            "      - run: python -m pytest\n"
        ),
        f"src/{module_name}/__init__.py": f'"""{slug} application package."""\n',
        f"src/{module_name}/cli.py": (
            '"""Command-line entry point for the starter application."""\n\n'
            "import anshpy as up\n\n\n"
            "def main() -> int:\n"
            '    print(f"Your dice roll: {up.random.randint(1, 6)}")\n'
            "    return 0\n"
        ),
        f"src/{module_name}/__main__.py": (
            f"from {module_name}.cli import main\n\n\n"
            'if __name__ == "__main__":\n'
            "    raise SystemExit(main())\n"
        ),
        "tests/test_cli.py": (
            f"from {module_name}.cli import main\n\n\n"
            "def test_main_prints_a_die_roll(capsys) -> None:\n"
            "    assert main() == 0\n"
            "    output = capsys.readouterr().out\n"
            '    assert output.startswith("Your dice roll: ")\n'
            "    assert int(output.rsplit(' ', 1)[1]) in range(1, 7)\n"
        ),
    }


def _generated_targets(directory: Path, files: dict[str, str]) -> tuple[Path, ...]:
    """Validate relative generated paths and reject parent symlink escapes."""
    targets: list[Path] = []
    for name in files:
        windows_path = PureWindowsPath(name)
        parts = name.replace("\\", "/").split("/")
        if (
            not name
            or Path(name).is_absolute()
            or windows_path.is_absolute()
            or windows_path.drive
            or any(part in {"", ".", ".."} for part in parts)
        ):
            raise ValueError(f"starter file path must stay inside the target directory: {name!r}")
        target = directory.joinpath(*parts)
        parent = directory
        for part in parts[:-1]:
            parent = parent / part
            if parent.is_symlink():
                raise ValueError(f"starter file path contains a symlink directory: {parent}")
        targets.append(target)
    return tuple(targets)


def _create_generated_parents(
    directory: Path, targets: Sequence[Path], created: list[Path]
) -> None:
    """Create missing parent directories and track them for rollback."""
    seen = set(created)
    for target in targets:
        missing: list[Path] = []
        parent = target.parent
        while parent != directory and not parent.exists():
            missing.append(parent)
            parent = parent.parent
        for path in reversed(missing):
            path.mkdir()
            if path not in seen:
                created.append(path)
                seen.add(path)


def _write_generated_files(
    directory: Path, files: dict[str, str], *, force: bool
) -> tuple[Path, ...]:
    """Create or replace a group of starter files with rollback on failure."""
    targets = _generated_targets(directory, files)
    directories = [target for target in targets if target.is_dir()]
    if directories:
        raise IsADirectoryError(
            "starter file path is a directory: " + ", ".join(map(str, directories))
        )
    conflicts = [target for target in targets if target.exists() or target.is_symlink()]
    if conflicts and not force:
        raise FileExistsError("starter file(s) already exist: " + ", ".join(map(str, conflicts)))

    if not force:
        created: list[Path] = []
        created_dirs: list[Path] = []
        try:
            for (name, content), target in zip(files.items(), targets, strict=True):
                _create_generated_parents(directory, (target,), created_dirs)
                descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                created.append(target)
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
                    output.write(content)
                    output.flush()
                    os.fsync(output.fileno())
        except BaseException:
            for target in created:
                try:
                    target.unlink(missing_ok=True)
                except OSError:
                    pass
            for path in reversed(created_dirs):
                try:
                    path.rmdir()
                except OSError:
                    pass
            raise
        return targets

    transaction_dir = Path(tempfile.mkdtemp(dir=directory, prefix=".anshpy-init-"))
    staged: dict[Path, Path] = {}
    backups: dict[Path, Path] = {}
    committed: list[Path] = []
    force_created_dirs: list[Path] = []
    try:
        for (name, content), target in zip(files.items(), targets, strict=True):
            stage = transaction_dir / "new" / name
            stage.parent.mkdir(parents=True, exist_ok=True)
            with stage.open("w", encoding="utf-8", newline="\n") as output:
                output.write(content)
                output.flush()
                os.fsync(output.fileno())
            staged[target] = stage
        _create_generated_parents(directory, targets, force_created_dirs)
        for index, target in enumerate(targets):
            if target.exists() or target.is_symlink():
                backup = transaction_dir / "backup" / str(index)
                backup.parent.mkdir(parents=True, exist_ok=True)
                os.replace(target, backup)
                backups[target] = backup
        for target in targets:
            os.replace(staged[target], target)
            committed.append(target)
    except BaseException as error:
        rollback_errors: list[str] = []
        for target in committed:
            try:
                target.unlink(missing_ok=True)
            except OSError as rollback_error:
                rollback_errors.append(f"remove {target}: {rollback_error}")
        for target, backup in backups.items():
            try:
                os.replace(backup, target)
            except OSError as rollback_error:
                rollback_errors.append(f"restore {target}: {rollback_error}")
        if not rollback_errors:
            for path in reversed(force_created_dirs):
                try:
                    path.rmdir()
                except OSError:
                    pass
        if rollback_errors:
            details = "; ".join(rollback_errors)
            raise OSError(
                f"could not fully roll back generated files ({details}); "
                f"recovery files were retained at {transaction_dir}"
            ) from error
        shutil.rmtree(transaction_dir, ignore_errors=True)
        raise
    else:
        shutil.rmtree(transaction_dir, ignore_errors=True)
    return targets


def _init(args: argparse.Namespace) -> int:
    directory = Path(args.directory)
    files = (
        {"anshpy_demo.py": _DEMO_SCRIPT}
        if args.template == "script"
        else _project_files(directory)
        if args.template == "project"
        else _package_files(directory)
    )
    targets = tuple(directory / name for name in files)
    try:
        if directory.exists() and not directory.is_dir():
            raise NotADirectoryError(f"target directory is a file: {directory}")
        directory.mkdir(parents=True, exist_ok=True)
        targets = _write_generated_files(directory, files, force=args.force)
    except FileExistsError as error:
        payload = {
            "schema": "anshpy.init/v1",
            "created": False,
            "template": args.template,
            "paths": [str(target) for target in targets],
            "error": f"{_terminal_text(error)}; pass --force to replace generated files",
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"{_terminal_text(error)}; pass --force to replace generated files")
        return 2
    except (OSError, ValueError) as error:
        payload = {
            "schema": "anshpy.init/v1",
            "created": False,
            "template": args.template,
            "paths": [str(target) for target in targets],
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Could not create AnshPy example: {_terminal_text(error)}")
        return 2

    payload = {
        "schema": "anshpy.init/v1",
        "created": True,
        "template": args.template,
        "paths": [str(target) for target in targets],
    }
    if args.template == "script":
        payload["path"] = str(targets[0])
    if args.json:
        _emit_json(payload)
    else:
        for target in targets:
            print(f"Created {_terminal_text(target)}")
        if args.template == "package":
            print(
                f'From "{_terminal_text(directory)}", run: '
                'python -m pip install -e ".[dev]"'
            )
            print(f"Then run: python -m {_project_module_name(directory)}")
        else:
            main_file = targets[0] if args.template == "script" else directory / "main.py"
            print(f'Run it with: python "{_terminal_text(main_file)}"')
    return 0


def _completion(args: argparse.Namespace) -> int:
    shells = ("bash", "zsh", "fish", "powershell")
    action = args.action
    if action in {"install", "remove"}:
        if args.shell is None:
            print(f"completion {action} requires a shell name", file=sys.stderr)
            return 2
        if args.output is not None:
            print("--output is only available when generating a completion script", file=sys.stderr)
            return 2
        if action == "remove" and args.force:
            print(
                "--force is only available when installing or saving a completion script",
                file=sys.stderr,
            )
            return 2
        try:
            if action == "install":
                target, profile = install_completion(
                    args.shell,
                    _render_completion(args.shell),
                    profile=args.profile,
                    force=args.force,
                )
                details = f"Installed {args.shell} completion at {_terminal_text(target)}"
                if profile is not None:
                    details += f" and updated {_terminal_text(profile)}"
            else:
                target, profile, changed = remove_completion(
                    args.shell, profile=args.profile
                )
                details = f"Removed {args.shell} completion from {_terminal_text(target)}"
                if profile is not None and changed:
                    details += f" and updated {_terminal_text(profile)}"
                elif profile is not None:
                    details += "; no managed profile block was present"
        except (OSError, ValueError) as error:
            print(f"Could not {action} completion: {_terminal_text(error)}", file=sys.stderr)
            return 2
        print(details)
        return 0

    if action not in shells or args.shell is not None:
        print(
            "choose a shell, or use 'completion install SHELL' / 'completion remove SHELL'",
            file=sys.stderr,
        )
        return 2
    if args.profile is not None:
        print("--profile is only available with completion install or remove", file=sys.stderr)
        return 2
    script = _render_completion(action)
    if args.force and args.output is None:
        print("--force requires --output", file=sys.stderr)
        return 2
    if args.output is None:
        print(script, end="")
        return 0
    target = Path(args.output)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        _write_generated_files(target.parent, {target.name: script}, force=args.force)
    except (OSError, ValueError) as error:
        print(f"Could not save completion script: {_terminal_text(error)}", file=sys.stderr)
        return 2
    print(f"Saved {action} completion script to {_terminal_text(target)}")
    return 0


def _render_completion(shell: str) -> str:
    parser = _parser()
    subparser_action = next(
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    )
    return completion_script(
        shell,
        commands=tuple(sorted(subparser_action.choices)),
        aliases=tuple(sorted(INTEGRATIONS)),
        categories=tuple(sorted({spec.category for spec in INTEGRATIONS.values()})),
    )


def _repl(args: argparse.Namespace) -> int:
    run_repl(quiet=args.quiet)
    return 0


def _explain(args: argparse.Namespace) -> int:
    payload: dict[str, Any]
    try:
        deprecated = anshpy.catalog.deprecated_info(args.name)
    except KeyError:
        deprecated = None
    if deprecated is not None:
        payload = {
            "schema_version": 1,
            "ok": True,
            "deprecated": True,
            "alias": deprecated.alias,
            "replacement_alias": deprecated.replacement_alias,
            "deprecated_in": deprecated.deprecated_in,
            "removal_in": deprecated.removal_in,
            "migration_note": deprecated.migration_note,
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Deprecated alias: {deprecated.alias}")
            print(f"Replacement: {deprecated.replacement_alias}")
            print(f"Deprecated in: {deprecated.deprecated_in}")
            print(f"Removal target: {deprecated.removal_in or 'not scheduled'}")
            print(f"Migration: {deprecated.migration_note}")
        return 0

    spec, matches = _resolve_unique(args.name)
    if spec is None:
        suggestions = _name_suggestions(args.name, matches)
        payload = {
            "schema_version": 1,
            "ok": False,
            "query": args.name,
            "error": "unknown or ambiguous alias, import name, or distribution name",
            "suggestions": [item.alias for item in suggestions],
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Could not resolve {_terminal_text(args.name)!r} to one AnshPy alias.")
            if suggestions:
                print("Did you mean: " + ", ".join(item.alias for item in suggestions) + "?")
        return 2

    payload = integration_report(spec)
    payload["schema_version"] = 1
    payload["name_notes"] = _name_notes(
        spec, bool(payload["import_name_differs_from_distribution"])
    )
    if args.json:
        _emit_json(payload)
    else:
        print(f"AnshPy alias: {spec.alias}")
        print(f"Import module: {spec.module_name}")
        print(f"Distribution: {spec.distribution_name or 'Python standard library'}")
        print(f"Optional extra: {spec.extra or 'none'}")
        print(f"Category / tier: {spec.category} / {spec.support_tier}")
        print(f"Installed: {payload['installation_status']}")
        if payload["installed_version"]:
            print(f"Installed version: {payload['installed_version']}")
        print(
            "Tested version range: "
            + _terminal_text(
                _tested_range_text(
                    payload["tested_version_range"], payload["ci_version_range_coverage"]
                )
            )
        )
        print(f"Tested version status: {payload['tested_version_status']}")
        print(f"Python: {spec.python_note}")
        print(f"Platforms: {spec.platform_note}")
        for note in payload["name_notes"]:
            print(f"Name mapping: {note}")
        for hint in payload["install_hints"]:
            print(f"Install hint: {hint}")
    return 0


def _diagnose(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        return _resolution_error(args.name, matches, args.json)

    payload = diagnose_integration(spec)
    payload["query"] = args.name
    if args.json:
        _emit_json(payload)
    else:
        print(f"AnshPy import diagnosis: {spec.alias}")
        print(f"Status: {payload['status']}")
        print(f"Import module: {spec.module_name}")
        print("Import attempted in this Python process; package initialization may have run.")
        root_cause = payload["root_cause"]
        if root_cause is not None:
            print(f"Root cause: {root_cause['type']}: {_terminal_text(root_cause['message'])}")
        repair_plan = payload["repair_plan"]
        if repair_plan["actions"]:
            print("Repair plan (review before running; nothing was executed):")
            for action in repair_plan["actions"]:
                print(f"- {_terminal_text(action['action'])}")
                for command in action["commands"]:
                    print("  " + " ".join(_terminal_text(part) for part in command))
        else:
            print("No repair action is needed.")
    return 0 if payload["import_succeeded"] else 1


def _environment_command(args: argparse.Namespace) -> int:
    try:
        if args.environment_action == "capture":
            target = export_environment(args.path)
            capture = read_capture(target)
            payload: dict[str, Any] = {
                "schema_version": 1,
                "saved": True,
                "path": str(target),
                "captured_at": capture["captured_at"],
                "integrations": len(capture["integrations"]),
            }
        else:
            payload = compare_environments(args.before, args.after)
    except (OSError, ValueError) as error:
        payload = {
            "schema_version": 1,
            "ok": False,
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Could not process environment report: {_terminal_text(error)}")
        return 2

    if args.json:
        _emit_json(payload)
    elif args.environment_action == "capture":
        print(
            f"Captured {payload['integrations']} integration records to "
            f"{_terminal_text(payload['path'])}"
        )
    else:
        print(f"Environment comparison: {payload['status']} ({payload['change_count']} changes)")
        for change in payload["changes"]:
            if change["section"] == "integration":
                if change.get("change") in {"added", "removed"}:
                    print(f"- {change['alias']}: {change['change']}")
                else:
                    print(
                        f"- {change['alias']}.{change['field']}: "
                        f"{change.get('before')} -> {change.get('after')}"
                    )
            else:
                print(
                    f"- {change['section']}.{change['field']}: "
                    f"{change.get('before')} -> {change.get('after')}"
                )
    return 0


def _passport(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        return _resolution_error(args.name, matches, args.json)

    payload = anshpy.catalog.passport(spec.alias)
    if args.json:
        _emit_json(payload)
        return 0

    identity = payload["identity"]
    catalog_record = payload["catalog"]
    installation = payload["installation"]
    compatibility = payload["compatibility"]
    security = payload["security"]
    provenance = payload["provenance"]
    wheels = payload["wheel_availability"]
    alternatives = payload["alternatives"]
    print(f"AnshPy integration passport: {_terminal_text(identity['alias'])}")
    print(f"  Import module: {_terminal_text(identity['import_module'])}")
    print(
        f"  Distribution: {_terminal_text(identity['distribution'] or 'Python standard library')}"
    )
    print(f"  Extra: {_terminal_text(identity['extra'] or 'none')}")
    print(
        f"  Category / tier: {_terminal_text(identity['category'])} / "
        f"{_terminal_text(catalog_record['support_tier'])}"
    )
    print(
        f"  Installation: {_terminal_text(installation['status'])}"
        + (
            f" ({_terminal_text(installation['installed_version'])})"
            if installation["installed_version"]
            else ""
        )
    )
    print(
        "  Tested range: "
        + _terminal_text(
            _tested_range_text(
                compatibility["tested_version_range"],
                compatibility.get("ci_version_range_coverage"),
            )
        )
    )
    print(f"  Compatibility evidence: {_terminal_text(compatibility['ci_observations_status'])}")
    print(f"  Python: {_terminal_text(compatibility['python_note'])}")
    print(f"  Platform: {_terminal_text(compatibility['platform_note'])}")
    print(f"  Security findings: {_terminal_text(security['findings_status'])}")
    print(
        "  Provenance: "
        f"{_terminal_text(provenance['status'])}; "
        f"verified={provenance['cryptographically_verified']}"
    )
    print(f"  Wheel availability: {_terminal_text(wheels['status'])}")
    print(f"  Alternatives: {_terminal_text(alternatives['status'])}")
    gaps = payload["data_gaps"]
    if gaps:
        print("  Data gaps: " + ", ".join(_terminal_text(gap) for gap in gaps))
    return 0


def _capabilities(args: argparse.Namespace) -> int:
    from . import capabilities

    payload: dict[str, Any]
    if args.capabilities_command == "list":
        records = [
            {"name": name, "description": capabilities.info(name).description}
            for name in capabilities.names()
        ]
        payload = {
            "schema": "anshpy.capabilities/v1",
            "schema_version": 1,
            "capabilities": records,
        }
        if args.json:
            _emit_json(payload)
        else:
            for record in records:
                print(f"{record['name']}: {record['description']}")
        return 0

    try:
        if args.capabilities_command == "inspect":
            payload = capabilities.inspect(args.name)
        else:
            selection = capabilities.select(args.name, prefer=args.prefer)
            module = getattr(anshpy, selection["selected_alias"])
            payload = {
                **selection,
                "module_name": getattr(module, "__name__", None),
                "module_loaded": True,
            }
    except Exception as error:
        payload = {
            "schema": "anshpy.capability-error/v1",
            "schema_version": 1,
            "ok": False,
            "capability": args.name,
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Capability operation failed: {_terminal_text(error)}")
        return 1

    if args.json:
        _emit_json(payload)
    elif args.capabilities_command == "inspect":
        print(f"Capability: {payload['name']}")
        for provider in payload["providers"]:
            state = "installed" if provider["installed"] else "missing"
            version = f" ({provider['installed_version']})" if provider["installed_version"] else ""
            print(f"  {provider['alias']}: {state}{version}")
    else:
        fallback = (
            " (preferred provider unavailable; used fallback)" if payload["fallback_used"] else ""
        )
        print(
            f"Selected {payload['selected_alias']} for {payload['capability']}"
            f"{fallback}; imported {payload['module_name']}."
        )
    return 0


def _trace(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        suggestions = _name_suggestions(args.name, matches)
        payload = {
            "schema_version": 1,
            "ok": False,
            "query": args.name,
            "error": "unknown or ambiguous alias, import name, or distribution name",
            "suggestions": [item.alias for item in suggestions],
            "trace": [],
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Could not resolve {_terminal_text(args.name)!r} to one AnshPy alias.")
            if suggestions:
                print("Did you mean: " + ", ".join(item.alias for item in suggestions) + "?")
        return 2

    try:
        getattr(anshpy, spec.alias)
    except Exception as error:
        event = next(
            (item for item in reversed(_loader.get_import_trace()) if item.alias == spec.alias),
            None,
        )
        payload = {
            "schema_version": 1,
            "ok": False,
            "alias": spec.alias,
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
            "notes": list(getattr(error, "__notes__", ())),
            "trace": asdict(event) if event is not None else None,
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Import failed for {spec.alias!r}: {_terminal_text(error)}")
            for import_event in (event,) if event is not None else ():
                print(
                    f"{import_event.alias}: {import_event.status} "
                    f"in {import_event.duration_ms:.3f} ms"
                )
            for note in payload["notes"]:
                print(note)
        return 1

    event = next(
        (item for item in reversed(_loader.get_import_trace()) if item.alias == spec.alias),
        None,
    )
    payload = {
        "schema_version": 1,
        "ok": True,
        "trace": asdict(event) if event is not None else None,
    }
    if args.json:
        _emit_json(payload)
    elif event is not None:
        print(f"Loaded {event.alias!r} ({event.module_name}) in {event.duration_ms:.3f} ms.")
    else:
        print(f"{spec.alias!r} was already loaded; no import event was recorded.")
    return 0


def _fingerprint(args: argparse.Namespace) -> int:
    payload: dict[str, Any] = {
        "schema_version": 1,
        "environment": environment_fingerprint(),
    }
    if args.json:
        _emit_json(payload)
    else:
        for key, value in payload["environment"].items():
            print(f"{key}: {value or 'unknown'}")
    return 0


def _plan(args: argparse.Namespace) -> int:
    resolved: list[IntegrationSpec] = []
    missing_names: list[str] = []
    ambiguous_names: dict[str, list[str]] = {}
    missing_suggestions: dict[str, list[str]] = {}
    for name in args.names:
        spec, matches = _resolve_unique(name)
        if spec is None:
            if matches:
                ambiguous_names[name] = [item.alias for item in matches]
            else:
                missing_names.append(name)
                suggestions = _fuzzy_name_matches(name)
                if suggestions:
                    missing_suggestions[name] = [item.alias for item in suggestions]
            continue
        if spec.alias not in {item.alias for item in resolved}:
            resolved.append(spec)

    if missing_names or ambiguous_names:
        payload = {
            "schema_version": 1,
            "ok": False,
            "unknown_names": missing_names,
            "ambiguous_names": ambiguous_names,
            "suggestions": missing_suggestions,
            "executed": False,
        }
        if args.json:
            _emit_json(payload)
        else:
            if missing_names:
                print("Unknown packages or aliases: " + ", ".join(missing_names))
                for name, aliases in missing_suggestions.items():
                    print(f"Did you mean for {name!r}: {', '.join(aliases)}?")
            for name, aliases in ambiguous_names.items():
                print(f"{name!r} matches multiple aliases: {', '.join(aliases)}")
        return 2

    distributions = sorted(
        {spec.distribution_name for spec in resolved if spec.distribution_name is not None},
        key=str.casefold,
    )
    managers = ("pip", "uv") if args.manager == "both" else (args.manager,)
    commands: dict[str, str] = {}
    shell_commands: dict[str, str] = {}
    if distributions:
        for manager in managers:
            command_tokens = (
                ["python", "-m", "pip", "install", *distributions]
                if manager == "pip"
                else ["uv", "add", *distributions]
            )
            commands[manager] = " ".join(command_tokens)
            if args.shell == "powershell":
                quoted = ["'" + token.replace("'", "''") + "'" for token in command_tokens]
                shell_commands[manager] = "& " + " ".join(quoted)
            else:
                shell_commands[manager] = shlex.join(command_tokens)

    payload = {
        "schema_version": 1,
        "ok": True,
        "aliases": [spec.alias for spec in resolved],
        "distributions": distributions,
        "commands": commands,
        "shell": args.shell,
        "shell_commands": shell_commands,
        "executed": False,
        "note": (
            "These commands are suggestions only. AnshPy did not run an installer."
            if commands
            else "The selected integrations are in Python's standard library; nothing to install."
        ),
    }
    if args.json:
        _emit_json(payload)
    elif commands:
        print("Install plan (not executed):")
        for manager, command in shell_commands.items():
            print(f"{manager}: {command}")
    else:
        print(payload["note"])
    return 0


def _snapshot(args: argparse.Namespace) -> int:
    try:
        if args.snapshot_command == "export":
            target = anshpy.catalog.export_snapshot(args.path)
            payload: dict[str, Any] = {
                "schema_version": anshpy.catalog.SNAPSHOT_SCHEMA_VERSION,
                "path": str(target),
                "entries": len(anshpy.catalog.list()),
            }
            if args.json:
                _emit_json(payload)
            else:
                print(f"Exported {payload['entries']} registry entries to {target}")
            return 0
        payload = anshpy.catalog.inspect_snapshot(args.path)
    except (OSError, ValueError) as error:
        if args.json:
            _emit_json(
                {
                    "schema_version": 1,
                    "valid": False,
                    "error_type": type(error).__name__,
                    "error": _terminal_text(error),
                }
            )
        else:
            print(f"Could not inspect registry snapshot: {_terminal_text(error)}")
        return 2
    if args.json:
        _emit_json(payload)
    else:
        print(
            f"Valid AnshPy snapshot schema {payload['schema_version']}: "
            f"{payload['entries']} entries ({payload['standard_library']} standard-library, "
            f"{payload['third_party']} third-party)."
        )
    return 0


def _probe(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        return _resolution_error(args.name, matches, args.json)
    supported_backends = {"torch", "tensorflow", "jax", "cupy"}
    if spec.module_name not in supported_backends:
        payload = {
            "schema_version": 1,
            "alias": spec.alias,
            "backend": spec.module_name,
            "status": "unsupported-backend",
            "devices": [],
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"No accelerator probe is defined for {spec.alias!r} ({spec.module_name}).")
        return 2
    payload = probe_integration(spec)
    payload.setdefault("schema_version", 1)
    if args.json:
        _emit_json(payload)
    else:
        print(f"Accelerator probe for {spec.alias} ({spec.module_name}): {payload['status']}")
        devices = payload.get("devices", [])
        if isinstance(devices, list):
            for device in devices:
                if isinstance(device, dict) and "kind" in device and "name" in device:
                    print(f"  {_terminal_text(device['kind'])}: {_terminal_text(device['name'])}")
        if payload.get("error"):
            print(f"  {_terminal_text(payload['error_type'])}: {_terminal_text(payload['error'])}")
        install_hints = payload.get("install_hints", [])
        if isinstance(install_hints, list):
            for hint in install_hints:
                print(f"  Install: {_terminal_text(hint)}")
        if payload.get("note"):
            print(_terminal_text(payload["note"]))
    return 0


def _provenance(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        return _resolution_error(args.name, matches, args.json)
    try:
        payload = provenance_report(spec)
    except (OSError, RuntimeError, ValueError) as error:
        payload = {
            "schema_version": 1,
            "alias": spec.alias,
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
            "available": False,
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"PyPI provenance lookup failed: {_terminal_text(error)}")
        return 1
    payload.setdefault("schema_version", 1)
    if args.json:
        _emit_json(payload)
    else:
        if payload.get("reason"):
            print(f"No PyPI provenance lookup: {payload['reason']}")
        else:
            print(
                f"PyPI provenance for {spec.distribution_name} "
                f"{_terminal_text(payload.get('version', ''))}"
            )
            artifacts = payload.get("artifacts", [])
            for artifact in artifacts:
                status = (
                    "available"
                    if artifact["available"]
                    else f"not available (HTTP {artifact['status_code']})"
                )
                print(f"  {_terminal_text(artifact['filename'])}: {status}")
                if artifact.get("attestation_count"):
                    print(f"    attestations: {artifact['attestation_count']}")
                for publisher in artifact.get("publishers", []):
                    identity = " / ".join(_terminal_text(value) for value in publisher.values())
                    print(f"    publisher: {identity}")
            if not artifacts:
                print("The latest release has no downloadable files in the PyPI response.")
            print(_terminal_text(payload["note"]))
    return 0


def _advisories(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        return _resolution_error(args.name, matches, args.json)
    try:
        payload = advisory_report(spec)
    except (OSError, RuntimeError, ValueError) as error:
        payload = {
            "schema_version": 1,
            "alias": spec.alias,
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
            "data_available": False,
            "vulnerabilities": [],
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"PyPI advisory lookup failed: {_terminal_text(error)}")
        return 1
    payload.setdefault("schema_version", 1)
    if args.json:
        _emit_json(payload)
    else:
        if payload.get("distribution") is None:
            print(
                f"{spec.alias} is a standard-library integration; "
                "there is no distribution advisory page."
            )
            return 0
        print(f"Advisory links for {spec.distribution_name}:")
        print(f"  PyPI: {payload['pypi_url']}")
        print(f"  OSV:  {payload['osv_url']}")
        vulnerabilities = payload.get("vulnerabilities", [])
        if not payload.get("data_available"):
            print(
                "PyPI advisory data was unavailable; "
                f"{payload.get('reason', 'no vulnerability conclusion can be made.')}"
            )
        elif not vulnerabilities:
            print("No vulnerabilities were reported for the latest release by the PyPI API.")
        for item in vulnerabilities:
            print(
                f"  {_terminal_text(item.get('id', 'Advisory'))}: "
                f"{_terminal_text(item.get('summary', 'No summary available'))}"
            )
            if item.get("link"):
                print(f"    {_terminal_text(item['link'])}")
    return 0


def _security_audit(args: argparse.Namespace) -> int:
    try:
        payload = installed_security_report(max_packages=args.limit)
    except (OSError, RuntimeError, ValueError) as error:
        payload = {
            "schema_version": 1,
            "status": "error",
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Could not audit installed packages: {_terminal_text(error)}")
        return 2

    if args.json:
        _emit_json(payload)
    else:
        summary = payload["summary"]
        print(f"Installed package security audit: {payload['status']}")
        print(
            f"Checked {summary['queried_packages']} of {summary['installed_packages']} installed "
            f"packages; {summary['vulnerable_packages']} packages with "
            f"{summary['findings']} vulnerability finding(s)."
        )
        if (
            summary["partial_packages"]
            or summary["query_errors"]
            or summary["omitted_packages"]
            or summary["omitted_metadata_records"]
            or summary["not_queried_due_to_limit"]
        ):
            print("Some installed package records could not be checked completely.")
        for package in payload["packages"]:
            for finding in package["vulnerabilities"]:
                print(
                    f"- {package['name']} {package['version']}: {finding['id']} ({finding['url']})"
                )
    return 1 if payload["status"] == "partial" else 0


def _conflicts(args: argparse.Namespace) -> int:
    payload = conflicts_report()
    if args.check_dependencies is not None:
        payload["dependency_health"] = _health_check(args.check_dependencies)
    if args.json:
        _emit_json(payload)
    else:
        print(f"AnshPy conflict scan: {payload['status']}")
        if not payload["findings"]:
            print("No filesystem or duplicate distribution metadata conflicts found.")
        for finding in payload["findings"]:
            print(
                f"[{finding['severity']}] {finding['kind']}: "
                f"{_terminal_text(finding.get('module', finding.get('distribution', '')))}"
            )
        if "dependency_health" in payload:
            health = payload["dependency_health"]
            print(f"{health['manager']} dependency check: {health['status']}")
            if health["stdout"]:
                print(_terminal_text(health["stdout"]))
            if health["stderr"]:
                print(_terminal_text(health["stderr"]))
    dependency_failed = payload.get("dependency_health", {}).get("status") not in (
        None,
        "passed",
    )
    return 1 if payload["status"] != "complete" or dependency_failed else 0


def _ecosystem(args: argparse.Namespace) -> int:
    try:
        if args.ecosystem_action == "graph":
            payload = ecosystem_api.graph()
        else:
            payload = ecosystem_api.search(
                args.query,
                kind=args.kind,
                limit=args.limit,
            )
    except (TypeError, ValueError) as error:
        if args.json:
            _emit_json(
                {
                    "schema": "anshpy.ecosystem-error/v1",
                    "status": "error",
                    "error_type": type(error).__name__,
                    "error": _terminal_text(error),
                }
            )
        else:
            print(f"Ecosystem query failed: {_terminal_text(error)}")
        return 2
    if args.json:
        _emit_json(payload)
    elif args.ecosystem_action == "graph":
        print(
            f"Offline ecosystem graph: {len(payload['nodes'])} nodes, "
            f"{len(payload['edges'])} relationships."
        )
    else:
        print(f"{payload['total_matches']} match(es) for {payload['query']!r}:")
        for result in payload["results"]:
            print(f"- [{result['kind']}] {_terminal_text(result['id'])}")
        if payload["omitted_matches"]:
            print(f"... {payload['omitted_matches']} more; increase --limit.")
    return 0


def _performance(args: argparse.Namespace) -> int:
    try:
        payload = performance_report(
            samples=args.samples,
            root_budget_ms=args.root_budget_ms,
            root_memory_budget_kib=args.root_memory_budget_kib,
            alias_budget_ms=args.alias_budget_ms,
            alias_memory_budget_kib=args.alias_memory_budget_kib,
        )
    except (OSError, RuntimeError, ValueError) as error:
        payload = {
            "schema": "anshpy.performance/v1",
            "status": "error",
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Performance benchmark failed: {_terminal_text(error)}")
        return 2
    if args.json:
        _emit_json(payload)
    else:
        print(f"AnshPy import performance: {payload['status']}")
        for scenario in payload["scenarios"]:
            print(
                f"- {scenario['scenario']}: {scenario['import_time_ms']['median']} ms median; "
                f"{scenario['python_allocation_peak_bytes']['median']} Python bytes median"
            )
    return 0 if payload["status"] == "within-budget" else 1


def _migration(args: argparse.Namespace) -> int:
    try:
        payload = (
            migration_api.list_deprecations()
            if args.migration_action == "list"
            else migration_api.scan(args.paths)
        )
    except (OSError, TypeError, ValueError) as error:
        payload = {
            "schema": "anshpy.migration-error/v1",
            "status": "error",
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Migration scan failed: {_terminal_text(error)}")
        return 2
    if args.json:
        _emit_json(payload)
    elif args.migration_action == "list":
        print(f"{payload['count']} deprecated AnshPy alias(es).")
        for item in payload["deprecations"]:
            print(
                f"- {item['alias']} -> {item['replacement_alias']} "
                f"(since {item['deprecated_in']}; removal {item['removal_in'] or 'unscheduled'})"
            )
            print(f"  {_terminal_text(item['migration_note'])}")
    else:
        print(
            f"Migration scan {payload['status']}: {payload['files_scanned']} file(s), "
            f"{len(payload['findings'])} deprecated use(s)."
        )
        for finding in payload["findings"]:
            print(
                f"{finding['path']}:{finding['line']}:{finding['column']}: "
                f"{finding['alias']} -> {finding['replacement_alias']} "
                f"({_terminal_text(finding['migration_note'])})"
            )
    return 1 if payload["status"] == "partial" else 0


def _policy(args: argparse.Namespace) -> int:
    try:
        if args.policy_action == "show":
            payload: dict[str, Any] = {
                **policy_api.load_policy(args.config),
                "available_profiles": list(policy_api.profiles()),
            }
        else:
            payload = policy_api.check(args.aliases, config_path=args.config)
    except (OSError, TypeError, ValueError) as error:
        payload = {
            "schema": "anshpy.policy-error/v1",
            "status": "error",
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Policy check failed: {_terminal_text(error)}")
        return 2
    if args.json:
        _emit_json(payload)
    elif args.policy_action == "show":
        print(f"AnshPy policy profile: {payload['profile']}")
        for key, value in payload["rules"].items():
            print(f"- {key}: {value}")
    else:
        print(
            f"Policy {payload['profile']}: {payload['status']} "
            f"({payload['summary']['compliant']}/{payload['summary']['selected']} compliant)"
        )
        for result in payload["results"]:
            for violation in result["violations"]:
                print(
                    f"- {result['requested_alias']}: {violation['code']}: "
                    f"{_terminal_text(violation['message'])}"
                )
    return 1 if payload.get("status") == "failed" else 0


def _atomic_write_text(path: str | Path, content: str) -> Path:
    import tempfile

    target = Path(path)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, target)
        temporary = None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def _lock(args: argparse.Namespace) -> int:
    try:
        if args.lock_action == "inspect":
            payload = lockfile_api.inspect(args.path)
        elif args.lock_action == "compare":
            payload = lockfile_api.compare(args.path)
        else:
            payload = lockfile_api.export_requirements(args.path)
            content = payload["export"]["content"]
            if args.output is not None:
                target = _atomic_write_text(args.output, content)
                payload["export"]["output_file"] = str(target)
    except (OSError, RuntimeError, TypeError, ValueError) as error:
        payload = {
            "schema": "anshpy.lock-interchange-error/v1",
            "status": "error",
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Lock-file operation failed: {_terminal_text(error)}")
        return 2
    if args.json:
        _emit_json(payload)
    elif args.lock_action == "inspect":
        print(
            f"{payload['format']} input: {payload['status']} ({payload['package_count']} packages)"
        )
        for record in payload["packages"]:
            aliases = ", ".join(record["catalog_aliases"])
            details = [record["name"], record["specifier"] or "(unconstrained)"]
            if record["group"]:
                details.append(f"group={record['group']}")
            if record["marker"]:
                details.append(f"marker={record['marker']}")
            if aliases:
                details.append(f"AnshPy={aliases}")
            print("- " + " | ".join(details))
        for warning in payload["warnings"]:
            print(f"Note: {_terminal_text(warning)}")
        for item in payload["unsupported"]:
            print(f"Skipped: {_terminal_text(item)}")
    elif args.lock_action == "compare":
        print(f"Lock comparison: {payload['status']}")
        for item in payload["comparison"]:
            print(
                f"- {item['alias']}: {item['status']} "
                f"(locked {', '.join(item['locked_versions']) or 'unspecified'}; "
                f"installed {item['installed_version'] or 'no'})"
            )
    elif args.output is not None:
        print(f"Requirements export written to {payload['export']['output_file']}")
        if payload["export"]["omitted_count"]:
            print(
                f"Omitted {payload['export']['omitted_count']} package records; "
                "inspect the JSON report for details"
            )
    else:
        print(payload["export"]["content"], end="")
        if payload["export"]["omitted_count"]:
            print(
                f"Omitted {payload['export']['omitted_count']} package records; "
                "inspect the JSON report for details"
            )
    comparison_failed = args.lock_action == "compare" and any(
        item["status"] in {"version-mismatch", "metadata-error"}
        for item in payload.get("comparison", [])
    )
    return 1 if payload["status"] == "partial" or comparison_failed else 0


def _wheel_check(args: argparse.Namespace) -> int:
    spec, matches = _resolve_unique(args.name)
    if spec is None:
        return _resolution_error(args.name, matches, args.json)
    try:
        payload = wheel_readiness_report(spec, version=args.version)
    except (OSError, RuntimeError, ValueError) as error:
        payload = {
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "status": "error",
            "readiness": "unknown",
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Wheel readiness check failed: {_terminal_text(error)}")
        return 2

    if args.json:
        _emit_json(payload)
    else:
        print(f"Wheel readiness: {payload['readiness']} ({payload['status']})")
        if payload.get("target_version"):
            print(
                f"{payload['distribution']} {payload['target_version']} for "
                f"Python {payload.get('current_python_version', 'current interpreter')}"
            )
        for wheel in payload.get("compatible_wheels", []):
            print(f"- {wheel['filename']} (matched {wheel['matched_tag']})")
        if payload.get("install_hints"):
            for hint in payload["install_hints"]:
                print(f"Install hint: {hint}")
        if payload.get("note"):
            print(_terminal_text(payload["note"]))
        if payload.get("error"):
            print(_terminal_text(payload["error"]))
    return (
        0
        if payload["readiness"] in {"compatible-wheel-available", "standard-library"}
        and payload["status"] in {"complete", "not-applicable"}
        else 1
    )


def _plugins(args: argparse.Namespace) -> int:
    from . import plugins

    try:
        if args.plugins_command == "list":
            records = plugins.list_plugins(args.config)
            payload: dict[str, Any] = {
                "schema_version": 1,
                "plugins": list(records),
                "code_loaded": False,
            }
            if args.json:
                _emit_json(payload)
            elif not records:
                print("No AnshPy integration entry points are installed.")
            else:
                for record in records:
                    state = "allowlisted" if record["allowlisted"] else "blocked"
                    print(
                        f"{_terminal_text(record['id'])} [{state}] -> "
                        f"{_terminal_text(record['value'])}"
                    )
                print("Plugin code was not loaded.")
            return 0

        if args.plugins_command == "audit":
            payload = plugins.audit_plugins(args.config)
            if args.json:
                _emit_json(payload)
            else:
                if not payload["plugins"]:
                    print("No AnshPy integration entry points are installed.")
                for record in payload["plugins"]:
                    print(
                        f"{_terminal_text(record['id'])} "
                        f"[{_terminal_text(record['trust_status'])}; "
                        f"conformance: not checked; provenance: not verified]"
                    )
                if payload["missing_allowlisted"]:
                    print(
                        "Missing allowlisted entry points: "
                        + ", ".join(_terminal_text(item) for item in payload["missing_allowlisted"])
                    )
                print("Plugin code was not loaded.")
            return 0 if not payload["missing_allowlisted"] else 1

        payload = plugins.conformance_report(args.config)
    except Exception as error:
        if args.json:
            _emit_json(
                {
                    "schema_version": 1,
                    "valid": False,
                    "error_type": type(error).__name__,
                    "error": _terminal_text(error),
                    "provider_code_may_have_run": args.plugins_command == "validate",
                }
            )
        else:
            print(f"Plugin configuration or validation failed: {_terminal_text(error)}")
        return 2

    if args.json:
        _emit_json(payload)
    else:
        aliases = ", ".join(payload.get("validated_aliases", [])) or "none"
        print(f"Plugin conformance {payload['status']}; validated aliases: {aliases}")
        if payload["status"] == "failed":
            print(f"{payload.get('error_type')}: {payload.get('error')}")
    return 0 if payload["status"] == "passed" else 2


def _stubs_command(args: argparse.Namespace) -> int:
    target = Path(__file__).with_name("__init__.pyi")
    expected = _stubs.render_init_stub()
    if args.write:
        import tempfile

        temporary_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary_path = Path(stream.name)
                stream.write(expected)
            os.replace(temporary_path, target)
        except OSError as error:
            payload = {
                "schema": "anshpy.stubs/v1",
                "status": "error",
                "path": str(target),
                "error_type": type(error).__name__,
                "error": _terminal_text(error),
            }
            if args.json:
                _emit_json(payload)
            else:
                print(f"Could not write generated stub {target}: {_terminal_text(error)}")
            return 2
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink(missing_ok=True)
                except OSError:
                    pass
        if args.json:
            _emit_json({"schema": "anshpy.stubs/v1", "status": "written", "path": str(target)})
        else:
            print(f"Generated {target}")
        return 0
    try:
        current = target.read_text(encoding="utf-8") if target.exists() else None
    except OSError as error:
        payload = {
            "schema": "anshpy.stubs/v1",
            "status": "error",
            "path": str(target),
            "error_type": type(error).__name__,
            "error": _terminal_text(error),
        }
        if args.json:
            _emit_json(payload)
        else:
            print(f"Could not read generated stub {target}: {_terminal_text(error)}")
        return 2
    if current != expected:
        payload = {"schema": "anshpy.stubs/v1", "status": "stale", "path": str(target)}
        if args.json:
            _emit_json(payload)
        else:
            print(f"Generated stub is missing or stale: {target}; run `anshpy stubs --write`.")
        return 1
    if args.json:
        _emit_json({"schema": "anshpy.stubs/v1", "status": "current", "path": str(target)})
    else:
        print(f"Generated stub is current: {target}")
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = _HelpfulArgumentParser(
        prog="anshpy",
        description="AnshPy environment tools",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  anshpy repl\n"
            "  anshpy catalog search http --tag networking\n"
            "  anshpy plan httpx --manager pip"
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="request JSON output (can appear before or after the command)",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="suppress successful human-readable output; errors remain visible",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="force plain terminal output (plain output is AnshPy's default)",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    repl = subparsers.add_parser(
        "repl", help="open Python with the AnshPy namespace available as `up`"
    )
    repl.add_argument("--quiet", action="store_true", help="suppress the AnshPy welcome banner")
    repl.set_defaults(handler=_repl)

    catalog = subparsers.add_parser(
        "catalog", help="list, search, and inspect the offline integration catalog"
    )
    catalog_subparsers = catalog.add_subparsers(dest="catalog_action", required=True)
    catalog_categories = sorted({spec.category for spec in INTEGRATIONS.values()})

    def positive_integer(value: str) -> int:
        try:
            parsed = int(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError("must be an integer") from error
        if parsed <= 0:
            raise argparse.ArgumentTypeError("must be greater than zero")
        return parsed

    def non_negative_integer(value: str) -> int:
        try:
            parsed = int(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError("must be an integer") from error
        if parsed < 0:
            raise argparse.ArgumentTypeError("must be zero or greater")
        return parsed

    def add_catalog_filters(command: argparse.ArgumentParser) -> None:
        command.add_argument("--category", choices=catalog_categories)
        command.add_argument(
            "--tag", action="append", help="filter by tag; repeat to require multiple tags"
        )
        command.add_argument("--tier", choices=("core", "supported", "experimental"))
        command.add_argument("--source", choices=("standard-library", "third-party"))
        installation_filter = command.add_mutually_exclusive_group()
        installation_filter.add_argument(
            "--installed", action="store_true", help="show only locally installed integrations"
        )
        installation_filter.add_argument(
            "--missing", action="store_true", help="show only missing third-party integrations"
        )
        command.add_argument(
            "--limit", type=positive_integer, help="maximum number of results to display"
        )
        command.add_argument(
            "--offset", type=non_negative_integer, default=0, help="skip this many results"
        )
        command.add_argument(
            "--pager",
            choices=("auto", "always", "never"),
            default="auto",
            help="page long terminal output automatically, force it, or disable it",
        )
        command.add_argument("--json", action="store_true", help="emit machine-readable JSON")

    catalog_list = catalog_subparsers.add_parser("list", help="list catalog integrations")
    add_catalog_filters(catalog_list)
    catalog_list.set_defaults(handler=_catalog)
    catalog_search = catalog_subparsers.add_parser("search", help="search catalog metadata")
    catalog_search.add_argument("query", nargs="?", help="text to match in catalog metadata")
    add_catalog_filters(catalog_search)
    catalog_search.set_defaults(handler=_catalog)
    catalog_info = catalog_subparsers.add_parser("info", help="show details for one integration")
    catalog_info.add_argument("name", help="AnshPy alias, Python import name, or distribution")
    catalog_info.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    catalog_info.set_defaults(handler=_catalog)

    completion = subparsers.add_parser(
        "completion", help="generate, install, or remove shell completion"
    )
    completion.add_argument(
        "action",
        choices=("bash", "zsh", "fish", "powershell", "install", "remove"),
        help="shell to generate, or install/remove an integration",
    )
    completion.add_argument(
        "shell",
        nargs="?",
        choices=("bash", "zsh", "fish", "powershell"),
        help="shell used with install or remove",
    )
    completion.add_argument("--output", help="save the script to a file instead of stdout")
    completion.add_argument(
        "--profile", help="shell startup file to update (PowerShell: pass $PROFILE)"
    )
    completion.add_argument(
        "--force", action="store_true", help="replace an existing generated or unmanaged file"
    )
    completion.set_defaults(handler=_completion)

    check = subparsers.add_parser(
        "check", help="run a read-only environment and import-conflict preflight"
    )
    check.add_argument(
        "names",
        nargs="*",
        help="optional required aliases, import names, or distributions to verify are installed",
    )
    check.add_argument(
        "--check",
        choices=("pip", "uv"),
        help="also run the selected package manager's read-only dependency check",
    )
    check.add_argument(
        "--policy", action="store_true", help="evaluate the selected integrations against policy"
    )
    check.add_argument(
        "--policy-config", help="policy configuration path (requires --policy)"
    )
    check.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    check.set_defaults(handler=_check)

    init = subparsers.add_parser(
        "init", help="create an AnshPy demo script or starter project"
    )
    init.add_argument("directory", nargs="?", default=".", help="target directory (default: .)")
    init.add_argument(
        "--template",
        choices=("script", "project", "package"),
        default="script",
        help="generate a demo script, simple project, or packaged app scaffold",
    )
    init.add_argument("--force", action="store_true", help="replace an existing demo script")
    init.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    init.set_defaults(handler=_init)

    doctor = subparsers.add_parser("doctor", help="show a read-only environment report")
    doctor.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    doctor.add_argument(
        "--check",
        choices=("pip", "uv"),
        help="run the selected package manager's read-only dependency check",
    )
    doctor.set_defaults(handler=_doctor)

    conflicts = subparsers.add_parser(
        "conflicts",
        help="find possible import shadowing and duplicate distribution metadata",
    )
    conflicts.add_argument("--json", action="store_true")
    conflicts.add_argument(
        "--check-dependencies",
        choices=("pip", "uv"),
        help="also run the selected package manager's read-only dependency check",
    )
    conflicts.set_defaults(handler=_conflicts)

    ecosystem_parser = subparsers.add_parser(
        "ecosystem", help="search or export the offline integration relationship graph"
    )
    ecosystem_subparsers = ecosystem_parser.add_subparsers(dest="ecosystem_action", required=True)
    ecosystem_search = ecosystem_subparsers.add_parser(
        "search", help="search integration, module, distribution, category, or capability nodes"
    )
    ecosystem_search.add_argument("query", nargs="?", default="")
    ecosystem_search.add_argument(
        "--kind",
        choices=(
            "integration",
            "module",
            "distribution",
            "category",
            "capability",
            "deprecated-alias",
        ),
    )
    ecosystem_search.add_argument("--limit", type=int, default=50)
    ecosystem_search.add_argument("--json", action="store_true")
    ecosystem_search.set_defaults(handler=_ecosystem)
    ecosystem_graph = ecosystem_subparsers.add_parser(
        "graph", help="emit the complete offline integration relationship graph"
    )
    ecosystem_graph.add_argument("--json", action="store_true")
    ecosystem_graph.set_defaults(handler=_ecosystem)

    performance = subparsers.add_parser(
        "performance", help="measure package import time and Python allocation budgets"
    )
    performance.add_argument("--samples", type=int, default=5)
    performance.add_argument("--root-budget-ms", type=float, default=250.0)
    performance.add_argument("--root-memory-budget-kib", type=int, default=8192)
    performance.add_argument("--alias-budget-ms", type=float, default=500.0)
    performance.add_argument("--alias-memory-budget-kib", type=int, default=16384)
    performance.add_argument("--json", action="store_true")
    performance.set_defaults(handler=_performance)

    migration = subparsers.add_parser(
        "migrate", help="list alias migration guidance or scan source for deprecated uses"
    )
    migration_subparsers = migration.add_subparsers(dest="migration_action", required=True)
    migration_list = migration_subparsers.add_parser(
        "list", help="list all deprecated aliases and their replacements"
    )
    migration_list.add_argument("--json", action="store_true")
    migration_list.set_defaults(handler=_migration)
    migration_scan = migration_subparsers.add_parser(
        "scan", help="statically find deprecated AnshPy alias uses in Python files"
    )
    migration_scan.add_argument("paths", nargs="*", default=["."])
    migration_scan.add_argument("--json", action="store_true")
    migration_scan.set_defaults(handler=_migration)

    policy_parser = subparsers.add_parser(
        "policy", help="inspect or enforce a local AnshPy team policy profile"
    )
    policy_subparsers = policy_parser.add_subparsers(dest="policy_action", required=True)
    policy_show = policy_subparsers.add_parser("show", help="show active rules and profiles")
    policy_show.add_argument("--config", help="pyproject.toml policy configuration path")
    policy_show.add_argument("--json", action="store_true")
    policy_show.set_defaults(handler=_policy)
    policy_check = policy_subparsers.add_parser(
        "check", help="evaluate selected AnshPy aliases against the active profile"
    )
    policy_check.add_argument("aliases", nargs="+", help="catalog aliases to evaluate")
    policy_check.add_argument("--config", help="pyproject.toml policy configuration path")
    policy_check.add_argument("--json", action="store_true")
    policy_check.set_defaults(handler=_policy)

    lock_parser = subparsers.add_parser(
        "lock", help="inspect, compare, or export local Python dependency files"
    )
    lock_subparsers = lock_parser.add_subparsers(dest="lock_action", required=True)
    lock_inspect = lock_subparsers.add_parser(
        "inspect", help="normalize supported dependency and lock formats without installing"
    )
    lock_inspect.add_argument("path", help="requirements, pyproject, or lock file")
    lock_inspect.add_argument("--json", action="store_true")
    lock_inspect.set_defaults(handler=_lock)
    lock_compare = lock_subparsers.add_parser(
        "compare", help="compare catalog package pins with locally installed versions"
    )
    lock_compare.add_argument("path", help="dependency or lock file")
    lock_compare.add_argument("--json", action="store_true")
    lock_compare.set_defaults(handler=_lock)
    lock_export = lock_subparsers.add_parser(
        "export", help="export supported pins as requirements syntax and report omissions"
    )
    lock_export.add_argument("path", help="dependency or lock file")
    lock_export.add_argument("--output", help="write the requirements output to this path")
    lock_export.add_argument("--json", action="store_true")
    lock_export.set_defaults(handler=_lock)

    explain = subparsers.add_parser("explain", help="explain an alias or package name")
    explain.add_argument("name", help="AnshPy alias, Python import name, or distribution name")
    explain.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    explain.set_defaults(handler=_explain)

    diagnose = subparsers.add_parser(
        "diagnose",
        help="import one integration, identify failures, and show a repair plan",
    )
    diagnose.add_argument("name", help="AnshPy alias, Python import name, or distribution name")
    diagnose.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    diagnose.set_defaults(handler=_diagnose)

    passport = subparsers.add_parser(
        "passport", help="show a structured integration profile and data coverage"
    )
    passport.add_argument("name", help="AnshPy alias, Python import name, or distribution name")
    passport.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    passport.set_defaults(handler=_passport)

    capabilities = subparsers.add_parser(
        "capabilities", help="discover and explicitly select installed providers"
    )
    capability_subparsers = capabilities.add_subparsers(dest="capabilities_command", required=True)
    capabilities_list = capability_subparsers.add_parser(
        "list", help="list capability names without importing providers"
    )
    capabilities_list.add_argument("--json", action="store_true")
    capabilities_list.set_defaults(handler=_capabilities)
    capabilities_inspect = capability_subparsers.add_parser(
        "inspect", help="show providers and installed versions without importing them"
    )
    capabilities_inspect.add_argument("name", help="capability name")
    capabilities_inspect.add_argument("--json", action="store_true")
    capabilities_inspect.set_defaults(handler=_capabilities)
    capabilities_resolve = capability_subparsers.add_parser(
        "resolve", help="select and import one installed provider"
    )
    capabilities_resolve.add_argument("name", help="capability name")
    capabilities_resolve.add_argument("--prefer", help="preferred provider alias")
    capabilities_resolve.add_argument("--json", action="store_true")
    capabilities_resolve.set_defaults(handler=_capabilities)

    trace = subparsers.add_parser("trace", help="import one integration and report its load time")
    trace.add_argument("name", help="AnshPy alias, Python import name, or distribution name")
    trace.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    trace.set_defaults(handler=_trace)

    fingerprint = subparsers.add_parser(
        "fingerprint", help="print a reproducibility-focused environment fingerprint"
    )
    fingerprint.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    fingerprint.set_defaults(handler=_fingerprint)

    environment = subparsers.add_parser(
        "environment", help="capture or compare local environment snapshots"
    )
    environment_subparsers = environment.add_subparsers(dest="environment_action", required=True)
    environment_capture = environment_subparsers.add_parser(
        "capture", help="write a local environment snapshot without importing integrations"
    )
    environment_capture.add_argument("path", help="output JSON file")
    environment_capture.add_argument("--json", action="store_true")
    environment_capture.set_defaults(handler=_environment_command)
    environment_compare = environment_subparsers.add_parser(
        "compare", help="compare two validated local environment snapshots"
    )
    environment_compare.add_argument("before", help="baseline snapshot file")
    environment_compare.add_argument("after", help="new snapshot file")
    environment_compare.add_argument("--json", action="store_true")
    environment_compare.set_defaults(handler=_environment_command)

    plan = subparsers.add_parser(
        "plan", help="show install commands for aliases or packages without executing them"
    )
    plan.add_argument("names", nargs="+", help="aliases, import names, or distributions")
    plan.add_argument("--manager", choices=("pip", "uv", "both"), default="both")
    plan.add_argument(
        "--shell",
        choices=("posix", "powershell"),
        default="posix",
        help="render copy-ready shell commands",
    )
    plan.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    plan.set_defaults(handler=_plan)

    snapshot = subparsers.add_parser(
        "snapshot", help="export or inspect an offline registry snapshot"
    )
    snapshot_subparsers = snapshot.add_subparsers(dest="snapshot_command", required=True)
    snapshot_export = snapshot_subparsers.add_parser(
        "export", help="write the current registry to JSON"
    )
    snapshot_export.add_argument("path", help="output JSON file")
    snapshot_export.add_argument("--json", action="store_true")
    snapshot_export.set_defaults(handler=_snapshot)
    snapshot_inspect = snapshot_subparsers.add_parser("inspect", help="validate a local snapshot")
    snapshot_inspect.add_argument("path", help="snapshot JSON file")
    snapshot_inspect.add_argument("--json", action="store_true")
    snapshot_inspect.set_defaults(handler=_snapshot)

    probe = subparsers.add_parser(
        "probe", help="explicitly check for visible GPU/accelerator devices"
    )
    probe.add_argument("name", help="AnshPy alias or upstream package name")
    probe.add_argument("--json", action="store_true")
    probe.set_defaults(handler=_probe)

    provenance = subparsers.add_parser("provenance", help="display PyPI provenance metadata")
    provenance.add_argument("name", help="AnshPy alias or upstream package name")
    provenance.add_argument("--json", action="store_true")
    provenance.set_defaults(handler=_provenance)

    advisories = subparsers.add_parser(
        "advisories", help="show PyPI vulnerability data and advisory links"
    )
    advisories.add_argument("name", help="AnshPy alias or upstream package name")
    advisories.add_argument("--json", action="store_true")
    advisories.set_defaults(handler=_advisories)

    security = subparsers.add_parser(
        "security", help="audit installed distributions against the OSV vulnerability database"
    )
    security_subparsers = security.add_subparsers(dest="security_action", required=True)
    security_audit = security_subparsers.add_parser(
        "audit", help="query OSV for installed package names and versions"
    )
    security_audit.add_argument(
        "--limit",
        type=int,
        default=2_000,
        help="maximum installed packages to query (1 to 5000; default: 2000)",
    )
    security_audit.add_argument("--json", action="store_true")
    security_audit.set_defaults(handler=_security_audit)

    wheels = subparsers.add_parser(
        "wheel", help="check release wheels against the current Python and platform"
    )
    wheel_subparsers = wheels.add_subparsers(dest="wheel_action", required=True)
    wheel_check = wheel_subparsers.add_parser(
        "check", help="query PyPI for compatible wheels and source distributions"
    )
    wheel_check.add_argument("name", help="AnshPy alias, import name, or distribution name")
    wheel_check.add_argument("--version", help="release version (defaults to installed/latest)")
    wheel_check.add_argument("--json", action="store_true")
    wheel_check.set_defaults(handler=_wheel_check)

    plugin_parser = subparsers.add_parser(
        "plugins", help="inspect and validate allowlisted plugins"
    )
    plugin_subparsers = plugin_parser.add_subparsers(dest="plugins_command", required=True)
    plugin_list = plugin_subparsers.add_parser(
        "list", help="list metadata without loading plugin code"
    )
    plugin_list.add_argument("--config", help="pyproject.toml or .anshpy.toml configuration path")
    plugin_list.add_argument("--json", action="store_true")
    plugin_list.set_defaults(handler=_plugins)
    plugin_audit = plugin_subparsers.add_parser(
        "audit", help="report plugin metadata, allowlisting, and verification gaps"
    )
    plugin_audit.add_argument("--config", help="pyproject.toml or .anshpy.toml configuration path")
    plugin_audit.add_argument("--json", action="store_true")
    plugin_audit.set_defaults(handler=_plugins)
    plugin_validate = plugin_subparsers.add_parser(
        "validate", help="load allowlisted providers and validate them"
    )
    plugin_validate.add_argument(
        "--config", help="pyproject.toml or .anshpy.toml configuration path"
    )
    plugin_validate.add_argument("--json", action="store_true")
    plugin_validate.set_defaults(handler=_plugins)

    stubs = subparsers.add_parser("stubs", help="check or generate package alias stubs")
    stub_action = stubs.add_mutually_exclusive_group(required=True)
    stub_action.add_argument("--check", action="store_true", help="check the checked-in stub")
    stub_action.add_argument("--write", action="store_true", help="write the generated stub")
    stubs.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    stubs.set_defaults(handler=_stubs_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the AnshPy CLI and return its exit status."""
    parser = _parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    global_json = False
    global_quiet = False
    global_no_color = False
    parse_args: list[str] = []
    options_enabled = True
    for token in raw_args:
        if options_enabled and token == "--":
            options_enabled = False
            parse_args.append(token)
        elif options_enabled and token == "--json":
            global_json = True
        elif options_enabled and token == "--quiet":
            global_quiet = True
        elif options_enabled and token == "--no-color":
            global_no_color = True
        else:
            parse_args.append(token)
    args = parser.parse_args(parse_args)
    if global_json and args.command in {"completion", "repl"}:
        parser.error(f"--json is not supported by the {args.command} command")
    args.json = global_json or bool(getattr(args, "json", False))
    args.quiet = global_quiet or bool(getattr(args, "quiet", False))
    args.no_color = global_no_color or bool(getattr(args, "no_color", False))
    handler = cast(Callable[[argparse.Namespace], int], getattr(args, "handler"))
    if args.command in {"repl", "completion"} or args.json or not args.quiet:
        return handler(args)
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        result = handler(args)
    if result != 0:
        error_output = captured.getvalue()
        if error_output:
            print(error_output, end="", file=sys.stderr)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
