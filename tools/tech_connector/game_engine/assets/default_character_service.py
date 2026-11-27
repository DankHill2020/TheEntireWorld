"""Bundled production character selection and John runtime assembly."""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import shutil
from typing import Any

import numpy as np

from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument
from tech_connector.game_engine.scene.native_fbx_service import import_native_fbx


DEFAULT_CHARACTER_ID = "john"
DEFAULT_CHARACTER_PROVIDER = "john"
DEFAULT_CHARACTER_SKIN_ID = "john::Armature::combined"

_POSE_CACHE_ROLES = {
    "tc_idle": "idle",
    "tc_walk": "walk", "tc_walk_forward_left": "walk_forward_left", "tc_walk_forward_right": "walk_forward_right",
    "tc_walk_backward": "walk_backward", "tc_walk_backward_left": "walk_backward_left", "tc_walk_backward_right": "walk_backward_right",
    "tc_walk_left": "strafe_left", "tc_walk_right": "strafe_right",
    "tc_run": "run", "tc_run_forward_left": "run_forward_left", "tc_run_forward_right": "run_forward_right",
    "tc_run_backward": "run_backward", "tc_run_backward_left": "run_backward_left", "tc_run_backward_right": "run_backward_right",
    "tc_run_left": "run_strafe_left", "tc_run_right": "run_strafe_right", "tc_sprint": "sprint",
    "tc_jump": "jump_loop", "tc_jump_start": "jump_start", "tc_jump_loop": "jump_loop",
    "tc_fall": "jump_loop", "tc_land": "land", "tc_crouch_idle": "crouch_idle",
    "tc_crouch_walk": "crouch_walk",
    "tc_crouch_forward_right": "crouch_forward_right", "tc_crouch_right": "crouch_right",
    "tc_crouch_backward_right": "crouch_backward_right", "tc_crouch_backward": "crouch_backward",
    "tc_crouch_backward_left": "crouch_backward_left", "tc_crouch_left": "crouch_left",
    "tc_crouch_forward_left": "crouch_forward_left",
    "tc_crawl_idle": "crawl_idle", "tc_crawl_walk": "crawl",
    "tc_crawl_forward_right": "crawl_forward_right", "tc_crawl_right": "crawl_right",
    "tc_crawl_backward_right": "crawl_backward_right", "tc_crawl_backward": "crawl_backward",
    "tc_crawl_backward_left": "crawl_backward_left", "tc_crawl_left": "crawl_left",
    "tc_crawl_forward_left": "crawl_forward_left", "tc_melee": "melee",
}


def default_character_directory() -> Path:
    return Path(__file__).resolve().parent / "builtin" / "default_character"


def load_default_character_manifest() -> dict[str, Any]:
    path = default_character_directory() / "manifest.json"
    values = json.loads(path.read_text(encoding="utf-8"))
    if values.get("schema") != "tech_connector.default_character.v1":
        raise ValueError("Unsupported default-character manifest")
    if values.get("character_id") != DEFAULT_CHARACTER_ID:
        raise ValueError("The bundled default character must be John")
    return values


