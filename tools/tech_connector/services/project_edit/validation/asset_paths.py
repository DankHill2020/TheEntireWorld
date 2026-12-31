"""Check string, filesystem and virtual asset paths against the approved plan."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Mapping


def find_incompatible_path_methods(
    implementation_plan: Mapping[str, Any],
    trees: Mapping[str, ast.Module],
) -> list[str]:
    """Catch direct str-only or Path-only calls on an approved union input."""

    errors: list[str] = []
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        requirement_text = " ".join(
            str(row.get("text") or "")
            for row in chunk.get("requirements") or []
            if isinstance(row, Mapping)
        )
        path_inputs = set(re.findall(
            r"\b([A-Za-z_]\w*)\s+must\s+be\s+(?:a\s+)?str\s+or\s+"
            r"(?:pathlib\.)?Path\b",
            requirement_text,
            flags=re.IGNORECASE,
        ))
        if not path_inputs:
            continue
        path = str(Path(str(chunk.get("path") or "")).resolve())
        tree = trees.get(path)
        if tree is None:
            continue
        owner = str(chunk.get("owner") or "")
        function = next(
            (node for node in tree.body
             if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
             and node.name == owner),
            None,
        )
        if function is None:
            continue
        for name in sorted(path_inputs):
            assignments = [
                node.value for node in ast.walk(function)
                if isinstance(node, (ast.Assign, ast.AnnAssign))
                and any(
                    isinstance(target, ast.Name) and target.id == name
                    for target in (
                        node.targets if isinstance(node, ast.Assign)
                        else [node.target]
                    )
                )
            ]
            normalized_to_path = any(
                isinstance(value, ast.Call)
                and (
                    isinstance(value.func, ast.Name) and value.func.id == "Path"
                    or isinstance(value.func, ast.Attribute)
                    and value.func.attr == "Path"
                )
                for value in assignments
            )
            normalized_to_str = any(
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "str"
                for value in assignments
            )
            attributes = {
                node.attr for node in ast.walk(function)
                if isinstance(node, ast.Attribute)
                and isinstance(node.value, ast.Name)
                and node.value.id == name
            }
            if not normalized_to_path and attributes & {"stem", "suffix", "name", "parent"}:
                errors.append(
                    f"{path}:{owner}: `{name}` accepts str or Path but uses a "
                    "Path-only attribute directly; preserve the raw value and "
                    "normalize a separate pathlib.Path value before accessing it."
                )
            if not normalized_to_str and "endswith" in attributes:
                errors.append(
                    f"{path}:{owner}: `{name}` accepts str or Path but calls "
                    "str-only endswith directly; use a validated string or "
                    "pathlib.Path(...).suffix."
                )
    return errors


def find_virtual_path_errors(
    implementation_plan: Mapping[str, Any],
    trees: Mapping[str, ast.Module],
) -> list[str]:
    """Check requested virtual paths and immutable result shapes before runtime proof."""

    errors: list[str] = []
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        requirements = " ".join(
            str(row.get("text") or "")
            for row in chunk.get("requirements") or []
            if isinstance(row, Mapping)
        )
        path = str(Path(str(chunk.get("path") or "")).resolve())
        tree = trees.get(path)
        owner = str(chunk.get("owner") or "")
        if tree is None or not owner:
            continue
        function = next((
            node for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == owner
        ), None)
        if function is None:
            continue
        virtual_names = set(re.findall(
            r"\b([A-Za-z_]\w*)\s+must\s+be\s+/Game\b",
            requirements,
            flags=re.IGNORECASE,
        ))
        nodes = list(ast.walk(function))
        if virtual_names:
            host_path_names = {
                node.args[0].id
                for node in nodes
                if (
                    isinstance(node, ast.Call)
                    and node.args
                    and isinstance(node.args[0], ast.Name)
                    and node.args[0].id in virtual_names
                    and (
                        isinstance(node.func, ast.Name) and node.func.id == "Path"
                        or isinstance(node.func, ast.Attribute)
                        and node.func.attr == "Path"
                    )
                )
            }
            for virtual_name in sorted(host_path_names):
                errors.append(
                    f"{path}:{owner}: `{virtual_name}` /Game is a virtual "
                    "asset path; validate segments and join with '/', not "
                    "host filesystem Path."
                )
            if re.search(r"\bone trailing slash is allowed\b", requirements, re.I):
                for virtual_name in sorted(virtual_names):
                    if any(
                        isinstance(node, ast.If)
                        and isinstance(node.test, ast.UnaryOp)
                        and isinstance(node.test.op, ast.Not)
                        and isinstance(node.test.operand, ast.Call)
                        and isinstance(node.test.operand.func, ast.Attribute)
                        and node.test.operand.func.attr == "endswith"
                        and isinstance(node.test.operand.func.value, ast.Name)
                        and node.test.operand.func.value.id == virtual_name
                        and any(isinstance(child, ast.Raise)
                                for statement in node.body
                                for child in ast.walk(statement))
                        for node in nodes
                    ):
                        errors.append(
                            f"{path}:{owner}: `{virtual_name}` incorrectly "
                            "requires a trailing slash; both /Game and one "
                            "optional trailing slash are approved."
                        )
                    if any(
                        isinstance(node, ast.BinOp)
                        and isinstance(node.op, ast.Add)
                        and isinstance(node.left, ast.BinOp)
                        and isinstance(node.left.op, ast.Add)
                        and isinstance(node.left.left, ast.Name)
                        and node.left.left.id == virtual_name
                        and isinstance(node.left.right, ast.Constant)
                        and node.left.right.value == "/"
                        for node in nodes
                    ):
                        errors.append(
                            f"{path}:{owner}: `{virtual_name}` joined with '/' "
                            "without removing its optional trailing slash."
                        )
            if re.search(r"\bdo not require files to exist\b", requirements, re.I):
                if any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "exists"
                    for node in nodes
                ):
                    errors.append(
                        f"{path}:{owner}: virtual asset mapping must not call "
                        "filesystem exists(); detect duplicate names in memory."
                    )
        if re.search(r"\breturn a tuple\b", requirements, re.I):
            list_names = {
                target.id
                for node in nodes
                if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.List)
                for target in node.targets
                if isinstance(target, ast.Name)
            }
            if any(
                isinstance(node, ast.Return)
                and isinstance(node.value, ast.Name)
                and node.value.id in list_names
                for node in nodes
            ):
                errors.append(
                    f"{path}:{owner}: request requires a tuple but the "
                    "owner returns a list variable directly."
                )
            if any(
                isinstance(node, ast.Return)
                and isinstance(node.value, (ast.List, ast.ListComp))
                for node in nodes
            ):
                errors.append(
                    f"{path}:{owner}: request requires a tuple but the "
                    "owner returns a list expression directly."
                )
        if re.search(r"\bexactly\b", requirements, re.I) and all(
            field in requirements for field in ("source_file", "unreal_path", "fbx_path")
        ):
            if any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "dict"
                and len(node.args) == 1
                and isinstance(node.args[0], ast.Name)
                and any(keyword.arg == "unreal_path" for keyword in node.keywords)
                for node in nodes
            ):
                errors.append(
                    f"{path}:{owner}: exact output keys cannot come from "
                    "dict(input_row, unreal_path=...); construct a new mapping "
                    "with only the requested keys."
                )
        if re.search(r"\b(?:unreal_folder|/Game)/stem\b", requirements, re.I):
            for node in nodes:
                if not isinstance(node, ast.keyword) or node.arg != "unreal_path":
                    continue
                if any(
                    isinstance(child, ast.Subscript)
                    and isinstance(child.slice, ast.Constant)
                    and child.slice.value == "fbx_path"
                    for child in ast.walk(node.value)
                ) and not any(
                    isinstance(child, ast.Attribute) and child.attr == "stem"
                    for child in ast.walk(node.value)
                ):
                    errors.append(
                        f"{path}:{owner}: virtual Unreal path uses the raw "
                        "fbx_path instead of the validated FBX stem."
                    )
                    break
        raw_names = set(re.findall(
            r"\bstr\(([A-Za-z_]\w*)\)", requirements
        ))
        for name in sorted(raw_names):
            converts_original_to_path = any(
                isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name
                        for target in node.targets)
                and isinstance(node.value, ast.Call)
                and (
                    isinstance(node.value.func, ast.Name)
                    and node.value.func.id == "Path"
                    or isinstance(node.value.func, ast.Attribute)
                    and node.value.func.attr == "Path"
                )
                for node in nodes
            )
            emits_converted_path = any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "str"
                and len(node.args) == 1
                and isinstance(node.args[0], ast.Name)
                and node.args[0].id == name
                for node in nodes
            )
            if converts_original_to_path and emits_converted_path:
                errors.append(
                    f"{path}:{owner}: preserve the original `{name}` for "
                    "str(original) output; normalize a separate Path variable."
                )
            if not converts_original_to_path:
                converted_aliases = {
                    target.id
                    for node in nodes
                    if isinstance(node, ast.Assign)
                    for target in node.targets
                    if isinstance(target, ast.Name)
                    and isinstance(node.value, ast.Call)
                    and (
                        isinstance(node.value.func, ast.Name)
                        and node.value.func.id == "Path"
                        or isinstance(node.value.func, ast.Attribute)
                        and node.value.func.attr == "Path"
                    )
                    and any(
                        isinstance(read, ast.Name) and read.id == name
                        for read in ast.walk(node.value)
                    )
                }
                if converted_aliases and any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "str"
                    and len(node.args) == 1
                    and isinstance(node.args[0], ast.Name)
                    and node.args[0].id in converted_aliases
                    for node in nodes
                ):
                    errors.append(
                        f"{path}:{owner}: preserve the original `{name}` for "
                        "str(original) output; normalize a separate Path variable."
                    )
        if "source_file" in requirements and "str(" in requirements:
            for helper in (
                node for node in nodes
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ):
                helper_parameters = {
                    argument.arg
                    for argument in (
                        *helper.args.posonlyargs,
                        *helper.args.args,
                        *helper.args.kwonlyargs,
                    )
                }
                for parameter in sorted(helper_parameters):
                    converts_in_place = any(
                        isinstance(assignment, ast.Assign)
                        and any(
                            isinstance(target, ast.Name) and target.id == parameter
                            for target in assignment.targets
                        )
                        and isinstance(assignment.value, ast.Call)
                        and isinstance(assignment.value.func, ast.Name)
                        and assignment.value.func.id == "Path"
                        and any(
                            isinstance(read, ast.Name) and read.id == parameter
                            for read in ast.walk(assignment.value)
                        )
                        for assignment in ast.walk(helper)
                    )
                    emits_converted = any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id == "str"
                        and len(call.args) == 1
                        and isinstance(call.args[0], ast.Name)
                        and call.args[0].id == parameter
                        for call in ast.walk(helper)
                    )
                    if converts_in_place and emits_converted:
                        errors.append(
                            f"{path}:{owner}: preserve the original `{parameter}` for "
                            "str(original) output; normalize a separate Path variable."
                        )
    return errors
