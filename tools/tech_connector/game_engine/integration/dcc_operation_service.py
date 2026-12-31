"""Shared DCC prototype/debug intent helpers."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import lru_cache
import json
import re
from typing import Any
from tech_connector.bridges.maya.operation_code import maya_operation_code as maya_operation_code
from tech_connector.bridges.blender.operation_code import (
    _blender_marker_call as _blender_marker_call,
    blender_operation_code as blender_operation_code,
)
from tech_connector.game_engine.integration.dcc_prototype_requests import (
    DCC_HOST_ALIASES as DCC_HOST_ALIASES,
    DCC_TOOL_DOMAINS as DCC_TOOL_DOMAINS,
    PROTOTYPE_VERBS as PROTOTYPE_VERBS,
    DEBUG_TERMS as DEBUG_TERMS,
    PROTOTYPE_CONTEXT_TERMS as PROTOTYPE_CONTEXT_TERMS,
    FEATURE_ALIASES as FEATURE_ALIASES,
    detect_dcc_host as detect_dcc_host,
    is_dcc_prototype_request as is_dcc_prototype_request,
    is_dcc_debug_request as is_dcc_debug_request,
    infer_dcc_template as infer_dcc_template,
    build_dcc_prototype_params as build_dcc_prototype_params,
    attach_operation_context as attach_operation_context,
    build_dcc_debug_params as build_dcc_debug_params,
    dcc_operation_function as dcc_operation_function,
)
from tech_connector.game_engine.integration.dcc_prompt_matching import (
    is_ring_weight_request as is_ring_weight_request,
    is_painter_multi_operation_prompt as is_painter_multi_operation_prompt,
    is_blender_process_export_prompt as is_blender_process_export_prompt,
    _PRESERVATION_VERB as _PRESERVATION_VERB,
    _PRESERVATION_NOUN as _PRESERVATION_NOUN,
    protect_dcc_preservation_nouns as protect_dcc_preservation_nouns,
    DCC_CHANGE_REQUEST_VERBS as DCC_CHANGE_REQUEST_VERBS,
    dcc_request_primary_verb as dcc_request_primary_verb,
    dcc_request_requires_change as dcc_request_requires_change,
    is_blender_bone_name_flip_request as is_blender_bone_name_flip_request,
    dcc_observation_candidate as dcc_observation_candidate,
    dcc_request_is_diagnostic as dcc_request_is_diagnostic,
    _normalized_operation_surface as _normalized_operation_surface,
    _dcc_prompt_to_operation_candidate as _dcc_prompt_to_operation_candidate,
)
from tech_connector.game_engine.integration.dcc_operation_arguments import (
    _dcc_paths as _dcc_paths,
    _blender_render_paths as _blender_render_paths,
    _blender_still_options as _blender_still_options,
    _strip_quotes as _strip_quotes,
    _split_maya_names as _split_maya_names,
    _extract_maya_plugs as _extract_maya_plugs,
    _extract_json_tail as _extract_json_tail,
    _maya_file_candidates as _maya_file_candidates,
    resolve_maya_transfer_files as resolve_maya_transfer_files,
    _parse_scalar as _parse_scalar,
    _extract_arg_list as _extract_arg_list,
    _extract_kwargs as _extract_kwargs,
    _extract_function_path as _extract_function_path,
    _extract_color as _extract_color,
    _word_in_text as _word_in_text,
    _build_maya_operation_params as _build_maya_operation_params,
    _build_blender_operation_params as _build_blender_operation_params,
    _split_blender_names as _split_blender_names,
    _extract_blender_function_path as _extract_blender_function_path,
)


@dataclass(frozen=True)
class DccOperation:
    key: str
    label: str
    function: str
    required: tuple[str, ...] = ()
    optional: dict[str, Any] = field(default_factory=dict)
    mutates_project: bool = False
    description: str = ""
    execution_mode: str = "host_native"
    input_schema: dict[str, Any] = field(default_factory=dict)
    idempotent: bool = False
    inspection: dict[str, Any] = field(default_factory=dict)
    literal_planning: dict[str, Any] = field(default_factory=dict)
    script_globals: tuple[str, ...] | None = None
    script_global_modules: dict[str, str] = field(default_factory=dict)
    context_read_safe: bool = False
    preview: dict[str, Any] = field(default_factory=dict)
    invocation_contract: dict[str, Any] = field(default_factory=dict)


# A continuation is an outcome guaranteed by the operation, not just a verb
# that appears somewhere in its description. Each clause has to match in full.
_MAYA_CONTROL_STAGES = (
    r"bake(?:\s+(?:onto\s+|to\s+)?(?:the\s+)?(?:(?:maya|animator|rig)\s+)?controls?)?",
    r"save(?:\s+(?:(?:the|this)\s+)?(?:output\s+)?(?:scene|result|file|it))?"
    r"(?:\s+(?:as\s+|to\s+)?(?:\"[^\"\r\n]+\.m[ab]\"|'[^'\r\n]+\.m[ab]'|[^\s,;]+\.m[ab]))?",
)


_MAYA_TYPE_ALIASES = {
    "joint": ("joint", "joints", "bone", "bones", "skeleton"),
    "mesh": ("mesh", "meshes", "geometry", "geo"),
    "camera": ("camera", "cameras"),
    "light": ("light", "lights"),
    "locator": ("locator", "locators"),
    "nurbsCurve": ("curve", "curves", "nurbs curve", "nurbs curves"),
    "transform": ("transform", "transforms"),
    "parentConstraint": ("parent constraint", "parent constraints"),
    "orientConstraint": ("orient constraint", "orient constraints"),
    "pointConstraint": ("point constraint", "point constraints"),
    "scaleConstraint": ("scale constraint", "scale constraints"),
    "aimConstraint": ("aim constraint", "aim constraints"),
    "skinCluster": ("skincluster", "skin cluster", "skin clusters"),
    "shadingEngine": ("shading engine", "shading engines", "materials", "material", "shader", "shaders"),
}


def _node_query_schema(**fields):
    return {"type":"object", "required":[], "properties":{
        **fields, "limit":{"type":"integer", "minimum":1, "maximum":10000},
        "first_only":{"type":"boolean"}}, "additionalProperties":False}


def _maya_template_operation(kind: str) -> DccOperation:
    name = kind.title()
    return DccOperation(
        key=f"rigging.load_{kind}_template",
        label=f"Maya Load {name} Rig Template",
        # All three dispatchers must run the namespace and source checks, even
        # when the caller supplied its arguments directly through MCP.
        function=f"ai_studio.maya.generated.load_{kind}_rig_template",
        optional={"template_path": "", "namespace": f"TC_{name}", "reference": False,
                  "merge_namespaces_on_clash": False},
        input_schema={
            "type": "object", "required": [], "additionalProperties": False,
            "properties": {
                "template_path": {
                    "type": "string", "pattern": r"^(?:$|(?:[A-Za-z]:[\\/]|/(?!/))[^\x00\r\n]*\.[mM][aA])$",
                    "description": "Use the connected Maya host default or an absolute Maya ASCII template path.",
                },
                "namespace": {"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_]*$"},
                "reference": {"type": "boolean"},
                "merge_namespaces_on_clash": {"type": "boolean", "const": False},
            },
        },
        mutates_project=True,
        description=(
            f"Import or reference the {kind} skeleton template including reverse-foot joints "
            f"through maya_tools.Rigging.rig_template.load_{kind}_rig_template. "
            f"Defaults to a fresh TC_{name} namespace on the connected Maya host. "
            "Existing namespaces cannot be reused. Choose a different namespace for another instance."
        ),
    )


MAYA_OPERATIONS: dict[str, DccOperation] = {
    "scene.development_context": DccOperation(
        key="scene.development_context", label="Maya Development Context",
        invocation_contract={"selection_defaults":{"targets":[]}},
        function="maya_tools.development_context.collect_development_context",
        optional={"targets": [], "material_targets": [], "candidate_targets": [], "max_objects": 8, "max_chars": 14000, "allow_missing": False},
        input_schema={"type": "object", "properties": {
            "targets": {"type": "array", "items": {"type": "string"}},
            "material_targets": {"type": "array", "items": {"type": "string"}},
            "candidate_targets":{"type":"array","maxItems":16,"items":{"type":"string","minLength":1,"maxLength":1024}},
            "max_objects": {"type": "integer", "minimum": 1, "maximum": 16},
            "allow_missing": {"type": "boolean"},
            "max_chars": {"type": "integer", "minimum": 2000, "maximum": 48000}}, "additionalProperties": False},
        description="Read exact nodes or current selection, UUID/reference ownership, root-anchored namespace, authored attributes and rig metadata, connections, joint transforms and direct animation revision hashes. No edits or UI changes. Explicitly excludes mesh topology, skin weights, animation tangents/layers and evaluated deformation; inspect those separately.",
    ),
    "pipeline.create_rigged_proxy": DccOperation(
        key="pipeline.create_rigged_proxy",
        label="Maya Create Rigged Transfer Proxy",
        function="maya_tools.Rigging.validation_proxy.create_rigged_proxy",
        optional={
            "name_prefix": "AIStudio_Proxy",
            "start_frame": 1,
            "end_frame": 24,
            "travel_distance": 100.0,
        },
        mutates_project=True,
        description="Create a disposable skinned and animated proxy for validating skeletal FBX transfer pipelines.",
        input_schema={"type": "object", "properties": {
            "name_prefix": {"type": "string", "pattern": "^[A-Za-z_][A-Za-z0-9_:]*$"},
            "start_frame": {"type": "integer"}, "end_frame": {"type": "integer"},
            "travel_distance": {"type": "number"}}, "additionalProperties": False},
        inspection={"operation": "pipeline.inspect_rigged_proxy",
            "params": {"name_prefix": "name_prefix", "start_frame": "start_frame", "end_frame": "end_frame"},
            "checks": {"animation_start_frame": "start_frame", "animation_end_frame": "end_frame", "root_motion_end": "travel_distance"},
            "assertions": {"parity_checks.joint hierarchy": {"equals": True},
                "parity_checks.skin influence count and normalization": {"equals": True},
                "parity_checks.animation frame range": {"equals": True},
                "parity_checks.material assignments": {"equals": True}}},
    ),
    "pipeline.inspect_rigged_proxy": DccOperation(
        key="pipeline.inspect_rigged_proxy",
        label="Maya Inspect Rigged Transfer Proxy",
        function="maya_tools.Rigging.validation_proxy.inspect_rigged_proxy",
        optional={"name_prefix": "AIStudio_Proxy", "start_frame": 1, "end_frame": 24},
        description="Read back joint hierarchy, skin normalization, animation range, and material assignment.",
        input_schema={"type": "object", "properties": {
            "name_prefix": {"type": "string"}, "start_frame": {"type": "integer"},
            "end_frame": {"type": "integer"}}, "additionalProperties": False},
    ),
    "navigation.frame_selection": DccOperation(
        key="navigation.frame_selection",
        label="Maya Frame Selection",
        function="ai_studio.maya.generated.navigation_frame_selection",
        optional={"objects": []},
        description="Frame the current selection or named objects in the Maya viewport.",
    ),
    "navigation.open_panel": DccOperation(
        key="navigation.open_panel",
        label="Maya Open Panel",
        function="ai_studio.maya.generated.navigation_open_panel",
        required=("panel",),
        description="Open a common Maya editor panel such as Outliner, Node Editor, Graph Editor, Hypershade, or Script Editor.",
    ),
    "scene.select": DccOperation(
        key="scene.select",
        label="Maya Select Objects",
        function="ai_studio.maya.generated.scene_select",
        required=("objects",),
        optional={"replace": True},
        mutates_project=True,
        description="Select one or more Maya nodes by name.",
    ),
    "scene.move": DccOperation(
        key="scene.move",
        label="Maya Move Object",
        function="ai_studio.maya.generated.scene_move",
        required=("objects", "translation"),
        optional={"relative": True},
        mutates_project=True,
        description="Move one or more Maya nodes by a small translation vector.",
    ),
    "scene.ls": DccOperation(
        key="scene.ls",
        label="Maya List Nodes",
        function="ai_studio.maya.generated.scene_ls",
        input_schema=_node_query_schema(selection={"type":"boolean"}, type={"type":"string"},
            long={"type":"boolean"}, flatten={"type":"boolean"},
            name_patterns={"type":"array","items":{"type":"string"}}),
        invocation_contract={"list_filter":"type", "returns_total":True, "observation_only":True,
            "value_aliases":{"type":_MAYA_TYPE_ALIASES}},
        optional={"selection": False, "type": "", "long": False, "flatten": False, "limit": 50, "first_only": False},
        mutates_project=False,
        description="List and count Maya nodes filtered by selection and native type. total_count covers all matches before limit. count covers returned names. Use the exact Maya type identifier.",
    ),
    "scene.list_joints": DccOperation(
        key="scene.list_joints",
        label="Maya List Joints",
        function="ai_studio.maya.generated.scene_list_joints",
        input_schema=_node_query_schema(),
        invocation_contract={"returns_total":True, "observation_only":True},
        optional={"limit": 20, "first_only": False},
        mutates_project=False,
        description="List Maya joint/bone names from the current scene.",
    ),
    "scene.create_locator": DccOperation(
        key="scene.create_locator",
        label="Maya Create Locator",
        function="ai_studio.maya.generated.scene_create_locator",
        optional={"name": "locator", "select": True},
        mutates_project=True,
        description="Create a Maya locator and optionally select it.",
    ),
    "scene.create_control": DccOperation(
        key="scene.create_control",
        label="Maya Create Control",
        function="ai_studio.maya.generated.scene_create_control",
        optional={"name": "control_ctrl", "shape": "circle", "position": None, "select": True, "if_missing": False},
        mutates_project=True,
        description="Create a simple Maya NURBS control curve and optionally position/select it.",
    ),
    "maya.adjust_facial_control_rig": DccOperation(
        key="maya.adjust_facial_control_rig",
        label="Maya Adjust Facial Control Rig",
        function="ai_studio.maya.generated.maya_adjust_facial_control_rig",
        optional={"controls": {}, "expression": "", "frame_range": [], "export_path": ""},
        mutates_project=True,
        description="Key explicit numeric facial controls at the active frame. A named expression, multi-frame range, or exported clip requires independent review beyond these keys.",
    ),
    "maya.scan_facial_rig": DccOperation(
        key="maya.scan_facial_rig",
        label="Maya Scan Facial Rig",
        function="ai_studio.maya.generated.maya_scan_facial_rig",
        optional={"control_patterns": ["*_ctrl", "*CTRL*", "*face*", "*jaw*", "*brow*", "*eye*", "*mouth*"], "include_selection": True},
        mutates_project=False,
        description="Read back Maya facial-control candidates, current selection, and playback range before facial animation edits.",
    ),
    "node.inspect_connection": DccOperation(
        key="node.inspect_connection", label="Inspect Maya plug connection",
        function="maya_tools.connection_readback.inspect_connection",
        required=("source_attr","destination_attr"), context_read_safe=True,
        description="Check a unique source and destination plug through conversion nodes."),
    "node.connect_attr": DccOperation(
        key="node.connect_attr",
        inspection={"operation":"node.inspect_connection",
                    "params":{"source_attr":"source_attr","destination_attr":"destination_attr"},
                    "assertions":{"connected":{"equals":True}}},
        label="Maya Connect Attributes",
        function="ai_studio.maya.generated.node_connect_attr",
        required=("source_attr", "destination_attr"),
        optional={"force": True},
        mutates_project=True,
        description="Connect one Maya attribute plug to another, such as ctrl.tx to joint.rx.",
    ),
    "node.disconnect_attr": DccOperation(
        key="node.disconnect_attr",
        inspection={"operation":"node.inspect_connection",
                    "params":{"source_attr":"source_attr","destination_attr":"destination_attr"},
                    "assertions":{"connected":{"equals":False}}},
        label="Maya Disconnect Attributes",
        function="ai_studio.maya.generated.node_disconnect_attr",
        required=("source_attr", "destination_attr"),
        mutates_project=True,
        description="Disconnect one Maya attribute plug from another.",
    ),
    "constraints.create": DccOperation(
        key="constraints.create",
        label="Maya Create Constraint",
        function="ai_studio.maya.generated.constraints_create",
        required=("constraint_type", "targets", "driven"),
        optional={"maintain_offset": True},
        mutates_project=True,
        description="Create a parent/orient/point/scale/aim constraint between named Maya objects.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Maya Create Material",
        function="ai_studio.maya.generated.material_create",
        required=("material_name",),
        optional={"shader_type": "lambert", "color": None},
        mutates_project=True,
        description="Create a Maya material/shader and shading group.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Maya Assign Material",
        function="ai_studio.maya.generated.material_assign",
        required=("material_name",),
        optional={"objects": []},
        mutates_project=True,
        description="Assign a material to the current selection or named objects.",
    ),
    "material.set_color": DccOperation(
        key="material.set_color",
        label="Maya Set Material Color",
        function="ai_studio.maya.generated.material_set_color",
        required=("material_name", "color"),
        mutates_project=True,
        description="Set a material color from a color name, RGB triplet, or hex value.",
    ),
    "skin.bind": DccOperation(
        key="skin.bind",
        label="Maya Bind Skin",
        function="ai_studio.maya.generated.skin_bind",
        required=("mesh", "influences"),
        optional={"to_selected": False, "maximum_influences": 4, "dropoff_rate": 4.0},
        mutates_project=True,
        description="Bind a mesh to one or more joint influences with skinCluster.",
    ),
    "skin.add_influence": DccOperation(
        key="skin.add_influence",
        label="Maya Add Skin Influence",
        function="ai_studio.maya.generated.skin_add_influence",
        required=("mesh", "influence"),
        optional={"weight": 0.0},
        mutates_project=True,
        description="Add an influence joint to an existing skinCluster.",
    ),
    "skin.remove_influence": DccOperation(
        key="skin.remove_influence",
        label="Maya Remove Skin Influence",
        function="ai_studio.maya.generated.skin_remove_influence",
        required=("mesh", "influence"),
        mutates_project=True,
        description="Remove an influence joint from an existing skinCluster.",
    ),
    "skin.set_weights": DccOperation(
        key="skin.set_weights",
        label="Maya Set Skin Weights",
        function="ai_studio.maya.generated.skin_set_weights",
        required=("mesh", "influence", "weight"),
        optional={"components": []},
        mutates_project=True,
        input_schema={'type':'object','required':['mesh','influence','weight'],
            'properties':{'mesh':{'type':'string','minLength':1},'influence':{'type':'string','minLength':1},
                'weight':{'type':'number','minimum':0,'maximum':1},
                'components':{'type':'array','maxItems':4096,'items':{'type':'string','minLength':1}}},
            'additionalProperties':False},
        description="Set skin weights for selected or named components with skinPercent.",
    ),
    "api.call": DccOperation(
        key="api.call",
        label="Maya API Call",
        function="ai_studio.maya.generated.api_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        input_schema={"type":"object","required":["function"],"properties":{
            "function":{"type":"string","minLength":1,"description":"One actual qualified Maya/Python callable path, not a script descriptor or retained object."},
            "args":{"type":"array"},"kwargs":{"type":"object"}},"additionalProperties":False},
        mutates_project=True,
        description="Call a Maya Python API function, including OpenMaya class methods, with explicit JSON-friendly args/kwargs through the Maya bridge. Use script.run when host objects must be shared across steps.",
    ),
    "script.run": DccOperation(
        key="script.run",
        label="Maya Run Script",
        function="ai_studio.maya.generated.script_run",
        required=("code",),
        mutates_project=True,
        script_globals=("cmds", "om", "om2", "json"),
        script_global_modules={'cmds':'maya.cmds', 'om':'maya.OpenMaya', 'om2':'maya.api.OpenMaya', 'json':'json'},
        description="Run one complete Maya Python script through the authenticated bridge; OpenMaya objects stay inside Maya for that call.",
    ),
    "tool.call": DccOperation(
        key="tool.call",
        label="Maya Tool Call",
        function="ai_studio.maya.generated.tool_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        mutates_project=True,
        description="Call a maya_tools package function with explicit args/kwargs.",
    ),
    "rigging.create_rig": DccOperation(
        key="rigging.create_rig",
        label="Maya Create Rig",
        function="ai_studio.maya.generated.rigging_create_rig",
        required=("root_joint",),
        optional={"required_control": "", "expected_scene": ""},
        input_schema={
            "type": "object", "required": ["root_joint"], "additionalProperties": False,
            "properties": {
                "root_joint": {"type": "string", "minLength": 1},
                "required_control": {"type": "string", "minLength": 1},
                "expected_scene": {"type": "string", "minLength": 1},
            },
        },
        mutates_project=True,
        description=(
            "Build a control rig from one existing Maya root joint. When a required control is "
            "specified, reuse it if present and verify it after creation. Optionally require the named scene."
        ),
    ),
    "rigging.load_biped_template": _maya_template_operation("biped"),
    "rigging.load_quadruped_template": _maya_template_operation("quadruped"),
    "rigging.auto_skinner": DccOperation(
        key="rigging.auto_skinner",
        preview={"operation":"rigging.preview_skin", "result_path":"result.context_fingerprint"},
        label="Maya Auto Skinner",
        function="maya_tools.Rigging.auto_skinner.auto_skin",
        required=("mesh_name",),
        optional={"influence_joints": [], "falloff": 2.0, "root_joint": None, "max_influences":4,
            "smooth_iterations":0,"vertex_indices":None,"region_masks":None,
            "overwrite_existing_weights":False,"expected_context_fingerprint":None},
        input_schema={"type":"object","required":["mesh_name"],"properties":{
            "mesh_name":{"type":"string","minLength":1},"influence_joints":{"type":"array","items":{"type":"string"},"maxItems":256},
            "root_joint":{"type":["string","null"]},"max_influences":{"type":"integer","minimum":1,"maximum":16},
            "falloff":{"type":"number","minimum":.25,"maximum":8},"smooth_iterations":{"type":"integer","minimum":0,"maximum":8},
            "vertex_indices":{"type":["array","null"],"items":{"type":"integer","minimum":0},"uniqueItems":True},
            "region_masks":{"type":["array","null"],"items":{"type":"object","required":["vertices","influences"],"properties":{
                "vertices":{"type":"array","items":{"type":"integer","minimum":0}},"influences":{"type":"array","items":{"type":"string"},"minItems":1}},"additionalProperties":False}},
            "overwrite_existing_weights":{"type":"boolean"},"expected_context_fingerprint":{"type":["string","null"]}},"additionalProperties":False},
        inspection={"operation":"rigging.inspect_skin","params":{"mesh_name":"mesh_name","max_influences":"max_influences"},
            "assertions":{"ok":{"equals":True}}},
        mutates_project=True,
        description="Bind a Maya mesh using exact influence_joints or root_joint. Weights propagate along the surface and respect region masks and locks. New studio binds can report measured hand and bend checks. Existing weights require explicit overwrite_existing_weights=true. Optional expected_context_fingerprint guards a prior preview. Supports native undo, rollback and weight readback. Return all influences to bind pose before changing existing skins.",
    ),
    "rigging.preview_skin": DccOperation(
        key="rigging.preview_skin",label="Maya Preview Automatic Skin Weights",function="maya_tools.Rigging.auto_skinner.preview_auto_skin",
        required=("mesh_name",),optional={"influence_joints":[],"root_joint":None,"max_influences":4,"falloff":2.0,
            "smooth_iterations":0,"vertex_indices":None,"region_masks":None},
        description="Compute the exact auto-skin candidate without editing. Returns context_fingerprint, candidate digest, influence identities and solver timing. Use its fingerprint when applying the same parameters; never invent joint names.",
    ),
    "rigging.inspect_skin": DccOperation(
        key="rigging.inspect_skin",label="Maya Inspect Actual Skin Weights",function="maya_tools.Rigging.skin_quality.inspect_skin",
        required=("mesh_name",),optional={"max_influences":4},
        context_read_safe=True,
        description="Bulk independent readback of real skin weights: normalization, finite/nonnegative values, unweighted vertices, influence limits, locked influences and weight fingerprint. Does not pose or modify the scene.",
    ),
    "rigging.inspect_skin_topology": DccOperation(
        key="rigging.inspect_skin_topology",label="Maya Compare Skin and Visible Topology",
        function="maya_tools.Rigging.skin_quality.inspect_skin_topology",
        required=("mesh_name",),context_read_safe=True,
        input_schema={"type":"object","required":["mesh_name"],"additionalProperties":False,
                      "properties":{"mesh_name":{"type":"string","minLength":1}}},
        description="Read-only diagnostic for disagreement between reported skin weights and deformation. Compare bound skin input, evaluated skin output and visible polygon topology, report possible topology-changing history, and warn against assuming component index equivalence. Matching topology is not proof of correct weights, displacement, or a safe repair.",
    ),
    "rigging.test_skin_poses": DccOperation(
        key="rigging.test_skin_poses",label="Maya Test Skin Deformation Poses",function="maya_tools.Rigging.skin_quality.test_skin_poses",
        required=("mesh_name","poses"),optional={"max_edge_stretch":3.0,"max_collapsed_fraction":.02,"min_movement":.0001,
                                               "vertex_indices":None},
        mutates_project=True,
        input_schema={"type":"object","required":["mesh_name","poses"],"properties":{
            "mesh_name":{"type":"string","minLength":1},"poses":{"type":"array","minItems":1,"maxItems":24,"items":{"type":"object","required":["name"],"anyOf":[{"required":["rotations"]},{"required":["controls"]}],
                "properties":{"name":{"type":"string"},"rotations":{"type":"object","minProperties":1,"maxProperties":64,"additionalProperties":{"type":"array","minItems":3,"maxItems":3,"items":{"type":"number"}}},
                    "controls":{"type":"object","minProperties":1,"maxProperties":64,"additionalProperties":{"type":"number"}}},"additionalProperties":False}},
            "max_edge_stretch":{"type":"number","minimum":1},"max_collapsed_fraction":{"type":"number","minimum":0,"maximum":1},
            "min_movement":{"type":"number","minimum":0},
            "vertex_indices":{"type":["array","null"],"minItems":1,"maxItems":128,"uniqueItems":True,
                              "items":{"type":"integer","minimum":0}}},"additionalProperties":False},
        description="Temporarily pose exact skin joints with rotations or rig transform controls={node.rotateZ:angle,node.translateX:distance} in current Maya units. Measure actual deformation, edge distortion, movement and bounded worst-vertex evidence. Optionally report the measured displacement of each requested visible vertex by index. Restores channels, selection, time, autokey and undo. Connected/locked channels are refused. No self-intersection or artistic-quality claim.",
    ),
    "animation.inspect_range": DccOperation(
        key="animation.inspect_range",
        label="Maya Inspect Animation Range",
        function="maya_tools.Animation.bridge_timeline.inspect_animation_range",
        invocation_contract={"observation_only":True},
        description="Inspect keyed animation curves in the Maya scene. Report curve count, key count and the first and last key frames, or empty bounds when there are no keys.",
    ),
    "io.import_fbx": DccOperation(
        key="io.import_fbx",
        label="Maya Import FBX",
        function="maya_tools.Animation.bridge_import.import_fbx",
        required=("filepath",),
        optional={"namespace": "",'preserve_undo_history':False},
        mutates_project=True,
        description="Add an FBX asset into a separate namespace and report created nodes. Does not merge animation onto existing referenced rigs; use animation.merge_reference_fbx for that. preserve_undo_history=True uses a fresh namespace and the native FBX command without clearing older undo history; imported asset creation itself is not a native undoable edit.",
    ),
    'scene.inspect_reference_swap_inputs': DccOperation(
        key='scene.inspect_reference_swap_inputs', label='Maya Inspect Character Reference Swap Inputs',
        function='maya_tools.Animation.reference_swap.inspect_swap_inputs', required=('reference_node',),
        optional={'candidate_reference_node':''}, context_read_safe=True,
        input_schema={'type':'object','required':['reference_node'],'properties':{
            'reference_node':{'type':'string','minLength':1},
            'candidate_reference_node':{'type':'string'}},'additionalProperties':False},
        description='Before swapping a Maya rig, character, low-resolution or high-resolution reference, inspect the exact loaded reference node and compare its shot-side incoming animation/controller plugs with a second already-loaded candidate. Reports absent, type-changed, locked and already-driven destinations and preexisting failed reference edits. Does not load or replace references, mutate the scene, approve a swap, or prove equivalent deformation. Nested references and ambiguous reference members require separate exact inspection.'),
    'scene.preview_reference_swap': DccOperation(
        key='scene.preview_reference_swap', label='Maya Preview Guarded Character Reference Replacement',
        function='maya_tools.Animation.reference_swap.preview_swap',
        required=('reference_node','candidate_reference_node','motion_members','frames'), context_read_safe=True,
        input_schema={'type':'object','required':['reference_node','candidate_reference_node','motion_members','frames'],
            'properties':{'reference_node':{'type':'string','minLength':1},'candidate_reference_node':{'type':'string','minLength':1},
                'motion_members':{'type':'array','items':{'type':'string','minLength':1},'minItems':1,'maxItems':8,'uniqueItems':True},
                'frames':{'type':'array','items':{'type':'number'},'minItems':3,'maxItems':24,'uniqueItems':True}},'additionalProperties':False},
        description='Read exact loaded target and distinct loaded candidate references with no edits. Verify available shot animation connections and existing same-named joint or transform members, then fingerprint the local asset files and native shot inputs and motion at the requested frames. This is not whole-mesh deformation or unsampled-frame verification.'),
    'scene.apply_reference_swap': DccOperation(
        key='scene.apply_reference_swap', label='Maya Apply Guarded Character Reference Replacement',
        function='maya_tools.Animation.reference_swap.apply_swap', mutates_project=True,
        required=('reference_node','candidate_reference_node','motion_members','frames','expected_context_fingerprint'),
        input_schema={'type':'object','required':['reference_node','candidate_reference_node','motion_members','frames','expected_context_fingerprint'],
            'properties':{'reference_node':{'type':'string','minLength':1},'candidate_reference_node':{'type':'string','minLength':1},
                'motion_members':{'type':'array','items':{'type':'string','minLength':1},'minItems':1,'maxItems':8,'uniqueItems':True},
                'frames':{'type':'array','items':{'type':'number'},'minItems':3,'maxItems':24,'uniqueItems':True},
                'expected_context_fingerprint':{'type':'string','minLength':1}},'additionalProperties':False},
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.reference_swap_request',
                          'target_parameter':'reference_node','existing_target':True},
        preview={'operation':'scene.preview_reference_swap','prepare_in_plan':True,'require_plan_binding':True,'fingerprint_parameter':'expected_context_fingerprint',
                 'result_path':'result.context_fingerprint','identity_parameters':['reference_node','candidate_reference_node','motion_members','frames']},
        inspection={'operation':'scene.inspect_reference_swap_result','result_params':{'audit':'result.audit'},
                    'assertions':{'ok':{'equals':True}}},
        description='Switch only the approved loaded Maya character reference to the file of an already-loaded compatible candidate. Preserve the shot connection source identities, sampled input values and sampled transform motion, reference node and namespace, unrelated reference inventory, time and selection. Checks for failed edits, restores original reference and verifies scoped state on mismatch. Does not save files or promise native Undo, arbitrary rig equivalence, or full-mesh deformation.'),
    'scene.inspect_reference_swap_result': DccOperation(
        key='scene.inspect_reference_swap_result', label='Maya Inspect Completed Reference Replacement',
        function='maya_tools.Animation.reference_swap.inspect_swap_result', required=('audit',),
        input_schema={'type':'object','required':['audit'],'properties':{'audit':{'type':'object'}},'additionalProperties':False},
        description='Independently re-read the actual reference identity, animation connections, sampled transforms and editor state using the exact previous replacement audit. Does not write or authorize another edit.'),
    'animation.preview_reference_fbx': DccOperation(
        key='animation.preview_reference_fbx',label='Maya Preview Referenced Animation Merge',
        function='maya_tools.Animation.reference_animation.preview_reference_animation',required=('filepath',),
        optional={'namespace':''},context_read_safe=True,
        input_schema={'type':'object','required':['filepath'],'properties':{'filepath':{'type':'string','minLength':1},
            'namespace':{'type':'string'}},'additionalProperties':False},
        description='Read the exact animation FBX file revision and one selected or explicitly named referenced character namespace, joint ownership/rest data and direct transform-curve revision. No import or edits. Empty namespace resolves the selected reference; it is not an asset-creation namespace. Bound to 64 MiB FBX, 256 joints and 50,000 keys.'),
    'animation.merge_reference_fbx': DccOperation(
        key='animation.merge_reference_fbx',label='Maya Merge Animation FBX onto Existing Reference',
        function='maya_tools.Animation.reference_animation.merge_reference_animation',
        required=('filepath','expected_context_fingerprint'),optional={'namespace':''},mutates_project=True,
        input_schema={'type':'object','required':['filepath','expected_context_fingerprint'],'properties':{
            'filepath':{'type':'string','minLength':1},'expected_context_fingerprint':{'type':'string','minLength':1},
            'namespace':{'type':'string'}},'additionalProperties':False},
        preview={'operation':'animation.preview_reference_fbx','prepare_in_plan':True,
            'fingerprint_parameter':'expected_context_fingerprint','result_path':'result.context_fingerprint',
            'identity_parameters':['filepath','namespace']},
        inspection={'operation':'animation.inspect_reference_fbx','result_params':{'audit':'result.audit'},
                    'assertions':{'ok':{'equals':True}}},
        invocation_contract={'repeat_effect':'replace_native_state','common':'Merge matching keyed translate/rotate/scale channels from the FBX into the existing selected or explicitly named referenced joint hierarchy. Preserve the reference, skinning, other instances, selection, time, timeline, units, FBX import settings and older undo history. Source data is decoded in a disposable namespace using the native FBX command; the general file-import command is not used. A native undoable curve command applies and verifies every curve, key and intermediate sample, with rollback on failure. Does not save scenes/reference files or retarget animation; constrained, layered, shared or locked destination channels are rejected if needed. Maya Undo must be enabled. Bound to 256 joints, 50,000 keys, 64 MiB FBX and 50,000 scene nodes.'},
        description='Merge an animation FBX onto the existing referenced character in the selected or explicit namespace. Update matching joint animation without rebuilding the rig, importing a duplicate character, re-skinning or retargeting to controls. Controller-prepared preview, native curve verification, rollback and Undo/Redo preserve existing reference and unrelated work. No saves. Reject ambiguous/mismatched hierarchies and unsupported driven channels.'),
    'animation.inspect_reference_fbx': DccOperation(
        key='animation.inspect_reference_fbx',label='Maya Inspect Referenced Animation Merge',
        function='maya_tools.Animation.reference_animation.inspect_reference_animation',required=('audit',),
        input_schema={'type':'object','required':['audit'],'properties':{'audit':{'type':'object'}},'additionalProperties':False},
        description='Independently read the actual referenced hierarchy and updated native transform curves using the merge writer audit. Refuse stale file/reference/curve revisions. Does not import, retarget, skin, edit, pose, save or change selection.'),
    "pipeline.translate_imported_meshes": DccOperation(
        key="pipeline.translate_imported_meshes",
        label="Maya Translate Imported Meshes",
        function="maya_tools.Animation.bridge_import.translate_imported_meshes",
        required=("objects", "translation"),
        optional={"relative": True},
        mutates_project=True,
        description="Move visible meshes from an upstream Maya import and verify world positions.",
    ),
    "animation.set_key": DccOperation(
        key="animation.set_key",
        label="Maya Set Transform Key",
        function="maya_tools.Animation.bridge_keyframe.set_keyframe",
        required=("object_name", "attribute", "value", "frame"),
        mutates_project=True,
        description="Set and verify one Maya transform key at a requested frame.",
    ),
    "animation.export": DccOperation(
        key="animation.export",
        label="Maya Export FBX",
        function="maya_tools.Animation.anim_export.bridge_export.export_fbx",
        required=("export_path",),
        optional={"start_frame": 1, "end_frame": 120, "selected_only": True, "nodes": [], "bake_animation": True, "use_animation_range": False},
        mutates_project=True,
        description="Export selected Maya meshes or baked rig animation to FBX.",
    ),
    "rigging.validate_publish_source": DccOperation(
        key="rigging.validate_publish_source",
        label="Maya Validate Rig Publish Source",
        function="maya_tools.Rigging.rig_publish_validation.validate_rig_publish_source",
        optional={"selection": []},
        mutates_project=False,
        description=(
            "Validate selected skinned-character naming, duplicate short names, "
            "joint hierarchy, mesh, and skin binding before FBX publishing."
        ),
    ),
    "io.validate_export_artifact": DccOperation(
        key="io.validate_export_artifact",
        label="Validate Maya FBX Publish Artifact",
        function="maya_tools.Rigging.rig_publish_validation.validate_fbx_artifact",
        required=("filepath",),
        mutates_project=False,
        description="Verify that the published FBX exists, is non-empty, and has an FBX header.",
    ),
    "animation.hik_retarget": DccOperation(
        key="animation.hik_retarget",
        label="Maya HumanIK Retarget FBX",
        function="maya_tools.Rigging.mocap.hik_retarget.retarget_fbx_hik",
        required=("target_rig", "source_fbx", "output_fbx"),
        optional={
            "source_mapping": None,
            "source_hik_fbx": None,
            "source_tpose_frame": None,
            "target_character": None,
            "source_character": "AIStudioSourceCharacter",
            "source_namespace": "AIStudioSource",
            "target_namespace": "MannyRig_v01_retarget",
            "reset_scene": True,
        },
        mutates_project=True,
        description="Retarget a characterized or companion-matched animated FBX through HumanIK and export the baked target skeleton.",
    ),
    "animation.fbx_to_control_rig": DccOperation(
        key="animation.fbx_to_control_rig",
        invocation_contract={
            "primary_verbs": ("import", "retarget", "transfer", "bring"),
            "internal_stages": _MAYA_CONTROL_STAGES,
        },
        label="Maya FBX to Control Rig",
        function="maya_tools.Rigging.mocap.fbx_to_control_rig.transfer_fbx_animation_to_control_rig",
        required=("animation_fbx", "rig_scene", "target_hik_fbx", "output_scene"),
        optional={
            "source_hik_fbx": None,
            "source_tpose_frame": None,
            "source_mapping": None,
            "mapping_profile": None,
            "solved_fbx": None,
            "target_character": None,
            "rig_namespace": "CharacterRig",
            "solved_namespace": "RetargetSolved",
            "overwrite": False,
            "force_discard_scene": False,
        },
        mutates_project=True,
        description="Retarget animation FBX via HumanIK to an animator control rig using explicit rig-scene, target-HIK and output files. Opens clean work scenes and bakes controls into a saved output scene. This is not a merge into an existing referenced namespace.",
    ),
    "animation.fbx_to_engine": DccOperation(
        key="animation.fbx_to_engine",
        invocation_contract={
            "primary_verbs": ("import", "retarget", "transfer", "bring"),
            "internal_stages": (*_MAYA_CONTROL_STAGES,
                r"export\s+(?:(?:baked|clean)\s+)?(?:skeleton|engine)\s+fbx"
                r"(?:\s+(?:\"[^\"\r\n]+\.fbx\"|'[^'\r\n]+\.fbx'|[^\s,;]+\.fbx))?"),
        },
        label="Maya Retarget Controls and Export Engine FBX",
        function="maya_tools.Rigging.mocap.fbx_to_engine.transfer_fbx_to_engine",
        required=("animation_fbx", "rig_scene", "target_hik_fbx", "output_scene", "output_fbx"),
        optional={
            "source_hik_fbx": None,
            "source_mapping": None,
            "source_tpose_frame": None,
            "mapping_profile": None,
            "target_character": None,
            "overwrite": False,
            "force_discard_scene": False,
        },
        mutates_project=True,
        description="Retarget a selected FBX through HumanIK, bake Maya animator controls, then export only the clean target deform skeleton for an engine import.",
    ),
    "modeling.create_primitive": DccOperation(
        key="modeling.create_primitive",
        label="Maya Create Primitive",
        function="ai_studio.maya.generated.modeling_create_primitive",
        required=("primitive_type",),
        optional={"name": "Primitive", "size": 1.0},
        mutates_project=True,
        description="Create a geometric mesh primitive (cube, sphere, cylinder) in Maya.",
    ),
}

MAYA_OPERATIONS['rigging.preview_skin'] = replace(MAYA_OPERATIONS['rigging.preview_skin'],input_schema={
    **MAYA_OPERATIONS['rigging.auto_skinner'].input_schema,
    'properties':{name:value for name,value in MAYA_OPERATIONS['rigging.auto_skinner'].input_schema['properties'].items()
        if name not in {'overwrite_existing_weights','expected_context_fingerprint'}}})
MAYA_OPERATIONS['rigging.inspect_skin'] = replace(MAYA_OPERATIONS['rigging.inspect_skin'],input_schema={
    'type':'object','required':['mesh_name'],'properties':{'mesh_name':{'type':'string','minLength':1},
        'max_influences':{'type':'integer','minimum':1,'maximum':16}},'additionalProperties':False})

_repair_properties={**MAYA_OPERATIONS['rigging.test_skin_poses'].input_schema['properties'],
    'vertex_indices':{'type':['array','null'],'maxItems':2048,'uniqueItems':True,'items':{'type':'integer','minimum':0}},
    'max_influences':{'type':'integer','minimum':1,'maximum':16}}
_repair_defaults={'vertex_indices':None,'max_influences':8,'max_edge_stretch':3.0,'max_collapsed_fraction':.02,'min_movement':.0001}
def _ring_operation(apply):
    name = 'apply_ring_weights' if apply else 'preview_ring_weights'
    required = ('mesh_name', 'center_joints', 'inner_ring', 'main_joint')
    props = {
        'mesh_name': {'type':'string','minLength':1},
        'center_joints': {'type':'object','minProperties':3,'propertyNames':{'pattern':'^(0|[1-9][0-9]*)$'},
                          'additionalProperties':{'type':'string','minLength':1}},
        'inner_ring': {'type':'array','minItems':3,'uniqueItems':True,'items':{'type':'integer','minimum':0}},
        'main_joint': {'type':'string','minLength':1},
        'outer_steps': {'type':['integer','null'],'minimum':1,'maximum':64},
        'steps': {'type':'integer','minimum':1,'maximum':64}}
    if apply:
        required += ('expected_context_fingerprint',)
        props['expected_context_fingerprint'] = {'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='rigging.'+name,label='Maya '+name.replace('_',' ').title(),
        function='maya_tools.Rigging.skin_repair.'+name,required=required,optional={'steps':2,'outer_steps':None},
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.ring_weight_request',
                          'target_parameter':'mesh_name','existing_target':True} if apply else {},
        inspection={'operation':'rigging.preview_ring_weights',
                    'params':{k:k for k in props if k!='expected_context_fingerprint'},
                    'assertions':{'matches':{'equals':True}}} if apply else {},
        preview={'operation':'rigging.preview_ring_weights','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':['mesh_name', 'center_joints', 'inner_ring', 'main_joint', 'steps', 'outer_steps']} if apply else {},
        context_read_safe=not apply, mutates_project=apply,input_schema={'type':'object','required':list(required),
            'properties':props,'additionalProperties':False},
        description=('Apply only with matching preview context_fingerprint as expected_context_fingerprint. ' if apply else
                     'Read-only preview returning context_fingerprint. ')+
                    'Replace skin weights on concentric eyelid or lip quad loops with linear falloff. steps controls inward depth and defaults outward depth unless outer_steps is supplied. Supply center vertex IDs mapped to joint names, adjacent inner ring IDs and main joint.')

for _apply_ring in (False, True):
    _ring_op = _ring_operation(_apply_ring)
    MAYA_OPERATIONS[_ring_op.key] = _ring_op


def _live_delta_operation(apply,inspect=False):
    name='inspect_live_deltas' if inspect else 'apply_live_deltas' if apply else 'preview_live_deltas'
    props={'sources':{'type':'object','minProperties':1,'maxProperties':64,
                      'additionalProperties':{'type':'number','minimum':-1,'maximum':1,'not':{'const':0}}},
           'destination':{'type':'string','minLength':1}}
    if apply:
        props['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    required=tuple(props)
    if not inspect:
        props['mix_guard']={'type':'object','required':['mix','output','inputs'],'additionalProperties':False,
            'properties':{'mix':{'type':'string','minLength':1},'output':{'type':'string','minLength':1},
                          'inputs':{'type':'array','items':{'type':'string'},'minItems':2,'maxItems':65,'uniqueItems':True}}}
    return DccOperation(key='rigging.'+name,label='Maya '+name.replace('_',' ').title(),
        function='maya_tools.Rigging.live_sculpt_deltas.'+name,required=required,
        inspection={'operation':'rigging.inspect_live_deltas','params':{'sources':'sources','destination':'destination'},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'rigging.preview_live_deltas','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':['sources','destination','mix_guard']} if apply else {},
        context_read_safe=not apply,mutates_project=apply,
        input_schema={'type':'object','required':list(required),'properties':props,'additionalProperties':False},
        description='Read actual live sculpt source connections, signed weights, rest connections and envelope. Does not sample deformation.' if inspect else ('Create one undoable blendShape with embedded rest targets after matching preview. ' if apply else
                     'Read-only topology and sculpt preview returning context_fingerprint. ')+
                    'Live sculpt propagation or corrective compensation on independent history-free mesh transforms. '
                    'Map source names to signed nonzero weights from -1 to 1. Destination receives changes relative to setup in local space.')


MAYA_OPERATIONS['rigging.inspect_additive_mix'] = DccOperation(
    key='rigging.inspect_additive_mix', label='Maya Inspect Additive Sculpt Mix',
    function='maya_tools.Rigging.live_sculpt_deltas.inspect_additive_mix',
    required=('mix','output','inputs'), context_read_safe=True, mutates_project=False,
    input_schema={'type':'object','required':['mix','output','inputs'],'additionalProperties':False,
                  'properties':{'mix':{'type':'string','minLength':1},'output':{'type':'string','minLength':1},
                                'inputs':{'type':'array','minItems':2,'maxItems':65,'uniqueItems':True,
                                          'items':{'type':'string','minLength':1}}}},
    description='Inspect a direct local blendShape mix and require the exact full-strength live primary and corrective inputs, with no in-betweens or painted masks.')

MAYA_OPERATIONS['rigging.inspect_live_deltas']=_live_delta_operation(False,inspect=True)
for _apply_delta in (False,True):
    _delta_op=_live_delta_operation(_apply_delta)
    MAYA_OPERATIONS[_delta_op.key]=_delta_op


def _rigid_proxy_operation(name):
    apply = name == "bind_rigid_proxy_frames"
    inspect = name == "inspect_rigid_proxy_frames"
    props = {
        "proxy_mesh": {"type": "string", "minLength": 1},
        "bindings": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
            "type": "object", "required": ["target", "vertex_ids"], "additionalProperties": False,
            "properties": {"target": {"type": "string", "minLength": 1},
                           "vertex_ids": {"type": "array", "minItems": 3, "maxItems": 3,
                                          "uniqueItems": True, "items": {"type": "integer", "minimum": 0}}}}},
        "prefix": {"type": "string", "pattern": "^[A-Za-z][A-Za-z0-9_]{0,39}$"},
        "maintain_offset": {"type": "boolean"},
    }
    identity = list(props)
    required = tuple(key for key in props if key != "maintain_offset")
    if apply:
        props["expected_context_fingerprint"] = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
        required += ("expected_context_fingerprint",)
    elif inspect:
        props, required = {"audit": {"type": "object"}}, ("audit",)
    return DccOperation(
        key="rigging." + name, label="Maya " + name.replace("_", " ").title(),
        function="maya_tools.Rigging.rigid_proxy_frames." + name,
        required=required, optional={} if inspect else {"maintain_offset": True},
        input_schema={"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
        mutates_project=apply, context_read_safe=not inspect and not apply,
        literal_planning={"parser": "tech_connector.services.dcc_literal_request_service.rigid_proxy_frame_request",
                          "target_parameter": "proxy_mesh", "existing_target": True,
                          "steps": [
                              {"step_id": "inspect_shells", "action": "inspect",
                               "objective": "Resolve the evaluated proxy, each shell triangle, and the exact destination transforms",
                               "depends_on": [], "success_condition": "Capture cloth history, noncollinear connected triangles and writable targets"},
                              {"step_id": "bind_motion", "action": "execute",
                               "objective": "Drive each rigid destination with a native frame and preserve its original world offset",
                               "depends_on": ["inspect_shells"], "success_condition": "Initial world matrices match and authored local channels are not edited"},
                              {"step_id": "verify_graph", "action": "validate",
                               "objective": "Read back the destination connections and verify the actual driver frames",
                               "depends_on": ["bind_motion"], "success_condition": "Exact destinations have orthonormal frames and no expression nodes"},
                          ],
                          "assumptions": ["The proxy uses fixed topology and destinations have undriven local transform channels.",
                                          "The graph inspector checks the current frame, not motion across the timeline."],
                          } if apply else {},
        preview={"operation": "rigging.preview_rigid_proxy_frames", "require_plan_binding": True,
                 "prepare_in_plan": True, "result_path": "result.context_fingerprint",
                 "identity_parameters": identity} if apply else {},
        inspection={"operation": "rigging.inspect_rigid_proxy_frames", "result_params": {"audit": "result.audit"},
                    "assertions": {"ok": {"equals": True}}} if apply else {},
        description={
            "preview_rigid_proxy_frames": "Read shell connectivity, triangles, exact target transforms, and cloth history. Bind to a snapshot without editing.",
            "bind_rigid_proxy_frames": "Drive arbitrary local rigid payloads from a live deforming polygon proxy using three vertices on each shell. Preserve reviewed world offsets and authored channels. Use only native dependency graph nodes, no expressions or IK. A matching preview is required.",
            "inspect_rigid_proxy_frames": "Independently read target identity, graph connections, and orthonormal driver frames from the applied audit. Does not sample motion.",
        }[name],
    )


for _proxy_name in ("preview_rigid_proxy_frames", "bind_rigid_proxy_frames", "inspect_rigid_proxy_frames"):
    _proxy_op = _rigid_proxy_operation(_proxy_name)
    MAYA_OPERATIONS[_proxy_op.key] = _proxy_op


def _parent_switch_operation(mode):
    name={"preview":"preview_parent_constraint_switch","wire":"wire_parent_constraint_switch",
          "inspect":"inspect_parent_constraint_switch"}[mode]
    write=mode=="wire"
    props={
        "switch":{"type":"string","minLength":3},
        "bindings":{"type":"array","minItems":1,"maxItems":12,"items":{
            "type":"object","required":["constraint","fk","ik"],"additionalProperties":False,
            "properties":{key:{"type":"string","minLength":1} for key in ("constraint","fk","ik")}}},
        "helper":{"type":"string","pattern":"^[A-Za-z][A-Za-z0-9_]{0,39}$"},
        "direct_target":{"type":"string","enum":["fk","ik"]},
    }
    identity=list(props)
    if write:
        props["expected_context_fingerprint"]={"type":"string","pattern":"^[0-9a-f]{64}$"}
    if mode=="inspect":
        props={"audit":{"type":"object"}}
    required=tuple(props)
    return DccOperation(
        key="rigging."+name,label="Maya "+name.replace("_"," ").title(),
        function="maya_tools.Rigging.constraint_switch."+name,required=required,
        input_schema={"type":"object","required":list(required),"properties":props,"additionalProperties":False},
        mutates_project=write,context_read_safe=mode=="preview",
        literal_planning={"parser":"tech_connector.services.dcc_literal_request_service.parent_constraint_switch_request",
                          "target_parameter":"switch","existing_target":True} if write else {},
        preview={"operation":"rigging.preview_parent_constraint_switch","prepare_in_plan":True,"require_plan_binding":True,
                 "identity_parameters":identity,"result_path":"result.context_fingerprint"} if write else {},
        inspection={"operation":"rigging.inspect_parent_constraint_switch","result_params":{"audit":"result.audit"},
                    "assertions":{"ok":{"equals":True}}} if write else {},
        description={
            "preview":"Read the exact local parent constraints and weight plugs by native DAG target identity, including sparse logical indices. Refuse existing drivers or locks. No edit.",
            "wire":"Wire the existing normalized control directly to the requested FK or IK targets, and drive the other targets with the complementary weight through one native reverse node. Do not replace existing inputs or change unrelated constraints. Requires an exact preview.",
            "inspect":"Read actual FK and IK connections and current weights for every reviewed constraint. Does not sample animation.",
        }[mode],
    )


for _parent_switch_mode in ("preview","wire","inspect"):
    _parent_switch_op=_parent_switch_operation(_parent_switch_mode)
    MAYA_OPERATIONS[_parent_switch_op.key]=_parent_switch_op


MAYA_OPERATIONS['rigging.preview_skin_repair']=DccOperation(
    key='rigging.preview_skin_repair',label='Maya Preview Pose Weight Repair',
    function='maya_tools.Rigging.skin_repair.preview_skin_repair',required=('mesh_name','poses'),optional=_repair_defaults,
    mutates_project=True,input_schema={'type':'object','required':['mesh_name','poses'],'properties':_repair_properties,'additionalProperties':False},
    description='Test real poses, localize distorted vertices, evaluate four bounded topology weight candidates, then restore exact original weights and rig pose. Preserves locks; refuses geometric regressions or frozen movement. Returns candidate and context fingerprint, not a saved edit. Temporary mutation requires approval. No anatomical/artist-quality guarantee.')
MAYA_OPERATIONS['rigging.repair_skin_from_poses']=DccOperation(
    key='rigging.repair_skin_from_poses',label='Maya Apply Pose Weight Repair',
    preview={'operation':'rigging.preview_skin_repair', 'fingerprint_parameter':'expected_context_fingerprint',
             'result_path':'result.context_fingerprint'},
    function='maya_tools.Rigging.skin_repair.repair_skin_from_poses',required=('mesh_name','poses','expected_context_fingerprint'),
    optional={**_repair_defaults,'require_all_poses_pass':True},mutates_project=True,
    input_schema={'type':'object','required':['mesh_name','poses','expected_context_fingerprint'],
        'properties':{**_repair_properties,'expected_context_fingerprint':{'type':'string','minLength':1},'require_all_poses_pass':{'type':'boolean'}},'additionalProperties':False},
    description='Apply a fresh reviewed pose-repair candidate as one native undo step, independently reread weights and rerun all poses. Only local scoped weights change; locks and other vertices remain exact. Rejects stale context and nonimproving candidates. By default every pose must pass. Rollback on validation failure.')

_transfer_properties={'source_meshes':{'type':'array','minItems':1,'maxItems':8,'uniqueItems':True,'items':{'type':'string','minLength':1}},
    'target_mesh':{'type':'string','minLength':1},'max_influences':{'type':'integer','minimum':1,'maximum':16}}
MAYA_OPERATIONS['rigging.preview_skin_transfer']=DccOperation(
    key='rigging.preview_skin_transfer',label='Maya Preview Skin Weight Transfer',
    function='maya_tools.Rigging.skinning_utils.preview_skin_transfer',required=('source_meshes','target_mesh'),optional={'max_influences':16},
    context_read_safe=True,
    input_schema={'type':'object','required':['source_meshes','target_mesh'],'properties':_transfer_properties,'additionalProperties':False},
    description='Read exact skinned sources and an unskinned target before native closest-point weight transfer. Stream source weight inspection and return a context fingerprint. Reject ambiguous, instanced, already-skinned targets or invalid sources. Does not edit, bind or change selection.')
MAYA_OPERATIONS['rigging.transfer_skin_weights']=DccOperation(
    key='rigging.transfer_skin_weights',label='Maya Transfer Skin Weights',
    preview={'operation':'rigging.preview_skin_transfer', 'fingerprint_parameter':'expected_context_fingerprint',
             'result_path':'result.context_fingerprint'},
    function='maya_tools.Rigging.skinning_utils.transfer_skin_weights_verified',required=('source_meshes','target_mesh','expected_context_fingerprint'),optional={'max_influences':16},mutates_project=True,
    input_schema={'type':'object','required':['source_meshes','target_mesh','expected_context_fingerprint'],
        'properties':{**_transfer_properties,'expected_context_fingerprint':{'type':'string','minLength':1}},'additionalProperties':False},
    inspection={'operation':'rigging.inspect_skin','params':{'mesh_name':'target_mesh','max_influences':'max_influences'},'assertions':{'ok':{'equals':True}}},
    description='Apply the existing native Maya skin transfer to a fresh reviewed unskinned target. Preserve source weights, influence locks, target transforms and selection; independent readback, one native undo step and verified rollback on failure. Source/target fingerprints must match the preview.')

def _camera_transfer_operation(mode):
    apply = mode=='apply'
    fields={n:{'type':'string','minLength':1} for n in ('subject','camera','guard','parent')}
    fields.update(start={'type':'integer'},end={'type':'integer'})
    identity=list(fields)
    if apply:
        fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='animation.'+mode+'_camera_transfer',label='Maya '+mode.title()+' Camera Motion Transfer',
        function='maya_tools.camera_motion_transfer.'+mode+'_transfer',required=tuple(fields),optional={},
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        context_read_safe=not apply,mutates_project=apply,
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.camera_transfer_request',
                          'target_parameter':'subject','existing_target':True} if apply else {},
        inspection={'operation':'animation.inspect_camera_transfer','params':{k:k for k in identity},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'animation.preview_camera_transfer','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        description=mode.title()+' rigid mesh motion transfer onto a selected animated camera at integer frames.')


for _mode in ('preview','inspect','apply'):
    _camera_op = _camera_transfer_operation(_mode)
    MAYA_OPERATIONS[_camera_op.key] = _camera_op


def _neutral_chain_operation(mode):
    name = mode+'_neutral_chains'
    apply = mode=='apply'
    fields={'joints':{'type':'array','minItems':2,'maxItems':64,'uniqueItems':True,
                      'items':{'type':'string','pattern':'^[A-Za-z_][A-Za-z_0-9]*$'}}}
    if apply:
        fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='rigging.'+name,label='Maya '+name.replace('_',' ').title(),
        function='maya_tools.Rigging.neutral_chains.'+name,required=tuple(fields),optional={},
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        context_read_safe=not apply,mutates_project=apply,
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.neutral_chain_request',
                          'target_parameter':'joints','existing_target':True} if apply else {},
        inspection={'operation':'rigging.inspect_neutral_chains','params':{'joints':'joints'},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'rigging.preview_neutral_chains','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':['joints']} if apply else {},
        description=mode.title()+' independent IK_ and FK_ joint chains from selected direct path, preserving world axes with neutral rotations.')


for _mode in ('preview','inspect','apply'):
    _chain_op = _neutral_chain_operation(_mode)
    MAYA_OPERATIONS[_chain_op.key] = _chain_op


def _skin_rows_operation(apply, indexed=False):
    name = 'apply_weight_rows' if apply else 'preview_weight_rows'
    fields = {
        'mesh_name':{'type':'string','minLength':1},
        'influences':{'type':'array','minItems':1,'uniqueItems':True,'items':{'type':'string','minLength':1}},
        'rows':{'type':'array','minItems':1,'items':{'type':'object','additionalProperties':False,
            'required':['vertex','weights'],'properties':{'vertex':{'type':'integer','minimum':0},
            'weights':{'type':'array','minItems':1,'items':{'type':'number','minimum':0,'maximum':1}}}}},
    }
    if indexed:
        name = 'apply_index_transfer' if apply else 'preview_index_transfer'
        fields = {n:{'type':'string','minLength':1} for n in ('source_mesh','target_mesh')}
    identity = list(fields)
    if apply:
        fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='rigging.'+name, label='Maya '+name.replace('_',' ').title(),
        function='maya_tools.Rigging.skin_transfer.'+name,required=tuple(fields),optional={},
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        context_read_safe=not apply,mutates_project=apply,
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.'+('index_transfer_request' if indexed else 'skin_row_request'),
                          'target_parameter':'target_mesh' if indexed else 'mesh_name','existing_target':True} if apply else {},
        inspection={'operation':'rigging.preview_index_transfer' if indexed else 'rigging.preview_weight_rows','params':{k:k for k in identity},
                    'assertions':{'matches':{'equals':True}}} if apply else {},
        preview={'operation':'rigging.preview_index_transfer' if indexed else 'rigging.preview_weight_rows','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        description=('Apply' if apply else 'Compare') + (' skin weights by vertex ID between identical topologies, matching joint identity and zeroing extra columns.' if indexed else ' normalized skin rows by vertex ID and explicit joint column order on an existing Maya mesh.'))


for _write_rows in (False, True):
    _indexed_op = _skin_rows_operation(_write_rows, True)
    MAYA_OPERATIONS[_indexed_op.key] = _indexed_op
    _rows_op = _skin_rows_operation(_write_rows)
    MAYA_OPERATIONS[_rows_op.key] = _rows_op


_selected_transfer_properties={
    'source_mesh':{'type':'string','minLength':1}, 'target_mesh':{'type':'string','minLength':1},
    'vertex_indices':{'type':['array','null'],'minItems':1,'maxItems':2048,'uniqueItems':True,
                      'items':{'type':'integer','minimum':0}},
    'max_influences':{'type':'integer','minimum':1,'maximum':16},
    'max_distance_cm':{'type':'number','exclusiveMinimum':0}}
_selected_transfer_defaults={'vertex_indices':None,'max_influences':16,'max_distance_cm':10.0}
MAYA_OPERATIONS['rigging.preview_selected_skin_transfer']=DccOperation(
    key='rigging.preview_selected_skin_transfer',label='Maya Preview Selected Skin Weight Transfer',
    function='maya_tools.Rigging.skin_transfer.preview_selected_skin_transfer',required=('source_mesh','target_mesh'),
    optional=_selected_transfer_defaults,context_read_safe=True,
    input_schema={'type':'object','required':['source_mesh','target_mesh'],'properties':_selected_transfer_properties,'additionalProperties':False},
    description='Read-only closest-surface preview from one skinned source onto an already-skinned target. vertex_indices=null uses only the exact currently selected target vertices. Barycentric interpolation in physical world space supports different topology and nonuniform transforms. Preserves unselected weights and locks; refuses missing influences, excessive distance or conflicting locks. Returns context_fingerprint; no bind, scene nodes or weight edits.')
MAYA_OPERATIONS['rigging.transfer_selected_skin_weights']=DccOperation(
    key='rigging.transfer_selected_skin_weights',label='Maya Transfer Only Selected Skin Weights',
    function='maya_tools.Rigging.skin_transfer.transfer_selected_skin_weights',
    required=('source_mesh','target_mesh','expected_context_fingerprint'), optional=_selected_transfer_defaults,mutates_project=True,
    input_schema={'type':'object','required':['source_mesh','target_mesh','expected_context_fingerprint'],
        'properties':{**_selected_transfer_properties,'expected_context_fingerprint':{'type':'string','minLength':1}},'additionalProperties':False},
    literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.selected_skin_transfer_request',
                      'target_parameter':'target_mesh','context_target_parameters':['source_mesh','target_mesh'],
                      'existing_target':True,
                      'steps':[
                          {'step_id':'resolve','action':'query','objective':'Resolve both existing skins and preview only the selected target vertices',
                           'depends_on':[],'success_condition':'Bind exact source, target, vertex IDs and influence locks to a current read.'},
                          {'step_id':'transfer','action':'execute','objective':'Transfer the previewed source weights to just the selected target vertices',
                           'depends_on':['resolve'],'success_condition':'One undoable scoped write, no rebind or influence changes.'},
                          {'step_id':'verify','action':'query','objective':'Re-read copied rows and confirm all preserved state',
                           'depends_on':['transfer'],'success_condition':'Prove the selected rows and preserved source, unselected rows, rig, locks, selection and time.'}]},
    preview={'operation':'rigging.preview_selected_skin_transfer','require_plan_binding':True,'prepare_in_plan':True,
             'result_path':'result.context_fingerprint','identity_parameters':list(_selected_transfer_properties)},
    inspection={'operation':'rigging.inspect_selected_skin_transfer',
                'params':{'source_mesh':'source_mesh','target_mesh':'target_mesh'},'result_params':{'audit':'result.audit'},
                'assertions':{name:{'equals':True} for name in ('selected_rows_match','unselected_rows_preserved',
                    'source_preserved','rig_and_locks_preserved','selection_and_frame_preserved')}},
    description='Apply the matching selected-skin preview as one native undoable bulk edit. Uses existing skinClusters and exact shared influence identities. Audits copied rows, exact unselected/source weight preservation, rig/locks/selection/frame; rolls back a failed audit. Requires the preview context_fingerprint and unchanged parameters. No automatic unlocking, pruning, rebinding or influence addition.')
MAYA_OPERATIONS['rigging.inspect_selected_skin_transfer']=DccOperation(
    key='rigging.inspect_selected_skin_transfer',label='Maya Read Back Selected Skin Weight Transfer',
    function='maya_tools.Rigging.skin_transfer.inspect_selected_skin_transfer',
    required=('source_mesh','target_mesh','audit'),context_read_safe=True,
    input_schema={'type':'object','required':['source_mesh','target_mesh','audit'],
        'properties':{**{name:_selected_transfer_properties[name] for name in ('source_mesh','target_mesh')},
                      'audit':{'type':'object'}},'additionalProperties':False},
    description='Re-read selected and untouched native rows, source, rig, influence locks, selection and frame against the completed write audit. Does not change the scene.')


_corrective_library_properties = {
    'library_node':{'type':'string','minLength':1},
    'library_attribute':{'type':'string','pattern':'^[A-Za-z_]\\w*$'},
    'contract_attribute':{'type':'string','pattern':'^[A-Za-z_]\\w*$'}}
MAYA_OPERATIONS['geometry.inspect_uv_border_edges'] = DccOperation(
    key='geometry.inspect_uv_border_edges', label='Maya Inspect UV Border Edges',
    function='maya_tools.uv_border.inspect_uv_border_edges', required=('mesh_name',),
    optional={'edge_ids':None,'uv_set':''}, context_read_safe=True,
    input_schema={'type':'object','required':['mesh_name'],'additionalProperties':False,
        'properties':{'mesh_name':{'type':'string','minLength':1},
                      'edge_ids':{'type':['array','null'],'maxItems':8192,'items':{'type':'integer','minimum':0}},
                      'uv_set':{'type':'string','default':''}}},
    description='Inspect OpenMaya UV border edges on a mesh, distinguishing UV seams, open edges, continuous edges, unmapped boundaries and nonmanifold edges.')
MAYA_OPERATIONS['geometry.inspect_pipe_radius'] = DccOperation(
    key='geometry.inspect_pipe_radius', label='Maya Inspect Pipe Construction Radius',
    function='maya_tools.construction_history.inspect_pipe_radius', required=('object_name',),
    optional={'marker_attr':'','radius':None}, context_read_safe=True,
    description='Read the single upstream polyPipe on a mesh regardless of history node name. Match optional marker_attr and requested radius.')
MAYA_OPERATIONS['geometry.set_pipe_radius'] = DccOperation(
    key='geometry.set_pipe_radius', label='Maya Set Pipe Construction Radius',
    function='maya_tools.construction_history.set_pipe_radius',
    required=('object_name','radius','expected_context_fingerprint'), optional={'marker_attr':''},
    mutates_project=True,
    input_schema={'type':'object','required':['object_name','radius','expected_context_fingerprint'],
        'properties':{'object_name':{'type':'string','minLength':1},'radius':{'type':'number','exclusiveMinimum':0},
                      'marker_attr':{'type':'string','default':''},'expected_context_fingerprint':{'type':'string','minLength':1}},
        'additionalProperties':False},
    preview={'operation':'geometry.inspect_pipe_radius','require_plan_binding':True,'prepare_in_plan':True,
             'result_path':'result.context_fingerprint','identity_parameters':['object_name','marker_attr']},
    literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.pipe_radius_request',
                      'target_parameter':'object_name','existing_target':True},
    inspection={'operation':'geometry.inspect_pipe_radius',
                'params':{'object_name':'object_name','radius':'radius','marker_attr':'marker_attr'},
                'assertions':{'matches':{'equals':True}}},
    description='Set a mesh construction pipe radius through the resolved polyPipe node. Requires a fresh inspection; preserves target identity.')
MAYA_OPERATIONS['rigging.inspect_blendshape_target_weights'] = DccOperation(
    key='rigging.inspect_blendshape_target_weights',label='Maya Inspect BlendShape Target Vertex Weights',
    function='maya_tools.Rigging.blendshape_inspection.inspect_target_weights',required=('blendshape',),
    optional={'geometry_index':0,'target_index':0,'include_dense':False,'max_vertices':100000},context_read_safe=True,
    input_schema={'type':'object','required':['blendshape'],'properties':{
        'blendshape':{'type':'string','minLength':1},'geometry_index':{'type':'integer','minimum':0},
        'target_index':{'type':'integer','minimum':0},'include_dense':{'type':'boolean'},
        'max_vertices':{'type':'integer','minimum':1,'maximum':100000}},'additionalProperties':False},
    description='Use native OpenMaya to read per-vertex blendShape targetWeights at exact logical geometry/target indices. Returns actual stored vertex indices/values and the attribute default for missing vertices; include_dense=true expands to the full mesh vertex count. Does not materialize unset elements, prime weights with getAttr/setAttr, confuse physical positions with logical vertex ids, or edit the scene. Polygon meshes up to 100,000 vertices. Not deformer weight aliases or skin influences.')
_corrective_library_defaults = {'library_attribute':'poseLibrary','contract_attribute':'buildContract'}
MAYA_OPERATIONS['rigging.preview_corrective_library'] = DccOperation(
    key='rigging.preview_corrective_library',label='Maya Preview Corrective Library',
    function='maya_tools.Rigging.corrective_library.preview_corrective_library',required=('library_node',),
    optional=_corrective_library_defaults,context_read_safe=True,
    input_schema={'type':'object','required':['library_node'],'properties':_corrective_library_properties,'additionalProperties':False},
    description='Read one exact corrective library network node. Its JSON poseLibrary declares mesh, skin and posed sculpts with id/drivers/neutral_drivers; buildContract declares output metadata. Returns active/disabled pose ids, real drivers, exact generated-node replacement scope and context_fingerprint without posing. Supports at most 32 poses, 24 scalar drivers and one million sculpt vertices; editable unreferenced rig, unlocked/unconnected drivers only.')
MAYA_OPERATIONS['rigging.build_corrective_library'] = DccOperation(
    key='rigging.build_corrective_library',label='Maya Build Data-Driven Corrective Library',
    function='maya_tools.Rigging.corrective_library.build_corrective_library',
    required=('library_node','expected_context_fingerprint'),
    optional={**_corrective_library_defaults,'pose_change':None,'position_tolerance_cm':.0001},mutates_project=True,
    input_schema={'type':'object','required':['library_node','expected_context_fingerprint'],'properties':{
        **_corrective_library_properties,'expected_context_fingerprint':{'type':'string','minLength':1},
        'pose_change':{'type':['object','null'],'required':['id','enabled'],'properties':{
            'id':{'type':'string','minLength':1},'enabled':{'type':'boolean'}},'additionalProperties':False},
        'position_tolerance_cm':{'type':'number','exclusiveMinimum':0,'x-controller-default':True}},'additionalProperties':False},
    preview={'operation':'rigging.preview_corrective_library','fingerprint_parameter':'expected_context_fingerprint',
        'prepare_in_plan':True,
        'result_path':'result.context_fingerprint','predecessor_operations':['rigging.build_corrective_library'],
        'predecessor_result_path':'result.next_context_fingerprint',
        'identity_parameters':['library_node','library_attribute','contract_attribute']},
    inspection={'operation':'rigging.inspect_corrective_library','params':{
        'library_node':'library_node','library_attribute':'library_attribute','contract_attribute':'contract_attribute'},
        'per_stage':True,
        'assertions':{'ok':{'equals':True}}},
    invocation_contract={
        'common':'One build stage. Derives neutral-space targets from authored posed sculpts with native invertShape, builds a blendShape before skin and linear multi-driver SDKs, validates neutral/full sculpt positions and protected mesh/skin/sculpts, restores context, and returns the next revision. No scene save or artistic-quality claim.',
        'variants':[
            {'when':{'properties':{'pose_change':{'type':'null'}}},
             'effect':'Rebuilds the currently active pose set. Does not disable or restore a pose.'},
            {'when':{'properties':{'pose_change':{'type':'object','required':['enabled'],'properties':{'enabled':{'const':False}}}}},
             'effect':'Disables pose_change.id and rebuilds the remaining active poses. Does not build the original complete set or restore a disabled pose.'},
            {'when':{'properties':{'pose_change':{'type':'object','required':['enabled'],'properties':{'enabled':{'const':True}}}}},
             'effect':'Restores the previously disabled pose_change.id and rebuilds. Does not disable a pose.'}]},
    description='One native stage per call. To build, remove one pose and restore it, call three times in order: pose_change=null, pose_change={id:an_actual_pose_id,enabled:false}, then pose_change={id:the_same_id,enabled:true}. Omitting pose_change only rebuilds the current set; it does not demonstrate removal or restoration. Uses native invertShape neutral-space sculpts, blendShape before skin and editable multi-driver linear SDKs. Validates neutral/full sculpt positions, protected skin/rig/sculpt data and restored context on each call. UUID/message ownership, stale-preview rejection, rollback and one native undo/redo. Returns next_context_fingerprint for the same library. No save, RBF or artistic-quality claim.')
MAYA_OPERATIONS['rigging.inspect_corrective_library'] = DccOperation(
    key='rigging.inspect_corrective_library',label='Maya Inspect Corrective Library',
    function='maya_tools.Rigging.corrective_library.inspect_corrective_library',required=('library_node',),
    optional=_corrective_library_defaults,context_read_safe=True,
    input_schema={'type':'object','required':['library_node'],'properties':_corrective_library_properties,'additionalProperties':False},
    description='Independently read current corrective manifest ownership, native deformer history, active/disabled poses and actual driven weights. Returns context_fingerprint. Does not pose the rig; sampled deformation validation is performed by the guarded builder and separate pose tests.')


def _available_figure_shapes() -> tuple[str, ...]:
    """Only advertise additional shapes if the optional tools supply them."""
    try:
        from blender_tools.figure_profiles import FIGURE_SHAPES
    except ModuleNotFoundError as exc:
        if exc.name not in ("blender_tools", "blender_tools.figure_profiles"):
            raise
        return ()
    return tuple(FIGURE_SHAPES)


def _blender_asset_schema():
    """Describe editable pieces in full dimensions, with named, reusable shaders."""
    try:
        from blender_tools.asset_profiles import PROFILE_SHAPES
    except ModuleNotFoundError as exc:
        if exc.name not in ("blender_tools", "blender_tools.asset_profiles"):
            raise
        PROFILE_SHAPES = ()  # Older installations still support the core primitives.
    figure_shapes = _available_figure_shapes()
    name = {"type": "string", "pattern": r"^[A-Za-z](?:[A-Za-z0-9 _-]{0,26}[A-Za-z0-9_-])?$"}
    unit = {"type": "number", "minimum": 0, "maximum": 1}

    def vector(low, high):
        return {"type": "array", "minItems": 3, "maxItems": 3,
                "items": {"type": "number", "minimum": low, "maximum": high}}

    def records(limit, required, fields):
        return {"type": "array", "minItems": 1, "maxItems": limit,
                "items": {"type": "object", "required": required, "properties": fields,
                          "additionalProperties": False}}

    materials = records(64, ["name", "color", "metallic", "roughness"], {
        "name": name, "color": vector(0, 1), "metallic": unit, "roughness": unit,
        "bump": {"type": "number", "minimum": 0.00001, "maximum": 1},
        "emission": {"type": "number", "minimum": 0.00001, "maximum": 1000},
    })
    parts = records(128, ["name", "shape", "material", "size", "location"], {
        "name": name, "shape": {"type": "string", "enum": ["box", "cylinder", "sphere", "cone", "torus", *PROFILE_SHAPES, *figure_shapes]},
        "material": name, "size": vector(0.00001, 10000), "location": vector(-10000, 10000),
        "rotation": vector(-360, 360), "bevel": {"type": "number", "minimum": 0.00001},
        "count": {"type": "integer", "minimum": 2, "maximum": 64}, "step": vector(-10000, 10000),
    })
    parts["items"]["dependentRequired"] = {"step": ["count"], "count": ["step"]}
    return {"type": "object", "required": ["name", "materials", "parts"], "additionalProperties": False,
            "properties": {"name": name, "materials": materials, "parts": parts},
            "x-id-references": {"materials.*.name": ["parts.*.material"], "parts.*.name": []}}


BLENDER_OPERATIONS: dict[str, DccOperation] = {
    'rigging.preview_shape_key_propagation': DccOperation(
        key='rigging.preview_shape_key_propagation',label='Blender Preview Selected Shape-Key Repair',
        function='blender_tools.Rigging.shape_key_repair.preview_shape_key_propagation',required=('object_name',),
        optional={'sample_values':None},context_read_safe=True,
        input_schema={'type':'object','required':['object_name'],'properties':{'object_name':{'type':'string','minLength':1},
            'sample_values':{'type':['array','null'],'minItems':1,'maxItems':5,'items':{'type':'number','minimum':0,'maximum':1}}},
            'additionalProperties':False},
        description='Read exact selected mesh indices and editable relative keys for a Basis-coordinate propagation. Returns context_fingerprint; does not pose, edit, save or change selection. Scope: one local single-user mesh in Object mode, 2-32 keys, at most 100,000 vertices/one million key points and 2,048 selected vertices. Refuses locked target keys and driven/NLA values.'),
    'rigging.propagate_shape_key_basis': DccOperation(
        key='rigging.propagate_shape_key_basis',label='Blender Repair Selected Points in Existing Shape Keys',
        function='blender_tools.Rigging.shape_key_repair.propagate_shape_key_basis',required=('object_name','expected_context_fingerprint'),
        optional={'sample_values':None,'tolerance':.0001},mutates_project=True,
        input_schema={'type':'object','required':['object_name','expected_context_fingerprint'],'properties':{
            'object_name':{'type':'string','minLength':1},'expected_context_fingerprint':{'type':'string','minLength':1},
            'sample_values':{'type':['array','null'],'minItems':1,'maxItems':5,'items':{'type':'number','minimum':0,'maximum':1}},
            'tolerance':{'type':'number','exclusiveMinimum':0,'maximum':.01}},'additionalProperties':False},
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.selected_shape_basis_request',
            'target_parameter':'object_name','context_target_parameters':['object_name'],'existing_target':True,
            'steps':[
                {'step_id':'resolve','action':'query','objective':'Confirm the selected vertices, Basis and existing shape keys',
                 'depends_on':[],'success_condition':'Read exact identities, component indices and requested sample values without edits.'},
                {'step_id':'repair','action':'execute','objective':'Copy Basis coordinates only to the selected points in existing keys',
                 'depends_on':['resolve'],'success_condition':'No new keys or changes to facial coordinates, skin, animation or topology.'},
                {'step_id':'sample','action':'execute','objective':'Independently sample actual deformation and restore the previous pose values',
                 'depends_on':['repair'],'success_condition':'Selected geometry stays stable at every requested value and everything outside the selection still deforms the same.'}]},
        preview={'operation':'rigging.preview_shape_key_propagation','fingerprint_parameter':'expected_context_fingerprint',
            'require_plan_binding':True,'prepare_in_plan':True,'result_path':'result.context_fingerprint',
            'identity_parameters':['object_name','sample_values']},
        inspection={'operation':'rigging.inspect_shape_key_propagation','result_params':{'audit':'result.audit'},'assertions':{'ok':{'equals':True}}},
        invocation_contract={'planning_defaults':['tolerance'],
            'literal_number_lists':{'sample_values':['sample_values','blend values','deformation at values']},
            'argument_effects':{'sample_values':{'meaning':'Exact shape-key blend values at which actual evaluated geometry is tested, including selected-point stability and unchanged unselected deformation.', 'null_value':[0,.5,1]}},
            'common':'Copies the actual reference/Basis coordinates only at selected mesh indices across all existing non-reference relative keys. Evaluates actual geometry at exactly the effective sample_values, checks stable selected points and exact unchanged unselected deformation, restores values/mutes and verifies raw coordinates, rig, weights, animation and context. Returns a bounded undo checkpoint and audit; rolls back on failure. No file save or operators.'},
        description='Repair late-added geometry (for example a shrinking tail) inside existing relative mesh shape keys by propagating Basis coordinates only to the currently selected vertices. Keeps the existing facial deformation outside that selection, reference key, rig/weights, Actions, topology, selection and time. Performs real pose/deformation checks at sample_values (default [0,0.5,1], must include zero), not merely setter readback. Requires the exact preview fingerprint; bounded native undo/redo and verified rollback. Does not create keys, insert animation keys, reset mask feathers, unbind skin or replace the rig. sample_values are blend values, not frames.'),
    'rigging.inspect_shape_key_propagation': DccOperation(
        key='rigging.inspect_shape_key_propagation',label='Blender Verify Shape-Key Repair With Pose Samples',
        function='blender_tools.Rigging.shape_key_repair.inspect_shape_key_propagation',required=('audit',),mutates_project=True,
        input_schema={'type':'object','required':['audit'],'properties':{'audit':{'type':'object'}},'additionalProperties':False},
        invocation_contract={'temporary_inspection_only':True},
        description='Independently re-read repaired native coordinates and evaluate the actual mesh across the repair audit blend values. Verify selected points are stable and unselected deformation matches the pre-edit hashes; reject stale identities/data. Temporarily samples scalar values and mutes, restoring them, and therefore requires execution approval. Not a planning-time read or an animation edit.'),
    'rigging.undo_shape_key_propagation': DccOperation(
        key='rigging.undo_shape_key_propagation',label='Blender Undo Selected Shape-Key Repair',
        function='blender_tools.Rigging.shape_key_repair.undo_shape_key_propagation',required=('checkpoint_id',),mutates_project=True,
        input_schema={'type':'object','required':['checkpoint_id'],'properties':{'checkpoint_id':{'type':'string','minLength':1}},'additionalProperties':False},
        description='Restore exact previous selected-point coordinates from a same-process bounded checkpoint and return a redo checkpoint. Reacquires exact object/mesh/Key identities and refuses any later coordinate edits. Preserves current selection and time; no operators or saved-file changes.'),
    "scene.project_context": DccOperation(
        key="scene.project_context", label="Blender Project Context",
        function="blender_tools.development_context.collect_project_context_batch",
        optional={"cursor": 0, "batch_size": 128, "focus": []},
        input_schema={"type": "object", "properties": {"cursor": {"type": "integer", "minimum": 0},
            "batch_size": {"type": "integer", "minimum": 1, "maximum": 256},
            "focus": {"type": "array", "maxItems": 2, "items": {"type": "string"}}}, "additionalProperties": False},
        description="Read a bounded project asset/relationship inventory for background discovery. No geometry evaluation or edits; not an edit freshness proof.",
    ),
    "scene.inspect_dependencies": DccOperation(
        key="scene.inspect_dependencies", label="Blender Inspect Object References",
        invocation_contract={"selection_defaults":{"targets":[]}},
        function="blender_tools.development_context.inspect_object_dependencies",
        optional={"targets": [], "max_objects": 32, "max_edges": 128, "max_depth": 4,
            "include_pose_constraints": False, "pose_bones": []},
        context_read_safe=True,
        input_schema={"type":"object","properties":{
            "targets":{"type":"array","maxItems":16,"items":{"type":"string","minLength":1}},
            "max_objects":{"type":"integer","minimum":1,"maximum":64},
            "max_edges":{"type":"integer","minimum":1,"maximum":256},
            "max_depth":{"type":"integer","minimum":1,"maximum":16},
            "include_pose_constraints":{"type":"boolean"},
            "pose_bones":{"type":"array","maxItems":32,"items":{"type":"string","minLength":1,"maxLength":1024}}},"additionalProperties":False},
        description="Read a bounded transitive graph of authored parent, modifier and object-level constraint Object references, exact identities, shared data IDs and reference-cycle components. Useful for shrinkwrap/Boolean troubleshooting. include_pose_constraints=true also reads pose-bone constraint settings, target/pole Object pointers, subtargets and Armature multi-target weights. Optional pose_bones focuses up to 32 exact bones on one root armature; otherwise at most 256 bones across visited armatures. Same-armature bone edges are not object cycles. Includes disabled owners and depth frontiers. No geometry evaluation or edits. Reference cycles alone do not prove native depsgraph cycles; bone-cycle analysis, drivers, node graphs, general collections and dependent geometry require separate inspection. Not an edit freshness binding.",
    ),
    "scene.development_context": DccOperation(
        key="scene.development_context", label="Blender Development Context",
        invocation_contract={"selection_defaults":{"targets":[]}},
        function="blender_tools.development_context.collect_development_context",
        optional={"targets": [], "material_targets": [], "candidate_targets": [], "max_objects": 8, "max_chars": 14000, "allow_missing": False},
        input_schema={"type": "object", "properties": {
            "targets": {"type": "array", "items": {"type": "string"}},
            "material_targets": {"type": "array", "items": {"type": "string"}},
            "candidate_targets":{"type":"array","maxItems":16,"items":{"type":"string","minLength":1,"maxLength":1024}},
            "max_objects": {"type": "integer", "minimum": 1, "maximum": 16},
            "allow_missing": {"type": "boolean"},
            "max_chars": {"type": "integer", "minimum": 2000, "maximum": 48000}}, "additionalProperties": False},
        description="Read exact named objects or current selection, stored local/delta/world transforms, modifier settings, base-mesh fingerprint, bounded shape-key coordinates/settings/selection and Key Action revisions, stored modern hair Curves offsets/numeric attributes with root/tip samples, verified native RNA owner paths, node/socket types/defaults/links plus curve mappings, color ramps and interface socket defaults, active Action revision and selected channel current values, armature hierarchy/local-pose/pose-constraint and direct target revisions and deform-group names. Constraint revisions cap 1024 owners, 65536 RNA fields, 256 foreign target/subtarget pairs, 32 entries per Armature constraint, 256 ancestors per foreign target chain and 2048 unique foreign ancestor bones. No UI changes or writes; oversized reads refuse an edit binding. Hair reads cap 200k points, 20k curves, 64 attributes and 1m components. Excludes unlimited transitive dependencies, NLA blending, drivers, pose-bone custom control properties, target geometry/weights, skin/mask weight values, mesh UVs and evaluated deformation.",
    ),
    "cinematics.sequence_ui": DccOperation(
        key="cinematics.sequence_ui",
        label="Blender Open Sequence Workspace",
        function="blender_tools.Cinematics.SequenceUI.sequence_utils.show_sequence_manager",
        description="Register and expose the native Blender Sequence Workspace for shot and animation export authoring.",
    ),
    "script.run": DccOperation(
        key="script.run",
        label="Blender Run Script",
        function="ai_studio.blender.generated.script_run",
        required=("code",),
        mutates_project=True,
        script_globals=("bpy",),
        invocation_contract={"common":"Evaluated Object.to_mesh results are temporary: release them with the same object's to_mesh_clear in finally. A mesh component can be empty while unrealized Geometry Nodes instances are visible; do not equate those observations."},
        description="Run explicit Blender Python code through the direct bridge.",
    ),
    "api.call": DccOperation(
        key="api.call",
        label="Blender API Call",
        function="ai_studio.blender.generated.api_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        input_schema={"type":"object","required":["function"],"properties":{
            "function":{"type":"string","minLength":1,"description":"One actual qualified bpy/Python callable path, not a script descriptor or retained object. Use script.run for complete Python algorithms."},
            "args":{"type":"array"},"kwargs":{"type":"object"}},"additionalProperties":False},
        mutates_project=True,
        description="Call a Blender bpy function/operator with explicit args/kwargs.",
    ),
    "navigation.frame_selection": DccOperation(
        key="navigation.frame_selection",
        label="Blender Frame Selection",
        function="ai_studio.blender.generated.navigation_frame_selection",
        optional={"objects": []},
        description="Frame the current selection or named objects in the active 3D view.",
    ),
    "scene.select": DccOperation(
        key="scene.select",
        label="Blender Select Objects",
        function="ai_studio.blender.generated.scene_select",
        required=("objects",),
        optional={"replace": True},
        mutates_project=True,
        description="Select one or more Blender objects by name.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Blender Create Material",
        function="ai_studio.blender.generated.material_create",
        required=("material_name",),
        optional={"color": None, "use_nodes": True},
        input_schema={"type": "object", "required": ["material_name"], "properties": {
            "material_name": {"type": "string"}, "color": {"type": ["array", "null"], "minItems": 3,
                "maxItems": 4, "items": {"type": "number"}}, "use_nodes": {"type": "boolean"}}, "additionalProperties": False},
        mutates_project=True,
        inspection={"operation": "material.inspect", "creates_target": True, "context_kind": "material", "params": {"material_name": "material_name"},
            "checks": {"color": {"parameter": "color", "normalize": "rgba"}}},
        description="Create a Blender material and optionally set its color.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Blender Assign Material",
        function="ai_studio.blender.generated.material_assign",
        required=("material_name",),
        optional={"objects": []},
        input_schema={"type": "object", "required": ["material_name"], "properties": {
            "material_name": {"type": "string"}, "objects": {"type": "array", "items": {"type": "string"}}}, "additionalProperties": False},
        mutates_project=True,
        inspection={"operation": "material.inspect", "context_kind": "material", "params": {"material_name": "material_name", "objects": "objects"},
            "checks": {"assigned_objects": "objects"}},
        description="Assign a material to named objects or the current Blender selection.",
    ),
    "material.set_color": DccOperation(
        key="material.set_color",
        label="Blender Set Material Color",
        function="ai_studio.blender.generated.material_set_color",
        required=("material_name", "color"),
        input_schema={"type": "object", "required": ["material_name", "color"], "properties": {
            "material_name": {"type": "string"}, "color": {"type": "array", "minItems": 3,
                "maxItems": 4, "items": {"type": "number"}}}, "additionalProperties": False},
        mutates_project=True,
        inspection={"operation": "material.inspect", "context_kind": "material", "params": {"material_name": "material_name"},
            "checks": {"color": {"parameter": "color", "normalize": "rgba"}}},
        description="Set an existing Blender material base color/diffuse color. For a new material, use material.create first.",
    ),
    "material.inspect": DccOperation(
        key="material.inspect", label="Blender Inspect Material",
        function="blender_tools.development_context.inspect_material",
        required=("material_name",), optional={"objects": []},
        input_schema={"type": "object", "required": ["material_name"], "properties": {
            "material_name": {"type": "string"}, "objects": {"type": "array", "items": {"type": "string"}}}, "additionalProperties": False},
        description="Independently read the material shader color and actual assignments on named objects. No UV or animation requirements.",
    ),
    "modeling.create_primitive": DccOperation(
        key="modeling.create_primitive",
        label="Blender Create Primitive",
        function="ai_studio.blender.generated.modeling_create_primitive",
        required=("primitive_type",),
        optional={"name": "Primitive", "location": (0.0, 0.0, 0.0), "scale": (1.0, 1.0, 1.0)},
        input_schema={"type": "object", "required": ["primitive_type"], "properties": {
            "primitive_type": {"type": "string", "x-user-literals": {shape: r"\b" + shape + r"\b" for shape in
                ("cube", "sphere", "cylinder", "cone", "plane", "torus")}}, "name": {"type": "string"},
            "location": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            "scale": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}}, "additionalProperties": False},
        mutates_project=True,
        description="Create a basic geometric mesh primitive in Blender.",
        inspection={"operation": "modeling.inspect_mesh", "creates_target": True, "params": {"name": "name"},
                    "checks": {"name": "name"},
                    "assertions": {"vertices": {"truthy": True}, "polygons": {"truthy": True}}},
    ),
    "material.preview_metric_uv": DccOperation(
        key="material.preview_metric_uv", label="Blender Preview Physical Texture Size",
        function="blender_tools.mesh_inspection.preview_metric_uv",
        required=("name","width_cm","height_cm"), optional={},
        input_schema={"type":"object","required":["name","width_cm","height_cm"],"additionalProperties":False,
                      "properties":{"name":{"type":"string","minLength":1},
                                    "width_cm":{"type":"number","exclusiveMinimum":0},
                                    "height_cm":{"type":"number","exclusiveMinimum":0}}},
        description="Preview planar metric UV bounds and Point mapping scale for a physical texture repeat in centimeters. No mesh or shader edits."),
    "modeling.build_asset": DccOperation(
        key="modeling.build_asset", label="Blender Model Detailed Mesh Parts and PBR Shaders",
        function="blender_tools.asset_assembly.build_asset", required=("name", "materials", "parts"),
        input_schema=_blender_asset_schema(), mutates_project=True,
        invocation_contract={"self_inspecting": True, "creation_identity": ["name"],
            "repeated_members": {"collection": "parts", "label": "name", "count": "count"},
            "finish_cues": {
                "materials.emission": ["emitting", "emissive", "glowing", "self-lit", "self-illuminated"],
                "materials.bump": ["bumpy", "bump map", "noise bump", "bump mapping"],
                "parts.bevel": ["beveled", "bevelled", "rounded edges", "rounded corners"],
            },
            "assembly": {
            "authoring_verbs": ["model"], "accepts_custom_objects": True,
            "other_subjects": ["material", "materials", "shader", "shaders", "texture", "textures",
                               "light", "camera rig", "animation", "keyframe", "armature", "rig",
                               "node group", "scene", "script", "file", "modifier", "collection"],
            "authoring_subjects": ["model", "asset", "prop", "mesh", "assembly"],
            "part_subjects": ["bevel", "bevels", "beveled", "parts", "shader", "shaders", "materials",
                              "metallic", "roughness", "bump", "emission", "PBR", "repeated details"],
            "related_operations": ["modeling.inspect_asset"]}},
        inspection={"operation": "modeling.inspect_asset", "creates_target": True,
                    "params": {"name": "name"},
                    "checks": {"name": "name", "part_count": {"parameter": "parts", "normalize": "length"},
                               "material_count": {"parameter": "materials", "normalize": "length"},
                               "parts": {"parameter": "parts", "record_fields": True},
                               "materials": {"parameter": "materials", "record_fields": True}},
                    "assertions": {"has_geometry": {"equals": True}}},
        description="Create a new multi-part 3D model or prop with editable mesh objects, bevels, repeated details "
                    "and shared Principled shader materials. Design the parts and proportions. XYZ size is full "
                    "dimensions before rotation, location is the center, Z up, X right, front faces negative Y. "
                    "Place surface details against the outside faces of their support. Cylinders point along Z "
                    "before XYZ rotation in degrees. Use count with nonzero step for "
                    "a linear array. Turned and fluted solids and collars face +Z. Surround, graduations and "
                    "louvers face -Y. Stylized character and creature profiles face -Y with Z up. The facet_ variants use flat shading. Profiles include edge shaping. Only bevel primitives, below half "
                    "the smallest dimension. Materials use linear RGB color, "
                    "metallic and roughness from 0 to 1, optional noise bump and emission strength. Omit unused "
                    "options. Use unique short local names and use every material. Max 512 objects. No overwrite."),
    "render.preview_asset_draft": DccOperation(
        key="render.preview_asset_draft", label="Blender Render Temporary Assembly",
        function="blender_tools.asset_preview.preview_asset_draft",
        required=("name", "materials", "parts", "filepath"), mutates_project=True,
        input_schema={**_blender_asset_schema(), "required":["name","materials","parts","filepath"],
                      "properties": {**_blender_asset_schema()["properties"],
                                     "filepath": {"type":"string", "minLength":5, "pattern":r"\.[pP][nN][gG]$"}}},
        description="Measure an assembly draft in a temporary Blender scene. Writes three new PNGs at an absolute "
                    "path and its _left and _rear siblings. Reports geometry and pixel measurements per view. "
                    "Use only with preview approval. Does not create an asset in the project."),
    "modeling.inspect_asset": DccOperation(
        key="modeling.inspect_asset", label="Blender Inspect Modeled Parts and Shader Networks",
        function="blender_tools.asset_assembly.inspect_asset", required=("name",), context_read_safe=True,
        input_schema={"type": "object", "required": ["name"], "additionalProperties": False,
                      "properties": {"name": _blender_asset_schema()["properties"]["name"]}},
        description="Measure a modeling.build_asset hierarchy, repeated mesh transforms, evaluated geometry, "
                    "applied materials and live shader links."),
    "modeling.create_digit_instance_pool": DccOperation(
        key="modeling.create_digit_instance_pool", label="Blender Build Editable Digit Instance Pool",
        function="blender_tools.digit_instance_pool.create_digit_instance_pool",
        required=("name",), optional={"digits":"0123456789", "columns":12, "rows":12, "seed":7},
        input_schema={"type":"object","required":["name"],"additionalProperties":False,
            "properties":{"name":{"type":"string","pattern":"^[A-Za-z][A-Za-z0-9 _-]{0,37}$"},
                          "digits":{"type":"string","pattern":"^[0-9]{1,10}$"},
                          "columns":{"type":"integer","minimum":2,"maximum":32},
                          "rows":{"type":"integer","minimum":2,"maximum":32},
                          "seed":{"type":"integer","minimum":0,"maximum":2147483647}}},
        mutates_project=True,
        inspection={"operation":"modeling.inspect_digit_instance_pool","creates_target":True,
                    "params":{"name":"name"},"checks":{"digits":"digits","columns":"columns","rows":"rows","seed":"seed"},
                    "assertions":{"uses_live_instance_pool":{"equals":True}}},
        description="Build a new Geometry Nodes grid object with an editable digit string, seeded Pick Instance and a pool that resizes with the generated glyph curves. Do not overwrite, realize, or save.",
    ),
    "modeling.inspect_digit_instance_pool": DccOperation(
        key="modeling.inspect_digit_instance_pool", label="Blender Inspect Digit Pool Controls and Wiring",
        function="blender_tools.digit_instance_pool.inspect_digit_instance_pool",
        required=("name",), context_read_safe=True,
        description="Read the digit pool string, grid dimensions, seed and graph wiring. This is not evaluated geometry or proof of rendered visibility.",
    ),
    "modeling.inspect_mesh": DccOperation(
        key="modeling.inspect_mesh", label="Blender Inspect Mesh", function="blender_tools.mesh_inspection.inspect_mesh",
        required=("name",),
        optional={"surface_metrics":False,"evaluated":True,"planarity_tolerance":1e-6,"instance_summary":False,"edge_attribute":""},
        context_read_safe=True,
        input_schema={"type": "object", "required": ["name"], "properties": {"name": {"type": "string"},
            "edge_attribute":{"type":"string","maxLength":255},"surface_metrics":{"type":"boolean"},"evaluated":{"type":"boolean"},"instance_summary":{"type":"boolean"},
            "planarity_tolerance":{"type":"number","minimum":1e-12,"maximum":1000}}, "additionalProperties": False},
        description="Set edge_attribute to a named integer or Boolean edge tag for counts and nonzero local endpoints on evaluated or base geometry. Check completeness flags for truncated results. Read a mesh object's identity, transform, base topology counts and local bounds without changing selection. Optional surface_metrics=true measures world-space polygon side counts, face planarity, edge length range and edge incidence of the actual mesh component, using evaluated modifiers by default (evaluated=true). Unrealized instances and non-mesh Geometry Nodes components are excluded from surface metrics. Optional instance_summary=true separately counts current dependency-graph instances generated by this object, their sources, bounded transform details and union of evaluated mesh-instance bounding boxes without realizing instances. It always uses the current dependency graph, independently of evaluated. Limited to 10k graph entries, 1024 matching instances and 128 sources; detail rows capped at 32 with explicit completeness. Neither measurement proves rendered visibility or nested component coverage. Distances are Blender units; scene unit scale is reported separately. Default reads stay cheap. Deep surface proof is bounded to 100k vertices, 200k edges and 400k corners; both optional reads refuse stale Edit Mode geometry. Temporary meshes are always released. Does not establish self-intersection, winding, CAD import or fabrication readiness.",
    ),
    "modeling.create_procedural_wall": DccOperation(
        key="modeling.create_procedural_wall",
        label="Blender Create Procedural Wall",
        function="blender_tools.procedural.create_procedural_wall_json",
        optional={
            "name": "ProceduralWall",
            "path_points": None,
            "height": None,
            "thickness": None,
            "corner_radius": None,
            "style": None,
            "collection_name": "TechConnector",
        },
        mutates_project=True,
        description="Create or update a curve-driven Geometry Nodes wall. Height/thickness/radius are meters. Style 0=stone, 1=metal. Editable path and controls remain native assets.",
        idempotent=True,
        literal_planning={"parser": "tech_connector.services.dcc_literal_request_service.parse_complete_wall_request",
                          "target_parameter": "name"},
        inspection={"operation":"modeling.inspect_procedural_wall","params":{"name":"name"},
                    "creates_target":True,
                    "checks":{"controls.height":"height","controls.thickness":"thickness","controls.style":"style",
                              "controls.corner_radius":"corner_radius",
                              "path_coordinates":"path_points",
                              "path_points":{"parameter":"path_points","normalize":"length"}},
                    "assertions":{"material_style_matches":{"equals":True}}},
        input_schema={"type":"object","properties":{
            "name":{"type":"string","minLength":1},"collection_name":{"type":"string","minLength":1,"default":"TechConnector"},
            "height":{"type":["number","null"],"exclusiveMinimum":0},"thickness":{"type":["number","null"],"exclusiveMinimum":0},
            "corner_radius":{"type":["number","null"],"minimum":0},"style":{"type":["integer","null"],"enum":[0,1,None]},
            "path_points":{"type":["array","null"],"minItems":2,"items":{"type":"array","minItems":3,"maxItems":3,"items":{"type":"number"}}},
        },"additionalProperties":False},
    ),
    "modeling.inspect_procedural_wall": DccOperation(
        key="modeling.inspect_procedural_wall", label="Blender Inspect Procedural Wall",
        function="blender_tools.procedural.inspect_procedural_wall_json", required=("name",),
        invocation_contract={"result_identity": {"object": "name"}},
        description="Independently inspect procedural wall path, editable controls, materials, evaluated geometry and dimensions without changing selection.",
        input_schema={"type":"object","required":["name"],"properties":{"name":{"type":"string"}},"additionalProperties":False},
    ),
    "render.render_scene": DccOperation(
        key="render.render_scene",
        label="Blender Render Scene",
        function="blender_tools.render.render_scene",
        required=("output_path",),
        optional={"camera_name": "", "resolution": (), "engine": "", "use_viewport": False},
        mutates_project=True,
        description="Write a Blender still to a new output path. Use use_viewport=true for a single 3D viewport, otherwise use the active or named scene camera. Empty engine preserves the scene engine.",
    ),
    "io.export_fbx": DccOperation(
        key="io.export_fbx",
        label="Blender Export FBX",
        function="blender_tools.io.export_fbx",
        required=("filepath",),
        optional={
            "selected_only": True,
            "apply_unit_scale": True,
            "axis_forward": "-Z",
            "axis_up": "Y",
            "object_names": None,
            "bake_animation": True,
            "add_leaf_bones":False,"start_frame":None,"end_frame":None,"overwrite":False,
        },
        input_schema={"type":"object","required":["filepath"],"properties":{
            "filepath":{"type":"string","minLength":1},"selected_only":{"type":"boolean"},
            "apply_unit_scale":{"type":"boolean"},
            "axis_forward":{"type":"string","enum":["X","Y","Z","-X","-Y","-Z"]},
            "axis_up":{"type":"string","enum":["X","Y","Z","-X","-Y","-Z"]},
            "object_names":{"type":["array","null"],"items":{"type":"string"},"minItems":1,"uniqueItems":True},
            "bake_animation":{"type":"boolean"},"add_leaf_bones":{"type":"boolean"},
            "start_frame":{"type":["integer","null"]},"end_frame":{"type":["integer","null"]},
            "overwrite":{"type":"boolean"}},"additionalProperties":False},
        mutates_project=True,
        description="Export current scene, selection or exact object_names as FBX. Optional start_frame/end_frame bind the clip. Restores selection, active object and timeline, publishes a verified nonempty file atomically and protects existing files unless overwrite=true. File existence is not proof of motion, axis or material fidelity; independently reimport and compare those outcomes.",
    ),
    "blender.clean_animation": DccOperation(
        key="blender.clean_animation",
        label="Blender Clean Animation",
        function="ai_studio.blender.generated.blender_clean_animation",
        optional={"armature": "", "action": "", "frame_range": [], "cleanup": []},
        mutates_project=True,
        description="Trim keys outside the frame range on one active Action slot and set timeline bounds. Accepts only 'trim frame range' cleanup. Does not filter jitter, simplify or retarget.",
    ),
    "blender.scan_animation": DccOperation(
        key="blender.scan_animation",
        label="Blender Scan Animation",
        function="ai_studio.blender.generated.blender_scan_animation",
        optional={"include_actions": True, "include_selected": True},
        mutates_project=False,
        description="Read back Blender armatures, actions, selection, frame range, and scene scale before cleanup/export.",
    ),
    "blender.export_fbx": DccOperation(
        key="blender.export_fbx",
        label="Blender Export Unreal FBX",
        function="ai_studio.blender.generated.blender_export_fbx",
        required=("output_path",),
        optional={"selection": "", "settings": {"axis_forward": "-Y", "axis_up": "Z", "apply_unit_scale": True, "bake_animation": True}},
        mutates_project=True,
        description="Export a cleaned Blender animation/armature as Unreal-compatible FBX with recorded export settings.",
    ),
    "pipeline.process_meshes_for_transfer": DccOperation(
        key="pipeline.process_meshes_for_transfer",
        label="Blender Prepare Meshes for Transfer",
        function="blender_tools.pipeline_transfer.process_meshes_for_transfer",
        optional={
            "objects": [],
            "clean_names": True,
            "apply_transforms": True,
            "lod_count": 0,
            "ensure_material_slots": False,
            "create_collision": False,
            "bevel_width": 0.0,
            "bevel_segments": 2,
        },
        mutates_project=True,
        description="Clean mesh names, apply transforms, add an optional angle-limited bevel, generate LOD copies, ensure material slots, and create UCX collision meshes before export.",
    ),
    "io.import_fbx": DccOperation(
        key="io.import_fbx",
        label="Blender Import FBX",
        function="blender_tools.io.import_fbx",
        required=("filepath",),
        optional={"use_image_search": True},
        mutates_project=True,
        description="Import an FBX file into the Blender scene.",
    ),
    "io.clean_imported_skeletal_fbx": DccOperation(
        key="io.clean_imported_skeletal_fbx",
        label="Blender Clean Imported Skeleton and Mesh FBX",
        function="blender_tools.io.clean_imported_skeletal_fbx",
        required=("objects", "filepath"),
        mutates_project=True,
        description="Re-export imported character bones and weighted meshes without Maya rig controls or hierarchy nodes, then reimport and verify.",
    ),
    "rigging.build_control_rig_from_import": DccOperation(
        key="rigging.build_control_rig_from_import",
        label="Blender Build Controls for Imported Rig",
        function="blender_tools.Rigging.rigging_host_adapter.build_control_rig_from_import",
        optional={"armatures": [], "set_t_pose": False, "ik_fk_blend": 0.0},
        mutates_project=True,
        description="Auto-map an imported armature, validate the mapping, and build editable Blender controls.",
    ),
    "animation.export_verified_fbx": DccOperation(
        key="animation.export_verified_fbx", label="Blender Bake, Export and Verify Skeletal Motion",
        function="blender_tools.animation_export.export_verified_motion_fbx",
        required=("armature_name", "filepath", "start_frame", "end_frame"), optional={"tolerance":0.0001},
        input_schema={"type":"object","required":["armature_name","filepath","start_frame","end_frame"],
            "properties":{"armature_name":{"type":"string","minLength":1},
                "filepath":{"type":"string","minLength":1},
                "start_frame":{"type":"integer","minimum":-1048574,"maximum":1048574},
                "end_frame":{"type":"integer","minimum":-1048574,"maximum":1048574},
                "tolerance":{"type":"number","exclusiveMinimum":0,"maximum":0.01}},"additionalProperties":False},
        mutates_project=True,
        description="Complete skeletal-motion workflow: bake an exact armature and its constraints onto an independent export copy/Action, export only that skeleton to a NEW FBX, reimport a separate skeleton, and compare every bone world matrix at EVERY integer frame in the clip. Reuses animation.bake and IO tools. Preserves source rig/constraints/Actions, selection and time. Keeps both native copies for review; rolls back generated data and its unchanged published file on failure. Limits: 1,000 frames, 256 bones, 50,000 transforms, 128 MiB FBX. No mesh/skin/material export or second-vendor qualification.",
        inspection={"operation":"animation.inspect_motion_export", "params":{},
            "result_params":{"audit":"result.audit"},"assertions":{"ok":{"equals":True}}},
        invocation_contract={"planning_defaults":["tolerance"]},
    ),
    "animation.inspect_motion_export": DccOperation(
        key="animation.inspect_motion_export",label="Blender Inspect Verified Motion Export",
        function="blender_tools.animation_export.inspect_motion_export",required=("audit",),
        input_schema={"type":"object","required":["audit"],"properties":{"audit":{"type":"object"}},"additionalProperties":False},
        context_read_safe=True,
        description="Read the exact audit from export_verified_fbx; check native identities, original source revision, file checksum, and actual baked/reimported bone world matrices at every clip frame. Does not create, import, bake or export content.",
    ),
    "animation.bake": DccOperation(
        key="animation.bake",
        label="Blender Bake Animation",
        function="blender_tools.animation.bake_keyframes",
        required=("start_frame", "end_frame"),
        optional={"only_selected": True,"object_names":None,"sample_step":1,"tolerance":1e-4},
        input_schema={"type":"object","required":["start_frame","end_frame"],"properties":{
            "start_frame":{"type":"integer"},"end_frame":{"type":"integer"},
            "only_selected":{"type":"boolean"},
            "object_names":{"type":["array","null"],"items":{"type":"string"},"minItems":1,"maxItems":64,"uniqueItems":True},
            "sample_step":{"type":"integer","minimum":1,"maximum":100},
            "tolerance":{"type":"number","exclusiveMinimum":0,"maximum":0.01}},"additionalProperties":False},
        mutates_project=True,
        description="Bake evaluated object and complete pose-bone animation onto separate export copies with independent Actions. Returns baked_objects for subsequent export. Preserves source motion, constraints, Actions, selection and time; mutes copied constraints/drivers/NLA and independently compares sampled world transforms. Removes copies on failure. Not texture/material/lightmap baking, mesh deformation or file roundtrip qualification.",
        invocation_contract={"planning_defaults":["tolerance"]},
    ),
    "animation.set_key": DccOperation(
        key="animation.set_key",
        label="Blender Set Keyframe",
        function="blender_tools.animation.set_keyframe",
        required=("object_name", "data_path", "frame", "value"),
        optional={"index": -1},
        input_schema={"type": "object", "required": ["object_name", "data_path", "frame", "value"], "properties": {
            "object_name": {"type": "string"},
            "data_path": {"type": "string", "description": 'RNA property path: location, pose.bones["Bone"].rotation_euler, data.shape_keys.key_blocks["Smile"].value, or ["Grip"]. Uses the actual owning Object/Key datablock Action.'},
            "frame": {"type": "integer"}, "index": {"type": "integer", "minimum": -1},
            "value": {"type": ["number", "boolean", "string", "array"],
                "description": "Actual property value, not a type/reference descriptor. Use a 3-number location array with index=-1, or a scalar for a single component index."}}, "additionalProperties": False},
        mutates_project=True,
        inspection={"operation": "animation.inspect_key", "params": {"object_name": "object_name", "data_path": "data_path", "frame": "frame", "index": "index"},
            "checks": {"value": "value"}, "assertions": {"keyed": {"equals": True}}},
        description="Set and independently verify a numeric Blender key on an object, pose bone, custom property or shape key. Preserves the owning Action/slot; rejects shared Actions, conflicting layers, drivers and active NLA. Failed insertion/readback restores the property and affected key points/handles.",
    ),
    "animation.preview_visibility_keys": DccOperation(
        key="animation.preview_visibility_keys", label="Blender Preview Timeline Visibility Keys",
        function="blender_tools.animation.preview_visibility_keys",
        required=("object_name","channel","keys"), context_read_safe=True,
        input_schema={'type':'object','additionalProperties':False,'required':['object_name','channel','keys'],
            'properties':{'object_name':{'type':'string','minLength':1},'channel':{'enum':['viewport','render']},
                'keys':{'type':'array','minItems':1,'maxItems':64,'items':{'type':'object',
                    'required':['frame','visible'],'additionalProperties':False,
                    'properties':{'frame':{'type':'integer','minimum':-1000000,'maximum':1000000},
                                  'visible':{'type':'boolean'}}}}}},
        description="Bind the exact editable Blender object, its current Action slot and the explicitly chosen viewport or render visibility channel. Preview exact on/off frames without writing keys or moving time. Reject linked/shared, conflicting, driven or unsupported channels.",
    ),
    "animation.apply_visibility_keys": DccOperation(
        key="animation.apply_visibility_keys", label="Blender Apply Timeline Visibility Keys",
        function="blender_tools.animation.apply_visibility_keys",
        required=("object_name","channel","keys","expected_context_fingerprint"), mutates_project=True,
        input_schema={'type':'object','additionalProperties':False,'required':['object_name','channel','keys','expected_context_fingerprint'],
            'properties':{'object_name':{'type':'string','minLength':1},'channel':{'enum':['viewport','render']},
                'keys':{'type':'array','minItems':1,'maxItems':64,'items':{'type':'object',
                    'required':['frame','visible'],'additionalProperties':False,
                    'properties':{'frame':{'type':'integer','minimum':-1000000,'maximum':1000000},
                                  'visible':{'type':'boolean'}}}},'expected_context_fingerprint':{'type':'string','minLength':64,'maxLength':64}}},
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.blender_visibility_schedule_request',
                         'target_parameter':'object_name','existing_target':True},
        preview={'operation':'animation.preview_visibility_keys','require_plan_binding':True,'prepare_in_plan':True,
            'identity_parameters':['object_name','channel','keys'],'result_path':'result.context_fingerprint'},
        inspection={'operation':'animation.inspect_visibility_keys','result_params':{'audit':'result.audit'},
                    'assertions':{'ok':{'equals':True}}},
        description="Author the entire explicit native on/off key schedule on either viewport or render visibility, not both. Preserve other keys, animation and current time. Refresh the value at the unchanged current frame and verify every requested key. Restore the scoped visibility channel if any key or verification fails. Not an Outliner hide toggle or a rendered-frame inspection.",
    ),
    "animation.inspect_visibility_keys": DccOperation(
        key="animation.inspect_visibility_keys", label="Blender Verify Timeline Visibility Keys",
        function="blender_tools.animation.inspect_visibility_keys", required=("audit",),
        input_schema={'type':'object','required':['audit'],'additionalProperties':False,'properties':{'audit':{'type':'object'}}},
        description="Independently evaluate the exact edited visibility curve and current-frame property using its audit, without scrubbing or changing any scene object.",
    ),
    "animation.inspect_nla_motion": DccOperation(
        key="animation.inspect_nla_motion", label="Blender Compare NLA Track Motion",
        function="blender_tools.animation.inspect_nla_motion", required=("object_name", "start_frame", "end_frame"),
        optional={}, input_schema={"type": "object", "additionalProperties": False,
            "required": ["object_name", "start_frame", "end_frame"],
            "properties": {"object_name": {"type": "string", "minLength": 1},
                           "start_frame": {"type": "integer"}, "end_frame": {"type": "integer"}}},
        description="Diagnose NLA tracks playing identical animation on a Blender armature. Compare evaluated deform bones over 2ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦ÃƒÂ¢Ã¢â€šÂ¬Ã…â€œ120 shared frames. Temporarily changes time and track mutes, then restores them. Matching motion alone does not justify removing constraints.",
    ),
    "animation.inspect_key": DccOperation(
        key="animation.inspect_key", label="Blender Inspect Keyframe",
        function="blender_tools.animation.inspect_keyframe", required=("object_name", "data_path", "frame"), optional={"index": -1},
        input_schema={"type": "object", "required": ["object_name", "data_path", "frame"], "properties": {
            "object_name": {"type": "string"}, "data_path": {"type": "string"}, "frame": {"type": "integer"},
            "index": {"type": "integer", "minimum": -1}}, "additionalProperties": False},
        description="Independently read actual keyframe presence and F-curve value at a frame in the object's active Action slot. Does not require UVs or change the current timeline frame.",
    ),
    "workflow.inspect_generalist_asset": DccOperation(
        key="workflow.inspect_generalist_asset",
        label="Blender Inspect Generalist Asset",
        function="blender_tools.validation.inspect_generalist_asset",
        required=("object_name", "material_name"),
        optional={"start_frame": 1, "end_frame": 24},
        input_schema={"type": "object", "required": ["object_name", "material_name"], "properties": {
            "object_name": {"type": "string"}, "material_name": {"type": "string"},
            "start_frame": {"type": "integer"}, "end_frame": {"type": "integer"}}, "additionalProperties": False},
        description="Read back topology, UV/material assignment, and authored animation range.",
    ),
}


SUBSTANCE_PAINTER_OPERATIONS: dict[str, DccOperation] = {
    "project.create": DccOperation(
        key="project.create",
        label="Substance Painter Create Project",
        function="substance_painter_tools.project.create_project",
        required=("mesh_path",),
        optional={"template_name": "PBR - Metallic Roughness", "directory": ""},
        mutates_project=True,
        description="Create a new Substance Painter project from a mesh.",
    ),
    "textures.export": DccOperation(
        key="textures.export",
        label="Substance Painter Export Textures",
        function="substance_painter_tools.textures.export_textures",
        required=("output_path",),
        optional={"preset_name": "PBR Metallic Roughness", "resolution": 2048},
        mutates_project=True,
        description="Export textured maps to a directory.",
    ),
    "material.apply": DccOperation(
        key="material.apply",
        label="Substance Painter Apply Material",
        function="substance_painter_tools.material.apply_material",
        required=("material_name",),
        optional={"texture_set": ""},
        mutates_project=True,
        description="Apply a smart material or preset to a texture set.",
        execution_mode="user_delegated",
    ),
}

_bone_rename_defaults={'armature_name':'','mode':'flip_sides','name_map':None,'bone_names':None,'strip_digits':False,'selected_only':False}
def _modular_strip_operation(mode):
    name = f"{mode}_modular_strip"
    write = mode == "build"
    inspect = mode == "inspect"
    props = {
        "target": {"type": "string", "minLength": 1, "maxLength": 44},
        "modules": {"type": "string", "minLength": 1, "maxLength": 44},
        "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647},
        "max_picks": {"type": "integer", "minimum": 1, "maximum": 256},
    }
    required = ("target", "modules")
    identity = list(props)
    if write:
        props["expected_context_fingerprint"] = {"type": "string", "pattern": "^[0-9a-f]{64}$"}
        required += ("expected_context_fingerprint",)
    elif inspect:
        props, required = {"audit": {"type": "object"}}, ("audit",)
    steps = [
        ("measure", "inspect", "Read the plane and module collection", [],
         "Capture the exact carrier, collection membership and finite local X bounds"),
        ("select", "analyze", "Choose modules using the seed and the current pool size", ["measure"],
         "Each repeat iteration addresses one valid source"),
        ("place", "execute", "Place each measured module at the running cursor without changing its size", ["select"],
         "Align each left edge to the prior right edge using local geometry, not object origins"),
        ("stop", "execute", "Keep only the prefix that fits before the first overshoot", ["place"],
         "Accept an exact fit, discard the first overflow and disable subsequent picks"),
        ("readback", "validate", "Read back the resulting Geometry Nodes modifier and its feedback links", ["stop"],
         "Confirm the exact modifier, collection, seed control and cursor/stop wiring"),
    ]
    return DccOperation(
        key="modeling."+name, label="Blender "+name.replace("_"," ").title(),
        function="blender_tools.modular_strip."+name, required=required,
        optional={} if inspect else {"seed":0, "max_picks":128},
        input_schema={"type":"object", "properties":props, "required":list(required), "additionalProperties":False},
        mutates_project=write, context_read_safe=mode=="preview",
        literal_planning={"parser":"tech_connector.services.dcc_literal_request_service.modular_strip_request",
            "target_parameter":"target", "existing_target":True,
            "steps":[{"step_id":i, "action":a, "objective":o, "depends_on":d, "success_condition":c}
                     for i,a,o,d,c in steps],
            "assumptions":["One straight local-X strip from plain mesh modules. The placement cap bounds evaluation.",
                           "Planning preview reads bounds. Modifier readback checks wiring; evaluate geometry to check spacing."]
        } if write else {},
        preview={"operation":"modeling.preview_modular_strip", "prepare_in_plan":True, "require_plan_binding":True,
                 "result_path":"result.context_fingerprint", "identity_parameters":identity} if write else {},
        inspection={"operation":"modeling.inspect_modular_strip", "result_params":{"audit":"result.audit"},
                    "assertions":{"ok":{"equals":True}}} if write else {},
        description={
            "preview":"Read the carrier bounds and live direct collection membership and module lengths. No edits.",
            "build":"Add an editable native repeat-zone modifier to a plane. Pick a live collection instance per seeded draw, measure its evaluated X width, pack edge to edge, keep a running cursor, and stop without placing the first overshoot. Preserve source objects and output discrete instances. Requires an exact preview.",
            "inspect":"Read the exact modifier, collection, exposed seed and native feedback links. Does not evaluate spacing or overflow.",
        }[mode],
    )


for _modular_mode in ("preview","build","inspect"):
    _modular_op = _modular_strip_operation(_modular_mode)
    BLENDER_OPERATIONS[_modular_op.key] = _modular_op


def _path_spacing_operation(mode):
    apply = mode=='apply'
    name = mode+'_path_spacing'
    fields={n:{'type':'string','minLength':1} for n in ('track',)}
    fields['count']={'type':'integer','minimum':2,'maximum':128}
    fields['spacing']={'type':'number','minimum':0.0001,'maximum':10000}
    identity=list(fields)
    if apply:
        fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='animation.'+name,label='Blender '+name.replace('_',' ').title(),
        function='blender_tools.animation.'+name,required=tuple(fields),optional={},
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        context_read_safe=not apply,mutates_project=apply,
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.path_spacing_request',
                          'target_parameter':'track','existing_target':True} if apply else {},
        inspection={'operation':'animation.inspect_path_spacing','params':{k:k for k in identity},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'animation.preview_path_spacing','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        description=mode.title()+' synchronized linear Follow Path offsets for selected cars, preserving keyed positions.')


for _mode in ('preview','inspect','apply'):
    _path_spacing_op = _path_spacing_operation(_mode)
    BLENDER_OPERATIONS[_path_spacing_op.key] = _path_spacing_op


def _strip_operation(mode):
    apply = mode=='apply'
    name = mode+'_strip'
    fields={n:{'type':'string','minLength':1} for n in ('mesh','attribute')}
    fields['stages']={'type':'integer','minimum':1,'maximum':32}
    fields['distance']={'type':'number','minimum':0.0001,'maximum':10000}
    identity=list(fields)
    if apply:
        fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='geometry.'+name,label='Blender '+name.replace('_',' ').title(),
        function='blender_tools.edge_strip.'+name,required=tuple(fields),optional={},
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        context_read_safe=not apply,mutates_project=apply,
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.strip_request',
                          'target_parameter':'mesh','existing_target':True} if apply else {},
        inspection={'operation':'geometry.inspect_strip','params':{k:k for k in identity},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'geometry.preview_strip','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        description=mode.title()+' an editable XY edge strip along local Z with numbered top edges and untagged sides.')


for _mode in ('preview','inspect','apply'):
    _strip_op = _strip_operation(_mode)
    BLENDER_OPERATIONS[_strip_op.key] = _strip_op


def _ik_controller_operation(mode):
    apply = mode=='apply'
    name = mode+'_ik_controller'
    fields={n:{'type':'string','minLength':1} for n in ('armature','controller')}
    fields['count']={'type':'integer','minimum':2,'maximum':32}
    identity=list(fields)
    if apply:
        fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(key='rigging.'+name,label='Blender '+name.replace('_',' ').title(),
        function='blender_tools.Rigging.ik_controller.'+name,required=tuple(fields),optional={},
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        context_read_safe=not apply,mutates_project=apply,
        literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.ik_controller_request',
                          'target_parameter':'armature','existing_target':True} if apply else {},
        inspection={'operation':'rigging.inspect_ik_controller','params':{k:k for k in identity},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'rigging.preview_ik_controller','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        description=mode.title()+' one empty controller for independent non-stretch two-bone IK chains, retaining distinct sockets.')


for _mode in ('preview','inspect','apply'):
    _ik_op = _ik_controller_operation(_mode)
    BLENDER_OPERATIONS[_ik_op.key] = _ik_op


def _hair_profile_operation(mode):
    name = mode + '_hair_profile'
    apply = mode == 'apply'
    identity = ['hair', 'surface', 'profile', 'vertex_group']
    fields = {k: {'type':'string', 'minLength':1} for k in identity}
    if apply:
        fields['expected_context_fingerprint'] = {'type':'string','pattern':'^[0-9a-f]{64}$'}
    return DccOperation(
        key='geometry.'+name, label='Blender '+name.replace('_',' ').title(),
        function='blender_tools.hair_profile.'+name, required=tuple(fields), optional={},
        inspection={'operation':'geometry.inspect_hair_profile','params':{k:k for k in identity},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'geometry.preview_hair_profile','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        context_read_safe=not apply, mutates_project=apply,
        input_schema={'type':'object','properties':fields,'required':list(fields),'additionalProperties':False},
        description=mode.title()+' editable hair geometry driven by surface weights and a closed curve profile.')


for _hair_mode in ('preview','inspect','apply'):
    _hair_op = _hair_profile_operation(_hair_mode)
    BLENDER_OPERATIONS[_hair_op.key] = _hair_op


def _metric_panel_operation(apply,inspect=False):
    name = 'inspect_metric_panels' if inspect else 'apply_metric_panels' if apply else 'preview_metric_panels'
    fields = {
        'names': {'type':'array','items':{'type':'string','minLength':1},
                  'uniqueItems':True,'minItems':1,'maxItems':64},
        'width_cm': {'type':'number','exclusiveMinimum':0},
        'height_cm': {'type':'number','exclusiveMinimum':0},
    }
    if apply:
        fields['expected_context_fingerprint'] = {'type':'string','pattern':'^[0-9a-f]{64}$'}
    required=tuple(fields)
    identity=['names','width_cm','height_cm','material_name','image_name']
    fields.update(material_name={'type':'string'},image_name={'type':'string'})
    return DccOperation(
        key='material.'+name,label='Blender '+name.replace('_',' ').title(),
        function='blender_tools.mesh_inspection.'+name,required=required,optional={'material_name':'','image_name':''},
        inspection={'operation':'material.inspect_metric_panels','params':{k:k for k in identity},
                    'assertions':{'ok':{'equals':True}}} if apply else {},
        preview={'operation':'material.preview_metric_panels','require_plan_binding':True,'prepare_in_plan':True,
                 'result_path':'result.context_fingerprint','identity_parameters':identity} if apply else {},
        context_read_safe=not apply, mutates_project=apply,
        input_schema={'type':'object','properties':fields,'required':list(required),'additionalProperties':False},
        description='Read back panel UVs and mapping scale against expected repeat distances and optional material_name and image_name.' if inspect else ('Replace active render UVs and shared Point scale using the matching preview context_fingerprint as expected_context_fingerprint. '
                     if apply else 'Read-only shared material preview returning context_fingerprint for apply_metric_panels. ')+
                    'Include every planar panel using the material. Specify horizontal and vertical image repeats in centimeters. Requires a flat repeating image with UV to Point mapping.')

BLENDER_OPERATIONS['material.inspect_metric_panels']=_metric_panel_operation(False,True)
for _panel_apply in (False,True):
    _panel_op = _metric_panel_operation(_panel_apply)
    BLENDER_OPERATIONS[_panel_op.key] = _panel_op


for _key, _handler, _label, _required, _defaults, _options in (
    ("mesh.image_to_relief", "image_to_relief", "Create a textured heightfield mesh from a loaded image",
     ("image_name","object_name"), {"resolution":64,"depth":0.2,"alpha_threshold":0.0,"solid_thickness":0.0},
     {"resolution":{"type":"integer","minimum":2,"maximum":256},"depth":{"type":"number","minimum":0},
      "alpha_threshold":{"type":"number","minimum":0,"maximum":1},"solid_thickness":{"type":"number","minimum":0}}),
    ("rigging.rig_mesh_chain", "rig_mesh_chain", "Fit a weighted deform chain along an elongated mesh",
     ("mesh_name","rig_name"), {"bone_count":4}, {"bone_count":{"type":"integer","minimum":2,"maximum":32}}),
    ("animation.animate_from_movie_track", "animate_from_movie_track", "Animate an object's position from a tracked video marker",
     ("clip_name","track_name","object_name"), {"units_per_frame_width":1.0},
     {"units_per_frame_width":{"type":"number","exclusiveMinimum":0}}),
):
    BLENDER_OPERATIONS[_key] = DccOperation(
        key=_key, label=_label, description=_label, function="blender_tools.creator_assets."+_handler,
        required=_required, optional=_defaults, mutates_project=True,
        input_schema={"type":"object","properties":{**{n:{"type":"string","minLength":1} for n in _required},**_options},
                      "required":list(_required),"additionalProperties":False})

BLENDER_OPERATIONS["animation.track_video_markers"] = DccOperation(
    key="animation.track_video_markers",label="Track colored landmarks in a new Blender Movie Clip",
    function="ai_studio.blender.generated.track_video_markers",mutates_project=True,
    description="Create an editable Movie Clip with named joint tracks from one local video. Identify each colored "
                "marker by RGB. Decode all markers together and reject missing observations before creating the clip.",
    required=("video_path","clip_name","markers"),optional={"tolerance":40},
    input_schema={"type":"object","required":["video_path","clip_name","markers"],"additionalProperties":False,
                  "properties":{"clip_name":{"type":"string","minLength":1},"video_path":{"type":"string","minLength":1},
                                "markers":{"type":"object","minProperties":1,"maxProperties":16,
                                           "propertyNames":{"type":"string","minLength":1,"maxLength":55},
                                           "additionalProperties":{"type":"array","minItems":3,"maxItems":3,
                                           "items":{"type":"integer","minimum":0,"maximum":255}}},
                                "tolerance":{"type":"integer","minimum":0,"maximum":100}}})

BLENDER_OPERATIONS["animation.animate_chain_from_movie_tracks"] = DccOperation(
    key="animation.animate_chain_from_movie_tracks",label="Animate a connected bone chain from movie tracks",
    function="blender_tools.creator_assets.animate_chain_from_movie_tracks",mutates_project=True,
    description="Retarget in-plane joint motion from ordered tracked points to rotation keys on a neutral Blender FK chain. "
                "Use N+1 synchronized tracks for N consecutive bones, in parent-to-child order.",
    required=("clip_name","track_names","rig_name","bone_names"),optional={"plane":"XY"},
    input_schema={"type":"object","required":["clip_name","track_names","rig_name","bone_names"],"additionalProperties":False,
                  "properties":{"clip_name":{"type":"string","minLength":1},"rig_name":{"type":"string","minLength":1},
                                "track_names":{"type":"array","items":{"type":"string"},"uniqueItems":True,"minItems":2,"maxItems":33},
                                "bone_names":{"type":"array","items":{"type":"string"},"uniqueItems":True,"minItems":1,"maxItems":32},
                                "plane":{"enum":["XY","XZ","YZ"]}}})

BLENDER_OPERATIONS["animation.animate_from_video_marker"] = DccOperation(
    key="animation.animate_from_video_marker", label="Animate from a visible video marker",
    description="Track one uniquely colored marker in a local video and key the target object's XZ translation. "
                "Use an unparented editable object without previous animation. Discontinuous or ambiguous tracks stop before editing.",
    function="ai_studio.blender.generated.animate_from_video_marker", mutates_project=True,
    required=("video_path","object_name","marker_rgb"), optional={"tolerance":40,"units_per_frame_width":1.0},
    input_schema={"type":"object","required":["video_path","object_name","marker_rgb"],"additionalProperties":False,
                  "properties":{"video_path":{"type":"string","minLength":1},"object_name":{"type":"string","minLength":1},
                                "marker_rgb":{"type":"array","minItems":3,"maxItems":3,"items":{"type":"integer","minimum":0,"maximum":255}},
                                "tolerance":{"type":"integer","minimum":0,"maximum":100},
                                "units_per_frame_width":{"type":"number","exclusiveMinimum":0}}})

BLENDER_OPERATIONS['rigging.inspect_skinning']=DccOperation(
    key='rigging.inspect_skinning',label='Blender Inspect Skinning',function='blender_tools.Rigging.skin_quality.inspect_skinning',
    optional={'armature_name':'','max_bones':128},input_schema={'type':'object','properties':{
        'armature_name':{'type':'string'},'max_bones':{'type':'integer','minimum':1,'maximum':2048}},'additionalProperties':False},
    context_read_safe=True,description='Read actual linked-mesh weight fingerprints, nonzero per-bone weight/vertex counts, bone use_deform flags, unweighted vertices and Armature modifier switches. Empty armature_name resolves the active armature or active mesh\'s unique rig. No poses, time, weights, mode or selection are changed. Bounded to 32 meshes, 500,000 vertices and two million assignments. Does not prove evaluated pose quality.')
_bone_rename_properties={
    'armature_name':{'type':'string'}, 'mode':{'enum':['flip_sides','explicit']},
    'name_map':{'type':['object','null'],'maxProperties':2048,'additionalProperties':{'type':'string','minLength':1}},
    'bone_names':{'type':['array','null'],'maxItems':2048,'uniqueItems':True,'items':{'type':'string','minLength':1}},
    'strip_digits':{'type':'boolean'},'selected_only':{'type':'boolean'}}
BLENDER_OPERATIONS['rigging.preview_bone_rename']=DccOperation(
    key='rigging.preview_bone_rename',label='Blender Preview Bone Rename',
    function='blender_tools.Rigging.bone_rename.preview_bone_rename',optional=_bone_rename_defaults,
    input_schema={'type':'object','properties':_bone_rename_properties,'additionalProperties':False},context_read_safe=True,
    description='Read-only preview of explicit name_map or flip_sides using Blender naming rules. Empty armature_name resolves the active armature; bone_names=null covers all its bones. Returns exact changes and context_fingerprint. Checks destination/group collisions, shared/linked data, weights, action ownership and native references. No rig rebuild, mode change or selection change.')
BLENDER_OPERATIONS['rigging.rename_bones']=DccOperation(
    key='rigging.rename_bones',label='Blender Rename Bones and Native Rig References',
    function='blender_tools.Rigging.bone_rename.rename_bones',required=('expected_context_fingerprint',),optional=_bone_rename_defaults,
    input_schema={'type':'object','required':['expected_context_fingerprint'],
        'properties':{**_bone_rename_properties,'expected_context_fingerprint':{'type':'string','minLength':1}},'additionalProperties':False},mutates_project=True,
    preview={'operation':'rigging.preview_bone_rename','fingerprint_parameter':'expected_context_fingerprint','result_path':'result.context_fingerprint'},
    inspection={'operation':'rigging.inspect_bones','params':{'armature_name':'armature_name'},'assertions':{'ok':{'equals':True}}},
    description='Apply the matching reviewed bone-rename preview. Two-phase native renames swap left/right or arbitrary explicit names while native vertex groups, Action paths and constraint/driver/bone-parent references follow physical bones. Audits exact weights, base geometry, rest/pose channels, keys and references; compares current-frame evaluated deformation and rolls back failed audits. Returns checkpoint_id for guarded undo. Custom strings/external files are not rewritten.')
BLENDER_OPERATIONS['rigging.inspect_bones']=DccOperation(
    key='rigging.inspect_bones',label='Blender Inspect Actual Rig Names',function='blender_tools.Rigging.bone_rename.inspect_bones',
    optional={'armature_name':''},input_schema={'type':'object','properties':{'armature_name':{'type':'string'}},'additionalProperties':False},
    context_read_safe=True,description='Read actual bone names, associated skinned meshes and a bounded native rig/weight/animation/reference state fingerprint. No names or scene state are edited.')
BLENDER_OPERATIONS['rigging.undo_bone_rename']=DccOperation(
    key='rigging.undo_bone_rename',label='Blender Undo Reviewed Bone Rename',function='blender_tools.Rigging.bone_rename.undo_bone_rename',
    required=('checkpoint_id',),input_schema={'type':'object','required':['checkpoint_id'],'properties':{'checkpoint_id':{'type':'string','minLength':1}},'additionalProperties':False},
    mutates_project=True,description='Revert a retained rename only when the same rig, weights, animation and references still match its post-edit checkpoint. Keeps 16 checkpoints in this host process. Returns a new redo_checkpoint_id. Never overwrites later rig edits.')


_duplicate_key_properties = {'object_name':{'type':'string','minLength':1},
    'destination_frame':{'type':['number','null'],'minimum':-1048574,'maximum':1048574},
    'mirror_value':{'type':['number','null']}}
_duplicate_key_defaults = {'destination_frame':None,'mirror_value':None}
_shape_driver_keys = ('source_object', 'source_key', 'target_object', 'target_key')
_shape_driver_properties = {key: {'type': 'string', 'minLength': 1, 'maxLength': 255} for key in _shape_driver_keys}
for _role, _verb, _description in (
    ('preview', 'Preview', 'Read the exact two relative shape keys, their identities, slider range and animation ownership. No changes.'),
    ('inspect', 'Inspect', 'Read the native cross-object driver binding and current evaluated destination value without changing sliders.'),
):
    BLENDER_OPERATIONS[f'animation.{_role}_shape_key_driver'] = DccOperation(
        key=f'animation.{_role}_shape_key_driver', label=f'Blender {_verb} Cross-Object Shape Key Driver',
        function=f'blender_tools.shape_key_driver.{_role}_shape_key_driver', required=_shape_driver_keys,
        context_read_safe=True, input_schema={'type':'object', 'required':list(_shape_driver_keys),
            'properties':_shape_driver_properties, 'additionalProperties':False}, description=_description)
BLENDER_OPERATIONS['animation.link_shape_key_driver'] = DccOperation(
    key='animation.link_shape_key_driver', label='Blender Link Cross-Object Shape Key Driver',
    function='blender_tools.shape_key_driver.link_shape_key_driver',
    required=(*_shape_driver_keys, 'expected_context_fingerprint'), mutates_project=True,
    input_schema={'type':'object', 'required':[*_shape_driver_keys, 'expected_context_fingerprint'],
                  'properties':{**_shape_driver_properties, 'expected_context_fingerprint':{'type':'string', 'minLength':1}},
                  'additionalProperties':False},
    literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.shape_key_driver_request',
                      'target_parameter':'target_object','existing_target':True},
    preview={'operation':'animation.preview_shape_key_driver','require_plan_binding':True,'prepare_in_plan':True,
             'result_path':'result.context_fingerprint','identity_parameters':list(_shape_driver_keys)},
    inspection={'operation':'animation.inspect_shape_key_driver','params':{key:key for key in _shape_driver_keys},
                'assertions':{'exact_native_link':{'equals':True},'current_values_match':{'equals':True}}},
    description='Keep the source shape-key slider manually editable and link just the exact destination key to it one-to-one. Use a native Key target with no intermediary property. Do not replace drivers, change selection, move sliders, or save. Verify current evaluated values after wiring.')
_cache_phase_keys = ('phases','cache_start','period','scene_start')
BLENDER_OPERATIONS['animation.inspect_cache_phases'] = DccOperation(
    key='animation.inspect_cache_phases',label='Blender Inspect Alembic Playback Phases',
    function='blender_tools.cache_phase.inspect_cache_phases',required=_cache_phase_keys,context_read_safe=True,
    description='Read per-object Alembic cache bindings, loop drivers, and playback phase fingerprints without changing the scene.')
BLENDER_OPERATIONS['animation.apply_cache_phases'] = DccOperation(
    key='animation.apply_cache_phases',label='Blender Apply Independent Alembic Playback Phases',
    function='blender_tools.cache_phase.apply_cache_phases',required=(*_cache_phase_keys,'expected_context_fingerprint'),
    mutates_project=True,
    literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.cache_phase_request',
                      'target_parameter':'phases','target_mapping_keys':True,'existing_target':True},
    preview={'operation':'animation.inspect_cache_phases','require_plan_binding':True,'prepare_in_plan':True,
             'result_path':'result.context_fingerprint','identity_parameters':list(_cache_phase_keys)},
    inspection={'operation':'animation.inspect_cache_phases','params':{key:key for key in _cache_phase_keys},
                'assertions':{'matches':{'equals':True}}},
    description='Loop the shared Alembic mesh cache at an explicit period, giving named meshes independent frame offsets. Positive phase advances playback. Keep disk file and untargeted cache bindings unchanged.')
BLENDER_OPERATIONS['animation.inspect_mask_visibility_driver'] = DccOperation(
    key='animation.inspect_mask_visibility_driver', label='Blender Inspect Mask Visibility Driver',
    function='blender_tools.visibility_driver.inspect_mask_visibility_driver',
    required=('object_name','modifier_name'), optional={'inverted':False}, context_read_safe=True,
    description='Inspect the existing single Boolean property driver on a Mask modifier viewport toggle.')
BLENDER_OPERATIONS['animation.set_mask_visibility_driver'] = DccOperation(
    key='animation.set_mask_visibility_driver', label='Blender Set Mask Visibility Driver',
    function='blender_tools.visibility_driver.set_mask_visibility_driver',
    required=('object_name','modifier_name','expected_context_fingerprint'), optional={'inverted':False},
    mutates_project=True,
    preview={'operation':'animation.inspect_mask_visibility_driver','require_plan_binding':True,'prepare_in_plan':True,
             'result_path':'result.context_fingerprint','identity_parameters':['object_name','modifier_name']},
    literal_planning={'parser':'tech_connector.services.dcc_literal_request_service.mask_visibility_driver_request',
                      'target_parameter':'object_name','existing_target':True},
    inspection={'operation':'animation.inspect_mask_visibility_driver',
                'params':{'object_name':'object_name','modifier_name':'modifier_name','inverted':'inverted'},
                'assertions':{'matches':{'equals':True}}},
    description='Set direct or inverted Boolean viewport visibility on an existing Mask modifier driver without changing the source binding.')
BLENDER_OPERATIONS['animation.preview_key_duplicate'] = DccOperation(
    key='animation.preview_key_duplicate',label='Blender Preview Selected Key Duplication',
    function='blender_tools.animation.preview_keyframe_duplicate',required=('object_name',),optional=_duplicate_key_defaults,
    context_read_safe=True,input_schema={'type':'object','required':['object_name'],'properties':_duplicate_key_properties,'additionalProperties':False},
    description='Read exact active-Action slot selection and preview duplicating up to 64 selected keys/handles at destination_frame (null=current frame/subframe), optionally mirroring only copies around mirror_value. Reports collisions and context_fingerprint; no operators or edits. Keeps original keys/handles, unselected channels, selection and time.')
BLENDER_OPERATIONS['animation.duplicate_selected_keys'] = DccOperation(
    key='animation.duplicate_selected_keys',label='Blender Duplicate and Optionally Mirror Selected Keys',
    function='blender_tools.animation.duplicate_selected_keyframes',required=('object_name','expected_context_fingerprint'),
    optional=_duplicate_key_defaults,mutates_project=True,
    input_schema={'type':'object','required':['object_name','expected_context_fingerprint'],'properties':{
        **_duplicate_key_properties,'expected_context_fingerprint':{'type':'string','minLength':1}},'additionalProperties':False},
    preview={'operation':'animation.preview_key_duplicate','require_plan_binding':True,'prepare_in_plan':True,'fingerprint_parameter':'expected_context_fingerprint',
        'result_path':'result.context_fingerprint','identity_parameters':['object_name','destination_frame','mirror_value']},
    inspection={'operation':'animation.inspect_key_duplicate','params':{'object_name':'object_name'},
        'result_params':{'audit':'result.audit'},'per_stage':True,'assertions':{'ok':{'equals':True}}},
    invocation_contract={'common':'Duplicates only selected native active-Action keys/handles, translating the earliest copy to destination_frame (null=current time). Preserves original key data, unselected channels, Action/slot, frame and selection. Audits actual keys/handles, rolls back on failure, retains bounded guarded undo. No context-dependent operators.',
        'variants':[{'when':{'properties':{'mirror_value':{'type':'null'}}},'effect':'Copies keys and handles without mirroring their values.'},
            {'when':{'properties':{'mirror_value':{'type':'number'}}},'effect':'Also mirrors only the duplicated values AND Bezier handles around the specified mirror_value, preserving their frame offsets and key metadata.'}]},
    description='In one guarded native operation, duplicate selected animation keys and optionally mirror ONLY the copies and their Bezier handles around mirror_value. Set mirror_value to the requested center; null copies without mirroring. Uses this object bound Action slot across Blender versions. Earliest pasted key starts at destination_frame, null=current frame/subframe. Preserves original keys/handles, unselected channels, selection/time; refuses collisions, shared Actions, drivers/NLA and automatic-handle changes. Actual native readback, rollback, compressed undo/redo checkpoints (8 entries, 16 MiB total). At most 64 selected and 50,000 total keys; no operators.')
for _insert in (False, True):
    _name = 'insert_selected_channels' if _insert else 'preview_channel_insert'
    _fields = {'object_name': {'type':'string','minLength':1}}
    if _insert:
        _fields['expected_context_fingerprint']={'type':'string','pattern':'^[0-9a-f]{64}$'}
    BLENDER_OPERATIONS['animation.'+_name] = DccOperation(
        key='animation.'+_name,label='Blender '+_name.replace('_',' ').title(),
        function='blender_tools.animation.'+_name,required=tuple(_fields),
        context_read_safe=not _insert,mutates_project=_insert,
        input_schema={'type':'object','required':list(_fields),'properties':_fields,'additionalProperties':False},
        preview={'operation':'animation.preview_channel_insert','prepare_in_plan':True,'require_plan_binding':True,
                 'fingerprint_parameter':'expected_context_fingerprint','result_path':'result.context_fingerprint',
                 'identity_parameters':['object_name']} if _insert else {},
        inspection={'operation':'animation.inspect_key_duplicate','params':{'object_name':'object_name'},
                    'result_params':{'audit':'result.audit'},'per_stage':True,'assertions':{'ok':{'equals':True}}} if _insert else {},
        description=('Insert current values as keys' if _insert else 'Preview key insertion')+
                    ' on selected editable animation channels of the active object at current time. Refuses existing keys and shared Actions.')
BLENDER_OPERATIONS['animation.inspect_key_duplicate'] = DccOperation(
    key='animation.inspect_key_duplicate',label='Blender Inspect Duplicated Animation Keys',
    function='blender_tools.animation.inspect_keyframe_duplicate',required=('object_name','audit'),
    input_schema={'type':'object','required':['object_name','audit'],'properties':{'object_name':{'type':'string','minLength':1},'audit':{'type':'object'}},'additionalProperties':False},
    description='Compare actual native Action/slot, all key/handle metadata and original context against the audit returned by the exact duplicate operation. The controller binds that actual result; no guessed audit, no edits.')
BLENDER_OPERATIONS['animation.undo_key_duplicate'] = DccOperation(
    key='animation.undo_key_duplicate',label='Blender Undo or Redo Reviewed Key Duplication',
    function='blender_tools.animation.undo_keyframe_duplicate',required=('checkpoint_id',),mutates_project=True,
    input_schema={'type':'object','required':['checkpoint_id'],'properties':{'checkpoint_id':{'type':'string','minLength':1}},'additionalProperties':False},
    description='Restore a retained key-duplication checkpoint only when the same Action/slot and exact key/handle state still match. Preserves current scene selection/time. Returns redo_checkpoint_id. Keeps 8 checkpoints with a 16 MiB compressed memory budget; never overwrites later animation edits.')


HOUDINI_OPERATIONS: dict[str, DccOperation] = {
    "scene.select": DccOperation(
        key="scene.select",
        label="Houdini Select Nodes",
        function="houdini_tools.operations.scene_select",
        required=("nodes",),
        optional={"replace": True},
        mutates_project=True,
        description="Select one or more nodes in the Houdini scene by name or path.",
    ),
    "scene.list": DccOperation(
        key="scene.list",
        label="Houdini List Scene",
        function="houdini_tools.operations.scene_list",
        optional={"network": "/obj"},
        description="List nodes in the Houdini scene under a given network path.",
    ),
    "node.create": DccOperation(
        key="node.create",
        label="Houdini Create Node",
        function="houdini_tools.operations.node_create",
        required=("node_type",),
        optional={"parent": "/obj", "name": ""},
        mutates_project=True,
        description="Create a Houdini node of a given type inside a network.",
    ),
    "node.inspect_parameter": DccOperation(
        key="node.inspect_parameter", label="Inspect Houdini parameter",
        function="houdini_tools.operations.inspect_parameter", required=("node_path","parm_name"),
        context_read_safe=True,description="Read back the evaluated parameter at an absolute path."),
    "node.inspect_connection": DccOperation(
        key="node.inspect_connection", label="Inspect Houdini wiring",
        function="houdini_tools.operations.inspect_connection", required=("source_path","destination_path"),
        optional={"output_index":0,"input_index":0},context_read_safe=True,
        description="Check both ends and port indices of a Houdini wire."),
    "node.set_parm": DccOperation(
        key="node.set_parm",
        inspection={"operation":"node.inspect_parameter","params":{"node_path":"node_path","parm_name":"parm_name"},
                    "required_checks":["value"],"checks":{"node_path":"node_path","parm_name":"parm_name","value":"value"}},
        label="Houdini Set Parameter",
        function="houdini_tools.operations.node_set_parm",
        required=("node_path", "parm_name", "value"),
        mutates_project=True,
        description="Set a parameter value on a Houdini node.",
    ),
    "node.connect": DccOperation(
        key="node.connect",
        inspection={"operation":"node.inspect_connection",
                    "params":{k:k for k in ("source_path","destination_path","input_index","output_index")},
                    "parameter_defaults":{"output_index":0,"input_index":0},
                    "checks":{"source_path":"source_path","destination_path":"destination_path",
                              "output_index":"output_index","input_index":"input_index"},
                    "assertions":{"connected":{"equals":True}}},
        label="Houdini Connect Nodes",
        function="houdini_tools.operations.node_connect",
        required=("source_path", "destination_path"),
        optional={"output_index": 0, "input_index": 0},
        mutates_project=True,
        description="Connect the output of one Houdini node to the input of another.",
    ),
    "geometry.import": DccOperation(
        key="geometry.import",
        label="Houdini Import Geometry",
        function="houdini_tools.geometry.import_file",
        required=("filepath",),
        optional={"parent": "/obj", "name": "ai_import"},
        mutates_project=True,
        description="Import a geometry file (OBJ, FBX, USD) into the Houdini scene.",
    ),
    "geometry.export": DccOperation(
        key="geometry.export",
        label="Houdini Export Geometry",
        function="houdini_tools.geometry.export_file",
        required=("node_path", "filepath"),
        optional={"frame": 1},
        mutates_project=True,
        description="Export geometry from a Houdini SOP node to a file.",
    ),
    "render.submit": DccOperation(
        key="render.submit",
        label="Houdini Render Submit",
        function="houdini_tools.render.submit",
        required=("rop_path",),
        optional={"start_frame": 1, "end_frame": 100, "step": 1},
        mutates_project=True,
        description="Submit a render through a Houdini ROP node.",
    ),
    "simulation.run": DccOperation(
        key="simulation.run",
        label="Houdini Run Simulation",
        function="houdini_tools.simulation.run",
        required=("dop_network_path",),
        optional={"start_frame": 1, "end_frame": 100, "substeps": 1},
        mutates_project=True,
        description="Run a DOP simulation in Houdini for the specified frame range.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Houdini Create Material",
        function="houdini_tools.operations.material_create",
        required=("material_name",),
        optional={"shader_type": "principledshader", "network": "/mat"},
        mutates_project=True,
        description="Create a material in the Houdini /mat network.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Houdini Assign Material",
        function="houdini_tools.operations.material_assign",
        required=("node_path", "material_path"),
        mutates_project=True,
        description="Assign a material to a Houdini geometry node.",
    ),
    "usd.export": DccOperation(
        key="usd.export",
        label="Houdini USD Export",
        function="houdini_tools.usd.export",
        required=("filepath",),
        optional={"node_path": "/obj", "frame_range": None},
        mutates_project=True,
        description="Export the Houdini scene or selected network as a USD file.",
    ),
    "workflow.inspect_procedural_fx": DccOperation(
        key="workflow.inspect_procedural_fx",
        label="Houdini Inspect Procedural FX Workflow",
        function="houdini_tools.validation.inspect_procedural_fx",
        required=("source_node", "transform_node", "dop_network_path", "usd_path"),
        optional={"start_frame": 1, "end_frame": 24},
        description="Read back SOP topology, simulation range, bounds, and exported USD composition.",
    ),
    "api.call": DccOperation(
        key="api.call",
        label="Houdini API Call",
        function="houdini_tools.operations.api_call",
        required=("function",),
        optional={"args": [], "kwargs": {}},
        input_schema={"type":"object","required":["function"],"properties":{
            "function":{"type":"string","minLength":1,"description":"One actual qualified hou/Python callable path, not a script descriptor or retained object."},
            "args":{"type":"array"},"kwargs":{"type":"object"}},"additionalProperties":False},
        mutates_project=True,
        description="Call a Houdini Python hou API function with explicit args/kwargs.",
    ),
    "script.run": DccOperation(
        key="script.run",
        label="Houdini Run Script",
        function="houdini_tools.operations.script_run",
        required=("code",),
        mutates_project=True,
        script_globals=("hou",),
        description="Run explicit Houdini Python code (hou module) through the direct bridge.",
    ),
}

MOTIONBUILDER_OPERATIONS: dict[str, DccOperation] = {
    "character.create_character": DccOperation(
        key="character.create_character",
        label="MotionBuilder Create Character",
        function="motionbuilder_tools.character.create_character",
        required=("character_name",),
        optional={"definition_file": ""},
        mutates_project=True,
        description="Define and characterize a skeletal rig in MotionBuilder.",
    ),
    "character.plot_animation": DccOperation(
        key="character.plot_animation",
        label="MotionBuilder Plot Animation",
        function="motionbuilder_tools.character.plot_animation",
        required=("character_name",),
        optional={"plot_to_rig": True, "fps": 30},
        mutates_project=True,
        description="Plot animation to Control Rig or Skeleton.",
    ),
    "character.inspect": DccOperation(
        key="character.inspect",
        label="MotionBuilder Inspect Character",
        function="motionbuilder_tools.io.inspect_character",
        required=("character_name",),
        mutates_project=False,
        description="Read back characterization, take range, skeleton count, and plotted transform curves.",
    ),
    "io.import_fbx": DccOperation(
        key="io.import_fbx",
        label="MotionBuilder Import FBX",
        function="motionbuilder_tools.io.import_fbx",
        required=("filepath",),
        optional={"merge": True},
        mutates_project=True,
        description="Import/merge FBX file into the active MotionBuilder scene.",
    ),
    "io.export_fbx": DccOperation(
        key="io.export_fbx",
        label="MotionBuilder Export FBX",
        function="motionbuilder_tools.io.export_fbx",
        required=("filepath",),
        optional={"selected_only": False},
        mutates_project=True,
        description="Export the active MotionBuilder scene/selection to FBX.",
    ),
}

UNITY_OPERATIONS: dict[str, DccOperation] = {
    "assets.import_fbx": DccOperation(
        key="assets.import_fbx",
        label="Unity Import FBX",
        function="unity.command.assets.import_fbx",
        required=("filepath",),
        optional={
            "destination_path": "Assets/Models/TC_WorkflowAsset.fbx",
            "instantiate": True,
            "gameobject_name": "TC_WorkflowAsset",
        },
        mutates_project=True,
        description="Import an FBX mesh or animation asset into the Unity project.",
    ),
    "prefab.create": DccOperation(
        key="prefab.create",
        label="Unity Create Prefab",
        function="unity.command.prefab.create",
        required=("gameobject_name",),
        optional={"destination_path": "Assets/Prefabs/TC_WorkflowAsset.prefab"},
        mutates_project=True,
        description="Create a prefab asset from a GameObject in the Unity scene.",
    ),
    "material.create": DccOperation(
        key="material.create",
        label="Unity Create Material",
        function="unity.command.material.create",
        required=("material_name",),
        optional={"shader_name": "Standard", "destination_path": "Assets/Materials/TC_WorkflowMaterial.mat"},
        mutates_project=True,
        description="Create a material asset in the Unity project.",
    ),
    "material.assign": DccOperation(
        key="material.assign",
        label="Unity Assign Material",
        function="unity.command.material.assign",
        required=("gameobject_name", "material_path"),
        mutates_project=True,
        description="Assign a material asset to every Renderer below a scene GameObject.",
    ),
    "scene.add_prefab": DccOperation(
        key="scene.add_prefab",
        label="Unity Add Prefab to Scene",
        function="unity.command.scene.add_prefab",
        required=("prefab_path",),
        optional={"position": (0.0, 0.0, 0.0), "instance_name": "TC_WorkflowInstance"},
        mutates_project=True,
        description="Instantiate a prefab asset in the active Unity scene.",
    ),
    "workflow.inspect_prefab_asset": DccOperation(
        key="workflow.inspect_prefab_asset",
        label="Unity Inspect Prefab Workflow",
        function="unity.command.workflow.inspect_prefab_asset",
        required=("model_path", "material_path", "prefab_path", "instance_name"),
        optional={"position": (0.0, 0.0, 0.0)},
        description="Read back imported assets, material bindings, prefab hierarchy, and scene transform.",
    ),
}


MAX_OPERATIONS: dict[str, DccOperation] = {
    "cinematics.sequence_ui": DccOperation(
        "cinematics.sequence_ui", "3ds Max Open Sequence Workspace",
        "max_tools.Cinematics.SequenceUI.sequence_utils.show_sequence_manager",
        description="Open the 3ds Max Sequence Workspace for camera, rig, range, and FBX export authoring.",
    ),
    "scene.list": DccOperation(
        "scene.list", "3ds Max List Scene", "max_tools.operations.scene_list",
        optional={"selected": False, "limit": 500},
        description="List scene nodes or the current selection through pymxs.",
    ),
    "scene.select": DccOperation(
        "scene.select", "3ds Max Select Nodes", "max_tools.operations.scene_select",
        required=("nodes",), optional={"replace": True}, mutates_project=True,
        description="Select named 3ds Max scene nodes through pymxs.",
    ),
    "scene.move": DccOperation(
        "scene.move", "3ds Max Move Nodes", "max_tools.operations.scene_move",
        required=("nodes", "translation"), optional={"relative": True}, mutates_project=True,
        description="Move named 3ds Max nodes by an absolute or relative translation.",
    ),
    "mesh.create_box": DccOperation(
        "mesh.create_box", "3ds Max Create Box", "max_tools.operations.mesh_create_box",
        optional={"name": "Box", "size": (1.0, 1.0, 1.0)}, mutates_project=True,
        description="Create a named box primitive with explicit dimensions in 3ds Max.",
    ),
    "mesh.apply_modifier": DccOperation(
        "mesh.apply_modifier", "3ds Max Apply Modifier", "max_tools.operations.mesh_apply_modifier",
        required=("node", "modifier"), optional={"parameters": {}}, mutates_project=True,
        description="Apply and configure a modifier on a named 3ds Max node.",
    ),
    "material.create": DccOperation(
        "material.create", "3ds Max Create Material", "max_tools.operations.material_create",
        required=("material_name",), optional={"color": None}, mutates_project=True,
        description="Create a named 3ds Max material with an optional base color.",
    ),
    "material.assign": DccOperation(
        "material.assign", "3ds Max Assign Material", "max_tools.operations.material_assign",
        required=("material_name", "nodes"), mutates_project=True,
        description="Assign a named material to one or more 3ds Max nodes.",
    ),
    "io.import": DccOperation(
        "io.import", "3ds Max Import Scene", "max_tools.operations.io_import",
        required=("filepath",), mutates_project=True,
        description="Import a supported scene or asset file into 3ds Max.",
    ),
    "io.export": DccOperation(
        "io.export", "3ds Max Export Scene", "max_tools.operations.io_export",
        required=("filepath",), optional={"selected_only": False}, mutates_project=True,
        description="Export the 3ds Max scene or selection to an explicit path.",
    ),
    "animation.set_key": DccOperation(
        "animation.set_key", "3ds Max Set Key", "max_tools.operations.animation_set_key",
        required=("node", "attribute", "frame", "value"), mutates_project=True,
        description="Set one animated attribute value on a 3ds Max node at a frame.",
    ),
    "workflow.inspect_modifier_asset": DccOperation(
        "workflow.inspect_modifier_asset", "3ds Max Inspect Modifier Asset",
        "max_tools.operations.workflow_inspect_modifier_asset",
        required=(
            "node", "modifier", "material_name", "animation_attribute",
            "animation_frame", "animation_value", "export_path",
        ),
        optional={"modifier_parameters": {}},
        description="Read back modifier parameters, material assignment, animation, and exported artifact.",
    ),
    "api.call": DccOperation(
        "api.call", "3ds Max API Call", "max_tools.operations.api_call",
        required=("function",), optional={"args": [], "kwargs": {}}, mutates_project=True,
        input_schema={"type":"object","required":["function"],"properties":{
            "function":{"type":"string","minLength":1,"description":"One actual qualified pymxs/Python callable path, not a script descriptor or retained object."},
            "args":{"type":"array"},"kwargs":{"type":"object"}},"additionalProperties":False},
        description="Call an explicit verified pymxs or 3ds Max Python API function.",
    ),
    "script.run": DccOperation(
        "script.run", "3ds Max Run Python", "max_tools.operations.script_run",
        required=("code",), mutates_project=True,
        script_globals=("pymxs",),
        description="Run an explicit Python script inside the connected 3ds Max process.",
    ),
}


PHOTOSHOP_OPERATIONS: dict[str, DccOperation] = {
    "document.info": DccOperation("document.info", "Photoshop Document Info", "photoshop.command.document.info", description="Read active Photoshop document dimensions, mode, resolution, and state."),
    "document.path": DccOperation("document.path", "Photoshop Document Path", "photoshop.command.document.path", description="Read the saved path of the active Photoshop document."),
    "document.name": DccOperation("document.name", "Photoshop Document Name", "photoshop.command.document.name", description="Read the active Photoshop document name."),
    "layer.list": DccOperation("layer.list", "Photoshop List Layers", "photoshop.command.layer.list", description="List layers and groups in the active Photoshop document."),
    "selection.info": DccOperation("selection.info", "Photoshop Selection Info", "photoshop.command.selection.info", description="Read the active Photoshop pixel selection bounds and availability."),
    "document.batch_play": DccOperation(
        "document.batch_play", "Photoshop BatchPlay", "photoshop.command.batch_play",
        required=("descriptor",), mutates_project=True,
        description="Execute one explicit UXP batchPlay descriptor through the installed Photoshop bridge.",
    ),
}


GIMP_OPERATIONS: dict[str, DccOperation] = {
    "image.convert_batch": DccOperation(
        "image.convert_batch", "GIMP Convert Images", "gimp.command.convert_image_format_batch",
        required=("files",), optional={"target_format": "tga"}, mutates_project=True,
        description="Batch-convert explicit image files to a selected output format in GIMP.",
    ),
    "texture.pack_pbr": DccOperation(
        "texture.pack_pbr", "GIMP Pack PBR Channels", "gimp.command.pack_pbr_channels",
        required=("roughness_path", "metallic_path", "ao_path", "output_path"), mutates_project=True,
        description="Pack roughness, metallic, and ambient-occlusion images into a PBR channel texture.",
    ),
    "script.run": DccOperation(
        "script.run", "GIMP Run Python-Fu", "gimp.command.script_run",
        required=("code",), mutates_project=True,
        description="Run an explicit Python-Fu script inside the connected GIMP process.",
    ),
}


GODOT_OPERATIONS: dict[str, DccOperation] = {
    "scene.snapshot": DccOperation(
        "scene.snapshot", "Godot Scene Snapshot", "godot.command.scene.snapshot",
        optional={"selected_only": False, "limit": 500},
        description="Read the active Godot scene tree and Node3D transforms.",
    ),
    "scene.list_nodes": DccOperation(
        "scene.list_nodes", "Godot List Nodes", "godot.command.scene.list_nodes",
        optional={"selected_only": False, "limit": 500},
        description="List nodes in the active Godot scene.",
    ),
    "scene.select_node": DccOperation(
        "scene.select_node", "Godot Select Node", "godot.command.scene.select_node",
        required=("node_path",), mutates_project=True,
        description="Select a node in the Godot editor by scene path.",
    ),
    "scene.create_node": DccOperation(
        "scene.create_node", "Godot Create Node", "godot.command.scene.create_node",
        optional={"type": "Node3D", "name": "TechConnectorNode", "parent_path": ""},
        mutates_project=True,
        description="Create an instantiable Godot Node type under the active scene.",
    ),
    "scene.set_transform": DccOperation(
        "scene.set_transform", "Godot Set Node Transform", "godot.command.scene.set_transform",
        required=("node_path",), optional={"position": None, "rotation_degrees": None, "scale": None},
        mutates_project=True,
        description="Set position, rotation, or scale on a Godot Node3D.",
    ),
    "scene.save": DccOperation(
        "scene.save", "Godot Save Scene", "godot.command.scene.save",
        mutates_project=True,
        description="Save the active Godot scene through the editor.",
    ),
    "workflow.inspect_scene_assembly": DccOperation(
        "workflow.inspect_scene_assembly",
        "Godot Inspect Scene Assembly",
        "godot.command.workflow.inspect_scene_assembly",
        optional={
            "node_path": "TC_WorkflowNode",
            "expected_type": "Node3D",
            "expected_position": [1.0, 2.0, 3.0],
        },
        description="Read back the saved scene, authored node type, and transform for workflow qualification.",
    ),
}


DESKTOP_OPERATIONS: dict[str, DccOperation] = {
    "window.inspect": DccOperation(
        key="window.inspect",
        label="Inspect Desktop Windows",
        function="tech_connector.services.desktop_window_service.inspect_desktop_windows",
        optional={
            "process_name": "",
            "title_query": "",
            "include_untitled": False,
            "limit": 100,
        },
        mutates_project=False,
        description="List visible OS windows, bounds, ownership, enabled state, and modal candidates without focusing or changing them.",
    ),
}


def figure_schema():
    """Portable character contract in metres, Z up, facing -Y."""
    schema = _blender_asset_schema()
    fields = schema["properties"]
    fields["name"]["pattern"] = r"^[A-Za-z][A-Za-z0-9_]{0,27}$"
    part = fields["parts"]["items"]
    part["properties"].pop("bevel")
    part["properties"]["shape"]["enum"] = [*_available_figure_shapes(), "box", "cylinder", "cone", "sphere", "torus"]
    return schema


def figure_inspection(reader):
    import copy
    result = copy.deepcopy(BLENDER_OPERATIONS["modeling.build_asset"].inspection)
    result["operation"] = reader
    return result


def _register_figures(registry, module, title):
    schema = figure_schema()
    writer, reader = "modeling.build_figure", "modeling.inspect_figure"
    registry[writer] = DccOperation(
        key=writer, label=title + " Create Editable Character or Creature",
        function=module + ".build_figure", required=("name", "materials", "parts"),
        input_schema=schema, mutates_project=True, inspection=figure_inspection(reader),
        invocation_contract={"creation_identity":["name"], "self_inspecting":True,
            "repeated_members":{"collection":"parts", "label":"name", "count":"count"},
            "assembly":{"authoring_verbs":["model","sculpt"], "part_subjects":["character","creature"],
                        "related_operations":[reader]}},
        description="Create a new editable static humanoid or four-legged creature with individually "
                    "shaded native parts. XYZ metres in the shared Z-up frame, front -Y. XYZ rotation "
                    "in degrees. Linear RGB, metallic, roughness, optional noise bump. No overwrite.")
    registry[reader] = DccOperation(
        key=reader, label=title + " Inspect Editable Figure", function=module + ".inspect_figure",
        required=("name",), context_read_safe=True,
        input_schema={"type":"object", "required":["name"], "additionalProperties":False,
                      "properties":{"name":schema["properties"]["name"]}},
        description="Measure saved figure topology, native transforms and material assignments.")


_register_figures(MAYA_OPERATIONS, "maya_tools.styled_figure", "Maya")
_register_figures(MAX_OPERATIONS, "max_tools.styled_figure", "3ds Max")


def _register_selection_reader(operations, package):
    writer = operations["scene.select"]
    field_name, = writer.required
    operations["scene.inspect_selection"] = DccOperation(
        "scene.inspect_selection", "Inspect selected targets", package + ".selection_readback.inspect_selection",
        required=writer.required, optional=dict(writer.optional), context_read_safe=True,
        description="Resolve unique target identities and inspect current membership. Count extra selections in replace mode.")
    operations[writer.key] = replace(writer, inspection={
        "operation": "scene.inspect_selection", "params": {field_name: field_name, "replace": "replace"},
        "parameter_defaults": dict(writer.optional),
        "checks": {"matched": {"parameter": field_name, "exact": True}},
        "assertions": {"unexpected_count": {"equals": 0}}})


_register_selection_reader(MAYA_OPERATIONS, "maya_tools")
_register_selection_reader(BLENDER_OPERATIONS, "blender_tools")
_register_selection_reader(MAX_OPERATIONS, "max_tools")
_register_selection_reader(HOUDINI_OPERATIONS, "houdini_tools")


def _register_translation_reader(operations, writer_key, key, function, target, *, derived=False):
    """Position checks need an independent pre-edit baseline to resolve relative movement."""
    def rows(schema):
        return {"type": "array", "minItems": 1, "items": schema}

    def vectors(width):
        return rows({"type": "array", "minItems": width, "maxItems": width, "items": {"type": "number"}})

    text = {"type": "string", "minLength": 1}
    fields = {"scene": text, "time": text, "positions": vectors(3), "basis": vectors(9),
              "identities": {**rows(text), "uniqueItems": True}}
    operations[key] = DccOperation(
        key, "Inspect World Positions", function, required=(target,), context_read_safe=True,
        input_schema={"type": "object", "required": [target], "additionalProperties": False,
                      "properties": {target: {**rows(text), "uniqueItems": True}}},
        invocation_contract={
            "result_fields": list(fields),
            "output_schema": {"type": "object", "required": list(fields),
                              "properties": fields, "additionalProperties": False},
        },
        description="Read ordered identities, world XYZ positions and nine linear basis values at the current scene/time.",
    )
    writer = operations[writer_key]
    operations[writer_key] = replace(writer, invocation_contract={
        **writer.invocation_contract, "translation_inspection": {
            "operation": key, "target_parameter": target, "derived_targets": derived,
        },
    })


_register_translation_reader(MAYA_OPERATIONS, "scene.move", "scene.inspect_positions",
                             "maya_tools.operation_readback.inspect_positions", "objects")
_register_translation_reader(MAYA_OPERATIONS, "pipeline.translate_imported_meshes", "pipeline.inspect_mesh_positions",
                             "maya_tools.operation_readback.inspect_mesh_positions", "objects", derived=True)
_register_translation_reader(MAX_OPERATIONS, "scene.move", "scene.inspect_positions",
                             "max_tools.operations.inspect_positions", "nodes")


def _register_write_readers(operations, module, definitions):
    """Bind live measurements to the original inputs, never to a mutation's receipt.

    Every verifier runs immediately after its write. Reconciliation can perform
    the same read without invoking the writer or enabling automatic replay.
    """
    for writer_key, key, function, inputs, identities, checks, assertions in definitions:
        writer = operations[writer_key]
        if not writer.mutates_project or writer.inspection:
            raise ValueError(f"Duplicate or invalid writer inspection for {writer_key}")
        params = inputs.split()
        required = tuple(k for k in params if k not in writer.optional)
        optional = {k: writer.optional[k] for k in params if k in writer.optional}
        fields = sorted(set(checks) | set(assertions))
        if key in operations:
            raise ValueError(f"Duplicate inspector {key}")
        operations[key] = DccOperation(
            key, "Inspect " + writer.label, module + "." + function,
            required=required, optional=optional, context_read_safe=True,
            input_schema=writer.input_schema if set(params) == set(writer.required) | set(writer.optional) else {},
            invocation_contract={"result_fields": fields},
            description=f"Read {', '.join(fields)} for {writer_key} from the exact reviewed targets.",
        )
        operations[writer_key] = replace(writer, inspection={
            "operation": key, "per_stage": True,
            "identity_params": identities.split(), "params": {k: k for k in params},
            "parameter_defaults": optional, "checks": checks,
            "assertions": {k: {"equals": v} for k, v in assertions.items()},
        })


_register_write_readers(MAYA_OPERATIONS, "maya_tools.Rigging.skin_repair", (
    ("rigging.repair_skin_from_poses", "rigging.inspect_pose_repair", "inspect_pose_repair",
     "mesh_name poses expected_context_fingerprint vertex_indices max_influences max_edge_stretch "
     "max_collapsed_fraction min_movement require_all_poses_pass", "mesh_name poses expected_context_fingerprint",
     {}, {"same_binding": True, "all_weights_match": True, "evaluated_geometry_matches": True}),
))

_register_write_readers(MAYA_OPERATIONS, "maya_tools.operation_readback", (
    ("maya.adjust_facial_control_rig", "maya.inspect_facial_controls", "inspect_facial_controls",
     "controls expression frame_range export_path", "controls", {},
     {"incorrect_keys": [], "time_preserved": True}),
    ("constraints.create", "constraints.inspect_created", "inspect_constraint",
     "constraint_type targets driven maintain_offset", "targets driven", {},
     {"targets_match": True, "weights_active": True, "offset_matches": True, "selection_matches": True}),
    ("scene.create_locator", "scene.inspect_locator", "inspect_locator", "name select", "name",
     {}, {"shape_type": "locator", "selection_matches": True}),
    ("scene.create_control", "scene.inspect_control", "inspect_control", "name select", "name",
     {"position": "position"}, {"is_circle": True, "selection_matches": True}),
    ("modeling.create_primitive", "modeling.inspect_primitive", "inspect_primitive", "name", "name",
     {"primitive_type": "primitive_type", "size": "size"}, {"dimensions_consistent": True, "has_faces": True}),
    ("animation.set_key", "animation.inspect_key", "inspect_key", "object_name attribute frame", "object_name",
     {"key_value": "value", "evaluated_value": "value"}, {}),
    ("material.create", "material.inspect_shader", "inspect_shader", "material_name color", "material_name",
     {"shader_type": "shader_type"}, {"color_matches": True, "has_surface": True}),
    ("material.set_color", "material.inspect_color", "inspect_shader", "material_name color", "material_name",
     {}, {"color_matches": True}),
    ("material.assign", "material.inspect_assignment", "inspect_material_assignment",
     "material_name objects", "material_name objects", {}, {"wrong_assignments": []}),
    ("skin.bind", "skin.inspect_binding", "inspect_skin_binding", "mesh influences", "mesh influences",
     {"maximum_influences": "maximum_influences"}, {"influences_match": True}),
    ("skin.add_influence", "skin.inspect_added_influence", "inspect_added_influence",
     "mesh influence", "mesh influence", {"minimum": "weight", "maximum": "weight"}, {}),
    ("skin.remove_influence", "skin.inspect_influence", "inspect_influence",
     "mesh influence", "mesh influence", {}, {"bound": False}),
    ("skin.set_weights", "skin.inspect_weights", "inspect_weights",
     "mesh influence components", "mesh influence components", {"minimum": "weight", "maximum": "weight"}, {}),
))

_register_write_readers(MAX_OPERATIONS, "max_tools.operations", (
    ("animation.set_key", "animation.inspect_key", "inspect_key", "node attribute frame", "node",
     {"value": "value"}, {}),
    ("material.create", "material.inspect_created", "inspect_material", "material_name color", "material_name",
     {}, {"standard": True, "color_matches": True}),
    ("mesh.create_box", "mesh.inspect_box", "inspect_box", "name", "name",
     {"size": "size"}, {"box": True}),
    ("mesh.apply_modifier", "mesh.inspect_modifier", "inspect_modifier", "node modifier parameters", "node",
     {"modifier": "modifier", "parameters": "parameters"}, {}),
    ("material.assign", "material.inspect_assignment", "inspect_assignment", "material_name nodes",
     "material_name nodes", {}, {"wrong_assignments": []}),
))

_register_write_readers(HOUDINI_OPERATIONS, "houdini_tools.operations", (
    ("node.create", "node.inspect_created", "inspect_created_node", "parent name", "name",
     {"name": "name", "node_type": "node_type"}, {}),
    ("material.create", "material.inspect_shader", "inspect_material", "network material_name", "material_name",
     {"name": "material_name", "shader_type": "shader_type"}, {}),
    ("material.assign", "material.inspect_assignment", "inspect_material_assignment",
     "node_path material_path", "node_path material_path", {"node_path": "node_path", "value": "material_path"}, {}),
    ("geometry.import", "geometry.inspect_file", "inspect_file_geometry", "parent name filepath", "filepath",
     {}, {"source_matches": True, "geometry_loaded": True}),
))

_register_write_readers(MOTIONBUILDER_OPERATIONS, "motionbuilder_tools.character", (
    ("character.create_character", "character.inspect_slots", "inspect_character_slots",
     "character_name definition_file", "character_name", {}, {"characterized": True, "incorrect_slots": []}),
))

_register_write_readers(BLENDER_OPERATIONS, "blender_tools.Rigging.rigging_host_adapter", (
    ("rigging.build_control_rig_from_import", "rigging.inspect_imported_controls", "inspect_imported_controls",
     "armatures set_t_pose ik_fk_blend", "armatures", {}, {"control_errors": [], "pose_errors": []}),
))

_register_write_readers(BLENDER_OPERATIONS, "blender_tools.animation", (
    ("animation.bake", "animation.inspect_baked_motion", "inspect_baked_motion",
     "start_frame end_frame only_selected object_names sample_step tolerance", "object_names", {},
     {"matrix_errors": 0, "independent_actions": True}),
    ("blender.clean_animation", "blender.inspect_trimmed_action", "inspect_trimmed_action",
     "armature action frame_range cleanup", "armature action", {},
     {"same_action_slot": True, "keys_match": True, "range_matches": True}),
))

_register_write_readers(BLENDER_OPERATIONS, "blender_tools.pipeline_transfer", (
    ("pipeline.process_meshes_for_transfer", "pipeline.inspect_transfer_meshes", "inspect_transfer_meshes",
     "objects clean_names apply_transforms lod_count ensure_material_slots create_collision bevel_width bevel_segments",
     "objects", {}, {"transfer_mismatches": [], "selection_restored": True}),
))

_register_write_readers(BLENDER_OPERATIONS, "blender_tools.creator_assets", (
    ("mesh.image_to_relief", "mesh.inspect_image_relief", "inspect_image_relief",
     "image_name object_name resolution depth alpha_threshold solid_thickness", "image_name object_name",
     {}, {"surface_errors": 0, "image_connected": True, "thickness_matches": True}),
    ("rigging.rig_mesh_chain", "rigging.inspect_mesh_chain", "inspect_mesh_chain", "mesh_name rig_name bone_count",
     "mesh_name rig_name", {"bone_count": "bone_count"}, {"bind_matches": True, "invalid_vertices": 0}),
    ("animation.animate_from_movie_track", "animation.inspect_marker_motion", "inspect_marker_motion",
     "clip_name track_name object_name units_per_frame_width", "clip_name track_name object_name",
     {}, {"motion_mismatches": 0}),
    ("animation.animate_chain_from_movie_tracks", "animation.inspect_tracked_chain", "inspect_tracked_chain",
     "clip_name track_names rig_name bone_names plane", "clip_name track_names rig_name bone_names",
     {}, {"motion_mismatches": 0}),
))

_register_write_readers(BLENDER_OPERATIONS, "ai_studio.blender.generated", (
    ("animation.track_video_markers", "animation.inspect_video_markers", "inspect_video_markers",
     "video_path clip_name markers tolerance", "video_path clip_name", {}, {"marker_mismatches": 0}),
    ("animation.animate_from_video_marker", "animation.inspect_video_motion", "inspect_video_motion",
     "video_path object_name marker_rgb tolerance units_per_frame_width", "video_path object_name",
     {}, {"motion_mismatches": 0}),
))

_register_write_readers(BLENDER_OPERATIONS, "blender_tools.undo_readback", (
    ("rigging.undo_shape_key_propagation", "rigging.inspect_restored_shapes", "inspect_restored_shapes",
     "checkpoint_id", "checkpoint_id", {}, {"coordinates_restored": True, "protected_unchanged": True}),
    ("rigging.undo_bone_rename", "rigging.inspect_restored_bones", "inspect_restored_bones",
     "checkpoint_id", "checkpoint_id", {}, {"rig_and_bindings_restored": True}),
    ("animation.undo_key_duplicate", "animation.inspect_restored_keys", "inspect_restored_keys",
     "checkpoint_id", "checkpoint_id", {}, {"same_action_slot": True, "curves_restored": True}),
))

_register_write_readers(SUBSTANCE_PAINTER_OPERATIONS, "substance_painter_tools.textures", (
    ("textures.export", "textures.inspect_exported", "inspect_exported_textures",
     "output_path preset_name resolution", "output_path", {"decoded_resolution": "resolution"},
     {"all_maps_match": True}),
))

_register_write_readers(GODOT_OPERATIONS, "godot.command", (
    ("scene.create_node", "scene.inspect_created_node", "scene.inspect_created_node", "parent_path name", "name",
     {"name": "name", "type": "type"}, {}),
    ("scene.select_node", "scene.inspect_selection", "scene.inspect_selection", "node_path", "node_path",
     {}, {"selected_alone": True}),
    ("scene.set_transform", "scene.inspect_transform", "scene.inspect_transform", "node_path", "node_path",
     {"position": "position", "rotation_degrees": "rotation_degrees", "scale": "scale"}, {}),
))

_register_write_readers(UNITY_OPERATIONS, "unity.command", (
    ("assets.import_fbx", "assets.inspect_import", "assets.inspect_import",
     "filepath destination_path instantiate gameobject_name", "filepath", {}, {"matches": True}),
    ("material.create", "material.inspect", "material.inspect", "material_name shader_name destination_path",
     "material_name", {}, {"matches": True}),
    ("material.assign", "material.inspect_assignment", "material.inspect_assignment", "gameobject_name material_path",
     "gameobject_name material_path", {}, {"matches": True}),
    ("prefab.create", "prefab.inspect_source", "prefab.inspect_source", "gameobject_name destination_path",
     "gameobject_name destination_path", {}, {"matches": True}),
    ("scene.add_prefab", "scene.inspect_instance", "scene.inspect_instance", "prefab_path instance_name position",
     "prefab_path", {}, {"matches": True}),
))

_register_write_readers(GIMP_OPERATIONS, "gimp.command", (
    ("image.convert_batch", "image.inspect_conversions", "inspect_conversions", "files target_format", "files",
     {"verified_files": {"parameter": "files", "normalize": "length"}}, {}),
    ("texture.pack_pbr", "texture.inspect_packed_channels", "inspect_packed_channels",
     "roughness_path metallic_path ao_path output_path", "output_path",
     {}, {"matched_channels": ["roughness", "metallic", "ao"]}),
))


# Bridge methods are already available for these hosts. Publish only the
# parameters their implementations actually consume, never session controls.
_SNAPSHOT_FIELDS = {
    "gimp": (),
    "substance_painter": ("include_materials", "limit"),
    "unity": ("selected_only", "include_geometry", "include_materials", "limit"),
    "houdini": ("selected_only", "include_geometry", "include_materials", "limit"),
    "motionbuilder": ("selected_only", "include_geometry", "include_materials", "limit"),
    "3dsmax": ("selected_only", "include_materials", "limit"),
}


def _bridge_reads(host):
    if host not in _SNAPSHOT_FIELDS:
        return {}
    defaults = {"include_geometry": False, "include_materials": True, "selected_only": False, "limit": 500}
    fields = {field:defaults[field] for field in _SNAPSHOT_FIELDS[host]}
    properties = {name:({"type":"integer","minimum":1,"maximum":2000}
                        if name == "limit" else {"type":"boolean"}) for name in fields}
    return {
        "session.info": DccOperation("session.info", "Session Info", "bridge.session_info",
            idempotent=True, context_read_safe=True, description="Read the connected application session metadata.",
            input_schema={"type":"object","properties":{},"additionalProperties":False}),
        "scene.snapshot": DccOperation("scene.snapshot", "Scene Snapshot", "bridge.get_scene_snapshot",
            optional=fields, idempotent=True, context_read_safe=True,
            input_schema={"type":"object","properties":properties,"additionalProperties":False},
            description={"gimp":"Read image dimensions, layers and visibility from the first open image.",
                         "substance_painter":"Read project texture sets and material assignments."}.get(
                             host, "Read the scene hierarchy and supported object properties without editing.")),
    }


def dcc_operation_registry(host: str) -> dict[str, Any]:
    """
        Return the authoritative operation registry for a supported host.
    :param host: host
    :return: result
    """
    normalized = str(host or "").strip().lower()
    if normalized == "tech_connector":
        from tech_connector.services.engine_editor_operation_service import editor_operation_registry
        return editor_operation_registry()
    if normalized == "unreal":
        try:
            from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS

            return dict(UNREAL_OPERATIONS)
        except Exception:
            return {}
    return {**_bridge_reads(normalized), **{
            "maya": MAYA_OPERATIONS,
            "blender": BLENDER_OPERATIONS,
            "substance_painter": SUBSTANCE_PAINTER_OPERATIONS,
            "houdini": HOUDINI_OPERATIONS,
            "motionbuilder": MOTIONBUILDER_OPERATIONS,
            "unity": UNITY_OPERATIONS,
            "3dsmax": MAX_OPERATIONS,
            "max": MAX_OPERATIONS,
            "photoshop": PHOTOSHOP_OPERATIONS,
            "gimp": GIMP_OPERATIONS,
            "godot": GODOT_OPERATIONS,
            "desktop": DESKTOP_OPERATIONS,
        }.get(normalized, {})}


def registered_dcc_operation(host: str, operation: str) -> Any | None:
    """
        Resolve an operation only when it exists in an authoritative registry.
    :param host: host
    :param operation: operation
    :return: result
    """
    key = str(operation or "").strip()
    if str(host or "").strip().lower() == "tech_connector":
        from tech_connector.services.engine_editor_operation_service import editor_operation_registry
        return editor_operation_registry(only=key).get(key)
    return dcc_operation_registry(host).get(key)


def normalize_inspection_expected(value: Any, normalizer: str = "") -> Any:
    """Apply only registered, declarative parameter-to-readback conversions."""
    if not normalizer:
        return value
    if normalizer == "rgba" and isinstance(value, (list, tuple)) and len(value) in {3, 4}:
        return list(value) + ([1.0] if len(value) == 3 else [])
    if normalizer == "length" and isinstance(value, (list, tuple)):
        return len(value)
    raise ValueError(f"Invalid value for inspection normalizer {normalizer!r}")


def dcc_receipt_inputs(host):
    """Opaque readback objects produced by writers, unlike public scalar IDs."""
    registry = dcc_operation_registry(host)
    fields = {}
    for writer in registry.values():
        inspection = writer.inspection or {}
        reader = registry.get(inspection.get("operation"))
        if not reader:
            continue
        properties = (reader.input_schema or {}).get("properties", {})
        for key in inspection.get("result_params") or {}:
            if key in reader.required and properties.get(key, {}).get("type") == "object":
                fields.setdefault(reader.key, set()).add(key)
    return fields


def validate_dcc_operation_arguments(host: str, operation: str, params: dict[str, Any], *,
                                     explicit_target: bool = False, allow_result_references: bool = True) -> list[str]:
    """Validate the catalog's literal parameter contract without importing a DCC."""
    import math

    registered = registered_dcc_operation(host, operation)
    if not isinstance(params, dict):
        return [f"{operation}: parameters must be an object."]
    if getattr(registered, "execution_mode", "") == "user_delegated":
        return [f"{operation} requires a user handoff in {host} and cannot be dispatched automatically."]
    if registered is None and operation != "native_api.transaction":
        return [f"Operation {operation!r} is not registered for host {host!r}."]
    from tech_connector.services.dcc_argument_schema_service import (
        declared_id_findings, dependent_length_findings, executable_argument_contract,
    )
    schema, contract = executable_argument_contract(host, registered) if registered else ({}, {})
    errors = list(contract.get("findings") or [])
    if registered and any(params.get(key) == {} for key in registered.required):
        for key in dcc_receipt_inputs(host).get(operation, ()):
            if params.get(key) == {}:
                errors.append(f"{operation}.{key}: expected a real upstream result, not an empty receipt.")
    if registered and not registered.input_schema:
        errors.extend(f"Missing required parameter: {key}" for key in registered.required
                      if key in params and params[key] in (None, ""))
    if operation=='native_api.transaction':
        from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS, has_native_readback, validate_native_transaction
        if host not in NATIVE_API_ROOTS:
            return [f"Native Python transactions are unavailable for host {host!r}."]
        try:
            steps=validate_native_transaction(host,params.get('steps'))
            if not has_native_readback(steps):
                errors.append("Native development needs a fresh host read after its final edit. "
                              "Check that read directly or use its $ref in a check.")
        except (TypeError,ValueError) as exc:errors.append(str(exc))
    if operation=='script.run' and registered is not None:
        import ast
        code=params.get('code')
        if not isinstance(code,str) or not code.strip():errors.append('script.run.code: supply complete Python source as a string')
        else:
            try:
                tree=ast.parse(code)
                if not tree.body:errors.append('script.run.code: source has no executable statements; return real Python newlines, not a comment containing literal \\n text')
                from tech_connector.services.dcc_script_scope_service import script_scope_findings
                errors.extend(script_scope_findings(code, getattr(registered, 'script_globals', None)))
            except (SyntaxError,ValueError) as exc:errors.append('script.run.code: invalid Python source: '+str(exc))
    def visit(value, spec, path):
        # An in-process object cannot cross the JSON bridge, including through a reference.
        if spec.get("x-tc-validation") == "native_object_required" and (
                value is not None or spec.get("type") != "null"):
            errors.append(f"{path}: requires a native application object, not a JSON value.")
            return
        # Canonical cross-action outputs are resolved immediately before execution.
        if isinstance(value, dict) and set(value) == {"from_action", "result_path"}:
            if path == operation:
                errors.append(f"{path}: bind upstream results to named parameters, not the entire argument object.")
            elif not all(isinstance(child, str) and child.strip() for child in value.values()):
                errors.append(f"{path}: from_action and result_path require nonblank strings.")
            return
        for combinator in ('anyOf','oneOf','allOf'):
            branches=spec.get(combinator)
            if not branches:continue
            matches=0
            for branch in branches:
                start=len(errors);visit(value,branch,path)
                matches+=len(errors)==start
                del errors[start:]
            if ((combinator=='anyOf' and matches==0) or (combinator=='oneOf' and
                    (matches == 0 or (matches > 1 and not has_reference(value))))
                    or (combinator=='allOf' and matches!=len(branches))):
                errors.append(f'{path}: does not satisfy {combinator}')
        kinds = spec.get("type")
        kinds = [kinds] if isinstance(kinds, str) else kinds or []
        predicates = {"object":lambda:isinstance(value,dict),"array":lambda:isinstance(value,(list,tuple)),
                      "string":lambda:isinstance(value,str),"boolean":lambda:isinstance(value,bool),
                      "integer":lambda:isinstance(value,int) and not isinstance(value,bool),
                      "number":lambda:isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value),
                      "null":lambda:value is None}
        if kinds and not any(predicates.get(kind,lambda:False)() for kind in kinds):
            errors.append(f"{path}: expected {' or '.join(kinds)}, got {type(value).__name__}")
            return
        if "enum" in spec and value not in spec["enum"]:
            errors.append(f"{path}: expected one of {spec['enum']!r}")
        if 'const' in spec and value!=spec['const']:
            errors.append(f'{path}: expected its declared constant')
        if isinstance(value,str):
            if len(value)<spec.get('minLength',0) or len(value)>spec.get('maxLength',float('inf')):
                errors.append(f'{path}: string length is outside its declared bounds')
            if 'pattern' in spec and not re.search(spec['pattern'],value):
                guide = str(spec.get("description") or "")[:320]
                errors.append(f'{path}: string does not match its declared pattern' + (f". {guide}" if guide else ""))
        if isinstance(value,dict):
            properties = spec.get("properties") or {}
            errors.extend(dependent_length_findings(value, spec, path))
            if "x-id-references" in spec:
                errors.extend(declared_id_findings(value, spec, path))
            if len(value)<spec.get('minProperties',0) or len(value)>spec.get('maxProperties',float('inf')):
                errors.append(f'{path}: object size is outside its declared bounds')
            for key in spec.get("required") or []:
                if key not in value:
                    errors.append(f"{path}.{key}: required parameter is missing")
            if spec.get("additionalProperties") is False:
                errors.extend(f"{path}.{key}: unknown parameter" for key in value.keys()-properties.keys())
            for key, child in value.items():
                if key in properties:
                    visit(child,properties[key],path+"."+key)
                elif isinstance(spec.get('additionalProperties'),dict):
                    visit(child,spec['additionalProperties'],path+'.'+key)
        if isinstance(value,(list,tuple)):
            if len(value) < spec.get("minItems",0) or len(value) > spec.get("maxItems",float('inf')):
                errors.append(f"{path}: array length is outside its declared bounds")
            if spec.get('uniqueItems') and len({json.dumps(v,sort_keys=True,default=str) for v in value})!=len(value):
                errors.append(f'{path}: array items must be unique')
            for index, child in enumerate(value):
                visit(child,spec.get("items") or {},f"{path}[{index}]")
        if isinstance(value,(float,int)) and not isinstance(value,bool):
            for key, invalid in (("minimum",lambda x:value<x),("maximum",lambda x:value>x),
                                 ("exclusiveMinimum",lambda x:value<=x),("exclusiveMaximum",lambda x:value>=x)):
                if key in spec and invalid(spec[key]):
                    errors.append(f"{path}: violates {key}={spec[key]}")
    def has_reference(value):
        if isinstance(value, dict):
            return set(value) == {"from_action", "result_path"} or any(has_reference(v) for v in value.values())
        return isinstance(value, (list, tuple)) and any(has_reference(v) for v in value)

    if explicit_target:
        def check_identifiers(value, field, path):
            if isinstance(value, dict):
                for key, child in value.items():
                    check_identifiers(child, str(key), f"{path}.{key}")
            elif isinstance(value, (list, tuple)):
                for i, child in enumerate(value):
                    check_identifiers(child, field, f"{path}[{i}]")
            elif isinstance(value, str) and re.search(
                    r"(?:^|_)(?:name|path|id|target|mesh|asset|object|bone|joint|node|actor|material|component|directory)s?$",
                    field, re.I):
                if re.fullmatch(r"(?:\.{3}|tbd|replace[_ ]me|<[^<>]+>|\{[A-Z_]+\})", value.strip(), re.I) or re.search(
                        r"[/\\](?:<[^<>]+>|\{[A-Z_]+\})(?:[/\\]|$)", value):
                    errors.append(f"{path}: unresolved target placeholder. Inspect the host or bind an earlier result.")
        check_identifiers(params, "", operation)

    if schema:
        visit(params, schema, operation)
        deferred = has_reference(params)
        if deferred and not allow_result_references:
            errors.append(f"{operation}: resolve upstream result references before calling the host.")
        elif not errors and (registered.input_schema or any(
                set(field) & {"anyOf", "oneOf", "allOf", "not", "items", "prefixItems", "properties"}
                for field in schema.get("properties", {}).values())):
            # Host SDK callers may supply tuples for JSON arrays. Check the transport
            # representation against the entire declared schema, including local refs.
            from jsonschema import Draft202012Validator
            from referencing import Registry
            from referencing.exceptions import Unresolvable
            try:
                literal = json.loads(json.dumps(params, allow_nan=False))
                from tech_connector.services.dcc_argument_schema_service import deferred_input_validator
                validator = deferred_input_validator() if deferred else Draft202012Validator
                finding = next(validator(schema, registry=Registry()).iter_errors(literal), None)
                if finding:
                    errors.append(f"{operation}{finding.json_path[1:]}: violates the declared {finding.validator} constraint. "
                                  f"{finding.message[:320]}")
            except (TypeError, ValueError, Unresolvable) as exc:
                errors.append(f"{operation}: cannot validate the literal input contract ({type(exc).__name__}).")
    if (operation in ("modeling.build_figure", "editor.build_figure") and not errors
            and not has_reference(params)):
        from blender_tools.asset_assembly import validate_asset
        try:
            if host == "maya":
                from maya_tools.styled_figure import validate_figure
                validate_figure(**params)
            elif host in ("3dsmax", "max"):
                from max_tools.styled_figure import validate_figure
                validate_figure(**params)
            else:
                validate_asset(**params)
            for rows in (params["parts"], params["materials"]):
                if len({r["name"].casefold() for r in rows}) != len(rows):
                    raise ValueError("Figure names must be unique ignoring case.")
        except ValueError as exc:
            errors.append(f"{operation}: {exc}")
    if (host == "blender" and operation in {"modeling.build_asset", "render.preview_asset_draft"}
            and not errors and not has_reference(params)):
        from blender_tools.asset_assembly import validate_asset
        try:
            validate_asset(**{key: value for key, value in params.items() if key != "filepath"})
        except ValueError as exc:
            errors.append(f"{operation}: {exc}")
    if host == "unreal" and operation in {"input.create_action", "input.create_mapping_context",
                                         "input.add_mapping", "input.inspect_mapping_context"}:
        from tech_connector.bridges.unreal.unreal_enhanced_input import VALUE_TYPES, _asset_path
        for name in ("asset_path","mapping_context_path","action_path"):
            if isinstance(params.get(name), str):
                try:
                    _asset_path(params[name])
                except ValueError as exc:
                    errors.append(f"{operation}.{name}: {exc}")
        value_type = params.get("value_type", "boolean")
        if isinstance(value_type, str) and value_type.lower().replace("_", "") not in VALUE_TYPES:
            errors.append(f"{operation}.value_type: expected Boolean, Axis1D, Axis2D or Axis3D")
    if host == "unreal" and operation == "blueprint.create_variable" and str(params.get("variable_type") or "").lower() in {"bool", "boolean"}:
        default = params.get("default_value")
        reference = lambda value: isinstance(value, dict) and set(value) == {"from_action", "result_path"}
        if default is not None and not reference(default) and type(params.get("is_array", False)) is bool:
            values = default if params.get("is_array") else [default]
            if not isinstance(values, (list, tuple)) or any(type(value) is not bool and not reference(value) for value in values):
                errors.append(f"{operation}.default_value: Boolean members require Boolean defaults, not strings or descriptor objects")
    if explicit_target and registered and registered.mutates_project:
        # SDK defaults remain supported. A generated/reviewed edit must name its
        # actual target instead of silently creating an extra default object.
        inspection = getattr(registered, "inspection", {}) or {}
        identities = set(inspection.get("identity_params", inspection.get("params", {}).values()))
        for identity in sorted(identities):
            if identity not in params or params[identity] in (None, ""):
                errors.append(f"{operation}.{identity}: name the concrete edit target explicitly")
    return errors


