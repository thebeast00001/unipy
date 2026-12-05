"""Read-only environment and integration diagnostics for the AnshPy CLI."""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
from importlib import metadata
from importlib.metadata import PackageNotFoundError
from typing import Any

from ._compatibility import observations_for
from ._errors import MissingIntegrationError
from ._loader import load_spec
from ._registry import INTEGRATIONS, IntegrationSpec


def _canonical_name(value: str) -> str:
    """Normalize distribution-like names using PyPI's separator rules."""
    return re.sub(r"[-_.]+", "-", value).casefold()


def _output_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace").strip()
    return value.strip()


def find_name_matches(name: str) -> tuple[IntegrationSpec, ...]:
    """Resolve an alias, import path, or distribution name to catalog records."""
    exact_alias = INTEGRATIONS.get(name)
    if exact_alias is not None:
        return (exact_alias,)

    if not name:
        return ()
    canonical = _canonical_name(name)
    matches = tuple(
        spec
        for spec in INTEGRATIONS.values()
        if canonical
        in {
            _canonical_name(spec.module_name),
            _canonical_name(spec.module_name.split(".")[0]),
            _canonical_name(spec.distribution_name or ""),
            _canonical_name(spec.alias),
        }
    )
    return matches


def _installed_version(spec: IntegrationSpec) -> tuple[str | None, str]:
    if spec.distribution_name is None:
        return None, "standard-library"
    try:
        return metadata.version(spec.distribution_name), "installed"
    except PackageNotFoundError:
        return None, "not-installed"


def integration_report(spec: IntegrationSpec) -> dict[str, Any]:
    """Create a JSON-serializable, import-free report for one integration."""
    installed_version, installation_status = _installed_version(spec)
    compatibility = (
        observations_for(spec.alias)
        if spec.distribution_name is not None
        else {"status": "not-applicable", "observations": []}
    )
    range_coverage = compatibility.get("version_range_coverage")
    endpoint_range_verified = (
        isinstance(range_coverage, dict) and range_coverage.get("complete") is True
    )
    endpoint_range_reported = (
        isinstance(range_coverage, dict)
        and type(range_coverage.get("expected_ranges")) is int
        and range_coverage["expected_ranges"] > 0
    )
    sampled_evidence = (
        isinstance(range_coverage, dict)
        and range_coverage.get("semantics") == "minimum-sample-latest-tested"
    )
    if spec.distribution_name is None:
        version_status = "not-applicable"
    elif installed_version is None:
        version_status = "not-installed"
    elif endpoint_range_verified:
        version_status = "sampled-range-tested" if sampled_evidence else "endpoint-range-tested"
    elif endpoint_range_reported:
        version_status = (
            "sampled-range-incomplete" if sampled_evidence else "endpoint-range-incomplete"
        )
    elif spec.tested_version_range is None:
        version_status = "no-tested-range-recorded"
    elif spec.tested_version_range.startswith("==") and not any(
        marker in spec.tested_version_range for marker in (",", "*")
    ):
        tested_version = spec.tested_version_range[2:].strip()
        version_status = (
            "within-tested-range" if installed_version == tested_version else "outside-tested-range"
        )
    else:
        version_status = "range-comparison-unavailable"

    import_root = spec.module_name.split(".")[0]
    mismatch = spec.distribution_name is not None and _canonical_name(
        import_root
    ) != _canonical_name(spec.distribution_name)
    install_hints = []
    if spec.distribution_name is not None:
        install_hints = [
            f"python -m pip install {spec.distribution_name}",
            f"uv add {spec.distribution_name}",
        ]

    return {
        "alias": spec.alias,
        "import_module": spec.module_name,
        "distribution": spec.distribution_name,
        "source_type": spec.source_type,
        "extra": spec.extra,
        "category": spec.category,
        "tags": spec.tags,
        "support_tier": spec.support_tier,
        "description": spec.description,
        "installation_status": installation_status,
        "installed_version": installed_version,
        "tested_version_range": spec.tested_version_range,
        "tested_version_status": version_status,
        "ci_observations_status": compatibility.get("status", "unknown"),
        "ci_observations": compatibility.get("observations", []),
        "ci_observations_coverage": compatibility.get("coverage"),
        "ci_version_ranges": compatibility.get("version_ranges", []),
        "ci_version_range_coverage": range_coverage,
        "import_name_differs_from_distribution": mismatch,
        "python_note": spec.python_note,
        "platform_note": spec.platform_note,
        "install_hints": install_hints,
        "advisory_links": dict(spec.advisory_urls),
    }


