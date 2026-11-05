"""Adjudicate fixture/oracle disputes without changing production or losing obligations."""
from __future__ import annotations
import ast,hashlib,json,traceback
from dataclasses import replace
from typing import Any,Callable

def _owner_requirements(workflow: Any, owner: str) -> list[str]:
    chunks=[row for row in workflow.implementation_plan.get('chunks',[]) if row.get('kind')=='function' and row.get('owner')==owner]
    if len(chunks)!=1:return []
    return [text for row in chunks[0].get('requirements',[]) if (text := str(row.get('text') or '') if isinstance(row,dict) else str(row)).strip()]

def _review(workflow: Any, query: Callable, model: str, owner: str, requirements: list[str], fixtures: str, errors: list[str], phase: str, *, reference: str | None = None) -> tuple[str,str]:
    from tech_connector.services.reference_counterexample_service import build_counterexample_review
    stage=build_counterexample_review(reference or workflow.independent_reference_source,owner,requirements,workflow.prompt,fixtures,errors)
    response,timing=query(stage,selected_model=model,settings=workflow.settings,timeout=workflow.timeout)
    timing.update(stage=stage.key,owner=owner,adjudication_phase=phase);workflow.timings.append(timing)
    try:answer=json.loads(response)
    except (ValueError,TypeError):return 'unresolved','Adjudication did not return JSON.'
    if not isinstance(answer,dict) or set(answer)!={'decision','reason'} or answer.get('decision') not in {'reference_implementation','test_input_or_assertion','unresolved'} or not isinstance(answer.get('reason'),str) or not answer['reason'].strip():return 'unresolved','Adjudication returned an invalid decision.'
    timing.update(adjudication_decision=answer['decision'],adjudication_reason=answer['reason'])
    return answer['decision'],answer['reason']

def _valid_examples(workflow: Any, reference: str) -> dict:
    from tech_connector.services.fixture_probe_proof_service import scaffold_fixture_probes
    from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight
    result={};tree=ast.parse(reference)
    for key,examples in getattr(workflow,'verified_fixture_examples',{}).items():
        if '.' not in key:continue
        module,owner=key.rsplit('.',1)
        functions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==owner]
        if len(functions)!=1:continue
        args=functions[0].args;parameters=[arg.arg for arg in [*args.posonlyargs,*args.args,*args.kwonlyargs]]
        spec={'module':module,'owner':owner,'reference_source':reference,'parameters':parameters,'positional_only':[arg.arg for arg in args.posonlyargs],'exceptions':[],'collaborator_bindings':[]}
        for arguments in examples[:3]:
            if set(arguments)!=set(parameters):continue
            row={'arguments':arguments,'raises':'','unchanged':[],'fresh_from':[],'same_as':[],'observe_helper':False}
            source=scaffold_fixture_probes(json.dumps({'probes':{'test_verified_input':[row]}}),{'test_verified_input':spec})
            if not source.startswith('__TECH_CONNECTOR_PROOF_ERROR__') and not reference_fixture_preflight(source,workflow.generated_files):result.setdefault(key,[]).append(dict(arguments))
    return result

