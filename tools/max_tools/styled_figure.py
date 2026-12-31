"""Native 3ds Max character parts in the shared metre, Z-up assembly frame."""
from __future__ import annotations

from functools import lru_cache
import itertools
import json
import math

from blender_tools.asset_assembly import _PRIMITIVES, _members, _name, _transform, _unit_mesh, validate_asset
from blender_tools.figure_profiles import FIGURE_SHAPES, is_smooth_figure

FIGURE_MESHES = FIGURE_SHAPES + _PRIMITIVES
_LAYOUT = "tcFigureLayoutV1"


def validate_figure(name: str, materials: list, parts: list) -> None:
    """Check the portable Max subset without loading pymxs or touching a scene."""
    validate_asset(name, materials, parts)
    for rows in (parts, materials):
        if len({r["name"].casefold() for r in rows}) != len(rows):
            raise ValueError("3ds Max figure names must be unique ignoring case.")
    if any(p["shape"] not in FIGURE_MESHES or "bevel" in p for p in parts):
        raise ValueError("Use figure shapes or plain primitives without a bevel.")


def _units(rt):
    factor = float(rt.units.decodeValue("1m"))
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("3ds Max must provide a positive system-unit conversion.")
    return factor


def _xyz(v):
    return float(v.x), float(v.y), float(v.z)


def _basis(rotation):
    """The columns of the XYZ Euler rotation become rows in a Max Matrix3."""
    x, y, z = map(math.radians, rotation)
    sx, sy, sz = math.sin(x), math.sin(y), math.sin(z)
    cx, cy, cz = math.cos(x), math.cos(y), math.cos(z)
    return ((cy*cz, cy*sz, -sy),
            (sx*sy*cz - cx*sz, sx*sy*sz + cx*cz, sx*cy),
            (cx*sy*cz + sx*sz, cx*sy*sz - sx*cz, cx*cy))


def _angle_branch(rotation):
    """Record winding, since a transform cannot distinguish e.g. 220 from -140."""
    if rotation is None:
        return None
    quadrants = [round(v / 90) for v in rotation]
    folded = math.cos(math.radians(rotation[1])) < 0
    # At gimbal lock only the combination of X and Z is observable.
    anchor = rotation[0] if abs(rotation[1]) in (90, 270) else 0
    return quadrants, folded, anchor


def _rotation(rows, branch):
    x, y, z = rows
    quadrants, folded, anchor = branch or ([0, 0, 0], False, 0)
    sign = -1 if folded else 1
    projected = math.hypot(x[0], x[1])
    pitch = math.atan2(-x[2], sign * projected)
    if projected < 1e-6:
        roll = math.radians(anchor)
        yaw = math.atan2(-y[0], y[1]) + math.sin(pitch) * roll
    else:
        roll = math.atan2(sign * y[2], sign * z[2])
        yaw = math.atan2(sign * x[1], sign * x[0])
    angles = [math.degrees(v) for v in (roll, pitch, yaw)]
    values = [round(a + 360 * round((q * 90 - a) / 360), 5) for a, q in zip(angles, quadrants)]
    if any(not math.isclose(a, b, abs_tol=1e-6)
           for row, ref in zip(rows, _basis(values)) for a, b in zip(row, ref)):
        raise ValueError("Figure axes contain scale, reflection or shear.")
    return values


def _frame(node):
    tm = node.transform
    obj = node.objectTransform
    values = tuple(_xyz(v) for v in (tm.row1, tm.row2, tm.row3, tm.row4))
    if any(not math.isclose(a, b, abs_tol=1e-6) for row, point in
           zip(values, (obj.row1, obj.row2, obj.row3, obj.row4)) for a, b in zip(row, _xyz(point))):
        raise ValueError("Unexpected figure object offset on " + str(node.name))
    return values[:3], values[3]


@lru_cache(maxsize=len(FIGURE_MESHES))
def _triangles(shape):
    """Max editable meshes use one-based triangular faces."""
    _, faces = _unit_mesh(shape)
    return tuple((f[0]+1, f[i]+1, f[i+1]+1) for f in faces for i in range(1, len(f)-1))


