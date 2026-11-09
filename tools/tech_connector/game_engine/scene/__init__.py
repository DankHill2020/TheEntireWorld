"""Native TC scene services exposed without eager cross-package imports."""

from __future__ import annotations
from importlib import import_module
from typing import Any

_OWNERS = {
    "EditableRigGraph": "federated_scene_service", "FederatedSceneDocument": "federated_scene_service",
    "load_federated_scene": "federated_scene_service", "normalize_frame_delta": "scene_delta_contract",
    "object_update_kinds": "scene_delta_contract", "frame_delta_has_gpu_points": "scene_delta_contract",
    "NativeSceneAsset": "native_fbx_service", "import_native_scene": "native_fbx_service",
    "native_scene_import_capabilities": "native_fbx_service", "convert_to_tc": "tc_scene_conversion_service",
    "UsdComposition": "usd_composition_service", "UsdLayerSpec": "usd_composition_service",
    "compose_usd_stage": "usd_composition_service",
}

def __getattr__(name: str) -> Any:
    owner = _OWNERS.get(name)
    if owner is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(f"{__name__}.{owner}"), name)
    globals()[name] = value
    return value

def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_OWNERS))

__all__ = sorted(_OWNERS)