def resolve_registered_dcc_operation_key(host: str, operation: str) -> str:
    """Return an exact registry key for an exact or unique leaf-name match.

    Planner models sometimes shorten a known key such as ``scene.move`` to
    ``move``. A unique registry leaf is safe to canonicalize; ambiguous or
    unknown names remain unresolved so capability acquisition still blocks
    guessed operations.
    :param host: host
    :param operation: operation
    :return: result
    """
    requested = str(operation or "").strip()
    registry = dcc_operation_registry(host)
    if requested in registry:
        return requested
    if not requested or "." in requested:
        return ""
    matches = [key for key in registry if key.rsplit(".", 1)[-1] == requested]
    return matches[0] if len(matches) == 1 else ""


def build_dcc_capability_gap_plan(
    host: str,
    requested_operation: str,
    *,
    original_request: str = "",
) -> dict[str, Any]:
    """
        Describe the required acquisition path for an unregistered DCC call.
    :param host: host
    :param requested_operation: requested operation
    :param original_request: original request
    :return: result
    """
    host_name = str(host or "DCC").strip().lower()
    operation = str(requested_operation or "requested_operation").strip()
    return {
        "framework": "dcc_capability_acquisition_v1",
        "status": "missing_unregistered_callable",
        "host": host_name,
        "requested_operation": operation,
        "original_request": str(original_request or ""),
        "execution_blocked": True,
        "block_reason": (
            f"No verified {host_name} operation or project callable is registered for "
            f"{operation!r}."
        ),
        "prohibited_shortcut": "Do not fabricate a callable or execute a guessed host API.",
        "implementation_requirements": [
            "Search the project and operation registries for an equivalent callable.",
            "Use authoritative host API documentation or a verified local implementation pattern.",
            "Create a concrete importable adapter with explicit inputs, outputs, and mutability.",
            "Register the operation in the authoritative host operation registry.",
            "Compile and test the adapter, then verify it through the host preflight/query path.",
            "Re-resolve the registered operation and replan the original request before execution.",
        ],
        "steps": [
            {
                "step_id": "confirm_capability_gap",
                "action": "resolve",
                "objective": f"Confirm that no registered {host_name} operation already satisfies {operation!r}.",
                "capability": "capability_resolution",
                "depends_on": [],
                "produces": ["verified_capability_gap"],
                "read_only": True,
                "success_condition": "An existing callable is resolved, or its absence is supported by registry and project evidence.",
            },
            {
                "step_id": "research_host_api",
                "action": "search",
                "objective": "Gather verified local patterns and authoritative host API evidence for the missing operation.",
                "capability": "project_index",
                "depends_on": ["confirm_capability_gap"],
                "produces": ["verified_implementation_evidence"],
                "read_only": True,
                "success_condition": "The implementation uses verified APIs and matches existing bridge conventions.",
            },
            {
                "step_id": "design_dcc_adapter",
                "action": "plan",
                "objective": "Design the concrete DCC adapter, operation contract, registry entry, and validation path.",
                "capability": "implementation_planning",
                "depends_on": ["research_host_api"],
                "produces": ["dcc_adapter_design"],
                "read_only": True,
                "success_condition": "The callable, arguments, return contract, mutability, registration, and tests are explicit.",
            },
            {
                "step_id": "implement_dcc_adapter",
                "action": "modify",
                "objective": "Create the concrete adapter and register its real operation key.",
                "capability": "project_edit",
                "depends_on": ["design_dcc_adapter"],
                "produces": ["registered_dcc_adapter"],
                "read_only": False,
                "requires_confirmation": True,
                "success_condition": "An importable implementation and matching registry entry exist in the project.",
            },
            {
                "step_id": "validate_dcc_adapter",
                "action": "validate",
                "objective": "Compile, test, and preflight the registered adapter without applying the original mutation.",
                "capability": "validation",
                "depends_on": ["implement_dcc_adapter"],
                "produces": ["validated_dcc_capability"],
                "read_only": True,
                "success_condition": "Static checks pass and the host reports a valid registered capability contract.",
            },
            {
                "step_id": "replan_original_request",
                "action": "replan",
                "objective": "Resolve the newly registered callable and replan the original DCC request against it.",
                "capability": "semantic_reasoning",
                "depends_on": ["validate_dcc_adapter"],
                "produces": ["verified_original_execution_plan"],
                "read_only": True,
                "success_condition": "The new plan references the verified registry key and no guessed callable names.",
            },
        ],
    }