def _smoothing(shape):
    return int(is_smooth_figure(shape) or shape in ("cylinder", "cone", "sphere", "torus"))


def _create_part(rt, created, root, key, data, index, mat, units):
    shape = data["shape"]
    points, _ = _unit_mesh(shape)
    xyz = rt.Point3
    vertices = [xyz(*(d*v*units for d, v in zip(data["size"], point))) for point in points]
    faces = [xyz(*f) for f in _triangles(shape)]
    node = rt.mesh(name=key, vertices=vertices, faces=faces)
    created.append(node)
    if str(node.name) != key:
        raise ValueError("3ds Max could not reserve " + key)
    group = _smoothing(shape)
    smooth = rt.setFaceSmoothGroup
    for face in range(1, len(faces)+1):
        smooth(node, face, group)
    rt.update(node)
    node.parent = root
    node.material = mat
    axes = _basis(data.get("rotation", (0, 0, 0)))
    offset = data.get("step", (0, 0, 0))
    position = [(x + index * delta) * units for x, delta in zip(data["location"], offset)]
    node.transform = rt.Matrix3(*(xyz(*r) for r in (*axes, position)))


def _measure(rt, node, units):
    """Identify the evaluated triangle mesh and verify all coordinates and faces."""
    mesh = rt.snapshotAsMesh(node)
    count = int(mesh.numverts)
    face_count = int(mesh.numfaces)
    matches = [shape for shape in FIGURE_MESHES
               if len(_unit_mesh(shape)[0]) == count and len(_triangles(shape)) == face_count]
    if len(matches) != 1:
        raise ValueError("Unknown figure topology on " + str(node.name))
    shape = matches[0]
    expected, _ = _unit_mesh(shape)
    get_vertex = rt.getVert
    vertices = [_xyz(get_vertex(mesh, i)) for i in range(1, count+1)]
    size = [max(col) - min(col) for col in zip(*vertices)]
    if any(not math.isclose(v, s*r, rel_tol=1e-6, abs_tol=units*1e-9)
           for vertex, ref in zip(vertices, expected) for v, s, r in zip(vertex, size, ref)):
        raise ValueError("Changed vertex positions on " + str(node.name))
    get_face, get_group = rt.getFace, rt.getFaceSmoothGroup
    group = _smoothing(shape)
    for i, expected_face in enumerate(_triangles(shape), 1):
        if _xyz(get_face(mesh, i)) != expected_face or int(get_group(mesh, i)) != group:
            raise ValueError("Changed faces or shading on " + str(node.name))
    return shape, [round(d / units, 5) for d in size], count, face_count


def _material(rt, key, data, units):
    mat = rt.Physical_Material(name=key)
    mat.base_color = rt.Color(*(v * 255 for v in data["color"]))
    mat.metalness = data["metallic"]
    mat.roughness = data["roughness"]
    mat.roughness_inv = False
    if "bump" in data:
        mat.bump_map = rt.Noise(size=.003 * units)
        mat.bump_map_amt = data["bump"]
        mat.bump_map_on = True
    if "emission" in data:
        mat.emit_color = mat.base_color
        mat.emission = 1.
        mat.emit_luminance = data["emission"]
    return mat


