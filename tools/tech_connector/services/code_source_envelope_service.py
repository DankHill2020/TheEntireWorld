"""Opt-in final-code transport for local owner generation."""
from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from typing import Any


def prepare_code_source_envelope(stage: Any, *, local: bool) -> Any:
    """Reserve a complete source budget and request only the final implementation."""
    if not local or os.environ.get('TECH_CONNECTOR_CODE_SOURCE_ENVELOPE') != '1':
        return stage
    if stage.key not in {'function_repair', 'independent_executable_reference', 'independent_reference_repair'}:
        return stage
    if any(stage.metadata.get(k) for k in ('literal_function_edit', 'line_function_edit', 'owner_checklist_ids')):
        return stage
    if stage.response_format and 'edits' in stage.response_format.get('properties', {}):
        return stage
    raw_source = os.environ.get('TECH_CONNECTOR_RAW_OWNER_SOURCE') == '1'
    reference = stage.key in {'independent_executable_reference', 'independent_reference_repair'}
    transport = ('Return only the final complete raw Python function. No JSON wrapper or Markdown. '
                 if raw_source else 'Return JSON with exactly source, containing only the final complete Python function. ')
    reference_note = ('This disposable reference implements runtime behavior only; production documentation and annotation clauses '
        'are enforced on production separately. Do not include docstrings, type annotations or explanatory comments here. '
        if reference else 'Use concise docstrings: one summary sentence and one short line per requested field; do not duplicate Args/Returns sections. ')
    return replace(stage, system_prompt=stage.system_prompt + (
        '\nFINAL SOURCE TRANSPORT: ' + transport + reference_note + 'Do not include exploratory comments, '
        'mathematical derivations, worked examples, alternative implementations or '
        'scratch work in the source. Keep requested docstrings concise and useful. '
        'Preserve the exact required parameter names, kinds and defaults; never add '
        'ellipsis or None defaults that are not in the required signature. '
        f'Target Python {sys.version_info.major}.{sys.version_info.minor}; use annotations supported by that runtime. '
        'Implement all supplied requirements; the source will be executed and checked.'),
        response_format=None if raw_source else {'type': 'object', 'properties': {'source': {'type': 'string', 'minLength': 1}},
                         'required': ['source'], 'additionalProperties': False},
        num_predict=max(stage.num_predict, 4096),
        metadata={**stage.metadata, 'final_source_envelope': not raw_source, 'complete_source_budget': True})


def unpack_code_source_envelope(response: str) -> str:
    """Extract source without treating a model's explanation as a successful edit."""
    payload = json.loads(response)
    if (not isinstance(payload, dict) or set(payload) != {'source'}
            or not isinstance(payload['source'], str) or not payload['source'].strip()):
        raise ValueError('Final code response requires exactly one nonempty source string.')
    source = payload['source']
    if os.environ.get('TECH_CONNECTOR_SOURCE_LAYOUT_NORMALIZATION', '1') == '1':
        from tech_connector.services.model_source_transport_service import normalize_model_source_layout
        source = normalize_model_source_layout(source)
    return source

