"""Keep execution and verification edges together during plan revision."""
from __future__ import annotations

import copy
import json

from ..execution_conditions import guard_fields
from ..task_graph import same_value


# The same fields define a call for review, revision and approval. A reason
# is presentation text and cannot change what a user approved.
CALL_FIELDS = ("action_type", "arguments", "expected_outcomes", "inspection_source_calls",
               "check_ids", "depends_on", "dependencies", "inspection_source_actions")


def call_projection(row):
    return {key: row[key] for key in CALL_FIELDS if key in row}


def discovery_revision(plan, lookup):
    """Drop unavailable tool definitions, never the rest of the dependency graph."""
    retained = []
    unavailable = []
    for index, call in enumerate(plan.get("function_calls") or [], 1):
        args = call.get("arguments") or {}
        key = f"planned_{index}"
        if (call.get("action_type") in ("execute_dcc", "query_dcc")
                and not lookup(args.get("host", ""), args.get("operation", ""))):
            unavailable.append(key)
            continue
        retained.append(dict(copy.deepcopy(call), call_id=key))
    reason = "Use refreshed contracts. Retain valid actions and checks; repair missing dependencies."
    if unavailable:
        reason += " Replace unavailable slots: " + ", ".join(unavailable) + "."
    return {"planning_failure": reason, "function_calls": retained}



def _indices(row, prefix):
    from ..task_graph import references
    yield from references(row, prefix)


def retained_calls(calls, preserve=None):
    """A filtered repair packet is a view of the original graph, never a new numbering."""
    prefix = "mcp" if all(str(r.get("action_type", "")).startswith("mcp_") for r in calls) else "planned"
    indexed = {row.get("call_id") or f"{prefix}_{i}": row for i, row in enumerate(calls, 1)}
    if len(indexed) != len(calls):
        raise ValueError("Ambiguous duplicate operation identity")
    keep = set(indexed if preserve is None else preserve)
    pending = list(keep)
    while pending:
        key = pending.pop()
        for parent in _indices(indexed.get(key, {}), prefix):
            if parent not in keep:
                keep.add(parent)
                pending.append(parent)
    return [dict(copy.deepcopy(row), call_id=key) for key, row in indexed.items() if key in keep]


def rebind_positions(calls, positions):
    """Each edge is mapped from the original position, even for shared subobjects."""
    def moved(key):
        if not isinstance(key, str) or key not in positions:
            raise ValueError(f"Missing dependency {key!r} during plan revision. Restore its producer first.")
        return positions[key]

    def update(value):
        if isinstance(value, dict):
            return {key: moved(child)
                    if key == "from_action"
                    else update(child) for key, child in value.items()}
        if isinstance(value, (list, tuple)):
            return type(value)(update(item) for item in value)
        return value

    calls = update(calls)
    for row in calls:
        for source in (row, row.get("metadata")):
            if isinstance(source, dict) and source.get("conditional_on"):
                source["conditional_on"] = moved(source["conditional_on"])
        for field in ("depends_on", "dependencies", "inspection_source_actions"):
            links = row.get(field)
            if isinstance(links, (list, tuple)):
                row[field] = type(links)(moved(k) for k in links)
            elif links:
                row[field] = moved(links)
        if isinstance(row.get("inspection_source_calls"), (list, tuple)):
            refs = row["inspection_source_calls"]
            prefix = "mcp" if positions and all(k.startswith("mcp_") for k in positions) else "planned"
            row["inspection_source_calls"] = [
                int(moved(f"{prefix}_{n}" if type(n) is int else None).split("_")[1]) for n in refs]
    return calls


def _restore_omitted_defaults(original, candidate):
    """Restore explicit defaults for revalidation, never guess identities or change supplied data."""
    if original.get("action_type") not in ("execute_dcc","query_dcc"):
        return None
    old, new = original.get("arguments") or {}, candidate.get("arguments") or {}
    params, supplied = old.get("params"), new.get("params")
    if (not isinstance(params, dict) or not isinstance(supplied, dict) or not supplied
            or not supplied.keys() < params.keys() or not old.get("host") or not old.get("operation")):
        return None
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    op = registered_dcc_operation(old["host"], old["operation"])
    fields = (getattr(op, "input_schema", None) or {}).get("properties", {})
    omitted = params.keys() - supplied.keys()
    if any(not isinstance(fields.get(k),dict) or "default" not in fields[k]
           or not same_value(fields[k]["default"],params[k]) for k in omitted):
        return None
    return {**candidate,"arguments":{**new,"params":{**supplied, **{k:params[k] for k in omitted}}}}


