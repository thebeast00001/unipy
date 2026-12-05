# Contributing

Thanks for helping improve AnshPy. The project keeps its core small and treats
each integration as optional.

## Development setup

Use Python 3.11 or newer, then install the development dependencies from the
repository root:

```console
python -m pip install -e ".[dev]"
```

Run the checks before opening a pull request:

```console
python -m pytest
python -m ruff check .
python -m mypy
```

## Adding an integration

1. Add a frozen `IntegrationSpec` to `src/anshpy/_registry.py` with a unique
   alias, import path, distribution, category, tags, support tier, and
   Python/platform notes. Registry validation runs at import time.
2. For a curated third-party package, add its distribution and its own
   `[project.optional-dependencies]` extra. Experimental entries may omit an
   extra until they are promoted. Standard-library modules have no distribution
   or extra.
3. Add tests for alias resolution and, for third-party packages,
   missing-package guidance. Preserve errors raised by the integration's own
   imports.
4. Document any platform, Python, or upstream installation constraints in the
   record and user-facing documentation.

Do not import integrations from AnshPy's top-level module, add automatic package
installation, or add aliases that collide with AnshPy's core API. Plugins must
publish through the `anshpy.integrations` entry-point group and validate their
records with `anshpy.plugin_sdk.validate_integrations`. Keep plugin providers
side-effect-light because allowlisting and loading a provider executes its code.

## Pull requests

Keep changes focused, explain user-visible behavior, and include tests for
changes to the lazy-loading contract. Avoid claims of compatibility that are
not backed by tested version and platform combinations.
