"""Typed Unreal operation catalog for safe UI-driven prototyping."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, ClassVar

from tech_connector.bridges.unreal.unreal_enhanced_input import VALUE_TYPES
from tech_connector.services.unreal.unreal_operation_schemas import (
    _blueprint_input_schema as _blueprint_input_schema,
    _GRAPH_NODE_SELECTORS as _GRAPH_NODE_SELECTORS,
    BLUEPRINT_GRAPH_SPEC_INPUT_SCHEMA as BLUEPRINT_GRAPH_SPEC_INPUT_SCHEMA,
    _CUT_QUANTITIES as _CUT_QUANTITIES,
    _material_graph_schema as _material_graph_schema,
    _MATERIAL_INSTANCE_FIELDS as _MATERIAL_INSTANCE_FIELDS,
    _material_instance_schema as _material_instance_schema,
    _MATERIAL_SLOT_FIELDS as _MATERIAL_SLOT_FIELDS,
    _material_slot_schema as _material_slot_schema,
    _camera_cut_schema as _camera_cut_schema,
)
from tech_connector.services.unreal.unreal_operation_arguments import (
    build_unreal_editable_character_fx_params as build_unreal_editable_character_fx_params,
    parse_operation_arguments as _parse_operation_arguments,
)
from tech_connector.services.unreal.unreal_execution_steps import (
    execution_steps as _execution_steps,
    generate_gameplay_prototype_steps as generate_gameplay_prototype_steps,
    explain_unreal_execution_plan as explain_unreal_execution_plan,
)
from tech_connector.services.unreal.unreal_operation_matching import (
    _UNREAL_OPERATION_DOMAIN_TERMS as _UNREAL_OPERATION_DOMAIN_TERMS,
    _bounded_api_key as _bounded_api_key,
    explicit_operation as _explicit_operation,
    rank_operations as _rank_operations,
)

# Core ships independently of the optional tools bundle. Reuse the same
# domain IDs for discovery and contracts, checked against the wrapper in tests.
_DOMAIN_ASSET_TERMS = (
    ("widget_blueprint", r"\b(?:widget blueprint|umg|user widget)\b"),
    ("pcg_graph", r"\b(?:pcg graph|procedural content generation graph)\b"),
    ("behavior_tree", r"\bbehavio(?:u)?r tree\b"),
    ("blackboard", r"\bblackboard(?: data| asset)?\b"),
    ("level_sequence", r"\b(?:level sequence|sequencer asset|cinematic sequence)\b"),
    ("metasound_source", r"\bmeta\s?sound(?: source)?\b"),
)
_DOMAIN_ASSET_TYPES = sorted(key for key, _ in _DOMAIN_ASSET_TERMS)
_PATH_TEXT = {"type": "string", "minLength": 1, "pattern": r"\S"}

PROJECT_SCAN_ASSET_CLASSES = [
    "Skeleton",
    "SkeletalMesh",
    "AnimSequence",
    "AnimBlueprint",
    "BlendSpace",
    "PoseSearchDatabase",
    "PoseSearchSchema",
    "Blueprint",
    "World",
    "DataAsset",
    "InputAction",
    "InputMappingContext",
    "GameplayAbilityBlueprint",
    "GameplayEffect",
    "StaticMesh",
    "Material",
    "Texture2D",
]

from tech_connector.services.unreal.unreal_prototype_requests import (
    UNREAL_PROTOTYPE_VERBS as UNREAL_PROTOTYPE_VERBS,
    UNREAL_PROTOTYPE_FEATURE_ALIASES as UNREAL_PROTOTYPE_FEATURE_ALIASES,
    is_unreal_niagara_create_request as is_unreal_niagara_create_request,
    build_unreal_niagara_create_params as build_unreal_niagara_create_params,
    is_unreal_prototype_request as is_unreal_prototype_request,
    infer_unreal_prototype_template as infer_unreal_prototype_template,
    research_mode_from_settings as research_mode_from_settings,
    build_unreal_prototype_params as build_unreal_prototype_params,
)


from tech_connector.services.unreal.unreal_debug_requests import (
    UNREAL_DEBUG_TERMS as UNREAL_DEBUG_TERMS,
    is_unreal_debug_request as is_unreal_debug_request,
    extract_unreal_asset_paths as extract_unreal_asset_paths,
    _select_unreal_asset_path as _select_unreal_asset_path,
    _extract_blackboard_key_specs as _extract_blackboard_key_specs,
    _extract_sequencer_key_specs as _extract_sequencer_key_specs,
    build_unreal_debug_params as build_unreal_debug_params,
)


@dataclass(frozen=True)
class UnrealOperation:
    # The legacy wrappers distinguish scalar paths from arrays of paths.
    # Explicit operation schemas and wrapper annotations take precedence.
    untyped_required_schemas: ClassVar[dict[str, dict[str, Any]]] = {
        name: _PATH_TEXT
        for name in (
            "anim_bp_path", "folder_path", "asset_path", "level_path", "skeleton_path",
            "target_path", "blueprint_path", "skeletal_mesh_path", "character_blueprint_path",
            "destination_path", "class_path", "object_path", "sound_wave_path", "row_struct_path",
            "graph_path", "widget_blueprint_path", "behavior_tree_path", "blackboard_path",
            "sequence_path", "animation_path", "ik_rig_path", "source_ik_rig_path",
            "target_ik_rig_path", "retargeter_path", "rig_path", "anim_path", "anim_dict_path",
            "bp_path", "map_path", "level_sequence_path", "uproject_path", "script_path",
            "database_path", "control_rig_blueprint_path",
        )
    }
    untyped_required_schemas.update({
        name: {"type": "array", "items": _PATH_TEXT}
        for name in ("montage_paths", "imported_paths", "animation_paths")
    })

    key: str
    label: str
    function: str
    required: tuple[str, ...] = ()
    optional: dict[str, Any] = field(default_factory=dict)
    mutates_project: bool = False
    execution_host: str = "unreal"
    description: str = ""
    execution_mode: str = "host_native"
    delegation: dict[str, Any] = field(default_factory=dict)
    input_schema: dict[str, Any] = field(default_factory=dict)
    idempotent: bool = False
    inspection: dict[str, Any] = field(default_factory=dict)
    context_read_safe: bool = False
    preview: dict[str, Any] = field(default_factory=dict)
    invocation_contract: dict[str, Any] = field(default_factory=dict)
    script_globals: tuple[str, ...] | None = None
    script_global_modules: dict[str, str] = field(default_factory=dict)


def _spatial_game_inputs():
    from tech_connector.services.spatial_game_service import game_design_schema

    return _blueprint_input_schema(("design",), design=game_design_schema())


def _physics_property_input(owner):
    # These installed setters always save on success. Do not offer transient edits.
    return _blueprint_input_schema(
        ("asset_path", owner, "property_name", "value"),
        value={"type": ["boolean", "number", "string", "array", "object", "null"]},
        value_type={"type": "string"}, save={"type": "boolean", "const": True},
    )


_SNAPSHOT_TOKEN = r"rollback:[0-9]{8}T[0-9]{6}Z:[0-9a-f]{8}"

_BLUEPRINT_GRAPH_CHECKS = (
    "blueprint.development_context", "blueprint.compile", "blueprint.get_compile_errors",
)


UNREAL_OPERATIONS: dict[str, UnrealOperation] = {
    "script.run": UnrealOperation(
        key="script.run", label="Unreal Reviewed Python",
        function="tech_connector.bridges.unreal.unreal_dynamic_exec.run_reviewed_python",
        required=("code",), mutates_project=True,
        description="Run complete reviewed Python on the bound Unreal editor thread through the existing bridge. Each call has an isolated namespace; import dependencies and reacquire objects. Actor set_editor_property can reconstruct components even during PIE: reacquire components after such edits before changing them. Use inspected public APIs, actual result checks and explicit recovery. No implicit saving, retries or automatic scene rollback.",
        input_schema={"type":"object","required":["code"],"properties":{
            "code":{"type":"string","minLength":1,"maxLength":131072}},"additionalProperties":False},
        script_globals=("unreal", "__name__"), script_global_modules={"unreal":"unreal"},
        invocation_contract={"common":"Unreal actor set_editor_property may reconstruct components even during PIE. Reacquire component references after those editor-property changes before editing their geometry or state. Blueprint Transform inputs that reject inline defaults, including GameplayStatics SpawnTransform, can use a /Script/Engine.KismetMathLibrary:MakeTransform node with ReturnValue connected to that input."},
    ),
    "anim_graph.add_state_machine": UnrealOperation(
        key="anim_graph.add_state_machine",
        label="Unreal Anim Graph Add State Machine",
        function="unreal_tools.animation.add_state_machine",
        required=("anim_bp_path", "state_machine_name"),
        mutates_project=True,
        description="Add a new State Machine node to the AnimGraph of an Animation Blueprint.",
    ),
    "anim_graph.add_state": UnrealOperation(
        key="anim_graph.add_state",
        label="Unreal Anim Graph Add State",
        function="unreal_tools.animation.add_state",
        required=("anim_bp_path", "state_machine_name", "state_name"),
        optional={"animation_asset_path": ""},
        mutates_project=True,
        description="Add a state (with optional animation asset) to a State Machine inside an Animation Blueprint.",
    ),
    "anim_graph.add_transition_rule": UnrealOperation(
        key="anim_graph.add_transition_rule",
        label="Unreal Anim Graph Add Transition Rule",
        function="unreal_tools.animation.add_transition_rule",
        required=("anim_bp_path", "state_machine_name", "from_state", "to_state", "rule_expression"),
        mutates_project=True,
        description="Add a transition rule between two states inside an Animation Blueprint State Machine.",
    ),
    "anim_graph.wire_state_machine_to_output_pose": UnrealOperation(
        key="anim_graph.wire_state_machine_to_output_pose",
        label="Unreal Anim Graph Wire State Machine to Output Pose",
        function="unreal_tools.animation.wire_state_machine_to_output_pose",
        required=("anim_bp_path", "state_machine_name"),
        mutates_project=True,
        description="Wire a State Machine node's output to the Output Pose node in an Animation Blueprint.",
    ),
    "anim_graph.synthesize_transition_rule_expression": UnrealOperation(
        key="anim_graph.synthesize_transition_rule_expression",
        label="Unreal Anim Graph Synthesize Transition Rule Expression",
        function="unreal_tools.animation.synthesize_transition_rule_expression",
        required=("anim_bp_path", "state_machine_name", "from_state", "to_state", "rule_expression"),
        mutates_project=True,
        description="Synthesize and apply a transition rule expression (e.g. variable comparison) between two states.",
    ),
    "project.snapshot": UnrealOperation(
        key="project.snapshot",
        label="Unreal Project Snapshot",
        function="unreal_tools.project.project_snapshot",
        optional={"directory": "/Game/"},
        description="Gather loaded-level state plus core project asset inventory for model context.",
    ),
    "knowledge.search_sources": UnrealOperation(
        key="knowledge.search_sources",
        label="Search Knowledge Sources",
        function="tech_connector.services.knowledge_research_service.search_public_sources",
        required=("query",),
        execution_host="desktop",
        description="Search public sources for research.",
    ),
    "knowledge.extract_claims": UnrealOperation(
        key="knowledge.extract_claims",
        label="Extract Claims from Sources",
        function="tech_connector.services.knowledge_research_service.extract_public_source_claims",
        required=("sources",),
        execution_host="desktop",
        description="Extract claims from search results.",
    ),
    "knowledge.compare_approaches": UnrealOperation(
        key="knowledge.compare_approaches",
        label="Compare Approaches",
        function="tech_connector.services.unreal.technique_currency_service.compare_technique_candidates",
        required=("baseline", "candidates"),
        execution_host="desktop",
        description="Compare baseline technique against candidates.",
    ),
    "level.scan_loaded": UnrealOperation(
        key="level.scan_loaded",
        label="Unreal Loaded Level Scan",
        function="unreal_tools.level.scan_loaded_level",
        description="Inspect the current level. Return loaded actors, components, tags, selected actors, streaming level dependencies with package and visibility, duplicate actor names and labels, and light component active/inactive state, intensity and visibility grouped by folder. Check inventory_complete and inspection_gaps. Excludes World Partition cells and other maps.",
    ),
    "navigation.open_content_browser": UnrealOperation(
        key="navigation.open_content_browser",
        label="Unreal Open Content Browser",
        function="unreal_tools.navigation.open_content_browser",
        required=("folder_path",),
        optional={"new_browser": False},
        description="Open or focus an Unreal Content Browser at a requested package folder.",
    ),
    "navigation.open_asset": UnrealOperation(
        key="navigation.open_asset",
        label="Unreal Open Asset",
        function="unreal_tools.navigation.open_asset",
        required=("asset_path",),
        description="Open an Unreal asset editor for a requested package path.",
    ),
    "navigation.open_window": UnrealOperation(
        key="navigation.open_window",
        label="Unreal Open Editor Window",
        function="unreal_tools.navigation.open_window",
        required=("window_name",),
        description="Open a known Unreal editor tab or tool window by name.",
    ),
    "navigation.load_level": UnrealOperation(
        key="navigation.load_level",
        mutates_project=True,
        label="Unreal Load Level",
        function="unreal_tools.navigation.load_level",
        required=("level_path",),
        description="Load an Unreal map or level package in the editor.",
    ),
    "assets.dependencies": UnrealOperation(
        key="assets.dependencies",
        label="Unreal Asset Dependencies",
        function="unreal_tools.assets.get_dependencies",
        required=("asset_path",),
        optional={"recursive": True},
        description="Return dependency and reference data for a specific asset.",
    ),
    "assets.inspect": UnrealOperation(
        key="assets.inspect",
        label="Unreal Inspect Asset",
        function="unreal_tools.assets.inspect_asset",
        required=("asset_path",),
        optional={'allow_missing':False,'max_dependencies':128,'max_lods':8},
        context_read_safe=True,
        input_schema=_blueprint_input_schema(('asset_path',),allow_missing={'type':'boolean'},
            max_dependencies={'type':'integer','minimum':0,'maximum':256},max_lods={'type':'integer','minimum':1,'maximum':32}),
        description="Read exact asset registry identity, native type/lookup, bounded metadata/dependencies and StaticMesh LOD counts, reductions, screen sizes, bounds and materials. Does not build, compile, save, open an editor or switch levels. Unknown paths return a missing observation only with allow_missing=True. No full vertex/topology fingerprints; other asset implementations need focused inspection.",
    ),
    'level.preview_procedural_mesh_save': UnrealOperation(
        key='level.preview_procedural_mesh_save',label='Unreal Read Level and Generated Mesh Before Saving',
        function='unreal_tools.procedural_mesh_persistence.preview_procedural_mesh_save',
        required=('level_path','actor_name','component_name'),context_read_safe=True,
        input_schema=_blueprint_input_schema(('level_path','actor_name','component_name')),
        description='Read and bind an exact existing /Game level package and a native Actor-owned procedural instance component. No save or level changes. Blueprint-created components and external actors are not supported.'),
    'level.save_procedural_mesh': UnrealOperation(
        key='level.save_procedural_mesh',label='Unreal Save Generated Mesh in the Reviewed Level',
        function='unreal_tools.procedural_mesh_persistence.save_procedural_mesh_level',
        required=('level_path','actor_name','component_name','expected_context_fingerprint'),mutates_project=True,
        input_schema=_blueprint_input_schema(('level_path','actor_name','component_name','expected_context_fingerprint')),
        preview={'operation':'level.preview_procedural_mesh_save','prepare_in_plan':True,'require_plan_binding':True,
            'fingerprint_parameter':'expected_context_fingerprint','result_path':'result.context_fingerprint',
            'identity_parameters':['level_path','actor_name','component_name']},
        inspection={'operation':'level.inspect_procedural_mesh_save','result_params':{'audit':'result.audit'},
                    'assertions':{'ok':{'equals':True}}},
        description='Save the exact reviewed open level with its generated native procedural mesh sections. Writes the whole named level package, not any other dirty package. Does not rebuild geometry, switch levels, start Play, or qualify a cooked build.'),
    'level.inspect_procedural_mesh_save': UnrealOperation(
        key='level.inspect_procedural_mesh_save',label='Unreal Verify Saved Level File and Unchanged Sections',
        function='unreal_tools.procedural_mesh_persistence.inspect_procedural_mesh_save',required=('audit',),context_read_safe=True,
        input_schema={'type':'object','required':['audit'],'properties':{'audit':{'type':'object'}},'additionalProperties':False},
        description='Read the saved file digest and live native section fingerprints from the approved writer audit; no editing, reopening or Play.'),
    'assets.preview_static_mesh_lods': UnrealOperation(
        key='assets.preview_static_mesh_lods',label='Unreal Preview Batch Static Mesh LODs',
        function='unreal_tools.static_mesh_lods.preview_static_mesh_lods',required=('asset_paths',),context_read_safe=True,
        input_schema={'type':'object','required':['asset_paths'],'properties':{'asset_paths':{'type':'array','minItems':1,'maxItems':8,'items':{'type':'string','minLength':1}}},'additionalProperties':False},
        description='Read exact existing project StaticMeshes, identities, source geometry revisions, native reduction/build settings, screens and authored materials. Returns context_fingerprint without editing, building, saving or changing levels. Bounded to 8 meshes and 100,000 triangle corners plus vertices.'),
    'assets.configure_static_mesh_lods': UnrealOperation(
        key='assets.configure_static_mesh_lods',label='Unreal Generate Verified Batch Static Mesh LODs',
        function='unreal_tools.static_mesh_lods.configure_static_mesh_lods',
        required=('asset_paths','triangle_ratios','screen_sizes','expected_context_fingerprint'),mutates_project=True,
        input_schema={'type':'object','required':['asset_paths','triangle_ratios','screen_sizes','expected_context_fingerprint'],
            'properties':{'asset_paths':{'type':'array','minItems':1,'maxItems':8,'items':{'type':'string','minLength':1}},
                'triangle_ratios':{'type':'array','minItems':1,'maxItems':8,'items':{'type':'number','exclusiveMinimum':0,'maximum':1}},
                'screen_sizes':{'type':'array','minItems':1,'maxItems':8,'items':{'type':'number','exclusiveMinimum':0,'maximum':1}},
                'expected_context_fingerprint':{'type':'string','minLength':1}},'additionalProperties':False},
        preview={'operation':'assets.preview_static_mesh_lods','prepare_in_plan':True,'fingerprint_parameter':'expected_context_fingerprint',
            'result_path':'result.context_fingerprint','identity_parameters':['asset_paths']},
        inspection={'operation':'assets.inspect_static_mesh_lods','result_params':{'audit':'result.audit'},'assertions':{'ok':{'equals':True}}},
        invocation_contract={'common':'Generates actual static-mesh LOD geometry for every asset_paths target using the same triangle_ratios and manual screen_sizes. Ratios start at 1 for unchanged LOD0 and decrease; each array describes 1-8 LODs. Verifies actual rendered triangle reduction and screens, exact LOD0 geometry/build settings and authored material assignments/overrides. Proves recovery on temporary geometry before editing, restores changed targets on failure, and returns a bounded native undo checkpoint and audit. No saves, level changes or unrelated mesh edits. Native automatic UV-density recalculation is allowed; authored density overrides are preserved.'},
        description='Apply the same real autogenerated static-mesh LOD profile to 1-8 existing project meshes, with manual screen thresholds and actual geometry-reduction verification. Preserve LOD0 geometry, authored materials, unrelated assets and the current level. Ratios are fractions (100%,50%,25% means [1,0.5,0.25]). Always leaves changes unsaved. Uses a controller-prepared preview revision, checkpoint, verified rollback/undo and separate inspection. Requires the native bridge unsaved-reflection capability and an exactly recoverable source profile; rejects stale or oversized geometry before edits.'),
    'assets.inspect_static_mesh_lods': UnrealOperation(
        key='assets.inspect_static_mesh_lods',label='Unreal Inspect Verified Batch Static Mesh LODs',
        function='unreal_tools.static_mesh_lods.inspect_static_mesh_lods',required=('audit',),
        input_schema={'type':'object','required':['audit'],'properties':{'audit':{'type':'object'}},'additionalProperties':False},
        description='Independently read actual LOD counts, geometry reduction, screen thresholds, LOD0 geometry/build state and authored materials using the writer audit and live checkpoint. Refuses changed assets or altered audit profiles. Does not generate, pose, save or change levels.'),
    'assets.undo_static_mesh_lods': UnrealOperation(
        key='assets.undo_static_mesh_lods',label='Unreal Undo Batch Static Mesh LODs',
        function='unreal_tools.static_mesh_lods.undo_static_mesh_lods',required=('checkpoint_id',),mutates_project=True,
        input_schema=_blueprint_input_schema(('checkpoint_id',)),
        description='Restore the exact recoverable source LOD geometry, build/reduction settings, screen sizes/mode and full material state from a bounded native checkpoint. Refuse later changes. Return a checkpoint for redo. No saves or level changes; the two-entry cache expires with the host or eviction.'),
    "blueprint.scan": UnrealOperation(
        key="blueprint.scan",
        label="Unreal Scan Blueprint",
        function="tech_connector.bridges.unreal.unreal_blueprint_inspection.scan_blueprint_by_query",
        optional={"asset_path": "", "include_graphs": True, "include_defaults": True},
        description="Return Blueprint variables, functions, components, parent class, interfaces, event graph features, and compile status.",
    ),
    "blueprint.assess_features": UnrealOperation(
        key="blueprint.assess_features",
        label="Unreal Assess Blueprint Features",
        function="tech_connector.bridges.unreal.unreal_blueprint_inspection.assess_blueprint_features",
        optional={"asset_path": "", "feature_query": "", "max_related_blueprints": 12},
        description="Trace read-only feature and ability evidence through the active Blueprint, Blueprint parents, and referenced managers.",
    ),
    "blueprint.development_context": UnrealOperation(
        key="blueprint.development_context",
        label="Unreal Blueprint Development Context",
        function="tech_connector.bridges.unreal.unreal_development_context.collect_blueprint_development_context",
        optional={"asset_path": "", "query": "", "max_assets": 12, "max_chars": 14000, "graph_names": None, "allow_missing": False},
        input_schema=_blueprint_input_schema(asset_path={"type": "string"}, query={"type": "string"},
            max_assets={"type": "integer", "minimum": 1, "maximum": 24}, max_chars={"type": "integer", "minimum": 2000, "maximum": 48000},
            graph_names={"type": ["array", "null"], "items": {"type": "string"}}, allow_missing={"type": "boolean"}),
        description="Read actual Blueprint inheritance, components, variable defaults, related Blueprint implementations and revision fingerprints. Request exact graph_names for node/pin/link evidence before editing. Does not open editors or compile/save assets.",
    ),
    "level.create_replay_room": UnrealOperation(
        key="level.create_replay_room",label="Create Playable Replay Puzzle Room",
        function="unreal_tools.replay_room.create_replay_room",
        required=("map_path","player_blueprint","echo_mesh","echo_material","plate_a_tag","plate_b_tag","echo_tag","exit_tag"),
        optional={"plate_distance":480.0},mutates_project=True,
        input_schema=_blueprint_input_schema(("map_path","player_blueprint","echo_mesh","echo_material","plate_a_tag","plate_b_tag","echo_tag","exit_tag"),
            **{k:{"type":"string"} for k in ("map_path","player_blueprint","echo_mesh","echo_material","plate_a_tag","plate_b_tag","echo_tag","exit_tag")},
            plate_distance={"type":"number","minimum":300,"maximum":1200}),
        description="Create a new editable room with a possessed character, a skinned echo, two tagged pressure plates, lighting, and a physical exit. Requires the replay and gate components on the player.",
    ),
    "blueprint.author_paired_gate": UnrealOperation(
        key="blueprint.author_paired_gate",label="Author Paired Pressure Plate Exit",
        function="unreal_tools.replay_graph.author_paired_gate",
        required=("asset_path","replay_path","plate_a_tag","plate_b_tag","exit_tag","echo_tag"),
        optional={"plate_radius":115.0,"exit_radius":60.0,"restart_key":"R","save":False},
        input_schema=_blueprint_input_schema(("asset_path","replay_path","plate_a_tag","plate_b_tag","exit_tag","echo_tag"),
            **{k:{"type":"string"} for k in ("asset_path","replay_path","plate_a_tag","plate_b_tag","exit_tag","echo_tag","restart_key")},
            plate_radius={"type":"number","exclusiveMinimum":0}, exit_radius={"type":"number","exclusiveMinimum":0}, save={"type":"boolean"}),
        mutates_project=True,
        description="Author an actor component Blueprint that gates a tagged physical exit on two different occupants (player and active replay), detects a win and restarts the loaded level.",
    ),
    "blueprint.author_path_echo": UnrealOperation(
        key="blueprint.author_path_echo", label="Author Recorded Transform Echo",
        function="unreal_tools.replay_graph.author_path_echo",
        required=("asset_path","recorder_path","echo_tag"), optional={"hold_seconds":8.0,"anchor_key":"Q","save":False},
        input_schema=_blueprint_input_schema(("asset_path","recorder_path","echo_tag"),
            asset_path={"type":"string"},recorder_path={"type":"string"},echo_tag={"type":"string"},
            hold_seconds={"type":"number","minimum":0.1,"maximum":120},anchor_key={"type":"string"},save={"type":"boolean"}),
        mutates_project=True,
        description="Build an editable actor component Blueprint to play recorded transforms forward on one tagged actor after a compatible owner's Personal Rewind ends. Hold the final location for hold_seconds.",
    ),
    "blueprint.bind_animation_blueprint": UnrealOperation(
        key="blueprint.bind_animation_blueprint",
        label="Unreal Bind Skeletal Mesh to Animation Blueprint",
        function="unreal_tools.blueprint_anim_binding.bind_animation_blueprint",
        required=("blueprint_path", "component_name", "anim_blueprint_path"),
        optional={"save": False}, mutates_project=True, idempotent=True,
        input_schema=_blueprint_input_schema(("blueprint_path", "component_name", "anim_blueprint_path"),
            component_name={"type": "string"}, anim_blueprint_path={"type": "string",
                "description": "Exact Animation Blueprint package path as supplied by the user, e.g. /Game/Anims/ABP_Run. Supply the asset package, without a generated class suffix."}, save={"type": "boolean"}),
        inspection={"operation": "blueprint.inspect_animation_binding",
            "identity_params": ["blueprint_path", "component_name"],
            "params": {"blueprint_path": "blueprint_path", "component_name": "component_name"},
            "checks": {"anim_blueprint_path": "anim_blueprint_path"}, "per_stage": True},
        description="Assign an existing Animation Blueprint to one exact skeletal mesh component owned by the target Blueprint. Verifies matching skeleton, recompiles and reads back the binding. Does not edit the Animation Blueprint or component defaults outside the target package.",
    ),
    "blueprint.inspect_animation_binding": UnrealOperation(
        key="blueprint.inspect_animation_binding",
        label="Unreal Inspect Skeletal Mesh Animation Binding",
        function="unreal_tools.blueprint_anim_binding.inspect_animation_binding",
        required=("blueprint_path", "component_name"), context_read_safe=True,
        input_schema=_blueprint_input_schema(("blueprint_path", "component_name"), component_name={"type": "string"}),
        description="Read the exact compiled animation class assigned to one target-owned skeletal mesh component. Does not compile or edit.",
    ),
    "blueprint.add_component": UnrealOperation(
        key="blueprint.add_component",
        label="Unreal Add Blueprint Component",
        function="unreal_tools.blueprint.add_component",
        required=("blueprint_path", "component_class", "component_name"),
        optional={"asset_path": "", "attach_bone": "", "socket_name": "", "save": True, "parent_component": ""},
        input_schema=_blueprint_input_schema(('blueprint_path','component_class','component_name'),
            component_class={'type':'string'},component_name={'type':'string'},asset_path={'type':'string'},
            attach_bone={'type':'string'},socket_name={'type':'string'},save={'type':'boolean'},
            parent_component={'type':'string', 'description':'Exact existing SceneComponent variable on this Blueprint.'}),
        mutates_project=True,
        description="Add a Blueprint component with compile/save readback. For scene hierarchy use parent_component. "
                    "attach_bone and socket_name specify sockets only. Existing components cannot be reparented here.",
    ),
    "input.create_action": UnrealOperation(
        key="input.create_action",
        label="Unreal Create Input Action",
        function="tech_connector.bridges.unreal.unreal_enhanced_input.create_input_action",
        required=("asset_path",),
        optional={"value_type": "boolean", "description": "", "save": True, "dry_run": False},
        mutates_project=True,
        input_schema=_blueprint_input_schema(("asset_path",),
            value_type={"type":"string","description":"Boolean, Axis1D, Axis2D or Axis3D. No suffixes.",
                        "pattern": "^("+"|".join("".join(
                            f"[{c}{c.upper()}]" if c.isalpha() else c for c in s)
                            for s in VALUE_TYPES)+"|[aA][xX][iI][sS]_[123][dD])$"}, description={"type":"string"},
            save={"type":"boolean"}, dry_run={"type":"boolean"}),
        invocation_contract={"related_operations":["input.create_mapping_context","input.add_mapping",
                                                   "input.inspect_mapping_context"],
                             "common":"Create one InputAction asset and check the reloaded value type. "
                                      "A separate InputMappingContext owns the bindings."},
        description="Create or validate an Enhanced Input Action (IA) and verify its saved asset state.",
    ),
    "input.create_mapping_context": UnrealOperation(
        key="input.create_mapping_context", label="Unreal Create Input Mapping Context",
        function="tech_connector.bridges.unreal.unreal_enhanced_input.create_mapping_context",
        required=("asset_path",), optional={"save": True, "dry_run": False},
        mutates_project=True, idempotent=True,
        input_schema=_blueprint_input_schema(("asset_path",),save={"type":"boolean"},dry_run={"type":"boolean"}),
        invocation_contract={"related_operations":["input.create_action","input.add_mapping",
                                                   "input.inspect_mapping_context"]},
        description="Create and save an Enhanced Input Mapping Context (IMC) or validate its identity without replacing existing bindings.",
    ),
    "input.inspect_mapping_context": UnrealOperation(
        key="input.inspect_mapping_context", label="Unreal Inspect Input Mapping Context",
        function="tech_connector.bridges.unreal.unreal_enhanced_input.inspect_mapping_context",
        required=("mapping_context_path",), context_read_safe=True,
        input_schema=_blueprint_input_schema(("mapping_context_path",)),
        description="Read every default Enhanced Input key binding, action path, value type, invalid action and duplicate count.",
    ),
    "input.add_mapping": UnrealOperation(
        key="input.add_mapping",
        label="Unreal Add Input Mapping",
        function="tech_connector.bridges.unreal.unreal_enhanced_input.add_mapping",
        required=("mapping_context_path", "action_path", "key_name"),
        optional={"save": True, "dry_run": False},
        mutates_project=True,
        idempotent=True,
        input_schema=_blueprint_input_schema(("mapping_context_path","action_path","key_name"),
                                             save={"type":"boolean"},dry_run={"type":"boolean"}),
        invocation_contract={"related_operations":["input.create_action","input.create_mapping_context",
                                                   "input.inspect_mapping_context"],
                             "common":"Requires an existing IMC and action. Add the named key once, "
                                      "or verify the binding already exists exactly once. dry_run checks "
                                      "would_add without changing the context."},
        description="Idempotently add and verify a key mapping in an Enhanced Input Mapping Context.",
    ),
    "gameplay.create_stamina_component": UnrealOperation(
        key="gameplay.create_stamina_component",
        label="Unreal Create Stamina Component",
        function="tech_connector.bridges.unreal.unreal_stamina_sprint_feature.create_stamina_component",
        mutates_project=True,
        description="Create and compile the approved reusable stamina component and clean function graphs.",
    ),
    "gameplay.integrate_stamina_character": UnrealOperation(
        key="gameplay.integrate_stamina_character",
        label="Unreal Integrate Stamina Character",
        function="tech_connector.bridges.unreal.unreal_stamina_sprint_feature.integrate_stamina_character",
        mutates_project=True,
        description="Add the stamina component and IA_Sprint graph glue to BP_ThirdPersonCharacter.",
    ),
    "gameplay.validate_stamina_feature": UnrealOperation(
        key="gameplay.validate_stamina_feature",
        mutates_project=True,
        label="Unreal Validate Stamina Feature",
        function="tech_connector.bridges.unreal.unreal_stamina_sprint_feature.validate_stamina_feature",
        description="Compile and read back stamina variables, functions, component, input mappings, and graph layout.",
    ),
    "diagnostics.read_log_errors": UnrealOperation(
        key="diagnostics.read_log_errors",
        label="Unreal Read Recent Log Errors",
        function="tech_connector.bridges.unreal.unreal_diagnostics.read_recent_log_errors",
        optional={"contains": "", "limit": 100, "max_bytes": 2000000},
        description="Read a bounded tail of the active Unreal project log and return deduplicated runtime/compiler errors with occurrence counts.",
    ),
    "animation.find_compatible": UnrealOperation(
        key="animation.find_compatible",
        label="Unreal Compatible Animation Search",
        function="unreal_tools.animation.find_compatible_animations",
        required=("skeleton_path",),
        optional={"directory": "/Game/"},
        description="Find animation assets compatible with a skeleton before building animation systems.",
    ),
    "animation.create_anim_bp": UnrealOperation(
        key="animation.create_anim_bp",
        label="Unreal Create Animation Blueprint",
        function="unreal_tools.animation.create_or_update_animation_blueprint",
        required=("skeleton_path", "asset_path"),
        optional={"template": "locomotion"},
        mutates_project=True,
        description="Create or update an Animation Blueprint from a known template.",
    ),
    "motion_matching.create_database": UnrealOperation(
        key="motion_matching.create_database",
        label="Unreal Create Motion Matching Database",
        function="unreal_tools.motion_matching.create_pose_search_database",
        required=("skeleton_path", "animation_paths", "asset_path"),
        optional={"schema_path": "", "sample_rate": 30},
        mutates_project=True,
        description="Create a Pose Search database using compatible animations.",
    ),
    "niagara.create_emitter": UnrealOperation(
        key="niagara.create_emitter",
        label="Unreal Create Niagara Emitter",
        function="unreal_tools.niagara.create_emitter",
        required=("asset_path",),
        optional={"template": "empty", "parameters": {}},
        mutates_project=True,
        description="Create a Niagara emitter from a controlled template or safe default.",
    ),
    "niagara.inspect_system": UnrealOperation(
        key="niagara.inspect_system",
        label="Unreal Inspect Niagara System",
        function="unreal_tools.niagara.inspect_system",
        required=("asset_path",),
        description="Inspect a Niagara system or emitter and return emitter/user parameter/renderer/module summary.",
    ),
    "niagara.list_module_inputs": UnrealOperation(
        key="niagara.list_module_inputs",
        label="Unreal List Niagara Module Inputs",
        function="unreal_tools.niagara.list_module_inputs",
        required=("asset_path",),
        optional={"emitter_name": ""},
        description="List reflectable Niagara module/script inputs for a system or emitter.",
    ),
    "niagara.set_user_parameter": UnrealOperation(
        key="niagara.set_user_parameter",
        label="Unreal Set Niagara User Parameter",
        function="unreal_tools.niagara.set_user_parameter",
        required=("asset_path", "parameter_name", "value"),
        optional={"value_type": "auto"},
        mutates_project=True,
        description="Set a user/exposed Niagara parameter on a system or emitter when exposed through editor reflection.",
    ),
    "niagara.set_renderer_property": UnrealOperation(
        key="niagara.set_renderer_property",
        label="Unreal Set Niagara Renderer Property",
        function="unreal_tools.niagara.set_renderer_property",
        required=("asset_path", "property_name", "value"),
        optional={"emitter_name": "", "renderer_index": 0, "value_type": "auto"},
        mutates_project=True,
        description="Set a renderer property on a Niagara emitter renderer when exposed through editor reflection.",
    ),
    "niagara.set_module_input": UnrealOperation(
        key="niagara.set_module_input",
        label="Unreal Set Niagara Module Input",
        function="unreal_tools.niagara.set_module_input",
        required=("asset_path", "module_name", "input_name", "value"),
        optional={"emitter_name": "", "script_usage": "", "value_type": "auto"},
        mutates_project=True,
        description="Set a module/script input on a Niagara emitter or system when exposed through editor reflection.",
    ),
    "niagara.add_to_level": UnrealOperation(
        key="niagara.add_to_level",
        label="Unreal Add Niagara To Level",
        function="unreal_tools.niagara.add_to_level",
        required=("asset_path",),
        optional={"location": None, "attach_to_selected_actor": False},
        mutates_project=True,
        description="Spawn a Niagara system/actor into the current level, optionally using the current selection as context.",
    ),
    "physics.set_body_property": UnrealOperation(
        key="physics.set_body_property",
        label="Unreal Set Physics Body Property",
        function="unreal_tools.physics.set_body_property",
        required=("asset_path", "body_name", "property_name", "value"),
        input_schema=_physics_property_input("body_name"),
        optional={"save": True, "value_type": "auto"},
        mutates_project=True,
        description="Set a common tunable property on a PhysicsAsset body instance, such as mass or damping.",
    ),
    "physics.list_bodies": UnrealOperation(
        key="physics.list_bodies",
        label="Unreal List Physics Bodies",
        function="unreal_tools.physics.list_bodies",
        required=("asset_path",),
        context_read_safe=True,
        input_schema=_blueprint_input_schema(('asset_path',)),
        description="List discovered bodies in a PhysicsAsset along with likely editable fields.",
    ),
    "physics.list_constraints": UnrealOperation(
        key="physics.list_constraints",
        label="Unreal List Physics Constraints",
        function="unreal_tools.physics.list_constraints",
        required=("asset_path",),
        context_read_safe=True,
        input_schema=_blueprint_input_schema(('asset_path',)),
        description="List discovered constraints in a PhysicsAsset along with likely editable fields.",
    ),
    "physics.set_constraint_property": UnrealOperation(
        key="physics.set_constraint_property",
        label="Unreal Set Physics Constraint Property",
        function="unreal_tools.physics.set_constraint_property",
        required=("asset_path", "constraint_name", "property_name", "value"),
        input_schema=_physics_property_input("constraint_name"),
        optional={"save": True, "value_type": "auto"},
        mutates_project=True,
        description="Set a common tunable property on a PhysicsAsset constraint instance, such as disable_collision or motion mode.",
    ),
    "physics.set_profile_property": UnrealOperation(
        key="physics.set_profile_property",
        label="Unreal Set Physics Profile Property",
        function="unreal_tools.physics.set_profile_property",
        required=("asset_path", "profile_name", "property_name", "value"),
        input_schema=_physics_property_input("profile_name"),
        optional={"save": True, "value_type": "auto"},
        mutates_project=True,
        description="Set a tunable property on a PhysicsAsset profile when exposed through editor reflection.",
    ),
    "blueprint.create_from_template": UnrealOperation(
        key="blueprint.create_from_template",
        label="Unreal Blueprint From Template",
        function="unreal_tools.blueprint.create_from_template",
        input_schema=_blueprint_input_schema(("template", "asset_path"),
            template={"type": "string", "enum": ["actor", "character", "locomotion", "climbing", "animation_child"],
                "x-user-literals": {"actor": r"\b(?:create|build|make)\s+(?:an?\s+)?(?:new\s+)?Actor\s+Blueprint\b",
                                    "character": r"\b(?:create|build|make)\s+(?:an?\s+)?(?:new\s+)?Character\s+Blueprint\b"},
                "description": "Use actor for an Actor Blueprint or character for a Character Blueprint. Use animation_child with parent_class set to an existing Animation Blueprint package to inherit its skeleton and graphs."},
            asset_path={"type": "string"}, parent_class={"type": "string"},
            require_new={"type": "boolean",
                "description": "Reject an occupied destination without editing or saving its asset."},
            parameters={"type": "object", "additionalProperties": False},save={"type":"boolean"}),
        idempotent=True,
        required=("template", "asset_path"),
        optional={"parent_class": "", "parameters": {}, "save": True, "require_new": False},
        mutates_project=True,
        description="Create or load a Blueprint subclass and compile it. Template selects the parent. "
                    "No custom components, variables, event handlers or gameplay logic are authored.",
        invocation_contract={"declaration_only": True, "inherits_from": "parent_class",
                             "assembly": {
                                 "authoring_subjects": ["Actor Blueprint", "Character Blueprint",
                                                        "reusable actor", "reusable Blueprint"],
                                 "part_subjects": ["SceneComponent", "StaticMeshComponent", "SkeletalMeshComponent",
                                                   "CameraComponent", "SpringArmComponent", "AudioComponent",
                                                   "PointLightComponent", "SpotLightComponent", "BoxComponent",
                                                   "SphereComponent", "CapsuleComponent", "collision box",
                                                   "box collider", "box collision", "sphere collision",
                                                   "capsule collision", "spring arm"],
                                 "related_operations": ["blueprint.add_component", "blueprint.development_context",
                                                        "blueprint.create_variable", "blueprint.apply_graph_spec"],
                             },
                             "common": "Creates or loads the subclass and compiles it. For custom behavior "
                                       "use separate component, member and graph authoring calls. A subsequent "
                                       "edit needs its own compilation and inspection."},
    ),
    "blueprint.compile": UnrealOperation(
        key="blueprint.compile",
        label="Unreal Compile Blueprint",
        function="unreal_tools.blueprint.compile_blueprint",
        required=("asset_path",),
        optional={"save": None},
        input_schema=_blueprint_input_schema(("asset_path",), save={"type": ["boolean", "null"]}),
        mutates_project=True,
        description="Compile a Blueprint and check its status. Standalone compilation does not save by default. A batch can save its edits once on success.",
    ),
    "gameplay.create_spatial_game": UnrealOperation(
        key="gameplay.create_spatial_game", label="Unreal Create Playable Spatial Game",
        function="unreal_tools.spatial_game.create_game", required=("design",),
        input_schema=_spatial_game_inputs(), mutates_project=True,
        description="Create one new top-down arena map with a playable pawn, trigger actors, "
                    "score, timed outcomes, restart controls and a HUD. Requires the TCSpatialGame "
                    "runtime plugin. The map title determines a new path. Existing assets are refused.",
        inspection={"operation": "gameplay.inspect_spatial_game", "per_stage": True,
                    "checks": {"design": "design"}, "assertions": {"saved": {"equals": True}}},
        invocation_contract={"related_operations": ["gameplay.inspect_spatial_game", "runtime.pie_begin",
            "runtime.pie_status", "runtime.inject_key", "runtime.inspect_spatial_game", "runtime.pie_end"]},
    ),
    "gameplay.inspect_spatial_game": UnrealOperation(
        key="gameplay.inspect_spatial_game", label="Unreal Inspect Spatial Game Map",
        function="unreal_tools.spatial_game.inspect_game", context_read_safe=True,
        description="Read the active editor map's saved state, player, rules, HUD binding and "
                    "placed trigger definitions. Gameplay must be verified in Play in Editor.",
    ),
    "gameplay.prototype_from_template": UnrealOperation(
        key="gameplay.prototype_from_template",
        label="Unreal Gameplay Prototype From Template",
        function="unreal_tools.gameplay.prototype_from_template",
        required=("template", "target_path"),
        optional={"parameters": {}},
        mutates_project=True,
        description="Create a gameplay prototype from an approved template.",
    ),
    "validate.references": UnrealOperation(
        key="validate.references",
        mutates_project=True,
        label="Unreal Validate References",
        function="unreal_tools.validate.references",
        optional={"paths": [], "compile_blueprints": True, "save": False},
        description="Validate references and optionally compile touched Blueprints.",
    ),
    "project.debug": UnrealOperation(
        key="project.debug",
        label="Unreal Project Debug",
        function="unreal_tools.project.project_debug",
        optional={
            "directory": "/Game/",
            "paths": [],
            "compile_blueprints": True,
            "save": False,
        },
        mutates_project=True,
        description="Scan project/level state, validate references, compile Blueprints when supported, and report what is broken plus suggested fixes.",
    ),
    "rollback.latest": UnrealOperation(
        key="rollback.latest",
        label="Unreal Inspect Most Recent Rollback Journal Entry",
        function="unreal_tools.rollback.latest",
        context_read_safe=True,
        description="Read the latest entry in the current Unreal project's rollback journal without changing assets.",
    ),
    "rollback.record_asset_snapshot": UnrealOperation(
        key="rollback.record_asset_snapshot",
        label="Record Unreal Asset Snapshot",
        function="unreal_tools.rollback.record_asset_snapshot",
        required=("asset_path",),
        optional={"reason": "", "operation": "", "metadata": {}},
        mutates_project=True,
        description="Record an asset snapshot and verify the saved copy before relying on its journal token.",
    ),
    "rollback.restore_asset_snapshot": UnrealOperation(
        key="rollback.restore_asset_snapshot",
        label="Restore Unreal Asset Snapshot by Verified Token",
        function="unreal_tools.rollback.restore_asset_snapshot",
        required=("token",),
        input_schema={"type": "object", "additionalProperties": False, "required": ["token"],
                      "properties": {"token": {"type": "string", "pattern": "^" + _SNAPSHOT_TOKEN + "$",
                                               "maxLength": 34}}},
        mutates_project=True,
        description="Restore a verified saved snapshot by explicit token only when the original asset path is vacant.",
    ),
    "network.inspect_authority_flow": UnrealOperation(
        key="network.inspect_authority_flow",
        label="Inspect Unreal Authority Flow",
        function="unreal_tools.networking.inspect_authority_flow",
        required=("blueprint_path",),
        optional={
            "required_variables": [],
            "required_server_rpcs": [],
            "required_onrep_functions": [],
        },
        description="Read back replicated properties, RPC functions, authority nodes, and compile state.",
    ),
    "skeletal.inspect_bones": UnrealOperation(
        key="skeletal.inspect_bones",
        label="Inspect Unreal Skeletal Mesh Bones",
        function="unreal_tools.skeletal.inspect_bones",
        required=("skeletal_mesh_path",),
        optional={"include_hierarchy": True},
        context_read_safe=True,
        description="Read bone names and hierarchy from a SkeletalMesh before attachment or retargeting.",
    ),
    "runtime.pie_begin": UnrealOperation(
        key="runtime.pie_begin",
        label="Unreal Begin PIE",
        function="unreal_tools.runtime.begin_pie",
        mutates_project=True,
        optional={"simulate": False},
        description="Request Play In Editor and report whether PIE was already active or started.",
    ),
    "runtime.inspect_spatial_game": UnrealOperation(
        key="runtime.inspect_spatial_game", label="Unreal Inspect Spatial Game In Play",
        function="unreal_tools.spatial_game.play_state", context_read_safe=True,
        description="Inspect actual player possession, camera, HUD, score, time left, round, phase, "
                    "position in metres and remaining markers in a single active PIE world.",
    ),
    "runtime.pie_status": UnrealOperation(
        key="runtime.pie_status",
        label="Unreal Inspect PIE Status",
        function="unreal_tools.runtime.pie_status",
        description="Read the current PIE lifecycle state and available PIE worlds.",
    ),
    "runtime.pie_end": UnrealOperation(
        key="runtime.pie_end",
        label="Unreal End PIE",
        function="unreal_tools.runtime.end_pie",
        mutates_project=True,
        description="Request PIE shutdown and report the observed prior state.",
    ),
    "runtime.inject_key": UnrealOperation(
        key="runtime.inject_key",
        label="Unreal Inject PIE Key",
        function="unreal_tools.runtime.inject_key",
        mutates_project=True,
        required=("key_name",),
        optional={"pressed": True},
        description="Inject a public keyboard input into the active PIE viewport through AIStudioBridge.",
    ),
    "runtime.inspect_character": UnrealOperation(
        key="runtime.inspect_character",
        label="Unreal Inspect Character In PIE",
        function="unreal_tools.runtime.inspect_character",
        required=("character_blueprint_path",),
        optional={"expected_anim_class_contains": "", "property_names": []},
        description="Observe a live PIE character, its requested properties, active AnimInstance, and active montage.",
    ),
    "runtime.inspect_actor_state": UnrealOperation(
        key="runtime.inspect_actor_state",
        label="Unreal Inspect Live Gameplay Actor State",
        function="unreal_tools.runtime.inspect_actor_state",
        required=("actor_name",),
        optional={"property_names": [], "component_name": ""},
        description="Read an exact live PIE actor's position and named scalar Blueprint properties. Supports an exact component name. Rejects editor-world lookalikes, absent or ambiguous actors and missing properties.",
    ),
    "runtime.validate_character_montages": UnrealOperation(
        key="runtime.validate_character_montages",
        label="Unreal Validate Character Montages In PIE",
        function="unreal_tools.runtime.validate_character_montages",
        mutates_project=True,
        required=("character_blueprint_path", "montage_paths"),
        optional={"expected_anim_class_contains": ""},
        description="Play and observe montage assets on the live character AnimInstance; asset existence alone is not accepted.",
    ),
    "runtime.pie_validate": UnrealOperation(
        key="runtime.pie_validate",
        label="Unreal Validate PIE Scenario",
        function="unreal_tools.runtime.pie_validate",
        mutates_project=True,
        optional={"target_assets": [], "expected": {}, "start_pie": False},
        description="Fail-closed PIE validation of target assets and structured runtime expectations.",
    ),
    "runtime.multiplayer_pie_validate": UnrealOperation(
        key="runtime.multiplayer_pie_validate",
        label="Unreal Multiplayer PIE Validation",
        function="unreal_tools.runtime.multiplayer_pie_validate",
        mutates_project=True,
        optional={
            "target_assets": [],
            "expected": {},
            "client_count": 2,
            "start_pie": True,
        },
        description="Configure and inspect a multi-client PIE session with structured readback proof.",
    ),
    "semantic_index.record_runtime_observation": UnrealOperation(
        key="semantic_index.record_runtime_observation",
        label="Record Unreal Runtime Observation",
        function="tech_connector.services.unreal.semantic_project_index_service.record_unreal_runtime_observation",
        required=("scenario_key", "status", "assertions", "evidence"),
        optional={"subject_key": "", "project_root": None},
        execution_host="desktop",
        description="Persist structured PIE evidence in the project semantic index.",
    ),
    "feature.execute_generic_plan": UnrealOperation(
        key="feature.execute_generic_plan",
        label="Unreal Execute Generic Feature Plan",
        function="tech_connector.services.unreal.orchestration.execute_generic_plan",
        required=("plan",),
        optional={"dry_run": True},
        execution_host="desktop",
        description="Validate generic approved-plan execution readiness without embedding feature recipes.",
    ),
    # ── Expanded DCC Operation Catalog ──

    # ── Asset Management Additions ──
    "asset.inspect_presence": UnrealOperation(
        key="asset.inspect_presence", label="Inspect project asset presence",
        function="unreal_tools.assets.inspect_asset_presence", required=("asset_paths",),
        input_schema=_blueprint_input_schema(("asset_paths",), asset_paths={"anyOf":[
            dict(_PATH_TEXT), {"type":"array","minItems":1,"items":dict(_PATH_TEXT)}]}),
        context_read_safe=True, description="Report remaining assets under /Game after registry discovery."),
    "asset.delete": UnrealOperation(
        key="asset.delete",
        label="Unreal Delete Assets",
        function="unreal_tools.assets.delete_assets",
        required=("asset_paths",),
        input_schema=_blueprint_input_schema(("asset_paths",), asset_paths={"anyOf": [
            dict(_PATH_TEXT), {"type": "array", "minItems": 1, "items": dict(_PATH_TEXT)},
        ]}),
        mutates_project=True,
        inspection={"operation":"asset.inspect_presence","params":{"asset_paths":"asset_paths"},
                    "assertions":{"remaining":{"equals":[]}}},
        description="Delete one or more assets from the Content Browser.",
    ),
    "asset.rename": UnrealOperation(
        key="asset.rename",
        label="Unreal Rename Asset",
        function="unreal_tools.assets.rename_asset",
        required=("asset_path", "new_name"),
        mutates_project=True,
        description="Rename an existing asset in the Content Browser.",
    ),
    "asset.duplicate": UnrealOperation(
        key="asset.duplicate",
        label="Unreal Duplicate Asset",
        function="unreal_tools.assets.duplicate_asset",
        required=("asset_path", "destination_path"),
        mutates_project=True,
        description="Duplicate an asset to a new path in the Content Browser.",
    ),
    "asset.save": UnrealOperation(
        key="asset.save",
        label="Unreal Save Assets",
        function="unreal_tools.assets.save_assets",
        optional={"asset_paths": []},
        mutates_project=True,
        description="Save dirty/unsaved assets in the editor.",
    ),

    # ── Level Editing Additions ──
    "level.save": UnrealOperation(
        key="level.save",
        label="Unreal Save Current Level",
        function="unreal_tools.level.save_current_level",
        optional={"expected_package": ""},
        mutates_project=True,
        description="Save the currently loaded Unreal level and verify its package state.",
    ),
    "level.delete_actor": UnrealOperation(
        key="level.delete_actor",
        label="Unreal Delete Actor",
        function="unreal_tools.level.delete_actor",
        required=("actor_query",),
        input_schema={"type": "object", "required": ["actor_query"], "additionalProperties": False,
                      "properties": {"actor_query": {"type": "string", "pattern": r"\S"}}},
        mutates_project=True,
        description="Delete a placed actor from the current level.",
    ),
    "level.get_selected_actors": UnrealOperation(
        key="level.get_selected_actors",
        label="Unreal Get Selected Actors",
        function="unreal_tools.level.get_selected_actors",
        description="Get handles/names of the currently selected actors in the level.",
    ),
    "level.set_selected_actors": UnrealOperation(
        key="level.set_selected_actors",
        label="Unreal Set Selected Actors",
        function="unreal_tools.level.select_actors_by_query",
        required=("query",),
        mutates_project=True,
        description="Set the active actor selection in the current level.",
    ),
    "level.assign_material_slot": UnrealOperation(
        key="level.assign_material_slot", label="Assign Material to Mesh Component Slot",
        function="unreal_tools.material_slots.assign_material_slot",
        required=("actor_query", "slot_index", "material_path"), optional={"component_name": ""},
        input_schema=_material_slot_schema(assign=True), mutates_project=True,
        description="Override one material slot of a placed mesh component with an existing material or material "
                    "instance. Undoable editor-only change. Verifies the override and preserves other slots. "
                    "No mesh asset edits, saves or PIE mutation.",
        invocation_contract={"related_operations": ["level.inspect_actor", "level.inspect_material_slot",
                                                     "material.inspect", "material.inspect_instance"],
                             "result_fields": [*_MATERIAL_SLOT_FIELDS, "previous_material_path",
                                               "previous_override_path", "saved", "changed"]},
        inspection={"operation": "level.inspect_material_slot", "per_stage": True,
                    "params": {"actor_query": "actor_query", "slot_index": "slot_index",
                               "component_name": "component_name"},
                    "checks": {"slot_index": "slot_index", "material_path": "material_path",
                               "override_path": "material_path"},
                    "assertions": {"has_override": {"equals": True}}},
    ),
    "level.inspect_material_slot": UnrealOperation(
        key="level.inspect_material_slot", label="Inspect Material on Mesh Component Slot",
        function="unreal_tools.material_slots.inspect_material_slot",
        required=("actor_query", "slot_index"), optional={"component_name": ""},
        input_schema=_material_slot_schema(assign=False), context_read_safe=True,
        description="Read the actor and mesh component identity, slot count, effective material path and "
                    "explicit override path in the current editor level. Does not load assets.",
        invocation_contract={"result_fields": list(_MATERIAL_SLOT_FIELDS), "observation_only": True},
    ),
    "level.place_mesh_actors": UnrealOperation(
        key="level.place_mesh_actors", label="Place Static Mesh Actors in Current Level",
        function="unreal_tools.level.place_mesh_actors", mutates_project=True,
        idempotent=True,
        invocation_contract={
            "authoring_subjects":["Cube", "Sphere", "Cylinder", "Cone", "Plane", "static mesh actor"],
            "self_inspecting":True,
            "row_inspection":{
                "operation":"level.inspect_actor", "rows":"actors", "params":{"query":"label"},
                "creation_identity":["label"], "case_insensitive":True,
                "checks":{
                    "matches.0.label":{"row":"label"},
                    "matches.0.location":{"row":"location", "tolerance":0.001},
                    "matches.0.scale":{"parameter":"scale", "tolerance":0.001},
                    "matches.0.folder_path":{"parameter":"folder", "empty":"None"},
                    "matches.0.path":{"receipt":"actors.{index}.path"},
                    "matches.0.bounds.extent":{"receipt":"actors.{index}.bounds_extent", "tolerance":0.001},
                },
            },
            "common":"Batch parameters apply to every row. Group rows by shared arguments. "
                     "Use a distinct label for each placement. Reuse exact matches only. Internal readback verifies each actor's "
                     "mesh, label, location, scale and folder and returns world bounds center and "
                     "half extents. Readback covers every placement in the batch. Location is "
                     "the pivot. Engine cubes are centered with dimensions 100x100x100 before scale."},
        required=("mesh", "actors"), optional={"scale": [1, 1, 1], "folder": ""},
        input_schema={
            "type": "object", "required": ["mesh", "actors"], "additionalProperties": False,
            "properties": {
                "mesh": {"type": "string", "description": "An existing static mesh asset path or Cube, Sphere, Cylinder, Cone, Plane."},
                "actors": {"type": "array", "minItems": 1, "maxItems": 512, "items": {
                    "type": "object", "required": ["label", "location"], "additionalProperties": False,
                    "properties": {"label": {"type": "string"}, "location": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}}}},
                "scale": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
                "folder": {"type": "string", "description": "Exact shared World Outliner folder from the request, relative to the level. Set it in this placement call."}}},
        description="Place static mesh or primitive actors, including cubes, with the requested labels, world locations, scale and shared Outliner folder in one undoable edit. Verify each placement.",
    ),
    "level.organize_actors": UnrealOperation(
        key="level.organize_actors",
        label="Organize Unreal Level Actors",
        function="unreal_tools.level.organize_actors",
        required=("actor_specs",),
        optional={"save": True},
        input_schema={
            "type": "object", "required": ["actor_specs"], "additionalProperties": False,
            "properties": {"save": {"type": "boolean"}, "actor_specs": {"type": "array", "minItems": 1,
                "items": {"type": "object", "allOf": [
                    {"anyOf": [{"required": ["query"]}, {"required": ["actor"]}]},
                    {"anyOf": [{"required": [key]} for key in ("folder", "folder_path", "label", "add_tags", "remove_tags", "hidden")]},
                ],
                    "additionalProperties": False, "properties": {
                        "query": {"type": "string", "pattern": r"\S", "description": "Exact actor name, label, path or 'selected' for a single selected actor"},
                        "actor": {"type": "string", "pattern": r"\S"}, "folder": {"type": "string", "description": "Relative Outliner folder, or empty for root"},
                        "folder_path": {"type": "string"}, "label": {"type": "string", "pattern": r"\S"},
                        "add_tags": {"type": "array", "items": {"type": "string"}},
                        "remove_tags": {"type": "array", "items": {"type": "string"}}, "hidden": {"type": "boolean"}}}}}},
        mutates_project=True,
        description=(
            "Transactionally organize exact loaded actors by Outliner folder, label, "
            "tags, and editor visibility with ambiguity rejection and readback."
        ),
    ),

    # ── Blueprint Additions ──
    "blueprint.add_function": UnrealOperation(
        key="blueprint.add_function",
        label="Unreal Add Blueprint Function",
        function="unreal_tools.blueprint.add_function",
        required=("blueprint_path", "function_name"),
        optional={"inputs": [], "outputs": [], "save": True},
        input_schema=_blueprint_input_schema(("blueprint_path", "function_name"),
            inputs={"type": "array", "items": {"type": "object", "required": ["name", "type"], "properties": {
                "name": {"type": "string"}, "type": {"type": "string"}}, "additionalProperties": False}},
            outputs={"type": "array", "items": {"type": "object", "required": ["name", "type"], "properties": {
                "name": {"type": "string"}, "type": {"type": "string"}}, "additionalProperties": False}}, save={"type": "boolean"}),
        mutates_project=True,
        description="Declare or reuse a Blueprint function with typed input and output pins and compile its signature.",
        invocation_contract={
            "declaration_only": True,
            "authoring_subjects": ["Blueprint function", "function graph", "Boolean function", "gameplay function", "game function"],
            "related_operations": ["blueprint.apply_graph_spec", "blueprint.set_boolean_expression",
                                   "blueprint.evaluate_boolean_gate", "blueprint.create_variable",
                                   *_BLUEPRINT_GRAPH_CHECKS],
            "common": "Inspect the target first. This declares the signature only. Use the same function_name "
                      "as graph_name to author its body. A no-argument Boolean gate has inputs=[] and exactly "
                      "one output named ReturnValue of type bool. Verify behavior after compilation.",
        },
    ),
    "blueprint.set_property": UnrealOperation(
        key="blueprint.set_property",
        label="Unreal Set Blueprint Property",
        function="unreal_tools.blueprint.set_property",
        required=("blueprint_path", "property_name", "value"),
        mutates_project=True,
        description="Set a Blueprint default property through an explicit Unreal Editor handoff until typed CDO readback is installed.",
        execution_mode="user_delegated",
        delegation={
            "surface": "Blueprint Editor > Class Defaults",
            "action": "Set the named default property to the requested value and compile/save the Blueprint.",
            "verification": "Reopen Class Defaults and confirm the persisted value after compilation.",
        },
    ),
    "blueprint.add_node": UnrealOperation(
        key="blueprint.add_node",
        label="Unreal Add Blueprint Node",
        function="unreal_tools.blueprint.add_node_to_graph",
        required=("blueprint_path", "graph_name", "node_class"),
        mutates_project=True,
        description="Add a node to a specific Blueprint graph.",
    ),
    "blueprint.open_graph": UnrealOperation(
        key="blueprint.open_graph",
        label="Unreal Open Blueprint Graph",
        function="unreal_tools.blueprint.open_graph",
        required=("blueprint_path", "graph_name"),
        mutates_project=True,
        description="Open a Blueprint graph through an explicit Unreal Editor UI handoff.",
        execution_mode="user_delegated",
        delegation={
            "surface": "Blueprint Editor > My Blueprint",
            "action": "Open the requested graph in the selected Blueprint asset.",
            "verification": "Confirm the active graph tab name matches the requested graph.",
        },
    ),
    "blueprint.open_function": UnrealOperation(
        key="blueprint.open_function",
        label="Unreal Open Blueprint Function",
        function="unreal_tools.blueprint.open_function",
        required=("blueprint_path", "function_name"),
        mutates_project=True,
        description="Open a Blueprint function graph through an explicit Unreal Editor UI handoff.",
        execution_mode="user_delegated",
        delegation={
            "surface": "Blueprint Editor > My Blueprint > Functions",
            "action": "Open the requested function graph in the selected Blueprint asset.",
            "verification": "Confirm the active graph tab name matches the requested function.",
        },
    ),
    "blueprint.configure_replication": UnrealOperation(
        key="blueprint.configure_replication",
        label="Configure Blueprint Replication",
        function="unreal_tools.networking.configure_blueprint_replication",
        required=("blueprint_path",),
        optional={
            "replicated_variables": [],
            "rep_notify_variables": [],
            "server_rpc_functions": [],
            "reliable": True,
            "save": True,
        },
        mutates_project=True,
        description="Configure replicated variables, RepNotify fields, and server RPCs.",
        invocation_contract={
            "related_operations": ["blueprint.create_from_template", "blueprint.create_variable",
                                   "blueprint.add_function", "blueprint.apply_graph_spec",
                                   "blueprint.development_context"],
            "common": "Configures metadata on an existing Blueprint and named members. "
                      "Create the members and implement behavior separately. Requires the live bridge library.",
        },
    ),
    "asset.create_by_class_path": UnrealOperation(
        key="asset.create_by_class_path",
        label="Create Reflected Asset by Class Path",
        function="unreal_tools.assets.create_by_class_path",
        required=("asset_path", "class_path"),
        optional={"initial_properties": {}},
        mutates_project=True,
        description="Create a supported asset from an exact reflected class path.",
    ),
    "asset.inspect_reflected": UnrealOperation(
        key="asset.inspect_reflected",
        label="Inspect Reflected Asset",
        function="unreal_tools.assets.inspect_reflected",
        required=("asset_path",),
        optional={"property_names": []},
        description="Read reflected properties from an Unreal asset.",
    ),
    "asset.set_reflected_property": UnrealOperation(
        key="asset.set_reflected_property",
        label="Set Reflected Asset Property",
        function="unreal_tools.assets.set_reflected_property",
        required=("asset_path", "property_name", "value"),
        optional={'save':True},
        mutates_project=True,
        inspection={"operation": "asset.inspect_reflected",
                    "params": {"asset_path": "asset_path"},
                    "singleton_params": {"property_names": "property_name"},
                    "required_checks": ["asset_path", "property_name", "value"],
                    "checks": {"asset_path": "asset_path", "properties.0.name": "property_name",
                               "properties.0.typed_value": "value"}},
        description="Set and read back one reflected Unreal asset property. save=True preserves existing save behavior; save=False keeps the edit in memory and requires an updated native bridge. Transient objects require save=False and never enter project undo history.",
    ),
    "asset.inspect_array_reference": UnrealOperation(
        key="asset.inspect_array_reference", label="Inspect reflected array membership",
        function="unreal_tools.assets.inspect_array_reference",
        required=("asset_path","property_name","object_path"),context_read_safe=True,
        description="Resolve both endpoints and read live object reference array membership."),
    "asset.array_add_object_reference": UnrealOperation(
        key="asset.array_add_object_reference",
        label="Add Reflected Object Array Reference",
        function="unreal_tools.assets.array_add_object_reference",
        required=("asset_path", "property_name", "object_path"),
        mutates_project=True,
        inspection={"operation":"asset.inspect_array_reference",
                    "params":{k:k for k in ("asset_path","property_name","object_path")},
                    "assertions":{"present":{"equals":True}}},
        description="Add an object reference to a reflected array with readback.",
    ),
    "asset.array_remove_object_reference": UnrealOperation(
        key="asset.array_remove_object_reference",
        label="Remove Reflected Object Array Reference",
        function="unreal_tools.assets.array_remove_object_reference",
        required=("asset_path", "property_name", "object_path"),
        mutates_project=True,
        inspection={"operation":"asset.inspect_array_reference",
                    "params":{k:k for k in ("asset_path","property_name","object_path")},
                    "assertions":{"present":{"equals":False}}},
        description="Remove an object reference from a reflected array with readback.",
    ),
    "material.create_instance": UnrealOperation(
        key="material.create_instance", label="Create Unreal Material Instance",
        function="unreal_tools.material_instances.create_material_instance",
        required=("asset_path", "parent_path"), optional={"overrides": {}},
        input_schema=_material_instance_schema(create=True), mutates_project=True,
        description="Create and save a new editable MaterialInstanceConstant from an existing Material or "
                    "MaterialInstanceConstant. Verify parent, effective values and explicit global overrides. "
                    "No overwrites, layer selection, slot assignment or shader compilation guarantee.",
        invocation_contract={"related_operations": ["material.create_from_spec", "material.inspect",
                                                     "material.inspect_instance"],
                             "result_fields": [*_MATERIAL_INSTANCE_FIELDS, "saved"],
                             "common": "Parent and any compatible texture dependencies must exist before creation."},
        inspection={"operation": "material.inspect_instance",
                    "params": {"asset_path": "asset_path", "expected_overrides": "overrides"},
                    "checks": {"asset_path": "asset_path", "parent_path": "parent_path"},
                    "assertions": {"matches_expected": {"equals": True}}},
    ),
    "material.inspect_instance": UnrealOperation(
        key="material.inspect_instance", label="Inspect Unreal Material Instance",
        function="unreal_tools.material_instances.inspect_material_instance",
        required=("asset_path",), optional={"expected_overrides": None}, context_read_safe=True,
        input_schema=_material_instance_schema(create=False),
        description="Read the immediate parent, effective global parameter values and explicit overrides of "
                    "a MaterialInstanceConstant. Optionally compare the entire override set.",
        invocation_contract={"result_fields": list(_MATERIAL_INSTANCE_FIELDS), "observation_only": True},
    ),
    "material.inspect": UnrealOperation(
        key="material.inspect",
        label="Inspect Unreal Material",
        function="unreal_tools.materials.inspect_material",
        required=("asset_path",),
        invocation_contract={"result_identity": {"asset_path": "asset_path"}},
        description="Inspect material expressions and material-property graph connections.",
        input_schema={"type":"object","required":["asset_path"],"properties":{"asset_path":{"type":"string"}},"additionalProperties":False},
    ),
    "material.create": UnrealOperation(
        key="material.create",
        invocation_contract={"related_operations":["material.create_from_spec", "material.inspect"]},
        label="Create Unreal Material",
        function="unreal_tools.materials.create_material",
        required=("asset_path",),
        optional={"overwrite": False, "dry_run": False},
        mutates_project=True,
        description="Create a blank Material with save and asset-registry readback.",
    ),
    "material.create_parameterized_pbr": UnrealOperation(
        key="material.create_parameterized_pbr",
        invocation_contract={"related_operations":["material.create_from_spec", "material.inspect"]},
        label="Create Parameterized PBR Material",
        function="unreal_tools.materials.create_parameterized_pbr_material",
        required=("asset_path",),
        optional={
            "base_color": [0.18, 0.35, 0.8, 1.0],
            "roughness": 0.5,
            "metallic": 0.0,
            "overwrite": False,
            "dry_run": False,
            "cleanup_on_failure": True,
        },
        mutates_project=True,
        description="Create, wire, compile, save, and verify a PBR graph with base color, roughness and metallic parameters only.",
        idempotent=True,
        inspection={"operation":"material.inspect","params":{"asset_path":"asset_path"},
                    "checks":{"parameter_defaults.Roughness":"roughness","parameter_defaults.Metallic":"metallic",
                              "parameter_defaults.BaseColor":{"parameter":"base_color","normalize":"rgba"}}},
        input_schema={"type":"object","required":["asset_path"],"properties":{
            "asset_path":{"type":"string"},
            "base_color":{"type":"array","minItems":3,"maxItems":4,"items":{"type":"number"}},
            "roughness":{"type":"number","minimum":0,"maximum":1},"metallic":{"type":"number","minimum":0,"maximum":1},
            "overwrite":{"type":"boolean"},"dry_run":{"type":"boolean"},"cleanup_on_failure":{"type":"boolean"},
        },"additionalProperties":False},
    ),
    "material.create_from_spec": UnrealOperation(
        key="material.create_from_spec",
        invocation_contract={"related_operations":["material.inspect", "material.create_instance"]},
        label="Create Unreal Material Graph from Specification",
        function="unreal_tools.materials.create_material_from_spec",
        required=("asset_path", "nodes", "outputs"),
        input_schema=_material_graph_schema(),
        optional={
            "connections": [],
            "material_domain": "MD_SURFACE",
            "material_properties": {},
            "overwrite": False,
            "dry_run": False,
            "cleanup_on_failure": True,
        },
        mutates_project=True,
        description=(
            "Create a new Material graph. Connect nodes by id, using real MaterialExpression classes "
            "and named material_property outputs. Saves and compiles the parent. Does not create "
            "instances or assign material slots."
        ),
    ),
    "sound_cue.create_from_wave": UnrealOperation(
        key="sound_cue.create_from_wave",
        label="Create Playable Unreal Sound Cue",
        function="unreal_tools.sound_cue.create_from_wave",
        required=("asset_path", "sound_wave_path"),
        optional={
            "looping": False,
            "volume_multiplier": 1.0,
            "pitch_multiplier": 1.0,
            "overwrite": False,
            "dry_run": False,
            "cleanup_on_failure": True,
        },
        mutates_project=True,
        description=(
            "Create a playable Sound Cue from a Sound Wave, configure looping, volume, "
            "and pitch, save it, and verify the Wave Player root."
        ),
    ),
    "sound_cue.inspect": UnrealOperation(
        key="sound_cue.inspect",
        label="Inspect Unreal Sound Cue",
        function="unreal_tools.sound_cue.inspect_sound_cue",
        required=("asset_path",),
        description="Inspect a Sound Cue's playable root node and Sound Wave reference.",
    ),
    "data_table.create_from_rows": UnrealOperation(
        key="data_table.create_from_rows",
        label="Create Unreal Data Table From Rows",
        function="unreal_tools.data_tables.create_from_rows",
        required=("asset_path", "row_struct_path", "rows"),
        optional={"overwrite": False, "dry_run": False, "cleanup_on_failure": True},
        mutates_project=True,
        description=(
            "Create a Data Table for a native or asset-backed row struct, fill validated "
            "JSON rows, save, and verify exact row-name and column readback."
        ),
    ),
    "data_table.inspect": UnrealOperation(
        key="data_table.inspect",
        label="Inspect Unreal Data Table",
        function="unreal_tools.data_tables.inspect_data_table",
        required=("asset_path",),
        optional={"include_rows": False, "max_rows": 200},
        description="Inspect a Data Table row struct, columns, row names, and JSON export.",
    ),
    "domain_asset.create": UnrealOperation(
        key="domain_asset.create",
        label="Create Unreal Domain Asset",
        function="unreal_tools.domain_assets.create_domain_asset",
        required=("asset_type", "asset_path"),
        optional={"overwrite": False, "dry_run": False, "cleanup_on_failure": True},
        input_schema=_blueprint_input_schema(("asset_type", "asset_path"),
            asset_type={"type": "string", "enum": list(_DOMAIN_ASSET_TYPES)},
            asset_path={"type": "string", "pattern": r"^/Game/([^/.:\\\s]+/)*[^/.:\\\s]+$"},
            overwrite={"type": "boolean"}, dry_run={"type": "boolean"},
            cleanup_on_failure={"type": "boolean"}),
        mutates_project=True,
        description=(
            "Create a Widget Blueprint, PCG Graph, Behavior Tree, Blackboard, Level Sequence, "
            "or a factory-compatible MetaSound asset with class/save/registry readback."
        ),
    ),
    "domain_asset.inspect": UnrealOperation(
        key="domain_asset.inspect",
        label="Inspect Unreal Domain Asset",
        function="unreal_tools.domain_assets.inspect_domain_asset",
        required=("asset_path",),
        optional={"expected_type": ""},
        input_schema=_blueprint_input_schema(("asset_path",),
            asset_path={"type": "string", "minLength": 1, "pattern": r"\S"},
            expected_type={"type": "string", "enum": ["", *_DOMAIN_ASSET_TYPES]}),
        description="Inspect a domain asset and verify its reflected class and asset-registry identity.",
    ),
    "pcg.inspect_graph": UnrealOperation(
        key="pcg.inspect_graph",
        label="Inspect PCG Graph",
        function="unreal_tools.pcg.inspect_graph",
        required=("graph_path",),
        description="Inspect PCG nodes, settings classes, positions, pins, and directed edges.",
    ),
    "pcg.create_grid_transform_graph": UnrealOperation(
        key="pcg.create_grid_transform_graph",
        label="Author PCG Grid Transform Graph",
        function="unreal_tools.pcg.create_grid_transform_graph",
        required=("graph_path",),
        optional={
            "grid_extents": [1000.0, 1000.0, 100.0],
            "cell_size": [200.0, 200.0, 200.0],
            "offset": [0.0, 0.0, 100.0],
            "save": True,
        },
        mutates_project=True,
        description="Author, connect, save, and read back a Grid to Transform PCG graph.",
    ),
    "pcg.apply_graph_spec": UnrealOperation(
        key="pcg.apply_graph_spec",
        label="Apply Typed PCG Graph Specification",
        function="unreal_tools.pcg.apply_graph_spec",
        required=("graph_path", "nodes", "edges"),
        optional={"clear_existing": True, "save": True},
        mutates_project=True,
        description="Apply validated PCG settings classes, properties, positions, and typed pin connections.",
    ),
    "metasound.create_sine_tone_source": UnrealOperation(
        key="metasound.create_sine_tone_source",
        label="Author MetaSound Sine Tone Source",
        function="unreal_tools.metasound.create_sine_tone_source",
        required=("asset_path",),
        optional={
            "frequency": 440.0,
            "author": "Tech Connector",
            "overwrite": False,
            "dry_run": False,
            "cleanup_on_failure": True,
        },
        mutates_project=True,
        description="Author, connect, serialize, save, and read back a mono MetaSound sine source.",
    ),
    "metasound.create_source_from_spec": UnrealOperation(
        key="metasound.create_source_from_spec",
        label="Create MetaSound Source From Typed Graph Specification",
        function="unreal_tools.metasound.create_source_from_spec",
        required=("asset_path", "nodes", "connections"),
        optional={
            "author": "Tech Connector",
            "overwrite": False,
            "dry_run": False,
            "cleanup_on_failure": True,
        },
        mutates_project=True,
        description="Build a mono MetaSound Source from registered classes, typed defaults, and named-vertex connections.",
    ),
    "blackboard.inspect_schema": UnrealOperation(
        key="blackboard.inspect_schema",
        label="Inspect Blackboard Schema",
        function="unreal_tools.blackboard.inspect_schema",
        required=("asset_path",),
        description="Inspect Blackboard key names, types, categories, and synchronization settings.",
    ),
    "blackboard.set_schema": UnrealOperation(
        key="blackboard.set_schema",
        label="Author Blackboard Schema",
        function="unreal_tools.blackboard.set_schema",
        required=("asset_path", "keys"),
        optional={"replace_existing": True, "save": True},
        mutates_project=True,
        description="Author, save, and read back a typed Blackboard schema.",
    ),
    "widget.author_canvas_text": UnrealOperation(
        key="widget.author_canvas_text",
        label="Author Widget Blueprint Canvas and Text",
        function="unreal_tools.widget.author_canvas_text",
        required=("widget_blueprint_path",),
        optional={
            "root_name": "RootCanvas",
            "text_name": "TitleText",
            "text": "Tech Connector",
            "save": True,
        },
        mutates_project=True,
        description="Transactionally author, compile, save, and read back a Widget Blueprint design tree.",
    ),
    "widget.author_from_spec": UnrealOperation(
        key="widget.author_from_spec",
        label="Author Widget Blueprint From Specification",
        function="unreal_tools.widget.author_from_spec",
        required=("widget_blueprint_path", "widgets"),
        optional={"save": True},
        mutates_project=True,
        description=(
            "Transactionally author, compile, save, and read back a validated "
            "Widget Blueprint hierarchy."
        ),
    ),
    "behavior_tree.author_baseline": UnrealOperation(
        key="behavior_tree.author_baseline",
        label="Author Behavior Tree Baseline",
        function="unreal_tools.behavior_tree.author_baseline",
        required=("behavior_tree_path",),
        optional={"blackboard_path": "", "wait_seconds": 1.0, "save": True},
        mutates_project=True,
        description="Author Root to Selector to Wait topology, rebuild runtime data, save, and read back.",
    ),
    "behavior_tree.author_wait_graph": UnrealOperation(
        key="behavior_tree.author_wait_graph",
        label="Author Behavior Tree Wait Graph",
        function="unreal_tools.behavior_tree.author_wait_graph",
        required=("behavior_tree_path", "composite_type", "wait_seconds"),
        optional={"blackboard_path": "", "save": True},
        mutates_project=True,
        description="Author a Selector or Sequence with multiple ordered Wait task children and runtime readback.",
    ),
    "behavior_tree.author_task_graph": UnrealOperation(
        key="behavior_tree.author_task_graph",
        label="Author Mixed Behavior Tree Task Graph",
        function="unreal_tools.behavior_tree.author_task_graph",
        required=("behavior_tree_path", "blackboard_path", "tasks"),
        optional={"composite_type": "sequence", "save": True},
        mutates_project=True,
        description=(
            "Author a Selector or Sequence containing ordered Move To and Wait tasks, "
            "resolve Blackboard keys, rebuild runtime data, save, and return dual readback."
        ),
    ),
    "physics.add_profile": UnrealOperation(
        key="physics.add_profile",
        label="Add Physics Asset Profile",
        function="unreal_tools.physics.add_profile",
        required=("asset_path", "profile_name", "profile_type"),
        optional={"assign_all": False},
        mutates_project=True,
        description="Add and optionally assign a physical animation or constraint profile.",
    ),
    "physics.remove_profile": UnrealOperation(
        key="physics.remove_profile",
        label="Remove Physics Asset Profile",
        function="unreal_tools.physics.remove_profile",
        required=("asset_path", "profile_name", "profile_type"),
        mutates_project=True,
        description="Remove a physical animation or constraint profile with readback.",
    ),

    # ── Animation Additions ──
    "animation.delete_state": UnrealOperation(
        key="animation.delete_state",
        label="Unreal Delete Animation State",
        function="unreal_tools.animation.delete_state_from_state_machine",
        required=("anim_bp_path", "state_machine_name", "state_name"),
        mutates_project=True,
        description="Delete a state from a locomotion state machine in an Animation Blueprint.",
    ),
    "animation.delete_transition": UnrealOperation(
        key="animation.delete_transition",
        label="Unreal Delete Animation Transition",
        function="unreal_tools.animation.delete_state_transition",
        required=("anim_bp_path", "from_state", "to_state"),
        mutates_project=True,
        description="Delete a transition between two states in an Animation Blueprint locomotion state machine.",
    ),
    "unreal.create_blendspace": UnrealOperation(
        key="unreal.create_blendspace",
        label="Create or Update Unreal BlendSpace",
        function="unreal_tools.animation.create_blendspace",
        required=("asset_path", "skeleton_path"),
        optional={
            "samples": [],
            "animation_paths": [],
            "axis_x": {},
            "axis_y": {},
            "save": True,
        },
        mutates_project=True,
        description=(
            "Create or update a BlendSpace and verify its samples through the "
            "reflected AIStudio bridge."
        ),
    ),
    "animation.inspect_imported_pipeline": UnrealOperation(
        key="animation.inspect_imported_pipeline",
        label="Inspect Imported Unreal Animation Pipeline",
        function="unreal_tools.animation.inspect_imported_animation_pipeline",
        required=("imported_paths",),
        optional={
            "target_skeleton_path": "",
            "target_skeletal_mesh_path": "",
        },
        description=(
            "Inspect imported animation timing, root motion, Skeleton ownership, "
            "and target compatibility."
        ),
    ),
    "animation.retarget_imported_if_needed": UnrealOperation(
        key="animation.retarget_imported_if_needed",
        label="Retarget Imported Unreal Animations When Needed",
        function="unreal_tools.animation.retarget_imported_animations_if_needed",
        required=("compatibility_report",),
        optional={
            "source_skeletal_mesh_path": "",
            "target_skeletal_mesh_path": "",
            "output_path": "/Game/Animations/Retargeted",
            "retargeter_path": "",
        },
        mutates_project=True,
        description=(
            "Preserve compatible AnimSequences and retarget only incompatible "
            "imports with structured readback."
        ),
    ),
    "animation.report_pipeline_assets": UnrealOperation(
        key="animation.report_pipeline_assets",
        label="Report Final Unreal Animation Pipeline Assets",
        function="unreal_tools.animation.report_animation_pipeline_assets",
        required=("imported_paths", "animation_paths"),
        optional={
            "target_skeleton_path": "",
            "target_anim_blueprint_path": "",
        },
        description=(
            "Report final imported and retargeted asset existence, save state, "
            "and Skeleton ownership."
        ),
    ),

    # ── Sequencer Additions ──
    "sequencer.preview_actor_binding_repair": UnrealOperation(
        key="sequencer.preview_actor_binding_repair", label="Unreal Preview Broken Sequencer Actor Binding Repair",
        function="unreal_tools.sequencer_binding.preview_actor_binding_repair", context_read_safe=True,
        required=("sequence_path","binding_name","actor_name"),
        description="Read the exact classic root actor possessable and current editor-world actor by name, verify that the binding is broken and has no competing owner, and fingerprint its current native references. No edits or saving.",
    ),
    "sequencer.repair_actor_binding": UnrealOperation(
        key="sequencer.repair_actor_binding", label="Unreal Repair a Broken Sequencer Actor Binding by Name",
        function="unreal_tools.sequencer_binding.repair_actor_binding", mutates_project=True,
        required=("sequence_path","binding_name","actor_name","expected_context_fingerprint"),
        preview={"operation":"sequencer.preview_actor_binding_repair","prepare_in_plan":True,"require_plan_binding":True,
                 "identity_parameters":["sequence_path","binding_name","actor_name"],"result_path":"result.context_fingerprint"},
        inspection={"operation":"sequencer.inspect_actor_binding_repair","result_params":{"audit":"result.audit"},
                    "assertions":{"ok":{"equals":True}}},
        description="Restore one unresolved classic root Sequencer possessable to one exact existing level actor. Preserve its binding ID, tracks and other bindings, and require exactly one replacement reference. Undoable. Does not save a package, open a sequence, or fix all bindings.",
    ),
    "sequencer.inspect_actor_binding_repair": UnrealOperation(
        key="sequencer.inspect_actor_binding_repair", label="Unreal Verify Exact Sequencer Actor Binding Repair",
        function="unreal_tools.sequencer_binding.inspect_actor_binding_repair", required=("audit",),
        input_schema={"type":"object","required":["audit"],"additionalProperties":False,"properties":{"audit":{"type":"object"}}},
        description="Resolve the original authored binding ID and its one actor reference again. Does not save, reopen, or play the sequence.",
    ),
    "sequencer.delete_track": UnrealOperation(
        key="sequencer.delete_track",
        label="Unreal Delete Sequencer Track",
        function="unreal_tools.sequencer.delete_track",
        required=("sequence_path", "track_name"),
        mutates_project=True,
        description="Delete a track from a Level Sequence.",
    ),
    "sequencer.inspect_character_handoff": UnrealOperation(
        key="sequencer.inspect_character_handoff",
        label="Unreal Inspect Sequencer Character Handoff",
        function="unreal_tools.sequencer.inspect_character_handoff",
        required=("sequence_path", "binding_name"), context_read_safe=True,
        description="Inspect the exact character binding's authored root motion, swap mode, section offsets, active tracks, transform keys, overlaps and available completion metadata. Does not start PIE or prove movement.",
    ),
    "sequencer.preview_character_handoff": UnrealOperation(
        key="sequencer.preview_character_handoff", label="Unreal Preview Exact Character Handoff Settings",
        function="unreal_tools.sequencer.preview_character_handoff",
        required=("sequence_path","binding_name","sections"), context_read_safe=True,
        input_schema={'type':'object','required':['sequence_path','binding_name','sections'],
            'additionalProperties':False,'properties':{'sequence_path':{'type':'string','minLength':1},
             'binding_name':{'type':'string','minLength':1},'sections':{'type':'array','minItems':1,'maxItems':24,
                 'items':{'type':'object','additionalProperties':False,
                     'required':['start','end','root','completion','start_offset'],
                     'properties':{'start':{'type':'integer'},'end':{'type':'integer'},
                        'root':{'enum':['actor','component','none']},'completion':{'enum':['keep','restore']},
                        'start_offset':{'type':'array','minItems':3,'maxItems':3,
                            'items':{'type':'number','minimum':-1000000,'maximum':1000000}}}}}}},
        description="Resolve exact existing animation sections by display-frame range on one character binding. Check active clips, root extraction and conflicting transform tracks before approving an edit. Read-only. Not runtime proof.",
    ),
    "sequencer.apply_character_handoff": UnrealOperation(
        key="sequencer.apply_character_handoff", label="Unreal Configure Existing Character Handoff Sections",
        function="unreal_tools.sequencer.apply_character_handoff",
        required=("sequence_path","binding_name","sections","expected_context_fingerprint"), mutates_project=True,
        input_schema={'type':'object','required':['sequence_path','binding_name','sections','expected_context_fingerprint'],
            'additionalProperties':False,'properties':{'sequence_path':{'type':'string','minLength':1},
             'binding_name':{'type':'string','minLength':1},'sections':{'type':'array','minItems':1,'maxItems':24,
                 'items':{'type':'object','additionalProperties':False,
                     'required':['start','end','root','completion','start_offset'],
                     'properties':{'start':{'type':'integer'},'end':{'type':'integer'},
                        'root':{'enum':['actor','component','none']},'completion':{'enum':['keep','restore']},
                        'start_offset':{'type':'array','minItems':3,'maxItems':3,
                            'items':{'type':'number','minimum':-1000000,'maximum':1000000}}}}},'expected_context_fingerprint':{'type':'string','minLength':64,'maxLength':64}}},
        preview={'operation':'sequencer.preview_character_handoff','prepare_in_plan':True,'require_plan_binding':True,
            'identity_parameters':['sequence_path','binding_name','sections'],'result_path':'result.context_fingerprint'},
        inspection={'operation':'sequencer.inspect_character_handoff_result','result_params':{'audit':'result.audit'},
                    'assertions':{'ok':{'equals':True}}},
        description="Set root destination, completion modes and explicit section start offsets on the exact authored character sections only. Requires bound preview, rejects conflicts, verifies native authored state, and restores the original section properties on mismatch. Does not save, edit shared animation clips, add a Blueprint event, or claim PIE verified gameplay.",
    ),
    "sequencer.inspect_character_handoff_result": UnrealOperation(
        key="sequencer.inspect_character_handoff_result", label="Unreal Verify Authored Character Handoff",
        function="unreal_tools.sequencer.inspect_character_handoff_result", required=("audit",),
        input_schema={'type':'object','required':['audit'],'additionalProperties':False,
                      'properties':{'audit':{'type':'object'}}},
        description="Read the same sequence and character sections after an edit using the exact native audit. Does not run or claim runtime verification.",
    ),
    "sequencer.get_tracks": UnrealOperation(
        key="sequencer.get_tracks",
        label="Unreal Get Sequencer Tracks",
        function="unreal_tools.sequencer.get_tracks",
        required=("sequence_path",),
        description="Get all tracks inside a Level Sequence.",
    ),
    "sequencer.create_float_track": UnrealOperation(
        key="sequencer.create_float_track",
        label="Create Keyed Sequencer Float Track",
        function="unreal_tools.sequencer.create_float_track",
        required=("sequence_path", "track_name", "keys"),
        optional={"display_rate": 30, "replace_existing": True, "save": True},
        mutates_project=True,
        description="Create, key, save, and read back a master float track in a Level Sequence.",
    ),
    "sequencer.author_camera_cuts": UnrealOperation(
        key="sequencer.author_camera_cuts",
        invocation_contract={"related_operations":["sequencer.create_level_sequence", "sequencer.validate_playback"],
                             "quantity_definitions":_CUT_QUANTITIES},
        label="Author Sequencer Camera Cuts",
        function="unreal_tools.sequencer.author_camera_cuts",
        required=("sequence_path", "cameras"),
        optional={"display_rate": 30, "replace_existing": False, "save": True},
        input_schema=_camera_cut_schema(),
        mutates_project=True,
        description=(
            "Author spawnable CineCameraActors, keyed transform tracks, non-overlapping "
            "camera cuts, playback range, save, and structural readback in a Level Sequence. "
            "Use unique names and keys inside each cut [start_frame, end_frame)."
        ),
    ),

    # ── Niagara Additions ──
    "niagara.delete_emitter": UnrealOperation(
        key="niagara.delete_emitter",
        label="Unreal Delete Niagara Emitter",
        function="unreal_tools.niagara.delete_emitter",
        required=("system_path", "emitter_name"),
        mutates_project=True,
        description="Delete an emitter from a Niagara system.",
    ),
    "niagara.set_emitter_property": UnrealOperation(
        key="niagara.set_emitter_property",
        label="Unreal Set Niagara Emitter Property",
        function="unreal_tools.niagara.set_emitter_property",
        required=("system_path", "emitter_name", "property_name", "value"),
        mutates_project=True,
        description="Set a property value on a Niagara emitter inside a system.",
    ),

    # ── Project Refactoring Additions ──
    "project.rename_symbol": UnrealOperation(
        key="project.rename_symbol",
        label="Unreal Rename Project Symbol",
        function="unreal_tools.project.rename_symbol",
        required=("old_name", "new_name"),
        optional={"folder_path": ""},
        mutates_project=True,
        description="Rename a variable, function, or symbol name across all Blueprints in the folder/project.",
    ),
    "project.find_references": UnrealOperation(
        key="project.find_references",
        label="Unreal Find Project References",
        function="unreal_tools.project.find_references",
        required=("target_name",),
        optional={"folder_path": ""},
        description="Find all references to a symbol, class, or asset across all Blueprints in the folder/project.",
    ),
    # ── Technical Animator Additions ──
    "blueprint.create_variable": UnrealOperation(
        key="blueprint.create_variable",
        label="Unreal Create Blueprint Variable",
        function="unreal_tools.blueprint.create_variable",
        required=("blueprint_path", "variable_name", "variable_type"),
        optional={"is_array": False, "default_value": None, "save": True, "instance_editable": None, "defer_compile": False},
        input_schema=_blueprint_input_schema(("blueprint_path", "variable_name", "variable_type"),
            defer_compile={"type": "boolean"},
            is_array={"type": "boolean"}, default_value={"type": ["boolean", "number", "string", "array", "object", "null"]}, save={"type": "boolean"}, instance_editable={"type": ["boolean", "null"]}),
        mutates_project=True,
        inspection={"operation":"blueprint.inspect_variable", "identity_params":["blueprint_path", "variable_name"],
            "params":{"blueprint_path":"blueprint_path",
            "variable_name":"variable_name", "variable_type":"variable_type", "is_array":"is_array"},
            "checks":{"name":"variable_name", "default_value":"default_value"},
            "assertions":{"type_matches":{"equals":True}}, "per_stage":True},
        description="Create a typed Blueprint member. Set instance_editable=true only if requested. The independent inspector reads the generated default and native pin type after the edit.",
    ),
    "blueprint.inspect_variable": UnrealOperation(
        key="blueprint.inspect_variable", label="Unreal Inspect Blueprint Variable",
        function="unreal_tools.blueprint_member_inspection.inspect_variable", required=("blueprint_path", "variable_name"),
        optional={"variable_type":"", "is_array":False}, context_read_safe=True,
        input_schema=_blueprint_input_schema(("blueprint_path", "variable_name"),
            variable_type={"type":"string"}, is_array={"type":"boolean"}),
        description="Read one exact declaration, native pin type, and generated default from a Blueprint or Animation Blueprint. No compile or save.",
    ),
    "blueprint.evaluate_boolean_gate": UnrealOperation(
        key="blueprint.evaluate_boolean_gate", label="Unreal Evaluate Boolean Gate Cases",
        function="unreal_tools.blueprint.evaluate_boolean_gate",
        required=("blueprint_path", "function_name", "cases"),
        input_schema=_blueprint_input_schema(("blueprint_path", "function_name", "cases"), cases={
            "type": "array", "minItems": 1, "maxItems": 64, "items": {
                "type": "object", "required": ["properties", "expected"], "properties": {
                    "properties": {"type": "object", "additionalProperties": {"type": "boolean"}},
                    "expected": {"type": "boolean"}}, "additionalProperties": False}}),
        description="Independently execute a no-argument Boolean function on isolated instances for cases=[{properties:{member:bool},expected:bool}]. Requires a concrete compiled Blueprint based on Actor, Pawn, Character or ActorComponent without custom native constructors or Actor teardown overrides. Returns actual values, member defaults/editability and source_unchanged. Restricted to Boolean variable reads, Boolean-only pure Kismet math, entry/return and reroutes. Never writes CDO defaults or saves.",
    ),
    "blueprint.set_boolean_expression": UnrealOperation(
        key="blueprint.set_boolean_expression", label="Unreal Author Verified Boolean Function",
        function="unreal_tools.boolean_graph.set_boolean_expression",
        required=("blueprint_path", "graph_name", "expression"), optional={"variables": [], "save": False, "preserve_existing": False},
        input_schema=_blueprint_input_schema(("blueprint_path", "graph_name", "expression"),
            expression={"type": "string", "description": "Python Boolean syntax using exact member names, for example: not bBusy and (bReady or bOverride). No Get prefixes, display labels, uppercase operators or invented aliases."},
            variables={"type": "array", "maxItems": 6, "items": {"type": "object", "required": ["name"], "properties": {
                "name": {"type": "string"}, "default_value": {"type": "boolean"}, "instance_editable": {"type": "boolean"}}, "additionalProperties": False}},
            save={"type": "boolean"}, preserve_existing={"type":"boolean","description":"True adds expression as an AND guard to the existing function. Original wiring and behavior are preserved whenever this guard is true. Expression then contains ONLY the new restriction."}), mutates_project=True,
        invocation_contract={
            "authoring_subjects": ["Boolean gate", "Boolean expression", "Boolean function", "Boolean guard"],
            "related_operations": ["blueprint.evaluate_boolean_gate", "blueprint.add_function",
                                   "blueprint.inspect_variable", *_BLUEPRINT_GRAPH_CHECKS],
            "common": "Inspect the named graph and member defaults. Declare a missing signature only for a new "
                      "function. For an additional restriction, use preserve_existing=true with just the new guard. "
                      "Check independently expected cases with evaluate_boolean_gate using function_name=graph_name.",
        },
        description="Atomically update an EXISTING no-argument Boolean function using expression with member names, True/False, and/or/not and parentheses. Declare NEW flags in variables=[{name,default_value:false,instance_editable:true}]. Reuse existing flags without redeclaring them. To add a restriction while preserving existing behavior, set preserve_existing=true and express ONLY the new guard, e.g. not bStunned. Compiles native Blueprint nodes and verifies every input combination in the actual VM (up to six flags), using the original VM baseline for preservation. Preserves the function interface and unrelated graphs; restores on failure. Default save=false.",
    ),
    "blueprint.connect_node_pins": UnrealOperation(
        key="blueprint.connect_node_pins",
        label="Unreal Connect Blueprint Node Pins",
        function="unreal_tools.blueprint.connect_node_pins",
        required=("blueprint_path", "graph_name", "source_node", "source_pin", "target_node", "target_pin"),
        optional={"save": True},
        input_schema=_blueprint_input_schema(("blueprint_path", "graph_name", "source_node", "source_pin", "target_node", "target_pin"), save={"type": "boolean"}),
        mutates_project=True,
        description="Connect pin A of node X to pin B of node Y in a Blueprint graph (EventGraph or AnimGraph).",
    ),
    "blueprint.create_spline_sweep": UnrealOperation(
        key="blueprint.create_spline_sweep", label="Unreal Create Runtime Spline Sweep Blueprint",
        function="unreal_tools.spline_sweep.create_spline_sweep_blueprint",
        required=("asset_path","path_points","profile_points"),
        optional={"closed":False,"miter_limit":4.0,"save":False},mutates_project=True,
        inspection={"operation":"blueprint.inspect_spline_sweep","params":{"asset_path":"asset_path"},
            "checks":{"path_points":"path_points","closed":"closed"},"creates_target":True},
        input_schema=_blueprint_input_schema(("asset_path","path_points","profile_points"),
            path_points={"type":"array","minItems":2,"maxItems":128,"items":{"type":"array","minItems":3,"maxItems":3,"items":{"type":"number","minimum":-1000000,"maximum":1000000}}},
            profile_points={"type":"array","minItems":3,"maxItems":64,"items":{"type":"array","minItems":2,"maxItems":2,"items":{"type":"number","minimum":-1000000,"maximum":1000000}}},
            closed={"type":"boolean"},miter_limit={"type":"number","minimum":1,"maximum":16},save={"type":"boolean"}),
        description="Create a NEW /Game Blueprint with editable linear PathSpline, editable SweepProfile and native Geometry Script mesh generation on BeginPlay. profile_points is a closed 2D cross section [right,up] in Unreal units; omit its repeated end point. RebuildSweep regenerates after runtime spline/profile edits; no per-frame polling. Capped open sweeps and miters support continuous walls/rails/pipes. Never overwrites existing assets; defaults save=false. Requires Geometry Script. Native graph/default verification does not prove rendered visibility, collision or packaged support; qualify those separately. Failed new assets remain available for inspection.",
    ),
    "blueprint.inspect_spline_sweep": UnrealOperation(
        key="blueprint.inspect_spline_sweep", label="Unreal Inspect Runtime Spline Sweep Blueprint",
        function="unreal_tools.spline_sweep.inspect_spline_sweep_blueprint",required=("asset_path",),
        input_schema=_blueprint_input_schema(("asset_path",)),context_read_safe=True,
        description="Read a Tech Connector spline sweep Blueprint's real path/profile defaults, closed flag, native graph pin connections and compile status. Does not compile, save, spawn actors or execute PIE; runtime geometry and rendered visibility remain unverified.",
    ),
    "blueprint.apply_graph_spec": UnrealOperation(
        key="blueprint.apply_graph_spec",
        label="Unreal Apply Approved Blueprint Graph Spec",
        function="unreal_tools.blueprint.apply_graph_spec",
        required=("blueprint_path", "graph_name", "graph_spec"),
        optional={"save": True},
        input_schema=BLUEPRINT_GRAPH_SPEC_INPUT_SCHEMA,
        mutates_project=True,
        invocation_contract={
            "authoring_subjects": ["Blueprint graph", "function body", "event graph"],
            "related_operations": ["blueprint.search_node_actions", "blueprint.describe_node_action",
                                   "blueprint.validate_graph_spec_evidence", "blueprint.add_function",
                                   *_BLUEPRINT_GRAPH_CHECKS],
            "common":"Use inspected exact native pins. A struct input may reject inline pin_values even when its exported text is valid. In particular GameplayStatics SpawnTransform works with a native /Script/Engine.KismetMathLibrary:MakeTransform node whose ReturnValue connects to the input. Rejected graph edits restore the original implementation; do not retry the same invalid literal or replace pin types.",
        },
        description="Apply graph_spec={nodes,links,variables?}. Each node has id and exactly one of function_path (exact reflected path), palette_action (verified action ID), existing_node (inspected node name), variable_get/variable_set (member name), function_entry:true or function_result:true (unique existing node). Optional pin_values maps exact pins to defaults. Each link uses source_node/source_pin/target_node/target_pin. Compile and independently read back links before saving.",
    ),
    "blueprint.describe_node_action": UnrealOperation(
        key="blueprint.describe_node_action",
        label="Unreal Describe Blueprint Node Action",
        function="unreal_tools.blueprint.describe_node_action",
        required=("blueprint_path", "graph_name", "palette_action"),
        input_schema=_blueprint_input_schema(("blueprint_path", "graph_name", "palette_action")),
        description="Verify one exact context-filtered palette action and return its typed pins without modifying the Blueprint.",
    ),
    "blueprint.search_node_actions": UnrealOperation(
        key="blueprint.search_node_actions",
        label="Unreal Search Blueprint Node Actions",
        function="unreal_tools.blueprint.search_node_actions",
        required=("blueprint_path", "graph_name", "query"),
        optional={"max_results": 50},
        input_schema=_blueprint_input_schema(("blueprint_path", "graph_name", "query"),
            max_results={"type": "integer", "minimum": 1, "maximum": 100}),
        description="Search the live context-filtered Blueprint action database without modifying the Blueprint.",
    ),
    "blueprint.probe_node_action": UnrealOperation(
        key="blueprint.probe_node_action",
        label="Unreal Probe Blueprint Node Action",
        function="unreal_tools.blueprint.probe_node_action",
        required=("blueprint_path", "graph_name", "palette_action"),
        optional={"temp_folder": "/Game/AIStudio/Temp/NodeProbes"},
        mutates_project=True,
        description="Create and remove an action on a retained disposable Blueprint copy, verifying real pins, compile status, and reset state.",
    ),
    "blueprint.discover_action_candidates": UnrealOperation(
        key="blueprint.discover_action_candidates",
        label="Discover Blueprint Action Candidates",
        function="tech_connector.services.unreal.blueprint_action_discovery_service.discover_action_candidates",
        required=("blueprint_path", "graph_name", "semantic_operations"),
        optional={
            "max_results_per_query": 15,
            "use_reasoning": True,
            "reasoning_model": "qwen3.5:4b",
        },
        execution_host="desktop",
        description="Search live context-filtered Blueprint actions for semantic operations without selecting nodes or mutating assets.",
    ),
    "blueprint.probe_selected_actions": UnrealOperation(
        key="blueprint.probe_selected_actions",
        label="Probe Selected Blueprint Actions",
        function="tech_connector.services.unreal.blueprint_action_discovery_service.probe_selected_actions",
        required=("blueprint_path", "graph_name", "selections"),
        optional={"approved": False, "temp_folder": "/Game/AIStudio/Temp/NodeProbes"},
        mutates_project=True,
        execution_host="desktop",
        description="After approval, recover real pins by adding and removing selected actions on a retained disposable Blueprint copy.",
    ),
    "blueprint.build_graph_spec_prompt": UnrealOperation(
        key="blueprint.build_graph_spec_prompt",
        label="Build Evidence-Bounded Blueprint Graph Prompt",
        function="tech_connector.services.unreal.blueprint_graph_spec_service.build_graph_spec_prompt",
        required=("semantic_operations", "available_actions"),
        execution_host="desktop",
        description="Prepare a model request containing only live-verified palette actions and exact pin signatures; does not mutate assets or claim success.",
    ),
    "blueprint.validate_graph_spec_evidence": UnrealOperation(
        key="blueprint.validate_graph_spec_evidence",
        label="Validate Blueprint Graph Spec Evidence",
        function="tech_connector.services.unreal.blueprint_graph_spec_service.validate_graph_spec_against_pin_evidence",
        required=("graph_spec",),
        execution_host="desktop",
        description="Fail closed on missing action evidence, invented pins, reversed directions, or incompatible pin types before Unreal mutation.",
    ),
    "blueprint.get_compile_errors": UnrealOperation(
        key="blueprint.get_compile_errors",
        label="Unreal Get Blueprint Compile Errors",
        function="unreal_tools.blueprint.get_compile_errors",
        required=("blueprint_path",),
        description="Retrieve compiler errors and warnings for a Blueprint after compilation fails.",
    ),
    "blueprint.set_breakpoint": UnrealOperation(
        key="blueprint.set_breakpoint",
        label="Unreal Set Blueprint Breakpoint",
        function="unreal_tools.blueprint.set_breakpoint",
        required=("blueprint_path", "node_name"),
        optional={"enabled": True},
        mutates_project=True,
        description="Set or toggle a Blueprint breakpoint through an explicit Unreal Editor UI handoff.",
        execution_mode="user_delegated",
        delegation={
            "surface": "Blueprint Editor > requested graph",
            "action": "Locate the requested node and set or clear its breakpoint to match the requested state.",
            "verification": "Confirm the node breakpoint marker and Debug panel state match the request.",
        },
    ),
    "animation.add_anim_notify": UnrealOperation(
        key="animation.add_anim_notify",
        label="Unreal Add Animation Notify",
        function="unreal_tools.animation.add_anim_notify",
        required=("animation_path", "notify_name"),
        optional={"notify_class": "", "time_ratio": 0.0},
        mutates_project=True,
        description="Add an Anim Notify or custom notify class to a character animation sequence at a specific timeline ratio.",
    ),
    "animation.get_state_machine_graph": UnrealOperation(
        key="animation.get_state_machine_graph",
        label="Unreal Get Locomotion State Machine Graph",
        function="unreal_tools.animation.get_state_machine_graph",
        required=("anim_bp_path", "state_machine_name"),
        description="Retrieve states and transitions for a locomotion state machine in an Animation Blueprint.",
    ),
    # ── State Machine, Retargeting, Control Rig & Motion Matching Additions ──
    "animation.rename_state": UnrealOperation(
        key="animation.rename_state",
        label="Unreal Rename Animation State",
        function="unreal_tools.animation.rename_state",
        required=("anim_bp_path", "state_machine_name", "old_state_name", "new_state_name"),
        mutates_project=True,
        description="Rename an existing state in a locomotion state machine.",
    ),
    "animation.set_state_transition_rule": UnrealOperation(
        key="animation.set_state_transition_rule",
        label="Unreal Set State Transition Rule",
        function="unreal_tools.animation.set_state_transition_rule",
        required=("anim_bp_path", "from_state", "to_state", "condition_rule"),
        mutates_project=True,
        description="Set the boolean logic rule or condition variable for a state transition.",
    ),
    "retarget.create_ik_rig": UnrealOperation(
        key="retarget.create_ik_rig",
        label="Unreal Create IK Rig",
        function="unreal_tools.retarget.create_ik_rig",
        required=("skeletal_mesh_path",),
        optional={"save_path": ""},
        mutates_project=True,
        description="Create a new IK Rig asset targeting the given Skeletal Mesh.",
    ),
    "retarget.add_ik_chain": UnrealOperation(
        key="retarget.add_ik_chain",
        label="Unreal Add IK Chain",
        function="unreal_tools.retarget.add_ik_chain",
        required=("ik_rig_path", "chain_name", "start_bone", "end_bone"),
        mutates_project=True,
        description="Add a new IK solver chain (e.g. LeftLeg) between start and end bones.",
    ),
    "retarget.create_ik_retargeter": UnrealOperation(
        key="retarget.create_ik_retargeter",
        label="Unreal Create IK Retargeter",
        function="unreal_tools.retarget.create_ik_retargeter",
        required=("source_ik_rig_path", "target_ik_rig_path"),
        optional={"save_path": ""},
        mutates_project=True,
        description="Create an IK Retargeter asset mapping source IK Rig to target IK Rig.",
    ),
    "retarget.set_chain_mapping": UnrealOperation(
        key="retarget.set_chain_mapping",
        label="Unreal Set IK Chain Mapping",
        function="unreal_tools.retarget.set_chain_mapping",
        required=("retargeter_path", "source_chain", "target_chain"),
        mutates_project=True,
        description="Map a source rig chain to a target rig chain inside the retargeter.",
    ),
    "retarget.set_root_settings": UnrealOperation(
        key="retarget.set_root_settings",
        label="Unreal Set Retarget Root Settings",
        function="unreal_tools.retarget.set_root_settings",
        required=("retargeter_path",),
        optional={"blend_height": 1.0, "scale_factor": 1.0},
        mutates_project=True,
        description="Configure root motion and scaling settings on the retargeter.",
    ),
    "retarget.inspect": UnrealOperation(
        key="retarget.inspect",
        label="Unreal Inspect IK Retargeter",
        function="unreal_tools.retarget.inspect",
        required=("retargeter_path",),
        description="Inspect retarget mappings, chains, and translation mode parameters.",
    ),
    "retarget.set_profile_property": UnrealOperation(
        key="retarget.set_profile_property",
        label="Unreal Set Retarget Profile Property",
        function="unreal_tools.retarget.set_profile_property",
        required=("retargeter_path", "profile_name", "property_name", "value"),
        mutates_project=True,
        description="Set retarget settings on a specific profile parameter.",
    ),
    "control_rig.list_controls": UnrealOperation(
        key="control_rig.list_controls",
        label="Unreal List Control Rig Controls",
        function="unreal_tools.control_rig.list_controls",
        required=("rig_path",),
        description="List all controls, types, and values in a Control Rig.",
    ),
    "control_rig.set_control_property": UnrealOperation(
        key="control_rig.set_control_property",
        label="Unreal Set Control Rig Control Property",
        function="unreal_tools.control_rig.set_control_property",
        required=("rig_path", "control_name", "property_name", "value"),
        mutates_project=True,
        input_schema=_blueprint_input_schema(
            ("rig_path", "control_name", "property_name", "value"),
            value={"type": ["boolean", "string", "number"]},
        ),
        description="Set a reflected scalar setting on one named Control Rig control and save the asset.",
    ),
    "control_rig.set_control_default": UnrealOperation(
        key="control_rig.set_control_default",
        label="Unreal Set Control Rig Control Default",
        function="unreal_tools.control_rig.set_control_default",
        required=("rig_path", "control_name", "value"),
        mutates_project=True,
        input_schema=_blueprint_input_schema(("rig_path", "control_name", "value"), value={"type": "number"}),
        description="Set the initial value of a named Float, ScaleFloat or Integer control and save the asset.",
    ),
    "control_rig.rename_control": UnrealOperation(
        key="control_rig.rename_control",
        label="Unreal Rename Control Rig Control",
        function="unreal_tools.control_rig.rename_control",
        required=("rig_path", "old_name", "new_name"),
        mutates_project=True,
        description="Rename a control inside the Control Rig hierarchy.",
    ),
    "control_rig.add_rig_element": UnrealOperation(
        key="control_rig.add_rig_element",
        label="Unreal Add Control Rig Element",
        function="unreal_tools.control_rig.add_rig_element",
        required=("rig_path", "element_name", "element_type"),
        optional={"parent_name": ""},
        mutates_project=True,
        description="Add a new control, bone, or space element to the Control Rig hierarchy.",
    ),
    "control_rig.connect_rig_nodes": UnrealOperation(
        key="control_rig.connect_rig_nodes",
        label="Unreal Connect Control Rig Nodes",
        function="unreal_tools.control_rig.connect_rig_nodes",
        required=("rig_path", "source_node", "source_pin", "target_node", "target_pin"),
        mutates_project=True,
        description="Wire execution or value pins between nodes in the Control Rig graph.",
    ),
    "motion_matching.add_animation": UnrealOperation(
        key="motion_matching.add_animation",
        label="Unreal Add Motion Matching Animation",
        function="unreal_tools.motion_matching.add_animation",
        required=("database_path", "animation_path"),
        mutates_project=True,
        description="Add an Animation Sequence or Blend Space to a Pose Search Database.",
    ),
    "motion_matching.remove_animation": UnrealOperation(
        key="motion_matching.remove_animation",
        label="Unreal Remove Motion Matching Animation",
        function="unreal_tools.motion_matching.remove_animation",
        required=("database_path", "animation_path"),
        mutates_project=True,
        description="Remove an animation from a Pose Search Database.",
    ),
    "motion_matching.set_database_property": UnrealOperation(
        key="motion_matching.set_database_property",
        label="Unreal Set Motion Matching Database Property",
        function="unreal_tools.motion_matching.set_database_property",
        required=("database_path", "property_name", "value"),
        mutates_project=True,
        description="Set settings (e.g. weights, trajectory channels) on a Pose Search Database.",
    ),
    "motion_matching.inspect_database": UnrealOperation(
        key="motion_matching.inspect_database",
        label="Unreal Inspect Motion Matching Database",
        function="unreal_tools.motion_matching.inspect_database",
        required=("database_path",),
        description="Inspect Pose Search Database settings and registered animations.",
    ),
    "motion_matching.create_schema": UnrealOperation(
        key="motion_matching.create_schema",
        label="Unreal Create Motion Matching Schema",
        function="unreal_tools.motion_matching.create_schema",
        required=("skeleton_path", "asset_path"),
        optional={"sample_rate": 30, "channels": []},
        mutates_project=True,
        description="Create a new Pose Search Schema asset defining query features.",
    ),
    "motion_matching.add_schema_channel": UnrealOperation(
        key="motion_matching.add_schema_channel",
        label="Unreal Add Motion Matching Schema Channel",
        function="unreal_tools.motion_matching.add_schema_channel",
        required=("schema_path", "channel_name", "channel_type"),
        optional={"settings": {}},
        mutates_project=True,
        description="Add a channel/feature description (like feet alignment or history) to a Pose Search Schema.",
    ),
    "blueprint.compile_and_save": UnrealOperation(
        key="blueprint.compile_and_save",
        label="Unreal Compile and Save Blueprint",
        function="unreal_tools.blueprint.compile_and_save_blueprint",
        required=("asset_path",),
        mutates_project=True,
        description="Compile and save one exact Blueprint. With an updated Unreal bridge, a writable /Game package can be saved locally without a revision-control connection or checkout dialog. Read-only packages are never forced writable.",
    ),
}

UNREAL_OPERATIONS.update(
    {
        "niagara.attach_editable_character_fx": UnrealOperation(
            key="niagara.attach_editable_character_fx",
            label="Attach Editable Niagara Character FX",
            function="unreal_tools.niagara.attach_editable_character_fx",
            required=("blueprint_path",),
            optional={
                "source_system_path": "/Game/Variant_Platforming/VFX/NS_Jump_Trail",
                "system_path": "/Game/AIStudio/Prototypes/Niagara/NS_AIStudio_CharacterAura",
                "component_name": "AIStudio_AuraFX",
                "socket_name": "spine_03",
                "parameters": {},
                "extra_components": [],
                "native_binding_chunk_size": 2,
                "disable_native_graph_binding": False,
                "save": True,
            },
            mutates_project=True,
            description="Attach a reusable Niagara system to a character and expose editable Blueprint parameter bindings.",
        ),
        "animation.set_slot_animation": UnrealOperation(
            key="animation.set_slot_animation", label="Unreal Set Slot Animation",
            function="unreal_tools.animation.set_slot_animation",
            required=("anim_bp_path", "slot_name", "animation_path"), mutates_project=True,
            description="Assign an animation asset to an Animation Blueprint slot.",
        ),
        "motion_matching.add_state_animations": UnrealOperation(
            key="motion_matching.add_state_animations", label="Unreal Add Motion Matching State Animations",
            function="unreal_tools.motion_matching.add_state_animations",
            required=("database_path", "animation_paths", "state_tag"), mutates_project=True,
            description="Add state-tagged animations to a Pose Search Database.",
        ),
        "physics.create_physics_asset": UnrealOperation(
            key="physics.create_physics_asset", label="Unreal Create Physics Asset",
            function="unreal_tools.physics.create_physics_asset", required=("skeletal_mesh_path",),
            optional={"save_path": ""}, mutates_project=True,
            description="Create a PhysicsAsset for a SkeletalMesh.",
        ),
        "physics.add_body": UnrealOperation(
            key="physics.add_body", label="Unreal Add Physics Body",
            function="unreal_tools.physics.add_body", required=("physics_asset_path", "bone_name"),
            optional={"shape_type": "capsule"}, mutates_project=True,
            description="Add a physical body shape for a skeleton bone.",
        ),
        "physics.add_constraint": UnrealOperation(
            key="physics.add_constraint", label="Unreal Add Physics Constraint",
            function="unreal_tools.physics.add_constraint",
            required=("physics_asset_path", "bone_name_a", "bone_name_b"), mutates_project=True,
            description="Add a constraint between two PhysicsAsset bodies.",
        ),
        "physics.set_collision_profile": UnrealOperation(
            key="physics.set_collision_profile", label="Unreal Set Collision Profile",
            function="unreal_tools.physics.set_collision_profile", required=("actor_query", "profile_name"),
            optional={"component_name": ""}, mutates_project=True,
            description="Assign a collision profile to an actor component.",
        ),
        'physics.set_collision_responses': UnrealOperation(
            key='physics.set_collision_responses',label='Unreal Set Component Collision Responses',
            function='unreal_tools.physics.set_collision_responses',required=('actor_query','responses'),
            optional={'component_name':''},mutates_project=True,
            input_schema={'type':'object','required':['actor_query','responses'],'properties':{
                'actor_query':{'type':'string','minLength':1},'component_name':{'type':'string'},
                'responses':{'type':'object','minProperties':1,'maxProperties':32,'additionalProperties':{'type':'string'}}},'additionalProperties':False},
            description='Change requested exposed channels only, e.g. responses={"Visibility":"Block"}. Resolve one exact editor actor label/path or single selection. Select one PrimitiveComponent by exact component_name/path; empty requires exactly one, * explicitly selects all (max 64). Preserves geometry, transforms, materials and other actors. Audits other public channels, retains editor undo, and restores failures. Native profile name may become Custom. Does not save maps/assets or prove a trace hit; use physics.probe_collision_trace.',
            inspection={'operation':'level.inspect_actor','params':{'query':'actor_query'},'assertions':{'ok':{'equals':True}},
                'verification_overrides':[{
                    'request_pattern':r'(?i)\b(?:verify|check|test)\s+(?:with\s+)?(?:an?\s+)?(?:actual\s+)?editor[- ]world\s+(?:trace|ray)\b',
                    'when_any_parameter_equals':{'responses.Visibility':['Block','ECR_BLOCK'],'responses.ECC_VISIBILITY':['Block','ECR_BLOCK']},
                    'operation':'physics.probe_collision_trace','params':{'actor_query':'actor_query'},
                    'reuse_explicit_visibility_ray':True,
                    'literal_params':{'expect_hit':True},'assertions':{'expected_actor_hit':{'equals':True}}}]}),
        'physics.probe_collision_trace': UnrealOperation(
            key='physics.probe_collision_trace',label='Unreal Probe Editor Collision Trace',
            function='unreal_tools.physics.probe_collision_trace',required=('actor_query',),
            optional={'start':None,'end':None,'trace_channel':'ECC_VISIBILITY','expect_hit':None},context_read_safe=True,
            input_schema={'type':'object','required':['actor_query'],'properties':{
                'actor_query':{'type':'string','minLength':1},'start':{'type':['array','null'],'minItems':3,'maxItems':3,'items':{'type':'number'}},
                'end':{'type':['array','null'],'minItems':3,'maxItems':3,'items':{'type':'number'}},
                'trace_channel':{'type':'string'},'expect_hit':{'type':['boolean','null']}},'additionalProperties':False},
            description='Perform an actual editor-world ray query using an exposed TraceTypeQuery enum (default Visibility). Supply both world-space start/end arrays or use a vertical ray through actor bounds. Returns actual hit actor/component, blocking state and distance. Set expect_hit=true/false for an independent verification assertion. No PIE, debug drawing, assets loaded, selection changes or edits.'),
        "navigation.add_nav_mesh_bounds": UnrealOperation(
            key="navigation.add_nav_mesh_bounds", label="Unreal Add Nav Mesh Bounds Volume",
            invocation_contract={"authoring_subjects":["navigation bounds", "nav mesh bounds", "NavMeshBoundsVolume"]},
            function="unreal_tools.navigation.add_nav_mesh_bounds",
            optional={"location": [0.0, 0.0, 0.0], "extent": [1000.0, 1000.0, 500.0]},
            mutates_project=True, description="Place a NavMeshBoundsVolume in the current level.",
        ),
        "gameplay.create_gameplay_ability": UnrealOperation(
            key="gameplay.create_gameplay_ability", label="Unreal Create Gameplay Ability",
            function="unreal_tools.gameplay.create_gameplay_ability", required=("ability_name",),
            optional={"save_path": ""}, mutates_project=True,
            description="Create a Gameplay Ability asset for an approved feature plan.",
        ),
    }
)

UNREAL_OPERATIONS.update(
    {
        "animation.import_verified": UnrealOperation(
            key="animation.import_verified", label="Unreal Import Animation with Verification",
            function="unreal_tools.animation_import_adapter.import_animation_verified",
            required=("anim_path", "skeleton_path", "destination_path"),
            optional={"destination_name": "", "replace_existing": True},
            mutates_project=True,
            description="Import animation-only FBX data and verify its saved AnimSequence and Skeleton linkage.",
        ),
        "animation.export_assets": UnrealOperation(
            key="animation.export_assets", label="Unreal Export Animation Interchange",
            function="unreal_tools.animation_interchange_exporter.export_animation_assets",
            required=("asset_paths",), optional={"destination": ""},
            description="Export selected animation assets into the engine-neutral animation interchange document.",
        ),
        "animation.export_selected": UnrealOperation(
            key="animation.export_selected", label="Unreal Export Selected Animation Assets",
            function="unreal_tools.animation_interchange_exporter.export_selected_animation_assets",
            optional={"destination": ""},
            description="Export the active Content Browser animation selection into an interchange document.",
        ),
        "animation.import_source": UnrealOperation(
            key="animation.import_source", label="Unreal Import Animation Source Skeleton",
            function="unreal_tools.animation_source_import.import_animation_source",
            required=("source_path", "destination_path", "destination_name"),
            optional={"replace_existing": False, "save": True}, mutates_project=True,
            description="Import an FBX source Skeleton, optional mesh, and animations for editor retargeting.",
        ),
        "animation.resolve_target": UnrealOperation(
            key="animation.resolve_target", label="Unreal Resolve Animation Target",
            function="unreal_tools.animation.resolve_animation_target",
            optional={"target_hint": "", "directory": "/Game/"},
            description="Resolve one target SkeletalMesh, Skeleton, and Animation Blueprint from current project assets.",
        ),
        "animation.import_gameplay_json": UnrealOperation(
            key="animation.import_gameplay_json", label="Unreal Import Gameplay Animations from JSON",
            function="unreal_tools.sequence_importer.import_gameplay_animations_from_json",
            required=("anim_dict_path",), mutates_project=True,
            description="Import gameplay animation entries described by a validated sequence JSON document.",
        ),
        "asset.import_fbx_verified": UnrealOperation(
            key="asset.import_fbx_verified", label="Unreal Import FBX with Registry Verification",
            function="unreal_tools.asset_transfer_adapter.import_fbx_verified",
            required=("source_file",),
            optional={
                "destination_path": "/Game/AIStudio/Imports", "subject": "asset",
                "skeleton_path": "", "replace_existing": False, "save": True,
                "assemble_lods": False,
            },
            mutates_project=True,
            description="Import an FBX and verify every resulting registry asset and skeletal dependency.",
        ),
        "asset.import_textures_verified": UnrealOperation(
            key="asset.import_textures_verified",
            label="Unreal Import Textures with Registry Verification",
            function="unreal_tools.texture_import_adapter.import_textures_verified",
            required=("source_files",),
            optional={
                "destination_path": "/Game/AIStudio/Materials",
                "replace_existing": False,
                "save": True,
            },
            mutates_project=True,
            description=(
                "Import an exported texture set and verify every resulting Texture asset "
                "through the Unreal Asset Registry."
            ),
        ),
        "blueprint.add_custom_events": UnrealOperation(
            key="blueprint.add_custom_events", label="Unreal Add Blueprint Custom Events",
            function="unreal_tools.blueprint_events.add_custom_events_to_blueprint",
            required=("bp_path", "event_names"), mutates_project=True,
            optional={"defer_compile":False},
            input_schema=_blueprint_input_schema(("bp_path","event_names"),
                event_names={"type":"array","minItems":1,"uniqueItems":True,
                             "items":{"type":"string","pattern":"^[A-Za-z_][A-Za-z_0-9]{0,127}$"}},
                defer_compile={"type":"boolean"}),
            description="Ensure named custom events exist on the EventGraph and check their member identities. Adds event declarations only, without execution links.",
        ),
        "blueprint.add_import_variables": UnrealOperation(
            key="blueprint.add_import_variables", label="Unreal Add Imported Blueprint Variables",
            function="unreal_tools.blueprint_variables.add_variables_to_blueprint",
            required=("bp_path", "variable_names"), mutates_project=True,
            description="Add imported animation-curve variables and expose them for cinematic control.",
        ),
        "control_rig.create_from_asset": UnrealOperation(
            key="control_rig.create_from_asset", label="Unreal Create Control Rig from Character Asset",
            function="unreal_tools.control_rig.create_control_rig_from_asset",
            required=("asset_path",), mutates_project=True,
            description="Create a modular Control Rig from a SkeletalMesh or Skeleton asset.",
        ),
        "control_rig.build_modular_fk": UnrealOperation(
            key="control_rig.build_modular_fk", label="Unreal Build Modular FK Control Rig",
            function="unreal_tools.control_rig.build_modular_fk_control_rig",
            required=("skeletal_mesh_name", "rig_name", "joint_map"), mutates_project=True,
            description="Build and verify a complete modular FK Control Rig from an explicit joint map.",
        ),
        "control_rig.inspect_bone_hierarchy": UnrealOperation(
            key="control_rig.inspect_bone_hierarchy", label="Unreal Inspect Control Rig Bone Hierarchy",
            function="unreal_tools.control_rig.get_bone_hierarchy",
            required=("skeletal_mesh_path",),
            description="Inspect the reference-pose bone hierarchy used to author a Control Rig.",
        ),
        "retarget.inspect_bone_hierarchy": UnrealOperation(
            key="retarget.inspect_bone_hierarchy", label="Unreal Inspect Retarget Bone Hierarchy",
            function="unreal_tools.retargeting.inspect_bone_hierarchy",
            required=("skeletal_mesh_path", "root_bone"),
            description="Inspect a SkeletalMesh hierarchy from an explicit retarget root.",
        ),
        "retarget.assign_missing_root": UnrealOperation(
            key="retarget.assign_missing_root", label="Unreal Assign Missing IK Retarget Root",
            function="unreal_tools.retargeting.assign_missing_retarget_root",
            required=("asset_path", "retarget_root"), mutates_project=True,
            inspection={"operation":"retarget.inspect_ik_rig","params":{"asset_path":"asset_path"},
                        "checks":{"retarget_root":"retarget_root"},"assertions":{"ok":{"equals":True}}},
            description="Fill an unset root on an existing IK Rig using an explicit preview skeleton bone. Verify mesh and chains. Undoable, leaves changes unsaved.",
        ),
        "retarget.inspect_ik_rig": UnrealOperation(
            key="retarget.inspect_ik_rig", label="Unreal Inspect IK Rig",
            function="unreal_tools.retargeting.inspect_ik_rig", required=("asset_path",),
            context_read_safe=True,
            description="Read back an IK Rig preview mesh, retarget root, and chain endpoints.",
        ),
        "retarget.inspect_ik_retargeter": UnrealOperation(
            key="retarget.inspect_ik_retargeter", label="Unreal Read Back IK Retargeter Operation Stack",
            function="unreal_tools.retargeting.inspect_ik_retargeter", required=("asset_path",),
            description="Read back an IK Retargeter's rigs, operation stack, and effective chain mappings.",
        ),
        "retarget.bake_matching_animation": UnrealOperation(
            key="retarget.bake_matching_animation", label="Unreal Bake Animation with Matching IK Retargeter",
            function="unreal_tools.retargeting.retarget_animation_with_matching_project_asset",
            required=(
                "animation_path", "source_skeletal_mesh_path", "target_skeletal_mesh_path",
                "destination_path",
            ),
            optional={"destination_suffix": "_Retargeted", "save": True}, mutates_project=True,
            description="Find a strictly matching project IK Retargeter, bake the animation, and verify output.",
        ),
        "retarget.create_verified_ik_rig": UnrealOperation(
            key="retarget.create_verified_ik_rig", label="Unreal Create Verified IK Rig",
            function="unreal_tools.retargeting.create_ik_rig",
            required=("skeletal_mesh_path", "destination_path", "asset_name", "retarget_root", "chains"),
            optional={"replace_existing": False, "save": True}, mutates_project=True,
            description="Create an IK Rig from explicit bone-chain data and verify saved controller readback.",
        ),
        "retarget.create_quadruped_ik_rig": UnrealOperation(
            key="retarget.create_quadruped_ik_rig",
            label="Unreal Create Verified Quadruped IK Rig",
            function="unreal_tools.retargeting.create_quadruped_ik_rig_for_mesh",
            required=("skeletal_mesh_path", "mapping"),
            optional={"asset_name": "IK_Quadruped", "replace_existing": False, "save": True},
            mutates_project=True,
            description=(
                "Create and read back a quadruped IK Rig from an auto-detected "
                "skeleton mapping, including spine, neck, tail, and limb chains."
            ),
        ),
        "retarget.create_from_template": UnrealOperation(
            key="retarget.create_from_template", label="Unreal Create IK Retargeter from Template",
            function="unreal_tools.retargeting.create_ik_retargeter_from_template",
            required=("template_path", "destination_path", "asset_name", "source_ik_rig_path", "target_ik_rig_path"),
            optional={"mapping_mode": "exact", "replace_existing": False, "save": True}, mutates_project=True,
            description="Duplicate an IK Retargeter template, rebuild its operation stack, and verify chain mappings.",
        ),
        "skeletal.inspect_sockets": UnrealOperation(
            key="skeletal.inspect_sockets", label="Unreal Inspect Skeletal Mesh Sockets",
            function="unreal_tools.skeletal.inspect_sockets", required=("skeletal_mesh_path",),
            description="Inspect socket names, parent bones, and local transforms on a SkeletalMesh.",
        ),
        "skeletal.inspect_lods": UnrealOperation(
            key="skeletal.inspect_lods", label="Unreal Inspect Skeletal Mesh LODs",
            function="unreal_tools.skeletal.inspect_lods", required=("skeletal_mesh_path",),
            context_read_safe=True,
            input_schema=_blueprint_input_schema(('skeletal_mesh_path',)),
            description="Inspect a SkeletalMesh distance-LOD chain, build settings, and assigned PhysicsAsset.",
        ),
        "skeletal.configure_distance_lods": UnrealOperation(
            key="skeletal.configure_distance_lods", label="Unreal Configure Skeletal Mesh Distance LODs",
            function="unreal_tools.skeletal.configure_distance_lods",
            required=("skeletal_mesh_path",),
            optional={
                "lod_count": 4,
                "save": True,
                "triangle_ratios": None,
                "screen_sizes": None,
                  "force_rebuild": False,
            },
            mutates_project=True,
              description="Generate, save, and verify a distance-optimized SkeletalMesh LOD chain. Reuse only matching settings with actual generated triangle/vertex readback; force_rebuild=True explicitly regenerates it.",
              input_schema=_blueprint_input_schema(('skeletal_mesh_path',),
                  lod_count={'type':'integer','minimum':1,'maximum':8},save={'type':'boolean'},force_rebuild={'type':'boolean'},
                  triangle_ratios={'type':['array','null'],'minItems':1,'maxItems':8,'items':{'type':'number','exclusiveMinimum':0,'maximum':1}},
                  screen_sizes={'type':['array','null'],'minItems':1,'maxItems':8,'items':{'type':'number','exclusiveMinimum':0,'maximum':1}}),
        ),
        "skeletal.list_import_targets": UnrealOperation(
            key="skeletal.list_import_targets", label="Unreal List Skeletal Import Targets",
            function="unreal_tools.skeletal_mesh_import.list_skeletal_import_targets",
            optional={"directory": "/Game"},
            description="List SkeletalMesh, Skeleton, and PhysicsAsset targets available for import or update.",
        ),
        "skeletal.import_fbx": UnrealOperation(
            key="skeletal.import_fbx", label="Unreal Import Skeletal Mesh FBX",
            function="unreal_tools.skeletal_mesh_import.import_skeletal_mesh_fbx",
            required=("source_file", "rig_name"),
            optional={
                "destination_path": "/Game/Characters", "existing_skeletal_mesh_path": "",
                "skeleton_mode": "create_new", "existing_skeleton_path": "",
                "create_physics_asset": True,
            },
            mutates_project=True,
            description="Import or update a SkeletalMesh with an explicit Skeleton and PhysicsAsset policy.",
        ),
        "physics.list_profiles": UnrealOperation(
            key="physics.list_profiles", label="Unreal List Physics Profiles",
            function="unreal_tools.physics.list_profiles", required=("asset_path",),
            description="List the physical animation and collision profiles stored on a PhysicsAsset.",
        ),
        "level.resolve_actor": UnrealOperation(
            key="level.resolve_actor", label="Unreal Resolve Level Actor",
            function="unreal_tools.level.resolve_actor",
            optional={"query": "selected", "allow_asset_lookup": True},
            description="Resolve the selected actor or an actor name, label, path, tag, Blueprint, or mesh reference without changing the level.",
        ),
        'level.inspect_actor': UnrealOperation(
            key='level.inspect_actor',label='Unreal Inspect Current Level Actor',function='unreal_tools.level.inspect_actor',
            optional={'query':'selected'},context_read_safe=True,
            input_schema={'type':'object','properties':{'query':{'type':'string','maxLength':512}},'additionalProperties':False},
            description='Read selected or queried actors in the current editor world without loading assets. Includes object paths, labels, folder paths, world locations, scale, bounds (origin and half extents), actor GUIDs, bounded component identities and PrimitiveComponent collision/profile/visibility/camera responses. Exact matches rank above partial matches. Explicit completeness flags disclose component outlines above 64. Does not perform edits or prove trace results.'),
        "level.create_validation_map": UnrealOperation(
            key="level.create_validation_map", label="Unreal Create Disposable Validation Map",
            function="unreal_tools.level.create_validation_map",
            optional={
                "map_path": "/Game/Developers/AI_Validation/Disposable_TestMap",
                "spawn_actors": [], "test_steps": [], "save": True, "create_only": False,
            },
            mutates_project=True,
            description="Create an isolated map with ordered actor specs {class_path,location:[x,y,z],label?,scale?:[x,y,z],mesh_path?}. For blockout cubes use /Script/Engine.StaticMeshActor and /Engine/BasicShapes/Cube.Cube; Unreal locations are centimeters. Set create_only=true for a new destination, then inspect actors independently.",
        ),
        "level.place_player_pawn": UnrealOperation(
            key="level.place_player_pawn", label="Place Local Player Pawn in Loaded Level",
            function="unreal_tools.level.place_player_pawn", mutates_project=True,
            required=("map_path", "blueprint_path", "label", "location"),
            description="Place an existing compiled Pawn or Character Blueprint for local player zero in the exact loaded /Game/ level. Pass a unique label and a clear location [x,y,z] in centimeters above a walkable floor. Saves the map; independently verify possession in PIE with runtime.inspect_actor_state.",
        ),
        "sequencer.validate_playback": UnrealOperation(
            key="sequencer.validate_playback", label="Unreal Validate Level Sequence Playback",
            function="unreal_tools.sequencer.validate_playback", required=("sequence_path",),
            optional={"expected_assets": [], "open_sequence": False},
            input_schema=_blueprint_input_schema(("sequence_path",),
                sequence_path={"type": "string", "minLength": 1}, open_sequence={"type": "boolean"},
                expected_assets={"type": "array", "items": {"type": "string", "minLength": 1}}),
            description=("List binding and master track names/classes and check existence of the supplied "
                         "expected assets. Can open the editor. Does not read section ranges, "
                         "evaluate playback or identify the active binding at a given time."),
        ),
        "sequencer.create_level_sequence": UnrealOperation(
            key="sequencer.create_level_sequence", label="Unreal Create Level Sequence",
            invocation_contract={"related_operations":["sequencer.author_camera_cuts","sequencer.create_float_track"]},
            function="unreal_tools.sequence_importer.create_level_sequence",
            required=("sequence_name",), optional={"destination_path": "/Game/Cinematics/"},
            input_schema=_blueprint_input_schema(("sequence_name",),
                sequence_name={"type": "string", "minLength": 1}, destination_path={"type": "string", "minLength": 1}),
            mutates_project=True,
            description="Create a Level Sequence asset in the requested Content Browser destination.",
        ),
        "sequencer.preflight_import_json": UnrealOperation(
            key="sequencer.preflight_import_json", label="Unreal Preflight Sequence JSON Import",
            function="unreal_tools.sequence_importer.preflight_sequence_import_from_json",
            required=("anim_dict_path",),
            optional={"mode": "gameplay", "destination_path": "/Game/Animations"},
            description="Validate sequence interchange JSON, source assets, timing, and destination policy without changing the project.",
        ),
        "sequencer.create_cinematic_from_json": UnrealOperation(
            key="sequencer.create_cinematic_from_json", label="Unreal Create Cinematic Sequence from JSON",
            function="unreal_tools.sequence_importer.create_cinematic_sequence_from_json",
            required=("anim_dict_path",),
            optional={"destination_path": "/Game/Cinematics/", "from_cmd": True},
            input_schema=_blueprint_input_schema(("anim_dict_path",), anim_dict_path={"type": "string", "minLength": 1},
                destination_path={"type": "string", "minLength": 1}, from_cmd={"type": "boolean"}),
            mutates_project=True,
            description="Import a cinematic Level Sequence from an existing interchange JSON file. Requires its real file path.",
        ),
        "sequencer.retry_failed_import": UnrealOperation(
            key="sequencer.retry_failed_import", label="Unreal Retry Failed Cinematic Sequence Import",
            function="unreal_tools.sequence_importer.retry_failed_cinematic_sequence_from_json",
            required=("anim_dict_path", "previous_result"),
            optional={"destination_path": "/Game/Cinematics/", "from_cmd": False},
            mutates_project=True,
            description="Retry only the cinematic entries identified as failed by a previous structured import result.",
        ),
        "sequencer.list_maps": UnrealOperation(
            key="sequencer.list_maps", label="Unreal List Maps for Sequencer",
            function="unreal_tools.sequence_importer.list_all_maps",
            description="List project map assets available for Level Sequence and cinematic workflows.",
        ),
        "sequencer.render": UnrealOperation(
            key="sequencer.render", label="Unreal Render Level Sequence",
            function="unreal_tools.sequence_importer.render_level_sequence",
            required=("level_sequence_path", "output_directory"),
            optional={"resolution": [1920, 1080]}, mutates_project=True,
            description="Render a Level Sequence through Unreal's movie render pipeline to an explicit output directory.",
        ),
        "sequencer.preflight_workspace": UnrealOperation(
            key="sequencer.preflight_workspace", label="Preflight Sequence Publishing Workspace",
            function="unreal_tools.sequence_publish_adapter.preflight_sequence_workspace",
            required=("document",),
            optional={"mode": "gameplay", "destination_path": "/Game/Animations", "conflict_policy": "update", "source_control_policy": "auto", "unreal_project_path": "", "unreal_command_path": "", "log_file_path": ""},
            execution_host="desktop",
            description="Preflight a cross-application sequence workspace through the live bridge or configured command fallback.",
        ),
        "sequencer.publish_workspace": UnrealOperation(
            key="sequencer.publish_workspace", label="Publish Sequence Workspace",
            function="unreal_tools.sequence_publish_adapter.publish_sequence_workspace",
            required=("document",),
            optional={"mode": "gameplay", "destination_path": "/Game/Animations", "conflict_policy": "update", "source_control_policy": "auto", "unreal_project_path": "", "unreal_command_path": "", "log_file_path": ""},
            execution_host="desktop", mutates_project=True,
            description="Publish a sequence workspace through the live Unreal bridge with command fallback and structured results.",
        ),
        "project.unreal_engine_association": UnrealOperation(
            key="project.unreal_engine_association", label="Read Unreal Engine Association",
            function="unreal_tools.unreal_project_data.get_engine_association", required=("uproject_path",),
            execution_host="desktop", description="Read the EngineAssociation declared by an Unreal project.",
        ),
        "project.unreal_command_path": UnrealOperation(
            key="project.unreal_command_path", label="Resolve Unreal Command Executable",
            function="unreal_tools.unreal_project_data.get_unreal_cmd_exe", required=("uproject_path",),
            execution_host="desktop", description="Resolve the command-line Unreal Editor executable for a project.",
        ),
        "project.unreal_install_path": UnrealOperation(
            key="project.unreal_install_path", label="Resolve Unreal Install Path",
            function="unreal_tools.unreal_project_data.get_unreal_install_path", required=("engine_version",),
            execution_host="desktop", description="Resolve an installed Unreal Engine location for an explicit version.",
        ),
        "diagnostics.latest_unreal_log": UnrealOperation(
            key="diagnostics.latest_unreal_log", label="Find Latest Unreal Project Log",
            function="unreal_tools.unreal_project_data.get_latest_unreal_log", required=("uproject_path",),
            execution_host="desktop", description="Find the newest Unreal project log for diagnostics.",
        ),
        "project.ensure_unreal_python_plugin": UnrealOperation(
            key="project.ensure_unreal_python_plugin", label="Enable Unreal Python Plugin",
            function="unreal_tools.unreal_project_data.ensure_unreal_python_plugin_enabled", required=("uproject_path",),
            execution_host="desktop", mutates_project=True,
            description="Enable PythonScriptPlugin in an Unreal project when it is not already enabled.",
        ),
        "project.install_unreal_bridge": UnrealOperation(
            key="project.install_unreal_bridge", label="Install Tech Connector Unreal Bridge",
            function="unreal_tools.unreal_project_data.install_ai_studio_bridge_plugin", required=("uproject_path",),
            optional={"source_plugin_root": ""}, execution_host="desktop", mutates_project=True,
            description="Install and enable the Tech Connector bridge plugin for an Unreal project.",
        ),
        "project.build_unreal_bridge": UnrealOperation(
            key="project.build_unreal_bridge", label="Build Tech Connector Unreal Bridge",
            function="unreal_tools.unreal_project_data.build_ai_studio_bridge_plugin", required=("uproject_path",),
            optional={"source_plugin_root": ""}, execution_host="desktop", mutates_project=True,
            description="Build, install, and enable the Tech Connector Unreal bridge while reporting progress.",
        ),
        "project.add_unreal_startup_script": UnrealOperation(
            key="project.add_unreal_startup_script", label="Add Unreal Startup Script",
            function="unreal_tools.unreal_project_data.add_unreal_startup_script", required=("uproject_path", "script_path"),
            execution_host="desktop", mutates_project=True,
            description="Register a Python startup script in an Unreal project's DefaultEngine configuration.",
        ),
    }
)

UNREAL_OPERATIONS.update(
    {
        "motion_matching.qualify_decisions": UnrealOperation(
            key="motion_matching.qualify_decisions",
            label="Qualify Unreal Pose Search Decisions",
            function="unreal.AIStudioBridgeLibrary.qualify_pose_search_decisions",
            required=("database_path", "query_pose_indices"),
            description="Read back and qualify Pose Search decisions for explicit query-pose indices.",
        ),
        "animation.sample_pose": UnrealOperation(
            key="animation.sample_pose",
            label="Sample Unreal Animation Pose",
            function="unreal.AIStudioBridgeLibrary.sample_animation_pose",
            required=("animation_path", "normalized_time", "bone_names"),
            optional={"use_raw_data": True},
            description="Sample named bones from an Animation Sequence at a normalized time for motion validation.",
        ),
        "physics.qualify_chaos_ccd_substepping": UnrealOperation(
            key="physics.qualify_chaos_ccd_substepping",
            label="Qualify Unreal Chaos CCD and Substepping",
            function="unreal.AIStudioBridgeLibrary.qualify_chaos_ccd_and_substepping",
            description="Inspect Chaos continuous-collision and substepping support for runtime physics qualification.",
        ),
        "control_rig.qualify_execution": UnrealOperation(
            key="control_rig.qualify_execution",
            label="Qualify Unreal Control Rig Execution",
            function="unreal.AIStudioBridgeLibrary.qualify_control_rig_execution",
            required=("control_rig_blueprint_path",),
            description="Inspect Control Rig execution readiness and return qualification evidence for a Control Rig Blueprint.",
        ),
    }
)

from tech_connector.services.unreal.unreal_readback_contracts import register_effect_queries as _register_effect_queries

_register_effect_queries(UNREAL_OPERATIONS, UnrealOperation)

UNREAL_OPERATIONS_REQUIRING_IMPLEMENTATION_STRATEGY: set[str] = set()


def operation_catalog(*, operation_key: str | None = None, include_schema: bool = True) -> list[dict[str, Any]]:
    from tech_connector.services.dcc_argument_schema_service import operation_argument_schema
    from tech_connector.services.unreal.unreal_prompt_surface_service import unreal_operation_prompt_examples

    operations = UNREAL_OPERATIONS.values()
    if operation_key is not None:
        operations = [UNREAL_OPERATIONS[operation_key]] if operation_key in UNREAL_OPERATIONS else []
    return [
        {
            "key": op.key,
            "label": op.label,
            "function": op.function,
            "required": list(op.required),
            "optional": op.optional,
            "mutates_project": op.mutates_project,
            "execution_host": op.execution_host,
            "execution_mode": op.execution_mode,
            **({"delegation": dict(op.delegation)} if op.delegation else {}),
            **({"input_schema": operation_argument_schema(op)} if include_schema else {}),
            "description": op.description,
            "prompt_examples": unreal_operation_prompt_examples(op.key),
        }
        for op in operations
    ]


def unreal_operation_payload(
    operation_key: str, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    if operation_key not in UNREAL_OPERATIONS:
        valid = ", ".join(sorted(UNREAL_OPERATIONS))
        raise ValueError(
            f"Unknown Unreal operation '{operation_key}'. Valid operations: {valid}"
        )

    from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments

    op = UNREAL_OPERATIONS[operation_key]
    params = {} if params is None else params
    errors = validate_dcc_operation_arguments("unreal", operation_key, params, allow_result_references=False)
    if errors:
        raise ValueError("; ".join(errors))

    kwargs = dict(op.optional)
    kwargs.update(params)
    return {
        "operation": op.key,
        "label": op.label,
        "function": op.function,
        "args": [],
        "kwargs": kwargs,
        "mutates_project": op.mutates_project,
        "execution_host": op.execution_host,
    }


def unreal_project_scan_payloads(directory: str = "/Game/") -> list[dict[str, Any]]:
    clean_directory = directory or "/Game/"
    return [
        {
            "operation": "project.scan_assets",
            "label": f"Unreal Scan {asset_class}",
            "function": "unreal_tools.get_skeletons.get_all_assets_of_type",
            "args": [asset_class, clean_directory],
            "kwargs": {},
            "asset_class": asset_class,
            "mutates_project": False,
        }
        for asset_class in PROJECT_SCAN_ASSET_CLASSES
    ]


from tech_connector.services.unreal.unreal_request_details import (
    normalize_unreal_package_path as normalize_unreal_package_path,
    normalize_unreal_folder_path as normalize_unreal_folder_path,
    extract_unreal_package_like_path as extract_unreal_package_like_path,
    extract_unreal_asset_name as extract_unreal_asset_name,
    extract_unreal_asset_names as extract_unreal_asset_names,
    extract_requested_color as extract_requested_color,
    extract_target_blueprint_name as extract_target_blueprint_name,
    extract_attachment_bone_name as extract_attachment_bone_name,
    extract_unreal_window_name as extract_unreal_window_name,
    unreal_navigation_operation_from_text as unreal_navigation_operation_from_text,
)


def _snapshot_token_from_request(text: str) -> str:
    if text.lower().count("rollback:") != 1:
        return ""
    if "{" in text:
        try:
            pairs = json.loads(text[text.index("{"):], object_pairs_hook=list)
        except ValueError:
            return ""
        if len(pairs) != 1 or pairs[0][0] != "token":
            return ""
        token = pairs[0][1]
        return token if isinstance(token, str) and re.fullmatch(_SNAPSHOT_TOKEN, token) else ""
    match = re.search(r"(?<![\w:/.-])" + _SNAPSHOT_TOKEN + r"""(?=$|[\s"'\x60]|[.,!?](?:\s|$))""", text)
    return match[0] if match else ""


def _journal_context_only(q: str) -> bool:
    return bool(re.search(
        r"\b(?:do not|don['’]?t|never|without)\s+(?:record|capture|restore|recover|run|execute|roll\s*back)\b"
        r"|\b(?:show|inspect|read|review|explain|list|check|view|display|look up|what|how|which|describe)\b",
        q.split("{", 1)[0],
    ))


def _journal_request(text: str) -> str | None:
    """Return an exact journal intent, an unsupported undo (empty), or unrelated intent (None)."""
    q = text.lower()
    if re.search(r"\b(?:undo|revert|roll\s+back)\b", q):
        return ""
    if _journal_context_only(q) or re.search(r"\b(?:get|fetch)\b", q):
        if (re.search(r"\b(?:latest|last|most recent)\b", q)
                and re.search(r"\brollback\s+(?:journal|entry|record|log)\b", q)
                and not re.search(r"\b(?:restore|overwrite|delete)\b", q)):
            return "rollback.latest"
        if re.search(r"\b(?:rollback|asset snapshot)\b", q):
            return ""
    if re.search(r"\b(?:restore|recover)\b.*\b(?:asset )?snapshot\b", q):
        return "rollback.restore_asset_snapshot" if _snapshot_token_from_request(text) else ""
    if re.search(r"\b(?:record|capture|take)\s+(?:(?:a|an|the)\s+)?asset snapshot\b", q):
        return "rollback.record_asset_snapshot"
    if re.search(r"\brollback\b", q):
        return ""
    return None


def find_best_unreal_operation(prompt: str) -> tuple[str, float]:
    """Score all UNREAL_OPERATIONS against the prompt and return (best_key, score)."""
    key, score = _rank_operations(prompt, UNREAL_OPERATIONS, _UNREAL_OPERATION_DOMAIN_TERMS)
    # Journal reads, snapshots and restores have distinct authority. Word
    # overlap with any of their labels cannot select one of these operations.
    return ("", 0.0) if key.startswith("rollback.") else (key, score)


@lru_cache(maxsize=4096)
def unreal_prompt_to_operation(text: str) -> str:
    q = (text or "").lower()
    # A negative instruction may name an operation for context, but must never
    # become permission to execute it. Compound planners handle narrower
    # exclusions inside otherwise affirmative multi-step requests.
    if re.match(r"^\s*(?:do\s+not|don't|dont|never)\b", q):
        return ""
    # Explicit catalog references are stronger evidence than broad domain
    # heuristics. This also makes the complete registered Unreal API usable
    # before Unreal is installed or connected: execution availability is a
    # later concern. Prefer the longest full label so a specific operation such
    # as "Export Selected Animation Assets" beats a shorter neighboring label.
    explicit = _explicit_operation(q, UNREAL_OPERATIONS, _bounded_api_key)
    if explicit is not None:
        if explicit in ("rollback.record_asset_snapshot", "rollback.restore_asset_snapshot") and _journal_context_only(q):
            return ""
        return explicit
    journal = _journal_request(text or "")
    if journal is not None:
        return journal
    create_request = bool(re.search(r"\b(?:create|make|build|generate|new|set up|setup)\b", q))
    inspect_request = bool(re.search(r"\b(?:inspect|scan|analy[sz]e|describe|show)\b", q))
    author_request = create_request or bool(
        re.search(r"\b(?:add|author|populate|configure|connect|wire|key)\b", q)
    )
    if re.search(r'\b(?:create|make|build)\s+(?:an?\s+)?(?:new\s+)?(?:Actor|Character)\s+Blueprint\b',text,re.I):
        return 'blueprint.create_from_template'
    if author_request and re.search(r'\b(?:StaticMeshComponent|SkeletalMeshComponent|SceneComponent|ActorComponent|blueprint component)\b',text,re.I):
        return 'blueprint.add_component'
    if re.search(r"\bsound\s+cue\b", q):
        if create_request:
            return "sound_cue.create_from_wave"
        if inspect_request:
            return "sound_cue.inspect"
    if re.search(r"\bdata\s+table\b", q):
        if create_request:
            return "data_table.create_from_rows"
        if inspect_request:
            return "data_table.inspect"
    if (re.search(r"\b(?:create|spawn|place|add|build|make)\b[^.!?]{0,90}\b(?:cubes?|spheres?|cylinders?|cones?|planes?|static mesh(?:es)?)\b", q)
            and not re.search(r"\b(?:blueprint|component|procedural mesh|volume)\b", q)):
        return "level.place_mesh_actors"
    if re.search(r"\b(?:outliner|level actors?|actors?)\b", q) and re.search(
        r"\b(?:organize|folder|folders|categorize|rename|tag|hide)\b", q
    ):
        return "level.organize_actors"
    if re.search(r"\b(?:material|shader)\b", q):
        if create_request and re.search(
            r"\b(?:graph spec|node spec|json spec|specification|post[ -]?process)\b", q
        ):
            return "material.create_from_spec"
        if create_request and re.search(r"\b(?:pbr|parameter|roughness|metallic|base color)\b", q):
            return "material.create_parameterized_pbr"
        if create_request:
            return "material.create"
        if inspect_request:
            return "material.inspect"
    if re.search(r"\b(?:pcg graph|procedural content generation graph)\b", q):
        if author_request and re.search(r"\b(?:graph spec|specification|node spec|json spec)\b", q):
            return "pcg.apply_graph_spec"
        if author_request and re.search(r"\b(?:grid|points?|transform|offset|cell)\b", q):
            return "pcg.create_grid_transform_graph"
        if inspect_request:
            return "pcg.inspect_graph"
    if re.search(r"\bmeta\s?sound(?: source)?\b", q):
        if author_request and re.search(r"\b(?:graph spec|specification|node spec|json spec)\b", q):
            return "metasound.create_source_from_spec"
        if author_request and re.search(r"\b(?:sine|tone|oscillat(?:or|e)|frequency|hz)\b", q):
            return "metasound.create_sine_tone_source"
    # Behavior Tree prompts commonly contain "blackboard key". Resolve the
    # enclosing asset domain first so that phrase cannot steal a task-graph
    # request and incorrectly route it to Blackboard schema authoring.
    if re.search(r"\bbehavio(?:u)?r tree\b", q):
        if author_request and re.search(
            r"\b(?:moves? to|moveto|task spec|mixed tasks?|patrol|chase|navigate)\b", q
        ):
            return "behavior_tree.author_task_graph"
        if author_request and re.search(r"\b(?:sequence|wait tasks?|waits)\b", q):
            return "behavior_tree.author_wait_graph"
        if author_request and re.search(r"\b(?:root|selector|wait|baseline|blackboard|topology|graph)\b", q):
            return "behavior_tree.author_baseline"
    if re.search(r"\bblackboard(?: data| asset)?\b", q):
        if author_request and re.search(r"\b(?:schema|keys?|bool|float|vector|rotator|string|object)\b", q):
            return "blackboard.set_schema"
        if inspect_request and re.search(r"\b(?:schema|keys?|types?)\b", q):
            return "blackboard.inspect_schema"
    if re.search(r"\b(?:widget blueprint|umg|user widget)\b", q):
        if author_request and re.search(r"\b(?:hierarchy spec|widget spec|json spec|specification)\b", q):
            return "widget.author_from_spec"
        if author_request and re.search(r"\b(?:canvas|text|label|title|design tree|hierarchy)\b", q):
            return "widget.author_canvas_text"
    if re.search(r"\b(?:level sequence|sequencer asset|cinematic sequence|sequencer)\b", q):
        if author_request and re.search(r"\b(?:camera cuts?|cinematic cameras?|shot cameras?)\b", q):
            return "sequencer.author_camera_cuts"
        if author_request and re.search(r"\b(?:float track|float channel|keys?|keyframes?)\b", q):
            return "sequencer.create_float_track"
    if any(re.search(pattern, q) for _, pattern in _DOMAIN_ASSET_TERMS):
        if create_request:
            return "domain_asset.create"
        if inspect_request:
            return "domain_asset.inspect"
    if "snapshot" in q or (
        re.search(r"\b(project|active level|selected actors|selected assets)\b", q)
        and re.search(r"\b(snapshot|scan|report|inspect)\b", q)
    ):
        return "project.snapshot"
    navigation_key, _navigation_params = unreal_navigation_operation_from_text(text)
    if navigation_key:
        return navigation_key
    project_scope = bool(re.search(r'\bproject\b|\ball\s+blueprints\b',q))
    specific_authoring_target = bool(re.search(r'\b(?:actors?|components?|spline|collision|materials?|niagara|sequencer|animation|characters?|blueprint|physics|LODs?)\b',q,re.I))
    if is_unreal_debug_request(text) and (project_scope or not specific_authoring_target):
        return "project.debug"
    if re.search(r'\bcollision\s+responses?\b',q) and author_request:
        return 'physics.set_collision_responses'
    if re.search(r'\b(?:probe|verify|test|check)\b',q) and re.search(r'\b(?:collision|visibility|editor[- ]world)\b.*\b(?:traces?|rays?)\b',q) and not author_request:
        return 'physics.probe_collision_trace'
    character_fx_request = bool(
        re.search(r"\b(?:niagara|niagra|vfx|particle)\b", q)
        and re.search(r"\b(?:character|mesh|blueprint|bp_[a-z0-9_]+)\b", q)
        and re.search(
            r"\b(?:attach|component|editable|tunable|user parameter|aura|outline|silhouette|bone|socket)\w*\b",
            q,
        )
    )
    if character_fx_request:
        return "niagara.attach_editable_character_fx"
    if is_unreal_niagara_create_request(text):
        return "niagara.create_emitter"
    if re.search(r"\b(?:skeletal mesh|character|mesh)\b", q) and re.search(
        r"\b(?:lods?|level(?:s)? of detail|distance optimi[sz](?:e|ed|ation))\b", q
    ):
        if inspect_request and not author_request:
            return "skeletal.inspect_lods"
        return "skeletal.configure_distance_lods"
    if re.search(r"\b(?:physics asset|ragdoll)\b", q):
        if create_request or re.search(r"\b(?:set up|setup|generate|build|full)\b", q):
            return "physics.create_physics_asset"
        if inspect_request or re.search(r"\b(?:bodies|collision bodies)\b", q):
            return "physics.list_bodies"
    if "blueprint" in q and ("create" in q or "make" in q or "new" in q) and "template" in q:
        return "blueprint.create_from_template"
    if is_unreal_prototype_request(text):
        return "gameplay.prototype_from_template"
        
    best_key, score = find_best_unreal_operation(text)
    if score >= 20.0:
        return best_key
        
    if any(
        term in q
        for term in ("loaded level", "current level", "actors in", "level actors")
    ):
        return "level.scan_loaded"
    if any(term in q for term in ("motion matching", "pose search")):
        return "motion_matching.create_database"
    if (extract_unreal_asset_name(text) or "blueprint" in q) and any(
        term in q
        for term in ("scan", "inspect", "parse", "what does", "variables", "functions", "graphs", "components")
    ):
        return "blueprint.scan"
    if any(
        term in q
        for term in ("inspect asset", "parse asset", "scan asset", "asset details")
    ):
        return "assets.inspect"
    if any(term in q for term in ("animation blueprint", "anim bp", "anim blueprint")):
        return "animation.create_anim_bp"
    if any(
        term in q
        for term in (
            "compatible animations",
            "find animations",
            "match animations",
            "compatible animation",
        )
    ):
        return "animation.find_compatible"
    if "blueprint" in q and any(term in q for term in ("compile", "validate")):
        return "blueprint.compile"
    if "blueprint" in q and any(
        term in q for term in ("template", "create", "prototype")
    ):
        return "blueprint.create_from_template"
    if "gameplay" in q and "prototype" in q:
        return "gameplay.prototype_from_template"
    if any(term in q for term in ("validate", "references", "broken refs")):
        return "validate.references"
    return ""


def generate_unreal_execution_steps(operation: str, params: dict[str, Any], raw_text: str) -> list[str]:
    if operation == "llm_fallback" and _journal_request(raw_text or "") == "":
        return ["Leave the project unchanged. The request does not identify a supported recovery action."]
    return _execution_steps(
        operation, params, raw_text, gameplay_steps=generate_gameplay_prototype_steps
    )


def build_unreal_execution_plan(
    text: str,
    context: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from tech_connector.bridges.unreal import unreal_intent_parser as _uip
    from tech_connector.services.unreal.semantic_graph_service import (
        build_semantic_graph_analysis,
        is_unreal_graph_modification_request,
    )

    context = context or {}
    settings = settings or {}
    raw_text = text or ""
    intent = _uip.parse(raw_text)
    action = intent.action if intent else "llm"
    target_assets = extract_unreal_asset_paths(raw_text)
    from tech_connector.services.unreal.rewrite_plan_service import (
        build_rewrite_plan,
        detect_high_risk_graph_request,
    )

    high_risk_graph_rewrite = detect_high_risk_graph_request(raw_text)
    semantic_graph_required = is_unreal_graph_modification_request(raw_text) or high_risk_graph_rewrite
    mutating = action == "create" or high_risk_graph_rewrite

    if high_risk_graph_rewrite and action not in {"create", "debug"}:
        action = "create"

    resolved_op_key = unreal_prompt_to_operation(raw_text)
    bounded_domain_authoring = {
        "behavior_tree.author_baseline",
        "behavior_tree.author_wait_graph",
        "blackboard.set_schema",
        "metasound.create_sine_tone_source",
        "metasound.create_source_from_spec",
        "pcg.create_grid_transform_graph",
        "pcg.apply_graph_spec",
        "sequencer.create_float_track",
        "sequencer.author_camera_cuts",
        "material.create_from_spec",
        "sound_cue.create_from_wave",
        "data_table.create_from_rows",
        "level.organize_actors",
        "widget.author_canvas_text",
        "widget.author_from_spec",
    }
    if resolved_op_key in bounded_domain_authoring or resolved_op_key.startswith("rollback."):
        semantic_graph_required = False
    
    if resolved_op_key and resolved_op_key in UNREAL_OPERATIONS:
        op = UNREAL_OPERATIONS[resolved_op_key]
        operation = resolved_op_key
        mutating = op.mutates_project or action == "create" or high_risk_graph_rewrite
        
        if operation == "rollback.latest":
            action, mutating, high_risk_graph_rewrite, params = "inspect", False, False, {}
        elif operation == "rollback.restore_asset_snapshot":
            token = _snapshot_token_from_request(raw_text)
            params = {"token": token} if token else {}
        elif operation == "project.debug":
            params = build_unreal_debug_params(raw_text)
        elif operation == "niagara.attach_editable_character_fx":
            params = build_unreal_editable_character_fx_params(raw_text)
            target_assets.extend(
                str(params.get(key) or "")
                for key in ("blueprint_path", "system_path")
                if params.get(key)
            )
        elif operation == "niagara.create_emitter":
            params = build_unreal_niagara_create_params(raw_text)
            if params.get("asset_path"):
                target_assets.append(params["asset_path"])
        elif operation == "gameplay.prototype_from_template":
            params = build_unreal_prototype_params(raw_text, settings=settings)
            if params.get("target_path"):
                target_assets.append(params["target_path"])
            params.setdefault("parameters", {})["safe_graph_rewrite"] = False
            params["parameters"]["require_plan_only_for_graph_changes"] = bool(
                high_risk_graph_rewrite
            )
        else:
            params = _parse_operation_arguments(
                operation, op, raw_text, target_assets, intent,
                domain_asset_terms=_DOMAIN_ASSET_TERMS,
                select_asset_path=_select_unreal_asset_path,
                extract_blackboard_key_specs=_extract_blackboard_key_specs,
                extract_sequencer_key_specs=_extract_sequencer_key_specs,
                extract_requested_color=extract_requested_color,
            )
    else:
        operation = "llm_fallback"
        params = {}
        mutating = action == "create" or high_risk_graph_rewrite

    for p_key in (
        "asset_path",
        "target_path",
        "blueprint_path",
        "graph_path",
        "sequence_path",
        "widget_blueprint_path",
        "behavior_tree_path",
        "blackboard_path",
    ):
        if p_key in params and isinstance(params[p_key], str):
            default_name = "NE_AIStudioEmitter" if "niagara" in operation else ("BP_NewBlueprint" if "blueprint" in operation else "Asset")
            params[p_key] = normalize_unreal_package_path(params[p_key], default_name=default_name)

    risk_level = (
        "high" if high_risk_graph_rewrite else ("medium" if mutating else "low")
    )
    semantic_graph = (
        build_semantic_graph_analysis(raw_text, context=context, operation=operation, params=params)
        if semantic_graph_required
        else {}
    )
    if semantic_graph:
        params.setdefault("parameters", {}) if isinstance(params, dict) else None
        if isinstance(params, dict):
            params["semantic_graph_understanding"] = semantic_graph
            if isinstance(params.get("parameters"), dict):
                params["parameters"].setdefault("semantic_graph_understanding", semantic_graph)
                params["parameters"].setdefault("visible_edit_workflow", semantic_graph.get("visible_edit_lifecycle") or [])
                params["parameters"].setdefault("graph_edit_state_machine", semantic_graph.get("lifecycle_states") or [])
                params["parameters"].setdefault("graph_layout_contract", semantic_graph.get("layout_contract") or [])
                params["parameters"].setdefault("graph_edit_progress_stages", semantic_graph.get("progress_stages") or [])
                params["parameters"].setdefault("graph_edit_threading_contract", semantic_graph.get("threading_contract") or {})
    capability_gaps: list[dict[str, Any]] = []
    if not resolved_op_key and _journal_request(raw_text) == "":
        capability_gaps.append({
            "required_capability": "request.explicit_recovery",
            "reason": "A journal lookup cannot undo an edit. Snapshot restoration needs an explicit verified "
                      "token and a vacant original asset path.",
        })
    selected_operation = UNREAL_OPERATIONS.get(operation)
    non_empty_required = {"keys", "nodes", "wait_seconds", "widgets"}
    missing_required = [
        name
        for name in (selected_operation.required if selected_operation else ())
        if name not in params
        or params[name] in (None, "")
        or (name in non_empty_required and not params[name])
    ]
    if missing_required:
        capability_gaps.append(
            {
                "required_capability": "request.required_parameters",
                "reason": "The prompt did not provide all parameters required for safe execution.",
                "missing_parameters": missing_required,
            }
        )
    if operation == "niagara.attach_editable_character_fx" and str(
        (params.get("parameters") or {}).get("FX_SourceMode") or ""
    ) == "camera_facing_character_outline":
        capability_gaps.append(
            {
                "required_capability": "niagara.synthesize_source_strategy_stack",
                "request_fragment": raw_text,
                "source_strategy": "camera_facing_character_outline",
                "reason": "The generic attachment callable does not synthesize a camera-visible silhouette emission stack.",
            }
        )
    return {
        "ok": True,
        "action": action,
        "operation": operation,
        "mutates_project": bool(mutating),
        "requires_confirmation": bool(mutating),
        "high_risk_graph_rewrite": bool(high_risk_graph_rewrite),
        "risk_level": risk_level,
        "semantic_graph_required": bool(semantic_graph_required),
        "semantic_graph_understanding": semantic_graph,
        "visible_edit_lifecycle": semantic_graph.get("visible_edit_lifecycle") if semantic_graph else [],
        "graph_edit_state_machine": semantic_graph.get("lifecycle_states") if semantic_graph else [],
        "graph_layout_contract": semantic_graph.get("layout_contract") if semantic_graph else [],
        "graph_edit_progress_stages": semantic_graph.get("progress_stages") if semantic_graph else [],
        "graph_edit_threading_contract": semantic_graph.get("threading_contract") if semantic_graph else {},
        "affected_assets": list(dict.fromkeys([str(x) for x in target_assets if x])),
        "editor_context_summary": context.get("summary") or "",
        "recommended_model": context.get("recommended_model")
        or "local|cloud|strong_reasoning",
        "steps": generate_unreal_execution_steps(operation, params, raw_text),
        "rewrite_plan": build_rewrite_plan(raw_text, context=context)
        if high_risk_graph_rewrite
        else None,
        "params": params,
        "raw_request": raw_text,
        "complete": not capability_gaps,
        "capability_gaps": capability_gaps,
    }
