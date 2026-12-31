"""Executable task-parity qualification for every packaged starter template."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
from time import time_ns
from typing import Any, Mapping

from tech_connector.game_engine.authoring.game_template_service import available_game_templates
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    load_playable_project_qualification,
    validate_playable_project_qualification,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    prune_stale_qualification_runs,
)


SCHEMA = "tech_connector.template_task_parity_qualification.v1"

# These are user-visible gameplay tasks, not descriptive feature labels.  A row
# passes only when the packaged player receives the actions, executes the graph
# operations, and produces a state delta from an otherwise identical no-input run.
TASK_CONTRACTS: dict[str, dict[str, tuple[str, ...]]] = {
    "blank/none": {"actions": (), "operations": ()},
    "playable_sandbox/standard": {"actions": ("move_right", "jump"), "operations": ("character.move", "character.jump")},
    "third_person/none": {"actions": ("move_right", "jump"), "operations": ("character.move", "character.jump")},
    "third_person/combat": {"actions": ("move_right", "primary_action", "target_lock", "dodge"), "operations": ("character.move", "combat.melee_sweep", "combat.target_lock", "combat.dodge", "ai.react_to_damage")},
    "third_person/platforming": {"actions": ("move_right", "jump", "dash"), "operations": ("character.move", "character.jump", "character.dash", "character.wall_jump")},
    "third_person/side_scroller": {"actions": ("move_right", "jump", "drop_through", "interact"), "operations": ("character.move", "character.jump", "platform.drop_through", "gameplay.interact_nearby")},
    "first_person/none": {"actions": ("move_right", "jump"), "operations": ("character.move", "character.jump")},
    "first_person/arena_shooter": {"actions": ("move_right", "primary_action", "reload"), "operations": ("character.move", "combat.fire_penetrating_hitscan", "combat.weapon_state", "ai.react_to_damage")},
    "first_person/survival_horror": {"actions": ("move_right", "flashlight", "interact"), "operations": ("character.move", "light.toggle", "interaction.automatic_doors", "survival.stamina")},
    "side_scroller/platformer": {"actions": ("move_right", "jump", "dash", "drop_through", "interact"), "operations": ("character.move", "character.jump", "character.dash", "character.wall_jump", "platform.drop_through", "gameplay.collect_pickups")},
    "fighting/versus": {
        "actions": (
            "move_right", "primary_action", "guard", "throw",
            "player2_move_right", "player2_jump", "player2_attack",
            "player2_guard", "player2_throw",
        ),
        "operations": ("fighting.versus", "camera.frame_pair", "character.move"),
    },
    "top_down/none": {"actions": ("move_right", "primary_action"), "operations": ("navigation.click_move", "camera.follow")},
    "top_down/strategy": {"actions": ("primary_action", "secondary_action", "control_group_1", "control_group_assign", "mouse_wheel"), "operations": ("strategy.select_units", "strategy.control_groups", "strategy.command_move", "strategy.camera_zoom")},
    "top_down/twin_stick": {"actions": ("move_right", "primary_action"), "operations": ("character.move", "character.aim", "combat.fire_projectile")},
    "pixel_platformer/8bit": {"actions": ("move_right", "jump", "dash", "drop_through"), "operations": ("character.move", "character.jump", "character.dash", "character.wall_jump", "platform.drop_through")},
    "vehicle/none": {"actions": ("move_forward", "move_right", "handbrake", "headlights", "reset_vehicle"), "operations": ("vehicle.drive", "vehicle.suspension")},
    "vehicle/time_trial": {"actions": ("move_forward", "move_right", "handbrake", "headlights", "reset_vehicle"), "operations": ("vehicle.drive", "vehicle.suspension", "race.time_trial")},
    "vehicle/offroad": {"actions": ("move_forward", "move_right", "handbrake", "headlights", "reset_vehicle"), "operations": ("vehicle.drive", "vehicle.suspension")},
    "virtual_reality/standard": {"actions": ("teleport", "grab"), "operations": ("xr.teleport", "xr.grab")},
    "handheld_ar/standard": {"actions": ("place_object", "reset_ar_session"), "operations": ("ar.place", "ar.reset_session")},
}


def _run(package: Path, snapshot: Path, *, frames: int, scripted: bool, timeout: float) -> dict[str, Any]:
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    profile = snapshot.with_suffix(".jsonl")
    snapshot.unlink(missing_ok=True); profile.unlink(missing_ok=True)
    command = [
        str(executable), "--scene", str(scene), "--renderer", "d3d11", "--require-renderer",
        "--benchmark-unsynced", "--trace-graph", "--frames", str(max(80, int(frames))),
        "--log", str(profile), "--debug-snapshot", str(snapshot),
    ]
    if scripted:
        command.append("--scripted-template-tasks")
    completed = subprocess.run(
        command, cwd=package, capture_output=True, text=True,
        timeout=max(1.0, float(timeout)), check=False,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    state: dict[str, Any] = {}
    if snapshot.is_file():
        try:
            loaded = json.loads(snapshot.read_text(encoding="utf-8"))
            if isinstance(loaded, dict): state = loaded
        except (OSError, json.JSONDecodeError):
            pass
    actions = {
        line.split(" action=", 1)[1].split(" ", 1)[0]
        for line in completed.stdout.splitlines() if line.startswith("TC_TEMPLATE_TASK_INPUT action=")
    }
    return {
        "returncode": completed.returncode, "actions": sorted(actions), "state": state,
        "stdout_tail": completed.stdout[-4000:], "stderr_tail": completed.stderr[-4000:],
        "snapshot": str(snapshot), "profile": str(profile),
    }


def _entity_positions(state: Mapping[str, Any]) -> dict[str, tuple[float, ...]]:
    positions: dict[str, tuple[float, ...]] = {}
    for index, row in enumerate(state.get("entities") or ()):
        if not isinstance(row, Mapping): continue
        name = f"{row.get('name', '')}#{index}"
        try: positions[name] = tuple(float(value) for value in row.get("position") or ())
        except (TypeError, ValueError): continue
    return positions


def _state_changed(baseline: Mapping[str, Any], scripted: Mapping[str, Any]) -> bool:
    base_variables = dict(baseline.get("variables") or {})
    task_variables = dict(scripted.get("variables") or {})
    if base_variables.keys() != task_variables.keys(): return True
    for name, value in base_variables.items():
        try:
            if not math.isclose(float(value), float(task_variables[name]), rel_tol=1e-7, abs_tol=1e-6): return True
        except (TypeError, ValueError):
            if value != task_variables[name]: return True
    base_positions = _entity_positions(baseline); task_positions = _entity_positions(scripted)
    if base_positions.keys() != task_positions.keys(): return True
    return any(
        len(position) != len(task_positions[name]) or any(
            not math.isclose(left, right, rel_tol=1e-7, abs_tol=1e-5)
            for left, right in zip(position, task_positions[name])
        )
        for name, position in base_positions.items()
    )


_RIG_OPERATIONS = {"vehicle.drive", "vehicle.suspension"}


def _vehicle_rig_evidence(package: Path, output: Path, state: Mapping[str, Any]) -> dict[str, Any]:
    """Verify work delegated to native wheel physics, without synthesizing graph traces."""
    from tech_connector.game_engine.authoring.playable_level_service import encode_replay_inputs, run_native_replay
    from tech_connector.game_engine.integration.vehicle_motion_review import review_vehicle_motion
    from tech_connector.game_engine.runtime.player_record_values import _decode
    from tech_connector.game_engine.runtime.player_vehicle_records import prepare_vehicle_rigs
    from tech_connector.game_engine.runtime.tc_player_build_service import _runtime_graphs
    from tech_connector.game_engine.scene.federated_scene_service import load_federated_scene

    manifest = package / "Content" / "main.tcruntime"
    rigs: list[str] = []
    operations: dict[str, list[str]] = {}
    with manifest.open(encoding="utf-8") as stream:
        for line in stream:
            fields = line.rstrip("\r\n").split("\t")
            if fields[0] == "VEHICLERIG":
                rigs.append(_decode(fields[1]))
            if len(fields) >= 13 and fields[:2] == ["GRAPH", "tick"] and fields[3] in _RIG_OPERATIONS:
                operations.setdefault(_decode(fields[6]), []).append(fields[3])
    if not rigs:
        return {}  # Unrigged vehicles must have normal graph execution counts.
    if len(rigs) != 1 or sorted(operations.get(rigs[0], ())) != sorted(_RIG_OPERATIONS):
        raise ValueError("Expected one physical chassis with both vehicle tick bindings.")
    chassis = rigs[0]
    build = json.loads((package / "TC_PLAYER_BUILD.json").read_text(encoding="utf-8"))
    scene = Path(build["source_scene"]).resolve(strict=True)
    scene.relative_to((package.parents[1] / "workspaces" / package.name).resolve())
    document, _ = load_federated_scene(scene)
    world = document.metadata["runtime_world"]
    prepare_vehicle_rigs(scene, world, world["entities"], _runtime_graphs(document.metadata, world))
    definition, = (actor["vehicle_rig"] for actor in world["entities"] if actor["name"] == chassis)

    # The windowed input sequence resets the vehicle before its final snapshot.
    # Capture a second, deterministic take of the same packaged player and scene.
    segments = [
        {"frames": 18}, {"frames": 30, "y": 1.0, "headlights": True},
        {"frames": 18, "x": 0.35, "y": 1.0}, {"frames": 12, "handbrake": True},
        {"frames": 4, "reset_vehicle": True},
    ]
    lines, ticks = encode_replay_inputs(segments)
    trace = output / "vehicle.jsonl"
    replay = run_native_replay(
        package / "TCPlayer.exe", manifest, output, lines, ticks, trace_events=True,
        level_asset_id="", qualification=True, vehicle_trace=trace,
    )
    with trace.open(encoding="utf-8") as stream:
        frames = [json.loads(line) for line in stream]
    if [row["frame"] for row in frames] != list(range(1, ticks + 1)):
        raise ValueError("Missing or out-of-order vehicle telemetry.")
    review = review_vehicle_motion(
        definition, frames, require_motion=True, require_steering=True, require_meshes=True,
    )
    windows = []
    offset = 0
    for segment in segments:
        end = offset + segment["frames"]
        windows.append([wheel for frame in frames[offset:end] for wheel in frame["wheels"]])
        offset = end
    idle, driving, turning, braking, reset = windows
    checks = {
        "windowed_rig_active": state["variables"].get(f"{chassis}.physical_vehicle") == 1,
        "matching_chassis": all(row["chassis"] == chassis for row in frames),
        "wheel_motion_and_geometry": review["verified"],
        "drive_force": all(abs(w["drive_force"]) < 1e-6 for w in idle)
        and any(w["grounded"] and w["drive_force"] > 0 for w in driving),
        "steering": any(abs(w["steering_angle"]) > 1e-6 for w in turning),
        "suspension_load": any(
            w["grounded"] and w["suspension_force"] > 0 and w["compression"] > 0 for w in driving
        ),
        "handbrake": any(abs(w["brake_force"]) > 1e-6 for w in braking),
        "headlights": f"VehicleHeadlights:{chassis}" in replay["events"],
        "reset": f"VehicleReset:{chassis}" in replay["events"]
        and all(abs(w["angular_velocity"]) < 1e-6 for w in reset[-len(definition["wheels"]):]),
    }
    return {"verified": all(checks.values()), "checks": checks, "review": review,
            "trace": str(trace), "segments": segments, "chassis": chassis}


def _operations_executed(
    required: set[str], counts: Mapping[str, int], rig: Mapping[str, Any],
) -> bool:
    # A rig handles the drive controls before the graph trace and replaces
    # the legacy suspension op with per-wheel substeps. Other ops still need traces.
    if rig:
        if rig.get("verified") is not True:
            return False
        required = required - _RIG_OPERATIONS
    return all(counts.get(name, 0) > 0 for name in required)


def qualify_template_task_parity(
    source_root: str | Path, output_directory: str | Path,
    playable_project_qualification: str | Path, *, frames: int = 100,
    timeout_per_run: float = 90.0, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Run matched user tasks through all packaged template variants."""
    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    receipt_path = Path(playable_project_qualification).expanduser().resolve()
    playable = load_playable_project_qualification(receipt_path)
    validation = validate_playable_project_qualification(source, playable)
    expected_ids = {str(row["qualified_id"]) for row in available_game_templates()}
    if set(TASK_CONTRACTS) != expected_ids:
        missing = sorted(expected_ids - set(TASK_CONTRACTS)); extra = sorted(set(TASK_CONTRACTS) - expected_ids)
        raise RuntimeError(f"Template task contracts do not match catalog; missing={missing}, extra={extra}")
    run_id = f"run-{time_ns()}"; runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_id,))
    run_root = runs_root / run_id; run_root.mkdir(parents=True)
    packages = receipt_path.parent / "runs" / str(playable.get("run_id") or "") / "packages"
    rows: list[dict[str, Any]] = []
    if validation.get("valid"):
        for qualified_id in sorted(expected_ids):
            contract = TASK_CONTRACTS[qualified_id]; package = packages / qualified_id.replace("/", "_")
            slug = qualified_id.replace("/", "_"); row_root = run_root / slug; row_root.mkdir(parents=True)
            baseline = _run(package, row_root / "baseline.json", frames=frames, scripted=False, timeout=timeout_per_run)
            scripted = _run(package, row_root / "scripted.json", frames=frames, scripted=True, timeout=timeout_per_run)
            operations = {str(key): int(value) for key, value in dict(scripted["state"].get("operation_counts") or {}).items()}
            required_actions = set(contract["actions"]); required_operations = set(contract["operations"])
            rig: dict[str, Any] = {}
            if _RIG_OPERATIONS.issubset(required_operations):
                try:
                    rig = _vehicle_rig_evidence(package, row_root, scripted["state"])
                except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError, subprocess.TimeoutExpired) as exc:
                    rig = {"verified": False, "error": str(exc)}
            checks = {
                "package_exists": (package / "TCPlayer.exe").is_file() and (package / "Content" / "main.tcruntime").is_file(),
                "baseline_completed": baseline["returncode"] == 0 and bool(baseline["state"]),
                "scripted_completed": scripted["returncode"] == 0 and bool(scripted["state"]),
                "required_actions_dispatched": required_actions.issubset(scripted["actions"]),
                "required_operations_executed": _operations_executed(required_operations, operations, rig),
                "observable_state_changed": qualified_id == "blank/none" or _state_changed(baseline["state"], scripted["state"]),
                "clean_diagnostics": not baseline["stderr_tail"].strip() and not scripted["stderr_tail"].strip(),
            }
            if qualified_id == "fighting/versus":
                baseline_variables = dict(baseline["state"].get("variables") or {})
                scripted_variables = dict(scripted["state"].get("variables") or {})
                checks["second_local_player_joined_independently"] = (
                    float(baseline_variables.get("Fighting.local_player_2") or 0.0) == 0.0
                    and float(scripted_variables.get("Fighting.local_player_2") or 0.0) == 1.0
                )
            rows.append({
                "qualified_id": qualified_id, "status": "passed" if all(checks.values()) else "failed",
                "checks": checks, "required_actions": sorted(required_actions),
                "dispatched_actions": scripted["actions"], "required_operations": sorted(required_operations),
                **({"vehicle_rig_evidence": rig} if rig else {}),
                "operation_counts": operations, "baseline": baseline, "scripted": scripted,
            })
    checks = {
        "source_matched_playable_matrix": bool(validation.get("valid")),
        "complete_contract_coverage": set(TASK_CONTRACTS) == expected_ids,
        "all_template_tasks_passed": len(rows) == len(expected_ids) and all(row["status"] == "passed" for row in rows),
    }
    passed = all(checks.values()); verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "template_task_parity_qualification.json"
    receipt_output = output / "templates.task_parity.json"
    report = {
        "schema": SCHEMA, "gate_id": "templates.task_parity", "status": "passed" if passed else "failed",
        "benchmark_id": "unreal-5.8-matched-template-task-corpus-v1", "unreal_reference": str(unreal_reference),
        "verified_at": verified_at, "checks": checks, "playable_validation": validation,
        "total_templates": len(expected_ids), "passed_templates": sum(row["status"] == "passed" for row in rows),
        "rows": rows,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "templates.task_parity",
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": {"total_templates": len(expected_ids), "passed_templates": report["passed_templates"]},
        "artifacts": [str(report_path), str(receipt_path), str(run_root)],
    }
    receipt_output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_output), "receipt": receipt}


__all__ = ["SCHEMA", "TASK_CONTRACTS", "qualify_template_task_parity"]
