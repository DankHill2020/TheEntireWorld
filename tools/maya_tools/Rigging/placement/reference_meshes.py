"""Find matching reference meshes and transfer joint positions by topology."""

from __future__ import annotations
import json
import math
from pathlib import Path
import re
from statistics import median
from typing import Dict, List, Optional, Tuple
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging import joint_placement_ml
from maya_tools.Rigging.joint_placement_topology import mesh_topology_fingerprint
from maya_tools.Rigging.vertex_correspondence import mesh_vertex_order
from tech_connector.game_engine.authoring.joint_placement import (
    _solve_linear_system_4x4,
    transfer_surface_landmark,
)

from .body_landmarks import (
    _sanitize_studio_template_core_points,
)
from .joint_mapping import (
    _FIT_CACHE,
)
from .mesh_sections import (
    _as_mesh_transform,
    get_mesh_bounds,
    _mesh_dag_path,
    _choose_interval,
    _cached_mesh_interior_query,
)
from .skeleton_layout import (
    Vector3,
    BUILD_ORDER,
    TEMPLATE_CORE_JOINTS,
    INTERNAL_HEAD_REFERENCE_JOINTS,
)


def _mesh_topology_for_current_fit(mesh):
    cache = _FIT_CACHE.get()
    if cache is None:
        return mesh_topology_fingerprint(mesh)
    key = ("fingerprint", mesh)
    if key not in cache:
        cache[key] = mesh_topology_fingerprint(mesh)
    return cache[key]


def _reference_order(mesh):
    """Resolve reference indices separately from the raw mesh/skin identity."""
    cache = _FIT_CACHE.get()
    key = ("reference_order", mesh)
    if cache is not None and key in cache:
        return cache[key]
    actual = _mesh_topology_for_current_fit(mesh)
    signatures = (entry["topology"] for entry in _load_reference_placement_corpus())
    candidates = [s["connectivity_sha256"] for s in signatures
                  if s.get("connectivity_sha256") and s.get("vertex_count") == actual["vertex_count"]
                  and s.get("face_count") == actual["face_count"]]
    result = mesh_vertex_order(mesh, actual, candidates)
    if cache is not None:
        cache[key] = result
    return result


def _reference_vertices(mesh, required_ids, order):
    """Read evaluated world positions keyed by verified atlas vertex IDs."""
    points = om.MFnMesh(_mesh_dag_path(mesh)).getPoints(om.MSpace.kWorld)
    result = {}
    for index in required_ids:
        if 0 <= index < len(points):
            point = points[order[index] if order is not None else index]
            result[index] = (float(point.x), float(point.y), float(point.z))
    return result


def _load_reference_placement_corpus(*, training=False) -> List[Dict[str, object]]:
    module_root = Path(__file__).resolve().parent.parent
    # Verification baselines are independent answers, never fitting inputs.
    corpus_root = module_root / "joint_placement_reference_atlas"
    cache = _FIT_CACHE.get()
    key = "approved_training_surfaces" if training else "corpus"
    cached = cache.get(key) if cache is not None else None
    if cached is not None:
        return list(cached)
    inverse_template_names = {value: key for key, value in TEMPLATE_CORE_JOINTS.items()}
    entries = []
    if not corpus_root.is_dir():
        return []
    if training:
        # Keep the training registry out of cross-character donor ranking.
        # Only verified matches can supply authored positions.
        registry = corpus_root / "training_registry.json"
        if not registry.is_file():
            return []
        contents = json.loads(registry.read_text(encoding="utf-8"))
        records = {row["case_id"]: row for row in contents.get("cases", [])
                   if joint_placement_ml.approved_reference(row) and row.get("status") == "approved"}
        sources = [corpus_root / "training_examples" / (name + ".json") for name in sorted(records)]
    else:
        manifest = corpus_root / "manifest.json"
        records = {}
        if manifest.exists():
            contents = json.loads(manifest.read_text(encoding="utf-8"))
            records = {row["case_id"]: row for row in contents["captured"]}
        sources = sorted(corpus_root.glob("*.json"))
    for source in sources:
        if source.name == "manifest.json" or source.stem.startswith(("trained_profile_model", "training_")):
            continue
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            cmds.warning(f"Skipping unreadable placement reference {source}: {exc}")
            continue
        if not isinstance(data, dict) or data.get("case_id") != source.stem:
            continue
        record = records.get(source.stem)
        if not joint_placement_ml.approved_reference(data, record):
            continue
        skeleton = data.get("skeleton") or {}
        if not isinstance(skeleton, dict):
            continue
        detail_points = {
            name: tuple(float(value) for value in point)
            for name, point in (skeleton.get("points") or {}).items()
            if joint_placement_ml.finite_point(point)
        }
        joint_axes = {}
        for name, axis_data in (skeleton.get("axes") or {}).items():
            if not isinstance(axis_data, dict):
                continue
            parsed = {
                axis: tuple(float(value) for value in vector)
                for axis, vector in axis_data.items()
                if axis in {"x", "y", "z"}
                and joint_placement_ml.finite_point(vector)
            }
            if parsed:
                joint_axes[name] = parsed
        normalized = dict(skeleton.get("anchors") or {})
        for template_name, canonical_name in inverse_template_names.items():
            if template_name in detail_points and canonical_name not in normalized:
                normalized[canonical_name] = detail_points[template_name]
        for target_name, point in (skeleton.get("mapped_joints") or {}).items():
            canonical_name = inverse_template_names.get(target_name)
            if canonical_name and canonical_name not in normalized:
                normalized[canonical_name] = point
        normalized = {
            name: tuple(float(value) for value in point)
            for name, point in normalized.items()
            if name in BUILD_ORDER and joint_placement_ml.finite_point(point)
        }
        # Approved files can predate template-data repairs.  Apply the
        # same deterministic sanitation used by the live template so a
        # malformed zero-length landmark is never reintroduced as a
        # corpus seed.
        normalized = _sanitize_studio_template_core_points(normalized)
        if len(normalized) < 15:
            continue
        mesh_data = data.get("mesh") or {}
        topology = data.get("topology") or {}
        if not all(joint_placement_ml.finite_point(v) for v in (topology.get("vertices") or {}).values()):
            cmds.warning(f"Invalid vertex samples in {source}. Skipping topology transfer.")
            topology = {}
        entries.append({
            "selection_priority": int((record or {}).get("selection_priority", 0)),
            "case_id": data.get("case_id") or source.stem,
            "source_scene": data.get("source_scene") or "",
            "width_over_height": float(mesh_data.get("width_over_height") or 0.0),
            "depth_over_height": float(mesh_data.get("depth_over_height") or 0.0),
            "vertex_count": int(mesh_data.get("vertex_count") or 0),
            "points": normalized,
            "detail_points": detail_points,
            "joint_axes": joint_axes,
            "topology": topology,
        })
    # A revised capture may live under another source path. Identical indexed
    # samples represent a single input mesh, so keep only its preferred labels.
    unique = []
    samples = {}
    for entry in sorted(entries, key=lambda row: -row["selection_priority"]):
        topology = entry["topology"]
        vertices = topology.get("vertices")
        fingerprint = topology.get("connectivity_sha256")
        if fingerprint and vertices:
            group = samples.setdefault((fingerprint, len(vertices)), [])
            if vertices in group:
                continue
            group.append(vertices)
        unique.append(entry)
    if cache is not None:
        cache[key] = list(unique)
    return unique


def _reference_shape_distance(
    entry: Dict[str, object],
    width_ratio: float,
    depth_ratio: float,
    vertex_count: int,
) -> float:
    shape_distance = abs(float(entry["width_over_height"]) - width_ratio)
    shape_distance += abs(float(entry["depth_over_height"]) - depth_ratio) * 1.5
    if vertex_count and entry["vertex_count"]:
        shape_distance += abs(
            math.log(float(vertex_count) / float(entry["vertex_count"]))
        ) * 0.01
    return shape_distance


