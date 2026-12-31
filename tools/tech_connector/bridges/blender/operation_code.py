"""Generate Python for Blender operations without loading the host application."""

from __future__ import annotations

import json
from typing import Any


MARKER_FUNCTIONS = {
    "animation.track_video_markers": "create_tracked_clip",
    "animation.inspect_video_markers": "inspect_tracked_clip",
    "animation.animate_from_video_marker": "apply_marker_motion",
    "animation.inspect_video_motion": "inspect_video_motion",
}


def _blender_marker_call(function, arguments):
    from tech_connector.models.constants import TOOLS_ROOT

    return ("import json, sys\n"
            f"if {str(TOOLS_ROOT)!r} not in sys.path: sys.path.append({str(TOOLS_ROOT)!r})\n"
            f"from blender_tools.creator_assets import {function}\n"
            f"print(json.dumps({function}(**json.loads({json.dumps(arguments)!r}))))")


def blender_operation_code(operation: str, params: dict[str, Any]) -> str:
    """
        Generate reviewed Blender Python for built-in Tech Connector Blender operations.
    :param operation: operation
    :param params: list of params
    :return: result
    """
    params = dict(params or {})
    if operation in {"animation.track_video_markers", "animation.inspect_video_markers"}:
        from pathlib import Path
        from tech_connector.services.video_motion_extraction_service import measure_video_markers

        source = Path(params["video_path"]).resolve()
        before = source.stat()
        take, tracks = measure_video_markers(source, params["markers"], tolerance=params.get("tolerance",40))
        arguments = {"video_path":str(source),"clip_name":params["clip_name"],"tracks":tracks,
                     "image_size":take.image_size,"fps":take.fps,"source_stamp":[before.st_size,before.st_mtime_ns]}
        return _blender_marker_call(MARKER_FUNCTIONS[operation], arguments)
    if operation in {"animation.animate_from_video_marker", "animation.inspect_video_motion"}:
        from pathlib import Path
        from tech_connector.services.video_motion_extraction_service import extract_mocap_from_video

        path = Path(params["video_path"]).resolve()
        before = path.stat()
        take = extract_mocap_from_video(params["video_path"], marker_rgb=params["marker_rgb"],
                                       tolerance=params.get("tolerance",40))
        arguments = {"object_name":params["object_name"],"source":Path(take.video_path).stem,
                     "track":take.marker_track,"fps":take.fps,"image_size":take.image_size,
                     "units_per_frame_width":params.get("units_per_frame_width",1.0)}
        after = path.stat()
        if (before.st_size, before.st_mtime_ns, before.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            raise ValueError("Source changed while measuring video motion")
        if operation != "animation.animate_from_video_marker":
            del arguments["source"]
        return _blender_marker_call(MARKER_FUNCTIONS[operation], arguments)
    tools_root = ""
    if operation == "blender.export_fbx":
        from tech_connector.models.constants import TOOLS_ROOT

        tools_root = str(TOOLS_ROOT)
    payload = json.dumps(params, default=str)
    return f"""
import importlib
import json
import traceback
from pathlib import Path

import bpy

params = json.loads({payload!r})
operation = {operation!r}

def _as_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]

def _objects(names):
    result = []
    missing = []
    for name in _as_list(names):
        obj = bpy.data.objects.get(str(name))
        if obj:
            result.append(obj)
        else:
            missing.append(str(name))
    if missing:
        raise RuntimeError("Missing Blender object(s): " + ", ".join(missing))
    return result

def _action_fcurves(action):
    # Return legacy or Blender 4.4+ layered Action curves.
    legacy = getattr(action, "fcurves", None)
    if legacy is not None:
        return list(legacy)
    curves = []
    for layer in getattr(action, "layers", ()) or ():
        for strip in getattr(layer, "strips", ()) or ():
            for channelbag in getattr(strip, "channelbags", ()) or ():
                curves.extend(list(getattr(channelbag, "fcurves", ()) or ()))
    return curves

def _selected_or_named(names):
    return _objects(names) if _as_list(names) else list(bpy.context.selected_objects)

def _coerce_color(value):
    if not value:
        return None
    if isinstance(value, str):
        named = {{
            "red": (1.0, 0.0, 0.0, 1.0), "green": (0.0, 1.0, 0.0, 1.0), "blue": (0.0, 0.0, 1.0, 1.0),
            "yellow": (1.0, 1.0, 0.0, 1.0), "orange": (1.0, 0.5, 0.0, 1.0), "purple": (0.5, 0.0, 1.0, 1.0),
            "black": (0.0, 0.0, 0.0, 1.0), "white": (1.0, 1.0, 1.0, 1.0), "gray": (0.5, 0.5, 0.5, 1.0), "grey": (0.5, 0.5, 0.5, 1.0),
        }}
        if value.lower() in named:
            return named[value.lower()]
    vals = list(value)
    if len(vals) < 3:
        raise RuntimeError("Color must contain at least three values")
    vals = [float(v) for v in vals[:4]]
    if any(v > 1.0 for v in vals[:3]):
        vals[:3] = [max(0.0, min(v / 255.0, 1.0)) for v in vals[:3]]
    if len(vals) == 3:
        vals.append(1.0)
    return tuple(vals[:4])

def _resolve_callable(path):
    if not path.startswith("bpy."):
        raise RuntimeError("Only bpy.* calls are supported by Blender api.call")
    obj = bpy
    for part in path.split(".")[1:]:
        obj = getattr(obj, part)
    if not callable(obj):
        raise RuntimeError(path + " is not callable")
    return obj

try:
    if operation == "script.run":
        code = params.get("code") or ""
        if not code.strip():
            raise RuntimeError("code is required")
        exec(code, {{"bpy": bpy}})
        print("Executed Blender script.")

    elif operation == "api.call":
        function = params.get("function") or ""
        callable_obj = _resolve_callable(function)
        result = callable_obj(*_as_list(params.get("args")), **(params.get("kwargs") or {{}}))
        print(result)

    elif operation == "navigation.frame_selection":
        objects = _objects(params.get("objects")) if _as_list(params.get("objects")) else list(bpy.context.selected_objects)
        if objects:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in objects:
                obj.select_set(True)
            bpy.context.view_layer.objects.active = objects[-1]
        for area in bpy.context.screen.areas:
            if area.type == "VIEW_3D":
                with bpy.context.temp_override(area=area, region=next((r for r in area.regions if r.type == "WINDOW"), None)):
                    bpy.ops.view3d.view_selected(use_all_regions=False)
                break
        print("Framed Blender selection: " + str([obj.name for obj in bpy.context.selected_objects]))

    elif operation == "scene.select":
        objects = _objects(params.get("objects"))
        if not objects:
            raise RuntimeError("objects is required")
        if params.get("replace", True):
            bpy.ops.object.select_all(action="DESELECT")
        for obj in objects:
            obj.select_set(True)
        bpy.context.view_layer.objects.active = objects[-1]
        print("Selected Blender objects: " + str([obj.name for obj in objects]))

    elif operation == "blender.scan_animation":
        actions = []
        if bool(params.get("include_actions", True)):
            for action in bpy.data.actions:
                actions.append({{"name": action.name, "frame_range": [float(action.frame_range[0]), float(action.frame_range[1])], "fcurve_count": len(_action_fcurves(action))}})
        armatures = []
        for obj in bpy.data.objects:
            if obj.type == "ARMATURE":
                active_action = getattr(getattr(obj, "animation_data", None), "action", None)
                armatures.append({{"name": obj.name, "action": active_action.name if active_action else "", "scale": list(obj.scale)}})
        result = {{
            "ok": True,
            "armatures": armatures,
            "actions": actions,
            "selection": [obj.name for obj in bpy.context.selected_objects] if bool(params.get("include_selected", True)) else [],
            "frame_range": [int(bpy.context.scene.frame_start), int(bpy.context.scene.frame_end)],
            "unit_scale": float(bpy.context.scene.unit_settings.scale_length),
        }}
        print(json.dumps(result))

    elif operation == "blender.clean_animation":
        from blender_tools.animation import trim_action
        result = trim_action(armature=params.get("armature", ""), action=params.get("action", ""),
                             frame_range=params.get("frame_range", []), cleanup=params.get("cleanup", []))
        print(json.dumps(result))

    elif operation == "blender.export_fbx":
        output_path = str(params.get("output_path") or params.get("filepath") or "")
        if not output_path:
            raise RuntimeError("output_path is required")
        import sys
        if {tools_root!r} not in sys.path:
            sys.path.append({tools_root!r})
        from blender_tools.io import _export_scene_fbx

        selection = _as_list(params.get("selection")) or None
        settings = params.get("settings") or {{}}
        kwargs = {{
            "use_selection": True,
            "axis_forward": settings.get("axis_forward", "-Y"),
            "axis_up": settings.get("axis_up", "Z"),
            "apply_unit_scale": bool(settings.get("apply_unit_scale", True)),
            "use_mesh_modifiers": True,
            "bake_anim": bool(settings.get("bake_animation", True)),
        }}
        target, names, _, _, size = _export_scene_fbx(output_path, selection, None, None, False, kwargs)
        kwargs["filepath"] = str(target)
        print(json.dumps({{"ok": True, "output_path": str(target), "file_bytes": size, "settings": kwargs, "selected": names}}))

    elif operation == "modeling.create_primitive":
        primitive = str(params.get("primitive_type") or "cube").lower()
        name = params.get("name") or primitive
        location = params.get("location") or (0.0, 0.0, 0.0)
        scale = params.get("scale") or (1.0, 1.0, 1.0)
        ops = {{
            "cube": bpy.ops.mesh.primitive_cube_add,
            "sphere": bpy.ops.mesh.primitive_uv_sphere_add,
            "cylinder": bpy.ops.mesh.primitive_cylinder_add,
            "cone": bpy.ops.mesh.primitive_cone_add,
            "plane": bpy.ops.mesh.primitive_plane_add,
            "torus": bpy.ops.mesh.primitive_torus_add,
        }}
        if primitive not in ops:
            raise RuntimeError("Unsupported primitive type: " + primitive)
        if bpy.data.objects.get(name) is not None:
            raise RuntimeError("A Blender object already uses this name: " + name)
        if bpy.context.mode != "OBJECT":
            raise RuntimeError("Return to Object Mode before creating a mesh primitive")
        selected = list(bpy.context.selected_objects)
        active = bpy.context.view_layer.objects.active
        obj = None
        try:
            ops[primitive](location=location)
            obj = bpy.context.object
            obj.name = name
            obj.scale = scale
            if obj.name != name:
                raise RuntimeError("Blender could not reserve the exact requested object name")
            print(json.dumps({{"ok": True, "name": obj.name, "primitive_type": primitive}}))
        except Exception:
            if obj is not None:
                mesh = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                if mesh.users == 0:
                    bpy.data.meshes.remove(mesh)
            raise
        finally:
            for current in list(bpy.context.selected_objects):
                current.select_set(False)
            for previous in selected:
                previous.select_set(True)
            bpy.context.view_layer.objects.active = active

    elif operation == "material.create":
        name = params.get("material_name")
        if not name:
            raise RuntimeError("material_name is required")
        mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
        mat.use_nodes = bool(params.get("use_nodes", True))
        color = _coerce_color(params.get("color"))
        if color is not None:
            mat.diffuse_color = color
            if mat.use_nodes:
                bsdf = mat.node_tree.nodes.get("Principled BSDF")
                if bsdf and "Base Color" in bsdf.inputs:
                    bsdf.inputs["Base Color"].default_value = color
        print("Created Blender material: " + mat.name)

    elif operation == "material.assign":
        name = params.get("material_name")
        mat = bpy.data.materials.get(str(name))
        if mat is None:
            raise RuntimeError("Material does not exist: " + str(name))
        objects = _selected_or_named(params.get("objects"))
        if not objects:
            raise RuntimeError("No objects selected or supplied for material assignment")
        for obj in objects:
            if hasattr(obj.data, "materials"):
                if obj.get("tc_procedural_wall_v1"):
                    from blender_tools.procedural import assign_wall_material
                    assign_wall_material(obj, mat)
                if mat.name not in [slot.name for slot in obj.data.materials]:
                    obj.data.materials.append(mat)
                obj.active_material = mat
        print("Assigned Blender material " + mat.name + " to " + str([obj.name for obj in objects]))

    elif operation == "material.set_color":
        name = params.get("material_name")
        mat = bpy.data.materials.get(str(name))
        if mat is None:
            raise RuntimeError("Material does not exist: " + str(name))
        color = _coerce_color(params.get("color"))
        if color is None:
            raise RuntimeError("color is required")
        mat.diffuse_color = color
        if mat.use_nodes:
            bsdf = mat.node_tree.nodes.get("Principled BSDF")
            if bsdf and "Base Color" in bsdf.inputs:
                bsdf.inputs["Base Color"].default_value = color
        print("Set Blender material color " + mat.name + " -> " + str(color))

    else:
        raise RuntimeError("Unsupported Blender generated operation: " + operation)
except Exception:
    traceback.print_exc()
    raise
"""
