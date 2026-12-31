"""Recover hand, eye, toe and head landmarks from approved reference meshes."""

from __future__ import annotations
import re
from statistics import median
from typing import Dict, Iterable, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging import joint_placement_ml

from .joint_mapping import _FIT_CACHE
from .mesh_sections import (
    _as_mesh_transform,
    get_mesh_bounds,
)
from .reference_meshes import (
    _reference_order,
    _reference_vertices,
    _load_reference_placement_corpus,
    _reference_shape_distance,
    _rank_reference_entries,
    _affine_transfer_point,
    _topology_reference_matches_mesh,
    solve_studio_reference_points,
    solve_topology_reference_points,
)
from .skeleton_layout import (
    Vector3,
    DEFAULT_PLACEMENT_TEMPLATE,
    TEMPLATE_CORE_JOINTS,
    INTERNAL_HEAD_REFERENCE_JOINTS,
    REFERENCE_TOE_JOINTS,
)
from .template_points import (
    solve_studio_template_points,
)


def _reference_entries_matching_mesh_topology(mesh, entries):
    """Keep vertex transfers limited to exact or proven index-compatible meshes."""
    mesh = _as_mesh_transform(mesh)
    signature, order = _reference_order(mesh)
    return [
        entry for entry in entries
        if _topology_reference_matches_mesh(mesh, entry, signature, order)
    ]


def solve_reference_thumb_dorsal_vectors(mesh: str) -> Dict[str, Vector3]:
    """Transfer approved thumb roll vectors through matching mesh topology."""
    mesh = _as_mesh_transform(mesh)
    ranked = _rank_reference_entries(mesh, require_detail=True)
    matching_entries = _reference_entries_matching_mesh_topology(
        mesh, [candidate for _distance, candidate in ranked]
    )
    selected = [
        (distance, entry) for distance, entry in ranked
        if entry in matching_entries
        and entry.get("joint_axes")
    ][:5]
    if not selected:
        return {}

    names = (
        "l_thumb_01", "l_thumb_02", "l_thumb_03",
        "r_thumb_01", "r_thumb_02", "r_thumb_03",
    )
    required_ids = sorted({
        int(index)
        for _distance, reference in selected
        for name in names
        for index in ((reference.get("topology") or {}).get("joint_vertices") or {}).get(name, [])
        if str(index) in ((reference.get("topology") or {}).get("vertices") or {})
    })
    if not required_ids:
        return {}
    target_vertices = _reference_vertices(mesh, required_ids, _reference_order(mesh)[1])

    samples_by_name = {name: [] for name in names}
    for _distance, reference in selected:
        topology = reference.get("topology") or {}
        source_vertices = topology.get("vertices") or {}
        joint_vertices = topology.get("joint_vertices") or {}
        joint_axes = reference.get("joint_axes") or {}
        joint_points = reference.get("detail_points") or {}
        for name in names:
            source_joint = joint_points.get(name)
            source_up = (joint_axes.get(name) or {}).get("y")
            if source_joint is None or source_up is None:
                continue
            indices = [
                int(index) for index in joint_vertices.get(name, [])
                if str(index) in source_vertices and int(index) in target_vertices
            ]
            source_samples = [
                tuple(float(value) for value in source_vertices[str(index)])
                for index in indices
            ]
            target_samples = [target_vertices[index] for index in indices]
            source_origin = tuple(float(value) for value in source_joint)
            source_tip = tuple(
                source_origin[axis] + float(source_up[axis]) * 0.02
                for axis in range(3)
            )
            target_origin = _affine_transfer_point(
                source_samples, target_samples, source_origin
            )
            target_tip = _affine_transfer_point(
                source_samples, target_samples, source_tip
            )
            if target_origin is None or target_tip is None:
                continue
            vector = om.MVector(*target_tip) - om.MVector(*target_origin)
            if vector.length() <= 1.0e-8:
                continue
            vector.normalize()
            if vector * om.MVector(0.0, 1.0, 0.0) < 0.0:
                vector *= -1.0
            samples_by_name[name].append(vector)

    result = {}
    for name, samples in samples_by_name.items():
        if not samples:
            continue
        vector = om.MVector()
        for sample in samples:
            vector += sample
        if vector.length() <= 1.0e-8:
            continue
        vector.normalize()
        result[name] = (vector.x, vector.y, vector.z)
    return result


