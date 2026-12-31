"""CPU-only qualification of the generated, suspended starter vehicles."""

from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.authoring.game_template_service import GameTemplateService, preview_template_world
from tech_connector.game_engine.integration.template_driving_checks import play_special_loop
from tech_connector.game_engine.integration.template_loop_qualification_service import _observe, _position, _samples
from tech_connector.game_engine.runtime.tc_player_build_service import _resolve_player_executable


@pytest.fixture(scope="module")
def player():
    try:
        return _resolve_player_executable(None)
    except FileNotFoundError:
        pytest.skip("Build a native Garden player for driving qualification.")


def _starter(tmp_path, variant):
    editor = open_editor_api(tmp_path)
    receipt = GameTemplateService(tmp_path, editor.database).create_project(
        project_name="Practice", template_id="vehicle", variant_id=variant,
    )
    assert receipt.ready_to_play
    return Path(receipt.validation["runtime_compile"]["runtime_manifest"])


def test_previous_road_recording_still_measures_wheel_force_response(tmp_path, player):
    """Keep the original low-input recording as a physical control, independent of the finish run."""
    manifest = _starter(tmp_path, "none")
    world = preview_template_world("vehicle", "none")
    car = next(actor for actor in world["entities"] if actor["role"] == "player_vehicle")
    rig = car["vehicle_rig"]

    def ideal_speed(ticks, throttle):
        return ticks / 60 * throttle * rig["engine_force"] / rig["mass"]

    old_start = ["16 0.22 0.3 0 0 headlights"]
    start = _observe(player, manifest, tmp_path, old_start)
    assert start["variables"]["PlayerVehicle.headlight_count"] == 2
    assert _samples(start, "PlayerVehicle")[-1][3] > 0
    assert start["variables"]["PlayerVehicle.speed"] == pytest.approx(ideal_speed(16, .3), rel=.2)

    # Long, straight 18% throttle used to request 18% of maximum speed.
    # On the wheel rig it requests 18% of available force. Resistance reduces
    # both final speed and distance below the no-loss acceleration envelope.
    old_drive = old_start + [
        "16 0 1 0 0 handbrake", "1 0 0 0 0 reset_vehicle headlights",
        "12 0 0 0 0", "340 0 0.18 0 0",
    ]
    state = _observe(player, manifest, tmp_path, old_drive)
    top = ideal_speed(340, .18)
    assert .65 * top < state["variables"]["PlayerVehicle.speed"] <= top
    distance = .5 * top * 340 / 60
    x, _, z = _position(state, "PlayerVehicle")
    assert abs(x) < .05 and .65 * distance < z <= distance
    assert state["variables"]["PlayerVehicle.grounded_wheels"] == 4
    assert not state["variables"]["PlayerVehicle.reached_course_end"]
    assert "VehicleCourseComplete:PlayerVehicle" not in state["events"]


@pytest.mark.parametrize("variant", ["none", "offroad", "time_trial"])
def test_native_vehicle_recordings_cross_the_gates_and_reset(tmp_path, player, variant):
    manifest = _starter(tmp_path, variant)
    recording, checks, times = [], [], []

    def check(label, rows, probe):
        previous = sum(int(row.split()[0]) for row in recording)
        recording.extend(rows)
        state = _observe(player, manifest, tmp_path, recording)
        assert probe(state), label
        checks.append(label)
        if label == "finish":
            assert not probe({**state, "events": []})
        if label in ("lap", "improved_lap"):
            samples = _samples(state, "PlayerVehicle")[previous:]
            times.append(state["variables"]["PlayerVehicle.time_trial.best_time"])
            # Independently check the trajectory, including the left-right switchback.
            for gate in range(1, 7):
                x, _, z = _position(state, f"Checkpoint{gate}")
                crossing = next(row for row in samples if row[2] >= z)
                assert abs(crossing[0] - x) < 3, (label, gate, crossing)
            missing = [event for event in state["events"] if event != "RaceCheckpoint:3"]
            assert not probe({**state, "events": missing})

    play_special_loop(f"vehicle/{variant}", check)
    if variant == "time_trial":
        assert checks == ["leave_start", "restart_partial_lap", "lap", "best_survives_restart", "improved_lap"]
        assert 0 < times[1] < times[0]
    else:
        climb = ["climb"] if variant == "offroad" else []
        assert checks == ["steer_and_light", "brake_under_power", "restart_handling", *climb, "finish", "reset_finish"]
