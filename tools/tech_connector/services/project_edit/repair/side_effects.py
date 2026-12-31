"""Repair side effects in generated code."""
from __future__ import annotations

import ast
import re
from pathlib import Path


def _repair_input_validation_before_host_side_effects(
    generated_files: list[tuple[str, str, str]],
    errors: list[str] | None = None,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Move request-only validation blocks before the first host API call."""

    updated = list(generated_files)
    notes: list[str] = []
    host_roots = {"unreal", "maya", "cmds", "bpy", "pyfbsdk"}
    boolean_fields_by_owner: dict[str, list[tuple[str, str]]] = {}
    missing_fields_by_owner: dict[str, set[str]] = {}
    diagnostics = "\n".join(str(error) for error in errors or [])
    file_guard_owners = set(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"require the requested input file to exist before",
        diagnostics,
    ))
    invalid_host_file_guard_owners = set(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"do not validate a filesystem source with the host asset registry",
        diagnostics,
    ))
    callback_guards_by_owner: dict[str, set[str]] = {}
    for owner, callback_group in re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"validate optional callback inputs before[^\r\n]*?missing:\s*"
        r"([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)",
        diagnostics,
    ):
        callback_guards_by_owner.setdefault(owner, set()).update(
            name.strip()
            for name in callback_group.split(",")
            if name.strip()
        )
    for owner, parameter, field in re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"validate or normalize boolean request field "
        r"([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)",
        diagnostics,
    ):
        boolean_fields_by_owner.setdefault(owner, []).append(
            (parameter, field)
        )
    for owner, field_group in re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"validate or normalize every request field before[^\r\n]*missing:\s*"
        r"([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)",
        diagnostics,
    ):
        missing_fields_by_owner.setdefault(owner, set()).update(
            field.strip()
            for field in field_group.split(",")
            if field.strip()
        )

    def contains_host_call(statement: ast.AST) -> bool:
        return any(
            isinstance(call, ast.Call)
            and root_name(call.func) in host_roots
            for call in ast.walk(statement)
        )

    def root_name(node: ast.AST) -> str:
        cursor = node
        while isinstance(cursor, ast.Attribute):
            cursor = cursor.value
        return cursor.id if isinstance(cursor, ast.Name) else ""

    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed_functions: list[str] = []
        record_field_types: dict[str, dict[str, str]] = {}
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            record_field_types[class_node.name] = {
                statement.target.id: ast.unparse(statement.annotation)
                for statement in class_node.body
                if isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
            }
        for function in [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]:
            first_host_index = next(
                (
                    index
                    for index, statement in enumerate(function.body)
                    if contains_host_call(statement)
                ),
                None,
            )
            if first_host_index is None:
                continue
            if function.name in invalid_host_file_guard_owners:
                function.body = [
                    statement
                    for statement in function.body
                    if not (
                        isinstance(statement, ast.If)
                        and any(
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "does_asset_exist"
                            and call.args
                            and "file"
                            in ast.unparse(call.args[0]).casefold()
                            for call in ast.walk(statement)
                        )
                    )
                ]
                first_host_index = next(
                    (
                        index
                        for index, statement in enumerate(function.body)
                        if contains_host_call(statement)
                    ),
                    first_host_index,
                )
                changed_functions.append(function.name)
            if function.name in callback_guards_by_owner:
                callback_guards: list[ast.stmt] = []
                for callback_name in sorted(
                    callback_guards_by_owner[function.name]
                ):
                    callback_guards.extend(
                        ast.parse(
                            f"if {callback_name} is not None and not "
                            f"callable({callback_name}):\n"
                            f"    raise TypeError('{callback_name} must be "
                            "callable or None')"
                        ).body
                    )
                function.body[first_host_index:first_host_index] = callback_guards
                first_host_index += len(callback_guards)
                changed_functions.append(function.name)
            if function.name in file_guard_owners:
                request_parameter = next(
                    (
                        argument
                        for argument in (
                            *function.args.posonlyargs,
                            *function.args.args,
                            *function.args.kwonlyargs,
                        )
                        if (
                            isinstance(argument.annotation, ast.Name)
                            and argument.annotation.id in record_field_types
                        )
                        or (
                            argument.arg == "request"
                            and len(record_field_types) == 1
                        )
                    ),
                    None,
                )
                if request_parameter is not None:
                    request_type = (
                        request_parameter.annotation.id
                        if isinstance(request_parameter.annotation, ast.Name)
                        and request_parameter.annotation.id in record_field_types
                        else next(iter(record_field_types))
                    )
                    file_fields = [
                        field
                        for field in record_field_types[request_type]
                        if "file" in field.casefold()
                    ]
                    if file_fields:
                        file_field = file_fields[0]
                        guard = ast.parse(
                            f"if not pathlib.Path({request_parameter.arg}."
                            f"{file_field}).is_file():\n"
                            f"    raise ValueError('{file_field} must reference "
                            "an existing file')"
                        ).body
                        function.body[first_host_index:first_host_index] = guard
                        first_host_index += len(guard)
                        changed_functions.append(function.name)
            missing_fields = missing_fields_by_owner.get(function.name, set())
            if missing_fields:
                request_parameter = next(
                    (
                        argument
                        for argument in (
                            *function.args.posonlyargs,
                            *function.args.args,
                            *function.args.kwonlyargs,
                        )
                        if (
                            isinstance(argument.annotation, ast.Name)
                            and argument.annotation.id in record_field_types
                        )
                        or (
                            argument.arg == "request"
                            and len(record_field_types) == 1
                        )
                    ),
                    None,
                )
                if request_parameter is not None:
                    request_type = (
                        request_parameter.annotation.id
                        if isinstance(request_parameter.annotation, ast.Name)
                        and request_parameter.annotation.id in record_field_types
                        else next(iter(record_field_types))
                    )
                    field_types = record_field_types[request_type]
                    first_host_line = int(
                        getattr(function.body[first_host_index], "lineno", 10**9)
                    )
                    inserted: list[ast.stmt] = []
                    for field_name in sorted(missing_fields):
                        normalized_name = f"normalized_{field_name}"
                        field_type = field_types.get(field_name, "")
                        source_value = ast.Attribute(
                            value=ast.Name(
                                id=request_parameter.arg,
                                ctx=ast.Load(),
                            ),
                            attr=field_name,
                            ctx=ast.Load(),
                        )
                        if field_type == "bool":
                            normalized_value: ast.expr = ast.Call(
                                func=ast.Name(id="bool", ctx=ast.Load()),
                                args=[source_value],
                                keywords=[],
                            )
                        elif field_type == "str":
                            normalized_value = ast.Call(
                                func=ast.Attribute(
                                    value=ast.Call(
                                        func=ast.Name(id="str", ctx=ast.Load()),
                                        args=[source_value],
                                        keywords=[],
                                    ),
                                    attr="strip",
                                    ctx=ast.Load(),
                                ),
                                args=[],
                                keywords=[],
                            )
                            if "path" in field_name.casefold():
                                normalized_value = ast.Call(
                                    func=ast.Attribute(
                                        value=normalized_value,
                                        attr="replace",
                                        ctx=ast.Load(),
                                    ),
                                    args=[
                                        ast.Constant(value="\\"),
                                        ast.Constant(value="/"),
                                    ],
                                    keywords=[],
                                )
                        else:
                            normalized_value = source_value
                        inserted.append(
                            ast.Assign(
                                targets=[
                                    ast.Name(
                                        id=normalized_name,
                                        ctx=ast.Store(),
                                    )
                                ],
                                value=normalized_value,
                            )
                        )
                        if field_type == "str":
                            inserted.append(
                                ast.If(
                                    test=ast.UnaryOp(
                                        op=ast.Not(),
                                        operand=ast.Name(
                                            id=normalized_name,
                                            ctx=ast.Load(),
                                        ),
                                    ),
                                    body=[
                                        ast.Raise(
                                            exc=ast.Call(
                                                func=ast.Name(
                                                    id="ValueError",
                                                    ctx=ast.Load(),
                                                ),
                                                args=[
                                                    ast.Constant(
                                                        value=(
                                                            f"{field_name} must not "
                                                            "be empty"
                                                        )
                                                    )
                                                ],
                                                keywords=[],
                                            ),
                                            cause=None,
                                        )
                                    ],
                                    orelse=[],
                                )
                            )

                        class LateRequestFieldRepair(ast.NodeTransformer):
                            def visit_Attribute(
                                self,
                                node: ast.Attribute,
                            ) -> ast.AST:
                                if (
                                    int(getattr(node, "lineno", 0))
                                    >= first_host_line
                                    and isinstance(node.value, ast.Name)
                                    and node.value.id == request_parameter.arg
                                    and node.attr == field_name
                                    and isinstance(node.ctx, ast.Load)
                                ):
                                    return ast.copy_location(
                                        ast.Name(
                                            id=normalized_name,
                                            ctx=ast.Load(),
                                        ),
                                        node,
                                    )
                                return self.generic_visit(node)

                        for statement in function.body[first_host_index:]:
                            LateRequestFieldRepair().visit(statement)
                    function.body[first_host_index:first_host_index] = inserted
                    first_host_index += len(inserted)
                    changed_functions.append(function.name)
            for parameter_name, field_name in boolean_fields_by_owner.get(
                function.name,
                [],
            ):
                normalized_name = f"normalized_{field_name}"
                already_normalized = any(
                    isinstance(statement, ast.Assign)
                    and any(
                        isinstance(target, ast.Name)
                        and target.id == normalized_name
                        for target in statement.targets
                    )
                    for statement in function.body[:first_host_index]
                )
                if already_normalized:
                    continue
                first_host_line = int(
                    getattr(function.body[first_host_index], "lineno", 10**9)
                )

                class LateFieldReadRepair(ast.NodeTransformer):
                    def visit_Attribute(
                        self,
                        node: ast.Attribute,
                    ) -> ast.AST:
                        if (
                            int(getattr(node, "lineno", 0)) >= first_host_line
                            and isinstance(node.value, ast.Name)
                            and node.value.id == parameter_name
                            and node.attr == field_name
                            and isinstance(node.ctx, ast.Load)
                        ):
                            return ast.copy_location(
                                ast.Name(
                                    id=normalized_name,
                                    ctx=ast.Load(),
                                ),
                                node,
                            )
                        return self.generic_visit(node)

                for statement in function.body[first_host_index:]:
                    LateFieldReadRepair().visit(statement)
                function.body.insert(
                    first_host_index,
                    ast.Assign(
                        targets=[
                            ast.Name(
                                id=normalized_name,
                                ctx=ast.Store(),
                            )
                        ],
                        value=ast.Call(
                            func=ast.Name(id="bool", ctx=ast.Load()),
                            args=[
                                ast.Attribute(
                                    value=ast.Name(
                                        id=parameter_name,
                                        ctx=ast.Load(),
                                    ),
                                    attr=field_name,
                                    ctx=ast.Load(),
                                )
                            ],
                            keywords=[],
                        ),
                    ),
                )
                first_host_index += 1
                changed_functions.append(function.name)
            validation_index = next(
                (
                    index
                    for index, statement in enumerate(function.body)
                    if index > first_host_index
                    and isinstance(statement, ast.If)
                    and any(
                        isinstance(node, ast.Raise)
                        and isinstance(node.exc, ast.Call)
                        and isinstance(node.exc.func, ast.Name)
                        and node.exc.func.id in {"TypeError", "ValueError"}
                        for node in ast.walk(statement)
                    )
                    and not contains_host_call(statement)
                ),
                None,
            )
            if validation_index is None:
                continue
            move_start = validation_index
            loaded_by_test = {
                node.id
                for node in ast.walk(function.body[validation_index].test)
                if isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
            }
            if validation_index > first_host_index + 1:
                predecessor = function.body[validation_index - 1]
                assigned_by_predecessor = {
                    target.id
                    for target in (
                        predecessor.targets
                        if isinstance(predecessor, ast.Assign)
                        else []
                    )
                    if isinstance(target, ast.Name)
                }
                if assigned_by_predecessor & loaded_by_test:
                    move_start -= 1
            moving = function.body[move_start:validation_index + 1]
            del function.body[move_start:validation_index + 1]
            function.body[first_host_index:first_host_index] = moving
            changed_functions.append(function.name)
        if not changed_functions:
            continue
        ast.fix_missing_locations(tree)
        updated[file_index] = (
            path,
            original,
            ast.unparse(tree).rstrip() + "\n",
        )
        notes.append(
            f"{Path(path).name}: moved request-only validation before host "
            f"side effects in {', '.join(sorted(set(changed_functions)))}."
        )
    return updated, notes


def _repair_exactly_one_host_result_contracts(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Place an exact imported-path cardinality guard after host execution."""

    diagnostics = "\n".join(str(error) for error in errors)
    owners = set(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"enforce the requested exactly-one returned path contract",
        diagnostics,
    ))
    owners.update(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"read imported object paths only after host import execution",
        diagnostics,
    ))
    if not owners:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed: list[str] = []
        for function in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in owners
        ):
            call_statement: ast.stmt | None = None
            import_call: ast.Call | None = None
            task_name = ""
            for statement in function.body:
                candidate = next(
                    (
                        call
                        for call in ast.walk(statement)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "import_asset_tasks"
                        and call.args
                    ),
                    None,
                )
                if candidate is None:
                    continue
                task_argument = candidate.args[0]
                if (
                    isinstance(task_argument, (ast.List, ast.Tuple))
                    and len(task_argument.elts) == 1
                    and isinstance(task_argument.elts[0], ast.Name)
                ):
                    task_name = task_argument.elts[0].id
                    call_statement = statement
                    import_call = candidate
                    break
            if call_statement is None or import_call is None or not task_name:
                continue
            early_path_targets = {
                target.id
                for statement in function.body
                if int(getattr(statement, "lineno", 10**9))
                < int(getattr(call_statement, "lineno", 10**9))
                and isinstance(statement, ast.Assign)
                and any(
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == task_name
                    and node.attr == "imported_object_paths"
                    for node in ast.walk(statement.value)
                )
                for target in statement.targets
                if isinstance(target, ast.Name)
            }
            function.body.remove(call_statement)
            function.body = [
                statement
                for statement in function.body
                if not (
                    isinstance(statement, ast.If)
                    and any(
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id == "len"
                        for node in ast.walk(statement.test)
                    )
                    and "path" in ast.unparse(statement.test).casefold()
                )
                and not (
                    isinstance(statement, ast.Assign)
                    and any(
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id == task_name
                        and node.attr == "imported_object_paths"
                        for node in ast.walk(statement.value)
                    )
                )
            ]
            load_statements = [
                statement
                for statement in function.body
                if any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"load_asset", "get_asset"}
                    for call in ast.walk(statement)
                )
            ]
            function.body = [
                statement
                for statement in function.body
                if statement not in load_statements
            ]
            configuration_indices = [
                index
                for index, statement in enumerate(function.body)
                if task_name in {
                    node.id
                    for node in ast.walk(statement)
                    if isinstance(node, ast.Name)
                }
                and not any(
                    isinstance(node, ast.Attribute)
                    and node.attr == "imported_object_paths"
                    for node in ast.walk(statement)
                )
            ]
            insertion_index = (
                max(configuration_indices) + 1
                if configuration_indices
                else len(function.body)
            )
            import_expression = ast.Expr(value=import_call)
            paths_assignment = ast.parse(
                f"imported_object_paths = list({task_name}.imported_object_paths)"
            ).body[0]
            cardinality_guard = ast.parse(
                "if len(imported_object_paths) != 1:\n"
                "    raise RuntimeError('Expected exactly one imported object path')"
            ).body[0]
            function.body[insertion_index:insertion_index] = [
                import_expression,
                paths_assignment,
                cardinality_guard,
                *[
                    ast.parse(
                        f"{target_name} = imported_object_paths[0]"
                    ).body[0]
                    for target_name in sorted(early_path_targets)
                ],
                *load_statements,
            ]
            changed.append(function.name)
        if not changed:
            continue
        ast.fix_missing_locations(tree)
        updated[file_index] = (
            path,
            original,
            ast.unparse(tree).rstrip() + "\n",
        )
        notes.append(
            f"{Path(path).name}: placed exact imported-path cardinality "
            "validation after host import execution in "
            + ", ".join(sorted(set(changed)))
            + "."
        )
    return updated, notes


