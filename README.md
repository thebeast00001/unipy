# AnshPy

**One import. An entire Python ecosystem.**

AnshPy is a lightweight namespace for accessing selected Python packages through
familiar aliases. It loads an integration only when first accessed and returns
the original module, preserving that package's API.

```python
import anshpy as ap

values = ap.np.array([1, 2, 3])
frame = ap.pd.DataFrame({"value": values})
response = ap.requests.get("https://example.com", timeout=10)
roll = ap.random.randint(1, 6)

# The same integrations are also available in category namespaces.
array_tools = ap.data.np
http = ap.web.requests
stdlib_random = ap.stdlib.random
```

The core has no runtime dependencies. NumPy, Pandas, and Requests are optional;
`random` comes from Python's standard library. AnshPy does not install packages
or change the environment when an alias is accessed.

## Development install

From a checkout, install the development tools with:

```console
python -m pip install -e ".[dev]"
```

Install optional integrations from the checkout when you want them:

```console
python -m pip install -e ".[numpy]"
python -m pip install -e ".[pandas]"
python -m pip install -e ".[requests]"
```

Install the optional wheel-tag tools when you want the live wheel readiness
check:

```console
python -m pip install -e ".[wheel]"
```

You can also install an integration directly in your project's environment,
for example `python -m pip install numpy` or `uv add numpy`.

Run the test and quality checks from the repository root:

```console
python -m pytest -q
python -m ruff check .
python -m mypy
```

## API and behavior

- Supported forms include `ap.np`, `ap.pd`, `ap.requests`, `ap.httpx`,
  `ap.rich`, `ap.click`, `ap.random`, and
  `from anshpy import np` or `from anshpy import random`.
- Category access includes `ap.data.np`, `ap.data.pd`, `ap.web.requests`,
  `ap.devtools.click`, and `ap.stdlib.random`; wider catalog entries include `ap.ml.torch` and
  `ap.science.math`. These aliases return the original modules.
- Integrations are not real `anshpy` submodules, so `import anshpy.np` is not
  supported.
- `dir(ap)` lists known aliases and categories without importing integrations.
- Accessing a known alias imports that integration and caches its original
  module object.
- Unknown attributes raise `AttributeError`.
- Star imports do not load or export the integrations. Use explicit aliases.
- Generated stubs provide flat alias and category completion. Dynamic aliases
  are typed as `Any`; use direct package imports for precise per-library types.
- If the requested integration is missing, AnshPy raises
  `MissingIntegrationError` with pip and uv commands for the upstream
  distribution. If the package is present but its import is broken, AnshPy
  preserves the original error and adds a diagnostic note.
- `ap.random` lazily returns Python's standard-library `random` module and has
  no optional package extra.

## Offline catalog

The catalog is metadata-only and does not import integrations or contact a
package index:

```python
ap.catalog.list(category="data")
ap.catalog.info("requests")
ap.catalog.search(tag="http")
ap.catalog.search("numerical", tags=("scientific-computing",))
ap.capabilities.inspect("arrays")
array_provider = ap.capabilities.resolve("arrays", prefer="np")
```

Each record includes the public alias, import path, distribution name, optional
extra, source type, category, tags, support tier, description, and Python/platform notes.
Third-party integrations have explicit CI version floors and intermediate
sample releases. CI tests those exact releases and pip's latest compatible
release for every configured Python/platform cell. The evidence proves only
those tested releases; it does not claim that all versions between them were
tested.
### Support tier contracts

These tiers define the evidence AnshPy requires before making an integration
claim:

