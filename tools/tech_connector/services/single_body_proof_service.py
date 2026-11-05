"""Scaffold exact unittest ownership around a model-authored test body."""
from __future__ import annotations
import ast
import hashlib
import json
import re
import textwrap


def prune_unused_test_bindings(tree: ast.Module, owner_bindings: set[str]) -> None:
    """Drop unused test bindings while retaining calls, contexts and assertions.

    :param tree: Disposable unittest module syntax tree.
    :param owner_bindings: Already verified imported owner spellings.
    :return: None; the tree is normalized in place.
    """
    for method in ast.walk(tree):
        if not isinstance(method, ast.FunctionDef) or not method.name.startswith('test_'):
            continue
        loaded = {node.id for node in ast.walk(method)
                  if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}

        class Normalize(ast.NodeTransformer):
            def visit_Assign(self, node: ast.Assign) -> ast.AST:
                if len(node.targets)==1 and isinstance(node.targets[0],ast.Name) and node.targets[0].id not in loaded:
                    try:
                        ast.literal_eval(node.value)
                    except (ValueError,TypeError):
                        pass
                    else:
                        return None
                if (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                        and node.targets[0].id not in loaded):
                    # Reference wiring can supersede a model's old arithmetic
                    # expectation. Retain its evaluation (and any side effects)
                    # without an unused binding that causes needless audits.
                    return ast.copy_location(ast.Expr(value=node.value), node)
                return self.generic_visit(node)

            def visit_With(self, node: ast.With) -> ast.AST:
                for item in node.items:
                    call = item.context_expr
                    if (isinstance(item.optional_vars, ast.Name)
                            and item.optional_vars.id not in loaded
                            and isinstance(call, ast.Call)
                            and (isinstance(call.func, ast.Name) and call.func.id == 'patch'
                                 or isinstance(call.func, ast.Attribute) and call.func.attr == 'object'
                                 and isinstance(call.func.value, ast.Name) and call.func.value.id == 'patch')):
                        item.optional_vars = None
                return self.generic_visit(node)

        Normalize().visit(method)
    ast.fix_missing_locations(tree)


