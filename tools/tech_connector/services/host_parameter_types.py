"""Reviewed transport contracts for host arguments without source annotations.

Only exact registered function/parameter pairs participate. Keep the JSON
shape separate from values whose real constraint lives on a selected asset
or whose caller must supply an in-process object.
"""
from __future__ import annotations

from copy import deepcopy


def _array(item, **constraints):
    return {"type": "array", "items": item, **constraints}


def _either(*choices):
    return {"anyOf": list(choices)}


def _dependent(source):
    return {
        "x-tc-validation": "requires_context",
        "x-tc-constraint-source": source,
        "description": "Inspect the target before choosing a literal. Type depends on " + source + ".",
    }


def _native(source, *, optional=False):
    # No JSON value represents a native object. Never turn a user-supplied
    # identifier into a live object or imply that an arbitrary dict suffices.
    return {
        **({"type": "null"} if optional else {"not": {}}),
        "x-tc-validation": "native_object_required",
        "x-tc-constraint-source": source,
        "description": ("Omit or pass null. " if optional else "") + "Requires an in-process " + source + ".",
    }


def _fields(**fields):
    return {"type": "object", "properties": fields, "required": list(fields)}


_NAME = {"type": "string", "minLength": 1}
_INTEGER = {"type": "integer"}
_NUMBER = {"type": "number"}
_OBJECT = {"type": "object"}
_RECORDS = _array(_OBJECT)
_VECTOR = _array(_NUMBER, minItems=3, maxItems=3)
_NAMES = _array(_NAME, minItems=1)
_SELECTION = _either(_NAME, _NAMES)
_CONTEXT_HASH = {"type": "string", "pattern": "^[0-9a-f]{64}$"}

# Exact wire names used by the generated command dispatchers and host bridges.
# An argument of the same name on a different wrapper gets no inherited type.
_CACHE_SCOPE = {
    "phases": {
        "type": "object", "minProperties": 1, "maxProperties": 64,
        "additionalProperties": {"type": "integer", "minimum": -1000000, "maximum": 1000000},
    },
    "cache_start": _INTEGER, "scene_start": _INTEGER,
    "period": {"type": "integer", "minimum": 2, "maximum": 100000},
}
_MASK = {"object_name": _NAME, "modifier_name": _NAME}
_CHANNEL_PATHS = {"roughness_path": _NAME, "metallic_path": _NAME, "ao_path": _NAME, "output_path": _NAME}
_COLOR_NAMES = "red green blue yellow orange purple black white gray grey".split()
_MAYA_COLOR = _either(
    _array(_NUMBER, minItems=3),
    {
        "type": "string", "description": "Named color: " + ", ".join(_COLOR_NAMES),
        "pattern": "^(?:" + "|".join(
            "".join("[" + char + char.upper() + "]" for char in name) for name in _COLOR_NAMES
        ) + ")$",
    },
)
_FRAME = _either(_NUMBER, {
    "type": "string",
    "pattern": r"^\s*(?:[Ff][Ii][Rr][Ss][Tt]|[Ll][Aa][Ss][Tt]|[+-]?(?:\d+\.?\d*|\.\d+)(?:[Ee][+-]?\d+)?)\s*$",
})

