"""Preserve edit order, remove safe duplicates and add the required inspections."""

from __future__ import annotations
import copy
import json
import math
import re
from typing import Any


def _check_compiled_edits(expected, actual):
    """Keep the compiler's ordered edit intent intact through inspection and binding."""
    from tech_connector.services.prompt.prompt_plan_verification_service import bound_temporary_inspections

    def edits(calls):
        samplers, blocker = bound_temporary_inspections(calls, require_result_checks=False)
        if blocker:
            raise ValueError("Invalid verification of compiled edit. " + blocker)
        return [call["arguments"] for index, call in enumerate(calls, 1)
                if call.get("action_type") == "execute_dcc" and index not in samplers]
    before, after = edits(expected), edits(actual)
    if len(before) != len(after):
        raise ValueError(f"Expected {len(before)} edits but the plan contains {len(after)}. Replan before execution.")
    for index, (request, candidate) in enumerate(zip(before, after), 1):
        for key in ("host", "operation"):
            if request.get(key) != candidate.get(key):
                raise ValueError(f"Edit {index} changed {key} from {request.get(key)} to {candidate.get(key)}.")
        params = request.get("params") or {}
        bound = candidate.get("params") or {}
        for key, value in params.items():
            if key not in bound or json.dumps(value, sort_keys=True) != json.dumps(bound[key], sort_keys=True):
                raise ValueError(f"Edit {index} ({request['operation']}) lost or changed requested argument {key}.")
    return len(before)


def _blueprint_compile_boundaries(calls):
    """Batch adjacent declaration edits only with a matching explicit compile.

    Normalization precedes model review and hashing. An inspector that reads the
    generated class must run after the compiler. Never defer across a query,
    different asset, session change, or a call consuming an earlier result.
    """
    declarations = {"blueprint.create_variable":"blueprint_path", "blueprint.add_custom_events":"bp_path"}
    boundaries = {}
    pending = []
    target = None
    for index, call in enumerate(calls, 1):
        args = call.get("arguments") or {}
        op = args.get("operation")
        params = args.get("params") or {}
        if (args.get("host") != "unreal" or not isinstance(params, dict)
                or call.get("action_type") != "execute_dcc"):
            pending = []
            continue
        path = params.get(declarations.get(op, "asset_path"))
        identity = (args.get("session_port"), path)
        if identity != target:
            pending = []
        target = identity
        if op in declarations:
            params.pop("defer_compile", None)
            if (isinstance(path, str) and path.startswith("/Game/")
                    and not call.get("expected_outcomes") and "from_action" not in str(params)):
                pending.append((index, params))
                continue
        elif op in {"blueprint.compile", "blueprint.compile_and_save"} and pending:
            # An explicit no-save must survive batching. Otherwise preserve the
            # normal save semantics of the declarations at the commit boundary.
            if op == "blueprint.compile" and params.get("save") is None:
                params["save"] = all(fields.get("save", True) is True for _, fields in pending)
            for prior, fields in pending:
                fields["defer_compile"] = True
                boundaries[prior] = index
        pending = []
    return boundaries


