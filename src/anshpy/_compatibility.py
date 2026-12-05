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
_SCHEMA_V3 = "anshpy.compatibility/v3"
_SCHEMA_V4 = "anshpy.compatibility/v4"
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
_VERSIONED_RESULT_FIELDS = {
    "schema_version",
    "alias",
    "distribution",
    "installed_version",
    "python_version",
    "platform",
    "version_track",
    "requested_version",
    "outcome",
    "observed_at",
    "source_revision",
    "workflow_run",
}
_SUMMARY_FIELDS = {"total", "passed", "failed", "cancelled", "unknown"}
_V2_SUMMARY_FIELDS = _SUMMARY_FIELDS | {"expected", "missing"}
_V3_SUMMARY_FIELDS = _V2_SUMMARY_FIELDS | {
    "expected_ranges",
    "verified_ranges",
    "unverified_ranges",
}
_V4_SUMMARY_FIELDS = _V3_SUMMARY_FIELDS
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
) -> tuple[dict[str, Any], builtins.list[dict[str, Any]]]:
    if not isinstance(value, dict):
        raise ValueError("compatibility manifest has an invalid expected matrix")
    matrix_schema = value.get("schema")
    matrix_version = (
        {
            "anshpy.compatibility-matrix/v1": 1,
            "anshpy.compatibility-matrix/v2": 2,
            "anshpy.compatibility-matrix/v3": 3,
        }.get(matrix_schema)
        if isinstance(matrix_schema, str)
        else None
    )
    versioned = matrix_version in {2, 3}
    expected_fields = (
        {"schema", "extras", "platforms", "python_versions", "version_tracks"}
        if versioned
        else {"schema", "extras", "platforms", "python_versions"}
    )
    if value.keys() != expected_fields:
        raise ValueError("compatibility manifest has an invalid expected matrix field set")
    if not isinstance(matrix_schema, str) or matrix_schema not in {
        "anshpy.compatibility-matrix/v1",
        "anshpy.compatibility-matrix/v2",
        "anshpy.compatibility-matrix/v3",
    }:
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
            or re.fullmatch(r"[A-Za-z0-9_.-]+", extra) is None
            or not isinstance(raw_record, dict)
            or raw_record.keys()
            != (
                {"alias", "distribution", "minimum_version", "sample_version"}
                if matrix_version == 3
                else {"alias", "distribution", "minimum_version"}
                if versioned
                else {"alias", "distribution"}
            )
        ):
            raise ValueError("compatibility manifest has an invalid expected integration")
        alias = raw_record.get("alias")
        distribution = raw_record.get("distribution")
        minimum_version = raw_record.get("minimum_version")
        sample_version = raw_record.get("sample_version")
        if (
            not isinstance(alias, str)
            or not isinstance(distribution, str)
            or (
                versioned
                and (
                    not isinstance(minimum_version, str)
                    or re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}", minimum_version)
                    is None
                )
            )
            or (
                matrix_version == 3
                and (
                    not isinstance(sample_version, str)
                    or not isinstance(minimum_version, str)
                    or re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}", sample_version)
                    is None
                    or not _version_at_least(sample_version, minimum_version)
                    or _version_at_least(minimum_version, sample_version)
                )
            )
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
        if versioned and isinstance(minimum_version, str):
            extras[extra]["minimum_version"] = minimum_version
        if matrix_version == 3 and isinstance(sample_version, str):
            extras[extra]["sample_version"] = sample_version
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
    version_tracks: list[str] = []
    if versioned:
        version_tracks = dimension("version_tracks", r"[a-z]+")
        valid_tracks = (
            ["minimum", "latest"]
            if matrix_version == 2
            else ["minimum", "sample", "latest"]
        )
        if version_tracks != valid_tracks:
            raise ValueError("compatibility manifest has invalid expected version tracks")
    multiplier = len(version_tracks) if versioned else 1
    if len(extras) * len(platforms) * len(python_versions) * multiplier > 1_000:
        raise ValueError("compatibility manifest expected matrix exceeds 1,000 cells")
    matrix = {
        "schema": matrix_schema,
        "extras": extras,
        "platforms": platforms,
        "python_versions": python_versions,
    }
    if versioned:
        matrix["version_tracks"] = version_tracks
    cells = [
        {
            "extra": extra,
            "alias": record["alias"],
            "distribution": record["distribution"],
            "platform": platform,
            "python_version": python_version,
            **(
                {
                    "version_track": track,
                    "requested_version": (
                        record["minimum_version"]
                        if track == "minimum"
                        else record["sample_version"]
                        if track == "sample"
                        else None
                    ),
                }
                if versioned
                else {}
            ),
        }
        for extra, record in extras.items()
        for platform in platforms
        for python_version in python_versions
        for track in (version_tracks if versioned else [""])
    ]
    cells.sort(
        key=lambda cell: (
            cell["alias"],
            cell["platform"],
            cell["python_version"],
            cell.get("version_track", ""),
        )
    )
    return matrix, cells


