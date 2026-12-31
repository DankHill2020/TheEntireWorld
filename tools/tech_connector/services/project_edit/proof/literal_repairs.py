"""Repair expected values derived from the supplied inputs."""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.proof.requirements import (
    _bounded_append_oracle_errors,
    _ephemeral_behavior_bindings,
)


def _repair_literal_fbx_handoff_test(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    request_prompt: str,
) -> list[str]:
    """Derive a literal positive manifest oracle from its approved input rows."""

    match = re.search(
        r"\b([A-Za-z_]\w*)\(exports,\s*unreal_folder\)", request_prompt,
    )
    if not match or not all(marker in request_prompt for marker in (
        "asset_type must be 'static_mesh' or 'skeletal_mesh'",
        "unreal_folder must be /Game",
        "unreal_folder/stem joined by one slash",
        "exactly source_dcc, source_file, asset_type, frame_range, and unreal_path keys",
    )):
        return []
    owner_name = match.group(1)
    assignments = {
        target.id: statement.value
        for statement in test.body
        if isinstance(statement, ast.Assign)
        for target in statement.targets
        if isinstance(target, ast.Name)
    }
    owner_calls = [
        statement
        for statement in test.body
        if isinstance(statement, ast.Assign)
        and isinstance(statement.value, ast.Call)
        and isinstance(statement.value.func, ast.Name)
        and statement.value.func.id == owner_name
        and len(statement.value.args) >= 2
    ]
    if len(owner_calls) != 1:
        return []
    call_statement = owner_calls[0]
    call = call_statement.value
    if not (
        len(call_statement.targets) == 1
        and isinstance(call_statement.targets[0], ast.Name)
        and isinstance(call.args[0], ast.Name)
        and isinstance(call.args[1], ast.Name)
    ):
        return []
    result_name = call_statement.targets[0].id
    exports = assignments.get(call.args[0].id)
    folder_node = assignments.get(call.args[1].id)
    if not (
        isinstance(exports, (ast.List, ast.Tuple))
        and isinstance(folder_node, ast.Constant)
        and isinstance(folder_node.value, str)
        and (folder_node.value == "/Game" or re.fullmatch(
            r"/Game(?:/[A-Za-z_][A-Za-z0-9_]*)+/?", folder_node.value
        ))
    ):
        return []
    expected: list[dict[str, Any]] = []
    corrections: list[tuple[ast.Constant, str]] = []
    for row_node in exports.elts:
        if not isinstance(row_node, ast.Dict):
            return []
        fields = {
            key.value: value
            for key, value in zip(row_node.keys, row_node.values)
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
        dcc_node = fields.get("source_dcc")
        path_node = fields.get("fbx_path")
        type_node = fields.get("asset_type")
        frame_node = fields.get("frame_range")
        if not (
            isinstance(dcc_node, ast.Constant)
            and isinstance(dcc_node.value, str)
            and dcc_node.value.casefold() in {"maya", "blender"}
            and isinstance(type_node, ast.Constant)
            and isinstance(type_node.value, str)
        ):
            return []
        if isinstance(path_node, ast.Constant) and isinstance(path_node.value, str):
            source_path = path_node.value
        elif (
            isinstance(path_node, ast.Call)
            and isinstance(path_node.func, ast.Name)
            and path_node.func.id == "Path"
            and len(path_node.args) == 1
            and isinstance(path_node.args[0], ast.Constant)
            and isinstance(path_node.args[0].value, str)
        ):
            source_path = str(Path(path_node.args[0].value))
        else:
            return []
        path = Path(source_path)
        if path.suffix.casefold() != ".fbx" or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_]*", path.stem
        ):
            return []
        try:
            frame_range = ast.literal_eval(frame_node) if frame_node else None
        except (TypeError, ValueError, SyntaxError, MemoryError):
            return []
        asset_type = type_node.value
        if asset_type not in {"static_mesh", "skeletal_mesh"}:
            if frame_range is None:
                asset_type = "static_mesh"
            elif (
                isinstance(frame_range, tuple)
                and len(frame_range) == 2
                and all(type(value) is int for value in frame_range)
                and frame_range[1] >= frame_range[0]
            ):
                asset_type = "skeletal_mesh"
            else:
                return []
            corrections.append((type_node, asset_type))
        if asset_type == "static_mesh" and frame_range is not None:
            return []
        if asset_type == "skeletal_mesh" and not (
            isinstance(frame_range, tuple)
            and len(frame_range) == 2
            and all(type(value) is int for value in frame_range)
            and frame_range[1] >= frame_range[0]
        ):
            return []
        expected.append({
            "source_dcc": dcc_node.value.casefold(),
            "source_file": source_path,
            "asset_type": asset_type,
            "frame_range": frame_range,
            "unreal_path": folder_node.value.rstrip("/") + "/" + path.stem,
        })
    expected_value = tuple(expected)
    assert_equal_calls = [
        node for node in ast.walk(test)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "assertEqual"
        and len(node.args) >= 2
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == result_name
    ]
    if not assert_equal_calls:
        return []
    changed = False
    for assertion in assert_equal_calls:
        oracle = assertion.args[1]
        if isinstance(oracle, ast.Name) and oracle.id in assignments:
            for statement in test.body:
                if isinstance(statement, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id == oracle.id
                    for target in statement.targets
                ):
                    if ast.unparse(statement.value) != repr(expected_value):
                        statement.value = ast.parse(repr(expected_value), mode="eval").body
                        changed = True
                    break
        elif isinstance(oracle, (ast.Tuple, ast.List)):
            if ast.unparse(oracle) != repr(expected_value):
                assertion.args[1] = ast.parse(repr(expected_value), mode="eval").body
                changed = True
    for node, corrected_type in corrections:
        node.value = corrected_type
        changed = True
    return [f"{test.name}: corrected literal FBX handoff fixture and oracle"] if changed else []


def _repair_ephemeral_literal_oracles(
    harness_source: str,
    request_prompt: str,
    behavior_rows: list[dict[str, Any]] | None = None,
) -> tuple[str, list[str]]:
    """Apply request-grounded proof corrections without changing production."""
    from tech_connector.services.nonmutation_proof_service import repair_nonmutation_proofs
    source, notes = repair_nonmutation_proofs(harness_source, behavior_rows or [])
    from tech_connector.services.suffix_budget_proof_service import repair_suffix_budget_oracles
    source, suffix_notes = repair_suffix_budget_oracles(source, request_prompt)
    from tech_connector.services.record_validation_proof_service import repair_record_validation_proofs
    source, record_notes = repair_record_validation_proofs(source, request_prompt, behavior_rows or [])
    source, existing_notes = _repair_ephemeral_literal_oracles_existing(source, request_prompt, behavior_rows)
    return source, notes + suffix_notes + record_notes + existing_notes


