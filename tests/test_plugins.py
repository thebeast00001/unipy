from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from time import sleep
from types import ModuleType
from typing import Any

import pytest

from anshpy import plugins
from anshpy._registry import IntegrationSpec, RegistryValidationError


@dataclass
class FakeDistribution:
    metadata: dict[str, str]
    version: str = "1.0"


class FakeEntryPoint:
    name = "metrics"
    value = "sample_plugin:provide"

    def __init__(self, provider: Any) -> None:
        self.dist = FakeDistribution({"Name": "sample-plugin"})
        self.provider = provider
        self.load_count = 0

    def load(self) -> Any:
        self.load_count += 1
        return self.provider


def plugin_spec(alias: str = "sample_metric") -> IntegrationSpec:
    return IntegrationSpec(
        alias=alias,
        module_name="math",
        distribution_name=None,
        extra=None,
        category="plugin_metrics",
        tags=("metrics",),
        support_tier="experimental",
        description="Sample plugin metric module.",
        python_note="Requires Python 3.11 or newer.",
        platform_note="Available on supported Python platforms.",
    )


def write_config(path: Path, allowed: list[str]) -> None:
    values = ", ".join(f'"{item}"' for item in allowed)
    path.write_text(
        f"[tool.anshpy.plugins]\nallow = [{values}]\n",
        encoding="utf-8",
    )


def install_fake_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
    provider: Any,
) -> FakeEntryPoint:
    point = FakeEntryPoint(provider)
    monkeypatch.setattr(
        plugins,
        "_entry_points",
        lambda: {"sample-plugin:metrics": point},
    )
    return point


def test_plugin_listing_does_not_load_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(monkeypatch, lambda: pytest.fail("provider must stay lazy"))
    config = tmp_path / "pyproject.toml"
    write_config(config, [])

    result = plugins.list_plugins(config)

    assert result[0]["id"] == "sample-plugin:metrics"
    assert result[0]["allowlisted"] is False
    assert point.load_count == 0