def _derive_version_evidence(
    expected_matrix: dict[str, Any], results: builtins.list[dict[str, Any]]
) -> builtins.list[dict[str, Any]]:
    records_by_identity = {
        (row["alias"], row["platform"], row["python_version"], row["version_track"]): row
        for row in results
    }
    evidence: builtins.list[dict[str, Any]] = []
    for integration in expected_matrix["extras"].values():
        alias = integration["alias"]
        distribution = integration["distribution"]
        minimum_version = integration["minimum_version"]
        has_sample = expected_matrix["schema"] == "anshpy.compatibility-matrix/v3"
        for platform in expected_matrix["platforms"]:
            for python_version in expected_matrix["python_versions"]:
                identity = (alias, platform, python_version)
                minimum_record = records_by_identity.get((*identity, "minimum"))
                sample_record = (
                    records_by_identity.get((*identity, "sample")) if has_sample else None
                )
                latest_record = records_by_identity.get((*identity, "latest"))
                minimum_installed = minimum_record["installed_version"] if minimum_record else None
                sample_installed = sample_record["installed_version"] if sample_record else None
                latest_installed = latest_record["installed_version"] if latest_record else None
                sample_succeeded = (
                    not has_sample
                    or (sample_record is not None and sample_record["outcome"] == "success")
                )
                sample_version_matches = (
                    not has_sample
                    or (
                        sample_record is not None
                        and sample_installed == integration["sample_version"]
                    )
                )
                verified = bool(
                    minimum_record
                    and latest_record
                    and sample_succeeded
                    and minimum_record["outcome"] == "success"
                    and latest_record["outcome"] == "success"
                    and minimum_installed == minimum_version
                    and sample_version_matches
                    and _version_at_least(
                        latest_installed,
                        integration["sample_version"] if has_sample else minimum_version,
                    )
                )
                row = {
                    "alias": alias,
                    "distribution": distribution,
                    "platform": platform,
                    "python_version": python_version,
                    "minimum_requested_version": minimum_version,
                    "minimum_installed_version": minimum_installed,
                    "minimum_outcome": (
                        minimum_record["outcome"] if minimum_record else "missing"
                    ),
                    "latest_installed_version": latest_installed,
                    "latest_outcome": latest_record["outcome"] if latest_record else "missing",
                    "verified": verified,
                }
                if has_sample:
                    row.update(
                        {
                            "sample_requested_version": integration["sample_version"],
                            "sample_installed_version": sample_installed,
                            "sample_outcome": (
                                sample_record["outcome"] if sample_record else "missing"
                            ),
                        }
                    )
                evidence.append(row)
    evidence.sort(key=lambda row: (row["alias"], row["platform"], row["python_version"]))
    return evidence


def _version_at_least(version: object, minimum: str) -> bool:
    """Compare bounded numeric releases without adding a runtime dependency."""
    if not isinstance(version, str) or re.fullmatch(
        r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}", version
    ) is None:
        return False
    installed_parts = [int(part) for part in version.split(".")]
    minimum_parts = [int(part) for part in minimum.split(".")]
    width = max(len(installed_parts), len(minimum_parts))
    installed_parts.extend([0] * (width - len(installed_parts)))
    minimum_parts.extend([0] * (width - len(minimum_parts)))
    return installed_parts >= minimum_parts


