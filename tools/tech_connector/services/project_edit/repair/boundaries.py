"""Repair boundaries in generated code."""
from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

from tech_connector.services.project_edit.repair.records import _repair_path_union_shape_contracts
from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
from tech_connector.services.project_edit.source.symbols import _parse_repair_source


def _nodes_outside_nested_functions(
    callable_node: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[ast.AST]:
    collected: list[ast.AST] = []

    def collect(node: ast.AST) -> None:
        collected.append(node)
        for child in ast.iter_child_nodes(node):
            if isinstance(
                child, (ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                continue
            collect(child)

    for statement in callable_node.body:
        if isinstance(
            statement, (ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        collect(statement)
    return collected


def _remember_if_selection_was_omitted(
    function: ast.FunctionDef | ast.AsyncFunctionDef, branch: ast.If,
) -> str:
    """Insert a collision-free flag before the selection is normalized."""
    sentinel = "_tc_include_all_selected"
    occupied = {node.id for node in ast.walk(function) if isinstance(node, ast.Name)}
    while sentinel in occupied:
        sentinel += "_"
    function.body.insert(
        function.body.index(branch),
        ast.Assign(
            targets=[ast.Name(id=sentinel, ctx=ast.Store())],
            value=ast.Compare(
                left=ast.Name(id="selected_names", ctx=ast.Load()),
                ops=[ast.Is()],
                comparators=[ast.Constant(value=None)],
            ),
        ),
    )
    return sentinel


def _repair_explicit_boundary_contracts(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Apply only AST-proven, request-approved boundary corrections."""

    generated_files, path_notes = _repair_path_union_shape_contracts(
        generated_files, errors
    )
    targets: dict[str, dict[str, set[str]]] = {}
    for error in errors:
        match = re.match(r"^(.+?\.py):([A-Za-z_]\w*): (.+)$", str(error))
        if not match:
            continue
        path, owner, detail = match.groups()
        path = re.sub(r"^(?:\[[^\]\n]+\]\s*)+", "", path)
        try:
            resolved_path = str(Path(path).resolve())
        except (OSError, ValueError):
            continue
        actions = targets.setdefault(resolved_path, {}).setdefault(owner, set())
        if "explicit empty selected_names must return" in detail:
            actions.add("empty_selection")
        if "selected_names=None is collapsed to an explicit empty selection" in detail:
            actions.add("none_empty_selection")
        if "approved unknown or disabled selected_names must raise ValueError" in detail:
            actions.add("unknown_selection")
        if "explicit selected_names is validated but does not filter the returned collection" in detail:
            actions.add("selection_filter")
        if "unsafe or blank names are silently skipped" in detail:
            actions.add("unsafe_name")
        if "rejection is missing before Path(" in detail:
            actions.add("blank_path")
        if "strip()` is unguarded" in detail:
            actions.add("unguarded_strip")
        if "virtual asset path" in detail:
            actions.add("virtual_asset_path")
        if "seen-set branch silently skips or filters a duplicate" in detail:
            actions.add("duplicate_raise")
        if "preserve the original `" in detail and "normalize a separate Path variable" in detail:
            original_name = re.search(r"preserve the original `([A-Za-z_]\w*)`", detail)
            if original_name:
                actions.add(f"preserve_original:{original_name.group(1)}")
        if "preserve original stem casing for output" in detail:
            actions.add("preserve_stem_case")
        if "isinstance(..., int) allows bool" in detail:
            actions.add("non_bool_int")
        if "frame_range tuple validation must be gated by skeletal_mesh" in detail:
            actions.add("frame_range_by_asset_type")
        if "nonblank string parameter `preset`" in detail:
            actions.add("nonblank_preset")
        if "required string discriminator" in detail:
            actions.add("string_discriminator_rejection")
        if "approved canonical JSON bytes require json.dumps" in detail:
            actions.add("canonical_json_payload")
        if "invalid record predicate silently skips rows" in detail:
            actions.add("invalid_record_rejection")
        if "calls .keys() before proving the parsed value is an object" in detail:
            actions.add("decoded_json_object")
    if not targets:
        return generated_files, path_notes

    updated = list(generated_files)
    notes: list[str] = list(path_notes)
    for file_index, (path, original, source) in enumerate(updated):
        owners = targets.get(str(Path(path).resolve()), {})
        if not owners:
            continue
        tree = _parse_repair_source(path, source)
        if tree is None:
            continue
        changed = False
        for function in tree.body:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            actions = owners.get(function.name, set())
            if "non_bool_int" in actions:
                class ExactIntegerChecks(ast.NodeTransformer):
                    changed = False

                    def visit_Call(self, node: ast.Call) -> ast.AST:
                        node = self.generic_visit(node)
                        if not (
                            isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Name)
                            and node.func.id == "isinstance"
                            and len(node.args) == 2
                            and isinstance(node.args[1], ast.Name)
                            and node.args[1].id == "int"
                        ):
                            return node
                        self.changed = True
                        return ast.Compare(
                            left=ast.Call(
                                func=ast.Name(id="type", ctx=ast.Load()),
                                args=[node.args[0]],
                                keywords=[],
                            ),
                            ops=[ast.Is()],
                            comparators=[ast.Name(id="int", ctx=ast.Load())],
                        )

                integer_checks = ExactIntegerChecks()
                integer_checks.visit(function)
                if integer_checks.changed:
                    notes.append(
                        f"{Path(path).name}:{function.name}: enforced exact "
                        "non-bool integer checks"
                    )
                    changed = True
            if "frame_range_by_asset_type" in actions:
                frame_helper = next(
                    (
                        helper for helper in ast.walk(function)
                        if isinstance(helper, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and helper is not function
                        and {"frame_range", "asset_type"}.issubset({
                            argument.arg
                            for argument in (
                                *helper.args.posonlyargs,
                                *helper.args.args,
                                *helper.args.kwonlyargs,
                            )
                        })
                    ),
                    None,
                )
                if frame_helper is not None:
                    helper_docstring = (
                        frame_helper.body[0]
                        if frame_helper.body
                        and isinstance(frame_helper.body[0], ast.Expr)
                        and isinstance(frame_helper.body[0].value, ast.Constant)
                        and isinstance(frame_helper.body[0].value.value, str)
                        else None
                    )
                    replacement = ast.parse(
                        "if asset_type == 'static_mesh':\n"
                        "    return frame_range is None\n"
                        "if asset_type != 'skeletal_mesh':\n"
                        "    return False\n"
                        "return (isinstance(frame_range, tuple) and "
                        "len(frame_range) == 2 and "
                        "type(frame_range[0]) is int and "
                        "type(frame_range[1]) is int and "
                        "frame_range[1] >= frame_range[0])\n"
                    ).body
                    frame_helper.body = [
                        *([helper_docstring] if helper_docstring is not None else []),
                        *replacement,
                    ]
                    notes.append(
                        f"{Path(path).name}:{function.name}: enforced cross-field "
                        "static and skeletal frame-range states"
                    )
                    changed = True
            if "nonblank_preset" in actions:
                docstring_offset = 1 if (
                    function.body
                    and isinstance(function.body[0], ast.Expr)
                    and isinstance(function.body[0].value, ast.Constant)
                    and isinstance(function.body[0].value.value, str)
                ) else 0
                function.body.insert(
                    docstring_offset,
                    ast.parse(
                        "if not isinstance(preset, str) or not preset.strip():\n"
                        "    raise ValueError('preset must be nonblank text')\n"
                    ).body[0],
                )
                notes.append(
                    f"{Path(path).name}:{function.name}: rejected blank preset text"
                )
                changed = True
            if "string_discriminator_rejection" in actions:
                class StringDiscriminatorRejector(ast.NodeTransformer):
                    repaired = False

                    def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
                        node = self.generic_visit(node)
                        if self.repaired or not (
                            isinstance(node, ast.If)
                            and isinstance(node.test, ast.BoolOp)
                            and isinstance(node.test.op, ast.Or)
                            and not node.orelse
                            and len(node.body) == 1
                            and isinstance(node.body[0], ast.Continue)
                        ):
                            return node
                        string_rejections = [
                            value for value in node.test.values
                            if isinstance(value, ast.UnaryOp)
                            and isinstance(value.op, ast.Not)
                            and isinstance(value.operand, ast.Call)
                            and isinstance(value.operand.func, ast.Name)
                            and value.operand.func.id == "isinstance"
                            and len(value.operand.args) == 2
                            and isinstance(value.operand.args[0], ast.Name)
                            and isinstance(value.operand.args[1], ast.Name)
                            and value.operand.args[1].id == "str"
                        ]
                        if len(string_rejections) != 1:
                            return node
                        rejection = string_rejections[0]
                        remainder = [
                            value for value in node.test.values
                            if value is not rejection
                        ]
                        if not remainder:
                            return node
                        self.repaired = True
                        filter_test = (
                            remainder[0] if len(remainder) == 1
                            else ast.BoolOp(op=ast.Or(), values=remainder)
                        )
                        return [
                            ast.If(
                                test=rejection,
                                body=[ast.Raise(
                                    exc=ast.Call(
                                        func=ast.Name(id="ValueError", ctx=ast.Load()),
                                        args=[ast.Constant(
                                            value="discriminator must be a string"
                                        )],
                                        keywords=[],
                                    ),
                                    cause=None,
                                )],
                                orelse=[],
                            ),
                            ast.If(
                                test=filter_test,
                                body=node.body,
                                orelse=[],
                            ),
                        ]

                discriminator_rejector = StringDiscriminatorRejector()
                discriminator_rejector.visit(function)
                if discriminator_rejector.repaired:
                    notes.append(
                        f"{Path(path).name}:{function.name}: separated string "
                        "type rejection from eligibility filtering"
                    )
                    changed = True
            if "canonical_json_payload" in actions:
                canonical_calls = [
                    call for call in ast.walk(function)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "json"
                    and call.func.attr == "dumps"
                    and any(
                        keyword.arg == "sort_keys"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is True
                        for keyword in call.keywords
                    )
                    and any(
                        keyword.arg == "separators"
                        for keyword in call.keywords
                    )
                ]
                serialized_payloads: dict[str, ast.expr] = {}
                for assignment in (
                    node for node in ast.walk(function)
                    if isinstance(node, ast.Assign)
                    and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and isinstance(node.value.func.value, ast.Name)
                    and node.value.func.value.id == "json"
                    and node.value.func.attr == "dumps"
                    and len(node.value.args) == 1
                    and not node.value.keywords
                ):
                    serialized_payloads[assignment.targets[0].id] = copy.deepcopy(
                        assignment.value.args[0]
                    )
                canonical_names = {
                    read.id
                    for call in canonical_calls
                    for argument in call.args
                    for read in ast.walk(argument)
                    if isinstance(read, ast.Name)
                }
                replaced_payloads: set[str] = set()
                for dictionary in (
                    node for node in ast.walk(function)
                    if isinstance(node, ast.Dict)
                    and any(
                        isinstance(key, ast.Constant) and key.value == "payload"
                        for key in node.keys
                    )
                ):
                    parent_assignment = next(
                        (
                            assignment for assignment in ast.walk(function)
                            if isinstance(assignment, ast.Assign)
                            and assignment.value is dictionary
                            and any(
                                isinstance(target, ast.Name)
                                and target.id in canonical_names
                                for target in assignment.targets
                            )
                        ),
                        None,
                    )
                    if parent_assignment is None and not any(
                        dictionary is argument
                        for call in canonical_calls
                        for argument in call.args
                    ):
                        continue
                    for value_index, key in enumerate(dictionary.keys):
                        value = dictionary.values[value_index]
                        if not (
                            isinstance(key, ast.Constant)
                            and key.value == "payload"
                            and isinstance(value, ast.Name)
                            and value.id in serialized_payloads
                        ):
                            continue
                        dictionary.values[value_index] = copy.deepcopy(
                            serialized_payloads[value.id]
                        )
                        replaced_payloads.add(value.id)
                explicit_utf8 = False
                for encode_call in (
                    node for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "encode"
                    and isinstance(node.func.value, ast.Call)
                    and node.func.value in canonical_calls
                    and not node.args
                    and not node.keywords
                ):
                    encode_call.args = [ast.Constant(value="utf-8")]
                    explicit_utf8 = True
                if replaced_payloads or explicit_utf8:
                    notes.append(
                        f"{Path(path).name}:{function.name}: normalized canonical "
                        "JSON payload and explicit UTF-8 byte encoding"
                    )
                    changed = True
            if "invalid_record_rejection" in actions:
                repaired_branch = next(
                    (
                        branch
                        for loop in ast.walk(function)
                        if isinstance(loop, (ast.For, ast.AsyncFor))
                        for branch in loop.body
                        if isinstance(branch, ast.If)
                        and isinstance(branch.test, ast.BoolOp)
                        and not branch.orelse
                        and len({
                            call.func.id
                            for call in ast.walk(branch.test)
                            if isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Name)
                            and call.func.id.startswith("is_valid_")
                        }) >= 2
                        and any(
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "append"
                            for statement in branch.body
                            for call in ast.walk(statement)
                        )
                    ),
                    None,
                )
                if repaired_branch is not None:
                    repaired_branch.orelse = [ast.Raise(
                        exc=ast.Call(
                            func=ast.Name(id="ValueError", ctx=ast.Load()),
                            args=[ast.Constant(value="invalid record")],
                            keywords=[],
                        ),
                        cause=None,
                    )]
                    notes.append(
                        f"{Path(path).name}:{function.name}: rejected records "
                        "that fail the combined validation predicate"
                    )
                    changed = True
            if "decoded_json_object" in actions:
                decoded_assignment = next(
                    (
                        assignment
                        for assignment in ast.walk(function)
                        if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                        and isinstance(assignment.value, ast.Call)
                        and isinstance(assignment.value.func, ast.Attribute)
                        and isinstance(assignment.value.func.value, ast.Name)
                        and assignment.value.func.value.id == "json"
                        and assignment.value.func.attr == "loads"
                    ),
                    None,
                )
                decoded_target = next(
                    (
                        target.id
                        for target in (
                            decoded_assignment.targets
                            if isinstance(decoded_assignment, ast.Assign)
                            else [decoded_assignment.target]
                        )
                        if isinstance(target, ast.Name)
                    ),
                    "",
                ) if decoded_assignment is not None else ""
                if decoded_target:
                    containing_index = next(
                        (
                            index for index, statement in enumerate(function.body)
                            if any(
                                node is decoded_assignment
                                for node in ast.walk(statement)
                            )
                        ),
                        -1,
                    )
                    if containing_index >= 0:
                        function.body.insert(
                            containing_index + 1,
                            ast.parse(
                                f"if not isinstance({decoded_target}, dict):\n"
                                "    raise ValueError('decoded JSON must be an object')\n"
                            ).body[0],
                        )
                        notes.append(
                            f"{Path(path).name}:{function.name}: rejected "
                            "non-object JSON before exact-key validation"
                        )
                        changed = True
            if "virtual_asset_path" in actions:
                parameters = [
                    argument.arg
                    for argument in (
                        *function.args.posonlyargs,
                        *function.args.args,
                        *function.args.kwonlyargs,
                    )
                ]
                virtual_name = next(
                    (
                        name for name in parameters
                        if name in {"destination", "unreal_folder", "virtual_path"}
                    ),
                    "",
                )
                nested = {
                    node.name: node
                    for node in function.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                normalizer = next(
                    (
                        nested[call.func.id]
                        for call in ast.walk(function)
                        if virtual_name
                        and isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id in nested
                        and any(
                            isinstance(argument, ast.Name)
                            and argument.id == virtual_name
                            for argument in call.args
                        )
                    ),
                    None,
                )
                target_name = virtual_name
                target_body = function.body
                return_normalized = False
                predicate_normalizer = bool(
                    normalizer is not None
                    and normalizer.name.startswith(("is_", "has_", "validate_"))
                )
                normalizer_returns_separator = bool(
                    normalizer is not None
                    and any(
                        isinstance(return_node, ast.Return)
                        and isinstance(return_node.value, ast.BinOp)
                        and isinstance(return_node.value.op, ast.Add)
                        and (
                            isinstance(return_node.value.left, ast.Constant)
                            and return_node.value.left.value == "/"
                            or isinstance(return_node.value.right, ast.Constant)
                            and return_node.value.right.value == "/"
                        )
                        for return_node in ast.walk(normalizer)
                    )
                )
                if normalizer is not None:
                    nested_parameters = [
                        argument.arg
                        for argument in (
                            *normalizer.args.posonlyargs,
                            *normalizer.args.args,
                            *normalizer.args.kwonlyargs,
                        )
                    ]
                    if nested_parameters:
                        target_name = nested_parameters[0]
                        target_body = normalizer.body
                        return_normalized = not predicate_normalizer
                if target_name:
                    docstring = (
                        target_body[0]
                        if target_body
                        and isinstance(target_body[0], ast.Expr)
                        and isinstance(target_body[0].value, ast.Constant)
                        and isinstance(target_body[0].value.value, str)
                        else None
                    )
                    repair_source = f"""
if not isinstance({target_name}, str):
    raise ValueError('virtual asset path must be text')
_tc_virtual_path = {target_name}[:-1] if {target_name}.endswith('/') else {target_name}
if not (_tc_virtual_path == '/Game' or _tc_virtual_path.startswith('/Game/')):
    raise ValueError('virtual asset path must start with /Game')
if any(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', segment) is None for segment in _tc_virtual_path.split('/')[2:]):
    raise ValueError('virtual asset path contains an unsafe segment')
"""
                    if predicate_normalizer:
                        repair_source = f"""
if not isinstance({target_name}, str):
    return False
_tc_virtual_path = {target_name}[:-1] if {target_name}.endswith('/') else {target_name}
return (_tc_virtual_path == '/Game' or _tc_virtual_path.startswith('/Game/')) and all(re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', segment) is not None for segment in _tc_virtual_path.split('/')[2:])
"""
                    elif return_normalized:
                        repair_source += (
                            "return _tc_virtual_path + '/'\n"
                            if normalizer_returns_separator
                            else "return _tc_virtual_path\n"
                        )
                    else:
                        repair_source += f"{target_name} = _tc_virtual_path\n"
                    replacement = ast.parse(repair_source).body
                    if normalizer is not None:
                        normalizer.body = [
                            *([docstring] if docstring is not None else []),
                            *replacement,
                        ]
                        if predicate_normalizer and virtual_name:
                            outer_docstring = (
                                function.body[0]
                                if function.body
                                and isinstance(function.body[0], ast.Expr)
                                and isinstance(function.body[0].value, ast.Constant)
                                and isinstance(function.body[0].value.value, str)
                                else None
                            )
                            insertion = 1 if outer_docstring is not None else 0
                            function.body.insert(
                                insertion,
                                ast.parse(
                                    f"{virtual_name} = {virtual_name}[:-1] if "
                                    f"{virtual_name}.endswith('/') else {virtual_name}"
                                ).body[0],
                            )
                    else:
                        insertion = 1 if docstring is not None else 0
                        function.body[insertion:insertion] = replacement
                    notes.append(
                        f"{Path(path).name}:{function.name}: normalized and "
                        "validated the virtual /Game boundary"
                    )
                    changed = True
            if "duplicate_raise" in actions:
                class DuplicateRejector(ast.NodeTransformer):
                    repaired = False

                    def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
                        node = self.generic_visit(node)
                        if self.repaired or not isinstance(node, ast.If):
                            return node
                        comparisons = [
                            comparison for comparison in ast.walk(node.test)
                            if isinstance(comparison, ast.Compare)
                            and any(isinstance(op, ast.NotIn) for op in comparison.ops)
                        ]
                        body_text = ast.unparse(ast.Module(body=node.body, type_ignores=[]))
                        if not comparisons or ".add(" not in body_text:
                            return node
                        original_body = node.body
                        for comparison in comparisons:
                            comparison.ops = [
                                ast.In() if isinstance(op, ast.NotIn) else op
                                for op in comparison.ops
                            ]
                        node.body = [ast.Raise(
                            exc=ast.Call(
                                func=ast.Name(id="ValueError", ctx=ast.Load()),
                                args=[ast.Constant(value="duplicate identity")],
                                keywords=[],
                            ),
                            cause=None,
                        )]
                        self.repaired = True
                        return [node, *original_body]

                duplicate_rejector = DuplicateRejector()
                duplicate_rejector.visit(function)
                if duplicate_rejector.repaired:
                    notes.append(
                        f"{Path(path).name}:{function.name}: changed duplicate "
                        "filtering into explicit rejection"
                    )
                    changed = True
            if "preserve_stem_case" in actions:
                for statement_list in [
                    function.body,
                    *[
                        node.body
                        for node in ast.walk(function)
                        if isinstance(node, (ast.For, ast.While, ast.If, ast.Try))
                    ],
                ]:
                    for statement_index, statement in enumerate(list(statement_list)):
                        if not (
                            isinstance(statement, ast.Assign)
                            and len(statement.targets) == 1
                            and isinstance(statement.targets[0], ast.Name)
                            and isinstance(statement.value, ast.Call)
                            and isinstance(statement.value.func, ast.Attribute)
                            and statement.value.func.attr in {"lower", "casefold"}
                            and isinstance(statement.value.func.value, ast.Attribute)
                            and statement.value.func.value.attr == "stem"
                        ):
                            continue
                        stem_name = statement.targets[0].id
                        normalized_name = f"_tc_normalized_{stem_name}"
                        statement.value = statement.value.func.value
                        statement_list.insert(
                            statement_index + 1,
                            ast.Assign(
                                targets=[ast.Name(id=normalized_name, ctx=ast.Store())],
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Name(id=stem_name, ctx=ast.Load()),
                                        attr="casefold",
                                        ctx=ast.Load(),
                                    ),
                                    args=[],
                                    keywords=[],
                                ),
                            ),
                        )
                        for comparison in ast.walk(function):
                            if not isinstance(comparison, ast.Compare):
                                continue
                            if any(
                                isinstance(read, ast.Name) and read.id == stem_name
                                for read in ast.walk(comparison.left)
                            ) and any(
                                isinstance(read, ast.Name)
                                and "seen" in read.id.casefold()
                                for value in comparison.comparators
                                for read in ast.walk(value)
                            ):
                                comparison.left = ast.Name(
                                    id=normalized_name, ctx=ast.Load()
                                )
                        for call in ast.walk(function):
                            if not (
                                isinstance(call, ast.Call)
                                and isinstance(call.func, ast.Attribute)
                                and call.func.attr == "add"
                                and isinstance(call.func.value, ast.Name)
                                and "seen" in call.func.value.id.casefold()
                                and len(call.args) == 1
                                and isinstance(call.args[0], ast.Name)
                                and call.args[0].id == stem_name
                            ):
                                continue
                            call.args[0] = ast.Name(
                                id=normalized_name, ctx=ast.Load()
                            )
                        notes.append(
                            f"{Path(path).name}:{function.name}: separated original "
                            "stem casing from its duplicate identity"
                        )
                        changed = True
                        break
                    if changed and any("stem casing" in note for note in notes[-1:]):
                        break
            preserved_names = {
                action.split(":", 1)[1]
                for action in actions
                if action.startswith("preserve_original:")
            }
            for preserved_name in preserved_names:
                callable_scopes = [
                    node
                    for node in ast.walk(function)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]
                selected_scope = next(
                    (
                        callable_node
                        for callable_node in callable_scopes
                        if any(
                            isinstance(assignment, ast.Assign)
                            and len(assignment.targets) == 1
                            and isinstance(assignment.targets[0], ast.Name)
                            and isinstance(assignment.value, ast.Call)
                            and isinstance(assignment.value.func, ast.Name)
                            and assignment.value.func.id == "Path"
                            and (
                                assignment.targets[0].id == preserved_name
                                or any(
                                    isinstance(read, ast.Name)
                                    and read.id == preserved_name
                                    for read in ast.walk(assignment.value)
                                )
                            )
                            and any(
                                isinstance(call, ast.Call)
                                and isinstance(call.func, ast.Name)
                                and call.func.id == "str"
                                and len(call.args) == 1
                                and isinstance(call.args[0], ast.Name)
                                and call.args[0].id == assignment.targets[0].id
                                for call in _nodes_outside_nested_functions(callable_node)
                            )
                            for assignment in _nodes_outside_nested_functions(callable_node)
                        )
                    ),
                    None,
                )
                if selected_scope is None:
                    continue

                class OriginalPathPreserver(ast.NodeTransformer):
                    repaired = False
                    converted_name = ""
                    in_place_parameter = False
                    original_value: ast.expr | None = None

                    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
                        return self.generic_visit(node) if node is selected_scope else node

                    def visit_AsyncFunctionDef(
                        self, node: ast.AsyncFunctionDef
                    ) -> ast.AST:
                        return self.generic_visit(node) if node is selected_scope else node

                    def visit_Assign(self, node: ast.Assign) -> ast.AST | list[ast.stmt]:
                        node = self.generic_visit(node)
                        if self.repaired or not (
                            len(node.targets) == 1
                            and isinstance(node.targets[0], ast.Name)
                            and isinstance(node.value, ast.Call)
                            and isinstance(node.value.func, ast.Name)
                            and node.value.func.id == "Path"
                            and len(node.value.args) == 1
                            and (
                                node.targets[0].id == preserved_name
                                or any(
                                    isinstance(read, ast.Name)
                                    and read.id == preserved_name
                                    for read in ast.walk(node.value.args[0])
                                )
                            )
                        ):
                            return node
                        self.converted_name = node.targets[0].id
                        selected_parameters = {
                            argument.arg
                            for argument in (
                                *selected_scope.args.posonlyargs,
                                *selected_scope.args.args,
                                *selected_scope.args.kwonlyargs,
                            )
                        }
                        self.in_place_parameter = (
                            self.converted_name == preserved_name
                            and preserved_name in selected_parameters
                        )
                        original_value = copy.deepcopy(node.value.args[0])
                        self.original_value = copy.deepcopy(original_value)
                        retained_name = f"_tc_original_{preserved_name}"
                        class OriginalReference(ast.NodeTransformer):
                            def visit_Name(self, read: ast.Name) -> ast.AST:
                                if read.id == preserved_name:
                                    read.id = retained_name
                                return read
                        node.value.args[0] = OriginalReference().visit(
                            node.value.args[0]
                        )
                        self.repaired = True
                        if self.in_place_parameter:
                            return node
                        return [
                            ast.Assign(
                                targets=[ast.Name(id=retained_name, ctx=ast.Store())],
                                value=original_value,
                            ),
                            node,
                        ]

                    def visit_Call(self, node: ast.Call) -> ast.AST:
                        node = self.generic_visit(node)
                        if (
                            self.repaired
                            and isinstance(node.func, ast.Name)
                            and node.func.id == "str"
                            and len(node.args) == 1
                            and isinstance(node.args[0], ast.Name)
                            and node.args[0].id in {preserved_name, self.converted_name}
                        ):
                            node.args[0].id = f"_tc_original_{preserved_name}"
                        return node

                preserver = OriginalPathPreserver()
                preserver.visit(selected_scope)
                if preserver.repaired:
                    # Calls visited before the assignment do not yet know that the
                    # repair applies, so normalize them in a second bounded pass.
                    retained_name = f"_tc_original_{preserved_name}"
                    if preserver.in_place_parameter:
                        parameter_owner = next(
                            (
                                callable_node
                                for callable_node in ast.walk(function)
                                if isinstance(
                                    callable_node,
                                    (ast.FunctionDef, ast.AsyncFunctionDef),
                                )
                                and preserved_name in {
                                    argument.arg
                                    for argument in (
                                        *callable_node.args.posonlyargs,
                                        *callable_node.args.args,
                                        *callable_node.args.kwonlyargs,
                                    )
                                }
                            ),
                            None,
                        )
                        if parameter_owner is not None:
                            insertion = 1 if (
                                parameter_owner.body
                                and isinstance(parameter_owner.body[0], ast.Expr)
                                and isinstance(
                                    parameter_owner.body[0].value, ast.Constant
                                )
                                and isinstance(
                                    parameter_owner.body[0].value.value, str
                                )
                            ) else 0
                            parameter_owner.body.insert(
                                insertion,
                                ast.Assign(
                                    targets=[
                                        ast.Name(
                                            id=retained_name, ctx=ast.Store()
                                        )
                                    ],
                                    value=ast.Name(
                                        id=preserved_name, ctx=ast.Load()
                                    ),
                                ),
                            )
                    for call in _nodes_outside_nested_functions(selected_scope):
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Name)
                            and call.func.id == "str"
                            and len(call.args) == 1
                            and isinstance(call.args[0], ast.Name)
                            and call.args[0].id in {preserved_name, preserver.converted_name}
                        ):
                            call.args[0].id = retained_name
                    if not preserver.in_place_parameter:
                        retained_assignment = next(
                            (
                                assignment
                                for assignment in _nodes_outside_nested_functions(selected_scope)
                                if isinstance(assignment, ast.Assign)
                                and len(assignment.targets) == 1
                                and isinstance(assignment.targets[0], ast.Name)
                                and assignment.targets[0].id == retained_name
                            ),
                            None,
                        )
                        if (
                            retained_assignment is not None
                            and preserver.original_value is not None
                        ):
                            retained_assignment.value = copy.deepcopy(
                                preserver.original_value
                            )
                    notes.append(
                        f"{Path(path).name}:{function.name}: preserved the original "
                        f"{preserved_name} value for output"
                    )
                    changed = True
            if "none_empty_selection" in actions:
                branch = next(
                    (
                        statement for statement in function.body
                        if isinstance(statement, ast.If)
                        and isinstance(statement.test, ast.Compare)
                        and isinstance(statement.test.left, ast.Name)
                        and statement.test.left.id == "selected_names"
                        and any(isinstance(op, ast.Is) for op in statement.test.ops)
                        and any(isinstance(value, ast.Constant) and value.value is None
                                for value in statement.test.comparators)
                        and len(statement.body) == 1
                        and isinstance(statement.body[0], ast.Assign)
                        and len(statement.body[0].targets) == 1
                        and isinstance(statement.body[0].targets[0], ast.Name)
                        and statement.body[0].targets[0].id == "selected_names"
                    ),
                    None,
                )
                guards = [
                    node for node in ast.walk(function)
                    if isinstance(node, ast.If)
                    and isinstance(node.test, ast.BoolOp)
                    and isinstance(node.test.op, ast.And)
                    and len(node.test.values) == 2
                    and isinstance(node.test.values[0], ast.Name)
                    and node.test.values[0].id == "selected_names"
                    and isinstance(node.test.values[1], ast.Compare)
                    and any(isinstance(op, ast.NotIn) for op in node.test.values[1].ops)
                    and any(
                        isinstance(read, ast.Name)
                        and isinstance(read.ctx, ast.Load)
                        and read.id == "selected_names"
                        for value in node.test.values[1].comparators
                        for read in ast.walk(value)
                    )
                ]
                forwards_selection = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id not in {"list", "set", "tuple", "str"}
                    and any(
                        isinstance(read, ast.Name)
                        and isinstance(read.ctx, ast.Load)
                        and read.id == "selected_names"
                        for argument in [
                            *call.args, *(keyword.value for keyword in call.keywords)
                        ]
                        for read in ast.walk(argument)
                    )
                    for call in ast.walk(function)
                )
                if branch is not None and (guards or forwards_selection):
                    branch.body[0].value = ast.Constant(value=None)
                    for guard in guards:
                        guard.test.values[0] = ast.Compare(
                            left=ast.Name(id="selected_names", ctx=ast.Load()),
                            ops=[ast.IsNot()],
                            comparators=[ast.Constant(value=None)],
                        )
                    notes.append(
                        f"{Path(path).name}:{function.name}: kept None distinct "
                        "from explicit empty selection"
                    )
                    changed = True
                elif branch is not None:
                    selection_lookups = {
                        statement.targets[0].id
                        for statement in function.body
                        if isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Name)
                        and isinstance(statement.value, (ast.DictComp, ast.SetComp, ast.ListComp))
                        and any(isinstance(node, ast.Name) and node.id == "selected_names"
                                for node in ast.walk(statement.value))
                    }
                    memberships = [
                        (loop, condition)
                        for loop in ast.walk(function)
                        if isinstance(loop, ast.For)
                        for guard in loop.body
                        if isinstance(guard, ast.If)
                        for condition in ast.walk(guard.test)
                        if isinstance(condition, ast.Compare)
                        and len(condition.ops) == 1
                        and isinstance(condition.ops[0], ast.In)
                        and len(condition.comparators) == 1
                        and isinstance(condition.comparators[0], ast.Name)
                        and condition.comparators[0].id in selection_lookups
                        and any(isinstance(node, ast.Call)
                                and isinstance(node.func, ast.Attribute)
                                and node.func.attr == "append"
                                for body in guard.body for node in ast.walk(body))
                    ]
                    if memberships:
                        sentinel = _remember_if_selection_was_omitted(function, branch)
                        class SelectionMembershipRepair(ast.NodeTransformer):
                            def visit_Compare(self, node: ast.Compare) -> ast.AST:
                                if any(node is condition for _loop, condition in memberships):
                                    return ast.BoolOp(
                                        op=ast.Or(),
                                        values=[ast.Name(id=sentinel, ctx=ast.Load()), node],
                                    )
                                return self.generic_visit(node)

                        SelectionMembershipRepair().visit(function)
                        notes.append(
                            f"{Path(path).name}:{function.name}: preserved None as "
                            "all-selected through selection lookup filtering"
                        )
                        changed = True
                    else:
                        # The same contract can be expressed as a filtered list
                        # comprehension instead of an append loop. Only touch a
                        # filter proven to read a selection-derived lookup.
                        filtered = [
                            (statement, generator)
                            for statement in function.body
                            if isinstance(statement, ast.Assign)
                            and len(statement.targets) == 1
                            and isinstance(statement.targets[0], ast.Name)
                            and isinstance(statement.value, ast.ListComp)
                            for generator in statement.value.generators
                            if len(generator.ifs) == 1
                            and any(
                                isinstance(read, ast.Name)
                                and isinstance(read.ctx, ast.Load)
                                and read.id in selection_lookups
                                for read in ast.walk(generator.ifs[0])
                            )
                        ]
                        if len(filtered) == 1:
                            sentinel = _remember_if_selection_was_omitted(function, branch)
                            generator = filtered[0][1]
                            generator.ifs[0] = ast.BoolOp(
                                op=ast.Or(),
                                values=[ast.Name(id=sentinel, ctx=ast.Load()),
                                        generator.ifs[0]],
                            )
                            notes.append(
                                f"{Path(path).name}:{function.name}: preserved None "
                                "as all-selected through comprehension filtering"
                            )
                            changed = True
            if "empty_selection" in actions:
                selected_set = next(
                    (
                        statement.targets[0].id
                        for statement in function.body
                        if isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Name)
                        and isinstance(statement.value, (ast.SetComp, ast.Call))
                        and any(
                            isinstance(node, ast.Name) and node.id == "selected_names"
                            for node in ast.walk(statement.value)
                        )
                    ),
                    "",
                )
                raise_index = next(
                    (
                        index for index, statement in enumerate(function.body)
                        if isinstance(statement, ast.If)
                        and isinstance(statement.test, ast.UnaryOp)
                        and isinstance(statement.test.op, ast.Not)
                        and isinstance(statement.test.operand, ast.Name)
                        and any(isinstance(node, ast.Raise)
                                for body in statement.body
                                for node in ast.walk(body))
                    ),
                    -1,
                )
                if selected_set and raise_index >= 0:
                    guard = ast.If(
                        test=ast.UnaryOp(
                            op=ast.Not(),
                            operand=ast.Name(id=selected_set, ctx=ast.Load()),
                        ),
                        body=[ast.Return(value=ast.Tuple(elts=[], ctx=ast.Load()))],
                        orelse=[],
                    )
                    function.body.insert(raise_index, guard)
                    notes.append(
                        f"{Path(path).name}:{function.name}: preserve explicit "
                        "empty selection before invalid-name rejection"
                    )
                    changed = True
            if "unknown_selection" in actions and any(
                    isinstance(node, ast.If)
                    and any(
                        isinstance(child, ast.Name)
                        and child.id == "selected_names"
                        for child in ast.walk(node.test)
                    )
                    and any(isinstance(child, ast.Raise)
                            for body in node.body for child in ast.walk(body))
                    for node in ast.walk(function)
                ):
                actions.discard("unknown_selection")
            if "unknown_selection" in actions:
                for return_index, statement in enumerate(function.body):
                    if not (
                        isinstance(statement, ast.Return)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id == "tuple"
                        and len(statement.value.args) == 1
                        and isinstance(statement.value.args[0], ast.Name)
                    ):
                        continue
                    collector = statement.value.args[0].id
                    has_named_rows = any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == collector
                        and call.func.attr == "append"
                        and call.args
                        and isinstance(call.args[0], ast.Dict)
                        and any(
                            isinstance(key, ast.Constant) and key.value == "name"
                            for key in call.args[0].keys
                        )
                        for call in ast.walk(function)
                    )
                    has_scalar_names = bool(
                        function.returns is not None
                        and re.search(r"\bstr\b", ast.unparse(function.returns))
                    ) and any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == collector
                        and call.func.attr == "append"
                        and len(call.args) == 1
                        and (
                            isinstance(call.args[0], ast.Name)
                            or (
                                isinstance(call.args[0], ast.Subscript)
                                and isinstance(call.args[0].slice, ast.Constant)
                                and call.args[0].slice.value == "name"
                            )
                        )
                        for call in ast.walk(function)
                    )
                    if not has_scalar_names and function.returns is not None and re.search(
                        r"\bstr\b", ast.unparse(function.returns)
                    ):
                        has_scalar_names = any(
                            isinstance(assign, ast.Assign)
                            and len(assign.targets) == 1
                            and isinstance(assign.targets[0], ast.Name)
                            and assign.targets[0].id == collector
                            and isinstance(assign.value, ast.ListComp)
                            and isinstance(assign.value.elt, ast.Name)
                            and any(generator.ifs for generator in assign.value.generators)
                            for assign in function.body
                        )
                    if not (has_named_rows or has_scalar_names):
                        continue
                    sentinel = next(
                        (
                            statement.targets[0].id
                            for statement in function.body
                            if isinstance(statement, ast.Assign)
                            and len(statement.targets) == 1
                            and isinstance(statement.targets[0], ast.Name)
                            and statement.targets[0].id.startswith("_tc_include_all_selected")
                        ),
                        "",
                    )
                    selection_guard = (
                        f"if not {sentinel}:"
                        if sentinel else "if selected_names is not None:"
                    )
                    returned_keys = (
                        f"{{row['name'].casefold() for row in {collector}}}"
                        if has_named_rows else f"{{name.casefold() for name in {collector}}}"
                    )
                    rejection = ast.parse(
                        selection_guard + "\n"
                        "    requested_keys = {name.casefold() for name in selected_names}\n"
                        f"    returned_keys = {returned_keys}\n"
                        "    if requested_keys - returned_keys:\n"
                        "        raise ValueError('unknown or disabled selection')\n"
                    ).body[0]
                    function.body.insert(return_index, rejection)
                    notes.append(
                        f"{Path(path).name}:{function.name}: rejected requested "
                        "names absent from returned enabled records"
                    )
                    changed = True
                    break
            if "selection_filter" in actions:
                return_index = next(
                    (
                        index for index, statement in enumerate(function.body)
                        if isinstance(statement, ast.Return)
                        and isinstance(statement.value, ast.Call)
                        and isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id == "tuple"
                        and len(statement.value.args) == 1
                        and isinstance(statement.value.args[0], ast.Name)
                    ),
                    -1,
                )
                if return_index >= 0:
                    collector = function.body[return_index].value.args[0].id
                    has_named_rows = any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == collector
                        and call.func.attr == "append"
                        and call.args
                        and isinstance(call.args[0], ast.Dict)
                        and any(
                            isinstance(key, ast.Constant) and key.value == "name"
                            for key in call.args[0].keys
                        )
                        for call in ast.walk(function)
                    )
                    if has_named_rows:
                        for branch in function.body[:return_index]:
                            if not (
                                isinstance(branch, ast.If)
                                and isinstance(branch.test, ast.Compare)
                                and isinstance(branch.test.left, ast.Name)
                                and branch.test.left.id == "selected_names"
                                and any(isinstance(op, ast.Is) for op in branch.test.ops)
                                and any(
                                    isinstance(value, ast.Constant) and value.value is None
                                    for value in branch.test.comparators
                                )
                                and len(branch.body) == 1
                                and isinstance(branch.body[0], ast.Assign)
                                and len(branch.body[0].targets) == 1
                                and isinstance(branch.body[0].targets[0], ast.Name)
                                and branch.body[0].targets[0].id == "selected_names"
                                and isinstance(branch.body[0].value, (ast.List, ast.Set, ast.Tuple))
                                and not branch.body[0].value.elts
                            ):
                                continue
                            branch.body[0].value = ast.Constant(value=None)
                            break
                        selection_tail = ast.parse(
                            "if selected_names is None:\n"
                            f"    return tuple({collector})\n"
                            "requested_keys = {name.casefold() for name in selected_names}\n"
                            f"return tuple(row for row in {collector} "
                            "if row['name'].casefold() in requested_keys)\n"
                        ).body
                        function.body[return_index:return_index + 1] = selection_tail
                        notes.append(
                            f"{Path(path).name}:{function.name}: filtered named "
                            "records by explicit selected_names in project order"
                        )
                        changed = True
                    elif (
                        function.returns is not None
                        and re.search(r"\bstr\b", ast.unparse(function.returns))
                        and any(
                            isinstance(assignment, ast.Assign)
                            and len(assignment.targets) == 1
                            and isinstance(assignment.targets[0], ast.Name)
                            and assignment.targets[0].id == collector
                            and isinstance(assignment.value, (ast.List, ast.ListComp))
                            for assignment in function.body
                        )
                    ):
                        # The helper returns scalar names, not dict rows. Keep
                        # None distinct from [] before the explicit filter.
                        for branch in function.body[:return_index]:
                            if (
                                isinstance(branch, ast.If)
                                and isinstance(branch.test, ast.Compare)
                                and isinstance(branch.test.left, ast.Name)
                                and branch.test.left.id == "selected_names"
                                and any(isinstance(op, ast.Is) for op in branch.test.ops)
                                and any(isinstance(value, ast.Constant) and value.value is None
                                        for value in branch.test.comparators)
                                and len(branch.body) == 1
                                and isinstance(branch.body[0], ast.Assign)
                                and len(branch.body[0].targets) == 1
                                and isinstance(branch.body[0].targets[0], ast.Name)
                                and branch.body[0].targets[0].id == "selected_names"
                                and isinstance(branch.body[0].value, (ast.List, ast.Set, ast.Tuple))
                                and not branch.body[0].value.elts
                            ):
                                branch.body[0].value = ast.Constant(value=None)
                                break
                        selection_tail = ast.parse(
                            "if selected_names is None:\n"
                            f"    return tuple({collector})\n"
                            "requested_keys = {name.casefold() for name in selected_names}\n"
                            f"return tuple(name for name in {collector} "
                            "if name.casefold() in requested_keys)\n"
                        ).body
                        function.body[return_index:return_index + 1] = selection_tail
                        notes.append(
                            f"{Path(path).name}:{function.name}: filtered scalar "
                            "names by explicit selected_names in project order"
                        )
                        changed = True
            if "unsafe_name" in actions:
                for guard in (
                    node for node in ast.walk(function)
                    if isinstance(node, ast.If)
                    and len(node.body) == 1
                    and isinstance(node.body[0], ast.Continue)
                ):
                    literals = {
                        node.value for node in ast.walk(guard.test)
                        if isinstance(node, ast.Constant)
                        and isinstance(node.value, str)
                    }
                    if {"/", "\\"} <= literals:
                        guard.body[0] = ast.Raise(
                            exc=ast.Call(
                                func=ast.Name(id="ValueError", ctx=ast.Load()),
                                args=[ast.Constant(value="unsafe or blank name")],
                                keywords=[],
                            ),
                            cause=None,
                        )
                        notes.append(
                            f"{Path(path).name}:{function.name}: rejected "
                            "unsafe or blank names"
                        )
                        changed = True
                        break
            for action in ("blank_path", "unguarded_strip"):
                if action not in actions:
                    continue
                field = "output_dir"
                if action == "unguarded_strip":
                    for statement in function.body:
                        if not isinstance(statement, ast.If):
                            continue
                        strip_calls = [
                            node for node in ast.walk(statement.test)
                            if isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "strip"
                            and isinstance(node.func.value, ast.Name)
                            and node.func.value.id == field
                        ]
                        if not strip_calls:
                            continue
                        statement.test = ast.BoolOp(
                            op=ast.And(),
                            values=[
                                ast.Call(
                                    func=ast.Name(id="isinstance", ctx=ast.Load()),
                                    args=[
                                        ast.Name(id=field, ctx=ast.Load()),
                                        ast.Name(id="str", ctx=ast.Load()),
                                    ],
                                    keywords=[],
                                ),
                                statement.test,
                            ],
                        )
                        notes.append(
                            f"{Path(path).name}:{function.name}: guard blank "
                            "string check so Path inputs remain valid"
                        )
                        changed = True
                        break
                else:
                    path_index = next(
                        (
                            index for index, statement in enumerate(function.body)
                            if any(
                                isinstance(node, ast.Call)
                                and (
                                    isinstance(node.func, ast.Name)
                                    and node.func.id == "Path"
                                    or isinstance(node.func, ast.Attribute)
                                    and isinstance(node.func.value, ast.Name)
                                    and node.func.value.id == "pathlib"
                                    and node.func.attr == "Path"
                                )
                                and node.args
                                and isinstance(node.args[0], ast.Name)
                                and node.args[0].id == field
                                for node in ast.walk(statement)
                            )
                        ),
                        -1,
                    )
                    if path_index >= 0:
                        guard = ast.parse(
                            "if isinstance(output_dir, str) and not "
                            "output_dir.strip():\n"
                            "    raise ValueError('output_dir cannot be blank')\n"
                        ).body[0]
                        function.body.insert(path_index, guard)
                        notes.append(
                            f"{Path(path).name}:{function.name}: reject blank "
                            "output_dir before Path conversion"
                        )
                        changed = True
        if changed:
            if any(
                "virtual_asset_path" in owner_actions
                for owner_actions in owners.values()
            ) and not any(
                isinstance(node, ast.Import)
                and any(alias.name == "re" for alias in node.names)
                for node in tree.body
            ):
                insertion = 1 if ast.get_docstring(tree, clean=False) else 0
                tree.body.insert(
                    insertion, ast.Import(names=[ast.alias(name="re")])
                )
            ast.fix_missing_locations(tree)
            formatted, _ = format_project_edit_generated_python(
                [(path, original, ast.unparse(tree).rstrip() + "\n")]
            )
            updated[file_index] = formatted[0]
    return updated, notes