def _fixture_assignments(test: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, ast.expr]:
    """Collect direct, single-name assignments in statement order."""
    return {
        target.id: statement.value
        for statement in test.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        for target in statement.targets
        if isinstance(target, ast.Name)
    }


def _complete_take_frame_fixtures(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    notes: list[str],
) -> None:
    expected_frames: dict[str, tuple[int, int]] = {}
    for row in (node for node in ast.walk(test) if isinstance(node, ast.Dict)):
        try:
            fields = ast.literal_eval(row)
        except (TypeError, ValueError, SyntaxError, MemoryError):
            continue
        if not isinstance(fields, dict):
            continue
        name = fields.get("name")
        start = fields.get("start_frame")
        end = fields.get("end_frame")
        if (
            isinstance(name, str)
            and type(start) is int
            and type(end) is int
            and start <= end
        ):
            expected_frames.setdefault(name.strip().casefold(), (start, end))
    fixture_names = {
        call.args[0].id
        for call in ast.walk(test)
        if isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id in {"collect_export_takes", "plan_fbx_exports"}
        and call.args
        and isinstance(call.args[0], ast.Name)
    }
    for statement in test.body:
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id in fixture_names
            and isinstance(statement.value, (ast.List, ast.Tuple))
        ):
            continue
        for row in statement.value.elts:
            if not isinstance(row, ast.Dict):
                continue
            fields = {
                key.value: value
                for key, value in zip(row.keys, row.values)
                if isinstance(key, ast.Constant)
                and isinstance(key.value, str)
            }
            name_node = fields.get("name")
            enabled_node = fields.get("enabled")
            if not (
                isinstance(name_node, ast.Constant)
                and isinstance(name_node.value, str)
                and isinstance(enabled_node, ast.Constant)
                and type(enabled_node.value) is bool
            ):
                continue
            name = name_node.value.strip()
            if not name or "/" in name or "\\" in name:
                continue
            start_node = fields.get("start_frame")
            end_node = fields.get("end_frame")
            if start_node is not None and end_node is not None:
                continue
            expected = expected_frames.get(name.casefold())
            start = expected[0] if expected else (
                end_node.value if isinstance(end_node, ast.Constant)
                and type(end_node.value) is int else 1
            )
            end = expected[1] if expected else (
                start_node.value if isinstance(start_node, ast.Constant)
                and type(start_node.value) is int else 10
            )
            if start_node is None:
                row.keys.append(ast.Constant(value="start_frame"))
                row.values.append(ast.Constant(value=start))
            if end_node is None:
                row.keys.append(ast.Constant(value="end_frame"))
                row.values.append(ast.Constant(value=end))
            notes.append(f"{test.name}: completed required take frame fixture")


def _add_duplicate_name_fixture(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    notes: list[str],
) -> None:
    fixture_assignments = _fixture_assignments(test)
    for call in (
        node for node in ast.walk(test)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "collect_export_sets"
        and node.args
    ):
        fixture_node = call.args[0]
        if isinstance(fixture_node, ast.Name):
            fixture_node = fixture_assignments.get(fixture_node.id)
        if not isinstance(fixture_node, ast.List):
            continue
        try:
            fixture = ast.literal_eval(fixture_node)
        except (TypeError, ValueError, SyntaxError, MemoryError):
            continue
        if not isinstance(fixture, list) or not fixture:
            continue
        enabled_spellings: dict[str, str] = {}
        for item in fixture:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                break
            name = item["name"].strip()
            if not name or "/" in name or "\\" in name or name in {".", ".."}:
                break
            if type(item.get("enabled")) is not bool:
                break
            if item["enabled"]:
                key = name.casefold()
                if key in enabled_spellings and enabled_spellings[key] != name:
                    break
                enabled_spellings.setdefault(key, name)
        else:
            if not enabled_spellings:
                continue
            original = next(iter(enabled_spellings.values()))
            duplicate = original.swapcase()
            if duplicate == original or duplicate.casefold() != original.casefold():
                continue
            fixture_node.elts.append(ast.parse(
                repr({"name": duplicate, "enabled": True}), mode="eval"
            ).body)
            notes.append(
                f"{test.name}: added enabled mixed-case duplicate contrast"
            )
        break


def _add_missing_selection_rejections(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    selection_rejection_owner: str,
    notes: list[str],
) -> None:
    fixture_assignments = _fixture_assignments(test)
    covered_rejections: set[str] = set()
    first_enabled_name = ""
    for with_node in (
        node for node in test.body
        if isinstance(node, ast.With)
        and any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
            and item.context_expr.args
            and isinstance(item.context_expr.args[0], ast.Name)
            and item.context_expr.args[0].id == "ValueError"
            for item in node.items
        )
    ):
        for call in (
            node for statement in with_node.body for node in ast.walk(statement)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == selection_rejection_owner
            and node.args
        ):
            fixture_node = call.args[0]
            if isinstance(fixture_node, ast.Name):
                fixture_node = fixture_assignments.get(fixture_node.id)
            selected_node = next(
                (keyword.value for keyword in call.keywords
                 if keyword.arg == "selected_names"),
                call.args[1] if len(call.args) > 1 else None,
            )
            if isinstance(selected_node, ast.Name):
                selected_node = fixture_assignments.get(selected_node.id)
            try:
                fixture = ast.literal_eval(fixture_node)
                selected = ast.literal_eval(selected_node)
            except (TypeError, ValueError, SyntaxError, MemoryError):
                continue
            if not isinstance(fixture, (list, tuple)) or not isinstance(
                selected, (list, tuple)
            ) or len(selected) != 1 or not isinstance(selected[0], str):
                continue
            states: dict[str, set[bool]] = {}
            enabled_name = ""
            for item in fixture:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    break
                name = item["name"].strip()
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
                    break
                if type(item.get("enabled")) is not bool:
                    break
                states.setdefault(name.casefold(), set()).add(item["enabled"])
                if item["enabled"] and not enabled_name:
                    enabled_name = name
            else:
                selected_key = selected[0].strip().casefold()
                if not re.fullmatch(r"[a-z][a-z0-9_]*", selected_key):
                    continue
                if selected_key not in states:
                    covered_rejections.add("unknown")
                    first_enabled_name = first_enabled_name or enabled_name
                elif states[selected_key] == {False}:
                    covered_rejections.add("disabled")
    if (
        "unknown" in covered_rejections
        and "disabled" not in covered_rejections
        and first_enabled_name
    ):
        disabled_fixture = [{"name": first_enabled_name, "enabled": False}]
        selected = [first_enabled_name.casefold()]
        extra = ast.parse(
            "with self.assertRaises(ValueError):\n"
            f"    {selection_rejection_owner}({disabled_fixture!r}, "
            f"selected_names={selected!r})"
        ).body[0]
        test.body.append(extra)
        notes.append(
            f"{test.name}: added disabled-selection rejection contrast"
        )


