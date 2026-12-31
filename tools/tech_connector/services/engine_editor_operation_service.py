"""Expose the existing native editor contract to the shared action planner.

Catalog discovery parses the declared contract without opening databases,
starting the renderer, or importing the editor's heavy production services.
"""
from __future__ import annotations

import ast
import copy
import re
import sqlite3
from functools import lru_cache
from contextlib import closing
from pathlib import Path


_SOURCE = Path(__file__).resolve().parents[1] / "game_engine/assets/editor_python_api.py"
# Audited computations on detached arguments. Keep this explicit: other
# static APIs can train models, write caches or alter a live rig graph.
_DETACHED_CATALOGS = frozenset({
    "audit_game_template_parity", "available_game_quality_profiles", "available_game_templates", "preview_game_template",
    "describe_gameplay_graph_operation", "gameplay_graph_operation_catalog",
    "get_device_template_target_contract", "get_ground_response_presets", "material_presets", "describe_material_surfaces", "probe_gameplay_graph_operation",
    "check_material_shader", "verify_material_mask_gpu", "sample_wave_surface",
    "shader_backend_capabilities",
})
_DETACHED_CALCULATIONS = frozenset({
    "inspect_3d_generation_options", "inspect_character_template",
    "bundled_temporal_animation_model",
    "build_animation_environment_mesh", "build_facial_dcc_application_plan",
    "build_facial_dcc_transfer_package", "calibrate_facial_corrective_joint_rig",
    "character_surface_material_profile", "compile_character_surface_bindings",
    "compile_facial_evaluation_plan", "create_viseme_curves", "evaluate_character_surface_material_profile",
    "evaluate_eye_gaze_controls", "evaluate_eye_pupil_adaptation", "evaluate_facial_corrective_joint_rig",
    "evaluate_facial_performance", "evaluate_facial_wrinkles", "evaluate_facs_facial_rig",
    "evaluate_generated_animation", "evaluate_pose_space_deformer", "evaluate_viseme_curves",
    "facial_corrective_joint_catalog", "facial_expression_controls", "facs_transfer_contract",
    "generate_animation_inbetweens", "generate_temporal_animation_frames", "plan_character_surface_bindings",
    "preflight_level_sequence_interchange", "preview_animation_assist", "preview_learned_animation_pose",
    "resolve_character_surface_material_lod", "resolve_facial_control_interactions", "sequence_binding",
    "sequence_folder", "sequence_from_unity", "sequence_from_unreal", "sequence_level_blend",
    "sequence_key", "sequence_section", "sequence_to_unity", "sequence_to_unreal", "sequence_track",
    "solve_animation_environment_collisions", "solve_animation_geometry_contacts",
    "solve_animation_interactions", "solve_animation_prop_constraints", "solve_eye_gaze", "solve_tongue",
    "solve_tongue_oral_contact", "validate_character_surface_bindings",
    "validate_character_surface_material_profile", "validate_facial_dcc_transfer_package",
    "verify_facial_dcc_readback",
})
# Pure project lookups. Run these against a read-only database transaction
# so a regression cannot silently write through a declared observer.
_PROJECT_INSPECTORS = frozenset({
    "scientific_volume_from_mesh", "available_scientific_simulations", "inspect_scientific_simulation", "evaluate_scientific_simulation",
    "preflight_game_distribution", "inspect_effect_execution",
    "evaluate_gameplay_boolean_gate",
    "preview_character_rig", "evaluate_character_pose", "match_character_limb",
    "inspect_figure", "preview_figure_rig",
    # Catalogs and stored documents only. Live debug sessions share a
    # process-wide recorder, and source control queries can start subprocesses.
    "asset_conversion_coverage", "engine_conversion_coverage", "capability_report",
    "build_corrective_transfer_package", "build_facial_asset_transfer_package", "export_rig_document",
    "assess_unreal_parity", "game_project_name_availability", "available_game_project_name",
    "plan_bulk_asset_operation", "create_ocean_surface",
    "competitive_readiness_report", "content_browser_collections", "content_browser_reference_health",
    "content_browser_search_help", "procedural_operation_catalog",
    "inspect_imported_animation_pipeline", "report_animation_pipeline_assets",
    "resolve_animation_target", "validate_native_character_montages",
    "evaluate_template_playtests", "evaluate_combat_playtests",
    "asset_dependency_graph", "asset_revision_history", "plan_asset_reference_replacement",
    "material_graph_statistics", "material_finish", "sample_material_animation", "effect_module_inputs", "gameplay_compile_errors", "input_map_audit",
    "inspect_static_mesh_runtime", "inspect_video_runtime", "inspect_font_runtime", "level_sequence_render_jobs",
    "execute_static_mesh_runtime", "execute_video_runtime", "execute_font_runtime",
    "plan_geometry_optimization", "plan_navigation_rebuild", "procedural_execution_plan",
    "procedural_native_document", "query_navigation_path", "world_asset_visualization",
    "inspect_native_authority_flow",
    "inspect_saved_assignment", "inspect_saved_edit", "inspect_level_change", "level_actors", "selected_level_actors", "resolve_level_actor",
    # Only document validators, previews and calculations with no play session,
    # report, cook, model inference service or authoring side effects.
    "evaluate_animation_controller", "evaluate_blend_space", "evaluate_level_sequence", "preview_ai_effect",
    "preview_ai_effect_media", "preview_audio_mix", "preview_audio_production_asset", "preview_combat_hit",
    "preview_combat_hit_volumes", "preview_crowd_steering", "preview_gameplay_system_asset",
    "preview_media_production_asset", "preview_skeleton_pose_update", "preview_spatial_audio",
    "preview_ui_2d_asset", "preview_ui_document", "preview_world_asset", "validate_animation_asset",
    "validate_animation_production_asset", "validate_audio_asset", "validate_audio_production_asset",
    "validate_behavior_graph", "validate_canonical_geometry", "validate_character_asset", "validate_cloth",
    "validate_effect_system", "validate_gameplay_class", "validate_gameplay_foundation_asset",
    "validate_geometry_optimization", "validate_groom", "validate_image_project", "validate_level_sequence",
    "validate_locomotion_controller", "validate_media_production_asset", "validate_physics",
    "validate_physics_product", "validate_pipeline_asset", "validate_prefab", "validate_procedural_graph",
    "validate_rendering_asset", "validate_rig_asset", "validate_shader_graph", "validate_simulation_asset",
    "validate_source_asset", "validate_stamina_feature", "validate_ui_2d_asset", "validate_ui_document",
    "validate_world_asset",
    "animation_properties", "audio_clip_settings", "control_rig_controls", "effect_debugger_capabilities",
    "effect_emitters", "effect_module_library", "effect_presets", "effect_properties", "estimate_effect_cost",
    "facs_control_catalog", "find_compatible_animation_assets", "find_project_references",
    "first_class_rig_properties", "get_animation_state_machine", "inspect_bone_hierarchy",
    "inspect_data_table", "inspect_effect_particles", "inspect_ik_retargeter", "inspect_ik_rig",
    "inspect_retarget_asset", "inspect_skeletal_bones", "inspect_skeletal_sockets", "inspect_sound_cue",
    "list_native_maps", "list_physics_profiles", "list_skeletal_import_targets", "physics_bodies",
    "physics_constraints", "resolve_data_schema", "resolve_gameplay_class", "resolve_prefab",
    "texture_import_settings", "ui_focus_order",
})

# These are inspected readbacks. Every other public operation conservatively
# requires edit permission, including validators that can cook/write products.
OBSERVERS = _DETACHED_CATALOGS | _DETACHED_CALCULATIONS | _PROJECT_INSPECTORS | frozenset({
    "inspect_gameplay_development_context", "inspect_character_distance_lods",
    "inspect_persisted_properties", "inspect_collection_entry", "inspect_saved_member", "inspect_array_reference", "inspect_cooked_product", "inspect_authored_asset", "inspect_asset_reflection", "get_canonical_geometry", "get_world_asset", "get_procedural_graph",
    "preview_chunk_persistence", "preview_sideview_water", "preview_room_layout", "preview_grid_path", "preview_dynamic_grid_obstacles", "preview_dungeon_corridors", "preview_waypoint_progress", "preview_projected_grid_route", "preview_grid_meeting_point", "preview_grid_pursuit", "preview_portal_navigation", "preview_cooperative_navigation", "preview_rpg_pacing", "preview_streamed_rivers", "preview_continuous_reach", "preview_pose_reader", "properties", "get_pipeline_asset", "get_rendering_asset",
    "get_animation_production_asset", "inspect_motion_matching_database", "resolve_material",
    "get_simulation_asset", "get_physics_product", "get_gameplay_system_asset",
    "get_level_sequence", "get_ui_2d_asset", "get_audio_production_asset", "get_media_production_asset",
    "validate_gameplay_system_asset", "validate_material", "inspect_playable_world", "inspect_level_runtime_replay", "inspect_spatial_game", "project_snapshot",
})


def _parameter_schema(annotation):
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        try:
            return _parameter_schema(ast.parse(annotation.value, mode='eval').body)
        except SyntaxError:
            return {}
    if isinstance(annotation, ast.BinOp) and isinstance(annotation.op, ast.BitOr):
        left, right = _parameter_schema(annotation.left), _parameter_schema(annotation.right)
        if not left.get('type') or not right.get('type'):
            return {}
        kinds = [kind for schema in (left, right) for kind in
                 ([schema["type"]] if isinstance(schema.get("type"), str) else schema.get("type") or [])]
        return {**left, **right, "type":list(dict.fromkeys(kinds))} if kinds else {}
    if isinstance(annotation, ast.Constant) and annotation.value is None:
        return {"type":"null"}
    if isinstance(annotation, ast.Subscript):
        name = ast.unparse(annotation.value).rsplit(".", 1)[-1]
        if name in {"Mapping", "MutableMapping", "dict", "Dict"}:
            return {"type":"object"}
        if name in {"list", "List", "tuple", "Tuple", "Sequence", "Iterable"}:
            if isinstance(annotation.slice, ast.Tuple):
                members = annotation.slice.elts
                if len(members) == 2 and isinstance(members[1], ast.Constant) and members[1].value is Ellipsis:
                    return {"type":"array", "items":_parameter_schema(members[0])}
                return {"type":"array", "prefixItems":[_parameter_schema(member) for member in members],
                        "minItems":len(members), "maxItems":len(members)}
            return {"type":"array", "items":_parameter_schema(annotation.slice)}
        if name == "Optional":
            inner = _parameter_schema(annotation.slice)
            kinds = inner.get("type") if isinstance(inner.get("type"), list) else [inner.get("type")]
            return {**inner,"type":list(dict.fromkeys([*kinds, "null"]))} if inner.get("type") else {}
    if isinstance(annotation, ast.Name):
        kind = {"str":"string", "int":"integer", "float":"number", "bool":"boolean",
                "dict":"object", "list":"array", "Path":"string", "PurePath":"string"}.get(annotation.id)
        return {"type":kind} if kind else {}
    if isinstance(annotation, ast.Attribute) and annotation.attr in {'Path', 'PurePath'}:
        return {'type':'string'}
    return {}


