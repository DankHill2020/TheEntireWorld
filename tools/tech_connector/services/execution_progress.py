"""Bind controller evidence back to the original request, including partial runs."""
from .observation_report import _matches_read, controller_outcomes
from .task_graph import TaskGraph


def checked_result(action, results):
    """Reconcile the exact approved assertions, including bound producer outputs."""
    from .action_execution_engine import (
        ActionExecutionEngine, SupervisedActionResult, OutputReferenceResolutionError,
        resolve_output_references, _outcome_equal,
    )
    key = action["id"]
    result = results.get(key) or {}
    raw = result.get("raw_result") or {}
    if (result.get("ok") is not True or result.get("action_id") != key
            or result.get("action_type") != action.get("type") or raw.get("ok") is not True
            or raw.get("dry_run") or raw.get("requires_reconciliation")):
        return False
    try:
        args = resolve_output_references(action.get("args") or {}, results, strict=True)
        expected = resolve_output_references(action.get("expected_outcomes") or [], results, strict=True)
    except OutputReferenceResolutionError:
        return False
    if any(raw.get(k) is not None and args.get(k) is not None and raw[k] != args[k]
           for k in ("host", "operation", "server", "tool", "session_port")):
        return False
    if action.get("type") in ("query_dcc", "mcp_read_tool"):
        if not _matches_read({**action, "args": args}, result, raw, {}):
            return False
        if action.get("type") == "mcp_read_tool" and "arguments" not in raw:
            return False
    if args.get("operation") == "native_api.transaction":
        from .dcc.native_api_catalog_service import validate_native_transaction
        port = (args.get("params") or {}).get("session_port") or args.get("session_port")
        if port is not None and (raw.get("host") != args.get("host")
                                 or raw.get("session_port") != port):
            return False
        try:
            steps = validate_native_transaction(args["host"], (args.get("params") or {}).get("steps"))
        except (KeyError, ValueError, TypeError):
            return False
        if not native_receipt_matches(raw, steps):
            return False
        if not expected:
            return True
    rows = controller_outcomes(result)
    if not expected or len(rows) != len(expected):
        return False
    bound = SupervisedActionResult(key, action["type"], expected_outcomes=expected)
    replay = ActionExecutionEngine._validate_expected_outcomes(action, raw, bound)
    return all(check["passed"] is True and row.get("passed") is True
               and _outcome_equal(check["expected"], row.get("expected"))
               and _outcome_equal(check["observed"], row.get("observed"))
               for row, check in zip(rows, replay, strict=True))


def native_receipt_matches(receipt, steps):
    from .dcc.native_api_catalog_service import (
        _native_factory_name, _native_step_digest, has_native_readback,
    )
    result = receipt.get("result")
    rows = result.get("steps") if isinstance(result, dict) else None
    checks = sum("expect" in step for step in steps)
    return (receipt.get("status") == "completed" and isinstance(rows, list)
            and result.get("schema") == "tech_connector.native_api_transaction_receipt.v1"
            and result.get("steps_sha256") == _native_step_digest(steps)
            and has_native_readback(steps)
            and result.get("ok") is True and result.get("status") == "completed"
            and len(rows) == len(steps)
            and all(isinstance(row, dict) and row.get("step") == i and row.get("ok") is True
                    and row.get("id") == step.get("id", "") and row.get("action") == step["action"]
                    and row.get("checked") is ("expect" in step) and "readback" in row
                    and (_native_factory_name(step) is None or row.get("created") is True)
                    and _native_comparison_matches(step, row, rows, i)
                    for i, (row, step) in enumerate(zip(rows, steps), 1))
            and result.get("verification") == {"requested": checks, "passed": checks})


