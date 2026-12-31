"""Stage an assembly in an isolated studio and measure its rendered appearance."""

from __future__ import annotations

import math
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from blender_tools.asset_assembly import _members, build_asset, inspect_asset, validate_asset
from blender_tools.render import _still_identity

_WIDTH, _HEIGHT = 960, 672
_VIEWS = (
    ("", "front three-quarter", (0.31, -1, 0.22), _WIDTH, _HEIGHT, 12),
    ("_left", "elevated left", (-0.87, -1, 0.76), 544, 380, 6),
    ("_rear", "rear three-quarter", (0.82, 1, 0.46), 544, 380, 6),
)


def _new_png(filepath):
    path = Path(filepath)
    if (not path.is_absolute() or path.suffix.lower() != ".png" or not path.parent.is_dir()
            or path.exists() or path.is_symlink() or ":" in path.name):
        raise ValueError("Choose a new absolute PNG filename in an existing folder.")
    return path


def _outputs(primary):
    return [_new_png(primary.with_name(primary.stem + suffix + primary.suffix))
            for suffix, *_ in _VIEWS]


def _publish(staged, outputs):
    """Link new files only. Publish the main file last as the completion marker."""
    published = []
    try:
        for src, dest in reversed(list(zip(staged, outputs))):
            os.link(src, dest)
            published.append((src, dest))
    except OSError:
        for src, dest in published:
            try:
                if not dest.is_symlink() and dest.samefile(src):
                    dest.unlink()
            except FileNotFoundError:
                continue
        raise


@contextmanager
def _temporary_scene(bpy):
    """Track only our own IDs. Never purge or unlink another scene's data."""
    scene = bpy.data.scenes.new("TC Asset Preview")
    owned = [scene]
    try:
        yield scene, owned
    finally:
        # A callback may have retained an object. Do not remove data that
        # acquired a user outside the isolated scene during rendering.
        ids = set(owned)
        if any(users - ids for users in bpy.data.user_map(subset=ids).values()):
            raise RuntimeError("Preview data acquired another user. Left the preview intact for inspection.")
        bpy.data.batch_remove(ids=owned)


