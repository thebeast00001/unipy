import importlib
import os
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from time import sleep
from types import ModuleType

import pytest

import anshpy
from anshpy import _loader
from anshpy._errors import MissingIntegrationError
from anshpy._registry import INTEGRATIONS
from support_contract import SUPPORTED_THIRD_PARTY_ALIASES

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_importing_core_does_not_import_optional_packages() -> None:
    script = """
import sys

before = set(sys.modules)
import anshpy

roots = {"numpy", "pandas", "requests", "httpx", "rich", "click", "random"}
assert not any(name.partition(".")[0] in roots for name in set(sys.modules) - before)
assert all(alias in dir(anshpy) for alias in ("np", "pd", "requests", "httpx", "rich", "click"))
assert "random" in dir(anshpy)
assert not any(name.partition(".")[0] in roots for name in set(sys.modules) - before)
"""
    environment = os.environ.copy()
    source_path = str(PROJECT_ROOT / "src")
    old_pythonpath = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = (
        source_path if not old_pythonpath else source_path + os.pathsep + old_pythonpath
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_access_imports_and_caches_only_the_selected_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_numpy = ModuleType("numpy")
    loaded: list[str] = []

    def fake_import(module_name: str) -> ModuleType:
        loaded.append(module_name)
        return fake_numpy

    monkeypatch.setattr(_loader, "import_module", fake_import)

    assert loaded == []
    assert anshpy.np is fake_numpy
    assert anshpy.np is fake_numpy
    assert loaded == ["numpy"]


def test_from_import_resolves_the_real_module(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_numpy = ModuleType("numpy")
    monkeypatch.setattr(_loader, "import_module", lambda _: fake_numpy)
    namespace: dict[str, object] = {}

    exec("from anshpy import np", namespace)

    assert namespace["np"] is fake_numpy


def test_random_resolves_to_the_standard_library_module() -> None:
    assert anshpy.random is random
    assert anshpy.random.randint(1, 1) == 1


def test_unknown_attributes_raise_attribute_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        _loader,
        "import_module",
        lambda _: pytest.fail("unknown aliases must not trigger an import"),
    )

    with pytest.raises(AttributeError, match="not_an_integration"):
        anshpy.not_an_integration


@pytest.mark.parametrize("alias", SUPPORTED_THIRD_PARTY_ALIASES)
def test_missing_integration_has_install_guidance_for_every_supported_alias(
    alias: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    spec = INTEGRATIONS[alias]
    cached = anshpy.__dict__.pop(alias, None)

    def missing_module(module_name: str) -> ModuleType:
        raise ModuleNotFoundError(f"No module named {module_name!r}", name=module_name)

    monkeypatch.setattr(_loader, "import_module", missing_module)

    try:
        with pytest.raises(MissingIntegrationError) as captured:
            getattr(anshpy, alias)
    finally:
        if cached is not None:
            anshpy.__dict__[alias] = cached

    error = captured.value
    assert error.alias == alias
    assert error.module_name == spec.module_name
    assert error.distribution_name == spec.distribution_name
    assert error.extra == spec.extra
    assert f"python -m pip install {spec.distribution_name}" in str(error)
    assert f"uv add {spec.distribution_name}" in str(error)
    assert isinstance(error.__cause__, ModuleNotFoundError)


def test_transitive_import_errors_are_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    failure = ModuleNotFoundError("missing an internal dependency", name="numpy._core")

    def broken_integration(_: str) -> ModuleType:
        raise failure

    monkeypatch.setattr(_loader, "import_module", broken_integration)

    with pytest.raises(ModuleNotFoundError) as captured:
        anshpy.np

    assert captured.value is failure


def test_missing_standard_library_module_error_is_preserved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    failure = ModuleNotFoundError("missing standard library module", name="random")

    def missing_stdlib(_: str) -> ModuleType:
        raise failure

    monkeypatch.setattr(_loader, "import_module", missing_stdlib)

    with pytest.raises(ModuleNotFoundError) as captured:
        anshpy.random

    assert captured.value is failure


def test_simultaneous_first_access_is_serialized(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_numpy = ModuleType("numpy")
    calls: list[str] = []
    calls_lock = Lock()

    def slow_import(module_name: str) -> ModuleType:
        with calls_lock:
            calls.append(module_name)
        sleep(0.02)
        return fake_numpy

    monkeypatch.setattr(_loader, "import_module", slow_import)

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(lambda _: anshpy.np, range(16)))

    assert all(module is fake_numpy for module in results)
    assert calls == ["numpy"]


@pytest.mark.parametrize("alias", INTEGRATIONS)
def test_installed_integration_returns_original_module(alias: str) -> None:
    spec = INTEGRATIONS[alias]
    upstream_module = (
        importlib.import_module(spec.module_name)
        if spec.distribution_name is None
        else pytest.importorskip(spec.module_name)
    )

    assert getattr(anshpy, alias) is upstream_module