def _asset_domains(method):
    """Use the actual API's direct service delegation as type evidence.

    Only infer the primary asset_id, never secondary IDs (a material may
    reference a texture). Do not guess for ambiguous or indirect wrappers.
    """
    returns = [node.value for node in method.body if isinstance(node, ast.Return)]
    if len(returns) != 1:
        return {}
    call = returns[0]
    if isinstance(call, ast.ListComp) and len(call.generators) == 1:
        call = call.generators[0].iter
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
        return {}
    owner = call.func.value
    if not (isinstance(owner, ast.Attribute) and isinstance(owner.value, ast.Name)
            and owner.value.id == "self"):
        return {}
    if call.func.attr == "create" and method.name.startswith("create_"):
        return {"produces_asset_domain": owner.attr}
    if (call.func.attr in {"properties", "validate", "update", "execute", "preview"}
            and call.args and isinstance(call.args[0], ast.Name) and call.args[0].id == "asset_id"):
        fields = {"requires_asset_domain": owner.attr}
        if (call.func.attr == "properties" and len(call.args) == 1 and not call.keywords
                and call is returns[0] and len(method.body) == 1):
            fields["direct_property_reader"] = True
        return fields
    return {}


# Audited service methods whose successful create() returns the asset
# operations receipt unchanged. A name starting with create_ alone is
# insufficient (other methods return lists, previews or specialist receipts).
_RECEIPT_SERVICES = frozenset({
    "animation_production", "audio_production", "behavior_graphs", "canonical_geometry",
    "effects", "gameplay_classes", "gameplay_systems", "image_projects", "media_production",
    "physics_products", "pipeline_assets", "procedural", "rendering_assets", "rig_assets",
    "sequence", "simulation_assets", "ui_2d_assets", "ui_documents", "world",
})
_RECEIPT_METHODS = {
    "assets": {"create_asset"},
    "animation": {"create_blend_space", "create_clip", "create_controller", "create_mask"},
    "audio": {"create_attenuation", "create_mixer", "create_reverb", "create_sound_cue"},
    "gameplay": {"create_character_definition", "create_component_archetype", "create_data_asset",
                 "create_data_table", "create_enum", "create_project_settings", "create_schema", "create_struct"},
    "materials": {"create_instance", "create_material"},
    "prefabs": {"create_from_entities", "create_variant"},
    "source_assets": {"create_dependency_manifest", "create_publish_package", "create_reference",
                      "create_variant_set"},
}


def _returned_asset_creation(method):
    """Trust only a single return, optionally through a single-assignment receipt."""
    if not method.name.startswith("create_"):
        return None
    returns = [node for node in ast.walk(method) if isinstance(node, ast.Return)]
    if len(returns) != 1 or returns[0] not in method.body:
        return None
    call = returns[0].value
    if isinstance(call, ast.Name):
        stores = [node for node in ast.walk(method) if isinstance(node, ast.Name)
                  and node.id == call.id and isinstance(node.ctx, (ast.Store, ast.Del))]
        if len(stores) != 1:
            return None
        call = next((s.value for s in method.body if isinstance(s, ast.Assign) and s.targets == stores), None)
    if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
        owner = call.func.value
        if (isinstance(owner, ast.Attribute) and isinstance(owner.value, ast.Name)
                and owner.value.id == "self"
                and (call.func.attr in _RECEIPT_METHODS.get(owner.attr, ())
                     or (owner.attr in _RECEIPT_SERVICES and call.func.attr == "create"))):
            return call
    return None


def _asset_type_evidence(method, methods, depth=0):
    """Extract literal asset types from returns and mandatory editor guards.

    Only follow direct control flow. Conditional calls and secondary inputs
    cannot establish a contract for an operation's primary asset_id.
    """
    result = {}
    if creation := _returned_asset_creation(method):
        result["result_fields"] = ["asset_id"]
        if (creation.func.attr in {"create", "create_asset"} and creation.args and isinstance(creation.args[0], ast.Constant)
                and isinstance(creation.args[0].value, str) and creation.args[0].value.startswith("tc.")):
            result["produces_asset_type"] = creation.args[0].value
    if not any(arg.arg == "asset_id" for arg in method.args.args):
        return result
    records = set()
    for statement in method.body:
        if isinstance(statement, ast.If):
            if not statement.body or not isinstance(statement.body[0], ast.Raise):
                break
            test = statement.test
            tests = test.values if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or) else [test]
            for condition in tests:
                if (not isinstance(condition, ast.Compare) or len(condition.ops) != 1
                        or not isinstance(condition.left, ast.Attribute)
                        or condition.left.attr != "asset_type" or not isinstance(condition.left.value, ast.Name)
                        or condition.left.value.id not in records):
                    continue
                try:
                    types = ast.literal_eval(condition.comparators[0])
                except (ValueError, TypeError):
                    continue
                if isinstance(condition.ops[0], ast.NotEq):
                    types = [types]
                elif not isinstance(condition.ops[0], ast.NotIn):
                    continue
                if isinstance(types, (list, set, tuple)) and types and all(
                        isinstance(t, str) and t.startswith("tc.") for t in types):
                    result["requires_asset_types"] = sorted(types)
            continue
        if not isinstance(statement, (ast.Assign, ast.Expr, ast.Return)):
            break
        target = None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
            target = statement.targets[0].id
            records.discard(target)
        call = statement.value
        if not isinstance(call, ast.Call) or not call.args or not isinstance(call.func, ast.Attribute):
            continue
        first = call.args[0]
        if isinstance(first, ast.Name) and first.id == "asset_id":
            if target and ast.unparse(call.func) == "self.database.asset":
                records.add(target)
            elif (depth < 2 and isinstance(call.func.value, ast.Name) and call.func.value.id == "self"
                  and call.func.attr.startswith("_") and (helper := methods.get(call.func.attr))
                  and [arg.arg for arg in helper.args.args[:2]] == ["self", "asset_id"]):
                required = _asset_type_evidence(helper, methods, depth+1).get("requires_asset_types")
                if required:
                    result["requires_asset_types"] = required
    return result


def asset_reference_mismatch(source, destination, *, type_id=None, parameter="asset_id"):
    """Check cross-action references using cached registry metadata only."""
    rows = _descriptions(_SOURCE.stat().st_mtime_ns)
    origin = rows.get(str(source).removeprefix("editor."), {}).get("domains", {})
    consumer = rows.get(str(destination).removeprefix("editor."), {}).get("domains", {})
    if parameter != "asset_id":
        # Secondary fields carry their own types. Never apply the primary
        # asset's constraints to every ID (e.g. an effect on a level).
        allowed = consumer.get("input_asset_types", {}).get(parameter)
        if not allowed:
            return ""
        consumer = {"requires_asset_types": allowed}
    return asset_contract_mismatch(source, destination, origin, consumer, type_id=type_id)


def asset_contract_mismatch(source, destination, origin, consumer, *, type_id=None):
    """Unknown types stay available. Only explicit producer/consumer conflicts count."""
    provided = origin.get("produces_asset_domain")
    required = consumer.get("requires_asset_domain")
    from tech_connector.game_engine.assets.asset_family_types import FACTORY_TYPES
    family = FACTORY_TYPES.get(provided)
    actual = origin.get("produces_asset_type") or (type_id if source == "editor.create_asset" or family else None)
    accepted = consumer.get("requires_asset_types")
    if isinstance(actual, str) and accepted and actual not in accepted:
        return (f"{destination} accepts {', '.join(accepted)}. {source} produces {actual}. "
                "Check the producer and use its registered inspector for readback.")
    if not actual and family and accepted and family.isdisjoint(accepted):
        return f"{destination} needs {', '.join(accepted)}. {source} cannot produce that asset type."
    if provided and required and provided != required:
        return (f"{destination} requires a {required} asset, but {source} produces a {provided} asset. "
                f"Select the {provided} reader or validator for this output.")
    return ""


_GAMEPLAY_CLASS_CHECKS = (
    "editor.inspect_gameplay_development_context", "editor.validate_gameplay_class",
    "editor.compile_gameplay_class", "editor.gameplay_compile_errors",
)
_WORLD_CHECKS = ("editor.inspect_playable_world", "editor.inspect_level_runtime_replay")


