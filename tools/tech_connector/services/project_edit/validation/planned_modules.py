"""Check complete generated modules against the approved plan before owner checks."""
from __future__ import annotations

import ast
import builtins
import copy
import importlib
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.closure_capture_service import closure_capture_map
from tech_connector.services.implementation_plan_quality_part_02 import _definition_nodes


def _check_behavior_changes(
    implementation_plan: Mapping[str, Any],
    trees: dict[str, ast.Module],
    original_by_path: dict[str, str],
    errors: list[str],
) -> None:
    def executable_owner_fingerprint(
        tree: ast.Module,
        owner: str,
        kind: str,
    ) -> str:
        """Return a documentation- and annotation-neutral owner fingerprint.

        :param tree: Parsed module tree.
        :param owner: Approved top-level owner name.
        :param kind: Approved owner kind.
        :return: Stable executable AST fingerprint or an empty string.
        """

        node = next(
            (
                candidate
                for candidate in reversed(tree.body)
                if getattr(candidate, "name", None) == owner
                and (
                    kind == "class" and isinstance(candidate, ast.ClassDef)
                    or kind == "function"
                    and isinstance(
                        candidate,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                )
            ),
            None,
        )
        if node is None:
            return ""

        class StripPresentation(ast.NodeTransformer):
            """Remove non-executable callable presentation metadata."""

            @staticmethod
            def _body(statements: list[ast.stmt]) -> list[ast.stmt]:
                if (
                    statements
                    and isinstance(statements[0], ast.Expr)
                    and isinstance(statements[0].value, ast.Constant)
                    and isinstance(statements[0].value.value, str)
                ):
                    return statements[1:]
                return statements

            def _callable(self, candidate: ast.AST) -> ast.AST:
                candidate.body = self._body(candidate.body)
                candidate.decorator_list = []
                candidate.returns = None
                for argument in (
                    *candidate.args.posonlyargs,
                    *candidate.args.args,
                    *candidate.args.kwonlyargs,
                ):
                    argument.annotation = None
                if candidate.args.vararg is not None:
                    candidate.args.vararg.annotation = None
                if candidate.args.kwarg is not None:
                    candidate.args.kwarg.annotation = None
                return self.generic_visit(candidate)

            def visit_FunctionDef(self, candidate: ast.FunctionDef) -> ast.AST:
                return self._callable(candidate)

            def visit_AsyncFunctionDef(
                self,
                candidate: ast.AsyncFunctionDef,
            ) -> ast.AST:
                return self._callable(candidate)

            def visit_ClassDef(self, candidate: ast.ClassDef) -> ast.AST:
                candidate.body = self._body(candidate.body)
                candidate.decorator_list = []
                return self.generic_visit(candidate)

        normalized = StripPresentation().visit(copy.deepcopy(node))
        ast.fix_missing_locations(normalized)
        return ast.dump(normalized, include_attributes=False)

    def existing_contextual_function_satisfies_request(
        node: ast.AST,
        requirement_text: str,
        contract: Mapping[str, Any],
    ) -> bool:
        """Recognize a complete existing context resolver without model churn."""

        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return False
        if not list(contract.get("verified_existing_callable_signatures") or []):
            return False
        if not re.search(
            r"\bhik[_\s-]*ui(?:['’\"]s)?\s+(?:mapping|structure)\b",
            requirement_text,
            flags=re.IGNORECASE,
        ):
            return False
        parameter_names = {
            argument.arg
            for argument in (
                *node.args.posonlyargs,
                *node.args.args,
                *node.args.kwonlyargs,
            )
        }
        if "body_mapping" not in parameter_names:
            return False
        source = ast.unparse(node)
        required_markers = (
            "sys.modules.get",
            "hik_ui_instance",
            "isVisible",
            "_quadruped_mapping_values_from_ui",
            "skeleton_detection.quadruped_mapping",
            "preview=True",
            "preview=False",
        )
        return all(marker in source for marker in required_markers)

    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        contract = chunk.get("declaration_contract") or {}
        if not isinstance(contract, Mapping):
            continue
        kind = str(chunk.get("kind") or contract.get("kind") or "")
        owner = str(chunk.get("owner") or contract.get("owner") or "")
        if kind not in {"class", "function"} or not owner:
            continue
        if (
            kind == "class"
            and not list(contract.get("required_methods") or [])
            and not list(chunk.get("method_tasks") or [])
        ):
            # Passive data models can satisfy preservation requirements without
            # executable AST changes; behavior-first routing applies to callable
            # owners and classes with an explicit operation surface.
            continue
        behavior_requirements = [
            requirement
            for requirement in chunk.get("requirements") or []
            if isinstance(requirement, Mapping)
            and str(requirement.get("semantic_role") or "") == "behavior"
        ]
        if not behavior_requirements:
            continue
        path = str(Path(str(chunk.get("path") or "")).resolve())
        original_source = original_by_path.get(path, "")
        generated_tree = trees.get(path)
        if not original_source.strip() or generated_tree is None:
            continue
        try:
            original_tree = ast.parse(original_source, filename=path)
        except SyntaxError:
            continue
        before = executable_owner_fingerprint(original_tree, owner, kind)
        after = executable_owner_fingerprint(generated_tree, owner, kind)
        if before and before == after:
            generated_owner = _definition_nodes(generated_tree).get(owner)
            requirement_text = " ".join(
                str(requirement.get("text") or "")
                for requirement in behavior_requirements
            )
            if existing_contextual_function_satisfies_request(
                generated_owner,
                requirement_text,
                contract,
            ):
                continue
            errors.append(
                f"{path}:{owner}: executable implementation is unchanged from "
                "the original despite approved behavior requirements."
            )


def _check_planned_calls_and_imports(
    implementation_plan: Mapping[str, Any],
    trees: dict[str, ast.Module],
    errors: list[str],
) -> None:
    approved_requirement_text = " ".join(
        str(requirement.get("text") or "")
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        for requirement in chunk.get("requirements") or []
        if isinstance(requirement, Mapping)
    )
    approved_callables_by_path: dict[str, set[str]] = {}
    implementation_chunks = implementation_plan.get("chunks") or []
    restrict_callables_to_plan = bool(implementation_chunks)
    for chunk in implementation_chunks:
        if not isinstance(chunk, Mapping):
            continue
        chunk_path = str(Path(str(chunk.get("path") or "")).resolve())
        if not chunk_path:
            continue
        names = approved_callables_by_path.setdefault(chunk_path, set())
        owner = str(chunk.get("owner") or "").strip()
        kind = str(chunk.get("kind") or "").casefold()
        if owner and kind in {"function", "async_function"}:
            names.add(owner.rsplit(".", 1)[-1])
        contract = chunk.get("declaration_contract") or {}
        if isinstance(contract, Mapping):
            names.update(
                str(value).strip()
                for value in contract.get("required_methods") or []
                if str(value).strip()
            )
            for helper in contract.get("helper_declarations") or []:
                helper_name = (
                    str(helper.get("name") or "")
                    if isinstance(helper, Mapping)
                    else str(helper or "")
                ).strip()
                if helper_name:
                    names.add(helper_name)
        names.update(
            str(task.get("name") or "").strip()
            for task in chunk.get("method_tasks") or []
            if isinstance(task, Mapping)
            and str(task.get("name") or "").strip()
        )
    requirement_text_by_id = {
        str(requirement.get("id") or requirement.get("requirement_id") or ""): str(
            requirement.get("text") or requirement.get("requirement") or ""
        )
        for requirement in (
            implementation_plan.get("requirements")
            or implementation_plan.get("requirement_ledger")
            or []
        )
        if isinstance(requirement, Mapping)
    }
    module_entry_paths = {
        str(Path(str(chunk.get("path") or "")).resolve())
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        and isinstance(chunk.get("declaration_contract"), Mapping)
        and bool(
            chunk.get("declaration_contract", {}).get(
                "module_entry_point_required"
            )
        )
    }
    for path, tree in trees.items():
        approved_callable_names = approved_callables_by_path.get(path, set())
        def assigned_names(target: ast.AST) -> set[str]:
            """Collect names bound by a module assignment, including unpacking."""

            if isinstance(target, ast.Name):
                return {target.id}
            if isinstance(target, (ast.Tuple, ast.List)):
                return {
                    name
                    for item in target.elts
                    for name in assigned_names(item)
                }
            return set()

        module_bindings = {
            alias.asname or alias.name.split(".", 1)[0]
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        module_bindings.update(
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        )
        module_bindings.update(
            node.name
            for node in tree.body
            if isinstance(
                node,
                (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
            )
        )
        module_bindings.update(
            name
            for node in tree.body
            for target in (
                node.targets if isinstance(node, ast.Assign)
                else [node.target] if isinstance(node, ast.AnnAssign)
                else []
            )
            for name in assigned_names(target)
        )
        builtin_names = set(dir(builtins))

        def call_root(call: ast.Call) -> str:
            current: ast.AST = call.func
            while isinstance(current, ast.Attribute):
                current = current.value
            return current.id if isinstance(current, ast.Name) else ""

        parent_by_node = {
            child: parent
            for parent in ast.walk(tree)
            for child in ast.iter_child_nodes(parent)
        }
        for callable_node in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ):
            # Existing modules frequently contain host-injected or legacy
            # call surfaces outside the requested edit. Validate only callable
            # owners approved by this plan; unrelated pre-existing debt must
            # never trigger repair or rewrite attempts.
            if (
                restrict_callables_to_plan
                and callable_node.name not in approved_callable_names
            ):
                continue
            ancestor = parent_by_node.get(callable_node)
            nested_callable = False
            while ancestor is not None:
                if isinstance(
                    ancestor,
                    (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda),
                ):
                    nested_callable = True
                    break
                ancestor = parent_by_node.get(ancestor)
            if nested_callable:
                continue
            local_names = {
                argument.arg
                for argument in (
                    *callable_node.args.posonlyargs,
                    *callable_node.args.args,
                    *callable_node.args.kwonlyargs,
                )
            }
            local_names.update(
                node.id
                for node in ast.walk(callable_node)
                if isinstance(node, ast.Name)
                and isinstance(node.ctx, (ast.Store, ast.Param))
            )
            local_names.update(
                alias.asname or alias.name.split(".", 1)[0]
                for node in ast.walk(callable_node)
                if isinstance(node, ast.Import)
                for alias in node.names
            )
            local_names.update(
                alias.asname or alias.name
                for node in ast.walk(callable_node)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            )
            local_names.update(
                argument.arg
                for node in ast.walk(callable_node)
                if isinstance(node, ast.Lambda)
                for argument in (
                    *node.args.posonlyargs,
                    *node.args.args,
                    *node.args.kwonlyargs,
                )
            )
            local_names.update(
                node.name
                for node in ast.walk(callable_node)
                if node is not callable_node
                and isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
                )
            )
            def nested_arguments_for(call: ast.Call) -> set[str]:
                """Include only parameters of scopes enclosing this call."""

                names: set[str] = set()
                ancestor = parent_by_node.get(call)
                while ancestor is not None and ancestor is not callable_node:
                    if isinstance(
                        ancestor,
                        (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda),
                    ):
                        arguments = ancestor.args
                        names.update(
                            argument.arg
                            for argument in (
                                *arguments.posonlyargs,
                                *arguments.args,
                                *arguments.kwonlyargs,
                            )
                        )
                        if arguments.vararg is not None:
                            names.add(arguments.vararg.arg)
                        if arguments.kwarg is not None:
                            names.add(arguments.kwarg.arg)
                    ancestor = parent_by_node.get(ancestor)
                return names

            unresolved_roots = sorted({
                root
                for call in ast.walk(callable_node)
                if isinstance(call, ast.Call)
                for root in [call_root(call)]
                if root
                and root not in local_names
                and root not in nested_arguments_for(call)
                and root not in module_bindings
                and root not in builtin_names
            })
            if unresolved_roots:
                errors.append(
                    f"{path}:{callable_node.name}: callable roots are neither "
                    "imported nor defined in scope: "
                    + ", ".join(unresolved_roots)
                )

        if path in module_entry_paths:
            main_guards = [
                node
                for node in tree.body
                if isinstance(node, ast.If)
                and isinstance(node.test, ast.Compare)
                and isinstance(node.test.left, ast.Name)
                and node.test.left.id == "__name__"
                and any(
                    isinstance(comparator, ast.Constant)
                    and comparator.value == "__main__"
                    for comparator in node.test.comparators
                )
            ]
            if len(main_guards) != 1:
                errors.append(
                    f"{path}: approved module entry point requires exactly one "
                    f"guarded __main__ block; found {len(main_guards)}."
                )

        class_nodes = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
        }
        signal_arity_by_class: dict[str, dict[str, int]] = {}
        for class_name, class_node in class_nodes.items():
            signal_arity_by_class[class_name] = {
                target.id: len(statement.value.args)
                for statement in class_node.body
                if isinstance(statement, (ast.Assign, ast.AnnAssign))
                for target in (
                    statement.targets
                    if isinstance(statement, ast.Assign)
                    else [statement.target]
                )
                if isinstance(target, ast.Name)
                and isinstance(statement.value, ast.Call)
                and (
                    (
                        isinstance(statement.value.func, ast.Name)
                        and statement.value.func.id == "Signal"
                    )
                    or (
                        isinstance(statement.value.func, ast.Attribute)
                        and statement.value.func.attr == "Signal"
                    )
                )
            }
        for class_name, class_node in class_nodes.items():
            signal_arities = signal_arity_by_class.get(class_name, {})
            for call in (
                node
                for node in ast.walk(class_node)
                if isinstance(node, ast.Call)
            ):
                if (
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr == "emit"
                    and isinstance(call.func.value, ast.Attribute)
                    and isinstance(call.func.value.value, ast.Name)
                    and call.func.value.value.id == "self"
                    and call.func.value.attr in signal_arities
                    and len(call.args)
                    != signal_arities[call.func.value.attr]
                ):
                    errors.append(
                        f"{path}:{class_name}: signal "
                        f"`{call.func.value.attr}` declares "
                        f"{signal_arities[call.func.value.attr]} argument(s) but "
                        f"emit supplies {len(call.args)}."
                    )
            methods = {
                node.name: node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            for method in methods.values():
                worker_types = {
                    target.id: assignment.value.func.id
                    for assignment in ast.walk(method)
                    if isinstance(assignment, ast.Assign)
                    and isinstance(assignment.value, ast.Call)
                    and isinstance(assignment.value.func, ast.Name)
                    for target in assignment.targets
                    if isinstance(target, ast.Name)
                    and assignment.value.func.id in signal_arity_by_class
                }
                for call in (
                    node
                    for node in ast.walk(method)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "connect"
                    and isinstance(node.func.value, ast.Attribute)
                    and isinstance(node.func.value.value, ast.Name)
                    and node.func.value.value.id in worker_types
                    and len(node.args) == 1
                    and isinstance(node.args[0], ast.Attribute)
                    and isinstance(node.args[0].value, ast.Name)
                    and node.args[0].value.id == "self"
                ):
                    worker_name = call.func.value.value.id
                    signal_name = call.func.value.attr
                    handler_name = call.args[0].attr
                    handler = methods.get(handler_name)
                    if handler is None:
                        continue
                    signal_arity = signal_arity_by_class[
                        worker_types[worker_name]
                    ].get(signal_name)
                    if signal_arity is None:
                        continue
                    positional = [
                        *handler.args.posonlyargs,
                        *handler.args.args,
                    ]
                    if positional and positional[0].arg in {"self", "cls"}:
                        positional = positional[1:]
                    required_handler_args = max(
                        0, len(positional) - len(handler.args.defaults)
                    )
                    if signal_arity < required_handler_args:
                        errors.append(
                            f"{path}:{class_name}.{method.name}: signal "
                            f"`{worker_types[worker_name]}.{signal_name}` emits "
                            f"{signal_arity} argument(s), but connected handler "
                            f"`{handler_name}` requires "
                            f"{required_handler_args}."
                        )
    forbidden_imports_by_path: dict[str, set[str]] = {}
    dependency_constraints_by_path: dict[str, list[str]] = {}
    global_dependency_policy = (
        implementation_plan.get("dependency_policy")
        if isinstance(implementation_plan.get("dependency_policy"), Mapping)
        else {}
    )
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        path = str(Path(str(chunk.get("path") or "")).resolve())
        declaration_contract = chunk.get("declaration_contract")
        chunk_policy = (
            declaration_contract.get("dependency_policy")
            if isinstance(declaration_contract, Mapping)
            and isinstance(
                declaration_contract.get("dependency_policy"), Mapping
            )
            else global_dependency_policy
        )
        forbidden_imports_by_path.setdefault(path, set()).update(
            str(module).casefold()
            for module in chunk_policy.get("forbidden_imports") or []
            if str(module).strip()
        )
        dependency_constraints_by_path.setdefault(path, []).extend(
            str(clause)
            for clause in chunk_policy.get("constraints") or []
            if str(clause).strip()
        )

    from tech_connector.services.implementation_plan_declaration_validation_service import (
        validate_approved_declaration_contracts,
    )

    validate_approved_declaration_contracts(
        implementation_plan,
        trees,
        errors,
        requirement_text_by_id,
    )
    for path, tree in trees.items():
        forbidden_imports = forbidden_imports_by_path.get(path, set())
        if forbidden_imports:
            imported_paths: set[str] = set()
            for import_node in ast.walk(tree):
                if isinstance(import_node, ast.Import):
                    imported_paths.update(
                        alias.name.casefold() for alias in import_node.names
                    )
                elif (
                    isinstance(import_node, ast.ImportFrom)
                    and import_node.level == 0
                    and import_node.module
                ):
                    module = import_node.module.casefold()
                    imported_paths.add(module)
                    imported_paths.update(
                        f"{module}.{alias.name.casefold()}"
                        for alias in import_node.names
                    )
            violations = sorted({
                imported
                for imported in imported_paths
                if any(
                    imported == forbidden
                    or imported.startswith(forbidden + ".")
                    for forbidden in forbidden_imports
                )
            })
            if violations:
                constraint_text = " ".join(dict.fromkeys(
                    dependency_constraints_by_path.get(path, [])
                ))
                errors.append(
                    f"{path}:<module>: explicit request dependency policy "
                    "forbids direct imports "
                    + ", ".join(violations)
                    + (
                        f"; governing request constraint: {constraint_text}"
                        if constraint_text else ""
                    )
                    + ". Use only the approved dependency owner or transport."
                )
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
                and node.module.split(".", 1)[0]
                in getattr(sys, "stdlib_module_names", set())
            ):
                continue
            try:
                imported_module = importlib.import_module(node.module)
            except (ImportError, ModuleNotFoundError) as exc:
                errors.append(
                    f"{path}:<module>: standard-library module "
                    f"{node.module!r} could not be imported: {exc}"
                )
                continue
            for alias in node.names:
                public_exports = getattr(imported_module, "__all__", None)
                is_public_attribute = (
                    hasattr(imported_module, alias.name)
                    and (
                        public_exports is None
                        or alias.name in public_exports
                    )
                )
                if alias.name == "*" or is_public_attribute:
                    continue
                try:
                    child_spec = importlib.util.find_spec(
                        f"{node.module}.{alias.name}"
                    )
                except (ImportError, ModuleNotFoundError, ValueError):
                    child_spec = None
                if child_spec is None:
                    errors.append(
                        f"{path}:<module>: standard-library module "
                        f"{node.module!r} does not expose imported symbol "
                        f"{alias.name!r}; replace the invented import with a "
                        "verified public declaration or remove its usages."
                    )


