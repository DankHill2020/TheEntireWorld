"""Lexical closure evidence for safe unused-local validation and cleanup."""
from __future__ import annotations

import ast
import symtable


def closure_capture_map(source: str) -> dict[tuple[str, int], set[str]]:
    """Return local names captured by child scopes, keyed by owner and line.

    :param source: Python module source to analyze without executing it.
    :return: Free variable uses that must keep parent assignments alive.
    """
    result: dict[tuple[str, int], set[str]] = {}
    try:
        module = symtable.symtable(source, '<closure-analysis>', 'exec')
    except (SyntaxError, ValueError):
        # If lexical compilation fails, prefer retaining uncertain assignments
        # over deleting a value that a nested declaration may require.
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return result
        for owner in ast.walk(tree):
            if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                result[(owner.name, owner.lineno)] = {
                    node.id for child in owner.body for node in ast.walk(child)
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                }
        return result

    def visit(table: symtable.SymbolTable) -> None:
        children = table.get_children()
        result[(table.get_name(), table.get_lineno())] = {
            symbol.get_name() for child in children for symbol in child.get_symbols()
            if symbol.is_free()
        }
        for child in children:
            visit(child)

    visit(module)
    return result
