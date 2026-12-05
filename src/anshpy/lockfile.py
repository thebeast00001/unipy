"""Read and compare common Python dependency and lock formats, without installing."""

from __future__ import annotations

import json
import re
import tomllib
from collections import defaultdict
from collections.abc import Iterable, Mapping
from importlib import metadata
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from ._registry import INTEGRATIONS

_MAX_FILE_BYTES = 10_000_000
_MAX_REQUIREMENT_FILES = 100
_MAX_PACKAGES = 50_000
_MAX_GROUP_DEPTH = 20
_MAX_NAME = 200
_NAME_RE = re.compile(r"[A-Za-z0-9]+(?:[-_.]+[A-Za-z0-9]+)*\Z")
_REQ_NAME_RE = re.compile(
    r"^\s*(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(?:\[(?P<extras>[A-Za-z0-9._, -]+)\])?(?P<tail>.*)$"
)
_PEP508_MARKER_VARS = {
    "python_version",
    "python_full_version",
    "os_name",
    "sys_platform",
    "platform_release",
    "platform_system",
    "platform_version",
    "platform_machine",
    "platform_python_implementation",
    "implementation_name",
    "implementation_version",
    "extra",
    "extras",
    "dependency_groups",
}
_MARKER_TOKEN_RE = re.compile(
    r"\s*(?:(and|or|not\s+in|in|===|==|!=|<=|>=|~=|<|>|\(|\))|"
    r"([A-Za-z_][A-Za-z0-9_]*)|('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"))"
)
_FALLBACK_VERSION = re.compile(
    r"v?(?:\d+!)?\d+(?:\.\d+)*(?:\.(?:\*|\d+))?"
    r"(?:(?:a|b|rc|alpha|beta|c|pre|preview|post|rev|r|dev)[-_.]?\d*|-\d+)?"
    r"(?:\+[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*)?\Z",
    re.IGNORECASE,
)
LockFormat = Literal["requirements", "pyproject", "uv", "poetry", "pipfile", "pylock"]


def _normalize_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _aliases_by_distribution() -> dict[str, list[str]]:
    aliases: dict[str, list[str]] = defaultdict(list)
    for spec in INTEGRATIONS.values():
        if spec.distribution_name is not None:
            aliases[_normalize_name(spec.distribution_name)].append(spec.alias)
    return {name: sorted(items) for name, items in aliases.items()}


_ALIASES_BY_DISTRIBUTION = _aliases_by_distribution()


def _record(
    name: object,
    *,
    version: object = None,
    specifier: object = None,
    marker: object = None,
    extras: object = None,
    group: str | None = None,
    role: Literal["requirement", "constraint"] = "requirement",
    hashes_present: bool = False,
    hash_algorithms: list[str] | None = None,
    source_kind: str | None = None,
    requires_python: str | None = None,
    export_supported: bool = True,
) -> dict[str, Any]:
    if not isinstance(name, str) or len(name) > _MAX_NAME or _NAME_RE.fullmatch(name) is None:
        raise ValueError("dependency has an invalid package name")
    if version is not None and (
        not isinstance(version, str)
        or not version.strip()
        or len(version) > 500
        or not version.isprintable()
        or not _valid_version(version)
    ):
        raise ValueError(f"dependency {name!r} has an invalid version")
    if specifier is not None and (
        not isinstance(specifier, str) or len(specifier) > 1_000 or not specifier.isprintable()
    ):
        raise ValueError(f"dependency {name!r} has an invalid version constraint")
    if marker is not None and (
        not isinstance(marker, str) or len(marker) > 2_000 or not marker.isprintable()
    ):
        raise ValueError(f"dependency {name!r} has an invalid marker")
    normalized_marker = marker.strip() if isinstance(marker, str) else None
    if normalized_marker is not None and not _valid_marker(normalized_marker):
        raise ValueError(f"dependency {name!r} has an invalid marker expression")
    if requires_python is not None and (
        not isinstance(requires_python, str)
        or len(requires_python) > 1_000
        or not requires_python.isprintable()
    ):
        raise ValueError(f"dependency {name!r} has an invalid Python version constraint")
    if role not in {"requirement", "constraint"}:
        raise ValueError(f"dependency {name!r} has an invalid record role")
    pinned_version = version
    if pinned_version is None and isinstance(specifier, str):
        exact_pin = re.fullmatch(r"==([^,*\s]+)", specifier.strip())
        if exact_pin is not None:
            pinned_version = exact_pin.group(1)
    if extras is None:
        normalized_extras: list[str] = []
    elif isinstance(extras, str):
        normalized_extras = [extras]
    elif isinstance(extras, list) and all(isinstance(item, str) for item in extras):
        normalized_extras = extras
    else:
        raise ValueError(f"dependency {name!r} has malformed extras")
    if any(_NAME_RE.fullmatch(item) is None for item in normalized_extras):
        raise ValueError(f"dependency {name!r} has malformed extras")
    if any(not item or not item.isprintable() or len(item) > 200 for item in normalized_extras):
        raise ValueError(f"dependency {name!r} has malformed extras")
    normalized_name = _normalize_name(name)
    return {
        "name": name,
        "normalized_name": normalized_name,
        "version": pinned_version,
        "specifier": f"=={pinned_version}" if pinned_version is not None else specifier,
        "marker": normalized_marker,
        "extras": sorted(set(normalized_extras)),
        "group": group,
        "role": role,
        "hashes_present": hashes_present,
        "hash_algorithms": sorted(set(hash_algorithms or [])),
        "source_kind": source_kind,
        "requires_python": requires_python,
        "export_supported": export_supported,
        "catalog_aliases": _ALIASES_BY_DISTRIBUTION.get(normalized_name, []),
    }


