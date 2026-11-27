"""Retarget licensed KinemIQ mocap GLBs onto the built-in John character.

The input directory contains one GLB per runtime role.  Each GLB uses the
shared KinemIQ humanoid skeleton and carries the original source credit and
license in the accompanying catalog metadata.
"""

from __future__ import annotations

import hashlib
import json
from math import atan2, cos, radians, sin
from pathlib import Path
import sys

import bpy
from mathutils import Matrix, Vector

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from tech_connector.game_engine.integration.blender_build_ual_john_library import (  # noqa: E402
    SOURCE_TO_JOHN,
    _by_suffix,
    _solve_chain_to_world,
)


CLIPS = {
    # Keep locomotion in the straight-travel UAL family so cadence can be
    # calibrated exactly and transitions retain a consistent posture.
    "idle": ("idle_loop.glb", "stand", True),
    "walk": ("walk_loop.glb", "stand", True),
    # UAL's L/R names are opposite TC's runtime +X=right convention. Bind by
    # measured root-travel sign rather than filename label.
    "walk_forward_left": ("walk_fwd_r_loop.glb", "stand", True),
    "walk_forward_right": ("walk_fwd_l_loop.glb", "stand", True),
    "strafe_left": ("walk_r_loop.glb", "stand", True),
    "strafe_right": ("walk_l_loop.glb", "stand", True),
    "walk_backward": ("walk_bwd_loop.glb", "stand", True),
    "walk_backward_left": ("walk_bwd_r_loop.glb", "stand", True),
    "walk_backward_right": ("walk_bwd_l_loop.glb", "stand", True),
    "run": ("jog_fwd_loop.glb", "stand", True),
    # Use the genuine short lateral cycles for run strafing, retimed to a
    # faster game cadence. This reads sideways without the long ACCAD take's
    # jig-like crossover sequence or a forward-run silhouette.
    "run_forward_left": ("walk_fwd_r_loop.glb", "stand", True),
    "run_forward_right": ("walk_fwd_l_loop.glb", "stand", True),
    "run_strafe_left": ("walk_r_loop.glb", "stand", True),
    "run_strafe_right": ("walk_l_loop.glb", "stand", True),
    "run_backward": ("walk_bwd_loop.glb", "stand", True),
    "run_backward_left": ("walk_bwd_r_loop.glb", "stand", True),
    "run_backward_right": ("walk_bwd_l_loop.glb", "stand", True),
    "sprint": ("sprint_loop.glb", "stand", True),
    "jump_start": ("jump_start.glb", "air", False),
    "jump_loop": ("jump_loop.glb", "air", True),
    "land": ("jump_land.glb", "stand", False),
    # Use one captured 100STYLE crouched family rather than pushing ordinary
    # walk poses downward after retargeting. The sideways take contains real
    # low lateral footwork; the former generated version was the main reason
    # crouched A/D still read as a forward walk.
    # The compression frame of the validated landing take is a clean,
    # conventional game crouch on John: flat separated feet, knees forward,
    # hips back, and the head up. Freeze that proven pose for crouch idle.
    "crouch_idle": ("jump_land.glb", "stand", True),
    "crouch_walk": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_forward_left": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_forward_right": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_left": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_right": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_backward": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_backward_left": ("crouch_fwd_loop.glb", "stand", True),
    "crouch_backward_right": ("crouch_fwd_loop.glb", "stand", True),
    # Use the crawl source for prone idle too. The separate lying clip rests
    # John's face and wrist on the floor and is not a gameplay-ready pose.
    "crawl_idle": ("accad_crawl.glb", "crawl", True),
    "crawl": ("accad_crawl.glb", "crawl", True),
    "crawl_forward_left": ("accad_crawl.glb", "crawl", True),
    "crawl_forward_right": ("accad_crawl.glb", "crawl", True),
    "crawl_left": ("accad_crawl.glb", "crawl", True),
    "crawl_right": ("accad_crawl.glb", "crawl", True),
    "crawl_backward": ("accad_crawl.glb", "crawl", True),
    "crawl_backward_left": ("accad_crawl.glb", "crawl", True),
    "crawl_backward_right": ("accad_crawl.glb", "crawl", True),
    "melee": ("punch_cross.glb", "stand", False),
}

