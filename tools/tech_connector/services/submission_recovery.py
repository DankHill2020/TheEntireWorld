"""Reinspect a recorded submission without redispatching its mutations."""
from __future__ import annotations

import copy
import sqlite3
import re

from .execution_journal import ExecutionJournal, fingerprint
from .task_graph import TaskGraph, binding_sites, same_value


def _target(params, path):
    """Traverse explicit argument paths only, without aliases or wildcard matching."""
    if not isinstance(path, str) or not path:
        return None
    parts = path.split(".")
    if parts[0] in {"function", "code", "script", "command"}:
        return None
    for field in parts:
        if not field or field == "from_action":
            return None
        if isinstance(params, dict):
            params = params.get(field)
        elif isinstance(params, list) and field.isascii() and field.isdecimal() and int(field) < len(params):
            params = params[int(field)]
        else:
            return None
    return params if isinstance(params, str) and params.strip() else None


def _observes_value(check):
    return _observes_field(check, "result")


def _observes_field(check, root):
    if not isinstance(check, dict) or not isinstance(check.get("path"), str):
        return False
    fields = check["path"].split(".")
    if (len(fields) < 2 or not all(fields) or fields[0] != root
            or any(field.casefold() in {"ok", "status", "success", "verified", "message", "error"}
                   for field in fields[1:])):
        return False
    # A measure, a host acknowledgement or a presence test cannot replace
    # an independently specified value.
    return (len(set(check) & {"equals", "approx"}) == 1 and
            not set(check).intersection({"measure", "exists", "contains", "truthy"}))


def reader_ids(pairs, key):
    value = pairs.get(key)
    return (value,) if isinstance(value, str) else tuple(value or ())


def _approved_mcp_reader(tasks, writer, spec):
    """Bind caller-approved assertions to one named target on the same MCP server."""
    key = writer["id"]
    reader = tasks.nodes.get(spec["reader"], {})
    write = writer.get("args") or {}
    read = reader.get("args") or {}
    fields = spec.get("target_fields")
    checks = reader.get("expected_outcomes") or []
    if (not isinstance(fields, dict) or not fields or not write.get("server")
            or write.get("server") != read.get("server") or write.get("config") != read.get("config")
            or not write.get("tool") or not read.get("tool") or write["tool"] == read["tool"]
            or reader.get("type") != "mcp_read_tool" or reader.get("requires_approval")
            or reader.get("id") not in tasks.downstream([key])
            or not same_value(write, spec.get("write_args")) or not same_value(read, spec.get("read_args"))
            or any(binding_sites(writer)) or any(binding_sites(reader))
            or not checks or not same_value(checks, spec.get("expected_outcomes"))
            or any(not _observes_field(check, "structured_content") for check in checks)
            or set(spec).intersection({"request_fields", "preserve_paths"})):
        raise ValueError(f"{key}: MCP reader must match the approved tools, target and expected values.")
    for source, target in fields.items():
        identity = _target(write.get("arguments"), source)
        if not identity or identity != _target(read.get("arguments"), target):
            raise ValueError(f"{key}: MCP reader must inspect the same explicit object as the writer.")
    return reader["id"]


def approved_readbacks(graph, contracts):
    """A new built-in inspection must strengthen an existing caller review, never replace it."""
    pairs = _reviewed_pairs(graph, contracts)
    if not pairs:
        return pairs
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    tasks = TaskGraph(graph["actions"])
    for key in pairs:
        action = tasks.nodes[key]
        if action["type"] != "execute_dcc":
            continue
        args = action["args"]
        writer = registered_dcc_operation(args["host"], args["operation"])
        if writer.inspection or (writer.invocation_contract or {}).get("row_inspection"):
            required = [q["id"] for q in recovery_readers(tasks, key, {})]
            if not required:
                raise ValueError(f"{key}: custom observations cannot replace a registered inspection.")
            pairs[key] = list(dict.fromkeys((*reader_ids(pairs, key), *required)))
    return pairs