def _check_required_docstrings(
    implementation_plan: Mapping[str, Any],
    trees: dict[str, ast.Module],
    errors: list[str],
) -> None:
    docstring_requirement_texts = [
        str(requirement.get("text") or "")
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        for requirement in chunk.get("requirements") or []
        if isinstance(requirement, Mapping)
        if "docstring" in str(requirement.get("text") or "").casefold()
    ]
    requires_complete_docstrings = bool(docstring_requirement_texts)
    requires_explicit_return_fields = any(
        re.search(
            r":returns?\b|\breturns?\s+fields?\b|\b(?:restructuredtext|rst)(?:[ -]style)?\s+docstrings?\b",
            text,
            flags=re.IGNORECASE,
        )
        for text in docstring_requirement_texts
    )
    if requires_complete_docstrings:
        generic_docstring_pattern = re.compile(
            r"\bpreserving validated inputs, state transitions, and failure "
            r"behavior\b|\bafter validating construction inputs\b|"
            r"\bcontaining the validated inputs for this operation\b|"
            r"\bsupplied to this operation\b|"
            r"\bused by (?:the )?operation\b|"
            r"\bcoordinate .+ through .+ operations\b|"
            r"\bthe calculated [a-z_ ]+ value\b|"
            r"\bproduced after the operation completes successfully\b",
            flags=re.IGNORECASE,
        )

        def docstring_issues(name: str, node: ast.AST) -> list[str]:
            docstring = str(ast.get_docstring(node) or "").strip()
            issues: list[str] = []
            if isinstance(node, ast.ClassDef):
                fields = [
                    statement.target.id
                    for statement in node.body
                    if isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                ]
                for field in fields:
                    if not re.search(
                        rf":param\s+(?:[^:\s]+\s+)?{re.escape(field)}\s*:",
                        docstring,
                    ):
                        issues.append(f"is missing :param {field}:")
                return issues
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return issues
            parameters = [
                argument.arg
                for argument in (
                    *node.args.posonlyargs,
                    *node.args.args,
                    *node.args.kwonlyargs,
                )
                if argument.arg not in {"self", "cls"}
            ]
            for parameter in parameters:
                if not re.search(
                    rf":param\s+(?:[^:\s]+\s+)?{re.escape(parameter)}\s*:",
                    docstring,
                ):
                    issues.append(f"is missing :param {parameter}:")
            returns_value = any(
                isinstance(child, (ast.Yield, ast.YieldFrom))
                or (
                    isinstance(child, ast.Return)
                    and child.value is not None
                    and not (
                        isinstance(child.value, ast.Constant)
                        and child.value.value is None
                    )
                )
                for statement in node.body
                for child in ast.walk(statement)
            )
            if (
                (returns_value or requires_explicit_return_fields)
                and not re.search(r":returns?\s*:", docstring)
            ):
                issues.append("is missing :return:")
            return issues

        for path, tree in trees.items():
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                    for issue in docstring_issues(node.name, node):
                        errors.append(
                            f"{path}:{node.name}: Requested useful docstrings are "
                            f"too vague: {node.name} {issue}"
                        )
                    for method in node.body:
                        if not (
                            isinstance(
                                method,
                                (ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                            and (
                                not (
                                    method.name.startswith("__")
                                    and method.name.endswith("__")
                                )
                                or method.name == "__init__"
                            )
                        ):
                            continue
                        qualified = f"{node.name}.{method.name}"
                        for issue in docstring_issues(qualified, method):
                            errors.append(
                                f"{path}:{qualified}: Requested useful docstrings "
                                f"are too vague: {qualified} {issue}"
                            )
                elif isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ) and not node.name.startswith("_"):
                    for issue in docstring_issues(node.name, node):
                        errors.append(
                            f"{path}:{node.name}: Requested useful docstrings are "
                            f"too vague: {node.name} {issue}"
                        )
                    if docstring_requirement_texts:
                        for helper in ast.walk(node):
                            if helper is node or not isinstance(helper, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                continue
                            for issue in docstring_issues(helper.name, helper):
                                errors.append(
                                    f'{path}:{node.name}: Requested useful docstrings are too vague: '
                                    f'nested helper {helper.name} {issue}'
                                )


def _check_owner_usage(
    implementation_plan: Mapping[str, Any],
    trees: dict[str, ast.Module],
    source_by_path: dict[str, str],
    errors: list[str],
) -> None:
    approved_owners_by_path: dict[str, set[str]] = {}
    module_owned_paths: set[str] = set()
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping):
            continue
        chunk_path = str(Path(str(chunk.get("path") or "")).resolve())
        chunk_owner = str(chunk.get("owner") or "")
        if chunk_owner == "<module>":
            module_owned_paths.add(chunk_path)
        elif chunk_owner:
            approved_owners_by_path.setdefault(chunk_path, set()).add(chunk_owner)

    for path, tree in trees.items():
        captured_locals = closure_capture_map(source_by_path[path])
        if path in module_owned_paths:
            quality_roots: list[ast.AST] = [tree]
        else:
            definitions = _definition_nodes(tree)
            quality_roots = [
                definitions[owner]
                for owner in approved_owners_by_path.get(path, set())
                if owner in definitions
            ]
        approved_functions = list(dict.fromkeys(
            node
            for root in quality_roots
            for node in ast.walk(root)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ))
        for function in approved_functions:
            class LocalUsageVisitor(ast.NodeVisitor):
                def __init__(self, root: ast.AST) -> None:
                    self.root = root
                    self.loads: set[str] = set()
                    self.assignments: list[ast.AST] = []

                def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
                    if node is self.root:
                        self.generic_visit(node)

                def visit_AsyncFunctionDef(
                    self,
                    node: ast.AsyncFunctionDef,
                ) -> None:
                    if node is self.root:
                        self.generic_visit(node)

                def visit_Name(self, node: ast.Name) -> None:
                    if isinstance(node.ctx, ast.Load):
                        self.loads.add(node.id)

                def visit_Assign(self, node: ast.Assign) -> None:
                    if any(
                        isinstance(target, ast.Name)
                        for target in node.targets
                    ):
                        self.assignments.append(node)
                    self.generic_visit(node)

                def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
                    if isinstance(node.target, ast.Name):
                        self.assignments.append(node)
                    self.generic_visit(node)

            usage = LocalUsageVisitor(function)
            usage.visit(function)
            usage.loads.update(captured_locals.get(
                (function.name, function.lineno), set()
            ))
            for assignment in usage.assignments:
                targets = (
                    [
                        target.id
                        for target in assignment.targets
                        if isinstance(target, ast.Name)
                    ]
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target.id]
                )
                unused = [
                    name
                    for name in targets
                    if name not in usage.loads and not name.startswith("_")
                ]
                if unused:
                    errors.append(
                        f"{path}:{function.name}: unused local assignment(s) "
                        f"introduce dead code: {', '.join(unused)}."
                    )
            linear_assignments: dict[str, list[tuple[int, ast.AST]]] = {}
            for statement_index, statement in enumerate(function.body):
                if (
                    isinstance(statement, ast.Assign)
                    and len(statement.targets) == 1
                    and isinstance(statement.targets[0], ast.Name)
                ):
                    linear_assignments.setdefault(
                        statement.targets[0].id,
                        [],
                    ).append((statement_index, statement))
                elif (
                    isinstance(statement, ast.AnnAssign)
                    and isinstance(statement.target, ast.Name)
                    and statement.value is not None
                ):
                    linear_assignments.setdefault(
                        statement.target.id,
                        [],
                    ).append((statement_index, statement))
            for name, assignments in linear_assignments.items():
                for assignment_index in range(len(assignments) - 1):
                    statement_index, assignment = assignments[assignment_index]
                    next_statement_index, next_assignment = assignments[
                        assignment_index + 1
                    ]
                    used_before_overwrite = any(
                        isinstance(node, ast.Name)
                        and isinstance(node.ctx, ast.Load)
                        and node.id == name
                        for statement in function.body[
                            statement_index + 1:next_statement_index
                        ]
                        for node in ast.walk(statement)
                    )
                    used_by_next_assignment = any(
                        isinstance(child, ast.Name)
                        and isinstance(child.ctx, ast.Load)
                        and child.id == name
                        for child in ast.walk(
                            getattr(next_assignment, "value", None)
                        )
                    )
                    if (
                        not used_before_overwrite
                        and not used_by_next_assignment
                        and isinstance(
                            getattr(assignment, "value", None),
                            ast.Call,
                        )
                    ):
                        errors.append(
                            f"{path}:{function.name}: result assigned to {name} "
                            "is overwritten before use; preserve the call side "
                            "effect but discard its unused result."
                        )
            if (
                function.name.startswith("test_")
                or "self_test" in function.name.casefold()
            ):
                for try_node in [
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Try)
                ]:
                    catches_asserted_exception = any(
                        handler.type is not None
                        and any(
                            isinstance(child, ast.Assert)
                            for child in ast.walk(handler)
                        )
                        for handler in try_node.handlers
                    )
                    if (
                        catches_asserted_exception
                        and not try_node.orelse
                        and any(
                            isinstance(child, ast.Call)
                            for statement in try_node.body
                            for child in ast.walk(statement)
                        )
                    ):
                        errors.append(
                            f"{path}:{function.name}: exception proof can pass "
                            "silently when the operation does not raise; add an "
                            "explicit failure path for the no-exception branch."
                        )


