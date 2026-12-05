"""Load the checked-in matrix used by compatibility CI and its validator."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_MATRIX_PATH = Path(__file__).resolve().parents[1] / ".github" / "compatibility-matrix.json"
_LEGACY_VERSIONED_SCHEMA = "anshpy.compatibility-matrix/v2"
_VERSIONED_SCHEMA = "anshpy.compatibility-matrix/v3"
_VERSION_TRACKS = ("minimum", "sample", "latest")
_VERSION_PATTERN = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,3}\Z")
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
        "version_tracks",
    }:
        raise ValueError("Compatibility matrix has an unexpected field set")
    matrix_schema = data["schema"]
    if not isinstance(matrix_schema, str) or matrix_schema not in {
        _LEGACY_VERSIONED_SCHEMA,
        _VERSIONED_SCHEMA,
    }:
        raise ValueError("Unsupported compatibility matrix schema")
    sampled = matrix_schema == _VERSIONED_SCHEMA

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
            or record.keys()
            != (
                {"alias", "distribution", "minimum_version", "sample_version"}
                if sampled
                else {"alias", "distribution", "minimum_version"}
            )
        ):
            raise ValueError(f"Compatibility matrix has invalid integration entry {extra!r}")
        alias = record["alias"]
        distribution = record["distribution"]
        minimum_version = record["minimum_version"]
        sample_version = record.get("sample_version")
        if (
            not isinstance(alias, str)
            or re.fullmatch(r"[A-Za-z0-9_.-]+", alias) is None
            or not isinstance(distribution, str)
            or re.fullmatch(r"[A-Za-z0-9_.-]+", distribution) is None
            or not isinstance(minimum_version, str)
            or _VERSION_PATTERN.fullmatch(minimum_version) is None
            or (
                sampled
                and (
                    not isinstance(sample_version, str)
                    or _VERSION_PATTERN.fullmatch(sample_version) is None
                    or not version_at_least(sample_version, minimum_version)
                    or version_at_least(minimum_version, sample_version)
                )
            )
            or alias in seen_aliases
            or distribution.casefold() in seen_distributions
        ):
            raise ValueError(f"Compatibility matrix has invalid or duplicate integration {extra!r}")
        seen_aliases.add(alias)
        seen_distributions.add(distribution.casefold())
        validated_extras[extra] = {
            "alias": alias,
            "distribution": distribution,
            "minimum_version": minimum_version,
            **({"sample_version": sample_version} if sampled else {}),
        }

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
    python_versions = validate_dimension("python_versions", r"[0-9]+\.[0-9]+")
    version_tracks = validate_dimension("version_tracks", r"[a-z]+")
    expected_tracks = _VERSION_TRACKS if sampled else ("minimum", "latest")
    if tuple(version_tracks) != expected_tracks:
        raise ValueError(
            "Compatibility matrix version_tracks do not match the selected schema"
        )
    if len(validated_extras) * len(platforms) * len(python_versions) * len(version_tracks) > 1_000:
        raise ValueError("Compatibility matrix exceeds 1,000 expected cells")
    return {
        "schema": matrix_schema,
        "extras": validated_extras,
        "platforms": platforms,
        "python_versions": python_versions,
        "version_tracks": version_tracks,
    }


def github_matrix(matrix: dict[str, Any], *, profile: str = "boundary") -> dict[str, Any]:
    """Return the GitHub Actions strategy for the boundary or pull-request lane."""
    if profile not in {"boundary", "pull-request"}:
        raise ValueError("profile must be 'boundary' or 'pull-request'")
    python_versions = list(matrix["python_versions"])
    version_tracks = list(matrix["version_tracks"])
    if profile == "pull-request":
        # Exercise both supported Python endpoints, all OSes, and each latest
        # compatible package release. Do not publish this partial lane as evidence.
        python_versions = list(dict.fromkeys((python_versions[0], python_versions[-1])))
        version_tracks = ["latest"]
    return {
        "extra": list(matrix["extras"]),
        "os": list(matrix["platforms"]),
        "python-version": python_versions,
        "version-track": version_tracks,
        "include": [
            {
                "extra": extra,
                "version-track": track,
                "target-version": (
                    integration["minimum_version"]
                    if track == "minimum"
                    else integration["sample_version"]
                    if track == "sample"
                    else ""
                ),
            }
            for extra, integration in matrix["extras"].items()
            for track in version_tracks
        ],
    }


def expected_cells(matrix: dict[str, Any]) -> list[dict[str, Any]]:
    """Expand configured dimensions into deterministic observation identities."""
    matrix_schema = matrix.get("schema")
    if not isinstance(matrix_schema, str) or matrix_schema not in {
        "anshpy.compatibility-matrix/v1",
        _LEGACY_VERSIONED_SCHEMA,
        _VERSIONED_SCHEMA,
    }:
        raise ValueError("Unsupported compatibility matrix schema")
    versioned = matrix_schema in {_LEGACY_VERSIONED_SCHEMA, _VERSIONED_SCHEMA}
    tracks = matrix["version_tracks"] if versioned else [None]
    cells: list[dict[str, Any]] = []
    for extra, record in matrix["extras"].items():
        for platform in matrix["platforms"]:
            for python_version in matrix["python_versions"]:
                for track in tracks:
                    cell: dict[str, Any] = {
                        "extra": extra,
                        "alias": record["alias"],
                        "distribution": record["distribution"],
                        "platform": platform,
                        "python_version": python_version,
                    }
                    if versioned:
                        cell["version_track"] = track
                        cell["requested_version"] = (
                            record["minimum_version"]
                            if track == "minimum"
                            else record["sample_version"]
                            if track == "sample"
                            else None
                        )
                    cells.append(cell)
    return sorted(
        cells,
        key=lambda cell: (
            cell["alias"],
            cell["platform"],
            cell["python_version"],
            cell.get("version_track", ""),
        ),
    )


def version_at_least(version: object, minimum: str) -> bool:
    """Compare the bounded numeric release versions accepted by this matrix."""
    if not isinstance(version, str) or _VERSION_PATTERN.fullmatch(version) is None:
        return False
    installed_parts = [int(part) for part in version.split(".")]
    minimum_parts = [int(part) for part in minimum.split(".")]
    width = max(len(installed_parts), len(minimum_parts))
    installed_parts.extend([0] * (width - len(installed_parts)))
    minimum_parts.extend([0] * (width - len(minimum_parts)))
    return installed_parts >= minimum_parts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Expand AnshPy's compatibility CI matrix.")
    parser.add_argument(
        "--profile", choices=("boundary", "pull-request"), default="boundary"
    )
    args = parser.parse_args(argv)
    try:
        matrix = load_matrix()
        result = github_matrix(matrix, profile=args.profile)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
