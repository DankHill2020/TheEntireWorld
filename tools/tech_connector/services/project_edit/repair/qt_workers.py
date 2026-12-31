"""Repair Qt workers in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.source.symbols import (
    _find_repair_method,
    _parse_repair_source,
    _render_repaired_source,
)


def _repair_integer_progress_contracts(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Apply mechanical integer-widget and terminal-callback progress repairs."""

    diagnostics = "\n".join(str(error) for error in errors)
    if "Invalid progress callback contract:" not in diagnostics:
        return generated_files, []
    targeted_owners = set(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]",
        diagnostics,
    ))
    if not targeted_owners:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        owned_nodes: list[
            tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]
        ] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owned_nodes.append((node.name, node))
            elif isinstance(node, ast.ClassDef):
                owned_nodes.extend(
                    (f"{node.name}.{method.name}", method)
                    for method in node.body
                    if isinstance(
                        method,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                )
        changed = False
        for owner, function in owned_nodes:
            if owner not in targeted_owners:
                continue
            for call in [
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"setValue", "set_value"}
                and len(node.args) == 1
                and "progress" in ast.unparse(node.func.value).casefold()
            ]:
                argument = call.args[0]
                safely_coerced = (
                    isinstance(argument, ast.Call)
                    and isinstance(argument.func, ast.Name)
                    and argument.func.id in {"int", "round"}
                )
                if safely_coerced or not any(
                    isinstance(node, ast.BinOp)
                    and isinstance(node.op, ast.Div)
                    for node in ast.walk(argument)
                ):
                    continue
                call.args[0] = ast.Call(
                    func=ast.Name(id="int", ctx=ast.Load()),
                    args=[argument],
                    keywords=[],
                )
                changed = True
                notes.append(
                    f"{Path(path).name}:{owner}: coerced division-based "
                    "progress-widget value to int."
                )

            callback_names = {
                argument.arg
                for argument in (
                    list(function.args.posonlyargs)
                    + list(function.args.args)
                    + list(function.args.kwonlyargs)
                )
                if argument.arg == "progress_callback"
                or argument.arg.endswith("_progress_callback")
            }
            if not callback_names:
                continue
            callback_calls = [
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in callback_names
                and len(node.args) == 3
            ]
            if not callback_calls or any(
                ast.dump(call.args[0], include_attributes=False)
                == ast.dump(call.args[1], include_attributes=False)
                for call in callback_calls
            ):
                continue
            callback_name = callback_calls[0].func.id
            total_argument = callback_calls[0].args[1]
            if not isinstance(total_argument, ast.Name):
                continue
            total_name = total_argument.id
            for assignment in function.body:
                if (
                    isinstance(assignment, ast.Assign)
                    and len(assignment.targets) == 1
                    and isinstance(assignment.targets[0], ast.Name)
                    and assignment.targets[0].id == total_name
                    and isinstance(assignment.value, ast.Constant)
                    and isinstance(assignment.value.value, int)
                ):
                    assignment.value = ast.Constant(
                        value=len(callback_calls) + 1
                    )
                    break
            return_index = next(
                (
                    index
                    for index in range(len(function.body) - 1, -1, -1)
                    if isinstance(function.body[index], ast.Return)
                ),
                None,
            )
            if return_index is None:
                continue
            terminal = ast.If(
                test=ast.Name(id=callback_name, ctx=ast.Load()),
                body=[
                    ast.Expr(value=ast.Call(
                        func=ast.Name(id=callback_name, ctx=ast.Load()),
                        args=[
                            ast.Name(id=total_name, ctx=ast.Load()),
                            ast.Name(id=total_name, ctx=ast.Load()),
                            ast.Constant(value="Complete."),
                        ],
                        keywords=[],
                    ))
                ],
                orelse=[],
            )
            function.body.insert(return_index, terminal)
            changed = True
            notes.append(
                f"{Path(path).name}:{owner}: added explicit terminal "
                "integer progress event before successful return."
            )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_misplaced_ui_attribute_reconstruction(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove proven constructor-owned widget reassignments from exact methods."""

    targets: dict[tuple[str, str], set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): approved UI attribute "
        r"`(?P<attribute>[A-Za-z_][A-Za-z0-9_]*)` is reconstructed "
        r"outside `__init__`;"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault(
                (
                    str(Path(match.group("path")).resolve()),
                    match.group("owner"),
                ),
                set(),
            ).add(match.group("attribute"))
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        matching = {
            owner: attributes
            for (target_path, owner), attributes in targets.items()
            if target_path == resolved_path
        }
        if not matching:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner, attributes in matching.items():
            _, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            retained_statements: list[ast.stmt] = []
            for statement in method_node.body:
                assignment_targets = (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                    if isinstance(statement, ast.AnnAssign)
                    else []
                )
                reconstructed = (
                    isinstance(statement, (ast.Assign, ast.AnnAssign))
                    and isinstance(statement.value, ast.Call)
                    and any(
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                        and target.attr in attributes
                        for target in assignment_targets
                    )
                )
                if reconstructed:
                    changed = True
                    continue
                retained_statements.append(statement)
            method_node.body = retained_statements or [ast.Pass()]
            if changed:
                notes.append(
                    f"{Path(path).name}:{owner}: removed constructor-owned "
                    "widget reconstruction."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_include_state_checkbox_consumption(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Apply an include-state checkbox to an exact structured-result consumer."""

    targets: dict[tuple[str, str], tuple[str, str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<class>[A-Za-z_][A-Za-z0-9_]*): "
        r"approved attribute `(?P<attribute>include_(?P<state>"
        r"[A-Za-z_][A-Za-z0-9_]*)_checkbox)` is constructed but has no "
        r"meaningful runtime read"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets[
                (
                    str(Path(match.group("path")).resolve()),
                    match.group("class"),
                )
            ] = (match.group("attribute"), match.group("state"))
            continue
        result_filter_match = re.match(
            r"^(?P<path>.+?\.py):"
            r"(?P<class>[A-Za-z_][A-Za-z0-9_]*)\."
            r"[A-Za-z_][A-Za-z0-9_]*: approved result filter "
            r"`(?P<attribute>include_(?P<state>"
            r"[A-Za-z_][A-Za-z0-9_]*)_checkbox)` must be read",
            str(error),
        )
        if result_filter_match:
            targets[
                (
                    str(Path(result_filter_match.group("path")).resolve()),
                    result_filter_match.group("class"),
                )
            ] = (
                result_filter_match.group("attribute"),
                result_filter_match.group("state"),
            )
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        target = targets.get((
            str(Path(path).resolve()),
            next(
                (
                    class_name
                    for target_path, class_name in targets
                    if target_path == str(Path(path).resolve())
                ),
                "",
            ),
        ))
        if target is None:
            continue
        attribute, state = target
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        class_node = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef)
                and (str(Path(path).resolve()), node.name) in targets
            ),
            None,
        )
        if class_node is None:
            continue
        consumer = next(
            (
                method
                for method in class_node.body
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                and method.name != "__init__"
                and any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"addItem", "addItems"}
                    for call in ast.walk(method)
                )
            ),
            None,
        )
        if consumer is None:
            continue
        include_name = f"include_{state}"
        insertion = 1 if (
            consumer.body
            and isinstance(consumer.body[0], ast.Expr)
            and isinstance(consumer.body[0].value, ast.Constant)
            and isinstance(consumer.body[0].value.value, str)
        ) else 0
        consumer.body.insert(
            insertion,
            ast.Assign(
                targets=[ast.Name(id=include_name, ctx=ast.Store())],
                value=ast.Call(
                    func=ast.Attribute(
                        value=ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=attribute,
                            ctx=ast.Load(),
                        ),
                        attr="isChecked",
                        ctx=ast.Load(),
                    ),
                    args=[],
                    keywords=[],
                ),
            ),
        )
        loop = next(
            (
                node
                for node in ast.walk(consumer)
                if isinstance(node, (ast.For, ast.AsyncFor))
                and isinstance(node.target, ast.Name)
            ),
            None,
        )
        if loop is None:
            continue
        loop.body.insert(
            0,
            ast.If(
                test=ast.BoolOp(
                    op=ast.And(),
                    values=[
                        ast.UnaryOp(
                            op=ast.Not(),
                            operand=ast.Name(
                                id=include_name,
                                ctx=ast.Load(),
                            ),
                        ),
                        ast.Compare(
                            left=ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(
                                        id=loop.target.id,
                                        ctx=ast.Load(),
                                    ),
                                    attr="get",
                                    ctx=ast.Load(),
                                ),
                                args=[
                                    ast.Constant(value=state),
                                    ast.Constant(value=False),
                                ],
                                keywords=[],
                            ),
                            ops=[ast.Is()],
                            comparators=[ast.Constant(value=True)],
                        ),
                    ],
                ),
                body=[ast.Continue()],
                orelse=[],
            ),
        )
        updated[file_index] = (path, original, _render_repaired_source(tree))
        notes.append(
            f"{Path(path).name}:{class_node.name}: applied `{attribute}` "
            f"to the `{state}` result filter."
        )
    return updated, notes


