"""Check the proposed code for missing behavior that the user explicitly requested."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any


def ignores_selected_objects(prompt: str, changes: list[dict[str, Any]]) -> bool:
    """Catch an omitted selection predicate in explicit DCC selection tasks.

    Docstrings and function names do not prove that the generated implementation
    actually reads selection state. This is a narrow, source-grounded guard for
    the opt-in fast lane; other requests continue through ordinary validation.
    """

    if not re.search(
        r"\b(?:selected\s+(?:objects?|meshes?|nodes?|items?)|current\s+selection)\b",
        prompt,
        flags=re.I,
    ):
        return False
    source = "\n".join(
        str(change.get("new_content") or "")
        for change in changes
        if change.get("action") in {"replace_symbol", "replace_text"}
        and not Path(str(change.get("path") or "")).name.startswith("test_")
    )
    if not source:
        return False
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False  # Existing syntax validation reports the actionable error.
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and "select" in node.attr.casefold()
            and not node.attr.casefold().endswith("_set")
        ):
            return False
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and "select" in node.func.id.casefold():
                return False
            if (
                (
                    isinstance(node.func, ast.Attribute) and node.func.attr == "get"
                ) or (
                    isinstance(node.func, ast.Name) and node.func.id == "getattr"
                )
            ) and (
                any(
                    isinstance(argument, ast.Constant)
                    and isinstance(argument.value, str)
                    and "select" in argument.value.casefold()
                    for argument in node.args
                )
            ):
                return False
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
            and "select" in node.slice.value.casefold()
        ):
            return False
    return True


def find_missing_sequence_rules(
    prompt: str, changes: list[dict[str, Any]], known_source: str = "",
) -> list[str]:
    """Reject narrow, source-grounded omissions in generated functions.

    This is deliberately narrower than a semantic judge: a split without any
    strip cannot satisfy an explicit trim request, and a bare list comprehension
    with no membership test cannot deduplicate while keeping input order.
    Ambiguous implementations continue through ordinary validation.
    """

    need_trim = bool(re.search(r"\b(?:trim|strip)\b", prompt, flags=re.I))
    need_nonempty_parts = bool(re.search(
        r"\breject\b.{0,40}\bempty\b|\bempty\b.{0,40}\breject\b",
        prompt, flags=re.I,
    ))
    need_unique = bool(re.search(
        r"\b(?:once|unique|deduplicat(?:e|ed|ion)|no duplicates)\b",
        prompt, flags=re.I,
    )) and bool(re.search(r"\b(?:order|first.seen)\b", prompt, flags=re.I))
    need_enabled = bool(re.search(r"\benabled\b", prompt, flags=re.I))
    need_casefold = bool(re.search(r"case.insensitiv", prompt, flags=re.I))
    need_unparented = bool(re.search(
        r"\b(?:no parent|without (?:a )?parent|root objects?)\b",
        prompt, flags=re.I,
    ))
    if not (
        need_trim or need_nonempty_parts or need_unique or need_enabled
        or need_casefold or need_unparented
    ):
        return []

    gaps: list[str] = []

    def body_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef):
        """Inspect a function's behavior without borrowing nested helpers' returns."""

        pending = list(function.body)
        while pending:
            node = pending.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            yield node
            pending.extend(ast.iter_child_nodes(node))

    for change in changes:
        if change.get("action") not in {"replace_symbol", "replace_text"}:
            continue
        if Path(str(change.get("path") or "")).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(str(change.get("new_content") or ""))
        except SyntaxError:
            continue
        nodes = list(ast.walk(tree))
        if need_casefold and not any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"casefold", "lower"}
            for node in nodes
        ):
            gaps.append(
                "The request explicitly requires case-insensitive matching, "
                "but the implementation never normalizes names for comparison. "
                "Use casefold() on the deduplication key while returning the "
                "first enabled spelling."
            )
        if need_unparented and not any(
            isinstance(node, ast.Attribute) and node.attr == "parent"
            or isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id == "getattr"
            and any(
                isinstance(arg, ast.Constant) and arg.value == "parent"
                for arg in node.args
            )
            for node in nodes
        ):
            gaps.append(
                "The request limits exports to objects with no parent, but "
                "the implementation never reads parent state. Test a selected "
                "child mesh and exclude it."
            )
        if need_enabled and known_source:
            generated_attrs = {
                node.attr for node in nodes if isinstance(node, ast.Attribute)
            }
            try:
                known_attrs = {
                    node.attr for node in ast.walk(ast.parse(known_source))
                    if isinstance(node, ast.Attribute)
                }
            except SyntaxError:
                known_attrs = set()
            if (
                "disabled" in generated_attrs
                and "enabled" not in generated_attrs
                and "disabled" not in known_attrs
            ):
                gaps.append(
                    "The request specifies enabled items, but the implementation "
                    "invents an ungrounded disabled attribute. Use the actual "
                    "enabled contract or gather repository evidence first."
                )
        split_calls = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "split"
        ]
        strip_calls = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "strip"
        ]
        if need_nonempty_parts and split_calls:
            empty_guard = any(
                isinstance(node, ast.If) and any(
                    isinstance(inner, ast.UnaryOp)
                    and isinstance(inner.op, ast.Not)
                    and (
                        isinstance(inner.operand, ast.Name)
                        or isinstance(inner.operand, ast.Call)
                    )
                    or isinstance(inner, ast.Call)
                    and isinstance(inner.func, ast.Name)
                    and inner.func.id in {"all", "any"}
                    or isinstance(inner, ast.Compare)
                    and any(isinstance(value, ast.Constant) and value.value == ""
                            for value in (inner.left, *inner.comparators))
                    for inner in ast.walk(node.test)
                )
                for node in nodes
            )
            if not empty_guard:
                gaps.append(
                    "An empty split segment is not rejected. After trimming, "
                    "check every part for blank content and raise ValueError; "
                    "test both leading and trailing empty segments."
                )
        # Stripping only the complete reference before splitting still leaves
        # whitespace around each host/operation segment intact.
        only_whole_input_stripped = bool(split_calls and strip_calls) and all(
            any(
                isinstance(split.func.value, ast.Call)
                and strip is split.func.value
                for split in split_calls
            )
            for strip in strip_calls
        )
        if need_trim and split_calls and (not strip_calls or only_whole_input_stripped):
            gaps.append(
                "The request explicitly requires trimming each segment, but "
                "split text is not stripped after splitting. Strip each relevant "
                "segment and test surrounding whitespace."
            )
        if need_trim:
            for function in tree.body:
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                split_assignments = {
                    target.id: assignment.lineno
                    for assignment in ast.walk(function)
                    if isinstance(assignment, ast.Assign)
                    and isinstance(assignment.value, ast.Call)
                    and isinstance(assignment.value.func, ast.Attribute)
                    and assignment.value.func.attr == "split"
                    for target in assignment.targets
                    if isinstance(target, ast.Name)
                }
                for returned in (node for node in ast.walk(function) if isinstance(node, ast.Return)):
                    returned_parts = (
                        returned.value.elts
                        if isinstance(returned.value, (ast.Tuple, ast.List)) else []
                    )
                    for part in returned_parts:
                        if not (
                            isinstance(part, ast.Subscript)
                            and isinstance(part.value, ast.Name)
                            and part.value.id in split_assignments
                        ):
                            continue
                        split_name = part.value.id
                        # A subsequent assignment may have normalized the
                        # collection; do not guess its semantics here.
                        reassigned = any(
                            isinstance(assignment, ast.Assign)
                            and split_assignments[split_name] < assignment.lineno < returned.lineno
                            and any(
                                isinstance(target, ast.Name) and target.id == split_name
                                or isinstance(target, ast.Subscript)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == split_name
                                for target in assignment.targets
                            )
                            for assignment in ast.walk(function)
                        )
                        if not reassigned:
                            gaps.append(
                                "A returned split segment is not trimmed. Strip "
                                "each segment before validating and returning it; "
                                "test whitespace around both sides of the separator."
                            )
                            break
                    late_stripped = {
                        call.func.value.id
                        for call in ast.walk(returned)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "strip"
                        and isinstance(call.func.value, ast.Name)
                    }
                    for condition in (node for node in ast.walk(function) if isinstance(node, ast.If)):
                        if condition.lineno >= returned.lineno:
                            continue
                        membership_names = {
                            name.id
                            for comparison in ast.walk(condition.test)
                            if isinstance(comparison, ast.Compare)
                            and any(isinstance(op, (ast.In, ast.NotIn)) for op in comparison.ops)
                            for name in ast.walk(comparison.left)
                            if isinstance(name, ast.Name)
                        }
                        empty_names = {
                            node.id for node in ast.walk(condition.test)
                            if isinstance(node, ast.Name) and node is condition.test
                        }
                        empty_names.update(
                            node.operand.id for node in ast.walk(condition.test)
                            if isinstance(node, ast.UnaryOp)
                            and isinstance(node.op, ast.Not)
                            and isinstance(node.operand, ast.Name)
                        )
                        used_before_trim = (membership_names | empty_names) & late_stripped
                        if not used_before_trim:
                            continue
                        normalized_before_check = {
                            target.id
                            for assignment in ast.walk(function)
                            if isinstance(assignment, ast.Assign)
                            and assignment.lineno < condition.lineno
                            and isinstance(assignment.value, ast.Call)
                            and isinstance(assignment.value.func, ast.Attribute)
                            and assignment.value.func.attr == "strip"
                            for target in assignment.targets
                            if isinstance(target, ast.Name)
                        }
                        if used_before_trim - normalized_before_check:
                            gaps.append(
                                "A segment is validated before it is trimmed. "
                                "Normalize each segment before checking allowed values "
                                "or emptiness; test surrounding whitespace."
                            )
                            break
                    else:
                        continue
                    break
        direct_input_lists = []
        if need_unique and any(
            isinstance(node, ast.Return)
            and isinstance(node.value, (ast.Set, ast.SetComp))
            for function in tree.body
            if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
            for node in body_nodes(function)
        ):
            gaps.append(
                "The request requires first-seen order, but returning a set "
                "discards that order and changes the return contract. Return "
                "an ordered collection and test repeated eligible items."
            )
        if need_unique:
            set_variables = {
                target.id
                for assignment in nodes
                if isinstance(assignment, ast.Assign)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Name)
                and assignment.value.func.id == "set"
                for target in assignment.targets
                if isinstance(target, ast.Name)
            }
            if any(
                isinstance(node, ast.Return)
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "list"
                and node.value.args
                and isinstance(node.value.args[0], ast.Name)
                and node.value.args[0].id in set_variables
                for node in nodes
            ):
                gaps.append(
                    "Returning list(seen_set) loses first-seen order. Keep a "
                    "separate output list and append each enabled first-seen "
                    "name when its normalized key is new."
                )
        if need_unique and known_source:
            try:
                original_tree = ast.parse(known_source)
            except SyntaxError:
                original_tree = None
            if original_tree is not None:
                original_list_functions = {
                    function.name
                    for function in ast.walk(original_tree)
                    if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and any(
                        isinstance(node, ast.Return)
                        and isinstance(node.value, (ast.List, ast.ListComp))
                        for node in body_nodes(function)
                    )
                }
                if any(
                    isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and function.name in original_list_functions
                    and any(isinstance(node, (ast.Yield, ast.YieldFrom))
                            for node in body_nodes(function))
                    for function in tree.body
                ):
                    gaps.append(
                        "The existing function returns a list, but the edit "
                        "uses yield and changes its return value to a generator. "
                        "Keep the list return contract and test the exact list."
                    )
        for function in tree.body:
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            argument_names = {arg.arg for arg in function.args.args}
            for node in ast.walk(function):
                if not isinstance(node, ast.Return) or not isinstance(node.value, ast.ListComp):
                    continue
                generators = node.value.generators
                if not generators or not isinstance(generators[0].iter, ast.Name):
                    continue
                if generators[0].iter.id not in argument_names:
                    continue
                if any(
                    isinstance(inner, ast.Compare)
                    and any(isinstance(op, (ast.In, ast.NotIn)) for op in inner.ops)
                    for inner in ast.walk(node.value)
                ):
                    continue
                direct_input_lists.append(node)
        if need_unique and direct_input_lists:
            gaps.append(
                "The request explicitly requires first-seen uniqueness, but a "
                "bare list comprehension preserves duplicates. Track seen values "
                "and test repeated eligible items."
            )
    return gaps


def find_missing_numeric_rules(
    prompt: str, changes: list[dict[str, Any]],
) -> list[str]:
    """Catch direct numeric edge omissions before accepting a fast preview."""

    require_bool_rejection = bool(re.search(
        r"\breject\b.{0,50}\bbool(?:ean)?\b|\bbool(?:ean)?\b.{0,50}\breject\b",
        prompt, flags=re.I,
    ))
    require_inclusive = bool(re.search(
        r"\binclusive\b.{0,40}\bframes?\b|\bframes?\b.{0,40}\binclusive\b",
        prompt, flags=re.I,
    ))
    if not (require_bool_rejection or require_inclusive):
        return []
    gaps: list[str] = []
    for change in changes:
        if change.get("action") not in {"replace_symbol", "replace_text"}:
            continue
        if Path(str(change.get("path") or "")).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(str(change.get("new_content") or ""))
        except SyntaxError:
            continue
        nodes = list(ast.walk(tree))
        if require_bool_rejection:
            bool_guard = any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "isinstance"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Name)
                and node.args[1].id == "bool"
                or isinstance(node, ast.Compare)
                and any(isinstance(op, ast.Is) for op in node.ops)
                and any(
                    isinstance(part, ast.Name) and part.id == "int"
                    for part in (node.left, *node.comparators)
                )
                for node in nodes
            )
            if not bool_guard:
                gaps.append(
                    "The request explicitly rejects boolean bounds, but the "
                    "implementation has no bool exclusion. Python bool is an "
                    "int subclass; reject it before integer validation."
                )
        if require_inclusive and any(
            isinstance(node, ast.Return)
            and isinstance(node.value, ast.BinOp)
            and isinstance(node.value.op, ast.Sub)
            for node in nodes
        ):
            gaps.append(
                "The request specifies an inclusive frame count. A direct "
                "`end - start` return omits the final frame; return "
                "`end - start + 1` and test equal start/end."
            )
    return gaps


def find_unreal_path_errors(
    prompt: str, changes: list[dict[str, Any]],
) -> list[str]:
    """Catch a proven /Game prefix ordering error in a scoped path edit."""

    if not re.search(r"(?:duplicate|exactly one).{0,20}/Game", prompt, flags=re.I):
        return []
    gaps = []
    for change in changes:
        if change.get("action") not in {"replace_symbol", "replace_text"}:
            continue
        if Path(str(change.get("path") or "")).name.startswith("test_"):
            continue
        try:
            nodes = list(ast.walk(ast.parse(str(change.get("new_content") or ""))))
        except SyntaxError:
            continue
        slash_strips = [
            node for node in nodes
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == "folder"
                    for target in node.targets)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Attribute)
            and node.value.func.attr in {"strip", "lstrip"}
            and node.value.args
            and isinstance(node.value.args[0], ast.Constant)
            and node.value.args[0].value == "/"
        ]
        leading_prefix_checks = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "folder"
            and node.func.attr == "startswith"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and str(node.args[0].value).startswith("/Game")
        ]
        if any(strip.lineno < check.lineno
               for strip in slash_strips for check in leading_prefix_checks):
            gaps.append(
                "The folder loses its leading slash before checking whether "
                "it starts with /Game, so the duplicate-prefix check cannot "
                "match. Normalize the prefix before stripping outer slashes; "
                "test both relative and /Game folders."
            )
    return gaps


def find_missing_id_selection(
    prompt: str, changes: list[dict[str, Any]],
) -> list[str]:
    """Reject returning sorted input mappings when their IDs were requested."""

    if not (
        re.search(r"\breturn\s+\w+\s+ids?\b", prompt, flags=re.I)
        and re.search(r"\bmappings?\b", prompt, flags=re.I)
    ):
        return []
    gaps = []
    for change in changes:
        if change.get("action") not in {"replace_symbol", "replace_text"}:
            continue
        if Path(str(change.get("path") or "")).name.startswith("test_"):
            continue
        try:
            nodes = ast.walk(ast.parse(str(change.get("new_content") or "")))
        except SyntaxError:
            continue
        if any(
            isinstance(node, ast.Return)
            and isinstance(node.value, ast.Call)
            and isinstance(node.value.func, ast.Name)
            and node.value.func.id == "sorted"
            and node.value.args
            and isinstance(node.value.args[0], ast.Name)
            for node in nodes
        ):
            gaps.append(
            "The request asks for IDs, but returning sorted(input records) "
            "returns mappings. Project each sorted record to its ID "
                "and test the exact list of IDs."
            )
    return gaps
