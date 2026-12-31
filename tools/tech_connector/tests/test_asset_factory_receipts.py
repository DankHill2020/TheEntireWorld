import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.services import engine_editor_operation_service as editor
from tech_connector.services.action_execution_engine import resolve_output_references


@pytest.mark.parametrize(("method", "type_id"), [
    ("create_animation_production_asset", "tc.additive_animation"),
    ("create_audio_production_asset", "tc.audio_bus"),
    ("create_canonical_geometry", "tc.cad_model"),
    ("create_first_class_rig_asset", "tc.blend_shape_rig"),
    ("create_gameplay_system_asset", "tc.blackboard"),
    ("create_media_production_asset", "tc.camera_profile"),
    ("create_physics_product", "tc.buoyancy_profile"),
    ("create_pipeline_asset", "tc.asset_bundle"),
    ("create_rendering_asset", "tc.bake_set"),
    ("create_simulation_asset", "tc.cloth_cache"),
    ("create_ui_2d_asset", "tc.accessibility_profile"),
    ("create_world_asset", "tc.terrain"),
])
def test_factory_declares_and_returns_persisted_asset_id(tmp_path, method, type_id):
    key = "editor." + method
    operation = editor.editor_operation_registry(only=key)[key]
    assert "asset_id" in operation.invocation_contract["result_fields"]
    assert type_id in operation.input_schema["properties"]["type_id"]["enum"]

    create = getattr(editor, "call_" + method)
    receipt = create(project_root=tmp_path, name="Sample", type_id=type_id)
    assert receipt["verified"] is True
    assert receipt["post_edit_validation"] == "passed"

    asset_id = resolve_output_references(
        {"from_action": "planned_1", "result_path": "asset_id"},
        {"planned_1": receipt},
        strict=True,
    )
    assert asset_id == receipt["result"]["asset_id"] == receipt["affected_asset_id"]
    record = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3").asset(asset_id)
    assert record is not None
    assert record.asset_id == asset_id
    assert record.asset_type == type_id
    assert record.source_path.is_file()
