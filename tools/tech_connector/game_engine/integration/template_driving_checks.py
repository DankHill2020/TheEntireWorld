"""Headless native input rehearsals for driving and the two desktop XR fallbacks.

Each check extends the input recording. Inspect runtime state after that step,
including world-space movement and contacts rather than operation counters.
"""
from __future__ import annotations

from math import dist


def _actor(state, name):
    return next(entity for entity in state["entities"] if entity["name"] == name)


def _position(state, name):
    return _actor(state, name)["position"]


def _widget(state, key):
    return next(widget["text"] for widget in state["hud_widgets"] if widget["id"] == key)


def _parked_at_start(state):
    return (
        dist(_position(state, "PlayerVehicle"), [0, 0, 0]) < 0.12
        and abs(_actor(state, "PlayerVehicle")["rotation"][1]) < 0.1
        and abs(state["variables"]["PlayerVehicle.speed"]) < 0.01
        and "VehicleReset:PlayerVehicle" in state["events"]
    )


def _check_drive(check, *, offroad):
    # The starter rig applies tire force through the wheels.
    # Give the chassis time to yaw and then brake under power.
    check("steer_and_light", ["32 0.23 0.55 0 0 headlights"], lambda state: (
        state["variables"]["PlayerVehicle.headlights"] == 1
        and state["variables"]["PlayerVehicle.headlight_count"] == 2
        and state["variables"]["PlayerVehicle.speed"] > 1
        and _actor(state, "PlayerVehicle")["rotation"][1] > 0.3
    ))
    check("brake_under_power", ["32 0 1 0 0 handbrake"], lambda state: (
        abs(state["variables"]["PlayerVehicle.speed"]) < 0.01
        and state["variables"]["PlayerVehicle.reached_course_end"] == 0
    ))
    check("restart_handling", ["1 0 0 0 0 reset_vehicle headlights", "12 0 0 0 0"],
          lambda state: _parked_at_start(state) and state["variables"]["PlayerVehicle.headlights"] == 0)
    if offroad:
        check("climb", ["174 0 0.5 0 0"], lambda state: (
            9 < _position(state, "PlayerVehicle")[2] < 13
            and _position(state, "PlayerVehicle")[1] > 0.2
            and state["variables"]["PlayerVehicle.grounded_wheels"] >= 2
        ))
    check("finish", [f"{130 if offroad else 304} 0 0.5 0 0"], lambda state: (
        state["variables"]["PlayerVehicle.reached_course_end"] == 1
        and state["events"].count("VehicleCourseComplete:PlayerVehicle") == 1
        and _widget(state, "course_progress").endswith("1 / 1")
        and _position(state, "PlayerVehicle")[2] > _position(state, "CourseFinish")[2]
        and state["variables"]["PlayerVehicle.grounded_wheels"] >= 2
    ))
    check("reset_finish", ["1 0 0 0 0 reset_vehicle", "10 0 0 0 0"], lambda state: (
        _parked_at_start(state) and state["variables"]["PlayerVehicle.reached_course_end"] == 0
        and _widget(state, "course_progress").endswith("0 / 1")
    ))


def _check_trial(check):
    check("leave_start", ["144 0 0.45 0 0"], lambda state: (
        state["variables"]["PlayerVehicle.time_trial.checkpoint"] == 1
        and state["variables"]["PlayerVehicle.lap_count"] == 0
        and state["variables"]["PlayerVehicle.time_trial.best_time"] == 0
    ))
    check("restart_partial_lap", ["1 0 0 0 0 reset_vehicle"], lambda state: (
        _parked_at_start(state)
        and state["variables"]["PlayerVehicle.time_trial.checkpoint"] == 0
        and state["variables"]["PlayerVehicle.time_trial.lap_time"] == 0
    ))
    # Independent (steering, throttle) recordings at 60 Hz. Calibrated from
    # native position and yaw using 4.8 m lookahead and a 2.62 m wheelbase.
    # Replay fixed inputs so a change in grip, suspension or drive force remains
    # observable. Both laps start from rest and must cross the actual gates.
    # The first driver aims for 5.5 m/s and adjusts controls every 32 ticks.
    route = [
        (.12, .85), (.09, .85), (.09, .30), (.28, .07), (.20, .07),
        (-.57, .10), (-.73, .17), (-.40, .09), (-.03, .05), (.71, .12),
        (.72, .18), (.36, .07), (.03, .05), (-.08, .07), (-.05, .07),
        (0, .06), (-.55, .10), (-.56, .13), (-.24, .07), (.02, .06),
        (.28, .07), (.34, .09),
    ]
    first_time = None

    def completed_lap(state, count):
        nonlocal first_time
        best = state["variables"]["PlayerVehicle.time_trial.best_time"]
        if count == 1:
            first_time = best
        passed = [e for e in state["events"] if e.startswith("RaceCheckpoint:")]
        sequence = [f"RaceCheckpoint:{index}" for index in range(1, 7)]
        return (
            state["variables"]["PlayerVehicle.lap_count"] == count
            and state["variables"]["PlayerVehicle.time_trial.checkpoint"] == 0
            and 0 < best < state["frame"] / 60
            and (count == 1 or best < first_time)
            and passed == ["RaceCheckpoint:1"] + sequence * count
            and state["events"].count("RaceLapComplete:PlayerVehicle") == count
            and _widget(state, "lap_count").endswith(f" {count}")
            and _widget(state, "best_time").endswith(f"{best:.3f}")
            and _position(state, "PlayerVehicle")[2] > _position(state, "Checkpoint6")[2]
        )

    check("lap", [f"32 {steer} {throttle} 0 0" for steer, throttle in route],
          lambda state: completed_lap(state, 1))
    check("best_survives_restart", ["1 0 0 0 0 reset_vehicle", "10 0 0 0 0"], lambda state: (
        _parked_at_start(state) and state["variables"]["PlayerVehicle.time_trial.best_time"] == first_time
        and state["variables"]["PlayerVehicle.time_trial.checkpoint"] == 0
    ))
    # At 6.9 m/s it takes more throttle through the switchback. Steering is
    # sampled every 26 ticks instead of rescaling the first lap's turn times.
    faster = [
        (.12, .85), (.10, .85), (.07, .85), (.20, .52), (.25, .08),
        (.02, .09), (-.83, .14), (-.66, .30), (-.26, .09), (.34, .08),
        (.82, .18), (.61, .25), (.21, .08), (-.06, .07), (-.11, .08),
        (-.04, .08), (-.22, .08), (-.64, .13), (-.43, .17), (-.07, .07),
        (.16, .08), (.40, .10),
    ]
    check("improved_lap", [f"26 {steer} {throttle} 0 0" for steer, throttle in faster],
          lambda state: completed_lap(state, 2))