def _repair_local_qt_signal_scaffolding(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove invalid method-local Qt signals and preserve worker signal routing."""

    targets: dict[tuple[str, str], set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): Qt Signal declaration\(s\) must be "
        r"class attributes.+?: (?P<signals>[A-Za-z0-9_, ]+)\."
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault(
                (
                    str(Path(match.group("path")).resolve()),
                    match.group("owner"),
                ),
                set(),
            ).update(
                value.strip()
                for value in match.group("signals").split(",")
                if value.strip()
            )
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        matching = {
            owner: signals
            for (target_path, owner), signals in targets.items()
            if target_path == resolved_path
        }
        if not matching:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner, signal_names in matching.items():
            class_node, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            handler_names = {
                node.name
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }

            class SignalScaffoldingTransformer(ast.NodeTransformer):
                def visit_Assign(self, node: ast.Assign) -> ast.AST | None:
                    nonlocal changed
                    if any(
                        isinstance(target, ast.Name)
                        and target.id in signal_names
                        for target in node.targets
                    ):
                        changed = True
                        return None
                    if (
                        isinstance(node.value, ast.Lambda)
                        and isinstance(node.value.body, ast.Call)
                        and any(
                            keyword.arg and keyword.arg.endswith("callback")
                            for keyword in node.value.body.keywords
                        )
                        and isinstance(
                            node.value.body.func,
                            (ast.Name, ast.Attribute),
                        )
                    ):
                        node.value = node.value.body.func
                        changed = True
                    if any(
                        isinstance(child, ast.Name)
                        and child.id in signal_names
                        for child in ast.walk(node.value)
                    ):
                        changed = True
                        return None
                    return self.generic_visit(node)

                def visit_Expr(self, node: ast.Expr) -> ast.AST | None:
                    nonlocal changed
                    if (
                        isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Attribute)
                        and node.value.func.attr == "connect"
                        and node.value.args
                        and isinstance(node.value.args[0], ast.Name)
                        and node.value.args[0].id in signal_names
                        and isinstance(node.value.func.value, ast.Attribute)
                    ):
                        signal_name = node.value.func.value.attr
                        handler_name = f"_handle_{signal_name}"
                        if handler_name in handler_names:
                            node.value.args[0] = ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr=handler_name,
                                ctx=ast.Load(),
                            )
                            changed = True
                            return node
                    if any(
                        isinstance(child, ast.Name)
                        and child.id in signal_names
                        for child in ast.walk(node)
                    ):
                        changed = True
                        return None
                    return self.generic_visit(node)

                def visit_If(self, node: ast.If) -> ast.AST | None:
                    nonlocal changed
                    node = self.generic_visit(node)
                    if node is None:
                        return None
                    node.body = [
                        statement for statement in node.body if statement is not None
                    ]
                    node.orelse = [
                        statement
                        for statement in node.orelse
                        if statement is not None
                    ]
                    if not node.body and not node.orelse:
                        changed = True
                        return None
                    return node

            SignalScaffoldingTransformer().visit(method_node)
            method_node.body = [
                statement for statement in method_node.body if statement is not None
            ] or [ast.Pass()]
            if changed:
                notes.append(
                    f"{Path(path).name}:{owner}: removed method-local Qt signal "
                    "scaffolding and retained worker-owned routing."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_qt_worker_progress_injection(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Inject a validator-proven progress callback into a worker operation call."""

    targets: set[tuple[str, str]] = set()
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): approved worker operation must inject "
        r"`progress_callback=self\.progress\.emit`"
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
        resolved_path = str(Path(path).resolve())
        owners = {
            owner
            for target_path, owner in targets
            if target_path == resolved_path
        }
        if not owners:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed_owners: list[str] = []
        for owner in owners:
            _, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            operation_calls = [
                node
                for node in ast.walk(method_node)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "self"
                and node.func.attr == "operation"
            ]
            if len(operation_calls) != 1:
                continue
            operation_call = operation_calls[0]
            callback_value = ast.Attribute(
                value=ast.Attribute(
                    value=ast.Name(id="self", ctx=ast.Load()),
                    attr="progress",
                    ctx=ast.Load(),
                ),
                attr="emit",
                ctx=ast.Load(),
            )
            existing_keyword = next(
                (
                    keyword
                    for keyword in operation_call.keywords
                    if keyword.arg == "progress_callback"
                ),
                None,
            )
            if existing_keyword is None:
                operation_call.keywords.append(
                    ast.keyword(
                        arg="progress_callback",
                        value=callback_value,
                    )
                )
            else:
                existing_keyword.value = callback_value
            changed_owners.append(owner)
        if changed_owners:
            updated[file_index] = (path, original, _render_repaired_source(tree))
            notes.extend(
                f"{Path(path).name}:{owner}: injected the approved worker "
                "progress callback into the bound operation."
                for owner in changed_owners
            )
    return updated, notes