def _attach_baked_motion_library(document: FederatedSceneDocument, destination: Path) -> dict[str, Any]:
    source = default_character_directory() / "motions"
    library = json.loads((source / "library.json").read_text(encoding="utf-8"))
    if library.get("schema") != "tech_connector.john_pose_library.v1":
        raise ValueError("John's baked motion library has an invalid contract")
    license_name = str(library.get("license") or "").strip()
    attributions = list(library.get("attributions") or ())
    if not license_name:
        raise ValueError("John's baked motion library is missing its license")
    if license_name != "CC0-1.0":
        if not attributions:
            raise ValueError("John's attributed motion library is missing attribution records")
        covered_roles: set[str] = set()
        for row in attributions:
            if not isinstance(row, dict) or not all(str(row.get(key) or "").strip()
                                                   for key in ("license", "credit", "url")):
                raise ValueError("John's motion-library attribution record is incomplete")
            covered_roles.update(str(role) for role in row.get("roles") or ())
        missing_attribution = sorted(set(_POSE_CACHE_ROLES.values()) - covered_roles)
        if missing_attribution:
            raise ValueError("John's motion library has unattributed roles: " + ", ".join(missing_attribution))
    prefix = f"{DEFAULT_CHARACTER_PROVIDER}::native_fbx::Armature::"
    joint_ids = [prefix + str(name) for name in library.get("joint_names") or ()]
    if len(joint_ids) != len(document.rig_graph.joints) or set(joint_ids) != set(document.rig_graph.joints):
        raise ValueError("John's baked motion library does not match his runtime skeleton")
    motion_destination = destination / "Motions"
    motion_destination.mkdir(parents=True, exist_ok=True)
    attached: dict[str, Any] = {}
    cache_paths: dict[str, Path] = {}
    for take_id, role in _POSE_CACHE_ROLES.items():
        take = document.rig_graph.animation.get(take_id)
        metadata = dict((library.get("clips") or {}).get(role) or {})
        if take is None or not metadata:
            raise ValueError(f"John's baked motion library is missing {take_id}")
        source_cache = source / str(metadata["file"])
        if hashlib.sha256(source_cache.read_bytes()).hexdigest() != str(metadata["sha256"]):
            raise ValueError(f"John's baked {role} pose cache failed its content hash")
        target_cache = motion_destination / source_cache.name
        if not target_cache.is_file() or hashlib.sha256(target_cache.read_bytes()).hexdigest() != str(metadata["sha256"]):
            shutil.copy2(source_cache, target_cache)
        frames = int(metadata["frames"])
        old_start = int(take.get("start_frame", 1) or 1)
        old_end = max(old_start, int(take.get("end_frame", old_start) or old_start))
        old_span = max(1, old_end - old_start)
        for event in take.get("events") or ():
            normalized = (float(event.get("frame", old_start)) - old_start) / old_span
            event["frame"] = 1.0 + max(0.0, min(1.0, normalized)) * max(0, frames - 1)
        take["start_frame"] = 1
        take["end_frame"] = frames
        take["frame_rate"] = float(metadata["fps"])
        take["loop"] = bool(metadata["loop"])
        if "reference_speed" in metadata:
            take["reference_speed"] = float(metadata["reference_speed"])
        take["layers"] = {}
        take["pose_cache"] = {"source": str(target_cache), "frame_count": frames, "joint_ids": joint_ids}
        attached[take_id] = {"role": role, "frames": frames, "source_action": metadata["source_action"]}
        cache_paths[take_id] = target_cache
    runtime = dict(document.metadata.get("runtime_world") or {})
    old_frames = list(dict(runtime.get("motion_database") or {}).get("frames") or ())
    features = [row for row in old_frames if str(row.get("clip_id") or "") not in attached]
    indices = {joint_id: index for index, joint_id in enumerate(joint_ids)}
    landmarks = {
        name: indices[prefix + "john_version1_retarget:" + name]
        for name in ("l_hand", "r_hand", "l_ankle", "r_ankle")
    }
    pelvis_index = indices[prefix + "john_version1_retarget:pelvis"]
    for take_id, values in attached.items():
        if take_id in {"tc_melee", "tc_jump"}:
            continue
        take = document.rig_graph.animation[take_id]
        frames = int(values["frames"])
        matrices = np.frombuffer(cache_paths[take_id].read_bytes(), dtype=np.float32).reshape(
            (frames, len(joint_ids), 4, 4)
        )
        speed = float(take.get("reference_speed", 0.0) or 0.0)
        heading = math.radians(float(take.get("direction_degrees", 0.0) or 0.0))
        family = ("start" if take_id == "tc_jump_start" else "land" if take_id == "tc_land"
                  else "air" if take_id in {"tc_jump_loop", "tc_fall"}
                  else "crouch" if take_id.startswith("tc_crouch")
                  else "crawl" if take_id.startswith("tc_crawl") else "stand")
        for frame in range(frames):
            pelvis = matrices[frame, pelvis_index, 3, :3]
            features.append({
                "clip_id": take_id, "frame": frame, "family": family,
                "velocity": [math.sin(heading) * speed, math.cos(heading) * speed],
                "pelvis_height": float(pelvis[2]) * 0.01,
                "joints": {name: ((matrices[frame, index, 3, :3] - pelvis) * 0.01).tolist()
                           for name, index in landmarks.items()},
            })
    runtime["motion_database"] = {"frames": features}
    document.metadata["runtime_world"] = runtime
    return {"schema": library["schema"], "license": library["license"], "source_url": library["source_url"],
            "credit": str(library.get("credit") or ""), "attributions": attributions,
            "sources": list(library.get("sources") or ()), "clips": attached}


