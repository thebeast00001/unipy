# AnshPy roadmap

## V1 foundation

| # | Feature | Status |
| --- | --- | --- |
| 1 | Lazy imports that return the original module object | Implemented |
| 2 | Registry metadata for aliases, import paths, distributions, extras, and categories | Implemented |
| 3 | Standard-library and third-party source metadata | Implemented |
| 4 | Flat aliases and categorized access | Implemented |
| 5 | Registry validation for duplicate aliases and invalid entries | Implemented |
| 6 | Missing-package errors that retain the original cause | Implemented |
| 7 | pip/uv install hints without running an installer | Implemented |
| 8 | Offline `catalog.list`, `catalog.info`, and tag search | Implemented |
| 9 | Support tiers and Python/platform notes per integration | Implemented |
| 10 | Diagnostics that distinguish missing packages from broken imports | Implemented |

The catalog has 177 entries, including 112 standard-library aliases. Six
third-party integrations have the
`supported` tier and are configured in the integration CI matrix; other
third-party mappings are marked `experimental`. Standard-library entries are
marked `core`.

## Compatibility evidence contract

| Requirement | Status |
| --- | --- |
| Define `core`, `supported`, and `experimental` contracts and required evidence | Implemented in README and enforced by tests |
| Derive release observations from CI package installs | Implemented; reports exact minimum, sample, and latest tested versions |
| Run latest-version checks on pull requests | Implemented; 36 cells across six integrations, two Python endpoints, and three OSes |
| Run boundary checks nightly or on demand | Implemented; 108 cells (72 minimum/latest boundaries plus 36 sample cells) |
| Test lazy import identity, package mapping, missing-package guidance, and smoke behavior for each supported alias | Implemented; CI gates the supported registry against these tests and the matrix |
| Require compatibility evidence before promoting an experimental alias | Implemented as a registry/matrix/test contract gate |
| Attach compatibility evidence to every published GitHub Release | Implemented as a release workflow; first live release run is pending a published release |

Compatibility evidence covers the configured versions and environments; it is
not proof for every upstream release between the tested points.

## V1.x

| # | Feature | Status |
| --- | --- | --- |
| 11 | Read-only `anshpy doctor` report | Implemented |
| 12 | Machine-readable JSON diagnostics | Implemented |
| 13 | `anshpy explain <alias>` showing alias, import path, distribution, and extra | Implemented |
| 14 | Installed-version report with tested-range status | Implemented; CI floor, sample, and latest evidence |
| 15 | Import trace with integration load times | Implemented |
| 16 | Environment fingerprint for reproducible bug reports | Implemented |
| 17 | Detection of common import-name/distribution-name mistakes | Implemented |
| 18 | Wheel and platform availability notes | Implemented as static catalog notes |
| 19 | Read-only dependency health checks delegated to pip/uv | Implemented |
| 20 | Install plans for a chosen package set, without execution | Implemented |

CI compatibility evidence tests each curated integration's configured
minimum, fixed intermediate sample, and pip's latest compatible version on
Python 3.11 and 3.14 across three operating systems. Pull requests run the
latest track only. `doctor` reports these releases and calls out incomplete
proof. Other versions between samples are not exhaustively tested. Platform
and wheel notes are catalog guidance, not live package-index queries.

## Later

| # | Feature | Status |
| --- | --- | --- |
| 21 | Compatibility dashboard generated from integration CI results | Implemented as workflow artifact and GitHub Release asset |
| 22 | Optional GPU and accelerator capability probes | Implemented for PyTorch, TensorFlow, JAX, and CuPy |
| 23 | Versioned offline registry snapshots | Implemented |
| 24 | PyPI provenance display for packages with attestations | Implemented as explicit online lookup |
| 25 | Security-advisory links in integration metadata | Implemented as links plus explicit PyPI lookup |
| 26 | Community plugin entry-point protocol | Implemented |
| 27 | Plugin allowlists and alias-collision checks | Implemented |
| 28 | Integration conformance kit for plugin authors | Implemented |
| 29 | Deprecation policy with replacement aliases and migration notes | Implemented; no aliases are currently deprecated |
| 30 | Generated type hints and editor-completion improvements | Implemented; flat aliases reuse upstream annotations when available |

## Deprecation policy

AnshPy will add a `DeprecationWarning`, replacement alias, migration note, and
target removal release to each deprecated alias. Deprecated names remain
available for at least two minor release cycles and through the next major
release. The catalog snapshot carries these records. No current aliases have
been deprecated.

## Boundaries

