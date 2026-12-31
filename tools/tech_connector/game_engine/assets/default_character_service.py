"""Bundled production character selection and John runtime assembly."""

from __future__ import annotations

import array
from contextlib import contextmanager
from tempfile import TemporaryDirectory
from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import struct
import sys
from typing import Any
import zipfile

import numpy as np

from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument
from tech_connector.game_engine.scene.native_fbx_service import NativeFbxAsset, _scaled_row_matrix, import_native_fbx
from tech_connector.game_engine.assets.pose_cache_service import materialize_pose_cache
from tech_connector.game_engine.assets.character_surface_material_service import (
    default_character_surface_material_set,
    resolve_character_surface_runtime_profile,
)
from tech_connector.game_engine.authoring.facs_facial_rig_service import (
    attach_facs_facial_rig,
    build_facs_facial_rig,
)
from tech_connector.game_engine.deformation.blend_shape import (
    BlendShapeFrame,
    BlendShapeTarget,
    attach_blend_shape_deformer,
)


DEFAULT_CHARACTER_ID = "john"
DEFAULT_CHARACTER_PROVIDER = "john"
DEFAULT_CHARACTER_SKIN_ID = "john::Armature::combined"


def _sha256_file(path: Path, *, chunk_bytes: int = 1024 * 1024) -> str:
    """Hash large bundled assets without retaining another full-file byte copy."""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(chunk_bytes), b""):
            digest.update(chunk)
    return digest.hexdigest()

_CHARACTER_SURFACE_MESHES = {
    "john_version1_retarget:shirt_geo": "cloth_upper",
    "pants_geo": "cloth_lower", "boxer_geo": "cloth_lower",
    "shoe_l_geo": "leather", "shoe_r_geo": "leather",
    "watch_geo": "metal_accessory", "nail_geo": "nails",
    "hair_geo": "hair", "lash_geo": "eyelashes", "brow_l_geo": "eyebrows", "brow_r_geo": "eyebrows",
    "eye_l_geo": "eye_sclera", "eye_r_geo": "eye_sclera",
    "teethLower_geo": "teeth", "teethUpper_geo": "teeth",
    "gumLower_geo": "gums", "gumUpper_geo": "gums", "tongue_geo": "tongue",
}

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


def _attach_baked_motion_library(document: FederatedSceneDocument, destination: Path, published: Path | None = None) -> dict[str, Any]:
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
    if not set(joint_ids).issubset(document.rig_graph.joints):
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
        if _sha256_file(source_cache) != str(metadata["sha256"]):
            raise ValueError(f"John's baked {role} pose cache failed its content hash")
        raw_sha256 = str(metadata.get("uncompressed_sha256") or metadata["sha256"])
        filename = str(metadata.get("runtime_file") or f"{role}.pose.f32")
        if Path(filename).name != filename or not filename.endswith(".pose.f32") or ":" in filename:
            raise ValueError("Invalid runtime pose cache filename.")
        target_cache = motion_destination / filename
        materialize_pose_cache(source_cache, target_cache, expected_sha256=raw_sha256)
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
        take["pose_cache"] = {"source": str((published or destination) / "Motions" / filename), "frame_count": frames, "joint_ids": joint_ids}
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
            "sources": list(library.get("sources") or ()),
            "pose_cache_storage": dict(library.get("pose_cache_storage") or {}),
            "clips": attached}


def _load_verified_character() -> tuple[dict[str, Any], Path, str, NativeFbxAsset]:
    """Use identical source and cache validation for qualification and level assembly."""
    manifest = load_default_character_manifest()
    source = default_character_directory() / str(manifest["source"])
    digest = _sha256_file(source)
    if digest != str(manifest["sha256"]):
        raise ValueError("John source FBX does not match its manifest hash")
    cache = dict(manifest.get("native_cache") or {})
    cache_path = default_character_directory() / str(cache.get("file") or "")
    native = _cached_default_character_native(
        str(source), digest, str(cache_path) if cache else "", str(cache.get("sha256") or ""),
    )
    return manifest, source, digest, native


def _build_character_binding(native: NativeFbxAsset, included: set[str]) -> dict[str, Any]:
    """Restore a missing unit/axis transform only when the rig and its skin agree.

    FBX sections may retain armature-local coordinates after losing the object
    transform. Keep the cached import immutable, including intentional edits.
    """
    binding = native.build_deformation_binding()
    repairs = binding["bind_space_repairs"] = []
    if binding.get("contract_errors"):
        return binding
    sources = {row["native_id"]: row for row in native.manifest["meshes"] if row.get("native_id") in included}
    armatures = {row["native_id"]: row for row in native.manifest["armatures"] if row.get("native_id")}
    identity = np.eye(4).ravel()
    for skeleton in binding["skeletons"]:
        rig_id = skeleton["native_id"]
        rig = armatures.get(rig_id)
        if not rig or not rig.get("world_matrix"):
            continue
        sections = [row for row in binding["meshes"]
                    if row["skeleton_id"] == rig_id and row["native_id"] in sources]
        candidates = [row for row in sections if np.array_equal(row["bind_geometry_matrix"], identity)]
        # Require a single anomalous section and at least two consistent peers.
        if len(sections) < 3 or len(candidates) != 1:
            continue
        mesh = candidates[0]
        source = sources[mesh["native_id"]]
        if (not mesh["exact_parity_accepted"] or source.get("tech_connector_transform")
                or not np.array_equal(source.get("world_matrix"), identity)):
            continue
        basis = _scaled_row_matrix(rig["world_matrix"], float(native.manifest.get("unit_scale") or 1) * 100)
        if not all(np.allclose(other["bind_geometry_matrix"], basis, atol=1e-5, rtol=1e-6)
                   for other in sections if other is not mesh):
            continue
        matrix = np.asarray(basis).reshape(4, 4)
        axes = matrix[:3, :3]
        # This is a unit conversion, never infer an arbitrary scale, shear or mirror.
        scale = np.linalg.norm(axes[0])
        if (not 0 < scale <= 0.1 or np.linalg.det(axes) <= 0
                or not np.allclose(axes @ axes.T / scale**2, np.eye(3), atol=1e-5)):
            continue
        inverse = np.frombuffer(skeleton["inverse_bind_matrices_f32"], np.float32).reshape(-1, 4, 4)
        try:
            joints = np.linalg.inv(inverse)[:, 3, :3]
        except np.linalg.LinAlgError:
            # A singular bind cannot establish a reference for a coordinate change.
            continue
        if not joints.size or not np.isfinite(joints).all():
            continue
        span = float(np.linalg.norm(np.ptp(joints, axis=0)))
        if not np.isfinite(span) or span <= 0:
            continue
        vertices = np.frombuffer(mesh["bind_vertices_f32"], np.float32).reshape(-1, 3)
        offsets = np.frombuffer(mesh["influence_offsets_u32"], np.uint32)
        indices = np.frombuffer(mesh["joint_indices_u32"], np.uint32)
        weights = np.frombuffer(mesh["weights_f32"], np.float32)
        # reduceat treats repeated offsets as nonempty, and a trailing
        # empty span would point beyond the influence buffer.
        if (not len(vertices) or len(offsets) != len(vertices) + 1 or offsets[0] != 0
                or offsets[-1] != len(weights) or len(indices) != len(weights)
                or np.any(offsets[1:] <= offsets[:-1]) or np.any(indices >= len(joints))):
            continue
        totals = np.add.reduceat(weights, offsets[:-1])
        if not np.isfinite(totals).all() or not np.all(totals > 0):
            continue
        centers = np.add.reduceat(joints[indices] * weights[:, None], offsets[:-1], axis=0) / totals[:, None]
        before = np.linalg.norm(vertices - centers, axis=1)
        after = np.linalg.norm(vertices @ axes + matrix[3, :3] - centers, axis=1)
        # Every vertex must move from far outside the character to the vicinity
        # of its own influences. One bad vertex cannot move an entire section.
        if np.isfinite(before).all() and before.min() > 3 * span and after.max() < 0.05 * span:
            mesh["bind_geometry_matrix"] = basis
            for obj in binding["initial_pose"]["objects"]:
                if obj["native_id"] == mesh["native_id"]:
                    obj["world_matrix"] = basis.copy()
            repairs.append({
                "mesh": mesh["native_id"], "armature": rig_id, "agreeing_sections": len(sections) - 1,
                "median_joint_distance_cm_before": float(np.median(before)),
                "median_joint_distance_cm_after": float(np.median(after)),
            })
    return binding


def qualify_default_character() -> dict[str, Any]:
    manifest, source, digest, native = _load_verified_character()
    binding = _build_character_binding(native, set(manifest["included_meshes"]))
    return _default_character_qualification(manifest, source, digest, native, binding)