_BRIDGE = {
    "max_tools.operations.animation_set_key": {"value": _dependent("the animated Max attribute")},
    "max_tools.operations.workflow_inspect_modifier_asset": {
        "animation_value": _dependent("the animated Max attribute"),
    },
    "max_tools.operations.inspect_material": {"color": _VECTOR},
    "ai_studio.blender.generated.script_run": {"code": _NAME},
    "ai_studio.blender.generated.scene_select": {"objects": _SELECTION},
    "ai_studio.blender.generated.blender_export_fbx": {"output_path": _NAME},
    "blender_tools.cache_phase.inspect_cache_phases": _CACHE_SCOPE,
    "blender_tools.cache_phase.apply_cache_phases": {**_CACHE_SCOPE, "expected_context_fingerprint": _CONTEXT_HASH},
    "blender_tools.visibility_driver.inspect_mask_visibility_driver": _MASK,
    "blender_tools.visibility_driver.set_mask_visibility_driver": {**_MASK, "expected_context_fingerprint": _CONTEXT_HASH},
    "gimp.command.convert_image_format_batch": {"files": _NAMES},
    "gimp.command.inspect_conversions": {"files": _NAMES},
    "gimp.command.pack_pbr_channels": _CHANNEL_PATHS,
    "gimp.command.inspect_packed_channels": _CHANNEL_PATHS,
    "gimp.command.script_run": {"code": _NAME},
    "godot.command.scene.select_node": {"node_path": _NAME},
    "godot.command.scene.set_transform": {
        "node_path": _NAME, "position": _VECTOR, "rotation_degrees": _VECTOR, "scale": _VECTOR,
    },
    "godot.command.scene.inspect_selection": {"node_path": _NAME},
    "godot.command.scene.inspect_transform": {"node_path": _NAME},
    "houdini_tools.operations.node_set_parm": {
        "value": _either(
            {"type": "boolean"}, _NUMBER,
            {"type": "string", "not": {"pattern": r"`|\$[a-zA-Z0-9_{]"}},
        ),
    },
    "ai_studio.maya.generated.navigation_open_panel": {"panel": _NAME},
    "ai_studio.maya.generated.scene_select": {"objects": _SELECTION},
    "ai_studio.maya.generated.scene_move": {"objects": _SELECTION, "translation": _VECTOR},
    "ai_studio.maya.generated.scene_create_control": {"position": _VECTOR},
    "ai_studio.maya.generated.node_connect_attr": {"source_attr": _NAME, "destination_attr": _NAME},
    "ai_studio.maya.generated.node_disconnect_attr": {"source_attr": _NAME, "destination_attr": _NAME},
    "ai_studio.maya.generated.constraints_create": {"constraint_type": _NAME, "targets": _SELECTION, "driven": _NAME},
    "ai_studio.maya.generated.material_create": {"material_name": _NAME, "color": _MAYA_COLOR},
    "ai_studio.maya.generated.material_assign": {"material_name": _NAME},
    "ai_studio.maya.generated.material_set_color": {"material_name": _NAME, "color": _MAYA_COLOR},
    "ai_studio.maya.generated.skin_bind": {"mesh": _NAME, "influences": _SELECTION},
    "ai_studio.maya.generated.skin_add_influence": {"mesh": _NAME, "influence": _NAME},
    "ai_studio.maya.generated.skin_remove_influence": {"mesh": _NAME, "influence": _NAME},
    "ai_studio.maya.generated.script_run": {"code": _NAME},
    "ai_studio.maya.generated.tool_call": {"function": _NAME},
    "ai_studio.maya.generated.modeling_create_primitive": {"primitive_type": _NAME},
    "maya_tools.construction_history.inspect_pipe_radius": {"object_name": _NAME, "radius": _NUMBER},
    "maya_tools.operation_readback.inspect_key": {"frame": _FRAME},
    "maya_tools.operation_readback.inspect_shader": {"color": _MAYA_COLOR},
    "photoshop.command.batch_play": {"descriptor": _OBJECT},
    "unity.command.assets.import_fbx": {"filepath": _NAME},
    "unity.command.prefab.create": {"gameobject_name": _NAME},
    "unity.command.material.create": {"material_name": _NAME},
    "unity.command.material.assign": {"gameobject_name": _NAME, "material_path": _NAME},
    "unity.command.scene.add_prefab": {"prefab_path": _NAME},
    "unity.command.workflow.inspect_prefab_asset": {
        "model_path": _NAME, "material_path": _NAME, "prefab_path": _NAME, "instance_name": _NAME,
    },
    "unity.command.assets.inspect_import": {"filepath": _NAME},
    "unity.command.material.inspect": {"material_name": _NAME},
    "unity.command.material.inspect_assignment": {"gameobject_name": _NAME, "material_path": _NAME},
    "unity.command.prefab.inspect_source": {"gameobject_name": _NAME},
    "unity.command.scene.inspect_instance": {"prefab_path": _NAME},
}