Pull requests run 36 latest-version cells for six curated integrations across
three operating systems and Python 3.11/3.14. The nightly/on-demand boundary
matrix runs 108 cells: minimum, sample, and latest releases on the same
operating-system and Python endpoints. Each CI cell records the requested and
installed package version, Python version, runner label, source revision,
workflow run, and test outcome. The dashboard validates all expected cells and
displays missing ones; only complete evidence can be bundled into the CI-built
package. Artifacts are retained for 90 days, and a release workflow attaches
the package distributions plus JSON/HTML evidence to each published GitHub
Release. Versions other than the configured floor, sample, and latest release
are not exhaustively tested. Hardware probes only
query device visibility. Provenance and vulnerability lookups contact PyPI
only when explicitly requested; provenance metadata is displayed without
cryptographic verification. Plugins run only when explicitly allowlisted and
loaded by the application or by `anshpy plugins validate`.

## Next-generation roadmap

| # | Feature | Status |
| --- | --- | --- |
| 1 | Versioned integration passports with explicit evidence gaps | Implemented; offline v1 schema |
| 2 | Capability-based provider discovery and selection | Implemented; explicit inspect/select/resolve API |
| 3 | Published compatibility evidence from tested package versions | Implemented; bundled into release distributions and attached to GitHub Releases |
| 4 | Root-cause import diagnosis and reviewed repair plans | Implemented; imports are explicit and repair commands never run automatically |
| 5 | Environment capture and comparison | Implemented; versioned offline snapshots and field-level diffs |
| 6 | Installed-environment security reporting | Implemented; explicit OSV queries for installed distributions |
| 7 | Live wheel and platform readiness checks | Implemented; explicit PyPI lookup matched against current Python tags |
| 8 | Plugin conformance and trust reporting | Implemented; metadata audit is non-executing and conformance validation is explicit |
| 9 | Import shadowing and dependency conflict detection | Implemented; bounded offline path/metadata scan with opt-in pip/uv checks |
| 10 | Stronger type support for curated integrations | Implemented; flat aliases reuse upstream module annotations when available |
| 11 | Searchable ecosystem and alternatives graph | Implemented; offline graph and bounded search API/CLI |
| 12 | Import startup and memory performance budgets | Implemented; isolated subprocess measurements with configurable median budgets |
| 13 | Deprecation detection and migration guidance | Implemented; static bounded scanner plus offline migration inventory |
| 14 | Team policy profiles for CI and local audits | Implemented; TOML rules evaluate selected aliases offline |
| 15 | Interoperability with existing environment and lock formats | Implemented; bounded local parsing, comparison, and loss-aware requirements export |

The passport API is `anshpy.catalog.passport(alias)`; the CLI form is
`anshpy passport <alias> [--json]`. Its schema distinguishes local facts from
data that requires an online query or future CI publication. Later roadmap
stages will fill those sections using test results and explicitly requested
package-index lookups.

`anshpy plugins audit` reports installed entry-point metadata, explicit
allowlist state, and unverified provenance without loading provider code.
`anshpy plugins validate` runs allowlisted providers and checks their records
against the registry. A failed check reports code execution as indeterminate
when a provider may have started; allowlisting does not certify safety.

`anshpy conflicts` checks possible filesystem shadowing of catalog imports,
unexpected installed import owners, and duplicate distribution metadata. Its
filesystem scan does not load integration code or invoke custom import finders.
An optional `--check-dependencies pip|uv` delegates dependency consistency to
the selected package manager without changing the environment.

`anshpy ecosystem search` searches integration, import-module, distribution,
category, and capability records offline. `anshpy ecosystem graph` emits the
versioned relationships graph, including declared alternatives. It is built
from the bundled registry and capability definitions and does not contact a
package index.

`anshpy performance` measures root import and first standard-library alias
access in isolated subprocesses. It reports median timing and Python allocation
peaks against configurable budgets; it excludes interpreter startup and native
extension memory and should be compared on matching runtimes.

`anshpy migrate list` presents the registry's deprecation schedule and
replacement guidance. `anshpy migrate scan` statically parses Python source
for direct AnshPy imports, attribute access, and `getattr` use without running
the scanned code. The scanner bounds files and bytes and reports parse or
coverage gaps.

`anshpy policy show` displays the selected built-in or project TOML profile;
`anshpy policy check <aliases...>` evaluates support tier, installation,
tested-range, deprecation, and bundled compatibility-evidence rules using local
data only. It does not import providers or contact package indexes.

Generated `anshpy` stubs now bind each flat alias to its upstream import in
the type-checking surface. Typed optional packages provide their own API types
when installed; missing or untyped integrations remain usable without forcing
all optional AnshPy extras into every environment. Categorized namespace
attributes remain broad because they are resolved dynamically.

`anshpy diagnose <alias> [--json]` explicitly imports the selected integration
to identify missing packages, missing transitive modules, broken imports, and
native-library errors. Package initialization may run in the current process.
The report includes the exception chain and a repair plan for review; AnshPy
does not install packages or execute the suggested commands.
