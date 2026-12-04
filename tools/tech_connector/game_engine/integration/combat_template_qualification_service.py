"""Fail-closed combat-template qualification and bounded authoring benchmarks."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from typing import Any, Mapping

from tech_connector.game_engine.authoring.game_template_service import (
    _runtime_world,
    _template_operation_entity_arguments,
    resolve_game_quality_profile,
    resolve_game_template,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.runtime.tc_player_build_service import (
    SUPPORTED_RUNTIME_GRAPH_OPERATIONS,
)


SCHEMA = "tech_connector.combat_template_qualification.v1"
COMBAT_TEMPLATE_CONTRACTS: dict[str, dict[str, Any]] = {
    "first_person/arena_shooter": {
        "operations": {
            "combat.fire_penetrating_hitscan", "ai.react_to_damage",
            "ai.respawn_enemy", "gameplay.player_respawn",
        },
        "roles": {"enemy", "player_spawn", "weapon_pickup"},
        "widgets": {"health_bar", "ammo_counter", "score_counter"},
        "minimum_damage_reactors": 2,
        "gore_modes": {"off", "reduced", "full"},
    },
    "third_person/combat": {
        "operations": {
            "combat.melee_sweep", "ai.react_to_damage", "ai.respawn_enemy",
            "gameplay.player_respawn",
        },
        "roles": {"enemy"},
        "widgets": {"health_bar", "target_reticle", "combo_counter"},
        "minimum_damage_reactors": 1,
        "gore_modes": {"off", "reduced", "full"},
    },
    "fighting/versus": {
        "operations": {"fighting.versus"},
        "roles": {"fighter_opponent"},
        "widgets": {"player_health_bar", "opponent_health_bar", "round_timer", "round_score"},
        "minimum_damage_reactors": 0,
        "gore_modes": {"off", "none"},
        "rollback_safe": True,
    },
}


def _qualification_character() -> SimpleNamespace:
    return SimpleNamespace(
        mesh_source_path="builtin:qualification_character",
        material_asset_id="material", texture_source_path="texture",
        presentation_variant="production", ik_rig_asset_id="ik",
        control_rig_asset_id="control", physics_asset_id="physics",
    )


def _graph_rows(world: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        dict(row)
        for section in ("begin_play", "tick")
        for row in world.get(section) or ()
        if isinstance(row, Mapping)
    ]


def _qualify_template(qualified_id: str, contract: Mapping[str, Any]) -> dict[str, Any]:
    started = perf_counter()
    template_id, variant_id = qualified_id.split("/", 1)
    recipe = resolve_game_template(template_id, variant_id)
    world = _runtime_world(
        recipe, recipe.default_visual_style, "locomotion", _qualification_character(),
        resolve_game_quality_profile("balanced", recipe.default_visual_style),
    )
    entities = [dict(row) for row in world.get("entities") or () if isinstance(row, Mapping)]
    entity_names = {str(row.get("name") or "") for row in entities}
    entity_roles = {str(row.get("role") or "") for row in entities}
    graph = _graph_rows(world)
    operations = {str(row.get("operation") or "") for row in graph}
    node_ids = [str(row.get("node_id") or "") for row in graph]
    dangling_targets: list[str] = []
    for row in graph:
        operation = str(row.get("operation") or "")
        arguments = list(row.get("arguments") or ())
        for index in _template_operation_entity_arguments(operation):
            if index < len(arguments) and str(arguments[index]) not in entity_names:
                dangling_targets.append(f"{row.get('node_id')}:{arguments[index]}")
    combat = dict(world.get("combat") or {})
    marks = dict(combat.get("surface_marks") or {})
    widgets = {str(value) for value in dict(world.get("ui") or {}).get("widgets") or ()}
    minimum_reactors = int(contract.get("minimum_damage_reactors") or 0)
    checks = {
        "required_operations_present": set(contract["operations"]) <= operations,
        "required_roles_present": set(contract["roles"]) <= entity_roles,
        "required_widgets_present": set(contract["widgets"]) <= widgets,
        "all_operations_native": operations <= set(SUPPORTED_RUNTIME_GRAPH_OPERATIONS),
        "node_ids_unique_and_nonempty": bool(node_ids) and len(node_ids) == len(set(node_ids)) and all(node_ids),
        "entity_targets_resolve": not dangling_targets,
        "damage_reaction_coverage": sum(
            row.get("operation") == "ai.react_to_damage" for row in graph
        ) >= minimum_reactors,
        "damage_profile_declared": bool(str(combat.get("damage_profile") or "").strip()),
        "gore_policy_explicit": str(combat.get("gore_mode") or "") in set(contract["gore_modes"]),
        "hit_volume_preview_available": combat.get("hit_volume_preview") is True,
        "authoritative_damage_declared": combat.get("authoritative_damage") is True,
        "presentation_pools_bounded": (
            not marks or (
                0 < int(marks.get("impact_limit") or 0) <= 512
                and 0 < int(marks.get("blood_pool_limit") or 0) <= 256
            )
        ),
        "rollback_policy_matches": (
            not contract.get("rollback_safe") or combat.get("rollback_safe") is True
        ),
    }
    elapsed_ms = (perf_counter() - started) * 1000.0
    checks["qualification_inspection_under_100ms"] = elapsed_ms < 100.0
    return {
        "qualified_id": qualified_id,
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": {
            "entity_count": len(entities), "graph_node_count": len(graph),
            "damage_reaction_count": sum(row.get("operation") == "ai.react_to_damage" for row in graph),
            "inspection_ms": round(elapsed_ms, 3),
        },
        "dangling_targets": dangling_targets,
    }


def qualify_combat_templates(
    output_directory: str | Path, *, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Qualify representative combat loops without claiming human enjoyment evidence."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    started = perf_counter()
    templates = [
        _qualify_template(qualified_id, contract)
        for qualified_id, contract in COMBAT_TEMPLATE_CONTRACTS.items()
    ]
    elapsed_ms = (perf_counter() - started) * 1000.0
    checks = {
        "all_combat_templates_pass": all(row["status"] == "passed" for row in templates),
        "all_templates_inspected_under_250ms": elapsed_ms < 250.0,
        "human_playtest_evidence_not_synthesized": True,
    }
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "combat_template_qualification.json"
    receipt_path = output / "templates.combat_runtime.json"
    report = {
        "schema": SCHEMA, "gate_id": "templates.combat_runtime",
        "benchmark_id": "unreal-5.8-combat-template-contracts-v1",
        "unreal_reference": str(unreal_reference),
        "status": "passed" if all(checks.values()) else "failed",
        "verified_at": verified_at, "checks": checks,
        "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": {
            "template_count": len(templates),
            "passed_template_count": sum(row["status"] == "passed" for row in templates),
            "total_inspection_ms": round(elapsed_ms, 3),
        },
        "templates": templates,
        "qualification_boundary": (
            "This proves authored runtime contracts and bounded inspection cost. "
            "Hands-on combat feel and presentation still require real playtest sessions."
        ),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": report["gate_id"],
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": report["metrics"], "artifacts": [str(report_path)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = ["SCHEMA", "COMBAT_TEMPLATE_CONTRACTS", "qualify_combat_templates"]