def _native_comparison_matches(step, row, rows, index):
    """Replay complete values. Never evaluate a lossy summary as an actual result."""
    from .action_execution_engine import ActionExecutionEngine, SupervisedActionResult
    from .task_graph import same_value

    expect = step.get("expect") or {}
    op = expect.get("op")
    if not op:
        return True
    value = row["readback"]
    kind = row.get("readback_kind")
    operand = step.get("value")
    if step["action"] == "check" and isinstance(operand, dict) and "$ref" in operand:
        prior = next((row for row in rows[:index - 1] if row.get("id") == operand["$ref"]), None)
        if (prior is None or not same_value(prior["readback"], value)
                or prior.get("readback_kind") != kind or prior.get("text_sha256") != row.get("text_sha256")):
            return False
    if kind == "native_object":
        return op == "not_none" and isinstance(value, dict) and bool(value.get("type"))
    if kind == "long_text":
        import hashlib
        wanted = expect.get("value")
        length = row.get("text_length")
        if not isinstance(value, str) or type(length) is not int or length <= 0:
            return False
        if op in {"truthy", "not_none"}:
            return True
        if op == "length":
            return type(wanted) is int and length == wanted
        if op != "equals" or not isinstance(wanted, str):
            return False
        return (length == len(wanted) and
                row.get("text_sha256") == hashlib.sha256(wanted.encode("utf-8")).hexdigest())
    if kind != "complete":
        return False
    if op in {"is_none", "not_none"}:
        return (value is None) == (op == "is_none")
    if op in {"truthy", "falsy"}:
        return bool(value) == (op == "truthy")
    if op == "length" and type(expect.get("value")) is int:
        return isinstance(value, (list, str, dict)) and len(value) == expect["value"]
    if op not in {"equals", "approx", "not_equals", "contains"}:
        return False

    def resolve(item):
        if isinstance(item, list):
            return [resolve(child) for child in item]
        if isinstance(item, dict):
            if "$ref" in item:
                source = next((r for r in rows[:index - 1] if r.get("id") == item["$ref"]), None)
                if not source or source.get("readback_kind") != "complete":
                    raise ValueError("Missing complete expected value")
                return source["readback"]
            if "$tuple" in item:
                return resolve(item["$tuple"])
            return {key: resolve(child) for key, child in item.items()}
        return item

    try:
        wanted = resolve(expect["value"])
    except ValueError:
        return False
    if op == "contains" and wanted is None:
        return isinstance(value, list) and None in value
    predicate = {"path": "readback", "equals" if op == "not_equals" else op: wanted}
    if op == "approx":
        predicate["tolerance"] = expect.get("tolerance", 1e-6)
    bound = SupervisedActionResult("native", "execute_dcc", expected_outcomes=[predicate])
    check, = ActionExecutionEngine._validate_expected_outcomes(
        {"type": "execute_dcc"}, {"readback": value}, bound)
    return check["passed"] is (op != "not_equals")


def _session_matches(action, raw, ports):
    pinned = ports.get((action.get("args") or {}).get("host"))
    return pinned is None or pinned == raw.get("session_port")


def execution_progress(graph, results, statuses):
    tasks = TaskGraph(graph.get("actions") or [])
    outcomes = {}
    for key, action in tasks.nodes.items():
        status = (statuses.get(key) or {}).get("status")
        result = results.get(key) or {}
        raw = result.get("raw_result") or {}
        completed = status == "completed" and result.get("ok") is True
        # A mutation receipt or an assertion generated by a provider is not a
        # readback. Even a bound observation proves only its declared checks.
        checked = bool(completed and action.get("type") in ("query_dcc", "mcp_read_tool")
                       and _session_matches(action, raw, graph.get("dcc_session_ports") or {})
                       and checked_result(action, results))
        failure = result.get("failure_category") or raw.get("failure_category")
        outcomes[key] = {
            "completed": completed, "checked": checked,
            "uncertain": raw.get("requires_reconciliation") or status == "inspected_after_uncertain_write",
            "failed": bool(status and status not in ("cancelled", "skipped") and not completed),
            "repair": {"outcome_failure": "inspect_discrepancy",
                       "dependency_failure": "resolve_dependencies",
                       "validation_failure": "repair_contract",
                       "permission_failure": "request_permission",
                       "user_confirmation_required": "request_confirmation",
                       "environment_failure": "refresh_connection_and_scope",
                       "non_retryable_failure": "change_strategy",
                       "execution_failure": "inspect_handler_and_receipt"}.get(failure),
        }
        args = action.get("args") or {}
        pin = (graph.get("dcc_session_ports") or {}).get(args.get("host"))
        if (completed and args.get("operation") == "native_api.transaction"
                and (pin is None or (raw.get("host") == args.get("host") and raw.get("session_port") == pin))
                and checked_result(action, results)):
            outcomes[key]["checked"] = True
    progress = tasks.recovery(outcomes)
    steps = progress["steps"]
    # Preserve the source identifiers, without duplicating private arguments
    # or treating a planning verdict as verification of a whole requirement.
    progress["requirements"] = {}
    review = graph.get("planning_review") or {}
    clauses = review.get("reviewed_request_clauses") or {}
    grouped = {k:[] for k in clauses if isinstance(k, str)} if isinstance(clauses, dict) else {}
    for row in review.get("coverage") or ():
        if not isinstance(row, dict) or not isinstance(row.get("clause_id"), str):
            continue
        refs = row.get("call_ids")
        if isinstance(refs, (list, tuple)):
            grouped.setdefault(row["clause_id"], []).extend(k for k in refs if isinstance(k, str))
        else:
            grouped.setdefault(row["clause_id"], [])
    for clause, refs in grouped.items():
        ids = list(dict.fromkeys(refs))
        checks = [k for k in ids if steps.get(k, {}).get("state") == "checked"]
        pending = [k for k in ids if steps.get(k, {}).get("state") not in ("checked", "completed")]
        # Coverage assigns obligations. Every assigned query must have its own
        # checked observation. A completed query without proof needs verification,
        # not a replay of otherwise completed actions.
        unresolved = pending + [k for k in ids if k not in checks and k not in pending
                                and tasks.nodes.get(k, {}).get("type") in {"query_dcc", "mcp_read_tool"}]
        progress["requirements"][clause] = {
            "actions": ids, "observations": checks, "unresolved": unresolved,
            "state": ("unbound" if not ids else "pending" if pending else
                      "observed" if checks and not unresolved else "unverified")}
    return progress