@lru_cache(maxsize=32)
def _stage_surfaces(pairs: tuple[tuple[str, str], ...]) -> tuple[tuple[str, str], ...]:
    """Cache only immutable operation wording. Changed tools get a new key."""
    return tuple((phrase.casefold(), phrase) for pair in pairs for phrase in pair if phrase)


def _split_dcc_stages(text: str, host: str) -> tuple[list[str], dict[str, Any]]:
    """Split actions and pass the same registry snapshot on to the resolver."""
    # A submitted script is one executable unit. Semicolons, newlines, and
    # words such as "then" inside its code are not independent user outcomes.
    fenced: list[str] = []
    def protect(match):
        fenced.append(match.group(0))
        return f"TCFENCEDBLOCK{len(fenced)-1}TOKEN"
    protected = re.sub(r"```.*?```", protect, str(text or ""), flags=re.S)
    protected, preservation_nouns = protect_dcc_preservation_nouns(protected)
    protected = re.sub(r"\s+(?=TCFENCEDBLOCK\d+TOKEN)", " ", protected)
    surfaces: list[str] = []
    registry: dict[str, Any] = {}
    if host:
        if str(host).strip().lower() == "tech_connector":
            from tech_connector.services.engine_editor_operation_service import editor_operation_phrases
            pairs = editor_operation_phrases()
        else:
            registry = dcc_operation_registry(host)
            pairs = ((op.label, op.description) for op in registry.values())
        folded = protected.casefold()
        def protect_surface(match):
            surfaces.append(match.group(0))
            return f"TCREGISTEREDSURFACE{len(surfaces)-1}TOKEN"
        for key, phrase in _stage_surfaces(tuple(pairs)):
            if key in folded:
                protected = re.sub(re.escape(phrase), protect_surface, protected, flags=re.I)
                folded = protected.casefold()
    action = r"(?:create|build|add|rig(?!\s+(?:controls?|data|versions?|modules?)\b)|skin(?!\s+(?:weights?|data)\b)|unwrap|texture(?!\s+(?:sets?|coordinates?|maps?)\b)|animate|retarget|simulate|render|export|import|configure|bake|save|connect|attach|generate|set|change|revise|edit|update|modify|delete|remove|rename|move|rotate|scale|duplicate|parent|apply|assign|enable|disable|extrude|subdivide|bevel|inspect|compare|verify|validate|measure|profile)"
    parts = re.split(
        rf"\s*(?:;|\n+|\bthen\b|\bafter that\b|\band\s+(?={action}\b)|\.\s+(?={action}\b))\s*",
        protected,
        flags=re.I,
    )
    if (fenced or surfaces) and len(parts) == 1:
        return [str(text).strip(" ,.")], registry
    stages = []
    for part in parts:
        if not part.strip(" ,."):
            continue
        stage = " ".join(part.strip(" ,.").split())
        for index, block in enumerate(fenced):
            stage = stage.replace(f"TCFENCEDBLOCK{index}TOKEN", block)
        for index, surface in enumerate(surfaces):
            stage = stage.replace(f"TCREGISTEREDSURFACE{index}TOKEN", surface)
        for token, noun in preservation_nouns:
            stage = stage.replace(token,noun)
        stages.append(stage)
    return stages, registry


