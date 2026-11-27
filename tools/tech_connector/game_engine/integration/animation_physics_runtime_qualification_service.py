from __future__ import annotations

"""Receipt-backed animation, motion matching, IK and physics qualification."""

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from typing import Any

from tech_connector.game_engine.assets.animation_asset_service import (
    evaluate_animation_controller,
    evaluate_blend_space,
)
from tech_connector.game_engine.assets.motion_matching_service import (
    select_motion_frame,
    select_pose_search_vector,
)
from tech_connector.game_engine.runtime.tc_physics_replay_service import DeterministicPhysicsRecorder
from tech_connector.game_engine.runtime.tc_physics_stress_service import qualify_physics_stress_scenarios
from tech_connector.game_engine.runtime.tc_procedural_animation_service import (
    GroundIKSettings,
    ProceduralAnimationRuntime,
)
from tech_connector.game_engine.runtime.tc_root_motion_network_service import (
    RootMotionDelta,
    RootMotionPredictionSession,
    root_motion_packet,
)
from tech_connector.game_engine.integration.network_runtime_qualification_service import (
    qualify_networked_runtime,
)
from tech_connector.game_engine.scene.offline_scene_conversion_service import (
    find_mayapy_executable,
    find_unreal_command_executable,
)


SCHEMA = "tech_connector.animation_physics_runtime_qualification.v1"


def _discover_packaged_bridge(output: Path) -> Path:
    override = os.environ.get("TC_AISTUDIO_BRIDGE_PLUGIN", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    tools_root = Path(__file__).resolve().parents[3]
    candidates = (
        output.parent / "AIStudioBridge_UE58_qualification_v6",
        output.parent / "AIStudioBridge_UE58_qualification_v5",
        output.parent / "AIStudioBridge_UE58_qualification_v4",
        output.parent / "AIStudioBridge_UE58_qualification_v3",
        output.parent / "AIStudioBridge_UE58_qualification_v2",
        output.parent / "AIStudioBridge_UE58_qualification",
        tools_root / "plugins" / "AIStudioBridge",
        Path(sys.executable).resolve().parent / "Plugins" / "AIStudioBridge",
        Path.home() / "Documents" / "ChatGPT" / "TechConnect" / "AIStudioBridge_UE58_qualification_v6",
        Path.home() / "Documents" / "ChatGPT" / "TechConnect" / "AIStudioBridge_UE58_qualification_v5",
        Path.home() / "Documents" / "ChatGPT" / "TechConnect" / "AIStudioBridge_UE58_qualification_v4",
        Path.home() / "Documents" / "ChatGPT" / "TechConnect" / "AIStudioBridge_UE58_qualification_v3",
        Path.home() / "Documents" / "ChatGPT" / "TechConnect" / "AIStudioBridge_UE58_qualification_v2",
        Path.home() / "Documents" / "ChatGPT" / "TechConnect" / "AIStudioBridge_UE58_qualification",
    )
    return next((candidate for candidate in candidates if (
        (candidate / "AIStudioBridge.uplugin").is_file()
        and (candidate / "Binaries" / "Win64").is_dir()
    )), candidates[0])


def animation_physics_qualification_environment(output_dir: str | Path) -> dict[str, Any]:
    """Describe optional local dependencies before the user starts a long run."""

    output = Path(output_dir).expanduser().resolve()
    tools_root = Path(__file__).resolve().parents[3]
    source = tools_root.parent / "ArtSource" / "Exports" / "Animation" / "Gameplay" / "TesBoi.fbx"
    bridge = _discover_packaged_bridge(output)
    return {
        "mayapy": str(find_mayapy_executable() or ""),
        "unreal": str(find_unreal_command_executable() or ""),
        "character_fixture": str(source) if source.is_file() else "",
        "unreal_adapter": str(bridge) if (
            (bridge / "AIStudioBridge.uplugin").is_file()
            and (bridge / "Binaries" / "Win64").is_dir()
        ) else "",
    }


def _qualify_cook_output(cook: dict[str, Any], cooked_root: Path) -> dict[str, Any]:
    """Recognize loose-package and UE5 package-store cook products."""

    files = sorted(path for path in cooked_root.rglob("*") if path.is_file()) if cooked_root.is_dir() else []
    loose_packages = [path for path in files if path.suffix.lower() in {".uasset", ".umap"}]
    package_store_products = [
        path for path in files
        if path.suffix.lower() in {".ucas", ".utoc", ".pak", ".ucookmeta"}
        or path.name.lower() in {"assetregistry.bin", "developmentassetregistry.bin", "validationcookartifact.json"}
    ]
    log_text = ""
    log_path = Path(str(cook.get("log", "")))
    if log_path.is_file():
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
    matches = re.findall(r"Packages Cooked:\s*(\d+)", log_text, flags=re.IGNORECASE)
    cooked_package_count = int(matches[-1]) if matches else len(loose_packages)
    completed = bool(re.search(r"LogCook:\s*Display:\s*Done!", log_text, flags=re.IGNORECASE))
    cook.update({
        "cooked_package_count": cooked_package_count,
        "loose_package_count": len(loose_packages),
        "package_store_product_count": len(package_store_products),
        "cook_output_file_count": len(files),
        "cook_completion_marker": completed,
    })
    if cook.get("status") == "passed" and not (
        loose_packages or package_store_products or (completed and cooked_package_count > 0)
    ):
        cook["status"] = "failed"
        cook["error"] = "Cook exited successfully but produced no package, package-store, or completion evidence."
    return cook


def _timed_samples(operation, count: int) -> tuple[list[Any], dict[str, float]]:
    values, samples = [], []
    for _ in range(max(1, int(count))):
        started = time.perf_counter(); values.append(operation())
        samples.append((time.perf_counter() - started) * 1000.0)
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered) - 1, int(math.ceil(len(ordered) * 0.95)) - 1)]
    return values, {
        "median_ms": round(statistics.median(ordered), 6),
        "p95_ms": round(p95, 6),
        "worst_ms": round(max(ordered), 6),
        "samples": len(ordered),
    }


