"""Fidelity extensions for procedural evidence, source embedding, and write-back."""

from __future__ import annotations

import json
from pathlib import Path

from tech_connector.game_engine.integration.scene_snapshot_provider import (
    blender_scene_snapshot_code,
    houdini_scene_snapshot_code,
    max_scene_snapshot_code,
    motionbuilder_scene_snapshot_code,
    unreal_scene_snapshot_code,
)
from tech_connector.game_engine.scene import tc_scene_conversion_service as conversion
from tech_connector.game_engine.scene.procedural_interchange_service import (
    build_portable_procedural_graph,
    capture_procedural_interchange,
    execute_procedural_reconstruction,
    procedural_reconstruction_plan,
)
from tech_connector.game_engine.scene.solver_capsule_replay_service import sample_solver_capsule
from tech_connector.game_engine.scene.round_trip_writeback_service import (
    execute_round_trip_writeback,
    mesh_topology_sha256,
    prepare_round_trip_writeback,
)
from tech_connector.game_engine.scene import round_trip_writeback_service as writeback
from tech_connector.game_engine.scene.procedural_reconstruction_handlers import (
    connected_reconstruction_hook_adapters,
)
from tech_connector.game_engine.scene.solver_result_capsule_service import (
    build_solver_result_capsule,
    validate_solver_result_capsule,
)
from tech_connector.game_engine.scene.source_embedding_service import embed_source_file, restore_embedded_source
from tech_connector.bridges.unity.unity_bridge import UnityBridge
from tech_connector.game_engine.scene.unreal_procedural_reconstruction_service import (
    reconstruct_blueprint_payload,
    reconstruct_niagara_payload,
)


def _snapshot(scene: str, provider: str = "blender") -> dict:
    return {
        "provider_id": provider,
        "scene": scene,
        "unit_linear": "meters" if provider == "blender" else "centimeters",
        "up_axis": "z" if provider == "blender" else "y",
        "objects": [{
            "native_id": "Hero",
            "name": "Hero",
            "type": "mesh",
            "translation": [1, 2, 3],
            "rotation": [0, 0, 0],
            "rotation_order": "XYZ",
            "scale": [1, 1, 1],
            "world_matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1, 2, 3, 1],
            "geometry": {
                "representation": "mesh",
                "vertices": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
                "faces": [[0, 1, 2]],
            },
            "modifiers": [{
                "name": "GeometryNodes",
                "type": "NODES",
                "geometry_nodes": {"name": "HeroGraph", "nodes": [{"name": "Input", "type": "NodeGroupInput"}]},
            }],
        }],
        "cameras": [],
    }


def test_procedural_sidecar_registers_native_reconstruction_hooks():
    interchange = capture_procedural_interchange(_snapshot("Hero.blend"), provider="blender")
    plan = procedural_reconstruction_plan(interchange, target_provider="blender")

    assert interchange["entry_count"] >= 2
    assert interchange["registered_hook_count"] >= 2
    assert any(item["feature"] == "modifiers" for item in interchange["entries"])
    assert plan["native_reconstruction_count"] >= 2
    assert plan["approved"] is False
    assert execute_procedural_reconstruction(plan, {}, approved=False)["status"] == "approval_required"
    calls = []
    adapters = {
        operation["hook"]: lambda incoming: calls.append(incoming["source_path"]) or {"ok": True}
        for operation in plan["operations"] if operation["hook"]
    }
    applied = execute_procedural_reconstruction(
        plan, adapters, approved=True, dry_run=False
    )
    assert applied["status"] == "applied"
    assert calls


def test_conversion_embeds_procedural_receipt_and_bake_limitations(tmp_path):
    source = tmp_path / "Hero.blend"
    source.write_bytes(b"BLENDER-SOURCE")
    snapshot = _snapshot(str(source))
    snapshot["deformation_samples"] = {"Hero": {"1": [[0, 0, 0]]}}

    result = conversion.convert_scene_packets_to_tc(
        snapshot,
        source_provider="blender",
        conversion_path="native_interchange",
        interchange_format="fbx",
    )

    sidecar = json.loads(result.blobs[conversion.EMBEDDED_PROCEDURAL_INTERCHANGE_BLOB])
    assert sidecar["entry_count"] >= 2
    assert result.report["bake_receipt"]["evaluated_fallback_used"] is True
    assert "modifiers" in result.report["bake_receipt"]["preserved_source_only_features"]
    assert result.report["validation"]["checks"]["procedural_interchange"] == 1
    assert result.report["solver_result_capsule"]["channel_count"] == 1
    assert result.report["validation"]["checks"]["solver_capsule_channels"] == 1


