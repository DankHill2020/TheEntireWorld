"""Project the same typed readback fields for proposed calls and completed reports.

Only a controller check on a public numeric/boolean property is reportable.
Expected values or explicit measurement types describe the shape. Neither
is a fallback for missing data.
"""
from __future__ import annotations

import json
import math
import re


_ROOTS = {"query_dcc": "result.", "mcp_read_tool": "structured_content."}
_FIELD = re.compile(r"(?:[A-Za-z_][A-Za-z_0-9]{0,39}|\d{1,5})(?:\.(?:[A-Za-z_][A-Za-z_0-9]{0,39}|\d{1,5})){0,7}")
_PRIVATE = re.compile(
    r"password|passwd|secret|token|auth|credential|cookie|private|key|(?<![a-z])pin|otp|session|"
    r"account|payment|credit|email|phone|license|address|path|file|url|headers?|signature",
    re.I,
)


def _number(value):
    return (type(value) is int and value.bit_length() <= 64
            or type(value) is float and math.isfinite(value))


def _shape(value):
    if type(value) is bool:
        return {"type": "boolean"}
    if _number(value):
        return {"type": "number"}
    if isinstance(value, (tuple, list)) and 1 <= len(value) <= 4 and all(map(_number, value)):
        return {"type": "vector", "length": len(value)}
    return None


def _fields(kind, checks):
    root = _ROOTS.get(kind)
    if not root or not isinstance(checks, list):
        return
    seen = set()
    for index, check in enumerate(checks):
        if not isinstance(check, dict):
            continue
        path = check.get("path")
        if not isinstance(path, str) or not path.startswith(root) or path in seen:
            continue
        if not _FIELD.fullmatch(path[len(root):]) or _PRIVATE.search(path.replace("_", "")):
            continue
        if len(check.keys() & {"equals", "approx", "contains", "exists", "truthy", "measure"}) != 1:
            continue
        if "measure" in check:
            if check["measure"] not in ("number", "boolean"):
                continue
            shape = {"type": check["measure"]}
        else:
            wanted = check.get("equals", check.get("approx"))
            if "approx" in check and check.get("normalize_expected"):
                from tech_connector.game_engine.integration.dcc_operation_service import normalize_inspection_expected
                try:
                    wanted = normalize_inspection_expected(wanted, check["normalize_expected"])
                except (ValueError, TypeError):
                    continue
            shape = _shape(wanted)
            if "approx" in check and "tolerance" in check and (
                    not _number(check["tolerance"]) or check["tolerance"] < 0):
                continue
        if shape and not (shape["type"] == "boolean" and "approx" in check):
            seen.add(path)
            yield index, {"path": path, **shape}


def measurement_schema():
    return {"type": "array", "items": {
        "type": "object", "required": ["path", "measure"], "additionalProperties": False,
        "properties": {"path": {"type": "string"}, "measure": {"enum": ["number", "boolean"]}}}}


def valid_measurement(kind, check, *actual):
    """A type-only observation never asserts a desired value or verifies a mutation."""
    field = next(_fields(kind, [check]), None)
    return bool(field and "measure" in check and (
        not actual or _shape(actual[0]) == {"type": check["measure"]}))


def planned_observations(function_calls, *, comparisons_only=False):
    """Conditional schema only. Dispatch and actual measurements are still pending."""
    if not function_calls or not all(isinstance(c, dict) for c in function_calls):
        return {}
    prefix = "mcp" if all(str(c.get("action_type")).startswith("mcp_") for c in function_calls) else "planned"
    schema = {}
    for i, call in enumerate(function_calls, 1):
        key = f"{prefix}_{i}"
        if call.get("call_id", key) != key:
            return {}
        fields = [field for j, field in _fields(call.get("action_type"), call.get("expected_outcomes"))
                  if not comparisons_only or "measure" not in call["expected_outcomes"][j]]
        if fields:
            schema[key] = fields
    return schema