def _registry_checks_match(query, action):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .prompt.prompt_execution_context_service import registered_outcome_checks

    args = action.get("args") or {}
    writer = registered_dcc_operation(args["host"], args["operation"])
    if writer is None or not getattr(writer, "inspection", None):
        return False
    values = {**writer.optional, **args.get("params", {})}
    inspection = writer.inspection
    if any(values.get(key) is None for key in inspection.get("required_checks", ())):
        return False
    if mapping := inspection.get("property_mapping"):
        if values.get("replace") is True:
            # A subset match cannot prove removal of omitted properties.
            return False
        properties = values.get(mapping)
        if properties is None and inspection.get("allow_empty_properties"):
            properties = {}
        if not properties and not inspection.get("allow_empty_properties"):
            return False
        if not isinstance(properties, dict) or any(not isinstance(k, str) or not k.isidentifier()
                                                    or v is None for k, v in properties.items()):
            return False
        prefix = inspection.get("property_result", "")
        dynamic = {(prefix + "." if prefix else "") + k: mapping + "." + k for k in properties}
        inspection = {**inspection, "checks": {**inspection.get("checks", {}), **dynamic}}
        values.update({mapping + "." + k: v for k, v in properties.items()})
    return _contains_checks(query, registered_outcome_checks(inspection, values))


def _contains_checks(query, required):
    from .task_graph import same_value

    def signature(row):
        return {k:v for k,v in row.items() if k != "name"}
    def proves(required, actual):
        if "approx" not in required or "approx" not in actual:
            return same_value(required, actual)
        # Match the executor's absolute tolerance. A stricter bound proves
        # the same predicate, but a looser check cannot certify it.
        limit = required.get("tolerance", 1e-6)
        used = actual.get("tolerance", 1e-6)
        return (type(limit) in (int, float) and type(used) in (int, float)
                and 0 <= used <= limit
                and same_value({**required, "tolerance": used}, {**actual, "tolerance": used}))

    checks = [signature(row) for row in query.get("expected_outcomes", []) if isinstance(row, dict)]
    return bool(required and any("measure" not in row for row in required)
                and all(any(proves(signature(row), check) for check in checks) for row in required))


def _matched_rows(action, candidates):
    """A batch needs distinct checks for every declared row, scoped to the same host session."""
    if action.get("type") != "execute_dcc" or not candidates:
        return []
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .prompt.row_inspection_bindings import _row_checks
    from .task_graph import same_value

    args = action["args"]
    descriptor = registered_dcc_operation(args["host"], args["operation"])
    spec = (getattr(descriptor, "invocation_contract", {}) or {}).get("row_inspection")
    if not spec or not spec.get("params"):
        return []
    values = {**descriptor.optional, **args.get("params", {})}
    rows = values.get(spec["rows"])
    if not isinstance(rows, list) or not rows:
        return []
    matched, identities = [], set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            return []
        target = {k: row.get(v) for k, v in spec["params"].items()}
        if any(not isinstance(v, str) or not v.strip() for v in target.values()):
            return []
        identity = tuple(v.casefold() if spec.get("case_insensitive") else v for v in target.values())
        if identity in identities:
            return []
        identities.add(identity)
        checks = _row_checks(spec, values, row, 0, index, source_id=action["id"])
        for query in candidates:
            read = query.get("args") or {}
            if (query.get("type") == "query_dcc" and read.get("host") == args["host"]
                    and read.get("operation") == spec["operation"]
                    and read.get("session_port") == args.get("session_port")
                    and same_value(read.get("params"), target) and _contains_checks(query, checks)):
                matched.append(query["id"])
                break
        else:
            return []
    return matched


