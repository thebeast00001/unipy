"""Terminal helpers for the AnshPy command-line interface."""

from __future__ import annotations

import code
import os
import rlcompleter
import shlex
import stat
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any


def _repl_history_path(
    *,
    windows: bool | None = None,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return AnshPy's per-user persistent REPL history file."""
    environment = os.environ if environ is None else environ
    user_home = Path.home() if home is None else home
    use_windows_paths = os.name == "nt" if windows is None else windows
    if use_windows_paths:
        state_root = Path(
            environment.get("LOCALAPPDATA") or user_home / "AppData" / "Local"
        )
    else:
        state_root = Path(
            environment.get("XDG_STATE_HOME") or user_home / ".local" / "state"
        )
    return state_root / "anshpy" / "repl-history"


def _build_repl_completer(namespace: dict[str, object]) -> Any:
    """Build a prompt-toolkit adapter for Python's namespace completer."""
    from prompt_toolkit.completion import Completer, Completion

    class AnshPyCompleter(Completer):
        def __init__(self) -> None:
            self._completer = rlcompleter.Completer(namespace)

        def get_completions(self, document: Any, complete_event: Any) -> Any:
            text = document.text_before_cursor
            seen: set[str] = set()
            state = 0
            while True:
                candidate = self._completer.complete(text, state)
                if candidate is None:
                    break
                state += 1
                if candidate.startswith(text) and candidate not in seen:
                    seen.add(candidate)
                    yield Completion(candidate, start_position=-len(text))

    return AnshPyCompleter()


def _run_prompt_toolkit_repl(
    namespace: dict[str, object],
    *,
    quiet: bool,
    session_factory: Callable[..., Any] | None = None,
) -> None:
    """Run a line-oriented Python REPL with persistent history and completion."""
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory, InMemoryHistory

    history_path = _repl_history_path()
    try:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history: Any = FileHistory(str(history_path))
    except OSError as error:
        history = InMemoryHistory()
        print(f"AnshPy history is unavailable: {error}", file=sys.stderr)

    factory = session_factory or PromptSession
    session: Any = factory(
        history=history,
        completer=_build_repl_completer(namespace),
        complete_while_typing=False,
        enable_history_search=True,
    )
    if not quiet:
        print("AnshPy shell: `up` is ready. Try `up.random.randint(1, 6)`.\n")

    console = code.InteractiveConsole(namespace)
    more = False
    try:
        while True:
            prompt = "... " if more else ">>> "
            try:
                line = session.prompt(prompt)
            except KeyboardInterrupt:
                console.resetbuffer()
                more = False
                print("^C")
                continue
            except EOFError:
                break
            more = console.push(line)
    finally:
        print("Leaving AnshPy shell.")


def run_repl(*, quiet: bool = False) -> None:
    """Start a Python console with ``up`` bound to the AnshPy namespace."""
    import anshpy as up

    namespace: dict[str, object] = {"up": up, "__name__": "__main__"}
    banner = "" if quiet else "AnshPy shell: `up` is ready. Try `up.random.randint(1, 6)`.\n"
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            _run_prompt_toolkit_repl(namespace, quiet=quiet)
            return
        except ImportError:
            if not quiet:
                banner += "Enhanced editing is unavailable; install AnshPy with the [repl] extra.\n"
    code.InteractiveConsole(namespace).interact(banner=banner, exitmsg="Leaving AnshPy shell.")


def _completion_paths(
    shell: str,
    *,
    profile: str | Path | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    windows: bool | None = None,
) -> tuple[Path, Path | None]:
    """Return the generated script path and the shell startup file, if any."""
    environment = os.environ if environ is None else environ
    user_home = Path.home() if home is None else home
    use_windows_paths = os.name == "nt" if windows is None else windows
    if use_windows_paths:
        config_root = Path(environment.get("APPDATA") or user_home / "AppData" / "Roaming")
    else:
        config_root = Path(
            environment.get("XDG_CONFIG_HOME") or user_home / ".config"
        )

    if shell == "fish":
        target = config_root / "fish" / "completions" / "anshpy.fish"
        profile_path = None
    else:
        suffix = {
            "bash": "bash",
            "zsh": "zsh",
            "powershell": "ps1",
        }.get(shell)
        if suffix is None:
            raise ValueError(f"unsupported shell {shell!r}")
        if use_windows_paths:
            target_root = config_root / "AnshPy" / "completions"
        else:
            target_root = config_root / "anshpy" / "completions"
        target = target_root / f"anshpy-completion.{suffix}"

        default_profiles = {
            "bash": user_home / ".bashrc",
            "zsh": user_home / ".zshrc",
            "powershell": (
                user_home
                / ("Documents/PowerShell" if use_windows_paths else ".config/powershell")
                / "Microsoft.PowerShell_profile.ps1"
            ),
        }
        profile_path = Path(profile) if profile is not None else default_profiles[shell]
    if profile is not None and shell == "fish":
        raise ValueError(
            "Fish loads completion files from its completions directory; --profile is not used"
        )
    return target, profile_path


def _profile_block(shell: str, script_path: Path) -> tuple[str, str, str]:
    start = f"# >>> AnshPy completion ({shell}) >>>"
    end = f"# <<< AnshPy completion ({shell}) <<<"
    if shell == "powershell":
        quoted_path = "'" + str(script_path).replace("'", "''") + "'"
        command = f". {quoted_path}"
    else:
        command = f"source {shlex.quote(str(script_path))}"
        if shell == "zsh":
            command = (
                "autoload -Uz compinit\n"
                "(( $+functions[compdef] )) || compinit\n"
                f"{command}"
            )
    return start, command, end


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    previous_mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else None
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.anshpy-"
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as output:
            output.write(content)
            output.flush()
            os.fsync(output.fileno())
        if previous_mode is not None:
            os.chmod(temporary, previous_mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _update_managed_profile(
    profile_path: Path,
    *,
    shell: str,
    script_path: Path,
    remove: bool,
) -> bool:
    """Insert, replace, or remove only AnshPy's clearly marked profile block."""
    start, command, end = _profile_block(shell, script_path)
    if profile_path.exists() and profile_path.is_dir():
        raise IsADirectoryError(f"profile path is a directory: {profile_path}")
    original = profile_path.read_text(encoding="utf-8") if profile_path.exists() else ""
    lines = original.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines) if line.rstrip("\r\n") == start]
    ends = [index for index, line in enumerate(lines) if line.rstrip("\r\n") == end]
    if len(starts) != len(ends) or len(starts) > 1:
        raise ValueError(f"profile has malformed or duplicate AnshPy markers: {profile_path}")
    newline = "\r\n" if "\r\n" in original else "\n"
    block = newline.join((start, *command.splitlines(), end)) + newline

    if starts:
        first, last = starts[0], ends[0]
        if last < first:
            raise ValueError(f"profile has reversed AnshPy markers: {profile_path}")
        updated = "".join(lines[:first])
        if not remove:
            updated += block
        updated += "".join(lines[last + 1 :])
    elif remove:
        return False
    else:
        prefix = original
        if prefix and not prefix.endswith(("\n", "\r")):
            prefix += newline
        updated = prefix + block

    if updated == original:
        return False
    _atomic_write_text(profile_path, updated)
    return True


