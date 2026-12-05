"""Offline search and graph views over the curated AnshPy integration catalog."""

from __future__ import annotations

import re
from typing import Any, Literal

from ._registry import DEPRECATED_ALIASES, INTEGRATIONS, IntegrationSpec
from .capabilities import CAPABILITIES

NodeKind = Literal[
    "integration", "module", "distribution", "category", "capability", "deprecated-alias"
]
_NODE_KINDS = frozenset(
    {"integration", "module", "distribution", "category", "capability", "deprecated-alias"}
)


def _distribution_id(name: str) -> str:
    normalized = re.sub(r"[-_.]+", "-", name).casefold()
    return f"distribution:{normalized}"


def graph() -> dict[str, Any]:
    """Return a deterministic graph of catalog relationships without imports."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: set[tuple[str, str, str, str | None]] = set()

    def add_node(identifier: str, kind: NodeKind, **attributes: Any) -> None:
        nodes.setdefault(
            f"{kind}:{identifier}",
            {"id": f"{kind}:{identifier}", "kind": kind, **attributes},
        )

    for alias, spec in sorted(INTEGRATIONS.items()):
        integration_id = f"integration:{alias}"
        add_node(
            alias,
            "integration",
            alias=alias,
            import_module=spec.module_name,
            distribution=spec.distribution_name,
            category=spec.category,
            description=spec.description,
            support_tier=spec.support_tier,
            source_type=spec.source_type,
            tags=list(spec.tags),
        )
        module_id = f"module:{spec.module_name}"
        add_node(spec.module_name, "module", name=spec.module_name)
        edges.add((integration_id, module_id, "imports-as", None))
        category_id = f"category:{spec.category}"
        add_node(spec.category, "category", name=spec.category)
        edges.add((integration_id, category_id, "belongs-to", None))
        if spec.distribution_name is not None:
            distribution_id = _distribution_id(spec.distribution_name)
            add_node(
                distribution_id.removeprefix("distribution:"),
                "distribution",
                name=spec.distribution_name,
                normalized_name=distribution_id.removeprefix("distribution:"),
            )
            edges.add((integration_id, distribution_id, "installed-from", None))

    for capability_name, capability in sorted(CAPABILITIES.items()):
        capability_id = f"capability:{capability_name}"
        add_node(
            capability_name,
            "capability",
            name=capability_name,
            description=capability.description,
        )
        for alias in capability.providers:
            integration_id = f"integration:{alias}"
            edges.add((integration_id, capability_id, "provides", None))
        for left_index, left_alias in enumerate(capability.providers):
            for right_alias in capability.providers[left_index + 1 :]:
                left_id, right_id = sorted(
                    (f"integration:{left_alias}", f"integration:{right_alias}")
                )
                edges.add((left_id, right_id, "alternative-to", capability_name))

    for deprecated in DEPRECATED_ALIASES.values():
        source_id = f"deprecated-alias:{deprecated.alias}"
        target_id = f"integration:{deprecated.replacement_alias}"
        add_node(
            deprecated.alias,
            "deprecated-alias",
            alias=deprecated.alias,
            deprecated=True,
            replacement_alias=deprecated.replacement_alias,
            migration_note=deprecated.migration_note,
        )
        edges.add((source_id, target_id, "replaced-by", None))

    sorted_nodes = sorted(nodes.values(), key=lambda node: (node["kind"], node["id"]))
    sorted_edges = [
        {"source": source, "target": target, "relationship": relationship, **(
            {"capability": capability} if capability is not None else {}
        )}
        for source, target, relationship, capability in sorted(edges)
    ]
    return {
        "schema": "anshpy.ecosystem-graph/v1",
        "status": "complete",
        "source": "bundled AnshPy registry and capability definitions",
        "online_lookup": False,
        "nodes": sorted_nodes,
        "edges": sorted_edges,
    }


def search(
    query: str = "",
    *,
    kind: NodeKind | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Search aliases and graph nodes using names, descriptions, or tags."""
    if not isinstance(query, str) or len(query) > 200 or not query.isprintable():
        raise ValueError("query must be a printable string of at most 200 characters")
    if kind is not None and kind not in _NODE_KINDS:
        raise ValueError(f"kind must be one of: {', '.join(sorted(_NODE_KINDS))}")
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("limit must be an integer from 1 to 500")
    normalized_query = query.casefold().strip()
    graph_data = graph()
    matches: list[tuple[int, dict[str, Any]]] = []
    for node in graph_data["nodes"]:
        if kind is not None and node["kind"] != kind:
            continue
        primary_names = tuple(
            value
            for value in (
                node.get("alias"),
                node.get("name"),
                node.get("import_module"),
                node.get("distribution"),
                node.get("normalized_name"),
            )
            if isinstance(value, str)
        )
        haystack = " ".join(
            value
            for value in (
                node.get("id", ""),
                node.get("name", ""),
                node.get("alias", ""),
                node.get("import_module", ""),
                node.get("distribution", ""),
                node.get("category", ""),
                node.get("description", ""),
                " ".join(node.get("tags", [])),
                node.get("normalized_name", ""),
            )
            if isinstance(value, str)
        ).casefold()
        if normalized_query in haystack:
            exact_match = any(
                name.casefold() == normalized_query for name in primary_names
            )
            prefix_match = any(
                name.casefold().startswith(normalized_query) for name in primary_names
            )
            score = 0 if exact_match else 1 if prefix_match else 2
            matches.append((score, node))
    matches.sort(key=lambda item: (item[0], item[1]["kind"], item[1]["id"]))
    total = len(matches)
    return {
        "schema": "anshpy.ecosystem-search/v1",
        "query": query,
        "kind": kind,
        "results": [node for _, node in matches[:limit]],
        "total_matches": total,
        "omitted_matches": max(0, total - limit),
        "online_lookup": False,
    }


def aliases_for_module(module_name: str) -> tuple[IntegrationSpec, ...]:
    """Return catalog records that expose one import module."""
    return tuple(
        spec for spec in INTEGRATIONS.values() if spec.module_name == module_name
    )


__all__ = ["NodeKind", "aliases_for_module", "graph", "search"]
