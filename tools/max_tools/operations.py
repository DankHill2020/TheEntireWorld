from __future__ import annotations

"""Small, explicit pymxs operations used by the 3ds Max bridge registry."""

from pathlib import Path
from typing import Any, Iterable


def _runtime():
    import pymxs

    return pymxs.runtime


def _node(rt: Any, name: str) -> Any:
    value = rt.getNodeByName(str(name))
    if value is None:
        raise KeyError(f"Unknown 3ds Max node: {name}")
    return value


def scene_list(*, selected: bool = False, limit: int = 500) -> list[str]:
    rt = _runtime()
    rows = list(rt.selection if selected else rt.objects)
    return [str(item.name) for item in rows[: max(1, int(limit))]]


def scene_select(nodes: Iterable[str], *, replace: bool = True) -> list[str]:
    rt = _runtime()
    values = [_node(rt, name) for name in nodes]
    if replace:
        rt.clearSelection()
    if values:
        rt.select(values)
    return [str(item.name) for item in values]


def scene_move(nodes: Iterable[str], translation: Iterable[float], *, relative: bool = True) -> list[str]:
    rt = _runtime()
    xyz = tuple(float(value) for value in translation)
    if len(xyz) != 3:
        raise ValueError("translation must contain exactly three values")
    delta = rt.Point3(*xyz)
    values = [_node(rt, name) for name in nodes]
    for item in values:
        item.position = item.position + delta if relative else delta
    return [str(item.name) for item in values]


def mesh_create_box(*, name: str = "Box", size: Iterable[float] = (1.0, 1.0, 1.0)) -> str:
    rt = _runtime()
    xyz = tuple(float(value) for value in size)
    if len(xyz) != 3 or any(value <= 0.0 for value in xyz):
        raise ValueError("Box size requires three positive values.")
    if rt.getNodeByName(str(name)) is not None:
        raise ValueError("The requested box name is already in use: " + str(name))
    node = rt.Box(name=str(name), length=xyz[2], width=xyz[0], height=xyz[1])
    return str(node.name)


def mesh_apply_modifier(node: str, modifier: str, parameters: dict[str, Any] | None = None) -> str:
    rt = _runtime()
    target = _unique_node(rt, node)
    constructor = getattr(rt, str(modifier), None)
    if not callable(constructor):
        raise ValueError(f"Unknown 3ds Max modifier: {modifier}")
    instance = constructor()
    for key, value in dict(parameters or {}).items():
        setattr(instance, str(key), value)
    rt.addModifier(target, instance)
    return str(rt.classOf(instance))


def material_create(material_name: str, *, color: Iterable[float] | None = None) -> str:
    rt = _runtime()
    if any(str(item.name) == material_name for item in rt.sceneMaterials):
        raise ValueError("The material name is already in use: " + material_name)
    material = rt.Standardmaterial(name=str(material_name))
    if color is not None:
        rgb = tuple(float(value) for value in color)
        if len(rgb) != 3:
            raise ValueError("Material color requires RGB values.")
        scale = 255.0 if max(rgb) <= 1.0 else 1.0
        material.diffuse = rt.Color(*(value * scale for value in rgb))
    # Keep the new native material addressable between independent bridge calls.
    if material not in rt.sceneMaterials:
        rt.append(rt.sceneMaterials, material)
    if _unique_material(rt, material_name) != material:
        raise RuntimeError("3ds Max did not retain the created material")
    return str(material.name)


def material_assign(material_name: str, nodes: Iterable[str]) -> list[str]:
    rt = _runtime()
    material = _unique_material(rt, material_name)
    values = [_unique_node(rt, name) for name in nodes]
    for item in values:
        item.material = material
    return [str(item.name) for item in values]


def io_import(filepath: str) -> str:
    rt = _runtime()
    rt.importFile(str(filepath), rt.name("noPrompt"))
    return str(filepath)


def export_file_checked(
    filepath: str, *, selected_only: bool = False, runtime=None, exporter=None,
) -> Path:
    """Export with the caller's Max settings and verify the resulting file."""
    rt = runtime if runtime is not None else _runtime()
    target = Path(filepath).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    options = {"selectedOnly": bool(selected_only)}
    if exporter is not None:
        options["using"] = exporter
    rt.exportFile(str(target), rt.name("noPrompt"), **options)
    if not target.is_file() or target.stat().st_size <= 0:
        raise RuntimeError(f"3ds Max reported export success but no file exists: {target}")
    return target


def io_export(filepath: str, *, selected_only: bool = False) -> dict[str, Any]:
    target = export_file_checked(filepath, selected_only=selected_only)
    return {"ok": True, "filepath": str(target), "selected_only": bool(selected_only)}


