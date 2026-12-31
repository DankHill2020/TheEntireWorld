"""Optional model-written complete class implementation before proof authoring."""
from __future__ import annotations
import ast
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

def generate_initial_class(files: list[tuple[str,str,str]], plan: dict,
                           prompt: str, query_stage: Callable[...,Any],
                           selected_model: str, settings: dict, timeout: int
                           ) -> tuple[list[tuple[str,str,str]], list[dict], list[str]]:
    """Ask the selected model to implement one already approved class coherently.

    :param files: Current source overlays; never written here.
    :param plan: Approved owner boundaries and original requirements.
    :param prompt: Original request, with no evaluator or expected outputs.
    :param query_stage: Existing official routed model query function.
    :param selected_model: Explicit current model route.
    :param settings: Existing provider settings; no route changes.
    :param timeout: Existing per-call ceiling, never extended.
    :return: Scoped proposed files, measured calls and structural rejection errors.
    """
    from tech_connector.services.project_edit.repair.prompts import build_project_edit_class_set_repair_stage
    from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_class_set_repair
    chunks=[c for c in plan.get('chunks') or [] if c.get('kind')=='class']
    if len(chunks)!=1:
        return files,[],[]
    chunk=chunks[0];path=str(chunk.get('path') or '');owner=str(chunk.get('owner') or '')
    records=[r for r in files if Path(r[0]).resolve()==Path(path).resolve()]
    if not owner or len(records)!=1:
        return files,[],[]
    try:
        matches=[n for n in ast.parse(records[0][2]).body if isinstance(n,ast.ClassDef) and n.name==owner]
    except SyntaxError:
        return files,[],[]
    if len(matches)!=1:
        return files,[],[]
    stage=build_project_edit_class_set_repair_stage(files,class_targets=[(path,owner)],
        objective=prompt,approved_contract=json.dumps(chunk),
        validation_errors=['Implement the approved class behavior before writing tests; current source is a starting point, not an oracle.'])
    stage=replace(stage,num_predict=4096,num_ctx=8192,
        system_prompt=('Return only a complete Python class and any required standard-library imports. '
            'Implement the ENTIRE original class contract, including constructor, all public methods, '
            'shared representation, validation and synchronization. Preserve the approved API. '
            'Prefer standard-library primitives when sufficient; do not invent stronger requirements. '
            'No JSON, Markdown, explanations, ellipses or unfinished methods. '
            'Use concise useful :param and :return: docstrings and supported complete type hints.'),
        user_prompt=json.dumps({'original_request':prompt,'approved_owner':owner,
            'approved_requirements':chunk.get('requirements') or [],
            'approved_interface':chunk.get('declaration_contract') or {},
            'current_class':ast.unparse(matches[0])}),
        metadata={**stage.metadata,'complete_source_budget':True,'disable_thinking':True,'initial_class_contract':True})
    response,timing=query_stage(stage,selected_model=selected_model,settings=settings,timeout=timeout)
    timing.update(stage='contract_first_class_generation',owner=owner)
    proposed,errors=apply_project_edit_generated_class_set_repair(files,
        class_targets=[(path,owner)],replacement_response=response)
    timing['source_rejections']=errors
    return (files if errors else proposed),[timing],errors