def _extend_bounded(
    destination: list[dict[str, Any]],
    records: Iterable[dict[str, Any]],
    *,
    field: str,
) -> None:
    for record in records:
        destination.append(record)
        if len(destination) > _MAX_PACKAGES:
            raise ValueError(f"{field} exceeded 50,000 package records")


def _valid_marker(marker: str) -> bool:
    """Conservatively validate a PEP 508 / PEP 751 marker without dependencies."""
    tokens = _marker_tokens(marker)
    if tokens is None:
        return False
    index = 0
    nesting = 0

    def atom() -> bool:
        nonlocal index, nesting
        if index >= len(tokens):
            return False
        token = tokens[index]
        if token == "(":
            nesting += 1
            if nesting > 50:
                return False
            index += 1
            if not expression() or index >= len(tokens) or tokens[index] != ")":
                return False
            index += 1
            nesting -= 1
            return True
        if token.startswith(("'", '"')):
            index += 1
            return True
        if token in _PEP508_MARKER_VARS:
            index += 1
            return True
        return False

    def comparison() -> bool:
        nonlocal index
        if not atom() or index >= len(tokens):
            return False
        operator = tokens[index]
        if operator not in {"===", "==", "!=", "<=", ">=", "~=", "<", ">", "in", "not in"}:
            return False
        index += 1
        return atom()

    def conjunction() -> bool:
        nonlocal index
        if not comparison():
            return False
        while index < len(tokens) and tokens[index] == "and":
            index += 1
            if not comparison():
                return False
        return True

    def expression() -> bool:
        nonlocal index
        if not conjunction():
            return False
        while index < len(tokens) and tokens[index] == "or":
            index += 1
            if not conjunction():
                return False
        return True

    return expression() and index == len(tokens)


def _marker_tokens(marker: str) -> list[str] | None:
    tokens: list[str] = []
    position = 0
    while position < len(marker):
        match = _MARKER_TOKEN_RE.match(marker, position)
        if match is None:
            return None
        operator, identifier, quoted = match.groups()
        tokens.append(operator or identifier or quoted or "")
        position = match.end()
    return tokens or None


def _uses_lock_only_markers(marker: str) -> bool:
    tokens = _marker_tokens(marker)
    return tokens is None or any(token in {"extras", "dependency_groups"} for token in tokens)


def _valid_specifier_set(specifier: str) -> bool:
    """Validate common PEP 440 constraints, using packaging when available."""
    try:
        from packaging.specifiers import InvalidSpecifier, SpecifierSet
    except ImportError:
        parts = specifier.split(",")
        if not parts or any(not part.strip() for part in parts):
            return False
        for part in parts:
            match = re.fullmatch(r"\s*(===|==|~=|!=|<=|>=|<|>)\s*(\S+)\s*", part)
            if match is None:
                return False
            operator, version = match.groups()
            if operator == "===" and version:
                continue
            if _FALLBACK_VERSION.fullmatch(version) is None:
                return False
            if "*" in version and operator not in {"==", "!="}:
                return False
            if operator == "~=" and len(re.findall(r"\d+", version.partition("+")[0])) < 2:
                return False
        return True
    try:
        SpecifierSet(specifier)
    except InvalidSpecifier:
        return False
    return True


def _valid_version(version: str) -> bool:
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:
        return _FALLBACK_VERSION.fullmatch(version) is not None
    try:
        Version(version)
    except InvalidVersion:
        return False
    return True


def _versions_equal(left: str, right: str) -> bool:
    try:
        from packaging.version import InvalidVersion, Version
    except ImportError:
        return left == right
    try:
        return Version(left) == Version(right)
    except InvalidVersion:
        return left == right


def _strip_inline_comment(line: str) -> str:
    quote: str | None = None
    escaped = False
    for index, character in enumerate(line):
        if escaped:
            escaped = False
            continue
        if character == "\\" and quote is not None:
            escaped = True
            continue
        if character in {"'", '"'}:
            if quote is None:
                quote = character
            elif quote == character:
                quote = None
            continue
        if character == "#" and quote is None and index > 0 and line[index - 1].isspace():
            return line[:index].rstrip()
    return line


