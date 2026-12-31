"""Measure the current hand rig in the same mesh coordinates used for import."""
from __future__ import annotations

import math

import maya.api.OpenMaya as om

from maya_tools.Rigging.mocap.setup_hik import digit_slots
from maya_tools.Rigging.skin_quality import mesh_context, unique_node
from .finger_bend import _studio_finger_chains
from .mesh_sections import MeshInteriorQuery


def _joint(name):
    if isinstance(name, dict):
        name = name.get("joint")
    if not name:
        return None
    if not isinstance(name, str) or any(c in name for c in "*?[]"):
        raise ValueError("Supply an exact joint path for each HIK finger slot.")
    return unique_node(name, "joint")


def capture_finger_guides(mesh_name: str, namespace: str = "", joint_map: dict | None = None) -> dict:
    """Read the current rest pose without changing time, weights or selection.

    Pass a Studio namespace or an explicit HIK mapping. Guides are object-space
    metres, assuming a Y-up, +Z-facing mesh. Use the same mesh coordinates on
    import. A missing chain leaves its whole hand unresolved.
    """
    if not isinstance(namespace, str) or any(c in namespace for c in "*?[]|"):
        raise ValueError("Use the exact namespace for one skeleton.")
    if joint_map is not None and not isinstance(joint_map, dict):
        raise ValueError("Map HIK finger slots to exact joint names.")
    node, mesh, _, _, _ = mesh_context(mesh_name, require_skin=False)
    if mesh.inclusiveMatrix().isSingular():
        raise ValueError("Check the mesh scale before measuring guides.")
    inverse = mesh.inclusiveMatrixInverse()
    query = MeshInteriorQuery(node)
    # Maya returns UI-unit bounds through cmds and centimetre intersections
    # through the native API. Keep the query in one coordinate system.
    bounds = query.mesh_fn.boundingBox
    bounds.transformUsing(mesh.inclusiveMatrix())
    query.bounds.update(min=bounds.min, max=bounds.max)
    query.diagonal = (bounds.max-bounds.min).length()
    query.tolerance = max(query.diagonal * 1.e-5, 1.e-6)
    inset_tips = []
    defaults = _studio_finger_chains(namespace) if joint_map is None else {}
    resolved = {"Left": {}, "Right": {}}
    missing = []
    seen = set()
    for name, slots in digit_slots():
        keys = slots[-4:]
        if joint_map is None:
            chain = defaults.get(name, [])
            joints = chain[-4:] if len(chain) == len(slots) else []
        else:
            joints = [_joint(joint_map.get(slot)) for slot in keys]
        if not joints or not all(joints):
            missing.append(name)
            continue
        previous = ""
        parent_point = None
        for key, joint in zip(keys, joints):
            if joint in seen or (previous and not joint.startswith(previous + "|")):
                raise ValueError("Use unique finger joints in root-to-tip order for " + name)
            seen.add(joint)
            previous = joint
            entry = om.MSelectionList()
            entry.add(joint)
            # Both API matrices use centimetres, regardless of Maya's UI units.
            point = om.MPoint() * entry.getDagPath(0).inclusiveMatrix()
            if not query.point_inside(point):
                if key != keys[-1]:
                    raise ValueError("Guide outside the mesh for " + key + ". Check the rest pose.")
                # Maya end markers can extend past a fingertip. Move the
                # measurement only along its own distal bone, never across
                # the gap to another finger or onto a different nearby mesh.
                for retreat in (.05, .10, .20, .35, .50):
                    sample = point + (parent_point-point) * retreat
                    if query.point_inside(sample):
                        point = sample
                        inset_tips.append(key)
                        break
                else:
                    raise ValueError("No interior fingertip for " + key + ". Check the rest pose.")
            parent_point = point
            point = point * inverse
            coords = [v * .01 for v in (point.x, point.y, point.z)]
            if not all(math.isfinite(v) for v in coords):
                raise ValueError("Check the fitted hand transform on " + joint)
            resolved["Left" if key.startswith("Left") else "Right"][key] = coords

    landmarks, unresolved = {}, []
    for side, hand in resolved.items():
        if len(hand) == 20:
            landmarks.update(hand)
        else:
            unresolved.append(side)
    return dict(mesh=node, landmarks=landmarks, unresolved=unresolved,
                inset_tips=inset_tips, missing_chains=missing, space="mesh", units="metres")
