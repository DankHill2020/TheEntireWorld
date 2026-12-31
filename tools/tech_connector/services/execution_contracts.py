"""Shared receipt and schema boundaries. An acknowledgement is not a measured outcome."""
from __future__ import annotations

def inspection_inputs(contract, values):
    """Bind a registered reader identically during planning and reconciliation."""
    values = {**(contract.get("parameter_defaults") or {}), **values}
    params = dict(contract.get("literal_params") or {})
    for group in ("params", "singleton_params"):
        for name, source in (contract.get(group) or {}).items():
            if name in params or source not in values:
                return None
            params[name] = [values[source]] if group == "singleton_params" else values[source]
    if expression_field := contract.get("boolean_cases_from"):
        # A guard added to existing logic needs a separate baseline. Checking
        # just the new expression would prove a different function.
        if values.get("preserve_existing", False) is not False or "cases" in params:
            return None
        from .boolean_expression_service import parse_boolean_expression
        try:
            params["cases"] = parse_boolean_expression(values.get(expression_field))[2]
        except (ValueError, SyntaxError, RecursionError):
            return None
    # Choose a reader variant from the reviewed inputs, never from a model
    # suggestion or a write receipt. Recovery uses this same binding.
    for variant in contract.get("reader_variants", ()):
        if params.get(variant["parameter"]) not in variant["except_values"]:
            params.update(variant["literal_params"])
            break
    return params


PENDING = frozenset({
    "accepted", "submitted", "pending", "queued", "running", "in_progress", "started",
    "processing", "outcome_unknown", "execution_continues_in_unreal", "unverified",
    "partial", "partial_failure", "timed_out", "timeout", "interrupted", "incomplete",
    "pending_verification", "partial_success", "dispatching", "deferred",
})
FINISHED = frozenset({"completed", "succeeded", "success", "ok", "done", "verified", "applied", "saved"})


def operation_coverage(hosts=None):
    """Census of offline declarations. Never equate registration with runtime proof."""
    from collections import Counter
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    from ._result_index import RESULTS

    defaults = {host for host, _ in RESULTS}
    selected = defaults if hosts is None else ({hosts} if isinstance(hosts, str) else set(hosts))
    rows, unavailable = [], []
    for host in sorted(selected):
        registry = dcc_operation_registry(host)
        if not registry:
            unavailable.append(host)
        for key in sorted(registry):
            op = _describe(host, key, registry)
            checks = op["inspections"]
            valid = [row for row in checks if row["registered"] and row["read_only"]]
            temporary = [row for row in checks if row["registered"] and row["temporary"]]
            mode = ("read" if not op["mutates_project"] else
                    "declared_reader" if valid else "approval_required_sampler" if temporary else "invalid_reader" if checks else "requires_other_evidence")
            rows.append({"host": host, "operation": key, "verification": mode,
                         "wrapper": op["wrapper_contract"]["status"],
                         "binding_source": op["wrapper_contract"].get("source", op["wrapper_contract"]["status"]),
                         "recovery": ("manual_handoff" if op["wrapper_contract"]["status"] == "manual_handoff"
                                      else "no_write" if not op["mutates_project"]
                                      else "matched_reader_required" if valid else "requires_explicit_evidence"),
                         "findings": op["wrapper_contract"]["findings"],
                         "result_kind": op["output"]["result_kind"],
                         "creation_identity": op["invocation"].get("creation_identity") or [],
                         "idempotent": op["idempotent"] is True,
                         "readers": [row["contract"]["operation"] for row in valid],
                         "reviewed_state_options":op["reviewed_state_options"],
                         "samplers": [row["contract"]["operation"] for row in temporary],
                         "invalid_readers": [row["contract"].get("operation") for row in checks
                                             if row not in valid and row not in temporary]})
    return {"operations": rows, "unavailable": unavailable, "live_verified": False,
            "counts": {key: dict(Counter(row[key] for row in rows))
                       for key in ("host", "verification", "wrapper", "result_kind")}}


