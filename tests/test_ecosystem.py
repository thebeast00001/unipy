from __future__ import annotations

import json

import pytest

from anshpy import ecosystem
from anshpy.cli import main


def test_ecosystem_graph_is_offline_deterministic_and_has_valid_edges() -> None:
    first = ecosystem.graph()
    second = ecosystem.graph()
    node_ids = {node["id"] for node in first["nodes"]}

    assert first == second
    assert first["schema"] == "anshpy.ecosystem-graph/v1"
    assert first["online_lookup"] is False
    assert len([node for node in first["nodes"] if node["kind"] == "integration"]) == 106
    assert all(edge["source"] in node_ids and edge["target"] in node_ids for edge in first["edges"])
    assert any(
        edge["relationship"] == "alternative-to" and edge["capability"] == "arrays"
        for edge in first["edges"]
    )


def test_ecosystem_search_matches_names_and_caps_results() -> None:
    report = ecosystem.search("array", kind="capability", limit=1)

    assert report["schema"] == "anshpy.ecosystem-search/v1"
    assert report["total_matches"] >= 1
    assert len(report["results"]) == 1
    assert report["omitted_matches"] == report["total_matches"] - 1


@pytest.mark.parametrize(
    ("query", "kwargs"),
    [
        ("x" * 201, {}),
        ("\x1b", {}),
        ("x", {"kind": "unknown"}),
        ("x", {"limit": True}),
        ("x", {"limit": 501}),
    ],
)
def test_ecosystem_search_rejects_invalid_bounds_or_filters(
    query: str,
    kwargs: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        ecosystem.search(query, **kwargs)  # type: ignore[arg-type]


def test_ecosystem_cli_search_emits_versioned_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["ecosystem", "search", "numpy", "--kind", "integration", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.ecosystem-search/v1"
    assert report["results"][0]["alias"] == "np"
