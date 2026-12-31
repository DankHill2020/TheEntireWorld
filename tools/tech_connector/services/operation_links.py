"""Compile output links from trusted producer contracts rather than model declarations."""
from __future__ import annotations

from reasoning_runtime.action.action_graph_service import action_result_references
from .result_contracts import link_state, result_contract, structured_field


def creation_target(params, keys, properties, *, asset_paths=False):
    """Compare effective creation targets, including omitted API defaults."""
    values = tuple(params.get(k, properties.get(k, {}).get("default", "")) for k in keys)
    if asset_paths:
        return tuple(str(v).strip().replace("\\", "/").rstrip("/").casefold() for v in values)
    return values


def _payload(path):
    return path.removeprefix("result.")


def check_structured_outputs(calls, documents):
    """Check closed MCP output shapes in both windowed and whole-plan proposals.

    Open or conditional return shapes still need a real receipt at dispatch.
    """
    errors, producers = [], {}
    for index, call in enumerate(calls, 1):
        if not isinstance(call, dict):
            raise ValueError("A proposed operation must be an object")
        for source, path in action_result_references(call.get("args"), call.get("expected_outcomes")):
            if not isinstance(source, str) or not isinstance(path, str):
                continue
            schema = producers.get(source)
            if not schema:
                continue
            field = structured_field(path)
            parts = field.split(".") if field else []
            for part in parts:
                if not isinstance(schema, dict) or any(key in schema for key in
                        ("$ref", "oneOf", "anyOf", "allOf", "patternProperties", "if", "prefixItems")):
                    break
                if schema.get("type") == "array" and part.isascii() and part.isdigit():
                    schema = schema.get("items")
                elif part in (schema.get("properties") or {}):
                    schema = schema["properties"][part]
                elif schema.get("additionalProperties") is False or schema.get("type") in (
                        "array", "string", "integer", "number", "boolean", "null"):
                    errors.append(f"Invalid argument in call {index}. {source} does not expose {path!r}.")
                    break
                else:
                    schema = schema.get("additionalProperties")
        if isinstance(call.get("op"), str):
            schema = documents.get(call["op"], {}).get("structured_content_schema")
            if schema:
                producers[f"planned_{index}"] = producers[f"mcp_{index}"] = schema
    return errors


def _link_state(producer, consumer, path):
    contract = result_contract(producer)
    outputs = set(contract.get("result_fields", ()))
    preview = getattr(consumer, "preview", {}) or {}
    if preview.get("operation") and preview["operation"] == getattr(producer, "key", None):
        outputs.add(_payload(preview.get("result_path", "result.context_fingerprint")))
    if (getattr(producer, "key", None) in preview.get("predecessor_operations", ())
            and preview.get("predecessor_result_path")):
        outputs.add(_payload(preview["predecessor_result_path"]))
    return link_state(contract["result_kind"], outputs, _payload(path)), sorted(outputs)


def output_links(actions, bindings):
    """Include nested parameters and independent acceptance checks. Never trust graph metadata."""
    links = []
    for action in actions:
        for source, path in action_result_references(action.get("args"), action.get("expected_outcomes")):
            if not isinstance(source, str) or source not in bindings:
                continue  # graph validation owns missing IDs and ordering
            producer = bindings[source]
            if not isinstance(path, str) or not path.strip():
                state, fields = "unsupported", []
            else:
                state, fields = _link_state(producer, bindings.get(action["id"]), path)
            links.append(dict(action_id=action["id"], source=source, operation=producer.key,
                              path=path, state=state, declared=fields))
    return links


def link_finding(link):
    known = ", ".join(link["declared"]) or "none declared"
    return (f"Invalid argument for {link['action_id']}. {link['source']} ({link['operation']}) "
            f"does not declare {link['path']!r}. Available outputs: {known}. "
            "Use a declared output or inspect the actual receipt before choosing the dependent input.")


