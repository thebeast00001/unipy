from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from anshpy import _conflicts
from anshpy._registry import IntegrationSpec
from anshpy.cli import main


def integration(
    *, alias: str = "fake", module_name: str = "fake_module", distribution: str | None = "fake-dist"
) -> IntegrationSpec:
    return IntegrationSpec(
        alias=alias,
        module_name=module_name,
        distribution_name=distribution,
        extra=None,
        category="testing",
        tags=("test",),
        support_tier="experimental",
        description="Test integration.",
        python_note="Test Python support.",
        platform_note="Test platform support.",
    )


def test_conflicts_finds_possible_standard_library_shadow_without_importing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "random.py").write_text(
        "raise RuntimeError('must not execute')\n", encoding="utf-8"
    )
    monkeypatch.setattr(
        _conflicts,
        "INTEGRATIONS",
        {"random": integration(alias="random", module_name="random", distribution=None)},
    )
    monkeypatch.setattr(_conflicts.sys, "path", [str(tmp_path)])
    monkeypatch.setattr(_conflicts.metadata, "packages_distributions", lambda: {})
    monkeypatch.setattr(_conflicts.metadata, "distributions", lambda: [])

    report = _conflicts.conflicts_report()

    assert any(
        finding["kind"] == "possible-stdlib-shadowing"
        and finding["module"] == "random"
        for finding in report["findings"]
    )


def test_conflicts_reports_unexpected_installed_import_owner(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    (tmp_path / "fake_module.py").write_text("value = 1\n", encoding="utf-8")
    monkeypatch.setattr(_conflicts, "INTEGRATIONS", {"fake": integration()})
    monkeypatch.setattr(_conflicts.sys, "path", [str(tmp_path)])
    monkeypatch.setattr(
        _conflicts.metadata,
        "packages_distributions",
        lambda: {"fake_module": ["other_dist"]},
    )
    monkeypatch.setattr(_conflicts.metadata, "distributions", lambda: [])

    report = _conflicts.conflicts_report()

    mismatch = next(
        finding
        for finding in report["findings"]
        if finding["kind"] == "import-owner-mismatch"
    )
    assert mismatch["expected_distributions"] == ["fake-dist"]
    assert mismatch["metadata_owners"] == ["other-dist"]
    assert mismatch["candidates"][0]["path"].endswith("fake_module.py")


def test_conflicts_groups_duplicate_distribution_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [
        SimpleNamespace(metadata={"Name": "some_pkg"}, version="1.0"),
        SimpleNamespace(metadata={"Name": "some-pkg"}, version="2.0"),
    ]
    monkeypatch.setattr(_conflicts, "INTEGRATIONS", {})
    monkeypatch.setattr(_conflicts.sys, "path", [])
    monkeypatch.setattr(_conflicts.metadata, "packages_distributions", lambda: {})
    monkeypatch.setattr(_conflicts.metadata, "distributions", lambda: records)

    report = _conflicts.conflicts_report()

    duplicate = next(
        finding
        for finding in report["findings"]
        if finding["kind"] == "duplicate-distribution-metadata"
    )
    assert duplicate["distribution"] == "some-pkg"
    assert duplicate["versions"] == ["1.0", "2.0"]
    assert duplicate["metadata_records"] == 2


def test_conflicts_command_emits_json_and_can_skip_package_manager(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.cli.conflicts_report",
        lambda: {
            "schema": "anshpy.conflicts/v1",
            "status": "complete",
            "read_only": True,
            "modules_checked": 0,
            "findings": [],
            "summary": {},
            "coverage": {},
        },
    )
    monkeypatch.setattr(
        "anshpy.cli._health_check",
        lambda _: pytest.fail("package manager should be opt-in"),
    )

    result = main(["conflicts", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.conflicts/v1"
    assert "dependency_health" not in report


def test_conflicts_command_runs_only_requested_read_only_dependency_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.cli.conflicts_report",
        lambda: {
            "schema": "anshpy.conflicts/v1",
            "status": "complete",
            "read_only": True,
            "modules_checked": 0,
            "findings": [],
            "summary": {},
            "coverage": {},
        },
    )
    monkeypatch.setattr(
        "anshpy.cli._health_check",
        lambda manager: {
            "manager": manager,
            "status": "failed",
            "stdout": "dependency conflict",
            "stderr": "",
        },
    )

    result = main(["conflicts", "--check-dependencies", "pip", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["dependency_health"]["manager"] == "pip"
