"""Check side effects, progress reporting, and host result handling."""
from __future__ import annotations

import ast
import re

from tech_connector.services.project_edit.source.symbols import _dotted_name
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES


def _progress_callback_contract_issues(
    tree: ast.AST,
    request_prompt: str,
) -> list[str]:
    """Validate the shared integer-step progress callback contract."""

    prompt_lower = str(request_prompt or "").lower()
    callback_requested = (
        "progress_callback" in prompt_lower
        or "progress callback" in prompt_lower
        or (
            "callback arguments" in prompt_lower
            and "integer" in prompt_lower
        )
    )
    issues: list[str] = []
    owned_functions: list[
        tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]
    ] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            owned_functions.append((node.name, node))
        elif isinstance(node, ast.ClassDef):
            owned_functions.extend(
                (f"{node.name}.{method.name}", method)
                for method in node.body
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
    for owner, function in owned_functions:
        owner_prefix = f"[scope:callable][owner:{owner}] "
        parameter_names = {
            argument.arg
            for argument in (
                list(function.args.posonlyargs)
                + list(function.args.args)
                + list(function.args.kwonlyargs)
            )
        }
        callback_names = {
            name for name in parameter_names
            if name == "progress_callback" or name.endswith("_progress_callback")
        }
        progress_bar_calls = [
            call
            for call in ast.walk(function)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr in {"setValue", "set_value"}
            and len(call.args) == 1
            and "progress" in ast.unparse(call.func.value).casefold()
        ]
        for call in progress_bar_calls:
            argument = call.args[0]
            safely_coerced = (
                isinstance(argument, ast.Call)
                and isinstance(argument.func, ast.Name)
                and argument.func.id in {"int", "round"}
            )
            contains_true_division = any(
                isinstance(node, ast.BinOp)
                and isinstance(node.op, ast.Div)
                for node in ast.walk(argument)
            )
            if contains_true_division and not safely_coerced:
                issues.append(
                    f"{owner_prefix}progress widgets must receive an integer "
                    "value; wrap division-based progress math in int() or round()"
                )
        if not callback_names:
            continue
        direct_calls = [
            call
            for call in ast.walk(function)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id in callback_names
        ]
        assertion_calls = [
            call
            for call in ast.walk(function)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id in callback_names
            and call.func.attr.startswith("assert")
        ]
        for call in direct_calls:
            first_two_are_not_float_math = all(
                not any(
                    (
                        isinstance(node, ast.Constant)
                        and isinstance(node.value, float)
                    )
                    or (
                        isinstance(node, ast.BinOp)
                        and isinstance(node.op, ast.Div)
                    )
                    for node in ast.walk(argument)
                )
                for argument in call.args[:2]
            )
            status_is_text = (
                len(call.args) >= 3
                and isinstance(call.args[2], (ast.Constant, ast.JoinedStr, ast.Name))
                and not (
                    isinstance(call.args[2], ast.Constant)
                    and not isinstance(call.args[2].value, str)
                )
            )
            if (
                len(call.args) != 3
                or call.keywords
                or not first_two_are_not_float_math
                or not status_is_text
            ):
                issues.append(
                    f"{owner_prefix}progress callbacks must use exactly "
                    "(current_int, total_int, status_str) without float math"
                )
        explicit_terminal_step_requested = bool(
            re.search(
                r"\b(?:explicit\s+)?(?:terminal|final)\s+"
                r"(?:progress\s+)?(?:callback|step|update)\b"
                r"|\bcurrent\s*==\s*total\b",
                request_prompt,
                flags=re.IGNORECASE,
            )
        )
        if explicit_terminal_step_requested and direct_calls and not any(
            len(call.args) == 3
            and ast.dump(call.args[0], include_attributes=False)
            == ast.dump(call.args[1], include_attributes=False)
            for call in direct_calls
        ):
            issues.append(
                f"{owner_prefix}progress callback sequence must emit an "
                "explicit terminal current == total step"
            )
        if callback_requested and function.name.startswith("test_"):
            if not assertion_calls or any(
                len(call.args) != 3 for call in assertion_calls
            ):
                issues.append(
                    f"{owner_prefix}requested callback proof must assert all "
                    "three callback arguments"
                )
    return sorted(set(issues))


def _requested_pre_side_effect_contract_issues(
    tree: ast.AST,
    request_prompt: str,
) -> list[str]:
    """Validate request-driven input and result guards around host side effects."""

    prompt_lower = str(request_prompt or "").casefold()
    requires_existing_file = bool(
        re.search(r"\brequir\w*\b[^\n.;]{0,80}\bexisting\b[^\n.;]{0,40}\bfile\b", prompt_lower)
    )
    requires_prevalidation = bool(
        re.search(
            r"\bvalidat\w*\b[^\n.;]{0,120}\bbefore\b[^\n.;]{0,80}\bside effect",
            prompt_lower,
        )
    )
    requires_forward_slashes = bool(
        re.search(
            r"\bnormaliz\w*\b[^\n.;]{0,100}\bforward[- ]slash",
            prompt_lower,
        )
    )
    requires_exactly_one = bool(
        re.search(r"\brequir\w*\s+exactly\s+one\b", prompt_lower)
    )
    if not any((
        requires_existing_file,
        requires_prevalidation,
        requires_forward_slashes,
        requires_exactly_one,
    )):
        return []

    request_fields: dict[str, set[str]] = {}
    for class_node in (
        node for node in tree.body if isinstance(node, ast.ClassDef)
    ):
        fields = {
            statement.target.id
            for statement in class_node.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
        }
        if fields:
            request_fields[class_node.name] = fields

    issues: list[str] = []
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    for function in functions:
        host_calls = [
            call
            for call in ast.walk(function)
            if isinstance(call, ast.Call)
            and _dotted_name(call.func).split(".", 1)[0]
            in _HOST_RUNTIME_MODULES
        ]
        if not host_calls:
            continue
        first_host_line = min(
            int(getattr(call, "lineno", 10**9)) for call in host_calls
        )
        owner_prefix = f"[scope:callable][owner:{function.name}] "
        preceding_nodes = [
            node
            for statement in function.body
            if int(getattr(statement, "lineno", 10**9)) < first_host_line
            for node in ast.walk(statement)
        ]
        if requires_existing_file:
            has_existing_file_guard = any(
                isinstance(node, ast.Call)
                and (
                    (
                        isinstance(node.func, ast.Attribute)
                        and node.func.attr in {"exists", "is_file"}
                    )
                    or _dotted_name(node.func).endswith(
                        ("os.path.exists", "os.path.isfile")
                    )
                )
                for node in preceding_nodes
            )
            if not has_existing_file_guard:
                issues.append(
                    owner_prefix
                    + "require the requested input file to exist before the "
                    "first host-runtime side effect"
                )
            if any(
                isinstance(node, ast.Call)
                and _dotted_name(node.func).endswith(
                    "EditorAssetLibrary.does_asset_exist"
                )
                and node.args
                and "file" in ast.unparse(node.args[0]).casefold()
                for node in ast.walk(function)
            ):
                issues.append(
                    owner_prefix
                    + "do not validate a filesystem source with the host asset "
                    "registry; use only the disk file guard for that input"
                )
        if requires_prevalidation:
            parameter_to_fields: dict[str, set[str]] = {}
            for argument in (
                *function.args.posonlyargs,
                *function.args.args,
                *function.args.kwonlyargs,
            ):
                if isinstance(argument.annotation, ast.Name):
                    fields = request_fields.get(argument.annotation.id)
                    if fields:
                        parameter_to_fields[argument.arg] = fields
            for parameter_name, fields in parameter_to_fields.items():
                referenced_before = {
                    node.attr
                    for node in preceding_nodes
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == parameter_name
                }
                missing_fields = sorted(fields - referenced_before)
                if missing_fields:
                    issues.append(
                        owner_prefix
                        + "validate or normalize every request field before the "
                        "first host-runtime side effect; missing: "
                        + ", ".join(missing_fields)
                    )
                boolean_fields = {
                    field
                    for field in fields
                    if field.casefold() in {"srgb", "enabled", "disabled", "checked"}
                    or field.casefold().endswith(("_flag", "_enabled"))
                }
                for field in sorted(boolean_fields):
                    field_expression = f"{parameter_name}.{field}"
                    has_boolean_validation = any(
                        isinstance(node, ast.Call)
                        and (
                            (
                                isinstance(node.func, ast.Name)
                                and node.func.id == "isinstance"
                                and len(node.args) >= 2
                                and ast.unparse(node.args[0]) == field_expression
                                and isinstance(node.args[1], ast.Name)
                                and node.args[1].id == "bool"
                            )
                            or (
                                isinstance(node.func, ast.Name)
                                and node.func.id == "bool"
                                and node.args
                                and ast.unparse(node.args[0]) == field_expression
                            )
                        )
                        for node in preceding_nodes
                    )
                    if not has_boolean_validation:
                        issues.append(
                            owner_prefix
                            + f"validate or normalize boolean request field "
                            f"{field_expression} before the first host-runtime "
                            "side effect"
                        )
            callback_parameters = {
                argument.arg
                for argument in (
                    *function.args.posonlyargs,
                    *function.args.args,
                    *function.args.kwonlyargs,
                )
                if "callback" in argument.arg.casefold()
            }
            referenced_names = {
                node.id
                for node in preceding_nodes
                if isinstance(node, ast.Name)
            }
            missing_callbacks = sorted(
                callback_parameters - referenced_names
            )
            if missing_callbacks:
                issues.append(
                    owner_prefix
                    + "validate optional callback inputs before the first "
                    "host-runtime side effect; missing: "
                    + ", ".join(missing_callbacks)
                )
        if requires_forward_slashes:
            normalized_names: set[str] = set()
            for assignment in (
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
            ):
                valid_replace = any(
                    isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and child.func.attr == "replace"
                    and len(child.args) >= 2
                    and isinstance(child.args[0], ast.Constant)
                    and child.args[0].value == "\\"
                    and isinstance(child.args[1], ast.Constant)
                    and child.args[1].value == "/"
                    for child in ast.walk(assignment.value)
                )
                if valid_replace:
                    normalized_names.add(assignment.targets[0].id)
            host_path_assignments = [
                assignment
                for assignment in ast.walk(function)
                if isinstance(assignment, ast.Assign)
                and any(
                    isinstance(target, ast.Attribute)
                    and target.attr.casefold().endswith("_path")
                    for target in assignment.targets
                )
            ]
            for assignment in host_path_assignments:
                assigned_names = {
                    node.id
                    for node in ast.walk(assignment.value)
                    if isinstance(node, ast.Name)
                }
                inline_normalization = any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "replace"
                    and len(node.args) >= 2
                    and isinstance(node.args[0], ast.Constant)
                    and node.args[0].value == "\\"
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value == "/"
                    for node in ast.walk(assignment.value)
                )
                if not inline_normalization and not (
                    assigned_names & normalized_names
                ):
                    target_names = ", ".join(
                        ast.unparse(target)
                        for target in assignment.targets
                    )
                    issues.append(
                        owner_prefix
                        + f"normalize the value assigned to {target_names} with "
                        '.replace("\\\\", "/") before passing it to the host'
                    )
            if (
                re.search(r"\b(?:host|unreal)\s+package\s+paths?\b", prompt_lower)
                and any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"exists", "is_dir", "is_file"}
                    and "destination" in ast.unparse(node.func.value).casefold()
                    for node in preceding_nodes
                )
            ):
                issues.append(
                    owner_prefix
                    + "host package paths must not be validated as filesystem "
                    "directories; validate their string/package form instead"
                )
        if requires_exactly_one:
            import_execution_lines = [
                int(getattr(call, "lineno", 10**9))
                for call in ast.walk(function)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "import_asset_tasks"
            ]
            if import_execution_lines and any(
                isinstance(node, ast.Attribute)
                and node.attr == "imported_object_paths"
                and int(getattr(node, "lineno", 10**9))
                < min(import_execution_lines)
                for node in ast.walk(function)
            ):
                issues.append(
                    owner_prefix
                    + "read imported object paths only after host import execution"
                )
            path_collection_names = {
                target.id
                for assignment in ast.walk(function)
                if isinstance(assignment, ast.Assign)
                and len(assignment.targets) == 1
                and isinstance(assignment.targets[0], ast.Name)
                and any(
                    isinstance(child, ast.Attribute)
                    and "path" in child.attr.casefold()
                    for child in ast.walk(assignment.value)
                )
                for target in assignment.targets
            }
            exact_count_guard = any(
                isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Call)
                and isinstance(node.left.func, ast.Name)
                and node.left.func.id == "len"
                and len(node.left.args) == 1
                and (
                    any(
                        isinstance(child, ast.Attribute)
                        and "path" in child.attr.casefold()
                        for child in ast.walk(node.left.args[0])
                    )
                    or (
                        isinstance(node.left.args[0], ast.Name)
                        and node.left.args[0].id in path_collection_names
                    )
                )
                and any(
                    isinstance(comparator, ast.Constant)
                    and comparator.value == 1
                    for comparator in node.comparators
                )
                for node in ast.walk(function)
            )
            if not exact_count_guard:
                issues.append(
                    owner_prefix
                    + "enforce the requested exactly-one returned path contract "
                    "with an explicit len(... ) comparison to 1"
                )
    return sorted(set(issues))


