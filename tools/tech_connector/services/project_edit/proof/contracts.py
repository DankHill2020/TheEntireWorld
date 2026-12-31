"""Check behavioral assertions against the approved test contracts."""
from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.proof.requirements import (
    _bounded_append_oracle_errors,
    _duplicate_status_field,
    _ephemeral_behavior_bindings,
    _literal_handoff_proof_errors,
)


def _ephemeral_harness_behavior_contract_errors(
    harness_source: str,
    behavior_rows: list[dict[str, Any]],
    *,
    generated_files: list[tuple[str, str, str]],
    request_prompt: str = "",
) -> list[str]:
    """Validate disposable proofs against approved behavior metadata."""

    try:
        tree = ast.parse(harness_source, filename="<ephemeral_behavior_harness>")
    except SyntaxError:
        return []
    bindings, binding_errors = _ephemeral_behavior_bindings(harness_source)
    if binding_errors:
        return binding_errors
    tests = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    }
    test_execution_nodes: dict[str, list[ast.AST]] = {}
    for class_node in (
        node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    ):
        methods = {
            node.name: node
            for node in class_node.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        lifecycle = [
            methods[name]
            for name in ("setUpClass", "setUp")
            if name in methods
        ]
        for method_name, method_node in methods.items():
            if method_name.startswith("test_"):
                test_execution_nodes[method_name] = [
                    *lifecycle,
                    method_node,
                ]
    contracts = {
        str(row.get("behavior_id") or ""): row
        for row in behavior_rows
        if str(row.get("behavior_id") or "")
    }
    production_call_sequences: dict[str, list[str]] = {}
    production_parameters: dict[str, list[str]] = {}
    for _path, _original, production_source in generated_files:
        try:
            production_tree = ast.parse(production_source)
        except SyntaxError:
            continue
        for production_callable in (
            node
            for node in ast.walk(production_tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ):
            production_parameters.setdefault(
                production_callable.name,
                [arg.arg for arg in production_callable.args.posonlyargs]
                + [arg.arg for arg in production_callable.args.args],
            )
            ordered_production_calls = sorted(
                (
                    call
                    for call in ast.walk(production_callable)
                    if isinstance(call, ast.Call)
                ),
                key=lambda call: (
                    int(getattr(call, "lineno", 0)),
                    int(getattr(call, "col_offset", 0)),
                ),
            )
            production_call_sequences.setdefault(
                production_callable.name,
                [
                    (
                        call.func.id
                        if isinstance(call.func, ast.Name)
                        else call.func.attr
                        if isinstance(call.func, ast.Attribute)
                        else ""
                    )
                    for call in ordered_production_calls
                    if isinstance(call.func, (ast.Name, ast.Attribute))
                ],
            )

    def expand_production_calls(call_names: list[str]) -> list[str]:
        """Expand public calls through their real generated call graph in order."""

        expanded: list[str] = []

        def visit(call_name: str, active: set[str]) -> None:
            if not call_name:
                return
            expanded.append(call_name)
            if call_name in active:
                return
            next_active = {*active, call_name}
            for nested_name in production_call_sequences.get(call_name, []):
                visit(nested_name, next_active)

        for name in call_names:
            visit(name, set())
        return expanded

    from tech_connector.services.proof_collaborator_service import verified_function_import_aliases
    verified_import_aliases = verified_function_import_aliases(tree, generated_files or [])
    errors: list[str] = []
    for test_name, behavior_ids in bindings.items():
        test = tests.get(test_name)
        if test is None:
            continue
        errors.extend(_bounded_append_oracle_errors(test, request_prompt))
        execution_nodes = test_execution_nodes.get(test_name, [test])
        assertion_calls = [
            call
            for call in ast.walk(test)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr.startswith("assert")
        ]
        assertion_statements = [
            statement
            for statement in ast.walk(test)
            if isinstance(statement, ast.Assert)
        ]
        ordered_calls = sorted(
            (
                call
                for execution_node in execution_nodes
                for call in ast.walk(execution_node)
                if isinstance(call, ast.Call)
            ),
            key=lambda call: (
                int(getattr(call, "lineno", 0)),
                int(getattr(call, "col_offset", 0)),
            ),
        )
        ordered_call_names = [
            (
                call.func.id
                if isinstance(call.func, ast.Name)
                else call.func.attr
                if isinstance(call.func, ast.Attribute)
                else ""
            )
            for call in ordered_calls
        ]
        call_aliases = dict(verified_import_aliases)
        for execution_node in execution_nodes:
            for assignment in ast.walk(execution_node):
                if (
                    not isinstance(assignment, ast.Assign)
                    or len(assignment.targets) != 1
                    or not isinstance(assignment.targets[0], ast.Name)
                ):
                    continue
                alias_name = assignment.targets[0].id
                call_aliases.pop(alias_name, None)
                value = assignment.value
                if isinstance(value, ast.Attribute):
                    call_aliases[alias_name] = value.attr
                elif (
                    isinstance(value, ast.Call)
                    and isinstance(value.func, ast.Name)
                    and value.func.id == "getattr"
                    and len(value.args) >= 2
                    and isinstance(value.args[1], ast.Constant)
                    and isinstance(value.args[1].value, str)
                ):
                    call_aliases[alias_name] = value.args[1].value
        ordered_call_names = [
            call_aliases.get(name, name) for name in ordered_call_names
        ]
        ordered_call_names = expand_production_calls(ordered_call_names)
        called_names = {name for name in ordered_call_names if name}
        for assertion in assertion_calls:
            if (
                assertion.func.attr in {"assertRaises", "assertRaisesRegex"}
                and len(assertion.args) >= 2
            ):
                callable_index = 2 if assertion.func.attr == 'assertRaisesRegex' else 1
                if len(assertion.args) <= callable_index:
                    continue
                asserted_callable = assertion.args[callable_index]
                if isinstance(asserted_callable, ast.Name):
                    called_names.update(expand_production_calls([
                        call_aliases.get(asserted_callable.id, asserted_callable.id)
                    ]))
                elif isinstance(asserted_callable, ast.Attribute):
                    called_names.add(asserted_callable.attr)
        asserted_rejections = [
            assertion
            for assertion in assertion_calls
            if assertion.func.attr in {"assertRaises", "assertRaisesRegex"}
        ]
        bound_contracts = [
            contracts[behavior_id]
            for behavior_id in behavior_ids
            if behavior_id in contracts
        ]
        simple_values: dict[str, ast.expr] = {}
        for execution_node in execution_nodes:
            for assignment in ast.walk(execution_node):
                if (
                    isinstance(assignment, ast.Assign)
                    and len(assignment.targets) == 1
                    and isinstance(assignment.targets[0], ast.Name)
                ):
                    simple_values[assignment.targets[0].id] = assignment.value

        def resolved_value(value: ast.expr) -> ast.expr:
            seen: set[str] = set()
            while isinstance(value, ast.Name) and value.id in simple_values:
                if value.id in seen:
                    break
                seen.add(value.id)
                value = simple_values[value.id]
            return value

        from tech_connector.services.proof_fixture_resolution_service import CallSiteFixtureResolver
        fixture_resolver=CallSiteFixtureResolver(test)

        def owner_for_call(call: ast.Call) -> str:
            if isinstance(call.func,ast.Name):return call_aliases.get(call.func.id,call.func.id)
            return call.func.attr if isinstance(call.func,ast.Attribute) else ''

        def owner_argument_values(owner_name: str, argument: str) -> list[ast.expr]:
            """Find explicit arguments passed to the real approved owner."""

            positions = production_parameters.get(owner_name, [])
            values: list[ast.expr] = []
            for call in ordered_calls:
                call_name = (
                    call.func.id if isinstance(call.func, ast.Name)
                    else call.func.attr if isinstance(call.func, ast.Attribute)
                    else ""
                )
                call_name = call_aliases.get(call_name, call_name)
                args = call.args
                if call_name in {"assertRaises", "assertRaisesRegex"}:
                    callable_index = 1 if call_name == "assertRaises" else 2
                    if len(args) <= callable_index:
                        continue
                    callable_arg = args[callable_index]
                    call_name = (
                        callable_arg.id if isinstance(callable_arg, ast.Name)
                        else callable_arg.attr if isinstance(callable_arg, ast.Attribute)
                        else ""
                    )
                    call_name = call_aliases.get(call_name, call_name)
                    args = args[callable_index + 1:]
                if call_name != owner_name:
                    continue
                values.extend(
                    fixture_resolver.at_call(keyword.value, call)
                    for keyword in call.keywords
                    if keyword.arg == argument
                )
                if argument in positions:
                    position = positions.index(argument)
                    if positions and positions[0] in {"self", "cls"}:
                        position -= 1
                    if 0 <= position < len(args):
                        values.append(fixture_resolver.at_call(args[position], call))
            return values

        for contract in bound_contracts:
            contract_text = " ".join([
                str(contract.get("operation") or ""),
                *(str(value) for value in contract.get("expected_observations") or []),
                str(contract.get("requirement_text") or ""),
            ]).casefold()
            owner_name = str(
                (contract.get("owner_execution") or {}).get("callable_name") or ""
            )
            if not owner_name:
                continue
            if (
                str(contract.get("polarity") or "").casefold() != "rejection"
                and {"exports", "unreal_folder"}.issubset(
                    production_parameters.get(owner_name, [])
                )
            ):
                errors.extend(_literal_handoff_proof_errors(
                    test, owner_name, request_prompt,
                ))
            if (
                str(contract.get("polarity") or "").casefold() != "rejection"
                and "unreal_folder" in production_parameters.get(owner_name, [])
                and re.search(r"/Game(?:\s+or\s+|/\.\.\.)", request_prompt)
            ):
                for value in owner_argument_values(owner_name, "unreal_folder"):
                    try:
                        folder = ast.literal_eval(value)
                    except (TypeError, ValueError, SyntaxError, MemoryError):
                        continue
                    if isinstance(folder, str) and not (
                        folder == "/Game" or folder.startswith("/Game/")
                    ):
                        errors.append(
                            f"{test_name}: positive virtual asset fixture uses "
                            f"unapproved unreal_folder {folder!r}; use a /Game path."
                        )
                        break
            if re.search(
                r"(?:case.insensitiv\w*.{0,50}duplicat|"
                r"duplicat\w*.{0,50}case.insensitiv)",
                contract_text,
            ):
                status_field = _duplicate_status_field(
                    str(contract.get("requirement_text") or ""), owner_name,
                )
                eligibility_required=bool(re.search(r"\b(?:enabled|active|selected|visible)\b",request_prompt+' '+str(contract.get('requirement_text') or ''),re.I)) or status_field!='enabled'
                parameters = production_parameters.get(owner_name, [])
                first_parameter = next(
                    (name for name in parameters if name not in {"self", "cls"}),
                    "",
                )
                contrasting_duplicate = False
                for value in owner_argument_values(owner_name, first_parameter):
                    try:
                        fixture = ast.literal_eval(value)
                    except (TypeError, ValueError, SyntaxError, MemoryError):
                        continue
                    if not isinstance(fixture, (list, tuple)):
                        continue
                    seen_spellings: dict[str, str] = {}
                    for item in fixture:
                        if isinstance(item,str) and not eligibility_required:
                            name=item
                        elif isinstance(item,dict):
                            if eligibility_required and item.get(status_field) is not True:continue
                            name=item.get('name')
                        else:continue
                        if status_field == "selected" and re.search(
                            r"visible\s+MESH", request_prompt, re.IGNORECASE
                        ) and (
                            item.get("hidden") is not False
                            or item.get("type") != "MESH"
                        ):
                            continue
                        if not isinstance(name, str):
                            continue
                        spelling = name.strip()
                        key = spelling.casefold()
                        if key in seen_spellings and seen_spellings[key] != spelling:
                            contrasting_duplicate = True
                            break
                        seen_spellings.setdefault(key, spelling)
                    if contrasting_duplicate:
                        break
                if not contrasting_duplicate:
                    errors.append(
                        f"{test_name}: `{contract.get('behavior_id')}` claims "
                        "case-insensitive deduplication proof but supplies no "
                        f"{status_field if eligibility_required else 'plain-string'} mixed-case duplicate names to its production "
                        "owner. Exercise two spellings of the same name and "
                        f"assert the first {status_field} spelling survives."
                    )
            if re.search(r"unknown\s+or\s+disabled\s+select", contract_text):
                parameters = production_parameters.get(owner_name, [])
                snapshot_argument = next(
                    (name for name in parameters if name not in {"self", "cls"}),
                    "",
                )
                # A proof may reassign its fixture between the unknown and
                # disabled calls. The test-wide simple_values map holds only
                # the final assignment, so resolve each call at its own line.
                covered_rejections: set[str] = set()
                for with_node in (
                    node for node in ast.walk(test)
                    if isinstance(node, (ast.With, ast.AsyncWith))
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
                        node for statement in with_node.body
                        for node in ast.walk(statement)
                        if isinstance(node, ast.Call)
                        and owner_for_call(node) == owner_name
                    ):
                        def argument_value(argument: str) -> ast.expr | None:
                            keyword_value = next(
                                (keyword.value for keyword in call.keywords
                                 if keyword.arg == argument),
                                None,
                            )
                            if keyword_value is not None:
                                return fixture_resolver.at_call(keyword_value, call)
                            if argument not in parameters:
                                return None
                            position = parameters.index(argument)
                            if parameters and parameters[0] in {"self", "cls"}:
                                position -= 1
                            return (
                                fixture_resolver.at_call(call.args[position], call)
                                if 0 <= position < len(call.args) else None
                            )

                        try:
                            fixture = ast.literal_eval(argument_value(snapshot_argument))
                            selected = ast.literal_eval(argument_value("selected_names"))
                        except (TypeError, ValueError, SyntaxError, MemoryError):
                            continue
                        if not isinstance(fixture, (list, tuple)) or not isinstance(selected, (list, tuple)):
                            continue
                        if len(selected) != 1 or not isinstance(selected[0], str):
                            continue
                        states: dict[str, set[bool]] = {}
                        for item in fixture:
                            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                                break
                            name = item["name"].strip()
                            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", name):
                                break
                            enabled = item.get("enabled")
                            if type(enabled) is not bool:
                                break
                            if "start_frame" in item or "end_frame" in item:
                                start, end = item.get("start_frame"), item.get("end_frame")
                                if type(start) is not int or type(end) is not int or start > end:
                                    break
                            states.setdefault(name.casefold(), set()).add(enabled)
                        else:
                            key = selected[0].strip().casefold()
                            if not re.fullmatch(r"[a-z][a-z0-9_]*", key):
                                continue
                            if key not in states:
                                covered_rejections.add("unknown")
                            elif states.get(key) == {False}:
                                covered_rejections.add("disabled")
                missing_rejections = {"unknown", "disabled"} - covered_rejections
                if missing_rejections:
                    errors.append(
                        f"{test_name}: `{contract.get('behavior_id')}` claims "
                        "unknown-or-disabled selection rejection but lacks "
                        "unconfounded ValueError fixtures for "
                        + ", ".join(sorted(missing_rejections))
                        + ". Use distinct valid-name snapshots and one explicit "
                        "selected name per rejection."
                    )
            if re.search(
                r"\b(?:empty selection|selection is empty|"
                r"empty selected_names|selected_names is empty)\b",
                contract_text,
            ):
                values = owner_argument_values(owner_name, "selected_names")
                if not any(
                    isinstance(value, (ast.List, ast.Tuple, ast.Set))
                    and not value.elts for value in values
                ):
                    errors.append(
                        f"{test_name}: `{contract.get('behavior_id')}` claims an "
                        "empty-selection proof but never passes an explicit empty "
                        "selected_names iterable to its production owner. None or "
                        "an omitted argument proves a different behavior."
                    )
            if re.search(
                r"selected_names\s*=\s*none\s+exports?\s+all\s+enabled",
                contract_text,
            ) and "selected_names" in production_parameters.get(owner_name, []):
                positions = production_parameters[owner_name]
                position = positions.index("selected_names")
                if positions and positions[0] in {"self", "cls"}:
                    position -= 1
                for with_node in (
                    node for node in ast.walk(test)
                    if isinstance(node, (ast.With, ast.AsyncWith))
                    and any(
                        isinstance(item.context_expr, ast.Call)
                        and isinstance(item.context_expr.func, ast.Attribute)
                        and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                        for item in node.items
                    )
                ):
                    for call in (
                        node for statement in with_node.body
                        for node in ast.walk(statement)
                        if isinstance(node, ast.Call)
                        and owner_for_call(node) == owner_name
                    ):
                        selected = next(
                            (keyword.value for keyword in call.keywords
                             if keyword.arg == "selected_names"),
                            call.args[position]
                            if 0 <= position < len(call.args) else None,
                        )
                        if selected is None or (
                            isinstance(resolved_value(selected), ast.Constant)
                            and resolved_value(selected).value is None
                        ):
                            errors.append(
                                f"{test_name}: `{contract.get('behavior_id')}` "
                                "expects all enabled names for omitted or None "
                                "selection, but asserts that the public owner raises."
                            )
            for argument in sorted(set(re.findall(
                r"\bblank\s+([A-Za-z_]\w*)\b", contract_text,
            ))):
                if argument not in production_parameters.get(owner_name, []):
                    continue
                values = owner_argument_values(owner_name, argument)
                if not any(
                    isinstance(value, ast.Constant)
                    and isinstance(value.value, str)
                    and not value.value.strip()
                    for value in values
                ):
                    errors.append(
                        f"{test_name}: `{contract.get('behavior_id')}` claims a "
                        f"blank `{argument}` proof but never passes an empty or "
                        "whitespace-only string to its production owner."
                    )
                if len(bound_contracts) == 1:
                    # The requested blank-string rejection does not authorize
                    # extra rejections of Path(), None, or ordinary nonblank
                    # values. Those false oracles can otherwise trigger a
                    # production repair despite a correct public callable.
                    positions = production_parameters.get(owner_name, [])
                    argument_position = positions.index(argument)
                    if positions and positions[0] in {"self", "cls"}:
                        argument_position -= 1
                    for with_node in (
                        node for node in ast.walk(test)
                        if isinstance(node, (ast.With, ast.AsyncWith))
                        and any(
                            isinstance(item.context_expr, ast.Call)
                            and isinstance(item.context_expr.func, ast.Attribute)
                            and item.context_expr.func.attr in {"assertRaises", "assertRaisesRegex"}
                            for item in node.items
                        )
                    ):
                        for call in (
                            node for statement in with_node.body
                            for node in ast.walk(statement)
                            if isinstance(node, ast.Call)
                            and owner_for_call(node) == owner_name
                        ):
                            explicit = next(
                                (keyword.value for keyword in call.keywords
                                 if keyword.arg == argument),
                                call.args[argument_position]
                                if 0 <= argument_position < len(call.args)
                                else None,
                            )
                            if explicit is None:
                                continue
                            explicit = fixture_resolver.at_call(explicit, call)
                            if (
                                argument == "output_dir"
                                and owner_name == "build_export_manifest"
                                and re.search(
                                    r"blank output_dir or preset",
                                    request_prompt,
                                    re.IGNORECASE,
                                )
                            ):
                                preset_value = next(
                                    (keyword.value for keyword in call.keywords
                                     if keyword.arg == "preset"),
                                    call.args[2] if len(call.args) >= 3 else None,
                                )
                                if preset_value is not None:
                                    preset_value = fixture_resolver.at_call(preset_value, call)
                                if (
                                    isinstance(preset_value, ast.Constant)
                                    and isinstance(preset_value.value, str)
                                    and not preset_value.value.strip()
                                ):
                                    continue
                            if not (
                                isinstance(explicit, ast.Constant)
                                and isinstance(explicit.value, str)
                                and not explicit.value.strip()
                            ):
                                errors.append(
                                    f"{test_name}: `{contract.get('behavior_id')}` "
                                    f"asserts unapproved rejection of nonblank `{argument}`; "
                                    "test only empty or whitespace-only strings for this clause."
                                )
                                break
        # The sidecar only declares which contracts a test claims to prove. A
        # single happy-path assertion cannot establish unrelated rejection,
        # ordering, path, and mutation requirements merely because all of their
        # IDs were bound to that method. Repeated IDs for the same observation
        # may share one assertion, but distinct observations need independent
        # executable checks before they can be marked as proved.
        distinct_observations = {
            (
                str(contract.get("operation") or "").strip().casefold(),
                str(contract.get("polarity") or "").strip().casefold(),
                tuple(
                    str(value).strip().casefold()
                    for value in contract.get("expected_observations") or []
                ),
            )
            for contract in bound_contracts
        }
        observable_assertions = len(assertion_calls) + len(assertion_statements)
        if observable_assertions < len(distinct_observations):
            errors.append(
                f"{test_name}: disposable proof binds "
                f"{len(distinct_observations)} distinct behavior observations "
                f"but executes only {observable_assertions} assertion(s). "
                "Add separate executable checks for the missing observations; "
                "ownership metadata alone is not proof."
            )
        approved_rejection_parts: list[str] = []
        for contract in bound_contracts:
            approved_rejection_parts.append(
                str(contract.get("operation") or "")
            )
            approved_rejection_parts.extend(
                str(value)
                for value in contract.get("expected_observations") or []
            )
        approved_rejection_text = " ".join(approved_rejection_parts)
        rejection_is_approved = bool(
            any(contract.get('propagated_exception_types') for contract in bound_contracts)
            or
            any(
                str(contract.get("polarity") or "") == "rejection"
                for contract in bound_contracts
            )
            or re.search(
                r"\b[A-Z][A-Za-z0-9_]*(?:Error|Exception)\b",
                approved_rejection_text,
            )
        )
        source_requirements = [
            str(contract.get("requirement_text") or "").strip()
            for contract in bound_contracts
            if str(contract.get("requirement_text") or "").strip()
        ]
        if source_requirements and not any(contract.get('propagated_exception_types') for contract in bound_contracts) and not any(
            re.search(
                r"\b(?:reject|raises?|invalid|unknown|"
                r"[A-Z][A-Za-z0-9_]*(?:Error|Exception))\b",
                requirement,
                re.IGNORECASE,
            )
            for requirement in source_requirements
        ):
            # A model-written behavior row cannot add an exception contract
            # to a positive clause that the user's requirement did not state.
            rejection_is_approved = False
        if not rejection_is_approved and any(
            re.search(r"\b(?:require|must|validate)\b|^\s*Accept\s+a\s+mapping\b|^\s*[A-Za-z_]\w*\s+is\s+(?:an?\s+)?(?:iterable|mapping|list|tuple|nonnegative|positive|string|integer)\b|^\s*Version\s+\d+\s+uses\b", requirement, re.IGNORECASE)
            for requirement in source_requirements
        ):
            # Requirements often split the schema and its malformed-input
            # rejection into adjacent clauses. A same-owner rejection clause
            # authorizes a negative fixture for that schema, even when this
            # particular proof capsule binds only the schema clause.
            bound_owners = {
                str((contract.get("owner_execution") or {}).get("callable_name") or "")
                for contract in bound_contracts
            }
            rejection_is_approved = any(
                str((contract.get("owner_execution") or {}).get("callable_name") or "")
                in bound_owners
                and re.search(
                    r"\breject\s+malformed\s+(?:rows?|records?|inputs?|arguments?|pairs?)\b"
                    r"|\bvalidate\b[^.!?\n]*\bwith\s+[A-Z]\w*(?:Error|Exception)\b",
                    str(contract.get("requirement_text") or ""),
                    re.IGNORECASE,
                )
                for contract in contracts.values()
            ) or bool(re.search(
                r"\breject\s+malformed\s+(?:rows?|records?|inputs?|arguments?|pairs?)\b"
                r"|\bvalidate\b[^.!?\n]*\bwith\s+[A-Z]\w*(?:Error|Exception)\b",
                request_prompt,
                re.IGNORECASE,
            ))
        if asserted_rejections and not rejection_is_approved:
            from tech_connector.services.proof_clause_intent_service import inherited_empty_validation_exceptions
            inherited={name for clause in source_requirements for name in inherited_empty_validation_exceptions(clause,request_prompt)}
            asserted={assertion.args[0].id for assertion in asserted_rejections if assertion.args and isinstance(assertion.args[0],ast.Name)}
            if len(inherited)==1 and asserted and len(asserted_rejections)==sum(bool(assertion.args and isinstance(assertion.args[0],ast.Name)) for assertion in asserted_rejections) and asserted<=inherited:
                rejection_is_approved=True
        if asserted_rejections and not rejection_is_approved:
            from tech_connector.services.default_outcome_authorization_service import reference_default_rejection_authorized
            rejection_is_approved=reference_default_rejection_authorized(test,bound_contracts,list(contracts.values()),asserted_rejections)
        if asserted_rejections and not rejection_is_approved:
            errors.append(
                f"{test_name}: disposable proof invents assertRaises behavior "
                "that is absent from every bound approved behavior contract. "
                "Remove the unapproved rejection assertion while preserving the "
                "approved actions and direct postcondition assertions."
            )
        for behavior_id in behavior_ids:
            contract = contracts.get(behavior_id)
            if contract is None:
                errors.append(
                    f"{test_name}: sidecar references unknown behavior "
                    f"`{behavior_id}`."
                )
                continue
            if not assertion_calls and not assertion_statements:
                errors.append(
                    f"{test_name}: `{behavior_id}` executes no observable assertion."
                )
            contract_owners = list(contract.get("production_owners") or [])
            forbidden_patch_symbols = {
                str(value)
                for value in (
                    contract.get("owner_execution") or {}
                ).get("forbidden_patch_symbols") or []
                if str(value)
            }
            protected_patch_targets = {
                str(owner.get("symbol") or "")
                for owner in contract_owners
                if isinstance(owner, Mapping)
                and str(owner.get("symbol") or "")
            }
            protected_patch_targets.update(
                f"{Path(str(owner.get('path') or '')).stem}."
                f"{str(owner.get('symbol') or '')}"
                for owner in contract_owners
                if isinstance(owner, Mapping)
                and str(owner.get("path") or "")
                and str(owner.get("symbol") or "")
            )
            protected_patch_targets.update(
                forbidden
                for forbidden in forbidden_patch_symbols
                if "." in forbidden
            )
            for call in ast.walk(test):
                if not isinstance(call, ast.Call):
                    continue
                patch_target = ""
                patch_object = False
                if (
                    isinstance(call.func, ast.Name)
                    and call.func.id == "patch"
                    and call.args
                    and isinstance(call.args[0], ast.Constant)
                    and isinstance(call.args[0].value, str)
                ):
                    patch_target = call.args[0].value
                elif (
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr == "object"
                    and isinstance(call.func.value, ast.Name)
                    and call.func.value.id == "patch"
                    and len(call.args) >= 2
                    and isinstance(call.args[1], ast.Constant)
                    and isinstance(call.args[1].value, str)
                ):
                    patch_target = call.args[1].value
                    patch_object = True
                patches_production_owner = bool(
                    patch_target
                    and (
                        any(
                            patch_target == protected
                            or "." in protected
                            and patch_target.endswith("." + protected)
                            for protected in protected_patch_targets
                        )
                        or patch_object
                        and patch_target in forbidden_patch_symbols
                    )
                )
                if patches_production_owner:
                    errors.append(
                        f"{test_name}: `{behavior_id}` patches approved owner "
                        f"`{patch_target}` instead of executing the real "
                        "production owner."
                    )
            declaration_invariant = (
                str(contract.get("polarity") or "") == "invariant"
                and (
                    len(contract_owners) > 1
                    or any(
                        str(owner.get("callable_name") or "")
                        == "<declaration>"
                        for owner in contract_owners
                        if isinstance(owner, Mapping)
                    )
                )
            )
            for owner in ([] if declaration_invariant else contract_owners):
                if not isinstance(owner, Mapping):
                    continue
                callable_name = str(owner.get("callable_name") or "")
                symbol = str(owner.get("symbol") or "")
                if callable_name == "<module>":
                    continue
                required_call = callable_name
                if callable_name == "<declaration>":
                    required_call = symbol.rsplit(".", 1)[-1]
                elif callable_name.startswith("__") and "." in symbol:
                    required_call = symbol.rsplit(".", 1)[0].rsplit(".", 1)[-1]
                if required_call and required_call not in called_names:
                    errors.append(
                        f"{test_name}: `{behavior_id}` does not execute approved "
                        f"production owner `{symbol}`."
                    )
            ordered_required_calls: list[str] = []
            for step in contract.get("execution_steps") or []:
                if not isinstance(step, Mapping):
                    continue
                callable_name = str(step.get("callable_name") or "")
                phase = str(step.get("phase") or "").casefold()
                if phase == "observation":
                    continue
                chunk_id = str(step.get("chunk_id") or "")
                matching_owner = next(
                    (
                        owner
                        for owner in contract_owners
                        if isinstance(owner, Mapping)
                        and str(owner.get("chunk_id") or "") == chunk_id
                        and str(owner.get("callable_name") or "") == callable_name
                    ),
                    None,
                )
                if matching_owner is None or callable_name == "<module>":
                    continue
                if (
                    phase == "setup"
                    and callable_name != "<declaration>"
                ):
                    continue
                if callable_name == "<declaration>":
                    required_call = str(
                        matching_owner.get("symbol") or ""
                    ).rsplit(".", 1)[-1]
                elif callable_name.startswith("__"):
                    owner_symbol = str(matching_owner.get("symbol") or "")
                    required_call = (
                        owner_symbol.rsplit(".", 1)[0].rsplit(".", 1)[-1]
                        if "." in owner_symbol
                        else callable_name
                    )
                else:
                    required_call = callable_name
                if required_call:
                    if (
                        not ordered_required_calls
                        or ordered_required_calls[-1] != required_call
                    ):
                        ordered_required_calls.append(required_call)
            if ordered_required_calls:
                required_index = 0
                for called_name in ordered_call_names:
                    if (
                        required_index < len(ordered_required_calls)
                        and called_name == ordered_required_calls[required_index]
                    ):
                        required_index += 1
                if required_index != len(ordered_required_calls):
                    errors.append(
                        f"{test_name}: `{behavior_id}` does not execute its approved "
                        "state transitions in order. Required call sequence: "
                        + " -> ".join(ordered_required_calls)
                        + "."
                    )
    if (
        re.search(r"first enabled spelling wins", request_prompt, re.IGNORECASE)
        and re.search(
            r"output_path.{0,100}<texture_set>\.png",
            request_prompt,
            re.IGNORECASE | re.DOTALL,
        )
    ):
        for test_name, test in tests.items():
            for row in (
                node for node in ast.walk(test) if isinstance(node, ast.Dict)
            ):
                fields = {
                    key.value: value
                    for key, value in zip(row.keys, row.values)
                    if isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                }
                name_node = fields.get("texture_set")
                path_node = fields.get("output_path")
                if not (
                    isinstance(name_node, ast.Constant)
                    and isinstance(name_node.value, str)
                    and path_node is not None
                ):
                    continue
                for literal in (
                    node.value for node in ast.walk(path_node)
                    if isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                ):
                    filename = literal.replace("\\", "/").rsplit("/", 1)[-1]
                    if not filename.casefold().endswith(".png"):
                        continue
                    stem = filename[:-4]
                    if stem.casefold() == name_node.value.casefold() and stem != name_node.value:
                        errors.append(
                            f"{test_name}: expected output_path lowercases or "
                            "recases the preserved texture_set spelling; "
                            "derive the filename from the same exact name."
                        )
    if re.search(
        r"enabled names.*project order.*first enabled spelling wins",
        request_prompt,
        re.IGNORECASE | re.DOTALL,
    ):
        for test_name, test in tests.items():
            fixtures = {
                target.id: statement.value
                for statement in ast.walk(test)
                if isinstance(statement, ast.Assign)
                and len(statement.targets) == 1
                for target in statement.targets
                if isinstance(target, ast.Name)
            }
            for result_name, call in fixtures.items():
                if not (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "collect_export_sets"
                    and len(call.args) == 1
                    and isinstance(call.args[0], ast.Name)
                    and not call.keywords
                ):
                    continue
                fixture_node = fixtures.get(call.args[0].id)
                try:
                    texture_sets = ast.literal_eval(fixture_node)
                except (TypeError, ValueError, SyntaxError, MemoryError):
                    continue
                if not isinstance(texture_sets, (list, tuple)):
                    continue
                expected_names: list[str] = []
                seen_names: set[str] = set()
                for item in texture_sets:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                        break
                    name = item["name"].strip()
                    if not name or name in {".", ".."} or "/" in name or "\\" in name:
                        break
                    if item.get("enabled") and name.casefold() not in seen_names:
                        expected_names.append(name)
                        seen_names.add(name.casefold())
                else:
                    for assertion in (
                        node for node in ast.walk(test)
                        if isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "assertEqual"
                        and len(node.args) >= 2
                    ):
                        left, right = assertion.args[:2]
                        observed = (
                            right if isinstance(left, ast.Name) and left.id == result_name
                            else left if isinstance(right, ast.Name) and right.id == result_name
                            else None
                        )
                        if not isinstance(observed, (ast.Tuple, ast.List)):
                            continue
                        try:
                            proposed_names = ast.literal_eval(observed)
                        except (TypeError, ValueError, SyntaxError):
                            continue
                        if tuple(proposed_names) != tuple(expected_names):
                            errors.append(
                                f"{test_name}: expected export-set names contradict "
                                "the literal fixture's enabled project order and "
                                "first enabled spelling."
                            )
    if re.search(
        r"build_export_manifest.{0,140}Return a tuple of dicts",
        request_prompt,
        re.IGNORECASE | re.DOTALL,
    ):
        for test_name, test in tests.items():
            manifest_results = {
                target.id
                for assignment in ast.walk(test)
                if isinstance(assignment, ast.Assign)
                and isinstance(assignment.value, ast.Call)
                and isinstance(assignment.value.func, ast.Name)
                and assignment.value.func.id == "build_export_manifest"
                for target in assignment.targets
                if isinstance(target, ast.Name)
            }
            for assertion in (
                node for node in ast.walk(test)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "assertEqual"
                and len(node.args) >= 2
            ):
                left, right = assertion.args[:2]
                proposed = (
                    right if isinstance(left, ast.Name) and left.id in manifest_results
                    else left if isinstance(right, ast.Name) and right.id in manifest_results
                    else None
                )
                if isinstance(proposed, ast.List):
                    errors.append(
                        f"{test_name}: expected manifest is a list, but the "
                        "approved public contract requires a tuple of dicts."
                    )
    if request_prompt:
        for test_name, test in tests.items():
            for assertion in (
                node for node in ast.walk(test)
                if isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "assertEqual"
                and len(node.args) >= 2
            ):
                left, right = assertion.args[:2]
                for observed, expected in ((left, right), (right, left)):
                    if not (
                        isinstance(observed, ast.Call)
                        and isinstance(observed.func, ast.Name)
                        and observed.func.id == "str"
                        and len(observed.args) == 1
                        and isinstance(observed.args[0], ast.Attribute)
                        and observed.args[0].attr == "exception"
                        and isinstance(expected, ast.Constant)
                        and isinstance(expected.value, str)
                    ):
                        continue
                    if expected.value and expected.value not in request_prompt:
                        errors.append(
                            f"{test_name}: exact exception-message oracle is "
                            "not specified by the approved request; assert only "
                            "the exception type."
                        )
    return list(dict.fromkeys(errors))