def _reviewed_pairs(graph, contracts):
    """Caller-owned expectations, outside the proposed graph. Bind both endpoints exactly."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    if not isinstance(contracts, dict):
        raise ValueError("Readback contracts must be keyed by write ID.")
    tasks = TaskGraph(graph["actions"])
    if tasks.errors:
        raise ValueError("; ".join(tasks.errors))
    pairs = {}
    for key, spec in contracts.items():
        if isinstance(spec, list):
            if not spec or not all(isinstance(part, dict) for part in spec):
                raise ValueError(f"{key}: supply one or more independent readers")
            ids = [_reviewed_pairs(graph, {key: part})[key] for part in spec]
            if len(ids) != len(set(ids)):
                raise ValueError(f"{key}: combine predicates for the same reader")
            pairs[key] = ids
            continue
        writer = tasks.nodes.get(key, {})
        if not isinstance(spec, dict) or not isinstance(spec.get("reader"), str):
            raise ValueError("An independent readback requires a reader action ID.")
        if writer.get("type") == "mcp_call_tool":
            pairs[key] = _approved_mcp_reader(tasks, writer, spec)
            continue
        if writer.get("type") != "execute_dcc":
            raise ValueError("Expected a registered DCC write.")
        reader = tasks.nodes.get(spec.get("reader"), {})
        target = writer["args"]
        read = reader.get("args", {})
        host = target.get("host")
        fields = spec.get("target_fields")
        if not isinstance(fields, dict) or not fields or any(
                not _target(target.get("params"), k)
                or _target(target.get("params"), k) != _target(read.get("params"), v)
                for k, v in fields.items()):
            raise ValueError(f"{key}: reader and writer must share explicit target identities.")
        descriptor = registered_dcc_operation(host, read.get("operation"))
        origin = registered_dcc_operation(host, target.get("operation"))
        if not origin or not origin.mutates_project:
            raise ValueError(f"{key}: expected a registered write.")
        checks = reader.get("expected_outcomes") or []
        if not (reader.get("type") == "query_dcc" and reader["id"] in tasks.downstream([key])
                and descriptor and descriptor.mutates_project is False
                and descriptor.context_read_safe is True and not reader.get("requires_approval")
                and host == read.get("host") and target.get("session_port") == read.get("session_port")
                and same_value(target, spec.get("write_args"))
                and same_value(read, spec.get("read_args"))
                and checks and same_value(checks, spec.get("expected_outcomes"))
                and all(_observes_value(c) for c in checks)
                and not any(binding_sites(reader))):
            raise ValueError(f"{key}: approved target, independent reader or expected values do not match.")
        pairs[key] = reader["id"]
    return pairs


def _creation_destination(action):
    """Only factories with reviewed typed inputs and a reflected creation receipt."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    args = action.get("args") or {}
    if args.get("host") != "tech_connector" or action.get("type") != "execute_dcc":
        return None
    writer = registered_dcc_operation(args["host"], args["operation"])
    spec = getattr(writer, "inspection", {}) or {}
    if spec.get("operation") == "editor.inspect_authored_asset":
        from .execution_contracts import inspection_inputs
        params = inspection_inputs(spec, args.get("params") or {})
        if not params or not all(isinstance(v, str) and v.strip() for v in params.values()):
            raise ValueError("Authored asset destination must be established before dispatch.")
        return params
    destination_keys = set((getattr(writer,"invocation_contract",{}) or {}).get("creation_identity",()))
    properties_by_id = (spec.get("operation") == "editor.properties" and spec.get("property_mapping")
                        and destination_keys == {"type_id","name","folder"})
    if ((spec.get("operation") != "editor.inspect_asset_reflection" and not properties_by_id)
            or spec.get("result_params") != {"asset_id":"asset_id"}):
        return None
    fields = writer.input_schema["properties"]
    values = args.get("params") or {}
    params = {k:values.get(k, fields.get(k, {}).get("default")) for k in ("type_id","name","folder")}
    if not all(isinstance(v, str) and v.strip() for v in params.values()) or params["type_id"] == "tc.level":
        return None
    return params


def before_dispatch(action, project_root):
    """Record absence before a strict create, never infer it after a disconnect."""
    from pathlib import Path
    params = _creation_destination(action)
    if not params:
        return "dispatch_pending"
    from tech_connector.game_engine.assets.asset_operations_service import _safe_asset_name
    from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
    root = Path(project_root).resolve()
    folder = (root / Path(params["folder"]).expanduser()).resolve()
    descriptor = builtin_asset_type_registry().require(params["type_id"])
    suffix = descriptor.extensions[0] if descriptor.extensions else ".tcasset"
    path = folder / (_safe_asset_name(params["name"]) + suffix)
    if not path.is_relative_to(root) or path.is_symlink() or path.exists():
        raise ValueError("Creation requires an unused destination inside the reviewed project.")
    return "creation_pending_absent"