def test_original_source_embedding_is_opt_in_bounded_and_hash_validated(tmp_path):
    source = tmp_path / "Hero.blend"
    source.write_bytes(b"native-source-bytes")

    embedded = conversion.convert_scene_packets_to_tc(
        _snapshot(str(source)),
        source_provider="blender",
        embed_original_source=True,
        max_embedded_source_bytes=1024,
    )
    receipt = embedded.document.metadata["source_embedding"]
    assert receipt["embedded"] is True
    assert embedded.blobs[receipt["blob"]] == b"native-source-bytes"
    assert embedded.report["validation"]["checks"]["embedded_source_files"] == 1

    bounded = conversion.convert_scene_packets_to_tc(
        _snapshot(str(source)),
        source_provider="blender",
        embed_original_source=True,
        max_embedded_source_bytes=4,
    )
    assert bounded.document.metadata["source_embedding"]["embedded"] is False
    assert bounded.document.metadata["source_embedding"]["reason"] == "source_exceeds_embedding_limit"


def test_large_embedded_source_streams_in_verified_chunks_and_restores(tmp_path):
    source = tmp_path / "large.blend"
    source.write_bytes(b"a" * (1024 * 1024) + b"b" * (1024 * 1024) + b"tail")
    receipt, blobs = embed_source_file(source, enabled=True, max_bytes=4 * 1024 * 1024, chunk_bytes=1024 * 1024)
    assert receipt["storage"] == "chunked_blobs"
    assert len(receipt["chunks"]) == 3
    restored = restore_embedded_source(receipt, blobs, tmp_path / "restored.blend")
    assert restored.read_bytes() == source.read_bytes()


def test_writeback_requires_approval_and_uses_verified_source_mapping(tmp_path):
    source = tmp_path / "Hero.blend"
    source.write_bytes(b"source")
    result = conversion.convert_scene_packets_to_tc(
        _snapshot(str(source)), source_provider="blender"
    )
    tc_id = result.report["fidelity"]["round_trip"]["source_to_tc_object_ids"]["Hero"]
    plan = prepare_round_trip_writeback(
        result.document,
        result.blobs,
        [{"tc_id": tc_id, "changes": {"translation": [100, 300, -200], "visible": False}}],
    )

    assert plan["valid"] is True
    assert plan["operations"][0]["source_native_id"] == "Hero"
    assert plan["operations"][0]["changes"]["translation"] == [1.0, 2.0, 3.0]
    assert execute_round_trip_writeback(plan, object(), approved=False)["status"] == "approval_required"
    assert execute_round_trip_writeback(plan, object(), approved=True, dry_run=True)["mutated"] is False

    calls = []

    class Bridge:
        def apply_round_trip_patch(self, operations, **kwargs):
            calls.append((operations, kwargs))
            return True, {"applied": len(operations)}

    applied = execute_round_trip_writeback(plan, Bridge(), approved=True, dry_run=False)
    assert applied["status"] == "applied"
    assert applied["mutated"] is True
    assert len(calls[0][0]) == 1


def test_writeback_refuses_changed_source_file(tmp_path):
    source = tmp_path / "Hero.ma"
    source.write_bytes(b"before")
    result = conversion.convert_scene_packets_to_tc(
        _snapshot(str(source), "maya"), source_provider="maya"
    )
    source.write_bytes(b"after-with-different-size")
    tc_id = result.report["fidelity"]["round_trip"]["source_to_tc_object_ids"]["Hero"]

    plan = prepare_round_trip_writeback(
        result.document,
        result.blobs,
        [{"tc_id": tc_id, "changes": {"visible": True}}],
    )

    assert plan["source_conflict"] is True
    assert plan["valid"] is False
    assert execute_round_trip_writeback(plan, object(), approved=True, dry_run=False)["status"] == "source_conflict"