def solve_reference_thumb_knuckle_z_vectors(mesh: str) -> Dict[str, Vector3]:
    """Transfer the approved local-Z thumb direction through mesh topology.

    A shortest-arc bone aim preserves the reference roll approximately, but it
    cannot account for character-specific deformation around the thumb mound.
    Exact-topology affine transfer makes local Z follow the visible knuckle
    surface while leaving the joint positions and local-X aims authoritative.
    """
    mesh = _as_mesh_transform(mesh)
    ranked = _rank_reference_entries(mesh, require_detail=True)
    matching_entries = _reference_entries_matching_mesh_topology(
        mesh, [candidate for _distance, candidate in ranked]
    )
    selected = [
        (distance, entry) for distance, entry in ranked
        if entry in matching_entries
        and entry.get("joint_axes")
    ][:5]
    if not selected:
        return {}

    names = (
        "l_thumb_01", "l_thumb_02", "l_thumb_03",
        "r_thumb_01", "r_thumb_02", "r_thumb_03",
    )
    required_ids = sorted({
        int(index)
        for _distance, reference in selected
        for name in names
        for index in (
            (reference.get("topology") or {}).get("joint_vertices") or {}
        ).get(name, [])
        if str(index) in (
            (reference.get("topology") or {}).get("vertices") or {}
        )
    })
    if not required_ids:
        return {}
    target_vertices = _reference_vertices(mesh, required_ids, _reference_order(mesh)[1])

    samples_by_name = {name: [] for name in names}
    for _distance, reference in selected:
        topology = reference.get("topology") or {}
        source_vertices = topology.get("vertices") or {}
        joint_vertices = topology.get("joint_vertices") or {}
        joint_axes = reference.get("joint_axes") or {}
        joint_points = reference.get("detail_points") or {}
        for name in names:
            source_joint = joint_points.get(name)
            source_z = (joint_axes.get(name) or {}).get("z")
            if source_joint is None or source_z is None:
                continue
            indices = [
                int(index) for index in joint_vertices.get(name, [])
                if str(index) in source_vertices
                and int(index) in target_vertices
            ]
            source_samples = [
                tuple(float(value) for value in source_vertices[str(index)])
                for index in indices
            ]
            target_samples = [target_vertices[index] for index in indices]
            source_origin = tuple(float(value) for value in source_joint)
            source_tip = tuple(
                source_origin[axis] + float(source_z[axis]) * 0.02
                for axis in range(3)
            )
            target_origin = _affine_transfer_point(
                source_samples, target_samples, source_origin
            )
            target_tip = _affine_transfer_point(
                source_samples, target_samples, source_tip
            )
            if target_origin is None or target_tip is None:
                continue
            vector = om.MVector(*target_tip) - om.MVector(*target_origin)
            if vector.length() <= 1.0e-8:
                continue
            vector.normalize()
            samples_by_name[name].append(vector)

    result = {}
    for name, samples in samples_by_name.items():
        if not samples:
            continue
        canonical = om.MVector(samples[0])
        vector = om.MVector()
        for sample in samples:
            sample = om.MVector(sample)
            if sample * canonical < 0.0:
                sample *= -1.0
            vector += sample
        if vector.length() <= 1.0e-8:
            continue
        vector.normalize()
        result[name] = (vector.x, vector.y, vector.z)
    return result