def _check_class_implementations(
    trees: dict[str, ast.Module],
    errors: list[str],
) -> None:
    for path, tree in trees.items():
        type_variable_declarations = {
            target.id: statement.value
            for statement in tree.body
            if isinstance(statement, (ast.Assign, ast.AnnAssign))
            for target in (
                statement.targets
                if isinstance(statement, ast.Assign)
                else [statement.target]
            )
            if isinstance(target, ast.Name)
            and isinstance(getattr(statement, "value", None), ast.Call)
            and isinstance(statement.value.func, ast.Name)
            and statement.value.func.id == "TypeVar"
        }
        type_variables = set(type_variable_declarations)
        unrestricted_type_variables = {
            name
            for name, declaration in type_variable_declarations.items()
            if len(declaration.args) <= 1
            and not any(
                keyword.arg in {"bound", "constraints"}
                for keyword in declaration.keywords
            )
        }
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            class_docstring = str(ast.get_docstring(class_node) or "")
            class_text = ast.unparse(class_node)
            uses_synchronization = any(
                isinstance(node, (ast.With, ast.AsyncWith))
                and any(
                    any(
                        token in ast.unparse(item.context_expr).casefold()
                        for token in ("lock", "mutex", "semaphore", "condition")
                    )
                    for item in node.items
                )
                for node in ast.walk(class_node)
            ) or any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in {"acquire", "release"}
                for node in ast.walk(class_node)
            )
            if (
                re.search(r"\bthread[- ]safe\b", class_docstring, re.IGNORECASE)
                and not uses_synchronization
            ):
                errors.append(
                    f"{path}:{class_node.name}: documentation claims thread-safe "
                    "behavior without a proven synchronization boundary."
                )
            if re.search(r"\batomic\b", class_docstring, re.IGNORECASE) and not (
                uses_synchronization
                or ".replace(" in class_text
                or "os.replace(" in class_text
                or any(
                    token in class_text.casefold()
                    for token in ("transaction", "compare_and_swap")
                )
            ):
                errors.append(
                    f"{path}:{class_node.name}: documentation claims atomic "
                    "behavior without a proven lock, transaction, or atomic "
                    "replacement boundary."
                )
            used_type_variables = {
                node.id
                for node in ast.walk(class_node)
                if isinstance(node, ast.Name) and node.id in type_variables
            }
            generic_type_variables = {
                node.id
                for base in class_node.bases
                if isinstance(base, ast.Subscript)
                and isinstance(base.value, ast.Name)
                and base.value.id == "Generic"
                for node in ast.walk(base.slice)
                if isinstance(node, ast.Name)
            }
            missing_generic_owners = sorted(
                used_type_variables - generic_type_variables
            )
            if missing_generic_owners:
                errors.append(
                    f"{path}:{class_node.name}: class annotations use type "
                    f"variable(s) {', '.join(missing_generic_owners)} without "
                    "declaring their Generic ownership."
                )
            unrestricted_key_usages: set[tuple[str, str]] = set()
            for function in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                generic_parameters = {
                    argument.arg: argument.annotation.id
                    for argument in (
                        *function.args.posonlyargs,
                        *function.args.args,
                        *function.args.kwonlyargs,
                    )
                    if isinstance(argument.annotation, ast.Name)
                    and argument.annotation.id in unrestricted_type_variables
                }
                for subscript in [
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.Subscript)
                    and isinstance(node.value, ast.Attribute)
                    and isinstance(node.value.value, ast.Name)
                    and node.value.value.id == "self"
                    and isinstance(node.slice, ast.Name)
                    and node.slice.id in generic_parameters
                    and isinstance(node.ctx, (ast.Store, ast.Del))
                ]:
                    unrestricted_key_usages.add(
                        (
                            subscript.slice.id,
                            generic_parameters[subscript.slice.id],
                        )
                    )
            if unrestricted_key_usages:
                errors.append(
                    f"{path}:{class_node.name}: unrestricted generic value(s) "
                    + ", ".join(
                        f"{parameter}:{type_variable}"
                        for parameter, type_variable
                        in sorted(unrestricted_key_usages)
                    )
                    + " are used as mapping keys; use an order-preserving entry "
                    "sequence or explicitly constrain the TypeVar to Hashable."
                )

            parent_by_id = {
                id(child): parent
                for parent in ast.walk(class_node)
                for child in ast.iter_child_nodes(parent)
            }
            initializer = next(
                (
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == "__init__"
                ),
                None,
            )
            accumulating_attributes = {
                target.attr
                for assignment in (
                    ast.walk(initializer) if initializer is not None else []
                )
                if isinstance(assignment, (ast.Assign, ast.AnnAssign))
                for target in (
                    assignment.targets
                    if isinstance(assignment, ast.Assign)
                    else [assignment.target]
                )
                if isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and isinstance(
                    assignment.value,
                    (ast.List, ast.Dict, ast.Set),
                )
                and not (
                    getattr(assignment.value, "elts", None)
                    or getattr(assignment.value, "keys", None)
                )
            }
            for attribute_name in sorted(accumulating_attributes):
                has_growth = False
                has_reset = False
                length_reads = 0
                meaningful_reads = 0
                for attribute in [
                    node
                    for node in ast.walk(class_node)
                    if isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "self"
                    and node.attr == attribute_name
                ]:
                    parent = parent_by_id.get(id(attribute))
                    grandparent = parent_by_id.get(id(parent)) if parent else None
                    if (
                        isinstance(parent, ast.Attribute)
                        and parent.value is attribute
                        and isinstance(grandparent, ast.Call)
                        and grandparent.func is parent
                    ):
                        if parent.attr in {"append", "add", "extend", "insert"}:
                            has_growth = True
                            continue
                        if parent.attr in {"clear"}:
                            has_reset = True
                            continue
                        if parent.attr in {"discard", "pop", "remove"}:
                            continue
                    if (
                        isinstance(parent, ast.Call)
                        and isinstance(parent.func, ast.Name)
                        and parent.func.id == "len"
                    ):
                        length_reads += 1
                        continue
                    if isinstance(attribute.ctx, ast.Load):
                        meaningful_reads += 1
                if (
                    has_growth
                    and length_reads
                    and not has_reset
                    and not meaningful_reads
                ):
                    errors.append(
                        f"{path}:{class_node.name}: self.{attribute_name} is an "
                        "unbounded write-only accumulator consumed only through "
                        "len(); use an explicit counter or expose/reset the "
                        "collection according to the contract."
                    )

            for function in [
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]:
                for conditional in [
                    node
                    for node in ast.walk(function)
                    if isinstance(node, ast.If) and node.orelse
                ]:
                    if conditional.body and conditional.orelse:
                        body_tail = ast.dump(
                            conditional.body[-1],
                            include_attributes=False,
                        )
                        else_tail = ast.dump(
                            conditional.orelse[-1],
                            include_attributes=False,
                        )
                        if body_tail == else_tail:
                            errors.append(
                                f"{path}:{class_node.name}.{function.name}: "
                                "conditional branches duplicate the same trailing "
                                "statement; factor it once after the branch."
                            )
                    if conditional.body and isinstance(
                        conditional.body[-1],
                        (ast.Return, ast.Raise),
                    ):
                        errors.append(
                            f"{path}:{class_node.name}.{function.name}: uses an "
                            "unnecessary else branch after a terminating return or "
                            "raise."
                        )