def confirmed_creation(engine, graph, context, tasks, key, action, results, measured):
    """Use the same concrete identity and observation shape during execution and recovery."""
    from .request_postconditions import _read
    receipt = (results[key].get("raw_result") or {}).get("result")
    target = receipt.get("asset_id") if isinstance(receipt, dict) else None
    if not isinstance(target, str) or not re.fullmatch(r"tc\.asset\.[a-f0-9]{32}", target):
        raise ValueError("Creation did not establish its asset identity.")
    query = next(q for q in recovery_readers(tasks, key, graph.get("_approved_readbacks", {}),
                                            garden_target=target) if q["id"] == action["id"])
    if query["args"]["operation"] != action["args"]["operation"]:
        # editor.properties returns the inner properties by ID. Reopen
        # the destination too, so a different ID or renamed file cannot pass.
        current = _read(engine, graph, context, query["args"], False)
        if not same_value(current.get("properties"), measured):
            raise ValueError("The created asset changed during inspection.")
        measured = current
    if measured.get("asset_id") != target:
        raise ValueError("Inspection returned a different created asset.")
    return query, measured


def recovery_readers(tasks, key, pairs, *, garden_target=None, allow_destination=False):
    from .execution_progress import _registry_checks_match, _matched_rows
    from .action_execution_engine import _matches_registered_inspection
    action = tasks.nodes[key]
    if action["type"] == "mcp_call_tool":
        # approved_readbacks already binds server, config, tools, graph order,
        # arguments, target and all expected structured fields.
        for child in reader_ids(pairs, key):
            query = tasks.nodes[child]
            if query["type"] == "mcp_read_tool" and not query.get("requires_approval"):
                yield query
        return
    candidates = []
    downstream = tasks.downstream([key])
    for child in tasks.order:
        query = tasks.nodes[child]
        if (child not in downstream or query.get("type") != "query_dcc"
                or query.get("requires_approval")):
            continue
        sites = list(binding_sites(query))
        if sites:
            # Only a journaled identity may replace the producer's own ID.
            # Match the symbolic contract before substituting the target.
            if ((garden_target or allow_destination) and key not in pairs
                    and query["args"]["operation"] in {"editor.inspect_asset_reflection","editor.properties"}
                    and all(path in {("args", "params", "asset_id"), ("input", "params", "asset_id")}
                            and binding == {"from_action": key, "result_path": "asset_id"}
                            for path, binding in sites)
                    and query.get("input", query["args"]) == query["args"]
                    and _matches_registered_inspection(query, action, evidence_only=True)
                    and _registry_checks_match(query, action)):
                bound = copy.deepcopy(query)
                if query["args"]["operation"] == "editor.properties":
                    # Reopen the exact typed destination. Preserve all property
                    # predicates and, when known, require the original receipt ID.
                    params = _creation_destination(action)
                    checks = bound["expected_outcomes"]
                    if not params or not checks or not all(
                            isinstance(c,dict) and str(c.get("path","")).startswith("result.") for c in checks):
                        continue
                    for check in checks:
                        check["path"] = "result.properties." + check["path"][7:]
                    checks.extend([{"path":"result.type_id","equals":params["type_id"]},
                                   {"path":"result.asset_id", **({"equals":garden_target} if garden_target else {"truthy":True})}])
                    bound["args"]["operation"] = "editor.inspect_authored_asset"
                    bound["args"]["params"] = params
                    bound["input"] = bound["args"]
                    yield bound
                    continue
                if not garden_target:
                    params = _creation_destination(action)
                    if params:
                        bound["args"]["operation"] = "editor.inspect_authored_asset"
                        bound["args"]["params"] = params
                        bound["input"] = bound["args"]
                        yield bound
                    continue
                bound["args"]["params"]["asset_id"] = garden_target
                bound["input"] = bound["args"]
                bound["expected_outcomes"].append({"path": "result.asset_id", "equals": garden_target})
                yield bound
            continue
        candidates.append(query)
        if key in pairs:
            if child in reader_ids(pairs, key):
                yield query
        elif (_matches_registered_inspection(query, action, evidence_only=True)
              and _registry_checks_match(query, action)):
            yield query
    if key not in pairs:
        for reader in _matched_rows(action, candidates):
            yield tasks.nodes[reader]


