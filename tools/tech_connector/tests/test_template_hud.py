"""Starter UI contracts at the editor preview boundary. Native shots cover font fitting."""

from itertools import combinations

import pytest

from tech_connector.game_engine.assets.ui_document_asset_service import (
    layout_ui_document,
    validate_ui_document,
)
from tech_connector.game_engine.authoring.game_template_service import (
    available_game_templates,
    preview_template_world,
)
from tech_connector.game_engine.authoring.template_hud import _template_ui_document


def _widgets(world):
    return {widget["id"]: widget for widget in world["ui_document"]["widgets"]}


@pytest.mark.parametrize("key", [recipe["qualified_id"] for recipe in available_game_templates()])
def test_starters_show_a_readable_guide_and_clear_the_playfield(key):
    world = preview_template_world(key)
    document = world["ui_document"]
    assert not [issue for issue in validate_ui_document(document) if issue.severity == "error"]
    widgets = _widgets(world)
    assert set(widgets) == set(world["ui"]["widgets"])
    guide = widgets["minimap"] if world["level_map"]["minimap_enabled"] else widgets["interaction_prompt"]
    assert guide["type"] == "panel" and guide["accessible_name"] == "Objective and controls"
    assert guide["text"].strip() and "━" not in guide["text"]
    assert all(row["text"] != "Objective: in progress" for row in widgets.values())

    for width, height in ((854, 480), (1280, 720), (1920, 1080)):
        layout = layout_ui_document(document, viewport=(width, height))["widgets"]
        for widget in layout:
            x, y, w, h = widget["rect"]
            assert 24 <= x < x + w <= width - 24
            assert 24 <= y < y + h <= height - 24
            if widget["id"] in {"crosshair", "aim_reticle", "target_reticle"}:
                assert (x + w / 2, y + h / 2) == (width / 2, height / 2)
                assert widget["text"] == "+"
            else:
                assert not (x <= width / 2 <= x + w and y <= height / 2 <= y + h)
        for first, second in combinations(layout, 2):
            x, y, w, h = first["rect"]
            a, b, c, d = second["rect"]
            assert x + w <= a or a + c <= x or y + h <= b or b + d <= y, (first, second)


def test_horror_guidance_uses_remapped_flashlight_and_automatic_door():
    world = preview_template_world("first_person/survival_horror")
    world["input_bindings"]["flashlight"] = "T"
    world["ui_document"] = _template_ui_document(world["ui"]["widgets"], world=world)
    widgets = _widgets(world)
    help_text = widgets["interaction_prompt"]["text"]
    assert "T flashlight" in help_text and "automatically" in help_text
    assert "interact" not in help_text.lower()
    assert widgets["stamina_meter"]["secondary_binding"] == "Player.health"


def test_feedback_tracks_runtime_mechanics_and_preserves_widget_ids():
    combat = preview_template_world("third_person/combat")
    enemy = next(row for row in combat["entities"] if row.get("role") == "enemy")
    enemy["name"] = "SparringPartner"
    combat["ui_document"] = _template_ui_document(combat["ui"]["widgets"], world=combat)
    assert _widgets(combat)["combo_counter"]["binding"] == "SparringPartner.health"
    course = preview_template_world("third_person/platforming")
    assert _widgets(course)["score_counter"]["binding"] == "Player.reached_route_goal"
    pickups = _widgets(preview_template_world("third_person/none"))
    assert pickups["pickup_counter"]["secondary_binding"] == "Player.pickup_goal"
    assert "beacons" in pickups["objective_tracker"]["text"]


def test_standalone_hud_keeps_combo_binding_without_requiring_a_world():
    [widget] = _template_ui_document(["combo_counter"])["widgets"]
    assert widget["binding"] == "Player.combo_count"
