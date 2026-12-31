"""Check plan scope, observed values, preview references and changes to existing properties."""

from __future__ import annotations
import json
import re


def _skin_transfer_scope_findings(plan, prompt, candidates):
    """Do not append a whole-mesh transfer to a specifically scoped update."""
    from tech_connector.services.dcc_literal_request_service import skin_literal_parameters
    literal = skin_literal_parameters(prompt)
    target = literal.get('target_mesh')
    # The selected-component operation cannot infer a complement. Keep an
    # explicit preservation clause ("leave unselected vertices alone") valid.
    inverse = re.search(
        r'\b(?:to|onto|on|for|update|weight|affect|modify|including|include)\s+'
        r'(?:(?:only|the|all|just)\s+)*(?:unselected|non-selected|not selected)\s+'
        r'(?:[\w-]+\s+){0,4}(?:vertices|verts|components)\b'
        r'|\b(?:except|excluding|other than)\s+(?:the\s+)?selected\s+(?:[\w-]+\s+){0,4}(?:vertices|verts|components)\b',
        prompt, re.I)
    if inverse and any(
            args.get('host') == 'maya' and args.get('operation') in {
                'rigging.preview_skin_transfer', 'rigging.transfer_skin_weights',
                'rigging.preview_selected_skin_transfer', 'rigging.transfer_selected_skin_weights'}
            for call in plan.get('function_calls') or []
            for args in [call.get('arguments') or {}]):
        return ['The request targets unselected components. Confirm an explicit complement selection before transferring skin weights.']
    if not target or not re.search(r'\b(?:selected|unselected)\s+(?:[\w-]+\s+){0,4}(?:vertices|verts|components)\b|\bvertex_indices\b',prompt,re.I):
        return []
    # Only exclude these tools from an unambiguous scoped task's grammar.
    # Composed plans with other targets are still checked call by call.
    stages = [stage for row in candidates if row.get('kind')=='dcc_api_resolution'
              and isinstance(row.get('value'),dict) for stage in row['value'].get('stages') or []]
    scoped_only = bool(stages) and all(stage.get('candidate') in {
        'rigging.preview_selected_skin_transfer','rigging.transfer_selected_skin_weights'} for stage in stages)
    names = {target}
    for row in candidates:
        value = row.get('value') or {}
        if (row.get('source')=='live_registered_inspection' and isinstance(value,dict)
                and value.get('host')=='maya' and value.get('operation')=='rigging.inspect_skin'
                and (value.get('params') or {}).get('mesh_name')==target and isinstance(value.get('result'),dict)):
            names.add(value['result'].get('mesh'))
    findings = []
    for call in plan.get('function_calls') or []:
        args = call.get('arguments') or {}
        if args.get('host')=='maya' and args.get('operation') in {'rigging.preview_skin_transfer','rigging.transfer_skin_weights'}:
            actual = (args.get('params') or {}).get('target_mesh')
            if (isinstance(actual,str) and actual in names) or (actual is None and scoped_only):
                findings.append('Whole-mesh transfer requires an unskinned target and cannot implement the selected-vertex update to '+target+
                    '. Use only the matching selected-skin preview/apply pair for this target, then independently inspect the result.')
    return findings