def test_python_dcc_writeback_adapters_are_bounded_and_compilable():
    operations = [{
        "source_native_id": "Hero",
        "changes": {"translation": [1, 2, 3], "visible": True},
    }]
    for provider in ("maya", "blender", "houdini", "3dsmax", "motionbuilder", "unreal"):
        source = writeback._writeback_source(provider, operations)
        assert source
        compile(source, f"<{provider}_writeback>", "exec")
    assert writeback._writeback_source("unity", operations) == ""


def test_transactional_writeback_accepts_animation_material_rig_and_stable_topology(tmp_path):
    source = tmp_path / "Hero.blend"
    source.write_bytes(b"source")
    result = conversion.convert_scene_packets_to_tc(
        _snapshot(str(source)), source_provider="blender"
    )
    tc_id = result.report["fidelity"]["round_trip"]["source_to_tc_object_ids"]["Hero"]
    plan = prepare_round_trip_writeback(
        result.document,
        result.blobs,
        [{
            "tc_id": tc_id,
            "changes": {
                "animation_curves": [{
                    "attribute": "display_size",
                    "keys": [{"frame": 1, "value": 1.0}, {"frame": 10, "value": 2.0}],
                }],
                "material_parameters": {"roughness": 0.25},
                "rig_attributes": {"ik_fk": 0.75},
                "topology_positions": [[0, 0, 0], [100, 0, 0], [0, 0, -100]],
            },
        }],
    )

    assert plan["valid"] is True
    assert plan["rollback_policy"] == "host_undo_transaction_on_any_failure"
    assert plan["topology_policy"] == "connectivity_replacement_requires_expected_signature_and_host_undo"
    assert set(plan["domains"]) == {
        "animation_curves", "material_parameters", "rig_attributes", "topology_positions"
    }
    assert plan["operations"][0]["changes"]["topology_positions"] == [
        [0.0, 0.0, -0.0], [1.0, 0.0, -0.0], [0.0, 1.0, -0.0]
    ]
    source_code = writeback._writeback_source("blender", plan["operations"])
    compile(source_code, "<blender_advanced_writeback>", "exec")
    assert "undo_push" in source_code and "bpy.ops.ed.undo()" in source_code


def test_connectivity_writeback_requires_and_preserves_topology_precondition(tmp_path):
    source = tmp_path / "Hero.blend"
    source.write_bytes(b"source")
    result = conversion.convert_scene_packets_to_tc(_snapshot(str(source)), source_provider="blender")
    tc_id = result.report["fidelity"]["round_trip"]["source_to_tc_object_ids"]["Hero"]
    signature = mesh_topology_sha256(3, [[0, 1, 2]])
    plan = prepare_round_trip_writeback(result.document, result.blobs, [{
        "tc_id": tc_id,
        "changes": {"topology_mesh": {
            "positions": [[0, 0, 0], [100, 0, 0], [0, 0, -100]],
            "indices": [0, 1, 2], "face_sizes": [3],
            "expected_topology_sha256": signature,
        }},
    }])
    assert plan["valid"] is True
    assert plan["operations"][0]["changes"]["topology_mesh"]["expected_topology_sha256"] == signature
    source_code = writeback._writeback_source("blender", plan["operations"])
    assert "Mesh connectivity changed after capture" in source_code


def test_solver_capsule_hashes_animation_and_deformation_results():
    packet = _snapshot("Hero.blend")
    packet.update({
        "frame_start": 1,
        "frame_end": 2,
        "fps": 24,
        "deformation_samples": {"Hero": {"1": [[0, 0, 0]], "2": [[1, 0, 0]]}},
        "solver_settings": {"substeps": 4, "gravity": [0, -9.81, 0]},
    })
    interchange = capture_procedural_interchange(packet, provider="blender")
    capsule, blobs = build_solver_result_capsule(
        source_packet=packet,
        animation={"Take": {"id": "Take", "layers": {}}},
        procedural_interchange=interchange,
    )

    assert capsule["playback_ready"] is True
    assert capsule["exact_solver_reconstruction"] is False
    assert capsule["exact_evaluated_replay"] is True
    assert capsule["channel_count"] == 3
    assert validate_solver_result_capsule(capsule, blobs) == []
    first_blob = capsule["channels"][0]["blob"]
    blobs[first_blob] += b" "
    assert "hash mismatch" in " ".join(validate_solver_result_capsule(capsule, blobs))


