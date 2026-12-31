"""Build the checked-in joint-placement atlas from approved studio Maya rigs.

Run this module with Maya's ``mayapy``.  Source scenes are opened read-only and
the resulting normalized joint coordinates are written beneath
``joint_placement_reference_atlas`` next to this file.
"""

from __future__ import annotations

import json
import heapq
import math
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterable, Tuple

import maya.cmds as cmds
import maya.api.OpenMaya as om

from maya_tools.Rigging.joint_placement_ml import (
    PROFILE_BINS, _mesh_profile_features, adjustment_summary,
)
from maya_tools.Rigging.joint_placement_topology import mesh_topology_fingerprint


SCHEMA_VERSION = 1
MESH_LANDMARK_STRIDE = 17
CORE_NAMES = (
    "origin", "pelvis", "spine1", "spine3", "spine5", "spine5_Tip",
    "neck1", "head1", "head1_Tip",
    "l_clavicle", "l_upperarm", "l_lowerarm", "l_hand", "l_handTip",
    "r_clavicle", "r_upperarm", "r_lowerarm", "r_hand", "r_handTip",
    "l_thigh", "l_knee", "l_ankle", "l_toe", "l_toeTip",
    "r_thigh", "r_knee", "r_ankle", "r_toe", "r_toeTip",
)
SIGNATURE = (
    "l_upperarm1_twist", "r_thigh_twist1", "l_pinky_01",
    "r_thumb_04", "jaw", "l_eye", "r_eye",
)


def _short_name(node: str) -> str:
    return node.split("|")[-1].split(":")[-1]


def _studio_root() -> str:
    required = set(CORE_NAMES) | set(SIGNATURE)
    matches = []
    for candidate in cmds.ls(type="joint", long=True) or []:
        if _short_name(candidate) != "origin":
            continue
        descendants = [candidate] + (
            cmds.listRelatives(candidate, allDescendents=True, type="joint", fullPath=True)
            or []
        )
        names = {_short_name(joint) for joint in descendants}
        if required.issubset(names):
            matches.append(candidate)
    if len(matches) == 1:
        return matches[0]
    raise RuntimeError("The scene does not contain an unambiguous studio origin hierarchy.")


def _largest_body_mesh() -> str:
    candidates = []
    for shape in cmds.ls(type="mesh", long=True) or []:
        if cmds.getAttr(shape + ".intermediateObject"):
            continue
        transform = (cmds.listRelatives(shape, parent=True, fullPath=True) or [None])[0]
        if not transform:
            continue
        bounds = cmds.exactWorldBoundingBox(shape)
        height = float(bounds[4] - bounds[1])
        width = float(bounds[3] - bounds[0])
        vertices = int(cmds.polyEvaluate(shape, vertex=True) or 0)
        # Height wins first; vertex count and T-pose span break close ties.
        candidates.append(((height, vertices, width), transform))
    if not candidates:
        raise RuntimeError("The scene does not contain a renderable polygon mesh.")
    return max(candidates, key=lambda item: item[0])[1]


def _normalized_point(point, origin, height):
    return [
        (float(point[0]) - origin[0]) / height,
        (float(point[1]) - origin[1]) / height,
        (float(point[2]) - origin[2]) / height,
    ]


def _mesh_points(mesh: str):
    shapes = cmds.listRelatives(
        mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True
    ) or []
    if len(shapes) != 1:
        raise RuntimeError(
            "Expected one evaluated mesh shape beneath {} (found {}).".format(
                mesh, len(shapes)
            )
        )
    selection = om.MSelectionList()
    selection.add(shapes[0])
    dag_path = selection.getDagPath(0)
    return om.MFnMesh(dag_path).getPoints(om.MSpace.kWorld)


# Strip only known optional renderer requirements from temporary ASCII copies.
_OPTIONAL_RENDER_PLUGINS = {b"vrayformaya", b"rfm_volume_aggregate_set.py", b"redshift4maya"}
_REQUIRES = re.compile(rb'(?m)^[ \t]*requires\b(?:"(?:\\.|[^"\\])*"|[^";])*;')
_QUOTED = re.compile(rb'"((?:\\.|[^"\\])*)"')


def _strip_optional_renderer_requirements(data):
    removed = []

    def replace(match):
        tokens = _QUOTED.findall(match.group(0))
        # Maya requires syntax ends with plugin name and version.
        if len(tokens) >= 2 and tokens[-2] in _OPTIONAL_RENDER_PLUGINS:
            removed.append(tokens[-2].decode("ascii"))
            # Preserve line numbering for Maya diagnostics.
            return b"\n" * match.group(0).count(b"\n")
        return match.group(0)

    return _REQUIRES.sub(replace, data), removed