# TCEditorAPI forwards these values to asset-specific properties. A serialized
# property value is legal here, but its concrete property type is not fixed.
_OCEAN = {"ocean": _native("ocean surface with its simulation methods")}
_RIG = {"rig_graph": _native("rig graph with its live joints or animation state")}
_CHANNEL = {"value": _dependent("the selected sequence channel")}
_CALLBACKS = {
    "progress_callback": _native("progress callback", optional=True),
    "cancellation_event": _native("cancellation event", optional=True),
}
_GARDEN = {
    "add_control_rig_element": {"default_value": _dependent("the added control's value type")},
    "inject_native_play_input": {"value": _dependent("the selected input action")},
    "audit_launch_readiness": {"cancel_requested": _native("cancellation callback", optional=True)},
    "ingest_source_asset": _CALLBACKS,
    "qualify_dcc_release": _CALLBACKS,
    "create_procedural_graph": {"graph": _native("ProceduralGraph", optional=True)},
    "add_ocean_wake": _OCEAN,
    "generate_ocean_patch": _OCEAN,
    "sample_ocean_surface": _OCEAN,
    "apply_animation_assist": _RIG,
    "apply_animation_inbetweens": _RIG,
    "apply_temporal_animation_frames": _RIG,
    "generate_runtime_ragdoll": _RIG,
    "undo_animation_assist": _RIG,
    "add_sequence_key": _CHANNEL,
    "sequence_key": _CHANNEL,
    **{name: {"value": _dependent("the selected editor asset's property or parameter")} for name in (
        "set_control_rig_default", "set_control_rig_property", "set_effect_emitter_property",
        "set_effect_module_input", "set_effect_renderer_property", "set_effect_user_parameter",
        "set_motion_matching_database_property", "set_physics_body_property",
        "set_physics_constraint_property", "set_physics_profile_property", "set_retarget_profile_property",
    )},
}

