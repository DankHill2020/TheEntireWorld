"""Find low-discontinuity loop windows in an animation FBX or glTF/GLB."""

from __future__ import annotations

import json
from math import degrees
from pathlib import Path
import sys

import bpy


values = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
if len(values) not in {1, 3}:
    raise ValueError("Expected -- INPUT.(fbx|gltf|glb) [MIN_FRAMES MAX_FRAMES]")
source = Path(values[0]).resolve()
minimum = int(values[1]) if len(values) == 3 else 18
maximum = int(values[2]) if len(values) == 3 else 50

bpy.ops.wm.read_factory_settings(use_empty=True)
if source.suffix.lower() == ".fbx":
    bpy.ops.import_scene.fbx(filepath=str(source), use_anim=True)
elif source.suffix.lower() in {".gltf", ".glb"}:
    bpy.ops.import_scene.gltf(filepath=str(source))
else:
    raise ValueError(f"Unsupported animation format: {source.suffix}")

armature = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
action = armature.animation_data.action if armature.animation_data else None
if action is None:
    action = next(iter(bpy.data.actions))
first, last = (int(round(value)) for value in action.frame_range)
scene = bpy.context.scene
fps = float(scene.render.fps) / max(1.0e-9, float(scene.render.fps_base))

preferred = {
    "pelvis", "spine_01", "spine_02", "spine_03", "neck_01", "head",
    "upperarm_l", "lowerarm_l", "hand_l", "upperarm_r", "lowerarm_r", "hand_r",
    "thigh_l", "calf_l", "foot_l", "thigh_r", "calf_r", "foot_r",
}


def suffix(name: str) -> str:
    return name.split(":")[-1]


bones = [bone for bone in armature.pose.bones if suffix(bone.name).lower() in preferred]
pelvis = next(
    (bone for bone in armature.pose.bones if suffix(bone.name).lower() in {"pelvis", "hips"}),
    bones[0],
)
samples = {}
for frame in range(first, last + 1):
    scene.frame_set(frame)
    samples[frame] = {
        "rotations": [bone.matrix.to_quaternion().normalized() for bone in bones],
        "pelvis": (armature.matrix_world @ pelvis.matrix).translation.copy(),
        "heading": (armature.matrix_world @ pelvis.matrix).to_quaternion().normalized(),
    }

candidates = []
for start in range(first, last):
    for span in range(minimum, maximum + 1):
        end = start + span
        if end > last:
            break
        a, b = samples[start], samples[end]
        angles = [degrees(left.rotation_difference(right).angle) for left, right in zip(a["rotations"], b["rotations"])]
        pose_error = sum(angles) / max(1, len(angles))
        heading_error = degrees(a["heading"].rotation_difference(b["heading"]).angle)
        delta = b["pelvis"] - a["pelvis"]
        # Prefer a true two-contact gait cycle over a deceptively similar
        # half-cycle, while still letting the pose seam dominate the score.
        duration = span / fps
        score = pose_error + heading_error * 0.35 + max(0.0, 0.72 - duration) * 18.0
        candidates.append({
            "start": start,
            "end": end,
            "frames": span + 1,
            "seconds": round(duration, 4),
            "pose_error_degrees": round(pose_error, 4),
            "heading_error_degrees": round(heading_error, 4),
            "pelvis_delta": [round(value, 5) for value in delta],
            "speed": round(delta.length / max(duration, 1.0e-9), 5),
            "score": round(score, 4),
        })

result = {
    "source": str(source),
    "action": action.name,
    "frame_range": [first, last],
    "fps": fps,
    "bones": [bone.name for bone in bones],
    "candidates": sorted(candidates, key=lambda row: row["score"])[:20],
}
print("TC_MOTION_LOOPS_BEGIN")
print(json.dumps(result, indent=2))
print("TC_MOTION_LOOPS_END")
