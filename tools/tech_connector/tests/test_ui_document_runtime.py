from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_catalog,
    native_editor_operation_from_text,
)


def _document(api: TCEditorAPI):
    return api.create_ui_document("HUD", values={
        "canvas": {"size": [1280, 720], "safe_area": [16, 16, 16, 16]},
        "widgets": [
            {"id": "score", "type": "text", "anchor": [0, 0], "pivot": [0, 0],
             "offset": [24, 24], "size": [180, 40], "text": "0", "binding": "score", "precision": 0},
            {"id": "play", "type": "button", "anchor": [0.5, 0.5], "pivot": [0.5, 0.5],
             "offset": [0, 0], "size": [160, 52], "accessible_name": "Play",
             "on_activate": "play_game", "tab_index": 0},
        ],
    })


def test_ui_document_executes_bindings_and_focus_activation(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = _document(api)
    frame = api.execute_ui_document(asset.asset_id, context={
        "viewport": [390, 844], "bindings": {"score": 42}, "activate": True,
    })
    assert frame["status"] == "succeeded"
    assert frame["render_commands"][0]["text"] == "42"
    assert frame["focused_id"] == "play"
    assert frame["activated"] == {"id": "play", "event": "play_game", "input": "focus"}
    assert api.cook_ui_document(asset.asset_id).metadata["runtime_qualified"] is True


def test_ui_document_executes_pointer_activation(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = _document(api)
    frame = api.execute_ui_document(asset.asset_id, context={
        "viewport": [1280, 720], "pointer": [640, 360], "activate": True,
    })
    assert frame["activated"] == {"id": "play", "event": "play_game", "input": "pointer"}


def test_ui_document_runtime_is_public_and_prompt_routed(tmp_path):
    api = TCEditorAPI(tmp_path)
    assert "execute_ui_document" in api.capability_contract()["ui_operations"]
    assert native_editor_operation_from_text("activate this UI document at runtime") == "native.execute_ui_document"
    assert native_editor_operation_catalog()["native.execute_ui_document"].mutates_project is False
