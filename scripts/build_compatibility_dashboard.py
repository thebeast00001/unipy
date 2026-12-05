"""Build static JSON and HTML compatibility reports from CI result artifacts."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .compatibility_matrix import expected_cells, load_matrix, version_at_least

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
_OUTCOMES = {"success", "failure", "cancelled", "unknown"}
_MAX_RESULTS = 1_000
_MAX_RESULT_BYTES = 256_000
_MAX_TOTAL_RESULT_BYTES = 10_000_000


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Reject ambiguous CI JSON objects instead of choosing the last field value."""
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _read_results(
    source: Path, *, expected: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    if not source.is_dir():
        raise ValueError(f"Compatibility result directory does not exist: {source}")
    paths: list[Path] = []
    for path in source.glob("result-*.json"):
        paths.append(path)
        if len(paths) > _MAX_RESULTS:
            raise ValueError(f"Compatibility dashboard accepts at most {_MAX_RESULTS} result files")
    if not paths and expected is None:
        raise ValueError(f"No compatibility result files were found in {source}")
    paths.sort()

    records: list[dict[str, Any]] = []
    identities: set[tuple[str, ...]] = set()
    versioned_matrix = expected is not None and any("version_track" in cell for cell in expected)
    expected_by_identity: dict[tuple[str, ...], dict[str, Any]] | None = (
        {
            (
                cell["alias"],
                cell["platform"],
                cell["python_version"],
                cell["version_track"],
            )
            if "version_track" in cell
            else (cell["alias"], cell["platform"], cell["python_version"]): cell
            for cell in expected
        }
        if expected is not None
        else None
    )
    total_bytes = 0
    for path in paths:
        try:
            with path.open("rb") as source_file:
                raw_payload = source_file.read(_MAX_RESULT_BYTES + 1)
            if len(raw_payload) > _MAX_RESULT_BYTES:
                raise ValueError(f"Compatibility result exceeds {_MAX_RESULT_BYTES:,} bytes")
            total_bytes += len(raw_payload)
            if total_bytes > _MAX_TOTAL_RESULT_BYTES:
                raise ValueError(
                    "Compatibility results exceed the "
                    f"{_MAX_TOTAL_RESULT_BYTES:,}-byte aggregate size limit"
                )
            payload = json.loads(
                raw_payload.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys
            )
        except (OSError, ValueError) as error:
            raise ValueError(f"Could not read compatibility result {path}: {error}") from error
        if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int:
            raise ValueError(f"Malformed compatibility result: {path}")
        expected_result_version = 2 if versioned_matrix else 1
        expected_result_fields = _VERSIONED_RESULT_FIELDS if versioned_matrix else _RESULT_FIELDS
        if (
            payload.get("schema_version") != expected_result_version
            or payload.keys() != expected_result_fields
        ):
            raise ValueError(f"Unsupported compatibility result schema: {path}")
        for field in ("alias", "distribution", "python_version", "platform", "outcome"):
            if not isinstance(payload.get(field), str) or not payload[field].strip():
                raise ValueError(f"Compatibility result {path} has invalid {field!r}")
        if not re.fullmatch(r"[0-9]+\.[0-9]+", payload["python_version"]):
            raise ValueError(f"Compatibility result {path} has an invalid Python version")
        if payload["outcome"] not in _OUTCOMES:
            raise ValueError(f"Compatibility result {path} has an unknown outcome")
        for field in ("installed_version", "tested_version_range"):
            if field in payload:
                value = payload[field]
                if value is not None and (not isinstance(value, str) or not value.strip()):
                    raise ValueError(f"Compatibility result {path} has invalid {field!r}")
        if versioned_matrix:
            track = payload.get("version_track")
            requested_version = payload.get("requested_version")
            allowed_tracks = {"minimum", "latest"}
            if expected is not None and any(
                cell.get("version_track") == "sample" for cell in expected
            ):
                allowed_tracks.add("sample")
            if not isinstance(track, str) or track not in allowed_tracks:
                raise ValueError(f"Compatibility result {path} has an invalid version track")
            if requested_version is not None and (
                not isinstance(requested_version, str) or not requested_version.strip()
            ):
                raise ValueError(f"Compatibility result {path} has an invalid requested version")
            if payload["outcome"] == "success" and payload["installed_version"] is None:
                raise ValueError(f"Successful compatibility result {path} has no installed version")
        observed_at_value = payload["observed_at"]
        if not isinstance(observed_at_value, str) or not observed_at_value.strip():
            raise ValueError(f"Compatibility result {path} has an invalid observed_at")
        try:
            observed_at = datetime.fromisoformat(observed_at_value.replace("Z", "+00:00"))
        except (TypeError, ValueError) as error:
            raise ValueError(f"Compatibility result {path} has an invalid observed_at") from error
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError(f"Compatibility result {path} observed_at must include a timezone")
        for field in ("source_revision", "workflow_run"):
            value = payload[field]
            if value is not None and (
                not isinstance(value, str)
                or not value.strip()
                or (field == "workflow_run" and len(value) > 200)
            ):
                raise ValueError(f"Compatibility result {path} has invalid {field!r}")
        revision = payload["source_revision"]
        if revision is not None and not re.fullmatch(r"[A-Fa-f0-9]{7,64}", revision):
            raise ValueError(f"Compatibility result {path} has an invalid source revision")
        identity = (
            (
                payload["alias"],
                payload["platform"],
                payload["python_version"],
                payload["version_track"],
            )
            if versioned_matrix
            else (payload["alias"], payload["platform"], payload["python_version"])
        )
        if identity in identities:
            raise ValueError(f"Duplicate compatibility result for {identity!r}")
        if expected_by_identity is not None:
            expected_cell = expected_by_identity.get(identity)
            if expected_cell is None:
                raise ValueError(f"Unexpected compatibility result for {identity!r}")
            if payload["distribution"] != expected_cell["distribution"]:
                raise ValueError(
                    f"Compatibility result for {identity!r} has an unexpected distribution"
                )
            if versioned_matrix:
                if payload["requested_version"] != expected_cell["requested_version"]:
                    raise ValueError(
                        f"Compatibility result for {identity!r} has an unexpected requested version"
                    )
                if (
                    identity[-1] in {"minimum", "sample"}
                    and payload["outcome"] == "success"
                    and payload["installed_version"] != expected_cell["requested_version"]
                ):
                    label = "Floor" if identity[-1] == "minimum" else "Sample"
                    raise ValueError(f"{label} compatibility result for {identity!r} "
                                     "did not install its exact requested version")
                if identity[-1] == "latest" and payload["outcome"] == "success":
                    floor_track = (
                        "sample"
                        if (*identity[:-1], "sample") in expected_by_identity
                        else "minimum"
                    )
                    floor_cell = expected_by_identity.get((*identity[:-1], floor_track))
                    minimum_version = (
                        floor_cell["requested_version"] if floor_cell is not None else None
                    )
                    if not isinstance(minimum_version, str) or not version_at_least(
                        payload["installed_version"], minimum_version
                    ):
                        raise ValueError(
                            f"Latest compatibility result for {identity!r} is below its floor"
                        )
        identities.add(identity)
        records.append(payload)

    records.sort(
        key=lambda row: (
            row["alias"],
            row["platform"],
            row["python_version"],
            row.get("version_track", ""),
        )
    )
    return records


def build_dashboard(
    source: Path,
    output: Path,
    summary_path: Path | None = None,
    matrix: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate CI result artifacts and write a static HTML/JSON dashboard."""
    expected = expected_cells(matrix) if matrix is not None else None
    records = _read_results(source, expected=expected)
    matrix_schema = matrix.get("schema") if matrix is not None else None
    versioned_matrix = isinstance(matrix_schema, str) and matrix_schema in {
        "anshpy.compatibility-matrix/v2",
        "anshpy.compatibility-matrix/v3",
    }
    sampled_matrix = matrix_schema == (
        "anshpy.compatibility-matrix/v3"
    )
    counts = {
        "total": len(records),
        "passed": sum(row["outcome"] == "success" for row in records),
        "failed": sum(row["outcome"] == "failure" for row in records),
        "cancelled": sum(row["outcome"] == "cancelled" for row in records),
        "unknown": sum(row["outcome"] == "unknown" for row in records),
    }
    coverage: dict[str, Any] | None = None
    version_evidence: list[dict[str, Any]] = []
    version_range_coverage: dict[str, Any] | None = None
    if expected is not None:
        observed_identities = {
            (
                (row["alias"], row["platform"], row["python_version"], row["version_track"])
                if versioned_matrix
                else (row["alias"], row["platform"], row["python_version"])
            )
            for row in records
        }
        missing_cells = [
            dict(cell)
            for cell in expected
            if (
                (
                    cell["alias"],
                    cell["platform"],
                    cell["python_version"],
                    cell["version_track"],
                )
                if versioned_matrix
                else (cell["alias"], cell["platform"], cell["python_version"])
            )
            not in observed_identities
        ]
        counts["expected"] = len(expected)
        counts["missing"] = len(missing_cells)
        coverage = {
            "expected_cells": len(expected),
            "observed_cells": len(records),
            "missing_cells": missing_cells,
            "complete": not missing_cells,
        }
        if versioned_matrix and matrix is not None:
            records_by_identity = {
                (row["alias"], row["platform"], row["python_version"], row["version_track"]): row
                for row in records
            }
            for integration in matrix["extras"].values():
                alias = integration["alias"]
                distribution = integration["distribution"]
                minimum_version = integration["minimum_version"]
                for platform in matrix["platforms"]:
                    for python_version in matrix["python_versions"]:
                        identity = (alias, platform, python_version)
                        minimum_record = records_by_identity.get((*identity, "minimum"))
                        sample_record = (
                            records_by_identity.get((*identity, "sample"))
                            if sampled_matrix
                            else None
                        )
                        latest_record = records_by_identity.get((*identity, "latest"))
                        minimum_installed = (
                            minimum_record["installed_version"] if minimum_record else None
                        )
                        sample_installed = (
                            sample_record["installed_version"] if sample_record else None
                        )
                        latest_installed = (
                            latest_record["installed_version"] if latest_record else None
                        )
                        verified = bool(
                            minimum_record
                            and (not sampled_matrix or sample_record)
                            and latest_record
                            and minimum_record["outcome"] == "success"
                            and (
                                not sampled_matrix or sample_record["outcome"] == "success"
                            )
                            and latest_record["outcome"] == "success"
                            and minimum_installed == minimum_version
                            and (
                                not sampled_matrix
                                or sample_installed == integration["sample_version"]
                            )
                            and version_at_least(
                                latest_installed,
                                integration["sample_version"]
                                if sampled_matrix
                                else minimum_version,
                            )
                        )
                        evidence_row = {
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
                            "latest_outcome": (
                                latest_record["outcome"] if latest_record else "missing"
                            ),
                            "verified": verified,
                        }
                        if sampled_matrix:
                            evidence_row.update(
                                {
                                    "sample_requested_version": integration["sample_version"],
                                    "sample_installed_version": sample_installed,
                                    "sample_outcome": (
                                        sample_record["outcome"]
                                        if sample_record
                                        else "missing"
                                    ),
                                }
                            )
                        version_evidence.append(evidence_row)
            version_evidence.sort(
                key=lambda item: (item["alias"], item["platform"], item["python_version"])
            )
            verified_ranges = sum(item["verified"] for item in version_evidence)
            version_range_coverage = {
                "expected_ranges": len(version_evidence),
                "verified_ranges": verified_ranges,
                "unverified_ranges": len(version_evidence) - verified_ranges,
                "complete": bool(version_evidence)
                and verified_ranges == len(version_evidence),
                "semantics": (
                    "minimum-sample-latest-tested"
                    if sampled_matrix
                    else "minimum-and-latest-endpoints-tested"
                ),
                "intermediate_versions_exhaustively_tested": False,
            }
            counts["expected_ranges"] = len(version_evidence)
            counts["verified_ranges"] = verified_ranges
            counts["unverified_ranges"] = len(version_evidence) - verified_ranges
            dashboard = {
                "schema": (
                    "anshpy.compatibility/v4"
                    if sampled_matrix
                    else "anshpy.compatibility/v3"
                ),
                "schema_version": 4 if sampled_matrix else 3,
                "generated_at": datetime.now(UTC).isoformat(),
                "expected_matrix": matrix,
                "coverage": coverage,
                "version_range_coverage": version_range_coverage,
                "version_evidence": version_evidence,
                "results": records,
                "summary": counts,
            }
        else:
            dashboard = {
                "schema": "anshpy.compatibility/v2",
                "schema_version": 2,
                "generated_at": datetime.now(UTC).isoformat(),
                "expected_matrix": matrix,
                "coverage": coverage,
                "results": records,
                "summary": counts,
            }
        display_records = list(records) + [
            {
                **cell,
                "installed_version": None,
                "outcome": "missing",
            }
            for cell in missing_cells
        ]
    else:
        dashboard = {
            "schema": "anshpy.compatibility/v1",
            "schema_version": 1,
            "generated_at": datetime.now(UTC).isoformat(),
            "results": records,
            "summary": counts,
        }
        display_records = records
    output.mkdir(parents=True, exist_ok=True)
    (output / "compatibility.json").write_text(
        json.dumps(dashboard, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    rows = "\n".join(
        "<tr>"
        f"<td>{html.escape(row['alias'])}</td>"
        f"<td>{html.escape(row['distribution'])}</td>"
        f"<td>{html.escape(row.get('version_track', 'observed'))}</td>"
        f"<td>{html.escape(row.get('requested_version') or 'latest')}</td>"
        f"<td>{html.escape(row['installed_version'] or 'not installed')}</td>"
        f"<td>{html.escape(row['python_version'])}</td>"
        f"<td>{html.escape(row['platform'])}</td>"
        f"<td>{html.escape(row.get('source_revision') or 'unavailable')}</td>"
        f"<td>{html.escape(row.get('workflow_run') or 'unavailable')}</td>"
        f"<td>{html.escape(row['outcome'])}</td>"
        "</tr>"
        for row in display_records
    )
    coverage_line = (
        f"<p>Matrix coverage: {coverage['observed_cells']} / "
        f"{coverage['expected_cells']} cells; "
        f"{len(coverage['missing_cells'])} missing.</p>"
        if coverage is not None
        else ""
    )
    version_coverage_line = (
        f"<p>Version ranges verified: {version_range_coverage['verified_ranges']} / "
        f"{version_range_coverage['expected_ranges']} environment pairs. "
        "Other intermediate versions are not exhaustively tested.</p>"
        if version_range_coverage is not None
        else ""
    )
    table_header = (
        "<tr><th>Alias</th><th>Distribution</th><th>Track</th><th>Requested</th>"
        "<th>Installed version</th><th>Python</th>"
        "<th>Runner</th><th>Revision</th><th>Workflow run</th><th>Outcome</th></tr>"
    )
    version_rows = "\n".join(
        "<tr>"
        f"<td>{html.escape(item['alias'])}</td>"
        f"<td>{html.escape(item['platform'])}</td>"
        f"<td>{html.escape(item['python_version'])}</td>"
        f"<td>{html.escape(item['minimum_requested_version'])}</td>"
        f"<td>{html.escape(item['minimum_installed_version'] or 'not installed')}</td>"
        f"<td>{html.escape(item.get('sample_requested_version', 'not sampled'))}</td>"
        f"<td>{html.escape(item.get('sample_installed_version') or 'not installed')}</td>"
        f"<td>{html.escape(item['latest_installed_version'] or 'not installed')}</td>"
        f"<td>{'verified' if item['verified'] else 'unverified'}</td>"
        "</tr>"
        for item in version_evidence
    )
    version_section = (
        "<h2>Tested package-version endpoints</h2>"
        "<p>Each row tests the configured minimum, a fixed intermediate sample, and pip's "
        "latest compatible release. Other intermediate versions are not individually tested.</p>"
        "<table><thead><tr><th>Alias</th><th>Runner</th><th>Python</th>"
        "<th>Minimum requested</th><th>Minimum installed</th>"
        "<th>Sample requested</th><th>Sample installed</th><th>Latest installed</th>"
        f"<th>Status</th></tr></thead><tbody>{version_rows}</tbody></table>"
        if version_evidence
        else ""
    )
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>AnshPy compatibility</title>
<style>
body{{
  font:16px system-ui,sans-serif;
  max-width:1100px;
  margin:3rem auto;
  padding:0 1rem;
  color:#172033;
}}
table{{border-collapse:collapse;width:100%}}
th,td{{text-align:left;padding:.65rem;border-bottom:1px solid #ccd3df}}
th{{background:#f2f5fa}}
</style>
</head>
<body>
<h1>AnshPy compatibility dashboard</h1>
<p>CI observations from this workflow run. Exact installed versions and tested
Python/platform/version-track cells are recorded. Version evidence reflects the
configured floor, sample release, and latest compatible release; it does not
assert that every version between them was individually tested.</p>
<p>Results: {counts['total']} total, {counts['passed']} passed,
{counts['failed']} failed, {counts['cancelled']} cancelled,
{counts['unknown']} unknown.</p>
{coverage_line}
{version_coverage_line}
{version_section}
<table><thead>{table_header}</thead>
<tbody>{rows}</tbody></table>
</body>
</html>
"""
    (output / "index.html").write_text(page, encoding="utf-8")
    if summary_path is not None:
        with summary_path.open("a", encoding="utf-8") as stream:
            stream.write("## AnshPy compatibility dashboard\n\n")
            stream.write(
                f"{counts['passed']} passed, {counts['failed']} failed, "
                f"{counts['cancelled']} cancelled, {counts['unknown']} unknown "
                f"across {counts['total']} CI cells.\n\n"
            )
            if coverage is not None:
                stream.write(
                    f"Coverage: {coverage['observed_cells']} / {coverage['expected_cells']} "
                    f"cells; {len(coverage['missing_cells'])} missing.\n\n"
                )
            if version_range_coverage is not None:
                stream.write(
                    f"Version ranges verified: {version_range_coverage['verified_ranges']} / "
                    f"{version_range_coverage['expected_ranges']} environment pairs. "
                    "Other intermediate versions are not exhaustively tested.\n\n"
                )
            stream.write("Download the `compatibility-dashboard` artifact for HTML and JSON.\n")
    return dashboard


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the CI compatibility evidence report")
    parser.add_argument("source", nargs="?", default="compatibility-results")
    parser.add_argument("output", nargs="?", default="compatibility-dashboard")
    parser.add_argument("summary", nargs="?")
    parser.add_argument("--matrix", help="matrix definition whose cell coverage must be reported")
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args(argv)
    try:
        matrix = load_matrix(Path(args.matrix)) if args.matrix else None
        dashboard = build_dashboard(
            Path(args.source),
            Path(args.output),
            Path(args.summary) if args.summary else None,
            matrix,
        )
    except (OSError, ValueError) as error:
        print(f"Could not build compatibility dashboard: {error}", file=sys.stderr)
        return 2
    print(json.dumps(dashboard["summary"], sort_keys=True))
    if args.require_complete and (
        not dashboard.get("coverage", {}).get("complete", False)
        or (
            "version_range_coverage" in dashboard
            and not dashboard["version_range_coverage"].get("complete", False)
        )
    ):
        print(
            "Compatibility cells or package-version endpoints are incomplete; "
            "see the generated dashboard.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
