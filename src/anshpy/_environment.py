"""Capture and compare AnshPy environment records without importing integrations."""

from __future__ import annotations

import builtins
import json
import keyword
import os
import tempfile
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ._registry import INTEGRATIONS, REGISTRY_VERSION

_SCHEMA = "anshpy.environment/v1"
_SCHEMA_VERSION = 1
_MAX_CAPTURE_BYTES = 5_000_000
_MAX_INTEGRATIONS = 2_000
_ENVIRONMENT_FIELDS = {
    "python_implementation",
    "python_version",
    "python_abi_platform",
    "operating_system",
    "operating_system_release",
    "machine",
    "sys_platform",
    "os_name",
}
_RUNTIME_FIELDS = _ENVIRONMENT_FIELDS
_INTEGRATION_FIELDS = {
    "alias",
    "import_module",
    "distribution",
    "support_tier",
    "installation_status",
    "installed_version",
    "tested_version_range",
}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _installed_version(distribution_name: str) -> tuple[str | None, str]:
    from importlib import metadata

    try:
        return metadata.version(distribution_name), "installed"
    except metadata.PackageNotFoundError:
        return None, "not-installed"
    except Exception:
        return None, "metadata-error"


def capture() -> dict[str, Any]:
    """Collect local interpreter and package metadata without importing integrations."""
    from ._diagnostics import environment_fingerprint

    fingerprint = environment_fingerprint()
    versions: dict[str, tuple[str | None, str]] = {}
    integrations: builtins.list[dict[str, Any]] = []
    for spec in sorted(INTEGRATIONS.values(), key=lambda entry: entry.alias):
        if spec.distribution_name is None:
            installed_version = None
            installation_status = "standard-library"
        else:
            result = versions.get(spec.distribution_name)
            if result is None:
                result = _installed_version(spec.distribution_name)
                versions[spec.distribution_name] = result
            installed_version, installation_status = result
        integrations.append(
            {
                "alias": spec.alias,
                "import_module": spec.module_name,
                "distribution": spec.distribution_name,
                "support_tier": spec.support_tier,
                "installation_status": installation_status,
                "installed_version": installed_version,
                "tested_version_range": spec.tested_version_range,
            }
        )
    report = {
        "schema": _SCHEMA,
        "schema_version": _SCHEMA_VERSION,
        "captured_at": _now(),
        "anshpy_version": fingerprint["anshpy_version"],
        "registry_version": REGISTRY_VERSION,
        "environment": {
            key: value
            for key, value in fingerprint.items()
            if key != "anshpy_version"
        },
        "integrations": integrations,
    }
    return _validate_capture(report)


