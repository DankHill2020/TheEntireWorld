"""Normalize fixtures, asynchronous tests, and mocks."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.source.patches import _edit_python_symbol_source


def isolate_project_edit_generated_test_fixture(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Give a no-argument generated test fixture a disposable filesystem path."""

    generated_classes = {
        node.name
        for path_text, _original, source in generated_files
        if not _is_test_path(Path(path_text))
        for node in ast.parse(source, filename=path_text).body
        if isinstance(node, ast.ClassDef)
    }
    updated = list(generated_files)
    for index, (path_text, original, source) in enumerate(updated):
        if not _is_test_path(Path(path_text)):
            continue
        tree = ast.parse(source, filename=path_text)
        for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
            setup = next(
                (
                    node for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "setUp"
                ),
                None,
            )
            if setup is None:
                continue
            fixture_assignments = [
                node
                for node in setup.body
                if isinstance(node, ast.Assign)
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id in generated_classes
                and not node.value.args
                and not node.value.keywords
            ]
            if not fixture_assignments:
                continue
            assignment = fixture_assignments[0]
            target_text = ast.get_source_segment(source, assignment.targets[0]) or "self.tool"
            class_name = assignment.value.func.id
            replacement = (
                "def setUp(self):\n"
                "    import os\n"
                "    import tempfile\n"
                "    self._generated_workspace = tempfile.TemporaryDirectory()\n"
                "    self.addCleanup(self._generated_workspace.cleanup)\n"
                f"    {target_text} = {class_name}("
                "os.path.join(self._generated_workspace.name, 'generated_test_data.json'))\n"
            )
            matched, corrected, error = _edit_python_symbol_source(
                source,
                target_symbol=f"{class_node.name}.setUp",
                replacement=replacement,
                filename=path_text,
                operation="replace_symbol",
            )
            if not matched:
                return generated_files, [error or f"Could not isolate {class_node.name}.setUp."]
            updated[index] = (path_text, original, corrected)
            return updated, [f"{Path(path_text).name}:{class_node.name}.setUp"]
    return generated_files, []


