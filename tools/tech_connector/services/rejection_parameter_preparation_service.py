"""Resolve explicit rejected sentinels to public parameters before code authoring."""
from __future__ import annotations
import ast
import hashlib
import json
import os
import re
from typing import Any, Callable
from tech_connector.services.project_edit_agent_part_01 import ProjectEditPromptStage

from tech_connector.services.prompt_clause_semantics_service import explicit_none_rejection_exceptions


def parse_rejection_parameters(response: str, rules: list[dict[str,str]],
                               parameters: list[str]) -> list[dict[str,str]]:
    """Accept exactly the approved rules, public parameter names and exception types.

    :param response: Model JSON selecting a parameter for each explicit rule.
    :param rules: Original clause IDs, text and exact named exception.
    :param parameters: Verified public signature parameter names.
    :return: Valid advisory rule bindings or an empty list; no source is generated.
    """
    try: payload=json.loads(response)
    except (ValueError,TypeError): return []
    if not isinstance(payload,dict) or set(payload)!={'rules'} or not isinstance(payload['rules'],list):return []
    expected={rule['id']:rule for rule in rules};result=[];seen=set()
    for row in payload['rules']:
        if not isinstance(row,dict) or set(row)!={'clause_id','parameter','exception'}:return []
        identity=row['clause_id']
        if not isinstance(identity,str) or identity not in expected or identity in seen:return []
        if row['parameter'] not in parameters or row['exception']!=expected[identity]['exception']:return []
        seen.add(identity)
        result.append({**row,'rejected_sentinel':'None'})
    return result if seen==set(expected) else []


def prepare_rejection_parameters(workflow: Any, contract: dict[str,Any], query: Callable) -> None:
    """Resolve parameter ambiguity once per request without rewriting approved clauses.

    :param workflow: Current request state and selected route.
    :param contract: Authoritative function repair contract, preserved in place.
    :param query: Existing routed model-stage executor.
    :return: None; only validated advisory bindings and timing are attached.
    """
    if os.environ.get('TECH_CONNECTOR_PREPARE_SENTINEL_RULES')!='1' or contract.get('owner_class'):return
    owner=str(contract.get('callable_name') or contract.get('symbol') or '')
    definitions=[]
    for _path,_original,source in workflow.generated_files:
        try: tree=ast.parse(source)
        except SyntaxError:continue
        definitions.extend(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==owner)
    if len(definitions)!=1:return
    args=definitions[0].args
    parameters=[arg.arg for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs]]
    rules=[]
    for row in (contract.get('atomic_owner_capsule_payload') or {}).get('requirements') or []:
        if not isinstance(row,dict):continue
        text=str(row.get('text') or '');exceptions=explicit_none_rejection_exceptions(text)
        if len(exceptions)==1 and row.get('id'):
            rules.append({'id':str(row['id']),'text':text,'exception':exceptions[0]})
    if not rules or not parameters:return
    payload={'original_request':workflow.prompt,'owner':owner,'parameters':parameters,'rules':rules}
    selected_model = workflow.selected_model
    preferred = os.environ.get('TECH_CONNECTOR_SENTINEL_PREPARATION_MODEL','').strip()
    if preferred.startswith('ollama:') and not str(selected_model).lower().startswith(
            ('openai:', 'anthropic:', 'claude:', 'google:', 'gemini:', 'x:', 'grok:')):
        from tech_connector.services.ollama_service import installed_ollama_models
        local_name = preferred.removeprefix('ollama:')
        if local_name in installed_ollama_models():
            selected_model = local_name
    key=hashlib.sha256(json.dumps({'payload':payload,'model':selected_model},sort_keys=True).encode()).hexdigest()
    cache=getattr(workflow,'prepared_rejection_parameters',None)
    if cache is None:cache={};workflow.prepared_rejection_parameters=cache
    if key not in cache:
        stage=ProjectEditPromptStage(key='explicit_rejection_preparation',label='Resolving explicit rejection parameters',
            system_prompt=('Identify WHICH public parameter each original rejection clause constrains. '
                'Use the whole request to resolve references to values versus names or collections. '
                'The exception applies to None for that parameter; the other listed falsey values remain valid. '
                'Return only the schema JSON. Do not implement code, invent tests, change exceptions or add rules.'),
            user_prompt=json.dumps(payload),response_format={'type':'object','properties':{'rules':{
                'type':'array','minItems':len(rules),'maxItems':len(rules),'items':{
                    'type':'object','properties':{
                        'clause_id':{'type':'string','enum':[rule['id'] for rule in rules]},
                        'parameter':{'type':'string','enum':parameters},
                        'exception':{'type':'string','enum':list(dict.fromkeys(rule['exception'] for rule in rules))}},
                    'required':['clause_id','parameter','exception'],'additionalProperties':False}}},
                'required':['rules'],'additionalProperties':False},
            model_tier='local_reasoning',num_ctx=4096,num_predict=220,timeout=45,
            metadata={'candidate_body_excluded':True,'disable_thinking':True})
        response,timing=query(stage,selected_model=selected_model,settings=workflow.settings,timeout=workflow.timeout)
        cache[key]=parse_rejection_parameters(response,rules,parameters)
        timing.update(stage='explicit_rejection_preparation',owner=owner,bindings_accepted=bool(cache[key]))
        workflow.timings.append(timing)
    if cache[key]:
        contract['explicit_rejection_parameters']=[dict(row) for row in cache[key]]
        by_owner=getattr(workflow,'reference_rejection_parameters',None)
        if by_owner is None:by_owner={};workflow.reference_rejection_parameters=by_owner
        by_owner[owner]=[dict(row) for row in cache[key]]
