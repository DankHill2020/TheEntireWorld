"""Read live Maya state from explicit identities, without replaying an edit."""

from __future__ import annotations

from collections import OrderedDict
from math import isclose, isfinite


def _one(cmds, name):
    if not isinstance(name, str) or not name.strip() or any(c in name for c in "*?[]."):
        raise ValueError("Expected one exact Maya node name")
    paths = cmds.ls(name, long=True) or []
    if len(paths) != 1:
        raise ValueError("Missing or ambiguous Maya node: " + name)
    return paths[0]


def _targets(cmds, names):
    if not isinstance(names, (tuple, list)) or not names:
        raise ValueError("A readback requires explicit targets, not the current selection.")
    paths = [_one(cmds, name) for name in names]
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate Maya target")
    return paths


def _shape(cmds, name):
    path = _one(cmds, name)
    if cmds.nodeType(path) != "transform":
        return path
    shapes = cmds.listRelatives(path, shapes=True, noIntermediate=True, fullPath=True) or []
    if len(shapes) != 1:
        raise ValueError("Expected one non-intermediate shape on " + path)
    return shapes[0]


_CONSTRAINT_CHANNELS = {
    "parent": ("translate", "rotate"),
    "orient": ("rotate",),
    "point": ("translate",),
    "scale": ("scale",),
    "aim": ("rotate",),
}
_CONSTRAINT_SOURCES = OrderedDict()


def _constraint_state(cmds, kind, targets, driven, maintain_offset):
    paths = _targets(cmds, list(targets) + [driven])
    channels = _CONSTRAINT_CHANNELS.get(kind)
    if not channels:
        raise ValueError("Unsupported constraint type")
    identity = []
    matrices = []
    for path in paths:
        ids = cmds.ls(path, uuid=True)
        matrix = tuple(cmds.xform(path, query=True, worldSpace=True, matrix=True))
        if len(ids) != 1 or len(matrix) != 16 or not all(map(isfinite, matrix)):
            raise ValueError("Cannot establish exact constraint input state")
        identity.append(ids[0])
        matrices.append(matrix)
    if len(set(identity)) != len(paths):
        raise ValueError("Instanced or overlapping constraint targets")
    key = (kind, tuple(paths), maintain_offset)
    plugs = [(paths[-1] + "." + channel + axis, "constraint" + channel.capitalize() + axis)
             for channel in channels for axis in "XYZ"]
    return key, tuple(identity), matrices, plugs


def remember_constraint_sources(constraint_type, targets, driven, maintain_offset=True):
    """Capture exact sources and offset reference before Maya creates any connections."""
    import maya.cmds as cmds
    key, ids, matrices, plugs = _constraint_state(cmds, constraint_type, targets, driven, maintain_offset)
    for plug, _ in plugs:
        if cmds.listConnections(plug, source=True, destination=False) or cmds.getAttr(plug, lock=True):
            raise ValueError("Constraint would overwrite or mix existing input on " + plug)
    _CONSTRAINT_SOURCES[key] = (ids, matrices, cmds.currentTime(query=True))
    _CONSTRAINT_SOURCES.move_to_end(key)
    while len(_CONSTRAINT_SOURCES) > 32:
        _CONSTRAINT_SOURCES.popitem(last=False)