def _covers_internal_stages(contract: dict[str, Any], stages: list[str]) -> bool:
    """Only consume complete, ordered continuations declared by this operation."""
    patterns = contract.get("internal_stages")
    if not patterns or len(stages) - 1 > len(patterns):
        return False
    # Each pattern may occur at most once. A skipped step is implicit, but
    # repeating or reordering a step needs its own plan.
    remaining = iter(patterns)
    if not all(any(re.fullmatch(pattern, stage, re.I) for pattern in remaining)
               for stage in stages[1:]):
        return False
    return dcc_request_primary_verb(stages[0]) in contract.get("primary_verbs", ())


def dcc_request_stages(text: str, *, host: str = "") -> list[str]:
    """Keep the original wording when one registered operation covers every action."""
    stages, registry = _split_dcc_stages(text, host)
    if len(stages) > 1 and registry and _resolve_dcc_stages(
        host, text, stages, registry, problem_formulation={"action_mode": "execute"}
    ):
        return [text.strip()]
    return stages


def dcc_operation_uncovered_outcomes(
    host: str, operation_key: str, text: str, *, registry: dict[str, Any] | None = None
) -> list[str]:
    """Catch common modifiers that a matching base operation cannot implement.

    This is a conservative fast-path guard, not a general semantic proof. The
    planner still owns complete outcome coverage and live postconditions.
    """
    operation = (registry if registry is not None else dcc_operation_registry(host)).get(operation_key)
    if operation is None or operation_key in {"api.call", "script.run", "tool.call"}:
        return []
    q = str(text or "").casefold()
    if host == "blender" and operation_key == "render.render_scene" and _blender_still_options(text, _blender_render_paths(text)) is None:
        return ["single_still_cannot_cover_requested_render"]
    primary = dcc_request_primary_verb(text)
    if operation_key == 'navigation.frame_selection' and primary not in {'frame', 'zoom', 'focus'} and operation_key not in q:
        return ['navigation_is_not_the_primary_request']
    if operation_key == 'modeling.create_primitive' and primary in {'fix', 'repair', 'diagnose', 'inspect', 'edit', 'modify'}:
        return ['primitive_creation_does_not_implement_existing_object_work']
    if not operation.mutates_project:
        # A readback can be a useful first step; it cannot fulfill a requested
        # repair, retarget, publish or other change by itself.
        return ['requested_change_not_implemented_by_query'] if primary in DCC_CHANGE_REQUEST_VERBS else []
    if operation_key=='rigging.auto_skinner' and re.search(r'\b(?:preserv\w*|retain\w*|keep\w*|updat\w*|rebuild\w*)\b',q) and re.search(r'\b(?:skin\s+)?weights\b',q):
        return ['existing_skin_preservation_requires_update_workflow']
    if host == 'maya' and operation_key == 'rigging.transfer_skin_weights' and re.search(
            r'\b(?:selected|unselected)\s+(?:[\w-]+\s+){0,4}(?:vertices|verts|components)\b|'
            r'\b(?:only|subset)\b[^.!?]{0,60}\b(?:vertices|verts|components)\b|'
            r'\b(?:preserve|keep|retain)\b[^.!?]{0,60}\bunselected\s+weights\b', q):
        return ['selected_component_transfer_requires_scoped_update_workflow']
    if host == 'maya' and operation_key == 'io.import_fbx' and re.search(
            r'\b(?:merge|retarget|replace|onto)\b', q) and re.search(r'\b(?:animation|rig|joints?|namespace)\b', q):
        return ['asset_import_adds_nodes_and_does_not_merge_existing_animation']
    # The catalog label names the requested capability. Inspect additional
    # qualifiers for unmet outcomes without reinterpreting words in that label.
    q = re.sub(r"(?<!\w)" + re.escape(operation.label.casefold()) + r"(?!\w)", " ", q, count=1)
    fields = set(operation.required) | set(operation.optional)
    key = operation_key.casefold()
    rules = (
        ("material_color", r"\b(?:red|green|blue|yellow|orange|purple|pink|white|black|cyan|magenta|colou?red)\b", {"color", "base_color", "diffuse_color"}, ("material",)),
        ("bevel_or_rounding", r"\b(?:bevel|bevelled|beveled|rounded)\b", {"bevel_width", "corner_radius"}, ("bevel",)),
        ("rig_and_controls", r"\b(?:rigged|control\s+rig|rig\s+it|with\s+(?:a\s+)?(?:rig|controls))\b", set(), ("rigging", "control_rig", "rigged")),
        ("animation", r"\b(?:animated|keyframed|keyframes)\b", {"keyframes", "animation", "frame_range"}, ("animation", "sequencer")),
        ("collision_or_physics", r"\b(?:collidable|rigid\s*body|ragdoll|damage\s+physics)\b", {"create_collision", "collision", "physics"}, ("physics", "collision", "rigidbody")),
    )
    return [name for name, pattern, supported_fields, domains in rules
            if re.search(pattern, q) and not fields.intersection(supported_fields)
            and not any(domain in key for domain in domains)]