def _check_vr(check):
    check("reach_table", ["10 0 0 0 0", "12 0 0 0 0 teleport"], lambda state: (
        3.9 < _position(state, "XROrigin")[2] < 4.1
        and dist(_position(state, "GrabCube"), _position(state, "XROrigin")) < 2
        and state["events"].count("XRTeleport:XROrigin") == 1
    ))
    check("grab", ["6 0 0 0 0 grab"], lambda state: (
        "XRGrab:GrabCube" in state["events"]
        and dist(_position(state, "GrabCube"), [0, 1.1, 5]) < 0.12
    ))
    check("carry", ["12 0 0 0 0 grab teleport"], lambda state: (
        state["events"].count("XRTeleport:XROrigin") == 2
        and 7.9 < _position(state, "XROrigin")[2] < 8.1
        and dist(_position(state, "GrabCube"), _position(state, "PlacementGoal")) < 0.35
        and state["variables"]["GrabCube.placed_at_goal"] == 0
    ))
    check("release", ["6 0 0 0 0"], lambda state: (
        "XRRelease:GrabCube" in state["events"] and "XRPlaced:GrabCube" in state["events"]
        and state["variables"]["GrabCube.placed_at_goal"] == 1
        and _widget(state, "crate_progress").endswith("1 / 1")
        and dist(_position(state, "GrabCube"), _position(state, "PlacementGoal")) < 0.01
    ))
    check("reset_origin", ["1 0 0 0 0 reload", "10 0 0 0 0"], lambda state: (
        "XRReset:XROrigin" in state["events"]
        and state["variables"]["GrabCube.placed_at_goal"] == 0
        and dist(_position(state, "XROrigin"), [0, 0, 0]) < 0.12
        and dist(_position(state, "GrabCube"), [1.1, 1.05, 5]) < 0.01
    ))


def _check_ar(check):
    check("scan_ground", ["12 0 0 0 0"], lambda state: (
        state["variables"]["ARSession.surface_detected"] == 1
        and dist(_position(state, "PlaceableObject"), [0, 0.5, 2]) > 1
    ))
    check("place_once", ["15 0 0 0 0 place_object"], lambda state: (
        state["events"].count("ARPlace:PlaceableObject") == 1
        and state["variables"]["PlaceableObject.placed"] == 1
        and _widget(state, "ar_progress").endswith("1 / 1")
        and state["variables"]["ARSession.placements"] == 1
        and dist(_position(state, "PlaceableObject"), [0, 0.5, 2]) < 0.01
    ))
    check("reset_session", ["5 0 0 0 0 reset_ar_session"], lambda state: (
        state["events"].count("ARSessionReset:ARSession") == 1
        and state["variables"]["PlaceableObject.placed"] == 0
        and _widget(state, "ar_progress").endswith("0 / 1")
        and state["variables"]["ARSession.placements"] == 0
        and dist(_position(state, "PlaceableObject"), [-1.75, 0.5, 1]) < 0.01
    ))
    check("place_again", ["2 0 0 0 0 place_object"], lambda state: (
        state["events"].count("ARPlace:PlaceableObject") == 2
        and state["variables"]["ARSession.placements"] == 1
        and dist(_position(state, "PlaceableObject"), [0, 0.5, 2]) < 0.01
    ))


def play_special_loop(key, check):
    """Check a generated driving or desktop XR level using cumulative input segments."""
    if key in {"vehicle/none", "vehicle/offroad"}:
        _check_drive(check, offroad=key == "vehicle/offroad")
    elif key == "vehicle/time_trial":
        _check_trial(check)
    elif key == "virtual_reality/standard":
        _check_vr(check)
    elif key == "handheld_ar/standard":
        _check_ar(check)
    else:
        raise ValueError(f"Unsupported driving or XR loop {key}")
