"""One request-scoped interpretation pass for informal owner requirements."""
from __future__ import annotations
import hashlib
import json
import os
import re
from typing import Any, Callable
from tech_connector.services.project_edit_agent_part_01 import ProjectEditPromptStage


def _structured_return_baseline(source: str, callable_name: str) -> list[dict[str, Any]]:
    """Extract bounded structured return evidence without exposing a rejected body."""

    import ast

    try:
        tree = ast.parse(source)
    except (SyntaxError, TypeError, ValueError):
        return []
    leaf_name = str(callable_name or "").rsplit(".", 1)[-1]
    owner = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == leaf_name
        ),
        None,
    )
    if owner is None:
        return []
    paths: list[dict[str, Any]] = []

    def visit(statements: list[ast.stmt], guards: list[str]) -> None:
        for statement in statements:
            if isinstance(statement, ast.Return) and isinstance(
                statement.value, (ast.Dict, ast.List, ast.Tuple, ast.Set)
            ):
                paths.append(
                    {
                        "guards_may_be_defective": list(guards),
                        "structured_return_expression": ast.unparse(statement.value),
                    }
                )
            elif isinstance(statement, ast.If):
                condition = ast.unparse(statement.test)
                visit(statement.body, [*guards, condition])
                visit(statement.orelse, [*guards, f"not ({condition})"])
            elif isinstance(statement, (ast.For, ast.AsyncFor, ast.While)):
                visit(statement.body, guards)
                visit(statement.orelse, guards)
            elif isinstance(statement, (ast.With, ast.AsyncWith)):
                visit(statement.body, guards)
            elif isinstance(statement, ast.Try):
                visit(statement.body, guards)
                for handler in statement.handlers:
                    visit(handler.body, guards)
                visit(statement.orelse, guards)
                visit(statement.finalbody, guards)

    visit(owner.body, [])
    return paths[:12]


def _forbidden_contract_inferences(
    requirements: list[dict[str, Any]],
) -> list[str]:
    """Make high-risk negative implications explicit without adding behavior."""

    texts = [
        str(row.get("text") or "").strip()
        for row in requirements
        if isinstance(row, dict) and str(row.get("text") or "").strip()
    ]
    combined = " ".join(texts)
    forbidden: list[str] = []
    if (
        re.search(r"\bNone\b[^.!?]{0,80}\bmissing\b|\bmissing\b[^.!?]{0,80}\bNone\b", combined, re.I)
        and not re.search(
            r"\b(?:reject|raise|throws?|exception|[A-Za-z_]\w*(?:Error|Exception))\b",
            combined,
            re.I,
        )
    ):
        forbidden.append(
            "Do not raise for None: the request defines None as a missing-result output state, not a rejection."
        )
    for text in texts:
        match = re.search(
            r"\b(?:mapping|dictionary|dict)\s+with\s+an?\s+explicit\s+"
            r"[\"']?([A-Za-z_][A-Za-z0-9_]*)[\"']?\s+(?:field|key)\b",
            text,
            flags=re.IGNORECASE,
        )
        if not match:
            continue
        discriminator = match.group(1)
        forbidden.append(
            f"Do not classify every mapping as this representation: require membership of the explicit {discriminator!r} key; a mapping without it, including an empty mapping, follows the other-values branch. A mapping type check alone is insufficient."
        )
        forbidden.append(
            f"Do not coerce the supplied {discriminator!r} field value; preserve it exactly unless coercion is explicitly requested."
        )
    return list(dict.fromkeys(forbidden))