def dcc_prompt_to_operation(
    host: str,
    text: str,
    *,
    decision: dict[str, Any] | None = None,
    problem_formulation: dict[str, Any] | None = None,
    require_complete_outcome: bool = True,
) -> str | None:
    stages, registry = _split_dcc_stages(text, host)
    # The editor's lightweight phrase list has no multi-stage contracts.
    # Only load its full registry when selecting a single operation.
    if not registry and len(stages) <= 1 and str(host).strip().lower() == "tech_connector":
        registry = dcc_operation_registry(host)
    return _resolve_dcc_stages(
        host, text, stages, registry, decision=decision,
        problem_formulation=problem_formulation, require_complete_outcome=require_complete_outcome,
    )


def _resolve_dcc_stages(
    host: str, text: str, stages: list[str], registry: dict[str, Any], *,
    decision: dict[str, Any] | None = None,
    problem_formulation: dict[str, Any] | None = None,
    require_complete_outcome: bool = True,
) -> str | None:
    """Apply the same coverage and read-only checks for routing and planning."""
    if len(stages) > 1:
        eligible = {
            key for key, op in registry.items()
            if (contract := getattr(op, "invocation_contract", None))
            and contract.get("internal_stages")
            and _covers_internal_stages(contract, stages)
        }
        if not eligible:
            return None
    candidate = _dcc_prompt_to_operation_candidate(
        host, text, registry=registry, decision=decision, problem_formulation=problem_formulation,
    )
    if len(stages) > 1 and candidate not in eligible:
        return None
    operation = registry.get(candidate)
    if operation and operation.mutates_project and dcc_request_is_diagnostic(text):
        return None
    if candidate and require_complete_outcome and dcc_operation_uncovered_outcomes(host, candidate, text, registry=registry):
        return None
    return candidate


