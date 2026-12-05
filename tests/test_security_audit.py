from __future__ import annotations

import json
from typing import Any

import pytest

import anshpy
import anshpy.cli as cli
from anshpy import _remote


def package_record(name: str, version: str) -> dict[str, Any]:
    return {
        "name": name,
        "metadata_names": [name],
        "version": version,
        "catalog_aliases": [],
        "status": "pending",
        "vulnerabilities": [],
        "_seen_ids": set(),
        "_partial": False,
        "_error": None,
    }


class FakeDistribution:
    def __init__(self, name: str, version: str) -> None:
        self.metadata = {"Name": name}
        self.version = version


def test_inventory_normalizes_and_deduplicates_installed_distributions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from importlib import metadata

    monkeypatch.setattr(
        metadata,
        "distributions",
        lambda: [
            FakeDistribution("Requests", "2.0.0"),
            FakeDistribution("requests", "2.0.0"),
            FakeDistribution("numpy", "2.1.0"),
        ],
    )

    packages, metadata_errors, omitted = _remote._installed_distributions()

    assert [item["name"] for item in packages] == ["numpy", "requests"]
    requests = next(item for item in packages if item["name"] == "requests")
    assert requests["metadata_names"] == ["Requests", "requests"]
    assert requests["version"] == "2.0.0"
    assert requests["catalog_aliases"] == ["requests"]
    assert metadata_errors == 0
    assert omitted == 0


def test_inventory_marks_conflicting_versions_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from importlib import metadata

    monkeypatch.setattr(
        metadata,
        "distributions",
        lambda: [
            FakeDistribution("sample-project", "1.0"),
            FakeDistribution("sample_project", "2.0"),
        ],
    )

    packages, _, _ = _remote._installed_distributions()

    assert packages[0]["name"] == "sample-project"
    assert packages[0]["status"] == "ambiguous-metadata"
    assert packages[0]["version"] is None


def test_security_report_queries_installed_versions_and_returns_findings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packages = [package_record("numpy", "2.0.0"), package_record("requests", "2.1.0")]
    monkeypatch.setattr(_remote, "_installed_distributions", lambda: (packages, 0, 0))
    calls: list[dict[str, Any]] = []

    def query(payload: dict[str, Any]) -> tuple[int, Any]:
        calls.append(payload)
        return 200, {
            "results": [
                {"vulns": [{"id": "PYSEC-2026-1", "modified": "2026-01-02T00:00:00Z"}]},
                {"vulns": []},
            ]
        }

    monkeypatch.setattr(_remote, "_post_osv_json", query)

    report = _remote.installed_security_report()

    assert report["status"] == "complete"
    assert report["summary"]["queried_packages"] == 2
    assert report["summary"]["vulnerable_packages"] == 1
    assert report["summary"]["findings"] == 1
    assert report["packages"][0]["status"] == "vulnerable"
    assert report["packages"][0]["vulnerabilities"][0]["url"].endswith("PYSEC-2026-1")
    assert report["packages"][1]["status"] == "no-vulnerabilities"
    assert calls[0]["queries"] == [
        {
            "package": {"ecosystem": "PyPI", "name": "numpy"},
            "version": "2.0.0",
        },
        {
            "package": {"ecosystem": "PyPI", "name": "requests"},
            "version": "2.1.0",
        },
    ]


def test_security_report_follows_osv_pagination_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packages = [package_record("numpy", "2.0.0")]
    monkeypatch.setattr(_remote, "_installed_distributions", lambda: (packages, 0, 0))
    calls: list[dict[str, Any]] = []
    responses = iter(
        [
            (200, {"results": [{"vulns": [{"id": "VULN-1"}], "next_page_token": "page-2"}]}),
            (200, {"results": [{"vulns": [{"id": "VULN-2"}]}]}),
        ]
    )

    def query(payload: dict[str, Any]) -> tuple[int, Any]:
        calls.append(payload)
        return next(responses)

    monkeypatch.setattr(_remote, "_post_osv_json", query)

    report = _remote.installed_security_report()

    assert report["status"] == "complete"
    assert [item["id"] for item in report["packages"][0]["vulnerabilities"]] == [
        "VULN-1",
        "VULN-2",
    ]
    assert calls[1]["queries"][0]["page_token"] == "page-2"


