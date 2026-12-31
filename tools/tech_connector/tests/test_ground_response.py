"""Ground response authoring from selection and prompts through native scene records."""
from copy import deepcopy

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch
from tech_connector.game_engine.runtime.ground_response import (
    assign_ground_response, ground_actors, ground_response_presets, normalize_ground_response,
)
from tech_connector.game_engine.runtime.player_actor_records import _entity_records
from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime


@pytest.mark.parametrize("kind", ["dry", "mud", "dirt", "snow", "ice", "wet_paint", "sand"])
def test_surface_preset_cooks_on_solid_actor(kind):
    actor = {"name": "Ridge", "collider": {"shape": "box", "ground_response": kind}}
    original = deepcopy(actor)
    validate_playable_patch({"entities": [actor]})
    response = normalize_ground_response(kind)
    rows = [r.split("\t") for r in _entity_records(actor, [], []) if r.startswith("GROUNDRESPONSE")]
    assert actor == original
    if kind == "dry":
        assert not rows
        return
    row, = rows
    assert row[:3] == ["GROUNDRESPONSE", "Ridge", kind]
    assert list(map(float, row[3:])) == pytest.approx([
        response["grip"], response["depth_m"], response["opacity"], response["lifetime"],
        response["transfer_m"], *response["color"],
    ])
    assert response["grip"] < 1 and response["opacity"] > 0


@pytest.mark.parametrize("bad", [
    None, {}, {"kind": "asphalt"}, {"kind": "dry", "transfer_m": 2.},
    {"kind": "mud", "grip": 0.}, {"kind": "mud", "grip": float("inf")},
    {"kind": "dirt", "opacity": 1.1}, {"kind": "dirt", "lifetime": 0.},
    {"kind": "wet_paint", "transfer_m": -1}, {"kind": "ice", "opacity": True},
    {"kind": "sand", "color": [0, 1, 2]}, {"kind": "snow", "color": [0, 1]},
    {"kind": "snow", "deph_m": .1}, {"kind": "mud", "depth_m": .16},
])
def test_incorrect_surface_is_rejected_before_save_and_cooking(bad):
    actor = {"name": "Grade", "collider": {"shape": "box"}}
    before = deepcopy(actor)
    with pytest.raises(ValueError):
        assign_ground_response([actor], bad)
    assert actor == before
    actor["collider"]["ground_response"] = bad
    with pytest.raises(ValueError):
        validate_playable_patch({"entities": [actor]})
    with pytest.raises(ValueError):
        _entity_records(actor, [], [])


def test_trigger_and_ambiguous_selection_cannot_change_any_actor():
    pair = [{"name": "Ridge", "entity_id": "one", "collider": {"shape": "box"}},
            {"name": "Ridge", "entity_id": "two", "collider": {"trigger": True}}]
    with pytest.raises(ValueError, match="ambiguous"):
        ground_actors(pair, ["Ridge"])
    with pytest.raises(ValueError, match="only once"):
        ground_actors(pair, ["one", "one"])
    before = deepcopy(pair)
    with pytest.raises(ValueError, match="solid collider"):
        assign_ground_response(pair, {"kind": "ice"})
    assert pair == before
    actor = {"name": "Door", "collider": {"trigger": True, "ground_response": "snow"}}
    with pytest.raises(ValueError, match="solid collider"):
        validate_playable_patch({"entities": [actor]})
    with pytest.raises(ValueError, match="solid collider"):
        _entity_records(actor, [], [])


def test_api_applies_and_reopens_ground_settings_without_changing_other_components(tmp_path):
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Lot", folder="Assets/Levels")
    ids = [api.create_level_actor(level.asset_id, "cube", name=name)["actor_ids"][0]
           for name in ("Bank", "Ridge", "Spot")]
    before = api.level_actors(level.asset_id)
    profile = {"kind": "wet_paint", "color": [.9, .08, .12], "transfer_m": 3.25}
    result = api.set_level_ground_response(level.asset_id, [ids[0], "Ridge"], deepcopy(profile))
    assert result["changed_count"] == 2
    api = TCEditorAPI(tmp_path)
    read = api.inspect_level_change(level.asset_id, "ground_response", actor_ids=ids[:2])
    assert read["response"] == profile
    after = api.level_actors(level.asset_id)
    for actor in after[:2]:
        assert actor["collider"].pop("ground_response") == profile
    assert after == before
    with pytest.raises(ValueError, match="disagree"):
        api.inspect_level_change(level.asset_id, "ground_response", actor_ids=ids)
    manifest = tmp_path / "sample.tcruntime"
    saved_path = api.database.asset(level.asset_id).source_path
    compile_tcscene_for_runtime(saved_path, manifest)
    records = [r.split("\t") for r in manifest.read_text().splitlines() if r.startswith("GROUNDRESPONSE")]
    assert [r[1] for r in records] == ["Bank", "Ridge"]
    assert all(r[2] == "wet_paint" and float(r[7]) == 3.25 for r in records)
    api.set_level_actor_lock(level.asset_id, [ids[1]], True)
    with pytest.raises(ValueError, match="Unlock"):
        api.set_level_ground_response(level.asset_id, ids, {"kind": "dry"})
    assert api.inspect_level_change(level.asset_id, "ground_response", actor_ids=ids[:2])["response"] == profile
    api.set_level_actor_lock(level.asset_id, [ids[1]], False)
    api.set_level_ground_response(level.asset_id, ids, {"kind": "dry"})
    assert all("ground_response" not in r["collider"] for r in api.level_actors(level.asset_id))
    compile_tcscene_for_runtime(saved_path, manifest)
    assert "GROUNDRESPONSE" not in manifest.read_text()


