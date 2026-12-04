from __future__ import annotations

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _api(tmp_path):
    return TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3"))


def test_ui_component_theme_and_animation_have_semantic_runtime_previews(tmp_path):
    api = _api(tmp_path)
    component = api.create_ui_2d_asset("tc.ui_component", "HUD", properties={
        "root": {"id": "root", "type": "panel", "children": [
            {"id": "label", "type": "text", "children": []},
            {"id": "bar", "type": "progress", "children": []},
        ]},
        "parameters": [{"name": "health", "type": "float"}],
    })
    style = api.create_ui_2d_asset("tc.ui_style", "Primary", properties={
        "selector": "button.primary", "properties": {"color": "#fff", "padding": 12},
    })
    theme = api.create_ui_2d_asset("tc.ui_theme", "Theme", properties={
        "tokens": {"color.primary": "#2864d7"}, "style_asset_ids": [style.asset_id],
    })
    animation = api.create_ui_2d_asset("tc.ui_animation", "Fade", properties={
        "duration": 1.0, "tracks": [{"property": "opacity", "keys": [
            {"time": 0.0, "value": 0.0}, {"time": 1.0, "value": 1.0},
        ]}],
    })

    assert api.preview_ui_2d_asset(component.asset_id)["widget_count"] == 3
    assert api.preview_ui_2d_asset(style.asset_id)["resolved_properties"]["padding"] == 12
    assert api.preview_ui_2d_asset(theme.asset_id)["tokens"]["color.primary"] == "#2864d7"
    assert api.preview_ui_2d_asset(animation.asset_id, context={"time": 0.25})["values"]["opacity"] == 0.25
    for asset in (component, style, theme, animation):
        assert api.validate_ui_2d_asset(asset.asset_id) == []
        first = api.cook_ui_2d_asset(asset.asset_id).path.read_bytes()
        second = api.cook_ui_2d_asset(asset.asset_id).path.read_bytes()
        assert first == second


def test_localization_tiles_accessibility_and_glyphs_resolve_runtime_state(tmp_path):
    api = _api(tmp_path)
    texture = api.create_image_project("TextureSource", width=32, height=32, layers=[{"name": "Base", "color": [255, 255, 255, 255]}])
    sprite = api.create_ui_2d_asset("tc.sprite", "Icon", properties={
        "texture_asset_id": texture.asset_id, "region": [0, 0, 32, 32], "pivot": [0.5, 0.5],
    })
    atlas = api.create_ui_2d_asset("tc.sprite_atlas", "Atlas", properties={
        "sprite_asset_ids": [sprite.asset_id], "max_size": [256, 256],
    })
    tile_set = api.create_ui_2d_asset("tc.tile_set", "Tiles", properties={
        "sprite_atlas_asset_id": atlas.asset_id, "tile_size": [32, 32],
        "tiles": [{"id": 1, "sprite_asset_id": sprite.asset_id}],
    })
    tile_map = api.create_ui_2d_asset("tc.tile_map", "Map", properties={
        "tile_set_asset_id": tile_set.asset_id, "map_size": [2, 2],
        "layers": [{"name": "collision", "kind": "collision", "cells": [1, 0, 0, 1]}],
    })
    localization = api.create_ui_2d_asset("tc.localization_table", "Text", properties={
        "source_locale": "en", "locales": ["en", "es"],
        "entries": {"hud.health": {"en": "Health", "es": "Salud"}},
    })
    accessibility = api.create_ui_2d_asset("tc.accessibility_profile", "Access", properties={
        "minimum_touch_target": [44, 44], "contrast_ratio": 4.5, "text_scale": 1.25, "screen_reader": True,
    })
    glyphs = api.create_ui_2d_asset("tc.input_glyph_set", "Glyphs", properties={
        "device": "keyboard_mouse", "glyphs": {"Jump": sprite.asset_id},
    })

    assert api.preview_ui_2d_asset(tile_map.asset_id)["collision_layer_count"] == 1
    assert api.preview_ui_2d_asset(localization.asset_id, context={"key": "hud.health", "locale": "es"})["text"] == "Salud"
    assert api.preview_ui_2d_asset(accessibility.asset_id)["audit"]["screen_reader"] is True
    assert api.preview_ui_2d_asset(glyphs.asset_id, context={"action": "Jump"})["glyph_asset_id"] == sprite.asset_id
