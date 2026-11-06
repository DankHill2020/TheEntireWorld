"""Opt-in, model-authored clause accounting in the same source generation call."""
from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from typing import Any


def prepare_owner_checklist(stage: Any, *, local: bool) -> Any:
    """Ask the selected local model to account for clauses before writing code.

    This is generation guidance, never runtime proof or a synthesized solution.
    Literal edit and fixture authoring protocols retain their existing schemas.
    """
    checklist_setting = os.environ.get('TECH_CONNECTOR_OWNER_CHECKLIST')
    metadata = dict(stage.metadata or {})
    canonical = metadata.get('canonical_repair_contract') or {}
    capsule = canonical.get('atomic_owner_capsule_payload') or {}
    capsule_rows = capsule.get('requirements') or []
    try:
        payload = json.loads(stage.user_prompt)
    except (ValueError, TypeError):
        payload = {'task': str(stage.user_prompt or '')}
    payload_rows = (
        payload.get('approved_requirements')
        or payload.get('owner_clauses')
        or payload.get('owner_requirements')
        or []
    )
    fallback_objective = str(
        metadata.get('full_objective') or payload.get('task') or ''
    )
    from tech_connector.services.structural_reasoning_lane_service import (
        classify_structural_reasoning_lane,
    )
    structural_lane = classify_structural_reasoning_lane(
        str(row.get('text') or '') if isinstance(row, dict) else str(row)
        for row in (capsule_rows or payload_rows or [fallback_objective])
    )
    initial_class = bool(
        stage.key == 'class_set_repair'
        and metadata.get('initial_class_contract')
    )
    class_set_owner = stage.key == 'class_set_repair'
    specialized_owner = bool(
        structural_lane
        and (stage.key == 'function_repair' or class_set_owner)
    )
    automatic_structured_owner = bool(
        local
        and (
            (
                stage.key == 'function_repair'
                and metadata.get('deep_local_route')
            )
            or initial_class
            or specialized_owner
        )
    )
    if not local or not (
        checklist_setting == '1'
        or (checklist_setting != '0' and automatic_structured_owner)
    ):
        return stage
    if (
        stage.key not in {'function_repair', 'independent_executable_reference'}
        and not initial_class
        and not specialized_owner
    ):
        return stage
    if stage.metadata.get('literal_function_edit') or stage.metadata.get('line_function_edit'):
        return stage
    if specialized_owner and class_set_owner and structural_lane is not None:
        structural_contract = {
            'lane': structural_lane.name,
            'invariants': list(structural_lane.invariants),
            'transition_contract': list(structural_lane.transition_contract),
            'counterexamples': list(structural_lane.counterexamples),
        }
        return replace(
            stage,
            system_prompt=(
                stage.system_prompt
                + "\nImplement the authoritative structural contract exactly in "
                "the requested raw Python class. Account for every transition "
                "and counterexample privately; return no analysis or tests."
            ),
            user_prompt=(
                str(stage.user_prompt or "")
                + "\n\nAuthoritative structural reasoning contract:\n"
                + json.dumps(structural_contract, ensure_ascii=True)
            ),
            timeout=max(int(stage.timeout or 0), 180),
            no_progress_seconds=max(int(stage.no_progress_seconds or 0), 45),
            metadata={
                **metadata,
                'structural_reasoning_lane': structural_lane.name,
                'structural_counterexamples': list(
                    structural_lane.counterexamples
                ),
            },
        )
    rows = (
        payload.get('approved_requirements')
        if class_set_owner
        else payload.get('owner_clauses')
        or payload.get('owner_requirements')
        or capsule.get('requirements')
    )
    if specialized_owner and not rows and fallback_objective:
        rows = [{'id': 'STRUCTURAL', 'text': fallback_objective}]
    if not isinstance(rows, list) or not rows:
        return stage
    clauses = [{'id': str(r.get('id') or i + 1), 'text': r.get('text', '')}
               if isinstance(r, dict) else {'id': str(i + 1), 'text': str(r)}
               for i, r in enumerate(rows)]
    payload['clause_checklist'] = clauses
    instruction = (
        '\nOUTPUT PROTOCOL OVERRIDE: Return JSON with clause_plan then source. '
        'Privately trace the implementation against EACH clause_checklist entry, then '
        'return clause_plan as the ordered list of every clause id exactly once. '
        'Distinguish allowed inputs '
        'from rejected inputs: may/can/allowed never means reject. Do not invent '
        'extra restrictions. Account for ordering, ownership, iterator consumption, '
        'rounding and exception behavior where requested. Then write source as the '
        'complete Python function implementing ALL of your plan. No Markdown. '
        'For dependency, relationship, scheduling or constraint problems, derive the '
        'complete entity universe (including referenced-only entities), the ready '
        'predicate, the state removed per iteration, a strict progress measure, and '
        'the unresolved terminal state before coding. Ensure every successful path '
        'returns the requested value and every rejected terminal state raises. '
        'Your clause_plan is not proof; the code will be independently executed. '
        'Do not include tests, example expected outputs or claims of passing tests.'
    )
    checklist_items: dict[str, Any] = {'type': 'string'}
    if specialized_owner and structural_lane is not None:
        payload['structural_contract'] = {
            'lane': structural_lane.name,
            'invariants': list(structural_lane.invariants),
            'transition_contract': list(structural_lane.transition_contract),
            'counterexamples': list(structural_lane.counterexamples),
        }
        instruction += (
            '\nSTRUCTURAL REASONING LANE: '
            + structural_lane.name
            + '. Before writing source, account for these invariants: '
            + ' | '.join(structural_lane.invariants)
            + ' Deterministically challenge the design with these cases: '
            + ' | '.join(structural_lane.counterexamples)
            + '. Implement the structural_contract transition_contract exactly; '
            'do not substitute a reverse relation, truthiness shortcut, or '
            'collection-length identity. Return clause_plan as one object per '
            'clause with exact id and a '
            'concise implementation mechanism naming the state, predicate or '
            'transition, and observable outcome. Do not return test code.'
        )
        checklist_items = {
            'type': 'object',
            'properties': {
                'id': {'type': 'string'},
                'implementation': {
                    'type': 'string',
                    'minLength': 8,
                    'maxLength': 220,
                },
            },
            'required': ['id', 'implementation'],
            'additionalProperties': False,
        }
    if initial_class:
        instruction=instruction.replace('complete Python function', 'complete approved Python class plus any required standard-library imports')
        instruction=instruction.replace('Then write source as the', 'For every method preserve the approved interface and shared state invariants. Then write source as the')
    checklist_budget = min(3000, 1600 + 80 * len(clauses))
    return replace(stage, system_prompt=stage.system_prompt + instruction,
                   user_prompt=json.dumps(payload),
                   num_predict=max(stage.num_predict, checklist_budget),
                   timeout=(
                       max(int(stage.timeout or 0), 180)
                       if specialized_owner else stage.timeout
                   ),
                   no_progress_seconds=(
                       max(int(stage.no_progress_seconds or 0), 45)
                       if specialized_owner else stage.no_progress_seconds
                   ),
                   response_format={'type': 'object', 'properties': {
                       'clause_plan': {
                           'type': 'array',
                           'items': checklist_items,
                       },
                       'source': {'type': 'string'}},
                       'required': ['clause_plan', 'source'], 'additionalProperties': False},
                   metadata={
                       **metadata,
                       'owner_checklist_ids': [r['id'] for r in clauses],
                       'structural_reasoning_lane': (
                           structural_lane.name if specialized_owner else ''
                       ),
                       'structural_counterexamples': (
                           list(structural_lane.counterexamples)
                           if specialized_owner and structural_lane is not None
                           else []
                       ),
                   })