def interpret_owner_clauses(workflow: Any, contract: dict[str, Any], query: Callable) -> None:
    """Attach advisory clause interpretations without replacing approved requirements.

    :param workflow: Active workflow, including transient cache and timing evidence.
    :param contract: Exact owner contract, kept authoritative and otherwise unchanged.
    :param query: Existing routed model-stage executor.
    :return: None; advisory metadata is attached only after strict shape validation.
    """
    if os.environ.get('TECH_CONNECTOR_CONTRACT_FIRST_CODE') == '1' and not contract.get('owner_class') and any(
        'executable implementation is unchanged from the original despite approved behavior requirements' in str(value)
        for value in contract.get('all_validation_errors') or []):
        owners = getattr(workflow, 'contract_first_reference_owners', None)
        if owners is None:
            owners = set(); workflow.contract_first_reference_owners = owners
        owners.add(str(contract.get('symbol') or ''))
    from tech_connector.services.shared_input_validation_service import attach_shared_input_validation
    attach_shared_input_validation(workflow,contract)
    from tech_connector.services.rejection_parameter_preparation_service import prepare_rejection_parameters
    prepare_rejection_parameters(workflow, contract, query)
    if os.environ.get('TECH_CONNECTOR_INTERPRET_OWNER_CLAUSES') != '1':
        return
    owner = contract.get('atomic_owner_capsule_payload') or {}
    clauses = [row for row in owner.get('requirements') or []
               if isinstance(row,dict) and row.get('id') and row.get('text')]
    if not clauses or len(clauses)>24 or str(contract.get('callable_name') or '').startswith('test_'):
        return
    payload={'original_request':contract.get('objective') or workflow.prompt,
             'owner':contract.get('symbol'),'owner_path':contract.get('path'),'signature':contract.get('signature'),
             'clauses':[{'id':str(row['id']),'text':str(row['text'])} for row in clauses]}
    key=hashlib.sha256(json.dumps({name:value for name,value in payload.items() if name!='signature'},sort_keys=True).encode()).hexdigest()
    cache=getattr(workflow,'owner_clause_interpretations',None)
    if cache is None:
        cache={};workflow.owner_clause_interpretations=cache
    contexts = getattr(workflow, 'owner_clause_interpretation_contexts', None)
    if contexts is None:
        contexts = {}; workflow.owner_clause_interpretation_contexts = contexts
    current_context = {
        'owner': payload['owner'], 'owner_path': payload['owner_path'],
        'request': str(getattr(workflow, 'original_prompt', '') or getattr(workflow, 'user_prompt', '') or workflow.prompt),
        'texts': {row['id']: row['text'] for row in payload['clauses']},
    }
    if key not in cache:
        for old_key, previous in list(contexts.items()):
            if not cache.get(old_key):
                continue
            if any(previous[name] != current_context[name] for name in ('owner', 'owner_path', 'request')):
                continue
            if all(previous['texts'].get(name) == text for name, text in current_context['texts'].items()):
                prior = {row['id']: row for row in cache[old_key]}
                cache[key] = [dict(prior[row['id']]) for row in payload['clauses']]
                break
    if key not in cache:
        stage=ProjectEditPromptStage(key='owner_requirement_interpretation',label='Clarifying owner requirements',
            system_prompt=('Restate every supplied requirement as a precise implementation checklist. '
                'Return JSON with clauses: [{id, interpretation}]. Preserve every ID and all semantics. '
                'Interpret colloquial wording, implicit exception phrasing and typos carefully. '
                'When a repair request says keep a callable, preserve its API and signature; '
                'do not interpret that as freezing the defective body. '
                'Make positive, rejection, normalization, state-ownership and documentation obligations '
                'explicit. Keep each clause scoped; use the whole original request for context. Interpret defaults together with rejection clauses for the same owner. A missing/default value remains subject to the same stated preconditions as a present value unless the original request explicitly exempts it. State that interaction without inventing new conditions or expected outputs. '
                'Preserve explicit exception names, literal numbers and API names. Do not add '
                'restrictions, algorithms, fixture examples, calculated values, code or tests. '
                'Do not omit clauses or weaken constraints. These are advisory interpretations; '
                'the original clauses remain authoritative.'),
            user_prompt=json.dumps(payload),response_format={'type':'object','properties':{
                'clauses':{'type':'array','items':{'type':'object','properties':{
                    'id':{'type':'string','enum':[str(row['id']) for row in clauses]},
                    'interpretation':{'type':'string','minLength':1}},
                    'required':['id','interpretation'],'additionalProperties':False}}},
                'required':['clauses'],'additionalProperties':False},
            num_predict=1400,num_ctx=8192,timeout=90,model_tier='local_code',
            metadata={'candidate_body_excluded':True})
        response,timing=query(stage,selected_model=workflow.selected_model,settings=workflow.settings,timeout=workflow.timeout)
        interpretations=parse_owner_interpretation(response,payload['clauses'])
        timing.update(stage='owner_requirement_interpretation',owner=contract.get('symbol'),
                      interpretation_accepted=bool(interpretations))
        workflow.timings.append(timing)
        cache[key]=interpretations
    contexts[key] = current_context
    values=cache[key]
    if not values:return
    contract['owner_clause_interpretations']=values
    by_id={row['id']:row['interpretation'] for row in values}
    for row in getattr(workflow,'runtime_behavior_rows',[]) or []:
        if str(row.get('requirement_id')) in by_id and any(
            item.get('symbol')==contract.get('symbol') for item in row.get('production_owners') or []):
            row['owner_execution']={**dict(row.get('owner_execution') or {}),
                                    'clause_interpretation':by_id[str(row['requirement_id'])]}