@lru_cache(maxsize=1)
def _descriptions(stamp):
    from tech_connector.game_engine.assets.asset_family_types import FACTORY_TYPES
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8-sig"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "TCEditorAPI")
    methods = {node.name: node for node in cls.body if isinstance(node, ast.FunctionDef)}
    contract = next(node.value for node in methods["capability_contract"].body if isinstance(node, ast.Return))
    groups = {}
    for key, value in zip(contract.keys, contract.values):
        if isinstance(key, ast.Constant) and str(key.value).endswith("_operations"):
            members = ast.literal_eval(value)
            for name in members:
                groups.setdefault(name, []).append(key.value)
    rows = {}
    # Stable ordering matters across workers. Unranked workflow operations
    # receive compact IDs in registry order, including during plan repair.
    for name in sorted(groups):
        method = methods.get(name)
        if not method:
            continue
        required, optional, parameters = [], {}, {}
        args = list(method.args.args)
        if args and args[0].arg in {"self", "cls"}:
            args = args[1:]
        defaults = [None] * (len(args) - len(method.args.defaults)) + list(method.args.defaults)
        for arg, default in [*zip(args, defaults), *zip(method.args.kwonlyargs, method.args.kw_defaults)]:
            parameters[arg.arg] = _parameter_schema(arg.annotation)
            if default is None:
                required.append(arg.arg)
            else:
                try:
                    optional[arg.arg] = ast.literal_eval(default)
                    parameters[arg.arg]['default'] = copy.deepcopy(optional[arg.arg])
                except (ValueError, TypeError):
                    # Omit computed defaults at execution; the real API owns them.
                    optional[arg.arg] = None
        rows[name] = {"required":required, "optional":optional,
                      "capability_groups":groups.get(name, []),
                      "domains":{**_asset_domains(method), **_asset_type_evidence(method, methods)},
                      "description":ast.get_docstring(method) or name.replace("_", " "),
                      "parameters": parameters,
                      "var_keyword":bool(method.args.kwarg)}
        domain = rows[name]["domains"]
        allowed = FACTORY_TYPES.get(domain.get("produces_asset_domain"))
        if allowed and "type_id" in parameters:
            parameters["type_id"]["enum"] = sorted(allowed)
        # Only explicit, typed dependencies can receive a native receipt.
        # Logical IDs such as item_id and display names stay literal.
        targets = {}
        if "level_asset_id" in parameters:
            targets["level_asset_id"] = ["tc.level"]
            parameters["level_asset_id"]["description"] = "An existing tc.level ID or a level output from an earlier action."
        if "skeleton_asset_id" in parameters:
            targets["skeleton_asset_id"] = ["tc.skeleton"]
        if name == "create_motion_matching_database":
            targets["schema_asset_id"] = ["tc.motion_matching_schema"]
        if name == "create_gameplay_class":
            domain.update(
                produces_asset_type="tc.gameplay_class",
                authoring_subjects=["Gameplay Class"],
                related_operations=["editor.add_gameplay_component", "editor.apply_gameplay_graph_spec",
                                    "editor.set_gameplay_boolean_expression", "editor.evaluate_gameplay_boolean_gate",
                                    *_GAMEPLAY_CLASS_CHECKS],
            )
        if name in {"apply_gameplay_graph_spec", "set_gameplay_boolean_expression", "evaluate_gameplay_boolean_gate",
                    "inspect_gameplay_development_context", "compile_gameplay_class", "gameplay_compile_errors"}:
            targets["asset_id"] = ["tc.gameplay_class"]
            domain["requires_asset_types"] = targets["asset_id"]
        if name in {"create_material", "import_material_bundle", "create_material_from_spec", "create_parameterized_pbr_material"}:
            domain["produces_asset_type"] = "tc.material"
        if name == "apply_material_to_level_actors":
            targets["material_asset_id"] = ["tc.material", "tc.material_instance"]
        if name == "create_material_instance":
            targets["parent_material_id"] = ["tc.material", "tc.material_instance"]
            domain["produces_asset_type"] = "tc.material_instance"
        if name in {"resolve_material", "material_finish", "set_material_layers", "set_material_animation", "sample_material_animation", "bake_material_textures", "validate_material", "cook_material"}:
            domain["requires_asset_types"] = ["tc.material", "tc.material_instance"]
        if targets:
            domain["input_asset_types"] = targets
        for parameter in required:
            if parameter in {'name', 'item_id'} or parameter.endswith('asset_id') or parameter in targets:
                if parameters[parameter].get('type') == 'string':
                    parameters[parameter]['minLength'] = 1
        if 'capacity' in parameters:
            parameters['capacity'].update(minimum=1, maximum=4096)
        if 'max_stack' in parameters:
            parameters['max_stack'].update(minimum=1, maximum=2**31-1)
        if name == "preview_game_template":
            parameters["template_id"]["description"] = "Choose a qualified ID from editor.available_game_templates."
            rows[name]["domains"].update(
                result_fields=["entities", "input_bindings", "player_experience", "template_contract"],
                related_operations=["editor.available_game_templates", "editor.create_game_project_from_template"],
            )
        if name == "create_game_project_from_template":
            from dataclasses import fields
            from tech_connector.game_engine.authoring.game_template_catalog import (
                GameTemplateReceipt, available_game_templates,
            )
            catalog = available_game_templates()
            choices = ", ".join(f"{item['qualified_id']} ({item['camera_mode']}, {item['movement_mode']})"
                                for item in catalog)
            parameters["template_id"]["description"] = (
                "Use a qualified ID below, or supply family and variant_id separately. "
                "Built-in camera, movement. plane_2d locks Z. Side cameras use face_travel. "
                "The controller inspects the generated level before edits. Use projected settings to avoid duplicating behavior.")
            parameters["variant_id"]["description"] = "Catalog family/variant (camera, movement): " + choices
            subjects = {item[field] for item in catalog for field in ("template_id","display_name","variant_id")
                        if item[field].lower() not in {"none","blank","standard"}}
            rows[name]["domains"].update(
                planning_catalog={"selector":"template_id", "companions":["variant_id"],
                                  "projection":"starter_world",
                                  "choices":[item["qualified_id"] for item in catalog],
                                  "effects":{item["qualified_id"]:
                                             f"Starter project. Camera: {item['camera_mode']}. Movement: {item['movement_mode']}. "
                                             + ("Depth locked. " if item["movement_mode"] == "plane_2d" else "")
                                             + ("Camera follows sideways. Facing: face_travel. " if item["camera_mode"] == "side" else "")
                                             + "A starter layout does not establish custom objects, spacing or tests."
                                             for item in catalog},
                                  "description":"Choose one qualified catalog ID. Built-in camera and movement: "
                                                + choices + ". plane_2d locks Z. Side cameras use face_travel."},
                authoring_subjects=sorted(subjects | {"game template", "blank project"}),
                related_operations=["editor.available_game_templates", "editor.preview_game_template", "editor.apply_playable_world_part",
                                    "editor.inspect_playable_world", "editor.validate_playable_project",
                                    "editor.inspect_level_runtime_replay"],
                result_fields=[f.name for f in fields(GameTemplateReceipt) if f.name.endswith("_asset_id")],
                creation_identity=["root_folder", "project_name"])
        if name == 'set_level_ground_response':
            from tech_connector.game_engine.runtime.ground_response import ground_response_schema
            parameters["response"].update(ground_response_schema())
            parameters["response"]["description"] = (
                "Preset or overrides. Grip is a multiplier, lifetime is in seconds, depth_m and transfer_m "
                "are in metres, and color uses linear RGB. Use dry to clear tracks.")
            domain["related_operations"] = ["editor.get_ground_response_presets", "editor.inspect_level_change"]
        if name == 'create_effect_system':
            from tech_connector.game_engine.runtime.tc_effect_system_service import effect_preset_names
            parameters["preset"].update(description="Starting effect preset. Valid names: "
                                        + ", ".join(effect_preset_names()))
        if name == 'create_inventory_definition':
            from tech_connector.game_engine.runtime.gameplay_system_runtime_service import (
                INVENTORY_SLOT_DEFINITION_SCHEMA, STORAGE_CELL_SCHEMA,
            )
            parameters["initial_storage"] = {
                "type": "array", "items": copy.deepcopy(STORAGE_CELL_SCHEMA),
                "maxItems": 4096, "x-count-from": "capacity", "x-pad-trailing-nulls": True,
                "x-result-link": {"parameter":"item_asset_id", "producer":"editor.create_item_definition",
                                  "output":"asset_id", "identity":"item_id"},
                "description": "Omit for empty storage. Otherwise provide exactly capacity entries in order. Use null for all "
                "empty cells. item_asset_id is the earlier item creation's asset_id, never its logical name."}
            parameters["assignments"].update(
                description="Named equipment assignments only. Use initial_storage for starting stacks.",
                items={"type": "object", "required": ["slot_id", "asset_id"],
                       "properties": {"slot_id": {"type": "string", "minLength": 1},
                                      "asset_id": {"type": "string", "minLength": 1},
                                      "quantity": {"type": "integer", "minimum": 1}}})
            for parameter in ('slots','quick_slots','ability_slots'):
                parameters[parameter]['items'] = copy.deepcopy(INVENTORY_SLOT_DEFINITION_SCHEMA)
                parameters[parameter]['maxItems'] = 4096
                parameters[parameter]['description'] = 'Optional named equipment/loadout definitions, not storage cells. Omit for a storage-only request; capacity controls storage size.'
        if name == "create_combat_damage_profile":
            from tech_connector.game_engine.runtime.tc_combat_damage_service import GORE_MODES
            parameters["gore_mode"].update(enum=sorted(GORE_MODES),
                description="Saved presentation policy. none disables gore. Runtime policy may override the profile.")
        if name == "create_item_definition":
            parameters["item_id"]["description"] = "Stable logical key, distinct from display name and saved asset ID."
            parameters["max_stack"]["description"] = "Upper limit per stack, independent of the starting quantity."
        if name == "inspect_level_runtime_replay":
            from tech_connector.game_engine.authoring.playable_level_service import MAX_REPLAY_FRAMES, REPLAY_AXES, REPLAY_BUTTONS
            rows[name]["domains"]["observation"] = {
                "kind":"runtime", "replay_from_start":"segments",
                "evidence":"Exercise gameplay with control changes. Each segment holds its inputs for a duration. "
                           "Use one segment per distinct consecutive state, never enumerate frames. "
                           "Inspect state and enable trace_events for transient outcomes."}
            parameters["review_render"]["description"] = (
                "Inspect actual offscreen D3D11 frames, camera and player trajectories, scene contrast "
                "and GPU timings. Windows only. Review flags require interpretation. Slower than simulation alone.")
            parameters["trace_events"]["description"] = (
                "Return events in order for transient changes, up to 256. Check events_truncated. "
                "Use state to confirm outcomes. Hold an axis or any combination of " + ", ".join(REPLAY_BUTTONS) + ".")
            parameters["segments"] = {"type": "array", "minItems": 1, "maxItems": 512,
                "x-tc-run-length":{"duration":"frames","total":MAX_REPLAY_FRAMES,"defaults":{"group": 0, **dict.fromkeys(REPLAY_AXES, 0), **dict.fromkeys(REPLAY_BUTTONS, False)}},
                "items": {
                "description": f"Duration at 60 Hz. x right, y forward. aim_x/aim_y target the cursor. Use group 1–9 to recall or assign. restart aliases reload. At most {MAX_REPLAY_FRAMES} frames total.",
                "type": "object", "required": ["frames"], "additionalProperties": False, "properties": {
                    "frames": {"type": "integer", "minimum": 1, "maximum": MAX_REPLAY_FRAMES},
                    "group": {"type": "integer", "minimum": 0, "maximum": 9},
                    **{key: {"type": "number", "minimum": -1, "maximum": 1} for key in REPLAY_AXES},
                    **{key: {"type": "boolean"} for key in REPLAY_BUTTONS}}}}
        if name == "create_gameplay_graph":
            domain.update(
                authoring_subjects=["gameplay graph", "standalone gameplay program"],
                related_operations=["editor.validate_behavior_graph", "editor.execute_behavior_graph",
                                    "editor.cook_behavior_graph"],
                common="Creates a standalone tc.gameplay_graph from program. Use its asset_id with the behavior "
                       "graph tools. A Gameplay Class event graph and a playable Level use different assets.",
            )
        if name == "apply_gameplay_graph_spec":
            domain.update(
                authoring_subjects=["event graph", "Gameplay Class graph"],
                related_operations=["editor.gameplay_graph_operation_catalog", "editor.describe_gameplay_graph_operation",
                                    "editor.probe_gameplay_graph_operation", "editor.set_gameplay_boolean_expression",
                                    "editor.evaluate_gameplay_boolean_gate", *_GAMEPLAY_CLASS_CHECKS],
                common="Replaces the class event graph. Inspect and preserve the existing nodes and connections "
                       "when extending behavior. Use set_gameplay_boolean_expression for a single Boolean output.",
            )
        if name == "set_gameplay_boolean_expression":
            domain.update(
                authoring_subjects=["Boolean gate", "Boolean expression", "Boolean guard", "Boolean output",
                                    "gameplay function", "game function", "Boolean function"],
                related_operations=["editor.evaluate_gameplay_boolean_gate", "editor.create_gameplay_class",
                                    "editor.apply_gameplay_graph_spec", *_GAMEPLAY_CLASS_CHECKS],
                common="Edits one output on a Gameplay Class. Inspect node_id and declared variables first. "
                       "To add a restriction, use preserve_existing=true and only the additional guard. "
                       "Verify the same node_id as output_path with independent expected cases.",
            )
            parameters["variables"].update(maxItems=6, items={
                "type": "object", "required": ["name"], "additionalProperties": False,
                "properties": {"name": {"type": "string", "minLength": 1}, "default_value": {"type": "boolean"},
                               "instance_editable": {"type": "boolean"}},
            })
        if name == "evaluate_gameplay_boolean_gate":
            parameters["cases"].update(minItems=1, maxItems=64, items={
                "type": "object", "required": ["properties", "expected"], "additionalProperties": False,
                "properties": {"properties": {"type": "object", "additionalProperties": {"type": "boolean"}},
                               "expected": {"type": "boolean"}},
            })
            parameters["output_path"].update(minLength=1, description="Exact output key or dot path under outputs.")
        if name == "create_validation_world":
            domain.update(
                authoring_subjects=["validation level", "test level", "validation world"],
                related_operations=["editor.apply_playable_world_part", *_WORLD_CHECKS],
            )
        if name == "create_spatial_game":
            from tech_connector.services.spatial_game_service import game_design_schema
            parameters["design"] = game_design_schema()
            domain.update(result_fields=["level_asset_id", "design", "path"],
                          related_operations=["editor.inspect_spatial_game", *_WORLD_CHECKS])
        if name == "inspect_spatial_game":
            domain.update(result_fields=["level_asset_id", "design", "path"],
                          observation={"kind": "saved_state", "evidence": "Read saved level rules before replay."})
        if name == "apply_playable_world_part":
            from tech_connector.game_engine.authoring.playable_level_service import playable_patch_schema
            parameters["patch"] = playable_patch_schema()
            domain.update(
                authoring_subjects=["level actor", "playable level", "level runtime graph", "level entity"],
                related_operations=[*_WORLD_CHECKS, "editor.create_validation_world"],
                common="Use a saved level_asset_id. Inspect existing actors and node IDs before edits. "
                       "Inspect the saved change and replay inputs separately to verify behavior.",
            )
            rows[name]["domains"]["inspect_generated_input"] = {
                "parameter": "level_asset_id", "operation": "editor.inspect_playable_world",
                "unique_collections":{"entities":"name", "begin_play":"node_id", "tick":"node_id"},
                "update_collections":{"entities":"transforms"},
                "update_fields_from":{"entities":"transform"},
                "independent_appends":["entities"],
                "payload":"patch",
                "identity": "level_asset_id", "required_fields": ["entity_names", "actors"]}
        if name == "inspect_playable_world":
            rows[name]["domains"]["observation"] = {
                "kind":"saved_state", "evidence":"Inspect stored components and graph definitions only. Does not exercise behavior."}
            rows[name]["domains"]["result_fields"] = [
                "level_asset_id", "path", "entity_names", "actors", "input_bindings",
                "hud_text", "simulation", "begin_play", "tick"]
        if name in {'preview_grid_meeting_point','preview_grid_pursuit'}:
            grid={'type':'array','minItems':1,'maxItems':128,'items':{'type':'string','pattern':'^[.#]{1,128}$'}}
            cell={'type':'array','minItems':2,'maxItems':2,'items':{'type':'integer','minimum':0,'maximum':127}}
            cells={'type':'array','minItems':1,'uniqueItems':True,'items':cell}
            if name == 'preview_grid_meeting_point':
                parameters['grid']=grid
                parameters['goals']={**cells,'maxItems':64}
            else:
                parameters['turns']={'type':'array','minItems':1,'maxItems':16,'items':{
                    'type':'object','required':['grid','friendly','opposing'],'additionalProperties':False,
                    'properties':{'grid':grid,'friendly':{**cells,'maxItems':256},'opposing':{**cells,'maxItems':256}}}}
        if name == 'preview_chunk_persistence':
            from tech_connector.game_engine.assets.chunk_persistence_preview import CHUNK_PERSISTENCE_SCHEMA
            parameters['spec'] = copy.deepcopy(CHUNK_PERSISTENCE_SCHEMA)
        if name == 'preview_continuous_reach':
            from tech_connector.game_engine.assets.continuous_reach_preview import REACH_SCHEMA
            parameters['spec'] = copy.deepcopy(REACH_SCHEMA)
        if name == 'preview_streamed_rivers':
            from tech_connector.game_engine.assets.streamed_river_preview import RIVER_CHUNK_SCHEMA
            parameters['spec'] = copy.deepcopy(RIVER_CHUNK_SCHEMA)
        if name == 'preview_rpg_pacing':
            from tech_connector.game_engine.assets.rpg_pacing_preview import RPG_PACING_SCHEMA
            parameters['spec'] = copy.deepcopy(RPG_PACING_SCHEMA)
        if name == 'preview_cooperative_navigation':
            from tech_connector.game_engine.assets.cooperative_navigation_preview import COOPERATIVE_NAVIGATION_SCHEMA
            parameters['spec'] = copy.deepcopy(COOPERATIVE_NAVIGATION_SCHEMA)
        if name == 'preview_portal_navigation':
            from tech_connector.game_engine.assets.portal_navigation_preview import PORTAL_REHEARSAL_SCHEMA
            parameters['spec'] = copy.deepcopy(PORTAL_REHEARSAL_SCHEMA)
        if name == 'preview_dynamic_grid_obstacles':
            from tech_connector.game_engine.assets.dynamic_grid_obstacle_preview import DYNAMIC_GRID_OBSTACLE_SCHEMA
            parameters['spec'] = copy.deepcopy(DYNAMIC_GRID_OBSTACLE_SCHEMA)
        if name == 'preview_dungeon_corridors':
            from tech_connector.game_engine.assets.dungeon_corridor_preview import DUNGEON_CORRIDOR_SCHEMA
            parameters['spec'] = copy.deepcopy(DUNGEON_CORRIDOR_SCHEMA)
        if name == 'preview_waypoint_progress':
            from tech_connector.game_engine.runtime.waypoint_progress_service import WAYPOINT_PROGRESS_SCHEMA
            parameters['spec'] = copy.deepcopy(WAYPOINT_PROGRESS_SCHEMA)
        if name == 'preview_projected_grid_route':
            from tech_connector.game_engine.assets.projected_grid_route_preview import PROJECTED_GRID_ROUTE_SCHEMA
            parameters['spec'] = copy.deepcopy(PROJECTED_GRID_ROUTE_SCHEMA)
        if name == 'preview_grid_path':
            parameters['heading'].update(type='string',enum=['','north','east','south','west'],default='')
            parameters['action_tiles'].update(type='array',maxItems=16384,items={
                'type':'array','minItems':4,'maxItems':4,'items':{'type':'integer','minimum':0}})
            parameters['grid'].update(type='array',minItems=1,maxItems=128,items={'type':'string','pattern':'^[.#]{1,128}$'})
            for key in ('footprint','start','goal'):
                parameters[key].update(type='array',minItems=2,maxItems=2,items={'type':'integer','minimum':int(key=='footprint')})
        if name == 'preview_sideview_water':
            parameters['heights'].update(type='array',minItems=2,maxItems=256,items={'type':'number','minimum':-1e9,'maximum':1e9})
            parameters['rainfall'].update(type='array',minItems=2,maxItems=256,items={'type':'number','minimum':0,'maximum':1e9})
        if name == 'preview_pose_reader':
            parameters['axis'].update(enum=['x','y','z','+x','+y','+z','-x','-y','-z'])
            parameters['rotation_mode'].update(enum=['local_twist','world_euler'])
            parameters['angle_range'].update(type='array', items={'type':'number'}, minItems=2, maxItems=2,
                                              default=[-90.0, 90.0])
            parameters['rig_graph'].update(type='object', required=['nodes'],
                                           properties={'nodes': {'type':'array','minItems':1,'items':{
                                               'type':'object','required':['id','node_type'],
                                               'properties':{'id':{'type':'string','minLength':1},'node_type':{'type':'string'}}}}},
                                           description='Serialized editable rig graph with the exact driver node ID.')
            parameters['driver'].update(minLength=1)
        if name in {'create_item_definition','create_inventory_definition','assign_inventory_slot','clear_inventory_slot','swap_inventory_slots'}:
            rows[name]['capability_groups'] = ['inventory_operations']
    return rows