def carry_forward(previous, proposed, coverage):
    """Link already covered operations to their original dependencies before review.

    Only carry obligations, never synthesize a missing side effect or an
    authorization to replay one. A contested operation must be reviewed anew.
    """
    keep = {key for row in coverage.values() if row.get("status") == "covered"
            for key in row.get("call_ids") or ()}
    if not keep:
        return proposed
    contested = {key for row in coverage.values() if row.get("status") != "covered"
                 for key in row.get("call_ids") or ()}
    calls = copy.deepcopy(proposed)
    prefix = "mcp" if all(str(r.get("action_type", "")).startswith("mcp_") for r in calls) else "planned"
    positions = {}
    changed = set()
    cursor = 0

    def signature(row):
        return json.dumps([row.get("action_type"), row.get("arguments"), guard_fields(row)],
                          sort_keys=True, allow_nan=False)

    def values(row, field):
        raw = row.get(field)
        if raw is None:
            return ()
        if isinstance(raw, (list, tuple)):
            return raw
        if isinstance(raw, str) and field in ("depends_on", "dependencies", "inspection_source_actions"):
            return (raw,)
        raise ValueError(f"Expected an ordered collection of {field} during plan revision.")

    def contains(row, field, item):
        return any(same_value(item, other) for other in values(row, field))

    candidates = {}
    for index, call in enumerate(calls):
        candidates.setdefault(signature(call), []).append(index)
    for row in retained_calls(previous, keep):
        key = row["call_id"]
        if not row.get("action_type"):
            continue
        if any(parent in changed for parent in _indices(row, prefix)):
            changed.add(key)
            continue
        original, = rebind_positions([row], positions)
        identity = signature(original)
        matches = [i for i in candidates.get(identity, ()) if i >= cursor]
        if key in contested:
            # A citation in a failed clause is not a change to this invocation.
            # Carry obligations through intact producers. A real replacement
            # needs fresh review of its descendants, without stale evidence.
            matches = [i for i in matches if same_value(call_projection(original), call_projection(calls[i]))]
            if not matches:
                changed.add(key)
                continue
            if len(matches) > 1:
                raise ValueError(f"Ambiguous retained producer {key} during plan revision.")
        if not matches:
            restored = [(i, full) for i in range(cursor, len(calls))
                        if (full := _restore_omitted_defaults(original, calls[i])) and signature(full) == identity]
            if len(restored) == 1:
                index, restored_call = restored[0]
                calls[index] = restored_call
                matches = [index]
        if not matches:
            raise ValueError(f"Restore {key} and its original inputs in order, including producer references.")
        if len(matches) > 1:
            # Identical reads may occur on opposite sides of a mutation.
            # Never move an observation to an arbitrary matching read.
            matches = [i for i in matches if all(contains(calls[i], field, v)
                       for field in ("check_ids", "inspection_source_calls", "expected_outcomes", "depends_on",
                                     "dependencies", "inspection_source_actions")
                       for v in values(original, field))]
            if not matches:
                raise ValueError(f"Preserve the exact verification bindings for {key}.")
        index = matches[0]
        cursor = index + 1
        positions[key] = f"{prefix}_{cursor}"
        candidate = calls[index]
        if any(not contains(candidate, "inspection_source_calls", n)
               for n in values(original, "inspection_source_calls")):
            raise ValueError(f"Missing independent inspection binding for {key}.")
        for field in ("check_ids", "expected_outcomes", "depends_on", "dependencies", "inspection_source_actions"):
            missing = [item for item in values(original, field) if not contains(candidate, field, item)]
            if missing:
                candidate[field] = [*values(candidate, field), *missing]
    return calls


def outline_steps(rows):
    """Keep explicit edges between original rows when inserting new ordered steps."""
    moved = {r["step_id"]: f"step_{i}" for i, r in enumerate(rows, 1) if r.get("step_id")}
    result = []
    for i, row in enumerate(rows, 1):
        parents = [moved[key] for key in row.get("depends_on") or ()]
        if i > 1:
            parents.append(f"step_{i-1}")
        result.append({**row, "step_id": f"step_{i}", "action": "plan",
                       "depends_on": list(dict.fromkeys(parents))})
    return result
