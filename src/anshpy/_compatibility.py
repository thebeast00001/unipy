"""Load and validate compatibility observations bundled with AnshPy."""

from __future__ import annotations

import builtins
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ._registry import INTEGRATIONS

_SCHEMA_V1 = "anshpy.compatibility/v1"
_SCHEMA_V2 = "anshpy.compatibility/v2"
_MAX_MANIFEST_BYTES = 10_000_000
_MANIFEST_PATH = Path(__file__).with_name("_compatibility.json")
_RESULT_FIELDS = {
    "schema_version",
    "alias",
    "distribution",
    "installed_version",
    "python_version",
    "platform",
    "tested_version_range",
    "outcome",
    "observed_at",
    "source_revision",
    "workflow_run",
}
_SUMMARY_FIELDS = {"total", "passed", "failed", "cancelled", "unknown"}
_V2_SUMMARY_FIELDS = _SUMMARY_FIELDS | {"expected", "missing"}
_OUTCOMES = {"success", "failure", "cancelled", "unknown"}


def _object_without_duplicate_keys(
    pairs: builtins.list[tuple[str, Any]],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _timestamp(value: object, *, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"compatibility manifest has an invalid {field}")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(f"compatibility manifest has an invalid {field}") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"compatibility manifest {field} must include a timezone")
    return value


def _validate_expected_matrix(
    value: object,
) -> tuple[dict[str, Any], builtins.list[dict[str, str]]]:
    if not isinstance(value, dict) or value.keys() != {
        "schema",
        "extras",
        "platforms",
        "python_versions",
    }:
        raise ValueError("compatibility manifest has an invalid expected matrix")
    if value.get("schema") != "anshpy.compatibility-matrix/v1":
        raise ValueError("compatibility manifest has an unsupported expected matrix schema")
    raw_extras = value.get("extras")
    if not isinstance(raw_extras, dict) or not raw_extras or len(raw_extras) > 100:
        raise ValueError("compatibility manifest has an invalid expected matrix extras map")
    extras: dict[str, dict[str, str]] = {}
    seen_aliases: set[str] = set()
    seen_distributions: set[str] = set()
    for extra, raw_record in raw_extras.items():
        if (
            not isinstance(extra, str)
            or not extra
            or not isinstance(raw_record, dict)
            or raw_record.keys() != {"alias", "distribution"}
        ):
            raise ValueError("compatibility manifest has an invalid expected integration")
        alias = raw_record.get("alias")
        distribution = raw_record.get("distribution")
        if (
            not isinstance(alias, str)
            or not isinstance(distribution, str)
        ):
            raise ValueError(
                "compatibility manifest has an unknown or mismatched expected integration"
            )
        spec = INTEGRATIONS.get(alias)
        if (
            spec is None
            or distribution != spec.distribution_name
            or alias in seen_aliases
            or distribution.casefold() in seen_distributions
        ):
            raise ValueError(
                "compatibility manifest has an unknown or mismatched expected integration"
            )
        extras[extra] = {"alias": alias, "distribution": distribution}
        seen_aliases.add(alias)
        seen_distributions.add(distribution.casefold())

    def dimension(name: str, pattern: str) -> builtins.list[str]:
        raw = value.get(name)
        if (
            not isinstance(raw, builtins.list)
            or not raw
            or len(raw) > 100
            or any(not isinstance(item, str) or re.fullmatch(pattern, item) is None for item in raw)
            or len(set(raw)) != len(raw)
        ):
            raise ValueError(f"compatibility manifest has an invalid expected {name}")
        return raw

    platforms = dimension("platforms", r"[A-Za-z0-9_.-]+")
    python_versions = dimension("python_versions", r"\d+\.\d+")
    if len(extras) * len(platforms) * len(python_versions) > 1_000:
        raise ValueError("compatibility manifest expected matrix exceeds 1,000 cells")
    matrix = {
        "schema": "anshpy.compatibility-matrix/v1",
        "extras": extras,
        "platforms": platforms,
        "python_versions": python_versions,
    }
    cells = [
        {
            "alias": record["alias"],
            "distribution": record["distribution"],
            "platform": platform,
            "python_version": python_version,
        }
        for record in extras.values()
        for platform in platforms
        for python_version in python_versions
    ]
    cells.sort(key=lambda cell: (cell["alias"], cell["platform"], cell["python_version"]))
    return matrix, cells


