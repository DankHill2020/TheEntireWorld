"""Review independent references against original contracts without candidate evidence."""
from __future__ import annotations
import ast,json
from dataclasses import replace
from typing import Any,Callable


def review_reference_contract(stage: Any, source: str, files: list[tuple[str,str,str]], owner: str,
                              requirements: list[str], query: Callable, selected_model: str,
                              settings: dict[str,Any], timeout: int) -> tuple[str,list[str],dict[str,Any]]:
    """Blindly review a reference before candidate execution can influence repairs.

    :param stage: Original reference-writing stage containing only request and interfaces.
    :param source: Independently generated reference code to review.
    :param files: Public source interfaces used only for structural validation.
    :param owner: Exact reference callable name.
    :param requirements: Original owner clauses.
    :param query: Existing provider-locked model query.
    :param selected_model: Existing reference route; cloud/local choice is preserved.
    :param settings: Current request settings.
    :param timeout: Existing model call ceiling.
    :return: Validated reference, findings and actual review timing.
    """
    from tech_connector.services.executable_reference_service import parse_reference
    payload=json.loads(stage.user_prompt)
    payload.pop('original_pre_edit_owner',None)
    from tech_connector.services.reference_interface_service import annotation_free_interfaces
    payload['public_interfaces']=annotation_free_interfaces(payload.get('public_interfaces') or [])
    payload['reference_source']=source
    from tech_connector.services.reference_interface_service import reference_signature_audit
    payload['signature_audit']=reference_signature_audit(source,files,owner)
    from tech_connector.services.iterator_binding_audit_service import iterator_binding_audit, GUIDANCE
    payload['iterator_binding_audit']=iterator_binding_audit(source,owner)
    from tech_connector.services.input_contract_composition_service import input_contract_composition_guidance
    GUIDANCE += input_contract_composition_guidance(requirements)
    import os
    if os.environ.get('TECH_CONNECTOR_CONCISE_OWNER_PROMPT')=='1':payload.pop('original_request',None)
    review=replace(stage,key='independent_reference_contract_review',label='Reviewing independent reference contract',
        system_prompt=(GUIDANCE + 'Review ONLY this independently generated reference against the original request and owner requirements. '
            'No candidate implementation, candidate outputs, tests or hidden graders are available. '
            'The deterministic signature_audit compares exact parameter names, kinds and defaults, ignoring annotations. '
            'When it verifies a matching shape, do not invent a parameter-shape violation. Return annotation spelling is not reference runtime behavior. '
            'Return JSON with issues (specific contract violations) and source (corrected code for this one callable). '
            'If correct, return issues=[] and source="". Do not rewrite correct code merely for style. '
            'Inspect the exact reference_source, not a remembered version. Type annotations and documentation '
            'are not runtime behavior; do not claim their spelling differs without checking the supplied source. '
            'Any nonempty issues verdict MUST include complete corrected source for the exact named owner. '
            'Check both missing required rejection AND unrequested rejection: every runtime type guard must be grounded in an explicit requirement for THAT exact field. A numeric position or count does not constrain an identifier or payload to integer. Promised valid-input types alone do not require runtime checks. '
            'Check all rejection conditions, iterator consumption, input ownership, ordering and exact return shape. '
            'Per-item output has exactly one element per input item unless the original request explicitly asks for an initial seed. '
            'A validation-only helper call must not add an output element. '
            'For reachable-cycle rejection distinguish active path nodes from fully completed nodes; a shared dependency is not a cycle. '
            'Retain missing-leaf behavior and ignore unreachable cycles when requested. '
            'If fixing a violation, implement the COMPLETE original contract, retain the exact callable/signature, '
            'use only allowed standard-library operations and already-declared reference helpers, and never invent new project APIs.'),
        user_prompt=json.dumps(payload),response_format={'type':'object','properties':{
            'issues':{'type':'array','items':{'type':'string'}},'source':{'type':'string'}},
            'required':['issues','source'],'additionalProperties':False},num_predict=2400,
        metadata={'candidate_body_excluded':True,'candidate_outputs_excluded':True,'disable_thinking':True})
    verdict_only = os.environ.get('TECH_CONNECTOR_REFERENCE_VERDICT_ONLY') == '1'
    if verdict_only:
        instructions=review.system_prompt
        instructions=instructions.replace('Return JSON with issues (specific contract violations) and source (corrected code for this one callable). ',
            'Return JSON with only issues: specific contract violations found in the supplied reference. ')
        instructions=instructions.replace('If correct, return issues=[] and source="". Do not rewrite correct code merely for style. ',
            'If correct, return issues=[]. Do not output code, source, edits or stylistic preferences. ')
        instructions=instructions.replace('Any nonempty issues verdict MUST include complete corrected source for the exact named owner. ',
            'Name each actual runtime violation precisely; a separate scoped repair handles supported findings. ')
        review=replace(review,system_prompt=instructions,
            response_format={'type':'object','properties':{'issues':{'type':'array','items':{'type':'string'}}},
                'required':['issues'],'additionalProperties':False},num_predict=600,
            metadata={**review.metadata,'reference_verdict_only':True})
    response,timing=query(review,selected_model=selected_model,settings=settings,timeout=timeout)
    timing.update(stage='independent_reference_contract_review',owner=owner,verdict_only=verdict_only)
    try:answer=json.loads(response)
    except (ValueError,TypeError):return source,['Independent reference review returned invalid JSON.'],timing
    if verdict_only:
        if not isinstance(answer,dict) or set(answer)!={'issues'}:
            return source,['Reference verdict-only review returned an invalid shape.'],timing
        answer={**answer,'source':''}
    if not isinstance(answer,dict) or set(answer)!={'issues','source'} or not isinstance(answer['issues'],list) or not all(isinstance(issue,str) for issue in answer['issues']) or not isinstance(answer['source'],str):
        return source,['Independent reference review returned an invalid contract verdict.'],timing
    timing['reference_review_issues']=answer['issues']
    if not answer['issues']:
        if answer['source'].strip():
            try:equal=ast.dump(ast.parse(answer['source']),include_attributes=False)==ast.dump(ast.parse(source),include_attributes=False)
            except SyntaxError:equal=False
            if not equal:
                from tech_connector.services.reference_diagnostic_edit_service import differs_only_in_unconstrained_diagnostics
                if differs_only_in_unconstrained_diagnostics(source,answer['source'],requirements):
                    timing['ignored_unconstrained_diagnostic_echo']=True
                else:
                    return source,['Reference review proposed a behavioral rewrite without identifying a contract violation.'],timing
        return source,[],timing
    if not answer['source'].strip():
        resolution=replace(review,key='independent_reference_review_resolution',
            label='Resolving unsupported reference-review findings',
            system_prompt=(GUIDANCE + 'Reconcile the earlier review with this EXACT independent reference. '
                'Return JSON with issues and edits. Withdraw unsupported findings using issues=[] and edits=[]. '
                'If a real violation remains, name it precisely in issues and supply literal old/new source edits. '
                'Each old snippet must match exactly once in reference_source. Preserve all correct runtime behavior. '
                'Do not change code merely for annotation spelling or documentation. '
                'Never invent evidence, project APIs, candidate outputs or expected test results.'),
            user_prompt=json.dumps({**payload,'earlier_review_issues':answer['issues']}),
            response_format={'type':'object','properties':{
                'issues':{'type':'array','items':{'type':'string'}},
                'edits':{'type':'array','maxItems':6,'items':{'type':'object','properties':{
                    'old':{'type':'string','minLength':1},'new':{'type':'string'}},
                    'required':['old','new'],'additionalProperties':False}}},
                'required':['issues','edits'],'additionalProperties':False},num_predict=1600)
        resolved,extra=query(resolution,selected_model=selected_model,settings=settings,timeout=timeout)
        extra.update(stage='independent_reference_review_resolution',owner=owner)
        timing['additional_timings']=[extra]
        try:verdict=json.loads(resolved)
        except (ValueError,TypeError):return source,['Reference review resolution returned invalid JSON.'],timing
        if (not isinstance(verdict,dict) or set(verdict)!={'issues','edits'}
                or not isinstance(verdict['issues'],list) or not all(isinstance(x,str) for x in verdict['issues'])
                or not isinstance(verdict['edits'],list)):
            return source,['Reference review resolution returned an invalid verdict.'],timing
        extra['resolved_review_issues']=verdict['issues']
        if not verdict['issues']:
            if verdict['edits']:return source,['Reference resolution proposed edits without a contract violation.'],timing
            return source,[],timing
        from tech_connector.services.literal_source_edit_service import apply_literal_source_edits
        corrected,errors=apply_literal_source_edits(source,json.dumps({'edits':verdict['edits']}))
        if errors:return source,errors,timing
        answer['source']=corrected
    replacement,errors=parse_reference(json.dumps({'source':answer['source']}),files,owner,requirements)
    timing['reviewed_reference_source']=replacement
    return (replacement if not errors else source),errors,timing