def _validate_manifest(payload: object) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("compatibility manifest must be a JSON object")
    version = payload.get("schema_version")
    if type(version) is not int or version not in {1, 2, 3, 4}:
        raise ValueError("unsupported compatibility manifest version")
    schema = {1: _SCHEMA_V1, 2: _SCHEMA_V2, 3: _SCHEMA_V3, 4: _SCHEMA_V4}[version]
    basic_fields = {"schema", "schema_version", "generated_at", "results", "summary"}
    extended_fields = basic_fields | {"expected_matrix", "coverage"}
    required = (
        basic_fields
        if version == 1
        else extended_fields
        if version == 2
        else extended_fields | {"version_range_coverage", "version_evidence"}
    )
    if payload.keys() != required:
        raise ValueError("compatibility manifest has an unexpected field set")
    if payload.get("schema") != schema:
        raise ValueError("unsupported compatibility manifest schema")

    expected_matrix: dict[str, Any] | None = None
    expected_cells: builtins.list[dict[str, Any]] | None = None
    versioned_records = version in {3, 4}
    expected_by_identity: dict[tuple[str, ...], dict[str, Any]] = {}
    if version in {2, 3, 4}:
        expected_matrix, expected_cells = _validate_expected_matrix(payload["expected_matrix"])
        expected_matrix_schema = expected_matrix["schema"]
        if (
            version == 2 and expected_matrix_schema != "anshpy.compatibility-matrix/v1"
        ) or (
            version == 3 and expected_matrix_schema != "anshpy.compatibility-matrix/v2"
        ) or (
            version == 4 and expected_matrix_schema != "anshpy.compatibility-matrix/v3"
        ):
            raise ValueError("compatibility manifest schema does not match its expected matrix")
        expected_by_identity = {
            (
                cell["alias"],
                cell["platform"],
                cell["python_version"],
                cell["version_track"],
            )
            if versioned_records
            else (cell["alias"], cell["platform"], cell["python_version"]): cell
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

    result_fields = _VERSIONED_RESULT_FIELDS if versioned_records else _RESULT_FIELDS
    record_schema_version = 2 if versioned_records else 1
    results: builtins.list[dict[str, Any]] = []
    identities: set[tuple[str, ...]] = set()
    for position, raw_record in enumerate(raw_results):
        if not isinstance(raw_record, dict) or raw_record.keys() != result_fields:
            raise ValueError(f"compatibility record {position} has an invalid field set")
        if (
            type(raw_record.get("schema_version")) is not int
            or raw_record["schema_version"] != record_schema_version
        ):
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
        if re.fullmatch(r"[0-9]+\.[0-9]+", raw_record["python_version"]) is None:
            raise ValueError(f"compatibility record {position} has an invalid Python version")
        if raw_record["outcome"] not in _OUTCOMES:
            raise ValueError(f"compatibility record {position} has an invalid outcome")
        for field in ("installed_version", "tested_version_range"):
            if field not in raw_record:
                continue
            value = raw_record[field]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"compatibility record {position} has invalid {field!r}")
        if versioned_records:
            track = raw_record.get("version_track")
            requested_version = raw_record.get("requested_version")
            allowed_tracks = {"minimum", "latest"}
            if version == 4:
                allowed_tracks.add("sample")
            if not isinstance(track, str) or track not in allowed_tracks:
                raise ValueError(f"compatibility record {position} has an invalid version track")
            if requested_version is not None and (
                not isinstance(requested_version, str) or not requested_version.strip()
            ):
                raise ValueError(
                    f"compatibility record {position} has an invalid requested version"
                )
            if raw_record["outcome"] == "success" and raw_record["installed_version"] is None:
                raise ValueError(
                    f"Successful compatibility record {position} has no installed version"
                )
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
        identity = (
            (
                alias,
                raw_record["platform"],
                raw_record["python_version"],
                raw_record["version_track"],
            )
            if versioned_records
            else (alias, raw_record["platform"], raw_record["python_version"])
        )
        if version in {2, 3, 4}:
            expected_cell = expected_by_identity.get(identity)
            if expected_cell is None:
                raise ValueError(f"compatibility record {position} is outside the expected matrix")
            if raw_record["distribution"] != expected_cell["distribution"]:
                raise ValueError(f"compatibility record {position} has an unexpected distribution")
            if versioned_records:
                if raw_record["requested_version"] != expected_cell["requested_version"]:
                    raise ValueError(
                        f"compatibility record {position} has an unexpected requested version"
                    )
                if (
                    raw_record["version_track"] in {"minimum", "sample"}
                    and raw_record["outcome"] == "success"
                    and raw_record["installed_version"] != expected_cell["requested_version"]
                ):
                    target = "floor" if raw_record["version_track"] == "minimum" else "sample"
                    raise ValueError(
                        f"{raw_record['version_track']} compatibility record did not install "
                        f"its exact {target}"
                    )
                if raw_record["version_track"] == "latest" and raw_record["outcome"] == "success":
                    floor_track = "sample" if version == 4 else "minimum"
                    floor_cell = expected_by_identity.get(
                        (alias, raw_record["platform"], raw_record["python_version"], floor_track)
                    )
                    minimum_version = (
                        floor_cell["requested_version"] if floor_cell is not None else None
                    )
                    if not isinstance(minimum_version, str) or not _version_at_least(
                        raw_record["installed_version"], minimum_version
                    ):
                        raise ValueError(
                            "latest compatibility record is below its configured floor/sample"
                        )
        if identity in identities:
            raise ValueError(f"compatibility manifest contains duplicate observation {identity!r}")
        identities.add(identity)
        results.append(raw_record)

    summary = payload.get("summary")
    summary_fields = (
        _SUMMARY_FIELDS
        if version == 1
        else _V2_SUMMARY_FIELDS
        if version == 2
        else _V3_SUMMARY_FIELDS
        if version == 3
        else _V4_SUMMARY_FIELDS
    )
    if not isinstance(summary, dict) or summary.keys() != summary_fields:
        raise ValueError("compatibility manifest summary has an invalid field set")
    expected_summary: dict[str, int] = {
        "total": len(results),
        "passed": sum(row["outcome"] == "success" for row in results),
        "failed": sum(row["outcome"] == "failure" for row in results),
        "cancelled": sum(row["outcome"] == "cancelled" for row in results),
        "unknown": sum(row["outcome"] == "unknown" for row in results),
    }
    if version in {2, 3, 4} and expected_cells is not None:
        expected_summary["expected"] = len(expected_cells)
        expected_summary["missing"] = len(expected_cells) - len(results)

    validated: dict[str, Any] = {
        "schema": schema,
        "schema_version": version,
        "generated_at": generated_at,
        "results": results,
    }
    if version in {2, 3, 4} and expected_matrix is not None and expected_cells is not None:
        observed_identities = {
            (
                (row["alias"], row["platform"], row["python_version"], row["version_track"])
                if versioned_records
                else (row["alias"], row["platform"], row["python_version"])
            )
            for row in results
        }
        missing_cells = [
            dict(cell)
            if versioned_records
            else {
                "alias": cell["alias"],
                "distribution": cell["distribution"],
                "platform": cell["platform"],
                "python_version": cell["python_version"],
            }
            for cell in expected_cells
            if (
                (
                    cell["alias"],
                    cell["platform"],
                    cell["python_version"],
                    cell["version_track"],
                )
                if versioned_records
                else (cell["alias"], cell["platform"], cell["python_version"])
            )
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
        expected_summary["expected"] = len(expected_cells)
        expected_summary["missing"] = len(missing_cells)
        validated["expected_matrix"] = expected_matrix
        validated["coverage"] = expected_coverage
        if versioned_records:
            evidence = _derive_version_evidence(expected_matrix, results)
            supplied_evidence = payload["version_evidence"]
            evidence_fields = set(evidence[0]) if evidence else set()
            if (
                not isinstance(supplied_evidence, builtins.list)
                or len(supplied_evidence) != len(evidence)
                or any(
                    not isinstance(item, dict)
                    or item.keys() != evidence_fields
                    or type(item.get("verified")) is not bool
                    for item in supplied_evidence
                )
                or supplied_evidence != evidence
            ):
                raise ValueError("compatibility version evidence does not match its result records")
            verified_ranges = sum(item["verified"] for item in evidence)
            expected_range_coverage = {
                "expected_ranges": len(evidence),
                "verified_ranges": verified_ranges,
                "unverified_ranges": len(evidence) - verified_ranges,
                "complete": bool(evidence) and verified_ranges == len(evidence),
                "semantics": (
                    "minimum-sample-latest-tested"
                    if expected_matrix["schema"] == "anshpy.compatibility-matrix/v3"
                    else "minimum-and-latest-endpoints-tested"
                ),
                "intermediate_versions_exhaustively_tested": False,
            }
            range_coverage = payload["version_range_coverage"]
            if (
                not isinstance(range_coverage, dict)
                or range_coverage.keys() != expected_range_coverage.keys()
                or type(range_coverage.get("expected_ranges")) is not int
                or type(range_coverage.get("verified_ranges")) is not int
                or type(range_coverage.get("unverified_ranges")) is not int
                or type(range_coverage.get("complete")) is not bool
                or type(range_coverage.get("intermediate_versions_exhaustively_tested")) is not bool
                or range_coverage != expected_range_coverage
            ):
                raise ValueError("compatibility version-range coverage does not match its records")
            expected_summary["expected_ranges"] = len(evidence)
            expected_summary["verified_ranges"] = verified_ranges
            expected_summary["unverified_ranges"] = len(evidence) - verified_ranges
            validated["version_evidence"] = evidence
            validated["version_range_coverage"] = expected_range_coverage

    if any(type(summary.get(key)) is not int for key in expected_summary) or summary != (
        expected_summary
    ):
        raise ValueError("compatibility manifest summary does not match its records")
    validated["summary"] = expected_summary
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
    if validated["schema_version"] in {3, 4}:
        if validated["summary"]["failed"]:
            validated["status"] = "failed"
        elif not validated["coverage"]["complete"] or not validated[
            "version_range_coverage"
        ]["complete"]:
            validated["status"] = "incomplete"
    elif validated["schema_version"] == 2 and not validated["coverage"]["complete"]:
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
    if manifest.get("schema_version") in {2, 3, 4}:
        versioned = manifest.get("schema_version") in {3, 4}
        expected_cells = [
            {
                "extra": extra,
                "alias": item["alias"],
                "distribution": item["distribution"],
                "platform": platform,
                "python_version": python_version,
                **(
                    {
                        "version_track": track,
                        "requested_version": (
                            item["minimum_version"]
                            if track == "minimum"
                            else item["sample_version"]
                            if track == "sample"
                            else None
                        ),
                    }
                    if versioned
                    else {}
                ),
            }
            for extra, item in manifest["expected_matrix"]["extras"].items()
            if item["alias"] == alias
            for platform in manifest["expected_matrix"]["platforms"]
            for python_version in manifest["expected_matrix"]["python_versions"]
            for track in (
                manifest["expected_matrix"]["version_tracks"] if versioned else [""]
            )
        ]
        expected_cells.sort(
            key=lambda cell: (
                cell["alias"],
                cell["platform"],
                cell["python_version"],
                cell.get("version_track", ""),
            )
        )
        observed_identities = {
            (
                (row["alias"], row["platform"], row["python_version"], row["version_track"])
                if versioned
                else (row["alias"], row["platform"], row["python_version"])
            )
            for row in observations
        }
        missing_cells = [
            cell
            if versioned
            else {
                "alias": cell["alias"],
                "distribution": cell["distribution"],
                "platform": cell["platform"],
                "python_version": cell["python_version"],
            }
            for cell in expected_cells
            if (
                (
                    cell["alias"],
                    cell["platform"],
                    cell["python_version"],
                    cell["version_track"],
                )
                if versioned
                else (cell["alias"], cell["platform"], cell["python_version"])
            )
            not in observed_identities
        ]
        coverage = {
            "expected_cells": len(expected_cells),
            "observed_cells": len(observations),
            "missing_cells": missing_cells,
            "complete": bool(expected_cells) and not missing_cells,
        }
        result["coverage"] = coverage
        result["manifest_coverage"] = manifest["coverage"]
        result["manifest_status"] = manifest["status"]
        if versioned:
            version_ranges = [
                item
                for item in manifest["version_evidence"]
                if item["alias"] == alias
            ]
            verified_ranges = sum(item["verified"] for item in version_ranges)
            range_coverage = {
                "expected_ranges": len(version_ranges),
                "verified_ranges": verified_ranges,
                "unverified_ranges": len(version_ranges) - verified_ranges,
                "complete": bool(version_ranges) and verified_ranges == len(version_ranges),
                "semantics": (
                    "minimum-sample-latest-tested"
                    if manifest["expected_matrix"]["schema"]
                    == "anshpy.compatibility-matrix/v3"
                    else "minimum-and-latest-endpoints-tested"
                ),
                "intermediate_versions_exhaustively_tested": False,
            }
            result["version_ranges"] = version_ranges
            result["version_range_coverage"] = range_coverage
        if not expected_cells:
            result["status"] = "not-observed"
        elif versioned and any(row["outcome"] == "failure" for row in observations):
            result["status"] = "failed"
        elif missing_cells:
            result["status"] = "incomplete"
        elif versioned and not result["version_range_coverage"]["complete"]:
            result["status"] = "incomplete"
        elif versioned and any(row["outcome"] != "success" for row in observations):
            result["status"] = "failed"
        else:
            result["status"] = "published"
    elif status == "published" and not observations:
        result["status"] = "not-observed"
    return result