def inspection_conflict(args, raw, ports, *, require_target=False):
    """Check an actual DCC dispatch against the resolved request, before consuming its fields."""
    from .execution_contracts import has_receipt_fields
    from .task_graph import same_value
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    host, operation = args.get("host"), args.get("operation")
    params = args.get("params") or {}
    body = raw.get("result")
    if host == "unreal" and operation in {"verification.inspect_effect", "verification.inspect_project_settings"}:
        from .unreal.unreal_readback_contracts import readback_conflict
        problem = readback_conflict(operation, params, body)
        if problem:
            return problem
    for envelope in (raw, body if has_receipt_fields(body) else {}):
        if (envelope.get("dry_run") or envelope.get("preview_only")
                or envelope.get("status") in ("dry_run", "preview", "preview_only", "planned")):
            return "A preview cannot establish current host state."
    if any(k in raw and args.get(k) and raw[k] != args[k] for k in ("host", "operation")):
        return "Inspection returned a different host or operation."
    if any(port is not None and "session_port" in raw and port != raw["session_port"]
           for port in (args.get("session_port"), ports.get(host))):
        return "Inspection returned a different session."
    if "params" in raw and not same_value(raw["params"], params):
        return "Inspection returned different query parameters."
    reader = registered_dcc_operation(host, operation)
    identity = (getattr(reader, "invocation_contract", None) or {}).get("result_identity") or {}
    for field, key in identity.items():
        if isinstance(body, dict) and field in body:
            if key not in params or not same_value(body[field], params[key]):
                return "Inspection returned a different target."
        elif require_target:
            return "Inspection omitted the target identity."
    if require_target and not identity and not (params and "params" in raw):
        return "Inspection did not confirm the target."
    return ""


def _matches_read(action, result, raw, ports, *, differences=False, results=None, require_target=False):
    kind = action["type"]
    args = action.get("args") or action.get("input") or {}
    expected_success = not differences
    if (result.get("ok") is not expected_success or result.get("action_type") != kind
            or result.get("action_id") != action["id"] or result.get("retry_count")
            or raw.get("ok") is not True or raw.get("status") != "completed"
            or raw.get("dry_run") or raw.get("preview_only") or raw.get("requires_reconciliation")
            or differences and result.get("failure_category") != "outcome_failure"):
        return False
    if results is not None:
        from .execution_results import OutputReferenceResolutionError, resolve_output_references
        try:
            args = resolve_output_references(args, results, strict=True)
        except OutputReferenceResolutionError:
            return False
    if kind == "mcp_read_tool":
        from .task_graph import same_value
        return (("arguments" not in raw or same_value(raw["arguments"], args.get("arguments", {})))
                and raw.get("read_only") is True and args.get("server") and args.get("tool")
                and args["server"] == raw.get("server") and args["tool"] == raw.get("tool"))
    if not (args.get("host") and args.get("operation") and args["host"] == raw.get("host")
            and args["operation"] == raw.get("operation")):
        return False
    if inspection_conflict(args, raw, ports, require_target=require_target):
        return False
    return all(port is None or port == raw.get("session_port")
               for port in (args.get("session_port"), ports.get(args["host"])))


def controller_outcomes(result):
    """Exclude host-provided diagnostics from independent pass counts."""
    if (result.get("raw_result") or {}).get("dry_run"):
        return []
    return [row for row in result.get("validation_results") or []
            if row.get("type") == "outcome" and row.get("validation_origin") == "controller"]


def observed_fields(graph, results, statuses):
    """Return only confirmed observations matching the exact call, check and raw receipt."""
    return _read_fields(graph, results, statuses, differences=False)


def field_discrepancies(graph, results, statuses):
    """Report differences only for a successful read whose controller comparison failed."""
    return _read_fields(graph, results, statuses, differences=True)


def measured_difference(check, value):
    """Only a concrete, typed discrepancy can justify an automatic write."""
    shape = _shape(value)
    if not shape or "equals" in check and _shape(check["equals"]) != shape:
        return False
    return bool(_difference(check, value))


