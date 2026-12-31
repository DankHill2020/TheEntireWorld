"""Repair collections in generated code."""
from __future__ import annotations

import ast
from pathlib import Path

from tech_connector.services.project_edit.repair.runtime_diagnosis import _runtime_assertion_causal_owner_targets
from tech_connector.services.project_edit.repair.symbols import apply_project_edit_generated_symbol_repair
from tech_connector.services.project_edit.repair.transactions import _preserve_callable_docstring


def _repair_cross_collection_removal_polarity(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    verification_targets: list[dict[str, str]],
) -> tuple[list[tuple[str, str, str]], str]:
    """Repair a proven remove-then-preserve cross-collection contradiction."""

    causal_targets = _runtime_assertion_causal_owner_targets(
        generated_files,
        errors,
        verification_targets,
    )
    for target in causal_targets:
        observed_attributes = {
            value
            for value in str(
                target.get("observed_attributes") or ""
            ).split(",")
            if value
        }
        if not observed_attributes:
            continue
        path = str(target.get("path") or "")
        symbol = str(target.get("symbol") or "")
        source = next(
            (
                candidate_source
                for candidate_path, _original, candidate_source
                in generated_files
                if Path(candidate_path).resolve() == Path(path).resolve()
            ),
            "",
        )
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        owner_name, separator, method_name = symbol.partition(".")
        if not separator:
            continue
        owner = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == owner_name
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
        if method is None:
            continue
        for observed_attribute in sorted(observed_attributes):
            already_mutates_observed = any(
                (
                    isinstance(node, (ast.Assign, ast.AnnAssign))
                    and any(
                        isinstance(assignment_target, ast.Attribute)
                        and isinstance(assignment_target.value, ast.Name)
                        and assignment_target.value.id == "self"
                        and assignment_target.attr == observed_attribute
                        for assignment_target in (
                            node.targets
                            if isinstance(node, ast.Assign)
                            else [node.target]
                        )
                    )
                )
                or (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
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
                    and isinstance(node.func.value, ast.Attribute)
                    and isinstance(node.func.value.value, ast.Name)
                    and node.func.value.value.id == "self"
                    and node.func.value.attr == observed_attribute
                )
                for node in ast.walk(method)
            )
            if already_mutates_observed:
                continue
            for statement in method.body:
                if not isinstance(statement, ast.For) or not isinstance(
                    statement.target,
                    ast.Name,
                ):
                    continue
                loop_name = statement.target.id
                mutation_branch: list[ast.stmt] | None = None
                if any(
                    isinstance(node, ast.Delete)
                    or (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Attribute)
                        and isinstance(node.func.value.value, ast.Name)
                        and node.func.value.value.id == "self"
                    )
                    for node in statement.body
                ):
                    mutation_branch = statement.body
                else:
                    successful_if = next(
                        (
                            child
                            for child in statement.body
                            if isinstance(child, ast.If)
                            and any(
                                isinstance(node, ast.Delete)
                                or (
                                    isinstance(node, ast.Call)
                                    and isinstance(node.func, ast.Attribute)
                                    and isinstance(
                                        node.func.value,
                                        ast.Attribute,
                                    )
                                    and isinstance(
                                        node.func.value.value,
                                        ast.Name,
                                    )
                                    and node.func.value.value.id == "self"
                                )
                                for node in ast.walk(child)
                            )
                        ),
                        None,
                    )
                    if successful_if is not None:
                        mutation_branch = successful_if.body
                if mutation_branch is None:
                    continue
                mutation_branch.append(
                    ast.If(
                        test=ast.Compare(
                            left=ast.Name(id=loop_name, ctx=ast.Load()),
                            ops=[ast.In()],
                            comparators=[
                                ast.Attribute(
                                    value=ast.Name(id="self", ctx=ast.Load()),
                                    attr=observed_attribute,
                                    ctx=ast.Load(),
                                )
                            ],
                        ),
                        body=[
                            ast.Expr(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Attribute(
                                            value=ast.Name(
                                                id="self",
                                                ctx=ast.Load(),
                                            ),
                                            attr=observed_attribute,
                                            ctx=ast.Load(),
                                        ),
                                        attr="remove",
                                        ctx=ast.Load(),
                                    ),
                                    args=[
                                        ast.Name(id=loop_name, ctx=ast.Load())
                                    ],
                                    keywords=[],
                                )
                            )
                        ],
                        orelse=[],
                    )
                )
                ast.fix_missing_locations(method)
                updated, splice_errors = (
                    apply_project_edit_generated_symbol_repair(
                        generated_files,
                        path=path,
                        symbol=symbol,
                        replacement_response=ast.unparse(method),
                        forbidden_names=[],
                    )
                )
                if not splice_errors and updated != generated_files:
                    return (
                        updated,
                        f"{Path(path).name}:{symbol} synchronized "
                        f"assertion-observed self.{observed_attribute} in the "
                        "proven successful mutation loop",
                    )
        for statement_index, statement in enumerate(method.body):
            if not isinstance(statement, ast.For) or not isinstance(
                statement.target,
                ast.Name,
            ):
                continue
            loop_name = statement.target.id
            source_attribute = ""
            iterator = statement.iter
            if (
                isinstance(iterator, ast.Call)
                and isinstance(iterator.func, ast.Name)
                and iterator.func.id in {"list", "tuple"}
                and iterator.args
            ):
                iterator = iterator.args[0]
            if (
                isinstance(iterator, ast.Call)
                and isinstance(iterator.func, ast.Attribute)
                and iterator.func.attr in {"keys", "items", "values"}
                and isinstance(iterator.func.value, ast.Attribute)
                and isinstance(iterator.func.value.value, ast.Name)
                and iterator.func.value.value.id == "self"
            ):
                source_attribute = iterator.func.value.attr
            if not source_attribute:
                continue
            successful_branch = next(
                (
                    node
                    for node in statement.body
                    if isinstance(node, ast.If)
                    and any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and any(
                            isinstance(argument, ast.Name)
                            and argument.id == loop_name
                            for argument in call.args
                        )
                        for call in ast.walk(node.test)
                    )
                ),
                None,
            )
            if successful_branch is None:
                continue
            deletes_source_item = any(
                isinstance(node, ast.Delete)
                and any(
                    isinstance(delete_target, ast.Subscript)
                    and isinstance(delete_target.value, ast.Attribute)
                    and isinstance(delete_target.value.value, ast.Name)
                    and delete_target.value.value.id == "self"
                    and delete_target.value.attr == source_attribute
                    for delete_target in node.targets
                )
                for node in ast.walk(successful_branch)
            )
            if not deletes_source_item:
                continue
            contradictory_index: int | None = None
            observed_attribute = ""
            for later_index in range(statement_index + 1, len(method.body)):
                later = method.body[later_index]
                if (
                    not isinstance(later, ast.Assign)
                    or len(later.targets) != 1
                    or not isinstance(later.targets[0], ast.Attribute)
                    or not isinstance(later.targets[0].value, ast.Name)
                    or later.targets[0].value.id != "self"
                    or later.targets[0].attr not in observed_attributes
                    or not isinstance(later.value, ast.ListComp)
                ):
                    continue
                has_remove_then_preserve_condition = any(
                    isinstance(condition, ast.Compare)
                    and len(condition.ops) == 1
                    and isinstance(condition.ops[0], ast.NotIn)
                    and len(condition.comparators) == 1
                    and isinstance(condition.comparators[0], ast.Attribute)
                    and isinstance(condition.comparators[0].value, ast.Name)
                    and condition.comparators[0].value.id == "self"
                    and condition.comparators[0].attr == source_attribute
                    for generator in later.value.generators
                    for condition in generator.ifs
                )
                if has_remove_then_preserve_condition:
                    contradictory_index = later_index
                    observed_attribute = later.targets[0].attr
                    break
            if contradictory_index is None:
                continue
            already_removes = any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"discard", "pop", "remove"}
                and isinstance(node.func.value, ast.Attribute)
                and isinstance(node.func.value.value, ast.Name)
                and node.func.value.value.id == "self"
                and node.func.value.attr == observed_attribute
                for node in ast.walk(successful_branch)
            )
            if not already_removes:
                successful_branch.body.append(
                    ast.If(
                        test=ast.Compare(
                            left=ast.Name(id=loop_name, ctx=ast.Load()),
                            ops=[ast.In()],
                            comparators=[
                                ast.Attribute(
                                    value=ast.Name(id="self", ctx=ast.Load()),
                                    attr=observed_attribute,
                                    ctx=ast.Load(),
                                )
                            ],
                        ),
                        body=[
                            ast.Expr(
                                value=ast.Call(
                                    func=ast.Attribute(
                                        value=ast.Attribute(
                                            value=ast.Name(
                                                id="self",
                                                ctx=ast.Load(),
                                            ),
                                            attr=observed_attribute,
                                            ctx=ast.Load(),
                                        ),
                                        attr="remove",
                                        ctx=ast.Load(),
                                    ),
                                    args=[
                                        ast.Name(id=loop_name, ctx=ast.Load())
                                    ],
                                    keywords=[],
                                )
                            )
                        ],
                        orelse=[],
                    )
                )
            del method.body[contradictory_index]
            ast.fix_missing_locations(method)
            replacement = ast.unparse(method)
            updated, splice_errors = apply_project_edit_generated_symbol_repair(
                generated_files,
                path=path,
                symbol=symbol,
                replacement_response=replacement,
                forbidden_names=[],
            )
            if not splice_errors and updated != generated_files:
                return (
                    updated,
                    f"{Path(path).name}:{symbol} moved removal from "
                    f"self.{observed_attribute} into the proven successful "
                    "predicate branch",
                )
    return generated_files, ""