def _boolean_authoring_findings(plan, candidates, prompt):
    """Reject invalid expressions and provable counterexamples before preview."""
    from tech_connector.services.boolean_expression_service import parse_boolean_expression, boolean_preservation_counterexample, guarded_boolean_cases
    findings = []
    planned_variables={}
    for call in plan.get("function_calls") or []:
        args = call.get("arguments") or {}
        if args.get('host')=='unreal' and args.get('operation')=='blueprint.create_variable':
            params=args.get('params') or {}
            if params.get('variable_type')=='bool' and not params.get('is_array') and isinstance(params.get('variable_name'),str):
                planned_variables.setdefault(params.get('blueprint_path'),set()).add(params['variable_name'])
        if args.get("host") != "unreal" or args.get("operation") != "blueprint.set_boolean_expression":
            continue
        params = args.get("params") or {}
        try:
            _, _, cases = parse_boolean_expression(params.get("expression", ""))
            baselines = [graph.get("boolean_baseline") for context in candidates
                if context.get("kind") == "unreal_blueprint_context" and isinstance(context.get("value"), dict)
                and context["value"].get("target_asset") == params.get("blueprint_path")
                for graph in context["value"].get("focused_graphs") or [] if graph.get("name") == params.get("graph_name")]
            baseline = next((row for row in reversed(baselines) if isinstance(row, dict)
                and row.get("source_unchanged") is True
                and row.get("execution") == "actual_blueprint_vm_on_transient_instances"), None)
            if params.get('preserve_existing'):
                if baseline is None:
                    raise ValueError('An independent original VM baseline is required to preserve existing behavior')
                cases = guarded_boolean_cases(params['expression'], baseline)
            known = set(planned_variables.get(params.get('blueprint_path'),()))
            for context in candidates:
                value = context.get("value") or {}
                if context.get("kind") != "unreal_blueprint_context" or not isinstance(value, dict) or not value.get("ok"):
                    continue
                assets = {asset["asset_path"]: asset for asset in value.get("assets") or []}
                owners = {params.get("blueprint_path")}
                for _ in range(len(assets)):
                    parents = {str(assets[owner].get("parent_class") or "").split(".", 1)[0]
                        for owner in owners if owner in assets}
                    added = parents.intersection(assets) - owners
                    if not added:
                        break
                    owners.update(added)
                known.update(variable["name"] for owner in owners if owner in assets
                    for variable in assets[owner].get("variables") or [] if variable.get("type") == "bool")
            known.update(variable.get("name") for variable in params.get("variables") or [] if isinstance(variable, dict))
            unknown = set(cases[0]["properties"]) - known
            if unknown:
                findings.append("Boolean expression uses unverified member names: " + ", ".join(sorted(unknown)))
            for match in re.finditer(r"\breturn(?:s)?\s+(true|false)\s+(?:when|if)\s+([A-Za-z_]\w*)\s+(?:is|==)\s+(true|false)\b", prompt, re.I):
                expected, name, when = match.group(1).lower() == "true", match.group(2), match.group(3).lower() == "true"
                if name not in known:
                    continue
                counterexample = next((case for case in cases if case["properties"].get(name, when) == when and case["expected"] != expected), None)
                if counterexample:
                    findings.append("Boolean expression violates the explicit rule '" + match.group(0) + "': " +
                        json.dumps(counterexample["properties"]) + " returns " + str(counterexample["expected"]) + "; expected " + str(expected))
            # A preserved implementation is an independent contract. Comparing
            # only the new expression with its own generated truth table can
            # approve a perfectly compiled but semantically destructive edit.
            if re.search(r"\b(?:preserve|keep|retain)\b[^.!?]{0,100}\bexisting\b", prompt, re.I):
                declarations = {row["name"]: row.get("default_value", False)
                    for row in params.get("variables") or [] if isinstance(row, dict) and row.get("name")}
                inactive = {}
                for match in re.finditer(r"\breturn(?:s)?\s+(?:true|false)\s+(?:when|if)\s+([A-Za-z_]\w*)\s+(?:is|==)\s+(true|false)\b", prompt, re.I):
                    if match.group(1) in declarations:
                        inactive[match.group(1)] = match.group(2).lower() != "true"
                if declarations and set(inactive) == set(declarations):
                    if baseline is None:
                        findings.append("Preserving existing Boolean behavior requires an independent VM baseline; refresh the exact function context before proposing the edit.")
                    else:
                        if params.get('preserve_existing'):
                            observed = {tuple(case['properties'][name] for name in baseline['members']):case['expected']
                                for case in cases if all(case['properties'][name] == value for name,value in inactive.items())}
                            import itertools
                            counterexample = next(({'properties':{**dict(zip(baseline['members'],values)),**inactive},'actual':observed[values],'expected':expected=='1'}
                                for values, expected in zip(itertools.product((False,True),repeat=len(baseline['members'])),baseline['outputs'])
                                if observed[values] != (expected=='1')),None)
                        else:
                            counterexample = boolean_preservation_counterexample(params["expression"], baseline, inactive)
                        if counterexample:
                            findings.append("Boolean expression changes behavior that must be preserved when the new restriction is inactive: " +
                                json.dumps(counterexample) + ". Preserve the original VM baseline, including its bypass rules.")
        except (SyntaxError, TypeError, ValueError) as exc:
            findings.append("Invalid Python Boolean expression: " + str(exc) + ". Use exact member names with lowercase and/or/not, without Get prefixes.")
    return findings


