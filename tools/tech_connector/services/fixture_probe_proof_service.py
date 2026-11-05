"""Execute model-selected fixture probes without free-form test-source generation."""
from __future__ import annotations
import ast
import os
import copy
import builtins
import hashlib
import json
import re
import textwrap
from dataclasses import replace
from typing import Any
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.batch_body_proof_service import build_body_batch_stage


def validate_fixture_expression(expression: str, *, allow_callables: bool = False) -> bool:
    """Accept literal fixtures and bounded standard iterator constructors only.

    :param expression: Model-authored Python fixture expression, never arbitrary code.
    :return: Whether the expression is safe to embed in an isolated proof.
    """
    if not isinstance(expression,str) or len(expression)>6000:return False
    try:root=ast.parse(expression.strip(),mode='eval').body
    except SyntaxError:return False
    def valid_literal(node):
        try: ast.literal_eval(node); return True
        except (ValueError,TypeError): return False
    def valid(node):
        try:ast.literal_eval(node);return True
        except (ValueError,TypeError):pass
        if isinstance(node,(ast.List,ast.Tuple,ast.Set)):return all(valid(child) for child in node.elts)
        if isinstance(node,ast.Dict):return all(key is not None and valid(key) and valid(value) for key,value in zip(node.keys,node.values))
        if isinstance(node,ast.Lambda):
            if not allow_callables: return False
            args=node.args
            names=[a.arg for a in args.args]
            if len(names)!=1 or args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults:
                return False
            if isinstance(node.body,ast.Name) and node.body.id==names[0] or valid_literal(node.body): return True
            if isinstance(node.body,ast.BinOp) and isinstance(node.body.op,(ast.Add,ast.Sub,ast.Mult,ast.Div,ast.FloorDiv,ast.Mod)):
                for variable,literal in ((node.body.left,node.body.right),(node.body.right,node.body.left)):
                    if not isinstance(variable,ast.Name) or variable.id!=names[0]: continue
                    try: value=ast.literal_eval(literal)
                    except (ValueError,TypeError): continue
                    if type(value) in {int,float} and abs(value)<=100: return True
            return False
        if not isinstance(node,ast.Call) or not isinstance(node.func,ast.Name) or node.keywords:return False
        if node.func.id=='throws':
            if not allow_callables: return False
            try: values=[ast.literal_eval(arg) for arg in node.args]
            except (ValueError,TypeError): return False
            kind=getattr(builtins,values[0],None) if values and isinstance(values[0],str) else None
            return len(values) in {1,2} and isinstance(kind,type) and issubclass(kind,BaseException) and all(isinstance(v,str) for v in values)

        if node.func.id in {'iter','single_pass'}:return len(node.args)==1 and valid(node.args[0])
        if node.func.id=='range':
            try:values=[ast.literal_eval(arg) for arg in node.args]
            except (ValueError,TypeError):return False
            return 1<=len(values)<=3 and all(type(value) is int and abs(value)<=1000 for value in values) and not (len(values)==3 and values[2]==0)
        return False
    return valid(root)