def describe_operation_contract(host, operation):
    """Resolve a single declared host operation without probing or starting the application."""
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry

    host = str(host).strip().casefold()
    registry = dcc_operation_registry(host)
    return _describe(host, operation, registry)


def _describe(host, operation, registry):
    from copy import deepcopy
    from .result_contracts import result_contract
    descriptor = registry.get(operation)
    if descriptor is None:
        return {"host": host, "operation": operation, "registered": False,
                "registry_available": bool(registry), "live_availability": "unknown"}

    from .dcc_argument_schema_service import executable_argument_contract
    schema, implementation = executable_argument_contract(host, descriptor)
    invocation = getattr(descriptor, "invocation_contract", {}) or {}
    inspections = []
    for kind, spec in (("object", getattr(descriptor, "inspection", None)),
                       ("row", invocation.get("row_inspection"))):
        if not spec:
            continue
        reader = registry.get(spec.get("operation"))
        inspections.append({
            "scope": kind, "contract": spec, "registered": reader is not None,
            "read_only": reader is not None and getattr(reader, "mutates_project", None) is False,
            "temporary": (getattr(reader, "invocation_contract", {}) or {}).get("temporary_inspection_only") is True,
            "context_read_safe": getattr(reader, "context_read_safe", False) is True,
        })
    for kind in ("translation_inspection", "transform_inspection", "actor_inspection", "edit_inspection"):
        spec = invocation.get(kind)
        if not spec:
            continue
        reader = registry.get(spec.get("operation"))
        safe = (reader is not None and getattr(reader, "mutates_project", None) is False
                and getattr(reader, "context_read_safe", False) is True)
        inspections.append({"scope":kind, "contract":spec, "registered":reader is not None,
                            "read_only":safe, "temporary":False, "context_read_safe":safe})
    from .state_inspection import review_options
    return deepcopy({
        "reviewed_state_options":review_options(host, operation, descriptor),
        "host": host, "operation": operation, "registered": True, "live_availability": "unknown",
        "callable": descriptor.function, "description": getattr(descriptor, "description", "") or descriptor.label,
        "required": list(schema.get("required", descriptor.required)), "defaults": descriptor.optional,
        "input_schema": schema, "wrapper_contract": implementation,
        "output": result_contract(descriptor), "invocation": invocation,
        "mutates_project": descriptor.mutates_project, "idempotent": getattr(descriptor, "idempotent", False),
        "inspections": inspections, "requires_live_verification": bool(descriptor.mutates_project),
    })


def schema_issue(schema, value, label):
    if schema is None or schema == {}:
        return ""
    from jsonschema import Draft202012Validator
    from jsonschema.exceptions import SchemaError
    from referencing import Registry
    from referencing.exceptions import Unresolvable
    try:
        Draft202012Validator.check_schema(schema)
        error = next(Draft202012Validator(schema, registry=Registry()).iter_errors(value), None)
    except (Unresolvable, SchemaError, ValueError, TypeError, RecursionError) as exc:
        return f"Invalid {label} contract ({type(exc).__name__})"
    if not error:
        return ""
    return f"{label} contract violation at {error.json_path}: {error.message[:240]}"


def has_receipt_fields(value):
    """An inspection may return error lists, exception text or exit codes as the requested data."""
    return isinstance(value, dict) and bool(value.keys() & {
        "ok", "success", "verified", "python_ok", "requires_reconciliation", "requires_confirmation",
        "isError", "is_error", "status", "error", "exception_message",
    })


