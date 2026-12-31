"""Create and inspect editable Maya figures using the shared Z-up, metre-based part contract.

The assembly root handles the scene's up axis. Mesh data stays in Maya's internal
centimetres and part transforms remain editable in the scene's display units.
Only member identity and order are persisted. Readback measures the actual scene.
"""

from __future__ import annotations

import itertools
import json
import math
import re
import uuid

from blender_tools.asset_assembly import _PRIMITIVES, _unit_mesh, validate_asset
from blender_tools.figure_profiles import FIGURE_SHAPES, is_smooth_figure


_MEMBERS = "tcFigureMembers"
_SHAPES = FIGURE_SHAPES + _PRIMITIVES
_ID = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,27}")
_PLACEMENT = (.45, 0, 0, 0, 0, .45, 0, 0, 0, 0, .45, 0, 0, 0, 0, 1)


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Use a Maya figure identifier starting with a letter and containing letters, digits or _.")
    return value


def _label(name, key, index, count):
    suffix = "_%03d" % (index + 1) if count > 1 else ""
    return name + "_Part_" + _identifier(key) + suffix


def _palette(name, key):
    base = name + "_Mat_" + _identifier(key)
    return base, base + "_SG", base + "_Noise", base + "_Bump"


def _node_names(name, materials, parts):
    """Reserve every final Maya name before opening an undo chunk."""
    validate_asset(name, materials, parts)
    names = [_identifier(name)]
    for row in materials:
        names.extend(_palette(name, row["name"])[:4 if row.get("bump") else 2])
    for row in parts:
        if row["shape"] not in _SHAPES or "bevel" in row:
            raise ValueError("Use unmodified figure shapes or primitives for Maya figures.")
        count = row.get("count", 1)
        for index in range(count):
            label = _label(name, row["name"], index, count)
            names.extend((label, label + "Shape"))
    if len({label.casefold() for label in names}) != len(names):
        raise ValueError("Two figure members would use the same Maya node name.")
    return names


def validate_figure(name: str, materials: list, parts: list) -> None:
    """Check the shared contract and derived Maya node names before dispatch."""
    _node_names(name, materials, parts)


def _smooth(shape):
    return is_smooth_figure(shape) or shape in ("sphere", "cylinder", "torus", "cone")


def _root_angle(cmds):
    return -90 if cmds.upAxis(query=True, axis=True) == "y" else 0


def _dag(om, path):
    return om.MSelectionList().add(path).getDagPath(0)


def _create_material(cmds, create, remember, name, row):
    label, group, noise, bump = _palette(name, row["name"])
    material = create("standardSurface", label)
    cmds.setAttr(material + ".baseColor", *row["color"], type="float3")
    cmds.setAttr(material + ".specularRoughness", row["roughness"])
    cmds.setAttr(material + ".metalness", row["metallic"])
    if row.get("emission"):
        cmds.setAttr(material + ".emission", row["emission"])
        cmds.setAttr(material + ".emissionColor", *row["color"], type="float3")
    if row.get("bump"):
        texture = create("solidFractal", noise)
        surface = create("bump3d", bump)
        cmds.setAttr(texture + ".placementMatrix", *_PLACEMENT, type="matrix")
        cmds.setAttr(surface + ".bumpDepth", row["bump"])
        cmds.connectAttr(texture + ".outAlpha", surface + ".bumpValue")
        cmds.connectAttr(surface + ".outNormal", material + ".normalCamera")
    engine = cmds.sets(name=":" + group, empty=True, renderable=True, noSurfaceShader=True)
    remember(engine)
    for node in cmds.listConnections(engine, type="materialInfo") or []:
        remember(node)
    cmds.connectAttr(material + ".outColor", engine + ".surfaceShader")
    return engine


def _create_member(cmds, om, transform, row, index, shader):
    location = [v + index * d for v, d in zip(row["location"], row.get("step", (0, 0, 0)))]
    metres = om.MDistance(1, om.MDistance.kMeters).asUnits(om.MDistance.uiUnit())
    cmds.setAttr(transform + ".translate", *(v * metres for v in location))
    if "rotation" in row:
        degrees = om.MAngle(1, om.MAngle.kDegrees).asUnits(om.MAngle.uiUnit())
        cmds.setAttr(transform + ".rotate", *(v * degrees for v in row["rotation"]))
    vertices, faces = _unit_mesh(row["shape"])
    mesh = om.MFnMesh()
    mesh.create([om.MPoint(*(n * size * 100 for n, size in zip(vertex, row["size"]))) for vertex in vertices],
                [len(face) for face in faces], list(itertools.chain.from_iterable(faces)),
                parent=_dag(om, transform).node())
    mesh.setEdgeSmoothings(list(range(mesh.numEdges)), [_smooth(row["shape"])] * mesh.numEdges)
    mesh.cleanupEdgeSmoothing()
    shape = cmds.rename(mesh.fullPathName(), ":" + transform.rsplit("|", 1)[-1] + "Shape")
    cmds.sets(shape, edit=True, forceElement=shader)


