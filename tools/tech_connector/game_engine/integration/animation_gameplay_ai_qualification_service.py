"""Cross-system qualification for production animation, gameplay, and AI runtime behavior."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import statistics
import time
from typing import Any

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE, UNREAL_PARITY_EVIDENCE_SCHEMA,
    load_latest_playable_project_qualification,
)
from tech_connector.game_engine.integration.qualification_artifact_retention_service import (
    prune_stale_qualification_runs,
)


SCHEMA = "tech_connector.animation_gameplay_ai_qualification.v1"
BENCHMARK_ID = "unreal-5.8-animation-gameplay-ai-production-scenario-v1"


def qualify_animation_gameplay_ai(
    source_root: str | Path, output_directory: str | Path, *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    iterations: int = 500, maximum_p95_ms: float = 5.0,
    playable_project_receipt: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and execute one integrated combat-agent scenario with repeatable evidence."""

    source = Path(source_root).expanduser().resolve(); output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    if playable_project_receipt is None:
        playable_project_receipt = load_latest_playable_project_qualification(
            source, source / ".tech_connector" / "qualification",
        ) or None
    run_id = f"run-{time.time_ns()}"
    runs_root = output / "runs"
    prune_stale_qualification_runs(runs_root, keep_run_names=(run_id,))
    workspace = runs_root / run_id
    database = AssetDatabase(workspace / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(workspace, database=database)
    skeleton = api.create_skeleton("QualificationSkeleton", bones=[{"name": "root"}, {"name": "hand_r", "parent": "root"}])
    idle = api.create_animation_clip("QualificationIdle", skeleton_id=skeleton.asset_id, duration_seconds=1.0)
    attack = api.create_animation_clip("QualificationAttack", skeleton_id=skeleton.asset_id, duration_seconds=0.8, loop=False)
    montage = api.create_animation_production_asset("tc.animation_montage", "QualificationAttackMontage", properties={
        "skeleton_asset_id": skeleton.asset_id,
        "segments": [{"clip_asset_id": attack.asset_id, "slot": "UpperBody", "blend_in": 0.08, "blend_out": 0.12}],
        "sections": [{"name": "Attack", "start_time": 0.0, "end_time": 0.8}],
    })
    events = api.create_animation_production_asset("tc.animation_event_track", "QualificationAttackEvents", properties={
        "source_asset_id": attack.asset_id,
        "events": [{"name": "DamageWindow", "time": 0.25, "duration": 0.2}, {"name": "Recover", "time": 0.65}],
    })
    motion = api.create_animation_production_asset("tc.motion_matching_database", "QualificationMotion", properties={
        "skeleton_asset_id": skeleton.asset_id, "clip_asset_ids": [idle.asset_id, attack.asset_id],
        "state_tags": {"combat": [attack.asset_id], "idle": [idle.asset_id]},
        "pose_entries": [
            {"clip_asset_id": idle.asset_id, "time_seconds": 0.0, "features": [0.0, 0.0, 0.0]},
            {"clip_asset_id": attack.asset_id, "time_seconds": 0.2, "features": [1.0, 0.5, 1.0]},
        ],
    })
    cost = api.create_gameplay_system_asset("tc.gameplay_effect", "QualificationCost", properties={
        "duration_policy": "instant", "modifiers": [{"attribute": "Stamina", "operation": "add", "magnitude": -15, "min": 0}],
    })
    cooldown = api.create_gameplay_system_asset("tc.gameplay_effect", "QualificationCooldown", properties={
        "duration_policy": "duration", "duration": 0.75,
    })
    damage = api.create_gameplay_system_asset("tc.gameplay_effect", "QualificationDamage", properties={
        "duration_policy": "duration", "duration": 0.25,
        "modifiers": [{"attribute": "Damage", "operation": "multiply", "magnitude": 1.5}],
        "granted_tags": ["State.Attacking"],
    })
    ability = api.create_gameplay_system_asset("tc.gameplay_ability", "QualificationAttackAbility", properties={
        "activation_tags": ["AI.CombatReady"], "blocked_tags": ["State.Stunned"],
        "cost_effect_asset_id": cost.asset_id, "cooldown_effect_asset_id": cooldown.asset_id,
        "effects": [{"effect_asset_id": damage.asset_id}], "events": [{"name": "Ability.Attack"}],
    })
    perception = api.create_gameplay_system_asset("tc.ai_perception_profile", "QualificationPerception", properties={
        "senses": [{"type": "sight", "range": 30.0, "peripheral_angle": 140.0, "max_age": 1.0}],
        "affiliation": {"friendly": False, "neutral": False, "hostile": True},
    })
    query = api.create_gameplay_system_asset("tc.environment_query", "QualificationCover", properties={
        "result_mode": "best", "generators": [{"kind": "provided"}], "tests": [
            {"kind": "reachable", "filter": True, "weight": 1.0},
            {"kind": "cover", "filter": True, "weight": 2.0},
            {"kind": "distance", "filter": False, "prefer": "near", "weight": 8.0},
        ],
    })
    behavior = api.create_gameplay_system_asset("tc.behavior_tree", "QualificationDecision", properties={
        "root_node_id": "root", "nodes": [
            {"id": "root", "kind": "selector", "children": ["combat", "patrol"]},
            {"id": "combat", "kind": "sequence", "children": ["target", "attack"]},
            {"id": "target", "kind": "condition", "key": "TargetVisible", "operator": "truthy"},
            {"id": "attack", "kind": "emit_event", "event": "Attack"},
            {"id": "patrol", "kind": "emit_event", "event": "Patrol"},
        ],
    })
    state = api.create_gameplay_system_asset("tc.state_tree", "QualificationState", properties={
        "initial_state_id": "idle", "states": [
            {"id": "idle", "tasks": [], "transitions": [{"target_state_id": "combat", "priority": 10,
                "conditions": [{"key": "TargetVisible", "operator": "truthy"}]}]},
            {"id": "combat", "tasks": [{"id": "aim", "result": "running"}], "transitions": []},
        ],
    })
    contexts = {
        "perception": {"stimuli": [{"actor_id": "Player", "sense": "sight", "distance": 12.0, "angle": 15.0, "age": 0.1, "affiliation": "hostile"}]},
        "query": {"origin": [0, 0, 0], "candidates": [
            {"id": "near_cover", "position": [3, 0, 0], "reachable": True, "cover": True},
            {"id": "open", "position": [1, 0, 0], "reachable": True, "cover": False},
        ]},
        "decision": {"blackboard": {"TargetVisible": True}},
        "ability": {"tags": ["AI.CombatReady"], "attributes": {"Stamina": 100, "Damage": 20}},
    }
    observations = {
        "perception": api.execute_gameplay_system_asset(perception.asset_id, context=contexts["perception"]),
        "environment_query": api.execute_gameplay_system_asset(query.asset_id, context=contexts["query"]),
        "behavior_tree": api.execute_gameplay_system_asset(behavior.asset_id, context=contexts["decision"]),
        "state_tree": api.execute_gameplay_system_asset(state.asset_id, context=contexts["decision"]),
        "ability": api.execute_gameplay_system_asset(ability.asset_id, context=contexts["ability"]),
        "motion_matching": api.execute_animation_production_asset(motion.asset_id, context={"state_tag": "combat", "query_features": [1.0, 0.5, 0.9]}),
        "montage": api.execute_animation_production_asset(montage.asset_id, context={"time_seconds": 0.3}),
        "notifies": api.execute_animation_production_asset(events.asset_id, context={"previous_time_seconds": 0.2, "time_seconds": 0.5}),
    }
    repeat = {
        "behavior_tree": api.execute_gameplay_system_asset(behavior.asset_id, context=contexts["decision"]),
        "motion_matching": api.execute_animation_production_asset(motion.asset_id, context={"state_tag": "combat", "query_features": [1.0, 0.5, 0.9]}),
    }
    samples = []
    for _ in range(max(1, int(iterations))):
        started = time.perf_counter()
        api.execute_gameplay_system_asset(behavior.asset_id, context=contexts["decision"])
        api.execute_gameplay_system_asset(query.asset_id, context=contexts["query"])
        api.execute_animation_production_asset(motion.asset_id, context={"state_tag": "combat", "query_features": [1.0, 0.5, 0.9]})
        samples.append((time.perf_counter() - started) * 1000.0)
    p95 = _percentile(samples, 0.95)
    validation_errors = [
        row for asset_id in (montage.asset_id, events.asset_id, motion.asset_id)
        for row in api.validate_animation_production_asset(asset_id) if row["severity"] == "error"
    ] + [
        row for asset_id in (cost.asset_id, cooldown.asset_id, damage.asset_id, ability.asset_id, perception.asset_id, query.asset_id, behavior.asset_id, state.asset_id)
        for row in api.validate_gameplay_system_asset(asset_id) if row["severity"] == "error"
    ]
    native_rows = {
        str(row.get("qualified_id") or ""): dict(row)
        for row in dict(playable_project_receipt or {}).get("variants") or ()
        if isinstance(row, dict)
    }
    required_native_variants = (
        "third_person/none", "fighting/versus",
        "first_person/arena_shooter", "first_person/survival_horror",
    )
    native_variant_checks = {
        qualified_id: bool(
            native_rows.get(qualified_id, {}).get("status") == "passed"
            and dict(native_rows.get(qualified_id, {}).get("checks") or {}).get("native_runtime") is True
        )
        for qualified_id in required_native_variants
    }
    checks = {
        "all_assets_validate": not validation_errors,
        "perception_detects_hostile": [row["actor_id"] for row in observations["perception"]["perceived"]] == ["Player"],
        "eqs_selects_reachable_cover": observations["environment_query"]["results"][0]["candidate"]["id"] == "near_cover",
        "behavior_selects_attack": observations["behavior_tree"]["runtime_state"]["events"][0]["name"] == "Attack",
        "state_tree_enters_combat": observations["state_tree"]["active_state_id"] == "combat",
        "ability_applies_cost_effect_and_cooldown": observations["ability"]["runtime_state"]["attributes"] == {"Stamina": 85.0, "Damage": 30.0},
        "motion_matching_selects_attack": observations["motion_matching"]["decision"]["clip_asset_id"] == attack.asset_id,
        "montage_and_notify_observed": observations["montage"]["status"] == "playing" and observations["notifies"]["fired_events"][0]["name"] == "DamageWindow",
        "deterministic_behavior": observations["behavior_tree"] == repeat["behavior_tree"],
        "deterministic_motion_search": observations["motion_matching"] == repeat["motion_matching"],
        "performance_p95": p95 <= float(maximum_p95_ms),
        "packaged_native_animation_gameplay_ai": bool(playable_project_receipt) and all(native_variant_checks.values()),
    }
    passed = all(checks.values()); verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "animation_gameplay_ai_qualification.json"
    report = {
        "schema": SCHEMA, "benchmark_id": BENCHMARK_ID, "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "failed", "verified_at": verified_at,
        "checks": checks, "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": {"iterations": max(1, int(iterations)), "p95_ms": p95, "maximum_p95_ms": float(maximum_p95_ms),
                    "mean_ms": statistics.mean(samples), "asset_count": 15},
        "validation_errors": validation_errors, "observations": observations,
        "packaged_native_evidence": {
            "run_id": str(dict(playable_project_receipt or {}).get("run_id") or ""),
            "player_sha256": str(dict(playable_project_receipt or {}).get("player_sha256") or ""),
            "variant_checks": native_variant_checks,
        },
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipts = []
    for gate_id in ("runtime.animation", "runtime.world_ai"):
        gate_report = {**report, "gate_id": gate_id}
        gate_path = output / f"{gate_id}.qualification.json"
        gate_path.write_text(json.dumps(gate_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        receipt = {"schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": gate_id,
                   "status": report["status"], "unreal_reference": str(unreal_reference),
                   "benchmark_id": BENCHMARK_ID, "verified_at": verified_at,
                   "metrics": report["metrics"], "artifacts": [str(gate_path)]}
        (output / f"{gate_id}.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        receipts.append(receipt)
    return {**report, "report_path": str(report_path), "receipts": receipts}


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered: return 0.0
    index = min(len(ordered) - 1, max(0, math.ceil(len(ordered) * fraction) - 1))
    return float(ordered[index])


__all__ = ["BENCHMARK_ID", "SCHEMA", "qualify_animation_gameplay_ai"]