def outcome_summary(graph, status, progress, *, observed_states=None):
    """Report the strongest available evidence without promoting a receipt to proof."""
    from .action_execution_engine import _matches_registered_inspection

    steps = progress.get("steps") or {}
    requirements = progress.get("requirements") or {}
    uncertain = [k for k, row in steps.items() if row["state"] == "uncertain"]
    missing = []
    observations = {}
    tasks = TaskGraph(graph.get("actions") or [])
    for key in tasks.order:
        action = tasks.nodes[key]
        if steps.get(key, {}).get("state") != "completed":
            continue
        if action.get("type") != "mcp_call_tool" and not action.get("requires_approval"):
            continue
        # Only a causally later, target-matched comparator can attest a write.
        # A scene query elsewhere in the request is insufficient.
        from .submission_recovery import reader_ids
        mandatory = set(reader_ids(graph.get("_approved_readbacks") or {}, key))
        # MCP receipts lack a host registry inspection. Only a trusted
        # readback contract can tie an independent comparison to that write.
        if action.get("type") == "mcp_call_tool" and not mandatory:
            missing.append(key)
            continue
        readers, candidates = [], []
        for child in tasks.downstream([key]) - {key}:
            query = tasks.nodes[child]
            if steps.get(child, {}).get("state") != "checked":
                continue
            if not any(isinstance(check, dict) and check.get("path") and "measure" not in check
                       for check in query.get("expected_outcomes") or []):
                continue
            candidates.append(query)
            if (child in mandatory
                    or _matches_registered_inspection(query, action, evidence_only=True) and _registry_checks_match(query, action)):
                readers.append(child)
        if mandatory:
            readers = sorted(mandatory) if mandatory.issubset(readers) else []
        elif not readers:
            readers = _matched_rows(action, candidates)
        if key in graph.get("_state_checks", {}):
            from .submission_recovery import _separate_state_only
            if not (observed_states or {}).get(key):
                readers = []
            elif readers or _separate_state_only(action, graph.get("_approved_readbacks") or {}, graph):
                readers = [*readers, "state:" + key]
        if readers:
            observations[key] = sorted(readers)
        else:
            missing.append(key)
    # A clause may cite the writer alone. Attach only independently matched
    # postconditions for that writer, never an unrelated successful read.
    for row in requirements.values():
        if row["state"] in {"observed", "unverified"}:
            for key in row["actions"]:
                for reader in observations.get(key, ()):
                    if reader not in row["observations"]:
                        row["observations"].append(reader)
            if row["observations"] and not row.get("unresolved") and not any(key in missing for key in row["actions"]):
                row["state"] = "observed"
            else:
                row["state"] = "unverified"
    unobserved = [k for k, row in requirements.items() if row["state"] != "observed"]
    if uncertain:
        state = "reconciliation_required"
        summary = "A change may already have taken effect. Inspect its target before retrying."
    elif status != "completed":
        state, summary = status, ""
    elif progress.get("blocked") or any(row["state"] not in ("completed", "checked") for row in steps.values()):
        state, summary = "unverified", "Some action results are missing or inconsistent."
    elif missing or unobserved:
        state = "unverified"
        parts = []
        if missing:
            parts.append(f"{len(missing)} change(s) lack a matched independent check")
        if unobserved:
            parts.append(f"{len(unobserved)} requirement(s) remain unobserved")
        summary = "Execution finished. " + ". ".join(parts) + "."
    elif observations or any(row["state"] == "checked" for row in steps.values()):
        state = "checks_passed"
        summary = "The recorded checks passed. They cover only the inspected properties."
    else:
        state, summary = "executed", "Execution finished without independent outcome checks."
    return {"state":state, "summary":summary, "unobserved_requirements":unobserved,
            "unobserved_writes":missing, "matched_checks":observations,
            "reconcile":uncertain}