def inspect_constraint(constraint_type: str, targets: list, driven: str, maintain_offset: bool = True) -> dict:
    """Check each driven plug, source UUID, ordered target, weight and requested offset."""
    import maya.cmds as cmds
    kind = constraint_type.lower()
    key, ids, matrices, plugs = _constraint_state(cmds, kind, targets, driven, maintain_offset)
    if key not in _CONSTRAINT_SOURCES:
        raise ValueError("No matching pre-constraint source snapshot in this Maya session")
    expected_ids, before, frame = _CONSTRAINT_SOURCES[key]
    if ids != expected_ids or frame != cmds.currentTime(query=True) or matrices[:-1] != before[:-1]:
        raise ValueError("Changed constraint source, target or time")
    paths = key[1]
    connections = set()
    for plug, expected_output in plugs:
        sources = cmds.listConnections(plug, source=True, destination=False, plugs=True, skipConversionNodes=True) or []
        if len(sources) != 1 or not sources[0].endswith("." + expected_output):
            raise ValueError("Wrong constraint connection on " + plug)
        connections.add(_one(cmds, sources[0].rsplit(".", 1)[0]))
    if len(connections) != 1:
        raise ValueError("Driven channels use different constraints")
    node = connections.pop()
    node_type = kind + "Constraint"
    if cmds.nodeType(node) != node_type or cmds.getAttr(node + ".nodeState") != 0:
        raise ValueError("Constraint has the wrong type or is disabled")
    command = getattr(cmds, node_type)
    observed = _targets(cmds, command(node, query=True, targetList=True))
    weights = command(node, query=True, weightAliasList=True) or []
    if maintain_offset:
        offset_matches = all(isclose(a, b, rel_tol=1e-7, abs_tol=1e-6) for a, b in zip(before[-1], matrices[-1]))
    else:
        attrs = (["target[{}].targetOffset{}".format(i, axis)
                  for i in range(len(observed)) for axis in ("Translate", "Rotate")]
                 if kind == "parent" else ["offset"])
        neutral = 1.0 if kind == "scale" else 0.0
        offset_matches = all(all(isclose(n, neutral, abs_tol=1e-7) for n in cmds.getAttr(node + "." + attr)[0])
                             for attr in attrs)
    return {"targets_match": tuple(observed) == paths[:-1],
            "weights_active": len(weights) == len(observed) and all(
                isclose(cmds.getAttr(node + "." + weight), 1.0) for weight in weights),
            "offset_matches": offset_matches, "selection_matches": cmds.ls(selection=True, long=True) == [paths[-1]]}


def inspect_locator(name: str, select: bool = True) -> dict:
    import maya.cmds as cmds
    node = _one(cmds, name)
    return {"shape_type": cmds.nodeType(_shape(cmds, node)),
            "selection_matches": not select or cmds.ls(selection=True, long=True) == [node]}


def inspect_control(name: str, select: bool = True) -> dict:
    import maya.cmds as cmds
    node = _one(cmds, name)
    curve = _shape(cmds, node)
    if cmds.nodeType(curve) != "nurbsCurve":
        raise ValueError("The control does not own a NURBS curve")
    # A Maya circle is periodic, with its sampled edit points on the unit circle in XZ.
    spans = int(cmds.getAttr(curve + ".spans"))
    points = [cmds.pointOnCurve(curve, parameter=i / 8.0, turnOnPercentage=True, position=True)
              for i in range(8)] if spans else []
    position = cmds.xform(node, query=True, worldSpace=True, translation=True)
    return {"position": list(position),
            "is_circle": cmds.getAttr(curve + ".form") == 2 and len(points) == 8 and all(
                abs(y - position[1]) <= 1e-4 and
                abs((x - position[0]) ** 2 + (z - position[2]) ** 2 - 1) <= 1e-3
                for x, y, z in points),
            "selection_matches": not select or cmds.ls(selection=True, long=True) == [node]}