# Unreal's Python wrappers and reflected AIStudioBridgeLibrary signatures.
_STATE_MACHINE = {"state_machine_name": _NAME}
_STATE = {**_STATE_MACHINE, "state_name": _NAME}
_TRANSITION = {"from_state": _NAME, "to_state": _NAME}
_RULE = {**_STATE_MACHINE, **_TRANSITION, "rule_expression": _NAME}
_BINDING = {"binding_name": _NAME, "actor_name": _NAME}
_PROPERTY = {"property_name": _NAME}
_REFLECTED = {**_PROPERTY, "value": _dependent("the reflected Unreal property")}
_NIAGARA = {"value": _dependent("the target Niagara parameter or property")}
_FRAME_NUMBER = {"type": "integer", "minimum": 0}
_FLOAT_KEY = _either(
    _fields(frame=_FRAME_NUMBER, value=_NUMBER),
    {"type": "array", "minItems": 2, "maxItems": 2, "prefixItems": [_FRAME_NUMBER, _NUMBER]},
)
_UNREAL = {
    "animation.add_state_machine": _STATE_MACHINE,
    "animation.add_state": _STATE,
    "animation.add_transition_rule": _RULE,
    "animation.wire_state_machine_to_output_pose": _STATE_MACHINE,
    "animation.synthesize_transition_rule_expression": _RULE,
    "animation.delete_state_from_state_machine": _STATE,
    "animation.delete_state_transition": _TRANSITION,
    "animation.retarget_imported_animations_if_needed": {"compatibility_report": _either(_OBJECT, _NAME)},
    "animation.add_anim_notify": {"notify_name": _NAME},
    "animation.get_state_machine_graph": _STATE_MACHINE,
    "animation.rename_state": {**_STATE_MACHINE, "old_state_name": _NAME, "new_state_name": _NAME},
    "animation.set_state_transition_rule": {**_TRANSITION, "condition_rule": _NAME},
    "animation.set_slot_animation": {"slot_name": _NAME},
    "navigation.open_window": {"window_name": _NAME},
    "niagara.set_user_parameter": _NIAGARA,
    "niagara.set_renderer_property": _NIAGARA,
    "niagara.set_module_input": _NIAGARA,
    "niagara.set_emitter_property": _NIAGARA,
    "niagara.add_to_level": {"location": _VECTOR},
    "gameplay.prototype_from_template": {"template": _NAME},
    "gameplay.create_gameplay_ability": {"ability_name": _NAME},
    "runtime.inject_key": {"key_name": _NAME},
    "runtime.inspect_actor_state": {"actor_name": _NAME},
    "level.select_actors_by_query": {"query": _SELECTION},
    "level.place_player_pawn": {
        "label": {"type": "string", "pattern": "^[A-Za-z0-9_][A-Za-z0-9_ -]{0,63}$"},
        "location": {**_VECTOR, "items": {**_NUMBER, "minimum": -1e7, "maximum": 1e7}},
    },
    "blueprint.set_property": _REFLECTED,
    "blueprint.add_node_to_graph": {"graph_name": _NAME, "node_class": _NAME},
    "blueprint.open_graph": {"graph_name": _NAME},
    "blueprint.open_function": {"function_name": _NAME},
    "blueprint.probe_node_action": {"graph_name": _NAME, "palette_action": _NAME},
    "blueprint.set_breakpoint": {"node_name": _NAME},
    "blueprint_variables.add_variables_to_blueprint": {"variable_names": _array(_NAME)},
    "assets.set_reflected_property": _REFLECTED,
    "assets.inspect_array_reference": _PROPERTY,
    "assets.array_add_object_reference": _PROPERTY,
    "assets.array_remove_object_reference": _PROPERTY,
    "data_tables.create_from_rows": {
        "rows": _array(_either(_fields(Name=_NAME), _fields(name=_NAME)), minItems=1),
    },
    "pcg.apply_graph_spec": {"nodes": _array(_fields(id=_NAME, settings_class=_NAME), minItems=1), "edges": _RECORDS},
    "metasound.create_source_from_spec": {"nodes": _RECORDS, "connections": _RECORDS},
    "blackboard.set_schema": {"keys": _array(_fields(name=_NAME, type=_NAME))},
    "widget.author_from_spec": {"widgets": _either(_OBJECT, _RECORDS)},
    "behavior_tree.author_wait_graph": {"composite_type": _NAME, "wait_seconds": _array(_NUMBER)},
    "behavior_tree.author_task_graph": {"tasks": _array(_fields(type=_NAME))},
    "sequencer_binding.preview_actor_binding_repair": _BINDING,
    "sequencer_binding.repair_actor_binding": {**_BINDING, "expected_context_fingerprint": _CONTEXT_HASH},
    "sequencer.delete_track": {"track_name": _NAME},
    "sequencer.inspect_character_handoff": {"binding_name": _NAME},
    "sequencer.create_float_track": {"track_name": _NAME, "keys": _array(_FLOAT_KEY, minItems=1)},
    "project.rename_symbol": {"old_name": _NAME, "new_name": _NAME},
    "project.find_references": {"target_name": _NAME},
    "retarget.add_ik_chain": {"chain_name": _NAME, "start_bone": _NAME, "end_bone": _NAME},
    "retarget.set_chain_mapping": {"source_chain": _NAME, "target_chain": _NAME},
    "retarget.set_profile_property": {"profile_name": _NAME, **_REFLECTED},
    "control_rig.rename_control": {"old_name": _NAME, "new_name": _NAME},
    "control_rig.add_rig_element": {"element_name": _NAME, "element_type": _NAME},
    "control_rig.connect_rig_nodes": {"source_node": _NAME, "source_pin": _NAME, "target_node": _NAME, "target_pin": _NAME},
    "control_rig.build_modular_fk_control_rig": {
        "skeletal_mesh_name": _NAME, "rig_name": _NAME, "joint_map": _OBJECT,
    },
    "motion_matching.set_database_property": {"value": _dependent("the selected database property")},
    "sequence_importer.retry_failed_cinematic_sequence_from_json": {
        "previous_result": {"type": "object", "properties": {"failed": _RECORDS}},
    },
    "sequence_importer.render_level_sequence": {"output_directory": _NAME},
    "unreal_project_data.get_unreal_install_path": {"engine_version": _NAME},
}
_PARAMETERS = {
    **_BRIDGE,
    **{"unreal_tools." + name: fields for name, fields in _UNREAL.items()},
    **{"tech_connector.services.engine_editor_operation_service.call_" + name: fields
       for name, fields in _GARDEN.items()},
    "unreal.AIStudioBridgeLibrary.qualify_pose_search_decisions": {"query_pose_indices": _array(_INTEGER)},
    "unreal.AIStudioBridgeLibrary.sample_animation_pose": {"normalized_time": _NUMBER, "bone_names": _array(_NAME)},
}


def complete_argument_schema(operation, schema):
    """Fill undeclared slots only, preserving unions, defaults and existing restrictions."""
    specifications = _PARAMETERS.get(getattr(operation, "function", None))
    if not specifications:
        return schema
    properties = schema.get("properties", {})
    replacements = {}
    optional = getattr(operation, "optional", {})
    for name, constraint in specifications.items():
        current = properties.get(name)
        if not isinstance(current, dict) or current.keys() - {"default", "description", "title", "examples"}:
            continue
        if (name in optional and optional[name] is None and constraint.get("type") != "null"
                and "x-tc-validation" not in constraint):
            constraint = _either(constraint, {"type": "null"})
        replacements[name] = {**deepcopy(constraint), **current}
    if not replacements:
        return schema
    return {**schema, "properties": {**properties, **replacements}}