def _repair_worker_constructor_progress_routing(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Move duplicate worker progress callbacks onto the worker signal."""

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        progress_injecting_workers: set[str] = set()
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            run_method = next(
                (
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "run"
                ),
                None,
            )
            if run_method is None:
                continue
            if any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "self"
                and call.func.attr == "operation"
                and any(
                    keyword.arg == "progress_callback"
                    and isinstance(keyword.value, ast.Attribute)
                    and keyword.value.attr == "emit"
                    and isinstance(keyword.value.value, ast.Attribute)
                    and keyword.value.value.attr == "progress"
                    and isinstance(keyword.value.value.value, ast.Name)
                    and keyword.value.value.value.id == "self"
                    for keyword in call.keywords
                )
                for call in ast.walk(run_method)
            ):
                progress_injecting_workers.add(class_node.name)
        if not progress_injecting_workers:
            continue
        file_changed = False
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            for method_node in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                statement_index = 0
                while statement_index < len(method_node.body):
                    statement = method_node.body[statement_index]
                    if not (
                        isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Attribute)
                        and isinstance(statement.targets[0].value, ast.Name)
                        and statement.targets[0].value.id == "self"
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id in progress_injecting_workers
                    ):
                        statement_index += 1
                        continue
                    callback_keyword = next(
                        (
                            keyword
                            for keyword in statement.value.keywords
                            if keyword.arg == "progress_callback"
                        ),
                        None,
                    )
                    if callback_keyword is None:
                        statement_index += 1
                        continue
                    worker_name = statement.targets[0].attr
                    callback_value = callback_keyword.value
                    statement.value.keywords = [
                        keyword
                        for keyword in statement.value.keywords
                        if keyword is not callback_keyword
                    ]
                    connect_call = ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Attribute(
                                    value=ast.Attribute(
                                        value=ast.Name(
                                            id="self",
                                            ctx=ast.Load(),
                                        ),
                                        attr=worker_name,
                                        ctx=ast.Load(),
                                    ),
                                    attr="progress",
                                    ctx=ast.Load(),
                                ),
                                attr="connect",
                                ctx=ast.Load(),
                            ),
                            args=[callback_value],
                            keywords=[],
                        )
                    )
                    method_node.body.insert(statement_index + 1, connect_call)
                    statement_index += 2
                    file_changed = True
                    notes.append(
                        f"{Path(path).name}:{class_node.name}.{method_node.name}: "
                        f"routed duplicate constructor progress callback through "
                        f"`self.{worker_name}.progress`."
                    )
        if file_changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_cross_thread_callback_routing(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Route a proven UI callback through a retained worker signal."""

    targets: dict[tuple[str, str], set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): worker operation passes "
        r"dialog-bound callback\(s\) directly across the thread boundary: "
        r"(?P<callbacks>.+?)\. Route worker progress through"
    )
    for error in errors:
        match = pattern.match(str(error))
        if not match:
            continue
        targets.setdefault(
            (
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
            ),
            set(),
        ).update(
            value.strip().removeprefix("self.")
            for value in match.group("callbacks").split(",")
            if value.strip()
        )
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        matching = {
            owner: callbacks
            for (target_path, owner), callbacks in targets.items()
            if target_path == resolved_path
        }
        if not matching:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner, callback_names in matching.items():
            _, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            operation_handlers: list[str] = []
            for assignment in [
                node for node in ast.walk(method_node) if isinstance(node, ast.Assign)
            ]:
                if not isinstance(assignment.value, ast.Lambda):
                    continue
                body = assignment.value.body
                if not isinstance(body, ast.Call):
                    continue
                callback_keywords = [
                    keyword
                    for keyword in body.keywords
                    if keyword.arg and keyword.arg.endswith("callback")
                ]
                if not callback_keywords:
                    continue
                for keyword in callback_keywords:
                    if (
                        isinstance(keyword.value, ast.Attribute)
                        and isinstance(keyword.value.value, ast.Name)
                        and keyword.value.value.id == "self"
                    ):
                        operation_handlers.append(keyword.value.attr)
                assignment.value = body.func
                changed = True

            worker_variables: dict[str, str] = {}
            for assignment in [
                node for node in ast.walk(method_node) if isinstance(node, ast.Assign)
            ]:
                if (
                    len(assignment.targets) != 1
                    or not isinstance(assignment.targets[0], ast.Name)
                    or not isinstance(assignment.value, ast.Call)
                ):
                    continue
                constructor_name = (
                    assignment.value.func.id
                    if isinstance(assignment.value.func, ast.Name)
                    else (
                        assignment.value.func.attr
                        if isinstance(assignment.value.func, ast.Attribute)
                        else ""
                    )
                )
                if constructor_name.casefold().endswith(
                    ("worker", "thread", "runnable")
                ):
                    worker_variables[assignment.targets[0].id] = constructor_name
            for worker_name, worker_class_name in worker_variables.items():
                class RetainWorker(ast.NodeTransformer):
                    def visit_Name(self, node: ast.Name) -> ast.AST:
                        if node.id != worker_name:
                            return node
                        return ast.copy_location(
                            ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr=worker_name,
                                ctx=node.ctx,
                            ),
                            node,
                        )

                RetainWorker().visit(method_node)
                helper_node = next(
                    (
                        node
                        for node in tree.body
                        if isinstance(node, ast.ClassDef)
                        and node.name == worker_class_name
                    ),
                    None,
                )
                signal_name = next(
                    (
                        target.id
                        for assignment in (
                            helper_node.body if helper_node is not None else []
                        )
                        if isinstance(assignment, ast.Assign)
                        and isinstance(assignment.value, ast.Call)
                        and any(
                            isinstance(target, ast.Name)
                            for target in assignment.targets
                        )
                        and len(assignment.value.args) == 3
                        for target in assignment.targets
                        if isinstance(target, ast.Name)
                    ),
                    "progress",
                )
                handler_name = next(
                    (
                        name
                        for name in operation_handlers
                        if name in callback_names
                    ),
                    next(iter(callback_names), ""),
                )
                has_progress_connection = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "connect"
                    and isinstance(call.func.value, ast.Attribute)
                    and call.func.value.attr == signal_name
                    for call in ast.walk(method_node)
                )
                if handler_name and not has_progress_connection:
                    connect_statement = ast.parse(
                        f"self.{worker_name}.{signal_name}.connect("
                        f"self.{handler_name})"
                    ).body[0]
                    start_index = next(
                        (
                            index
                            for index, statement in enumerate(method_node.body)
                            if any(
                                isinstance(call, ast.Call)
                                and isinstance(call.func, ast.Attribute)
                                and call.func.attr == "start"
                                for call in ast.walk(statement)
                            )
                        ),
                        len(method_node.body),
                    )
                    method_node.body.insert(start_index, connect_statement)
                changed = True
            if changed:
                notes.append(
                    f"{Path(path).name}:{owner}: replaced dialog-bound worker "
                    "callbacks with a retained bound operation and worker signal."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_unretained_worker_dispatch(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Retain a locally started worker and align its nested operation arguments."""

    targets: dict[tuple[str, str], str] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): started background worker is held only "
        r"by a local variable.+?: (?P<worker>[A-Za-z_][A-Za-z0-9_]*)\."
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets[(
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
            )] = match.group("worker")
    if not targets:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        matching = {
            owner: worker
            for (target_path, owner), worker in targets.items()
            if target_path == str(Path(path).resolve())
        }
        if not matching:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for owner, worker_name in matching.items():
            _, method_node = _find_repair_method(tree, owner)
            if method_node is None:
                continue
            nested_operations = {
                node.name: node
                for node in method_node.body
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }
            constructor_assignment = next(
                (
                    assignment
                    for assignment in ast.walk(method_node)
                    if isinstance(assignment, ast.Assign)
                    and any(
                        isinstance(target, ast.Name)
                        and target.id == worker_name
                        for target in assignment.targets
                    )
                    and isinstance(assignment.value, ast.Call)
                ),
                None,
            )
            if constructor_assignment is None:
                continue
            constructor_call = constructor_assignment.value
            if (
                constructor_call.args
                and isinstance(constructor_call.args[0], ast.Name)
                and constructor_call.args[0].id in nested_operations
            ):
                operation_node = nested_operations[
                    constructor_call.args[0].id
                ]
                operation_parameter_count = sum(
                    1
                    for argument in [
                        *operation_node.args.posonlyargs,
                        *operation_node.args.args,
                        *operation_node.args.kwonlyargs,
                    ]
                    if argument.arg != "self"
                    and not argument.arg.endswith("progress_callback")
                )
                constructor_call.args = constructor_call.args[
                    : 1 + operation_parameter_count
                ]

            class RetainWorker(ast.NodeTransformer):
                def visit_Name(self, node: ast.Name) -> ast.AST:
                    if node.id != worker_name:
                        return node
                    return ast.copy_location(
                        ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=worker_name,
                            ctx=node.ctx,
                        ),
                        node,
                    )

            RetainWorker().visit(method_node)
            changed = True
            notes.append(
                f"{Path(path).name}:{owner}: retained worker "
                f"`self.{worker_name}` and aligned its operation arguments."
            )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_nested_worker_operation_protocol(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Align a nested worker operation with injected progress callback routing."""

    targets: set[tuple[str, str]] = set()
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): nested worker operation "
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
            nested_operations = {
                node.name: node
                for node in method_node.body
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                )
            }
            operation_names = {
                call.args[0].id
                for call in ast.walk(method_node)
                if isinstance(call, ast.Call)
                and call.args
                and isinstance(call.args[0], ast.Name)
                and call.args[0].id in nested_operations
                and (
                    (
                        isinstance(call.func, ast.Name)
                        and call.func.id.casefold().endswith(
                            ("worker", "thread", "runnable")
                        )
                    )
                    or (
                        isinstance(call.func, ast.Attribute)
                        and call.func.attr.casefold().endswith(
                            ("worker", "thread", "runnable")
                        )
                    )
                )
            }
            for operation_name in operation_names:
                operation = nested_operations[operation_name]
                argument_names = {
                    argument.arg
                    for argument in [
                        *operation.args.posonlyargs,
                        *operation.args.args,
                        *operation.args.kwonlyargs,
                    ]
                }
                if "progress_callback" not in argument_names:
                    operation.args.args.append(
                        ast.arg(arg="progress_callback")
                    )
                    changed = True
                for call in ast.walk(operation):
                    if not isinstance(call, ast.Call):
                        continue
                    for keyword in call.keywords:
                        if (
                            keyword.arg
                            and keyword.arg.endswith("progress_callback")
                            and isinstance(keyword.value, ast.Attribute)
                            and isinstance(keyword.value.value, ast.Name)
                            and keyword.value.value.id == "self"
                        ):
                            keyword.value = ast.Name(
                                id="progress_callback",
                                ctx=ast.Load(),
                            )
                            changed = True
            if changed:
                notes.append(
                    f"{Path(path).name}:{owner}: aligned nested worker "
                    "operation with injected progress callback routing."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes


def _repair_entry_point_owner_reference(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    request_prompt: str = "",
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair an undefined entry-point owner from an unambiguous local owner."""

    targets: dict[str, set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):_run_as_script: callable roots are neither "
        r"imported nor defined in scope: (?P<names>.+)$"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault(
                str(Path(match.group("path")).resolve()),
                set(),
            ).update(
                value.strip()
                for value in match.group("names").split(",")
                if value.strip()
            )
    json_output_requested = bool(
        re.search(r"\bjson\.dumps\s*\(", request_prompt, re.IGNORECASE)
        and re.search(r"\b_run_as_script\s*\(", request_prompt)
    )
    if not targets and not json_output_requested:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        undefined_names = targets.get(str(Path(path).resolve()), set())
        if not undefined_names and not json_output_requested:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        entry_point = next(
            (
                node for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "_run_as_script"
            ),
            None,
        )
        owner_candidates = [
            node.name
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and not node.name.startswith("_")
            and (
                node.name.endswith(("Dialog", "Window", "Widget"))
                or any(
                    isinstance(base, ast.Name)
                    and base.id.endswith(("Dialog", "Window", "Widget"))
                    for base in node.bases
                )
            )
        ]
        if entry_point is None:
            continue
        public_zero_argument_functions = [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not node.name.startswith("_")
            and not node.args.posonlyargs
            and not node.args.args
            and not node.args.kwonlyargs
            and node.args.vararg is None
            and node.args.kwarg is None
        ]
        if json_output_requested and len(public_zero_argument_functions) == 1:
            operation_name = public_zero_argument_functions[0].name
            prefix_match = re.search(
                r"\b(?:print|prints|printing)\b[^\n]{0,120}?"
                r"(?P<prefix>[A-Z][A-Z0-9_]*=)",
                request_prompt,
                re.IGNORECASE,
            )
            prefix = prefix_match.group("prefix") if prefix_match else ""
            has_json_import = any(
                (
                    isinstance(node, ast.Import)
                    and any(alias.name == "json" for alias in node.names)
                )
                or (
                    isinstance(node, ast.ImportFrom)
                    and node.module == "json"
                )
                for node in tree.body
            )
            if not has_json_import:
                insert_at = 1 if (
                    tree.body
                    and isinstance(tree.body[0], ast.Expr)
                    and isinstance(tree.body[0].value, ast.Constant)
                    and isinstance(tree.body[0].value.value, str)
                ) else 0
                while (
                    insert_at < len(tree.body)
                    and isinstance(tree.body[insert_at], ast.ImportFrom)
                    and tree.body[insert_at].module == "__future__"
                ):
                    insert_at += 1
                tree.body.insert(insert_at, ast.Import(names=[ast.alias(name="json")]))
            entry_point.body = [
                ast.Expr(
                    value=ast.Call(
                        func=ast.Name(id="print", ctx=ast.Load()),
                        args=[
                            ast.BinOp(
                                left=ast.Constant(value=prefix),
                                op=ast.Add(),
                                right=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(id="json", ctx=ast.Load()),
                                        attr="dumps",
                                        ctx=ast.Load(),
                                    ),
                                    args=[
                                        ast.Call(
                                            func=ast.Name(id=operation_name, ctx=ast.Load()),
                                            args=[],
                                            keywords=[],
                                        )
                                    ],
                                    keywords=[
                                        ast.keyword(
                                            arg="sort_keys",
                                            value=ast.Constant(value=True),
                                        )
                                    ],
                                ),
                            )
                        ],
                        keywords=[],
                    )
                )
            ]
            repair_note = (
                f"{Path(path).name}:_run_as_script: routed the entry point "
                f"through `{operation_name}` and the requested JSON output."
            )
        elif len(owner_candidates) == 1:
            replacement_name = owner_candidates[0]

            class ReplaceUndefinedOwner(ast.NodeTransformer):
                def visit_Name(self, node: ast.Name) -> ast.AST:
                    if node.id not in undefined_names:
                        return node
                    return ast.copy_location(
                        ast.Name(id=replacement_name, ctx=node.ctx),
                        node,
                    )

            ReplaceUndefinedOwner().visit(entry_point)
            repair_note = (
                f"{Path(path).name}:_run_as_script: replaced undefined "
                f"constructor with `{replacement_name}`."
            )
        else:
            if len(public_zero_argument_functions) != 1 or not json_output_requested:
                continue
            operation_name = public_zero_argument_functions[0].name
            prefix_match = re.search(
                r"\b(?:print|prints|printing)\b[^\n]{0,120}?"
                r"(?P<prefix>[A-Z][A-Z0-9_]*=)",
                request_prompt,
                re.IGNORECASE,
            )
            prefix = prefix_match.group("prefix") if prefix_match else ""
            has_json_import = any(
                (
                    isinstance(node, ast.Import)
                    and any(alias.name == "json" for alias in node.names)
                )
                or (
                    isinstance(node, ast.ImportFrom)
                    and node.module == "json"
                )
                for node in tree.body
            )
            if not has_json_import:
                insert_at = 1 if (
                    tree.body
                    and isinstance(tree.body[0], ast.Expr)
                    and isinstance(tree.body[0].value, ast.Constant)
                    and isinstance(tree.body[0].value.value, str)
                ) else 0
                while (
                    insert_at < len(tree.body)
                    and isinstance(tree.body[insert_at], ast.ImportFrom)
                    and tree.body[insert_at].module == "__future__"
                ):
                    insert_at += 1
                tree.body.insert(insert_at, ast.Import(names=[ast.alias(name="json")]))
            entry_point.body = [
                ast.Expr(
                    value=ast.Call(
                        func=ast.Name(id="print", ctx=ast.Load()),
                        args=[
                            ast.BinOp(
                                left=ast.Constant(value=prefix),
                                op=ast.Add(),
                                right=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(id="json", ctx=ast.Load()),
                                        attr="dumps",
                                        ctx=ast.Load(),
                                    ),
                                    args=[
                                        ast.Call(
                                            func=ast.Name(
                                                id=operation_name,
                                                ctx=ast.Load(),
                                            ),
                                            args=[],
                                            keywords=[],
                                        )
                                    ],
                                    keywords=[
                                        ast.keyword(
                                            arg="sort_keys",
                                            value=ast.Constant(value=True),
                                        )
                                    ],
                                ),
                            )
                        ],
                        keywords=[],
                    )
                )
            ]
            repair_note = (
                f"{Path(path).name}:_run_as_script: routed the entry point "
                f"through `{operation_name}` and the requested JSON output."
            )
        updated[file_index] = (path, original, _render_repaired_source(tree))
        notes.append(repair_note)
    return updated, notes


def _repair_qt_result_consumer_contract(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Apply one checkbox filter while presenting real worker result records."""

    targets: dict[tuple[str, str, str], str] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):(?P<class>[A-Za-z_][A-Za-z0-9_]*)\."
        r"(?P<method>[A-Za-z_][A-Za-z0-9_]*): approved result filter "
        r"`(?P<checkbox>[A-Za-z_][A-Za-z0-9_]*)` must be read and applied "
        r"inside the result consumer\."
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets[
                (
                    str(Path(match.group("path")).resolve()),
                    match.group("class"),
                    match.group("method"),
                )
            ] = match.group("checkbox")
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        matching = {
            (class_name, method_name): checkbox
            for (target_path, class_name, method_name), checkbox in targets.items()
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
            constructor = next(
                (
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "__init__"
                ),
                None,
            )
            if constructor is None:
                continue
            widget_types: dict[str, str] = {}
            for assignment in [
                node
                for node in ast.walk(constructor)
                if isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Attribute)
                and isinstance(node.targets[0].value, ast.Name)
                and node.targets[0].value.id == "self"
                and isinstance(node.value, ast.Call)
            ]:
                if isinstance(assignment.value.func, ast.Name):
                    widget_types[assignment.targets[0].attr] = (
                        assignment.value.func.id
                    )
                elif isinstance(assignment.value.func, ast.Attribute):
                    widget_types[assignment.targets[0].attr] = (
                        assignment.value.func.attr
                    )
            list_widgets = [
                name
                for name, widget_type in widget_types.items()
                if widget_type == "QListWidget"
            ]
            status_widgets = [
                name
                for name, widget_type in widget_types.items()
                if widget_type == "QLabel"
            ]
            if len(list_widgets) != 1:
                continue
            for method in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                checkbox_name = matching.get((class_node.name, method.name))
                if (
                    not checkbox_name
                    or widget_types.get(checkbox_name) != "QCheckBox"
                ):
                    continue
                positional = [
                    *method.args.posonlyargs,
                    *method.args.args,
                ]
                if len(positional) < 2:
                    continue
                result_name = positional[1].arg
                state_name = re.sub(
                    r"_checkbox$",
                    "",
                    re.sub(r"^include_", "", checkbox_name),
                )
                include_local = f"include_{state_name}"
                record_local = "record"
                label_local = "display_value"
                retained_docstring: list[ast.stmt] = []
                if (
                    method.body
                    and isinstance(method.body[0], ast.Expr)
                    and isinstance(method.body[0].value, ast.Constant)
                    and isinstance(method.body[0].value.value, str)
                ):
                    retained_docstring.append(method.body[0])
                statements: list[ast.stmt] = [
                    *retained_docstring,
                    ast.Assign(
                        targets=[
                            ast.Name(id=include_local, ctx=ast.Store())
                        ],
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Attribute(
                                    value=ast.Name(id="self", ctx=ast.Load()),
                                    attr=checkbox_name,
                                    ctx=ast.Load(),
                                ),
                                attr="isChecked",
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        ),
                    ),
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Attribute(
                                    value=ast.Name(id="self", ctx=ast.Load()),
                                    attr=list_widgets[0],
                                    ctx=ast.Load(),
                                ),
                                attr="clear",
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        )
                    ),
                    ast.For(
                        target=ast.Name(id=record_local, ctx=ast.Store()),
                        iter=ast.Name(id=result_name, ctx=ast.Load()),
                        body=[
                            ast.If(
                                test=ast.BoolOp(
                                    op=ast.And(),
                                    values=[
                                        ast.UnaryOp(
                                            op=ast.Not(),
                                            operand=ast.Name(
                                                id=include_local,
                                                ctx=ast.Load(),
                                            ),
                                        ),
                                        ast.Call(
                                            func=ast.Attribute(
                                                value=ast.Name(
                                                    id=record_local,
                                                    ctx=ast.Load(),
                                                ),
                                                attr="get",
                                                ctx=ast.Load(),
                                            ),
                                            args=[
                                                ast.Constant(value=state_name),
                                                ast.Constant(value=False),
                                            ],
                                            keywords=[],
                                        ),
                                    ],
                                ),
                                body=[ast.Continue()],
                                orelse=[],
                            ),
                            ast.Assign(
                                targets=[
                                    ast.Name(id=label_local, ctx=ast.Store())
                                ],
                                value=ast.BoolOp(
                                    op=ast.Or(),
                                    values=[
                                        ast.Call(
                                            func=ast.Attribute(
                                                value=ast.Name(
                                                    id=record_local,
                                                    ctx=ast.Load(),
                                                ),
                                                attr="get",
                                                ctx=ast.Load(),
                                            ),
                                            args=[ast.Constant(value="path")],
                                            keywords=[],
                                        ),
                                        ast.Call(
                                            func=ast.Attribute(
                                                value=ast.Name(
                                                    id=record_local,
                                                    ctx=ast.Load(),
                                                ),
                                                attr="get",
                                                ctx=ast.Load(),
                                            ),
                                            args=[ast.Constant(value="node")],
                                            keywords=[],
                                        ),
                                        ast.Call(
                                            func=ast.Name(
                                                id="str",
                                                ctx=ast.Load(),
                                            ),
                                            args=[
                                                ast.Name(
                                                    id=record_local,
                                                    ctx=ast.Load(),
                                                )
                                            ],
                                            keywords=[],
                                        ),
                                    ],
                                ),
                            ),
                            ast.Expr(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Attribute(
                                            value=ast.Name(
                                                id="self",
                                                ctx=ast.Load(),
                                            ),
                                            attr=list_widgets[0],
                                            ctx=ast.Load(),
                                        ),
                                        attr="addItem",
                                        ctx=ast.Load(),
                                    ),
                                    args=[
                                        ast.Call(
                                            func=ast.Name(
                                                id="str",
                                                ctx=ast.Load(),
                                            ),
                                            args=[
                                                ast.Name(
                                                    id=label_local,
                                                    ctx=ast.Load(),
                                                )
                                            ],
                                            keywords=[],
                                        )
                                    ],
                                    keywords=[],
                                )
                            ),
                        ],
                        orelse=[],
                    ),
                    ast.If(
                        test=ast.Compare(
                            left=ast.Call(
                                func=ast.Name(id="getattr", ctx=ast.Load()),
                                args=[
                                    ast.Name(id="self", ctx=ast.Load()),
                                    ast.Constant(value="worker"),
                                    ast.Constant(value=None),
                                ],
                                keywords=[],
                            ),
                            ops=[ast.IsNot()],
                            comparators=[ast.Constant(value=None)],
                        ),
                        body=[
                            ast.Expr(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Attribute(
                                            value=ast.Name(
                                                id="self",
                                                ctx=ast.Load(),
                                            ),
                                            attr="worker",
                                            ctx=ast.Load(),
                                        ),
                                        attr="deleteLater",
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                )
                            ),
                            ast.Assign(
                                targets=[
                                    ast.Attribute(
                                        value=ast.Name(
                                            id="self",
                                            ctx=ast.Load(),
                                        ),
                                        attr="worker",
                                        ctx=ast.Store(),
                                    )
                                ],
                                value=ast.Constant(value=None),
                            ),
                        ],
                        orelse=[],
                    ),
                ]
                if len(status_widgets) == 1:
                    statements.append(
                        ast.Expr(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=ast.Attribute(
                                        value=ast.Name(
                                            id="self",
                                            ctx=ast.Load(),
                                        ),
                                        attr=status_widgets[0],
                                        ctx=ast.Load(),
                                    ),
                                    attr="setText",
                                    ctx=ast.Load(),
                                ),
                                args=[ast.Constant(value="Audit complete")],
                                keywords=[],
                            )
                        )
                    )
                method.body = statements
                changed = True
                notes.append(
                    f"{Path(path).name}:{class_node.name}.{method.name}: "
                    f"applied `{checkbox_name}` while presenting real records "
                    f"in `{list_widgets[0]}`."
                )
        if changed:
            updated[file_index] = (path, original, _render_repaired_source(tree))
    return updated, notes