def _repair_property_readers(calls, prompt):
    """Rebind an incompatible bare property read to its writer's registered inspector.

    Only a simple, unused property observation is interchangeable. No validators,
    explicit API requests, predicates, subsequent references or writes can change.
    This runs on the proposal before preflight, review and approval.
    """
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from tech_connector.services.engine_editor_operation_service import asset_reference_mismatch
    repairs = []
    for pos, call in enumerate(calls):
        args = call.get("arguments") or {}
        key = str(args.get("operation") or "")
        params = args.get("params")
        if (call.get("action_type") != "query_dcc" or args.get("host") != "tech_connector"
                or set(call) - {"action_type","arguments","reason"}
                or set(args) != {"host","operation","params"}
                or not isinstance(params, dict) or set(params) != {"asset_id"}
                or not key.startswith("editor.") or key[7:].casefold() in prompt.casefold()):
            continue
        ref = params["asset_id"]
        if not isinstance(ref, dict) or set(ref) != {"from_action","result_path"} or ref["result_path"] != "asset_id":
            continue
        match = re.fullmatch(r"planned_([1-9][0-9]{0,5})", str(ref["from_action"]))
        if not match or int(match[1]) > pos:
            continue
        writer = calls[int(match[1])-1]
        source = writer.get("arguments") or {}
        origin = str(source.get("operation") or "")
        if (writer.get("action_type") != "execute_dcc" or source.get("host") != args["host"]
                or not origin.startswith("editor.") or not asset_reference_mismatch(origin, key)):
            continue
        reader = registered_dcc_operation(args["host"],key)
        producer = registered_dcc_operation(args["host"],origin)
        inspection = getattr(producer,"inspection",{}) or {}
        destination = inspection.get("operation")
        if (not reader or reader.mutates_project or not reader.context_read_safe
                or not (reader.invocation_contract or {}).get("direct_property_reader")
                or not destination or inspection.get("result_params") != {"asset_id":"asset_id"}
                or any(inspection.get(k) for k in ("literal_params","params","verification_overrides"))
                or asset_reference_mismatch(origin, destination)):
            continue
        inspector = registered_dcc_operation(args["host"],destination)
        if not inspector or inspector.mutates_project or not inspector.context_read_safe:
            continue
        if f"planned_{pos+1}" in json.dumps(calls[pos+1:],default=str):
            continue
        repairs.append({"call":pos+1,"from":key,"to":destination,"producer":origin})
        args["operation"] = destination
        call["reason"] = "Read properties using the producer's registered inspector."
    return repairs


def _same_creation_values(first, second):
    """Allow floating-point roundoff in repeated proposals, never across types."""
    if type(first) is not type(second):
        return False
    if isinstance(first, dict):
        return first.keys() == second.keys() and all(
            _same_creation_values(value, second[key]) for key, value in first.items())
    if isinstance(first, list):
        return len(first) == len(second) and all(
            _same_creation_values(a, b) for a, b in zip(first, second))
    if isinstance(first, float):
        return math.isclose(first, second, rel_tol=1e-15, abs_tol=0.0)
    return first == second