def _read_default_character_native_cache(
    source: Path, source_digest: str, cache_path: Path, cache_digest: str,
) -> NativeFbxAsset:
    """Load the immutable native extraction without launching a DCC process."""

    if not cache_path.is_file():
        raise ValueError(f"Bundled John native cache is missing: {cache_path}")
    if _sha256_file(cache_path) != cache_digest:
        raise ValueError("Bundled John native cache does not match its manifest hash")
    try:
        with zipfile.ZipFile(cache_path, "r") as archive:
            metadata = json.loads(archive.read("cache.json").decode("utf-8"))
            native_manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            floats = array.array("f")
            with archive.open("buffers.f32", "r") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    floats.frombytes(chunk)
            integers = array.array("I")
            with archive.open("buffers.u32", "r") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    integers.frombytes(chunk)
    except (KeyError, OSError, ValueError, zipfile.BadZipFile) as exc:
        raise ValueError("Bundled John native cache is unreadable") from exc
    if metadata.get("schema") != "tech_connector.default_character_native_cache.v1":
        raise ValueError("Bundled John native cache has an unsupported schema")
    if str(metadata.get("source_sha256") or "") != source_digest:
        raise ValueError("Bundled John native cache belongs to another source FBX")
    if len(floats) != int(metadata.get("float_count") or -1):
        raise ValueError("Bundled John native float buffer is incomplete")
    if len(integers) != int(metadata.get("uint_count") or -1):
        raise ValueError("Bundled John native integer buffer is incomplete")
    if sys.byteorder != "little":
        floats.byteswap()
        integers.byteswap()
    return NativeFbxAsset(str(source), native_manifest, floats, integers)


@lru_cache(maxsize=1)
def _cached_default_character_native(
    source_path: str, digest: str, cache_path: str = "", cache_digest: str = "",
) -> NativeFbxAsset:
    """Extract the immutable bundled character once per editor process."""
    source = Path(source_path)
    if cache_path and cache_digest:
        return _read_default_character_native_cache(
            source, digest, Path(cache_path), cache_digest,
        )
    return import_native_fbx(source)