def _observation_binding_findings(plan, prompt, host, candidates, selection):
    """A catalog entry describes an input. It cannot prove an instance exists."""
    from tech_connector.game_engine.integration.dcc_operation_service import (
        dcc_observation_candidate, registered_dcc_operation)
    from tech_connector.services.prompt.prompt_context_request_service import (
        _inspection_evidence_valid, _inspection_succeeded)
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_receipt_inputs
    receipt_inputs = dcc_receipt_inputs(host)
    observed = set()
    # Inputs, errors and unresolved names can echo the proposed identifier.
    # Only positive inspection results can substantiate a live target.
    excluded = {"params", "arguments", "request", "query", "requested_targets",
                "missing_targets", "missing", "unresolved", "error", "warnings",
                "host", "application", "operation", "description", "message"}

    def collect(data):
        if isinstance(data, str):
            observed.add(data)
        elif isinstance(data, dict):
            if any(data.get(flag) is False for flag in ("ok", "exists", "found", "read_completed")):
                return
            for key, value in data.items():
                if key not in excluded:
                    collect(value)
        elif isinstance(data, (tuple, list)):
            for value in data:
                collect(value)

    if (selection.get("application") or selection.get("host")) == host:
        collect(selection)
    for row in candidates:
        if row.get("kind") not in {"dcc_development_context", "dcc_registered_inspection",
                                   "dcc_project_context", "unreal_blueprint_context"}:
            continue
        value = row.get("value")
        if not isinstance(value, dict) or value.get("host", host) != host or value.get("ok") is False:
            continue
        port = value.get("session_port") or value.get("port")
        if port and str(port) != str(selection.get("port")):
            continue
        if row["kind"] == "dcc_registered_inspection":
            if _inspection_evidence_valid(value) and _inspection_succeeded(value):
                collect(value["result"])
        else:
            collect(value)

    from tech_connector.services.dcc_literal_request_service import inspection_anchors
    anchors = inspection_anchors(prompt, host)
    findings = []
    for call in plan.get("function_calls") or []:
        if call.get("action_type") not in {"execute_dcc","query_dcc"}:
            continue
        args = call.get("arguments") or {}
        key = args.get("operation") or ""
        op = registered_dcc_operation(host, key)
        if not op:
            continue  # Registry validation owns unknown operations.
        if args.get("host", host) != host or op.mutates_project or not dcc_observation_candidate(key):
            findings.append(f"{key}: expected a read-only observation on the requested host.")
            continue
        if key in receipt_inputs:
            findings.append(f"{key}: missing upstream writer result. Do not invent a receipt for a standalone query.")
            continue
        if key in anchors:
            params = args.get("params") or {}
            if (any(params.get(k) != v for k,v in anchors[key].items())
                    or ("limit" in anchors[key] and params.get("first_only"))):
                findings.append(f"{key}: arguments conflict with requested filter or limit {anchors[key]}.")
        for field, value in (args.get("params") or {}).items():
            if not re.search(r"(?:^|_)(?:path|name|target|object|mesh|asset|joint|bone|actor|component|node|asset_id|source_key|target_key)s?$", field):
                continue
            if value == op.optional.get(field):
                continue
            for identity in value if isinstance(value, (tuple, list)) else (value,):
                if not isinstance(identity, str) or not identity or identity in observed:
                    continue
                if not re.search(r"(?<![\w/.:\\-])" + re.escape(identity) + r"(?![\w/\\-]|\.\w)", prompt):
                    findings.append(f"{key}.{field}: unverified value for existing target. "
                                    "Use the exact observed identity, a checked result reference, "
                                    "or the registered current-selection default. Otherwise request inspection.")
                    break
    return findings