REFERENCE_SPEEDS = {
    "idle": 0.0,
    "walk": 1.356 / 1.333,
    "walk_forward_left": (1.04 ** 2 + 1.04 ** 2) ** 0.5 / 1.333,
    "walk_forward_right": (1.04 ** 2 + 1.04 ** 2) ** 0.5 / 1.333,
    "strafe_left": 0.835 / 1.333,
    "strafe_right": 0.939 / 1.333,
    "walk_backward": 1.46 / 1.333,
    "walk_backward_left": (1.36 ** 2 + 1.36 ** 2) ** 0.5 / 1.333,
    "walk_backward_right": (1.36 ** 2 + 1.36 ** 2) ** 0.5 / 1.333,
    "run": 5.217 / 0.933,
    "run_forward_left": 5.217 / 0.933,
    "run_forward_right": 5.217 / 0.933,
    # The 1.333 s captures are retimed to a 22/30 s cycle. Their average
    # lateral travel becomes about 1.2 m/s, which is visibly faster than the
    # walk-strafe while retaining clean plants.
    "run_strafe_left": 1.2,
    "run_strafe_right": 1.2,
    "run_backward": 5.217 / 0.933,
    "run_backward_left": 5.217 / 0.933,
    "run_backward_right": 5.217 / 0.933,
    "sprint": 5.739 / 0.667,
    "crouch_idle": 0.0,
    # Measured from the low-discontinuity two-contact windows selected below.
    "crouch_walk": 1.565,
    "crouch_forward_left": 1.565, "crouch_forward_right": 1.565,
    "crouch_left": 1.565, "crouch_right": 1.565,
    "crouch_backward": 1.565,
    "crouch_backward_left": 1.565, "crouch_backward_right": 1.565,
    "crawl_idle": 0.0,
    # ACCAD Male2_A11 travels about 3.22 m in 12.37 s. The former guessed
    # 0.825 m/s reference made the controller outrun the hands and knees.
    # Use one clean 90-frame crawl cycle and resample it to 60 frames.
    "crawl": (3.22 / 12.37) * 1.5,
    "crawl_forward_left": (3.22 / 12.37) * 1.5,
    "crawl_forward_right": (3.22 / 12.37) * 1.5,
    "crawl_left": (3.22 / 12.37) * 1.5,
    "crawl_right": (3.22 / 12.37) * 1.5,
    "crawl_backward": (3.22 / 12.37) * 1.5,
    "crawl_backward_left": (3.22 / 12.37) * 1.5,
    "crawl_backward_right": (3.22 / 12.37) * 1.5,
}

# The 100STYLE downloads are multi-cycle mocap excerpts. Shipping the whole
# take as a single repeated clip produced a cadence discontinuity at its seam.
# These windows are the lowest-error full gait cycles measured by
# blender_analyze_motion_loops.py (average seam error under four degrees).
SOURCE_WINDOWS = {}

