"""Retarget Quaternius' CC0 Universal Animation Library onto John.

Run with Blender in background mode.  Outputs one baked FBX per runtime role;
the source archive and John FBX remain unchanged.
"""

from __future__ import annotations

import hashlib
import json
from math import radians
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
from blender_tools.Rigging import rigging_host_adapter as retarget  # noqa: E402


SOURCE_TO_JOHN = {
    "root": "origin", "pelvis": "pelvis", "spine_01": "spine1",
    "spine_02": "spine3", "spine_03": "spine5", "neck_01": "neck1",
    "Head": "head1", "clavicle_l": "l_clavicle", "upperarm_l": "l_upperarm",
    "lowerarm_l": "l_lowerarm", "hand_l": "l_hand", "clavicle_r": "r_clavicle",
    "upperarm_r": "r_upperarm", "lowerarm_r": "r_lowerarm", "hand_r": "r_hand",
    "thigh_l": "l_thigh", "calf_l": "l_knee", "foot_l": "l_ankle",
    "ball_l": "l_toe", "thigh_r": "r_thigh", "calf_r": "r_knee",
    "foot_r": "r_ankle", "ball_r": "r_toe",
}

# John otherwise keeps his wide, splayed bind-pose fingers in every clip.
# KinemIQ's normalized library includes authored finger motion, so carry it
# through the same rest-basis conversion as the body instead of leaving the
# hands in a permanent mannequin pose.
for _side in ("l", "r"):
    for _finger in ("index", "middle", "ring", "pinky", "thumb"):
        for _segment in range(1, 4):
            SOURCE_TO_JOHN[f"{_finger}_{_segment:02d}_{_side}"] = (
                f"{_side}_{_finger}_{_segment:02d}"
            )
        SOURCE_TO_JOHN[f"{_finger}_04_leaf_{_side}"] = f"{_side}_{_finger}_04"

