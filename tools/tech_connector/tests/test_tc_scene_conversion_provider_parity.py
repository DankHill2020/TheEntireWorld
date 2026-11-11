"""Cross-provider guarantees for converting live DCC packets to TC assets."""

from __future__ import annotations

import array
import json

import pytest

from tech_connector.game_engine.scene.source_conversion_adapter_service import conversion_readiness
from tech_connector.game_engine.scene import tc_scene_conversion_service as conversion
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from tech_connector.game_engine.scene.tc_native_scene_compiler_service import compile_graph_to_tc_native
from tech_connector.game_engine.scene.native_fbx_service import NativeFbxAsset
from tech_connector.game_engine.integration.scene_snapshot_provider import (
    blender_scene_snapshot_code,
    motionbuilder_scene_snapshot_code,
    unreal_scene_snapshot_code,
)
from tech_connector.game_engine.scene.coordinate_space_service import (
    provider_matrix_to_shared,
    shared_matrix_to_provider_native,
)
from tech_connector.game_engine.authoring.rigging_workspace_service import (
    CharacterDefinition,
    create_rig_mapping_marker,
)
from tech_connector.game_engine.authoring.rig_evaluation_service import rig_runtime_capabilities


STATIC_PROVIDERS = ("maya", "blender", "houdini", "3dsmax", "motionbuilder", "unreal", "unity")


def _snapshot(provider: str, *, complete: bool = True) -> dict:
    geometry = {
        "representation": "mesh",
        "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
        "faces": [[0, 1, 2]] if complete else [],
    }
    return {
        "provider_id": provider,
        "scene": f"C:/scene/{provider}_demo.scene",
        "unit_linear": "centimeters",
        "up_axis": "y",
        "objects": [
            {
                "native_id": "root|meshA",
                "name": "meshA",
                # 3ds Max reports its source class instead of the word mesh.
                "type": "Editable_Poly" if provider == "3dsmax" else "mesh",
                "geometry": geometry,
                "material": {"name": "Demo", "source_material_id": "matA"},
            },
            {
                "native_id": "root|meshB",
                "name": "meshB",
                "type": "mesh",
                "geometry": {
                    "representation": "mesh",
                    "vertices": [[0, 0, 0], [0, 0, 1], [0, 1, 0]],
                    "faces": [[0, 1, 2]],
                },
            },
        ],
        "cameras": [],
    }


@pytest.mark.parametrize("provider", STATIC_PROVIDERS)
def test_static_provider_packet_becomes_standalone_tc_scene(provider):
    result = conversion.convert_scene_packets_to_tc(_snapshot(provider), source_provider=provider)

    assert result.scene_snapshot["provider_id"] == "tech_connector"
    assert result.report["counts"]["meshes"] == 2
    assert result.report["runtime_guarantee"]["standalone_runtime_ready"] is True
    assert result.report["runtime_guarantee"]["mode"] == "static_scene"
    assert result.report["status"] == "converted"
    assert all(item["source_ref"]["provider_id"] == provider for item in result.scene_snapshot["objects"])


@pytest.mark.parametrize("provider", STATIC_PROVIDERS)
def test_selection_conversion_packages_only_the_requested_object(provider):
    result = conversion.convert_scene_packets_to_tc(
        _snapshot(provider),
        source_provider=provider,
        source_native_id="root|meshB",
        scope="selection",
    )

    assert len(result.scene_snapshot["objects"]) == 1
    assert result.scene_snapshot["objects"][0]["source_ref"]["native_id"] == "root|meshB"
    assert result.scene_snapshot["isolation"]["selected_only"] is True


def test_incomplete_polygon_packet_is_not_labeled_runtime_ready():
    result = conversion.convert_scene_packets_to_tc(
        {**_snapshot("blender", complete=False), "objects": [_snapshot("blender", complete=False)["objects"][0]]},
        source_provider="blender",
    )

    guarantee = result.report["runtime_guarantee"]
    assert guarantee["standalone_runtime_ready"] is False
    assert guarantee["incomplete_meshes"] == ["root|meshA"]
    assert result.report["status"] == "converted_with_warnings"


