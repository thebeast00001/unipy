"""Offline smoke checks for the integration versions used by compatibility CI."""

from __future__ import annotations

import importlib

import pytest

import anshpy
from anshpy._registry import INTEGRATIONS
from support_contract import SUPPORTED_THIRD_PARTY_ALIASES


@pytest.mark.parametrize("alias", SUPPORTED_THIRD_PARTY_ALIASES)
def test_supported_integration_import_and_basic_operation(alias: str) -> None:
    spec = INTEGRATIONS[alias]
    upstream = pytest.importorskip(spec.module_name)

    assert getattr(anshpy, alias) is upstream

    if alias == "np":
        assert upstream.asarray([2, 3]).sum() == 5
    elif alias == "pd":
        frame = upstream.DataFrame({"value": [7]})
        assert frame.loc[0, "value"] == 7
    elif alias == "requests":
        assert upstream.Request("GET", "https://example.invalid").prepare().method == "GET"
    elif alias == "httpx":
        assert upstream.Request("GET", "https://example.invalid").method == "GET"
    elif alias == "rich":
        text = importlib.import_module("rich.text")
        assert text.Text("AnshPy").plain == "AnshPy"
    elif alias == "click":
        testing = importlib.import_module("click.testing")

        @upstream.command()
        @upstream.option("--name", default="world")
        def greet(name: str) -> None:
            upstream.echo(f"hello {name}")

        result = testing.CliRunner().invoke(greet, ["--name", "Ansh"])
        assert result.exit_code == 0
        assert result.output == "hello Ansh\n"
    else:
        pytest.fail(f"No integration smoke operation is defined for supported alias {alias!r}")
