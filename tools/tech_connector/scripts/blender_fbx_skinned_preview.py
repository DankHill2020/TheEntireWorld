"""Render five skinned-pose previews from an animated FBX."""

from pathlib import Path
import math
import sys

import bpy
from mathutils import Vector


values = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(values) != 2:
    raise ValueError("Expected -- INPUT.fbx OUTPUT_DIRECTORY")
source, destination = Path(values[0]).resolve(), Path(values[1]).resolve()
destination.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=str(source), use_anim=True)
armature = next(obj for obj in bpy.context.scene.objects if obj.type == "ARMATURE")
action = armature.animation_data.action if armature.animation_data else next(iter(bpy.data.actions))
start, end = (int(round(value)) for value in action.frame_range)
frames = [round(start + (end - start) * index / 4) for index in range(5)]

scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "MATERIAL"
scene.display.shading.show_shadows = True
scene.display.shading.show_cavity = True
scene.world = scene.world or bpy.data.worlds.new("PreviewWorld")
scene.world.color = (0.8, 0.85, 0.9)
scene.render.resolution_x = 800
scene.render.resolution_y = 800
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"

bpy.ops.object.camera_add()
camera = bpy.context.object
camera.data.type = "ORTHO"
camera.rotation_euler = (math.pi / 2, 0.0, 0.0)
scene.camera = camera

meshes = [obj for obj in scene.objects if obj.type == "MESH"]
for index, frame in enumerate(frames):
    scene.frame_set(frame)
    bpy.context.view_layer.update()
    points = []
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for mesh in meshes:
        evaluated = mesh.evaluated_get(depsgraph)
        points.extend(evaluated.matrix_world @ vertex.co for vertex in evaluated.to_mesh().vertices)
        evaluated.to_mesh_clear()
    minimum = Vector((min(point.x for point in points), min(point.y for point in points), min(point.z for point in points)))
    maximum = Vector((max(point.x for point in points), max(point.y for point in points), max(point.z for point in points)))
    center = (minimum + maximum) * 0.5
    camera.location = (center.x, minimum.y - max(4.0, (maximum - minimum).length * 2.0), center.z)
    camera.data.ortho_scale = max(maximum.x - minimum.x, maximum.z - minimum.z) * 1.18
    scene.render.filepath = str(destination / f"{source.stem}_{index:02d}_f{frame:04d}.png")
    bpy.ops.render.render(write_still=True)
print(f"TC_SKINNED_PREVIEW_OK {destination}")
