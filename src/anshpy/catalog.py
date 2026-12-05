"""Offline queries for AnshPy's curated integration catalog."""

from __future__ import annotations

import builtins
import json
import os
from collections.abc import Iterable
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any

from ._registry import (
    _RESERVED_NAMES,
    DEPRECATED_ALIASES,
    INTEGRATIONS,
    REGISTRY_VERSION,
    DeprecatedAlias,
    IntegrationSpec,
    SupportTier,
    validate_deprecated_aliases,
    validate_registry,
)

SNAPSHOT_SCHEMA_VERSION = 1
_MAX_SNAPSHOT_BYTES = 5_000_000


def _object_without_duplicate_keys(
    pairs: builtins.list[tuple[str, object]],
) -> dict[str, object]:
    """Reject ambiguous JSON objects instead of silently accepting the last value."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Registry snapshot contains duplicate JSON key {key!r}")
        result[key] = value
    return result


def list(
    *,
    category: str | None = None,
    tag: str | None = None,
    support_tier: SupportTier | None = None,
) -> tuple[IntegrationSpec, ...]:
    """Return catalog records, optionally filtered by category, tag, or tier."""
    normalized_tag = tag.casefold() if tag is not None else None
    return tuple(
        spec
        for spec in INTEGRATIONS.values()
        if (category is None or spec.category == category)
        and (normalized_tag is None or normalized_tag in spec.tags)
        and (support_tier is None or spec.support_tier == support_tier)
    )


def info(alias: str) -> IntegrationSpec:
    """Return the record for one public alias or raise ``KeyError``."""
    try:
        return INTEGRATIONS[alias]
    except KeyError as error:
        available = ", ".join(sorted(INTEGRATIONS))
        raise KeyError(f"Unknown AnshPy alias {alias!r}. Available aliases: {available}") from error


def deprecated_info(alias: str) -> DeprecatedAlias:
    """Return migration metadata for a deprecated alias."""
    try:
        return DEPRECATED_ALIASES[alias]
    except KeyError as error:
        raise KeyError(f"Alias {alias!r} is not deprecated") from error


def search(
    query: str | None = None,
    *,
    tag: str | None = None,
    tags: Iterable[str] = (),
    category: str | None = None,
    support_tier: SupportTier | None = None,
) -> tuple[IntegrationSpec, ...]:
    """Search catalog text and tags without importing any integrations.

    Every requested tag must match. ``query`` searches aliases, import paths,
    distribution names, descriptions, categories, and tags case-insensitively.
    """
    requested_tags = {value.casefold() for value in tags}
    if tag is not None:
        requested_tags.add(tag.casefold())

    query_text = query.casefold().strip() if query is not None else ""
    matches: builtins.list[IntegrationSpec] = []
    for spec in list(category=category, support_tier=support_tier):
        if not requested_tags.issubset({value.casefold() for value in spec.tags}):
            continue

        searchable = " ".join(
            (
                spec.alias,
                spec.module_name,
                spec.distribution_name or "",
                spec.category,
                spec.description,
                *spec.tags,
            )
        ).casefold()
        if query_text and query_text not in searchable:
            continue
        matches.append(spec)
    return tuple(matches)


def passport(alias: str) -> dict[str, Any]:
    """Return a versioned, offline passport for one catalog integration.

    Installed distribution metadata is read locally. Package-index data,
    compatibility observations, wheel availability, and provenance are never
    fetched implicitly; their status is reported explicitly in the result.
    """
    spec = info(alias)
    from ._compatibility import observations_for
    from .capabilities import alternatives_for_alias, names_for_alias

    capability_names = names_for_alias(spec.alias)
    alternative_aliases = alternatives_for_alias(spec.alias)
    compatibility_data = observations_for(spec.alias)
    installed_version: str | None = None
    local_metadata: dict[str, object] = {}
    if spec.distribution_name is None:
        installation_status = "standard-library"
    else:
        from importlib import metadata

        try:
            distribution = metadata.distribution(spec.distribution_name)
        except metadata.PackageNotFoundError:
            installation_status = "not-installed"
        else:
            installation_status = "installed"
            installed_version = distribution.version
            package_metadata = distribution.metadata

            def first_metadata_value(key: str) -> str | None:
                values = package_metadata.get_all(key)
                return values[0] if values else None

            project_urls: builtins.list[str] = package_metadata.get_all("Project-URL") or []
            local_metadata = {
                "summary": first_metadata_value("Summary"),
                "license": first_metadata_value("License-Expression")
                or first_metadata_value("License"),
                "requires_python": first_metadata_value("Requires-Python"),
                "project_urls": project_urls,
            }

    range_coverage = compatibility_data.get("version_range_coverage")
    endpoint_ranges_verified = (
        isinstance(range_coverage, dict) and range_coverage.get("complete") is True
    )
    endpoint_ranges_reported = (
        isinstance(range_coverage, dict)
        and type(range_coverage.get("expected_ranges")) is int
        and range_coverage["expected_ranges"] > 0
    )
    sampled_evidence = (
        isinstance(range_coverage, dict)
        and range_coverage.get("semantics") == "minimum-sample-latest-tested"
    )
    tested_range_status = (
        "not-applicable"
        if spec.distribution_name is None
        else "sample-tested"
        if sampled_evidence and endpoint_ranges_verified
        else "sample-incomplete"
        if sampled_evidence and endpoint_ranges_reported
        else "endpoint-tested"
        if endpoint_ranges_verified
        else "endpoint-incomplete"
        if endpoint_ranges_reported
        else "recorded"
        if spec.tested_version_range is not None
        else "not-recorded"
    )
    advisory_links = dict(spec.advisory_urls)
    data_gaps: builtins.list[str] = []
    has_compatibility_observations = bool(compatibility_data["observations"])
    if spec.distribution_name is not None and not has_compatibility_observations:
        data_gaps.append("published-compatibility-observations")
    if compatibility_data["status"] == "incomplete":
        data_gaps.append("incomplete-compatibility-observations")
    if compatibility_data["status"] == "failed":
        data_gaps.append("failed-compatibility-observations")
    if compatibility_data["status"] == "invalid":
        data_gaps.append("invalid-compatibility-manifest")
    elif compatibility_data["status"] == "missing":
        data_gaps.append("missing-compatibility-manifest")
    if not capability_names:
        data_gaps.append("alternatives")
    if spec.distribution_name is not None:
        if not endpoint_ranges_verified and spec.tested_version_range is None:
            data_gaps.append("tested-version-range")
        data_gaps.extend(
            (
                "wheel-availability",
                "security-findings",
                "provenance-verification",
                "remote-project-metadata",
            )
        )

    return {
        "schema": "anshpy.integration-passport/v1",
        "schema_version": 1,
        "identity": {
            "alias": spec.alias,
            "import_module": spec.module_name,
            "distribution": spec.distribution_name,
            "extra": spec.extra,
            "category": spec.category,
            "source_type": spec.source_type,
        },
        "catalog": {
            "support_tier": spec.support_tier,
            "tags": builtins.list(spec.tags),
            "description": spec.description,
            "capabilities": builtins.list(capability_names),
        },
        "installation": {
            "status": installation_status,
            "installed_version": installed_version,
            "metadata": local_metadata,
            "install_hints": (
                []
                if spec.distribution_name is None
                else [
                    f"python -m pip install {spec.distribution_name}",
                    f"uv add {spec.distribution_name}",
                ]
            ),
        },
        "compatibility": {
            "status": (
                "not-applicable"
                if spec.distribution_name is None
                else "incomplete"
                if compatibility_data["status"] == "incomplete"
                else "failed"
                if compatibility_data["status"] == "failed"
                else "observed"
                if has_compatibility_observations
                else compatibility_data["status"]
            ),
            "tested_version_range": spec.tested_version_range,
            "tested_version_range_status": tested_range_status,
            "python_note": spec.python_note,
            "platform_note": spec.platform_note,
            "ci_observations": compatibility_data["observations"],
            "ci_observations_status": compatibility_data["status"],
            "ci_observations_generated_at": compatibility_data["generated_at"],
            "ci_observations_coverage": compatibility_data.get("coverage"),
            "ci_manifest_coverage": compatibility_data.get("manifest_coverage"),
            "ci_version_ranges": compatibility_data.get("version_ranges"),
            "ci_version_range_coverage": range_coverage,
        },
        "security": {
            "status": "links-available" if advisory_links else "not-applicable",
            "advisory_links": advisory_links,
            "findings_status": "not-queried" if advisory_links else "not-applicable",
        },
        "provenance": {
            "status": "not-queried"
            if spec.distribution_name is not None
            else "not-applicable",
            "cryptographically_verified": False,
        },
        "wheel_availability": {
            "status": "not-queried"
            if spec.distribution_name is not None
            else "not-applicable",
            "requires_online_lookup": spec.distribution_name is not None,
        },
        "alternatives": {
            "status": "curated" if capability_names else "not-curated",
            "basis": "shared-capability" if capability_names else None,
            "aliases": builtins.list(alternative_aliases),
        },
        "data_gaps": data_gaps,
    }


def snapshot() -> dict[str, object]:
    """Return a deterministic, versioned snapshot of the offline registry."""
    from importlib import metadata

    try:
        package_version: str | None = metadata.version("anshpy")
    except metadata.PackageNotFoundError:
        package_version = None

    entries: builtins.list[dict[str, object]] = []
    for spec in INTEGRATIONS.values():
        entry = asdict(spec)
        entry["source_type"] = spec.source_type
        entry["advisory_urls"] = dict(spec.advisory_urls)
        entries.append(entry)
    deprecated_aliases = [asdict(record) for record in DEPRECATED_ALIASES.values()]
    return {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "registry_version": REGISTRY_VERSION,
        "package_version": package_version,
        "entries": entries,
        "deprecated_aliases": deprecated_aliases,
    }


def export_snapshot(path: str | Path) -> Path:
    """Write a registry snapshot to an explicit local path and return that path."""
    import tempfile

    target = Path(path)
    payload = json.dumps(snapshot(), indent=2, sort_keys=True) + "\n"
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
                # Cleanup must not hide the write/replace error that caused it.
                pass
    return target


def _validated_snapshot(path: str | Path) -> tuple[dict[str, object], tuple[IntegrationSpec, ...]]:
    """Read and validate one snapshot document without contacting a package index."""
    with Path(path).open("rb") as source:
        raw_payload = source.read(_MAX_SNAPSHOT_BYTES + 1)
    if len(raw_payload) > _MAX_SNAPSHOT_BYTES:
        raise ValueError(
            f"Registry snapshot exceeds the {_MAX_SNAPSHOT_BYTES:,}-byte size limit"
        )
    try:
        payload = json.loads(
            raw_payload.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"Registry snapshot is not valid UTF-8 JSON: {error}") from error
    if not isinstance(payload, dict):
        raise ValueError("Unsupported or malformed AnshPy registry snapshot")
    required_fields = {
        "schema_version",
        "registry_version",
        "package_version",
        "entries",
        "deprecated_aliases",
    }
    if payload.keys() != required_fields:
        raise ValueError("Registry snapshot has an unexpected top-level field set")
    schema_version = payload.get("schema_version")
    if type(schema_version) is not int or schema_version != SNAPSHOT_SCHEMA_VERSION:
        raise ValueError("Unsupported or malformed AnshPy registry snapshot")
    registry_version = payload.get("registry_version")
    if not isinstance(registry_version, str) or not registry_version.strip():
        raise ValueError("Registry snapshot has an invalid registry version")
    package_version = payload.get("package_version")
    if package_version is not None and (
        not isinstance(package_version, str) or not package_version.strip()
    ):
        raise ValueError("Registry snapshot has an invalid package version")
    raw_entries = payload.get("entries")
    if not isinstance(raw_entries, builtins.list) or not raw_entries:
        raise ValueError("Registry snapshot 'entries' must be a non-empty list")

    field_names = {field.name for field in fields(IntegrationSpec)}
    specs: builtins.list[IntegrationSpec] = []
    for position, raw_entry in enumerate(raw_entries):
        if not isinstance(raw_entry, dict):
            raise ValueError(f"Registry snapshot entry {position} must be an object")
        source_type = raw_entry.get("source_type")
        advisory_urls = raw_entry.get("advisory_urls")
        record = {
            key: value
            for key, value in raw_entry.items()
            if key not in {"source_type", "advisory_urls"}
        }
        if raw_entry.keys() != field_names | {"source_type", "advisory_urls"}:
            raise ValueError(f"Registry snapshot entry {position} has an unexpected field set")
        if not isinstance(record.get("tags"), (builtins.list, tuple)):
            raise ValueError(f"Registry snapshot entry {position} has malformed tags")
        record["tags"] = tuple(record["tags"])
        try:
            spec = IntegrationSpec(**record)
        except TypeError as error:
            raise ValueError(f"Registry snapshot entry {position} is malformed") from error
        validate_registry((spec,), reserved_names=_RESERVED_NAMES)
        if source_type != spec.source_type:
            raise ValueError(f"Registry snapshot entry {position} has an inconsistent source type")
        if advisory_urls != dict(spec.advisory_urls):
            raise ValueError(f"Registry snapshot entry {position} has inconsistent advisory links")
        specs.append(spec)

    validate_registry(specs, reserved_names=_RESERVED_NAMES)
    raw_deprecated = payload.get("deprecated_aliases", [])
    if not isinstance(raw_deprecated, builtins.list):
        raise ValueError("Registry snapshot 'deprecated_aliases' must be a list")
    deprecated: builtins.list[DeprecatedAlias] = []
    deprecated_fields = {field.name for field in fields(DeprecatedAlias)}
    for position, raw_record in enumerate(raw_deprecated):
        if not isinstance(raw_record, dict) or raw_record.keys() != deprecated_fields:
            raise ValueError(f"Registry snapshot deprecated entry {position} is malformed")
        try:
            deprecated.append(DeprecatedAlias(**raw_record))
        except TypeError as error:
            raise ValueError(
                f"Registry snapshot deprecated entry {position} is malformed"
            ) from error
    validate_deprecated_aliases(
        deprecated,
        reserved_names=_RESERVED_NAMES,
        current_aliases={spec.alias for spec in specs},
        categories={spec.category for spec in specs},
    )
    return payload, tuple(specs)


def load_snapshot(path: str | Path) -> tuple[IntegrationSpec, ...]:
    """Load and validate a local snapshot without contacting a package index."""
    _, specs = _validated_snapshot(path)
    return specs


def inspect_snapshot(path: str | Path) -> dict[str, object]:
    """Validate a snapshot and return a compact offline summary."""
    payload, specs = _validated_snapshot(path)
    deprecated_aliases = payload["deprecated_aliases"]
    assert isinstance(deprecated_aliases, builtins.list)
    return {
        "valid": True,
        "schema_version": payload["schema_version"],
        "registry_version": payload["registry_version"],
        "package_version": payload["package_version"],
        "entries": len(specs),
        "standard_library": sum(spec.source_type == "standard-library" for spec in specs),
        "third_party": sum(spec.source_type == "third-party" for spec in specs),
        "deprecated_aliases": len(deprecated_aliases),
    }
