from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_font_family_and_atlas_execute_through_public_prompt_surface(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text

    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))
    family = api.create_ui_2d_asset("tc.font_family", "Family", properties={"faces": [{"asset_id": "builtin://regular", "weight": 400, "style": "normal"}, {"asset_id": "builtin://bold", "weight": 700, "style": "normal"}]})
    atlas = api.create_ui_2d_asset("tc.font_atlas", "Atlas", properties={"font_family_asset_id": family.asset_id, "glyph_ranges": [[32, 126]], "atlas_size": [1024, 1024], "distance_field": True})
    selected = api.execute_ui_2d_asset(family.asset_id, context={"weight": 650, "style": "normal"})
    resolved = api.execute_ui_2d_asset(atlas.asset_id)
    assert selected["selected_face"]["weight"] == 700
    assert resolved["distance_field"] is True
    assert resolved["renderer_started"] is False
    assert "execute_ui_2d_asset" in api.capability_contract()["ui_2d_asset_operations"]
    assert native_editor_operation_catalog()["native.execute_ui_2d_asset"].mutates_project is False
    assert native_editor_operation_from_text("Resolve this font atlas") == "native.execute_ui_2d_asset"
