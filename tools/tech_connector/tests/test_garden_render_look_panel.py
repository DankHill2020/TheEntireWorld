"""Garden look editing must not rebuild the scene or overwrite authored lighting."""

from __future__ import annotations

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QWidget

from tech_connector.ui.game_engine.engine_workspace import EngineWorkspaceWindow, WorldSettingsPanel
from tech_connector.ui.game_engine.game_template_dialog import GameTemplateDialog


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _select(combo, data):
    index = combo.findData(data)
    assert index >= 0
    combo.setCurrentIndex(index)


def test_classic_retains_inherited_defaults_and_custom_light_overrides(app):
    panel = WorldSettingsPanel()
    changes = []
    panel.look.changed.connect(lambda: changes.append(panel.look.settings()))
    source = {"lighting_profile": "moonlight", "indirect_intensity": 0.625, "shadow_quality": "high"}
    panel.load_settings({}, {"rendering": source})
    assert not changes
    assert panel.look.apply_to(source) == source
    assert panel.look.apply_to({**source, "quality": "balanced"})["quality"] == "balanced"
    assert panel.look.findChild(QDoubleSpinBox, "indirect_intensity").value() == 0.625
    assert panel.look.findChild(QDoubleSpinBox, "color_contrast").value() == 1.04
    _select(panel.look.preset, "filmic")
    assert len(changes) == 1
    assert changes[0]["contact_occlusion"] > 0
    assert changes[0]["indirect_intensity"] == 0.625
    _select(panel.sky_preset, "overcast")
    assert len(changes) == 1
    assert panel.look.settings() == changes[0]
    panel.look.revert.click()
    assert panel.look.apply_to(source) == source
    assert len(changes) == 2


def test_detailed_pixel_overrides_restore_resolution_after_reopening(app):
    panel = WorldSettingsPanel()
    source = {
        "output_width": 1216, "output_height": 684, "motion_blur": True,
        "texture_filter": "linear", "quality": "balanced", "upscaler": "tc_temporal",
        "dynamic_resolution": True, "exposure": 1.37, "realistic_sky": False,
    }
    panel.load_settings({}, {"rendering": source})
    look = panel.look
    _select(look.preset, "pixel_8bit")
    settings = look.apply_to(source)
    assert settings["palette_limit"] == 32
    assert settings["texture_filter"] == "nearest"
    assert (settings["output_width"], settings["output_height"]) == (320, 180)
    assert "320" in look.summary.text()
    backdrop = look.findChild(QComboBox, "pixel_sky")
    assert backdrop.currentData() is True
    _select(backdrop, False)
    assert look.settings()["pixel_sky"] is False
    assert look.apply_to(source)["realistic_sky"] is False
    palette = look.findChild(QComboBox, "palette_limit")
    dithering = look.findChild(QComboBox, "dithering")
    _select(palette, 0)
    assert not dithering.isEnabled()
    look.reset.click()
    assert palette.currentData() == 32 and dithering.isEnabled()
    assert backdrop.currentData() is True
    _select(palette, 256)
    _select(dithering, "none")
    reloaded = WorldSettingsPanel()
    reloaded.load_settings(json.loads(json.dumps(panel.settings())))
    assert reloaded.look.settings()["palette_limit"] == 256
    assert reloaded.look.settings()["dithering"] == "none"
    _select(reloaded.look.preset, "classic")
    assert reloaded.look.apply_to(settings) == {**source, "render_look": "classic"}
    assert reloaded.look.findChild(QComboBox, "pixel_sky").currentData() is False