def _exception_chain(error: Exception) -> list[dict[str, Any]]:
    chain: list[dict[str, Any]] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and len(chain) < 8 and id(current) not in seen:
        seen.add(id(current))
        item: dict[str, Any] = {
            "type": type(current).__name__,
            "message": _exception_text(current),
        }
        if isinstance(current, ModuleNotFoundError):
            item["missing_module"] = current.name
        notes = getattr(current, "__notes__", ())
        if isinstance(notes, (tuple, list)) and notes:
            item["notes"] = [str(note)[:2_000] for note in notes[:8]]
        chain.append(item)
        current = current.__cause__ or (
            None if current.__suppress_context__ else current.__context__
        )
    return chain


def _exception_text(error: BaseException) -> str:
    try:
        return str(error)[:2_000]
    except Exception:
        return f"<unprintable {type(error).__name__}>"


def _repair_plan(
    spec: IntegrationSpec,
    status: str,
) -> dict[str, Any]:
    distribution = spec.distribution_name
    actions: list[dict[str, Any]] = []
    if status == "missing-package" and distribution is not None:
        actions.append(
            {
                "action": "Install the missing integration after checking the target environment.",
                "commands": [
                    ["python", "-m", "pip", "install", distribution],
                    ["uv", "add", distribution],
                ],
                "commands_are_alternatives": True,
                "requires_user_review": True,
            }
        )
    elif status == "integration-module-missing" and distribution is not None:
        actions.extend(
            (
                {
                    "action": (
                        "Confirm the distribution and import path in this environment; "
                        "installed metadata exists but the expected module could not be imported."
                    ),
                    "commands": [["python", "-m", "pip", "show", distribution]],
                    "requires_user_review": True,
                },
                {
                    "action": (
                        "If the mapping is correct, review the package version and reinstall "
                        "from the project's chosen package manager."
                    ),
                    "commands": [
                        ["python", "-m", "pip", "install", "--force-reinstall", distribution],
                        ["uv", "sync"],
                    ],
                    "commands_are_alternatives": True,
                    "requires_user_review": True,
                    "note": (
                        "The pip command may select a different package version; pin the "
                        "reviewed version when that matters. uv sync requires a project lock."
                    ),
                },
            )
        )
    elif status == "missing-dependency" and distribution is not None:
        actions.extend(
            (
                {
                    "action": (
                        "Check declared dependency consistency and inspect the integration's "
                        "installed metadata before choosing a repair."
                    ),
                    "commands": [
                        ["python", "-m", "pip", "check"],
                        ["python", "-m", "pip", "show", distribution],
                    ],
                    "requires_user_review": True,
                },
                {
                    "action": (
                        "Find which distribution provides the missing module before installing "
                        "it; AnshPy will not guess a distribution name."
                    ),
                    "commands": [],
                    "requires_user_review": True,
                },
            )
        )
    elif status in {"native-library-error", "import-error", "runtime-error"}:
        commands = [["python", "-m", "pip", "check"]]
        if distribution is not None:
            commands.append(["python", "-m", "pip", "show", distribution])
        actions.append(
            {
                "action": (
                    "Review the root exception, Python/platform compatibility, and upstream "
                    "installation notes before changing the environment."
                ),
                "commands": commands,
                "requires_user_review": True,
            }
        )

    return {
        "status": "no-action-needed" if not actions else "review-required",
        "executed": False,
        "actions": actions,
        "note": "AnshPy only reports candidate steps; it never runs repair commands.",
    }


