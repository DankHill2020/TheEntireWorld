"""Edit and evaluate native Boolean gameplay gates with rollback on failed verification."""

from __future__ import annotations

from copy import deepcopy
from typing import Mapping


def evaluate_gameplay_boolean_gate(editor, asset_id, cases, *, output_path):
    from tech_connector.game_engine.runtime.graph_execution_service import GraphExecutionContext, execute_graph_manifest
    import hashlib
    record = editor.database.asset(asset_id)
    if record is None:
        raise KeyError(asset_id)
    before = hashlib.sha256(record.source_path.read_bytes()).hexdigest()
    if not 1 <= len(cases) <= 64 or not output_path or any(not key for key in output_path.split(".")):
        raise ValueError("Supply 1–64 Boolean cases and an exact native output_path.")
    values = editor.gameplay_classes.resolve(asset_id)
    declared = {str(row["name"]): row for row in values.get("variables", ())}
    for case in cases:
        if not isinstance(case.get("expected"), bool) or not isinstance(case.get("properties"), Mapping):
            raise ValueError("Each case requires Boolean properties and expected result.")
        for name, value in case["properties"].items():
            if type(value) is not bool or name not in declared or declared[name].get("type") not in {"bool", "boolean"}:
                raise ValueError("Cases must target declared Boolean members: " + name)
    manifest = editor.gameplay_classes.debug_manifest(asset_id)
    results = []
    for case in cases:
        variables = {name: deepcopy(row.get("default")) for name, row in declared.items()}
        variables.update(case["properties"])
        context = GraphExecutionContext(metadata={"variables": variables})
        execution = execute_graph_manifest(manifest, context)
        receipt = execution.to_dict()
        actual = receipt.get("outputs", {})
        for key in output_path.split("."):
            actual = actual.get(key) if isinstance(actual, dict) else None
        passed = execution.ok and type(actual) is bool and actual == case["expected"]
        results.append({"properties": dict(case["properties"]), "actual": actual,
                        "expected": case["expected"], "passed": passed, "execution": receipt})
    unchanged = hashlib.sha256(record.source_path.read_bytes()).hexdigest() == before
    return {"ok": unchanged and all(row["passed"] for row in results), "cases": results,
            "source_unchanged": unchanged, "execution": "actual_native_graph_runtime"}


def set_gameplay_boolean_expression(
    editor, asset_id, expression, *, node_id, variables, preserve_existing,
):
    from tech_connector.services.boolean_expression_service import parse_boolean_expression, guarded_boolean_cases
    _, members, cases = parse_boolean_expression(expression)
    if not node_id.isidentifier() or node_id.startswith("_"):
        raise ValueError("Choose a public Boolean output node identifier")
    original = editor.gameplay_classes.properties(asset_id)
    if type(preserve_existing) is not bool:
        raise ValueError("preserve_existing must be a Boolean")
    if preserve_existing:
        previous = [node for node in (original.get('event_graph') or {}).get('nodes') or [] if node.get('id') == node_id]
        if len(previous) != 1 or previous[0].get('opcode') != 'logic.boolean_gate':
            raise ValueError('Inspect one existing Boolean output before adding a guard')
        old_expression = previous[0].get('parameters', {}).get('expression', '')
        _, old_members, old_cases = parse_boolean_expression(old_expression)
        observed = editor.evaluate_gameplay_boolean_gate(asset_id, old_cases, output_path=node_id)
        if not observed.get('ok') or not observed.get('source_unchanged'):
            raise ValueError('The existing Boolean gate could not be independently verified')
        baseline = {'members':old_members, 'outputs':''.join('1' if row['actual'] else '0' for row in observed['cases'])}
        cases = guarded_boolean_cases(expression, baseline)
        expression = '(' + old_expression + ') and (' + expression + ')'
        _, members, _ = parse_boolean_expression(expression)
    values = deepcopy(original)
    declared = {row["name"]: row for row in editor.gameplay_classes.resolve(asset_id).get("variables") or []}
    new_variables = list(variables)
    if len(new_variables) > 6:
        raise ValueError("At most six new Boolean variables are supported")
    for row in new_variables:
        name = row.get("name")
        if (not isinstance(name, str) or name not in members or name in declared
                or set(row) - {"name", "default_value", "instance_editable"}
                or type(row.get("default_value", False)) is not bool
                or type(row.get("instance_editable", True)) is not bool):
            raise ValueError("Declare unique new Boolean members used by the expression")
        variable = {"name": name, "type": "bool", "default": row.get("default_value", False),
                    "instance_editable": row.get("instance_editable", True), "replication": "local"}
        declared[name] = variable
        values.setdefault("variables", []).append(variable)
    if any(name not in declared or declared[name].get("type") not in {"bool", "boolean"}
           or type(declared[name].get("default")) is not bool for name in members):
        raise ValueError("Expression members must be declared Boolean variables")
    graph = values.setdefault("event_graph", {"entry_event": "On Begin Play", "nodes": [], "connections": []})
    nodes = graph.setdefault("nodes", [])
    matches = [node for node in nodes if node.get("id") == node_id]
    if len(matches) > 1 or matches and matches[0].get("opcode") != "logic.boolean_gate":
        raise ValueError("The requested node ID is occupied by another operation")
    node = matches[0] if matches else {"id": node_id, "opcode": "logic.boolean_gate", "title": "Boolean Gate"}
    node["parameters"] = {"expression": expression}
    if not matches:
        nodes.append(node)
    editor._save_valid_gameplay_class(asset_id, values)
    try:
        verification = editor.evaluate_gameplay_boolean_gate(asset_id, cases, output_path=node_id)
        if not verification["ok"]:
            raise RuntimeError("Native Boolean gate did not pass every runtime case")
    except Exception:
        editor._save_valid_gameplay_class(asset_id, original)
        raise
    return {"ok": True, "asset_id": asset_id, "node_id": node_id, "expression": expression, "preserve_existing": preserve_existing,
            "verification": verification, "scope": "Native event-graph Boolean output; other nodes/connections preserved"}
