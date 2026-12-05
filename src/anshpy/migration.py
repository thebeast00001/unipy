"""Offline deprecation inventory and static migration guidance."""

from __future__ import annotations

import ast
import os
import tokenize
from collections.abc import Iterable
from itertools import islice
from pathlib import Path
from typing import Any

from ._registry import DEPRECATED_ALIASES, DeprecatedAlias

_SKIP_DIRS = frozenset(
    {".git", ".venv", "venv", "env", "build", "dist", "__pycache__", "node_modules"}
)
_SOURCE_SUFFIXES = frozenset({".py", ".pyi", ".pyw"})
_MAX_FILES = 10_000
_MAX_FILE_BYTES = 1_000_000
_MAX_TOTAL_BYTES = 50_000_000
_MAX_FINDINGS = 5_000


def _deprecated_records() -> list[dict[str, str | None]]:
    return [
        {
            "alias": record.alias,
            "replacement_alias": record.replacement_alias,
            "deprecated_in": record.deprecated_in,
            "removal_in": record.removal_in,
            "migration_note": record.migration_note,
        }
        for record in sorted(DEPRECATED_ALIASES.values(), key=lambda item: item.alias)
    ]


def list_deprecations() -> dict[str, Any]:
    """Return migration guidance bundled with the current registry."""
    records = _deprecated_records()
    return {
        "schema": "anshpy.deprecations/v1",
        "status": "no-deprecations-defined" if not records else "complete",
        "deprecations": records,
        "count": len(records),
        "policy": (
            "Deprecated aliases remain available for at least two minor releases and through "
            "the next major release when a removal target is set."
        ),
    }


class _UsageVisitor(ast.NodeVisitor):
    def __init__(self, deprecated: dict[str, DeprecatedAlias]) -> None:
        self.deprecated = deprecated
        self.anshpy_names = {"anshpy"}
        self.findings: list[dict[str, Any]] = []

    def _add(self, alias: str, node: ast.AST, pattern: str) -> None:
        record = self.deprecated.get(alias)
        if record is None:
            return
        self.findings.append(
            {
                "alias": alias,
                "replacement_alias": record.replacement_alias,
                "deprecated_in": record.deprecated_in,
                "removal_in": record.removal_in,
                "migration_note": record.migration_note,
                "line": getattr(node, "lineno", 1),
                "column": getattr(node, "col_offset", 0) + 1,
                "pattern": pattern,
            }
        )

    def visit_Import(self, node: ast.Import) -> None:
        for item in node.names:
            if item.name == "anshpy":
                self.anshpy_names.add(item.asname or "anshpy")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "anshpy":
            for item in node.names:
                self._add(item.name, node, "from-import")
                if item.name == "anshpy":
                    self.anshpy_names.add(item.asname or item.name)
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.value, ast.Name) and node.value.id in self.anshpy_names:
            self._add(node.attr, node, "attribute")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if (
            isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id in self.anshpy_names
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            self._add(node.args[1].value, node, "getattr")
        self.generic_visit(node)


def _source_files(root: Path) -> tuple[list[tuple[Path, Path]], int]:
    files: list[tuple[Path, Path]] = []
    errors = 0
    try:
        if root.is_symlink():
            return files, 1
        if root.is_file():
            if root.suffix.casefold() in _SOURCE_SUFFIXES:
                files.append((root, root.parent))
            return files, errors
        if not root.is_dir():
            return files, 1
    except OSError:
        return files, 1

    def on_error(_: OSError) -> None:
        nonlocal errors
        errors += 1

    for current, directories, names in os.walk(
        root, topdown=True, onerror=on_error, followlinks=False
    ):
        directories[:] = [
            name
            for name in directories
            if name not in _SKIP_DIRS and not (Path(current) / name).is_symlink()
        ]
        for name in names:
            candidate = Path(current) / name
            if candidate.suffix.casefold() not in _SOURCE_SUFFIXES or candidate.is_symlink():
                continue
            files.append((candidate, root))
            if len(files) >= _MAX_FILES:
                return files, errors + 1
    return files, errors


def scan(paths: Iterable[str | Path] = (".",)) -> dict[str, Any]:
    """Find direct uses of deprecated AnshPy aliases without executing source.

    The scanner parses bounded Python source files and recognizes direct
    ``from anshpy import alias``, module attributes, and ``getattr`` patterns.
    It is a static aid, so dynamically assembled names and shadowed local names
    can require manual review.
    """
    if isinstance(paths, (str, Path)):
        roots: tuple[Path, ...] = (Path(paths),)
    else:
        root_items = tuple(islice(iter(paths), 101))
        if len(root_items) > 100:
            raise ValueError("at most 100 source paths may be scanned at once")
        roots = tuple(Path(path) for path in root_items)
    if not roots:
        raise ValueError("at least one source path is required")
    deprecated = dict(DEPRECATED_ALIASES)
    if not deprecated:
        return {
            "schema": "anshpy.migration-scan/v1",
            "status": "no-deprecations-defined",
            "files_scanned": 0,
            "findings": [],
            "deprecations": [],
            "summary": {"parse_errors": 0, "file_errors": 0, "files_omitted": 0},
        }

    files: list[tuple[Path, Path]] = []
    file_errors = 0
    seen: set[str] = set()
    for root in roots:
        found, errors = _source_files(root)
        file_errors += errors
        for file_path, display_root in found:
            key = os.path.normcase(os.path.abspath(file_path))
            if key not in seen:
                seen.add(key)
                files.append((file_path, display_root))
            if len(files) >= _MAX_FILES:
                break
        if len(files) >= _MAX_FILES:
            break

    findings: list[dict[str, Any]] = []
    parse_errors = 0
    omitted_files = 0
    bytes_read = 0
    for file_path, display_root in files:
        if len(findings) >= _MAX_FINDINGS:
            omitted_files += 1
            continue
        try:
            size = file_path.stat().st_size
            if size > _MAX_FILE_BYTES or bytes_read + size > _MAX_TOTAL_BYTES:
                omitted_files += 1
                continue
            with tokenize.open(file_path) as source_file:
                source = source_file.read()
            bytes_read += size
            tree = ast.parse(source, filename=file_path.name)
        except (OSError, UnicodeError, SyntaxError, RecursionError, ValueError, LookupError):
            parse_errors += 1
            continue
        visitor = _UsageVisitor(deprecated)
        visitor.visit(tree)
        try:
            display_path = file_path.relative_to(display_root).as_posix()
        except ValueError:
            display_path = file_path.name
        for finding in visitor.findings:
            findings.append({"path": display_path, **finding})
            if len(findings) >= _MAX_FINDINGS:
                break

    findings.sort(
        key=lambda item: (
            item["path"].casefold(),
            item["line"],
            item["column"],
            item["alias"],
        )
    )
    return {
        "schema": "anshpy.migration-scan/v1",
        "status": "partial" if parse_errors or file_errors or omitted_files else "complete",
        "files_scanned": len(files) - omitted_files,
        "findings": findings,
        "deprecations": _deprecated_records(),
        "summary": {
            "findings": len(findings),
            "parse_errors": parse_errors,
            "file_errors": file_errors,
            "files_omitted": omitted_files,
            "bytes_scanned": bytes_read,
        },
        "note": (
            "Static scanning does not execute source. It recognizes direct imports, attributes, "
            "and getattr calls; dynamic names and shadowed local names may need review."
        ),
    }


__all__ = ["list_deprecations", "scan"]
