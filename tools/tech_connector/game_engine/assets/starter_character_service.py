"""Generate an original TC starter mannequin with production-style character assets."""

from __future__ import annotations

import array
from dataclasses import asdict, dataclass
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

from tech_connector.game_engine.authoring.tc_animation_take_service import create_take, set_keyframe
from tech_connector.game_engine.authoring.tc_rig_template_service import expanded_tc_rig_template_joints
from tech_connector.game_engine.authoring.facs_facial_rig_service import (
    FACSControl, FACSOutput, attach_facs_facial_rig, build_facs_facial_rig,
    default_facs_controls,
)
from tech_connector.game_engine.authoring.facial_corrective_joint_service import (
    default_facial_corrective_joints,
)
from tech_connector.game_engine.deformation.blend_shape import (
    attach_blend_shape_deformer,
    blend_shape_target_from_dict,
)
from tech_connector.game_engine.scene.federated_scene_service import FederatedSceneDocument

from .asset_metadata_service import _write_asset_json as _write_asset_json  # historical module export
from tech_connector.services.project_edit.publication import write_reviewed_file
from .asset_database_service import AssetDatabase
from .asset_operations_service import AssetOperationReceipt, AssetOperationsService
from .asset_type_registry import AssetTypeRegistry, builtin_asset_type_registry
from .character_asset_service import generate_bone_lods, recommended_mesh_lods
from .physics_asset_service import automatic_physics_asset


STARTER_CHARACTER_SCHEMA = "tech_connector.starter_character.v4"
STARTER_PROVIDER_ID = "tc_starter"
STARTER_SKELETON_NATIVE_ID = "tc_starter_biped"
STARTER_MESH_NATIVE_ID = "tc_starter_mannequin"
STARTER_SKIN_RUNTIME_ID = f"{STARTER_PROVIDER_ID}::{STARTER_SKELETON_NATIVE_ID}::{STARTER_MESH_NATIVE_ID}"
STARTER_ALBEDO_SOURCE = Path(__file__).with_name("builtin") / "starter_character" / "tc_starter_mannequin_albedo_v1.png"


@dataclass(frozen=True)
class StarterCharacterReceipt:
    skeleton_asset_id: str
    skeletal_mesh_asset_id: str
    skin_binding_asset_id: str
    material_asset_id: str
    texture_asset_id: str
    ik_rig_asset_id: str
    control_rig_asset_id: str
    physics_asset_id: str
    mesh_source_path: str
    texture_source_path: str
    vertex_count: int
    triangle_count: int
    bone_count: int
    presentation_variant: str
    created_asset_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"schema": STARTER_CHARACTER_SCHEMA, **asdict(self)}


@dataclass(frozen=True)
class StarterCharacterGeometry:
    vertices: tuple[tuple[float, float, float], ...]
    triangles: tuple[tuple[int, int, int], ...]
    normals: tuple[tuple[float, float, float], ...]
    uvs: tuple[tuple[float, float], ...]
    influences: tuple[tuple[tuple[int, float], ...], ...]
    joint_ids: tuple[str, ...]


def _texture_settings():
    return {"color_space": "srgb", "generate_mips": True, "compression": "color", "max_size": 2048}


def _starter_skeleton_properties(bones):
    return {
        "bones": bones,
        "sockets": [
            {"name": "weapon_r", "bone": "tc_r_hand", "transform": {"position": [0.08, 0.0, 0.0]}},
            {"name": "weapon_l", "bone": "tc_l_hand", "transform": {"position": [-0.08, 0.0, 0.0]}},
            {"name": "camera_head", "bone": "tc_head", "transform": {"position": [0.0, 0.08, 0.04]}},
        ],
        "retarget_pose": {"name": "TC_A_Pose", "forward_axis": "+Z", "up_axis": "+Y"},
        "preserve_bones": [
            "tc_root", "tc_hips", "tc_head", "tc_l_hand", "tc_r_hand", "tc_l_ankle", "tc_r_ankle",
        ],
        "template_id": "tc_biped_v1",
    }


def _starter_material_properties(variant, texture_id):
    return {
        # Pixel presentation is an unlit material plus palette/pixel-snap
        # metadata. "toon" is a presentation lighting mode, not a
        # cookable material shading model.
        "shading_model": "unlit" if variant == "pixel_8bit" else "subsurface_profile",
        "base_color": "#287fc2", "roughness": 0.48, "metalness": 0.02,
        "subsurface_color": "#ff9b88", "subsurface_weight": 0.32,
        "clear_coat": 0.12, "clear_coat_roughness": 0.24, "sheen": 0.08,
        "scatter_radius_mm": [1.2, 0.55, 0.28],
        "melanin": 0.34, "hemoglobin": 0.42, "vascularity": 0.18,
        "micro_normal_strength": 0.22, "detail_normal_strength": 0.35,
        "dual_lobe_specular": [0.62, 0.38],
        "wrinkle_driver_source": "facs_facial_rig",
        "surface_profile": "tc_skin_balanced_v1",
        "palette": ["#10283d", "#287fc2", "#7dc8f5", "#f0f5f7"] if variant == "pixel_8bit" else [],
        "pixel_snap": variant == "pixel_8bit", "two_sided": False,
        "base_color_texture": texture_id,
        "texture_mapping": {"mode": "triplanar", "scale": 2.6, "blend_sharpness": 5.0},
    }


def _starter_ik_rig_properties(bones, skeleton_id, ik_chains):
    return {
        "skeleton_id": skeleton_id, "retarget_root": "tc_hips", "chains": ik_chains,
        "skeleton_bones": bones,
        "goals": [
            {"name": str(chain["goal"]), "chain": str(chain["name"]), "space": "world"}
            for chain in ik_chains
        ],
    }


def _starter_control_rig_properties(skeleton_id):
    return {
        "skeleton_id": skeleton_id,
        "controls": _starter_controls(),
        "variables": {
            "foot_ik_weight": {"type": "float", "default": 1.0},
            "look_at_weight": {"type": "float", "default": 0.0},
            "face_weight": {"type": "float", "default": 1.0},
        },
        "graph": {
            "nodes": [
                {"id": "BodyControls", "title": "Body and IK Controls", "opcode": "control"},
                {"id": "FaceControls", "title": "Face Controls", "opcode": "control"},
                {"id": "OutputPose", "title": "Output Pose", "opcode": "output_pose"},
            ],
            "connections": [
                {"source": "BodyControls", "target": "OutputPose"},
                {"source": "FaceControls", "target": "OutputPose"},
            ],
        },
        "lod_policy": {
            "minimum_lod": 0,
            "disabled_nodes": {"2": ["FaceControls"], "3": ["FaceControls", "BodyControls"]},
        },
    }


def _starter_mesh_properties(skeleton_id, material_id, bones, geometry, variant, mesh_source):
    return {
        "skeleton_id": skeleton_id, "skin_binding_id": "",
        "source_geometry": str(mesh_source),
        "sections": [{
            "id": "body", "material_slot": "StarterBody", "material_id": material_id,
            "visible": True,
        }],
        "lods": recommended_mesh_lods(4 if variant == "standard" else 3),
        "bone_lods": generate_bone_lods(
            bones, count=4 if variant == "standard" else 3,
            preserve_bones=["tc_root", "tc_hips", "tc_head", "tc_l_hand", "tc_r_hand"],
        ),
        "performance_profile": "mobile" if variant == "pixel_8bit" else "balanced",
        "bounds": {"minimum": [-1.12, -0.02, -0.34], "maximum": [1.12, 1.94, 0.40]},
        "presentation_variants": {
            "standard": {"mesh": str(mesh_source), "material": "builtin:starter_mannequin"},
            "pixel_8bit": {"mesh": str(mesh_source), "material": "builtin:starter_mannequin_pixel", "vertex_snap": 0.015625},
            "side_2_5d": {"mesh": str(mesh_source), "material": "builtin:starter_mannequin", "plane_axis": "z"},
        },
        "active_presentation_variant": variant,
        "geometry_channels": {"positions": True, "normals": True, "uv0": True, "tangents": "cook"},
        "deformation_quality": "smooth_four_influence",
        "morph_targets": _starter_face_morph_targets(geometry),
    }


def _starter_binding_properties(mesh_id, skeleton_id, bones, geometry, variant, mesh_source):
    return {
        "mesh_id": mesh_id, "skeleton_id": skeleton_id,
        "influences": [
            {"id": bone["id"], "name": bone["id"], "parent": bone["parent"]}
            for bone in bones
        ],
        "vertex_weights": [
            {
                "vertex_index": index,
                "weights": {geometry.joint_ids[joint_index]: weight for joint_index, weight in influences},
            }
            for index, influences in enumerate(geometry.influences)
        ],
        "max_influences": 4, "normalize": True,
        "topology": {"vertex_count": len(geometry.vertices), "triangle_count": len(geometry.triangles), "source": str(mesh_source)},
        "performance_profile": "mobile" if variant == "pixel_8bit" else "balanced",
        "weight_profiles": {
            "smooth_default": {"maximum_influences": 4, "source": "generated_v4"},
            "mobile": {"maximum_influences": 2, "source": "derived_at_cook"},
        },
    }


def _starter_physics_properties(skeleton_id, mesh_id, physics_setup):
    return {
        "skeleton_id": skeleton_id, "skeletal_mesh_id": mesh_id,
        "preset": "balanced", "bodies": physics_setup.bodies,
        "constraints": physics_setup.constraints,
        "animation_binding": physics_setup.animation_binding,
        "physical_animation": {"enabled": True, "blend": 0.0, "recovery_seconds": 0.35},
        "solver": {"iterations": 8, "substeps": 2},
    }


def _starter_request(name="TC_Starter_Mannequin", visual_style="stylized_pbr", dimensionality="3d",
                     folder="Assets/Characters/Starter"):
    return _safe_name(name), _presentation_variant(visual_style, dimensionality), Path(folder)


def _plan_starter(review, params):
    """Reserve all sibling identities, including the mesh/skin backlink, before writing."""
    from .asset_schema_service import merge_asset_properties, merge_import_settings
    from .asset_batch_readback import _key
    from tech_connector.services.state_inspection import _project_target

    name, variant, folder = _starter_request(**params)
    registry = builtin_asset_type_registry()

    def destination(group, filename):
        return _project_target(review.root, str(review.root / folder / group / filename))

    mesh_source = destination("Source", f"{name}_{variant}.obj")
    texture = destination("Textures", STARTER_ALBEDO_SOURCE.name)
    source = STARTER_ALBEDO_SOURCE.resolve(strict=True)
    texture_data = source.read_bytes()
    settings = merge_import_settings("tc.texture", _texture_settings())
    metadata = {"import_source": str(source), "import_source_modified_ns": source.stat().st_mtime_ns,
                "importer_settings": settings}
    roles = {
        "skeleton": ("Rig", "SK", "tc.skeleton"),
        "material": ("Materials", "M", "tc.material"),
        "ik": ("Rig", "IK", "tc.ik_rig"),
        "control": ("Rig", "CR", "tc.control_rig"),
        "skin": ("Mesh", "SKIN", "tc.skin_binding"),
        "mesh": ("Mesh", "SKM", "tc.skeletal_mesh"),
        "physics": ("Physics", "PHYS", "tc.physics_asset"),
    }
    paths = {role: destination(group, prefix + "_" + name + registry.require(kind).extensions[0])
             for role, (group, prefix, kind) in roles.items()}
    ids = {role: _key(review.publication, path) for role, path in paths.items()}
    ids["texture"] = review.reserve_import(texture, "tc.texture", texture_data, metadata)
    rows = expanded_tc_rig_template_joints() + _starter_facial_corrective_rows()
    bones = _skeleton_bones(rows)
    geometry = generate_starter_mannequin_geometry()
    review.sources[mesh_source] = _obj_bytes(geometry, variant)
    physics = automatic_physics_asset(
        _physics_joint_graph(rows), root_joint="tc_hips", preset="balanced", include_leaf_joints=False)
    skeleton = ids["skeleton"]
    values = {
        "skeleton": _starter_skeleton_properties(bones),
        "material": _starter_material_properties(variant, ids["texture"]),
        "ik": _starter_ik_rig_properties(bones, skeleton, _starter_ik_chains()),
        "control": _starter_control_rig_properties(skeleton),
        "mesh": _starter_mesh_properties(skeleton, ids["material"], bones, geometry, variant, mesh_source),
        "skin": _starter_binding_properties(ids["mesh"], skeleton, bones, geometry, variant, mesh_source),
        "physics": _starter_physics_properties(skeleton, ids["mesh"], physics),
    }
    values["mesh"]["skin_binding_id"] = ids["skin"]
    edges = {
        "skeleton": [], "material": [(ids["texture"], "base_color")],
        "ik": [(skeleton, "skeleton")], "control": [(skeleton, "skeleton")], "skin": [(skeleton, "skeleton")],
        "mesh": [(skeleton, "skeleton"), (ids["skin"], "skin_binding"), (ids["material"], "material")],
        "physics": [(skeleton, "skeleton"), (ids["mesh"], "skeletal_mesh")],
    }
    for role, path in paths.items():
        kind = roles[role][2]
        doc = {"type_id": kind, "name": roles[role][1] + "_" + name,
               "schema": "tech_connector.asset." + kind[3:] + ".v1",
               "properties": merge_asset_properties(kind, values[role])}
        review.documents[path] = (doc, {}, sorted(edges[role]))
    # Keep the established receipt order even though the skin is registered before the mesh.
    order = ["skeleton", "texture", "material", "ik", "control", "mesh", "skin", "physics"]
    if texture not in review.documents:
        order.remove("texture")
    return StarterCharacterReceipt(
        skeleton, ids["mesh"], ids["skin"], ids["material"], ids["texture"], ids["ik"],
        ids["control"], ids["physics"], str(mesh_source), str(texture), len(geometry.vertices),
        len(geometry.triangles), len(bones), variant, tuple(ids[role] for role in order),
    )


