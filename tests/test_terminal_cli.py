from __future__ import annotations

import json
import os
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

import anshpy
from anshpy import _registry, terminal
from anshpy import cli as cli_api
from anshpy.cli import main


def _clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cli_api,
        "doctor_report",
        lambda _manager: {
            "summary": {
                "total": 177,
                "installed": 2,
                "missing": 63,
                "standard_library": 112,
            },
            "dependency_health": None,
        },
    )
    monkeypatch.setattr(
        cli_api,
        "conflicts_report",
        lambda: {
            "schema": "anshpy.conflicts/v1",
            "status": "complete",
            "findings": [],
            "summary": {"findings": 0},
        },
    )


def test_catalog_search_is_offline_and_does_not_read_installation_metadata(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_api.importlib_metadata,
        "version",
        lambda _name: pytest.fail("default catalog search must not read installation metadata"),
    )

    result = main(["catalog", "search", "numerical", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["schema"] == "anshpy.catalog/v1"
    assert report["status"] == "complete"
    assert any(entry["alias"] == "np" for entry in report["entries"])
    assert all(entry["installation_status"] == "not-checked" for entry in report["entries"])


def test_catalog_limit_and_offset_report_pagination(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(
        [
            "catalog",
            "list",
            "--source",
            "standard-library",
            "--limit",
            "3",
            "--offset",
            "4",
            "--json",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["count"] == 3
    assert report["total_count"] == 112
    assert report["pagination"] == {
        "limit": 3,
        "offset": 4,
        "has_more": True,
        "next_offset": 7,
    }


def test_catalog_rejects_non_positive_limit(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["catalog", "list", "--limit", "0"])

    assert error.value.code == 2
    assert "must be greater than zero" in capsys.readouterr().err


def test_cli_unknown_command_and_option_suggest_close_matches(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as command_error:
        main(["catlog"])
    command_stderr = capsys.readouterr().err
    assert command_error.value.code == 2
    assert "did you mean 'catalog'" in command_stderr
    assert "Try: anshpy catalog --help" in command_stderr
    assert command_stderr.count("argument command:") == 1

    with pytest.raises(SystemExit) as option_error:
        main(["catalog", "list", "--pagre", "always"])
    option_stderr = capsys.readouterr().err
    assert option_error.value.code == 2
    assert "did you mean '--pager'" in option_stderr


def test_cli_unknown_nested_action_suggests_help_example(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit) as error:
        main(["catalog", "searh"])

    output = capsys.readouterr().err
    assert error.value.code == 2
    assert "did you mean 'search'" in output
    assert "Try: anshpy catalog search --help" in output


def test_catalog_info_suggests_misspelled_module_and_json_alias(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["catalog", "info", "reqests"])
    output = capsys.readouterr().out
    assert result == 2
    assert "Did you mean: requests?" in output

    result = main(["catalog", "info", "reqests", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert result == 2
    assert payload["suggestions"] == ["requests"]


def test_plan_and_check_include_alias_typo_suggestions(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["plan", "reqests", "--json"])
    plan = json.loads(capsys.readouterr().out)
    assert result == 2
    assert plan["suggestions"] == {"reqests": ["requests"]}

    _clean_environment(monkeypatch)
    result = main(["check", "reqests", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["unknown_names"] == [
        {"query": "reqests", "suggestions": ["requests"]}
    ]


def test_catalog_list_filters_source_tier_and_multiple_tags(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(
        [
            "catalog",
            "list",
            "--source",
            "standard-library",
            "--tier",
            "core",
            "--tag",
            "randomness",
            "--tag",
            "sampling",
            "--json",
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert [entry["alias"] for entry in report["entries"]] == ["random"]
    assert report["filters"]["source_type"] == "standard-library"


def test_catalog_installed_filter_checks_metadata_and_excludes_missing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def version(name: str) -> str:
        if name == "numpy":
            return "2.0.0"
        raise cli_api.importlib_metadata.PackageNotFoundError(name)

    monkeypatch.setattr(cli_api.importlib_metadata, "version", version)

    result = main(["catalog", "list", "--source", "third-party", "--installed", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert [entry["alias"] for entry in report["entries"]] == ["np"]
    assert report["entries"][0]["installed_version"] == "2.0.0"


def test_catalog_missing_filter_only_returns_third_party_packages(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_api.importlib_metadata,
        "version",
        lambda name: (_ for _ in ()).throw(
            cli_api.importlib_metadata.PackageNotFoundError(name)
        ),
    )

    result = main(["catalog", "list", "--missing", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["count"] == 65
    assert all(entry["source_type"] == "third-party" for entry in report["entries"])
    assert all(entry["installation_status"] == "not-installed" for entry in report["entries"])


def test_catalog_info_accepts_distribution_name_and_reports_version(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli_api.importlib_metadata, "version", lambda _name: "2.34.0")

    result = main(["catalog", "info", "requests", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["entry"]["alias"] == "requests"
    assert report["entry"]["installed_version"] == "2.34.0"


def test_catalog_metadata_failure_is_reported_as_partial(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_api.importlib_metadata,
        "version",
        lambda _name: (_ for _ in ()).throw(OSError("metadata unavailable")),
    )

    result = main(["catalog", "info", "requests", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "partial"
    assert report["entry"]["installation_error"] == "metadata unavailable"


def test_catalog_installed_filter_preserves_metadata_incompleteness(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_api.importlib_metadata,
        "version",
        lambda _name: (_ for _ in ()).throw(OSError("metadata unavailable")),
    )

    result = main(["catalog", "list", "--source", "third-party", "--installed", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "partial"
    assert report["entries"] == []
    assert report["metadata_errors"]


def test_check_passes_for_installed_stdlib_alias_without_importing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clean_environment(monkeypatch)
    monkeypatch.setattr(
        cli_api,
        "_catalog_installation",
        lambda _spec: ("standard-library", None, None),
    )

    result = main(["check", "random", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["status"] == "passed"
    assert report["imports_attempted"] is False
    assert report["network_accessed"] is False
    assert report["required_integrations"][0]["alias"] == "random"
    assert "integrations" not in report["environment"]


def test_check_fails_when_required_integration_is_missing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clean_environment(monkeypatch)
    monkeypatch.setattr(
        cli_api,
        "_catalog_installation",
        lambda _spec: ("not-installed", None, None),
    )

    result = main(["check", "torch", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["status"] == "failed"
    assert report["summary"]["missing_required"] == 1


def test_check_reports_unknown_names_and_suggestions(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clean_environment(monkeypatch)

    result = main(["check", "scikit-learn", "not-a-package", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["required_integrations"][0]["alias"] == "sklearn"
    assert report["unknown_names"][0]["suggestions"] == []


def test_check_uses_partial_exit_code_when_coverage_is_incomplete(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clean_environment(monkeypatch)
    monkeypatch.setattr(
        cli_api,
        "conflicts_report",
        lambda: {
            "schema": "anshpy.conflicts/v1",
            "status": "partial",
            "findings": [],
            "summary": {"findings": 0},
        },
    )

    result = main(["check", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "partial"
    assert report["ok"] is False


def test_check_reports_unavailable_package_manager_as_partial(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_api,
        "doctor_report",
        lambda _manager: {
            "summary": {
                "total": 177,
                "installed": 2,
                "missing": 63,
                "standard_library": 112,
            },
            "dependency_health": {
                "manager": "uv",
                "status": "unavailable",
                "stdout": "",
                "stderr": "uv not found",
            },
        },
    )
    monkeypatch.setattr(
        cli_api,
        "conflicts_report",
        lambda: {
            "schema": "anshpy.conflicts/v1",
            "status": "complete",
            "findings": [],
            "summary": {"findings": 0},
        },
    )

    result = main(["check", "--check", "uv", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "partial"
    assert "package manager check was unavailable" in report["summary"]["incomplete_checks"][0]


def test_check_includes_active_policy_and_fails_on_policy_violation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _clean_environment(monkeypatch)
    monkeypatch.setattr(
        cli_api,
        "_catalog_installation",
        lambda _spec: ("standard-library", None, None),
    )
    monkeypatch.setattr(
        cli_api.policy_api,
        "check",
        lambda aliases, *, config_path: {
            "schema": "anshpy.policy-check/v1",
            "status": "failed",
            "profile": "strict",
            "summary": {"selected": len(aliases), "compliant": 0, "failed": len(aliases)},
            "results": [
                {
                    "requested_alias": alias,
                    "violations": [{"code": "test-policy", "message": "policy rejected"}],
                }
                for alias in aliases
            ],
        },
    )

    result = main(["check", "random", "--policy", "--policy-config", "custom.toml", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 1
    assert report["status"] == "failed"
    assert report["policy"]["profile"] == "strict"
    assert report["summary"]["issues"]


def test_check_requires_names_for_policy_evaluation(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["check", "--policy", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["status"] == "error"
    assert "at least one" in report["error"]


def test_init_creates_runnable_script_and_refuses_overwrite_by_default(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["init", str(tmp_path), "--json"])
    created = json.loads(capsys.readouterr().out)
    target = tmp_path / "anshpy_demo.py"
    assert result == 0
    assert created["created"] is True
    assert "import anshpy as up" in target.read_text(encoding="utf-8")
    compile(target.read_text(encoding="utf-8"), str(target), "exec")

    result = main(["init", str(tmp_path), "--json"])
    refused = json.loads(capsys.readouterr().out)
    assert result == 2
    assert refused["created"] is False
    assert "--force" in refused["error"]


def test_init_force_replaces_script_and_generated_example_runs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main(["init", str(tmp_path)])
    capsys.readouterr()
    target = tmp_path / "anshpy_demo.py"
    target.write_text("raise SystemExit(99)\n", encoding="utf-8")

    result = main(["init", str(tmp_path), "--force"])
    capsys.readouterr()
    assert result == 0
    runpy.run_path(str(target), run_name="__main__")
    assert "Your dice roll:" in capsys.readouterr().out


def test_init_reports_directory_path_that_is_a_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "file"
    target.write_text("content", encoding="utf-8")

    result = main(["init", str(target), "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["error_type"] == "NotADirectoryError"


def test_init_existing_file_message_is_actionable(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "anshpy_demo.py"
    target.write_text("user data\n", encoding="utf-8")

    result = main(["init", str(tmp_path)])

    output = capsys.readouterr().out
    assert result == 2
    assert str(target) in output
    assert "--force" in output
    assert target.read_text(encoding="utf-8") == "user data\n"


def test_init_project_template_is_runnable_and_transactional_on_conflicts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "my AnshPy app"
    project.mkdir()
    (project / "README.md").write_text("keep this file\n", encoding="utf-8")

    result = main(["init", str(project), "--template", "project", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert (project / "README.md").read_text(encoding="utf-8") == "keep this file\n"
    assert not (project / "main.py").exists()
    assert "--force" in report["error"]

    result = main(["init", str(project), "--template", "project", "--force", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert len(report["paths"]) == 4
    metadata = __import__("tomllib").loads((project / "pyproject.toml").read_text(encoding="utf-8"))
    assert metadata["project"]["name"] == "my-anshpy-app"
    assert "AnshPy is not installed automatically" in (project / "README.md").read_text(
        encoding="utf-8"
    )
    runpy.run_path(str(project / "main.py"), run_name="__main__")
    assert "Your dice roll:" in capsys.readouterr().out


def test_init_package_template_runs_as_module_and_passes_generated_tests(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "my AnshPy app"

    result = main(["init", str(project), "--template", "package", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["created"] is True
    assert report["template"] == "package"
    assert len(report["paths"]) == 8

    metadata = __import__("tomllib").loads(
        (project / "pyproject.toml").read_text(encoding="utf-8")
    )
    assert metadata["project"]["name"] == "my-anshpy-app"
    assert metadata["project"]["dependencies"] == ["anshpy>=0.1"]
    assert metadata["project"]["scripts"]["my-anshpy-app"] == "my_anshpy_app.cli:main"
    assert (project / "src" / "my_anshpy_app" / "__main__.py").is_file()
    assert (project / ".github" / "workflows" / "tests.yml").is_file()

    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(project / "src") + os.pathsep + environment.get(
        "PYTHONPATH", ""
    )
    run = subprocess.run(
        [cli_api.sys.executable, "-m", "my_anshpy_app"],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith("Your dice roll: ")
    assert int(run.stdout.rsplit(" ", 1)[1]) in range(1, 7)

    generated_tests = subprocess.run(
        [cli_api.sys.executable, "-m", "pytest", "-q"],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert generated_tests.returncode == 0, generated_tests.stdout + generated_tests.stderr
    assert "1 passed" in generated_tests.stdout


def test_init_package_refuses_nested_conflict_without_partial_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "cool project"
    existing = project / "src" / "cool_project" / "cli.py"
    existing.parent.mkdir(parents=True)
    existing.write_text("keep this file\n", encoding="utf-8")

    result = main(["init", str(project), "--template", "package", "--json"])
    report = json.loads(capsys.readouterr().out)
    assert result == 2
    assert report["created"] is False
    assert existing.read_text(encoding="utf-8") == "keep this file\n"
    assert not (project / "pyproject.toml").exists()


def test_init_package_rolls_back_nested_files_and_directories_on_commit_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "new-package"
    project.mkdir()
    replace = cli_api.os.replace

    def fail_nested_commit(
        source: os.PathLike[str] | str, destination: os.PathLike[str] | str
    ) -> None:
        source_path = Path(source)
        destination_path = Path(destination)
        if "new" in source_path.parts and destination_path.name == "__main__.py":
            raise OSError("simulated package commit failure")
        replace(source, destination)

    monkeypatch.setattr(cli_api.os, "replace", fail_nested_commit)
    result = main(["init", str(project), "--template", "package", "--force"])
    output = capsys.readouterr().out

    assert result == 2
    assert "simulated package commit failure" in output
    assert list(project.iterdir()) == []


def test_generated_file_writer_rejects_paths_outside_target_directory(
    tmp_path: Path,
) -> None:
    project = tmp_path / "project"
    project.mkdir()

    with pytest.raises(ValueError, match="must stay inside"):
        cli_api._write_generated_files(
            project, {"../outside.txt": "must not be written\n"}, force=False
        )

    with pytest.raises(ValueError, match="must stay inside"):
        cli_api._write_generated_files(
            project, {r"nested\..\outside.txt": "must not be written\n"}, force=True
        )

    assert not (tmp_path / "outside.txt").exists()
    assert list(project.iterdir()) == []


def test_init_project_force_rolls_back_files_when_commit_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    originals = {
        "main.py": "old main\n",
        "pyproject.toml": "old metadata\n",
        "README.md": "old readme\n",
        ".gitignore": "old ignore\n",
    }
    for name, content in originals.items():
        (project / name).write_text(content, encoding="utf-8")

    replace = cli_api.os.replace

    def fail_pyproject_commit(
        source: os.PathLike[str] | str, destination: os.PathLike[str] | str
    ) -> None:
        source_path = Path(source)
        destination_path = Path(destination)
        if source_path.parent.name == "new" and destination_path.name == "pyproject.toml":
            raise OSError("simulated commit failure")
        replace(source, destination)

    monkeypatch.setattr(cli_api.os, "replace", fail_pyproject_commit)
    result = main(["init", str(project), "--template", "project", "--force"])

    output = capsys.readouterr().out
    assert result == 2
    assert "simulated commit failure" in output
    assert {name: (project / name).read_text(encoding="utf-8") for name in originals} == originals


def test_init_keeps_recovery_files_if_rollback_itself_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text("old metadata\n", encoding="utf-8")
    (project / "README.md").write_text("old readme\n", encoding="utf-8")

    replace = cli_api.os.replace

    def fail_commit_and_readme_restore(
        source: os.PathLike[str] | str, destination: os.PathLike[str] | str
    ) -> None:
        source_path = Path(source)
        destination_path = Path(destination)
        if source_path.parent.name == "new" and destination_path.name == "pyproject.toml":
            raise OSError("simulated commit failure")
        if source_path.parent.name == "backup" and destination_path.name == "README.md":
            raise OSError("simulated rollback failure")
        replace(source, destination)

    monkeypatch.setattr(cli_api.os, "replace", fail_commit_and_readme_restore)
    result = main(["init", str(project), "--template", "project", "--force"])

    output = capsys.readouterr().out
    assert result == 2
    assert "recovery files were retained at" in output
    recovery_dir = Path(output.split("recovery files were retained at ", 1)[1].strip())
    assert recovery_dir.is_dir()
    assert (recovery_dir / "backup" / "2").read_text(encoding="utf-8") == "old readme\n"


@pytest.mark.parametrize("shell", ("bash", "zsh", "fish", "powershell"))
def test_completion_script_covers_cli_commands_and_catalog_aliases(
    shell: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["completion", shell])
    script = capsys.readouterr().out

    assert result == 0
    assert "catalog" in script
    assert "repl" in script
    assert "anshpy" in script
    assert "random" in script
    command_action = next(
        action
        for action in cli_api._parser()._actions
        if isinstance(action, cli_api.argparse._SubParsersAction)
    )
    assert all(command in script for command in command_action.choices)
    if shell == "powershell":
        assert "-join [Environment]::NewLine" in script


@pytest.mark.parametrize("shell", ("bash", "zsh", "fish", "powershell"))
def test_completion_suggests_every_parser_option_and_nested_action(
    shell: str,
) -> None:
    parser = cli_api._parser()
    root_action = next(
        action
        for action in parser._actions
        if isinstance(action, cli_api.argparse._SubParsersAction)
    )
    script = terminal.completion_script(
        shell,
        commands=tuple(sorted(root_action.choices)),
        aliases=tuple(sorted(_registry.INTEGRATIONS)),
        categories=tuple(sorted(_registry.CATEGORIES)),
    )
    option_names: set[str] = set()
    nested_actions: set[str] = set()

    def collect(parser_node: cli_api.argparse.ArgumentParser) -> None:
        for action in parser_node._actions:
            option_names.update(
                option for option in action.option_strings if option.startswith("--")
            )
            if isinstance(action, cli_api.argparse._SubParsersAction):
                nested_actions.update(action.choices)
                for child in action.choices.values():
                    collect(child)

    collect(parser)
    rendered_options = (
        {option: f"-l {option[2:]}" for option in option_names}
        if shell == "fish"
        else {option: option for option in option_names}
    )
    missing_options = sorted(
        option for option in option_names if rendered_options[option] not in script
    )
    missing_actions = sorted(action for action in nested_actions if action not in script)
    assert not missing_options, f"{shell} completion omits options: {missing_options}"
    assert not missing_actions, f"{shell} completion omits actions: {missing_actions}"


def test_completion_can_be_saved_without_overwriting_existing_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "completions" / "anshpy.ps1"

    result = main(["completion", "powershell", "--output", str(target)])
    success = capsys.readouterr().out
    assert result == 0
    assert "Saved powershell completion script" in success
    saved_script = target.read_text(encoding="utf-8")
    assert "Register-ArgumentCompleter" in saved_script

    result = main(["completion", "powershell", "--output", str(target)])
    error = capsys.readouterr().err
    assert result == 2
    assert "already exist" in error
    assert target.read_text(encoding="utf-8") == saved_script

    target.write_text("manual content\n", encoding="utf-8")
    result = main(["completion", "powershell", "--output", str(target), "--force"])
    capsys.readouterr()
    assert result == 0
    assert target.read_text(encoding="utf-8") == saved_script


def test_completion_install_remove_is_idempotent_and_preserves_profile_content(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    profile = home / ".bashrc"
    original = "export KEEP_ME=1\n"
    profile.write_text(original, encoding="utf-8")
    environment = {"XDG_CONFIG_HOME": str(home / ".config")}
    script = terminal.completion_script(
        "bash", commands=("catalog",), aliases=("random",), categories=("stdlib",)
    )

    target, profile_path = terminal.install_completion(
        "bash", script, home=home, environ=environment, windows=False
    )
    first_profile = profile.read_text(encoding="utf-8")
    assert target.read_text(encoding="utf-8") == script
    assert profile_path == profile
    assert first_profile.startswith(original)
    assert first_profile.count("# >>> AnshPy completion (bash) >>>") == 1
    assert str(target) in first_profile

    terminal.install_completion(
        "bash", script, home=home, environ=environment, windows=False
    )
    assert profile.read_text(encoding="utf-8") == first_profile

    removed_target, removed_profile, changed = terminal.remove_completion(
        "bash", home=home, environ=environment, windows=False
    )
    assert removed_target == target
    assert removed_profile == profile
    assert changed is True
    assert not target.exists()
    assert profile.read_text(encoding="utf-8") == original

    _, _, changed_again = terminal.remove_completion(
        "bash", home=home, environ=environment, windows=False
    )
    assert changed_again is False


def test_completion_remove_refuses_unmanaged_file_without_editing_profile(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    environment = {"XDG_CONFIG_HOME": str(home / ".config")}
    target, profile = terminal.install_completion(
        "zsh",
        terminal.completion_script("zsh", commands=(), aliases=(), categories=()),
        home=home,
        environ=environment,
        windows=False,
    )
    assert profile is not None
    before = profile.read_text(encoding="utf-8")
    target.write_text("user-owned file\n", encoding="utf-8")

    with pytest.raises(ValueError, match="unmanaged completion file"):
        terminal.remove_completion("zsh", home=home, environ=environment, windows=False)

    assert profile.read_text(encoding="utf-8") == before
    assert target.read_text(encoding="utf-8") == "user-owned file\n"


def test_completion_remove_restores_profile_when_file_deletion_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    home = tmp_path / "home"
    environment = {"XDG_CONFIG_HOME": str(home / ".config")}
    target, profile = terminal.install_completion(
        "bash",
        terminal.completion_script("bash", commands=(), aliases=(), categories=()),
        home=home,
        environ=environment,
        windows=False,
    )
    assert profile is not None
    original_profile = profile.read_text(encoding="utf-8")
    unlink = Path.unlink

    def fail_completion_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == target:
            raise PermissionError("simulated locked completion file")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_completion_unlink)
    with pytest.raises(PermissionError, match="simulated locked"):
        terminal.remove_completion("bash", home=home, environ=environment, windows=False)

    assert profile.read_text(encoding="utf-8") == original_profile
    assert target.is_file()


def test_completion_install_rolls_back_when_profile_markers_are_invalid(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    environment = {"XDG_CONFIG_HOME": str(home / ".config")}
    old_script = terminal.completion_script(
        "bash", commands=("old",), aliases=(), categories=()
    )
    target, profile = terminal.install_completion(
        "bash", old_script, home=home, environ=environment, windows=False
    )
    assert profile is not None
    profile.write_text(
        profile.read_text(encoding="utf-8") + "# >>> AnshPy completion (bash) >>>\n",
        encoding="utf-8",
    )
    before = profile.read_text(encoding="utf-8")
    new_script = terminal.completion_script(
        "bash", commands=("new",), aliases=(), categories=()
    )

    with pytest.raises(ValueError, match="malformed or duplicate"):
        terminal.install_completion(
            "bash", new_script, home=home, environ=environment, windows=False
        )

    assert target.read_text(encoding="utf-8") == old_script
    assert profile.read_text(encoding="utf-8") == before


def test_fish_completion_installs_without_a_profile_and_rejects_profile(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    environment = {"XDG_CONFIG_HOME": str(home / ".config")}
    script = terminal.completion_script("fish", commands=(), aliases=(), categories=())

    target, profile = terminal.install_completion(
        "fish", script, home=home, environ=environment, windows=False
    )
    assert target == home / ".config" / "fish" / "completions" / "anshpy.fish"
    assert profile is None
    assert target.read_text(encoding="utf-8") == script
    with pytest.raises(ValueError, match="--profile is not used"):
        terminal.remove_completion(
            "fish", profile=home / ".config" / "fish" / "config.fish",
            home=home, environ=environment, windows=False,
        )


def test_completion_install_and_remove_cli_dispatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile = tmp_path / "custom-profile.ps1"
    config_root = tmp_path / "config"
    monkeypatch.setenv("APPDATA", str(config_root))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config_root))
    result = main(["completion", "install", "powershell", "--profile", str(profile)])
    output = capsys.readouterr().out
    assert result == 0
    assert "Installed powershell completion" in output
    assert str(profile) in output
    vendor_directory = "AnshPy" if os.name == "nt" else "anshpy"
    target = config_root / vendor_directory / "completions" / "anshpy-completion.ps1"
    assert target.is_file()
    assert ". '" + str(target) + "'" in profile.read_text(encoding="utf-8")

    result = main(["completion", "install", "powershell", "--profile", str(profile)])
    capsys.readouterr()
    assert result == 0
    assert profile.read_text(encoding="utf-8").count(
        "# >>> AnshPy completion (powershell) >>>"
    ) == 1

    result = main(["completion", "remove", "powershell", "--profile", str(profile)])
    output = capsys.readouterr().out
    assert result == 0
    assert "Removed powershell completion" in output
    assert str(profile) in output
    assert not target.exists()
    assert profile.read_text(encoding="utf-8") == ""


def test_quiet_does_not_suppress_completion_code(capsys: pytest.CaptureFixture[str]) -> None:
    result = main(["completion", "bash", "--quiet"])

    script = capsys.readouterr().out
    assert result == 0
    assert "complete -F _anshpy_complete anshpy" in script


@pytest.mark.parametrize("shell", ("bash", "zsh", "fish", "powershell"))
def test_completion_shell_syntax_when_shell_runtime_is_available(
    shell: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if shell == "powershell":
        executable = shutil.which("pwsh") or shutil.which("powershell.exe")
    else:
        executable = shutil.which(shell)
    if executable is None:
        pytest.skip(f"{shell} is not installed")
    result = main(["completion", shell])
    script = capsys.readouterr().out
    assert result == 0
    script_path = tmp_path / f"anshpy.{shell}"
    script_path.write_text(script, encoding="utf-8")
    if shell in {"bash", "zsh", "fish"}:
        runtime = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        if runtime.returncode != 0:
            pytest.skip(f"{shell} launcher is present but no usable runtime is available")
        syntax_arguments = {
            "bash": ["-n", str(script_path)],
            "zsh": ["-n", str(script_path)],
            "fish": ["--no-execute", str(script_path)],
        }[shell]
        validation = subprocess.run(
            [executable, *syntax_arguments],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    else:
        validator = tmp_path / "validate.ps1"
        validator.write_text(
            "$tokens = $null\n$errors = $null\n"
            "[System.Management.Automation.Language.Parser]::ParseFile("
            "$args[0], [ref]$tokens, [ref]$errors) | Out-Null\n"
            "if ($errors.Count -gt 0) { $errors | Format-List; exit 1 }\n",
            encoding="utf-8",
        )
        validation = subprocess.run(
            [executable, "-NoProfile", "-File", str(validator), str(script_path)],
            capture_output=True,
            text=True,
            check=False,
                timeout=15,
        )
    assert validation.returncode == 0, validation.stdout + validation.stderr


def test_global_json_and_quiet_controls_work_before_and_after_commands(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["--json", "catalog", "info", "random"])
    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["entry"]["alias"] == "random"

    result = main(["catalog", "info", "random", "--quiet"])
    assert result == 0
    assert capsys.readouterr().out == ""

    _clean_environment(monkeypatch)
    result = main(["--quiet", "check", "not-a-package"])
    output = capsys.readouterr()
    assert result == 1
    assert output.out == ""
    assert "Unknown integration" in output.err


def test_no_color_is_accepted_and_plain_text_stays_uncolored(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["catalog", "info", "random", "--no-color"])
    output = capsys.readouterr().out
    assert result == 0
    assert "\x1b" not in output


def test_completion_renderer_rejects_unsupported_shell() -> None:
    with pytest.raises(ValueError, match="unsupported shell"):
        terminal.completion_script("cmd", commands=(), aliases=(), categories=())


def test_repl_exposes_up_and_displays_actionable_example(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def interact(self: object, *, banner: str, exitmsg: str) -> None:
        seen["namespace"] = self.locals  # type: ignore[attr-defined]
        seen["banner"] = banner
        seen["exitmsg"] = exitmsg

    monkeypatch.setattr(terminal.code.InteractiveConsole, "interact", interact)

    terminal.run_repl()

    namespace = seen["namespace"]
    assert isinstance(namespace, dict)
    assert namespace["up"].__name__ == "anshpy"
    assert "up.random.randint(1, 6)" in seen["banner"]
    assert seen["exitmsg"] == "Leaving AnshPy shell."


def test_repl_quiet_mode_suppresses_custom_banner(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}
    monkeypatch.setattr(
        terminal.code.InteractiveConsole,
        "interact",
        lambda self, *, banner, exitmsg: seen.update(banner=banner),
    )

    terminal.run_repl(quiet=True)

    assert seen["banner"] == ""


def test_repl_history_uses_user_state_directory(tmp_path: Path) -> None:
    windows_history = terminal._repl_history_path(
        windows=True,
        environ={"LOCALAPPDATA": str(tmp_path)},
        home=tmp_path,
    )
    unix_history = terminal._repl_history_path(
        windows=False,
        environ={"XDG_STATE_HOME": str(tmp_path / "state")},
        home=tmp_path,
    )

    assert windows_history == tmp_path / "anshpy" / "repl-history"
    assert unix_history == tmp_path / "state" / "anshpy" / "repl-history"


def test_repl_completes_anshpy_aliases_and_module_members() -> None:
    pytest.importorskip("prompt_toolkit")
    from prompt_toolkit.document import Document

    import anshpy

    completer = terminal._build_repl_completer({"up": anshpy})
    aliases = {item.text for item in completer.get_completions(Document("up.ra"), None)}
    members = {
        item.text for item in completer.get_completions(Document("up.random.ra"), None)
    }

    assert "up.random" in aliases
    assert any(item.startswith("up.random.rand") for item in members)


def test_prompt_toolkit_repl_persists_history_and_runs_multiline_code(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pytest.importorskip("prompt_toolkit")
    from prompt_toolkit.history import FileHistory

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    seen: dict[str, object] = {}
    prompts: list[str] = []
    source_lines = iter(("if True:", "    print('block complete')", ""))

    class FakePromptSession:
        def __init__(self, **options: object) -> None:
            seen.update(options)

        def prompt(self, prompt: str) -> str:
            prompts.append(prompt)
            try:
                return next(source_lines)
            except StopIteration as error:
                raise EOFError from error

    terminal._run_prompt_toolkit_repl(
        {"up": anshpy},
        quiet=True,
        session_factory=FakePromptSession,
    )

    output = capsys.readouterr().out
    assert isinstance(seen["history"], FileHistory)
    assert hasattr(seen["completer"], "get_completions")
    assert seen["complete_while_typing"] is False
    assert prompts == [">>> ", "... ", "... ", ">>> "]
    assert "block complete" in output
    assert "Leaving AnshPy shell." in output


def test_completion_generation_stays_in_sync_with_parser_commands() -> None:
    parser = cli_api._parser()
    command_action = next(
        action
        for action in parser._actions
        if isinstance(action, cli_api.argparse._SubParsersAction)
    )
    script = terminal.completion_script(
        "bash",
        commands=tuple(sorted(command_action.choices)),
        aliases=tuple(sorted(_registry.INTEGRATIONS)),
        categories=tuple(sorted(_registry.CATEGORIES)),
    )

    assert "check" in command_action.choices
    assert "complete" in script


def test_plan_renders_copy_ready_powershell_and_posix_commands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(["plan", "httpx", "--manager", "both", "--shell", "powershell", "--json"])

    report = json.loads(capsys.readouterr().out)
    assert result == 0
    assert report["commands"]["pip"] == "python -m pip install httpx"
    assert report["shell_commands"]["pip"] == "& 'python' '-m' 'pip' 'install' 'httpx'"
    assert report["shell_commands"]["uv"] == "& 'uv' 'add' 'httpx'"


def test_catalog_pager_activates_for_long_tty_output(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeTerminal:
        def isatty(self) -> bool:
            return True

    paged: list[str] = []
    monkeypatch.setattr(cli_api.sys, "stdout", FakeTerminal())
    monkeypatch.setattr(
        cli_api.shutil,
        "get_terminal_size",
        lambda *, fallback: os.terminal_size((80, 1)),
    )
    monkeypatch.setattr(cli_api.pydoc, "pager", paged.append)

    cli_api._display_catalog_text("one\ntwo\n", pager="auto", quiet=False)

    assert paged == ["one\ntwo\n"]


def test_catalog_pager_always_overrides_non_tty_output(monkeypatch: pytest.MonkeyPatch) -> None:
    class RedirectedOutput:
        def isatty(self) -> bool:
            return False

    paged: list[str] = []
    monkeypatch.setattr(cli_api.sys, "stdout", RedirectedOutput())
    monkeypatch.setattr(cli_api.pydoc, "pager", paged.append)

    cli_api._display_catalog_text("catalog\n", pager="always", quiet=False)

    assert paged == ["catalog\n"]
