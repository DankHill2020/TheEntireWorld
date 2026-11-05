"""Keep failed oracle repairs focused on executable code and original clauses."""
from __future__ import annotations
import ast

def compact_reference_repair_context(source: str) -> str:
    """Remove model-written docstrings from a rejected disposable reference only.

    :param source: Rejected independent model reference, never production code.
    :return: Runtime-equivalent source; docstring introspection and invalid syntax stay unchanged.
    """
    try:tree=ast.parse(source)
    except SyntaxError:return source
    if any(isinstance(n,ast.Attribute) and n.attr=='__doc__' or isinstance(n,ast.Constant) and n.value=='__doc__' for n in ast.walk(tree)):
        return source
    changed=False
    for node in ast.walk(tree):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.body and isinstance(node.body[0],ast.Expr) and isinstance(node.body[0].value,ast.Constant) and isinstance(node.body[0].value.value,str):
            node.body=node.body[1:] or [ast.Pass()];changed=True
    return ast.unparse(ast.fix_missing_locations(tree))+'\n' if changed else source
