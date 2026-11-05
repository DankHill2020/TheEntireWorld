"""Detect shared mutable instance state without relying on method-name prefixes."""
from __future__ import annotations
import ast
from pathlib import Path

def has_shared_mutable_state(node: ast.ClassDef) -> bool:
    """Find an instance attribute changed in one method and used in another.

    :param node: Existing class AST within an approved class edit boundary.
    :return: Whether multiple methods participate in mutable shared state.
    """
    usage = {}
    mutated = {}
    for method in node.body:
        if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        arguments = [*method.args.posonlyargs, *method.args.args]
        if not arguments:
            continue
        instance = arguments[0].arg
        def attribute(value: ast.AST) -> str:
            while isinstance(value, (ast.Attribute, ast.Subscript)):
                if isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name) and value.value.id == instance:
                    return value.attr
                value = value.value
            return ''
        class Observe(ast.NodeVisitor):
            def visit_FunctionDef(self, value: ast.FunctionDef) -> None:
                pass
            def visit_AsyncFunctionDef(self, value: ast.AsyncFunctionDef) -> None:
                pass
            def visit_ClassDef(self, value: ast.ClassDef) -> None:
                pass
            def visit_Attribute(self, value: ast.Attribute) -> None:
                name = attribute(value)
                if name:
                    usage.setdefault(name, set()).add(method.name)
                    if isinstance(value.ctx, (ast.Store, ast.Del)):
                        mutated.setdefault(name, set()).add(method.name)
                self.generic_visit(value)
            def visit_Subscript(self, value: ast.Subscript) -> None:
                name = attribute(value)
                if name and isinstance(value.ctx, (ast.Store, ast.Del)):
                    mutated.setdefault(name, set()).add(method.name)
                self.generic_visit(value)
            def visit_Call(self, value: ast.Call) -> None:
                # An instance-owned container call can mutate shared state;
                # a read-only call alone cannot authorize repair. Require a
                # matching attribute assignment elsewhere as an extra witness.
                self.generic_visit(value)
        visitor = Observe()
        for statement in method.body:
            visitor.visit(statement)
    return any(len(usage.get(name, set())) > 1 and writers for name, writers in mutated.items())


def approved_shared_state_class_keys(files: list[tuple[str, str, str]], plan: dict,
                                     targets: list[dict]) -> set[tuple[str, str]]:
    """Select shared-state repair only within approved affected class owners.

    :param files: Current generated source overlays.
    :param plan: Already approved implementation plan, never changed here.
    :param targets: Verified production failure owners.
    :return: Existing approved class boundaries; no unapproved files are added.
    """
    result = set()
    for path, _original, source in files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        resolved = str(Path(path).resolve())
        for node in tree.body:
            if not isinstance(node, ast.ClassDef) or not has_shared_mutable_state(node):
                continue
            approved = any(str(chunk.get('kind') or '') == 'class'
                and str(Path(str(chunk.get('path') or '')).resolve()) == resolved
                and str(chunk.get('owner') or chunk.get('symbol') or chunk.get('name') or '') == node.name
                for chunk in plan.get('chunks') or [] if isinstance(chunk, dict))
            affected = any(str(target.get('symbol') or '').startswith(node.name + '.')
                and str(Path(str(target.get('path') or '')).resolve()) == resolved
                for target in targets)
            if approved and affected:
                result.add((path, node.name))
    return result