def _repair_contract_proven_order_operations(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove exact order-destroying operations rejected by plan validation."""

    issues: list[tuple[str, str, str]] = []
    for error in errors:
        if (
            ": approved replacement-position contract deletes or pops mapping "
            "entries." in error
        ):
            location = error.split(
                ": approved replacement-position contract deletes or pops "
                "mapping entries.",
                1,
            )[0]
            path, owner = location.rsplit(":", 1)
            issues.append((path, owner, "deletion"))
        elif ": approved insertion-order property sorts its result " in error:
            location = error.split(
                ": approved insertion-order property sorts its result ",
                1,
            )[0]
            path, owner = location.rsplit(":", 1)
            issues.append((path, owner, "sorting"))

    updated = list(generated_files)
    notes: list[str] = []
    for issue_path, owner, issue_kind in issues:
        source = next(
            (
                candidate_source
                for path, _original, candidate_source in updated
                if Path(path).resolve() == Path(issue_path).resolve()
            ),
            "",
        )
        if not source:
            continue
        try:
            tree = ast.parse(source, filename=issue_path)
        except SyntaxError:
            continue
        owner_parts = owner.split(".")
        owner_node: ast.FunctionDef | ast.AsyncFunctionDef | None = None
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name != owner_parts[-1]:
                continue
            if len(owner_parts) > 1 and not any(
                isinstance(class_node, ast.ClassDef)
                and class_node.name == owner_parts[-2]
                and node in class_node.body
                for class_node in tree.body
            ):
                continue
            owner_node = node
            break
        if owner_node is None:
            continue

        changed = False
        if issue_kind == "deletion":
            class RemoveRejectedDeletion(ast.NodeTransformer):
                def visit_Delete(self, node: ast.Delete) -> ast.AST | None:
                    nonlocal changed
                    changed = True
                    return None

                def visit_Expr(self, node: ast.Expr) -> ast.AST | None:
                    nonlocal changed
                    if (
                        isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Attribute)
                        and node.value.func.attr == "pop"
                    ):
                        changed = True
                        return None
                    return self.generic_visit(node)

            RemoveRejectedDeletion().visit(owner_node)
        else:
            for return_node in ast.walk(owner_node):
                if not isinstance(return_node, ast.Return):
                    continue
                tuple_call = return_node.value
                if (
                    not isinstance(tuple_call, ast.Call)
                    or not isinstance(tuple_call.func, ast.Name)
                    or tuple_call.func.id != "tuple"
                    or len(tuple_call.args) != 1
                ):
                    continue
                sorted_call = tuple_call.args[0]
                if (
                    isinstance(sorted_call, ast.Call)
                    and isinstance(sorted_call.func, ast.Name)
                    and sorted_call.func.id == "sorted"
                    and len(sorted_call.args) == 1
                ):
                    tuple_call.args[0] = sorted_call.args[0]
                    changed = True
                    break
        if not changed:
            continue
        ast.fix_missing_locations(owner_node)
        replacement = _preserve_callable_docstring(
            source,
            owner,
            ast.unparse(owner_node),
        )
        repaired, splice_errors = apply_project_edit_generated_symbol_repair(
            updated,
            path=issue_path,
            symbol=owner,
            replacement_response=replacement,
            forbidden_names=[],
        )
        if splice_errors or repaired == updated:
            continue
        updated = repaired
        action = (
            "removed validator-proven replacement deletion"
            if issue_kind == "deletion"
            else "removed validator-proven insertion-order sort"
        )
        notes.append(f"{Path(issue_path).name}:{owner}: {action}.")
    return updated, notes


def _repair_verification_defensive_copy_proof(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Insert one exact source-mapping mutation required by a copy proof."""

    marker = (
        ": requested verification callable does not independently prove "
        "clause(s): defensive copying."
    )
    issue_locations = [
        error.split(marker, 1)[0]
        for error in errors
        if marker in error
    ]
    updated = list(generated_files)
    notes: list[str] = []
    for location in issue_locations:
        path, owner = location.rsplit(":", 1)
        source = next(
            (
                candidate_source
                for candidate_path, _original, candidate_source in updated
                if Path(candidate_path).resolve() == Path(path).resolve()
            ),
            "",
        )
        if not source:
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            continue
        verification = next(
            (
                node
                for node in tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == owner
            ),
            None,
        )
        if verification is None:
            continue
        mapping_assignments = {
            target.id: statement
            for statement in verification.body
            if isinstance(statement, ast.Assign)
            and isinstance(statement.value, ast.Dict)
            for target in statement.targets
            if isinstance(target, ast.Name)
        }
        inserted = False
        for statement_index, statement in enumerate(verification.body):
            if not isinstance(statement, ast.Assign):
                continue
            constructor = statement.value
            if (
                not isinstance(constructor, ast.Call)
                or not constructor.args
                or not isinstance(constructor.args[0], ast.Name)
            ):
                continue
            mapping_name = constructor.args[0].id
            mapping_statement = mapping_assignments.get(mapping_name)
            if mapping_statement is None:
                continue
            mapping_value = mapping_statement.value
            first_key = next(
                (
                    key
                    for key in mapping_value.keys
                    if isinstance(key, ast.Constant)
                ),
                None,
            )
            if first_key is None:
                continue
            already_mutated = any(
                getattr(child, "lineno", 0) > statement.lineno
                and (
                    (
                        isinstance(child, ast.Subscript)
                        and isinstance(child.ctx, (ast.Store, ast.Del))
                        and isinstance(child.value, ast.Name)
                        and child.value.id == mapping_name
                    )
                    or (
                        isinstance(child, ast.Call)
                        and isinstance(child.func, ast.Attribute)
                        and isinstance(child.func.value, ast.Name)
                        and child.func.value.id == mapping_name
                        and child.func.attr
                        in {"clear", "pop", "remove", "update"}
                    )
                )
                for child in ast.walk(verification)
            )
            if already_mutated:
                continue
            mutation = ast.Delete(
                targets=[
                    ast.Subscript(
                        value=ast.Name(id=mapping_name, ctx=ast.Load()),
                        slice=ast.Constant(value=first_key.value),
                        ctx=ast.Del(),
                    )
                ]
            )
            ast.copy_location(mutation, statement)
            verification.body.insert(statement_index + 1, mutation)
            inserted = True
            break
        if not inserted:
            continue
        ast.fix_missing_locations(verification)
        replacement = _preserve_callable_docstring(
            source,
            owner,
            ast.unparse(verification),
        )
        repaired, splice_errors = apply_project_edit_generated_symbol_repair(
            updated,
            path=path,
            symbol=owner,
            replacement_response=replacement,
            forbidden_names=[],
        )
        if splice_errors or repaired == updated:
            continue
        updated = repaired
        notes.append(
            f"{Path(path).name}:{owner}: mutated the exact named constructor "
            "mapping for the approved defensive-copy proof."
        )
    return updated, notes
