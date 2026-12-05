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

from .compatibility_matrix import expected_cells, load_matrix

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
    source: Path, *, expected: list[dict[str, str]] | None = None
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
    identities: set[tuple[str, str, str]] = set()
    expected_by_identity = (
        {
            (cell["alias"], cell["platform"], cell["python_version"]): cell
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
        if payload.get("schema_version") != 1 or payload.keys() != _RESULT_FIELDS:
            raise ValueError(f"Unsupported compatibility result schema: {path}")
        for field in ("alias", "distribution", "python_version", "platform", "outcome"):
            if not isinstance(payload.get(field), str) or not payload[field].strip():
                raise ValueError(f"Compatibility result {path} has invalid {field!r}")
        if not re.fullmatch(r"\d+\.\d+", payload["python_version"]):
            raise ValueError(f"Compatibility result {path} has an invalid Python version")
        if payload["outcome"] not in _OUTCOMES:
            raise ValueError(f"Compatibility result {path} has an unknown outcome")
        for field in ("installed_version", "tested_version_range"):
            value = payload[field]
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise ValueError(f"Compatibility result {path} has invalid {field!r}")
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
        identity = (payload["alias"], payload["platform"], payload["python_version"])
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
        identities.add(identity)
        records.append(payload)

    records.sort(key=lambda row: (row["alias"], row["platform"], row["python_version"]))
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
    counts = {
        "total": len(records),
        "passed": sum(row["outcome"] == "success" for row in records),
        "failed": sum(row["outcome"] == "failure" for row in records),
        "cancelled": sum(row["outcome"] == "cancelled" for row in records),
        "unknown": sum(row["outcome"] == "unknown" for row in records),
    }
    coverage: dict[str, Any] | None = None
    if expected is not None:
        observed_identities = {
            (row["alias"], row["platform"], row["python_version"]) for row in records
        }
        missing_cells = [
            {
                "alias": cell["alias"],
                "distribution": cell["distribution"],
                "platform": cell["platform"],
                "python_version": cell["python_version"],
            }
            for cell in expected
            if (cell["alias"], cell["platform"], cell["python_version"])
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
    table_header = (
        "<tr><th>Alias</th><th>Distribution</th><th>Version</th><th>Python</th>"
        "<th>Runner</th><th>Revision</th><th>Workflow run</th><th>Outcome</th></tr>"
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
Python/platform cells are recorded. Unpinned upstream releases do not establish
tested version ranges.</p>
<p>Results: {counts['total']} total, {counts['passed']} passed,
{counts['failed']} failed, {counts['cancelled']} cancelled,
{counts['unknown']} unknown.</p>
{coverage_line}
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
    if args.require_complete and not dashboard.get("coverage", {}).get("complete", False):
        print("Compatibility matrix is incomplete; see the generated dashboard.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