def test_readback_uses_persisted_ground_after_an_intervening_change(tmp_path, monkeypatch):
    from tech_connector.tests.test_native_saved_state_readbacks import constants, open_editor_api, run
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    api = open_editor_api(str(tmp_path / "project"))
    level = api.create_asset("tc.level", "Run", folder="Assets/Levels")
    api.create_level_actor(level.asset_id, "cube", name="Receiver")
    recover = run(api, "set_level_ground_response", level_asset_id=level.asset_id,
                  actor_ids=["Receiver"], response={"kind": "dirt", "lifetime": 25.})
    assert recover()["status"] == "postconditions_observed"
    api.set_level_ground_response(level.asset_id, ["Receiver"], {"kind": "ice"})
    assert recover()["status"] == "reconciliation_required"


@pytest.mark.parametrize("preset", ["mud", "dry"])
def test_string_preset_roundtrip_through_action_dispatch(tmp_path, monkeypatch, preset):
    from tech_connector.tests.test_native_saved_state_readbacks import constants, open_editor_api, run
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    api = open_editor_api(str(tmp_path / "project"))
    level = api.create_asset("tc.level", "Trail", folder="Assets/Levels")
    api.create_level_actor(level.asset_id, "cube", name="Ridge")
    api.set_level_ground_response(level.asset_id, ["Ridge"], "ice")
    run(api, "set_level_ground_response", level_asset_id=level.asset_id,
        actor_ids=["Ridge"], response=preset)
    assert api.level_actors(level.asset_id)[0]["collider"]["ground_response"] == preset


def test_editor_discovery_distinguishes_observers_writes_and_python_helpers():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation, native_editor_operation_catalog,
    )
    from tech_connector.services.engine_editor_operation_service import editor_operation_registry

    catalog = native_editor_operation_catalog()
    registry = editor_operation_registry()
    for method, observer in [("set_level_ground_response", False), ("get_ground_response_presets", True)]:
        assert catalog["native." + method].context_read_safe is observer
        assert registry["editor." + method].context_read_safe is observer
    for helper in ("figure_glb_bytes", "character_glb_bytes"):
        assert callable(getattr(TCEditorAPI, helper))
        assert "native." + helper not in catalog
        assert native_editor_operation("native." + helper) is None


def test_presets_and_multiple_ground_actors_do_not_alias_mutable_color():
    preset = TCEditorAPI.get_ground_response_presets()["sand"]
    pair = [{"collider": {"shape": "box"}} for _ in range(2)]
    assign_ground_response(pair, preset)
    pair[0]["collider"]["ground_response"]["color"][0] = 1.
    assert pair[1]["collider"]["ground_response"]["color"][0] != 1.
    assert preset == ground_response_presets()["sand"]


def test_inspector_stages_one_undoable_change_and_preserves_inactive_values(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    from tech_connector.ui.game_engine.engine_workspace import ActorDetailsPanel
    from tech_connector.ui.game_engine.ground_response_dialog import GroundResponseDialog

    app = widgets.QApplication.instance() or widgets.QApplication([])
    original = {"kind": "wet_paint", "depth_m": .00123987, "grip": .867623, "color": [0., .5, .8]}

    class Viewport:
        _selected_scene_proxy = {"name": "Slope", "collider": {"ground_response": original, "shape": "box"}}

        def selected_level_actor_proxies(self):
            return [self._selected_scene_proxy]

        def _runtime_entity_for_proxy(self, proxy):
            return proxy

        def _push_level_actor_undo(self, label):
            history.append(deepcopy(self._selected_scene_proxy))

        def _finish_level_actor_edit(self, message):
            updates.append(message)

    history, updates = [], []
    view = Viewport()
    panel = ActorDetailsPanel(view)
    try:
        assert panel.ground_response.isEnabled() and "Wet Paint" in panel.ground_response.text()
        monkeypatch.setattr(GroundResponseDialog, "exec", lambda _self: 0)
        panel.ground_response.click()
        assert not history and not updates

        def change_carry(dialog):
            dialog.inputs["transfer_m"][0].setValue(4.)
            return 1

        monkeypatch.setattr(GroundResponseDialog, "exec", change_carry)
        panel.ground_response.click()
        assert len(history) == len(updates) == 1
        assert history[0]["collider"]["ground_response"] == original
        result = view._selected_scene_proxy["collider"]["ground_response"]
        assert result["grip"] == original["grip"] and result["depth_m"] == original["depth_m"]
        assert result["transfer_m"] == 4.
        view._selected_scene_proxy["editor_locked"] = True
        panel.refresh()
        assert not panel.ground_response.isEnabled()
    finally:
        panel.deleteLater()
        app.processEvents()