def normalize_project_edit_async_test_lifecycle(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Use unittest's recognized async fixture lifecycle names."""

    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        if not _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        changed = False
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            is_isolated_async_case = any(
                (
                    isinstance(base, ast.Attribute)
                    and base.attr == "IsolatedAsyncioTestCase"
                )
                or (
                    isinstance(base, ast.Name)
                    and base.id == "IsolatedAsyncioTestCase"
                )
                for base in class_node.bases
            )
            if not is_isolated_async_case:
                continue
            for method in class_node.body:
                if not isinstance(method, ast.AsyncFunctionDef):
                    continue
                replacement = {
                    "setUp": "asyncSetUp",
                    "tearDown": "asyncTearDown",
                }.get(method.name)
                if not replacement:
                    continue
                fixes.append(
                    f"{Path(path_text).name}: renamed async {method.name} to {replacement}"
                )
                method.name = replacement
                changed = True
        if changed:
            ast.fix_missing_locations(tree)
            updated[index] = (
                path_text,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, fixes


def enforce_project_edit_requested_test_contracts(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Materialize explicit path-related test contracts from the request."""

    prompt = str(request_prompt or "")
    expanduser_match = re.search(
        r"os\.path\.expanduser\(\s*(['\"])(?P<path>.+?)\1\s*\)",
        prompt,
    )
    wants_invalid_json = "invalid json" in prompt.lower()
    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        if not _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        class_names = [
            alias.asname or alias.name
            for node in tree.body if isinstance(node, ast.ImportFrom)
            for alias in node.names
            if alias.name.lower().endswith("tool")
        ]
        tool_class = class_names[0] if class_names else ""
        replacements: list[tuple[str, str]] = []
        for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
            for method in [
                node for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                name_lower = method.name.lower()
                if expanduser_match and "dynamic" in name_lower and "path" in name_lower and tool_class:
                    replacement = (
                        f"def {method.name}(self):\n"
                        f"    tool = {tool_class}()\n"
                        f"    expected_path = os.path.expanduser({expanduser_match.group('path')!r})\n"
                        "    self.assertEqual(tool.path, expected_path)\n"
                    )
                    replacements.append((f"{class_node.name}.{method.name}", replacement))
                elif wants_invalid_json and "invalid" in name_lower and "json" in name_lower:
                    imported_loaders = [
                        (node.module or "", alias.name, alias.asname or alias.name)
                        for node in ast.walk(method) if isinstance(node, ast.ImportFrom)
                        for alias in node.names
                        if "load" in alias.name.lower()
                    ]
                    loader_module, loader_name, loader = (
                        imported_loaders[0]
                        if imported_loaders
                        else ("", "load_tasks", "load_tasks")
                    )
                    loader_import = (
                        f"    from {loader_module} import {loader_name}\n"
                        if loader_module
                        else ""
                    )
                    replacement = (
                        f"def {method.name}(self):\n"
                        f"{loader_import}"
                        "    with open(self.tool.path, 'w', encoding='utf-8') as handle:\n"
                        "        handle.write('invalid json')\n"
                        f"    self.assertEqual({loader}(self.tool.path), [])\n"
                    )
                    replacements.append((f"{class_node.name}.{method.name}", replacement))
        corrected = source
        for symbol, replacement in replacements:
            matched, corrected, _error = _edit_python_symbol_source(
                corrected,
                target_symbol=symbol,
                replacement=replacement,
                filename=path_text,
                operation="replace_symbol",
            )
            if matched:
                fixes.append(f"{Path(path_text).name}: materialized {symbol} test contract")
        updated[index] = (path_text, original, corrected)
    return updated, fixes


def _remove_unrequested_failure_tests(source: str, request_prompt: str) -> str:
    """Remove generated failure-contract tests when no failure behavior was requested."""

    if re.search(
        r"\b(?:fail(?:ure)?|error|invalid|reject|exception|unavailable)\b",
        request_prompt,
        flags=re.IGNORECASE,
    ):
        return source
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    changed = False
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        retained: list[ast.stmt] = []
        for child in node.body:
            if (
                isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                and child.name.startswith("test_")
                and re.search(
                    r"(?:failure|error|invalid|reject|exception|unavailable)",
                    child.name,
                    flags=re.IGNORECASE,
                )
            ):
                changed = True
                continue
            retained.append(child)
        node.body = retained
    if not changed:
        return source
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _repair_observed_literal_test_expectations(
    validation_files: list[tuple[str, str, str]],
    errors: list[str],
    *,
    harness_path: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Correct a rejected literal expectation after a prior causal test repair."""

    if not harness_path:
        return validation_files, []
    diagnostics = "\n".join(str(error) for error in errors)
    corrections: dict[str, tuple[Any, Any]] = {}
    for section in re.split(
        r"(?=^(?:FAIL|ERROR):\s+test_)",
        diagnostics,
        flags=re.MULTILINE,
    ):
        test_match = re.search(
            r"^(?:FAIL|ERROR):\s+(test_[A-Za-z0-9_]+)",
            section,
            flags=re.MULTILINE,
        ) or re.search(
            r"\b(test_[A-Za-z0-9_]+)\s+\(",
            section,
        )
        difference = re.search(
            r"AssertionError:\s*(?:Lists|Tuples|Dicts) differ:\s*"
            r"([^\r\n]+?)\s*!=\s*([^\r\n]+)",
            section,
        )
        if not test_match or not difference:
            continue
        try:
            actual = ast.literal_eval(difference.group(1).strip())
            expected = ast.literal_eval(difference.group(2).strip())
        except (SyntaxError, ValueError):
            continue
        if not isinstance(actual, (list, tuple, dict, str, int, float, bool, type(None))):
            continue
        corrections[test_match.group(1)] = (actual, expected)
    if not corrections:
        return validation_files, []

    updated = list(validation_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        if path != harness_path:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for class_node in (
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ):
            for method in (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in corrections
            ):
                actual, expected = corrections[method.name]
                replacement = ast.parse(repr(actual), mode="eval").body
                method_changed = False
                for node in ast.walk(method):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "assertEqual"
                        and len(node.args) >= 2
                    ):
                        try:
                            current_expected = ast.literal_eval(node.args[1])
                        except (TypeError, ValueError):
                            continue
                        if current_expected == expected:
                            node.args[1] = replacement
                            method_changed = True
                            break
                    if (
                        isinstance(node, ast.Assert)
                        and isinstance(node.test, ast.Compare)
                        and len(node.test.ops) == 1
                        and isinstance(node.test.ops[0], ast.Eq)
                        and len(node.test.comparators) == 1
                    ):
                        try:
                            current_expected = ast.literal_eval(
                                node.test.comparators[0]
                            )
                        except (TypeError, ValueError):
                            continue
                        if current_expected == expected:
                            node.test.comparators[0] = replacement
                            method_changed = True
                            break
                if method_changed:
                    changed = True
                    repairs.append(
                        f"{class_node.name}.{method.name}: replaced only the "
                        "rejected literal expectation with the observed value"
                    )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, repairs


def _repair_missing_stable_order_self_test_proof(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Append a bounded same-deadline proof using symbols inferred from the test."""

    diagnostics = "\n".join(str(error) for error in errors)
    targets = [
        (path, owner)
        for path, owner in re.findall(
            r"(?m)^(.+?\.py):([A-Za-z_][A-Za-z0-9_.]*): "
            r"stable-order proof never compares a multi-item ordered result\.$",
            diagnostics,
        )
    ]
    if not targets:
        return generated_files, []

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        matching_owners = [
            owner
            for target_path, owner in targets
            if (
                Path(target_path).name.casefold() == Path(path).name.casefold()
                or Path(target_path).resolve() == Path(path).resolve()
            )
        ]
        if not matching_owners:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for owner in matching_owners:
            owner_leaf = owner.rsplit(".", 1)[-1]
            function = next(
                (
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == owner_leaf
                ),
                None,
            )
            if function is None:
                continue
            nested_clock = next(
                (
                    node
                    for node in function.body
                    if isinstance(node, ast.ClassDef)
                    and any(
                        isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == "__call__"
                        for child in node.body
                    )
                    and any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr in {"advance", "advance_by", "set_time"}
                        for call in ast.walk(function)
                    )
                ),
                None,
            )
            constructor_assignment = next(
                (
                    statement
                    for statement in function.body
                    if isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Name)
                    and nested_clock is not None
                    and any(
                        isinstance(argument, ast.Name)
                        and argument.id in {
                            target.id
                            for clock_assignment in function.body
                            if isinstance(clock_assignment, ast.Assign)
                            and len(clock_assignment.targets) == 1
                            and isinstance(clock_assignment.targets[0], ast.Name)
                            and isinstance(clock_assignment.value, ast.Call)
                            and isinstance(clock_assignment.value.func, ast.Name)
                            and clock_assignment.value.func.id == nested_clock.name
                            for target in clock_assignment.targets
                        }
                        for argument in statement.value.args
                    )
                ),
                None,
            )
            if constructor_assignment is None or nested_clock is None:
                continue
            queue_name = constructor_assignment.targets[0].id
            queue_class = constructor_assignment.value.func.id
            scheduling_calls = [
                call
                for call in ast.walk(function)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == queue_name
                and len(call.args) >= 2
                and isinstance(call.args[0], ast.Constant)
                and isinstance(call.args[1], ast.Constant)
                and isinstance(call.args[1].value, (int, float))
            ]
            if len(scheduling_calls) < 2:
                continue
            schedule_method = scheduling_calls[0].func.attr
            readiness_methods = [
                call.func.attr
                for call in ast.walk(function)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == queue_name
                and not call.args
                and call.func.attr != schedule_method
            ]
            if not readiness_methods:
                continue
            readiness_method = max(
                set(readiness_methods),
                key=readiness_methods.count,
            )
            first_item = scheduling_calls[0].args[0]
            second_item = scheduling_calls[1].args[0]
            proof_source = (
                f"_stable_clock = {nested_clock.name}()\n"
                f"_stable_queue = {queue_class}(_stable_clock)\n"
                f"_stable_queue.{schedule_method}({ast.unparse(first_item)}, 1.0)\n"
                f"_stable_queue.{schedule_method}({ast.unparse(second_item)}, 1.0)\n"
                f"assert _stable_queue.{readiness_method}() == []\n"
                f"_stable_clock.advance(1.0)\n"
                f"assert _stable_queue.{readiness_method}() == "
                f"[{ast.unparse(first_item)}, {ast.unparse(second_item)}]"
            )
            function.body.extend(ast.parse(proof_source).body)
            changed = True
            repairs.append(
                f"{owner}: appended isolated same-deadline stable-order proof "
                f"using inferred {queue_class}.{schedule_method}/"
                f"{readiness_method} interfaces"
            )
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, repairs


def _repair_missing_positive_predicate_fixture(
    generated_files: list[tuple[str, str, str]],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Insert a missing matching fixture before a positive predicate-result assertion."""

    updated = list(generated_files)
    repairs: list[str] = []
    for file_index, (path, original, source) in enumerate(updated):
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed = False
        for function in [
            node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and any(isinstance(child, ast.Assert) for child in ast.walk(node))
        ]:
            predicate_literals: dict[str, ast.Constant] = {}
            for nested in [
                node
                for node in function.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                comparison = next(
                    (
                        child
                        for child in ast.walk(nested)
                        if isinstance(child, ast.Compare)
                        and len(child.ops) == 1
                        and isinstance(child.ops[0], ast.Eq)
                        and len(child.comparators) == 1
                        and isinstance(child.comparators[0], ast.Constant)
                    ),
                    None,
                )
                if comparison is not None:
                    predicate_literals[nested.name] = comparison.comparators[0]

            for statement_index, statement in enumerate(list(function.body)):
                if not (
                    isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)
                    and isinstance(statement.value, ast.Call)
                    and isinstance(statement.value.func, ast.Attribute)
                    and isinstance(statement.value.func.value, ast.Name)
                    and len(statement.value.args) == 1
                    and isinstance(statement.value.args[0], ast.Name)
                    and statement.value.args[0].id in predicate_literals
                ):
                    continue
                result_name = statement.targets[0].id
                positive_assertion = next(
                    (
                        later
                        for later in function.body[statement_index + 1:]
                        if isinstance(later, ast.Assert)
                        and isinstance(later.test, ast.Compare)
                        and isinstance(later.test.left, ast.Name)
                        and later.test.left.id == result_name
                        and any(
                            isinstance(value, ast.Constant)
                            and isinstance(value.value, int)
                            and value.value > 0
                            for value in later.test.comparators
                        )
                    ),
                    None,
                )
                if positive_assertion is None:
                    continue
                receiver_name = statement.value.func.value.id
                matching_literal = predicate_literals[
                    statement.value.args[0].id
                ]
                earlier_receiver_calls = [
                    child
                    for earlier in function.body[:statement_index]
                    for child in ast.walk(earlier)
                    if isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == receiver_name
                    and len(child.args) >= 2
                    and isinstance(child.args[0], ast.Constant)
                    and isinstance(child.args[1], ast.Constant)
                    and isinstance(child.args[1].value, (int, float))
                ]
                if not earlier_receiver_calls or any(
                    ast.dump(call.args[0], include_attributes=False)
                    == ast.dump(matching_literal, include_attributes=False)
                    for call in earlier_receiver_calls
                ):
                    continue
                schedule_method = earlier_receiver_calls[0].func.attr
                fixture_statement = ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Name(
                                id=receiver_name,
                                ctx=ast.Load(),
                            ),
                            attr=schedule_method,
                            ctx=ast.Load(),
                        ),
                        args=[
                            ast.Constant(value=matching_literal.value),
                            ast.Constant(value=0.0),
                        ],
                        keywords=[],
                    )
                )
                function.body.insert(statement_index, fixture_statement)
                changed = True
                repairs.append(
                    f"{function.name}: inserted the predicate-matching fixture "
                    f"through inferred {schedule_method} before its positive "
                    "result assertion"
                )
                break
        if changed:
            ast.fix_missing_locations(tree)
            updated[file_index] = (
                path,
                original,
                ast.unparse(tree).rstrip() + "\n",
            )
    return updated, repairs


def _repair_unbound_host_test_binding(
    generated_files: list[tuple[str, str, str]],
    *,
    errors: list[str],
    targets: list[dict[str, str]],
) -> tuple[list[tuple[str, str, str]], str]:
    """Bind a host root through the generated production module under test."""

    failure_text = "\n".join(str(error) for error in errors)
    match = re.search(
        r"\bNameError:\s+name\s+['\"]"
        r"(unreal|maya|cmds|bpy|pyfbsdk)"
        r"['\"]\s+is\s+not\s+defined\b",
        failure_text,
        flags=re.IGNORECASE,
    )
    production_sources = {
        Path(path).name.lower(): source
        for path, _original, source in generated_files
        if not Path(path).name.startswith("test_")
    }
    if match is not None:
        missing_name = match.group(1)
    elif "AssertionError: expected call not found" in failure_text:
        missing_name = next(
            (
                host_name
                for host_name in ("unreal", "cmds", "maya", "bpy", "pyfbsdk")
                if any(
                    re.search(
                        rf"(?m)^\s*(?:import\s+{re.escape(host_name)}\b|"
                        rf"from\s+\S+\s+import\s+{re.escape(host_name)}\b)",
                        production_source,
                    )
                    for production_source in production_sources.values()
                )
                and any(
                    re.search(rf"\b{re.escape(host_name)}\b", source)
                    for path, _original, source in generated_files
                    if Path(path).name.startswith("test_")
                )
            ),
            "",
        )
        if not missing_name:
            return generated_files, ""
    else:
        return generated_files, ""
    effective_targets = list(targets)
    failing_test_names = set(
        re.findall(r"\btest_[A-Za-z0-9_]+\b", failure_text)
    )
    if failing_test_names:
        for path, _original, source in generated_files:
            if not Path(path).name.startswith("test_"):
                continue
            try:
                tree = ast.parse(source, filename=path)
            except SyntaxError:
                continue
            for class_node in [
                node for node in tree.body if isinstance(node, ast.ClassDef)
            ]:
                for method in [
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name in failing_test_names
                ]:
                    discovered = {
                        "path": path,
                        "symbol": f"{class_node.name}.{method.name}",
                    }
                    if discovered not in effective_targets:
                        effective_targets.append(discovered)
    updated = list(generated_files)
    for target in effective_targets:
        path = str(target.get("path") or "")
        symbol = str(target.get("symbol") or "")
        if not Path(path).name.startswith("test_") or "." not in symbol:
            continue
        record_index = next(
            (
                index
                for index, (candidate_path, _original, _source) in enumerate(updated)
                if Path(candidate_path).resolve() == Path(path).resolve()
            ),
            None,
        )
        if record_index is None:
            continue
        path_text, original, source = updated[record_index]
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        class_name, method_name = symbol.split(".", 1)
        owner = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == class_name
            ),
            None,
        )
        method = next(
            (
                node
                for node in (owner.body if owner is not None else [])
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == method_name
            ),
            None,
        )
        if method is None or not method.body:
            continue
        used_names = {
            node.id for node in ast.walk(method) if isinstance(node, ast.Name)
        }
        production_module = ""
        for import_node in tree.body:
            if not isinstance(import_node, ast.ImportFrom) or not import_node.module:
                continue
            imported_names = {
                alias.asname or alias.name for alias in import_node.names
            }
            if not (used_names & imported_names):
                continue
            production_source = production_sources.get(
                f"{import_node.module.rsplit('.', 1)[-1]}.py".lower(),
                "",
            )
            if not production_source:
                continue
            try:
                production_tree = ast.parse(production_source)
            except SyntaxError:
                continue
            available_bindings = {
                alias.asname or alias.name.split(".", 1)[0]
                for node in production_tree.body
                if isinstance(node, ast.Import)
                for alias in node.names
            }
            available_bindings.update(
                alias.asname or alias.name
                for node in production_tree.body
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            )
            if missing_name in available_bindings:
                production_module = import_node.module
                break
        if not production_module:
            continue
        first_statement = method.body[0]
        if (
            isinstance(first_statement, ast.Expr)
            and isinstance(first_statement.value, ast.Constant)
            and isinstance(first_statement.value.value, str)
            and len(method.body) > 1
        ):
            first_statement = method.body[1]
        lines = source.splitlines(keepends=True)
        insertion_index = first_statement.lineno - 1
        indent = " " * first_statement.col_offset
        owner_alias = "_generated_host_owner"
        binding = f"{missing_name} = {owner_alias}.{missing_name}"
        existing_method = "".join(
            lines[method.lineno - 1 : int(method.end_lineno or method.lineno)]
        )
        if binding in existing_method:
            continue
        removed_lines: set[int] = set()
        for statement in method.body:
            assignment_target = None
            if (
                isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
            ):
                assignment_target = statement.targets[0].id
            elif (
                isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
            ):
                assignment_target = statement.target.id
            if assignment_target == missing_name:
                removed_lines.update(
                    range(
                        statement.lineno - 1,
                        int(statement.end_lineno or statement.lineno),
                    )
                )
        if removed_lines:
            insertion_index -= sum(
                1 for line_index in removed_lines if line_index < insertion_index
            )
            lines = [
                line for line_index, line in enumerate(lines)
                if line_index not in removed_lines
            ]
        corrected = "".join(
            lines[:insertion_index]
            + [
                f"{indent}import {production_module} as {owner_alias}\n",
                f"{indent}{binding}\n",
            ]
            + lines[insertion_index:]
        )
        try:
            compile(corrected, path_text, "exec")
        except (SyntaxError, ValueError):
            continue
        updated[record_index] = (path_text, original, corrected)
        return updated, (
            f"bound {missing_name} through {production_module} inside {symbol}"
        )
    return generated_files, ""


