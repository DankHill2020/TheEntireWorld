"""Model-selected literal edits for broken, unconstrained exception diagnostics."""
from __future__ import annotations
import ast
import json
import re
from dataclasses import replace
from typing import Any

def diagnostic_edit_stage(stage: Any, source: str, findings: list[str], requirements: list[str]) -> tuple[Any,dict] | None:
    """Offer one small message edit without regenerating reference algorithms.

    :param stage: Existing independently scoped reference generation stage.
    :param source: Model-written reference under repair, never production code.
    :param findings: Its existing undefined-runtime-name findings.
    :param requirements: Original owner clauses, including message constraints.
    :return: A literal-message edit stage and exact target, or no eligible edit.
    """
    if not findings or any(not error.startswith('Independent reference has undefined runtime names:') for error in findings): return None
    if re.search(r'\bmessage\b|\berror\s+(?:text|string|wording)\b|\braises?\s+\w+\s*\(\s*[\'\"]',' '.join(requirements),re.I): return None
    unknown=set()
    for error in findings:
        names=error.split(':',1)[1].split('.',1)[0]
        unknown.update(name.strip() for name in names.split(',') if name.strip().isidentifier())
    try: tree=ast.parse(source)
    except SyntaxError: return None
    uses=[node for node in ast.walk(tree) if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load) and node.id in unknown]
    candidates=[]
    for node in ast.walk(tree):
        if not isinstance(node,ast.Raise) or not isinstance(node.exc,ast.Call) or len(node.exc.args)!=1 or node.exc.keywords: continue
        call=node.exc
        if not isinstance(call.func,ast.Name) or call.func.id not in {'ValueError','TypeError','RuntimeError','KeyError','LookupError','IndexError','AssertionError'}: continue
        if not isinstance(call.args[0],ast.JoinedStr): continue
        contained={id(item) for item in ast.walk(call.args[0])}
        if uses and all(id(item) in contained for item in uses): candidates.append(node)
    if len(candidates)!=1: return None
    target=candidates[0]
    current=replace(stage,key='independent_reference_diagnostic',response_format={
        'type':'object','properties':{'message':{'type':'string','minLength':1}},
        'required':['message'],'additionalProperties':False},num_predict=160,num_ctx=4096,
        system_prompt=('Return JSON with only message: one concise plain-text diagnostic string. '
            'The original request does not constrain exception wording. The existing diagnostic '
            'contains an undefined variable. Choose a useful literal message without interpolation. '
            'Do not return Python, edits, imports or change any runtime algorithm.'),
        user_prompt=json.dumps({'original_owner_requirements':requirements,'broken_raise':ast.unparse(target),
            'undefined_names':sorted(unknown),'preserved_exception_type':target.exc.func.id}),
        metadata={**stage.metadata,'disable_thinking':True,'reference_diagnostic_literal':True})
    return current,{'line':target.lineno,'exception_type':target.exc.func.id}

def apply_diagnostic_edit(source: str, plan: dict, response: str) -> tuple[str,list[str]]:
    """Apply only the model-selected string at the exact eligible raise expression.

    :param source: Original reference source, retained on any rejection.
    :param plan: Exact line and builtin exception constructor from the eligible stage.
    :param response: Model JSON containing only the replacement literal message.
    :return: Scoped reference source or rejection errors; no branch/value edits.
    """
    try:
        value=json.loads(response)
        if not isinstance(value,dict) or set(value)!={'message'} or not isinstance(value['message'],str) or not 1<=len(value['message'])<=240:
            raise ValueError('Return only one nonempty diagnostic message of at most 240 characters.')
        tree=ast.parse(source)
        matches=[node for node in ast.walk(tree) if isinstance(node,ast.Raise) and node.lineno==plan['line']
            and isinstance(node.exc,ast.Call) and isinstance(node.exc.func,ast.Name) and node.exc.func.id==plan['exception_type']
            and len(node.exc.args)==1 and isinstance(node.exc.args[0],ast.JoinedStr)]
        if len(matches)!=1: raise ValueError('Diagnostic edit target must match exactly once.')
        matches[0].exc.args[0]=ast.Constant(value=value['message'])
        return ast.unparse(ast.fix_missing_locations(tree))+'\n',[]
    except (ValueError,TypeError,KeyError,SyntaxError) as error:
        return source,['Reference diagnostic literal rejected: '+str(error)]


def differs_only_in_unconstrained_diagnostics(before: str, after: str, requirements: list[str]) -> bool:
    """Recognize a no-issues review echo that changes only free diagnostic text.

    :param before: Validated original independent reference, always retained.
    :param after: Reviewer-proposed echo, never executed by this comparison.
    :param requirements: Original clauses; exact diagnostic contracts disallow it.
    :return: True only when constructor types, decisions and every other AST node match.
    """
    if re.search(r'\bmessage\b|\berror\s+(?:text|string|wording)\b|\braises?\s+\w+\s*\(\s*[\'\"]|\b(?:exception|error)\.args\b',' '.join(requirements),re.I): return False
    class DiagnosticShape(ast.NodeTransformer):
        def visit_Raise(self, node: ast.Raise) -> ast.AST:
            call=node.exc
            if (isinstance(call,ast.Call) and isinstance(call.func,ast.Name)
                and call.func.id in {'ValueError','TypeError','RuntimeError','KeyError','LookupError','IndexError','AssertionError'}
                and len(call.args)==1 and not call.keywords
                and (isinstance(call.args[0],ast.JoinedStr) or isinstance(call.args[0],ast.Constant) and isinstance(call.args[0].value,str))):
                call.args[0]=ast.Constant(value='UNCONSTRAINED_DIAGNOSTIC')
            return node
    try:
        return ast.dump(DiagnosticShape().visit(ast.parse(before)),include_attributes=False)==ast.dump(DiagnosticShape().visit(ast.parse(after)),include_attributes=False)
    except SyntaxError:
        return False
