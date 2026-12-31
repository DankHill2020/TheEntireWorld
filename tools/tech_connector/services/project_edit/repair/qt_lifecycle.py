"""Repair Qt lifecycle in generated code."""
from __future__ import annotations

import ast
import copy
import re
from pathlib import Path


def _repair_initial_progress_boundary(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Repair deterministic integer progress lifecycle boundaries."""

    targets: dict[tuple[str, str], set[str]] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): "
        r"(?P<reason>all progress updates occur after |requested progress "
        r"updates require at least two observable callback invocations)"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets.setdefault((
                str(Path(match.group("path")).resolve()),
                match.group("owner"),
            ), set()).add(match.group("reason").strip())
    if not targets:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        owners = {
            owner: reasons
            for (target_path, owner), reasons in targets.items()
            if target_path == str(Path(path).resolve())
        }
        if not owners:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for owner, reasons in owners.items():
            class_name, _, method_name = owner.partition(".")
            class_node = next(
                (
                    node for node in tree.body
                    if isinstance(node, ast.ClassDef)
                    and node.name == class_name
                ),
                None,
            )
            method_node = next(
                (
                    node for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == method_name
                ),
                None,
            ) if class_node is not None else None
            if method_node is None:
                continue
            callback_name = next(
                (
                    argument.arg
                    for argument in [
                        *method_node.args.posonlyargs,
                        *method_node.args.args,
                        *method_node.args.kwonlyargs,
                    ]
                    if argument.arg.endswith("progress_callback")
                ),
                "",
            )
            if not callback_name:
                continue
            insertion_index = 1 if (
                method_node.body
                and isinstance(method_node.body[0], ast.Expr)
                and isinstance(method_node.body[0].value, ast.Constant)
                and isinstance(method_node.body[0].value.value, str)
            ) else 0
            total_assignment_index = next(
                (
                    index
                    for index, statement in enumerate(method_node.body)
                    if isinstance(statement, (ast.Assign, ast.AnnAssign))
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Name)
                    and statement.value.func.id == "len"
                    and any(
                        isinstance(target, ast.Name)
                        and target.id.casefold()
                        in {
                            "count",
                            "item_count",
                            "total",
                            "total_count",
                            "total_items",
                            "total_steps",
                        }
                        for target in (
                            statement.targets
                            if isinstance(statement, ast.Assign)
                            else [statement.target]
                        )
                    )
                ),
                None,
            )
            if total_assignment_index is None:
                continue
            total_statement = method_node.body[total_assignment_index]
            total_name = next(
                target.id
                for target in (
                    total_statement.targets
                    if isinstance(total_statement, ast.Assign)
                    else [total_statement.target]
                )
                if isinstance(target, ast.Name)
            )
            initial_progress = ast.parse(
                f"if {callback_name}:\n"
                f"    {callback_name}(0, 0, 'Starting operation')"
            ).body[0]
            method_node.body.insert(insertion_index, initial_progress)
            needs_full_lifecycle = any(
                reason.startswith("requested progress updates require")
                for reason in reasons
            )
            if needs_full_lifecycle:
                completion_progress = ast.parse(
                    f"if {callback_name}:\n"
                    f"    {callback_name}({total_name}, {total_name}, "
                    "'Operation complete')"
                ).body[0]
                return_indexes = [
                    statement_index
                    for statement_index, statement in enumerate(method_node.body)
                    if isinstance(statement, ast.Return)
                ]
                if return_indexes:
                    for return_index in reversed(return_indexes):
                        method_node.body.insert(
                            return_index,
                            copy.deepcopy(completion_progress),
                        )
                else:
                    method_node.body.append(completion_progress)
            changed = True
            notes.append(
                f"{Path(path).name}:{owner}: added an integer progress event "
                + (
                    "at the normal start and completion boundaries."
                    if needs_full_lifecycle
                    else "before the approved blocking operation."
                )
            )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, notes


def _repair_worker_terminal_release(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Release an owner-retained worker in an exact terminal handler."""

    targets: dict[tuple[str, str], str] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<owner>[A-Za-z_][A-Za-z0-9_]*\."
        r"[A-Za-z_][A-Za-z0-9_]*): terminal handler must release "
        r"retained worker `self\.(?P<worker>[A-Za-z_][A-Za-z0-9_]*)`"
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
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for owner, worker_name in matching.items():
            class_name, _, method_name = owner.partition(".")
            class_node = next(
                (
                    node for node in tree.body
                    if isinstance(node, ast.ClassDef)
                    and node.name == class_name
                ),
                None,
            )
            method_node = next(
                (
                    node for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == method_name
                ),
                None,
            ) if class_node is not None else None
            if method_node is None:
                continue
            retained_body = [
                statement
                for statement in method_node.body
                if not (
                    isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and isinstance(statement.value.func.value, ast.Name)
                    and statement.value.func.value.id == "self"
                    and any(
                        token in statement.value.func.attr.casefold()
                        for token in ("cleanup", "clean_up", "release", "dispose")
                    )
                )
                and not any(
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and node.attr == worker_name
                    for node in ast.walk(statement)
                )
            ]
            method_node.body = [
                *retained_body,
                *ast.parse(
                    f"worker_to_release = self.{worker_name}\n"
                    f"self.{worker_name} = None\n"
                    "if worker_to_release is not None:\n"
                    "    worker_to_release.deleteLater()"
                ).body,
            ]
            changed = True
            notes.append(
                f"{Path(path).name}:{owner}: released retained worker "
                f"`self.{worker_name}` through one capture-clear-dispose sequence."
            )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, notes


def _repair_unreachable_qt_handler_routing(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Connect an exact approved UI handler to its owned worker signal."""

    targets: dict[tuple[str, str], str] = {}
    pattern = re.compile(
        r"^(?P<path>.+?\.py):"
        r"(?P<class>[A-Za-z_][A-Za-z0-9_]*)\."
        r"(?P<method>_[A-Za-z_][A-Za-z0-9_]*): "
        r"requirement-owning UI handler is unreachable"
    )
    for error in errors:
        match = pattern.match(str(error))
        if match:
            targets[(
                str(Path(match.group("path")).resolve()),
                match.group("class"),
            )] = match.group("method")
            continue
        dead_helpers = re.match(
            r"^(?P<path>.+?\.py):"
            r"(?P<class>[A-Za-z_][A-Za-z0-9_]*): "
            r"private helper callable\(s\) are never referenced by production "
            r"behavior and introduce dead code: "
            r"(?P<methods>_[A-Za-z_][A-Za-z0-9_]*"
            r"(?:,\s*_[A-Za-z_][A-Za-z0-9_]*)*)\.",
            str(error),
        )
        if dead_helpers:
            method_names = [
                value.strip()
                for value in dead_helpers.group("methods").split(",")
                if value.strip()
            ]
            signal_handlers = [
                method_name
                for method_name in method_names
                if any(
                    role in method_name.casefold()
                    for role in ("progress", "error", "result", "complete")
                )
            ]
            if signal_handlers:
                targets[(
                    str(Path(dead_helpers.group("path")).resolve()),
                    dead_helpers.group("class"),
                )] = signal_handlers[0]
    if not targets:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        resolved_path = str(Path(path).resolve())
        class_targets = {
            class_name: method_name
            for (target_path, class_name), method_name in targets.items()
            if target_path == resolved_path
        }
        if not class_targets:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        file_changed = False
        for class_node in [
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name in class_targets
        ]:
            handler_name = class_targets[class_node.name]
            signal_name = (
                "progress"
                if "progress" in handler_name
                else "error"
                if "error" in handler_name
                else "result"
                if any(
                    token in handler_name
                    for token in ("result", "complete", "update")
                )
                else ""
            )
            if not signal_name:
                continue
            methods = [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            if not any(method.name == handler_name for method in methods):
                continue
            repaired = False
            for method in methods:
                for call in [
                    node
                    for node in ast.walk(method)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "connect"
                    and node.args
                    and isinstance(node.func.value, ast.Attribute)
                    and node.func.value.attr == signal_name
                    and isinstance(node.func.value.value, ast.Attribute)
                    and isinstance(node.func.value.value.value, ast.Name)
                    and node.func.value.value.value.id == "self"
                ]:
                    desired_handler = ast.Attribute(
                        value=ast.Name(id="self", ctx=ast.Load()),
                        attr=handler_name,
                        ctx=ast.Load(),
                    )
                    if ast.dump(
                        call.args[0],
                        include_attributes=False,
                    ) != ast.dump(
                        desired_handler,
                        include_attributes=False,
                    ):
                        call.args[0] = desired_handler
                        repaired = True
                    break
                if repaired:
                    break
            if repaired:
                file_changed = True
                notes.append(
                    f"{Path(path).name}:{class_node.name}.{handler_name}: "
                    f"connected exact approved handler to retained worker "
                    f"`{signal_name}` signal."
                )
        if file_changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, notes


def _repair_qt_worker_lifecycle_ownership(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Centralize button-triggered worker lifecycle wiring in one start method."""

    updated = list(generated_files)
    notes: list[str] = []

    def worker_assignment(
        statement: ast.stmt,
        worker_classes: set[str],
    ) -> tuple[str, ast.Call] | None:
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Attribute)
            and isinstance(statement.targets[0].value, ast.Name)
            and statement.targets[0].value.id == "self"
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Name)
            and statement.value.func.id in worker_classes
        ):
            return None
        return statement.targets[0].attr, statement.value

    def signal_connection(
        statement: ast.stmt,
        worker_name: str,
    ) -> tuple[str, ast.AST] | None:
        if not (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and statement.value.func.attr == "connect"
            and statement.value.args
            and isinstance(statement.value.func.value, ast.Attribute)
            and isinstance(statement.value.func.value.value, ast.Attribute)
            and isinstance(
                statement.value.func.value.value.value,
                ast.Name,
            )
            and statement.value.func.value.value.value.id == "self"
            and statement.value.func.value.value.attr == worker_name
        ):
            return None
        return (
            statement.value.func.value.attr,
            statement.value.args[0],
        )

    def direct_self_call(statement: ast.stmt) -> str:
        if not (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and isinstance(statement.value.func.value, ast.Name)
            and statement.value.func.value.id == "self"
        ):
            return ""
        return statement.value.func.attr

    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        worker_signals: dict[str, list[str]] = {}
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            if not any(
                isinstance(base, ast.Name)
                and base.id in {"QThread", "QRunnable"}
                for base in class_node.bases
            ):
                continue
            worker_signals[class_node.name] = [
                target.id
                for statement in class_node.body
                if isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
                for target in statement.targets
                if isinstance(statement.value, ast.Call)
                and (
                    (
                        isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id == "Signal"
                    )
                    or (
                        isinstance(statement.value.func, ast.Attribute)
                        and statement.value.func.attr == "Signal"
                    )
                )
            ]
        if not worker_signals:
            continue
        worker_classes = set(worker_signals)
        file_changed = False
        for class_node in [
            node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and node.name not in worker_classes
        ]:
            class_before = ast.dump(
                class_node,
                include_attributes=False,
            )
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            constructor = methods.get("__init__")
            if constructor is None:
                continue
            assignments: list[
                tuple[ast.FunctionDef | ast.AsyncFunctionDef, str, ast.Call]
            ] = []
            for method in methods.values():
                for statement in method.body:
                    assignment = worker_assignment(statement, worker_classes)
                    if assignment:
                        assignments.append((
                            method,
                            assignment[0],
                            assignment[1],
                        ))
            if not assignments:
                continue
            start_candidates = [
                item
                for item in assignments
                if item[0].name != "__init__"
                and (
                    "start" in item[0].name
                    or "run" in item[0].name
                    or "worker" in item[0].name
                    or "background" in item[0].name
                )
            ]
            if not start_candidates:
                start_candidates = [
                    item for item in assignments if item[0].name != "__init__"
                ]
            if not start_candidates:
                continue
            start_method, worker_name, constructor_call = start_candidates[0]
            worker_aliases = {
                assigned_worker
                for _method, assigned_worker, _constructor in assignments
                if assigned_worker.lstrip("_") == worker_name.lstrip("_")
            }
            worker_aliases.add(worker_name)
            for reference in ast.walk(class_node):
                if (
                    isinstance(reference, ast.Attribute)
                    and isinstance(reference.value, ast.Name)
                    and reference.value.id == "self"
                    and reference.attr in worker_aliases
                ):
                    reference.attr = worker_name
            signal_handlers: dict[str, ast.AST] = {}
            for method in methods.values():
                for statement in method.body:
                    connection = signal_connection(statement, worker_name)
                    if connection:
                        signal_handlers.setdefault(
                            connection[0],
                            connection[1],
                        )
            signal_handlers = {
                signal_name: handler
                for signal_name, handler in signal_handlers.items()
                if not (
                    isinstance(handler, ast.Attribute)
                    and isinstance(handler.value, ast.Name)
                    and handler.value.id == "self"
                    and handler.attr not in methods
                )
            }
            if (
                "progress" not in signal_handlers
                and "progress" in worker_signals.get(
                    constructor_call.func.id
                    if isinstance(constructor_call.func, ast.Name)
                    else "",
                    [],
                )
            ):
                progress_handler = next(
                    (
                        method
                        for method in methods.values()
                        if "progress" in method.name.casefold()
                        and method is not start_method
                        and len(
                            [
                                *method.args.posonlyargs,
                                *method.args.args,
                                *method.args.kwonlyargs,
                            ]
                        )
                        >= 4
                        and any(
                            isinstance(reference, ast.Attribute)
                            and isinstance(reference.value, ast.Name)
                            and reference.value.id == "self"
                            and (
                                "progress" in reference.attr.casefold()
                                or "status" in reference.attr.casefold()
                            )
                            for reference in ast.walk(method)
                        )
                    ),
                    None,
                )
                if progress_handler is not None:
                    signal_handlers["progress"] = ast.Attribute(
                        value=ast.Name(id="self", ctx=ast.Load()),
                        attr=progress_handler.name,
                        ctx=ast.Load(),
                    )
            signal_names = worker_signals.get(
                constructor_call.func.id
                if isinstance(constructor_call.func, ast.Name)
                else "",
                [],
            )
            constructor_call = copy.deepcopy(constructor_call)
            constructor_call.keywords = [
                keyword
                for keyword in constructor_call.keywords
                if keyword.arg != "progress_callback"
            ]
            retained_start_body: list[ast.stmt] = []
            if (
                start_method.body
                and isinstance(start_method.body[0], ast.Expr)
                and isinstance(start_method.body[0].value, ast.Constant)
                and isinstance(start_method.body[0].value.value, str)
            ):
                retained_start_body.append(start_method.body[0])
            original_assignment_index = next(
                (
                    index
                    for index, statement in enumerate(start_method.body)
                    if (
                        (assignment := worker_assignment(
                            statement,
                            worker_classes,
                        ))
                        and assignment[0] == worker_name
                    )
                ),
                len(start_method.body),
            )
            constructor_dependency_names = {
                node.id
                for node in ast.walk(constructor_call)
                if isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id not in worker_classes
            }
            for statement in start_method.body[:original_assignment_index]:
                if statement in retained_start_body:
                    continue
                bound_names = {
                    target.id
                    for node in ast.walk(statement)
                    if isinstance(node, (ast.Assign, ast.AnnAssign))
                    for target in (
                        node.targets
                        if isinstance(node, ast.Assign)
                        else [node.target]
                    )
                    if isinstance(target, ast.Name)
                }
                if bound_names & constructor_dependency_names:
                    retained_start_body.append(copy.deepcopy(statement))
                    continue
                if not isinstance(statement, ast.If):
                    continue
                references_retained_worker = any(
                    isinstance(reference, ast.Attribute)
                    and isinstance(reference.value, ast.Name)
                    and reference.value.id == "self"
                    and reference.attr == worker_name
                    for reference in ast.walk(statement.test)
                )
                exits_before_replacement = any(
                    isinstance(child, (ast.Return, ast.Raise))
                    for child in ast.walk(statement)
                )
                if references_retained_worker and exits_before_replacement:
                    retained_start_body.append(copy.deepcopy(statement))
            def is_retained_worker_guard(statement: ast.stmt) -> bool:
                return (
                    isinstance(statement, ast.If)
                    and any(
                        isinstance(reference, ast.Attribute)
                        and isinstance(reference.value, ast.Name)
                        and reference.value.id == "self"
                        and reference.attr == worker_name
                        for reference in ast.walk(statement.test)
                    )
                    and any(
                        isinstance(child, (ast.Return, ast.Raise))
                        for child in ast.walk(statement)
                    )
                )

            has_retained_worker_guard = any(
                is_retained_worker_guard(statement)
                for statement in retained_start_body
            )
            if has_retained_worker_guard:
                retained_start_body = [
                    statement
                    for statement in retained_start_body
                    if not is_retained_worker_guard(statement)
                ]
            retained_start_body.append(
                ast.If(
                    test=ast.Compare(
                        left=ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=worker_name,
                            ctx=ast.Load(),
                        ),
                        ops=[ast.IsNot()],
                        comparators=[ast.Constant(value=None)],
                    ),
                    body=[ast.Return(value=None)],
                    orelse=[],
                )
            )
            retained_start_body.append(
                ast.Assign(
                    targets=[
                        ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=worker_name,
                            ctx=ast.Store(),
                        )
                    ],
                    value=constructor_call,
                )
            )
            routed_signal_names = list(dict.fromkeys([
                *signal_names,
                *signal_handlers,
            ]))
            for signal_name in routed_signal_names:
                handler = signal_handlers.get(signal_name)
                if handler is None:
                    continue
                retained_start_body.append(
                    ast.Expr(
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
                                    attr=signal_name,
                                    ctx=ast.Load(),
                                ),
                                attr="connect",
                                ctx=ast.Load(),
                            ),
                            args=[copy.deepcopy(handler)],
                            keywords=[],
                        )
                    )
                )
            finished_handler = signal_handlers.get("finished")
            if (
                isinstance(finished_handler, ast.Attribute)
                and isinstance(finished_handler.value, ast.Name)
                and finished_handler.value.id == "self"
                and finished_handler.attr in methods
            ):
                cleanup_method = methods[finished_handler.attr]
                cleanup_docstring = (
                    [cleanup_method.body[0]]
                    if (
                        cleanup_method.body
                        and isinstance(cleanup_method.body[0], ast.Expr)
                        and isinstance(
                            cleanup_method.body[0].value,
                            ast.Constant,
                        )
                        and isinstance(
                            cleanup_method.body[0].value.value,
                            str,
                        )
                    )
                    else []
                )
                self_argument = (
                    cleanup_method.args.args[0]
                    if cleanup_method.args.args
                    else ast.arg(arg="self")
                )
                cleanup_method.args = ast.arguments(
                    posonlyargs=[],
                    args=[self_argument],
                    vararg=None,
                    kwonlyargs=[],
                    kw_defaults=[],
                    kwarg=None,
                    defaults=[],
                )
                cleanup_method.returns = ast.Constant(value=None)
                cleanup_method.body = [
                    *cleanup_docstring,
                    ast.Assign(
                        targets=[
                            ast.Name(
                                id="worker_to_release",
                                ctx=ast.Store(),
                            )
                        ],
                        value=ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=worker_name,
                            ctx=ast.Load(),
                        ),
                    ),
                    ast.Assign(
                        targets=[
                            ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr=worker_name,
                                ctx=ast.Store(),
                            )
                        ],
                        value=ast.Constant(value=None),
                    ),
                    ast.If(
                        test=ast.Compare(
                            left=ast.Name(
                                id="worker_to_release",
                                ctx=ast.Load(),
                            ),
                            ops=[ast.IsNot()],
                            comparators=[ast.Constant(value=None)],
                        ),
                        body=[
                            ast.Expr(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(
                                            id="worker_to_release",
                                            ctx=ast.Load(),
                                        ),
                                        attr="deleteLater",
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                )
                            )
                        ],
                        orelse=[],
                    ),
                ]
                for signal_name, handler in signal_handlers.items():
                    if (
                        signal_name == "finished"
                        or not isinstance(handler, ast.Attribute)
                        or not isinstance(handler.value, ast.Name)
                        or handler.value.id != "self"
                    ):
                        continue
                    terminal_method = methods.get(handler.attr)
                    if terminal_method is None:
                        continue
                    terminal_method.body = [
                        statement
                        for statement in terminal_method.body
                        if not (
                            isinstance(statement, ast.Expr)
                            and isinstance(statement.value, ast.Call)
                            and isinstance(statement.value.func, ast.Attribute)
                            and isinstance(
                                statement.value.func.value,
                                ast.Name,
                            )
                            and statement.value.func.value.id == "self"
                            and statement.value.func.attr
                            == finished_handler.attr
                        )
                        and not any(
                            isinstance(node, ast.Attribute)
                            and isinstance(node.value, ast.Name)
                            and node.value.id == "self"
                            and node.attr == worker_name
                            for node in ast.walk(statement)
                        )
                    ]
            retained_start_body.append(
                ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr=worker_name,
                                ctx=ast.Load(),
                            ),
                            attr="start",
                            ctx=ast.Load(),
                        ),
                        args=[],
                        keywords=[],
                    )
                )
            )
            start_method.body = retained_start_body

            connect_helper = methods.get("_connect_ui_handlers")
            control_connection_statements = [
                statement
                for statement in constructor.body
                if (
                    isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and statement.value.func.attr == "connect"
                    and signal_connection(statement, worker_name) is None
                )
            ]
            control_connections = [
                copy.deepcopy(statement)
                for statement in control_connection_statements
            ]
            constructor.body = [
                statement
                for statement in constructor.body
                if (
                    worker_assignment(statement, worker_classes) is None
                    and not (
                        isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(
                            statement.targets[0],
                            ast.Attribute,
                        )
                        and isinstance(
                            statement.targets[0].value,
                            ast.Name,
                        )
                        and statement.targets[0].value.id == "self"
                        and statement.targets[0].attr == worker_name
                    )
                    and signal_connection(statement, worker_name) is None
                    and not (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Attribute)
                        and isinstance(
                            statement.value.func.value,
                            ast.Attribute,
                        )
                        and isinstance(
                            statement.value.func.value.value,
                            ast.Name,
                        )
                        and statement.value.func.value.value.id == "self"
                        and statement.value.func.value.attr == worker_name
                        and statement.value.func.attr == "start"
                    )
                    and direct_self_call(statement) != start_method.name
                    and (
                        connect_helper is None
                        or statement not in control_connection_statements
                    )
                )
            ]
            if connect_helper is not None and control_connections:
                helper_body = [
                    connect_helper.body[0]
                ] if (
                    connect_helper.body
                    and isinstance(connect_helper.body[0], ast.Expr)
                    and isinstance(
                        connect_helper.body[0].value,
                        ast.Constant,
                    )
                    and isinstance(
                        connect_helper.body[0].value.value,
                        str,
                    )
                ) else []
                helper_body.extend(control_connections)
                connect_helper.body = helper_body
            constructor.body.append(
                ast.Assign(
                    targets=[
                        ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr=worker_name,
                            ctx=ast.Store(),
                        )
                    ],
                    value=ast.Constant(value=None),
                )
            )
            if connect_helper is not None and not any(
                direct_self_call(statement) == connect_helper.name
                for statement in constructor.body
            ):
                constructor.body.append(
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr=connect_helper.name,
                                ctx=ast.Load(),
                            ),
                            args=[],
                            keywords=[],
                        )
                    )
                )
            if ast.dump(
                class_node,
                include_attributes=False,
            ) != class_before:
                file_changed = True
                notes.append(
                    f"{Path(path).name}:{class_node.name}: centralized retained "
                    f"worker construction, signal routing, and start ownership in "
                    f"`{start_method.name}`."
                )
        if file_changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, notes