@contextmanager
def _reference_scene_for_open(scene):
    source = Path(scene)
    if source.suffix.lower() != ".ma":
        yield str(source)
        return
    data = source.read_bytes()
    sanitized, removed = _strip_optional_renderer_requirements(data)
    if not removed:
        yield str(source)
        return
    # A sibling copy preserves relative reference resolution. If the source
    # directory is read-only, keep the original open behavior rather than
    # silently relocating a scene and potentially changing its dependencies.
    try:
        handle = tempfile.NamedTemporaryFile(prefix="_atlas_capture_", suffix=".ma",
                                             dir=str(source.parent), delete=False)
    except OSError as exc:
        print("Atlas: cannot stage beside source; opening original: {}".format(exc))
        yield str(source)
        return
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(sanitized)
        print("Atlas: omitted optional renderer requirements: {}".format(", ".join(removed)))
        yield str(temporary)
    finally:
        try:
            temporary.unlink()
        except OSError as exc:
            print("Atlas: temporary scene cleanup failed: {}".format(exc))


def capture_scene(
    scene: str, case_id: str, output_directory: str, mesh: str = "", root: str = "",
    *, adjustment=None,
) -> Dict[str, object]:
    """Capture every uniquely named deform joint from a file or current scene.

    Pass an empty ``scene`` to capture the active Maya scene without opening,
    saving, or otherwise modifying it.  This is used when an artist marks the
    current joint placement as the approved production reference. A manual
    annotation binds this capture to the reviewed scene, hierarchy and pose.
    Writing a capture alone does not grant approval.
    """
    if (not isinstance(case_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", case_id)
            or not case_id.strip("._-") or case_id.casefold() in {"manifest", "training_registry", "training_history"}
            or case_id.casefold().startswith("trained_profile_model")):
        raise ValueError("Expected a reference identifier distinct from atlas metadata.")
    role_by_path = {}
    if adjustment is not None:
        adjustment_summary(adjustment)
        if scene or mesh != adjustment["mesh"] or root != adjustment["root"]:
            raise ValueError("Manual capture requires the reviewed live root and mesh.")
        roots = cmds.ls(root, long=True, type="joint") or []
        meshes = cmds.ls(mesh, long=True, type="transform") or []
        if len(roots) != 1 or len(meshes) != 1:
            raise RuntimeError("Missing or ambiguous reviewed root or mesh.")
        root, mesh = roots[0], meshes[0]
        role_by_path = {path: role for role, path in adjustment["nodes"].items()}
    if scene:
        cmds.file(new=True, force=True)
        with _reference_scene_for_open(scene) as open_path:
            cmds.file(open_path, open=True, force=True, ignoreVersion=True, prompt=False,
                      executeScriptNodes=False, loadReferenceDepth="all")
        source_scene = scene
    else:
        source_scene = cmds.file(query=True, sceneName=True) or "<unsaved>"
    mesh = mesh or _largest_body_mesh()
    root = root or _studio_root()
    if not cmds.objExists(mesh) or not cmds.objExists(root):
        raise RuntimeError("Capture mesh or skeleton root does not exist")
    visible_shapes = cmds.listRelatives(
        mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True
    ) or []
    if not visible_shapes:
        raise RuntimeError("Approved body has no evaluated polygon shape: {}".format(mesh))
    bounds = cmds.exactWorldBoundingBox(visible_shapes)
    height = max(float(bounds[4] - bounds[1]), 1.0e-8)
    origin = (
        (float(bounds[0]) + float(bounds[3])) * 0.5,
        float(bounds[1]),
        (float(bounds[2]) + float(bounds[5])) * 0.5,
    )
    width = float(bounds[3] - bounds[0])
    depth = float(bounds[5] - bounds[2])

    hierarchy = [root] + (
        cmds.listRelatives(root, allDescendents=True, type="joint", fullPath=True) or []
    )
    missing_paths = sorted(role_by_path.keys() - set(hierarchy))
    if missing_paths:
        raise RuntimeError(f"Reviewed joint outside captured hierarchy: {missing_paths[0]}")
    by_name: Dict[str, list] = {}
    for joint in hierarchy:
        by_name.setdefault(role_by_path.get(joint, _short_name(joint)), []).append(joint)
    duplicate_names = sorted(name for name, joints in by_name.items() if len(joints) != 1)
    if duplicate_names:
        raise RuntimeError(
            "Studio hierarchy contains duplicate joint names: {}".format(
                ", ".join(duplicate_names[:12])
            )
        )

    points = {}
    axes = {}
    world_joint_points = {}
    for name, joints in sorted(by_name.items()):
        matrix = cmds.xform(joints[0], query=True, worldSpace=True, matrix=True)
        if joints[0] in role_by_path:
            reviewed = adjustment["after"][name]
            if not all(
                math.isclose(value, reviewed[i], rel_tol=0.0,
                             abs_tol=max(1.0, height) * 1e-6 if 12 <= i <= 14 else 1e-6)
                for i, value in enumerate(matrix)
            ):
                raise RuntimeError(f"Pose changed after review for {name}: {joints[0]}")
        position = matrix[12:15]
        world_joint_points[name] = tuple(float(value) for value in position)
        points[name] = _normalized_point(position, origin, height)
        axes[name] = {
            "x": [float(value) for value in matrix[0:3]],
            "y": [float(value) for value in matrix[4:7]],
            "z": [float(value) for value in matrix[8:11]],
        }

    missing = sorted(set(CORE_NAMES) - set(points))
    if missing:
        raise RuntimeError("Missing core joints: {}".format(", ".join(missing)))

    mesh_points = _mesh_points(mesh)
    joint_vertices = {}
    referenced_vertex_ids = set()
    neighbor_count = 32
    for name, joint_point in world_joint_points.items():
        nearest = heapq.nsmallest(
            neighbor_count,
            range(len(mesh_points)),
            key=lambda index: (
                (mesh_points[index].x - joint_point[0]) ** 2
                + (mesh_points[index].y - joint_point[1]) ** 2
                + (mesh_points[index].z - joint_point[2]) ** 2
            ),
        )
        joint_vertices[name] = nearest
        referenced_vertex_ids.update(nearest)
    topology_vertices = {
        str(index): _normalized_point(mesh_points[index], origin, height)
        for index in sorted(referenced_vertex_ids)
    }

    data = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "source_scene": str(Path(source_scene)).replace("\\", "/"),
        "mesh": {
            "node": mesh,
            "height": height,
            "width_over_height": width / height,
            "depth_over_height": depth / height,
            "vertex_count": int(cmds.polyEvaluate(mesh, vertex=True) or 0),
            "profile_schema": 1,
            "profile_bins": PROFILE_BINS,
            "profile_features": _mesh_profile_features(mesh_points, bounds, height),
            # Deterministic vertex-index samples expose corresponding surface
            # landmarks across the studio's shared production topology. The
            # stride is fixed by index and does not depend on joint labels.
            "landmark_vertex_stride": MESH_LANDMARK_STRIDE,
            "landmark_vertices": {
                str(index): _normalized_point(mesh_points[index], origin, height)
                for index in range(0, len(mesh_points), MESH_LANDMARK_STRIDE)
            },
        },
        "skeleton": {
            "joint_count": len(points),
            "points": points,
            "axes": axes,
        },
        "topology": {
            **mesh_topology_fingerprint(mesh),
            "neighbor_count": neighbor_count,
            "vertices": topology_vertices,
            "joint_vertices": joint_vertices,
        },
    }
    if adjustment is not None:
        data["adjustment"] = adjustment
    destination = Path(output_directory) / (case_id + ".json")
    destination.parent.mkdir(parents=True, exist_ok=True)
    pending = destination.with_suffix(".json.tmp")
    pending.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False), encoding="utf-8")
    pending.replace(destination)
    return data


