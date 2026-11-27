"""Render evenly spaced frames from a baked character FBX for visual QA."""

from __future__ import annotations

from pathlib import Path
import sys

import bpy
from mathutils import Vector


def _look_at(obj, point: Vector) -> None:
    obj.rotation_euler = (point - obj.location).to_track_quat("-Z", "Y").to_euler()


def render_preview(source: Path, output_dir: Path, count: int = 5) -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(source.resolve()), use_anim=True, ignore_leaf_bones=False)
    armature = next(obj for obj in bpy.data.objects if obj.type == "ARMATURE")
    action = armature.animation_data.action
    first, last = (int(round(value)) for value in action.frame_range)

    bpy.ops.mesh.primitive_plane_add(size=20, location=(0.0, 0.0, 0.0))
    floor = bpy.context.object
    material = bpy.data.materials.new("PreviewFloor")
    material.diffuse_color = (0.12, 0.15, 0.19, 1.0)
    floor.data.materials.append(material)

    bpy.ops.object.camera_add(location=(3.8, -5.8, 2.35))
    camera = bpy.context.object
    camera.data.lens = 58
    _look_at(camera, Vector((0.0, 0.0, 1.0)))
    bpy.context.scene.camera = camera

    bpy.ops.object.light_add(type="AREA", location=(-2.5, -3.5, 5.0))
    key = bpy.context.object
    key.data.energy = 1300
    key.data.shape = "DISK"
    key.data.size = 4.0
    _look_at(key, Vector((0.0, 0.0, 1.0)))
    bpy.ops.object.light_add(type="AREA", location=(3.0, 1.5, 3.0))
    fill = bpy.context.object
    fill.data.energy = 650
    fill.data.size = 3.0
    _look_at(fill, Vector((0.0, 0.0, 1.0)))

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = 640
    scene.render.resolution_y = 640
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.world = bpy.data.worlds.new("PreviewWorld")
    scene.world.color = (0.035, 0.045, 0.065)
    output_dir.mkdir(parents=True, exist_ok=True)

    frames = [round(first + index * (last - first) / max(count - 1, 1)) for index in range(count)]
    for index, frame in enumerate(frames):
        scene.frame_set(frame)
        scene.render.filepath = str(output_dir / f"{source.stem}_{index:02d}_f{frame:04d}.png")
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) not in {2, 3}:
        raise SystemExit("Expected SOURCE.fbx OUTPUT_DIR [COUNT]")
    render_preview(Path(args[0]), Path(args[1]), int(args[2]) if len(args) == 3 else 5)
