"""Project mesh snapshots for effects that converge on a static or posed surface."""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Any

import numpy as np


def _source_fingerprint(api, mesh_id, clip):
    """Bind a bake to both registered revisions and the actual bytes on disk."""
    from ..assets.asset_database_service import _file_hash

    digest = hashlib.sha256()

    def include(asset_id, *types):
        record = api.database.asset(asset_id)
        if not record or record.asset_type not in types:
            raise ValueError(f"Missing or incompatible mesh target dependency ({' or '.join(types)}).")
        if _file_hash(record.source_path) != record.content_hash:
            raise ValueError(f"{record.source_path.name} changed on disk. Reimport it before baking.")
        digest.update(f"{asset_id}\0{record.asset_type}\0{record.revision}\0{record.content_hash}\0".encode())
        return record

    record = include(mesh_id, "tc.static_mesh", "tc.skeletal_mesh")
    if record.asset_type == "tc.skeletal_mesh":
        mesh = api.properties(mesh_id)
        include(mesh.get("skeleton_id"), "tc.skeleton")
        include(mesh.get("skin_binding_id"), "tc.skin_binding")
        # DCC character exports write a separate, unregistered OBJ alongside the binding.
        geometry = _skin_source(api.project_root, mesh.get("source_geometry"))
        digest.update(_file_hash(geometry).encode())
        if clip:
            include(clip, "tc.animation_clip", "tc.data")
    return digest.hexdigest()


def assert_current(api, target):
    """Recheck the inputs just before publishing. Avoid a second pose evaluation."""
    try:
        current = _source_fingerprint(api, target["asset_id"], target["clip"])
    except (OSError, KeyError, ValueError) as exc:
        raise ValueError(f"Mesh target changed during placement. {exc}") from exc
    if current != target["source_sha256"]:
        raise ValueError("The mesh, skeleton, weights or pose changed during placement. Bake again.")


def resolve(api, mesh_asset_id: str, *, clip: str = "", time_s: float = 0.) -> dict[str, Any]:
    """Read a project asset in local space, without changing the scene or playback.

    For skeletal meshes, clip is a registered animation or local-pose asset ID.
    An empty ID selects the skeleton's reference pose.
    """
    record = api.database.asset(mesh_asset_id)
    time_s = float(time_s)
    if not math.isfinite(time_s) or time_s < 0 or (time_s and not clip):
        raise ValueError("Use a finite, nonnegative time and select an animation to sample.")
    if not record or record.asset_type not in ("tc.static_mesh", "tc.skeletal_mesh"):
        raise ValueError("Choose a registered static or skeletal mesh as the target.")
    source_hash = _source_fingerprint(api, mesh_asset_id, clip)
    if record.asset_type == "tc.static_mesh":
        if clip:
            raise ValueError("Only skeletal meshes can use an animation or pose.")
        mesh = api.inspect_static_mesh_runtime(mesh_asset_id)
        vertices = [vertex["position"] for vertex in mesh["vertices"]]
        triangles = mesh["triangles"]
        kind = "static"
    else:
        vertices, triangles = _skinned_mesh(api, mesh_asset_id, clip, time_s)
        kind = "skinned"

    points = np.asarray(vertices, dtype=float)
    faces = np.asarray(triangles)
    if points.ndim != 2 or points.shape[1] != 3 or not len(points) or not np.isfinite(points).all():
        raise ValueError("The mesh target requires finite 3D vertex positions.")
    if (faces.ndim != 2 or faces.shape[1] != 3 or not len(faces) or faces.dtype.kind not in "iu"
            or faces.min() < 0 or faces.max() >= len(points)):
        raise ValueError("The target requires triangles with valid vertex indices.")
    return {"vertices": points.tolist(), "triangles": faces.tolist(), "kind": kind,
            "asset_id": mesh_asset_id, "clip": clip, "time_s": time_s, "source_sha256": source_hash}


def _skin_source(root, source):
    root = Path(root).resolve()
    path = (root / str(source or "")).resolve()
    if not path.is_relative_to(root) or path.suffix.lower() != ".obj" or not path.is_file():
        raise ValueError("The skeletal mesh requires a project-local indexed OBJ source.")
    return path


def _read_skin_topology(root, source):
    # The render decoder splits UV seams and reorders positions by face use.
    # Skin weights instead refer to the original OBJ position stream.
    path = _skin_source(root, source)
    vertices, triangles = [], []
    with path.open(encoding="utf-8-sig") as stream:
        for raw in stream:
            tokens = raw.partition("#")[0].split()
            if not tokens:
                continue
            if tokens[0] == "v":
                if len(tokens) < 4:
                    raise ValueError("The skin source has an incomplete vertex.")
                vertices.append([float(v) for v in tokens[1:4]])
            elif tokens[0] == "f":
                face = []
                for token in tokens[1:]:
                    raw_index = int(token.split("/", 1)[0])
                    index = raw_index - 1 if raw_index > 0 else len(vertices) + raw_index
                    if not 0 <= index < len(vertices):
                        raise ValueError("The skin source references an invalid vertex.")
                    face.append(index)
                if len(face) < 3:
                    raise ValueError("The skin source has an incomplete face.")
                triangles.extend([face[0], a, b] for a, b in zip(face[1:], face[2:]))
    if not vertices or not triangles:
        raise ValueError("The skin source has no renderable triangles.")
    return vertices, triangles