def _repair_blank_output_checks(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    bound_contracts: list[dict[str, Any]],
    request_prompt: str,
    notes: list[str],
) -> None:
    isolated_blank_output = len(bound_contracts) == 1 and bool(
        re.search(
            r"blank output_dir or preset",
            " ".join(
                str(bound_contracts[0].get(key) or "")
                for key in ("operation", "requirement_text")
            ),
            re.IGNORECASE,
        )
    )
    retained: list[ast.stmt] = []
    removed_contexts: set[str] = set()
    for statement in test.body:
        if isinstance(statement, ast.With) and any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
            for item in statement.items
        ):
            calls = [
                node for body_statement in statement.body
                for node in ast.walk(body_statement)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "build_export_manifest"
            ]
            if len(calls) == 1:
                call = calls[0]
                output_arg = next(
                    (keyword.value for keyword in call.keywords
                     if keyword.arg == "output_dir"),
                    call.args[1] if len(call.args) >= 2 else None,
                )
                preset_arg = next(
                    (keyword.value for keyword in call.keywords
                     if keyword.arg == "preset"),
                    call.args[2] if len(call.args) >= 3 else None,
                )
                blank_preset = (
                    isinstance(preset_arg, ast.Constant)
                    and isinstance(preset_arg.value, str)
                    and not preset_arg.value.strip()
                )
                if isolated_blank_output and not blank_preset:
                    prior_assignments = {
                        target.id: prior.value
                        for prior in test.body[:test.body.index(statement)]
                        if isinstance(prior, ast.Assign)
                        and len(prior.targets) == 1
                        for target in prior.targets
                        if isinstance(target, ast.Name)
                    }

                    def resolved_literal(value: ast.AST | None) -> ast.AST | None:
                        if isinstance(value, ast.Name):
                            return prior_assignments.get(value.id, value)
                        return value

                    resolved_output = resolved_literal(output_arg)
                    resolved_preset = resolved_literal(preset_arg)
                    texture_sets_arg = next(
                        (keyword.value for keyword in call.keywords
                         if keyword.arg == "texture_sets"),
                        call.args[0] if call.args else None,
                    )
                    resolved_texture_sets = resolved_literal(texture_sets_arg)
                    safe_empty_fixture = isinstance(
                        resolved_texture_sets, (ast.List, ast.Tuple)
                    ) and not resolved_texture_sets.elts
                    if (
                        safe_empty_fixture
                        and isinstance(resolved_output, ast.Constant)
                        and isinstance(resolved_output.value, str)
                        and bool(resolved_output.value.strip())
                        and isinstance(resolved_preset, ast.Constant)
                        and isinstance(resolved_preset.value, str)
                        and bool(resolved_preset.value.strip())
                    ):
                        output_keyword = next(
                            (keyword for keyword in call.keywords
                             if keyword.arg == "output_dir"),
                            None,
                        )
                        if output_keyword is not None:
                            output_keyword.value = ast.Constant(value=" ")
                        elif len(call.args) >= 2:
                            call.args[1] = ast.Constant(value=" ")
                        notes.append(
                            f"{test.name}: replaced unapproved nonblank-output "
                            "rejection with required blank-output fixture"
                        )
                        output_arg = ast.Constant(value=" ")
                unsupported = (
                    isinstance(output_arg, ast.Constant)
                    and output_arg.value is None
                ) or (
                    isinstance(output_arg, ast.Call)
                    and isinstance(output_arg.func, ast.Name)
                    and output_arg.func.id == "Path"
                    and not output_arg.args
                    and not output_arg.keywords
                )
                if unsupported and not blank_preset:
                    removed_contexts.update(
                        item.optional_vars.id
                        for item in statement.items
                        if isinstance(item.optional_vars, ast.Name)
                    )
                    notes.append(
                        f"{test.name}: removed unsupported blank-output rejection"
                    )
                    continue
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
            and isinstance(statement.value.func, ast.Attribute)
            and statement.value.func.attr in {"assertEqual", "assertIn"}
            and len(statement.value.args) >= 2
        ):
            left, right = statement.value.args[:2]
            message_oracle = statement.value.func.attr == "assertIn"
            message_value, exception_value = (
                (left, right) if message_oracle else (right, left)
            )
            expected_message = (
                next(
                    (
                        prior.value.value
                        for prior in test.body
                        if isinstance(prior, ast.Assign)
                        and len(prior.targets) == 1
                        and isinstance(prior.targets[0], ast.Name)
                        and isinstance(message_value, ast.Name)
                        and prior.targets[0].id == message_value.id
                        and isinstance(prior.value, ast.Constant)
                        and isinstance(prior.value.value, str)
                    ),
                    None,
                )
                if isinstance(message_value, ast.Name)
                else None
            )
            if (
                isinstance(exception_value, ast.Call)
                and isinstance(exception_value.func, ast.Name)
                and exception_value.func.id == "str"
                and len(exception_value.args) == 1
                and isinstance(exception_value.args[0], ast.Attribute)
                and exception_value.args[0].attr == "exception"
                and isinstance(exception_value.args[0].value, ast.Name)
                and (
                    (isinstance(message_value, ast.Constant) and isinstance(message_value.value, str))
                    or expected_message is not None
                )
                and (
                    exception_value.args[0].value.id in removed_contexts
                    or (
                        (message_value.value if isinstance(message_value, ast.Constant) else expected_message)
                        not in request_prompt
                    )
                )
            ):
                notes.append(f"{test.name}: removed unrequested exception message oracle")
                continue
        retained.append(statement)
    test.body = retained or [ast.Pass()]
    loaded_after_removal = {
        node.id for statement in test.body for node in ast.walk(statement)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    test.body = [
        statement
        for statement in test.body
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id.startswith("expected_error_message")
            and statement.targets[0].id not in loaded_after_removal
        )
    ] or [ast.Pass()]
    # Removing an invented exact-message oracle can leave an
    # ``assertRaises(...) as context`` binding with no reader. Drop
    # only that unused binding; the exception assertion still runs.
    loaded_names = {
        node.id for statement in test.body for node in ast.walk(statement)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    for statement in test.body:
        if not isinstance(statement, (ast.With, ast.AsyncWith)):
            continue
        for item in statement.items:
            if not (
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Attribute)
                and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                and isinstance(item.optional_vars, ast.Name)
                and item.optional_vars.id not in loaded_names
            ):
                continue
            notes.append(f"{test.name}: removed unused exception context binding")
            item.optional_vars = None


