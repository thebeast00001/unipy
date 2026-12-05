from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

import anshpy
from anshpy import _diagnostics
from anshpy import _environment as environment
from anshpy._registry import INTEGRATIONS
from anshpy.cli import main


def make_capture(
    *,
    version: str = "2.0.0",
    captured_at: str = "2026-12-04T00:00:00+00:00",
) -> dict[str, Any]:
    return {
        "schema": "anshpy.environment/v1",
        "schema_version": 1,
        "captured_at": captured_at,
        "anshpy_version": "0.1.0",
        "registry_version": "1.3.0",
        "environment": {
            "python_implementation": "CPython",
            "python_version": "3.14.3",
            "python_abi_platform": "win-amd64",
            "operating_system": "Windows",
            "operating_system_release": "11",
            "machine": "AMD64",
            "sys_platform": "win32",
            "os_name": "nt",
        },
        "integrations": [
            {
                "alias": "np",
                "import_module": "numpy",
                "distribution": "numpy",
                "support_tier": "supported",
                "installation_status": "installed",
                "installed_version": version,
                "tested_version_range": None,
            }
        ],
    }


def write_capture(path: Path, capture: dict[str, Any]) -> None:
    path.write_text(json.dumps(capture), encoding="utf-8")


def test_environment_api_is_lazily_available_on_root_namespace() -> None:
    assert "environment" in dir(anshpy)
    assert callable(anshpy.environment.capture)


def test_capture_records_local_metadata_without_importing_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected_fingerprint = {
        "anshpy_version": "0.1.0",
        "python_implementation": "CPython",
        "python_version": "3.14.3",
        "python_abi_platform": "win-amd64",
        "operating_system": "Windows",
        "operating_system_release": "11",
        "machine": "AMD64",
        "sys_platform": "win32",
        "os_name": "nt",
    }
    monkeypatch.setattr(_diagnostics, "environment_fingerprint", lambda: expected_fingerprint)
    monkeypatch.setattr(environment, "_installed_version", lambda _: ("2.1.0", "installed"))

    result = environment.capture()

    assert result["schema"] == "anshpy.environment/v1"
    assert result["registry_version"] == "1.3.0"
    assert len(result["integrations"]) == len(INTEGRATIONS)
    numpy_record = next(item for item in result["integrations"] if item["alias"] == "np")
    assert numpy_record["installed_version"] == "2.1.0"
    assert result["environment"] == {
        key: value for key, value in expected_fingerprint.items() if key != "anshpy_version"
    }


def test_export_writes_a_valid_capture_and_comparison_ignores_capture_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(environment, "capture", lambda: make_capture())
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    environment.export(first)
    write_capture(second, make_capture(captured_at="2026-12-05T00:00:00+00:00"))

    report = environment.compare(first, second)

    assert report["status"] == "identical"
    assert report["change_count"] == 0
    assert report["before_captured_at"] != report["after_captured_at"]


def test_comparison_reports_runtime_and_package_changes(tmp_path: Path) -> None:
    before = make_capture()
    after = make_capture(version="2.1.0", captured_at="2026-12-05T00:00:00+00:00")
    after["environment"]["python_version"] = "3.13.2"
    first = tmp_path / "before.json"
    second = tmp_path / "after.json"
    write_capture(first, before)
    write_capture(second, after)

    report = environment.compare(first, second)

    changed = {(row.get("alias"), row["field"]) for row in report["changes"]}
    assert report["status"] == "different"
    assert (None, "python_version") in changed
    assert ("np", "installed_version") in changed


@pytest.mark.parametrize(
    "content, message",
    [
        ('{"schema":"one","schema":"two"}', "duplicate JSON key"),
        ("{}", "unexpected field set"),
    ],
)
def test_reader_rejects_duplicate_keys_and_malformed_schema(
    tmp_path: Path,
    content: str,
    message: str,
) -> None:
    path = tmp_path / "invalid.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        environment.read_capture(path)


def test_reader_rejects_oversized_capture(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "large.json"
    path.write_text(json.dumps(make_capture()), encoding="utf-8")
    monkeypatch.setattr(environment, "_MAX_CAPTURE_BYTES", 1)

    with pytest.raises(ValueError, match="size limit"):
        environment.read_capture(path)


def test_environment_capture_cli_writes_snapshot_and_json_summary(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "environment.json"

    result = main(["environment", "capture", str(path), "--json"])

    summary = json.loads(capsys.readouterr().out)
    saved = environment.read_capture(path)
    assert result == 0
    assert summary["saved"] is True
    assert summary["integrations"] == len(saved["integrations"])


def test_environment_compare_cli_reports_invalid_capture_as_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "missing.json"
    result = main(["environment", "compare", str(missing), str(missing), "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["ok"] is False
    assert report["error_type"] == "FileNotFoundError"
