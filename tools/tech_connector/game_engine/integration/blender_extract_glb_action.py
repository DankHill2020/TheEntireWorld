"""Extract one named animation and its armature from a multi-action GLB."""

from __future__ import annotations

from pathlib import Path
import sys

import bpy


def extract(source: Path, destination: Path, action_suffix: str) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source.resolve()))
    armatures = [obj for obj in bpy.data.objects if obj.type == "ARMATURE"]
    if len(armatures) != 1:
        raise ValueError(f"Expected one armature; found {len(armatures)}")
    matches = [action for action in bpy.data.actions
               if action.name == action_suffix or action.name.endswith("|" + action_suffix)
               or action.name.endswith(action_suffix)]
    if len(matches) != 1:
        names = ", ".join(sorted(action.name for action in bpy.data.actions))
        raise ValueError(f"Expected one action ending in {action_suffix!r}; found {len(matches)}. Actions: {names}")
    armature = armatures[0]
    armature.animation_data_create()
    armature.animation_data.action = matches[0]
    if matches[0].slots:
        armature.animation_data.action_slot = matches[0].slots[0]
    bpy.ops.object.select_all(action="DESELECT")
    armature.select_set(True)
    bpy.context.view_layer.objects.active = armature
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(
        filepath=str(destination), export_format="GLB", use_selection=True,
        export_animations=True, export_animation_mode="ACTIVE_ACTIONS",
        export_force_sampling=True,
    )
    print(f"TC_GLTF_ACTION_EXTRACTED {matches[0].name} {destination}", flush=True)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) != 3:
        raise SystemExit("Expected SOURCE.glb DESTINATION.glb ACTION_SUFFIX")
    extract(Path(args[0]), Path(args[1]), args[2])