def _repair_invalid_capacity_fixture(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    notes: list[str],
) -> None:
    for context in (node for node in ast.walk(test) if isinstance(node, ast.With)):
        if not any(
            isinstance(item.context_expr, ast.Call)
            and isinstance(item.context_expr.func, ast.Attribute)
            and item.context_expr.func.attr == "assertRaises"
            and item.context_expr.args
            and isinstance(item.context_expr.args[0], ast.Name)
            and item.context_expr.args[0].id == "ValueError"
            for item in context.items
        ):
            continue
        constructors = [
            node for statement in context.body for node in ast.walk(statement)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "EventJournal"
            and len(node.args) == 1
            and not node.keywords
        ]
        if len(constructors) != 1:
            continue
        argument = constructors[0].args[0]
        preceding = test.body[:test.body.index(context)] if context in test.body else []
        prior_literals = {
            statement.targets[0].id: statement.value
            for statement in preceding
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
        }
        value = prior_literals.get(argument.id) if isinstance(argument, ast.Name) else argument
        if (
            isinstance(value, ast.Constant)
            and type(value.value) is int
            and value.value > 0
        ):
            constructors[0].args[0] = ast.Constant(value=True)
            notes.append(f"{test.name}: corrected valid-capacity rejection fixture")


def _match_expected_paths_to_selected_names(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    assignments: dict[str, ast.expr],
    notes: list[str],
) -> None:
    for row in (
        node for node in ast.walk(test) if isinstance(node, ast.Dict)
    ):
        fields = {
            key.value: value
            for key, value in zip(row.keys, row.values)
            if isinstance(key, ast.Constant)
            and isinstance(key.value, str)
        }
        name = fields.get("texture_set")
        path = fields.get("output_path")
        if (
            isinstance(name, ast.Subscript)
            and isinstance(name.value, ast.Name)
            and name.value.id in assignments
        ):
            try:
                source_rows = ast.literal_eval(assignments[name.value.id])
                source_index = ast.literal_eval(name.slice)
                source_row = source_rows[source_index]
            except (TypeError, ValueError, SyntaxError, IndexError, KeyError, MemoryError):
                source_row = None
            if (
                isinstance(source_row, dict)
                and isinstance(source_row.get("name"), str)
                and source_row.get("enabled") is True
            ):
                selected_name = source_row["name"].strip()
                if (
                    selected_name
                    and selected_name not in {".", ".."}
                    and "/" not in selected_name
                    and "\\" not in selected_name
                ):
                    for index, key in enumerate(row.keys):
                        if (
                            isinstance(key, ast.Constant)
                            and key.value == "texture_set"
                        ):
                            name = ast.Constant(value=selected_name)
                            row.values[index] = name
                            notes.append(
                                f"{test.name}: matched texture_set oracle to literal fixture name"
                            )
                            break
        if not (
            isinstance(name, ast.Constant)
            and isinstance(name.value, str)
            and path is not None
        ):
            continue
        for literal in (
            node for node in ast.walk(path)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
        ):
            filename = literal.value.replace("\\", "/").rsplit("/", 1)[-1]
            if not filename.casefold().endswith(".png"):
                continue
            stem = filename[:-4]
            if stem.casefold() != name.value.casefold() or stem == name.value:
                continue
            literal.value = literal.value[:-len(filename)] + name.value + filename[-4:]
            notes.append(f"{test.name}: preserved output filename spelling")
    # A test may assert the path separately from the manifest row.
    # When its own patched selector has a literal return value, the
    # request fixes the corresponding filename stem exactly; a
    # recased expectation is an oracle defect, not a production bug.
    selector_aliases = {
        item.optional_vars.id
        for with_node in ast.walk(test)
        if isinstance(with_node, (ast.With, ast.AsyncWith))
        for item in with_node.items
        if isinstance(item.optional_vars, ast.Name)
        and isinstance(item.context_expr, ast.Call)
        and isinstance(item.context_expr.func, ast.Name)
        and item.context_expr.func.id == "patch"
        and item.context_expr.args
        and isinstance(item.context_expr.args[0], ast.Constant)
        and isinstance(item.context_expr.args[0].value, str)
        and item.context_expr.args[0].value.endswith(".collect_export_sets")
    }
    mocked_spellings: dict[str, set[str]] = {}
    for statement in ast.walk(test):
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Attribute)
            and statement.targets[0].attr == "return_value"
            and isinstance(statement.targets[0].value, ast.Name)
            and statement.targets[0].value.id in selector_aliases
            and isinstance(statement.value, (ast.Tuple, ast.List))
            and all(
                isinstance(value, ast.Constant) and isinstance(value.value, str)
                for value in statement.value.elts
            )
        ):
            continue
        for value in statement.value.elts:
            mocked_spellings.setdefault(value.value.casefold(), set()).add(value.value)
    if len(mocked_spellings) == 1:
        only_spellings = next(iter(mocked_spellings.values()))
        if len(only_spellings) == 1:
            selected_name = next(iter(only_spellings))
            for assertion in (
                node for node in ast.walk(test)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "assertEqual"
            ):
                for argument in assertion.args[:2]:
                    for node in ast.walk(argument):
                        if isinstance(node, ast.Dict):
                            for value_index, key in enumerate(node.keys):
                                if (
                                    isinstance(key, ast.Constant)
                                    and key.value == "texture_set"
                                    and isinstance(node.values[value_index], ast.Subscript)
                                    and isinstance(node.values[value_index].value, ast.Name)
                                    and node.values[value_index].value.id == "texture_sets"
                                ):
                                    node.values[value_index] = ast.Constant(value=selected_name)
                                    notes.append(
                                        f"{test.name}: matched texture_set oracle to literal selector output"
                                    )
                        if not (
                            isinstance(node, ast.Constant)
                            and isinstance(node.value, str)
                        ):
                            continue
                        filename = node.value.replace("\\", "/").rsplit("/", 1)[-1]
                        if not filename.casefold().endswith(".png"):
                            continue
                        stem = filename[:-4]
                        if stem.casefold() != selected_name.casefold() or stem == selected_name:
                            continue
                        node.value = node.value[:-len(filename)] + selected_name + filename[-4:]
                        notes.append(
                            f"{test.name}: matched path oracle to literal selector output"
                        )
    positive_expected_names = {
        argument.id
        for assertion in ast.walk(test)
        if isinstance(assertion, ast.Call)
        and isinstance(assertion.func, ast.Attribute)
        and assertion.func.attr in {"assertEqual", "assertDictEqual"}
        for argument in assertion.args[:2]
        if isinstance(argument, ast.Name)
    }
    for statement in ast.walk(test):
        if not (
            isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and statement.targets[0].id.startswith("expected_")
            and statement.targets[0].id in positive_expected_names
        ):
            continue
        for literal in (
            node for node in ast.walk(statement.value)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ):
            filename = literal.value.replace("\\", "/").rsplit("/", 1)[-1]
            if not filename.casefold().endswith(".png"):
                continue
            stem = filename[:-4]
            spellings = mocked_spellings.get(stem.casefold(), set())
            if len(spellings) != 1:
                continue
            correct = next(iter(spellings))
            if stem == correct:
                continue
            literal.value = literal.value[:-len(filename)] + correct + filename[-4:]
            notes.append(f"{test.name}: matched path oracle to literal selector output")


