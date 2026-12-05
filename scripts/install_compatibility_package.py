"""Install one configured compatibility endpoint without invoking a shell."""

from __future__ import annotations

import os
import subprocess
import sys

from .compatibility_matrix import load_matrix


def main() -> int:
    """Install one exact configured sample or pip's latest compatible release."""
    try:
        matrix = load_matrix()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    extra = os.environ.get("MATRIX_EXTRA", "").strip()
    integration = matrix["extras"].get(extra)
    if integration is None:
        print("MATRIX_EXTRA does not name a configured integration.", file=sys.stderr)
        return 2

    track = os.environ.get("MATRIX_VERSION_TRACK", "").strip()
    if track not in matrix["version_tracks"]:
        print("MATRIX_VERSION_TRACK must be minimum, sample, or latest.", file=sys.stderr)
        return 2

    minimum_version = integration["minimum_version"]
    configured_target = (
        minimum_version
        if track == "minimum"
        else integration["sample_version"]
        if track == "sample"
        else ""
    )
    requested_target = os.environ.get("MATRIX_TARGET_VERSION", "")
    if requested_target != configured_target:
        print("MATRIX_TARGET_VERSION does not match the configured version track.", file=sys.stderr)
        return 2

    requirement = integration["distribution"]
    requirement += (
        f"=={minimum_version}"
        if track == "minimum"
        else f"=={integration['sample_version']}"
        if track == "sample"
        else f">={integration.get('sample_version', minimum_version)}"
    )
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        requirement,
    ]
    try:
        completed = subprocess.run(command, check=False, timeout=600)
    except subprocess.TimeoutExpired:
        print("pip installation timed out after 10 minutes.", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"Could not start pip: {error}", file=sys.stderr)
        return 2
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