def solve_reference_eyelid_tip_points(mesh: str) -> Dict[str, Vector3]:
    """Use indexed eyelid patches or a confirmed near-identical surface.

    Eyelid surface patches are nearly planar, so a free affine fit can produce
    a valid mathematical transform with a wildly incorrect ray direction.
    Inverse-distance interpolation of the authored neighboring vertices keeps
    every result on the corresponding eyelid loop.
    """
    mesh = _as_mesh_transform(mesh)
    ranked = _rank_reference_entries(mesh, require_detail=True)
    matching_entries = _reference_entries_matching_mesh_topology(
        mesh, [candidate for _distance, candidate in ranked]
    )
    selected = [
        (distance, entry) for distance, entry in ranked
        if entry in matching_entries
    ][:5]
    pattern = re.compile(
        r"^(?:l|r)_(?:inner|outer|upper|lower)_eyelidTip\d*$",
        re.IGNORECASE,
    )
    if not selected:
        # An approved, near-identical surface can supply lid landmarks
        # without borrowing vertex indices from incompatible topology.
        evidence = {}
        landmarks, _ = solve_studio_reference_points(mesh, diagnostics=evidence)
        if evidence.get("method") != "surface":
            return {}
        return {name: point for name, point in landmarks.items()
                if pattern.match(name) and joint_placement_ml.finite_point(point)}
    names = sorted({
        name
        for _distance, entry in selected
        for name in (entry.get("detail_points") or {})
        if pattern.match(name)
    })
    required_ids = sorted({
        int(index)
        for _distance, entry in selected
        for name in names
        for index in ((entry.get("topology") or {}).get("joint_vertices") or {}).get(name, [])
        if str(index) in ((entry.get("topology") or {}).get("vertices") or {})
    })
    if not required_ids:
        return {}
    target_vertices = _reference_vertices(mesh, required_ids, _reference_order(mesh)[1])
    samples_by_name = {name: [] for name in names}
    for _distance, entry in selected:
        topology = entry.get("topology") or {}
        source_vertices = topology.get("vertices") or {}
        joint_vertices = topology.get("joint_vertices") or {}
        detail_points = entry.get("detail_points") or {}
        for name in names:
            source_joint = detail_points.get(name)
            if source_joint is None:
                continue
            source_joint_vector = om.MVector(*source_joint)
            candidates = []
            for raw_index in joint_vertices.get(name, []):
                index = int(raw_index)
                source_vertex = source_vertices.get(str(index))
                if source_vertex is None or index not in target_vertices:
                    continue
                distance = (om.MVector(*source_vertex) - source_joint_vector).length()
                candidates.append((distance, index))
            candidates.sort(key=lambda item: item[0])
            nearest = candidates[:8]
            if not nearest:
                continue
            weights = [1.0 / max(distance, 1.0e-6) ** 4 for distance, _index in nearest]
            total_weight = sum(weights)
            point = om.MVector()
            for weight, (_distance_value, index) in zip(weights, nearest):
                point += om.MVector(*target_vertices[index]) * (weight / total_weight)
            samples_by_name[name].append((point.x, point.y, point.z))

    return {
        name: tuple(median(sample[axis] for sample in samples) for axis in range(3))
        for name, samples in samples_by_name.items()
        if samples
    }


def solve_reference_eye_centers(
    mesh: str,
    eyelid_tip_points: Optional[Dict[str, Vector3]] = None,
) -> Dict[str, Vector3]:
    """Score character-local globe shells against an anatomically matched lid."""
    # The host reloads scene_face_landmarks after reference_landmarks.
    from .scene_face_landmarks import _eye_candidates

    mapped_tips = (solve_reference_eyelid_tip_points(mesh)
                   if eyelid_tip_points is None else eyelid_tip_points)
    rings = {}
    for side in ("l", "r"):
        pattern = re.compile(r"^%s_(?:inner|outer|upper|lower)_eyelidTip\d*$" % side, re.I)
        points = [om.MVector(*point) for name, point in mapped_tips.items()
                  if pattern.match(name) and joint_placement_ml.finite_point(point)]
        if len(points) < 4:
            continue
        center = sum(points, om.MVector()) / len(points)
        span = max((point - center).length() for point in points) * 2.0
        if span > 0:
            rings[side + "_eye"] = (center, span, points)
    if not rings:
        return {}

    matches = []
    for unnamed, error, radius, pivot in _eye_candidates(mesh, rings):
        center = om.MVector(*pivot)
        for name, (midpoint, span, points) in rings.items():
            if not span * .5 <= 2 * radius <= span * 3.0:
                continue
            if (center - midpoint).length() > 2 * radius:
                continue
            score = sum(abs((p - center).length() - radius) for p in points) / len(points) / radius
            if score < .45:
                matches.append((unnamed, score + error, name, pivot))

    result = {}
    for _, _, name, pivot in sorted(matches):
        if name not in result and pivot not in result.values():
            result[name] = pivot
    return result


