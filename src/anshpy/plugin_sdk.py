"""Types and validation helpers for AnshPy plugin authors."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Protocol

from ._registry import (
    _RESERVED_NAMES,
    INTEGRATIONS,
    IntegrationSpec,
    RegistryValidationError,
    validate_registry,
)


class IntegrationProvider(Protocol):
    """Callable entry-point contract for an AnshPy integration plugin."""

    def __call__(self) -> Iterable[IntegrationSpec]: ...


def validate_integrations(*specs: IntegrationSpec) -> tuple[IntegrationSpec, ...]:
    """Validate records against core aliases, categories, and reserved names."""
    validate_registry(
        (*INTEGRATIONS.values(), *specs),
        reserved_names=_RESERVED_NAMES
        | {
            "plugins",
            "plugin_sdk",
            "get",
            "list_plugins",
            "validate_plugins",
            "ENTRY_POINT_GROUP",
        },
    )
    return tuple(specs)


__all__ = [
    "IntegrationProvider",
    "IntegrationSpec",
    "RegistryValidationError",
    "validate_integrations",
]