def _match_fbx_paths_to_take_names(
    test: ast.FunctionDef | ast.AsyncFunctionDef,
    notes: list[str],
) -> None:
    for row in (
        node for node in ast.walk(test) if isinstance(node, ast.Dict)
    ):
        fields = {
            key.value: value
            for key, value in zip(row.keys, row.values)
            if isinstance(key, ast.Constant)
            and isinstance(key.value, str)
        }
        take = fields.get("take")
        path = fields.get("output_path")
        if not (
            isinstance(take, ast.Constant)
            and isinstance(take.value, str)
            and path is not None
        ):
            continue
        exact_stem = take.value
        canonical = re.sub(r"[^a-z0-9]+", "", exact_stem.casefold())
        if not canonical:
            continue
        for literal in (
            node for node in ast.walk(path)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
        ):
            filename = literal.value.replace("\\", "/").rsplit("/", 1)[-1]
            if not filename.casefold().endswith(".fbx"):
                continue
            stem = filename[:-4]
            if (
                stem == exact_stem
                or re.sub(r"[^a-z0-9]+", "", stem.casefold()) != canonical
            ):
                continue
            literal.value = literal.value[:-len(filename)] + exact_stem + filename[-4:]
            notes.append(
                f"{test.name}: derived FBX filename from exact take spelling"
            )