def _studio(bpy, scene, owned, bounds):
    from mathutils import Vector

    def link(data):
        owned.append(data)
        obj = bpy.data.objects.new("TC Studio", data)
        owned.append(obj)
        scene.collection.objects.link(obj)
        return obj

    lo, hi = map(Vector, bounds)
    center = (lo + hi) * 0.5
    dimensions = hi - lo
    scale = max(dimensions)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("Cannot frame an empty or nonfinite model.")

    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 5
    scene.render.threads_mode = "FIXED"
    scene.render.threads = 3
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.render.use_sequencer = False
    scene.render.use_compositing = False
    world = bpy.data.worlds.new("TC Studio")
    owned.append(world)
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    background.inputs["Color"].default_value = (0.29, 0.35, 0.42, 1)
    background.inputs["Strength"].default_value = 0.48
    scene.world = world

    floor = link(bpy.data.meshes.new("TC Studio"))
    edge = scale * 30
    floor.data.from_pydata([(-edge, -edge, 0), (edge, -edge, 0),
                            (edge, edge, 0), (-edge, edge, 0)], [], [(0, 1, 2, 3)])
    floor.data.update()
    floor.location = (center.x, center.y, lo.z - scale * 0.0002)
    surface = bpy.data.materials.new("TC Studio")
    owned.append(surface)
    surface.use_nodes = True
    floor_shader = next(node for node in surface.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    floor_shader.inputs["Base Color"].default_value = (0.021, 0.027, 0.037, 1)
    floor_shader.inputs["Roughness"].default_value = 0.65
    floor.data.materials.append(surface)
    for offset, power, width, tint in (
        ((-1.1, -1.3, 1.6), 55, 1.55, (1, 0.93, 0.85)),
        ((1, -0.8, 0.7), 14, 1, (0.74, 0.86, 1)),
        ((0.2, 1.1, 1.45), 63, 1.15, (0.87, 0.95, 1)),
    ):
        light = link(bpy.data.lights.new("TC Studio", "AREA"))
        light.location = center + Vector(offset) * scale
        light.rotation_euler = (center - light.location).to_track_quat("-Z", "Y").to_euler()
        light.data.shape = "DISK"
        light.data.size = width * scale
        light.data.energy = power * scale * scale
        light.data.color = tint

    camera = link(bpy.data.cameras.new("TC Studio"))
    camera.data.type = "ORTHO"
    camera.data.sensor_fit = "HORIZONTAL"
    camera.data.clip_start = max(scale * 0.001, 0.000001)
    camera.data.clip_end = max(scale * 100, 1)
    scene.camera = camera
    return camera, list(dimensions)


def _measure_visibility(camera, meshes, width=_WIDTH, height=_HEIGHT):
    """Ray-trace each evaluated silhouette and the nearest visible pixels.

    Use the same orthographic projection and pixel centers as the studio.
    Separating silhouettes yields an occlusion fraction even for curved or
    hollow objects. Depth here is in pixels and not physical scene units.
    """
    import numpy as np
    from mathutils.bvhtree import BVHTree

    factor = width / camera.data.ortho_scale
    inverse = camera.matrix_world.inverted()
    depth = np.full((height, width), np.inf, dtype=np.float32)
    labels = np.full(depth.shape, -1, dtype=np.int32)
    projected = []
    for index, obj in enumerate(meshes):
        transform = inverse @ obj.matrix_world
        vertices = []
        for v in obj.data.vertices:
            point = transform @ v.co
            vertices.append((point.x * factor + width / 2,
                             point.y * factor + height / 2, point.z * factor))
        x, y, _ = zip(*vertices)
        left, right = max(0, math.floor(min(x))), min(width, math.ceil(max(x)))
        bottom, top = max(0, math.floor(min(y))), min(height, math.ceil(max(y)))
        tree = BVHTree.FromPolygons(vertices, [p.vertices[:] for p in obj.data.polygons])
        block = (slice(bottom, top), slice(left, right))
        region = depth[block]
        ray_cast = tree.ray_cast
        hits = np.fromiter((ray_cast((u + 0.5, v + 0.5, 0), (0, 0, -1))[3]
                            for v in range(bottom, top) for u in range(left, right)),
                           count=region.size, dtype=np.float32).reshape(region.shape)
        front = hits < region
        labels[block][front] = index
        region[front] = hits[front]
        projected.append((int(np.isfinite(hits).sum()), [left, height - top, right, height - bottom]))
    return labels, projected


def _inspect_pixels(rgb, labels, projected, members, materials):
    """Analyze display-referred PNG samples rather than nominal shader settings."""
    import numpy as np

    rows, findings = [], []
    height, width = labels.shape
    for index, ((area, bounds), (part, _, key)) in enumerate(zip(projected, members)):
        left, top, right, bottom = bounds
        block = (slice(height - bottom, height - top), slice(left, right))
        pixels = rgb[block][labels[block] == index]
        visible = len(pixels)
        material = materials[part["material"]]

        def flag(code, advice):
            findings.append({"code": code, "part": part["name"], "name": key,
                             "material": part["material"], "recommendation": advice})

        row = {"name": key, "part": part["name"], "material": part["material"],
               "projected_pixels": area, "visible_pixels": visible, "bounds_px": bounds,
               "visibility": round(visible / area, 4) if area else None,
               "mean_rgb": None, "bright_fraction": None, "near_white_fraction": None}
        rows.append(row)
        if 0 in (left, top) or right == width or bottom == height:
            flag("frame_clipping", "Check the camera framing before judging this feature.")
        if not visible and area >= 9:
            flag("not_visible", "Check the intended view and overlaps. Expose front-facing features on the support.")
        elif visible < 9:
            flag("small_feature", "The visible area is under nine pixels. Check scale and placement.")
        if not visible:
            continue
        peak = pixels.max(axis=1)
        near_white = float((pixels.min(axis=1) > 0.94).mean())
        bright = float((peak >= 0.99).mean())
        row.update(mean_rgb=[round(float(v), 4) for v in pixels.mean(axis=0, dtype=np.float64)],
                   bright_fraction=round(bright, 4), near_white_fraction=round(near_white, 4))
        if visible < 9:
            continue
        if material.get("emission") and (bright > 0.35 or near_white > 0.35):
            flag("washed_out_emission", "Lower emission strength and render again to check highlight detail.")
        elif bright > 0.6:
            flag("clipped_highlights", "Check for highlight clipping and adjust the finish if unintended.")
        elif float((peak < 0.04).mean()) > 0.9:
            flag("dark_surface", "This surface is nearly black. Check its contrast under studio lights.")
    return rows, findings


def _render(bpy, target, scene, owned, report, meshes, *, studio=None, angle=_VIEWS[0]):
    import numpy as np
    from mathutils import Vector

    camera, dimensions = studio or _studio(bpy, scene, owned, report["world_bounds"])
    _, label, direction, width, height, samples = angle
    center = Vector(report["world_bounds"][0]) + Vector(dimensions) * 0.5
    camera.location = center + Vector(direction) * 3 * max(dimensions)
    camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()
    view = camera.rotation_euler.to_matrix().transposed()
    spans = [sum(abs(c) * size for c, size in zip(axis, dimensions)) for axis in view]
    camera.data.ortho_scale = max(spans[0], spans[1] * width / height) * 1.24
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.cycles.samples = samples
    scene.render.filepath = str(target)
    scene.view_layers[0].update()
    if "FINISHED" not in bpy.ops.render.render(write_still=True, scene=scene.name):
        raise RuntimeError("Blender could not render the isolated preview.")
    identity = _still_identity(target)
    scene.view_layers[0].update()
    graph = scene.view_layers[0].depsgraph
    evaluated = [obj.evaluated_get(graph) for obj in meshes]
    labels, projected = _measure_visibility(camera, evaluated, width, height)
    image = bpy.data.images.load(str(target), check_existing=False)
    try:
        if tuple(image.size) != (width, height):
            raise RuntimeError("Unexpected preview image dimensions.")
        image.colorspace_settings.name = "Non-Color"
        rgba = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(rgba)
        rgb = rgba.reshape(height, width, 4)[:, :, :3]
    finally:
        bpy.data.images.remove(image, do_unlink=False)
    members = list(_members(report["parts"]))
    materials = {material["name"]: material for material in report["materials"]}
    parts, findings = _inspect_pixels(rgb, labels, projected, members, materials)
    metrics = {"asset_pixels": int((labels >= 0).sum()), "mesh_count": len(meshes),
               "visible_mesh_count": sum(row["visible_pixels"] > 0 for row in parts)}
    if not metrics["asset_pixels"] or not np.isfinite(rgb).all() or rgb.max() <= 0:
        raise ValueError("No measurable asset in the preview.")
    return {
        "ok": True, "name": report["name"], "resolution": [width, height],
        "dimensions": dimensions, "parts": parts, "findings": findings, "metrics": metrics,
        "camera": {"position": list(camera.location), "orthographic_width": camera.data.ortho_scale,
                   "view": label},
    }, identity


def _copy_evaluated_parts(bpy, scene, owned, report):
    graph = bpy.context.evaluated_depsgraph_get()
    for _, _, local in _members(report["parts"]):
        source = bpy.context.scene.objects[report["name"] + "." + local]
        evaluated = source.evaluated_get(graph)
        mesh = bpy.data.meshes.new_from_object(evaluated, depsgraph=graph)
        owned.append(mesh)
        obj = bpy.data.objects.new("TC Preview", mesh)
        owned.append(obj)
        obj.matrix_world = evaluated.matrix_world
        scene.collection.objects.link(obj)
        yield obj


def _preview(name, target, draft=None):
    outputs = _outputs(target)
    import bpy

    if bpy.app.is_job_running("RENDER"):
        raise RuntimeError("Wait for the current render to finish.")
    source = bpy.context.scene
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        staged = _outputs(Path(directory) / "preview.png")
        views, identities = [], []
        with _temporary_scene(bpy) as (scene, owned):
            if draft is not None:
                materials, parts = draft
                with bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0]):
                    if bpy.context.scene != scene:
                        raise RuntimeError("Could not isolate the draft scene.")
                    report = build_asset(name, materials, parts)
                    root = scene.objects[name]
                    owned.append(root)
                    meshes = [scene.objects[name + "." + key] for _, _, key in _members(report["parts"])]
                    owned.extend(meshes)
                    owned.extend(obj.data for obj in meshes)
                    owned.extend(bpy.data.materials[name + "." + row["name"]] for row in report["materials"])
            else:
                report = inspect_asset(name)
                meshes = list(_copy_evaluated_parts(bpy, scene, owned, report))
            studio = _studio(bpy, scene, owned, report["world_bounds"])
            for angle, src, dest in zip(_VIEWS, staged, outputs):
                view, identity = _render(bpy, src, scene, owned, report, meshes, studio=studio, angle=angle)
                views.append(dict(view, filepath=str(dest)))
                identities.append(identity)
        if source != bpy.context.scene or identities != [_still_identity(path) for path in staged]:
            raise RuntimeError("Source scene or staged preview changed during cleanup.")
        if draft is None and inspect_asset(name) != report:
            raise RuntimeError("Source asset changed while rendering.")
        _publish(staged, outputs)
    result = views[0]
    return {
        "ok": result["ok"], "name": result["name"], "filepath": str(target),
        "resolution": result["resolution"], "dimensions": result["dimensions"],
        "parts": result["parts"], "metrics": result["metrics"],
        "findings": result["findings"], "camera": result["camera"],
        "views": views,
    }


def render_asset_preview(name: str, filepath: str) -> dict:
    """Render an inspected asset under separate studio lighting into a new PNG."""
    return _preview(name, _new_png(filepath))


def preview_asset_draft(name: str, materials: list, parts: list, filepath: str) -> dict:
    """Measure a draft in an isolated scratch scene without editing the active scene."""
    target = _new_png(filepath)
    validate_asset(name, materials, parts)
    return _preview(name, target, (materials, parts))


__all__ = ["render_asset_preview", "preview_asset_draft"]
