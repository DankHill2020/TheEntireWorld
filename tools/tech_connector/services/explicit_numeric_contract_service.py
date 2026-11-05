"""Detect narrow, source-grounded contradictions of explicit numeric contracts."""
from __future__ import annotations

import ast
import re


def explicit_numeric_contract_errors(function: ast.FunctionDef, clauses: list[str]) -> list[str]:
    """Report clear forbidden operations without generating a solution or output.

    Ambiguous bounds, delegated validations and user-defined numeric protocols
    remain runtime proof obligations. Nested functions have independent scope.
    """
    parameters = {a.arg for a in [*function.args.posonlyargs, *function.args.args,
                                  *function.args.kwonlyargs]}
    text = ' '.join(clauses)
    allowed_negative = set()
    for parameter in parameters:
        if re.search(r'\b' + re.escape(parameter) + r'\s+(?:may|can)\s+be\s+negative\b', text, re.I):
            allowed_negative.add(parameter)
    errors: list[str] = []
    positive_parameters={name for name in parameters if re.search(r'\bnonpositive\s+`?'+re.escape(name)+r'`?\b|\b`?'+re.escape(name)+r'`?\s+must\s+be\s+positive\b',text,re.I)}
    owned_nodes=[]
    def visit_owned(parent):
        for child in ast.iter_child_nodes(parent):
            if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Lambda)):continue
            owned_nodes.append(child);visit_owned(child)
    visit_owned(function)
    rebound={node.id for node in owned_nodes if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Store)}
    for name in positive_parameters-rebound:
        # Unknown helpers may establish the remaining boundary; do not infer
        # their behavior from a local negative-only precheck.
        if any(isinstance(node,ast.Call) and isinstance(node.func,ast.Name)
               and node.func.id not in {'isinstance','type','ValueError','TypeError','int','float','str'}
               and any(isinstance(argument,ast.Name) and argument.id==name for argument in node.args)
               for node in owned_nodes):continue
        negative_only=False;zero_branch=False
        for node in owned_nodes:
            if not isinstance(node,ast.If):continue
            raises=any(isinstance(child,ast.Raise) for statement in node.body for child in ast.walk(statement))
            else_raises=any(isinstance(child,ast.Raise) for statement in node.orelse for child in ast.walk(statement))
            for condition in ast.walk(node.test):
                if (isinstance(condition,ast.Compare) and len(condition.ops)==1 and isinstance(condition.left,ast.Name) and condition.left.id==name
                        and isinstance(condition.comparators[0],ast.Constant) and type(condition.comparators[0].value) is int and condition.comparators[0].value==0):
                    negative_only |= raises and isinstance(condition.ops[0],ast.Lt)
                    zero_branch |= (raises and isinstance(condition.ops[0],(ast.LtE,ast.Eq))) or (else_raises and isinstance(condition.ops[0],(ast.Gt,ast.NotEq)))
                if raises and isinstance(condition,ast.UnaryOp) and isinstance(condition.op,ast.Not) and isinstance(condition.operand,ast.Name) and condition.operand.id==name:zero_branch=True
        if negative_only and not zero_branch:
            errors.append('Explicit nonpositive boundary: '+name+' has a negative-only rejection guard although the owner contract also rejects zero. Preserve the named exception and other clauses; correct this source finding without changing accepted positive values.')
    if re.search(r'\breturn\s+an?\s+(?:integer|int|float|number)\b', text, re.I):
        pending = list(function.body)
        owned_nodes: list[ast.AST] = []
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            owned_nodes.append(node)
            pending.extend(ast.iter_child_nodes(node))
        if not any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in owned_nodes):
            valued_return = any(isinstance(node, ast.Return) and node.value is not None
                                and not (isinstance(node.value, ast.Constant) and node.value.value is None)
                                for node in owned_nodes)
            if not valued_return:
                errors.append('Missing numeric value return: the contract requires a numeric result, '
                              'but the owner has no value-returning statement. Returns in nested helpers '
                              'do not return from this function. Complete the requested algorithm; '
                              'validation and explanatory comments alone are not an implementation.')
    # Only a direct branch that inevitably raises qualifies; nested checks may
    # reject a different invalid condition and must not be inferred as a ban.
    for node in function.body:
        if not isinstance(node, ast.If) or len(node.body) != 1 or not isinstance(node.body[0], ast.Raise):
            continue
        tests = node.test.values if isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or) else [node.test]
        for condition in tests:
            if (isinstance(condition, ast.Compare) and len(condition.ops) == 1
                    and isinstance(condition.left, ast.Name) and condition.left.id in allowed_negative
                    and isinstance(condition.ops[0], ast.Lt) and isinstance(condition.comparators[0], ast.Constant)
                    and type(condition.comparators[0].value) is int and condition.comparators[0].value == 0):
                errors.append('Explicitly permitted negative input ' + condition.left.id
                              + ' is rejected solely for being negative. Preserve its signed domain; '
                              'other parameters retain their own stated bounds.')
    no_float = bool(re.search(r'\b(?:do not|never)\s+use\s+float(?:ing[- ]point)?\s+arithmetic\b', text, re.I))
    all_integer = bool(re.search(r'\b(?:all|every)\b[^.;]*\binputs?\b[^.;]*\b(?:integers?|ints?)\b', text, re.I))
    if no_float and all_integer:
        # Track only parameters never rebound in this owner. A converted local
        # Fraction/Decimal value has a different division protocol.
        rebound = {n.id for statement in function.body for n in ast.walk(statement)
                   if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        numeric = parameters - rebound

        def integer_expression(node: ast.AST) -> bool:
            """Recognize arithmetic consisting only of declared integer inputs."""
            if isinstance(node, ast.Name):
                return node.id in numeric
            if isinstance(node, ast.Constant):
                return type(node.value) is int
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                return integer_expression(node.operand)
            return (isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod))
                    and integer_expression(node.left) and integer_expression(node.right))

        for statement in function.body:
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if any(isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                   and integer_expression(node.left) and integer_expression(node.right)
                   for node in ast.walk(statement)):
                errors.append('Forbidden floating-point arithmetic: / between declared integer inputs '
                              'produces a float. Implement the requested exact arithmetic and rounding '
                              'without converting an integer ratio through float.')
                break
    return errors
