from __future__ import annotations

from typing import Any

import pytest

from anshpy import _remote
from anshpy._registry import INTEGRATIONS


def test_provenance_reads_only_three_artifacts_and_summarizes_publishers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    files = [{"filename": f"requests-{index}.whl"} for index in range(5)]
    project = {"info": {"version": "9.8.7"}, "urls": files}
    provenance: dict[str, Any] = {
        "attestation_bundles": [
            {
                "attestations": [{"envelope": {"signature": "not-verified"}}],
                "publisher": {
                    "kind": "GitHub",
                    "repository": "example/requests",
                    "workflow": "publish.yml",
                    "environment": "release",
                },
            }
        ]
    }
    calls: list[tuple[str, str]] = []

    def request(url: str, *, accept: str = "application/json") -> tuple[int, Any]:
        calls.append((url, accept))
        if url.endswith("/json"):
            return 200, project
        return 200, provenance

    monkeypatch.setattr(_remote, "_request_json", request)
    report = _remote.provenance_report(INTEGRATIONS["requests"])

    assert report["available"] is True
    assert report["version"] == "9.8.7"
    assert len(report["artifacts"]) == 3
    assert report["artifacts"][0]["attestation_count"] == 1
    assert report["artifacts"][0]["publishers"][0]["repository"] == "example/requests"
    assert report["cryptographic_verification_performed"] is False
    assert calls[1][1] == "application/vnd.pypi.integrity.v1+json"


def test_provenance_marks_missing_attestations_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter(
        [
            (200, {"info": {"version": "2.0"}, "urls": [{"filename": "requests.whl"}]}),
            (404, {}),
        ]
    )
    monkeypatch.setattr(_remote, "_request_json", lambda *args, **kwargs: next(responses))

    report = _remote.provenance_report(INTEGRATIONS["requests"])

    assert report["available"] is False
    assert report["artifacts"][0]["status_code"] == 404


def test_advisory_report_distinguishes_empty_data_from_missing_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter(
        [
            (200, {"info": {"version": "2.0"}}),
            (200, {"vulnerabilities": []}),
        ]
    )
    monkeypatch.setattr(_remote, "_request_json", lambda *args, **kwargs: next(responses))
    empty = _remote.advisory_report(INTEGRATIONS["requests"])
    assert empty["data_available"] is True
    assert empty["vulnerabilities"] == []

    responses = iter([(200, {"info": {"version": "2.0"}}), (200, {})])
    monkeypatch.setattr(_remote, "_request_json", lambda *args, **kwargs: next(responses))
    missing_field = _remote.advisory_report(INTEGRATIONS["requests"])
    assert missing_field["data_available"] is False
    assert "did not include" in missing_field["reason"]


def test_advisory_report_handles_project_not_found(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_remote, "_request_json", lambda *args, **kwargs: (404, {}))

    report = _remote.advisory_report(INTEGRATIONS["requests"])

    assert report["status_code"] == 404
    assert report["data_available"] is False
    assert report["vulnerabilities"] == []


def test_standard_library_has_no_remote_advisory_lookup() -> None:
    report = _remote.advisory_report(INTEGRATIONS["random"])

    assert report["data_available"] is False
    assert report["reason"] == "standard-library module"


def test_http_errors_preserve_status_and_parse_json(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO
    from urllib.error import HTTPError

    error = HTTPError(
        "https://pypi.org/example",
        404,
        "not found",
        hdrs=None,
        fp=BytesIO(b'{"message":"missing"}'),
    )
    monkeypatch.setattr(_remote, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(error))

    assert _remote._request_json("https://pypi.org/example") == (404, {"message": "missing"})


def test_network_errors_become_focused_runtime_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    from urllib.error import URLError

    monkeypatch.setattr(
        _remote,
        "urlopen",
        lambda *args, **kwargs: (_ for _ in ()).throw(URLError("offline")),
    )

    with pytest.raises(RuntimeError, match="Could not reach the package index"):
        _remote._request_json("https://pypi.org/example")


def test_request_json_rejects_oversized_response(monkeypatch: pytest.MonkeyPatch) -> None:
    from io import BytesIO

    class FakeResponse(BytesIO):
        status = 200

        def __enter__(self) -> FakeResponse:
            return self

        def __exit__(self, *args: object) -> None:
            self.close()

    body = b'{"value":"' + b"x" * (_remote._MAX_RESPONSE_BYTES + 1) + b'"}'
    monkeypatch.setattr(_remote, "urlopen", lambda *args, **kwargs: FakeResponse(body))

    with pytest.raises(ValueError, match="1 MB safety limit"):
        _remote._request_json("https://pypi.org/example")


def test_malformed_vulnerability_records_do_not_become_a_clean_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter(
        [
            (200, {"info": {"version": "2.0"}}),
            (200, {"vulnerabilities": ["malformed"]}),
        ]
    )
    monkeypatch.setattr(_remote, "_request_json", lambda *args, **kwargs: next(responses))

    report = _remote.advisory_report(INTEGRATIONS["requests"])

    assert report["data_available"] is False
    assert report["malformed_records"] == 1


def test_advisory_report_caps_large_vulnerability_lists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter(
        [
            (200, {"info": {"version": "2.0"}}),
            (200, {"vulnerabilities": [{"id": f"ADV-{index}"} for index in range(501)]}),
        ]
    )
    monkeypatch.setattr(_remote, "_request_json", lambda *args, **kwargs: next(responses))

    report = _remote.advisory_report(INTEGRATIONS["requests"])

    assert len(report["vulnerabilities"]) == _remote._MAX_VULNERABILITIES
    assert report["truncated_records"] == 1
    assert report["data_available"] is False