def _validate_manifest(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("compatibility manifest must be a JSON object")
    version = payload.get("schema_version")
    if type(version) is not int or version not in {1, 2}:
        raise ValueError("unsupported compatibility manifest version")
    schema = _SCHEMA_V1 if version == 1 else _SCHEMA_V2
    required = (
        {"schema", "schema_version", "generated_at", "results", "summary"}
        if version == 1
        else {
            "schema",
            "schema_version",
            "generated_at",
            "expected_matrix",
            "coverage",
            "results",
            "summary",
        }
    )
    if payload.keys() != required:
        raise ValueError("compatibility manifest has an unexpected field set")
    if payload.get("schema") != schema:
        raise ValueError("unsupported compatibility manifest schema")

    expected_matrix: dict[str, Any] | None = None
    expected_cells: builtins.list[dict[str, str]] | None = None
    expected_by_identity: dict[tuple[str, str, str], dict[str, str]] = {}
    if version == 2:
        expected_matrix, expected_cells = _validate_expected_matrix(payload["expected_matrix"])
        expected_by_identity = {
            (cell["alias"], cell["platform"], cell["python_version"]): cell
            for cell in expected_cells
        }

    raw_results = payload.get("results")
    if not isinstance(raw_results, builtins.list) or len(raw_results) > 1_000:
        raise ValueError("compatibility manifest results must be a list of at most 1,000 records")
    generated_at = payload.get("generated_at")
    if generated_at is not None:
        generated_at = _timestamp(generated_at, field="generated_at")
    elif raw_results:
        raise ValueError("compatibility manifest with results must include generated_at")

    results: builtins.list[dict[str, Any]] = []
    identities: set[tuple[str, str, str]] = set()
    for position, raw_record in enumerate(raw_results):
        if not isinstance(raw_record, dict) or raw_record.keys() != _RESULT_FIELDS:
            raise ValueError(f"compatibility record {position} has an invalid field set")
        if type(raw_record.get("schema_version")) is not int or raw_record["schema_version"] != 1:
            raise ValueError(f"compatibility record {position} has an unsupported version")
        alias = raw_record.get("alias")
        if not isinstance(alias, str) or alias not in INTEGRATIONS:
            raise ValueError(f"compatibility record {position} has an unknown alias")
        spec = INTEGRATIONS[alias]
        if raw_record.get("distribution") != spec.distribution_name:
            raise ValueError(f"compatibility record {position} has a mismatched distribution")
        for field in ("python_version", "platform", "outcome"):
            if not isinstance(raw_record.get(field), str) or not raw_record[field].strip():
                raise ValueError(f"compatibility record {position} has invalid {field!r}")
        if re.fullmatch(r"\d+\.\d+", raw_record["python_version"]) is None:
            raise ValueError(f"compatibility record {position} has an invalid Python version")
        if raw_record["outcome"] not in _OUTCOMES:
            raise ValueError(f"compatibility record {position} has an invalid outcome")
        for field in ("installed_version", "tested_version_range"):
            value = raw_record.get(field)
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"compatibility record {position} has invalid {field!r}")
        _timestamp(raw_record.get("observed_at"), field="observed_at")
        revision = raw_record.get("source_revision")
        if revision is not None and (
            not isinstance(revision, str) or re.fullmatch(r"[A-Fa-f0-9]{7,64}", revision) is None
        ):
            raise ValueError(f"compatibility record {position} has an invalid source revision")
        workflow_run = raw_record.get("workflow_run")
        if workflow_run is not None and (
            not isinstance(workflow_run, str) or not workflow_run.strip() or len(workflow_run) > 200
        ):
            raise ValueError(f"compatibility record {position} has an invalid workflow run")
        identity = (alias, raw_record["platform"], raw_record["python_version"])
        if version == 2:
            expected_cell = expected_by_identity.get(identity)
            if expected_cell is None:
                raise ValueError(f"compatibility record {position} is outside the expected matrix")
            if raw_record["distribution"] != expected_cell["distribution"]:
                raise ValueError(f"compatibility record {position} has an unexpected distribution")
        if identity in identities:
            raise ValueError(f"compatibility manifest contains duplicate observation {identity!r}")
        identities.add(identity)
        results.append(raw_record)

    summary = payload.get("summary")
    summary_fields = _SUMMARY_FIELDS if version == 1 else _V2_SUMMARY_FIELDS
    if not isinstance(summary, dict) or summary.keys() != summary_fields:
        raise ValueError("compatibility manifest summary has an invalid field set")
    expected_summary = {
        "total": len(results),
        "passed": sum(row["outcome"] == "success" for row in results),
        "failed": sum(row["outcome"] == "failure" for row in results),
        "cancelled": sum(row["outcome"] == "cancelled" for row in results),
        "unknown": sum(row["outcome"] == "unknown" for row in results),
    }
    if version == 2 and expected_cells is not None:
        expected_summary["expected"] = len(expected_cells)
        expected_summary["missing"] = len(expected_cells) - len(results)
    if any(type(summary.get(key)) is not int for key in expected_summary) or summary != (
        expected_summary
    ):
        raise ValueError("compatibility manifest summary does not match its records")
    validated = {
        "schema": schema,
        "schema_version": version,
        "generated_at": generated_at,
        "results": results,
        "summary": expected_summary,
    }
    if version == 2 and expected_matrix is not None and expected_cells is not None:
        observed_identities = {
            (row["alias"], row["platform"], row["python_version"]) for row in results
        }
        missing_cells = [
            {
                "alias": cell["alias"],
                "distribution": cell["distribution"],
                "platform": cell["platform"],
                "python_version": cell["python_version"],
            }
            for cell in expected_cells
            if (cell["alias"], cell["platform"], cell["python_version"])
            not in observed_identities
        ]
        expected_coverage = {
            "expected_cells": len(expected_cells),
            "observed_cells": len(results),
            "missing_cells": missing_cells,
            "complete": not missing_cells,
        }
        coverage = payload["coverage"]
        if (
            not isinstance(coverage, dict)
            or coverage.keys() != expected_coverage.keys()
            or type(coverage.get("expected_cells")) is not int
            or type(coverage.get("observed_cells")) is not int
            or type(coverage.get("complete")) is not bool
            or not isinstance(coverage.get("missing_cells"), builtins.list)
            or coverage != expected_coverage
        ):
            raise ValueError("compatibility manifest coverage does not match its records")
        validated["expected_matrix"] = expected_matrix
        validated["coverage"] = expected_coverage
    return validated


