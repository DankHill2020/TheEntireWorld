"""Controller-owned evidence for conditional actions, independent of the planner."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Walk scheduling views only. A user's file contents, tool parameters and prior
# receipts can contain arbitrary field names, including "condition_kind".
_VIEWS = (
    "actions", "goals", "tasks", "ordered_goals", "nodes", "goal_graph", "task_graph",
    "steps", "workflow_steps", "function_calls", "operations", "execution_context",
    "metadata", "action_graph", "calls", "operation_sequence", "planning_result",
)


def _rows(data):
    seen = set()
    pending = [data]
    while pending:
        row = pending.pop()
        if not isinstance(row, (dict, tuple, list)) or id(row) in seen:
            continue
        seen.add(id(row))
        if isinstance(row, dict):
            yield row
            for key in _VIEWS:
                if key in row:
                    child = row[key]
                    if isinstance(child, dict) and key in ("nodes", "actions", "tasks", "goals", "goal_graph", "task_graph"):
                        pending.extend(child.values())
                    pending.append(child)
        else:
            pending.extend(row)


def _guarded(row):
    return bool(row.get("conditional_on") or row.get("condition_kind"))


def has_conditions(data):
    return any(_guarded(row) for row in _rows(data))


def guard_fields(row):
    """Reject aliases that would select different branches in different consumers."""
    metadata = row.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}
    values = []
    for field in ("conditional_on", "condition_kind"):
        a, b = row.get(field), metadata.get(field)
        if (a and b and a != b) or not isinstance(a or b or "", str):
            raise ValueError("Conflicting or invalid conditional dependency.")
        values.append(a or b or "")
    return values[0], values[1].strip().lower()


@dataclass(frozen=True)
class ConditionReview:
    """Trusted caller data. It selects fields to read, never their values."""
    scope: str
    fields: tuple[tuple[str, str], ...]
    identities: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = ()


def _scope(graph, project_root):
    from .execution_journal import fingerprint

    # Exclude synthetic plan IDs, UI state, and mutable handler classifications.
    # Bind the ordered instructions, checks, dependency edges, project and session.
    rows = [{key: row.get(key) for key in (
        "id", "type", "args", "depends_on", "expected_outcomes", "conditional_on",
        "condition_kind", "metadata", "inspection_source_actions",
    )} for row in graph["actions"]]
    scope = {key: graph.get(key) for key in (
        "goal", "prompt", "host_session_snapshot", "dcc_session_ports", "development_part",
        "jira_task_snapshot", "goal_graph", "task_graph", "dcc_context_snapshots",
        "dcc_inspection_snapshots", "unreal_context_snapshot",
    )}
    return fingerprint([str(Path(project_root).resolve()) if project_root else "", rows, scope])


def review_conditions(plan, fields, *, project_root="", default_host="", identities=None):
    """Bind a caller-selected Boolean read field to each guarded action in a reviewed plan.

    Reviewers supply paths such as result.editable or structured_content.eligible,
    never decisions. For DCC queries lacking a registered result identity, bind
    the observed target fields to their corresponding query parameters by query ID.
    No host calls, permissions or previous results are inherited.
    """
    from .action_execution_engine import _dcc_plan

    if not isinstance(fields, dict) or not fields or any(
            not isinstance(k, str) or not isinstance(v, str) for k, v in fields.items()):
        raise ValueError("Supply one Boolean observation path per conditional action.")
    graph = _dcc_plan(plan, default_host)
    if identities is None:
        identities = {}
    if not isinstance(identities, dict) or any(
            not isinstance(key, str) or not isinstance(pairs, dict) or not pairs
            or any(not isinstance(value, str) or not value for pair in pairs.items() for value in pair)
            for key, pairs in identities.items()):
        raise ValueError("Bind observed target fields to query parameters by read ID.")
    review = ConditionReview(_scope(graph, project_root), tuple(sorted(fields.items())),
                             tuple((key, tuple(sorted(pairs.items()))) for key, pairs in sorted(identities.items())))
    bind_conditions(graph, review, project_root)
    return review


def bind_conditions(graph, review, project_root):
    """Return exact branch predicates. Never accept a decision from the graph itself."""
    from .observation_report import valid_measurement
    from .task_graph import binding_sites

    actions = graph["actions"]
    guarded = {item["id"]: guard_fields(item) for item in actions
               if _guarded(item) or isinstance(item.get("metadata"), dict) and _guarded(item["metadata"])}
    if not guarded and not has_conditions(graph) and review is None:
        return {}
    if (not guarded or not isinstance(review, ConditionReview)
            or _scope(graph, project_root) != review.scope or set(dict(review.fields)) != set(guarded)):
        raise ValueError("Unresolved conditional dependency. Review the exact plan and its observation fields.")
    # A hidden or conflicting scheduling view must never disappear during projection.
    direct = {id(item) for action in actions for item in (action, action.get("metadata"))}
    for row in _rows(graph):
        if id(row) not in direct and _guarded(row):
            key = row.get("task_id") or row.get("goal_id") or row.get("id")
            if not isinstance(key, str) or key not in guarded or guard_fields(row) != guarded[key]:
                raise ValueError("An unresolved conditional dependency remains in the saved workflow.")
    by_id = {action["id"]: action for action in actions}
    checks = {}
    identities = dict(review.identities)
    if set(identities) - {source for source, _ in guarded.values()}:
        raise ValueError("Target identity supplied for an unrelated condition.")
    for key, path in review.fields:
        source, kind = guarded[key]
        query = by_id.get(source)
        action = by_id[key]
        if (not query or source == key or source in guarded or source not in (action.get("depends_on") or ())
                or kind not in {"", "if", "when", "once", "unless", "otherwise", "else", "or else"}
                or not isinstance(action.get("depends_on"), (tuple, list))
                or any(binding_sites(query)) or any(binding_sites(action))
                or not valid_measurement(query["type"], {"path": path, "measure": "boolean"})
                or any(part.lower() in {"ok", "success", "verified", "completed", "status", "dry_run",
                                       "preview_only", "retryable", "requires_reconciliation"}
                       for part in path.split("."))):
            raise ValueError(f"{key}: require a direct, concrete conditional read and a public Boolean property.")
        identity = dict(identities.get(source, ()))
        args = query["args"]
        if query["type"] == "query_dcc":
            from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

            tool = registered_dcc_operation(args.get("host"), args.get("operation"))
            if not tool or tool.mutates_project or not tool.context_read_safe:
                raise ValueError(f"{source}: require a registered planning-safe host reader.")
            registered = (tool.invocation_contract or {}).get("result_identity") or {}
            if any(name in registered and registered[name] != param for name, param in identity.items()):
                raise ValueError(f"{source}: observation conflicts with the registered target identity.")
            identity = {**registered, **identity}
            if not identity:
                raise ValueError(f"{source}: require an observed target identity for the condition.")
            params = args.get("params") or {}
        else:
            params = args.get("arguments") or {}
        if any(not isinstance(params.get(param), (str, int)) or type(params[param]) is bool
               or not str(params[param]).strip() for param in identity.values()):
            raise ValueError(f"{source}: missing concrete conditional target.")
        checks[key] = {"source": source, "field": path, "identity": identity,
                       "expected": kind not in {"unless", "otherwise", "else", "or else"}}
    return checks


@dataclass
class BranchCheck:
    """Issued only inside the dispatch loop. A saved result cannot construct this."""
    action_id: str
    query: dict
    predicate: dict
    ports: dict
    first: dict
    session: dict | None = None

    def require_current(self, engine, context):
        """Repeat a planning-safe observation without editor or repair privileges."""
        from .action_execution_engine import _execution_scope

        reader_context = _execution_scope(context)
        reader_context.approved = False
        for key in ("condition_review", "branch_recovery", "_branch_check", "_pending_write",
                    "_inspection_sources", "_reapply_inspected"):
            reader_context.services.pop(key, None)
        reader = {**self.query, "max_retries": 0}
        self.require(engine.execute_action(reader, reader_context))
        if context.cancellation_token.cancelled:
            raise ValueError("Cancelled during conditional inspection.")

    def require(self, result):
        from .execution_results import _result_path_state
        from .observation_report import _matches_read

        raw = result.get("raw_result") or {}
        from .task_graph import same_value

        is_mcp = self.query["type"] == "mcp_read_tool"
        args = self.query["args"]
        if (is_mcp and "arguments" not in raw
                or not is_mcp and args.get("host") != "tech_connector" and not self.ports.get(args.get("host"))
                or not _matches_read(self.query, result, raw, self.ports)):
            raise ValueError("Conditional observation has no matching read provenance.")
        body = raw.get("structured_content" if is_mcp else "result")
        if is_mcp and self.session and self.session.get("session_id"):
            if not isinstance(body, dict) or body.get("session_id") != self.session["session_id"]:
                raise ValueError("The branch read came from an unexpected MCP session.")
        params = args.get("arguments" if is_mcp else "params", {})
        for field, param in self.predicate["identity"].items():
            found, target = _result_path_state(body, field)
            if not found or not same_value(target, params[param]):
                raise ValueError("Conditional observation returned a different or missing target.")
        found, value = _result_path_state(raw, self.predicate["field"])
        if not found or type(value) is not bool:
            raise ValueError("Conditional observation did not contain the reviewed Boolean.")
        if value is not self.predicate["expected"]:
            raise ValueError("The observed state does not select this branch.")