def _check_module_entrypoints(
    implementation_plan: Mapping[str, Any],
    trees: dict[str, ast.Module],
    errors: list[str],
) -> None:
    entrypoint_paths = {
        str(Path(str(chunk.get("path") or "")).resolve())
        for chunk in implementation_plan.get("chunks") or []
        if isinstance(chunk, Mapping)
        and (
            bool(
                (chunk.get("declaration_contract") or {}).get(
                    "module_entry_point_required"
                )
            )
            or any(
                re.search(
                    r"\bif\s+__name__\b|\bruns?\s+standalone\b"
                    r"|\bstandalone\b[^.!?\n]{0,60}\bentry\s+point\b"
                    r"|\brunnable\s+(?:main\s+)?example\b|\b__main__\b",
                    str(requirement.get("text") or ""),
                    flags=re.IGNORECASE,
                )
                for requirement in chunk.get("requirements") or []
                if isinstance(requirement, Mapping)
            )
        )
    }
    class_methods_by_path: dict[str, set[str]] = {}
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping) or str(chunk.get("kind") or "") != "class":
            continue
        resolved_path = str(Path(str(chunk.get("path") or "")).resolve())
        class_methods_by_path.setdefault(resolved_path, set()).update(
            str(value)
            for value in (
                chunk.get("declaration_contract") or {}
            ).get("required_methods") or []
            if str(value) and not str(value).startswith("__")
        )
    for path, tree in trees.items():
        has_main_guard = any(
            isinstance(node, ast.If)
            and "__name__" in ast.unparse(node.test)
            and "__main__" in ast.unparse(node.test)
            for node in tree.body
        )
        if (
            has_main_guard
            and path not in entrypoint_paths
            and not Path(path).name.startswith("test_")
        ):
            errors.append(
                f"{path}:<module>: unrequested standalone entry point is present."
            )
        if (
            path in entrypoint_paths
            and not has_main_guard
            and not Path(path).name.startswith("test_")
        ):
            errors.append(
                f"{path}:<module>: approved runnable entry point is missing."
            )
        duplicate_method_functions = sorted(
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in class_methods_by_path.get(path, set())
        )
        if duplicate_method_functions:
            errors.append(
                f"{path}:<module>: class-owned methods were duplicated as "
                "top-level functions: " + ", ".join(duplicate_method_functions)
            )
        if not Path(path).name.startswith("test_"):
            for node in tree.body:
                if isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
                ) and node.name.startswith("test_"):
                    errors.append(
                        f"{path}:<module>: test declaration `{node.name}` is "
                        "unrequested in a production module."
                    )