def qualify_default_character() -> dict[str, Any]:
    manifest = load_default_character_manifest()
    source = default_character_directory() / str(manifest["source"])
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != str(manifest["sha256"]):
        raise ValueError("John source FBX does not match its manifest hash")
    native = _cached_default_character_native(str(source), digest)
    binding = native.build_deformation_binding()
    return _default_character_qualification(manifest, source, digest, native, binding)


@lru_cache(maxsize=1)
def _cached_default_character_native(source_path: str, digest: str):
    """Extract the immutable bundled character once per editor process."""
    source = Path(source_path)
    if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
        raise ValueError("John source FBX changed while its extraction was cached")
    return import_native_fbx(source)


def _default_character_qualification(
    manifest: dict[str, Any], source: Path, digest: str, native: Any, binding: dict[str, Any],
) -> dict[str, Any]:
    if binding.get("contract_errors"):
        raise ValueError("John deformation contract failed: " + "; ".join(binding["contract_errors"]))
    skeletons = list(binding.get("skeletons") or ())
    if len(skeletons) != 1 or str(skeletons[0].get("native_id") or "") != manifest["skeleton_id"]:
        raise ValueError("John must contain one Armature skeleton")
    mesh_ids = {str(row.get("native_id") or "") for row in binding.get("meshes") or ()}
    missing_meshes = sorted(set(manifest["included_meshes"]) - mesh_ids)
    if missing_meshes:
        raise ValueError("John is missing required meshes: " + ", ".join(missing_meshes))
    joint_ids = {str(row.get("name") or "") for row in skeletons[0].get("joints") or ()}
    missing_joints = sorted(set(manifest["retarget_map"].values()) - joint_ids)
    if missing_joints:
        raise ValueError("John is missing retarget joints: " + ", ".join(missing_joints))
    return {
        "character_id": DEFAULT_CHARACTER_ID,
        "source": str(source), "sha256": digest,
        "skeleton_count": 1, "joint_count": len(joint_ids),
        "mesh_count": len(manifest["included_meshes"]),
        "vertex_count": sum(
            int(row.get("vertex_count", 0) or 0) for row in binding.get("meshes") or ()
            if str(row.get("native_id") or "") in set(manifest["included_meshes"])
        ),
        "retarget_joint_count": len(manifest["retarget_map"]),
        "ready_for_runtime": True,
    }


