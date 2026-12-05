from __future__ import annotations

import json
from pathlib import Path

import pytest
from scripts import build_compatibility_dashboard as dashboard
from scripts import compatibility_matrix, record_ci_result
from scripts.build_compatibility_dashboard import build_dashboard


def make_result(
    *,
    alias: str = "np",
    platform: str = "windows-latest",
    python_version: str = "3.11",
    outcome: str = "success",
) -> dict[str, object]:
    distribution = {"np": "numpy", "pd": "pandas", "requests": "requests"}.get(
        alias, "numpy"
    )
    return {
        "schema_version": 1,
        "alias": alias,
        "distribution": distribution,
        "installed_version": "2.0.0",
        "python_version": python_version,
        "platform": platform,
        "tested_version_range": None,
        "outcome": outcome,
        "observed_at": "2026-12-04T00:00:00+00:00",
        "source_revision": "a" * 40,
        "workflow_run": "123/1",
    }


def write_result(directory: Path, name: str, record: dict[str, object]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(record), encoding="utf-8")


def test_dashboard_html_escapes_untrusted_result_text(tmp_path: Path) -> None:
    source = tmp_path / "results"
    output = tmp_path / "dashboard"
    write_result(source, "result-one.json", make_result(alias="<script>alert(1)</script>"))

    report = build_dashboard(source, output)
    page = (output / "index.html").read_text(encoding="utf-8")

    assert report["schema"] == "anshpy.compatibility/v1"
    assert report["summary"]["passed"] == 1
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page


def test_dashboard_rejects_boolean_schema_version(tmp_path: Path) -> None:
    source = tmp_path / "results"
    record = make_result()
    record["schema_version"] = True
    write_result(source, "result-one.json", record)

    with pytest.raises(ValueError, match="Malformed"):
        build_dashboard(source, tmp_path / "dashboard")


def test_dashboard_rejects_duplicate_json_keys(tmp_path: Path) -> None:
    source = tmp_path / "results"
    source.mkdir()
    (source / "result-one.json").write_text(
        '{"schema_version": 1, "schema_version": 1}', encoding="utf-8"
    )

    with pytest.raises(ValueError, match="duplicate JSON key"):
        build_dashboard(source, tmp_path / "dashboard")


def test_dashboard_enforces_an_aggregate_input_limit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    source = tmp_path / "results"
    write_result(source, "result-one.json", make_result())
    write_result(source, "result-two.json", make_result(platform="linux-latest"))
    monkeypatch.setattr(dashboard, "_MAX_TOTAL_RESULT_BYTES", 1)

    with pytest.raises(ValueError, match="aggregate size limit"):
        build_dashboard(source, tmp_path / "dashboard")


def test_dashboard_rejects_timezone_free_observation_time(tmp_path: Path) -> None:
    source = tmp_path / "results"
    record = make_result()
    record["observed_at"] = "2026-12-04T00:00:00"
    write_result(source, "result-one.json", record)

    with pytest.raises(ValueError, match="must include a timezone"):
        build_dashboard(source, tmp_path / "dashboard")


def test_dashboard_rejects_duplicate_matrix_cells(tmp_path: Path) -> None:
    source = tmp_path / "results"
    write_result(source, "result-one.json", make_result())
    write_result(source, "result-two.json", make_result())

    with pytest.raises(ValueError, match="Duplicate compatibility result"):
        build_dashboard(source, tmp_path / "dashboard")


def test_dashboard_rejects_missing_result_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        build_dashboard(tmp_path / "missing", tmp_path / "dashboard")


def test_shared_matrix_expands_to_36_unique_python_platform_cells() -> None:
    matrix = compatibility_matrix.load_matrix()
    cells = compatibility_matrix.expected_cells(matrix)
    github = compatibility_matrix.github_matrix(matrix)

    assert len(cells) == 36
    assert len({(cell["alias"], cell["platform"], cell["python_version"]) for cell in cells}) == 36
    assert github["python-version"] == ["3.11", "3.12", "3.13", "3.14"]
    assert set(github["extra"]) == {"numpy", "pandas", "requests"}


def test_result_recorder_rejects_a_python_matrix_runtime_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_OS", "ubuntu-latest")
    monkeypatch.setenv("MATRIX_PYTHON", "3.11")
    monkeypatch.setattr(record_ci_result.sys, "version_info", (3, 12, 0))

    with pytest.raises(SystemExit, match="requested Python 3.11, running Python 3.12"):
        record_ci_result.main()

    assert not (tmp_path / "compatibility-results").exists()


