from __future__ import annotations

import builtins
import json
from typing import Any

import pytest
from packaging.tags import sys_tags

import anshpy.cli as cli
from anshpy import _remote
from anshpy._registry import INTEGRATIONS


def wheel_file(
    filename: str,
    *,
    requires_python: str | None = None,
    yanked: bool = False,
) -> dict[str, Any]:
    return {
        "filename": filename,
        "packagetype": "bdist_wheel",
        "requires_python": requires_python,
        "yanked": yanked,
    }


def sdist_file(*, requires_python: str | None = None, yanked: bool = False) -> dict[str, Any]:
    return {
        "filename": "numpy-2.0.0.tar.gz",
        "packagetype": "sdist",
        "requires_python": requires_python,
        "yanked": yanked,
    }


def release_payload(version: str, files: list[dict[str, Any]]) -> dict[str, Any]:
    return {"info": {"version": version}, "urls": files}


def test_wheel_readiness_matches_current_interpreter_tags(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_tag = str(next(iter(sys_tags())))
    monkeypatch.setattr(_remote, "_installed_version", lambda _: ("2.0.0", "installed"))
    calls: list[str] = []

    def request(url: str, **_: Any) -> tuple[int, Any]:
        calls.append(url)
        return 200, release_payload(
            "2.0.0",
            [
                wheel_file(f"numpy-2.0.0-{current_tag}.whl", requires_python=">=3.11"),
                sdist_file(requires_python=">=3.11"),
            ],
        )

    monkeypatch.setattr(_remote, "_request_json", request)

    report = _remote.wheel_readiness_report(INTEGRATIONS["np"])

    assert report["status"] == "complete"
    assert report["readiness"] == "compatible-wheel-available"
    assert report["target_version"] == "2.0.0"
    assert report["version_source"] == "installed"
    assert report["compatible_wheel_count"] == 1
    assert report["compatible_wheels"][0]["matched_tag"] == current_tag
    assert report["files"]["source_distributions"] == 1
    assert calls == ["https://pypi.org/pypi/numpy/2.0.0/json"]


def test_wheel_readiness_reports_source_build_and_excludes_yanked_wheels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_tag = str(next(iter(sys_tags())))
    monkeypatch.setattr(_remote, "_installed_version", lambda _: (None, "not-installed"))
    monkeypatch.setattr(
        _remote,
        "_request_json",
        lambda _: (
            200,
            {
                "info": {"version": "2.0.0"},
                "urls": [
                    wheel_file(f"numpy-2.0.0-{current_tag}.whl", yanked=True),
                    wheel_file("numpy-2.0.0-py2-none-any.whl"),
                    sdist_file(),
                ],
            },
        ),
    )

    report = _remote.wheel_readiness_report(INTEGRATIONS["np"])

    assert report["status"] == "complete"
    assert report["version_source"] == "latest-pypi"
    assert report["readiness"] == "source-build-required"
    assert report["compatible_wheels"] == []
    assert report["files"]["yanked"] == 1
    assert report["files"]["source_distributions"] == 1


def test_wheel_readiness_detects_python_version_restrictions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_tag = str(next(iter(sys_tags())))
    monkeypatch.setattr(_remote, "_installed_version", lambda _: ("2.0.0", "installed"))
    monkeypatch.setattr(
        _remote,
        "_request_json",
        lambda _: (
            200,
            release_payload(
                "2.0.0",
                [wheel_file(f"numpy-2.0.0-{current_tag}.whl", requires_python=">=99")],
            ),
        ),
    )

    report = _remote.wheel_readiness_report(INTEGRATIONS["np"])

    assert report["readiness"] == "no-compatible-wheel"
    assert report["files"]["python_incompatible_wheels"] == 1


def test_wheel_readiness_marks_malformed_release_data_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_tag = str(next(iter(sys_tags())))
    monkeypatch.setattr(_remote, "_installed_version", lambda _: ("2.0.0", "installed"))
    monkeypatch.setattr(
        _remote,
        "_request_json",
        lambda _: (
            200,
            release_payload(
                "2.0.0",
                [wheel_file(f"numpy-2.0.0-{current_tag}.whl", requires_python="!!!!")],
            ),
        ),
    )

    report = _remote.wheel_readiness_report(INTEGRATIONS["np"])

    assert report["status"] == "partial"
    assert report["files"]["malformed"] == 1


def test_wheel_readiness_handles_missing_release_and_invalid_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(_remote, "_installed_version", lambda _: (None, "not-installed"))
    monkeypatch.setattr(_remote, "_request_json", lambda url: (calls.append(url) or 404, {}))

    missing = _remote.wheel_readiness_report(INTEGRATIONS["np"], version="9.9.9")
    invalid = _remote.wheel_readiness_report(INTEGRATIONS["np"], version="bad\nversion")

    assert missing["status"] == "unavailable"
    assert invalid["status"] == "invalid-version"
    assert len(calls) == 1


def test_wheel_readiness_reports_metadata_failures_as_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_remote, "_installed_version", lambda _: (None, "metadata-error"))
    monkeypatch.setattr(
        _remote,
        "_request_json",
        lambda _: (200, {"info": {"version": "2.0.0"}, "urls": [sdist_file()]}),
    )

    report = _remote.wheel_readiness_report(INTEGRATIONS["np"])

    assert report["status"] == "partial"
    assert report["installed_version_status"] == "metadata-error"
    assert report["version_source"] == "latest-pypi"


def test_wheel_readiness_explains_optional_packaging_dependency(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_import = builtins.__import__

    def import_without_packaging(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("packaging"):
            raise ImportError("packaging is not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", import_without_packaging)
    monkeypatch.setattr(
        _remote,
        "_request_json",
        lambda *args, **kwargs: pytest.fail("wheel tags are unavailable, so no lookup is needed"),
    )

    report = _remote.wheel_readiness_report(INTEGRATIONS["np"])

    assert report["status"] == "tagging-unavailable"
    assert "anshpy[wheel]" in report["install_hints"][0]


def test_standard_library_wheel_check_does_not_query_pypi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        _remote,
        "_request_json",
        lambda *args, **kwargs: pytest.fail("standard library needs no PyPI lookup"),
    )

    report = _remote.wheel_readiness_report(INTEGRATIONS["random"])

    assert report["status"] == "not-applicable"
    assert report["readiness"] == "standard-library"


def test_wheel_cli_emits_versioned_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli,
        "wheel_readiness_report",
        lambda *_args, **_kwargs: {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": "random",
            "distribution": None,
            "status": "not-applicable",
            "readiness": "standard-library",
            "compatible_wheels": [],
        },
    )

    result_code = cli.main(["wheel", "check", "random", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result_code == 0
    assert report["schema"] == "anshpy.wheel-readiness/v1"
