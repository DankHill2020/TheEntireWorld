"""Executable contract qualification for every shipped starter-template recipe."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any, Mapping

from tech_connector.game_engine.authoring.game_template_service import (
    _TEMPLATES,
    _runtime_world,
    _input_properties,
    _template_contract,
    _template_default_state_mismatches,
    _template_operation_entity_arguments,
    resolve_game_quality_profile,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.game_engine.runtime.tc_player_build_service import SUPPORTED_RUNTIME_GRAPH_OPERATIONS


SCHEMA = "tech_connector.template_runtime_contract_qualification.v1"

SHOWCASE_VERTICAL_SLICES = {
    "third_person/none", "first_person/arena_shooter", "fighting/versus",
    "side_scroller/platformer", "vehicle/time_trial",
}
CATALOG_MINIMUM_VIABLE_TEMPLATES = {recipe.qualified_id for recipe in _TEMPLATES}
REPRESENTATIVE_VERTICAL_SLICES = SHOWCASE_VERTICAL_SLICES


def _action_key(value: str) -> str:
    return "_".join(re.findall(r"[a-z0-9]+", str(value).casefold()))


def _qualify_variant(recipe) -> dict[str, Any]:
    character = SimpleNamespace(
        mesh_source_path="builtin:qualification_character",
        material_asset_id="material", texture_source_path="texture",
        presentation_variant="production", ik_rig_asset_id="ik",
        control_rig_asset_id="control", physics_asset_id="physics",
    )
    world = _runtime_world(
        recipe, recipe.default_visual_style, "locomotion", character,
        resolve_game_quality_profile("balanced", recipe.default_visual_style),
    )
    contract = _template_contract(recipe)
    entities = [dict(row) for row in world.get("entities") or () if isinstance(row, Mapping)]
    entity_names = {str(row.get("name") or "") for row in entities}
    entity_roles = {str(row.get("role") or "") for row in entities}
    actions = {_action_key(key) for key in dict(_input_properties(recipe).get("actions") or {})}
    graph_rows = [
        dict(row) for section in ("begin_play", "tick")
        for row in world.get(section) or () if isinstance(row, Mapping)
    ]
    operations = {str(row.get("operation") or "") for row in graph_rows}
    required_actions = {_action_key(value) for value in contract["required_actions"]}
    required_roles = set(contract["required_entity_roles"])
    required_operations = set(contract["required_operations"])
    dangling_targets: list[str] = []
    for row in graph_rows:
        operation = str(row.get("operation") or "")
        arguments = list(row.get("arguments") or ())
        for index in _template_operation_entity_arguments(operation):
            target = str(arguments[index]) if index < len(arguments) else ""
            if not target or target not in entity_names:
                dangling_targets.append(f"{operation}[{index}]={target or '<missing>'}")
    unsupported = sorted(operations - set(SUPPORTED_RUNTIME_GRAPH_OPERATIONS))
    experience = dict(world.get("player_experience") or {})
    experience_controls = [
        dict(row) for row in experience.get("controls") or () if isinstance(row, Mapping)
    ]
    authored_bindings = {
        str(key): str(value) for key, value in dict(world.get("input_bindings") or {}).items()
    }
    experience_bindings = {
        str(row.get("action") or ""): str(row.get("binding") or "")
        for row in experience_controls
    }
    vertical_slice = dict(world.get("vertical_slice") or {})
    level_map = dict(world.get("level_map") or {})
    map_landmarks = [
        dict(row) for row in level_map.get("landmarks") or () if isinstance(row, Mapping)
    ]
    landmark_ids = {str(row.get("id") or "") for row in map_landmarks}
    route = [str(value) for value in level_map.get("objective_route") or ()]
    bounds = list(level_map.get("bounds") or ())
    spawn = list(level_map.get("spawn") or ())
    minimap_enabled = level_map.get("minimap_enabled") is True
    ui_widgets = list(dict(world.get("ui") or {}).get("widgets") or ())
    map_contract = (
        level_map.get("enabled") is True
        and bool(str(level_map.get("map_id") or "").strip())
        and bool(str(level_map.get("display_name") or "").strip())
        and len(bounds) == 4 and float(bounds[0]) < float(bounds[2]) and float(bounds[1]) < float(bounds[3])
        and len(spawn) == 3
        and float(bounds[0]) <= float(spawn[0]) <= float(bounds[2])
        and float(bounds[1]) <= float(spawn[2]) <= float(bounds[3])
        and len(map_landmarks) >= 4
        and len(route) >= 4 and set(route) <= landmark_ids
        and bool(level_map.get("recovery_zones"))
        and ((minimap_enabled and "minimap" in ui_widgets) or (not minimap_enabled and "minimap" not in ui_widgets))
    )
    material_sources = [
        str(dict(row.get("render") or {}).get("source_texture") or "")
        for row in entities if dict(row.get("render") or {}).get("material_source") == "starter_template_art"
    ]
    materials_wired = bool(material_sources) and all(Path(source).is_file() for source in material_sources)
    declared_assets = [
        dict(row) for row in world.get("assets") or () if isinstance(row, Mapping)
    ]
    presentation_bindings = [
        dict(row) for row in world.get("presentation_event_bindings") or () if isinstance(row, Mapping)
    ]
    bound_audio_events = {
        str(row.get("event") or "") for row in presentation_bindings if row.get("asset_type") == "audio"
    }
    bound_effect_events = {
        str(row.get("event") or "") for row in presentation_bindings if row.get("asset_type") == "effect"
    }
    presentation_sources = [str(row.get("source") or "") for row in declared_assets]
    presentation_complete = (
        {str(row.get("type") or "") for row in declared_assets} >= {"audio", "effect"}
        and presentation_sources and all(Path(source).is_file() for source in presentation_sources)
        and set(vertical_slice.get("audio_events") or ()) <= bound_audio_events
        and set(vertical_slice.get("effect_events") or ()) <= bound_effect_events
        and all(str(row.get("runtime_event_prefix") or "").strip() for row in presentation_bindings)
        and any(
            row.get("operation") == "audio.play"
            and list(row.get("arguments") or ())
            and Path(str(row["arguments"][0])).is_file()
            for row in graph_rows
        )
        and any(row.get("operation") == "presentation.event_fx" for row in graph_rows)
    )
    role_counts = {
        role: sum(str(row.get("role") or "") == role for row in entities)
        for role in entity_roles
    }
    slice_content = True
    if recipe.qualified_id == "third_person/none":
        slice_content = role_counts.get("pickup", 0) >= 5 and "gameplay.collect_pickups" in operations
    elif recipe.qualified_id == "first_person/arena_shooter":
        arena = next((row for row in graph_rows if row.get("operation") == "gameplay.arena_match"), {})
        slice_content = len(arena.get("arguments") or ()) > 1 and float(arena["arguments"][1]) >= 300.0
    elif recipe.qualified_id == "fighting/versus":
        slice_content = "fighting.versus" in operations and role_counts.get("fighter_opponent", 0) == 1
    elif recipe.qualified_id == "side_scroller/platformer":
        slice_content = role_counts.get("pickup", 0) >= 5 and "character.wall_jump" in operations
    elif recipe.qualified_id == "vehicle/time_trial":
        slice_content = role_counts.get("race_checkpoint", 0) >= 6 and "race.time_trial" in operations
    minimum_viable_contract = (
        vertical_slice.get("enabled") is True
        and vertical_slice.get("authored_profile") is True
        and vertical_slice.get("status") in {"minimum_viable_template", "five_minute_slice"}
        and int(vertical_slice.get("objective_seconds") or 0) >= 60
        and len(vertical_slice.get("steps") or ()) >= 3
        and bool(vertical_slice.get("success"))
        and bool(vertical_slice.get("failure"))
        and bool(vertical_slice.get("restart"))
        and len(vertical_slice.get("audio_events") or ()) >= 3
        and len(vertical_slice.get("effect_events") or ()) >= 2
    )
    showcase_slice_contract = (
        vertical_slice.get("enabled") is True
        and vertical_slice.get("authored_profile") is True
        and vertical_slice.get("status") == "five_minute_slice"
        and int(vertical_slice.get("objective_seconds") or 0) >= 300
        and len(vertical_slice.get("steps") or ()) >= 4
        and bool(vertical_slice.get("success"))
        and bool(vertical_slice.get("failure"))
        and bool(vertical_slice.get("restart"))
        and len(vertical_slice.get("audio_events") or ()) >= 4
        and len(vertical_slice.get("effect_events") or ()) >= 3
    )
    playable_roles = {"player", "player_vehicle", "fighter_opponent"}
    dynamic_playables = [
        row for row in entities
        if str(row.get("role") or "") in playable_roles
        and bool(dict(row.get("rigid_body") or {}).get("dynamic", False))
        and isinstance(row.get("collider"), Mapping)
    ]
    walkable_surfaces = [
        row for row in entities
        if str(row.get("role") or "") in {"walkable_surface", "platforming_obstacle", "drop_through_platform"}
        and isinstance(row.get("collider"), Mapping)
        and not bool(dict(row.get("collider") or {}).get("trigger", False))
    ]
    def supported_at_spawn(actor: Mapping[str, Any]) -> bool:
        transform = dict(actor.get("transform") or {})
        position = list(transform.get("position") or (0.0, 0.0, 0.0))
        scale = list(transform.get("scale") or (1.0, 1.0, 1.0))
        collider = dict(actor.get("collider") or {})
        extents = list(collider.get("half_extents") or (0.5, 0.5, 0.5))
        offset = list(collider.get("center_offset") or (0.0, 0.0, 0.0))
        bottom = float(position[1]) + float(offset[1]) - abs(float(scale[1])) * float(extents[1])
        for surface in walkable_surfaces:
            surface_transform = dict(surface.get("transform") or {})
            surface_position = list(surface_transform.get("position") or (0.0, 0.0, 0.0))
            surface_scale = list(surface_transform.get("scale") or (1.0, 1.0, 1.0))
            surface_extents = list(dict(surface.get("collider") or {}).get("half_extents") or (0.5, 0.5, 0.5))
            within_x = abs(float(position[0]) - float(surface_position[0])) <= (
                abs(float(surface_scale[0])) * float(surface_extents[0]) + float(extents[0])
            )
            within_z = abs(float(position[2]) - float(surface_position[2])) <= (
                abs(float(surface_scale[2])) * float(surface_extents[2]) + float(extents[2])
            )
            top = float(surface_position[1]) + abs(float(surface_scale[1])) * float(surface_extents[1])
            if within_x and within_z and -0.05 <= bottom - top <= 0.3:
                return True
        return False
    spawn_supported = all(supported_at_spawn(actor) for actor in dynamic_playables)
    checks = {
        "required_actions_present": required_actions <= actions,
        "required_scene_roles_present": required_roles <= entity_roles,
        "required_operations_present": required_operations <= operations,
        "all_graph_operations_native": not unsupported,
        "operation_targets_resolve": not dangling_targets,
        "default_state_matches": not _template_default_state_mismatches(world, contract["default_state"]),
        "features_declared": bool(contract["features"]),
        "first_play_experience_declared": (
            experience.get("first_play_ready") is True
            and bool(str(experience.get("objective") or "").strip())
            and bool(str(experience.get("hud_hint") or "").strip())
            and bool(experience.get("feedback"))
            and bool(str(experience.get("recovery") or "").strip())
        ),
        "first_play_controls_match_runtime": (
            experience_bindings == authored_bindings
            and (recipe.template_id == "blank" or bool(experience_bindings))
        ),
        "minimum_viable_template_complete": bool(minimum_viable_contract),
        "representative_vertical_slice_complete": bool(
            recipe.qualified_id not in SHOWCASE_VERTICAL_SLICES
            or (showcase_slice_contract and slice_content)
        ),
        "representative_map_complete": bool(map_contract),
        "representative_materials_wired": bool(materials_wired),
        "representative_presentation_assets_complete": bool(presentation_complete),
        "playable_spawn_supported": bool(spawn_supported),
    }
    return {
        "qualified_id": recipe.qualified_id,
        "status": "passed" if all(checks.values()) else "failed",
        "checks": checks,
        "missing_actions": sorted(required_actions - actions),
        "missing_roles": sorted(required_roles - entity_roles),
        "missing_operations": sorted(required_operations - operations),
        "unsupported_operations": unsupported,
        "dangling_targets": sorted(dangling_targets),
        "device_execution_required": recipe.template_id in {"virtual_reality", "handheld_ar"},
        "representative_vertical_slice": recipe.qualified_id in SHOWCASE_VERTICAL_SLICES,
        "minimum_viable_template": recipe.qualified_id in CATALOG_MINIMUM_VIABLE_TEMPLATES,
        "catalog_vertical_slice": recipe.qualified_id in SHOWCASE_VERTICAL_SLICES,
        "showcase_vertical_slice": recipe.qualified_id in SHOWCASE_VERTICAL_SLICES,
    }


def qualify_template_runtime_contracts(
    output_directory: str | Path, *, unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Prove authored/runtime contract completeness without claiming device execution."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    rows = [_qualify_variant(recipe) for recipe in _TEMPLATES]
    checks = {
        "all_catalog_variants_qualified": len(rows) == len(_TEMPLATES) and all(row["status"] == "passed" for row in rows),
        "all_required_operations_native": all(row["checks"]["all_graph_operations_native"] for row in rows),
        "all_entity_targets_resolve": all(row["checks"]["operation_targets_resolve"] for row in rows),
        "all_defaults_match_contract": all(row["checks"]["default_state_matches"] for row in rows),
        "all_first_play_experiences_complete": all(
            row["checks"]["first_play_experience_declared"]
            and row["checks"]["first_play_controls_match_runtime"]
            for row in rows
        ),
        "all_minimum_viable_templates_complete": all(
            row["checks"]["minimum_viable_template_complete"] for row in rows
        ),
        "all_representative_vertical_slices_complete": all(
            row["checks"]["representative_vertical_slice_complete"]
            for row in rows if row["representative_vertical_slice"]
        ),
        "all_representative_maps_complete": all(
            row["checks"]["representative_map_complete"] for row in rows
        ),
        "all_representative_materials_wired": all(
            row["checks"]["representative_materials_wired"] for row in rows
        ),
        "all_representative_presentation_assets_complete": all(
            row["checks"]["representative_presentation_assets_complete"] for row in rows
        ),
        "all_playable_spawns_supported": all(
            row["checks"]["playable_spawn_supported"] for row in rows
        ),
        "device_execution_not_conflated": all(
            row["device_execution_required"] is (row["qualified_id"].split("/", 1)[0] in {"virtual_reality", "handheld_ar"})
            for row in rows
        ),
    }
    passed = all(checks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "template_runtime_contract_qualification.json"
    receipt_path = output / "templates.runtime_contracts.json"
    metrics = {
        "template_count": len(rows),
        "passed_template_count": sum(row["status"] == "passed" for row in rows),
        "native_operation_count": len(SUPPORTED_RUNTIME_GRAPH_OPERATIONS),
        "device_execution_pending_count": sum(row["device_execution_required"] for row in rows),
        "representative_vertical_slice_count": sum(row["representative_vertical_slice"] for row in rows),
        "catalog_vertical_slice_count": sum(row["catalog_vertical_slice"] for row in rows),
        "minimum_viable_template_count": sum(row["minimum_viable_template"] for row in rows),
        "completed_minimum_viable_template_count": sum(
            row["checks"]["minimum_viable_template_complete"] for row in rows
        ),
        "representative_map_count": sum(
            row["checks"]["representative_map_complete"] and row["representative_vertical_slice"]
            for row in rows
        ),
        "catalog_map_count": sum(row["checks"]["representative_map_complete"] for row in rows),
    }
    report = {
        "schema": SCHEMA,
        "gate_id": "templates.runtime_contracts",
        "benchmark_id": "unreal-5.8-template-native-runtime-contracts-v1",
        "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "failed",
        "verified_at": verified_at,
        "checks": checks,
        "failed_checks": [name for name, value in checks.items() if not value],
        "metrics": metrics,
        "templates": rows,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "templates.runtime_contracts",
        "status": report["status"],
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "metrics": metrics,
        "artifacts": [str(report_path)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt_path": str(receipt_path), "receipt": receipt}


__all__ = ["SCHEMA", "qualify_template_runtime_contracts"]
