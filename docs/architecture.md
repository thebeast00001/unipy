# AnshPy MVP architecture

## Public contract

`import anshpy as ap` exposes flat aliases such as `ap.np`, `ap.pd`, and
`ap.random`, plus category views such as `ap.data.np` and `ap.stdlib.random`.
Access to one alias imports only its configured module. Both access paths return
the same original module object. Aliases are attributes, not real
`anshpy.*` submodules.

## Resolution flow

1. Python imports `anshpy` without importing optional integrations.
2. Module-level `__getattr__` checks the static registry or returns a cached
   category view.
3. The loader serializes first access to that alias and calls
   `importlib.import_module`.
4. A missing third-party integration becomes `MissingIntegrationError` with
   upstream install commands. Standard-library failures pass through, and
   broken third-party imports keep their original error with an AnshPy note.
5. The original module is cached in the `anshpy` module namespace, so flat and
   categorized access share one object.

`anshpy.catalog` reads the same immutable registry. Listing, searching, and
looking up records do not import integrations or access the network. Registry
validation runs when the package loads and rejects duplicate aliases,
namespace collisions, and malformed metadata.

`anshpy.catalog.passport(alias)` and `anshpy passport <alias>` expose a
versioned integration profile. It reads installed distribution metadata locally
and labels compatibility evidence, wheel checks, online security findings,
provenance verification, and alternatives as unavailable until each source has
actually supplied that data. The passport command does not import the target
integration or contact a package index.

`anshpy.capabilities.inspect(name)` reports which declared providers are
installed without importing them. `select` chooses a provider alias and can
honor a preference with an explicit fallback indicator. `resolve` is the
separate operation that imports the selected provider and returns its original
module. Capability groups describe related tools; they do not promise API
interchangeability, and resolution never installs packages.

`anshpy diagnose <alias>` is an explicit import operation. It reports the
exception chain and classifies absent integrations, missing transitive modules,
native-library failures, and other package initialization errors. Its
repair-plan commands are review-only; AnshPy never runs them. Importing the
selected package can execute that package's normal initialization code.

`anshpy.environment.capture()` records interpreter details and installed
integration versions from local package metadata without importing those
integration packages. `export(path)` writes an atomic, versioned JSON snapshot;
`compare(before, after)` validates both files and reports field-level changes.
Snapshots omit user names, host names, executable paths, and environment
variables. A difference report describes state and does not assert that one
environment is compatible with another.

`anshpy.security_audit.audit_installed()` and `anshpy security audit` enumerate
installed distribution metadata and query OSV for those PyPI package versions.
This is an explicit network operation: it sends package names and versions,
does not import package code, and reports incomplete or ambiguous metadata
instead of treating it as a clean audit. An empty result is not a security
guarantee. `advisories` remains a separate lookup for a package's latest PyPI
release.

`anshpy wheel check <alias>` explicitly queries PyPI for the installed release
or latest release and compares wheel tags and `Requires-Python` with the current
interpreter. The `wheel` optional extra provides the PyPA `packaging` tag
implementation. The report distinguishes compatible wheels, source-build-only
releases, unavailable data, and partial file metadata; it does not download or
install files or promise dependency resolution.

AnshPy relies on Python's normal import machinery for module loading and
`sys.modules` caching. The small per-alias lock prevents duplicate first-access
work and allows different integrations to initialize independently.

## Dependency policy

The core has no runtime dependencies. The six curated third-party
integrations have individual package extras with the CI-tested minimum as a
lower bound; experimental records can be
installed directly by their upstream distribution name. Standard-library
modules need no distribution or extra. Extras make installation convenient;
they do not isolate dependencies or guarantee that every combination
resolves. Users should use their environment manager and separate environments
when packages cannot coexist.

AnshPy never installs packages at runtime. Normal imports and local catalog
queries do not contact a registry. The explicit `provenance`, `advisories`,
and `wheel check` commands use bounded PyPI JSON requests; `security audit`
uses bounded OSV batch requests. Missing top-level packages raise
`MissingIntegrationError` with pip/uv commands. Missing transitive imports and
other `ImportError` failures keep their original exception and traceback, with
an AnshPy diagnostic note that distinguishes an upstream import failure from
an absent package.

## Plugins and snapshots

Plugins register providers in the `anshpy.integrations` Python entry-point
group. AnshPy discovers entry-point metadata without loading provider code.
Providers run only when their exact `distribution:entry-point` identifier is
listed under `[tool.anshpy.plugins].allow` and a caller explicitly validates
or requests a plugin alias. Their records are validated together with the
core registry for alias and category conflicts. Plugin aliases are available
under `anshpy.plugins`, not as new root attributes.

`anshpy.catalog.export_snapshot` writes a schema-versioned JSON copy of the
built-in registry. The snapshot can be inspected and validated offline. CI
also exports compatibility results as workflow artifacts and builds static
HTML and JSON dashboard files from those result records.

## Project name

The project uses `anshpy` for both its distribution and import package name.
This avoids the known `unipy` import-name collision. Recheck PyPI name
availability immediately before publishing.

## Command-line diagnostics

`anshpy doctor`, `explain`, `fingerprint`, and `plan` read local registry and
distribution metadata. `doctor --check pip|uv` explicitly delegates a local
consistency check to the selected package manager. The planner only prints
commands. `anshpy trace` imports the selected integration and reports the
loader's elapsed time and outcome.

The fingerprint omits usernames, hostnames, environment variables, and
executable paths. CI tests each curated integration at its configured minimum
version and pip's latest compatible version. Packaged evidence validates the
requested and installed floor, sample, and latest releases for every
Python/platform cell. It does not claim that other versions between those
releases were exhaustively tested. Platform
and wheel notes are static registry text, not package-index queries. Accelerator
probes import only the selected backend and report visible devices without
running a model workload. PyPI provenance results are informational; AnshPy
does not verify signatures or attestations.
