"""Cross-provider guarantees for converting live DCC packets to TC assets."""

from __future__ import annotations

import json

import pytest

from tech_connector.game_engine.scene.source_conversion_adapter_service import conversion_readiness
from tech_connector.game_engine.scene import tc_scene_conversion_service as conversion
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from tech_connector.game_engine.scene.tc_native_scene_compiler_service import compile_graph_to_tc_native
from tech_connector.game_engine.integration.scene_snapshot_provider import (
    motionbuilder_scene_snapshot_code,
    unreal_scene_snapshot_code,
)
from tech_connector.game_engine.authoring.rigging_workspace_service import (
    CharacterDefinition,
    create_rig_mapping_marker,
)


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


def test_unmapped_custom_skeleton_gets_source_hierarchy_controls():
    graph = EditableRigGraph()
    root = graph.add_joint("custom_A", joint_id="joint-a")
    middle = graph.add_joint("custom_B", parent_id=root, joint_id="joint-b")
    tip = graph.add_joint("custom_C", parent_id=middle, joint_id="joint-c")
    graph.skins["custom-skin"] = {
        "id": "custom-skin", "mesh_id": "mesh", "joint_ids": [root, middle, tip],
    }

    issues = conversion._generate_native_character_controls(graph, source_provider="maya")

    strategy = graph.metadata["character_conversion_strategy"]
    assert issues == []
    assert strategy["mode"] == "source_hierarchy_fallback"
    assert strategy["reason"] == "character_mapping_incomplete"
    assert strategy["mapping_resolution"] == "auto_detect"
    assert len(conversion._authored_control_ids(graph)) == 3
    assert graph.nodes[f"source_control::{middle}"]["dag_parent_id"] == f"source_control::{root}"
    assert {
        item["target_id"] for item in graph.constraints.values()
        if (item.get("settings") or {}).get("conversion_role") == "custom_rig_fk_driver"
    } == {root, middle, tip}
    root_control = graph.nodes[f"source_control::{root}"]
    moved = list(root_control["attributes"]["matrix"])
    moved[12] = 5.0
    root_control["attributes"]["matrix"] = moved
    evaluated = graph.evaluate_local()
    assert evaluated.ok is True
    assert evaluated.world_matrices[root][12] == pytest.approx(5.0)


def test_existing_custom_controls_are_preserved_instead_of_remapped():
    graph = EditableRigGraph()
    root = graph.add_joint("root_joint", joint_id="root-joint")
    graph.add_node("artist_root_ctrl", "dag.control", node_id="artist-control")
    graph.skins["skin"] = {"id": "skin", "mesh_id": "mesh", "joint_ids": [root]}

    issues = conversion._generate_native_character_controls(graph, source_provider="maya")

    assert issues == []
    assert graph.metadata["character_conversion_strategy"] == {
        "mode": "preserved_source_rig",
        "reason": "authored_controls_available",
        "control_count": 1,
        "source_provider": "maya",
    }
    assert conversion._authored_control_ids(graph) == ["artist-control"]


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