def _host_result_and_redundant_guard_issues(
    tree: ast.AST,
    request_prompt: str,
) -> list[str]:
    """Require checked host load/save results and reject impossible guards."""

    prompt_lower = str(request_prompt or "").casefold()
    checks_loads = bool(
        re.search(r"\bload(?:s|ed|ing)?\b", prompt_lower)
    )
    checks_saves = bool(
        re.search(r"\bsav(?:e|es|ed|ing)\b", prompt_lower)
    )
    issues: list[str] = []
    functions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]

    explicit_save_paths = list(dict.fromkeys(
        path
        for path in re.findall(
            r"\b((?:unreal|maya(?:\.cmds)?|cmds|bpy|pyfbsdk)"
            r"(?:\.[A-Za-z_][A-Za-z0-9_]*)+)\s*\(",
            str(request_prompt or ""),
        )
        if path.rsplit(".", 1)[-1].casefold().startswith("save")
    ))
    generated_calls = [
        (
            function,
            _dotted_name(call.func, direct=True),
        )
        for function in functions
        for call in ast.walk(function)
        if isinstance(call, ast.Call)
    ]
    for expected_path in explicit_save_paths:
        expected_suffix = ".".join(expected_path.split(".")[-2:]).casefold()
        if any(
            actual_path.casefold() == expected_path.casefold()
            or actual_path.casefold().endswith("." + expected_suffix)
            or actual_path.casefold() == expected_suffix
            for _function, actual_path in generated_calls
            if actual_path
        ):
            continue
        ranked_owners: list[tuple[int, str]] = []
        for function in functions:
            score = 0
            for call in (
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
            ):
                path = _dotted_name(call.func, direct=True).casefold()
                leaf = path.rsplit(".", 1)[-1]
                if path.startswith(
                    ("unreal.", "maya.", "cmds.", "bpy.", "pyfbsdk.")
                ):
                    score += 2
                if leaf.startswith(("load", "create", "import", "set_")):
                    score += 3
                if leaf in {"set_editor_property", "modify"}:
                    score += 4
            if function.name == "__init__":
                score -= 3
            ranked_owners.append((score, function.name))
        owner = (
            max(ranked_owners, key=lambda item: item[0])[1]
            if ranked_owners
            else "<module>"
        )
        scope = "callable" if owner != "<module>" else "module"
        issues.append(
            f"[scope:{scope}][owner:{owner}] perform requested host save "
            f"operation `{expected_path}` before returning and check its "
            "boolean result"
        )

    for function in functions:
        owner_prefix = f"[scope:callable][owner:{function.name}] "
        parent_by_id = {
            id(child): parent
            for parent in ast.walk(function)
            for child in ast.iter_child_nodes(parent)
        }
        bool_locals = {
            target.id
            for assignment in ast.walk(function)
            if isinstance(assignment, ast.Assign)
            and isinstance(assignment.value, ast.Call)
            and isinstance(assignment.value.func, ast.Name)
            and assignment.value.func.id == "bool"
            for target in assignment.targets
            if isinstance(target, ast.Name)
        }
        for statement in ast.walk(function):
            if (
                isinstance(statement, ast.If)
                and isinstance(statement.test, ast.Attribute)
                and any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "set_editor_property"
                    and len(call.args) >= 2
                    and isinstance(call.args[1], ast.Constant)
                    and isinstance(call.args[1].value, bool)
                    for call in ast.walk(statement)
                )
            ):
                issues.append(
                    owner_prefix
                    + "set the requested boolean editor property "
                    "unconditionally from the request field so False is applied"
                )
        for guard in (
            node for node in ast.walk(function) if isinstance(node, ast.If)
        ):
            guard_text = ast.unparse(guard.test)
            for local_name in bool_locals:
                if re.search(
                    rf"\b{re.escape(local_name)}\s+is\s+not\s+None\b",
                    guard_text,
                ):
                    issues.append(
                        owner_prefix
                        + f"remove the redundant `{local_name} is not None` "
                        "guard because bool normalization cannot produce None"
                    )

        for assignment in (
            node for node in ast.walk(function) if isinstance(node, ast.Assign)
        ):
            if not (
                checks_loads
                and len(assignment.targets) == 1
                and isinstance(assignment.targets[0], ast.Name)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Attribute)
                and (
                    assignment.value.func.attr == "load"
                    or assignment.value.func.attr.startswith("load_")
                )
            ):
                continue
            loaded_name = assignment.targets[0].id
            guarded = any(
                isinstance(candidate, ast.If)
                and int(getattr(candidate, "lineno", 0))
                > int(getattr(assignment, "lineno", 0))
                and re.search(
                    rf"(?:not\s+{re.escape(loaded_name)}\b|"
                    rf"\b{re.escape(loaded_name)}\s+is\s+None\b)",
                    ast.unparse(candidate.test),
                )
                and any(isinstance(child, ast.Raise) for child in ast.walk(candidate))
                for candidate in ast.walk(function)
            )
            if not guarded:
                issues.append(
                    owner_prefix
                    + f"explicitly reject a failed host load when "
                    f"`{loaded_name}` is None before using or returning it"
                )

        if checks_saves:
            for call in (
                node
                for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and (
                    node.func.attr == "save"
                    or node.func.attr.startswith("save_")
                )
            ):
                parent = parent_by_id.get(id(call))
                checked_inline = isinstance(parent, (ast.UnaryOp, ast.If))
                assigned_name = ""
                if isinstance(parent, ast.Assign) and len(parent.targets) == 1:
                    target = parent.targets[0]
                    if isinstance(target, ast.Name):
                        assigned_name = target.id
                checked_assignment = bool(
                    assigned_name
                    and any(
                        isinstance(candidate, ast.If)
                        and int(getattr(candidate, "lineno", 0))
                        > int(getattr(parent, "lineno", 0))
                        and assigned_name in ast.unparse(candidate.test)
                        and any(
                            isinstance(child, ast.Raise)
                            for child in ast.walk(candidate)
                        )
                        for candidate in ast.walk(function)
                    )
                )
                if not checked_inline and not checked_assignment:
                    issues.append(
                        owner_prefix
                        + f"check the boolean result of `{call.func.attr}` and "
                        "raise an actionable error when saving fails"
                    )
    return sorted(set(issues))


