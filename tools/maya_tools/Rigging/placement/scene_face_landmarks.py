"""Use separate eye, brow and mouth meshes to position facial joints."""

from __future__ import annotations
import math
import re
from statistics import median
from typing import Dict, Iterable, List, Optional
import maya.cmds as cmds
import maya.api.OpenMaya as om
from maya_tools.Rigging import joint_placement_ml
from tech_connector.game_engine.authoring.joint_placement import fit_eye_sphere

from .joint_axes import (
    _set_joint_world_translation_preserving_children,
)
from .joint_mapping import (
    _FIT_CACHE,
    _short_name,
    _find_template_joint,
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
)


def _scene_mesh_vertices(meshes: Iterable[str]) -> List[om.MPoint]:
    """Return world-space vertices for non-intermediate scene meshes."""
    result = []
    for mesh in meshes:
        try:
            dag_path = _mesh_dag_path(mesh)
        except (RuntimeError, ValueError):
            continue
        result.extend(
            om.MPoint(point)
            for point in om.MFnMesh(dag_path).getPoints(om.MSpace.kWorld)
        )
    return result


def _scene_feature_meshes(
    include_tokens: Iterable[str],
    exclude_tokens: Iterable[str] = (),
    anchor_mesh: str = "",
) -> List[str]:
    """Find mesh transforms by semantic name tokens, regardless of hierarchy."""
    include = {str(token).lower() for token in include_tokens}
    exclude = {str(token).lower() for token in exclude_tokens}
    cache = _FIT_CACHE.get()
    key = ("feature_meshes", anchor_mesh)
    if cache is not None and key in cache:
        candidates = cache[key]
    else:
        candidates = _character_mesh_tokens(anchor_mesh)
        if cache is not None:
            cache[key] = candidates
    return [path for path, tokens in candidates.items()
            if (not include or tokens.intersection(include)) and not tokens.intersection(exclude)]


def _character_mesh_tokens(anchor_mesh):
    """Scope every feature lookup, including unnamed geometric fallbacks."""
    def branch_namespace(path):
        # Imported transforms can lose their leaf namespace when renamed
        # or separated. Use the closest named parent within this DAG root.
        return next((part.rsplit(":", 1)[0] for part in reversed(path.split("|"))
                     if ":" in part), "")

    if anchor_mesh:
        anchor_path = cmds.ls(_as_mesh_transform(anchor_mesh), long=True)[0]
        anchor_leaf = anchor_path.split("|")[-1]
        anchor_namespace = (
            anchor_leaf.rsplit(":", 1)[0] if ":" in anchor_leaf else ""
        )
        anchor_root = anchor_path.strip("|").split("|")[0]
        anchor_branch = branch_namespace(anchor_path)
    result = {}
    for shape in cmds.ls(type="mesh", long=True, noIntermediate=True) or []:
        candidate = shape.rpartition("|")[0]
        if not candidate or candidate in result:
            continue
        namespace, _, leaf = _short_name(candidate).rpartition(":")
        if anchor_mesh:
            if candidate == anchor_path:
                continue
            if namespace and anchor_namespace:
                if namespace != anchor_namespace:
                    continue
            elif (candidate.strip("|").split("|")[0] != anchor_root
                  or branch_namespace(candidate) != anchor_branch):
                continue
        # Accept eyeBallLeft, l_eye_geo and eye02 without treating eyelashes as eyes.
        words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", leaf)
        result[candidate] = set(re.findall(r"[a-z]+", words.lower()))
    return result


def _point_cloud_bounds_center(points: Iterable[om.MPoint]) -> Optional[Vector3]:
    points = list(points)
    if not points:
        return None
    return (
        (min(point.x for point in points) + max(point.x for point in points)) * 0.5,
        (min(point.y for point in points) + max(point.y for point in points)) * 0.5,
        (min(point.z for point in points) + max(point.z for point in points)) * 0.5,
    )


_EYE_TOKENS = ("eye", "eyes", "eyeball", "eyeballs", "ocular")
_NON_GLOBE_TOKENS = (
    "eyelid", "eyelids", "lid", "lids", "lash", "lashes", "eyelashes",
    "brow", "brows", "eyebrow", "eyebrows", "teeth", "tongue", "hair", "glasses",
    "pupil", "iris", "cornea", "tear", "wet", "occlusion", "shadow",
)