def _rank_reference_entries(
    mesh: str,
    require_detail: bool = False,
) -> List[Tuple[float, Dict[str, object]]]:
    bounds = get_mesh_bounds(mesh)
    height = max(bounds["height"], 1.0e-6)
    width_ratio = bounds["width"] / height
    depth_ratio = bounds["depth"] / height
    vertex_count = int(cmds.polyEvaluate(_as_mesh_transform(mesh), vertex=True) or 0)
    entries = [
        entry for entry in _load_reference_placement_corpus()
        if not require_detail or entry.get("detail_points")
    ]
    return sorted(
        (
            (
                _reference_shape_distance(
                    entry, width_ratio, depth_ratio, vertex_count
                ),
                entry,
            )
            for entry in entries
        ),
        key=lambda item: (item[0], -item[1]["selection_priority"], item[1]["case_id"]),
    )


def _affine_transfer_point(
    source_points: List[Vector3],
    target_points: List[Vector3],
    source_point: Vector3,
) -> Optional[Vector3]:
    if len(source_points) != len(target_points) or len(source_points) < 4:
        return None
    normal = [[0.0] * 4 for _index in range(4)]
    right = [[0.0] * 4 for _axis in range(3)]
    for source, target in zip(source_points, target_points):
        row = (source[0], source[1], source[2], 1.0)
        for i in range(4):
            for j in range(4):
                normal[i][j] += row[i] * row[j]
            for axis in range(3):
                right[axis][i] += row[i] * target[axis]
    for index in range(3):
        normal[index][index] += 1.0e-9
    coefficients = [
        _solve_linear_system_4x4(normal, right[axis]) for axis in range(3)
    ]
    if any(values is None for values in coefficients):
        return None
    row = (source_point[0], source_point[1], source_point[2], 1.0)
    return tuple(
        sum(coefficients[axis][index] * row[index] for index in range(4))
        for axis in range(3)
    )


def _topology_reference_matches_mesh(
    mesh: str,
    entry: Dict[str, object],
    signature: Optional[Dict[str, object]] = None,
    order=None,
) -> bool:
    """Accept an exact topology or a proven index-compatible tiny extension.

    Production character variants occasionally add a couple of vertices and
    split a few polygons without renumbering the shared body vertices.  A
    connectivity hash correctly differs in that case, but rejecting the
    approved John/Danni landmark transfer throws away thousands of still-valid
    vertex correspondences.  Counts alone are not sufficient: the normalized
    positions of the stored reference samples must also agree with the target
    at the same indices.
    """
    mesh = _as_mesh_transform(mesh)
    signature = signature or _mesh_topology_for_current_fit(mesh)
    topology = entry.get("topology") or {}
    reference_vertices = int(topology.get("vertex_count") or 0)
    reference_faces = int(topology.get("face_count") or 0)
    target_vertices = int(signature.get("vertex_count") or 0)
    target_faces = int(signature.get("face_count") or 0)
    if (
        topology.get("connectivity_sha256")
        and topology.get("connectivity_sha256")
        == signature.get("connectivity_sha256")
        and reference_vertices == target_vertices
        and reference_faces == target_faces
    ):
        return True

    # Only tolerate a very small append/split edit. Target meshes with fewer
    # vertices cannot preserve every stored reference index.
    # A recovered permutation is certified for the exact graph only. The
    # append/split path below assumes the original, unchanged index prefix.
    if (order is not None or not signature.get("connectivity_sha256")
            or not reference_vertices or not reference_faces):
        return False
    if target_vertices == reference_vertices and target_faces == reference_faces:
        # A different graph with identical counts is not an append/split edit.
        return False
    if target_vertices < reference_vertices or target_faces < reference_faces:
        return False
    if target_vertices - reference_vertices > max(8, int(reference_vertices * 0.0005)):
        return False
    if target_faces - reference_faces > max(16, int(reference_faces * 0.001)):
        return False

    source_vertices = topology.get("vertices") or {}
    if len(source_vertices) < 128:
        return False
    target_points = om.MFnMesh(_mesh_dag_path(mesh)).getPoints(om.MSpace.kWorld)
    bounds = get_mesh_bounds(mesh)
    height = max(float(bounds["height"]), 1.0e-8)
    origin = (
        float(bounds["center"].x),
        float(bounds["min"].y),
        float(bounds["center"].z),
    )
    distances = []
    for index_text, source in source_vertices.items():
        index = int(index_text)
        if not 0 <= index < len(target_points):
            return False
        point = target_points[index]
        normalized = (
            (float(point.x) - origin[0]) / height,
            (float(point.y) - origin[1]) / height,
            (float(point.z) - origin[2]) / height,
        )
        distances.append(math.sqrt(sum(
            (float(source[axis]) - normalized[axis]) ** 2
            for axis in range(3)
        )))
    distances.sort()
    mean_distance = sum(distances) / float(len(distances))
    percentile_95 = distances[min(len(distances) - 1, int(len(distances) * 0.95))]
    return (
        mean_distance <= 0.035
        and percentile_95 <= 0.075
        and distances[-1] <= 0.12
    )


PELVIC_TOPOLOGY_JOINTS = ("pelvis", "hipswing", "l_thigh", "r_thigh", "spine1")


def _transfer_pelvic_reference(reference, target_vertices, origin, height):
    """Fit one coherent pelvic region using centered, regularized correspondence."""
    topology = reference.get("topology") or {}
    vertices = topology.get("vertices") or {}
    labels = reference.get("detail_points") or {}
    if not all(name in labels for name in PELVIC_TOPOLOGY_JOINTS):
        return None
    ids = sorted({int(i) for name in PELVIC_TOPOLOGY_JOINTS
                  for i in (topology.get("joint_vertices") or {}).get(name, [])
                  if str(i) in vertices and int(i) in target_vertices})
    if len(ids) < 12:
        return None
    a = [tuple(vertices[str(i)]) for i in ids]
    b = [tuple((target_vertices[i][k]-origin[k])/height for k in range(3)) for i in ids]
    n = len(a)
    ca = [sum(p[k] for p in a)/n for k in range(3)]
    cb = [sum(p[k] for p in b)/n for k in range(3)]
    scale = max(math.sqrt(sum(math.dist(p, ca)**2 for p in a)/n), 1e-6)
    aa = [tuple((p[k]-ca[k])/scale for k in range(3)) for p in a]
    bb = [tuple((p[k]-cb[k])/scale for k in range(3)) for p in b]
    # Shrink poorly observed directions toward identity rather than extrapolate.
    ridge = n * 0.015
    matrix = [[sum(p[i]*p[j] for p in aa) + (ridge if i == j else 0.0)
               for j in range(3)] + [0.0] for i in range(3)] + [[0.,0.,0.,1.]]
    coeff = [_solve_linear_system_4x4(matrix, [sum(p[i]*q[k] for p,q in zip(aa,bb))
              + (ridge if i == k else 0.0) for i in range(3)] + [0.0]) for k in range(3)]
    if any(c is None for c in coeff):
        return None
    def mapped(p):
        return tuple(cb[k] + sum(coeff[k][i]*(p[i]-ca[i]) for i in range(3)) for k in range(3))
    error = math.sqrt(sum(math.dist(mapped(p),q)**2 for p,q in zip(a,b))/n)
    shape_distance = math.sqrt(sum(math.dist(p,q)**2 for p,q in zip(a,b))/n)
    result = {name: tuple(origin[k]+height*v for k,v in enumerate(mapped(labels[name])))
              for name in PELVIC_TOPOLOGY_JOINTS}
    if not all(math.isfinite(v) for p in result.values() for v in p):
        return None
    if error > scale * 0.20 or result["spine1"][1] <= result["pelvis"][1]:
        return None
    if not result["r_thigh"][0] < result["pelvis"][0] < result["l_thigh"][0]:
        return None
    return shape_distance + error, result