def attach_default_character(
    document: FederatedSceneDocument,
    project_root: str | Path,
) -> dict[str, Any]:
    """Replace the fallback mannequin's runtime rig and render mesh with John."""
    manifest = load_default_character_manifest()
    source = default_character_directory() / str(manifest["source"])
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    if digest != str(manifest["sha256"]):
        raise ValueError("John source FBX does not match its manifest hash")
    native = _cached_default_character_native(str(source), digest)
    binding = native.build_deformation_binding()
    selected = set(manifest["included_meshes"])
    mesh_bindings = {
        str(row.get("native_id") or ""): row for row in binding.get("meshes") or ()
        if str(row.get("native_id") or "") in selected
    }
    mesh_manifests = {
        str(row.get("native_id") or ""): row for row in native.manifest.get("meshes") or ()
        if str(row.get("native_id") or "") in selected
    }
    if set(mesh_bindings) != selected or set(mesh_manifests) != selected:
        raise ValueError("John runtime assembly is missing a selected mesh")

    positions: list[np.ndarray] = []
    triangles: list[np.ndarray] = []
    offsets = [0]
    joint_indices: list[np.ndarray] = []
    weights: list[np.ndarray] = []
    vertex_base = 0
    influence_base = 0
    for mesh_id in manifest["included_meshes"]:
        mesh = mesh_bindings[mesh_id]
        source_mesh = mesh_manifests[mesh_id]
        count = int(mesh["vertex_count"])
        raw = np.frombuffer(mesh["bind_vertices_f32"], dtype=np.float32).reshape((-1, 3))[:count]
        matrix = np.asarray(mesh.get("bind_geometry_matrix"), dtype=np.float64).reshape((4, 4))
        homogeneous = np.ones((count, 4), dtype=np.float64)
        homogeneous[:, :3] = raw
        transformed = (homogeneous @ matrix)[:, :3].astype(np.float32)
        positions.append(transformed)
        triangle_count = int(source_mesh["triangle_count"])
        triangle_offset = int(source_mesh["triangle_index_offset"])
        index_rows = np.asarray(
            native.integers[triangle_offset:triangle_offset + triangle_count * 3], dtype=np.uint32,
        ).reshape((-1, 3))
        triangles.append(index_rows + vertex_base)
        local_offsets = np.frombuffer(mesh["influence_offsets_u32"], dtype=np.uint32)[:count + 1]
        local_joints = np.frombuffer(mesh["joint_indices_u32"], dtype=np.uint32)
        local_weights = np.frombuffer(mesh["weights_f32"], dtype=np.float32)
        offsets.extend((local_offsets[1:] + influence_base).tolist())
        joint_indices.append(local_joints)
        weights.append(local_weights)
        vertex_base += count
        influence_base += len(local_joints)

    combined_positions = np.concatenate(positions)
    combined_triangles = np.concatenate(triangles)
    normals = np.zeros_like(combined_positions)
    face_normals = np.cross(
        combined_positions[combined_triangles[:, 1]] - combined_positions[combined_triangles[:, 0]],
        combined_positions[combined_triangles[:, 2]] - combined_positions[combined_triangles[:, 0]],
    )
    for corner in range(3):
        np.add.at(normals, combined_triangles[:, corner], face_normals)
    lengths = np.linalg.norm(normals, axis=1)
    normals /= np.maximum(lengths[:, None], 1.0e-12)

    destination = Path(project_root).resolve() / "Assets" / "Characters" / "John"
    destination.mkdir(parents=True, exist_ok=True)
    geometry = destination / "JohnCombined.obj"
    with geometry.open("w", encoding="ascii", newline="\n") as output:
        output.write("# Bundled John default character\no John\n")
        for x, y, z in combined_positions:
            output.write(f"v {x:.9g} {y:.9g} {z:.9g}\n")
        for x, y, z in normals:
            output.write(f"vn {x:.9g} {y:.9g} {z:.9g}\n")
        for a, b, c in combined_triangles + 1:
            output.write(f"f {a}//{a} {b}//{b} {c}//{c}\n")

    combined_binding = {
        "provider_id": DEFAULT_CHARACTER_PROVIDER,
        "contract_errors": [],
        "skeletons": deepcopy(binding["skeletons"]),
        "meshes": [{
            "native_id": "combined", "skeleton_id": manifest["skeleton_id"],
            "vertex_count": len(combined_positions),
            "bind_vertices_f32": combined_positions.tobytes(), "bind_vertex_float_offset": 0,
            "influence_offsets_u32": np.asarray(offsets, dtype=np.uint32).tobytes(),
            "influence_offset_offset": 0,
            "joint_indices_u32": np.concatenate(joint_indices).astype(np.uint32).tobytes(),
            "joint_index_offset": 0,
            "weights_f32": np.concatenate(weights).astype(np.float32).tobytes(),
            "weight_float_offset": 0, "sparse_influence_count": influence_base,
            "bind_geometry_matrix": [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                                     0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            "deformation_mode": "linear_blend_skinning", "runtime_mode": "gpu_skinning",
            "max_influences_per_vertex": max(int(row.get("max_influences_per_vertex", 0) or 0)
                                               for row in mesh_bindings.values()),
        }],
    }

    graph = document.rig_graph
    retarget = dict(manifest["retarget_map"])
    target_prefix = f"{DEFAULT_CHARACTER_PROVIDER}::native_fbx::{manifest['skeleton_id']}::"
    axis_map = {"rotateX": ("rotateX", 1.0), "rotateY": ("rotateZ", 1.0),
                "rotateZ": ("rotateY", -1.0), "translateY": ("translateZ", 100.0)}
    for take in graph.animation.values():
        for layer in take.get("layers", {}).values():
            rewritten: dict[str, Any] = {}
            for curve in layer.get("curves", {}).values():
                source_joint = str(curve.get("node_id") or curve.get("joint_id") or "").split("::")[-1]
                target_name = retarget.get(source_joint)
                attribute = str(curve.get("attribute") or "")
                if not target_name or attribute not in axis_map:
                    continue
                target_attribute, scale = axis_map[attribute]
                if attribute == "rotateX" and source_joint in {
                    "tc_spine_01", "tc_spine_02", "tc_spine_03", "tc_neck", "tc_head",
                    "tc_l_thigh", "tc_r_thigh", "tc_l_knee", "tc_r_knee",
                    "tc_l_ankle", "tc_r_ankle", "tc_l_ball", "tc_r_ball",
                    "tc_l_upperarm", "tc_r_upperarm",
                }:
                    # These John joints are X-axis bones. Their anatomical
                    # flexion channel is Z, whereas the starter rig's is X.
                    target_attribute = "rotateZ"
                # John's paired arm joints use the same local orientation on
                # both sides.  The starter rig uses mirrored channel signs, so
                # normalize those channels before applying them to John.
                if source_joint in {"tc_l_upperarm", "tc_r_upperarm"} and attribute == "rotateZ":
                    # John's bind pose is already an A-pose, so it needs less
                    # shoulder adduction than the starter mannequin's T-pose.
                    scale = 0.45 if source_joint.startswith("tc_l_") else -0.45
                elif source_joint in {"tc_l_upperarm", "tc_r_upperarm", "tc_l_forearm", "tc_r_forearm"} and attribute == "rotateY":
                    target_attribute = "rotateX"
                    scale = -1.0 if source_joint.startswith("tc_l_") else 1.0
                updated = deepcopy(curve)
                updated["node_id"] = target_prefix + target_name
                updated.pop("joint_id", None)
                updated["attribute"] = target_attribute
                for key in updated.get("keys") or ():
                    key["value"] = float(key["value"]) * scale
                updated["id"] = updated["node_id"] + "." + target_attribute
                rewritten[updated["id"]] = updated
            layer["curves"] = rewritten

    for joint_id in list(graph.joints):
        if joint_id.startswith("tc_starter::"):
            graph.joints.pop(joint_id, None)
            graph.nodes.pop(joint_id, None)
    graph.skins.clear()
    blobs = graph.merge_deformation_binding(combined_binding, provider_id=DEFAULT_CHARACTER_PROVIDER)
    graph.metadata["runtime_skeleton_id"] = "john.skeleton"
    motion_library = _attach_baked_motion_library(document, destination)
    document.metadata["default_character"] = {
        **_default_character_qualification(manifest, source, digest, native, binding),
        "geometry": str(geometry),
        "skin_binding": DEFAULT_CHARACTER_SKIN_ID, "motion_library": motion_library,
    }
    runtime = dict(document.metadata.get("runtime_world") or {})
    player = next((row for row in runtime.get("entities") or () if row.get("name") == "Player"), None)
    if player is None:
        raise ValueError("The template runtime has no Player entity")
    character_entities = [player] + [
        row for row in runtime.get("entities") or ()
        if row is not player and row.get("role") == "fighter_opponent"
    ]
    for character_entity in character_entities:
        prior_render = dict(character_entity.get("render") or {})
        character_entity["render"] = {
            "mesh": str(geometry), "skin_binding": DEFAULT_CHARACTER_SKIN_ID,
            "base_color": (
                prior_render.get("base_color", [0.82, 0.16, 0.12])
                if character_entity.get("role") == "fighter_opponent" else [0.58, 0.68, 0.84]
            ),
            "roughness": 0.58, "presentation_variant": "john",
        }
        transform = character_entity.setdefault("transform", {})
        transform["scale"] = [0.01, 0.01, 0.01]
        authored_rotation = list(transform.get("rotation") or (0.0, 0.0, 0.0))
        while len(authored_rotation) < 3:
            authored_rotation.append(0.0)
        transform["rotation"] = [-90.0, float(authored_rotation[1]), float(authored_rotation[2])]
    runtime["default_character_id"] = DEFAULT_CHARACTER_ID
    document.metadata["runtime_world"] = runtime
    return {"blobs": blobs, "geometry": str(geometry), "skin_binding": DEFAULT_CHARACTER_SKIN_ID}


__all__ = [
    "DEFAULT_CHARACTER_ID", "DEFAULT_CHARACTER_PROVIDER", "DEFAULT_CHARACTER_SKIN_ID",
    "attach_default_character", "load_default_character_manifest", "qualify_default_character",
]
