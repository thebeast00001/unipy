"""Resolve AnshPy aliases using Python's normal import machinery."""

from _thread import RLock as RLockType
from collections import deque
from collections.abc import MutableMapping
from dataclasses import dataclass
from importlib import import_module
from threading import Lock, RLock
from time import perf_counter_ns
from types import ModuleType
from typing import Literal

from ._errors import MissingIntegrationError, annotate_broken_integration
from ._registry import INTEGRATIONS, IntegrationSpec

_locks_guard = Lock()
_alias_locks: dict[str, RLockType] = {}
_events_lock = Lock()


@dataclass(frozen=True, slots=True)
class ImportEvent:
    """Record one AnshPy integration import attempt."""

    alias: str
    module_name: str
    status: Literal["loaded", "missing", "broken"]
    duration_ms: float
    error_type: str | None = None
    error_message: str | None = None
    notes: tuple[str, ...] = ()


_MAX_IMPORT_EVENTS = 256
_import_events: deque[ImportEvent] = deque(maxlen=_MAX_IMPORT_EVENTS)


def get_import_trace() -> tuple[ImportEvent, ...]:
    """Return a stable snapshot of this process's integration import attempts."""
    with _events_lock:
        return tuple(_import_events)


def _bounded_text(value: object, *, limit: int = 2_000) -> str:
    """Render untrusted exception details without letting them grow unbounded."""
    try:
        return str(value)[:limit]
    except Exception:
        return f"<unprintable {type(value).__name__}>"


def _record_event(
    alias: str,
    module_name: str,
    started_ns: int,
    status: Literal["loaded", "missing", "broken"],
    error: Exception | None = None,
) -> None:
    message: str | None = None
    notes: tuple[str, ...] = ()
    if error is not None:
        message = _bounded_text(error)
        raw_notes = getattr(error, "__notes__", ())
        if isinstance(raw_notes, (list, tuple)):
            notes = tuple(_bounded_text(note) for note in raw_notes[:8])
    event = ImportEvent(
        alias=alias,
        module_name=module_name,
        status=status,
        duration_ms=(perf_counter_ns() - started_ns) / 1_000_000,
        error_type=type(error).__name__ if error is not None else None,
        error_message=message,
        notes=notes,
    )
    with _events_lock:
        _import_events.append(event)


def _lock_for(alias: str) -> RLockType:
    """Return the lock that serializes first access to one alias."""
    with _locks_guard:
        lock = _alias_locks.get(alias)
        if lock is None:
            lock = RLock()
            _alias_locks[alias] = lock
        return lock


def load_integration(alias: str, namespace: MutableMapping[str, object]) -> ModuleType:
    """Import an integration on first access and cache its real module object."""
    return load_spec(INTEGRATIONS[alias], namespace)


def load_spec(spec: IntegrationSpec, namespace: MutableMapping[str, object]) -> ModuleType:
    """Load a validated core or plugin spec into a caller-owned namespace."""

    with _lock_for(spec.alias):
        cached = namespace.get(spec.alias)
        if isinstance(cached, ModuleType):
            return cached

        started_ns = perf_counter_ns()
        try:
            module = import_module(spec.module_name)
        except ModuleNotFoundError as error:
            # Preserve internal import failures. Convert a missing prefix of the
            # requested module path into install guidance for its distribution.
            module_parts = spec.module_name.split(".")
            requested_paths = {
                ".".join(module_parts[:length]) for length in range(1, len(module_parts) + 1)
            }
            requested_module_missing = error.name in requested_paths
            if spec.distribution_name is None:
                _record_event(
                    spec.alias,
                    spec.module_name,
                    started_ns,
                    "missing" if requested_module_missing else "broken",
                    error,
                )
                raise
            if not requested_module_missing:
                annotate_broken_integration(error, spec)
                _record_event(spec.alias, spec.module_name, started_ns, "broken", error)
                raise
            _record_event(spec.alias, spec.module_name, started_ns, "missing", error)
            raise MissingIntegrationError(spec) from error
        except Exception as error:
            if spec.distribution_name is not None:
                annotate_broken_integration(error, spec)
            _record_event(spec.alias, spec.module_name, started_ns, "broken", error)
            raise

        namespace[spec.alias] = module
        _record_event(spec.alias, spec.module_name, started_ns, "loaded")
        return module
