"""Repair quality in generated code."""
from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_symbol_repair
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python


def _repair_standardized_local_quality_issues(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Batch mechanical local-quality repairs from one validation snapshot."""

    diagnostics = "\n".join(str(error) for error in errors)
    overwritten_by_symbol: dict[str, set[str]] = {}
    for symbol, name in re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): result assigned to "
        r"([A-Za-z_][A-Za-z0-9_]*) is overwritten before use;",
        diagnostics,
    ):
        overwritten_by_symbol.setdefault(symbol, set()).add(name)
    unused_by_symbol: dict[str, set[str]] = {}
    for symbol, names in re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): unused local assignment\(s\) "
        r"introduce dead code: ([A-Za-z_][A-Za-z0-9_, ]*)\.",
        diagnostics,
    ):
        unused_by_symbol.setdefault(symbol, set()).update(
            name.strip()
            for name in names.split(",")
            if name.strip()
        )
    silent_exception_symbols = set(re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): exception proof can pass silently ",
        diagnostics,
    ))
    masked_order_symbols = set(re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): stable-order proof masks the "
        r"returned order with sorted\(\);",
        diagnostics,
    ))
    discarded_transform_symbols = set(re.findall(
        r"\.py:([A-Za-z_][A-Za-z0-9_.]*): discarded pure transform "
        r"introduces dead behavior:",
        diagnostics,
    ))
    if not (
        overwritten_by_symbol
        or unused_by_symbol
        or silent_exception_symbols
        or masked_order_symbols
        or discarded_transform_symbols
    ):
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(generated_files):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        callable_rows: list[
            tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]
        ] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                callable_rows.append((node.name, node))
            elif isinstance(node, ast.ClassDef):
                callable_rows.extend(
                    (f"{node.name}.{member.name}", member)
                    for member in node.body
                    if isinstance(
                        member,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                )
        for symbol, function in callable_rows:
            changed_reasons: list[str] = []
            if symbol in discarded_transform_symbols:
                class DiscardedTransformTransformer(ast.NodeTransformer):
                    def visit_FunctionDef(
                        self,
                        node: ast.FunctionDef,
                    ) -> ast.AST | None:
                        if node is not function:
                            return node
                        return self.generic_visit(node)

                    def visit_AsyncFunctionDef(
                        self,
                        node: ast.AsyncFunctionDef,
                    ) -> ast.AST | None:
                        if node is not function:
                            return node
                        return self.generic_visit(node)

                    def visit_Expr(
                        self,
                        node: ast.Expr,
                    ) -> ast.AST | None:
                        call = node.value
                        if not isinstance(call, ast.Call):
                            return self.generic_visit(node)
                        assignment_name = ""
                        if (
                            isinstance(call.func, ast.Attribute)
                            and isinstance(call.func.value, ast.Name)
                            and call.func.attr
                            in {
                                "casefold",
                                "lower",
                                "lstrip",
                                "removeprefix",
                                "removesuffix",
                                "replace",
                                "rstrip",
                                "strip",
                                "swapcase",
                                "title",
                                "translate",
                                "upper",
                            }
                        ):
                            assignment_name = call.func.value.id
                        elif (
                            isinstance(call.func, ast.Attribute)
                            and isinstance(call.func.value, ast.Name)
                            and call.func.value.id == "re"
                            and call.func.attr in {"sub", "subn"}
                            and len(call.args) >= 3
                            and isinstance(call.args[2], ast.Name)
                        ):
                            assignment_name = call.args[2].id
                        if not assignment_name:
                            return self.generic_visit(node)
                        changed_reasons.append(
                            "consumed validator-proven pure transform result "
                            + assignment_name
                        )
                        return ast.copy_location(
                            ast.Assign(
                                targets=[
                                    ast.Name(
                                        id=assignment_name,
                                        ctx=ast.Store(),
                                    )
                                ],
                                value=call,
                            ),
                            node,
                        )

                transformed = DiscardedTransformTransformer().visit(function)
                if isinstance(
                    transformed,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    function = transformed
            overwritten_names = overwritten_by_symbol.get(symbol, set())
            if overwritten_names:
                discard_indices: set[int] = set()
                for target_name in overwritten_names:
                    assignment_indices = [
                        index
                        for index, statement in enumerate(function.body)
                        if (
                            isinstance(statement, ast.Assign)
                            and len(statement.targets) == 1
                            and isinstance(statement.targets[0], ast.Name)
                            and statement.targets[0].id == target_name
                            and isinstance(statement.value, ast.Call)
                        )
                        or (
                            isinstance(statement, ast.AnnAssign)
                            and isinstance(statement.target, ast.Name)
                            and statement.target.id == target_name
                            and isinstance(statement.value, ast.Call)
                        )
                    ]
                    for current_index, next_index in zip(
                        assignment_indices,
                        assignment_indices[1:],
                    ):
                        next_assignment = function.body[next_index]
                        used_before_overwrite = any(
                            isinstance(node, ast.Name)
                            and isinstance(node.ctx, ast.Load)
                            and node.id == target_name
                            for statement in function.body[
                                current_index + 1:next_index
                            ]
                            for node in ast.walk(statement)
                        )
                        used_by_next_assignment = any(
                            isinstance(node, ast.Name)
                            and isinstance(node.ctx, ast.Load)
                            and node.id == target_name
                            for node in ast.walk(
                                getattr(next_assignment, "value", None)
                            )
                        )
                        if (
                            not used_before_overwrite
                            and not used_by_next_assignment
                        ):
                            discard_indices.add(current_index)
                            changed_reasons.append(
                                f"discarded overwritten {target_name} result"
                            )
                function.body = [
                    (
                        ast.Expr(value=statement.value)
                        if index in discard_indices
                        else statement
                    )
                    for index, statement in enumerate(function.body)
                ]
            unused_names = {
                *unused_by_symbol.get(symbol, set()),
                *unused_by_symbol.get(symbol.rsplit(".", 1)[-1], set()),
            }
            # Diagnostics are a snapshot hint, not authority to break a newer
            # candidate. Reconfirm against the exact final owner AST before
            # removing an assignment; a later load makes the local live.
            loaded_names = {
                candidate.id
                for candidate in ast.walk(function)
                if isinstance(candidate, ast.Name)
                and isinstance(candidate.ctx, ast.Load)
            }
            unused_names.difference_update(loaded_names)
            if unused_names:
                class UnusedLocalTransformer(ast.NodeTransformer):
                    def visit_FunctionDef(
                        self,
                        node: ast.FunctionDef,
                    ) -> ast.AST | None:
                        if node is not function:
                            return node
                        return self.generic_visit(node)

                    def visit_AsyncFunctionDef(
                        self,
                        node: ast.AsyncFunctionDef,
                    ) -> ast.AST | None:
                        if node is not function:
                            return node
                        return self.generic_visit(node)

                    def visit_Assign(
                        self,
                        node: ast.Assign,
                    ) -> ast.AST | None:
                        if (
                            len(node.targets) == 1
                            and isinstance(node.targets[0], ast.Name)
                            and node.targets[0].id in unused_names
                        ):
                            changed_reasons.append(
                                "removed validator-proven unused local "
                                + node.targets[0].id
                            )
                            # Keep a nonempty suite when this was its only
                            # statement. Evaluate nonliteral RHS expressions:
                            # even a comprehension or attribute access can
                            # invoke user code without an explicit AST Call.
                            replacement: ast.stmt = (
                                ast.Expr(value=node.value)
                                if not isinstance(node.value, ast.Constant)
                                else ast.Pass()
                            )
                            return ast.copy_location(replacement, node)
                        return self.generic_visit(node)

                    def visit_AnnAssign(
                        self,
                        node: ast.AnnAssign,
                    ) -> ast.AST | None:
                        if (
                            isinstance(node.target, ast.Name)
                            and node.target.id in unused_names
                        ):
                            changed_reasons.append(
                                "removed validator-proven unused local "
                                + node.target.id
                            )
                            if node.value is None:
                                return ast.copy_location(ast.Pass(), node)
                            replacement: ast.stmt = (
                                ast.Expr(value=node.value)
                                if not isinstance(node.value, ast.Constant)
                                else ast.Pass()
                            )
                            return ast.copy_location(replacement, node)
                        return self.generic_visit(node)

                UnusedLocalTransformer().visit(function)
            if symbol in silent_exception_symbols:
                for try_node in [
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Try)
                    and not node.orelse
                    and any(
                        any(
                            isinstance(child, ast.Assert)
                            for child in ast.walk(handler)
                        )
                        for handler in node.handlers
                    )
                ]:
                    try_node.orelse = [
                        ast.Raise(
                            exc=ast.Call(
                                func=ast.Name(
                                    id="AssertionError",
                                    ctx=ast.Load(),
                                ),
                                args=[
                                    ast.Constant(
                                        value=(
                                            "Expected operation to raise the "
                                            "validated exception type"
                                        )
                                    )
                                ],
                                keywords=[],
                            ),
                            cause=None,
                        )
                    ]
                    changed_reasons.append(
                        "added explicit no-exception failure path"
                    )
            if symbol in masked_order_symbols:
                class DirectOrderTransformer(ast.NodeTransformer):
                    def visit_Call(self, node: ast.Call) -> ast.AST:
                        node = self.generic_visit(node)
                        if (
                            isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Name)
                            and node.func.id == "sorted"
                            and len(node.args) == 1
                            and isinstance(node.args[0], ast.Call)
                            and isinstance(
                                node.args[0].func,
                                ast.Attribute,
                            )
                        ):
                            return node.args[0]
                        return node

                DirectOrderTransformer().visit(function)
                changed_reasons.append(
                    "removed sorted() from stable-order proof"
                )
            if not changed_reasons:
                continue
            ast.fix_missing_locations(function)
            updated_files, splice_errors = (
                apply_project_edit_generated_symbol_repair(
                    updated,
                    path=path,
                    symbol=symbol,
                    replacement_response=ast.unparse(function),
                    forbidden_names=[],
                )
            )
            if splice_errors or updated_files == updated:
                continue
            updated = updated_files
            repairs.append(
                f"{Path(path).name}:{symbol} "
                + ", ".join(dict.fromkeys(changed_reasons))
            )
        # A nested helper is not a top-level symbol-repair owner. Remove only
        # validator-named dead locals from a uniquely identified local helper
        # after parent repairs, preserving every other executable statement.
        current_path, current_original, current_source = updated[file_index]
        try:
            current_tree = ast.parse(current_source, filename=path)
        except SyntaxError:
            continue
        parent_by_node = {
            child: parent
            for parent in ast.walk(current_tree)
            for child in ast.iter_child_nodes(parent)
        }
        nested_helpers = [
            node
            for node, parent in parent_by_node.items()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in unused_by_symbol
        ]
        counts = {
            name: sum(child.name == name for child in nested_helpers)
            for name in {child.name for child in nested_helpers}
        }
        nested_notes: list[str] = []
        for helper in nested_helpers:
            if counts[helper.name] != 1:
                continue
            unused_names = unused_by_symbol[helper.name]

            class NestedUnusedLocalTransformer(ast.NodeTransformer):
                def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
                    return self.generic_visit(node) if node is helper else node

                def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
                    return self.generic_visit(node) if node is helper else node

                def visit_Assign(self, node: ast.Assign) -> ast.AST:
                    if (
                        len(node.targets) == 1
                        and isinstance(node.targets[0], ast.Name)
                        and node.targets[0].id in unused_names
                    ):
                        nested_notes.append(
                            f"{helper.name}: removed validator-proven unused local "
                            f"{node.targets[0].id}"
                        )
                        if isinstance(node.value, ast.Constant) or (
                            isinstance(node.value, (ast.List, ast.Tuple, ast.Set))
                            and not node.value.elts
                        ) or (
                            isinstance(node.value, ast.Dict)
                            and not node.value.keys
                        ) or (
                            isinstance(node.value, ast.Call)
                            and isinstance(node.value.func, ast.Name)
                            and node.value.func.id in {"dict", "list", "set", "tuple"}
                            and not node.value.args
                            and not node.value.keywords
                        ):
                            return ast.copy_location(ast.Pass(), node)
                        return ast.copy_location(ast.Expr(value=node.value), node)
                    return self.generic_visit(node)

                def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
                    if isinstance(node.target, ast.Name) and node.target.id in unused_names:
                        nested_notes.append(
                            f"{helper.name}: removed validator-proven unused local "
                            f"{node.target.id}"
                        )
                        return ast.copy_location(
                            ast.Expr(value=node.value) if node.value is not None else ast.Pass(),
                            node,
                        )
                    return self.generic_visit(node)

            NestedUnusedLocalTransformer().visit(helper)
        if nested_notes:
            ast.fix_missing_locations(current_tree)
            formatted_records, _format_notes = format_project_edit_generated_python(
                [(current_path, current_original, ast.unparse(current_tree).rstrip() + "\n")]
            )
            candidate_source = formatted_records[0][2]
            try:
                compile(candidate_source, path, "exec")
            except (SyntaxError, ValueError):
                continue
            updated[file_index] = (current_path, current_original, candidate_source)
            repairs.extend(f"{Path(path).name}:{note}" for note in nested_notes)
    return updated, repairs


def _repair_local_callable_definition_order(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Move a local callable definition before its first proven runtime use."""

    diagnostics = "\n".join(str(error) for error in errors)
    match = re.search(
        r"NameError: cannot access free variable ['\"]"
        r"([A-Za-z_][A-Za-z0-9_]*)['\"] where it is not associated with a value",
        diagnostics,
    )
    if not match:
        return generated_files, []
    local_name = match.group(1)
    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for function in [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]:
            definition_index = next(
                (
                    index
                    for index, statement in enumerate(function.body)
                    if isinstance(
                        statement,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and statement.name == local_name
                ),
                None,
            )
            if definition_index is None:
                continue
            first_use_index = next(
                (
                    index
                    for index, statement in enumerate(function.body)
                    if index < definition_index
                    and any(
                        isinstance(node, ast.Name)
                        and isinstance(node.ctx, ast.Load)
                        and node.id == local_name
                        for node in ast.walk(statement)
                    )
                ),
                None,
            )
            if first_use_index is None:
                continue
            definition = function.body.pop(definition_index)
            function.body.insert(first_use_index, definition)
            changed = True
            repairs.append(
                f"{function.name}: moved local callable {local_name} before "
                "its first runtime use"
            )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, repairs


def _repair_inferred_collection_type_hints(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace generic annotations when executable collection shape is proven."""

    updated = list(generated_files)
    notes: list[str] = []

    def generic(annotation: ast.AST | None) -> bool:
        return annotation is None or (
            isinstance(annotation, ast.Name)
            and annotation.id in {"Any", "object"}
        )

    mapping_list_annotation = ast.parse(
        "value: list[dict[str, str]]"
    ).body[0].annotation
    callable_annotation = ast.parse(
        "value: Callable[..., object]"
    ).body[0].annotation

    def returns_mapping_list(
        function: ast.FunctionDef | ast.AsyncFunctionDef,
    ) -> bool:
        mapping_record_names = {
            target.id
            for assignment in ast.walk(function)
            if isinstance(assignment, (ast.Assign, ast.AnnAssign))
            and isinstance(assignment.value, ast.Dict)
            and bool(assignment.value.keys)
            and all(
                isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                for key in assignment.value.keys
            )
            for target in (
                assignment.targets
                if isinstance(assignment, ast.Assign)
                else [assignment.target]
            )
            if isinstance(target, ast.Name)
        }
        mapping_list_names = {
            call.func.value.id
            for call in ast.walk(function)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "append"
            and isinstance(call.func.value, ast.Name)
            and call.args
            and (
                (
                    isinstance(call.args[0], ast.Dict)
                    and bool(call.args[0].keys)
                    and all(
                        isinstance(key, ast.Constant)
                        and isinstance(key.value, str)
                        for key in call.args[0].keys
                    )
                )
                or (
                    isinstance(call.args[0], ast.Name)
                    and call.args[0].id in mapping_record_names
                )
            )
        }
        return any(
            isinstance(return_node, ast.Return)
            and return_node.value is not None
            and any(
                isinstance(name, ast.Name)
                and name.id in mapping_list_names
                for name in ast.walk(return_node.value)
            )
            for return_node in ast.walk(function)
        )

    mapping_list_producers: set[tuple[str, str]] = set()
    for path, _original, source in generated_files:
        try:
            producer_tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for class_node in (
            node for node in producer_tree.body if isinstance(node, ast.ClassDef)
        ):
            for method in (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ):
                if returns_mapping_list(method):
                    mapping_list_producers.add(
                        (class_node.name, method.name)
                    )

    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        needs_callable_import = False

        for function in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ):
            if returns_mapping_list(function) and generic(function.returns):
                function.returns = copy.deepcopy(mapping_list_annotation)
                changed = True

            positional = [
                *function.args.posonlyargs,
                *function.args.args,
            ]
            parameter_by_name = {
                argument.arg: argument
                for argument in (
                    *positional,
                    *function.args.kwonlyargs,
                )
                if argument.arg not in {"self", "cls"}
            }
            for loop in (
                node
                for node in ast.walk(function)
                if isinstance(node, (ast.For, ast.AsyncFor))
                and isinstance(node.iter, ast.Name)
                and node.iter.id in parameter_by_name
                and isinstance(node.target, ast.Name)
            ):
                item_name = loop.target.id
                uses_mapping_keys = any(
                    isinstance(node, ast.Subscript)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == item_name
                    and isinstance(node.slice, ast.Constant)
                    and isinstance(node.slice.value, str)
                    for node in ast.walk(loop)
                )
                argument = parameter_by_name[loop.iter.id]
                if uses_mapping_keys and generic(argument.annotation):
                    argument.annotation = copy.deepcopy(
                        mapping_list_annotation
                    )
                    changed = True

        for class_node in (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and any(
                (
                    isinstance(base, ast.Name)
                    and base.id in {"QThread", "QRunnable"}
                )
                or (
                    isinstance(base, ast.Attribute)
                    and base.attr in {"QThread", "QRunnable"}
                )
                for base in node.bases
            )
        ):
            constructor = next(
                (
                    method
                    for method in class_node.body
                    if isinstance(
                        method,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and method.name == "__init__"
                ),
                None,
            )
            if constructor is None:
                continue
            operation_argument = next(
                (
                    argument
                    for argument in (
                        *constructor.args.posonlyargs,
                        *constructor.args.args,
                        *constructor.args.kwonlyargs,
                    )
                    if argument.arg == "operation"
                ),
                None,
            )
            if (
                operation_argument is not None
                and generic(operation_argument.annotation)
            ):
                operation_argument.annotation = copy.deepcopy(
                    callable_annotation
                )
                needs_callable_import = True
                changed = True

        worker_class_names = {
            class_node.name
            for class_node in tree.body
            if isinstance(class_node, ast.ClassDef)
            and any(
                (
                    isinstance(base, ast.Name)
                    and base.id in {"QThread", "QRunnable"}
                )
                or (
                    isinstance(base, ast.Attribute)
                    and base.attr in {"QThread", "QRunnable"}
                )
                for base in class_node.bases
            )
        }
        producer_method_counts: dict[str, int] = {}
        for _producer_owner, producer_method in mapping_list_producers:
            producer_method_counts[producer_method] = (
                producer_method_counts.get(producer_method, 0) + 1
            )

        for class_node in (
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name not in worker_class_names
        ):
            methods_by_name = {
                method.name: method
                for method in class_node.body
                if isinstance(
                    method,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }
            mapping_worker_names: set[str] = set()
            for assignment in (
                node
                for method in methods_by_name.values()
                for node in ast.walk(method)
                if isinstance(node, (ast.Assign, ast.AnnAssign))
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id in worker_class_names
            ):
                operation_values = [
                    keyword.value
                    for keyword in assignment.value.keywords
                    if keyword.arg == "operation"
                ]
                if not operation_values and assignment.value.args:
                    operation_values = [assignment.value.args[0]]
                if not operation_values:
                    continue
                operation = operation_values[0]
                if not isinstance(operation, ast.Attribute):
                    continue
                producer_method = operation.attr
                producer_owner = ""
                if (
                    isinstance(operation.value, ast.Call)
                    and isinstance(operation.value.func, ast.Name)
                ):
                    producer_owner = operation.value.func.id
                elif isinstance(operation.value, ast.Name):
                    producer_owner = operation.value.id
                producer_is_proven = (
                    (producer_owner, producer_method)
                    in mapping_list_producers
                    or (
                        not producer_owner
                        and producer_method_counts.get(producer_method) == 1
                    )
                )
                if not producer_is_proven:
                    continue
                targets = (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                mapping_worker_names.update(
                    target.attr
                    for target in targets
                    if isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                )

            for connection in (
                node
                for method in methods_by_name.values()
                for node in ast.walk(method)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "connect"
                and len(node.args) == 1
                and isinstance(node.func.value, ast.Attribute)
                and node.func.value.attr
                in {"complete", "completed", "result", "succeeded"}
                and isinstance(node.func.value.value, ast.Attribute)
                and isinstance(node.func.value.value.value, ast.Name)
                and node.func.value.value.value.id == "self"
                and node.func.value.value.attr in mapping_worker_names
                and isinstance(node.args[0], ast.Attribute)
                and isinstance(node.args[0].value, ast.Name)
                and node.args[0].value.id == "self"
            ):
                handler = methods_by_name.get(connection.args[0].attr)
                if handler is None:
                    continue
                handler_parameters = [
                    *handler.args.posonlyargs,
                    *handler.args.args,
                ]
                if (
                    handler_parameters
                    and handler_parameters[0].arg in {"self", "cls"}
                ):
                    handler_parameters = handler_parameters[1:]
                if not handler_parameters:
                    continue
                result_parameter = handler_parameters[0]
                if (
                    result_parameter.annotation is None
                    or ast.dump(
                        result_parameter.annotation,
                        include_attributes=False,
                    )
                    != ast.dump(
                        mapping_list_annotation,
                        include_attributes=False,
                    )
                ):
                    result_parameter.annotation = copy.deepcopy(
                        mapping_list_annotation
                    )
                    changed = True
                for delegated_call in (
                    node
                    for node in ast.walk(handler)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "self"
                    and node.func.attr in methods_by_name
                    and node.args
                ):
                    delegated_method = methods_by_name[delegated_call.func.attr]
                    delegated_parameters = [
                        *delegated_method.args.posonlyargs,
                        *delegated_method.args.args,
                    ]
                    if (
                        delegated_parameters
                        and delegated_parameters[0].arg in {"self", "cls"}
                    ):
                        delegated_parameters = delegated_parameters[1:]
                    if not delegated_parameters:
                        continue
                    delegated_parameter = delegated_parameters[0]
                    consumes_collection = any(
                        isinstance(loop, (ast.For, ast.AsyncFor))
                        and isinstance(loop.iter, ast.Name)
                        and loop.iter.id == delegated_parameter.arg
                        for loop in ast.walk(delegated_method)
                    )
                    if not consumes_collection:
                        continue
                    argument = delegated_call.args[0]
                    if (
                        isinstance(argument, ast.List)
                        and len(argument.elts) == 1
                        and isinstance(argument.elts[0], ast.Name)
                        and argument.elts[0].id == result_parameter.arg
                    ):
                        delegated_call.args[0] = ast.copy_location(
                            ast.Name(
                                id=result_parameter.arg,
                                ctx=ast.Load(),
                            ),
                            argument,
                        )
                        changed = True
                    if (
                        delegated_parameter.annotation is None
                        or ast.dump(
                            delegated_parameter.annotation,
                            include_attributes=False,
                        )
                        != ast.dump(
                            mapping_list_annotation,
                            include_attributes=False,
                        )
                    ):
                        delegated_parameter.annotation = copy.deepcopy(
                            mapping_list_annotation
                        )
                        changed = True

        if needs_callable_import:
            typing_import = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, ast.ImportFrom)
                    and node.module == "typing"
                ),
                None,
            )
            if typing_import is None:
                tree.body.insert(
                    0,
                    ast.ImportFrom(
                        module="typing",
                        names=[ast.alias(name="Callable")],
                        level=0,
                    ),
                )
            elif "Callable" not in {
                alias.asname or alias.name
                for alias in typing_import.names
            }:
                typing_import.names.append(ast.alias(name="Callable"))

        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
            notes.append(
                f"{Path(path).name}: replaced generic callable and mapping "
                "collection annotations with executable-shape types."
            )
    return updated, notes
