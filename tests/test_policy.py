from __future__ import annotations

import json
from pathlib import Path

import pytest

from anshpy import policy
from anshpy._registry import IntegrationSpec
from anshpy.cli import main


def spec(
    alias: str = "sample",
    *,
    tier: str = "experimental",
    tested_range: str | None = None,
) -> IntegrationSpec:
    return IntegrationSpec(
        alias=alias,
        module_name="sample_module",
        distribution_name="sample-dist",
        extra=None,
        category="testing",
        tags=("test",),
        support_tier=tier,  # type: ignore[arg-type]
        description="Test integration.",
        python_note="Test Python support.",
        platform_note="Test platform support.",
        tested_version_range=tested_range,
    )


def write_policy(path: Path, contents: str) -> None:
    path.write_text("[tool.anshpy.policy]\n" + contents, encoding="utf-8")


def test_builtin_profiles_and_toml_overrides(tmp_path: Path) -> None:
    config = tmp_path / "pyproject.toml"
    write_policy(
        config,
        'profile = "production"\nmax_support_tier = "experimental"\n'
        "require_compatibility_evidence = true\n",
    )

    result = policy.load_policy(config)

    assert policy.profiles() == ("development", "production", "strict")
    assert result["profile"] == "production"
    assert result["rules"]["max_support_tier"] == "experimental"
    assert result["rules"]["require_compatibility_evidence"] is True


@pytest.mark.parametrize(
    "contents",
    [
        'profile = "unknown"\n',
        'profile = "development"\nmax_support_tier = "unknown"\n',
        'profile = "development"\nrequire_installed = "yes"\n',
        'profile = "development"\nunknown_key = true\n',
    ],
)
def test_policy_rejects_invalid_config(
    tmp_path: Path,
    contents: str,
) -> None:
    config = tmp_path / "pyproject.toml"
    write_policy(config, contents)

    with pytest.raises(ValueError):
        policy.load_policy(config)


def test_policy_check_enforces_support_tier_and_installation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(policy, "INTEGRATIONS", {"sample": spec()})
    monkeypatch.setattr(policy.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(
        policy,
        "observations_for",
        lambda _: {"status": "not-published", "observations": []},
    )
    config = tmp_path / "pyproject.toml"
    write_policy(config, 'profile = "production"\n')

    report = policy.check(["sample"], config_path=config)

    assert report["status"] == "failed"
    result = report["results"][0]
    assert result["installation_status"] == "installed"
    assert result["installed_version"] == "1.2.3"
    assert result["violations"][0]["code"] == "support-tier-exceeds-policy"


def test_strict_policy_requires_tested_range_and_ci_evidence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(policy, "INTEGRATIONS", {"sample": spec(tier="supported")})
    monkeypatch.setattr(policy.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(
        policy,
        "observations_for",
        lambda _: {
            "status": "published",
            "observations": [{"outcome": "failure"}],
        },
    )
    config = tmp_path / "pyproject.toml"
    write_policy(config, 'profile = "strict"\n')

    report = policy.check(["sample"], config_path=config)

    codes = {item["code"] for item in report["results"][0]["violations"]}
    assert codes == {
        "support-tier-exceeds-policy",
        "tested-range-missing",
        "compatibility-evidence-missing",
        "compatibility-evidence-failed",
    }


def test_policy_rejects_partial_v2_compatibility_coverage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        policy,
        "INTEGRATIONS",
        {"sample": spec(tier="supported", tested_range="==1.2.3")},
    )
    monkeypatch.setattr(policy.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(
        policy,
        "observations_for",
        lambda _: {
            "status": "incomplete",
            "observations": [{"outcome": "success"}],
            "coverage": {
                "complete": False,
                "missing_cells": [{"python_version": "3.12"}],
            },
        },
    )
    config = tmp_path / "pyproject.toml"
    write_policy(
        config,
        'profile = "strict"\nmax_support_tier = "supported"\n',
    )

    report = policy.check(["sample"], config_path=config)

    codes = {item["code"] for item in report["results"][0]["violations"]}
    assert codes == {"compatibility-coverage-incomplete"}


def test_strict_policy_accepts_complete_endpoint_tested_range(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(policy, "INTEGRATIONS", {"sample": spec(tier="core")})
    monkeypatch.setattr(policy.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(
        policy,
        "observations_for",
        lambda _: {
            "status": "published",
            "observations": [{"outcome": "success"}, {"outcome": "success"}],
            "version_ranges": [{"verified": True}],
            "version_range_coverage": {
                "expected_ranges": 1,
                "verified_ranges": 1,
                "unverified_ranges": 0,
                "complete": True,
            },
        },
    )
    config = tmp_path / "pyproject.toml"
    write_policy(config, 'profile = "strict"\n')

    report = policy.check(["sample"], config_path=config)

    assert report["status"] == "passed"
    assert report["results"][0]["tested_version_range"] is None
    assert report["results"][0]["version_range_evidence"] == [{"verified": True}]
    assert report["results"][0]["version_range_coverage"]["complete"] is True
    assert report["results"][0]["violations"] == []


def test_strict_policy_flags_unverified_endpoint_pair(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(policy, "INTEGRATIONS", {"sample": spec(tier="core")})
    monkeypatch.setattr(policy.metadata, "version", lambda _: "1.2.3")
    monkeypatch.setattr(
        policy,
        "observations_for",
        lambda _: {
            "status": "incomplete",
            "observations": [{"outcome": "success"}],
            "version_ranges": [{"verified": False}],
            "version_range_coverage": {
                "expected_ranges": 1,
                "verified_ranges": 0,
                "unverified_ranges": 1,
                "complete": False,
            },
            "coverage": {"complete": True, "missing_cells": []},
        },
    )
    config = tmp_path / "pyproject.toml"
    write_policy(config, 'profile = "strict"\n')

    report = policy.check(["sample"], config_path=config)

    codes = {item["code"] for item in report["results"][0]["violations"]}
    assert codes == {"version-range-incomplete"}


def test_policy_cli_emits_json_and_returns_failure_status(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "anshpy.cli.policy_api.check",
        lambda *_args, **_kwargs: {
            "schema": "anshpy.policy-check/v1",
            "status": "failed",
            "profile": "strict",
            "summary": {"selected": 1, "compliant": 0, "failed": 1},
            "results": [],
        },
    )

    result = main(["policy", "check", "np", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["status"] == "failed"


def test_policy_show_cli_lists_profiles(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["policy", "show", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["available_profiles"] == ["development", "production", "strict"]
