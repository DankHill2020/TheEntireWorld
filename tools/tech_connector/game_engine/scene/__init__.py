"""Native TC scene services exposed without eager cross-package imports."""

from __future__ import annotations
from importlib import import_module
from typing import Any

_OWNERS = {
    "EditableRigGraph": "federated_scene_service", "FederatedSceneDocument": "federated_scene_service",
    "load_federated_scene": "federated_scene_service", "normalize_frame_delta": "scene_delta_contract",
    "remap_frame_delta_to_tc": "scene_delta_contract",
    "prepare_round_trip_writeback": "round_trip_writeback_service",
    "execute_round_trip_writeback": "round_trip_writeback_service",
    "round_trip_writeback_capabilities": "round_trip_writeback_service",
    "mesh_topology_sha256": "round_trip_writeback_service",
    "capture_procedural_interchange": "procedural_interchange_service",
    "procedural_reconstruction_plan": "procedural_interchange_service",
    "execute_procedural_reconstruction": "procedural_interchange_service",
    "build_solver_result_capsule": "solver_result_capsule_service",
    "validate_solver_result_capsule": "solver_result_capsule_service",
    "load_solver_capsule_channels": "solver_capsule_replay_service",
    "sample_solver_capsule": "solver_capsule_replay_service",
    "execute_solver_capsule_replay": "solver_capsule_replay_service",
    "build_portable_procedural_graph": "procedural_interchange_service",
    "restore_embedded_source": "source_embedding_service",
    "execute_unreal_procedural_reconstruction": "unreal_procedural_reconstruction_service",
    "reconstruct_blueprint_payload": "unreal_procedural_reconstruction_service",
    "reconstruct_niagara_payload": "unreal_procedural_reconstruction_service",
    "connected_reconstruction_hook_adapters": "procedural_reconstruction_handlers",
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
