"""Map runtime observations and assertion failures to their causes."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.models import ProjectEditPromptStage
from tech_connector.services.project_edit.repair.targets import _callable_failure_evidence


def _build_runtime_snapshot_repair_stage(
    generated_files: list[tuple[str, str, str]],
    candidates: list[dict[str, str]],
    errors: list[str],
    objective: str,
    implementation_plan: dict[str, Any],
) -> tuple[
    ProjectEditPromptStage,
    dict[str, dict[str, str]],
    set[str],
]:
    """Build one causal-owner analysis for a complete runtime snapshot."""

    source_by_path = {
        str(path): source for path, _original, source in generated_files
    }
    rows: list[dict[str, str]] = []
    candidate_by_id: dict[str, dict[str, str]] = {}
    for index, candidate in enumerate(candidates, start=1):
        path = str(candidate.get("path") or "")
        symbol = str(candidate.get("symbol") or "")
        callable_source = ""
        try:
            tree = ast.parse(source_by_path.get(path, ""), filename=path)
            owner_name, separator, callable_name = symbol.partition(".")
            for node in tree.body:
                if separator and isinstance(node, ast.ClassDef):
                    if node.name != owner_name:
                        continue
                    member = next(
                        (
                            child
                            for child in node.body
                            if isinstance(
                                child,
                                (ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and child.name == callable_name
                        ),
                        None,
                    )
                    if member is not None:
                        callable_source = ast.unparse(member)
                        break
                elif (
                    not separator
                    and isinstance(
                        node,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and node.name == owner_name
                ):
                    callable_source = ast.unparse(node)
                    break
        except SyntaxError:
            pass
        candidate_id = f"C{index}"
        rows.append({
            "candidate_id": candidate_id,
            "path": path,
            "symbol": symbol,
            "kind": (
                "test"
                if Path(path).name.startswith("test_")
                else (
                    "verification"
                    if re.search(r"(?m)^\s*assert\b", callable_source)
                    else "production"
                )
            ),
            "source": callable_source,
            "causal_evidence": str(
                candidate.get("causal_evidence") or ""
            ),
        })
        candidate_by_id[candidate_id] = {
            "path": path,
            "symbol": symbol,
            "source": callable_source,
        }
    failure_cases: list[dict[str, str]] = []
    for row in rows:
        if row["kind"] not in {"test", "verification"}:
            continue
        evidence = _callable_failure_evidence(errors, row["symbol"])
        if not evidence:
            continue
        failure_cases.append({
            "failure_id": f"F{len(failure_cases) + 1}",
            "test_candidate_id": row["candidate_id"],
            "test_symbol": row["symbol"],
            "runtime_evidence": "\n".join(evidence),
        })
    if not failure_cases and errors:
        failure_cases.append({
            "failure_id": "F1",
            "test_candidate_id": "",
            "test_symbol": "<module runtime>",
            "runtime_evidence": "\n".join(
                str(error) for error in errors
            ),
        })
    authoritative_oracles = [
        str(check)
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, dict)
        for validation_case in chunk.get("validation_cases") or []
        if isinstance(validation_case, dict)
        for check in validation_case.get("checks") or []
        if str(check).strip()
    ]
    stage = ProjectEditPromptStage(
        key="runtime_snapshot_repair_analysis",
        label="Resolving all runtime repair owners",
        system_prompt=(
            "/no_think\n"
            "You are a senior debugging lead. Analyze the complete validation "
            "snapshot before code is edited. Select only a supplied candidate ID. "
            "The original request and approved plan are authoritative. Assign every "
            "failure ID exactly once and return JSON only."
        ),
        user_prompt=(
            "Original request:\n"
            + objective
            + "\n\nAuthoritative validation oracles:\n- "
            + "\n- ".join(authoritative_oracles)
            + "\n\nFailing cases:\n"
            + json.dumps(failure_cases, ensure_ascii=True)
            + "\n\nAST-proven candidates:\n"
            + json.dumps(rows, ensure_ascii=True)
            + """

Return only this JSON shape:
{"repairs":[{"failure_ids":["F1"],"candidate_id":"C1","replacement":"def exact_name(...):\n    complete corrected body"}]}