def parse_owner_interpretation(response: str, clauses: list[dict[str,str]]) -> list[dict[str,str]]:
    """Reject incomplete, duplicate, invented-number or exception-dropping interpretations.

    :param response: Model-produced checklist JSON, without candidate code.
    :param clauses: Exact original clauses and immutable IDs.
    :return: Ordered advisory clauses, or empty list on invalid interpretation.
    """
    try:
        rows=json.loads(response)['clauses']
        if not isinstance(rows,list) or len(rows)!=len(clauses):return []
        if any(not isinstance(r,dict) or set(r)!={'id','interpretation'}
               or not isinstance(r['interpretation'],str) or not 0<len(r['interpretation'])<=1200 for r in rows):return []
        by_id={r['id']:r['interpretation'] for r in rows}
        if len(by_id)!=len(rows) or set(by_id)!={r['id'] for r in clauses}:return []
        result=[]
        for clause in clauses:
            text=by_id[clause['id']]
            exceptions=set(re.findall(r'\b[A-Za-z_]\w*(?:Error|Exception)\b',clause['text']))
            numbers=set(re.findall(r'(?<!\w)-?\d+(?:\.\d+)?(?!\w)',clause['text']))
            if any(name not in text for name in exceptions):return []
            if set(re.findall(r'(?<!\w)-?\d+(?:\.\d+)?(?!\w)',text)) != numbers:return []
            result.append({'id':clause['id'],'interpretation':text})
        return result
    except (ValueError,KeyError,TypeError):return []