def proposal_findings(calls, *, pending_reads=False):
    """Check model-proposed links before a draft can be offered for execution."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .task_graph import binding_sites, dependency_findings
    actions, bindings, findings = [], {}, []
    prefix = "mcp" if all(str(c.get("action_type", "")).startswith("mcp_") for c in calls) else "planned"
    available = set()
    unregistered = set()
    for index, call in enumerate(calls, 1):
        args = call.get("arguments") or {}
        key = f"{prefix}_{index}"
        findings.extend(dependency_findings(call, key, available, prefix))
        for _, link in binding_sites(call):
            source = link.get("from_action")
            if isinstance(source, str) and source in unregistered:
                findings.append(f"Invalid argument for {key}. No registered output contract for {source}.")
        available.add(key)
        actions.append(dict(id=key, args=args, expected_outcomes=call.get("expected_outcomes")))
        if call.get("action_type") in ("query_dcc", "execute_dcc"):
            op = registered_dcc_operation(args.get("host", ""), args.get("operation", ""))
            if op:
                bindings[key] = op
            else:
                unregistered.add(key)
    findings.extend(projected_conflicts(actions, bindings))
    for link in output_links(actions, bindings):
        if link["state"] == "declared":
            continue
        if (pending_reads and link["state"] == "inspect"
                and getattr(bindings[link["source"]], "context_read_safe", False)):
            continue  # final validation runs after controller snapshots have been consumed
        findings.append(link_finding(link))
    return findings


def creation_conflicts(actions, bindings):
    """Keep the planner's unique identities intact across windows and direct submissions."""
    seen = {}
    for action in actions:
        descriptor = bindings.get(action["id"])
        contract = getattr(descriptor, "invocation_contract", None) or {}
        keys = contract.get("creation_identity")
        if not keys or action.get("type") != "execute_dcc":
            continue
        args = action.get("args") or {}
        host = args.get("host")
        params = args.get("params", {})
        if not isinstance(params, dict):
            continue
        fields = (getattr(descriptor, "input_schema", {}) or {}).get("properties", {})
        values = {**{k: fields.get(k, {}).get("default") for k in keys}, **descriptor.optional, **params}
        if any(not isinstance(values.get(k), (str, int)) for k in keys):
            continue  # Dynamic identities still require live resolution.
        target = creation_target(values, keys, {}, asset_paths=host == "tech_connector")
        scope = (str(host), str(args.get("session_port")), descriptor.key, target)
        if scope in seen:
            yield f"{action['id']}: duplicate creation target of {seen[scope]}. Reuse the producer result."
        else:
            seen[scope] = action["id"]


def projected_conflicts(actions, bindings, *, projections=None):
    """Track identity sets per producer. An append cannot replace an existing row."""
    from .result_contracts import selected_projection
    states, errors = {}, []
    for action in actions:
        key = action["id"]
        contract = getattr(bindings.get(key), "invocation_contract", {}) or {}
        if not contract:
            continue
        params = (action.get("args") or {}).get("params") or {}
        if not isinstance(params, dict):
            continue
        if projection := selected_projection(contract, params):
            states[key] = projection
        rule = contract.get("inspect_generated_input") or {}
        source = params.get(rule.get("parameter"))
        if not isinstance(source, dict) or not isinstance(source.get("from_action"), str):
            continue
        state = states.get(source["from_action"])
        patch = params.get(rule.get("payload"))
        if not state or not isinstance(patch, dict):
            continue
        for collection, field in rule.get("unique_collections", {}).items():
            existing = state.setdefault(collection, [])
            names = {str(item.get(field, "")).casefold() for item in existing}
            update = rule.get("update_collections", {}).get(collection)
            if update:
                touched = set()
                for change in patch.get(update) or ():
                    if not isinstance(change, dict):
                        continue
                    name = str(change.get(field))
                    matches = [i for i,x in enumerate(existing) if x.get(field) == change.get(field)]
                    if name in touched or len(matches) != 1:
                        errors.append(f"Invalid argument for {key}. {update}.{field}={change.get(field)!r} "
                                      f"must identify exactly one existing member of {collection} on {source['from_action']} once.")
                    else:
                        # Preserve the original proposal while updating its projected state.
                        i = matches[0]
                        existing[i] = {**existing[i], **change}
                    touched.add(name)
            for item in patch.get(collection) or ():
                if not isinstance(item, dict) or field not in item:
                    continue
                name = str(item[field]).casefold()
                if name in names:
                    advice = f"Use {update} for changes." if update else "Reuse it instead of appending it."
                    errors.append(f"Invalid argument for {key}. {collection}.{field}={name!r} "
                                  f"already exists on {source['from_action']}. {advice}")
                names.add(name)
                nested = rule.get("update_fields_from", {}).get(collection)
                if nested and isinstance(item.get(nested), dict):
                    existing.append({**item[nested], **item})
                else:
                    existing.append(item)
        states[key] = state
    if projections is not None and not errors:
        projections.update(states)
    return errors


