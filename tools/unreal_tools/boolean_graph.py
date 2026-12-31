"""Compile bounded Boolean expressions through the existing Blueprint editor.

This is a native authoring convenience, not a script evaluator. Only member
reads, Boolean literals, and/or/not are accepted. Actual compiled VM execution
checks every input combination before a requested save is permitted.
"""
from __future__ import annotations

import ast
import hashlib
import json


def compile_expression(expression: str) -> tuple[dict, list[dict]]:
    from tech_connector.services.boolean_expression_service import parse_boolean_expression
    tree, members, cases = parse_boolean_expression(expression)
    prefix = "bool_" + hashlib.sha256(ast.dump(tree).encode()).hexdigest()[:12] + "_"
    nodes = [{"id": prefix + "entry", "function_entry": True}, {"id": prefix + "result", "function_result": True}]
    links = [{"source_node": nodes[0]["id"], "source_pin": "then", "target_node": nodes[1]["id"], "target_pin": "execute"}]

    def connect(value, target, pin):
        if type(value) is bool:
            target.setdefault("pin_values", {})[pin] = "true" if value else "false"
        else:
            links.append({"source_node": value[0], "source_pin": value[1], "target_node": target["id"], "target_pin": pin})

    def build(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            row = {"id": prefix + "member_" + node.id, "variable_get": node.id}
            if row not in nodes:
                nodes.append(row)
            return row["id"], node.id
        inputs = [build(child) for child in (node.values if isinstance(node, ast.BoolOp) else [node.operand])]
        operator = "Not_PreBool" if isinstance(node, ast.UnaryOp) else "BooleanAND" if isinstance(node.op, ast.And) else "BooleanOR"
        value = inputs[0]
        for right in ([None] if isinstance(node, ast.UnaryOp) else inputs[1:]):
            row = {"id": prefix + "node_" + str(len(nodes)), "function_path": "/Script/Engine.KismetMathLibrary:" + operator}
            nodes.append(row)
            connect(value, row, "A")
            if right is not None:
                connect(right, row, "B")
            value = row["id"], "ReturnValue"
        return value

    connect(build(tree.body), nodes[1], "ReturnValue")

    return {"nodes": nodes, "links": links}, cases


def set_boolean_expression(blueprint_path: str, graph_name: str, expression: str, variables=None, save=False, preserve_existing=False):
    """Atomically edit an existing no-argument Boolean function and verify its VM."""
    if type(save) is not bool or type(preserve_existing) is not bool:
        raise ValueError("save and preserve_existing must be Booleans")
    import unreal
    from unreal_tools import blueprint as api
    spec, cases = compile_expression(expression)
    variables = list(variables or [])
    names = set()
    for variable in variables:
        if (not isinstance(variable, dict) or set(variable) - {"name", "default_value", "instance_editable"}
                or not isinstance(variable.get("name"), str) or not variable["name"].isidentifier()
                or variable["name"].startswith("_") or variable["name"] in names
                or type(variable.get("default_value", False)) is not bool
                or type(variable.get("instance_editable", True)) is not bool):
            raise ValueError("New Boolean variables require unique names, Boolean defaults and editability flags")
        names.add(variable["name"])
    if len(variables) > 6:
        raise ValueError("At most six new Boolean variables are supported")
    asset = api._load_blueprint(unreal, blueprint_path)
    api._check_blueprint_save_preflight(unreal, save, asset)
    editor = api._graph_editor(unreal, asset, graph_name)
    entries = [node for node in editor.list_all_nodes() or [] if node.get_class().get_name() == "K2Node_FunctionEntry"]
    results = [node for node in editor.list_all_nodes() or [] if node.get_class().get_name() == "K2Node_FunctionResult"]
    if len(entries) != 1 or len(results) != 1:
        raise ValueError("Inspect a function with exactly one entry and one return node")
    # Verify the existing interface and pure-Boolean graph before changing it.
    current = api.evaluate_boolean_gate(blueprint_path, graph_name, [{"properties": {}, "expected": False}])
    current = json.loads(current)
    if current.get("error") or not current.get("source_unchanged"):
        raise ValueError("The existing function is not a supported side-effect-free Boolean gate")
    if preserve_existing:
        from tech_connector.bridges.unreal.unreal_semantic_index_collector import _blueprint_details
        from tech_connector.bridges.unreal.unreal_development_context import _readable_graph, _boolean_baseline
        from tech_connector.services.boolean_expression_service import guarded_boolean_cases
        graph = next(graph for graph in _blueprint_details(unreal, blueprint_path, asset)['graphs'] if graph['name'] == graph_name)
        graph = _readable_graph(graph)
        baseline = _boolean_baseline(blueprint_path, graph)
        if baseline is None:
            raise ValueError('Preserving behavior requires a complete independent VM baseline')
        cases = guarded_boolean_cases(expression, baseline)
        return_node = next(node for node in graph['nodes'] if node['class'].rsplit('.',1)[-1] == 'K2Node_FunctionResult')
        old_pin = next(pin for pin in return_node['pins'] if pin['name'] == 'ReturnValue')
        old_links = old_pin.get('links') or []
        if len(old_links) > 1:
            raise ValueError('The existing function return has ambiguous connections')
        # A new guard is spliced before the existing return. Its original
        # implementation and all existing node identities remain intact.
        # Revision-based IDs also prevent repeated guard additions cycling
        # back into an already-bound combiner.
        revision = str(graph['fingerprint'])[:16] + '_'
        for node in spec['nodes']:
            node['id'] = revision + node['id']
        for link in spec['links']:
            link['source_node'] = revision + link['source_node']
            link['target_node'] = revision + link['target_node']
        result_node = spec['nodes'][1]
        combiner = {'id':revision+'preserve_and','function_path':'/Script/Engine.KismetMathLibrary:BooleanAND'}
        spec['nodes'].append(combiner)
        output = [link for link in spec['links'] if link['target_node'] == result_node['id'] and link['target_pin'] == 'ReturnValue']
        for link in output:
            link['target_node'], link['target_pin'] = combiner['id'], 'B'
        if not output:
            combiner['pin_values'] = {'B':result_node.pop('pin_values')['ReturnValue']}
        if old_links:
            old = {'id':revision+'original_output','existing_node':old_links[0]['node']}
            spec['nodes'].append(old)
            spec['links'].append({'source_node':old['id'],'source_pin':old_links[0]['pin'],'target_node':combiner['id'],'target_pin':'A'})
        else:
            combiner.setdefault('pin_values',{})['A'] = old_pin.get('value') or 'false'
        spec['links'].append({'source_node':combiner['id'],'source_pin':'ReturnValue','target_node':result_node['id'],'target_pin':'ReturnValue'})
    cdo = unreal.get_default_object(asset.generated_class())
    existing = {str(name).rsplit(".", 1)[-1] for name in unreal.BlueprintEditorLibrary.list_member_variable_names(asset) or []}
    requested_members = set(cases[0]["properties"])
    if names - requested_members:
        raise ValueError("Declare only new variables used by this Boolean expression")
    for name in requested_members - names:
        if name not in existing or type(cdo.get_editor_property(name)) is not bool:
            raise ValueError("Expected an existing Boolean member: " + name)
    if names & existing:
        raise ValueError("New-variable declarations must not overwrite existing members: " + ", ".join(sorted(names & existing)))
    state = api._snapshot_graph_edit_state(unreal, blueprint_path, graph_name)
    spec["variables"] = [{"name": variable["name"], "type": "bool", "default_value": variable.get("default_value", False)} for variable in variables]
    transaction = unreal.ScopedEditorTransaction("Tech Connector: Author verified Boolean logic")
    with transaction:
        try:
            result = json.loads(api._apply_graph_spec_impl(blueprint_path, graph_name, spec, False))
            for variable in variables:
                unreal.BlueprintEditorLibrary.set_blueprint_variable_instance_editable(asset, variable["name"], variable.get("instance_editable", True))
            api._compile_and_save(unreal, asset, False)
            verification = json.loads(api.evaluate_boolean_gate(blueprint_path, graph_name, cases))
            if not verification.get("ok") or not verification.get("source_unchanged"):
                raise RuntimeError("Compiled Boolean truth-table verification failed: " + json.dumps(verification))
            metadata = verification.get("member_metadata") or {}
            for variable in variables:
                actual = metadata.get(variable["name"], {})
                if (actual.get("default_value") is not variable.get("default_value", False)
                        or actual.get("instance_editable") is not variable.get("instance_editable", True)):
                    raise RuntimeError("New Boolean member defaults/editability did not survive compilation: " + variable["name"])
            if save and not api._save_blueprint_package(unreal, asset):
                raise RuntimeError("Could not save the verified Boolean function")
        except Exception as exc:
            try:
                api._restore_graph_edit_state(unreal, blueprint_path, state)
            except Exception as restore_error:
                transaction.cancel()
                raise RuntimeError(f"Boolean edit failed ({exc}); restoration is incomplete ({restore_error})") from exc
            transaction.cancel()
            raise RuntimeError("Boolean edit failed; the original Blueprint was restored: " + str(exc)) from exc
    return json.dumps({**result, "expression": expression, "saved": bool(save), "preserve_existing": preserve_existing, "verification": verification,
        "transaction": {"undoable": True, "single_host_call": True}}, default=str)