def _animation_check() -> dict[str, Any]:
    blend = {
        "dimensions": 2,
        "samples": [
            {"id": "idle", "position": [0.0, 0.0]},
            {"id": "forward", "position": [0.0, 1.0]},
            {"id": "right", "position": [1.0, 0.0]},
            {"id": "back", "position": [0.0, -1.0]},
            {"id": "left", "position": [-1.0, 0.0]},
        ],
    }
    center = evaluate_blend_space(blend, x=0.0, y=0.0)
    diagonal = evaluate_blend_space(blend, x=0.5, y=0.5)
    outside = evaluate_blend_space(blend, x=3.0, y=3.0)
    controller = {
        "parameters": {"speed": {"type": "float", "default": 0.0}, "jump": {"type": "trigger", "default": False}},
        "layers": [{
            "id": "base",
            "state_machine": {
                "entry_state": "idle",
                "states": [{"id": "idle", "motion": "idle"}, {"id": "move", "motion": "locomotion"}, {"id": "jump", "motion": "jump"}],
                "transitions": [
                    {"id": "move", "from": "idle", "to": "move", "duration": 0.18, "conditions": [{"parameter": "speed", "operator": ">", "value": 0.1}]},
                    {"id": "jump", "from": "any", "to": "jump", "duration": 0.08, "conditions": [{"parameter": "jump", "operator": "triggered"}]},
                ],
            },
        }],
    }
    move = evaluate_animation_controller(controller, parameter_values={"speed": 2.0})
    jump = evaluate_animation_controller(controller, parameter_values={"jump": True}, current_state="move")
    checks = {
        "center_exact": center == {"idle": 1.0},
        "diagonal_normalized": abs(sum(diagonal.values()) - 1.0) < 1e-9 and set(diagonal) == {"forward", "right"},
        "outside_convex_hull": abs(sum(outside.values()) - 1.0) < 1e-9,
        "state_transition": move["current_state"] == "move" and move["blend_seconds"] == 0.18,
        "any_state_trigger": jump["current_state"] == "jump" and jump["consumed_triggers"] == ["jump"],
    }
    _, timing = _timed_samples(lambda: evaluate_blend_space(blend, x=0.37, y=0.52), 500)
    checks["evaluation_p95_under_1ms"] = timing["p95_ms"] < 1.0
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks, "timing": timing,
            "samples": {"center": center, "diagonal": diagonal, "outside": outside}, "transitions": {"move": move, "jump": jump}}


def _motion_library() -> dict[str, Any]:
    roles = ("idle", "walk", "run", "walk_back", "strafe_left", "strafe_right", "jump_start", "jump_air", "jump_land")
    clips = {}
    for role in roles:
        frames = 90
        clips[role] = {
            "frames": frames,
            "fps": 30,
            "loop": not role.startswith("jump"),
            "pose_features": [
                {
                    "frame": frame,
                    "pelvis_height": 1.0 + 0.03 * math.sin(frame / 7.0),
                    "joints": {
                        "l_hand": (-0.4, 1.2, frame / frames), "r_hand": (0.4, 1.2, -frame / frames),
                        "l_ankle": (-0.15, 0.1, frame / frames), "r_ankle": (0.15, 0.1, -frame / frames),
                    },
                }
                for frame in range(frames)
            ],
        }
    return {"clips": clips}


