"""Read-only comparisons for a neutral Y-up, +Z facing biped in Maya.

Run on Maya's main thread. The explicit worker environment and model file
are optional local tools. This module does not install or download them.
"""
from __future__ import annotations


from .placement.joint_mapping import _placement_operation


def _analysis_mesh(fn):
    """Weld exact seam duplicates and omit unused vertices on a copy."""
    import numpy as np
    import maya.api.OpenMaya as om

    vertices = np.array([(p.x, p.y, p.z) for p in fn.getPoints(om.MSpace.kWorld)])*.01
    triangles = np.asarray(fn.getTriangles()[1], dtype=int).reshape(-1, 3)
    vertices, indices = np.unique(vertices[triangles.ravel()], axis=0, return_inverse=True)
    return vertices, indices.reshape(-1, 3)


@_placement_operation
def preview_hand_landmarks(mesh, *, python=None, model=None, previews=None, landmarks=None):
    """Return guide candidates in metres from the evaluated world mesh.

    No scene objects, assignments, locks, or active selections are changed.
    Use a neutral unskinned copy. Only the isolated helper imports MediaPipe.
    """
    from .skin_quality import mesh_context
    from tech_connector.game_engine.authoring.character_digits import fit_character_digits
    from tech_connector.game_engine.authoring.character_fitting import fit_character_template
    from tech_connector.services.hand_landmark_service import measure_hands, propose_hinges, review_hinge_motion

    node, path, fn, skin, _ = mesh_context(mesh, require_skin=False)
    if node == path.fullPathName():
        raise ValueError("Select the body transform with one visible polygon shape.")
    if skin:
        raise ValueError("Preview on an unskinned copy in its neutral pose.")
    # Ask the existing correspondence solver about the original polygons
    # before triangulating. Vertex counts alone cannot identify a studio rig.
    from .placement.reference_meshes import solve_studio_reference_points
    evidence = {}
    reference, cases = solve_studio_reference_points(node, diagnostics=evidence)
    method = evidence.get("method")
    # Matching only sparse body samples cannot establish hand topology.
    if reference and cases and method in ("indexed", "reindexed"):
        # Return control to the established studio solve, including its own
        # detailed hand completion. Never mix predictions into a partial map.
        return dict(mesh=node, read_only=True, units="metres", route="studio_reference",
                    correspondence=method, reference_cases=list(cases), landmarks={},
                    observations=None, review_joints=[], skipped={}, unresolved=None,
                    motion_review={}, reviewed_positions={})
    vertices, triangles = _analysis_mesh(fn)
    fit = fit_character_template("biped", vertices, triangles, landmarks=landmarks)
    digits = fit_character_digits(fit, vertices, triangles)
    if bool(python) != bool(model):
        raise ValueError("Supply both the worker Python and the local hand model, or omit both.")
    measured = None
    proposals = dict(landmarks={}, skipped={}, motion_review={}, reviewed_positions={})
    if python:
        from subprocess import TimeoutExpired
        try:
            measured = measure_hands(fit, vertices, triangles, python=python, model=model, previews=previews)
        except (OSError, TimeoutExpired, RuntimeError, ValueError) as exc:
            proposals["skipped"]["worker"] = str(exc)
        else:
            candidates = propose_hinges(fit, vertices, triangles, measured)
            proposals = review_hinge_motion(fit, vertices, triangles, candidates)
            # Transfer eligibility by HIK slot. The studio scene can have a
            # different namespace, wrist frame or template from this probe.
            measured["reviewed_slots"] = sorted(
                slot for slot, key in fit["slots"].items() if key in proposals["landmarks"]
            )
    route = "mediapipe_review" if proposals["landmarks"] else "geometry_review"
    return dict(mesh=node, read_only=True, units="metres", route=route, correspondence=method,
                observations=measured,
                geometry=fit["positions"], slots=fit["slots"], unresolved=digits["unresolved"],
                review_joints=list(fit["uncertain_joints"]), **proposals)


def maya_fk_rotations(fit, pose):
    """Convert a Garden FK test to a new world-aligned preview joint hierarchy.

    Garden and Maya compose XYZ rotations differently. Resolve parent-space
    matrices first. This is only for a disposable zero-jointOrient preview,
    never a conversion for existing artist controls or nonzero bind rotations.
    """
    import math
    import numpy as np
    import maya.api.OpenMaya as om
    from tech_connector.game_engine.authoring.character_limbs import solve_character_pose

    if set(pose) != {"fk"}:
        raise ValueError("Only FK preview poses can be converted")
    solved = solve_character_pose(fit, pose)
    matrices = {k: np.asarray(m).reshape(4, 4)[:3, :3] for k, m in solved["matrices"].items()}
    rotations = {}
    for role in pose["fk"]:
        joint = fit["slots"].get(role, role)
        parent = fit["parents"][joint]
        local = np.eye(4)
        local[:3, :3] = matrices[joint] @ matrices[parent].T if parent else matrices[joint]
        euler = om.MTransformationMatrix(om.MMatrix(local.ravel().tolist())).rotation()
        euler.reorderIt(om.MEulerRotation.kXYZ)
        rotations[joint] = [math.degrees(a) for a in (euler.x, euler.y, euler.z)]
    return rotations
