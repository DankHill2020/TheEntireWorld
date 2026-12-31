"""Check generated files against an approved plan before running them."""
from __future__ import annotations

import ast
import builtins
import copy
import hashlib
import importlib
import importlib.util
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping
from tech_connector.services.closure_capture_service import closure_capture_map


_UI_ATTRIBUTE_SUFFIXES = (
    "_bar",
    "_btn",
    "_button",
    "_checkbox",
    "_combo",
    "_dial",
    "_editor",
    "_group",
    "_input",
    "_label",
    "_list",
    "_radio",
    "_slider",
    "_spinbox",
    "_stack",
    "_table",
    "_tabs",
    "_tree",
    "_view",
    "_widget",
)
_MODULE_CALLABLES = {
    name.casefold()
    for name in dir(builtins)
    if callable(getattr(builtins, name, None))
}


def expression_path(node: ast.AST) -> str:
    """Return a dotted path for a simple name/attribute expression."""

    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = expression_path(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


from tech_connector.services.implementation_plan_quality_contract import (
    APPROVED_PLAN_SCHEMA,
    APPROVED_PLAN_VALIDATOR_VERSION,
)

from tech_connector.services.implementation_plan_quality_part_02 import (
    _call_names,
    _definition_nodes,
    _method_map,
)

from tech_connector.services.implementation_plan_quality_part_03 import (
    _boundary_trim_requirement_gaps,
    _discarded_pure_transform_gaps,
    _final_value_guard_gaps,
    _regex_requirement_gaps,
    _verification_proof_gaps,
)


from tech_connector.services.project_edit.validation.result_values import (
    find_serialization_errors as _explicit_serialization_contract_gaps,
    find_missing_row_fields as _explicit_tuple_dict_result_gaps,
)
from tech_connector.services.project_edit.validation.empty_inputs import (
    find_mishandled_empty_inputs as _explicit_boundary_contract_gaps,
)
from tech_connector.services.project_edit.validation.function_returns import (
    find_missing_returns_and_calls as _explicit_function_completion_gaps,
)
from tech_connector.services.project_edit.validation.asset_paths import (
    find_incompatible_path_methods as _path_union_attribute_gaps,
    find_virtual_path_errors as _virtual_asset_path_gaps,
)
from tech_connector.services.project_edit.validation.planned_modules import (
    _check_behavior_changes,
    _check_planned_calls_and_imports,
    _check_required_docstrings,
    _check_owner_usage,
    _check_class_implementations,
    _check_module_entrypoints,
    _check_verification_members,
)


def _requires_non_bool_integer(
    parameter_name: str, requirement_texts: Iterable[str]
) -> bool:
    """Match an integer constraint within the parameter's own clause.

    :param parameter_name: Constructor parameter under validation.
    :param requirement_texts: Individual approved requirement clauses.
    :return: Whether the parameter explicitly requires a non-bool integer.
    """

    pattern = re.compile(
        rf"\b{re.escape(parameter_name)}\b[^,.;]*\bnon[- ]bool\b[^,.;]*\binteger\b",
        flags=re.IGNORECASE,
    )
    return any(pattern.search(str(text)) for text in requirement_texts)


def validate_generated_files_against_implementation_plan(
    implementation_plan: Mapping[str, Any],
    generated_files: list[tuple[str, str, str]],
) -> list[str]:
    """Validate approved declaration and mechanic contracts against generated AST."""

    source_by_path = {
        str(Path(path).resolve()): source
        for path, _original, source in generated_files
    }
    original_by_path = {
        str(Path(path).resolve()): original
        for path, original, _source in generated_files
    }
    trees: dict[str, ast.Module] = {}
    errors: list[str] = []
    from tech_connector.services.constant_invariant_service import constant_invariant_status
    constant_requirements = {
        str(requirement.get('text') or requirement.get('requirement') or '')
        for chunk in implementation_plan.get('chunks') or []
        for requirement in chunk.get('requirements') or []
        if isinstance(requirement, Mapping)
    }
    for requirement in constant_requirements:
        if constant_invariant_status(requirement, generated_files) == 'changed':
            errors.append('Immutable module constant preservation failed: ' + requirement)
    for path, source in source_by_path.items():
        try:
            trees[path] = ast.parse(source, filename=path)
        except SyntaxError as exc:
            errors.append(f"{path}: approved-plan AST validation failed: {exc}")
    errors.extend(_explicit_serialization_contract_gaps(implementation_plan, trees))
    errors.extend(_explicit_tuple_dict_result_gaps(implementation_plan, trees))
    errors.extend(_explicit_boundary_contract_gaps(implementation_plan, trees))
    errors.extend(_explicit_function_completion_gaps(implementation_plan, trees))
    errors.extend(_path_union_attribute_gaps(implementation_plan, trees))
    errors.extend(_virtual_asset_path_gaps(implementation_plan, trees))

    _check_behavior_changes(implementation_plan, trees, original_by_path, errors)
    _check_planned_calls_and_imports(implementation_plan, trees, errors)
    _check_required_docstrings(implementation_plan, trees, errors)
    _check_owner_usage(implementation_plan, trees, source_by_path, errors)
    _check_class_implementations(trees, errors)
    _check_module_entrypoints(implementation_plan, trees, errors)
    _check_verification_members(implementation_plan, trees, errors)

    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        path = str(Path(str(chunk.get("path") or "")).resolve())
        owner = str(chunk.get("owner") or "")
        kind = str(chunk.get("kind") or "")
        contract = chunk.get("declaration_contract") or {}
        tree = trees.get(path)
        if tree is None:
            continue
        definitions = _definition_nodes(tree)
        if owner == "<module>":
            owner_node: ast.AST = tree
        else:
            owner_node = definitions.get(owner)  # type: ignore[assignment]
            if owner_node is None:
                errors.append(
                    f"{path}:{owner}: approved declaration is missing."
                )
                continue
        verification_clauses = [
            match.group(1).strip().rstrip(".")
            for validation_case in chunk.get("validation_cases") or []
            if isinstance(validation_case, Mapping)
            for check in validation_case.get("checks") or []
            for match in [
                re.search(
                    r"exact observable clause:\s*(.+)$",
                    str(check),
                    flags=re.IGNORECASE,
                )
            ]
            if match is not None
        ]
        if (
            verification_clauses
            and isinstance(owner_node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ):
            missing_proofs = _verification_proof_gaps(
                owner_node,
                verification_clauses,
            )
            if missing_proofs:
                errors.append(
                    f"{path}:{owner}: requested verification callable does not "
                    "independently prove clause(s): "
                    + ", ".join(missing_proofs)
                    + ". Repair only this callable with explicit setup, action, "
                    "assertion, and exception evidence for every listed clause."
                )
        if isinstance(owner_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for discarded_gap in _discarded_pure_transform_gaps(owner_node):
                errors.append(
                    f"{path}:{owner}: discarded pure transform introduces dead "
                    f"behavior: {discarded_gap}. Assign and consume the returned "
                    "value inside this callable."
                )
            for guard_gap in _final_value_guard_gaps(owner_node):
                errors.append(
                    f"{path}:{owner}: final-result validation order is unsafe: "
                    f"{guard_gap} Repair only this callable."
                )
            owned_requirement_text = " ".join(
                str(requirement.get("text") or "")
                for requirement in chunk.get("requirements") or []
                if isinstance(requirement, Mapping)
            )
            for regex_gap in _regex_requirement_gaps(
                owner_node,
                owned_requirement_text,
            ):
                errors.append(
                    f"{path}:{owner}: approved regex behavior is not implemented: "
                    f"{regex_gap}. Repair only this callable."
                )
            for trim_gap in _boundary_trim_requirement_gaps(
                owner_node,
                owned_requirement_text,
            ):
                errors.append(
                    f"{path}:{owner}: approved boundary normalization is not "
                    f"implemented: {trim_gap}. Repair only this callable."
                )
            merge_contract = owned_requirement_text.casefold()
            if (
                "mapping patch" in merge_contract
                and "non-mapping" in merge_contract
                and "deletes that key" in merge_contract
                and "fully detached" in merge_contract
                and len(owner_node.args.args) >= 2
            ):
                document_name = owner_node.args.args[0].arg
                patch_name = owner_node.args.args[1].arg
                source_text = ast.unparse(owner_node)
                initializes_mapping_for_scalar = bool(re.search(
                    rf"deepcopy\({re.escape(document_name)}\)\s+if\s+"
                    rf"isinstance\({re.escape(document_name)},\s*[^)]+\)\s+else\s+\{{\}}",
                    source_text,
                )) or bool(re.search(
                    rf"if\s+isinstance\({re.escape(document_name)},\s*[^)]+\):"
                    rf"[\s\S]*?=\s*deepcopy\({re.escape(document_name)}\)"
                    rf"[\s\S]*?else:[\s\S]*?=\s*\{{\}}",
                    source_text,
                ))
                if not initializes_mapping_for_scalar:
                    for conditional in (
                        node
                        for node in ast.walk(owner_node)
                        if isinstance(node, ast.If)
                    ):
                        tested_document_mapping = (
                            isinstance(conditional.test, ast.Call)
                            and isinstance(conditional.test.func, ast.Name)
                            and conditional.test.func.id == "isinstance"
                            and conditional.test.args
                            and isinstance(conditional.test.args[0], ast.Name)
                            and conditional.test.args[0].id == document_name
                        )
                        if not tested_document_mapping:
                            continue
                        true_assignments = {
                            target.id
                            for statement in conditional.body
                            if isinstance(statement, ast.Assign)
                            for target in statement.targets
                            if isinstance(target, ast.Name)
                            and isinstance(statement.value, ast.Call)
                            and isinstance(statement.value.func, ast.Name)
                            and statement.value.func.id == "deepcopy"
                        }
                        false_assignments = {
                            target.id
                            for statement in conditional.orelse
                            if isinstance(statement, ast.Assign)
                            for target in statement.targets
                            if isinstance(target, ast.Name)
                            and isinstance(statement.value, ast.Dict)
                            and not statement.value.keys
                        }
                        if true_assignments & false_assignments:
                            initializes_mapping_for_scalar = True
                            break
                mapping_result_reads = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "get"
                    and isinstance(call.func.value, ast.Name)
                    for call in ast.walk(owner_node)
                ) or any(
                    isinstance(node, ast.Subscript)
                    for node in ast.walk(owner_node)
                )
                if mapping_result_reads and not initializes_mapping_for_scalar:
                    errors.append(
                        f"{path}:{owner}: mapping patches over non-mapping documents "
                        "must start from a new empty mapping before any `.get` or key "
                        "access; deep-copy the document only when it is a mapping."
                    )
                unsafe_deletes = any(
                    isinstance(node, ast.Delete)
                    and any(isinstance(target, ast.Subscript) for target in node.targets)
                    for node in ast.walk(owner_node)
                )
                if unsafe_deletes:
                    errors.append(
                        f"{path}:{owner}: a None member must delete only an existing "
                        "key; use a missing-safe removal such as `pop(key, None)`."
                    )
                returns_patch_alias = any(
                    isinstance(node, ast.Return)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == patch_name
                    for node in ast.walk(owner_node)
                )
                if returns_patch_alias:
                    errors.append(
                        f"{path}:{owner}: non-mapping replacement returns the input "
                        "patch by reference; return a deep copy to satisfy the fully "
                        "detached result contract."
                    )
                patch_member_value_names = {
                    node.target.elts[1].id
                    for node in ast.walk(owner_node)
                    if isinstance(node, ast.For)
                    and isinstance(node.target, (ast.Tuple, ast.List))
                    and len(node.target.elts) >= 2
                    and isinstance(node.target.elts[1], ast.Name)
                    and isinstance(node.iter, ast.Call)
                    and isinstance(node.iter.func, ast.Attribute)
                    and node.iter.func.attr == "items"
                    and isinstance(node.iter.func.value, ast.Name)
                    and node.iter.func.value.id == patch_name
                }
                aliases_patch_member = any(
                    isinstance(node, (ast.Assign, ast.AnnAssign))
                    and isinstance(node.value, ast.Name)
                    and node.value.id in patch_member_value_names
                    and any(
                        isinstance(target, ast.Subscript)
                        for target in (
                            node.targets
                            if isinstance(node, ast.Assign)
                            else [node.target]
                        )
                    )
                    for node in ast.walk(owner_node)
                )
                if aliases_patch_member:
                    errors.append(
                        f"{path}:{owner}: mapping member replacement stores an "
                        "input patch value by reference; deep-copy direct member "
                        "values so nested mutable data is detached."
                    )
        if kind == "class" and isinstance(owner_node, ast.ClassDef):
            bases = {
                ast.unparse(base).rsplit(".", 1)[-1]
                for base in owner_node.bases
            }
            required_base = str(contract.get("base") or "")
            if required_base and required_base.rsplit(".", 1)[-1] not in bases:
                errors.append(
                    f"{path}:{owner}: approved base `{required_base}` is missing."
                )
            if required_base:
                required_base_name = required_base.rsplit(".", 1)[-1]
                module_bindings = {
                    node.name
                    for node in tree.body
                    if isinstance(
                        node,
                        (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                }
                module_bindings.update(
                    alias.asname or alias.name.split(".", 1)[0]
                    for node in tree.body
                    if isinstance(node, ast.Import)
                    for alias in node.names
                )
                module_bindings.update(
                    alias.asname or alias.name
                    for node in tree.body
                    if isinstance(node, ast.ImportFrom)
                    for alias in node.names
                )
                if (
                    required_base_name not in {
                        "BaseException", "Exception", "object",
                    }
                    and required_base_name not in module_bindings
                ):
                    errors.append(
                        f"{path}:{owner}: approved base `{required_base_name}` "
                        "is referenced but neither imported nor defined."
                    )
            if required_base:
                unapproved_bases = sorted(
                    base
                    for base in bases
                    if base != required_base.rsplit(".", 1)[-1]
                )
                if unapproved_bases:
                    errors.append(
                        f"{path}:{owner}: unapproved base classes are present: "
                        + ", ".join(unapproved_bases)
                        + f". The approved base is `{required_base}`."
                    )
                required_base_name = required_base.rsplit(".", 1)[-1]
                base_excerpt = next(
                    (
                        str(item.get("source_excerpt") or "")
                        for item in chunk.get("evidence") or []
                        if isinstance(item, Mapping)
                        and str(item.get("name") or "").rsplit(".", 1)[-1]
                        == required_base_name
                        and str(item.get("source_excerpt") or "").strip()
                    ),
                    "",
                )
                required_constructor_parameters: list[str] = []
                if base_excerpt:
                    try:
                        base_tree = ast.parse(base_excerpt)
                    except SyntaxError:
                        base_tree = None
                    base_class = next(
                        (
                            node
                            for node in (base_tree.body if base_tree else [])
                            if isinstance(node, ast.ClassDef)
                            and node.name == required_base_name
                        ),
                        None,
                    )
                    base_init = next(
                        (
                            node
                            for node in (base_class.body if base_class else [])
                            if isinstance(
                                node,
                                (ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and node.name == "__init__"
                        ),
                        None,
                    )
                    if base_init is not None:
                        positional = [
                            *base_init.args.posonlyargs,
                            *base_init.args.args,
                        ]
                        if positional and positional[0].arg in {"self", "cls"}:
                            positional = positional[1:]
                        required_count = max(
                            0,
                            len(positional) - len(base_init.args.defaults),
                        )
                        required_constructor_parameters = [
                            argument.arg
                            for argument in positional[:required_count]
                        ]
                if required_constructor_parameters:
                    class_init = _method_map(owner_node).get("__init__")
                    super_init_call = next(
                        (
                            call
                            for call in ast.walk(class_init)
                            if isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "__init__"
                            and isinstance(call.func.value, ast.Call)
                            and isinstance(call.func.value.func, ast.Name)
                            and call.func.value.func.id == "super"
                        ),
                        None,
                    ) if class_init is not None else None
                    supplied_keywords = {
                        str(keyword.arg)
                        for keyword in (super_init_call.keywords if super_init_call else [])
                        if keyword.arg
                    }
                    supplied_required = len(
                        super_init_call.args if super_init_call else []
                    ) + sum(
                        parameter in supplied_keywords
                        for parameter in required_constructor_parameters
                    )
                    if supplied_required < len(required_constructor_parameters):
                        errors.append(
                            f"{path}:{owner}.__init__: verified base "
                            f"`{required_base_name}` requires constructor values "
                            "for "
                            + ", ".join(required_constructor_parameters)
                            + "; the generated super().__init__ call does not "
                            "supply them."
                        )
            decorators = {
                ast.unparse(
                    decorator.func
                    if isinstance(decorator, ast.Call)
                    else decorator
                ).rsplit(".", 1)[-1]
                for decorator in owner_node.decorator_list
            }
            for decorator in contract.get("decorators") or []:
                if str(decorator).rsplit(".", 1)[-1] not in decorators:
                    errors.append(
                        f"{path}:{owner}: approved decorator `@{decorator}` is missing."
                    )
            methods = _method_map(owner_node)
            initializer = methods.get("__init__")
            if initializer is not None:
                owned_requirement_rows = [
                    str(requirement.get("text") or "")
                    for requirement in chunk.get("requirements") or []
                    if isinstance(requirement, Mapping)
                ]
                constructor_parameters = {
                    argument.arg
                    for argument in (
                        *initializer.args.posonlyargs,
                        *initializer.args.args,
                        *initializer.args.kwonlyargs,
                    )
                    if argument.arg not in {"self", "cls"}
                }
                initialized_instance_attributes = {
                    node.attr
                    for node in ast.walk(initializer)
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and isinstance(node.ctx, ast.Store)
                }
                initialized_class_attributes = {
                    target.id
                    for statement in owner_node.body
                    if isinstance(statement, (ast.Assign, ast.AnnAssign))
                    for target in (
                        statement.targets
                        if isinstance(statement, ast.Assign)
                        else [statement.target]
                    )
                    if isinstance(target, ast.Name)
                }
                directly_read_public_attributes = {
                    node.attr
                    for method_name, method in methods.items()
                    if not method_name.startswith("_")
                    for node in ast.walk(method)
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and isinstance(node.ctx, ast.Load)
                }
                missing_constructor_state = sorted(
                    constructor_parameters
                    & directly_read_public_attributes
                    - initialized_instance_attributes
                    - initialized_class_attributes
                )
                for attribute_name in missing_constructor_state:
                    errors.append(
                        f"{path}:{owner}.__init__: constructor argument "
                        f"`{attribute_name}` is read as `self.{attribute_name}` by "
                        "public behavior but is never initialized on the instance."
                    )
                initializer_source = ast.unparse(initializer)
                for parameter_name in sorted(constructor_parameters):
                    non_bool_integer_required = _requires_non_bool_integer(
                        parameter_name, owned_requirement_rows
                    )
                    exact_integer_check = bool(
                        re.search(
                            rf"\btype\s*\(\s*{re.escape(parameter_name)}\s*\)\s*"
                            r"(?:is(?:\s+not)?|==|!=)\s*int\b",
                            initializer_source,
                        )
                    )
                    explicit_bool_rejection = bool(
                        re.search(
                            rf"\bisinstance\s*\(\s*{re.escape(parameter_name)}\s*,\s*bool\s*\)",
                            initializer_source,
                        )
                    )
                    if (
                        non_bool_integer_required
                        and not exact_integer_check
                        and not explicit_bool_rejection
                    ):
                        errors.append(
                            f"{path}:{owner}.__init__: constructor argument "
                            f"`{parameter_name}` requires a non-bool integer, but "
                            "the validation allows bool through Python's int subclass."
                        )
            owned_requirement_rows = [
                str(requirement.get("text") or "")
                for requirement in chunk.get("requirements") or []
                if isinstance(requirement, Mapping)
            ]
            requirement_text_by_method: dict[str, list[str]] = {
                name: [] for name in methods if not name.startswith("_")
            }
            active_requirement_methods: set[str] = set()
            for requirement_text in owned_requirement_rows:
                explicitly_named_methods = {
                    name
                    for name in requirement_text_by_method
                    if re.search(
                        rf"\b{re.escape(name)}\s*\(",
                        requirement_text,
                    )
                }
                if explicitly_named_methods:
                    active_requirement_methods = explicitly_named_methods
                for name in active_requirement_methods:
                    requirement_text_by_method[name].append(requirement_text)
            for method_name, method in methods.items():
                if method_name.startswith("_"):
                    continue
                method_requirement_text = " ".join(
                    requirement_text_by_method.get(method_name) or []
                )
                if not method_requirement_text:
                    continue
                if not re.search(
                    r"raises?\s+[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)?\b"
                    r"[^.;]*without\s+(?:changing|mutating|modifying)\s+(?:the\s+)?state",
                    method_requirement_text,
                    flags=re.IGNORECASE,
                ):
                    continue

                def mutates_instance_state(statement: ast.stmt) -> bool:
                    """Return whether a statement directly mutates self-owned state."""

                    for node in ast.walk(statement):
                        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
                            targets = (
                                list(node.targets)
                                if isinstance(node, ast.Assign)
                                else list(node.targets)
                                if isinstance(node, ast.Delete)
                                else [node.target]
                            )
                            if any(
                                isinstance(child, ast.Attribute)
                                and isinstance(child.value, ast.Name)
                                and child.value.id == "self"
                                or isinstance(child, ast.Subscript)
                                and isinstance(child.value, ast.Attribute)
                                and isinstance(child.value.value, ast.Name)
                                and child.value.value.id == "self"
                                for target in targets
                                for child in ast.walk(target)
                            ):
                                return True
                    return False

                statement_blocks = [method.body]
                statement_blocks.extend(
                    node.body
                    for node in ast.walk(method)
                    if isinstance(node, (ast.With, ast.AsyncWith))
                )
                has_state_mutation = any(
                    mutates_instance_state(statement)
                    for statements in statement_blocks
                    for statement in statements
                )
                has_raising_guard = False
                unsafe_guard = False
                for statements in statement_blocks:
                    for index, statement in enumerate(statements):
                        if not (
                            isinstance(statement, ast.If)
                            and any(isinstance(node, ast.Raise) for node in ast.walk(statement))
                        ):
                            continue
                        has_raising_guard = True
                        if any(mutates_instance_state(item) for item in statements[:index]):
                            unsafe_guard = True
                            break
                    if unsafe_guard:
                        break
                unsafe_guard = unsafe_guard or (
                    has_state_mutation and not has_raising_guard
                )
                if unsafe_guard:
                    errors.append(
                        f"{path}:{owner}.{method_name}: approved rejection must "
                        "leave state unchanged, but instance state is mutated before "
                        "a valid raising guard. Validate the rejection before mutation."
                    )
                if re.search(
                    r"once\s+([A-Za-z_][A-Za-z0-9_]*)\s+is\s+reached,?\s+"
                    r"another\s+[^.;]*raises?",
                    method_requirement_text,
                    flags=re.IGNORECASE,
                ):
                    next_count_names = {
                        target.id
                        for assignment in ast.walk(method)
                        if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                        for target in (
                            assignment.targets
                            if isinstance(assignment, ast.Assign)
                            else [assignment.target]
                        )
                        if isinstance(target, ast.Name)
                        and isinstance(assignment.value, ast.BinOp)
                        and isinstance(assignment.value.op, ast.Add)
                        and isinstance(assignment.value.right, ast.Constant)
                        and assignment.value.right.value == 1
                    }
                    premature_guards = [
                        node
                        for node in ast.walk(method)
                        if isinstance(node, ast.Compare)
                        and len(node.ops) == 1
                        and isinstance(node.ops[0], ast.GtE)
                        and isinstance(node.left, ast.Name)
                        and node.left.id in next_count_names
                        and len(node.comparators) == 1
                        and isinstance(node.comparators[0], ast.Attribute)
                        and isinstance(node.comparators[0].value, ast.Name)
                        and node.comparators[0].value.id == "self"
                    ]
                    if premature_guards:
                        errors.append(
                            f"{path}:{owner}.{method_name}: limit guard is off by "
                            "one; the call that reaches the approved limit must "
                            "succeed and only the following call may raise."
                        )
            for method_name in contract.get("required_methods") or []:
                if str(method_name) not in methods:
                    errors.append(
                        f"{path}:{owner}: approved method `{method_name}` is missing."
                    )
            for property_name in contract.get("properties") or []:
                property_method = methods.get(str(property_name))
                property_decorators = {
                    ast.unparse(decorator).rsplit(".", 1)[-1]
                    for decorator in (
                        property_method.decorator_list
                        if property_method is not None
                        else []
                    )
                }
                if property_method is None:
                    continue
                if "property" not in property_decorators:
                    errors.append(
                        f"{path}:{owner}.{property_name}: approved property "
                        "must be implemented with `@property`."
                    )
            approved_fields = {
                str(field.get("name") or ""): str(field.get("type") or "")
                for field in contract.get("fields") or []
                if isinstance(field, Mapping) and str(field.get("name") or "")
            }
            actual_fields = {
                node.target.id: ast.unparse(node.annotation)
                for node in owner_node.body
                if isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Name)
            }
            for field_name, field_type in approved_fields.items():
                if field_name not in actual_fields:
                    errors.append(
                        f"{path}:{owner}: approved typed field `{field_name}: "
                        f"{field_type}` is missing."
                    )
            frozen_dataclass = any(
                isinstance(decorator, ast.Call)
                and ast.unparse(decorator.func).rsplit(".", 1)[-1] == "dataclass"
                and any(
                    keyword.arg == "frozen"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is True
                    for keyword in decorator.keywords
                )
                for decorator in owner_node.decorator_list
            )
            if bool(contract.get("immutable")) and not frozen_dataclass:
                errors.append(
                    f"{path}:{owner}: immutable dataclass must use "
                    "`@dataclass(frozen=True)`."
                )
            if frozen_dataclass and any(
                isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign))
                and any(
                    isinstance(child, ast.Attribute)
                    and isinstance(child.value, ast.Name)
                    and child.value.id == "self"
                    and isinstance(child.ctx, ast.Store)
                    for child in ast.walk(node)
                )
                for method in methods.values()
                for node in ast.walk(method)
            ):
                errors.append(
                    f"{path}:{owner}: frozen dataclass mutates `self` directly."
                )
            if (
                bool(contract.get("public_surface_locked"))
                and not Path(path).name.startswith("test_")
            ):
                approved_public_methods = {
                    str(method_name)
                    for method_name in contract.get("required_methods") or []
                    if str(method_name)
                    and not str(method_name).startswith("_")
                }
                approved_public_methods.update(
                    match.group(1)
                    for signature in contract.get("callable_signatures") or []
                    for match in [
                        re.match(
                            r"(?:async\s+)?def\s+"
                            r"([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                            str(signature).strip(),
                        )
                    ]
                    if match and not match.group(1).startswith("_")
                )
                approved_public_methods.add("__init__")
                undeclared_public_methods = sorted(
                    method_name
                    for method_name in methods
                    if not method_name.startswith("_")
                    and method_name not in approved_public_methods
                )
                if undeclared_public_methods:
                    errors.append(
                        f"{path}:{owner}: undeclared public callable(s) are "
                        "forbidden by the locked class contract: "
                        + ", ".join(undeclared_public_methods)
                        + ". Dependency callables must be invoked through their "
                        "declaring owner, not copied onto the consumer."
                    )
            reachable_methods = {"__init__"} if "__init__" in methods else set()
            pending_reachable = list(reachable_methods)
            while pending_reachable:
                method_name = pending_reachable.pop()
                method_node = methods.get(method_name)
                if method_node is None:
                    continue
                for call in ast.walk(method_node):
                    connected_handler = (
                        call.args[0].attr
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and call.func.attr == "connect"
                            and call.args
                            and isinstance(call.args[0], ast.Attribute)
                            and isinstance(call.args[0].value, ast.Name)
                            and call.args[0].value.id == "self"
                            and call.args[0].attr in methods
                        )
                        else ""
                    )
                    if (
                        connected_handler
                        and connected_handler not in reachable_methods
                    ):
                        reachable_methods.add(connected_handler)
                        pending_reachable.append(connected_handler)
                    if (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "self"
                        and call.func.attr in methods
                        and call.func.attr not in reachable_methods
                    ):
                        reachable_methods.add(call.func.attr)
                        pending_reachable.append(call.func.attr)
            is_ui_owner = bool(
                owner.endswith(
                    ("Dialog", "Window", "Widget", "Panel", "Dock")
                )
                or any(
                    token in str(contract.get("base") or "")
                    for token in ("Dialog", "Window", "Widget", "Qt")
                )
            )
            required_behavior_handlers = {
                str(task.get("name") or "")
                for task in chunk.get("method_tasks") or []
                if isinstance(task, Mapping)
                and str(task.get("name") or "") not in {"", "__init__"}
                and bool(task.get("requirement_ids"))
            } if is_ui_owner else set()
            for handler_name in sorted(
                required_behavior_handlers - reachable_methods
            ):
                errors.append(
                    f"{path}:{owner}.{handler_name}: requirement-owning UI "
                    "handler is unreachable; connect it from construction or "
                    "call it through a constructor-reachable method."
                )
            unresolved_private_calls = {
                call.func.attr
                for method in methods.values()
                for call in ast.walk(method)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "self"
                and call.func.attr.startswith("_")
                and call.func.attr not in methods
            }
            for method_name in sorted(unresolved_private_calls):
                errors.append(
                    f"{path}:{owner}: call to unresolved private method "
                    f"`self.{method_name}()`."
                )
            for task in chunk.get("method_tasks") or []:
                if not isinstance(task, Mapping):
                    continue
                method_name = str(task.get("name") or "")
                method_node = methods.get(method_name)
                task_contract = " ".join(
                    str(value)
                    for value in [
                        *task.get("implementation_mechanics", []),
                        *task.get("validation_cases", []),
                    ]
                )
                if (
                    method_node is not None
                    and re.search(
                        r"\b(?:visible|observable)\s+(?:error|failure)\s+path\b"
                        r"|\bsurface\s+(?:errors?|failures?)\b",
                        task_contract,
                        flags=re.IGNORECASE,
                    )
                    and not any(
                        isinstance(node, ast.Try)
                        and bool(node.handlers)
                        for node in ast.walk(method_node)
                    )
                ):
                    errors.append(
                        f"{path}:{owner}.{method_name}: approved visible error "
                        "path has no executable exception handler."
                    )
            reachable_nodes = [
                methods[name]
                for name in reachable_methods
                if name in methods
            ]
            attached_widget_attributes = {
                argument.attr
                for call in ast.walk(owner_node)
                if isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr in {
                    "addWidget",
                    "insertWidget",
                    "setCentralWidget",
                    "setWidget",
                }
                for argument in call.args[:1]
                if isinstance(argument, ast.Attribute)
                and isinstance(argument.value, ast.Name)
                and argument.value.id == "self"
            }
            owner_has_layout = any(
                isinstance(call, ast.Call)
                and (
                    (
                        isinstance(call.func, ast.Attribute)
                        and call.func.attr in {
                            "setLayout",
                            "setCentralWidget",
                            "setWidget",
                        }
                    )
                    or (
                        ast.unparse(call.func).rsplit(".", 1)[-1].startswith("Q")
                        and ast.unparse(call.func).rsplit(".", 1)[-1].endswith(
                            "Layout"
                        )
                        and bool(call.args)
                    )
                )
                for call in ast.walk(owner_node)
            )
            for attribute in contract.get("attributes") or []:
                if not isinstance(attribute, Mapping):
                    continue
                attribute_name = str(attribute.get("name") or "")
                expected_type = str(attribute.get("type") or "").rsplit(".", 1)[-1]
                if not attribute_name:
                    continue
                if expected_type.startswith("Q"):
                    for method_name, method_node in methods.items():
                        if method_name == "__init__":
                            continue
                        misplaced_construction = any(
                            isinstance(assignment, (ast.Assign, ast.AnnAssign))
                            and any(
                                isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == "self"
                                and target.attr == attribute_name
                                for target in (
                                    assignment.targets
                                    if isinstance(assignment, ast.Assign)
                                    else [assignment.target]
                                )
                            )
                            and isinstance(assignment.value, ast.Call)
                            for assignment in ast.walk(method_node)
                        )
                        if misplaced_construction:
                            errors.append(
                                f"{path}:{owner}.{method_name}: approved UI attribute "
                                f"`{attribute_name}` is reconstructed outside "
                                "`__init__`; consume the existing widget instead."
                            )
                constructed = False
                for method_node in reachable_nodes:
                    for assignment in ast.walk(method_node):
                        value: ast.AST | None = None
                        targets: list[ast.AST] = []
                        if isinstance(assignment, ast.Assign):
                            value = assignment.value
                            targets = list(assignment.targets)
                        elif isinstance(assignment, ast.AnnAssign):
                            value = assignment.value
                            targets = [assignment.target]
                        if value is None or not any(
                            isinstance(target, ast.Attribute)
                            and isinstance(target.value, ast.Name)
                            and target.value.id == "self"
                            and target.attr == attribute_name
                            for target in targets
                        ):
                            continue
                        if not expected_type:
                            constructed = True
                            break
                        if isinstance(value, ast.Call) and (
                            (
                                expected_type == "QWidget"
                                and ast.unparse(value.func).rsplit(
                                    ".", 1
                                )[-1].startswith("Q")
                            )
                            or (
                                ast.unparse(value.func).rsplit(".", 1)[-1]
                                == expected_type
                            )
                        ):
                            constructed = True
                            break
                    if constructed:
                        break
                if bool(attribute.get("construction_required")) and not constructed:
                    errors.append(
                        f"{path}:{owner}: approved attribute `{attribute_name}` "
                        + (
                            f"must be constructed as `{expected_type}` "
                            if expected_type
                            else "must be initialized "
                        )
                        + "from `__init__` or a constructor-reachable helper."
                    )
                meaningful_widget_members = {
                    "QCheckBox": {
                        "checkState", "clicked", "isChecked", "stateChanged",
                        "toggled",
                    },
                    "QComboBox": {
                        "activated", "currentData", "currentIndex",
                        "currentIndexChanged", "currentText",
                        "currentTextChanged",
                    },
                    "QLabel": {"clear", "setPixmap", "setText", "text"},
                    "QLineEdit": {
                        "clear", "editingFinished", "setText", "text",
                        "textChanged",
                    },
                    "QListWidget": {
                        "addItem", "addItems", "clear", "currentItem",
                        "itemSelectionChanged", "selectedItems",
                    },
                    "QProgressBar": {
                        "reset", "setMaximum", "setMinimum", "setRange",
                        "setValue", "value", "valueChanged",
                    },
                    "QPushButton": {"click", "clicked", "setEnabled"},
                    "QSpinBox": {
                        "setRange", "setValue", "value", "valueChanged",
                    },
                    "QTextEdit": {
                        "append", "clear", "setPlainText", "textChanged",
                        "toPlainText",
                    },
                }
                attribute_use_members = {
                    candidate.attr
                    for candidate in ast.walk(owner_node)
                    if isinstance(candidate, ast.Attribute)
                    and expression_path(candidate).startswith(
                        f"self.{attribute_name}."
                    )
                }
                meaningful_runtime_use = bool(
                    attribute_use_members
                    & meaningful_widget_members.get(expected_type, set())
                )
                if not expected_type.startswith("Q"):
                    meaningful_runtime_use = any(
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id == "self"
                        and node.attr == attribute_name
                        and isinstance(node.ctx, ast.Load)
                        for method in _method_map(owner_node).values()
                        if method.name != "__init__"
                        for node in ast.walk(method)
                    )
                if (
                    bool(attribute.get("runtime_use_required"))
                    and not meaningful_runtime_use
                ):
                    errors.append(
                        f"{path}:{owner}: approved attribute `{attribute_name}` "
                        "is constructed but has no meaningful runtime read, signal "
                        "wiring, or state update."
                    )
                if (
                    bool(attribute.get("construction_required"))
                    and expected_type.startswith("Q")
                    and expected_type not in {
                        "QAction",
                        "QButtonGroup",
                        "QLayout",
                        "QMenu",
                        "QShortcut",
                        "QTimer",
                    }
                    and (
                        attribute_name not in attached_widget_attributes
                        or not owner_has_layout
                    )
                ):
                    errors.append(
                        f"[owner:{owner}] [repair-scope:class] {path}:{owner}: "
                        f"approved UI control `{attribute_name}` is constructed "
                        "but not attached to a constructor-reachable layout or "
                        "container, so the user cannot interact with it."
                    )
                selection_semantics = bool(
                    expected_type == "QComboBox"
                    and re.search(
                        r"\b(?:select|selection|choice|choose|mode|category)\b",
                        attribute_name.replace("_", " "),
                        flags=re.IGNORECASE,
                    )
                )
                if selection_semantics and not any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {
                        "currentData",
                        "currentIndex",
                        "currentText",
                    }
                    and isinstance(call.func.value, ast.Attribute)
                    and isinstance(call.func.value.value, ast.Name)
                    and call.func.value.value.id == "self"
                    and call.func.value.attr == attribute_name
                    for call in ast.walk(owner_node)
                ):
                    errors.append(
                        f"[owner:{owner}] [repair-scope:class] {path}:{owner}: "
                        f"selection control `{attribute_name}` never reads its "
                        "current selection through currentText(), currentData(), "
                        "or currentIndex()."
                    )
            for signature in contract.get("callable_signatures") or []:
                match = re.match(
                    r"def\s+([A-Za-z_][A-Za-z0-9_]*)\((.*)\)",
                    str(signature),
                )
                if not match:
                    continue
                method = methods.get(match.group(1))
                if method is None:
                    if (
                        match.group(1) == "__init__"
                        and "dataclass" in decorators
                    ):
                        continue
                    if (
                        match.group(1) == "__init__"
                        and re.fullmatch(
                            r"def\s+__init__\(\s*self\s*\)",
                            str(signature).strip(),
                        )
                    ):
                        continue
                    errors.append(
                        f"{path}:{owner}: approved callable `{match.group(1)}` is missing."
                    )
                    continue
                try:
                    signature_tree = ast.parse(
                        str(signature).rstrip() + ":\n    pass",
                        filename="<approved-signature>",
                    )
                    signature_node = signature_tree.body[0]
                    if not isinstance(
                        signature_node,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    ):
                        raise SyntaxError("approved signature is not callable")
                    expected_parameters = [
                        argument.arg
                        for argument in [
                            *signature_node.args.posonlyargs,
                            *signature_node.args.args,
                            *signature_node.args.kwonlyargs,
                        ]
                    ]
                except SyntaxError:
                    expected_parameters = [
                        value.split(":", 1)[0].split("=", 1)[0].strip()
                        for value in match.group(2).split(",")
                        if value.strip()
                    ]
                actual_parameters = [
                    argument.arg
                    for argument in [
                        *method.args.posonlyargs,
                        *method.args.args,
                        *method.args.kwonlyargs,
                    ]
                ]
                requirement_text = " ".join(
                    str(requirement.get("text") or "")
                    for requirement in chunk.get("requirements") or []
                    if isinstance(requirement, Mapping)
                )
                parameter_names_are_explicit = bool(
                    re.search(
                        rf"(?<![A-Za-z0-9_.]){re.escape(method.name)}\s*"
                        r"\([^)]*\)",
                        requirement_text,
                    )
                )
                if method.name == "__len__":
                    expected_parameters = ["self"]
                    parameter_names_are_explicit = True
                parameter_contract_failed = (
                    expected_parameters
                    != actual_parameters[:len(expected_parameters)]
                    if parameter_names_are_explicit
                    else len(actual_parameters) < len(expected_parameters)
                )
                if parameter_contract_failed:
                    errors.append(
                        f"{path}:{owner}.{method.name}: "
                        + (
                            "explicitly requested parameters "
                            f"{expected_parameters} do not match "
                            f"{actual_parameters}."
                            if parameter_names_are_explicit
                            else "inferred interface requires at least "
                            f"{len(expected_parameters)} parameters but found "
                            f"{len(actual_parameters)}."
                        )
                    )
                expected_return_match = re.search(
                    r"\)\s*->\s*(.+)$", str(signature)
                )
                if expected_return_match:
                    actual_return = (
                        ast.unparse(method.returns)
                        if method.returns is not None
                        else ""
                    )
                    expected_return = expected_return_match.group(1)
                    if (
                        "tuple" in expected_return.casefold()
                        and "..." in expected_return
                        and (
                            "tuple" not in actual_return.casefold()
                            or "..." not in actual_return
                        )
                    ):
                        errors.append(
                            f"{path}:{owner}.{method.name}: approved variable-length "
                            f"tuple return `{expected_return}` does not match "
                            f"`{actual_return or '<missing>'}`."
                        )
            owner_call_names = {
                call_name.rsplit(".", 1)[-1]
                for call_name in _call_names(owner_node)
            }
            owner_callable_names = owner_call_names | {
                node.attr
                for node in ast.walk(owner_node)
                if isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Load)
            }
            journal_requirement_text = " ".join(
                str(requirement.get("text") or "")
                for requirement in chunk.get("requirements") or []
                if isinstance(requirement, Mapping)
            )
            if (
                "monotonically increasing" in journal_requirement_text.casefold()
                and "retain only the newest" in journal_requirement_text.casefold()
                and "without reusing sequence" in journal_requirement_text.casefold()
                and {"append", "since", "clear"}.issubset(methods)
            ):
                append_method = methods["append"]
                since_method = methods["since"]
                if "useful type hints" in journal_requirement_text.casefold():
                    append_return = (
                        ast.unparse(append_method.returns)
                        if append_method.returns is not None else ""
                    )
                    if append_return in {"", "object", "Any"}:
                        errors.append(
                            f"{path}:{owner}.append: requested useful type hints "
                            "must declare the integer sequence result as int."
                        )
                    sequence_argument = next(
                        (argument for argument in since_method.args.args
                         if argument.arg == "sequence"),
                        None,
                    )
                    sequence_hint = (
                        ast.unparse(sequence_argument.annotation)
                        if sequence_argument is not None
                        and sequence_argument.annotation is not None else ""
                    )
                    since_return = (
                        ast.unparse(since_method.returns)
                        if since_method.returns is not None else ""
                    )
                    if sequence_hint in {"", "object", "Any"} or since_return in {
                        "", "object", "Any"
                    }:
                        errors.append(
                            f"{path}:{owner}.since: requested useful type hints "
                            "must declare sequence: int and a tuple return type."
                        )
                persistent_sequence_attributes = {
                    node.attr
                    for node in ast.walk(append_method)
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and isinstance(node.ctx, ast.Store)
                    and any(
                        token in node.attr.casefold()
                        for token in ("sequence", "serial", "counter", "next")
                    )
                }
                def literal_tuple_width(node: ast.AST) -> int:
                    """Return the statically proven width of a tuple-like value."""

                    if isinstance(node, (ast.Tuple, ast.List)):
                        return len(node.elts)
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id in {"deepcopy", "copy"}
                        and len(node.args) == 1
                    ):
                        return literal_tuple_width(node.args[0])
                    return 0

                tuple_width_aliases = {
                    target.id: literal_tuple_width(node.value)
                    for node in ast.walk(append_method)
                    if isinstance(node, ast.Assign)
                    for target in node.targets
                    if isinstance(target, ast.Name)
                    and literal_tuple_width(node.value) > 0
                }

                def event_tuple_expression(node: ast.AST) -> bool:
                    if isinstance(node, (ast.Tuple, ast.List)):
                        proven_width = sum(
                            tuple_width_aliases.get(element.value.id, 0)
                            if isinstance(element, ast.Starred)
                            and isinstance(element.value, ast.Name)
                            else 1
                            for element in node.elts
                        )
                        return proven_width >= 3
                    return (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id in {"deepcopy", "copy"}
                        and len(node.args) == 1
                        and event_tuple_expression(node.args[0])
                    )

                event_tuple_aliases = {
                    target.id
                    for node in ast.walk(append_method)
                    if isinstance(node, ast.Assign)
                    and event_tuple_expression(node.value)
                    for target in node.targets
                    if isinstance(target, ast.Name)
                }
                stores_sequence_in_events = any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {"append", "appendleft", "insert"}
                    and any(
                        event_tuple_expression(argument)
                        or (
                            isinstance(argument, ast.Name)
                            and argument.id in event_tuple_aliases
                        )
                        for argument in call.args
                    )
                    for call in ast.walk(append_method)
                )
                returned_sequence_from_retention = any(
                    isinstance(node, ast.Return)
                    and any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Name)
                        and call.func.id == "len"
                        for call in ast.walk(node)
                    )
                    for node in ast.walk(append_method)
                )
                derives_sequence_from_retention = (
                    returned_sequence_from_retention
                    or any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "enumerate"
                    for call in ast.walk(since_method)
                    )
                )
                append_parents = {
                    child: parent
                    for parent in ast.walk(append_method)
                    for child in ast.iter_child_nodes(parent)
                }

                def unconditional_statement(node: ast.AST) -> bool:
                    """Exclude updates nested in retention or filter branches."""

                    parent = append_parents.get(node)
                    while parent is not None and parent is not append_method:
                        if isinstance(parent, (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try)):
                            return False
                        parent = append_parents.get(parent)
                    return parent is append_method

                def counter_attribute(node: ast.AST) -> bool:
                    return (
                        isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id == "self"
                        and node.attr in persistent_sequence_attributes
                    )

                def increment_expression(node: ast.AST) -> bool:
                    return (
                        isinstance(node, ast.BinOp)
                        and isinstance(node.op, ast.Add)
                        and counter_attribute(node.left)
                        and isinstance(node.right, ast.Constant)
                        and type(node.right.value) is int
                        and node.right.value == 1
                    )

                unconditional_aliases = {
                    target.id: node.lineno
                    for node in ast.walk(append_method)
                    if isinstance(node, ast.Assign)
                    and unconditional_statement(node)
                    and increment_expression(node.value)
                    for target in node.targets
                    if isinstance(target, ast.Name)
                }

                def unconditional_counter_increment(node: ast.AST) -> bool:
                    """Recognize direct and one-step local-alias counter updates."""

                    if not unconditional_statement(node):
                        return False
                    if isinstance(node, ast.AugAssign):
                        return (
                            counter_attribute(node.target)
                            and isinstance(node.op, ast.Add)
                            and isinstance(node.value, ast.Constant)
                            and type(node.value.value) is int
                            and node.value.value == 1
                        )
                    if not isinstance(node, ast.Assign) or not any(
                        counter_attribute(target) for target in node.targets
                    ):
                        return False
                    if increment_expression(node.value):
                        return True
                    return (
                        isinstance(node.value, ast.Name)
                        and unconditional_aliases.get(node.value.id, node.lineno) < node.lineno
                    )

                advances_every_append = any(
                    unconditional_counter_increment(node)
                    for node in ast.walk(append_method)
                )
                cursor_parameter_names = {
                    argument.arg
                    for argument in (
                        *since_method.args.posonlyargs,
                        *since_method.args.args,
                    )
                    if argument.arg not in {"self", "cls"}
                }
                slices_retention_by_cursor = any(
                    isinstance(node, ast.Subscript)
                    and isinstance(node.value, ast.Attribute)
                    and isinstance(node.value.value, ast.Name)
                    and node.value.value.id == "self"
                    and isinstance(node.slice, ast.Slice)
                    and any(
                        isinstance(value, ast.Name)
                        and value.id in cursor_parameter_names
                        for value in ast.walk(node.slice)
                    )
                    for node in ast.walk(since_method)
                )
                if (
                    not persistent_sequence_attributes
                    or not stores_sequence_in_events
                    or derives_sequence_from_retention
                ):
                    errors.append(
                        f"[owner:{owner}] [repair-scope:class] {path}:{owner}: "
                        "monotonic event identity is incorrectly coupled to the "
                        "bounded retention container. Keep a persistent sequence "
                        "counter, store each sequence with its event, and have append, "
                        "since, eviction, and clear share that representation."
                    )
                elif not advances_every_append:
                    errors.append(
                        f"{path}:{owner}.append: the persistent sequence counter "
                        "must advance by one on every append, outside retention "
                        "and topic-filter branches."
                    )
                elif slices_retention_by_cursor:
                    errors.append(
                        f"{path}:{owner}.since: cursor sequence is an event ID, "
                        "not a retained-list offset. Iterate retained events and "
                        "filter by stored ID > sequence instead of slicing the list."
                    )
                clear_method = methods["clear"]
                clears_sequence_counter = any(
                    isinstance(node, (ast.Assign, ast.AnnAssign))
                    and any(
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                        and target.attr in persistent_sequence_attributes
                        for target in (
                            node.targets
                            if isinstance(node, ast.Assign)
                            else [node.target]
                        )
                    )
                    for node in ast.walk(clear_method)
                )
                if clears_sequence_counter:
                    errors.append(
                        f"{path}:{owner}.clear: clear must preserve the monotonic "
                        "sequence counter so later event identifiers are never reused."
                    )
                returns_mutable_snapshot = any(
                    isinstance(node, ast.Return)
                    and isinstance(node.value, (ast.List, ast.ListComp))
                    for node in ast.walk(since_method)
                ) or any(
                    isinstance(node, ast.Return)
                    and isinstance(node.value, ast.Name)
                    and any(
                        isinstance(binding, ast.Assign)
                        and any(
                            isinstance(target, ast.Name)
                            and target.id == node.value.id
                            for target in binding.targets
                        )
                        and isinstance(binding.value, ast.List)
                        for binding in ast.walk(since_method)
                    )
                    for node in ast.walk(since_method)
                )
                if returns_mutable_snapshot:
                    errors.append(
                        f"{path}:{owner}.since: approved immutable snapshot must "
                        "return a tuple, not a list-backed result."
                    )
                if "deep cop" in journal_requirement_text.casefold():
                    def calls_deepcopy(method: ast.AST) -> bool:
                        return any(
                            isinstance(node, ast.Call)
                            and (
                                isinstance(node.func, ast.Name)
                                and node.func.id == "deepcopy"
                                or isinstance(node.func, ast.Attribute)
                                and node.func.attr == "deepcopy"
                            )
                            for node in ast.walk(method)
                        )

                    if not calls_deepcopy(append_method):
                        errors.append(
                            f"{path}:{owner}.append: approved deep-copy boundary "
                            "must copy the mutable payload before retention."
                        )
                    if not calls_deepcopy(since_method):
                        errors.append(
                            f"{path}:{owner}.since: approved deep-copy snapshot "
                            "must detach retained payloads before returning them."
                        )
            for interface in chunk.get(
                "required_dependency_interfaces",
            ) or []:
                if not isinstance(interface, Mapping):
                    continue
                interface_match = re.search(
                    r"\bdef\s+([a-z_][A-Za-z0-9_]*)\s*\(",
                    str(interface.get("signature") or ""),
                )
                if (
                    interface_match
                    and interface_match.group(1) not in owner_callable_names
                ):
                    errors.append(
                        f"{path}:{owner}: approved dependency callable "
                        f"`{interface_match.group(1)}` is not consumed by the "
                        "consumer implementation."
                    )
            if bool(contract.get("type_hints_required")):
                annotated_fields = {
                    node.target.id
                    for node in owner_node.body
                    if isinstance(node, ast.AnnAssign)
                    and isinstance(node.target, ast.Name)
                    and node.annotation is not None
                }
                if "dataclass" in decorators and not annotated_fields:
                    errors.append(
                        f"{path}:{owner}: typed dataclass has no annotated fields."
                    )
                for method_name in contract.get("required_methods") or []:
                    method = methods.get(str(method_name))
                    if method is None:
                        continue
                    public_args = [
                        argument
                        for argument in [
                            *method.args.posonlyargs,
                            *method.args.args,
                            *method.args.kwonlyargs,
                        ]
                        if argument.arg not in {"self", "cls"}
                    ]
                    if (
                        any(argument.annotation is None for argument in public_args)
                        or method.returns is None
                    ):
                        errors.append(
                            f"{path}:{owner}.{method_name}: typed public method "
                            "requires parameter and return annotations."
                        )

        mechanics = " ".join(
            str(step)
            for item in chunk.get("implementation_mechanics") or []
            if isinstance(item, Mapping)
            for step in item.get("steps") or []
        ).casefold()
        owner_source = ast.unparse(owner_node)
        owner_source_lower = owner_source.casefold()
        owned_requirement_text = " ".join(
            str(requirement.get("text") or "")
            for requirement in chunk.get("requirements") or []
            if isinstance(requirement, Mapping)
        )
        if isinstance(owner_node, ast.ClassDef):
            ordered_methods = _method_map(owner_node)
            if (
                "duplicate canonical names or aliases" in owned_requirement_text.casefold()
                and "permissionerror" in owned_requirement_text.casefold()
                and "sorted canonical names only" in owned_requirement_text.casefold()
            ):
                register_method = ordered_methods.get("register")
                resolve_method = ordered_methods.get("resolve")
                list_method = ordered_methods.get("list_commands")
                registry_issues: list[str] = []
                register_source = (
                    ast.unparse(register_method) if register_method is not None else ""
                )
                resolve_source = (
                    ast.unparse(resolve_method) if resolve_method is not None else ""
                )
                list_source = (
                    ast.unparse(list_method) if list_method is not None else ""
                )
                normalization_helpers = {
                    name
                    for name, method in ordered_methods.items()
                    if ".strip()" in ast.unparse(method)
                    and ".casefold()" in ast.unparse(method)
                }

                def uses_normalization_helper(node: ast.AST | None) -> bool:
                    if node is None:
                        return False
                    return any(
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id in {"self", "cls"}
                        and call.func.attr in normalization_helpers
                        for call in ast.walk(node)
                    )

                register_normalized = bool(
                    (
                        ".strip()" in register_source
                        and ".casefold()" in register_source
                    )
                    or uses_normalization_helper(register_method)
                )
                if not (
                    register_normalized
                    and "callable(" in register_source
                    and "ValueError" in register_source
                ):
                    registry_issues.append(
                        "register lacks complete normalized input validation"
                    )
                register_loaded_names = {
                    node.id
                    for node in ast.walk(register_method)
                    if isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Load)
                } if register_method is not None else set()
                if "capabilities" not in register_loaded_names:
                    registry_issues.append(
                        "register does not persist required capabilities"
                    )
                resolve_normalized = bool(
                    (
                        ".strip()" in resolve_source
                        and ".casefold()" in resolve_source
                    )
                    or uses_normalization_helper(resolve_method)
                )
                explicit_or_implicit_key_error = bool(
                    "KeyError" in resolve_source
                    or (
                        resolve_method is not None
                        and any(
                            isinstance(node, ast.Subscript)
                            and isinstance(node.ctx, ast.Load)
                            for node in ast.walk(resolve_method)
                        )
                    )
                )
                if not (
                    resolve_normalized
                    and explicit_or_implicit_key_error
                    and "PermissionError" in resolve_source
                    and "available_capabilities" in resolve_source
                ):
                    registry_issues.append(
                        "resolve lacks normalized alias, unknown-name, or capability handling"
                    )
                if "sorted(" not in list_source:
                    registry_issues.append(
                        "list_commands does not return sorted canonical names"
                    )
                if registry_issues:
                    errors.append(
                        f"[owner:{owner}] [repair-scope:class] {path}:{owner}: "
                        "approved command-registry invariant is incomplete: "
                        + "; ".join(registry_issues)
                    )
            if (
                "expire entries lazily" in owned_requirement_text.casefold()
                and "ttl_seconds" in owned_requirement_text
            ):
                get_method = ordered_methods.get("get")
                put_method = ordered_methods.get("put")
                len_method = ordered_methods.get("__len__")

                def stored_subscript_attributes(node: ast.AST | None) -> set[str]:
                    if node is None:
                        return set()
                    return {
                        target.value.attr
                        for child in ast.walk(node)
                        for target in (
                            child.targets
                            if isinstance(child, ast.Assign)
                            else [child.target]
                            if isinstance(child, (ast.AnnAssign, ast.AugAssign))
                            else []
                        )
                        if isinstance(target, ast.Subscript)
                        and isinstance(target.value, ast.Attribute)
                        and isinstance(target.value.value, ast.Name)
                        and target.value.value.id == "self"
                    }

                def removes_owned_entry(node: ast.AST | None) -> bool:
                    if node is None:
                        return False
                    return any(
                        (
                            isinstance(child, ast.Delete)
                            and any(
                                isinstance(target, ast.Subscript)
                                and isinstance(target.value, ast.Attribute)
                                and isinstance(target.value.value, ast.Name)
                                and target.value.value.id == "self"
                                for target in child.targets
                            )
                        )
                        or (
                            isinstance(child, ast.Call)
                            and isinstance(child.func, ast.Attribute)
                            and child.func.attr in {"pop", "popitem", "clear"}
                            and isinstance(child.func.value, ast.Attribute)
                            and isinstance(child.func.value.value, ast.Name)
                            and child.func.value.value.id == "self"
                        )
                        for child in ast.walk(node)
                    )

                get_stores = stored_subscript_attributes(get_method)
                put_stores = stored_subscript_attributes(put_method)
                ttl_expression_attributes = {
                    child.attr
                    for expression in (
                        node
                        for node in (
                            ast.walk(get_method) if get_method is not None else []
                        )
                        if isinstance(node, (ast.BinOp, ast.Compare))
                    )
                    for child in ast.walk(expression)
                    if isinstance(child, ast.Attribute)
                    and isinstance(child.value, ast.Name)
                    and child.value.id == "self"
                }
                get_calls = _call_names(get_method) if get_method is not None else set()
                refreshes_recency = bool(
                    get_stores
                    or any(
                        name.endswith(("move_to_end", "touch", "refresh_recency"))
                        for name in get_calls
                    )
                )
                if get_method is not None and not refreshes_recency:
                    errors.append(
                        f"{path}:{owner}.get: approved successful-get recency "
                        "refresh is missing."
                    )
                if (
                    get_method is not None
                    and get_stores
                    and get_stores & put_stores & ttl_expression_attributes
                ):
                    errors.append(
                        f"{path}:{owner}.get: recency refresh overwrites the "
                        "insertion timestamp used for TTL expiry."
                    )
                delegates_expiry_cleanup = any(
                    name.endswith(("._expire", ".expire", "_expire"))
                    for name in get_calls
                )
                if (
                    get_method is not None
                    and not removes_owned_entry(get_method)
                    and not delegates_expiry_cleanup
                ):
                    errors.append(
                        f"{path}:{owner}.get: approved lazy expiry removal is "
                        "missing."
                    )
                if (
                    get_method is not None
                    and "self.clock" not in ast.unparse(get_method)
                ):
                    errors.append(
                        f"{path}:{owner}.get: approved injected clock is not used."
                    )
                if len_method is not None:
                    len_source = ast.unparse(len_method)
                    len_calls = _call_names(len_method)
                    cleans_expired_length = bool(
                        removes_owned_entry(len_method)
                        or "self.clock" in len_source
                        or any(name.startswith("self._") for name in len_calls)
                    )
                    if not cleans_expired_length:
                        errors.append(
                            f"{path}:{owner}.__len__: approved live-entry expiry "
                            "cleanup is missing."
                        )
            for property_name in (
                chunk.get("declaration_contract", {}).get("properties") or []
            ):
                property_method = ordered_methods.get(str(property_name))
                property_requirement = next(
                    (
                        str(requirement.get("text") or "")
                        for requirement in chunk.get("requirements") or []
                        if isinstance(requirement, Mapping)
                        and re.search(
                            rf"\b{re.escape(str(property_name))}\b",
                            str(requirement.get("text") or ""),
                        )
                    ),
                    "",
                )
                if (
                    property_method is not None
                    and re.search(
                        r"\binsertion\s+order\b",
                        property_requirement,
                        flags=re.IGNORECASE,
                    )
                    and any(
                        isinstance(call.func, ast.Name)
                        and call.func.id == "sorted"
                        for call in ast.walk(property_method)
                        if isinstance(call, ast.Call)
                    )
                ):
                    errors.append(
                        f"{path}:{owner}.{property_name}: approved insertion-order "
                        "property sorts its result instead of preserving the "
                        "owner's insertion sequence."
                    )
            if re.search(
                r"\binsertion\s+order\b",
                owned_requirement_text,
                flags=re.IGNORECASE,
            ):
                for property_name in (
                    chunk.get("declaration_contract", {}).get("properties") or []
                ):
                    property_method = ordered_methods.get(str(property_name))
                    if property_method is not None and any(
                        isinstance(call.func, ast.Name)
                        and call.func.id == "sorted"
                        for call in ast.walk(property_method)
                        if isinstance(call, ast.Call)
                    ):
                        error = (
                            f"{path}:{owner}.{property_name}: approved "
                            "insertion-order property sorts its result instead "
                            "of preserving the owner's insertion sequence."
                        )
                        if error not in errors:
                            errors.append(error)
            for requirement in chunk.get("requirements") or []:
                if not isinstance(requirement, Mapping):
                    continue
                requirement_text = str(requirement.get("text") or "")
                replacement_match = re.search(
                    r"(?<![.\w])([a-z_][A-Za-z0-9_]*)\s*\([^)]*\)"
                    r"[^.!?\n]{0,180}\bpreserv(?:e|es|ed|ing)\b"
                    r"[^.!?\n]{0,100}\boriginal\s+insertion\s+position\b",
                    requirement_text,
                    flags=re.IGNORECASE,
                )
                replacement_method = (
                    ordered_methods.get(replacement_match.group(1))
                    if replacement_match
                    else None
                )
                if replacement_method is not None and any(
                    isinstance(node, ast.Delete)
                    or (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr in {"pop", "popitem"}
                    )
                    for node in ast.walk(replacement_method)
                ):
                    errors.append(
                        f"{path}:{owner}.{replacement_match.group(1)}: approved "
                        "replacement-position contract deletes or pops mapping "
                        "entries. Replace an existing key in place and preserve "
                        "all unrelated entries."
                    )
                if replacement_method is not None:
                    method_parameters = [
                        argument.arg
                        for argument in (
                            *replacement_method.args.posonlyargs,
                            *replacement_method.args.args,
                        )
                        if argument.arg not in {"self", "cls"}
                    ]
                    requested_key = (
                        method_parameters[0] if method_parameters else ""
                    )
                    wrong_assignment_keys = {
                        ast.unparse(target.slice)
                        for assignment in ast.walk(replacement_method)
                        if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                        for target in (
                            assignment.targets
                            if isinstance(assignment, ast.Assign)
                            else [assignment.target]
                        )
                        if isinstance(target, ast.Subscript)
                        and isinstance(target.ctx, ast.Store)
                        and ast.unparse(target.slice) != requested_key
                    }
                    if wrong_assignment_keys:
                        errors.append(
                            f"{path}:{owner}.{replacement_match.group(1)}: "
                            "approved replacement-position contract assigns "
                            "through a different key expression ("
                            + ", ".join(sorted(wrong_assignment_keys))
                            + f") instead of the requested `{requested_key}` key."
                        )
        forbids_sleeping = bool(re.search(
            r"\bwithout\s+sleep(?:ing)?\b|\bdo\s+not\s+sleep\b"
            r"|\bnever\s+sleep\b|\bmutable\s+fake\s+clock\b",
            owned_requirement_text,
            flags=re.IGNORECASE,
        ))
        if forbids_sleeping:
            sleeping_calls = [
                ast.unparse(call.func)
                for call in ast.walk(owner_node)
                if isinstance(call, ast.Call)
                and (
                    isinstance(call.func, ast.Name)
                    and call.func.id == "sleep"
                    or isinstance(call.func, ast.Attribute)
                    and call.func.attr == "sleep"
                )
            ]
            if sleeping_calls:
                errors.append(
                    f"{path}:{owner}: approved deterministic timing contract "
                    "forbids sleeping; advance the injected or fake clock instead."
                )
        if (
            "monotonic-clock deadline" in mechanics
            or "time.monotonic()" in mechanics
            or "injected monotonic" in mechanics
        ):
            file_source_lower = source_by_path.get(path, "").casefold()
            if "monotonic" not in file_source_lower:
                errors.append(
                    f"{path}:{owner}: approved monotonic TTL deadline is not implemented."
                )
            if isinstance(owner_node, ast.ClassDef):
                methods = _method_map(owner_node)
                initializer = methods.get("__init__")
                injected_clock_attrs: set[str] = set()
                if initializer is not None:
                    callable_parameters = {
                        argument.arg
                        for argument in (
                            *initializer.args.posonlyargs,
                            *initializer.args.args,
                            *initializer.args.kwonlyargs,
                        )
                        if argument.arg not in {"self", "cls"}
                    }
                    for assignment in ast.walk(initializer):
                        if not isinstance(assignment, ast.Assign):
                            continue
                        if not isinstance(assignment.value, ast.Name):
                            continue
                        if assignment.value.id not in callable_parameters:
                            continue
                        for target in assignment.targets:
                            if (
                                isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == "self"
                                and any(
                                    token in target.attr.casefold()
                                    for token in ("clock", "time_source", "monotonic")
                                )
                            ):
                                injected_clock_attrs.add(target.attr)
                injected_clock_required = (
                    "injected monotonic" in mechanics
                    or "stored injected" in mechanics
                )
                if injected_clock_required and re.search(
                    r"\btime\.(?:monotonic|time)\s*\(",
                    owner_source,
                ):
                    errors.append(
                        f"{path}:{owner}: injected clock is bypassed by a direct "
                        "host-clock call."
                    )
                helper_methods = {
                    name: method
                    for name, method in methods.items()
                    if name.startswith("_") and name != "__init__"
                }
                for method_name in ("put", "get", "keys"):
                    method = methods.get(method_name)
                    if method is None:
                        continue
                    method_text = ast.unparse(method).casefold()
                    called_helpers = [
                        helper_methods[call_name.rsplit(".", 1)[-1]]
                        for call_name in _call_names(method)
                        if call_name.rsplit(".", 1)[-1] in helper_methods
                    ]
                    helper_text = " ".join(
                        ast.unparse(helper).casefold()
                        for helper in called_helpers
                    )
                    combined_method_text = f"{method_text} {helper_text}"
                    expiry_markers = (
                        marker in combined_method_text
                        for marker in ("monotonic", "expire", "purge", "deadline")
                    )
                    if not any(expiry_markers):
                        errors.append(
                            f"{path}:{owner}.{method_name}: approved TTL expiry "
                            "path is missing."
                        )
                    if injected_clock_required and injected_clock_attrs and not any(
                        f"self.{attribute}" in combined_method_text
                        for attribute in injected_clock_attrs
                    ):
                        errors.append(
                            f"{path}:{owner}.{method_name}: expiry logic does not use "
                            "the stored injected clock."
                        )
                    call_names = _call_names(method)
                    if (
                        method_name == "put"
                        and "insertion order" in mechanics
                        and any(
                            call_name.rsplit(".", 1)[-1] in methods
                            and any(
                                marker in call_name.casefold()
                                for marker in ("remove", "delete", "discard")
                            )
                            for call_name in call_names
                        )
                        and any(
                            call_name.endswith(".append")
                            for call_name in call_names
                        )
                    ):
                        errors.append(
                            f"{path}:{owner}.{method_name}: updating an existing "
                            "key removes and appends it, which changes insertion "
                            "order. Replace the stored value and expiration in place "
                            "for existing keys, and append to the ordering collection "
                            "only when the key is new."
                        )
                    removes_expired = (
                        ".pop(" in combined_method_text
                        or "del " in combined_method_text
                        or any(
                            any(
                                marker in call_name.casefold()
                                for marker in (
                                    "cleanup",
                                    "purge",
                                    "evict",
                                    "expire",
                                    "remove",
                                )
                            )
                            for call_name in call_names
                            if call_name.rsplit(".", 1)[-1] in methods
                        )
                    )
                    if method_name in {"get", "keys"} and not removes_expired:
                        if method_name == "get":
                            errors.append(
                                f"{path}:{owner}.{method_name}: an expired requested "
                                "key is not lazily removed. Remove that key through an "
                                "already-declared removal method, or delete it directly "
                                "from every synchronized backing collection, then return "
                                "the missing-value result; do not call an undeclared "
                                "cleanup helper."
                            )
                        else:
                            errors.append(
                                f"{path}:{owner}.{method_name}: expired keys are filtered "
                                "but not lazily removed. Iterate over a stable snapshot, "
                                "remove every expired key from all synchronized backing "
                                "collections through declared behavior, and yield only "
                                "live keys in their original order."
                            )
                    if method_name == "keys":
                        for loop in [
                            node
                            for node in ast.walk(method)
                            if isinstance(node, (ast.For, ast.AsyncFor))
                            and isinstance(node.iter, ast.Attribute)
                            and isinstance(node.iter.value, ast.Name)
                            and node.iter.value.id == "self"
                        ]:
                            iterated_attribute = loop.iter.attr
                            mutates_iterated_attribute = any(
                                isinstance(node, ast.Call)
                                and isinstance(node.func, ast.Attribute)
                                and node.func.attr in {"remove", "pop", "clear"}
                                and isinstance(node.func.value, ast.Attribute)
                                and isinstance(node.func.value.value, ast.Name)
                                and node.func.value.value.id == "self"
                                and node.func.value.attr == iterated_attribute
                                for node in ast.walk(loop)
                            )
                            if mutates_iterated_attribute:
                                errors.append(
                                    f"{path}:{owner}.{method_name}: mutates the "
                                    f"insertion-order collection self."
                                    f"{iterated_attribute} while iterating it; iterate "
                                    "over a stable snapshot before removing expired "
                                    "entries."
                                )
        if "synchronization primitive" in mechanics and isinstance(
            owner_node, ast.ClassDef
        ):
            methods = _method_map(owner_node)
            if not any(
                isinstance(node, (ast.With, ast.AsyncWith))
                for method in methods.values()
                for node in ast.walk(method)
            ):
                errors.append(
                    f"{path}:{owner}: approved synchronization boundary is missing."
                )
            locking_methods = {
                name
                for name, method in methods.items()
                if any(
                    isinstance(node, (ast.With, ast.AsyncWith))
                    for node in ast.walk(method)
                )
            }
            owner_calls = {
                method_name: {
                    call_name.split(".", 1)[1]
                    for call_name in _call_names(method)
                    if call_name.startswith("self.")
                    and "." not in call_name[len("self."):]
                }
                for method_name, method in methods.items()
            }
            uses_reentrant_lock = "rlock" in owner_source_lower
            for method_name in locking_methods:
                nested_lock_calls = (
                    owner_calls.get(method_name, set()) & locking_methods
                )
                if nested_lock_calls and not uses_reentrant_lock:
                    errors.append(
                        f"{path}:{owner}.{method_name}: calls lock-owning method(s) "
                        f"{sorted(nested_lock_calls)} while holding a non-reentrant lock."
                    )
        if "1000 millisecond interval" in mechanics:
            if "1000" not in owner_source or not any(
                name.endswith((".start", ".setInterval"))
                for name in _call_names(owner_node)
            ):
                errors.append(
                    f"{path}:{owner}: approved 1000ms timer is not configured."
                )
        if "dependency clear operation first" in mechanics and isinstance(
            owner_node, ast.ClassDef
        ):
            ordered_calls = [
                name
                for method in _method_map(owner_node).values()
                for name in _call_names(method)
            ]
            clear_index = next(
                (index for index, name in enumerate(ordered_calls) if name.endswith(".clear")),
                -1,
            )
            refresh_index = next(
                (
                    index
                    for index, name in enumerate(ordered_calls)
                    if name == "self.refresh"
                ),
                -1,
            )
            if clear_index < 0 or refresh_index <= clear_index:
                errors.append(
                    f"{path}:{owner}: approved clear-then-refresh call order is missing."
                )
        if "qapplication entry point" in mechanics:
            has_guard = any(
                isinstance(node, ast.If)
                and "__name__" in ast.unparse(node.test)
                and "__main__" in ast.unparse(node.test)
                for node in tree.body
            )
            if not has_guard or ".show" not in ast.unparse(tree):
                errors.append(
                    f"{path}:<module>: approved QApplication entry point is missing."
                )
        if (
            str(chunk.get("kind") or "") == "module"
            and "mutable fake injected clock/time source" in mechanics
        ):
            module_source = source_by_path.get(path, "")
            has_sleep = bool(
                re.search(r"\b(?:time\.)?sleep\s*\(", module_source)
            )
            has_host_clock = bool(
                re.search(r"\btime\.(?:monotonic|time)\s*\(", module_source)
            )
            if has_sleep or has_host_clock:
                entry_symbol = "<module>"
                try:
                    module_tree = ast.parse(module_source, filename=path)
                except SyntaxError:
                    module_tree = None
                if module_tree is not None:
                    for statement in module_tree.body:
                        if not isinstance(statement, ast.If):
                            continue
                        if "__main__" not in ast.unparse(statement.test):
                            continue
                        called_names = [
                            node.func.id
                            for node in ast.walk(statement)
                            if isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Name)
                        ]
                        if len(called_names) == 1:
                            entry_symbol = called_names[0]
                            break
            if has_sleep:
                errors.append(
                    f"{path}:{entry_symbol}: runnable example sleeps to demonstrate a "
                    "time-dependent state change. Repair the owned entry callable by "
                    "advancing its mutable local fake-time state synchronously; do not "
                    "sleep."
                )
            if has_host_clock:
                errors.append(
                    f"{path}:{entry_symbol}: runnable example reads a direct host clock "
                    "instead of its injected fake time source. Repair the owned entry "
                    "callable by storing time in a built-in mutable local container and "
                    "injecting a nested callable that reads only that container; advance "
                    "the container directly, do not introduce a local class, and do not "
                    "import or read a host clock."
                )
    return list(dict.fromkeys(errors))
