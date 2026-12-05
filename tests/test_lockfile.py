from __future__ import annotations

import json
from pathlib import Path

import pytest

from anshpy import lockfile
from anshpy.cli import main


def write(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def test_requirements_includes_constraints_markers_and_hashes(tmp_path: Path) -> None:
    write(
        tmp_path / "requirements.txt",
        'requests[security]>=2.31; python_version >= "3.11" --hash=sha256:abc\n'
        "-r extra.in\n-c constraints.txt\n",
    )
    write(tmp_path / "extra.in", "numpy==1.26 \\\n; python_version >= '3.10'\n")
    write(tmp_path / "constraints.txt", "requests<3\n")

    report = lockfile.inspect(tmp_path / "requirements.txt")

    assert report["status"] == "complete"
    assert report["format"] == "requirements"
    requests = next(item for item in report["packages"] if item["name"] == "requests")
    assert requests["catalog_aliases"] == ["requests"]
    assert requests["marker"] == 'python_version >= "3.11"'
    assert requests["hash_algorithms"] == ["sha256"]
    assert requests["hashes_present"] is True
    constraint = next(item for item in report["packages"] if item["role"] == "constraint")
    assert constraint["specifier"] == "<3"
    numpy = next(item for item in report["packages"] if item["name"] == "numpy")
    assert numpy["marker"] == "python_version >= '3.10'"


def test_requirements_remote_escape_and_unsupported_syntax_are_reported(tmp_path: Path) -> None:
    requirements = write(
        tmp_path / "requirements.txt",
        "-r https://example.invalid/requirements.txt\n"
        "-r ../outside.in\n"
        "requests; unknown_marker == 'yes'\n"
        "--pre\n",
    )

    report = lockfile.inspect(requirements)

    assert report["status"] == "partial"
    assert report["package_count"] == 0
    assert any("remote include skipped" in item for item in report["unsupported"])
    assert any("escaped the input directory" in item for item in report["unsupported"])
    assert any("unsupported requirements syntax" in item for item in report["unsupported"])
    assert any("may change resolution" in item for item in report["unsupported"])


def test_requirements_cycle_is_bounded_and_direct_reference_is_redacted(tmp_path: Path) -> None:
    root = write(
        tmp_path / "requirements.txt",
        "-r child.in\nprivate @ git+https://user:secret@example.invalid/repo.git\n",
    )
    write(tmp_path / "child.in", "-r requirements.txt\nrequests==2.32.4\n")

    report = lockfile.inspect(root)
    exported = lockfile.export_requirements(root)
    serialized = json.dumps(report)

    assert any("cycle skipped" in item for item in report["warnings"])
    assert "secret" not in serialized
    assert exported["status"] == "partial"
    assert "private" not in exported["export"]["content"]


def test_pyproject_pep621_optional_groups_and_pep735_includes(tmp_path: Path) -> None:
    path = write(
        tmp_path / "pyproject.toml",
        """
[project]
dependencies = ["requests>=2.31"]

[project.optional-dependencies]
cli = ["click>=8"]

[dependency-groups]
base = ["numpy>=1"]
test = ["pytest~=8.0", {include-group = "base"}]
""",
    )

    report = lockfile.inspect(path)

    assert report["format"] == "pyproject"
    assert {(item["name"], item["group"]) for item in report["packages"]} == {
        ("requests", "default"),
        ("click", "cli"),
        ("numpy", "base"),
        ("pytest", "test"),
        ("numpy", "test"),
    }


@pytest.mark.parametrize(
    "groups",
    [
        'a = [{include-group = "missing"}]',
        'a = [{include-group = "b"}]\nb = [{include-group = "a"}]',
    ],
)
def test_pyproject_rejects_invalid_dependency_group_includes(
    tmp_path: Path,
    groups: str,
) -> None:
    path = write(tmp_path / "pyproject.toml", "[dependency-groups]\n" + groups + "\n")

    with pytest.raises(ValueError):
        lockfile.inspect(path)


def test_poetry_constraints_convert_safely_and_direct_refs_are_omitted(tmp_path: Path) -> None:
    path = write(
        tmp_path / "pyproject.toml",
        """
[tool.poetry.dependencies]
python = "^3.11"
requests = "^2.31.0"
cool-lib = "~1.2.3"
private = { git = "https://user:secret@example.invalid/repo.git", rev = "main" }
unknown = "^1.0 || ^2.0"
""",
    )

    report = lockfile.inspect(path)
    export = lockfile.export_requirements(path)
    lines = export["export"]["content"].splitlines()

    assert report["format"] == "pyproject"
    assert "requests>=2.31.0,<3.0.0" in lines
    assert "cool-lib>=1.2.3,<1.3.0" in lines
    assert not any(line.startswith(("private", "unknown")) for line in lines)
    assert "secret" not in json.dumps(export)
    assert export["status"] == "partial"


def test_pylock_parses_markers_and_artifact_hash_algorithms(tmp_path: Path) -> None:
    path = write(
        tmp_path / "pylock.toml",
        """
lock-version = "1.0"
created-by = "uv 0.6"
dependency-groups = ["dev"]

[[packages]]
name = "requests"
version = "2.32.4"
marker = "dependency_groups == 'dev' and python_version >= '3.11'"

[[packages.wheels]]
name = "requests-2.32.4-py3-none-any.whl"
url = "https://example.invalid/private.whl"
[packages.wheels.hashes]
sha256 = "abc"
""",
    )

    report = lockfile.inspect(path)
    exported = lockfile.export_requirements(path)

    assert report["format"] == "pylock"
    assert report["packages"][0]["hash_algorithms"] == ["sha256"]
    assert report["packages"][0]["marker"].startswith("dependency_groups")
    assert "example.invalid" not in json.dumps(report)
    assert exported["status"] == "partial"
    assert exported["export"]["content"] == ""


def test_pylock_rejects_unknown_schema_version(tmp_path: Path) -> None:
    path = write(
        tmp_path / "pylock.toml",
        'lock-version = "2.0"\ncreated-by = "tool"\npackages = []\n',
    )

    with pytest.raises(ValueError, match="lock-version"):
        lockfile.inspect(path)


def test_uv_resolution_markers_and_multiple_versions_are_contextual(tmp_path: Path) -> None:
    path = write(
        tmp_path / "uv.lock",
        """
version = 1
revision = 3

[[package]]
name = "requests"
version = "2.32.4"
source = { registry = "https://example.invalid/simple" }
resolution-markers = ["sys_platform == 'win32'"]

[[package]]
name = "requests"
version = "2.33.0"
source = { registry = "https://example.invalid/simple" }
resolution-markers = ["sys_platform == 'linux'"]
""",
    )

    report = lockfile.inspect(path)

    assert report["format"] == "uv"
    assert report["package_count"] == 2
    assert report["potential_version_conflicts"]["requests"]["versions"] == [
        "2.32.4",
        "2.33.0",
    ]
    assert "example.invalid" not in json.dumps(report)


def test_poetry_lock_groups_and_hashes(tmp_path: Path) -> None:
    path = write(
        tmp_path / "poetry.lock",
        """
[[package]]
name = "requests"
version = "2.32.4"
description = "HTTP client"
optional = false
python-versions = "*"
groups = ["main", "test"]
files = [{file = "requests.whl", hash = "sha256:abc"}]

[metadata]
lock-version = "2.1"
""",
    )

    report = lockfile.inspect(path)

    assert report["format"] == "poetry"
    assert report["package_count"] == 2
    assert all(item["hashes_present"] for item in report["packages"])
    assert all(item["requires_python"] is None for item in report["packages"])


def test_pipfile_lock_parses_hashes_and_rejects_duplicate_json_keys(tmp_path: Path) -> None:
    path = write(
        tmp_path / "Pipfile.lock",
        json.dumps(
            {
                "_meta": {"pipfile-spec": 6},
                "default": {"requests": {"version": "==2.32.4", "hashes": ["sha256:abc"]}},
                "develop": {},
            }
        ),
    )

    report = lockfile.inspect(path)
    assert report["format"] == "pipfile"
    assert report["packages"][0]["hash_algorithms"] == ["sha256"]
    path.write_text('{"default": {}, "default": {}}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON key"):
        lockfile.inspect(path)


def test_compare_reports_match_missing_metadata_and_multiple_lock_versions(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = write(
        tmp_path / "uv.lock",
        """
version = 1
[[package]]
name = "requests"
version = "2.32.4"
resolution-markers = ["sys_platform == 'win32'"]
[[package]]
name = "requests"
version = "2.33.0"
resolution-markers = ["sys_platform == 'linux'"]
""",
    )
    monkeypatch.setattr(lockfile.metadata, "version", lambda _: "2.32.4")

    report = lockfile.compare(path)

    assert report["comparison"][0]["status"] == "multiple-lock-versions"
    assert report["summary"]["multiple_locked_versions"] == 1
    monkeypatch.setattr(
        lockfile.metadata,
        "version",
        lambda _: (_ for _ in ()).throw(RuntimeError("broken metadata")),
    )
    metadata_error = lockfile.compare(write(tmp_path / "requirements.txt", "requests==2.32.4\n"))
    assert metadata_error["comparison"][0]["status"] == "metadata-error"
    assert metadata_error["comparison"][0]["metadata_error_type"] == "RuntimeError"


def test_requirements_export_reports_losses_without_emitting_invalid_constraints(
    tmp_path: Path,
) -> None:
    path = write(
        tmp_path / "requirements.txt",
        "requests==2.32.4\n"
        "private @ https://user:secret@example.invalid/repo.whl\n"
        "unsupported; extras == 'feature'\n",
    )

    report = lockfile.export_requirements(path)

    assert report["export"]["content"] == "requests==2.32.4\n"
    assert report["export"]["omitted_count"] == 2
    assert report["status"] == "partial"
    assert "secret" not in json.dumps(report)


def test_marker_literal_words_and_hash_characters_are_not_misread_as_syntax(
    tmp_path: Path,
) -> None:
    path = write(
        tmp_path / "requirements.txt",
        'example; platform_version == "extras # literal"\n',
    )

    report = lockfile.export_requirements(path)

    assert report["status"] == "complete"
    assert report["export"]["content"] == ('example; platform_version == "extras # literal"\n')


def test_compare_ignores_constraint_only_package_records(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write(tmp_path / "constraints.txt", "requests==2.32.4\n")
    requirements = write(tmp_path / "requirements.txt", "-c constraints.txt\n")
    monkeypatch.setattr(
        lockfile.metadata,
        "version",
        lambda _: (_ for _ in ()).throw(AssertionError("must skip constraint-only packages")),
    )

    report = lockfile.compare(requirements)

    assert report["comparison"] == []


def test_compare_summary_counts_unpinned_project_dependencies(tmp_path: Path) -> None:
    project = write(
        tmp_path / "pyproject.toml",
        '[project]\ndependencies = ["requests>=2"]\n',
    )

    report = lockfile.compare(project)

    assert report["summary"]["catalog_integrations"] == 1
    assert report["summary"]["not_pinned"] == 1
    assert report["comparison"][0]["status"] == "not-pinned"


def test_lock_cli_inspect_export_compare_and_errors(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = write(tmp_path / "requirements.txt", "requests==2.32.4\n")
    output = tmp_path / "generated.txt"

    result = main(["lock", "inspect", str(source), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["format"] == "requirements"

    result = main(["lock", "export", str(source), "--output", str(output), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert output.read_text(encoding="utf-8") == "requests==2.32.4\n"
    assert report["export"]["output_file"] == str(output)

    monkeypatch.setattr(lockfile.metadata, "version", lambda _: "2.32.4")
    result = main(["lock", "compare", str(source), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["comparison"][0]["status"] == "matches"

    monkeypatch.setattr(lockfile.metadata, "version", lambda _: "2.0.0")
    result = main(["lock", "compare", str(source), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["comparison"][0]["status"] == "version-mismatch"

    result = main(["lock", "inspect", str(tmp_path / "missing.txt"), "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "error"
    assert report["error_type"] == "FileNotFoundError"
