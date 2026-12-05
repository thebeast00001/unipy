"""Explicit, bounded lookups against public package security APIs."""

from __future__ import annotations

import json
import platform
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from ._registry import INTEGRATIONS, IntegrationSpec

_USER_AGENT = "AnshPy/0.1 (+https://github.com/thebeast00001/unipy)"
_MAX_RESPONSE_BYTES = 1_000_000
_MAX_VULNERABILITIES = 500
_OSV_QUERY_URL = "https://api.osv.dev/v1/querybatch"
_MAX_SECURITY_PACKAGES = 5_000
_MAX_SECURITY_BATCH_SIZE = 50
_MAX_SECURITY_PAGES = 10
_MAX_SECURITY_METADATA_RECORDS = 20_000
_MAX_SECURITY_FINDINGS = 10_000
_MAX_RELEASE_FILES = 1_000
_MAX_COMPATIBLE_WHEELS = 100


def _canonical_distribution_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).casefold()


def _json_without_duplicate_keys(raw: bytes) -> Any:
    def reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"OSV response contains duplicate JSON key {key!r}")
            result[key] = value
        return result

    try:
        return json.loads(raw, object_pairs_hook=reject_duplicates)
    except (RecursionError, UnicodeDecodeError, ValueError) as error:
        raise ValueError(f"OSV returned invalid JSON: {error}") from error


def _installed_distributions() -> tuple[list[dict[str, Any]], int, int]:
    """Read installed distribution metadata, grouping normalized duplicate names."""
    from importlib import metadata

    catalog_aliases: dict[str, set[str]] = {}
    for spec in INTEGRATIONS.values():
        if spec.distribution_name is not None:
            key = _canonical_distribution_name(spec.distribution_name)
            catalog_aliases.setdefault(key, set()).add(spec.alias)

    groups: dict[str, dict[str, set[str]]] = {}
    malformed = 0
    omitted = 0
    for position, distribution in enumerate(metadata.distributions()):
        if position >= _MAX_SECURITY_METADATA_RECORDS:
            omitted += 1
            continue
        try:
            name = distribution.metadata["Name"]
            version = distribution.version
        except Exception:
            malformed += 1
            continue
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 200
            or re.fullmatch(r"[A-Za-z0-9]+(?:[-_.]+[A-Za-z0-9]+)*", name) is None
            or not isinstance(version, str)
            or not version.strip()
            or len(version) > 200
            or not version.isprintable()
            or any(character.isspace() for character in version)
        ):
            malformed += 1
            continue
        key = _canonical_distribution_name(name)
        group = groups.setdefault(key, {"names": set(), "versions": set()})
        group["names"].add(name)
        group["versions"].add(version)

    records: list[dict[str, Any]] = []
    for key in sorted(groups):
        group = groups[key]
        names = sorted(group["names"], key=lambda name: (name.casefold(), name))
        versions = sorted(group["versions"])
        ambiguous = len(versions) > 1
        records.append(
            {
                "name": key,
                "metadata_names": names,
                "version": None if ambiguous else versions[0],
                "catalog_aliases": sorted(catalog_aliases.get(key, set())),
                "status": "ambiguous-metadata" if ambiguous else "pending",
                "vulnerabilities": [],
                "_seen_ids": set(),
                "_partial": False,
                "_error": None,
            }
        )

    return records, malformed, omitted


