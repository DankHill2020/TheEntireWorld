"""Bounded Boolean semantics shared by native authoring and DCC compilers.

No Python eval or host API execution is permitted. The bounded cache retains
only immutable postfix strings; authoring reads get fresh syntax and case data.
"""
from __future__ import annotations

import ast
import itertools
from functools import lru_cache


def parse_boolean_expression(expression: str):
    if not isinstance(expression, str) or len(expression) > 2000:
        raise ValueError("Boolean expression must be at most 2000 characters")
    tree = ast.parse(expression, mode="eval")
    class BooleanComparison(ast.NodeTransformer):
        def visit_Compare(self, node):
            if len(node.ops) != 1 or not isinstance(node.ops[0], (ast.Eq, ast.NotEq)):
                raise ValueError("Only comparisons with a Boolean literal are supported")
            left, right = self.visit(node.left), self.visit(node.comparators[0])
            if isinstance(left, ast.Constant) and type(left.value) is bool:
                left, right = right, left
            if not isinstance(right, ast.Constant) or type(right.value) is not bool:
                raise ValueError("Only comparisons with a Boolean literal are supported")
            positive = right.value if isinstance(node.ops[0], ast.Eq) else not right.value
            return left if positive else ast.UnaryOp(op=ast.Not(), operand=left)
    tree = BooleanComparison().visit(tree)
    allowed = (ast.Expression, ast.Name, ast.Load, ast.UnaryOp, ast.Not, ast.BoolOp, ast.And, ast.Or, ast.Constant)
    syntax = list(ast.walk(tree))
    if len(syntax) > 128 or any(not isinstance(node, allowed) for node in syntax):
        raise ValueError("Only Boolean member names, True/False, and/or/not and parentheses are supported")
    if any(isinstance(node, ast.Constant) and type(node.value) is not bool for node in syntax):
        raise ValueError("Boolean expressions cannot contain numeric or string literals")
    members = sorted({node.id for node in syntax if isinstance(node, ast.Name)})
    if len(members) > 6 or any(name.startswith("_") for name in members):
        raise ValueError("Use at most six public Boolean members per expression")
    def expected(node, values):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp):
            return not expected(node.operand, values)
        results = [expected(child, values) for child in node.values]
        return all(results) if isinstance(node.op, ast.And) else any(results)

    cases = []
    for combination in itertools.product((False, True), repeat=len(members)):
        values = dict(zip(members, combination))
        cases.append({"properties": values, "expected": expected(tree.body, values)})
    return tree, members, cases


@lru_cache(maxsize=128)
def boolean_program(expression: str) -> str:
    tree, _, _ = parse_boolean_expression(expression)
    def emit(node):
        if isinstance(node, ast.Constant):
            return ['1' if node.value else '0']
        if isinstance(node, ast.Name):
            return ['v:' + node.id]
        if isinstance(node, ast.UnaryOp):
            return emit(node.operand) + ['!']
        tokens = emit(node.values[0])
        for child in node.values[1:]:
            tokens += emit(child) + ['&' if isinstance(node.op, ast.And) else '|']
        return tokens
    return ' '.join(emit(tree.body))


def evaluate_boolean_program(program: str, variables: dict) -> bool:
    if not isinstance(program, str) or len(program) > 4000:
        raise ValueError('Boolean program exceeds its bounded size')
    tokens = program.split()
    if not 1 <= len(tokens) <= 128:
        raise ValueError('Boolean program needs 1-128 tokens')
    stack = []
    for token in tokens:
        if token in {'0','1'}:
            stack.append(token=='1')
        elif token.startswith('v:') and token[2:].isidentifier() and not token[2:].startswith('_'):
            value = variables.get(token[2:])
            if type(value) is not bool:
                raise ValueError('Expected a declared Boolean member: '+token[2:])
            stack.append(value)
        elif token == '!' and stack:
            stack[-1] = not stack[-1]
        elif token in {'&','|'} and len(stack)>=2:
            right, left = stack.pop(), stack.pop()
            stack.append(left and right if token=='&' else left or right)
        else:
            raise ValueError('Invalid Boolean program token or stack')
    if len(stack)!=1:
        raise ValueError('Boolean program does not have one result')
    return stack[0]


def boolean_preservation_counterexample(expression: str, baseline: dict, fixed: dict):
    """Compare an edit against independent observed outputs under an exact condition.

    Callers own the user-approved preservation condition. The baseline must
    contain actual, bounded observations rather than model-generated answers.
    """
    members = baseline.get('members')
    outputs = baseline.get('outputs')
    if (not isinstance(members, list) or len(members) > 6 or len(set(members)) != len(members)
            or any(not isinstance(name, str) or not name.isidentifier() for name in members)
            or not isinstance(outputs, str) or len(outputs) != 2 ** len(members)
            or set(outputs) - {'0', '1'} or set(fixed).intersection(members)
            or any(type(value) is not bool for value in fixed.values())):
        raise ValueError('A complete independent Boolean baseline and disjoint Boolean condition are required')
    _, used, _ = parse_boolean_expression(expression)
    if set(used) - set(members) - set(fixed):
        raise ValueError('The preservation condition does not cover all new Boolean members')
    program = boolean_program(expression)
    for values, expected in zip(itertools.product((False, True), repeat=len(members)), outputs):
        properties = {**dict(zip(members, values)), **fixed}
        actual = evaluate_boolean_program(program, properties)
        if actual != (expected == '1'):
            return {'properties': properties, 'actual': actual, 'expected': expected == '1'}
    return None


def guarded_boolean_cases(expression: str, baseline: dict):
    """AND a new guard with independently observed existing behavior."""
    boolean_preservation_counterexample('False', baseline, {})  # validate the baseline
    _, members, _ = parse_boolean_expression(expression)
    all_members = sorted(set(members).union(baseline['members']))
    if len(all_members) > 6:
        raise ValueError('The existing function and guard together may use at most six Boolean members')
    old = {values: value == '1' for values, value in zip(
        itertools.product((False, True), repeat=len(baseline['members'])), baseline['outputs'])}
    program = boolean_program(expression)
    cases = []
    for values in itertools.product((False, True), repeat=len(all_members)):
        properties = dict(zip(all_members, values))
        previous = old[tuple(properties[name] for name in baseline['members'])]
        cases.append({'properties': properties, 'expected': previous and evaluate_boolean_program(program, properties)})
    return cases
