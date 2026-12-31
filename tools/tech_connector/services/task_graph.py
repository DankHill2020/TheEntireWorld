"""One dependency order and invalidation policy for goals, calls and actions."""
from __future__ import annotations

from collections import deque
import heapq
from collections.abc import Mapping
import copy

from .execution_conditions import has_conditions


class RejectedWork:
    """Remember the first actionable finding per executable input for one request."""
    def __init__(self):
        self._causes = {}

    def reject(self, key, reason):
        if key is not None:
            self._causes.setdefault(key, str(reason or "No verified progress")[:600])

    def cause(self, key):
        return self._causes.get(key)


def same_value(actual, expected):
    if isinstance(actual, bool) or isinstance(expected, bool):
        return actual is expected
    if isinstance(expected, dict):
        return (isinstance(actual, dict) and actual.keys() == expected.keys()
                and all(same_value(actual[key], value) for key, value in expected.items()))
    if isinstance(expected, (list, tuple)):
        return (isinstance(actual, (list, tuple)) and len(actual) == len(expected)
                and all(same_value(a, b) for a, b in zip(actual, expected)))
    return actual == expected


def _bindings(value, location=()):
    """Preserve the consumer's input slot and the producer's exact output field."""
    if isinstance(value, Mapping):
        if "from_action" in value:
            yield location, value
        for key, child in value.items():
            yield from _bindings(child, (*location, key))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            yield from _bindings(child, (*location, index))


def binding_sites(row):
    """Include incomplete references so they cannot silently become literal inputs."""
    for field in ("arguments", "args", "input", "expected_outcomes"):
        yield from _bindings(row.get(field), (field,))


def references(row, prefix="planned"):
    """All contributors to a result, including checks which consume other results."""
    for field in ("depends_on", "dependencies", "inspection_source_actions"):
        values = row.get(field) or ()
        if not isinstance(values, (list, tuple, set)):
            values = (values,)
        yield from values
    metadata = row.get("metadata")
    for source in (row, metadata if isinstance(metadata, dict) else {}):
        if source.get("conditional_on"):
            yield source["conditional_on"]
    indices = row.get("inspection_source_calls", ())
    if not isinstance(indices, (list, tuple)):
        yield None
    else:
        for index in indices:
            yield f"{prefix}_{index}" if type(index) is int else None
    for _, binding in binding_sites(row):
        yield binding["from_action"]


def dependency_findings(row, key, available, prefix="planned", *, label="action"):
    """Use the same ordered edge rules for proposals, retries and the assembled plan."""
    for parent in references(row, prefix):
        if not isinstance(parent, str) or parent not in available:
            yield f"Invalid argument for {key}. {parent!r} must name an earlier {label}."
    yield from binding_findings(row, key)


def binding_findings(row, key):
    for location, binding in binding_sites(row):
        path = binding.get("result_path")
        if (set(binding) != {"from_action", "result_path"} or not isinstance(path, str)
                or not path.strip() or path.strip() != path):
            yield f"Invalid argument for {key} at {location}. Supply only from_action and a declared result_path."


def resolved_inputs(symbolic, resolved):
    """Keep producer ownership outside the handler's mutable action dictionary."""
    protected = {}
    for path, _ in _bindings(symbolic):
        value = resolved
        for part in path:
            value = value[part]
        protected[path] = copy.deepcopy(value)
    return protected


_APPROVED_FIELDS = frozenset({
    "host", "operation", "server", "tool", "session_port", "project_root",
    "target", "path", "asset_id", "asset_path", "destination",
    "target_ref", "member", "member_path", "$ref", "expect",
})


def _approved_inputs(value, path=(), *, native=False):
    """Bind approved routing, targets and recovery data to their exact input slots."""
    if not path and isinstance(value, Mapping) and value.get("operation") == "native_api.transaction":
        # Native repair returns normalized steps. Compare both sides through
        # the same validator so compiled member paths and default rollback
        # lists do not turn a legitimate parameter fix into a scope change.
        from .dcc.native_api_catalog_service import validate_native_transaction

        params = value.get("params")
        if not isinstance(params, Mapping):
            raise ValueError("Repair removed the approved native transaction.")
        steps = validate_native_transaction(value.get("host"), params.get("steps"))
        native = True
        for index, step in enumerate(steps):
            mutable = {"set": {"value"}, "call": {"args", "kwargs"},
                       "call_method": {"args", "kwargs"}}.get(step["action"], ())
            yield ("params", "steps", index), {k: v for k, v in step.items() if k not in mutable}
    if isinstance(value, Mapping):
        for key, child in value.items():
            slot = (*path, key)
            if key in _APPROVED_FIELDS:
                yield slot, child
            else:
                yield from _approved_inputs(child, slot, native=native)
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            yield from _approved_inputs(child, (*path, index), native=native)
    elif native and isinstance(value, str) and len(path) > 3 and path[3] in {"args", "kwargs", "value"}:
        # A name passed positionally identifies the same object only in the same slot.
        yield path, value