def _motion_matching_check() -> dict[str, Any]:
    library = _motion_library()
    queries = (
        ((0.0, 0.0), "idle"), ((0.0, 2.2), "walk"), ((0.0, 5.5), "run"),
        ((0.0, -2.0), "walk_back"), ((-3.5, 0.0), "strafe_left"), ((3.5, 0.0), "strafe_right"),
    )
    decisions = [select_motion_frame(library, stance="stand", desired_velocity=velocity) for velocity, _ in queries]
    jump = [select_motion_frame(library, stance="stand", desired_velocity=(0.0, 0.0), jump_phase=phase) for phase in ("start", "air", "land")]
    continuity = select_motion_frame(library, stance="stand", desired_velocity=(0.0, 2.2), current_clip="walk", current_frame=88, elapsed_seconds=0.1)
    checks = {
        "trajectory_roles": all(decision.clip_id == expected for decision, (_, expected) in zip(decisions, queries)),
        "jump_phase_constraints": [row.clip_id for row in jump] == ["jump_start", "jump_air", "jump_land"],
        "continuity_wrap": continuity.clip_id == "walk" and continuity.frame == 1,
        "finite_costs": all(math.isfinite(row.cost) for row in [*decisions, *jump, continuity]),
    }
    velocity_index = 0
    def search():
        nonlocal velocity_index
        velocity = queries[velocity_index % len(queries)][0]; velocity_index += 1
        return select_motion_frame(library, stance="stand", desired_velocity=velocity, current_clip="walk", current_frame=20, elapsed_seconds=1 / 60)
    _, timing = _timed_samples(search, 240)
    checks["search_p95_under_10ms"] = timing["p95_ms"] < 10.0
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks, "timing": timing,
            "decisions": [row.__dict__ for row in decisions], "continuity": continuity.__dict__}


def _ik_check() -> dict[str, Any]:
    runtime = ProceduralAnimationRuntime()
    settings = {
        "left": GroundIKSettings("left_hip", "left_knee", "left_foot", pole_vector=(-1.0, 0.8, 1.0)),
        "right": GroundIKSettings("right_hip", "right_knee", "right_foot", pole_vector=(1.0, 0.8, 1.0)),
    }
    base = {
        "left_hip": (-0.18, 1.7, 0.0), "left_knee": (-0.18, 0.9, 0.08), "left_foot": (-0.18, 0.12, 0.0),
        "right_hip": (0.18, 1.7, 0.0), "right_knee": (0.18, 0.9, -0.08), "right_foot": (0.18, 0.12, 0.0),
    }
    def ground(origin, _direction, _distance, _mask):
        height = 0.08 * math.sin(origin[0] * 2.0)
        return {"hit": True, "point": (origin[0], height, origin[2]), "normal": (-0.16 * math.cos(origin[0] * 2.0), 1.0, 0.0), "collider": "terrain"}
    frames, timings = [], []
    for frame in range(180):
        offset = frame / 90.0
        bones = {name: (value[0] + offset, value[1], value[2]) for name, value in base.items()}
        started = time.perf_counter()
        result = runtime.step_ground_ik(settings, bones, ground, delta_time=1 / 60, character_speed=1.2,
                                        foot_contacts={"left": frame % 40 < 20, "right": frame % 40 >= 20})
        timings.append((time.perf_counter() - started) * 1000.0); frames.append(result)
    zero = ProceduralAnimationRuntime().step_ground_ik(settings, base, lambda *_: (_ for _ in ()).throw(AssertionError()), delta_time=1 / 60, weight=0)
    ordered = sorted(timings); p95 = ordered[min(len(ordered) - 1, int(math.ceil(len(ordered) * 0.95)) - 1)]
    checks = {
        "two_limbs": all(len(frame.limbs) == 2 for frame in frames),
        "finite": all(math.isfinite(value) for frame in frames for limb in frame.limbs.values() for value in (*limb.joint_position, *limb.end_position)),
        "terrain_contact": all(limb.collider == "terrain" for frame in frames for limb in frame.limbs.values()),
        "planting": any(limb.planted for frame in frames for limb in frame.limbs.values()),
        "zero_weight_exact": zero.limbs["left"].end_position == base["left_foot"] and zero.pelvis_offset == 0.0,
        "solve_p95_under_1ms": p95 < 1.0,
    }
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks,
            "timing": {"median_ms": round(statistics.median(ordered), 6), "p95_ms": round(p95, 6), "worst_ms": round(max(ordered), 6), "samples": len(ordered)}}


