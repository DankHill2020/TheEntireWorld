from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.rendering.lighting_profile_service import resolve_sky_customization
from tech_connector.ui.game_engine.engine_workspace import WorldSettingsPanel


def _application() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_sky_customization_resolves_complete_preset_and_explicit_horizon() -> None:
    rendering, sun = resolve_sky_customization({
        "lighting_profile": "golden_hour",
        "horizon_color": [0.8, 0.3, 0.1],
        "cloud_coverage": 0.7,
    })

    assert rendering["lighting_profile"] == "golden_hour"
    assert rendering["horizon_color"] == [0.8, 0.3, 0.1]
    assert rendering["cloud_coverage"] == 0.7
    assert rendering["realistic_sky"] is True
    assert sun["intensity"] > 0.0


def test_world_settings_round_trip_updates_runtime_sky_and_sun() -> None:
    _application()
    panel = WorldSettingsPanel()
    panel.load_settings({}, {
        "rendering": {
            "quality": "high", "lighting_profile": "golden_hour",
            "sky_color": [0.1, 0.2, 0.3], "horizon_color": [0.8, 0.3, 0.1],
            "cloud_coverage": 0.7,
        },
        "entities": [{
            "name": "Sun", "role": "directional_light",
            "light": {"direction": [-0.8, -0.2, -0.3], "color": [1.0, 0.4, 0.1], "intensity": 5.0},
        }],
    })

    saved = panel.settings()
    runtime = panel.apply_to_runtime_world({"rendering": {"quality": "high"}, "entities": []})

    assert saved["lighting_profile"] == "golden_hour"
    assert saved["sky_rendering"]["horizon_color"] == pytest.approx([0.8, 0.3, 0.1], abs=2e-5)
    assert runtime["rendering"]["quality"] == "high"
    assert runtime["rendering"]["cloud_coverage"] == 0.7
    assert runtime["entities"][0]["role"] == "directional_light"
    assert runtime["entities"][0]["light"]["intensity"] == 5.0
