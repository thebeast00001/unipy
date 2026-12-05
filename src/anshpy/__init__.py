"""One lightweight namespace for selected Python integrations.

Integrations are imported only when their aliases are first accessed. The
resolved values are the original modules, not AnshPy wrappers.
"""

import warnings as _warnings
from importlib import import_module as _import_module
from typing import Any as _Any

from . import _loader as _loader
from . import capabilities as capabilities
from . import catalog as catalog
from . import ecosystem as ecosystem
from . import plugins as plugins
from ._registry import CATEGORIES as _CATEGORIES
from ._registry import DEPRECATED_ALIASES as _DEPRECATED_ALIASES
from ._registry import INTEGRATIONS as _INTEGRATIONS


class _CategoryNamespace:
    """Resolve aliases belonging to one catalog category."""

    __slots__ = ("_category",)

    def __init__(self, category: str) -> None:
        self._category = category

    def __getattr__(self, name: str) -> _Any:
        spec = _INTEGRATIONS.get(name)
        if spec is None or spec.category != self._category:
            raise AttributeError(f"category {self._category!r} has no integration {name!r}")
        return _loader.load_integration(name, globals())

    def __dir__(self) -> list[str]:
        return sorted(
            alias for alias, spec in _INTEGRATIONS.items() if spec.category == self._category
        )

    def __repr__(self) -> str:
        return f"<AnshPy category {self._category!r}>"


_CATEGORY_NAMESPACES: dict[str, _CategoryNamespace] = {}


def __getattr__(name: str) -> _Any:
    """Return a category view or lazily load a registered package alias."""
    if name in {
        "environment",
        "lockfile",
        "migration",
        "performance",
        "policy",
        "security_audit",
    }:
        return _import_module(f".{name}", __name__)
    if name in _CATEGORIES:
        namespace = _CATEGORY_NAMESPACES.get(name)
        if namespace is None:
            namespace = _CategoryNamespace(name)
            _CATEGORY_NAMESPACES[name] = namespace
        return namespace
    if name in _INTEGRATIONS:
        return _loader.load_integration(name, globals())
    deprecated = _DEPRECATED_ALIASES.get(name)
    if deprecated is not None:
        _warnings.warn(
            f"AnshPy alias {name!r} is deprecated; use "
            f"{deprecated.replacement_alias!r}. {deprecated.migration_note}",
            DeprecationWarning,
            stacklevel=2,
        )
        module = _loader.load_integration(deprecated.replacement_alias, globals())
        globals()[name] = module
        return module
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """List public integration aliases and categories without importing them."""
    return sorted(
        set(globals()).union(
            _INTEGRATIONS,
            _CATEGORIES,
            _DEPRECATED_ALIASES,
            {
                "environment",
                "lockfile",
                "migration",
                "performance",
                "policy",
                "security_audit",
            },
        )
    )
