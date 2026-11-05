"""Recognize a narrow nonterminating next-default validation loop."""
from __future__ import annotations
import ast


def iterator_exhaustion_errors(function: ast.FunctionDef) -> list[str]:
    """Reject a loop whose exhausted state provably repeats without an exit.

    Only the exact two-statement pattern is recognized. Arbitrary loops and
    delegated stopping logic remain runtime proof obligations.
    """
    if 'next' in {arg.arg for arg in [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]}:
        return []
    if any((isinstance(node, ast.Name) and node.id == 'next' and isinstance(node.ctx, ast.Store))
           or (isinstance(node, ast.FunctionDef) and node.name == 'next') for node in ast.walk(function)):
        return []
    for loop in ast.walk(function):
        if not (isinstance(loop, ast.While) and isinstance(loop.test, ast.Constant)
                and loop.test.value is True and len(loop.body) == 2):
            continue
        assignment, branch = loop.body
        if (not isinstance(assignment, ast.Assign) or len(assignment.targets) != 1
                or not isinstance(assignment.targets[0], ast.Name) or not isinstance(branch, ast.If)
                or branch.orelse):
            continue
        target = assignment.targets[0].id
        call = assignment.value
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name) or call.func.id != 'next'
                or len(call.args) != 2 or call.keywords or not isinstance(call.args[0], ast.Name)
                or call.args[0].id == target or not isinstance(call.args[1], ast.Constant)
                or call.args[1].value is not None):
            continue
        condition = branch.test
        if (isinstance(condition, ast.Compare) and isinstance(condition.left, ast.Name)
                and condition.left.id == target and len(condition.ops) == 1
                and isinstance(condition.ops[0], ast.IsNot) and isinstance(condition.comparators[0], ast.Constant)
                and condition.comparators[0].value is None):
            return ['Nonterminating iterator exhaustion: next(iterator, None) returns None after exhaustion; '
                    'the while True branch then does nothing forever and cannot reach an outer except StopIteration. '
                    'Use explicit exhaustion handling and preserve valid None items according to the original contract.']
    return []