| Tier | Contract |
| --- | --- |
| `core` | Maps to Python's standard library and adds no package dependency. The full core CI suite checks lazy access and original-module identity on Python 3.11–3.14 across Windows, macOS, and Linux. |
| `supported` | Has a curated alias, import path, distribution, optional extra, useful missing-package guidance, and a dedicated smoke operation. The 36-cell pull-request lane checks the latest compatible release on Python 3.11 and 3.14 across three OSes. The scheduled/on-demand boundary lane tests configured minimum, sample, and latest releases on those same endpoints and OSes. |
| `experimental` | Has catalog metadata and lazy alias resolution, but no AnshPy compatibility or smoke-test guarantee. It stays experimental until a dedicated smoke operation and missing-package contract are added and the alias is included in the compatibility matrix. |

CI enforces the supported-alias contract against the compatibility matrix. A
registry change that promotes an alias without the matching contract tests and
matrix entry fails validation. `supported` evidence applies to the tested
releases and environments only; it does not imply that every intermediate
upstream version works.

The catalog currently contains 177 records: 112 standard-library modules, 6
supported third-party integrations, and 59 experimental third-party mappings.
Experimental mappings import lazily when the upstream package is installed,
but are not exercised by AnshPy's integration CI yet. All catalog entries
resolve lazily; standard-library entries are available with Python, and
third-party packages remain opt-in. A few examples are:

| Alias | Category | Import module | Distribution | Tier |
| --- | --- | --- | --- | --- |
| `np` | `data` | `numpy` | `numpy` | supported |
| `pd` | `data` | `pandas` | `pandas` | supported |
| `requests` | `web` | `requests` | `requests` | supported |
| `httpx` | `web` | `httpx` | `httpx` | supported |
| `rich` | `devtools` | `rich` | `rich` | supported |
| `click` | `devtools` | `click` | `click` | supported |
| `asyncio` | `runtime` | `asyncio` | Python standard library | core |
| `futures` | `runtime` | `concurrent.futures` | Python standard library | core |
| `inspect` | `devtools` | `inspect` | Python standard library | core |
| `tomllib` | `configuration` | `tomllib` | Python standard library | core |
| `elementtree` | `data` | `xml.etree.ElementTree` | Python standard library | core |
| `random` | `stdlib` | `random` | Python standard library | core |

## Command-line tools

After installing AnshPy from the checkout, use the `anshpy` command or run the
same entry point with `python -m anshpy.cli`:

```console
anshpy repl
anshpy catalog list --tier supported
anshpy catalog search http --tag networking
anshpy catalog info requests --json
anshpy catalog list --limit 20 --offset 20
anshpy check
anshpy check requests --check pip --json
anshpy check requests --policy
anshpy init .
anshpy init . --template project
anshpy init . --template package
anshpy completion powershell
anshpy completion powershell --output "$HOME/.anshpy-completion.ps1"
anshpy completion install powershell --profile "$PROFILE"
anshpy doctor
anshpy doctor --json
anshpy doctor --check pip
anshpy explain scikit-learn
anshpy diagnose requests --json
anshpy passport requests --json
anshpy capabilities list
anshpy capabilities inspect arrays --json
anshpy capabilities resolve dataframes --prefer polars
anshpy trace random
anshpy fingerprint --json
anshpy environment capture anshpy-environment.json --json
anshpy environment compare baseline.json current.json --json
anshpy plan sklearn torch --manager uv
anshpy snapshot export anshpy-registry.json
anshpy snapshot inspect anshpy-registry.json --json
anshpy probe torch --json
anshpy provenance requests --json
anshpy advisories requests --json
anshpy security audit --json
anshpy wheel check numpy --json
anshpy wheel check numpy --version 2.0.0 --json
anshpy conflicts --json
anshpy conflicts --check-dependencies pip --json
anshpy ecosystem search numpy --kind integration --json
anshpy ecosystem graph --json
anshpy performance --samples 5 --json
anshpy migrate list --json
anshpy migrate scan src --json
anshpy policy show --json
anshpy policy check requests numpy --json
anshpy lock inspect pyproject.toml --json
anshpy lock compare pyproject.toml --json
anshpy lock export pyproject.toml --output requirements-export.txt --json
anshpy plugins list
anshpy plugins validate
anshpy stubs --check
```