def editor_operation_phrases():
    """Expose labels and descriptions without constructing argument schemas."""
    return (("Engine " + name.replace("_", " "), row["description"])
            for name, row in _descriptions(_SOURCE.stat().st_mtime_ns).items())


def authored_property_candidate(prompt, *, infer_fields=False):
    """Retrieve a generic creator by the actual asset type and property schema."""
    from tech_connector.game_engine.assets.asset_schema_service import _SCHEMAS
    from tech_connector.services.universal_dcc_api_service import typed_operation_descriptors
    terms = " " + " ".join(re.findall(r"[^\W_]+", prompt.casefold())) + " "
    matches = []
    for type_id, entries in _SCHEMAS.items():
        label = type_id.rpartition(".")[2].replace("_", " ")
        explicit = f" {label} " in terms
        if not explicit and not infer_fields:
            continue
        fields = {}
        for entry in entries:
            kind = {float:"number", int:"integer", str:"string", bool:"boolean"}.get(type(entry.default))
            if kind and any(f" {name} " in terms for name in
                            (entry.key.replace("_", " "), entry.display_name.casefold())):
                fields[entry.key] = {"type":kind, "description":entry.tooltip}
        if fields and (explicit or len(fields) >= 2):
            matches.append((type_id, fields))
    if len(matches) != 1:
        return None
    type_id, fields = matches[0]
    original = next((row for row in typed_operation_descriptors("tech_connector")
                     if row["key"] == "editor.create_asset"), None)
    if not original:
        return None
    candidate = copy.deepcopy(original)
    props = candidate["input_schema"]["properties"]
    props["type_id"] = {"const":type_id}
    props["properties"] = {"type":"object", "properties":fields, "additionalProperties":False}
    candidate["description"] = (f"Create {type_id} with initial values for {', '.join(fields)}. "
                                "The controller reads back supplied properties from the new asset.")
    return candidate


# Paths are relative to the normalized asset readback. An evaluation time,
# render job or validation result is not evidence of saved authoring settings.
_ASSET_READBACKS = {
    "create_level_sequence": {
        "checks": {"playback_range.end": "duration_frames", "display_rate.numerator": "fps",
                   "render_settings.frame_handles": "frame_handles"},
        "assertions": {"playback_range.start": {"equals": 0}, "display_rate.denominator": {"equals": 1}},
    },
    "create_image_project": {"checks": {"width": "width", "height": "height"}},
    "create_effect_system": {"checks": {"preset": "preset", "scalability": "quality",
                                       "simulation.seed": "seed"}},
    "create_motion_matching_schema": {"checks": {"sample_rate": "sample_rate"}},
    "create_combat_damage_profile": {"checks": {"maximum_health": "maximum_health", "gore_mode": "gore_mode"}},
}


# Single-document factories only. Each entry is the full set of direct
# property inputs. A changed signature must be reviewed before reuse.
_DOCUMENT_FACTORIES = {
    "animation_clip": "skeleton_id duration_seconds sample_rate loop",
    "animation_controller": "skeleton_id properties",
    "animation_mask": "skeleton_id weights",
    "audio_attenuation": "properties", "audio_mixer": "properties",
    "audio_reverb": "preset properties", "behavior": "program",
    "blend_space": "skeleton_id dimensions axes samples",
    "character_definition": "properties", "component_archetype": "components parent_archetype_id",
    "control_rig": "skeleton_id graph", "data_schema": "fields parent_schema_id",
    "data_table": "row_schema_id rows key_field", "enum": "entries flags",
    "fabric_material": "preset", "gameplay_class": "class_kind parent_class_id components variables",
    "gameplay_graph": "program", "geometry_optimization_profile": "preset source_asset_ids",
    "groom_binding": "groom_id target_skeletal_mesh_id source_skeletal_mesh_id binding_mode",
    "hair_material": "preset overrides", "material": "preset domain shading_model blend_mode",
    "skeleton": "bones sockets retarget_pose preserve_bones",
    "physics_asset": "skeleton_id skeletal_mesh_id preset",
    "pose_asset": "skeleton_id bones", "procedural_graph": "graph",
    "project_settings": "properties", "shader_graph": "stage language graph include_asset_ids",
    "sound_cue": "properties", "struct": "fields parent_schema_id",
    "typed_data_asset": "schema_asset_id values", "ui_document": "values",
}