def _local_axis_offset(indices, source, targets, origin, height, axis):
    """Transfer only a coherent translation, never extrapolate through the torso."""
    if len(indices) < 12:
        return 0.0
    shifts = sorted(targets[i][axis] - origin[axis] - height * source[str(i)][axis]
                    for i in indices)
    delta = median(shifts)
    # Discard noisy, contradictory or extreme motion in the local patch.
    tail = len(shifts) // 10
    spread = shifts[-tail - 1] - shifts[tail]
    if (abs(delta) > height * 0.04 or spread > height * 0.01
            or abs(delta) <= max(spread, height * 0.001)):
        return 0.0
    return delta


def _patch_frame(points):
    """Centroid and unoriented normal of a small, approximately planar patch."""
    center = sum(points, om.MVector()) / len(points)
    offsets = [p - center for p in points]
    rows = [om.MVector(*(sum(p[i] * p[j] for p in offsets) for j in range(3)))
            for i in range(3)]
    # The largest cofactor of the covariance gives a stable normal even for
    # a planar (rank two) patch. Reject narrow strips and curved samples.
    normal = max((rows[i - 1] ^ rows[i] for i in range(3)), key=lambda v: v.length())
    trace = sum(rows[i][i] for i in range(3))
    if trace <= 0 or normal.length() < 0.03 * trace ** 2:
        return None
    normal.normalize()
    if sum((p * normal) ** 2 for p in offsets) > 0.05 * trace:
        return None
    return center, normal


def _arm_was_raised(labels, fitted, side):
    upper, elbow, wrist = (side + "_" + role for role in ("upperarm", "lowerarm", "hand"))
    if upper not in labels or elbow not in labels or elbow not in fitted or wrist not in fitted:
        return False
    arm = om.MVector(*labels[elbow]) - om.MVector(*labels[upper])
    forearm = om.MVector(*fitted[wrist]) - om.MVector(*fitted[elbow])
    sign = 1.0 if side == "l" else -1.0
    return (sign * arm.x > 0 and -arm.y >= abs(arm.x) * math.tan(math.radians(20))
            and sign * forearm.x > 0 and abs(forearm.y) <= abs(forearm.x) * 0.15)


def _raised_arm_pivot(reference, target_vertices, height, side, fitted, query):
    """Transport a deltoid inset when a lowered reference arm is now horizontal.

    Clavicle and upper arm move differently as the arm rises. Extrapolating
    through their combined patch can put the pivot inside the rib cage.
    """
    upper, elbow = side + "_upperarm", side + "_lowerarm"
    labels = reference["detail_points"]
    if not _arm_was_raised(labels, fitted, side):
        return None
    sign = 1.0 if side == "l" else -1.0
    topology = reference["topology"]
    vertices = topology["vertices"]
    ids = sorted({int(i) for i in topology["joint_vertices"].get(upper, ())
                  if str(i) in vertices and int(i) in target_vertices})
    if len(ids) < 12:
        return None
    source = _patch_frame([om.MVector(*vertices[str(i)]) for i in ids])
    target = _patch_frame([om.MVector(*target_vertices[i]) for i in ids])
    if source is None or target is None:
        return None
    offset = om.MVector(*labels[upper]) - source[0]
    normal = source[1] if offset * source[1] > 0 else -source[1]
    inward = target[1] if normal * target[1] > 0 else -target[1]
    if (offset.normal() * normal < 0.95 or normal * inward > math.cos(math.radians(30))
            or inward.y > -0.85):
        return None
    pivot = target[0] + inward * (offset.length() * height)
    if not sign * fitted[side + "_clavicle"][0] < sign * pivot.x < sign * fitted[elbow][0]:
        return None
    centered, radius, ok = query.recenter_axis(tuple(pivot), "z")
    if (ok and 0.0 < radius <= 0.075 * height and abs(centered[2] - pivot.z) < radius
            and query.point_inside(centered)):
        return centered
    return None


def _horizontal_arm(points, side):
    """Return true only for a supported, extended T-pose arm."""
    names = [side + "_" + role for role in ("upperarm", "lowerarm", "hand")]
    if not all(name in points for name in names):
        return False
    sign = 1.0 if side == "l" else -1.0
    for first, second in zip(names, names[1:]):
        a, b = points[first], points[second]
        run = sign * (b[0] - a[0])
        if run <= 0 or math.hypot(b[1] - a[1], b[2] - a[2]) > 0.2 * run:
            return False
    return True


def _raised_neck_targets(points, query):
    """Use the shoulder plane when an A-pose reference is lifted into a T."""
    if not all(_horizontal_arm(points, side) for side in ("l", "r")):
        return {}
    if not all(k in points for k in ("spine1", "spine3", "spine5", "spine5_Tip", "neck1", "head1")):
        return {}
    left, right = points["l_upperarm"], points["r_upperarm"]
    shoulder_y = (left[1] + right[1]) * 0.5
    shoulder_z = (left[2] + right[2]) * 0.5
    head = points["head1"]
    span = head[1] - shoulder_y
    height = query.bounds["height"]
    if (not 0.04 * height < span < 0.16 * height
            or math.hypot(left[1] - right[1], left[2] - right[2]) > 0.15 * span):
        return {}
    # Median height in horizontal-arm studio captures is 0.226 of the
    # shoulder-to-skull span. The cervical base lies in the shoulder plane.
    x = float(query.bounds["center"].x)
    neck = (x, shoulder_y + 0.225 * span, shoulder_z)
    interval = next(((a, b) for a, b in query.axis_intervals(neck, "z")
                     if a < shoulder_z < b), None)
    if not interval or min(shoulder_z - interval[0], interval[1] - shoulder_z) < 0.15 * (interval[1] - interval[0]):
        return {}
    # Preserve the fitted thoracic line. The top of the spine and base of
    # the neck have different rotations and can have different depths.
    base = points["spine1"]
    top_y = neck[1] - 0.01 * span
    if not base[1] < points["spine3"][1] < points["spine5"][1] < top_y:
        return {}
    chain = {"neck1": neck, "neck2": tuple((a + b) * 0.5 for a, b in zip(neck, head))}
    for role in ("spine3", "spine5", "spine5_Tip"):
        y = top_y if role == "spine5_Tip" else points[role][1]
        chain[role] = (x, y, base[2])
    return chain if all(query.point_inside(p) for p in chain.values()) else {}


def _wrist_section(query, hand, palm):
    """Find a compact cross-section near the wrist without moving the joint."""
    sections = []
    for step in range(-12, 5):
        point = tuple(hand + (palm - hand) * (step / 40.0))
        for _ in range(2):
            point, ry, ok_y = query.recenter_axis(point, "y")
            point, rz, ok_z = query.recenter_axis(point, "z")
            if not (ok_y and ok_z):
                break
        else:
            if min(ry, rz) > query.tolerance and query.point_inside(point):
                sections.append((ry * rz, point, ry, rz, step))
    if not sections:
        return None
    minimum = min(s[0] for s in sections)
    # The wrist is often a broad shallow minimum. Start the palm at the
    # proximal end of that band rather than jumping between near-equal rays.
    best = next(s for s in sections if s[0] <= minimum * 1.001)
    if best[-1] in (-12, 4):
        return None
    return om.MVector(*best[1]), best[2], best[3]


