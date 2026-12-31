"""Independent request constraints. No model/provider or fixture-specific branches."""
from __future__ import annotations

import copy
import re

from .execution_journal import fingerprint
from .task_graph import same_value

from .request_literals import constraints, _key

_SELECTORS = ("property_name","parm_name","parameter_name","input_name")


def _subject(text):
    label = re.sub(r"^(?:the|its)\s+", "", text, flags=re.I).removesuffix("'s").strip(" '\"")
    return "" if label.casefold() in {"the","its","this","that"} else label


def _owners(query):
    # Inspectors address owners independently of the property being edited.
    # Never use proposed values or the model's action order to resolve a tie.
    return [v for k,v in query["params"].items()
            if k in {"asset_path","node_path","blueprint_path","object_name","material_name",
                     "actor_query","name","mesh_name","armature_name"} and isinstance(v,str)]


def _matches_owner(query, subject):
    owners = _owners(query)
    return len(owners)==1 and subject in (owners[0],owners[0].rsplit("/",1)[-1])


def _reflectable(query):
    return query["host"]=="tech_connector" and isinstance(query["params"].get("asset_id"),str)


def _bound_requests(changes, projections):
    """Resolve unique subjects statically. For opaque asset IDs, bind against live names."""
    pending = {}
    for phrase,wanted in changes:
        candidates = []
        words = phrase.split()
        for key,(query,fields,_) in projections.items():
            for name,(actual,path) in fields.items():
                for i in range(len(words)):
                    label = " ".join(words[i:])
                    if label == name or (" " in label and _key(label)==_key(name)):
                        subject = _subject(" ".join(words[:i]))
                        candidates.append((key,name,path,actual,subject))
                        break
        if not candidates:
            raise ValueError(f"No verifiable write for requested field '{phrase}'")
        # Different interpretations of the target/property boundary are unsafe.
        if len({r[4] for r in candidates}) != 1:
            raise ValueError(f"Ambiguous property name in '{phrase}'")
        subject = candidates[0][4]
        if subject and len(candidates)>1:
            candidates = [r for r in candidates if _matches_owner(projections[r[0]][0],subject)
                          or _reflectable(projections[r[0]][0])]
        if len(candidates)==1:
            key,name,path,actual,subject = candidates[0]
            if not same_value(actual,wanted):
                raise ValueError(f"Proposed value for '{name}' disagrees with the original request")
            yield key,path,wanted,subject,None
        elif subject and candidates and all(_reflectable(projections[r[0]][0]) for r in candidates):
            group = tuple((k,p) for k,_,p,_,_ in candidates)
            requests = pending.setdefault(group,{})
            if subject in requests:
                raise ValueError(f"Multiple assignments for '{phrase}' require explicit stages")
            requests[subject] = wanted
        else:
            raise ValueError(f"Ambiguous or unknown target for '{phrase}'")
    for group,requests in pending.items():
        if len(group)!=len(requests):
            raise ValueError("Each named target must have a distinct observable edit")
        for key,path in group:
            fields = projections[key][1]
            value, = [v for v,p in fields.values() if p==path]
            yield key,path,None,"",dict(owners=requests,proposed=value,group=fingerprint(group))


def _preservation_checks(writes, projections, grouped, fixed):
    """Protect each independent target. Merge only identical snapshot queries."""
    if len(writes)!=len(projections) or set(projections)!=set(grouped):
        raise ValueError("Preservation requires a verified assignment for each target")
    scopes = {}
    for action in writes:
        key = action["id"]
        query, fields, prefix = projections[key]
        if action["args"]["params"].get("replace"):
            raise ValueError("Cannot preserve omitted properties in replacement mode")
        bucket = scopes.setdefault(fingerprint([query,prefix]),(action,grouped[key],set(),[]))
        bucket[2].update(grouped[key]["expected"])
        bucket[3].extend((field,path) for field,(_,path) in fields.items())
    seen = set()
    for action,check,allowed,fields in scopes.values():
        query, prefix = check["reader"],check["scope"]
        for raw,wanted in fixed:
            name = re.sub(r"^(?:its|the)\s+","",raw,flags=re.I)
            for field,path in fields:
                if _key(field)==_key(name) or (name=="*" and path not in allowed):
                    raise ValueError(f"Plan would write protected field '{field}'")
            if prefix is not None:
                if name=="*":
                    check["allowed"] = sorted(allowed)
                if name in check["preserve"] and not same_value(check["preserve"][name],wanted):
                    raise ValueError("Conflicting preservation values")
                check["preserve"][name] = wanted
            else:
                if name=="*":
                    raise ValueError("Cannot independently observe every other property on this target")
                sibling,path,identities = _sibling_reader(action,query,name)
                signature = fingerprint([sibling,path,wanted])
                if signature not in seen:
                    seen.add(signature)
                    yield dict(write=check["write"], reader=sibling,expected={},preserve={},
                               protected_paths=["result."+path],fixed_value=wanted,identities=identities)


