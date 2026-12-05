# ADR 0001: Lazy package namespace

- Status: accepted for the MVP
- Date: 2026-12-04

## Context

AnshPy should offer one explicit entry point for selected third-party packages
without reimplementing their APIs, importing unused packages, or changing the
user's environment.

## Decision

- Expose flat aliases and category views through `anshpy` module attributes.
- Resolve aliases with module-level `__getattr__` and
  `importlib.import_module()` on first access.
- Return the original module and cache it on the `anshpy` module.
- Keep integration metadata local, validated, and immutable; expose it through
  an offline catalog API.
- Keep each upstream distribution in an independent packaging extra.
- Never install packages from attribute access.
- Preserve import failures unless the requested top-level integration itself
  is missing.

## Consequences

The core stays small and works without optional integrations. Catalog searches
do not import integrations. The façade does not solve dependency conflicts or
provide strong per-library static typing. Integrations are attributes, not
synthetic `anshpy.*` submodules, and star imports do not export them.

## Package name

The original `unipy` import name conflicts with an existing PyPI project.
The public package and import name is therefore `anshpy`. Recheck distribution
name availability before publishing a release.
