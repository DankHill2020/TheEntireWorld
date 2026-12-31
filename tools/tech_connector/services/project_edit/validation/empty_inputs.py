"""Check how generated code handles empty selections, paths and other boundary cases."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Mapping


def find_mishandled_empty_inputs(
    implementation_plan: Mapping[str, Any],
    trees: Mapping[str, ast.Module],
) -> list[str]:
    """Catch direct empty-selection and blank-path contradictions in owner code."""

    gaps: list[str] = []
    none_all_helpers = {
        str(chunk.get("owner") or "")
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        and chunk.get("kind") == "function"
        and re.search(
            r"(?:selected_names\s*=\s*none|none selection)\s+"
            r"(?:exports?|includes?|returns?)\s+all",
            " ".join(
                str(row.get("text") or row.get("requirement") or "")
                if isinstance(row, Mapping) else str(row)
                for row in chunk.get("requirements") or []
            ).casefold(),
        )
    }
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
        ).casefold()
        parameters = {
            arg.arg for arg in [
                *function.args.posonlyargs, *function.args.args,
                *function.args.kwonlyargs,
            ]
        }
        safe_ascii_name_required = (
            "[a-za-z_][a-za-z0-9_]*" in requirements
        )
        if "type hints" in requirements:
            untyped_parameters = [
                argument.arg
                for argument in (
                    *function.args.posonlyargs,
                    *function.args.args,
                    *function.args.kwonlyargs,
                )
                if argument.arg not in {"self", "cls"}
                and argument.annotation is None
            ]
            missing_annotations = [*untyped_parameters]
            if function.returns is None:
                missing_annotations.append("return")
            if missing_annotations:
                gaps.append(
                    f"{path}:{owner}: public callable requires concrete type hints "
                    "for every parameter and its return; missing: "
                    + ", ".join(missing_annotations)
                    + "."
                )
        virtual_path_parameters = {
            parameter
            for parameter in parameters
            if parameter in {"destination", "unreal_folder", "virtual_path"}
        }
        if "/game" in requirements and virtual_path_parameters:
            function_text = ast.unparse(function)
            split_absolute_path = re.search(
                r"\b([A-Za-z_]\w*)\s*=\s*[A-Za-z_]\w*"
                r"(?:\.rstrip\(['\"]/[\'\"]\))?"
                r"\.split\(['\"]/[\'\"]\)",
                function_text,
            )
            if split_absolute_path and re.search(
                rf"\b{re.escape(split_absolute_path.group(1))}\[0\]"
                r"\s*(?:!=|==)\s*['\"]Game['\"]",
                function_text,
            ):
                gaps.append(
                    f"{path}:{owner}: virtual asset path `/Game` is absolute; "
                    "splitting it on '/' yields a leading empty component, so "
                    "index zero cannot be compared directly with 'Game'."
                )
            if ".rstrip('')" in function_text or '.rstrip("")' in function_text:
                gaps.append(
                    f"{path}:{owner}: virtual asset path normalization calls "
                    "rstrip with an empty character set, which raises instead of "
                    "accepting `/Game` and one trailing slash."
                )
            if (
                "trailing slash" in requirements
                and re.search(
                    r"\b[A-Za-z_]\w*\.split\(['\"]/[\'\"]\)\[1:\]",
                    function_text,
                )
                and not re.search(
                    r"\b[A-Za-z_]\w*\.rstrip\(['\"]/[\'\"]\)"
                    r"\.split\(['\"]/[\'\"]\)",
                    function_text,
                )
            ):
                gaps.append(
                    f"{path}:{owner}: virtual asset path normalization validates "
                    "the empty component produced by an approved trailing slash "
                    "instead of removing exactly one trailing separator first."
                )
            validates_virtual_parameter = any(
                any(
                    isinstance(read, ast.Name)
                    and read.id in virtual_path_parameters
                    for read in ast.walk(branch.test)
                )
                for branch in ast.walk(function)
                if isinstance(branch, ast.If)
            )
            if not validates_virtual_parameter:
                local_helpers = {
                    node.name: node
                    for node in function.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                for call in ast.walk(function):
                    if not (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id in local_helpers
                    ):
                        continue
                    helper = local_helpers[call.func.id]
                    helper_parameters = [
                        *helper.args.posonlyargs,
                        *helper.args.args,
                        *helper.args.kwonlyargs,
                    ]
                    forwarded = {
                        helper_parameters[index].arg
                        for index, argument in enumerate(call.args)
                        if index < len(helper_parameters)
                        and isinstance(argument, ast.Name)
                        and argument.id in virtual_path_parameters
                    }
                    if forwarded and any(
                        any(
                            isinstance(read, ast.Name)
                            and read.id in forwarded
                            for read in ast.walk(branch.test)
                        )
                        for branch in ast.walk(helper)
                        if isinstance(branch, ast.If)
                    ):
                        validates_virtual_parameter = True
                        break
            if not validates_virtual_parameter:
                virtual_names = ", ".join(
                    f"`{name}`" for name in sorted(virtual_path_parameters)
                )
                gaps.append(
                    f"{path}:{owner}: virtual asset path parameter {virtual_names} must be "
                    "validated as raw `/Game` slash-delimited text before it is "
                    "joined into output paths."
                )
        if safe_ascii_name_required:
            exact_pattern_present = any(
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "[A-Za-z_]" in node.value
                and "[A-Za-z0-9_]*" in node.value
                for node in ast.walk(function)
            )
            if not exact_pattern_present:
                gaps.append(
                    f"{path}:{owner}: approved safe names and virtual-path "
                    "segments require a full-string ASCII match for "
                    "[A-Za-z_][A-Za-z0-9_]*; generic isidentifier, isalnum, "
                    "or broad path regexes accept a different language."
                )
        if (
            "duplicate" in requirements
            and re.search(
                r"\breject(?:ed|s|ing)?\b[^.!?]{0,120}\bduplicates?\b"
                r"|\bduplicates?\b[^.!?]{0,120}\b(?:raise|error|valueerror)\b",
                requirements,
            )
            and any(token in requirements for token in ("stem", "name", "target"))
        ):
            for branch in (
                node for node in ast.walk(function) if isinstance(node, ast.If)
            ):
                test_text = ast.unparse(branch.test).casefold()
                if "seen" not in test_text or not any(
                    isinstance(op, (ast.In, ast.NotIn))
                    for comparison in ast.walk(branch.test)
                    if isinstance(comparison, ast.Compare)
                    for op in comparison.ops
                ):
                    continue
                branch_raises = any(
                    isinstance(node, ast.Raise)
                    for node in ast.walk(branch)
                )
                if not branch_raises:
                    gaps.append(
                        f"{path}:{owner}: approved duplicate identities must "
                        "raise; the seen-set branch silently skips or filters a "
                        "duplicate instead of rejecting it."
                    )
                    break
            lowercased_stems = {
                target.id
                for assignment in ast.walk(function)
                if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                for target in (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                if isinstance(target, ast.Name)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Attribute)
                and assignment.value.func.attr in {"lower", "casefold"}
                and isinstance(assignment.value.func.value, ast.Attribute)
                and assignment.value.func.value.attr == "stem"
            }
            for stem_name in sorted(lowercased_stems):
                if any(
                    isinstance(mapping, ast.Dict)
                    and any(
                        isinstance(key, ast.Constant)
                        and key.value in {"asset_name", "unreal_path"}
                        and any(
                            isinstance(read, ast.Name) and read.id == stem_name
                            for read in ast.walk(value)
                        )
                        for key, value in zip(mapping.keys, mapping.values)
                    )
                    for mapping in ast.walk(function)
                ):
                    gaps.append(
                        f"{path}:{owner}: preserve original stem casing for output; "
                        "use a separate normalized identity for duplicate checks."
                    )
                    break
        if re.search(r"\bintegers?\s+excluding\s+bool\b", requirements):
            bound = re.search(
                r"\b([a-z_]\w*)\s*(?:<=|>=|<|>)\s*([a-z_]\w*)\b",
                requirements,
            )
            for field in dict.fromkeys(bound.groups() if bound else ()):
                def reads_field(node: ast.expr) -> bool:
                    return (
                        isinstance(node, ast.Name) and node.id == field
                    ) or (
                        isinstance(node, ast.Subscript)
                        and isinstance(node.slice, ast.Constant)
                        and node.slice.value == field
                    )

                broad_int_checks = [
                    call for call in ast.walk(function)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "isinstance"
                    and len(call.args) == 2
                    and reads_field(call.args[0])
                    and isinstance(call.args[1], ast.Name)
                    and call.args[1].id == "int"
                ]
                rejects_bool = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "isinstance"
                    and len(call.args) == 2
                    and reads_field(call.args[0])
                    and isinstance(call.args[1], ast.Name)
                    and call.args[1].id == "bool"
                    for call in ast.walk(function)
                )
                if broad_int_checks and not rejects_bool:
                    gaps.append(
                        f"{path}:{owner}: field `{field}` requires a non-bool "
                        "integer, but isinstance(..., int) allows bool."
                    )
            for call in (
                node for node in ast.walk(function)
                if not bound
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance"
                and len(node.args) == 2
                and isinstance(node.args[0], ast.Name)
                and isinstance(node.args[1], ast.Name)
                and node.args[1].id == "int"
            ):
                field = call.args[0].id
                exact_type_check = any(
                    isinstance(compare, ast.Compare)
                    and isinstance(compare.left, ast.Call)
                    and isinstance(compare.left.func, ast.Name)
                    and compare.left.func.id == "type"
                    and len(compare.left.args) == 1
                    and isinstance(compare.left.args[0], ast.Name)
                    and compare.left.args[0].id == field
                    and any(
                        isinstance(value, ast.Name) and value.id == "int"
                        for value in compare.comparators
                    )
                    for compare in ast.walk(function)
                )
                explicit_bool_rejection = any(
                    isinstance(bool_call, ast.Call)
                    and isinstance(bool_call.func, ast.Name)
                    and bool_call.func.id == "isinstance"
                    and len(bool_call.args) == 2
                    and isinstance(bool_call.args[0], ast.Name)
                    and bool_call.args[0].id == field
                    and isinstance(bool_call.args[1], ast.Name)
                    and bool_call.args[1].id == "bool"
                    for bool_call in ast.walk(function)
                )
                if not exact_type_check and not explicit_bool_rejection:
                    gaps.append(
                        f"{path}:{owner}: field `{field}` requires a non-bool "
                        "integer, but isinstance(..., int) allows bool."
                    )
        if all(
            marker in requirements
            for marker in ("static_mesh", "skeletal_mesh", "frame_range")
        ) and "none for static" in requirements:
            frame_helpers = [
                helper
                for helper in ast.walk(function)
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
            ]
            for helper in frame_helpers:
                tuple_branches = [
                    branch for branch in ast.walk(helper)
                    if isinstance(branch, ast.If)
                    and any(
                        isinstance(read, ast.Name) and read.id == "frame_range"
                        for read in ast.walk(branch.test)
                    )
                    and any(
                        isinstance(read, ast.Name) and read.id == "tuple"
                        for read in ast.walk(branch.test)
                    )
                ]
                if tuple_branches and not all(
                    any(
                        isinstance(value, ast.Constant)
                        and value.value == "skeletal_mesh"
                        for value in ast.walk(branch.test)
                    )
                    for branch in tuple_branches
                ):
                    gaps.append(
                        f"{path}:{owner}: frame_range tuple validation must be "
                        "gated by skeletal_mesh; static_mesh accepts only None."
                    )
                    break
        if (
            "preset" in parameters
            and re.search(r"\bpreset\b[^.!?]{0,80}\bnonblank string\b", requirements)
            and not any(
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "strip"
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "preset"
                for call in ast.walk(function)
            )
        ):
            gaps.append(
                f"{path}:{owner}: nonblank string parameter `preset` must reject "
                "whitespace-only text with strip()."
            )
        if re.search(
            r"(?:require\s+type\s+to\s+be|type\s+must\s+be)\s+(?:a\s+)?string",
            requirements,
        ):
            for branch in (
                node for node in ast.walk(function)
                if isinstance(node, ast.If)
                and isinstance(node.test, ast.BoolOp)
                and isinstance(node.test.op, ast.Or)
                and not node.orelse
                and len(node.body) == 1
                and isinstance(node.body[0], ast.Continue)
            ):
                string_rejections = [
                    value for value in branch.test.values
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
                if len(string_rejections) != 1 or len(branch.test.values) < 2:
                    continue
                field = string_rejections[0].operand.args[0].id
                if not any(
                    isinstance(value, ast.Compare)
                    and any(
                        isinstance(read, ast.Name) and read.id == field
                        for read in ast.walk(value.left)
                    )
                    and any(
                        isinstance(constant, ast.Constant)
                        and isinstance(constant.value, str)
                        for comparator in value.comparators
                        for constant in ast.walk(comparator)
                    )
                    for value in branch.test.values
                    if value is not string_rejections[0]
                ):
                    continue
                gaps.append(
                    f"{path}:{owner}: required string discriminator `{field}` "
                    "is combined with an eligibility comparison and silently "
                    "continued; reject the non-string branch before filtering "
                    "unsupported string values."
                )
                break
        if re.search(r"\breject invalid records?\b", requirements):
            for loop in (
                node for node in ast.walk(function)
                if isinstance(node, (ast.For, ast.AsyncFor))
            ):
                for branch in (
                    node for node in loop.body
                    if isinstance(node, ast.If)
                    and isinstance(node.test, ast.BoolOp)
                    and not node.orelse
                ):
                    validators = {
                        call.func.id
                        for call in ast.walk(branch.test)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id.startswith("is_valid_")
                    }
                    appends_result = any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "append"
                        for statement in branch.body
                        for call in ast.walk(statement)
                    )
                    if len(validators) >= 2 and appends_result:
                        gaps.append(
                            f"{path}:{owner}: invalid record predicate silently "
                            "skips rows when a combined is_valid_* check is false; "
                            "the approved contract requires invalid records to "
                            "raise ValueError."
                        )
                        break
                else:
                    continue
                break
        if re.search(r"json object has exactly", requirements):
            decoded_names = {
                target.id
                for assignment in ast.walk(function)
                if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Attribute)
                and isinstance(assignment.value.func.value, ast.Name)
                and assignment.value.func.value.id == "json"
                and assignment.value.func.attr == "loads"
                for target in (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                if isinstance(target, ast.Name)
            }
            for decoded_name in decoded_names:
                keys_calls = [
                    call for call in ast.walk(function)
                    if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "keys"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == decoded_name
                ]
                dict_guard = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "isinstance"
                    and len(call.args) == 2
                    and isinstance(call.args[0], ast.Name)
                    and call.args[0].id == decoded_name
                    and isinstance(call.args[1], ast.Name)
                    and call.args[1].id == "dict"
                    for call in ast.walk(function)
                )
                if keys_calls and not dict_guard:
                    gaps.append(
                        f"{path}:{owner}: decoded JSON `{decoded_name}` calls "
                        ".keys() before proving the parsed value is an object; "
                        "reject non-dict JSON before exact-key validation."
                    )
                    break
        if "deduplicat" in requirements and "case-insensitiv" in requirements:
            for comparison in (
                node for node in ast.walk(function)
                if isinstance(node, ast.Compare)
                and isinstance(node.left, ast.Call)
                and isinstance(node.left.func, ast.Attribute)
                and node.left.func.attr == "casefold"
                and isinstance(node.left.func.value, ast.Name)
                and len(node.comparators) == 1
                and isinstance(node.comparators[0], ast.Name)
                and any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops)
            ):
                name = comparison.left.func.value.id
                seen = comparison.comparators[0].id
                if any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "add"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == seen
                    and len(call.args) == 1
                    and isinstance(call.args[0], ast.Name)
                    and call.args[0].id == name
                    for call in ast.walk(function)
                ):
                    gaps.append(
                        f"{path}:{owner}: casefold dedup key for `{seen}` is "
                        f"checked but raw `{name}` is added; add the casefolded key."
                    )
                    break
        forwards_to_default_all_helper = any(
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Name)
            and call.func.id in none_all_helpers - {owner}
            and any(
                isinstance(read, ast.Name)
                and isinstance(read.ctx, ast.Load)
                and read.id == "selected_names"
                for argument in [*call.args, *(keyword.value for keyword in call.keywords)]
                for read in ast.walk(argument)
            )
            for call in ast.walk(function)
        )
        if (
            "selected_names" in parameters
            and (
                forwards_to_default_all_helper
                or (
                    re.search(
                        r"(?:selected_names\s*=\s*none|none selection)\s+"
                        r"(?:exports?|includes?|returns?)\s+all", requirements,
                    )
                    and re.search(
                        r"(?:explicit\s+)?empty selection\s+"
                        r"(?:exports?\s+nothing|returns?\s+(?:an\s+)?empty)",
                        requirements,
                    )
                )
            )
        ):
            for statement_index, statement in enumerate(function.body):
                if not (
                    isinstance(statement, ast.If)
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
                    and (
                        isinstance(statement.body[0].value, (ast.List, ast.Set, ast.Tuple))
                        and not statement.body[0].value.elts
                        or isinstance(statement.body[0].value, ast.Call)
                        and isinstance(statement.body[0].value.func, ast.Name)
                        and statement.body[0].value.func.id in {"list", "set", "tuple"}
                        and not statement.body[0].value.args
                        and not statement.body[0].value.keywords
                    )
                ):
                    continue
                # Normalizing the parameter to [] is valid when an earlier
                # boolean sentinel still carries the None-means-all state into
                # the final selection predicate.
                all_mode_names = {
                    target.id
                    for prior in function.body[:statement_index]
                    if isinstance(prior, ast.Assign)
                    and isinstance(prior.value, ast.Compare)
                    and isinstance(prior.value.left, ast.Name)
                    and prior.value.left.id == "selected_names"
                    and any(isinstance(op, ast.Is) for op in prior.value.ops)
                    and any(
                        isinstance(value, ast.Constant) and value.value is None
                        for value in prior.value.comparators
                    )
                    for target in prior.targets
                    if isinstance(target, ast.Name)
                }
                if any(
                    isinstance(predicate, ast.BoolOp)
                    and isinstance(predicate.op, ast.Or)
                    and any(
                        isinstance(value, ast.Name)
                        and isinstance(value.ctx, ast.Load)
                        and value.id in all_mode_names
                        for value in predicate.values
                    )
                    for later in function.body[statement_index + 1:]
                    for predicate in ast.walk(later)
                ):
                    continue
                gaps.append(
                    f"{path}:{owner}: selected_names=None is collapsed to "
                    "an explicit empty selection, but the approved contract "
                    "requires None to include all and [] to include none. "
                    "Preserve a distinct all-mode sentinel through filtering."
                )
                break
        if (
            "selected_names" in parameters
            and re.search(r"\b(?:empty selection|selected names?|selected_names)\b", requirements)
        ):
            parents = {
                id(child): node
                for node in ast.walk(function)
                for child in ast.iter_child_nodes(node)
            }
            selection_reads = [
                node for node in ast.walk(function)
                if isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id == "selected_names"
            ]
            default_checks_only = not selection_reads or all(
                isinstance(parents.get(id(node)), ast.Compare)
                and any(
                    isinstance(value, ast.Constant) and value.value is None
                    for value in parents[id(node)].comparators
                )
                for node in selection_reads
            )
            if default_checks_only:
                gaps.append(
                    f"{path}:{owner}: selected_names is only checked for its "
                    "default or never read; the approved explicit selection "
                    "cannot affect the result. Use requested names to filter "
                    "enabled names in project order and reject unknown or "
                    "disabled names where required."
                )
            # Validation of requested names is not enough: the final ordered
            # collector must also be filtered. A frequent local-model failure
            # validates a requested set, then appends every enabled item in a
            # later loop and returns that unfiltered collector.
            selection_derived = {"selected_names"}
            assignments = [
                node for node in ast.walk(function)
                if isinstance(node, (ast.Assign, ast.AnnAssign))
            ]
            for _ in range(len(assignments)):
                changed = False
                for assignment in assignments:
                    value = assignment.value
                    if value is None or not any(
                        isinstance(node, ast.Name)
                        and isinstance(node.ctx, ast.Load)
                        and node.id in selection_derived
                        for node in ast.walk(value)
                    ):
                        continue
                    targets = (
                        assignment.targets if isinstance(assignment, ast.Assign)
                        else [assignment.target]
                    )
                    for target in targets:
                        if isinstance(target, ast.Name) and target.id not in selection_derived:
                            selection_derived.add(target.id)
                            changed = True
                if not changed:
                    break
            returned_collectors = {
                value.args[0].id
                for node in function.body
                if isinstance(node, ast.Return)
                for value in [node.value]
                if isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id in {"tuple", "list"}
                and len(value.args) == 1
                and isinstance(value.args[0], ast.Name)
            }
            for selection_if in (
                node for node in ast.walk(function)
                if isinstance(node, ast.If)
            ):
                appends_result = any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "append"
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in returned_collectors
                    for statement in selection_if.body
                    for node in ast.walk(statement)
                )
                inverted_membership = any(
                    isinstance(node, ast.Compare)
                    and any(isinstance(op, ast.NotIn) for op in node.ops)
                    and any(
                        isinstance(comparator, ast.Name)
                        and comparator.id in selection_derived
                        for comparator in node.comparators
                    )
                    for node in ast.walk(selection_if.test)
                )
                if appends_result and inverted_membership:
                    gaps.append(
                        f"{path}:{owner}: inverted explicit selection filter "
                        "appends a name when it is not in requested names. "
                        "For a nonempty requested set, append matching enabled "
                        "names in project order; None includes all and an "
                        "explicit empty selection includes none."
                    )
                    break
            for loop in (
                node for node in function.body
                if isinstance(node, (ast.For, ast.AsyncFor))
            ):
                appended = {
                    node.func.value.id
                    for node in ast.walk(loop)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "append"
                    and isinstance(node.func.value, ast.Name)
                }
                if not appended.intersection(returned_collectors):
                    continue
                if any(
                    isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Load)
                    and node.id in selection_derived
                    for node in ast.walk(loop)
                ):
                    continue
                later = function.body[function.body.index(loop) + 1:]
                if any(
                    isinstance(node, (ast.Assign, ast.AnnAssign))
                    and any(
                        isinstance(target, ast.Name)
                        and target.id in returned_collectors
                        for target in (
                            node.targets if isinstance(node, ast.Assign)
                            else [node.target]
                        )
                    )
                    and node.value is not None
                    and any(
                        isinstance(child, ast.Name)
                        and isinstance(child.ctx, ast.Load)
                        and child.id in selection_derived
                        for child in ast.walk(node.value)
                    )
                    for statement in later
                    for node in ast.walk(statement)
                ):
                    continue
                gaps.append(
                    f"{path}:{owner}: explicit selected_names is validated "
                    "but does not filter the returned collection. Filter each "
                    "appended enabled item against the requested names, while "
                    "preserving project order; an empty selection returns ()."
                )
                break
        if (
            "selected_names" in parameters
            and re.search(
                r"\bempty selection\b[^.;]*\b(?:nothing|empty)\b",
                requirements,
            )
        ):
            derived = {"selected_names"}
            assignments = [
                node for node in ast.walk(function)
                if isinstance(node, (ast.Assign, ast.AnnAssign))
            ]
            for _ in range(len(assignments)):
                changed = False
                for assignment in assignments:
                    value = assignment.value
                    if value is None or not any(
                        isinstance(node, ast.Name) and node.id in derived
                        for node in ast.walk(value)
                    ):
                        continue
                    targets = (
                        assignment.targets if isinstance(assignment, ast.Assign)
                        else [assignment.target]
                    )
                    for target in targets:
                        if isinstance(target, ast.Name) and target.id not in derived:
                            derived.add(target.id)
                            changed = True
                if not changed:
                    break
            returns_empty_before_raise = any(
                isinstance(node, ast.If)
                and isinstance(node.test, ast.UnaryOp)
                and isinstance(node.test.op, ast.Not)
                and isinstance(node.test.operand, ast.Name)
                and node.test.operand.id in derived
                and any(
                    isinstance(child, ast.Return)
                    and isinstance(child.value, (ast.Tuple, ast.List, ast.Set))
                    and not child.value.elts
                    for statement in node.body
                    for child in ast.walk(statement)
                )
                for node in ast.walk(function)
            )
            raises_on_empty_filtered_result = any(
                isinstance(node, ast.If)
                and isinstance(node.test, ast.UnaryOp)
                and isinstance(node.test.op, ast.Not)
                and isinstance(node.test.operand, ast.Name)
                and node.test.operand.id in derived
                and any(isinstance(child, ast.Raise)
                        for statement in node.body
                        for child in ast.walk(statement))
                for node in ast.walk(function)
            )
            if raises_on_empty_filtered_result and not returns_empty_before_raise:
                gaps.append(
                    f"{path}:{owner}: explicit empty selected_names must return "
                    "an empty result, but a selection-derived empty value raises. "
                    "After normalizing selected_names to a set, return () only "
                    "when that set is empty. For a nonempty set, reject keys "
                    "absent from enabled names with ValueError, then filter in "
                    "project order. Never turn unknown/disabled selection into ()."
                )
        if (
            "selected_names" in parameters
            and re.search(
                r"\bunknown or disabled (?:selected names?|selections?)\b"
                r"[^.;]*\b(?:raises?|with)\s+valueerror\b",
                requirements,
            )
        ):
            selection_derived = {"selected_names"}
            for _ in range(len(function.body)):
                changed = False
                for assignment in (
                    node for node in ast.walk(function)
                    if isinstance(node, (ast.Assign, ast.AnnAssign))
                    and node.value is not None
                    and any(
                        isinstance(child, ast.Name)
                        and isinstance(child.ctx, ast.Load)
                        and child.id in selection_derived
                        for child in ast.walk(node.value)
                    )
                ):
                    targets = (
                        assignment.targets if isinstance(assignment, ast.Assign)
                        else [assignment.target]
                    )
                    for target in targets:
                        if isinstance(target, ast.Name) and target.id not in selection_derived:
                            selection_derived.add(target.id)
                            changed = True
                if not changed:
                    break
            parent_nodes = {
                id(child): node
                for node in ast.walk(function)
                for child in ast.iter_child_nodes(node)
            }
            has_selection_rejection = False
            for rejection in (
                node for node in ast.walk(function)
                if isinstance(node, ast.Raise)
            ):
                ancestor = parent_nodes.get(id(rejection))
                while ancestor is not None and ancestor is not function:
                    if (
                        isinstance(ancestor, ast.If)
                        and any(
                            isinstance(read, ast.Name)
                            and read.id in selection_derived
                            for read in ast.walk(ancestor.test)
                        )
                    ):
                        has_selection_rejection = True
                        break
                    ancestor = parent_nodes.get(id(ancestor))
                if has_selection_rejection:
                    break
            if not has_selection_rejection:
                gaps.append(
                    f"{path}:{owner}: approved unknown or disabled "
                    "selected_names must raise ValueError; no rejection is "
                    "guarded by the requested selection. "
                    "Compare nonempty requested keys with enabled keys before "
                    "filtering and reject any missing key."
                )
        if (
            re.search(r"reject blank names?", requirements)
            and "backslash" in requirements
            and "valueerror" in requirements
        ):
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
                    gaps.append(
                        f"{path}:{owner}: unsafe or blank names are silently "
                        "skipped; the approved contract requires ValueError."
                    )
                    break
        for field in sorted(set(re.findall(
            r"\bblank\s+([a-z_]\w*)\b", requirements,
        )) & parameters):
            path_conversions = [
                node for node in ast.walk(function)
                if isinstance(node, ast.Call)
                and (
                    isinstance(node.func, ast.Name) and node.func.id == "Path"
                    or isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "pathlib"
                    and node.func.attr == "Path"
                )
                and node.args
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == field
            ]
            def stringified_field_strip(node: ast.AST) -> bool:
                """Recognize str(field).strip(), which also accepts Path inputs."""

                return (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "strip"
                    and isinstance(node.func.value, ast.Call)
                    and isinstance(node.func.value.func, ast.Name)
                    and node.func.value.func.id == "str"
                    and len(node.func.value.args) == 1
                    and isinstance(node.func.value.args[0], ast.Name)
                    and node.func.value.args[0].id == field
                )

            def stringified_blank_test(node: ast.AST) -> bool:
                """Accept a blank check alone or as one disjunctive rejection."""

                return (
                    isinstance(node, ast.UnaryOp)
                    and isinstance(node.op, ast.Not)
                    and stringified_field_strip(node.operand)
                ) or (
                    isinstance(node, ast.BoolOp)
                    and isinstance(node.op, ast.Or)
                    and any(stringified_blank_test(value) for value in node.values)
                )

            stringified_guard = any(
                isinstance(node, ast.If)
                and stringified_blank_test(node.test)
                and any(
                    isinstance(child, ast.Raise)
                    for statement in node.body for child in ast.walk(statement)
                )
                and any(node.lineno < conversion.lineno for conversion in path_conversions)
                for node in ast.walk(function)
            )
            strips_field = any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "strip"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == field
                for node in ast.walk(function)
            )
            if path_conversions and not strips_field and not stringified_guard:
                gaps.append(
                    f"{path}:{owner}: approved blank `{field}` rejection is "
                    f"missing before Path({field}); use `isinstance({field}, str) "
                    f"and not {field}.strip()` so whitespace-only strings raise "
                    "ValueError."
                )
            elif path_conversions and (strips_field or stringified_guard) and re.search(
                rf"\b{re.escape(field)}\b[^.;]{{0,90}}\b(?:str|pathlib\.Path|Path)\b",
                requirements,
                re.I,
            ):
                guarded_strip = any(
                    isinstance(node, ast.If)
                    and any(
                        isinstance(part, ast.Call)
                        and isinstance(part.func, ast.Name)
                        and part.func.id == "isinstance"
                        and len(part.args) >= 2
                        and isinstance(part.args[0], ast.Name)
                        and part.args[0].id == field
                        and isinstance(part.args[1], ast.Name)
                        and part.args[1].id == "str"
                        for part in ast.walk(node.test)
                    )
                    and any(
                        isinstance(part, ast.Call)
                        and isinstance(part.func, ast.Attribute)
                        and part.func.attr == "strip"
                        and isinstance(part.func.value, ast.Name)
                        and part.func.value.id == field
                        for part in ast.walk(node.test)
                    )
                    for node in ast.walk(function)
                )
                if not guarded_strip and not stringified_guard:
                    gaps.append(
                        f"{path}:{owner}: `{field}.strip()` is unguarded even "
                        "though pathlib.Path is an approved input. Restrict the "
                        f"blank-string check to `isinstance({field}, str) and "
                        f"not {field}.strip()`; Path inputs must remain valid."
                    )
    return gaps
