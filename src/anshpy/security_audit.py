"""Explicit installed-package security reporting APIs."""

from __future__ import annotations

from typing import Any

from ._remote import installed_security_report


def audit_installed(*, max_packages: int = 2_000) -> dict[str, Any]:
    """Query OSV for the installed PyPI distributions in the current environment."""
    return installed_security_report(max_packages=max_packages)