def _document_inspection(name, row):
    family = name.removeprefix("create_")
    keys = _DOCUMENT_FACTORIES[family].split()
    if set(row["parameters"]) != {"name", "folder", *keys}:
        raise ValueError(f"Review changed asset factory inputs for {name}")
    asset_type = "tc." + ("data" if family in {"typed_data_asset", "pose_asset"} else family)
    mapping = next((k for k in keys if k in {"properties", "overrides"}
                    or (family == "ui_document" and k == "values")), None)
    checks = {"name": {"parameter": "name", "asset_name": True}}
    for key in keys:
        if key != mapping:
            # Unspecified parameters can select a preset or generated graph.
            # Only compare those fields when they were explicitly requested.
            checks["properties." + key] = {"parameter": key}
    if family == "enum":
        checks["properties.entries"]["enum_entries"] = True
    return {"operation": "editor.inspect_authored_asset",
            "params": {"folder": "folder", "name": "name"},
            "literal_params": {"type_id": asset_type},
            "assertions": {"type_id": {"equals": asset_type}, "asset_id": {"truthy": True}},
            "checks": checks,
            **({"property_mapping": mapping, "property_result": "properties",
                "allow_empty_properties": True} if mapping else {})}


# Some factories have fixed destinations, or package the requested fields
# under a different storage type. Bind them to the reviewed destination
# rather than accepting an ID selected by the writer.
_SPECIALIZED_FACTORIES = {
    # type, name argument, fixed folder (if any), saved field -> public argument
    "create_ik_retargeter": ("ik_retargeter", "name", "", {
        "source_ik_rig_id": "source_ik_rig_id", "target_ik_rig_id": "target_ik_rig_id"}),
    "create_gameplay_ability": ("gameplay_ability", "ability_name", "", {
        "activation_tags": "activation_tags", "blocked_tags": "blocked_tags", "effects": "effects", "events": "events"}),
    "create_stamina_component": ("component_archetype", "name", "", {
        f"stamina.{key}": key for key in ("maximum", "recovery_per_second", "sprint_cost_per_second")}),
    "create_locomotion_controller": ("animation_controller", "name", "", {
        "preset": "preset", "movement.mode": "movement_mode"}),
    "create_physics_constraint": ("physics_constraint", "name", "", {
        "first_body": "first_body", "second_body": "second_body", "preset": "preset",
        "joint.first": "first_body", "joint.second": "second_body"}),
    "create_source_reference": ("dcc_reference", "name", "Assets/Source/References", {
        "target_source_asset_id": "target_source_asset_id", "namespace": "namespace",
        "variant": "variant", "load_mode": "load_mode", "overrides": "overrides"}),
    "create_source_variant_set": ("asset_variant_set", "name", "Assets/Source/Variants", {
        "source_asset_id": "source_asset_id", "variants": "variants", "selection": "selection", "fallback": "fallback"}),
    "create_source_dependency_manifest": ("dependency_manifest", "name", "Assets/Source/Manifests", {
        "root_asset_ids": "root_asset_ids", "strict": "strict", "notes": "notes"}),
    "create_dcc_publish_package": ("dcc_publish_package", "name", "Assets/Source/Publishes", {
        "root_asset_ids": "root_asset_ids", "version": "version", "status": "status",
        "validation_rule_set_asset_id": "validation_rule_set_asset_id"}),
}


def _specialized_inspection(name, row):
    family, key, folder, fields = _SPECIALIZED_FACTORIES[name]
    params = {"name": key}
    literals = {"type_id": "tc." + family}
    if folder:
        literals["folder"] = folder
    else:
        params["folder"] = "folder"
    mapping = "settings" if family == "physics_constraint" else None
    inputs = set(fields.values()) | set(params.values())
    if mapping:
        inputs.add(mapping)
    if set(row["parameters"]) != inputs or row["var_keyword"]:
        raise ValueError(f"Review changed document inputs for {name}")
    checks = {"name": {"parameter": key, "asset_name": True}}
    for path, arg in fields.items():
        # Optional values can be populated from generated presets.
        result_path = path if name == "create_stamina_component" else "properties." + path
        checks[result_path] = {"parameter": arg}
    return {"operation": "editor.inspect_authored_asset", "params": params, "literal_params": literals,
            "assertions": {"type_id": {"equals": literals["type_id"]}, "asset_id": {"truthy": True}},
            "checks": checks, **({"property_mapping": mapping, "property_result": "properties.joint",
                                  "allow_empty_properties": True} if mapping else {})}


def _property_inspection(name, row):
    if name == "set_gameplay_boolean_expression":
        # The read-only evaluator runs a fresh graph manifest on isolated
        # inputs. Derive its cases from the intended rule, never the writer's
        # receipt. A guard extension also needs its original behavior baseline.
        return {
            "operation": "editor.evaluate_gameplay_boolean_gate",
            "params": {"asset_id": "asset_id", "output_path": "node_id"},
            "boolean_cases_from": "expression",
            "assertions": {"execution": {"equals": "actual_native_graph_runtime"},
                           "source_unchanged": {"equals": True}},
        }
    from tech_connector.game_engine.assets.saved_edit_readback import FACTORIES, factory_contract
    if name in FACTORIES:
        return factory_contract(name, row)
    from tech_connector.game_engine.assets.collection_readback import ASSIGNMENTS, EDITS, SAVED_PROPERTY_EDITS
    from tech_connector.game_engine.assets.level_readback import LEVEL_EDITS, inspection_contract
    if name in LEVEL_EDITS:
        return inspection_contract(name, row)
    if name in _SPECIALIZED_FACTORIES:
        return _specialized_inspection(name, row)
    if name in SAVED_PROPERTY_EDITS:
        family, owner, fields, mapping, path = SAVED_PROPERTY_EDITS[name]
        inputs = {owner, *fields.values()}
        if mapping:
            inputs.add(mapping)
        if set(row["parameters"]) != inputs or row["var_keyword"]:
            raise ValueError(f"Review changed saved edit inputs for {name}")
        return {"operation": "editor.inspect_persisted_properties", "params": {"asset_id": owner},
                "assertions": {"type_id": {"equals": "tc." + family}},
                "checks": {"asset_id": owner, **{"properties." + k: v for k, v in fields.items()}},
                **({"property_mapping": mapping, "property_result": path} if mapping else {})}
    if name in ASSIGNMENTS:
        owner, selector, section, present, fields = ASSIGNMENTS[name]
        params = {"asset_id": owner}
        if selector:
            params["key"] = selector
        if set(row["parameters"]) != set(params.values()) | set(fields.values()) or row["var_keyword"]:
            raise ValueError(f"Review changed assignment inputs for {name}")
        checks = {"item." + path: {"parameter": key} if key == "color_space" else key for path, key in fields.items()}
        return {"operation": "editor.inspect_saved_assignment", "params": params,
                "literal_params": {"field": section}, "checks": {"asset_id": owner, **checks},
                "assertions": {"present": {"equals": present}}}
    if name in EDITS:
        collection, key, parent, present, fields = EDITS[name]
        params = {"asset_id":"asset_id","key":key}
        if parent:
            params["parent"] = parent
        if collection == "state_edge":
            params["secondary"] = "to_state"
        mapping, destination = {
            "set_animation_transition": ("values", "item"),
            "add_physics_body": ("collider", "item.collider"),
            "add_physics_profile": ("values", "item"),
            "add_motion_matching_schema_channel": ("settings", "item"),
        }.get(name, ("", ""))
        if set(row["parameters"]) != set(params.values()) | set(fields.values()) | ({mapping} if mapping else set()):
            raise ValueError(f"Review changed collection inputs for {name}")
        # Some optional identities are derived by the writer. Verify them
        # only if requested, never assume the empty default is the saved ID.
        generated = {
            "add_ik_chain": {"goal", "pole"}, "add_effect_emitter": {"emitter_id"},
            "configure_groom_simulation": {"solver"}, "add_animation_state_machine": {"layer_id"},
            "add_animation_state": {"state_id", "motion_asset_id"}, "add_animation_transition": {"transition_id"},
            "add_physics_body": {"body_id"}, "add_gameplay_component": {"component_id"},
            "add_motion_matching_schema_channel": {"channel_id"},
        }.get(name, ())
        checks = {path: {"parameter": key} if key in generated else key for path, key in fields.items()}
        return {"operation":"editor.inspect_collection_entry","params":params,
                "literal_params":{"collection":collection},"checks":{"asset_id":"asset_id",**checks},
                "assertions":{"present":{"equals":present}},
                **({"property_mapping": mapping, "property_result": destination,
                    "allow_empty_properties": name != "set_animation_transition"} if mapping else {})}
    if name.startswith("set_"):
        from tech_connector.game_engine.assets.member_readback import MEMBERS
        member = name[4:]
        if member in MEMBERS:
            _, _, selectors, field = MEMBERS[member]
            params = {"asset_id":"asset_id", **dict(zip(("primary","secondary"),selectors.split()))}
            constants = {"member":member}
            if field:
                params["field"] = field
            else:
                constants["field"] = "default_value"
            if set(row["parameters"]) != {*params.values(),"value"}:
                raise ValueError(f"Review changed member inputs for {name}")
            return {"operation":"editor.inspect_saved_member","params":params,
                    "literal_params":constants,"required_checks":["value"],
                    "checks":{"asset_id":"asset_id","value":{"parameter":"value","exact":True}}}
        if name == "set_retarget_root_settings":
            return {"operation":"editor.inspect_asset_reflection","params":{"asset_id":"asset_id"},
                    "checks":{"asset_id":"asset_id"},"property_mapping":"values_to_set",
                    "property_result":"properties.root_settings"}
    if name in {"add_asset_array_reference","remove_asset_array_reference"}:
        return {"operation":"editor.inspect_array_reference",
                "params":{k:k for k in ("asset_id","property_name","referenced_asset_id")},
                "checks":{"asset_id":"asset_id","property_name":"property_name"},
                "assertions":{"present":{"equals":name == "add_asset_array_reference"}}}
    if name.startswith("cook_"):
        from tech_connector.game_engine.assets.cooked_readback import COOK_KEYS
        family = name[5:]
        if family in COOK_KEYS:
            params = {key:key for key in ("asset_id","platform","quality")}
            if set(row["parameters"]) != set(params):
                raise ValueError(f"Review changed cook inputs for {name}")
            return {"operation":"editor.inspect_cooked_product","params":params,
                    "literal_params":{"family":family}, "checks":dict(params),
                    "assertions":{"content_hash":{"truthy":True},"source_hash":{"truthy":True}}}
    if name.startswith("create_") and name[7:] in _DOCUMENT_FACTORIES:
        return _document_inspection(name, row)
    fields = set(row["parameters"])
    reader = {"operation": "editor.inspect_asset_reflection", "property_result": "properties"}
    if name.startswith("create_") and fields == {"type_id", "name", "folder", "properties"}:
        return {**reader, "result_params": {"asset_id": "asset_id"},
                "checks": {"type_id": "type_id", "name": "name"},
                "required_checks": ["type_id", "name"],
                "property_mapping": "properties", "allow_empty_properties": True}
    if (name.startswith("update_") or name == "set_procedural_graph") and (
            {"asset_id", "values"} <= fields <= {"asset_id", "values", "replace"}):
        return {**reader, "params": {"asset_id": "asset_id"},
                "checks": {"asset_id": "asset_id"}, "property_mapping": "values"}
    return {}