def _is_anshpy_completion_file(path: Path) -> bool:
    if not path.is_file():
        return False
    with path.open("r", encoding="utf-8") as source:
        for _ in range(3):
            line = source.readline()
            if not line:
                break
            if "anshpy completion" in line.casefold():
                return True
    return False


def install_completion(
    shell: str,
    script: str,
    *,
    profile: str | Path | None = None,
    force: bool = False,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    windows: bool | None = None,
) -> tuple[Path, Path | None]:
    """Install a completion file and add a managed profile block when needed."""
    target, profile_path = _completion_paths(
        shell, profile=profile, home=home, environ=environ, windows=windows
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    previous = target.read_text(encoding="utf-8") if target.exists() else None
    if previous is not None and not force and not _is_anshpy_completion_file(target):
        raise FileExistsError(f"refusing to replace an unmanaged completion file: {target}")

    _atomic_write_text(target, script)
    try:
        if profile_path is not None:
            _update_managed_profile(
                profile_path, shell=shell, script_path=target, remove=False
            )
    except BaseException:
        if previous is None:
            target.unlink(missing_ok=True)
        else:
            _atomic_write_text(target, previous)
        raise
    return target, profile_path


def remove_completion(
    shell: str,
    *,
    profile: str | Path | None = None,
    home: Path | None = None,
    environ: Mapping[str, str] | None = None,
    windows: bool | None = None,
) -> tuple[Path, Path | None, bool]:
    """Remove AnshPy's managed profile block and generated completion file."""
    target, profile_path = _completion_paths(
        shell, profile=profile, home=home, environ=environ, windows=windows
    )
    # Validate both resources before changing either one. A failed attempt to
    # remove an unmanaged file must not also edit the user's shell profile.
    if target.exists() and not _is_anshpy_completion_file(target):
        raise ValueError(f"refusing to remove an unmanaged completion file: {target}")
    profile_before = (
        profile_path.read_text(encoding="utf-8")
        if profile_path is not None and profile_path.exists()
        else None
    )
    target_exists = target.exists()
    try:
        profile_changed = False
        if profile_path is not None:
            profile_changed = _update_managed_profile(
                profile_path, shell=shell, script_path=target, remove=True
            )
        if target_exists:
            target.unlink()
    except BaseException as error:
        if profile_changed and profile_path is not None:
            try:
                if profile_before is None:
                    profile_path.unlink(missing_ok=True)
                else:
                    _atomic_write_text(profile_path, profile_before)
            except OSError as rollback_error:
                raise OSError(
                    f"completion removal failed ({error}); could not restore profile "
                    f"{profile_path}: {rollback_error}"
                ) from error
        raise
    return target, profile_path, profile_changed


def _word_lines(words: Sequence[str], *, prefix: str = "    ", width: int = 82) -> str:
    """Wrap validated shell identifier lists without splitting a word."""
    lines: list[str] = []
    current = ""
    for word in words:
        if current and len(current) + len(word) + 1 > width:
            lines.append(prefix + current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(prefix + current)
    return "\n".join(lines)


def _bash(commands: Sequence[str], aliases: Sequence[str], categories: Sequence[str]) -> str:
    command_words = _word_lines(commands)
    alias_words = _word_lines(aliases)
    category_words = _word_lines(categories)
    return f'''# AnshPy completion for Bash.
# Add `eval "$(anshpy completion bash)"` to ~/.bashrc.
_anshpy_complete() {{
    local cur prev cmd action token index
    local -a root_commands aliases categories options kinds
    COMPREPLY=()
    cur="${{COMP_WORDS[COMP_CWORD]}}"
    prev="${{COMP_WORDS[COMP_CWORD-1]}}"
    cmd=""
    action=""
    root_commands=(
{command_words}
    )
    aliases=(
{alias_words}
    )
    categories=(
{category_words}
    )
    kinds=(integration module distribution category capability deprecated-alias)
    for ((index = 1; index < COMP_CWORD; index++)); do
        token="${{COMP_WORDS[index]}}"
        case "$token" in --json|--quiet|--no-color) continue ;; esac
        if [[ -z "$cmd" ]]; then
            cmd="$token"
        elif [[ -z "$action" ]]; then
            case "$cmd" in
                catalog|completion|ecosystem|migrate|policy|capabilities|environment|snapshot|lock|security|wheel|plugins)
                    action="$token" ;;
            esac
        fi
    done
    if [[ "$cur" == -* ]]; then
        options=(--help --json --quiet --no-color)
        case "$cmd" in
            catalog) options+=(--category --tag --tier --source --installed --missing --limit \\
                --offset --pager) ;;
            completion) options+=(--output --profile --force) ;;
            check) options+=(--check --policy --policy-config) ;;
            init) options+=(--template --force) ;;
            doctor) options+=(--check) ;;
            conflicts) options+=(--check-dependencies) ;;
            ecosystem) options+=(--kind --limit) ;;
            performance) options+=(--samples --root-budget-ms --root-memory-budget-kib
                --alias-budget-ms --alias-memory-budget-kib) ;;
            policy) options+=(--config) ;;
            lock) options+=(--output) ;;
            capabilities) options+=(--prefer) ;;
            plan) options+=(--manager --shell) ;;
            security) options+=(--limit) ;;
            wheel) options+=(--version) ;;
            plugins) options+=(--config) ;;
            stubs) options+=(--check --write) ;;
        esac
        COMPREPLY=( $(compgen -W "${{options[*]}}" -- "$cur") )
        return
    fi
    case "$prev" in
        --check|--check-dependencies)
            COMPREPLY=( $(compgen -W "pip uv" -- "$cur") ); return ;;
        --template)
            COMPREPLY=( $(compgen -W "script project package" -- "$cur") ); return ;;
        --manager)
            COMPREPLY=( $(compgen -W "pip uv both" -- "$cur") ); return ;;
        --pager)
            COMPREPLY=( $(compgen -W "auto always never" -- "$cur") ); return ;;
        --kind)
            COMPREPLY=( $(compgen -W "${{kinds[*]}}" -- "$cur") ); return ;;
        --category)
            COMPREPLY=( $(compgen -W "${{categories[*]}}" -- "$cur") ); return ;;
        --tier)
            COMPREPLY=( $(compgen -W "core supported experimental" -- "$cur") ); return ;;
        --source)
            COMPREPLY=( $(compgen -W "standard-library third-party" -- "$cur") ); return ;;
        --shell)
            if [[ "$cmd" == "completion" ]]; then
                COMPREPLY=( $(compgen -W "bash zsh fish powershell" -- "$cur") )
            else
                COMPREPLY=( $(compgen -W "posix powershell" -- "$cur") )
            fi
            return ;;
        --output)
            COMPREPLY=( $(compgen -f -- "$cur") ); return ;;
        --prefer)
            COMPREPLY=( $(compgen -W "${{aliases[*]}}" -- "$cur") ); return ;;
    esac
    if [[ -z "$cmd" ]]; then
        COMPREPLY=( $(compgen -W "${{root_commands[*]}}" -- "$cur") )
        return
    fi
    case "$cmd" in
        catalog)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "list search info" -- "$cur") )
                return
            fi
            if [[ "$action" == "info" ]]; then
                COMPREPLY=( $(compgen -W "${{aliases[*]}}" -- "$cur") )
                return
            fi
            case "$prev" in
                --category)
                    COMPREPLY=( $(compgen -W "${{categories[*]}}" -- "$cur") )
                    return ;;
                --tier)
                    COMPREPLY=( $(compgen -W "core supported experimental" -- "$cur") )
                    return ;;
                --source)
                    COMPREPLY=( $(compgen -W "standard-library third-party" -- "$cur") )
                    return ;;
            esac
            ;;
        ecosystem)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "search graph" -- "$cur") )
                return
            fi
            ;;
        explain|diagnose|passport|trace|probe|provenance|advisories|check|plan)
            COMPREPLY=( $(compgen -W "${{aliases[*]}}" -- "$cur") )
            return
            ;;
        wheel)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "check" -- "$cur") )
            elif [[ "$action" == "check" && "$prev" != "--version" ]]; then
                COMPREPLY=( $(compgen -W "${{aliases[*]}}" -- "$cur") )
            fi
            return
            ;;
        completion)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "bash zsh fish powershell install remove" -- "$cur") )
            elif [[ "$action" == "install" || "$action" == "remove" ]]; then
                COMPREPLY=( $(compgen -W "bash zsh fish powershell" -- "$cur") )
            fi
            return
            ;;
        migrate)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "list scan" -- "$cur") )
                return
            fi
            ;;
        policy)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "show check" -- "$cur") )
            elif [[ "$action" == "check" ]]; then
                COMPREPLY=( $(compgen -W "${{aliases[*]}}" -- "$cur") )
            fi
            return
            ;;
        capabilities)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "list inspect resolve" -- "$cur") )
            else
                COMPREPLY=( $(compgen -W \
                    "arrays dataframes http_sync http_async image_processing machine_learning" \
                    -- "$cur") )
            fi
            return
            ;;
        environment)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "capture compare" -- "$cur") )
            fi
            return
            ;;
        snapshot)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "export inspect" -- "$cur") )
            fi
            return
            ;;
        lock)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "inspect compare export" -- "$cur") )
            fi
            return
            ;;
        security)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "audit" -- "$cur") )
            fi
            return
            ;;
        plugins)
            if [[ -z "$action" ]]; then
                COMPREPLY=( $(compgen -W "list audit validate" -- "$cur") )
            fi
            return
            ;;
        stubs)
            COMPREPLY=( $(compgen -W "--check --write" -- "$cur") )
            return
            ;;
    esac
}}
complete -F _anshpy_complete anshpy
'''


def _fish(commands: Sequence[str], aliases: Sequence[str], categories: Sequence[str]) -> str:
    command_lines = "\n".join(
        f"complete -c anshpy -f -n '__fish_use_subcommand' -a '{item}'"
        for item in commands
    )
    alias_lines = _word_lines(aliases, prefix="    ", width=78).replace("\n", " \\\n")
    category_words = " ".join(categories)
    return f'''# AnshPy completion for Fish. Use `anshpy completion fish | source`.
function __anshpy_alias_candidates
    printf '%s\\n' \\
{alias_lines}
end
{command_lines}
complete -c anshpy -f -n '__fish_seen_subcommand_from catalog' \\
    -a 'list search info'
complete -c anshpy -f \\
    -n '__fish_seen_subcommand_from catalog; and __fish_seen_subcommand_from info' \\
    -a '(__anshpy_alias_candidates)'
for command in explain diagnose passport trace probe provenance advisories check plan
    complete -c anshpy -f -n "__fish_seen_subcommand_from $command" \\
        -a '(__anshpy_alias_candidates)'
end
complete -c anshpy -f -n '__fish_seen_subcommand_from wheel' -a 'check'
complete -c anshpy -f \\
    -n '__fish_seen_subcommand_from wheel; and __fish_seen_subcommand_from check' \\
    -a '(__anshpy_alias_candidates)'
complete -c anshpy -f -n '__fish_seen_subcommand_from completion' \\
    -a 'bash zsh fish powershell install remove'
function __anshpy_completion_shell
    set -l words (commandline -opc)
    test (count $words) -ge 3; and test "$words[2]" = completion; \\
        and contains -- "$words[3]" install remove
end
complete -c anshpy -f -n '__anshpy_completion_shell' -a 'bash zsh fish powershell'
complete -c anshpy -f -n '__fish_seen_subcommand_from migrate' -a 'list scan'
complete -c anshpy -f -n '__fish_seen_subcommand_from policy' -a 'show check'
complete -c anshpy -f -n '__fish_seen_subcommand_from ecosystem' -a 'search graph'
function __anshpy_policy_aliases
    set -l words (commandline -opc)
    test "$words[2]" = policy; and test "$words[3]" = check
end
complete -c anshpy -f -n '__anshpy_policy_aliases' \\
    -a '(__anshpy_alias_candidates)'
complete -c anshpy -f -n '__fish_seen_subcommand_from capabilities' \\
    -a 'list inspect resolve'
function __anshpy_capability_argument
    set -l words (commandline -opc)
    test "$words[2]" = capabilities; and contains -- "$words[3]" inspect resolve
end
complete -c anshpy -f -n '__anshpy_capability_argument' \\
    -a 'arrays dataframes http_sync http_async image_processing machine_learning'
complete -c anshpy -f -n '__fish_seen_subcommand_from environment' -a 'capture compare'
complete -c anshpy -f -n '__fish_seen_subcommand_from snapshot' -a 'export inspect'
complete -c anshpy -f -n '__fish_seen_subcommand_from lock' -a 'inspect compare export'
complete -c anshpy -f -n '__fish_seen_subcommand_from security' -a 'audit'
complete -c anshpy -f -n '__fish_seen_subcommand_from plugins' -a 'list audit validate'
complete -c anshpy -f -n '__fish_seen_subcommand_from stubs' -a '--check --write'
complete -c anshpy -f -n '__fish_seen_subcommand_from stubs' -l check
complete -c anshpy -f -n '__fish_seen_subcommand_from stubs' -l write
complete -c anshpy -f \\
    -n '__fish_seen_subcommand_from init' -l template -r -a 'script project package'
complete -c anshpy -f -n '__fish_seen_subcommand_from completion' -l output -r -F
complete -c anshpy -f -n '__fish_seen_subcommand_from completion' -l profile -r -F
complete -c anshpy -f -n '__fish_seen_subcommand_from completion' -l force
complete -c anshpy -f -n '__fish_seen_subcommand_from check' -l policy
complete -c anshpy -f -n '__fish_seen_subcommand_from check' -l policy-config -r -F
complete -c anshpy -f -n '__fish_seen_subcommand_from check doctor' -l check -r -a 'pip uv'
complete -c anshpy -f \\
    -n '__fish_seen_subcommand_from conflicts' -l check-dependencies -r -a 'pip uv'
complete -c anshpy -f -n '__fish_seen_subcommand_from plan' -l manager -r -a 'pip uv both'
complete -c anshpy -f -n '__fish_seen_subcommand_from plan' -l shell -r -a 'posix powershell'
complete -c anshpy -f \\
    -n '__fish_seen_subcommand_from ecosystem' -l kind -r \\
    -a 'integration module distribution category capability deprecated-alias'
complete -c anshpy -f -n '__fish_seen_subcommand_from ecosystem' -l limit -r
complete -c anshpy -f -n '__fish_seen_subcommand_from performance' -l samples -r
complete -c anshpy -f -n '__fish_seen_subcommand_from performance' -l root-budget-ms -r
complete -c anshpy -f -n '__fish_seen_subcommand_from performance' -l root-memory-budget-kib -r
complete -c anshpy -f -n '__fish_seen_subcommand_from performance' -l alias-budget-ms -r
complete -c anshpy -f -n '__fish_seen_subcommand_from performance' -l alias-memory-budget-kib -r
complete -c anshpy -f -n '__fish_seen_subcommand_from lock export' -l output -r -F
complete -c anshpy -f -n '__fish_seen_subcommand_from security' -l limit -r
complete -c anshpy -f -n '__fish_seen_subcommand_from wheel' -l version -r
complete -c anshpy -f -n '__fish_seen_subcommand_from policy plugins' -l config -r -F
complete -c anshpy -f \\
    -n '__fish_seen_subcommand_from capabilities resolve' -l prefer -r \\
    -a '(__anshpy_alias_candidates)'
complete -c anshpy -l help -d 'Show help for a command'
complete -c anshpy -l json -d 'Emit machine-readable JSON'
complete -c anshpy -l quiet -d 'Suppress successful human-readable output'
complete -c anshpy -l no-color -d 'Force plain output'
complete -c anshpy -n '__fish_seen_subcommand_from catalog' -l tag -r
complete -c anshpy -n '__fish_seen_subcommand_from catalog' -l installed
complete -c anshpy -n '__fish_seen_subcommand_from catalog' -l missing
complete -c anshpy -n '__fish_seen_subcommand_from catalog' -l limit -r
complete -c anshpy -n '__fish_seen_subcommand_from catalog' -l offset -r
complete -c anshpy -n '__fish_seen_subcommand_from catalog' -l pager -r -a 'auto always never'
complete -c anshpy -n '__fish_seen_subcommand_from catalog' \\
    -l category -r -a '{category_words}'
complete -c anshpy -n '__fish_seen_subcommand_from catalog' \\
    -l tier -r -a 'core supported experimental'
complete -c anshpy -n '__fish_seen_subcommand_from catalog' \\
    -l source -r -a 'standard-library third-party'
'''


def _powershell(commands: Sequence[str], aliases: Sequence[str], categories: Sequence[str]) -> str:
    command_lines = "\n".join(f"    '{item}'" for item in commands)
    alias_lines = "\n".join(f"    '{item}'" for item in aliases)
    category_lines = "\n".join(f"    '{item}'" for item in categories)
    return f'''# AnshPy completion for PowerShell.
# Load with:
# $anshpyCompletion = python -m anshpy.cli completion powershell
# Invoke-Expression ($anshpyCompletion -join [Environment]::NewLine)
Register-ArgumentCompleter -Native -CommandName anshpy -ScriptBlock {{
    param($wordToComplete, $commandAst, $cursorPosition)
    $prior = @()
    foreach ($element in $commandAst.CommandElements) {{
        if ($element.Extent.EndOffset -lt $cursorPosition -and
            $element.Extent.Text -ne 'anshpy' -and
            $element.Extent.Text -notin @('--json', '--quiet', '--no-color')) {{
            $prior += $element.Extent.Text
        }}
    }}
    $commands = @(
{command_lines}
    )
    $aliases = @(
{alias_lines}
    )
    $categories = @(
{category_lines}
    )
    $choices = @()
    if ($wordToComplete.StartsWith('-')) {{
        $choices = @('--help', '--json', '--quiet', '--no-color')
        if ($prior.Count -gt 0) {{
            switch ($prior[0]) {{
                'catalog' {{
                    $choices += @(
                        '--category', '--tag', '--tier', '--source', '--installed',
                        '--missing', '--limit', '--offset', '--pager'
                    )
                }}
                'completion' {{ $choices += @('--output', '--profile', '--force') }}
                'check' {{ $choices += @('--check', '--policy', '--policy-config') }}
                'init' {{ $choices += @('--template', '--force') }}
                'doctor' {{ $choices += @('--check') }}
                'conflicts' {{ $choices += @('--check-dependencies') }}
                'ecosystem' {{ $choices += @('--kind', '--limit') }}
                'performance' {{
                    $choices += @(
                        '--samples', '--root-budget-ms', '--root-memory-budget-kib',
                        '--alias-budget-ms', '--alias-memory-budget-kib'
                    )
                }}
                'policy' {{ $choices += @('--config') }}
                'lock' {{ $choices += @('--output') }}
                'capabilities' {{ $choices += @('--prefer') }}
                'plan' {{ $choices += @('--manager', '--shell') }}
                'security' {{ $choices += @('--limit') }}
                'wheel' {{ $choices += @('--version') }}
                'plugins' {{ $choices += @('--config') }}
                'stubs' {{ $choices += @('--check', '--write') }}
            }}
        }}
    }} elseif ($prior.Count -eq 0) {{
        $choices = $commands
    }} else {{
        $last = $prior[-1]
        switch ($prior[0]) {{
            'catalog' {{
                if ($prior.Count -eq 1) {{ $choices = @('list', 'search', 'info') }}
                elseif ($prior[1] -eq 'info') {{ $choices = $aliases }}
                elseif ($last -eq '--category') {{ $choices = $categories }}
                elseif ($last -eq '--tier') {{ $choices = @('core', 'supported', 'experimental') }}
                elseif ($last -eq '--source') {{ $choices = @('standard-library', 'third-party') }}
                elseif ($last -eq '--pager') {{ $choices = @('auto', 'always', 'never') }}
                else {{
                    $choices = @(
                        '--category', '--tag', '--tier', '--source', '--installed',
                        '--missing', '--limit', '--offset', '--pager', '--json',
                        '--quiet', '--no-color'
                    )
                }}
            }}
            'explain' {{ $choices = $aliases }}
            'diagnose' {{ $choices = $aliases }}
            'passport' {{ $choices = $aliases }}
            'trace' {{ $choices = $aliases }}
            'probe' {{ $choices = $aliases }}
            'provenance' {{ $choices = $aliases }}
            'advisories' {{ $choices = $aliases }}
            'check' {{
                if ($last -eq '--check') {{ $choices = @('pip', 'uv') }}
                else {{ $choices = $aliases }}
            }}
            'doctor' {{ if ($last -eq '--check') {{ $choices = @('pip', 'uv') }} }}
            'conflicts' {{
                if ($last -eq '--check-dependencies') {{ $choices = @('pip', 'uv') }}
            }}
            'init' {{
                if ($last -eq '--template') {{ $choices = @('script', 'project', 'package') }}
            }}
            'plan' {{
                if ($last -eq '--manager') {{ $choices = @('pip', 'uv', 'both') }}
                elseif ($last -eq '--shell') {{ $choices = @('posix', 'powershell') }}
                else {{ $choices = $aliases }}
            }}
            'completion' {{
                if ($prior.Count -eq 1) {{
                    $choices = @('bash', 'zsh', 'fish', 'powershell', 'install', 'remove')
                }} elseif ($prior.Count -eq 2 -and $prior[1] -in @('install', 'remove')) {{
                    $choices = @('bash', 'zsh', 'fish', 'powershell')
                }}
            }}
            'ecosystem' {{
                if ($prior.Count -eq 1) {{ $choices = @('search', 'graph') }}
                elseif ($last -eq '--kind') {{
                    $choices = @(
                        'integration', 'module', 'distribution', 'category', 'capability',
                        'deprecated-alias'
                    )
                }}
            }}
            'performance' {{ $choices = @() }}
            'fingerprint' {{ $choices = @() }}
            'wheel' {{
                if ($prior.Count -eq 1) {{ $choices = @('check') }}
                elseif ($prior[1] -eq 'check') {{ $choices = $aliases }}
            }}
            'migrate' {{ if ($prior.Count -eq 1) {{ $choices = @('list', 'scan') }} }}
            'policy' {{
                if ($prior.Count -eq 1) {{ $choices = @('show', 'check') }}
                elseif ($prior[1] -eq 'check') {{ $choices = $aliases }}
            }}
            'capabilities' {{
                if ($prior.Count -eq 1) {{ $choices = @('list', 'inspect', 'resolve') }}
                else {{
                    $choices = @(
                        'arrays', 'dataframes', 'http_sync', 'http_async',
                        'image_processing', 'machine_learning'
                    )
                }}
            }}
            'environment' {{ if ($prior.Count -eq 1) {{ $choices = @('capture', 'compare') }} }}
            'snapshot' {{ if ($prior.Count -eq 1) {{ $choices = @('export', 'inspect') }} }}
            'lock' {{ if ($prior.Count -eq 1) {{ $choices = @('inspect', 'compare', 'export') }} }}
            'security' {{ if ($prior.Count -eq 1) {{ $choices = @('audit') }} }}
            'plugins' {{ if ($prior.Count -eq 1) {{ $choices = @('list', 'audit', 'validate') }} }}
            'stubs' {{ $choices = @('--check', '--write') }}
        }}
    }}
    $choices |
        Where-Object {{
            $_.StartsWith(
                $wordToComplete,
                [System.StringComparison]::OrdinalIgnoreCase
            )
        }} |
        ForEach-Object {{
            [System.Management.Automation.CompletionResult]::new(
                $_, $_, 'ParameterValue', $_
            )
        }}
}}
'''


def _zsh(commands: Sequence[str], aliases: Sequence[str], categories: Sequence[str]) -> str:
    command_lines = "\n".join(f"  '{item}:{item} command'" for item in commands)
    alias_lines = _word_lines(aliases, prefix="  ", width=78)
    category_lines = _word_lines(categories, prefix="  ", width=78)
    return f'''#compdef anshpy
# AnshPy completion for Zsh. Add `eval "$(anshpy completion zsh)"` to ~/.zshrc.
_anshpy() {{
local -a commands aliases categories
local cmd action token i
commands=(
{command_lines}
)
aliases=(
{alias_lines}
)
categories=(
{category_lines}
)
cmd=""
action=""
for (( i = 2; i < CURRENT; i++ )); do
  token="$words[i]"
  case $token in --json|--quiet|--no-color) continue ;; esac
  if [[ -z $cmd ]]; then
    cmd="$token"
  elif [[ -z $action ]]; then
    case $cmd in
      catalog|ecosystem|migrate|policy|capabilities|environment|snapshot|lock|security|wheel|plugins)
        action="$token" ;;
    esac
  fi
done
if [[ $words[CURRENT] == -* ]]; then
  _values 'global option' --help --json --quiet --no-color
fi
if [[ -z $cmd ]]; then
  if [[ $words[CURRENT] != -* ]]; then _describe 'AnshPy command' commands; fi
  return
fi
case $cmd in
  catalog)
    if [[ -z $action ]]; then
      _values 'catalog action' list 'list integrations' search 'search integrations' \\
        info 'show one integration'
    elif [[ $action == info ]]; then
      _arguments '--json[emit JSON]' '1:AnshPy alias:aliases'
    else
      _arguments \\
        '--json[emit JSON]' \\
        '--category[filter category]:category:->category' \\
        '--tier[filter support tier]:tier:(core supported experimental)' \\
        '--source[filter source]:source:(standard-library third-party)' \\
        '--installed[show installed integrations]' \\
        '--missing[show missing integrations]' \\
        '--limit[maximum number of results]:limit:' \\
        '--offset[skip this many results]:offset:' \\
        '--pager[page long output]:pager:(auto always never)' \\
        '*--tag[filter tag]:tag:'
      if [[ $state == category ]]; then _describe 'category' categories; fi
    fi
    ;;
  explain|diagnose|passport|trace|probe|provenance|advisories)
    _describe 'AnshPy alias' aliases
    ;;
  check)
    _arguments \\
      '--check[run package manager check]:manager:(pip uv)' \\
      '--policy[enforce active policy]' \\
      '--policy-config[policy configuration]:file:' \\
      '--json[emit JSON]' \\
      '*:AnshPy alias:aliases'
    ;;
  doctor)
    _arguments '--check[run package manager check]:manager:(pip uv)' '--json[emit JSON]'
    ;;
  conflicts)
    _arguments \\
      '--check-dependencies[run dependency check]:manager:(pip uv)' \\
      '--json[emit JSON]'
    ;;
  init)
    _arguments \\
      '--template[starter template]:template:(script project package)' \\
      '--force[replace generated files]' \\
      '--json[emit JSON]' \\
      '1:target directory:_files -/'
    ;;
  plan)
    _arguments \\
      '--manager[package manager]:manager:(pip uv both)' \\
      '--shell[output quoting]:shell:(posix powershell)' \\
      '--json[emit JSON]' \\
      '*:AnshPy alias:aliases'
    ;;
  wheel)
    if [[ -z $action ]]; then _values 'wheel action' check 'check wheel support'
    elif [[ $action == check ]]; then
      _arguments \\
        '--version[query a specific release]:version:' \\
        '--json[emit JSON]' \\
        '1:AnshPy alias:aliases'
    fi
    ;;
  completion)
    _arguments \\
      '1:action:(bash zsh fish powershell install remove)' \\
      '2:shell:(bash zsh fish powershell)' \\
      '--output[save script to file]:file:_files' \\
      '--profile[startup file to update]:file:_files' \\
      '--force[replace existing file]'
    ;;
  ecosystem)
    if [[ -z $action ]]; then
      _values 'ecosystem action' search 'search nodes' graph 'show graph'
    elif [[ $action == search ]]; then
      _arguments \\
        '--kind[filter node kind]:kind:(integration module distribution category capability \\
          deprecated-alias)' \\
        '--limit[maximum results]:limit:' \\
        '--json[emit JSON]' \\
        '*:query:'
    fi
    ;;
  performance)
    _arguments \\
      '--samples[number of samples]:samples:' \\
      '--root-budget-ms[root import time budget]:milliseconds:' \\
      '--root-memory-budget-kib[root allocation budget]:kib:' \\
      '--alias-budget-ms[first alias access budget]:milliseconds:' \\
      '--alias-memory-budget-kib[alias allocation budget]:kib:' \\
      '--json[emit JSON]'
    ;;
  fingerprint) _arguments '--json[emit JSON]' ;;
  migrate)
    if [[ -z $action ]]; then _values 'action' list scan
    elif [[ $action == scan ]]; then _arguments '--json[emit JSON]' '*:source path:_files'; fi
    ;;
  policy)
    if [[ -z $action ]]; then _values 'action' show check
    elif [[ $action == check ]]; then
      _arguments \\
        '--config[policy configuration]:file:_files' \\
        '--json[emit JSON]' \\
        '*:AnshPy alias:aliases'
    else
      _arguments '--config[policy configuration]:file:_files' '--json[emit JSON]'
    fi
    ;;
  capabilities)
    if [[ -z $action ]]; then _values 'action' list inspect resolve
    else
      if [[ $action == list ]]; then
        _arguments '--json[emit JSON]'
      else
        _values 'capability' arrays dataframes http_sync http_async \\
          image_processing machine_learning
        _arguments '--prefer[preferred provider alias]:alias:aliases' '--json[emit JSON]'
      fi
    fi
    ;;
  environment)
    if [[ -z $action ]]; then _values 'action' capture compare
    else _arguments '*:environment file:_files'; fi
    ;;
  snapshot)
    if [[ -z $action ]]; then _values 'action' export inspect
    else _arguments '*:snapshot file:_files' '--json[emit JSON]'; fi
    ;;
  lock)
    if [[ -z $action ]]; then _values 'action' inspect compare export
    elif [[ $action == export ]]; then
      _arguments \\
        '--output[write requirements output]:file:_files' \\
        '--json[emit JSON]' '1:lock file:_files'
    else
      _arguments '--json[emit JSON]' '1:lock file:_files'
    fi
    ;;
  security)
    if [[ -z $action ]]; then _values 'action' audit
    else _arguments '--limit[maximum packages to query]:count:' '--json[emit JSON]'; fi
    ;;
  plugins)
    if [[ -z $action ]]; then _values 'action' list audit validate
    else _arguments '--config[plugin allowlist configuration]:file:_files' '--json[emit JSON]'; fi
    ;;
  stubs) _values 'option' --check --write ;;
esac
}}
compdef _anshpy anshpy
'''


def completion_script(
    shell: str,
    *,
    commands: Sequence[str],
    aliases: Sequence[str],
    categories: Sequence[str],
) -> str:
    """Render self-contained completion code for a supported shell."""
    renderers = {
        "bash": _bash,
        "fish": _fish,
        "powershell": _powershell,
        "zsh": _zsh,
    }
    try:
        renderer = renderers[shell]
    except KeyError as error:
        raise ValueError(f"unsupported shell {shell!r}") from error
    return renderer(commands, aliases, categories)