@pytest.mark.parametrize("provider", STATIC_PROVIDERS)
def test_registered_static_provider_claims_match_live_conversion(provider):
    readiness = conversion_readiness(provider)
    assert readiness["live_bridge"] is True
    assert readiness["static_scene_conversion_ready"] is True
    assert "static_scene" in readiness["fully_functional_modes"]
    assert readiness["automatic_character_interchange_ready"] is True
    assert "character_interchange" in readiness["fully_functional_modes"]


def test_generic_live_capture_uses_provider_bridge_and_applies_selection(monkeypatch):
    calls = []

    class Bridge:
        def get_scene_snapshot(self, **kwargs):
            calls.append(kwargs)
            return True, _snapshot("blender")

    monkeypatch.setattr(conversion, "_scene_snapshot_bridge", lambda provider: Bridge())
    snapshot, issues = conversion.capture_live_scene(
        "blender", 7021, source_native_id="root|meshB", scope="selection"
    )

    assert calls[0]["port"] == 7021
    assert calls[0]["include_geometry"] is True
    assert [item["native_id"] for item in snapshot["objects"]] == ["root|meshB"]
    assert issues == []


def test_flat_unity_mesh_buffers_are_normalized_for_the_tc_viewport():
    snapshot = _snapshot("unity")
    snapshot["unit_linear"] = "meters"
    snapshot["objects"] = [{
        "native_id": "unity-mesh",
        "name": "Unity Mesh",
        "type": "MeshRenderer",
        "geometry": {
            "representation": "mesh",
            "vertices_f32": [0, 0, 0, 1, 0, 0, 0, 1, 0],
            "indices": [0, 1, 2],
            "normals_f32": [0, 0, 1, 0, 0, 1, 0, 0, 1],
            "uvs_f32": [0, 0, 1, 0, 0, 1],
        },
    }]
    result = conversion.convert_scene_packets_to_tc(snapshot, source_provider="unity")
    geometry = result.scene_snapshot["objects"][0]["geometry"]
    assert geometry["vertices"] == [[0, 0, 0], [100, 0, 0], [0, 100, 0]]
    assert geometry["faces"] == [[0, 1, 2]]
    assert len(geometry["normals"]) == 3
    assert geometry["uvs"] == [[0, 0], [1, 0], [0, 1]]
    assert result.report["runtime_guarantee"]["standalone_runtime_ready"] is True


def test_blender_affine_matrices_are_axis_converted_and_round_trip_to_native_space():
    native = [
        1, 0, 0, 0,
        0, 0, 1, 0,
        0, -1, 0, 0,
        1, 2, 3, 1,
    ]

    shared = provider_matrix_to_shared("blender", native, "meters", "z")
    restored = shared_matrix_to_provider_native("blender", shared, "meters", "z")

    assert shared[12:15] == pytest.approx([100.0, 300.0, -200.0])
    assert restored == pytest.approx(native)


def test_blender_snapshot_captures_exact_world_matrix_and_rotation_mode():
    source = blender_scene_snapshot_code()
    compile(source, "<blender_scene_snapshot>", "exec")
    assert '"world_matrix": _row_matrix(obj.matrix_world)' in source
    assert '"rotation_mode": str(obj.rotation_mode)' in source