def smooth_reference_eyelid_tip_points(
    points: Dict[str, Vector3],
    iterations: int = 4,
    strength: float = 0.4,
) -> Tuple[Dict[str, Vector3], Dict[str, object]]:
    """Regularize each authored eyelid arc while preserving both corners.

    Upper and lower lids are smoothed independently so the inner and outer
    canthi remain exact.  The caller projects the resulting proposals back to
    the mesh, making this a curve-quality pass rather than a free-space edit.
    """
    result = dict(points)
    strength = max(0.0, min(float(strength), 1.0))
    iterations = max(0, int(iterations))
    report = {"smoothed_tip_count": 0, "iterations": iterations, "strength": strength}

    def _suffix(name: str) -> int:
        match = re.search(r"(\d+)$", name)
        return int(match.group(1)) if match else 0

    def _roughness(names: List[str], values: Dict[str, Vector3]) -> float:
        if len(names) < 3:
            return 0.0
        vectors = [om.MVector(*values[name]) for name in names]
        length = sum((vectors[index] - vectors[index - 1]).length() for index in range(1, len(vectors)))
        if length <= 1.0e-8:
            return 0.0
        second_difference = sum(
            (vectors[index - 1] - (vectors[index] * 2.0) + vectors[index + 1]).length()
            for index in range(1, len(vectors) - 1)
        )
        return float(second_difference / length)

    before_values = dict(points)
    arc_names = []
    for side in ("l", "r"):
        inner = side + "_inner_eyelidTip"
        outer = side + "_outer_eyelidTip"
        upper = sorted(
            (name for name in points if re.match(r"^%s_upper_eyelidTip\d+$" % side, name, re.I)),
            key=_suffix,
            reverse=True,
        )
        lower = sorted(
            (name for name in points if re.match(r"^%s_lower_eyelidTip\d+$" % side, name, re.I)),
            key=_suffix,
        )
        arcs = []
        if inner in points and outer in points and upper:
            arcs.append([inner] + upper + [outer])
        if inner in points and outer in points and lower:
            arcs.append([outer] + lower + [inner])
        for names in arcs:
            arc_names.append(names)
            working = {name: om.MVector(*result[name]) for name in names}
            for _iteration in range(iterations):
                updated = dict(working)
                for index in range(1, len(names) - 1):
                    name = names[index]
                    neighbor_midpoint = (working[names[index - 1]] + working[names[index + 1]]) * 0.5
                    updated[name] = (working[name] * (1.0 - strength)) + (neighbor_midpoint * strength)
                working = updated
            for name, vector in working.items():
                result[name] = (vector.x, vector.y, vector.z)

    affected = {name for names in arc_names for name in names[1:-1]}
    report["smoothed_tip_count"] = len(affected)
    report["roughness_before"] = sum(_roughness(names, before_values) for names in arc_names)
    report["roughness_after"] = sum(_roughness(names, result) for names in arc_names)
    return result, report


def _align_displaced_digits(detail, core, bounds):
    """Transport a detached reference hand into the fitted forearm frame.

    A silhouette neighbor may have horizontal arms on a steep A-pose target.
    Do not re-pose a supported hand, modify core pivots, or scale individual
    fingers. Local mesh fitting still determines the final positions.
    """
    aligned = dict(detail)
    margin = bounds["height"] * 0.0025

    def inside(point):
        return all(bounds["min"][i] - margin <= point[i] <= bounds["max"][i] + margin
                   for i in range(3))

    for side in ("l_", "r_"):
        hand, elbow = side + "hand", side + "lowerarm"
        if not all(key in detail and key in core for key in (hand, elbow)):
            continue
        if inside(detail[hand]) or not inside(core[hand]):
            continue
        old = om.MVector(*detail[hand])
        new = om.MVector(*core[hand])
        source = old - om.MVector(*detail[elbow])
        target = new - om.MVector(*core[elbow])
        if min(source.length(), target.length()) < 1.0e-8:
            continue
        rotation = source.rotateTo(target)
        for name, point in detail.items():
            if re.fullmatch(side + r"(?:thumb|index|middle|ring|pinky)_0[1-5]", name):
                aligned[name] = tuple(new + (om.MVector(*point) - old).rotateBy(rotation))
    return aligned