def _repair_qt_progress_surface_contracts(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Add a missing range update to the exact validated progress callback."""

    diagnostics = "\n".join(str(error) for error in errors)
    owners = set(re.findall(
        r"\[scope:callable\]\[owner:([A-Za-z_][A-Za-z0-9_.]*)\]\s+"
        r"replace the UI progress callback[^\r\n]*missing visible updates:"
        r"[^;\r\n]*\bsetRange\b",
        diagnostics,
    ))
    if not owners:
        return generated_files, []
    updated = list(generated_files)
    notes: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed: list[str] = []
        for function in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in owners
        ):
            lambda_node = next(
                (
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Lambda)
                ),
                None,
            )
            if lambda_node is not None:
                set_value_call = next(
                    (
                        call
                        for call in ast.walk(lambda_node)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "setValue"
                    ),
                    None,
                )
                status_call = next(
                    (
                        call
                        for call in ast.walk(function)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "setText"
                    ),
                    None,
                )
                if set_value_call is not None and status_call is not None:
                    progress_receiver = ast.unparse(set_value_call.func.value)
                    status_receiver = ast.unparse(status_call.func.value)
                    callback_definition = ast.parse(
                        "def progress_callback(current, total, message):\n"
                        f"    {progress_receiver}.setRange(0, total)\n"
                        f"    {progress_receiver}.setValue(current)\n"
                        f"    {status_receiver}.setText(message)"
                    ).body[0]

                    class LambdaReplacement(ast.NodeTransformer):
                        def visit_Lambda(self, node: ast.Lambda) -> ast.AST:
                            if node is lambda_node:
                                return ast.copy_location(
                                    ast.Name(
                                        id="progress_callback",
                                        ctx=ast.Load(),
                                    ),
                                    node,
                                )
                            return self.generic_visit(node)

                    LambdaReplacement().visit(function)
                    insertion_index = (
                        1
                        if function.body
                        and isinstance(function.body[0], ast.Expr)
                        and isinstance(function.body[0].value, ast.Constant)
                        and isinstance(function.body[0].value.value, str)
                        else 0
                    )
                    function.body.insert(insertion_index, callback_definition)
                    changed.append(function.name)
                    continue
            if any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "setRange"
                for call in ast.walk(function)
            ):
                continue
            set_value_call = next(
                (
                    call
                    for call in ast.walk(function)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "setValue"
                ),
                None,
            )
            parameters = [
                argument.arg
                for argument in function.args.args
                if argument.arg not in {"self", "cls"}
            ]
            if set_value_call is None or len(parameters) < 2:
                continue
            if len(parameters) < 3:
                function.args.args.append(ast.arg(arg="message"))
                parameters.append("message")
            preferred_progress_receiver = next(
                (
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and "progress" in node.attr.casefold()
                    and "bar" in node.attr.casefold()
                ),
                None,
            )
            if preferred_progress_receiver is not None:
                set_value_call.func.value = ast.parse(
                    ast.unparse(preferred_progress_receiver),
                    mode="eval",
                ).body
            receiver = ast.unparse(set_value_call.func.value)
            range_statement = ast.parse(
                f"{receiver}.setRange(0, {parameters[1]})"
            ).body[0]
            function.body.insert(0, range_statement)
            if not any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "setText"
                for call in ast.walk(function)
            ):
                status_receiver = next(
                    (
                        ast.unparse(call.func.value)
                        for call in ast.walk(tree)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "setText"
                        and "status" in ast.unparse(call.func.value).casefold()
                    ),
                    "",
                )
                if status_receiver and len(parameters) >= 3:
                    function.body.insert(
                        2,
                        ast.parse(
                            f"{status_receiver}.setText({parameters[2]})"
                        ).body[0],
                    )
            else:
                for call in ast.walk(function):
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "setText"
                    ):
                        call.args = [
                            ast.Name(id=parameters[2], ctx=ast.Load())
                        ]
                        call.keywords = []
            changed.append(function.name)
        if not changed:
            continue
        ast.fix_missing_locations(tree)
        updated[file_index] = (
            path,
            original,
            ast.unparse(tree).rstrip() + "\n",
        )
        notes.append(
            f"{Path(path).name}: added total-aware progress range update in "
            + ", ".join(sorted(set(changed)))
            + "."
        )
    return updated, notes