def animation_set_key(node: str, attribute: str, frame: int, value: Any) -> dict[str, Any]:
    import pymxs

    rt = pymxs.runtime
    target = _node(rt, node)
    with pymxs.animate(True):
        with pymxs.attime(int(frame)):
            _set_nested_attribute(rt, target, str(attribute), value)
    return {"node": str(target.name), "attribute": str(attribute), "frame": int(frame), "value": value}


def _set_nested_attribute(rt: Any, target: Any, attribute: str, value: Any) -> None:
    tokens = str(attribute).split(".")
    if len(tokens) == 2 and tokens[0] in {"position", "scale"} and tokens[1] in {"x", "y", "z"}:
        current = getattr(target, tokens[0])
        values = [float(current.x), float(current.y), float(current.z)]
        values[{"x": 0, "y": 1, "z": 2}[tokens[1]]] = float(value)
        setattr(target, tokens[0], rt.Point3(*values))
        return
    owner = target
    for token in tokens[:-1]:
        owner = getattr(owner, token)
    setattr(owner, tokens[-1], value)


def _nested_attribute(target: Any, attribute: str) -> Any:
    value = target
    for token in str(attribute).split("."):
        value = getattr(value, token)
    return value


def workflow_inspect_modifier_asset(
    node: str,
    modifier: str,
    material_name: str,
    animation_attribute: str,
    animation_frame: int,
    animation_value: Any,
    export_path: str,
    modifier_parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    import pymxs

    rt = pymxs.runtime
    target = _node(rt, node)
    modifiers = list(target.modifiers)
    matching = [value for value in modifiers if str(rt.classOf(value)).lower() == str(modifier).lower()]
    editable_ok = bool(modifiers and target)
    parameters_ok = bool(matching)
    if matching:
        for name, expected in dict(modifier_parameters or {}).items():
            try:
                actual = getattr(matching[0], str(name))
                parameters_ok = parameters_ok and abs(float(actual) - float(expected)) <= 1e-4
            except Exception:
                parameters_ok = False
    assigned_material = getattr(target, "material", None)
    material_ok = bool(assigned_material and str(assigned_material.name) == str(material_name))
    with pymxs.attime(int(animation_frame)):
        observed = _nested_attribute(target, animation_attribute)
    try:
        animation_ok = abs(float(observed) - float(animation_value)) <= 1e-4
    except (TypeError, ValueError):
        animation_ok = observed == animation_value
    artifact = Path(export_path).expanduser().resolve()
    return {
        "ok": True,
        "absolute_path": str(artifact),
        "node": str(target.name),
        "modifier_count": len(modifiers),
        "material": str(assigned_material.name) if assigned_material else "",
        "animation_value": observed,
        "parity_checks": {
            "editable topology and modifier stack": editable_ok,
            "modifier parameters": parameters_ok,
            "material assignment": material_ok,
            "animation keys": animation_ok,
        },
    }



def _unique_node(rt, name):
    matches = [node for node in rt.objects if str(node.name) == name]
    if len(matches) != 1:
        raise ValueError("Expected a unique scene node: " + str(name))
    return matches[0]


def inspect_positions(nodes: list) -> dict:
    """World-space XYZ and linear basis, pinned to reviewed Max handles and parent chains."""
    from math import isfinite

    rt = _runtime()
    if not isinstance(nodes, list) or not nodes or any(not isinstance(n, str) or not n for n in nodes):
        raise ValueError("Motion requires explicit scene node names")
    names = {name.casefold() for name in nodes}
    if len(names) != len(nodes):
        raise ValueError("Duplicate scene targets")
    targets = {}
    for item in rt.objects:
        key = str(item.name).casefold()
        if key not in names:
            continue
        if key in targets:
            raise ValueError("Ambiguous 3ds Max node: " + str(item.name))
        targets[key] = item

    def xyz(value):
        result = [float(value.x), float(value.y), float(value.z)]
        if not all(map(isfinite, result)):
            raise ValueError("Invalid transform")
        return result

    report = {
        "scene": (str(rt.maxFilePath) + str(rt.maxFileName)) or "<untitled>",
        "time": str(rt.currentTime), "positions": [], "identities": [], "basis": [],
    }
    for name in nodes:
        node = targets.get(name.casefold())
        if node is None or str(node.name) != name:
            raise ValueError("Expected exact Max node name: " + name)
        chain = [str(node.handle)]
        parent = node.parent
        while parent is not None:
            if str(parent.name).casefold() in names:
                raise ValueError("Moving nested targets would change a translation twice")
            chain.append(str(parent.handle))
            parent = parent.parent
        matrix = node.transform
        report["identities"].append("/".join(reversed(chain)) + ":" + name)
        report["positions"].append(xyz(node.position))
        report["basis"].append(xyz(matrix.row1) + xyz(matrix.row2) + xyz(matrix.row3))
    return report


def inspect_key(node: str, attribute: str, frame: int) -> dict:
    """Distinguish an authored Max controller key from interpolation through the same value."""
    import pymxs

    rt = pymxs.runtime
    target = _unique_node(rt, node)
    pieces = attribute.split(".")
    if not all(p.isidentifier() and not p.startswith("_") for p in pieces):
        raise ValueError("Expected a named 3ds Max animation property")
    if len(pieces) == 2 and pieces[0] in {"position", "scale"} and pieces[1] in {"x", "y", "z"}:
        parent = rt.getPropertyController(target, rt.name(pieces[0]))
        controller = rt.getPropertyController(parent, rt.name(pieces[1] + "_" + pieces[0]))
    else:
        owner = _nested_attribute(target, ".".join(pieces[:-1])) if len(pieces) > 1 else target
        controller = rt.getPropertyController(owner, rt.name(pieces[-1]))
    index = rt.getKeyIndex(controller, int(frame)) if controller is not None else None
    if type(frame) is not int or type(index) is not int or index < 1:
        raise ValueError("Expected an authored key on the exact channel at the requested frame")
    with pymxs.attime(int(frame)):
        value = _nested_attribute(target, attribute)
        if not hasattr(value, "w") and all(hasattr(value, axis) for axis in ("x", "y", "z")):
            value = [float(value.x), float(value.y), float(value.z)]
        elif not isinstance(value, (int, float, bool)):
            raise ValueError("Unsupported Max animated value")
    return {"value": value}


def inspect_material(material_name: str, color=None) -> dict:
    """Read the actual Standard material and its native 0–255 diffuse channels."""
    rt = _runtime()
    material = _unique_material(rt, material_name)
    matches = True
    if color is not None:
        channels = [float(v) for v in color]
        scale = 255.0 if max(channels) <= 1.0 else 1.0
        rgba = material.diffuse
        matches = len(channels) == 3 and all(
            abs(actual - desired * scale) <= 1e-4
            for actual, desired in zip((rgba.r, rgba.g, rgba.b), channels)
        )
    return {"standard": rt.classOf(material) == rt.Standardmaterial, "color_matches": matches}


def inspect_box(name: str) -> dict:
    rt = _runtime()
    node = _unique_node(rt, name)
    return {"box": rt.classOf(node.baseObject) == rt.Box,
            "size": [float(node.width), float(node.height), float(node.length)]}


def inspect_modifier(node: str, modifier: str, parameters: dict | None = None) -> dict:
    """Inspect an unambiguous modifier instance without constructing a second one."""
    rt = _runtime()
    matches = [item for item in _unique_node(rt, node).modifiers
               if str(rt.classOf(item)).casefold() == modifier.casefold()]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching modifier")
    values = {}
    for field in parameters or {}:
        if not isinstance(field, str) or not field.isidentifier() or field.startswith("_"):
            raise ValueError("Expected an explicit modifier field")
        value = getattr(matches[0], field)
        if not isinstance(value, (str, bool, int, float)):
            raise ValueError("The modifier field requires a dedicated value reader: " + field)
        values[field] = value
    return {"modifier": str(rt.classOf(matches[0])), "parameters": values}


def _unique_material(rt, material_name):
    materials = [m for m in rt.sceneMaterials if str(m.name) == material_name]
    if len(materials) != 1:
        raise ValueError("Expected a unique material: " + material_name)
    return materials[0]


def inspect_assignment(material_name: str, nodes: list) -> dict:
    rt = _runtime()
    material = _unique_material(rt, material_name)
    if not isinstance(nodes, (list, tuple)) or not nodes or len(set(nodes)) != len(nodes):
        raise ValueError("Explicit, unique node identities required")
    return {"wrong_assignments": [name for name in nodes if _unique_node(rt, name).material != material]}



def api_call(function: str, args: list[Any] | None = None, kwargs: dict[str, Any] | None = None) -> Any:
    target = _runtime()
    for token in str(function).split("."):
        target = getattr(target, token)
    if not callable(target):
        raise TypeError(f"3ds Max API target is not callable: {function}")
    return target(*(args or ()), **dict(kwargs or {}))


def script_run(code: str) -> Any:
    namespace: dict[str, Any] = {"pymxs": __import__("pymxs")}
    exec(str(code), namespace, namespace)
    return namespace.get("result")
