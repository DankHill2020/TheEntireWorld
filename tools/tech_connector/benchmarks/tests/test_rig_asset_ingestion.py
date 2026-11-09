from __future__ import annotations

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from tech_connector.game_engine.assets import (
    AssetDatabase, AssetProductionService, RigAssetService, SourceAssetService, TCEditorAPI,
    builtin_asset_type_registry, validate_rig_asset,
)
from tech_connector.game_engine.deformation import blend_shape_targets_from_destination_manifest


def _source(root: Path, database: AssetDatabase) -> str:
    source = root / "maya_character.ma"
    source.write_text("//Maya ASCII 2025 scene\n", encoding="utf-8")
    return SourceAssetService(root, database).ingest(source, provider="maya", name="MayaCharacter").asset_id


def _rig_document(*, mapped: bool = True) -> dict:
    marker = {
        "schema": "tech_connector.rig_mapping_identity.v1",
        "definition_id": "studio_human_v2", "behavior_revision": 8,
    } if mapped else {}
    return {
        "name": "HeroRig", "root_node": "root", "rig_mapping_identity": marker,
        "mapping": {"hips": "pelvis", "spine_01": "spine1", "head": "head"},
        "mapping_confidence": 0.94,
        "joints": [
            {"name": "root", "parent": ""},
            {"name": "pelvis", "parent": "root"},
            {"name": "spine1", "parent": "pelvis"},
        ],
        "controls": [
            {"name": "origin_ctrl", "target": "root", "channels": ["translate", "rotate"]},
            {"name": "pelvis_ctrl", "target": "pelvis", "channels": ["translate", "rotate"]},
        ],
        "control_shapes": [
            {"name": "circle", "degree": 3, "points": [[1, 0, 0], [0, 0, 1], [-1, 0, 0]]},
        ],
        "constraints": [
            {"name": "pelvis_parent", "type": "parent", "driver": "pelvis_ctrl", "driven": "pelvis"},
            {"name": "studio_solver", "type": "vendor_magic", "driver": "origin_ctrl", "driven": "root"},
        ],
        "deformers": [
            {"name": "body_skin", "type": "skin", "mesh": "body_geo"},
            {"name": "studio_wrap", "type": "vendor_wrap_v9", "mesh": "dress_geo"},
        ],
        "deformer_evaluation_order": ["body_skin", "studio_wrap"],
        "corrective_shapes": [{"name": "elbow_fix", "deltas": [[10, 0.1, 0.0, 0.0]]}],
        "corrective_drivers": [{"name": "elbow_driver", "type": "angle", "source": "elbow"}],
        "modules": [{"name": "Body", "module_type": "body", "nodes": ["root", "pelvis", "spine1"]}],
        "poses": [{"name": "Bind", "controls": {"origin_ctrl": {}, "pelvis_ctrl": {}}}],
        "neutral_pose": {"origin_ctrl": {}, "pelvis_ctrl": {}},
        "measurements": {"height": 1.72},
        "axis_conventions": {"up": "Y", "forward": "Z", "handedness": "right"},
        "unsupported_nodes": [{"name": "studio_eval", "type": "plugin_node"}],
    }


def test_mapping_matched_rig_becomes_first_class_dependency_graph() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        source_id = _source(root, database); service = RigAssetService(root, database)
        receipt = service.ingest_dcc_rig(source_id, _rig_document(mapped=True))

        assert receipt.match_mode == "mapping_system"
        assert len(receipt.asset_ids) == 10
        assert any("vendor_magic" in warning for warning in receipt.warnings)
        assert any("vendor_wrap_v9" in warning for warning in receipt.warnings)
        definition = service.properties(receipt.rig_definition_asset_id)
        assert definition["match_mode"] == "mapping_system"
        assert [row["name"] for row in definition["controls"]] == ["origin_ctrl", "pelvis_ctrl"]
        assert len(definition["module_asset_ids"]) == 1
        dependency_kinds = {kind for _, kind in database.dependency_edges(receipt.rig_definition_asset_id)}
        assert {"source", "mapping", "module", "control_shapes", "constraints", "deformers", "correctives", "poses", "tests", "calibration"} <= dependency_kinds