def try_adjudicated_reference_repair(workflow: Any, query: Callable, selected_model: str) -> bool:
    """Repair a proved-wrong oracle and requeue only adjudicated-invalid fixtures.

    :param workflow: Current proof workflow; generated production remains untouched.
    :param query: Existing provider-locked model executor.
    :param selected_model: Existing proof route.
    :return: True only after the disputed proof passes and every old obligation is retained.
    """
    errors=list(workflow.batch_errors)
    if not errors or not all(str(error).startswith('Independent reference fixture preflight:') for error in errors):return False
    specifications=(workflow.batch_stage.metadata or {}).get('fixture_probe_proofs') or {}
    owners={str(spec.get('owner') or '') for spec in specifications.values()}
    if len(owners)!=1 or not next(iter(owners),''):return False
    owner=next(iter(owners));requirements=_owner_requirements(workflow,owner)
    if not requirements:return False
    attempted=getattr(workflow,'_adjudicated_reference_attempted',set())
    if owner in attempted:return False
    try:body=json.dumps(json.loads(workflow.batch_authoring_body),sort_keys=True)
    except (ValueError,TypeError):body=str(workflow.batch_authoring_body)
    fingerprint=(owner,hashlib.sha256(body.encode()).hexdigest())
    reviewed=getattr(workflow,'_adjudicated_reference_seen',set());counts=getattr(workflow,'_adjudicated_reference_review_counts',{})
    if fingerprint in reviewed or counts.get(owner,0)>=2:return False
    reviewed.add(fingerprint);counts[owner]=counts.get(owner,0)+1
    workflow._adjudicated_reference_seen=reviewed;workflow._adjudicated_reference_review_counts=counts
    before=workflow.independent_reference_source
    try:
        decision,reason=_review(workflow,query,selected_model,owner,requirements,body,errors,'disputed_fixture')
        if decision!='reference_implementation':
            workflow.batch_errors=[*errors,'Candidate-blind fixture adjudication: '+reason]
            return False
        attempted.add(owner);workflow._adjudicated_reference_attempted=attempted
        from tech_connector.services.reference_counterexample_service import build_counterexample_regeneration,apply_counterexample_verdict,replace_embedded_reference
        from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _preflight_behavior_capsule
        from tech_connector.services.executable_reference_service import parse_reference
        context=json.dumps({'adjudicated_original_clause':reason,'model_selected_fixtures':json.loads(body),'reference_only_failures':errors})
        stage=build_counterexample_regeneration(before,owner,requirements,workflow.prompt,context)
        response,timing=query(stage,selected_model=selected_model,settings=workflow.settings,timeout=workflow.timeout)
        timing.update(stage=stage.key,owner=owner,adjudication_phase='oracle_repair');workflow.timings.append(timing)
        try:answer=json.loads(response)
        except (ValueError,TypeError):
            regenerated,findings=parse_reference(response,workflow.generated_files,owner,requirements)
            if findings:raise ValueError(' | '.join(findings))
            answer={'source':regenerated}
        if isinstance(answer,dict) and set(answer)=={'source'}:answer={'decision':'reference_implementation','reason':reason,'source':answer['source']}
        elif isinstance(answer,dict) and set(answer)=={'edits'}:answer={'decision':'reference','reason':reason,**answer}
        after,decision,reason,findings=apply_counterexample_verdict(json.dumps(answer),before,owner,workflow.generated_files,requirements)
        timing.update(source_errors=findings,review_reason=reason)
        if findings or decision!='reference' or after==before:raise ValueError(' | '.join(findings) or 'No validated executable oracle correction.')
        current=replace_embedded_reference(workflow.batch_source,before,after)
        validation=_preflight_behavior_capsule(current,workflow.batch,workflow.generated_files,request_prompt=workflow.prompt,project_root=workflow.root)
        if validation:raise ValueError('Disputed fixture still fails: '+' | '.join(validation))
        accepted=[];requeue=[]
        for proof in workflow.accepted_harness_sources:
            rewritten=replace_embedded_reference(proof,before,after);tree=ast.parse(rewritten)
            methods=[node for node in ast.walk(tree) if isinstance(node,ast.FunctionDef) and node.name.startswith('test_')];names={node.name for node in methods}
            rows=[row for row in workflow.runtime_behavior_rows if str(row.get('test_name') or '') in names]
            if not rows:raise ValueError('Earlier proof has no original obligation binding.')
            failures=_preflight_behavior_capsule(rewritten,rows,workflow.generated_files,request_prompt=workflow.prompt,project_root=workflow.root)
            if not failures:accepted.append(rewritten);continue
            if not all(str(error).startswith('Independent reference fixture preflight:') for error in failures):raise ValueError('Earlier proof failed a structural obligation.')
            row_owners=set()
            for row in rows:
                resolved=str((row.get('owner_execution') or {}).get('callable_name') or '')
                if not resolved:
                    candidates={str(item.get('callable_name') or item.get('symbol') or '').rsplit('.',1)[-1] for item in row.get('production_owners',[])}-{''}
                    if len(candidates)==1:resolved=next(iter(candidates))
                row_owners.add(resolved)
            if len(row_owners)!=1 or not next(iter(row_owners),''):raise ValueError('Earlier proof has ambiguous owner evidence.')
            prior_owner=next(iter(row_owners));prior_requirements=_owner_requirements(workflow,prior_owner)
            if not prior_requirements:raise ValueError('Earlier owner contract is unavailable.')
            declarations=[node for node in tree.body if isinstance(node,(ast.Import,ast.ImportFrom))]
            fixture_context='\n\n'.join(ast.unparse(node) for node in [*declarations,*methods])
            verdict,why=_review(workflow,query,selected_model,prior_owner,prior_requirements,fixture_context,failures,'previous_fixture',reference=after)
            if verdict!='test_input_or_assertion':raise ValueError('Oracle proposal breaks an earlier obligation: '+why)
            requeue.append([dict(row) for row in rows])
        # All mutations below form one commit. Invalid fixture INPUTS are not
        # accepted; their exact original IDs and observations must be proved again.
        pending=[list(batch) for batch in getattr(workflow,'pending_harness_batches',[])]
        pending_names={str(row.get('test_name') or '') for batch in pending for row in batch}
        for rows in requeue:
            missing=[row for row in rows if str(row.get('test_name') or '') not in pending_names]
            if missing:pending.append(missing);pending_names.update(str(row.get('test_name') or '') for row in missing)
        examples=_valid_examples(workflow,after)
        updated_response=replace_embedded_reference(workflow.batch_response,before,after)
        updated_stage=replace(workflow.batch_stage,metadata={**workflow.batch_stage.metadata,'fixture_probe_proofs':{name:{**spec,'reference_source':after} for name,spec in specifications.items()}})
        workflow.independent_reference_source=after;workflow.accepted_harness_sources=accepted;workflow.pending_harness_batches=pending;workflow.verified_fixture_examples=examples
        workflow.batch_source=current;workflow.batch_response=updated_response;workflow.batch_stage=updated_stage;workflow.batch_errors=[]
        timing.update(reference_source_after=after,accepted_proofs_revalidated=len(accepted),accepted_proofs_requeued=len(requeue),requeued_behavior_ids=[row.get('behavior_id') for rows in requeue for row in rows])
        callback=getattr(workflow,'status_callback',None)
        if callback:
            try:callback('Corrected an independently verified reference defect. Any earlier invalid fixtures retain their original obligations and are queued for new inputs; production was unchanged.')
            except Exception:traceback.print_exc()
        return True
    except ValueError as error:
        workflow.batch_errors=[*errors,'Adjudicated oracle correction was not committed: '+str(error)];return False
    except Exception as error:
        traceback.print_exc();workflow.batch_errors=[*errors,'Adjudicated oracle correction was not committed: '+str(error)];return False
