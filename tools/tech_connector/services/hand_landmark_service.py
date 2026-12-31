"""Read-only hand landmark proposals for unlabelled character meshes (metres).

Detect 2D landmarks in separate calibrated views. The optional estimator
runs outside Maya. Triangulation only uses image coordinates, never the
classification score or an estimated depth in an unrelated coordinate frame.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

import numpy as np

from .multiview_landmark_service import triangulate_rays


_DIGITS = ("Thumb", "Index", "Middle", "Ring", "Pinky")


def _hand_views(vertices, faces, wrist, elbow):
    """Frame the hand from forearm and surface alone, before fitting digits."""
    direction = np.subtract(wrist, elbow)
    length = np.linalg.norm(direction)
    if not np.isfinite(length) or length <= 1.e-8:
        raise ValueError("Check the wrist and elbow")
    up = direction/length
    relative = vertices - wrist
    along = relative @ up
    radius = np.linalg.norm(relative, axis=1)
    # A stylized hand can be longer than the forearm. Trace the surface
    # beyond the wrist plane instead of clipping the fingertips to a ratio.
    from tech_connector.game_engine.authoring.character_digits import _components

    candidates = np.flatnonzero(along > 0.)
    if not len(candidates):
        return []
    graph = {i: set() for i in candidates}
    for a, b, c in faces[(along[faces] > 0.).all(axis=1)]:
        graph[a].update((b, c))
        graph[b].update((a, c))
        graph[c].update((a, b))
    region = min(_components(set(graph), graph), key=lambda ids: radius[ids].min(), default=[])
    if len(region) < 30 or radius[region].min() > .45*length:
        return []
    cloud = relative[region]
    spread = cloud - (cloud @ up)[:, None]*up
    _, scales, axes = np.linalg.svd(spread-spread.mean(axis=0), full_matrices=False)
    if scales[0] < 1.e-8 or scales[1] > .9*scales[0]:
        return []
    right = axes[0]
    if right[np.argmax(abs(right))] < 0.:
        right *= -1.
    depth = np.cross(right, up)
    reach = along[region].max()
    size = max(1.42*reach, 1.28*np.ptp(cloud @ right))
    center = wrist + up*(.4*reach) + right*.5*((cloud @ right).min()+(cloud @ right).max())
    selected = (along <= 0.) & (along > -.55*reach) & (radius < .9*reach)
    selected[region] = True
    ids, indices = np.unique(faces[selected[faces].all(axis=1)], return_inverse=True)
    if len(ids) < 30:
        return []
    views = []
    for sign in (1, -1):
        for angle in (0., 30., -30.):
            theta = math.radians(angle)
            x = sign*(math.cos(theta)*right + math.sin(theta)*depth)
            z = np.cross(x, up)
            basis = np.column_stack((x, -up, z))
            projected = (vertices[ids]-center) @ basis/size
            projected[:, :2] += .5
            views.append(dict(center=center, size=size, basis=basis,
                              crop=dict(points=projected.tolist(), triangles=indices.reshape(-1, 3).tolist())))
    return views


def _infer(crops, python, model, previews=None):
    script = Path(__file__).resolve().parents[1]/"scripts"/"mediapipe_hand_worker.py"
    args = [str(Path(python).resolve(strict=True)), "-I", str(script), str(Path(model).resolve(strict=True))]
    if previews:
        args.append(str(Path(previews).resolve(strict=True)))
    with tempfile.TemporaryDirectory(prefix="tc_hand_worker_") as tmp:
        env = dict(os.environ, MPLCONFIGDIR=tmp)
        for key in ("PYTHONPATH", "PYTHONHOME", "MAYA_APP_DIR"):
            env.pop(key, None)
        run = subprocess.run(args, text=True, input=json.dumps(crops, allow_nan=False),
                             capture_output=True, env=env, timeout=120, cwd=tmp,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if run.returncode:
        raise RuntimeError("Hand landmark worker failed. " + run.stderr[-750:])
    result = json.loads(run.stdout)
    if len(result["views"]) != len(crops):
        raise ValueError("Missing hand view results")
    return result


def _reconstruct(views, detections):
    """Lift observations through independent calibrated orthographic views."""
    seen = []
    for view, detection in zip(views, detections):
        if not detection:
            continue
        xy = np.asarray(detection["xy"], dtype=float)
        if xy.shape != (21, 2) or not np.isfinite(xy).all() or (xy < 0.).any() or (xy > 1.).any():
            continue
        basis, size = view["basis"], view["size"]
        origins = view["center"] + size*((xy-.5) @ basis[:, :2].T + basis[:, 2])
        seen.append((origins, -basis[:, 2]))
    # Palm and back are useful independent detections but parallel
    # projection lines. Count each unoriented viewing axis only once.
    axes = []
    for _, direction in seen:
        if all(abs(other @ direction) < .985 for other in axes):
            axes.append(direction)
    result = dict(view_count=len(seen), axis_count=len(axes), attempted=len(views), points=[], ray_error=[])
    if len(axes) < 2:
        return dict(result, reason="Need independent views")
    for idx in range(21):
        point, stats = triangulate_rays([dict(origin=p[idx].tolist(), direction=d.tolist()) for p, d in seen])
        result["points"].append(list(point))
        result["ray_error"].append(stats["max_ray_error"])
    return result


def measure_hands(fit, vertices, triangles, *, python, model, previews=None):
    """Propose wrist and finger points without editing the skeleton or starting a download."""
    vertices = np.asarray(vertices, dtype=float)
    faces = np.asarray(triangles, dtype=int).reshape(-1, 3)
    slots = fit["slots"]
    positions = fit["positions"]
    if (vertices.ndim != 2 or vertices.shape[1] != 3 or not np.isfinite(vertices).all()
            or not len(faces) or faces.min() < 0 or faces.max() >= len(vertices)):
        raise ValueError("Expected a finite triangle mesh")
    by_side = {}
    for side in ("Left", "Right"):
        wrist, elbow = [np.array(positions[slots[side+role]]) for role in ("Hand", "ForeArm")]
        by_side[side] = _hand_views(vertices, faces, wrist, elbow)
    crops = [view["crop"] for views in by_side.values() for view in views]
    batch = _infer(crops, python, model, previews) if crops else dict(views=[])
    detections = iter(batch.pop("views"))
    hands = {}
    for side, views in by_side.items():
        samples = [next(detections) for _ in views]
        report = _reconstruct(views, samples)
        report["observations"] = samples
        hands[side] = report
    return dict(batch, hands=hands, units="metres")


def propose_hinges(fit, vertices, faces, measurement):
    """Restrict image guidance to inner bends along measured finger axes.

    A predicted wrist or thumb base is a different anatomical landmark from
    a studio rig's rotation center. Preserve those and all supplied guides.
    Never use a detached, shared, or unmeasured digit as a target.
    """
    from tech_connector.game_engine.authoring.joint_placement import _section_query

    points = np.asarray(vertices, dtype=float)
    triangles = np.asarray(faces, dtype=int).reshape(-1, 3)
    query = _section_query(points[triangles], np.linalg.norm(np.ptp(points, axis=0))*1.e-9)
    proposals, skipped = {}, {}
    reviewed = measurement.get("reviewed_slots")
    eligible = None
    if reviewed is not None:
        if not isinstance(reviewed, list) or not all(isinstance(s, str) for s in reviewed):
            raise ValueError("Invalid reviewed hand slots")
        eligible = {fit["slots"][s] for s in reviewed if s in fit["slots"]}
    for side, row in measurement["hands"].items():
        hand = fit.get("digits", {}).get("hands", {}).get(side)
        if not hand or side in fit["digits"].get("coupled", {}):
            skipped[side] = "No independent surface branches"
            continue
        if row["axis_count"] < 3 or not row["points"]:
            skipped[side] = "Need three views with independent rays"
            continue
        samples = np.array(row["points"])
        errors = np.array(row["ray_error"])
        if (samples.shape != (21, 3) or errors.shape != (21,) or not np.isfinite(samples).all()
                or not np.isfinite(errors).all() or (errors < 0).any()):
            raise ValueError("Invalid hand measurements")
        for j, digit in enumerate(_DIGITS):
            chain = hand[digit]["chain"]
            pivots = np.array([fit["positions"][k] for k in chain])
            offset = 1 + 4*j
            axis = pivots[-1]-pivots[0]
            length = np.linalg.norm(axis)
            if length < 1.e-8 or any(k in fit.get("landmarks", ()) for k in chain):
                skipped[chain[0]] = "Degenerate or guided chain"
                continue
            axis /= length
            tips = samples[offset:offset+4]
            if (np.linalg.norm(tips[-1]-pivots[-1]) > .16*length or
                    np.any(np.diff(tips @ axis) <= 0)):
                skipped[chain[0]] = "Tip or digit order disagrees"
                continue
            for i in ((2,) if digit == "Thumb" else (1, 2)):
                key = chain[i]
                if eligible is not None and key not in eligible:
                    skipped[key] = "Not approved by the previous hand review"
                    continue
                delta = tips[i] - pivots[i]
                shift = float(delta @ axis)
                if (errors[offset+i] > .08*length or abs(shift) > .15*length
                        or np.linalg.norm(delta-shift*axis) > .10*length):
                    skipped[key] = "Inconsistent views or off-axis observation"
                    continue
                # Only apply a fraction of a consistent longitudinal offset.
                # Retain lateral centering on the measured branch.
                segment = pivots[i+1]-pivots[i] if shift > 0 else pivots[i]-pivots[i-1]
                projected = segment @ axis
                if projected <= 1.e-9:
                    skipped[key] = "Invalid bend order"
                    continue
                fraction = np.clip(.5*shift/projected, -.20, .20)
                candidate = pivots[i] + fraction*segment
                if any(not any(lo < p[a] < hi for lo, hi in query(p, a))
                       for p in (candidate, .5*(candidate+pivots[i])) for a in range(3)):
                    skipped[key] = "Insufficient interior support"
                    continue
                proposals[key] = candidate.tolist()
    return dict(landmarks=proposals, skipped=skipped)


def review_hinge_motion(fit, vertices, faces, proposals):
    """Screen one hand at a time on a disposable wrist-only bind.

    This checks tip ownership and skin distortion before showing a suggestion.
    Screen isolated thumb movement too. Grip contact and the artist's final
    skin still need to be checked on the actual rig.
    """
    from tech_connector.game_engine.authoring.character_digits import (
        check_finger_motion, finger_test_poses, fit_character_digits, refine_digit_weights,
        thumb_test_poses,
    )
    from tech_connector.game_engine.authoring.character_limbs import solve_character_pose
    from tech_connector.game_engine.deformation.character_binding import evaluate_skin, inspect_deformation

    points = np.asarray(vertices, dtype=float)
    accepted, checks, adjusted = {}, {}, {}
    skipped = dict(proposals["skipped"])
    for side, hand in fit["digits"]["hands"].items():
        keys = {key for finger in hand.values() for key in finger["chain"]}
        updates = {k: v for k, v in proposals["landmarks"].items() if k in keys}
        if not updates:
            continue
        # A distal observation must not cause a fresh estimate of the
        # thumb base or first hinge. Test the exact pivots Build will use.
        stable = hand["Thumb"]["chain"][:2]
        probe = dict(fit, positions={**fit["positions"], **updates}, joints=[],
                     landmarks=list(fit.get("landmarks", ())) + list(updates) + list(stable))
        wrist = fit["slots"][side+"Hand"]
        poses = {}
        checks[side] = dict(passed=False, poses=poses)
        try:
            measured = fit_character_digits(probe, points, faces)["hands"].get(side)
            if not measured:
                raise ValueError("Could not reproduce the guided hand")
            probe["digits"] = {"hands": {side: measured}}
            weights = refine_digit_weights(probe, points, faces, [{wrist: 1.} for _ in points], set())
            curls = finger_test_poses(probe)
            thumbs = thumb_test_poses(probe)
            for name, pose in {**curls, **thumbs}.items():
                solution = solve_character_pose(probe, pose)
                posed = evaluate_skin(points, weights, solution["matrices"])
                report = inspect_deformation(points, faces, posed)
                check_finger_motion(probe, points, posed, name, solution, report)
                poses[name] = dict(issues=report["issues"], motion=report.get("finger_motion", {}))
        except ValueError as exc:
            skipped[side] = "Cannot check finger motion. " + str(exc)
            continue
        # Do not promote a proposal if ownership of an independent thumb
        # cannot be tested, even when the shared curl looks plausible.
        if (len(curls) != 2 or len(thumbs) != 2
                or any(p["issues"] or len(p["motion"]) != 5 for p in poses.values())):
            skipped[side] = "Finger motion needs manual review"
            continue
        checks[side]["passed"] = True
        accepted.update(updates)
        adjusted.update({key: probe["positions"][key] for key in sorted(keys)})
    return dict(landmarks=accepted, skipped=skipped, motion_review=checks, reviewed_positions=adjusted)
