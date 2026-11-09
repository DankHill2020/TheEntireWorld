"""Game authoring services with lazy compatibility exports."""

from __future__ import annotations
from importlib import import_module
from typing import Any

_MODULES = (
    "character_intelligence_service", "character_rig_manifest_service", "engine_graph_program_service",
    "game_experience_service", "game_template_service", "level_actor_authoring_service",
    "mechanical_rig_service", "presentation_profile_service", "procedural_biome_service",
    "procedural_generation_service", "procedural_geometry_advanced_service",
    "procedural_graph_tooling_service", "procedural_layout_service", "procedural_mesh_service",
    "procedural_spatial_service", "procedural_task_graph_service", "procedural_workspace_service",
    "quadruped_leg_rig_service", "rig_evaluation_service", "rig_topology_contract",
    "rigging_workspace_service", "surface_attachment_service", "tc_animation_take_service",
    "tc_mesh_modeling_service", "tc_physics_joint_editor_service", "tc_physics_joint_service",
    "tc_ragdoll_service", "tc_rig_template_service", "world_intelligence_service",
)
_OWNERS: dict[str, str] = {}

def __getattr__(name: str) -> Any:
    owner = _OWNERS.get(name)
    if owner is not None:
        value = getattr(import_module(f"{__name__}.{owner}"), name)
        globals()[name] = value
        return value
    for module_name in _MODULES:
        module = import_module(f"{__name__}.{module_name}")
        if hasattr(module, name):
            value = getattr(module, name)
            _OWNERS[name] = module_name
            globals()[name] = value
            return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_OWNERS))

__all__: list[str] = []