def _json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _parse_requirement_line(
    raw_line: str,
    *,
    group: str | None,
    role: Literal["requirement", "constraint"] = "requirement",
) -> tuple[dict[str, Any] | None, str | None, str | None]:
    line = raw_line.strip()
    if not line or line.startswith("#"):
        return None, None, None
    line = _strip_inline_comment(line).strip()
    if line.startswith("--hash"):
        return None, "option", None
    hash_matches = list(re.finditer(r"(?:^|\s)--hash(?:=|\s+)([^\s]+)", line))
    hash_algorithms = sorted(
        {
            match.group(1).partition(":")[0].casefold()
            for match in hash_matches
            if ":" in match.group(1)
        }
    )
    hashes = bool(hash_matches)
    line = re.sub(r"(?:^|\s)--hash(?:=|\s+)[^\s]+", "", line).strip()
    match = _REQ_NAME_RE.match(line)
    if match is None:
        return None, "unsupported", None
    name = match.group("name")
    extras = [item.strip() for item in (match.group("extras") or "").split(",") if item.strip()]
    tail = match.group("tail").strip()
    if ";" in tail:
        constraint, marker = (part.strip() for part in tail.split(";", maxsplit=1))
    else:
        constraint, marker = tail, None
    if marker is not None and not _valid_marker(marker):
        return None, "unsupported", None
    if constraint.startswith("@"):  # Do not copy URLs, credentials, or VCS references.
        if not constraint[1:].strip():
            return None, "unsupported", None
        return (
            _record(
                name,
                marker=marker,
                extras=extras,
                group=group,
                role=role,
                hashes_present=hashes,
                hash_algorithms=hash_algorithms,
                source_kind="direct-reference",
                export_supported=False,
            ),
            "direct-reference",
            None,
        )
    if constraint and not re.fullmatch(
        r"(?:===|==|~=|!=|<=|>=|<|>)[^\s,]+"
        r"(?:\s*,\s*(?:===|==|~=|!=|<=|>=|<|>)[^\s,]+)*",
        constraint,
    ):
        return None, "unsupported", None
    if constraint and not _valid_specifier_set(constraint):
        return None, "unsupported", None
    return (
        _record(
            name,
            specifier=constraint or None,
            marker=marker,
            extras=extras,
            group=group,
            role=role,
            hashes_present=hashes,
            hash_algorithms=hash_algorithms,
        ),
        None,
        None,
    )


def _parse_requirements(
    path: Path,
    first_content: bytes,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    unsupported: list[str] = []
    visited: set[Path] = set()
    files_read = 0
    bytes_read = 0
    package_limit_hit = False
    try:
        root_dir = path.resolve(strict=True).parent
    except OSError:
        root_dir = path.absolute().parent

    def read_file(
        current: Path,
        *,
        depth: int = 0,
        role: Literal["requirement", "constraint"] = "requirement",
        initial: bool = False,
    ) -> None:
        nonlocal files_read, bytes_read, package_limit_hit
        if package_limit_hit:
            return
        if depth > 10:
            unsupported.append("requirements include depth exceeded 10")
            return
        try:
            candidate = current.resolve(strict=False)
            if not candidate.is_relative_to(root_dir):
                unsupported.append(
                    f"requirements include escaped the input directory: {current.name}"
                )
                return
            resolved = current.resolve(strict=True)
            if not resolved.is_relative_to(root_dir):
                unsupported.append(
                    f"requirements include escaped the input directory: {current.name}"
                )
                return
            if resolved in visited:
                warnings.append(f"requirements include cycle skipped: {current.name}")
                return
            if files_read >= _MAX_REQUIREMENT_FILES:
                unsupported.append("requirements file count exceeded 100")
                return
            raw = first_content if initial else resolved.read_bytes()
        except OSError:
            unsupported.append(f"requirements include could not be read: {current.name}")
            return
        if len(raw) > _MAX_FILE_BYTES or bytes_read + len(raw) > _MAX_FILE_BYTES:
            unsupported.append("requirements input exceeded the 10 MB total size limit")
            return
        visited.add(resolved)
        files_read += 1
        bytes_read += len(raw)
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            unsupported.append(f"requirements file is not UTF-8: {current.name}")
            return
        logical_lines: list[tuple[int, str]] = []
        pending = ""
        pending_line = 1
        for line_number, physical_line in enumerate(content.splitlines(), start=1):
            if not pending:
                pending_line = line_number
            if physical_line.rstrip().endswith("\\"):
                pending += physical_line.rstrip()[:-1] + " "
                continue
            logical_lines.append((pending_line, pending + physical_line))
            pending = ""
        if pending:
            unsupported.append(f"unterminated line continuation: {current.name}:{pending_line}")
        for line_number, raw_line in logical_lines:
            if len(records) >= _MAX_PACKAGES:
                if not package_limit_hit:
                    unsupported.append("package count exceeded 50,000")
                package_limit_hit = True
                return
            line = _strip_inline_comment(raw_line).strip()
            include_match = re.match(
                r"^(?:-r\s+|--requirement(?:=|\s+)|-c\s+|--constraint(?:=|\s+))(.+)$",
                line,
            )
            compact_include = re.match(r"^(-r|-c)(.+)$", line)
            if include_match is not None or compact_include is not None:
                if include_match is not None:
                    include = include_match.group(1).strip()
                    is_constraint = line.startswith(("-c ", "--constraint"))
                else:
                    assert compact_include is not None
                    include = compact_include.group(2).strip()
                    is_constraint = compact_include.group(1) == "-c"
                if include.startswith(("http:", "https:", "git+")):
                    unsupported.append(f"remote include skipped at {current.name}:{line_number}")
                else:
                    if len(include) >= 2 and include[0] == include[-1] and include[0] in "'\"":
                        include = include[1:-1]
                    windows_include = PureWindowsPath(include)
                    if (
                        Path(include).is_absolute()
                        or windows_include.is_absolute()
                        or bool(windows_include.drive)
                        or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", include) is not None
                    ):
                        unsupported.append(
                            f"absolute or remote include skipped at {current.name}:{line_number}"
                        )
                        continue
                    child_role: Literal["requirement", "constraint"] = (
                        "constraint" if is_constraint or role == "constraint" else "requirement"
                    )
                    read_file(
                        resolved.parent / include,
                        depth=depth + 1,
                        role=child_role,
                    )
                continue
            if line.startswith(("--index-url", "--extra-index-url", "--find-links")):
                warnings.append(
                    f"index or find-links option not represented: {current.name}:{line_number}"
                )
                continue
            if line.startswith(("-e ", "--editable ", "--require-hashes")):
                unsupported.append(
                    f"editable or hash-only option not normalized: {current.name}:{line_number}"
                )
                continue
            if line.startswith("--hash"):
                unsupported.append(
                    f"standalone hash option is not attached to a package: "
                    f"{current.name}:{line_number}"
                )
                continue
            if line.startswith("-") and not line.startswith("--hash"):
                unsupported.append(
                    f"pip option may change resolution or installation: "
                    f"{current.name}:{line_number}"
                )
                continue
            try:
                record, issue, _ = _parse_requirement_line(
                    raw_line,
                    group=current.name,
                    role=role,
                )
            except ValueError:
                unsupported.append(f"malformed requirements entry: {current.name}:{line_number}")
                continue
            if issue == "option":
                continue
            if issue == "direct-reference":
                warnings.append(f"direct reference location omitted: {current.name}:{line_number}")
            elif issue is not None:
                unsupported.append(f"unsupported requirements syntax: {current.name}:{line_number}")
            if record is not None:
                record["line"] = line_number
                record["source_file"] = resolved.relative_to(root_dir).as_posix()
                records.append(record)

    read_file(path, initial=True)
    return records[:_MAX_PACKAGES], warnings, unsupported


def _mapping(value: object, *, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"lock file field {field!r} must be a table")
    return value


def _string(value: object, *, field: str, optional: bool = False) -> str | None:
    if optional and value is None:
        return None
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 2_000
        or not value.isprintable()
    ):
        raise ValueError(f"lock file field {field!r} must be a non-empty string")
    return value


