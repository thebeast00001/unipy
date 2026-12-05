"""Discover and explicitly select installed providers by capability."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType, ModuleType
from typing import Any, cast

from ._registry import INTEGRATIONS, IntegrationSpec


@dataclass(frozen=True, slots=True)
class CapabilitySpec:
    """Describe a capability and its ordered provider aliases."""

    name: str
    description: str
    providers: tuple[str, ...]


class CapabilityUnavailableError(ImportError):
    """Raised when none of the registered providers for a capability is installed."""

    def __init__(self, capability: str, providers: tuple[IntegrationSpec, ...]) -> None:
        self.capability = capability
        self.providers = providers
        suggestions = "; ".join(
            f"{spec.alias}: python -m pip install {spec.distribution_name}"
            for spec in providers
            if spec.distribution_name is not None
        )
        super().__init__(
            f"No provider for AnshPy capability {capability!r} is installed. "
            f"Install one of: {suggestions}"
        )


_CAPABILITY_SPECS = (
    CapabilitySpec(
        "arrays",
        "Array and tensor packages; provider APIs and device behavior differ.",
        ("np", "torch", "jax", "cupy"),
    ),
    CapabilitySpec(
        "dataframes",
        "Tabular dataframe engines; APIs and execution models differ.",
        ("pd", "polars"),
    ),
    CapabilitySpec(
        "http_sync",
        "Synchronous HTTP clients.",
        ("requests", "httpx"),
    ),
    CapabilitySpec(
        "http_async",
        "Asynchronous HTTP clients.",
        ("httpx", "aiohttp"),
    ),
    CapabilitySpec(
        "image_processing",
        "Image loading, processing, and computer-vision packages.",
        ("PIL", "cv2", "skimage", "imageio"),
    ),
    CapabilitySpec(
        "machine_learning",
        "Machine-learning and tensor frameworks; APIs are not interchangeable.",
        ("torch", "tensorflow", "jax", "keras"),
    ),
)

CAPABILITIES = MappingProxyType({spec.name: spec for spec in _CAPABILITY_SPECS})


def _validate_capabilities() -> None:
    issues: list[str] = []
    if len(CAPABILITIES) != len(_CAPABILITY_SPECS):
        issues.append("duplicate capability name")
    for capability in _CAPABILITY_SPECS:
        if not capability.name.isidentifier():
            issues.append(f"invalid capability name {capability.name!r}")
        if len(capability.providers) != len(set(capability.providers)):
            issues.append(f"duplicate provider in capability {capability.name!r}")
        for alias in capability.providers:
            if alias not in INTEGRATIONS:
                issues.append(
                    f"capability {capability.name!r} references unknown alias {alias!r}"
                )
    if issues:
        raise ValueError("Invalid AnshPy capability registry: " + "; ".join(issues))


_validate_capabilities()


def names() -> tuple[str, ...]:
    """Return the stable list of registered capability names."""
    return tuple(CAPABILITIES)


def info(name: str) -> CapabilitySpec:
    """Return one capability definition or raise ``KeyError``."""
    try:
        return CAPABILITIES[name]
    except KeyError as error:
        available = ", ".join(CAPABILITIES)
        raise KeyError(f"Unknown AnshPy capability {name!r}. Available: {available}") from error


def _provider_status(spec: IntegrationSpec) -> dict[str, Any]:
    if spec.distribution_name is None:
        return {
            "alias": spec.alias,
            "import_module": spec.module_name,
            "distribution": None,
            "installed": True,
            "installed_version": None,
            "support_tier": spec.support_tier,
            "install_hints": [],
        }

    from importlib import metadata

    try:
        distribution = metadata.distribution(spec.distribution_name)
    except metadata.PackageNotFoundError:
        installed_version = None
    else:
        installed_version = distribution.version
    return {
        "alias": spec.alias,
        "import_module": spec.module_name,
        "distribution": spec.distribution_name,
        "installed": installed_version is not None,
        "installed_version": installed_version,
        "support_tier": spec.support_tier,
        "install_hints": [
            f"python -m pip install {spec.distribution_name}",
            f"uv add {spec.distribution_name}",
        ],
    }


def inspect(name: str) -> dict[str, Any]:
    """Report local installation state without importing providers or using network."""
    capability = info(name)
    return {
        "schema": "anshpy.capability/v1",
        "schema_version": 1,
        "name": capability.name,
        "description": capability.description,
        "providers": [_provider_status(INTEGRATIONS[alias]) for alias in capability.providers],
        "selection_imports_provider": False,
    }


def select(name: str, *, prefer: str | None = None) -> dict[str, Any]:
    """Choose an installed provider using registry order and an optional preference.

    ``prefer`` changes priority but does not require that provider to be installed.
    The selected alias is returned so callers can show the choice before importing it.
    """
    capability = info(name)
    if prefer is not None and prefer not in capability.providers:
        choices = ", ".join(capability.providers)
        raise ValueError(
            f"Provider {prefer!r} does not implement capability {name!r}. Choose from: {choices}"
        )

    provider_aliases = list(capability.providers)
    if prefer is not None:
        provider_aliases.remove(prefer)
        provider_aliases.insert(0, prefer)

    providers = [_provider_status(INTEGRATIONS[alias]) for alias in provider_aliases]
    selected = next((provider for provider in providers if provider["installed"]), None)
    if selected is None:
        raise CapabilityUnavailableError(
            name,
            tuple(INTEGRATIONS[alias] for alias in provider_aliases),
        )
    return {
        "schema": "anshpy.capability-selection/v1",
        "schema_version": 1,
        "capability": name,
        "selected_alias": selected["alias"],
        "provider": selected,
        "fallback_used": prefer is not None and selected["alias"] != prefer,
        "selection_imported_provider": False,
    }


def resolve(name: str, *, prefer: str | None = None) -> ModuleType:
    """Import and return the original module for an installed capability provider.

    This is an explicit import operation. It does not install packages or hide
    a provider's own import failures by trying another package.
    """
    selection = select(name, prefer=prefer)
    import anshpy

    return cast(ModuleType, getattr(anshpy, selection["selected_alias"]))


def names_for_alias(alias: str) -> tuple[str, ...]:
    """Return registered capabilities that include an integration alias."""
    return tuple(
        capability.name
        for capability in _CAPABILITY_SPECS
        if alias in capability.providers
    )


def alternatives_for_alias(alias: str) -> tuple[str, ...]:
    """Return providers that share at least one declared capability with an alias."""
    alternatives: set[str] = set()
    for capability in _CAPABILITY_SPECS:
        if alias in capability.providers:
            alternatives.update(capability.providers)
    alternatives.discard(alias)
    return tuple(sorted(alternatives))


def providers_for_alias(alias: str) -> tuple[str, ...]:
    """Return a stable ordered union of providers for all capabilities of an alias."""
    providers: list[str] = []
    for capability in _CAPABILITY_SPECS:
        if alias in capability.providers:
            providers.extend(capability.providers)
    return tuple(dict.fromkeys(providers))
