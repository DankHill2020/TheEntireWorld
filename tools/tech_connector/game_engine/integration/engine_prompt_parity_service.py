"""Paired prompt capability contracts for Unreal and the TC native engine."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import importlib
from typing import Any


ENGINE_PROMPT_PARITY_SCHEMA = "tech_connector.engine_prompt_parity.v1"


@dataclass(frozen=True)
class EnginePromptCapability:
    key: str
    intents: tuple[str, ...]
    context_layers: tuple[str, ...]
    evidence_contract: tuple[str, ...]
    safety_contract: tuple[str, ...]
    unreal_operation: str
    unreal_status: str
    native_callable: str
    native_status: str
    parity_tests: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


ENGINE_PROMPT_CAPABILITIES: dict[str, EnginePromptCapability] = {
    "asset.compile": EnginePromptCapability(
        key="asset.compile",
        intents=("compile this asset", "build this graph", "cook this character"),
        context_layers=("active_asset", "asset_identity", "dependency_graph", "compile_target"),
        evidence_contract=("asset_id", "source_hash", "artifact_hash", "diagnostics"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "derived_data_only", "source_unchanged"),
        unreal_operation="blueprint.compile",
        unreal_status="implemented",
        native_callable=(
            "tech_connector.game_engine.integration.native_asset_prompt_service."
            "compile_native_asset"
        ),
        native_status="implemented",
        parity_tests=(
            "test_registered_unreal_preview_locks_targets_and_never_executes",
            "test_native_asset_compile_requires_confirmation_and_writes_only_derived_data",
        ),
    ),
    "asset.delete": EnginePromptCapability(
        key="asset.delete",
        intents=("delete this asset", "remove the selected asset"),
        context_layers=("active_asset", "asset_identity", "referencers", "dependency_graph"),
        evidence_contract=("asset_id", "referencers", "trash_path", "receipt"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "trash_not_erase"),
        unreal_operation="asset.delete", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.mutate_native_asset",
        native_status="implemented",
        parity_tests=("test_registered_unreal_preview_locks_targets_and_never_executes", "test_native_asset_lifecycle_prompts_are_confirmed_verified_and_recoverable"),
    ),
    "asset.duplicate": EnginePromptCapability(
        key="asset.duplicate",
        intents=("duplicate this asset", "copy the selected asset"),
        context_layers=("active_asset", "asset_identity", "destination"),
        evidence_contract=("source_asset_id", "new_asset_id", "destination", "receipt"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "new_identity"),
        unreal_operation="asset.duplicate", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.mutate_native_asset",
        native_status="implemented",
        parity_tests=("test_registered_unreal_preview_locks_targets_and_never_executes", "test_native_asset_lifecycle_prompts_are_confirmed_verified_and_recoverable"),
    ),
    "asset.rename": EnginePromptCapability(
        key="asset.rename",
        intents=("rename this asset", "rename the selected asset"),
        context_layers=("active_asset", "asset_identity", "new_name", "redirectors"),
        evidence_contract=("asset_id", "previous_path", "current_path", "receipt"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "stable_identity"),
        unreal_operation="asset.rename", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.mutate_native_asset",
        native_status="implemented",
        parity_tests=("test_registered_unreal_preview_locks_targets_and_never_executes", "test_native_asset_lifecycle_prompts_are_confirmed_verified_and_recoverable"),
    ),
    "asset.dependency_validation": EnginePromptCapability(
        key="asset.dependency_validation",
        intents=("validate this asset", "find broken dependencies", "check references"),
        context_layers=("active_asset", "asset_identity", "dependency_graph", "source_metadata"),
        evidence_contract=("asset_id", "dependency_ids", "severity", "issue_code", "message"),
        safety_contract=("read_only", "bounded_traversal", "no_compile", "no_save", "no_mutation"),
        unreal_operation="validate.references",
        unreal_status="implemented",
        native_callable=(
            "tech_connector.game_engine.integration.native_asset_prompt_service."
            "validate_native_asset"
        ),
        native_status="implemented",
        parity_tests=(
            "test_generic_registered_read_only_operation_executes_in_query_adapter",
            "test_native_asset_validation_prompt_uses_active_asset_and_dependency_graph",
        ),
    ),
    "gameplay.feature_assessment": EnginePromptCapability(
        key="gameplay.feature_assessment",
        intents=("assess abilities", "inspect features", "explain systems", "inventory mechanics"),
        context_layers=("active_asset", "inheritance", "referenced_managers", "graph_nodes", "pin_or_input_values"),
        evidence_contract=("named_feature", "owning_asset", "graph_or_section", "node_or_binding"),
        safety_contract=("read_only", "bounded_traversal", "no_compile", "no_save", "no_mutation"),
        unreal_operation="blueprint.assess_features",
        unreal_status="implemented",
        native_callable=(
            "tech_connector.game_engine.integration.gameplay_feature_assessment_service."
            "assess_native_gameplay_features"
        ),
        native_status="implemented",
        parity_tests=(
            "test_character_blueprint_ability_assessment_routes_to_contextual_read_only_scan",
            "test_native_feature_assessment_traces_parent_and_referenced_manager",
        ),
    ),
    "gameplay.add_function": EnginePromptCapability(
        key="gameplay.add_function",
        intents=("add a function to this class", "create a gameplay function"),
        context_layers=("active_asset", "asset_identity", "gameplay_schema", "functions"),
        evidence_contract=("asset_id", "function_name", "before_hash", "after_hash", "validation"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "rollback_snapshot"),
        unreal_operation="blueprint.add_function", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.edit_native_gameplay_class",
        native_status="implemented",
        parity_tests=("test_registered_unreal_preview_locks_targets_and_never_executes", "test_native_gameplay_class_edits_confirm_validate_and_preserve_source_on_failure"),
    ),
    "gameplay.add_variable": EnginePromptCapability(
        key="gameplay.add_variable",
        intents=("add a variable to this class", "create a typed gameplay variable"),
        context_layers=("active_asset", "asset_identity", "gameplay_schema", "variables"),
        evidence_contract=("asset_id", "variable_name", "variable_type", "before_hash", "after_hash", "validation"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "rollback_snapshot"),
        unreal_operation="blueprint.create_variable", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.edit_native_gameplay_class",
        native_status="implemented",
        parity_tests=("test_registered_unreal_preview_locks_targets_and_never_executes", "test_native_gameplay_class_edits_confirm_validate_and_preserve_source_on_failure"),
    ),
    "gameplay.add_node": EnginePromptCapability(
        key="gameplay.add_node",
        intents=("add a node to this graph", "author a gameplay graph node"),
        context_layers=("active_asset", "event_graph", "node_catalog", "parameters"),
        evidence_contract=("asset_id", "node_id", "operation", "before_hash", "after_hash", "validation"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "rollback_snapshot"),
        unreal_operation="blueprint.add_node", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.edit_native_gameplay_class",
        native_status="implemented",
        parity_tests=("test_registered_unreal_preview_locks_targets_and_never_executes", "test_native_gameplay_graph_node_and_connection_edits_are_validated"),
    ),
    "gameplay.connect_nodes": EnginePromptCapability(
        key="gameplay.connect_nodes",
        intents=("connect these graph nodes", "wire the selected gameplay nodes"),
        context_layers=("active_asset", "event_graph", "selected_nodes", "selected_pins"),
        evidence_contract=("asset_id", "source_node", "target_node", "pins", "validation"),
        safety_contract=("preview", "confirmation", "validation", "recovery", "rollback_snapshot"),
        unreal_operation="blueprint.connect_node_pins", unreal_status="implemented",
        native_callable="tech_connector.game_engine.integration.native_asset_prompt_service.edit_native_gameplay_class",
        native_status="implemented",
        parity_tests=("test_contextual_unreal_graph_selection_resolves_ordered_nodes_and_pins", "test_native_gameplay_graph_node_and_connection_edits_are_validated"),
    ),
}


# Direct editor-surface equivalents that do not need a bespoke orchestration
# service. Both sides remain independently typed and safety-routed.
NATIVE_EDITOR_PARITY_MAP: dict[str, str] = {
    "anim_graph.add_state": "native.add_animation_state",
    "anim_graph.add_state_machine": "native.add_animation_state_machine",
    "anim_graph.add_transition_rule": "native.add_animation_transition",
    "anim_graph.synthesize_transition_rule_expression": "native.set_animation_transition",
    "animation.create_anim_bp": "native.create_animation_controller",
    "animation.add_anim_notify": "native.add_animation_event",
    "animation.delete_state": "native.delete_animation_state",
    "animation.delete_transition": "native.delete_animation_transition",
    "animation.get_state_machine_graph": "native.get_animation_state_machine",
    "animation.find_compatible": "native.find_compatible_animation_assets",
    "animation.inspect_imported_pipeline": "native.inspect_imported_animation_pipeline",
    "animation.report_pipeline_assets": "native.report_animation_pipeline_assets",
    "animation.retarget_imported_if_needed": "native.retarget_imported_animations_if_needed",
    "animation.rename_state": "native.rename_animation_state",
    "animation.set_state_transition_rule": "native.set_animation_transition",
    "animation.set_slot_animation": "native.set_animation_slot",
    "animation.import_verified": "native.import_asset",
    "animation.export_assets": "native.export_animation_interchange",
    "animation.export_selected": "native.export_animation_interchange",
    "animation.import_source": "native.import_asset",
    "animation.resolve_target": "native.resolve_animation_target",
    "animation.import_gameplay_json": "native.import_animation_interchange",
    "asset.import_fbx_verified": "native.import_asset",
    "asset.import_textures_verified": "native.import_asset",
    "asset.create_by_class_path": "native.create_asset",
    "asset.array_add_object_reference": "native.add_asset_array_reference",
    "asset.array_remove_object_reference": "native.remove_asset_array_reference",
    "asset.inspect_reflected": "native.inspect_asset_reflection",
    "asset.set_reflected_property": "native.set_properties",
    "assets.dependencies": "native.asset_dependency_graph",
    "assets.inspect": "native.content_browser_assets",
    "blackboard.inspect_schema": "native.get_gameplay_system_asset",
    "blackboard.set_schema": "native.update_gameplay_system_asset",
    "blueprint.compile_and_save": "native.compile_gameplay_class",
    "blueprint.create_from_template": "native.create_gameplay_class",
    "blueprint.add_component": "native.add_gameplay_component",
    "blueprint.apply_graph_spec": "native.apply_gameplay_graph_spec",
    "blueprint.configure_replication": "native.configure_gameplay_replication",
    "blueprint.describe_node_action": "native.describe_gameplay_graph_operation",
    "blueprint.discover_action_candidates": "native.gameplay_graph_operation_catalog",
    "blueprint.get_compile_errors": "native.gameplay_compile_errors",
    "blueprint.open_function": "native.open_native_function",
    "blueprint.open_graph": "native.open_native_graph",
    "blueprint.probe_node_action": "native.probe_gameplay_graph_operation",
    "blueprint.probe_selected_actions": "native.gameplay_graph_operation_catalog",
    "blueprint.scan": "native.resolve_gameplay_class",
    "blueprint.search_node_actions": "native.gameplay_graph_operation_catalog",
    "blueprint.set_breakpoint": "native.begin_gameplay_class_debug_session",
    "blueprint.set_property": "native.set_properties",
    "blueprint.validate_graph_spec_evidence": "native.validate_gameplay_class",
    "blueprint.add_custom_events": "native.add_gameplay_custom_events",
    "blueprint.add_import_variables": "native.add_gameplay_import_variables",
    "data_table.inspect": "native.inspect_data_table",
    "domain_asset.create": "native.create_gameplay_system_asset",
    "domain_asset.inspect": "native.get_gameplay_system_asset",
    "input.add_mapping": "native.add_input_mapping",
    "input.create_action": "native.create_input_action",
    "gameplay.create_gameplay_ability": "native.create_gameplay_ability",
    "gameplay.create_stamina_component": "native.create_stamina_component",
    "gameplay.integrate_stamina_character": "native.integrate_stamina_character",
    "gameplay.prototype_from_template": "native.prototype_gameplay_from_template",
    "gameplay.validate_stamina_feature": "native.validate_stamina_feature",
    "level.delete_actor": "native.delete_level_actors",
    "level.get_selected_actors": "native.selected_level_actors",
    "level.organize_actors": "native.move_level_actors_to_folder",
    "level.scan_loaded": "native.level_actors",
    "level.set_selected_actors": "native.set_selected_level_actors",
    "material.inspect": "native.resolve_material",
    "material.create": "native.create_material",
    "material.create_from_spec": "native.create_material_from_spec",
    "material.create_parameterized_pbr": "native.create_parameterized_pbr_material",
    "metasound.create_sine_tone_source": "native.create_sine_tone_source",
    "metasound.create_source_from_spec": "native.create_sound_source_from_spec",
    "motion_matching.add_animation": "native.add_motion_matching_animation",
    "motion_matching.add_schema_channel": "native.add_motion_matching_schema_channel",
    "motion_matching.add_state_animations": "native.add_motion_matching_state_animations",
    "motion_matching.create_database": "native.create_motion_matching_database",
    "motion_matching.create_schema": "native.create_motion_matching_schema",
    "motion_matching.inspect_database": "native.inspect_motion_matching_database",
    "motion_matching.remove_animation": "native.remove_motion_matching_animation",
    "motion_matching.set_database_property": "native.set_motion_matching_database_property",
    "motion_matching.qualify_decisions": "native.execute_animation_production_asset",
    "network.inspect_authority_flow": "native.inspect_native_authority_flow",
    "navigation.load_level": "native.load_native_level",
    "navigation.add_nav_mesh_bounds": "native.add_level_navigation_bounds",
    "navigation.open_asset": "native.open_native_asset",
    "navigation.open_content_browser": "native.open_native_content_browser",
    "navigation.open_window": "native.open_native_window",
    "niagara.inspect_system": "native.effect_properties",
    "niagara.add_to_level": "native.add_effect_to_level",
    "niagara.attach_editable_character_fx": "native.attach_effect_to_level_actors",
    "niagara.create_emitter": "native.add_effect_emitter",
    "niagara.delete_emitter": "native.delete_effect_emitter",
    "niagara.list_module_inputs": "native.effect_module_inputs",
    "niagara.set_emitter_property": "native.set_effect_emitter_property",
    "niagara.set_module_input": "native.set_effect_module_input",
    "niagara.set_renderer_property": "native.set_effect_renderer_property",
    "niagara.set_user_parameter": "native.set_effect_user_parameter",
    "pcg.create_grid_transform_graph": "native.create_procedural_graph",
    "diagnostics.read_log_errors": "native.read_project_log_errors",
    "project.debug": "native.debug_project",
    "project.find_references": "native.find_project_references",
    "project.rename_symbol": "native.rename_project_symbol",
    "project.snapshot": "native.project_snapshot",
    "sequencer.get_tracks": "native.get_level_sequence",
    "sequencer.author_camera_cuts": "native.author_sequence_camera_cuts",
    "sequencer.create_float_track": "native.add_sequence_track",
    "sequencer.delete_track": "native.remove_sequence_track",
    "sequencer.validate_playback": "native.validate_level_sequence",
    "sequencer.render": "native.render_level_sequence",
    "sequencer.create_level_sequence": "native.create_level_sequence",
    "sequencer.preflight_import_json": "native.preflight_level_sequence_interchange",
    "sequencer.create_cinematic_from_json": "native.import_level_sequence_interchange",
    "sequencer.preflight_workspace": "native.preflight_level_sequence_interchange",
    "sequencer.publish_workspace": "native.import_level_sequence_interchange",
    "sequencer.retry_failed_import": "native.retry_failed_level_sequence_interchange",
    "sequencer.list_maps": "native.list_native_maps",
    "level.resolve_actor": "native.resolve_level_actor",
    "level.create_validation_map": "native.create_validation_world",
    "diagnostics.latest_unreal_log": "native.read_project_log_errors",
    "control_rig.add_rig_element": "native.add_control_rig_element",
    "control_rig.connect_rig_nodes": "native.connect_control_rig_nodes",
    "control_rig.list_controls": "native.control_rig_controls",
    "control_rig.rename_control": "native.rename_control_rig_control",
    "control_rig.set_control_default": "native.set_control_rig_default",
    "control_rig.set_control_property": "native.set_control_rig_property",
    "control_rig.create_from_asset": "native.create_control_rig_from_asset",
    "control_rig.build_modular_fk": "native.build_modular_fk_control_rig",
    "control_rig.inspect_bone_hierarchy": "native.inspect_bone_hierarchy",
    "control_rig.qualify_execution": "native.validate_rig_asset",
    "retarget.create_ik_rig": "native.create_verified_ik_rig",
    "retarget.create_ik_retargeter": "native.create_ik_retargeter",
    "retarget.inspect": "native.inspect_retarget_asset",
    "retarget.add_ik_chain": "native.add_ik_chain",
    "retarget.set_chain_mapping": "native.set_ik_chain_mapping",
    "retarget.set_profile_property": "native.set_retarget_profile_property",
    "retarget.set_root_settings": "native.set_retarget_root_settings",
    "retarget.inspect_bone_hierarchy": "native.inspect_bone_hierarchy",
    "retarget.inspect_ik_rig": "native.inspect_ik_rig",
    "retarget.inspect_ik_retargeter": "native.inspect_ik_retargeter",
    "retarget.bake_matching_animation": "native.retarget_imported_animations_if_needed",
    "retarget.create_verified_ik_rig": "native.create_verified_ik_rig",
    "retarget.create_quadruped_ik_rig": "native.create_verified_ik_rig",
    "retarget.create_from_template": "native.create_ik_retargeter_from_template",
    "runtime.inject_key": "native.inject_native_play_input",
    "runtime.inspect_character": "native.inspect_native_play_character",
    "runtime.pie_begin": "native.begin_native_play_session",
    "runtime.pie_end": "native.end_native_play_session",
    "runtime.pie_status": "native.native_play_status",
    "runtime.pie_validate": "native.validate_native_play_session",
    "runtime.multiplayer_pie_validate": "native.validate_native_multiplayer_play",
    "runtime.validate_character_montages": "native.validate_native_character_montages",
    "physics.create_physics_asset": "native.create_physics_asset",
    "physics.add_body": "native.add_physics_body",
    "physics.add_constraint": "native.add_physics_asset_constraint",
    "physics.add_profile": "native.add_physics_profile",
    "physics.list_bodies": "native.physics_bodies",
    "physics.list_constraints": "native.physics_constraints",
    "physics.set_collision_profile": "native.set_level_actor_collision_profile",
    "physics.remove_profile": "native.remove_physics_profile",
    "physics.set_body_property": "native.set_physics_body_property",
    "physics.set_constraint_property": "native.set_physics_constraint_property",
    "physics.set_profile_property": "native.set_physics_profile_property",
    "physics.list_profiles": "native.list_physics_profiles",
    "physics.qualify_chaos_ccd_substepping": "native.qualify_world_physics_runtime",
    "animation.sample_pose": "native.execute_animation_production_asset",
    "pcg.inspect_graph": "native.get_procedural_graph",
    "pcg.apply_graph_spec": "native.set_procedural_graph",
    "behavior_tree.author_baseline": "native.create_behavior",
    "behavior_tree.author_task_graph": "native.author_behavior_task_graph",
    "behavior_tree.author_wait_graph": "native.author_behavior_wait_graph",
    "widget.author_from_spec": "native.create_ui_document",
    "sound_cue.create_from_wave": "native.create_sound_cue",
    "sound_cue.inspect": "native.inspect_sound_cue",
    "data_table.create_from_rows": "native.create_data_table",
    "skeletal.inspect_bones": "native.inspect_skeletal_bones",
    "skeletal.inspect_sockets": "native.inspect_skeletal_sockets",
    "skeletal.list_import_targets": "native.list_skeletal_import_targets",
    "skeletal.import_fbx": "native.import_asset",
    "unreal.create_blendspace": "native.create_blend_space",
    "widget.author_canvas_text": "native.update_ui_document",
}


# These Unreal operations are implemented by platform orchestration shared by
# both engines rather than by an engine-specific Editor API method.
SHARED_PLATFORM_PARITY: dict[str, str] = {
    "blueprint.build_graph_spec_prompt": "shared context-grounded graph-spec prompt construction",
    "feature.execute_generic_plan": "shared prompt-plan execution",
    "knowledge.compare_approaches": "shared knowledge retrieval and synthesis",
    "knowledge.extract_claims": "shared knowledge retrieval and synthesis",
    "knowledge.search_sources": "shared knowledge retrieval and synthesis",
    "rollback.latest": "shared confirmed-operation checkpoint journal",
    "rollback.record_asset_snapshot": "shared confirmed-operation checkpoint journal",
    "rollback.restore_asset_snapshot": "shared confirmed-operation checkpoint journal",
    "semantic_index.record_runtime_observation": "shared project semantic index",
}


# The native engine guarantees these semantics structurally, so exposing an
# Unreal-shaped operation would be misleading or redundant.
NATIVE_INHERENT_PARITY: dict[str, str] = {
    "anim_graph.wire_state_machine_to_output_pose": "Native controller layers always feed the final pose graph.",
    "asset.save": "Native asset mutations commit atomically and have no dirty-package save step.",
    "level.save": "Native level mutations commit atomically and have no dirty-map save step.",
    "project.unreal_engine_association": "The native engine does not require an Unreal EngineAssociation.",
    "project.unreal_command_path": "The native engine ships its own player/editor tools and does not require UnrealEditor-Cmd.",
    "project.unreal_install_path": "The native engine does not depend on an Unreal installation.",
    "project.ensure_unreal_python_plugin": "Native editor scripting is built in and requires no Unreal Python plugin.",
    "project.install_unreal_bridge": "Native editor operations are in-process and require no Unreal bridge plugin.",
    "project.build_unreal_bridge": "Native editor operations are in-process and require no Unreal bridge build.",
    "project.add_unreal_startup_script": "Native project automation is registered directly and requires no Unreal startup script.",
}


def unreal_native_parity_classification(operation_key: str) -> dict[str, str]:
    """Return one honest, exhaustive native-parity classification."""
    bespoke = next(
        (capability for capability in ENGINE_PROMPT_CAPABILITIES.values() if capability.unreal_operation == operation_key),
        None,
    )
    if bespoke is not None:
        return {"status": "implemented", "target": bespoke.key, "reason": "bespoke cross-engine capability contract"}
    if operation_key in NATIVE_EDITOR_PARITY_MAP:
        return {
            "status": "implemented_via_native_editor_api",
            "target": NATIVE_EDITOR_PARITY_MAP[operation_key],
            "reason": "typed native Editor API equivalent",
        }
    if operation_key in SHARED_PLATFORM_PARITY:
        return {
            "status": "implemented_via_shared_platform",
            "target": SHARED_PLATFORM_PARITY[operation_key],
            "reason": "engine-neutral orchestration capability",
        }
    if operation_key in NATIVE_INHERENT_PARITY:
        return {
            "status": "native_semantics_inherent",
            "target": "",
            "reason": NATIVE_INHERENT_PARITY[operation_key],
        }
    return {
        "status": "native_gap",
        "target": "",
        "reason": "No verified native equivalent has been paired yet.",
    }


def engine_prompt_parity_report() -> dict[str, Any]:
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

    rows = [capability.to_dict() for capability in ENGINE_PROMPT_CAPABILITIES.values()]
    gaps = [
        {
            "key": row["key"],
            "unreal_status": row["unreal_status"],
            "native_status": row["native_status"],
        }
        for row in rows
        if row["unreal_status"] != "implemented" or row["native_status"] != "implemented"
    ]
    operation_classifications = [
        {"unreal_operation": key, **unreal_native_parity_classification(key)}
        for key in sorted(UNREAL_OPERATIONS)
    ]
    status_counts: dict[str, int] = {}
    for row in operation_classifications:
        status = str(row["status"])
        status_counts[status] = status_counts.get(status, 0) + 1
    return {
        "schema": ENGINE_PROMPT_PARITY_SCHEMA,
        "capability_count": len(rows),
        "paired_implemented": len(rows) - len(gaps),
        "gaps": gaps,
        "capabilities": rows,
        "native_editor_pair_count": len(NATIVE_EDITOR_PARITY_MAP),
        "native_editor_pairs": [
            {"unreal_operation": unreal, "native_operation": native, "status": "implemented"}
            for unreal, native in sorted(NATIVE_EDITOR_PARITY_MAP.items())
        ],
        "unreal_operation_count": len(operation_classifications),
        "unreal_operation_status_counts": status_counts,
        "unreal_operation_classifications": operation_classifications,
    }


def validate_engine_prompt_parity() -> list[dict[str, str]]:
    """Return actionable pairing errors for prompt capabilities."""
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

    issues: list[dict[str, str]] = []
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
    )
    native_catalog = native_editor_operation_catalog()
    registered_unreal = {
        capability.unreal_operation
        for capability in ENGINE_PROMPT_CAPABILITIES.values()
    }
    for key in sorted(
        operation_key
        for operation_key in UNREAL_OPERATIONS
        if ".assess_" in operation_key or operation_key.endswith(".assess")
    ):
        if key not in registered_unreal:
            issues.append({
                "code": "unpaired_unreal_assessment",
                "capability": key,
                "message": "Unreal assessment has no explicit TC-native parity contract.",
            })
    for capability in ENGINE_PROMPT_CAPABILITIES.values():
        if capability.unreal_operation not in UNREAL_OPERATIONS:
            issues.append({
                "code": "missing_unreal_operation",
                "capability": capability.key,
                "message": capability.unreal_operation,
            })
        module_name, separator, function_name = capability.native_callable.rpartition(".")
        try:
            function = getattr(importlib.import_module(module_name), function_name) if separator else None
        except Exception:
            function = None
        if not callable(function):
            issues.append({
                "code": "missing_native_callable",
                "capability": capability.key,
                "message": capability.native_callable,
            })
        required_safety = (
            {"read_only", "bounded_traversal", "no_mutation"}
            if "read_only" in capability.safety_contract
            else {"preview", "confirmation", "validation", "recovery"}
        )
        if not required_safety.issubset(set(capability.safety_contract)):
            issues.append({
                "code": "incomplete_safety_contract",
                "capability": capability.key,
                "message": ", ".join(sorted(required_safety - set(capability.safety_contract))),
            })
        if len(capability.parity_tests) < 2:
            issues.append({
                "code": "missing_cross_engine_tests",
                "capability": capability.key,
                "message": "Each pair requires Unreal and TC-native coverage.",
            })
    for unreal_operation, native_operation in NATIVE_EDITOR_PARITY_MAP.items():
        if unreal_operation not in UNREAL_OPERATIONS:
            issues.append({
                "code": "missing_mapped_unreal_operation",
                "capability": unreal_operation,
                "message": native_operation,
            })
        if native_operation not in native_catalog:
            issues.append({
                "code": "missing_mapped_native_operation",
                "capability": unreal_operation,
                "message": native_operation,
            })
    categories = [
        set(capability.unreal_operation for capability in ENGINE_PROMPT_CAPABILITIES.values()),
        set(NATIVE_EDITOR_PARITY_MAP), set(SHARED_PLATFORM_PARITY), set(NATIVE_INHERENT_PARITY),
    ]
    for index, category in enumerate(categories):
        for other in categories[index + 1:]:
            for operation_key in sorted(category & other):
                issues.append({
                    "code": "overlapping_native_parity_classification",
                    "capability": operation_key,
                    "message": "An Unreal operation must have exactly one native parity category.",
                })
    for operation_key in {*SHARED_PLATFORM_PARITY, *NATIVE_INHERENT_PARITY} - set(UNREAL_OPERATIONS):
        issues.append({
            "code": "missing_classified_unreal_operation",
            "capability": operation_key,
            "message": "Parity classification references an unregistered Unreal operation.",
        })
    return issues


__all__ = [
    "ENGINE_PROMPT_CAPABILITIES",
    "ENGINE_PROMPT_PARITY_SCHEMA",
    "NATIVE_EDITOR_PARITY_MAP",
    "NATIVE_INHERENT_PARITY",
    "SHARED_PLATFORM_PARITY",
    "EnginePromptCapability",
    "engine_prompt_parity_report",
    "unreal_native_parity_classification",
    "validate_engine_prompt_parity",
]