def _eye_shells(mesh):
    """Fit disconnected globes separately, before parent scaling or shear."""
    cache = _FIT_CACHE.get()
    key = ("eye_shells", mesh)
    if cache is not None and key in cache:
        return cache[key]
    shells = []
    for shape in cmds.listRelatives(mesh, shapes=True, type="mesh", noIntermediate=True, fullPath=True) or []:
        path = om.MSelectionList().add(shape).getDagPath(0)
        mesh_fn = om.MFnMesh(path)
        count, indices = mesh_fn.getMeshShellsIds(om.MFn.kMeshVertComponent)
        groups = [[] for _ in range(count)]
        for point, index in zip(mesh_fn.getPoints(om.MSpace.kObject), indices):
            groups[index].append((point.x, point.y, point.z))
        matrix = path.inclusiveMatrix()
        for group in groups:
            # Four-point fits cannot distinguish tetrahedra or a box from a globe.
            if len(group) <= 8:
                continue
            fit = fit_eye_sphere(group)
            if fit is None:
                continue
            center, _, error = fit
            world = om.MPoint(*center) * matrix
            radii = [(om.MPoint(*point) * matrix - world).length() for point in group]
            radius = median(radii)
            if radius <= 0 or not math.isfinite(radius):
                continue
            shells.append(((world.x, world.y, world.z), radius, error))
    if cache is not None and not cmds.ls(cmds.listHistory(mesh) or [], type="geometryFilter"):
        cache[key] = shells
    return shells


def _eye_candidates(body_mesh, rings=None):
    """Use one set of scoped eye candidates for scene and lid-guided fitting."""
    named = _scene_feature_meshes(_EYE_TOKENS, _NON_GLOBE_TOKENS, anchor_mesh=body_mesh)
    meshes = named
    if rings:
        meshes = _scene_feature_meshes((), _NON_GLOBE_TOKENS, anchor_mesh=body_mesh)
    for mesh in meshes:
        if mesh not in named:
            # Unlabelled geometry is eligible only near a known eyelid ring.
            bounds = cmds.exactWorldBoundingBox(mesh)
            if not any(all(bounds[i] - span <= center[i] <= bounds[i+3] + span for i in range(3))
                       for center, span, _ in rings.values()):
                continue
        for pivot, radius, error in _eye_shells(mesh):
            yield mesh not in named, error, radius, pivot


def solve_scene_eye_mesh_centers(
    body_mesh: str,
) -> Dict[str, Vector3]:
    """Resolve each globe independently of an asymmetric body silhouette."""
    candidates = sorted(_eye_candidates(body_mesh), key=lambda item: (item[1], -item[2], item[3]))
    if not candidates:
        return {}
    center_x = get_mesh_bounds(body_mesh)["center"].x
    # Resolve separated globes relative to each other. A one-sided pose can
    # shift the body's bounding center beyond both eyes. Ignore nested shells.
    first = candidates[0]
    for second in candidates[1:]:
        delta_x = second[3][0] - first[3][0]
        if abs(delta_x) > first[2] + second[2]:
            center_x = (second[3][0] + first[3][0]) * .5
            break
    result = {}
    for _, _, _, pivot in candidates:
        if pivot[0] != center_x:
            result.setdefault("l_eye" if pivot[0] > center_x else "r_eye", pivot)
    return result


