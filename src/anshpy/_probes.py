"""Explicit accelerator capability probes for selected integrations."""

from __future__ import annotations

from importlib import import_module
from typing import Any

from ._registry import IntegrationSpec


def probe(spec: IntegrationSpec) -> dict[str, Any]:
    """Import one selected backend and report devices it can see."""
    result: dict[str, Any] = {"alias": spec.alias, "backend": spec.module_name}
    if spec.module_name not in {"torch", "tensorflow", "jax", "cupy"}:
        return {
            **result,
            "status": "unsupported-backend",
            "devices": [],
            "note": "AnshPy has no capability adapter for this integration.",
        }
    try:
        backend = import_module(spec.module_name)
        if spec.module_name == "torch":
            cuda_available = bool(backend.cuda.is_available())
            devices = [
                {"name": backend.cuda.get_device_name(index), "kind": "cuda"}
                for index in range(backend.cuda.device_count())
            ] if cuda_available else []
            mps_backend = getattr(getattr(backend, "backends", None), "mps", None)
            mps = bool(
                mps_backend
                and mps_backend.is_built()
                and mps_backend.is_available()
            )
            if mps:
                devices.append({"name": "Apple Metal Performance Shaders", "kind": "mps"})
        elif spec.module_name == "tensorflow":
            raw_devices = backend.config.list_physical_devices("GPU")
            devices = [{"name": device.name, "kind": "gpu"} for device in raw_devices]
        elif spec.module_name == "jax":
            raw_devices = backend.devices()
            devices = [
                {"name": str(device), "kind": str(device.platform)}
                for device in raw_devices
                if str(getattr(device, "platform", "cpu")).casefold() != "cpu"
            ]
        elif spec.module_name == "cupy":
            count = int(backend.cuda.runtime.getDeviceCount())
            devices = []
            for index in range(count):
                raw_name = backend.cuda.runtime.getDeviceProperties(index).get("name", b"GPU")
                if isinstance(raw_name, bytes):
                    name = raw_name.decode(errors="replace")
                else:
                    name = str(raw_name)
                devices.append({"name": name, "kind": "cuda"})
    except ModuleNotFoundError as error:
        module_parts = spec.module_name.split(".")
        requested_paths = {
            ".".join(module_parts[:length]) for length in range(1, len(module_parts) + 1)
        }
        if error.name in requested_paths:
            distribution = spec.distribution_name
            payload: dict[str, Any] = {
                **result,
                "status": "backend-not-installed",
                "error_type": type(error).__name__,
                "error": str(error),
                "devices": [],
            }
            if distribution is not None:
                payload["install_hints"] = [
                    f"python -m pip install {distribution}",
                    f"uv add {distribution}",
                ]
            return payload
        return {
            **result,
            "status": "probe-error",
            "error_type": type(error).__name__,
            "error": str(error),
            "devices": [],
        }
    except Exception as error:
        return {
            **result,
            "status": "probe-error",
            "error_type": type(error).__name__,
            "error": str(error),
            "devices": [],
        }

    return {
        **result,
        "status": "available" if devices else "no-accelerator-visible",
        "devices": devices,
        "note": "A capability probe only; AnshPy does not initialize a model or run a workload.",
    }
