import pytest

from anshpy._registry import INTEGRATIONS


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