def build_figure(name: str, materials: list, parts: list) -> dict:
    """Create one new figure without replacing or selecting existing user nodes."""
    names = _node_names(name, materials, parts)
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    collisions = cmds.ls(*(":" + label for label in names), long=True)
    if collisions:
        raise ValueError("A Maya figure node already exists: " + collisions[0])
    if cmds.namespace(query=True, relativeNames=True):
        raise ValueError("Finish the current Maya namespace operation before creating a figure.")

    created = []

    def remember(node):
        created.append(om.MObjectHandle(om.MSelectionList().add(node).getDependNode(0)))

    def create(kind, label, **kwargs):
        node = cmds.createNode(kind, name=":" + label, skipSelect=True, **kwargs)
        remember(node)
        return node

    chunk = "Create figure " + name + " " + uuid.uuid4().hex[:8]
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        try:
            root = create("transform", name)
            angle = om.MAngle(_root_angle(cmds), om.MAngle.kDegrees)
            cmds.setAttr(root + ".rotateX", angle.asUnits(om.MAngle.uiUnit()))
            shaders = {row["name"]: _create_material(cmds, create, remember, name, row) for row in materials}
            order = []
            for row in parts:
                count = row.get("count", 1)
                order.append([row["name"], "rotation" in row, count])
                for index in range(count):
                    node = create("transform", _label(name, row["name"], index, count), parent=root)
                    _create_member(cmds, om, node, row, index, shaders[row["material"]])
            cmds.addAttr(root, longName=_MEMBERS, dataType="string", hidden=True)
            cmds.setAttr(root + "." + _MEMBERS, json.dumps([list(shaders), order]), type="string")
            return inspect_figure(name)
        finally:
            cmds.undoInfo(closeChunk=True)
    except Exception:
        # A bridge can own an outer undo chunk. Never undo an unrelated edit.
        if cmds.undoInfo(query=True, state=True) and cmds.undoInfo(query=True, undoName=True) == chunk:
            cmds.undo()
        for handle in reversed(created):
            if handle.isValid():
                obj = handle.object()
                path = (om.MFnDagNode(obj).fullPathName() if obj.hasFn(om.MFn.kDagNode)
                        else om.MFnDependencyNode(obj).name())
                cmds.delete(path)
        raise


def _read_material(cmds, name, key):
    mat, group, noise, bump = _palette(name, key)
    if (cmds.nodeType(mat) != "standardSurface" or cmds.nodeType(group) != "shadingEngine"
            or not cmds.isConnected(mat + ".outColor", group + ".surfaceShader")
            or cmds.getAttr(mat + ".base") != 1 or cmds.getAttr(mat + ".opacity")[0] != (1, 1, 1)):
        raise ValueError("Invalid Maya figure shader: " + mat)
    result = {"name": key, "color": [round(v, 5) for v in cmds.getAttr(mat + ".baseColor")[0]],
              "metallic": round(cmds.getAttr(mat + ".metalness"), 5),
              "roughness": round(cmds.getAttr(mat + ".specularRoughness"), 5)}
    power = cmds.getAttr(mat + ".emission")
    if power:
        if cmds.getAttr(mat + ".emissionColor") != cmds.getAttr(mat + ".baseColor"):
            raise ValueError("Unexpected emission color on " + mat)
        result["emission"] = round(power, 5)
    if cmds.listConnections(mat + ".normalCamera", source=True, destination=False):
        if (cmds.nodeType(bump) != "bump3d" or cmds.nodeType(noise) != "solidFractal"
                or not cmds.isConnected(bump + ".outNormal", mat + ".normalCamera")
                or not cmds.isConnected(noise + ".outAlpha", bump + ".bumpValue")
                or any(not math.isclose(a, b, abs_tol=1e-6)
                       for a, b in zip(cmds.getAttr(noise + ".placementMatrix"), _PLACEMENT))):
            raise ValueError("Invalid procedural texture on " + mat)
        result["bump"] = round(cmds.getAttr(bump + ".bumpDepth"), 5)
    return result


def _read_mesh(mesh):
    """Recover the shape from ordered geometry, including winding and edge shading."""
    for shape in _SHAPES:
        unit, faces = _unit_mesh(shape)
        if len(unit) == mesh.numVertices and len(faces) == mesh.numPolygons:
            break
    else:
        raise ValueError("Unrecognized figure mesh topology.")
    counts, indices = mesh.getVertices()
    points = [(p.x / 100, p.y / 100, p.z / 100) for p in mesh.getPoints()]
    size = [max(axis) - min(axis) for axis in zip(*points)]
    if (list(counts) != list(map(len, faces)) or list(indices) != list(itertools.chain.from_iterable(faces))
            or any(not math.isclose(x, n * scale, abs_tol=1e-8, rel_tol=1e-6)
                   for point, vertex in zip(points, unit)
                   for x, n, scale in zip(point, vertex, size))
            or any(mesh.isEdgeSmooth(i) != _smooth(shape) for i in range(mesh.numEdges))):
        raise ValueError("Changed figure topology, vertices or shading.")
    return shape, size


