"""Independent model-written references for generic differential function tests.

No project implementation or expected domain value is synthesized here. The
model writes the reference; this module only validates its isolation and wires
ordinary equality assertions to that independently executable reference.
"""
from __future__ import annotations
import ast
import copy
import json
import os
import re
from pathlib import Path
from typing import Any
from tech_connector.services.project_edit_agent_part_01 import ProjectEditPromptStage

REFERENCE_NAMESPACE = '_tc_model_reference'
REFERENCE_EVALUATOR = '''def _tc_reference_value(function, args, kwargs, test_name):
    try:
        positional, keywords = deepcopy((args, kwargs))
        return function(*positional, **keywords)
    except Exception as error:
        raise RuntimeError("Independent reference fixture for " + test_name + " failed before production: " + type(error).__name__ + ": " + str(error)) from error
'''


def reference_dependency_apis(files: list[tuple[str, str, str]], owner: str,
                              chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve original project imports to public signatures and approved clauses.

    :param files: Original sources and candidate public interfaces.
    :param owner: Consumer function whose original module supplies import evidence.
    :param chunks: Approved implementation plan, containing requirement ownership.
    :return: Dependency contracts without candidate implementation bodies.
    """
    owner_requirements = ' '.join(str(row.get('text') or '') for chunk in chunks if chunk.get('owner')==owner for row in chunk.get('requirements') or [])
    dependencies = []
    for path, original, candidate in files:
        candidate_tree = ast.parse(candidate)
        if not any(isinstance(node, ast.FunctionDef) and node.name == owner for node in candidate_tree.body):
            continue
        seen_imports=set()
        for node in [*ast.walk(ast.parse(original)),*ast.walk(candidate_tree)]:
            if not isinstance(node, ast.ImportFrom) or not node.module:
                continue
            identity=ast.dump(node)
            if identity in seen_imports:continue
            seen_imports.add(identity)
            parts = tuple(node.module.split('.'))
            providers = [(body, Path(provider).with_suffix('').parts) for provider, _, body in files]
            for body, provider_parts in providers:
                if tuple(provider_parts[-len(parts):]) != parts:
                    continue
                for alias in node.names:
                    # Candidate imports are available interfaces, not new user
                    # delegation obligations. Only original owner clauses may
                    # identify a direct project collaborator.
                    if owner_requirements and not re.search(r'\b'+re.escape(alias.name)+r'\b',owner_requirements):
                        continue
                    definition = next((item for item in ast.parse(body).body
                                       if isinstance(item, ast.FunctionDef) and item.name == alias.name), None)
                    if definition is None:
                        continue
                    owned = next((chunk for chunk in chunks if chunk.get('owner') == alias.name), {})
                    dependencies.append({'name':alias.name,
                        'signature':alias.name+'('+ast.unparse(definition.args)+')',
                        'requirements':[str(item.get('text') or '') for item in owned.get('requirements',[])]})
    from tech_connector.services.verified_project_delegate_service import verified_project_delegate_apis
    trees={str(path):ast.parse(candidate) for path,_original,candidate in files}
    clauses=[str(row.get('text') or '') for chunk in chunks if chunk.get('owner')==owner for row in chunk.get('requirements') or []]
    for dependency in verified_project_delegate_apis(trees,owner,clauses):
        if any(item['name']==dependency['name'] for item in dependencies):continue
        owned=next((chunk for chunk in chunks if chunk.get('owner')==dependency['name'] and Path(str(chunk.get('path') or '')).resolve()==Path(dependency['path']).resolve()),{})
        dependencies.append({'name':dependency['name'],'signature':dependency['signature'],'requirements':[str(row.get('text') or '') for row in owned.get('requirements') or []]})
    return dependencies


def generate_workflow_reference(workflow: Any, query_stage: Any, selected_model: str) -> tuple[str, list[str]]:
    """Generate each independent oracle once per request, recording every call.

    :param workflow: Current workflow state; candidate bodies are never sent to the model.
    :param query_stage: Existing routed model query function.
    :param selected_model: Route selected by the existing proof model policy.
    :return: Isolated combined source or structural errors; no candidate rescoring.
    """
    from dataclasses import replace
    from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
    chunks = [chunk for chunk in workflow.implementation_plan.get('chunks',[])
              if chunk.get('kind') == 'function']
    sources = []
    for chunk in chunks:
        owner = str(chunk.get('owner') or '')
        stage = build_reference_stage(workflow.prompt, workflow.generated_files, owner,
            [str(item.get('text') or '') for item in chunk.get('requirements',[])],
            reference_dependency_apis(workflow.generated_files, owner, chunks),
            rejection_parameters=getattr(workflow,'reference_rejection_parameters',{}).get(owner,[]),
            include_original_owner=(os.environ.get('TECH_CONNECTOR_NATIVE_REFERENCE_SOURCE') != '1' and owner not in getattr(workflow, 'contract_first_reference_owners', set())))
        reference_requirements=json.loads(stage.user_prompt)['owner_requirements']
        errors = []
        for attempt in range(3):
            diagnostic_plan = None
            binding_rename_plan = None
            if errors:
                try: rejected_source=json.loads(reference_response).get('source',reference_response)
                except (ValueError,TypeError,AttributeError): rejected_source=str(reference_response or '')
                # Repair the same normalized Python accepted by the parser, not its transport fences.
                rejected_source = re.sub(r'^```(?:python|py)?\s*\n|\n?```$', '', str(rejected_source).strip())
                from tech_connector.services.reference_repair_context_service import compact_reference_repair_context
                compact_source=compact_reference_repair_context(rejected_source)
                if compact_source!=rejected_source:
                    rejected_source=compact_source
                    _,fresh_findings=parse_reference(rejected_source,workflow.generated_files,owner,reference_requirements)
                    if fresh_findings: errors=fresh_findings
                repair_payload=json.loads(stage.user_prompt)
                repair_payload.update(reference_under_repair=rejected_source,source_validation_findings=errors)
                current=replace(stage,key='independent_reference_repair',
                    system_prompt=(stage.system_prompt +
                        '\nRepair reference_under_repair using EVERY source_validation_finding. '
                        'Return the complete corrected Python function, not edit snippets. '
                        'Preserve working clauses and the exact named owner. '
                        'This disposable reference needs no docstrings or type annotations. '
                        'Do not satisfy a source finding by deleting required runtime state or validation. '
                        'For per-item results, validate initial state separately, start the result empty, '
                        'and update the running state variable before appending each item result. '
                        'If input mappings must remain unchanged, use non-mutating lookups for absent entries. '
                        'Do not stop validating later inputs because an earlier result reached a boundary.'),
                    response_format=None,num_predict=1800,
                    user_prompt=json.dumps(repair_payload),metadata={**stage.metadata,'disable_thinking':True,'native_reference_source':True})
                if attempt==1 and any(any(marker in error for marker in ('None identity guard',*(() if os.environ.get('TECH_CONNECTOR_COMPLETE_VALIDATION_REPAIR')=='1' else ('explicit bool exclusion',)),'nonnegative input validation','missing-leaf contract','directly mutates input','Unrequested record numeric type rejection','Explicit nonpositive boundary','Reference must not access file contents')) for error in errors):
                    current=replace(current,response_format={'type':'object','properties':{'edits':{
                        'type':'array','minItems':1,'maxItems':4,'items':{'type':'object',
                        'properties':{'old':{'type':'string','minLength':1},'new':{'type':'string'}},
                        'required':['old','new'],'additionalProperties':False}}},'required':['edits'],'additionalProperties':False},
                        system_prompt=('Repair EVERY source-validation finding in reference_under_repair using the original owner_requirements. '
                            'Return JSON edits, each with old and new literal source snippets; old must match exactly once. '
                            'Use explicit_rejection_parameters when supplied to guard the correct argument. Respect the named exception from the original contract. '
                            'When integers exclude bool, isinstance(x, int) alone is insufficient; use strict integer validation. '
                            'Nonnegative values allow zero but reject negatives; validate inputs before clamping any computed output. '
                            'For a forbidden filesystem call, remove that exact operation from the reference; keep lexical path computations, with no substitute filesystem calls. '
                            'Change executable logic, not documentation. Preserve every other line and all other behavior. '
                            + _algorithmic_repair_guidance(reference_requirements,include_documentation=False)),
                        metadata={**current.metadata,'native_reference_source':False})
                from tech_connector.services.reference_diagnostic_edit_service import diagnostic_edit_stage
                diagnostic = diagnostic_edit_stage(stage,rejected_source,errors,reference_requirements) if attempt==1 else None
                if diagnostic is not None:
                    current,diagnostic_plan = diagnostic
                if attempt >= 1:
                    from tech_connector.services.reference_record_guard_repair_service import record_guard_repair_stage
                    focused=record_guard_repair_stage(stage,rejected_source,errors,reference_requirements)
                    if focused is not None:
                        current=focused;diagnostic_plan=None
            else:
                current=stage
            if errors and os.environ.get('TECH_CONNECTOR_BINDING_RENAME_TOOL')=='1':
                from tech_connector.services.reference_binding_rename_service import reference_binding_rename_stage
                selected_rename=reference_binding_rename_stage(stage,rejected_source)
                if selected_rename is not None:
                    current,binding_rename_plan=selected_rename
            response,timing = query_stage(current,selected_model=selected_model,
                                          settings=workflow.settings,timeout=workflow.timeout)
            timing.update(stage='independent_executable_reference', owner=owner, strategy_attempt=attempt+1)
            reference_response=response
            if errors and current.response_format is not None:
                if binding_rename_plan is not None:
                    from tech_connector.services.reference_binding_rename_service import apply_reference_binding_rename
                    corrected,edit_errors=apply_reference_binding_rename(response,binding_rename_plan)
                    timing['reference_repair_strategy']='model_selected_local_binding_rename'
                elif current.metadata.get('scoped_reference_targets'):
                    from tech_connector.services.reference_record_guard_repair_service import scoped_reference_edits
                    from tech_connector.services.reference_edit_service import apply_reference_edits
                    edits,edit_errors=scoped_reference_edits(response,current.metadata['scoped_reference_targets'])
                    corrected=rejected_source
                    if not edit_errors:corrected,edit_errors=apply_reference_edits(str(rejected_source),edits)
                    timing['reference_repair_strategy']='model_scoped_statement_replacements'
                elif diagnostic_plan is not None:
                    from tech_connector.services.reference_diagnostic_edit_service import apply_diagnostic_edit
                    corrected,edit_errors=apply_diagnostic_edit(str(rejected_source),diagnostic_plan,response)
                    timing['reference_repair_strategy']='model_selected_diagnostic_literal'
                else:
                    from tech_connector.services.reference_edit_service import apply_reference_edits
                    corrected,edit_errors=apply_reference_edits(str(rejected_source),response)
                if edit_errors:
                    workflow.timings.append({**timing,'reference_errors':edit_errors,'reference_response':response})
                    errors=list(dict.fromkeys([*errors,*edit_errors]))
                    reference_response=json.dumps({'source':rejected_source})
                    continue
                reference_response=json.dumps({'source':corrected})
            if os.environ.get('TECH_CONNECTOR_FREEZE_REFERENCE_DEPENDENCIES')=='1':
                from .read_only_dependency_evidence_service import original_dependency_sources
                from .frozen_reference_dependency_service import freeze_reference_imports
                reference_response=freeze_reference_imports(reference_response,original_dependency_sources(workflow.prompt,workflow.generated_files,owner),owner)
            source,errors = parse_reference(reference_response,workflow.generated_files,owner,
                reference_requirements)
            # Retain model evidence so oracle mistakes can be audited independently.
            timing['reference_source'] = source
            timing['reference_response'] = response
            timing['reference_errors'] = errors
            workflow.timings.append(timing)
            if not errors:
                if len(workflow.generated_files)>1 and os.environ.get('TECH_CONNECTOR_FIXTURE_PROBE_PROOFS')=='1':
                    from tech_connector.services.reference_contract_review_service import review_reference_contract
                    source,review_errors,review_timing=review_reference_contract(stage,source,workflow.generated_files,owner,
                        reference_requirements,
                        query_stage,selected_model,workflow.settings,workflow.timeout)
                    extra_timings=review_timing.pop('additional_timings',[])
                    workflow.timings.append(review_timing)
                    workflow.timings.extend(extra_timings)
                    if review_errors:return '',review_errors
                sources.append(source)
                break
        if errors:
            return '',errors
    return combine_references(sources,workflow.generated_files)


def build_reference_stage(prompt: str, files: list[tuple[str, str, str]],
                          owner: str, requirements: list[str],
                          dependency_apis: list[dict[str, Any]] | None = None,
                          *, include_original_owner: bool = True,
                          rejection_parameters: list[dict[str,str]] | None = None) -> ProjectEditPromptStage:
    """Request reference code using only the user contract and public interfaces.

    :param prompt: Authoritative original request.
    :param files: Current overlay, read only for signatures and literal constants.
    :param owner: One approved public function to implement independently.
    :param requirements: Its approved request clauses, without candidate source.
    :param dependency_apis: Verified helper signatures and original request contracts.
    :param include_original_owner: Retain legacy context except for explicit complete-owner replacement.
    :return: Independent reference-generation stage without candidate algorithms.
    """
    from tech_connector.services.proof_collaborator_service import module_function_proof_interface
    from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
    interfaces = [module_function_proof_interface(source) for _,_,source in files
                  if any(isinstance(node,ast.FunctionDef) and node.name==owner for node in ast.parse(source).body)]
    from tech_connector.services.reference_interface_service import annotation_free_interfaces
    interfaces=annotation_free_interfaces(interfaces)
    from tech_connector.services.reference_interface_service import inherited_scalar_validation_requirements
    parameters=set()
    for interface in interfaces:
        for match in re.finditer(r'(?:def |\n)(?:target|'+re.escape(owner)+r')\(([^\n]*)\)',interface):
            try:signature=ast.parse('def target('+match.group(1)+'):\n    pass').body[0]
            except SyntaxError:continue
            parameters.update(arg.arg for arg in [*signature.args.posonlyargs,*signature.args.args,*signature.args.kwonlyargs])
    requirements=[*requirements,*inherited_scalar_validation_requirements(requirements,dependency_apis or [],parameters)]
    from tech_connector.services.reference_interface_service import inherited_filter_container_requirements
    requirements=[*requirements,*inherited_filter_container_requirements(requirements,dependency_apis or [])]
    original_owner = ''
    for _,original,_ in files:
        try:
            original_tree = ast.parse(original)
        except SyntaxError:
            continue
        original_node = next((node for node in original_tree.body if isinstance(node,ast.FunctionDef) and node.name==owner),None)
        if original_node is not None:
            original_owner = ast.get_source_segment(original,original_node) or ast.unparse(original_node)
    from tech_connector.services.runtime_api_evidence_service import runtime_api_evidence
    runtime_facts = runtime_api_evidence(prompt)
    stage = ProjectEditPromptStage(
        key='independent_executable_reference', label='Writing an independent executable test reference',
        system_prompt=(
            'Write an independent Python reference from the request, not tests. Return JSON with '
            'only source. Define exactly one complete module-level function for the named owner, '
            'preserving its parameters and full functional contract. Do not define a class. '
            'The original pre-edit owner is context only; fix it to the new approved signature '
            'and requirements. You never receive the candidate implementation. '
            'Other supplied reference functions will share this module: call them by name, '
            'using their exact supplied signatures and result contracts. They are already '
            'implemented independently; do not redefine them or duplicate their calculation. '
            'For filtering a helper sequence without a requested container conversion, preserve that helpers concrete sequence type and whole records; do not silently replace tuples with lists. '
            'Dependency contracts document those helpers, not extra calls required of this owner. Use only the direct helper named by this owners clauses. Forward one-shot inputs once; never pre-process them through a transitive helper. '
            'never import project modules. This is a disposable test reference, not a project edit; '
            'file-placement and project-import instructions apply to production, not this reference. '
            'Per-item output excludes the initial seed unless requested. Strict integer checks '
            'must reject bool when the request excludes it. '
            'Use only Python builtins and typing, collections, copy, itertools, functools, math '
            'or re, fractions, decimal or pathlib for path metadata only. No file contents, filesystem mutation, network access, dynamic execution, project imports or examples. '
            'Project docstring and annotation style requirements apply to production only. This internal reference needs executable behavior, not documentation or type annotations. Keep every explicit runtime type domain and rejection rule. '
            'Never read production code or outputs. Implement the complete contract, including '
            'validation and reachable-only cycle handling. Do not calculate example results. '
            'Treat promised input types as preconditions, not a request for extra rejection branches. Never constrain an unconstrained record identifier, payload or metadata field to the numeric type of a different field. Only introduce runtime rejection explicitly required by the original contract. '
            'Before writing the body, account for EVERY owner clause: scalar type and bound validation, '
            'empty-input behavior, per-entry validation, helper delegation, exception propagation, '
            'ordering and input preservation. Write required preconditions in the FIRST response. '
            'A delegated helper inside a loop does not validate a scalar when the collection is empty. '
            'Follow the owner requirements even when the original broken stub omits them. '
            'When input/traversal order must be preserved, membership sets cannot be the '
            'returned sequence. Record an ordered result separately; do not return a set '
            'converted to tuple/list or sort it unless sorting is explicitly requested. '
            + _algorithmic_repair_guidance(requirements,include_documentation=False)
        ),
        user_prompt=json.dumps({'original_request':prompt, 'owner':owner,
                                'owner_requirements':requirements,'public_interfaces':interfaces,'runtime_evidence':runtime_facts,
                                'original_pre_edit_owner':original_owner if include_original_owner else '',
                                'already_defined_dependencies':dependency_apis or [],
                                **({'explicit_rejection_parameters':rejection_parameters} if rejection_parameters else {})}),
        response_format={'type':'object','properties':{'source':{'type':'string','minLength':1}},
                         'required':['source'],'additionalProperties':False},
        num_ctx=8192, num_predict=2400, timeout=90,
        metadata={'reference_independent_of_candidate_body':True, 'original_body_excluded':not include_original_owner},
    )

    from dataclasses import replace
    from .read_only_dependency_evidence_service import original_dependency_sources
    readonly_dependencies=original_dependency_sources(prompt,files,owner)
    if readonly_dependencies:
        payload=json.loads(stage.user_prompt)
        payload['original_read_only_dependency_definitions']=readonly_dependencies
        stage=replace(stage,user_prompt=json.dumps(payload),system_prompt=stage.system_prompt+
            ' Project-helper reuse is a requirement for production, not for this independent reference. Model the supplied ORIGINAL read-only helper behavior independently using ordinary Python; never import the project. These definitions exclude the candidate owner and candidate helper changes.')
    if any(re.search(r'\bonly\s+None\b', clause, re.I)
           and re.search(r'\b(?:missing|invalid|reject\w*)\b', clause, re.I)
           and re.search(r'\b[A-Za-z_]\w*(?:Error|Exception)\b', clause)
           for clause in requirements):
        stage = replace(stage, system_prompt=stage.system_prompt +
            ' The reference authoring protocol requires a direct None identity check '
            'inside this owner for its explicit None-only rejection clause. Raise the '
            'requested exception for that argument; keep the explicitly allowed falsey '
            'values. Include this check in the FIRST response, not just after feedback.')
    for rule in rejection_parameters or []:
        if rule.get('rejected_sentinel') == 'None':
            stage = replace(stage, system_prompt=stage.system_prompt +
                ' MANDATORY EXECUTABLE PRECONDITION for parameter '+str(rule['parameter'])+
                ': test '+str(rule['parameter'])+' is None and raise '+str(rule['exception'])+
                '. This is a value-parameter validation, independent of name/key validation; documentation alone is not a guard. '
                'Keep all other explicitly allowed falsey values valid.')
    if os.environ.get('TECH_CONNECTOR_NATIVE_REFERENCE_SOURCE') == '1':
        stage = replace(stage, response_format=None,
            system_prompt=stage.system_prompt.replace(
                'Return JSON with only source.', 'Return raw Python source only; no JSON wrapper or Markdown.'),
            metadata={**stage.metadata,'native_reference_source':True})
    return stage



def parse_reference(response: str, files: list[tuple[str, str, str]],
                    owner: str = '', requirements: list[str] | None = None) -> tuple[str, list[str]]:
    """Validate the model-written reference without deriving any behavior.

    :param response: JSON containing model-authored reference source.
    :param files: Public declarations whose independent counterparts must exist.
    :param owner: Optional one-function generation boundary.
    :param requirements: Optional owned clauses for reference quality checks.
    :return: Reference source and structural isolation errors.
    """
    try:
        try:
            payload = json.loads(response)
        except ValueError:
            source = re.sub(r'^```(?:python|py)?\s*\n|\n?```$', '', response.strip())
        else:
            source = payload['source']
        if os.environ.get('TECH_CONNECTOR_SOURCE_LAYOUT_NORMALIZATION', '1') == '1':
            from tech_connector.services.model_source_transport_service import normalize_model_source_layout
            source = normalize_model_source_layout(source)
        tree = ast.parse(source)
    except SyntaxError as error:
        from tech_connector.services.source_syntax_diagnostic_service import syntax_repair_diagnostic
        return '', ['Independent reference source did not parse: ' + syntax_repair_diagnostic(error)]
    except (ValueError, TypeError, KeyError) as error:
        return '', [f'Independent reference source did not parse: {error}']
    if owner:
        # Ignore echoed definitions of evidenced project siblings. Their bodies
        # are never accepted here; each reference owner is authored separately.
        from tech_connector.services.verified_dependency_echo_service import normalize_verified_dependency_echo
        dependencies=[]
        for _path,_before,body in files:
            try: declarations=ast.parse(body).body
            except SyntaxError: continue
            dependencies.extend({'name':node.name,'signature':node.name+'('+ast.unparse(node.args)+')'} for node in declarations if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name!=owner)
        imports=[node for node in tree.body if isinstance(node,(ast.Import,ast.ImportFrom))]
        without_imports=ast.Module(body=[node for node in tree.body if node not in imports],type_ignores=[])
        trimmed,changed=normalize_verified_dependency_echo(ast.unparse(without_imports),owner,dependencies)
        if changed:
            tree=ast.Module(body=[*imports,*ast.parse(trimmed).body],type_ignores=[])
            source=ast.unparse(tree)
    project_exports = []
    for path,_,body in files:
        exports = {node.name for node in ast.parse(body).body if isinstance(node,ast.FunctionDef)}
        project_exports.append((Path(path).with_suffix('').parts,exports))
    linked_aliases = set()
    class LinkReferenceImports(ast.NodeTransformer):
        def visit_ImportFrom(self, node: ast.ImportFrom):
            parts = tuple((node.module or '').split('.'))
            providers = [exports for path_parts,exports in project_exports
                         if parts and tuple(path_parts[-len(parts):])==parts]
            if len(providers)==1 and all(alias.name in providers[0] for alias in node.names):
                assignments = []
                for alias in node.names:
                    if alias.asname and alias.asname != alias.name:
                        linked_aliases.add(alias.asname)
                        assignments.append(ast.Assign(targets=[ast.Name(id=alias.asname,ctx=ast.Store())],
                                                      value=ast.Name(id=alias.name,ctx=ast.Load())))
                return assignments
            return node
        def visit_FunctionDef(self, node: ast.FunctionDef):
            self.generic_visit(node)
            if not node.body: node.body = [ast.Pass()]
            return node
    tree = LinkReferenceImports().visit(tree)
    ast.fix_missing_locations(tree)
    allowed = {'typing','collections','copy','itertools','functools','math','re','fractions','decimal','pathlib','__future__'}
    from tech_connector.services.reference_path_api_service import missing_path_api_errors
    errors = missing_path_api_errors(tree)
    required = {node.name for _,_,body in files for node in ast.parse(body).body
                if isinstance(node, ast.FunctionDef) and not node.name.startswith('_')}
    public_owners = set(required)
    if owner:
        # A model may echo another supplied API. Its independently generated
        # reference already owns that name, so retain only the requested owner.
        tree.body = [node for node in tree.body if not (
            isinstance(node, ast.FunctionDef) and node.name in public_owners and node.name != owner)]
        required = {owner}
    supplied = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
    if required - supplied:
        errors.append('Missing reference methods: ' + ', '.join(sorted(required - supplied)))
    if owner and supplied - {owner}:
        errors.append('Return only the requested reference function: ' + owner)
    forbidden_file_methods = {'read_text','read_bytes','write_text','write_bytes','open','unlink',
        'mkdir','rmdir','touch','rename','symlink_to','hardlink_to','link_to','iterdir','glob','rglob'}
    path_exports = {'Path','WindowsPath','PosixPath','PurePath','PureWindowsPath','PurePosixPath'}
    path_modules = {alias.asname or alias.name for n in ast.walk(tree) if isinstance(n,ast.Import)
        for alias in n.names if alias.name == 'pathlib'}
    path_constructors = {alias.asname or alias.name for n in ast.walk(tree)
        if isinstance(n,ast.ImportFrom) and n.module == 'pathlib' for alias in n.names
        if alias.name in {'Path','WindowsPath','PosixPath'}}
    path_variables = set()
    def path_receiver(value):
        if isinstance(value,ast.Name): return value.id in path_variables
        if isinstance(value,ast.Call):
            if isinstance(value.func,ast.Name) and value.func.id in path_constructors: return True
            if isinstance(value.func,ast.Attribute) and value.func.attr in {'Path','WindowsPath','PosixPath'}: return True
            if isinstance(value.func,ast.Attribute) and value.func.attr in {'resolve','absolute','joinpath','with_name','with_suffix','relative_to','expanduser'}: return path_receiver(value.func.value)
        if isinstance(value,ast.Attribute) and value.attr == 'parent': return path_receiver(value.value)
        if isinstance(value,ast.BinOp) and isinstance(value.op,ast.Div): return path_receiver(value.left)
        return False
    for _ in range(3):
        for n in ast.walk(tree):
            if isinstance(n,ast.Assign) and path_receiver(n.value):
                path_variables.update(t.id for t in n.targets if isinstance(t,ast.Name))
    for node in ast.walk(tree):
        if isinstance(node,ast.ImportFrom) and node.module == 'pathlib' and any(a.name not in path_exports for a in node.names):
            errors.append('Reference pathlib imports are limited to public path classes, never internal filesystem modules.')
        if isinstance(node,ast.Attribute) and isinstance(node.value,ast.Name) and node.value.id in path_modules and node.attr not in path_exports:
            errors.append('Reference pathlib access is limited to public path classes, never internal filesystem modules.')
        if isinstance(node,ast.Call):
            direct = isinstance(node.func,ast.Attribute) and node.func.attr in forbidden_file_methods
            direct = direct or (isinstance(node.func,ast.Attribute) and node.func.attr == 'replace' and path_receiver(node.func.value))
            indirect = (isinstance(node.func,ast.Name) and node.func.id == 'getattr' and len(node.args)>1
                and isinstance(node.args[1],ast.Constant) and (node.args[1].value in forbidden_file_methods
                    or (node.args[1].value == 'replace' and path_receiver(node.args[0]))))
            if direct or indirect:
                errors.append('Reference must not access file contents, modify or enumerate the filesystem; path metadata and lexical operations only. Forbidden call at line '+str(getattr(node,'lineno',0))+': '+ast.unparse(node)[:180])
            if (isinstance(node.func,ast.Name) and node.func.id == 'getattr' and node.args
                and isinstance(node.args[0],ast.Name) and node.args[0].id in path_modules):
                errors.append('Reference must use explicit public path classes, not dynamic pathlib module lookup.')
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = [alias.name for alias in node.names] if isinstance(node, ast.Import) else [node.module or '']
            if isinstance(node, ast.ImportFrom) and node.level or any(module.split('.')[0] not in allowed for module in modules):
                errors.append('Reference imports must be approved standard-library modules, never the project.')
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {
            'open','eval','exec','compile','__import__','globals','locals','vars',
        }:
            errors.append('Reference code must not inspect or execute external/project code.')
    for node in tree.body:
        if isinstance(node,(ast.Assign,ast.AnnAssign)):
            if (isinstance(node,ast.Assign) and isinstance(node.value,ast.Name)
                    and any(isinstance(target,ast.Name) and target.id in linked_aliases for target in node.targets)):
                continue
            try:
                ast.literal_eval(node.value)
            except (ValueError,TypeError):
                errors.append('Reference module constants must be literal values.')
            continue
        if not isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef)) and not (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value,str)
        ):
            errors.append('Keep executable statements inside reference methods; no module-level examples.')
    if owner and requirements:
        from tech_connector.services.ordered_reference_validation_service import unordered_reference_output_error
        from tech_connector.services.empty_output_service import unpopulated_collection_error
        ordered_error=unordered_reference_output_error(tree,owner,requirements)
        if ordered_error: errors.append(ordered_error)
        reference_owner=next((node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name==owner),None)
        from tech_connector.services.reference_contract_guard_service import reference_contract_guard_errors
        errors.extend(reference_contract_guard_errors(reference_owner,requirements,delegated_names=(public_owners-{owner})|linked_aliases))
        empty_error=unpopulated_collection_error(reference_owner,' '.join(requirements))
        if empty_error: errors.append(empty_error)
        from tech_connector.services.prompt_clause_semantics_service import explicit_none_rejection_exceptions
        explicit_none = any(explicit_none_rejection_exceptions(clause) for clause in requirements)
        if explicit_none and reference_owner is not None:
            has_identity_guard = any(isinstance(item,ast.Compare)
                and any(isinstance(op,(ast.Is,ast.IsNot)) for op in item.ops)
                and any(isinstance(value,ast.Constant) and value.value is None for value in [item.left,*item.comparators])
                for statement in reference_owner.body for item in ast.walk(statement))
            if not has_identity_guard:
                errors.append('Independent reference protocol: the original clause explicitly says only None is missing/invalid with a named exception. Include a direct None identity guard in the reference, raise that requested exception, and retain all explicitly allowed falsey values. Do not copy the rejected pre-edit behavior.')
    from tech_connector.services.local_callable_shadowing_service import local_callable_shadowing_errors
    for reference_function in ast.walk(tree):
        if isinstance(reference_function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            errors.extend('Independent reference ' + reference_function.name + ': ' + error
                          for error in local_callable_shadowing_errors(reference_function))
    from tech_connector.services.project_edit_agent_part_03 import _unresolved_generated_names
    class RuntimeOnlyReference(ast.NodeTransformer):
        def visit_arg(self, node):
            node.annotation = None
            return node
        def visit_FunctionDef(self, node):
            self.generic_visit(node)
            node.returns = None
            return node
        def visit_AnnAssign(self, node):
            return ast.copy_location(ast.Assign(targets=[node.target], value=node.value), node) if node.value is not None else ast.copy_location(ast.Pass(), node)
    runtime_tree = RuntimeOnlyReference().visit(copy.deepcopy(tree))
    unresolved = set(_unresolved_generated_names(runtime_tree)) - public_owners - linked_aliases
    if unresolved:
        errors.append('Independent reference has undefined runtime names: ' + ', '.join(sorted(unresolved))
                      + '. Import required approved standard-library names inside the reference owner; '
                      'never assume production globals are available in its isolated namespace.')
    return (ast.unparse(tree).rstrip()+'\n' if not errors else ''), list(dict.fromkeys(errors))


def combine_references(sources: list[str], files: list[tuple[str,str,str]]) -> tuple[str,list[str]]:
    """Combine independently authored functions in an isolated module namespace.

    :param sources: Model-written per-function source fragments.
    :param files: Public candidate interfaces only, for completeness validation.
    :return: Complete reference source and isolation/undefined-binding errors.
    """
    from tech_connector.services.project_edit_agent_part_03 import _unresolved_generated_names
    statements = []; seen = set()
    for source in sources:
        for node in ast.parse(source).body:
            key = ast.dump(node,include_attributes=False)
            if key not in seen:
                statements.append(node); seen.add(key)
    statements.sort(key=lambda node: 0 if isinstance(node,ast.ImportFrom) and node.module=='__future__' else 1)
    tree = ast.Module(body=statements,type_ignores=[])
    # These functions are executable oracles, not the project's typed API.
    # Remove annotation-only evaluation without changing any runtime algorithm.
    class EraseAnnotations(ast.NodeTransformer):
        def visit_arg(self, node: ast.arg) -> ast.AST:
            node.annotation = None
            return node
        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
            self.generic_visit(node)
            node.returns = None
            return node
        def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
            return ast.copy_location(ast.Assign(targets=[node.target],value=node.value),node) if node.value is not None else ast.copy_location(ast.Pass(),node)
    tree = EraseAnnotations().visit(tree)
    ast.fix_missing_locations(tree)
    source,errors = parse_reference(json.dumps({'source':ast.unparse(tree)}),files)
    if not errors:
        unresolved = _unresolved_generated_names(tree)
        if unresolved:
            errors.append('Reference functions share a namespace; bind these names without project imports: ' + ', '.join(unresolved))
    return source if not errors else '',errors


def reference_fixture_source(source: str) -> str:
    """Load validated model reference code in a separate global namespace.

    :param source: Independent model-written program, never candidate code.
    :return: Generic fixture loader and comparison helper, without domain logic.
    """
    return (f'{REFERENCE_NAMESPACE} = {{}}\n'
            f'exec(compile({source!r}, "<independent_model_reference>", "exec"), {REFERENCE_NAMESPACE})\n'
            + REFERENCE_EVALUATOR)


def normalize_reference_assertions(tree: ast.Module, owner_bindings: dict[str, str],
                                   test_name: str = 'generated_test',
                                   test_names: set[str] | None = None) -> int:
    """Wire model-written equality observations to independently computed values.

    :param tree: Disposable test module or body.
    :param owner_bindings: Verified imported callable spellings mapped to reference methods.
    :param test_name: Name used for a single body before unittest wrapping.
    :param test_names: Optional exact methods permitted to use differential observations.
    :return: Count of equality observations bound to the reference.
    """
    count = 0

    def target(call: ast.AST) -> str:
        return owner_bindings.get(call.func.id,'') if isinstance(call,ast.Call) and isinstance(call.func,ast.Name) else ''

    def executable_nodes(nodes):
        for node in nodes:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                continue
            yield node
            yield from executable_nodes(ast.iter_child_nodes(node))

    def process(statements: list[ast.stmt], test_name: str) -> list[ast.stmt]:
        nonlocal count
        # A disposable reference must never consume the real iterator fixture
        # before production. Keep generator/iterator equivalence tests intact.
        nodes=list(executable_nodes(statements))
        iterator_names=set()
        def iterator_expression(value):
            return any(isinstance(node,(ast.GeneratorExp,ast.Yield,ast.YieldFrom))
                or isinstance(node,ast.Name) and node.id in iterator_names
                or isinstance(node,ast.Call) and isinstance(node.func,ast.Name)
                and node.func.id in {'iter','map','filter','zip','enumerate'} for node in ast.walk(value))
        for node in nodes:
            if isinstance(node,ast.Assign) and iterator_expression(node.value):
                iterator_names.update(item.id for item in node.targets if isinstance(item,ast.Name))
        # Functions retain their closure under deepcopy; running an oracle on
        # the same callback can consume its state before candidate execution.
        # Keep these authored assertions intact. The separate reference-only
        # preflight still checks their fixtures in a fresh interpreter.
        callback_names = {node.name for node in statements
                          if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        def callback_expression(value: ast.AST) -> bool:
            return any(isinstance(child, ast.Lambda)
                       or isinstance(child, ast.Name) and child.id in callback_names
                       or isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                       and child.func.id in {'Mock', 'MagicMock'}
                       for child in ast.walk(value))
        # Propagate aliases and containers to a fixed point, independent of
        # traversal order. No fixture code is executed during this analysis.
        for _ in range(len(nodes) + 1):
            before = len(callback_names)
            for node in nodes:
                if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and callback_expression(node.value):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    callback_names.update(child.id for item in targets for child in ast.walk(item)
                                          if isinstance(child, ast.Name))
            if len(callback_names) == before:
                break
        if any(target(node) and any(iterator_expression(value) or callback_expression(value)
               for value in [*node.args, *(item.value for item in node.keywords)])
               for node in nodes if isinstance(node, ast.Call)):
            return statements
        output = []
        bindings: dict[str,str] = {}
        actual_bindings: set[str] = set()
        sequence = 0

        def expected(call: ast.Call, method: str) -> tuple[str,ast.Assign]:
            nonlocal sequence
            sequence += 1
            name = '_tc_expected_' + str(sequence)
            class ReferenceInputs(ast.NodeTransformer):
                def visit_Call(self,node):
                    self.generic_visit(node)
                    if isinstance(node.func,ast.Name) and node.func.id=='_tc_require_leaf_fixture' and node.args:
                        return node.args[0]
                    return node
            reference_inputs=ReferenceInputs()
            invocation = ast.Call(func=ast.Name(id='_tc_reference_value',ctx=ast.Load()),args=[
                ast.Subscript(value=ast.Name(id=REFERENCE_NAMESPACE,ctx=ast.Load()),slice=ast.Constant(value=method),ctx=ast.Load()),
                ast.Tuple(elts=[reference_inputs.visit(copy.deepcopy(value)) for value in call.args],ctx=ast.Load()),
                ast.Dict(keys=[ast.Constant(value=keyword.arg) if keyword.arg is not None else None for keyword in call.keywords],
                         values=[reference_inputs.visit(copy.deepcopy(keyword.value)) for keyword in call.keywords]),
                ast.Constant(value=test_name),
            ],keywords=[])
            return name, ast.Assign(targets=[ast.Name(id=name,ctx=ast.Store())],value=invocation)

        for statement in statements:
            if isinstance(statement,(ast.FunctionDef,ast.AsyncFunctionDef)):
                if statement.name.startswith('test_') and (test_names is None or statement.name in test_names):
                    statement.body = process(statement.body,statement.name)
            elif isinstance(statement,ast.ClassDef):
                statement.body = process(statement.body,test_name)
            elif isinstance(statement,ast.Assign):
                for item in statement.targets:
                    if isinstance(item,ast.Name):
                        bindings.pop(item.id,None)
                        actual_bindings.discard(item.id)
                method = target(statement.value)
                if method and len(statement.targets)==1 and isinstance(statement.targets[0],ast.Name):
                    actual_bindings.add(statement.targets[0].id)
                    name, assignment = expected(statement.value,method)
                    if not (output and ast.dump(output[-1],include_attributes=False)
                            == ast.dump(assignment,include_attributes=False)):
                        output.append(assignment)
                    bindings[statement.targets[0].id] = name
            elif isinstance(statement,ast.Expr) and isinstance(statement.value,ast.Call):
                assertion = statement.value
                method = target(assertion)
                if method:
                    name,assignment=expected(assertion,method)
                    output.append(assignment)
                    statement=ast.Expr(value=ast.Call(
                        func=ast.Attribute(value=ast.Name(id='self',ctx=ast.Load()),attr='assertEqual',ctx=ast.Load()),
                        args=[assertion,ast.Name(id=name,ctx=ast.Load())],keywords=[]))
                    count+=1
                if (isinstance(assertion.func,ast.Attribute) and assertion.func.attr == 'assertEqual'
                        and len(assertion.args)>=2):
                    if all(target(arg) or isinstance(arg,ast.Name) and arg.id in actual_bindings
                           for arg in assertion.args[:2]):
                        output.append(statement)
                        continue
                    for index in (0,1):
                        actual = assertion.args[index]
                        if isinstance(actual,ast.Name) and actual.id in bindings:
                            assertion.args[1-index] = ast.Name(id=bindings[actual.id],ctx=ast.Load())
                            count += 1
                            break
                        method = target(actual)
                        if method:
                            name, assignment = expected(actual,method)
                            if not (output and ast.dump(output[-1],include_attributes=False)
                                    == ast.dump(assignment,include_attributes=False)):
                                output.append(assignment)
                            assertion.args[1-index] = ast.Name(id=name,ctx=ast.Load())
                            count += 1
                            break
            elif (isinstance(statement,ast.Assert) and isinstance(statement.test,ast.Compare)
                    and len(statement.test.ops)==1 and isinstance(statement.test.ops[0],ast.Eq)
                    and len(statement.test.comparators)==1):
                comparison=statement.test
                operands=[comparison.left,comparison.comparators[0]]
                if not all(target(arg) or isinstance(arg,ast.Name) and arg.id in actual_bindings for arg in operands):
                    for index,actual in enumerate(operands):
                        name=bindings.get(actual.id,'') if isinstance(actual,ast.Name) else ''
                        method=target(actual)
                        if method:
                            name,assignment=expected(actual,method)
                            if not (output and ast.dump(output[-1],include_attributes=False)==ast.dump(assignment,include_attributes=False)):
                                output.append(assignment)
                        if name:
                            operands[1-index]=ast.Name(id=name,ctx=ast.Load())
                            comparison.left,comparison.comparators[0]=operands
                            count+=1
                            break
            for field in ('body','orelse','finalbody'):
                if not isinstance(statement,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                    if isinstance(statement,ast.Try):
                        break
                    if isinstance(statement,ast.With) and any(
                        isinstance(item.context_expr,ast.Call)
                        and isinstance(item.context_expr.func,ast.Attribute)
                        and item.context_expr.func.attr in {'assertRaises','assertRaisesRegex'}
                        for item in statement.items
                    ):
                        break
                    value = getattr(statement,field,None)
                    if isinstance(value,list) and value:
                        setattr(statement,field,process(value,test_name))
            output.append(statement)
        return output

    tree.body = process(tree.body,test_name)
    ast.fix_missing_locations(tree)
    return count