def _ground_inspection_requests(plan, prompt, host, candidates, selection):
    """Apply observation binding rules before expanding model-requested reads."""
    kept, findings = [], []
    for request in plan.get("context_requests") or []:
        if request.get("kind") == "dcc_registered_inspection":
            key = request.get("target")
            args = {"host": request.get("host") or host, "operation": key, "params": request.get("params") or {}}
            call = {"action_type": "query_dcc", "arguments": args}
            issues = _observation_binding_findings({"function_calls": [call]}, prompt, host, candidates, selection)
            if issues:
                findings.extend(issues)
                continue
        kept.append(request)
    if findings:
        plan["context_requests"] = kept
    return findings


def _graph_inspection_failed(requests, candidates):
    """Only block for a failed read of a still-required graph target."""
    targets = {req["target"] for req in requests if isinstance(req.get("target"), str) and req["target"]}
    for row in candidates:
        value = row.get("value")
        if (row.get("kind") == "unreal_blueprint_context" and row.get("source") == "live_semantic_collector"
                and isinstance(value, dict) and value.get("ok") is False
                and isinstance(value.get("requested_target"), str) and value["requested_target"] in targets):
            return True
    return False


def _ring_depth_errors(calls, default_host, prompt):
    """Check a single ring repair against explicit directional distances."""
    targets = [c.get('arguments') or {} for c in calls
               if c.get('action_type') in ('query_dcc', 'execute_dcc')]
    targets = [a for a in targets if (a.get('host') or default_host) == 'maya'
               and a.get('operation') in ('rigging.preview_ring_weights', 'rigging.apply_ring_weights')]
    if not targets or len({a['operation'] for a in targets}) != len(targets):
        return
    distances = {'in': set(), 'out': set()}
    for n, direction in re.findall(
            r'(?<![\w.+-])([0-9]{1,3})\s+(?:(?:rings?|loops?|steps?)\s+)?(inwards?|outwards?)\b',
            prompt or '', re.I):
        distances['in' if direction.lower().startswith('in') else 'out'].add(int(n))
    for target in targets:
        params = target.get('params') or {}
        inward = params.get('steps', 2)
        outward = params.get('outer_steps')
        for side, actual in [('in', inward), ('out', inward if outward is None else outward)]:
            if distances[side] and (type(actual) is not int or distances[side] != {actual}):
                yield f"{target['operation']} must match the requested {side}ward ring count {sorted(distances[side])}."


def _preview_binding_errors(calls, default_host):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    for index,call in enumerate(calls):
        if call.get('action_type') not in ('execute_dcc','query_dcc'):
            continue
        args=call.get('arguments') or {}
        host=args.get('host') or default_host
        op=registered_dcc_operation(host,args.get('operation') or '')
        contract=getattr(op,'preview',{}) or {}
        explicit = (contract.get("fingerprint_parameter") in getattr(op, "required", ())
                    and not contract.get("prepare_in_plan"))
        if not explicit and not contract.get('require_plan_binding'):
            continue
        params=args.get('params') or {}
        ref=params.get(contract.get('fingerprint_parameter','expected_context_fingerprint'))
        preview=registered_dcc_operation(host,contract['operation'])
        if not preview:
            yield f"{op.key} has an unavailable prerequisite {contract['operation']}."
            continue
        identity = contract.get("identity_parameters") or (*preview.required, *preview.optional)
        preview_action = "execute_dcc" if preview.mutates_project else "query_dcc"
        expected={**op.optional,**params}
        matched=False
        for prior in range(index-1,-1,-1):
            source=calls[prior]
            earlier=source.get('arguments') or {}
            if (earlier.get('host') or default_host)!=host:
                continue
            if ref == {'from_action':f'planned_{prior+1}','result_path':contract['result_path']}:
                actual={**preview.optional,**(earlier.get('params') or {})}
                matched = (source.get("action_type") == preview_action and earlier.get("operation") == preview.key
                           and earlier.get("session_port") == args.get("session_port")
                           and all(actual.get(k) == expected.get(k) for k in identity))
                break
            # Even a reviewable preview can temporarily mutate the scene.
            # It may supply its own revision, never cover an intervening edit.
            if source.get("action_type") == "execute_dcc":
                break
        if not matched:
            yield f"{op.key} requires a matching earlier {contract['operation']} result in the same session."
