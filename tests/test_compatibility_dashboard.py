from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest
from scripts import build_compatibility_dashboard as dashboard
from scripts import compatibility_matrix, install_compatibility_package, record_ci_result
from scripts.build_compatibility_dashboard import build_dashboard


def make_result(
    *,
    alias: str = "np",
    platform: str = "windows-latest",
    python_version: str = "3.11",
    outcome: str = "success",
) -> dict[str, object]:
    distribution = {
        "np": "numpy",
        "pd": "pandas",
        "requests": "requests",
        "httpx": "httpx",
        "rich": "rich",
        "click": "click",
    }.get(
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


def make_versioned_matrix(
    *,
    extras: dict[str, dict[str, str]] | None = None,
    platforms: list[str] | None = None,
    python_versions: list[str] | None = None,
) -> dict[str, object]:
    return {
        "schema": "anshpy.compatibility-matrix/v2",
        "extras": extras
        or {"numpy": {"alias": "np", "distribution": "numpy", "minimum_version": "2.3.5"}},
        "platforms": platforms or ["ubuntu-latest"],
        "python_versions": python_versions or ["3.11"],
        "version_tracks": ["minimum", "latest"],
    }


def make_versioned_result(
    *,
    alias: str = "np",
    platform: str = "ubuntu-latest",
    python_version: str = "3.11",
    track: str = "minimum",
    installed_version: str | None = None,
    outcome: str = "success",
) -> dict[str, object]:
    distribution, minimum = {
        "np": ("numpy", "2.3.5"),
        "pd": ("pandas", "3.0.0"),
        "requests": ("requests", "2.33.0"),
    }[alias]
    version = installed_version or (minimum if track == "minimum" else "2.4.6")
    return {
        "schema_version": 2,
        "alias": alias,
        "distribution": distribution,
        "installed_version": version,
        "python_version": python_version,
        "platform": platform,
        "version_track": track,
        "requested_version": minimum if track == "minimum" else None,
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


def test_boundary_matrix_expands_to_108_unique_version_cells() -> None:
    matrix = compatibility_matrix.load_matrix()
    cells = compatibility_matrix.expected_cells(matrix)
    github = compatibility_matrix.github_matrix(matrix)

    assert len(cells) == 108
    assert len(
        {
            (
                cell["alias"],
                cell["platform"],
                cell["python_version"],
                cell["version_track"],
            )
            for cell in cells
        }
    ) == 108
    assert github["python-version"] == ["3.11", "3.14"]
    assert set(github["extra"]) == {"numpy", "pandas", "requests", "httpx", "rich", "click"}
    assert github["version-track"] == ["minimum", "sample", "latest"]
    assert len(github["include"]) == 18
    assert github["include"][0]["target-version"] == "2.3.5"
    assert github["include"][1]["target-version"] == "2.4.1"


def test_pull_request_matrix_is_36_latest_only_cells() -> None:
    matrix = compatibility_matrix.load_matrix()
    github = compatibility_matrix.github_matrix(matrix, profile="pull-request")

    assert github["python-version"] == ["3.11", "3.14"]
    assert github["version-track"] == ["latest"]
    assert len(github["include"]) == 6
    assert all(entry["target-version"] == "" for entry in github["include"])
    assert (
        len(github["extra"])
        * len(github["os"])
        * len(github["python-version"])
        * len(github["version-track"])
        == 36
    )


def test_optional_extras_use_the_configured_ci_floors() -> None:
    root = Path(__file__).resolve().parents[1]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    optional_dependencies = project["project"]["optional-dependencies"]
    matrix = compatibility_matrix.load_matrix()

    for extra, integration in matrix["extras"].items():
        assert optional_dependencies[extra] == [
            f"{integration['distribution']}>={integration['minimum_version']}"
        ]


def test_matrix_rejects_nonintermediate_samples_and_unhashable_schemas(
    tmp_path: Path,
) -> None:
    matrix_path = tmp_path / "matrix.json"
    matrix = compatibility_matrix.load_matrix()
    matrix["extras"]["numpy"]["sample_version"] = matrix["extras"]["numpy"][
        "minimum_version"
    ]
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid or duplicate integration"):
        compatibility_matrix.load_matrix(matrix_path)

    matrix = compatibility_matrix.load_matrix()
    matrix["schema"] = []
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported compatibility matrix schema"):
        compatibility_matrix.load_matrix(matrix_path)


def test_legacy_versioned_matrix_remains_readable(tmp_path: Path) -> None:
    matrix = compatibility_matrix.load_matrix()
    matrix["schema"] = "anshpy.compatibility-matrix/v2"
    matrix["version_tracks"] = ["minimum", "latest"]
    for integration in matrix["extras"].values():
        integration.pop("sample_version")
    matrix_path = tmp_path / "legacy-matrix.json"
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

    loaded = compatibility_matrix.load_matrix(matrix_path)

    assert loaded["schema"] == "anshpy.compatibility-matrix/v2"
    assert len(compatibility_matrix.expected_cells(loaded)) == 72


@pytest.mark.parametrize(
    ("version", "minimum", "expected"),
    [
        ("2.3.5", "2.3.5", True),
        ("2.3.5.0", "2.3.5", True),
        ("2.3.10", "2.3.9", True),
        ("2.3.4", "2.3.5", False),
        ("2.3.5rc1", "2.3.5", False),
        ("9" * 10, "2.3.5", False),
    ],
)
def test_release_version_floor_comparison_is_numeric_and_bounded(
    version: str,
    minimum: str,
    expected: bool,
) -> None:
    assert compatibility_matrix.version_at_least(version, minimum) is expected


def test_result_recorder_rejects_a_python_matrix_runtime_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_OS", "ubuntu-latest")
    monkeypatch.setenv("MATRIX_PYTHON", "3.11")
    monkeypatch.setenv("MATRIX_VERSION_TRACK", "minimum")
    monkeypatch.setenv("MATRIX_TARGET_VERSION", "2.3.5")
    monkeypatch.setattr(record_ci_result.sys, "version_info", (3, 12, 0))

    with pytest.raises(SystemExit, match="requested Python 3.11, running Python 3.12"):
        record_ci_result.main()

    assert not (tmp_path / "compatibility-results").exists()


def test_dashboard_v3_reports_endpoint_evidence_and_missing_cells(
    tmp_path: Path,
) -> None:
    source = tmp_path / "results"
    output = tmp_path / "dashboard"
    matrix = make_versioned_matrix(platforms=["ubuntu-latest", "windows-latest"])
    write_result(
        source,
        "result-one.json",
        make_versioned_result(platform="ubuntu-latest", track="minimum"),
    )
    write_result(
        source,
        "result-two.json",
        make_versioned_result(platform="ubuntu-latest", track="latest"),
    )
    write_result(
        source,
        "result-three.json",
        make_versioned_result(platform="windows-latest", track="minimum"),
    )

    report = build_dashboard(source, output, matrix=matrix)
    page = (output / "index.html").read_text(encoding="utf-8")

    assert report["schema"] == "anshpy.compatibility/v3"
    assert report["summary"] == {
        "total": 3,
        "passed": 3,
        "failed": 0,
        "cancelled": 0,
        "unknown": 0,
        "expected": 4,
        "missing": 1,
        "expected_ranges": 2,
        "verified_ranges": 1,
        "unverified_ranges": 1,
    }
    assert report["coverage"]["complete"] is False
    assert report["coverage"]["missing_cells"][0]["version_track"] == "latest"
    assert report["version_range_coverage"] == {
        "expected_ranges": 2,
        "verified_ranges": 1,
        "unverified_ranges": 1,
        "complete": False,
        "semantics": "minimum-and-latest-endpoints-tested",
        "intermediate_versions_exhaustively_tested": False,
    }
    assert "2.3.5" in page
    assert "a" * 40 in page
    assert "123/1" in page
    assert "missing" in page
    assert "intermediate versions" in page.casefold()


def test_dashboard_v4_reports_exact_sample_and_range_evidence(tmp_path: Path) -> None:
    source = tmp_path / "results"
    output = tmp_path / "dashboard"
    matrix = compatibility_matrix.load_matrix()
    matrix.update(
        extras={"httpx": matrix["extras"]["httpx"]},
        platforms=["ubuntu-latest"],
        python_versions=["3.11"],
    )
    for index, (track, version, requested) in enumerate(
        (
            ("minimum", "0.27.2", "0.27.2"),
            ("sample", "0.28.1", "0.28.1"),
            ("latest", "0.29.0", None),
        )
    ):
        write_result(
            source,
            f"result-{index}.json",
            {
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
            },
        )

    report = build_dashboard(source, output, matrix=matrix)
    page = (output / "index.html").read_text(encoding="utf-8")

    assert report["schema"] == "anshpy.compatibility/v4"
    assert report["version_range_coverage"]["complete"] is True
    assert report["version_range_coverage"]["semantics"] == "minimum-sample-latest-tested"
    assert report["version_evidence"][0]["sample_installed_version"] == "0.28.1"
    assert report["version_evidence"][0]["verified"] is True
    assert "0.28.1" in page


def test_dashboard_can_render_all_missing_cells_and_require_complete(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    source = tmp_path / "empty-results"
    source.mkdir()
    output = tmp_path / "dashboard"
    matrix = make_versioned_matrix(
        extras={
            "requests": {
                "alias": "requests",
                "distribution": "requests",
                "minimum_version": "2.33.0",
            }
        }
    )
    matrix_path = tmp_path / "matrix.json"
    matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

    result = dashboard.main(
        [str(source), str(output), "--matrix", str(matrix_path), "--require-complete"]
    )

    assert result == 1
    report = json.loads((output / "compatibility.json").read_text(encoding="utf-8"))
    assert report["schema"] == "anshpy.compatibility/v3"
    assert report["coverage"]["expected_cells"] == 2
    assert report["coverage"]["observed_cells"] == 0
    assert len(report["coverage"]["missing_cells"]) == 2
    assert report["version_range_coverage"]["expected_ranges"] == 1
    assert report["version_range_coverage"]["unverified_ranges"] == 1
    assert report["version_range_coverage"]["complete"] is False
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
    monkeypatch.setenv("MATRIX_PYTHON", "3.11")
    monkeypatch.setenv("MATRIX_VERSION_TRACK", "minimum")
    monkeypatch.setenv("MATRIX_TARGET_VERSION", "2.3.5")
    monkeypatch.setenv("CI_STATUS", "success")
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    monkeypatch.delenv("GITHUB_RUN_ATTEMPT", raising=False)
    monkeypatch.setattr(record_ci_result.metadata, "version", lambda _: "2.3.5")
    monkeypatch.setattr(record_ci_result.sys, "version_info", (3, 11, 9))

    assert record_ci_result.main() == 0
    files = list((tmp_path / "compatibility-results").glob("*.json"))
    payload = json.loads(files[0].read_text(encoding="utf-8"))
    assert payload["alias"] == "np"
    assert payload["distribution"] == "numpy"
    assert payload["installed_version"] == "2.3.5"
    assert payload["version_track"] == "minimum"
    assert payload["requested_version"] == "2.3.5"
    assert payload["observed_at"].endswith("+00:00")
    assert payload["source_revision"] is None


def test_recorder_marks_latest_version_below_floor_as_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_OS", "ubuntu-latest")
    monkeypatch.setenv("MATRIX_PYTHON", "3.11")
    monkeypatch.setenv("MATRIX_VERSION_TRACK", "latest")
    monkeypatch.setenv("MATRIX_TARGET_VERSION", "")
    monkeypatch.setenv("CI_STATUS", "success")
    monkeypatch.setattr(record_ci_result.sys, "version_info", (3, 11, 9))
    monkeypatch.setattr(record_ci_result.metadata, "version", lambda _: "2.3.4")

    assert record_ci_result.main() == 0
    path = next((tmp_path / "compatibility-results").glob("*.json"))
    assert json.loads(path.read_text(encoding="utf-8"))["outcome"] == "failure"


def test_record_ci_result_rejects_unknown_matrix_extra(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MATRIX_EXTRA", "unexpected")

    with pytest.raises(SystemExit, match="MATRIX_EXTRA"):
        record_ci_result.main()


@pytest.mark.parametrize(
    ("track", "target", "expected_requirement"),
    [
        ("minimum", "2.3.5", "numpy==2.3.5"),
        ("sample", "2.4.1", "numpy==2.4.1"),
        ("latest", "", "numpy>=2.4.1"),
    ],
)
def test_compatibility_installer_uses_safe_exact_or_latest_requirement(
    monkeypatch: pytest.MonkeyPatch,
    track: str,
    target: str,
    expected_requirement: str,
) -> None:
    captured: dict[str, object] = {}

    def fake_run(
        command: list[str], *, check: bool, timeout: int
    ) -> subprocess.CompletedProcess[str]:
        captured["command"] = command
        captured["check"] = check
        captured["timeout"] = timeout
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_VERSION_TRACK", track)
    monkeypatch.setenv("MATRIX_TARGET_VERSION", target)
    monkeypatch.setattr(install_compatibility_package.subprocess, "run", fake_run)

    assert install_compatibility_package.main() == 0
    command = captured["command"]
    assert isinstance(command, list)
    assert command[-1] == expected_requirement
    assert "--only-binary=:all:" in command
    assert captured["check"] is False
    assert captured["timeout"] == 600


def test_compatibility_installer_rejects_target_version_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_VERSION_TRACK", "minimum")
    monkeypatch.setenv("MATRIX_TARGET_VERSION", "2.3.4")

    assert install_compatibility_package.main() == 2


def test_compatibility_installer_turns_timeout_into_a_clear_failure(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("MATRIX_EXTRA", "numpy")
    monkeypatch.setenv("MATRIX_VERSION_TRACK", "minimum")
    monkeypatch.setenv("MATRIX_TARGET_VERSION", "2.3.5")

    def timeout(command: list[str], *, check: bool, timeout: int) -> None:
        raise subprocess.TimeoutExpired(command, timeout)

    monkeypatch.setattr(install_compatibility_package.subprocess, "run", timeout)

    assert install_compatibility_package.main() == 1
    assert "timed out after 10 minutes" in capsys.readouterr().err


def test_dashboard_rejects_latest_endpoint_below_configured_floor(tmp_path: Path) -> None:
    source = tmp_path / "results"
    write_result(source, "result-minimum.json", make_versioned_result(track="minimum"))
    write_result(
        source,
        "result-latest.json",
        make_versioned_result(track="latest", installed_version="2.3.4"),
    )

    with pytest.raises(ValueError, match="below its floor"):
        build_dashboard(source, tmp_path / "dashboard", matrix=make_versioned_matrix())
