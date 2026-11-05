"""Expose independently authored input-admission context, never candidate code."""
import ast

def independent_input_context(reference):
    try:tree=ast.parse(reference)
    except (SyntaxError,TypeError):return ''
    for node in ast.walk(tree):
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef,ast.Module)) and node.body:
            first=node.body[0]
            if isinstance(first,ast.Expr) and isinstance(first.value,ast.Constant) and isinstance(first.value.value,str):
                node.body=node.body[1:] or [ast.Pass()]
    return ast.unparse(tree)
