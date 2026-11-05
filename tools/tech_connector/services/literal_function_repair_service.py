"""Small executable repairs that preserve the exact approved function boundary."""
from __future__ import annotations
import ast,json,os
from dataclasses import replace
from typing import Any
from tech_connector.services.literal_source_edit_service import apply_literal_source_edits


def prepare_literal_function_repair(stage: Any) -> Any:
    """Use snippet edits only after a real disposable runtime failure.

    :param stage: Existing source-grounded, owner-scoped repair stage.
    :return: Schema-bound edit stage or the original stage for other tasks.
    """
    if stage.key!='function_repair':return stage
    contract=(stage.metadata or {}).get('canonical_repair_contract') or {}
    errors=contract.get('all_validation_errors') or []
    rejected_source=str(contract.get('rejected_source_under_repair') or '')
    # A real static rejection has an exact, non-applicable proposal to correct.
    # Keep speculative runtime-edit authoring opt-in; do not require that flag
    # merely to repair a source error that validation already established.
    targeted_delegation = os.environ.get('TECH_CONNECTOR_TARGETED_DELEGATION_EDITS')=='1' and any('Required collaborator ' in str(error) and 'was not called' in str(error) for error in errors)
    if os.environ.get('TECH_CONNECTOR_LITERAL_FUNCTION_EDITS')!='1' and not rejected_source and not targeted_delegation:return stage
    if contract.get('owner_class') or not (rejected_source or any('Disposable generated-patch validation failed:' in str(error) or 'APPROVED BEHAVIOR CONTRACT FAILURE:' in str(error) for error in errors)):return stage
    source=rejected_source or str(contract.get('source') or (stage.metadata or {}).get('owner_source') or '')
    try:tree=ast.parse(source)
    except SyntaxError:return stage
    if len(tree.body)!=1 or not isinstance(tree.body[0],(ast.FunctionDef,ast.AsyncFunctionDef)):return stage
    function=tree.body[0]
    if rejected_source and function.name!=str(contract.get('callable_name') or contract.get('symbol') or '').rsplit('.',1)[-1]:return stage
    from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
    from tech_connector.services.input_contract_composition_service import input_contract_composition_guidance
    clauses=[str(row.get('text') or '') for row in (contract.get('atomic_owner_capsule_payload') or {}).get('requirements') or []]
    clauses.extend(contract.get('shared_input_validation_clauses') or [])
    focused_errors=[str(error) for error in errors if str(error).startswith('Previous proposed source was rejected before application:')] if rejected_source else []
    focused_errors=focused_errors or [str(error)[:5000] for error in errors[-3:]]
    # Small validation corrections do not benefit from fragile literal matching.
    # The model still authors all executable logic and normal validation applies.
    complete_setting = os.environ.get('TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR')
    complete_validation_repair = (
        complete_setting == '1'
        or (
            complete_setting is None
            and os.environ.get('TECH_CONNECTOR_LITERAL_FUNCTION_EDITS') != '1'
        )
    )
    if complete_validation_repair and rejected_source and len(source.splitlines())<=80 and focused_errors:
        return replace(stage,system_prompt=(
            'Correct the exact supplied Python function using every original owner clause and source finding. '
            'Return the complete corrected raw Python function, without JSON, Markdown, module-level imports or siblings. '
            'Preserve its exact public signature and working behavior. '
            'For a callable local binding conflict, keep the helper callable unchanged, choose a distinct result variable, and update ALL uses of that result throughout the owner; never shadow the helper. Put required standard-library imports inside this function if not already verified at module scope. Resolve every listed executable finding before changing unrelated arithmetic. For protected input mutation, do not insert missing keys or update caller data during validation; use non-mutating reads and a separate copy for writes. For an explicit integer domain excluding bool, use type(value) is int or a separate bool rejection; '
            'isinstance(value, int) accepts bool. Apply required shared scalar validation before iteration, '
            'including empty input. Do not rewrite unrelated helper arithmetic.\n'+_algorithmic_repair_guidance(clauses)+input_contract_composition_guidance(clauses)),
            user_prompt=json.dumps({'original_request':contract.get('objective'),'source_under_repair':source,
            'advisory_repair_plan':contract.get('advisory_repair_plan') or {},
                'owner_clauses':clauses,'source_findings':focused_errors,
                'verified_imports':contract.get('module_imports') or [],
            'verified_project_interfaces':contract.get('generated_interfaces') or [],
            'available_module_symbols':contract.get('module_symbols') or [],
            'relevant_callers':contract.get('callsite_excerpts') or [],
                'verified_sibling_signatures':contract.get('sibling_signatures') or [],
                'verified_dependency_contracts':contract.get('verified_dependency_contracts') or []}),
            response_format=None,num_predict=1800,
            metadata={**stage.metadata,'complete_validation_repair':True})
    return replace(stage,system_prompt=(
        'Repair this exact approved Python function with the smallest executable source edits. '
        'Return JSON with exactly edits: 1-8 old/new literal snippet replacements. '
        'Each old string must match once in source_under_repair; preserve exact indentation. '
        'Fix the listed source or runtime failures while preserving every original owner clause, the public signature, '
        'already-correct behavior and useful documentation. Never change tests, fixtures or expected values. '
        'Do not repeat unchanged code, add sibling definitions, rename the owner or repair comments instead of logic. '
        'For a single-pass iterable, validation and processing must share one traversal; do not eagerly consume it in all/any and then loop over it again. '
        'When the required collaborator was not called, inspect caller-side rejection or filtering on the supplied failing probe and preserve the original dependency input contract. Never replace the collaborator algorithm with a copy. '
        'Resolve the exact validation findings first. A binding error inside a validation expression requires editing that expression or its placement; do not leave it intact while changing unrelated helper arithmetic. '
        'Use only verified imports, interfaces, current locals, arguments, builtins and standard library.\n'
        +_algorithmic_repair_guidance(clauses)+input_contract_composition_guidance(clauses)),
        user_prompt=json.dumps({'original_request':contract.get('objective'),'source_under_repair':source,
            'advisory_repair_plan':contract.get('advisory_repair_plan') or {},
            'owner_clauses':clauses,'runtime_failures':focused_errors,
            'verified_imports':contract.get('module_imports') or [],
            'verified_project_interfaces':contract.get('generated_interfaces') or [],
            'available_module_symbols':contract.get('module_symbols') or [],
            'relevant_callers':contract.get('callsite_excerpts') or [],
            'verified_sibling_signatures':contract.get('sibling_signatures') or [],
                'verified_dependency_contracts':contract.get('verified_dependency_contracts') or []}),
        response_format={'type':'object','properties':{'edits':{'type':'array','minItems':1,'maxItems':8,
            'items':{'type':'object','properties':{'old':{'type':'string','minLength':1},'new':{'type':'string'}},
                     'required':['old','new'],'additionalProperties':False}}},'required':['edits'],'additionalProperties':False},
        num_predict=1600,metadata={**stage.metadata,'literal_function_edit':{'source':source,'owner':function.name}})


def apply_literal_function_repair(response: str, specification: dict[str,str]) -> tuple[str,list[str]]:
    """Reconstruct one owner after edits and enforce its exact code boundary.

    :param response: Model-selected old/new snippets.
    :param specification: Exact original owner source and public name.
    :return: One replacement function or unchanged source and errors.
    """
    source=specification['source'];updated,errors=apply_literal_source_edits(source,response)
    if errors:return source,errors
    try:tree=ast.parse(updated);before=ast.parse(source).body[0]
    except SyntaxError as error:return source,['Edited owner did not parse: '+str(error)]
    if len(tree.body)!=1 or not isinstance(tree.body[0],type(before)) or tree.body[0].name!=specification['owner']:
        return source,['Source edits must retain exactly the approved function, with no sibling or module code.']
    if ast.dump(tree.body[0].args,include_attributes=False)!=ast.dump(before.args,include_attributes=False):
        return source,['Runtime source edits must preserve the approved public signature.']
    return updated,[]