def _pose_at(api, skeleton_id, clip, time_s):
    from ..assets.reference_pose_service import sample_local_pose

    if not clip:
        return {}
    record = api.database.asset(clip)
    if not record or record.asset_type not in ("tc.animation_clip", "tc.data"):
        raise ValueError("Select an animation clip or a local-pose asset.")
    source = api.properties(clip)
    animation = record.asset_type == "tc.animation_clip"
    if not animation and time_s:
        raise ValueError("Only animations can be sampled at a nonzero time.")
    if source.get("skeleton_id", "") != skeleton_id and (animation or source.get("skeleton_id")):
        raise ValueError("Choose a clip or pose for the target skeleton.")
    frame = time_s * float(source.get("sample_rate", 30)) if animation else 0.
    return sample_local_pose(source, animation=animation, frame=frame)


def _joint_matrices(bones, pose):
    from ..authoring.rig_evaluation_service import evaluate_rig_graph
    from ..scene.federated_scene_service import EditableRigGraph

    nodes = {}
    for name, bone in bones.items():
        local = dict(bone.get("reference_pose") or bone.get("transform") or {})
        local.update(pose.get(name, {}))
        attrs = {"translate": local.get("translation", bone.get("reference_translation", [0, 0, 0])),
                 "rotate": local.get("rotation", [0, 0, 0]), "scale": local.get("scale", [1, 1, 1])}
        for vector in attrs.values():
            if len(vector) != 3 or not np.isfinite(np.asarray(vector, float)).all():
                raise ValueError(f"Invalid local transform for joint {name}.")
        nodes[name] = {"node_type": "dag.joint", "dag_parent_id": bone.get("parent") or bone.get("parent_id"),
                       "attributes": attrs}
    if pose.keys() - nodes.keys():
        raise ValueError("The sampled pose references a joint outside the target skeleton.")
    evaluated = evaluate_rig_graph(EditableRigGraph(nodes=nodes))
    if evaluated.errors or evaluated.cyclic_node_ids or nodes.keys() != evaluated.world_matrices.keys():
        raise ValueError("Cannot evaluate the target skeleton. " + " ".join(evaluated.errors))
    return np.asarray([evaluated.world_matrices[k] for k in nodes], float).reshape((-1, 4, 4))


def _skinned_mesh(api, asset_id, clip, time_s):
    from ..assets.character_asset_service import validate_skeleton_properties, validate_skin_binding_properties
    from ..deformation.deformation_contract import reconstruct_linear_blend_positions

    mesh = api.properties(asset_id)
    skeleton_id, binding_id = mesh.get("skeleton_id"), mesh.get("skin_binding_id")
    if not skeleton_id or not binding_id:
        raise ValueError("The skeletal mesh needs a skeleton and a skin binding.")
    skeleton, skin = api.properties(skeleton_id), api.properties(binding_id)
    if skin.get("mesh_id") != asset_id or skin.get("skeleton_id") != skeleton_id:
        raise ValueError("The skin binding does not match this mesh and skeleton.")
    for issue in (*validate_skeleton_properties(skeleton), *validate_skin_binding_properties(skin)):
        if issue.severity == "error":
            raise ValueError(issue.message)
    vertices, triangles = _read_skin_topology(api.project_root, mesh.get("source_geometry"))
    rows = sorted(skin.get("vertex_weights") or (), key=lambda row: row["vertex_index"])
    if len(vertices) != len(rows) or any(row["vertex_index"] != i for i, row in enumerate(rows)):
        raise ValueError("The binding must have one weight row per source vertex.")

    bones = {bone.get("name") or bone["id"]: bone for bone in skeleton["bones"]}
    indices = {name: i for i, name in enumerate(bones)}
    reference = _joint_matrices(bones, {})
    try:
        inverse = np.linalg.inv(reference)
    except np.linalg.LinAlgError as exc:
        raise ValueError("The target has a singular reference transform.") from exc
    for joint in skin["influences"]:
        if "inverse_bind_matrix" in joint:
            name = joint.get("name") or joint.get("id")
            matrix = np.asarray(joint["inverse_bind_matrix"], float).reshape(4, 4)
            if name not in indices or not np.isfinite(matrix).all() or not np.allclose(matrix[:, 3], [0, 0, 0, 1]):
                raise ValueError("The skin has an invalid inverse bind matrix.")
            inverse[indices[name]] = matrix
    pose = _pose_at(api, skeleton_id, clip, time_s)
    matrices = _joint_matrices(bones, pose) if pose else reference
    offsets, joints, weights = [0], [], []
    for row in rows:
        for name, weight in row["weights"].items():
            if name not in indices or isinstance(weight, bool) or float(weight) < 0:
                raise ValueError("Invalid bone or weight in the target binding.")
            joints.append(indices[name])
            weights.append(float(weight))
        offsets.append(len(weights))
    binding = {
        "skeletons": [{"native_id": skeleton_id, "joints": list(bones),
                       "inverse_bind_matrices_f32": inverse.astype("<f4").tobytes()}],
        "meshes": [{"native_id": asset_id, "skeleton_id": skeleton_id, "deformation_mode": "linear_blend_skinning",
                    "vertex_count": len(vertices), "bind_vertices_f32": np.asarray(vertices, "<f4").tobytes(),
                    "influence_offsets_u32": np.asarray(offsets, "<u4").tobytes(),
                    "joint_indices_u32": np.asarray(joints, "<u4").tobytes(),
                    "weights_f32": np.asarray(weights, "<f4").tobytes()}],
    }
    frame = {"skeletons": [{"native_id": skeleton_id, "joint_matrices_f32": matrices.astype("<f4").tobytes()}]}
    return reconstruct_linear_blend_positions(binding, frame, asset_id), triangles
