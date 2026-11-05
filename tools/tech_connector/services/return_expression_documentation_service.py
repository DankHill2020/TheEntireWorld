"""Describe existing return expressions without claiming unobserved behavior."""
from __future__ import annotations
import ast

def describe_return_expression(node: ast.AST | None) -> str:
    """Return a bounded description of the existing return expression.

    :param node: Existing callable syntax tree, or None.
    :return: Literal expression description, or empty when no safe summary exists.
    """
    if node is None:return ''
    returns=[]
    def visit(current):
        for child in ast.iter_child_nodes(current):
            if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda,ast.ClassDef)):continue
            if isinstance(child,ast.Return) and child.value is not None:returns.append(child.value)
            visit(child)
    visit(node)
    if len(returns)!=1:return ''
    expression=ast.unparse(returns[0])
    if len(expression)>180:return ''
    if isinstance(returns[0],ast.IfExp):
        value=returns[0]
        return f'Return `{ast.unparse(value.body)}` when `{ast.unparse(value.test)}`, otherwise `{ast.unparse(value.orelse)}`.'
    return f'Return the evaluated expression `{expression}`.'
