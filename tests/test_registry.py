import pytest
from scripts.compatibility_matrix import load_matrix

from anshpy._registry import INTEGRATIONS
from support_contract import (
    SUPPORTED_DISTRIBUTIONS,
    SUPPORTED_MODULE_PATHS,
    SUPPORTED_THIRD_PARTY_ALIASES,
)


def test_registry_contains_the_mvp_integrations() -> None:
    assert {"np", "pd", "requests", "httpx", "rich", "click", "random"} <= set(
        INTEGRATIONS
    )
    assert all(
        INTEGRATIONS[alias].support_tier == "supported"
        for alias in ("np", "pd", "requests", "httpx", "rich", "click")
    )
    assert INTEGRATIONS["np"].module_name == "numpy"
    assert INTEGRATIONS["pd"].distribution_name == "pandas"
    assert INTEGRATIONS["requests"].extra == "requests"
    assert INTEGRATIONS["random"].module_name == "random"
    assert INTEGRATIONS["random"].distribution_name is None
    assert INTEGRATIONS["random"].extra is None
    assert INTEGRATIONS["jax"].module_name == "jax"
    assert INTEGRATIONS["cupy"].distribution_name == "cupy-cuda12x"


def test_registry_is_read_only() -> None:
    with pytest.raises(TypeError):
        INTEGRATIONS["new"] = INTEGRATIONS["np"]  # type: ignore[index]


def test_support_tiers_and_compatibility_matrix_enforce_promotion_contract() -> None:
    supported = {
        alias
        for alias, spec in INTEGRATIONS.items()
        if spec.support_tier == "supported" and spec.distribution_name is not None
    }
    core = [spec for spec in INTEGRATIONS.values() if spec.support_tier == "core"]
    matrix = load_matrix()
    matrix_aliases = {entry["alias"] for entry in matrix["extras"].values()}

    assert supported == set(SUPPORTED_THIRD_PARTY_ALIASES)
    assert set(SUPPORTED_MODULE_PATHS) == supported
    assert set(SUPPORTED_DISTRIBUTIONS) == supported
    assert matrix_aliases == supported
    assert all(spec.distribution_name is None and spec.extra is None for spec in core)

    for extra, entry in matrix["extras"].items():
        spec = INTEGRATIONS[entry["alias"]]
        assert spec.support_tier == "supported"
        assert spec.extra == extra
        assert spec.module_name == SUPPORTED_MODULE_PATHS[spec.alias]
        assert spec.distribution_name == SUPPORTED_DISTRIBUTIONS[spec.alias]
        assert spec.distribution_name == entry["distribution"]
