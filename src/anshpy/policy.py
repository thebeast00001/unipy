"""Read-only team policy profiles for selected AnshPy integrations."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from ._compatibility import observations_for
from ._registry import DEPRECATED_ALIASES, INTEGRATIONS, IntegrationSpec

SupportTierLimit = Literal["core", "supported", "experimental"]
_MAX_CONFIG_BYTES = 1_000_000
_MAX_ALIASES = 500
_PROFILE_RULES: Mapping[str, dict[str, Any]] = MappingProxyType(
    {
        "development": {
            "max_support_tier": "experimental",
            "require_installed": False,
            "require_tested_version_range": False,
            "require_compatibility_evidence": False,
        },
        "production": {
            "max_support_tier": "supported",
            "require_installed": True,
            "require_tested_version_range": False,
            "require_compatibility_evidence": False,
        },
        "strict": {
            "max_support_tier": "core",
            "require_installed": True,
            "require_tested_version_range": True,
            "require_compatibility_evidence": True,
        },
    }
)
_POLICY_KEYS = frozenset(
    {
        "profile",
        "max_support_tier",
        "require_installed",
        "require_tested_version_range",
        "require_compatibility_evidence",
    }
)
_TIER_ORDER = {"core": 0, "supported": 1, "experimental": 2}


def profiles() -> tuple[str, ...]:
    """Return built-in profile names in stable order."""
    return tuple(_PROFILE_RULES)


def _read_config(config_path: str | Path | None) -> Mapping[str, Any]:
    path = Path(config_path or "pyproject.toml")
    if not path.exists():
        if config_path is not None:
            raise FileNotFoundError(f"AnshPy policy config does not exist: {path}")
        return {}
    with path.open("rb") as source:
        raw = source.read(_MAX_CONFIG_BYTES + 1)
    if len(raw) > _MAX_CONFIG_BYTES:
        raise ValueError(f"AnshPy policy config exceeds {_MAX_CONFIG_BYTES:,} bytes")
    config = tomllib.loads(raw.decode("utf-8"))
    tool = config.get("tool", {})
    if not isinstance(tool, Mapping):
        raise ValueError("Policy config 'tool' section must be a TOML table")
    anshpy = tool.get("anshpy", {})
    if not isinstance(anshpy, Mapping):
        raise ValueError("Policy config 'tool.anshpy' section must be a TOML table")
    policy = anshpy.get("policy", {})
    if not isinstance(policy, Mapping):
        raise ValueError("Policy config 'tool.anshpy.policy' must be a TOML table")
    unknown = set(policy).difference(_POLICY_KEYS)
    if unknown:
        raise ValueError("Unknown AnshPy policy key(s): " + ", ".join(sorted(unknown)))
    return policy


def load_policy(config_path: str | Path | None = None) -> dict[str, Any]:
    """Load a named built-in profile and apply validated TOML overrides."""
    configured = _read_config(config_path)
    profile = configured.get("profile", "development")
    if not isinstance(profile, str) or profile not in _PROFILE_RULES:
        raise ValueError(f"profile must be one of: {', '.join(_PROFILE_RULES)}")
    rules = dict(_PROFILE_RULES[profile])
    for key, value in configured.items():
        if key == "profile":
            continue
        if key == "max_support_tier":
            if value not in _TIER_ORDER:
                raise ValueError("max_support_tier must be core, supported, or experimental")
        elif type(value) is not bool:
            raise ValueError(f"{key} must be a TOML boolean")
        rules[key] = value
    return {
        "schema": "anshpy.policy/v1",
        "profile": profile,
        "rules": rules,
        "source": "pyproject.toml" if configured else "built-in development profile",
        "online_lookup": False,
    }


def _installed_version(spec: IntegrationSpec) -> tuple[str | None, str]:
    if spec.distribution_name is None:
        return None, "standard-library"
    try:
        return metadata.version(spec.distribution_name), "installed"
    except metadata.PackageNotFoundError:
        return None, "not-installed"
    except Exception:
        return None, "metadata-error"


def check(
    aliases: Sequence[str], *, config_path: str | Path | None = None
) -> dict[str, Any]:
    """Evaluate selected catalog aliases against a local policy profile."""
    if isinstance(aliases, (str, bytes)) or not isinstance(aliases, Sequence):
        raise ValueError("aliases must be a sequence of catalog alias strings")
    if not aliases or len(aliases) > _MAX_ALIASES:
        raise ValueError(f"select between 1 and {_MAX_ALIASES} aliases")
    if any(not isinstance(alias, str) or not alias.strip() for alias in aliases):
        raise ValueError("each selected alias must be a non-empty string")
    if len(aliases) != len(set(aliases)):
        raise ValueError("selected aliases must be unique")

    policy = load_policy(config_path)
    rules = policy["rules"]
    max_tier = _TIER_ORDER[rules["max_support_tier"]]
    results: list[dict[str, Any]] = []
    for requested_alias in aliases:
        deprecated = DEPRECATED_ALIASES.get(requested_alias)
        spec_alias = deprecated.replacement_alias if deprecated is not None else requested_alias
        spec = INTEGRATIONS.get(spec_alias)
        if spec is None:
            raise ValueError(f"Unknown AnshPy integration alias {requested_alias!r}")
        version, installation_status = _installed_version(spec)
        compatibility = (
            {"status": "not-applicable", "successes": 0, "failures": 0}
            if spec.distribution_name is None
            else observations_for(spec.alias)
        )
        raw_observations = compatibility.get("observations", [])
        observations = (
            [item for item in raw_observations if isinstance(item, dict)]
            if isinstance(raw_observations, list)
            else []
        )
        successes = sum(item.get("outcome") == "success" for item in observations)
        failures = sum(item.get("outcome") == "failure" for item in observations)
        coverage = compatibility.get("coverage")
        version_range_coverage = compatibility.get("version_range_coverage")
        expected_ranges = (
            version_range_coverage.get("expected_ranges")
            if isinstance(version_range_coverage, dict)
            else None
        )
        has_tested_range = bool(
            spec.tested_version_range is not None
            or (type(expected_ranges) is int and expected_ranges > 0)
        )
        violations: list[dict[str, str]] = []
        if _TIER_ORDER[spec.support_tier] > max_tier:
            violations.append(
                {
                    "code": "support-tier-exceeds-policy",
                    "message": (
                        f"{spec.support_tier} support exceeds the configured "
                        f"{rules['max_support_tier']} limit."
                    ),
                }
            )
        if deprecated is not None:
            violations.append(
                {
                    "code": "deprecated-alias",
                    "message": (
                        f"Use {deprecated.replacement_alias!r}; {deprecated.migration_note}"
                    ),
                }
            )
        if rules["require_installed"] and spec.distribution_name is not None and version is None:
            code = (
                "package-metadata-error"
                if installation_status == "metadata-error"
                else "package-not-installed"
            )
            message = (
                "Installed distribution metadata could not be read."
                if installation_status == "metadata-error"
                else "The mapped distribution is not installed."
            )
            violations.append({"code": code, "message": message})
        if (
            rules["require_tested_version_range"]
            and spec.distribution_name is not None
            and not has_tested_range
        ):
            violations.append(
                {
                    "code": "tested-range-missing",
                    "message": "No tested version range is recorded for this integration.",
                }
            )
        if rules["require_compatibility_evidence"] and spec.distribution_name is not None:
            if not successes:
                violations.append(
                    {
                        "code": "compatibility-evidence-missing",
                        "message": (
                            "No successful bundled CI compatibility observation is available."
                        ),
                    }
                )
            if failures:
                violations.append(
                    {
                        "code": "compatibility-evidence-failed",
                        "message": f"{failures} bundled CI compatibility observation(s) failed.",
                    }
                )
            if compatibility.get("status") == "failed":
                violations.append(
                    {
                        "code": "compatibility-tests-failed",
                        "message": (
                            "The recorded compatibility matrix includes a failed endpoint test."
                        ),
                    }
                )
            if isinstance(coverage, dict) and coverage.get("complete") is False:
                missing_cells = coverage.get("missing_cells", [])
                violations.append(
                    {
                        "code": "compatibility-coverage-incomplete",
                        "message": (
                            f"{len(missing_cells)} expected CI compatibility cell(s) are missing."
                        ),
                    }
                )
            if (
                isinstance(version_range_coverage, dict)
                and version_range_coverage.get("complete") is False
            ):
                violations.append(
                    {
                        "code": "version-range-incomplete",
                        "message": (
                            f"{version_range_coverage.get('unverified_ranges', 0)} "
                            + (
                                "minimum/sample/latest release set(s) are not verified."
                                if version_range_coverage.get("semantics")
                                == "minimum-sample-latest-tested"
                                else "minimum/latest endpoint pair(s) are not verified."
                            )
                        ),
                    }
                )
        results.append(
            {
                "requested_alias": requested_alias,
                "alias": spec.alias,
                "distribution": spec.distribution_name,
                "installed_version": version,
                "installation_status": installation_status,
                "support_tier": spec.support_tier,
                "tested_version_range": spec.tested_version_range,
                "version_range_evidence": compatibility.get("version_ranges", []),
                "version_range_coverage": version_range_coverage,
                "compatibility": {
                    "status": compatibility.get("status", "unknown"),
                    "successful_observations": successes,
                    "failed_observations": failures,
                    "coverage": coverage,
                },
                "compliant": not violations,
                "violations": violations,
            }
        )
    failed = sum(not result["compliant"] for result in results)
    return {
        "schema": "anshpy.policy-check/v1",
        "status": "failed" if failed else "passed",
        "profile": policy["profile"],
        "rules": rules,
        "summary": {"selected": len(results), "compliant": len(results) - failed, "failed": failed},
        "results": results,
        "online_lookup": False,
    }


__all__ = ["check", "load_policy", "profiles"]
