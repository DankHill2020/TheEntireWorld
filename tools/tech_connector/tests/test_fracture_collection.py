"""Cross-check portable physics, simulation and collection integrity."""
from copy import deepcopy
import json
from pathlib import Path
import time

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI, open_editor_api
from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch
from tech_connector.game_engine.integration.world_physics_runtime_qualification_service import _test_glass_impacts
from tech_connector.game_engine.runtime.fracture_collection import evaluate_fracture, sample_field, validate_collection
from tech_connector.game_engine.runtime.physics_product_runtime_service import execute_physics_product
from tech_connector.game_engine.runtime.player_fracture_records import fracture_records
from tech_connector.game_engine.runtime.simulation_product_runtime_service import execute_simulation_product


def _bridge():
    return {
        "pieces": [
            {"id": "root", "position": [-1, 0, 0], "anchored": True, "neighbors": ["pin"]},
            {"id": "pin", "position": [0, 0, 0], "neighbors": ["plank"]},
            {"id": "plank", "position": [1, 0, 0]},
            {"id": "loose", "position": [0, 0, 2]},
        ],
        "clusters": [{"id": "group", "children": ["pin", "plank"], "strain_threshold": 4}],
    }


@pytest.mark.parametrize("shape", [
    {"radius": 2},
    {"type": "box", "half_extents": [2, 1, 1]},
    {"type": "capsule", "start": [0, -1, 0], "end": [0, 1, 0], "radius": 2},
    {"type": "plane", "normal": [2, 0, 0], "half_thickness": 2},
    {"type": "spline", "points": [[0, -2, 0], [0, 1, 0], [0, 1, 2]], "radius": 2},
])
def test_signed_distance_falloff_for_local_fields(shape):
    field = {"shape": shape, "parameters": {"magnitude": 4}, "field_type": "strain"}
    sample = sample_field(field, {"point": [1, 0, 0]})
    assert sample["value"] == 2 and sample["inside"] and not sample["scene_modified"]
    assert not sample_field(field, {"point": [3, 0, 0]})["inside"]
    shifted = dict(field, shape=dict(shape, origin=[6, 0, 0]))
    assert sample_field(shifted, {"point": [7, 0, 0]})["value"] == 2


def test_linked_assets_localize_replay_and_preserve_source(tmp_path):
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / "assets.sqlite3"))
    mesh = api.create_asset("tc.data", "Input")
    definition = _bridge() | {"source_mesh_asset_id": mesh.asset_id}
    parts = api.create_physics_product("tc.fracture_collection", "Suspension", properties=definition)
    bridge = api.create_physics_product("tc.destructible_asset", "Crossing", properties={
        "source_mesh_asset_id": mesh.asset_id, "fracture_collection_asset_id": parts.asset_id, "damage": {"threshold": 5}})
    field = api.create_physics_product("tc.physics_field", "Wave", properties={
        "field_type": "strain", "shape": {"type": "box", "half_extents": [.6, .6, .6]}, "parameters": {"magnitude": 6}})
    before = api.cook_physics_product(bridge.asset_id).path.read_bytes()
    assert json.loads(before)["fracture_collection"]["pieces"] == definition["pieces"]
    tap = api.execute_physics_product(bridge.asset_id, context={"piece_id": "pin", "damage": 4})
    assert not tap["broken"]
    first = api.execute_physics_product(bridge.asset_id, context={"field_asset_id": field.asset_id})
    assert first["released_piece_ids"] == ["pin", "plank"] and first["scene_modified"] is False
    assert [row["reason"] for row in first["break_events"]] == ["threshold", "lost_support"]
    again = api.execute_physics_product(bridge.asset_id, context={"fracture_state": first["fracture_state"]})
    assert not again["break_events"] and first["fracture_state"] == again["fracture_state"]
    assert api.cook_physics_product(bridge.asset_id).path.read_bytes() == before
    with pytest.raises(ValueError):
        api.execute_physics_product(parts.asset_id, context={"field_asset_id": mesh.asset_id})
    wrong = api.create_physics_product("tc.destructible_asset", "Mismatch", properties={
        "source_mesh_asset_id": mesh.asset_id, "fracture_collection_asset_id": field.asset_id})
    assert api.validate_physics_product(wrong.asset_id)[0]["severity"] == "error"
    with pytest.raises(ValueError):
        api.cook_physics_product(wrong.asset_id)


def test_damage_accumulates_by_piece_and_strain_is_instantaneous():
    asset = _bridge()
    action = {"damage": 2.5, "point": [0, 0, 0], "radius": .5}
    snapshot = deepcopy((asset, action))
    before = execute_physics_product("tc.fracture_collection", asset, action)
    assert not before["broken"] and before["fracture_state"]["damage_by_piece"]["pin"] == 2.5
    after = execute_simulation_product("tc.destruction_fracture", asset,
                                       dict(action, fracture_state=before["fracture_state"]))
    assert after["broken_piece_ids"] == ["pin", "plank"]
    assert (asset, action) == snapshot
    asset["pieces"].reverse()
    assert evaluate_fracture(asset, action)["fracture_state"] == before["fracture_state"]
    first = evaluate_fracture(asset, {"strain": 3., "piece_id": "pin"})
    second = evaluate_fracture(asset, {"strain": 3., "piece_id": "pin", "fracture_state": first["fracture_state"]})
    assert not second["broken"]
    asset["pieces"][1]["position"][0] += 1.
    with pytest.raises(ValueError, match="match"):
        evaluate_fracture(asset, {"fracture_state": first["fracture_state"]})