def diagnose_integration(spec: IntegrationSpec) -> dict[str, Any]:
    """Import one selected integration and report its root exception and repair options.

    The selected package's normal import code runs in this process. AnshPy does not
    install packages, execute repair commands, or contact a package index.
    """
    report = integration_report(spec)
    try:
        load_spec(spec, {})
    except Exception as error:
        chain = _exception_chain(error)
        root = chain[-1] if chain else {"type": type(error).__name__, "message": str(error)}
        installation_status = report["installation_status"]
        if isinstance(error, MissingIntegrationError):
            status = (
                "integration-module-missing"
                if installation_status == "installed"
                else "missing-package"
            )
        elif root.get("type") == "ModuleNotFoundError":
            status = "missing-dependency"
        elif root.get("type") in {"ImportError", "OSError"} or isinstance(error, OSError):
            message = str(root.get("message", "")).casefold()
            native_markers = (
                "dll load failed",
                "cannot open shared object file",
                "image not found",
                "dynamic library",
                "specified module could not be found",
            )
            status = (
                "native-library-error"
                if root.get("type") == "OSError" or isinstance(error, OSError) or any(
                    marker in message for marker in native_markers
                )
                else "import-error"
            )
        else:
            status = "runtime-error"
        return {
            "schema": "anshpy.import-diagnosis/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "import_module": spec.module_name,
            "distribution": spec.distribution_name,
            "installed_version": report["installed_version"],
            "status": status,
            "import_succeeded": False,
            "import_attempted": True,
            "package_initialization_may_have_run": True,
            "error_chain": chain,
            "root_cause": root,
            "repair_plan": _repair_plan(spec, status),
        }

    return {
        "schema": "anshpy.import-diagnosis/v1",
        "schema_version": 1,
        "alias": spec.alias,
        "import_module": spec.module_name,
        "distribution": spec.distribution_name,
        "installed_version": report["installed_version"],
        "status": "import-ok",
        "import_succeeded": True,
        "import_attempted": True,
        "package_initialization_may_have_run": True,
        "error_chain": [],
        "root_cause": None,
        "repair_plan": _repair_plan(spec, "import-ok"),
    }


def environment_fingerprint() -> dict[str, str | None]:
    """Return reproducibility fields without collecting user or host identifiers."""
    try:
        anshpy_version: str | None = metadata.version("anshpy")
    except PackageNotFoundError:
        anshpy_version = None

    return {
        "anshpy_version": anshpy_version,
        "python_implementation": platform.python_implementation(),
        "python_version": platform.python_version(),
        "python_abi_platform": sysconfig.get_platform(),
        "operating_system": platform.system(),
        "operating_system_release": platform.release(),
        "machine": platform.machine(),
        "sys_platform": sys.platform,
        "os_name": os.name,
    }


def _health_check(manager: str) -> dict[str, Any]:
    if manager == "pip":
        command = [sys.executable, "-m", "pip", "check"]
    else:
        uv_path = shutil.which("uv")
        if uv_path is None:
            return {
                "manager": "uv",
                "status": "unavailable",
                "command": ["uv", "pip", "check"],
                "returncode": None,
                "stdout": "",
                "stderr": "uv was not found on PATH.",
            }
        command = [uv_path, "pip", "check"]

    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired as error:
        return {
            "manager": manager,
            "status": "timed-out",
            "command": command,
            "returncode": None,
            "stdout": _output_text(error.stdout),
            "stderr": _output_text(error.stderr) or "Dependency check exceeded 60 seconds.",
        }
    except OSError as error:
        return {
            "manager": manager,
            "status": "error",
            "command": command,
            "returncode": None,
            "stdout": "",
            "stderr": str(error),
        }

    return {
        "manager": manager,
        "status": "passed" if result.returncode == 0 else "failed",
        "command": command,
        "returncode": result.returncode,
        "stdout": result.stdout.strip(),
        "stderr": result.stderr.strip(),
    }


def doctor_report(health_manager: str | None = None) -> dict[str, Any]:
    """Collect a read-only summary of this interpreter and its installed packages."""
    integrations = [
        integration_report(spec)
        for spec in sorted(INTEGRATIONS.values(), key=lambda record: record.alias)
    ]
    summary = {
        "total": len(integrations),
        "standard_library": sum(item["source_type"] == "standard-library" for item in integrations),
        "installed": sum(item["installation_status"] == "installed" for item in integrations),
        "missing": sum(item["installation_status"] == "not-installed" for item in integrations),
        "experimental": sum(item["support_tier"] == "experimental" for item in integrations),
        "tested_ranges_unrecorded": sum(
            item["distribution"] is not None
            and item["tested_version_range"] is None
            and not (
                isinstance(item["ci_version_range_coverage"], dict)
                and item["ci_version_range_coverage"].get("complete") is True
            )
            for item in integrations
        ),
    }
    report: dict[str, Any] = {
        "read_only": True,
        "environment": environment_fingerprint(),
        "summary": summary,
        "integrations": integrations,
        "version_range_note": (
            "CI checks the configured minimum, one configured intermediate sample, and "
            "the latest compatible upstream release. Other intermediate package versions "
            "are not exhaustively tested."
        ),
    }
    if health_manager is not None:
        report["dependency_health"] = _health_check(health_manager)
    return report
