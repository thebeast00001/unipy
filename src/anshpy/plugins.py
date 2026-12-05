"""Opt-in access to allowlisted ``anshpy.integrations`` entry points."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable, Mapping
from pathlib import Path
from threading import RLock
from types import ModuleType
from typing import TYPE_CHECKING, Any, TypeAlias

if TYPE_CHECKING:
    from importlib import metadata

from . import _loader
from ._registry import _RESERVED_NAMES, INTEGRATIONS, IntegrationSpec, validate_registry

ENTRY_POINT_GROUP = "anshpy.integrations"
_PLUGIN_RESERVED_NAMES = {
    "plugins",
    "plugin_sdk",
    "get",
    "list_plugins",
    "validate_plugins",
    "ENTRY_POINT_GROUP",
}
_CacheKey: TypeAlias = tuple[
    Path,
    tuple[str, ...],
    tuple[tuple[str, str, str | None], ...],
]
_CACHE_LOCK = RLock()
_SPEC_CACHE: dict[_CacheKey, tuple[IntegrationSpec, ...]] = {}
_NAMESPACES_BY_CONFIG: dict[_CacheKey, dict[str, object]] = {}
_LOADING: set[_CacheKey] = set()
_MAX_PLUGIN_INTEGRATIONS = 512
_MAX_CACHED_PLUGIN_CONFIGS = 64
_MAX_PLUGIN_CONFIG_BYTES = 1_000_000
_MAX_PLUGIN_METADATA_TEXT = 512


def _entry_point_id(entry_point: metadata.EntryPoint) -> str:
    distribution = entry_point.dist
    dist_name = (
        distribution.metadata["Name"]
        if distribution is not None and "Name" in distribution.metadata
        else ""
    )
    if not isinstance(dist_name, str) or not dist_name.strip():
        raise ValueError(f"Entry point {entry_point.name!r} has no distribution name")
    if not re.fullmatch(r"[A-Za-z0-9]+(?:[-_.]+[A-Za-z0-9]+)*", dist_name):
        raise ValueError(f"Entry point has an invalid distribution name {dist_name!r}")
    if not isinstance(entry_point.name, str) or not re.fullmatch(
        r"[A-Za-z0-9_.-]+", entry_point.name
    ):
        raise ValueError(f"Entry point has an invalid name {entry_point.name!r}")
    return f"{dist_name}:{entry_point.name}"


def _entry_points() -> dict[str, metadata.EntryPoint]:
    from importlib import metadata

    points = metadata.entry_points().select(group=ENTRY_POINT_GROUP)
    result: dict[str, metadata.EntryPoint] = {}
    for point in points:
        identifier = _entry_point_id(point)
        if identifier in result:
            raise ValueError(f"Duplicate AnshPy plugin entry point {identifier!r}")
        result[identifier] = point
    return result


def _config_path(config_path: str | Path | None) -> Path:
    return Path(config_path or "pyproject.toml").resolve()


def _allowlist(config_path: str | Path | None = None) -> tuple[str, ...]:
    path = _config_path(config_path)
    if not path.exists():
        if config_path is not None:
            raise FileNotFoundError(f"AnshPy plugin config file does not exist: {path}")
        return ()
    with path.open("rb") as source:
        raw_config = source.read(_MAX_PLUGIN_CONFIG_BYTES + 1)
    if len(raw_config) > _MAX_PLUGIN_CONFIG_BYTES:
        raise ValueError(
            f"AnshPy plugin config exceeds the {_MAX_PLUGIN_CONFIG_BYTES:,}-byte size limit"
        )
    config = tomllib.loads(raw_config.decode("utf-8"))

    tool: Any = config.get("tool", {})
    if not isinstance(tool, Mapping):
        raise ValueError("The 'tool' section in the AnshPy plugin config must be a table")
    anshpy_config: Any = tool.get("anshpy", {})
    if not isinstance(anshpy_config, Mapping):
        raise ValueError("The 'tool.anshpy' section in the plugin config must be a table")
    section: Any = anshpy_config.get("plugins", {})
    if not section and path.name == ".anshpy.toml":
        section = config.get("plugins", {})
    if not isinstance(section, Mapping):
        raise ValueError("AnshPy plugin configuration must be a table")
    allowed = section.get("allow", [])
    if not isinstance(allowed, list) or any(
        not isinstance(item, str) or not item.strip() or ":" not in item
        or not all(part.strip() for part in item.split(":", maxsplit=1))
        for item in allowed
    ):
        raise ValueError(
            "AnshPy plugin allowlist must be an array of 'distribution:entrypoint' strings"
        )
    if any(item.count(":") != 1 for item in allowed):
        raise ValueError(
            "Each AnshPy plugin allowlist entry must contain exactly one colon"
        )
    unknown_keys = set(section).difference({"allow"})
    if unknown_keys:
        raise ValueError("Unknown AnshPy plugin config key(s): " + ", ".join(sorted(unknown_keys)))
    if len(allowed) != len(set(allowed)):
        raise ValueError("AnshPy plugin allowlist contains duplicate entry points")
    return tuple(allowed)


def list_plugins(config_path: str | Path | None = None) -> tuple[dict[str, Any], ...]:
    """List entry point metadata and allowlist status without loading plugin code."""
    allowlist = set(_allowlist(config_path))
    points = _entry_points()
    return tuple(
        {
            "id": identifier,
            "name": point.name,
            "value": point.value,
            "distribution": _distribution_name(point),
            "allowlisted": identifier in allowlist,
        }
        for identifier, point in sorted(points.items())
    )


def _safe_metadata_text(value: Any) -> str | None:
    """Bound untrusted package metadata before including it in a report."""
    if not isinstance(value, str):
        return None
    cleaned = "".join(character for character in value if character.isprintable()).strip()
    if not cleaned:
        return None
    if len(cleaned) > _MAX_PLUGIN_METADATA_TEXT:
        return cleaned[:_MAX_PLUGIN_METADATA_TEXT] + "…"
    return cleaned


def _distribution_name(point: metadata.EntryPoint) -> str | None:
    distribution = point.dist
    if distribution is None:
        return None
    try:
        return _safe_metadata_text(_metadata_header(distribution.metadata, "Name"))
    except Exception:
        return None


def _metadata_header(package_metadata: Any, name: str) -> Any:
    try:
        return package_metadata[name]
    except (KeyError, TypeError):
        return None


def _distribution_metadata(point: metadata.EntryPoint) -> dict[str, str | None]:
    distribution = point.dist
    if distribution is None:
        return {"version": None, "license": None, "requires_python": None}
    try:
        version = _safe_metadata_text(distribution.version)
    except Exception:
        version = None
    try:
        package_metadata = distribution.metadata
        license_value = _metadata_header(package_metadata, "License-Expression") or (
            _metadata_header(package_metadata, "License")
        )
        license_name = _safe_metadata_text(license_value)
        requires_python = _safe_metadata_text(
            _metadata_header(package_metadata, "Requires-Python")
        )
    except Exception:
        license_name = None
        requires_python = None
    return {
        "version": version,
        "license": license_name,
        "requires_python": requires_python,
    }


def audit_plugins(config_path: str | Path | None = None) -> dict[str, Any]:
    """Report plugin metadata and configured trust without importing providers.

    An allowlist entry means that the consuming project permits AnshPy to load
    that provider. It does not verify the publisher, package provenance, or
    provider behavior.
    """
    allowlist = set(_allowlist(config_path))
    points = _entry_points()
    records: list[dict[str, Any]] = []
    for identifier, point in sorted(points.items()):
        package_metadata = _distribution_metadata(point)
        records.append(
            {
                "id": identifier,
                "name": _safe_metadata_text(point.name),
                "target": _safe_metadata_text(point.value),
                "distribution": _distribution_name(point),
                **package_metadata,
                "trust_status": (
                    "allowlisted" if identifier in allowlist else "not-allowlisted"
                ),
                "conformance_status": "not-checked",
                "provenance_status": "not-verified",
                "provider_code_loaded": False,
                "provider_code_may_have_run": False,
            }
        )
    missing = sorted(allowlist.difference(points))
    return {
        "schema": "anshpy.plugins/v1",
        "status": "complete",
        "plugins": records,
        "missing_allowlisted": missing,
        "allowlisted_count": len(allowlist),
        "installed_count": len(records),
        "provider_code_loaded": False,
        "provider_code_may_have_run": False,
        "trust_note": (
            "Allowlisting permits provider code to load; it does not establish "
            "that the code is safe."
        ),
        "provenance_note": "Package provenance and publisher identity were not verified.",
    }


def conformance_report(config_path: str | Path | None = None) -> dict[str, Any]:
    """Explicitly load allowlisted providers and report registry conformance.

    Loading an entry point executes provider code. A global validation failure
    is attributed as indeterminate to installed allowlisted providers because
    the cause can be a collision between providers rather than one provider.
    """
    report = audit_plugins(config_path)
    allowlisted = [
        record for record in report["plugins"] if record["trust_status"] == "allowlisted"
    ]
    report["provider_code_loaded"] = bool(allowlisted)
    if report["missing_allowlisted"]:
        report["status"] = "failed"
        report["error_type"] = "MissingAllowlistedEntryPoint"
        report["error"] = "One or more configured entry points are not installed."
        for record in allowlisted:
            record["conformance_status"] = "not-checked"
        return report
    report["provider_code_loaded"] = None
    report["provider_code_may_have_run"] = bool(allowlisted)
    for record in allowlisted:
        record["provider_code_loaded"] = None
        record["provider_code_may_have_run"] = True
    try:
        specs = validate_plugins(config_path)
    except Exception as error:
        report["status"] = "failed"
        report["error_type"] = type(error).__name__
        report["error"] = "Provider loading or registry validation failed."
        for record in allowlisted:
            record["conformance_status"] = "failed-or-indeterminate"
        return report
    report["status"] = "passed"
    report["provider_code_loaded"] = bool(allowlisted)
    report["validated_aliases"] = [spec.alias for spec in specs]
    for record in allowlisted:
        record["conformance_status"] = "passed"
        record["provider_code_loaded"] = True
    return report


def _load_registry(
    config_path: str | Path | None = None,
) -> tuple[_CacheKey, tuple[IntegrationSpec, ...]]:
    path = _config_path(config_path)
    allowed = _allowlist(config_path)
    points = _entry_points()
    fingerprint = tuple(
        sorted(
            (
                identifier,
                point.value,
                point.dist.version if point.dist is not None else None,
            )
            for identifier, point in points.items()
        )
    )
    cache_key: _CacheKey = (path, allowed, fingerprint)
    unknown = set(allowed).difference(points)
    if unknown:
        message = ", ".join(sorted(unknown))
        raise ValueError("Allowlisted plugin entry point(s) not installed: " + message)

    with _CACHE_LOCK:
        cached = _SPEC_CACHE.get(cache_key)
        if cached is not None:
            return cache_key, cached
        if cache_key in _LOADING:
            raise RuntimeError("An AnshPy plugin provider recursively requested plugin metadata")
        _LOADING.add(cache_key)
        try:
            specs: list[IntegrationSpec] = []
            for identifier in allowed:
                provider = points[identifier].load()
                if not callable(provider):
                    raise TypeError(
                        f"AnshPy plugin {identifier!r} must expose a callable provider"
                    )
                provided = provider()
                if isinstance(provided, (str, bytes)) or not isinstance(provided, Iterable):
                    raise TypeError(
                        f"AnshPy plugin {identifier!r} must return an iterable of IntegrationSpec"
                    )
                for spec in provided:
                    specs.append(spec)
                    if len(specs) > _MAX_PLUGIN_INTEGRATIONS:
                        raise ValueError(
                            "Configured plugins exceed the limit of "
                            f"{_MAX_PLUGIN_INTEGRATIONS} integration records"
                        )

            reserved = _RESERVED_NAMES | _PLUGIN_RESERVED_NAMES
            validate_registry((*INTEGRATIONS.values(), *specs), reserved_names=reserved)
            result = tuple(specs)
            _SPEC_CACHE[cache_key] = result
            while len(_SPEC_CACHE) > _MAX_CACHED_PLUGIN_CONFIGS:
                evicted_key = next(iter(_SPEC_CACHE))
                _SPEC_CACHE.pop(evicted_key, None)
                _NAMESPACES_BY_CONFIG.pop(evicted_key, None)
            return cache_key, result
        finally:
            _LOADING.discard(cache_key)


def validate_plugins(config_path: str | Path | None = None) -> tuple[IntegrationSpec, ...]:
    """Load configured allowlisted providers and validate their integration records."""
    _, specs = _load_registry(config_path)
    return specs


def get(alias: str, *, config_path: str | Path | None = None) -> ModuleType:
    """Load a configured plugin alias and return its original imported module."""
    cache_key, specs = _load_registry(config_path)
    with _CACHE_LOCK:
        if cache_key in _SPEC_CACHE:
            namespace = _NAMESPACES_BY_CONFIG.setdefault(cache_key, {})
        else:
            # Another thread may have evicted this key after _load_registry returned.
            namespace = {}
    for spec in specs:
        if spec.alias == alias:
            return _loader.load_spec(spec, namespace)
    raise KeyError(f"No allowlisted AnshPy plugin provides alias {alias!r}")


def __getattr__(name: str) -> ModuleType:
    """Resolve an allowlisted plugin integration by attribute access."""
    try:
        return get(name)
    except KeyError as error:
        raise AttributeError(str(error)) from error


def __dir__() -> list[str]:
    """Return only plugins already loaded into this module namespace."""
    loaded = {alias for namespace in _NAMESPACES_BY_CONFIG.values() for alias in namespace}
    return sorted(set(globals()).union(loaded))