def _add_inspections_and_remove_safe_duplicates(plan: dict[str, Any], *, prompt: str = "") -> dict[str, Any]:
    """Bind builders to registered inspectors and remove declared-safe duplicates."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    plan = copy.deepcopy(plan)
    # Check the author's order before an inserted inspector or a coalesced
    # operation could turn an invalid reference into a different valid ID.
    from ..task_graph import dependency_findings
    authored = plan.get("function_calls") or []
    prefix = "mcp" if all(str(row.get("action_type", "")).startswith("mcp_") for row in authored) else "planned"
    earlier = set()
    for index, row in enumerate(authored, 1):
        key = f"{prefix}_{index}"
        invalid = list(dependency_findings(row, key, earlier, prefix))
        if invalid:
            return {**plan, "function_calls": [], "execution_requested": False,
                    "parameter_findings": invalid, "planning_failure": invalid[0]}
        earlier.add(key)
    if prefix == "mcp":
        return plan
    for call in plan.get("function_calls") or []:
        call.pop("argument_grounding", None)
    # Bind explicit literals through the existing host parser for a single,
    # inspected builder. Never spread one object's dimensions across a multi-
    # object workflow, infer a missing API, or overwrite conflicting model data.
    edits = [call for call in plan.get("function_calls") or [] if call.get("action_type") == "execute_dcc"]
    if prompt and len(edits) == 1:
        args = edits[0].get("arguments") or {}
        operation = registered_dcc_operation(str(args.get("host") or ""), str(args.get("operation") or ""))
        inspection = getattr(operation, "inspection", {}) if operation else {}
        if inspection.get("checks") and isinstance(args.get("params", {}), dict):
            explicit = _explicit_inspected_parameters(args["host"], args["operation"], prompt)
            params = args.setdefault("params", {})
            bound, conflicts = [], []
            for key in sorted(explicit):
                value = explicit[key]
                if value is None:
                    continue
                equivalent = params.get(key) == value
                if not equivalent and any(isinstance(binding, dict) and binding.get("parameter") == key and binding.get("normalize") == "rgba"
                        for binding in inspection.get("checks", {}).values()):
                    def rgba(item):
                        return list(item) + ([1.0] if len(item) == 3 else []) if isinstance(item, (tuple, list)) else item
                    equivalent = rgba(params.get(key)) == rgba(value)
                if key in params and params[key] is not None and not equivalent:
                    conflicts.append({"parameter": key, "requested": value, "planned": params[key]})
                elif params.get(key) is None:
                    params[key] = value
                    bound.append(key)
            if conflicts:
                return {**plan, "function_calls": [], "execution_requested": False,
                        "parameter_findings": conflicts, "planning_failure": "Planned values conflict with explicit request values. Resolve these before editing."}
            if bound:
                edits[0]["argument_grounding"] = {"source": "existing_dcc_prompt_parser", "parameters": bound}
    cleaned, calls, previous, removed, renumber = dict(plan), [], None, 0, {}
    cleaned.pop("planning_argument_completion", None)
    duplicate_proposals = 0
    for old_index, call in enumerate(plan.get("function_calls") or [], 1):
        args = call.get("arguments") or {}
        operation = registered_dcc_operation(str(args.get("host") or ""),str(args.get("operation") or ""))
        if operation and call.get("action_type") in {"execute_dcc", "query_dcc"} and isinstance(args.get("params"), dict):
            from tech_connector.services.dcc_argument_schema_service import complete_trailing_nulls
            completed = complete_trailing_nulls(args["params"], operation.input_schema,
                                                explicit_prefix=False)
            if completed:
                cleaned.setdefault("planning_argument_completion", []).append({
                    "proposal": old_index, "operation": operation.key, "trailing_nulls": completed})
        # Two reads of the same object can carry different proof obligations.
        signature = json.dumps({k:v for k,v in call.items() if k != "reason"}, sort_keys=True, default=str)
        # A repeated proposal for the same named asset is one intended
        # creation. This does not make a dispatched create safe to replay.
        identity = (getattr(operation, "invocation_contract", None) or {}).get("creation_identity")
        params = args.get("params")
        same_creation = False
        if (calls and identity and isinstance(params, dict) and "name" in identity
                and call.get("action_type") == "execute_dcc"
                and isinstance(params.get("name"), str) and params["name"].strip()):
            prior = calls[-1]
            prior_args = prior.get("arguments") or {}
            prior_params = prior_args.get("params") or {}
            # Keep references, approval metadata and proof obligations exact.
            # Only parameter values of the same proposed resource can vary by
            # a few floating point bits after a model serializes the design.
            if (isinstance(prior_params, dict)
                    and all(params.get(k) == prior_params.get(k) for k in identity)
                    and {k:v for k,v in args.items() if k != "params"} ==
                        {k:v for k,v in prior_args.items() if k != "params"}
                    and {k:v for k,v in call.items() if k not in ("reason", "arguments")} ==
                        {k:v for k,v in prior.items() if k not in ("reason", "arguments")}):
                same_creation = _same_creation_values(params, prior_params)
                if not same_creation and (getattr(operation, "inspection", {}) or {}).get("creates_target"):
                    error = f"Conflicting creation proposals for {params['name']}. Supply one consistent design."
                    return {**plan, "function_calls": [], "execution_requested": False,
                            "parameter_findings": [error], "planning_failure": error}
        if same_creation or (signature == previous and operation is not None and getattr(operation,"idempotent",False)):
            if same_creation:
                duplicate_proposals += 1
            else:
                removed += 1
            renumber[f"planned_{old_index}"] = f"planned_{len(calls)}"
            continue
        calls.append(copy.deepcopy(call))
        renumber[f"planned_{old_index}"] = f"planned_{len(calls)}"
        previous = signature
    from .revision_bindings import rebind_positions
    calls = rebind_positions(calls, renumber)
    from tech_connector.services.operation_links import prepare_generated_inputs
    calls = prepare_generated_inputs(calls, registered_dcc_operation)
    prepared, inserted, preparation_map, relocated = [], 0, {}, set()
    mutating_calls=sum(call.get('action_type')=='execute_dcc' and bool(getattr(registered_dcc_operation(
        str((call.get('arguments') or {}).get('host') or ''),str((call.get('arguments') or {}).get('operation') or '')),'mutates_project',False)) for call in calls)
    for old_index,call in enumerate(calls,1):
        if old_index in relocated:continue
        args = call.get('arguments') or {}; host = str(args.get('host') or '')
        operation = registered_dcc_operation(host,str(args.get('operation') or ''))
        contract = getattr(operation,'preview',{}) or {}
        params = args.get('params') or {}
        if contract.get('prepare_in_plan') and not params.get(contract.get('fingerprint_parameter','expected_context_fingerprint')):
            preview = registered_dcc_operation(host,contract['operation'])
            if preview is None or preview.mutates_project or not preview.context_read_safe:
                raise ValueError('Automatic preparation requires a registered safe read')
            identity_names = contract.get('identity_parameters') or list(preview.required)
            values = {**operation.optional,**params}
            available = False
            for earlier in reversed(prepared):
                previous = earlier.get('arguments') or {}
                if previous.get('host') != host:continue
                if previous.get('session_port') != args.get('session_port'):continue
                previous_op = registered_dcc_operation(host,str(previous.get('operation') or ''))
                previous_values = {**(previous_op.optional if previous_op else {}),**(previous.get('params') or {})}
                if (previous.get('operation') in [contract['operation'],*contract.get('predecessor_operations',[])]
                        and all(values.get(name)==previous_values.get(name) for name in identity_names)):
                    available = True;break
                if previous_op and previous_op.mutates_project:break
            if not available:
                preview_params = {**preview.optional,**{name:values[name] for name in [*preview.required,*preview.optional,*identity_names] if name in values and (name in preview.required or name in preview.optional or name in (preview.input_schema or {}).get("properties",{}))}}
                if all(name in preview_params for name in preview.required):
                    future=None
                    if mutating_calls==1 and not re.search(r'\bpreview\b',prompt,re.I):
                        for future_index in range(old_index+1,len(calls)+1):
                            item=calls[future_index-1];item_args=item.get('arguments') or {}
                            if (future_index not in relocated and item.get('action_type')=='query_dcc'
                                    and item_args.get('host')==host and item_args.get('operation')==contract['operation']
                                    and item_args.get('session_port')==args.get('session_port')
                                    and {**preview.optional,**(item_args.get('params') or {})}==preview_params
                                    and not any(item.get(key) for key in ('check_ids','expected_outcomes','inspection_source_calls','depends_on'))
                                    and not re.search(r'\b(?:after|post[- ]edit)\b',str(item.get('reason') or ''),re.I)
                                    and ('"planned_'+str(future_index)+'"') not in json.dumps(calls,default=str)):
                                future=(future_index,item);break
                    if future:
                        relocated.add(future[0]);prepared.append(future[1])
                        preparation_map['planned_'+str(future[0])]='planned_'+str(len(prepared))
                    else:
                        session = {'session_port':args['session_port']} if 'session_port' in args else {}
                        prepared.append({'action_type':'query_dcc','arguments':{'host':host,'operation':contract['operation'],'params':preview_params,**session},
                            'reason':'Read the exact native revision before the reviewed edit.'})
                    inserted += 1
        prepared.append(call);preparation_map['planned_'+str(old_index)]='planned_'+str(len(prepared))
    if inserted:
        calls = rebind_positions(prepared, preparation_map)
        cleaned['planning_preview_preparation']={'inserted':inserted-len(relocated),'relocated_prerequisites':len(relocated)}
    # Couple a matching registered preview to its later write. The model
    # does not choose or manufacture revision hashes, and a scene edit between
    # actions cannot silently invalidate the reviewed candidate.
    for index, call in enumerate(calls):
        args=call.get('arguments') or {}
        host = str(args.get('host') or '')
        operation = registered_dcc_operation(host, str(args.get('operation') or ''))
        preview_contract = getattr(operation, 'preview', {}) or {}
        if not preview_contract:
            continue
        if args.get('operation')=='rigging.repair_skin_from_poses':
            outcomes=call.setdefault('expected_outcomes',[])
            check={'path':'result.applied','equals':True}
            if check not in outcomes:outcomes.append(check)
        params=args.get('params') or {}
        if args.get('operation')=='rigging.repair_skin_from_poses' and prompt:
            from tech_connector.services.dcc_literal_request_service import skin_literal_parameters
            params['require_all_poses_pass']=skin_literal_parameters(prompt).get('require_all_poses_pass',True)
            args['params']=params
        if args.get('operation')=='rigging.repair_skin_from_poses' and params.get('require_all_poses_pass',True):
            check={'path':'result.verification.ok','equals':True}
            if check not in call['expected_outcomes']:call['expected_outcomes'].append(check)
        fingerprint_parameter = preview_contract.get('fingerprint_parameter', 'expected_context_fingerprint')
        if params.get(fingerprint_parameter):
            continue
        from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
        registry = dcc_operation_registry(host)
        preview_key = preview_contract['operation']
        defaults=registry[preview_key].optional
        preview_fields = set(defaults).union(registry[preview_key].required)
        preview_fields.update(set(preview_contract.get('identity_parameters') or ()).intersection(
            (registry[preview_key].input_schema or {}).get('properties', {})))
        expected={**defaults,**{k:v for k,v in params.items() if k in preview_fields}}
        for prior in range(index-1,-1,-1):
            previous=calls[prior];previous_args=previous.get('arguments') or {}
            if previous_args.get('host')!=host:continue
            if previous_args.get('session_port')!=args.get('session_port'):continue
            if previous_args.get('operation') in preview_contract.get('predecessor_operations', []):
                previous_values = {**registry[previous_args['operation']].optional, **(previous_args.get('params') or {})}
                values = {**operation.optional, **params}
                identities = preview_contract.get('identity_parameters') or []
                if identities and all(values.get(name)==previous_values.get(name) for name in identities):
                    params[fingerprint_parameter]={'from_action':'planned_'+str(prior+1),
                        'result_path':preview_contract['predecessor_result_path']}
                    args['params']=params
                    break
            if previous_args.get('operation')==preview_key and {**defaults,**(previous_args.get('params') or {})}==expected:
                params[fingerprint_parameter]={'from_action':'planned_'+str(prior+1),'result_path':preview_contract.get('result_path','result.context_fingerprint')}
                args['params']=params
                break
            descriptor=registered_dcc_operation(host,str(previous_args.get('operation') or ''))
            if descriptor and descriptor.mutates_project:break
    repaired_reads = (_repair_property_readers(calls, prompt or "") if any(
        (c.get("arguments") or {}).get("host") == "tech_connector" for c in edits) else [])
    calls, added_inspections = _attach_registered_inspections(calls, prompt)
    return _record_call_changes(plan, cleaned, calls, removed, added_inspections, duplicate_proposals, repaired_reads)


def registered_outcome_checks(inspection, values):
    """Use the same binding for proposed checks and independent receipt reconciliation."""
    checks = []
    for result_path, binding in inspection.get("checks",{}).items():
        parameter = binding if isinstance(binding,str) else binding["parameter"]
        expected = _resolve_inspected_argument(values, parameter, binding, inspection)
        if (isinstance(binding, dict) and binding.get("record_fields") is True
                and isinstance(expected, (list, tuple)) and expected):
            # Compare numbers at host precision, but labels, references and row
            # order exactly. Also bind the reader's count to catch extra rows.
            fields = {}
            for index, row in enumerate(expected):
                if not isinstance(row, dict) or not row or any(
                        not isinstance(key, str) or not key.isidentifier() for key in row):
                    raise ValueError("Readback records require named fields.")
                for key, value in row.items():
                    fields[f"{result_path}.{index}.{key}"] = value
            checks.extend(registered_outcome_checks(
                {"checks": {key: key for key in fields}}, fields))
            continue
        if expected is not None:
            path = "result."+result_path
            def numeric(value):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return True
                return isinstance(value, (list, tuple)) and all(numeric(child) for child in value)
            approximate = numeric(expected) or isinstance(binding, dict) and binding.get("normalize") or (
                isinstance(expected, dict) and "from_action" in expected)
            if isinstance(binding,dict) and binding.get("exact") is True:
                approximate = False
            condition = {"approx": expected, "tolerance": 1e-5} if approximate else {"equals": expected}
            checks.append({"path":path, **condition,
                           **({"normalize_expected":binding["normalize"]} if isinstance(binding,dict) and binding.get("normalize") else {}),
                           "name":"Verify "+parameter+" from independent host readback"})
    for result_path, condition in inspection.get("assertions", {}).items():
        if isinstance(condition, dict) and (set(condition) <= {"equals", "approx", "tolerance", "truthy", "exists"}
                                           or set(condition) == {"measure"}):
            path = "result." + result_path
            checks.append({"path": path, **condition, "name": "Verify " + result_path + " from independent host readback"})
    if inspection.get("boolean_cases_from"):
        from ..execution_contracts import inspection_inputs

        inputs = inspection_inputs(inspection, values)
        if inputs is None:
            return []
        for index, case in enumerate(inputs["cases"]):
            for field, expected in (("actual", case["expected"]), ("properties", case["properties"])):
                checks.append({"path": f"result.cases.{index}.{field}", "equals": expected,
                               "name": f"Verify Boolean case {index+1} {field}"})
    return checks


def _attach_registered_inspections(calls, prompt, *, read_only_additions=False):
    """Compile registry assertions once for model plans and direct routed requests."""
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    from .revision_bindings import rebind_positions
    added_inspections = 0
    has_row_inspections = False
    original_inspection_calls = list(calls)
    # Registered property-bag inspections can target a resolved derived
    # object. Use earlier writes only for expected values, never as proof.
    property_sources = {}
    compile_boundaries = _blueprint_compile_boundaries(copy.deepcopy(original_inspection_calls) if read_only_additions else original_inspection_calls)
    for index, call in enumerate(original_inspection_calls):
        args = call.get("arguments") or {}
        operation = registered_dcc_operation(str(args.get("host") or ""),str(args.get("operation") or ""))
        inspection = getattr(operation,"inspection",{}) if operation else {}
        if (getattr(operation, "invocation_contract", {}) or {}).get("row_inspection"):
            has_row_inspections = True
        if call.get("action_type") != "execute_dcc" or not inspection:
            continue
        values = {**dict(operation.optional), **dict(args.get("params") or {})}
        if property_mapping := inspection.get("property_mapping"):
            properties = values.get(property_mapping) or {}
            if not isinstance(properties, dict):
                continue
            identity = (args["host"], args.get("session_port"))
            parent = values.get(inspection.get("inherit_properties_from"))
            if isinstance(parent, dict) and set(parent) == {"from_action", "result_path"}:
                inherited = property_sources.get((*identity, str(parent["from_action"]), str(parent["result_path"])), {})
                properties = {**inherited, **properties}
            prefix = inspection.get("property_result", "")
            fields = {name:value for name,value in properties.items() if isinstance(name, str) and name.isidentifier()}
            if not fields and not inspection.get("allow_empty_properties"):
                continue
            if len(inspection.get("result_params", {})) == 1:
                field = next(iter(inspection["result_params"].values()))
                property_sources[(*identity, f"planned_{index+1}", field)] = fields
            dynamic = {(prefix + "." if prefix else "") + name:property_mapping + "." + name for name in fields}
            inspection = {**inspection, "checks":{**inspection.get("checks", {}), **dynamic}}
            values.update({property_mapping + "." + name:value for name,value in fields.items()})
        for override in inspection.get('verification_overrides', []):
            if not re.search(override.get('request_pattern') or r'(?!)', prompt):
                continue
            def parameter_at(path):
                current = values
                for part in path.split('.'):
                    if not isinstance(current, dict):
                        return None
                    current = next((v for k,v in current.items() if str(k).casefold()==part.casefold()), None)
                return current
            alternatives = override.get('when_any_parameter_equals') or {}
            if alternatives and not any(str(parameter_at(path)).casefold() in {str(v).casefold() for v in expected}
                    for path,expected in alternatives.items()):
                continue
            verifier = registered_dcc_operation(str(args.get('host') or ''),str(override.get('operation') or ''))
            if verifier is None or verifier.mutates_project or not getattr(verifier, 'context_read_safe', False):
                raise ValueError('A request-specific verification override must be a registered safe read')
            inspection = override
            break
        from ..execution_contracts import inspection_inputs
        params = inspection_inputs(inspection, values)
        if params is None or any(values.get(key) is None for key in inspection.get("required_checks", ())):
            continue
        for parameter,result_path in (inspection.get('result_params') or {}).items():
            params[parameter]={'from_action':'planned_'+str(index+1),'result_path':result_path}
        target_args = {"host":args["host"],"operation":inspection["operation"],"params":params}
        inspector=registered_dcc_operation(str(args['host']),inspection['operation'])
        if inspector is None:raise ValueError('An automatic inspector must be a registered host operation')
        if read_only_additions and inspector.mutates_project:
            continue
        if "session_port" in args:
            target_args["session_port"] = args["session_port"]
        inspection_action='execute_dcc' if inspector.mutates_project else 'query_dcc'
        boundary = compile_boundaries.get(index+1,index+1)
        candidates_after = original_inspection_calls[boundary:boundary+1] if inspection.get('per_stage') else calls[index+1:]
        query = next((item for item in candidates_after if item.get("action_type") == inspection_action and item.get("arguments") == target_args),None)
        if query is None and inspection.get('reuse_explicit_visibility_ray'):
            # An immediate post-edit Visibility ray with recorded endpoints is
            # stronger verification than a second automatic bounds-center ray.
            following = original_inspection_calls[index+1:index+2]
            for item in following:
                candidate = item.get("arguments") or {}
                supplied = candidate.get("params") or {}
                if (item.get("action_type") == "query_dcc"
                        and candidate.get("host") == target_args["host"]
                        and candidate.get("operation") == target_args["operation"]
                        and supplied == {**params, "trace_channel": "ECC_VISIBILITY",
                                         "start": supplied.get("start"), "end": supplied.get("end")}
                        and supplied.get("start") and supplied.get("end")):
                    query = item
        if query is None:
            query = {"action_type":inspection_action,"arguments":target_args,"reason":"Independently inspect the built content and verify its requested properties."}
            if inspection.get('per_stage'):
                query['_inspection_after_call'] = boundary
            calls.append(query)
            added_inspections += 1
        if (getattr(operation, "idempotent", False) and not read_only_additions
                and not inspector.mutates_project and not inspection.get("result_params")
                and not inspection.get("literal_params") and inspection == operation.inspection):
            if index+1 not in query.setdefault("inspection_source_calls",[]):
                query["inspection_source_calls"].append(index+1)
        elif "inspection_source_calls" in query:
            # Inspection is valid for a create-once builder too. It must not
            # accidentally authorize replaying that non-idempotent creation.
            query["inspection_source_calls"] = [item for item in query["inspection_source_calls"] if item != index+1]
            if not query["inspection_source_calls"]:
                query.pop("inspection_source_calls")
        # Several predicates can legitimately observe one property. Never
        # overwrite an explicit comparison (including a result reference)
        # with a registry default keyed only by property path.
        checks = list(query.get("expected_outcomes") or [])
        checks.extend(registered_outcome_checks(inspection, values))
        query["expected_outcomes"] = list({
            json.dumps(check, sort_keys=True, default=str):check for check in checks
        }.values())
    if any('_inspection_after_call' in call for call in calls):
        placed, renumber = [], {}
        for index,call in enumerate(calls,1):
            if '_inspection_after_call' in call:continue
            placed.append(call);renumber['planned_'+str(index)]='planned_'+str(len(placed))
            for child_index,child in enumerate(calls,1):
                if child.get('_inspection_after_call')==index:
                    placed.append(child);renumber['planned_'+str(child_index)]='planned_'+str(len(placed))
        for call in placed:call.pop('_inspection_after_call',None)
        calls = rebind_positions(placed, renumber)
    # Bind after the final ordering, including receipt indices after renumbering.
    if has_row_inspections and not read_only_additions:
        from .row_inspection_bindings import bind_row_inspections
        bind_row_inspections(calls)
    return calls, added_inspections


def _record_call_changes(plan, cleaned, calls, removed, added_inspections, duplicate_proposals, repaired_reads):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation
    cleaned["function_calls"] = calls
    requests = [request for request in plan.get("context_requests") or [] if not (
        request.get("kind") == "dcc_native_api_schema" and registered_dcc_operation(
            str(request.get("host") or plan.get("host") or ""),str(request.get("target") or "")) is not None)]
    if "context_requests" in plan:
        cleaned["context_requests"] = requests
    if removed or added_inspections or duplicate_proposals or repaired_reads:
        cleaned["planning_normalization"] = {"removed_adjacent_idempotent_duplicates":removed,"added_registered_inspections":added_inspections}
        if repaired_reads:
            cleaned["planning_normalization"]["rebound_property_reads"] = repaired_reads
        if duplicate_proposals:
            cleaned["planning_normalization"]["coalesced_identical_creation_proposals"] = duplicate_proposals
    return cleaned


def _explicit_inspected_parameters(host, key, prompt):
    """One literal binding policy for decoding, conflict checks and readbacks."""
    from tech_connector.game_engine.integration.dcc_operation_service import (
        build_dcc_operation_params, registered_dcc_operation,
    )
    operation = registered_dcc_operation(host, key)
    inspection = getattr(operation, "inspection", {}) if operation else {}
    literal_fields = (getattr(operation, 'invocation_contract', {}) or {}).get('literal_number_lists') or {}
    if not inspection.get("checks") and not literal_fields:
        return {}
    explicit = build_dcc_operation_params(host, key, prompt)
    material = explicit.get("material_name")
    if material and (str(material).lower() in {"in", "to", "with", "for", "on", "and", "a", "an", "the"}
            or str(material).lower() in {'style','assignment','color','colour','slots','controls'} and not re.search(r'\bmaterial\s+(?:named|called)\s+',prompt,re.I)
            or not re.search(r"\bmaterial\s+(?:(?:named|called)\s+)?[\"'`]?" + re.escape(str(material)) + r"\b", prompt, re.I)):
        explicit.pop("material_name", None)
    eligible = {binding if isinstance(binding, str) else binding["parameter"] for binding in inspection.get("checks", {}).values()}
    eligible.update(literal_fields)
    eligible.update(inspection.get("params", {}).values())
    if re.search(r"\b(?:named|called)\s+", prompt, re.I):
        eligible.add("name")
    return {name: value for name, value in explicit.items() if name in eligible and value is not None}


def _resolve_inspected_argument(values, parameter, binding, inspection=None):
    """Resolve only defaults explicitly declared by the operation's readback."""
    defaults = (inspection or {}).get("parameter_defaults") or {}
    if isinstance(binding, dict) and binding.get("asset_projection"):
        value = values.get(parameter, defaults.get(parameter))
        if value is None:
            return None
        from tech_connector.game_engine.assets.saved_edit_readback import projected_factory_value
        return projected_factory_value(binding["asset_projection"], value, values)
    if parameter not in values and parameter in defaults:
        return defaults[parameter]
    value = values.get(parameter)
    if isinstance(binding, dict) and binding.get("enum_entries") and isinstance(value, list):
        return [entry if isinstance(entry, dict) else {"name": entry, "value": index, "description": ""}
                for index, entry in enumerate(value)]
    if isinstance(binding, dict) and binding.get("asset_name") and isinstance(value, str):
        from tech_connector.game_engine.assets.asset_operations_service import _safe_asset_name
        return _safe_asset_name(value)
    if isinstance(binding, dict) and binding.get("default_from") and value in (None, ""):
        return values.get(binding["default_from"])
    return value
