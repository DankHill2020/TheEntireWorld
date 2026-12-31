"""Repair expectations using observed runtime failures."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_symbol_repair


def _repair_stale_boolean_existence_assertion(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], str]:
    """Remove a negation contradicted by a proven existence-return contract."""

    diagnostics = "\n".join(str(error) for error in errors)
    frames = re.findall(
        r'File "([^"]+)", line (\d+), in '
        r"([A-Za-z_][A-Za-z0-9_]*)",
        diagnostics,
    )
    if not frames or "AssertionError" not in diagnostics:
        return generated_files, ""
    failure_path, failure_line_text, failure_callable = frames[-1]
    failure_line = int(failure_line_text)
    for path, _original, source in generated_files:
        if Path(path).name.casefold() != Path(failure_path).name.casefold():
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        verification = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == failure_callable
                and node.lineno <= failure_line
                <= getattr(node, "end_lineno", node.lineno)
            ),
            None,
        )
        if verification is None:
            continue
        failing_assert = next(
            (
                node
                for node in ast.walk(verification)
                if isinstance(node, ast.Assert)
                and node.lineno <= failure_line
                <= getattr(node, "end_lineno", node.lineno)
            ),
            None,
        )
        if failing_assert is None:
            continue
        negated = (
            isinstance(failing_assert.test, ast.UnaryOp)
            and isinstance(failing_assert.test.op, ast.Not)
            and isinstance(failing_assert.test.operand, ast.Call)
        )
        positive = isinstance(failing_assert.test, ast.Call)
        if not negated and not positive:
            continue
        call = (
            failing_assert.test.operand
            if negated
            else failing_assert.test
        )
        if (
            not isinstance(call.func, ast.Attribute)
            or not isinstance(call.func.value, ast.Name)
            or len(call.args) != 1
            or not isinstance(call.args[0], ast.Constant)
        ):
            continue
        receiver_name = call.func.value.id
        method_name = call.func.attr
        key_value = call.args[0].value
        if not re.search(
            rf"\b{re.escape(method_name)}\s*\([^)]*\)\s*->\s*bool\b"
            r"[^.;\n]{0,120}\breturns?\s+whether\b"
            r"[^.;\n]{0,80}\bexist(?:s|ed)?\b",
            request_prompt,
            flags=re.IGNORECASE,
        ):
            continue
        constructor = next(
            (
                statement.value
                for statement in reversed(verification.body)
                if isinstance(statement, (ast.Assign, ast.AnnAssign))
                and getattr(statement, "lineno", failure_line) < failure_line
                and any(
                    isinstance(target, ast.Name)
                    and target.id == receiver_name
                    for target in (
                        statement.targets
                        if isinstance(statement, ast.Assign)
                        else [statement.target]
                    )
                )
                and isinstance(statement.value, ast.Call)
                and statement.value.args
                and isinstance(statement.value.args[0], ast.Dict)
            ),
            None,
        )
        if constructor is None:
            continue
        initial_mapping = constructor.args[0]
        key_exists = any(
            isinstance(key, ast.Constant) and key.value == key_value
            for key in initial_mapping.keys
        )
        invalidating_call = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == receiver_name
            and node.func.attr
            in {method_name, "clear", "delete", "discard", "pop", "remove"}
            and getattr(node, "lineno", failure_line) < failure_line
            for node in ast.walk(verification)
        )
        if negated:
            if not key_exists or invalidating_call:
                continue
            failing_assert.test = call
            repair_description = (
                f"removed one stale negation from the existence assertion for "
                f"`{method_name}`"
            )
        else:
            if key_exists:
                continue
            replacement_key = next(
                (
                    key.value
                    for key in initial_mapping.keys
                    if isinstance(key, ast.Constant)
                    and not any(
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == receiver_name
                        and node.func.attr
                        in {method_name, "delete", "discard", "pop", "remove"}
                        and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and node.args[0].value == key.value
                        and getattr(node, "lineno", failure_line) < failure_line
                        for node in ast.walk(verification)
                    )
                ),
                None,
            )
            if replacement_key is None:
                continue
            call.args[0] = ast.copy_location(
                ast.Constant(value=replacement_key),
                call.args[0],
            )
            repair_description = (
                f"replaced one absent fixture key with an existing key in the "
                f"positive `{method_name}` assertion"
            )
        ast.fix_missing_locations(verification)
        repair_symbol = failure_callable
        parent_class = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef)
                and verification in node.body
            ),
            None,
        )
        if parent_class is not None:
            repair_symbol = f"{parent_class.name}.{failure_callable}"
        updated, splice_errors = apply_project_edit_generated_symbol_repair(
            generated_files,
            path=path,
            symbol=repair_symbol,
            replacement_response=ast.unparse(verification),
            forbidden_names=[],
        )
        if not splice_errors and updated != generated_files:
            return (
                updated,
                f"{Path(path).name}:{failure_callable} {repair_description}",
            )
    return generated_files, ""


def _repair_called_approved_property(
    validation_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    implementation_plan: dict[str, Any],
) -> tuple[list[tuple[str, str, str]], str]:
    """Replace a zero-argument call to an approved property in verification."""

    approved_properties = {
        str(property_name)
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, dict)
        for property_name in (
            (chunk.get("declaration_contract") or {}).get("properties") or []
        )
        if str(property_name)
    }
    diagnostics = "\n".join(str(error) for error in errors)
    frames = re.findall(
        r'File "([^"]+)", line (\d+), in '
        r"([A-Za-z_][A-Za-z0-9_]*)",
        diagnostics,
    )
    if (
        not approved_properties
        or not frames
        or "object is not callable" not in diagnostics
    ):
        return validation_files, ""
    failure_path, failure_line_text, failure_callable = frames[-1]
    failure_line = int(failure_line_text)
    for path, _original, source in validation_files:
        if Path(path).name.casefold() != Path(failure_path).name.casefold():
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        callable_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
        callable_symbol = ""
        for node in tree.body:
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == failure_callable
            ):
                callable_node = node
                callable_symbol = node.name
                break
            if isinstance(node, ast.ClassDef):
                member = next(
                    (
                        child
                        for child in node.body
                        if isinstance(
                            child,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and child.name == failure_callable
                    ),
                    None,
                )
                if member is not None:
                    callable_node = member
                    callable_symbol = f"{node.name}.{member.name}"
                    break
        if callable_node is None:
            continue

        class PropertyCallRepair(ast.NodeTransformer):
            changed = False

            def visit_Call(self, node: ast.Call) -> ast.AST:
                node = self.generic_visit(node)
                if (
                    node.lineno <= failure_line
                    <= getattr(node, "end_lineno", node.lineno)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in approved_properties
                    and not node.args
                    and not node.keywords
                ):
                    self.changed = True
                    return ast.copy_location(node.func, node)
                return node

        transformer = PropertyCallRepair()
        transformed = transformer.visit(callable_node)
        if not transformer.changed:
            continue
        ast.fix_missing_locations(transformed)
        updated, splice_errors = apply_project_edit_generated_symbol_repair(
            validation_files,
            path=path,
            symbol=callable_symbol,
            replacement_response=ast.unparse(transformed),
            forbidden_names=[],
        )
        if not splice_errors and updated != validation_files:
            return (
                updated,
                f"{Path(path).name}:{callable_symbol} replaced one call to "
                "an approved property with property access",
            )
    return validation_files, ""


def _repair_stale_longest_prefix_expectation(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], str]:
    """Repair a literal lookup expectation from a longest-prefix contract."""

    diagnostics = "\n".join(str(error) for error in errors)
    frames = re.findall(
        r'File "([^"]+)", line (\d+), in '
        r"([A-Za-z_][A-Za-z0-9_]*)",
        diagnostics,
    )
    if (
        "AssertionError" not in diagnostics
        or not re.search(
            r"\blongest\s+matching\s+prefix\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    ):
        return generated_files, ""
    failure_path = ""
    failure_line = 0
    failure_callable = ""
    expected_literal: Any = None
    expected_literal_is_known = False
    if frames:
        failure_path, failure_line_text, failure_callable = frames[-1]
        failure_line = int(failure_line_text)
    else:
        callable_match = re.search(
            r"\b(test_[A-Za-z_][A-Za-z0-9_]*)\s+\(",
            diagnostics,
        )
        literal_match = re.search(
            r"!=\s*(?P<literal>'[^'\n]*'|\"[^\"\n]*\"|"
            r"-?\d+(?:\.\d+)?|True|False|None)",
            diagnostics,
        )
        if callable_match is None or literal_match is None:
            return generated_files, ""
        failure_callable = callable_match.group(1)
        try:
            expected_literal = ast.literal_eval(literal_match.group("literal"))
            expected_literal_is_known = True
        except (SyntaxError, ValueError):
            return generated_files, ""
    for path, _original, source in generated_files:
        if (
            failure_path
            and Path(path).name.casefold() != Path(failure_path).name.casefold()
        ):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        verification = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == failure_callable
                and (
                    not failure_line
                    or node.lineno <= failure_line
                    <= getattr(node, "end_lineno", node.lineno)
                )
            ),
            None,
        )
        if verification is not None and not failure_line:
            matching_assertions = [
                node
                for node in ast.walk(verification)
                if isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Attribute)
                and node.value.func.attr == "assertEqual"
                and len(node.value.args) >= 2
                and isinstance(node.value.args[0], ast.Call)
                and isinstance(node.value.args[1], ast.Constant)
                and expected_literal_is_known
                and node.value.args[1].value == expected_literal
            ]
            if len(matching_assertions) != 1:
                continue
            failure_line = matching_assertions[0].lineno
        failing_assert = next(
            (
                node
                for node in ast.walk(verification)
                if isinstance(node, ast.Assert)
                and node.lineno <= failure_line
                <= getattr(node, "end_lineno", node.lineno)
            ),
            None,
        ) if verification is not None else None
        lookup_call: ast.Call | None = None
        expected_node: ast.Constant | None = None
        if (
            failing_assert is not None
            and isinstance(failing_assert.test, ast.Compare)
            and len(failing_assert.test.ops) == 1
            and isinstance(failing_assert.test.ops[0], ast.Eq)
            and len(failing_assert.test.comparators) == 1
            and isinstance(failing_assert.test.comparators[0], ast.Constant)
            and isinstance(failing_assert.test.left, ast.Call)
        ):
            lookup_call = failing_assert.test.left
            expected_node = failing_assert.test.comparators[0]
        if lookup_call is None and verification is not None:
            failing_assert_equal = next(
                (
                    node.value
                    for node in ast.walk(verification)
                    if isinstance(node, ast.Expr)
                    and node.lineno <= failure_line
                    <= getattr(node, "end_lineno", node.lineno)
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and node.value.func.attr == "assertEqual"
                    and len(node.value.args) >= 2
                    and isinstance(node.value.args[0], ast.Call)
                    and isinstance(node.value.args[1], ast.Constant)
                ),
                None,
            )
            if failing_assert_equal is not None:
                lookup_call = failing_assert_equal.args[0]
                expected_node = failing_assert_equal.args[1]
        if verification is None or lookup_call is None or expected_node is None:
            continue
        if (
            not isinstance(lookup_call.func, ast.Attribute)
            or not isinstance(lookup_call.func.value, ast.Name)
            or len(lookup_call.args) != 1
            or not isinstance(lookup_call.args[0], ast.Constant)
            or not isinstance(lookup_call.args[0].value, str)
        ):
            continue
        receiver_name = lookup_call.func.value.id
        method_name = lookup_call.func.attr
        lookup_value = lookup_call.args[0].value
        if not re.search(
            rf"\b{re.escape(method_name)}\s*\([^)]*\)"
            r"[^.;\n]{0,160}\blongest\s+matching\s+prefix\b",
            request_prompt,
            flags=re.IGNORECASE,
        ):
            continue
        constructor = next(
            (
                statement.value
                for statement in reversed(verification.body)
                if isinstance(statement, (ast.Assign, ast.AnnAssign))
                and getattr(statement, "lineno", failure_line) < failure_line
                and any(
                    isinstance(target, ast.Name)
                    and target.id == receiver_name
                    for target in (
                        statement.targets
                        if isinstance(statement, ast.Assign)
                        else [statement.target]
                    )
                )
                and isinstance(statement.value, ast.Call)
                and statement.value.args
                and isinstance(statement.value.args[0], ast.Dict)
            ),
            None,
        )
        if constructor is None:
            continue
        literal_routes = [
            (key.value, value.value)
            for key, value in zip(
                constructor.args[0].keys,
                constructor.args[0].values,
            )
            if isinstance(key, ast.Constant)
            and isinstance(key.value, str)
            and isinstance(value, ast.Constant)
        ]
        matches = [
            (prefix, target)
            for prefix, target in literal_routes
            if lookup_value.startswith(prefix)
        ]
        if not matches:
            continue
        expected_target = max(matches, key=lambda item: len(item[0]))[1]
        current_expected = expected_node.value
        if current_expected == expected_target:
            continue
        replacement_expected = ast.copy_location(
            ast.Constant(value=expected_target),
            expected_node,
        )
        if failing_assert is not None:
            failing_assert.test.comparators[0] = replacement_expected
        else:
            failing_assert_equal.args[1] = replacement_expected
        ast.fix_missing_locations(verification)
        repair_symbol = failure_callable
        parent_class = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef)
                and verification in node.body
            ),
            None,
        )
        if parent_class is not None:
            repair_symbol = f"{parent_class.name}.{failure_callable}"
        updated, splice_errors = apply_project_edit_generated_symbol_repair(
            generated_files,
            path=path,
            symbol=repair_symbol,
            replacement_response=ast.unparse(verification),
            forbidden_names=[],
        )
        if not splice_errors and updated != generated_files:
            return (
                updated,
                f"{Path(path).name}:{repair_symbol} replaced one stale "
                "literal expectation using the approved longest-prefix rule",
            )
    return generated_files, ""


def _repair_uninvoked_mock_callback(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], str]:
    """Invoke an AST-proven callback emitter before a zero-call mock assertion."""

    diagnostics = "\n".join(str(error) for error in errors)
    if not re.search(
        r"Expected ['\"]?mock['\"]? to be called once\. Called 0 times\.",
        diagnostics,
        flags=re.IGNORECASE,
    ):
        return generated_files, ""

    updated = list(generated_files)
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        classes = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        }
        callback_emitters: dict[str, dict[int, str]] = {}
        for class_name, class_node in classes.items():
            initializer = next(
                (
                    node
                    for node in class_node.body
                    if isinstance(node, ast.FunctionDef)
                    and node.name == "__init__"
                ),
                None,
            )
            if initializer is None:
                continue
            parameters = [
                argument.arg
                for argument in initializer.args.args
                if argument.arg != "self"
            ]
            callback_attributes: dict[int, str] = {}
            for assignment in ast.walk(initializer):
                if not isinstance(assignment, ast.Assign):
                    continue
                if not isinstance(assignment.value, ast.Name):
                    continue
                if assignment.value.id not in parameters:
                    continue
                parameter_index = parameters.index(assignment.value.id)
                for target in assignment.targets:
                    if (
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                        and "callback" in target.attr.casefold()
                    ):
                        callback_attributes[parameter_index] = target.attr
            emitter_by_parameter: dict[int, str] = {}
            for parameter_index, attribute_name in callback_attributes.items():
                for method in class_node.body:
                    if (
                        not isinstance(method, ast.FunctionDef)
                        or method.name == "__init__"
                    ):
                        continue
                    if any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "self"
                        and call.func.attr == attribute_name
                        for call in ast.walk(method)
                    ):
                        emitter_by_parameter[parameter_index] = method.name
                        break
            if emitter_by_parameter:
                callback_emitters[class_name] = emitter_by_parameter

        for verification in [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and any(
                isinstance(child, ast.Assert)
                or (
                    isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and child.func.attr.startswith("assert_called")
                )
                for child in ast.walk(node)
            )
        ]:
            callback_names = {
                target.id
                for statement in verification.body
                if isinstance(statement, ast.Assign)
                and isinstance(statement.value, ast.Call)
                and (
                    isinstance(statement.value.func, ast.Name)
                    and statement.value.func.id in {"Mock", "MagicMock"}
                )
                for target in statement.targets
                if isinstance(target, ast.Name)
            }
            if not callback_names:
                continue
            instance_candidates: list[tuple[int, str, str]] = []
            for statement_index, statement in enumerate(verification.body):
                if (
                    not isinstance(statement, ast.Assign)
                    or len(statement.targets) != 1
                    or not isinstance(statement.targets[0], ast.Name)
                    or not isinstance(statement.value, ast.Call)
                    or not isinstance(statement.value.func, ast.Name)
                    or statement.value.func.id not in callback_emitters
                ):
                    continue
                class_name = statement.value.func.id
                for parameter_index, emitter_name in callback_emitters[
                    class_name
                ].items():
                    callback_argument = (
                        statement.value.args[parameter_index]
                        if parameter_index < len(statement.value.args)
                        else None
                    )
                    if (
                        isinstance(callback_argument, ast.Name)
                        and callback_argument.id in callback_names
                    ):
                        instance_candidates.append(
                            (
                                statement_index,
                                statement.targets[0].id,
                                emitter_name,
                            )
                        )
            for assertion_index, statement in enumerate(verification.body):
                if (
                    not isinstance(statement, ast.Expr)
                    or not isinstance(statement.value, ast.Call)
                    or not isinstance(statement.value.func, ast.Attribute)
                    or not statement.value.func.attr.startswith("assert_called")
                    or not isinstance(statement.value.func.value, ast.Name)
                    or statement.value.func.value.id not in callback_names
                ):
                    continue
                preceding = [
                    candidate
                    for candidate in instance_candidates
                    if candidate[0] < assertion_index
                ]
                if not preceding:
                    continue
                instance_index, instance_name, emitter_name = preceding[-1]
                already_called = any(
                    isinstance(candidate_statement, ast.Expr)
                    and isinstance(candidate_statement.value, ast.Call)
                    and isinstance(
                        candidate_statement.value.func,
                        ast.Attribute,
                    )
                    and isinstance(
                        candidate_statement.value.func.value,
                        ast.Name,
                    )
                    and candidate_statement.value.func.value.id == instance_name
                    and candidate_statement.value.func.attr == emitter_name
                    for candidate_statement in verification.body[
                        instance_index + 1:assertion_index
                    ]
                )
                if already_called:
                    continue
                source_lines = source.splitlines(keepends=True)
                insertion_line = statement.lineno - 1
                indentation = re.match(
                    r"\s*",
                    source_lines[insertion_line],
                ).group(0)
                source_lines.insert(
                    insertion_line,
                    f"{indentation}{instance_name}.{emitter_name}()\n",
                )
                repaired_source = "".join(source_lines)
                try:
                    compile(
                        ast.parse(repaired_source, filename=path),
                        path,
                        "exec",
                    )
                except (SyntaxError, ValueError):
                    return generated_files, ""
                updated[file_index] = (path, original, repaired_source)
                return (
                    updated,
                    f"{Path(path).name}:{verification.name} invoked the "
                    f"AST-proven callback emitter {instance_name}."
                    f"{emitter_name} before its mock assertion",
                )
    return generated_files, ""


def _repair_insufficient_fake_clock_advance(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], str]:
    """Raise a literal fake-clock advance proven too small for expected items."""

    diagnostics = "\n".join(str(error) for error in errors)
    if "AssertionError" not in diagnostics:
        return generated_files, ""
    updated = list(generated_files)
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for verification in [
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
        ]:
            body = verification.body
            for assertion_index, statement in enumerate(body):
                if (
                    not isinstance(statement, ast.Assert)
                    or not isinstance(statement.test, ast.Compare)
                    or len(statement.test.ops) != 1
                    or not isinstance(statement.test.ops[0], ast.Eq)
                    or len(statement.test.comparators) != 1
                    or not isinstance(
                        statement.test.comparators[0],
                        (ast.List, ast.Tuple),
                    )
                ):
                    continue
                result_call = next(
                    (
                        node
                        for node in ast.walk(statement.test.left)
                        if isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                    ),
                    None,
                )
                if result_call is None:
                    continue
                expected_values = {
                    ast.literal_eval(element)
                    for element in statement.test.comparators[0].elts
                    if isinstance(element, ast.Constant)
                }
                if not expected_values:
                    continue
                instance_name = result_call.func.value.id
                instance_assignments = [
                    (index, candidate)
                    for index, candidate in enumerate(body[:assertion_index])
                    if isinstance(candidate, ast.Assign)
                    and len(candidate.targets) == 1
                    and isinstance(candidate.targets[0], ast.Name)
                    and candidate.targets[0].id == instance_name
                    and isinstance(candidate.value, ast.Call)
                ]
                if not instance_assignments:
                    continue
                instance_index, instance_assignment = instance_assignments[-1]
                if (
                    not instance_assignment.value.args
                    or not isinstance(
                        instance_assignment.value.args[0],
                        ast.Name,
                    )
                ):
                    continue
                clock_name = instance_assignment.value.args[0].id
                required_delays: list[float] = []
                for candidate in body[
                    instance_index + 1:assertion_index
                ]:
                    if (
                        not isinstance(candidate, ast.Expr)
                        or not isinstance(candidate.value, ast.Call)
                        or not isinstance(
                            candidate.value.func,
                            ast.Attribute,
                        )
                        or not isinstance(
                            candidate.value.func.value,
                            ast.Name,
                        )
                        or candidate.value.func.value.id != instance_name
                        or len(candidate.value.args) < 2
                        or not isinstance(
                            candidate.value.args[0],
                            ast.Constant,
                        )
                        or candidate.value.args[0].value
                        not in expected_values
                        or not isinstance(
                            candidate.value.args[1],
                            ast.Constant,
                        )
                        or not isinstance(
                            candidate.value.args[1].value,
                            (int, float),
                        )
                    ):
                        continue
                    required_delays.append(
                        float(candidate.value.args[1].value)
                    )
                if not required_delays:
                    continue
                required_advance = max(required_delays)
                advance_calls = [
                    candidate.value
                    for candidate in body[
                        instance_index + 1:assertion_index
                    ]
                    if isinstance(candidate, ast.Expr)
                    and isinstance(candidate.value, ast.Call)
                    and isinstance(
                        candidate.value.func,
                        ast.Attribute,
                    )
                    and isinstance(
                        candidate.value.func.value,
                        ast.Name,
                    )
                    and candidate.value.func.value.id == clock_name
                    and candidate.value.func.attr in {
                        "advance",
                        "advance_by",
                    }
                    and candidate.value.args
                    and isinstance(
                        candidate.value.args[0],
                        ast.Constant,
                    )
                    and isinstance(
                        candidate.value.args[0].value,
                        (int, float),
                    )
                ]
                if not advance_calls:
                    source_lines = source.splitlines(keepends=True)
                    assertion_line_index = statement.lineno - 1
                    assertion_line = source_lines[assertion_line_index]
                    indentation = assertion_line[:statement.col_offset]
                    replacement = (
                        str(int(required_advance))
                        if required_advance.is_integer()
                        else repr(required_advance)
                    )
                    source_lines.insert(
                        assertion_line_index,
                        f"{indentation}{clock_name}.advance({replacement})\n",
                    )
                    repaired_source = "".join(source_lines)
                    try:
                        compile(
                            ast.parse(repaired_source, filename=path),
                            path,
                            "exec",
                        )
                    except (SyntaxError, ValueError):
                        return generated_files, ""
                    updated[file_index] = (path, original, repaired_source)
                    return (
                        updated,
                        f"{Path(path).name}:{verification.name} inserted the "
                        f"AST-proven fake-clock advance of {required_advance:g}",
                    )
                advance_call = advance_calls[-1]
                current_advance = float(advance_call.args[0].value)
                if current_advance >= required_advance:
                    continue
                value_node = advance_call.args[0]
                source_lines = source.splitlines(keepends=True)
                line_index = value_node.lineno - 1
                line = source_lines[line_index]
                replacement = (
                    str(int(required_advance))
                    if required_advance.is_integer()
                    else repr(required_advance)
                )
                source_lines[line_index] = (
                    line[:value_node.col_offset]
                    + replacement
                    + line[int(value_node.end_col_offset or value_node.col_offset):]
                )
                repaired_source = "".join(source_lines)
                try:
                    compile(
                        ast.parse(repaired_source, filename=path),
                        path,
                        "exec",
                    )
                except (SyntaxError, ValueError):
                    return generated_files, ""
                updated[file_index] = (path, original, repaired_source)
                return (
                    updated,
                    f"{Path(path).name}:{verification.name} raised the "
                    f"AST-proven fake-clock advance from {current_advance:g} "
                    f"to {required_advance:g}",
                )
    return generated_files, ""
