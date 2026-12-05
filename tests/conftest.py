from collections.abc import Iterator

import pytest

import anshpy
from anshpy._registry import INTEGRATIONS


@pytest.fixture(autouse=True)
def clear_cached_aliases() -> Iterator[None]:
    """Keep lazy attribute state isolated between tests."""
    namespace = vars(anshpy)
    previous = {name: namespace.pop(name) for name in INTEGRATIONS if name in namespace}
    yield
    for name in INTEGRATIONS:
        namespace.pop(name, None)
    namespace.update(previous)
