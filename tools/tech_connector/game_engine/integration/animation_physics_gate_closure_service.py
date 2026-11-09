from __future__ import annotations

"""Receipt-backed closure for the deepest TC/Unreal animation/physics gates."""

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import socket
import subprocess
import time
from typing import Any

from tech_connector.game_engine.integration.third_person_acceptance_service import (
    check_ui_image_pixels,
    check_visual_landmarks,
)
from tech_connector.game_engine.integration.animation_physics_runtime_qualification_service import _unreal_check
from tech_connector.game_engine.runtime.tc_physics_stress_service import write_physics_stress_manifest
from tech_connector.game_engine.runtime.tc_player_build_service import validate_windowed_player


SCHEMA = "tech_connector.animation_physics_gate_closure.v1"


def qualify_packaged_root_motion_transport(
    package_directory: str | Path, *, frames: int = 240, pacing_ms: int = 5,
    scripted_ragdoll: bool = False,
) -> dict[str, Any]:
    """Run server and predicted client as separate packaged-player processes."""

    package = Path(package_directory).expanduser().resolve()
    executable = package / "TCPlayer.exe"
    scene = package / "Content" / "main.tcruntime"
    if not executable.is_file() or not scene.is_file():
        raise FileNotFoundError("Packaged root motion requires TCPlayer.exe and Content/main.tcruntime.")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = int(reservation.getsockname()[1])
    common = [
        str(executable), "--headless", "--scene", str(scene), "--frames", str(max(120, int(frames))),
        "--network-frame-pacing-ms", str(max(1, int(pacing_ms))),
    ]
    if scripted_ragdoll:
        common.append("--scripted-ragdoll")
    client = subprocess.Popen(
        [*common, "--root-motion-client-port", str(port)], cwd=package,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    time.sleep(0.05)
    server = subprocess.Popen(
        [*common, "--root-motion-server-target-port", str(port)], cwd=package,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        server_stdout, server_stderr = server.communicate(timeout=60)
        client_stdout, client_stderr = client.communicate(timeout=60)
    finally:
        for process in (server, client):
            if process.poll() is None:
                process.kill()
    server_match = re.search(r"TC_ROOT_MOTION_SERVER_OK packets=(\d+)", server_stdout)
    client_match = re.search(
        r"TC_ROOT_MOTION_CLIENT_OK packets=(\d+) corrections=(\d+) latest_frame=(\d+) worst_error=([\d.eE+-]+)",
        client_stdout,
    )
    server_packets = int(server_match.group(1)) if server_match else 0
    client_packets = int(client_match.group(1)) if client_match else 0
    corrections = int(client_match.group(2)) if client_match else 0
    latest_frame = int(client_match.group(3)) if client_match else -1
    worst_error = float(client_match.group(4)) if client_match else math.inf
    ragdoll_match = re.search(
        r"ragdoll_phase_changes=(\d+) latest_ragdoll_phase=(-?\d+)", client_stdout,
    )
    ragdoll_changes = int(ragdoll_match.group(1)) if ragdoll_match else 0
    latest_ragdoll_phase = int(ragdoll_match.group(2)) if ragdoll_match else -1
    checks = {
        "separate_packaged_processes": server.pid != client.pid,
        "clean_exit": server.returncode == 0 and client.returncode == 0,
        "authoritative_packets_sent": server_packets >= max(120, int(frames)),
        "authoritative_packets_received": client_packets >= max(120, int(frames)) * 9 // 10,
        "prediction_error_corrected": corrections > 0 and worst_error >= 2.9,
        "replayed_near_latest_frame": latest_frame >= max(120, int(frames)) * 9 // 10,
    }
    if scripted_ragdoll:
        checks.update({
            "ragdoll_phases_replicated": ragdoll_changes >= 4,
            "authoritative_recovery_completed": latest_ragdoll_phase == 0,
        })
    return {
        "status": "passed" if all(checks.values()) else "failed", "transport": "UDP/IPv4 localhost",
        "checks": checks, "server_packets": server_packets, "client_packets": client_packets,
        "corrections": corrections, "latest_frame": latest_frame, "worst_position_error": worst_error,
        "ragdoll_phase_changes": ragdoll_changes,
        "latest_ragdoll_phase": latest_ragdoll_phase,
        "server_exit": server.returncode, "client_exit": client.returncode,
        "server_stderr": server_stderr[-1000:], "client_stderr": client_stderr[-1000:],
    }


def qualify_packaged_ragdoll_transport(
    package_directory: str | Path, *, frames: int = 180, pacing_ms: int = 5,
) -> dict[str, Any]:
    """Run authoritative ragdoll phases through two packaged UDP player processes."""

    return qualify_packaged_root_motion_transport(
        package_directory, frames=max(150, int(frames)), pacing_ms=pacing_ms,
        scripted_ragdoll=True,
    )


def qualify_packaged_graphical_capture(
    package_directory: str | Path, *, frames: int = 180,
) -> dict[str, Any]:
    """Capture and inspect actual D3D11 gameplay pixels from the package."""

    package = Path(package_directory).expanduser().resolve()
    result = validate_windowed_player(package, frames=frames, timeout=120, scripted_input=True)
    screenshot = package / str(result["screenshot"])
    landmarks = check_visual_landmarks(screenshot)
    pixels = check_ui_image_pixels(screenshot)
    checks = {
        "d3d11_rendered": result.get("status") == "passed" and result.get("renderer") == "d3d11",
        "scripted_gameplay_input": bool(result.get("input_bindings_used")),
        "gameplay_event": bool(result.get("ui_activations")),
        "skinned_geometry": int(result.get("skinned_draws_min", 0)) > 0,
        "visual_landmarks": bool(landmarks.get("passed")),
        "nonblank_ui_pixels": bool(pixels.get("passed")),
        "debug_snapshot": bool(result.get("debug_snapshot_written")),
    }
    return result | {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks, "visual_landmarks": landmarks, "ui_pixels": pixels,
        "screenshot_absolute": str(screenshot),
    }


def qualify_packaged_ragdoll_capture(
    package_directory: str | Path, *, frames: int = 240,
) -> dict[str, Any]:
    """Require visible packaged ragdoll entry, recovery, get-up, and handoff evidence."""

    result = validate_windowed_player(
        package_directory, frames=frames, timeout=150, scripted_input=True,
        scripted_ragdoll=True,
    )
    package = Path(package_directory).expanduser().resolve()
    screenshot = package / str(result["screenshot"])
    events = tuple(str(value) for value in result.get("ragdoll_events") or ())
    required = (
        "RagdollRequested:", "RagdollEntered:", "RagdollRecoveryStarted:",
        "RagdollGetUpStarted:", "RagdollRecovered:",
    )
    positions = [next((index for index, event in enumerate(events) if event.startswith(prefix)), -1)
                 for prefix in required]
    checks = {
        "d3d11_rendered": result.get("status") == "passed" and result.get("renderer") == "d3d11",
        "skinned_character_visible": int(result.get("skinned_draws_min", 0)) > 0,
        "lifecycle_events_complete": all(index >= 0 for index in positions),
        "lifecycle_events_ordered": all(
            first < second for first, second in zip(positions, positions[1:])
        ),
        "graphical_frame_captured": screenshot.is_file() and screenshot.stat().st_size > 54,
        "debug_snapshot_written": bool(result.get("debug_snapshot_written")),
    }
    return result | {
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks, "ragdoll_events": list(events),
        "screenshot_absolute": str(screenshot),
    }


def _tc_projectile_world(*, ccd: bool, maximum_substeps: int) -> dict[str, Any]:
    return {
        "entities": [
            {
                "name": "Wall", "transform": {"position": [0.0, 0.0, 0.0]},
                "rigid_body": {"dynamic": False},
                "collider": {"shape": "box", "half_extents": [0.025, 3.0, 3.0]},
            },
            {
                "name": "Player", "transform": {"position": [-5.0, 0.0, 0.0]},
                "rigid_body": {
                    "dynamic": True, "mass": 1.0, "linear_damping": 0.0, "angular_damping": 0.0,
                    "continuous_collision": ccd, "velocity": [600.0, 0.0, 0.0],
                },
                "collider": {"shape": "box", "half_extents": [0.1, 0.1, 0.1]},
            },
        ],
        "simulation": {
            "fixed_timestep_seconds": 1.0 / (480.0 if maximum_substeps > 1 else 60.0),
            "maximum_substeps": maximum_substeps,
            "joint_solver_iterations": 16, "contact_solver_iterations": 6,
            "shock_propagation_factor": 0.45,
        },
    }


def qualify_tc_chaos_ccd_substepping(
    output_directory: str | Path, chaos_receipt: dict[str, Any], *, player_executable: str | Path,
) -> dict[str, Any]:
    """Run equivalent TC scenarios and compare behavioral outcomes with Chaos."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    player = Path(player_executable).expanduser().resolve()
    scenarios = (("discrete", False, 1), ("ccd", True, 1), ("substepped", True, 8))
    tc: dict[str, Any] = {}
    for name, ccd, substeps in scenarios:
        manifest = write_physics_stress_manifest(
            _tc_projectile_world(ccd=ccd, maximum_substeps=substeps), output / f"{name}.tcruntime",
        )
        log = output / f"{name}.jsonl"
        log.unlink(missing_ok=True)
        completed = subprocess.run(
            [str(player), "--headless", "--scene", str(manifest), "--frames", "24", "--log", str(log)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        rows = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.startswith("{")]
        final_x = float(rows[-1]["player_x"]) if rows else math.inf
        contacts = sum(int(row.get("collision_contacts", 0)) for row in rows)
        tc[name] = {
            "ok": completed.returncode == 0 and bool(rows) and math.isfinite(final_x),
            "final_x_meters": final_x, "crossed_wall": final_x > 0.2,
            "contact_frames": contacts, "maximum_substeps": substeps, "ccd": ccd,
        }
    chaos = {name: dict(chaos_receipt.get(name) or {}) for name, _, _ in scenarios}
    checks = {
        "both_discrete_tunnel": tc["discrete"]["crossed_wall"] and chaos["discrete"].get("crossed_wall") is True,
        "both_ccd_stop": not tc["ccd"]["crossed_wall"] and chaos["ccd"].get("crossed_wall") is False,
        "both_substepped_stop": not tc["substepped"]["crossed_wall"] and chaos["substepped"].get("crossed_wall") is False,
        "tc_ccd_contact_observed": tc["ccd"]["contact_frames"] > 0,
        "all_runs_finite": all(row["ok"] for row in tc.values()) and all(row.get("ok") for row in chaos.values()),
    }
    return {
        "status": "passed" if all(checks.values()) else "failed", "checks": checks,
        "shared_initial_conditions": {
            "projectile_start_meters": -5.0, "projectile_speed_meters_per_second": 600.0,
            "projectile_half_extent_meters": 0.1, "wall_half_thickness_meters": 0.025,
            "frames": 24, "frame_rate": 60,
        },
        "tech_connector": tc, "chaos": chaos,
    }


def write_gate_closure_receipt(
    output_directory: str | Path, *, control_rig: dict[str, Any], root_motion: dict[str, Any],
    physics: dict[str, Any], graphical_capture: dict[str, Any],
) -> dict[str, Any]:
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    gates = {
        "production_control_rig": control_rig,
        "packaged_multiplayer_root_motion": root_motion,
        "tc_chaos_ccd_substepping": physics,
        "packaged_graphical_gameplay_capture": graphical_capture,
    }
    receipt = {
        "schema": SCHEMA, "verified_at": datetime.now(timezone.utc).isoformat(),
        "status": "passed" if all(row.get("status") == "passed" for row in gates.values()) else "failed",
        "gates": gates,
    }
    path = output / "animation_physics_gate_closure.json"
    path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt | {"report": str(path)}


def close_animation_physics_parity_gates(
    output_directory: str | Path, package_directory: str | Path, *, unreal_timeout_seconds: float = 300.0,
) -> dict[str, Any]:
    """Execute all four deep gates and return one fail-honest receipt."""

    output = Path(output_directory).expanduser().resolve()
    package = Path(package_directory).expanduser().resolve()
    unreal_stage = _unreal_check(output, unreal_timeout_seconds)
    unreal_receipt = dict(unreal_stage.get("receipt") or {})
    control = dict(
        unreal_receipt.get("asset_roundtrip", {}).get("fixtures", {}).get("control_rig", {})
    )
    chaos = dict(unreal_receipt.get("chaos_runtime") or {})
    if unreal_stage.get("status") != "passed" or control.get("status") != "passed" or chaos.get("status") != "passed":
        failed = {
            "status": "failed", "unreal_stage": unreal_stage,
            "error": "Unreal Control Rig or Chaos qualification did not pass.",
        }
        return write_gate_closure_receipt(
            output, control_rig=control or failed, root_motion={"status": "not_run"},
            physics={"status": "not_run"}, graphical_capture={"status": "not_run"},
        ) | {"unreal_stage": unreal_stage}
    root_motion = qualify_packaged_root_motion_transport(package)
    graphical = qualify_packaged_graphical_capture(package)
    physics = qualify_tc_chaos_ccd_substepping(
        output / "tc_chaos_compare", chaos, player_executable=package / "TCPlayer.exe",
    )
    return write_gate_closure_receipt(
        output, control_rig=control, root_motion=root_motion,
        physics=physics, graphical_capture=graphical,
    ) | {"unreal_stage": unreal_stage}


__all__ = [
    "SCHEMA", "close_animation_physics_parity_gates",
    "qualify_packaged_graphical_capture", "qualify_packaged_ragdoll_capture",
    "qualify_packaged_ragdoll_transport",
    "qualify_packaged_root_motion_transport",
    "qualify_tc_chaos_ccd_substepping", "write_gate_closure_receipt",
]