def test_solver_capsule_replay_interpolates_evaluated_results():
    packet = _snapshot("Hero.blend")
    packet.update({
        "frame_start": 1, "frame_end": 3,
        "deformation_samples": {"samples": [
            {"frame": 1, "positions": [[0, 0, 0]]},
            {"frame": 3, "positions": [[2, 0, 0]]},
        ]},
    })
    capsule, blobs = build_solver_result_capsule(
        source_packet=packet, animation={},
        procedural_interchange=capture_procedural_interchange(packet, provider="blender"),
    )
    sample = sample_solver_capsule(capsule, blobs, 2)
    assert sample["channels"]["deformation_samples"]["positions"] == [[1.0, 0.0, 0.0]]
    assert sample["proprietary_solver_executed"] is False


def test_portable_procedural_subset_executes_without_host_hook():
    payload = {
        "nodes": [{"id": "cube", "operation": "mesh_cube", "parameters": {"size": [1, 1, 1]}}],
        "output_node": "cube",
    }
    graph = build_portable_procedural_graph(payload, name="Portable Cube")
    assert graph and graph["schema"] == "tc.procedural_graph.v1"
    interchange = capture_procedural_interchange(
        {"native_id": "Hero", "procedural": payload}, provider="unknown"
    )
    plan = procedural_reconstruction_plan(interchange, target_provider="unknown")
    assert plan["portable_evaluation_count"] == 1
    applied = execute_procedural_reconstruction(plan, {}, approved=True, dry_run=False)
    assert applied["ok"] is True and applied["mutated"] is False
    assert applied["results"][0]["payload"]["meshes"]


def test_connected_procedural_handlers_generate_host_local_reconstruction_code():
    calls = []

    class Bridge:
        def execute(self, source, timeout=0):
            compile(source, "<procedural_reconstruction>", "exec")
            calls.append((source, timeout))
            return True, "ok"

    operation = {
        "hook": "blender.modifier_stack.reconstruct",
        "feature": "modifiers",
        "source_native_id": "Hero",
        "native_payload": [{"name": "Mirror", "type": "MIRROR", "enabled": True}],
    }
    hooks = connected_reconstruction_hook_adapters("blender", Bridge())
    result = hooks["blender.modifier_stack.reconstruct"](operation)

    assert result == "ok"
    assert calls and "target.modifiers.new" in calls[0][0]


def test_live_adapters_capture_transform_order_and_procedural_evidence():
    sources = {
        "blender": blender_scene_snapshot_code(),
        "motionbuilder": motionbuilder_scene_snapshot_code(),
        "houdini": houdini_scene_snapshot_code(),
        "unreal": unreal_scene_snapshot_code(),
        "3dsmax": max_scene_snapshot_code(),
    }
    for provider, source in sources.items():
        compile(source, f"<{provider}_snapshot>", "exec")
        assert "world_matrix" in source or '"matrix"' in source
        assert "rotation_order" in source
    assert "geometry_nodes" in sources["blender"]
    assert "houdini_asset" in sources["houdini"]
    assert '"blueprint"' in sources["unreal"]
    assert "BlueprintGraphEditor.list_all_nodes" in sources["unreal"]
    assert "BlueprintGraphPinLibrary.list_connected_pins" in sources["unreal"]
    assert "tc_niagara.list_module_inputs" in sources["unreal"]
    assert '"modifiers"' in sources["3dsmax"]

    unity_bridge = Path(conversion.__file__).resolve().parents[2] / "bridges" / "unity" / "TechConnectorBridge.cs"
    unity_source = unity_bridge.read_text(encoding="utf-8")
    assert "world_matrix = RowMatrix(transform.localToWorldMatrix)" in unity_source
    assert 'rotation_order = "unity_quaternion"' in unity_source
    assert "List<ComponentInfo> components" in unity_source
    assert 'case "scene.apply_round_trip_patch"' in unity_source
    assert "Undo.RevertAllDownToGroup" in unity_source
    assert "ApplyAnimationCurves" in unity_source
    assert "ApplyMaterialParameters" in unity_source
    assert "ApplyRigAttributes" in unity_source
    assert "ApplyTopologyMesh" in unity_source
    assert "RegisterGraphPatchHandler" in unity_source
    assert 'case "scene.reconstruct_procedural_feature"' in unity_source