def _raised_thumb_targets(points, side, query):
    """Re-seat a displaced thumb base at the wrist and retain distal reach."""
    prefix = side + "_"
    names = [prefix + "thumb_%02d" % i for i in range(1, 5)]
    knuckles = [prefix + digit + "_02" for digit in ("index", "middle", "ring", "pinky")]
    if not _horizontal_arm(points, side) or not all(k in points for k in names + knuckles):
        return {}
    hand = om.MVector(*points[prefix + "hand"])
    row = [om.MVector(*points[k]) for k in knuckles]
    palm = sum(row, om.MVector()) / len(row)
    across = row[0] - row[-1]
    sign = 1 if side == "l" else -1
    if (sign * (palm.x - hand.x) <= 0 or abs(across.z) < 0.9 * across.length()
            or abs(palm.y - hand.y) > 0.2 * abs(palm.x - hand.x)):
        return {}
    root, mcp, ip, tip = (om.MVector(*points[k]) for k in names)
    section = _wrist_section(query, hand, palm)
    if section is None:
        return {}
    wrist, ry, rz = section
    proximal, middle = (mcp - root).length(), (ip - mcp).length()
    if (min(proximal, middle) <= query.tolerance or (root - wrist).length() <= proximal * 4 / 3
            or not 0.5 * across.length() < 2 * rz < 1.6 * across.length()):
        return {}
    # Studio palm-space proportions put the root about one sixth of the
    # way to the MCP row, a quarter section below and on the index side.
    target = wrist + om.MVector((palm.x - wrist.x) / 6, -0.5 * ry, math.copysign(rz, across.z))
    # Keep the base slightly inside the thumb-facing wall of the wrist.
    # If the new lateral position has no local section, keep the transfer.
    interval = next(((lo, hi) for lo, hi in query.axis_intervals(tuple(target), "z")
                     if lo < wrist.z < hi), None)
    if not interval:
        return {}
    edge = interval[1] if across.z > 0 else interval[0]
    if abs(edge - wrist.z) < 0.75 * rz:
        return {}
    target.z = wrist.z + math.copysign(min(rz, abs(edge - wrist.z) - 0.2 * rz), across.z)
    # Taper displacement by arc length to zero at the distal hinge.
    second = mcp + (target - root) * (middle / (proximal + middle))
    if ((target - wrist).length() >= (root - wrist).length()
            or (second - target) * (ip - second) <= 0 or (ip - second) * (tip - ip) <= 0):
        return {}
    changes = {names[0]: tuple(target), names[1]: tuple(second)}
    return changes if all(query.point_inside(p) for p in changes.values()) else {}


def _transfer_digit_reference(reference, target_vertices, origin, height, names, validate_digit=True):
    """Fit a complete digit with centered, regularized vertex correspondence."""
    topology = reference.get("topology") or {}
    vertices = topology.get("vertices") or {}
    labels = reference.get("detail_points") or {}
    if not all(name in labels for name in names):
        return None
    ids = sorted({int(i) for name in names
                  for i in (topology.get("joint_vertices") or {}).get(name, [])
                  if str(i) in vertices and int(i) in target_vertices})
    if len(ids) < 12:
        return None
    a = [tuple(vertices[str(i)]) for i in ids]
    b = [tuple((target_vertices[i][k]-origin[k])/height for k in range(3)) for i in ids]
    n = len(a)
    ca = [sum(p[k] for p in a)/n for k in range(3)]
    cb = [sum(p[k] for p in b)/n for k in range(3)]
    scale = max(math.sqrt(sum(math.dist(p, ca)**2 for p in a)/n), 1e-6)
    aa = [tuple((p[k]-ca[k])/scale for k in range(3)) for p in a]
    bb = [tuple((p[k]-cb[k])/scale for k in range(3)) for p in b]
    # Shrink poorly observed directions toward identity rather than extrapolate.
    ridge = n * 0.015
    matrix = [[sum(p[i]*p[j] for p in aa) + (ridge if i == j else 0.0)
               for j in range(3)] + [0.0] for i in range(3)] + [[0.,0.,0.,1.]]
    coeff = [_solve_linear_system_4x4(matrix, [sum(p[i]*q[k] for p,q in zip(aa,bb))
              + (ridge if i == k else 0.0) for i in range(3)] + [0.0]) for k in range(3)]
    if any(c is None for c in coeff):
        return None
    def mapped(p):
        return tuple(cb[k] + sum(coeff[k][i]*(p[i]-ca[i]) for i in range(3)) for k in range(3))
    error = math.sqrt(sum(math.dist(mapped(p),q)**2 for p,q in zip(a,b))/n)
    shape_distance = math.sqrt(sum(math.dist(p,q)**2 for p,q in zip(a,b))/n)
    result = {name: tuple(origin[k]+height*v for k,v in enumerate(mapped(labels[name])))
              for name in names}
    if not all(math.isfinite(v) for p in result.values() for v in p):
        return None
    if error > scale * 0.20:
        return None
    if not validate_digit:
        return shape_distance + error, result
    # Reject collapsed or reversed segments relative to the mapped digit axis.
    axis = om.MVector(*result[names[-1]]) - om.MVector(*result[names[1]])
    if axis.length() <= 1e-6:
        return None
    for first, second in zip(names[1:], names[2:]):
        if (om.MVector(*result[second]) - om.MVector(*result[first])) * axis <= 0:
            return None
    return shape_distance + error, result


_FACE_SURFACE_ROLE = re.compile(
    r"^[lr]_(?:under_?eye(?:_?\d+)?|(?:inner_|upper_|lower_)?cheek(?:_smile)?|"
    r"temple|nasolabial|brow(?:[1-5]|_end))$", re.IGNORECASE,
)


_BROW_ROLE = re.compile(r"[lr]_brow(?:[1-5]|_end)")


def _ordered_brows(points):
    """Accept complete medial-to-lateral rows only."""
    arcs = {}
    for side, sign in (("l", 1), ("r", -1)):
        names = [f"{side}_brow{i}" for i in range(1, 6)]
        if side + "_brow_end" in points:
            names.append(side + "_brow_end")
        if (all(name in points for name in names)
                and all(sign * (points[b][0] - points[a][0]) > 0
                        for a, b in zip(names, names[1:]))):
            arcs.update({name: points[name] for name in names})
    return arcs