Select the smallest proven owner for every failing behavior. Independent failures
may select different owners and must be returned in the same response. Do not
select a callable whose current source already satisfies the requirement.
Choose production only when its body contradicts the approved requirement.
Choose the test when its setup or expected value contradicts the requirement.
Trace the test's calls and compare their current bodies before choosing.
Candidate causal evidence is AST-derived observation evidence, but the approved
requirement remains authoritative when deciding whether production or its
verification expectation is stale. The replacement must directly correct the
named stale state or result relationship; formatting,
docstring, and commentary changes do not repair runtime behavior.

Threshold-N tests must perform N required operations before expecting the
transition. Sleeping never advances a constant injected clock. State-dependent
exception tests must establish that state through public setup. A success/reset
operation must satisfy its requirement from every reachable state covered by
the contract.

When runtime evidence says a mock was expected once but was called zero times,
identify the approved public operation that emits that callback and invoke that
operation after arranging its required state and before the assertion. Merely
advancing a clock does not execute the operation. Returning the unchanged
verification function is always invalid.

Calculate configured literal values and count actual setup calls. A failing
assertion is observed evidence, not contract evidence. `replacement` must contain
exactly one complete raw replacement function or method with the selected
candidate's existing signature, no class, fence, diff, explanation, ellipsis, or
placeholder. It must be materially different and directly fix this behavior.
For `assert not receiver.method(key)`, AssertionError proves the call returned a
truthy value. If the approved contract defines that boolean as whether the key or
item existed and the fixture constructed or added that exact key without removing
it, production is correct: remove the stale negation in the verification owner.
Apply the inverse reasoning to a positive boolean assertion only when setup and
the approved return contract prove the item is absent. Never change correct
production behavior to preserve a contradictory assertion polarity.
When an iterator terminates after values were accumulated for a partial result,
preserve and emit that partial result before ending iteration. In Python, bool is
a subclass of int; when booleans are explicitly invalid, reject bool before or
alongside the integer validation.
"""
        ),
        model_tier="local_semantic_verify",
        num_ctx=6144,
        num_predict=1800,
        timeout=90,
        no_progress_seconds=30,
        prefer_coder=True,
        coder_preference="standard",
        response_format="",
        metadata={
            "candidates": rows,
            "all_validation_errors": list(errors),
            "full_objective": str(objective or ""),
            "expected_failure_ids": sorted(
                failure_case["failure_id"] for failure_case in failure_cases
            ),
        },
    )
    return stage, candidate_by_id, {
        failure_case["failure_id"] for failure_case in failure_cases
    }


def _parse_runtime_snapshot_repair_analysis(
    response: str,
    candidate_by_id: dict[str, dict[str, str]],
    expected_failure_ids: set[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Reject incomplete analyses and invented or duplicated repair owners."""

    raw_response = str(response or "").strip()
    raw_response = re.sub(
        r"^\s*```(?:json)?\s*",
        "",
        raw_response,
        flags=re.IGNORECASE,
    )
    raw_response = re.sub(r"\s*```\s*$", "", raw_response).strip()
    envelope_match = re.search(
        r"(?s)\A\s*CANDIDATE_ID:\s*([A-Za-z0-9_-]+)[ \t]*\r?\n"
        r"REPLACEMENT:[ \t]*\r?\n(.+?)\s*\Z",
        raw_response,
    )
    if envelope_match:
        payload: Any = {
            "repairs": [{
                "candidate_id": envelope_match.group(1),
                "replacement": envelope_match.group(2),
            }]
        }
    else:
        try:
            payload = json.loads(raw_response)
        except (TypeError, ValueError) as exc:
            return [], [
                "Runtime repair envelope did not parse: "
                f"{exc}; response={raw_response[-1200:]}"
            ]
    if not isinstance(payload, dict):
        return [], ["Runtime repair analysis must be a JSON object."]
    repairs: list[dict[str, Any]] = []
    errors: list[str] = []
    seen: set[tuple[str, str]] = set()
    assigned_failure_ids: set[str] = set()
    for index, item in enumerate(payload.get("repairs") or [], start=1):
        if not isinstance(item, dict):
            errors.append(f"Runtime repair item {index} is not an object.")
            continue
        candidate_id = str(item.get("candidate_id") or "")
        candidate = candidate_by_id.get(candidate_id)
        root_cause = "Focused runtime behavior contradicts the approved contract."
        steps = ["Apply the supplied exact callable replacement."]
        postconditions = ["The focused runtime behavior passes its contract check."]
        raw_failure_ids = item.get("failure_ids")
        if isinstance(raw_failure_ids, list):
            failure_ids = {
                str(value) for value in raw_failure_ids if str(value).strip()
            }
        else:
            failure_ids = (
                set(expected_failure_ids)
                if len((payload.get("repairs") or [])) == 1
                else set()
            )
        replacement = str(item.get("replacement") or "").strip()
        replacement = re.sub(
            r"^\s*```(?:python)?\s*",
            "",
            replacement,
            flags=re.IGNORECASE,
        )
        replacement = re.sub(r"\s*```\s*$", "", replacement).strip()
        replacement = re.sub(
            r"^\s*python\s*\r?\n",
            "",
            replacement,
            flags=re.IGNORECASE,
        )
        if (
            "\n" not in replacement
            and "\\n" in replacement
            and re.match(r"^\s*(?:async\s+def|def)\b", replacement)
        ):
            replacement = (
                replacement
                .replace("\\r\\n", "\n")
                .replace("\\n", "\n")
                .replace("\\t", "\t")
            )
        if candidate is None:
            errors.append(
                f"Runtime repair item {index} invented `{candidate_id}`."
            )
            continue
        key = (candidate["path"], candidate["symbol"])
        if key in seen:
            errors.append(
                f"Runtime repair analysis duplicated `{candidate['symbol']}`."
            )
            continue
        invalid_failure_ids = failure_ids - expected_failure_ids
        duplicate_failure_ids = failure_ids & assigned_failure_ids
        if not failure_ids or invalid_failure_ids or duplicate_failure_ids:
            errors.append(
                f"Runtime repair owner `{candidate['symbol']}` has invalid or "
                "duplicate failure ownership."
            )
            continue
        try:
            replacement_tree = ast.parse(replacement)
        except SyntaxError as exc:
            errors.append(
                f"Runtime repair owner `{candidate['symbol']}` returned invalid "
                f"replacement syntax: {exc}."
            )
            continue
        replacement_nodes = [
            node
            for node in replacement_tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        callable_name = candidate["symbol"].rsplit(".", 1)[-1]
        if (
            len(replacement_tree.body) != 1
            or len(replacement_nodes) != 1
            or replacement_nodes[0].name != callable_name
        ):
            errors.append(
                f"Runtime repair owner `{candidate['symbol']}` must return exactly "
                "one matching callable replacement."
            )
            continue
        try:
            current_tree = ast.parse(candidate.get("source") or "")
            if ast.dump(current_tree, include_attributes=False) == ast.dump(
                replacement_tree,
                include_attributes=False,
            ):
                errors.append(
                    f"Runtime repair owner `{candidate['symbol']}` returned unchanged "
                    "code."
                )
                continue
        except SyntaxError:
            pass
        seen.add(key)
        assigned_failure_ids.update(failure_ids)
        repairs.append({
            **candidate,
            "root_cause": root_cause,
            "algorithm_steps": steps,
            "postconditions": postconditions,
            "failure_ids": sorted(failure_ids),
            "replacement": replacement,
            "mechanical": False,
        })
    if not repairs:
        errors.append("Runtime repair analysis selected no executable owners.")
    missing_failure_ids = expected_failure_ids - assigned_failure_ids
    if missing_failure_ids:
        errors.append(
            "Runtime repair analysis left failures without a repair owner: "
            + ", ".join(sorted(missing_failure_ids))
        )
    if payload.get("unmapped_failures"):
        errors.append(
            "Runtime repair analysis left failures unmapped: "
            + "; ".join(
                str(value) for value in payload.get("unmapped_failures") or []
            )
        )
    return repairs, errors


def _production_callables_exercised_by_tests(
    generated_files: list[tuple[str, str, str]],
    test_targets: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Resolve production callables used or introspected by failing tests."""

    source_by_path = {
        str(path): source for path, _original, source in generated_files
    }
    exercised: set[tuple[str, str]] = set()
    referenced_functions: set[tuple[str, str]] = set()
    for target in test_targets:
        path = str(target.get("path") or "")
        symbol = str(target.get("symbol") or "")
        try:
            tree = ast.parse(source_by_path.get(path, ""), filename=path)
        except SyntaxError:
            continue
        owner_name, separator, callable_name = symbol.partition(".")
        test_node: ast.AST | None = None
        for node in tree.body:
            if (
                not separator
                and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == owner_name
            ):
                test_node = node
                break
            if separator and isinstance(node, ast.ClassDef) and node.name == owner_name:
                test_node = next(
                    (
                        child
                        for child in node.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == callable_name
                    ),
                    None,
                )
                break
        if test_node is None:
            continue
        imported_symbols: dict[str, tuple[str, str]] = {}
        for import_node in tree.body:
            if not isinstance(import_node, ast.ImportFrom) or not import_node.module:
                continue
            module_suffix = import_node.module.replace(".", "/") + ".py"
            for alias in import_node.names:
                imported_symbols[alias.asname or alias.name] = (module_suffix, alias.name)
        for node in ast.walk(test_node):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                imported = imported_symbols.get(node.id)
                if imported is not None:
                    referenced_functions.add(imported)
        instance_types: dict[str, str] = {}
        for node in ast.walk(test_node):
            if (
                isinstance(node, (ast.Assign, ast.AnnAssign))
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
            ):
                assignment_targets = (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
                for assignment_target in assignment_targets:
                    if isinstance(assignment_target, ast.Name):
                        instance_types[assignment_target.id] = node.value.func.id
        for node in ast.walk(test_node):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            receiver = node.func.value
            if not isinstance(receiver, ast.Name):
                continue
            class_name = instance_types.get(receiver.id)
            if class_name:
                exercised.add((class_name, node.func.attr))

    targets: list[dict[str, str]] = []
    for path, _original, source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                source_path.replace("\\", "/").endswith(module_suffix)
                and node.name == function_name
                for module_suffix, function_name in referenced_functions
                for source_path in (str(path),)
            ):
                targets.append({"path": str(path), "symbol": node.name})
            if not isinstance(node, ast.ClassDef):
                continue
            for member in node.body:
                if (
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and (node.name, member.name) in exercised
                ):
                    targets.append({
                        "path": str(path),
                        "symbol": f"{node.name}.{member.name}",
                    })
    return targets


def _runtime_assertion_causal_owner_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    verification_targets: list[dict[str, str]],
) -> list[dict[str, str]]:
    """Trace a failing assertion's observed value to its production mutator."""

    verification_keys = {
        (
            Path(str(target.get("path") or "")).name.lower(),
            str(target.get("symbol") or "").rsplit(".", 1)[-1],
        )
        for target in verification_targets
    }
    parsed_files: list[tuple[str, ast.Module]] = []
    production_functions: dict[str, dict[str, str]] = {}
    production_function_nodes: dict[
        str,
        ast.FunctionDef | ast.AsyncFunctionDef,
    ] = {}
    production_methods: dict[tuple[str, str], dict[str, str]] = {}
    production_method_nodes: dict[
        tuple[str, str],
        ast.FunctionDef | ast.AsyncFunctionDef,
    ] = {}
    for path, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        parsed_files.append((path, tree))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                verification_key = (Path(path).name.lower(), node.name)
                if verification_key not in verification_keys:
                    production_functions[node.name] = {
                        "path": path,
                        "symbol": node.name,
                    }
                    production_function_nodes[node.name] = node
                continue
            if not isinstance(node, ast.ClassDef):
                continue
            for member in node.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    production_methods[(node.name, member.name)] = {
                        "path": path,
                        "symbol": f"{node.name}.{member.name}",
                    }
                    production_method_nodes[(node.name, member.name)] = member

    resolved: list[dict[str, str]] = []
    for error in errors:
        if (
            "Disposable generated-patch validation failed:" not in str(error)
            or "AssertionError" not in str(error)
        ):
            continue
        frames = re.findall(
            r'File "([^"]+)", line (\d+), in '
            r"([A-Za-z_][A-Za-z0-9_]*)",
            str(error),
        )
        if not frames:
            continue
        failure_path, failure_line_text, failure_callable = frames[-1]
        failure_line = int(failure_line_text)
        matching_tree = next(
            (
                (path, tree)
                for path, tree in parsed_files
                if Path(path).name.lower() == Path(failure_path).name.lower()
            ),
            None,
        )
        if matching_tree is None:
            continue
        path, tree = matching_tree
        if (
            Path(path).name.lower(),
            failure_callable,
        ) not in verification_keys:
            continue
        verification = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == failure_callable
                and node.lineno <= failure_line <= getattr(
                    node,
                    "end_lineno",
                    node.lineno,
                )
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
                and node.lineno <= failure_line <= getattr(
                    node,
                    "end_lineno",
                    node.lineno,
                )
            ),
            None,
        )
        if failing_assert is None:
            continue

        instance_types: dict[str, str] = {}
        value_origins: dict[str, tuple[str, str, int]] = {}
        for node in ast.walk(verification):
            if getattr(node, "lineno", failure_line + 1) >= failure_line:
                continue
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            value = node.value
            assignment_targets = (
                node.targets if isinstance(node, ast.Assign) else [node.target]
            )
            assigned_names = [
                target.id
                for target in assignment_targets
                if isinstance(target, ast.Name)
            ]
            if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
                for assigned_name in assigned_names:
                    instance_types[assigned_name] = value.func.id
                    if value.func.id in production_functions:
                        value_origins[assigned_name] = (
                            "",
                            value.func.id,
                            node.lineno,
                        )
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Attribute)
                and isinstance(value.func.value, ast.Name)
            ):
                for assigned_name in assigned_names:
                    value_origins[assigned_name] = (
                        value.func.value.id,
                        value.func.attr,
                        node.lineno,
                    )

        zero_result_origins: set[tuple[str, str, int]] = set()
        for node in ast.walk(verification):
            if (
                not isinstance(node, ast.Assert)
                or getattr(node, "lineno", failure_line) >= failure_line
                or not isinstance(node.test, ast.Compare)
                or len(node.test.ops) != 1
                or not isinstance(node.test.ops[0], ast.Eq)
                or len(node.test.comparators) != 1
            ):
                continue
            comparison_values = [node.test.left, node.test.comparators[0]]
            asserts_zero = any(
                isinstance(value, ast.Constant)
                and value.value == 0
                and not isinstance(value.value, bool)
                for value in comparison_values
            )
            if not asserts_zero:
                continue
            for value in comparison_values:
                if isinstance(value, ast.Name):
                    origin = value_origins.get(value.id)
                    if origin is not None:
                        zero_result_origins.add(origin)

        assertion_names = {
            node.id for node in ast.walk(failing_assert) if isinstance(node, ast.Name)
        }
        assertion_receivers = {
            node.value.id
            for node in ast.walk(failing_assert)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
        }
        observed_attributes = sorted({
            f"{node.value.id}.{node.attr}"
            for node in ast.walk(failing_assert)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
        })
        causal_calls: list[tuple[int, str, str]] = []
        for node in ast.walk(failing_assert):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in production_functions:
                    causal_calls.append(
                        (
                            failure_line + 1,
                            "",
                            node.func.id,
                        )
                    )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
            ):
                causal_calls.append(
                    (
                        failure_line + 1,
                        node.func.value.id,
                        node.func.attr,
                    )
                )
        for name in assertion_names:
            origin = value_origins.get(name)
            if origin is not None:
                causal_calls.append((origin[2], origin[0], origin[1]))
        for node in ast.walk(verification):
            if (
                not isinstance(node, ast.Call)
                or not isinstance(node.func, ast.Attribute)
                or not isinstance(node.func.value, ast.Name)
                or getattr(node, "lineno", failure_line) >= failure_line
            ):
                continue
            receiver_name = node.func.value.id
            if receiver_name in assertion_receivers:
                if (
                    receiver_name,
                    node.func.attr,
                    node.lineno,
                ) in zero_result_origins:
                    continue
                causal_calls.append(
                    (node.lineno, receiver_name, node.func.attr)
                )
        for _line, receiver_name, method_name in sorted(
            causal_calls,
            reverse=True,
        ):
            if not receiver_name:
                owner = production_functions.get(method_name)
                if owner is not None:
                    resolved.append({
                        **owner,
                        "observed_attributes": "",
                        "causal_evidence": (
                            f"The failing assertion at line {failure_line} "
                            f"observes the result returned by {method_name}(). "
                            "The assertion remains authoritative unless its "
                            "expectation contradicts the approved requirement. "
                            "Repair the production callable that produced the "
                            "observed value rather than weakening verification."
                        ),
                    })
                    break
                continue
            owner_key = (instance_types.get(receiver_name, ""), method_name)
            owner = production_methods.get(owner_key)
            if owner is not None:
                owner_node = production_method_nodes.get(owner_key)
                mutated_attributes: set[str] = set()
                if owner_node is not None:
                    for node in ast.walk(owner_node):
                        mutation_target: ast.AST | None = None
                        if isinstance(node, ast.Delete):
                            for target in node.targets:
                                if (
                                    isinstance(target, ast.Subscript)
                                    and isinstance(target.value, ast.Attribute)
                                    and isinstance(target.value.value, ast.Name)
                                    and target.value.value.id == "self"
                                ):
                                    mutated_attributes.add(target.value.attr)
                        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                            assignment_targets = (
                                node.targets
                                if isinstance(node, ast.Assign)
                                else [node.target]
                            )
                            for target in assignment_targets:
                                mutation_target = target
                                if (
                                    isinstance(mutation_target, ast.Attribute)
                                    and isinstance(
                                        mutation_target.value,
                                        ast.Name,
                                    )
                                    and mutation_target.value.id == "self"
                                ):
                                    mutated_attributes.add(
                                        mutation_target.attr
                                    )
                        elif (
                            isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Attribute)
                            and isinstance(node.func.value, ast.Attribute)
                            and isinstance(node.func.value.value, ast.Name)
                            and node.func.value.value.id == "self"
                            and node.func.attr
                            in {
                                "add",
                                "append",
                                "clear",
                                "discard",
                                "extend",
                                "insert",
                                "pop",
                                "remove",
                                "update",
                            }
                        ):
                            mutated_attributes.add(node.func.value.attr)
                observed_member_attributes = {
                    attribute.split(".", 1)[1]
                    for attribute in observed_attributes
                    if attribute.startswith(f"{receiver_name}.")
                }
                stale_observed_attributes = sorted(
                    observed_member_attributes - mutated_attributes
                )
                mutation_detail = ""
                if stale_observed_attributes:
                    mutation_detail = (
                        " The current method mutates "
                        + (
                            ", ".join(
                                f"self.{name}"
                                for name in sorted(mutated_attributes)
                            )
                            if mutated_attributes
                            else "no persistent instance collection"
                        )
                        + " but never mutates "
                        + ", ".join(
                            f"self.{name}"
                            for name in stale_observed_attributes
                        )
                        + ". Make the successful operation update that observed "
                        "state consistently inside the same predicate/result "
                        "branch."
                    )
                polarity_detail = ""
                if owner_node is not None:
                    for assignment in ast.walk(owner_node):
                        if (
                            not isinstance(assignment, ast.Assign)
                            or len(assignment.targets) != 1
                            or not isinstance(
                                assignment.targets[0],
                                ast.Attribute,
                            )
                            or not isinstance(
                                assignment.targets[0].value,
                                ast.Name,
                            )
                            or assignment.targets[0].value.id != "self"
                            or assignment.targets[0].attr
                            not in observed_member_attributes
                            or not isinstance(assignment.value, ast.ListComp)
                        ):
                            continue
                        for generator in assignment.value.generators:
                            for condition in generator.ifs:
                                if (
                                    isinstance(condition, ast.Compare)
                                    and len(condition.ops) == 1
                                    and isinstance(condition.ops[0], ast.NotIn)
                                    and len(condition.comparators) == 1
                                    and isinstance(
                                        condition.comparators[0],
                                        ast.Attribute,
                                    )
                                    and isinstance(
                                        condition.comparators[0].value,
                                        ast.Name,
                                    )
                                    and condition.comparators[0].value.id
                                    == "self"
                                    and condition.comparators[0].attr
                                    in mutated_attributes
                                ):
                                    polarity_detail = (
                                        " The current post-operation filter keeps "
                                        "an item when it is absent from self."
                                        f"{condition.comparators[0].attr}, but the "
                                        "successful branch first deletes that same "
                                        "item from that collection. This condition "
                                        "therefore preserves the item that should "
                                        "be removed. Remove the predicate-matching "
                                        "item from the observed collection inside "
                                        "the same successful branch instead."
                                    )
                                    break
                resolved.append({
                    **owner,
                    "observed_attributes": ",".join(
                        sorted(observed_member_attributes)
                    ),
                    "causal_evidence": (
                        f"The failing assertion at line {failure_line} observes "
                        f"{', '.join(observed_attributes) or receiver_name} after "
                        f"{receiver_name}.{method_name}() completed. Every earlier "
                        "assertion in this verification invocation passed. Update "
                        "all persistent representations of the affected pending "
                        "state. This proves the observed call relationship only; "
                        "compare the production result and verification expectation "
                        "against the approved requirement before choosing which "
                        "callable is stale."
                        + mutation_detail
                        + polarity_detail
                    ),
                })
                break
    return list({
        (target["path"], target["symbol"]): target
        for target in resolved
    }.values())