def _projection(action):
    """Map proposed fields to the independent observation surface declared by the host."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .execution_contracts import inspection_inputs
    args = action["args"]
    host, op = args["host"],args["operation"]
    descriptor = registered_dcc_operation(host,op)
    if not descriptor:
        return None
    spec = descriptor.inspection or {}
    params = args.get("params",{})
    values = {**descriptor.optional, **params}
    reader = inspection_inputs(spec,values)
    if spec.get("result_params"):
        from .submission_recovery import _creation_destination
        reader = _creation_destination(action)
        if reader is None:
            return None
        spec = {**spec, "operation":"editor.inspect_authored_asset","property_result":"properties"}
    if reader is None or not spec.get("operation"):
        return None
    fields = {}
    mapping = spec.get("property_mapping")
    prefix = spec.get("property_result","")
    if mapping and isinstance(params.get(mapping),dict):
        for name,v in params[mapping].items():
            fields[name] = (v, (prefix+"." if prefix else "")+name)
    for path,binding in spec.get("checks",{}).items():
        name = binding if isinstance(binding,str) else binding["parameter"]
        if name in params and name not in (spec.get("params") or {}).values() and name not in (spec.get("singleton_params") or {}).values():
            label = name
            if name == "value":
                label = next((params[k] for k in _SELECTORS
                              if isinstance(params.get(k),str)),name)
            # A length-only projection cannot prove a requested sequence.
            if isinstance(binding,dict) and binding.get("normalize")=="length":
                continue
            fields.setdefault(label, (params[name],path))
    query = dict(host=host,operation=spec["operation"],params=reader)
    if "session_port" in args:
        query["session_port"] = args["session_port"]
    return query, fields, prefix if mapping else None


def _bind_identity(action, check, subject):
    """Require a named owner to match the reader, including its full path if supplied."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    args = action["args"]
    params = args.get("params",{})
    spec = registered_dcc_operation(args["host"],args["operation"]).inspection or {}
    # A reviewed alternative can have a completely different result schema.
    # Its target binding was checked separately in approved_readbacks.
    if check["reader"]["operation"] != spec.get("operation"):
        spec = {}
    sources = set(spec.get("params",{}).values()) | set(spec.get("singleton_params",{}).values())
    identities = {}
    for path,binding in spec.get("checks",{}).items():
        name = binding if isinstance(binding,str) else binding["parameter"]
        if name in sources and name in params:
            identities[path] = params[name]
        elif path in check["expected"] and isinstance(binding,dict) and binding.get("normalize"):
            # Use the same registered conversion and tolerance as the controller,
            # but derive the comparison exclusively from the requested value.
            from .prompt.prompt_execution_context_service import registered_outcome_checks
            rules = registered_outcome_checks({"checks":{path:binding}}, {name:check["expected"][path]})
            if len(rules)!=1:
                raise ValueError("No unambiguous comparison for the requested value")
            check.setdefault("comparisons",{})[path] = rules[0]
    if identities and check["reader"]["operation"] != "editor.inspect_authored_asset":
        check["identities"] = identities
    if not subject:
        return
    if _reflectable(check["reader"]):
        if check.get("subject",subject) != subject:
            raise ValueError("Different requested targets cannot share a single property write")
        check["subject"] = subject
    elif not _matches_owner(check["reader"],subject):
        raise ValueError(f"Cannot confirm requested target '{subject}' from the independent reader")


