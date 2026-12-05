from __future__ import annotations

import json
from typing import Any

import pytest

from anshpy import performance
from anshpy.cli import main


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"samples": True}, "samples"),
        ({"samples": 21}, "samples"),
        ({"root_budget_ms": 0}, "root_budget_ms"),
        ({"root_memory_budget_kib": 1.5}, "root_memory_budget_kib"),
    ],
)
def test_performance_report_rejects_invalid_limits(
    kwargs: dict[str, Any], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        performance.report(**kwargs)


def test_performance_report_summarizes_bounded_worker_samples(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def sample(scenario: str) -> dict[str, int | str]:
        calls.append(scenario)
        return {
            "scenario": scenario,
            "elapsed_ns": 10_000_000,
            "current_python_bytes": 512,
            "peak_python_bytes": 1024,
        }

    monkeypatch.setattr(performance, "_sample", sample)
    report = performance.report(samples=2)

    assert calls == ["root-import", "root-import", "random-alias", "random-alias"]
    assert report["schema"] == "anshpy.performance/v1"
    assert report["status"] == "within-budget"
    assert report["method"]["worker_processes"] == 4
    assert all(item["samples"] == 2 for item in report["scenarios"])
    assert all(item["import_time_ms"]["median"] == 10 for item in report["scenarios"])


def test_performance_report_marks_budget_overrun(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        performance,
        "_sample",
        lambda scenario: {
            "scenario": scenario,
            "elapsed_ns": 3_000_000_000,
            "current_python_bytes": 100,
            "peak_python_bytes": 1024,
        },
    )

    report = performance.report(samples=1, root_budget_ms=100)

    assert report["status"] == "budget-exceeded"
    assert report["scenarios"][0]["status"] == "budget-exceeded"


def test_performance_cli_emits_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.cli.performance_report",
        lambda **_: {"schema": "anshpy.performance/v1", "status": "within-budget", "scenarios": []},
    )

    result = main(["performance", "--samples", "1", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.performance/v1"
