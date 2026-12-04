from pathlib import Path

import pytest
from PIL import Image

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import (
    native_editor_operation_catalog,
    native_editor_operation_from_text,
)


def _animated_gif(path: Path) -> None:
    red = Image.new("RGBA", (2, 2), (255, 0, 0, 255))
    blue = Image.new("RGBA", (2, 2), (0, 0, 255, 255))
    red.save(path, format="GIF", save_all=True, append_images=[blue], duration=[80, 120], loop=0)


def test_animated_image_video_decodes_samples_and_cooks_deterministically(tmp_path):
    source = tmp_path / "clip.gif"
    _animated_gif(source)
    api = TCEditorAPI(tmp_path / "project")
    asset = api.import_asset(source, type_id="tc.video")
    inspected = api.inspect_video_runtime(asset.asset_id)
    assert inspected["frame_count"] == 2
    assert inspected["duration_ms"] == 200
    assert api.execute_video_runtime(asset.asset_id, context={"time_ms": 0})["frame_index"] == 0
    assert api.execute_video_runtime(asset.asset_id, context={"time_ms": 100})["frame_index"] == 1
    assert api.execute_video_runtime(asset.asset_id, context={"time_ms": 220})["frame_index"] == 0
    first = api.cook_video_runtime(asset.asset_id).path.read_bytes()
    second = api.cook_video_runtime(asset.asset_id).path.read_bytes()
    assert first == second


def test_movie_container_without_decoder_fails_closed(tmp_path):
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"not-a-movie")
    api = TCEditorAPI(tmp_path / "project")
    asset = api.import_asset(source, type_id="tc.video")
    with pytest.raises(ValueError, match="requires a configured movie decoder"):
        api.inspect_video_runtime(asset.asset_id)


def test_video_runtime_is_public_read_only_and_prompt_routed(tmp_path):
    api = TCEditorAPI(tmp_path)
    assert "execute_video_runtime" in api.capability_contract()["video_runtime_operations"]
    assert native_editor_operation_from_text("sample this animated GIF video") == "native.execute_video_runtime"
    assert native_editor_operation_catalog()["native.execute_video_runtime"].mutates_project is False