def build_dcc_operation_params(host: str, operation: str, text: str) -> dict[str, Any]:
    """
        Builds dcc operation params.
    :param host: host
    :param operation: operation
    :param text: text
    :return: result
    """
    q = (text or "").lower()
    params = {}
    if host == "maya" and operation == "pipeline.create_rigged_proxy":
        named = re.search(r"\b(?:named|called|prefix(?:\s+(?:of|is))?)\s*[=:]?\s*[\"'`]?([A-Za-z_][A-Za-z0-9_:]*)", text or "", re.I)
        frames = re.search(r"\bframes?\s+(\d+)\s*(?:to|through|-)\s*(\d+)\b", text or "", re.I)
        travel = re.search(r"\broot\s+(?:travel|motion)(?:\s+distance)?\s*(?:of|is|=|:)?\s*(-?\d+(?:\.\d+)?)\b", text or "", re.I)
        if named:
            params["name_prefix"] = named.group(1)
        if frames:
            params.update(start_frame=int(frames.group(1)), end_frame=int(frames.group(2)))
        if travel:
            params["travel_distance"] = float(travel.group(1))
    if host == "blender" and operation == "animation.set_key":
        vector_key = re.search(r'\bSet\s+(?:an?\s+)?(location|rotation_euler|scale)\s+keyframe\s+on\s+([A-Za-z_][\w.-]*)\s+at\s+frame\s+(\d+)\s+with\s+value\s*(\[[^\]]+\])',text or '',re.I)
        if vector_key:
            try:
                value=json.loads(vector_key.group(4))
                if len(value)==3 and all(type(v) in (int,float) for v in value):
                    params.update(object_name=vector_key.group(2),data_path=vector_key.group(1).lower(),frame=int(vector_key.group(3)),value=value,index=-1)
            except (ValueError,TypeError):pass
        key_match = re.search(
            r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\s+(?:for\s+)?"
            r"([A-Za-z_][A-Za-z0-9_.-]*)\s+"
            r"(location|rotation(?:_euler)?|scale)\s+([xyz])\s+"
            r"(?:to|=)\s*(-?\d+(?:\.\d+)?)\s+(?:at|on)\s+frame\s+(\d+)\b",
            text or "", re.IGNORECASE,
        )
        if key_match:
            params.update(object_name=key_match.group(1),
                          data_path="rotation_euler" if key_match.group(2).lower().startswith("rotation") else key_match.group(2).lower(),
                          index="xyz".index(key_match.group(3).lower()),
                          value=float(key_match.group(4)), frame=int(key_match.group(5)))
    
    if host == "maya" and operation == "animation.set_key":
        key_match = re.search(
            r"\b(?:keyframe|set\s+(?:a\s+)?key(?:frame)?)\s+(?:for\s+)?"
            r"([A-Za-z_][A-Za-z0-9_:|.-]*)\s+"
            r"(translate|location|rotation|rotate|scale)\s+([xyz])\s+"
            r"(?:to|=)\s*(-?\d+(?:\.\d+)?)\s+(?:at|on)\s+"
            r"(?:frame\s+(\d+)|(?:the\s+)?(first|last)\s+frame)\b",
            text or "", re.IGNORECASE,
        )
        if key_match:
            base = key_match.group(2).lower()
            prefix = "translate" if base == "location" else (
                "rotate" if base == "rotation" else base
            )
            params.update(
                object_name=key_match.group(1),
                attribute=prefix + key_match.group(3).upper(),
                value=float(key_match.group(4)),
                frame=int(key_match.group(5)) if key_match.group(5) else key_match.group(6).lower(),
            )

    # Try to extract primitive types
    if "primitive" in operation:
        for p in ("cube", "sphere", "cylinder", "cone", "plane", "torus"):
            if p in q:
                params["primitive_type"] = p
                break
        params.setdefault("primitive_type", "cube")
        name_match = re.search(
            r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?",
            text or "",
            re.IGNORECASE,
        )
        if name_match:
            params["name"] = name_match.group(1).rstrip(".,;:")
        size_match = re.search(r"\b(?:size|scale|radius)\s*(?:=|of|to)?\s*(-?\d+(?:\.\d+)?)\b", q)
        if size_match:
            params["size"] = float(size_match.group(1))
    if host == "maya" and operation == "scene.list_joints":
        first_n = re.search(r"\bfirst\s+(\d+)\b", q)
        if first_n:
            params["limit"] = int(first_n.group(1))
            params["first_only"] = False
        else:
            params["first_only"] = bool(re.search(r"\b(first|top|initial)\b", q))
        match = re.search(r"\blimit\s+(\d+)\b", q)
        if match:
            params["limit"] = int(match.group(1))
        
        # Name argument extraction
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["name"] = name_match.group(1)
    if host == "maya" and operation == "scene.ls":
        params["selection"] = bool(re.search(r"\b(selection|selected|currently selected)\b", q))
        for maya_type, aliases in _MAYA_TYPE_ALIASES.items():
            if any(_word_in_text(q, alias) for alias in aliases):
                params["type"] = maya_type
                break
        type_match = re.search(
            r"\btype\b\s*(?:(?:=|is|of)\s*)?['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?",
            text or "",
            re.IGNORECASE,
        )
        if type_match:
            params["type"] = type_match.group(1)
        if re.search(r"\b(control|controls|ctrl|ctrls)\b", q):
            params["name_patterns"] = ["*ctrl*", "*_ctrl*", "*CTRL*"]
        name_match = re.search(r"\b(?:named|called|matching|match|pattern)\s+['\"]?([^'\"\n]+?)['\"]?(?:$|[.,;])", text or "", re.IGNORECASE)
        if name_match:
            params["name_patterns"] = [name_match.group(1).strip()]
        contains_match = re.search(
            r"\b(?:names?\s+)?(?:contain|contains|containing|include|includes|including)\s+['\"]?([A-Za-z_][A-Za-z0-9_:|.-]*)['\"]?",
            text or "",
            re.IGNORECASE,
        )
        if contains_match:
            contains_value = contains_match.group(1).strip().rstrip(".,;:")
            params["name_patterns"] = [f"*{contains_value}*"]
        first_n = re.search(r"\bfirst\s+(\d+)\b", q)
        if first_n:
            params["limit"] = int(first_n.group(1))
        up_to_n = re.search(r"\b(?:up to|at most|max(?:imum)?(?: of)?)\s+(\d+)\b", q)
        if up_to_n:
            params["limit"] = int(up_to_n.group(1))
        limit_match = re.search(r"\blimit\s+(\d+)\b", q)
        if limit_match:
            params["limit"] = int(limit_match.group(1))
        params["first_only"] = bool(re.search(r"\b(first|top|initial)\b", q) and not first_n)
        params["long"] = bool(re.search(r"\b(long|full path|full name|dag path)\b", q))
        params["flatten"] = bool(re.search(r"\b(flatten|components?)\b", q))
            
    # Try to extract file paths or asset paths
    paths = _blender_render_paths(text) if host == "blender" and operation == "render.render_scene" else _dcc_paths(text)
    if host == "maya" and operation in MAYA_OPERATIONS:
        params.update(_build_maya_operation_params(operation, text))
    elif host == "blender" and operation in BLENDER_OPERATIONS:
        params.update(_build_blender_operation_params(operation, text))

    if operation == "rigging.create_rig":
        root = re.search(r"\broot(?:[ _]joint)?\s*(?:[:=]\s*|\s+)['\"]?([|:\w]+)", text, re.I)
        if root:
            params["root_joint"] = root.group(1)

    elif operation == "rigging.auto_skinner":
        mesh_match = re.search(r"\b(?:mesh|weights|skin)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if mesh_match and mesh_match.group(1).lower() not in {"mesh", "skeleton", "rig"}:
            params["mesh_name"] = mesh_match.group(1)
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["mesh_name"] = name_match.group(1)

    elif operation in ("animation.export", "io.export_fbx", "io.import_fbx",'animation.preview_reference_fbx','animation.merge_reference_fbx', "render.render_scene", "project.create", "textures.export", "assets.import_fbx", "scene.add_prefab"):
        path_key = "export_path" if operation == "animation.export" else (
            "mesh_path" if operation == "project.create" else (
                "output_path" if operation in ("render.render_scene", "textures.export") else (
                    "prefab_path" if operation == "scene.add_prefab" else "filepath"
                )
            )
        )
        if paths:
            params[path_key] = paths[0]
        if host == "blender" and operation == "render.render_scene":
            still = _blender_still_options(text, paths)
            if still is None:
                params.pop("output_path", None)
            else:
                params.update(still)

    elif operation == "material.apply" and host == "substance_painter":
        mat_match = re.search(
            r"\b(?:smart\s+)?material\s+(?:['\"]([^'\"]+)['\"]|([A-Za-z0-9_]+))",
            text,
            re.IGNORECASE,
        )
        if mat_match:
            value = mat_match.group(1) or mat_match.group(2)
            if value.lower() not in {"a", "an", "the", "to", "on", "in"}:
                params["material_name"] = value
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["material_name"] = name_match.group(1)
            
    elif operation in ("character.create_character", "character.plot_animation") and host == "motionbuilder":
        char_match = re.search(r"\b(?:character|model|definition)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if char_match:
            params["character_name"] = char_match.group(1)
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params["character_name"] = name_match.group(1)
            
    elif operation in ("prefab.create", "material.create") and host == "unity":
        key_name = "gameobject_name" if operation == "prefab.create" else "material_name"
        target_match = re.search(r"\b(?:gameobject|object|go|mesh|material|mat)\s+([A-Za-z0-9_]+)\b", text, re.IGNORECASE)
        if target_match:
            params[key_name] = target_match.group(1)
        name_match = re.search(r"\b(?:named|called|name)\s+['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?", text, re.IGNORECASE)
        if name_match:
            params[key_name] = name_match.group(1)
            
    if operation == "animation.bake":
        frame_range=re.search(r'\bframes?\s+(-?\d+)\s*(?:to|through|[-ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¦ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã¢â‚¬Å“])\s*(?:frame\s+)?(-?\d+)\b',text,re.I)
        if frame_range:params.update(start_frame=int(frame_range[1]),end_frame=int(frame_range[2]))
        for name in ('start_frame','end_frame'):
            literal=re.search(r'\b'+name+r'\s*[:=]\s*(-?\d+)\b',text,re.I)
            if literal:params[name]=int(literal[1])
    if operation == "animation.export" and host == "maya":
        range_match = re.search(
            r"\b(?:from\s+)?frames?\s+(-?\d+)\s*(?:to|through|[-ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬ÃƒÂ¢Ã¢â‚¬Å¾Ã‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã‚Â¦ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Â ÃƒÂ¢Ã¢â€šÂ¬Ã¢â€žÂ¢ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦Ãƒâ€šÃ‚Â¡ÃƒÆ’Ã†â€™ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡ÃƒÆ’Ã¢â‚¬Å¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã†â€™Ãƒâ€ Ã¢â‚¬â„¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€šÃ‚Â¦ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã¢â‚¬Â¦ÃƒÂ¢Ã¢â€šÂ¬Ã…â€œ])\s*"
            r"(?:frames?\s+)?(-?\d+)\b", text or "", re.IGNORECASE,
        )
        if range_match:
            params["start_frame"] = int(range_match.group(1))
            params["end_frame"] = int(range_match.group(2))
        else:
            params["use_animation_range"] = True

    from tech_connector.services.dcc_literal_request_service import registered_number_list_bindings
    descriptor = registered_dcc_operation(host, operation)
    if descriptor:
        params.update({name:binding['values'] for name,binding in registered_number_list_bindings(text, descriptor).items()})
    return params
