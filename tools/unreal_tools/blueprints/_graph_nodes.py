"""Validate a graph edit and match existing nodes before creating new ones."""

from __future__ import annotations




def _validate_graph_spec(spec):
    if not isinstance(spec, dict):
        raise ValueError("graph_spec must be an object")
    nodes = list(spec.get("nodes") or [])
    links = list(spec.get("links") or [])
    variables = list(spec.get("variables") or [])
    if not nodes:
        raise ValueError("graph_spec.nodes must contain at least one node")
    node_ids = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            raise ValueError(f"graph_spec.nodes[{index}] must be an object")
        node_id = str(node.get("id") or "").strip()
        palette = str(node.get("palette_action") or "").strip()
        function_path = str(node.get("function_path") or "").strip()
        existing_node = str(node.get("existing_node") or "").strip()
        factories = (palette, function_path, existing_node, node.get("variable_get"), node.get("variable_set"),
                     node.get("function_entry"), node.get("function_result"))
        if not node_id or sum(bool(value) for value in factories) != 1:
            raise ValueError(f"graph_spec.nodes[{index}] requires id and exactly one of palette_action, function_path, existing_node, variable_get, variable_set, function_entry, function_result")
        for key in ("function_entry", "function_result"):
            if key in node and node[key] is not True:
                raise ValueError(key + " must be true when used as a graph-node selector")
        if function_path and not function_path.startswith(("/Script/", "/Game/")):
            raise ValueError("Function nodes require an exact reflected /Script/ or /Game/ function path")
        if "variable_owner_class" in node:
            owner = node["variable_owner_class"]
            if not node.get("variable_get") or not isinstance(owner, str) or not owner.startswith(("/Script/", "/Game/")):
                raise ValueError("variable_owner_class requires a variable getter and an exact reflected class path")
        node_ids.append(node_id)
        values = node.get("pin_values") or {}
        if not isinstance(values, dict):
            raise ValueError(f"graph_spec.nodes[{index}].pin_values must be an object")
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("graph_spec node ids must be unique")
    known = set(node_ids)
    for index, link in enumerate(links):
        if not isinstance(link, dict):
            raise ValueError(f"graph_spec.links[{index}] must be an object")
        required = ("source_node", "source_pin", "target_node", "target_pin")
        missing = [key for key in required if not str(link.get(key) or "").strip()]
        if missing:
            raise ValueError(f"graph_spec.links[{index}] missing: {', '.join(missing)}")
        if link["source_node"] not in known or link["target_node"] not in known:
            raise ValueError(f"graph_spec.links[{index}] references an unknown node id")
    for index, variable in enumerate(variables):
        if not isinstance(variable, dict) or not str(variable.get("name") or "").strip() or not str(variable.get("type") or "").strip():
            raise ValueError(f"graph_spec.variables[{index}] requires name and type")
    return nodes, links, variables


def _graph_node_signature(spec):
    for field in ("existing_node", "variable_get", "variable_set", "function_entry", "function_result"):
        if spec.get(field):
            owner = spec.get("variable_owner_class")
            return field + ":" + (owner + ":" if owner else "") + str(spec[field])
    return str(spec.get("function_path") or spec.get("palette_action") or "")


def _bound_graph_node_signature(spec, binding):
    # An inspected reference to the exact same bound node is reuse, not a new
    # operation. Preserve its factory signature so earlier idempotent specs can
    # still refer to it. A reference to any other node remains a collision.
    if spec.get("existing_node") and spec["existing_node"] == binding.get("node_name"):
        return binding.get("signature") or _graph_node_signature(spec)
    return _graph_node_signature(spec)


def _select_existing_graph_node(spec, existing_nodes):
    if spec.get("existing_node"):
        node = existing_nodes.get(str(spec["existing_node"]))
        if node is None:
            raise ValueError("Inspected existing Blueprint node no longer exists: " + str(spec["existing_node"]))
        return node
    for field, class_name in (("function_entry", "K2Node_FunctionEntry"), ("function_result", "K2Node_FunctionResult")):
        if spec.get(field):
            matches = [node for node in existing_nodes.values() if str(node.get_class().get_name()) == class_name]
            if len(matches) != 1:
                raise ValueError(f"Expected exactly one {class_name}, found {len(matches)}; inspect and use an exact existing_node")
            return matches[0]
    return None