def scaffold_test_body(response: str, *, module: str, owner: str, test_name: str,
                       collaborator_binding: str = '', collaborator_return_type: str = '',
                       reference_source: str = '', reference_helper_binding: str = '', raw_body: bool = False,
                       fixture_rule: str = '', fixture_arguments: list[str] | None = None) -> str:
    """Decode one test body without inventing any assertion or expected value.

    :param response: Model JSON with one Python body string.
    :param module: Verified project module that exports the owner.
    :param owner: Verified public function name.
    :param test_name: Exact orchestrator-owned unittest method name.
    :param collaborator_binding: Optional verified import lookup to mock with model-selected data.
    :param collaborator_return_type: Verified helper return annotation for literal fixture typing.
    :param reference_source: Independent model-written output oracle, never candidate code.
    :param reference_helper_binding: Optional verified helper to observe without changing its result.
    :param raw_body: Native Python protocol; avoid JSON escaping around generated code.
    :param fixture_rule: Optional required input-state witness.
    :param fixture_arguments: Verified parameter names for the input-state witness.
    :return: Executable test source; malformed output remains invalid.
    """
    text = re.sub(r'^```(?:json|python)?\s*|\s*```$', '', response.strip())
    if raw_body and response.lstrip().startswith('```'):
        blocks = re.findall(r'```(?:python|py)?[ \t]*\r?\n(.*?)```',response,re.S)
        if blocks: text = '\n\n'.join(blocks)
    try:
        if raw_body:
            try:
                value = json.loads(text)
            except (ValueError,TypeError):
                value = {'body':text}
            if not isinstance(value,dict) or not isinstance(value.get('body'),str):
                value = {'body':text}
        else:
            value = json.loads(text)
        body = textwrap.dedent(value['body']).strip()
    except (ValueError, TypeError, KeyError, AttributeError):
        return response
    if not body or not re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*', module):
        return response
    if not all(re.fullmatch(r'[A-Za-z_]\w*', name) for name in (owner,test_name)):
        return response
    stub_value = None
    if collaborator_binding:
        try:
            stub_value = ast.literal_eval(value['stub_expression'])
        except (ValueError, TypeError, KeyError, SyntaxError):
            return '__TECH_CONNECTOR_PROOF_ERROR__: stub_expression must be a Python literal for the verified collaborator return value; body uses stub_value and collaborator.'
        annotation = collaborator_return_type.split('[',1)[0].rsplit('.',1)[-1].strip()
        fixture_types = {'int':int,'float':float,'str':str,'bool':bool,
                         'tuple':tuple,'Tuple':tuple,'list':list,'List':list,
                         'dict':dict,'Dict':dict,'set':set,'Set':set,'None':type(None)}
        if annotation in fixture_types and type(stub_value) is not fixture_types[annotation]:
            return ('__TECH_CONNECTOR_PROOF_ERROR__: stub_expression must be a literal of the verified '
                    f'helper return type {collaborator_return_type}, not {type(stub_value).__name__}. '
                    'This is the helper result, not the caller result.')
    try:
        parsed = ast.parse(body)
    except SyntaxError:
        # Keep malformed Python in its actual protocol so the next repair sees
        # the syntax error, not a misleading request for a different JSON shape.
        return (f'import unittest\nfrom {module} import {owner} as target\n'
                'class GeneratedProof(unittest.TestCase):\n'
                f'    def {test_name}(self):\n' + textwrap.indent(body,'        ') + '\n')
    subject_names = {'target',owner}
    class BindProvidedSubject(ast.NodeTransformer):
        def visit_FunctionDef(self,node):
            if node.name in subject_names: return None
            self.generic_visit(node)
            if not node.body: node.body=[ast.Pass()]
            return node
        def visit_ImportFrom(self,node):
            node.names=[alias for alias in node.names if (alias.asname or alias.name) not in subject_names]
            return node if node.names else None
        def visit_Import(self,node):
            node.names=[alias for alias in node.names if (alias.asname or alias.name.split('.')[0]) not in subject_names]
            return node if node.names else None
    parsed=BindProvidedSubject().visit(parsed)
    if not parsed.body:
        return '__TECH_CONNECTOR_PROOF_ERROR__: The real target is already supplied. Return test statements that call it, never an implementation or import of target.'
    # Some local models echo the surrounding unittest method despite the body
    # protocol. Execute its existing statements under the exact approved name;
    # leaving the wrapper nested would silently run none of its assertions.
    expanded = []
    for node in parsed.body:
        if (isinstance(node,ast.ClassDef) and all(
                isinstance(item,ast.FunctionDef) and item.name.startswith('test_')
                or isinstance(item,ast.Expr) and isinstance(item.value,ast.Constant)
                and isinstance(item.value.value,str) for item in node.body)):
            expanded.extend(item for item in node.body if isinstance(item,ast.FunctionDef))
        elif (isinstance(node,ast.If) and isinstance(node.test,ast.Compare)
                and isinstance(node.test.left,ast.Name) and node.test.left.id=='__name__'
                and len(node.test.ops)==1 and isinstance(node.test.ops[0],ast.Eq)
                and len(node.test.comparators)==1 and isinstance(node.test.comparators[0],ast.Constant)
                and node.test.comparators[0].value=='__main__' and not node.orelse
                and len(node.body)==1 and isinstance(node.body[0],ast.Expr)
                and isinstance(node.body[0].value,ast.Call)
                and isinstance(node.body[0].value.func,ast.Attribute)
                and isinstance(node.body[0].value.func.value,ast.Name)
                and node.body[0].value.func.value.id=='unittest'
                and node.body[0].value.func.attr=='main'):
            continue
        else: expanded.append(node)
    parsed.body = expanded
    wrappers = [node for node in parsed.body if isinstance(node, ast.FunctionDef)]
    executed_wrappers: set[int] = set()
    if wrappers and all(isinstance(node,(ast.Import,ast.ImportFrom,ast.FunctionDef))
                                   or isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant)
                                   and isinstance(node.value.value,str) for node in parsed.body):
        valid = len({wrapper.name for wrapper in wrappers}) == len(wrappers)
        for wrapper in wrappers:
            arguments = wrapper.args
            valid = valid and (wrapper.name.startswith('test_') and not wrapper.decorator_list
                    and not arguments.posonlyargs and len(arguments.args) <= 1
                    and (not arguments.args or arguments.args[0].arg == 'self') and not arguments.defaults
                    and not arguments.vararg and not arguments.kwarg and not arguments.kwonlyargs)
        if valid and len(wrappers)==1:
            parsed.body = [statement for node in parsed.body
                           for statement in (wrappers[0].body if node is wrappers[0] else [node])]
        elif valid:
            # Keep independent local fixture scopes when several echoed test
            # methods are supplied, and explicitly execute every one. No model
            # assertion or expected value is dropped or invented.
            executed_wrappers = {id(wrapper) for wrapper in wrappers}
            parsed.body.extend(ast.Expr(value=ast.Call(
                func=ast.Name(id=wrapper.name,ctx=ast.Load()),
                args=[ast.Name(id='self',ctx=ast.Load())] if wrapper.args.args else [],keywords=[])) for wrapper in wrappers)
    if any(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and id(node) not in executed_wrappers for node in ast.walk(parsed)):
        return ('__TECH_CONNECTOR_PROOF_ERROR__: Return executable test statements only; '
                'nested test functions never run. Do not define functions or classes.')
    body = ast.unparse(parsed)
    if collaborator_binding:
        assertions = [node for node in ast.walk(parsed) if isinstance(node, ast.Call)
                      and isinstance(node.func, ast.Attribute)
                      and isinstance(node.func.value, ast.Name) and node.func.value.id == 'self'
                      and node.func.attr.startswith('assert')]
        if not any(any(isinstance(child, ast.Name) and child.id == 'stub_value'
                       for child in ast.walk(assertion)) for assertion in assertions):
            return ('__TECH_CONNECTOR_PROOF_ERROR__: Expected caller output must be asserted using '
                    'stub_value (or a requested container derived from it). The helper is patched, '
                    'so real-domain numeric expectations are invalid. Call target and use stub_value '
                    'in the expected assertion; do not calculate the real helper algorithm.')
        if any(isinstance(node, ast.Attribute) and node.attr in {'return_value','side_effect'}
               and isinstance(node.value, ast.Name) and node.value.id == 'collaborator'
               and isinstance(node.ctx, ast.Store) for node in ast.walk(parsed)):
            return '__TECH_CONNECTOR_PROOF_ERROR__: The verified collaborator fixture is already configured. Do not override return_value or side_effect; observe it and assert output using stub_value.'
    if fixture_rule=='reachable_missing_entry':
        from tech_connector.services.proof_fixture_witness_service import bind_missing_entry_witness
        witness_errors=bind_missing_entry_witness(parsed,{'target',owner},fixture_arguments or [],test_name)
        if witness_errors: return '__TECH_CONNECTOR_PROOF_ERROR__: '+' | '.join(witness_errors)
    if reference_source:
        from tech_connector.services.executable_reference_service import normalize_reference_assertions
        normalize_reference_assertions(parsed,{'target':owner,owner:owner},test_name=test_name)
        prune_unused_test_bindings(parsed, {'target',owner})
    names = {node.id for node in ast.walk(parsed) if isinstance(node,ast.Name)}
    imports = ['import unittest']
    if names.intersection({'target', owner}):
        # Capsules share one module after merging. A common `target` binding
        # would silently redirect earlier tests to the last imported owner.
        binding = '_tc_owner_' + hashlib.sha256(f'{module}.{owner}'.encode()).hexdigest()[:16]
        class BindOwner(ast.NodeTransformer):
            def visit_Name(self, node):
                if node.id in {'target', owner}:
                    return ast.copy_location(ast.Name(id=binding, ctx=node.ctx), node)
                if reference_source and node.id=='oracle':
                    return ast.copy_location(ast.Subscript(value=ast.Name(id='_tc_model_reference',ctx=ast.Load()),
                                                          slice=ast.Constant(value=owner),ctx=node.ctx),node)
                return node
        parsed = BindOwner().visit(parsed)
        body = ast.unparse(parsed)
        imports.append(f'from {module} import {owner} as {binding}')
    mock_helpers = sorted(names.intersection({'patch','call','Mock','MagicMock'}))
    if collaborator_binding and 'patch' not in mock_helpers:
        mock_helpers.append('patch')
    if mock_helpers:
        imports.append('from unittest.mock import ' + ', '.join(mock_helpers))
    if 'deepcopy' in names:
        imports.append('from copy import deepcopy')
    reference_prefix = ''
    if reference_source:
        from tech_connector.services.executable_reference_service import reference_fixture_source
        if 'from copy import deepcopy' not in imports:
            imports.append('from copy import deepcopy')
        reference_prefix = reference_fixture_source(reference_source)
        reference_prefix += f'__TECH_CONNECTOR_REFERENCE_TESTS__ = {{{test_name!r}: {owner!r}}}\n'
    if fixture_rule=='reachable_missing_entry':
        from tech_connector.services.proof_fixture_witness_service import MISSING_ENTRY_GUARD_SOURCE
        reference_prefix += MISSING_ENTRY_GUARD_SOURCE
        reference_prefix += '__TECH_CONNECTOR_FIXTURE_GUARDS__ = '+repr({test_name:{
            'module':module,'owner':owner,'arguments':fixture_arguments or []}})+'\n'
    if collaborator_binding:
        body = (f'stub_value = {stub_value!r}\n'
                f'with patch({collaborator_binding!r}, autospec=True, return_value=stub_value) as collaborator:\n'
                + textwrap.indent(body,'    '))
    if reference_helper_binding:
        imports.extend(['import importlib as _tc_importlib','from unittest.mock import patch'])
        provider, member = reference_helper_binding.rsplit('.',1)
        body = (f'_tc_real_helper = getattr(_tc_importlib.import_module({provider!r}), {member!r})\n'
                f'with patch({reference_helper_binding!r}, autospec=True, side_effect=_tc_real_helper) as _tc_observed_helper:\n'
                + textwrap.indent(body,'    ')
                + '\n    self.assertTrue(_tc_observed_helper.called, "Required imported helper was not called")')
    source = ('\n'.join(imports) + '\n' + reference_prefix + '\nclass GeneratedProof(unittest.TestCase):\n'
              + f'    def {test_name}(self):\n' + textwrap.indent(body,'        ') + '\n')
    return source