def receipt_problem(raw, *, require_signal=True):
    """Read control fields only on receipt envelopes, never arbitrary application subtrees."""
    from tech_connector.game_engine.integration.pipeline_operation_runtime_service import host_result_failed

    status = str(raw.get("status") or "").strip().casefold()
    if status in PENDING or raw.get("requires_reconciliation"):
        return "Execution has no confirmed terminal outcome."
    if raw.get("requires_confirmation") or status in {"confirmation_required", "approval_required", "missing_slots",
                                                      "unsupported", "validation_failed", "not_run", "skipped"}:
        return "Operation did not execute."
    if host_result_failed(raw) or status in {"rejected", "cancelled", "canceled", "blocked", "aborted"}:
        return "Execution reported failure."
    for key in ("ok", "success", "verified", "python_ok"):
        if key in raw and raw[key] is not True:
            return f"Receipt {key} is not explicitly true."
    if raw.get("isError") or raw.get("is_error"):
        return "Tool reported an error."
    if any(raw.get(k) for k in ("error", "errors", "exception", "exception_message", "traceback", "exception_type")):
        return "Receipt includes an execution error."
    code = raw.get("exit_code")
    if code is not None and not (type(code) is int and code == 0 or code == "0"):
        return "Invalid or unsuccessful process exit."
    if require_signal and not (status in FINISHED or code is not None or
                               any(raw.get(k) is True for k in ("ok", "success", "verified"))):
        return "Receipt lacks an explicit success signal."
    return ""


def _mutation_payload(value):
    """Read serialized transport envelopes without decoding named object properties."""
    import json

    while isinstance(value, str):
        text = value.strip()
        if text.startswith(("{", '"')):
            try:
                value = json.loads(text)
            except (ValueError, RecursionError):
                # A plain application value can start with a brace or a quote.
                return text
            continue
        if text.casefold() in {"false", "null"}:
            return False
        return text
    return value


def result_problem(value, *, mutating, decode=None):
    """Check all transport wrappers without inferring status from arbitrary project data."""
    pending = [(value, False)]
    active = set()
    while pending:
        item, done = pending.pop()
        if done:
            active.remove(id(item))
            continue
        if decode is not None and isinstance(item, str):
            item = decode(item)
        if mutating and isinstance(item, str):
            item = _mutation_payload(item)
            if isinstance(item, str):
                if not item:
                    return "No terminal mutation result."
                # Some synchronous bridges return a bare status instead of a mapping.
                item = {"status": item}
        if mutating and (item is False or item is None):
            return "No terminal mutation result."
        if not isinstance(item, dict):
            continue
        if id(item) in active:
            return "Cyclic result envelope."
        active.add(id(item))
        pending.append((item, True))
        if mutating and (item.get("dry_run") or item.get("preview_only") or item.get("mutations_executed", True) is not True
                         or str(item.get("status", "")).strip().casefold() in {"dry_run", "preview", "planned"}):
            return "Preview cannot confirm a mutation."
        if mutating or has_receipt_fields(item):
            problem = receipt_problem(item, require_signal=False)
            if problem:
                return problem
        for field in ("result", "data", "python_result", "structured_content", "structuredContent"):
            if field in item:
                pending.append((item[field], False))
    return ""


def is_completion_receipt(value):
    """Distinguish an explicit, possibly serialized operation receipt from a printed log."""
    if isinstance(value, str):
        value = _mutation_payload(value)
    return (isinstance(value, dict) and not receipt_problem(value)
            and not result_problem(value, mutating=True))


def check_receipt(raw, *, mutating, output_schema=None, required_outputs=()):
    """A declared result may be plain data. Never override an explicit receipt with output presence."""
    result = dict(raw)
    data_only = (required_outputs and not has_receipt_fields(result)
                 and all(result.get(name) is not None for name in required_outputs))
    problem = receipt_problem(raw, require_signal=not data_only)
    payload_problem = result_problem(raw, mutating=mutating) if not problem else ""
    contract_error = schema_issue(output_schema, raw, "output") if not problem else ""
    issue = problem or payload_problem or contract_error
    if issue:
        result["ok"] = False
        status = str(raw.get("status") or "").strip().casefold()
        if not raw.get("error"):
            result["error"] = issue
        if mutating and not raw.get("requires_confirmation") and (payload_problem or contract_error or status in PENDING
                         or raw.get("verified") is False or raw.get("ok") is True
                         or (not status and raw.get("ok") is not False and raw.get("success") is not False)):
            result.update(requires_reconciliation=True, retryable=False)
    else:
        result["ok"] = True
    return result