LICENSE = {
    "license": "CC0-1.0, CC BY 4.0, and CC BY 3.0",
    "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
    "credit": ("Universal Animation Library by Quaternius; "
               "The 100STYLE Dataset by Ian Mason, Sebastian Starke, and Taku Komura; "
               "Open Motion Project by ACCAD / The Ohio State University"),
    "source_url": "https://kinemiq.app/sources/",
    "changes": "KinemIQ excerpts cycle-trimmed, resampled to 30 fps, and retargeted onto John.",
    "attributions": [
        {"roles": ["idle", "walk", "walk_forward_left", "walk_forward_right",
                   "strafe_left", "strafe_right", "walk_backward", "walk_backward_left",
                   "walk_backward_right", "run", "run_forward_left", "run_forward_right",
                   "run_strafe_left", "run_strafe_right", "run_backward",
                   "run_backward_left", "run_backward_right",
                   "sprint", "jump_start", "jump_loop",
                   "land", "crouch_backward", "crouch_backward_left", "crouch_backward_right",
                   "melee"],
         "license": "CC0-1.0",
         "credit": "Universal Animation Library by Quaternius",
         "url": "https://quaternius.com/packs/universalanimationlibrary.html"},
        {"roles": ["crouch_idle", "crouch_walk", "crouch_forward_left",
                   "crouch_forward_right", "crouch_left", "crouch_right"],
         "license": "CC BY 4.0",
         "credit": "The 100STYLE Dataset - Ian Mason, Sebastian Starke, and Taku Komura",
         "url": "https://www.ianxmason.com/100style/"},
        {"roles": ["crawl_idle", "crawl", "crawl_forward_left", "crawl_forward_right",
                   "crawl_left", "crawl_right", "crawl_backward", "crawl_backward_left",
                   "crawl_backward_right"], "license": "CC BY 3.0",
         "credit": "Open Motion Project by ACCAD / The Ohio State University",
         "url": "https://accad.osu.edu/research/motion-lab/mocap-system-and-data"},
    ],
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _import_source(path: Path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    arms = [obj for obj in bpy.data.objects if obj not in before and obj.type == "ARMATURE"]
    if len(arms) != 1:
        raise ValueError(f"Expected one KinemIQ armature in {path}; found {len(arms)}")
    source = arms[0]
    if not source.animation_data or not source.animation_data.action:
        raise ValueError(f"KinemIQ clip has no active action: {path}")
    return source, source.animation_data.action


def _import_target(path: Path):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(path), use_anim=False, ignore_leaf_bones=False)
    arms = [obj for obj in bpy.data.objects if obj not in before and obj.type == "ARMATURE"]
    if len(arms) != 1:
        raise ValueError(f"Expected one John armature in {path}; found {len(arms)}")
    target = arms[0]
    meshes = [obj for obj in bpy.data.objects if obj not in before and obj.type == "MESH"]
    return target, meshes


def _is_finger(source_name: str) -> bool:
    return any(source_name.startswith(prefix) for prefix in (
        "index_", "middle_", "ring_", "pinky_", "thumb_",
    ))


def _rest_point(armature, bone_name: str) -> Vector:
    return (armature.matrix_world @ armature.pose.bones[bone_name].bone.matrix_local).translation


def _solve_two_bone_to_world(armature, upper_name: str, lower_name: str,
                             endpoint_name: str, desired_world: Vector,
                             pole_world: Vector) -> None:
    """Analytically solve a limb without changing either bone length."""
    upper = armature.pose.bones[upper_name]
    lower = armature.pose.bones[lower_name]
    endpoint = armature.pose.bones[endpoint_name]
    world_to_armature = armature.matrix_world.inverted_safe()
    hip = (armature.matrix_world @ upper.matrix).translation
    knee = (armature.matrix_world @ lower.matrix).translation
    ankle = (armature.matrix_world @ endpoint.matrix).translation
    first_length = max(1.0e-6, (knee - hip).length)
    second_length = max(1.0e-6, (ankle - knee).length)
    reach = desired_world - hip
    distance = min(max(reach.length, 1.0e-5), first_length + second_length - 1.0e-4)
    direction = reach.normalized()
    along = (first_length * first_length - second_length * second_length + distance * distance) / (2.0 * distance)
    height = max(0.0, first_length * first_length - along * along) ** 0.5
    pole = pole_world - hip
    pole -= direction * pole.dot(direction)
    if pole.length < 1.0e-6:
        pole = Vector((0.0, 0.0, 1.0))
        pole -= direction * pole.dot(direction)
    pole.normalize()
    solved_knee = hip + direction * along + pole * height

    upper_world = armature.matrix_world @ upper.matrix
    current_upper = (armature.matrix_world @ lower.matrix).translation - hip
    upper_rotation = current_upper.rotation_difference(solved_knee - hip)
    upper.matrix = world_to_armature @ (
        Matrix.Translation(hip) @ upper_rotation.to_matrix().to_4x4()
        @ Matrix.Translation(-hip) @ upper_world
    )
    bpy.context.view_layer.update()

    solved_knee = (armature.matrix_world @ lower.matrix).translation
    lower_world = armature.matrix_world @ lower.matrix
    current_lower = (armature.matrix_world @ endpoint.matrix).translation - solved_knee
    lower_rotation = current_lower.rotation_difference(desired_world - solved_knee)
    lower.matrix = world_to_armature @ (
        Matrix.Translation(solved_knee) @ lower_rotation.to_matrix().to_4x4()
        @ Matrix.Translation(-solved_knee) @ lower_world
    )
    bpy.context.view_layer.update()


def _retarget_basis_rotation(source, source_name: str, target, target_name: str):
    """Move a pose delta through each rig's authored rest-space basis.

    Blender's matrix_basis channels are expressed in the bone's own rest
    axes. Copying their quaternion values between rigs with different bone
    rolls turns flexion into twist (most visibly folding the spine backward).
    Convert the delta to world rest space, then into the target bone's rest
    space before assigning it.
    """
    source_pose = source.pose.bones[source_name]
    target_pose = target.pose.bones[target_name]
    source_rest = (
        source.matrix_world @ source_pose.bone.matrix_local
    ).to_quaternion().normalized()
    target_rest = (
        target.matrix_world @ target_pose.bone.matrix_local
    ).to_quaternion().normalized()
    source_basis = source_pose.matrix_basis.to_quaternion().normalized()
    world_delta = source_rest @ source_basis @ source_rest.inverted()
    return (target_rest.inverted() @ world_delta @ target_rest).normalized()


def build(source_dir: Path, target_path: Path, output_dir: Path,
          roles: tuple[str, ...] | None = None) -> dict:
    source_dir, target_path, output_dir = (
        path.resolve() for path in (source_dir, target_path, output_dir)
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "tech_connector.john_motion_library.v1",
        **LICENSE,
        "target_sha256": _sha256(target_path),
        "source_files": {},
        "clips": {},
    }

    selected = roles or tuple(CLIPS)
    unknown = sorted(set(selected) - set(CLIPS))
    if unknown:
        raise ValueError("Unknown roles: " + ", ".join(unknown))
    for role in selected:
        file_name, stance, loop = CLIPS[role]
        bpy.ops.wm.read_factory_settings(use_empty=True)
        source_path = source_dir / file_name
        source, action = _import_source(source_path)
        target, meshes = _import_target(target_path)
        target_names = {
            source_name: _by_suffix(target.pose.bones, suffix).name
            for source_name, suffix in SOURCE_TO_JOHN.items()
        }
        for source_name in SOURCE_TO_JOHN:
            if source_name not in source.pose.bones:
                raise ValueError(f"{source_path.name} is missing {source_name}")

        source_pelvis_rest = _rest_point(source, "pelvis")
        target_pelvis_rest = _rest_point(target, target_names["pelvis"])
        source_left_rest = _rest_point(source, "hand_l")
        target_left_rest = _rest_point(target, target_names["hand_l"])
        source_right_rest = _rest_point(source, "hand_r")
        target_right_rest = _rest_point(target, target_names["hand_r"])
        source_head_rest = _rest_point(source, "Head")
        target_head_rest = _rest_point(target, target_names["Head"])

        def body_basis(pelvis: Vector, head: Vector, left: Vector, right: Vector):
            lateral = (left - right).normalized()
            up = (head - pelvis).normalized()
            forward = lateral.cross(up).normalized()
            up = forward.cross(lateral).normalized()
            return lateral, forward, up

        source_lateral, source_forward, source_up = body_basis(
            source_pelvis_rest, source_head_rest, source_left_rest, source_right_rest,
        )
        target_lateral, target_forward, target_up = body_basis(
            target_pelvis_rest, target_head_rest, target_left_rest, target_right_rest,
        )
        limb_scales = {}
        for upper, lower, endpoint in (
            ("upperarm_l", "lowerarm_l", "hand_l"),
            ("upperarm_r", "lowerarm_r", "hand_r"),
            ("thigh_l", "calf_l", "foot_l"),
            ("thigh_r", "calf_r", "foot_r"),
        ):
            for joint in (lower, endpoint):
                source_length = (_rest_point(source, joint) - _rest_point(source, upper)).length
                target_length = (
                    _rest_point(target, target_names[joint])
                    - _rest_point(target, target_names[upper])
                ).length
                limb_scales[joint] = target_length / max(source_length, 1.0e-6)

        scene = bpy.context.scene
        source_fps = float(scene.render.fps) / max(1.0e-9, float(scene.render.fps_base))
        scene.render.fps = 30
        target.animation_data_clear()
        target.animation_data_create()
        for pose in target.pose.bones:
            pose.rotation_mode = "QUATERNION"
            pose.matrix_basis.identity()

        first = int(round(action.frame_range[0]))
        last = int(round(action.frame_range[1]))
        source_first, source_last = first, last
        if role in SOURCE_WINDOWS:
            window_first, window_last = SOURCE_WINDOWS[role]
            source_first = max(first, min(last, window_first))
            source_last = max(source_first + 1, min(last, window_last))
        if role.startswith("crawl_") and role != "crawl_idle" or role == "crawl":
            # The ACCAD take contains several starts/stops. Frames 101..190
            # are its clean repeating hand/knee cycle (frame 191 is the
            # closest pose match to frame 101), so ship only that loop.
            source_first = min(last, first + 101)
            source_last = min(last, first + 190)
            frames = 60
        elif role in SOURCE_WINDOWS:
            frames = max(2, round((source_last - source_first) / source_fps * 30.0) + 1)
        elif role.startswith("crouch_") and role != "crouch_idle" or role == "crouch_walk":
            frames = 31
        elif role.startswith("run_"):
            frames = 23
        else:
            frames = 2 if role in {"crouch_idle", "crawl_idle"} else max(2, last - first + 1)
        # Freeze prone idle at the middle of the crawl cycle, where John's
        # head is raised and both forearms support the torso. Motion matching
        # can then enter the moving clip at its closest matching phase.
        crawl_idle_frame = last
        scene.frame_start, scene.frame_end = 0, frames - 1
        for output_frame in range(frames):
            if role == "crouch_idle":
                source_frame = first + round((last - first) * 0.30)
            elif role == "crawl_idle":
                source_frame = crawl_idle_frame
            else:
                source_offset = round(
                    output_frame * (source_last - source_first) / max(1, frames - 1)
                )
                # The side-walk take travels in one direction. Time reversal
                # gives the opposite lead/recovery sequence while preserving
                # the captured body mechanics and the exact cyclic seam.
                source_frame = (
                    source_last - source_offset
                    if (
                        (role == "crouch_right" and file_name == "crouched_sw.glb")
                        or (role == "crouch_backward" and file_name == "crouch_fwd_loop.glb")
                    )
                    else source_first + source_offset
                )
            scene.frame_set(source_frame)
            for pose in target.pose.bones:
                pose.matrix_basis.identity()
            bpy.context.view_layer.update()
            mirrored_lateral_run = role == "run_strafe_right" and file_name == "female1_c24_sidestepleft.glb"

            def sampled_name(name: str) -> str:
                if not mirrored_lateral_run:
                    return name
                if name.endswith("_l"):
                    return name[:-2] + "_r"
                if name.endswith("_r"):
                    return name[:-2] + "_l"
                return name

            for source_name, target_name in target_names.items():
                sample_name = sampled_name(source_name)
                source_pose = source.pose.bones[sample_name]
                target_pose = target.pose.bones[target_name]
                if source_name != "root":
                    # The source mannequin and John use incompatible finger
                    # rest axes and proportions.  Retargeting the source's
                    # compact curl produces the rigid hook silhouette seen in
                    # game.  Keep John's authored neutral hand shape until a
                    # dedicated hand-pose profile is available; this is also
                    # stable across locomotion crossfades.
                    target_pose.rotation_quaternion = (
                        Matrix.Identity(3).to_quaternion()
                        if _is_finger(source_name)
                        else _retarget_basis_rotation(source, sample_name, target, target_name)
                    )
                bpy.context.view_layer.update()

            limb_direction_angles = {
                "crouch_forward_left": 45.0, "crouch_forward_right": -45.0,
                "crouch_left": 90.0, "crouch_right": -90.0,
                "crouch_backward": 180.0, "crouch_backward_left": 135.0,
                "crouch_backward_right": -135.0,
                "crawl_forward_left": 45.0, "crawl_forward_right": -45.0,
                "crawl_left": 90.0, "crawl_right": -90.0,
                "crawl_backward": 180.0, "crawl_backward_left": 135.0,
                "crawl_backward_right": -135.0,
            }

            def desired(source_bone_name: str, anchor_name: str) -> Vector:
                sample_bone_name = sampled_name(source_bone_name)
                sample_anchor_name = sampled_name(anchor_name)
                source_point = (
                    source.matrix_world @ source.pose.bones[sample_bone_name].matrix
                ).translation
                source_anchor = (
                    source.matrix_world @ source.pose.bones[sample_anchor_name].matrix
                ).translation
                target_anchor = (
                    target.matrix_world @ target.pose.bones[target_names[anchor_name]].matrix
                ).translation
                relative = source_point - source_anchor
                lateral = relative.dot(source_lateral)
                if mirrored_lateral_run:
                    lateral = -lateral
                forward = relative.dot(source_forward)
                up = relative.dot(source_up)
                # crouched_sw already contains authored lateral placement.
                # Rotating it another 90 degrees turns it back into forward
                # leg travel, exactly the visual failure this source fixes.
                direction_angle = 0.0 if (
                    file_name in {"crouched_sw.glb", "crouched_bw.glb"}
                    or (file_name == "crouch_fwd_loop.glb" and role.startswith("crouch"))
                ) else limb_direction_angles.get(role, 0.0)
                # Orientation-warp only the running lower body. The torso and
                # arm pump stay camera-facing, as in an aim/strafe controller.
                if role in {"run_strafe_left", "run_strafe_right"} and source_bone_name.startswith("hand_"):
                    direction_angle = 0.0
                angle = radians(direction_angle)
                if role.startswith("crawl_"):
                    # A full 90-degree rotation sends a prone hand underneath
                    # the opposite shoulder. Preserve each limb's own side
                    # while converting the alternating forward reach into a
                    # bounded lateral shuffle.
                    original_lateral = lateral
                    lateral = original_lateral + forward * sin(angle) * 0.45
                    forward = forward * cos(angle) - original_lateral * sin(angle) * 0.25
                else:
                    lateral, forward = (
                        lateral * cos(angle) + forward * sin(angle),
                        -lateral * sin(angle) + forward * cos(angle),
                    )
                # The UAL mannequin has a much wider shoulder action than John.
                # Pull locomotion hands toward the sagittal plane so the arms
                # swing like a third-person game character instead of opening
                # into the near-T silhouettes visible in the runtime capture.
                if source_bone_name in {"hand_l", "hand_r"} and (
                    role in {"walk", "run", "sprint", "jump_start", "jump_loop"}
                    or role.startswith("crouch")
                ):
                    if role in {"jump_start", "jump_loop"}:
                        # UAL's jump uses a wide balance pose.  On John's broad
                        # shoulders it reads as a near T-pose, so retain the
                        # authored vertical motion while narrowing the hands.
                        lateral *= 0.28
                    else:
                        lateral *= 0.45 if role in {"run", "sprint"} else 0.68
                mapped = (
                    target_lateral * lateral
                    + target_forward * forward
                    + target_up * up
                )
                return target_anchor + mapped * limb_scales[source_bone_name]

            for upper, lower, endpoint in (
                ("upperarm_l", "lowerarm_l", "hand_l"),
                ("upperarm_r", "lowerarm_r", "hand_r"),
                ("thigh_l", "calf_l", "foot_l"),
                ("thigh_r", "calf_r", "foot_r"),
            ):
                _solve_chain_to_world(
                    target, target_names[upper], target_names[lower],
                    target_names[endpoint], desired(endpoint, upper),
                    desired(lower, upper),
                )

            if stance != "air":
                contacts = ("hand_l", "hand_r", "foot_l", "foot_r", "calf_l", "calf_r") \
                    if stance == "crawl" else ("foot_l", "foot_r")
                contact_bones = [target.pose.bones[target_names[name]] for name in contacts]
                floor = min((target.matrix_world @ bone.matrix).translation.z for bone in contact_bones)
                pelvis = target.pose.bones[target_names["pelvis"]]
                pelvis_rest = (target.matrix_world @ pelvis.bone.matrix_local).to_quaternion()
                pelvis.location += (
                    pelvis_rest.inverted() @ Vector((0.0, 0.0, 0.04 - floor))
                ) / target.matrix_world.to_scale().x
                bpy.context.view_layer.update()

            if (
                file_name == "crouch_fwd_loop.glb"
                and role in limb_direction_angles
                and role != "crouch_backward"
            ):
                # Reuse the approved deep forward-crouch body, but generate a
                # bounded in-place step for the requested travel direction.
                # Each foot remains on its own side of the body, eliminating
                # the crossed-leg and full-split failures of rotated captures.
                angle = radians(limb_direction_angles[role])
                body = max(0.5, (target_head_rest - target_pelvis_rest).length)
                pelvis_point = (
                    target.matrix_world @ target.pose.bones[target_names["pelvis"]].matrix
                ).translation
                feet = [
                    (target.matrix_world @ target.pose.bones[target_names[f"foot_{side}"]].matrix).translation
                    for side in ("l", "r")
                ]
                knees = [
                    (target.matrix_world @ target.pose.bones[target_names[f"calf_{side}"]].matrix).translation
                    for side in ("l", "r")
                ]
                base_forward = sum(
                    (point - pelvis_point).dot(target_forward) for point in feet
                ) / len(feet)
                frame_floor = min(point.dot(target_up) for point in feet)
                travel = (target_lateral * sin(angle) + target_forward * cos(angle)).normalized()
                # A forward stride cannot be rotated one-for-one into a side
                # step: doing so creates an enormous split. Sideways crouch is
                # a compact shuffle; diagonals interpolate toward full stride.
                step_scale = 0.20 + 0.80 * abs(cos(angle))
                for side, sign in (("l", 1.0), ("r", -1.0)):
                    limb_index = 0 if side == "l" else 1
                    source_foot = feet[limb_index]
                    authored_lateral = (source_foot - pelvis_point).dot(target_lateral)
                    authored_lateral = sign * max(abs(authored_lateral), body * 0.15)
                    step = (source_foot - pelvis_point).dot(target_forward) - base_forward
                    foot = (
                        pelvis_point + target_lateral * authored_lateral
                        + target_forward * base_forward
                        + travel * step * step_scale
                    )
                    lateral = (foot - pelvis_point).dot(target_lateral)
                    if side == "l" and lateral < body * 0.14:
                        foot += target_lateral * (body * 0.14 - lateral)
                    elif side == "r" and lateral > -body * 0.14:
                        foot += target_lateral * (-body * 0.14 - lateral)
                    # Preserve the approved forward clip's exact lift and knee
                    # bend. Only its horizontal step displacement changes.
                    source_height = source_foot.dot(target_up)
                    redirected_height = frame_floor + (source_height - frame_floor) * step_scale
                    foot += target_up * (redirected_height - foot.dot(target_up))
                    knee = knees[limb_index] + (foot - source_foot)
                    knee_lateral = (knee - pelvis_point).dot(target_lateral)
                    knee_limit = sign * body * 0.12
                    if side == "l" and knee_lateral < knee_limit:
                        knee += target_lateral * (knee_limit - knee_lateral)
                    elif side == "r" and knee_lateral > knee_limit:
                        knee += target_lateral * (knee_limit - knee_lateral)
                    for _ in range(5):
                        _solve_chain_to_world(
                            target, target_names[f"thigh_{side}"], target_names[f"calf_{side}"],
                            target_names[f"foot_{side}"], foot, knee,
                        )
                bpy.context.view_layer.update()

            if role.startswith("crouch") and role != "crouch_idle" and file_name in {
                "crouched_fw.glb", "crouched_sw.glb", "crouched_bw.glb",
            }:
                # 100STYLE's authored "crouched" walk is only a shallow knee
                # bend. On John its pelvis sits around 0.80 m, so locomotion
                # visibly stands up from the approved 0.49 m crouch idle. Keep
                # the captured cadence and upper-body motion, but lower the
                # pelvis and re-solve both legs to their captured floor contacts.
                body = max(0.5, (target_head_rest - target_pelvis_rest).length)
                foot_targets = {
                    side: (target.matrix_world @ target.pose.bones[target_names[f"foot_{side}"]].matrix).translation.copy()
                    for side in ("l", "r")
                }
                pelvis = target.pose.bones[target_names["pelvis"]]
                pelvis_world = target.matrix_world @ pelvis.matrix
                # The capture is only a shallow crouch. Add enough compression
                # to read clearly as crouched without forcing the knees into
                # the crossed, floor-level fold produced by the old 0.36-body
                # correction.
                pelvis_world.translation -= target_up * body * 0.18
                pelvis.matrix = target.matrix_world.inverted_safe() @ pelvis_world
                bpy.context.view_layer.update()
                pelvis_point = (target.matrix_world @ pelvis.matrix).translation
                phase = output_frame / max(1, frames - 1) * 6.283185307179586
                gait_floor = min(point.dot(target_up) for point in foot_targets.values())
                for side, sign, phase_offset in (("l", 1.0, 0.0), ("r", -1.0, 3.141592653589793)):
                    # A crouch reads cleanly only when the knee tracks over a
                    # shoulder-width foot. Enforce that silhouette while the
                    # source target continues to provide forward gait travel.
                    foot_target = foot_targets[side]
                    if file_name == "crouched_fw.glb":
                        foot_lateral = (foot_target - pelvis_point).dot(target_lateral)
                        foot_target += target_lateral * (sign * body * 0.18 - foot_lateral)
                        foot_forward = (foot_target - pelvis_point).dot(target_forward)
                        foot_target += target_forward * (
                            max(-body * 0.18, min(body * 0.18, foot_forward)) - foot_forward
                        )
                        foot_height = foot_target.dot(target_up)
                        foot_target += target_up * (
                            min(foot_height, gait_floor + body * 0.10) - foot_height
                        )
                        knee_target = (
                            pelvis_point + target_lateral * sign * body * 0.21
                            + target_forward * body * 0.27 - target_up * body * 0.32
                        )
                    else:
                        # Preserve the captured lateral/backward step target.
                        # Put the knee partway toward that foot with a modest
                        # forward pole so it cannot fold inward or backward.
                        horizontal = foot_target - pelvis_point
                        horizontal -= target_up * horizontal.dot(target_up)
                        knee_target = (
                            pelvis_point + horizontal * 0.46
                            + target_forward * body * 0.14 - target_up * body * 0.30
                        )
                    for _ in range(4):
                        _solve_chain_to_world(
                            target, target_names[f"thigh_{side}"], target_names[f"calf_{side}"],
                            target_names[f"foot_{side}"], foot_target, knee_target,
                        )

                    if file_name != "crouched_fw.glb":
                        continue

                    # Replace the source's long hanging arms with the compact,
                    # bent-elbow guard used by modern third-person crouch walks.
                    # The small opposing swing prevents a frozen upper body.
                    swing = sin(phase + phase_offset) * body * 0.055
                    hand_target = (
                        pelvis_point + target_lateral * sign * body * 0.18
                        + target_forward * (body * 0.36 + swing)
                        + target_up * body * 0.18
                    )
                    elbow_target = (
                        pelvis_point + target_lateral * sign * body * 0.38
                        + target_forward * (body * 0.07 - swing * 0.35)
                        + target_up * body * 0.36
                    )
                    for _ in range(4):
                        _solve_chain_to_world(
                            target, target_names[f"upperarm_{side}"], target_names[f"lowerarm_{side}"],
                            target_names[f"hand_{side}"], hand_target, elbow_target,
                        )
                bpy.context.view_layer.update()

            if role.startswith("crouch") and file_name == "__procedural_crouch__":
                # Retarget the upper-body character of the captured crouch,
                # then solve John's legs analytically. A geometric two-bone
                # solve cannot cross, stretch, or flip the knees and keeps a
                # conventional game-ready shoulder-width stance.
                pelvis = target.pose.bones[target_names["pelvis"]]
                pelvis_world = target.matrix_world @ pelvis.matrix
                body = max(0.5, (target_head_rest - target_pelvis_rest).length)
                pelvis_world.translation -= target_up * body * 0.24
                pelvis.matrix = target.matrix_world.inverted_safe() @ pelvis_world
                bpy.context.view_layer.update()
                pelvis_point = (target.matrix_world @ pelvis.matrix).translation
                for side, sign in (("l", 1.0), ("r", -1.0)):
                    foot_target = (
                        pelvis_point + target_lateral * sign * body * 0.16
                        + target_forward * body * 0.16
                    )
                    foot_target += target_up * (4.0 - foot_target.dot(target_up))
                    knee_pole = (
                        pelvis_point + target_lateral * sign * body * 0.18
                        + target_forward * body * 0.48
                        - target_up * body * 0.18
                    )
                    _solve_two_bone_to_world(
                        target, target_names[f"thigh_{side}"], target_names[f"calf_{side}"],
                        target_names[f"foot_{side}"], foot_target, knee_pole,
                    )
                    target.pose.bones[target_names[f"foot_{side}"]].rotation_quaternion = Matrix.Identity(3).to_quaternion()
                bpy.context.view_layer.update()

            if role.startswith("crawl"):
                # Build a stable commando crawl on John's proportions. The
                # source supplies cadence, while explicit body-relative
                # targets avoid the source/target proportion mismatch. John
                # is authored in centimeters, so every height is derived from
                # his torso length; the former meter-sized constants buried
                # the entire prone pose inside the floor.
                for pose in target.pose.bones:
                    pose.matrix_basis.identity()
                bpy.context.view_layer.update()
                phase = output_frame / max(1, frames - 1) * 6.283185307179586
                angle = radians(limb_direction_angles.get(role, 0.0))
                travel = (target_forward * cos(angle) + target_lateral * sin(angle)).normalized()
                body = max(0.5, (target_head_rest - target_pelvis_rest).length)
                pelvis = target.pose.bones[target_names["pelvis"]]
                pelvis_world = target.matrix_world @ pelvis.matrix
                pivot = pelvis_world.translation
                prone_rotation = target_up.rotation_difference(target_forward).to_matrix().to_4x4()
                pelvis_world = (
                    Matrix.Translation(pivot) @ prone_rotation
                    @ Matrix.Translation(-pivot) @ pelvis_world
                )
                pelvis_world.translation += target_up * (
                    body * 0.35 - pelvis_world.translation.dot(target_up)
                    + body * 0.025 * (1.0 - cos(phase * 2.0))
                )
                pelvis.matrix = target.matrix_world.inverted_safe() @ pelvis_world
                bpy.context.view_layer.update()

                stride = body * 0.22
                floor_height = body * 0.06
                joint_height = body * 0.20
                pelvis_point = (target.matrix_world @ pelvis.matrix).translation
                for side, sign, offset in (("l", 1.0, 0.0), ("r", -1.0, 3.141592653589793)):
                    step = cos(phase + offset) * stride
                    hand = (pelvis_point + target_lateral * sign * body * 0.24
                            + target_forward * body * 0.42 + travel * step)
                    hand += target_up * (floor_height - hand.dot(target_up))
                    elbow = (pelvis_point + target_lateral * sign * body * 0.22
                             + target_forward * body * 0.10 + travel * step * 0.45)
                    elbow += target_up * (joint_height - elbow.dot(target_up))
                    for _ in range(4):
                        _solve_chain_to_world(
                            target, target_names[f"upperarm_{side}"], target_names[f"lowerarm_{side}"],
                            target_names[f"hand_{side}"], hand, elbow,
                        )

                    foot = (pelvis_point + target_lateral * sign * body * 0.18
                            - target_forward * body * 0.65 - travel * step * 0.75)
                    foot += target_up * (floor_height - foot.dot(target_up))
                    knee = (pelvis_point + target_lateral * sign * body * 0.34
                            - target_forward * body * 0.22 - travel * step * 0.80)
                    knee += target_up * (joint_height - knee.dot(target_up))
                    for _ in range(4):
                        _solve_chain_to_world(
                            target, target_names[f"thigh_{side}"], target_names[f"calf_{side}"],
                            target_names[f"foot_{side}"], foot, knee,
                        )
                bpy.context.view_layer.update()

                neck = target.pose.bones[target_names["neck_01"]]
                neck_world = target.matrix_world @ neck.matrix
                neck_pivot = neck_world.translation
                neck.matrix = target.matrix_world.inverted_safe() @ (
                    Matrix.Translation(neck_pivot)
                    @ Matrix.Rotation(radians(-58.0), 4, target_lateral)
                    @ Matrix.Translation(-neck_pivot)
                    @ neck_world
                )
                bpy.context.view_layer.update()

            if file_name == "crouched_sw.glb":
                # 100STYLE's Side Walk is captured with the performer facing
                # across the travel path. Normalize that authored body yaw so
                # John's torso remains camera-forward while retaining the
                # genuine lateral leg and balance motion.
                pelvis = target.pose.bones[target_names["pelvis"]]
                head = target.pose.bones[target_names["Head"]]
                left_shoulder = target.pose.bones[target_names["upperarm_l"]]
                right_shoulder = target.pose.bones[target_names["upperarm_r"]]
                pelvis_point = (target.matrix_world @ pelvis.matrix).translation
                head_point = (target.matrix_world @ head.matrix).translation
                left_point = (target.matrix_world @ left_shoulder.matrix).translation
                right_point = (target.matrix_world @ right_shoulder.matrix).translation
                posed_lateral = (left_point - right_point).normalized()
                posed_up = (head_point - pelvis_point).normalized()
                posed_forward = posed_lateral.cross(posed_up).normalized()
                yaw = atan2(
                    target_up.dot(posed_forward.cross(target_forward)),
                    posed_forward.dot(target_forward),
                )
                pelvis_world = target.matrix_world @ pelvis.matrix
                pelvis.matrix = target.matrix_world.inverted_safe() @ (
                    Matrix.Translation(pelvis_point)
                    @ Matrix.Rotation(yaw, 4, target_up)
                    @ Matrix.Translation(-pelvis_point)
                    @ pelvis_world
                )
                bpy.context.view_layer.update()

            for target_name in target_names.values():
                pose = target.pose.bones[target_name]
                pose.keyframe_insert("location", frame=output_frame)
                pose.keyframe_insert("rotation_quaternion", frame=output_frame)
                pose.keyframe_insert("scale", frame=output_frame)

        target.animation_data.action.name = f"TC_John_{role}_GameLibrary"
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
        source_hash = _sha256(source_path)
        report["source_files"][role] = {
            "path": str(source_path), "sha256": source_hash,
        }
        report["clips"][role] = {
            "path": str(output), "frames": frames, "fps": 30,
            "loop": loop, "source_action": action.name,
            "source_sha256": source_hash, "sha256": _sha256(output),
            "reference_speed": REFERENCE_SPEEDS.get(role, 0.0),
        }
        print(f"TC_JOHN_MOCAP {role} {frames} {output}", flush=True)

    report_path = output_dir / "john_motion_library.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) not in {3, 4}:
        raise SystemExit("Expected KINEMIQ_CLIP_DIR JOHN.fbx OUTPUT_DIR [role,role]")
    roles = tuple(value for value in args[3].split(",") if value) if len(args) == 4 else None
    result = build(*(Path(value) for value in args[:3]), roles=roles)
    print(f"TC_JOHN_MOCAP_LIBRARY_OK {len(result['clips'])}", flush=True)