class StarterCharacterService:
    def __init__(
        self,
        project_root: str | Path,
        database: AssetDatabase,
        registry: AssetTypeRegistry | None = None,
    ) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.database = database
        self.registry = registry or builtin_asset_type_registry()
        self.operations = AssetOperationsService(self.project_root, database, self.registry)

    def create(
        self,
        name: str = "TC_Starter_Mannequin",
        *,
        visual_style: str = "stylized_pbr",
        dimensionality: str = "3d",
        folder: str | Path = "Assets/Characters/Starter",
    ) -> StarterCharacterReceipt:
        from tech_connector.services.state_inspection import _file_identity, _project_target
        from ..integration.native_editor_undo_service import NativeEditorUndoJournal
        from ..integration.native_editor_operation_service import NativeRollbackIncomplete, _confirmed_assets

        from .asset_batch_readback import active_review, publish
        review = active_review("create_starter_character", self.project_root)
        if review:
            if _starter_request(name, visual_style, dimensionality, folder) != _starter_request(**review.params):
                raise ValueError("The character or its presentation changed after review.")
            publish(self.database, review.documents)
            return review.character

        safe_name = _safe_name(name)
        _project_target(self.project_root, str(self.project_root / folder / "Source" / "character.obj"))
        rows = expanded_tc_rig_template_joints() + _starter_facial_corrective_rows()
        bones = _skeleton_bones(rows)
        geometry = generate_starter_mannequin_geometry()
        variant = _presentation_variant(visual_style, dimensionality)
        mesh_source = self.project_root / Path(folder) / "Source" / f"{safe_name}_{variant}.obj"
        if mesh_source.exists():
            raise FileExistsError(mesh_source)
        mesh_bytes = _write_obj(mesh_source, geometry, variant)
        mesh_identity = _file_identity(mesh_source)
        journal = NativeEditorUndoJournal(self.project_root, self.database)
        before = set(self.database.asset_ids())
        checkpoint = journal.begin("native.create_starter_character", {"name": safe_name})
        outer = getattr(self.database._capture, "assets", None)
        created: list[str] = []
        with self.database.track_registrations() as registrations:
            try:
                receipt = self._create_character_assets(safe_name, rows, bones, geometry, variant, folder, mesh_source, created)
                if mesh_identity != _file_identity(mesh_source) or mesh_source.read_bytes() != mesh_bytes:
                    raise RuntimeError("The starter mesh was replaced during character creation.")
                _, owned = _confirmed_assets(journal, registrations, before)
                if owned != set(created):
                    raise RuntimeError("Starter registrations do not match the new assets.")
            except Exception as exc:
                try:
                    if mesh_identity != _file_identity(mesh_source):
                        raise RuntimeError("The starter mesh was edited outside this operation.")
                    self._remove_created_assets(created, checkpoint=checkpoint, registrations=registrations,
                                                before=before, journal=journal)
                    write_reviewed_file(mesh_source, mesh_bytes, None)
                except Exception as conflict:
                    raise NativeRollbackIncomplete(
                        f"Starter character changed during creation. Inspect checkpoint {checkpoint}: {conflict}"
                    ) from exc
                journal.discard(checkpoint)
                raise
        if outer is not None:
            outer.include(registrations)
            outer.created_sources[str(mesh_source)] = {
                "sha256": hashlib.sha256(mesh_bytes).hexdigest(), "identity": list(mesh_identity),
            }
        journal.discard(checkpoint)
        return receipt

    def _create_character_assets(self, safe_name, rows, bones, geometry, variant, folder, mesh_source, created):
        skeleton = self.operations.create_asset(
            "tc.skeleton", f"SK_{safe_name}", folder=Path(folder) / "Rig",
            properties=_starter_skeleton_properties(bones),
        )
        created.append(skeleton.asset_id)
        texture, texture_created = self._shared_starter_texture(Path(folder) / "Textures")
        if texture_created:
            created.append(texture.asset_id)
        material = self.operations.create_asset(
            "tc.material", f"M_{safe_name}", folder=Path(folder) / "Materials",
            properties=_starter_material_properties(variant, texture.asset_id),
        )
        created.append(material.asset_id)
        self.database.set_dependencies(material.asset_id, [(texture.asset_id, "base_color")])
        ik_chains = _starter_ik_chains()
        ik_rig = self.operations.create_asset(
            "tc.ik_rig", f"IK_{safe_name}", folder=Path(folder) / "Rig",
            properties=_starter_ik_rig_properties(bones, skeleton.asset_id, ik_chains),
        )
        created.append(ik_rig.asset_id)
        self.database.set_dependencies(ik_rig.asset_id, [(skeleton.asset_id, "skeleton")])
        control_rig = self.operations.create_asset(
            "tc.control_rig", f"CR_{safe_name}", folder=Path(folder) / "Rig",
            properties=_starter_control_rig_properties(skeleton.asset_id),
        )
        created.append(control_rig.asset_id)
        self.database.set_dependencies(control_rig.asset_id, [(skeleton.asset_id, "skeleton")])
        mesh = self.operations.create_asset(
            "tc.skeletal_mesh", f"SKM_{safe_name}", folder=Path(folder) / "Mesh",
            properties=_starter_mesh_properties(skeleton.asset_id, material.asset_id, bones, geometry, variant, mesh_source),
        )
        created.append(mesh.asset_id)
        binding = self.operations.create_asset(
            "tc.skin_binding", f"SKIN_{safe_name}", folder=Path(folder) / "Mesh",
            properties=_starter_binding_properties(mesh.asset_id, skeleton.asset_id, bones, geometry, variant, mesh_source),
        )
        created.append(binding.asset_id)
        self.database.set_dependencies(binding.asset_id, [(skeleton.asset_id, "skeleton")])
        _update_properties(self.database, mesh.asset_id, {"skin_binding_id": binding.asset_id})
        self.database.set_dependencies(mesh.asset_id, [
            (skeleton.asset_id, "skeleton"), (binding.asset_id, "skin_binding"),
            (material.asset_id, "material"),
        ])
        physics_setup = automatic_physics_asset(
            _physics_joint_graph(rows), root_joint="tc_hips", preset="balanced", include_leaf_joints=False,
        )
        physics = self.operations.create_asset(
            "tc.physics_asset", f"PHYS_{safe_name}", folder=Path(folder) / "Physics",
            properties=_starter_physics_properties(skeleton.asset_id, mesh.asset_id, physics_setup),
        )
        created.append(physics.asset_id)
        self.database.set_dependencies(physics.asset_id, [
            (skeleton.asset_id, "skeleton"), (mesh.asset_id, "skeletal_mesh"),
        ])
        return StarterCharacterReceipt(
            skeleton.asset_id, mesh.asset_id, binding.asset_id,
            material.asset_id, texture.asset_id, ik_rig.asset_id, control_rig.asset_id,
            physics.asset_id, str(mesh_source), str(texture.destination_path),
            len(geometry.vertices), len(geometry.triangles), len(bones), variant,
            tuple(created),
        )

    def _remove_created_assets(self, created: list[str], *, checkpoint=None, registrations=None, before=None, journal=None) -> None:
        """Rollback only the exact registrations made by this creation."""
        from ..integration.native_editor_operation_service import _confirmed_assets

        if not checkpoint or journal is None or registrations is None or before is None:
            raise ValueError("Starter rollback requires the original registration evidence.")
        states, owned = _confirmed_assets(journal, registrations, before)
        if owned != set(created) or owned != set(states):
            raise RuntimeError("Unconfirmed starter asset registration. Preserve the files for inspection.")
        if owned:
            journal.commit(checkpoint, created=owned, expected_states=states)
            journal.undo(checkpoint, rollback=True)

    def _shared_starter_texture(self, folder: Path) -> tuple[AssetOperationReceipt, bool]:
        """Import once, then reuse the immutable built-in texture by content hash."""
        destination = (self.project_root / folder / STARTER_ALBEDO_SOURCE.name).resolve()
        existing = self.database.asset_for_path(destination) if destination.is_file() else None
        if destination.is_file():
            source_hash = hashlib.sha256(STARTER_ALBEDO_SOURCE.read_bytes()).hexdigest()
            destination_hash = hashlib.sha256(destination.read_bytes()).hexdigest()
            if source_hash != destination_hash:
                raise ValueError(
                    f"Shared starter texture was modified and will not be overwritten: {destination}"
                )
            if existing is not None:
                if existing.asset_type != "tc.texture":
                    raise ValueError(
                        f"Shared starter texture is registered as {existing.asset_type}, expected tc.texture: {destination}"
                    )
                return AssetOperationReceipt(
                    "reuse_import", existing.asset_id, existing.asset_type,
                    str(STARTER_ALBEDO_SOURCE), str(destination), (),
                    "Reused the content-identical shared starter texture.",
                ), False
        receipt = self.operations.import_asset(
            STARTER_ALBEDO_SOURCE, folder=folder, type_id="tc.texture",
            conflict_policy="error",
            importer_settings=_texture_settings(),
        )
        return receipt, True

    def attach_to_level(
        self,
        document: FederatedSceneDocument,
        receipt: StarterCharacterReceipt | None = None,
    ) -> dict[str, bytes]:
        body_rows = expanded_tc_rig_template_joints()
        rows = body_rows + _starter_facial_corrective_rows()
        geometry = generate_starter_mannequin_geometry()
        # Facial corrective joints have their own anatomical local offsets.
        # Include them when authoring inverse bind matrices; collapsing every
        # correction pivot to the head makes rotations and volume preservation
        # visually incorrect even though the driver graph itself is valid.
        world_positions = _world_joint_positions(rows)
        head_position = world_positions["tc_head"]
        inverse_matrices = array.array("f")
        for row in rows:
            x, y, z = world_positions.get(str(row["id"]), head_position)
            inverse_matrices.extend((1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, -x, -y, -z, 1))
        influence_offsets = array.array("I", [0])
        joint_indices = array.array("I")
        weights = array.array("f")
        for influences in geometry.influences:
            for joint_index, weight in influences:
                joint_indices.append(joint_index)
                weights.append(weight)
            influence_offsets.append(len(joint_indices))
        binding = {
            "provider_id": STARTER_PROVIDER_ID,
            "skeletons": [{
                "native_id": STARTER_SKELETON_NATIVE_ID,
                "joints": [
                    {
                        "native_id": str(row["id"]), "name": str(row["id"]),
                        "parent_native_id": str(row.get("parent") or ""),
                    }
                    for row in rows
                ],
                "inverse_bind_matrices_f32": inverse_matrices,
            }],
            "meshes": [{
                "native_id": STARTER_MESH_NATIVE_ID, "skeleton_id": STARTER_SKELETON_NATIVE_ID,
                "deformation_mode": "linear_blend_skinning", "runtime_mode": "skeletal",
                "vertex_count": len(geometry.vertices),
                "bind_vertices_f32": array.array("f", [value for vertex in geometry.vertices for value in vertex]),
                "influence_offsets_u32": influence_offsets,
                "joint_indices_u32": joint_indices,
                "weights_f32": weights,
                "sparse_influence_count": len(joint_indices), "max_influences_per_vertex": 4,
            }],
        }
        blobs = document.rig_graph.merge_deformation_binding(binding)
        face_targets = tuple(
            blend_shape_target_from_dict(value) for value in _starter_face_morph_targets(geometry)
        )
        attach_blend_shape_deformer(
            document.rig_graph, f"{STARTER_PROVIDER_ID}::{STARTER_MESH_NATIVE_ID}",
            len(geometry.vertices), face_targets, deformer_id="tc_starter_face_shapes",
        )
        starter_facs_overrides = (
            FACSControl("jaw_open", "Jaw Drop", "AU26", "jaw", outputs=(FACSOutput("jaw_open", combine="replace"),)),
            FACSControl("smile_L", "Lip Corner Puller Left", "AU12", "mouth", "left", outputs=(FACSOutput("smile", combine="max"),)),
            FACSControl("smile_R", "Lip Corner Puller Right", "AU12", "mouth", "right", outputs=(FACSOutput("smile", combine="max"),)),
            FACSControl("blink_L", "Eyes Closed Left", "AU43", "eye", "left", outputs=(FACSOutput("blink_l", combine="replace"),)),
            FACSControl("blink_R", "Eyes Closed Right", "AU43", "eye", "right", outputs=(FACSOutput("blink_r", combine="replace"),)),
            FACSControl("inner_brow_raise_L", "Inner Brow Raiser Left", "AU1", "brow", "left", outputs=(FACSOutput("brow_raise_l", combine="replace"),)),
            FACSControl("inner_brow_raise_R", "Inner Brow Raiser Right", "AU1", "brow", "right", outputs=(FACSOutput("brow_raise_r", combine="replace"),)),
            FACSControl("viseme_aa", "Speech AA", "VISEME_AA", "mouth", outputs=(FACSOutput("viseme_aa", combine="replace"),)),
            FACSControl("viseme_ee", "Speech EE", "VISEME_EE", "mouth", outputs=(FACSOutput("viseme_ee", combine="replace"),)),
            FACSControl("viseme_ih", "Speech IH", "VISEME_IH", "mouth", outputs=(FACSOutput("viseme_ih", combine="replace"),)),
            FACSControl("viseme_oh", "Speech OH", "VISEME_OH", "mouth", outputs=(FACSOutput("viseme_oh", combine="replace"),)),
            FACSControl("viseme_ou", "Speech OU", "VISEME_OU", "mouth", outputs=(FACSOutput("viseme_ou", combine="replace"),)),
        )
        override_ids = {control.control_id for control in starter_facs_overrides}
        starter_facs_controls = starter_facs_overrides + tuple(
            control for control in default_facs_controls() if control.control_id not in override_ids
        )
        attach_facs_facial_rig(document.rig_graph, build_facs_facial_rig(
            controls=starter_facs_controls,
            blend_shape_deformer_id="tc_starter_face_shapes",
            correctives=(
                {"corrective_id": "smile_blink_l", "target_id": "corr_smile_blink_l",
                 "center": {"smile_L": 1.0, "blink_L": 1.0}, "radius": 0.45, "gain": 0.65},
                {"corrective_id": "smile_blink_r", "target_id": "corr_smile_blink_r",
                 "center": {"smile_R": 1.0, "blink_R": 1.0}, "radius": 0.45, "gain": 0.65},
            ),
        ))
        _author_starter_locomotion_clips(document)
        _refine_starter_grounded_motion(document)
        return blobs