`repl` opens Python with `up` already bound to AnshPy, so you can type
`up.random.randint(1, 6)` directly. Install `anshpy[repl]` for persistent
history, history search, and Tab completion in the shell. `catalog` lists and
searches the offline registry; `--installed` and `--missing` inspect local
package metadata without importing integrations. `check` combines an environment
summary and an import-conflict scan, and optional names are treated as integrations that must
be installed. It does not import integration modules or contact the network.
Its exit codes are `0` for a complete clean report, `1` for a failed check, and
`2` when the checks could not complete fully. `init` creates
`anshpy_demo.py` in the selected directory and refuses to replace an existing
file unless `--force` is supplied. `init --template package` creates a `src`-layout
application with a console entry point, test starter, and GitHub Actions workflow.
Shell completion scripts are available for
Bash, Zsh, Fish, and PowerShell; use `--output PATH` to save a script, or
`completion install/remove SHELL` to manage persistent completion. Project scaffolding is available with
`init --template project`. Catalog listings support `--limit`, `--offset`, and
an automatic terminal pager. Global `--json` and `--quiet` can appear before or
after a command. `check --policy` enforces the active project policy for named
integrations. `plan --shell powershell` prints copy-ready PowerShell commands;
POSIX quoting remains the default. See [Terminal setup](docs/terminal.md) for
profiles and examples.

`doctor` reads installed distribution metadata without importing integrations.
Its optional pip/uv check delegates a local consistency check to that package
manager. `explain` accepts an alias, Python import name, or distribution name
and points out mismatches such as `scikit-learn` / `sklearn`. `passport`
returns a versioned integration profile with install state, support notes,
security links, and explicit statuses for data that has not been queried or
published. It reads local distribution metadata only and does not import the
integration or contact a package index. `trace` imports only the selected
integration and reports its load duration. `fingerprint` reports interpreter
and platform details without usernames, hostnames, or environment variables.
`plan` prints commands and never executes them.
`diagnose` explicitly imports only the selected integration, so its package
initialization code may run in the current process. It reports the exception
chain and a repair plan for review; AnshPy never runs the proposed commands.
`environment capture` writes a versioned snapshot of interpreter details and
locally installed integration versions without importing third-party
integrations. `environment compare` validates two snapshots and reports field-level
changes; it does not make compatibility claims. Captures omit user names, host
names, executable paths, and environment variables.

`lock inspect` reads requirements files, `pyproject.toml`, `uv.lock`,
`poetry.lock`, `Pipfile.lock`, and PEP 751 `pylock.toml` files into a normalized
report. `lock compare` compares pinned AnshPy catalog distributions with local
installed versions. `lock export` writes the representable pins as a
`requirements.txt` file and reports omitted packages and information loss.
Use a lock file path only after that file has been created; the examples above
use this repository's existing `pyproject.toml`.
These commands read local files only: they do not resolve dependencies, install
packages, contact package indexes, or verify hashes. The parser handles a
documented subset of each format; `partial` reports identify constructs that
could not be preserved. Dependency groups are flattened on export, and pins
whose source or environment constraints cannot be represented are omitted.
Use `--json` for the full machine-readable report. The Python API is
`ap.lockfile.inspect(path)`, `ap.lockfile.compare(path)`, and
`ap.lockfile.export_requirements(path)`.