def _add_missing_readers(actions):
    """Insert only independent observers. Keep all existing IDs, inputs and DAG edges."""
    from .prompt.prompt_dispatch_service import _direct_observations
    tasks = TaskGraph(actions)
    if tasks.errors:
        raise ValueError("; ".join(tasks.errors))
    occupied = set(tasks.nodes)
    expanded = []
    for action in actions:
        expanded.append(action)
        key = action["id"]
        if (action.get("type") != "execute_dcc"
                or not isinstance(action.get("args"), dict) or any(binding_sites(action))):
            continue
        # Generate observations in isolation so unrelated branches can never
        # become implicit parents. The independent input is never dispatched.
        specimen = {"id": "writer", "type": "execute_dcc", "args": copy.deepcopy(action["args"])}
        proposed = _direct_observations([specimen], "")
        if (not proposed or proposed[0]["id"] != "writer" or proposed[0]["type"] != "execute_dcc"
                or not same_value(proposed[0]["args"], action["args"])):
            raise ValueError("Inspection planning changed a requested write.")
        if len(proposed) == 1:
            continue
        downstream = tasks.downstream([key])
        from .prompt.revision_bindings import rebind_positions
        for index, new in enumerate(proposed[1:], 1):
            if new.get("type") != "query_dcc":
                raise ValueError("Only independent reads may be added to a submission.")
            args = rebind_positions([{"arguments":new["args"]}], {"writer":key})[0]["arguments"]
            if any(row.get("type") == "query_dcc" and row["id"] in downstream
                   and same_value(row.get("args"), args) for row in actions):
                # A caller's existing check must stand on its own merits.
                continue
            name = f"inspect_{key}_{index}"
            while name in occupied:
                name += "_"
            occupied.add(name)
            checks = rebind_positions([{"expected_outcomes":new["expected_outcomes"]}],
                                      {"writer":key})[0]["expected_outcomes"]
            expanded.append({"id":name,"type":"query_dcc","args":args,
                             "depends_on":[key],"expected_outcomes":checks})
    return expanded


