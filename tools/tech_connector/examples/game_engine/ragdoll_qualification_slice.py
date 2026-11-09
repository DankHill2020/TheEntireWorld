"""Build the real skinned/physical character used by packaged ragdoll qualification."""

from __future__ import annotations

from pathlib import Path

from tech_connector.examples.game_engine.native_skinned_character_slice import (
    create_skinned_character_sample,
)
from tech_connector.game_engine.scene.federated_scene_service import (
    load_federated_scene,
    save_federated_scene,
)


def create_ragdoll_qualification_sample(path: str | Path) -> Path:
    destination = Path(path).expanduser().resolve()
    create_skinned_character_sample(destination)
    document, blobs = load_federated_scene(destination)
    runtime = dict(document.metadata.get("runtime_world") or {})
    entities = [dict(value) for value in runtime.get("entities") or ()]
    character = next(value for value in entities if value.get("name") == "Character")
    character.update({
        "name": "Player",
        "transform": {"position": [0.0, 1.0, 0.0]},
        "rigid_body": {
            "dynamic": True, "mass": 8.0, "linear_damping": 0.08,
            "angular_damping": 0.12, "continuous_collision": True,
        },
        "collider": {
            "shape": "capsule", "radius": 0.35, "half_height": 0.65,
            "half_extents": [0.35, 1.0, 0.35], "friction": 0.7,
        },
        "physical_animation": {
            "joint_id": "native_fbx::root", "pose_drive_strength": 0.9,
            "damping": 0.65, "maximum_force": 1800.0,
            "physics_blend": 1.0, "muscle_strength": 1.0, "ragdoll_weight": 1.0,
        },
    })
    entities.insert(1, {
        "name": "TipBody", "transform": {"position": [0.0, 2.0, 0.0], "rotation": [90.0, 0.0, 0.0]},
        "rigid_body": {
            "dynamic": True, "mass": 2.0, "linear_damping": 0.08,
            "angular_damping": 0.12, "continuous_collision": True,
        },
        "collider": {"shape": "sphere", "radius": 0.22, "half_extents": [0.22, 0.22, 0.22]},
        "physical_animation": {
            "joint_id": "native_fbx::tip", "pose_drive_strength": 0.8,
            "damping": 0.6, "maximum_force": 900.0,
            "physics_blend": 1.0, "muscle_strength": 1.0, "ragdoll_weight": 0.65,
        },
    })
    runtime["entities"] = entities
    runtime["hud_text"] = "TC Ragdoll Qualification"
    runtime["tick"] = [{
        "node_id": "player_move", "operation": "character.move",
        "arguments": ["Player", 2.0, 18.0, 24.0, 0.25, "free_3d"],
    }]
    runtime["simulation"] = {
        "fixed_timestep_seconds": 1.0 / 120.0, "maximum_substeps": 8,
        "floor_enabled": True,
    }
    document.metadata["runtime_world"] = runtime
    document.rig_graph.metadata["runtime_skeleton_id"] = "tc.skeleton.scene"
    return save_federated_scene(destination, document, blobs=blobs)


__all__ = ["create_ragdoll_qualification_sample"]
