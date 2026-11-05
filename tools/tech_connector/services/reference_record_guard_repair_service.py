"""Scope candidate-blind reference edits to exact source evidence."""
from __future__ import annotations
import ast,json,re,textwrap
from dataclasses import replace
from typing import Any

def record_guard_repair_stage(stage: Any, source: str, errors: list[str], requirements: list[str]) -> Any | None:
    """Request model-written replacements for source-grounded rejected statements.

    :param stage: Original candidate-blind reference stage.
    :param source: Independent reference currently rejected.
    :param errors: Original source findings.
    :param requirements: Unchanged owner clauses.
    :return: Structured replacement request with fixed source locations, or None.
    """
    fields=set(re.findall(r'Unrequested record numeric type rejection: loop field `([A-Za-z_]\w*)`',' '.join(errors)))
    shape=any('Explicit mapping value shape mismatch' in error for error in errors)
    single_pass=any('Explicit single-pass validation consumes input' in error for error in errors)
    if not fields and not shape and not single_pass:return None
    try:tree=ast.parse(source);payload=json.loads(stage.user_prompt)
    except (SyntaxError,ValueError,TypeError):return None
    owners=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==payload.get('owner')]
    if len(owners)!=1:return None
    lines=source.splitlines();targets=[]
    for node in ast.walk(owners[0]):
        if not isinstance(node,ast.If) or node.orelse or len(node.body)!=1 or not isinstance(node.body[0],(ast.Raise,ast.Continue,ast.Break)):continue
        unsupported=[];other=[]
        for call in ast.walk(node.test):
            if not (isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='isinstance' and len(call.args)==2 and isinstance(call.args[0],ast.Name)):continue
            (unsupported if call.args[0].id in fields else other).append(call.args[0].id)
        if not unsupported:continue
        old='\n'.join(lines[node.lineno-1:node.end_lineno])
        if source.count(old)!=1:return None
        targets.append({'target_id':'guard_'+str(len(targets)+1),'target_kind':'unsupported_numeric_rejection','old':old,'unsupported_rejection_fields':list(dict.fromkeys(unsupported)),'other_checked_fields_to_preserve':list(dict.fromkeys(other))})
    if shape:
        from tech_connector.services.mapping_tuple_contract_service import mapping_tuple_return_targets
        for index,target in enumerate(mapping_tuple_return_targets(owners[0],source,requirements),1):
            targets.append({'target_id':'return_'+str(index),'target_kind':'mapping_value_shape',**target})
    if single_pass:
        from tech_connector.services.single_pass_precheck_service import single_pass_precheck_targets
        for index,target in enumerate(single_pass_precheck_targets(owners[0],source,requirements),1):
            existing=next((entry for entry in targets if entry['old']==target['old']),None)
            if existing is not None:existing.update({key:value for key,value in target.items() if key!='old'})
            else:targets.append({'target_id':'precheck_'+str(index),'target_kind':'single_pass_precheck',**target})
    if not targets or len(targets)>4:return None
    properties={target['target_id']:{'type':'string',**({'minLength':1} if target['target_kind']=='mapping_value_shape' else {})} for target in targets}
    return replace(stage,key='independent_reference_guard_repair',label='Correcting rejected reference statements',
        system_prompt=('Return JSON replacements mapping EVERY supplied target_id to model-written Python statements for exactly that old block. Do not repeat old source in the response. '
            'For unsupported_numeric_rejection, remove rejection based on unsupported_rejection_fields being numeric. Do not remove a different field check as a substitute. Preserve other_checked_fields_to_preserve. If no condition remains, this replacement may be empty. '
            'For mapping_value_shape, honor the explicitly required mapping value type. Fix the return statement without altering grouping, keys, order or duplicates. The stated local dictionary contains list values; annotations do not convert those values. '
            'For any target with single_pass_input_parameter, prevent the validation precheck from consuming that same parameter before the later loop. Preserve requested validation. If you materialize, rebind the input parameter used by the later consumer; an unused snapshot alias does not fix it. Remove a precheck only when its checks are not required by the original owner contract. '
            'Do not emit a complete function, new helpers or edits elsewhere. Preserve named exceptions and every other owner requirement. '
            'You receive only original requirements and independent reference code, never candidate code or hidden tests.'),
        user_prompt=json.dumps({'owner':payload.get('owner'),'owner_requirements':requirements,'edit_targets':targets,'source_validation_findings':errors}),
        response_format={'type':'object','properties':{'replacements':{'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}},'required':['replacements'],'additionalProperties':False},
        num_predict=1200,metadata={**stage.metadata,'native_reference_source':False,'record_guard_repair':True,'scoped_reference_targets':targets,'disable_thinking':True})

def scoped_reference_edits(response: str, targets: list[dict[str,Any]]) -> tuple[str,list[str]]:
    """Bind model replacements to prevalidated source locations without writing logic.

    :param response: Raw model JSON with replacement strings.
    :param targets: Exact independent-source locations selected before inference.
    :return: Canonical literal edits, or protocol errors retaining the original source.
    """
    try:payload=json.loads(response)
    except (ValueError,TypeError):return '',['Scoped reference repair must return replacement JSON.']
    expected={target['target_id'] for target in targets}
    if not isinstance(payload,dict) or set(payload)!={'replacements'} or not isinstance(payload['replacements'],dict) or set(payload['replacements'])!=expected:return '',['Scoped reference repair omitted or invented a target.']
    edits=[]
    for target in targets:
        new=payload['replacements'][target['target_id']]
        if not isinstance(new,str) or (target['target_kind']=='mapping_value_shape' and not new.strip()):return '',['Scoped reference repair must provide code for each required return.']
        old=target['old'];prefix=re.match(r'[ \t]*',old).group()
        normalized=textwrap.indent(textwrap.dedent(new).strip('\n'),prefix) if new.strip() else ''
        edits.append({'old':old,'new':normalized})
    return json.dumps({'edits':edits}),[]
