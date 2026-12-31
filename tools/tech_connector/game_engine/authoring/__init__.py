"""Game authoring services with lazy compatibility exports."""

from __future__ import annotations
from importlib import import_module
from typing import Any

from .. import _resolve_legacy_export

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
    value = _resolve_legacy_export(__name__, name, _MODULES, _OWNERS)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(_OWNERS))

__all__: list[str] = []
