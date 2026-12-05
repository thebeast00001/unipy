"""Generate static editor stubs from the canonical integration registry."""

from __future__ import annotations

from ._registry import CATEGORIES, DEPRECATED_ALIASES, INTEGRATIONS


def render_init_stub() -> str:
    """Render aliases that reuse upstream module types when their types are available."""
    lines = [
        '"""Generated AnshPy integration aliases. Do not edit by hand."""',
        "# ruff: noqa: F401, I001",
        "# mypy: disable-error-code=unused-ignore",
        "from typing import Any as _Any",
        "from typing import Protocol as _Protocol",
        "from typing import TYPE_CHECKING as _TYPE_CHECKING",
        "from typing import cast as _cast",
        "from . import capabilities as capabilities",
        "from . import catalog as catalog",
        "from . import ecosystem as ecosystem",
        "from . import environment as environment",
        "from . import lockfile as lockfile",
        "from . import migration as migration",
        "from . import performance as performance",
        "from . import policy as policy",
        "from . import plugins as plugins",
        "from . import security_audit as security_audit",
        "",
        "# Optional upstream packages contribute their own annotations when installed.",
        "# Missing or untyped extras remain importable to type checkers as Any.",
    ]
    for alias, spec in sorted(INTEGRATIONS.items()):
        if spec.distribution_name is None:
            lines.append(f"import {spec.module_name} as {alias}")
        else:
            lines.extend(
                [
                    "if _TYPE_CHECKING:",
                    f"    import {spec.module_name} as {alias}  # type: ignore",
                    "else:",
                    f"    {alias} = _cast(_Any, _Any)",
                ]
            )
    for alias, deprecated in sorted(DEPRECATED_ALIASES.items()):
        replacement = INTEGRATIONS[deprecated.replacement_alias]
        if replacement.distribution_name is None:
            lines.append(f"import {replacement.module_name} as {alias}")
        else:
            lines.extend(
                [
                    "if _TYPE_CHECKING:",
                    f"    import {replacement.module_name} as {alias}  # type: ignore",
                    "else:",
                    f"    {alias} = _cast(_Any, _Any)",
                ]
            )
    lines.append("")
    for category in sorted(CATEGORIES):
        class_name = f"_AnshPyCategory_{category}"
        lines.extend([f"class {class_name}(_Protocol):"])
        aliases = sorted(spec.alias for spec in INTEGRATIONS.values() if spec.category == category)
        for alias in aliases:
            lines.append(f"    {alias}: _Any")
        lines.append("")
        lines.append(f"{category}: {class_name}")
        lines.append("")
    lines.append("")
    return "\n".join(lines)
