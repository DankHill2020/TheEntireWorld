"""Concrete Blender render operations."""

from __future__ import annotations

import os
import stat
import tempfile
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any


def _viewport(context):
    areas = [area for area in getattr(context.screen, "areas", ()) if area.type == "VIEW_3D"]
    area = context.area if context.area in areas else areas[0] if len(areas) == 1 else None
    if area is None or area.spaces.active.region_quadviews:
        raise ValueError("Choose a single 3D viewport before rendering its view")
    region = next(r for r in area.regions if r.type == "WINDOW")
    view = area.spaces.active.region_3d
    if view.view_perspective == "CAMERA":
        raise ValueError("Use camera rendering for camera view")
    return view.view_matrix.inverted(), view.window_matrix.copy(), region.width, region.height


def _settings(scene):
    return {'camera': scene.camera, **{name: getattr(scene.render, name) for name in (
        'filepath', 'engine', 'resolution_x', 'resolution_y', 'resolution_percentage',
        'pixel_aspect_x', 'pixel_aspect_y', 'use_border', 'use_sequencer')}}


@contextmanager
def _temporary_settings(scene, original, changes):
    """Compare before both applying and restoring, including after render callbacks."""
    applied = {}
    expected = {**original, **changes}
    try:
        for name, value in changes.items():
            owner = scene if name == 'camera' else scene.render
            if getattr(owner, name) != original[name]:
                raise RuntimeError('Render setting changed before assignment: ' + name)
            if original[name] != value:
                applied[name] = value
                setattr(owner, name, value)
        if _settings(scene) != expected:
            raise RuntimeError('Blender did not retain the requested camera or render settings')
        yield
        if _settings(scene) != expected:
            raise RuntimeError('Camera or render settings changed during rendering')
    finally:
        conflicts = []
        for name in reversed(applied):
            try:
                owner = scene if name == 'camera' else scene.render
                if getattr(owner, name) == applied[name]:
                    setattr(owner, name, original[name])
            except Exception as error:
                conflicts.append(name + ': ' + str(error))
        restored = _settings(scene)
        conflicts.extend(name for name, value in original.items() if restored[name] != value)
        if conflicts:
            raise RuntimeError('Render settings could not be restored safely: ' + ', '.join(conflicts))


def _camera_settings(obj, data):
    return (tuple(tuple(row) for row in obj.matrix_basis), data.type, data.sensor_fit,
            data.sensor_width, data.lens, data.ortho_scale, data.shift_x, data.shift_y,
            data.clip_start, data.clip_end, obj.parent, tuple(obj.constraints), obj.animation_data,
            data.animation_data, tuple(obj.keys()), tuple(data.keys()))


@contextmanager
def _viewport_camera(bpy, scene, view):
    """Remove the preview only if its identities, framing and owners still match."""
    world, projection, _, _ = view
    data = bpy.data.cameras.new('TC Preview')
    data_name = data.name
    temp = framing = None
    linked = False
    try:
        temp = bpy.data.objects.new('TC Preview', data)
        name = temp.name
        scene.collection.objects.link(temp)
        linked = True
        temp.matrix_world = world
        data.sensor_fit = 'HORIZONTAL'
        if projection[3][3] == 0:
            data.lens = data.sensor_width * projection[0][0] / 2
        else:
            data.type = 'ORTHO'
            data.ortho_scale = 2 / projection[0][0]
        framing = _camera_settings(temp, data)
        yield temp
    finally:
        if bpy.data.cameras.get(data_name) != data:
            raise RuntimeError('Viewport camera data replaced or renamed during rendering')
        if temp is not None:
            # Link creation can itself be interrupted. Only remove an orphan
            # when the link was never completed and no other owner appeared.
            attached = scene.collection.objects.get(name) == temp
            if (bpy.data.objects.get(name) != temp or temp.data != data or data.users != 1
                    or temp.users != int(attached) or (linked and not attached)
                    or scene.camera == temp or (framing is not None and _camera_settings(temp, data) != framing)):
                raise RuntimeError('Viewport camera changed or acquired another user. Preserved for review.')
            if attached:
                scene.collection.objects.unlink(temp)
            if (bpy.data.objects.get(name) != temp or temp.users or temp.data != data or data.users != 1
                    or (framing is not None and _camera_settings(temp, data) != framing)):
                raise RuntimeError('Viewport camera ownership changed during cleanup')
            bpy.data.objects.remove(temp, do_unlink=False)
            if bpy.data.objects.get(name) is not None:
                raise RuntimeError('Could not verify removal of the temporary viewport camera')
        if bpy.data.cameras.get(data_name) != data or data.users != 0:
            raise RuntimeError('Viewport camera data is still in use. Preserved for review.')
        bpy.data.cameras.remove(data, do_unlink=False)
        if bpy.data.cameras.get(data_name) is not None:
            raise RuntimeError('Could not verify removal of the temporary camera data')