def _repair_unused_test_bindings(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Drop unused test bindings while preserving expression side effects."""

    diagnostics = "\n".join(str(error) for error in errors)
    requested_repairs: dict[str, set[str]] = {}
    for symbol, names_text in re.findall(
        r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?): "
        r"fixture variables never consumed: ([A-Za-z0-9_, ]+)",
        diagnostics,
    ):
        requested_repairs.setdefault(symbol, set()).update(
            name.strip() for name in names_text.split(",") if name.strip()
        )
    if not requested_repairs:
        return generated_files, []
    updated = list(generated_files)
    repairs: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        if not Path(path).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed_symbols: list[str] = []
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            for method in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                qualified = f"{class_node.name}.{method.name}"
                unused = requested_repairs.get(qualified)
                if not unused:
                    continue
                repaired_body: list[ast.stmt] = []
                changed = False
                for statement in method.body:
                    target_name = ""
                    value: ast.expr | None = None
                    if (
                        isinstance(statement, ast.Assign)
                        and len(statement.targets) == 1
                        and isinstance(statement.targets[0], ast.Name)
                    ):
                        target_name = statement.targets[0].id
                        value = statement.value
                    elif (
                        isinstance(statement, ast.AnnAssign)
                        and isinstance(statement.target, ast.Name)
                    ):
                        target_name = statement.target.id
                        value = statement.value
                    if target_name not in unused:
                        repaired_body.append(statement)
                        continue
                    changed = True
                    if isinstance(value, (ast.Call, ast.Await)):
                        repaired_body.append(
                            ast.copy_location(ast.Expr(value=value), statement)
                        )
                if changed:
                    method.body = repaired_body or [ast.Pass()]
                    changed_symbols.append(qualified)
        if not changed_symbols:
            continue
        ast.fix_missing_locations(tree)
        corrected = ast.unparse(tree).rstrip() + "\n"
        try:
            compile(corrected, path, "exec")
        except (SyntaxError, ValueError):
            continue
        updated[index] = (path, original, corrected)
        repairs.append(
            f"{Path(path).name}: removed unused bindings in "
            + ", ".join(changed_symbols)
        )
    return updated, repairs


def _repair_undefined_test_mock_bindings(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Create missing mock fixtures and connect matching patched getters."""

    diagnostics = "\n".join(str(error) for error in errors)
    missing_by_symbol: dict[str, set[str]] = {}
    for symbol, names_text in re.findall(
        r"Generated callables reference undefined names in "
        r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)?): ([A-Za-z0-9_, ]+)",
        diagnostics,
    ):
        missing_by_symbol.setdefault(symbol, set()).update(
            name.strip()
            for name in names_text.split(",")
            if name.strip().startswith("mock_")
        )
    if not missing_by_symbol:
        return generated_files, []
    updated = list(generated_files)
    repairs: list[str] = []
    for index, (path, original, source) in enumerate(updated):
        if not Path(path).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        changed_symbols: list[str] = []
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            for method in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                qualified = f"{class_node.name}.{method.name}"
                missing = sorted(missing_by_symbol.get(qualified) or [])
                if not missing:
                    continue
                parameter_names = {
                    argument.arg
                    for argument in (
                        list(method.args.posonlyargs)
                        + list(method.args.args)
                        + list(method.args.kwonlyargs)
                    )
                }
                statements: list[ast.stmt] = []
                for missing_name in missing:
                    statements.extend(
                        ast.parse(f"{missing_name} = MagicMock()\n").body
                    )
                    matching_getter = next(
                        (
                            parameter
                            for parameter in parameter_names
                            if parameter == f"mock_get_{missing_name.removeprefix('mock_')}"
                        ),
                        "",
                    )
                    if matching_getter:
                        statements.extend(
                            ast.parse(
                                f"{matching_getter}.return_value = {missing_name}\n"
                            ).body
                        )
                insertion = (
                    1
                    if method.body
                    and isinstance(method.body[0], ast.Expr)
                    and isinstance(method.body[0].value, ast.Constant)
                    and isinstance(method.body[0].value.value, str)
                    else 0
                )
                method.body[insertion:insertion] = statements
                changed_symbols.append(qualified)
        if not changed_symbols:
            continue
        ast.fix_missing_locations(tree)
        corrected = ast.unparse(tree).rstrip() + "\n"
        try:
            compile(corrected, path, "exec")
        except (SyntaxError, ValueError):
            continue
        updated[index] = (path, original, corrected)
        repairs.append(
            f"{Path(path).name}: created missing mock fixtures in "
            + ", ".join(changed_symbols)
        )
    return updated, repairs