def test_conversion_embeds_untouched_source_packet_and_reconnectable_source_record():
    snapshot = _snapshot("blender")
    snapshot["objects"][0].update({
        "world_matrix": list(range(16)),
        "custom_properties": {"asset_guid": "hero-42", "department": "lookdev"},
        "modifiers": [{"type": "NODES", "node_group": "HeroProcedural"}],
    })

    result = conversion.convert_scene_packets_to_tc(snapshot, source_provider="blender")

    preserved = json.loads(result.blobs[conversion.EMBEDDED_SOURCE_PACKET_BLOB])
    assert preserved == snapshot
    source_record = result.document.sources[1]
    assert source_record["provider"] == "blender"
    assert source_record["source_path"] == snapshot["scene"]
    assert source_record["snapshot_blob"] == conversion.EMBEDDED_SOURCE_PACKET_BLOB
    assert source_record["non_destructive"] is True
    fidelity = result.report["fidelity"]
    assert fidelity["assessment"] == "evidence_based_not_lossless_claim"
    assert fidelity["dimensions"]["metadata"]["status"] == "preserved_sidecar"
    assert fidelity["dimensions"]["procedural_features"]["status"] == "reconstructable_source_interchange"
    assert fidelity["dimensions"]["procedural_features"]["direct_tc_runtime"] is False
    assert fidelity["limitations"]


def test_round_trip_contract_maps_source_ids_without_authorizing_source_mutation():
    result = conversion.convert_scene_packets_to_tc(_snapshot("maya"), source_provider="maya")

    contract = result.document.rig_graph.metadata["round_trip_contract"]
    source_id = "root|meshA"
    assert contract["source_to_tc_object_ids"][source_id] == conversion.stable_tc_id(
        "node", "maya", source_id
    )
    assert contract["write_policy"] == "tc_override_layer"
    assert contract["source_mutation"] == "never_implicit"
    assert len(contract["source_packet_sha256"]) == 64
    assert result.report["validation"]["valid"] is True
    assert result.report["validation"]["checks"]["object_mappings"] == 2


def test_conversion_package_validation_rejects_tampered_source_evidence():
    result = conversion.convert_scene_packets_to_tc(_snapshot("unity"), source_provider="unity")
    result.blobs[conversion.EMBEDDED_SOURCE_PACKET_BLOB] += b" "

    validation = conversion._validate_conversion_package(result.document, result.blobs)

    assert validation["valid"] is False
    assert "hash does not match" in " ".join(validation["errors"])


def test_capability_plan_orders_interchange_before_source_reference_for_missing_features():
    blender = conversion_readiness("blender")["feature_transfer_plan"]
    maya = conversion_readiness("maya")["feature_transfer_plan"]

    assert blender["rigging"]["direct_tc_runtime"] is False
    assert blender["rigging"]["fallback_chain"][:2] == ["usd", "gltf"]
    assert blender["rigging"]["fallback_chain"][-1] == "non_destructive_source_reference"
    assert maya["rigging"]["direct_tc_runtime"] is True
    assert maya["procedural"]["direct_tc_runtime"] is False


def test_motionbuilder_live_snapshot_requests_polygon_geometry_and_materials():
    source = motionbuilder_scene_snapshot_code(include_geometry=True, include_materials=True)
    compile(source, "<motionbuilder_scene_snapshot>", "exec")
    assert "geometry.VertexGet" in source
    assert "geometry.PolygonVertexIndex" in source
    assert '"include_geometry": include_geometry' in source


def test_unreal_live_snapshot_reads_actor_local_mesh_descriptions():
    source = unreal_scene_snapshot_code()
    compile(source, "<unreal_scene_snapshot>", "exec")
    assert "static_mesh.get_mesh_description(0)" in source
    assert "description.get_triangle_vertices" in source
    assert "actor_transform.inverse_transform_location" in source


def test_native_compiler_keeps_one_skin_per_mesh_on_shared_skeleton():
    graph = EditableRigGraph()
    graph.skins = {
        "skin-a": {
            "id": "skin-a", "mesh_id": "mesh-a", "joint_ids": [],
            "source_ref": {"native_id": "skeleton", "mesh_native_id": "mesh-a"},
        },
        "skin-b": {
            "id": "skin-b", "mesh_id": "mesh-b", "joint_ids": [],
            "source_ref": {"native_id": "skeleton", "mesh_native_id": "mesh-b"},
        },
    }
    receipt = compile_graph_to_tc_native(graph, "blender")
    assert len(graph.skins) == 2
    assert receipt["skin_ids"]["skin-a"] != receipt["skin_ids"]["skin-b"]


