from __future__ import annotations

import os
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.ui.game_engine.asset_specialized_editors import (
    CombatDamageProfileEditorWidget, CombatHitVolumeEditorWidget,
)


def _app():
    return QApplication.instance() or QApplication([])


def test_combat_profile_editor_round_trips_zones_reactions_and_budgets():
    _app()
    widget = CombatDamageProfileEditorWidget()
    widget.load_settings({
        "profile_id": "enemy", "maximum_health": 125.0, "default_zone": "torso",
        "gore_mode": "full", "body_zones": [
            {"zone_id": "torso", "bone_patterns": ["*spine*"], "damage_multiplier": 1.0},
            {"zone_id": "head", "bone_patterns": ["*head*"], "damage_multiplier": 2.5,
             "critical": True, "severable": True, "sever_threshold": 50.0,
             "detached_mesh_asset_id": "mesh.head", "wound_cap_asset_id": "mesh.neck_cap",
             "impact_decal_asset_id": "decal.impact", "blood_decal_asset_id": "decal.blood"},
        ],
        "reaction_clips": {"head.back.knockdown": "anim.head_back"},
        "maximum_detached_parts": 10, "maximum_surface_marks": 96,
    })

    values = widget.settings()
    assert values["profile_id"] == "enemy"
    assert values["maximum_health"] == 125.0
    assert values["gore_mode"] == "full"
    assert values["reaction_clips"] == {"head.back.knockdown": "anim.head_back"}
    head = next(zone for zone in values["body_zones"] if zone["zone_id"] == "head")
    assert head["severable"] is True
    assert head["detached_mesh_asset_id"] == "mesh.head"
    assert head["blood_decal_asset_id"] == "decal.blood"
    assert widget.validation_issues() == []


def test_combat_profile_editor_flags_unsafe_severing_and_stays_responsive():
    _app()
    values = {
        "profile_id": "crowd", "default_zone": "zone_0",
        "body_zones": [
            {"zone_id": f"zone_{index}", "bone_patterns": [f"bone_{index}"],
             "damage_multiplier": 1.0, "severable": index == 3}
            for index in range(32)
        ],
    }
    started = perf_counter()
    widget = CombatDamageProfileEditorWidget()
    widget.load_settings(values)
    elapsed_ms = (perf_counter() - started) * 1000.0

    assert elapsed_ms < 250.0
    assert any("detached mesh and wound cap" in issue for issue in widget.validation_issues())
    assert widget.zones.rowCount() == 32


def test_hit_volume_editor_overlays_generated_primitives_on_linked_skeleton(tmp_path):
    _app()
    api = TCEditorAPI(tmp_path)
    profile = api.create_combat_damage_profile("HitProfile")
    skeleton = api.create_asset("tc.skeleton", "HeroSkeleton", properties={"bones": [
        {"name": "root", "reference_translation": [0.0, 0.0, 0.0]},
        {"name": "spine_01", "parent": "root", "reference_translation": [0.0, 1.0, 0.0]},
        {"name": "head", "parent": "spine_01", "reference_translation": [0.0, 0.8, 0.0]},
    ]})
    api.generate_combat_hit_volumes(profile.asset_id, skeleton.asset_id)
    values = api.gameplay_systems.properties(profile.asset_id)
    widget = CombatHitVolumeEditorWidget(api.database)
    widget.load_settings(values)

    assert widget.table.rowCount() == 3
    assert len(widget.viewport._hit_volumes) == 3
    assert widget.viewport._positions["head"] == (0.0, 1.8, 0.0)
    assert widget.validation_issues() == []
    widget.viewport.resize(640, 420)
    rendered = widget.viewport.grab()
    assert not rendered.isNull()