def generate_starter_mannequin_geometry(rows: list[dict[str, Any]] | None = None) -> StarterCharacterGeometry:
    if rows is None:
        return _cached_starter_geometry()
    return _generate_starter_geometry(list(rows))


@lru_cache(maxsize=1)
def _cached_starter_geometry() -> StarterCharacterGeometry:
    return _generate_starter_geometry(expanded_tc_rig_template_joints())


def _starter_facial_corrective_rows() -> list[dict[str, Any]]:
    """Expose the portable corrective rig as real starter-skeleton joints."""
    return [
        {
            "id": joint.joint_id,
            "parent": "tc_head" if joint.parent_id == "head" else joint.parent_id,
            "slot": f"facial_corrective_{joint.region}",
            # Template rows are centimetres; the portable face contract is metres.
            "t": tuple(float(value) * 100.0 for value in joint.bind_translation),
        }
        for joint in default_facial_corrective_joints()
    ]


def _facial_corrective_influence(vertex: tuple[float, float, float]) -> str:
    x, y, z = vertex
    if z <= 0.085 or y <= 1.54:
        return ""
    suffix = "l" if x >= 0.0 else "r"
    absolute_x = abs(x)
    if y >= 1.755:
        return f"brow_{'outer' if absolute_x > 0.075 else 'inner'}_{suffix}_corrective"
    if y >= 1.69:
        return f"{'upper_lid' if y >= 1.725 else 'lower_lid'}_{suffix}_corrective"
    if y >= 1.655:
        return f"{'lip_corner' if absolute_x > 0.075 else 'upper_lip'}_{suffix}_corrective"
    if y >= 1.605:
        return f"{'lip_corner_volume' if absolute_x > 0.075 else 'lower_lip'}_{suffix}_corrective"
    return f"jawline_{suffix}_corrective"


def _generate_starter_geometry(rows: list[dict[str, Any]]) -> StarterCharacterGeometry:
    body_joint_ids = tuple(str(row["id"]) for row in rows)
    facial_joint_ids = tuple(joint.joint_id for joint in default_facial_corrective_joints())
    joint_ids = body_joint_ids + tuple(value for value in facial_joint_ids if value not in body_joint_ids)
    joint_index = {value: index for index, value in enumerate(joint_ids)}
    # Overlapping anisotropic capsules form one connected, watertight implicit
    # surface. Each primitive also provides a semantic skinning influence.
    primitives = (
        ((0.0, 0.92, 0.0), (0.0, 1.10, 0.0), (0.22, 0.17, 0.15), "tc_hips"),
        ((0.0, 1.04, 0.0), (0.0, 1.31, 0.0), (0.205, 0.17, 0.145), "tc_spine_01"),
        ((0.0, 1.25, 0.0), (0.0, 1.47, 0.0), (0.285, 0.18, 0.16), "tc_spine_03"),
        ((0.0, 1.45, 0.0), (0.0, 1.58, 0.0), (0.09, 0.09, 0.085), "tc_neck"),
        ((0.0, 1.62, 0.01), (0.0, 1.79, 0.015), (0.145, 0.17, 0.135), "tc_head"),
        ((0.18, 1.44, 0.0), (0.48, 1.42, 0.0), (0.105, 0.105, 0.11), "tc_l_upperarm"),
        ((0.45, 1.42, 0.0), (0.73, 1.38, 0.0), (0.085, 0.085, 0.09), "tc_l_forearm"),
        ((0.70, 1.38, 0.0), (0.91, 1.36, 0.035), (0.075, 0.065, 0.105), "tc_l_hand"),
        ((-0.18, 1.44, 0.0), (-0.48, 1.42, 0.0), (0.105, 0.105, 0.11), "tc_r_upperarm"),
        ((-0.45, 1.42, 0.0), (-0.73, 1.38, 0.0), (0.085, 0.085, 0.09), "tc_r_forearm"),
        ((-0.70, 1.38, 0.0), (-0.91, 1.36, 0.035), (0.075, 0.065, 0.105), "tc_r_hand"),
        ((0.115, 0.93, 0.0), (0.115, 0.56, 0.0), (0.12, 0.13, 0.125), "tc_l_thigh"),
        ((0.115, 0.57, 0.0), (0.115, 0.19, -0.005), (0.095, 0.105, 0.10), "tc_l_knee"),
        ((0.115, 0.085, 0.0), (0.115, 0.085, 0.16), (0.105, 0.075, 0.10), "tc_l_ankle"),
        ((-0.115, 0.93, 0.0), (-0.115, 0.56, 0.0), (0.12, 0.13, 0.125), "tc_r_thigh"),
        ((-0.115, 0.57, 0.0), (-0.115, 0.19, -0.005), (0.095, 0.105, 0.10), "tc_r_knee"),
        ((-0.115, 0.085, 0.0), (-0.115, 0.085, 0.16), (0.105, 0.075, 0.10), "tc_r_ankle"),
        # Anatomical landmarks keep the neutral silhouette readable without
        # baking gender or costume assumptions into the starter asset.
        ((0.0, 1.30, 0.09), (0.0, 1.43, 0.10), (0.235, 0.12, 0.105), "tc_spine_03"),
        ((0.12, 0.76, -0.02), (0.12, 0.48, -0.035), (0.13, 0.16, 0.13), "tc_l_thigh"),
        ((-0.12, 0.76, -0.02), (-0.12, 0.48, -0.035), (0.13, 0.16, 0.13), "tc_r_thigh"),
        ((0.115, 0.46, -0.02), (0.115, 0.23, -0.035), (0.105, 0.135, 0.11), "tc_l_knee"),
        ((-0.115, 0.46, -0.02), (-0.115, 0.23, -0.035), (0.105, 0.135, 0.11), "tc_r_knee"),
        # Facial volumes provide dedicated deformable regions for the starter
        # expressions while remaining a neutral mannequin rather than a likeness.
        ((0.0, 1.70, 0.105), (0.0, 1.70, 0.205), (0.052, 0.055, 0.065), "tc_nose_root"),
        ((0.0, 1.57, 0.015), (0.0, 1.66, 0.075), (0.115, 0.085, 0.105), "tc_jaw"),
        ((0.145, 1.71, 0.0), (0.165, 1.71, 0.0), (0.035, 0.060, 0.040), "tc_head"),
        ((-0.145, 1.71, 0.0), (-0.165, 1.71, 0.0), (0.035, 0.060, 0.040), "tc_head"),
        # Separate palm/finger capsules create a readable hand silhouette and
        # carry the existing per-finger skeleton all the way to deformation.
        ((0.82, 1.37, 0.0), (0.94, 1.37, 0.0), (0.075, 0.060, 0.085), "tc_l_hand"),
        ((0.91, 1.392, -0.055), (1.065, 1.392, -0.055), (0.028, 0.026, 0.027), "tc_l_index_01"),
        ((0.91, 1.375, -0.018), (1.085, 1.375, -0.018), (0.029, 0.027, 0.028), "tc_l_middle_01"),
        ((0.91, 1.358, 0.020), (1.055, 1.358, 0.020), (0.027, 0.025, 0.027), "tc_l_ring_01"),
        ((0.90, 1.342, 0.055), (1.020, 1.342, 0.055), (0.024, 0.023, 0.024), "tc_l_pinky_01"),
        ((0.84, 1.325, 0.055), (0.955, 1.285, 0.090), (0.032, 0.030, 0.033), "tc_l_thumb_01"),
        ((-0.82, 1.37, 0.0), (-0.94, 1.37, 0.0), (0.075, 0.060, 0.085), "tc_r_hand"),
        ((-0.91, 1.392, -0.055), (-1.065, 1.392, -0.055), (0.028, 0.026, 0.027), "tc_r_index_01"),
        ((-0.91, 1.375, -0.018), (-1.085, 1.375, -0.018), (0.029, 0.027, 0.028), "tc_r_middle_01"),
        ((-0.91, 1.358, 0.020), (-1.055, 1.358, 0.020), (0.027, 0.025, 0.027), "tc_r_ring_01"),
        ((-0.90, 1.342, 0.055), (-1.020, 1.342, 0.055), (0.024, 0.023, 0.024), "tc_r_pinky_01"),
        ((-0.84, 1.325, 0.055), (-0.955, 1.285, 0.090), (0.032, 0.030, 0.033), "tc_r_thumb_01"),
    )
    prepared_primitives = _prepare_capsules(primitives)
    vertices, triangles = _march_implicit_humanoid(primitives, prepared_primitives=prepared_primitives)
    normals = _vertex_normals(vertices, triangles)
    uvs = tuple(
        ((math.atan2(vertex[2], vertex[0]) / (2.0 * math.pi) + 0.5) % 1.0,
         max(0.0, min(1.0, vertex[1] / 1.92)))
        for vertex in vertices
    )
    # Keep the boot contact patch rigid; shin blending below the ankle
    # otherwise lifts and shears the visible sole as the knee bends.
    base_influences = tuple(
        ((joint_index["tc_l_ankle" if vertex[0] >= 0.0 else "tc_r_ankle"], 1.0),)
        if vertex[1] < 0.045 else _smooth_influences(
            vertex, primitives, joint_index, prepared_primitives=prepared_primitives,
        )
        for vertex in vertices
    )
    influences = []
    for vertex, authored in zip(vertices, base_influences):
        corrective = _facial_corrective_influence(vertex)
        if not corrective:
            influences.append(authored)
            continue
        weighted = [(index, value * 0.72) for index, value in authored]
        weighted.append((joint_index[corrective], 0.28))
        weighted = sorted(weighted, key=lambda item: item[1], reverse=True)[:4]
        total = sum(value for _index, value in weighted)
        normalized = [(index, value / total) for index, value in weighted]
        normalized[0] = (normalized[0][0], normalized[0][1] + 1.0 - sum(value for _index, value in normalized))
        influences.append(tuple(normalized))
    return StarterCharacterGeometry(vertices, triangles, normals, uvs, tuple(influences), joint_ids)


