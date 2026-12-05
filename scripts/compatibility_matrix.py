"""Load the checked-in matrix used by compatibility CI and its validator."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_MATRIX_PATH = Path(__file__).resolve().parents[1] / ".github" / "compatibility-matrix.json"
_SCHEMA = "anshpy.compatibility-matrix/v1"
_MAX_BYTES = 100_000


def _object_without_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate compatibility matrix key {key!r}")
        result[key] = value
    return result


def load_matrix(path: Path = DEFAULT_MATRIX_PATH) -> dict[str, Any]:
    """Read and validate matrix dimensions without relying on optional packages."""
    try:
        with path.open("rb") as source:
            raw = source.read(_MAX_BYTES + 1)
    except OSError as error:
        raise ValueError(f"Could not read compatibility matrix {path}: {error}") from error
    if len(raw) > _MAX_BYTES:
        raise ValueError("Compatibility matrix exceeds its size limit")
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object_without_duplicate_keys)
    except (RecursionError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as error:
        raise ValueError(f"Invalid compatibility matrix: {error}") from error
    if not isinstance(data, dict) or data.keys() != {
        "schema",
        "extras",
        "platforms",
        "python_versions",
    }:
        raise ValueError("Compatibility matrix has an unexpected field set")
    if data["schema"] != _SCHEMA:
        raise ValueError("Unsupported compatibility matrix schema")

    extras = data["extras"]
    if not isinstance(extras, dict) or not extras or len(extras) > 100:
        raise ValueError("Compatibility matrix extras must be a non-empty object")
    validated_extras: dict[str, dict[str, str]] = {}
    seen_aliases: set[str] = set()
    seen_distributions: set[str] = set()
    for extra, record in extras.items():
        if (
            not isinstance(extra, str)
            or re.fullmatch(r"[A-Za-z0-9_.-]+", extra) is None
            or not isinstance(record, dict)
            or record.keys() != {"alias", "distribution"}
        ):
            raise ValueError(f"Compatibility matrix has invalid integration entry {extra!r}")
        alias = record["alias"]
        distribution = record["distribution"]
        if (
            not isinstance(alias, str)
            or re.fullmatch(r"[A-Za-z0-9_.-]+", alias) is None
            or not isinstance(distribution, str)
            or re.fullmatch(r"[A-Za-z0-9_.-]+", distribution) is None
            or alias in seen_aliases
            or distribution.casefold() in seen_distributions
        ):
            raise ValueError(f"Compatibility matrix has invalid or duplicate integration {extra!r}")
        seen_aliases.add(alias)
        seen_distributions.add(distribution.casefold())
        validated_extras[extra] = {"alias": alias, "distribution": distribution}

    def validate_dimension(name: str, pattern: str) -> list[str]:
        values = data[name]
        if (
            not isinstance(values, list)
            or not values
            or len(values) > 100
            or any(
                not isinstance(value, str) or re.fullmatch(pattern, value) is None
                for value in values
            )
            or len(set(values)) != len(values)
        ):
            raise ValueError(f"Compatibility matrix has invalid {name}")
        return values

    platforms = validate_dimension("platforms", r"[A-Za-z0-9_.-]+")
    python_versions = validate_dimension("python_versions", r"\d+\.\d+")
    if len(validated_extras) * len(platforms) * len(python_versions) > 1_000:
        raise ValueError("Compatibility matrix exceeds 1,000 expected cells")
    return {
        "schema": _SCHEMA,
        "extras": validated_extras,
        "platforms": platforms,
        "python_versions": python_versions,
    }


def github_matrix(matrix: dict[str, Any]) -> dict[str, list[str]]:
    """Return the GitHub Actions strategy object for the configured matrix."""
    return {
        "extra": list(matrix["extras"]),
        "os": list(matrix["platforms"]),
        "python-version": list(matrix["python_versions"]),
    }


def expected_cells(matrix: dict[str, Any]) -> list[dict[str, str]]:
    """Expand configured dimensions into deterministic observation identities."""
    cells = [
        {
            "extra": extra,
            "alias": record["alias"],
            "distribution": record["distribution"],
            "platform": platform,
            "python_version": python_version,
        }
        for extra, record in matrix["extras"].items()
        for platform in matrix["platforms"]
        for python_version in matrix["python_versions"]
    ]
    return sorted(cells, key=lambda cell: (cell["alias"], cell["platform"], cell["python_version"]))


def main() -> int:
    try:
        matrix = load_matrix()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    print(json.dumps(github_matrix(matrix), separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