def test_unmatched_rig_preserves_relationships_and_requires_review() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        service = RigAssetService(root, database)
        receipt = service.ingest_dcc_rig(_source(root, database), _rig_document(mapped=False))
        assert receipt.match_mode == "auto_detected"
        assert any("require validation" in warning for warning in receipt.warnings)
        definition = service.properties(receipt.rig_definition_asset_id)
        assert [row["parent"] for row in definition["joints"]] == ["", "root", "pelvis"]
        assert definition["unsupported_nodes"][0]["source_owned"] is True
        assert definition["unsupported_nodes"][0]["bake_policy"] == "preserve_or_bake"


def test_rig_validation_rejects_broken_hierarchy_and_source_owned_deformer_without_fallback() -> None:
    hierarchy_issues = validate_rig_asset("tc.rig_definition", {
        "match_mode": "custom",
        "joints": [{"name": "a", "parent": "b"}, {"name": "b", "parent": "a"}],
        "controls": [],
    })
    assert {issue.code for issue in hierarchy_issues} == {"joint_cycle"}
    deformer_issues = validate_rig_asset("tc.deformer_graph", {
        "deformers": [{"name": "plugin", "type": "custom", "source_owned": True}],
    })
    assert {issue.code for issue in deformer_issues} == {"missing_fallback"}


def test_rig_cook_is_deterministic_and_production_manifest_includes_runtime_output() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        service = RigAssetService(root, database)
        receipt = service.ingest_dcc_rig(_source(root, database), _rig_document(mapped=True))
        first = service.cook(receipt.rig_definition_asset_id)
        second = service.cook(receipt.rig_definition_asset_id)
        assert first.content_hash == second.content_hash
        payload = json.loads(first.path.read_text(encoding="utf-8"))
        assert payload["schema"] == "tech_connector.rig_runtime.v1"
        assert payload["properties"]["controls"][1]["name"] == "pelvis_ctrl"

        manifest = AssetProductionService(root, database).cook_manifest([receipt.rig_definition_asset_id])
        cooked = json.loads(manifest.artifact.path.read_text(encoding="utf-8"))
        owner = next(row for row in cooked["assets"] if row["asset_id"] == receipt.rig_definition_asset_id)
        assert any(row["kind"] == "rig_authoring" for row in owner["derived_outputs"])


def test_registry_exposes_all_first_class_rig_types() -> None:
    registry = builtin_asset_type_registry()
    expected = {
        "tc.rig_definition", "tc.rig_mapping", "tc.rig_module", "tc.control_shape_library",
        "tc.constraint_graph", "tc.deformer_graph", "tc.corrective_shape_set", "tc.pose_library",
        "tc.rig_test_pose_set", "tc.rig_calibration_profile",
        "tc.blend_shape_rig", "tc.pose_space_deformer", "tc.muscle_rig",
        "tc.facial_rig", "tc.body_rig", "tc.retarget_profile",
    }
    assert expected <= {descriptor.type_id for descriptor in registry.all()}
    assert all(registry.require(type_id).cooker_id == "rig_authoring" for type_id in expected)


def test_editor_api_exposes_ingest_edit_validate_and_cook() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        api = TCEditorAPI(root, database=database)
        result = api.ingest_dcc_rig(_source(root, database), _rig_document(mapped=True))
        rig_id = result["rig_definition_asset_id"]
        assert result["match_mode"] == "mapping_system"
        assert not [row for row in api.validate_rig_asset(rig_id) if row["severity"] == "error"]
        api.update_first_class_rig_asset(rig_id, {"custom_attributes": [{"name": "stretch", "type": "float"}]})
        assert api.first_class_rig_properties(rig_id)["custom_attributes"][0]["name"] == "stretch"
        assert api.cook_rig_asset(rig_id).path.suffix == ".tcrig"
        assert "ingest_dcc_rig" in api.capability_contract()["rig_operations"]
        assert "build_corrective_transfer_package" in api.capability_contract()["rig_operations"]