def inspect_primitive(name: str) -> dict:
    """Use the source wired to the visible mesh rather than its display name."""
    import maya.cmds as cmds
    shape = _shape(cmds, name)
    if cmds.nodeType(shape) != "mesh":
        raise ValueError("Expected a polygon mesh")
    sources = cmds.listConnections(shape + ".inMesh", source=True, destination=False) or []
    if len(sources) != 1:
        raise ValueError("The primitive generator is missing or ambiguous")
    generator = _one(cmds, sources[0])
    fields = {"polyCube": ("width", "height", "depth"), "polyPlane": ("width", "height"),
              "polySphere": ("radius",), "polyCylinder": ("radius", "height"),
              "polyCone": ("radius", "height"), "polyTorus": ("radius", "sectionRadius")}
    kind = cmds.nodeType(generator)
    if kind not in fields:
        raise ValueError("Unsupported mesh generator " + kind)
    factors = {"radius": 2.0, "sectionRadius": 8.0}
    sizes = [float(cmds.getAttr(generator + "." + k)) * factors.get(k, 1.0) for k in fields[kind]]
    return {"primitive_type": kind[4:].lower(), "size": sizes[0],
            "dimensions_consistent": all(isfinite(v) and v > 0 and abs(v - sizes[0]) < 1e-5 for v in sizes),
            "has_faces": cmds.polyEvaluate(shape, face=True) > 0}


_FACIAL_SOURCES = OrderedDict()


def _facial_controls(cmds, controls):
    if not isinstance(controls, dict) or not controls:
        raise ValueError("Provide explicit facial controls and values")
    channels = {}
    for plug, value in controls.items():
        name, _, attribute = plug.partition(".")
        if not attribute.isidentifier() or type(value) not in (int, float) or not isfinite(value):
            raise ValueError("A facial control requires a single numeric attribute")
        path = _one(cmds, name)
        target = path + "." + attribute
        if target in channels or not cmds.objExists(target):
            raise ValueError("Missing or duplicate facial control " + target)
        channels[target] = (cmds.ls(path, uuid=True)[0], float(value))
    return tuple(sorted(channels.items()))


def remember_facial_controls(controls):
    """Bind the implicit keying time and exact target UUIDs before writing."""
    import maya.cmds as cmds
    key = _facial_controls(cmds, controls)
    _FACIAL_SOURCES[key] = cmds.currentTime(query=True)
    _FACIAL_SOURCES.move_to_end(key)
    while len(_FACIAL_SOURCES) > 32:
        _FACIAL_SOURCES.popitem(last=False)


def inspect_facial_controls(controls=None, expression="", frame_range=None, export_path="") -> dict:
    """Read explicit keyed channels only. Labels and exported clips need separate evidence."""
    import maya.cmds as cmds
    channels = _facial_controls(cmds, controls)
    frame = _FACIAL_SOURCES.get(channels)
    if frame is None:
        raise ValueError("Cannot resolve the original facial keying time and targets")
    if export_path or expression or frame_range and list(frame_range) != [frame, frame]:
        raise ValueError("A single frame cannot verify an expression, clip range or exported FBX")
    errors = []
    for plug, (_, value) in channels:
        keys = cmds.keyframe(plug, query=True, time=(frame, frame), valueChange=True) or []
        if (len(keys) != 1 or not isclose(keys[0], value, abs_tol=1e-6)
                or not isclose(cmds.getAttr(plug, time=frame), value, abs_tol=1e-6)):
            errors.append(plug)
    return {"incorrect_keys": errors, "time_preserved": cmds.currentTime(query=True) == frame}


def inspect_key(object_name: str, attribute: str, frame) -> dict:
    """A matching interpolated pose alone does not establish an authored key."""
    import maya.cmds as cmds
    from maya_tools.Animation.bridge_keyframe import _CHANNELS
    from maya_tools.Animation.bridge_timeline import inspect_animation_range

    node = _one(cmds, object_name)
    if attribute not in _CHANNELS:
        raise ValueError("Expected a supported transform channel")
    selector = str(frame).lower().strip()
    if selector in {"first", "last"}:
        span = inspect_animation_range([node])
        frame = span["start_frame" if selector == "first" else "end_frame"]
    time = float(frame)
    plug = node + "." + attribute
    keys = cmds.keyframe(plug, query=True, time=(time, time), valueChange=True) or []
    if len(keys) != 1:
        raise ValueError("Expected exactly one key at the requested time")
    return {"frame": time, "key_value": float(keys[0]), "evaluated_value": float(cmds.getAttr(plug, time=time))}


