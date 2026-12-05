from __future__ import annotations

import json
from pathlib import Path

import pytest

from anshpy import _loader
from anshpy.cli import _tested_range_text, main


def test_plugin_config_error_is_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    missing = tmp_path / "missing.toml"

    result = main(["plugins", "list", "--config", str(missing), "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["valid"] is False
    assert report["error_type"] == "FileNotFoundError"
    assert report["provider_code_may_have_run"] is False


def test_plugin_audit_is_json_and_non_executing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.plugins.audit_plugins",
        lambda _: {
            "schema": "anshpy.plugins/v1",
            "status": "complete",
            "plugins": [],
            "missing_allowlisted": [],
            "allowlisted_count": 0,
            "installed_count": 0,
            "provider_code_loaded": False,
            "provider_code_may_have_run": False,
            "trust_note": "not a safety certification",
            "provenance_note": "not verified",
        },
    )

    result = main(["plugins", "audit", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.plugins/v1"
    assert report["provider_code_loaded"] is False


def test_probe_unsupported_backend_error_is_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["probe", "random", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "unsupported-backend"


def test_passport_command_emits_versioned_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["passport", "random", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.integration-passport/v1"
    assert report["identity"]["alias"] == "random"
    assert report["installation"]["status"] == "standard-library"


def test_tested_range_summary_distinguishes_incomplete_endpoint_proof() -> None:
    text = _tested_range_text(
        None,
        {
            "expected_ranges": 4,
            "verified_ranges": 3,
            "complete": False,
        },
    )

    assert text.startswith("incomplete: 3/4 minimum/latest endpoint pairs")
    assert "intermediate versions are not exhaustive" in text


def test_catalog_info_surfaces_compatibility_range_evidence(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.catalog.passport",
        lambda _alias: {
            "compatibility": {
                "tested_version_range": None,
                "tested_version_range_status": "endpoint-tested",
                "ci_observations_status": "published",
                "ci_version_range_coverage": {
                    "expected_ranges": 12,
                    "verified_ranges": 12,
                    "complete": True,
                },
            }
        },
    )

    result = main(["catalog", "info", "numpy"])

    output = capsys.readouterr().out
    assert result == 0
    assert "Tested version range: verified: 12/12 minimum/latest endpoint pairs" in output
    assert "Compatibility evidence: published" in output


def test_provenance_network_error_is_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.cli.provenance_report",
        lambda _: (_ for _ in ()).throw(RuntimeError("offline")),
    )

    result = main(["provenance", "requests", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["error"] == "offline"
    assert report["error_type"] == "RuntimeError"


def test_snapshot_export_write_error_is_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "missing" / "registry.json"

    result = main(["snapshot", "export", str(target), "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["valid"] is False
    assert report["error_type"] == "FileNotFoundError"


def test_trace_reports_only_the_selected_integration(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events = (
        _loader.ImportEvent("requests", "requests", "loaded", 3.0),
        _loader.ImportEvent("random", "random", "loaded", 1.0),
    )
    monkeypatch.setattr(_loader, "get_import_trace", lambda: events)

    result = main(["trace", "random", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["trace"]["alias"] == "random"
    assert report["trace"]["module_name"] == "random"


def test_plain_cli_error_strips_terminal_control_characters(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["explain", "missing\x1b[2Jname"])

    output = capsys.readouterr().out
    assert result == 2
    assert "\x1b" not in output
    assert "missing [2Jname" in output
