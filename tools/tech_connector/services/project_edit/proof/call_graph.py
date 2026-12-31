"""Inspect and repair test calls to production code."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.source.symbols import _dotted_name
from tech_connector.services.project_edit.proof.fixture_repairs import _EPHEMERAL_HOST_RUNTIME_MODULES


def _parse_production_source(source: str) -> ast.Module | None:
    try:
        return ast.parse(source)
    except SyntaxError:
        return None


def _production_module_name(production_path: str, project_root: str) -> str:
    """Use a project-relative import name when the source is below the project root."""
    try:
        root_path = Path(project_root).resolve()
        source_path = Path(production_path)
        if not source_path.is_absolute():
            source_path = root_path / source_path
        return ".".join(source_path.resolve().relative_to(root_path).with_suffix("").parts)
    except ValueError:
        return Path(production_path).stem


def _ephemeral_harness_call_graph_errors(
    harness_source: str,
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> list[str]:
    """Reject disposable fixtures that do not mirror production host boundaries."""

    try:
        harness_tree = ast.parse(
            harness_source,
            filename="<ephemeral_behavior_harness>",
        )
    except SyntaxError:
        return []

    production_functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    production_function_modules: dict[str, str] = {}
    production_class_methods: dict[str, set[str]] = {}
    connected_methods: set[str] = set()
    for _path, _original, production_source in generated_files:
        production_tree = _parse_production_source(production_source)
        if production_tree is None:
            continue
        for class_node in production_tree.body:
            if isinstance(class_node, ast.ClassDef):
                production_class_methods.setdefault(class_node.name, set()).update(
                    member.name
                    for member in class_node.body
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                )
        for node in ast.walk(production_tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                production_functions.setdefault(node.name, node)
                production_function_modules.setdefault(
                    node.name,
                    Path(_path).stem,
                )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "connect"
                and node.args
            ):
                connected_name = _dotted_name(node.args[0])
                if connected_name.startswith("self."):
                    connected_methods.add(connected_name.split(".", 1)[1])

    host_roots = set(_EPHEMERAL_HOST_RUNTIME_MODULES)
    errors: list[str] = []
    requires_existing_file = bool(
        re.search(
            r"\b(?:require|requires|required|requiring)\b"
            r"[^.!?\n]{0,80}\bexisting\b[^.!?\n]{0,40}\bfile\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    )
    for test_node in (
        node
        for node in ast.walk(harness_tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ):
        instance_classes: dict[str, str] = {}
        for node in ast.walk(test_node):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            value = node.value
            if not (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id in production_class_methods
            ):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    instance_classes[target.id] = value.func.id
        for patch_call in (
            node for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and _dotted_name(node.func).endswith("patch.object")
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            target_name = patch_call.args[0].id
            class_name = (
                target_name if target_name in production_class_methods
                else instance_classes.get(target_name, "")
            )
            method_name = patch_call.args[1].value
            if not class_name or method_name not in production_class_methods[class_name]:
                continue
            subject_names = {
                name for name, owner in instance_classes.items() if owner == class_name
            }
            subject_names.add(class_name)
            directly_invoked = any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == method_name
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id in subject_names
                for call in ast.walk(test_node)
            )
            if method_name == "__init__":
                directly_invoked = directly_invoked or bool(subject_names - {class_name})
            if method_name == "__len__":
                directly_invoked = directly_invoked or any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "len"
                    and call.args
                    and isinstance(call.args[0], ast.Name)
                    and call.args[0].id in subject_names
                    for call in ast.walk(test_node)
                )
            if directly_invoked:
                errors.append(
                    f"{test_node.name}: never patch the public callable under "
                    f"test `{class_name}.{method_name}`; invoke production and "
                    "patch only its external dependencies."
                )
        called_production = {
            node.func.id
            for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in production_functions
        }
        patched_connected_slots = sorted(
            slot_name
            for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and _dotted_name(node.func).endswith("patch.object")
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
            for slot_name in [node.args[1].value]
            if slot_name in connected_methods
        )
        if patched_connected_slots:
            errors.append(
                f"{test_node.name}: do not patch construction-connected slots "
                "after the signal is wired; patch the imported backend callable "
                "and assert public widget/status behavior instead: "
                + ", ".join(patched_connected_slots)
            )
        for patch_call in (
            node for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and _dotted_name(node.func).endswith("patch.object")
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
            and node.args[0].id in production_functions
            and node.args[1].value in production_functions
        ):
            target = patch_call.args[0].id
            attribute = patch_call.args[1].value
            errors.append(
                f"{test_node.name}: patch.object({target}, '{attribute}') targets "
                "a function as though it were its containing module; patch "
                "the production consumer's imported dependency instead."
            )
        if not called_production:
            continue
        patch_paths = {
            argument.value
            for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and _dotted_name(node.func).split(".")[-1] in {"patch", "object"}
            for argument in node.args[:1]
            if isinstance(argument, ast.Constant)
            and isinstance(argument.value, str)
        }
        patch_paths.update(
            argument.value
            for decorator in test_node.decorator_list
            if isinstance(decorator, ast.Call)
            and _dotted_name(decorator.func).split(".")[-1] in {"patch", "object"}
            for argument in decorator.args[:1]
            if isinstance(argument, ast.Constant)
            and isinstance(argument.value, str)
        )
        for callable_name in sorted(called_production):
            production_node = production_functions[callable_name]
            direct_host_calls = {
                path
                for call in ast.walk(production_node)
                if isinstance(call, ast.Call)
                for path in [_dotted_name(call.func)]
                if path.split(".", 1)[0] in host_roots
            }
            local_import_roots = {
                alias.asname or alias.name.split(".", 1)[0]
                for import_node in ast.walk(production_node)
                if isinstance(import_node, ast.Import)
                for alias in import_node.names
            }
            production_module = production_function_modules.get(
                callable_name,
                "",
            )
            for host_call in sorted(direct_host_calls):
                if host_call.split(".", 1)[0] not in local_import_roots:
                    continue
                overqualified_suffix = f"{production_module}.{host_call}"
                overqualified = sorted(
                    patch_path
                    for patch_path in patch_paths
                    if production_module
                    and patch_path.endswith(overqualified_suffix)
                )
                if overqualified:
                    errors.append(
                        f"{test_node.name}: function-local host imports must be "
                        f"patched at `{host_call}`, not through the production "
                        "module: " + ", ".join(overqualified)
                    )
            patched_subject_paths = sorted(
                patch_path
                for patch_path in patch_paths
                if patch_path.rsplit(".", 1)[-1] == callable_name
                and not any(
                    patch_path == host_call
                    or patch_path.endswith("." + host_call)
                    for host_call in direct_host_calls
                )
            )
            if patched_subject_paths:
                errors.append(
                    f"{test_node.name}: never patch the public callable under "
                    f"test `{callable_name}`; invoke production and patch only "
                    "its external dependencies: "
                    + ", ".join(patched_subject_paths)
                )
            missing_patches = sorted(
                path
                for path in direct_host_calls
                if not any(
                    patch_path == path
                    or patch_path.endswith("." + path)
                    for patch_path in patch_paths
                )
            )
            if missing_patches:
                errors.append(
                    f"{test_node.name}: patch every direct host boundary used by "
                    f"{callable_name}; missing exact paths: "
                    + ", ".join(missing_patches)
                )
            returned_host_paths: set[str] = set()
            assignments = {
                target.id: _dotted_name(value.func)
                for value_node in ast.walk(production_node)
                if isinstance(value_node, ast.Assign)
                and len(value_node.targets) == 1
                and isinstance(value_node.targets[0], ast.Name)
                and isinstance(value_node.value, ast.Call)
                for target, value in [
                    (value_node.targets[0], value_node.value)
                ]
                if _dotted_name(value.func).split(".", 1)[0] in host_roots
            }
            for return_node in ast.walk(production_node):
                if (
                    isinstance(return_node, ast.Return)
                    and isinstance(return_node.value, ast.Name)
                    and return_node.value.id in assignments
                ):
                    returned_host_paths.add(assignments[return_node.value.id])
            result_is_observed = (
                "success" in test_node.name.casefold()
                or any(
                    isinstance(node, ast.Assign)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Name)
                    and node.value.func.id == callable_name
                    for node in ast.walk(test_node)
                )
            )
            if returned_host_paths and result_is_observed and not any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "assertIs"
                for node in ast.walk(test_node)
            ):
                errors.append(
                    f"{test_node.name}: {callable_name} returns the object from "
                    + ", ".join(sorted(returned_host_paths))
                    + "; patch that exact call and assert result identity with "
                    "its configured return object."
                )
        directly_called_connected_slots = sorted({
            node.func.attr
            for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in connected_methods
        })
        if directly_called_connected_slots:
            errors.append(
                f"{test_node.name}: trigger construction-connected behavior "
                "through the public widget signal, not by directly calling slots: "
                + ", ".join(directly_called_connected_slots)
            )
        if any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr.startswith("assert")
            and any(isinstance(argument, ast.Lambda) for argument in node.args)
            for node in ast.walk(test_node)
        ):
            errors.append(
                f"{test_node.name}: do not compare callback lambda identity; "
                "inspect the dependency call, invoke the captured callback, and "
                "assert its public progress/status effect."
            )
        if (
            requires_existing_file
            and "success" in test_node.name.casefold()
            and not any(
                isinstance(node, ast.Call)
                and _dotted_name(node.func).split(".")[-1]
                in {"NamedTemporaryFile", "TemporaryDirectory"}
                for node in ast.walk(test_node)
            )
        ):
            errors.append(
                f"{test_node.name}: success requires an existing input file; "
                "create it with a disposable tempfile fixture and pass that path."
            )
    return list(dict.fromkeys(errors))


def _fixture_name_from_symbol(value: str) -> str:
    value = re.sub(r"(?<!^)(?=[A-Z])", "_", value)
    return re.sub(r"[^A-Za-z0-9_]+", "_", value).strip("_").lower()


def _repair_ephemeral_harness_call_graph(
    harness_source: str,
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
    project_root: str,
) -> tuple[str, list[str]]:
    """Mechanically align disposable host fixtures with production calls."""

    try:
        tree = ast.parse(
            harness_source,
            filename="<ephemeral_behavior_harness>",
        )
    except SyntaxError:
        return harness_source, []

    production_functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
    production_function_modules: dict[str, str] = {}
    consumer_modules: dict[str, str] = {}
    connected_widgets: dict[str, str] = {}
    slot_backends: dict[str, tuple[str, str]] = {}
    for production_path, _original, production_source in generated_files:
        production_tree = _parse_production_source(production_source)
        if production_tree is None:
            continue
        module_name = _production_module_name(production_path, project_root)
        local_imported_names: set[str] = set()
        for import_node in production_tree.body:
            if isinstance(import_node, ast.ImportFrom):
                for alias in import_node.names:
                    local_name = alias.asname or alias.name
                    local_imported_names.add(local_name)
                    consumer_modules[local_name] = module_name
        for node in production_tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                production_functions.setdefault(node.name, node)
                production_function_modules.setdefault(node.name, module_name)
        for node in ast.walk(production_tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "connect"
                and node.args
                and isinstance(node.args[0], ast.Attribute)
                and isinstance(node.args[0].value, ast.Name)
                and node.args[0].value.id == "self"
            ):
                continue
            signal_owner = node.func.value
            if (
                isinstance(signal_owner, ast.Attribute)
                and isinstance(signal_owner.value, ast.Attribute)
                and isinstance(signal_owner.value.value, ast.Name)
                and signal_owner.value.value.id == "self"
            ):
                connected_widgets[node.args[0].attr] = signal_owner.value.attr
        for method_node in ast.walk(production_tree):
            if not isinstance(
                method_node,
                (ast.FunctionDef, ast.AsyncFunctionDef),
            ):
                continue
            imported_calls = [
                call.func.id
                for call in ast.walk(method_node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id in local_imported_names
                and call.func.id[:1].islower()
            ]
            if imported_calls:
                slot_backends[method_node.name] = (
                    module_name,
                    imported_calls[0],
                )

    requires_existing_file = bool(
        re.search(
            r"\b(?:require|requires|required|requiring)\b"
            r"[^.!?\n]{0,80}\bexisting\b[^.!?\n]{0,40}\bfile\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    )
    needs_patch_import = False
    needs_magic_mock_import = False
    needs_tempfile_import = False
    fixes: list[str] = []
    for test_node in (
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ):
        called_production = {
            node.func.id
            for node in ast.walk(test_node)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in production_functions
        }
        if not called_production:
            called_production = set()
        dialog_instances = {
            target.id
            for assignment in ast.walk(test_node)
            if isinstance(assignment, ast.Assign)
            and len(assignment.targets) == 1
            and isinstance(assignment.targets[0], ast.Name)
            and isinstance(assignment.value, ast.Call)
            and isinstance(assignment.value.func, ast.Name)
            and assignment.value.func.id.endswith(("Dialog", "Window", "Widget"))
            for target in [assignment.targets[0]]
        }
        if dialog_instances:
            obsolete_fixture_names: set[str] = set()
            rewritten_slot_patch_body: list[ast.stmt] = []
            for statement in test_node.body:
                if not isinstance(statement, ast.With):
                    rewritten_slot_patch_body.append(statement)
                    continue
                slot_patch_item = next(
                    (
                        item
                        for item in statement.items
                        if isinstance(item.context_expr, ast.Call)
                        and _dotted_name(
                            item.context_expr.func
                        ).endswith("patch.object")
                        and len(item.context_expr.args) >= 2
                        and isinstance(
                            item.context_expr.args[0],
                            ast.Name,
                        )
                        and item.context_expr.args[0].id in dialog_instances
                        and isinstance(
                            item.context_expr.args[1],
                            ast.Constant,
                        )
                        and isinstance(
                            item.context_expr.args[1].value,
                            str,
                        )
                        and item.context_expr.args[1].value
                        in connected_widgets
                    ),
                    None,
                )
                if slot_patch_item is None:
                    rewritten_slot_patch_body.append(statement)
                    continue
                slot_name = str(slot_patch_item.context_expr.args[1].value)
                backend_contract = slot_backends.get(slot_name)
                if backend_contract is None:
                    rewritten_slot_patch_body.append(statement)
                    continue
                consumer_module, backend_name = backend_contract
                backend_patch_path = f"{consumer_module}.{backend_name}"
                backend_mock_name = "mock_" + _fixture_name_from_symbol(backend_name)
                existing_decorator_paths = {
                    decorator.args[0].value
                    for decorator in test_node.decorator_list
                    if isinstance(decorator, ast.Call)
                    and _dotted_name(decorator.func).split(".")[-1] == "patch"
                    and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                }
                if backend_patch_path not in existing_decorator_paths:
                    test_node.decorator_list.append(
                        ast.Call(
                            func=ast.Name(id="patch", ctx=ast.Load()),
                            args=[ast.Constant(value=backend_patch_path)],
                            keywords=[],
                        )
                    )
                    test_node.args.args.insert(
                        1,
                        ast.arg(arg=backend_mock_name),
                    )
                    needs_patch_import = True
                optional_name = (
                    slot_patch_item.optional_vars.id
                    if isinstance(
                        slot_patch_item.optional_vars,
                        ast.Name,
                    )
                    else ""
                )
                if optional_name:
                    obsolete_fixture_names.add(optional_name)
                if "failure" in test_node.name.casefold():
                    rewritten_slot_patch_body.append(
                        ast.Assign(
                            targets=[
                                ast.Attribute(
                                    value=ast.Name(
                                        id=backend_mock_name,
                                        ctx=ast.Load(),
                                    ),
                                    attr="side_effect",
                                    ctx=ast.Store(),
                                )
                            ],
                            value=ast.Call(
                                func=ast.Name(
                                    id="ValueError",
                                    ctx=ast.Load(),
                                ),
                                args=[
                                    ast.Constant(value="forced test failure")
                                ],
                                keywords=[],
                            ),
                        )
                    )
                else:
                    rewritten_slot_patch_body.append(
                        ast.Assign(
                            targets=[
                                ast.Attribute(
                                    value=ast.Name(
                                        id=backend_mock_name,
                                        ctx=ast.Load(),
                                    ),
                                    attr="return_value",
                                    ctx=ast.Store(),
                                )
                            ],
                            value=ast.Call(
                                func=ast.Name(
                                    id="MagicMock",
                                    ctx=ast.Load(),
                                ),
                                args=[],
                                keywords=[],
                            ),
                        )
                    )
                    needs_magic_mock_import = True
                rewritten_slot_patch_body.extend(
                    inner_statement
                    for inner_statement in statement.body
                    if not optional_name
                    or not any(
                        isinstance(node, ast.Name)
                        and node.id == optional_name
                        for node in ast.walk(inner_statement)
                    )
                )
                fixes.append(
                    f"{test_node.name}: replaced connected-slot patch with "
                    f"consumer backend patch {backend_patch_path}"
                )
            test_node.body = rewritten_slot_patch_body
            lifted_exception_body: list[ast.stmt] = []
            for statement in test_node.body:
                if not isinstance(statement, ast.With):
                    lifted_exception_body.append(statement)
                    continue
                assert_raises_item = next(
                    (
                        item
                        for item in statement.items
                        if isinstance(item.context_expr, ast.Call)
                        and _dotted_name(
                            item.context_expr.func
                        ).endswith("assertRaises")
                    ),
                    None,
                )
                if assert_raises_item is None:
                    lifted_exception_body.append(statement)
                    continue
                if isinstance(assert_raises_item.optional_vars, ast.Name):
                    obsolete_fixture_names.add(
                        assert_raises_item.optional_vars.id
                    )
                lifted_exception_body.extend(statement.body)
                fixes.append(
                    f"{test_node.name}: asserted caught UI failure through status"
                )
            test_node.body = [
                statement
                for statement in lifted_exception_body
                if not any(
                    isinstance(node, ast.Name)
                    and node.id in obsolete_fixture_names
                    for node in ast.walk(statement)
                )
            ]
            test_node.args.args = [
                argument
                for argument in test_node.args.args
                if argument.arg not in obsolete_fixture_names
            ]
            for decorator in test_node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and _dotted_name(decorator.func).split(".")[-1] == "patch"
                    and decorator.args
                    and isinstance(decorator.args[0], ast.Constant)
                    and isinstance(decorator.args[0].value, str)
                ):
                    continue
                patch_path = decorator.args[0].value
                imported_name = patch_path.rsplit(".", 1)[-1]
                consumer_module = consumer_modules.get(imported_name)
                if (
                    consumer_module
                    and not patch_path.startswith(consumer_module + ".")
                ):
                    decorator.args[0] = ast.Constant(
                        value=f"{consumer_module}.{imported_name}"
                    )
                    fixes.append(
                        f"{test_node.name}: patched {imported_name} at consumer "
                        f"lookup {consumer_module}"
                    )
            for call in ast.walk(test_node):
                if not (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id in dialog_instances
                    and call.func.attr in connected_widgets
                ):
                    continue
                call.func = ast.Attribute(
                    value=ast.Attribute(
                        value=ast.Name(
                            id=call.func.value.id,
                            ctx=ast.Load(),
                        ),
                        attr=connected_widgets[call.func.attr],
                        ctx=ast.Load(),
                    ),
                    attr="click",
                    ctx=ast.Load(),
                )
                fixes.append(
                    f"{test_node.name}: triggered {call.func.value.attr}.click()"
                )
            if (
                ("success" in test_node.name.casefold()
                 or "failure" in test_node.name.casefold())
                and not any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"assertIn", "assertTrue", "assertEqual"}
                    and any(
                        isinstance(node, ast.Attribute)
                        and node.attr == "status_label"
                        for node in ast.walk(call)
                    )
                    for call in ast.walk(test_node)
                )
            ):
                dialog_name = sorted(dialog_instances)[0]
                expected_status = (
                    "fail"
                    if "failure" in test_node.name.casefold()
                    else "success"
                )
                test_node.body.append(
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr="assertIn",
                                ctx=ast.Load(),
                            ),
                            args=[
                                ast.Constant(value=expected_status),
                                ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Call(
                                            func=ast.Attribute(
                                                value=ast.Attribute(
                                                    value=ast.Name(
                                                        id=dialog_name,
                                                        ctx=ast.Load(),
                                                    ),
                                                    attr="status_label",
                                                    ctx=ast.Load(),
                                                ),
                                                attr="text",
                                                ctx=ast.Load(),
                                            ),
                                            args=[],
                                            keywords=[],
                                        ),
                                        attr="casefold",
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                ),
                            ],
                            keywords=[],
                        )
                    )
                )
                fixes.append(
                    f"{test_node.name}: asserted public {expected_status} status"
                )
        existing_patch_paths = {
            argument.value
            for decorator in test_node.decorator_list
            if isinstance(decorator, ast.Call)
            and _dotted_name(decorator.func).split(".")[-1] == "patch"
            for argument in decorator.args[:1]
            if isinstance(argument, ast.Constant)
            and isinstance(argument.value, str)
        }
        configured_statements: list[ast.stmt] = []
        prefix_statements: list[ast.stmt] = []
        fixture_names = {
            target.id
            for assignment in ast.walk(test_node)
            if isinstance(assignment, ast.Assign)
            for target in assignment.targets
            if isinstance(target, ast.Name)
        }
        returned_fixture_names: dict[str, str] = {}
        for callable_name in sorted(called_production):
            production_node = production_functions[callable_name]
            production_module = production_function_modules.get(
                callable_name,
                "",
            )
            local_import_roots = {
                alias.asname or alias.name.split(".", 1)[0]
                for import_node in ast.walk(production_node)
                if isinstance(import_node, ast.Import)
                for alias in import_node.names
            }
            local_import_roots.update(
                alias.asname or alias.name
                for import_node in ast.walk(production_node)
                if isinstance(import_node, ast.ImportFrom)
                for alias in import_node.names
            )
            host_assignments: dict[str, str] = {}
            direct_host_calls: set[str] = set()
            for production_call in ast.walk(production_node):
                if not isinstance(production_call, ast.Call):
                    continue
                path = _dotted_name(production_call.func)
                if (
                    path
                    and path.split(".", 1)[0]
                    in _EPHEMERAL_HOST_RUNTIME_MODULES
                ):
                    direct_host_calls.add(path)
            for assignment in ast.walk(production_node):
                if (
                    isinstance(assignment, ast.Assign)
                    and len(assignment.targets) == 1
                    and isinstance(assignment.targets[0], ast.Name)
                    and isinstance(assignment.value, ast.Call)
                ):
                    path = _dotted_name(assignment.value.func)
                    if (
                        path
                        and path.split(".", 1)[0]
                        in _EPHEMERAL_HOST_RUNTIME_MODULES
                    ):
                        host_assignments[path] = assignment.targets[0].id
            returned_host_path = ""
            returned_local_name = ""
            for return_node in ast.walk(production_node):
                if not (
                    isinstance(return_node, ast.Return)
                    and isinstance(return_node.value, ast.Name)
                ):
                    continue
                for path, local_name in host_assignments.items():
                    if local_name == return_node.value.id:
                        returned_host_path = path
                        returned_local_name = local_name
                        break
            for path in sorted(direct_host_calls):
                if path.split(".", 1)[0] in local_import_roots:
                    overqualified_target = (
                        f"{production_module}.{path}"
                        if production_module
                        else ""
                    )
                    for patch_call in ast.walk(test_node):
                        if not (
                            isinstance(patch_call, ast.Call)
                            and _dotted_name(patch_call.func).split(".")[-1]
                            == "patch"
                            and patch_call.args
                            and isinstance(patch_call.args[0], ast.Constant)
                            and patch_call.args[0].value == overqualified_target
                        ):
                            continue
                        patch_call.args[0] = ast.Constant(value=path)
                        existing_patch_paths.discard(overqualified_target)
                        existing_patch_paths.add(path)
                        fixes.append(
                            f"{test_node.name}: corrected function-local host "
                            f"patch target to {path}"
                        )
                if any(
                    existing == path or existing.endswith("." + path)
                    for existing in existing_patch_paths
                ):
                    continue
                mock_argument_name = "mock_" + _fixture_name_from_symbol(
                    path.rsplit(".", 1)[-1]
                )
                if mock_argument_name in {
                    argument.arg for argument in test_node.args.args
                }:
                    argument_already_present = True
                else:
                    argument_already_present = False
                patch_target = (
                    f"{production_module}.{path}"
                    if production_module
                    and path.split(".", 1)[0] not in local_import_roots
                    else path
                )
                test_node.decorator_list.append(
                    ast.Call(
                        func=ast.Name(id="patch", ctx=ast.Load()),
                        args=[ast.Constant(value=patch_target)],
                        keywords=[],
                    )
                )
                if not argument_already_present:
                    test_node.args.args.insert(
                        1,
                        ast.arg(arg=mock_argument_name),
                    )
                existing_patch_paths.add(patch_target)
                needs_patch_import = True
                fixes.append(
                    f"{test_node.name}: patched exact host boundary "
                    f"{patch_target}"
                )
                assigned_local = host_assignments.get(path)
                if assigned_local:
                    fixture_name = "mock_" + _fixture_name_from_symbol(assigned_local)
                    if fixture_name not in fixture_names:
                        configured_statements.append(
                            ast.Assign(
                                targets=[
                                    ast.Name(
                                        id=fixture_name,
                                        ctx=ast.Store(),
                                    )
                                ],
                                value=ast.Call(
                                    func=ast.Name(
                                        id="MagicMock",
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                ),
                            )
                        )
                        fixture_names.add(fixture_name)
                        needs_magic_mock_import = True
                    configured_statements.append(
                        ast.Assign(
                            targets=[
                                ast.Attribute(
                                    value=ast.Name(
                                        id=mock_argument_name,
                                        ctx=ast.Load(),
                                    ),
                                    attr="return_value",
                                    ctx=ast.Store(),
                                )
                            ],
                            value=ast.Name(
                                id=fixture_name,
                                ctx=ast.Load(),
                            ),
                        )
                    )
                    if path == returned_host_path:
                        returned_fixture_names[callable_name] = fixture_name
            result_variables = {
                target.id
                for assignment in ast.walk(test_node)
                if isinstance(assignment, ast.Assign)
                and len(assignment.targets) == 1
                and isinstance(assignment.targets[0], ast.Name)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Name)
                and assignment.value.func.id == callable_name
                for target in [assignment.targets[0]]
            }
            returned_fixture = returned_fixture_names.get(callable_name)
            returned_object_methods = {
                call.func.attr
                for call in ast.walk(production_node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == returned_local_name
            }
            if returned_fixture and returned_object_methods:
                for assertion in ast.walk(test_node):
                    if not (
                        isinstance(assertion, ast.Call)
                        and isinstance(assertion.func, ast.Attribute)
                        and assertion.func.attr.startswith("assert_")
                        and isinstance(assertion.func.value, ast.Attribute)
                        and assertion.func.value.attr in returned_object_methods
                        and isinstance(
                            assertion.func.value.value,
                            ast.Name,
                        )
                    ):
                        continue
                    assertion.func.value.value = ast.Name(
                        id=returned_fixture,
                        ctx=ast.Load(),
                    )
                    fixes.append(
                        f"{test_node.name}: asserted "
                        f"{assertion.func.value.attr} on returned host mock"
                    )
            if returned_fixture and result_variables:
                for assertion in ast.walk(test_node):
                    if not (
                        isinstance(assertion, ast.Call)
                        and isinstance(assertion.func, ast.Attribute)
                        and assertion.func.attr in {"assertEqual", "assertIs"}
                        and len(assertion.args) >= 2
                        and isinstance(assertion.args[0], ast.Name)
                        and assertion.args[0].id in result_variables
                    ):
                        continue
                    assertion.func.attr = "assertIs"
                    assertion.args[1] = ast.Name(
                        id=returned_fixture,
                        ctx=ast.Load(),
                    )
                    fixes.append(
                        f"{test_node.name}: asserted returned host-object identity"
                    )
        if (
            requires_existing_file
            and "failure" not in test_node.name.casefold()
        ):
            temporary_name = "temporary_source_file"
            prefix_statements.append(
                ast.Assign(
                    targets=[
                        ast.Name(id=temporary_name, ctx=ast.Store())
                    ],
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(id="tempfile", ctx=ast.Load()),
                            attr="NamedTemporaryFile",
                            ctx=ast.Load(),
                        ),
                        args=[],
                        keywords=[
                            ast.keyword(
                                arg="suffix",
                                value=ast.Constant(value=".png"),
                            )
                        ],
                    ),
                ),
            )
            prefix_statements.append(
                ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr="addCleanup",
                            ctx=ast.Load(),
                        ),
                        args=[
                            ast.Attribute(
                                value=ast.Name(
                                    id=temporary_name,
                                    ctx=ast.Load(),
                                ),
                                attr="close",
                                ctx=ast.Load(),
                            )
                        ],
                        keywords=[],
                    )
                ),
            )
            for call in ast.walk(test_node):
                if not (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id.endswith("Request")
                ):
                    continue
                for keyword in call.keywords:
                    if keyword.arg == "source_file":
                        keyword.value = ast.Attribute(
                            value=ast.Name(
                                id=temporary_name,
                                ctx=ast.Load(),
                            ),
                            attr="name",
                            ctx=ast.Load(),
                        )
                if call.args and isinstance(call.args[0], ast.Constant):
                    call.args[0] = ast.Attribute(
                        value=ast.Name(
                            id=temporary_name,
                            ctx=ast.Load(),
                        ),
                        attr="name",
                        ctx=ast.Load(),
                    )
            needs_tempfile_import = True
            fixes.append(
                f"{test_node.name}: created a real disposable input file"
            )
        if prefix_statements:
            prefix_index = (
                1
                if test_node.body
                and isinstance(test_node.body[0], ast.Expr)
                and isinstance(test_node.body[0].value, ast.Constant)
                and isinstance(test_node.body[0].value.value, str)
                else 0
            )
            test_node.body[prefix_index:prefix_index] = prefix_statements
        if configured_statements:
            first_call_index = next(
                (
                    index
                    for index, statement in enumerate(test_node.body)
                    if any(
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id in called_production
                        for node in ast.walk(statement)
                    )
                ),
                len(test_node.body),
            )
            test_node.body[first_call_index:first_call_index] = (
                configured_statements
            )
        rewritten_body: list[ast.stmt] = []
        for statement in test_node.body:
            if not (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Attribute)
                and statement.value.func.attr.startswith("assert_called")
                and isinstance(statement.value.func.value, ast.Name)
                and any(
                    isinstance(argument, ast.Lambda)
                    for argument in statement.value.args
                )
            ):
                rewritten_body.append(statement)
                continue
            mock_name = statement.value.func.value.id
            expected_arguments = [
                argument
                for argument in statement.value.args
                if not isinstance(argument, ast.Lambda)
            ]
            replacement_source = (
                f"{mock_name}.assert_called_once()\n"
                f"captured_call_args = {mock_name}.call_args.args\n"
            )
            replacement_nodes = ast.parse(replacement_source).body
            if expected_arguments:
                replacement_nodes.append(
                    ast.Expr(
                        value=ast.Call(
                            func=ast.Attribute(
                                value=ast.Name(id="self", ctx=ast.Load()),
                                attr="assertEqual",
                                ctx=ast.Load(),
                            ),
                            args=[
                                ast.Subscript(
                                    value=ast.Name(
                                        id="captured_call_args",
                                        ctx=ast.Load(),
                                    ),
                                    slice=ast.Constant(value=0),
                                    ctx=ast.Load(),
                                ),
                                expected_arguments[0],
                            ],
                            keywords=[],
                        )
                    )
                )
            replacement_nodes.append(
                ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(id="self", ctx=ast.Load()),
                            attr="assertTrue",
                            ctx=ast.Load(),
                        ),
                        args=[
                            ast.Call(
                                func=ast.Name(id="callable", ctx=ast.Load()),
                                args=[
                                    ast.Subscript(
                                        value=ast.Name(
                                            id="captured_call_args",
                                            ctx=ast.Load(),
                                        ),
                                        slice=ast.Constant(value=1),
                                        ctx=ast.Load(),
                                    )
                                ],
                                keywords=[],
                            )
                        ],
                        keywords=[],
                    )
                )
            )
            rewritten_body.extend(replacement_nodes)
            fixes.append(
                f"{test_node.name}: captured callback instead of comparing lambda"
            )
        test_node.body = rewritten_body

    if not fixes:
        return harness_source, []
    import_from = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "unittest.mock"
        ),
        None,
    )
    required_mock_imports = {
        *({"patch"} if needs_patch_import else set()),
        *({"MagicMock"} if needs_magic_mock_import else set()),
    }
    if required_mock_imports:
        if import_from is None:
            tree.body.insert(
                0,
                ast.ImportFrom(
                    module="unittest.mock",
                    names=[
                        ast.alias(name=name)
                        for name in sorted(required_mock_imports)
                    ],
                    level=0,
                ),
            )
        else:
            existing_imports = {alias.name for alias in import_from.names}
            import_from.names.extend(
                ast.alias(name=name)
                for name in sorted(required_mock_imports)
                if name not in existing_imports
            )
    if needs_tempfile_import and not any(
        isinstance(node, ast.Import)
        and any(alias.name == "tempfile" for alias in node.names)
        for node in tree.body
    ):
        tree.body.insert(
            0,
            ast.Import(names=[ast.alias(name="tempfile")]),
        )
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n", fixes
