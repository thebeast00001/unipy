from __future__ import annotations

import json
from collections import deque
from dataclasses import asdict, replace
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

from anshpy import _loader, _probes, _stubs, catalog
from anshpy._registry import (
    _RESERVED_NAMES,
    DEPRECATED_ALIASES,
    INTEGRATIONS,
    DeprecatedAlias,
    RegistryValidationError,
    validate_deprecated_aliases,
    validate_registry,
)
from anshpy.cli import main


def test_snapshot_export_load_and_inspection_round_trip(tmp_path: Path) -> None:
    path = catalog.export_snapshot(tmp_path / "registry.json")

    entries = catalog.load_snapshot(path)
    report = catalog.inspect_snapshot(path)

    assert len(entries) == 177
    assert report["valid"] is True
    assert report["entries"] == 177
    assert report["standard_library"] == 112
    assert report["third_party"] == 65


def test_snapshot_rejects_boolean_schema_version(tmp_path: Path) -> None:
    payload = catalog.snapshot()
    payload["schema_version"] = True
    path = tmp_path / "boolean-version.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="snapshot"):
        catalog.load_snapshot(path)


def test_snapshot_rejects_duplicate_json_keys(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema_version": 1, "schema_version": 1}', encoding="utf-8")

    with pytest.raises(ValueError, match="duplicate JSON key"):
        catalog.load_snapshot(path)


def test_snapshot_reports_malformed_distribution_types_as_validation_errors(
    tmp_path: Path,
) -> None:
    payload = catalog.snapshot()
    entry = payload["entries"][0]
    assert isinstance(entry, dict)
    entry["distribution_name"] = 42
    path = tmp_path / "bad-distribution.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="invalid distribution name"):
        catalog.load_snapshot(path)


def test_snapshot_rejects_files_over_the_size_limit(tmp_path: Path) -> None:
    path = tmp_path / "large.json"
    path.write_bytes(b" " * (catalog._MAX_SNAPSHOT_BYTES + 1))

    with pytest.raises(ValueError, match="size limit"):
        catalog.load_snapshot(path)


def test_snapshot_deprecation_replacement_is_validated_against_its_own_registry(
    tmp_path: Path,
) -> None:
    spec = replace(INTEGRATIONS["random"], alias="replacement_random")
    deprecated = DeprecatedAlias(
        alias="old_random",
        replacement_alias="replacement_random",
        deprecated_in="1.1",
        removal_in="2.0",
        migration_note="Use replacement_random.",
    )
    payload = {
        "schema_version": catalog.SNAPSHOT_SCHEMA_VERSION,
        "registry_version": "1.1.0",
        "package_version": "1.1.0",
        "entries": [
            {
                **asdict(spec),
                "source_type": spec.source_type,
                "advisory_urls": dict(spec.advisory_urls),
            }
        ],
        "deprecated_aliases": [asdict(deprecated)],
    }
    path = tmp_path / "old-registry.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert catalog.load_snapshot(path) == (spec,)


def test_registry_rejects_identifiers_changed_by_unicode_normalization() -> None:
    malformed = replace(INTEGRATIONS["random"], alias="K")

    with pytest.raises(RegistryValidationError, match="invalid alias"):
        validate_registry((malformed,), reserved_names=_RESERVED_NAMES)


def test_deprecated_alias_validation_uses_explicit_registry_names() -> None:
    record = DeprecatedAlias(
        alias="old_random",
        replacement_alias="replacement_random",
        deprecated_in="1.1",
        removal_in=None,
        migration_note="Use replacement_random.",
    )

    validate_deprecated_aliases(
        (record,),
        current_aliases={"replacement_random"},
        categories={"stdlib"},
    )
    assert DEPRECATED_ALIASES == {}


def test_advisory_urls_are_static_metadata() -> None:
    assert dict(catalog.info("requests").advisory_urls) == {
        "pypi": "https://pypi.org/project/requests/",
        "osv": "https://osv.dev/list?q=requests",
    }
    assert dict(catalog.info("random").advisory_urls) == {}


def test_standard_library_passport_reports_its_data_boundaries() -> None:
    passport = catalog.passport("random")

    assert passport["schema"] == "anshpy.integration-passport/v1"
    assert passport["identity"] == {
        "alias": "random",
        "import_module": "random",
        "distribution": None,
        "extra": None,
        "category": "stdlib",
        "source_type": "standard-library",
    }
    assert passport["installation"]["status"] == "standard-library"
    assert passport["compatibility"]["status"] == "not-applicable"
    assert passport["compatibility"]["ci_observations_status"] == "not-published"
    assert passport["security"]["findings_status"] == "not-applicable"
    assert passport["provenance"]["status"] == "not-applicable"
    assert passport["wheel_availability"]["status"] == "not-applicable"
    assert passport["alternatives"]["status"] == "not-curated"


def test_third_party_passport_labels_live_data_as_unqueried() -> None:
    passport = catalog.passport("requests")

    assert passport["identity"]["distribution"] == "requests"
    assert passport["installation"]["status"] in {"installed", "not-installed"}
    assert passport["compatibility"]["ci_observations"] == []
    assert passport["security"]["findings_status"] == "not-queried"
    assert passport["provenance"]["status"] == "not-queried"
    assert passport["provenance"]["cryptographically_verified"] is False
    assert passport["wheel_availability"]["status"] == "not-queried"
    assert passport["wheel_availability"]["requires_online_lookup"] is True
    assert "tested-version-range" in passport["data_gaps"]


def test_passport_includes_available_local_distribution_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from importlib import metadata

    class FakeMetadata:
        values = {
            "Summary": ["HTTP client library"],
            "License-Expression": ["Apache-2.0"],
            "Requires-Python": [">=3.9"],
            "Project-URL": ["Source, https://example.test/source"],
        }

        def get_all(self, key: str) -> list[str] | None:
            return self.values.get(key)

    monkeypatch.setattr(
        metadata,
        "distribution",
        lambda name: SimpleNamespace(version="9.9.9", metadata=FakeMetadata()),
    )

    passport = catalog.passport("requests")

    assert passport["installation"]["status"] == "installed"
    assert passport["installation"]["installed_version"] == "9.9.9"
    assert passport["installation"]["metadata"] == {
        "summary": "HTTP client library",
        "license": "Apache-2.0",
        "requires_python": ">=3.9",
        "project_urls": ["Source, https://example.test/source"],
    }


def test_generated_stub_uses_private_typing_names_and_all_aliases() -> None:
    rendered = _stubs.render_init_stub()

    assert "from typing import Any as _Any" in rendered
    assert "from typing import Protocol as _Protocol" in rendered
    assert "class _AnshPyCategory_data(_Protocol):" in rendered
    assert "np: _Any" in rendered
    assert "if _TYPE_CHECKING:\n    import numpy as np  # type: ignore" in rendered
    assert "import random as random\n" in rendered
    assert "random: _Any" in rendered


def test_unsupported_probe_does_not_import_the_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        _probes,
        "import_module",
        lambda _: pytest.fail("unsupported probes must not import modules"),
    )

    report = _probes.probe(INTEGRATIONS["random"])

    assert report["status"] == "unsupported-backend"