def _color_matches(cmds, material, expected):
    if expected is None:
        return True
    named = {"red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1), "yellow": (1, 1, 0),
             "orange": (1, .5, 0), "purple": (.5, 0, 1), "black": (0, 0, 0), "white": (1, 1, 1),
             "grey": (.5, .5, .5), "gray": (.5, .5, .5)}
    if isinstance(expected, str):
        expected = named[expected.lower()]
    red, green, blue = (float(v) for v in expected[:3])
    raw = (red, green, blue)
    scale = 255.0 if max(raw) > 1 else 1.0
    rgb = cmds.getAttr(material + ".color")[0]
    return len(rgb) == 3 and all(abs(value / scale - channel) <= 1e-5 for value, channel in zip(raw, rgb))


def inspect_shader(material_name: str, color=None) -> dict:
    import maya.cmds as cmds
    node = _one(cmds, material_name)
    groups = cmds.listConnections(node + ".outColor", source=False, destination=True, type="shadingEngine") or []
    return {"shader_type": cmds.nodeType(node), "color_matches": _color_matches(cmds, node, color),
            "has_surface": any(cmds.isConnected(node + ".outColor", group + ".surfaceShader") for group in groups)}


def inspect_material_assignment(material_name: str, objects: list) -> dict:
    import maya.cmds as cmds
    material = _one(cmds, material_name)
    mismatches = []
    for path in _targets(cmds, objects):
        shape = _shape(cmds, path)
        groups = set(cmds.listConnections(shape, type="shadingEngine") or [])
        if (len(groups) != 1 or not cmds.isConnected(material + ".outColor", next(iter(groups)) + ".surfaceShader")
                or not cmds.sets(shape, isMember=next(iter(groups)))):
            mismatches.append(path)
    return {"wrong_assignments": mismatches}


def _skin(cmds, mesh):
    shape = _shape(cmds, mesh)
    if cmds.nodeType(shape) != "mesh":
        raise ValueError("Expected one skinned polygon mesh")
    clusters = cmds.ls(cmds.listHistory(shape) or [], type="skinCluster") or []
    if len(clusters) != 1:
        raise ValueError("Expected exactly one skinCluster")
    cluster = clusters[0]
    bound = [_shape(cmds, obj) for obj in cmds.skinCluster(cluster, query=True, geometry=True) or []]
    if bound != [shape]:
        raise ValueError("The skinCluster does not belong exclusively to this shape")
    influences = cmds.skinCluster(cluster, query=True, influence=True) or []
    return shape, cluster, _targets(cmds, influences)


def inspect_skin_binding(mesh: str, influences: list) -> dict:
    import maya.cmds as cmds
    shape, cluster, joints = _skin(cmds, mesh)
    return {"influences_match": set(_targets(cmds, influences)) == set(joints),
            "maximum_influences": int(cmds.getAttr(cluster + ".maxInfluences")),
            "vertex_count": int(cmds.polyEvaluate(shape, vertex=True))}


def inspect_influence(mesh: str, influence: str) -> dict:
    import maya.cmds as cmds
    _, cluster, joints = _skin(cmds, mesh)
    return {"cluster": cluster, "bound": _one(cmds, influence) in joints}


