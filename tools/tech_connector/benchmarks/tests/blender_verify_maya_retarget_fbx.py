"""Fresh Blender import proof for a Maya-retargeted skeleton FBX.

Run in background Blender with TC_MAYA_FBX_INPUT and TC_BLENDER_PROOF_OUTPUT.
Only the selected proof JSON is written; the open Blender scene is untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import bpy


def main() -> None:
    source = Path(os.environ["TC_MAYA_FBX_INPUT"]).resolve()
    output = Path(os.environ["TC_BLENDER_PROOF_OUTPUT"]).resolve()
    if not source.is_file() or source.suffix.lower() != ".fbx":
        raise FileNotFoundError(source)
    if output.exists():
        raise FileExistsError(output)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(source))
    armatures = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
    if len(armatures) != 1:
        raise RuntimeError(f"Expected one imported armature, got {len(armatures)}")
    armature = armatures[0]
    actions = [action.name for action in bpy.data.actions]
    bones = [bone.name for bone in armature.pose.bones]
    if not bpy.data.actions:
        raise RuntimeError("Imported FBX has no animation action")
    start, end = (round(value) for value in bpy.data.actions[0].frame_range)
    if end <= start:
        raise RuntimeError("Imported FBX action has no frame range")
    frames = (start, (start + end) // 2, end)
    samples = {}
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        samples[frame] = {
            bone.name: tuple(float(value) for value in bone.matrix.translation)
            for bone in armature.pose.bones
        }
    moving = [
        bone for bone in bones
        if max(
            (sum((a - b) ** 2 for a, b in zip(samples[start][bone], samples[frame][bone])) ** 0.5)
            for frame in frames[1:]
        ) > 0.01
    ]
    report = {
        "schema": "tech_connector.maya_to_blender_animation_reimport.v1",
        "source_fbx": str(source),
        "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "blender_version": bpy.app.version_string,
        "armature": armature.name,
        "bone_count": len(bones),
        "actions": actions,
        "moving_bones": moving,
        "sample_frames": list(frames),
        "verified": len(bones) >= 17 and bool(actions) and bool(moving),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("TC_MAYA_TO_BLENDER_REIMPORT=" + json.dumps(report))
    if not report["verified"]:
        raise RuntimeError("Imported FBX did not retain skeleton animation")


if __name__ == "__main__":
    main()
