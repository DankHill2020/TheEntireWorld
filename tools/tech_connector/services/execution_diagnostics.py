"""Request-scoped diagnostics and offline assertion replay. Never dispatch captured work."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import json
from time import perf_counter

_active = ContextVar("tech_connector_diagnostic_capture", default=None)
_execution = ContextVar("tech_connector_trace_execution", default=None)
_phase = ContextVar("tech_connector_trace_observation", default=None)


@contextmanager
def trace_observation(before):
    """Mark the immediate independent read, without guessing from action names."""
    if not capturing():
        yield
        return
    token = _phase.set("before" if before else "after")
    try:
        yield
    finally:
        _phase.reset(token)


def trace_execution(execute):
    """Retain nested call boundaries and the final decision after journal/project updates."""
    @wraps(execute)
    def traced(*args, **kwargs):
        if not capturing():
            return execute(*args, **kwargs)
        parent = _execution.get()
        frame = {"parent_execution_id": parent.get("execution_id") if parent else None,
                 "observation": _phase.get()}
        scope = _execution.set(frame)
        phase = _phase.set(None)
        try:
            report = execute(*args, **kwargs)
            if isinstance(report, dict) and report.get("execution_id"):
                outcome = report.get("outcome") or {}
                capture_event("decision", execution_id=report["execution_id"], status=report.get("status"),
                              outcome=outcome.get("state"), request_evidence=outcome.get("request_evidence"),
                              verified=(report.get("acceptance") or {}).get("verified") is True)
            return report
        finally:
            _phase.reset(phase)
            _execution.reset(scope)
    return traced


@contextmanager
def capture_execution(*, include_payloads=False):
    """Opt in per calling context. Private data stays in memory under caller control."""
    trace = {"schema": "tc.execution_trace.v1", "events": []}
    start = perf_counter()
    token = _active.set((trace, start, include_payloads is True))
    scope = _execution.set(None)
    phase = _phase.set(None)
    try:
        yield trace
    finally:
        _phase.reset(phase)
        _execution.reset(scope)
        _active.reset(token)
        trace["elapsed_ms"] = round((perf_counter() - start) * 1000, 2)


def capturing():
    return _active.get() is not None


def capture_event(stage, *, payload=None, **details):
    state = _active.get()
    if state is None:
        return
    trace, start, include = state
    frame = _execution.get()
    if frame is not None:
        if stage == "plan_validating":
            frame["execution_id"] = details.get("execution_id")
        if stage == "graph":
            details.update(parent_execution_id=frame["parent_execution_id"], observation=frame["observation"])
    event = {"stage": stage, "at_ms": round((perf_counter() - start) * 1000, 2)}
    try:
        # Do not retain references to application objects, services or mutable results.
        event["details"] = json.loads(json.dumps(details, allow_nan=False))
        if include and payload is not None:
            event["payload"] = json.loads(json.dumps(payload, allow_nan=False))
    except Exception as exc:
        event["capture_error"] = type(exc).__name__
    trace["events"].append(event)


class _UnavailableObservation(Exception):
    pass


def _replay_constraints(payload, observations):
    """Feed the original verification algorithm only recorded, ordered read receipts."""
    from .action_execution_engine import ExecutionContext
    from .execution_contracts import check_receipt
    from .request_postconditions import observe
    from .task_graph import same_value

    pending = iter(observations)
    ports = {row["host"]: row["session_port"] for row in payload["receipts"].values()
             if isinstance(row, dict) and row.get("host") and row.get("session_port")}

    class RecordedReads:
        phase = "before"

        def execute_plan(self, probe, _context):
            row = next(pending, None)
            if row is None or row["details"]["observation"] != self.phase:
                raise _UnavailableObservation
            data = row.get("payload") or {}
            actions = data.get("actions") or []
            expected, = probe["actions"]
            args = expected["args"]
            if (row["details"].get("status") != "completed" or len(actions) != 1
                    or actions[0].get("type") != "query_dcc" or actions[0].get("requires_approval")
                    or not same_value(actions[0].get("args"), args)):
                raise _UnavailableObservation
            raw = data["receipts"].get(actions[0]["id"])
            if (not isinstance(raw, dict) or check_receipt(raw, mutating=False).get("ok") is not True
                    or raw.get("dry_run") or raw.get("preview_only")
                    or any(raw.get(k) != args[k] for k in ("host", "operation", "session_port") if k in args)):
                raise _UnavailableObservation
            if raw.get("session_port") != ports.setdefault(args["host"], raw.get("session_port")):
                raise _UnavailableObservation
            return {"status": "completed", "results": {expected["id"]: {"ok": True, "action_id":expected["id"],
                    "action_type":expected["type"], "raw_result": raw}}}

    reader = RecordedReads()
    context = ExecutionContext()
    try:
        baseline = observe(reader, {}, context, payload["request_checks"])
        reader.phase = "after"
        observe(reader, {}, context, payload["request_checks"], baseline)
    except ValueError:
        return "discrepancy"
    except (_UnavailableObservation, TypeError, KeyError, AttributeError):
        return "observation_unavailable"
    return "constraints_observed" if next(pending, None) is None else "observation_unavailable"


def replay_execution(trace, *, execution_id=None, responses=None):
    """Re-evaluate data dependencies and predicates. No handlers, model, I/O or approvals."""
    from .action_execution_engine import (
        ActionExecutionEngine, SupervisedActionResult, resolve_output_references,
    )
    from .execution_contracts import check_receipt
    from .task_graph import TaskGraph, same_value

    if trace.get("schema") != "tc.execution_trace.v1":
        raise ValueError("Unrecognized diagnostic capture")
    graphs = [item for item in trace["events"] if item["stage"] == "graph"]
    records = [item for item in graphs if (not item["details"].get("parent_execution_id")
               if execution_id is None else item["details"]["execution_id"] == execution_id)]
    if len(records) != 1 or "payload" not in records[0]:
        raise ValueError("Select one captured graph with payloads enabled.")
    record = records[0]
    payload = record["payload"]
    graph = TaskGraph(payload["actions"])
    if graph.errors:
        raise ValueError("Invalid recorded graph. " + ", ".join(graph.errors))
    responses = {} if responses is None else responses
    if not isinstance(responses, dict) or responses.keys() - graph.nodes.keys():
        raise ValueError("Supply replacement receipt envelopes keyed by captured action ID.")
    changed = {key for key, response in responses.items()
               if not same_value(response, payload["receipts"].get(key))}
    invalidated = graph.downstream(changed) - responses.keys()
    steps, values = {}, {}
    for key in graph.order:
        action = graph.nodes[key]
        unresolved = [p for p in sorted(graph.parents[key]) if p not in values]
        if unresolved:
            steps[key] = {"state": "blocked", "waiting_on": unresolved}
            continue
        if key in invalidated:
            steps[key] = {"state": "replacement_required"}
            continue
        raw = responses.get(key, payload["receipts"].get(key))
        if not isinstance(raw, dict):
            steps[key] = {"state": "missing_receipt"}
            continue
        try:
            args = resolve_output_references(action.get("args") or {}, values, strict=True)
            expected = resolve_output_references(action.get("expected_outcomes") or [], values, strict=True)
            receipt = check_receipt(raw, mutating=bool(action.get("requires_approval")))
            problem = "" if receipt.get("ok") is True else receipt.get("error") or "Invalid receipt"
            if raw.get("dry_run") or raw.get("preview_only"):
                problem = "Preview only"
            if any(k in args and raw.get(k) != args[k] for k in ("host", "operation", "server", "tool", "session_port")):
                problem = "Receipt identity differs from the recorded call"
            if problem:
                steps[key] = {"state": "rejected", "reason": problem}
                continue
            bound = SupervisedActionResult(key, action["type"], expected_outcomes=expected)
            checks = ActionExecutionEngine._validate_expected_outcomes(action, raw, bound)
            passed = len(checks) == len(expected) and all(c["passed"] is True for c in checks)
            steps[key] = {"state": ("matched" if checks else "no_predicates") if passed else "mismatch",
                          "checks": checks, "replacement": key in responses}
            if passed:
                values[key] = {"ok": True, "raw_result": raw}
        except (KeyError, TypeError, RuntimeError, ValueError) as exc:
            steps[key] = {"state": "invalid_binding", "reason": str(exc)}
    key = record["details"]["execution_id"]
    observations = [item for item in graphs if item["details"].get("parent_execution_id") == key
                    and item["details"].get("observation")]
    decision = next((item["details"] for item in trace["events"]
                     if item["stage"] == "decision" and item["details"].get("execution_id") == key), None)
    evidence = "operation_checks_only"
    if payload.get("request_checks"):
        # Substituted responses cannot be paired with observations from the original run.
        evidence = "fresh_observation_required" if changed else _replay_constraints(payload, observations)
    elif observations:
        evidence = "observation_unavailable"
    return {"mode": "offline", "execution_id": key, "recorded": dict(decision) if decision else None,
            "request_evidence": evidence, "observation_ids": [r["details"]["execution_id"] for r in observations],
            "live_verified": False, "steps": steps}