def _read_material(rt, mat, key, units):
    if (not rt.isKindOf(mat, rt.Physical_Material) or mat.roughness_inv
            or mat.base_weight != 1 or mat.transparency != 0
            or any(getattr(mat, slot) is not None for slot in (
                "base_color_map", "roughness_map", "metalness_map", "transparency_map",
                "base_weight_map", "cutout_map", "emission_map", "emit_color_map"))):
        raise ValueError("Unexpected physical material inputs on " + key)
    rgb = mat.base_color
    data = dict(name=key, color=[round(x / 255, 6) for x in (rgb.r, rgb.g, rgb.b)],
                roughness=round(mat.roughness, 6), metallic=round(mat.metalness, 6))
    if mat.bump_map is not None:
        if (not mat.bump_map_on or not rt.isKindOf(mat.bump_map, rt.Noise)
                or not math.isclose(mat.bump_map.size, .003 * units, rel_tol=1e-6)):
            raise ValueError("Invalid surface noise on " + key)
        data["bump"] = round(mat.bump_map_amt, 6)
    if mat.emission:
        if mat.emission != 1 or mat.emit_color != rgb:
            raise ValueError("Unexpected emission color or strength on " + key)
        data["emission"] = round(mat.emit_luminance, 6)
    return data


def _reserved(items, name):
    """Resolve the namespace once, avoiding ambiguous case-insensitive Max lookups."""
    found = {}
    prefix = name.casefold() + "."
    for item in items:
        key = str(item.name).casefold()
        if key == name.casefold() or key.startswith(prefix):
            if key in found:
                raise ValueError("Ambiguous figure name: " + str(item.name))
            found[key] = item
    return found


def _check_result(expected, observed, field="figure"):
    if isinstance(expected, dict) and isinstance(observed, dict) and expected.keys() == observed.keys():
        for k, value in expected.items():
            _check_result(value, observed[k], field + "." + k)
    elif isinstance(expected, list) and isinstance(observed, list) and len(expected) == len(observed):
        for i, (value, actual) in enumerate(zip(expected, observed)):
            _check_result(value, actual, f"{field}[{i}]")
    elif isinstance(expected, (int, float)) and isinstance(observed, (int, float)):
        if not math.isclose(expected, observed, abs_tol=1e-5):
            raise ValueError("Max readback mismatch at " + field)
    elif expected != observed:
        raise ValueError("Max readback mismatch at " + field)


def _restore_selection(rt, previous):
    if [n.handle for n in rt.selection] != [n.handle for n in previous]:
        if previous:
            rt.select(previous)
        else:
            rt.clearSelection()
        if [n.handle for n in rt.selection] != [n.handle for n in previous]:
            raise RuntimeError("3ds Max could not restore the original selection.")


def build_figure(name: str, materials: list, parts: list) -> dict:
    """Create a new editable hierarchy in one undo step and verify it before returning."""
    validate_figure(name, materials, parts)
    import pymxs

    rt = pymxs.runtime
    if _reserved(rt.objects, name) or _reserved(rt.sceneMaterials, name):
        raise ValueError("Choose a fresh figure name. The requested namespace is already in use.")
    units = _units(rt)
    prefix = name + "."
    selection = list(rt.selection)
    created = []
    verified = False
    error = None
    # pymxs catches exceptions inside undo(), so preserve the cause outside
    # that block and only clean up verified survivors of an incomplete rollback.
    try:
        with pymxs.undo(True, "Build editable figure"):
            try:
                with pymxs.animate(False), pymxs.redraw(False):
                    root = rt.Point(name=name, size=units * .02)
                    created.append(root)
                    if str(root.name) != name:
                        raise ValueError("Max could not create the requested figure root.")
                    palette = {m["name"]: _material(rt, prefix + m["name"], m, units) for m in materials}
                    order = []
                    for part, index, alias in _members(parts):
                        if not index:
                            order.append([part["name"], _angle_branch(part.get("rotation")), []])
                        order[-1][2].append(alias)
                        _create_part(rt, created, root, prefix + alias, part, index, palette[part["material"]], units)
                    # Store ordering, repeat membership and Euler branch only.
                    layout = json.dumps([list(palette), order], separators=(",", ":"))
                    rt.setUserPropBuffer(root, _LAYOUT + " = " + layout)
                    _restore_selection(rt, selection)
                    report = inspect_figure(name)
                    _check_result(parts, report["parts"], "parts")
                    _check_result(materials, report["materials"], "materials")
                    verified = True
            except Exception as exc:
                error = exc
                raise
        if error is not None:
            raise error
        if not verified:
            raise RuntimeError("Max did not finish building the figure.")
    except Exception:
        for node in reversed(created):
            if rt.isValidNode(node):
                rt.delete(node)
        _restore_selection(rt, selection)
        raise
    return report


