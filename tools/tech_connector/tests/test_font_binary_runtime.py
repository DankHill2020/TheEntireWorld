from pathlib import Path

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_catalog,
    native_editor_operation_from_text,
)


def _system_font() -> Path:
    for candidate in (
        Path("C:/Windows/Fonts/segoeui.ttf"), Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/calibri.ttf"),
    ):
        if candidate.is_file():
            return candidate
    raise AssertionError("A Windows TrueType font is required for font runtime qualification.")


def test_true_type_font_has_metrics_raster_and_deterministic_cook(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.import_asset(_system_font(), type_id="tc.font")
    inspected = api.inspect_font_runtime(asset.asset_id, size=32)
    assert inspected["family"]
    assert inspected["ascent"] > 0
    raster = api.execute_font_runtime(asset.asset_id, context={"text": "Tech Connector", "size": 32})
    assert raster["status"] == "succeeded"
    assert raster["coverage_pixels"] > 0
    assert raster["advance"] > 0
    assert api.cook_font_runtime(asset.asset_id).path.read_bytes() == api.cook_font_runtime(asset.asset_id).path.read_bytes()


def test_font_runtime_is_public_read_only_and_prompt_routed(tmp_path):
    api = TCEditorAPI(tmp_path)
    assert "execute_font_runtime" in api.capability_contract()["font_runtime_operations"]
    assert native_editor_operation_from_text("render this font glyph preview") == "native.execute_font_runtime"
    assert native_editor_operation_catalog()["native.execute_font_runtime"].mutates_project is False
