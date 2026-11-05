"""Bounded model-authored line edits against an immutable owner snapshot."""
from __future__ import annotations
import json,os
from dataclasses import replace
from typing import Any


def prepare_line_owner_edit(stage: Any) -> Any:
    """Offer stable line addresses only for an already scoped source-edit stage."""
    if os.environ.get('TECH_CONNECTOR_LINE_OWNER_EDITS')!='1':return stage
    spec=(stage.metadata or {}).get('literal_function_edit')
    if not spec:return stage
    payload=json.loads(stage.user_prompt);source=spec['source']
    payload.pop('source_under_repair',None)
    payload['numbered_source']='\n'.join(str(i)+': '+line for i,line in enumerate(source.splitlines(),1))
    metadata=dict(stage.metadata);metadata.pop('literal_function_edit',None)
    metadata['line_function_edit']=spec
    from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
    return replace(stage,system_prompt=(
        'Repair this exact Python function using line edits against numbered_source. '
        'Return JSON edits containing start_line, end_line and replacement. '
        'Line numbers are 1-based and inclusive, referring to the ORIGINAL snapshot. '
        'Replace whole lines; replacement must contain proper Python indentation, without displayed line numbers. '
        'Fix EVERY listed failure while retaining every owner clause, signature and unrelated working behavior. '
        'Do not edit tests, fabricate expected values, add sibling definitions or change the public API. '
        'For an explicit bool exclusion use strict type validation, not isinstance(value,int) alone. '
        'Validate initial scalars before iteration and consume single-pass iterables once. '
        +_algorithmic_repair_guidance(payload.get('owner_clauses') or [])),
        user_prompt=json.dumps(payload),response_format={'type':'object','properties':{'edits':{
            'type':'array','minItems':1,'maxItems':8,'items':{'type':'object','properties':{
                'start_line':{'type':'integer','minimum':1},'end_line':{'type':'integer','minimum':1},
                'replacement':{'type':'string'}},'required':['start_line','end_line','replacement'],'additionalProperties':False}}},
            'required':['edits'],'additionalProperties':False},num_predict=1800,metadata=metadata)


def apply_line_owner_edit(response: str, specification: dict[str,str]) -> tuple[str,list[str]]:
    """Apply nonoverlapping line edits atomically, then enforce the original owner boundary."""
    source=specification['source'];lines=source.splitlines(keepends=True)
    try:payload=json.loads(response)
    except (ValueError,TypeError):return source,['Line repair requires JSON edits.']
    if not isinstance(payload,dict) or set(payload)!={'edits'} or not isinstance(payload['edits'],list) or not 1<=len(payload['edits'])<=8:
        return source,['Line repair requires 1-8 edits.']
    edits=[]
    for edit in payload['edits']:
        if (not isinstance(edit,dict) or set(edit)!={'start_line','end_line','replacement'}
                or type(edit['start_line']) is not int or type(edit['end_line']) is not int
                or not isinstance(edit['replacement'],str)
                or not 1<=edit['start_line']<=edit['end_line']<=len(lines)):
            return source,['Line edit ranges must stay inside the immutable function snapshot.']
        edits.append(edit)
    edits.sort(key=lambda edit:edit['start_line'])
    if any(first['end_line']>=second['start_line'] for first,second in zip(edits,edits[1:])):
        return source,['Line edits must not overlap.']
    for edit in reversed(edits):
        replacement=edit['replacement']
        if replacement and not replacement.endswith('\n') and edit['end_line']<len(lines):replacement+='\n'
        lines[edit['start_line']-1:edit['end_line']]=[replacement] if replacement else []
    updated=''.join(lines)
    from tech_connector.services.literal_function_repair_service import apply_literal_function_repair
    return apply_literal_function_repair(json.dumps({'edits':[{'old':source,'new':updated}]}),specification)