def prepare_submission(plan, *, project_root=None, submission_id=None, readback_contracts=None,
                       state_contracts=None, state_readers=None, condition_review=None):
    """Construct a reviewable recovery plan offline, without dispatch or auto-approval."""
    from uuid import uuid4
    from .action_execution_engine import ActionExecutionEngine, ExecutionContext, _bind_session_ports
    from .prompt.prompt_dispatch_service import _direct_observations

    engine = ActionExecutionEngine()
    key = str(submission_id or uuid4().hex)
    contracts = copy.deepcopy(readback_contracts or {})
    report = {"submission_id":key, "ready":False, "live_verified":False, "readers":{},
              "policy":{"submission_id":key,"require_recoverable_writes":True,"readback_contracts":contracts}}
    graph = copy.deepcopy(plan)
    graph.pop("_approved_readbacks",None)
    graph.pop("_state_checks", None)
    graph.pop("_state_observations", None)
    if state_contracts is not None:
        report["policy"]["state_contracts"] = copy.deepcopy(state_contracts)
    try:
        from .action_execution_engine import _dcc_plan
        # Preserve caller-supplied action metadata and branch structure.
        # Only replace the inputs with the canonical version used by dispatch.
        for action, bound in zip(graph.get("actions") or (), _dcc_plan(graph)["actions"]):
            if bound["type"] in {"execute_dcc", "query_dcc"}:
                for alias in ("arguments", "payload"):
                    action.pop(alias, None)
                action.update(id=bound["id"], type=bound["type"], args=bound["args"])
                if "input" in action:
                    action["input"] = action["args"]
                if action.get("dependency_action_ids") and "depends_on" not in action:
                    action["depends_on"] = bound["depends_on"]
        # Add readers only to a bare ordered write list. Never linearize an
        # existing DAG or replace caller-owned comparisons or dependencies.
        actions = graph.get("actions") or []
        if (actions and not contracts and all(isinstance(a,dict) and a.get("type")=="execute_dcc"
                and a.get("id") and isinstance(a.get("args"),dict) and not a.get("depends_on")
                and not a.get("dependencies") and not a.get("expected_outcomes")
                and not any(binding_sites(a)) for a in actions)):
            proposed = _direct_observations(copy.deepcopy(actions), "")
            writes = [(a["id"],a["args"]) for a in proposed if a["type"]=="execute_dcc"]
            if not same_value(writes,[(a["id"],a["args"]) for a in actions]):
                raise ValueError("Inspection planning changed the requested writes")
            graph["actions"] = proposed
        elif actions:
            graph["actions"] = _add_missing_readers(actions)
        validation = engine.validate_plan(copy.deepcopy(graph), project_root=project_root,
                                          condition_review=condition_review)
        if not validation["valid"]:
            return dict(report, errors=validation["errors"])
        checked = validation["graph"]
        from .request_postconditions import compile_request
        _bind_session_ports(checked, ExecutionContext(project_root=project_root))
        from .state_inspection import bind_state_checks, pin_assets
        pin_assets(checked, project_root)
        if "reviewed_asset_versions" in checked:
            graph["reviewed_asset_versions"] = checked["reviewed_asset_versions"]
            report["policy"]["reviewed_asset_versions"] = dict(checked["reviewed_asset_versions"])
        state_checks = bind_state_checks(checked, state_contracts, project_root, state_readers, discover=True, readbacks=contracts)
        if "reviewed_document_versions" in checked:
            graph["reviewed_document_versions"] = checked["reviewed_document_versions"]
            report["policy"]["reviewed_document_versions"] = copy.deepcopy(checked["reviewed_document_versions"])
        pairs = approved_readbacks(checked,contracts)
        report["request_constraints"] = compile_request(checked,report["policy"])
        if graph.get("goal") or graph.get("prompt"):
            report["policy"]["original_prompt"] = graph.get("goal") or graph["prompt"]
        checked["_approved_readbacks"] = pairs
        tasks = TaskGraph(checked["actions"])
        for action_id in tasks.order:
            if tasks.nodes[action_id].get("requires_approval"):
                report["readers"][action_id] = [r["id"] for r in
                    recovery_readers(tasks,action_id,pairs,allow_destination=True)]
                if action_id in state_checks:
                    check = state_checks[action_id]
                    report["readers"][action_id].append("state:" + check.reader.version)
                    if check.reviewed:
                        report["readers"][action_id].append("state:" + check.reviewed.reader.version)
        require_recoverable(checked,key,project_root)
        return dict(report, ready=True, graph=graph, errors=[])
    except (ValueError,KeyError,TypeError,AttributeError,OSError,RuntimeError,sqlite3.Error) as exc:
        return dict(report, errors=[str(exc)])