def _character_operation(descriptor):
    """Share pose units, controls and limb names across discovery and evaluation."""
    from dataclasses import replace

    point = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
    limbs = {}
    for side in ("left", "right"):
        for part in ("arm", "leg", "front", "hind"):
            control = {"target": point, "pole": point, "rotation": point,
                       "blend": {"type": "number", "minimum": 0., "maximum": 1.}}
            if part in ("front", "hind"):
                control["hock"] = point
            limbs[f"{side}_{part}"] = {"type": "object", "required": ["target"], "properties": control,
                                       "additionalProperties": False}
    pose = {"type": "object", "additionalProperties": False,
            "description": "XYZ degrees by joint or mapped FK role. IK targets and poles in Y-up, Z-forward metres.",
            "properties": {"translation": point, "fk": {"type": "object", "additionalProperties": point},
                           "ik": {"type": "object", "additionalProperties": limbs["left_front"],
                                  "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_]*$"}, "properties": limbs}}}
    schema = descriptor.input_schema
    fields = schema["properties"]
    related = ["editor.evaluate_character_pose", "editor.match_character_limb", "editor.preview_character_rig"]
    if descriptor.key == "editor.preview_character_rig":
        axes = [sign + axis for sign in ("", "-", "+") for axis in "XYZ"]
        fields["family"]["enum"] = ["biped", "quadruped"]
        fields["scale"]["exclusiveMinimum"] = 0
        for field in ("up_axis", "forward_axis"):
            fields[field]["enum"] = axes
        fields["landmarks"].update(additionalProperties=point)
        fields["weights"].update(items={"type": "object", "minProperties": 1, "maxProperties": 4,
                                        "additionalProperties": {"type": "number", "minimum": 0, "maximum": 1}})
        fields["layer_asset_ids"].update(items={"type": "string", "minLength": 1}, uniqueItems=True,
                                         description="Aligned clothing meshes ordered from inner to outer.")
        fields["limb_modules"].update(items={
            "type": "object", "additionalProperties": False,
            "required": ["name", "copy_from", "parent", "points"],
            "properties": {
                "name": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]*$"},
                "copy_from": {"type": "string", "enum": list(limbs)},
                "parent": {"type": "string", "minLength": 1},
                "points": {"type": "array", "items": point, "minItems": 3, "maxItems": 4},
                "vertices": {"type": "array", "minItems": 4, "uniqueItems": True,
                             "items": {"type": "integer", "minimum": 0}},
            }})
        fields["locked_joints"]["items"] = {"type": "string"}
        fields["pose"].update({k: v for k, v in pose.items() if k != "type"})
        related.extend(["editor.inspect_character_template", "editor.ingest_dcc_rig"])
    else:
        fields["pose"] = pose
        if "mode" in fields:
            fields["mode"]["enum"] = ["ik", "fk"]
            fields["limb"]["pattern"] = "^[A-Za-z][A-Za-z0-9_]*$"
    related.remove(descriptor.key)
    return replace(descriptor, input_schema=schema,
                   invocation_contract={**descriptor.invocation_contract, "related_operations": related})


def editor_operation_registry(*, only=None):
    """Materialize isolated contracts only for requested keys, or the whole catalog."""
    from dataclasses import replace
    from tech_connector.game_engine.integration.dcc_operation_service import DccOperation
    from tech_connector.game_engine.assets import saved_edit_readback
    rows = _descriptions(_SOURCE.stat().st_mtime_ns)
    if only is not None:
        if not isinstance(only, str) or not only.startswith("editor."):
            return {}
        name = only[len("editor."):]
        if name not in rows:
            return {}
        rows = {name: rows[name]}
    registry = {"editor." + name: DccOperation(
        key="editor." + name, label="Engine " + name.replace("_", " "),
        function=__name__ + ".call_" + name, required=tuple(row["required"]),
        # API defaults are not materialized as None by the adapter.
        optional={}, mutates_project=name not in OBSERVERS, description=row["description"],
        context_read_safe=name in OBSERVERS,
        invocation_contract={"editor_capability_groups":list(row["capability_groups"]), **copy.deepcopy(row.get("domains", {})),
            **({"edit_inspection": saved_edit_readback.inspection_contract(name, row)}
               if name in saved_edit_readback.SAVED_EDITS else {}),
            **({"actor_inspection": {"operation": "editor.inspect_level_change"}}
               if name in {"create_level_actor", "delete_level_actors", "duplicate_level_actors",
                           "apply_playable_world_part"} else {}),
            **({"transform_inspection": {"operation": "editor.inspect_level_change"}}
               if name == "transform_level_actors" else {}),
            **({"related_operations":["editor.set_effect_properties","editor.effect_emitters",
                                      "editor.set_effect_user_parameter","editor.validate_effect_system"]}
               if name == "create_effect_system" else {}),
            **({"related_operations":["editor.create_validation_world","editor.load_native_level"]}
               if name == "create_level_actor" else {}),
            **({"related_operations":["editor.create_gameplay_class", "editor.add_gameplay_component",
                                      "editor.apply_gameplay_graph_spec", "editor.validate_gameplay_class"],
                "common":"Sets replication policy on an existing gameplay class. "
                         "Create the class and implement its graph separately."}
               if name == "configure_gameplay_replication" else {}),
            **({"related_operations":["editor.create_prefab","editor.resolve_prefab","editor.validate_prefab"]}
               if name in {"create_prefab_variant","instantiate_prefab"} else {}),
            **({"related_operations":["editor.create_motion_matching_schema","editor.inspect_motion_matching_database"],
                "common":"Creates a database linked by schema_asset_id. A schema-only draft saves unresolved "
                         "dependencies. Its inspector reports validity and issues by code and subject.",
                "draft_contract":{"flag":"allow_draft","requires":["schema_asset_id"],
                                  "deferred":["skeleton_asset_id","animation_asset_ids"],
                                  "shared":["sample_rate"]}}
               if name == "create_motion_matching_database" else {}),
            **({"quantity_definitions": {
                    "duration_frames":"Playback only, in frames. Excludes render handles.",
                    "fps":"Display rate in frames per second.",
                    "frame_handles":"Render padding per end in frames. Defaults to zero; applied to each end automatically."},
                "rate_products":{key:{"rate":"fps","input":"seconds","output":"frames"}
                                 for key in ("duration_frames","frame_handles")}}
               if name == "create_level_sequence" else
               {"quantity_definitions":{"sample_rate":"Sampling frequency in samples per second (Hz)."}}
               if name == "create_motion_matching_schema" else
               {"ratio_axes":["width","height"], "quantity_definitions":{
                    "width":"Horizontal pixels. Aspect A:B means width / height = A / B.",
                    "height":"Vertical pixels. Aspect A:B means height / width = B / A."}}
               if name == "create_image_project" else {}),
            **({"creation_identity": [*(['type_id'] if 'type_id' in row["parameters"] else []), 'folder', 'name']}
               if ('name' in row["required"] and 'folder' in row["parameters"]
                   and (name == "create_asset" or row.get("domains", {}).get("produces_asset_domain"))) else {}),
            **({"common": "Creates an inventory definition with capacity measured in stacks. initial_storage saves ordered item stacks and null empty cells. Runtime pickups fill matching partial stacks before "
                          "empty slots. Remaining quantities are returned to the caller. A definition alone "
                          "does not equip an actor or place a pickup in the world."}
               if name == "create_inventory_definition" else
               {"common": "Creates an item definition. max_stack limits quantities per storage slot. Use asset_id for runtime pickups, "
                          "not the logical item_id."}
               if name == "create_item_definition" else {}),
            **({'result_fields':['level_asset_id','path']} if name in {'create_validation_world','apply_playable_world_part'}
               else {})},
        inspection=({"operation":"editor.inspect_spatial_game", "params":{},
                     "result_params":{"level_asset_id":"level_asset_id"},
                     "checks":{"design":{"parameter":"design","exact":True}}}
                    if name == "create_spatial_game" else
                    {"operation":"editor.inspect_motion_matching_database", "params":{},
                     "result_params":{"asset_id":"asset_id"},
                     "checks":{"properties.sample_rate":"sample_rate",
                               "properties.schema_asset_id":{"parameter":"schema_asset_id","exact":True},
                               "properties.clip_asset_ids":{"parameter":"animation_asset_ids","exact":True}},
                     "assertions":{"issues":{"exists":True},"valid":{"measure":"boolean"},
                                   "missing_inputs.skeleton_asset_id":{"measure":"boolean"},
                                   "missing_inputs.clip_asset_ids":{"measure":"boolean"}}}
                    if name == "create_motion_matching_database" else
                    {"operation":"editor.get_gameplay_system_asset", "params":{},
                     "result_params":{"asset_id":"asset_id"},
                     "checks":{field:({'parameter':field,'default_from':'name'} if field=='item_id' else field)
                               for field in ('capacity','max_stack','item_id','initial_storage','assignments',
                                             'slots','quick_slots','ability_slots') if field in row['parameters']}}
                    if name in {'create_item_definition','create_inventory_definition'} else
                    {"operation":"editor.resolve_material", "result_params":{"asset_id":"asset_id"},
                     "property_mapping":"overrides", "property_result":"properties",
                     "inherit_properties_from":"parent_material_id"} if name == "create_material_instance" else
                    {"operation":"editor.properties", "result_params":{"asset_id":"asset_id"},
                     **copy.deepcopy(_ASSET_READBACKS[name])} if name in _ASSET_READBACKS else
                    {"operation":"editor.properties", "result_params":{"asset_id":"asset_id"},
                     "property_mapping":"properties"} if name == "create_asset" else
                    {"operation":"editor.properties", "params":{"asset_id":"asset_id"},
                     "property_mapping":"values"} if name in {"set_properties","set_animation_properties","set_effect_properties"} else _property_inspection(name, row)),
        input_schema={"type":"object", "required":list(row["required"]),
            "properties":copy.deepcopy(row["parameters"]),
            "additionalProperties":row["var_keyword"]}) for name, row in rows.items()}
    for key in ("editor.preview_character_rig", "editor.evaluate_character_pose", "editor.match_character_limb"):
        if key in registry:
            registry[key] = _character_operation(registry[key])
    if "editor.inspect_character_template" in registry:
        reader = registry["editor.inspect_character_template"]
        registry[reader.key] = replace(reader,
            input_schema={"type": "object", "required": ["family"], "additionalProperties": False,
                          "properties": {"family": {"type": "string", "enum": ["biped", "quadruped"]}}},
            invocation_contract={**reader.invocation_contract,
                                 "related_operations": ["editor.create_skeleton", "editor.preview_figure_rig", "editor.preview_character_rig"]})
    if registry.keys() & {"editor.build_figure", "editor.inspect_figure", "editor.preview_figure_rig"}:
        from tech_connector.game_engine.integration.dcc_operation_service import figure_schema, figure_inspection
        schema = figure_schema()
        if "editor.inspect_figure" in registry:
            registry["editor.inspect_figure"] = replace(registry["editor.inspect_figure"],
                input_schema={"type":"object", "required":["name"], "additionalProperties":False,
                              "properties":{"name":schema["properties"]["name"]}})
        if "editor.preview_figure_rig" in registry:
            reader = registry["editor.preview_figure_rig"]
            point = {"type":"array", "minItems":3, "maxItems":3, "items":{"type":"number"}}
            def records(fields, required):
                return {"type":"array", "items":{"type":"object", "required":["part", *required],
                        "properties":{"part":{"type":"string", "minLength":1}, **fields},
                        "additionalProperties":False}}
            registry[reader.key] = replace(reader,
                input_schema={"type":"object", "required":["name"], "additionalProperties":False,
                    "properties":{"name":schema["properties"]["name"],
                                  "links":records({"parent":{"type":"string"}, "joint":{"type":"string", "minLength":1},
                                                   "pivot":point,
                                                   "detachable":{"type":"boolean"}}, []),
                                  "pose":records({"rotate":point}, ["rotate"])}},
                invocation_contract={**reader.invocation_contract,
                    "related_operations":["editor.inspect_figure", "editor.ingest_dcc_rig", "editor.export_rig_document"]})
        if "editor.build_figure" in registry:
            writer = registry["editor.build_figure"]
            registry["editor.build_figure"] = replace(writer, input_schema=schema,
                inspection=figure_inspection("editor.inspect_figure"),
                invocation_contract={**writer.invocation_contract, "assembly":{"related_operations":["editor.inspect_figure", "editor.preview_figure_rig"]},
                                     "repeated_members":{"collection":"parts", "label":"name", "count":"count"},
                                     "self_inspecting":True, "creation_identity":["name"]})
    for descriptor in registry.values():
        # Only fields explicitly mapped to stored properties are verifiable.
        # Literal API defaults are evidence for readback, never kwargs to inject.
        fields = descriptor.input_schema["properties"]
        defaults = {key: copy.deepcopy(fields[key]["default"])
                    for key in descriptor.inspection.get("params", {}).values()
                    if "default" in fields.get(key, {})}
        for binding in descriptor.inspection.get("checks", {}).values():
            if isinstance(binding, dict) and binding.get("exact") and "parameter" in binding:
                key = binding["parameter"]
                if "default" in fields.get(key, {}):
                    defaults[key] = copy.deepcopy(fields[key]["default"])
            elif isinstance(binding, str):
                default = fields.get(binding, {}).get("default")
                if type(default) in (bool, int, float, str):
                    defaults[binding] = default
        if defaults:
            descriptor.inspection["parameter_defaults"] = defaults
    return registry