def solve_scene_oral_mesh_points(body_mesh: str) -> Dict[str, Vector3]:
    """Place teeth and tongue joints from separate feature meshes when present."""
    result = {}
    for joint_name, vertical_token in (
        ("upper_teeth", "upper"),
        ("lower_teeth", "lower"),
    ):
        meshes = [
            mesh for mesh in _scene_feature_meshes(
                ("tooth", "teeth"), anchor_mesh=body_mesh
            )
            if vertical_token in set(re.findall(
                r"[a-z0-9]+", _short_name(mesh).split(":")[-1].lower()
            ))
        ]
        center = _point_cloud_bounds_center(_scene_mesh_vertices(meshes))
        if center is not None:
            result[joint_name] = center

    tongue_points = _scene_mesh_vertices(_scene_feature_meshes(
        ("tongue",), anchor_mesh=body_mesh
    ))
    if not tongue_points:
        return result
    min_z = min(point.z for point in tongue_points)
    max_z = max(point.z for point in tongue_points)
    span = max(max_z - min_z, 1.0e-8)
    center_z = sum(point.z for point in tongue_points) / float(len(tongue_points))
    body_center_z = get_mesh_bounds(body_mesh)["center"].z
    front_sign = 1.0 if center_z >= body_center_z else -1.0
    start_z, end_z = (min_z, max_z) if front_sign > 0.0 else (max_z, min_z)
    for index, fraction in enumerate((0.12, 0.38, 0.64, 0.88), start=1):
        target_z = start_z + ((end_z - start_z) * fraction)
        window = span * 0.08
        section = [
            point for point in tongue_points
            if abs(point.z - target_z) <= window
        ] or sorted(tongue_points, key=lambda point: abs(point.z - target_z))[:32]
        center = _point_cloud_bounds_center(section)
        if center is not None:
            result["tongue{0}".format(index)] = center
    return result