def _skeleton_bones(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    bones = [
        {
            "id": str(row["id"]), "name": str(row["id"]), "parent": str(row.get("parent") or ""),
            "semantic_role": str(row.get("slot") or row.get("face_slot") or "helper"),
            "reference_translation": [float(value) * 0.01 for value in row.get("t") or (0, 0, 0)],
            "lod_importance": _bone_importance(str(row.get("slot") or row.get("face_slot") or row["id"])),
        }
        for row in rows
    ]
    if any("r" in row or "jo" in row for row in rows):
        import numpy as np
        from ..authoring.rig_evaluation_service import _quaternion_from_column_matrix
        from ..authoring.tc_rig_template_service import _joint_matrix

        for bone, row in zip(bones, rows):
            axes = np.asarray(_joint_matrix(row)).reshape(4, 4)[:3, :3]
            bone["reference_rotation"] = _quaternion_from_column_matrix(axes.T).tolist()
    return bones


def _capsule_distance(
    point: tuple[float, float, float],
    first: tuple[float, float, float],
    second: tuple[float, float, float],
    radii: tuple[float, float, float],
) -> float:
    inverse_x, inverse_y, inverse_z = 1.0 / radii[0], 1.0 / radii[1], 1.0 / radii[2]
    first_x, first_y, first_z = first[0] * inverse_x, first[1] * inverse_y, first[2] * inverse_z
    segment_x = second[0] * inverse_x - first_x
    segment_y = second[1] * inverse_y - first_y
    segment_z = second[2] * inverse_z - first_z
    relative_x = point[0] * inverse_x - first_x
    relative_y = point[1] * inverse_y - first_y
    relative_z = point[2] * inverse_z - first_z
    length_squared = segment_x * segment_x + segment_y * segment_y + segment_z * segment_z
    amount = 0.0 if length_squared <= 1.0e-12 else max(
        0.0,
        min(
            1.0,
            (relative_x * segment_x + relative_y * segment_y + relative_z * segment_z) / length_squared,
        ),
    )
    delta_x = relative_x - segment_x * amount
    delta_y = relative_y - segment_y * amount
    delta_z = relative_z - segment_z * amount
    return math.sqrt(delta_x * delta_x + delta_y * delta_y + delta_z * delta_z)


def _prepare_capsules(primitives: tuple[Any, ...]) -> tuple[tuple[Any, ...], ...]:
    """Precompute invariant capsule values used by dense mesh sampling."""
    prepared = []
    for first, second, radii, bone in primitives:
        inverse_x, inverse_y, inverse_z = 1.0 / radii[0], 1.0 / radii[1], 1.0 / radii[2]
        first_x, first_y, first_z = first[0] * inverse_x, first[1] * inverse_y, first[2] * inverse_z
        segment_x = second[0] * inverse_x - first_x
        segment_y = second[1] * inverse_y - first_y
        segment_z = second[2] * inverse_z - first_z
        length_squared = segment_x * segment_x + segment_y * segment_y + segment_z * segment_z
        prepared.append((
            first_x, first_y, first_z,
            segment_x, segment_y, segment_z,
            length_squared,
            inverse_x, inverse_y, inverse_z,
            bone,
        ))
    return tuple(prepared)


def _prepared_capsule_distance(point: tuple[float, float, float], capsule: tuple[Any, ...]) -> float:
    (
        first_x, first_y, first_z,
        segment_x, segment_y, segment_z,
        length_squared,
        inverse_x, inverse_y, inverse_z,
        _bone,
    ) = capsule
    relative_x = point[0] * inverse_x - first_x
    relative_y = point[1] * inverse_y - first_y
    relative_z = point[2] * inverse_z - first_z
    amount = 0.0 if length_squared <= 1.0e-12 else max(
        0.0,
        min(
            1.0,
            (relative_x * segment_x + relative_y * segment_y + relative_z * segment_z) / length_squared,
        ),
    )
    delta_x = relative_x - segment_x * amount
    delta_y = relative_y - segment_y * amount
    delta_z = relative_z - segment_z * amount
    return math.sqrt(delta_x * delta_x + delta_y * delta_y + delta_z * delta_z)


def _implicit_field(point: tuple[float, float, float], primitives: tuple[Any, ...]) -> float:
    return min(_capsule_distance(point, first, second, radii) - 1.0 for first, second, radii, _bone in primitives)


def _implicit_gradient(point: tuple[float, float, float], primitives: tuple[Any, ...]) -> tuple[float, float, float]:
    first, second, radii, _bone = min(
        primitives, key=lambda primitive: _capsule_distance(point, primitive[0], primitive[1], primitive[2]),
    )


def _prepared_implicit_gradient(
    point: tuple[float, float, float], prepared_primitives: tuple[tuple[Any, ...], ...],
) -> tuple[float, float, float]:
    capsule = min(prepared_primitives, key=lambda value: _prepared_capsule_distance(point, value))
    (
        first_x, first_y, first_z,
        segment_x, segment_y, segment_z,
        length_squared,
        inverse_x, inverse_y, inverse_z,
        _bone,
    ) = capsule
    relative_x = point[0] * inverse_x - first_x
    relative_y = point[1] * inverse_y - first_y
    relative_z = point[2] * inverse_z - first_z
    amount = 0.0 if length_squared <= 1.0e-12 else max(
        0.0,
        min(
            1.0,
            (relative_x * segment_x + relative_y * segment_y + relative_z * segment_z) / length_squared,
        ),
    )
    delta_x = relative_x - segment_x * amount
    delta_y = relative_y - segment_y * amount
    delta_z = relative_z - segment_z * amount
    length = math.sqrt(delta_x * delta_x + delta_y * delta_y + delta_z * delta_z)
    if length <= 1.0e-12:
        # The distance field is undefined exactly on a capsule axis. This is
        # only used to orient a surface triangle, so a stable non-zero axis is
        # preferable to six more field evaluations or a zero normal.
        return (inverse_x, 0.0, 0.0)
    return (
        delta_x * inverse_x / length,
        delta_y * inverse_y / length,
        delta_z * inverse_z / length,
    )


def _march_implicit_humanoid(
    primitives: tuple[Any, ...], *, prepared_primitives: tuple[tuple[Any, ...], ...] | None = None,
) -> tuple[
    tuple[tuple[float, float, float], ...], tuple[tuple[int, int, int], ...],
]:
    prepared_primitives = prepared_primitives or _prepare_capsules(primitives)
    minimum = (-1.12, -0.06, -0.34)
    maximum = (1.12, 1.96, 0.40)
    counts = (47, 45, 23)
    steps = tuple((maximum[axis] - minimum[axis]) / (counts[axis] - 1) for axis in range(3))
    points: list[tuple[float, float, float]] = []
    values: list[float] = []
    for y_index in range(counts[1]):
        for z_index in range(counts[2]):
            for x_index in range(counts[0]):
                point = (
                    minimum[0] + steps[0] * x_index,
                    minimum[1] + steps[1] * y_index,
                    minimum[2] + steps[2] * z_index,
                )
                points.append(point)
                values.append(min(_prepared_capsule_distance(point, value) - 1.0 for value in prepared_primitives))

    def grid_index(x_index: int, y_index: int, z_index: int) -> int:
        return (y_index * counts[2] + z_index) * counts[0] + x_index

    corners = ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1),
               (0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1))
    tetrahedra = ((0, 5, 1, 6), (0, 1, 2, 6), (0, 2, 3, 6),
                  (0, 3, 7, 6), (0, 7, 4, 6), (0, 4, 5, 6))
    vertices: list[tuple[float, float, float]] = []
    triangles: list[tuple[int, int, int]] = []
    vertex_lookup: dict[tuple[int, int, int], int] = {}

    def intersect(first_index: int, second_index: int) -> tuple[float, float, float]:
        first, second = points[first_index], points[second_index]
        first_value, second_value = values[first_index], values[second_index]
        denominator = first_value - second_value
        amount = 0.5 if abs(denominator) <= 1.0e-12 else first_value / denominator
        return tuple(first[axis] + (second[axis] - first[axis]) * amount for axis in range(3))

    def vertex_id(point: tuple[float, float, float]) -> int:
        key = tuple(int(round(value * 1_000_000.0)) for value in point)
        found = vertex_lookup.get(key)
        if found is not None:
            return found
        found = len(vertices)
        vertex_lookup[key] = found
        vertices.append(point)
        return found

    def add_triangle(first, second, third, outward):
        edge_a = tuple(second[index] - first[index] for index in range(3))
        edge_b = tuple(third[index] - first[index] for index in range(3))
        normal = (
            edge_a[1] * edge_b[2] - edge_a[2] * edge_b[1],
            edge_a[2] * edge_b[0] - edge_a[0] * edge_b[2],
            edge_a[0] * edge_b[1] - edge_a[1] * edge_b[0],
        )
        center = tuple((first[index] + second[index] + third[index]) / 3.0 for index in range(3))
        # Preserve the historical order of vertex creation. Existing weight
        # and morph channels address these indices directly.
        gradient = _prepared_implicit_gradient(center, prepared_primitives)
        swapped = sum(normal[index] * gradient[index] for index in range(3)) < 0.0
        if swapped:
            second, third = third, second
        triangle = (vertex_id(first), vertex_id(second), vertex_id(third))
        if len(set(triangle)) == 3:
            # At a capsule seam the nearest analytic gradient can oppose
            # the actual polygon. Orient by the tetrahedron's own linear
            # field: every inside-to-outside edge crosses its plane outward.
            reverse = sum(a * b for a, b in zip(normal, outward)) < 0.0
            if reverse != swapped:
                triangle = (triangle[0], triangle[2], triangle[1])
            triangles.append(triangle)

    for y_index in range(counts[1] - 1):
        for z_index in range(counts[2] - 1):
            for x_index in range(counts[0] - 1):
                cube = tuple(grid_index(x_index + x, y_index + y, z_index + z) for x, y, z in corners)
                if all(values[index] <= 0.0 for index in cube) or all(values[index] > 0.0 for index in cube):
                    continue
                for tetrahedron in tetrahedra:
                    indices = [cube[index] for index in tetrahedron]
                    inside = [index for index in indices if values[index] <= 0.0]
                    outside = [index for index in indices if values[index] > 0.0]
                    if len(inside) in {0, 4}:
                        continue
                    outward = tuple(b - a for a, b in zip(points[inside[0]], points[outside[0]]))
                    if len(inside) == 1:
                        samples = [intersect(inside[0], value) for value in outside]
                        add_triangle(samples[0], samples[1], samples[2], outward)
                    elif len(inside) == 3:
                        samples = [intersect(outside[0], value) for value in inside]
                        add_triangle(samples[0], samples[2], samples[1], outward)
                    else:
                        first, second = inside
                        third, fourth = outside
                        a = intersect(first, third)
                        b = intersect(first, fourth)
                        c = intersect(second, third)
                        d = intersect(second, fourth)
                        add_triangle(a, c, d, outward)
                        add_triangle(a, d, b, outward)
    return tuple(vertices), tuple(triangles)