def inspect_weights(mesh: str, influence: str, components: list) -> dict:
    """Inspect each vertex individually. Averages can hide two opposing mistakes."""
    import maya.cmds as cmds
    import re
    shape, cluster, joints = _skin(cmds, mesh)
    joint = _one(cmds, influence)
    if joint not in joints or not isinstance(components, list) or not components:
        raise ValueError("Explicit bound influence and vertex components required")
    count = int(cmds.polyEvaluate(shape, vertex=True))
    minimum, maximum, seen = float("inf"), float("-inf"), set()
    for component in components:
        match = re.fullmatch(r"(.+)\.vtx\[(\d+)(?::(\d+))?\]", component)
        if not match or _shape(cmds, match[1]) != shape:
            raise ValueError("Expected explicit vertices of the same mesh")
        first, last = int(match[2]), int(match[3] or match[2])
        if not 0 <= first <= last < count:
            raise ValueError("Vertex index outside the mesh")
        for index in range(first, last + 1):
            if index in seen:
                raise ValueError("Duplicate vertex")
            seen.add(index)
            value = float(cmds.skinPercent(cluster, f"{shape}.vtx[{index}]", query=True, transform=joint))
            if not isfinite(value):
                raise ValueError("Invalid skin weight")
            minimum, maximum = min(minimum, value), max(maximum, value)
    return {"minimum": minimum, "maximum": maximum, "vertex_count": len(seen)}


def inspect_added_influence(mesh: str, influence: str) -> dict:
    import maya.cmds as cmds
    shape = _shape(cmds, mesh)
    count = int(cmds.polyEvaluate(shape, vertex=True))
    return inspect_weights(mesh, influence, [f"{shape}.vtx[0:{count - 1}]"])



def _position_report(cmds, paths):
    if not paths or any(not cmds.objectType(path, isAType="transform") for path in paths):
        raise ValueError("Movements require explicit Maya transforms")
    names = set(paths)
    report = {
        "scene": cmds.file(query=True, sceneName=True) or "<untitled>",
        "time": str(cmds.currentTime(query=True)) + " " + cmds.currentUnit(query=True, time=True),
        "positions": [], "identities": [], "basis": [],
    }
    identifiers = set()
    for node in paths:
        parent = node.rpartition("|")[0]
        while parent:
            if parent in names:
                raise ValueError("Moving nested targets would change a translation twice")
            parent = parent.rpartition("|")[0]
        uuids = cmds.ls(node, uuid=True) or []
        if len(uuids) != 1 or not uuids[0] or uuids[0] in identifiers:
            raise ValueError("Maya motion needs unique node UUIDs")
        identifiers.add(uuids[0])
        matrix = cmds.xform(node, query=True, worldSpace=True, matrix=True)
        if len(matrix) != 16 or not all(map(isfinite, matrix)):
            raise ValueError("Invalid world transform")
        report["identities"].append(uuids[0] + ":" + node)
        report["positions"].append([float(v) for v in matrix[12:15]])
        report["basis"].append([float(matrix[i]) for i in (0, 1, 2, 4, 5, 6, 8, 9, 10)])
    return report


def inspect_positions(objects: list) -> dict:
    """World-space XYZ, linear transform and exact identity per reviewed DAG target in order."""
    import maya.cmds as cmds
    return _position_report(cmds, _targets(cmds, objects))


def inspect_mesh_positions(objects: list) -> dict:
    """Resolve topmost visible mesh owners, including all mesh descendants of imported groups."""
    import maya.cmds as cmds
    roots, _ = mesh_motion_targets(cmds, objects)
    return _position_report(cmds, roots)


def mesh_motion_targets(cmds, objects):
    """Share target resolution while keeping matrix observations separate from authoring."""
    paths = _targets(cmds, objects)
    shapes = cmds.ls(*paths, dag=True, type="mesh", long=True) or []
    transforms = {}
    visible = set()
    for shape in shapes:
        if cmds.getAttr(shape + ".intermediateObject"):
            continue
        parents = cmds.listRelatives(shape, allParents=True, fullPath=True) or []
        if len(parents) != 1:
            raise ValueError("Mesh placement requires an unambiguous parent")
        transforms[parents[0]] = None
        visible.add(shape)
    roots = []
    for path in transforms:
        parent = path.rpartition("|")[0]
        while parent and parent not in transforms:
            parent = parent.rpartition("|")[0]
        if not parent:
            roots.append(path)
    if not roots:
        raise ValueError("The imported nodes contain no visible mesh to translate")
    return roots, len(visible)
