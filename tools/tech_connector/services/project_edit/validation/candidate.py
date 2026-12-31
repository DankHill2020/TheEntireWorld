"""Validate a proposed patch against syntax, behavior, and quality requirements."""
from __future__ import annotations

import ast
import importlib.util
import re
import time
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.proof.workspace import _validate_candidate_changes_in_disposable_workspace
from tech_connector.services.project_edit.source.imports import _import_specs, _resolve_import_spec
from tech_connector.services.project_edit.source.normalization import (
    _requested_public_symbol_names,
    _requires_behavior_test,
)
from tech_connector.services.project_edit.source.patches import (
    _edit_error_for_forbidden_path,
    _is_forbidden_edit_path,
    _is_self_import,
)
from tech_connector.services.project_edit.source.symbols import (
    _unresolved_generated_names,
    _unresolved_generated_names_by_callable,
)
from tech_connector.services.project_edit.validation.effects import (
    _host_result_and_redundant_guard_issues,
    _progress_callback_contract_issues,
    _qt_progress_surface_issues,
    _requested_pre_side_effect_contract_issues,
)
from tech_connector.services.project_edit.validation.hosts import (
    _HOST_RUNTIME_MODULES,
    _RUNTIME_API_VALIDATION_CACHE,
    _dynamic_host_api_member_issues,
    _imported_call_api_contracts,
    _infer_explicit_runtime_api_requests,
    _invalid_runtime_api_contracts,
    _official_unreal_call_signature_issues,
    _official_unreal_editor_property_issues,
    _prime_runtime_api_validation_cache,
    _resolved_runtime_chain_exists,
    _runtime_api_calls_in_tree,
    _runtime_api_paths_in_tree,
)
from tech_connector.services.project_edit.validation.presentation import (
    _generated_docstring_contract_issues,
    _generated_source_presentation_issues,
    _incomplete_generated_type_hints,
    _sanitize_python_candidate_text,
)
from tech_connector.services.project_edit.validation.requirements import (
    _PLACEHOLDER_PUBLIC_NAMES,
    _callable_definition_map,
    _infer_prompt_requirements,
    _missing_explicit_bool_rejections,
    _public_definition_map,
    _quality_result,
    _requested_identifier_contracts,
    _tree_uses_identifier,
)
from tech_connector.services.project_edit.validation.widgets import (
    _expected_widget_accessor,
    _has_factory_argument_call,
    _has_main_window_entrypoint,
    _has_optional_import_guard,
    _has_widget_class_surface,
    _imported_modules,
    _imported_name_bindings,
    _infer_signal_handler_requirements,
    _infer_ui_widget_requirements,
    _is_placeholder_callable,
    _is_placeholder_class,
    _iter_signal_connects,
    _method_updates_widget,
    _method_uses_widget_access,
    _qt_widget_import_coverage,
    _unresolved_module_scope_names,
    _widget_ctor_base_name,
    _widget_ctor_is_imported,
    _widget_expected_constructors,
)
from tech_connector.services.requirement_runtime_text_service import requires_structured_return_field


def _request_requires_concrete_public_annotations(request_prompt: str) -> bool:
    """Distinguish a concrete-type mandate from ordinary useful hints."""

    return any(
        phrase in request_prompt.casefold()
        for phrase in (
            "concrete type annotations",
            "concrete type hints",
            "not object or any",
        )
    )