def test_unity_typed_patch_handler_serializes_transaction_flags(monkeypatch):
    bridge = UnityBridge()
    calls = []
    monkeypatch.setattr(
        bridge,
        "execute_command",
        lambda command, params, **kwargs: calls.append((command, params, kwargs)) or (True, "ok"),
    )

    ok, result = bridge.apply_round_trip_patch(
        [{
            "source_native_id": "GlobalObjectId_V1-2-3-4-5",
            "changes": {"translation": [1, 2, 3], "visible": False},
        }],
        source_path="Assets/Hero.unity",
        expected_fingerprint={"size": 123},
        transaction_id="tx-1",
    )

    assert ok is True and result == "ok"
    assert calls[0][0] == "scene.apply_round_trip_patch"
    assert calls[0][1]["expected_source_size"] == 123
    changes = calls[0][1]["operations"][0]["changes"]
    assert changes["has_translation"] is True
    assert changes["has_visible"] is True
    assert changes["visible"] is False


def test_unity_typed_patch_serializes_animation_material_rig_and_connectivity(monkeypatch):
    bridge = UnityBridge()
    calls = []
    monkeypatch.setattr(bridge, "execute_command", lambda command, params, **kwargs: calls.append(params) or (True, "ok"))
    mesh = {
        "positions": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
        "indices": [0, 1, 2], "face_sizes": [3], "expected_topology_sha256": "abc",
    }
    ok, _ = bridge.apply_round_trip_patch([{
        "source_native_id": "GlobalObjectId_V1-2-3-4-5",
        "changes": {
            "animation_curves": [{"clip_path": "Assets/Hero.anim", "attribute": "m_LocalPosition.x", "keys": [{"frame": 1, "value": 2}]}],
            "material_parameters": {"0/_Roughness": 0.5},
            "rig_attributes": {"UnityEngine.Animator/m_Enabled": True},
            "topology_mesh": mesh,
        },
    }], source_path="Assets/Hero.unity")
    assert ok is True
    changes = calls[0]["operations"][0]["changes"]
    assert changes["animation_curves"][0]["clip_path"] == "Assets/Hero.anim"
    assert changes["material_parameters"][0]["kind"] == "number"
    assert changes["rig_attributes"][0]["kind"] == "bool"
    assert changes["has_topology_mesh"] is True
    assert changes["topology_mesh"]["indices"] == [0, 1, 2]


def test_unity_procedural_hook_and_solver_replay_use_typed_transactions(monkeypatch):
    bridge = UnityBridge()
    calls = []
    monkeypatch.setattr(bridge, "execute_command", lambda command, params, **kwargs: calls.append((command, params)) or (True, "ok"))
    ok, _ = bridge.reconstruct_procedural_feature({
        "source_native_id": "GlobalObjectId_V1-2-3-4-5",
        "feature": "shader_graph",
        "native_payload": {"nodes": [], "connections": []},
    })
    assert ok and calls[-1][0] == "scene.reconstruct_procedural_feature"
    ok, _ = bridge.apply_solver_capsule_sample({
        "sampled_frame": 2,
        "channels": {"deformation_samples": {"Hero": {"positions": [[0, 0, 0], [1, 0, 0]]}}},
    }, bindings={"Hero": "GlobalObjectId_V1-2-3-4-5"})
    assert ok and calls[-1][0] == "scene.apply_round_trip_patch"
    assert calls[-1][1]["operations"][0]["changes"]["has_topology_positions"] is True