def _vertex_normals(
    vertices: tuple[tuple[float, float, float], ...],
    triangles: tuple[tuple[int, int, int], ...],
) -> tuple[tuple[float, float, float], ...]:
    accumulated = [[0.0, 0.0, 0.0] for _value in vertices]
    for first, second, third in triangles:
        edge_a = tuple(vertices[second][index] - vertices[first][index] for index in range(3))
        edge_b = tuple(vertices[third][index] - vertices[first][index] for index in range(3))
        normal = (
            edge_a[1] * edge_b[2] - edge_a[2] * edge_b[1],
            edge_a[2] * edge_b[0] - edge_a[0] * edge_b[2],
            edge_a[0] * edge_b[1] - edge_a[1] * edge_b[0],
        )
        for vertex_index in (first, second, third):
            for axis in range(3):
                accumulated[vertex_index][axis] += normal[axis]
    result = []
    for normal in accumulated:
        length = math.sqrt(sum(value * value for value in normal))
        result.append(tuple(value / max(1.0e-12, length) for value in normal))
    return tuple(result)


def _smooth_influences(
    vertex: tuple[float, float, float], primitives: tuple[Any, ...], joint_index: dict[str, int], *,
    prepared_primitives: tuple[tuple[Any, ...], ...] | None = None,
) -> tuple[tuple[int, float], ...]:
    scored: dict[str, float] = {}
    for capsule in prepared_primitives or _prepare_capsules(primitives):
        bone = str(capsule[-1])
        distance = _prepared_capsule_distance(vertex, capsule)
        score = math.exp(-3.25 * distance)
        scored[bone] = max(score, scored.get(bone, 0.0))
    selected = sorted(scored.items(), key=lambda item: item[1], reverse=True)[:4]
    total = sum(value for _bone, value in selected)
    normalized = [(joint_index[bone], value / total) for bone, value in selected]
    # Make the final sum exact enough for strict cook validation.
    if normalized:
        normalized[0] = (normalized[0][0], normalized[0][1] + 1.0 - sum(value for _index, value in normalized))
    return tuple(normalized)


def _physics_joint_graph(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    selected = {
        "tc_hips", "tc_spine_01", "tc_spine_03", "tc_head",
        "tc_l_upperarm", "tc_l_forearm", "tc_l_hand", "tc_r_upperarm", "tc_r_forearm", "tc_r_hand",
        "tc_l_thigh", "tc_l_knee", "tc_l_ankle", "tc_r_thigh", "tc_r_knee", "tc_r_ankle",
    }
    by_id = {str(row["id"]): row for row in rows}
    world = _world_joint_positions(rows)
    result: dict[str, dict[str, Any]] = {}
    for joint_id in selected:
        parent = str(by_id[joint_id].get("parent") or "")
        while parent and parent not in selected:
            parent = str(by_id.get(parent, {}).get("parent") or "")
        matrix = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
                  0.0, 0.0, 1.0, 0.0, *world[joint_id], 1.0]
        result[joint_id] = {
            "parent_id": parent, "bind_world_matrix": matrix,
            "attributes": {"joint_role": joint_id},
        }
    return result


def _starter_ik_chains() -> list[dict[str, Any]]:
    definitions = (
        ("Left Arm", "tc_l_upperarm", "tc_l_hand", "two_bone"),
        ("Right Arm", "tc_r_upperarm", "tc_r_hand", "two_bone"),
        ("Left Leg", "tc_l_thigh", "tc_l_ankle", "two_bone"),
        ("Right Leg", "tc_r_thigh", "tc_r_ankle", "two_bone"),
        ("Spine", "tc_hips", "tc_head", "fabrik"),
    )
    return [
        {
            "name": name, "start_bone": start, "end_bone": end, "solver": solver,
            "goal": name.replace(" ", "_") + "_Goal", "pole": name.replace(" ", "_") + "_Pole",
            "settings": {"iterations": 12, "precision": 0.001, "stretch": 0.0},
        }
        for name, start, end, solver in definitions
    ]


def _starter_controls() -> list[dict[str, Any]]:
    return [
        {"name": "root", "bone": "tc_root", "shape": "circle", "color": "yellow", "space": "world", "channels": ["translate", "rotate"]},
        {"name": "hips", "bone": "tc_hips", "shape": "box", "color": "yellow", "space": "root", "channels": ["translate", "rotate"]},
        {"name": "foot_ik_l", "bone": "tc_l_ankle", "shape": "foot", "color": "blue", "space": "world", "channels": ["translate", "rotate", "foot_roll"]},
        {"name": "foot_ik_r", "bone": "tc_r_ankle", "shape": "foot", "color": "red", "space": "world", "channels": ["translate", "rotate", "foot_roll"]},
        {"name": "hand_ik_l", "bone": "tc_l_hand", "shape": "cube", "color": "blue", "space": "world", "channels": ["translate", "rotate", "finger_curl"]},
        {"name": "hand_ik_r", "bone": "tc_r_hand", "shape": "cube", "color": "red", "space": "world", "channels": ["translate", "rotate", "finger_curl"]},
        {"name": "look_at", "bone": "tc_head", "shape": "sphere", "color": "cyan", "space": "world", "channels": ["translate", "weight"]},
        {"name": "face", "bone": "tc_head", "shape": "panel", "color": "cyan", "space": "head", "channels": [
            "jaw_open", "smile", "blink_l", "blink_r", "brow_raise_l", "brow_raise_r",
            "viseme_aa", "viseme_ee", "viseme_ih", "viseme_oh", "viseme_ou",
        ]},
    ]


def _starter_face_morph_targets(geometry: StarterCharacterGeometry) -> list[dict[str, Any]]:
    # A short neutral facial-performance preview. Keys are authored in frames
    # and remain dormant unless the native player is evaluating animation.
    # They prove the same sparse targets used by FACS controls can also be
    # driven by deterministic animation curves in packaged builds.
    preview_keys = {
        "jaw_open": ((0.0, 0.0), (8.0, 0.72), (16.0, 0.0)),
        "smile": ((0.0, 0.0), (18.0, 0.0), (26.0, 0.65), (42.0, 0.65), (50.0, 0.0)),
        "blink_l": ((0.0, 0.0), (56.0, 0.0), (58.0, 1.0), (61.0, 0.0)),
        "blink_r": ((0.0, 0.0), (56.0, 0.0), (58.0, 1.0), (61.0, 0.0)),
        "brow_raise_l": ((0.0, 0.0), (68.0, 0.0), (76.0, 0.55), (88.0, 0.0)),
        "brow_raise_r": ((0.0, 0.0), (68.0, 0.0), (76.0, 0.55), (88.0, 0.0)),
        "viseme_aa": ((0.0, 0.0), (96.0, 0.0), (101.0, 0.8), (108.0, 0.0)),
        "viseme_ee": ((0.0, 0.0), (108.0, 0.0), (113.0, 0.72), (120.0, 0.0)),
        "viseme_ih": ((0.0, 0.0), (120.0, 0.0), (125.0, 0.68), (132.0, 0.0)),
        "viseme_oh": ((0.0, 0.0), (132.0, 0.0), (137.0, 0.78), (144.0, 0.0)),
        "viseme_ou": ((0.0, 0.0), (144.0, 0.0), (149.0, 0.75), (156.0, 0.0)),
    }

    def target(identifier: str, name: str, selector: Any, delta: Any) -> dict[str, Any]:
        deltas = {
            str(index): list(delta(vertex))
            for index, vertex in enumerate(geometry.vertices)
            if selector(vertex)
        }
        return {
            "target_id": identifier, "name": name, "weight": 0.0, "minimum": 0.0, "maximum": 1.0,
            "frames": [{"weight": 1.0, "deltas": deltas}], "mask": None, "driver": None,
            "animation_keys": [list(key) for key in preview_keys.get(identifier, ())],
        }

    front = lambda vertex: vertex[2] > 0.095 and vertex[1] > 1.56  # noqa: E731
    return [
        target(
            "jaw_open", "Jaw Open",
            lambda vertex: front(vertex) and vertex[1] < 1.665 and abs(vertex[0]) < 0.13,
            lambda vertex: (0.0, -0.045 * max(0.2, (1.67 - vertex[1]) / 0.11), 0.025),
        ),
        target(
            "smile", "Smile",
            lambda vertex: front(vertex) and 1.63 < vertex[1] < 1.70 and 0.045 < abs(vertex[0]) < 0.135,
            lambda vertex: (0.018 if vertex[0] > 0 else -0.018, 0.018, 0.004),
        ),
        target(
            "blink_l", "Blink Left",
            lambda vertex: front(vertex) and vertex[0] > 0.015 and 1.69 < vertex[1] < 1.765,
            lambda vertex: (0.0, -0.018, -0.006),
        ),
        target(
            "blink_r", "Blink Right",
            lambda vertex: front(vertex) and vertex[0] < -0.015 and 1.69 < vertex[1] < 1.765,
            lambda vertex: (0.0, -0.018, -0.006),
        ),
        target(
            "brow_raise_l", "Brow Raise Left",
            lambda vertex: front(vertex) and vertex[0] > 0.0 and 1.75 < vertex[1] < 1.82,
            lambda vertex: (0.0, 0.018, 0.004),
        ),
        target(
            "brow_raise_r", "Brow Raise Right",
            lambda vertex: front(vertex) and vertex[0] < 0.0 and 1.75 < vertex[1] < 1.82,
            lambda vertex: (0.0, 0.018, 0.004),
        ),
        target(
            "viseme_aa", "Viseme AA",
            lambda vertex: front(vertex) and 1.60 < vertex[1] < 1.69 and abs(vertex[0]) < 0.14,
            lambda vertex: (vertex[0] * -0.04, -0.030, 0.018),
        ),
        target(
            "viseme_ee", "Viseme EE",
            lambda vertex: front(vertex) and 1.61 < vertex[1] < 1.70 and abs(vertex[0]) < 0.15,
            lambda vertex: (0.014 if vertex[0] > 0 else -0.014, 0.004, -0.003),
        ),
        target(
            "viseme_ih", "Viseme IH",
            lambda vertex: front(vertex) and 1.60 < vertex[1] < 1.70 and abs(vertex[0]) < 0.14,
            lambda vertex: (0.006 if vertex[0] > 0 else -0.006, -0.012, 0.006),
        ),
        target(
            "viseme_oh", "Viseme OH",
            lambda vertex: front(vertex) and 1.60 < vertex[1] < 1.70 and abs(vertex[0]) < 0.14,
            lambda vertex: (vertex[0] * -0.18, -0.018, 0.020),
        ),
        target(
            "viseme_ou", "Viseme OU",
            lambda vertex: front(vertex) and 1.61 < vertex[1] < 1.70 and abs(vertex[0]) < 0.13,
            lambda vertex: (vertex[0] * -0.24, -0.008, 0.026),
        ),
        target(
            "corr_smile_blink_l", "Corrective Smile Blink Left",
            lambda vertex: front(vertex) and vertex[0] > 0.015 and 1.665 < vertex[1] < 1.735,
            lambda vertex: (0.004, 0.006, 0.004),
        ),
        target(
            "corr_smile_blink_r", "Corrective Smile Blink Right",
            lambda vertex: front(vertex) and vertex[0] < -0.015 and 1.665 < vertex[1] < 1.735,
            lambda vertex: (-0.004, 0.006, 0.004),
        ),
    ]