def test_unanchored_or_redundantly_supported_components_stay_in_place():
    asset = _bridge()
    asset["pieces"][0]["anchored"] = False
    assert evaluate_fracture(asset, {"piece_id": "pin", "damage": 6})["released_piece_ids"] == ["pin"]
    asset["pieces"][0].update(anchored=True, neighbors=["pin", "plank"])
    assert evaluate_fracture(asset, {"piece_id": "pin", "damage": 6})["released_piece_ids"] == ["pin"]
    assert not evaluate_fracture(asset, {"piece_id": "root", "damage": 100.})["broken"]


@pytest.mark.parametrize("override", [
    {"pieces": [{"id": 0}, {"id": "0"}]}, {"pieces": [{"id": "a", "neighbors": ["a"]}]},
    {"clusters": [{"id": "x", "children": ["x"]}]}, {"clusters": [{"id": "x", "children": ["unknown"]}]},
    {"pieces": [{"strain_threshold": float("nan")}]}, {"pieces": [{"anchored": "false"}]},
])
def test_invalid_collections_fail_before_execution(override):
    with pytest.raises(ValueError):
        validate_collection(_bridge() | override)


@pytest.mark.parametrize("context", [
    {"strain": float("inf")}, {"field": {"field_type": "kill"}}, {"damage": 7, "point": [0, 0, 0]},
    {"field": {"field_type": "strain", "shape": {"type": "volume_mask"}}},
    {"damage": 7, "field_asset_id": "unresolved"}, {"damage": 7, "field": None},
    {"damage": 7, "origin": [5, 5, 5]}, {"damage": 7, "falloff": "linear"},
    {"field": {"field_type": "strain", "shape": {"center": [2, 1, 2], "radius": 2}}},
    {"field": {"field_type": "strain", "shape": {"origin": [9, 0, 0], "radius": 2},
               "parameters": {"magnitude": -12.}}},
    {"piece_id": "unknown"}, {"damage": 3, "point": [0, 0], "radius": .5},
])
def test_reject_invalid_loads_and_unsupported_fields(context):
    with pytest.raises(ValueError):
        evaluate_fracture(_bridge(), context)


def test_no_partial_or_inconsistent_support_history_can_restore():
    intact = evaluate_fracture(_bridge(), {"accumulated_damage": .25})["fracture_state"]
    assert intact["damage_by_piece"]["root"] == 0.
    with pytest.raises(ValueError, match="complete history"):
        evaluate_fracture(_bridge(), {"fracture_state": dict(intact, damage_by_piece={"pin": .25})})
    with pytest.raises(ValueError, match="support"):
        evaluate_fracture(_bridge(), {"fracture_state": dict(intact, released_piece_ids=["pin"])})


def test_actual_glass_separation_and_light_impact_control():
    checks, evidence = _test_glass_impacts()
    assert all(checks.values()), evidence
    assert evidence["strong"]["gap"] > evidence["light"]["gap"]


def _tile(name):
    return {"name": name, "render": {"mesh": "builtin:cube"}, "collider": {"half_extents": [.49] * 3}}


def test_player_cooks_anchors_thresholds_and_bidirectional_support_by_actor_name():
    asset = dict(_bridge(), id="span", minimum_speed=.625)
    asset["pieces"][1].update(actor="Deep post", mass=3)
    level = [_tile(name) for name in ("loose", "Deep post", "plank", "root")]
    rows = [line.split("\t") for line in fracture_records([asset], level)]
    assert rows == [
        ["FRACTUREPIECE", "span", "loose", "loose", "0", "1", "1", "0.625"],
        ["FRACTUREPIECE", "span", "pin", "Deep post", "0", "4", "3", "0.625", "plank", "root"],
        ["FRACTUREPIECE", "span", "plank", "plank", "0", "4", "1", "0.625", "Deep post"],
        ["FRACTUREPIECE", "span", "root", "root", "1", "1", "1", "0.625", "Deep post"],
    ]
    asset["pieces"].reverse()
    assert fracture_records([asset], level[::-1]) == ["\t".join(row) for row in rows]


@pytest.mark.parametrize("bad_binding", [
    {"name": "Missing"}, {"collider": {"trigger": True}}, {"collider": {}}, {"render": {}},
    {"rigid_body": {"dynamic": True}}, {"attachment": {"parent": "Root"}},
])
def test_player_rejects_ambiguous_or_invalid_bindings(bad_binding):
    level = [_tile("slat") | bad_binding]
    with pytest.raises(ValueError):
        fracture_records([{"id": "fence", "pieces": [{"id": "slat"}]}], level)


