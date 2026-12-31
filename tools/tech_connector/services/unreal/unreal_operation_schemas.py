"""Define Blueprint, material and camera cut contracts for the Unreal catalog."""

from __future__ import annotations


def _blueprint_input_schema(required=(), **optional):
    return {"type": "object", "required": list(required),
            "properties": {**{key: {"type": "string"} for key in required}, **optional}, "additionalProperties": False}


_GRAPH_NODE_SELECTORS = ("function_path", "palette_action", "existing_node", "variable_get", "variable_set",
                         "function_entry", "function_result")
BLUEPRINT_GRAPH_SPEC_INPUT_SCHEMA = {
    "type": "object", "required": ["blueprint_path", "graph_name", "graph_spec"],
    "properties": {"blueprint_path": {"type": "string"}, "graph_name": {"type": "string"}, "save": {"type": "boolean"},
        "graph_spec": {"type": "object", "required": ["nodes"], "properties": {
            "nodes": {"type": "array", "minItems": 1, "maxItems": 64, "items": {
                "type": "object", "required": ["id"], "properties": {
                    "id": {"type": "string"}, "x": {"type": "number"}, "y": {"type": "number"},
                    **{key: ({"const": True} if key.startswith("function_") and key != "function_path" else {"type": "string"})
                       for key in _GRAPH_NODE_SELECTORS},
                    "variable_owner_class": {"type": "string", "description": "For a variable_get only, the exact reflected class declaring the member. Connect a verified object of that class to the getter's self pin."},
                    "pin_values": {"type": "object"},
                    "context_pins": {"type": "array", "items": {"type": "object", "required": ["node", "pin"],
                        "properties": {"node": {"type": "string"}, "pin": {"type": "string"}}, "additionalProperties": False}}},
                "oneOf": [{"required": [key]} for key in _GRAPH_NODE_SELECTORS], "additionalProperties": False}},
            "links": {"type": "array", "maxItems": 128, "items": {"type": "object",
                "required": ["source_node", "source_pin", "target_node", "target_pin"],
                "properties": {key: {"type": "string"} for key in ("source_node", "source_pin", "target_node", "target_pin")},
                "additionalProperties": False}},
            "variables": {"type": "array", "maxItems": 16, "items": {"type": "object", "required": ["name", "type"],
                "properties": {"name": {"type": "string"}, "type": {"type": "string"}, "default_value": {}, "is_array": {"type": "boolean"}},
                "additionalProperties": False}}}, "additionalProperties": False}}, "additionalProperties": False,
}


_CUT_QUANTITIES = {
    "cameras[].end_frame": "Exclusive. end_frame = start_frame + duration in seconds * display_rate.",
    "cameras[].keys[].frame": "Absolute display frame in the cut. First possible key = start_frame, last possible key = end_frame - 1.",
}


def _material_graph_schema():
    """The public inputs of unreal_tools.materials.create_material_from_spec."""
    text = {"type":"string", "minLength":1}
    expression = {"type":"string", "pattern":r"^([A-Za-z0-9_]+[.])*MaterialExpression[A-Za-z0-9_]+$"}
    def records(properties, required=(), aliases=(), *, minimum=0):
        item = {"type":"object", "additionalProperties":False, "properties":properties}
        if required:
            item["required"] = list(required)
        if aliases:
            item["anyOf"] = [{"required":[key]} for key in aliases]
        return {"type":"array", "minItems":minimum, "items":item}
    return {"type":"object", "required":["asset_path","nodes","outputs"],
            "additionalProperties":False, "properties":{
        "asset_path":text,
        "nodes":records({"id":text, "expression_class":expression, "class":expression,
            "position":{"type":"array","minItems":2,"maxItems":2,"items":{"type":"integer"}},
            "properties":{"type":"object"}}, aliases=("expression_class","class"), minimum=1),
        "connections":records({"source":text, "target":text, "source_output":{"type":"string"},
                               "target_input":{"type":"string"}}, ("source","target")),
        "outputs":records({"source":text, "source_output":{"type":"string"}, "material_property":text,
                           "property":text}, ("source",), ("material_property","property"), minimum=1),
        "material_domain":text, "material_properties":{"type":"object"},
        "overwrite":{"type":"boolean"}, "dry_run":{"type":"boolean"}, "cleanup_on_failure":{"type":"boolean"}}}