def test_unreal_blueprint_reconstruction_uses_backup_patch_compile_and_readback():
    class Bridge:
        def __init__(self):
            self.graph_specs = []

        def inspect_blueprint_graph(self, asset_path, timeout=0):
            return {"asset_path": asset_path, "graphs": [{"name": "EventGraph", "nodes": []}]}

        def backup_blueprint_asset(self, asset_path, **kwargs):
            return {"ok": True, "data": {"backup_asset": asset_path + "_Backup"}}

        def apply_blueprint_graph_spec(self, asset_path, graph_name, graph_spec):
            self.graph_specs.append(graph_spec)
            nodes = [{"name": node["id"], "class": "K2Node", "pins": []} for node in graph_spec["nodes"]]
            return {"ok": True, "data": {
                "applied": True, "partial": False, "compile_ok": True,
                "errors": [], "warnings": [], "compile_errors": [], "validation_errors": [],
                "graph_snapshot_after": {"name": "EventGraph", "nodes": nodes},
            }}

    bridge = Bridge()
    result = reconstruct_blueprint_payload({
        "feature": "blueprint", "source_native_id": "/Game/BP_Hero.BP_Hero_C",
        "native_payload": {
            "asset_path": "/Game/BP_Hero", "graph_name": "EventGraph",
            "variables": [{"name": "Health", "type": "Float", "default_value": 100.0}],
            "nodes": [
                {"name": "Begin", "class": "K2Node_Event", "palette_name": "AddEvent|EventBeginPlay", "position": [0, 0]},
                {"name": "Print", "class": "K2Node_CallFunction", "palette_name": "Development|PrintString", "position": [300, 0]},
            ],
            "connections": [{"from_node": "Begin", "from_pin": "then", "to_node": "Print", "to_pin": "execute"}],
        },
    }, bridge)
    assert result["ok"] is True and result["reconstructed"] is True
    assert result["requested_node_count"] == 2
    assert result["requested_connection_count"] == 1
    assert result["rollback"]["backup_asset"].endswith("_Backup")
    assert bridge.graph_specs[0]["nodes"][0]["palette_action"] == "AddEvent|EventBeginPlay"
    assert bridge.graph_specs[0]["variables"] == [{"name": "Health", "type": "real", "is_array": False, "default_value": 100.0}]


def test_unreal_niagara_reconstruction_routes_typed_operations_and_readback():
    class Bridge:
        def __init__(self):
            self.calls = []

        def backup_blueprint_asset(self, asset_path, **kwargs):
            return {"ok": True, "data": {"backup_asset": asset_path + "_Backup"}}

        def call(self, function, **kwargs):
            self.calls.append((function, kwargs))
            return True, json.dumps({"ok": True, "asset": "/Game/FX/NS_Hero"})

    bridge = Bridge()
    result = reconstruct_niagara_payload({
        "feature": "niagara", "source_native_id": "/Game/FX/NS_Hero",
        "native_payload": {
            "asset_path": "/Game/FX/NS_Hero",
            "user_parameters": {"User.Intensity": 2.0},
            "emitters": [{
                "name": "Sparks", "properties": {"enabled": True},
                "modules": [{"name": "SpawnRate", "script_usage": "EmitterUpdate", "inputs": {"Rate": 30.0}}],
                "renderers": [{"properties": {"sort_order_hint": 2}}],
            }],
        },
    }, bridge)
    assert result["ok"] is True and result["reconstructed"] is True
    assert result["operation_count"] == 5
    assert result["readback"]["asset"] == "/Game/FX/NS_Hero"
    functions = [item[0] for item in bridge.calls]
    assert any("set_user_parameter" in function for function in functions)
    assert any("set_module_input" in function for function in functions)
    assert any("inspect_system" in function for function in functions)


def test_niagara_json_failure_triggers_rollback():
    class Bridge:
        def backup_blueprint_asset(self, asset_path, **kwargs):
            return {"ok": True, "data": {"backup_asset": asset_path + "_Backup"}}

        def call(self, function, **kwargs):
            return True, json.dumps({"ok": False, "error": "parameter unavailable"})

        def restore_blueprint_backup(self, backup, target, **kwargs):
            return {"ok": True, "restored": target, "from": backup}

    result = reconstruct_niagara_payload({
        "native_payload": {
            "asset_path": "/Game/FX/NS_Smoke",
            "user_parameters": {"User.Size": 3.0},
        },
    }, Bridge())
    assert result["status"] == "apply_failed"
    assert result["ok"] is False
    assert result["receipts"][0]["result"]["error"] == "parameter unavailable"
    assert result["automatic_rollback"] == {
        "ok": True, "restored": "/Game/FX/NS_Smoke", "from": "/Game/FX/NS_Smoke_Backup",
    }


