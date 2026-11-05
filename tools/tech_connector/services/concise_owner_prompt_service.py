"""Opt-in owner-only prompts retaining the complete approved contract."""
from __future__ import annotations
import json
import os
from dataclasses import replace
from typing import Any


def concise_contract_stage(stage: Any) -> Any:
    """Remove duplicate whole-project instructions, not owned requirements or evidence."""
    if os.environ.get('TECH_CONNECTOR_CONCISE_OWNER_PROMPT')!='1':return stage
    if os.environ.get('TECH_CONNECTOR_RUNTIME_OWNER_CONTEXT')=='1':
        from tech_connector.services.runtime_owner_context_service import prepare_runtime_owner_context
        stage=prepare_runtime_owner_context(stage)
    if not ((stage.metadata or {}).get('contract_first_owner') or stage.key=='independent_executable_reference'):return stage
    try:payload=json.loads(stage.user_prompt)
    except (ValueError,TypeError):return stage
    reference=stage.key=='independent_executable_reference'
    clauses=payload.get('owner_requirements' if reference else 'owner_clauses')
    if not clauses:return stage
    from tech_connector.services.runtime_api_evidence_service import runtime_api_evidence
    payload['runtime_evidence'] = runtime_api_evidence(' '.join(str(r.get('text') or '') if isinstance(r,dict) else str(r) for r in clauses))
    # Keep every clause and all dependency/signature/rejection evidence verbatim.
    # Only the duplicate whole-project request and broken owner body are removed.
    payload.pop('original_request',None)
    payload.pop('original_pre_edit_owner',None)
    from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
    texts=[str(row.get('text') or '') if isinstance(row,dict) else str(row) for row in clauses]
    texts.extend(payload.get('shared_input_validation_clauses') or [])
    system=(
        'Write exactly one complete Python function for this owner. Implement EVERY supplied owner clause. '
        'The requested signature is authoritative when changing the old API; other public interfaces are evidence for dependencies. '
        'Return raw Python, without Markdown or explanations. Use the exact named exceptions, including for invalid types. '
        'An explicit integer domain excluding bool requires type(value) is int or a separate bool rejection. '
        'Validate shared initial scalars before iteration, including empty input. '
        'Preserve input ownership and iterator consumption as requested. '
        'Resolve every supplied source finding without changing unrelated correct behavior. ')
    from tech_connector.services.input_contract_composition_service import input_contract_composition_guidance
    system += input_contract_composition_guidance(texts)
    if reference:
        system+=('This is an independent disposable reference. You have no candidate body or outputs. '
            'Use already-defined reference helpers by their supplied names; never import project modules. '
            'Use only Python builtins and typing, collections, copy, itertools, functools, math, re, fractions, decimal or pathlib (path metadata only). '
            'No examples, docstrings, file contents, filesystem mutation, network access or dynamic execution. ')
    else:
        system+=('Retain the public name and requested defaults. Add requested annotations and useful docstrings. '
            'Use supplied verified project imports, module symbols and helper interfaces. No sibling definitions. '
            'A required Python standard-library capability may be imported locally inside the owner; never invent an external or project API. '
            'Honor protocol types such as Mapping, Iterable and Callable; do not narrow them to dict, list or a specific concrete class. '
            'Materialize single-pass iterators once when later validation and computation both need their contents. ')
    if (stage.metadata or {}).get('runtime_owner_context'):
        system += 'An advisory_repair_plan, when supplied, is the earlier diagnosis for this exact failure. Apply corroborated diagnosis while keeping original clauses authoritative; do not retain the diagnosed defect merely because it appears in current source. The current_owner_source and runtime_validation_errors are concrete repair evidence. Correct the exact observed failure while preserving every owner clause. Consume the helper return shape as evidenced; do not convert it unless an owner clause requests that transformation. '
    if reference and stage.response_format:
        system=system.replace('Return raw Python, without Markdown or explanations.', 'Return JSON with only source, without Markdown or explanations.')
    if os.environ.get('TECH_CONNECTOR_OWNER_LAST_CONTEXT') == '1':
        # Keep identical evidence and clauses; make the edit boundary the most
        # recent context instead of ending with a collaborator's implementation clauses.
        owner_keys = ('owner', 'required_signature', 'owner_requirements' if reference else 'owner_clauses')
        payload = {**{key:value for key,value in payload.items() if key not in owner_keys},
                   **{key:payload[key] for key in owner_keys if key in payload}}
        exact_owner = str(payload.get('required_signature') or payload.get('owner') or (stage.metadata or {}).get('symbol') or '')
        system += '\nFinal output boundary: ' + exact_owner + '. Return only this definition. Existing collaborator definitions are read-only evidence and must not be emitted. '
    return replace(stage,system_prompt=system+'\n'+_algorithmic_repair_guidance(texts,include_documentation=not reference),
        user_prompt=json.dumps(payload),metadata={**stage.metadata,'concise_owner_contract':True})