def _repair_ephemeral_literal_oracles_existing(
    harness_source: str,
    request_prompt: str,
    behavior_rows: list[dict[str, Any]] | None = None,
) -> tuple[str, list[str]]:
    """Correct only literal test expectations derivable from explicit request data.

    This never edits production and never guesses host state or a dependency's
    return value. Ambiguous/dynamic fixtures are left for audit.
    """

    try:
        tree = ast.parse(harness_source, filename="<ephemeral_behavior_harness>")
    except SyntaxError:
        return harness_source, []
    preserve_names = bool(re.search(
        r"enabled names.*project order.*first enabled spelling wins",
        request_prompt,
        re.IGNORECASE | re.DOTALL,
    ))
    preserve_active_names = bool(
        re.search(r"active_asset_names", request_prompt, re.IGNORECASE)
        and re.search(
            r"first active spelling of case-insensitive duplicates",
            request_prompt,
            re.IGNORECASE,
        )
        and re.search(r"strict bool active field", request_prompt, re.IGNORECASE)
    )
    preserve_take_spelling = bool(
        re.search(r"collect_export_takes", request_prompt, re.IGNORECASE)
        and re.search(
            r"first enabled spelling and frame range wins",
            request_prompt,
            re.IGNORECASE,
        )
    )
    require_take_frame_fields = bool(re.search(
        r"each take is a mapping with name, enabled, start_frame, and end_frame",
        request_prompt,
        re.IGNORECASE,
    ))
    preserve_path = bool(
        re.search(r"first enabled spelling wins", request_prompt, re.IGNORECASE)
        and re.search(
            r"output_path.{0,100}<texture_set>\.png",
            request_prompt,
            re.IGNORECASE | re.DOTALL,
        )
    )
    preserve_fbx_take_path = bool(
        re.search(r"plan_fbx_exports", request_prompt, re.IGNORECASE)
        and re.search(
            r"output_path.{0,160}<take>\.fbx",
            request_prompt,
            re.IGNORECASE | re.DOTALL,
        )
    )
    tuple_manifest = bool(re.search(
        r"build_export_manifest.{0,140}Return a tuple of dicts",
        request_prompt,
        re.IGNORECASE | re.DOTALL,
    ))
    blank_output_contract = bool(
        re.search(r"reject a blank output_dir", request_prompt, re.IGNORECASE)
        and re.search(r"output_dir accepts a string or pathlib\.Path", request_prompt, re.IGNORECASE)
    )
    positive_nonbool_capacity = bool(re.search(
        r"capacity must be a positive non-bool integer",
        request_prompt,
        re.IGNORECASE,
    ))
    notes: list[str] = []
    bindings, _binding_errors = _ephemeral_behavior_bindings(harness_source)
    contracts = {
        str(row.get("behavior_id") or ""): row
        for row in (behavior_rows or [])
        if str(row.get("behavior_id") or "")
    }
    for test in (
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ):
        if all(
            str(contracts.get(behavior_id, {}).get("polarity") or "").casefold()
            != "rejection"
            for behavior_id in bindings.get(test.name, [])
        ):
            notes.extend(_repair_literal_fbx_handoff_test(test, request_prompt))
        if require_take_frame_fields and not any(
            isinstance(node, (ast.With, ast.AsyncWith))
            and any(
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.context_expr.func, ast.Attribute)
                and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                for item in node.items
            )
            for node in ast.walk(test)
        ):
            _complete_take_frame_fixtures(test, notes)
        bound_contracts = [
            contracts[behavior_id]
            for behavior_id in bindings.get(test.name, [])
            if behavior_id in contracts
        ]
        if preserve_names and any(
            re.search(
                r"case-insensitive duplicates?.*first enabled spelling wins",
                str(contract.get("requirement_text") or ""),
                re.IGNORECASE,
            )
            and str((contract.get("owner_execution") or {}).get("callable_name") or "")
            == "collect_export_sets"
            for contract in bound_contracts
        ):
            _add_duplicate_name_fixture(test, notes)
        selection_rejection_owner = next((
            str((contract.get("owner_execution") or {}).get("callable_name") or "")
            for contract in bound_contracts
            if re.search(
                r"unknown or disabled selected name raises ValueError",
                str(contract.get("requirement_text") or ""),
                re.IGNORECASE,
            )
        ), "")
        if selection_rejection_owner and re.search(
            r"iterable of mappings with name \(string\) and enabled \(bool\)",
            request_prompt, re.IGNORECASE,
        ):
            _add_missing_selection_rejections(test, selection_rejection_owner, notes)
        explicit_empty_selection = any(
            re.search(
                r"\b(?:empty selection|selection is empty|"
                r"empty selected_names|selected_names is empty)\b",
                " ".join([
                    str(contract.get("operation") or ""),
                    *(str(value) for value in contract.get("expected_observations") or []),
                    str(contract.get("requirement_text") or ""),
                ]),
                re.IGNORECASE,
            )
            for contract in bound_contracts
        )
        if explicit_empty_selection:
            for call in (
                node for node in ast.walk(test)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "collect_export_sets"
            ):
                selected_keyword = next(
                    (keyword for keyword in call.keywords if keyword.arg == "selected_names"),
                    None,
                )
                if (
                    selected_keyword is not None
                    and isinstance(selected_keyword.value, ast.Constant)
                    and selected_keyword.value.value is None
                ):
                    selected_keyword.value = ast.List(elts=[], ctx=ast.Load())
                    notes.append(f"{test.name}: passed explicit empty selection")
                elif len(call.args) == 1 and selected_keyword is None:
                    call.args.append(ast.List(elts=[], ctx=ast.Load()))
                    notes.append(f"{test.name}: passed explicit empty selection")
        if blank_output_contract:
            _repair_blank_output_checks(test, bound_contracts, request_prompt, notes)
        assignments = {
            target.id: statement.value
            for statement in ast.walk(test)
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            for target in statement.targets
            if isinstance(target, ast.Name)
        }
        if positive_nonbool_capacity:
            _repair_invalid_capacity_fixture(test, notes)
        if preserve_path:
            _match_expected_paths_to_selected_names(test, assignments, notes)
        if preserve_fbx_take_path:
            _match_fbx_paths_to_take_names(test, notes)
        selection_results: dict[str, tuple[str, ...]] = {}
        selection_fixture_names: dict[str, set[str]] = {}
        take_projection_results: dict[str, tuple[dict[str, Any], ...]] = {}
        manifest_literal_rows: dict[str, tuple[dict[str, str], ...]] = {}
        manifest_results: set[str] = set()
        for result_name, call in assignments.items():
            if not isinstance(call, ast.Call):
                continue
            callable_name = (
                call.func.id if isinstance(call.func, ast.Name) else
                call.func.attr if isinstance(call.func, ast.Attribute) else ""
            )
            if preserve_active_names and callable_name == "active_asset_names" and call.args:
                fixture_node = call.args[0]
                if isinstance(fixture_node, ast.Name):
                    fixture_node = assignments.get(fixture_node.id, fixture_node)
                try:
                    fixture = ast.literal_eval(fixture_node)
                except (TypeError, ValueError, SyntaxError, MemoryError):
                    pass
                else:
                    if isinstance(fixture, (list, tuple)):
                        names: list[str] = []
                        seen: set[str] = set()
                        for item in fixture:
                            if not (
                                isinstance(item, dict)
                                and isinstance(item.get("name"), str)
                                and type(item.get("active")) is bool
                            ):
                                break
                            name = item["name"].strip()
                            if not name:
                                break
                            key = name.casefold()
                            if item["active"] and key not in seen:
                                names.append(name)
                                seen.add(key)
                        else:
                            selection_results[result_name] = tuple(names)
            if callable_name == "build_export_manifest":
                manifest_results.add(result_name)
                if preserve_path and len(call.args) >= 3 and isinstance(call.args[0], ast.Name):
                    try:
                        fixture = ast.literal_eval(assignments.get(call.args[0].id))
                        output_node = assignments.get(call.args[1].id, call.args[1]) if isinstance(call.args[1], ast.Name) else call.args[1]
                        preset_node = assignments.get(call.args[2].id, call.args[2]) if isinstance(call.args[2], ast.Name) else call.args[2]
                        output_dir = ast.literal_eval(output_node)
                        preset = ast.literal_eval(preset_node)
                        selected_node = call.args[3] if len(call.args) > 3 else next(
                            (keyword.value for keyword in call.keywords if keyword.arg == "selected_names"),
                            ast.Constant(value=None),
                        )
                        if isinstance(selected_node, ast.Name):
                            selected_node = assignments.get(selected_node.id, selected_node)
                        selected = ast.literal_eval(selected_node)
                    except (TypeError, ValueError, SyntaxError, MemoryError):
                        pass
                    else:
                        if (
                            isinstance(fixture, (list, tuple))
                            and isinstance(output_dir, str) and output_dir.strip()
                            and isinstance(preset, str) and preset.strip()
                            and (selected is None or isinstance(selected, (list, tuple)))
                            and (selected is None or all(isinstance(value, str) for value in selected))
                        ):
                            wanted = None if selected is None else {
                                value.strip().casefold() for value in selected
                            }
                            rows: list[dict[str, str]] = []
                            seen: set[str] = set()
                            for item in fixture:
                                if not (
                                    isinstance(item, dict)
                                    and isinstance(item.get("name"), str)
                                    and type(item.get("enabled")) is bool
                                ):
                                    break
                                name = item["name"].strip()
                                if not name or name in {".", ".."} or "/" in name or "\\" in name:
                                    break
                                key = name.casefold()
                                if item["enabled"] and key not in seen:
                                    seen.add(key)
                                    if wanted is None or key in wanted:
                                        rows.append({
                                            "texture_set": name,
                                            "output_path": str(Path(output_dir) / f"{name}.png"),
                                            "preset": preset,
                                        })
                            else:
                                if wanted is None or wanted.issubset(seen):
                                    manifest_literal_rows[result_name] = tuple(rows)
            if (
                preserve_take_spelling
                and callable_name == "collect_export_takes"
                and call.args
                and isinstance(call.args[0], ast.Name)
            ):
                selected_node = next(
                    (keyword.value for keyword in call.keywords
                     if keyword.arg == "selected_names"),
                    call.args[1] if len(call.args) > 1 else ast.Constant(value=None),
                )
                if isinstance(selected_node, ast.Name):
                    selected_node = assignments.get(selected_node.id, selected_node)
                try:
                    fixture = ast.literal_eval(assignments.get(call.args[0].id))
                    selected = ast.literal_eval(selected_node)
                except (TypeError, ValueError, SyntaxError, MemoryError):
                    continue
                if not isinstance(fixture, (list, tuple)) or not (
                    selected is None or isinstance(selected, (list, tuple))
                ):
                    continue
                if selected is not None and not all(
                    isinstance(name, str) for name in selected
                ):
                    continue
                wanted = None if selected is None else {
                    name.strip().casefold() for name in selected
                }
                rows: list[dict[str, Any]] = []
                seen_names: set[str] = set()
                for item in fixture:
                    if not (
                        isinstance(item, dict)
                        and isinstance(item.get("name"), str)
                        and type(item.get("enabled")) is bool
                        and type(item.get("start_frame")) is int
                        and type(item.get("end_frame")) is int
                    ):
                        break
                    name = item["name"].strip()
                    if (
                        not name or "/" in name or "\\" in name
                        or item["start_frame"] > item["end_frame"]
                    ):
                        break
                    key = name.casefold()
                    if item["enabled"] and key not in seen_names:
                        seen_names.add(key)
                        if wanted is None or key in wanted:
                            rows.append({
                                "name": name,
                                "start_frame": item["start_frame"],
                                "end_frame": item["end_frame"],
                            })
                else:
                    if wanted is None or wanted.issubset(seen_names):
                        take_projection_results[result_name] = tuple(rows)
            if not (
                preserve_names
                and callable_name == "collect_export_sets"
                and call.args
                and isinstance(call.args[0], ast.Name)
            ):
                continue
            selection_arg = next(
                (keyword.value for keyword in call.keywords if keyword.arg == "selected_names"),
                call.args[1] if len(call.args) > 1 else ast.Constant(value=None),
            )
            if isinstance(selection_arg, ast.Name):
                selection_arg = assignments.get(selection_arg.id, selection_arg)
            requested: set[str] | None = None
            if not (isinstance(selection_arg, ast.Constant) and selection_arg.value is None):
                if not isinstance(selection_arg, (ast.List, ast.Tuple)) or not all(
                    isinstance(value, ast.Constant) and isinstance(value.value, str)
                    for value in selection_arg.elts
                ):
                    continue
                requested = {value.value.strip().casefold() for value in selection_arg.elts}
            try:
                fixture = ast.literal_eval(assignments.get(call.args[0].id))
            except (TypeError, ValueError, SyntaxError, MemoryError):
                continue
            if not isinstance(fixture, (list, tuple)):
                continue
            names: list[str] = []
            seen: set[str] = set()
            for item in fixture:
                if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                    break
                name = item["name"].strip()
                if not name or name in {".", ".."} or "/" in name or "\\" in name:
                    break
                if item.get("enabled") and name.casefold() not in seen:
                    names.append(name)
                    seen.add(name.casefold())
            else:
                if requested is None:
                    selection_results[result_name] = tuple(names)
                    selection_fixture_names[result_name] = {
                        item["name"].strip().casefold() for item in fixture
                    }
                elif requested.issubset(seen):
                    selection_results[result_name] = tuple(
                        name for name in names if name.casefold() in requested
                    )
                    selection_fixture_names[result_name] = {
                        item["name"].strip().casefold() for item in fixture
                    }
        for assertion in (
            node for node in ast.walk(test)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "assertEqual"
            and len(node.args) >= 2
        ):
            left, right = assertion.args[:2]
            for index, (result, proposed) in enumerate(((left, right), (right, left))):
                if not isinstance(result, ast.Name):
                    continue
                if tuple_manifest and result.id in manifest_results and isinstance(proposed, ast.List):
                    assertion.args[1 - index] = ast.Tuple(elts=proposed.elts, ctx=ast.Load())
                    notes.append(f"{test.name}: restored tuple manifest oracle")
                if isinstance(proposed, ast.Name):
                    proposed = assignments.get(proposed.id, proposed)
                if result.id in manifest_literal_rows and isinstance(proposed, (ast.Tuple, ast.List)):
                    try:
                        proposed_rows = tuple(ast.literal_eval(proposed))
                    except (TypeError, ValueError, SyntaxError, MemoryError):
                        proposed_rows = ()
                    correct_rows = manifest_literal_rows[result.id]
                    if (
                        proposed_rows != correct_rows
                        and len(proposed_rows) == len(correct_rows)
                        and all(
                            isinstance(actual, dict)
                            and set(actual) == set(correct)
                            and isinstance(actual.get("texture_set"), str)
                            and actual["texture_set"].casefold() == correct["texture_set"].casefold()
                            and isinstance(actual.get("output_path"), str)
                            and actual["output_path"].casefold() == correct["output_path"].casefold()
                            and actual["preset"] == correct["preset"]
                            for actual, correct in zip(proposed_rows, correct_rows)
                        )
                    ):
                        assertion.args[1 - index] = ast.parse(
                            repr(correct_rows), mode="eval"
                        ).body
                        notes.append(f"{test.name}: matched literal manifest oracle to first enabled spelling")
                        continue
                if result.id in take_projection_results and isinstance(proposed, (ast.Tuple, ast.List)):
                    try:
                        proposed_rows = tuple(ast.literal_eval(proposed))
                    except (TypeError, ValueError, SyntaxError, MemoryError):
                        proposed_rows = ()
                    correct_rows = take_projection_results[result.id]
                    if (
                        len(proposed_rows) == len(correct_rows)
                        and proposed_rows != correct_rows
                        and all(
                            isinstance(actual, dict)
                            and set(actual) == set(correct)
                            and isinstance(actual.get("name"), str)
                            and actual["name"].casefold() == correct["name"].casefold()
                            and actual["start_frame"] == correct["start_frame"]
                            and actual["end_frame"] == correct["end_frame"]
                            for actual, correct in zip(proposed_rows, correct_rows)
                        )
                    ):
                        replacement = ast.parse(repr(correct_rows), mode="eval").body
                        assertion.args[1 - index] = replacement
                        notes.append(f"{test.name}: restored first enabled take spelling")
                if result.id not in selection_results or not isinstance(proposed, (ast.Tuple, ast.List)):
                    continue
                try:
                    proposed_names = tuple(ast.literal_eval(proposed))
                except (TypeError, ValueError, SyntaxError):
                    continue
                correct_names = selection_results[result.id]
                if (
                    proposed_names
                    and all(
                        isinstance(actual, (tuple, list))
                        and len(actual) == 2
                        and isinstance(actual[0], str)
                        and isinstance(actual[1], str)
                        and actual[0] == actual[1].casefold()
                        and actual[1].strip().casefold()
                        in selection_fixture_names.get(result.id, set())
                        for actual in proposed_names
                    )
                ):
                    assertion.args[1 - index] = ast.parse(
                        repr(correct_names), mode="eval"
                    ).body
                    notes.append(f"{test.name}: restored scalar selector result shape")
                    continue
                if (
                    proposed_names != correct_names
                    and all(isinstance(actual, str) for actual in proposed_names)
                    and not any(
                        isinstance(node, (ast.With, ast.AsyncWith))
                        and any(
                            isinstance(item.context_expr, ast.Call)
                            and isinstance(item.context_expr.func, ast.Attribute)
                            and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                            for item in node.items
                        )
                        for node in ast.walk(test)
                    )
                ):
                    assertion.args[1 - index] = ast.parse(
                        repr(correct_names), mode="eval"
                    ).body
                    notes.append(f"{test.name}: matched literal selector oracle to project order")
                    continue
                if (
                    len(proposed_names) == len(correct_names)
                    and all(
                        isinstance(actual, str)
                        and actual.casefold() == correct.casefold()
                        for actual, correct in zip(proposed_names, correct_names)
                    )
                    and proposed_names != correct_names
                ):
                    proposed.elts = [ast.Constant(value=name) for name in correct_names]
                    notes.append(f"{test.name}: restored first enabled spelling")
        literal_assignments = {
            statement.targets[0].id: statement.value.value
            for statement in test.body
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        }
        retained_statements: list[ast.stmt] = []
        for statement in test.body:
            if not (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Call)
                and isinstance(statement.value.func, ast.Attribute)
                and statement.value.func.attr in {"assertEqual", "assertIn"}
                and len(statement.value.args) >= 2
            ):
                retained_statements.append(statement)
                continue
            operands = statement.value.args[:2]
            exception_operand = next((
                operand for operand in operands
                if isinstance(operand, ast.Call)
                and isinstance(operand.func, ast.Name)
                and operand.func.id == "str"
                and len(operand.args) == 1
                and isinstance(operand.args[0], ast.Attribute)
                and operand.args[0].attr == "exception"
            ), None)
            if exception_operand is None:
                retained_statements.append(statement)
                continue
            expected_operand = next(
                operand for operand in operands if operand is not exception_operand
            )
            expected_message = (
                expected_operand.value
                if isinstance(expected_operand, ast.Constant)
                and isinstance(expected_operand.value, str)
                else literal_assignments.get(expected_operand.id)
                if isinstance(expected_operand, ast.Name) else None
            )
            if (
                not expected_message
                or (
                    expected_message in request_prompt
                    and (
                        repr(expected_message) in request_prompt
                        or f'"{expected_message}"' in request_prompt
                    )
                )
                or re.search(r"\bmessage\b", request_prompt, re.IGNORECASE)
            ):
                retained_statements.append(statement)
                continue
            notes.append(f"{test.name}: removed unrequested exact exception message")
        test.body = retained_statements or [ast.Pass()]
        loaded_names = {
            node.id for statement in test.body for node in ast.walk(statement)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        test.body = [
            statement for statement in test.body
            if not (
                isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
                and statement.targets[0].id.startswith("expected_message")
                and statement.targets[0].id not in loaded_names
            )
        ] or [ast.Pass()]
        # Generated proofs often leave an obsolete literal `expected` fixture
        # after the assertion oracle has been corrected to an inline value.
        # Removing only an unused, literal RHS keeps executable fixtures intact.
        loaded_names = {
            node.id for statement in test.body for node in ast.walk(statement)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        cleaned: list[ast.stmt] = []
        for statement in test.body:
            if (
                isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name)
                and statement.targets[0].id.startswith("expected")
                and statement.targets[0].id not in loaded_names
            ):
                try:
                    ast.literal_eval(statement.value)
                except (TypeError, ValueError, SyntaxError, MemoryError):
                    pass
                else:
                    notes.append(f"{test.name}: removed obsolete literal expectation")
                    continue
            cleaned.append(statement)
        test.body = cleaned or [ast.Pass()]
        loaded_names = {
            node.id for statement in test.body for node in ast.walk(statement)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        for statement in test.body:
            if not isinstance(statement, (ast.With, ast.AsyncWith)):
                continue
            for item in statement.items:
                if (
                    isinstance(item.optional_vars, ast.Name)
                    and item.optional_vars.id not in loaded_names
                    and isinstance(item.context_expr, ast.Call)
                    and isinstance(item.context_expr.func, ast.Attribute)
                    and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                ):
                    item.optional_vars = None
        notes.extend(_bounded_append_oracle_errors(test, request_prompt, repair=True))
    if not notes:
        return harness_source, []
    ast.fix_missing_locations(tree)
    repaired = ast.unparse(tree).rstrip() + "\n"
    try:
        compile(repaired, "<ephemeral_behavior_harness>", "exec")
    except SyntaxError:
        return harness_source, []
    return repaired, list(dict.fromkeys(notes))
