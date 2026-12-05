# Terminal workflow

AnshPy's everyday CLI commands are designed to stay inside the current Python
environment. Catalog lookup, the combined check, and the generated demo do not
install packages. The catalog and check commands do not import optional
integrations. The `repl` command imports AnshPy itself and makes it available as
`up`.

`anshpy --help` includes command examples. Close misspellings of commands,
options, and integration names suggest likely corrections.

## Start coding immediately

Run:

```console
anshpy repl
```

Then use aliases directly:

```pycon
>>> up.random.randint(1, 6)
4
```

Use `anshpy repl --quiet` to hide the AnshPy welcome message. The console uses
Python's standard interactive console when advanced editing is unavailable.
Install the optional editing support to get persistent per-user history,
history search, and Tab completion for Python names and `up` module members:

```console
python -m pip install -e ".[repl]"
anshpy repl
```

History is stored under the user's local state directory (`%LOCALAPPDATA%` on
Windows, `$XDG_STATE_HOME` or `~/.local/state` elsewhere). If the optional
extra is not installed, AnshPy falls back to Python's standard console and
prints an install hint when running interactively.

To create a runnable example file instead, use:

```console
anshpy init
python anshpy_demo.py
```

Pass a directory to place the file elsewhere. Existing demo files are preserved
unless you explicitly pass `--force`.

For a small project scaffold with a `main.py`, `pyproject.toml`, README, and
`.gitignore`, run:

```console
anshpy init . --template project
python main.py
```

The generated project does not install AnshPy or any other dependency. Run it
from an environment where AnshPy is already installed. The scaffold refuses
to overwrite any generated file unless `--force` is supplied; forced updates
are staged together, and a rollback failure retains its recovery files in a
`.anshpy-init-*` directory and reports its location.

For an installable `src`-layout application with a console command, pytest
starter, and GitHub Actions workflow, use:

```console
anshpy init . --template package
python -m pip install -e ".[dev]"
python -m your_project_name
python -m pytest
```

The generated package declares AnshPy as a runtime dependency. The starter
refuses existing generated paths unless `--force` is supplied, and it rolls back
new files and directories if a multi-file write fails.

## Find integrations

```console
anshpy catalog list
anshpy catalog list --category data --tier supported
anshpy catalog list --source third-party --missing
anshpy catalog search image --tag processing
anshpy catalog info scikit-learn
anshpy catalog info requests --json
```

Catalog output shows the public AnshPy alias beside the Python import module and
the package distribution name. Installation filters inspect local distribution
metadata only. They do not import third-party code or query a package index.
Use `--json` for scripts and automation.

For long result sets, use `--limit` and `--offset` to move through pages, for
example `anshpy catalog list --limit 20 --offset 20`. JSON output includes the
filtered `total_count` and `pagination.next_offset`. In an interactive
terminal, long text output opens in the system pager automatically; control
this with `--pager always` or `--pager never`. Global `--quiet` suppresses
successful human-readable output, while errors stay visible. Commands that
write generated content to standard output, such as `completion`, keep that
content available even with `--quiet`. Global `--json`
and `--quiet` may appear before or after the command. AnshPy currently prints
plain text by default; `--no-color` explicitly keeps that behavior.

## Run a project preflight

```console
anshpy check
anshpy check requests torch
anshpy check requests --check pip --json
```

With no names, `check` summarizes the current environment and scans for likely
import shadowing and duplicate distribution metadata. Names are required
integrations; a missing named distribution makes the check fail. The optional
`--check pip` or `--check uv` asks that tool to inspect local dependency
consistency. It does not resolve or install packages. The JSON report marks
`read_only`, `network_accessed`, and `imports_attempted` explicitly.

Add `--policy` to enforce the policy in the current `pyproject.toml`, or name
another file with `--policy-config`:

```console
anshpy check requests --policy
anshpy check requests --policy-config team-pyproject.toml --policy --json
```

Policy mode requires at least one recognized integration name and reports
individual violations alongside the environment and conflict checks.

Exit codes are stable for shell scripts:

| Code | Meaning |
| --- | --- |
| `0` | Checks completed and passed |
| `1` | A requested integration is missing, a name is unknown, a dependency check failed, or a warning-level conflict was found |
| `2` | A check could not complete or the conflict scan had incomplete coverage |

## Enable command completion

The generated completion files suggest root commands, nested actions, catalog
aliases, command options, and values such as shell names and policy choices.
They print to standard output by default so they can be loaded in the active
shell. Use `--output PATH` to save a script; parent directories are
created as needed and an existing file is preserved unless `--force` is given.
Use `completion install SHELL` to save the script in AnshPy's user configuration
directory and add a marked source line to the shell profile. Run
`completion remove SHELL` to remove that line and generated file. Both commands
are safe to repeat. They preserve profile content outside AnshPy's marked block;
installation refuses an existing unmanaged completion file unless `--force`
is supplied.

### PowerShell

Load in the current session:

```powershell
$anshpyCompletion = python -m anshpy.cli completion powershell
Invoke-Expression ($anshpyCompletion -join [Environment]::NewLine)
```

To load it for later sessions, add both lines to the PowerShell profile shown
by `$PROFILE`.

Install it for future sessions with the exact profile used by your current host:

```powershell
python -m anshpy.cli completion install powershell --profile "$PROFILE"
. $PROFILE
```

The dot-source command reloads completion in the current session; new sessions
load the profile automatically.

Remove it later with:

```powershell
python -m anshpy.cli completion remove powershell --profile "$PROFILE"
```

For temporary use in the current session, the generated script can still be
loaded directly with the earlier `Invoke-Expression` command.

### Bash

Load in the current session:

```bash
eval "$(anshpy completion bash)"
```

Install it in `~/.bashrc` with:

```bash
anshpy completion install bash
```

Remove it with `anshpy completion remove bash`.

Alternatively, save the generated script and source it from `~/.bashrc`:

```bash
anshpy completion bash --output "$HOME/.anshpy-completion.bash"
source "$HOME/.anshpy-completion.bash"
```

### Zsh

```zsh
autoload -Uz compinit && compinit
eval "$(anshpy completion zsh)"
```

The installer adds a marked block to `~/.zshrc`; it initializes completion only
when `compinit` is not already active. Use `anshpy completion install zsh` and
`anshpy completion remove zsh` to manage the block.

You can also save the script in a directory on Zsh's completion path. For
example, save it to `~/.anshpy/completions/_anshpy`, then add the following to
`~/.zshrc` before `compinit`:

```zsh
fpath=("$HOME/.anshpy/completions" $fpath)
autoload -Uz compinit && compinit
```

### Fish

```fish
anshpy completion fish | source
```

Save it under Fish's completion directory for future sessions:

```fish
anshpy completion fish --output "$HOME/.config/fish/completions/anshpy.fish"
```

AnshPy creates the parent completion directory if needed.
The one-step equivalent is `anshpy completion install fish`; Fish loads the
generated file automatically. Remove it with `anshpy completion remove fish`.

## Copy-ready install commands

`anshpy plan` prints install suggestions without running them. `--shell`
controls quoting for the terminal where you will paste the result:

```console
anshpy plan httpx --manager pip --shell powershell
anshpy plan numpy pandas --manager uv --shell posix
```

PowerShell output uses the call operator and single-quoted arguments; POSIX
output uses shell-safe quoting. JSON keeps the original `commands` mapping and
adds the terminal-ready form as `shell_commands`.