def test_live_maya_capture_adapter_preserves_dag_dg_and_source_fallbacks() -> None:
    class FakeMayaBridge:
        def get_scene_snapshot(self, **_kwargs):
            return True, {"scene": "C:/shots/HeroRig.ma", "objects": [{"native_id": "|hero|body_geo"}]}

        def get_rig_topology(self, **_kwargs):
            return True, {
                "schema": "tech_connector.maya.rig_topology.v1", "scene": "C:/shots/HeroRig.ma",
                "nodes": [
                    {"native_id": "|hero|root", "name": "root", "node_type": "dag.joint", "source_type": "joint", "source_order": 0},
                    {"native_id": "|hero|root|pelvis", "name": "pelvis", "node_type": "dag.joint", "source_type": "joint", "dag_parent_native_id": "|hero|root", "source_order": 1},
                    {"native_id": "|hero|pelvis_ctrl", "name": "pelvis_ctrl", "node_type": "dag.control", "source_type": "transform", "source_order": 2,
                     "attribute_specs": {"stretch": {"data_type": "double", "value": 0.0, "keyable": True}}},
                    {"native_id": "studioNode1", "name": "studioNode1", "node_type": "source.opaque", "source_type": "studioSolver", "source_order": 3},
                    {"native_id": "faceBlend", "name": "faceBlend", "node_type": "deformer.blend_shape", "source_type": "blendShape", "source_order": 4,
                     "blend_shape_channels": [{"name": "smile", "index": 0, "weight": 0.0, "plug": "faceBlend.weight[0]", "targets": []}]},
                ],
                "connections": [{"source_node": "|hero|pelvis_ctrl", "source_attribute": "translate", "target_node": "|hero|root|pelvis", "target_attribute": "translate", "connection_type": "attribute"}],
                "constraints": [], "timings_ms": {"total": 12.5},
            }

    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        service = RigAssetService(root, database)
        receipt = service.capture_live_maya_rig(_source(root, database), bridge=FakeMayaBridge())
        values = service.properties(receipt.rig_definition_asset_id)
        assert values["root_node"] == "root"
        assert values["joints"][1]["parent"] == "root"
        assert values["controls"][0]["name"] == "pelvis_ctrl"
        assert values["custom_attributes"][0]["attribute"] == "stretch"
        assert values["unsupported_nodes"][0]["type"] == "studioSolver"
        assert any(
            database.asset(asset_id).asset_type == "tc.blend_shape_rig"
            for asset_id in receipt.asset_ids
        )
        assert receipt.match_mode == "auto_detected"


def test_specialist_rig_assets_are_created_only_when_source_contains_them() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        document = _rig_document(mapped=True)
        document.update({
            "blend_shapes": [{"name": "smile", "targets": ["smile_left", "smile_right"]}],
            "pose_space_deformers": [{"name": "shoulder_psd", "driver": "shoulder.rotateZ"}],
            "muscles": [{"name": "bicep_l", "attachments": ["upperarm_l", "lowerarm_l"]}],
            "facial_rig": {"controls": [{"name": "jaw_ctrl"}], "solver": {"type": "facs"}},
            "body_rig": {"controls": [{"name": "cog_ctrl"}], "modules": [{"name": "spine"}]},
            "retarget_profile": {"chain_mapping": [{"source": "Left Arm", "target": "Left Arm"}]},
        })
        service = RigAssetService(root, database)
        receipt = service.ingest_dcc_rig(_source(root, database), document)
        types = {database.asset(asset_id).asset_type for asset_id in receipt.asset_ids}
        assert {
            "tc.blend_shape_rig", "tc.pose_space_deformer", "tc.muscle_rig",
            "tc.facial_rig", "tc.body_rig", "tc.retarget_profile",
        } <= types
        definition = service.properties(receipt.rig_definition_asset_id)
        assert len(definition["specialist_asset_ids"]) == 6
        assert sum(kind == "specialist_rig" for _, kind in database.dependency_edges(receipt.rig_definition_asset_id)) == 6


