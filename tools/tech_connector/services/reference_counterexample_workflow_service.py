"""Bound oracle repair independently of production, retaining all verified obligations."""
from __future__ import annotations
import ast,json,os,traceback
from dataclasses import replace
from typing import Any,Callable

def try_reference_counterexample_repair(workflow: Any, query: Callable[...,Any], selected_model: str) -> bool:
    """Try at most one candidate-blind adjudication per oracle owner per request.

    :param workflow: Active local proof workflow; production overlays stay unchanged.
    :param query: Existing routed model stage executor.
    :param selected_model: Existing proof model, without changing provider policy.
    :return: True only if the repaired oracle passes the disputed and all accepted proofs.
    """
    if os.environ.get('TECH_CONNECTOR_REFERENCE_COUNTEREXAMPLE_REPAIR')!='1':return False
    if os.environ.get('TECH_CONNECTOR_ADJUDICATED_REFERENCE_REPAIR')=='1':
        from tech_connector.services.adjudicated_reference_repair_service import try_adjudicated_reference_repair
        return try_adjudicated_reference_repair(workflow,query,selected_model)
    errors=list(workflow.batch_errors)
    if not errors or not all(str(error).startswith('Independent reference fixture preflight:') for error in errors):return False
    specifications=(workflow.batch_stage.metadata or {}).get('fixture_probe_proofs') or {}
    owners={str(spec.get('owner') or '') for spec in specifications.values()}
    if len(owners)!=1 or not next(iter(owners),''):return False
    owner=next(iter(owners));attempted=getattr(workflow,'_reference_counterexample_attempted',None)
    if attempted is None:attempted=set();workflow._reference_counterexample_attempted=attempted
    if owner in attempted:return False
    chunks=[c for c in workflow.implementation_plan.get('chunks') or [] if c.get('kind')=='function' and c.get('owner')==owner]
    if len(chunks)!=1:return False
    requirements=[str(row.get('text') or '') for row in chunks[0].get('requirements') or []]
    if not requirements:return False
    attempted.add(owner)
    from tech_connector.services.reference_counterexample_service import build_counterexample_review,build_counterexample_regeneration,apply_counterexample_verdict,replace_embedded_reference
    from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _preflight_behavior_capsule
    before=workflow.independent_reference_source
    try:
        reason='An independently generated reference and model-selected test disagree. Reimplement solely from the original request; do not assume the test expectation is correct.'
        diagnostic=json.dumps({'model_selected_fixtures':json.loads(workflow.batch_authoring_body),'reference_only_failures':[error[error.find('{'):] if '{' in error else error for error in errors]})
        stage=build_counterexample_regeneration(before,owner,requirements,workflow.prompt,reason+'\n'+diagnostic)
        generated,timing=query(stage,selected_model=selected_model,settings=workflow.settings,timeout=workflow.timeout)
        try:source_answer=json.loads(generated)
        except ValueError:
            from tech_connector.services.executable_reference_service import parse_reference
            regenerated,source_errors=parse_reference(generated,workflow.generated_files,owner,requirements)
            if source_errors:raise ValueError(' | '.join(source_errors))
            source_answer={'source':regenerated}
        if isinstance(source_answer,dict) and set(source_answer)=={'edits'}:
            source_answer={'decision':'reference','reason':reason,**source_answer}
            generated=json.dumps(source_answer)
        if isinstance(source_answer,dict) and set(source_answer)=={'source'}:
            response=json.dumps({'decision':'reference_implementation','reason':reason,'source':source_answer['source']})
        else:
            response=generated  # Existing literal-edit protocol remains accepted for injected executors.
        after,decision,reason,rejections=apply_counterexample_verdict(response,before,owner,workflow.generated_files,requirements)
        timing.update(stage=timing.get('stage','independent_reference_counterexample'),owner=owner,decision=decision,review_reason=reason,source_errors=rejections)
        workflow.timings.append(timing)
        if rejections or decision!='reference' or after==before:
            workflow.batch_errors=[*errors,'Candidate-blind reference review: '+(' | '.join(rejections) if rejections else reason or 'No supported repair.')]
            return False
        current=replace_embedded_reference(workflow.batch_source,before,after)
        validation=_preflight_behavior_capsule(current,workflow.batch,workflow.generated_files,request_prompt=workflow.prompt,project_root=workflow.root)
        accepted=[]
        for proof in workflow.accepted_harness_sources:
            rewritten=replace_embedded_reference(proof,before,after)
            names={n.name for n in ast.walk(ast.parse(rewritten)) if isinstance(n,ast.FunctionDef) and n.name.startswith('test_')}
            rows=[row for row in workflow.runtime_behavior_rows if str(row.get('test_name') or '') in names]
            if not rows:validation.append('Cannot revalidate an earlier proof without its original contract binding.');break
            validation.extend(_preflight_behavior_capsule(rewritten,rows,workflow.generated_files,request_prompt=workflow.prompt,project_root=workflow.root))
            accepted.append(rewritten)
        timing['revalidation_errors']=validation
        if validation:
            workflow.batch_errors=[*errors,'Candidate-blind oracle proposal failed current or previously verified proofs; original oracle retained.']
            return False
        updated_response=replace_embedded_reference(workflow.batch_response,before,after)
        metadata=dict(workflow.batch_stage.metadata)
        metadata['fixture_probe_proofs']={name:{**spec,'reference_source':after} for name,spec in specifications.items()}
        updated_stage=replace(workflow.batch_stage,metadata=metadata)
        workflow.independent_reference_source=after
        workflow.accepted_harness_sources=accepted
        workflow.batch_source=current
        workflow.batch_response=updated_response
        workflow.batch_stage=updated_stage
        workflow.batch_errors=[]
        timing['reference_source_after']=after;timing['accepted_proofs_revalidated']=len(accepted)
        callback=getattr(workflow,'status_callback',None)
        if callback:
            try:callback('Corrected an independent test reference from the original request; disputed and previously verified proofs passed again. Production code was not changed.')
            except Exception:traceback.print_exc()
        return True
    except Exception as error:
        traceback.print_exc()
        workflow.batch_errors=[*errors,'Candidate-blind oracle repair could not be validated: '+str(error)]
        return False