def solve_reference_detail_points(
    mesh: str,
    reference_count: int = 3,
    use_topology_reference: bool = False,
) -> Tuple[Dict[str, Vector3], List[str]]:
    """Blend the closest approved full skeletons into target mesh space.

    The atlas supplies anatomical proportions for fingers, thumbs, feet,
    correctives, and facial branches.  Mesh-volume fitting is intentionally a
    secondary local correction so it cannot rebuild those branches from an
    ambiguous front-view section.
    """
    topology_points, topology_references = (
        solve_topology_reference_points(mesh)
        if use_topology_reference else ({}, [])
    )
    if topology_points:
        return topology_points, topology_references
    ranked = _rank_reference_entries(mesh, require_detail=True)
    if not ranked:
        return {}, []
    selected = ranked[:max(1, int(reference_count))]
    bounds = get_mesh_bounds(mesh)
    origin = (bounds["center"].x, bounds["min"].y, bounds["center"].z)
    height = bounds["height"]
    names = sorted({
        name
        for _distance, entry in selected
        for name in entry.get("detail_points", {})
    })
    points = {}
    for name in names:
        samples = []
        for distance, entry in selected:
            point = entry.get("detail_points", {}).get(name)
            if point is None:
                continue
            weight = 1.0 / max(distance, 0.002) ** 2
            samples.append((weight, point))
        if not samples:
            continue
        total_weight = sum(weight for weight, _point in samples)
        normalized = tuple(
            sum(weight * point[axis] for weight, point in samples) / total_weight
            for axis in range(3)
        )
        points[name] = (
            origin[0] + normalized[0] * height,
            origin[1] + normalized[1] * height,
            origin[2] + normalized[2] * height,
        )
    return points, [str(entry["case_id"]) for _distance, entry in selected]


def _solve_reference_proportional_joint_points(
    mesh: str,
    joint_names: Iterable[str],
    reference_count: int = 5,
    excluded_case_ids: Iterable[str] = (),
) -> Tuple[Dict[str, Vector3], List[str]]:
    mesh = _as_mesh_transform(mesh)
    vertex_count = int(cmds.polyEvaluate(mesh, vertex=True) or 0)
    face_count = int(cmds.polyEvaluate(mesh, face=True) or 0)
    excluded = {str(case_id) for case_id in excluded_case_ids}
    ranked_entries = _rank_reference_entries(mesh, require_detail=True)
    matching_entries = _reference_entries_matching_mesh_topology(
        mesh, [entry for _distance, entry in ranked_entries]
    )
    ranked = [
        (distance, entry)
        for distance, entry in ranked_entries
        if entry in matching_entries
        and str(entry.get("case_id") or "") not in excluded
    ]
    if not ranked:
        return {}, []
    selected = ranked[:max(1, int(reference_count))]
    bounds = get_mesh_bounds(mesh)
    origin = (bounds["center"].x, bounds["min"].y, bounds["center"].z)
    height = bounds["height"]
    result = {}
    for name in joint_names:
        samples = []
        for distance, entry in selected:
            point = (entry.get("detail_points") or {}).get(name)
            if point is None:
                continue
            weight = 1.0 / max(float(distance), 0.002) ** 2
            samples.append((weight, point))
        if not samples:
            continue
        total_weight = sum(weight for weight, _point in samples)
        normalized = tuple(
            sum(weight * float(point[axis]) for weight, point in samples)
            / total_weight
            for axis in range(3)
        )
        result[name] = (
            origin[0] + normalized[0] * height,
            origin[1] + normalized[1] * height,
            origin[2] + normalized[2] * height,
        )
    return result, [str(entry["case_id"]) for _distance, entry in selected]