def contract_first_repair_stage(stage: Any, *, enabled: bool = True) -> Any:
    """Generate a fully specified incomplete owner without anchoring on its rejected body.

    :param stage: Enforced repair stage with the original owner metadata retained.
    :return: Contract-first model evidence only for explicit complete-owner repairs.
    """
    environment_override = os.environ.get("TECH_CONNECTOR_CONTRACT_FIRST_CODE")
    if environment_override == "0" or not enabled or stage.key != "function_repair":
        return stage
    from dataclasses import replace
    contract=(stage.metadata or {}).get('canonical_repair_contract') or {}
    if contract.get('owner_class') or str(contract.get('callable_name') or '').startswith('test_'):return stage
    errors=contract.get('all_validation_errors') or []
    if not any('executable implementation is unchanged from the original despite approved behavior requirements' in str(value) for value in errors):return stage
    capsule=contract.get('atomic_owner_capsule_payload') or {}
    if not capsule.get('requirements'):return stage
    from tech_connector.services.prompt_clause_semantics_service import explicit_none_rejection_clarifications
    clarifications = explicit_none_rejection_clarifications(
        str(row.get('text') or '') for row in capsule['requirements'])
    from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
    owner_guidance = _algorithmic_repair_guidance([*[str(row.get('text') or '') for row in capsule['requirements']],*(contract.get('shared_input_validation_clauses') or [])])
    from tech_connector.services.requested_callable_signature_service import explicit_requested_signature
    requested_signature=explicit_requested_signature(str(contract.get('callable_name') or '').rsplit('.',1)[-1],[str(row.get('text') or '') for row in capsule['requirements']])
    from tech_connector.services.behavior_counterexample_service import (
        derive_counterexample_obligations,
    )
    branch_obligations = []
    for row in capsule["requirements"]:
        if not isinstance(row, dict):
            continue
        cases = derive_counterexample_obligations(str(row.get("text") or ""))
        if cases:
            branch_obligations.append(
                {
                    "requirement_id": str(row.get("id") or ""),
                    "cases": cases,
                }
            )
    structured_baseline = _structured_return_baseline(
        str(contract.get("source") or ""),
        str(contract.get("callable_name") or contract.get("symbol") or ""),
    )
    forbidden_inferences = _forbidden_contract_inferences(
        list(capsule.get("requirements") or [])
    )
    return replace(stage,system_prompt=(
        'Implement exactly the supplied Python function from its complete approved contract. '
        'Return one complete raw Python function only. Preserve the supplied public name, '
        'parameters and defaults; add requested type annotations and useful docstrings. '
        'Implement every owner clause, including every named rejection and preservation rule. '
        'Interpretations clarify wording but cannot override the original clauses. '
        'Dependency contracts describe helper behavior, not extra calls for this owner. Call only the direct helpers required by THIS owner; forward one-shot inputs to the named helper once. Do not pre-process them through that helpers transitive dependencies. '
        'Nonblank excludes whitespace-only strings; preserving spelling does not allow blank names. '
        'If only None is missing with a named exception, reject None explicitly without rejecting '
        'other allowed falsey values. One output per input excludes the initial seed unless requested; '
        'If a clause says None is missing but does not explicitly say reject, raise, or name an '
        'exception, missing is an output state: do not invent an exception. Preserve the compatible '
        'structured missing-result output from baseline evidence while replacing defective guards. '
        'Existing structured return paths are compatibility evidence: preserve their field names '
        'and literal values exactly unless an owner clause explicitly changes that field or literal. '
        'Do not paraphrase error/status strings or substitute a semantically similar value. '
        'When an input mapping is an envelope only when it contains an explicit discriminator key, '
        'a mapping without that key is an ordinary value. Preserve supplied field values exactly '
        'unless a clause explicitly requests coercion; defaults apply only when a field is absent. '
        'Implement a total decision partition: handle each explicitly named sentinel first, then '
        'each discriminator-qualified representation, then all remaining allowed values. End with '
        'an unconditional return or exhaustive else branch whenever the contract returns a value; '
        'no successful input path may fall through to implicit None. '
        'empty iteration has no per-item output even when initial state must be validated. '
        'Use only the verified imports, interfaces, module symbols, builtins and standard '
        'library. Put needed standard-library or verified collaborator imports INSIDE this function. Do not invent restrictions or APIs. No Markdown, class, module-level imports, examples '
        'or explanation. The rejected incomplete implementation is deliberately excluded; '
        'you must implement the complete contract, not continue its mistakes. '
        'When rejected_source_findings are supplied, correct those exact executable mistakes; '
        'the next response must not repeat the rejected mechanism.'
        + '\n' + owner_guidance),
        user_prompt=json.dumps({
            'original_request':contract.get('objective'),
            'advisory_repair_plan':contract.get('advisory_repair_plan') or {},
            'required_signature':requested_signature or contract.get('signature'),
            'owner_clauses':capsule.get('requirements'),
            'request_grounded_branch_obligations':branch_obligations,
            'forbidden_inferences': forbidden_inferences,
            'existing_structured_return_paths': structured_baseline,
            'shared_input_validation_clauses':contract.get('shared_input_validation_clauses') or [],
            'rejected_source_findings':[str(error) for error in errors if str(error).startswith('Previous proposed source was rejected before application:')],
            'explicit_rejection_clarifications':clarifications,
            'explicit_rejection_parameters':contract.get('explicit_rejection_parameters') or [],
            'clause_interpretations':contract.get('owner_clause_interpretations') or [],
            'verified_module_imports':contract.get('module_imports') or [],
            'verified_interfaces':contract.get('generated_interfaces') or [],
            'verified_sibling_signatures':contract.get('sibling_signatures') or [],
            'verified_dependency_contracts':contract.get('verified_dependency_contracts') or [],
            'available_module_symbols':contract.get('module_symbols') or [],
        }),metadata={**dict(stage.metadata or {}),'contract_first_owner':True})
