"""Executable authoring contracts for shared native particle playback."""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.assets.effect_asset_service import compile_effect_payload, effect_system_defaults
from tech_connector.game_engine.runtime.player_effect_records import prepare_effects
from tech_connector.game_engine.runtime.graph_execution_service import GraphExecutionContext, _emit_surface_impact


def _binding(ref):
    return {"operation": "presentation.event_fx", "node_id": "fx",
            "arguments": ["Hit:", "", str(ref), "Emitter", 1., 1., 1., .4, .18]}


def test_default_capacity_accounts_for_bursts_and_rate_but_respects_explicit_budget():
    from tech_connector.game_engine.assets.effect_asset_service import normalize_effect_properties

    emitter = {"duration": 2, "spawn_rate": 15, "bursts": [{"time": .25, "count": 120}],
               "modules": [{"type": "spawn_burst", "phase": "emitter_spawn", "parameters": {"count": 14}}]}
    props = normalize_effect_properties({"emitters": [emitter]})
    assert props["emitters"][0]["capacity"] == 164
    emitter["capacity"] = 27
    assert normalize_effect_properties({"emitters": [emitter]})["emitters"][0]["capacity"] == 27


def test_shared_artifact_and_event_order(tmp_path):
    data = effect_system_defaults(preset="explosion", quality="realtime", seed=34)
    payload = compile_effect_payload(data, platform="desktop", quality="realtime")
    file = tmp_path / "source.tcfxbin"
    file.write_bytes(payload)
    actor = {"name":"Emitter", "components":[{"type":"effect", "effect_asset_id":str(file)}]}
    original = _binding(file)
    named = {"operation": "presentation.event_fx", "node_id":"second",
             "inputs": {"effect_asset":{"literal":str(file)}, "event_prefix":{"literal":"Hit:"},
                        "target":{"literal":"Emitter"}}}
    producer = {"operation":"event.impact","node_id":"hit",
                "arguments":["Hit:23","Missile","Wall","stone","brick",1,2,3,0,1,0,4]}
    graphs = [("tick", original), ("tick", producer), ("tick", named)]
    rows, notes = prepare_effects(tmp_path/"sample.tcscene", {}, [actor], graphs)
    assert graphs[0][1] == producer
    assert graphs[1][1]["arguments"] == graphs[2][1]["arguments"]
    assert original == _binding(file)
    assert [r.split("\t")[2] for r in rows if r.startswith("FX_SYSTEM\t")] == [hashlib.sha256(payload).hexdigest()]
    assert any(r.startswith("FX_BIND\t" + graphs[1][1]["arguments"][2]) for r in rows)
    assert not any(str(file) in r for r in rows)
    assert [r.split("\t")[1] for r in rows if r.startswith("FX_FORCE\t")] == [
        m["type"] for e in json.loads(payload)["emitters"] for m in e["module_stacks"]["particle_update"]
        if m["type"] in ("drag", "curl_noise", "gravity")]
    assert notes


def test_missing_or_unsupported_asset_never_creates_a_generic_effect(tmp_path):
    path = tmp_path / "asset.tcfxbin"
    scene = tmp_path / "level.tcscene"
    binding = [("tick", _binding(path))]
    with pytest.raises(ValueError, match="Missing gameplay effect"):
        prepare_effects(scene, {}, [], binding)
    payload = json.loads(compile_effect_payload(effect_system_defaults(), platform="desktop", quality="realtime"))
    payload["emitters"][0]["renderers"] = [{"type":"unregistered"}]
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="unregistered"):
        prepare_effects(scene, {}, [], binding)


def test_native_impact_contract_rejects_degenerate_normals(tmp_path):
    hit = {"operation": "event.impact", "arguments": ["Hit:12","A","B","snow","ice",1,2,3,0,0,0,3]}
    with pytest.raises(ValueError, match="normal"):
        prepare_effects(tmp_path/"scene", {}, [], [("tick", hit)])
    context = GraphExecutionContext()
    _emit_surface_impact(context=context, event="Contact", x=2, surface="snow", impulse=5)
    assert context.events[0]["payload"]["normal"] == [0., 1., 0.]
    assert context.events[0]["payload"]["point"] == [2., 0., 0.]


def test_chained_emitters_preserve_legacy_exports_and_cannot_self_spawn(tmp_path):
    from tech_connector.game_engine.runtime.tc_effect_system_service import create_effect_preset
    data = create_effect_preset("fireworks", quality="realtime", seed=43).to_dict()
    source = tmp_path / "source.json"
    source.write_text(json.dumps(data))
    scene = tmp_path / "level.tcscene"
    rows, _ = prepare_effects(scene, {}, [], [("tick", _binding(source))])
    assert rows[0].split("\t")[-1] == "43"
    assert "FX_DEATH\t0\t1\t96\t0.1" in rows
    assert len([r for r in rows if r.startswith("FX_FORCE\tgravity")]) == 2
    compiled = json.loads(compile_effect_payload(data, platform="desktop", quality="realtime"))
    target = compiled["emitters"][1]
    target["module_stacks"]["emitter_spawn"].append({
        "enabled": True, "type": "spawn_burst", "parameters": {"count": 3}})
    source.write_text(json.dumps(compiled))
    rows, _ = prepare_effects(scene, {}, [], [("tick", _binding(source))])
    assert len([r for r in rows if r.startswith("FX_BURST")]) == 1
    compiled["event_bindings"].append({"event_type":"death", "source_emitter":"stars", "target_emitter":"rocket"})
    source.write_text(json.dumps(compiled))
    with pytest.raises(ValueError, match="recursively"):
        prepare_effects(scene, {}, [], [("tick", _binding(source))])


def test_gameplay_patch_accepts_project_effect_id_and_rejects_paths(tmp_path):
    api = open_editor_api(tmp_path)
    level = api.create_game_project_from_template(template_id="third_person", project_name="Cliff")["level_asset_id"]
    system = api.create_effect_system("Afterglow", preset="sparks", quality="realtime")
    event = {"operation": "event.impact", "node_id":"land", "arguments":[
        "Hit:land","Player","Player","rock","stone",1.,2.,3.,0.,1.,0.,10.]}
    binding = _binding(system.asset_id)
    binding["arguments"][3] = "Player"
    patch = {"tick":[binding], "begin_play":[event]}
    invalid = copy.deepcopy(patch)
    invalid["tick"][0]["arguments"][2] = str(api.database.asset(system.asset_id).source_path)
    original = Path(api.inspect_playable_world(level)["path"]).read_bytes()
    with pytest.raises(ValueError, match="project effect ID"):
        api.apply_playable_world_part(level, invalid)
    assert Path(api.inspect_playable_world(level)["path"]).read_bytes() == original
    receipt = api.apply_playable_world_part(level, patch)
    assert receipt["effects"]["definitions"] and receipt["effects"]["fallbacks"]
    state = open_editor_api(tmp_path).inspect_playable_world(level)
    assert state["tick"][-1] == binding
    assert state["begin_play"][-1] == event