def solve_reference_internal_head_points(
    mesh: str,
    reference_count: int = 5,
    excluded_case_ids: Iterable[str] = (),
) -> Tuple[Dict[str, Vector3], List[str]]:
    """Fit neck, skull, jaw, teeth, and tongue without surface extrapolation.

    These pivots sit inside the skull or oral cavity, where nearest-surface
    patches are frequently close to planar.  A local affine solve can then
    become ill-conditioned and throw the joint toward the face.  Blend the
    normalized authored pivots from the closest topology-compatible rigs
    instead; this keeps the centerline stable while retaining age/proportion
    differences from the reference corpus.
    """
    return _solve_reference_proportional_joint_points(
        mesh,
        INTERNAL_HEAD_REFERENCE_JOINTS,
        reference_count=reference_count,
        excluded_case_ids=excluded_case_ids,
    )


def solve_reference_toe_points(
    mesh: str,
    reference_count: int = 5,
    excluded_case_ids: Iterable[str] = (),
) -> Tuple[Dict[str, Vector3], List[str]]:
    """Fit toe bases at the authored ball pivots and tips inside the mesh end."""
    return _solve_reference_proportional_joint_points(
        mesh,
        REFERENCE_TOE_JOINTS,
        reference_count=reference_count,
        excluded_case_ids=excluded_case_ids,
    )


def solve_reference_corpus_points(
    mesh: str,
    template_path: str = DEFAULT_PLACEMENT_TEMPLATE,
    use_topology_reference: bool = False,
) -> Tuple[Dict[str, Vector3], Dict[str, float], List[str], str]:
    """Seed placement from the closest approved normalized character."""
    fallback, confidence = solve_studio_template_points(mesh, template_path=template_path)
    corpus = _load_reference_placement_corpus()
    topology_points, topology_references = (
        solve_topology_reference_points(mesh) if use_topology_reference else ({}, [])
    )
    seeded_names = []
    if topology_points:
        seeded_names = []
        for canonical_name, template_name in TEMPLATE_CORE_JOINTS.items():
            if template_name not in topology_points:
                continue
            fallback[canonical_name] = topology_points[template_name]
            confidence[canonical_name] = 0.99
            seeded_names.append(canonical_name)
    bounds = get_mesh_bounds(mesh)
    cache = _FIT_CACHE.get()
    evidence = {}
    if cache is not None:
        cache["profile_proposal"] = evidence
    try:
        learned_points = joint_placement_ml.predict_mesh(mesh, diagnostics=evidence)
    except Exception as exc:
        cmds.warning("[joint_placer] Learned mesh-profile proposal unavailable: {0}".format(exc))
        learned_points = {}
    if learned_points:
        topology_count = len(seeded_names)
        origin = (bounds["center"].x, bounds["min"].y, bounds["center"].z)
        height = max(bounds["height"], 1.0e-6)
        for name, template_name in TEMPLATE_CORE_JOINTS.items():
            normalized = learned_points.get(template_name)
            if normalized is None or name in seeded_names:
                continue
            fallback[name] = tuple(origin[i] + normalized[i] * height for i in range(3))
            confidence[name] = 0.96
            seeded_names.append(name)
        if len(seeded_names) > topology_count:
            evidence["seeded_roles"] = seeded_names[topology_count:]
            return fallback, confidence, seeded_names, "topology_and_ml" if topology_points else "learned_mesh_profile"
    if seeded_names:
        return fallback, confidence, seeded_names, topology_references[0] if topology_references else "topology"
    if not corpus:
        return fallback, confidence, [], ""

    width_ratio = bounds["width"] / max(bounds["height"], 1.0e-6)
    depth_ratio = bounds["depth"] / max(bounds["height"], 1.0e-6)
    vertex_count = int(cmds.polyEvaluate(_as_mesh_transform(mesh), vertex=True) or 0)

    def _distance(entry):
        return _reference_shape_distance(
            entry, width_ratio, depth_ratio, vertex_count
        )

    reference = min(corpus, key=_distance)
    origin = (bounds["center"].x, bounds["min"].y, bounds["center"].z)
    height = bounds["height"]
    seeded_names = []
    for name, normalized in reference["points"].items():
        fallback[name] = (
            origin[0] + normalized[0] * height,
            origin[1] + normalized[1] * height,
            origin[2] + normalized[2] * height,
        )
        confidence[name] = max(0.72, 0.94 - min(_distance(reference), 0.22))
        seeded_names.append(name)
    return fallback, confidence, seeded_names, str(reference["case_id"])