def _dedupe_constructor_signal_connections(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove repeated signal wiring along each constructor execution path."""

    updated = list(generated_files)
    notes: list[str] = []

    def connection_key(statement: ast.stmt) -> str:
        if not (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and statement.value.func.attr == "connect"
            and statement.value.args
        ):
            return ""
        return "|".join((
            ast.dump(statement.value.func.value, include_attributes=False),
            ast.dump(statement.value.args[0], include_attributes=False),
        ))

    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        file_changed = False
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            constructor = methods.get("__init__")
            if constructor is None:
                continue
            seen_connections: set[str] = set()
            visited_methods: set[str] = set()

            def process_method(method_name: str) -> None:
                nonlocal file_changed
                if method_name in visited_methods:
                    return
                visited_methods.add(method_name)
                method = methods.get(method_name)
                if method is None:
                    return
                retained: list[ast.stmt] = []
                for statement in method.body:
                    if (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Attribute)
                        and isinstance(statement.value.func.value, ast.Name)
                        and statement.value.func.value.id == "self"
                        and statement.value.func.attr in methods
                    ):
                        process_method(statement.value.func.attr)
                    key = connection_key(statement)
                    if key and key in seen_connections:
                        file_changed = True
                        notes.append(
                            f"{Path(path).name}:{class_node.name}."
                            f"{method_name}: removed duplicate constructor-path "
                            "signal connection."
                        )
                        continue
                    if key:
                        seen_connections.add(key)
                    retained.append(statement)
                method.body = retained

            process_method("__init__")
        if file_changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, notes