def test_look_edit_is_one_lightweight_refresh_and_does_not_create_a_sun(app, tmp_path):
    refreshes = []

    def build(parent):
        viewport = QWidget(parent)
        viewport.selected_level_actor_proxies = lambda: []
        viewport.sync_gpu_viewport = lambda *, full: refreshes.append(full)
        return viewport

    window = EngineWorkspaceWindow(tmp_path, viewport_factory=build)
    try:
        entities = [{"name": "Custom point", "light": {"type": "point", "intensity": 0.0}}]
        source = {"rendering": {"exposure": 0.8}, "entities": entities}
        window.viewport._runtime_world_state = source
        window.world_settings.load_settings({}, source)
        window.resize(1050, 615)
        window.show()
        window._show_lighting()
        app.processEvents()
        look = window.world_settings.look
        look.tune.click()
        app.processEvents()
        assert window.world_settings_dock.widget().verticalScrollBar().maximum() > 0
        refreshes.clear()
        _select(look.preset, "pixel_16bit")
        assert refreshes == [False]
        world = window.viewport._runtime_world_state
        assert world["entities"] is entities
        assert world["rendering"]["palette_limit"] == 256
        assert world["rendering"]["exposure"] == 0.8
        assert source["rendering"] == {"exposure": 0.8}
        look.revert.click()
        assert window.viewport._runtime_world_state == source

        # Reopen a level after a tool has changed its rendering outside the UI.
        _select(look.preset, "graphic")
        saved_panel = json.loads(json.dumps(window.viewport._engine_world_settings))
        source = {
            "entities": entities,
            "rendering": {
                "lighting_profile": "moonlight", "lighting_model": "stylized_pbr",
                "output_width": 1040, "output_height": 680, "contact_occlusion": 0.275,
                "color_contrast": 1.09375, "quality": "balanced", "custom": {"outline": 0.21},
            },
        }
        window.viewport._runtime_world_state = source
        window.viewport._engine_world_settings = saved_panel
        window._on_async_level_loaded(True, str(tmp_path / "external.tcscene"), "", 0.0)
        assert look.preset.currentData() == "classic"
        assert "Stylized" in look.summary.text()
        assert not look.revert.isEnabled()
        for preset in ("filmic", "pixel_8bit", "graphic"):
            _select(look.preset, preset)
            look.findChild(QDoubleSpinBox, "color_contrast").setValue(1.4)
            assert look.revert.isEnabled()
        look.revert.click()
        assert not look.revert.isEnabled()
        assert window.viewport._runtime_world_state == source

        # A fresh level must inherit defaults, without settings from the first.
        window.viewport._runtime_world_state = {"entities": []}
        window.viewport._engine_world_settings = {}
        window._on_async_level_loaded(True, str(tmp_path / "new.tcscene"), "", 0.0)
        assert not look.settings() and not look.revert.isEnabled()
        assert look.findChild(QDoubleSpinBox, "contact_occlusion").value() == 0.0
        _select(look.preset, "filmic")
        assert "output_width" not in window.viewport._runtime_world_state["rendering"]
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()


def test_template_picker_explains_pixel_settings(app, tmp_path):
    picker = GameTemplateDialog(tmp_path)
    try:
        _select(picker.visual_style_combo, "pixel_8bit")
        assert "320" in picker.style_hint.text() and "32 colors" in picker.style_hint.text()
        _select(picker.visual_style_combo, "pixel_16bit")
        assert "256 colors" in picker.style_hint.text()
        _select(picker.visual_style_combo, "photoreal")
        assert "colors" not in picker.style_hint.text() and "Lighting and Look" in picker.style_hint.text()
    finally:
        picker.close()
        picker.deleteLater()
        app.processEvents()


def test_live_viewport_uses_level_grade_and_clears_it_for_dcc(app):
    from tech_connector.ui.dcc_viewer.gpu_viewport import ThreeDGpuViewport

    view = ThreeDGpuViewport()
    try:
        root = view.rootObject()
        assert root is not None, view.errors()
        assert view.set_runtime_rendering({"render_look": "filmic", "color_saturation": 0.4})
        assert root.property("toneCurve") == "filmic"
        assert root.property("lookSaturation") == pytest.approx(0.4)
        assert root.property("contactShade") == pytest.approx(0.55)
        assert view.set_runtime_rendering({"render_look": "pixel_8bit"})
        assert root.property("pointTextures")
        assert root.property("lookBloom") == 0.0
        view.set_lighting_profile("daylight")
        assert root.property("toneCurve") == "classic"
        assert not root.property("pointTextures")
        assert root.property("lookSaturation") == 1.0
    finally:
        view.close()


def test_preview_follows_active_look_after_switching_away_from_pixel_template():
    from types import SimpleNamespace
    from tech_connector.ui.dcc_viewer.mesh_painter.geometry import viewport_visual_style
    owner = SimpleNamespace(game_experience_profile=SimpleNamespace(
        presentation=SimpleNamespace(visual_style="pixel_8bit")))
    assert viewport_visual_style(owner) == "pixel_8bit"
    owner._runtime_world_state = {"rendering": {"render_look": "classic"}}
    assert viewport_visual_style(owner) == "classic"
    owner._runtime_world_state["rendering"]["render_look"] = "pixel_16bit"
    assert viewport_visual_style(owner) == "pixel_16bit"