def merge_repair(action, repair, *, protected=None):
    """Treat a provider response as an input delta, never a new authorization."""
    revision = copy.deepcopy(action)
    suggested = repair.get("action") or {}
    if not isinstance(suggested, dict) or any(
            key not in {"args", "input"} and not same_value(action.get(key), value)
            for key, value in suggested.items()):
        raise ValueError("Repair changed the approved action or verification contract.")

    def overlay(base, delta):
        for key, value in delta.items():
            if isinstance(value, dict) and isinstance(base.get(key), dict):
                overlay(base[key], value)
            else:
                base[key] = copy.deepcopy(value)

    original = action.get("args") or action.get("input") or {}
    args = copy.deepcopy(original)
    for delta in (suggested.get("input"), suggested.get("args"), repair.get("args")):
        if delta is None:
            continue
        if not isinstance(delta, dict):
            raise ValueError("Expected a structured argument repair.")
        overlay(args, delta)
    revision["args"] = revision["input"] = args
    if not same_value(dict(_bindings(args)), dict(_bindings(original))):
        raise ValueError("Repair changed an input dependency.")
    for path, expected in (protected or {}).items():
        actual = args
        for part in path:
            if isinstance(actual, dict) and part in actual:
                actual = actual[part]
            elif isinstance(actual, list) and type(part) is int and part < len(actual):
                actual = actual[part]
            else:
                raise ValueError(f"Repair removed a resolved dependency at {path}.")
        if not same_value(actual, expected):
            raise ValueError(f"Repair changed a resolved dependency at {path}. Repair its producer first.")
    # Validate the assembled action. A replacement array or parent value can
    # remove a protected input without mentioning its key anywhere in the patch.
    before = dict(_approved_inputs(original))
    after = dict(_approved_inputs(args))
    for path in dict.fromkeys((*before, *after)):
        if path not in before or path not in after or not same_value(before[path], after[path]):
            raise ValueError(f"Repair changed the approved {path[-1]} at {path}.")
    return revision


class TaskGraph:
    """Retain stable IDs and the complete work definition, never positional progress."""

    def __init__(self, rows, *, identity="id"):
        self.nodes = {}
        self.parents = {}
        self.children = {}
        self.errors = []
        self.order = []
        for row in rows:
            key = row.get(identity)
            if not isinstance(key, str) or not key or key in self.nodes:
                self.errors.append(f"Invalid or duplicate {identity}: {key!r}")
                continue
            self.nodes[key] = row
            self.children[key] = []
        indegree = {}
        for key, row in self.nodes.items():
            deps = set()
            self.errors.extend(binding_findings(row, key))
            for parent in references(row):
                if not isinstance(parent, str) or parent not in self.nodes:
                    self.errors.append(f"{key}: missing dependency {parent!r}")
                elif parent not in deps:
                    self.children[parent].append(key)
                    deps.add(parent)
            self.parents[key] = deps
            indegree[key] = len(deps)
        if self.errors:
            return
        # Newly unblocked earlier work precedes later independent work.
        # A FIFO queue could dispatch a later save before a newly ready edit.
        position = {key:i for i,key in enumerate(self.nodes)}
        ready = [(position[key], key) for key in self.nodes if not indegree[key]]
        heapq.heapify(ready)
        while ready:
            _, current = heapq.heappop(ready)
            self.order.append(current)
            for child in self.children[current]:
                indegree[child] -= 1
                if not indegree[child]:
                    heapq.heappush(ready, (position[child], child))
        if len(self.order) != len(self.nodes):
            self.errors.append("Action dependency graph contains a cycle.")

    def retained(self, previous, completed, outputs):
        """A changed producer invalidates its consumers, including transitive consumers."""
        retained = set()
        if not self.errors and not previous.errors:
            for key in self.order:
                if (key in completed and not has_conditions(self.nodes[key])
                        and same_value(previous.nodes.get(key), self.nodes[key])
                        and self.parents[key] <= retained
                        and (outputs.get(key) or {}).get("validated") is True):
                    retained.add(key)
        return retained

    def downstream(self, changed):
        seen = set(changed)
        todo = list(seen)
        while todo:
            for key in self.children.get(todo.pop(), ()):
                if key not in seen:
                    seen.add(key)
                    todo.append(key)
        return seen

    def recovery(self, observations):
        """Classify progress without turning a prior success into authority to replay it."""
        if self.errors:
            return {"blocked": list(self.errors), "steps": {}}
        steps = {}
        for key in self.order:
            row = observations.get(key, {})
            parents = sorted(self.parents[key])
            pending = [k for k in parents if steps[k]["state"] not in {"checked", "completed"}]
            if row.get("uncertain"):
                state, strategy = "uncertain", "reconcile_before_retry"
            elif pending:
                state, strategy = "waiting", "resolve_dependencies"
            elif has_conditions(self.nodes[key]) and not row.get("completed"):
                state, strategy = "waiting", "verify_condition"
            elif row.get("failed"):
                state, strategy = "failed", row.get("repair") or "diagnose_failure"
            elif row.get("completed"):
                if row.get("checked"):
                    state, strategy = "checked", "retain_observation"
                else:
                    state, strategy = "completed", "inspect_result"
            else:
                state, strategy = "pending", "resume_when_approved"
            steps[key] = {"state": state, "next_action": strategy, "requires": parents}
        return {"steps": steps, "blocked": []}

    def next_ready(self, completed):
        if not self.errors:
            for key, row in self.nodes.items():
                if key not in completed and self.parents[key] <= completed and not has_conditions(row):
                    return copy.deepcopy(row)
        return None
