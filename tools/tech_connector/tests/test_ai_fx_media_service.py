from pathlib import Path

import pytest
from PIL import Image

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_fx_media_preview_is_non_mutating_and_plans_native_asset_types(tmp_path):
    api = TCEditorAPI(tmp_path); asset_id = api.create_effect_system("FX_Media").asset_id
    before = api.effect_properties(asset_id)
    proposal = api.preview_ai_effect_media(
        asset_id, "blue animated explosion flipbook with flow texture, debris mesh, emissive material, and boom audio",
        resolution=128, frame_count=9,
    )
    assert api.effect_properties(asset_id) == before
    assert {row["kind"] for row in proposal["artifacts"]} == {"flipbook", "texture", "mesh", "material", "audio"}
    assert proposal["estimated_disk_bytes"] > 0
    assert proposal["provenance"]["model"] == "none"


def test_generation_creates_real_media_imports_assets_wires_effect_and_undoes(tmp_path):
    api = TCEditorAPI(tmp_path); asset_id = api.create_effect_system("FX_MediaApply", preset="explosion").asset_id
    before = api.effect_properties(asset_id)
    proposal = api.preview_ai_effect_media(
        asset_id, "cyan animated explosion flipbook with flow texture, debris mesh, emissive material, and boom audio",
        resolution=128, frame_count=9,
    )
    receipt = api.generate_ai_effect_media(asset_id, proposal)
    kinds = {row["kind"] for row in receipt["created_assets"]}
    assert kinds == {"flipbook", "texture", "mesh", "material", "audio"}
    for row in receipt["created_assets"]:
        if row["kind"] != "material": assert Path(row["source_path"]).is_file()
        assert api.database.asset(row["asset_id"]) is not None
    flipbook = next(row for row in receipt["created_assets"] if row["kind"] == "flipbook")
    with Image.open(flipbook["source_path"]) as image: assert image.size == (126, 126)
    after = api.effect_properties(asset_id)
    assert all(renderer.get("material_asset_id") for emitter in after["emitters"] for renderer in emitter["renderers"])
    assert any(module.get("parameters", {}).get("audio_asset_id") for emitter in after["emitters"] for module in emitter["modules"])
    assert api.validate_effect_system(asset_id) == []
    assert api.undo_ai_effect_media(asset_id, receipt) == before


def test_generation_rejects_stale_effect(tmp_path):
    api = TCEditorAPI(tmp_path); asset_id = api.create_effect_system("FX_MediaStale").asset_id
    proposal = api.preview_ai_effect_media(asset_id, "orange impact audio and flipbook", resolution=64)
    api.set_effect_properties(asset_id, {"duration": 7.0})
    with pytest.raises(RuntimeError, match="changed after media preview"):
        api.generate_ai_effect_media(asset_id, proposal)