def inspect_figure(name: str) -> dict:
    """Reopen figure membership and measure current native meshes, transforms and shaders."""
    _name(name)
    from pymxs import runtime as rt

    units = _units(rt)
    nodes = _reserved(rt.objects, name)
    root = nodes.pop(name.casefold(), None)
    if (root is None or str(root.name) != name or not rt.isKindOf(root, rt.Point)
            or root.parent is not None or root.isHidden):
        raise ValueError("Expected a visible, unparented figure root: " + name)
    axes, offset = _frame(root)
    if any(abs(n) > 1e-6 for n in _rotation(axes, None)) or any(offset):
        raise ValueError("Figure root was moved.")
    # Never have Max evaluate scene-supplied property text as an expression.
    data = rt.getUserPropVal(root, _LAYOUT, asString=True)
    if not data:
        raise ValueError("Missing figure layout on " + name)
    keys, order = json.loads(str(data))
    prefix = name + "."
    expected = [prefix + alias for _, _, aliases in order for alias in aliases]
    if (not expected or len(expected) != len(nodes)
            or {str(o.name) for o in root.children} != set(expected)
            or {str(o.name) for o in nodes.values()} != set(expected)):
        raise ValueError("Unexpected or missing figure members on " + name)
    materials = {}
    parts, corners = [], []
    vertices = polygons = 0
    for key, branch, aliases in order:
        part, locations = None, []
        if not 1 <= len(aliases) <= 64:
            raise ValueError("Invalid repeat count on " + key)
        for index, alias in enumerate(aliases, 1):
            if alias != (key if len(aliases) == 1 else f"{key}.{index:03}"):
                raise ValueError("Part name does not match its native figure members: " + key)
            node = nodes[(prefix + alias).casefold()]
            if (node.isHidden or not node.renderable or len(node.modifiers)
                    or node.parent != root or node.material is None):
                raise ValueError("Hidden, modified or detached figure part: " + alias)
            material = str(node.material.name)
            local = material[len(prefix):]
            if material != prefix + local or local not in keys:
                raise ValueError("Unrecognized material on " + alias)
            if local in materials and materials[local] != node.material:
                raise ValueError("Multiple materials share the name " + material)
            materials[local] = node.material
            shape, size, count, faces = _measure(rt, node, units)
            vertices += count
            polygons += faces
            axes, offset = _frame(node)
            rotation = _rotation(axes, branch)
            location = [v / units for v in offset]
            locations.append(location)
            actual = dict(name=key, material=local, shape=shape, size=size)
            if branch is not None or any(rotation):
                actual["rotation"] = rotation
            if part is not None:
                _check_result(part, actual, key)
            part = actual
            for signs in itertools.product((-.5, .5), repeat=3):
                point = _transform(axes, [d * s for d, s in zip(size, signs)])
                corners.append([p + t for p, t in zip(point, location)])
        if part is None:
            raise ValueError("Missing figure part: " + key)
        part["location"] = [round(x, 5) for x in locations[0]]
        if len(aliases) > 1:
            step = [(b - a) / (len(aliases) - 1) for a, b in zip(locations[0], locations[-1])]
            for i, point in enumerate(locations):
                _check_result([v + i*d for v, d in zip(locations[0], step)], point, key)
            part.update(count=len(aliases), step=[round(x, 5) for x in step])
        parts.append(part)
    palette = [_read_material(rt, materials[key], key, units) for key in keys]
    validate_figure(name, palette, parts)
    return dict(ok=True, name=name, materials=palette, parts=parts, part_count=len(parts),
                material_count=len(palette), object_count=len(nodes), has_geometry=True,
                vertices=vertices, polygons=polygons,
                world_bounds=[[fn(axis) for axis in zip(*corners)] for fn in (min, max)])
