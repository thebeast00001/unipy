"""Write one integration CI result as a compact JSON artifact."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path

from .compatibility_matrix import load_matrix, version_at_least


def main() -> int:
    extra = os.environ.get("MATRIX_EXTRA", "")
    try:
        matrix = load_matrix()
    except ValueError as error:
        raise SystemExit(str(error)) from error
    integration = matrix["extras"].get(extra)
    if integration is None:
        raise SystemExit(
            "MATRIX_EXTRA must name a configured AnshPy integration extra "
            f"({', '.join(sorted(matrix['extras']))})."
        )
    requested_python = os.environ.get("MATRIX_PYTHON", "").strip()
    if requested_python not in matrix["python_versions"]:
        raise SystemExit("MATRIX_PYTHON must name a configured Python version.")
    python_version = ".".join(str(part) for part in sys.version_info[:2])
    if python_version != requested_python:
        raise SystemExit(
            "Compatibility evidence runtime mismatch: requested Python "
            f"{requested_python}, running Python {python_version}."
        )

    platform_name = os.environ.get("MATRIX_OS", "").strip()
    if platform_name not in matrix["platforms"]:
        raise SystemExit("MATRIX_OS must name a configured compatibility platform.")

    version_track = os.environ.get("MATRIX_VERSION_TRACK", "").strip()
    if version_track not in matrix["version_tracks"]:
        raise SystemExit("MATRIX_VERSION_TRACK must name a configured version track.")
    requested_version = (
        integration["minimum_version"]
        if version_track == "minimum"
        else integration["sample_version"]
        if version_track == "sample"
        else None
    )
    expected_target = requested_version or ""
    if os.environ.get("MATRIX_TARGET_VERSION", "") != expected_target:
        raise SystemExit("MATRIX_TARGET_VERSION does not match the configured version track.")

    alias = integration["alias"]
    distribution = integration["distribution"]
    try:
        version: str | None = metadata.version(distribution)
    except metadata.PackageNotFoundError:
        version = None
    status = os.environ.get("CI_STATUS", "unknown").strip().casefold()
    if status not in {"success", "failure", "cancelled"}:
        status = "unknown"
    if status == "success" and (
        version is None
        or (version_track in {"minimum", "sample"} and version != requested_version)
        or (
            version_track == "latest"
            and not version_at_least(
                version, integration.get("sample_version", integration["minimum_version"])
            )
        )
    ):
        status = "failure"
    record = {
        "schema_version": 2,
        "alias": alias,
        "distribution": distribution,
        "installed_version": version,
        "python_version": python_version,
        "platform": platform_name,
        "version_track": version_track,
        "requested_version": requested_version,
        "outcome": status,
        "observed_at": datetime.now(UTC).isoformat(),
        "source_revision": os.environ.get("GITHUB_SHA") or None,
        "workflow_run": (
            f"{os.environ['GITHUB_RUN_ID']}/{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}"
            if os.environ.get("GITHUB_RUN_ID")
            else None
        ),
    }
    directory = Path("compatibility-results")
    directory.mkdir(parents=True, exist_ok=True)
    safe_alias = re.sub(r"[^A-Za-z0-9_.-]+", "-", alias)
    safe_os = re.sub(r"[^A-Za-z0-9_.-]+", "-", platform_name)
    safe_python = re.sub(r"[^A-Za-z0-9_.-]+", "-", python_version)
    target = directory / (
        f"result-{safe_alias}-{safe_os}-py{safe_python}-{version_track}.json"
    )
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=directory,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as stream:
            temporary_path = Path(stream.name)
            stream.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
        os.replace(temporary_path, target)
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