def _sibling_reader(action,query,name):
    """Reuse a named-property reader for an adjacent field on the same owner."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    args = action["args"]
    spec = registered_dcc_operation(args["host"],args["operation"]).inspection or {}
    reader = copy.deepcopy(query)
    for group in ("params","singleton_params"):
        for target,source in spec.get(group,{}).items():
            if source not in _SELECTORS:
                continue
            reader["params"][target] = [name] if group=="singleton_params" else name
            checks = {path:(b if isinstance(b,str) else b["parameter"])
                      for path,b in spec.get("checks",{}).items()}
            value = next((p for p,b in checks.items() if b=="value"),None)
            identities = {p:(name if b==source else args["params"][b])
                          for p,b in checks.items() if b in args["params"] and b!="value"}
            if value:
                return reader,value,identities
    raise ValueError(f"No independently readable protected property '{name}'")


def _reviewed_projection(spec):
    """Join caller-owned literal bindings only after approved_readbacks pins both endpoints."""
    fields = spec["request_fields"]
    if not isinstance(fields,dict) or not fields:
        raise ValueError("Supply named request fields with argument and result paths")
    params = spec["write_args"]["params"]
    predicates = spec["expected_outcomes"]
    mapped = {}
    seen = set()
    for name,binding in fields.items():
        if (not isinstance(name,str) or not name.isidentifier() or not isinstance(binding,dict)
                or set(binding)!={"argument","result"}):
            raise ValueError("Malformed reviewed request field")
        argument, result = binding["argument"], binding["result"]
        if not isinstance(argument,str) or not isinstance(result,str) or not result.startswith("result."):
            raise ValueError("Invalid reviewed request field path")
        parts = argument.split(".")
        if (not all(parts) or parts[0] in {"code","script","function","command"}
                or argument in spec["target_fields"] or result in seen):
            raise ValueError("Bind distinct property values, not identities or executable content")
        value = params
        for part in parts:
            if isinstance(value,dict) and part in value:
                value = value[part]
            elif isinstance(value,list) and part.isascii() and part.isdecimal() and int(part)<len(value):
                value = value[int(part)]
            else:
                raise ValueError(f"Unresolved argument for reviewed property '{name}'")
        checks = [c for c in predicates if c.get("path")==result]
        if (value is None or len(checks)!=1 or "equals" not in checks[0]
                or not same_value(checks[0]["equals"],value)):
            raise ValueError(f"Reviewed predicate and argument disagree for '{name}'")
        mapped[name] = (value,result[7:])
        seen.add(result)
    return spec["read_args"],mapped,None


def _mcp_request_checks(graph, writes, contracts, fixed):
    """Only the caller can authorize a field projection. Never infer one from tool output."""
    from .submission_recovery import approved_readbacks, _observes_field

    pairs = approved_readbacks(graph, contracts)
    checks = []
    for action in writes:
        key = action["id"]
        if key not in pairs:
            raise ValueError("Preservation requires an approved observation for each MCP target")
        specs = contracts[key] if isinstance(contracts[key], list) else [contracts[key]]
        pending = {name: value for name, value in fixed}
        for spec in specs:
            protection = spec.get("protected_fields", {})
            if not isinstance(protection, dict):
                raise ValueError("Protected fields require an explicit observation path per field")
            observations = spec["expected_outcomes"]
            if not all("equals" in entry for entry in observations):
                raise ValueError("Use exact observations for protected MCP edits")
            expected = {entry["path"].partition(".")[2]: entry["equals"] for entry in observations}
            if len(expected) != len(observations):
                raise ValueError("Conflicting MCP observations for the same field")
            check = dict(write=key, reader=spec["read_args"], expected=expected, preserve={},
                         reader_type="mcp_read_tool", protected_paths=[])
            checks.append(check)
            for label, path in protection.items():
                if (not isinstance(label, str) or not label.strip()
                        or not _observes_field({"path": path, "equals": True}, "structured_content")):
                    raise ValueError("Invalid MCP preservation binding")
                for phrase, value in list(pending.items()):
                    name = re.sub(r"^(?:its|the)\s+", "", phrase, flags=re.I)
                    if name == "*" or _key(name) != _key(label):
                        continue
                    if value is not None:
                        raise ValueError("Preserving a specific MCP value requires an approved assignment")
                    del pending[phrase]
                check["protected_paths"].append(path)
        if pending:
            raise ValueError("No approved MCP observation for " + ", ".join(pending))
    return checks


def compile_request(graph, policy=None):
    """Resolve literal goals against proposals. Reject contradictions before any dispatch."""
    policy = policy or {}
    text = policy.get("original_prompt") or policy.get("goal") or graph.get("goal") or graph.get("prompt")
    if not text:
        clauses = (graph.get("planning_review") or {}).get("reviewed_request_clauses") or {}
        text = "\n".join(str(v) for v in clauses.values())
    writes = [a for a in graph["actions"] if a.get("requires_approval")]
    if not writes:
        return []
    if not isinstance(text,str):
        raise ValueError("The original request must be text")
    supplemental = []
    reviewed = {}
    contracts = policy.get("readback_contracts") or {}
    for key,raw in contracts.items():
        for spec in raw if isinstance(raw,list) else [raw]:
            if "request_fields" in spec:
                if key in reviewed:
                    raise ValueError("Combine the property bindings for one edit on one reviewed reader")
                reviewed[key] = _reviewed_projection(spec)
            paths = spec.get("preserve_paths",[])
            if not paths:
                continue
            if (not isinstance(paths,list) or not all(isinstance(p,str) and p.startswith("result.")
                    and all(p.split(".")) for p in paths)):
                raise ValueError("Preservation paths must point into the reviewed reader result")
            supplemental.append(dict(write=key,reader=spec["read_args"],expected={},preserve={},
                                     protected_paths=paths))
    for check in supplemental:
        check["request_digest"] = fingerprint(text)
    changes, fixed, complete = constraints(text)
    if fixed and not changes and all(action["type"] == "mcp_call_tool" for action in writes):
        checks = _mcp_request_checks(graph, writes, contracts, fixed)
        return [dict(check, request_digest=fingerprint(text)) for check in checks]
    if not changes and not fixed:
        return supplemental
    projections = {}
    for action in writes:
        if action["type"] == "execute_dcc":
            projection = reviewed.get(action["id"]) or _projection(action)
            if projection:
                projections[action["id"]] = projection
    actions = {a["id"]:a for a in writes}
    grouped = {}
    for key,path,wanted,subject,choices in _bound_requests(changes,projections):
        query, fields, prefix = projections[key]
        check = grouped.setdefault(key,dict(write=key, reader=query, expected={},preserve={},scope=prefix))
        if path in check["expected"] and not same_value(check["expected"][path],wanted):
            raise ValueError(f"Conflicting values for '{path}'")
        check["expected"][path] = wanted
        if choices:
            check.setdefault("resolve",{})[path] = choices
        _bind_identity(actions[key],check,subject)
    if fixed:
        supplemental.extend(_preservation_checks(writes,projections,grouped,fixed))
    if complete:
        if set(actions) != set(grouped):
            raise ValueError("The plan contains writes outside the requested assignments")
        for key,check in grouped.items():
            _,fields,prefix = projections[key]
            # Property dictionaries have a closed, caller-controlled set of keys.
            # A replacement could delete additional fields absent from the request.
            if prefix is not None and (actions[key]["args"]["params"].get("replace")
                    or any(path not in check["expected"] for _,path in fields.values())):
                raise ValueError("The plan would change additional properties outside the request")
            check["assignment_scope"] = True
    checks = list(grouped.values()) + supplemental
    digest = fingerprint(text)
    for check in checks:
        check["request_digest"] = digest
    return checks


def _read(engine, graph, context, query, before):
    return _read_state(engine, graph, context, query, before, "query_dcc")


def _read_state(engine, graph, context, query, before, kind):
    from .execution_diagnostics import trace_observation
    from .observation_report import _matches_read
    from .action_execution_engine import _execution_scope
    local = _execution_scope(context)
    local.approved = local.dry_run = False
    local.services.pop("condition_review", None)
    local.services.pop("branch_recovery", None)
    for key in ("goal","original_prompt","readback_contracts","state_contracts","submission_id","require_recoverable_writes"):
        local.policy.pop(key,None)
    probe = {k:copy.deepcopy(graph[k]) for k in ("host_session_snapshot","dcc_session_ports") if k in graph}
    is_mcp = kind == "mcp_read_tool"
    field = "structured_content" if is_mcp else "result"
    probe["actions"] = [{"type":kind,"id":"observe","args":copy.deepcopy(query),"max_retries":0}]
    with trace_observation(before):
        report = engine.execute_plan(probe,local)
    result = report.get("results",{}).get("observe",{})
    raw = result.get("raw_result") or {}
    if (report.get("status") != "completed" or field not in raw or raw.get("preview_only")
            or not _matches_read(probe["actions"][0],result,raw,probe.get("dcc_session_ports") or {})):
        raise ValueError("Independent state inspection failed")
    if is_mcp and not same_value(raw.get("arguments"), query.get("arguments")):
        raise ValueError("Independent MCP inspection returned a different target")
    return raw[field]


def observe(engine, graph, context, checks, baseline=None, *, pending=()):
    """Only hashes of protected state enter the journal. Re-read after the whole graph."""
    from .action_execution_engine import _result_path_state
    captured = {}
    before = baseline is None
    snapshots = {}
    matched_owners = set()

    def read(query, kind="query_dcc"):
        # The cache is local to one observation phase, including its pinned session.
        key = fingerprint([kind, query])
        if key not in snapshots:
            if kind == "mcp_read_tool":
                snapshots[key] = _read_state(engine, graph, context, query, before, kind)
            else:
                snapshots[key] = _read(engine, graph, context, query, before)
        return snapshots[key]

    for check in checks:
        query = check["reader"]
        if before and not (check.get("resolve") or check["preserve"] or check.get("subject") or check.get("protected_paths") or check.get("identities")):
            continue
        data = read(query, check.get("reader_type", "query_dcc"))
        for field,identity in check.get("identities",{}).items():
            found,current = _result_path_state(data,field)
            if not found or not same_value(current,identity):
                raise ValueError(f"Protected property reader returned a different '{field}'")
        expected = dict(check["expected"])
        if check.get("subject") or check.get("resolve"):
            ref = dict(query,operation="editor.inspect_asset_reflection",
                       params={"asset_id":query["params"]["asset_id"]})
            row = read(ref)
            name = row["name"]
            if row["asset_id"] != ref["params"]["asset_id"] or name != check.get("subject",name):
                raise ValueError("Proposed asset identity differs from the requested target")
            for path,choice in check.get("resolve",{}).items():
                identity = choice["group"],name
                if identity in matched_owners or name not in choice["owners"]:
                    raise ValueError("Repeated or unexpected target in requested assignments")
                matched_owners.add(identity)
                expected[path] = choice["owners"][name]
                if not same_value(choice["proposed"],expected[path]):
                    raise ValueError(f"Proposed value on '{name}' disagrees with the requested assignment")
                captured[fingerprint([check["write"],query,path,"owner"])] = fingerprint(name)
        # During a branch change the pending assignment has no result yet.
        # Its identities, protected fields and original baseline still apply.
        if not before and check["write"] not in pending:
            for path,wanted in expected.items():
                if rule := check.get("comparisons",{}).get(path):
                    from .action_execution_engine import ActionExecutionEngine, SupervisedActionResult
                    action = {"id":"observe","type":"query_dcc","args":query}
                    bound = SupervisedActionResult("observe","query_dcc",expected_outcomes=[rule])
                    verdict, = ActionExecutionEngine._validate_expected_outcomes(action,{"result":data},bound)
                    matches = verdict["passed"] is True
                else:
                    found,actual = _result_path_state(data,path)
                    matches = found and same_value(actual,wanted)
                if not matches:
                    raise ValueError(f"Final state disagrees with requested field '{path}'")
        if check.get("protected_paths"):
            for path in check["protected_paths"]:
                found,value = _result_path_state(data,path.partition(".")[2])
                if not found:
                    raise ValueError(f"Cannot read protected path '{path}'")
                if check.get("fixed_value") is not None and not same_value(value,check["fixed_value"]):
                    raise ValueError(f"Protected value differs at '{path}'")
                captured[fingerprint([check["write"],query,path])] = fingerprint(value)
        if not check["preserve"]:
            continue
        prefix = check["scope"]
        scope = _result_path_state(data,prefix)[1] if prefix else data
        if not isinstance(scope,dict):
            raise ValueError("Missing property snapshot")
        protected = {}
        for name,wanted in check["preserve"].items():
            if name == "*":
                protected["*"] = {k:v for k,v in scope.items()
                                  if (prefix+"." if prefix else "")+k not in check.get("allowed",expected)}
                continue
            keys = [k for k in scope if _key(k)==_key(name)]
            if len(keys)!=1:
                raise ValueError(f"Cannot uniquely resolve protected field '{name}'")
            actual = scope[keys[0]]
            if wanted is not None and not same_value(actual,wanted):
                raise ValueError(f"Protected field '{name}' differs from the requested value")
            protected[keys[0]] = actual
        captured[fingerprint([check["write"],query])] = fingerprint(protected)
    if baseline is not None and captured != baseline:
        raise ValueError("Protected state changed or its original snapshot is unavailable")
    return captured