def _parse_pep508(value: object, *, group: str | None) -> dict[str, Any]:
    raw = _string(value, field="dependency")
    assert raw is not None
    record, issue, _ = _parse_requirement_line(raw, group=group)
    if issue not in {None, "direct-reference"} or record is None:
        raise ValueError("dependency uses unsupported PEP 508 syntax")
    return record


def _package_records(
    raw_packages: object,
    *,
    field: str,
    group_field: str | None = None,
    marker_field: str | None = None,
    source_field: str | None = None,
    python_field: str | None = None,
) -> list[dict[str, Any]]:
    if not isinstance(raw_packages, list) or len(raw_packages) > _MAX_PACKAGES:
        raise ValueError(f"lock file field {field!r} must be a bounded package array")
    records: list[dict[str, Any]] = []
    for position, raw in enumerate(raw_packages):
        item = _mapping(raw, field=f"{field}[{position}]")
        name = _string(item.get("name"), field=f"{field}[{position}].name")
        version = _string(item.get("version"), field=f"{field}[{position}].version", optional=True)
        marker_value = item.get(marker_field or "marker")
        markers: list[str | None]
        if marker_value is None:
            markers = [None]
        elif isinstance(marker_value, str):
            markers = [marker_value]
        elif (
            marker_field == "resolution-markers"
            and isinstance(marker_value, list)
            and all(isinstance(value, str) for value in marker_value)
        ):
            markers = marker_value or [None]
        else:
            raise ValueError(
                f"lock file field {field}[{position}].{marker_field or 'marker'} is malformed"
            )
        markers = [
            _string(marker, field=f"{field}[{position}].{marker_field or 'marker'}", optional=True)
            for marker in markers
        ]
        groups = item.get(group_field, []) if group_field else []
        if groups is None:
            groups = []
        if not isinstance(groups, list) or any(not isinstance(group, str) for group in groups):
            raise ValueError(f"lock file field {field}[{position}].{group_field} is malformed")
        use_groups = groups or [None]
        if len(use_groups) * len(markers) > _MAX_PACKAGES - len(records):
            raise ValueError("expanded lock records exceeded 50,000")
        source_kind: str | None = None
        source = item.get(source_field) if source_field else None
        if source is not None and not isinstance(source, Mapping):
            raise ValueError(f"lock file field {field}[{position}].{source_field} must be a table")
        if isinstance(source, Mapping):
            source_type = source.get("type")
            if source_type in {"git", "directory", "url", "file"}:
                source_kind = "direct-reference"
            elif source_type is not None:
                source_kind = "registry"
            for key, value in source.items():
                if value and key in {"git", "directory", "editable", "virtual", "archive"}:
                    source_kind = "direct-reference"
                    break
                if value and key == "registry":
                    source_kind = "registry"
        elif source is not None:
            source_kind = "source"

        requires_python = item.get(python_field) if python_field else None
        if requires_python is not None:
            requires_python = _string(requires_python, field=f"{field}[{position}].{python_field}")
            if requires_python == "*":
                requires_python = None
            elif requires_python is not None and not _valid_specifier_set(requires_python):
                raise ValueError(
                    f"lock file field {field}[{position}].{python_field} is not a valid constraint"
                )
        if field == "packages":
            for source_key in ("vcs", "directory", "archive"):
                if item.get(source_key):
                    source_kind = "direct-reference"
            if item.get("sdist") or item.get("wheels"):
                source_kind = source_kind or "locked-artifact"

        hash_algorithms: set[str] = set()
        hashes = item.get("hashes")
        if hashes is not None and not isinstance(hashes, Mapping):
            raise ValueError(f"lock file field {field}[{position}].hashes must be a table")
        if isinstance(hashes, Mapping):
            hash_algorithms.update(str(key).casefold() for key, value in hashes.items() if value)
        for artifact_key in ("sdist", "archive"):
            artifact = item.get(artifact_key)
            if artifact is not None and not isinstance(artifact, Mapping):
                raise ValueError(
                    f"lock file field {field}[{position}].{artifact_key} must be a table"
                )
            if isinstance(artifact, Mapping):
                artifact_hashes = artifact.get("hashes")
                if artifact_hashes is not None and not isinstance(artifact_hashes, Mapping):
                    raise ValueError(
                        f"lock file field {field}[{position}].{artifact_key}.hashes must be a table"
                    )
                if isinstance(artifact_hashes, Mapping):
                    hash_algorithms.update(
                        str(key).casefold() for key, value in artifact_hashes.items() if value
                    )
        wheels = item.get("wheels")
        if wheels is not None and (
            not isinstance(wheels, list) or any(not isinstance(wheel, Mapping) for wheel in wheels)
        ):
            raise ValueError(
                f"lock file field {field}[{position}].wheels must be an array of tables"
            )
        if isinstance(wheels, list):
            for wheel in wheels:
                wheel_hashes = wheel.get("hashes")
                if wheel_hashes is not None and not isinstance(wheel_hashes, Mapping):
                    raise ValueError(
                        f"lock file field {field}[{position}].wheels.hashes must be a table"
                    )
                if isinstance(wheel_hashes, Mapping):
                    hash_algorithms.update(
                        str(key).casefold() for key, value in wheel_hashes.items() if value
                    )
        files = item.get("files")
        if files is not None:
            if not isinstance(files, list):
                raise ValueError(f"lock file field {field}[{position}].files must be an array")
            for file_record in files:
                if not isinstance(file_record, Mapping):
                    raise ValueError(
                        f"lock file field {field}[{position}].files must contain tables"
                    )
                file_hash = file_record.get("hash")
                if file_hash is not None:
                    if not isinstance(file_hash, str) or ":" not in file_hash:
                        raise ValueError(
                            f"lock file field {field}[{position}].files.hash is malformed"
                        )
                    hash_algorithms.add(file_hash.partition(":")[0].casefold())
        for group in use_groups:
            for marker in markers:
                records.append(
                    _record(
                        name,
                        version=version,
                        marker=marker,
                        group=group,
                        extras=item.get("extras"),
                        hashes_present=bool(hash_algorithms),
                        hash_algorithms=sorted(hash_algorithms),
                        source_kind=source_kind,
                        requires_python=requires_python,
                        export_supported=True,
                    )
                )
                if len(records) > _MAX_PACKAGES:
                    raise ValueError("expanded lock records exceeded 50,000")
    return records