def test_plugin_audit_reports_trust_and_verification_without_loading(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(
        monkeypatch, lambda: pytest.fail("provider must stay lazy")
    )
    point.dist.metadata.update(
        {"License-Expression": "MIT", "Requires-Python": ">=3.11"}
    )
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    report = plugins.audit_plugins(config)

    assert report["schema"] == "anshpy.plugins/v1"
    assert report["status"] == "complete"
    assert report["provider_code_loaded"] is False
    assert report["plugins"] == [
        {
            "id": "sample-plugin:metrics",
            "name": "metrics",
            "target": "sample_plugin:provide",
            "distribution": "sample-plugin",
            "version": "1.0",
            "license": "MIT",
            "requires_python": ">=3.11",
            "trust_status": "allowlisted",
            "conformance_status": "not-checked",
            "provenance_status": "not-verified",
            "provider_code_loaded": False,
            "provider_code_may_have_run": False,
        }
    ]
    assert "does not establish" in report["trust_note"]
    assert point.load_count == 0


def test_plugin_audit_reports_missing_allowlisted_entrypoint(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(plugins, "_entry_points", lambda: {})
    config = tmp_path / "pyproject.toml"
    write_config(config, ["gone-plugin:provider"])

    report = plugins.audit_plugins(config)

    assert report["status"] == "complete"
    assert report["missing_allowlisted"] == ["gone-plugin:provider"]
    assert report["provider_code_loaded"] is False


def test_conformance_report_loads_only_allowlisted_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(monkeypatch, lambda: (plugin_spec(),))
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    report = plugins.conformance_report(config)

    assert report["status"] == "passed"
    assert report["validated_aliases"] == ["sample_metric"]
    assert report["provider_code_loaded"] is True
    assert report["provider_code_may_have_run"] is True
    assert report["plugins"][0]["conformance_status"] == "passed"
    assert report["plugins"][0]["provenance_status"] == "not-verified"
    assert point.load_count == 1


def test_conformance_report_marks_provider_failure_without_leaking_exception_text(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(
        monkeypatch,
        lambda: (_ for _ in ()).throw(RuntimeError("private provider detail"))
    )
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    report = plugins.conformance_report(config)

    assert report["status"] == "failed"
    assert report["error_type"] == "RuntimeError"
    assert "private provider detail" not in str(report)
    assert report["plugins"][0]["conformance_status"] == "failed-or-indeterminate"
    assert report["provider_code_loaded"] is None
    assert report["provider_code_may_have_run"] is True
    assert point.load_count == 1


def test_allowlisted_provider_is_loaded_once_and_module_is_cached(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider_calls = 0

    def provider() -> tuple[IntegrationSpec, ...]:
        nonlocal provider_calls
        provider_calls += 1
        return (plugin_spec(),)

    point = install_fake_entrypoint(monkeypatch, provider)
    imported = ModuleType("math")
    import_calls: list[str] = []

    def import_module(name: str) -> ModuleType:
        import_calls.append(name)
        return imported

    monkeypatch.setattr(plugins._loader, "import_module", import_module)
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    assert plugins.get("sample_metric", config_path=config) is imported
    assert plugins.get("sample_metric", config_path=config) is imported
    assert provider_calls == 1
    assert point.load_count == 1
    assert import_calls == ["math"]


def test_plugin_alias_collision_with_core_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(monkeypatch, lambda: (plugin_spec("np"),))
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    with pytest.raises(RegistryValidationError, match="alias 'np'"):
        plugins.validate_plugins(config)
    assert point.load_count == 1


def test_plugin_alias_cannot_shadow_capability_api(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    install_fake_entrypoint(monkeypatch, lambda: (plugin_spec("capabilities"),))
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    with pytest.raises(RegistryValidationError, match="reserved AnshPy attribute"):
        plugins.validate_plugins(config)


def test_updated_allowlist_uses_a_new_plugin_cache_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(monkeypatch, lambda: (plugin_spec(),))
    config = tmp_path / "pyproject.toml"
    write_config(config, [])
    assert plugins.validate_plugins(config) == ()
    assert point.load_count == 0

    write_config(config, ["sample-plugin:metrics"])
    assert plugins.validate_plugins(config) == (plugin_spec(),)
    assert point.load_count == 1


def test_missing_explicit_plugin_config_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="does not exist"):
        plugins.list_plugins(tmp_path / "missing.toml")


def test_malformed_allowlist_is_rejected(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_text(
        '[tool.anshpy.plugins]\nallow = ["missing-separator"]\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="distribution:entrypoint"):
        plugins.list_plugins(config)


def test_plugin_configuration_size_is_bounded(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    config.write_bytes(b" " * (plugins._MAX_PLUGIN_CONFIG_BYTES + 1))

    with pytest.raises(ValueError, match="size limit"):
        plugins.list_plugins(config)


def test_recursive_plugin_provider_fails_instead_of_reentering(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])
    point = FakeEntryPoint(lambda: plugins.validate_plugins(config))
    monkeypatch.setattr(plugins, "_entry_points", lambda: {"sample-plugin:metrics": point})

    with pytest.raises(RuntimeError, match="recursively requested"):
        plugins.validate_plugins(config)


def test_parallel_plugin_validation_runs_provider_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    provider_calls = 0

    def provider() -> tuple[IntegrationSpec, ...]:
        nonlocal provider_calls
        provider_calls += 1
        sleep(0.01)
        return (plugin_spec(),)

    install_fake_entrypoint(monkeypatch, provider)
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = tuple(executor.map(lambda _: plugins.validate_plugins(config), range(16)))

    assert all(result == (plugin_spec(),) for result in results)
    assert provider_calls == 1


def test_plugin_provider_output_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    point = install_fake_entrypoint(
        monkeypatch,
        lambda: (plugin_spec(f"sample_metric_{index}") for index in range(513)),
    )
    config = tmp_path / "pyproject.toml"
    write_config(config, ["sample-plugin:metrics"])

    with pytest.raises(ValueError, match="exceed the limit"):
        plugins.validate_plugins(config)
    assert point.load_count == 1


def test_plugin_configuration_cache_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    install_fake_entrypoint(monkeypatch, lambda: ())
    config_count = plugins._MAX_CACHED_PLUGIN_CONFIGS + 1
    config_paths = [tmp_path / f"config-{index}.toml" for index in range(config_count)]

    for config in config_paths:
        write_config(config, [])
        assert plugins.validate_plugins(config) == ()

    assert len(plugins._SPEC_CACHE) <= plugins._MAX_CACHED_PLUGIN_CONFIGS
    assert all(key[0] != config_paths[0].resolve() for key in plugins._SPEC_CACHE)
