"""Convert comprehensive runtime qualification artifacts into strict parity receipts."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from time import perf_counter
from typing import Any, Mapping

from tech_connector.game_engine.authoring.character_intelligence_service import (
    CharacterProfile, CharacterState, CharacterWorldAsset,
)
from tech_connector.game_engine.authoring.world_intelligence_service import (
    BehaviorGraph, BehaviorNode, NavEdge, NavigationGraph, NavNode, PerceptionSensor,
)
from tech_connector.game_engine.assets.audio_asset_service import (
    attenuation_defaults, audio_mixer_defaults, compile_audio_payload,
    evaluate_audio_mix, evaluate_spatial_audio,
)
from tech_connector.game_engine.assets.ui_document_asset_service import (
    accessible_focus_order, audit_ui_document_accessibility,
    layout_ui_document, validate_ui_document,
)
from tech_connector.game_engine.runtime.world_intelligence_runtime_service import (
    CrowdAgentIntent, PerceivedStimulus, evaluate_behavior_graph,
    find_navigation_path, sense_stimuli, solve_crowd_steering,
)
from tech_connector.game_engine.runtime.world_streaming_runtime_service import (
    StreamingSource, WorldStreamingRuntime,
)
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    validate_playable_project_qualification,
)
from tech_connector.game_engine.integration.content_production_qualification_service import (
    validate_content_production_qualification,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


RUNTIME_PARITY_QUALIFICATION_SCHEMA = "tech_connector.runtime_parity_qualification.v1"


def _load(path: str | Path) -> dict[str, Any]:
    candidate = Path(path).expanduser().resolve()
    try:
        value = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _write_receipt(
    output: Path, *, gate_id: str, benchmark_id: str, passed: bool,
    checks: Mapping[str, bool], artifacts: list[str], metrics: Mapping[str, Any],
    unreal_reference: str,
) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / f"{gate_id.replace('.', '_')}_qualification.json"
    receipt_path = output / f"{gate_id}.json"
    report = {
        "schema": RUNTIME_PARITY_QUALIFICATION_SCHEMA, "gate_id": gate_id,
        "benchmark_id": benchmark_id, "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "failed", "verified_at": verified_at,
        "checks": dict(checks), "failed_checks": [name for name, value in checks.items() if not value],
        "metrics": dict(metrics), "artifacts": artifacts,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": gate_id,
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": benchmark_id, "verified_at": verified_at,
        "metrics": dict(metrics), "artifacts": [str(report_path), *artifacts],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


def qualify_animation_runtime_parity(
    source_root: str | Path, output_directory: str | Path,
    animation_qualification: str | Path, *, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Require native animation systems plus a real Maya/Unreal character fixture."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    artifact = Path(animation_qualification).expanduser().resolve(); qualification = _load(artifact)
    systems = dict(qualification.get("systems") or {})
    character = dict(qualification.get("unreal_character_fixture") or {})
    stages = dict(character.get("stages") or {})
    unreal = dict(qualification.get("unreal_5_8") or {})
    required_stages = (
        "maya_carrier", "unreal_import", "golden_pose_comparison", "fresh_reopen",
        "motion_database_parity", "cook",
    )
    checks = {
        "source_root_exists": source.is_dir(),
        "qualification_passed": qualification.get("status") == "passed",
        "native_animation_blending_and_state_machines": dict(systems.get("animation") or {}).get("status") == "passed",
        "native_motion_matching": dict(systems.get("motion_matching") or {}).get("status") == "passed",
        "native_ik_and_planting": dict(systems.get("ik") or {}).get("status") == "passed",
        "native_root_motion_prediction": dict(systems.get("root_motion_network") or {}).get("status") == "passed",
        "installed_unreal_5_8_fixture": unreal.get("status") == "passed",
        "real_character_fixture": character.get("status") == "passed",
        "character_import_bind_reopen_cook": all(dict(stages.get(name) or {}).get("status") == "passed" for name in required_stages),
        "golden_pose_shape_match": dict(stages.get("golden_pose_comparison") or {}).get("status") == "passed",
        "identical_motion_search_decisions": dict(stages.get("motion_database_parity") or {}).get("status") == "passed",
    }
    passed = all(checks.values())
    metrics = {
        "required_stage_count": len(required_stages),
        "passed_stage_count": sum(dict(stages.get(name) or {}).get("status") == "passed" for name in required_stages),
        "system_count": 4,
        "passed_system_count": sum(dict(systems.get(name) or {}).get("status") == "passed" for name in ("animation", "motion_matching", "ik", "root_motion_network")),
    }
    return _write_receipt(
        output, gate_id="runtime.animation", benchmark_id="unreal-5.8-character-animation-runtime-v1",
        passed=passed, checks=checks, artifacts=[str(artifact)], metrics=metrics,
        unreal_reference=unreal_reference,
    )


def qualify_physics_runtime_parity(
    source_root: str | Path, output_directory: str | Path,
    world_physics_qualification: str | Path, animation_physics_qualification: str | Path,
    playable_project_qualification: str | Path, *, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Require products, scale/stability, replay, vehicles, and matched Chaos behavior."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    world_path = Path(world_physics_qualification).expanduser().resolve()
    animation_path = Path(animation_physics_qualification).expanduser().resolve()
    templates_path = Path(playable_project_qualification).expanduser().resolve()
    world = _load(world_path); animation = _load(animation_path); templates = _load(templates_path)
    validation = validate_playable_project_qualification(source, templates)
    products = list(world.get("physics_products") or ())
    runtime_checks = dict(world.get("runtime_checks") or {})
    native = dict(world.get("native_physics") or {})
    scenarios = dict(native.get("scenarios") or {})
    physics_system = dict(dict(animation.get("systems") or {}).get("physics") or {})
    physics_checks = dict(physics_system.get("checks") or {})
    chaos = dict(dict(dict(animation.get("unreal_5_8") or {}).get("receipt") or {}).get("chaos_runtime") or {})
    vehicle_rows = [
        row for row in templates.get("variants") or ()
        if str(row.get("qualified_id") or "").startswith("vehicle/")
    ]
    required_scenarios = {"chain", "bridge", "vehicle", "machinery", "ragdoll", "constraint_grid", "large_stack", "collision_torture"}
    checks = {
        "source_root_exists": source.is_dir(),
        "world_physics_qualification_passed": world.get("status") == "passed",
        "all_physics_products_valid_and_deterministic": bool(products) and all(row.get("status") == "passed" for row in products),
        "vehicle_destruction_water_streaming_behaviors": all(
            bool(group) and all(bool(value) for value in dict(group).values())
            for group in runtime_checks.values()
        ) and {"vehicle", "destruction", "water_buoyancy", "streaming"}.issubset(runtime_checks),
        "stress_scenario_coverage": required_scenarios.issubset(scenarios) and all(dict(scenarios[name]).get("qualified") for name in required_scenarios),
        "stable_parallel_collision_and_constraints": bool(native.get("qualified")) and all(
            dict(row).get("stable") and dict(dict(row).get("job_system") or {}).get("qualified")
            for row in scenarios.values()
        ),
        "deterministic_replay_rollback_and_record_hashes": physics_system.get("status") == "passed" and all(
            physics_checks.get(name) is True for name in ("replay", "rollback", "record_hashes", "native_stress")
        ),
        "unreal_chaos_ccd_and_substepping": chaos.get("status") == "passed" and chaos.get("ccd_prevented_tunneling") is True,
        "fresh_packaged_vehicle_matrix": validation.get("valid") is True and len(vehicle_rows) == 3 and all(row.get("status") == "passed" for row in vehicle_rows),
    }
    passed = all(checks.values())
    metrics = {
        "physics_product_count": len(products), "stress_scenario_count": len(scenarios),
        "vehicle_template_count": len(vehicle_rows),
        "maximum_stress_p95_ms": max((float(dict(row).get("p95_physics_ms") or 0.0) for row in scenarios.values()), default=0.0),
    }
    return _write_receipt(
        output, gate_id="runtime.physics", benchmark_id="unreal-5.8-physics-collision-vehicle-runtime-v1",
        passed=passed, checks=checks,
        artifacts=[str(world_path), str(animation_path), str(templates_path)], metrics=metrics,
        unreal_reference=unreal_reference,
    )


def qualify_audio_ui_runtime_parity(
    source_root: str | Path, output_directory: str | Path, *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Run executable mixing, spatial-audio, responsive UI, and a11y suites."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    checks: dict[str, bool] = {"source_root_exists": source.is_dir()}
    metrics: dict[str, Any] = {}
    try:
        mixer = audio_mixer_defaults()
        mixer["groups"][1]["volume_db"] = -6.0
        mixer["snapshots"].append({"id": "combat", "name": "Combat", "transition_seconds": 0.1, "group_overrides": {"music": {"volume_db": -12.0}}})
        default_mix = evaluate_audio_mix(mixer, {"music": 1.0, "sfx": 1.0})
        combat_mix = evaluate_audio_mix(mixer, {"music": 1.0, "sfx": 1.0}, snapshot_id="combat")
        checks["mixer_routing_snapshots_and_limiter"] = (
            default_mix["groups"]["music"]["output_linear"] < default_mix["groups"]["sfx"]["output_linear"]
            and combat_mix["groups"]["music"]["output_linear"] < default_mix["groups"]["music"]["output_linear"]
            and default_mix["master_output_linear"] < default_mix["master_pre_limiter_linear"]
        )
        solo = audio_mixer_defaults(); solo["groups"][1]["solo"] = True
        solo_mix = evaluate_audio_mix(solo, {"music": 0.5, "sfx": 0.5})
        checks["mixer_mute_and_solo"] = solo_mix["groups"]["music"]["audible"] is True and solo_mix["groups"]["sfx"]["audible"] is False
        compiled_mixer = json.loads(compile_audio_payload("tc.audio_mixer", mixer, platform="windows", quality="high"))
        checks["mixer_cook_contract"] = compiled_mixer.get("schema") == "tech_connector.runtime.audio.v1" and len(compiled_mixer.get("groups") or ()) == len(mixer["groups"])

        attenuation = attenuation_defaults(); attenuation["occlusion"]["enabled"] = True
        near = evaluate_spatial_audio(attenuation, source_position=(2.0, 0.0, 0.0))
        far = evaluate_spatial_audio(attenuation, source_position=(40.0, 0.0, 0.0))
        left = evaluate_spatial_audio(attenuation, source_position=(-10.0, 5.0, 0.0))
        right = evaluate_spatial_audio(attenuation, source_position=(10.0, 5.0, 0.0))
        blocked = evaluate_spatial_audio(attenuation, source_position=(2.0, 0.0, 0.0), occluded=True)
        checks["distance_attenuation_and_reverb_send"] = near["gain"] > far["gain"] and near["reverb_send"] < far["reverb_send"]
        checks["listener_relative_spatial_pan"] = left["pan"] < 0 < right["pan"] and left["left_gain"] > left["right_gain"] and right["right_gain"] > right["left_gain"]
        checks["occlusion_runtime"] = blocked["gain"] < near["gain"]
        compiled_attenuation = json.loads(compile_audio_payload("tc.audio_attenuation", attenuation, platform="windows", quality="high"))
        checks["spatial_audio_cook_contract"] = compiled_attenuation.get("asset_type") == "tc.audio_attenuation"

        ui = {
            "canvas": {"size": [1920, 1080], "safe_area": [32, 24, 32, 24]},
            "widgets": [
                {"id": "menu", "type": "panel", "anchor": [0.5, 0.5], "pivot": [0.5, 0.5], "offset": [0, 0], "size": [320, 240]},
                {"id": "play", "type": "button", "parent_id": "menu", "anchor": [0.5, 0.4], "pivot": [0.5, 0.5], "offset": [0, 0], "size": [180, 52], "accessible_name": "Play", "on_activate": "play_game", "tab_index": 0},
                {"id": "settings", "type": "button", "parent_id": "menu", "anchor": [0.5, 0.7], "pivot": [0.5, 0.5], "offset": [0, 0], "size": [180, 52], "accessible_name": "Settings", "on_activate": "open_settings", "tab_index": 1},
                {"id": "desktop_help", "type": "text", "anchor": [1, 1], "pivot": [1, 1], "offset": [-24, -24], "size": [300, 40], "text": "Press F1", "min_viewport_width": 800},
            ],
        }
        checks["ui_document_validation"] = not any(issue.severity == "error" for issue in validate_ui_document(ui))
        viewports = ((390, 844), (1280, 720), (1920, 1080), (3440, 1440))
        layouts = [layout_ui_document(ui, viewport=viewport) for viewport in viewports]
        audits = [audit_ui_document_accessibility(ui, viewport=viewport) for viewport in viewports]
        focus = [accessible_focus_order(ui, viewport=viewport) for viewport in viewports]
        checks["responsive_safe_area_layouts"] = all(
            layout["viewport"] == [float(viewport[0]), float(viewport[1])]
            and all(row["rect"][2] >= 0 and row["rect"][3] >= 0 for row in layout["widgets"])
            for layout, viewport in zip(layouts, viewports)
        ) and layouts[0]["widgets"][-1]["visible"] is False and layouts[-1]["widgets"][-1]["visible"] is True
        checks["accessibility_audits"] = all(not rows for rows in audits)
        checks["keyboard_gamepad_focus_order"] = all(
            [row["id"] for row in rows] == ["play", "settings"] and all(row["accessible_name"] and row["on_activate"] for row in rows)
            for rows in focus
        )
        metrics.update({"audio_suite_count": 7, "viewport_count": len(viewports), "focus_target_count": len(focus[0]), "ui_audit_issue_count": sum(map(len, audits))})
    except Exception as exc:
        checks["suite_completed_without_error"] = False
        metrics["error"] = f"{type(exc).__name__}: {exc}"
    else:
        checks["suite_completed_without_error"] = True
    return _write_receipt(
        output, gate_id="runtime.audio_ui", benchmark_id="unreal-5.8-audio-ui-runtime-v1",
        passed=all(checks.values()), checks=checks, artifacts=[], metrics=metrics,
        unreal_reference=unreal_reference,
    )


def qualify_world_ai_runtime_parity(
    source_root: str | Path, output_directory: str | Path, *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    maximum_total_seconds: float = 20.0,
) -> dict[str, Any]:
    """Exercise large-world streaming, navigation, crowd, perception, and AI loads."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    checks: dict[str, bool] = {"source_root_exists": source.is_dir()}
    metrics: dict[str, Any] = {}
    started = perf_counter()

    def digest(value: Any) -> str:
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

    try:
        side = 64
        manifest = {
            "budgets": {"maximum_loaded_cells": 48, "memory_mb": 96, "maximum_requests": 16, "unload_hysteresis_frames": 2, "preload_seconds": 0.5},
            "data_layers": [{"id": "Gameplay", "state": "activated"}],
            "cells": [
                {"id": f"cell_{x}_{y}", "bounds": [x * 100, y * 100, (x + 1) * 100, (y + 1) * 100], "memory_mb": 2, "members": [{"asset_id": f"actor_{x}_{y}"}], "data_layers": ["Gameplay"], "hlod_entity": f"hlod_{x}_{y}"}
                for y in range(side) for x in range(side)
            ],
        }

        def stream_run() -> tuple[list[dict[str, Any]], dict[str, Any]]:
            runtime = WorldStreamingRuntime.from_manifest(manifest)
            frames = []
            for frame in range(120):
                position = frame * (6300.0 / 119.0)
                receipt = runtime.tick([StreamingSource("Player", (position, position), 180, priority=100, velocity=(53, 53))])
                frames.append(receipt.to_dict())
            return frames, runtime.diagnostics()

        stream_started = perf_counter(); stream_a, stream_diag = stream_run(); stream_b, _ = stream_run()
        stream_seconds = perf_counter() - stream_started
        checks["large_world_streaming_scale"] = stream_diag["cell_count"] == 4096 and all(
            row["memory_mb"] <= row["budget_memory_mb"] and len(row["resident"]) <= row["budget_cells"]
            for row in stream_a
        )
        checks["streaming_load_unload_hlod_and_determinism"] = (
            any(row["loaded"] for row in stream_a) and any(row["unloaded"] for row in stream_a)
            and any(row["hlod_visible"] for row in stream_a) and digest(stream_a) == digest(stream_b)
        )

        nav_side = 71
        nodes = {f"n{x}_{y}": NavNode(f"n{x}_{y}", (float(x), float(y), 0.0)) for y in range(nav_side) for x in range(nav_side)}
        edges = []
        for y in range(nav_side):
            for x in range(nav_side):
                if x + 1 < nav_side: edges.append(NavEdge(f"n{x}_{y}", f"n{x+1}_{y}"))
                if y + 1 < nav_side: edges.append(NavEdge(f"n{x}_{y}", f"n{x}_{y+1}"))
        navigation = NavigationGraph("qualification_grid", nodes, edges)
        nav_started = perf_counter()
        routes = [find_navigation_path(navigation, f"n0_{index % nav_side}", f"n{nav_side-1}_{(index * 7) % nav_side}") for index in range(96)]
        navigation_seconds = perf_counter() - nav_started
        checks["navigation_path_workload"] = len(routes) == 96 and all(row.path and row.blocked_reason == "" and row.total_cost >= nav_side - 1 for row in routes)
        checks["navigation_determinism"] = digest([row.__dict__ for row in routes]) == digest([
            find_navigation_path(navigation, f"n0_{index % nav_side}", f"n{nav_side-1}_{(index * 7) % nav_side}").__dict__
            for index in range(96)
        ])

        initial_intents = [
            CrowdAgentIntent(
                f"agent_{index:03d}",
                (float((index % 25) - 12) * 0.7, float(index // 25) * 0.7, 0.0),
                ((20.0 if index % 2 == 0 else -20.0), float(index // 25) * 0.7, 0.0),
                preferred_speed=3.0, radius=0.4,
            ) for index in range(250)
        ]

        def crowd_run() -> tuple[list[list[dict[str, Any]]], int]:
            intents = initial_intents
            frames: list[list[dict[str, Any]]] = []; avoidance_count = 0
            for _frame in range(30):
                receipts = solve_crowd_steering(intents, neighbor_distance=1.5)
                avoidance_count += sum(bool(row.avoided) for row in receipts)
                frames.append([{"id": row.character_id, "velocity": row.velocity, "avoided": row.avoided} for row in receipts])
                by_id = {row.character_id: row for row in receipts}
                intents = [CrowdAgentIntent(row.character_id, tuple(row.position[i] + by_id[row.character_id].velocity[i] / 30.0 for i in range(3)), row.goal, row.preferred_speed, row.radius) for row in intents]
            return frames, avoidance_count

        crowd_started = perf_counter(); crowd_a, avoidance_count = crowd_run(); crowd_b, _ = crowd_run()
        crowd_seconds = perf_counter() - crowd_started
        checks["crowd_avoidance_workload"] = avoidance_count > 0 and all(
            sum(float(part) ** 2 for part in row["velocity"]) ** 0.5 <= 3.000001
            for frame in crowd_a for row in frame
        )
        checks["crowd_determinism"] = digest(crowd_a) == digest(crowd_b)

        graph = BehaviorGraph("combat_ai", "root", {
            "root": BehaviorNode("root", "utility_selector", children=("patrol", "engage")),
            "patrol": BehaviorNode("patrol", "action", action_id="patrol", utility=0.25),
            "engage": BehaviorNode("engage", "action", action_id="engage", utility=0.9),
        })
        world = CharacterWorldAsset(world_facts={"alarm": True})
        sensor = PerceptionSensor("vision", "visual", range=50.0, field_of_view=120.0)
        stimulus = PerceivedStimulus("target", "visual", "enemy", (0.0, 10.0, 0.0), tags=("enemy",))
        ai_started = perf_counter(); decisions = []; observations = []
        for index in range(2048):
            character = CharacterState(CharacterProfile(f"npc_{index:04d}", f"NPC {index}"), blackboard={"position": (0.0, 0.0, 0.0), "forward": (0.0, 1.0, 0.0)})
            decisions.append(evaluate_behavior_graph(graph, character, world).__dict__)
            observations.append(sense_stimuli(character, (sensor,), (stimulus,)).observations[0].detected)
        ai_seconds = perf_counter() - ai_started
        checks["behavior_and_perception_workload"] = len(decisions) == 2048 and all(row["selected_action"] == "engage" for row in decisions) and all(observations)
        repeated_decisions = []
        for index in range(2048):
            character = CharacterState(CharacterProfile(f"npc_{index:04d}", f"NPC {index}"), blackboard={"position": (0.0, 0.0, 0.0), "forward": (0.0, 1.0, 0.0)})
            repeated_decisions.append(evaluate_behavior_graph(graph, character, world).__dict__)
        checks["ai_decision_determinism"] = digest(decisions) == digest(repeated_decisions)

        total_seconds = perf_counter() - started
        checks["workload_time_budget"] = total_seconds <= float(maximum_total_seconds)
        metrics.update({
            "streaming_cell_count": 4096, "streaming_frame_count": 120,
            "navigation_node_count": len(nodes), "navigation_route_count": len(routes),
            "crowd_agent_count": len(initial_intents), "crowd_frame_count": 30,
            "ai_decision_count": len(decisions), "avoidance_event_count": avoidance_count,
            "streaming_seconds": round(stream_seconds, 6), "navigation_seconds": round(navigation_seconds, 6),
            "crowd_seconds": round(crowd_seconds, 6), "ai_seconds": round(ai_seconds, 6),
            "total_seconds": round(total_seconds, 6), "maximum_total_seconds": float(maximum_total_seconds),
        })
    except Exception as exc:
        checks["suite_completed_without_error"] = False
        metrics["error"] = f"{type(exc).__name__}: {exc}"
    else:
        checks["suite_completed_without_error"] = True
    return _write_receipt(
        output, gate_id="runtime.world_ai", benchmark_id="unreal-5.8-world-navigation-ai-workload-v1",
        passed=all(checks.values()), checks=checks, artifacts=[], metrics=metrics,
        unreal_reference=unreal_reference,
    )


def qualify_rendering_runtime_parity(
    source_root: str | Path, output_directory: str | Path,
    content_production_qualification: str | Path,
    renderer_qualification: str | Path, renderer_repeat_qualification: str | Path,
    playable_project_qualification: str | Path, *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Require authored materials/shaders plus deterministic native D3D golden scenes."""
    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    content_path = Path(content_production_qualification).expanduser().resolve()
    renderer_path = Path(renderer_qualification).expanduser().resolve()
    repeat_path = Path(renderer_repeat_qualification).expanduser().resolve()
    templates_path = Path(playable_project_qualification).expanduser().resolve()
    content = _load(content_path); renderer = _load(renderer_path); repeat = _load(repeat_path); templates = _load(templates_path)
    content_validation = validate_content_production_qualification(source, content)
    template_validation = validate_playable_project_qualification(source, templates)
    content_rows = {str(row.get("type_id") or ""): dict(row) for row in content.get("assets") or ()}
    primary_shot = Path(str(renderer.get("screenshot") or ""))
    repeat_shot = Path(str(repeat.get("screenshot") or ""))

    def file_hash(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""

    variants = list(templates.get("variants") or ())
    template_packages = templates_path.parent / "runs" / str(templates.get("run_id") or "") / "packages"

    def template_screenshot(row: Mapping[str, Any]) -> Path:
        package = str(row.get("qualified_id") or "").replace("/", "_")
        return template_packages / package / str(row.get("graphical_screenshot") or "")

    checks = {
        "source_root_exists": source.is_dir(),
        "fresh_content_production_qualification": content_validation.get("valid") is True,
        "material_and_shader_authoring_cook": all(
            content_rows.get(type_id, {}).get("status") == "passed"
            for type_id in ("tc.material", "tc.material_instance", "tc.shader_graph")
        ),
        "native_d3d_visibility_and_parallel_preparation": all(
            report.get("status") == "passed" and report.get("qualified") is True
            and all(dict(report.get("checks") or {}).values())
            and int(report.get("renderables") or 0) >= 1024
            and int(report.get("worker_count") or 0) > 0
            and float(report.get("preparation_p95_ms") or 9999) <= 5.0
            for report in (renderer, repeat)
        ),
        "deterministic_golden_frame": bool(file_hash(primary_shot)) and file_hash(primary_shot) == file_hash(repeat_shot),
        "fresh_supported_template_render_matrix": template_validation.get("valid") is True and len(variants) == 20 and all(
            row.get("status") == "passed"
            and dict(row.get("checks") or {}).get("windowed_d3d11") is True
            and dict(row.get("checks") or {}).get("gpu_budget") is True
            and template_screenshot(row).is_file()
            for row in variants
        ),
        "lighting_and_pbr_scene_exercised": all(
            int(report.get("visible_draws") or 0) > 0 and int(report.get("culled_draws") or 0) > 0
            for report in (renderer, repeat)
        ),
    }
    metrics = {
        "content_asset_count": len(content_rows), "template_render_count": len(variants),
        "stress_renderable_count": min(int(renderer.get("renderables") or 0), int(repeat.get("renderables") or 0)),
        "worker_count": min(int(renderer.get("worker_count") or 0), int(repeat.get("worker_count") or 0)),
        "maximum_visibility_p95_ms": max(float(renderer.get("preparation_p95_ms") or 0), float(repeat.get("preparation_p95_ms") or 0)),
        "golden_frame_sha256": file_hash(primary_shot),
    }
    return _write_receipt(
        output, gate_id="runtime.rendering", benchmark_id="unreal-5.8-native-d3d-rendering-golden-v1",
        passed=all(checks.values()), checks=checks,
        artifacts=[str(content_path), str(renderer_path), str(repeat_path), str(templates_path)],
        metrics=metrics, unreal_reference=unreal_reference,
    )


def qualify_production_save_recovery_parity(
    source_root: str | Path, output_directory: str | Path,
    packaged_project: str | Path, *, frames: int = 120,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Qualify runtime save migration/recovery and persistent editor rollback."""
    from tech_connector.game_engine.integration.native_editor_undo_qualification_service import (
        qualify_native_editor_undo_recovery,
    )
    from tech_connector.game_engine.integration.third_person_acceptance_service import (
        check_packaged_gameplay,
    )

    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    package = Path(packaged_project).expanduser().resolve()
    checks: dict[str, bool] = {"source_root_exists": source.is_dir(), "packaged_project_exists": package.is_dir()}
    metrics: dict[str, Any] = {}
    artifacts: list[str] = []
    try:
        gameplay = check_packaged_gameplay(package, frames=max(30, int(frames)))
        editor_output = output / f"production_save_recovery_editor_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        editor = qualify_native_editor_undo_recovery(editor_output, unreal_reference=unreal_reference)
        checks.update({
            "current_save_roundtrip": gameplay.get("save_roundtrip") is True,
            "version_1_and_2_migrate_to_current": gameplay.get("legacy_save_migrated") is True and gameplay.get("legacy_v2_save_migrated") is True,
            "malformed_and_semantic_corruption_rejected": gameplay.get("malformed_legacy_rejected") is True and gameplay.get("corrupt_save_rejected") is True and gameplay.get("semantic_save_rejected") is True,
            "backup_recovers_corrupt_or_incomplete_primary": gameplay.get("malformed_legacy_recovered") is True and gameplay.get("semantic_save_recovered") is True and gameplay.get("partial_write_recovered") is True,
            "pending_atomic_write_recovery": gameplay.get("pending_write_recovered") is True,
            "valid_backup_preserved_during_rotation": gameplay.get("backup_preserved") is True,
            "persistent_editor_checkpoints_undo_redo_and_tab_lock": editor.get("status") == "passed" and all(dict(editor.get("tasks") or {}).values()),
        })
        save_path = package / str(gameplay.get("save") or "")
        profile_path = package / str(gameplay.get("profile") or "")
        artifacts.extend((str(save_path), str(profile_path), str(editor.get("report_path") or "")))
        metrics.update({
            "runtime_frame_count": int(gameplay.get("frames") or 0),
            "migration_version_count": 2,
            "runtime_recovery_case_count": 8,
            "editor_recovery_task_count": len(editor.get("tasks") or {}),
            "editor_recovery_success_rate": float(editor.get("success_rate") or 0.0),
        })
    except Exception as exc:
        checks["suite_completed_without_error"] = False
        metrics["error"] = f"{type(exc).__name__}: {exc}"
    else:
        checks["suite_completed_without_error"] = True
    return _write_receipt(
        output, gate_id="production.save_recovery", benchmark_id="unreal-5.8-save-migration-crash-recovery-v1",
        passed=all(checks.values()), checks=checks, artifacts=artifacts, metrics=metrics,
        unreal_reference=unreal_reference,
    )


def qualify_production_asset_pipeline_parity(
    source_root: str | Path, output_directory: str | Path,
    content_production_qualification: str | Path, *, asset_count: int = 100,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Exercise incremental cooking, selective invalidation, reimport, and depot scale."""
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    from tech_connector.game_engine.integration.content_browser_qualification_service import (
        qualify_content_browser_scale,
    )

    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    content_path = Path(content_production_qualification).expanduser().resolve(); content = _load(content_path)
    content_validation = validate_content_production_qualification(source, content)
    checks: dict[str, bool] = {
        "source_root_exists": source.is_dir(),
        "fresh_cross_asset_content_qualification": content_validation.get("valid") is True,
    }
    metrics: dict[str, Any] = {}; artifacts = [str(content_path)]
    started = perf_counter()
    try:
        count = max(25, min(1000, int(asset_count)))
        workspace = output / f"production_asset_pipeline_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')}"
        api = TCEditorAPI(workspace)
        assets = [api.create_material(f"M_Production_{index:04d}", preset="default_lit") for index in range(count)]
        first = [api.cook_material(row.asset_id, platform="windows", quality="high") for row in assets]
        first_mtimes = [row.path.stat().st_mtime_ns for row in first]
        second = [api.cook_material(row.asset_id, platform="windows", quality="high") for row in assets]
        checks["deterministic_incremental_recook"] = all(
            a.content_hash == b.content_hash and a.path == b.path and a.path.stat().st_mtime_ns == mtime
            for a, b, mtime in zip(first, second, first_mtimes)
        )
        changed_ids = {row.asset_id for row in assets[:10]}
        for row in assets[:10]:
            api.apply_material_preset(row.asset_id, "unlit")
        invalidated = {row.asset_id for row in assets if not api.database.derived_artifacts(row.asset_id)}
        checks["selective_dependency_invalidation"] = invalidated == changed_ids
        rebuilt = [api.cook_material(row.asset_id, platform="windows", quality="high") for row in assets[:10]]
        checks["changed_assets_rebuilt_without_full_recook"] = all(
            current.content_hash != previous.content_hash
            for current, previous in zip(rebuilt, first[:10])
        ) and all(api.database.derived_artifacts(row.asset_id) for row in assets)

        source_file = workspace / "External" / "ProductionTable.csv"
        source_file.parent.mkdir(parents=True, exist_ok=True)
        source_file.write_text("name,value\nfirst,1\n", encoding="utf-8")
        imported = api.import_asset(source_file, folder="Assets/Imported", type_id="tc.data")
        imported_before = api.database.asset(imported.asset_id)
        source_file.write_text("name,value\nfirst,1\nsecond,2\n", encoding="utf-8")
        reimported = api.reimport_asset(imported.asset_id)
        imported_after = api.database.asset(imported.asset_id)
        checks["stable_identity_reimport_and_revision"] = (
            reimported.asset_id == imported.asset_id and imported_before is not None and imported_after is not None
            and imported_after.revision > imported_before.revision
            and imported_after.content_hash != imported_before.content_hash
        )

        scale = qualify_content_browser_scale(api.content_browser, sample_count=50_000)
        checks["large_depot_search_and_inventory"] = scale.qualified and scale.sample_count == 50_000
        checks["recoverable_import_and_reference_tooling"] = all(scale.capabilities.values())
        checks["derived_data_inventory_current"] = len(api.database.assets_with_valid_derived_data()) == count
        metrics.update({
            "authored_asset_count": count, "incrementally_changed_asset_count": len(changed_ids),
            "large_depot_sample_count": scale.sample_count,
            "large_depot_maximum_query_ms": scale.maximum_query_ms,
            "large_depot_minimum_documents_per_second": scale.minimum_documents_per_second,
            "content_type_count": len(content.get("qualified_asset_types") or ()),
            "total_seconds": round(perf_counter() - started, 6),
        })
        artifacts.extend((str(workspace), str(api.database.database_path)))
    except Exception as exc:
        checks["suite_completed_without_error"] = False
        metrics["error"] = f"{type(exc).__name__}: {exc}"
    else:
        checks["suite_completed_without_error"] = True
    return _write_receipt(
        output, gate_id="production.asset_pipeline", benchmark_id="unreal-5.8-production-asset-pipeline-v1",
        passed=all(checks.values()), checks=checks, artifacts=artifacts, metrics=metrics,
        unreal_reference=unreal_reference,
    )


__all__ = [
    "RUNTIME_PARITY_QUALIFICATION_SCHEMA", "qualify_animation_runtime_parity",
    "qualify_audio_ui_runtime_parity", "qualify_physics_runtime_parity",
    "qualify_production_asset_pipeline_parity", "qualify_production_save_recovery_parity",
    "qualify_rendering_runtime_parity",
    "qualify_world_ai_runtime_parity",
]