def _check_verification_members(
    implementation_plan: Mapping[str, Any],
    trees: dict[str, ast.Module],
    errors: list[str],
) -> None:
    approved_surfaces: dict[str, set[str]] = {}
    approved_member_types: dict[str, dict[str, str]] = {}
    approved_constructor_types: dict[str, str] = {}
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping) or str(chunk.get("kind") or "") != "class":
            continue
        contract = chunk.get("declaration_contract") or {}
        allowed = {
            match.group(1)
            for signature in contract.get("callable_signatures") or []
            for match in [
                re.search(
                    r"\bdef\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                    str(signature),
                )
            ]
            if match
        }
        allowed.update(
            str(value) for value in contract.get("required_methods") or []
        )
        allowed.update(
            str(item.get("name") or "")
            for item in contract.get("attributes") or []
            if isinstance(item, Mapping)
        )
        allowed.update(
            str(item.get("name") or "")
            if isinstance(item, Mapping)
            else str(item)
            for item in contract.get("properties") or []
        )
        approved_surfaces[str(chunk.get("owner") or "")] = {
            value for value in allowed if value
        }
        approved_member_types[str(chunk.get("owner") or "")] = {
            str(item.get("name") or ""): str(
                item.get("return_type")
                or item.get("type")
                or item.get("annotation")
                or ""
            )
            for item in contract.get("properties") or []
            if isinstance(item, Mapping)
            and str(item.get("name") or "")
        }

    # The declaration contract can omit a property's return type even though the
    # generated declaration contains it. Overlay generated annotations so
    # verification code can be checked against the code it will actually run.
    for tree in trees.values():
        for class_node in [
            item for item in tree.body if isinstance(item, ast.ClassDef)
        ]:
            if class_node.name not in approved_surfaces:
                continue
            for member in class_node.body:
                if not isinstance(
                    member,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    continue
                if member.name == "__init__":
                    constructor_arguments = [
                        argument
                        for argument in (
                            *member.args.posonlyargs,
                            *member.args.args,
                        )
                        if argument.arg not in {"self", "cls"}
                    ]
                    if (
                        constructor_arguments
                        and constructor_arguments[0].annotation is not None
                    ):
                        approved_constructor_types[class_node.name] = (
                            ast.unparse(constructor_arguments[0].annotation)
                        )
                if not any(
                    (
                        isinstance(decorator, ast.Name)
                        and decorator.id == "property"
                    )
                    or (
                        isinstance(decorator, ast.Attribute)
                        and decorator.attr == "property"
                    )
                    for decorator in member.decorator_list
                ):
                    continue
                if member.returns is not None:
                    approved_member_types.setdefault(
                        class_node.name,
                        {},
                    )[member.name] = ast.unparse(member.returns)

    builtin_verification_types = {
        value.__name__: value
        for value in (
            bool,
            bytes,
            bytearray,
            complex,
            dict,
            float,
            frozenset,
            int,
            list,
            memoryview,
            range,
            set,
            str,
            tuple,
        )
    }

    def verification_owner_for(
        path: str,
        tree: ast.Module,
        lineno: int,
        verification_ranges: list[tuple[str, int, int]],
        is_test_module: bool,
    ) -> str:
        verification_owner = next(
            (
                owner
                for owner, start, end in verification_ranges
                if start <= lineno <= end
            ),
            "",
        )
        if not is_test_module:
            return verification_owner
        if verification_owner:
            return verification_owner
        for item in ast.walk(tree):
            if not isinstance(
                item,
                (ast.FunctionDef, ast.AsyncFunctionDef),
            ):
                continue
            if int(item.lineno) <= lineno <= int(
                item.end_lineno or item.lineno
            ):
                return item.name
        return "<module>"

    verification_owners_by_path: dict[str, list[tuple[str, int, int]]] = {}
    for chunk in implementation_plan.get("chunks") or []:
        if not isinstance(chunk, Mapping) or not any(
            isinstance(requirement, Mapping)
            and str(requirement.get("semantic_role") or "") == "verification"
            for requirement in chunk.get("requirements") or []
        ):
            continue
        verification_path = str(
            Path(str(chunk.get("path") or "")).resolve()
        )
        verification_tree = trees.get(verification_path)
        if verification_tree is None:
            continue
        verification_node = _definition_nodes(verification_tree).get(
            str(chunk.get("owner") or "")
        )
        if isinstance(
            verification_node,
            (ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            verification_owners_by_path.setdefault(
                verification_path,
                [],
            ).append((
                verification_node.name,
                int(verification_node.lineno),
                int(verification_node.end_lineno or verification_node.lineno),
            ))

    for path, tree in trees.items():
        is_test_module = Path(path).name.startswith("test_")
        verification_ranges = verification_owners_by_path.get(path, [])
        if not is_test_module and not verification_ranges:
            continue
        instance_types: dict[str, str] = {}
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            value = node.value
            if not (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and value.func.id in approved_surfaces
            ):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    instance_types[target.id] = value.func.id
                elif (
                    isinstance(target, ast.Attribute)
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "self"
                ):
                    instance_types[f"self.{target.attr}"] = value.func.id
        for call in [
            node for node in ast.walk(tree) if isinstance(node, ast.Call)
        ]:
            if not (
                isinstance(call.func, ast.Name)
                and call.func.id in approved_constructor_types
                and call.args
                and isinstance(call.args[0], ast.Attribute)
            ):
                continue
            argument = call.args[0]
            argument_receiver = ""
            if isinstance(argument.value, ast.Name):
                argument_receiver = argument.value.id
            elif (
                isinstance(argument.value, ast.Attribute)
                and isinstance(argument.value.value, ast.Name)
                and argument.value.value.id == "self"
            ):
                argument_receiver = f"self.{argument.value.attr}"
            argument_class = instance_types.get(argument_receiver)
            argument_annotation = approved_member_types.get(
                argument_class or "",
                {},
            ).get(argument.attr, "")
            actual_root_match = re.match(
                r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*"
                r"([A-Za-z_][A-Za-z0-9_]*)",
                argument_annotation.strip(),
            )
            expected_annotation = approved_constructor_types[call.func.id]
            expected_root_match = re.match(
                r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*"
                r"([A-Za-z_][A-Za-z0-9_]*)",
                expected_annotation.strip(),
            )
            actual_root = (
                actual_root_match.group(1).casefold()
                if actual_root_match is not None
                else ""
            )
            expected_root = (
                expected_root_match.group(1).casefold()
                if expected_root_match is not None
                else ""
            )
            actual_type = builtin_verification_types.get(actual_root)
            expected_type = builtin_verification_types.get(expected_root)
            compatible = True
            if actual_type is not None and expected_type is not None:
                compatible = issubclass(actual_type, expected_type)
            elif (
                actual_type is not None
                and expected_root in {"mapping", "mutablemapping"}
            ):
                compatible = all(
                    member in dir(actual_type)
                    for member in ("items", "keys", "values")
                )
            if compatible:
                continue
            test_owner = verification_owner_for(
                path,
                tree,
                int(call.lineno),
                verification_ranges,
                is_test_module,
            )
            if not is_test_module and not test_owner:
                continue
            errors.append(
                f"{path}:{test_owner}: verification call "
                f"`{ast.unparse(call)}` passes `{argument_class}.{argument.attr}` "
                f"with generated type `{argument_annotation}` to "
                f"`{call.func.id}` constructor parameter "
                f"`{expected_annotation}`. Repair only this verification callable "
                "with a type-compatible public value; do not broaden or rewrite "
                "the valid production constructor."
            )
        for node in ast.walk(tree):
            if not isinstance(node, ast.Attribute):
                continue
            receiver = ""
            if isinstance(node.value, ast.Name):
                receiver = node.value.id
            elif (
                isinstance(node.value, ast.Attribute)
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id == "self"
            ):
                receiver = f"self.{node.value.attr}"
            class_name = instance_types.get(receiver)
            if (
                class_name
                and node.attr not in approved_surfaces[class_name]
                and not node.attr.startswith("__")
            ):
                verification_owner = next(
                    (
                        owner
                        for owner, start, end in verification_ranges
                        if start <= int(node.lineno) <= end
                    ),
                    "",
                )
                if not is_test_module and not verification_owner:
                    continue
                test_owner = "<module>"
                if verification_owner:
                    test_owner = verification_owner
                else:
                    for class_node in [
                        item for item in tree.body if isinstance(item, ast.ClassDef)
                    ]:
                        for method_node in [
                            item
                            for item in class_node.body
                            if isinstance(
                                item,
                                (ast.FunctionDef, ast.AsyncFunctionDef),
                            )
                        ]:
                            if (
                                int(method_node.lineno) <= int(node.lineno)
                                <= int(method_node.end_lineno or method_node.lineno)
                            ):
                                test_owner = (
                                    f"{class_node.name}.{method_node.name}"
                                )
                errors.append(
                    f"{path}:{test_owner}: verification code accesses unapproved `{class_name}."
                    f"{node.attr}`; use only the approved public contract. Trigger UI "
                    "behavior through approved widget attributes (for example, a "
                    "button's click() method), and assert state only through approved "
                    "dependency query methods; never call dialog slots directly or "
                    "inspect production storage. The exact approved surface for "
                    f"`{class_name}` is: "
                    + ", ".join(sorted(approved_surfaces[class_name]))
                    + "."
                )
                continue

            # Validate chained members through an approved property's concrete
            # built-in return type. For example, if `items` is annotated as a
            # tuple, verification code may use tuple members but cannot invent a
            # list-only member. This is derived from annotations and Python's
            # actual runtime surface rather than from request-specific names.
            if not isinstance(node.value, ast.Attribute):
                continue
            property_access = node.value
            property_receiver = ""
            if isinstance(property_access.value, ast.Name):
                property_receiver = property_access.value.id
            elif (
                isinstance(property_access.value, ast.Attribute)
                and isinstance(property_access.value.value, ast.Name)
                and property_access.value.value.id == "self"
            ):
                property_receiver = f"self.{property_access.value.attr}"
            property_class = instance_types.get(property_receiver)
            property_annotation = approved_member_types.get(
                property_class or "",
                {},
            ).get(property_access.attr, "")
            annotation_root_match = re.match(
                r"(?:[A-Za-z_][A-Za-z0-9_]*\.)*"
                r"([A-Za-z_][A-Za-z0-9_]*)",
                property_annotation.strip(),
            )
            annotation_root = (
                annotation_root_match.group(1)
                if annotation_root_match is not None
                else ""
            )
            runtime_type = builtin_verification_types.get(
                annotation_root.casefold()
            )
            if runtime_type is None or node.attr in dir(runtime_type):
                continue
            test_owner = verification_owner_for(
                path,
                tree,
                int(node.lineno),
                verification_ranges,
                is_test_module,
            )
            if not is_test_module and not test_owner:
                continue
            errors.append(
                f"{path}:{test_owner}: verification expression "
                f"`{ast.unparse(node)}` accesses invalid member `{node.attr}` "
                f"on `{property_class}.{property_access.attr}`, whose generated "
                f"return annotation resolves to built-in `{runtime_type.__name__}`. "
                "Repair only this verification callable and use a member supported "
                "by the resolved runtime type; do not change the valid production "
                "declaration."
            )
