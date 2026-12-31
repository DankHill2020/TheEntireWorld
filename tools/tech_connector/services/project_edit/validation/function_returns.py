"""Check for missing returns and required calls to other functions."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Mapping


def find_missing_returns_and_calls(
    implementation_plan: Mapping[str, Any],
    trees: Mapping[str, ast.Module],
) -> list[str]:
    """Reject missing outer returns and explicitly required sibling calls."""

    callable_names = {
        node.name
        for tree in trees.values()
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    gaps: list[str] = []
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping) or chunk.get("kind") != "function":
            continue
        owner = str(chunk.get("owner") or "")
        path = str(Path(str(chunk.get("path") or "")).resolve())
        tree = trees.get(path)
        if tree is None or not owner:
            continue
        function = next(
            (node for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name == owner),
            None,
        )
        if function is None:
            continue
        requirements = " ".join(
            str(row.get("text") or row.get("requirement") or "")
            if isinstance(row, Mapping) else str(row)
            for row in chunk.get("requirements") or []
        )
        if re.search(r"\breturns? a tuple\b", requirements, re.IGNORECASE):
            class OuterReturns(ast.NodeVisitor):
                def __init__(self) -> None:
                    self.values: list[ast.expr | None] = []

                def visit_Return(self, node: ast.Return) -> None:
                    self.values.append(node.value)

                def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                    return

                def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                    return

                def visit_ClassDef(self, node: ast.ClassDef) -> None:
                    return

            returns = OuterReturns()
            for statement in function.body:
                returns.visit(statement)
            if not any(
                value is not None
                and not (isinstance(value, ast.Constant) and value.value is None)
                for value in returns.values
            ):
                gaps.append(
                    f"{path}:{owner}: approved tuple result has no value-return "
                    "in the public owner; a nested helper return or yield is not "
                    "the callable's result."
                )
        required_calls = {
            name for name in re.findall(
                r"\busing\s+([A-Za-z_]\w*)\b", requirements, re.IGNORECASE,
            )
            if name in callable_names and name != owner
        }
        for dependency in sorted(required_calls):
            aliases = {dependency}
            for statement in [*tree.body, *ast.walk(function)]:
                if isinstance(statement, ast.ImportFrom):
                    aliases.update(
                        alias.asname or alias.name
                        for alias in statement.names if alias.name == dependency
                    )
            nested = {
                child.name: child
                for child in ast.walk(function)
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                and child is not function
            }

            class CallsOutsideNestedDefinitions(ast.NodeVisitor):
                def __init__(self) -> None:
                    self.calls: list[ast.Call] = []
                    self.loaded_names: set[str] = set()

                def visit_Call(self, call: ast.Call) -> None:
                    self.calls.append(call)
                    self.generic_visit(call)

                def visit_Name(self, name: ast.Name) -> None:
                    if isinstance(name.ctx, ast.Load):
                        self.loaded_names.add(name.id)

                def visit_FunctionDef(self, child: ast.FunctionDef) -> None:
                    return

                def visit_AsyncFunctionDef(self, child: ast.AsyncFunctionDef) -> None:
                    return

                def visit_ClassDef(self, child: ast.ClassDef) -> None:
                    return

            reachable_calls: list[ast.Call] = []
            pending = [function]
            visited: set[int] = set()
            while pending:
                current = pending.pop()
                if id(current) in visited:
                    continue
                visited.add(id(current))
                visitor = CallsOutsideNestedDefinitions()
                for statement in current.body:
                    visitor.visit(statement)
                reachable_calls.extend(visitor.calls)
                # A callback may be passed to another callable rather than
                # invoked syntactically here. Follow loaded helper names to
                # avoid rejecting that valid delegation shape.
                pending.extend(
                    nested[name]
                    for name in visitor.loaded_names & nested.keys()
                )
            if not any(
                isinstance(call.func, ast.Name) and call.func.id in aliases
                or isinstance(call.func, ast.Attribute)
                and call.func.attr == dependency
                for call in reachable_calls
            ):
                gaps.append(
                    f"{path}:{owner}: approved `using {dependency}` dependency "
                    "is never called by the public owner or its nested helpers."
                )
    return gaps