def test_unreal_capture_splits_blueprint_graphs_and_niagara_assets_into_native_operations():
    packet = {
        "native_id": "HeroActor",
        "blueprint": {
            "asset_path": "/Game/BP_Hero",
            "graphs": [
                {"name": "EventGraph", "nodes": [{"name": "Begin", "class": "K2Node_Event", "title": "Event BeginPlay"}]},
                {"name": "TickGraph", "nodes": [{"name": "Tick", "class": "K2Node_Event", "title": "Event Tick"}]},
            ],
        },
        "niagara": [
            {"asset_path": "/Game/FX/NS_A", "user_parameters": {"User.Rate": 1}},
            {"asset_path": "/Game/FX/NS_B", "user_parameters": {"User.Rate": 2}},
        ],
    }
    interchange = capture_procedural_interchange(packet, provider="unreal")
    blueprint_entries = [entry for entry in interchange["entries"] if entry["feature"] == "blueprint"]
    niagara_entries = [entry for entry in interchange["entries"] if entry["feature"] == "niagara"]
    assert len(blueprint_entries) == 2
    assert {entry["native_payload"]["graph"]["name"] for entry in blueprint_entries} == {"EventGraph", "TickGraph"}
    assert len(niagara_entries) == 2
    plan = procedural_reconstruction_plan(interchange, target_provider="unreal")
    assert plan["native_reconstruction_count"] == 4


def test_unreal_typed_graph_spec_is_idempotent_for_round_trip_replay(monkeypatch):
    import sys
    from types import SimpleNamespace
    from unreal_tools import blueprint

    nodes, links, metadata = [], [], {}

    def create_node(action, *args):
        name = f"Generated_{len(nodes)}"
        node = SimpleNamespace(get_name=lambda: name)
        nodes.append(node)
        return node

    editor = SimpleNamespace(list_all_nodes=lambda: nodes, create_node_from_name=create_node)
    unreal = SimpleNamespace(
        Vector2D=lambda x, y: (x, y),
        EditorAssetLibrary=SimpleNamespace(
            get_metadata_tag=lambda asset, key: metadata.get(key),
            set_metadata_tag=lambda asset, key, value: metadata.update({key: value}),
        ),
        BlueprintEditorLibrary=SimpleNamespace(list_member_variable_names=lambda bp: []),
        BlueprintGraphPinLibrary=SimpleNamespace(
            list_connected_pins=lambda pin: [b for a, b in links if a == pin],
            try_create_connection=lambda a, b: links.append((a, b)) is None,
        ),
    )
    monkeypatch.setitem(sys.modules, "unreal", unreal)
    monkeypatch.setattr(blueprint, "_load_blueprint", lambda *args: object())
    monkeypatch.setattr(blueprint, "_graph_editor", lambda *args: editor)
    monkeypatch.setattr(blueprint, "_pin_by_name", lambda api, node, name: (node.get_name(), name))
    monkeypatch.setattr(blueprint, "_compile_and_save", lambda *args: {"compiled": True})
    graph = {
        "nodes": [{"id": "A", "palette_action": "Start"}, {"id": "B", "palette_action": "Target"}],
        "links": [{"source_node": "A", "source_pin": "Out", "target_node": "B", "target_pin": "In"}],
    }

    def apply():
        return json.loads(blueprint._apply_graph_spec_impl("/Game/Test", "EventGraph", graph, save=False))

    assert apply()["created_nodes"] == ["Generated_0", "Generated_1"]
    replay = apply()
    assert replay["reused_nodes"] == ["A", "B"]
    assert replay["created_nodes"] == []
    assert len(nodes) == 2
    assert links == [(("Generated_0", "Out"), ("Generated_1", "In"))]