def _difference(check, value):
    from tech_connector.services.action_execution_engine import _outcome_equal
    if "equals" in check and not _outcome_equal(value, check["equals"]):
        return {"expected": check["equals"]}
    if "approx" not in check:
        return None
    from tech_connector.game_engine.integration.dcc_operation_service import normalize_inspection_expected
    tol = check.get("tolerance", 1e-6)
    if not _number(tol) or tol < 0:
        return None
    try:
        wanted = normalize_inspection_expected(check["approx"], check.get("normalize_expected") or "")
    except (ValueError, TypeError):
        return None
    if _shape(wanted) != _shape(value):
        return None
    pairs = zip(value, wanted) if isinstance(wanted, (tuple, list)) else [(value, wanted)]
    if any(not math.isclose(v, w, rel_tol=0, abs_tol=tol) for v, w in pairs):
        return {"expected": wanted, "tolerance": tol}
    return None


def _read_fields(graph, results, statuses, *, differences):
    from tech_connector.services.action_execution_engine import _outcome_equal, _result_path_state

    observations = {}
    expected_success = not differences
    states = {"failed", "blocked"} if differences else {"completed"}
    for action in graph.get("actions") or []:
        key, kind = action.get("id"), action.get("type")
        checks = action.get("expected_outcomes")
        if (kind not in _ROOTS or not isinstance(checks, list) or not checks
                or (statuses.get(key) or {}).get("status") not in states):
            continue
        result = results.get(key) or {}
        raw = result.get("raw_result") or {}
        if not _matches_read(action, result, raw, graph.get("dcc_session_ports") or {},
                             differences=differences, results=results):
            continue
        rows = controller_outcomes(result)
        if len(rows) != len(checks):
            continue
        for i, field in _fields(kind, checks):
            row = rows[i]
            if (row.get("type") != "outcome" or row.get("passed") is not expected_success
                    or not _outcome_equal(row.get("expected"), checks[i])):
                continue
            path = field["path"]
            found, value = _result_path_state(raw, path)
            shape = _shape(value)
            if (found and shape and field == {"path": path, **shape}
                    and _outcome_equal(row.get("observed"), value)):
                if differences:
                    comparison = _difference(checks[i], value)
                    if not comparison:
                        continue
                    field = {**field, **comparison}
                observations.setdefault(key, []).append({**field, "value": list(value) if isinstance(value, tuple) else value})
    return observations


def observation_lines(plan, report):
    """Use only the reviewed field paths and actual controller-confirmed numeric data."""
    if report.get("status") != "completed" or not report.get("observations"):
        return []
    return _read_lines(plan, report, "observations", observed_fields)


def discrepancy_lines(plan, report):
    if report.get("status") not in ("failed", "partial_failure") or not report.get("discrepancies"):
        return []
    return _read_lines(plan, report, "discrepancies", field_discrepancies)


def _read_lines(plan, report, column, project):
    from tech_connector.services.action_execution_engine import _outcome_equal
    graph = (report.get("validation") or {}).get("graph") or {}
    def bindings(record):
        return [(a.get("id"), a.get("type"), a.get("args"), a.get("expected_outcomes"))
                for a in record.get("actions") or []]
    if not _outcome_equal(bindings(plan), bindings(graph)):
        return []
    confirmed = project(graph, report.get("results") or {}, report.get("action_statuses") or {})
    lines = []
    sources = {a.get("id"): n for n, a in enumerate(plan.get("actions") or [], 1)}
    for index, action in enumerate(plan.get("actions") or [], 1):
        key = action.get("id")
        fields = confirmed.get(key)
        if not fields or not _outcome_equal(report[column].get(key), fields):
            continue
        # Never render arbitrary target names, host messages, or invocation IDs.
        if column == "discrepancies":
            label = "Readback mismatch"
            values = [r["path"].split(".", 1)[1] + " expected " + json.dumps(r["expected"])
                      + (f" ± {r['tolerance']}" if "tolerance" in r else "")
                      + ", read " + json.dumps(r["value"]) for r in fields]
        else:
            label = "Readback"
            values = [r["path"].split(".", 1)[1] + "=" + json.dumps(r["value"]) for r in fields]
        args = action.get("args") or {}
        params = args.get("params") or args.get("arguments") or {}
        refs = {v["from_action"] for v in params.values() if isinstance(v, dict)
                and isinstance(v.get("from_action"), str) and v["from_action"] in sources}
        target = f" for step {sources[next(iter(refs))]}" if len(refs) == 1 else ""
        lines.append(f"{label} from step {index}{target} · " + ", ".join(values))
    return lines
