"""Repair records in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.symbols import (
    _find_repair_method,
    _parse_repair_source,
    _render_repaired_source,
)


def _repair_mapping_record_attribute_access(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace invented record attributes with validator-proven mapping keys."""

    targets: dict[tuple[str, str, str], set[tuple[str, str]]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<owner>[A-Za-z_][A-Za-z0-9_]*)\."
        r"(?P<method>[A-Za-z_][A-Za-z0-9_]*): internal dependency returns "
        r"mapping records; replace invented item attributes with proven keys: "
        r"(?P<attributes>.+?)\. Proven keys: (?P<keys>.+?)\.$"
    )
    for error in errors:
        match = pattern.match(str(error))
        if not match:
            continue
        proven_keys = {
            value.strip()
            for value in match.group("keys").split(",")
            if value.strip()
        }
        replacements = {
            (item_name, key)
            for value in match.group("attributes").split(",")
            for item_name, separator, key in [value.strip().partition(".")]
            if separator and item_name and key in proven_keys
        }
        if replacements:
            targets[(
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
                match.group("method"),
            )] = replacements
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        matching = {
            (owner, method): replacements
            for (target_path, owner, method), replacements in targets.items()
            if target_path == resolved_path
        }
        if not matching:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for class_node in (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        ):
            for method in (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and (class_node.name, node.name) in matching
            ):
                replacements = matching[(class_node.name, method.name)]
                for attribute in (
                    node
                    for node in ast.walk(method)
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.ctx, ast.Load)
                    and isinstance(node.value, ast.Name)
                    and (node.value.id, node.attr) in replacements
                ):
                    replacement = ast.Subscript(
                        value=ast.Name(
                            id=attribute.value.id,
                            ctx=ast.Load(),
                        ),
                        slice=ast.Constant(value=attribute.attr),
                        ctx=ast.Load(),
                    )
                    for parent in ast.walk(method):
                        for field, value in ast.iter_fields(parent):
                            if value is attribute:
                                setattr(parent, field, replacement)
                            elif isinstance(value, list):
                                for index, item in enumerate(value):
                                    if item is attribute:
                                        value[index] = replacement
                    changed = True
                if changed:
                    notes.append(
                        f"{Path(path).name}:{class_node.name}.{method.name}: "
                        "replaced invented record attributes with proven mapping "
                        "key access."
                    )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_scalar_name_result_access(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Use a proven scalar helper name instead of indexing it as a record."""

    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<owner>[A-Za-z_][A-Za-z0-9_]*): "
        r"(?P<helper>[A-Za-z_][A-Za-z0-9_]*) returns name strings, but "
        r"(?P<item>[A-Za-z_][A-Za-z0-9_]*) is indexed as a mapping "
        r"inside the result loop;"
    )
    targets: dict[str, set[tuple[str, str, str]]] = {}
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault(str(Path(match.group("path")).resolve()), set()).add(
                (match.group("owner"), match.group("helper"), match.group("item"))
            )
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        applicable = targets.get(str(Path(path).resolve()), set())
        if not applicable:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for function in tree.body:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for owner, helper, item in applicable:
                if function.name != owner:
                    continue
                class OwnerNodes(ast.NodeVisitor):
                    """Collect this callable's statements without nested callables."""

                    def __init__(self) -> None:
                        self.assignments: list[ast.Assign | ast.AnnAssign] = []
                        self.loops: list[ast.For | ast.AsyncFor] = []

                    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                        if node is function:
                            self.generic_visit(node)

                    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                        if node is function:
                            self.generic_visit(node)

                    def visit_ClassDef(self, node: ast.ClassDef) -> None:
                        return

                    def visit_Lambda(self, node: ast.Lambda) -> None:
                        return

                    def visit_Assign(self, node: ast.Assign) -> None:
                        self.assignments.append(node)
                        self.generic_visit(node)

                    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
                        self.assignments.append(node)
                        self.generic_visit(node)

                    def visit_For(self, node: ast.For) -> None:
                        self.loops.append(node)
                        self.generic_visit(node)

                    def visit_AsyncFor(self, node: ast.AsyncFor) -> None:
                        self.loops.append(node)
                        self.generic_visit(node)

                owner_nodes = OwnerNodes()
                owner_nodes.visit(function)
                assignments = [
                    node for node in owner_nodes.assignments
                ]
                assignment_counts: dict[str, int] = {}
                for assignment in assignments:
                    for target in (
                        assignment.targets if isinstance(assignment, ast.Assign)
                        else [assignment.target]
                    ):
                        if isinstance(target, ast.Name):
                            assignment_counts[target.id] = assignment_counts.get(target.id, 0) + 1
                scalar_results = {
                    target.id
                    for assignment in assignments
                    if isinstance(assignment.value, ast.Call)
                    and isinstance(assignment.value.func, ast.Name)
                    and assignment.value.func.id == helper
                    for target in (
                        assignment.targets if isinstance(assignment, ast.Assign)
                        else [assignment.target]
                    )
                    if isinstance(target, ast.Name)
                    and assignment_counts.get(target.id) == 1
                }
                for loop in owner_nodes.loops:
                    if not isinstance(loop.target, ast.Name) or loop.target.id != item:
                        continue
                    from_helper = (
                        isinstance(loop.iter, ast.Call)
                        and isinstance(loop.iter.func, ast.Name)
                        and loop.iter.func.id == helper
                    ) or (
                        isinstance(loop.iter, ast.Name)
                        and loop.iter.id in scalar_results
                    )
                    if not from_helper:
                        continue
                    if any(
                        isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
                        and any(
                            isinstance(target, ast.Name) and target.id == item
                            for target in (
                                node.targets if isinstance(node, ast.Assign)
                                else [node.target]
                            )
                        )
                        for statement in loop.body
                        for node in ast.walk(statement)
                    ):
                        continue

                    class ScalarNameRewrite(ast.NodeTransformer):
                        """Rewrite only the proven `name` key in this loop body."""

                        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
                            return node

                        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
                            return node

                        def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
                            return node

                        def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
                            nonlocal changed
                            if (
                                isinstance(node.value, ast.Name)
                                and node.value.id == item
                                and isinstance(node.slice, ast.Constant)
                                and node.slice.value == "name"
                                and isinstance(node.ctx, ast.Load)
                            ):
                                changed = True
                                return ast.copy_location(ast.Name(id=item, ctx=ast.Load()), node)
                            return self.generic_visit(node)

                    rewriter = ScalarNameRewrite()
                    loop.body = [rewriter.visit(statement) for statement in loop.body]
                if changed:
                    notes.append(
                        f"{Path(path).name}:{owner}: used scalar names returned by "
                        f"{helper} instead of indexing them as records."
                    )
        if changed:
            updated[index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_raw_entry_manifest_name(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Use a proven selected scalar name in a manifest row and its path."""

    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<owner>[A-Za-z_]\w*): "
        r"a selection helper returns name strings, but dict field "
        r"'(?P<field>[A-Za-z_]\w*)' stores raw input entry "
        r"(?P<raw>[A-Za-z_]\w*); use a name from "
        r"(?P<selected>[A-Za-z_]\w*) for the row"
    )
    targets: dict[str, set[tuple[str, str, str, str]]] = {}
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault(str(Path(match.group("path")).resolve()), set()).add(
                (match.group("owner"), match.group("field"),
                 match.group("raw"), match.group("selected"))
            )
    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        applicable = targets.get(str(Path(path).resolve()), set())
        if not applicable:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for function in tree.body:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for owner, field, raw, selected in applicable:
                if function.name != owner:
                    continue
                scalar_iterables = {
                    target.id
                    for assignment in ast.walk(function)
                    if isinstance(assignment, ast.Assign)
                    and isinstance(assignment.value, ast.Call)
                    and isinstance(assignment.value.func, ast.Name)
                    and assignment.value.func.id.startswith("collect_")
                    for target in assignment.targets
                    if isinstance(target, ast.Name)
                }
                for loop in ast.walk(function):
                    if not (
                        isinstance(loop, (ast.For, ast.AsyncFor))
                        and isinstance(loop.target, ast.Name)
                        and loop.target.id == selected
                        and isinstance(loop.iter, ast.Name)
                        and loop.iter.id in scalar_iterables
                    ):
                        continue
                    raw_lookups = [
                        assignment for statement in loop.body
                        for assignment in ast.walk(statement)
                        if isinstance(assignment, ast.Assign)
                        and any(isinstance(target, ast.Name) and target.id == raw
                                for target in assignment.targets)
                        and isinstance(assignment.value, ast.Call)
                        and isinstance(assignment.value.func, ast.Name)
                        and assignment.value.func.id == "next"
                        and assignment.value.args
                        and isinstance(assignment.value.args[0], ast.GeneratorExp)
                    ]
                    if len(raw_lookups) != 1:
                        continue

                    class RowRewrite(ast.NodeTransformer):
                        def __init__(self) -> None:
                            self.row_changed = False
                            self.in_output_path = False

                        def visit_Assign(self, node: ast.Assign) -> ast.AST:
                            if any(
                                isinstance(target, ast.Name)
                                and target.id == "output_path"
                                for target in node.targets
                            ):
                                self.in_output_path = True
                                node.value = self.visit(node.value)
                                self.in_output_path = False
                                return node
                            return self.generic_visit(node)

                        def visit_FormattedValue(self, node: ast.FormattedValue) -> ast.AST:
                            value = node.value
                            if (
                                self.in_output_path
                                and
                                isinstance(value, ast.Subscript)
                                and isinstance(value.value, ast.Name)
                                and value.value.id == raw
                                and isinstance(value.slice, ast.Constant)
                                and value.slice.value == "name"
                            ):
                                node.value = ast.copy_location(
                                    ast.Name(id=selected, ctx=ast.Load()), value
                                )
                            return self.generic_visit(node)

                        def visit_Dict(self, node: ast.Dict) -> ast.AST:
                            for key_index, (key, value) in enumerate(
                                zip(node.keys, node.values)
                            ):
                                if (
                                    isinstance(key, ast.Constant)
                                    and key.value == field
                                    and isinstance(value, ast.Name)
                                    and value.id == raw
                                ):
                                    node.values[key_index] = ast.copy_location(
                                        ast.Name(id=selected, ctx=ast.Load()), value
                                    )
                                    self.row_changed = True
                                if (
                                    isinstance(key, ast.Constant)
                                    and key.value == "output_path"
                                ):
                                    self.in_output_path = True
                                    node.values[key_index] = self.visit(node.values[key_index])
                                    self.in_output_path = False
                            return self.generic_visit(node)

                    rewriter = RowRewrite()
                    rewritten = [rewriter.visit(statement) for statement in loop.body]
                    if rewriter.row_changed:
                        # The lookup was needed only to recover the raw entry.
                        # Once the row and path use the selected scalar name,
                        # retaining an otherwise unused `next(...)` creates
                        # dead code (and can consume one-shot input iterables).
                        if raw_lookups[0] in rewritten and not any(
                            isinstance(read, ast.Name)
                            and isinstance(read.ctx, ast.Load)
                            and read.id == raw
                            for statement in rewritten
                            if statement is not raw_lookups[0]
                            for read in ast.walk(statement)
                        ):
                            rewritten.remove(raw_lookups[0])
                        loop.body = rewritten
                        changed = True
                        notes.append(
                            f"{Path(path).name}:{owner}: stored selected scalar "
                            f"{selected} in {field} row instead of raw entry {raw}"
                        )
                # A second common shape loops the raw input and tests each
                # entry against the helper's scalar-name result. That can
                # re-add disabled duplicates and cannot preserve the helper's
                # canonical spelling. Iterate the proven helper result itself.
                parameter_names = {argument.arg for argument in function.args.args}
                if selected in scalar_iterables:
                    for loop in ast.walk(function):
                        if not (
                            isinstance(loop, (ast.For, ast.AsyncFor))
                            and isinstance(loop.target, ast.Name)
                            and loop.target.id == raw
                            and isinstance(loop.iter, ast.Name)
                            and loop.iter.id in parameter_names
                            and len(loop.body) == 1
                            and isinstance(loop.body[0], ast.If)
                            and not loop.body[0].orelse
                        ):
                            continue
                        guard = loop.body[0]
                        if not any(
                            isinstance(compare, ast.Compare)
                            and len(compare.ops) == 1
                            and isinstance(compare.ops[0], ast.In)
                            and len(compare.comparators) == 1
                            and isinstance(compare.comparators[0], ast.Name)
                            and compare.comparators[0].id == selected
                            and any(
                                isinstance(node, ast.Subscript)
                                and isinstance(node.value, ast.Name)
                                and node.value.id == raw
                                and isinstance(node.slice, ast.Constant)
                                and node.slice.value == "name"
                                for node in ast.walk(compare.left)
                            )
                            for compare in ast.walk(guard.test)
                        ):
                            continue
                        if any(
                            isinstance(node, ast.Subscript)
                            and isinstance(node.value, ast.Name)
                            and node.value.id == raw
                            and not (
                                isinstance(node.slice, ast.Constant)
                                and node.slice.value == "name"
                            )
                            for statement in guard.body for node in ast.walk(statement)
                        ):
                            continue
                        row_fields = [
                            value
                            for statement in guard.body for node in ast.walk(statement)
                            if isinstance(node, ast.Dict)
                            for key, value in zip(node.keys, node.values)
                            if isinstance(key, ast.Constant)
                            and key.value == field
                            and isinstance(value, ast.Name)
                            and value.id == raw
                        ]
                        if len(row_fields) != 1:
                            continue

                        class RawNameToScalar(ast.NodeTransformer):
                            def visit_Subscript(self, node: ast.Subscript) -> ast.AST:
                                if (
                                    isinstance(node.value, ast.Name)
                                    and node.value.id == raw
                                    and isinstance(node.slice, ast.Constant)
                                    and node.slice.value == "name"
                                    and isinstance(node.ctx, ast.Load)
                                ):
                                    return ast.copy_location(
                                        ast.Name(id=raw, ctx=ast.Load()), node
                                    )
                                return self.generic_visit(node)

                        loop.iter = ast.Name(id=selected, ctx=ast.Load())
                        loop.body = [RawNameToScalar().visit(statement)
                                     for statement in guard.body]
                        changed = True
                        notes.append(
                            f"{Path(path).name}:{owner}: iterated selected scalar "
                            f"names instead of raw input entries for {field} rows"
                        )
        if changed:
            updated[index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_path_union_shape_contracts(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair only exact union-method and tuple-shape errors from the plan guard."""

    targets: dict[tuple[str, str], dict[str, set[str] | bool]] = {}
    for error in errors:
        match = re.match(r"^(.+?\.py):([A-Za-z_]\w*): (.+)$", str(error))
        if not match:
            continue
        path, owner, detail = match.groups()
        path = re.sub(r"^(?:\[[^\]\n]+\]\s*)+", "", path)
        try:
            key = (str(Path(path).resolve()), owner)
        except (OSError, ValueError):
            continue
        target = targets.setdefault(key, {"path_only": set(), "str_only": set(),
                                          "tuple_result": False,
                                          "virtual_path": set(),
                                          "no_exists": False,
                                          "optional_slash": set()})
        name = re.search(r"`([A-Za-z_]\w*)` accepts str or Path", detail)
        if name and "Path-only attribute" in detail:
            target["path_only"].add(name.group(1))
        if name and "str-only endswith" in detail:
            target["str_only"].add(name.group(1))
        if "request requires a tuple but the owner returns a list" in detail:
            target["tuple_result"] = True
        virtual_name = re.search(r"`([A-Za-z_]\w*)` /Game is a virtual", detail)
        if virtual_name:
            target["virtual_path"].add(virtual_name.group(1))
        if "virtual asset mapping must not call filesystem exists()" in detail:
            target["no_exists"] = True
        optional_name = re.search(r"`([A-Za-z_]\w*)` (?:incorrectly requires a trailing slash|joined with '/' without)", detail)
        if optional_name:
            target["optional_slash"].add(optional_name.group(1))
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for function in tree.body:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            target = targets.get((str(Path(path).resolve()), function.name))
            if not target:
                continue
            path_only = target["path_only"]
            str_only = target["str_only"]
            virtual_names = target["virtual_path"]
            optional_slash_names = target["optional_slash"]
            list_names = {
                assignment_target.id
                for node in ast.walk(function)
                if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.List)
                for assignment_target in node.targets
                if isinstance(assignment_target, ast.Name)
            }

            class Repair(ast.NodeTransformer):
                def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
                    nonlocal changed
                    node = self.generic_visit(node)
                    left = node.left
                    if (
                        isinstance(node.op, ast.Div)
                        and isinstance(left, ast.Call)
                        and len(left.args) == 1
                        and isinstance(left.args[0], ast.Name)
                        and left.args[0].id in virtual_names
                        and (
                            isinstance(left.func, ast.Name) and left.func.id == "Path"
                            or isinstance(left.func, ast.Attribute)
                            and left.func.attr == "Path"
                        )
                    ):
                        changed = True
                        folder = left.args[0].id
                        return ast.copy_location(ast.BinOp(
                            left=ast.BinOp(
                                left=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(id=folder, ctx=ast.Load()),
                                        attr="rstrip", ctx=ast.Load(),
                                    ),
                                    args=[ast.Constant(value="/")], keywords=[],
                                ),
                                op=ast.Add(), right=ast.Constant(value="/"),
                            ),
                            op=ast.Add(), right=node.right,
                        ), node)
                    if (
                        isinstance(node.op, ast.Add)
                        and isinstance(node.left, ast.BinOp)
                        and isinstance(node.left.op, ast.Add)
                        and isinstance(node.left.left, ast.Name)
                        and node.left.left.id in optional_slash_names
                        and isinstance(node.left.right, ast.Constant)
                        and node.left.right.value == "/"
                    ):
                        changed = True
                        folder = node.left.left.id
                        node.left.left = ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id=folder, ctx=ast.Load()),
                                attr="rstrip", ctx=ast.Load(),
                            ),
                            args=[ast.Constant(value="/")], keywords=[],
                        )
                    return node

                def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
                    nonlocal changed
                    node = self.generic_visit(node)
                    test = node.test
                    if (
                        isinstance(test, ast.UnaryOp)
                        and isinstance(test.op, ast.Not)
                        and isinstance(test.operand, ast.Call)
                        and isinstance(test.operand.func, ast.Attribute)
                        and test.operand.func.attr == "endswith"
                        and isinstance(test.operand.func.value, ast.Name)
                        and test.operand.func.value.id in optional_slash_names
                        and not node.orelse
                        and node.body
                        and all(isinstance(statement, ast.Raise)
                                for statement in node.body)
                    ):
                        changed = True
                        return []
                    return node

                def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
                    nonlocal changed
                    node = self.generic_visit(node)
                    if target["no_exists"] and isinstance(node.op, ast.And):
                        retained = [
                            value for value in node.values
                            if not (
                                isinstance(value, ast.Call)
                                and isinstance(value.func, ast.Attribute)
                                and value.func.attr == "exists"
                                and not value.args and not value.keywords
                            )
                        ]
                        if len(retained) < len(node.values) and retained:
                            changed = True
                            return retained[0] if len(retained) == 1 else ast.BoolOp(
                                op=ast.And(), values=retained,
                            )
                    return node

                def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
                    nonlocal changed
                    node = self.generic_visit(node)
                    if (node.attr in {"stem", "suffix", "name", "parent"}
                            and isinstance(node.value, ast.Name)
                            and node.value.id in path_only):
                        changed = True
                        return ast.copy_location(ast.Attribute(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(id="pathlib", ctx=ast.Load()),
                                    attr="Path", ctx=ast.Load(),
                                ),
                                args=[ast.Name(id=node.value.id, ctx=ast.Load())],
                                keywords=[],
                            ),
                            attr=node.attr,
                            ctx=node.ctx,
                        ), node)
                    return node

                def visit_Call(self, node: ast.Call) -> ast.AST:
                    nonlocal changed
                    node = self.generic_visit(node)
                    if (isinstance(node.func, ast.Attribute)
                            and node.func.attr == "endswith"
                            and isinstance(node.func.value, ast.Name)
                            and node.func.value.id in str_only
                            and len(node.args) == 1
                            and isinstance(node.args[0], ast.Constant)
                            and isinstance(node.args[0].value, str)
                            and not node.keywords):
                        name = node.func.value.id
                        changed = True
                        return ast.copy_location(ast.parse(
                            f"str({name}).lower().endswith("
                            f"{node.args[0].value.lower()!r})",
                            mode="eval",
                        ).body, node)
                    return node

                def visit_Return(self, node: ast.Return) -> ast.AST:
                    nonlocal changed
                    node = self.generic_visit(node)
                    if (target["tuple_result"]
                            and (
                                isinstance(node.value, (ast.List, ast.ListComp))
                                or isinstance(node.value, ast.Name)
                                and node.value.id in list_names
                            )):
                        changed = True
                        node.value = ast.Call(
                            func=ast.Name(id="tuple", ctx=ast.Load()),
                            args=[node.value], keywords=[],
                        )
                    return node

            Repair().visit(function)
            if changed:
                notes.append(
                    f"{Path(path).name}:{function.name}: normalized union path "
                    "operations and requested tuple result"
                )
        if changed:
            if not any(
                isinstance(node, ast.Import)
                and any(alias.name == "pathlib" for alias in node.names)
                for node in tree.body
            ):
                insert_at = 1 if (
                    tree.body and isinstance(tree.body[0], ast.Expr)
                    and isinstance(tree.body[0].value, ast.Constant)
                    and isinstance(tree.body[0].value.value, str)
                ) else 0
                while (
                    insert_at < len(tree.body)
                    and isinstance(tree.body[insert_at], ast.ImportFrom)
                    and tree.body[insert_at].module == "__future__"
                ):
                    insert_at += 1
                tree.body.insert(insert_at, ast.Import(names=[ast.alias(name="pathlib")]))
            candidate = _render_repaired_source(tree)
            try:
                compile(candidate, path, "exec")
            except (SyntaxError, ValueError):
                continue
            formatted, _ = format_project_edit_generated_python(
                [(path, original, candidate)]
            )
            updated[index] = formatted[0]
    return updated, notes