def unpack_owner_checklist(response: str, ids: list[str]) -> tuple[str, list[Any]]:
    """Extract source and recognized advisory clause-accounting telemetry."""
    payload = json.loads(response)
    if not isinstance(payload, dict) or set(payload) != {'clause_plan', 'source'}:
        raise ValueError('Owner checklist requires clause_plan and source.')
    plan = payload['clause_plan']
    if (not isinstance(plan, list) or not isinstance(payload['source'], str)
            or not payload['source'].strip()):
        raise ValueError('Owner checklist must contain a plan array and source.')
    if plan and all(isinstance(row, dict) for row in plan):
        if any(
            set(row) != {'id', 'implementation'}
            or not isinstance(row['id'], str)
            or not isinstance(row['implementation'], str)
            or not row['implementation'].strip()
            for row in plan
        ):
            raise ValueError('Legacy owner checklist rows are malformed.')
        if (
            len(plan) != len(ids)
            or len({row['id'] for row in plan}) != len(plan)
            or {row['id'] for row in plan} != set(ids)
        ):
            raise ValueError('Legacy owner checklist must account for every clause.')
        by_id = {row['id']: row for row in plan}
        return payload['source'], [by_id[identifier] for identifier in ids]
    recognized: list[str] = []
    allowed = set(ids)
    for row in plan:
        for identifier in re.findall(r'\b[A-Za-z]+\d+\b', str(row)):
            if identifier in allowed and identifier not in recognized:
                recognized.append(identifier)
    return payload['source'], recognized