def _object_without_duplicate_keys(
    pairs: builtins.list[tuple[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"environment capture has duplicate JSON key {key!r}")
        result[key] = value
    return result


def _timestamp(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("environment capture has an invalid captured_at timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError("environment capture has an invalid captured_at timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("environment capture timestamp must include a timezone")
    return value


def _validate_capture(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("environment capture must be a JSON object")
    required = {
        "schema",
        "schema_version",
        "captured_at",
        "anshpy_version",
        "registry_version",
        "environment",
        "integrations",
    }
    if payload.keys() != required:
        raise ValueError("environment capture has an unexpected field set")
    if payload.get("schema") != _SCHEMA:
        raise ValueError("unsupported environment capture schema")
    if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        raise ValueError("unsupported environment capture version")
    captured_at = _timestamp(payload.get("captured_at"))
    for field in ("anshpy_version", "registry_version"):
        value = payload.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"environment capture has an invalid {field}")
    if payload.get("registry_version") is None:
        raise ValueError("environment capture has no registry version")

    raw_environment = payload.get("environment")
    if not isinstance(raw_environment, dict) or raw_environment.keys() != _ENVIRONMENT_FIELDS:
        raise ValueError("environment capture has an invalid environment field set")
    if any(value is not None and not isinstance(value, str) for value in raw_environment.values()):
        raise ValueError("environment capture environment values must be strings or null")

    raw_integrations = payload.get("integrations")
    if not isinstance(raw_integrations, builtins.list) or len(raw_integrations) > _MAX_INTEGRATIONS:
        raise ValueError("environment capture integrations must be a bounded list")
    integrations: builtins.list[dict[str, Any]] = []
    aliases: set[str] = set()
    for position, record in enumerate(raw_integrations):
        if not isinstance(record, dict) or record.keys() != _INTEGRATION_FIELDS:
            raise ValueError(f"environment integration {position} has an invalid field set")
        alias = record.get("alias")
        module_name = record.get("import_module")
        distribution = record.get("distribution")
        tier = record.get("support_tier")
        status = record.get("installation_status")
        version = record.get("installed_version")
        tested_range = record.get("tested_version_range")
        if (
            not isinstance(alias, str)
            or not alias.isidentifier()
            or keyword.iskeyword(alias)
            or unicodedata.normalize("NFKC", alias) != alias
            or alias.startswith("_")
            or alias in aliases
        ):
            raise ValueError(
                f"environment integration {position} has an invalid or duplicate alias"
            )
        aliases.add(alias)
        if not isinstance(module_name, str) or not module_name.strip() or any(
            not part.isidentifier() or unicodedata.normalize("NFKC", part) != part
            for part in module_name.split(".")
        ):
            raise ValueError(f"environment integration {position} has an invalid import module")
        if distribution is not None and (
            not isinstance(distribution, str) or not distribution.strip()
        ):
            raise ValueError(f"environment integration {position} has an invalid distribution")
        if tier not in {"core", "supported", "experimental"}:
            raise ValueError(f"environment integration {position} has an invalid support tier")
        allowed_statuses = (
            {"standard-library"}
            if distribution is None
            else {"installed", "not-installed", "metadata-error"}
        )
        if status not in allowed_statuses:
            raise ValueError(f"environment integration {position} has an invalid install status")
        if version is not None and (not isinstance(version, str) or not version.strip()):
            raise ValueError(f"environment integration {position} has an invalid version")
        if (status == "installed") != (version is not None):
            raise ValueError(
                f"environment integration {position} has inconsistent install metadata"
            )
        if tested_range is not None and (
            not isinstance(tested_range, str) or not tested_range.strip()
        ):
            raise ValueError(f"environment integration {position} has an invalid tested range")
        integrations.append(record)

    return {
        "schema": _SCHEMA,
        "schema_version": _SCHEMA_VERSION,
        "captured_at": captured_at,
        "anshpy_version": payload["anshpy_version"],
        "registry_version": payload["registry_version"],
        "environment": dict(raw_environment),
        "integrations": integrations,
    }


def read_capture(path: str | Path) -> dict[str, Any]:
    """Read a bounded environment capture and reject ambiguous or malformed input."""
    target = Path(path)
    with target.open("rb") as source:
        raw_payload = source.read(_MAX_CAPTURE_BYTES + 1)
    if len(raw_payload) > _MAX_CAPTURE_BYTES:
        raise ValueError("environment capture exceeds its size limit")
    try:
        payload = json.loads(
            raw_payload.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (RecursionError, UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"environment capture is invalid JSON: {error}") from error
    return _validate_capture(payload)


def export(path: str | Path) -> Path:
    """Capture the current environment to a local JSON file using atomic replacement."""
    target = Path(path)
    payload = json.dumps(capture(), indent=2, sort_keys=True) + "\n"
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
            stream.write(payload)
        os.replace(temporary_path, target)
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
    return target


def compare(before_path: str | Path, after_path: str | Path) -> dict[str, Any]:
    """Compare two validated local captures without treating changes as incompatibility."""
    before = read_capture(before_path)
    after = read_capture(after_path)
    changes: builtins.list[dict[str, Any]] = []

    for field in ("anshpy_version", "registry_version"):
        if before[field] != after[field]:
            changes.append(
                {
                    "section": "package",
                    "field": field,
                    "before": before[field],
                    "after": after[field],
                }
            )
    for field in sorted(_RUNTIME_FIELDS):
        left = before["environment"][field]
        right = after["environment"][field]
        if left != right:
            changes.append(
                {"section": "environment", "field": field, "before": left, "after": right}
            )

    before_records = {record["alias"]: record for record in before["integrations"]}
    after_records = {record["alias"]: record for record in after["integrations"]}
    for alias in sorted(before_records.keys() | after_records.keys()):
        if alias not in before_records:
            changes.append(
                {
                    "section": "integration",
                    "alias": alias,
                    "change": "added",
                    "after": after_records[alias],
                }
            )
            continue
        if alias not in after_records:
            changes.append(
                {
                    "section": "integration",
                    "alias": alias,
                    "change": "removed",
                    "before": before_records[alias],
                }
            )
            continue
        for field in sorted(_INTEGRATION_FIELDS - {"alias"}):
            left = before_records[alias][field]
            right = after_records[alias][field]
            if left != right:
                changes.append(
                    {
                        "section": "integration",
                        "alias": alias,
                        "field": field,
                        "before": left,
                        "after": right,
                    }
                )

    return {
        "schema": "anshpy.environment-diff/v1",
        "schema_version": 1,
        "before_captured_at": before["captured_at"],
        "after_captured_at": after["captured_at"],
        "status": "identical" if not changes else "different",
        "change_count": len(changes),
        "changes": changes,
        "note": "Differences describe observed state; they are not compatibility judgments.",
    }