def test_security_report_marks_network_errors_partial(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packages = [package_record("numpy", "2.0.0")]
    monkeypatch.setattr(_remote, "_installed_distributions", lambda: (packages, 0, 0))
    monkeypatch.setattr(_remote, "_post_osv_json", lambda _: (503, {}))

    report = _remote.installed_security_report()

    assert report["status"] == "partial"
    assert report["summary"]["query_errors"] == 1
    assert report["packages"][0]["status"] == "query-error"


def test_security_report_counts_package_and_metadata_caps_separately(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packages = [package_record("first", "1"), package_record("second", "2")]
    monkeypatch.setattr(_remote, "_installed_distributions", lambda: (packages, 0, 3))
    monkeypatch.setattr(
        _remote,
        "_post_osv_json",
        lambda payload: (200, {"results": [{"vulns": []} for _ in payload["queries"]]}),
    )

    report = _remote.installed_security_report(max_packages=1)

    assert report["status"] == "partial"
    assert report["summary"]["omitted_packages"] == 1
    assert report["summary"]["omitted_metadata_records"] == 3
    assert report["summary"]["installed_packages"] == 1


def test_security_report_stops_at_global_finding_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    packages = [package_record("first", "1"), package_record("second", "2")]
    monkeypatch.setattr(_remote, "_installed_distributions", lambda: (packages, 0, 0))
    monkeypatch.setattr(_remote, "_MAX_SECURITY_BATCH_SIZE", 1)
    monkeypatch.setattr(_remote, "_MAX_SECURITY_FINDINGS", 1)
    calls: list[dict[str, Any]] = []

    def query(payload: dict[str, Any]) -> tuple[int, Any]:
        calls.append(payload)
        return 200, {"results": [{"vulns": [{"id": "VULN-1"}]}]}

    monkeypatch.setattr(_remote, "_post_osv_json", query)

    report = _remote.installed_security_report()

    assert len(calls) == 1
    assert report["status"] == "partial"
    assert report["summary"]["queried_packages"] == 1
    assert report["summary"]["not_queried_due_to_limit"] == 1
    assert report["packages"][1]["status"] == "not-queried-limit"


@pytest.mark.parametrize("limit", [0, -1, 5_001, True])
def test_security_report_rejects_invalid_package_limits(limit: int) -> None:
    with pytest.raises(ValueError, match="max_packages"):
        _remote.installed_security_report(max_packages=limit)


def test_security_cli_emits_structured_report(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli,
        "installed_security_report",
        lambda **_: {
            "schema": "anshpy.security-audit/v1",
            "schema_version": 1,
            "status": "complete",
            "summary": {"installed_packages": 0, "queried_packages": 0},
            "packages": [],
        },
    )

    result = cli.main(["security", "audit", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.security-audit/v1"


def test_public_security_audit_api_does_not_shadow_security_category() -> None:
    assert callable(anshpy.security_audit.audit_installed)
    assert "hashlib" in dir(anshpy.security)


def test_osv_post_uses_bounded_json_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from io import BytesIO

    class FakeResponse(BytesIO):
        status = 200

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    expected = {"queries": [{"version": "1.2", "package": {"name": "x", "ecosystem": "PyPI"}}]}
    seen: list[tuple[str, bytes, int]] = []

    def urlopen(request: Any, *, timeout: int) -> FakeResponse:
        seen.append((request.get_header("Content-type"), request.data, timeout))
        return FakeResponse(b'{"results":[{"vulns":[]}]}')

    monkeypatch.setattr(_remote, "urlopen", urlopen)

    status, report = _remote._post_osv_json(expected)

    assert status == 200
    assert report == {"results": [{"vulns": []}]}
    assert seen[0][0] == "application/json"
    assert json.loads(seen[0][1]) == expected
    assert seen[0][2] == 10


def test_osv_post_rejects_duplicate_json_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO

    class FakeResponse(BytesIO):
        status = 200

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    monkeypatch.setattr(
        _remote,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(b'{"results":[],"results":[]}'),
    )

    with pytest.raises(ValueError, match="duplicate JSON key"):
        _remote._post_osv_json({"queries": []})