CLIPS = {
    "idle": ("Idle_Loop", "stand", True),
    "walk": ("Walk_Loop", "stand", True),
    "run": ("Jog_Fwd_Loop", "stand", True),
    "sprint": ("Sprint_Loop", "stand", True),
    "jump_start": ("Jump_Start", "air", False),
    "jump_loop": ("Jump_Loop", "air", True),
    "land": ("Jump_Land", "stand", False),
    "crouch_idle": ("Crouch_Idle_Loop", "crouch", True),
    "crouch_walk": ("Crouch_Fwd_Loop", "crouch", True),
    "melee": ("Punch_Cross", "stand", False),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _by_suffix(values, suffix: str):
    matches = [value for value in values if value.name == suffix or value.name.endswith(":" + suffix)]
    if len(matches) != 1:
        raise ValueError(f"Expected one bone ending in {suffix!r}; found {len(matches)}")
    return matches[0]


def _action(suffix: str):
    matches = [value for value in bpy.data.actions if value.name == suffix or value.name.endswith("|" + suffix)]
    if len(matches) != 1:
        raise ValueError(f"Expected one action ending in {suffix!r}; found {len(matches)}")
    return matches[0]


def _solve_chain_to_world(armature, upper_name: str, lower_name: str,
                          endpoint_name: str, desired_world: Vector,
                          desired_joint_world: Vector | None = None) -> None:
    """Solve a connected limb while preserving the mocap bend plane.

    Endpoint-only CCD can reach the hand or foot with the elbow/knee on either
    side of the body.  Supplying the source joint target acts as a pole-vector
    constraint and prevents the backward, pinched silhouettes seen on John.
    """
    endpoint = armature.pose.bones[endpoint_name]
    world_to_armature = armature.matrix_world.inverted_safe()
    if desired_joint_world is not None:
        upper = armature.pose.bones[upper_name]
        lower = armature.pose.bones[lower_name]
        for _ in range(2):
            joint_world = armature.matrix_world @ upper.matrix
            pivot = joint_world.translation
            current = (armature.matrix_world @ lower.matrix).translation - pivot
            target = desired_joint_world - pivot
            if current.length >= 1.0e-6 and target.length >= 1.0e-6:
                rotation = current.rotation_difference(target)
                upper.matrix = world_to_armature @ (
                    Matrix.Translation(pivot) @ rotation.to_matrix().to_4x4()
                    @ Matrix.Translation(-pivot) @ joint_world
                )
                bpy.context.view_layer.update()
            joint_world = armature.matrix_world @ lower.matrix
            pivot = joint_world.translation
            current = (armature.matrix_world @ endpoint.matrix).translation - pivot
            target = desired_world - pivot
            if current.length >= 1.0e-6 and target.length >= 1.0e-6:
                rotation = current.rotation_difference(target)
                lower.matrix = world_to_armature @ (
                    Matrix.Translation(pivot) @ rotation.to_matrix().to_4x4()
                    @ Matrix.Translation(-pivot) @ joint_world
                )
                bpy.context.view_layer.update()
        return
    for _ in range(12):
        for joint_name in (lower_name, upper_name):
            joint = armature.pose.bones[joint_name]
            joint_world = armature.matrix_world @ joint.matrix
            pivot = joint_world.translation
            current = (armature.matrix_world @ endpoint.matrix).translation - pivot
            target = desired_world - pivot
            if current.length < 1.0e-6 or target.length < 1.0e-6:
                continue
            rotation = current.rotation_difference(target)
            joint.matrix = world_to_armature @ (
                Matrix.Translation(pivot) @ rotation.to_matrix().to_4x4()
                @ Matrix.Translation(-pivot) @ joint_world
            )
            bpy.context.view_layer.update()


def build(source_path: Path, target_path: Path, output_dir: Path) -> dict:
    source_path, target_path, output_dir = (path.resolve() for path in (source_path, target_path, output_dir))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(source_path), use_anim=True, ignore_leaf_bones=False)
    source_arms = [obj for obj in bpy.data.objects if obj not in before and obj.type == "ARMATURE"]
    if len(source_arms) != 1:
        raise ValueError("Universal Animation Library must contain one armature")
    source = source_arms[0]

    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(target_path), use_anim=False, ignore_leaf_bones=False)
    target_arms = [obj for obj in bpy.data.objects if obj not in before and obj.type == "ARMATURE"]
    if len(target_arms) != 1:
        raise ValueError("John must contain one armature")
    target = target_arms[0]
    meshes = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]
    target_names = {
        source_name: _by_suffix(target.pose.bones, suffix).name
        for source_name, suffix in SOURCE_TO_JOHN.items()
    }
    for source_name in SOURCE_TO_JOHN:
        if source_name not in source.pose.bones:
            raise ValueError(f"Universal Animation Library is missing {source_name}")

    source_pelvis_rest = (source.matrix_world @ source.pose.bones["pelvis"].bone.matrix_local).translation
    source_foot_rest = sum(
        ((source.matrix_world @ source.pose.bones[name].bone.matrix_local).translation
         for name in ("foot_l", "foot_r")), Vector()
    ) * 0.5
    target_pelvis_rest = (target.matrix_world @ target.pose.bones[target_names["pelvis"]].bone.matrix_local).translation
    target_foot_rest = sum(
        ((target.matrix_world @ target.pose.bones[target_names[name]].bone.matrix_local).translation
         for name in ("foot_l", "foot_r")), Vector()
    ) * 0.5
    source_leg_height = (source_pelvis_rest - source_foot_rest).length
    target_leg_height = (target_pelvis_rest - target_foot_rest).length
    translation_scale = target_leg_height / max(source_leg_height, 1.0e-6)
    source_left_rest = (source.matrix_world @ source.pose.bones["hand_l"].bone.matrix_local).translation
    target_left_rest = (target.matrix_world @ target.pose.bones[target_names["hand_l"]].bone.matrix_local).translation
    lateral_sign = 1.0 if ((source_left_rest.x - source_pelvis_rest.x)
                           * (target_left_rest.x - target_pelvis_rest.x)) >= 0.0 else -1.0

    definition_result = retarget._op_retarget_create_definition({"mapping": {
        "name": "UAL1_to_John",
        "slots": {source_name: f"{target.name}:{target_name}"
                  for source_name, target_name in target_names.items()},
    }})
    if not definition_result["ok"]:
        raise RuntimeError(definition_result)
    definition = definition_result["data"]["definition"]
    scene = bpy.context.scene
    scene.render.fps = 30
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "tech_connector.john_motion_library.v1",
        "license": "CC0-1.0", "source_url": "https://quaternius.com/packs/universalanimationlibrary.html",
        "source_sha256": _sha256(source_path), "target_sha256": _sha256(target_path), "clips": {},
    }

    for role, (action_suffix, stance, loop) in CLIPS.items():
        action = _action(action_suffix)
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
        frames = max(2, int(round(action.frame_range[1] - action.frame_range[0])) + 1)
        scene.frame_start, scene.frame_end = 0, frames - 1
        for output_frame in range(frames):
            scene.frame_set(first + output_frame)
            for pose in target.pose.bones:
                pose.matrix_basis.identity()
            bpy.context.view_layer.update()
            for source_name, target_name in target_names.items():
                source_pose = source.pose.bones[source_name]
                target_pose = target.pose.bones[target_name]
                target_pose.matrix_basis.identity()
                if source_name != "root":
                    target_pose.rotation_quaternion = source_pose.matrix_basis.to_quaternion()
                bpy.context.view_layer.update()
            source_pelvis_pose = (source.matrix_world @ source.pose.bones["pelvis"].matrix).translation
            target_pelvis_pose = (target.matrix_world
                                  @ target.pose.bones[target_names["pelvis"]].matrix).translation
            def desired(source_bone_name: str) -> Vector:
                source_point = (source.matrix_world @ source.pose.bones[source_bone_name].matrix).translation
                relative = source_point - source_pelvis_pose
                return target_pelvis_pose + Vector((
                    lateral_sign * relative.x, relative.y, relative.z,
                )) * translation_scale
            for upper, lower, endpoint in (
                ("upperarm_l", "lowerarm_l", "hand_l"),
                ("upperarm_r", "lowerarm_r", "hand_r"),
                ("thigh_l", "calf_l", "foot_l"),
                ("thigh_r", "calf_r", "foot_r"),
            ):
                _solve_chain_to_world(target, target_names[upper], target_names[lower],
                                      target_names[endpoint], desired(endpoint))
            if stance != "air":
                ankles = [target.pose.bones[target_names[name]] for name in ("foot_l", "foot_r")]
                floor = min((target.matrix_world @ ankle.matrix).translation.z for ankle in ankles)
                pelvis = target.pose.bones[target_names["pelvis"]]
                pelvis_rest = (target.matrix_world @ pelvis.bone.matrix_local).to_quaternion()
                pelvis.location += (pelvis_rest.inverted() @ Vector((0.0, 0.0, 0.04 - floor))) / target.matrix_world.to_scale().x
                bpy.context.view_layer.update()
            for target_name in target_names.values():
                pose = target.pose.bones[target_name]
                pose.keyframe_insert("location", frame=output_frame)
                pose.keyframe_insert("rotation_quaternion", frame=output_frame)
                pose.keyframe_insert("scale", frame=output_frame)
        target.animation_data.action.name = f"TC_John_{role}"
        bpy.ops.object.select_all(action="DESELECT")
        for obj in [target, *meshes]:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = target
        output = output_dir / f"John_{role}.fbx"
        bpy.ops.export_scene.fbx(
            filepath=str(output), use_selection=True, object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
            bake_anim=True, bake_anim_use_all_bones=True, bake_anim_use_nla_strips=False,
            bake_anim_use_all_actions=False, bake_anim_simplify_factor=0.0, use_mesh_modifiers=False,
        )
        report["clips"][role] = {"path": str(output), "frames": frames, "fps": 30, "loop": loop,
                                   "source_action": action.name, "sha256": _sha256(output)}
        print(f"TC_JOHN_MOTION {role} {frames} {output}", flush=True)
    (output_dir / "john_motion_library.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) != 3:
        raise SystemExit("Expected UAL1.fbx JOHN.fbx OUTPUT_DIR")
    result = build(*(Path(value) for value in args))
    print(f"TC_JOHN_MOTION_LIBRARY_OK {len(result['clips'])}", flush=True)
