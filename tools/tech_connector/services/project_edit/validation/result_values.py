"""Check that generated code returns the requested data and serializes it correctly."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any, Mapping


def find_serialization_errors(
    implementation_plan: Mapping[str, Any],
    trees: Mapping[str, ast.Module],
) -> list[str]:
    """Catch direct contradictions of approved JSON and falsey-value contracts."""

    requirements_by_path: dict[str, list[str]] = {}
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping) or not chunk.get("path"):
            continue
        path = str(Path(str(chunk["path"])).resolve())
        requirements_by_path.setdefault(path, []).extend(
            str(row.get("text") or row.get("requirement") or "")
            if isinstance(row, Mapping)
            else str(row)
            for row in chunk.get("requirements") or []
        )

    errors: list[str] = []
    for path, tree in trees.items():
        requirements = " ".join(requirements_by_path.get(path) or [])
        if not requirements:
            continue
        preserves_falsey = bool(re.search(
            r"\b(?:preserv\w*|accept\w*|allow\w*|support\w*)"
            r"[^.;]{0,70}\b(?:falsey|falsy)\b",
            requirements,
            flags=re.IGNORECASE,
        ))
        falsey_names = {
            match.group(1).removesuffix("s").casefold()
            for match in re.finditer(
                r"\b(?:falsey|falsy)\s+(?:hashable\s+)?([A-Za-z_]\w*)",
                requirements,
                flags=re.IGNORECASE,
            )
        } if preserves_falsey else set()
        canonical_json = bool(
            re.search(r"\bcanonical\b[^.;]{0,100}\bJSON\b", requirements, re.I)
            and re.search(r"\bcompact\s+separators\b", requirements, re.I)
        )
        both_paths_validate = bool(re.search(
            r"\bboth\s+(?:paths|directions)\s+must\s+validate\b",
            requirements,
            re.I,
        ))
        strict_integer_version = bool(re.search(
            r"\bversion\b[^.;]{0,90}\binteger\s+(?:other\s+than|excluding)\s+bool\b",
            requirements,
            re.I,
        ))
        positive_version = bool(re.search(
            r"\bversion\b[^.;]{0,90}\bat\s+least\s+1\b",
            requirements,
            re.I,
        ))
        local_validators = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name.startswith(("validate_", "_validate_"))
            and any(isinstance(child, ast.Raise) for child in ast.walk(node))
        }
        functions: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                functions.append((node.name, node))
            elif isinstance(node, ast.ClassDef):
                functions.extend(
                    (f"{node.name}.{member.name}", member)
                    for member in node.body
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                )
        for owner, function in functions:
            calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
            dumps_json = any(
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "json"
                and call.func.attr == "dumps"
                for call in calls
            )
            loads_json = any(
                isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "json"
                and call.func.attr == "loads"
                for call in calls
            )
            calls_local_validator = any(
                isinstance(call.func, ast.Name)
                and call.func.id in local_validators
                for call in calls
            )
            def raises_for_field(field: str) -> bool:
                return any(
                    any(isinstance(child, ast.Raise) for statement in guard.body for child in ast.walk(statement))
                    and any(
                        isinstance(child, ast.Name) and child.id == field
                        or isinstance(child, ast.Attribute) and child.attr == field
                        or isinstance(child, ast.Constant) and child.value == field
                        for child in ast.walk(guard.test)
                    )
                    for guard in ast.walk(function)
                    if isinstance(guard, ast.If)
                )
            if both_paths_validate and dumps_json and not calls_local_validator and not (
                raises_for_field("version") and raises_for_field("kind")
            ):
                errors.append(
                    f"{path}:{owner}: approved validation on both JSON paths "
                    "requires explicit rejection guards for version and kind "
                    "values before json.dumps; an unrelated input/key guard "
                    "does not validate those fields."
                )
            if both_paths_validate and loads_json and not calls_local_validator and not (
                raises_for_field("version") and raises_for_field("kind")
            ):
                errors.append(
                    f"{path}:{owner}: approved validation on both JSON paths "
                    "requires explicit rejection guards for version and kind "
                    "values after json.loads and before returning the decoded "
                    "object; constructing the object alone does not validate "
                    "those fields."
                )
            if (loads_json or dumps_json) and not calls_local_validator and (strict_integer_version or positive_version):
                executable = ast.unparse(ast.Module(body=[
                    statement for statement in function.body
                    if not (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Constant)
                        and isinstance(statement.value.value, str)
                    )
                ], type_ignores=[]))
                if re.search(r"\bversion\b", executable):
                    version_ref = (
                        r"(?:[A-Za-z_]\w*\.)?version"
                        r"|[A-Za-z_]\w*\[\s*['\"]version['\"]\s*\]"
                    )
                    version_ref = f"(?:{version_ref})"
                    if strict_integer_version and not (
                        re.search(rf"\btype\(\s*{version_ref}\s*\)\s+is(?:\s+not)?\s+int\b", executable)
                        or re.search(rf"\bisinstance\(\s*{version_ref}\s*,\s*bool\)", executable)
                    ):
                        errors.append(
                            f"{path}:{owner}: approved integer version excludes bool; "
                            "isinstance(value, int) alone accepts True and False."
                        )
                    if positive_version and not re.search(
                        rf"\b{version_ref}\s*(?:<\s*1|<=\s*0|>=\s*1|>\s*0)\b",
                        executable,
                    ):
                        errors.append(
                            f"{path}:{owner}: approved version must be at least 1; "
                            "the JSON path has no numeric lower-bound check."
                        )
            if falsey_names:
                for guard in (node for node in ast.walk(function) if isinstance(node, ast.If)):
                    rejects = any(
                        isinstance(child, ast.Raise)
                        for statement in guard.body
                        for child in ast.walk(statement)
                    )
                    if not rejects:
                        continue
                    tested_name = ""
                    if isinstance(guard.test, ast.UnaryOp) and isinstance(guard.test.op, ast.Not):
                        if isinstance(guard.test.operand, ast.Name):
                            tested_name = guard.test.operand.id
                    elif isinstance(guard.test, ast.Compare) and len(guard.test.ops) == 1:
                        if isinstance(guard.test.ops[0], (ast.Is, ast.Eq)):
                            pair = [guard.test.left, *guard.test.comparators]
                            if any(isinstance(value, ast.Constant) and value.value is None for value in pair):
                                tested_name = next(
                                    (value.id for value in pair if isinstance(value, ast.Name)), ""
                                )
                    if tested_name.casefold() in falsey_names:
                        errors.append(
                            f"{path}:{owner}: approved falsey {tested_name} values "
                            "must remain valid; a truthiness/None raising guard "
                            "conflates a present falsey value with a missing one. "
                            "Check key presence separately."
                        )
                        break
            if canonical_json:
                for call in (
                    node for node in ast.walk(function)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "json"
                    and node.func.attr == "dumps"
                ):
                    keywords = {item.arg: item.value for item in call.keywords if item.arg}
                    sorted_keys = isinstance(keywords.get("sort_keys"), ast.Constant) and keywords["sort_keys"].value is True
                    separators = keywords.get("separators")
                    compact = (
                        isinstance(separators, ast.Tuple)
                        and len(separators.elts) == 2
                        and all(isinstance(item, ast.Constant) for item in separators.elts)
                        and [item.value for item in separators.elts] == [",", ":"]
                    )
                    if not sorted_keys or not compact:
                        errors.append(
                            f"{path}:{owner}: approved canonical JSON bytes require "
                            "json.dumps with sort_keys=True and compact "
                            "separators=(',', ':')."
                        )
                        break
    return errors


def find_missing_row_fields(
    implementation_plan: Mapping[str, Any],
    trees: Mapping[str, ast.Module],
) -> list[str]:
    """Catch a proven name-only flow into an approved dict-row result."""

    chunks = [
        chunk for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
    ]
    function_chunks: dict[str, list[Mapping[str, Any]]] = {}
    for chunk in chunks:
        if str(chunk.get("kind") or "") == "function":
            function_chunks.setdefault(str(chunk.get("owner") or ""), []).append(chunk)
    name_result_owners = {
        owner
        for owner, matches in function_chunks.items()
        if owner and len(matches) == 1
        and any(
            re.search(
                r"\breturn\s+(?:a\s+)?tuple\s+of\b[^.;]*\bnames\b",
                str(row.get("text") or ""),
                re.I,
            )
            for row in matches[0].get("requirements") or []
            if isinstance(row, Mapping)
        )
    }
    def dict_result_keys(owner: str) -> set[str]:
        """Read an exact dict-row key contract from one approved owner."""

        matches = function_chunks.get(owner) or []
        if len(matches) != 1:
            return set()
        for row in matches[0].get("requirements") or []:
            if not isinstance(row, Mapping):
                continue
            contract = re.search(
                r"\breturn\s+a\s+tuple\s+of\s+dicts?\s+with\s+exactly\s+"
                r"(.+?)\s+keys\b",
                str(row.get("text") or ""),
                re.I,
            )
            if contract:
                return {
                    key for key in re.findall(r"[A-Za-z_]\w*", contract.group(1))
                    if key != "and"
                }
        return set()

    dict_result_owners = {
        owner: dict_result_keys(owner)
        for owner in function_chunks
        if dict_result_keys(owner)
    }
    gaps: list[str] = []
    for chunk in chunks:
        if str(chunk.get("kind") or "") != "function":
            continue
        if not any(
            re.search(
                r"\breturn\s+a\s+tuple\s+of\s+dicts?\s+with\s+exactly\b",
                str(row.get("text") or ""),
                re.I,
            )
            for row in chunk.get("requirements") or []
            if isinstance(row, Mapping)
        ):
            continue
        path = str(Path(str(chunk.get("path") or "")).resolve())
        tree = trees.get(path)
        owner = str(chunk.get("owner") or "")
        expected_dict_keys = dict_result_owners.get(owner, set())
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
        class OwnerReturns(ast.NodeVisitor):
            """Visit returns in this owner, excluding nested callable bodies."""

            def __init__(self) -> None:
                self.values: list[ast.expr | None] = []
                self.assignments: list[ast.Assign | ast.AnnAssign] = []
                self.loops: list[ast.For | ast.AsyncFor] = []
                self.calls: list[ast.Call] = []

            def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                if node is function:
                    self.generic_visit(node)

            def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
                if node is function:
                    self.generic_visit(node)

            def visit_ClassDef(self, node: ast.ClassDef) -> None:
                return

            def visit_Return(self, node: ast.Return) -> None:
                self.values.append(node.value)

            def visit_Assign(self, node: ast.Assign) -> None:
                self.assignments.append(node)
                self.generic_visit(node)

            def visit_Call(self, node: ast.Call) -> None:
                self.calls.append(node)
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

        owner_returns = OwnerReturns()
        owner_returns.visit(function)
        returned_collectors: set[str] = set()
        for value in owner_returns.values:
            if isinstance(value, ast.Name):
                returned_collectors.add(value.id)
            elif (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "tuple"
                and len(value.args) == 1
                and isinstance(value.args[0], ast.Name)
            ):
                returned_collectors.add(value.args[0].id)
        if expected_dict_keys:
            for call in owner_returns.calls:
                if not (
                    isinstance(call.func, ast.Attribute)
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id in returned_collectors
                    and call.func.attr == "append"
                    and len(call.args) == 1
                    and isinstance(call.args[0], ast.Dict)
                ):
                    continue
                keys = call.args[0].keys
                if not all(
                    isinstance(key, ast.Constant) and isinstance(key.value, str)
                    for key in keys
                ):
                    continue
                actual_keys = {key.value for key in keys}
                if actual_keys != expected_dict_keys or len(keys) != len(expected_dict_keys):
                    gaps.append(
                        f"{path}:{owner}: appended dict-row keys "
                        f"{sorted(actual_keys)} differ from approved exact keys "
                        f"{sorted(expected_dict_keys)}."
                    )
                    break
        assignment_counts: dict[str, int] = {}
        for assignment in owner_returns.assignments:
            for target in (
                assignment.targets
                if isinstance(assignment, ast.Assign)
                else [assignment.target]
            ):
                if isinstance(target, ast.Name):
                    assignment_counts[target.id] = (
                        assignment_counts.get(target.id, 0) + 1
                    )
        scalar_helper_results = {
            target.id: assignment.value.func.id
            for assignment in owner_returns.assignments
            if isinstance(assignment.value, ast.Call)
            and isinstance(assignment.value.func, ast.Name)
            and assignment.value.func.id in name_result_owners
            for target in (
                assignment.targets
                if isinstance(assignment, ast.Assign)
                else [assignment.target]
            )
            if isinstance(target, ast.Name)
            and assignment_counts.get(target.id) == 1
        }
        requirement_text = " ".join(
            str(row.get("text") or "")
            for row in chunk.get("requirements") or []
            if isinstance(row, Mapping)
        )
        path_name_fields = set(re.findall(r"<([A-Za-z_]\w*)>", requirement_text))
        parameters = {
            argument.arg
            for argument in (*function.args.posonlyargs, *function.args.args,
                             *function.args.kwonlyargs)
        }
        raw_entry_vars: set[str] = set()
        for assignment in owner_returns.assignments:
            value = assignment.value
            if not (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "next"
                and value.args
                and isinstance(value.args[0], ast.GeneratorExp)
            ):
                continue
            generator = value.args[0]
            if not (
                isinstance(generator.elt, ast.Name)
                and len(generator.generators) == 1
                and isinstance(generator.generators[0].target, ast.Name)
                and generator.elt.id == generator.generators[0].target.id
                and isinstance(generator.generators[0].iter, ast.Name)
                and generator.generators[0].iter.id in parameters
            ):
                continue
            for target in (
                assignment.targets if isinstance(assignment, ast.Assign)
                else [assignment.target]
            ):
                if isinstance(target, ast.Name) and assignment_counts.get(target.id) == 1:
                    raw_entry_vars.add(target.id)
        for loop in owner_returns.loops:
            if not isinstance(loop.target, ast.Name):
                continue
            raw_input_loop = (
                isinstance(loop.iter, ast.Name)
                and loop.iter.id in parameters
                and bool(scalar_helper_results)
            )
            helper_name = (
                loop.iter.func.id
                if isinstance(loop.iter, ast.Call)
                and isinstance(loop.iter.func, ast.Name)
                and loop.iter.func.id in name_result_owners
                else ""
            )
            if (
                not helper_name
                and isinstance(loop.iter, ast.Name)
                and loop.iter.id in scalar_helper_results
            ):
                helper_name = scalar_helper_results[loop.iter.id]
            if not helper_name and not raw_input_loop:
                continue
            if path_name_fields and (raw_entry_vars or raw_input_loop):
                for statement in loop.body:
                    for child in ast.walk(statement):
                        if not isinstance(child, ast.Dict):
                            continue
                        for key, value in zip(child.keys, child.values):
                            if (
                                isinstance(key, ast.Constant)
                                and isinstance(key.value, str)
                                and key.value in path_name_fields
                                and isinstance(value, ast.Name)
                                and (
                                    value.id in raw_entry_vars
                                    or (raw_input_loop and value.id == loop.target.id)
                                )
                            ):
                                selected_name = (
                                    loop.target.id if helper_name else
                                    next(iter(scalar_helper_results))
                                )
                                gaps.append(
                                    f"{path}:{owner}: a selection helper returns name strings, "
                                    f"but dict field {key.value!r} stores raw input entry "
                                    f"{value.id}; use a name from {selected_name} "
                                    "for the row and derived output path."
                                )
                                break
            if not helper_name:
                continue
            if any(
                isinstance(child, ast.Subscript)
                and isinstance(child.value, ast.Name)
                and child.value.id == loop.target.id
                and isinstance(child.slice, ast.Constant)
                and isinstance(child.slice.value, str)
                for statement in loop.body
                for child in ast.walk(statement)
            ):
                gaps.append(
                    f"{path}:{owner}: {helper_name} returns name strings, but "
                    f"{loop.target.id} is indexed as a mapping inside the result "
                    "loop; use the scalar name directly when constructing dict rows."
                )
                break
        for value in owner_returns.values:
            if value is None:
                continue
            operand: ast.expr = value
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id == "tuple"
            ):
                if len(value.args) != 1 or value.keywords:
                    continue
                operand = value.args[0]
            helper_name = ""
            source_description = ""
            if isinstance(operand, ast.Call) and isinstance(operand.func, ast.Name):
                helper_name = operand.func.id
                source_description = f"returning {helper_name}(...) directly"
            elif isinstance(operand, ast.Name):
                helper_calls = [
                    assignment.value
                    for assignment in owner_returns.assignments
                    if isinstance(assignment.value, ast.Call)
                    and any(
                        isinstance(target, ast.Name) and target.id == operand.id
                        for target in (
                            assignment.targets if isinstance(assignment, ast.Assign)
                            else [assignment.target]
                        )
                    )
                ]
                if len(helper_calls) == 1 and isinstance(helper_calls[0].func, ast.Name):
                    helper_name = helper_calls[0].func.id
                    source_description = (
                        f"return tuple({operand.id})" if operand is not value
                        else f"return {operand.id}"
                    )
            if helper_name in name_result_owners:
                gaps.append(
                    f"{path}:{owner}: approved tuple-of-dicts result is not built; "
                    f"{source_description} forwards name-only output from "
                    f"{helper_name} without constructing dict rows."
                )
                break
            helper_dict_keys = dict_result_owners.get(helper_name, set())
            if (
                helper_name != owner
                and helper_dict_keys
                and expected_dict_keys
                and helper_dict_keys != expected_dict_keys
            ):
                gaps.append(
                    f"{path}:{owner}: approved dict-row keys "
                    f"{sorted(expected_dict_keys)} differ from forwarded "
                    f"{helper_name} rows {sorted(helper_dict_keys)}; build "
                    "the requested result rows instead of returning the "
                    "helper output directly."
                )
                break
    return gaps
