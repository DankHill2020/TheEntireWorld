"""Headless native gameplay proofs against disposable authored levels."""
import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime.player_actor_records import _attachment_records
from tech_connector.game_engine.runtime.tc_player_build_service import _resolve_player_executable


def test_character_surface_ownership_attaches_only_the_intended_components():
    scout = {"name": "Scout"}
    coat = {"name": "Jacket", "role": "character_surface_component", "owner": "Scout"}
    item = {"name": "Ball", "role": "projectile", "owner": "Scout"}
    badge = {**coat, "name": "Badge", "attachment": {"parent": "Jacket", "offset": [0, 1, 0]}}
    assert _attachment_records([badge, coat, item, scout]) == [
        "ATTACH\tBadge\tJacket\t0\t1\t0\t0\t0\t0\t1",
        "ATTACH\tJacket\tScout\t0\t0\t0\t0\t0\t0\t1",
    ]
    assert "attachment" not in coat
    with pytest.raises(ValueError, match="unknown parent"):
        _attachment_records([coat])


def test_native_replay_distinguishes_travel_and_records_floor_contacts(tmp_path):
    try:
        _resolve_player_executable(None)
    except FileNotFoundError as exc:
        pytest.skip(str(exc))
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector/assets.sqlite3"))
    level = api.create_validation_world("DirectionTest")["level_asset_id"]
    api.apply_playable_world_part(level, {
        "simulation": {"floor_enabled": False},
        "entities": [
            {"name": "Deck", "transform": {"position": [0, -.5, 0], "scale": [14, 1, 3]},
             "collider": {"shape": "box", "half_extents": [.5, .5, .5]}},
            {"name": "Runner", "role": "player", "transform": {"position": [0, 1, 0]},
             "rigid_body": {"dynamic": True, "mass": 72},
             "collider": {"shape": "capsule", "radius": .3, "half_height": .6, "world_up": True}},
            {"name": "Orbit", "camera": {"active": True}, "transform": {"position": [0, 2, -7]}},
        ],
        "tick": [
            {"node_id": "walk", "operation": "character.move",
             "arguments": ["Runner", 4, 32, 40, .35, "plane_2d", .12, .3, 45, "face_travel"]},
            {"node_id": "jump", "operation": "character.jump", "arguments": ["Runner", 5, .1, .1]},
            {"node_id": "track", "operation": "camera.follow", "arguments": ["Orbit", "Runner", 0, 2, -7, 1, 0, 8]},
        ]})
    controls = [{"frames": 60, "x": 1}, {"frames": 30, "x": -1, "y": 1, "jump": True}]
    result = api.inspect_level_runtime_replay(level, controls, trace_events=True)
    state = result["state"]
    tracks = state["replay"]
    entities = {e["name"]: e for e in state["entities"]}
    by_id = {track["id"]: track["samples"] for track in tracks["tracks"]}
    runner = by_id[entities["Runner"]["id"]]
    camera = by_id[entities["Orbit"]["id"]]
    assert tracks["complete"] and len(runner) == len(camera) == len(tracks["event_counts"]) == 91
    assert runner[0][:3] == [0, 1, 0] and runner[60][0] > 1 and camera[60][0] > 1
    assert runner[60][4] == entities["Deck"]["id"] and runner[-1][4] == 0
    assert runner[60][3] == 90 and runner[-1][3] == entities["Runner"]["rotation"][1] == -90
    assert runner[-1][1] > 1.5 and all(point[2] == 0 for point in runner)
    assert tracks["event_counts"][-1] == len(result["events"])
    assert "CharacterJump:Runner" in result["events"][tracks["event_counts"][60]:]
    plain = api.inspect_level_runtime_replay(level, controls, trace_events=False)
    assert "replay" not in plain["state"]
    assert plain["state"]["entities"] == state["entities"]