def _separate_state_only(action, pairs, graph):
    """Additional state reviews may not remove a mandatory operation-specific comparison."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    key = action["id"]
    if key in pairs or key not in graph.get("_state_checks", {}):
        return False
    args = action["args"]
    writer = registered_dcc_operation(args["host"], args["operation"])
    return bool(writer and not writer.inspection
                and not (writer.invocation_contract or {}).get("row_inspection"))


def _matches_host(action, host):
    if host == "mcp":
        return action["type"] == "mcp_call_tool"
    return action["type"] == "execute_dcc" and action["args"].get("host") == host


def require_recoverable(graph, submission_id, project_root):
    """Fail before writes if the caller requires restart-safe state inspection."""
    tasks = TaskGraph(graph["actions"])
    writes = [k for k in tasks.order if tasks.nodes[k].get("requires_approval")]
    if not writes:
        return
    snapshot = graph.get("host_session_snapshot") or {}
    ports = graph.get("dcc_session_ports") or {}
    host = snapshot.get("host") or (next(iter(ports)) if len(ports) == 1 else None)
    if host == "mcp":
        pinned = (snapshot.get("session_id") and not ports and
                  all(key in graph.get("_state_checks", {}) for key in writes) and
                  all(row["type"] in {"mcp_call_tool", "mcp_read_tool"}
                      and row["args"].get("server") == snapshot.get("server")
                      and "config" not in row["args"]
                      for row in tasks.nodes.values()))
    elif host == "tech_connector":
        from pathlib import Path
        pinned = (project_root and snapshot.get("project_dir")
                  and Path(project_root).resolve() == Path(snapshot["project_dir"]).resolve())
    else:
        pinned = host in ports and (snapshot.get("pid") or snapshot.get("process_id") or snapshot.get("session_id"))
    if not submission_id or not pinned:
        raise ValueError("Restart-safe execution needs a stable submission ID and pinned session.")
    if any("${pipeline_workspace}" in str(a.get("args", {})) for a in tasks.nodes.values()):
        raise ValueError("Resolve the pipeline workspace before reviewing a recoverable operation.")
    pairs = graph.get("_approved_readbacks", {})
    def covered(key):
        available = {q["id"] for q in recovery_readers(tasks, key, pairs, allow_destination=True)}
        if available:
            return set(reader_ids(pairs, key)).issubset(available)
        return _separate_state_only(tasks.nodes[key], pairs, graph)

    missing = [k for k in writes if not _matches_host(tasks.nodes[k], host) or not covered(k)]
    if missing:
        raise ValueError("No independent restart-safe reader for: " + ", ".join(missing))


def reconcile(engine, plan, context, submission_id):
    """Only compare fresh observations. Never infer authority to replay or undo."""
    result = {"verified": False, "writes_dispatched": 0, "replay_authorized": False, "steps": {}}
    if not submission_id:
        return dict(result, status="missing_submission")
    validation = engine.validate_plan(
        copy.deepcopy(plan), default_host=context.current_dcc_host, project_root=context.project_root,
        condition_review=context.services.get("condition_review"),
    )
    if not validation["valid"]:
        return dict(result, status="invalid_plan", errors=validation["errors"])
    from .execution_journal import BusyTarget, hold_targets
    graph = validation["graph"]
    try:
        with hold_targets(graph, context.project_root):
            return _inspect_submission(engine, graph, context, submission_id, result)
    except BusyTarget as exc:
        return dict(result, status="target_busy", errors=[str(exc)])


def _inspect_submission(engine, graph, context, submission_id, result, *, continuation=None):
    from .action_execution_engine import _bind_session_ports

    local = copy.copy(context)
    local.policy = dict(context.policy)
    local.services = dict(context.services)
    local.services.pop("condition_review", None)
    local.services.pop("branch_recovery", None)
    local.approved = False
    local.dry_run = False
    from .request_postconditions import compile_request, observe
    try:
        _bind_session_ports(graph, local)
        from .state_inspection import bind_state_checks, reviewed_assets, asset_versions
        guarded, _ = reviewed_assets(graph, recoverable=True, review=local.policy.pop("reviewed_asset_versions", None))
        state_checks = bind_state_checks(graph, local.policy.pop("state_contracts", None),
                                         local.project_root, local.services.get("state_readers"),
                                         discover=True, engine=engine, context=local,
                                         readbacks=local.policy.get("readback_contracts"))
        contracts = local.policy.pop("readback_contracts", {})
        pairs = approved_readbacks(graph, contracts)
        if continuation is not None:
            graph["_approved_readbacks"] = pairs
            require_recoverable(graph, submission_id, local.project_root)
        checks = compile_request(graph,{**local.policy,"readback_contracts":contracts})
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        return dict(result,status="invalid_plan",errors=[str(exc)])
    if checks:
        graph["_request_checks"] = checks
    record = ExecutionJournal(submission_id, "").inspect(
        graph, local.project_root, contracts,
        original_prompt=local.policy.get("original_prompt") or local.policy.get("goal"))
    if not record or not record["scope_matches"]:
        return dict(result, status="scope_mismatch" if record else "unknown_submission")
    result["prior_execution_id"] = record["prior_execution_id"]
    if record["prior_state"] == "archived":
        return dict(result, status="archived_receipt", requires_inspection=True)
    from .unreal.scene_transitions import reviewed_scene_scope
    tasks = TaskGraph(graph["actions"])
    dispatched = [key for pos, key in enumerate(tasks.order, 1)
                  if record["positions"].get(pos) not in {None, "not_dispatched"}]
    graph = reviewed_scene_scope(graph, dispatched)
    snapshot = graph.get("host_session_snapshot") or {}
    ports = graph.get("dcc_session_ports") or {}
    host = snapshot.get("host") or (next(iter(ports)) if len(ports) == 1 else None)
    if not snapshot or not host or (host != "tech_connector" and not (snapshot.get("pid") or snapshot.get("process_id") or snapshot.get("session_id"))):
        return dict(result, status="session_identity_required")
    def check_session():
        try:
            if engine._session_preflight(graph, local).get("ok") is True:
                return None
            failure = dict(result, status="session_changed")
        except Exception as exc:
            failure = dict(result, status="session_unavailable",
                           errors=[f"Cannot confirm the reviewed session ({type(exc).__name__})."])
        for step in result["steps"].values():
            if step["state"] == "postconditions_observed":
                step["state"] = "needs_inspection"
        return failure

    problem = check_session()
    if problem:
        return problem
    for position, key in enumerate(tasks.order, 1):
        action = tasks.nodes[key]
        if not action.get("requires_approval"):
            continue
        state = record["positions"].get(position)
        entry = result["steps"][key] = {"prior_state": state, "state": "needs_inspection"}
        if not state or state == "not_dispatched":
            entry["state"] = "not_dispatched"
            continue
        if not _matches_host(action, host):
            continue
        if key in guarded:
            asset = guarded[key]
            confirmed = record["asset_versions"].get(fingerprint(asset))
            try:
                if confirmed and confirmed != asset_versions(local.project_root, [asset])[asset]:
                    entry["state"] = "conflict"
                    continue
            except Exception as exc:
                entry.update(state="reader_unavailable", error=type(exc).__name__)
                continue
        target = record.get("garden_targets", {}).get(position) if host == "tech_connector" else None
        readers = list(recovery_readers(tasks, key, pairs, garden_target=target,
                                       allow_destination=state == "creation_pending_absent"))
        if ((not readers and not _separate_state_only(action, pairs, graph))
                or not set(reader_ids(pairs, key)).issubset(q["id"] for q in readers)):
            continue
        if key in state_checks:
            try:
                review = state_checks[key]
                if hasattr(review, "capture"):
                    review.baseline = record["measurements"].get(position)
                verdict, digest = review.inspect()
            except Exception as exc:
                entry.update(state="reader_unavailable", error=type(exc).__name__)
                continue
            prior = record.get("observed_states", {}).get(position)
            if prior and digest != prior:
                verdict = "conflict"
            entry["state_comparison"] = verdict
            if verdict != "observed":
                entry["state"] = verdict
                continue
        entry["inspections"] = {}
        entry["unconfirmed_readers"] = []
        for query in readers:
            child = query["id"]
            # Rebuild a standalone read. Drop repair hooks and inspection sources
            # so a discrepancy cannot cause even an idempotent write.
            read = {k: copy.deepcopy(query[k]) for k in ("id","type","args","expected_outcomes")}
            read["max_retries"] = 0
            probe = {"host_session_snapshot": snapshot, "dcc_session_ports": ports, "actions":[read]}
            try:
                report = engine.execute_plan(probe, local)
            except Exception as exc:
                entry["unconfirmed_readers"].append(child)
                entry["inspections"][child] = "reader_unavailable"
                return dict(result,status="reconciliation_required",
                            errors=[f"Cannot read {child} ({type(exc).__name__})."])
            entry["inspections"][child] = report["acceptance"]["status"]
            if not report["acceptance"]["verified"]:
                entry["unconfirmed_readers"].append(child)
                continue
            saved = record["inspections"].get(fingerprint(child))
            current = report.get("results", {}).get(child, {}).get("raw_result") or {}
            field = "structured_content" if host == "mcp" else "result"
            if saved and (field not in current or fingerprint(current[field]) != saved):
                entry["inspections"][child] = "changed_since_confirmation"
                entry["unconfirmed_readers"].append(child)
                entry["state"] = "conflict"
        if not entry["unconfirmed_readers"]:
            entry["state"] = "postconditions_observed"
    if checks:
        try:
            if record["original_state"] is None:
                raise ValueError("Original request baseline unavailable")
            pending = {key for key, row in result["steps"].items()
                       if continuation is not None and row["state"] == "not_dispatched"}
            observe(engine, graph, local, checks, record["original_state"], pending=pending)
        except Exception as exc:
            for check in checks:
                step = result["steps"].get(check["write"])
                if step and step["state"] == "postconditions_observed":
                    step["state"] = "needs_inspection"
            return dict(result,status="reconciliation_required",errors=[str(exc)])
    # A scene switch or host restart between the preflight and the last
    # read can yield matching values from a different application session.
    problem = check_session()
    if problem:
        return problem
    if continuation is not None:
        continuation.update(record)
    states = [item["state"] for item in result["steps"].values()]
    result["status"] = ("postconditions_observed" if states and all(s == "postconditions_observed" for s in states)
                        else "reconciliation_required")
    return result