def build_fixture_probe_stage(stage: ProjectEditPromptStage, files: list[tuple[str,str,str]],
                              project_root: str, request: str, reference: str,
                              verified_examples: dict[str,list[dict[str,str]]] | None = None) -> ProjectEditPromptStage | None:
    """Ask for named input probes and observable properties for every original clause.

    :param stage: Existing proof stage retaining exact behavior rows.
    :param files: Public interfaces; candidate implementations remain hidden.
    :param project_root: Verified source root.
    :param request: Unmodified original request.
    :param reference: Independently authored executable reference.
    :return: Typed probe stage or None for unsupported interfaces.
    """
    batch=build_body_batch_stage(stage,files,project_root,request,reference)
    if batch is None:return None
    payload=json.loads(batch.user_prompt);specifications={};properties={}
    if os.environ.get('TECH_CONNECTOR_FIXTURE_REFERENCE_INPUT_CONTEXT')=='1':
        from tech_connector.services.fixture_reference_context_service import independent_input_context
        payload['independent_reference_input_context']=independent_input_context(reference)
        payload['reference_context_authority']='Independent reference only, not candidate code. Consult its input admission and state transitions when choosing coherent success fixtures. Original requirements remain authoritative. Do not copy implementations or compute expected outputs; select only inputs and authorized observations.'
    for entry in payload['tests']:
        name=entry['test_name'];spec=dict(batch.metadata['batch_body_proofs'][name])
        parsed=ast.parse('def '+entry['target_signature']+':\n    pass\n').body[0]
        from tech_connector.services.fixture_protocol_capability_service import needs_callable_fixture_body
        callable_fixtures=needs_callable_fixture_body(parsed,request)
        if callable_fixtures and os.environ.get('TECH_CONNECTOR_CALLABLE_FIXTURE_PROBES')!='1':
            print('      Callable input fixtures require ordinary test bodies; literal-only probes are not applicable.')
            return None
        if callable_fixtures:
            spec['callable_fixtures']=True
            spec['callback_parameters']=[]
            for arg in [*parsed.args.posonlyargs,*parsed.args.args,*parsed.args.kwonlyargs]:
                single=copy.deepcopy(parsed)
                single.args=ast.arguments(posonlyargs=[],args=[arg],kwonlyargs=[],kw_defaults=[],defaults=[],vararg=None,kwarg=None)
                if needs_callable_fixture_body(single,request): spec['callback_parameters'].append(arg.arg)
            entry['callable_fixture_protocol']='For callback-valued arguments only, use lambda value: value, lambda value: LITERAL, one bounded arithmetic operation such as lambda value: value + 1, or throws("ValueError", "message"). Put them in literal lists/tuples or iter([...]). throws creates a callback, it does not throw during setup. Never use lambda raise, function declarations, nested arithmetic, external names or expected-result calculations. Each probe gets fresh independent callback objects.'
        args=parsed.args
        if args.vararg or args.kwarg:return None
        parameters=[arg.arg for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs]]
        spec['argument_annotations']={arg.arg:ast.unparse(arg.annotation) for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs] if arg.annotation is not None}
        clauses=' '.join(str(row['text'] or '') for row in entry['requirements'])
        exceptions=[name for name in dict.fromkeys(re.findall(r'\b[A-Za-z_]\w*(?:Error|Exception)\b',clauses))
                    if isinstance(getattr(builtins,name,None),type) and issubclass(getattr(builtins,name),Exception)]
        if re.search(r"\b(?:never|not|don['ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¾Ãƒâ€šÃ‚Â¢]?t|dont|without)\s+(?:raise|throw)\b",clauses,re.I):exceptions=[]
        from tech_connector.services.proof_clause_intent_service import required_rejection_exceptions,clause_proof_focus
        required=required_rejection_exceptions(clauses)
        if callable_fixtures:
            context_rows=[row for row in stage.metadata.get('behavior_rows') or [] if row.get('test_name')==name]
            consequence=' '.join(str(row.get('condition_consequence_context') or '') for row in context_rows)
            inherited=[kind for row in context_rows for kind in row.get('propagated_exception_types') or []]
            entry['condition_consequence_context']=consequence
            for kind in inherited:
                if kind not in exceptions: exceptions.append(kind)
            if inherited: required=list(dict.fromkeys([*required,*inherited]))
            if re.search(r'\b(?:do not|never|must not)\s+catch\b',clauses,re.I):
                for kind in ('KeyboardInterrupt','SystemExit','GeneratorExit','BaseException'):
                    if re.search(r'\b'+kind+r'\b',clauses) and kind not in exceptions: exceptions.append(kind)
                required=[kind for kind in exceptions if kind in {'KeyboardInterrupt','SystemExit','GeneratorExit'}] or ['BaseException']
            spec['compare_callback_order']=bool(re.search(r'\b(?:order|once|before|without calling|never invoke)\b',request,re.I))
            spec['compare_exception_message']=bool(re.search(r'\bmessage\b',clauses+' '+consequence,re.I))
            spec['compare_exception_cause']=bool(re.search(r'\bcause\b',clauses+' '+consequence,re.I))
        int_args=[arg for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs] if isinstance(arg.annotation,ast.Name) and arg.annotation.id=='int']
        from tech_connector.services.empty_input_validation_service import empty_input_validation_contract
        empty_contract=empty_input_validation_contract(clauses,parameters,request)
        empty_validation=bool(re.search(r'\b(?:validat\w*|check)\b',clauses,re.I) and re.search(r'\b(?:empty|no\s+(?:hits|items|entries|rows))\b',clauses,re.I)
            and any(re.search(r'\b'+re.escape(arg.arg)+r'\b',clauses) for arg in int_args)) or bool(empty_contract['scalars'])
        propagation=bool(re.search(r"\b(?:must not|do not|never|don['ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¾Ãƒâ€šÃ‚Â¢]?t|dont)\b[^.;]*\b(?:hide|swallow|suppress)\b[^.;]*\b(?:cycles?|errors?|exceptions?)\b|\bpropagat\w*\b[^.;]*\b(?:errors?|exceptions?)\b",clauses,re.I))
        if not required and ((propagation and entry.get('collaborator_bindings')) or empty_validation):
            inherited=[]
            for sentence in re.split(r'(?<=[.!?;])\s+',request):
                for kind in required_rejection_exceptions(sentence):
                    if kind not in inherited:inherited.append(kind)
            if len(inherited)==1:
                required=inherited
                exceptions=list(dict.fromkeys([*exceptions,*inherited]))
                entry['inherited_rejection_contract']=('The original request names '+inherited[0]+' for invalid inputs. Validate the named scalar even when the collection is empty.' if empty_validation else 'The original request names '+inherited[0]+' for the imported helper. Exercise that failure through this caller; it must propagate, even when filtering excludes the affected item.')
        state_exceptions=[]
        if not exceptions:
            from tech_connector.services.default_state_fixture_service import inherited_default_exceptions
            state_exceptions=inherited_default_exceptions(clauses,request,reference,str(spec.get('owner') or ''))
            if state_exceptions:
                exceptions=list(state_exceptions)
                entry['inherited_rejection_contract']='This clause defines missing/default state. That state may reach an explicitly requested owner rejection: '+', '.join(state_exceptions)+'. Choose fixture arguments from the full original owner contract and state the appropriate named exception only when the independent reference verifies it. Do not invent invalid types or exception precedence.'
        if empty_contract['scalars']:
            entry['empty_validation_scalars']=empty_contract['scalars']
            entry['empty_validation_parameters']=empty_contract['containers']
            entry['inherited_scalar_rejection_clauses']=empty_contract['rejection_clauses']
            entry['empty_validation_rule']='Keep every named container empty and violate only the named scalar rejection condition from the original clauses. This scalar must be validated before any iteration; an empty valid-input probe alone does not prove this requirement.'
        entry['fixture_guidance']=clause_proof_focus(clauses)
        if 'cycle' in clauses.casefold():
            entry['fixture_guidance']+=' A rejected cycle fixture needs a reachable closed dependency path (a back edge or self edge); forward chains and shared dependencies are not cycles. An accepted unreachable cycle must stay outside the selected roots.'
        bound_ids={str(row.get('requirement_id') or '') for row in stage.metadata.get('behavior_rows') or [] if row.get('test_name')==name}
        none_rules=entry.get('explicit_rejection_parameters') or []
        spec['fixture_rule'] = 'reachable_missing_entry' if 'missing' in clauses.casefold() and 'leaf' in clauses.casefold() else ''
        if spec['fixture_rule']:
            entry['fixture_precondition']='Include a reachable node whose graph mapping entry is deliberately absent. Use concrete mapping and roots fixtures for this clause.'
        excludes_bool=bool(re.search(r"\bexcluding\s+bool\b|\bbool\b[^.;]*\bdoesn['Ã¢â‚¬â„¢]?t\s+count\b",clauses,re.I))
        if empty_validation and re.search(r"\bexcluding\s+bool\b|\bbool\b[^.;]*\bdoesn['â€™]?t\s+count\b",request,re.I):excludes_bool=True
        integer_parameters=[arg.arg for arg in int_args]
        def container_annotation(annotation):
            if isinstance(annotation,ast.Subscript):annotation=annotation.value
            name=annotation.id if isinstance(annotation,ast.Name) else annotation.attr if isinstance(annotation,ast.Attribute) else ''
            return name.casefold() in {'dict','list','tuple','set','mapping','iterable','sequence','iterator'}
        spec['empty_validation_parameters']=[arg.arg for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs] if container_annotation(arg.annotation)] if empty_validation else []
        spec['empty_validation_parameters']=list(dict.fromkeys([*spec['empty_validation_parameters'],*empty_contract['containers']]))
        spec['require_empty_rejection']=bool(empty_contract['scalars'] and spec['empty_validation_parameters'] and required)
        spec['empty_validation_scalars']=empty_contract['scalars']
        spec['inherited_scalar_rejection_clauses']=empty_contract['rejection_clauses']
        spec['bool_rejection_parameters']=integer_parameters if excludes_bool else []
        spec['nonnegative_bool_fixture']=excludes_bool and 'nonnegative' in request.casefold()
        if callable_fixtures and (spec['bool_rejection_parameters'] or none_rules or entry.get('collaborator_bindings')): return None
        if spec['bool_rejection_parameters']:
            entry['bool_rejection_parameters']=integer_parameters
            entry['empty_validation_parameters']=spec['empty_validation_parameters']
            entry['bool_fixture_rule']='For EACH listed integer parameter include an isolated rejection probe with True or False for that parameter only. Keep other integer arguments valid, non-bool integers. Negative-value probes do not prove bool rejection. For an empty-collection validation clause, keep every empty_validation_parameter an empty container in these probes.'
        spec.update(parameters=parameters,positional_only=[arg.arg for arg in args.posonlyargs],exceptions=exceptions,required_rejections=required,
                    collaborator_bindings=entry.get('collaborator_bindings') or [],none_rules=none_rules,bound_ids=sorted(bound_ids))
        argument_properties={parameter:{'type':'string','minLength':1} for parameter in parameters}
        pure_callback_failure = bool(callable_fixtures and required and (
            inherited or re.match(r'^\s*(?:(?:stop|abort)\s+and\s+)?(?:raise|throw)\s+',clauses,re.I)
            or re.search(r'\b(?:do not|never|must not)\s+catch\b',clauses,re.I)))
        if pure_callback_failure and len(spec.get('callback_parameters') or [])==1:
            parameter=spec['callback_parameters'][0]
            # This provider rejects regex grammars here; AST validation and
            # reference preflight enforce the fixture after JSON decoding.
            entry['callback_error_fixture_rule']='This is an exception-condition clause. Put throws("'+required[0]+'", "fixture error") in the callback-valued argument and set raises="'+required[0]+'". Successful callbacks cannot exercise this condition. The input exception is a fixture; the expected exception type comes from the original clause.'
        for rule in none_rules:
            if rule.get('parameter') in argument_properties and rule.get('clause_id') not in bound_ids:
                argument_properties[rule['parameter']]['not']={'enum':['None']}

        if spec['fixture_rule'] and len(parameters)>=2:
            argument_properties[parameters[0]]['pattern']=r'^\{.*\}$'
            argument_properties[parameters[1]]['pattern']=r'^\[.*\]$'
        known_examples=(verified_examples or {}).get(spec['module']+'.'+spec['owner'],[])[:3]
        spec['known_valid_arguments']=known_examples
        for rule in none_rules:
            parameter=rule.get('parameter')
            if (not required or rule.get('clause_id') in bound_ids or parameter not in argument_properties
                    or re.search(r'\b'+re.escape(parameter)+r'\b',clauses,re.I)
                    or not any(other!=parameter and re.search(r'\b'+re.escape(other)+r'\b',clauses,re.I) for other in parameters)):
                continue
            choices=[]
            for example in known_examples:
                value=example.get(parameter)
                if not validate_fixture_expression(value):continue
                try:is_none=ast.literal_eval(value) is None
                except (ValueError,TypeError):continue
                if not is_none and value not in choices:choices.append(value)
            if choices:
                argument_properties[parameter]={'type':'string','enum':choices}
                entry.setdefault('retained_valid_parameter_inputs',{})[parameter]=choices
        specifications[name]=spec
        property_names={'type':'array','items':{'type':'string','enum':parameters},'uniqueItems':True}
        from tech_connector.services.fixture_observation_policy_service import fixture_observation_policy
        policy=fixture_observation_policy(clauses,spec['collaborator_bindings'])
        if policy['observe_helper'] and len(spec['collaborator_bindings']) != 1:
            # Compact bool-only observations cannot select among collaborators.
            # Use ordinary model-authored tests instead of emitting an invalid proof.
            return None
        spec['observation_policy']=policy
        entry['authorized_observations']=policy
        from tech_connector.services.fixture_protocol_selection_service import select_fixture_transport
        reuse_transport,_ = select_fixture_transport(request,[parameters],json_requested=os.environ.get('TECH_CONNECTOR_JSON_LITERAL_PROBES')=='1',typed_requested=os.environ.get('TECH_CONNECTOR_TYPED_JSON_FIXTURES')=='1')
        if (os.environ.get('TECH_CONNECTOR_REUSE_DECLARATION_FIXTURES')=='1' and known_examples and not required
                and not any(policy.values()) and not spec.get('bool_rejection_parameters')
                and reuse_transport=='python_literals'):
            from tech_connector.services.validated_fixture_reuse_service import declaration_argument_choices
            choices=declaration_argument_choices([str(row['text']) for row in entry['requirements']],parameters,known_examples)
            if choices:
                spec['reference_validated_argument_choices']=choices
                entry['declaration_input_reuse']='This is declaration-only valid-input coverage. Select one COMPLETE existing reference-validated argument set below. Do not mix fields or invent another setup. Other behavioral and boundary tests retain their own fixture protocols.'

        if os.environ.get('TECH_CONNECTOR_NONVACUOUS_COPY_PROBES')=='1' and policy['fresh_from'] and re.search(r'\bcopy\b',clauses,re.I):
            empty_parameters=[name for name in parameters if re.search(r'\bempty\s+`?'+re.escape(name)+r'`?\b|\b`?'+re.escape(name)+r'`?\s+(?:is|are)\s+empty\b',clauses,re.I)]
            sources=[arg.arg for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs] if arg.arg not in empty_parameters and container_annotation(arg.annotation)]
            if empty_parameters and len(sources)==1:
                spec['nonvacuous_copy_probe']={'source_parameter':sources[0],'empty_parameters':empty_parameters}
                entry['nonvacuous_copy_setup']='At least one success probe must keep '+', '.join(empty_parameters)+' empty but initialize '+sources[0]+' with original-contract-valid nonempty contents. This distinguishes copying existing state from returning an unrelated empty container. Choose the contents yourself; no expected result is supplied.'

        if (os.environ.get('TECH_CONNECTOR_REFERENCE_DEFAULT_OUTCOMES')=='1' and state_exceptions and not required
                and not policy['fresh_from'] and not policy['same_as'] and not policy['observe_helper']):
            spec['reference_outcome_exceptions']=list(state_exceptions)
            entry['inherited_rejection_contract'] += ' Set raises=reference: the framework determines return versus an explicitly authorized exception from the independent reference on these exact inputs. Do not guess an outcome or expected value; preserve the bound missing/default setup condition.'
        probe={'type':'object','properties':{
            'arguments':{'type':'object','properties':argument_properties,
                'required':parameters,'additionalProperties':False},
            'raises':{'type':'string','enum':['reference'] if spec.get('reference_outcome_exceptions') else required if pure_callback_failure else ['',*exceptions]},
            'unchanged':property_names,
            'fresh_from':property_names if policy['fresh_from'] else {**property_names,'maxItems':0},
            'same_as':property_names if policy['same_as'] else {**property_names,'maxItems':0},
            'observe_helper':{'type':'boolean','enum':[policy['observe_helper']]}},
            'required':['arguments','raises','unchanged','fresh_from','same_as','observe_helper'],'additionalProperties':False}
        if spec.get('reference_validated_argument_choices'):
            probe['properties']['arguments']['enum']=spec['reference_validated_argument_choices']
        properties[name]={'type':'array','items':probe,'minItems':max(1,len(spec['bool_rejection_parameters'])),'maxItems':12}
        if required:
            properties[name]['contains']={'type':'object','properties':{'raises':{'enum':required}},'required':['raises']}
            if (os.environ.get('TECH_CONNECTOR_ORDERED_REJECTION_PROBES')=='1'
                    and os.environ.get('TECH_CONNECTOR_JSON_LITERAL_PROBES')!='1' and len(required)<=12):
                from tech_connector.services.fixture_rejection_groups_service import rejection_group_schema
                properties[name]=rejection_group_schema(probe,required)
                spec['grouped_rejection_probes']=required
                entry['required_probe_groups']=required
                entry['probe_encoding']='Group required exceptions in required_rejections; each value is a variable-length list. Use additional_probes=[] unless this SAME bound clause explicitly requires accepted-input coverage. Never invent extra success probes for a rejection-only clause. Multiple conditions with the same exception need separate rows within that exception group.'


        entry['required_input_states']=[]
        if required:
            from tech_connector.services.fixture_condition_guidance_service import rejection_fixture_conditions
            conditions,minimum_probes=rejection_fixture_conditions(clauses,parameters)
            entry['required_input_states'].extend(conditions)
            if spec.get('grouped_rejection_probes') and len(required)==1:
                grouped=properties[name]['properties']
                failure_group=grouped['required_rejections']['properties'][required[0]]
                minimum_probes=min(12,minimum_probes)
                failure_group['minItems']=max(failure_group['minItems'],minimum_probes)
                failure_group['maxItems']=max(failure_group['maxItems'],minimum_probes)
                grouped['additional_probes']['maxItems']=min(grouped['additional_probes']['maxItems'],12-failure_group['maxItems'])

        if callable_fixtures and re.search(r'noncallable|non-callable|not callable',clauses,re.I):
            entry['required_input_states'].append('A callable that throws is STILL callable and does not test noncallable validation. Include a literal noncallable entry in an otherwise valid callback collection; keep a valid earlier callback to observe that validation happens before invocation. Also cover any separately requested invalid container condition.')
        if re.search(r'\b(?:duplicate|existing|already exists?|already present)\b',clauses,re.I) and required:
            entry['required_input_states'].append('Prepopulate the relevant input container with the SAME key/name passed to the callable. An empty container cannot exercise duplicate rejection. Keep all other arguments valid.')
        for rule in none_rules:
            if rule.get('clause_id') not in bound_ids:
                entry['required_input_states'].append('For this clause '+str(rule.get('parameter'))+' MUST be non-None: None is a different rejection condition owned by '+str(rule.get('clause_id'))+'. Use an otherwise valid value, including when this test rejects a different argument.')
        entry['required_rejection_exceptions']=required
        from tech_connector.services.input_contract_composition_service import input_contract_composition_guidance
        composition=input_contract_composition_guidance([request])
        if composition:entry['required_input_states'].append(composition)
        starts=[name for name in parameters if name in ('start','start_frame','start_time','start_index')]
        ends=[name for name in parameters if name in ('end','end_frame','end_time','end_index')]
        if len(starts)==len(ends)==1 and re.search(r'\breversed\s+(?:ranges?|bounds?)\b',request,re.I):
            entry['required_input_states'].append('The original request rejects reversed ranges. For an accepted-input probe keep '+ends[0]+' >= '+starts[0]+'. Reverse that relation only when this bound clause specifically tests reversed-range rejection. Signed bounds alone are not reversed bounds.')
        entry['parameters']=parameters
        entry['probe_outcome']='reference_determined_with_explicit_exception_types' if spec.get('reference_outcome_exceptions') else 'success_or_explicit_rejection' if exceptions else 'success'
        entry['known_valid_arguments']=(verified_examples or {}).get(spec['module']+'.'+owner,[])[:3] if (owner:=spec['owner']) else []
        if os.environ.get('TECH_CONNECTOR_DEPENDENCY_ORDERED_PROOFS')=='1':
            entry['verified_collaborator_input_examples']=[{'binding':binding['binding'],'reference_validated_inputs':(verified_examples or {})[binding['binding']][:3]} for binding in entry.get('collaborator_bindings',[]) if binding.get('binding') in (verified_examples or {})]
            if entry['verified_collaborator_input_examples']:entry['required_input_states'].append('Use the supplied reference-validated collaborator inputs as setup evidence. Choose coherent caller arguments that satisfy the helper preconditions throughout the full sequence, including repeated operations on the same state. These are input examples only; all original boundary and state-observation requirements still apply.')
    result = replace(batch,key='fixture_probe_preparation',system_prompt=(
        'FIXTURE PROBE PROTOCOL. Return JSON with exactly probes, mapping EVERY required test_name to its exact declared probe shape. '
        'Do not write Python test bodies or production implementations. Each probe contains arguments, raises, unchanged, '
        'fresh_from, same_as and observe_helper. arguments maps EVERY exact parameter name to a Python LITERAL EXPRESSION '
        'as a string: use "0", "False", "None", "{}", "()", or a quoted string expression such as "\'item\'". '
        'iter([...]), range(...) and single_pass([...]) are also supported; single_pass verifies one iterator acquisition. '
        'Use the entire original request as GLOBAL fixture preconditions, including exact explicit_rejection_parameters. '
        'Numeric values inside records must be numeric literals, never quoted numeric strings; only text fields use strings. Respect nested tuple field types and ordering from the approved request. '
        'Each entry proves only its OWN requirements. Positive probes satisfy every global precondition and use raises=""; '
        'the framework compares the real result with the independent reference on separately constructed equivalent inputs. '
        'For rejection probes, choose the requested exception name and violate only that named condition. '
        'If bool_rejection_parameters is nonempty, output at least ONE SEPARATE rejection probe PER listed parameter: '
        'use True or False ONLY for that parameter, with other integer parameters valid non-bool integers. '
        'A negative integer is not a boolean boundary. For empty_validation_parameters, keep those containers EMPTY '
        'in the scalar rejection probes; a nonempty loop does not prove empty-input validation. '
        'Use the inherited_rejection_contract and required_rejection_exceptions when an entry says validate without repeating the exception name. '
        'For multi-file traversal tests, do not enumerate root combinations or permutations. '
        'Follow required_input_states literally; these describe setup conditions, not expected outputs. '
        'Cover EVERY explicitly listed accepted value and required invalid boundary in that entry, using separate probes. '
        'unchanged lists input parameters whose state must survive the call; fresh_from lists parameters that must not '
        'be identical to the returned container; same_as lists parameters whose identity must equal the result. '
        'Select ONLY authorized_observations for that bound clause. False properties require empty lists or false; do not invent output identity or helper calls for other clauses. '
        'When known_valid_arguments are supplied, start with those reference-validated inputs. '
        'Keep unrelated arguments unchanged. Change only the input state needed for this clause. '
        'If probe_outcome is success, do not create a rejection fixture even if a different clause rejects that state. '
        'Set observe_helper=true only for the imported-helper delegation requirement with a verified collaborator binding. '
        'For entries with probe_encoding, use its grouped required_rejections and additional_probes object instead of a flat list; never omit a required group. '
        'For entries with callable_fixture_protocol use ONLY those safe callable constructors and honor condition_consequence_context. Never write unittest code or expected values. Never request exception messages, invent invalid types or put a varied payload into a name parameter. Keep reasoning brief and return compact JSON.'),
        user_prompt=json.dumps(payload),response_format={'type':'object','properties':{'probes':{
            'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}},
            'required':['probes'],'additionalProperties':False},
        num_predict=min(6000,700+350*len(specifications)+250*max(len(spec['parameters']) for spec in specifications.values())),
        metadata={**stage.metadata,'fixture_probe_proofs':specifications,'proof_authoring_focus':'','disable_thinking':True})
    from tech_connector.services.fixture_protocol_selection_service import select_fixture_transport
    transport,transport_reason=select_fixture_transport(request,[spec['parameters'] for spec in specifications.values()],json_requested=os.environ.get('TECH_CONNECTOR_JSON_LITERAL_PROBES')=='1',typed_requested=os.environ.get('TECH_CONNECTOR_TYPED_JSON_FIXTURES')=='1')
    result=replace(result,metadata={**result.metadata,'fixture_transport':transport,'fixture_transport_reason':transport_reason})
    if transport=='json_literals' and not any(spec.get('callable_fixtures') for spec in specifications.values()):
        from tech_connector.services.json_fixture_transport_service import fixture_expression_json
        for name,spec in specifications.items():
            spec['argument_encoding']='json_literals'
            for parameter in spec['parameters']:
                shape={}
                if os.environ.get('TECH_CONNECTOR_TYPED_JSON_FIXTURES')=='1' and not re.search(r'\b(?:TypeError|None)\b|\b(?:exclude\w*|reject\w*|disallow\w*)\s+bool(?:ean)?s?\b',request,re.I):
                    from tech_connector.services.fixture_argument_schema_service import fixture_argument_schema
                    annotation=spec.get('argument_annotations',{}).get(parameter)
                    if annotation:shape=fixture_argument_schema(ast.parse(annotation,mode='eval').body)
                    if not shape:
                        from tech_connector.services.fixture_argument_schema_service import request_argument_schema
                        shape=request_argument_schema(parameter,request)
                result.response_format['properties']['probes']['properties'][name]['items']['properties']['arguments']['properties'][parameter]=shape
        for entry in payload['tests']:
            entry['known_valid_arguments']=[{parameter:fixture_expression_json(value) for parameter,value in example.items()} for example in entry.get('known_valid_arguments') or []]
        text=result.system_prompt
        start=text.index('arguments maps EVERY exact parameter')
        end=text.index('Use the entire original request',start)
        text=text[:start]+('arguments maps every exact parameter to its ACTUAL JSON value. '
            'Strings are strings, numbers are numbers, true/false are booleans, null means None, '
            'and arrays/objects are literal input containers. Do not put Python quotes around ordinary string values. '
            'For a tuple or iterator ONLY use an explicit object {"$expr":"(1, 2)"} or {"$expr":"iter([1, 2])"}. '
            'For a literal mapping whose sole key is $expr or $literal, escape it with {"$literal": actual_mapping}. '
            'No Python statements, expected outputs or production implementations. ')+text[end:]
        result=replace(result,system_prompt=text,user_prompt=json.dumps(payload),metadata={**result.metadata,'fixture_probe_proofs':specifications})
    if os.environ.get('TECH_CONNECTOR_TYPED_JSON_FIXTURES')=='1':
        for name,spec in specifications.items():
            if not spec.get('require_empty_rejection'):continue
            array=result.response_format['properties']['probes']['properties'][name]
            ordinary=array['items'];negative=copy.deepcopy(ordinary)
            negative['properties']['raises']={'type':'string','enum':spec['required_rejections']}
            from tech_connector.services.fixture_argument_schema_service import rejection_scalar_schema
            for parameter in spec.get('empty_validation_scalars',[]):
                domain=rejection_scalar_schema(parameter,spec.get('inherited_scalar_rejection_clauses',[]))
                shape=negative['properties']['arguments']['properties'][parameter]
                if domain and shape.get('type') in {'integer','number'}:shape.update(domain)
            array['items']=[negative];array['additionalItems']=ordinary
        result=replace(result,system_prompt=result.system_prompt+' For a required empty-input rejection clause, the FIRST probe must be the requested scalar rejection with empty named containers. Additional probes may cover valid input. Choose actual invalid scalar values from the supplied original rejection clauses; an empty collection does not make a valid scalar invalid.')
    # Small clause groups should not reserve an 8K cache when prompt plus output fit
    # comfortably below it. Retain all source/requirements and the full output budget.
    import math
    estimated_tokens=math.ceil((len(result.system_prompt)+len(result.user_prompt))/3)+result.num_predict+384
    context=max(4096,math.ceil(estimated_tokens/1024)*1024)
    return replace(result,num_ctx=context,metadata={**result.metadata,'fixture_context_budget':{
        'previous':result.num_ctx,'selected':context,'estimated_prompt_and_output_tokens':estimated_tokens}})


_SINGLE_PASS_SOURCE='''class single_pass:
    def __init__(self, values):
        self.values = values
        self.acquisitions = 0
    def __iter__(self):
        self.acquisitions += 1
        if self.acquisitions > 1:
            raise AssertionError("Input iterable acquired more than once")
        return iter(self.values)
'''


def scaffold_fixture_probes(response: str, specifications: dict[str,dict[str,Any]]) -> str:
    """Compile generic unittest mechanics around model-selected inputs and properties.

    :param response: Exact named probe data selected by the model.
    :param specifications: Verified interfaces, references and permitted exceptions.
    :return: Complete proof module or an explicit protocol error; no expected result is invented.
    """
    from tech_connector.services.executable_reference_service import reference_fixture_source
    try:payload=json.loads(response)
    except (ValueError,TypeError):return '__TECH_CONNECTOR_PROOF_ERROR__: Return the fixture probe schema JSON.'
    probes=payload.get('probes') if isinstance(payload,dict) and set(payload)=={'probes'} else None
    if not isinstance(probes,dict) or set(probes)!=set(specifications):return '__TECH_CONNECTOR_PROOF_ERROR__: Include every exact required test_name in probes.'
    if len(specifications)>1:
        # A bad model fixture belongs to one clause, not every sibling proof.
        # Keep it as an explicit failing method so ordinary preflight can salvage
        # valid methods without inventing corrected inputs or passing assertions.
        from tech_connector.services.project_edit_workflow_part_06 import _merge_ephemeral_harness_sources
        fragments=[]
        for name,spec in specifications.items():
            fragment=scaffold_fixture_probes(json.dumps({'probes':{name:probes[name]}}),{name:spec})
            if fragment.startswith('__TECH_CONNECTOR_PROOF_ERROR__'):
                fragment=('import unittest\nclass GeneratedProof(unittest.TestCase):\n    def '+name+
                    '(self):\n        raise RuntimeError('+repr(fragment)+')\n')
            fragments.append(fragment)
        return _merge_ephemeral_harness_sources(fragments)
    current_spec=next(iter(specifications.values()))
    if current_spec.get('grouped_rejection_probes'):
        from tech_connector.services.fixture_rejection_groups_service import flatten_rejection_groups
        name=next(iter(specifications))
        converted,errors=flatten_rejection_groups(probes[name],current_spec['grouped_rejection_probes'])
        if errors:return '__TECH_CONNECTOR_PROOF_ERROR__: '+' | '.join(errors)
        probes[name]=converted
    if current_spec.get('argument_encoding')=='json_literals':
        from tech_connector.services.json_fixture_transport_service import json_probe_rows
        name=next(iter(specifications))
        converted,errors=json_probe_rows(probes[name])
        if errors: return '__TECH_CONNECTOR_PROOF_ERROR__: '+' | '.join(errors)
        probes[name]=converted
    if next(iter(specifications.values())).get('callable_fixtures'):
        from tech_connector.services.callable_probe_proof_service import scaffold_callable_probes
        return scaffold_callable_probes(probes,specifications)
    imports=['import unittest','from copy import deepcopy','from unittest.mock import patch','from collections.abc import Iterator as _tc_result_iterator']
    fixture_guards={}
    methods=[];reference=next(iter(specifications.values()))['reference_source'];reference_tests={}
    for sequence,(name,spec) in enumerate(specifications.items()):
        rows=probes[name];parameters=spec['parameters'];owner=spec['owner']
        alias='_tc_probe_owner_'+hashlib.sha256((spec['module']+'.'+owner).encode()).hexdigest()[:12]
        if not isinstance(rows,list) or not 1<=len(rows)<=12:return '__TECH_CONNECTOR_PROOF_ERROR__: Each test requires 1ÃƒÆ’Ã†â€™Ãƒâ€šÃ‚Â¢ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â€šÂ¬Ã…Â¡Ãƒâ€šÃ‚Â¬ÃƒÆ’Ã‚Â¢ÃƒÂ¢Ã¢â‚¬Å¡Ã‚Â¬Ãƒâ€¦Ã¢â‚¬Å“12 concrete probes.'
        from tech_connector.services.nonvacuous_copy_probe_service import nonvacuous_copy_probe_error
        copy_error=nonvacuous_copy_probe_error(rows,spec.get('nonvacuous_copy_probe'))
        if copy_error:return '__TECH_CONNECTOR_PROOF_ERROR__: '+copy_error
        from tech_connector.services.fixture_boundary_probe_service import augment_boolean_boundary_probes
        rows=augment_boolean_boundary_probes(rows,spec)
        if spec.get('required_rejections') and not any(isinstance(row,dict) and row.get('raises') in spec['required_rejections'] for row in rows):
            return ('__TECH_CONNECTOR_PROOF_ERROR__: '+name+' must contain a rejection probe for the explicit original clause, using '+str(spec['required_rejections'])+'. Positive-only probes cannot prove rejection.')
        if spec.get('require_empty_rejection'):
            witnessed_empty=False
            for row in rows:
                if not isinstance(row,dict) or row.get('raises') not in spec.get('required_rejections',[]):continue
                empty_ok=True
                for key in spec['empty_validation_parameters']:
                    try:
                        expression=ast.parse(row.get('arguments',{}).get(key,''),mode='eval').body
                        if isinstance(expression,ast.Call) and isinstance(expression.func,ast.Name) and expression.func.id in {'iter','single_pass'} and len(expression.args)==1:expression=expression.args[0]
                        value=ast.literal_eval(expression)
                        if not isinstance(value,(list,tuple,dict,set)) or len(value):empty_ok=False
                    except (ValueError,TypeError,SyntaxError):empty_ok=False
                witnessed_empty=witnessed_empty or empty_ok
            if not witnessed_empty:return '__TECH_CONNECTOR_PROOF_ERROR__: '+name+' must prove scalar rejection with the named input containers empty; validation inside a nonempty loop is insufficient.'
        missing_bool=[]
        targets=spec.get('bool_rejection_parameters') or []
        for target in targets:
            witnessed=False
            for row in rows:
                if not isinstance(row,dict) or row.get('raises') not in spec['exceptions']:continue
                try:values={key:ast.literal_eval(value) for key,value in row.get('arguments',{}).items() if key in targets}
                except (ValueError,TypeError,SyntaxError):continue
                empty_ok=True
                for key in spec.get('empty_validation_parameters') or []:
                    try:
                        expression=ast.parse(row.get('arguments',{}).get(key,''),mode='eval').body
                        if isinstance(expression,ast.Call) and isinstance(expression.func,ast.Name) and expression.func.id in {'iter','single_pass'} and len(expression.args)==1:expression=expression.args[0]
                        empty=ast.literal_eval(expression)
                        if not isinstance(empty,(list,tuple,dict,set)) or len(empty):empty_ok=False
                    except (ValueError,TypeError,SyntaxError):empty_ok=False
                if not empty_ok:continue
                if type(values.get(target)) is not bool:continue
                others=[values.get(key) for key in targets if key!=target]
                if not all(type(value) is int and (not spec.get('nonnegative_bool_fixture') or value>=0) for value in others):continue
                witnessed=True;break
            if not witnessed:missing_bool.append(target)
        if missing_bool:
            return ('__TECH_CONNECTOR_PROOF_ERROR__: '+name+' lacks isolated bool-rejection probes for '+', '.join(missing_bool)+'. Use True/False for one listed integer parameter per rejection probe, and valid non-bool integers for the others; negative tests are not boolean tests.')
        imports.append('from '+spec['module']+' import '+owner+' as '+alias)
        statements=[]
        for probe_index,row in enumerate(rows):
            fields={'arguments','raises','unchanged','fresh_from','same_as','observe_helper'}
            if not isinstance(row,dict) or set(row)!=fields:return '__TECH_CONNECTOR_PROOF_ERROR__: A probe must contain exactly the required fields.'
            arguments=row['arguments']
            if not isinstance(arguments,dict) or set(arguments)!=set(parameters) or not all(validate_fixture_expression(value) for value in arguments.values()):
                return '__TECH_CONNECTOR_PROOF_ERROR__: Use every exact named argument and safe literal/iterator fixture expressions only.'
            if spec.get('reference_validated_argument_choices') and arguments not in spec['reference_validated_argument_choices']:
                return '__TECH_CONNECTOR_PROOF_ERROR__: Select one complete reference-validated argument set for this declaration-only probe; do not mix fields or repeat rejected setup.'
            for rule in spec.get('none_rules') or []:
                parameter=rule.get('parameter')
                if parameter not in arguments:continue
                try:is_none=ast.literal_eval(arguments[parameter]) is None
                except (ValueError,TypeError):is_none=False
                if is_none and (rule.get('clause_id') not in spec.get('bound_ids',set()) or row['raises']!=rule.get('exception')):
                    return ('__TECH_CONNECTOR_PROOF_ERROR__: Argument '+str(parameter)+' must not be None in this probe. '
                            'The original '+str(rule.get('clause_id'))+' rule rejects None with '+str(rule.get('exception'))+
                            '; keep this global precondition valid except in that exact rejection probe.')
            if spec.get('reference_outcome_exceptions') and row['raises']!='reference':
                return '__TECH_CONNECTOR_PROOF_ERROR__: This default-state probe requires the independent reference outcome, not a guessed result or exception.'
            if row['raises'] not in ['',*spec['exceptions'],*(['reference'] if spec.get('reference_outcome_exceptions') else [])] or type(row['observe_helper']) is not bool:
                return '__TECH_CONNECTOR_PROOF_ERROR__: Use only the exception explicitly permitted by this bound clause.'
            for field in ['unchanged','fresh_from','same_as']:
                if not isinstance(row[field],list) or not all(isinstance(value,str) and value in parameters for value in row[field]):
                    return '__TECH_CONNECTOR_PROOF_ERROR__: Property lists may contain only verified parameter names.'
            policy=spec.get('observation_policy')
            if policy is not None:
                unsupported=[field for field in ('same_as','fresh_from') if row[field] and not policy[field]]
                if unsupported or row['observe_helper'] != policy['observe_helper']:
                    return '__TECH_CONNECTOR_PROOF_ERROR__: Optional observations must match the bound original clause; unsupported identity or helper assertions are invalid fixture data.'
            if row['raises'] and (row['fresh_from'] or row['same_as']):
                return '__TECH_CONNECTOR_PROOF_ERROR__: A rejected call has no returned object to check for identity.'
            arguments={parameter:ast.unparse(ast.parse(value.strip(),mode='eval').body) for parameter,value in arguments.items()}
            block=[]
            for parameter in parameters:block.append('_tc_arg_'+parameter+' = '+arguments[parameter])
            for parameter in row['unchanged']:block.append('_tc_before_'+parameter+' = deepcopy(_tc_arg_'+parameter+')')
            def call_arguments(fresh):
                return ', '.join(('' if parameter in spec['positional_only'] else parameter+'=')+
                    ('('+arguments[parameter]+')' if fresh else '_tc_arg_'+parameter) for parameter in parameters)
            actual=alias+'('+call_arguments(False)+')'
            fixture_context=owner+'; evaluated Python input expressions: '+', '.join(parameter+'='+arguments[parameter] for parameter in parameters)
            fixture_context=fixture_context[:1800]
            # Equal independent iterators have different identities. Observe their
            # contents without replacing the actual object used for identity tests.
            # Concrete reference containers retain strict container comparisons.
            expected_iterator = '_tc_reference_was_iterator' if row['raises']=='reference' else 'isinstance(_tc_expected, _tc_result_iterator)'
            actual_value = '(tuple(_tc_actual) if '+expected_iterator+' and isinstance(_tc_actual, _tc_result_iterator) else _tc_actual)'
            expected_value = '_tc_expected' if row['raises']=='reference' else '(tuple(_tc_expected) if isinstance(_tc_expected, _tc_result_iterator) else _tc_expected)'
            value_assertion = 'self.assertEqual('+actual_value+', '+expected_value+', '+repr(fixture_context)+')'
            if row['raises']=='reference':
                block.extend(['try:', '    _tc_expected = _tc_model_reference['+repr(owner)+']('+call_arguments(True)+')', '    _tc_reference_was_iterator = isinstance(_tc_expected, _tc_result_iterator)', '    if _tc_reference_was_iterator: _tc_expected = tuple(_tc_expected)'])
                for exception in spec['reference_outcome_exceptions']:
                    if exception not in spec['exceptions'] or not isinstance(getattr(builtins,exception,None),type) or not issubclass(getattr(builtins,exception),Exception):
                        return '__TECH_CONNECTOR_PROOF_ERROR__: Reference outcome uses an unauthorized exception.'
                    block.extend(['except '+exception+':','    with self.assertRaises('+exception+', msg='+repr(fixture_context)+'):', '        _tc_returned = '+actual, '        if isinstance(_tc_returned, _tc_result_iterator): tuple(_tc_returned)'])
                block.extend(['else:', '    _tc_actual = '+actual, '    '+value_assertion])
            elif row['raises']:
                block.extend(['with self.assertRaises('+row['raises']+', msg='+repr(fixture_context)+'):', '    _tc_returned = '+actual, '    if isinstance(_tc_returned, _tc_result_iterator): tuple(_tc_returned)'])
            else:
                block.extend(['_tc_expected = _tc_model_reference['+repr(owner)+']('+call_arguments(True)+')',
                    '_tc_actual = '+actual,value_assertion])
                block.extend('self.assertIsNot(_tc_actual, _tc_arg_'+parameter+', '+repr(fixture_context)+')' for parameter in row['fresh_from'])
                block.extend('self.assertIs(_tc_actual, _tc_arg_'+parameter+', '+repr(fixture_context)+')' for parameter in row['same_as'])
            block.extend('self.assertEqual(_tc_arg_'+parameter+', _tc_before_'+parameter+', '+repr(fixture_context)+')' for parameter in row['unchanged'])
            if row['observe_helper']:
                bindings=spec['collaborator_bindings']
                if len(bindings)!=1:return '__TECH_CONNECTOR_PROOF_ERROR__: Helper observation requires one verified imported collaborator.'
                binding=str(bindings[0].get('binding') or '')
                module,separator,helper=binding.rpartition('.')
                if not separator:return '__TECH_CONNECTOR_PROOF_ERROR__: Invalid verified helper lookup.'
                helper_alias='_tc_probe_helper_'+hashlib.sha256(binding.encode()).hexdigest()[:12]
                imports.append('from '+module+' import '+helper+' as '+helper_alias)
                block=['with patch('+repr(binding)+', wraps='+helper_alias+') as _tc_spy:']+[
                    '    '+line for line in block]+['    self.assertTrue(_tc_spy.called, '+repr('Required collaborator '+binding+' was not called for generated probe arguments '+repr(arguments)+' (expected exception '+repr(row['raises'])+'). Inspect caller-side rejection or filtering before delegation; preserve the original helper contract and input domain.')+')']
            statements.append('with self.subTest(probe_index='+str(probe_index)+', fixture_inputs='+repr(fixture_context)+'):')
            statements.extend('    '+line for line in block)
        if spec.get('fixture_rule') == 'reachable_missing_entry':
            from tech_connector.services.proof_fixture_witness_service import bind_missing_entry_witness
            parsed = ast.parse('\n'.join(statements))
            errors = bind_missing_entry_witness(parsed,{alias},parameters[:2],name)
            if errors:return '__TECH_CONNECTOR_PROOF_ERROR__: '+'; '.join(errors)
            statements = ast.unparse(parsed).splitlines()
            fixture_guards[name]={'module':spec['module'],'owner':owner,'arguments':parameters[:2]}
        methods.append('    def '+name+'(self):\n'+textwrap.indent('\n'.join(statements),'        '))
        reference_tests[name]=owner
    from tech_connector.services.proof_fixture_witness_service import MISSING_ENTRY_GUARD_SOURCE
    guard_source = MISSING_ENTRY_GUARD_SOURCE if fixture_guards else ''
    return ('\n'.join(dict.fromkeys(imports))+'\n'+reference_fixture_source(reference)+'\n'+_SINGLE_PASS_SOURCE+guard_source+
            '__TECH_CONNECTOR_FIXTURE_GUARDS__ = '+repr(fixture_guards)+'\n'+
            '__TECH_CONNECTOR_REFERENCE_TESTS__ = '+repr(reference_tests)+'\nclass GeneratedProof(unittest.TestCase):\n'+ '\n'.join(methods)+'\n')


def accepted_probe_examples(response: str, accepted_sources: list[str], specifications: dict[str,dict[str,Any]]) -> dict[str,list[dict[str,str]]]:
    """Retain only positive input examples from independently validated test methods.

    :param response: Original model-selected probe data for this batch.
    :param accepted_sources: Sources already accepted by the reference-only preflight.
    :param specifications: Exact owner and method bindings from the original batch.
    :return: Owner-qualified input examples; never reference or production outputs.
    """
    try:payload=json.loads(response)
    except (ValueError,TypeError):return {}
    if not isinstance(payload,dict) or not isinstance(payload.get('probes'),dict):return {}
    accepted=set()
    for source in accepted_sources:
        try:tree=ast.parse(source)
        except SyntaxError:continue
        accepted.update(node.name for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name in specifications)
    result={}
    for name in accepted:
        spec=specifications[name];key=spec['module']+'.'+spec['owner']
        selected=payload['probes'].get(name) or []
        if spec.get('grouped_rejection_probes'):
            from tech_connector.services.fixture_rejection_groups_service import flatten_rejection_groups
            selected,errors=flatten_rejection_groups(selected,spec['grouped_rejection_probes'])
            if errors:continue
        for probe in selected:
            if not isinstance(probe,dict) or probe.get('raises')!='' or not isinstance(probe.get('arguments'),dict):continue
            if spec.get('argument_encoding')=='json_literals':
                from tech_connector.services.json_fixture_transport_service import json_probe_rows
                converted,errors=json_probe_rows([probe])
                if errors:continue
                probe=converted[0]
            arguments=probe['arguments']
            if set(arguments)!=set(spec['parameters']) or not all(validate_fixture_expression(value,allow_callables=bool(spec.get('callable_fixtures'))) for value in arguments.values()):continue
            example=dict(arguments)
            if example not in result.setdefault(key,[]):result[key].append(example)
    return result