def test_probe_distinguishes_missing_backend_from_internal_import_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing_torch(_: str) -> ModuleType:
        raise ModuleNotFoundError("No module named 'torch'", name="torch")

    monkeypatch.setattr(_probes, "import_module", missing_torch)
    missing = _probes.probe(INTEGRATIONS["torch"])
    assert missing["status"] == "backend-not-installed"
    assert "python -m pip install torch" in missing["install_hints"]

    def broken_torch(_: str) -> ModuleType:
        raise ModuleNotFoundError("No module named 'internal_torch_dep'", name="internal_torch_dep")

    monkeypatch.setattr(_probes, "import_module", broken_torch)
    broken = _probes.probe(INTEGRATIONS["torch"])
    assert broken["status"] == "probe-error"
    assert "install_hints" not in broken


def test_import_trace_uses_a_bounded_history(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_loader, "_import_events", deque(maxlen=3))

    for index in range(5):
        _loader._record_event("random", "random", 0, "loaded")

    events = _loader.get_import_trace()
    assert len(events) == 3
    assert _loader._MAX_IMPORT_EVENTS == 256


def test_unprintable_import_exception_does_not_replace_original_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class UnprintableError(RuntimeError):
        def __str__(self) -> str:
            raise RuntimeError("string conversion failed")

    failure = UnprintableError()
    monkeypatch.setattr(_loader, "_import_events", deque(maxlen=3))
    monkeypatch.setattr(_loader, "import_module", lambda _: (_ for _ in ()).throw(failure))

    with pytest.raises(UnprintableError) as captured:
        _loader.load_spec(INTEGRATIONS["random"], {})

    assert captured.value is failure
    assert _loader.get_import_trace()[-1].error_message == "<unprintable UnprintableError>"


def test_snapshot_cli_returns_json_for_file_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(
        ["snapshot", "inspect", str(tmp_path / "missing.json"), "--json"]
    )

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["valid"] is False
    assert report["error_type"] == "FileNotFoundError"


def test_cli_unknown_resolution_is_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["probe", "not_an_alias", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["ok"] is False
    assert report["query"] == "not_an_alias"