def _physics_check(output: Path, include_native_player: bool) -> dict[str, Any]:
    recorder = DeterministicPhysicsRecorder(capacity=16)
    for frame in range(10):
        recorder.record(frame, {"position": [frame * 0.1, 0.0, 0.0], "velocity": [0.1, 0.0, 0.0]}, [{"force": frame}])
    replay = recorder.replay(5, lambda state, inputs: {**state, "position": [state["position"][0] + 0.1, 0.0, 0.0]})
    checks = {
        "record_hashes": recorder.verify() == [],
        "rollback": recorder.rollback(3)["position"][0] == 0.30000000000000004,
        "replay": replay["position"][0] > recorder.rollback(5)["position"][0],
    }
    stress = {"qualified": None, "status": "not_run"}
    if include_native_player:
        stress = qualify_physics_stress_scenarios(count=128, frames=45, warmup_frames=5,
                                                  target_frame_ms=16.6667, maximum_joint_position_error=5.0,
                                                  working_directory=output / "physics")
        checks["native_stress"] = bool(stress.get("qualified"))
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks, "stress": stress}


def _network_root_motion_check() -> dict[str, Any]:
    server = RootMotionPredictionSession(history_frames=300)
    client = RootMotionPredictionSession(history_frames=300)
    for frame in range(1, 181):
        delta = RootMotionDelta((0.0, 0.0, 0.08 + 0.01 * math.sin(frame / 9.0)), 0.35)
        server.advance(delta)
        client.advance(RootMotionDelta((0.0, 0.0, 0.24), 2.0) if frame == 60 else delta)
    correction = client.apply_authoritative(root_motion_packet(server.states[60]))
    stale = client.apply_authoritative(root_motion_packet(server.states[60]))
    _, timing = _timed_samples(
        lambda: root_motion_packet(server.state), 500,
    )
    checks = {
        "authoritative_correction": correction["accepted"] and correction["corrected"],
        "prediction_replay": client.state == server.state,
        "stale_rejected": not stale["accepted"] and stale["reason"] == "stale",
        "packet_p95_under_1ms": timing["p95_ms"] < 1.0,
    }
    adverse = qualify_networked_runtime(frames=180)
    checks["adverse_network_qualification"] = bool(adverse["qualified"])
    return {"status": "passed" if all(checks.values()) else "failed", "checks": checks,
            "timing": timing, "correction": correction, "adverse_network": adverse}


def _write_unreal_project(path: Path, *, include_bridge: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "FileVersion": 3, "EngineAssociation": "5.8", "Category": "Tech Connector Qualification",
        "Description": "Disposable animation, IK, motion matching and physics API probe.",
        "Plugins": [
            {"Name": "PythonScriptPlugin", "Enabled": True}, {"Name": "EditorScriptingUtilities", "Enabled": True},
            {"Name": "IKRig", "Enabled": True}, {"Name": "PoseSearch", "Enabled": True}, {"Name": "ControlRig", "Enabled": True},
        ] + ([{"Name": "AIStudioBridge", "Enabled": True}] if include_bridge else []),
    }, indent=2) + "\n", encoding="utf-8")