def _brow_stations(count):
    """Use approved frontal arc spacing, keeping five- and six-pivot rigs distinct."""
    from .reference_meshes import _load_reference_placement_corpus

    rows = []
    for entry in _load_reference_placement_corpus(training=True):
        labels = entry["detail_points"]
        for side, sign in (("l", 1), ("r", -1)):
            names = [f"{side}_brow{i}" for i in range(1, 6)]
            if side + "_brow_end" in labels:
                names.append(side + "_brow_end")
            if len(names) != count or not all(name in labels for name in names):
                continue
            points = [labels[name] for name in names]
            arc = [0.]
            for a, b in zip(points, points[1:]):
                if sign * (b[0] - a[0]) <= 0:
                    break
                arc.append(arc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
            if len(arc) == count:
                rows.append([s / arc[-1] for s in arc])
    if len(rows) < 2:
        return [i / (count - 1) for i in range(count)]
    return [median(values) for values in zip(*rows)]


def _brow_centerline(edges, direction, start, width, fractions):
    """Slice a strip across its width. Sample the projected silhouette, not vertex density."""
    stations = []
    lengths = [0.]
    # Stay clear of the end caps where the projected strip can fold back.
    for i in range(49):
        x = direction * (start + width * (.065 + .89 * i / 48))
        hits = []
        for a, b in edges:
            if (a.x <= x < b.x) or (b.x <= x < a.x):
                hits.append(a + (b - a) * ((x - a.x) / (b.x - a.x)))
        if len(hits) < 2:
            return []
        y = (min(p.y for p in hits) + max(p.y for p in hits)) * .5
        point = (x, y, median(p.z for p in hits))
        if stations:
            previous = stations[-1]
            lengths.append(lengths[-1] + math.hypot(x - previous[0], y - previous[1]))
        stations.append(point)
    if lengths[-1] > width * 1.6:
        return []
    samples = []
    index = 1
    for fraction in fractions:
        distance = fraction * lengths[-1]
        while index < len(lengths) - 1 and lengths[index] < distance:
            index += 1
        t = (distance - lengths[index - 1]) / (lengths[index] - lengths[index - 1])
        samples.append(tuple(a + t * (b - a) for a, b in zip(stations[index - 1], stations[index])))
    return samples


def _scene_brow_points(body_mesh, counts):
    bounds = get_mesh_bounds(body_mesh)
    eyes = solve_scene_eye_mesh_centers(body_mesh)
    center_x = bounds["center"].x
    separation = 0.
    if len(eyes) == 2:
        center_x = (eyes["l_eye"][0] + eyes["r_eye"][0]) * .5
        separation = eyes["l_eye"][0] - eyes["r_eye"][0]
    excluded = ("eyelid", "lid", "lash", "lashes", "eyelashes", "glasses", "lens", "frames")
    named = set(_scene_feature_meshes(
        ("brow", "brows", "eyebrow", "eyebrows"), excluded, anchor_mesh=body_mesh))
    candidates = {"l": [], "r": []}
    for mesh in _scene_feature_meshes((), excluded, anchor_mesh=body_mesh):
        # Generic transforms are common after separating a pair of brows.
        # Without a name require two independent globe anchors and paired strips.
        if mesh not in named and not separation:
            continue
        box = cmds.exactWorldBoundingBox(mesh)
        if separation and (box[4] <= min(e[1] for e in eyes.values())
                           or box[4] - box[1] > .75 * separation
                           or box[3] - box[0] > 3.0 * separation):
            continue
        dag = _mesh_dag_path(mesh)
        # API 2.0 array elements borrow their parent array's storage.
        # Keep independent points while comparing multiple candidate meshes.
        points = [om.MPoint(p) for p in om.MFnMesh(dag).getPoints(om.MSpace.kWorld)]
        edges = []
        it = om.MItMeshEdge(dag)
        while not it.isDone():
            edges.append((points[it.vertexId(0)], points[it.vertexId(1)]))
            it.next()
        for side, sign in (("l", 1), ("r", -1)):
            strip = [p for p in points if (p.x - center_x) * sign > 0]
            if len(strip) < 12:
                continue
            offsets = [(p.x - center_x) * sign for p in strip]
            inner, outer = min(offsets), max(offsets)
            width = outer - inner
            height = max(p.y for p in strip) - min(p.y for p in strip)
            if width <= 1.e-8 or not .015 * width < height < .8 * width:
                continue
            if separation:
                eye = eyes[side + "_eye"]
                rise = (min(p.y for p in strip) + max(p.y for p in strip)) * .5 - eye[1]
                if (not .3 * separation < width < 1.4 * separation
                        or not .04 * separation < rise < .85 * separation
                        or inner > .55 * separation or outer < .6 * separation
                        or abs(median(p.z for p in strip) - eye[2]) > 1.25 * separation):
                    continue
            candidates[side].append((mesh in named, width, center_x * sign + inner, edges))

    chosen = {}
    for side, options in candidates.items():
        preferred = [row for row in options if row[0]] or options
        if len(preferred) == 1:
            chosen[side] = preferred[0]
    result = {}
    spacing = {}
    for side, (explicit, width, start, edges) in chosen.items():
        if not explicit:
            other = chosen.get("r" if side == "l" else "l")
            if not other or not .65 < width / other[1] < 1.55:
                continue
        count = counts.get(side, 6)
        if count not in spacing:
            spacing[count] = _brow_stations(count)
        samples = _brow_centerline(edges, 1 if side == "l" else -1, start, width, spacing[count])
        names = [f"{side}_brow{i}" for i in range(1, 6)] + [side + "_brow_end"]
        result.update(zip(names, samples))
    return result


def solve_scene_brow_mesh_points(body_mesh: str) -> Dict[str, Vector3]:
    """Sample separate eyebrow meshes into medial-to-lateral studio arcs."""
    return _scene_brow_points(body_mesh, {})


def fit_studio_scene_feature_joints(
    mesh: str,
    namespace: str = "",
) -> Dict[str, object]:
    """Reapply authoritative eye, teeth, and tongue mesh centers after volume fitting."""
    targets = solve_scene_oral_mesh_points(mesh)
    targets.update(solve_scene_eye_mesh_centers(mesh))
    placed = {}
    for name, point in targets.items():
        joint = _find_template_joint(name, namespace)
        if not joint:
            continue
        _set_joint_world_translation_preserving_children(joint, point)
        placed[name] = point
    return {"placed": placed, "placed_count": len(placed)}


def fit_studio_face_pivots_to_mesh(
    mesh: str,
    namespace: str = "",
    *, skull_base: Optional[Vector3] = None,
) -> Dict[str, object]:
    """Finish internal face pivots from this character's face and throat mesh.

    These anchors are especially vulnerable to atlas transfer: a nose root can
    collapse onto the head pivot, a tongue can drift away from its separate
    tongue surface, and an Adam's apple can land at the neck base. Use local
    face landmarks and sagittal mesh sections so the rules scale with each
    character rather than relying on scene-space offsets.
    """
    if not mesh or not cmds.objExists(mesh):
        return {}
    bounds = get_mesh_bounds(mesh)
    query = _cached_mesh_interior_query(mesh)
    spine_tip = _find_template_joint("spine5_Tip", namespace)
    center_x = (
        float(cmds.xform(
            spine_tip, query=True, worldSpace=True, translation=True
        )[0])
        if spine_tip and cmds.objExists(spine_tip)
        else float(bounds["center"].x)
    )
    result = {}

    def _position(joint, point):
        if not joint or not cmds.objExists(joint):
            return False
        _set_joint_world_translation_preserving_children(joint, point)
        return True

    # Head center is local to the facial landmarks, not overall character
    # height. Lost Souls Kid's approved pivot is 41.8% of the eye-to-mouth span
    # above the mouth; use that proportion on this mesh instead of a world
    # offset or the former 43% placement.
    eye_joints = [
        _find_template_joint(name, namespace) for name in ("l_eye", "r_eye")
    ]
    mouth_joints = [
        _find_template_joint(name, namespace)
        for name in ("c_upper_lip", "c_lower_lip")
    ]
    head = _find_template_joint("head1", namespace)
    neck1 = _find_template_joint("neck1", namespace)
    neck2 = _find_template_joint("neck2", namespace)
    face_span = 0.0
    eye_y = mouth_y = None
    if all(eye_joints) and all(mouth_joints):
        eye_y = sum(float(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )[1]) for joint in eye_joints) / float(len(eye_joints))
        mouth_y = sum(float(cmds.xform(
            joint, query=True, worldSpace=True, translation=True
        )[1]) for joint in mouth_joints) / float(len(mouth_joints))
        face_span = eye_y - mouth_y
    if head and eye_y is not None and mouth_y is not None and face_span > bounds["height"] * 0.01:
        head_y = mouth_y + (face_span * 0.418)
        current = cmds.xform(head, query=True, worldSpace=True, translation=True)
        head_x = float(cmds.xform(
            spine_tip, query=True, worldSpace=True, translation=True
        )[0]) if spine_tip else center_x
        interval = _choose_interval(
            query.axis_intervals((head_x, head_y, current[2]), "z"),
            current[2],
        )
        head_point = (
            head_x,
            head_y,
            interval[0] + ((interval[1] - interval[0]) * 0.25)
            if interval else float(current[2]),
        )
        # Prefer a verified skull-base correspondence inside the cervical span.
        if skull_base and neck1 and joint_placement_ml.finite_point(skull_base):
            cervical_y = cmds.xform(neck1, query=True, worldSpace=True, translation=True)[1]
            candidate = (head_x, skull_base[1], skull_base[2])
            if cervical_y < candidate[1] < eye_y and query.point_inside(candidate):
                head_point = candidate
        if _position(head, head_point):
            result["head1"] = head_point
            if neck1 and neck2:
                neck1_point = cmds.xform(
                    neck1, query=True, worldSpace=True, translation=True
                )
                neck2_point = tuple(
                    (float(neck1_point[axis]) + float(head_point[axis])) * 0.5
                    for axis in range(3)
                )
                if _position(neck2, neck2_point):
                    result["neck2"] = neck2_point

        # Match the approved hinge location to the face, not the body-height
        # atlas. Lost Souls Kid places jaw at 39.8% of eye-to-mouth span above
        # the mouth and 35.9% of head-to-nose-tip depth forward of head1.
        jaw = _find_template_joint("jaw", namespace)
        nose_tip = _find_template_joint("nose_tip", namespace)
        if jaw and nose_tip:
            jaw_y = mouth_y + (face_span * 0.398)
            head_point = cmds.xform(
                head, query=True, worldSpace=True, translation=True
            ) if head and cmds.objExists(head) else (center_x, head_y, 0.0)
            tip_point = cmds.xform(
                nose_tip, query=True, worldSpace=True, translation=True
            )
            desired_z = float(head_point[2]) + (
                (float(tip_point[2]) - float(head_point[2])) * 0.359
            )
            intervals = query.axis_intervals((center_x, jaw_y, desired_z), "z")
            # The mouth cavity can split the section. Clamp the hinge to the
            # skull side even when the ideal depth falls closer to the lips.
            interval = _choose_interval(intervals, float(head_point[2]))
            if interval:
                inset = max(query.tolerance * 2.0, bounds["depth"] * 1.0e-5)
                jaw_z = min(
                    max(desired_z, interval[0] + inset),
                    interval[1] - inset,
                )
                jaw_point = (center_x, jaw_y, jaw_z)
                if query.point_inside(jaw_point) and _position(jaw, jaw_point):
                    result["jaw"] = jaw_point

    # Nose root belongs at the nasal bridge, a little below head1. The Lost
    # Souls Kid reference places it 9.3% of the face span below the head pivot.
    # Fit its depth just inside this mesh's anterior sagittal contour; do not
    # force local Z to zero, which collapses it back to head1 on many rigs.
    nose_root = _find_template_joint("nose_root", namespace)
    if nose_root and eye_y is not None and mouth_y is not None and face_span > 0.0:
        head_y = float(cmds.xform(
            head, query=True, worldSpace=True, translation=True
        )[1]) if head and cmds.objExists(head) else mouth_y + (face_span * 0.418)
        nose_y = head_y - (face_span * 0.093)
        intervals = query.axis_intervals((center_x, nose_y, 0.0), "z")
        interval = max(intervals, key=lambda item: item[1]) if intervals else None
        if interval:
            # The approved reference keeps nose_root just behind nose_tip by
            # about 11% of face span. Use that actual fitted landmark, then
            # fall back to progressively deeper points inside the mesh section
            # if this topology has a concave bridge at the sampled height.
            nose_tip = _find_template_joint("nose_tip", namespace)
            tip_z = float(cmds.xform(
                nose_tip, query=True, worldSpace=True, translation=True
            )[2]) if nose_tip and cmds.objExists(nose_tip) else interval[1]
            front_sign = 1.0 if tip_z >= float(bounds["center"].z) else -1.0
            nose_point = (
                center_x,
                nose_y,
                tip_z - (front_sign * face_span * 0.11),
            )
            if not query.point_inside(nose_point):
                nose_point = None
                for front_fraction in (0.90, 0.88, 0.86, 0.84, 0.82):
                    candidate = (
                        center_x,
                        nose_y,
                        interval[0] + ((interval[1] - interval[0]) * front_fraction),
                    )
                    if query.point_inside(candidate):
                        nose_point = candidate
                        break
            if nose_point is not None and _position(nose_root, nose_point):
                result["nose_root"] = nose_point

    # The scene's tongue mesh, when present, is the authoritative source for
    # the four tongue pivots. Reapply it here after topology/approved restores.
    oral_targets = solve_scene_oral_mesh_points(mesh)
    for name in ("tongue1", "tongue2", "tongue3", "tongue4"):
        joint = _find_template_joint(name, namespace)
        point = oral_targets.get(name)
        if joint and point is not None and _position(joint, point):
            result[name] = point

    # Place the laryngeal prominence halfway up the neck and inside the
    # anterior sagittal contour. Both coordinates follow the character mesh.
    adams = _find_template_joint("adams_apple1", namespace)
    if adams and neck1 and neck2:
        neck1_point = cmds.xform(
            neck1, query=True, worldSpace=True, translation=True
        )
        neck2_point = cmds.xform(
            neck2, query=True, worldSpace=True, translation=True
        )
        apple_y = float(neck1_point[1]) + (
            (float(neck2_point[1]) - float(neck1_point[1])) * 0.50
        )
        interval = _choose_interval(
            query.axis_intervals((center_x, apple_y, 0.0), "z"),
            float(cmds.xform(
                adams, query=True, worldSpace=True, translation=True
            )[2]),
        )
        if interval:
            apple_point = (
                center_x,
                apple_y,
                interval[0] + ((interval[1] - interval[0]) * 0.86),
            )
            if query.point_inside(apple_point) and _position(adams, apple_point):
                result["adams_apple1"] = apple_point
    return result