def _slot_vocabulary():
    number_words = dict(zip(('one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty').split(), range(1, 21)))
    tens = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
    number_words.update(tens)
    for word, value in tens.items():
        for unit in "one two three four five six seven eight nine".split():
            number_words[word + "-" + unit] = value + number_words[unit]
    slot_number = r"(?:[0-9]{1,9}|" + "|".join(
        word.replace("-", "[- ]") for word in sorted(number_words, key=len, reverse=True)) + ")"
    return number_words, slot_number


_SLOT_WORDS, SLOT_NUMBER = _slot_vocabulary()


def slot_count(token):
    return int(token) if token.isascii() and token.isdigit() else _SLOT_WORDS.get(token.lower().replace(" ", "-"))


def _named_subject_identity(methods, phrase):
    """Resolve an explicit named subject using catalog labels and the declared identity slot."""
    tokens = re.findall(r"[a-z0-9]+", phrase.casefold())
    matches = set()
    for method, row in methods.items():
        contract = row.get("domains") or {}
        fields = [k for k in contract.get("creation_identity", ())
                  if (k == "name" or k.endswith("_name")) and k in row["parameters"]]
        if len(fields) != 1 or not method.startswith("create_"):
            continue
        for subject in contract.get("authoring_subjects", ()):
            words = re.findall(r"[a-z0-9]+", subject.casefold())
            if words and tokens[-len(words):] == words:
                matches.add((method, fields[0]))
    return next(iter(matches)) if len(matches) == 1 else None