def test_unmapped_skeleton_without_rig_graph_is_not_given_invented_controls():
    graph = EditableRigGraph()
    root = graph.add_joint("custom_A", joint_id="joint-a")
    middle = graph.add_joint("custom_B", parent_id=root, joint_id="joint-b")
    tip = graph.add_joint("custom_C", parent_id=middle, joint_id="joint-c")
    graph.skins["custom-skin"] = {
        "id": "custom-skin", "mesh_id": "mesh", "joint_ids": [root, middle, tip],
    }

    issues = conversion._generate_native_character_controls(graph, source_provider="maya")

    strategy = graph.metadata["character_conversion_strategy"]
    assert len(issues) == 1
    assert strategy["mode"] == "baked_skeleton_only"
    assert strategy["reason"] == "character_mapping_incomplete"
    assert strategy["mapping_resolution"] == "auto_detect"
    assert strategy["generated_fallback_controls"] is False
    assert conversion._authored_control_ids(graph) == []


def test_existing_custom_controls_are_preserved_instead_of_remapped():
    graph = EditableRigGraph()
    root = graph.add_joint("root_joint", joint_id="root-joint")
    graph.add_node("artist_root_ctrl", "dag.control", node_id="artist-control")
    graph.nodes["artist-control"]["attributes"]["drive"] = 0.0
    graph.connect_attributes("artist-control", "drive", root, "rotateX")
    graph.skins["skin"] = {"id": "skin", "mesh_id": "mesh", "joint_ids": [root]}

    issues = conversion._generate_native_character_controls(graph, source_provider="maya")

    assert issues == []
    strategy = graph.metadata["character_conversion_strategy"]
    assert strategy["mode"] == "reconstructed_source_rig"
    assert strategy["reason"] == "authored_controls_and_connections_available"
    assert strategy["control_count"] == 1
    assert strategy["connection_count"] == 1
    assert strategy["generated_fallback_controls"] is False
    assert conversion._authored_control_ids(graph) == ["artist-control"]


def test_recognized_legacy_mapping_rig_is_rebuilt_without_dcc_proxies():
    graph = EditableRigGraph()
    pelvis = graph.add_joint("pelvis", joint_id="pelvis")
    # Maya joints expose both an exact local matrix and decomposed TRS values.
    # The matrix must remain authoritative because TRS alone omits jointOrient.
    graph.nodes[pelvis]["attributes"]["translate"] = [999.0, 0.0, 0.0]
    spine = graph.add_joint("spine1", parent_id=pelvis, joint_id="spine1")
    neck = graph.add_joint("neck1", parent_id=spine, joint_id="neck1")
    graph.add_joint("head1", parent_id=neck, joint_id="head1")
    for side in ("l", "r"):
        arm = graph.add_joint(f"{side}_upperarm", parent_id=spine, joint_id=f"{side}_upperarm")
        forearm = graph.add_joint(f"{side}_lowerarm", parent_id=arm, joint_id=f"{side}_lowerarm")
        graph.add_joint(f"{side}_hand", parent_id=forearm, joint_id=f"{side}_hand")
        thigh = graph.add_joint(f"{side}_thigh", parent_id=pelvis, joint_id=f"{side}_thigh")
        knee = graph.add_joint(f"{side}_knee", parent_id=thigh, joint_id=f"{side}_knee")
        graph.add_joint(f"{side}_ankle", parent_id=knee, joint_id=f"{side}_ankle")
    graph.add_node("body_geo", "geometry.mesh", node_id="body_geo")
    graph.skins["body_skin"] = {
        "id": "body_skin", "mesh_id": "body_geo", "joint_ids": list(graph.joints),
        "deformation_mode": "linear_blend_skinning",
    }
    for name in conversion._TC_MAPPING_RIG_SIGNATURE:
        graph.add_node(name, "dag.control", node_id=f"source::{name}")
    graph.add_node(
        "maya_follicle", "source.opaque", node_id="source::follicle",
        source_type="follicle", portable=False,
        source_ref={"provider_id": "maya", "native_id": "maya_follicle"},
    )

    rebuilt, issues = conversion._rebuild_recognized_mapping_rig(
        graph, source_provider="maya"
    )

    assert rebuilt is True
    assert issues == []
    assert graph.metadata["character_conversion_strategy"]["mode"] == "create_rig_from_mapping"
    assert graph.metadata["character_conversion_strategy"]["source_dependency_graph_replaced"] is True
    assert "source::follicle" not in graph.nodes
    assert conversion._authored_control_ids(graph)
    assert all(node.get("evaluation_mode") == "local" for node in graph.nodes.values())
    assert rig_runtime_capabilities(graph)["requires_source_or_baked_evaluation"] is False
    pelvis_control = next(
        node_id for node_id, node in graph.nodes.items()
        if node.get("name") == "pelvis_Hips_ctrl"
    )
    assert graph.evaluate_local().world_matrices[pelvis_control][12:15] == pytest.approx([0.0, 0.0, 0.0])


