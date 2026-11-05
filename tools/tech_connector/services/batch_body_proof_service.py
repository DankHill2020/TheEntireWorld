"""Batch model-authored test bodies while retaining exact clause ownership."""
from __future__ import annotations
import ast
import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage


def body_batches(rows: list[dict[str, Any]], maximum: int = 12) -> list[list[dict[str, Any]]]:
    """Group one owner's exact test methods without merging requirement identities.

    :param rows: Authoritative runtime proof obligations.
    :param maximum: Maximum distinct test methods in one model call.
    :return: Batches retaining every original row and test name.
    """
    owners: dict[tuple, dict[str, list[dict[str, Any]]]] = {}
    for row in rows:
        key=tuple((str(owner.get('path') or ''), str(owner.get('callable_name') or owner.get('symbol') or ''))
                  for owner in row.get('production_owners') or [])
        owners.setdefault(key,{}).setdefault(str(row.get('test_name') or ''),[]).append(row)
    result=[]
    for groups in owners.values():
        methods=list(groups.values())
        for start in range(0,len(methods),max(1,maximum)):
            result.append([row for group in methods[start:start+max(1,maximum)] for row in group])
    return result


def build_body_batch_stage(stage: ProjectEditPromptStage, files: list[tuple[str,str,str]],
                           project_root: str, request: str, reference: str) -> ProjectEditPromptStage | None:
    """Request one independently scoped executable body per original test method.

    :param stage: Existing stage with exact approved behavior rows.
    :param files: Source interfaces; implementation bodies are not sent to the writer.
    :param project_root: Verified root used to resolve import paths.
    :param request: Unmodified original request, including global preconditions.
    :param reference: Independently authored executable reference.
    :return: Schema-bound stage, or None for unsupported owners.
    """
    rows=stage.metadata.get('behavior_rows') or []
    specifications={};entries={}
    ordered=sorted(rows,key=lambda row:[(1,int(token)) if token.isdigit() else (0,token.casefold())
        for token in re.split(r'(\d+)',str(row.get('requirement_id') or row.get('behavior_id') or ''))])
    for row in ordered:
        owners=row.get('production_owners') or [];execution=row.get('owner_execution') or {}
        if len(owners)!=1 or execution.get('class_name'):return None
        owner=str(owners[0].get('callable_name') or owners[0].get('symbol') or '')
        path=Path(str(owners[0].get('path') or ''))
        if not path.is_absolute():path=Path(project_root)/path
        matches=[]
        for file_path,_before,source in files:
            actual=Path(file_path)
            if not actual.is_absolute():actual=Path(project_root)/actual
            if actual.resolve()!=path.resolve():continue
            matches.extend(node for node in ast.parse(source).body if isinstance(node,ast.FunctionDef) and node.name==owner)
        if len(matches)!=1:return None
        try:module='.'.join(path.resolve().relative_to(Path(project_root).resolve()).with_suffix('').parts)
        except ValueError:return None
        name=str(row.get('test_name') or '')
        if not name:return None
        specifications.setdefault(name,{'module':module,'owner':owner,'test_name':name,'reference_source':reference})
        entry=entries.setdefault(name,{'test_name':name,'target_signature':'target('+ast.unparse(matches[0].args)+')',
            'requirements':[],'explicit_rejection_parameters':execution.get('explicit_rejection_parameters') or [],
            'collaborator_bindings':execution.get('collaborator_bindings') or []})
        entry['requirements'].append({'id':row.get('behavior_id'),'text':row.get('requirement_text') or row.get('operation')})
    if not specifications:return None
    names=list(specifications)
    return replace(stage,system_prompt=(
        'BATCH TEST BODY PROTOCOL. Return JSON with exactly bodies: a mapping from each required test_name '
        'to a string of executable Python statements for that test method. Every required key must be present. '
        'The framework supplies self (unittest), target (the real callable for THAT entry), deepcopy, patch, call, Mock and MagicMock. '
        'No functions, classes, main guards, descriptions or assertion strings inside the bodies. '
        'For each entry prove ALL of its requirements, and ONLY those requirements. Use the whole request '
        'to satisfy global preconditions for every fixture. Other entries cover the other clauses. '
        'Use explicit_rejection_parameters to keep named parameters distinct. Positive calls must satisfy '
        'every global rule. A rejection call violates only its named condition, with every other input valid. '
        'Exercise every explicitly enumerated accepted value and invalid boundary in the bound requirement. '
        'Invoke target with concrete local fixtures, retain its result and make direct observable assertions. '
        'Do not mock target. Derive expectations from the request, never from production outputs. '
        'Use exact requested exception types without message matching. Snapshot inputs for nonmutation; '
        'check identity when a fresh object is required. Standard library imports may be local only if needed.'),
        user_prompt=json.dumps({'original_request':request,'tests':list(entries.values())}),
        response_format={'type':'object','properties':{'bodies':{'type':'object',
            'properties':{name:{'type':'string','minLength':1} for name in names},
            'required':names,'additionalProperties':False}},'required':['bodies'],'additionalProperties':False},
        num_ctx=8192,num_predict=min(6000,400+260*len(names)),
        metadata={**stage.metadata,'batch_body_proofs':specifications,'proof_authoring_focus':''})


def scaffold_body_batch(response: str, specifications: dict[str, dict[str, Any]]) -> str:
    """Add ownership scaffolding to model bodies; assertions remain model-authored.

    :param response: Model JSON containing every required body.
    :param specifications: Verified import, owner, reference and exact method names.
    :return: Executable combined module or an explicit protocol error.
    """
    from tech_connector.services.single_body_proof_service import scaffold_test_body
    from tech_connector.services.project_edit_workflow_part_06 import _merge_ephemeral_harness_sources
    try:payload=json.loads(response)
    except (ValueError,TypeError):return '__TECH_CONNECTOR_PROOF_ERROR__: Return the schema JSON with executable bodies.'
    bodies=payload.get('bodies') if isinstance(payload,dict) and set(payload)=={'bodies'} else None
    if not isinstance(bodies,dict) or set(bodies)!=set(specifications) or not all(isinstance(body,str) and body.strip() for body in bodies.values()):
        return '__TECH_CONNECTOR_PROOF_ERROR__: bodies must contain every exact required test_name, with nonempty Python statements.'
    sources=[scaffold_test_body(json.dumps({'body':bodies[name]}),**specification) for name,specification in specifications.items()]
    if len(sources)==1:return sources[0]
    try:return _merge_ephemeral_harness_sources(sources)
    except SyntaxError:return '__TECH_CONNECTOR_PROOF_ERROR__: A test body contains invalid Python; correct the bodies without dropping required keys.'