def _measure_transform(cmds, om, path, root_matrix=None):
    if (path.isInstanced() or not cmds.getAttr(path.fullPathName() + ".visibility")
            or cmds.getAttr(path.fullPathName() + ".rotateOrder") != 0):
        raise ValueError("Hidden, instanced or reordered figure transform.")
    node = om.MFnDependencyNode(path.node())
    rotation = [node.findPlug("rotate" + k, False).asMAngle().asRadians() for k in "XYZ"]
    offset = [node.findPlug("translate" + k, False).asMDistance().asCentimeters() for k in "XYZ"]
    local = om.MTransformationMatrix(om.MEulerRotation(*rotation).asMatrix())
    local.setTranslation(om.MVector(*offset), om.MSpace.kTransform)
    matrix = local.asMatrix()
    if root_matrix is None:
        expected = om.MEulerRotation(math.radians(_root_angle(cmds)), 0, 0).asMatrix()
    else:
        expected = matrix * root_matrix
    if not expected.isEquivalent(path.inclusiveMatrix(), 1e-6):
        raise ValueError("The evaluated Maya transform changed on " + path.fullPathName())
    location = [x / 100 for x in offset]
    local.setTranslation(om.MVector(*location), om.MSpace.kTransform)
    return local.asMatrix(), location, [round(math.degrees(v), 5) for v in rotation]


def inspect_figure(name: str) -> dict:
    """Independently inspect live geometry, evaluated transforms and assigned shading networks."""
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    root = "|" + _identifier(name)
    if not cmds.objExists(root + "." + _MEMBERS) or cmds.nodeType(root) != "transform":
        raise ValueError("Maya figure root is missing: " + name)
    root_matrix, _, _ = _measure_transform(cmds, om, _dag(om, root))
    keys, order = json.loads(cmds.getAttr(root + "." + _MEMBERS))
    if (not isinstance(keys, list) or not 1 <= len(keys) <= 64
            or not isinstance(order, list) or not 1 <= len(order) <= 128
            or any(type(count) is not int or not 1 <= count <= 64 or type(rotated) is not bool
                   for _, rotated, count in order) or sum(row[2] for row in order) > 512):
        raise ValueError("Invalid figure member index.")
    materials = [_read_material(cmds, name, key) for key in keys]
    palette = {_palette(name, key)[1]: key for key in keys}
    children = set(cmds.listRelatives(root, children=True, fullPath=True) or [])
    vertices = polygons = 0
    parts, corners = [], []
    for key, rotated, count in order:
        part, positions = None, []
        for i in range(count):
            path = root + "|" + _label(name, key, i, count)
            if path not in children or cmds.nodeType(path) != "transform":
                raise ValueError("Missing part: " + path)
            children.remove(path)
            transform = _dag(om, path)
            matrix, offset, angles = _measure_transform(cmds, om, transform, root_matrix)
            positions.append(offset)
            if transform.childCount() != 1:
                raise ValueError("Unexpected children on " + path)
            transform.extendToShape()
            mesh = om.MFnMesh(transform)
            if (transform.isInstanced() or mesh.isIntermediateObject or not transform.isVisible()
                    or not cmds.getAttr(transform.fullPathName() + ".primaryVisibility")):
                raise ValueError("Hidden or instanced shape on " + path)
            shape, size = _read_mesh(mesh)
            groups, assignments = mesh.getConnectedShaders(0)
            if len(groups) != 1 or len(assignments) != mesh.numPolygons or any(assignments):
                raise ValueError("Unexpected material slots on " + path)
            shader = om.MFnDependencyNode(groups[0]).name()
            if shader not in palette:
                raise ValueError("Foreign shader on " + path)
            observed = dict(name=key, shape=shape, material=palette[shader], size=[round(v, 5) for v in size])
            if rotated or any(angles):
                observed["rotation"] = angles
            if part is not None and observed != part:
                raise ValueError("Repeated shapes no longer match on " + key)
            part = observed
            vertices += mesh.numVertices
            polygons += mesh.numPolygons
            corners.extend(tuple(om.MPoint(*corner) * matrix)[:3]
                           for corner in itertools.product(*[(-d / 2, d / 2) for d in size]))
        part["location"] = [round(n, 5) for n in positions[0]]
        if count > 1:
            step = [(b - a) / (count - 1) for a, b in zip(positions[0], positions[-1])]
            if any(not math.isclose(x, origin + i * delta, abs_tol=1e-5, rel_tol=1e-6)
                   for i, pos in enumerate(positions) for x, origin, delta in zip(pos, positions[0], step)):
                raise ValueError("Uneven spacing in " + key)
            part.update(count=count, step=[round(n, 5) for n in step])
        parts.append(part)
    if children:
        raise ValueError("Unexpected members on " + name)
    validate_figure(name, materials, parts)
    bounds = [[fn(axis) for axis in zip(*corners)] for fn in (min, max)]
    if not all(math.isfinite(value) for corner in bounds for value in corner):
        raise ValueError("Nonfinite Maya figure bounds.")
    return dict(ok=True, name=name, materials=materials, parts=parts, part_count=len(parts),
                material_count=len(materials), object_count=sum(p.get("count", 1) for p in parts),
                has_geometry=bool(vertices and polygons), vertices=vertices, polygons=polygons,
                world_bounds=bounds)