def build_default_character_native_cache(output_path: str | Path | None = None) -> dict[str, Any]:
    """Rebuild the deterministic DCC-free extraction sidecar for release packaging."""

    manifest = load_default_character_manifest()
    source = default_character_directory() / str(manifest["source"])
    source_digest = _sha256_file(source)
    if source_digest != str(manifest["sha256"]):
        raise ValueError("John source FBX does not match its manifest hash")
    native = import_native_fbx(source)
    destination = (
        Path(output_path).expanduser().resolve() if output_path is not None
        else default_character_directory() / "john_version1.tcnative"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    metadata = {
        "schema": "tech_connector.default_character_native_cache.v1",
        "source_sha256": source_digest,
        "float_count": len(native.floats), "uint_count": len(native.integers),
    }
    entries = {
        "cache.json": json.dumps(metadata, separators=(",", ":"), sort_keys=True).encode("utf-8"),
        "manifest.json": json.dumps(
            native.manifest, separators=(",", ":"), sort_keys=True,
        ).encode("utf-8"),
        "buffers.f32": native.floats.tobytes(),
        "buffers.u32": native.integers.tobytes(),
    }
    with zipfile.ZipFile(
        temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6,
    ) as archive:
        for name, payload in entries.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            archive.writestr(info, payload)
    temporary.replace(destination)
    return {
        "path": str(destination), "sha256": _sha256_file(destination),
        **metadata, "compressed_bytes": destination.stat().st_size,
    }


def _john_corrective_joint_name_map() -> dict[str, str]:
    """Map portable semantic correctives onto John's already weighted 241-bone face."""

    prefix = "john_version1_retarget:"
    result = {
        "face_root": "head1", "jaw_corrective": "jaw", "chin_corrective": "jaw_Tip",
        "upper_lip_center_corrective": "c_upper_lip", "lower_lip_center_corrective": "c_lower_lip",
        "nose_bridge_corrective": "nose_root", "nose_tip_corrective": "nose_tip",
        "forehead_center_corrective": "nose_upper", "tongue_base_corrective": "tongue1",
        "tongue_tip_corrective": "tongue4",
    }
    bilateral = {
        "brow_inner": "brow1", "brow_mid": "brow3", "brow_outer": "brow5",
        "upper_lid": "upper_eyelid6", "lower_lid": "lower_eyelid5",
        "upper_lid_inner": "inner_eyelid", "upper_lid_outer": "outer_eyelid",
        "lower_lid_inner": "lower_eyelid1", "lower_lid_outer": "lower_eyelid9",
        "eye_ball": "eye", "under_eye": "lower_eyelid5", "cheek_upper": "upper_cheek",
        "cheek_lower": "lower_cheek", "nasolabial": "inner_cheek_smile",
        "nose_wing": "upper_nose", "upper_lip": "upper_lip2", "lower_lip": "lower_lip2",
        "lip_corner": "lip_corner1", "lip_corner_volume": "lip_corner1",
        "mouth_bag": "inner_cheek", "jawline": "chin", "temple": "brow_end",
        "forehead": "brow4",
    }
    for stem, target in bilateral.items():
        for suffix in ("l", "r"):
            result[f"{stem}_{suffix}_corrective"] = f"{suffix}_{target}"
    return {semantic: prefix + target for semantic, target in result.items()}


def _john_topology_morph_targets(
    assembled: dict[str, Any], skeleton_joints: list[dict[str, Any]],
) -> tuple[BlendShapeTarget, ...]:
    """Create conservative surface-detail shapes from John's own facial skin masks."""

    positions = np.asarray(assembled["positions"], dtype=np.float32).reshape((-1, 3))
    offsets = np.asarray(assembled["offsets"], dtype=np.uint32)
    joint_indices = np.asarray(assembled["joint_indices"], dtype=np.uint32)
    influence_weights = np.asarray(assembled["weights"], dtype=np.float32)
    if len(offsets) != len(positions) + 1 or int(offsets[-1]) != len(joint_indices):
        raise ValueError("John morph generation requires a complete sparse skin binding.")
    if len(joint_indices) != len(influence_weights):
        raise ValueError("John morph generation requires one weight per joint influence.")
    joint_names = [
        str(row.get("name") or row.get("native_id") or "").split(":")[-1].casefold()
        for row in skeleton_joints
    ]
    if joint_indices.size and int(joint_indices.max()) >= len(joint_names):
        raise ValueError("John morph generation found an out-of-range facial joint influence.")
    influence_vertices = np.repeat(
        np.arange(len(positions), dtype=np.uint32), np.diff(offsets).astype(np.int64),
    )
    # Reject transformed accessory outliers before building masks. John's skin
    # face is in centimetres around this anatomical box; eye, hair and mouth
    # surfaces are separate runtime meshes and must not be reshaped here.
    face_box = (
        (np.abs(positions[:, 0]) < 20.0)
        & (np.abs(positions[:, 1]) < 30.0)
        & (positions[:, 2] > 145.0)
        & (positions[:, 2] < 195.0)
    )

    def skin_mask(*tokens: str) -> np.ndarray:
        members = np.asarray([
            any(token in name for token in tokens) for name in joint_names
        ], dtype=np.float32)
        values = np.zeros(len(positions), dtype=np.float32)
        if joint_indices.size:
            np.add.at(
                values, influence_vertices,
                influence_weights * members[joint_indices.astype(np.int64)],
            )
        values *= face_box
        values[values < 0.015] = 0.0
        return np.clip(values, 0.0, 1.0)

    masks = {
        "brow_l": skin_mask("l_brow"), "brow_r": skin_mask("r_brow"),
        "brow_inner_l": skin_mask("l_brow1", "l_brow2"),
        "brow_inner_r": skin_mask("r_brow1", "r_brow2"),
        "brow_outer_l": skin_mask("l_brow4", "l_brow5", "l_brow_end"),
        "brow_outer_r": skin_mask("r_brow4", "r_brow5", "r_brow_end"),
        "upper_lid_l": skin_mask("l_upper_eyelid", "l_inner_eyelid", "l_outer_eyelid"),
        "upper_lid_r": skin_mask("r_upper_eyelid", "r_inner_eyelid", "r_outer_eyelid"),
        "lower_lid_l": skin_mask("l_lower_eyelid"),
        "lower_lid_r": skin_mask("r_lower_eyelid"),
        "cheek_l": skin_mask("l_upper_cheek", "l_lower_cheek", "l_inner_cheek"),
        "cheek_r": skin_mask("r_upper_cheek", "r_lower_cheek", "r_inner_cheek"),
        "nose_l": skin_mask("l_upper_nose", "l_nose"),
        "nose_r": skin_mask("r_upper_nose", "r_nose"),
        "upper_lip_l": skin_mask("l_upper_lip"), "upper_lip_r": skin_mask("r_upper_lip"),
        "lower_lip_l": skin_mask("l_lower_lip"), "lower_lip_r": skin_mask("r_lower_lip"),
        "lip_corner_l": skin_mask("l_lip_corner"), "lip_corner_r": skin_mask("r_lip_corner"),
        "upper_lip_c": skin_mask("c_upper_lip"), "lower_lip_c": skin_mask("c_lower_lip"),
        "jaw": skin_mask("jaw", "chin", "lower_lip"),
        "mouth_l": skin_mask("l_upper_lip", "l_lower_lip", "l_lip_corner"),
        "mouth_r": skin_mask("r_upper_lip", "r_lower_lip", "r_lip_corner"),
    }
    vector = tuple[float, float, float]
    specs: dict[str, tuple[tuple[str, vector], ...]] = {
        "browInnerUpLeft": (("brow_inner_l", (0.0, -0.05, 0.32)),),
        "browInnerUpRight": (("brow_inner_r", (0.0, -0.05, 0.32)),),
        "browOuterUpLeft": (("brow_outer_l", (0.0, -0.04, 0.28)),),
        "browOuterUpRight": (("brow_outer_r", (0.0, -0.04, 0.28)),),
        "browDownLeft": (("brow_l", (0.0, 0.03, -0.24)),),
        "browDownRight": (("brow_r", (0.0, 0.03, -0.24)),),
        "browInnerUp": (("brow_inner_l", (0.0, -0.04, 0.24)), ("brow_inner_r", (0.0, -0.04, 0.24))),
        "eyeWideLeft": (("upper_lid_l", (0.0, 0.02, 0.22)), ("lower_lid_l", (0.0, 0.01, -0.10))),
        "eyeWideRight": (("upper_lid_r", (0.0, 0.02, 0.22)), ("lower_lid_r", (0.0, 0.01, -0.10))),
        "eyeBlinkLeft": (("upper_lid_l", (0.0, -0.03, -0.30)), ("lower_lid_l", (0.0, -0.02, 0.16))),
        "eyeBlinkRight": (("upper_lid_r", (0.0, -0.03, -0.30)), ("lower_lid_r", (0.0, -0.02, 0.16))),
        "eyeSquintLeft": (("upper_lid_l", (0.0, -0.04, -0.12)), ("lower_lid_l", (0.0, -0.05, 0.14))),
        "eyeSquintRight": (("upper_lid_r", (0.0, -0.04, -0.12)), ("lower_lid_r", (0.0, -0.05, 0.14))),
        "cheekSquintLeft": (("cheek_l", (0.03, -0.08, 0.17)),),
        "cheekSquintRight": (("cheek_r", (-0.03, -0.08, 0.17)),),
        "noseSneerLeft": (("nose_l", (0.03, -0.08, 0.15)),),
        "noseSneerRight": (("nose_r", (-0.03, -0.08, 0.15)),),
        "mouthUpperUpLeft": (("upper_lip_l", (0.02, -0.05, 0.20)),),
        "mouthUpperUpRight": (("upper_lip_r", (-0.02, -0.05, 0.20)),),
        "mouthSmileLeft": (("lip_corner_l", (0.24, -0.08, 0.20)), ("cheek_l", (0.04, -0.03, 0.06))),
        "mouthSmileRight": (("lip_corner_r", (-0.24, -0.08, 0.20)), ("cheek_r", (-0.04, -0.03, 0.06))),
        "mouthDimpleLeft": (("lip_corner_l", (0.15, 0.08, 0.03)),),
        "mouthDimpleRight": (("lip_corner_r", (-0.15, 0.08, 0.03)),),
        "mouthFrownLeft": (("lip_corner_l", (0.10, 0.02, -0.22)),),
        "mouthFrownRight": (("lip_corner_r", (-0.10, 0.02, -0.22)),),
        "mouthStretchLeft": (("mouth_l", (0.22, 0.02, 0.0)),),
        "mouthStretchRight": (("mouth_r", (-0.22, 0.02, 0.0)),),
        "jawOpen": (("jaw", (0.0, 0.03, -0.24)),),
        "jawForward": (("jaw", (0.0, -0.18, 0.0)),),
        "jawLeft": (("jaw", (0.16, 0.0, 0.0)),), "jawRight": (("jaw", (-0.16, 0.0, 0.0)),),
        "mouthClose": (("upper_lip_c", (0.0, -0.02, -0.10)), ("lower_lip_c", (0.0, -0.02, 0.10))),
        "mouthFunnel": (("mouth_l", (-0.12, -0.20, 0.0)), ("mouth_r", (0.12, -0.20, 0.0))),
        "mouthPucker": (("mouth_l", (-0.17, -0.25, 0.0)), ("mouth_r", (0.17, -0.25, 0.0))),
        "mouthPress": (("upper_lip_c", (0.0, 0.08, -0.06)), ("lower_lip_c", (0.0, 0.08, 0.06))),
        "mouthPressLeft": (("mouth_l", (0.0, 0.08, 0.0)),),
        "mouthPressRight": (("mouth_r", (0.0, 0.08, 0.0)),),
        "mouthShrugLower": (("lower_lip_c", (0.0, -0.03, 0.16)),),
        "mouthShrugUpper": (("upper_lip_c", (0.0, -0.03, 0.16)),),
        "cheekPuff": (("cheek_l", (0.02, -0.18, 0.0)), ("cheek_r", (-0.02, -0.18, 0.0))),
        "mouthLeft": (("mouth_l", (0.16, 0.0, 0.0)), ("mouth_r", (0.16, 0.0, 0.0))),
        "mouthRight": (("mouth_l", (-0.16, 0.0, 0.0)), ("mouth_r", (-0.16, 0.0, 0.0))),
        "mouthRollLower": (("lower_lip_l", (0.0, 0.10, 0.08)), ("lower_lip_r", (0.0, 0.10, 0.08))),
        "mouthRollUpper": (("upper_lip_l", (0.0, 0.10, -0.08)), ("upper_lip_r", (0.0, 0.10, -0.08))),
        "mouthLowerDownLeft": (("lower_lip_l", (0.02, 0.0, -0.18)),),
        "mouthLowerDownRight": (("lower_lip_r", (-0.02, 0.0, -0.18)),),
    }
    targets: list[BlendShapeTarget] = []
    for target_id, components in specs.items():
        delta_field = np.zeros_like(positions)
        for mask_name, direction in components:
            delta_field += masks[mask_name][:, None] * np.asarray(direction, dtype=np.float32)[None, :]
        active = np.flatnonzero(np.linalg.norm(delta_field, axis=1) > 1.0e-5)
        if active.size == 0:
            continue
        deltas = {
            int(index): tuple(float(value) for value in delta_field[index])
            for index in active.tolist()
        }
        targets.append(BlendShapeTarget(
            target_id, target_id, (BlendShapeFrame(1.0, deltas),),
            minimum=0.0, maximum=1.0,
        ))
    if len(targets) < 40:
        raise ValueError("John topology did not produce enough usable facial surface shapes.")
    return tuple(targets)


def _write_bgra_bmp(path: Path, rgb: np.ndarray) -> None:
    """Write a deterministic uncompressed texture understood by WIC and the cooker."""

    image = np.clip(np.asarray(rgb, dtype=np.float32), 0.0, 1.0)
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("Character surface textures require an RGB image.")
    height, width, _channels = image.shape
    rgba = np.empty((height, width, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.rint(image[:, :, ::-1] * 255.0).astype(np.uint8)
    rgba[:, :, 3] = 255
    pixels = rgba.tobytes(order="C")
    header_size = 14 + 40
    file_header = b"BM" + struct.pack("<IHHI", header_size + len(pixels), 0, 0, header_size)
    dib_header = struct.pack(
        "<IiiHHIIiiII", 40, width, -height, 1, 32, 0, len(pixels), 2835, 2835, 0, 0,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(file_header + dib_header + pixels)


def _normal_texture(height_field: np.ndarray, strength: float) -> np.ndarray:
    dy, dx = np.gradient(np.asarray(height_field, dtype=np.float32))
    normal = np.stack((-dx * float(strength), -dy * float(strength), np.ones_like(dx)), axis=2)
    normal /= np.maximum(np.linalg.norm(normal, axis=2, keepdims=True), 1.0e-8)
    return normal * 0.5 + 0.5


def _write_character_surface_textures(directory: Path, *, size: int = 256) -> dict[str, dict[str, str]]:
    """Create compact pore, iris, hair, enamel, and mouth maps for packaged defaults."""

    axis = (np.arange(size, dtype=np.float32) + 0.5) / float(size)
    u, v = np.meshgrid(axis, axis)
    pore = (
        np.sin(u * 173.0 + np.sin(v * 31.0) * 2.2)
        + np.sin(v * 211.0 + np.sin(u * 27.0) * 1.7)
        + np.sin((u + v) * 337.0)
    ) / 3.0
    broad = np.sin(u * 12.0) * np.sin(v * 9.0)
    skin_height = pore * 0.42 + broad * 0.12
    skin_color = np.stack((
        0.70 + pore * 0.025 + broad * 0.018,
        0.44 + pore * 0.018 + broad * 0.012,
        0.35 + pore * 0.014 + broad * 0.008,
    ), axis=2)
    skin_roughness = np.repeat((0.50 - pore * 0.08 - broad * 0.035)[:, :, None], 3, axis=2)

    x = u - 0.5; y = v - 0.5
    radius = np.sqrt(x * x + y * y)
    angle = np.arctan2(y, x)
    fibers = 0.5 + 0.5 * np.sin(angle * 54.0 + radius * 94.0 + np.sin(angle * 9.0) * 2.0)
    iris_mask = 1.0 - np.clip((radius - 0.17) / 0.18, 0.0, 1.0)
    pupil_mask = 1.0 - np.clip((radius - 0.115) / 0.025, 0.0, 1.0)
    limbus = np.clip((radius - 0.285) / 0.055, 0.0, 1.0) * iris_mask
    sclera_veins = np.maximum(0.0, np.sin(angle * 17.0 + radius * 83.0)) ** 16
    sclera = np.stack((
        0.91 + sclera_veins * 0.06, 0.93 - sclera_veins * 0.08, 0.91 - sclera_veins * 0.09,
    ), axis=2)
    iris = np.stack((0.08 + fibers * 0.08, 0.22 + fibers * 0.24, 0.29 + fibers * 0.31), axis=2)
    eye_color = sclera * (1.0 - iris_mask[:, :, None]) + iris * iris_mask[:, :, None]
    eye_color *= 1.0 - pupil_mask[:, :, None] * 0.94
    eye_color *= 1.0 - limbus[:, :, None] * 0.45
    eye_normal = _normal_texture(fibers * iris_mask + sclera_veins * 0.08, 1.8)

    hair_strands = 0.5 + 0.5 * np.sin(u * 318.0 + np.sin(v * 13.0) * 4.0)
    hair_color = np.stack((
        0.055 + hair_strands * 0.035, 0.031 + hair_strands * 0.020, 0.018 + hair_strands * 0.012,
    ), axis=2)
    hair_roughness = np.repeat((0.30 + (1.0 - hair_strands) * 0.18)[:, :, None], 3, axis=2)
    hair_normal = _normal_texture(hair_strands, 1.25)

    enamel_noise = 0.5 + 0.5 * np.sin(u * 43.0) * np.sin(v * 37.0)
    teeth_color = np.stack((0.94 + enamel_noise * 0.025, 0.88 + enamel_noise * 0.02, 0.72 + enamel_noise * 0.018), axis=2)
    tongue_noise = 0.5 + 0.5 * np.sin(u * 129.0) * np.sin(v * 113.0)
    tongue_color = np.stack((0.48 + tongue_noise * 0.08, 0.085 + tongue_noise * 0.025, 0.10 + tongue_noise * 0.025), axis=2)
    weave = 0.5 + 0.25 * np.sin(u * 402.0) + 0.25 * np.sin(v * 386.0)
    upper_cloth = np.stack((0.10 + weave * 0.08, 0.16 + weave * 0.09, 0.24 + weave * 0.11), axis=2)
    lower_cloth = np.stack((0.055 + weave * 0.035, 0.065 + weave * 0.04, 0.085 + weave * 0.05), axis=2)
    leather_grain = 0.5 + 0.5 * np.sin(u * 97.0 + np.sin(v * 29.0) * 3.0) * np.sin(v * 83.0)
    leather_color = np.stack((0.055 + leather_grain * 0.035, 0.032 + leather_grain * 0.02, 0.020 + leather_grain * 0.012), axis=2)
    nail_ridges = 0.5 + 0.5 * np.sin(u * 74.0 + np.sin(v * 8.0))
    nail_color = np.stack((0.74 + nail_ridges * 0.05, 0.53 + nail_ridges * 0.035, 0.46 + nail_ridges * 0.03), axis=2)

    iris_only = iris * iris_mask[:, :, None]
    iris_only *= 1.0 - pupil_mask[:, :, None] * 0.96
    iris_only *= 1.0 - limbus[:, :, None] * 0.45
    gum_color = np.stack((
        0.42 + tongue_noise * 0.05, 0.075 + tongue_noise * 0.018, 0.085 + tongue_noise * 0.020,
    ), axis=2)
    rows = {
        "skin": {"base_color": skin_color, "normal": _normal_texture(skin_height, 2.6), "roughness": skin_roughness},
        "eye_sclera": {"base_color": sclera, "normal": _normal_texture(sclera_veins, 0.22), "roughness": np.full_like(sclera, 0.31)},
        "eye_iris": {"base_color": iris_only, "normal": eye_normal, "roughness": np.full_like(iris_only, 0.31)},
        "hair": {"base_color": hair_color, "normal": hair_normal, "roughness": hair_roughness},
        "eyelashes": {"base_color": hair_color * 0.72, "normal": hair_normal, "roughness": np.full_like(hair_color, 0.40)},
        "eyebrows": {"base_color": hair_color * 0.82, "normal": hair_normal, "roughness": np.full_like(hair_color, 0.44)},
        "teeth": {"base_color": teeth_color, "normal": _normal_texture(enamel_noise, 0.24), "roughness": np.full_like(teeth_color, 0.28)},
        "tongue": {"base_color": tongue_color, "normal": _normal_texture(tongue_noise, 0.65), "roughness": np.full_like(tongue_color, 0.38)},
        "gums": {"base_color": gum_color, "normal": _normal_texture(tongue_noise, 0.42), "roughness": np.full_like(gum_color, 0.34)},
        "cloth_upper": {"base_color": upper_cloth, "normal": _normal_texture(weave, 1.25), "roughness": np.full_like(upper_cloth, 0.68)},
        "cloth_lower": {"base_color": lower_cloth, "normal": _normal_texture(weave, 1.15), "roughness": np.full_like(lower_cloth, 0.72)},
        "leather": {"base_color": leather_color, "normal": _normal_texture(leather_grain, 0.8), "roughness": np.full_like(leather_color, 0.42)},
        "nails": {"base_color": nail_color, "normal": _normal_texture(nail_ridges, 0.18), "roughness": np.full_like(nail_color, 0.30)},
    }
    result: dict[str, dict[str, str]] = {}
    for surface, textures in rows.items():
        result[surface] = {}
        for channel, image in textures.items():
            path = directory / f"John_{surface}_{channel}.bmp"
            _write_bgra_bmp(path, image)
            result[surface][channel] = str(path)
    # Expression normals are separate from the static pore map so FACS controls
    # can activate anatomically useful regions without globally roughening skin.
    forehead_mask = np.exp(-(((u - 0.5) / 0.34) ** 2 + ((v - 0.23) / 0.17) ** 2) * 2.2)
    forehead_height = np.sin(v * 118.0 + np.sin(u * 15.0) * 1.8) * forehead_mask
    eye_mask = (
        np.exp(-(((u - 0.24) / 0.19) ** 2 + ((v - 0.43) / 0.15) ** 2) * 2.6)
        + np.exp(-(((u - 0.76) / 0.19) ** 2 + ((v - 0.43) / 0.15) ** 2) * 2.6)
    )
    eye_height = np.sin((radius * 164.0) + angle * 7.0) * eye_mask
    mouth_mask = np.exp(-(((u - 0.5) / 0.31) ** 2 + ((v - 0.69) / 0.23) ** 2) * 2.4)
    mouth_height = (
        np.sin((np.abs(u - 0.5) * 124.0) + v * 12.0)
        + 0.45 * np.sin(v * 94.0 + u * 7.0)
    ) * mouth_mask
    for region, height in (
        ("forehead", forehead_height), ("eye", eye_height), ("mouth", mouth_height),
    ):
        path = directory / f"John_skin_wrinkle_{region}_normal.bmp"
        _write_bgra_bmp(path, _normal_texture(height, 1.35))
        result["skin"][f"wrinkle_{region}"] = str(path)
    return result


def _default_character_qualification(
    manifest: dict[str, Any], source: Path, digest: str, native: Any, binding: dict[str, Any],
) -> dict[str, Any]:
    if binding.get("contract_errors"):
        raise ValueError("John deformation contract failed: " + "; ".join(binding["contract_errors"]))
    skeletons = list(binding.get("skeletons") or ())
    if len(skeletons) != 1 or str(skeletons[0].get("native_id") or "") != manifest["skeleton_id"]:
        raise ValueError("John must contain one Armature skeleton")
    mesh_ids = {str(row.get("native_id") or "") for row in binding.get("meshes") or ()}
    selected_meshes = set(manifest["included_meshes"])
    missing_meshes = sorted(selected_meshes - mesh_ids)
    if missing_meshes:
        raise ValueError("John is missing required meshes: " + ", ".join(missing_meshes))
    joint_ids = {str(row.get("name") or "") for row in skeletons[0].get("joints") or ()}
    missing_joints = sorted(set(manifest["retarget_map"].values()) - joint_ids)
    if missing_joints:
        raise ValueError("John is missing retarget joints: " + ", ".join(missing_joints))
    cache = dict(manifest.get("native_cache") or {})
    cache_path = default_character_directory() / str(cache.get("file") or "")
    native_buffer_bytes = (
        len(native.floats) * int(native.floats.itemsize)
        + len(native.integers) * int(native.integers.itemsize)
    )
    return {
        "character_id": DEFAULT_CHARACTER_ID,
        "source": str(source), "sha256": digest,
        "skeleton_count": 1, "joint_count": len(joint_ids),
        "bind_space_repairs": binding["bind_space_repairs"],
        "mesh_count": len(manifest["included_meshes"]),
        "vertex_count": sum(
            int(row.get("vertex_count", 0) or 0) for row in binding.get("meshes") or ()
            if str(row.get("native_id") or "") in selected_meshes
        ),
        "retarget_joint_count": len(manifest["retarget_map"]),
        "native_cache_used": bool(cache) and cache_path.is_file(),
        "native_cache": str(cache_path) if cache else "",
        "native_cache_bytes": cache_path.stat().st_size if cache_path.is_file() else 0,
        "native_buffer_bytes": native_buffer_bytes,
        "native_cache_compression_ratio": (
            cache_path.stat().st_size / native_buffer_bytes
            if cache_path.is_file() and native_buffer_bytes else 0.0
        ),
        "ready_for_runtime": True,
    }


def attach_default_character(
    document: FederatedSceneDocument,
    project_root: str | Path,
    *, quality: str = "cinematic", platform: str = "desktop",
) -> dict[str, Any]:
    """Replace the fallback mannequin's runtime rig and render mesh with John."""
    root = Path(project_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix=".tc-character-") as tmp:
        stage = Path(tmp)
        result = prepare_default_character(document, root, stage, quality=quality, platform=platform)
        with publish_character_files(root, stage, document):
            return result


@contextmanager
def publish_character_files(root, stage, document, database=None):
    """Install absent files exclusively. Matching shared files are inputs, never undo targets."""
    from tech_connector.services.project_edit.publication import _publish_if_vacant, write_reviewed_file
    from tech_connector.services.state_inspection import _file_identity, _project_target

    outputs = document.metadata["default_character"]["runtime_sources"]
    if not outputs or not stage.is_dir() or stage.is_symlink():
        raise RuntimeError("Prepared character sources are missing.")
    destination = root / "Assets" / "Characters" / "John"

    def identity(path):
        _project_target(root, str(path))
        if (_file_identity(path.with_name(path.name + ".tcmeta"))
                or database is not None and database.asset_for_path(path)):
            raise RuntimeError(f"Character source has a separate owner: {path}")
        return _file_identity(path)

    def check(path, version, digest):
        if identity(path) != version or _sha256_file(path) != digest or identity(path) != version:
            raise RuntimeError(f"Character source was replaced or edited: {path}")

    versions = {}
    for name, digest in outputs.items():
        path = destination / name
        if not path.is_relative_to(destination) or ".." in path.parts or Path(name).is_absolute():
            raise ValueError("Invalid character output path.")
        versions[name] = identity(path)
        if versions[name]:
            check(path, versions[name], digest)
    created = {}
    try:
        for name, version in versions.items():
            if version:
                continue
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if identity(path):
                raise FileExistsError(path)
            staged = stage / name
            source = _file_identity(staged)
            if not source or not source[1] or _sha256_file(staged) != outputs[name]:
                raise RuntimeError(f"Staged character source changed: {name}")
            _publish_if_vacant(staged, path)
            version = identity(path)
            if not version or version[:4] != source[:4]:
                raise RuntimeError(f"Character output was replaced: {path}")
            versions[name] = version
            created[str(path)] = {"sha256": outputs[name], "identity": list(version)}
        for name, version in versions.items():
            check(destination / name, version, outputs[name])
        yield created
        for name, version in versions.items():
            check(destination / name, version, outputs[name])
    except Exception:
        for raw, evidence in reversed(list(created.items())):
            path = Path(raw)
            original = path.read_bytes()
            if hashlib.sha256(original).hexdigest() != evidence["sha256"]:
                raise RuntimeError(f"Cannot remove edited character output: {path}")
            check(path, tuple(evidence["identity"]), evidence["sha256"])
            write_reviewed_file(path, original, None)
        raise


def _john_outfit_body_faces(body, shirt, skeleton):
    """Exclude skin under John's fixed trousers and sleeves without remapping skin or morph indices."""
    names = [joint["name"].rsplit(":", 1)[-1] for joint in skeleton["joints"]]

    def region(mesh, bones):
        # Sum the influences across the joint boundary, e.g. a thigh sharing
        # weight with the pelvis. Keep the authored overlap around each cuff.
        membership = np.asarray([name in bones for name in names], dtype=np.float32)
        vertices = np.repeat(np.arange(len(mesh["positions"])), np.diff(mesh["offsets"]))
        weights = mesh["weights"] * membership[mesh["joint_indices"]]
        return np.bincount(vertices, weights, minlength=len(mesh["positions"])) >= 0.5

    covered = region(body, {"hipswing", "pelvis", "spine1", "l_thigh", "r_thigh", "l_knee", "r_knee"})
    inverse = np.frombuffer(skeleton["inverse_bind_matrices_f32"], dtype=np.float32).reshape(-1, 4, 4)
    for side in ("l", "r"):
        upper, elbow = side + "_upperarm", side + "_lowerarm"
        shoulder, end = np.linalg.inv(inverse[[names.index(upper), names.index(elbow)]])[:, 3, :3]
        axis = end - shoulder
        sleeve = shirt["positions"][region(shirt, {upper})]
        if len(sleeve) and np.dot(axis, axis) > 0:
            # Measure the actual sleeve along the bind-pose bone. Leave its
            # distal fifth overlapped so bending the elbow cannot expose a hole.
            reach = np.max((sleeve - shoulder) @ axis)
            distance = (body["positions"] - shoulder) @ axis
            covered |= region(body, {upper}) & (distance < 0.8 * reach)
    triangles = body["triangles"]
    return triangles[~covered[triangles].all(axis=1)]


def prepare_default_character(document, project_root, destination, *, quality, platform):
    """Build private outputs while embedding only their final locations in the scene."""
    published = Path(project_root).resolve() / "Assets" / "Characters" / "John"
    manifest, source, digest, native = _load_verified_character()
    selected = set(manifest["included_meshes"])
    binding = _build_character_binding(native, selected)
    corrected = {row["mesh"] for row in binding["bind_space_repairs"]}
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

    destination.mkdir(parents=True, exist_ok=True)
    surface_textures = {
        surface: {role: str(published / Path(path).relative_to(destination)) for role, path in channels.items()}
        for surface, channels in _write_character_surface_textures(destination / "Textures").items()
    }

    def assemble(
        mesh_ids: list[str], *, radial_scale: float = 1.0, uv_mode: str = "surface",
    ) -> dict[str, Any]:
        positions: list[np.ndarray] = []
        texture_coordinates: list[np.ndarray] = []
        triangles: list[np.ndarray] = []
        offsets = [0]
        joint_indices: list[np.ndarray] = []
        weights: list[np.ndarray] = []
        vertex_base = 0
        influence_base = 0
        maximum_influences = 0
        authored_uv_meshes = 0
        for mesh_id in mesh_ids:
            mesh = mesh_bindings[mesh_id]
            source_mesh = mesh_manifests[mesh_id]
            source_count = int(mesh["vertex_count"])
            raw = np.frombuffer(mesh["bind_vertices_f32"], dtype=np.float32).reshape((-1, 3))[:source_count]
            matrix = np.asarray(mesh.get("bind_geometry_matrix"), dtype=np.float64).reshape((4, 4))
            homogeneous = np.ones((source_count, 4), dtype=np.float64)
            homogeneous[:, :3] = raw
            source_positions = (homogeneous @ matrix)[:, :3].astype(np.float32)
            if abs(float(radial_scale) - 1.0) > 1.0e-6:
                center = source_positions.mean(axis=0)
                source_positions = center + (source_positions - center) * float(radial_scale)
            triangle_count = int(source_mesh["triangle_count"])
            triangle_offset = int(source_mesh["triangle_index_offset"])
            source_indices = np.asarray(
                native.integers[triangle_offset:triangle_offset + triangle_count * 3], dtype=np.uint32,
            )
            render_source_indices: np.ndarray
            if uv_mode == "eye":
                render_source_indices = np.arange(source_count, dtype=np.uint32)
                transformed = source_positions
                index_rows = source_indices.reshape((-1, 3))
                center = source_positions.mean(axis=0)
                radius = max(float(np.ptp(source_positions[:, 0])), float(np.ptp(source_positions[:, 2]))) * 0.5
                radius = max(radius, 1.0e-6)
                mesh_uvs = np.stack((
                    0.5 + (source_positions[:, 0] - center[0]) / (2.0 * radius),
                    0.5 - (source_positions[:, 2] - center[2]) / (2.0 * radius),
                ), axis=1)
            elif bool(source_mesh.get("has_uvs")):
                uv_offset = int(source_mesh.get("uv_float_offset", 0) or 0)
                corner_uvs = np.asarray(
                    native.floats[uv_offset:uv_offset + triangle_count * 3 * 2], dtype=np.float32,
                ).reshape((-1, 2))
                unique: dict[tuple[int, int, int], int] = {}
                remapped: list[int] = []
                remapped_sources: list[int] = []
                remapped_uvs: list[tuple[float, float]] = []
                for source_index, uv in zip(source_indices.tolist(), corner_uvs.tolist()):
                    key = (int(source_index), int(round(float(uv[0]) * 1_000_000.0)), int(round(float(uv[1]) * 1_000_000.0)))
                    mapped = unique.get(key)
                    if mapped is None:
                        mapped = len(remapped_sources); unique[key] = mapped
                        remapped_sources.append(int(source_index)); remapped_uvs.append((float(uv[0]), float(uv[1])))
                    remapped.append(mapped)
                render_source_indices = np.asarray(remapped_sources, dtype=np.uint32)
                transformed = source_positions[render_source_indices]
                index_rows = np.asarray(remapped, dtype=np.uint32).reshape((-1, 3))
                mesh_uvs = np.asarray(remapped_uvs, dtype=np.float32)
                authored_uv_meshes += 1
            else:
                render_source_indices = np.arange(source_count, dtype=np.uint32)
                transformed = source_positions
                index_rows = source_indices.reshape((-1, 3))
                minimum = source_positions.min(axis=0); maximum = source_positions.max(axis=0)
                span_x = max(float(maximum[0] - minimum[0]), 1.0e-6)
                span_z = max(float(maximum[2] - minimum[2]), 1.0e-6)
                mesh_uvs = np.stack((
                    (source_positions[:, 0] - minimum[0]) / span_x,
                    1.0 - (source_positions[:, 2] - minimum[2]) / span_z,
                ), axis=1)
            positions.append(transformed)
            # Preserve authored tiling and mirrored islands; clamping source UVs
            # would destroy both. Procedural projections remain in [0, 1].
            texture_coordinates.append(np.asarray(mesh_uvs, dtype=np.float32))
            triangles.append(index_rows + vertex_base)
            local_offsets = np.frombuffer(mesh["influence_offsets_u32"], dtype=np.uint32)[:source_count + 1]
            local_joints = np.frombuffer(mesh["joint_indices_u32"], dtype=np.uint32)
            local_weights = np.frombuffer(mesh["weights_f32"], dtype=np.float32)
            selected = render_source_indices.astype(np.int64, copy=False)
            selected_starts = local_offsets[selected].astype(np.int64, copy=False)
            selected_counts = (
                local_offsets[selected + 1].astype(np.int64, copy=False) - selected_starts
            )
            selected_prefix = np.cumsum(selected_counts, dtype=np.int64)
            selected_total = int(selected_prefix[-1]) if selected_prefix.size else 0
            if selected_total:
                selected_local_offsets = np.arange(selected_total, dtype=np.int64) - np.repeat(
                    selected_prefix - selected_counts, selected_counts,
                )
                selected_influences = np.repeat(selected_starts, selected_counts) + selected_local_offsets
                joint_indices.append(local_joints[selected_influences].astype(np.uint32, copy=True))
                weights.append(local_weights[selected_influences].astype(np.float32, copy=True))
            else:
                joint_indices.append(np.empty(0, dtype=np.uint32))
                weights.append(np.empty(0, dtype=np.float32))
            offsets.extend((selected_prefix + influence_base).tolist())
            vertex_base += len(render_source_indices)
            influence_base += selected_total
            maximum_influences = max(maximum_influences, int(mesh.get("max_influences_per_vertex", 0) or 0))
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
        return {
            "positions": combined_positions, "triangles": combined_triangles, "normals": normals,
            "uvs": np.concatenate(texture_coordinates),
            "offsets": np.asarray(offsets, dtype=np.uint32),
            "joint_indices": np.concatenate(joint_indices).astype(np.uint32),
            "weights": np.concatenate(weights).astype(np.float32),
            "influence_count": influence_base, "maximum_influences": maximum_influences,
            "authored_uv_meshes": authored_uv_meshes,
        }

    def geometry_path(stem: str, mesh_ids: list[str]) -> Path:
        # Previously published meshes belong to existing levels and are immutable.
        suffix = "_armature" if corrected.intersection(mesh_ids) else ""
        return destination / f"{stem}{suffix}.obj"

    def write_geometry(path: Path, label: str, assembled: dict[str, Any]) -> None:
        with path.open("w", encoding="ascii", newline="\n") as output:
            output.write(f"# Bundled John {label}\no {label}\n")
            for x, y, z in assembled["positions"]:
                output.write(f"v {x:.9g} {y:.9g} {z:.9g}\n")
            for x, y, z in assembled["normals"]:
                output.write(f"vn {x:.9g} {y:.9g} {z:.9g}\n")
            for u, v in assembled["uvs"]:
                output.write(f"vt {u:.9g} {v:.9g}\n")
            for a, b, c in assembled["triangles"] + 1:
                output.write(f"f {a}/{a}/{a} {b}/{b}/{b} {c}/{c}/{c}\n")

    def assemble_tearline(mesh_ids: list[str], *, segments: int = 32) -> dict[str, Any]:
        positions: list[tuple[float, float, float]] = []
        normals: list[tuple[float, float, float]] = []
        uvs: list[tuple[float, float]] = []
        triangles: list[tuple[int, int, int]] = []
        joint_indices: list[int] = []
        offsets = [0]
        weights: list[float] = []
        for mesh_id in mesh_ids:
            mesh = mesh_bindings[mesh_id]
            count = int(mesh["vertex_count"])
            raw = np.frombuffer(mesh["bind_vertices_f32"], dtype=np.float32).reshape((-1, 3))[:count]
            matrix = np.asarray(mesh.get("bind_geometry_matrix"), dtype=np.float64).reshape((4, 4))
            homogeneous = np.ones((count, 4), dtype=np.float64); homogeneous[:, :3] = raw
            transformed = (homogeneous @ matrix)[:, :3].astype(np.float32)
            center = transformed.mean(axis=0)
            radius_x = max(float(np.ptp(transformed[:, 0])) * 0.47, 1.0e-4)
            radius_z = max(float(np.ptp(transformed[:, 2])) * 0.43, 1.0e-4)
            front_y = float(transformed[:, 1].min()) - max(radius_x, radius_z) * 0.012
            local_joints = np.frombuffer(mesh["joint_indices_u32"], dtype=np.uint32)
            if local_joints.size == 0:
                raise ValueError(f"Eye mesh {mesh_id} has no skin influence for its tearline.")
            eye_joint = int(np.bincount(local_joints.astype(np.int64)).argmax())
            base = len(positions)
            for ring, thickness in enumerate((0.965, 1.0)):
                for index in range(segments + 1):
                    amount = index / float(segments)
                    angle = math.radians(190.0 + 160.0 * amount)
                    positions.append((
                        float(center[0] + math.cos(angle) * radius_x * thickness),
                        front_y,
                        float(center[2] + math.sin(angle) * radius_z * thickness),
                    ))
                    normals.append((0.0, -1.0, 0.0))
                    uvs.append((amount, float(ring)))
                    joint_indices.append(eye_joint); weights.append(1.0); offsets.append(len(joint_indices))
            stride = segments + 1
            for index in range(segments):
                inner = base + index; outer = base + stride + index
                triangles.extend(((inner, outer, inner + 1), (inner + 1, outer, outer + 1)))
        return {
            "positions": np.asarray(positions, dtype=np.float32),
            "triangles": np.asarray(triangles, dtype=np.uint32),
            "normals": np.asarray(normals, dtype=np.float32),
            "uvs": np.asarray(uvs, dtype=np.float32),
            "offsets": np.asarray(offsets, dtype=np.uint32),
            "joint_indices": np.asarray(joint_indices, dtype=np.uint32),
            "weights": np.asarray(weights, dtype=np.float32),
            "influence_count": len(joint_indices), "maximum_influences": 1,
        }

    def assemble_iris(mesh_ids: list[str], *, segments: int = 40) -> dict[str, Any]:
        """Create separate skinned iris discs so sclera and iris never share one material slot."""

        positions: list[tuple[float, float, float]] = []
        normals: list[tuple[float, float, float]] = []
        uvs: list[tuple[float, float]] = []
        triangles: list[tuple[int, int, int]] = []
        joint_indices: list[int] = []; weights: list[float] = []; offsets = [0]
        for mesh_id in mesh_ids:
            mesh = mesh_bindings[mesh_id]; count = int(mesh["vertex_count"])
            raw = np.frombuffer(mesh["bind_vertices_f32"], dtype=np.float32).reshape((-1, 3))[:count]
            matrix = np.asarray(mesh.get("bind_geometry_matrix"), dtype=np.float64).reshape((4, 4))
            homogeneous = np.ones((count, 4), dtype=np.float64); homogeneous[:, :3] = raw
            transformed = (homogeneous @ matrix)[:, :3].astype(np.float32)
            center = transformed.mean(axis=0)
            radius_x = max(float(np.ptp(transformed[:, 0])) * 0.22, 1.0e-4)
            radius_z = max(float(np.ptp(transformed[:, 2])) * 0.22, 1.0e-4)
            front_y = float(transformed[:, 1].min()) - max(radius_x, radius_z) * 0.025
            local_joints = np.frombuffer(mesh["joint_indices_u32"], dtype=np.uint32)
            if local_joints.size == 0:
                raise ValueError(f"Eye mesh {mesh_id} has no skin influence for its iris.")
            eye_joint = int(np.bincount(local_joints.astype(np.int64)).argmax())
            base = len(positions)
            positions.append((float(center[0]), front_y - max(radius_x, radius_z) * 0.025, float(center[2])))
            normals.append((0.0, -1.0, 0.0)); uvs.append((0.5, 0.5))
            joint_indices.append(eye_joint); weights.append(1.0); offsets.append(len(joint_indices))
            for index in range(segments + 1):
                angle = math.tau * index / float(segments)
                cos_value = math.cos(angle); sin_value = math.sin(angle)
                positions.append((
                    float(center[0] + cos_value * radius_x), front_y,
                    float(center[2] + sin_value * radius_z),
                ))
                normals.append((0.0, -1.0, 0.0))
                uvs.append((0.5 + cos_value * 0.5, 0.5 - sin_value * 0.5))
                joint_indices.append(eye_joint); weights.append(1.0); offsets.append(len(joint_indices))
            for index in range(segments):
                triangles.append((base, base + index + 2, base + index + 1))
        return {
            "positions": np.asarray(positions, dtype=np.float32),
            "triangles": np.asarray(triangles, dtype=np.uint32),
            "normals": np.asarray(normals, dtype=np.float32), "uvs": np.asarray(uvs, dtype=np.float32),
            "offsets": np.asarray(offsets, dtype=np.uint32),
            "joint_indices": np.asarray(joint_indices, dtype=np.uint32),
            "weights": np.asarray(weights, dtype=np.float32),
            "influence_count": len(joint_indices), "maximum_influences": 1,
        }

    surface_ids = set(_CHARACTER_SURFACE_MESHES) & selected
    body_ids = [mesh_id for mesh_id in manifest["included_meshes"] if mesh_id not in surface_ids]
    assembled_by_id = {"combined": assemble(body_ids)}
    geometry_by_id = {}
    surface_runtime_ids: dict[str, tuple[str, ...]] = {}
    surface_keys_by_runtime: dict[str, str] = {}
    surface_groups: dict[str, list[str]] = {}
    for mesh_id in manifest["included_meshes"]:
        if mesh_id in surface_ids:
            surface_groups.setdefault(_CHARACTER_SURFACE_MESHES[mesh_id], []).append(mesh_id)
    for surface_key, mesh_ids in surface_groups.items():
        runtime_id = f"surface_{surface_key}"
        surface_runtime_ids[runtime_id] = tuple(mesh_ids)
        surface_keys_by_runtime[runtime_id] = surface_key
        assembled_by_id[runtime_id] = assemble(
            mesh_ids, uv_mode="eye" if surface_key == "eye_iris" else "surface",
        )
        geometry_by_id[runtime_id] = geometry_path(f"John_{runtime_id}", mesh_ids)
        write_geometry(geometry_by_id[runtime_id], runtime_id, assembled_by_id[runtime_id])
    body = assembled_by_id["combined"]
    clothed = "pants_geo" in surface_ids and "surface_cloth_upper" in assembled_by_id
    if clothed:
        body["triangles"] = _john_outfit_body_faces(
            body, assembled_by_id["surface_cloth_upper"], binding["skeletons"][0],
        )
    geometry_by_id["combined"] = geometry_path("JohnClothed" if clothed else "JohnCombined", body_ids)
    write_geometry(geometry_by_id["combined"], "John", body)
    eye_meshes = surface_groups.get("eye_sclera") or []
    if eye_meshes:
        runtime_id = "surface_eye_iris"
        surface_runtime_ids[runtime_id] = tuple(eye_meshes)
        surface_keys_by_runtime[runtime_id] = "eye_iris"
        assembled_by_id[runtime_id] = assemble_iris(eye_meshes)
        geometry_by_id[runtime_id] = geometry_path("John_surface_eye_iris", eye_meshes)
        write_geometry(geometry_by_id[runtime_id], runtime_id, assembled_by_id[runtime_id])
        runtime_id = "surface_eye_cornea"
        surface_runtime_ids[runtime_id] = tuple(eye_meshes)
        surface_keys_by_runtime[runtime_id] = "eye_cornea"
        assembled_by_id[runtime_id] = assemble(eye_meshes, radial_scale=1.018, uv_mode="eye")
        geometry_by_id[runtime_id] = geometry_path("John_surface_eye_cornea", eye_meshes)
        write_geometry(geometry_by_id[runtime_id], runtime_id, assembled_by_id[runtime_id])
        runtime_id = "surface_tearline"
        surface_runtime_ids[runtime_id] = tuple(eye_meshes)
        surface_keys_by_runtime[runtime_id] = "tearline"
        assembled_by_id[runtime_id] = assemble_tearline(eye_meshes)
        geometry_by_id[runtime_id] = geometry_path("John_surface_tearline", eye_meshes)
        write_geometry(geometry_by_id[runtime_id], runtime_id, assembled_by_id[runtime_id])

    def binding_row(native_id: str, assembled: dict[str, Any]) -> dict[str, Any]:
        return {
            "native_id": native_id, "skeleton_id": manifest["skeleton_id"],
            "vertex_count": len(assembled["positions"]),
            "bind_vertices_f32": assembled["positions"].tobytes(), "bind_vertex_float_offset": 0,
            "influence_offsets_u32": assembled["offsets"].tobytes(), "influence_offset_offset": 0,
            "joint_indices_u32": assembled["joint_indices"].tobytes(), "joint_index_offset": 0,
            "weights_f32": assembled["weights"].tobytes(), "weight_float_offset": 0,
            "sparse_influence_count": assembled["influence_count"],
            "bind_geometry_matrix": [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                                     0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
            "deformation_mode": "linear_blend_skinning", "runtime_mode": "gpu_skinning",
            "max_influences_per_vertex": assembled["maximum_influences"],
        }

    geometry_by_id = {key: published / path.relative_to(destination) for key, path in geometry_by_id.items()}
    geometry = geometry_by_id["combined"]

    combined_binding = {
        "provider_id": DEFAULT_CHARACTER_PROVIDER,
        "contract_errors": [],
        "skeletons": deepcopy(binding["skeletons"]),
        "meshes": [binding_row(native_id, assembled) for native_id, assembled in assembled_by_id.items()],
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
    john_joint_ids = {
        str(row.get("name") or ""): f"{DEFAULT_CHARACTER_PROVIDER}::{str(row.get('native_id') or '')}"
        for row in combined_binding["skeletons"][0]["joints"]
    }
    corrective_name_map = _john_corrective_joint_name_map()
    missing_corrective_targets = sorted(set(corrective_name_map.values()) - set(john_joint_ids))
    if missing_corrective_targets:
        raise ValueError(
            "John is missing corrective face targets: " + ", ".join(missing_corrective_targets)
        )
    graph.metadata["facial_corrective_joint_map"] = {
        semantic: john_joint_ids[target]
        for semantic, target in corrective_name_map.items()
    }
    # Starter templates author their portable mannequin face before John is
    # selected. Remove that topology-specific deformer instead of carrying
    # mismatched 8,808-vertex shapes beside John's independently assembled skin.
    stale_deformers = [
        deformer_id for deformer_id, deformer in graph.deformers.items()
        if str(deformer.get("type") or "") == "blend_shape"
        and str(deformer.get("mesh_id") or "").startswith("tc_starter::")
    ]
    for deformer_id in stale_deformers:
        graph.deformers.pop(deformer_id, None)
    facial_rigs = graph.metadata.setdefault("facial_rigs", {})
    for rig_id, rig in list(facial_rigs.items()):
        if str(dict(rig).get("blend_shape_deformer_id") or "").startswith("tc_starter"):
            facial_rigs.pop(rig_id, None)
    john_morph_targets = _john_topology_morph_targets(
        assembled_by_id["combined"], list(combined_binding["skeletons"][0]["joints"]),
    )
    john_face_deformer = attach_blend_shape_deformer(
        graph, f"{DEFAULT_CHARACTER_PROVIDER}::combined",
        len(assembled_by_id["combined"]["positions"]), john_morph_targets,
        deformer_id="john_face_shapes",
    )
    attach_facs_facial_rig(
        graph, build_facs_facial_rig(
            blend_shape_deformer_id=john_face_deformer, rig_id="face_facs",
        ),
    )
    motion_library = _attach_baked_motion_library(document, destination, published)
    required = set(geometry_by_id.values())
    required.update(Path(path) for channels in surface_textures.values() for path in channels.values())
    required.update(Path(document.rig_graph.animation[take]["pose_cache"]["source"]) for take in _POSE_CACHE_ROLES)
    files = {path.relative_to(published).as_posix() for path in required}
    if files != {path.relative_to(destination).as_posix() for path in destination.rglob("*") if path.is_file()}:
        raise RuntimeError("Character files do not match the geometry, texture and animation bindings.")
    document.metadata["default_character"] = {
        "runtime_sources": {name: _sha256_file(destination / name) for name in sorted(files)},
        **_default_character_qualification(manifest, source, digest, native, binding),
        "geometry": str(geometry),
        "skin_binding": DEFAULT_CHARACTER_SKIN_ID, "motion_library": motion_library,
        "authored_uv_meshes": sum(int(row.get("authored_uv_meshes", 0)) for row in assembled_by_id.values()),
        "authored_uv_vertex_count": sum(len(row["uvs"]) for row in assembled_by_id.values()),
        "facial_morph_deformer": john_face_deformer,
        "facial_morph_target_count": len(john_morph_targets),
        "facial_morph_vertex_count": len(assembled_by_id["combined"]["positions"]),
        "surface_components": [
            {
                "mesh_ids": list(surface_runtime_ids[runtime_id]),
                "runtime_mesh_id": runtime_id,
                "geometry": str(geometry_by_id[runtime_id]),
                "skin_binding": f"{DEFAULT_CHARACTER_PROVIDER}::{manifest['skeleton_id']}::{runtime_id}",
                "surface": surface_keys_by_runtime[runtime_id],
            }
            for runtime_id in surface_runtime_ids
        ],
    }
    runtime = dict(document.metadata.get("runtime_world") or {})
    player = next((row for row in runtime.get("entities") or () if row.get("name") == "Player"), None)
    if player is None:
        raise ValueError("The template runtime has no Player entity")
    character_entities = [player] + [
        row for row in runtime.get("entities") or ()
        if row is not player and row.get("role") == "fighter_opponent"
    ]
    surface_profile = default_character_surface_material_set(quality=quality)
    surface_runtime = resolve_character_surface_runtime_profile(
        surface_profile, requested_quality=quality, platform=platform,
    )
    surface_profile.update({
        "cloth_upper": {
            "shading_model": "cloth", "roughness": 0.68, "sheen": 0.32,
        },
        "cloth_lower": {
            "shading_model": "cloth", "roughness": 0.72, "sheen": 0.22,
        },
        "leather": {
            "shading_model": "clear_coat", "roughness": 0.42,
            "clear_coat": 0.28, "clear_coat_roughness": 0.18,
        },
        "metal_accessory": {
            "shading_model": "clear_coat", "roughness": 0.20,
            "metallic": 0.75, "clear_coat": 0.30,
            "clear_coat_roughness": 0.12,
        },
        "nails": {
            "shading_model": "subsurface_profile", "roughness": 0.30,
            "subsurface_weight": 0.08, "clear_coat": 0.22,
            "clear_coat_roughness": 0.12,
        },
    })
    for character_entity in character_entities:
        character_entity["render"] = {
            "mesh": str(geometry), "skin_binding": DEFAULT_CHARACTER_SKIN_ID,
            "base_color": (
                [0.82, 0.67, 0.61]
                if character_entity.get("role") == "fighter_opponent" else [1.0, 1.0, 1.0]
            ),
            "base_color_texture": surface_textures["skin"]["base_color"],
            "normal_texture": surface_textures["skin"]["normal"],
            "roughness_texture": surface_textures["skin"]["roughness"],
            "wrinkle_forehead_texture": surface_textures["skin"]["wrinkle_forehead"],
            "wrinkle_eye_texture": surface_textures["skin"]["wrinkle_eye"],
            "wrinkle_mouth_texture": surface_textures["skin"]["wrinkle_mouth"],
            "roughness": 0.46, "presentation_variant": "john",
            "surface_role": "skin",
            "character_surface_quality": surface_runtime["quality"],
            "character_surface_fallback": surface_runtime["fallback_active"],
            "character_texture_limit": int(surface_runtime["texture_limit"]),
            "hide_inside_camera_owner": character_entity.get("name") == "Player",
            "shading_model": "subsurface_profile" if surface_runtime["subsurface"] != "baked_scatter" else "pbr",
            "subsurface_weight": 0.58 if surface_runtime["subsurface"] != "baked_scatter" else 0.0,
            "subsurface_color": [1.0, 0.42, 0.32], "clear_coat": 0.1,
            "clear_coat_roughness": 0.24,
            "micro_normal_strength": 0.42 if surface_runtime["micro_normal"] else 0.0,
            "detail_normal_strength": 0.68 if surface_runtime["micro_normal"] else 0.0,
            "skin_primary_specular": float(surface_profile["skin"].get("primary_specular", 0.32)),
            "skin_secondary_specular": float(surface_profile["skin"].get("secondary_specular", 0.14)),
            "skin_secondary_roughness": float(surface_profile["skin"].get("oil_roughness", 0.24)),
        }
        transform = character_entity.setdefault("transform", {})
        transform["scale"] = [0.01, 0.01, 0.01]
        authored_rotation = list(transform.get("rotation") or (0.0, 0.0, 0.0))
        while len(authored_rotation) < 3:
            authored_rotation.append(0.0)
        transform["rotation"] = [-90.0, float(authored_rotation[1]), float(authored_rotation[2])]
    component_colors = {
        "cloth_upper": [1.0, 1.0, 1.0], "cloth_lower": [1.0, 1.0, 1.0],
        "leather": [1.0, 1.0, 1.0], "metal_accessory": [0.42, 0.46, 0.52],
        "nails": [1.0, 1.0, 1.0],
        "eye_sclera": [1.0, 1.0, 1.0], "eye_iris": [1.0, 1.0, 1.0],
        "hair": [1.0, 1.0, 1.0], "eyelashes": [1.0, 1.0, 1.0],
        "eyebrows": [1.0, 1.0, 1.0], "gums": [1.0, 1.0, 1.0],
        "eye_cornea": [0.72, 0.86, 0.94],
        "tearline": [0.82, 0.93, 1.0],
        "teeth": [1.0, 1.0, 1.0], "tongue": [1.0, 1.0, 1.0],
    }
    component_entities: list[dict[str, Any]] = []
    for character_entity in character_entities:
        for runtime_id, source_mesh_ids in surface_runtime_ids.items():
            surface_key = surface_keys_by_runtime[runtime_id]
            profile = dict(surface_profile[surface_key])
            is_transmissive = surface_key in {"eye_cornea", "tearline", "saliva"}
            uses_hair = surface_key in {"hair", "eyelashes", "eyebrows"}
            shading_model = (
                "eye_cornea" if surface_key == "tearline"
                else str(profile.get("shading_model") or "pbr")
            )
            if is_transmissive and not surface_runtime["transparent_wet_surfaces"]:
                shading_model = "clear_coat"
            if uses_hair and not surface_runtime["strand_hair"]:
                shading_model = "pbr"
            render = {
                "mesh": str(geometry_by_id[runtime_id]),
                "skin_binding": f"{DEFAULT_CHARACTER_PROVIDER}::{manifest['skeleton_id']}::{runtime_id}",
                "base_color": component_colors[surface_key],
                "roughness": float(profile.get("roughness", 0.4)),
                "metallic": float(profile.get("metallic", 0.0)),
                "shading_model": shading_model,
                "subsurface_weight": float(profile.get("subsurface_weight", 0.0)),
                "subsurface_color": list(profile.get("dentin_color") or component_colors[surface_key]),
                "transmission": (
                    float(profile.get("transmission", 0.0))
                    if not is_transmissive or surface_runtime["transparent_wet_surfaces"] else 0.0
                ),
                "ior": float(profile.get("ior", profile.get("enamel_ior", 1.5))),
                "clear_coat": float(profile.get("clear_coat", 0.0)),
                "clear_coat_roughness": float(profile.get("clear_coat_roughness", 0.1)),
                "anisotropy": float(profile.get("anisotropy", 0.0)),
                "sheen": float(profile.get("sheen", 0.0)),
                "pupil_radius": float(profile.get("pupil_radius", 0.34)),
                "pupil_min_radius": float(profile.get("pupil_min", 0.16)),
                "pupil_max_radius": float(profile.get("pupil_max", 0.58)),
                "pupil_adaptation_speed": 2.5,
                "limbus_strength": float(profile.get("limbus_strength", 0.0)),
                "iris_parallax": float(profile.get("iris_parallax", 0.0)),
                "caustic_strength": float(profile.get("caustic_strength", 0.0)),
                "surface_role": surface_key,
                "character_surface_quality": surface_runtime["quality"],
                "character_surface_fallback": surface_runtime["fallback_active"],
                "character_texture_limit": int(surface_runtime["texture_limit"]),
                "presentation_variant": "john_character_surface",
                "hide_inside_camera_owner": character_entity.get("name") == "Player",
                # Thin/transmissive and intra-oral surfaces receive useful shadowing
                # from the head but should not each render a dedicated shadow draw.
                "casts_shadow": surface_key not in {
                    "eye_sclera", "eye_iris", "eye_cornea", "tearline", "teeth", "tongue", "gums", "nails",
                },
                "maximum_draw_distance": {
                    "tearline": 15.0, "teeth": 22.0, "tongue": 22.0,
                    "eye_cornea": 36.0, "eye_iris": 48.0, "eye_sclera": 48.0,
                    "eyelashes": 42.0, "eyebrows": 55.0, "gums": 22.0, "hair": 80.0,
                    "nails": 28.0, "metal_accessory": 45.0,
                    # Clothing substitutes for the covered skin and must stay
                    # visible at the same distances as the main body.
                    "leather": 100.0, "cloth_upper": 0.0 if clothed else 120.0,
                    "cloth_lower": 0.0 if clothed else 120.0,
                }.get(surface_key, 0.0),
            }
            textures = surface_textures.get(surface_key, {})
            if textures:
                render.update({
                    "base_color_texture": textures.get("base_color", ""),
                    "normal_texture": textures.get("normal", ""),
                    "roughness_texture": textures.get("roughness", ""),
                })
            owner = character_entity.get("entity_id") or character_entity["name"]
            identity = f"character_surface\0{owner}\0{runtime_id}"
            component_entities.append({
                "entity_id": "actor_" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:32],
                "name": f"{character_entity['name']}__{runtime_id}",
                "role": "character_surface_component", "owner": character_entity["name"],
                "transform": deepcopy(character_entity["transform"]), "render": render,
            })
    runtime.setdefault("entities", []).extend(component_entities)
    runtime["default_character_id"] = DEFAULT_CHARACTER_ID
    document.metadata["runtime_world"] = runtime
    return {"blobs": blobs, "geometry": str(geometry), "skin_binding": DEFAULT_CHARACTER_SKIN_ID}


__all__ = [
    "DEFAULT_CHARACTER_ID", "DEFAULT_CHARACTER_PROVIDER", "DEFAULT_CHARACTER_SKIN_ID",
    "attach_default_character", "build_default_character_native_cache",
    "load_default_character_manifest", "qualify_default_character",
]
