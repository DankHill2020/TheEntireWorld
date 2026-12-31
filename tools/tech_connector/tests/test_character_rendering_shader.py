from pathlib import Path
from types import SimpleNamespace

from PySide6.QtGui import QColor

from tech_connector.game_engine.assets.material_asset_service import material_preset
from tech_connector.game_engine.runtime.tc_player_build_service import _entity_records
from tech_connector.ui.dcc_viewer.gpu_viewport import _proxy_material_descriptor


ROOT = Path(__file__).resolve().parents[1]


def test_skin_and_hair_presets_expose_runtime_character_controls():
    skin = material_preset("skin")
    hair = material_preset("hair")

    assert skin["shading_model"] == "subsurface"
    assert skin["subsurface_weight"] > 0.0
    assert hair["shading_model"] == "hair"
    assert hair["anisotropy"] > 0.0
    assert hair["sheen"] > 0.0


def test_runtime_manifest_preserves_character_surface_contract():
    records = _entity_records({
        "name": "Hero",
        "render": {
            "mesh": "hero.obj", "skin_binding": "hero::skin",
            "shading_model": "subsurface", "subsurface_weight": 0.35,
            "subsurface_color": [1.0, 0.5, 0.4], "clear_coat": 0.2,
            "clear_coat_roughness": 0.18, "sheen": 0.12, "anisotropy": 0.4,
            "transmission": 0.72, "ior": 1.376, "pupil_radius": 0.31,
            "limbus_strength": 0.68, "iris_parallax": 0.22,
            "caustic_strength": 0.36, "micro_normal_strength": 0.27,
            "detail_normal_strength": 0.43, "surface_role": "skin",
        },
    }, [], [])
    row = next(record for record in records if record.startswith("RENDER\t")).split("\t")

    assert row[15] == "hero::skin"
    assert row[16] == "subsurface"
    assert row[17:21] == ["0.35", "1", "0.5", "0.4"]
    assert row[21:25] == ["0.2", "0.18", "0.12", "0.4"]
    assert row[25:33] == ["0.72", "1.376", "0.31", "0.68", "0.22", "0.36", "0.27", "0.43"]
    assert row[33] == "skin"
    assert row[34:36] == ["0", "0"]


def test_garden_material_descriptor_recognizes_character_surfaces():
    skin = SimpleNamespace(
        name="Hero_Skin", color=QColor("#9d6d5d"), roughness=0.43,
        metalness=0.0, texture_paths={}, texture_sources={},
    )
    descriptor = _proxy_material_descriptor({"materials": [skin]})

    assert descriptor["shadingModel"] == "subsurface"
    assert descriptor["shadingModelCode"] == 1
    assert descriptor["subsurfaceWeight"] >= 0.28


def test_native_character_shader_has_distinct_surface_paths():
    native = ROOT / "game_engine" / "native" / "src"
    source = "\n".join((native / file).read_text(encoding="utf-8") for file in (
        "tc_gpu_renderer.cpp", "tc_runtime_shaders.h",
    ))
    runtime_header = (ROOT / "game_engine" / "native" / "include" / "tc_runtime_core.h").read_text(encoding="utf-8")

    for model in ("subsurface", "subsurface_profile", "eye", "eye_cornea", "clear_coat", "cloth", "hair", "unlit"):
        assert model in source
    assert "materialSurface" in source
    assert "characterSurface0" in source
    assert "characterSurface1" in source
    assert "if(model>4.5&&model<5.5)" in source
    assert "else if(model>5.5&&model<6.5)" in source
    assert "else if(model>6.5&&model<7.5)" in source
    assert "irisView" in source
    assert "refractedDirection" in source
    assert "transparent_blend_state_" in source
    assert "transparent_depth_state_" in source
    assert "transparent_draws_" in source
    assert "world.morph_targets.size()" in source
    assert "delta.offset.x" in source
    assert "gpu_skin_stream_cache_.clear()" in source
    assert "gpu_skin_cache_.clear()" in source
    assert "subsurface_weight" in runtime_header
    assert "anisotropy" in runtime_header
    assert "pupil_radius" in runtime_header
    assert "iris_parallax" in runtime_header
    assert "authored_micro_normal_strength" in runtime_header
    assert "surface_role" in runtime_header
    native_runtime = (ROOT / "game_engine" / "native" / "src" / "tc_runtime_core.cpp").read_text(encoding="utf-8")
    assert "wrinkle_activity" in native_runtime