`snapshot export` writes a schema-versioned JSON copy of the built-in catalog;
`snapshot inspect` validates it without network access. The Python API also
provides `ap.catalog.load_snapshot(path)` and `ap.catalog.export_snapshot(path)`.
`ap.catalog.passport("requests")` returns the same structured profile available
from `anshpy passport requests --json`.
`ap.capabilities.inspect(name)` reports installed providers without importing
them. `ap.capabilities.select(name, prefer="alias")` returns the chosen alias;
`ap.capabilities.resolve(...)` explicitly imports and returns that provider's
original module. A preference can fall back to another installed provider, and
the selection result reports when that happens. Capability membership does not
make provider APIs interchangeable, and AnshPy never installs a provider.
`probe` is an explicit hardware query for PyTorch, TensorFlow, JAX, or CuPy; it
imports that backend and checks device visibility without running a workload.
`provenance` and `advisories` make explicit, bounded requests to PyPI. The
provenance command checks up to three files from the latest release and shows
publisher fields and attestation counts when present, but AnshPy does not
cryptographically verify them. Advisory links are available as
`ap.catalog.info(alias).advisory_urls` and in `explain` output; the live
vulnerability lookup uses the latest release. `security audit` separately
reads installed distribution metadata and explicitly sends package names and
versions to OSV. It covers installed distributions discoverable by
`importlib.metadata`, reports partial or ambiguous scans, and never imports
their code. An empty OSV result does not prove a package is secure. The Python
API is `ap.security_audit.audit_installed()`.
`wheel check` explicitly queries PyPI for the installed release (or the latest
release when the package is absent) and compares wheel filename tags and
`Requires-Python` with the current interpreter. Install AnshPy's optional wheel
extra when needed with `python -m pip install 'anshpy[wheel]'`. The report
distinguishes a compatible wheel from a source distribution that may need a
local build; it does not download files or guarantee that dependency
resolution will succeed.

`anshpy conflicts` scans filesystem entries on `sys.path` for possible
standard-library shadowing, compares top-level import metadata with catalog
distribution names, and reports duplicate installed distribution metadata. It
does not import integration modules or invoke custom import finders. Zip paths
and custom import mechanisms are coverage limits. Add
`--check-dependencies pip` or `--check-dependencies uv` to run that package
manager's read-only check; no package manager is launched by default.

`anshpy performance` launches isolated child processes to measure `import
anshpy` and first access to `anshpy.random`, then compares medians with the
configured time and Python-allocation budgets. Interpreter startup is excluded;
`tracemalloc` is active during timing, and native extension memory is not
included. Measurements should be compared on the same Python build and
platform.

Pull requests run a 36-cell latest-only lane: six integrations, two Python
endpoints (3.11 and 3.14), and three operating systems. A nightly scheduled
workflow and `workflow_dispatch` run the 108-cell evidence matrix on the same
dimensions with minimum, sample, and latest tracks. This includes 72 minimum
and latest boundary cells plus 36 sample cells. Each cell records requested
and installed package versions, runner, source revision, workflow run, and
outcome. Missing cells are shown and incomplete evidence cannot be bundled in
the CI-built package. These observations prove only the configured releases;
other intermediate versions are not exhaustively tested.

The dashboard, per-cell results, and CI-built distributions are retained as
90-day workflow artifacts. On a published GitHub Release, CI attaches the
source distribution, wheel, JSON compatibility report, and HTML dashboard to
that release. The package includes the same complete JSON observations, which
`doctor`, `passport`, and `policy` can read offline.

