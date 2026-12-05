from __future__ import annotations

import json
from importlib import metadata
from types import ModuleType, SimpleNamespace

import pytest

import anshpy
from anshpy import capabilities, catalog
from anshpy._registry import INTEGRATIONS


def test_capability_registry_uses_known_aliases() -> None:
    assert capabilities.names() == (
        "arrays",
        "dataframes",
        "http_sync",
        "http_async",
        "image_processing",
        "machine_learning",
    )
    assert all(
        alias in INTEGRATIONS
        for capability in capabilities.CAPABILITIES.values()
        for alias in capability.providers
    )


def test_inspect_reports_installed_versions_without_importing_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    distribution_calls: list[str] = []

    def distribution(name: str) -> SimpleNamespace:
        distribution_calls.append(name)
        if name != "numpy":
            raise metadata.PackageNotFoundError(name)
        return SimpleNamespace(version="2.0.0")

    monkeypatch.setattr(metadata, "distribution", distribution)
    report = capabilities.inspect("arrays")

    assert report["selection_imports_provider"] is False
    assert distribution_calls == ["numpy", "torch", "jax", "cupy-cuda12x"]
    assert report["providers"][0]["installed"] is True
    assert report["providers"][0]["installed_version"] == "2.0.0"
    assert all(provider["installed"] is False for provider in report["providers"][1:])


def test_selection_prefers_requested_installed_provider_and_reports_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        capabilities,
        "_provider_status",
        lambda spec: {
            "alias": spec.alias,
            "installed": spec.alias == "pd",
            "installed_version": "3.0" if spec.alias == "pd" else None,
        },
    )

    selection = capabilities.select("dataframes", prefer="polars")

    assert selection["selected_alias"] == "pd"
    assert selection["fallback_used"] is True
    assert selection["selection_imported_provider"] is False


def test_selection_rejects_a_provider_outside_the_capability() -> None:
    with pytest.raises(ValueError, match="does not implement capability"):
        capabilities.select("dataframes", prefer="requests")


def test_missing_capability_lists_install_hints(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        capabilities,
        "_provider_status",
        lambda spec: {"alias": spec.alias, "installed": False},
    )

    with pytest.raises(capabilities.CapabilityUnavailableError, match="python -m pip install"):
        capabilities.select("arrays")


def test_resolve_returns_the_original_module_object(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_module = ModuleType("fake_dataframe_provider")
    monkeypatch.setattr(
        capabilities,
        "select",
        lambda *_args, **_kwargs: {"selected_alias": "pd"},
    )
    monkeypatch.setitem(anshpy.__dict__, "pd", fake_module)

    assert capabilities.resolve("dataframes") is fake_module


def test_passport_lists_shared_capabilities_and_alternatives() -> None:
    passport = catalog.passport("requests")

    assert passport["catalog"]["capabilities"] == ["http_sync"]
    assert passport["alternatives"] == {
        "status": "curated",
        "basis": "shared-capability",
        "aliases": ["httpx"],
    }


def test_capability_inspection_cli_emits_json(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from anshpy.cli import main

    result = main(["capabilities", "list", "--json"])
    report = json.loads(capsys.readouterr().out)

    assert result == 0
    assert report["schema"] == "anshpy.capabilities/v1"
    assert "arrays" in {item["name"] for item in report["capabilities"]}


def test_capability_resolve_cli_reports_selected_module(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from anshpy.cli import main

    fake_module = ModuleType("numpy")
    monkeypatch.setattr(
        capabilities,
        "_provider_status",
        lambda spec: {
            "alias": spec.alias,
            "installed": spec.alias == "np",
            "installed_version": "2.0.0" if spec.alias == "np" else None,
        },
    )
    monkeypatch.setitem(anshpy.__dict__, "np", fake_module)

    result = main(["capabilities", "resolve", "arrays", "--prefer", "np", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["selected_alias"] == "np"
    assert report["module_name"] == "numpy"
    assert report["module_loaded"] is True


def test_capability_resolve_cli_returns_json_when_no_provider_is_installed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from anshpy.cli import main

    monkeypatch.setattr(
        capabilities,
        "_provider_status",
        lambda spec: {"alias": spec.alias, "installed": False},
    )

    result = main(["capabilities", "resolve", "arrays", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["ok"] is False
    assert report["error_type"] == "CapabilityUnavailableError"
    assert "python -m pip install" in report["error"]