def test_third_person_gameplay_through_saved_project(tmp_path):
    """Use only player inputs. Never inject positions, health, pickups, or score."""
    try:
        _resolve_player_executable(None)
    except FileNotFoundError as exc:
        pytest.skip(str(exc))
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector/assets.sqlite3"))
    project = api.create_game_project_from_template(template_id="third_person", variant_id="none")
    assert project["validation"]["ready_to_play"], project["validation"]["issues"]
    level = project["level_asset_id"]

    def play(controls):
        result = api.inspect_level_runtime_replay(level, controls, trace_events=True)
        assert not result["events_truncated"]
        assert result["state"]["replay"]["complete"]
        return result["state"], result["events"]

    # Sprint around the obstacle and jump between each pair of beacon platforms.
    controls = [{"frames": 12}, {"frames": 125, "x": -1, "y": .8, "sprint": True}, {"frames": 15}]
    for x, y, travel, settle in ((1, 1, 47, 46), (1, 0, 51, 42), (1, -.5, 46, 44), (1, 1, 37, 47)):
        movement = {"x": x, "y": y, "sprint": True}
        controls.extend([{"frames": 1, "jump": True, **movement}, {"frames": travel, **movement},
                         {"frames": settle}])
    won, events = play(controls)
    assert [event for event in events if event.startswith("PickupCollected:")] == [
        f"PickupCollected:TrailBeacon{index}" for index in range(1, 6)
    ]
    assert events.count("CharacterJump:Player") == 4
    assert events.count("ObjectiveCompleted:Player") == 1
    assert events.index("ObjectiveCompleted:Player") > events.index("PickupCollected:TrailBeacon5")
    assert won["variables"]["Player.objective_complete"] == 1
    assert won["variables"]["Player.pickups_collected"] == won["variables"]["Player.pickup_goal"] == 5
    widgets = {w["id"]: w["text"] for w in won["hud_widgets"]}
    assert widgets["objective_tracker"] == "Trail complete!"
    assert widgets["pickup_counter"] == "Collected 5 / 5"
    actors = {entity["name"]: entity["id"] for entity in won["entities"]}
    tracks = {track["id"]: track["samples"] for track in won["replay"]["tracks"]}
    player, camera = tracks[actors["Player"]], tracks[actors["RuntimeCamera"]]
    assert len(player) == len(camera) == 517
    assert min(sample[1] for sample in player) > -0.01
    assert [player[tick][4] for tick in (246, 340, 431, 516)] == [
        actors[f"AdventurePlatform{index}"] for index in range(1, 5)
    ]
    assert player[-1][1] == pytest.approx(2.7, abs=.02)
    assert camera[-1][0] == pytest.approx(player[-1][0], abs=.1)
    assert camera[-1][2] == pytest.approx(player[-1][2] - 4.2, abs=.1)

    # Individual skinned pieces can animate correctly while left behind at spawn.
    poses = {entity["name"]: entity for entity in won["entities"]}
    surfaces = {name for name in poses if name.startswith("Player__surface_")}
    assert {"Player__surface_hair", "Player__surface_cloth_upper", "Player__surface_cloth_lower"} <= surfaces
    for name in surfaces:
        assert poses[name]["position"] == pytest.approx(poses["Player"]["position"]), name
        assert poses[name]["rotation"] == pytest.approx(poses["Player"]["rotation"], abs=1e-4), name

    # Stop and play the saved level again. The prior win must leave no state behind.
    idle, events = play([{"frames": 900}])
    assert "PlayerDamaged:Player" not in events
    assert idle["variables"]["Player.health"] == 100
    assert idle["variables"]["EncounterStarted"] == 0
    loss, events = play([{"frames": 1, "x": 1}, {"frames": 899}])
    assert loss["variables"]["EncounterStarted"] == 1
    assert events.count("PlayerDamaged:Player") == 10
    assert events.index("PlayerDefeated:Player") < events.index("PlayerRespawned:Player")
    assert loss["variables"]["Player.deaths"] == 1
    assert loss["variables"]["Player.health"] == 100 and loss["variables"]["Player.alive"] == 1
    assert loss["variables"]["Player.pickups_collected"] == loss["variables"]["Player.objective_complete"] == 0
    assert sum(e["name"].startswith("TrailBeacon") for e in loss["entities"]) == 5
    assert "ObjectiveCompleted:Player" not in events

    duel, events = play([
        {"frames": 18, "x": 1, "y": 1, "sprint": True}, {"frames": 1, "interact": True},
        {"frames": 100}, {"frames": 1, "attack": True}, {"frames": 45},
        {"frames": 1, "attack": True}, {"frames": 45}, {"frames": 1, "attack": True}, {"frames": 200},
    ])
    assert "ItemEquipped:Player:training_sword" in events
    assert events.count("SwordHit:TrainingEnemy") == 3
    assert events.index("EnemyDefeated:TrainingEnemy") < events.index("EnemyRespawned:TrainingEnemy")
    assert duel["variables"]["Player.score"] == 100
    assert duel["variables"]["TrainingEnemy.health"] == 100
    assert duel["variables"]["Player.objective_complete"] == 0