The configured minimum/sample versions are NumPy 2.3.5/2.4.1, pandas
3.0.0/3.1.0, Requests 2.33.0/2.33.1, HTTPX 0.27.2/0.28.1, Rich 13.9.4/14.2.0,
and Click 8.1.8/8.2.1. The latest track resolves a compatible release at or
above the configured sample. The optional extras use the same lower bounds.
Requests uses 2.33.0 because PyPI lists it as the fix for an advisory affecting
lower releases ([2.32.3 release metadata](https://pypi.org/pypi/requests/2.32.3/json)).

### Plugins

Plugins publish a callable entry point in the `anshpy.integrations` group. The
provider returns `IntegrationSpec` records and can call
`anshpy.plugin_sdk.validate_integrations` before returning them. The consuming
project must explicitly allow the provider in its `pyproject.toml`:

```toml
[tool.anshpy.plugins]
allow = ["my-metrics:metrics"]
```

Here `my-metrics` is the installed distribution name and `metrics` is the
entry-point name. The plugin distribution registers the provider like this:

```toml
[project.entry-points."anshpy.integrations"]
metrics = "my_metrics.anshpy_plugin:provide_integrations"
```

`provide_integrations()` returns a tuple of validated `IntegrationSpec`
records. For example:

```python
from anshpy.plugin_sdk import IntegrationSpec, validate_integrations


def provide_integrations():
    return validate_integrations(
        IntegrationSpec(
            alias="my_metric",
            module_name="my_metrics",
            distribution_name="my-metrics",
            extra=None,
            category="analytics",
            tags=("metrics",),
            support_tier="experimental",
            description="Metric calculations for my application.",
            python_note="See my-metrics for supported Python versions.",
            platform_note="See my-metrics for platform support.",
        )
    )
```

`anshpy plugins list` only reads metadata; `anshpy plugins validate`
loads and validates allowlisted providers. `anshpy plugins audit --json`
reports package metadata, allowlist decisions, and verification gaps without
loading provider code. An allowlist entry is a permission decision, not a
security certification; the report does not verify package provenance or
publisher identity. The explicit `validate` command runs allowlisted provider
code, validates the returned integration records against the core registry,
and reports whether code may have run if validation fails. Application code can use
`ap.plugins.get("my_metric")` or `ap.plugins.my_metric`; plugin aliases are
kept under `ap.plugins` to avoid changing the core root namespace. Allowlisting
is a trust decision because loading a provider executes its code.

The `anshpy stubs --write` command regenerates the checked-in package stub from
the registry. CI uses `anshpy stubs --check` to catch stale editor completions.
Flat aliases reuse the upstream module's type information when its package
provides annotations and is available in the type-checking environment.
Missing optional packages do not become mandatory dependencies; their alias
types fall back through the generated stub's ignored imports. Category access
remains broad because those namespaces are dynamic.

Deprecated aliases will include a `DeprecationWarning`, replacement alias,
migration note, and removal target. They remain available for at least two
minor release cycles and through the next major release. No aliases are
currently deprecated.

`anshpy migrate list` reports the current migration table. `anshpy migrate
scan <paths...>` statically parses bounded Python source files for deprecated
AnshPy imports, attributes, and `getattr` calls; it never executes scanned
code. The scanner prunes virtual environments and build directories. Dynamic
alias construction and shadowed local names may require manual review.

Team rules live in `[tool.anshpy.policy]` in `pyproject.toml`:

```toml
[tool.anshpy.policy]
profile = "production"
max_support_tier = "supported"
require_installed = true
require_tested_version_range = false
require_compatibility_evidence = false
```

`anshpy policy show` displays the active profile; `anshpy policy check <aliases...>`
evaluates selected aliases using local metadata and bundled CI observations. The
built-in profiles are `development`, `production`, and `strict`. Policy checks
do not query package indexes or import integration code.

The scheduled/on-demand CI workflow tests configured floors, sample releases,
and pip's latest compatible versions. The pull-request lane tests latest only.
`doctor` and `passport` report endpoint evidence and mark the range as
incomplete if either boundary endpoint has not passed. Intermediate versions
are not exhaustively tested.
Platform and wheel notes are static catalog guidance; these commands do not
query package indexes.

AnshPy is a convenience namespace, not a dependency resolver or environment
manager. Use pip, uv, or another packaging tool to manage dependencies and
isolated environments. Each integration inherits the platform and Python
support of its upstream project.

## Project name status

The public package and import name is `anshpy`, chosen to avoid the existing
`unipy` import-name collision. A direct PyPI registry lookup for `anshpy`
returned 404 on December 4, 2026; check the name again before publishing,
since package availability can change.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development and integration guidance.

Project repository: <https://github.com/thebeast00001/unipy>
