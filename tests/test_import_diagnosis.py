from __future__ import annotations

import json
from types import ModuleType
from typing import Any

import pytest

from anshpy import _diagnostics as diagnostics
from anshpy._errors import MissingIntegrationError
from anshpy._registry import INTEGRATIONS
from anshpy.cli import main


def report_for(installation_status: str = "installed") -> dict[str, Any]:
    return {
        "installation_status": installation_status,
        "installed_version": "2.0.0" if installation_status == "installed" else None,
    }


def test_diagnosis_reports_success_without_a_repair_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = INTEGRATIONS["random"]
    monkeypatch.setattr(diagnostics, "integration_report", lambda _: report_for())
    monkeypatch.setattr(diagnostics, "load_spec", lambda *_: ModuleType("random"))

    result = diagnostics.diagnose_integration(spec)

    assert result["status"] == "import-ok"
    assert result["import_succeeded"] is True
    assert result["import_attempted"] is True
    assert result["error_chain"] == []
    assert result["repair_plan"]["status"] == "no-action-needed"
    assert result["repair_plan"]["executed"] is False


def test_diagnosis_offers_alternative_install_commands_for_missing_package(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = INTEGRATIONS["np"]
    monkeypatch.setattr(
        diagnostics, "integration_report", lambda _: report_for("not-installed")
    )

    def fail_import(*_: object) -> ModuleType:
        error = ModuleNotFoundError("No module named 'numpy'", name="numpy")
        raise MissingIntegrationError(spec) from error

    monkeypatch.setattr(diagnostics, "load_spec", fail_import)

    result = diagnostics.diagnose_integration(spec)
    action = result["repair_plan"]["actions"][0]

    assert result["status"] == "missing-package"
    assert result["root_cause"]["missing_module"] == "numpy"
    assert action["commands"] == [
        ["python", "-m", "pip", "install", "numpy"],
        ["uv", "add", "numpy"],
    ]
    assert action["commands_are_alternatives"] is True
    assert result["repair_plan"]["executed"] is False


def test_diagnosis_distinguishes_missing_import_path_from_missing_distribution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = INTEGRATIONS["np"]
    monkeypatch.setattr(diagnostics, "integration_report", lambda _: report_for("installed"))

    def fail_import(*_: object) -> ModuleType:
        error = ModuleNotFoundError("No module named 'numpy'", name="numpy")
        raise MissingIntegrationError(spec) from error

    monkeypatch.setattr(diagnostics, "load_spec", fail_import)

    result = diagnostics.diagnose_integration(spec)

    assert result["status"] == "integration-module-missing"
    assert result["repair_plan"]["actions"][0]["commands"][0] == [
        "python",
        "-m",
        "pip",
        "show",
        "numpy",
    ]
    assert result["repair_plan"]["status"] == "review-required"


def test_diagnosis_reports_transitive_missing_module_without_guessing_distribution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = INTEGRATIONS["requests"]
    monkeypatch.setattr(diagnostics, "integration_report", lambda _: report_for("installed"))

    def fail_import(*_: object) -> ModuleType:
        raise ModuleNotFoundError("No module named 'dependency_xyz'", name="dependency_xyz")

    monkeypatch.setattr(diagnostics, "load_spec", fail_import)

    result = diagnostics.diagnose_integration(spec)

    assert result["status"] == "missing-dependency"
    assert result["root_cause"]["missing_module"] == "dependency_xyz"
    actions = result["repair_plan"]["actions"]
    assert actions[1]["commands"] == []
    assert "will not guess" in actions[1]["action"]


def test_diagnosis_identifies_native_library_failures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = INTEGRATIONS["np"]
    monkeypatch.setattr(diagnostics, "integration_report", lambda _: report_for("installed"))
    monkeypatch.setattr(
        diagnostics,
        "load_spec",
        lambda *_: (_ for _ in ()).throw(OSError("DLL load failed while importing numpy")),
    )

    result = diagnostics.diagnose_integration(spec)

    assert result["status"] == "native-library-error"
    assert result["root_cause"]["type"] == "OSError"


def test_diagnose_cli_runs_selected_import_and_emits_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result_code = main(["diagnose", "random", "--json"])

    result = json.loads(capsys.readouterr().out)
    assert result_code == 0
    assert result["schema"] == "anshpy.import-diagnosis/v1"
    assert result["status"] == "import-ok"
    assert result["alias"] == "random"


def test_diagnose_cli_unknown_name_does_not_attempt_an_import(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.cli.diagnose_integration",
        lambda _: pytest.fail("unknown names must not be imported"),
    )

    result_code = main(["diagnose", "not_a_registered_name", "--json"])

    result = json.loads(capsys.readouterr().out)
    assert result_code == 2
    assert result["ok"] is False
    assert result["suggestions"] == []