def build_atlas(
    cases: Iterable[Tuple[str, str]],
    output_directory: str = "",
) -> Dict[str, object]:
    destination = Path(output_directory) if output_directory else (
        Path(__file__).resolve().parent / "joint_placement_reference_atlas"
    )
    destination.mkdir(parents=True, exist_ok=True)
    manifest_path = destination / "manifest.json"
    previous = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    captured = {row["case_id"]: row for row in previous.get("captured", [])}
    if len(captured) != len(previous.get("captured", [])):
        raise ValueError("Duplicate reference identifiers in the atlas manifest.")
    failures = []
    for case_id, scene in cases:
        try:
            if not re.fullmatch(r"[A-Za-z0-9_.-]+", case_id):
                raise ValueError("Invalid atlas case identifier.")
            record = captured.get(case_id)
            target = destination / (case_id + ".json")
            # An older scene cannot recover missing manual labels. Recapturing
            # under an existing manifest record would inherit its approval.
            if record or target.exists():
                raise ValueError("Reference already registered or present. Stage recapture for review.")
            data = capture_scene(scene, case_id, str(destination))
            captured[case_id] = dict(case_id=case_id, status="pending",
                                     joint_count=data["skeleton"]["joint_count"],
                                     source_scene=data["source_scene"])
        except Exception as exc:
            failures.append({
                "case_id": case_id,
                "source_scene": scene,
                "error": "{}: {}".format(type(exc).__name__, exc),
            })
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "captured": list(captured.values()),
        "failures": failures,
    }
    pending = manifest_path.with_suffix(".json.tmp")
    pending.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    pending.replace(manifest_path)
    return manifest

