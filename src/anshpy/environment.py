"""Public environment capture and comparison APIs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._environment import capture as _capture
from ._environment import compare as _compare
from ._environment import export as _export


def capture() -> dict[str, Any]:
    """Return a local snapshot of interpreter and integration metadata."""
    return _capture()


def export(path: str | Path) -> Path:
    """Write the current environment snapshot to a local JSON file."""
    return _export(path)


def compare(before_path: str | Path, after_path: str | Path) -> dict[str, Any]:
    """Compare two local snapshot files and return field-level differences."""
    return _compare(before_path, after_path)