def bind_creation_targets(plan, requirements):
    """Reapply controller-owned identities before normalization, including on a full rewrite.

    A match must be unique in both directions. Never infer targets by list order,
    copy other arguments, introduce a new operation or overwrite a conflict.
    """
    import copy
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    if not requirements:
        return plan
    calls = plan.get("function_calls") or []
    matches = {}
    for index, call in enumerate(calls):
        args = call.get("arguments") or {}
        if call.get("action_type") != "execute_dcc" or not isinstance(args.get("params", {}), dict):
            continue
        host, key = args.get("host"), args.get("operation")
        if not isinstance(host, str) or not isinstance(key, str):
            continue
        op = registered_dcc_operation(host, key)
        identity = (getattr(op, "invocation_contract", None) or {}).get("creation_identity")
        if not identity:
            continue
        for number, requirement in enumerate(requirements):
            if requirement.get("host") != host or requirement.get("operation") != key:
                continue
            target = {k:v for k,v in requirement.get("params", {}).items()
                      if k in identity and isinstance(v, str) and v.strip()}
            supplied = args.get("params", {})
            if target and all(k not in supplied or supplied[k] == v for k,v in target.items()):
                matches.setdefault(index, {})[number] = target
    result = plan
    for index, options in matches.items():
        if len(options) != 1:
            continue
        number, target = next(iter(options.items()))
        if sum(number in values for values in matches.values()) != 1:
            continue
        missing = target.keys() - calls[index]["arguments"].get("params", {}).keys()
        if missing:
            if result is plan:
                result = copy.deepcopy(plan)
            params = result["function_calls"][index]["arguments"].setdefault("params", {})
            params.update({k: target[k] for k in missing})
            result.setdefault("bound_creation_targets", []).append(
                {"requirement": number + 1, "proposal": index + 1, "fields": sorted(missing)})
    return result


_INPUT_GUARD = "Check the generated target and its current state before editing."


def prepare_generated_inputs(calls, lookup):
    """Place registered identity reads before edits to newly produced targets.

    Preserve all existing IDs through one remap. Never move a later assertion
    forward or treat a read of the initial state as proof of the final effect.
    """
    from .prompt.revision_bindings import rebind_positions

    prepared, positions = [], {}
    for number, call in enumerate(calls, 1):
        args = call.get("arguments") or {}
        host, operation = args.get("host"), args.get("operation")
        if call.get("action_type") == "execute_dcc" and isinstance(host, str) and isinstance(operation, str):
            contract = getattr(lookup(host, operation), "invocation_contract", {}) or {}
            rule = contract.get("inspect_generated_input")
            params = args.get("params")
            if rule and isinstance(params, dict):
                parameter = rule["parameter"]
                value = params.get(parameter)
                if (isinstance(value, dict) and set(value) == {"from_action","result_path"}
                        and isinstance(value["from_action"], str) and value["from_action"] in positions):
                    reader = lookup(host, rule["operation"])
                    if not reader or reader.mutates_project or not reader.context_read_safe:
                        raise ValueError("Generated inputs require a registered safe read")
                    target = {"host":host, "operation":reader.key, "params":{parameter:value}}
                    if "session_port" in args:
                        target["session_port"] = args["session_port"]
                    checks = [{"path":"result." + rule["identity"], "equals":value}]
                    checks += [{"path":"result." + field, "exists":True} for field in rule["required_fields"]]
                    prior = prepared[-1] if prepared else {}
                    if prior.get("action_type") == "query_dcc" and prior.get("arguments") == target:
                        existing = prior.get("expected_outcomes") or []
                        prepared[-1] = {**prior, "expected_outcomes":[*existing, *(c for c in checks if c not in existing)]}
                    else:
                        prepared.append({"action_type":"query_dcc", "arguments":target, "expected_outcomes":checks,
                                         "reason":_INPUT_GUARD})
        prepared.append(call)
        positions[f"planned_{number}"] = f"planned_{len(prepared)}"
    return rebind_positions(prepared, positions) if len(prepared) != len(calls) else prepared


def proposal_view(calls, lookup):
    """Invert only controller-owned preparation for a new draft, never for execution.

    An inserted guard has no independent output in the proposal. Keep it if
    anything uses its result or if lowering does not recreate the exact graph.
    """
    from .prompt.revision_bindings import rebind_positions
    from .task_graph import references, same_value
    # An existing inspection can become a prerequisite without changing
    # its display reason. Recognize it by contract and exact reconstruction.
    guards = set()
    for i, (row, edit) in enumerate(zip(calls, calls[1:]), 1):
        if (row.get("action_type") != "query_dcc" or not row.get("expected_outcomes")
                or edit.get("action_type") != "execute_dcc"):
            continue
        args = edit.get("arguments") or {}
        op = lookup(args.get("host",""), args.get("operation",""))
        rule = (getattr(op,"invocation_contract",{}) or {}).get("inspect_generated_input")
        if rule and rule["operation"] == (row.get("arguments") or {}).get("operation"):
            guards.add(f"planned_{i}")
    if not guards or any(row.get("call_id") or guards.intersection(references(row, "planned"))
                         for row in calls):
        return calls, {}
    kept, positions = [], {}
    for i, row in enumerate(calls, 1):
        key = f"planned_{i}"
        if key not in guards:
            kept.append(row)
            positions[key] = f"planned_{len(kept)}"
    try:
        draft = rebind_positions(kept, positions)
        def executable(rows):
            return [{k:v for k,v in row.items() if k != "reason"} for row in rows]
        if same_value(executable(prepare_generated_inputs(draft, lookup)), executable(calls)):
            return draft, positions
    except (KeyError, ValueError, TypeError):
        pass
    return calls, {}
