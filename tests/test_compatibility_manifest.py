from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from scripts.build_compatibility_dashboard import build_dashboard

from anshpy import _compatibility as compatibility
from anshpy import catalog


def make_result(**overrides: object) -> dict[str, object]:
    result: dict[str, object] = {
        "schema_version": 1,
        "alias": "np",
        "distribution": "numpy",
        "installed_version": "2.0.0",
        "python_version": "3.11",
        "platform": "ubuntu-latest",
        "tested_version_range": None,
        "outcome": "success",
        "observed_at": "2026-12-04T00:00:00+00:00",
        "source_revision": "a" * 40,
        "workflow_run": "123/1",
    }
    result.update(overrides)
    return result


def make_manifest(*results: dict[str, object]) -> dict[str, Any]:
    outcomes = [row["outcome"] for row in results]
    return {
        "schema": "anshpy.compatibility/v1",
        "schema_version": 1,
        "generated_at": "2026-12-04T00:10:00+00:00" if results else None,
        "results": list(results),
        "summary": {
            "total": len(results),
            "passed": outcomes.count("success"),
            "failed": outcomes.count("failure"),
            "cancelled": outcomes.count("cancelled"),
            "unknown": outcomes.count("unknown"),
        },
    }


def make_manifest_v2(
    *results: dict[str, object], python_versions: list[str] | None = None
) -> dict[str, Any]:
    versions = python_versions or ["3.11"]
    matrix = {
        "schema": "anshpy.compatibility-matrix/v1",
        "extras": {"numpy": {"alias": "np", "distribution": "numpy"}},
        "platforms": ["ubuntu-latest"],
        "python_versions": versions,
    }
    observed = {
        (row["alias"], row["platform"], row["python_version"]) for row in results
    }
    missing = [
        {
            "alias": "np",
            "distribution": "numpy",
            "platform": "ubuntu-latest",
            "python_version": version,
        }
        for version in versions
        if ("np", "ubuntu-latest", version) not in observed
    ]
    outcomes = [row["outcome"] for row in results]
    return {
        "schema": "anshpy.compatibility/v2",
        "schema_version": 2,
        "generated_at": "2026-12-04T00:10:00+00:00",
        "expected_matrix": matrix,
        "coverage": {
            "expected_cells": len(versions),
            "observed_cells": len(results),
            "missing_cells": missing,
            "complete": not missing,
        },
        "results": list(results),
        "summary": {
            "total": len(results),
            "passed": outcomes.count("success"),
            "failed": outcomes.count("failure"),
            "cancelled": outcomes.count("cancelled"),
            "unknown": outcomes.count("unknown"),
            "expected": len(versions),
            "missing": len(missing),
        },
    }


def make_versioned_result(
    track: str = "minimum", *, outcome: str = "success", installed_version: str | None = None
) -> dict[str, object]:
    minimum_version = "2.3.5"
    return {
        "schema_version": 2,
        "alias": "np",
        "distribution": "numpy",
        "installed_version": installed_version
        or (minimum_version if track == "minimum" else "2.4.6"),
        "python_version": "3.11",
        "platform": "ubuntu-latest",
        "version_track": track,
        "requested_version": minimum_version if track == "minimum" else None,
        "outcome": outcome,
        "observed_at": "2026-12-04T00:00:00+00:00",
        "source_revision": "a" * 40,
        "workflow_run": "123/1",
    }


def make_manifest_v3(*results: dict[str, object]) -> dict[str, Any]:
    minimum_version = "2.3.5"
    matrix = {
        "schema": "anshpy.compatibility-matrix/v2",
        "extras": {
            "numpy": {
                "alias": "np",
                "distribution": "numpy",
                "minimum_version": minimum_version,
            }
        },
        "platforms": ["ubuntu-latest"],
        "python_versions": ["3.11"],
        "version_tracks": ["minimum", "latest"],
    }
    expected_cells = [
        {
            "extra": "numpy",
            "alias": "np",
            "distribution": "numpy",
            "platform": "ubuntu-latest",
            "python_version": "3.11",
            "version_track": track,
            "requested_version": minimum_version if track == "minimum" else None,
        }
        for track in ("minimum", "latest")
    ]
    observed = {(row["version_track"]) for row in results}
    missing_cells = [cell for cell in expected_cells if cell["version_track"] not in observed]
    by_track = {row["version_track"]: row for row in results}
    minimum = by_track.get("minimum")
    latest = by_track.get("latest")
    verified = bool(
        minimum
        and latest
        and minimum["outcome"] == "success"
        and latest["outcome"] == "success"
        and minimum["installed_version"] == minimum_version
        and isinstance(latest["installed_version"], str)
    )
    evidence = [
        {
            "alias": "np",
            "distribution": "numpy",
            "platform": "ubuntu-latest",
            "python_version": "3.11",
            "minimum_requested_version": minimum_version,
            "minimum_installed_version": minimum["installed_version"] if minimum else None,
            "minimum_outcome": minimum["outcome"] if minimum else "missing",
            "latest_installed_version": latest["installed_version"] if latest else None,
            "latest_outcome": latest["outcome"] if latest else "missing",
            "verified": verified,
        }
    ]
    verified_ranges = int(verified)
    outcomes = [row["outcome"] for row in results]
    return {
        "schema": "anshpy.compatibility/v3",
        "schema_version": 3,
        "generated_at": "2026-12-04T00:10:00+00:00",
        "expected_matrix": matrix,
        "coverage": {
            "expected_cells": 2,
            "observed_cells": len(results),
            "missing_cells": missing_cells,
            "complete": not missing_cells,
        },
        "version_range_coverage": {
            "expected_ranges": 1,
            "verified_ranges": verified_ranges,
            "unverified_ranges": 1 - verified_ranges,
            "complete": verified,
            "semantics": "minimum-and-latest-endpoints-tested",
            "intermediate_versions_exhaustively_tested": False,
        },
        "version_evidence": evidence,
        "results": list(results),
        "summary": {
            "total": len(results),
            "passed": outcomes.count("success"),
            "failed": outcomes.count("failure"),
            "cancelled": outcomes.count("cancelled"),
            "unknown": outcomes.count("unknown"),
            "expected": 2,
            "missing": len(missing_cells),
            "expected_ranges": 1,
            "verified_ranges": verified_ranges,
            "unverified_ranges": 1 - verified_ranges,
        },
    }


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.write_text(json.dumps(manifest), encoding="utf-8")