def test_player_rejects_reused_actors_between_collections():
    slat = {"id": "fence", "pieces": [{"id": "slat"}]}
    with pytest.raises(ValueError, match="unique"):
        fracture_records([slat, dict(slat, id="other")], [_tile("slat")])


def test_playable_part_binds_existing_and_new_pieces_only_after_successful_cook(tmp_path):
    api = open_editor_api(tmp_path)
    created = api.create_validation_world(name="Workshop")
    level, source = created["level_asset_id"], Path(created["path"])
    api.apply_playable_world_part(level, {"entities": [_tile("Anchor")]})
    span = {"id": "rack", "pieces": [
        {"id": "root", "actor": "Anchor", "anchored": True, "neighbors": ["beam"]},
        {"id": "beam", "mass": 1.5, "strain_threshold": 12.},
    ]}
    patch = {"entities": [_tile("beam")], "fracture_collections": [span]}
    before = deepcopy(patch)
    api.apply_playable_world_part(level, patch)
    assert api.inspect_playable_world(level)["fracture_collections"] == [span] and patch == before
    content = source.read_bytes()
    for bad in (span, dict(span, id="duplicate"), {"id": "new", "pieces": [{"id": "NoSuchActor"}]}):
        with pytest.raises(ValueError):
            api.apply_playable_world_part(level, {"entities": [_tile("extra")], "fracture_collections": [bad]})
        assert source.read_bytes() == content


@pytest.mark.parametrize("overrides", [
    {"neighbors": ["missing"]}, {"mass": -5}, {"anchored": "yes"}, {"damage": 12},
    {"minimum_speed": -1}, {"strain_threshold": 0},
])
def test_playable_patch_rejects_bad_topology_and_physics_before_writing(overrides):
    with pytest.raises(ValueError):
        validate_playable_patch({"fracture_collections": [{"id": "bridge", "pieces": [
            {"id": "slab", **overrides}]}]})


def test_no_input_fracture_frames_replicate_and_rollback_on_loopback():
    from contextlib import closing

    from tech_connector.game_engine.runtime.tc_physics_network_service import (
        PhysicsDatagramTransport, PhysicsReplicationSession,
    )
    from tech_connector.game_engine.runtime.tc_physics_replay_service import (
        DeterministicPhysicsRecorder, replication_packet,
    )
    with closing(PhysicsDatagramTransport("pier")) as tx, closing(PhysicsDatagramTransport("pier")) as rx:
        server = PhysicsReplicationSession(tx)
        client = PhysicsReplicationSession(rx, DeterministicPhysicsRecorder(capacity=2))
        asset = _bridge()
        state = {}
        for tick in (1, 2):
            result = evaluate_fracture(asset, {"piece_id": "pin", "damage": 2.5, "fracture_state": state})
            state = result["fracture_state"]
            frame = server.recorder.record(tick, state)
            server.send_frame(rx.address, frame)
            deadline = time.monotonic() + 2.
            while time.monotonic() < deadline and (client.latest_authoritative_frame < tick or tx.unacknowledged_count):
                client.poll()
                server.poll()
                tx.service_retries()
                time.sleep(.001)
            assert client.latest_authoritative_frame == tick and not tx.unacknowledged_count
            assert client.recorder.rollback(tick) == state
        broken = client.recorder.rollback(2)
        assert broken["released_piece_ids"] == ["pin", "plank"]
        assert not evaluate_fracture(asset, {"fracture_state": broken})["break_events"]
        corrupt = replication_packet(frame)
        corrupt.update(frame=3, state={})
        with pytest.raises(ValueError, match="state hash"):
            client._receive("state", corrupt, tx.address)
        intact = client.recorder.rollback(1)
        assert not intact["released_piece_ids"] and client.latest_authoritative_frame == 2
        assert evaluate_fracture(asset, {"piece_id": "pin", "damage": 2.5, "fracture_state": intact})["fracture_state"] == broken


def test_native_reconnect_evidence_requires_actual_join_during_motion_without_duplicates():
    from tech_connector.game_engine.integration.animation_physics_gate_closure_service import _fracture_reconnect_evidence
    initial = "TC_FRACTURE_STATE frame=-1 released=0 moving=0 hash=11\n"
    intact = "TC_FRACTURE_STATE frame=11 released=0 moving=0 hash=11\n"
    impact = "TC_FRACTURE_STATE frame=20 released=1 moving=1 hash=21\n"
    moving = "TC_FRACTURE_STATE frame=30 released=1 moving=1 hash=31\n"
    event = "TC_EVENT FractureBreak:group:post:threshold\n"
    server = initial + intact + impact + event + moving

    def passes(log):
        return all(_fracture_reconnect_evidence(server, initial + intact, log)["checks"].values())

    assert passes(initial + moving)
    for log in ("", initial, initial + impact, initial + moving + event, initial + moving + moving,
                initial + moving.replace("31", "41"), initial + moving.replace("moving=1", "moving=0")):
        assert not passes(log)