_MATERIAL_INSTANCE_FIELDS = ["asset_path", "parent_path", "parameters", "overrides", "matches_expected"]


def _material_instance_schema(*, create):
    package = {"type": "string", "pattern": r"^/(Game|Engine)(/[A-Za-z0-9_]+)+$"}
    number = {"type": "number", "minimum": -3.40282346e38, "maximum": 3.40282346e38}
    types = {
        "scalar": number,
        "vector": {"type": "array", "items": number, "minItems": 3, "maxItems": 4,
                   "description": "Linear RGB or RGBA. RGB defaults alpha to 1."},
        "texture": package,
        "static_switch": {"type": "boolean"},
    }
    overrides = {
        "type": "object", "additionalProperties": False,
        "description": "Group exact global parameter names and values by type. No layer-specific parameters.",
        "properties": {key: {"type": "object", "additionalProperties": spec}
                       for key, spec in types.items()},
    }
    if create:
        fields = {"asset_path": {"type": "string", "pattern": r"^/Game(/[A-Za-z0-9_]+)+$"},
                  "parent_path": package, "overrides": overrides}
    else:
        fields = {"asset_path": package, "expected_overrides": {**overrides, "type": ["object", "null"]}}
    return {"type": "object", "required": ["asset_path", "parent_path"] if create else ["asset_path"],
            "properties": fields, "additionalProperties": False}


_MATERIAL_SLOT_FIELDS = ["world_path", "actor_path", "actor_label", "component_path", "component_name",
                         "slot_index", "slot_count", "material_path", "override_path", "has_override"]


def _material_slot_schema(*, assign):
    actor = {"type": "string", "pattern": r"^(?!.*[\r\n\u0000])\S(?:.*\S)?$",
             "description": "One exact editor actor label, object name or full object path."}
    fields = {"actor_query": actor,
              "slot_index": {"type": "integer", "minimum": 0, "maximum": 2147483647,
                             "description": "Zero-based index of an existing slot on this component."},
              "component_name": {"type": "string", "pattern": r"^(?!.*[\r\n\u0000])(?:\S(?:.*\S)?)?$",
                                 "description": "Exact mesh component name. Omit only for a single mesh component."}}
    required = ["actor_query", "slot_index"]
    if assign:
        fields["material_path"] = {"type": "string", "pattern": r"^/(Game|Engine)(/[A-Za-z0-9_]+)+$"}
        required.append("material_path")
    return {"type": "object", "required": required, "properties": fields, "additionalProperties": False}


def _camera_cut_schema():
    """Expose the nested inputs of unreal_tools.sequencer without importing Unreal."""
    vector = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
    transform = {"location": vector, "rotation": vector}
    frame = {"type": "integer", "minimum": 0}
    key = {"type": "object", "additionalProperties": False, "properties": {
        "frame": {**frame, "description": _CUT_QUANTITIES["cameras[].keys[].frame"]}, **transform}}
    camera = {"type": "object", "additionalProperties": False, "properties": {
        "name": {"type": "string", "minLength": 1}, "start_frame": frame,
        "end_frame": {"type": "integer", "minimum": 1, "description": _CUT_QUANTITIES["cameras[].end_frame"]},
        "keys": {"type": "array", "items": key}, **transform}}
    return {"type": "object", "required": ["sequence_path", "cameras"], "additionalProperties": False,
            "properties": {"sequence_path": {"type": "string", "minLength": 1},
                           "cameras": {"type": "array", "minItems": 1, "items": camera},
                           "display_rate": {"type": "integer", "minimum": 1},
                           "replace_existing": {"type": "boolean"}, "save": {"type": "boolean"}}}