def test_native_control_snapshot_uses_composed_world_positions():
    graph = EditableRigGraph()
    parent_matrix = [
        1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 10, 20, 30, 1,
    ]
    child_matrix = [
        1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 5, 0, 0, 1,
    ]
    parent = graph.add_node(
        "parent_ctrl", "dag.control", node_id="parent", attributes={"matrix": parent_matrix}
    )
    graph.add_node(
        "child_ctrl", "dag.control", node_id="child", parent_id=parent,
        attributes={"matrix": child_matrix},
    )

    snapshot = conversion._snapshot_with_native_rig_controls(
        {"objects": []}, graph
    )
    child = next(item for item in snapshot["objects"] if item["native_id"] == "child")

    assert child["translation"] == pytest.approx([15.0, 20.0, 30.0])
    bbox = child["bbox"]
    assert [(bbox[axis] + bbox[axis + 3]) * 0.5 for axis in range(3)] == pytest.approx(
        [15.0, 20.0, 30.0]
    )


def test_native_scene_reconstructs_controls_constraints_and_driver_connections():
    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    asset = NativeFbxAsset("custom.blend", {
        "unit_scale": 1.0,
        "rig_nodes": [{
            "native_id": "artist_ctrl", "name": "artist_ctrl",
            "node_type": "dag.control", "source_type": "empty",
            "local_matrix": identity, "world_matrix": identity,
            "custom_properties": {"drive": 0.25},
        }],
        "armatures": [{
            "native_id": "Rig", "name": "Rig", "world_matrix": identity,
            "bones": [{"name": "custom_joint", "parent": "", "matrix_local": identity}],
            "constraints": [{
                "bone": "custom_joint", "type": "COPY_TRANSFORMS",
                "target_object": "artist_ctrl", "subtarget": "",
            }],
        }],
        "rig_connections": [{
            "source_native_id": "artist_ctrl", "source_attribute": "drive",
            "target_native_id": "Rig:custom_joint", "target_attribute": "rotateX",
            "connection_type": "driver_expression", "expression": "drive * 2.0",
            "variable": "drive", "variable_type": "SINGLE_PROP",
        }],
        "meshes": [], "actions": [],
    }, array.array("f"), array.array("I"))

    graph, native_blobs = asset.to_editable_rig_graph()

    control_id = "native_fbx::rig::artist_ctrl"
    joint_id = "native_fbx::Rig::custom_joint"
    assert graph.nodes[control_id]["node_type"] == "dag.control"
    assert graph.nodes[control_id]["attribute_specs"]["drive"]["value"] == 0.25
    assert next(iter(graph.constraints.values()))["source_ids"] == [control_id]
    connection = next(iter(graph.connections.values()))
    assert connection["source_node"] == control_id
    assert connection["target_node"] == joint_id
    assert connection["expression"] == "drive * 2.0"
    assert json.loads(native_blobs["native_fbx/manifest.json"])["rig_nodes"][0]["native_id"] == "artist_ctrl"


