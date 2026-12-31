"""Pickable, depth-independent Maya curve shapes for anatomical controls."""

import math

import maya.api.OpenMaya as om
import maya.cmds as cmds


_COLORS = {"l": (0.10, 0.82, 1.0), "r": (1.0, 0.32, 0.14)}
_CENTER = (1.0, 0.82, 0.12)
_RADIUS = {"Hands": 0.40, "Face": 0.19, "Head": 1.2, "Torso": 1.65}


def _ring(radius, axis):
    # Four rational quadratic quarter arcs give a round silhouette at any zoom.
    points = []
    for u, v in ((1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0),
                 (-1, -1), (0, -1), (1, -1), (1, 0)):
        xyz = (u * radius, v * radius, 0.0)
        weight = math.sqrt(0.5) if u and v else 1.0
        points.append(om.MPoint(*(xyz[axis:] + xyz[:axis]), weight))
    data = om.MFnNurbsCurveData().create()
    om.MFnNurbsCurve().create(points, (0, 0, 1, 1, 2, 2, 3, 3, 4, 4), 2,
                              om.MFnNurbsCurve.kClosed, False, True, data)
    return data


def _attach_curve(parent, role, data, width):
    # Creating the shape with cmds keeps undo/redo intact without extra
    # transforms or history nodes. Set the cached geometry directly.
    shape = cmds.createNode("nurbsCurve", parent=parent, skipSelect=True)
    om.MSelectionList().add(shape + ".cached").getPlug(0).setMObject(data)
    color = _COLORS.get(role.partition("_")[0], _CENTER)
    cmds.setAttr(shape + ".overrideEnabled", True)
    cmds.setAttr(shape + ".overrideRGBColors", True)
    cmds.setAttr(shape + ".overrideColorRGB", *color)
    cmds.setAttr(shape + ".lineWidth", width)
    cmds.setAttr(shape + ".alwaysDrawOnTop", True)


def create_handle(parent, role, region, radius):
    """Add three orthogonal rings under an existing proxy in its caller's undo chunk.

    Radius is the body sizing unit in Maya scene units. Side and segment details
    come from the anatomical role, independent of the actual DAG path.
    """
    scale = _RADIUS.get(region, 1.5)
    if region == "Face" and "eyelidTip" in role:
        scale = 0.09
    length = om.MDistance(radius * scale, om.MDistance.uiUnit()).asCentimeters()
    width = 1.5 if region in ("Hands", "Face") else 2.25
    for axis in range(3):
        _attach_curve(parent, role, _ring(length, axis), width)


def create_move_all_handle(parent, role, radius):
    """Frame the wrist or ankle rings with a larger local-axis wire box."""
    half = om.MDistance(radius * 2.4, om.MDistance.uiUnit()).asCentimeters()
    corners = ((-half, -half), (half, -half), (half, half), (-half, half))
    # Each stroke joins one edge on each face via a corner post. Together
    # the four strokes draw all twelve edges once, with no crossing diagonals.
    for i, corner in enumerate(corners):
        points = (om.MPoint(*corners[i - 1], -half), om.MPoint(*corner, -half),
                  om.MPoint(*corner, half), om.MPoint(*corners[(i + 1) % 4], half))
        data = om.MFnNurbsCurveData().create()
        om.MFnNurbsCurve().create(points, (0, 1, 2, 3), 1,
                                  om.MFnNurbsCurve.kOpen, False, False, data)
        _attach_curve(parent, role, data, 2.25)


def create_follow_handle(parent, role, radius, direction):
    """Point along signed local X toward the joint that follows this control."""
    scale = 0.7 if role.endswith("_toeTip") else 1.0
    unit = om.MDistance(radius * scale, om.MDistance.uiUnit()).asCentimeters()
    # Cross two rounded chevrons on diagonal planes so the side and top
    # silhouettes each read as a single arrowhead with an open back.
    profile = ((3.05, -1.25), (4.28, -.15), (4.45, 0), (4.28, .15), (3.05, 1.25))
    for diagonal in (-1, 1):
        points = [om.MPoint(direction * x * unit, y * unit, diagonal * y * unit)
                  for x, y in profile]
        data = om.MFnNurbsCurveData().create()
        om.MFnNurbsCurve().create(points, (0, 0, 1, 2, 3, 3), 2,
                                  om.MFnNurbsCurve.kOpen, False, False, data)
        _attach_curve(parent, role, data, 2.25)


def create_face_handle(parent, role, radius, matrix, main=False):
    """Offset an outlined facial control in front view, keeping the joint pivot."""
    side, _, feature = role.partition("_")
    outward = 1 if side == "l" else -1
    dx = dy = 0.0
    if main:
        dy = 1.06 if feature.startswith("brow") else -1.16
        outline = ((-.76, 0), (-.56, .17), (.56, .17),
                   (.76, 0), (.56, -.17), (-.56, -.17))
    else:
        width, height = .22, .18
        if feature.startswith("brow"):
            dy = .49
        elif "eyelid" in feature:
            width, height = .16, .14
            if feature.startswith("upper_"):
                dy = .38
            elif feature.startswith("lower_"):
                # The lower lid and upper cheek rings leave a narrow gap.
                dy, height = -.21, .085
            else:
                dx = outward * (-.36 if feature.startswith("inner_") else .36)
        elif feature.startswith("lip_corner"):
            dx = outward * .58
        else:
            dy = .54 if feature.startswith("upper_") else -.54
        outline = ((-width, 0), (0, height), (width, 0), (0, -height))

    # Invert just the rotation applied to the handle transform. The drawing
    # stays upright even on mirrored joints with different local axes.
    unit = om.MDistance(radius, om.MDistance.uiUnit()).asCentimeters()
    rotation = om.MTransformationMatrix(om.MMatrix(matrix)).rotation(asQuaternion=True)
    inverse = rotation.inverse()
    points = []
    for x, y in outline + outline[:1]:
        offset = om.MVector(dx + x, dy + y, .1) * unit
        points.append(om.MPoint(*offset.rotateBy(inverse)))
    data = om.MFnNurbsCurveData().create()
    om.MFnNurbsCurve().create(points, tuple(range(len(points))), 1,
                              om.MFnNurbsCurve.kClosed, False, False, data)
    _attach_curve(parent, role, data, 2.5 if main else 2.0)


def orient_handle(node, angles, hold_shape=False):
    """Keep the visible wrist curves still when only the hand tip is dragged."""
    if math.dist(cmds.getAttr(node + ".rotateAxis")[0], angles) <= 1e-8:
        return
    # The Move tool needs the new joint axes even when the artist wants the
    # wrist silhouette to stay put. Only these temporary curves are involved.
    curves = []
    if hold_shape:
        for shape in cmds.listRelatives(node, shapes=True, fullPath=True, type="nurbsCurve") or []:
            curve = om.MFnNurbsCurve(om.MSelectionList().add(shape).getDagPath(0))
            curves.append((curve, curve.cvPositions(om.MSpace.kWorld)))
    cmds.setAttr(node + ".rotateAxis", *angles)
    for curve, points in curves:
        curve.setCVPositions(points, om.MSpace.kWorld)
        curve.updateCurve()
