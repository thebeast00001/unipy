"""Measure and report AnshPy import startup and Python allocation budgets."""

from __future__ import annotations

import json
import platform
import statistics
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any

_DEFAULT_SAMPLES = 5
_MAX_SAMPLES = 20
_MAX_WORKER_OUTPUT = 4_096
_DEFAULT_ROOT_BUDGET_MS = 250.0
_DEFAULT_ROOT_MEMORY_KIB = 8_192
_DEFAULT_ALIAS_BUDGET_MS = 500.0
_DEFAULT_ALIAS_MEMORY_KIB = 16_384


def _validate_limit(
    name: str,
    value: int | float,
    minimum: int | float,
    maximum: int | float,
) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value < minimum
        or value > maximum
    ):
        raise ValueError(f"{name} must be a number from {minimum} to {maximum}")


def _validate_memory_limit(name: str, value: int) -> None:
    if type(value) is not int or not 1 <= value <= 1_048_576:
        raise ValueError(f"{name} must be an integer from 1 to 1048576 KiB")


def _sample(scenario: str) -> dict[str, int | str]:
    worker = Path(__file__).with_name("_performance_worker.py")
    try:
        process = subprocess.run(
            [sys.executable, str(worker), scenario],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(
            f"Performance worker could not complete: {type(error).__name__}"
        ) from error
    if len(process.stdout) > _MAX_WORKER_OUTPUT or len(process.stderr) > _MAX_WORKER_OUTPUT:
        raise RuntimeError("Performance worker output exceeded the 4 KiB limit")
    if process.returncode != 0:
        raise RuntimeError(
            "Performance worker failed: " + (process.stderr.strip() or "no error details")
        )
    try:
        payload = json.loads(process.stdout)
    except (json.JSONDecodeError, RecursionError) as error:
        raise RuntimeError("Performance worker returned malformed JSON") from error
    if (
        not isinstance(payload, dict)
        or payload.get("scenario") != scenario
        or type(payload.get("elapsed_ns")) is not int
        or payload["elapsed_ns"] < 0
        or type(payload.get("current_python_bytes")) is not int
        or type(payload.get("peak_python_bytes")) is not int
        or payload["current_python_bytes"] < 0
        or payload["peak_python_bytes"] < payload["current_python_bytes"]
    ):
        raise RuntimeError("Performance worker returned invalid measurements")
    return payload


def _summarize(
    scenario: str,
    measurements: list[dict[str, int | str]],
    *,
    time_budget_ms: float,
    memory_budget_kib: int,
) -> dict[str, Any]:
    durations_ms = [int(item["elapsed_ns"]) / 1_000_000 for item in measurements]
    peaks_bytes = [int(item["peak_python_bytes"]) for item in measurements]
    median_ms = statistics.median(durations_ms)
    median_peak_bytes = int(statistics.median(peaks_bytes))
    within_budget = median_ms <= time_budget_ms and median_peak_bytes <= memory_budget_kib * 1024
    return {
        "scenario": scenario,
        "status": "within-budget" if within_budget else "budget-exceeded",
        "samples": len(measurements),
        "import_time_ms": {
            "median": round(median_ms, 3),
            "min": round(min(durations_ms), 3),
            "max": round(max(durations_ms), 3),
            "values": [round(value, 3) for value in durations_ms],
            "budget_median_max": time_budget_ms,
        },
        "python_allocation_peak_bytes": {
            "median": median_peak_bytes,
            "max": max(peaks_bytes),
            "values": peaks_bytes,
            "budget_median_max": memory_budget_kib * 1024,
        },
        "native_memory_included": False,
    }


def report(
    *,
    samples: int = _DEFAULT_SAMPLES,
    root_budget_ms: float = _DEFAULT_ROOT_BUDGET_MS,
    root_memory_budget_kib: int = _DEFAULT_ROOT_MEMORY_KIB,
    alias_budget_ms: float = _DEFAULT_ALIAS_BUDGET_MS,
    alias_memory_budget_kib: int = _DEFAULT_ALIAS_MEMORY_KIB,
) -> dict[str, Any]:
    """Run isolated measurements and compare medians with explicit budgets.

    Startup timing is measured while ``tracemalloc`` is active. Memory reports
    Python-managed allocation peaks, not native allocations made by extensions.
    Each worker measures only package import and optional standard-library
    ``random`` alias access; interpreter process startup is excluded.
    """
    if type(samples) is not int or not 1 <= samples <= _MAX_SAMPLES:
        raise ValueError(f"samples must be an integer from 1 to {_MAX_SAMPLES}")
    _validate_limit("root_budget_ms", root_budget_ms, 1, 60_000)
    _validate_memory_limit("root_memory_budget_kib", root_memory_budget_kib)
    _validate_limit("alias_budget_ms", alias_budget_ms, 1, 60_000)
    _validate_memory_limit("alias_memory_budget_kib", alias_memory_budget_kib)

    root_samples = [_sample("root-import") for _ in range(samples)]
    alias_samples = [_sample("random-alias") for _ in range(samples)]
    scenarios = [
        _summarize(
            "root-import",
            root_samples,
            time_budget_ms=float(root_budget_ms),
            memory_budget_kib=int(root_memory_budget_kib),
        ),
        _summarize(
            "random-alias",
            alias_samples,
            time_budget_ms=float(alias_budget_ms),
            memory_budget_kib=int(alias_memory_budget_kib),
        ),
    ]
    return {
        "schema": "anshpy.performance/v1",
        "status": "within-budget"
        if all(item["status"] == "within-budget" for item in scenarios)
        else "budget-exceeded",
        "runtime": {
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "platform_tag": sysconfig.get_platform(),
        },
        "scenarios": scenarios,
        "method": {
            "worker_processes": samples * 2,
            "tracing_enabled_during_timing": True,
            "process_startup_included": False,
            "native_memory_included": False,
            "note": (
                "Measurements are local and interpreter-specific. Compare runs on the same "
                "Python build and platform; native extension memory is not measured."
            ),
        },
    }


__all__ = ["report"]