def test_native_scene_conversion_preserves_manifest_and_packed_buffers_with_hashes():
    identity = [
        1.0, 0.0, 0.0, 0.0,
        0.0, 1.0, 0.0, 0.0,
        0.0, 0.0, 1.0, 0.0,
        0.0, 0.0, 0.0, 1.0,
    ]
    asset = NativeFbxAsset("hero.fbx", {
        "schema": "tech_connector.native_fbx_asset.v1",
        "source_format": "fbx",
        "unit_scale": 0.01,
        "meshes": [{
            "native_id": "HeroMesh", "name": "HeroMesh",
            "vertex_count": 3, "triangle_count": 1,
            "position_float_offset": 0, "triangle_index_offset": 0,
            "world_matrix": identity,
            "materials": [{"name": "HeroMaterial", "source_material_id": "mat-1"}],
        }],
        "armatures": [], "rig_nodes": [], "actions": [],
        "asset_metadata": {"authoring_tool": "Maya"},
    }, array.array("f", [0, 0, 0, 1, 0, 0, 0, 1, 0]), array.array("I", [0, 1, 2]))

    result = conversion.convert_native_scene_asset_to_tc(asset, source_provider="maya")

    preserved = json.loads(result.blobs[conversion.EMBEDDED_SOURCE_PACKET_BLOB])
    native_asset = preserved["native_scene_asset"]
    assert native_asset["source_format"] == "fbx"
    assert set(native_asset["blobs"]) == {"manifest.json", "buffers.f32", "buffers.u32"}
    assert json.loads(result.blobs["native_fbx/manifest.json"])["asset_metadata"]["authoring_tool"] == "Maya"
    assert result.report["fidelity"]["dimensions"]["native_scene_asset"]["status"] == "preserved"
    assert result.report["validation"]["checks"]["native_scene_blobs"] == 3
    assert result.report["validation"]["valid"] is True


def test_mapping_identity_is_portable_and_detectable_from_dcc_attributes():
    definition = CharacterDefinition(
        "Hero",
        slots={"Reference": "root", "Hips": "pelvis", "Head": "head"},
        source_provider="maya",
    )
    marker = create_rig_mapping_marker(definition, builder_host="maya", behavior_revision=8)
    graph = EditableRigGraph()
    graph.add_node("root", "dag.joint", node_id="root")
    graph.nodes["root"]["attribute_specs"]["tcRigMappingMarker"] = {
        "data_type": "string",
        "value": json.dumps(marker),
    }

    detected = conversion._extract_rig_mapping_identity(graph)

    assert detected["schema"] == "tech_connector.rig_mapping_identity.v1"
    assert detected["builder"] == "tech_connector.create_rig_from_mapping"
    assert detected["builder_host"] == "maya"
    assert len(detected["mapping_fingerprint"]) == 64


def test_mapping_marker_resolves_after_namespace_changes_before_auto_detect():
    definition = CharacterDefinition(
        "Hero",
        slots={"Reference": "old:root", "Hips": "old:pelvis", "Head": "old:head"},
        source_provider="maya",
    )
    marker = create_rig_mapping_marker(definition, builder_host="maya")
    joints = [
        {"id": "native::new:root", "name": "new:root"},
        {"id": "native::new:pelvis", "name": "new:pelvis"},
        {"id": "native::new:head", "name": "new:head"},
    ]

    resolved = conversion._definition_from_mapping_marker(marker, joints, CharacterDefinition)

    assert resolved.slots == {
        "Reference": "native::new:root",
        "Hips": "native::new:pelvis",
        "Head": "native::new:head",
    }
    assert resolved.metadata["mapping_method"] == "portable_rig_marker"
