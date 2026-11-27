"""Retarget the official Godot TPS demo locomotion set onto John."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tech_connector.game_engine.integration.blender_build_kinemiq_john_library import (  # noqa: E402
    _retarget_basis_rotation,
    _sha256,
)
from tech_connector.game_engine.integration.blender_build_ual_john_library import (  # noqa: E402
    _by_suffix,
    _solve_chain_to_world,
)


SOURCE_TO_JOHN = {
    "root": "origin", "hips": "pelvis", "spine1": "spine1",
    "spine2": "spine3", "chest": "spine5", "neck": "neck1",
    "neck.001": "neck2", "head.001": "head1", "shoulder.L": "l_clavicle",
    "upper_arm.L": "l_upperarm", "forearm.L": "l_lowerarm", "hand.L": "l_hand",
    "shoulder.R": "r_clavicle", "upper_arm.R": "r_upperarm", "forearm.R": "r_lowerarm",
    "hand.R": "r_hand", "thigh.L": "l_thigh", "shin.L": "l_knee",
    "foot.L": "l_ankle", "toe.L": "l_toe", "thigh.R": "r_thigh",
    "shin.R": "r_knee", "foot.R": "r_ankle", "toe.R": "r_toe",
}

CLIPS = {
    "idle": ("Idle-cycle", "stand", True),
    "walk": ("walking_nogun-cycle", "stand", True),
    "run": ("running_nogun-cycle", "stand", True),
    "jump_start": ("jump_1_up", "air", False),
    "jump_loop": ("jump_3_midair-cycle", "air", True),
    "land": ("jump_5_hardlanding", "stand", False),
}


def _action(name: str):
    action = bpy.data.actions.get(name)
    if action is None:
        raise ValueError(f"Godot TPS source has no {name!r} action")
    return action


def _rest_point(armature, bone_name: str) -> Vector:
    return (armature.matrix_world @ armature.pose.bones[bone_name].bone.matrix_local).translation


def build(source_path: Path, target_path: Path, output_dir: Path,
          roles: tuple[str, ...] | None = None) -> dict:
    source_path, target_path, output_dir = (
        path.resolve() for path in (source_path, target_path, output_dir)
    )
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source_path))
    source = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(target_path), use_anim=False, ignore_leaf_bones=False)
    targets = [obj for obj in bpy.data.objects if obj not in before and obj.type == "ARMATURE"]
    if len(targets) != 1:
        raise ValueError(f"Expected one John armature; found {len(targets)}")
    target = targets[0]
    meshes = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]
    target_names = {
        source_name: _by_suffix(target.pose.bones, suffix).name
        for source_name, suffix in SOURCE_TO_JOHN.items()
    }
    missing = [name for name in SOURCE_TO_JOHN if name not in source.pose.bones]
    if missing:
        raise ValueError("Godot TPS source is missing: " + ", ".join(missing))

    source_pelvis_rest = _rest_point(source, "hips")
    target_pelvis_rest = _rest_point(target, target_names["hips"])
    source_left_rest = _rest_point(source, "hand.L")
    target_left_rest = _rest_point(target, target_names["hand.L"])
    lateral_sign = 1.0 if (
        (source_left_rest.x - source_pelvis_rest.x)
        * (target_left_rest.x - target_pelvis_rest.x)
    ) >= 0.0 else -1.0
    limb_scales = {}
    for upper, endpoint in (
        ("upper_arm.L", "hand.L"), ("upper_arm.R", "hand.R"),
        ("thigh.L", "foot.L"), ("thigh.R", "foot.R"),
    ):
        source_length = (_rest_point(source, endpoint) - _rest_point(source, upper)).length
        target_length = (
            _rest_point(target, target_names[endpoint])
            - _rest_point(target, target_names[upper])
        ).length
        limb_scales[endpoint] = target_length / max(source_length, 1.0e-6)

    scene = bpy.context.scene
    scene.render.fps = 30
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "tech_connector.john_motion_library.v1",
        "license": "CC BY 3.0",
        "license_url": "https://creativecommons.org/licenses/by/3.0/",
        "credit": "Godot TPS Demo player animations by Juan Linietsky and Fernando Miguel Calabro",
        "source_url": "https://github.com/godotengine/tps-demo",
        "changes": "Selected actions retargeted and baked onto the Tech Connector John rig.",
        "source_sha256": _sha256(source_path),
        "target_sha256": _sha256(target_path),
        "clips": {},
    }

    selected = roles or tuple(CLIPS)
    unknown = sorted(set(selected) - set(CLIPS))
    if unknown:
        raise ValueError("Unknown roles: " + ", ".join(unknown))
    for role in selected:
        action_name, stance, loop = CLIPS[role]
        action = _action(action_name)
        source.animation_data_create()
        source.animation_data.action = action
        if action.slots:
            source.animation_data.action_slot = action.slots[0]
        target.animation_data_clear()
        target.animation_data_create()
        for pose in target.pose.bones:
            pose.rotation_mode = "QUATERNION"
            pose.matrix_basis.identity()

        first = int(round(action.frame_range[0]))
        last = int(round(action.frame_range[1]))
        frames = max(2, last - first + 1)
        scene.frame_start, scene.frame_end = 0, frames - 1
        for output_frame in range(frames):
            scene.frame_set(first + output_frame)
            for pose in target.pose.bones:
                pose.matrix_basis.identity()
            bpy.context.view_layer.update()
            for source_name, target_name in target_names.items():
                if source_name != "root":
                    target.pose.bones[target_name].rotation_quaternion = _retarget_basis_rotation(
                        source, source_name, target, target_name,
                    )
                bpy.context.view_layer.update()

            def desired(source_name: str, anchor_name: str) -> Vector:
                source_point = (
                    source.matrix_world @ source.pose.bones[source_name].matrix
                ).translation
                source_anchor = (
                    source.matrix_world @ source.pose.bones[anchor_name].matrix
                ).translation
                target_anchor = (
                    target.matrix_world @ target.pose.bones[target_names[anchor_name]].matrix
                ).translation
                relative = source_point - source_anchor
                return target_anchor + Vector(
                    (lateral_sign * relative.x, relative.y, relative.z)
                ) * limb_scales[source_name]

            for upper, lower, endpoint in (
                ("upper_arm.L", "forearm.L", "hand.L"),
                ("upper_arm.R", "forearm.R", "hand.R"),
                ("thigh.L", "shin.L", "foot.L"),
                ("thigh.R", "shin.R", "foot.R"),
            ):
                _solve_chain_to_world(
                    target, target_names[upper], target_names[lower],
                    target_names[endpoint], desired(endpoint, upper),
                )

            if stance != "air":
                ankles = [target.pose.bones[target_names[name]] for name in ("foot.L", "foot.R")]
                floor = min((target.matrix_world @ ankle.matrix).translation.z for ankle in ankles)
                pelvis = target.pose.bones[target_names["hips"]]
                pelvis_rest = (target.matrix_world @ pelvis.bone.matrix_local).to_quaternion()
                pelvis.location += (
                    pelvis_rest.inverted() @ Vector((0.0, 0.0, 0.04 - floor))
                ) / target.matrix_world.to_scale().x
                bpy.context.view_layer.update()

            for target_name in target_names.values():
                pose = target.pose.bones[target_name]
                pose.keyframe_insert("location", frame=output_frame)
                pose.keyframe_insert("rotation_quaternion", frame=output_frame)
                pose.keyframe_insert("scale", frame=output_frame)

        target.animation_data.action.name = f"TC_John_{role}_GodotTPS"
        bpy.ops.object.select_all(action="DESELECT")
        for obj in [target, *meshes]:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = target
        output = output_dir / f"John_{role}.fbx"
        bpy.ops.export_scene.fbx(
            filepath=str(output), use_selection=True,
            object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
            bake_anim=True, bake_anim_use_all_bones=True,
            bake_anim_use_nla_strips=False, bake_anim_use_all_actions=False,
            bake_anim_simplify_factor=0.0, use_mesh_modifiers=False,
        )
        report["clips"][role] = {
            "path": str(output), "frames": frames, "fps": 30,
            "loop": loop, "source_action": action_name, "sha256": _sha256(output),
        }
        print(f"TC_JOHN_GODOT_TPS {role} {frames} {output}", flush=True)

    (output_dir / "john_motion_library.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    return report


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) not in {3, 4}:
        raise SystemExit("Expected GODOT_PLAYER.glb JOHN.fbx OUTPUT_DIR [role,role]")
    roles = tuple(value for value in args[3].split(",") if value) if len(args) == 4 else None
    result = build(*(Path(value) for value in args[:3]), roles=roles)
    print(f"TC_JOHN_GODOT_TPS_LIBRARY_OK {len(result['clips'])}", flush=True)
