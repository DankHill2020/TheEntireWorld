"""Bind already-planned reads to individual rows in registered batch edits."""
from __future__ import annotations

import copy
import json


def batch_identity_conflict(pending, descriptor, args, number):
    """Catch incompatible creates before dispatch using the registered row identity.

    A query key need not be unique. Only an explicit creation identity lets
    us compare rows. A different mutation could rename or remove an object.
    """
    if not descriptor.mutates_project:
        return ""
    spec = (getattr(descriptor, "invocation_contract", {}) or {}).get("row_inspection") or {}
    keys = spec.get("creation_identity")
    port = args.get("session_port")
    if not keys or (port is not None and type(port) not in (int, str)):
        pending.clear()
        return ""
    scope = (args["host"], port, args["operation"])
    if pending.get("scope") != scope:
        pending.clear()
        pending["scope"] = scope
    shared = {**descriptor.optional, **args.get("params", {})}
    rows = shared.pop(spec["rows"], None)
    if not isinstance(rows, list):
        pending.clear()
        return ""
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        identity = tuple(row.get(k) for k in keys)
        if not all(isinstance(x, str) and x.strip() for x in identity):
            continue
        if spec.get("case_insensitive"):
            identity = tuple(x.casefold() for x in identity)
        prior = pending.get(identity)
        if prior:
            earlier, earlier_index, old_row, old_shared = prior
            if earlier != number and old_row == row and old_shared == shared:
                continue  # A later, identical placement can be an intentional reuse.
            differences = sorted(k for k in shared.keys() | old_shared.keys()
                                 if k not in old_shared or k not in shared or old_shared[k] != shared[k])
            detail = (" Conflicting batch arguments: " + ", ".join(differences) + ".") if differences else ""
            return (f"Calls {earlier} and {number} repeat a creation identity in "
                    f"{spec['rows']}[{earlier_index}] and {spec['rows']}[{index}].{detail} "
                    "Group rows by their shared arguments and supply each target once.")
        pending[identity] = number, index, row, shared
    return ""


def _row_checks(spec, values, row, writer, index, *, source_id=None):
    checks = []
    for field, binding in spec["checks"].items():
        if "receipt" in binding:
            value = {"from_action": source_id or f"planned_{writer}",
                     "result_path": binding["receipt"].replace("{index}", str(index))}
        elif "row" in binding:
            value = row.get(binding["row"])
        else:
            value = values.get(binding["parameter"])
        if value is None:
            continue
        if value == "" and "empty" in binding:
            value = binding["empty"]
        comparison = ({"approx": copy.deepcopy(value), "tolerance": binding["tolerance"]}
                      if "tolerance" in binding else {"equals": copy.deepcopy(value)})
        checks.append({"path": "result." + field, **comparison,
                       "name": f"Verify {field} from independent host readback"})
    return checks


def bind_row_inspections(calls):
    """Enrich exact post-edit reads without inventing tools, targets or extra calls.

    A single checked row cannot authorize replay of a whole batch. Do not
    populate inspection_source_calls. Only registry metadata, never a plan's
    descriptions or proposed contracts, defines the available observations.
    """
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    if not any(call.get("action_type") == "query_dcc" for call in calls):
        return
    pending = {}
    for number, call in enumerate(calls, 1):
        args = call.get("arguments") or {}
        host, key, port = args.get("host"), args.get("operation"), args.get("session_port")
        params = args.get("params", {})
        if not (isinstance(host, str) and isinstance(key, str) and isinstance(params, dict)
                and (port is None or type(port) in (int, str))):
            pending.clear()
            continue
        scope = (host, port)
        if call.get("action_type") == "query_dcc":
            if scope not in pending:
                continue
            _, reader, targets = pending[scope]
            if key != reader or not all(isinstance(v, str) for v in params.values()):
                continue
            match = targets.get(json.dumps(params, sort_keys=True))
            if match:
                checks = _row_checks(*match)
                # Recompute controller checks on a revised proposal, preserving
                # unrelated assertions, including additional ones on that field.
                generated = {(item["path"], item["name"]) for item in checks}
                previous = [item for item in call.get("expected_outcomes") or []
                            if not isinstance(item, dict)
                            or (str(item.get("path")), str(item.get("name"))) not in generated]
                call["expected_outcomes"] = previous + checks
            continue

        # Do not carry earlier state through an intervening arbitrary edit.
        if call.get("action_type") != "execute_dcc":
            pending.clear()
            continue
        descriptor = registered_dcc_operation(host, key)
        spec = (getattr(descriptor, "invocation_contract", {}) or {}).get("row_inspection")
        if not spec or not descriptor.mutates_project:
            pending.pop(scope, None)
            continue
        inspector = registered_dcc_operation(host, spec["operation"])
        if inspector is None or inspector.mutates_project or not inspector.context_read_safe:
            raise ValueError("A batch inspector must be a registered safe read")
        values = {**descriptor.optional, **params}
        rows = values.get(spec["rows"])
        if not isinstance(rows, list) or not spec.get("params"):
            pending.pop(scope, None)
            continue
        if scope not in pending or pending[scope][0] != key:
            pending[scope] = key, spec["operation"], {}
        targets = pending[scope][2]
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                continue
            target = {k: row.get(v) for k, v in spec["params"].items()}
            if any(not isinstance(v, str) or not v.strip() for v in target.values()):
                continue
            identity = json.dumps(target, sort_keys=True)
            # A repeated target is ambiguous. Never choose a first or last row.
            targets[identity] = None if identity in targets else (spec, values, row, number, index)