def _patch_target_exists(
    target: str,
    candidate_module_trees: dict[str, ast.Module],
    package_generated_runtime_apis: set[str],
    project_root: str | None,
    seen: set[str] | None = None,
) -> bool:
    """Follow imports in candidate source before resolving installed runtime symbols."""
    target = str(target or "").strip()
    if not target or "." not in target:
        return False
    seen = set(seen or ())
    if target in seen:
        return False
    seen.add(target)
    candidate_module = next(
        (
            module_name
            for module_name in sorted(
                candidate_module_trees,
                key=len,
                reverse=True,
            )
            if target.startswith(module_name + ".")
        ),
        "",
    )
    if candidate_module:
        tree = candidate_module_trees[candidate_module]
        remaining = target[len(candidate_module) + 1 :].split(".")
        top_level = {
            node.name: node
            for node in tree.body
            if isinstance(
                node,
                (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
            )
        }
        imported_bindings: dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_bindings[alias.asname or alias.name.split(".")[0]] = (
                        alias.name
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    imported_bindings[alias.asname or alias.name] = (
                        f"{node.module}.{alias.name}"
                    )
        first = remaining.pop(0)
        current_node = top_level.get(first)
        if current_node is not None:
            for attribute in remaining:
                if not isinstance(current_node, ast.ClassDef):
                    return False
                current_node = next(
                    (
                        child
                        for child in current_node.body
                        if isinstance(
                            child,
                            (
                                ast.ClassDef,
                                ast.FunctionDef,
                                ast.AsyncFunctionDef,
                            ),
                        )
                        and child.name == attribute
                    ),
                    None,
                )
                if current_node is None:
                    return False
            return True
        imported_path = imported_bindings.get(first)
        if not imported_path:
            return False
        if not remaining:
            return True
        runtime_parts = imported_path.split(".") + remaining
        forwarded_target = ".".join(runtime_parts)
        if any(
            forwarded_target == module_name
            or forwarded_target.startswith(module_name + ".")
            for module_name in candidate_module_trees
        ):
            return _patch_target_exists(
                forwarded_target, candidate_module_trees, package_generated_runtime_apis,
                project_root, seen,
            )
    else:
        runtime_parts = target.split(".")

    if any(
        ast.unparse(call.func) == target
        for tree in candidate_module_trees.values()
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
    ):
        return True
    if runtime_parts and runtime_parts[0] in _HOST_RUNTIME_MODULES:
        if ".".join(runtime_parts) in package_generated_runtime_apis:
            return True
        runtime_resolution = _resolved_runtime_chain_exists(
            ".".join(runtime_parts),
            project_root=project_root,
        )
        if runtime_resolution is not None:
            return runtime_resolution

    runtime_object: Any = None
    consumed = 0
    for index in range(len(runtime_parts), 0, -1):
        module_name = ".".join(runtime_parts[:index])
        try:
            runtime_object = importlib.import_module(module_name)
        except (ImportError, ModuleNotFoundError, AttributeError, ValueError):
            continue
        consumed = index
        break
    if runtime_object is None:
        return False
    for attribute in runtime_parts[consumed:]:
        if not hasattr(runtime_object, attribute):
            return False
        runtime_object = getattr(runtime_object, attribute)
    return True


def _validate_candidate_changes(
    changes: list[dict[str, Any]],
    *,
    project_root: str | None,
    request_prompt: str,
    allowed_external_paths: set[str] | None = None,
    behavioral_proof_deferred: bool = False,
) -> list[dict[str, Any]]:
    """Validate generated Python in memory before a diff can be approved."""

    validation_started = time.perf_counter()
    _RUNTIME_API_VALIDATION_CACHE.clear()
    disposable_elapsed_ms = 0.0
    results: list[dict[str, Any]] = []
    inferred_requirements = _infer_prompt_requirements(request_prompt)
    inferred_widget_requirements = _infer_ui_widget_requirements(request_prompt)
    disposable_external_paths = {
        str(Path(path).resolve()).casefold()
        for path in (allowed_external_paths or set())
    }
    candidate_sources = {
        str(Path(str(item.get("path") or "")).resolve()): str(item.get("after") or "")
        for item in changes
        if str(item.get("path") or "")
    }
    final_candidate_path = next(
        reversed(candidate_sources),
        "",
    )
    candidate_module_trees: dict[str, ast.Module] = {}
    root_path = Path(project_root).resolve() if project_root else None
    for path_text, source in candidate_sources.items():
        candidate_path = Path(path_text)
        if candidate_path.suffix.lower() != ".py" or root_path is None:
            continue
        try:
            relative = candidate_path.relative_to(root_path).with_suffix("")
            module_parts = list(relative.parts)
            if module_parts and module_parts[-1] == "__init__":
                module_parts.pop()
            module_name = ".".join(module_parts)
            if module_name:
                candidate_module_trees[module_name] = ast.parse(
                    source,
                    filename=path_text,
                )
        except (SyntaxError, ValueError):
            continue
    package_generated_runtime_apis: set[str] = set()
    for path_text, source in candidate_sources.items():
        if _is_test_path(Path(path_text)):
            continue
        try:
            package_generated_runtime_apis.update(
                _runtime_api_calls_in_tree(ast.parse(source, filename=path_text))
            )
        except SyntaxError:
            continue
    _prime_runtime_api_validation_cache(
        {
            *_infer_explicit_runtime_api_requests(request_prompt),
            *package_generated_runtime_apis,
            *(
                path
                for tree in candidate_module_trees.values()
                for path in _runtime_api_paths_in_tree(tree)
            ),
        },
        project_root,
    )

    standalone_entrypoint_symbols = list(dict.fromkeys(
        re.findall(
            r"__main__[^\n.;]*?\b(?:runs?|calls?|invokes?)\s+"
            r"([a-z_][A-Za-z0-9_]*)\s*\(",
            request_prompt,
            flags=re.IGNORECASE,
        )
    ))
    requested_symbols = _requested_public_symbol_names(request_prompt)
    requested_symbols.update(standalone_entrypoint_symbols)
    requested_verification_symbols = set(re.findall(
        r"\b(?:add|define|implement|include|provide|expose)\s+"
        r"(?:an?\s+|the\s+)?"
        r"([a-z_][A-Za-z0-9_]*)\s*\([^)]*\)"
        r"[^.!?\n]{0,180}\b(?:asserts?|prov(?:e[sd]?|ing)|verif(?:y|ies)|"
        r"validates?|self[- ]test|fake\s+"
        r"(?:clock|client|host|service))\b",
        request_prompt,
        flags=re.IGNORECASE,
    ))
    requested_signal_handlers = _infer_signal_handler_requirements(request_prompt)
    available_public_symbols: set[str] = set()
    explicit_single_file_scope = bool(
        re.search(
            r"\b(?:exactly|only)\s+(?:one|1)\s+"
            r"(?:new\s+)?(?:[A-Za-z0-9_+-]+\s+){0,3}files?\b"
            r"|\bno\s+(?:other|extra|additional)\s+files?\b"
            r"|\bdo\s+not\s+(?:add|create|generate|write)\s+(?:any\s+)?"
            r"(?:other|extra|additional)\s+files?\b",
            request_prompt,
            flags=re.IGNORECASE,
        )
    )
    standalone_self_test = (
        len(candidate_sources) == 1
        and any(
            any(
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in (
                    set(standalone_entrypoint_symbols)
                    | requested_verification_symbols
                )
                and any(isinstance(child, ast.Assert) for child in ast.walk(node))
                for node in tree.body
            )
            and (
                not standalone_entrypoint_symbols
                or any(
                    isinstance(node, ast.If)
                    and "__name__" in ast.unparse(node.test)
                    and "__main__" in ast.unparse(node.test)
                    and any(
                        isinstance(call.func, ast.Name)
                        and call.func.id in standalone_entrypoint_symbols
                        for call in ast.walk(node)
                        if isinstance(call, ast.Call)
                    )
                    for node in tree.body
                )
            )
            for tree in candidate_module_trees.values()
        )
    )
    changed_test = (
        any(_is_test_path(Path(str(item.get("path") or ""))) for item in changes)
        or standalone_self_test
        or (
            explicit_single_file_scope
            and len(candidate_sources) == 1
        )
    )
    for item in changes:
        path = Path(str(item.get("path") or ""))
        if _is_forbidden_edit_path(str(path)):
            results.append(_quality_result(
                False,
                path,
                "forbidden_edit_path",
                _edit_error_for_forbidden_path(str(path)),
            ))
            continue
        if path.suffix.lower() != ".py":
            continue
        before = str(item.get("before") or "")
        after = _sanitize_python_candidate_text(item.get("after"))
        is_new_file = before.strip() == ""
        try:
            after_tree = ast.parse(after, filename=str(path))
            compile(after_tree, str(path), "exec")
            results.append(_quality_result(True, path, "syntax", "Python parses and compiles in memory."))
        except (SyntaxError, ValueError) as exc:
            results.append(_quality_result(False, path, "syntax", f"Python syntax validation failed: {exc}"))
            continue

        try:
            before_tree = ast.parse(before, filename=str(path)) if before else ast.parse("")
        except SyntaxError:
            before_tree = ast.parse("")
        disposable_external = (
            str(path.resolve()).casefold() in disposable_external_paths
        )
        presentation_issues = (
            []
            if disposable_external
            else _generated_source_presentation_issues(after, after_tree)
        )
        prior_presentation_issues = _generated_source_presentation_issues(
            before,
            before_tree,
        ) if before else []
        new_presentation_issues = sorted(
            set(presentation_issues) - set(prior_presentation_issues)
        )
        results.append(_quality_result(
            not new_presentation_issues,
            path,
            "source_presentation",
            "Generated Python has no dead string literals, redundant lock nesting, "
            "overlong lines, or malformed docstring layout."
            if not new_presentation_issues
            else "Generated Python presentation defects: "
            + "; ".join(new_presentation_issues),
        ))
        callback_issues = _progress_callback_contract_issues(
            after_tree,
            request_prompt,
        )
        results.append(_quality_result(
            not callback_issues,
            path,
            "progress_callback_contract",
            "Progress callback calls and proofs use integer current/total steps."
            if not callback_issues
            else "Invalid progress callback contract: " + "; ".join(callback_issues),
        ))
        side_effect_contract_issues = (
            []
            if _is_test_path(path)
            else _requested_pre_side_effect_contract_issues(
                after_tree,
                request_prompt,
            )
        )
        results.append(_quality_result(
            not side_effect_contract_issues,
            path,
            "pre_side_effect_contract",
            "Requested input, path, cardinality, and host-side-effect guards are present."
            if not side_effect_contract_issues
            else "Invalid pre-side-effect contract: "
            + "; ".join(side_effect_contract_issues),
        ))
        host_result_issues = (
            []
            if _is_test_path(path)
            else _host_result_and_redundant_guard_issues(
                after_tree,
                request_prompt,
            )
        )
        results.append(_quality_result(
            not host_result_issues,
            path,
            "host_result_contract",
            "Host load/save results and normalized-value guards are explicit."
            if not host_result_issues
            else "Invalid host result contract: "
            + "; ".join(host_result_issues),
        ))
        qt_progress_issues = (
            []
            if _is_test_path(path)
            else _qt_progress_surface_issues(after_tree, request_prompt, path)
        )
        results.append(_quality_result(
            not qt_progress_issues,
            path,
            "qt_progress_surface",
            "Qt progress callbacks expose integer range, value, and status."
            if not qt_progress_issues
            else "Invalid Qt progress surface: "
            + "; ".join(qt_progress_issues),
        ))
        dynamic_host_issues = (
            []
            if _is_test_path(path)
            else _dynamic_host_api_member_issues(after_tree)
        )
        results.append(_quality_result(
            not dynamic_host_issues,
            path,
            "dynamic_host_api_members",
            "Host API member ownership is statically verifiable."
            if not dynamic_host_issues
            else f"Unverifiable dynamic host API usage in {path}: "
            + "; ".join(dynamic_host_issues),
        ))
        unreal_signature_issues = (
            []
            if _is_test_path(path)
            else _official_unreal_call_signature_issues(after_tree)
        )
        results.append(_quality_result(
            not unreal_signature_issues,
            path,
            "official_unreal_signatures",
            "Unreal calls match cached authoritative signatures."
            if not unreal_signature_issues
            else "Invalid authoritative Unreal call signature in "
            f"{path}: " + "; ".join(unreal_signature_issues),
        ))
        unreal_property_issues = (
            []
            if _is_test_path(path)
            else _official_unreal_editor_property_issues(
                after_tree,
                request_prompt,
            )
        )
        results.append(_quality_result(
            not unreal_property_issues,
            path,
            "official_unreal_editor_properties",
            "String-based Unreal editor properties match official API names."
            if not unreal_property_issues
            else "Invalid authoritative Unreal editor property in "
            f"{path}: " + "; ".join(unreal_property_issues),
        ))

        before_defs = _public_definition_map(before_tree)
        after_defs = _public_definition_map(after_tree)
        if not _is_test_path(path):
            available_public_symbols.update(name.rsplit(".", 1)[-1] for name in after_defs)
        introduced = {
            name: node for name, node in after_defs.items()
            if name not in before_defs
        }
        changed_public_definitions = {
            name: node
            for name, node in after_defs.items()
            if name not in before_defs
            or ast.dump(node, include_attributes=False)
            != ast.dump(before_defs[name], include_attributes=False)
        }
        from tech_connector.services.explicit_edit_scope_service import protected_declarations
        if not _is_test_path(path):
            before_owners = {**before_defs, **_callable_definition_map(before_tree)}
            after_owners = {**after_defs, **_callable_definition_map(after_tree)}
            protected = protected_declarations(request_prompt, before_owners)
            violated = sorted(name for name in protected if name not in after_owners
                              or ast.dump(before_owners[name]) != ast.dump(after_owners[name]))
            if violated:
                results.append(_quality_result(False, path, "protected_declarations",
                    "Restore protected declarations from the original source: " + ", ".join(violated)))
        before_top_level_defs = {
            name.rsplit(".", 1)[-1]
            for name in before_defs
        }
        imported_modules = _imported_modules(after_tree)
        imported_names = _imported_name_bindings(after_tree)
        path_ui_hint = bool(re.search(
            r"(?:^|[_-])(dialog|window|widget|panel|ui)(?:[_-]|$)",
            path.stem.lower(),
        ))
        imported_qt_surface = any(
            module.lower().startswith(("pyside", "pyqt"))
            for module in imported_modules
        ) or any(
            name.startswith("Q") or name in {"Signal", "Slot"}
            for name in imported_names
        )
        owns_ui_surface = (
            not _is_test_path(path)
            and inferred_requirements["needs_qt_import"]
            and (path_ui_hint or imported_qt_surface)
        )
        file_requirements = dict(inferred_requirements)
        if not owns_ui_surface:
            file_requirements["needs_qt_import"] = False
            file_requirements["needs_signal_connect"] = False
            file_requirements["needs_widget_entrypoint"] = False
        file_widget_requirements = (
            inferred_widget_requirements if owns_ui_surface else []
        )
        file_signal_handlers = requested_signal_handlers if owns_ui_surface else set()
        class_definitions = {
            node.name: node
            for node in after_tree.body
            if isinstance(node, ast.ClassDef)
        }
        unreal_referenced = _tree_uses_identifier(after_tree, "unreal")
        maya_referenced = (
            _tree_uses_identifier(after_tree, "maya")
            or _tree_uses_identifier(after_tree, "cmds")
        )
        cross_dcc = (
            inferred_requirements["needs_unreal_import"]
            and inferred_requirements["needs_maya_import"]
        )
        if (
            not _is_test_path(path)
            and cross_dcc
            and unreal_referenced
            and maya_referenced
        ):
            results.append(_quality_result(
                False,
                path,
                "bridge_architecture:cross_dcc",
                (
                    "A multi-DCC module directly references both Unreal and Maya SDKs. "
                    "Coordinators must use an indexed bridge/adapter and place native SDK "
                    "calls in separate host-local leaf modules; merely localizing both "
                    "imports is not a valid cross-DCC pipeline."
                ),
            ))
        if (
            not _is_test_path(path)
            and inferred_requirements["needs_unreal_import"]
            and unreal_referenced
        ):
            has_unreal_import = "unreal" in imported_modules
            has_unreal_guard = _has_optional_import_guard(after_tree, "unreal")
            has_unreal_bridge_ref = any(
                _tree_uses_identifier(after_tree, identifier)
                for identifier in (
                    "ProjectIntelligenceService",
                    "execute_unreal_capability",
                    "validate_unreal_capability",
                    "resolve_unreal_capability",
                )
            )
            results.append(_quality_result(
                has_unreal_import or has_unreal_guard or has_unreal_bridge_ref,
                path,
                "import_guard:unreal",
                (
                    "Unreal is imported with a standard top-level import or guarded runtime-safe fallback."
                    if (has_unreal_import or has_unreal_guard or has_unreal_bridge_ref)
                    else "Add Unreal host-module access through either import, optional guarded import, or bridge client/path."
                ),
            ))
        if (
            not _is_test_path(path)
            and inferred_requirements["needs_maya_import"]
            and maya_referenced
        ):
            has_maya_import = "maya" in imported_modules or "cmds" in imported_modules
            has_maya_guard = _has_optional_import_guard(after_tree, "maya")
            results.append(_quality_result(
                has_maya_import or has_maya_guard,
                path,
                "import_guard:maya",
                (
                    "Maya command access is imported with a standard top-level import or guarded runtime-safe fallback."
                    if (has_maya_import or has_maya_guard)
                    else "Add import/availability handling for Maya commands (preferred: `import maya.cmds as cmds` or `import maya`, fallback-safe: try/except ImportError or `if \"maya\" in sys.modules:`) when used."
                ),
            ))
        added_widget_classes = [
            name.rsplit(".", 1)[-1]
            for name, node in introduced.items()
            if (
                isinstance(node, ast.ClassDef)
                and any(token in name.lower() for token in ("dialog", "widget", "window"))
            )
        ]
        if (
            file_requirements["needs_widget_entrypoint"]
            and (
                is_new_file
                or (
                    added_widget_classes
                    and _has_widget_class_surface(after_tree, file_widget_requirements)
                )
            )
        ):
            has_entrypoint = _has_main_window_entrypoint(after_tree)
            results.append(_quality_result(
                has_entrypoint,
                path,
                "ui_entrypoint",
                (
                    "New widget/dialog/window module defines a guarded launch entrypoint (if __name__ == \"__main__\") with show()."
                    if has_entrypoint
                    else "For a newly created UI window/widget/dialog file, include a `if __name__ == \"__main__\":` block that constructs and shows the window."
                ),
            ))
        if file_requirements["needs_qt_import"] and not _qt_widget_import_coverage(
            {module.lower() for module in imported_modules},
            imported_names,
        ):
            results.append(_quality_result(
                False,
                path,
                "import_guard:qt",
                "Prompt requests UI behavior, but generated code is not importing a Qt-compatible symbol surface.",
            ))
        (
            class_connects,
            module_level_connects,
            class_connected_self_handlers,
            class_connecting_methods,
            init_calls,
            class_methods_by_class,
            class_method_calls,
            class_widget_defs,
            class_method_nodes,
            class_signal_targets,
            class_widget_ctors,
        ) = _iter_signal_connects(after_tree)
        class_active_methods: dict[str, set[str]] = {}
        for class_name in (
            set(class_methods_by_class)
            | set(init_calls)
            | set(class_connected_self_handlers)
        ):
            seed_methods = (
                set(init_calls.get(class_name, set()))
                | set(class_connected_self_handlers.get(class_name, set()))
                | {"__init__"}
            )
            worklist = list(seed_methods)
            seen = set(seed_methods)
            while worklist:
                method = worklist.pop(0)
                referenced_methods = set(
                    class_method_calls.get(class_name, {}).get(method, set())
                )
                method_node = class_method_nodes.get(class_name, {}).get(method)
                if method_node is not None:
                    referenced_methods.update(
                        node.attr
                        for node in ast.walk(method_node)
                        if isinstance(node, ast.Attribute)
                        and isinstance(node.value, ast.Name)
                        and node.value.id in {"self", "cls"}
                        and node.attr
                        in class_methods_by_class.get(class_name, set())
                    )
                for callee in referenced_methods:
                    if callee in seen:
                        continue
                    seen.add(callee)
                    worklist.append(callee)
            class_active_methods[class_name] = seen
        for class_name in class_methods_by_class:
            class_active_methods.setdefault(class_name, {"__init__"})
        for class_name, method_nodes in class_method_nodes.items():
            connection_locations: dict[str, list[str]] = {}
            for method_name in sorted(
                class_active_methods.get(class_name, {"__init__"})
            ):
                method_node = method_nodes.get(method_name)
                if method_node is None:
                    continue
                for call in ast.walk(method_node):
                    if not (
                        isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                        and call.func.attr == "connect"
                        and call.args
                    ):
                        continue
                    key = "|".join((
                        ast.dump(call.func.value, include_attributes=False),
                        ast.dump(call.args[0], include_attributes=False),
                    ))
                    connection_locations.setdefault(key, []).append(method_name)
            duplicate_locations = [
                locations
                for locations in connection_locations.values()
                if len(locations) > 1
            ]
            if duplicate_locations:
                results.append(_quality_result(
                    False,
                    path,
                    f"duplicate_signal_connection:{class_name}",
                    (
                        f"{class_name} connects the same signal and handler "
                        "more than once along its constructor-reachable path: "
                        + "; ".join(
                            ", ".join(locations)
                            for locations in duplicate_locations
                        )
                    ),
                ))
        flagged_api_bases: set[str] = set()
        for class_name, class_node in class_definitions.items():
            for base_node in class_node.bases:
                if not isinstance(base_node, ast.Name):
                    continue
                base_name = base_node.id
                if base_name not in class_definitions:
                    continue
                if base_name in before_top_level_defs or base_name in flagged_api_bases:
                    continue
                base_node_definition = class_definitions[base_name]
                if (
                    base_name not in requested_symbols
                    and _is_placeholder_class(base_node_definition)
                ):
                    flagged_api_bases.add(base_name)
                    results.append(_quality_result(
                        False,
                        path,
                        f"local_placeholder_api_base:{base_name}",
                        (
                            f"Class `{base_name}` looks like a local placeholder API base; "
                            "prefer importing the canonical implementation instead of defining a stub."
                        ),
                    ))
        if file_requirements["needs_signal_connect"]:
            has_connect_statements = any(connects for connects in class_connects.values())
            if not has_connect_statements:
                results.append(_quality_result(
                    False,
                    path,
                    "signal_connect_present",
                    "Prompt requests UI signal wiring but no `.connect(...)` calls were found in the generated class code.",
                ))
            if module_level_connects:
                results.append(_quality_result(
                    False,
                    path,
                    "signal_connect_scope",
                    "Signal connections must be configured inside class construction paths, not at module scope.",
                ))
            for class_name, handlers in class_connected_self_handlers.items():
                missing_handlers = sorted(
                    handler
                    for handler in handlers
                    if handler not in class_methods_by_class.get(class_name, set())
                )
                results.append(_quality_result(
                    not missing_handlers,
                    path,
                    f"signal_connect_method:{class_name}",
                    (
                        f"All signal handlers for {class_name} resolve to existing methods."
                        if not missing_handlers
                    else f"{class_name} has missing signal handler methods: "
                    + ", ".join(missing_handlers)
                ),
                ))
                for _, handler in class_signal_targets.get(class_name, []):
                    if not handler:
                        continue
                    handler_node = class_method_nodes.get(class_name, {}).get(handler)
                    if handler_node and _is_placeholder_callable(handler_node):
                        results.append(_quality_result(
                            False,
                            path,
                            f"ui_signal_handler_placeholder:{handler}",
                            f"Signal handler `{handler}` in {class_name} is a placeholder method and never implemented.",
                        ))
            if file_signal_handlers:
                connected_handlers = {
                    handler
                    for pairs in class_signal_targets.values()
                    for _, handler in pairs
                    if handler
                }
                for handler in sorted(file_signal_handlers):
                    if handler not in connected_handlers:
                        results.append(_quality_result(
                            False,
                            path,
                            f"ui_signal_handler_missing:{handler}",
                            f"Prompt requests a signal handler `{handler}`, but no `.connect(...)` targets it.",
                        ))
            for class_name, connected_methods in class_connecting_methods.items():
                init_reachable = set(init_calls.get(class_name, set()))
                worklist = list(init_reachable)
                seen = set(init_reachable)
                while worklist:
                    method = worklist.pop(0)
                    for callee in class_method_calls.get(class_name, {}).get(method, set()):
                        if callee in seen:
                            continue
                        seen.add(callee)
                        worklist.append(callee)
                missing_constructors = sorted(
                    method
                    for method in connected_methods
                    if method != "__init__" and method not in seen
                )
                if connected_methods:
                    results.append(_quality_result(
                        not missing_constructors,
                        path,
                        f"signal_connect_in_init:{class_name}",
                        (
                            f"Signal connection setup methods in {class_name} are reachable from class construction."
                            if not missing_constructors
                            else f"{class_name} has connection setup methods not reachable from __init__: "
                            + ", ".join(missing_constructors)
                        ),
                    ))
        if file_widget_requirements:
            imported_names = _imported_name_bindings(after_tree)
            top_level_names = {
                node.name
                for node in after_tree.body
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            }
            for widget_name, widget_kind in file_widget_requirements:
                owning_classes = sorted(
                    class_name
                    for class_name, widgets in class_widget_defs.items()
                    if widget_name in widgets
                )
                if not owning_classes:
                    results.append(_quality_result(
                        False,
                        path,
                        f"ui_widget_declared:{widget_name}",
                        f"Prompt requests `{widget_name}`, but no class assigns `self.{widget_name}`.",
                    ))
                    continue
                class_name = owning_classes[0]
                ctor_name = class_widget_ctors.get(class_name, {}).get(widget_name)
                if not ctor_name:
                    results.append(_quality_result(
                        False,
                        path,
                        f"ui_widget_constructor:{widget_name}",
                        f"Prompt requests `{widget_name}`, but `{class_name}` assigns it without a constructor call.",
                    ))
                else:
                    expected_ctors = _widget_expected_constructors(widget_kind)
                    ctor_name_tail = _widget_ctor_base_name(ctor_name)
                    if expected_ctors and ctor_name_tail not in expected_ctors:
                        results.append(_quality_result(
                            False,
                            path,
                            f"ui_widget_constructor:{widget_name}:kind",
                            (
                                f"{widget_name} uses `{ctor_name}`, expected a widget constructor for a {widget_kind} widget "
                                f"like {', '.join(sorted(expected_ctors))}."
                            ),
                        ))
                    if "*" not in imported_names and not _widget_ctor_is_imported(
                        ctor_name,
                        imported_names,
                        top_level_names,
                    ):
                        results.append(_quality_result(
                            False,
                            path,
                            f"ui_widget_import:{widget_name}",
                            f"Add explicit import for `{ctor_name}` used by `{widget_name}`.",
                        ))
                if widget_kind == "button":
                    button_links = [
                        (widget, handler)
                        for widget, handler in class_signal_targets.get(class_name, [])
                        if widget == widget_name
                    ]
                    if not button_links:
                        results.append(_quality_result(
                            False,
                            path,
                            f"ui_widget_connected:{widget_name}",
                            (
                                f"`{widget_name}` has no signal wiring for `{class_name}`. "
                                "Connect it during construction using a class method handler."
                            ),
                        ))
                    else:
                        handlers = sorted(
                            handler
                            for _, handler in button_links
                            if handler
                        )
                        if handlers:
                            missing = sorted(
                                handler
                                for handler in handlers
                                if handler not in class_methods_by_class.get(class_name, set())
                            )
                            results.append(_quality_result(
                                not missing,
                                path,
                                f"ui_widget_connected:{widget_name}:method_exists",
                                (
                                    f"{widget_name} is connected to existing methods on {class_name}."
                                    if not missing
                                    else f"{widget_name} connects to missing methods: "
                                    + ", ".join(missing)
                                ),
                            ))
                        else:
                            results.append(_quality_result(
                                False,
                                path,
                                f"ui_widget_connected:{widget_name}:method_exists",
                                f"{widget_name} is connected to non-method callables; use a class handler.",
                            ))
                expected_accessor = _expected_widget_accessor(widget_name, widget_kind)
                active_methods = class_active_methods.get(class_name, {"__init__"})
                handler_reads_widget = False
                output_widget = (
                    widget_name.endswith(("_label", "_preview", "_output"))
                    or bool(
                        re.search(
                            rf"\bread[- ]only\b[^.!?\n]{{0,100}}"
                            rf"\b{re.escape(widget_name)}\b"
                            rf"|\b{re.escape(widget_name)}\b[^.!?\n]{{0,100}}"
                            r"\bread[- ]only\b",
                            request_prompt,
                            flags=re.IGNORECASE,
                        )
                    )
                )
                for method_name, method_node in class_method_nodes.get(class_name, {}).items():
                    if method_name not in active_methods and method_name != "__init__":
                        continue
                    if (
                        output_widget
                        and method_name != "__init__"
                        and _method_updates_widget(method_node, widget_name)
                    ) or _method_uses_widget_access(
                        method_node,
                        widget_name,
                        expected_accessor,
                    ):
                        handler_reads_widget = True
                        break
                results.append(_quality_result(
                    handler_reads_widget if widget_kind != "button" else True,
                    path,
                    f"ui_widget_used:{widget_name}",
                    (
                        f"{widget_name} is consumed by construction-reachable handlers."
                        if (handler_reads_widget or widget_kind == "button")
                        else (
                            f"{widget_name} is never read in connected/constructing handlers. "
                            f"Use `self.{widget_name}` values in a handler."
                        )
                    ),
                ))
        if (
            not _is_test_path(path)
            and inferred_requirements["needs_factory_create_asset"]
            and unreal_referenced
            and not _has_factory_argument_call(after_tree)
        ):
            create_asset_owners: list[str] = []
            for top_level in after_tree.body:
                if isinstance(
                    top_level,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ) and any(
                    isinstance(call.func, ast.Attribute)
                    and call.func.attr == "create_asset"
                    for call in ast.walk(top_level)
                    if isinstance(call, ast.Call)
                ):
                    create_asset_owners.append(top_level.name)
                elif isinstance(top_level, ast.ClassDef):
                    create_asset_owners.extend(
                        f"{top_level.name}.{method.name}"
                        for method in top_level.body
                        if isinstance(
                            method,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and any(
                            isinstance(call.func, ast.Attribute)
                            and call.func.attr == "create_asset"
                            for call in ast.walk(method)
                            if isinstance(call, ast.Call)
                        )
                    )
            owner_marker = (
                f"[scope:callable][owner:{create_asset_owners[0]}] "
                if len(create_asset_owners) == 1
                else "[scope:module] "
            )
            results.append(_quality_result(
                False,
                path,
                "create_asset_factory",
                owner_marker
                + "Prompt asks for Unreal asset creation via create_asset; "
                "include the verified factory argument in the exact indexed "
                "create_asset signature.",
            ))
        screen_color_picker_requested = bool(
            re.search(r"\b(?:pick|sample|capture|eyedropper)\b", request_prompt, re.I)
            and re.search(r"\bcolou?r\b", request_prompt, re.I)
            and re.search(
                r"\b(?:anywhere|any point|outside|desktop|screen)\b",
                request_prompt,
                re.I,
            )
        )
        if screen_color_picker_requested and not Path(path).name.startswith("test_"):
            rendered_source = ast.unparse(after_tree)
            captures_desktop = bool(
                re.search(r"\.grabWindow\s*\(\s*0\s*\)", rendered_source)
                or re.search(r"\.grab_window\s*\(\s*0\s*\)", rendered_source)
            )
            samples_pixel = bool(
                re.search(r"\.(?:pixelColor|pixel_color|pixel)\s*\(", rendered_source)
            )
            interactive_pick = bool(
                re.search(
                    r"\b(?:mousePressEvent|mouseReleaseEvent|eventFilter)\b",
                    rendered_source,
                )
            )
            event_filter_hooked = not re.search(
                r"\bdef\s+eventFilter\s*\(",
                rendered_source,
            ) or bool(
                re.search(r"\.installEventFilter\s*\(", rendered_source)
            )
            global_pick_surface = bool(
                re.search(
                    r"\b(?:showFullScreen|show_full_screen|FullScreen|"
                    r"grabMouse|grab_mouse|virtualGeometry|virtual_geometry)\b",
                    rendered_source,
                )
            )
            crosshair_cursor = bool(
                re.search(r"\b(?:CrossCursor|setCursor|set_cursor)\b", rendered_source)
            )
            capture_method_safety: list[bool] = []
            activation_surface_ready = False
            click_uses_global_position = False
            saves_previous_color = False
            restores_previous_color = False
            activation_owner_names: set[str] = set()
            capture_owner_names: set[str] = set()
            event_owner_names: set[str] = set()
            click_owner_names: set[str] = set()
            cancellation_owner_names: set[str] = set()
            timer_owner_names: set[str] = set()
            activation_signal_owner_names: set[str] = set()
            for class_node in [
                node for node in after_tree.body if isinstance(node, ast.ClassDef)
            ]:
                method_map = {
                    method.name: method
                    for method in class_node.body
                    if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                for call in ast.walk(class_node):
                    if (
                        not isinstance(call, ast.Call)
                        or not isinstance(call.func, ast.Attribute)
                        or call.func.attr != "connect"
                        or not isinstance(call.func.value, ast.Attribute)
                        or not call.args
                        or not isinstance(call.args[0], ast.Attribute)
                        or not isinstance(call.args[0].value, ast.Name)
                        or call.args[0].value.id != "self"
                    ):
                        continue
                    qualified_owner = (
                        f"{class_node.name}.{call.args[0].attr}"
                    )
                    signal_name = call.func.value.attr
                    if signal_name == "timeout":
                        timer_owner_names.add(qualified_owner)
                    elif signal_name in {
                        "clicked",
                        "pressed",
                        "released",
                        "triggered",
                    }:
                        activation_signal_owner_names.add(qualified_owner)
                connected_handlers = {
                    handler
                    for _widget, handler in class_signal_targets.get(
                        class_node.name,
                        [],
                    )
                    if handler
                }
                activation_methods = {
                    owner.split(".", 1)[1]
                    for owner in activation_signal_owner_names
                    if owner.startswith(class_node.name + ".")
                } or set(connected_handlers)
                pending_methods = list(activation_methods)
                while pending_methods:
                    method_name = pending_methods.pop()
                    method = method_map.get(method_name)
                    if method is None:
                        continue
                    for call in ast.walk(method):
                        if (
                            isinstance(call, ast.Call)
                            and isinstance(call.func, ast.Attribute)
                            and isinstance(call.func.value, ast.Name)
                            and call.func.value.id == "self"
                            and call.func.attr in method_map
                            and call.func.attr not in activation_methods
                        ):
                            activation_methods.add(call.func.attr)
                            pending_methods.append(call.func.attr)
                activation_owner_names.update(
                    f"{class_node.name}.{method_name}"
                    for method_name in activation_methods
                    if method_name in method_map
                )
                activation_surface_ready = activation_surface_ready or any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {
                        "show",
                        "showFullScreen",
                        "show_full_screen",
                    }
                    and (
                        "overlay" in ast.unparse(call.func.value).casefold()
                        or "surface" in ast.unparse(call.func.value).casefold()
                    )
                    for method_name in activation_methods
                    for method in [method_map.get(method_name)]
                    if method is not None
                    for call in ast.walk(method)
                )
                event_methods = [
                    method
                    for name, method in method_map.items()
                    if name in {
                        "eventFilter",
                        "mousePressEvent",
                        "mouseReleaseEvent",
                        "keyPressEvent",
                        "keyReleaseEvent",
                    }
                ]
                event_owner_names.update(
                    f"{class_node.name}.{method.name}"
                    for method in event_methods
                )
                click_owner_names.update(
                    f"{class_node.name}.{method.name}"
                    for method in event_methods
                    if re.search(
                        r"\bLeftButton\b",
                        ast.unparse(method),
                    )
                )
                cancellation_owner_names.update(
                    f"{class_node.name}.{method.name}"
                    for method in event_methods
                    if re.search(
                        r"\b(?:Key_Escape|Key\.Escape)\b",
                        ast.unparse(method),
                    )
                )
                click_uses_global_position = click_uses_global_position or any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {
                        "globalPosition",
                        "globalPos",
                    }
                    for method in event_methods
                    for call in ast.walk(method)
                )
                saves_previous_color = saves_previous_color or any(
                    isinstance(node, ast.Assign)
                    and any(
                        isinstance(target, ast.Attribute)
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "self"
                        and any(
                            marker in target.attr.casefold()
                            for marker in ("previous", "prior", "original")
                        )
                        for target in node.targets
                    )
                    and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute)
                    and node.value.func.attr in {
                        "text",
                        "currentText",
                        "value",
                    }
                    for node in ast.walk(class_node)
                )
                restores_previous_color = restores_previous_color or any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr in {
                        "setText",
                        "setCurrentText",
                        "setValue",
                    }
                    and any(
                        isinstance(argument, ast.Attribute)
                        and isinstance(argument.value, ast.Name)
                        and argument.value.id == "self"
                        and any(
                            marker in argument.attr.casefold()
                            for marker in ("previous", "prior", "original")
                        )
                        for argument in call.args
                    )
                    for method in event_methods
                    for call in ast.walk(method)
                )
                for method in [
                    node
                    for node in class_node.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                ]:
                    calls = [
                        call
                        for call in ast.walk(method)
                        if isinstance(call, ast.Call)
                        and isinstance(call.func, ast.Attribute)
                    ]
                    grab_lines = [
                        call.lineno
                        for call in calls
                        if call.func.attr in {"grabWindow", "grab_window"}
                    ]
                    if not grab_lines:
                        continue
                    capture_owner_names.add(
                        f"{class_node.name}.{method.name}"
                    )
                    hide_lines = [
                        call.lineno
                        for call in calls
                        if call.func.attr in {
                            "hide",
                            "setVisible",
                            "set_visible",
                            "close",
                            "hide_overlay",
                        }
                        and (
                            "overlay" in ast.unparse(call.func.value).casefold()
                            or "surface" in ast.unparse(call.func.value).casefold()
                            or "overlay" in call.func.attr.casefold()
                        )
                    ]
                    flush_lines = [
                        call.lineno
                        for call in calls
                        if call.func.attr in {"processEvents", "process_events"}
                    ]
                    show_lines = [
                        call.lineno
                        for call in calls
                        if call.func.attr in {
                            "show",
                            "showFullScreen",
                            "show_full_screen",
                        }
                        and (
                            "overlay" in ast.unparse(call.func.value).casefold()
                            or "surface" in ast.unparse(call.func.value).casefold()
                            or "overlay" in call.func.attr.casefold()
                        )
                    ]
                    first_grab = min(grab_lines)
                    capture_method_safety.append(
                        (
                            any(line < first_grab for line in hide_lines)
                            and any(line < first_grab for line in flush_lines)
                        )
                        or any(first_grab < line for line in show_lines)
                    )
            avoids_overlay_capture = bool(capture_method_safety) and all(
                capture_method_safety
            )
            cancellation_restore_requested = bool(
                re.search(
                    r"\b(?:cancel|escape)\b[^.!?\n]{0,120}\brestor"
                    r"|\brestor[^.!?\n]{0,120}\b(?:cancel|escape)\b",
                    request_prompt,
                    flags=re.IGNORECASE,
                )
            )
            cancellation_state_valid = (
                not cancellation_restore_requested
                or (saves_previous_color and restores_previous_color)
            )
            default_screen_owners = (
                activation_owner_names
                or event_owner_names
                or capture_owner_names
            )
            screen_behavior_checks = (
                (
                    captures_desktop,
                    "capture the desktop with QScreen.grabWindow(0)",
                    capture_owner_names or timer_owner_names,
                ),
                (
                    samples_pixel,
                    "read a pixel from the captured image",
                    capture_owner_names or timer_owner_names,
                ),
                (
                    interactive_pick,
                    "handle mouse input while eyedropper mode is active",
                    event_owner_names,
                ),
                (
                    crosshair_cursor,
                    "show a crosshair cursor",
                    activation_owner_names or default_screen_owners,
                ),
                (
                    global_pick_surface,
                    "provide a screen-wide pick surface or global input",
                    activation_owner_names or default_screen_owners,
                ),
                (
                    avoids_overlay_capture,
                    "hide the actual overlay and flush events before capture",
                    capture_owner_names or timer_owner_names,
                ),
                (
                    event_filter_hooked,
                    "install the declared event filter",
                    activation_owner_names or event_owner_names,
                ),
                (
                    activation_surface_ready,
                    "show the pick surface from the connected activation path",
                    activation_owner_names or default_screen_owners,
                ),
                (
                    click_uses_global_position,
                    "sample the exact left-click global position",
                    click_owner_names,
                ),
                (
                    cancellation_state_valid,
                    "save and restore the pre-pick color on cancellation",
                    cancellation_owner_names,
                ),
            )
            requires_class_owned_repair = any(
                not passed and not owners
                for passed, _description, owners in screen_behavior_checks
            )
            missing_screen_behaviors = [
                description
                + "".join(
                    f" [owner:{owner}]"
                    for owner in sorted(owners)
                )
                for passed, description, owners in screen_behavior_checks
                if not passed
            ]
            results.append(_quality_result(
                captures_desktop
                and samples_pixel
                and interactive_pick
                and crosshair_cursor
                and global_pick_surface
                and avoids_overlay_capture
                and event_filter_hooked
                and activation_surface_ready
                and click_uses_global_position
                and cancellation_state_valid,
                path,
                "screen_color_sampling",
                (
                    "Screen color picker provides a global/full-screen pick surface, "
                    "uses a crosshair, avoids capturing its own overlay, captures a "
                    "desktop QScreen, and samples the user-selected pixel."
                    if captures_desktop
                    and samples_pixel
                    and interactive_pick
                    and global_pick_surface
                    and crosshair_cursor
                    and avoids_overlay_capture
                    and event_filter_hooked
                    and activation_surface_ready
                    and click_uses_global_position
                    and cancellation_state_valid
                    else (
                        "Missing eyedropper behaviors: "
                        + "; ".join(missing_screen_behaviors)
                        + (
                            " [repair-scope:class]"
                            if requires_class_owned_repair
                            else ""
                        )
                        + ". A screen-wide color picker must use a real eyedropper interaction: "
                        "provide a full-screen/virtual-desktop pick surface (or verified "
                        "global input), use a crosshair, hide/process events before capture "
                        "or capture before showing the overlay, call QScreen.grabWindow(0), "
                        "obtain the clicked global position, and read the corresponding "
                        "image pixel, and install any declared eventFilter on the overlay. "
                        "Show the pick surface from the activation handler, hide that "
                        "surface rather than the dialog before capture, sample the exact "
                        "click global position when committing, and preserve/restore "
                        "the prior value when cancellation requires restoration. "
                        "A small ordinary window or QColorDialog alone does not pick from "
                        "anywhere on screen."
                    )
                ),
            ))
        invalid_api_contracts, unverifiable_api_contracts = _invalid_runtime_api_contracts(
            request_prompt,
            after_tree,
            project_root=project_root,
        )
        requested_runtime_apis = _infer_explicit_runtime_api_requests(request_prompt)
        generated_runtime_apis = _runtime_api_calls_in_tree(after_tree)
        missing_requested_runtime_apis = (
            []
            if _is_test_path(path)
            else sorted(
                requested
                for requested in requested_runtime_apis
                if not any(
                    generated == requested
                    or generated.startswith(requested + ".")
                    or requested.startswith(generated + ".")
                    for generated in package_generated_runtime_apis
                )
            )
        )
        results.append(_quality_result(
            not missing_requested_runtime_apis,
            path,
            "requested_runtime_api_coverage",
            "Explicitly requested runtime API call chains are used."
            if not missing_requested_runtime_apis
            else "Generated code replaced or omitted explicitly requested runtime API "
            "call chains: "
            + ", ".join(missing_requested_runtime_apis),
        ))
        if root_path is not None:
            try:
                current_module = ".".join(
                    Path(path).resolve().relative_to(root_path).with_suffix("").parts
                )
            except (OSError, ValueError):
                current_module = Path(path).stem
        else:
            current_module = Path(path).stem
        invalid_imported_calls, unresolved_imported_calls = _imported_call_api_contracts(
            after_tree,
            current_module=current_module,
            candidate_module_trees=candidate_module_trees,
            project_root=project_root,
        )
        results.append(_quality_result(
            not invalid_imported_calls,
            path,
            "imported_api_members",
            "Imported callable members resolve to real generated or installed API symbols."
            if not invalid_imported_calls
            else "Imported callable members do not exist: "
            + ", ".join(invalid_imported_calls),
        ))
        results.append(_quality_result(
            not unresolved_imported_calls,
            path,
            "imported_api_evidence",
            "Every imported call has resolvable API evidence."
            if not unresolved_imported_calls
            else "Capability gap: imported calls lack project, plugin, catalog, installed, "
            "or official API evidence: "
            + ", ".join(unresolved_imported_calls),
        ))
        if invalid_api_contracts:
            results.append(_quality_result(
                False,
                path,
                "api_contract",
                "Prompt requested explicit runtime APIs that are not present in "
                f"{path}: "
                + ", ".join(invalid_api_contracts),
            ))
        elif unverifiable_api_contracts:
            results.append(_quality_result(
                False,
                path,
                "api_contract",
                "Capability gap in "
                f"{path}: host runtime calls lack indexed, bridge, installed, "
                "or official API evidence: "
                + ", ".join(unverifiable_api_contracts),
            ))
        if not _is_test_path(path):
            explicit_contract_targets = set(re.findall(
                r"\b(?:type hints?|annotations?|docstrings?)\b[^.!?\n]{0,120}"
                r"\b(?:on|for)\s+([A-Za-z_][A-Za-z0-9_.]*)\b",
                request_prompt,
                flags=re.IGNORECASE,
            ))
            docstring_scope = (
                changed_public_definitions
                if "docstring" in request_prompt.lower()
                else introduced
            )
            if explicit_contract_targets:
                docstring_scope = {
                    name: node for name, node in docstring_scope.items()
                    if name in explicit_contract_targets or name in introduced
                }
            missing_docs = sorted(
                name for name, node in docstring_scope.items()
                if not ast.get_docstring(node)
            )
            results.append(_quality_result(
                not missing_docs,
                path,
                "public_docstrings",
                "New public callables have docstrings."
                if not missing_docs
                else "New public callables need useful docstrings: " + ", ".join(missing_docs),
            ))
            docstring_contract_issues = sorted(
                issue
                for name, node in docstring_scope.items()
                if ast.get_docstring(node)
                for issue in _generated_docstring_contract_issues(name, node,
                    require_return_field=requires_structured_return_field(request_prompt))
            )
            results.append(_quality_result(
                not docstring_contract_issues,
                path,
                "public_docstring_contract",
                "New public callable docstrings describe behavior, parameters, and returned values."
                if not docstring_contract_issues
                else "Requested useful docstrings are too vague: "
                + "; ".join(docstring_contract_issues),
            ))
            placeholder_names = sorted(
                name for name in introduced
                if name.rsplit(".", 1)[-1].lower() in _PLACEHOLDER_PUBLIC_NAMES
            )
            results.append(_quality_result(
                not placeholder_names,
                path,
                "clear_names",
                "New public callable names are domain-specific."
                if not placeholder_names
                else "Replace placeholder public names: " + ", ".join(placeholder_names),
            ))
            placeholder_callables = sorted(
                name
                for name, node in introduced.items()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and any(
                    isinstance(statement, ast.Pass)
                    or (
                        isinstance(statement, ast.Expr)
                        and isinstance(statement.value, ast.Constant)
                        and statement.value.value is Ellipsis
                    )
                    for statement in node.body
                )
            )
            results.append(_quality_result(
                not placeholder_callables,
                path,
                "placeholder_callables",
                "Generated production callables have substantive bodies."
                if not placeholder_callables
                else "Generated production callables are placeholders: "
                + ", ".join(placeholder_callables),
            ))
            if "docstring" in request_prompt.lower():
                undocumented = sorted(
                    name for name, node in docstring_scope.items()
                    if not ast.get_docstring(node)
                )
                results.append(_quality_result(
                    not undocumented,
                    path,
                    "requested_docstrings",
                    "Requested public callable docstrings are present."
                    if not undocumented
                    else "Requested docstrings are missing: " + ", ".join(undocumented),
                ))
            # ``object`` can be the sound public type at an opaque JSON or
            # native-host boundary. A request for useful hints requires a
            # complete annotated signature, but only an explicit concrete
            # type request forbids that deliberate opaque type.
            concrete_type_request = _request_requires_concrete_public_annotations(
                request_prompt
            )
            # Check generated and edited owners. Existing annotation debt is
            # relevant only for a request to change annotations themselves.
            annotation_targets = None
            if explicit_contract_targets:
                annotation_targets = explicit_contract_targets | set(introduced)
            elif before_owners and not re.search(r"\b(?:annotations?|type hints?|typing)\b", request_prompt, re.I):
                annotation_targets = set()
                for name, node in after_owners.items():
                    if name in before_owners and ast.dump(node) == ast.dump(before_owners[name]):
                        continue
                    annotation_targets.add(name)
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        annotation_targets.update(n.name for n in ast.walk(node) if n is not node
                                                  and isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
            incomplete_type_hints = _incomplete_generated_type_hints(
                after_tree,
                reject_public_object=concrete_type_request,
                only_names=annotation_targets,
            )
            results.append(_quality_result(
                not incomplete_type_hints,
                path,
                "complete_type_hints",
                "Every generated callable has complete, valid type hints."
                if not incomplete_type_hints
                else "Requested complete type hints are invalid or missing: "
                + ", ".join(incomplete_type_hints)
                + (
                    ". Public annotations must use concrete types, not object or Any."
                    if concrete_type_request else ""
                ),
            ))
            missing_bool_rejections = _missing_explicit_bool_rejections(
                after_tree,
                request_prompt,
            )
            results.append(_quality_result(
                not missing_bool_rejections,
                path,
                "explicit_bool_rejection",
                "Every explicitly invalid boolean input is rejected."
                if not missing_bool_rejections
                else "Explicitly invalid boolean inputs are not proven rejected in: "
                + ", ".join(missing_bool_rejections),
            ))
            unresolved_by_callable = _unresolved_generated_names_by_callable(after_tree)
            introduced_callable_ids = {
                id(node)
                for node in introduced.values()
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            unresolved = sorted({
                name
                for node_id, names in unresolved_by_callable.items()
                for name in names
                if node_id in introduced_callable_ids
            })
            unresolved = sorted({
                *unresolved,
                *_unresolved_module_scope_names(after_tree),
                *(
                    name
                    for name in _unresolved_generated_names(after_tree)
                    if name.split(".", 1)[0] not in _HOST_RUNTIME_MODULES
                ),
            })
            unresolved_owners = sorted(
                name
                for name, node in _callable_definition_map(after_tree).items()
                if id(node) in introduced_callable_ids and unresolved_by_callable.get(id(node))
            )
            results.append(_quality_result(
                not unresolved,
                path,
                "undefined_names",
                "Generated callables do not reference undefined Python names."
                if not unresolved
                else "Generated callables reference undefined names in "
                + ", ".join(unresolved_owners or ["<module>"])
                + ": "
                + ", ".join(unresolved),
            ))
            removed_identifiers, rename_pairs = _requested_identifier_contracts(request_prompt)
            remaining_removed = sorted(
                identifier
                for identifier in removed_identifiers
                if _tree_uses_identifier(after_tree, identifier)
                or any(isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and node.name==identifier for node in ast.walk(after_tree))
            )
            remaining_renamed = sorted(
                source_name
                for source_name, _target_name in rename_pairs
                if _tree_uses_identifier(after_tree, source_name)
            )
            results.append(_quality_result(
                not remaining_removed,
                path,
                "requested_identifier_removal",
                "Explicitly requested dead identifiers were removed."
                if not remaining_removed
                else "Requested removed identifiers remain: " + ", ".join(remaining_removed),
            ))
            results.append(_quality_result(
                not remaining_renamed,
                path,
                "requested_identifier_renames",
                "Explicitly requested identifier renames were completed."
                if not remaining_renamed
                else "Requested renamed identifiers remain: " + ", ".join(remaining_renamed),
            ))
            unrequested_public = sorted(
                name
                for name in introduced
                if (removed_identifiers or rename_pairs)
                and before_defs
                and name.rsplit(".", 1)[-1] not in requested_symbols
                and not re.search(
                    rf"\b{re.escape(name.rsplit('.', 1)[-1])}\b",
                    request_prompt,
                    flags=re.IGNORECASE,
                )
            )
            results.append(_quality_result(
                not unrequested_public,
                path,
                "public_scope",
                "No unrelated public callables were introduced."
                if not unrequested_public
                else "Unrequested public callables were introduced: " + ", ".join(unrequested_public),
            ))
        else:
            placeholder_tests = sorted(
                name
                for name, node in after_defs.items()
                if name.rsplit(".", 1)[-1].startswith("test_")
                and any(isinstance(child, ast.Pass) for child in ast.walk(node))
            )
            empty_test_classes = sorted(
                name
                for name, node in after_defs.items()
                if isinstance(node, ast.ClassDef)
                and (
                    node.name.startswith("Test")
                    or any(
                        ast.unparse(base).endswith("TestCase")
                        for base in node.bases
                    )
                )
                and not any(
                    isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and child.name.startswith("test_")
                    for child in node.body
                )
            )
            placeholder_tests.extend(empty_test_classes)
            placeholder_tests = sorted(set(placeholder_tests))
            results.append(_quality_result(
                not placeholder_tests,
                path,
                "placeholder_tests",
                "Focused tests contain substantive assertions."
                if not placeholder_tests
                else (
                    f"{path}:{placeholder_tests[0].split('.', 1)[0]}: "
                    "generated test owner has no substantive test methods: "
                    + ", ".join(placeholder_tests)
                ),
            ))
            proof_issues: list[str] = []
            proof_details: list[str] = []
            prompt_lower = request_prompt.lower()
            imported_modules = {
                node.module
                for node in after_tree.body
                if isinstance(node, ast.ImportFrom) and node.module
            }
            imported_modules.update(
                alias.name
                for node in after_tree.body
                if isinstance(node, ast.Import)
                for alias in node.names
            )
            generated_class_members = {
                class_node.name: {
                    child.name
                    for child in class_node.body
                    if isinstance(
                        child,
                        (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
                    )
                }
                for candidate_tree in candidate_module_trees.values()
                for class_node in candidate_tree.body
                if isinstance(class_node, ast.ClassDef)
            }
            for name, node in after_defs.items():
                test_name = name.rsplit(".", 1)[-1].lower()
                if not test_name.startswith("test_"):
                    continue
                assertion_names = {
                    child.func.attr
                    for child in ast.walk(node)
                    if isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                }
                has_direct_behavior_assertion = any(
                    isinstance(child, ast.Assert)
                    or (
                        isinstance(child, ast.Call)
                        and isinstance(child.func, ast.Attribute)
                        and (
                            child.func.attr.startswith("assert")
                            or child.func.attr == "raises"
                        )
                    )
                    for child in ast.walk(node)
                )
                if not has_direct_behavior_assertion:
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: executes behavior without a direct assertion or "
                        "expected-exception assertion in the test method"
                    )
                stored_names = {
                    child.id
                    for child in ast.walk(node)
                    if isinstance(child, ast.Name)
                    and isinstance(child.ctx, ast.Store)
                }
                loaded_names = {
                    child.id
                    for child in ast.walk(node)
                    if isinstance(child, ast.Name)
                    and isinstance(child.ctx, ast.Load)
                }
                unused_fixtures = sorted(
                    value
                    for value in stored_names - loaded_names
                    if value not in {"self", "cls"}
                    and not value.startswith("_")
                )
                if unused_fixtures:
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: fixture variables never consumed: "
                        + ", ".join(unused_fixtures)
                    )
                mocked_owner_methods = sorted({
                    str(child.args[1].value)
                    for child in ast.walk(node)
                    if isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Attribute)
                    and isinstance(child.func.value, ast.Name)
                    and child.func.value.id == "patch"
                    and child.func.attr == "object"
                    and len(child.args) >= 2
                    and isinstance(child.args[1], ast.Constant)
                    and isinstance(child.args[1].value, str)
                    and (
                        "_" + str(child.args[1].value).casefold() + "_"
                        in "_" + test_name + "_"
                    )
                })
                if mocked_owner_methods:
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: mocks production method under test: "
                        + ", ".join(mocked_owner_methods)
                    )
                invalid_object_patches: list[str] = []
                for child in ast.walk(node):
                    if not (
                        isinstance(child, ast.Call)
                        and isinstance(child.func, ast.Attribute)
                        and isinstance(child.func.value, ast.Name)
                        and child.func.value.id == "patch"
                        and child.func.attr == "object"
                        and len(child.args) >= 2
                        and isinstance(child.args[1], ast.Constant)
                        and isinstance(child.args[1].value, str)
                    ):
                        continue
                    target = child.args[0]
                    owner_name = (
                        target.attr
                        if isinstance(target, ast.Attribute)
                        else target.id
                        if isinstance(target, ast.Name)
                        else ""
                    )
                    member_name = str(child.args[1].value)
                    if (
                        owner_name in generated_class_members
                        and member_name
                        not in generated_class_members[owner_name]
                    ):
                        invalid_object_patches.append(
                            f"{owner_name}.{member_name}"
                        )
                if invalid_object_patches:
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: patch.object targets do not exist on generated "
                        "production owners: "
                        + ", ".join(sorted(set(invalid_object_patches)))
                    )
                command_fixtures = [
                    child
                    for child in ast.walk(node)
                    if isinstance(child, ast.Call)
                    and (
                        any(
                            keyword.arg == "command"
                            and isinstance(keyword.value, ast.Constant)
                            and isinstance(keyword.value.value, str)
                            for keyword in child.keywords
                        )
                        or (
                            isinstance(child.func, ast.Name)
                            and child.func.id.endswith(("JobSpec", "CommandSpec"))
                            and len(child.args) >= 2
                            and isinstance(child.args[1], ast.Constant)
                            and isinstance(child.args[1].value, str)
                        )
                    )
                ]
                has_process_mock = any(
                    isinstance(child, ast.Call)
                    and (
                        (
                            isinstance(child.func, ast.Name)
                            and child.func.id in {"patch", "patch.object", "AsyncMock"}
                        )
                        or (
                            isinstance(child.func, ast.Attribute)
                            and (
                                child.func.attr == "patch"
                                or (
                                    child.func.attr == "object"
                                    and isinstance(child.func.value, ast.Name)
                                    and child.func.value.id == "patch"
                                )
                            )
                        )
                    )
                    for child in ast.walk(node)
                ) or any(
                    isinstance(child, ast.With)
                    and "patch(" in ast.unparse(child)
                    for child in ast.walk(node)
                )
                if command_fixtures and not has_process_mock:
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: external command fixtures require a mocked or "
                        "injected process boundary"
                    )
                patch_targets = [
                    str(child.args[0].value)
                    for child in ast.walk(node)
                    if isinstance(child, ast.Call)
                    and child.args
                    and isinstance(child.args[0], ast.Constant)
                    and isinstance(child.args[0].value, str)
                    and (
                        (
                            isinstance(child.func, ast.Name)
                            and child.func.id == "patch"
                        )
                        or (
                            isinstance(child.func, ast.Attribute)
                            and child.func.attr == "patch"
                        )
                    )
                ]
                invalid_patch_targets = [
                    target
                    for target in patch_targets
                    if not _patch_target_exists(
                        target, candidate_module_trees, package_generated_runtime_apis, project_root,
                    )
                ]
                if invalid_patch_targets:
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: patch targets do not resolve to real generated or "
                        "installed API symbols: "
                        + ", ".join(invalid_patch_targets)
                    )
                query_terms = ("report", "find", "return", "list", "order")
                prompt_requires_error = bool(re.search(
                    r"\b(?:raise|raises|reject|error|exception)\b"
                    r"|\b[A-Z][A-Za-z0-9_]*(?:Error|Exception)\b",
                    request_prompt,
                    flags=re.IGNORECASE,
                ))
                if (
                    any(term in test_name for term in query_terms)
                    and "assertRaises" in assertion_names
                    and not prompt_requires_error
                ):
                    proof_issues.append(name)
                    proof_details.append(
                        f"{name}: query/report behavior is asserted only as an "
                        "exception even though the request does not require one"
                    )
                if (
                    "add with summary" in prompt_lower
                    and "summary" in test_name
                    and not assertion_names.intersection({"assertEqual", "assertDictEqual"})
                ):
                    proof_issues.append(name)
                if (
                    "dynamic default path" in prompt_lower
                    and "dynamic" in test_name
                    and "path" in test_name
                    and not any(
                        isinstance(child, ast.Attribute) and child.attr == "expanduser"
                        for child in ast.walk(node)
                    )
                ):
                    proof_issues.append(name)
            proof_issues = sorted(set(proof_issues))
            results.append(_quality_result(
                not proof_issues,
                path,
                "behavioral_test_proof",
                "Focused tests prove the named requested behavior."
                if not proof_issues
                else "Generated test methods need stronger behavioral proof: "
                + ", ".join(proof_issues)
                + (
                    "; " + " | ".join(proof_details)
                    if proof_details
                    else ""
                ),
            ))
            unresolved = _unresolved_generated_names(after_tree)
            unresolved = {
                name
                for name in unresolved
                if name.split(".", 1)[0] not in _HOST_RUNTIME_MODULES
            }
            unresolved_by_callable = _unresolved_generated_names_by_callable(after_tree)
            unresolved_owners = sorted(
                name
                for name, node in _callable_definition_map(after_tree).items()
                if {
                    value
                    for value in unresolved_by_callable.get(id(node), set())
                    if value.split(".", 1)[0] not in _HOST_RUNTIME_MODULES
                }
            )
            results.append(_quality_result(
                not unresolved,
                path,
                "undefined_test_names",
                "Generated tests do not reference undefined Python names."
                if not unresolved
                else "Generated callables reference undefined names in "
                + ", ".join(unresolved_owners or ["<module>"])
                + ": "
                + ", ".join(unresolved),
            ))

        before_imports = _import_specs(before_tree)
        new_imports = [spec for spec in _import_specs(after_tree) if spec not in before_imports]
        if not new_imports:
            results.append(_quality_result(True, path, "imports", "No unresolved new imports were introduced."))
        for module, level, imported_name in new_imports:
            if _is_self_import(path, module, level, project_root=project_root):
                label = "." * level + module
                results.append(_quality_result(
                    False,
                    path,
                    f"import:{label}",
                    f"A module cannot import its requested implementation from itself: {label}.",
                ))
                continue
            ok, detail = _resolve_import_spec(
                path,
                module,
                level,
                imported_name,
                project_root=project_root,
                candidate_sources=candidate_sources,
            )
            label = "." * level + module
            if imported_name and imported_name != "*":
                label += f".{imported_name}"
            results.append(_quality_result(ok, path, f"import:{label}", detail))

        missing_requested_symbols = sorted(requested_symbols - available_public_symbols)
        if requested_symbols:
            results.append({
                "ok": not missing_requested_symbols,
                "path": "",
                "check": "requested_symbols",
                "command": "candidate:requested_symbols",
                "message": (
                    "Every explicitly requested public symbol exists in the candidate."
                    if not missing_requested_symbols
                    else "Candidate did not implement requested public symbols: "
                    + ", ".join(missing_requested_symbols)
                ),
            })

        if _requires_behavior_test(request_prompt):
            disposable_harness_required = bool(re.search(
                r"\bvalidation\s+artifacts?\s+(?:must\s+be\s+)?temporary\b"
                r"|\b(?:do\s+not|don't|without|no)\s+"
                r"(?:(?:create|add|generate|write|include|produce|use)\s+)?"
                r"(?:any\s+|new\s+|project\s+)*"
                r"(?:test\s+files?|tests?)\b",
                request_prompt,
                flags=re.IGNORECASE,
            )) or behavioral_proof_deferred
            standalone_owner = (
                standalone_entrypoint_symbols[0]
                if standalone_entrypoint_symbols
                else ""
            )
            behavior_failure = (
                f"[scope:module][owner:{standalone_owner}] The explicitly requested "
                f"standalone behavior-proof contract is incomplete: require a "
                f"module-level {standalone_owner}() with assertions and a __main__ "
                "block that calls it."
                if explicit_single_file_scope and standalone_owner
                else "[scope:package] Behavior-changing work requires a focused test file "
                "with automated behavioral proof before preview approval."
            )
            results.append({
                "ok": changed_test or disposable_harness_required,
                "path": "",
                "check": "behavior_tests",
                "requires_test_run": bool(changed_test),
                "command": "focused behavior test required",
                "message": (
                    "The candidate includes focused automated test changes for the requested behavior."
                    if changed_test
                    else (
                        "Focused behavioral proof is deferred to the required "
                        "disposable validation harness and may not be returned as "
                        "a project artifact."
                    )
                    if disposable_harness_required
                    else behavior_failure
                ),
            })
        static_failures = [
            result
            for result in results
            if not result.get("ok")
        ]
        is_final_candidate = (
            str(path.resolve()) == final_candidate_path
        )
        if changed_test and is_final_candidate and not static_failures:
            disposable_started = time.perf_counter()
            disposable_results = _validate_candidate_changes_in_disposable_workspace(
                changes,
                project_root=project_root,
                request_prompt=request_prompt,
                allowed_external_paths=allowed_external_paths,
            )
            disposable_elapsed_ms += (
                time.perf_counter() - disposable_started
            ) * 1000.0
            results.extend(disposable_results)
    total_elapsed_ms = (time.perf_counter() - validation_started) * 1000.0
    results.append({
        "ok": True,
        "path": "",
        "check": "validation_timing",
        "command": "candidate:validation_timing",
        "message": (
            f"Validation timing: static={max(0.0, total_elapsed_ms - disposable_elapsed_ms):.0f}ms, "
            f"disposable={disposable_elapsed_ms:.0f}ms, total={total_elapsed_ms:.0f}ms."
        ),
    })
    return results