def test_spatial_game_round_trip_replay_and_undo(tmp_path):
    """Use the same publication receipt and saved-state observer as the prompt path."""
    from pathlib import Path
    from tech_connector.services.spatial_game_service import garden_operation
    from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal

    try:
        _resolve_player_executable(None)
    except FileNotFoundError as exc:
        pytest.skip(str(exc))

    design = {
        "title": "Switch Test", "objective": "Power the lift.", "width": 12, "length": 10,
        "spawn": [-2, 0], "speed": 4, "duration": 3, "on_timeout": "lose", "restart": "R",
        "target_score": 4, "on_target": "win",
        "objects": [
            {"name": "Power", "shape": "cylinder", "color": "cyan", "at": [0, 0],
             "radius": 0.6, "activation": "interact", "effect": "score", "points": 4},
            {"name": "Alarm", "shape": "cube", "color": "purple", "at": [2, 0],
             "radius": 0.5, "activation": "touch", "effect": "lose", "points": 0},
        ],
    }
    with pytest.raises(ValueError, match="bypass the score"):
        garden_operation(tmp_path, "editor.create_spatial_game", design={**design, "on_timeout": "win"})
    created = garden_operation(tmp_path, "editor.create_spatial_game", design=design)
    level = created["level_asset_id"]
    saved = garden_operation(tmp_path, "editor.inspect_spatial_game", level_asset_id=level)
    assert saved["design"] == design
    assert created["undo_token"]
    with pytest.raises(FileExistsError):
        garden_operation(tmp_path, "editor.create_spatial_game", design=design)

    def play(segments):
        result = garden_operation(tmp_path, "editor.inspect_level_runtime_replay",
                                  level_asset_id=level, segments=segments, trace_events=True)
        assert result["state"]["replay"]["complete"] and not result["events_truncated"]
        return result["state"]["variables"], result["events"]

    state, events = play([{"frames": 60, "x": 1}])
    assert "GameLost" in events and "Activated:Alarm" in events and state["game.score"] == 0
    state, events = play([{"frames": 60, "x": 1}, {"frames": 1, "restart": True},
                          {"frames": 30, "x": 1}, {"frames": 2, "interact": True}])
    assert events.count("Scored:Power") == 1 and "GameWon" in events
    assert state["game.score"] == 4 and state["game.round"] == 2 and state["game.status"] == 1
    state, events = play([{"frames": 180}])
    assert "TimeExpired" in events and "GameLost" in events and state["game.score"] == 0

    db = AssetDatabase(tmp_path / ".tech_connector/assets.sqlite3")
    journal = NativeEditorUndoJournal(tmp_path, db)
    journal.undo(created["undo_token"])
    assert not db.asset(level) and not Path(saved["path"]).exists()
    assert not [p for p in (tmp_path / "Assets").rglob("*") if p.is_file()]