def _unreal_check(output: Path, timeout: float) -> dict[str, Any]:
    executable = find_unreal_command_executable()
    if executable is None:
        return {"status": "not_run", "reason": "UnrealEditor-Cmd is not installed."}
    project = output / f"UnrealAnimationPhysics_{int(time.time() * 1000)}" / "TCAnimationPhysics.uproject"
    packaged_bridge = _discover_packaged_bridge(output)
    bridge_ready = (packaged_bridge / "AIStudioBridge.uplugin").is_file() and (packaged_bridge / "Binaries" / "Win64").is_dir()
    if bridge_ready:
        shutil.copytree(packaged_bridge, project.parent / "Plugins" / "AIStudioBridge", dirs_exist_ok=True)
    _write_unreal_project(project, include_bridge=bridge_ready)
    report = output / "unreal_animation_physics_api.json"; log = output / "unreal_animation_physics_api.log"
    report.unlink(missing_ok=True)
    env = dict(os.environ); env["TC_ANIM_PHYS_UNREAL_REPORT"] = str(report)
    started = time.perf_counter()
    command = [
        str(executable), str(project),
        f"-ExecutePythonScript={Path(__file__).with_name('unreal_animation_physics_api_worker.py')}",
        "-unattended", "-nop4", "-nosplash", "-nullrhi", "-nosound",
        "-ddc=InstalledNoZenLocalFallback", f"-LocalDataCachePath={output / 'unreal_cache' / 'DDC'}",
        f"-ZenDataPath={output / 'unreal_cache' / 'Zen'}",
    ]
    try:
        completed = subprocess.run(command, cwd=str(project.parent), env=env, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, text=True, errors="replace", timeout=max(30.0, timeout),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log.write_text(completed.stdout or "", encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        log.write_text(exc.stdout if isinstance(exc.stdout, str) else "", encoding="utf-8", errors="replace")
        return {"status": "failed", "error": f"Unreal probe exceeded {timeout:g} seconds.", "log": str(log)}
    if not report.is_file():
        return {"status": "failed", "exit_code": completed.returncode, "error": "Unreal did not write the API receipt.", "log": str(log)}
    receipt = json.loads(report.read_text(encoding="utf-8"))
    status = receipt.get("status") if completed.returncode == 0 else "failed"
    return {"status": status, "exit_code": completed.returncode,
            "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3), "log": str(log), "receipt": receipt}


def _run_process(command: list[str], *, cwd: Path, env: dict[str, str], timeout: float, log: Path) -> dict[str, Any]:
    started = time.perf_counter()
    process = subprocess.Popen(
        command, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        output, _ = process.communicate(timeout=max(30.0, timeout))
        output = output or ""; log.write_text(output, encoding="utf-8", errors="replace")
        return {"status": "passed" if process.returncode == 0 else "failed", "exit_code": process.returncode,
                "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3), "log": str(log), "log_tail": output[-3000:]}
    except subprocess.TimeoutExpired as exc:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            process.kill()
        remainder, _ = process.communicate(timeout=10)
        output = (exc.stdout if isinstance(exc.stdout, str) else "") + (remainder or "")
        log.write_text(output, encoding="utf-8", errors="replace")
        return {"status": "failed", "error": f"Process exceeded {timeout:g} seconds.", "log": str(log), "log_tail": output[-3000:]}


def _read_receipt(process: dict[str, Any], path: Path) -> dict[str, Any]:
    if process.get("status") != "passed" or not path.is_file():
        return process | ({"status": "failed", "error": "Expected receipt was not written."} if not path.is_file() else {})
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return process | {"status": "failed", "error": f"Invalid receipt: {exc}"}
    receipt_status = receipt.get("status")
    passed = receipt_status == "passed" if receipt_status is not None else process.get("status") == "passed"
    return process | {"status": "passed" if passed else "failed", "receipt": receipt}


def _pairwise_pose_distances(positions: dict[str, Any], bones: list[str]) -> list[float]:
    distances: list[float] = []
    for first_index, first_name in enumerate(bones):
        first = positions.get(first_name)
        if not isinstance(first, list) or len(first) < 3:
            continue
        for second_name in bones[first_index + 1:]:
            second = positions.get(second_name)
            if not isinstance(second, list) or len(second) < 3:
                continue
            distances.append(math.sqrt(sum(
                (float(first[axis]) - float(second[axis])) ** 2 for axis in range(3)
            )))
    return distances


def _golden_pose_comparison(maya_receipt: dict[str, Any], unreal_receipt: dict[str, Any]) -> dict[str, Any]:
    animation = dict(maya_receipt.get("animation") or {})
    maya_samples = list(animation.get("golden_pose_samples") or ())
    unreal_samples = list(unreal_receipt.get("golden_pose_samples") or ())
    requested = [str(name) for name in animation.get("golden_bones") or () if str(name)]
    if not maya_samples or len(maya_samples) != len(unreal_samples):
        return {"status": "failed", "error": "Golden pose sample counts do not match.",
                "maya_sample_count": len(maya_samples), "unreal_sample_count": len(unreal_samples)}
    shared = [name for name in requested if all(
        name in dict(sample.get("positions") or {}) for sample in maya_samples
    ) and all(name in dict(sample.get("positions") or {}) for sample in unreal_samples)]
    if len(shared) < 8:
        return {"status": "failed", "error": "Fewer than eight golden bones survived import.", "shared_bones": shared}
    rows = []
    for maya_sample, unreal_sample in zip(maya_samples, unreal_samples):
        maya_distances = _pairwise_pose_distances(dict(maya_sample.get("positions") or {}), shared)
        unreal_distances = _pairwise_pose_distances(dict(unreal_sample.get("positions") or {}), shared)
        if not maya_distances or len(maya_distances) != len(unreal_distances):
            return {"status": "failed", "error": "Golden pose distance vectors do not match."}
        maya_scale = max(statistics.median(maya_distances), 1.0e-8)
        unreal_scale = max(statistics.median(unreal_distances), 1.0e-8)
        errors = [abs(maya / maya_scale - unreal / unreal_scale)
                  for maya, unreal in zip(maya_distances, unreal_distances)]
        rows.append({
            "normalized_time": float(maya_sample.get("normalized_time", 0.0) or 0.0),
            "normalized_rmse": math.sqrt(sum(error * error for error in errors) / len(errors)),
            "normalized_max_error": max(errors), "pair_count": len(errors),
            "maya_scale": maya_scale, "unreal_scale": unreal_scale,
        })
    worst_rmse = max(row["normalized_rmse"] for row in rows)
    return {
        "status": "passed" if worst_rmse <= 0.035 else "failed",
        "shared_bone_count": len(shared), "shared_bones": shared,
        "sample_count": len(rows), "samples": rows,
        "maximum_normalized_rmse": worst_rmse, "rmse_limit": 0.035,
        "comparison": "axis-independent normalized pairwise bone distances",
    }


def _motion_database_parity(unreal_reopen_receipt: dict[str, Any]) -> dict[str, Any]:
    runtime = dict(unreal_reopen_receipt.get("pose_search_runtime") or {})
    pose_values = list(runtime.get("pose_values") or ())
    weights = list(runtime.get("weights_sqrt") or ())
    decisions = list(runtime.get("decisions") or ())
    if not runtime.get("ok") or not pose_values or not decisions:
        return {
            "status": "failed",
            "error": str(runtime.get("status") or "Unreal Pose Search runtime corpus is unavailable."),
        }
    rows = []
    for unreal_decision in decisions:
        query_index = int(unreal_decision.get("query_pose_index", -1))
        explicit_query = list(unreal_decision.get("query_values") or ())
        if explicit_query:
            query_values = explicit_query
        elif 0 <= query_index < len(pose_values):
            query_values = pose_values[query_index]
        else:
            return {"status": "failed", "error": f"Invalid Unreal query pose index: {query_index}"}
        tc_decision = select_pose_search_vector(
            pose_values,
            query_values,
            weights or None,
        )
        unreal_index = int(unreal_decision.get("selected_pose_index", -1))
        rows.append({
            "query_pose_index": query_index,
            "query_kind": str(unreal_decision.get("query_kind") or "indexed"),
            "tc_selected_pose_index": tc_decision.pose_index,
            "unreal_selected_pose_index": unreal_index,
            "identical": tc_decision.pose_index == unreal_index,
            "tc_cost": tc_decision.cost,
            "unreal_cost": float(unreal_decision.get("cost", math.inf)),
            "animation_path": str(unreal_decision.get("animation_path") or ""),
            "asset_time_seconds": float(unreal_decision.get("asset_time_seconds", -1.0)),
        })
    identical = all(row["identical"] for row in rows)
    selected_animations = sorted({row["animation_path"] for row in rows if row["animation_path"]})
    return {
        "status": "passed" if identical else "failed",
        "comparison": "TC canonical weighted feature-vector search versus UPoseSearchDatabase::Search",
        "query_count": len(rows),
        "identical_decision_count": sum(1 for row in rows if row["identical"]),
        "pose_count": len(pose_values),
        "cardinality": len(pose_values[0]) if pose_values else 0,
        "indexed_query_count": sum(1 for row in rows if row["query_kind"] == "indexed"),
        "off_index_query_count": sum(1 for row in rows if row["query_kind"] != "indexed"),
        "selected_animation_count": len(selected_animations),
        "selected_animations": selected_animations,
        "queries": rows,
    }


def _character_fixture_check(output: Path, timeout: float, source_animation_fbx: str | Path = "") -> dict[str, Any]:
    """Exercise a real Skeleton, AnimSequence, AnimBlueprint, Pose Search, IK and PhysicsAsset."""

    mayapy = find_mayapy_executable(); unreal = find_unreal_command_executable()
    tools_root = Path(__file__).resolve().parents[3]
    source = Path(source_animation_fbx).expanduser().resolve() if source_animation_fbx else (
        tools_root.parent / "ArtSource" / "Exports" / "Animation" / "Gameplay" / "TesBoi.fbx"
    )
    if mayapy is None or unreal is None or not source.is_file():
        missing = []
        if mayapy is None: missing.append("Maya mayapy")
        if unreal is None: missing.append("UnrealEditor-Cmd")
        if not source.is_file(): missing.append(f"animation fixture {source}")
        return {"status": "not_run", "reason": "Missing " + ", ".join(missing)}

    stage = output / "character_fixture"; stage.mkdir(parents=True, exist_ok=True)
    temp = stage / "temp"; temp.mkdir(exist_ok=True)
    carrier = stage / "TCAnimationCarrier_v4.fbx"; maya_receipt = stage / "maya_carrier_v4.json"
    maya_env = dict(os.environ)
    maya_env.update({
        "TC_CARRIER_SOURCE_FBX": str(source), "TC_CARRIER_OUTPUT_FBX": str(carrier),
        "TC_CARRIER_RECEIPT": str(maya_receipt), "MAYA_APP_DIR": str(stage / "maya_app"),
        "MAYA_COMMAND_PORT_FILE": str(stage / "maya_port.txt"),
        "MAYA_COMMAND_SESSION_FILE": str(stage / "maya_sessions.json"), "TEMP": str(temp), "TMP": str(temp),
    })
    if carrier.is_file() and maya_receipt.is_file():
        maya_stage = {"status": "passed", "reused": True, "receipt": json.loads(maya_receipt.read_text(encoding="utf-8"))}
    else:
        maya_process = _run_process(
            [str(mayapy), str(tools_root / "tech_connector" / "benchmarks" / "tests" / "maya_generate_animation_carrier.py")],
            cwd=tools_root, env=maya_env, timeout=timeout, log=stage / "maya_carrier.log",
        )
        maya_stage = _read_receipt(maya_process, maya_receipt)

    stages: dict[str, Any] = {"maya_carrier": maya_stage}
    if maya_stage.get("status") != "passed":
        stages["unreal_import"] = {"status": "not_run", "reason": "Maya carrier generation failed."}
        return {"status": "failed", "source_animation": str(source), "stages": stages}

    project = stage / f"UnrealCharacter_{int(time.time() * 1000)}" / "TCCharacter.uproject"
    packaged_bridge = _discover_packaged_bridge(output)
    bridge_ready = (packaged_bridge / "AIStudioBridge.uplugin").is_file() and (packaged_bridge / "Binaries" / "Win64").is_dir()
    if bridge_ready:
        shutil.copytree(packaged_bridge, project.parent / "Plugins" / "AIStudioBridge", dirs_exist_ok=True)
    _write_unreal_project(project, include_bridge=bridge_ready)
    report = stage / "unreal_character_import.json"; reopen_report = stage / "unreal_character_reopen.json"
    unreal_env = dict(os.environ)
    animation_sources = [source]
    sibling_animation = source.with_name("FakeGameplay.fbx")
    if sibling_animation.is_file() and sibling_animation != source:
        animation_sources.append(sibling_animation)
    unreal_env.update({
        "TC_CHARACTER_CARRIER_FBX": str(carrier), "TC_CHARACTER_ANIMATION_FBX": str(source),
        "TC_CHARACTER_ANIMATION_FBXS": json.dumps([str(path) for path in animation_sources]),
        "TC_CHARACTER_UNREAL_REPORT": str(report), "TC_CHARACTER_IMPORT_REPORT": str(report),
        "TC_CHARACTER_REOPEN_REPORT": str(reopen_report), "TEMP": str(temp), "TMP": str(temp),
        "TC_CHARACTER_GOLDEN_RECEIPT": str(maya_receipt),
    })
    short_cache = Path(tempfile.gettempdir()) / f"tc_ue58_anim_{os.getpid()}"
    flags = [
        "-unattended", "-nop4", "-nosplash", "-nullrhi", "-nosound", "-NoCrashDialog",
        "-stdout", "-FullStdOutLogOutput", "-ddc=InstalledNoZenLocalFallback",
        f"-LocalDataCachePath={short_cache / 'DDC'}", f"-ZenDataPath={short_cache / 'Zen'}",
    ]
    import_process = _run_process(
        [str(unreal), str(project), f"-ExecutePythonScript={Path(__file__).with_name('unreal_character_animation_fixture_worker.py')}", *flags],
        cwd=project.parent, env=unreal_env, timeout=timeout, log=stage / "unreal_character_import.log",
    )
    stages["unreal_import"] = _read_receipt(import_process, report)
    if stages["unreal_import"].get("status") != "passed":
        stages["fresh_reopen"] = {"status": "not_run", "reason": "Unreal character import failed."}
        return {"status": "failed", "source_animation": str(source), "project": str(project), "stages": stages}

    stages["golden_pose_comparison"] = _golden_pose_comparison(
        dict(maya_stage.get("receipt") or {}), dict(stages["unreal_import"].get("receipt") or {}),
    )
    if stages["golden_pose_comparison"].get("status") != "passed":
        stages["fresh_reopen"] = {"status": "not_run", "reason": "Golden pose comparison failed."}
        return {"status": "failed", "source_animation": str(source), "project": str(project), "stages": stages}

    reopen_process = _run_process(
        [str(unreal), str(project), f"-ExecutePythonScript={Path(__file__).with_name('unreal_character_animation_reopen_worker.py')}", *flags],
        cwd=project.parent, env=unreal_env, timeout=timeout, log=stage / "unreal_character_reopen.log",
    )
    stages["fresh_reopen"] = _read_receipt(reopen_process, reopen_report)
    if stages["fresh_reopen"].get("status") != "passed":
        stages["cook"] = {"status": "not_run", "reason": "Fresh-process readback failed."}
        return {"status": "failed", "source_animation": str(source), "project": str(project), "stages": stages}

    stages["motion_database_parity"] = _motion_database_parity(
        dict(stages["fresh_reopen"].get("receipt") or {})
    )
    motion_parity_report = stage / "motion_database_parity.json"
    motion_parity_report.write_text(
        json.dumps(stages["motion_database_parity"], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    stages["motion_database_parity"]["report"] = str(motion_parity_report)
    if stages["motion_database_parity"].get("status") != "passed":
        stages["cook"] = {"status": "not_run", "reason": "Motion-database runtime decisions differed."}
        return {"status": "failed", "source_animation": str(source), "project": str(project), "stages": stages}

    cook = _run_process(
        [str(unreal), str(project), "-run=Cook", "-TargetPlatform=Windows", "-CookAll", "-Unversioned", *flags],
        cwd=project.parent, env=unreal_env, timeout=timeout, log=stage / "unreal_character_cook.log",
    )
    stages["cook"] = _qualify_cook_output(cook, project.parent / "Saved" / "Cooked")
    return {
        "status": "passed" if all(row.get("status") == "passed" for row in stages.values()) else "failed",
        "source_animation": str(source), "carrier": str(carrier), "project": str(project),
        "bridge_plugin": str(packaged_bridge) if bridge_ready else "", "stages": stages,
        "boundary": "This qualifies import, dependency binding, axis-independent golden pose shape, identical TC/Unreal Pose Search decisions over a shared indexed corpus, save, fresh reopen, and cook. Packaged gameplay evaluation remains a separate gate.",
    }


def qualify_animation_physics_runtime(
    output_dir: str | Path,
    *,
    include_native_player: bool = True,
    include_unreal: bool = True,
    include_character_fixture: bool = False,
    character_animation_fbx: str | Path = "",
    unreal_timeout_seconds: float = 180.0,
) -> dict[str, Any]:
    output = Path(output_dir).expanduser().resolve(); output.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    systems = {
        "animation": _animation_check(),
        "motion_matching": _motion_matching_check(),
        "ik": _ik_check(),
        "root_motion_network": _network_root_motion_check(),
        "physics": _physics_check(output, include_native_player),
    }
    unreal = _unreal_check(output, unreal_timeout_seconds) if include_unreal else {"status": "not_run", "reason": "Disabled by caller."}
    character_fixture = (
        _character_fixture_check(output, unreal_timeout_seconds, character_animation_fbx)
        if include_character_fixture else {"status": "not_run", "reason": "Disabled by caller."}
    )
    tc_passed = all(row["status"] == "passed" for row in systems.values())
    external_passed = (not include_unreal or unreal.get("status") == "passed") and (
        not include_character_fixture or character_fixture.get("status") == "passed"
    )
    status = "passed" if tc_passed and external_passed else "partial" if tc_passed else "failed"
    receipt = {
        "schema": SCHEMA, "status": status, "verified_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3), "systems": systems,
        "unreal_5_8": unreal,
        "unreal_character_fixture": character_fixture,
        "qualification_boundary": (
            "TC systems execute behavioral and performance checks, including the native physics player when enabled. "
            "The Unreal API stage verifies the installed feature surface and dependency-free asset persistence. "
            "When enabled, the character fixture also imports, binds, reopens, and cooks skeletal animation, "
            "AnimBlueprint, Pose Search, IK, and PhysicsAsset data, compares sampled Maya/Unreal pose shape, "
            "and checks identical TC/Unreal decisions over the same Pose Search index. "
            "Production Control Rig, packaged multiplayer root motion, TC/Chaos CCD-substep comparison, "
            "and graphical gameplay capture are available through api.close_animation_physics_parity_gates."
        ),
    }
    report = output / "animation_physics_runtime_qualification.json"
    report.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return receipt | {"report": str(report)}


__all__ = ["SCHEMA", "animation_physics_qualification_environment", "qualify_animation_physics_runtime"]