def _world_joint_positions(rows: list[dict[str, Any]]) -> dict[str, tuple[float, float, float]]:
    positions: dict[str, tuple[float, float, float]] = {}
    for row in rows:
        local = tuple(float(value) * 0.01 for value in row.get("t") or (0, 0, 0))
        parent = positions.get(str(row.get("parent") or ""), (0.0, 0.0, 0.0))
        positions[str(row["id"])] = tuple(parent[index] + local[index] for index in range(3))
    return positions


def _author_starter_locomotion_clips(document: FederatedSceneDocument) -> None:
    graph = document.rig_graph
    joint = lambda value: f"{STARTER_PROVIDER_ID}::{value}"  # noqa: E731
    clips = (
        ("tc_idle", "TC Idle", 1, 49, 24.0),
        ("tc_walk", "TC Walk Forward", 1, 25, 24.0),
        ("tc_walk_forward_right", "TC Walk Forward Right", 1, 25, 24.0),
        ("tc_walk_right", "TC Walk Right", 1, 25, 24.0),
        ("tc_walk_backward_right", "TC Walk Backward Right", 1, 25, 24.0),
        ("tc_walk_backward", "TC Walk Backward", 1, 25, 24.0),
        ("tc_walk_backward_left", "TC Walk Backward Left", 1, 25, 24.0),
        ("tc_walk_left", "TC Walk Left", 1, 25, 24.0),
        ("tc_walk_forward_left", "TC Walk Forward Left", 1, 25, 24.0),
        ("tc_run", "TC Run", 1, 17, 24.0),
        ("tc_sprint", "TC Sprint", 1, 15, 24.0),
        ("tc_melee", "TC Melee", 1, 19, 30.0),
        ("tc_guard", "TC Guard", 1, 25, 30.0),
        ("tc_dodge_left", "TC Dodge Left", 1, 21, 30.0),
        ("tc_dodge_right", "TC Dodge Right", 1, 21, 30.0),
        ("tc_hit_front", "TC Hit Reaction Front", 1, 17, 30.0),
        ("tc_hit_back", "TC Hit Reaction Back", 1, 17, 30.0),
        ("tc_hit_left", "TC Hit Reaction Left", 1, 17, 30.0),
        ("tc_hit_right", "TC Hit Reaction Right", 1, 17, 30.0),
        ("tc_knockdown", "TC Knockdown", 1, 31, 30.0),
        ("tc_getup", "TC Get Up", 1, 37, 30.0),
        ("tc_death", "TC Death", 1, 43, 30.0),
        ("tc_reload", "TC Reload", 1, 49, 30.0),
        ("tc_vault", "TC Vault", 1, 29, 30.0),
        ("tc_mantle", "TC Mantle", 1, 35, 30.0),
        ("tc_jump", "TC Jump", 1, 25, 24.0),
        ("tc_jump_start", "TC Jump Takeoff", 1, 4, 24.0),
        ("tc_jump_loop", "TC Airborne Loop", 1, 25, 24.0),
        ("tc_land", "TC Land", 1, 13, 24.0),
        ("tc_start_forward", "TC Start Forward", 1, 15, 24.0),
        ("tc_stop_forward", "TC Stop Forward", 1, 17, 24.0),
        ("tc_pivot_left", "TC Pivot Left", 1, 19, 24.0),
        ("tc_pivot_right", "TC Pivot Right", 1, 19, 24.0),
        ("tc_crouch_idle", "TC Crouch Idle", 1, 49, 24.0),
        ("tc_crouch_walk", "TC Crouch Walk", 1, 25, 24.0),
        ("tc_crawl_idle", "TC Crawl Idle", 1, 25, 24.0),
        ("tc_crawl_walk", "TC Crawl Walk", 1, 25, 24.0),
        ("tc_fall", "TC Fall", 1, 25, 24.0),
    )
    clips += tuple((f"tc_run_{suffix}", f"TC Run {suffix.replace('_', ' ').title()}", 1, 13, 24.0)
                   for suffix in ("forward_right", "right", "backward_right", "backward", "backward_left", "left", "forward_left"))
    clips += tuple((f"tc_crouch_{suffix}", f"TC Crouch {suffix.replace('_', ' ').title()}", 1, 25, 24.0)
                   for suffix in ("forward_right", "right", "backward_right", "backward", "backward_left", "left", "forward_left"))
    clips += tuple((f"tc_crawl_{suffix}", f"TC Crawl {suffix.replace('_', ' ').title()}", 1, 25, 24.0)
                   for suffix in ("forward_right", "right", "backward_right", "backward", "backward_left", "left", "forward_left"))
    action_clips = {
        "tc_melee", "tc_dodge_left", "tc_dodge_right", "tc_hit_front", "tc_hit_back",
        "tc_hit_left", "tc_hit_right", "tc_knockdown", "tc_getup", "tc_death",
        "tc_reload", "tc_vault", "tc_mantle",
    }
    non_looping = {
        "tc_jump_start", "tc_jump", "tc_land", "tc_start_forward", "tc_stop_forward",
        "tc_pivot_left", "tc_pivot_right", *action_clips,
    }
    for clip_id, name, start, end, fps in clips:
        take_id = create_take(graph, name, start_frame=start, end_frame=end, frame_rate=fps)
        graph.animation[take_id]["id"] = clip_id
        graph.animation[clip_id] = graph.animation.pop(take_id)
        graph.animation[clip_id]["loop"] = clip_id not in non_looping
    for frame, value in ((1, 0.0), (13, 0.018), (25, 0.0), (37, 0.018), (49, 0.0)):
        set_keyframe(graph, "tc_idle", joint("tc_hips"), "translateY", frame, 1.0 + value)
    directional_walks = {
        "tc_walk": 0.0, "tc_walk_forward_right": 45.0, "tc_walk_right": 90.0,
        "tc_walk_backward_right": 135.0, "tc_walk_backward": 180.0,
        "tc_walk_backward_left": -135.0, "tc_walk_left": -90.0,
        "tc_walk_forward_left": -45.0,
    }
    walk_cycles = tuple((clip, 25, 28.0) for clip in directional_walks)
    for clip, end, amplitude in (*walk_cycles, ("tc_run", 17, 44.0), ("tc_sprint", 15, 58.0)):
        middle = (end + 1) // 2
        quarter = max(2, (end + 1) // 4)
        three_quarter = min(end - 1, quarter * 3)
        for bone, sign in (("tc_l_thigh", 1.0), ("tc_r_thigh", -1.0)):
            set_keyframe(graph, clip, joint(bone), "rotateX", 1, amplitude * sign)
            set_keyframe(graph, clip, joint(bone), "rotateX", middle, -amplitude * sign)
            set_keyframe(graph, clip, joint(bone), "rotateX", end, amplitude * sign)
        for bone, sign in (("tc_l_upperarm", -1.0), ("tc_r_upperarm", 1.0)):
            set_keyframe(graph, clip, joint(bone), "rotateX", 1, amplitude * 0.65 * sign)
            set_keyframe(graph, clip, joint(bone), "rotateX", middle, -amplitude * 0.65 * sign)
            set_keyframe(graph, clip, joint(bone), "rotateX", end, amplitude * 0.65 * sign)
        for bone, sign in (("tc_l_knee", 1.0), ("tc_r_knee", -1.0)):
            set_keyframe(graph, clip, joint(bone), "rotateX", 1, 8.0 if sign > 0 else 42.0)
            set_keyframe(graph, clip, joint(bone), "rotateX", middle, 42.0 if sign > 0 else 8.0)
            set_keyframe(graph, clip, joint(bone), "rotateX", end, 8.0 if sign > 0 else 42.0)
        for bone, sign in (("tc_l_ankle", 1.0), ("tc_r_ankle", -1.0)):
            set_keyframe(graph, clip, joint(bone), "rotateX", 1, -12.0 * sign)
            set_keyframe(graph, clip, joint(bone), "rotateX", middle, 12.0 * sign)
            set_keyframe(graph, clip, joint(bone), "rotateX", end, -12.0 * sign)
        stride_bob = 0.045 if clip == "tc_run" else 0.025
        for frame, value in ((1, 1.0), (quarter, 1.0 + stride_bob), (middle, 1.0), (three_quarter, 1.0 + stride_bob), (end, 1.0)):
            set_keyframe(graph, clip, joint("tc_hips"), "translateY", frame, value)
        for frame, value in ((1, -3.0), (middle, 3.0), (end, -3.0)):
            set_keyframe(graph, clip, joint("tc_spine_03"), "rotateZ", frame, value)
        graph.animation[clip]["events"] = [
            {"frame": 1, "name": "foot_contact_l"}, {"frame": middle, "name": "foot_contact_r"},
        ]
        if clip in directional_walks:
            direction = directional_walks[clip]
            set_keyframe(graph, clip, joint("tc_hips"), "rotateY", 1, direction)
            set_keyframe(graph, clip, joint("tc_hips"), "rotateY", end, direction)
    for frame, value in ((1, 1.0), (8, 1.16), (16, 1.25), (25, 1.08)):
        set_keyframe(graph, "tc_jump", joint("tc_hips"), "translateY", frame, value)
    for bone in ("tc_l_knee", "tc_r_knee"):
        for frame, value in ((1, 22.0), (8, 42.0), (16, 12.0), (25, 28.0)):
            set_keyframe(graph, "tc_jump", joint(bone), "rotateX", frame, value)
    # Match the native takeoff window instead of replaying the full legacy jump.
    for frame, height, knee in ((1, 1.0, 32.0), (2, 0.98, 38.0), (4, 1.08, 24.0)):
        set_keyframe(graph, "tc_jump_start", joint("tc_hips"), "translateY", frame, height)
        for bone in ("tc_l_knee", "tc_r_knee"):
            set_keyframe(graph, "tc_jump_start", joint(bone), "rotateX", frame, knee)
        for bone in ("tc_l_upperarm", "tc_r_upperarm"):
            set_keyframe(graph, "tc_jump_start", joint(bone), "rotateX", frame, -18.0)
    # In-place airborne pose: vertical travel belongs to character physics.
    for frame, lift in ((1, 0.0), (13, 0.015), (25, 0.0)):
        set_keyframe(graph, "tc_jump_loop", joint("tc_hips"), "translateY", frame, 1.08 + lift)
        for bone in ("tc_l_knee", "tc_r_knee"):
            set_keyframe(graph, "tc_jump_loop", joint(bone), "rotateX", frame, 24.0 + lift * 100.0)
        for bone in ("tc_l_upperarm", "tc_r_upperarm"):
            set_keyframe(graph, "tc_jump_loop", joint(bone), "rotateX", frame, -18.0)
    for frame, value in ((1, 1.08), (6, 0.94), (13, 1.0)):
        set_keyframe(graph, "tc_land", joint("tc_hips"), "translateY", frame, value)
    graph.animation["tc_land"]["events"] = [{"frame": 2, "name": "land_contact"}]
    for clip, yaw in (("tc_pivot_left", -90.0), ("tc_pivot_right", 90.0)):
        for frame, value in ((1, 0.0), (10, yaw * 0.55), (19, yaw)):
            set_keyframe(graph, clip, joint("tc_hips"), "rotateY", frame, value)
        set_keyframe(graph, clip, joint("tc_l_knee"), "rotateX", 10, 28.0)
        set_keyframe(graph, clip, joint("tc_r_knee"), "rotateX", 10, 28.0)
        graph.animation[clip]["events"] = [{"frame": 10, "name": "pivot_plant"}]
    for clip, values in (
        ("tc_start_forward", ((1, 0.0), (6, 18.0), (15, 34.0))),
        ("tc_stop_forward", ((1, 34.0), (10, 16.0), (17, 0.0))),
    ):
        for frame, value in values:
            set_keyframe(graph, clip, joint("tc_l_thigh"), "rotateX", frame, value)
            set_keyframe(graph, clip, joint("tc_r_thigh"), "rotateX", frame, -value)
        graph.animation[clip]["events"] = [{"frame": values[-1][0], "name": "transition_complete"}]
    for clip in ("tc_crouch_idle", "tc_crouch_walk"):
        end = int(graph.animation[clip]["end_frame"])
        for frame in (1, end):
            set_keyframe(graph, clip, joint("tc_hips"), "translateY", frame, 0.72)
            set_keyframe(graph, clip, joint("tc_l_knee"), "rotateX", frame, 58.0)
            set_keyframe(graph, clip, joint("tc_r_knee"), "rotateX", frame, 58.0)
            set_keyframe(graph, clip, joint("tc_spine_01"), "rotateX", frame, 12.0)
    for clip in ("tc_crawl_idle", "tc_crawl_walk"):
        end = int(graph.animation[clip]["end_frame"])
        for frame in (1, end):
            set_keyframe(graph, clip, joint("tc_hips"), "translateY", frame, 0.38)
            set_keyframe(graph, clip, joint("tc_spine_01"), "rotateX", frame, 62.0)
            for name in ("tc_l_knee", "tc_r_knee"):
                set_keyframe(graph, clip, joint(name), "rotateX", frame, 82.0)
            for name in ("tc_l_upperarm", "tc_r_upperarm"):
                set_keyframe(graph, clip, joint(name), "rotateX", frame, -58.0)
        if clip == "tc_crawl_walk":
            for name, sign in (("tc_l_upperarm", 1.0), ("tc_r_upperarm", -1.0),
                               ("tc_l_thigh", -1.0), ("tc_r_thigh", 1.0)):
                base = -58.0 if "upperarm" in name else 0.0
                for frame, value in ((1, -18.0), (13, 18.0), (25, -18.0)):
                    set_keyframe(graph, clip, joint(name), "rotateX", frame, base + value * sign)
    for frame, value in ((1, 8.0), (13, 20.0), (25, 28.0)):
        set_keyframe(graph, "tc_fall", joint("tc_l_upperarm"), "rotateZ", frame, value)
        set_keyframe(graph, "tc_fall", joint("tc_r_upperarm"), "rotateZ", frame, -value)
    for frame, shoulder, elbow, twist in ((1, 0.0, 12.0, 0.0), (6, -48.0, 82.0, -32.0),
                                           (11, 62.0, 18.0, 38.0), (19, 0.0, 12.0, 0.0)):
        set_keyframe(graph, "tc_melee", joint("tc_r_upperarm"), "rotateY", frame, shoulder)
        set_keyframe(graph, "tc_melee", joint("tc_r_forearm"), "rotateY", frame, elbow)
        set_keyframe(graph, "tc_melee", joint("tc_spine_02"), "rotateY", frame, twist)
    graph.animation["tc_melee"]["events"] = [
        {"frame": 8, "name": "melee_window_open"}, {"frame": 12, "name": "melee_window_close"},
    ]
    # A starter project needs enough authored coverage to debug gameplay without
    # silently reusing the locomotion pose for every action.  These clips are
    # deliberately compact but carry production-facing semantic events and
    # root-motion intent so montages, AI and gameplay code can consume them.
    for clip, side in (("tc_dodge_left", -1.0), ("tc_dodge_right", 1.0)):
        for frame, lean, offset in ((1, 0.0, 0.0), (7, 28.0 * side, 0.45 * side),
                                    (15, 18.0 * side, 0.9 * side), (21, 0.0, 1.05 * side)):
            set_keyframe(graph, clip, joint("tc_hips"), "rotateZ", frame, lean)
            set_keyframe(graph, clip, joint("tc_root"), "translateX", frame, offset)
        graph.animation[clip]["root_motion"] = True
        graph.animation[clip]["events"] = [
            {"frame": 3, "name": "invulnerability_open"},
            {"frame": 16, "name": "invulnerability_close"},
        ]
    for clip, axis, sign in (
        ("tc_hit_front", "rotateX", -1.0), ("tc_hit_back", "rotateX", 1.0),
        ("tc_hit_left", "rotateZ", -1.0), ("tc_hit_right", "rotateZ", 1.0),
    ):
        for frame, amount in ((1, 0.0), (5, 24.0 * sign), (11, 10.0 * sign), (17, 0.0)):
            set_keyframe(graph, clip, joint("tc_spine_02"), axis, frame, amount)
        graph.animation[clip]["events"] = [{"frame": 5, "name": "hit_reaction_peak"}]
    for frame, pitch, height in ((1, 0.0, 1.0), (11, -42.0, 0.72), (23, -78.0, 0.30), (31, -90.0, 0.18)):
        set_keyframe(graph, "tc_knockdown", joint("tc_hips"), "rotateX", frame, pitch)
        set_keyframe(graph, "tc_knockdown", joint("tc_hips"), "translateY", frame, height)
    graph.animation["tc_knockdown"]["events"] = [{"frame": 23, "name": "ground_contact"}]
    for frame, pitch, height in ((1, -90.0, 0.18), (13, -54.0, 0.35), (27, -18.0, 0.76), (37, 0.0, 1.0)):
        set_keyframe(graph, "tc_getup", joint("tc_hips"), "rotateX", frame, pitch)
        set_keyframe(graph, "tc_getup", joint("tc_hips"), "translateY", frame, height)
    graph.animation["tc_getup"]["events"] = [{"frame": 32, "name": "movement_unlock"}]
    for frame, pitch, height in ((1, 0.0, 1.0), (15, -36.0, 0.78), (31, -82.0, 0.28), (43, -90.0, 0.18)):
        set_keyframe(graph, "tc_death", joint("tc_hips"), "rotateX", frame, pitch)
        set_keyframe(graph, "tc_death", joint("tc_hips"), "translateY", frame, height)
    graph.animation["tc_death"]["events"] = [{"frame": 31, "name": "death_ground_contact"}]
    for frame, shoulder, elbow in ((1, 8.0, 18.0), (14, -32.0, 74.0), (31, -18.0, 92.0), (49, 8.0, 18.0)):
        for side in ("l", "r"):
            set_keyframe(graph, "tc_reload", joint(f"tc_{side}_upperarm"), "rotateY", frame, shoulder * (-1 if side == "l" else 1))
            set_keyframe(graph, "tc_reload", joint(f"tc_{side}_forearm"), "rotateY", frame, elbow)
    graph.animation["tc_reload"]["events"] = [
        {"frame": 18, "name": "magazine_detach"}, {"frame": 34, "name": "magazine_attach"},
        {"frame": 45, "name": "reload_complete"},
    ]
    for clip, end, apex, height in (("tc_vault", 29, 14, 1.28), ("tc_mantle", 35, 20, 1.45)):
        for frame, root_z, hips_y in ((1, 0.0, 1.0), (apex, 0.65, height), (end, 1.25, 1.0)):
            set_keyframe(graph, clip, joint("tc_root"), "translateZ", frame, root_z)
            set_keyframe(graph, clip, joint("tc_hips"), "translateY", frame, hips_y)
        graph.animation[clip]["root_motion"] = True
        graph.animation[clip]["events"] = [
            {"frame": 2, "name": "motion_warp_begin"},
            {"frame": end - 2, "name": "motion_warp_end"},
        ]
    for frame, shoulder, elbow in ((1, 0.0, 10.0), (7, -42.0, 68.0), (25, -42.0, 68.0)):
        for side in ("l", "r"):
            set_keyframe(graph, "tc_guard", joint(f"tc_{side}_upperarm"), "rotateY", frame, shoulder * (-1 if side == "l" else 1))
            set_keyframe(graph, "tc_guard", joint(f"tc_{side}_forearm"), "rotateY", frame, elbow)


def _write_obj(path: Path, geometry: StarterCharacterGeometry, variant: str) -> bytes:
    data = _obj_bytes(geometry, variant)
    write_reviewed_file(path, None, data)
    return data


def _obj_bytes(geometry: StarterCharacterGeometry, variant: str) -> bytes:
    lines = [f"# TC Starter Mannequin ({variant})", "o TC_Starter_Mannequin"]
    lines.extend(f"v {x:.9g} {y:.9g} {z:.9g}" for x, y, z in geometry.vertices)
    lines.extend(f"vt {u:.9g} {v:.9g}" for u, v in geometry.uvs)
    lines.extend(f"vn {x:.9g} {y:.9g} {z:.9g}" for x, y, z in geometry.normals)
    lines.extend(
        f"f {a + 1}/{a + 1}/{a + 1} {b + 1}/{b + 1}/{b + 1} {c + 1}/{c + 1}/{c + 1}"
        for a, b, c in geometry.triangles
    )
    return (os.linesep.join(lines) + os.linesep).encode("utf-8")


def _refine_starter_grounded_motion(document: FederatedSceneDocument) -> None:
    """Author planted-foot cycles with explicit travel speeds and relaxed arms."""
    graph = document.rig_graph
    directions = {"tc_walk": 0, "tc_walk_forward_right": 45, "tc_walk_right": 90,
                  "tc_walk_backward_right": 135, "tc_walk_backward": 180,
                  "tc_walk_backward_left": -135, "tc_walk_left": -90, "tc_walk_forward_left": -45}
    recipes = [(name, 57, 1.6, 0.54, 0.94, 0.12, yaw) for name, yaw in directions.items()]
    # Keep the planted-foot travel inside the starter rig's actual 0.882 m leg
    # reach.  The former 48/42-frame fast cycles asked the IK solve to reach
    # more than a metre and produced the familiar collapsed/backward stride.
    recipes += [("tc_run", 34, 5.5, 0.28, 0.91, 0.18, 0),
                ("tc_sprint", 28, 7.4, 0.24, 0.90, 0.22, 0),
                ("tc_crouch_walk", 50, 1.0, 0.65, 0.70, 0.08, 0),
                ("tc_crawl_walk", 60, 0.825, 0.65, 0.38, 0.06, 0)]
    recipes += [("tc_run_"+suffix, 48, 3.5, 0.28, 0.91, 0.18, yaw) for suffix, yaw in
                (("forward_right",45),("right",90),("backward_right",135),("backward",180),("backward_left",-135),("left",-90),("forward_left",-45))]
    recipes += [("tc_crouch_"+suffix, 50, 1.0, 0.65, 0.70, 0.08, yaw) for suffix, yaw in
                (("forward_right",45),("right",90),("backward_right",135),("backward",180),("backward_left",-135),("left",-90),("forward_left",-45))]
    recipes += [("tc_crawl_"+suffix, 60, 0.825, 0.65, 0.38, 0.06, yaw) for suffix, yaw in
                (("forward_right",45),("right",90),("backward_right",135),("backward",180),("backward_left",-135),("left",-90),("forward_left",-45))]
    rows = {str(row["id"]): row for row in expanded_tc_rig_template_joints()}
    def leg_pose(side: str, pelvis_y: float, foot_y: float, foot_z: float) -> tuple[float, float, float]:
        """Solve the actual offset, unequal-length starter leg to a flat ankle target."""
        upper = [float(value)*0.01 for value in rows[f"tc_{side}_knee"]["t"]]
        lower = [float(value)*0.01 for value in rows[f"tc_{side}_ankle"]["t"]]
        first, second = math.hypot(upper[1],upper[2]), math.hypot(lower[1],lower[2])
        down = pelvis_y + float(rows[f"tc_{side}_thigh"]["t"][1])*0.01 - foot_y
        reach = max(abs(first-second)+1.0e-6,min(first+second-1.0e-6,math.hypot(down,foot_z)))
        clamp = lambda value: max(-1.0,min(1.0,value))
        angle = math.atan2(-foot_z,down)-math.acos(clamp((first*first+reach*reach-second*second)/(2*first*reach)))
        bend = math.acos(clamp((reach*reach-first*first-second*second)/(2*first*second)))
        rest_upper, rest_lower = math.atan2(-upper[2],-upper[1]),math.atan2(-lower[2],-lower[1])
        thigh, knee = angle-rest_upper,bend+rest_upper-rest_lower
        return thigh,knee,-thigh-knee
    joint = lambda name: f"{STARTER_PROVIDER_ID}::{name}"
    for clip, count, speed, stance, pelvis, lift, yaw in recipes:
        take = graph.animation[clip]
        take["end_frame"] = count + 1
        take["frame_rate"] = 60.0
        take["reference_speed"] = speed
        take["direction_degrees"] = yaw
        take["contact_windows"] = {"left": [0.0, stance], "right": [0.5, (0.5 + stance) % 1.0]}
        # Replace the old coarse leg oscillation; retain authored torso stance.
        curves = take["layers"]["BaseAnimation"]["curves"]
        for key in list(curves):
            if any(name in key for name in ("tc_l_thigh.", "tc_r_thigh.", "tc_l_knee.", "tc_r_knee.", "tc_l_ankle.", "tc_r_ankle.", "tc_hips.translateY", "tc_l_upperarm.", "tc_r_upperarm.", "tc_spine_03.rotateZ")):
                del curves[key]
        distance = speed * count / 60.0 * stance
        for index in range(count + 1):
            phase = index / count
            fast = clip.startswith("tc_run") or clip == "tc_sprint"
            height = pelvis + (0.03 * math.cos(4.0*math.pi*(phase-stance/2-0.25)) if fast else
                               0.025 * math.cos(4.0*math.pi*(phase-stance/2)) if clip in directions else
                               0.005 * math.cos(phase*4.0*math.pi))
            set_keyframe(graph, clip, joint("tc_hips"), "translateY", index + 1, height)
            set_keyframe(graph, clip, joint("tc_spine_03"), "rotateZ", index + 1, 2.0 * math.sin(phase * 2.0 * math.pi))
            if fast:
                set_keyframe(graph, clip, joint("tc_spine_01"), "rotateX", index + 1, 8.0)
                set_keyframe(graph, clip, joint("tc_neck"), "rotateX", index + 1, -4.0)
            for side, offset in (("l", 0.0), ("r", 0.5)):
                t = (phase + offset) % 1.0
                if t < stance:
                    z, y = distance * (0.5 - t / stance), 0.07
                else:
                    swing = (t - stance) / (1.0 - stance)
                    z = distance * (-0.5 + swing * swing * (3.0 - 2.0 * swing))
                    y = 0.07 + lift * math.sin(math.pi * swing) ** 2
                thigh, knee, ankle = leg_pose(side,height,y,z)
                for bone, value in ((f"tc_{side}_thigh", thigh), (f"tc_{side}_knee", knee), (f"tc_{side}_ankle", ankle)):
                    set_keyframe(graph, clip, joint(bone), "rotateX", index + 1, math.degrees(value))
                arm = (1.0 if side == "l" else -1.0) * math.cos(phase * 2.0 * math.pi + offset * 2.0 * math.pi) * (24.0 if fast else 14.0)
                set_keyframe(graph, clip, joint(f"tc_{side}_upperarm"), "rotateY", index + 1, arm)
        set_keyframe(graph, clip, joint("tc_hips"), "rotateY", 1, yaw)
        set_keyframe(graph, clip, joint("tc_hips"), "rotateY", count + 1, yaw)
        take["events"] = [{"frame": 1, "name": "foot_contact_l"}, {"frame": 1 + count / 2, "name": "foot_contact_r"}]
    # Hold both feet in place during breathing instead of lifting the whole rig.
    for clip, pelvis in (("tc_idle", 0.96), ("tc_crouch_idle", 0.70), ("tc_crawl_idle", 0.38)):
        take = graph.animation[clip]
        count = int(take["end_frame"]) - 1
        for index in range(count + 1):
            height = pelvis + 0.003 * math.sin(index / count * 2.0 * math.pi)
            set_keyframe(graph, clip, joint("tc_hips"), "translateY", index + 1, height)
            for side in ("l", "r"):
                thigh,knee,ankle = leg_pose(side,height,0.07,0.0)
                for bone, angle in ((f"tc_{side}_thigh", thigh), (f"tc_{side}_knee", knee), (f"tc_{side}_ankle", ankle)):
                    set_keyframe(graph, clip, joint(bone), "rotateX", index + 1, math.degrees(angle))
    # Landing compression recovers over the full authored clip without sinking feet.
    landing = graph.animation["tc_land"]
    for frame in range(1, int(landing["end_frame"]) + 1):
        phase = (frame - 1) / (landing["end_frame"] - 1)
        height = 0.96 - 0.12 * math.sin(math.pi * phase) ** 2
        set_keyframe(graph, "tc_land", joint("tc_hips"), "translateY", frame, height)
        for side in ("l", "r"):
            thigh,knee,ankle = leg_pose(side,height,0.07,0.0)
            for bone, angle in ((f"tc_{side}_thigh", thigh), (f"tc_{side}_knee", knee), (f"tc_{side}_ankle", ankle)):
                set_keyframe(graph, "tc_land", joint(bone), "rotateX", frame, math.degrees(angle))
    # Arm X is the T-pose twist axis: Y supplies swing, Z lowers the arm.
    for clip, take in graph.animation.items():
        curves = take["layers"]["BaseAnimation"]["curves"]
        for side in ("l", "r"):
            curves.pop(joint(f"tc_{side}_upperarm")+".rotateZ",None)
            curves.pop(joint(f"tc_{side}_upperarm")+".rotateX",None)
            if clip != "tc_melee":
                curves.pop(joint(f"tc_{side}_forearm")+".rotateY",None)
        airborne = clip in {"tc_jump_start", "tc_jump_loop", "tc_fall", "tc_jump"}
        crawling = clip.startswith("tc_crawl")
        if crawling:
            for side in ("l", "r"):
                curves.pop(joint(f"tc_{side}_upperarm")+".rotateY",None)
        attacking = clip == "tc_melee"
        abduction = 45.0 if crawling else 52.0 if airborne else 64.0 if attacking else 72.0
        for frame in (int(take["start_frame"]), int(take["end_frame"])):
            for side, sign in (("l", -1.0), ("r", 1.0)):
                set_keyframe(graph, clip, joint(f"tc_{side}_upperarm"), "rotateZ", frame, sign*abduction)
                if (crawling or not take.get("reference_speed")) and not attacking:
                    set_keyframe(graph, clip, joint(f"tc_{side}_upperarm"), "rotateY", frame, sign*(80.0 if crawling else 25.0 if airborne else 0.0))
                set_keyframe(graph, clip, joint(f"tc_{side}_forearm"), "rotateY", frame, sign*(75.0 if clip.startswith("tc_run") else 28.0 if airborne else 12.0))

    for take in graph.animation.values():
        for layer in take["layers"].values():
            for curve in layer.get("curves", {}).values():
                keys = curve.get("keys", [])
                if keys and any(key["frame"] > take["end_frame"] for key in keys):
                    if len({key["value"] for key in keys}) != 1:
                        raise ValueError("Starter animation curve extends beyond its clip")
                    curve["keys"] = [dict(keys[0], frame=take["start_frame"]), dict(keys[-1], frame=take["end_frame"])]


def build_starter_motion_database(document: FederatedSceneDocument) -> dict[str, Any]:
    """Bake a complete deterministic pose-search corpus for the starter rig."""
    frames: list[dict[str, Any]] = []
    for clip_id, take in sorted(document.rig_graph.animation.items()):
        if clip_id == "tc_melee":
            continue
        if clip_id == "tc_jump_start":
            family = "start"
        elif clip_id in {"tc_jump_loop", "tc_fall", "tc_jump"}:
            family = "air"
        elif clip_id == "tc_land":
            family = "land"
        elif clip_id.startswith("tc_crouch"):
            family = "crouch"
        elif clip_id.startswith("tc_crawl"):
            family = "crawl"
        elif clip_id.startswith("tc_start"):
            family = "start"
        elif clip_id.startswith(("tc_stop", "tc_pivot")):
            continue
        else:
            family = "stand"
        count = max(1, int(take.get("end_frame", 1)) - int(take.get("start_frame", 1)) + 1)
        speed = float(take.get("reference_speed", 0.0) or 0.0)
        direction = math.radians(float(take.get("direction_degrees", 0.0) or 0.0))
        velocity = [round(math.sin(direction) * speed, 6), round(math.cos(direction) * speed, 6)]
        pelvis = 0.38 if family == "crawl" else 0.70 if family == "crouch" else 1.0
        for frame in range(count):
            phase = frame / max(1, count - 1)
            cycle = math.sin(phase * math.tau)
            stride = 0.0 if speed <= 0.0 else 0.18 * cycle
            frames.append({
                "clip_id": clip_id, "frame": frame, "family": family,
                "velocity": velocity, "pelvis_height": round(pelvis + 0.015 * abs(cycle), 6),
                "joints": {
                    "l_hand": [-0.36, round(pelvis + 0.32, 6), round(-stride, 6)],
                    "r_hand": [0.36, round(pelvis + 0.32, 6), round(stride, 6)],
                    "l_ankle": [-0.14, 0.07, round(stride, 6)],
                    "r_ankle": [0.14, 0.07, round(-stride, 6)],
                },
            })
    return {
        "schema": "tech_connector.motion_matching_database.v1",
        "skeleton": "tc_starter_humanoid", "frames": frames,
        "features": ["trajectory_velocity", "pelvis_height", "hands", "ankles"],
    }


def _update_properties(database: AssetDatabase, asset_id: str, values: dict[str, Any]) -> None:
    record = database.asset(asset_id)
    if record is None:
        raise KeyError(asset_id)
    previous = record.source_path.read_bytes()
    tracked = getattr(database._capture, "assets", None)
    original = (tracked or {}).get(asset_id)
    if (hashlib.sha256(previous).hexdigest() != record.content_hash or
            original and (record.content_hash != original["content_hash"] or record.revision != original["revision"])):
        raise ValueError("A concurrent edit changed the starter mesh before binding.")
    payload = json.loads(previous)
    payload.setdefault("properties", {}).update(values)
    content = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    write_reviewed_file(record.source_path, previous, content)
    database.register_asset(record.source_path, record.asset_type, asset_id=record.asset_id, metadata=record.metadata)


def _presentation_variant(visual_style: str, dimensionality: str) -> str:
    if str(visual_style).casefold() == "pixel_8bit":
        return "pixel_8bit"
    if str(dimensionality).casefold() == "2.5d":
        return "side_2_5d"
    return "standard"


def _bone_importance(value: str) -> int:
    key = value.casefold()
    if any(token in key for token in ("hips", "spine", "head", "arm", "leg", "foot", "hand")):
        return 100
    if any(token in key for token in ("finger", "thumb", "lip", "brow", "tongue")):
        return 25
    return 50


def _safe_name(value: str) -> str:
    safe = "_".join(part for part in "".join(character if character.isalnum() else "_" for character in str(value)).split("_") if part)
    if not safe:
        raise ValueError("Starter character name must contain a letter or number.")
    return safe[:80]


__all__ = [
    "STARTER_CHARACTER_SCHEMA", "STARTER_MESH_NATIVE_ID", "STARTER_PROVIDER_ID",
    "STARTER_SKIN_RUNTIME_ID", "STARTER_SKELETON_NATIVE_ID", "StarterCharacterGeometry",
    "StarterCharacterReceipt", "StarterCharacterService", "generate_starter_mannequin_geometry",
]