def named_creation_requirements(request):
    """Ground simple explicit named creations in the existing editor API.

    This supplies omission checks and literal identities, never an executable
    plan. Ambiguous kinds/names remain the planner's responsibility.
    """
    number_words, slot_number = _SLOT_WORDS, SLOT_NUMBER
    methods = _descriptions(_SOURCE.stat().st_mtime_ns)
    requirements, creation_words = [], {}
    for clause in re.split(r'[.!?;\n]', str(request or '')):
        if re.match(r'\s*(?:explain|describe|how\b|why\b|what\b|which\b)', clause, re.I):
            continue
        intent = re.search(r'\b(?:create|build|add|generate|make|construct)\b', clause, re.I)
        if not intent or re.search(r"\b(?:not|never|without|avoid|don't)\s+(?:\w+\s+){0,2}$", clause[:intent.start()], re.I):
            continue
        start = intent.end()
        previous_name_end = 0
        for match in re.finditer(r'''\b(?:named|called)\s+(?:"([A-Za-z_]\w{0,79})"|'([A-Za-z_]\w{0,79})'|([A-Za-z_]\w{0,79})(?![\w.-]))''', clause[start:], re.I):
            # Never reuse an earlier owner's nouns for a nested member name.
            # An unrecognised child belongs to contextual planning, not to the
            # last asset constructor that happened to match the sentence.
            kind = clause[start + previous_name_end:start + match.start()]
            previous_name_end = match.end()
            kind = re.split(r'\band\b', kind, flags=re.I)[-1].strip()
            if (re.search(r'\b(?:not|never|without|avoid|except)\b', kind, re.I)
                    or re.match(r'\s+(?:or|and/or)\s+[A-Za-z_]', clause[start+match.end():], re.I)):
                continue
            words = set(re.findall(r'[a-z]+', kind.casefold()))
            # A pickup in a level and its stackable item definition are
            # different objects. A stack contract disambiguates the latter.
            modifiers = re.split(r"\band\b|[,;]", clause[start + match.end():], maxsplit=1, flags=re.I)[0]
            if (words.intersection({"collectible", "pickup", "consumable"})
                    and not words.intersection({"actor", "mesh", "prefab", "blueprint"})
                    and re.search(r"\b(?:stackable|max_stack|(?:max|maximum) stack)\b", kind + " " + modifiers, re.I)):
                words.add("item")
            scored = []
            for method, row in methods.items():
                if not method.startswith('create_') or 'name' not in row['parameters']:
                    continue
                nouns = set(method.removeprefix('create_').split('_'))
                core = nouns - {'asset', 'definition'}
                if core and core <= words:
                    scored.append((len(core) * 10 + len(nouns & words), method))
            if not scored:
                identified = _named_subject_identity(methods, kind)
                if identified:
                    method, slot = identified
                    name = next(value for value in match.groups() if value is not None)
                    requirement = {"host":"tech_connector", "operation":"editor." + method,
                                   "params":{slot:name}}
                    if requirement not in requirements:
                        requirements.append(requirement)
                        creation_words[name] = words
                    continue
                # Some schema types have no dedicated creator. Bind a name
                # only when its own noun phrase identifies the same type.
                candidate = authored_property_candidate(clause)
                if candidate:
                    type_id = candidate["input_schema"]["properties"]["type_id"]["const"]
                    if set(type_id.rpartition(".")[2].split("_")) <= words:
                        name = next(value for value in match.groups() if value is not None)
                        row = {"host":"tech_connector", "operation":candidate["key"],
                               "params":{"name":name,"type_id":type_id}}
                        if row not in requirements:
                            requirements.append(row)
                            creation_words[name] = words
                continue
            score = max(row[0] for row in scored)
            matches = [method for value, method in scored if value == score]
            if len(matches) != 1:
                continue
            method = matches[0]; params = {'name':next(value for value in match.groups() if value is not None)}
            if 'capacity' in methods[method]['parameters']:
                # Keep post-name quantities local to this asset.
                tail = clause[start + match.end():]
                suffix = re.match(r"\s*,?\s*(?:with|having|(?:that\s+)?holds?|(?:that\s+)?can\s+hold)\s+(" + slot_number +
                                  r")[- ](?:slots?|stacks?)\b(?!\s+(?:or|to|of\s+\d)\b)", tail, re.I)
                counts = re.findall(r"(?<![\w,-])(" + slot_number + r")[- ]slots?\b", kind, re.I)
                if suffix:
                    counts.append(suffix.group(1))
                values = {int(token) if token.isdigit() else number_words[token.lower().replace(" ", "-")]
                          for token in counts}
                if len(values) == 1 and not re.search(
                        r"\b(?:hundred|thousand|minus|negative|or|to)\b|\d\s*[-\u2013/]\s*\d", kind, re.I):
                    params["capacity"] = values.pop()
            requirement = {'host':'tech_connector', 'operation':'editor.' + method, 'params':params}
            if requirement not in requirements:
                requirements.append(requirement)
                creation_words[params['name']] = words | set(re.findall(r'[a-z]+',
                    re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', params['name']).casefold()))
    # A noun match is not a valid binding if the specialized creator
    # cannot take the requested fields. Use the schema-backed writer for
    # that same type, retaining the exact user-supplied identity.
    if len(requirements) == 1 and set(requirements[0]["params"]) == {"name"}:
        requirement = requirements[0]
        method = requirement["operation"].removeprefix("editor.")
        tool = authored_property_candidate(request)
        if tool:
            inputs = tool["input_schema"]["properties"]
            type_id = inputs["type_id"]["const"]
            requested_fields = set(inputs["properties"]["properties"])
            if (method == "create_" + type_id.rpartition(".")[2]
                    and not requested_fields.issubset(methods[method]["parameters"])):
                requirement["operation"] = tool["key"]
                requirement["params"]["type_id"] = type_id
    item_creations = [row for row in requirements if row['operation']=='editor.create_item_definition']
    if len(item_creations) == 1:
        logical = re.findall(r'\bitem_id\s*[:=]\s*["\']?([A-Za-z_][A-Za-z0-9_.-]*)', str(request), re.I)
        if len(set(logical)) == 1:
            item_creations[0]['params']['item_id'] = logical[0]
        elif not logical:
            item_creations[0]['params']['item_id'] = item_creations[0]['params']['name']
        limits = set()
        for match in re.finditer(
            r'\b(?:max_stack\s*[:=]\s*|(?:limit|cap)\s+(?:each\s+)?stacks?\s+(?:at|to)\s+|(?:maximum|max)\s+stack\s+(?:size\s+)?(?:of\s+)?|stacks?\b[^.!?;]{0,45}?\b(?:at\s+most|up\s+to)\s+)'
            r'(\d{1,3}(?:,\d{3})+|\d{1,10}|' + slot_number +
            r')\b(?![.,]\d|[-–/]\d|\s+(?:hundred|thousand|or|to)\b)',
            str(request), re.I):
            prefix = str(request)[max(0,match.start()-40):match.start()]
            if re.search(r'\b(?:not|never)\b', prefix, re.I):
                continue
            previous = re.search(r'([A-Za-z_]\w*)\s*$', prefix)
            if (match.group().casefold().startswith('stack') and previous
                    and previous.group(1).casefold() not in creation_words[item_creations[0]['params']['name']]
                        | {'each','every','a','the','all','per'}):
                continue
            limits.add(slot_count(match.group(1).replace(',', '')))
        if len(limits) == 1:
            item_creations[0]['params']['max_stack'] = next(iter(limits))
    if len(item_creations) > 1:
        # Only bind a limit when its own clause identifies one requested item.
        # Do not spread a trailing global limit across coordinated creations.
        item_names = [row['params']['name'] for row in item_creations]
        limits_by_name = {name:set() for name in item_names}
        for clause in re.split(r'[!?;\n]|\.(?!\d)|\band\s+(?=(?:create|make|build|add)\b)', str(request), flags=re.I):
            owners = [name for name in item_names if re.search(r'\b'+re.escape(name)+r'\b',clause,re.I)]
            if len(owners)!=1 or re.search(r"\b(?:not|never|except|ignore|instead|or|without|don't)\b",clause,re.I):
                continue
            owner=owners[0]
            parts=re.split(r'\b'+re.escape(owner)+r'\b',clause,flags=re.I)
            if len(parts)!=2 or (parts[0].strip() and not re.search(r'''\b(?:called|named)\s*["']?\s*$''',parts[0],re.I)):
                continue
            tail=parts[1]
            if re.fullmatch(r"""["']?\s*,?\s*(?:with\s+)?(?:max_stack\s*[:=]\s*|(?:maximum|max)\s+stack(?:\s+size)?\s*(?:of|:|=)?\s*|stacks?\s+(?:up to|at most)\s+)(\d{1,3}(?:,\d{3})+|\d{1,10})(?:\s+items)?\s*""",tail,re.I):
                limits_by_name[owner].add(int(re.search(r'\d[\d,]*',tail).group().replace(',','')))
        for row in item_creations:
            limits=limits_by_name[row['params']['name']]
            if len(limits)==1:
                row['params']['max_stack']=next(iter(limits))
    return requirements


def unrelated_editor_side_effects(prompt, requirements):
    """Keep incidental write tools out of named builds.

    Discovery can return an entire API family. Runtime, storage and destructive
    actions in it require a corresponding goal, not merely a shared asset ID.
    """
    requested = {r.get("operation") for r in requirements if r.get("host") == "tech_connector"}
    if not requested or not prompt:
        return set()
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    text = _affirmative_action_prose(prompt).casefold()
    verbs = {
        "execute": r"run|execute|simulate|playtest|play|test|exercise|demonstrate",
        "cook": r"cook|package|ship|compile",
        "preview": r"preview|simulate|visualize|demonstrate|playtest",
        "assign": r"assign|equip|bind|place|fill|load|put|set|attach|occupy|preload|populate|store|loadout",
        "clear": r"clear|empty|remove|reset|unequip",
        "swap": r"swap|switch|exchange|trade|reorder",
        "delete": r"delete|remove|discard",
        "rename": r"rename",
    }
    absent = {verb for verb, aliases in verbs.items() if not re.search(
        r"\b(?:" + aliases + r")(?:s|ed|ing)?\b", text)}
    return {"editor." + name for name in _descriptions(_SOURCE.stat().st_mtime_ns)
            if name not in OBSERVERS and name.split("_", 1)[0] in absent and "editor." + name not in requested
            and "editor." + name not in text}


def native_editor_argument_findings(plan, project_root, *, prompt="", requirements=()):
    """Reject invented persistent IDs before a composed editor plan writes.

    Output references are resolved by the canonical executor. A display name
    cannot stand in for an ID; native creates allocate IDs at execution time.
    This lookup never opens another project's database or creates a new one.
    """
    calls = [row for row in plan.get('function_calls') or []
             if (row.get('arguments') or {}).get('host') == 'tech_connector']
    if not calls:
        return []
    if not project_root:
        return ['Select an exact native editor project before planning asset operations.']
    excluded = unrelated_editor_side_effects(prompt, requirements)
    findings = [f"{key} adds an unrequested side effect. Keep only the requested changes and their checks."
                for row in calls if (key := row["arguments"].get("operation")) in excluded]
    all_calls = plan.get('function_calls') or []
    referenced_ids = set()
    typed_ids = []
    creates = set()
    for index, row in enumerate(all_calls,1):
        args = row.get('arguments') or {}
        if args.get('host') != 'tech_connector':
            continue
        creator = editor_operation_registry(only=str(args.get("operation") or "")).get(args.get("operation"))
        draft = creator.invocation_contract.get("draft_contract") if creator else None
        if draft:
            params = args.get("params") or {}
            primary, *dependent = draft["deferred"]
            if prompt and params.get(draft["flag"]) is True and not params.get(primary):
                from .prompt.independent_authoring import draft_permissions
                if not draft_permissions(prompt):
                    findings.append(f"{creator.key} requires explicit authorization to save incomplete work.")
            if not params.get(primary) and (params.get(draft["flag"]) is not True
                    or any(params.get(k) for k in dependent)
                    or not all(params.get(k) for k in draft["requires"])):
                findings.append(f"{creator.key} requires {primary} or a standalone draft explicitly linked to its prerequisites.")
        if creator and creator.key == "editor.apply_playable_world_part":
            from tech_connector.game_engine.authoring.playable_level_service import validate_playable_patch
            try:
                validate_playable_patch((args.get("params") or {}).get("patch"))
            except (ValueError, TypeError) as exc:
                findings.append(f"Action {index} cannot apply the proposed world changes. {exc}")
        if creator and creator.key == "editor.create_game_project_from_template":
            from tech_connector.game_engine.authoring.game_template_catalog import resolve_game_template
            params = args.get("params") or {}
            defaults = creator.input_schema["properties"]
            try:
                resolve_game_template(*(params.get(k, defaults[k]["default"]) for k in ("template_id", "variant_id")))
            except KeyError as exc:
                findings.append(str(exc.args[0]) + " Select a valid pair from editor.available_game_templates.")
        keys = creator.invocation_contract.get("creation_identity") if creator else None
        if keys:
            params = args.get("params") or {}
            defaults = creator.input_schema["properties"]
            from .operation_links import creation_target
            identity = (creator.key, *creation_target(params, keys, defaults, asset_paths=True))
            if identity in creates:
                findings.append("Duplicate creation for the same asset. Reuse the first result for later actions.")
            creates.add(identity)
        params = args.get("params") or {}
        references = list(params.items())
        if creator:
            for key, entries in params.items():
                field = creator.input_schema["properties"].get(key, {})
                if (re.fullmatch(r"(?:\w+_)?asset_ids", key) and isinstance(entries, list)
                        and field.get("type") == "array" and field.get("items", {}).get("type") == "string"):
                    references.extend((key[:-1], entry) for entry in entries)
        if args.get("operation") == "editor.create_inventory_definition":
            for field in ("initial_storage", "assignments"):
                entries = params.get(field)
                if isinstance(entries, list):
                    references.extend((key, value) for row in entries if isinstance(row, dict)
                                      for key, value in row.items() if key.endswith("asset_id"))
        declared = creator.invocation_contract.get("input_asset_types", {}) if creator else {}
        for key, value in references:
            if not key.endswith("asset_id") and key not in declared:
                continue
            if isinstance(value, str) and value:
                referenced_ids.add(value)
                if key in declared:
                    typed_ids.append((key, value, declared[key]))
            if not isinstance(value,dict):
                continue
            match = re.fullmatch(r'planned_([1-9][0-9]*)',str(value.get('from_action','')))
            source = int(match.group(1)) if match else 0
            if not 1 <= source < index:
                findings.append('Native asset references must name an earlier planned action.')
                continue
            origin = all_calls[source-1].get("arguments") or {}
            if origin.get("host") == "tech_connector":
                mismatch = asset_reference_mismatch(origin.get("operation"), args.get("operation"),
                    type_id=(origin.get("params") or {}).get("type_id"), parameter=key)
                if mismatch:
                    findings.append(mismatch)
            producer_key = origin.get('operation') or ''
            producer = editor_operation_registry(only=producer_key).get(producer_key) if isinstance(producer_key,str) else None
            fields = producer.invocation_contract.get('result_fields') if producer else None
            if origin.get("host") != "tech_connector" or not fields:
                findings.append(f"Invalid argument {key}: planned_{source} ({producer_key}) has no declared "
                                "native asset output. Select a matching creation or inspect a persistent ID.")
            elif not re.fullmatch(r"(?:\w+_)?asset_id", str(value.get("result_path") or "")):
                findings.append(f"Invalid argument {key}: {value.get('result_path')} is not an asset ID field.")
            elif value.get('result_path') not in fields:
                findings.append('Creation output field '+str(value.get('result_path'))+' does not exist; actual fields: '+', '.join(fields))
            elif fields and key != "asset_id" and key in fields and value.get("result_path") != key:
                findings.append(f"{args.get('operation')}.{key} requires the earlier {key} output, "
                                f"not {value.get('result_path')}.")
    identifiers = referenced_ids
    if len(identifiers) > 512:
        return ['Narrow this plan to at most 512 persistent asset references.']
    path = Path(project_root).expanduser().resolve()/'.tech_connector'/'assets.sqlite3'
    existing = set()
    if identifiers and path.is_file():
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=2)) as connection:
            existing = {row[0]: row[1] for row in connection.execute(
                'SELECT asset_id, asset_type FROM assets WHERE asset_id IN (' + ','.join('?' for _ in identifiers) + ')',
                sorted(identifiers))}
            for key, value, types in typed_ids:
                if value in existing and existing[value] not in types:
                    findings.append(f"Invalid argument {key}: expected {', '.join(types)}, got {existing[value]}.")
    return findings + ['Unknown native asset ID '+value+'. Use an actual inspected persistent ID, or '
            '{from_action:planned_N,result_path:asset_id} for an earlier creation; display names are not IDs.'
            for value in sorted(identifiers.difference(existing))]


def __getattr__(name):
    method = name.removeprefix("call_")
    if not name.startswith("call_") or method not in _descriptions(_SOURCE.stat().st_mtime_ns):
        raise AttributeError(name)

    def invoke(*, project_root, **arguments):
        if method == "preview_pose_reader":
            # Detached graphs require no project initialization or asset database writes.
            from tech_connector.game_engine.authoring.tc_rigging_host_adapter import preview_pose_reader
            return preview_pose_reader(**arguments)
        if method not in OBSERVERS:
            from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
            from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
            database = AssetDatabase(Path(project_root)/'.tech_connector'/'assets.sqlite3')
            return execute_native_editor_operation(str(project_root),database,'native.'+method,arguments)
        from tech_connector.game_engine.assets.editor_python_api import open_editor_api
        from tech_connector.api import _serialize_public_value
        if method in _DETACHED_CALCULATIONS or method in _DETACHED_CATALOGS:
            from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI, _EditorCatalog
            owner = _EditorCatalog if method in _DETACHED_CATALOGS else TCEditorAPI
            if not isinstance(vars(owner).get(method), staticmethod):
                raise TypeError(f"Review changed calculation contract for {method}")
            return _serialize_public_value(getattr(owner, method)(**copy.deepcopy(arguments)))
        if method in _PROJECT_INSPECTORS or method in {
            "inspect_persisted_properties", "inspect_collection_entry", "inspect_authored_asset",
        }:
            from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
            with AssetDatabase.read_only_snapshot(Path(project_root) / ".tech_connector" / "assets.sqlite3") as snapshot:
                editor = open_editor_api(project_root, database=snapshot)
                return _serialize_public_value(getattr(editor, method)(**arguments))
        editor = open_editor_api(project_root)
        return _serialize_public_value(getattr(editor, method)(**arguments))
    invoke.__name__ = name
    return invoke