def _still_identity(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_nlink != 1:
        raise RuntimeError('Blender did not produce a new, nonempty still')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def render_scene(output_path: str = "", animation: bool = False, write_still: bool = True,
                 *, camera_name="", resolution=None, engine="", use_viewport=False) -> dict[str, Any]:
    import bpy

    scene = bpy.context.scene
    render = scene.render
    target = None
    if write_still and not animation:
        target = Path(bpy.path.abspath(str(output_path)))
        if not target.is_absolute() or not target.parent.is_dir() or target.exists() or target.is_symlink():
            raise ValueError("Choose a new absolute render filename in an existing folder")
        if target.suffix.lower() != render.file_extension.lower():
            raise ValueError("Use the scene render extension: " + render.file_extension)
    if use_viewport and (camera_name or animation):
        raise ValueError("Viewport stills require no named camera or animation")
    view = _viewport(bpy.context) if use_viewport else None
    camera = scene.objects.get(camera_name) if camera_name else scene.camera
    if not view and (camera is None or camera.type != "CAMERA"):
        raise ValueError("Choose a scene camera or a single 3D viewport")
    original = _settings(scene)
    changes = {}
    if view:
        _, projection, width, height = view
        if resolution and abs(resolution[0] * height - resolution[1] * width) > max(width, height) / 2:
            raise ValueError("Use the viewport aspect ratio to preserve framing")
        resolution = resolution or (width, height)
        if abs(projection[0][2]) + abs(projection[1][2]) + abs(projection[0][3]) + abs(projection[1][3]) > 1e-5:
            raise ValueError("Off-center viewport projection is unsupported")
        changes.update(pixel_aspect_x=1, pixel_aspect_y=1, use_border=False, use_sequencer=False)
    if resolution:
        x, y = resolution
        if any(type(v) is not int or not 4 <= v <= 65536 for v in (x, y)):
            raise ValueError("Expected two integer pixel dimensions from 4 to 65536")
        changes.update(resolution_x=x, resolution_y=y, resolution_percentage=100)
    if engine:
        changes['engine'] = engine

    staging = tempfile.TemporaryDirectory(dir=target.parent) if target else nullcontext(None)
    with staging as folder:
        staged = Path(folder) / ("still" + target.suffix) if target else None
        if output_path:
            changes['filepath'] = str(staged or output_path)
        with (_viewport_camera(bpy, scene, view) if view else nullcontext(camera)) as chosen:
            changes['camera'] = chosen
            with _temporary_settings(scene, original, changes):
                if bpy.context.scene != scene:
                    raise RuntimeError('The active scene changed before rendering')
                status = bpy.ops.render.render(animation=bool(animation), write_still=target is not None)
                if "FINISHED" not in status or bpy.context.scene != scene:
                    raise RuntimeError("Blender render did not finish in the requested scene")
                if staged:
                    identity = _still_identity(staged)
                rendered_path = str(target or render.filepath or "")
                rendered_engine = str(render.engine)
        # Publish only after the scene was restored. Never overwrite a file
        # created while Blender was rendering or promote a replaced stage.
        if bpy.context.scene != scene or _settings(scene) != original:
            raise RuntimeError('Scene changed during render cleanup')
        if staged:
            if _still_identity(staged) != identity:
                raise RuntimeError('Staged still changed during render cleanup')
            os.link(staged, target)
        return {"ok": True, "output_path": rendered_path, "animation": bool(animation),
                "engine": rendered_engine, "use_viewport": bool(view)}


__all__ = ["render_scene"]