def test_v4_manifest_validates_sampled_version_evidence_offline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "results"
    source.mkdir()
    matrix = {
        "schema": "anshpy.compatibility-matrix/v3",
        "extras": {
            "httpx": {
                "alias": "httpx",
                "distribution": "httpx",
                "minimum_version": "0.27.2",
                "sample_version": "0.28.1",
            }
        },
        "platforms": ["ubuntu-latest"],
        "python_versions": ["3.11"],
        "version_tracks": ["minimum", "sample", "latest"],
    }
    for track, version, requested in (
        ("minimum", "0.27.2", "0.27.2"),
        ("sample", "0.28.1", "0.28.1"),
        ("latest", "0.29.0", None),
    ):
        result = {
            "schema_version": 2,
            "alias": "httpx",
            "distribution": "httpx",
            "installed_version": version,
            "python_version": "3.11",
            "platform": "ubuntu-latest",
            "version_track": track,
            "requested_version": requested,
            "outcome": "success",
            "observed_at": "2026-12-04T00:00:00+00:00",
            "source_revision": "a" * 40,
            "workflow_run": "123/1",
        }
        (source / f"result-{track}.json").write_text(json.dumps(result), encoding="utf-8")
    dashboard_path = tmp_path / "dashboard"
    dashboard = build_dashboard(source, dashboard_path, matrix=matrix)
    manifest_path = tmp_path / "compatibility.json"
    manifest_path.write_text(
        (dashboard_path / "compatibility.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", manifest_path)

    observed = compatibility.observations_for("httpx")
    passport = catalog.passport("httpx")

    assert dashboard["schema_version"] == 4
    assert observed["status"] == "published", observed
    assert observed["version_range_coverage"]["semantics"] == (
        "minimum-sample-latest-tested"
    )
    assert observed["version_ranges"][0]["sample_installed_version"] == "0.28.1"
    assert passport["compatibility"]["ci_version_range_coverage"]["complete"] is True

    forged = json.loads(manifest_path.read_text(encoding="utf-8"))
    forged["version_evidence"][0]["sample_installed_version"] = "99.99.99"
    write_manifest(manifest_path, forged)
    assert compatibility.observations_for("httpx")["status"] == "invalid"


def test_missing_manifest_reports_no_published_evidence(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", tmp_path / "missing.json")

    assert compatibility.observations_for("np") == {
        "status": "missing",
        "generated_at": None,
        "observations": [],
    }


def test_manifest_observation_is_exposed_in_passport(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest(make_result()))
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    passport = catalog.passport("np")

    assert passport["compatibility"]["status"] == "observed"
    assert passport["compatibility"]["ci_observations_status"] == "published"
    assert passport["compatibility"]["ci_observations_generated_at"] == (
        "2026-12-04T00:10:00+00:00"
    )
    assert passport["compatibility"]["ci_observations"] == [make_result()]


def test_v2_manifest_reports_complete_cell_coverage_in_passport(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest_v2(make_result()))
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")
    passport = catalog.passport("np")

    assert observed["status"] == "published"
    assert observed["coverage"]["complete"] is True
    assert passport["compatibility"]["status"] == "observed"
    assert passport["compatibility"]["ci_observations_coverage"]["expected_cells"] == 1


def test_v3_manifest_publishes_verified_minimum_and_latest_endpoints(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    manifest = make_manifest_v3(make_versioned_result(), make_versioned_result("latest"))
    write_manifest(path, manifest)
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")
    passport = catalog.passport("np")

    assert observed["status"] == "published"
    assert observed["version_range_coverage"]["complete"] is True
    assert observed["version_range_coverage"]["verified_ranges"] == 1
    assert observed["version_ranges"][0]["minimum_installed_version"] == "2.3.5"
    assert observed["version_ranges"][0]["latest_installed_version"] == "2.4.6"
    assert passport["compatibility"]["ci_version_range_coverage"]["complete"] is True


def test_v3_manifest_with_missing_endpoint_is_incomplete(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest_v3(make_versioned_result()))
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")
    passport = catalog.passport("np")

    assert observed["status"] == "incomplete"
    assert observed["coverage"]["missing_cells"][0]["version_track"] == "latest"
    assert observed["version_range_coverage"]["unverified_ranges"] == 1
    assert passport["compatibility"]["tested_version_range_status"] == "endpoint-incomplete"


def test_v3_manifest_reports_failed_endpoint_even_with_missing_cell(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(
        path,
        make_manifest_v3(make_versioned_result(track="minimum", outcome="failure")),
    )
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")

    assert observed["status"] == "failed"
    assert observed["coverage"]["complete"] is False
    assert observed["version_range_coverage"]["complete"] is False


def test_v3_manifest_rejects_forged_endpoint_summary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    manifest = make_manifest_v3(make_versioned_result(), make_versioned_result("latest"))
    manifest["version_evidence"][0]["latest_installed_version"] = "99.99.99"
    write_manifest(path, manifest)
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")

    assert observed["status"] == "invalid"
    assert "version evidence does not match" in observed["error"]


def test_v3_manifest_rejects_successful_floor_record_at_wrong_version(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    manifest = make_manifest_v3(
        make_versioned_result(installed_version="2.3.4"), make_versioned_result("latest")
    )
    write_manifest(path, manifest)
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")

    assert observed["status"] == "invalid"
    assert "exact floor" in observed["error"]


def test_v3_manifest_rejects_latest_endpoint_below_configured_floor(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    manifest = make_manifest_v3(
        make_versioned_result(),
        make_versioned_result("latest", installed_version="2.3.4"),
    )
    write_manifest(path, manifest)
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")

    assert observed["status"] == "invalid"
    assert "below its configured floor" in observed["error"]


def test_v2_incomplete_coverage_is_visible_and_not_presented_as_observed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest_v2(make_result(), python_versions=["3.11", "3.12"]))
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    observed = compatibility.observations_for("np")
    passport = catalog.passport("np")

    assert observed["status"] == "incomplete"
    assert observed["coverage"]["missing_cells"] == [
        {
            "alias": "np",
            "distribution": "numpy",
            "platform": "ubuntu-latest",
            "python_version": "3.12",
        }
    ]
    assert passport["compatibility"]["status"] == "incomplete"
    assert "incomplete-compatibility-observations" in passport["data_gaps"]


def test_v2_manifest_rejects_forged_coverage_summary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    manifest = make_manifest_v2(make_result(), python_versions=["3.11", "3.12"])
    manifest["coverage"]["missing_cells"] = []
    manifest["coverage"]["complete"] = True
    write_manifest(path, manifest)
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    result = compatibility.observations_for("np")

    assert result["status"] == "invalid"
    assert "coverage does not match" in result["error"]


def test_manifest_without_matching_alias_reports_not_observed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest(make_result()))
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    assert compatibility.observations_for("requests")["status"] == "not-observed"


@pytest.mark.parametrize(
    "change, message",
    [
        (
            lambda data: data.update(schema="unknown/v1"),
            "unsupported compatibility manifest schema",
        ),
        (lambda data: data["summary"].update(passed=4), "summary does not match"),
        (
            lambda data: data["results"][0].update(distribution="other-package"),
            "mismatched distribution",
        ),
        (
            lambda data: data["results"][0].update(observed_at="2026-12-04T00:00:00"),
            "must include a timezone",
        ),
        (
            lambda data: data["results"][0].update(source_revision="not-a-commit"),
            "invalid source revision",
        ),
    ],
)
def test_manifest_rejects_invalid_data(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    change: Any,
    message: str,
) -> None:
    path = tmp_path / "compatibility.json"
    manifest = make_manifest(make_result())
    change(manifest)
    write_manifest(path, manifest)
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    result = compatibility.observations_for("np")

    assert result["status"] == "invalid"
    assert message in result["error"]
    assert result["observations"] == []


def test_manifest_rejects_duplicate_json_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    path.write_text('{"schema":"a","schema":"b"}', encoding="utf-8")
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    result = compatibility.observations_for("np")

    assert result["status"] == "invalid"
    assert "duplicate JSON key" in result["error"]


def test_manifest_rejects_duplicate_alias_platform_python_cells(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest(make_result(), make_result()))
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)

    result = compatibility.observations_for("np")

    assert result["status"] == "invalid"
    assert "duplicate observation" in result["error"]


def test_manifest_size_is_limited(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "compatibility.json"
    write_manifest(path, make_manifest())
    monkeypatch.setattr(compatibility, "_MANIFEST_PATH", path)
    monkeypatch.setattr(compatibility, "_MAX_MANIFEST_BYTES", 1)

    result = compatibility.observations_for("np")

    assert result["status"] == "invalid"
    assert "exceeds its size limit" in result["error"]