def _matching_brow_patch(mesh):
    """Recognize a captured forehead despite changes to the limb pose.

    Require verified vertex correspondence and a single translation and
    uniform scale across both brows. A similar graph or proportions alone
    must never select another character's approved pivots.
    """
    signature, order = _reference_order(mesh)
    matches = []
    for entry in _load_reference_placement_corpus(training=True):
        topology = entry["topology"]
        if not signature.get("connectivity_sha256") or any(
                signature.get(k) != topology.get(k)
                for k in ("connectivity_sha256", "vertex_count", "face_count")):
            continue
        labels = _ordered_brows(entry["detail_points"])
        if len(labels) < 10:
            continue
        vertices = topology.get("vertices", {})
        patches = topology.get("joint_vertices", {})
        ids = {name: {int(i) for i in patches.get(name, ()) if str(i) in vertices}
               for name in labels}
        indices = set().union(*ids.values())
        if len(indices) < 64 or min(map(len, ids.values())) < 8:
            continue
        current = _reference_vertices(mesh, indices, order)
        if current.keys() != indices:
            continue
        source = {i: vertices[str(i)] for i in indices}
        # Opposite outer thirds provide a stable scale even with some
        # animated or locally edited vertices near the eyelids.
        ranked = sorted(indices, key=lambda i: (source[i][0], i))
        scales = [(current[b][0] - current[a][0]) / (source[b][0] - source[a][0])
                  for a, b in zip(ranked[:len(ranked) // 3], reversed(ranked))
                  if source[b][0] - source[a][0] > 1.e-6]
        if not scales or median(scales) <= 0:
            continue
        scale = median(scales)
        origin = [median(current[i][k] - scale * source[i][k] for i in indices)
                  for k in range(3)]

        def world(p):
            return tuple(origin[k] + scale * p[k] for k in range(3))

        errors = {i: math.dist(world(source[i]), current[i]) / scale for i in indices}
        if (max(errors.values()) > .002 or
                any(sum(errors[i] <= 1.e-6 for i in patch) < .6 * len(patch)
                    for patch in ids.values())):
            continue
        matches.append((entry["case_id"], {n: world(p) for n, p in labels.items()}))
    if len(matches) == 1:
        return matches[0]
    return None


def _face_triangles(mesh_fn, references, order=None):
    """Index only triangles incident on a stored facial patch, once per mesh."""
    region = {int(index) for _, reference in references
              for role, indices in ((reference.get("topology") or {}).get("joint_vertices") or {}).items()
              if _FACE_SURFACE_ROLE.fullmatch(role) for index in indices}
    if not region:
        return {}
    _, indices = mesh_fn.getTriangles()
    if order is not None:
        inverse = {live: atlas for atlas, live in enumerate(order)}
        indices = [inverse[i] for i in indices]
    by_vertex = {}
    for a, b, c in zip(*[iter(indices)] * 3):
        if a in region and b in region and c in region:
            by_vertex.setdefault(a, []).append((a, b, c))
    return by_vertex


def _fit_crown_to_surface(mesh, result, mesh_height):
    # A transferred terminal can overshoot a shorter local skull. Keep its
    # depth and use the superior intersection of the segment containing Head1.
    tip, head = result.get("head1_Tip"), result.get("head1")
    if tip and head:
        query = _cached_mesh_interior_query(mesh)
        if not query.point_inside(tip):
            for low, high in query.axis_intervals(tip, "y"):
                if low <= head[1] < high <= tip[1] and tip[1] - high <= mesh_height * 0.01:
                    candidate = (tip[0], high - max(query.tolerance * 20, mesh_height * 0.001), tip[2])
                    if candidate[1] > head[1] and query.point_inside(candidate):
                        result["head1_Tip"] = candidate
                    break


def _surface_reference_points(mesh):
    """Recognize an almost unchanged surface after a reindex or remesh.

    Compare normalized reference samples to triangles in world units. A label
    may follow a small local surface displacement, never a target vertex ID.
    Sparse, partial and dissimilar surfaces abstain and use the profile fit.
    """
    bounds = get_mesh_bounds(mesh)
    height = float(bounds["height"])
    if height <= 1.0e-8:
        return {}, [], {}
    origin = (bounds["center"].x, bounds["min"].y, bounds["center"].z)
    entries = _rank_reference_entries(mesh, require_detail=True)
    candidates = [entry for _, entry in entries
                  if abs(entry["width_over_height"] - bounds["width"] / height) <= 0.02
                  and abs(entry["depth_over_height"] - bounds["depth"] / height) <= 0.02]
    # A training capture can provide a newer approved pose than the studio
    # reference. Require the same proportions and every sample on the body,
    # independent of vertex correspondence, before trusting its core labels.
    exact_limit = 1.0e-6
    training = [entry for entry in _load_reference_placement_corpus(training=True)
                if abs(entry["width_over_height"] - bounds["width"] / height) <= exact_limit
                and abs(entry["depth_over_height"] - bounds["depth"] / height) <= exact_limit]
    if not candidates and not training:
        return {}, [], {}
    # One visible surface is required. The intersector works in object space.
    dag = _mesh_dag_path(mesh)
    world = dag.inclusiveMatrix()
    inverse = dag.inclusiveMatrixInverse()
    surface = om.MMeshIntersector()
    surface.create(dag.node())

    def target(point):
        return tuple(origin[i] + float(point[i]) * height for i in range(3))

    best = None
    for index, entry in enumerate(candidates + training):
        from_training = index >= len(candidates)
        topology = entry["topology"]
        samples = topology.get("vertices") or {}
        if len(samples) < 128:
            continue
        # Require support across both sides, the feet and the head. A dense
        # capture of a single region cannot vouch for the entire skeleton.
        if (min(v[1] for v in samples.values()) > 0.1
                or max(v[1] for v in samples.values()) < 0.9
                or min(v[0] for v in samples.values()) > -0.15
                or max(v[0] for v in samples.values()) < 0.15):
            continue
        offsets = {}
        errors = []
        for key, point in samples.items():
            seed = om.MPoint(*target(point))
            hit = om.MPoint(surface.getClosestPoint(seed * inverse).point) * world
            delta = hit - seed
            offsets[key] = tuple(delta)
            errors.append(delta.length() / height)
        # At 180 cm the median must be within 1.8 mm, the 95th percentile
        # within 3.6 mm. Reject isolated gross mismatches as well.
        errors.sort()
        p50, p95 = errors[len(errors) // 2], errors[int(0.95 * len(errors))]
        if not (p50 <= 0.001 and p95 <= 0.002 and errors[-1] <= 0.005):
            continue
        if from_training and errors[-1] > exact_limit:
            continue
        # An exact studio capture takes priority over a duplicate training row.
        score = (errors[-1] > exact_limit, from_training, p95, p50, -entry["selection_priority"])
        if best is None or score < best[0]:
            best = (score, entry, offsets, errors[-1])
    if best is None:
        return {}, [], {}

    (approximate, from_training, p95, p50, _), entry, offsets, worst = best
    patches = entry["topology"].get("joint_vertices") or {}
    points, brows = {}, {}
    for name, label in entry["detail_points"].items():
        if _FACE_SURFACE_ROLE.fullmatch(name):
            # An exact surface can recover the approved brow arc even after
            # renumbering. Never extrapolate its pivots to a near match.
            if not approximate and _BROW_ROLE.fullmatch(name):
                if len({str(i) for i in patches.get(name, ()) if str(i) in offsets}) >= 4:
                    brows[name] = target(label)
            continue
        nearby = [offsets[str(i)] for i in patches.get(name, ()) if str(i) in offsets]
        if len(nearby) < 4:
            continue
        position = target(label)
        points["neck1" if name == "neck" else name] = tuple(
            position[i] + median(d[i] for d in nearby) for i in range(3)
        )
    required = set(TEMPLATE_CORE_JOINTS.values()) - {"origin"}
    if not required.issubset(points):
        return {}, [], {}
    _fit_crown_to_surface(mesh, points, height)
    points["origin"] = (points["pelvis"][0], origin[1], points["pelvis"][2])
    support = {
        "method": "surface", "sample_count": len(offsets),
        "exact_samples": not approximate,
        "source": "approved_training" if from_training else "studio",
        "median_over_height": p50, "p95_over_height": p95, "max_over_height": worst,
    }
    arcs = _ordered_brows(brows)
    if arcs:
        support["approved_brows"] = arcs
    return points, [entry["case_id"]], support


def _supported_thumb_chain(points, side, query):
    """Accept a captured thumb as one chain, never mix poses at a hinge."""
    names = tuple(f"{side}_thumb_{i:02d}" for i in range(1, 5))
    if not all(k in points and all(math.isfinite(v) for v in points[k]) for k in names):
        return ()
    root, mcp, ip, tip = (om.MVector(*points[k]) for k in names)
    sign = 1 if side == "l" else -1
    if (sign * (tip.x - root.x) <= query.tolerance or (mcp - root) * (ip - mcp) <= 0
            or (ip - mcp) * (tip - ip) <= 0):
        return ()
    return names if all(query.point_inside(points[k]) for k in names) else ()


def _skull_from_ear_bases(source, points, query):
    """Reject a displaced internal pivot using the two transferred ear attachments."""
    def frame(labels):
        left, right = labels.get("l_ear_base"), labels.get("r_ear_base")
        head = labels.get("head1")
        if not all(joint_placement_ml.finite_point(p) for p in (left, right, head)):
            return None
        half = (left[0] - right[0]) * .5
        if (half <= 0 or abs((left[0] + right[0]) * .5 - head[0]) > .25 * half
                or math.hypot(left[1] - right[1], left[2] - right[2]) > .5 * half):
            return None
        return half, (left[1] + right[1]) * .5, (left[2] + right[2]) * .5

    donor, target = frame(source), frame(points)
    neck = points.get("neck1")
    if not donor or not target or not joint_placement_ml.finite_point(neck):
        return {}
    half, y, z = target
    head = points["head1"]
    # A nearest-surface patch for head1 can actually be on the mouth.
    # Approved skull bases sit within a quarter of the full ear span
    # behind the ears. Allow a margin before overriding the transfer.
    if z - head[2] <= .65 * half:
        return {}
    scale = half / donor[0]
    candidate = (head[0], y + (source["head1"][1] - donor[1]) * scale,
                 z + (source["head1"][2] - donor[2]) * scale)
    # Match the neck section used by the final spine pass, including in
    # previews and selected-joint fits which do not run that pass.
    depth = _choose_interval(query.axis_intervals(neck, "z"), neck[2])
    if not depth:
        return {}
    neck = (neck[0], neck[1], (depth[0] + depth[1]) * .5)
    if not (neck[1] < candidate[1] <= y and 0 <= z - candidate[2] <= .65 * half
            and candidate[2] > neck[2] and query.point_inside(candidate)):
        return {}
    midpoint = tuple((a + b) * .5 for a, b in zip(neck, candidate))
    if not query.point_inside(neck) or not query.point_inside(midpoint):
        return {}
    return {"neck1": neck, "head1": candidate, "neck2": midpoint}


def _supported_studio_spine(points, query, evidence):
    """Share the same validated midline and cervical gap in Preview and Build."""
    support = evidence.get("surface_support") or evidence
    if not (support.get("exact_samples") or "neck1" in evidence.get("raised_arm_adjustments", ())):
        return {}
    chain = ("spine1", "spine3", "spine5", "spine5_Tip", "neck1")
    if not all(name in points for name in chain):
        return {}
    x = float(query.bounds["center"].x)
    spine = {name: (x, *points[name][1:]) for name in chain}
    if (all(spine[a][1] < spine[b][1] for a, b in zip(chain[:3], chain[1:4]))
            and spine["neck1"][1] >= spine["spine5_Tip"][1]
            and all(query.point_inside(point) for point in spine.values())):
        return spine
    return {}


def _deltoid_height_targets(points, query):
    """Check transferred A-pose arm roots against the actual shoulder caps."""
    if not all(side + "_upperarm" in points for side in ("l", "r")):
        return {}
    half_span = (points["l_upperarm"][0] - points["r_upperarm"][0]) * .5
    height = query.bounds["height"]
    if not .05 * height < half_span < .18 * height:
        return {}
    changes = {}
    for side, sign in (("l", 1), ("r", -1)):
        key = side + "_upperarm"
        arm = points[key]
        clavicle = points.get(side + "_clavicle")
        elbow = points.get(side + "_lowerarm")
        if not clavicle or not elbow:
            continue
        run = sign * (arm[0] - clavicle[0])
        reach = sign * (elbow[0] - arm[0])
        # Reject horizontal or hanging arms and accept ordinary clavicle
        # slopes. A low shoulder must be supported by both measurements.
        if not (run > .45 * half_span and clavicle[1] - arm[1] > .39 * run
                and reach > 0 and .2 * reach < arm[1] - elbow[1] < 1.4 * reach):
            continue
        section = next(((lo, hi) for lo, hi in query.axis_intervals(arm, "y")
                        if lo < arm[1] < hi), None)
        if not section:
            continue
        lo, cap = section
        if not (.46 * half_span < cap - arm[1] and cap - lo < 1.6 * half_span):
            continue
        # Median approved cap clearance is about 35% of half the shoulder
        # breadth. Leave at least a quarter of the local section overhead.
        y = min(cap - .35 * half_span, cap - .25 * (cap - lo), clavicle[1])
        proposed = (arm[0], y, arm[2])
        if 0 < y - arm[1] <= .03 * height and query.point_inside(proposed):
            changes[key] = proposed
    return changes


def _pelvic_height_targets(points, query):
    """Raise a low transferred hip block only on two separated upright legs."""
    required = PELVIC_TOPOLOGY_JOINTS + ("l_knee", "r_knee", "l_ankle", "r_ankle")
    if not all(name in points for name in required):
        return {}
    pelvis = points["pelvis"]
    height = query.bounds["height"]
    lifts = []
    for side, sign in (("l", 1), ("r", -1)):
        hip, knee, ankle = (points[side + suffix] for suffix in ("_thigh", "_knee", "_ankle"))
        femur, shin = hip[1] - knee[1], knee[1] - ankle[1]
        if not (sign * (hip[0] - pelvis[0]) > 0 and abs(hip[1] - pelvis[1]) < .015 * height
                and .15 * height < shin < .32 * height and .7 * shin < femur < .92 * shin
                and femur > .95 * math.dist(hip, knee) and shin > .95 * math.dist(knee, ankle)):
            return {}
        # The shortest upright thigh in the approved set is 0.93 of the
        # shin. Use a conservative lower bound, not a fixed stature ratio.
        lifts.append(.92 * shin - femur)
    if abs(lifts[0] - lifts[1]) > .01 * height:
        return {}
    lift = min(lifts)
    if not (query.tolerance < lift <= .035 * height
            and pelvis[1] + lift < points["spine1"][1] - .012 * height):
        return {}
    # Confirm a central crotch gap below the sockets and a continuous
    # torso above. A skirt, joined legs or unsupported proxy must abstain.
    probe_y = pelvis[1] - .06 * height
    probe = (pelvis[0], probe_y, pelvis[2])
    if query.axis_intervals(probe, "z"):
        return {}
    for side in ("l", "r"):
        hip = points[side + "_thigh"]
        if not query.point_inside((hip[0], probe_y, hip[2])):
            return {}
    changes = {}
    for name in ("pelvis", "l_thigh", "r_thigh"):
        x, y, z = points[name]
        changes[name] = (x, y + lift, z)
    changes["hipswing"] = changes["pelvis"]
    if all(query.point_inside(p) for p in changes.values()):
        return changes
    return {}


def solve_studio_reference_points(mesh, *, diagnostics=None):
    """Keep indexed transfer separate from near-identical surface matching."""
    mesh = _as_mesh_transform(mesh)
    cache = _FIT_CACHE.get()
    key = ("studio_reference", mesh)
    if cache is not None and key in cache:
        points, cases, evidence = cache[key]
        if diagnostics is not None:
            diagnostics.update(evidence)
        return dict(points), list(cases)
    points, cases = solve_topology_reference_points(mesh)
    evidence = {"method": "indexed" if points else "none"}
    if points and _reference_order(mesh)[1] is not None:
        evidence["method"] = "reindexed"
    try:
        _mesh_topology_for_current_fit(mesh)  # proves a single visible shape
        surface_points, surface_cases, support = _surface_reference_points(mesh)
        approved_thumbs = {}
        if surface_points and support.get("source") == "approved_training":
            # Apply the same safety checks with or without indexed fallback.
            query = _cached_mesh_interior_query(mesh)
            for side in ("l", "r"):
                thumb = _supported_thumb_chain(surface_points, side, query)
                if thumb and support.get("exact_samples"):
                    approved_thumbs[side] = thumb
                else:
                    for i in range(1, 5):
                        surface_points.pop(f"{side}_thumb_{i:02d}", None)
        if surface_points and not points:
            points, cases, evidence = surface_points, surface_cases, support
        elif surface_points:
            # Exact captures can supply the core pose. A reviewed training
            # thumb takes precedence over transferring another rig's hand
            # only when the entire captured chain fits this mesh.
            if support["exact_samples"]:
                names = set(TEMPLATE_CORE_JOINTS.values()) - {"origin"}
                for thumb in approved_thumbs.values():
                    names.update(thumb)
            else:
                names = {s + role for s in ("l_", "r_") for role in ("knee", "ankle", "toe")}
            points.update({name: surface_points[name] for name in names})
            evidence["surface_support"] = dict(support, cases=surface_cases)
        if approved_thumbs:
            evidence["approved_thumbs"] = sorted(approved_thumbs)
    except (RuntimeError, ValueError, TypeError) as exc:
        cmds.warning("[joint_placer] Surface comparison unavailable: {}".format(exc))
    # Do not override a verified pose. With a different arm pose the
    # clavicle and hand can rotate away from their old surface patches.
    if points and cases and evidence["method"] in {"indexed", "reindexed"} and not evidence.get("surface_support"):
        primary = next((entry for entry in _load_reference_placement_corpus()
                        if entry["case_id"] == cases[0]), None)
        if primary:
            source = primary["detail_points"]
            skull = _skull_from_ear_bases(source, points, _cached_mesh_interior_query(mesh))
            if skull:
                points.update(skull)
                evidence["skull_base_source"] = "bilateral_ear_bases"
            lifted = [side for side in ("l", "r")
                      if _arm_was_raised(source, points, side)]
            if lifted:
                query = _cached_mesh_interior_query(mesh)
                changes = _raised_neck_targets(points, query) if len(lifted) == 2 else {}
                for side in lifted:
                    changes.update(_raised_thumb_targets(points, side, query))
                if changes:
                    points.update(changes)
                    evidence["raised_arm_adjustments"] = sorted(changes)
    # Hipswing is a control pivot outside the core mapping. It follows the
    # accepted pelvis even when a surface capture replaces an indexed donor.
    if "hipswing" in points and "pelvis" in points:
        points["hipswing"] = points["pelvis"]
    # Correct a donor only after surface matching. A verified capture owns
    # its pivots even when its proportions are unusual. Preview and the final
    # topology restore must consume the same corrected coordinates.
    if (evidence["method"] in {"indexed", "reindexed"}
            and not evidence.get("surface_support", {}).get("exact_samples")):
        query = _cached_mesh_interior_query(mesh)
        heights = _deltoid_height_targets(points, query)
        heights.update(_pelvic_height_targets(points, query))
        if heights:
            evidence["height_adjustments"] = {
                name: {"before": points[name], "after": target}
                for name, target in heights.items()
            }
            points.update(heights)
    if cache is not None:
        cache[key] = (dict(points), list(cases), evidence)
    if diagnostics is not None:
        diagnostics.update(evidence)
    return points, cases


def solve_topology_reference_points(
    mesh: str,
) -> Tuple[Dict[str, Vector3], List[str]]:
    """Transfer an approved skeleton through identical production topology."""
    mesh = _as_mesh_transform(mesh)
    cache = _FIT_CACHE.get()
    key = ("topology", mesh)
    if cache is not None and key in cache:
        points, cases = cache[key]
        return dict(points), list(cases)
    try:
        topology_signature, order = _reference_order(mesh)
    except (RuntimeError, ValueError, TypeError):
        # Vertex-index transfers are deliberately limited to one unambiguous
        # connectivity graph. Multi-shape meshes use the geometry/profile
        # solver instead of failing or borrowing another shape's vertex IDs.
        return {}, []
    ranked = [
        (distance, entry)
        for distance, entry in _rank_reference_entries(mesh, require_detail=True)
        if _topology_reference_matches_mesh(mesh, entry, topology_signature, order)
    ]
    if not ranked:
        return {}, []
    # A character may have several dated captures in the atlas. Keep the
    # closest capture for that rig family so repeated versions of one rig do
    # not outvote independent production references.
    unique_ranked = []
    seen_families = set()
    for distance, entry in ranked:
        source_parts = [
            part for part in str(entry.get("source_scene") or "")
            .replace("\\", "/").split("/") if part
        ]
        family = ""
        for index, part in enumerate(source_parts[:-1]):
            if part.casefold() == "chars" and index + 1 < len(source_parts) - 1:
                family = source_parts[index + 1].casefold()
                break
        if not family:
            family = re.sub(
                r"_(?:approved|full|rig_new)_?\d{0,8}.*$", "",
                str(entry.get("case_id") or "").casefold(),
            )
        if family in seen_families:
            continue
        seen_families.add(family)
        unique_ranked.append((distance, entry))
    ranked = unique_ranked
    # Whole-body anchors use the closest proportional reference. Hand roots,
    # metacarpals, MCPs, and thumb joints use a robust consensus of the five
    # closest approved rigs because small authoring differences are highly
    # visible in these compact chains.
    selected = ranked[:5]
    required_ids = sorted({
        int(index)
        for _distance, reference in selected
        for indices in ((reference.get("topology") or {}).get("joint_vertices") or {}).values()
        for index in indices
        if str(index) in ((reference.get("topology") or {}).get("vertices") or {})
    })
    if not required_ids:
        return {}, []
    shape = (
        cmds.listRelatives(mesh, shapes=True, noIntermediate=True, fullPath=True)
        or [None]
    )[0]
    if not shape:
        return {}, []
    selection = om.MSelectionList()
    selection.add(shape)
    dag_path = selection.getDagPath(0)
    mesh_fn = om.MFnMesh(dag_path)
    face_triangles = _face_triangles(mesh_fn, selected, order)
    bounds = get_mesh_bounds(mesh)
    mesh_height = max(float(bounds["height"]), 1.0e-8)
    normalized_origin = (
        float(bounds["center"].x),
        float(bounds["min"].y),
        float(bounds["center"].z),
    )
    interior_query = None
    target_vertices = _reference_vertices(mesh, required_ids, order)
    transferred_sets = []
    for _distance, reference in selected:
        topology = reference.get("topology") or {}
        source_vertices = topology.get("vertices") or {}
        joint_vertices = topology.get("joint_vertices") or {}
        transferred_points = {}
        for name, source_joint in reference.get("detail_points", {}).items():
            # Older approved captures called the first cervical joint "neck";
            # newer templates call the same anatomical pivot "neck1". Keep
            # that reference usable instead of letting the generic fit snap
            # neck1 down onto spine5_Tip.
            target_name = "neck1" if name == "neck" else name
            indices = [
                int(index) for index in joint_vertices.get(name, [])
                if str(index) in source_vertices and int(index) in target_vertices
            ]
            if name in INTERNAL_HEAD_REFERENCE_JOINTS and name not in PELVIC_TOPOLOGY_JOINTS:
                # These pivots live inside the skull/oral cavity. A local
                # surface-affine extrapolation is ill-conditioned there and
                # can move a jaw hinge by several units even for identical
                # topology. For these internal anchors, transfer the approved
                # height-normalized placement into this mesh's bounds; this is
                # exact for the reference mesh and scales cleanly for matching
                # production topology. Keep the local affine result as a
                # fallback when the normalized candidate is outside the body.
                normalized_target = tuple(
                    normalized_origin[axis]
                    + (float(source_joint[axis]) * mesh_height)
                    for axis in range(3)
                )
                if interior_query is None:
                    interior_query = _cached_mesh_interior_query(mesh)
                # A reference with different limb proportions can place the
                # thoracic joints too low, or shift the skull toward the face.
                # Keep the centerline and the independently fitted axes.
                if name in {"spine3", "spine5", "head1"}:
                    axis = 2 if name == "head1" else 1
                    candidate = list(normalized_target)
                    delta = _local_axis_offset(
                        indices, source_vertices, target_vertices, normalized_origin, mesh_height, axis)
                    if axis == 1:
                        # Leave room for the neighboring vertebra even when
                        # both patches move in opposite directions.
                        neighbors = ("spine1", "spine5") if name == "spine3" else ("spine3", "spine5_Tip")
                        labels = reference["detail_points"]
                        gap = min(abs(labels.get(k, source_joint)[1] - source_joint[1]) for k in neighbors)
                        if abs(delta) > gap * mesh_height / 3:
                            delta = 0.0
                    candidate[axis] += delta
                    if delta and interior_query.point_inside(tuple(candidate)):
                        transferred_points[target_name] = tuple(candidate)
                        continue
                if interior_query.point_inside(normalized_target):
                    transferred_points[target_name] = normalized_target
                    continue
            if _FACE_SURFACE_ROLE.fullmatch(name):
                # A sparse capture has no face list. Borrow only the exact
                # target's connectivity, never a near-match's edited polygons.
                if (topology.get("connectivity_sha256") and
                        topology["connectivity_sha256"] == topology_signature.get("connectivity_sha256")):
                    patch = {i: source_vertices[str(i)] for i in indices}
                    triangles = (tri for i in patch for tri in face_triangles.get(i, ())
                                 if tri[1] in patch and tri[2] in patch)
                    surface = transfer_surface_landmark(source_joint, patch, target_vertices, triangles)
                    if surface is not None:
                        transferred_points[target_name] = surface
                # Do not fall through to unconstrained affine extrapolation on
                # nearly planar samples. Other placement stages supply fallback.
                continue
            source_samples = [
                tuple(float(value) for value in source_vertices[str(index)])
                for index in indices
            ]
            target_samples = [target_vertices[index] for index in indices]
            transferred = _affine_transfer_point(
                source_samples,
                target_samples,
                tuple(float(value) for value in source_joint),
            )
            if transferred is not None:
                transferred_points[target_name] = transferred
        transferred_sets.append(transferred_points)

    result = dict(transferred_sets[0])
    # Respect reference priority. Median coordinates across unrelated local
    # frames would no longer have a well-defined signed depth on this mesh.
    for transferred in transferred_sets[1:]:
        for name, point in transferred.items():
            if _FACE_SURFACE_ROLE.fullmatch(name):
                result.setdefault(name, point)
    consensus_pattern = re.compile(
        r"^(?:l|r)_(?:upperarm|lowerarm|hand(?:Tip)?|thumb_\d+|(?:index|middle|ring|pinky)_(?:01|02))$",
        re.IGNORECASE,
    )

    consensus_names = sorted({
        name
        for points in transferred_sets
        for name in points
        if consensus_pattern.match(name)
        or name in {
            "pelvis", "spine1", "spine3", "spine5",
            "spine5_Tip", "neck1",
        }
    })
    for name in consensus_names:
        samples = [points[name] for points in transferred_sets if name in points]
        if len(samples) >= 3:
            result[name] = tuple(
                median(sample[axis] for sample in samples)
                for axis in range(3)
            )

    # Choose the closest locally matching pelvic reference as a coherent unit.
    # Do not mix independently averaged hip sockets and spine pivots.
    pelvic_candidates = []
    for _, reference in selected:
        candidate = _transfer_pelvic_reference(reference, target_vertices, normalized_origin, mesh_height)
        if candidate is None:
            continue
        score, region = candidate
        if interior_query is None:
            interior_query = _cached_mesh_interior_query(mesh)
        if all(interior_query.point_inside(region[name]) for name in PELVIC_TOPOLOGY_JOINTS):
            pelvic_candidates.append((score, str(reference.get("case_id")), region))
    if pelvic_candidates:
        _, pelvic_case, region = min(pelvic_candidates, key=lambda item: item[:2])
        result.update(region)
        cmds.warning("[joint_placer] Local pelvic topology reference: " + pelvic_case)

    # Transfer each shoulder girdle as a coherent local region. The elbow
    # remains owned by the arm solver, not by this shoulder transfer.
    if interior_query is None:
        interior_query = _cached_mesh_interior_query(mesh)
    for side in ("l", "r"):
        names = (side + "_clavicle", side + "_upperarm")
        candidates = []
        for _, reference in selected:
            candidate = _transfer_digit_reference(
                reference, target_vertices, normalized_origin, mesh_height,
                names, validate_digit=False)
            if candidate is None:
                continue
            score, region = candidate
            clavicle, shoulder = (region[n] for n in names)
            sign = 1.0 if side == "l" else -1.0
            if sign * (shoulder[0] - clavicle[0]) <= 0.0:
                continue
            if not all(interior_query.point_inside(p) for p in region.values()):
                continue
            candidates.append((score, str(reference.get("case_id")), region, reference))
        if candidates:
            _, case, region, reference = min(candidates, key=lambda item: item[:2])
            pivot = _raised_arm_pivot(reference, target_vertices, mesh_height, side,
                                      {**result, **region}, interior_query)
            if pivot is not None:
                region[names[1]] = pivot
            result.update(region)
            cmds.warning(f"[joint_placer] Local shoulder topology reference {side}: {case}")

    # Choose a coherent local reference per digit, including the metacarpal.
    # Do not independently average joints from different hand shapes.
    if interior_query is None:
        interior_query = _cached_mesh_interior_query(mesh)
    for side in ("l", "r"):
        for digit in ("thumb", "index", "middle", "ring", "pinky"):
            count = 4 if digit == "thumb" else 5
            names = tuple(f"{side}_{digit}_{i:02d}" for i in range(1, count + 1))
            candidates = []
            for _, reference in selected:
                candidate = _transfer_digit_reference(reference, target_vertices,
                                                       normalized_origin, mesh_height, names)
                if candidate is None:
                    continue
                score, region = candidate
                # The terminal pivot is handled by the existing tip solver.
                if all(interior_query.point_inside(region[n]) for n in names[:-1]):
                    candidates.append((score, str(reference.get("case_id")), region))
            if candidates:
                _, case, region = min(candidates, key=lambda item: item[:2])
                result.update(region)
                cmds.warning(f"[joint_placer] Local digit topology reference {side}_{digit}: {case}")

    # A rejected under-eye attachment otherwise follows the current head
    # transform again on every fit. Resolve only missing labels after all
    # exact triangle transfers have had a chance to supply them.
    missing = {name for _, ref in selected for name in ref["detail_points"]
               if re.fullmatch(r"[lr]_undereye_\d+", name) and name not in result}
    if missing:
        result.update(_under_eye_surface_fallback(result, missing, interior_query))
    _fit_crown_to_surface(mesh, result, mesh_height)
    cases = [str(reference["case_id"]) for _distance, reference in selected]
    if cache is not None and not cmds.ls(cmds.listHistory(mesh) or [], type="geometryFilter"):
        cache[key] = dict(result), list(cases)
    return result, cases


def _under_eye_surface_fallback(points, missing, query):
    """Map supported eyelid-relative offsets to the live facial surface.

    Some captures have floating facial markers whose nearest vertices are
    actually on the nose. Use eye corners as anchors and allow only labels
    close to their own captured surface to vote, independent of mesh indices.
    """
    corpus = _load_reference_placement_corpus()
    placed = {}
    for name in sorted(missing):
        side = name[:2]
        inner, outer = side + "inner_eyelidTip", side + "outer_eyelidTip"
        if inner not in points or outer not in points:
            continue
        start, end = points[inner], points[outer]
        sign = 1 if side == "l_" else -1
        width = sign * (end[0] - start[0])
        if width <= query.tolerance or abs(end[1] - start[1]) > width * 0.5:
            continue
        samples = []
        for ref in corpus:
            labels = ref["detail_points"]
            if not all(k in labels for k in (name, inner, outer)):
                continue
            anchor, marker = labels[inner], labels[name]
            span = sign * (labels[outer][0] - anchor[0])
            if span <= 0:
                continue
            patch = ref["topology"]
            vertices = patch.get("vertices", {})
            if any(str(i) in vertices and math.dist(vertices[str(i)], marker) <= 0.2 * span
                   for i in patch.get("joint_vertices", {}).get(name, ())):
                samples.append(tuple((v - a) / span for v, a in zip(marker, anchor)))
        if len(samples) < 3:
            continue
        seed = tuple(start[i] + width * median(offsets) for i, offsets in enumerate(zip(*samples)))
        # Studio face depth is +Z. Reject hits on a remote shell or across
        # the midline. A small inset keeps the pivot off the ray boundary.
        if sign * (seed[0] - query.bounds["center"].x) <= 0:
            continue
        hits = [hi for lo, hi in query.axis_intervals(seed, "z")
                if hi - lo > 4 * query.tolerance and abs(hi - seed[2]) < width]
        if hits:
            depth = min(hits, key=lambda z: abs(z - seed[2]))
            target = (seed[0], seed[1], depth - 2 * query.tolerance)
            if query.point_inside(target):
                placed[name] = target
    return placed