def test_dashboard_v2_reports_missing_expected_cells_and_keeps_exact_versions(
    tmp_path: Path,
) -> None:
    source = tmp_path / "results"
    output = tmp_path / "dashboard"
    matrix = {
        "schema": "anshpy.compatibility-matrix/v1",
        "extras": {"numpy": {"alias": "np", "distribution": "numpy"}},
        "platforms": ["ubuntu-latest", "windows-latest"],
        "python_versions": ["3.11", "3.12"],
    }
    write_result(source, "result-one.json", make_result(platform="ubuntu-latest"))
    write_result(source, "result-two.json", make_result(platform="windows-latest"))
    write_result(
        source,
        "result-three.json",
        make_result(platform="ubuntu-latest", python_version="3.12", outcome="failure"),
    )

    report = build_dashboard(source, output, matrix=matrix)
    page = (output / "index.html").read_text(encoding="utf-8")

    assert report["schema"] == "anshpy.compatibility/v2"
    assert report["summary"] == {
        "total": 3,
        "passed": 2,
        "failed": 1,
        "cancelled": 0,
        "unknown": 0,
        "expected": 4,
        "missing": 1,
    }
    assert report["coverage"]["complete"] is False
    assert report["coverage"]["missing_cells"] == [
        {
            "alias": "np",
            "distribution": "numpy",
            "platform": "windows-latest",
            "python_version": "3.12",
        }
    ]
    assert "2.0.0" in page
    assert "a" * 40 in page
    assert "123/1" in page
    assert "missing" in page
    assert "do not establish" in page


def test_dashboard_can_render_all_missing_cells_and_require_complete(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "empty-results"
    source.mkdir()
    output = tmp_path / "dashboard"
    matrix = {
        "schema": "anshpy.compatibility-matrix/v1",
        "extras": {"requests": {"alias": "requests", "distribution": "requests"}},
        "platforms": ["ubuntu-latest"],
        "python_versions": ["3.11"],
    }
    matrix_path = tmp_path / "matrix.json"
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

    result = dashboard.main(
        [str(source), str(output), "--matrix", str(matrix_path), "--require-complete"]
    )

    assert result == 1
    assert json.loads((output / "compatibility.json").read_text(encoding="utf-8"))["coverage"] == {
        "expected_cells": 1,
        "observed_cells": 0,
        "missing_cells": [
            {
                "alias": "requests",
                "distribution": "requests",
                "platform": "ubuntu-latest",
                "python_version": "3.11",
            }
        ],
        "complete": False,
    }
    assert "incomplete" in capsys.readouterr().err


def test_dashboard_rejects_result_outside_expected_matrix(tmp_path: Path) -> None:
    source = tmp_path / "results"
    write_result(source, "result-outside.json", make_result(python_version="3.12"))
    matrix = {
        "schema": "anshpy.compatibility-matrix/v1",
        "extras": {"numpy": {"alias": "np", "distribution": "numpy"}},
        "platforms": ["windows-latest"],
        "python_versions": ["3.11"],
    }

    with pytest.raises(ValueError, match="Unexpected compatibility result"):
        build_dashboard(source, tmp_path / "dashboard", matrix=matrix)


def test_record_ci_result_maps_extras_to_public_aliases(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_OS", "windows-latest")
    current_python = record_ci_result.sys.version_info
    monkeypatch.setenv("MATRIX_PYTHON", f"{current_python.major}.{current_python.minor}")
    monkeypatch.setenv("CI_STATUS", "success")
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)
    monkeypatch.setattr(record_ci_result.metadata, "version", lambda _: "2.1.0")

    assert record_ci_result.main() == 0
    files = list((tmp_path / "compatibility-results").glob("*.json"))
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["alias"] == "np"
    assert payload["distribution"] == "numpy"
    assert payload["installed_version"] == "2.1.0"
    assert payload["observed_at"].endswith("+00:00")
    assert payload["source_revision"] is None


def test_record_ci_result_rejects_unknown_matrix_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MATRIX_EXTRA", "unexpected")

    with pytest.raises(SystemExit, match="MATRIX_EXTRA"):
        record_ci_result.main()