def _read_manifest() -> dict[str, Any]:
    try:
        with _MANIFEST_PATH.open("rb") as source:
            raw_payload = source.read(_MAX_MANIFEST_BYTES + 1)
    except FileNotFoundError:
        return {"status": "missing", "results": [], "generated_at": None}
    if len(raw_payload) > _MAX_MANIFEST_BYTES:
        raise ValueError("compatibility manifest exceeds its size limit")
    try:
        payload = json.loads(
            raw_payload.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
        )
    except (RecursionError, UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"compatibility manifest is invalid JSON: {error}") from error
    validated = _validate_manifest(payload)
    validated["status"] = "published" if validated["results"] else "not-published"
    if validated["schema_version"] == 2 and not validated["coverage"]["complete"]:
        validated["status"] = "incomplete"
    return validated


def observations_for(alias: str) -> dict[str, Any]:
    """Return validated, packaged CI observations for one integration alias."""
    try:
        manifest = _read_manifest()
    except (OSError, ValueError) as error:
        return {
            "status": "invalid",
            "generated_at": None,
            "observations": [],
            "error": str(error),
        }
    observations = [row for row in manifest["results"] if row["alias"] == alias]
    status = manifest["status"]
    result = {
        "status": status,
        "generated_at": manifest["generated_at"],
        "observations": observations,
    }
    if manifest.get("schema_version") == 2:
        expected_cells = [
            {
                "alias": item["alias"],
                "distribution": item["distribution"],
                "platform": platform,
                "python_version": python_version,
            }
            for item in manifest["expected_matrix"]["extras"].values()
            if item["alias"] == alias
            for platform in manifest["expected_matrix"]["platforms"]
            for python_version in manifest["expected_matrix"]["python_versions"]
        ]
        expected_cells.sort(
            key=lambda cell: (cell["alias"], cell["platform"], cell["python_version"])
        )
        observed_identities = {
            (row["alias"], row["platform"], row["python_version"])
            for row in observations
        }
        missing_cells = [
            cell
            for cell in expected_cells
            if (cell["alias"], cell["platform"], cell["python_version"])
            not in observed_identities
        ]
        result["coverage"] = {
            "expected_cells": len(expected_cells),
            "observed_cells": len(observations),
            "missing_cells": missing_cells,
            "complete": bool(expected_cells) and not missing_cells,
        }
        result["manifest_coverage"] = manifest["coverage"]
        result["manifest_status"] = manifest["status"]
        if not expected_cells:
            result["status"] = "not-observed"
        elif missing_cells:
            result["status"] = "incomplete"
        else:
            result["status"] = "published"
    elif status == "published" and not observations:
        result["status"] = "not-observed"
    return result