def _post_osv_json(payload: dict[str, Any]) -> tuple[int, Any]:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request = Request(
        _OSV_QUERY_URL,
        data=body,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": _USER_AGENT,
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(raw) > _MAX_RESPONSE_BYTES:
                raise ValueError("OSV response exceeded the 1 MB safety limit")
            return response.status, _json_without_duplicate_keys(raw)
    except HTTPError as error:
        try:
            raw = error.read(_MAX_RESPONSE_BYTES + 1)
        except (HTTPException, OSError):
            raw = b""
        if len(raw) > _MAX_RESPONSE_BYTES:
            return error.code, {}
        try:
            return error.code, _json_without_duplicate_keys(raw) if raw else {}
        except ValueError:
            return error.code, {}
    except URLError as error:
        raise RuntimeError(f"Could not reach OSV: {error.reason}") from error
    except (HTTPException, OSError) as error:
        raise RuntimeError(f"Could not read an OSV response: {error}") from error


def _security_query(package: Mapping[str, Any], page_token: str | None = None) -> dict[str, Any]:
    query: dict[str, Any] = {
        "package": {"ecosystem": "PyPI", "name": package["name"]},
        "version": package["version"],
    }
    if page_token is not None:
        query["page_token"] = page_token
    return query


def _consume_osv_results(
    packages: list[dict[str, Any]],
    indices: list[int],
    payload: object,
) -> list[tuple[int, str]]:
    if not isinstance(payload, Mapping) or not isinstance(payload.get("results"), list):
        raise ValueError("OSV returned a malformed query result")
    results = payload["results"]
    if len(results) != len(indices):
        raise ValueError("OSV returned a different number of results than queries")

    pending: list[tuple[int, str]] = []
    finding_count = sum(len(package["vulnerabilities"]) for package in packages)
    for index, result in zip(indices, results, strict=True):
        if not isinstance(result, Mapping):
            packages[index]["_partial"] = True
            continue
        vulnerabilities = result.get("vulns", [])
        if not isinstance(vulnerabilities, list):
            packages[index]["_partial"] = True
            vulnerabilities = []
        for vulnerability in vulnerabilities:
            if (
                not isinstance(vulnerability, Mapping)
                or not isinstance(vulnerability.get("id"), str)
                or not vulnerability["id"].strip()
                or len(vulnerability["id"]) > 200
                or not vulnerability["id"].isprintable()
                or any(character.isspace() for character in vulnerability["id"])
            ):
                packages[index]["_partial"] = True
                continue
            vuln_id = vulnerability["id"]
            if vuln_id in packages[index]["_seen_ids"]:
                continue
            if len(packages[index]["vulnerabilities"]) >= _MAX_VULNERABILITIES:
                packages[index]["_partial"] = True
                continue
            if finding_count >= _MAX_SECURITY_FINDINGS:
                packages[index]["_partial"] = True
                continue
            record: dict[str, str] = {
                "id": vuln_id,
                "url": f"https://osv.dev/vulnerability/{quote(vuln_id, safe='')}",
            }
            modified = vulnerability.get("modified")
            if isinstance(modified, str) and len(modified) <= 100:
                record["modified"] = modified
            elif modified is not None:
                packages[index]["_partial"] = True
            packages[index]["_seen_ids"].add(vuln_id)
            packages[index]["vulnerabilities"].append(record)
            finding_count += 1

        token = result.get("next_page_token")
        if token is not None:
            if (
                not isinstance(token, str)
                or not token.strip()
                or len(token) > 500
                or not token.isprintable()
                or any(character.isspace() for character in token)
            ):
                packages[index]["_partial"] = True
            elif (
                len(packages[index]["vulnerabilities"]) >= _MAX_VULNERABILITIES
                or finding_count >= _MAX_SECURITY_FINDINGS
            ):
                packages[index]["_partial"] = True
            else:
                pending.append((index, token))
    return pending


def installed_security_report(*, max_packages: int = 2_000) -> dict[str, Any]:
    """Query OSV for the exact versions of installed Python distributions.

    The operation is explicit and online. Package code is never imported; only
    local distribution metadata and package names/versions are sent to OSV.
    """
    if type(max_packages) is not int or not 1 <= max_packages <= _MAX_SECURITY_PACKAGES:
        raise ValueError(f"max_packages must be between 1 and {_MAX_SECURITY_PACKAGES}")

    packages, metadata_errors, omitted_metadata = _installed_distributions()
    omitted_packages = max(0, len(packages) - max_packages)
    packages = packages[:max_packages]
    installed = [
        index for index, package in enumerate(packages) if package["status"] == "pending"
    ]
    query_errors = 0
    if installed:
        for start in range(0, len(installed), _MAX_SECURITY_BATCH_SIZE):
            indices = installed[start : start + _MAX_SECURITY_BATCH_SIZE]
            if sum(len(package["vulnerabilities"]) for package in packages) >= (
                _MAX_SECURITY_FINDINGS
            ):
                for index in indices:
                    packages[index]["status"] = "not-queried-limit"
                    packages[index]["_error"] = "global vulnerability report limit reached"
                continue
            queries = [_security_query(packages[index]) for index in indices]
            try:
                status_code, response = _post_osv_json({"queries": queries})
            except (RuntimeError, ValueError) as error:
                for index in indices:
                    packages[index]["status"] = "query-error"
                    packages[index]["_error"] = str(error)[:300]
                query_errors += len(indices)
                continue
            if status_code != 200:
                for index in indices:
                    packages[index]["status"] = "query-error"
                    packages[index]["_error"] = f"OSV returned HTTP {status_code}"
                query_errors += len(indices)
                continue
            try:
                pending = _consume_osv_results(packages, indices, response)
            except ValueError as error:
                for index in indices:
                    packages[index]["status"] = "query-error"
                    packages[index]["_error"] = str(error)[:300]
                query_errors += len(indices)
                continue

            page = 0
            while pending and page < _MAX_SECURITY_PAGES:
                page += 1
                page_indices = [index for index, _ in pending]
                page_queries = [
                    _security_query(packages[index], page_token=token)
                    for index, token in pending
                ]
                try:
                    status_code, response = _post_osv_json({"queries": page_queries})
                except (RuntimeError, ValueError) as error:
                    for index in page_indices:
                        packages[index]["_partial"] = True
                        packages[index]["_error"] = str(error)[:300]
                    pending = []
                    break
                if status_code != 200:
                    for index in page_indices:
                        packages[index]["_partial"] = True
                        packages[index]["_error"] = f"OSV returned HTTP {status_code}"
                    pending = []
                    break
                try:
                    pending = _consume_osv_results(packages, page_indices, response)
                except ValueError as error:
                    for index in page_indices:
                        packages[index]["_partial"] = True
                        packages[index]["_error"] = str(error)[:300]
                    pending = []
                    break
            for index, _ in pending:
                packages[index]["_partial"] = True

    for package in packages:
        if package["status"] == "pending":
            package["status"] = (
                "partial"
                if package["_partial"]
                else "vulnerable"
                if package["vulnerabilities"]
                else "no-vulnerabilities"
            )
        package.pop("_seen_ids")
        package.pop("_partial")
        package_error = package.pop("_error")
        if package_error is not None:
            package["error"] = package_error

    findings = sum(len(package["vulnerabilities"]) for package in packages)
    vulnerable_packages = sum(bool(package["vulnerabilities"]) for package in packages)
    partial_packages = sum(package["status"] == "partial" for package in packages)
    ambiguous_packages = sum(package["status"] == "ambiguous-metadata" for package in packages)
    not_queried_due_to_limit = sum(
        package["status"] == "not-queried-limit" for package in packages
    )
    status = (
        "complete"
        if (
            not query_errors
            and not metadata_errors
            and not omitted_packages
            and not omitted_metadata
            and not partial_packages
            and not ambiguous_packages
            and not not_queried_due_to_limit
        )
        else "partial"
    )
    if not packages:
        status = (
            "partial"
            if metadata_errors or omitted_packages or omitted_metadata
            else "no-packages"
        )
    return {
        "schema": "anshpy.security-audit/v1",
        "schema_version": 1,
        "checked_at": datetime.now(UTC).isoformat(),
        "data_source": "OSV",
        "query_endpoint": _OSV_QUERY_URL,
        "status": status,
        "summary": {
            "installed_packages": len(packages),
            "queried_packages": len(installed) - query_errors - not_queried_due_to_limit,
            "vulnerable_packages": vulnerable_packages,
            "findings": findings,
            "query_errors": query_errors,
            "metadata_errors": metadata_errors,
            "ambiguous_packages": ambiguous_packages,
            "partial_packages": partial_packages,
            "not_queried_due_to_limit": not_queried_due_to_limit,
            "omitted_packages": omitted_packages,
            "omitted_metadata_records": omitted_metadata,
        },
        "packages": packages,
        "note": (
            "Queries target installed PyPI distribution names and versions. OSV uses its "
            "version matching rules; an empty result does not prove a package is secure."
        ),
    }


def _request_json(url: str, *, accept: str = "application/json") -> tuple[int, Any]:
    request = Request(url, headers={"Accept": accept, "User-Agent": _USER_AGENT})
    try:
        with urlopen(request, timeout=10) as response:
            body = response.read(_MAX_RESPONSE_BYTES + 1)
            if len(body) > _MAX_RESPONSE_BYTES:
                raise ValueError("Package index response exceeded the 1 MB safety limit")
            return response.status, json.loads(body)
    except HTTPError as error:
        try:
            body = error.read(_MAX_RESPONSE_BYTES)
        except (HTTPException, OSError):
            body = b""
        try:
            payload: Any = json.loads(body) if body else {}
        except json.JSONDecodeError:
            payload = {}
        return error.code, payload
    except URLError as error:
        raise RuntimeError(f"Could not reach the package index: {error.reason}") from error
    except (HTTPException, OSError) as error:
        raise RuntimeError(f"Could not read a package index response: {error}") from error


def provenance_report(spec: IntegrationSpec) -> dict[str, Any]:
    """Fetch PyPI provenance metadata for up to three latest-release artifacts."""
    if spec.distribution_name is None:
        return {"alias": spec.alias, "available": False, "reason": "standard-library module"}

    project = quote(spec.distribution_name, safe="")
    status, project_data = _request_json(f"https://pypi.org/pypi/{project}/json")
    if status != 200 or not isinstance(project_data, Mapping):
        return {
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "available": False,
            "status_code": status,
            "reason": "project metadata was not available from PyPI",
        }

    info = project_data.get("info")
    urls = project_data.get("urls")
    version = info.get("version") if isinstance(info, Mapping) else None
    if not isinstance(version, str) or not isinstance(urls, list):
        raise RuntimeError("PyPI returned malformed release metadata")

    artifacts: list[dict[str, Any]] = []
    for file_record in urls[:3]:
        if not isinstance(file_record, Mapping):
            continue
        filename = file_record.get("filename")
        if not isinstance(filename, str):
            continue
        encoded_filename = quote(filename, safe="")
        endpoint = (
            f"https://pypi.org/integrity/{project}/{quote(version, safe='')}/"
            f"{encoded_filename}/provenance"
        )
        artifact_status, payload = _request_json(
            endpoint, accept="application/vnd.pypi.integrity.v1+json"
        )
        bundles = payload.get("attestation_bundles", []) if isinstance(payload, Mapping) else []
        publisher_records: list[dict[str, str]] = []
        attestation_count = 0
        if isinstance(bundles, list):
            for bundle in bundles:
                if not isinstance(bundle, Mapping):
                    continue
                attestations = bundle.get("attestations", [])
                if isinstance(attestations, list):
                    attestation_count += len(attestations)
                publisher = bundle.get("publisher")
                if isinstance(publisher, Mapping):
                    publisher_records.append(
                        {
                            key: str(publisher[key])
                            for key in ("kind", "repository", "workflow", "environment")
                            if publisher.get(key)
                        }
                    )
        artifacts.append(
            {
                "filename": filename,
                "status_code": artifact_status,
                "available": artifact_status == 200,
                "attestation_count": attestation_count,
                "publishers": publisher_records,
            }
        )

    provenance_available = any(artifact["available"] for artifact in artifacts)
    return {
        "alias": spec.alias,
        "distribution": spec.distribution_name,
        "version": version,
        "available": provenance_available,
        "pypi_url": f"https://pypi.org/project/{project}/{quote(version, safe='')}/",
        "artifacts": artifacts,
        "cryptographic_verification_performed": False,
        "note": (
            "This reports PyPI provenance metadata; AnshPy does not verify signatures "
            "or attestations."
        ),
    }


def _installed_version(spec: IntegrationSpec) -> tuple[str | None, str]:
    if spec.distribution_name is None:
        return None, "standard-library"
    from importlib import metadata

    try:
        return metadata.version(spec.distribution_name), "installed"
    except metadata.PackageNotFoundError:
        return None, "not-installed"
    except Exception:
        return None, "metadata-error"


def wheel_readiness_report(
    spec: IntegrationSpec,
    *,
    version: str | None = None,
) -> dict[str, Any]:
    """Check PyPI release files against this interpreter's supported wheel tags."""
    if spec.distribution_name is None:
        return {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": None,
            "status": "not-applicable",
            "readiness": "standard-library",
            "compatible_wheels": [],
            "note": "Python's standard library is not distributed as a PyPI wheel.",
        }
    if version is not None and (
        not isinstance(version, str)
        or not version.strip()
        or len(version) > 200
        or not version.isprintable()
        or any(character.isspace() for character in version)
    ):
        return {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "status": "invalid-version",
            "readiness": "unknown",
            "error": "version must be a non-empty printable version string",
        }

    try:
        from packaging.specifiers import InvalidSpecifier, SpecifierSet
        from packaging.tags import sys_tags
        from packaging.utils import (
            InvalidSdistFilename,
            InvalidWheelFilename,
            canonicalize_name,
            parse_sdist_filename,
            parse_wheel_filename,
        )
        from packaging.version import InvalidVersion, Version
    except ImportError:
        return {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "status": "tagging-unavailable",
            "readiness": "unknown",
            "install_hints": [
                "python -m pip install 'anshpy[wheel]'",
                "uv add 'anshpy[wheel]'",
            ],
            "note": "Install AnshPy's optional wheel extra to evaluate interpreter tags.",
        }

    if version is not None:
        target_version = version
        version_source = "requested"
        installed_status = "not-checked"
    else:
        installed_version, installed_status = _installed_version(spec)
        if installed_status == "installed" and installed_version is not None:
            target_version = installed_version
            version_source = "installed"
        else:
            target_version = None
            version_source = "latest-pypi"

    project = quote(spec.distribution_name, safe="")
    if target_version is None:
        status_code, release_data = _request_json(f"https://pypi.org/pypi/{project}/json")
        if status_code != 200 or not isinstance(release_data, Mapping):
            return {
                "schema": "anshpy.wheel-readiness/v1",
                "schema_version": 1,
                "alias": spec.alias,
                "distribution": spec.distribution_name,
                "installed_version_status": installed_status,
                "status": "unavailable",
                "readiness": "unknown",
                "status_code": status_code,
                "error": "PyPI project metadata was unavailable",
            }
        info = release_data.get("info")
        target_version = info.get("version") if isinstance(info, Mapping) else None
        file_records = release_data.get("urls")
    else:
        encoded_version = quote(target_version, safe="")
        status_code, release_data = _request_json(
            f"https://pypi.org/pypi/{project}/{encoded_version}/json"
        )
        info = release_data.get("info") if isinstance(release_data, Mapping) else None
        file_records = release_data.get("urls") if isinstance(release_data, Mapping) else None

    if status_code != 200:
        return {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "target_version": target_version,
            "version_source": version_source,
            "installed_version_status": installed_status,
            "status": "unavailable",
            "readiness": "unknown",
            "status_code": status_code,
            "pypi_url": f"https://pypi.org/project/{project}/",
            "error": "PyPI release metadata was unavailable",
        }
    if not isinstance(target_version, str) or not isinstance(file_records, list):
        return {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "status": "invalid-response",
            "readiness": "unknown",
            "error": "PyPI returned malformed release metadata",
        }

    try:
        target_version_object = Version(target_version)
        python_version = Version(platform.python_version())
        supported_tags = tuple(sys_tags())
    except InvalidVersion as error:
        return {
            "schema": "anshpy.wheel-readiness/v1",
            "schema_version": 1,
            "alias": spec.alias,
            "distribution": spec.distribution_name,
            "target_version": target_version,
            "status": "invalid-response",
            "readiness": "unknown",
            "error": f"Invalid version in package metadata: {error}",
        }
    expected_name = canonicalize_name(spec.distribution_name)
    malformed_files = 0
    truncated_files = max(0, len(file_records) - _MAX_RELEASE_FILES)
    wheel_files = 0
    source_files = 0
    yanked_files = 0
    incompatible_wheels = 0
    python_incompatible_wheels = 0
    compatible_wheel_count = 0
    other_files = 0
    compatible_wheels: list[dict[str, str | None]] = []

    for file_record in file_records[:_MAX_RELEASE_FILES]:
        if not isinstance(file_record, Mapping):
            malformed_files += 1
            continue
        filename = file_record.get("filename")
        package_type = file_record.get("packagetype")
        if (
            not isinstance(filename, str)
            or not filename
            or len(filename) > 255
            or not isinstance(package_type, str)
        ):
            malformed_files += 1
            continue
        yanked = file_record.get("yanked", False)
        if not isinstance(yanked, bool):
            malformed_files += 1
            continue
        requires_python = file_record.get("requires_python")
        if requires_python is not None and not isinstance(requires_python, str):
            malformed_files += 1
            continue
        if requires_python is None:
            supports_current_python = True
        else:
            try:
                supports_current_python = SpecifierSet(requires_python).contains(
                    python_version, prereleases=True
                )
            except InvalidSpecifier:
                malformed_files += 1
                continue

        if package_type == "sdist":
            try:
                source_name, source_version = parse_sdist_filename(filename)
            except InvalidSdistFilename:
                malformed_files += 1
                continue
            if source_name != expected_name or source_version != target_version_object:
                malformed_files += 1
                continue
            if not yanked and supports_current_python:
                source_files += 1
            elif yanked:
                yanked_files += 1
            continue
        if package_type != "bdist_wheel":
            other_files += 1
            continue
        wheel_files += 1
        try:
            wheel_name, wheel_version, _, wheel_tags = parse_wheel_filename(filename)
        except InvalidWheelFilename:
            malformed_files += 1
            continue
        if wheel_name != expected_name or wheel_version != target_version_object:
            malformed_files += 1
            continue
        if yanked:
            yanked_files += 1
            continue
        if not supports_current_python:
            python_incompatible_wheels += 1
            continue
        best_tag = next((tag for tag in supported_tags if tag in wheel_tags), None)
        if best_tag is None:
            incompatible_wheels += 1
            continue
        compatible_wheel_count += 1
        if len(compatible_wheels) < _MAX_COMPATIBLE_WHEELS:
            compatible_wheels.append(
                {
                    "filename": filename,
                    "matched_tag": str(best_tag),
                    "requires_python": requires_python,
                }
            )

    compatible_wheels.sort(key=lambda item: (item["filename"] or "").casefold())
    if compatible_wheels:
        readiness = "compatible-wheel-available"
    elif source_files:
        readiness = "source-build-required"
    elif not file_records:
        readiness = "no-distribution-files"
    else:
        readiness = "no-compatible-wheel"
    status = (
        "partial"
        if malformed_files or truncated_files or installed_status == "metadata-error"
        else "complete"
    )
    return {
        "schema": "anshpy.wheel-readiness/v1",
        "schema_version": 1,
        "alias": spec.alias,
        "distribution": spec.distribution_name,
        "target_version": target_version,
        "version_source": version_source,
        "installed_version_status": installed_status,
        "current_python_version": str(python_version),
        "compatible_tag_count": len(supported_tags),
        "status": status,
        "readiness": readiness,
        "files": {
            "total": len(file_records),
            "wheels": wheel_files,
            "source_distributions": source_files,
            "yanked": yanked_files,
            "platform_incompatible_wheels": incompatible_wheels,
            "python_incompatible_wheels": python_incompatible_wheels,
            "other_files": other_files,
            "malformed": malformed_files,
            "omitted": truncated_files,
        },
        "compatible_wheels": compatible_wheels,
        "compatible_wheel_count": compatible_wheel_count,
        "compatible_wheels_omitted": max(
            0, compatible_wheel_count - len(compatible_wheels)
        ),
        "pypi_url": f"https://pypi.org/project/{project}/{quote(target_version, safe='')}/",
        "note": (
            "This checks release-file tags and Requires-Python for the current interpreter. "
            "It does not resolve dependencies, download files, or guarantee installation."
        ),
    }


def advisory_report(spec: IntegrationSpec) -> dict[str, Any]:
    """Fetch release vulnerability data and provide stable advisory search links."""
    if spec.distribution_name is None:
        return {
            "alias": spec.alias,
            "distribution": None,
            "data_available": False,
            "reason": "standard-library module",
            "vulnerabilities": [],
        }

    project = quote(spec.distribution_name, safe="")
    project_status, project_data = _request_json(f"https://pypi.org/pypi/{project}/json")
    version: str | None = None
    if project_status == 200 and isinstance(project_data, Mapping):
        info = project_data.get("info")
        if isinstance(info, Mapping) and isinstance(info.get("version"), str):
            version = str(info["version"])

    vulnerabilities: list[dict[str, Any]] = []
    status = project_status
    data_available = False
    malformed_records = 0
    truncated_records = 0
    reason: str | None = None
    if version is not None:
        status, release_data = _request_json(
            f"https://pypi.org/pypi/{project}/{quote(version, safe='')}/json"
        )
        if status == 200 and isinstance(release_data, Mapping):
            raw = release_data.get("vulnerabilities")
            if isinstance(raw, list):
                truncated_records = max(0, len(raw) - _MAX_VULNERABILITIES)
                for item in raw[:_MAX_VULNERABILITIES]:
                    if (
                        not isinstance(item, Mapping)
                        or not isinstance(item.get("id"), str)
                        or not item["id"].strip()
                    ):
                        malformed_records += 1
                        continue
                    vulnerability: dict[str, Any] = {"id": item["id"]}
                    for key in ("summary", "link", "withdrawn"):
                        value = item.get(key)
                        if isinstance(value, str):
                            vulnerability[key] = value
                        elif value is not None:
                            malformed_records += 1
                    for key in ("aliases", "fixed_in"):
                        value = item.get(key)
                        if isinstance(value, list) and all(
                            isinstance(entry, str) for entry in value
                        ):
                            vulnerability[key] = value
                        elif value is not None:
                            malformed_records += 1
                    vulnerabilities.append(vulnerability)
                data_available = malformed_records == 0 and truncated_records == 0
                if malformed_records:
                    reason = f"PyPI returned {malformed_records} malformed vulnerability field(s)"
                if truncated_records:
                    reason = (
                        f"PyPI returned more than {_MAX_VULNERABILITIES} vulnerability records; "
                        "the result was truncated"
                    )
            else:
                reason = "PyPI did not include a vulnerability list for this release"
        elif status == 200:
            reason = "PyPI returned malformed release metadata"
        else:
            reason = "PyPI release vulnerability data was unavailable"
    elif project_status == 200:
        reason = "PyPI returned malformed project metadata"
    else:
        reason = "PyPI project metadata was unavailable"

    return {
        "alias": spec.alias,
        "distribution": spec.distribution_name,
        "version": version,
        "status_code": status,
        "data_available": data_available,
        "malformed_records": malformed_records,
        "truncated_records": truncated_records,
        "reason": reason,
        "pypi_url": f"https://pypi.org/project/{project}/",
        "osv_url": f"https://osv.dev/list?q={quote(spec.distribution_name, safe='')}",
        "vulnerabilities": vulnerabilities,
    }