def _repair_omitted_selective_states(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Extend an existing record-selection guard with omitted requested states."""

    targets: dict[tuple[str, str, str], set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<class>[A-Za-z_][A-Za-z0-9_]*)\."
        r"(?P<method>[A-Za-z_][A-Za-z0-9_]*): selective return predicate "
        r"omits requested state\(s\): (?P<states>.+?)\.?$"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault(
                (
                    str(Path(match.group("path")).resolve()),
                    match.group("class"),
                    match.group("method"),
                ),
                set(),
            ).update(
                state.strip().rstrip(".")
                for state in match.group("states").split(",")
                if state.strip()
            )
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        matching = {
            (class_name, method_name): states
            for (target_path, class_name, method_name), states in targets.items()
            if target_path == str(Path(path).resolve())
        }
        if not matching:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            for method in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                states = matching.get((class_node.name, method.name))
                if not states:
                    continue
                for guard in [
                    node for node in ast.walk(method) if isinstance(node, ast.If)
                ]:
                    if not any(
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "append"
                        for node in ast.walk(ast.Module(body=guard.body, type_ignores=[]))
                    ):
                        continue
                    existing_names = {
                        node.id
                        for node in ast.walk(guard.test)
                        if isinstance(node, ast.Name)
                    }
                    omitted = sorted(states - existing_names)
                    if not omitted:
                        continue
                    guard.test = ast.BoolOp(
                        op=ast.Or(),
                        values=[
                            guard.test,
                            *[
                                ast.Name(id=state, ctx=ast.Load())
                                for state in omitted
                            ],
                        ],
                    )
                    changed = True
                    notes.append(
                        f"{Path(path).name}:{class_node.name}.{method.name}: "
                        "extended record-selection guard with "
                        + ", ".join(omitted)
                        + "."
                    )
                    break
        # Some quality findings spell a module-level owner twice (for example
        # `collect_takes.collect_takes`). In that case the approved `enabled`
        # state is a mapping field on each loop item, not a class-local bool.
        for (class_name, method_name), states in matching.items():
            if class_name != method_name or states != {"enabled"}:
                continue
            function = next(
                (
                    node for node in tree.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == method_name
                ),
                None,
            )
            if function is None:
                continue
            parameter_names = {
                arg.arg for arg in [
                    *function.args.posonlyargs, *function.args.args,
                    *function.args.kwonlyargs,
                ]
            }
            for loop in (
                node for node in function.body
                if isinstance(node, (ast.For, ast.AsyncFor))
                and isinstance(node.target, ast.Name)
                and isinstance(node.iter, ast.Name)
                and node.iter.id in parameter_names
            ):
                if not any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "append"
                    for statement in loop.body
                    for node in ast.walk(statement)
                ):
                    continue
                item = loop.target.id
                if not any(
                    isinstance(node, ast.Subscript)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == item
                    and isinstance(node.slice, ast.Constant)
                    and isinstance(node.slice.value, str)
                    for statement in loop.body
                    for node in ast.walk(statement)
                ):
                    continue
                guard_source = f"if not {item}['enabled']:\n    continue\n"
                guard = ast.parse(guard_source).body[0]
                if loop.body and ast.dump(loop.body[0], include_attributes=False) == ast.dump(
                    guard, include_attributes=False
                ):
                    continue
                loop.body.insert(0, guard)
                changed = True
                notes.append(
                    f"{Path(path).name}:{method_name}: skipped disabled "
                    "mapping records before collecting"
                )
                break
        if changed:
            ast.fix_missing_locations(tree)
            formatted, _ = format_project_edit_generated_python(
                [(path, original, ast.unparse(tree).rstrip() + "\n")]
            )
            updated[file_index] = formatted[0]
    return updated, notes


def _repair_selective_record_append(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Guard an unconditional record append with its proven state predicates."""

    targets: set[tuple[str, str]] = set()
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): selective return "
        r"(?:requirement appends|predicate omits) "
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.add((
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
            ))
    if not targets:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        owners = {
            owner
            for target_path, owner in targets
            if target_path == str(Path(path).resolve())
        }
        if not owners:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner in owners:
            _, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            for loop in [
                node for node in ast.walk(method_node)
                if isinstance(node, (ast.For, ast.AsyncFor))
            ]:
                predicate_names = [
                    target.id
                    for assignment in loop.body
                    if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                    for target in (
                        assignment.targets
                        if isinstance(assignment, ast.Assign)
                        else [assignment.target]
                    )
                    if isinstance(target, ast.Name)
                    and isinstance(
                        assignment.value,
                        (ast.BoolOp, ast.Compare, ast.UnaryOp),
                    )
                ]
                if not predicate_names:
                    continue
                def state_test() -> ast.expr:
                    return (
                        ast.Name(
                            id=predicate_names[0],
                            ctx=ast.Load(),
                        )
                        if len(predicate_names) == 1
                        else ast.BoolOp(
                            op=ast.Or(),
                            values=[
                                ast.Name(id=name, ctx=ast.Load())
                                for name in predicate_names
                            ],
                        )
                    )
                for index, statement in enumerate(list(loop.body)):
                    if (
                        isinstance(statement, ast.If)
                        and len(statement.body) == 1
                        and isinstance(statement.body[0], ast.Continue)
                    ):
                        statement.test = ast.UnaryOp(
                            op=ast.Not(),
                            operand=state_test(),
                        )
                        changed = True
                        continue
                    append_call = next(
                        (
                            call for call in ast.walk(statement)
                            if isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "append"
                        ),
                        None,
                    )
                    if append_call is None:
                        continue
                    if isinstance(statement, ast.If):
                        statement.test = state_test()
                    else:
                        loop.body[index] = ast.If(
                            test=state_test(),
                            body=[statement],
                            orelse=[],
                        )
                    changed = True
                    break
            if changed:
                notes.append(
                    f"{Path(path).name}:{owner}: guarded record append with "
                    "the existing derived state predicates."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_missing_path_state(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Make a validator-proven blank resource path count as missing."""

    targets: set[tuple[str, str]] = set()
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): path-backed `missing` state must "
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.add((
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
            ))
    if not targets:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        owners = {
            owner
            for target_path, owner in targets
            if target_path == str(Path(path).resolve())
        }
        if not owners:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner in owners:
            _, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            for assignment in ast.walk(method_node):
                if not isinstance(
                    assignment,
                    (ast.Assign, ast.AnnAssign),
                ):
                    continue
                targets_for_assignment = (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                if not any(
                    isinstance(target, ast.Name)
                    and target.id == "missing"
                    for target in targets_for_assignment
                ):
                    continue
                if (
                    isinstance(assignment.value, ast.IfExp)
                    and isinstance(
                        assignment.value.orelse,
                        ast.Constant,
                    )
                    and assignment.value.orelse.value is False
                ):
                    assignment.value.orelse = ast.Constant(value=True)
                    changed = True
            if changed:
                notes.append(
                    f"{Path(path).name}:{owner}: normalized blank path "
                    "handling for the approved missing-state predicate."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_contract_proven_mapping_assignment_keys(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair one exact mapping subscript proven wrong by contract validation."""

    issue_marker = (
        ": approved replacement-position contract assigns through a different "
        "key expression "
    )
    issue_pattern = re.compile(
        r"\((?P<actual>[A-Za-z_]\w*)\) instead of the requested "
        r"`(?P<requested>[A-Za-z_]\w*)` key\."
    )
    repairs_by_path: dict[str, list[tuple[str, str, str]]] = {}
    for error in errors:
        if issue_marker not in error:
            continue
        location, detail = error.split(issue_marker, 1)
        if ":" not in location:
            continue
        path, owner = location.rsplit(":", 1)
        match = issue_pattern.search(detail)
        if not match:
            continue
        normalized_path = str(Path(path).resolve(strict=False)).casefold()
        repairs_by_path.setdefault(normalized_path, []).append(
            (owner.strip(), match.group("actual"), match.group("requested"))
        )

    updated: list[tuple[str, str, str]] = []
    notes: list[str] = []
    for path, original_source, source in generated_files:
        requested_repairs = repairs_by_path.get(
            str(Path(path).resolve(strict=False)).casefold(),
            [],
        )
        if not requested_repairs:
            updated.append((path, original_source, source))
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            updated.append((path, original_source, source))
            continue

        line_offsets: list[int] = []
        running_offset = 0
        for line in source.splitlines(keepends=True):
            line_offsets.append(running_offset)
            running_offset += len(line)
        replacements: list[tuple[int, int, str, str]] = []

        for owner, actual_key, requested_key in requested_repairs:
            owner_parts = [part for part in owner.split(".") if part]
            callable_name = owner_parts[-1] if owner_parts else ""
            class_name = owner_parts[-2] if len(owner_parts) > 1 else ""
            callable_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name != callable_name:
                    continue
                if class_name and not any(
                    isinstance(candidate, ast.ClassDef)
                    and candidate.name == class_name
                    and node in candidate.body
                    for candidate in tree.body
                ):
                    continue
                callable_node = node
                break
            if callable_node is None:
                continue
            parameter_names = {
                argument.arg
                for argument in (
                    list(callable_node.args.posonlyargs)
                    + list(callable_node.args.args)
                    + list(callable_node.args.kwonlyargs)
                )
            }
            if requested_key not in parameter_names:
                continue
            wrong_slices = [
                node.slice
                for node in ast.walk(callable_node)
                if isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Store)
                and isinstance(node.slice, ast.Name)
                and node.slice.id == actual_key
            ]
            if not wrong_slices:
                continue
            wrong_slice = wrong_slices[0]
            start = (
                line_offsets[wrong_slice.lineno - 1]
                + int(wrong_slice.col_offset)
            )
            end = (
                line_offsets[wrong_slice.end_lineno - 1]
                + int(wrong_slice.end_col_offset)
            )
            replacements.append((start, end, requested_key, owner))

        repaired_source = source
        for start, end, requested_key, owner in sorted(
            replacements,
            reverse=True,
        ):
            repaired_source = (
                repaired_source[:start]
                + requested_key
                + repaired_source[end:]
            )
            notes.append(
                f"{Path(path).name}:{owner}: replaced the validator-proven "
                f"mapping assignment key with `{requested_key}`."
            )
        updated.append((path, original_source, repaired_source))
    return updated, notes


def _repair_normalized_literal_mapping_keys(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Keep literal string-key mappings consistent with normalized lookups."""

    updated = list(generated_files)
    notes: list[str] = []
    normalizers = {
        "upper": str.upper,
        "lower": str.lower,
        "casefold": str.casefold,
    }
    for file_index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed_maps: set[str] = set()
        for function in [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]:
            literal_maps = {
                target.id: assignment.value
                for assignment in ast.walk(function)
                if isinstance(assignment, ast.Assign)
                and isinstance(assignment.value, ast.Dict)
                and assignment.value.keys
                and all(
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    for key in assignment.value.keys
                )
                for target in assignment.targets
                if isinstance(target, ast.Name)
            }
            for call in [
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in literal_maps
                and node.args
                and isinstance(node.args[0], ast.Call)
                and isinstance(node.args[0].func, ast.Attribute)
                and node.args[0].func.attr in normalizers
            ]:
                map_name = call.func.value.id
                normalizer_name = call.args[0].func.attr
                normalizer = normalizers[normalizer_name]
                mapping = literal_maps[map_name]
                normalized_values = [
                    normalizer(str(key.value))
                    for key in mapping.keys
                ]
                if [
                    str(key.value) for key in mapping.keys
                ] == normalized_values:
                    continue
                for key, value in zip(mapping.keys, normalized_values):
                    key.value = value
                changed_maps.add(map_name)
        if not changed_maps:
            continue
        updated[file_index] = (path, original, _render_repaired_source(tree))
        notes.append(
            f"{Path(path).name}: normalized literal key(s) for lookup "
            f"mapping(s): {', '.join(sorted(changed_maps))}."
        )
    return updated, notes