def test_portable_rig_document_round_trip_preserves_authored_relationships() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        service = RigAssetService(root, database); source = _rig_document(mapped=True)
        source.update({
            "blend_shapes": [{"name": "smile"}],
            "pose_space_deformers": [{"name": "shoulder_psd", "driver": "shoulder"}],
            "muscles": [{"name": "bicep_l"}],
            "facial_rig": {"controls": [{"name": "jaw_ctrl"}]},
            "body_rig": {"controls": [{"name": "cog_ctrl"}]},
            "retarget_profile": {"chain_mapping": [{"source": "Arm", "target": "Arm"}]},
        })
        receipt = service.ingest_dcc_rig(_source(root, database), source)
        restored = service.export_rig_document(receipt.rig_definition_asset_id)
        assert restored["schema"] == "tech_connector.rig_interchange.v1"
        assert restored["joints"] == source["joints"]
        assert restored["controls"] == source["controls"]
        assert restored["mapping"] == source["mapping"]
        assert restored["constraints"][0]["driver"] == "pelvis_ctrl"
        assert restored["deformers"][0]["type"] == "skin"
        assert restored["control_shapes"][0]["points"] == source["control_shapes"][0]["points"]
        assert restored["blend_shapes"] == source["blend_shapes"]
        assert restored["facial_rig"]["controls"] == source["facial_rig"]["controls"]
        round_trip = service.ingest_dcc_rig(
            receipt.source_asset_id, restored, folder="Assets/Rigging/RoundTrip",
        )
        specialist_types = {
            database.asset(asset_id).asset_type for asset_id in round_trip.asset_ids
            if database.asset(asset_id).asset_type in {
                "tc.blend_shape_rig", "tc.pose_space_deformer", "tc.muscle_rig",
                "tc.facial_rig", "tc.body_rig", "tc.retarget_profile",
            }
        }
        assert len(specialist_types) == 6


def test_destination_golden_manifest_round_trips_losslessly() -> None:
    with TemporaryDirectory() as directory:
        root = Path(directory); database = AssetDatabase(root / "assets.sqlite3")
        document = _rig_document(mapped=True)
        document.update({
            "vertex_count": 16,
            "blend_shapes": [{
                "name": "smile", "target_id": "smile",
                "frames": [{"weight": 1.0, "deltas": {"2": [0.1, 0.0, 0.0]}}],
                "in_betweens": [{"weight": 0.5, "deltas": {"2": [0.04, 0.0, 0.0]}}],
                "driver": {"driver_id": "face.smile", "center": 1.0, "width": 0.25, "gain": 1.0, "mode": "replace"},
            }],
        })
        service = RigAssetService(root, database)
        receipt = service.ingest_dcc_rig(_source(root, database), document)
        blend_asset_id = next(
            asset_id for asset_id in receipt.asset_ids
            if database.asset(asset_id).asset_type == "tc.blend_shape_rig"
        )
        values = service.properties(blend_asset_id)
        assert values["corrective_shape_set_asset_id"]
        destinations = ("maya", "blender", "houdini", "unreal", "unity", "usd", "fbx", "gltf")
        package = service.build_corrective_transfer_package(blend_asset_id, destinations=destinations)
        assert set(package["destinations"]) == set(destinations)
        assert package["vertex_count"] == 16
        for destination, manifest in package["destinations"].items():
            restored = blend_shape_targets_from_destination_manifest(
                manifest, expected_destination=destination,
            )
            assert {target.target_id for target in restored} == {"smile", "elbow_fix"}
            assert manifest["portable_sidecar"]["schema"] == "tech_connector.blend_shape.v1"
        assert "expand_inbetweens_to_channels" in package["destinations"]["unreal"]["required_bakes"]
        assert "bake_corrective_driver_curve" in package["destinations"]["unreal"]["required_bakes"]
        assert not package["destinations"]["maya"]["required_bakes"]

