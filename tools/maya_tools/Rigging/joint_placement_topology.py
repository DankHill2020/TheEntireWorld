"""Exact mesh-topology identity helpers for joint placement."""

from __future__ import annotations

import hashlib
import struct


def _canonical_face(indices):
    """Canonicalize a polygon loop independent of face order and winding."""
    values = tuple(int(value) for value in indices)
    if len(values) < 2:
        return values
    candidates = []
    for loop in (values, tuple(reversed(values))):
        candidates.extend(loop[index:] + loop[:index] for index in range(len(loop)))
    return min(candidates)


def mesh_topology_fingerprint(mesh):
    """Return counts plus a stable connectivity hash for vertex-index transfer.

    The hash deliberately uses polygon vertex indices, not point positions, so
    deformations and proportion changes preserve identity while meshes with
    coincident counts but different connectivity are rejected.
    """
    import maya.cmds as cmds
    import maya.api.OpenMaya as om

    if cmds.nodeType(mesh) == "mesh":
        shapes = [cmds.ls(mesh, long=True)[0]]
    else:
        shapes = cmds.listRelatives(
            mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True
        ) or []
    if len(shapes) != 1:
        raise RuntimeError(
            "Expected one visible mesh shape for topology fingerprint: {} (found {}).".format(
                mesh, len(shapes)
            )
        )

    selection = om.MSelectionList()
    selection.add(shapes[0])
    mesh_fn = om.MFnMesh(selection.getDagPath(0))
    return connectivity_fingerprint(int(mesh_fn.numVertices), *mesh_fn.getVertices())


def connectivity_fingerprint(vertex_count, face_counts, vertex_ids):
    """Compute the existing indexed fingerprint from an explicit polygon stream."""
    face_count = len(face_counts)

    cursor = 0
    canonical_faces = []
    for count in face_counts:
        count = int(count)
        canonical_faces.append(_canonical_face(vertex_ids[cursor:cursor + count]))
        cursor += count
    canonical_faces.sort()

    digest = hashlib.sha256()
    digest.update(struct.pack("!II", vertex_count, face_count))
    for face in canonical_faces:
        digest.update(struct.pack("!I", len(face)))
        for vertex_id in face:
            digest.update(struct.pack("!I", vertex_id))
    return {
        "vertex_count": vertex_count,
        "face_count": face_count,
        "connectivity_sha256": digest.hexdigest(),
    }
