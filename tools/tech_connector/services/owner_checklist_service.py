"""Opt-in, model-authored clause accounting in the same source generation call."""
from __future__ import annotations

import json
import os
from dataclasses import replace
from typing import Any


def prepare_owner_checklist(stage: Any, *, local: bool) -> Any:
    """Ask the selected local model to account for clauses before writing code.

    This is generation guidance, never runtime proof or a synthesized solution.
    Literal edit and fixture authoring protocols retain their existing schemas.
    """
    if not local or os.environ.get('TECH_CONNECTOR_OWNER_CHECKLIST') != '1':
        return stage
    initial_class = bool(stage.key == 'class_set_repair' and stage.metadata.get('initial_class_contract'))
    if stage.key not in {'function_repair', 'independent_executable_reference'} and not initial_class:
        return stage
    if stage.metadata.get('literal_function_edit') or stage.metadata.get('line_function_edit'):
        return stage
    try:
        payload = json.loads(stage.user_prompt)
    except (ValueError, TypeError):
        return stage
    rows = payload.get('approved_requirements') if initial_class else payload.get('owner_clauses') or payload.get('owner_requirements')
    if not isinstance(rows, list) or not rows:
        return stage
    clauses = [{'id': str(r.get('id') or i + 1), 'text': r.get('text', '')}
               if isinstance(r, dict) else {'id': str(i + 1), 'text': str(r)}
               for i, r in enumerate(rows)]
    payload['clause_checklist'] = clauses
    instruction = (
        '\nOUTPUT PROTOCOL OVERRIDE: Return JSON with clause_plan then source. '
        'For EACH clause_checklist entry, copy its id and state how your function will '
        'satisfy that exact clause in one brief sentence. Distinguish allowed inputs '
        'from rejected inputs: may/can/allowed never means reject. Do not invent '
        'extra restrictions. Account for ordering, ownership, iterator consumption, '
        'rounding and exception behavior where requested. Then write source as the '
        'complete Python function implementing ALL of your plan. No Markdown. '
        'Your clause_plan is not proof; the code will be independently executed. '
        'Do not include tests, example expected outputs or claims of passing tests.'
    )
    if initial_class:
        instruction=instruction.replace('complete Python function', 'complete approved Python class plus any required standard-library imports')
        instruction=instruction.replace('Then write source as the', 'For every method preserve the approved interface and shared state invariants. Then write source as the')
    return replace(stage, system_prompt=stage.system_prompt + instruction,
                   user_prompt=json.dumps(payload), num_predict=max(stage.num_predict, 2400),
                   response_format={'type': 'object', 'properties': {
                       'clause_plan': {'type': 'array', 'items': {'type': 'object',
                           'properties': {'id': {'type': 'string'}, 'implementation': {'type': 'string'}},
                           'required': ['id', 'implementation'], 'additionalProperties': False}},
                       'source': {'type': 'string'}},
                       'required': ['clause_plan', 'source'], 'additionalProperties': False},
                   metadata={**stage.metadata, 'owner_checklist_ids': [r['id'] for r in clauses]})


def unpack_owner_checklist(response: str, ids: list[str]) -> tuple[str, list[dict[str, str]]]:
    """Extract model source after validating only the accounting envelope shape."""
    payload = json.loads(response)
    if not isinstance(payload, dict) or set(payload) != {'clause_plan', 'source'}:
        raise ValueError('Owner checklist requires clause_plan and source.')
    plan = payload['clause_plan']
    if (not isinstance(plan, list) or any(not isinstance(r, dict)
            or set(r) != {'id', 'implementation'} or not isinstance(r['id'], str)
            or not isinstance(r['implementation'], str) or not r['implementation'].strip() for r in plan)
            or len(plan)!=len(ids) or len({r['id'] for r in plan})!=len(plan) or set(r['id'] for r in plan)!=set(ids) or not isinstance(payload['source'], str)
            or not payload['source'].strip()):
        raise ValueError('Owner checklist must account for every clause once in order.')
    by_id={row['id']:row for row in plan}
    return payload['source'], [by_id[identifier] for identifier in ids]
