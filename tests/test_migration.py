from __future__ import annotations

import json
from pathlib import Path

import pytest

from anshpy import migration
from anshpy._registry import DeprecatedAlias
from anshpy.cli import main


def test_migration_scan_detects_import_attribute_and_getattr_patterns(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    deprecated = DeprecatedAlias(
        alias="old_random",
        replacement_alias="random",
        deprecated_in="1.0",
        removal_in="2.0",
        migration_note="Use random instead.",
    )
    monkeypatch.setattr(migration, "DEPRECATED_ALIASES", {deprecated.alias: deprecated})
    source_root = tmp_path / "src"
    source_root.mkdir()
    (source_root / "app.py").write_text(
        "import anshpy as up\n"
        "first = up.old_random\n"
        "second = getattr(up, 'old_random')\n"
        "from anshpy import old_random as old\n",
        encoding="utf-8",
    )

    report = migration.scan([source_root])

    assert report["schema"] == "anshpy.migration-scan/v1"
    assert report["status"] == "complete"
    assert report["files_scanned"] == 1
    assert [item["pattern"] for item in report["findings"]] == [
        "attribute",
        "getattr",
        "from-import",
    ]
    assert all(item["replacement_alias"] == "random" for item in report["findings"])
    assert all(item["path"] == "app.py" for item in report["findings"])


def test_migration_scan_skips_venvs_and_reports_parse_errors(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    deprecated = DeprecatedAlias(
        alias="old_random",
        replacement_alias="random",
        deprecated_in="1.0",
        removal_in=None,
        migration_note="Use random instead.",
    )
    monkeypatch.setattr(migration, "DEPRECATED_ALIASES", {deprecated.alias: deprecated})
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "ignored.py").write_text("up.old_random\n", encoding="utf-8")
    (tmp_path / "broken.py").write_text("if True print('broken')\n", encoding="utf-8")

    report = migration.scan(tmp_path)

    assert report["status"] == "partial"
    assert report["files_scanned"] == 1
    assert report["summary"]["parse_errors"] == 1
    assert report["findings"] == []


def test_migration_list_cli_emits_versioned_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["migrate", "list", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.deprecations/v1"
    assert report["status"] == "no-deprecations-defined"
    assert report["deprecations"] == []
