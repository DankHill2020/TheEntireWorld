"""Build test requests and combine generated test modules."""
from __future__ import annotations

import ast
import copy
import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.proof.requirements import _expanded_ephemeral_behavior_rows


def _merge_ephemeral_harness_sources(sources: list[str]) -> str:
    """Merge independently generated unittest capsules without duplicate owners."""

    imports: list[ast.stmt] = []
    import_keys: set[str] = set()
    classes: dict[str, ast.ClassDef] = {}
    class_order: list[str] = []
    other_statements: list[ast.stmt] = []
    reference_statements: set[str] = set()
    reference_tests: dict[str,str] = {}
    fixture_guards: dict[str,dict] = {}
    main_guard: ast.If | None = None
    for source in sources:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            # A malformed disposable capsule is untrusted validation input.
            # Omit it so coverage parsing can request only the missing proof
            # without crashing or mutating the validated production candidate.
            continue
        for statement in tree.body:
            if isinstance(statement,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='__TECH_CONNECTOR_FIXTURE_GUARDS__' for target in statement.targets):
                try: fixture_guards.update(ast.literal_eval(statement.value))
                except (ValueError,TypeError): pass
                continue
            if isinstance(statement,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='__TECH_CONNECTOR_REFERENCE_TESTS__' for target in statement.targets):
                try:
                    reference_tests.update(ast.literal_eval(statement.value))
                except (ValueError,TypeError):
                    pass
                continue
            reference_bootstrap = (
                isinstance(statement,ast.Assign) and any(isinstance(target,ast.Name) and target.id=='_tc_model_reference' for target in statement.targets)
                or isinstance(statement,ast.FunctionDef) and statement.name in {'_tc_reference_value','_tc_require_leaf_fixture'}
                or isinstance(statement,ast.Expr) and isinstance(statement.value,ast.Call)
                and isinstance(statement.value.func,ast.Name) and statement.value.func.id=='exec'
                and any(isinstance(node,ast.Name) and node.id=='_tc_model_reference' for node in ast.walk(statement))
            )
            if reference_bootstrap:
                key = ast.dump(statement,include_attributes=False)
                if key in reference_statements:
                    continue
                reference_statements.add(key)
            if isinstance(statement, (ast.Import, ast.ImportFrom)):
                key = ast.dump(statement, include_attributes=False)
                if key not in import_keys:
                    import_keys.add(key)
                    imports.append(statement)
                continue
            if isinstance(statement, ast.ClassDef):
                existing = classes.get(statement.name)
                if existing is None:
                    classes[statement.name] = statement
                    class_order.append(statement.name)
                else:
                    existing_method_names = {
                        node.name
                        for node in existing.body
                        if isinstance(
                            node,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                    }
                    existing.body.extend(
                        node
                        for node in statement.body
                        if not (
                            isinstance(
                                node,
                                (ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and node.name in existing_method_names
                        )
                    )
                continue
            if (
                isinstance(statement, ast.If)
                and isinstance(statement.test, ast.Compare)
                and isinstance(statement.test.left, ast.Name)
                and statement.test.left.id == "__name__"
            ):
                main_guard = main_guard or statement
                continue
            other_statements.append(statement)
    body = [
        *imports,
        *other_statements,
        *([ast.Assign(targets=[ast.Name(id='__TECH_CONNECTOR_REFERENCE_TESTS__',ctx=ast.Store())],
                      value=ast.parse(repr(reference_tests),mode='eval').body)] if reference_tests else []),
        *([ast.Assign(targets=[ast.Name(id='__TECH_CONNECTOR_FIXTURE_GUARDS__',ctx=ast.Store())],
                      value=ast.parse(repr(fixture_guards),mode='eval').body)] if fixture_guards else []),
        *(classes[name] for name in class_order),
    ]
    if main_guard is not None:
        body.append(main_guard)
    merged = ast.Module(body=body, type_ignores=[])
    ast.fix_missing_locations(merged)
    return ast.unparse(merged).rstrip() + "\n"


def _compact_ephemeral_behavior_rows_for_prompt(
    behavior_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Remove only repeated planner boilerplate from disposable proof prompts.

    The original rows remain authoritative for parsing and preflight. Custom
    step instructions and all ordered facts/assertions are passed unchanged.
    """

    compacted: list[dict[str, Any]] = []
    for row in behavior_rows:
        operation = str(row.get("operation") or "")
        compact_row = dict(row)
        steps: list[Any] = []
        for step in row.get("execution_steps") or []:
            if not isinstance(step, dict):
                steps.append(step)
                continue
            compact_step = dict(step)
            instruction = str(step.get("instruction") or "")
            generic_instructions = {
                f"Construct the caller-visible inputs needed to prove this exact approved operation without invoking it: {operation}": "Construct caller-visible inputs without invoking the owner.",
                f"Invoke the approved callable with inputs that exercise this exact operation and retain its result: {operation} Apply these approved mechanics: Implement the approved callable as one atomic operation and return, preserve, or reject exactly as required by this authoritative clause: {operation}": "Invoke the approved owner and retain its result.",
                f"Observe and assert the exact approved postcondition immediately after the action: {operation}": "Assert the approved postcondition immediately after the action.",
            }
            compact_step["instruction"] = generic_instructions.get(
                instruction, instruction
            )
            steps.append(compact_step)
        compact_row["execution_steps"] = steps
        compacted.append(compact_row)
    return compacted


def _is_simple_module_function_proof(
    generated_files: list[tuple[str, str, str]],
) -> bool:
    """Select compact proof for a small standard-library/project function set."""

    if not 1 <= len(generated_files) <= 8:
        return False
    try:
        trees = [ast.parse(source) for _path, _original, source in generated_files]
    except SyntaxError:
        return False
    if not 1 <= sum(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    for tree in trees for node in tree.body) <= 4:
        return False
    if any(isinstance(node, ast.ClassDef) for tree in trees for node in ast.walk(tree)):
        return False
    allowed_imports = {
        "typing", "pathlib", "re", "os", "collections", "math",
        "itertools", "functools", "operator", "enum", "dataclasses",
    }
    approved_paths = {Path(path).resolve() for path, _original, _source in generated_files}
    for path, tree in zip((entry[0] for entry in generated_files), trees):
        for node in tree.body:
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    parent = Path(path).resolve().parent
                    for _ in range(node.level - 1):
                        parent = parent.parent
                    targets = [node.module] if node.module else [alias.name for alias in node.names]
                    if not all(target and (
                        parent.joinpath(*target.split('.')).with_suffix('.py') in approved_paths
                        or parent.joinpath(*target.split('.'), '__init__.py') in approved_paths
                    ) for target in targets):
                        return False
                    continue
                modules = [node.module or ""]
            else:
                continue
            if any(
                module.split(".", 1)[0] not in allowed_imports
                and not any(
                    module and tuple(Path(path).with_suffix('').parts[-len(module.split('.')):])
                    == tuple(module.split('.'))
                    for path, _original, _source in generated_files
                )
                for module in modules
            ):
                return False
    return True


_SIMPLE_MODULE_FUNCTION_PROOF_PROMPT = (
    "Return Python source for one disposable unittest module. Exercise the generated "
    "module-level functions through their public APIs without copying their implementation. "
    "Use each supplied opaque test_name exactly once and prove only its bound contracts. "
    "When a bound contract includes counterexample_obligations, exercise every listed "
    "case with its own request-authorized fixture and direct assertion. "
    "Follow each exact bound requirement and assert its stated result immediately after "
    "the action. Derive literal expected values from valid fixtures and the approved "
    "request independently of production. "
    "For numeric fixtures prefer tiny integers and the minimum transitions needed "
    "to prove the clause. When the user supplies a mathematical expression, put "
    "that exact expression with fixture literals substituted in the expected "
    "assertion instead of doing mental arithmetic. Never call production to "
    "calculate an expected value. "
    "For sequential updates, carry each updated state into "
    "the next operation when deriving expected values; do not restart from the "
    "original state. A per-item result has exactly one output per input item; "
    "do not include the initial seed state unless explicitly requested. "
    "For a caller that delegates each item to an imported collaborator, isolate "
    "that collaborator with unittest.mock.patch at the actual production lookup "
    "binding. Set side_effect to explicit distinct results, assert the caller "
    "returns those results, and assert later calls receive the preceding result "
    "when the contract requires a stateful sequence. This proves the caller's "
    "integration without recomputing the collaborator's domain arithmetic. "
    "Test that collaborator's own algorithm separately through its real API. "
    "The owner_execution.collaborator_bindings list gives exact verified patch "
    "targets. For positive caller tests use those targets, not hand-computed "
    "integration arithmetic. Example pattern: with patch(binding, side_effect=[7, 4]) "
    "as step: result=caller(seed, two_inputs); assert result==(7,4); assert "
    "step.call_args_list==[call(seed, first_input), call(7, second_input)]. "
    "Adapt the real signature and container shape from the request. For a rejection "
    "clause leave the real validation collaborator active rather than mocking it. "
    "Missing/default/leaf behavior is a positive case when the "
    "request permits it; the word missing alone never authorizes rejection. "
    "Python bool is a subclass of int: when "
    "a bound contract requires a strict integer or excludes bool, explicitly test "
    "True and False rejection as well as a valid integer. Do not infer that an "
    "isinstance(value, int) check rejects booleans. Assert a rejection only when that capsule's "
    "contract requires one. Validation does not mean every input raises: rejection "
    "fixtures must contain an explicitly forbidden value from the original request. "
    "Exhausted capacity, zero remaining health, or an empty iterable are not invalid "
    "unless the original request forbids them. To prove validation continues after "
    "exhaustion, put a request-forbidden field in a later row; do not reject valid "
    "rows merely because cumulative demand exceeds capacity. "
    "Vary only the rejected input and assert only the exception "
    "type unless a message is specified. For a positive or non-mutation contract, call "
    "with valid input and assert the returned value and unchanged caller input. For "
    "non-mutation, take copy.deepcopy of the caller input before invoking the function "
    "and compare that input to its saved copy afterward. "
    "For generator inputs, snapshot the backing list and pass a new iterator over "
    "it; never deepcopy an iterator or consume it to derive expected results. "
    "Returned items may have a different type from input items: never prove non-mutation by comparing or zipping "
    "the return value with the input collection. Preserve "
    "str(fbx_path) as the source-file value when the request specifies it. Build expected "
    "filesystem paths with pathlib.Path and str, not escaped Windows literals. "
    "A /Game path is a virtual asset path: normalize and join it as a string, "
    "never as a filesystem Path. Honor explicitly allowed trailing slashes; "
    "never reject an allowed value in a test fixture. Import only real "
    "module-level symbols. Do not patch the function, access the network, sleep, or "
    "write into the project. Keep fixtures and assertions concise."
)


_MULTI_MODULE_FUNCTION_PROOF_PROMPT = (
    'Write a concise disposable unittest module. Use the exact supplied test_name '
    'and call its real public owner. Prove only the bound original requirement. '
    'The original request defines behavior; interfaces define names and signatures. '
    'For positive caller tests, patch only a verified collaborator_binding, set '
    'controlled return_value or side_effect results, and assert forwarding, output and required '
    'state flow using unittest.mock.call. Never patch the owner under test. '
    'For rejection tests, leave validation collaborators real; vary only the invalid '
    'input. Assert exception type, never an invented message. A positive clause '
    'does not authorize exceptions. Derive expectations independently from the '
    'request. Scope assertions to the bound clause: validation tests check rejection '
    'without unrelated numeric success assertions. A per-item result has exactly one output per input; empty iteration yields no per-item outputs, not the initial seed, unless the request explicitly includes that seed. Initial-state validation with empty input does not authorize adding an output. Nonmutation tests compare input '
    'snapshots without asserting an invented return value. Generator support tests '
    'compare a fresh generator with a list containing the same values. For caller '
    'forwarding use collaborator side_effect values as the expected outputs, never '
    'recalculate the collaborator algorithm. Dependency order tests assert each '
    'dependency precedes its dependent, not alphabetical or root-first order. '
    'request. Use its explicit formula with fixture literals where available. '
    'Sequential state uses the previous result; per-item output excludes the seed '
    'unless requested. Use tiny fixtures. For nonmutation snapshot the input before '
    'the call; for generators snapshot the backing list and pass a new iterator. '
    'Import every test helper you use. No comments, test docstrings, unrelated '
    'tests, network, host SDKs or project writes. Return raw Python only.'
)


def _build_ephemeral_behavior_harness_stage(**kwargs):
    isolated_body = kwargs.pop('isolated_body', False)
    independent_reference_source = kwargs.pop('independent_reference_source','')
    verified_fixture_examples = kwargs.pop('verified_fixture_examples',{})
    stage, ids = _build_ephemeral_behavior_harness_stage_legacy(**kwargs)
    import os
    if (stage is not None and independent_reference_source
            and (os.environ.get('TECH_CONNECTOR_BATCH_BODY_PROOFS') == '1' or os.environ.get('TECH_CONNECTOR_FIXTURE_PROBE_PROOFS') == '1')
            and _is_simple_module_function_proof(kwargs['generated_files'])):
        from tech_connector.services.batch_body_proof_service import build_body_batch_stage
        if os.environ.get('TECH_CONNECTOR_FIXTURE_PROBE_PROOFS') == '1':
            from tech_connector.services.fixture_probe_proof_service import build_fixture_probe_stage
            build_body_batch_stage = build_fixture_probe_stage
        fixture_kwargs = {'verified_examples':verified_fixture_examples} if os.environ.get('TECH_CONNECTOR_FIXTURE_PROBE_PROOFS') == '1' else {}
        batched = build_body_batch_stage(stage, kwargs['generated_files'], kwargs['project_root'],
                                        kwargs['prompt'], independent_reference_source, **fixture_kwargs)
        if batched is not None:
            return batched, ids
    if stage is not None and (isolated_body or len(kwargs['generated_files']) > 1) and _is_simple_module_function_proof(kwargs['generated_files']):
        from tech_connector.services.proof_collaborator_service import module_function_proof_interface
        stage = replace(stage, system_prompt=_MULTI_MODULE_FUNCTION_PROOF_PROMPT,
                        user_prompt=json.dumps({
                            'original_request': kwargs['prompt'],
                            'scope': 'Prove only the supplied bound requirements using the exact test_name. Return a unittest module.',
                            'public_interfaces': [{
                                'path': str(Path(path).resolve().relative_to(Path(kwargs['project_root']).resolve())),
                                'interface': module_function_proof_interface(source),
                            } for path, _original, source in kwargs['generated_files']],
                            'bound_requirements': [{key: row.get(key) for key in (
                                'behavior_id', 'test_name', 'requirement_text', 'owner_execution',
                                'counterexample_obligations',
                            )} for row in stage.metadata.get('behavior_rows', [])],
                        }, ensure_ascii=True))
        rows = stage.metadata.get('behavior_rows', [])
        if len(rows) == 1:
            clause = str(rows[0].get('requirement_text') or '')
            execution = rows[0].get('owner_execution') or {}
            focus = ''
            if any(case.get("case") == "aliasing_and_mutation" for case in rows[0].get("counterexample_obligations") or []):
                focus = ('Call the owner with valid mutable inputs, snapshot those inputs with deepcopy first, '
                         'and assert the snapshots equal the inputs after the call. Do not assert numeric return values.')
            elif re.search(r'\b(?:validat|reject|invalid|raise)\w*\b', clause, re.I):
                focus = ('Use self.assertRaises for the invalid inputs specified by this clause. '
                         'All other inputs must be valid. Validation alone does not mean rejection: the fixture must contain an explicitly forbidden value from the original request. Exhausted state is valid unless forbidden. Do not assert numeric success outputs. '
                         'If empty input is mentioned, exercise INVALID initial state with empty input.')
            elif re.search(r'\bgenerators?\b', clause, re.I):
                focus = ('Prove representation equivalence: use the same valid backing values once as a list '
                         'and once as a fresh generator, then assert the two public results are equal. '
                         'This metamorphic comparison proves generator support; it is not an independent '
                         'algorithm oracle. Do not invent a traversal-order or numeric result literal.')
            elif 'depend' in clause.casefold() and re.search(r'\bbefore\b|\bdepth[- ]first\b', clause, re.I):
                focus = ('Use a tiny acyclic dependency fixture. Assert dependency-before-dependent with '
                         'result.index(dependency) < result.index(dependent), plus reachable membership '
                         'and uniqueness. Do not guess a root-first expected tuple. For stable root order '
                         'use independent leaf roots and compare the result to their supplied order.')
            elif re.search(r'\bReturn\s+\w+\s*\(', clause):
                focus = ('This clause supplies the expected formula. Assign tiny fixture variables, '
                         'then put that exact formula in the expected expression. Do not replace the '
                         'formula with a mentally calculated numeric literal or a rejection assertion.')
            elif execution.get('collaborator_bindings'):
                focus = ('This is a caller integration test. Use patch on the supplied collaborator binding. '
                         'Set return_value to one explicit stub value of the collaborator return type. '
                         'Derive expected caller output only from that stub value. '
                         'Do not calculate domain arithmetic or use literal domain results. '
                         'Use nonempty valid inputs to test per-item output; no seed output is requested. '
                         'Use assert_any_call for forwarded item calls, allowing separate validation calls. '
                         'For a stateful caller, verify that the first item receives the seed and the '
                         'next item receives the stub result. Do not use a finite side_effect list, '
                         'which separate validation calls could exhaust. '
                         'Use exactly one positive scenario, with actual valid item shapes from the request. '
                         'Define the stub value once and use that variable in both return_value and expected output. '
                         'Do not add a second arithmetic-based scenario. '
                         'Use a local with patch(...) as collaborator context, never self fields. '
                         'Verified patch target(s): ' + ', '.join(
                             str(binding.get('binding') or '') for binding in execution['collaborator_bindings']))
                stage = replace(stage, metadata={**stage.metadata, 'proof_fixture_kind':'collaborator'})
            if focus:
                stage = replace(stage, user_prompt=stage.user_prompt + '\nCURRENT TEST ONLY: ' + clause + '\n' + focus,
                                metadata={**stage.metadata, 'proof_authoring_focus':focus})
        test_names = {str(row.get('test_name') or '') for row in stage.metadata.get('behavior_rows', [])}
        if len(test_names) == 1:
            needed = (len(stage.system_prompt) + len(stage.user_prompt) + 500) // 3 + 1024 + 384
            stage = replace(stage, num_predict=1024, num_ctx=4096 if needed <= 4096 else 8192,
                            metadata={**stage.metadata, 'compact_function_proof':True})
    if stage is not None and (isolated_body or os.environ.get('TECH_CONNECTOR_SINGLE_BODY_PROOFS') == '1'):
        rows = stage.metadata.get('behavior_rows', [])
        if (len(rows) == 1 or (os.environ.get('TECH_CONNECTOR_OWNER_PROOF_SUITES') == '1' and rows and len({row.get('test_name') for row in rows}) == 1)) and _is_simple_module_function_proof(kwargs['generated_files']):
            execution = rows[0].get('owner_execution') or {}
            owners = rows[0].get('production_owners') or []
            if len(owners) == 1 and not execution.get('class_name'):
                module = '.'.join(Path(owners[0]['path']).resolve().relative_to(Path(kwargs['project_root']).resolve()).with_suffix('').parts)
                body_schema = {'type':'object', 'properties':{'body':{'type':'string','minLength':1}},
                               'required':['body'], 'additionalProperties':False}
                stage = replace(stage, response_format=body_schema, metadata={**stage.metadata,
                    'single_body_proof':{'module':module,'owner':execution['callable_name'],'test_name':rows[0]['test_name']}},
                    user_prompt=stage.user_prompt.replace(
                        'Return a unittest module.',
                        'Return JSON with only a body string containing statements for this one method.'),
                    system_prompt=(
                        'Return JSON only: {"body":"Python statements for one unittest method"}. '
                        'The framework already imports the real function as target and creates '
                        'the exact unittest method. Write only its body, using self.assertEqual, '
                        'self.assertRaises, etc. Do not write def, class, main guard, or imports. '
                        'There is no setUp and no self fields. Always invoke target(...), never '
                        'self.<function>(...). Only unittest assertion methods exist on self. '
                        'Use concrete inputs matching the public signature and the approved request. '
                        'Do not add representations, edge cases or coercions outside this clause. '
                        'Use iterators and generators only when their support is explicitly required. '
                        'Call target with its actual signature. patch, call, deepcopy, Mock, and '
                        'MagicMock are available when used. Prove only the bound original clause. '
                        'For a positive caller test use verified collaborator bindings with '
                        'an explicit mock return_value; verify state forwarding. Never mock '
                        'target itself. Rejection fixtures must vary only the invalid input and '
                        'assert the specified exception type, not a message. Positive clauses '
                        'use valid fixtures. Derive expected values independently from the '
                        'request; use supplied mathematical formulas directly. Per-item output '
                        'has no initial seed element unless requested. Scope assertions to '
                        'the bound clause: validation checks rejection without unrelated '
                        'numeric success assertions; nonmutation compares snapshots without '
                        'an unrelated return assertion; generator support compares list and '
                        'fresh generator results. A mocked collaborator supplies the expected '
                        'return; do not recalculate its algorithm. Keep the body concise.'
                    ))
    if (stage is not None and stage.metadata.get('single_body_proof')
            and stage.metadata.get('proof_fixture_kind') == 'collaborator'
            and os.environ.get('TECH_CONNECTOR_FIXED_COLLABORATOR_FIXTURES') == '1'):
        row = stage.metadata['behavior_rows'][0]
        bindings = (row.get('owner_execution') or {}).get('collaborator_bindings') or []
        clause = str(row.get('requirement_text') or '')
        if len(bindings) == 1 and 'cycle' not in clause.casefold():
            return_type = str(bindings[0].get('return_annotation') or '')
            owner_return_type = ''
            owner_symbol = stage.metadata['single_body_proof']['owner']
            for _,_,source in kwargs['generated_files']:
                for declaration in ast.parse(source).body:
                    if isinstance(declaration, ast.FunctionDef) and declaration.name == owner_symbol:
                        owner_return_type = ast.unparse(declaration.returns) if declaration.returns else ''
            fixture = {**stage.metadata['single_body_proof'], 'collaborator_binding':bindings[0]['binding'],
                       'collaborator_return_type':return_type}
            schema = {'type':'object','properties':{
                'stub_expression':{'type':'string','minLength':1},'body':{'type':'string','minLength':1}},
                'required':['stub_expression','body'],'additionalProperties':False}
            stage = replace(stage, response_format=schema,
                metadata={**stage.metadata,'single_body_proof':fixture,'proof_authoring_focus':''},
                user_prompt=stage.user_prompt.split('\nCURRENT TEST ONLY:',1)[0].replace(
                    'Return JSON with only a body string containing statements for this one method.',
                    'Return JSON with stub_expression and body; the collaborator fixture is supplied.')
                    + '\nCURRENT TEST ONLY: ' + clause,
                system_prompt=(
                    'Return JSON with exactly stub_expression and body. stub_expression is a Python '
                    'literal for ONE fake helper result of the required return type, chosen by you. '
                    'The framework imports the real owner as target and patches the verified helper '
                    'to return that literal. Inside your test body stub_value holds that literal and '
                    'collaborator is an observer mock. Never invoke collaborator directly. '
                    'Call result = target(actual inputs), then assert the requested result. '
                    'Use collaborator.assert_any_call only to observe calls made by target. '
                    'Write only Python statements using target(...), '
                    'self.assertEqual and collaborator.assert_any_call. Never use self function fields. '
                    'Do not create patches or configure side_effect: the mock is already active. '
                    'Expected caller output must use stub_value directly, not domain arithmetic or '
                    'a separate literal. Use exactly one valid nonempty fixture; for repeated state '
                    'updates verify initial seed then stub_value forwarding. Permit validation calls. '
                    'Write your own fixture values and assertions. No functions, classes or imports. '
                    'Define all input fixture variables before use; no function parameters are predefined '
                    'in the test. The helper result type for stub_expression is: ' + return_type
                    + '. The real target result type is: ' + owner_return_type
                    + '. Preserve that target result container when asserting stub_value.'
                ))
    if (stage is not None and independent_reference_source and stage.metadata.get('single_body_proof')
            and len(stage.metadata.get('behavior_rows') or [])==1):
        clause = str(stage.metadata['behavior_rows'][0].get('requirement_text') or '')
        if re.search(r'\bunchanged\b|\bnot mutate\b',clause,re.I):
            # Preserve the snapshot-focused prompt and assertions. If the model
            # also asserts a returned value, compute only that expectation with
            # the independent reference instead of guessing unrelated ordering.
            stage = replace(stage, metadata={**stage.metadata,'single_body_proof':{
                **stage.metadata['single_body_proof'],'reference_source':independent_reference_source}})
    if (stage is not None and independent_reference_source and stage.metadata.get('single_body_proof')
            and len(stage.metadata.get('behavior_rows') or [])==1):
        row = stage.metadata['behavior_rows'][0]
        clause = str(row.get('requirement_text') or '')
        if not re.search(r'\bgenerators?\b|\bunchanged\b|\bnot mutate\b',clause,re.I):
            fixture = {**stage.metadata['single_body_proof'],'reference_source':independent_reference_source}
            bindings = (row.get('owner_execution') or {}).get('collaborator_bindings') or []
            if re.search(r'\buse\b.*\bimported\b.*\bhelper\b',clause,re.I) and len(bindings)==1:
                fixture['reference_helper_binding'] = bindings[0]['binding']
            # This profile uses real providers; remove any counterfactual mock fixture.
            fixture.pop('collaborator_binding',None); fixture.pop('collaborator_return_type',None)
            cycle_focus = (
                'For cycle rejection, the reachable dependency edges must actually close a loop '
                '(a back edge or self edge). A forward-only chain, shared dependency or several '
                'roots is not a cycle. For unreachable-cycle acceptance, keep that cyclic '
                'component outside the roots and their dependencies. Prove only this bound clause.'
                if 'cycle' in clause.casefold() else '')
            rejection_clause = bool(row.get('propagated_exception_types') or re.search(r'\b(?:reject|invalid|raise\w*|validat\w*)\b|\bcycles?\b',clause,re.I))
            target_definition = next(node for _,_,source in kwargs['generated_files']
                for node in ast.parse(source).body
                if isinstance(node,ast.FunctionDef) and node.name==fixture['owner'])
            target_signature = 'target('+ast.unparse(target_definition.args)+')'
            if target_definition.returns is not None:
                target_signature += ' -> '+ast.unparse(target_definition.returns)
            authoring_system = (
                'Return JSON with body containing Python statements for one unittest method. '
                'The real function is already imported as target. Use only that name to call it. '
                'All fixture variables must be defined locally. No imports, functions, classes, '
                'setUp, self fields or project mocks. Prove only the exact supplied clause. '
                + (
                    'This is a REJECTION test. Exercise each distinct invalid boundary required by '
                    'this clause with its own fixture. Use self.assertRaises with the requested exception '
                    'and inputs that actually violate an explicit input contract. Keep all other '
                    'inputs valid. Nonnegative includes zero; zero is not a negative value. '
                    'Do not invent a relationship between two otherwise valid numeric parameters '
                    'unless the request explicitly states that relationship. For empty-iterable '
                    'initial-state validation, the initial state must be invalid; empty iteration '
                    'with valid initial state is allowed. For a clause that also permits a separate '
                    'valid scenario, it has a separate positive proof; do not add unrelated scenarios here. '
                    if rejection_clause else
                    'This is a POSITIVE output test. Create exactly one minimal VALID fixture, '
                    'with nonempty required iterable inputs. Call target once, retain its result '
                    'and assert that result with self.assertEqual. Expected values are computed '
                    'independently by the framework. Do not add validation, invalid inputs, '
                    'exceptions, scenario tables or an exhaustive test suite. '
                ))
            authoring_system += (' These pure-Python contracts and the signature are sufficient evidence. '
                'Create small fixture values yourself; no external data or project discovery is needed. '
                'A requested missing entry is deliberate input state, not missing evidence.')
            if 'missing' in clause.casefold() and 'leaf' in clause.casefold():
                cycle_focus = ('Include a root whose key is deliberately ABSENT from the graph mapping; '
                    'the mapping can be empty. That reachable missing entry is a valid leaf, not an error '
                    'or missing project evidence. Call target and check its returned value.')
                fixture['fixture_rule']='reachable_missing_entry'
                fixture['fixture_arguments']=[argument.arg for argument in target_definition.args.args][:2]
            if re.search(r'\bvalidat\w*\b.*\binitial\b',clause,re.I):
                authoring_system += (' For a nonnegative initial-state contract, choose a NEGATIVE '
                    'initial integer with an empty iterable. A positive or zero initial value with '
                    'an empty iterable is valid and must not be expected to fail.')
            stage = replace(stage, metadata={**stage.metadata,'single_body_proof':fixture,'proof_authoring_focus':cycle_focus},
                response_format={'type':'object','properties':{'body':{'type':'string','minLength':1}},
                                 'required':['body'],'additionalProperties':False},
                system_prompt=authoring_system,
                user_prompt=json.dumps({'original_request':kwargs['prompt'], 'bound_requirement':clause,
                    'condition_consequence_context':row.get('condition_consequence_context') or '',
                    'validation_context': ([item for chunk in (kwargs['implementation_plan'].get('chunks') or [])
                        for item in (chunk.get('requirements') or [])
                        if re.search(r'\bintegers?\b.*\bexcluding\s+bool\b|\bcycles?\b',str(item.get('text') or ''),re.I)]
                        if rejection_clause else []),
                    'target_signature':target_signature,
                    'explicit_rejection_parameters':execution.get('explicit_rejection_parameters') or []}))
    if stage is not None and os.environ.get('TECH_CONNECTOR_SINGLE_BODY_PROOFS') == '1':
        rows = stage.metadata.get('behavior_rows') or []
        if len(rows) == 1:
            from tech_connector.services.proof_clause_intent_service import clause_proof_focus
            focus = clause_proof_focus(str(rows[0].get('requirement_text') or ''))
            if focus:
                stage = replace(stage, metadata={**stage.metadata, 'proof_authoring_focus': focus})
    if stage is not None:
        rows = stage.metadata.get('behavior_rows') or []
        advice = [{"test_name": row.get('test_name'),
                   "interpretation": (row.get('owner_execution') or {}).get('clause_interpretation')}
                  for row in rows if (row.get('owner_execution') or {}).get('clause_interpretation')]
        if advice:
            stage = replace(stage, user_prompt=stage.user_prompt + '\nAdvisory interpretations; original clauses remain authoritative:\n' + json.dumps(advice))
    if stage is not None and stage.metadata.get('proof_authoring_focus'):
        stage = replace(stage, system_prompt=stage.system_prompt + '\nMOST IMPORTANT FOR THIS EXACT TEST: '
                        + stage.metadata['proof_authoring_focus'])
    if stage is not None and stage.metadata.get('single_body_proof') and not stage.metadata['single_body_proof'].get('collaborator_binding'):
        native_system = stage.system_prompt.replace(
            'Return JSON only: {"body":"Python statements for one unittest method"}. ',
            'RAW UNITTEST BODY PROTOCOL. Return raw Python statements for one unittest method. '
        ).replace('Return JSON with body containing Python statements for one unittest method. ',
                  'RAW UNITTEST BODY PROTOCOL. Return raw Python statements for one unittest method. ')
        native_system += ('\nWrite concise executable statements covering every condition in this bound clause. '
                          'Use subTest loops when a clause requires several input boundaries. '
                          'A field-domain requirement (must be nonblank, positive, strict integer, etc.) '
                          'includes invalid-field coverage when the original request rejects malformed input. '
                          'Test each field independently; one invalid field does not prove validation of another field. '
                          'Nonblank excludes whitespace-only strings, even when valid name spelling must '
                          'be preserved. Initial-state validation is separate from per-item output. '
                          'Keep unrelated clauses out of this test. No introductory or closing prose.')
        from tech_connector.services.fixture_protocol_capability_service import callable_fixture_guidance
        fixture_owner = str(stage.metadata['single_body_proof'].get('owner') or '')
        for _path, _original, source in kwargs['generated_files']:
            for definition in ast.parse(source).body:
                if isinstance(definition, ast.FunctionDef) and definition.name == fixture_owner:
                    native_system += callable_fixture_guidance(definition, kwargs['prompt'])
        stage = replace(stage,response_format=None,system_prompt=native_system,
            user_prompt=stage.user_prompt.replace(
                'Return JSON with only a body string containing statements for this one method.',
                'Return raw Python statements for this one method.'),
            metadata={**stage.metadata,'single_body_proof':{**stage.metadata['single_body_proof'],'raw_body':True}})
    if (stage is not None and os.environ.get('TECH_CONNECTOR_OWNER_PROOF_SUITES') == '1'
            and stage.metadata.get('single_body_proof')
            and len(stage.metadata.get('behavior_rows') or []) > 1):
        from tech_connector.services.proof_clause_intent_service import clause_proof_focus
        rows = sorted(stage.metadata['behavior_rows'], key=lambda row: [
            (1, int(token)) if token.isdigit() else (0, token.casefold())
            for token in re.split(r'(\d+)', str(row.get('requirement_id') or row.get('behavior_id') or ''))])
        stage = replace(stage, num_predict=2048, num_ctx=8192, response_format=None,
            system_prompt=(
                'RAW UNITTEST BODY PROTOCOL. Return raw Python statements for one unittest method, no imports, def or class. '
                'The actual function is imported as target. self provides unittest assertions. '
                'deepcopy, patch, call, Mock and MagicMock are available. '
                'Write a coherent suite covering EVERY bound requirement, with independent fixtures. '
                'Each rejected field must be tested independently while all other fields remain valid. '
                'Never pass several invalid arguments to the same rejection call. '
                'A rejection rule for one named argument does not apply to other arguments. '
                'Do not invent exception behavior for input types outside the stated contract. '
                'Use assertRaises with the requested exception, without inventing message requirements. '
                'Preserve falsey values unless explicitly forbidden. Test explicit None rejection. '
                'The explicit_rejection_parameters mapping identifies the exact parameter to vary; '
                'it is mandatory fixture context for every clause, not just the rejection test. '
                'A positive fixture must satisfy ALL global input rules. A rejection fixture must '
                'violate only its own condition while keeping every other parameter valid. '
                'Write flat executable statements and subTest blocks, never nested def/class wrappers. '
                'Cover positive results, invalid boundaries, input ownership and empty inputs when bound. '
                'Use separate observable assertions for distinct requirements. Do not use self fields.'),
            user_prompt=json.dumps({'original_request':kwargs['prompt'],
                    'bound_requirements':[{'id':row.get('behavior_id'), 'text':row.get('requirement_text') or row.get('operation')} for row in rows],
                    'owner_execution':rows[0].get('owner_execution'),
                    'explicit_rejection_parameters': (rows[0].get('owner_execution') or {}).get('explicit_rejection_parameters') or [],
                    'fixture_guidance':[clause_proof_focus(str(row.get('requirement_text') or row.get('operation') or '')) for row in rows]}),
            metadata={**stage.metadata,'single_body_proof':{
                **stage.metadata['single_body_proof'],'raw_body':True,
                **({'reference_source':independent_reference_source} if independent_reference_source else {})}})
    if os.environ.get('TECH_CONNECTOR_EXPERIMENTAL_DATA_PROOFS') != '1':
        return stage, ids
    if stage is None or not _is_simple_module_function_proof(kwargs['generated_files']):
        return stage, ids
    if re.search(r'\b(?:bytes|bytearray|Path|datetime)\b',kwargs['prompt']):
        return stage, ids
    names = list(dict.fromkeys(str(row['test_name']) for row in stage.metadata['behavior_rows']))
    path, _original, source = kwargs['generated_files'][0]
    file_path=Path(path)
    if not file_path.is_absolute(): file_path=Path(kwargs['project_root'])/file_path
    module='.'.join(file_path.resolve().relative_to(Path(kwargs['project_root']).resolve()).with_suffix('').parts)
    public_functions=[node.name for node in ast.parse(source).body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))]
    verified_imports='from '+module+' import '+', '.join(public_functions)
    tuple_result=bool(re.search(r'return\s+a\s+tuple',kwargs['prompt'],re.I))
    exceptions=[name for name in ('ValueError','TypeError','KeyError','RuntimeError') if name in kwargs['prompt']]
    def json_value(depth):
        choices=[{'type':kind} for kind in ('null','boolean','integer','number','string')]
        if depth:
            choices += [{'type':'array','items':json_value(depth-1)}, {'type':'object','additionalProperties':json_value(depth-1)}]
        return {'anyOf':choices}
    declaration=next(node for node in ast.parse(source).body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)))
    maximum_args=len(declaration.args.posonlyargs)+len(declaration.args.args)
    minimum_args=maximum_args-len(declaration.args.defaults)
    expected_schema=json_value(2)
    if tuple_result: expected_schema={'anyOf':[{'type':'null'},{'type':'array','items':json_value(2)}]}
    elif re.search(r'lowest index',kwargs['prompt'],re.I): expected_schema={'anyOf':[{'type':'null'},{'type':'integer'}]}
    case={'type':'object','properties':{'args':{'type':'array','items':json_value(2),'minItems':minimum_args,'maxItems':maximum_args},'expected':expected_schema,'raises':{'type':'string','enum':['',*(exceptions or ['ValueError'])]},'unchanged':{'type':'boolean'}},'required':['args','expected','raises','unchanged'],'additionalProperties':False}
    test_schemas={}
    for name in names:
        clauses=' '.join(str(row.get('requirement_text') or row.get('operation') or '') for row in stage.metadata['behavior_rows'] if row.get('test_name')==name)
        explicit_negative=bool(re.search(r'\b(?:reject|raises?|invalid|unknown|\w+Error)\b',clauses,re.I))
        constraint=bool(re.search(r'\b(?:require|must|validate)\b|^\s*Accept\s+a\s+mapping\b|^\s*[A-Za-z_]\w*\s+is\s+(?:an?\s+)?(?:iterable|mapping|list|tuple|nonnegative|positive|string|integer)\b|^\s*Version\s+\d+\s+uses\b',clauses,re.I))
        approved_negative=explicit_negative or constraint and bool(re.search(r'\breject\s+malformed\s+(?:rows?|records?|inputs?|arguments?)\b',kwargs['prompt'],re.I))
        scoped_case=copy.deepcopy(case)
        if not approved_negative: scoped_case['properties']['raises']={'type':'string','const':''}
        if re.search(r'\b(?:do not|must not|never) mutate\b',clauses,re.I): scoped_case['properties']['unchanged']={'type':'boolean','const':True}
        test_schemas[name]={'type':'array','items':scoped_case,'minItems':1,'maxItems':3}
    schema = {'type':'object','properties':{'imports':{'type':'string','const':verified_imports},'tuple_result':{'type':'boolean','const':tuple_result},'tests':{'type':'object','properties':test_schemas,'required':names,'additionalProperties':False}},'required':['imports','tuple_result','tests'],'additionalProperties':False}
    instruction = ('Return JSON fixture DATA only, never Python code. The framework imports and invokes the verified owner. '
        'tests maps each exact required name to 1-3 fixtures. args is the ordered positional argument list with one element per parameter. '
        'For a function taking a list plus a budget, args looks like [[["unit",2]],5], never a flattened list of requests. '
        'expected is the exact return value (use a JSON array for a requested tuple), never a wrapper object with result or exception fields. '
        'raises is empty for success or the explicitly required exception name; use expected null for exception fixtures. '
        'unchanged is true when the bound contract requires preservation of caller inputs. '
        'Compute expectations from the request and your concrete inputs independently of the implementation. '
        'Positive clauses use valid inputs. Constraint clauses may reject malformed inputs only when the original request authorizes rejection. '
        'For strict integer constraints, include booleans as invalid inputs. Do not invent exception messages.')
    return replace(stage, system_prompt=instruction+' Set imports exactly to: '+verified_imports+'. Put any additional standard-library imports inside the relevant test body.',
        user_prompt=stage.user_prompt.replace('Return only one complete disposable Python test module.',
            'Return only the schema-constrained fixture DATA object. Never output Python statements. Required names: '+', '.join(names)),
        response_format=schema), ids


def _build_ephemeral_behavior_harness_stage_legacy(
    *,
    prompt: str,
    implementation_plan: dict[str, Any],
    generated_files: list[tuple[str, str, str]],
    project_root: str,
    behavior_rows_override: list[dict[str, Any]] | None = None,
) -> tuple[ProjectEditPromptStage | None, list[str]]:
    """Build disposable runtime proof for behavior that static checks cannot prove."""

    behavior_rows = (
        list(behavior_rows_override)
        if behavior_rows_override is not None
        else _expanded_ephemeral_behavior_rows(
            implementation_plan,
            generated_files=generated_files,
        )
    )
    if not behavior_rows:
        return None, []
    simple_function_proof = _is_simple_module_function_proof(generated_files)
    from tech_connector.services.proof_collaborator_service import module_function_proof_interface
    package_source = "\n\n".join(
        f"FILE: {path}\n```python\n{source}\n```"
        for path, _original, raw_source in generated_files
        for source in [module_function_proof_interface(raw_source) if simple_function_proof else raw_source]
    )
    prompt_rows = (
        [{key: row.get(key) for key in (
            'behavior_id', 'test_name', 'requirement_text', 'owner_execution',
            'counterexample_obligations',
        )} for row in behavior_rows]
        if simple_function_proof else _compact_ephemeral_behavior_rows_for_prompt(behavior_rows)
    )
    behavior_contract = json.dumps(
        prompt_rows,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    required_behavior_ids = [
        row["behavior_id"] for row in behavior_rows
    ]
    scoped_request = prompt
    if behavior_rows_override is not None:
        capsule_clauses = "\n".join(dict.fromkeys(
            f"{row.get('requirement_id')}: "
            f"{row.get('requirement_text') or row.get('operation') or ''}"
            for row in behavior_rows
        ))
        # A compressed behavior plan may omit an input constraint or change
        # its wording. Keep the original request authoritative when a bounded
        # capsule is generated, while still restricting tests to its rows.
        scoped_request = prompt + "\n\nThis capsule covers only:\n" + capsule_clauses
    return ProjectEditPromptStage(
        key="ephemeral_behavior_harness",
        label="Compiling ordered behavior contracts into disposable runtime proof",
        system_prompt=(_SIMPLE_MODULE_FUNCTION_PROOF_PROMPT if
                       _is_simple_module_function_proof(generated_files) else (
            "Write a disposable Python unittest module that proves only the "
            "supplied relational behavior contracts through the generated "
            "package's public API. Do not reimplement production behavior in "
            "the test. Use deterministic fakes for clocks and external hosts. "
            "For each supplied counterexample_obligation, build the smallest "
            "request-authorized adversarial fixture and assert its invariant directly. "
            "Before writing any literal expected result, calculate it from the "
            "fixture and the approved request, independently of the generated "
            "implementation. For dependency graphs, a task is runnable only "
            "when every prerequisite was completed in an earlier batch; put "
            "all currently runnable tasks in the same sorted batch. Trace the "
            "fixture one batch at a time before asserting the final tuple. "
            "A ValueError rule elsewhere in the request does not authorize an "
            "assertRaises in every capsule: include a rejection assertion only "
            "when this capsule's bound contract explicitly requires that "
            "rejection. For a positive or non-mutation clause, call the owner "
            "with a valid fixture and assert its approved postcondition. "
            "If the owner returns a fresh collection, assert new content on that "
            "returned collection and assert the input collection is unchanged; "
            "never expect the input to receive the new item. For a rejection "
            "clause, make every other input valid and vary only the rejected value. "
            "Instantiate production classes through their normal constructors "
            "and exercise the controls, collaborators, and state created by "
            "those constructors. Never replace constructor-owned controls or "
            "manually reconnect signals merely to make a test pass. Seed the "
            "real controls or public inputs with representative non-empty values. "
            "Each contract includes an owner_execution capsule. Construct the real "
            "owner and invoke its exact callable directly. Import only names "
            "declared at module scope in the generated source. Class methods "
            "are not module exports: import their owning class and invoke them "
            "on an instance. Never patch, replace, or mock a "
            "forbidden_patch_symbol, and never call the behavior under test "
            "on MagicMock. Patch only a downstream dependency that the supplied "
            "production source actually calls. "
            "Never invoke a production dependency directly to calculate an "
            "expected result. Patch that dependency where the generated module "
            "looks it up, configure one explicit return object, assert the exact "
            "approved required or caller-derived arguments received by the patch, "
            "and assert returned-object identity when production forwards the "
            "dependency result. Treat an omitted optional parameter as its verified "
            "signature default; do not require production to spell out a default-"
            "valued keyword unless the original request explicitly names that "
            "parameter or requires a non-default value. "
            "Do not sleep, access the network, or write into the project. Every "
            "behavior contract supplies an exact opaque test_name. Contracts sharing "
            "the same test_name have the same production owner and callable: prove "
            "all of them in one isolated unittest method with that exact name. Never "
            "split one test_name across classes or invent alternate test names. Do not "
            "write ownership metadata; "
            "Compute expected names from the supplied fixture and the contract: "
            "case-insensitive matching must not lowercase the first enabled "
            "spelling when the request preserves it. For filesystem output paths, construct "
            "the expected value with pathlib.Path and str, never a manually "
            "escaped Windows path literal (which can turn \\t into a tab). "
            "For virtual /Game asset paths, normalize and join strings instead "
            "of pathlib.Path. Honor any trailing slash explicitly allowed by "
            "the request when constructing positive fixtures. "
            "Do not invent a type or shape for a mocked dependency argument; "
            "assert only the exact relation approved by the contract. An omitted "
            "optional selection uses its signature default, not an empty result. "
            "the orchestrator adds it after parsing. Unless the contract is a pure "
            "declaration invariant, execute every listed production owner in the test "
            "body, including callable-form assertRaises invocations. Invoke each "
            "exact owner directly; a signal emission, widget click, or downstream "
            "helper is not equivalent owner execution. For asynchronous launchers, "
            "patch the worker boundary and assert construction, signal connections, "
            "and start without waiting for synchronous results. Test worker execution "
            "separately when required. Never call join, sleep, processEvents, or assert "
            "a service result immediately after asynchronous start. Derive expected "
            "collections from the production selection predicate, explicitly control "
            "filesystem predicates, and set every UI filter before asserting rows. "
            "Treat omitted or None selection separately from an explicit empty "
            "selection when the contract distinguishes them. An empty selection "
            "proof must pass [] (or ()) explicitly to selected_names on the public "
            "call and assert an empty result; an omitted argument is not that proof. "
            "For a requested blank text argument, invoke the public owner with a "
            "whitespace-only string, not just a normal value, and assert the stated "
            "rejection. Test rejected unknown "
            "and disabled selections with separate invalid inputs when both are "
            "required. Assert only the exception type unless the request explicitly "
            "specifies its message; never use requirement prose as an expected "
            "exception string. "
            "Each contract contains authoritative ordered execution_steps. Execute "
            "those steps in exactly their listed order. A step's requires facts must "
            "be established before it runs; its produces facts describe state made "
            "available to later steps; its invalidates facts must not be observed "
            "again unless a later step produces them again. Assertions belong at the "
            "listed observation step, never after a later destructive transition. "
            "Target the host Python runtime (currently "
            + f"{sys.version_info.major}.{sys.version_info.minor}"
            + "). In executable assertions on Python 3.9, use typing.Union "
            "instead of PEP 604 `A | B` type expressions. Return Python source only."
        )),
        user_prompt=f"""Approved request clauses for this disposable capsule only:
{scoped_request}

Project root:
{project_root}

Generated package:
{package_source}

Relational behavior contracts:
```json
{behavior_contract}
```

Create focused unittest tests that execute each observable relationship. Import
only generated module-level public symbols rather than copying their implementation.
For every expected literal, derive the complete result from your exact input
fixture first. If a fixture and expected value disagree, repair the test before
returning it; never encode an assertion whose expected value the fixture cannot
produce under the approved behavior.
Do not add tests for other request clauses outside this capsule.
Never import a class method directly from its module; instantiate its owning
class and call the method on that instance. Assert
state before and after the operation, exact ordering where requested, exact
failure behavior where requested, and callback/signal effects where requested.
Use compact fixtures and direct assertions; omit explanatory comments and
test docstrings so the disposable proof stays complete and concise.
Only when this capsule's production owner actually invokes an imported
dependency, use unittest.mock.patch against that dependency's binding in the
generated production module. Otherwise do not import unittest.mock and do not
patch anything: import and call the real public owner with concrete fixtures.
Never patch the owner itself, even if it is imported into the test module.
Do not import or call a downstream dependency directly in the harness.
Preserve constructor wiring and interact with the actual controls owned by
the production instance.
Return only one complete disposable Python test module.
""",
        model_tier="local_code",
        num_ctx=8192 if _is_simple_module_function_proof(generated_files) else 16384,
        num_predict=-1,
        timeout=120,
        no_progress_seconds=30,
        prefer_coder=True,
        coder_preference="standard",
        response_format="text",
        metadata={"behavior_rows": behavior_rows},
    ), required_behavior_ids