def _parse_pylock(data: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    version = data.get("lock-version")
    if version != "1.0":
        raise ValueError("unsupported pylock.toml lock-version; expected '1.0'")
    _string(data.get("created-by"), field="created-by")
    packages = _package_records(data.get("packages"), field="packages")
    warnings: list[str] = []
    requires_python = data.get("requires-python")
    if requires_python is not None:
        requires_python = _string(requires_python, field="requires-python")
        assert requires_python is not None
        if not _valid_specifier_set(requires_python):
            raise ValueError("pylock requires-python is not a valid version constraint")
        warnings.append("pylock top-level requires-python bound is not applied to package records")
    for key in ("extras", "dependency-groups", "default-groups", "environments"):
        value = data.get(key)
        if value is not None and (
            not isinstance(value, list) or any(not isinstance(item, str) for item in value)
        ):
            raise ValueError(f"pylock field {key!r} must be an array of strings")
        if value:
            warnings.append(f"pylock top-level {key} selectors are not evaluated")
    return packages, warnings


def _parse_pyproject(data: Mapping[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    project = data.get("project", {})
    if project:
        project = _mapping(project, field="project")
        dependencies = project.get("dependencies", [])
        if not isinstance(dependencies, list):
            raise ValueError("project.dependencies must be an array of PEP 508 strings")
        _extend_bounded(
            records,
            (_parse_pep508(item, group="default") for item in dependencies),
            field="pyproject dependencies",
        )
        optional = project.get("optional-dependencies", {})
        optional = _mapping(optional, field="project.optional-dependencies")
        for group, items in optional.items():
            if not isinstance(items, list):
                raise ValueError(f"optional dependency group {group!r} must be an array")
            _extend_bounded(
                records,
                (_parse_pep508(item, group=str(group)) for item in items),
                field="pyproject optional dependencies",
            )
    dependency_groups = data.get("dependency-groups", {})
    dependency_groups = _mapping(dependency_groups, field="dependency-groups")
    normalized_group_names: dict[str, str] = {}
    for group in dependency_groups:
        normalized = _normalize_name(str(group))
        if normalized in normalized_group_names:
            raise ValueError("dependency group names collide after normalization")
        normalized_group_names[normalized] = str(group)

    def expand_group(
        group: str,
        output_group: str,
        stack: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        if len(stack) >= _MAX_GROUP_DEPTH:
            raise ValueError("dependency-group include depth exceeded 20")
        if group in stack:
            raise ValueError("dependency-group include cycle detected")
        items = dependency_groups.get(group)
        if not isinstance(items, list):
            raise ValueError(f"dependency group {group!r} must be an array")
        expanded: list[dict[str, Any]] = []
        for item in items:
            if isinstance(item, str):
                expanded.append(_parse_pep508(item, group=output_group))
            elif isinstance(item, Mapping) and set(item) == {"include-group"}:
                included = _string(item["include-group"], field="include-group")
                assert included is not None
                target = normalized_group_names.get(_normalize_name(included))
                if target is None:
                    raise ValueError(f"dependency group {included!r} does not exist")
                expanded.extend(expand_group(target, output_group, (*stack, group)))
            else:
                raise ValueError(f"dependency group {group!r} contains an unsupported object")
            if len(expanded) > _MAX_PACKAGES:
                raise ValueError("expanded dependency groups exceeded 50,000 packages")
        return expanded

    for group in dependency_groups:
        _extend_bounded(
            records,
            expand_group(str(group), str(group)),
            field="pyproject dependency groups",
        )

    tool = data.get("tool", {})
    tool = _mapping(tool, field="tool")
    poetry = tool.get("poetry", {})
    if poetry:
        poetry = _mapping(poetry, field="tool.poetry")
        _extend_bounded(
            records,
            _parse_poetry_dependencies(poetry.get("dependencies", {}), "default"),
            field="Poetry dependencies",
        )
        optional_groups = poetry.get("group", {})
        optional_groups = _mapping(optional_groups, field="tool.poetry.group")
        for group, raw_group in optional_groups.items():
            group_data = _mapping(raw_group, field=f"tool.poetry.group.{group}")
            _extend_bounded(
                records,
                _parse_poetry_dependencies(group_data.get("dependencies", {}), str(group)),
                field="Poetry dependency groups",
            )
    return records


def _parse_poetry_dependencies(raw: object, group: str) -> list[dict[str, Any]]:
    dependencies = _mapping(raw, field=f"poetry dependencies ({group})")
    records: list[dict[str, Any]] = []
    for name, value in dependencies.items():
        if str(name).casefold() == "python":
            continue
        version: object
        extras: object
        marker: object
        if isinstance(value, str):
            version = value
            extras = None
            marker = None
        elif isinstance(value, Mapping):
            version = value.get("version")
            extras = value.get("extras")
            marker = value.get("markers")
        else:
            raise ValueError(f"Poetry dependency {name!r} is malformed")
        converted, supported = _poetry_constraint(version)
        direct_reference = isinstance(value, Mapping) and any(
            key in value for key in ("git", "path", "url", "file")
        )
        requires_python = value.get("python") if isinstance(value, Mapping) else None
        if requires_python == "*":
            requires_python = None
        record = _record(
            name,
            specifier=converted,
            marker=marker,
            extras=extras,
            group=group,
            source_kind="direct-reference" if direct_reference else None,
            requires_python=requires_python,
            export_supported=supported and requires_python is None,
        )
        records.append(record)
        if len(records) > _MAX_PACKAGES:
            raise ValueError("Poetry dependency count exceeded 50,000")
    return records


def _poetry_constraint(value: object) -> tuple[str | None, bool]:
    """Convert a conservative Poetry constraint subset to valid PEP 440."""
    if value in (None, "", "*"):
        return None, True
    if not isinstance(value, str) or len(value) > 1_000 or not value.isprintable():
        raise ValueError("Poetry dependency has an invalid version constraint")
    constraint = value.strip()
    if re.fullmatch(
        r"(?:===|==|~=|!=|<=|>=|<|>)[^\s,]+(?:\s*,\s*(?:===|==|~=|!=|<=|>=|<|>)[^\s,]+)*",
        constraint,
    ) and _valid_specifier_set(constraint):
        return constraint, True

    def release_parts(raw: str) -> list[int] | None:
        if not re.fullmatch(r"\d+(?:\.\d+){0,2}", raw):
            return None
        return [int(component) for component in raw.split(".")]

    if constraint.startswith("^"):
        raw = constraint[1:]
        parts = release_parts(raw)
        if parts is None:
            return constraint, False
        padded = parts + [0] * (3 - len(parts))
        pivot = next((index for index, item in enumerate(parts) if item != 0), len(parts) - 1)
        upper = padded[:]
        upper[pivot] += 1
        for index in range(pivot + 1, len(upper)):
            upper[index] = 0
        lower_text = ".".join(str(item) for item in padded[: len(parts)])
        upper_text = ".".join(str(item) for item in upper)
        return f">={lower_text},<{upper_text}", True
    if constraint.startswith("~"):
        raw = constraint[1:]
        parts = release_parts(raw)
        if parts is None:
            return constraint, False
        padded = parts + [0] * (3 - len(parts))
        pivot = max(0, len(parts) - 2)
        upper = padded[:]
        upper[pivot] += 1
        for index in range(pivot + 1, len(upper)):
            upper[index] = 0
        lower_text = ".".join(str(item) for item in parts)
        upper_text = ".".join(str(item) for item in upper)
        return f">={lower_text},<{upper_text}", True
    if release_parts(constraint) is not None:
        return f"=={constraint}", True
    wildcard = re.fullmatch(r"(\d+(?:\.\d+)*)\.(?:\*|x|X)", constraint)
    if wildcard:
        parts = release_parts(wildcard.group(1))
        if parts is None or not parts:
            return constraint, False
        upper = parts[:]
        upper[-1] += 1
        upper.extend([0] * (3 - len(upper)))
        return (
            f">={'.'.join(map(str, parts))},<{'.'.join(map(str, upper))}",
            True,
        )
    return constraint, False


def _parse_lock_document(
    path: Path,
    raw: bytes,
) -> tuple[LockFormat, list[dict[str, Any]], list[str], list[str]]:
    filename = path.name.casefold()
    warnings: list[str] = []
    unsupported: list[str] = []
    is_requirements = (
        filename in {"requirements.txt", "requirements.in", "requirements.lock"}
        or filename.startswith(("requirements-", "constraints-"))
        and filename.endswith((".txt", ".in", ".lock"))
        or filename.endswith((".txt", ".in"))
    )
    if is_requirements:
        requirement_records, requirement_warnings, requirement_unsupported = _parse_requirements(
            path, raw
        )
        return (
            "requirements",
            requirement_records,
            requirement_warnings,
            requirement_unsupported,
        )
    if filename == "pipfile.lock":
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
            raise ValueError(f"invalid Pipfile.lock JSON: {error}") from error
        data = _mapping(data, field="Pipfile.lock root")
        pipfile_records: list[dict[str, Any]] = []
        meta = data.get("_meta")
        if meta is not None:
            meta = _mapping(meta, field="Pipfile.lock._meta")
            spec_version = meta.get("pipfile-spec")
            if spec_version is not None and not isinstance(spec_version, int):
                raise ValueError("Pipfile.lock _meta.pipfile-spec must be an integer")
        else:
            warnings.append("Pipfile.lock has no _meta table")
        for group in ("default", "develop"):
            packages = _mapping(data.get(group, {}), field=f"Pipfile.lock.{group}")
            for name, item in packages.items():
                item = _mapping(item, field=f"Pipfile.lock.{group}.{name}")
                version = item.get("version")
                if version is None or version == "*":
                    version = None
                elif isinstance(version, str) and version.startswith(("==", "===")):
                    version = version.lstrip("=")
                else:
                    raise ValueError(f"Pipfile.lock {group}.{name}.version must be an exact pin")
                hashes = item.get("hashes", [])
                if hashes is None:
                    hashes = []
                if not isinstance(hashes, list) or any(
                    not isinstance(value, str) for value in hashes
                ):
                    raise ValueError(
                        f"Pipfile.lock {group}.{name}.hashes must be an array of strings"
                    )
                hash_algorithms = sorted(
                    {value.partition(":")[0].casefold() for value in hashes if ":" in value}
                )
                marker = item.get("markers")
                direct_reference = any(key in item for key in ("git", "path", "file", "uri", "ref"))
                pipfile_records.append(
                    _record(
                        name,
                        version=version,
                        marker=marker,
                        extras=item.get("extras"),
                        group=group,
                        hashes_present=bool(hash_algorithms),
                        hash_algorithms=hash_algorithms,
                        source_kind="direct-reference" if direct_reference else None,
                        export_supported=not direct_reference,
                    )
                )
                if len(pipfile_records) > _MAX_PACKAGES:
                    raise ValueError("Pipfile.lock package count exceeded 50,000")
        return "pipfile", pipfile_records, warnings, unsupported
    if filename.endswith(".toml") or filename in {"uv.lock", "poetry.lock"}:
        try:
            data = tomllib.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
            raise ValueError(f"invalid TOML lock or project file: {error}") from error
        data = _mapping(data, field="TOML root")
        is_pylock_name = (
            filename == "pylock.toml" or re.fullmatch(r"pylock\.[^.]+\.toml", filename) is not None
        )
        if is_pylock_name or "lock-version" in data:
            records, warnings = _parse_pylock(data)
            return "pylock", records, warnings, unsupported
        if filename == "uv.lock":
            version = data.get("version")
            if not isinstance(version, int) or version < 1:
                raise ValueError("uv.lock has an unsupported or missing schema version")
            records = _package_records(
                data.get("package"),
                field="package",
                marker_field="resolution-markers",
                source_field="source",
                python_field="requires-python",
            )
            warnings.append("uv dependency edges and workspace selection metadata are not expanded")
            return "uv", records, warnings, unsupported
        if filename == "poetry.lock":
            lock_version = data.get("metadata", {})
            lock_version = _mapping(lock_version, field="poetry.lock metadata")
            if not isinstance(lock_version.get("lock-version"), str):
                raise ValueError("poetry.lock has no supported metadata.lock-version")
            records = _package_records(
                data.get("package"),
                field="package",
                group_field="groups",
                source_field="source",
                python_field="python-versions",
            )
            warnings.append("Poetry package dependency edges are not expanded")
            return "poetry", records, warnings, unsupported
        if filename == "pyproject.toml":
            return "pyproject", _parse_pyproject(data), warnings, unsupported
    raise ValueError("unsupported lock or dependency file format")


def inspect(path: str | Path) -> dict[str, Any]:
    """Read a supported lock or dependency file and normalize package records."""
    source = Path(path)
    try:
        if source.stat().st_size > _MAX_FILE_BYTES:
            raise ValueError("dependency file exceeds the 10 MB size limit")
        raw = source.read_bytes()
    except FileNotFoundError as error:
        raise FileNotFoundError(f"dependency file {source.name!r} does not exist") from error
    except OSError as error:
        raise OSError(f"could not read dependency file {source.name!r}") from error
    if len(raw) > _MAX_FILE_BYTES:
        raise ValueError("dependency file exceeds the 10 MB size limit")
    lock_format, records, warnings, unsupported = _parse_lock_document(source, raw)
    conflicts: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for record in records:
        if record["version"] is not None:
            conflicts[record["normalized_name"]][record["version"]].append(
                {
                    "group": record["group"],
                    "marker": record["marker"],
                    "role": record["role"],
                }
            )
    potential_version_conflicts: dict[str, dict[str, Any]] = {}
    for name, versions_contexts in conflicts.items():
        if len(versions_contexts) <= 1:
            continue
        potential_version_conflicts[name] = {
            "versions": sorted(versions_contexts),
            "contexts": {
                version: sorted(
                    contexts,
                    key=lambda item: (
                        str(item["group"]),
                        str(item["marker"]),
                        str(item["role"]),
                    ),
                )
                for version, contexts in versions_contexts.items()
            },
        }
    return {
        "schema": "anshpy.lock-interchange/v1",
        "status": "partial" if unsupported or warnings else "complete",
        "format": lock_format,
        "source_file": source.name,
        "read_only": True,
        "package_count": len(records),
        "packages": records,
        "potential_version_conflicts": potential_version_conflicts,
        "warnings": warnings,
        "unsupported": unsupported,
        "note": (
            "This report normalizes a supported subset of local dependency metadata; it is not "
            "a complete conformance validator. It does not run a resolver, "
            "install packages, contact indexes, expand every lockfile dependency graph, "
            "or verify artifact hashes. Different versions may be valid under disjoint markers "
            "or dependency groups."
        ),
    }


def compare(path: str | Path) -> dict[str, Any]:
    """Compare locked AnshPy catalog distributions with local installed versions."""
    payload = inspect(path)
    aliases: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in payload["packages"]:
        if record["role"] == "constraint":
            continue
        for alias in record["catalog_aliases"]:
            aliases[alias].append(record)
    comparisons: list[dict[str, Any]] = []
    for alias, records in sorted(aliases.items()):
        spec = INTEGRATIONS[alias]
        metadata_error: str | None = None
        try:
            installed_version = (
                metadata.version(spec.distribution_name) if spec.distribution_name else None
            )
            installation_status = "installed" if spec.distribution_name else "standard-library"
        except metadata.PackageNotFoundError:
            installed_version = None
            installation_status = "not-installed"
        except Exception as error:
            installed_version = None
            installation_status = "metadata-error"
            metadata_error = type(error).__name__
        locked_versions = sorted({record["version"] for record in records if record["version"]})
        if len(locked_versions) > 1:
            status = "multiple-lock-versions"
        elif not locked_versions:
            status = "not-pinned"
        elif installation_status == "not-installed":
            status = "not-installed"
        elif installation_status == "metadata-error":
            status = "metadata-error"
        else:
            status = (
                "matches"
                if installed_version is not None
                and _versions_equal(installed_version, locked_versions[0])
                else "version-mismatch"
            )
        comparisons.append(
            {
                "alias": alias,
                "distribution": spec.distribution_name,
                "locked_versions": locked_versions,
                "installed_version": installed_version,
                "installation_status": installation_status,
                "status": status,
                "metadata_error_type": metadata_error,
                "contexts": sorted(
                    {(record["group"], record["marker"]) for record in records},
                    key=lambda item: (str(item[0]), str(item[1])),
                ),
            }
        )
    payload["comparison"] = comparisons
    payload["summary"] = {
        "catalog_integrations": len(comparisons),
        "matching": sum(item["status"] == "matches" for item in comparisons),
        "mismatched": sum(item["status"] == "version-mismatch" for item in comparisons),
        "not_pinned": sum(item["status"] == "not-pinned" for item in comparisons),
        "multiple_locked_versions": sum(
            item["status"] == "multiple-lock-versions" for item in comparisons
        ),
        "not_installed": sum(item["status"] == "not-installed" for item in comparisons),
        "metadata_errors": sum(item["status"] == "metadata-error" for item in comparisons),
    }
    return payload


def export_requirements(path: str | Path) -> dict[str, Any]:
    """Render normalized records as requirements syntax and describe information loss."""
    payload = inspect(path)
    lines: list[str] = []
    unsupported_exports: list[str] = []
    for item in payload["packages"]:
        if item["role"] == "constraint":
            unsupported_exports.append(
                f"constraint-only package omitted to preserve pip semantics: {item['name']}"
            )
            continue
        if item["source_kind"] == "direct-reference":
            unsupported_exports.append(
                f"direct-reference package omitted from requirements export: {item['name']}"
            )
            continue
        if item["requires_python"] is not None:
            unsupported_exports.append(
                f"Python-version-specific package omitted from requirements export: {item['name']}"
            )
            continue
        if not item["export_supported"]:
            unsupported_exports.append(
                f"unsupported version or source constraint omitted: {item['name']}"
            )
            continue
        marker = item["marker"]
        if marker and not _valid_marker(marker):
            unsupported_exports.append(f"invalid marker omitted from export: {item['name']}")
            continue
        if marker and _uses_lock_only_markers(marker):
            unsupported_exports.append(
                f"lock-only marker omitted from requirements export: {item['name']}"
            )
            continue
        name = item["name"]
        if item["extras"]:
            name += "[" + ",".join(item["extras"]) + "]"
        name += item["specifier"] or ""
        if marker:
            name += "; " + marker
        lines.append(name)
    content = "\n".join(sorted(set(lines), key=str.casefold))
    if content:
        content += "\n"
    losses = [
        "artifact URLs and source indexes are not preserved",
        "hashes, provenance, and artifact metadata are not included",
        "dependency groups are flattened into one requirements file",
        "top-level Python and platform compatibility bounds are not retained",
    ]
    payload["export"] = {
        "format": "requirements.txt",
        "content": content,
        "losses": losses,
        "omitted_count": len(unsupported_exports),
        "omitted": sorted(set(unsupported_exports)),
    }
    payload["unsupported"].extend(unsupported_exports)
    if payload["unsupported"]:
        payload["status"] = "partial"
    return payload


__all__ = ["compare", "export_requirements", "inspect"]