def _qt_progress_surface_issues(
    tree: ast.AST,
    request_prompt: str,
    path: str = "",
) -> list[str]:
    """Require UI callbacks to expose current, total, and status values."""

    prompt_lower = str(request_prompt or "").casefold()
    qt_module = any(
        (
            isinstance(node, ast.ImportFrom)
            and str(node.module or "").startswith(
                ("PySide", "PyQt", "custom_qt")
            )
        )
        or (
            isinstance(node, ast.Import)
            and any(
                alias.name.startswith(("PySide", "PyQt", "custom_qt"))
                for alias in node.names
            )
        )
        for node in getattr(tree, "body", [])
    )
    if (
        "progress" not in prompt_lower
        or "callback" not in prompt_lower
        or not re.search(r"\b(?:qt|pyside|pyqt|widget|dialog)\b", prompt_lower)
        or not qt_module
    ):
        return []
    issues: list[str] = []
    callback_names: set[str] = set()
    callback_lambda_ids: set[int] = set()
    for call in (
        node for node in ast.walk(tree) if isinstance(node, ast.Call)
    ):
        arguments = [
            (argument, "")
            for argument in call.args
        ] + [
            (keyword.value, str(keyword.arg or ""))
            for keyword in call.keywords
        ]
        for argument, keyword_name in arguments:
            argument_name = (
                argument.id
                if isinstance(argument, ast.Name)
                else argument.attr
                if isinstance(argument, ast.Attribute)
                else ""
            )
            if "progress" not in (
                keyword_name.casefold() + " " + argument_name.casefold()
            ):
                continue
            if isinstance(argument, (ast.Name, ast.Attribute)):
                callback_names.add(argument_name)
            elif isinstance(argument, ast.Lambda):
                callback_lambda_ids.add(id(argument))
    callback_nodes = [
        node
        for node in ast.walk(tree)
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in callback_names
        )
        or (isinstance(node, ast.Lambda) and id(node) in callback_lambda_ids)
    ]
    for callback in callback_nodes:
        parameter_offset = (
            1
            if isinstance(callback, (ast.FunctionDef, ast.AsyncFunctionDef))
            and callback.args.args
            and callback.args.args[0].arg in {"self", "cls"}
            else 0
        )
        parameters = [
            argument.arg
            for argument in callback.args.args[
                parameter_offset:parameter_offset + 3
            ]
        ]
        invalid_arity = len(parameters) != 3
        callback_text = ast.unparse(callback)
        missing_parameters = [
            parameter
            for parameter in parameters
            if len(re.findall(rf"\b{re.escape(parameter)}\b", callback_text)) < 2
        ]
        required_methods = {"setRange", "setValue", "setText"}
        called_methods = {
            call.func.attr
            for call in ast.walk(callback)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
        }
        missing_methods = sorted(required_methods - called_methods)
        if invalid_arity or missing_parameters or missing_methods:
            details: list[str] = []
            if invalid_arity:
                details.append(
                    "callback must accept current, total, and message"
                )
            if missing_parameters:
                details.append(
                    "unused callback values: " + ", ".join(missing_parameters)
                )
            if missing_methods:
                details.append(
                    "missing visible updates: " + ", ".join(missing_methods)
                )
            issues.append(
                f"[scope:callable][owner:{callback.name if isinstance(callback, (ast.FunctionDef, ast.AsyncFunctionDef)) else '<lambda>'}] "
                "replace the UI progress callback with a callback that sets "
                "range from total, value from current, and status text from "
                "message; " + "; ".join(details)
            )
    return sorted(set(issues))
