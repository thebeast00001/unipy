"""Errors raised by AnshPy's optional integration layer."""

from ._registry import IntegrationSpec


class MissingIntegrationError(ImportError):
    """Raised when a requested, registered integration is not installed."""

    def __init__(self, spec: IntegrationSpec) -> None:
        self.alias = spec.alias
        self.module_name = spec.module_name
        self.distribution_name = spec.distribution_name
        self.extra = spec.extra

        if spec.distribution_name is None:
            message = (
                f"Python's standard-library module {spec.module_name!r} could not be imported. "
                "Check this Python installation."
            )
        else:
            message = (
                f"The {spec.distribution_name!r} package is required for AnshPy's "
                f"{spec.alias!r} integration, but it is not installed in this environment.\n"
                "Install it with one of these commands:\n"
                f"  python -m pip install {spec.distribution_name}\n"
                f"  uv add {spec.distribution_name}"
            )
        super().__init__(message)


def annotate_broken_integration(error: Exception, spec: IntegrationSpec) -> None:
    """Add AnshPy context while preserving the upstream exception and traceback."""
    note = (
        f"AnshPy found distribution {spec.distribution_name!r}, but importing "
        f"module {spec.module_name!r} for alias {spec.alias!r} failed. "
        "This points to an incomplete, broken, or incompatible upstream installation."
    )
    if isinstance(error, ModuleNotFoundError) and error.name:
        note += (
            f" The import reports missing module {error.name!r}; module names do not "
            "always match installable distribution names."
        )
    note += " Inspect this original error and the upstream package's installation guidance."
    error.add_note(note)
