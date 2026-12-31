"""Validate module dependencies and locate failing symbols."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.source.imports import (
    _import_specs,
    _local_module_path,
    _resolve_import_spec,
)
from tech_connector.services.project_edit.validation.requirements import _tree_uses_identifier


def validate_project_edit_generated_module_graph(
    source: str,
    *,
    path: str,
    project_root: str,
    generated_files: list[tuple[str, str, str]],
    declared_dependencies: list[str] | None = None,
) -> list[str]:
    """Validate imports against completed generated files and declared manifest edges."""

    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        return [f"Generated module graph could not parse {Path(path).name}: {exc}"]

    target_path = Path(path).resolve()
    candidate_sources = {
        str(Path(file_path).resolve()): generated_source
        for file_path, _original, generated_source in generated_files
    }
    candidate_sources[str(target_path)] = source
    declared = {
        str((Path(project_root) / dependency).resolve())
        for dependency in declared_dependencies or []
    }
    errors: list[str] = []
    if not _is_test_path(target_path):
        current_classes = {
            node.name
            for node in tree.body
            if isinstance(node, ast.ClassDef) and not node.name.startswith("_")
        }
        for dependency_path, dependency_source in candidate_sources.items():
            if dependency_path == str(target_path):
                continue
            try:
                dependency_tree = ast.parse(dependency_source, filename=dependency_path)
            except SyntaxError:
                continue
            dependency_classes = {
                node.name
                for node in dependency_tree.body
                if isinstance(node, ast.ClassDef) and not node.name.startswith("_")
            }
            duplicate_classes = sorted(current_classes.intersection(dependency_classes))
            if duplicate_classes:
                errors.append(
                    f"Generated module duplicates dependency-owned public type "
                    f"({Path(path).name} -> {Path(dependency_path).name}): "
                    f"{', '.join(duplicate_classes)}. Import and reuse the canonical type."
                )
    for module, level, imported_name in _import_specs(tree):
        ok, detail = _resolve_import_spec(
            target_path,
            module,
            level,
            imported_name,
            project_root=project_root,
            candidate_sources=candidate_sources,
        )
        if not ok:
            errors.append(detail)
            continue
        local_path = _local_module_path(
            target_path,
            module,
            level,
            project_root=project_root,
            candidate_paths=set(candidate_sources),
        )
        if (
            local_path is not None
            and local_path.resolve() != target_path
            and str(local_path.resolve()) in candidate_sources
            and str(local_path.resolve()) not in declared
        ):
            errors.append(
                f"Generated import is missing its manifest dependency edge "
                f"({Path(path).name} -> {local_path.name})."
            )
    return list(dict.fromkeys(errors))


def resolve_project_edit_failure_symbol(
    generated_files: list[tuple[str, str, str]],
    validation_errors: list[str],
    *,
    deprioritized_symbols: set[str] | None = None,
) -> dict[str, str]:
    """Resolve the smallest generated callable implicated by a validation traceback."""

    failure_text = "\n".join(str(item) for item in validation_errors)
    deprioritized = set(deprioritized_symbols or ())
    if any(
        marker in failure_text.lower()
        for marker in (
            "new import could not be resolved",
            "missing its manifest dependency edge",
            "project-local import does not expose",
            "executes behavior at import time",
        )
    ):
        return {}
    placeholder_tests: list[str] = []
    for group in re.findall(
        r"Generated test methods (?:are placeholders|need stronger behavioral proof):\s*"
        r"([A-Za-z0-9_., ]+)",
        failure_text,
    ):
        placeholder_tests.extend(
            item.rsplit(".", 1)[-1].strip()
            for item in group.split(",")
            if item.strip()
        )
    placeholder_callables: list[str] = []
    for group in re.findall(
        r"Generated production callables are placeholders:\s*([A-Za-z0-9_., ]+)",
        failure_text,
    ):
        placeholder_callables.extend(
            item.strip() for item in group.split(",") if item.strip()
        )
    failing_tests = list(dict.fromkeys(
        placeholder_tests
        + re.findall(r"(?:ERROR|FAIL):\s+(test_[A-Za-z0-9_]+)", failure_text)
    ))
    if re.search(r"\bin setUp\b", failure_text):
        for path_text, _original, source in generated_files:
            if not _is_test_path(Path(path_text)) or Path(path_text).name not in failure_text:
                continue
            try:
                tree = ast.parse(source, filename=path_text)
            except SyntaxError:
                continue
            for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
                setup = next(
                    (
                        node for node in class_node.body
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == "setUp"
                    ),
                    None,
                )
                symbol = f"{class_node.name}.setUp"
                if setup is not None and symbol not in deprioritized:
                    return {
                        "path": path_text,
                        "symbol": symbol,
                        "source": ast.get_source_segment(source, setup) or "",
                    }
    if len(placeholder_tests) > 3:
        return {}
    for path_text, _original, source in generated_files:
        if _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        for target_symbol in placeholder_callables:
            parts = target_symbol.split(".")
            if len(parts) == 2:
                owner = next(
                    (
                        node
                        for node in tree.body
                        if isinstance(node, ast.ClassDef) and node.name == parts[0]
                    ),
                    None,
                )
                node = next(
                    (
                        child
                        for child in (owner.body if owner is not None else [])
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == parts[1]
                    ),
                    None,
                )
            else:
                node = next(
                    (
                        child
                        for child in tree.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == parts[-1]
                    ),
                    None,
                )
            if node is not None and target_symbol not in deprioritized:
                return {
                    "path": path_text,
                    "symbol": target_symbol,
                    "source": ast.get_source_segment(source, node) or "",
                }
    for path_text, _original, source in generated_files:
        if not _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        ordered_placeholders = sorted(
            placeholder_tests,
            key=lambda name: any(symbol.endswith(f".{name}") for symbol in deprioritized),
        )
        fresh_placeholders = [
            name for name in ordered_placeholders
            if not any(symbol.endswith(f".{name}") for symbol in deprioritized)
        ]
        for failing_test in fresh_placeholders:
            for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
                node = next(
                    (
                        child for child in class_node.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == failing_test
                    ),
                    None,
                )
                if node is not None:
                    return {
                        "path": path_text,
                        "symbol": f"{class_node.name}.{node.name}",
                        "source": ast.get_source_segment(source, node) or "",
                    }
    undefined_symbols = [
        item.strip()
        for group in re.findall(
            r"Generated callables reference undefined names in ([A-Za-z0-9_., ]+):",
            failure_text,
        )
        for item in group.split(",")
        if item.strip()
    ]
    contract_identifiers = [
        identifier.strip()
        for group in re.findall(
            r"Requested (?:removed|renamed) identifiers remain:\s*([A-Za-z0-9_., ]+)",
            failure_text,
        )
        for identifier in group.split(",")
        if identifier.strip()
    ]
    unrequested_symbols = [
        symbol.strip()
        for group in re.findall(
            r"Unrequested public callables were introduced:\s*([A-Za-z0-9_., ]+)",
            failure_text,
        )
        for symbol in group.split(",")
        if symbol.strip()
    ]
    for path_text, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        for target_symbol in unrequested_symbols:
            parts = target_symbol.split(".")
            candidates = [
                node for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == parts[-1]
            ]
            if candidates:
                node = candidates[0]
                return {
                    "path": path_text,
                    "symbol": target_symbol,
                    "source": ast.get_source_segment(source, node) or "",
                }
        for identifier in contract_identifiers:
            for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
                for node in class_node.body:
                    if (
                        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and _tree_uses_identifier(node, identifier)
                    ):
                        return {
                            "path": path_text,
                            "symbol": f"{class_node.name}.{node.name}",
                            "source": ast.get_source_segment(source, node) or "",
                        }
            for node in tree.body:
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and _tree_uses_identifier(node, identifier)
                ):
                    return {
                        "path": path_text,
                        "symbol": node.name,
                        "source": ast.get_source_segment(source, node) or "",
                    }
    for path_text, _original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        ordered_undefined = sorted(
            (symbol for symbol in undefined_symbols if symbol not in deprioritized),
        )
        for target_symbol in ordered_undefined:
            parts = target_symbol.split(".")
            if len(parts) == 2:
                class_node = next(
                    (node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == parts[0]),
                    None,
                )
                if class_node is not None:
                    node = next(
                        (
                            child for child in class_node.body
                            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                            and child.name == parts[1]
                        ),
                        None,
                    )
                    if node is not None:
                        return {
                            "path": path_text,
                            "symbol": target_symbol,
                            "source": ast.get_source_segment(source, node) or "",
                        }
            elif len(parts) == 1:
                node = next(
                    (
                        child for child in tree.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == parts[0]
                    ),
                    None,
                )
                if node is not None:
                    return {
                        "path": path_text,
                        "symbol": target_symbol,
                        "source": ast.get_source_segment(source, node) or "",
                    }
    production_frames = re.findall(
        r'File "[^"]*[\\/](?P<name>[^"\\/]+\.py)", line (?P<line>\d+), '
        r'in (?P<symbol>[A-Za-z_]\w*)',
        failure_text,
    )
    for filename, line_text, symbol_name in reversed(production_frames):
        for path_text, _original, source in generated_files:
            if (
                _is_test_path(Path(path_text))
                or Path(path_text).name.lower() != filename.lower()
            ):
                continue
            try:
                tree = ast.parse(source, filename=path_text)
            except SyntaxError:
                continue
            line = int(line_text)
            for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
                for node in class_node.body:
                    if (
                        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == symbol_name
                        and node.lineno <= line <= int(node.end_lineno or node.lineno)
                    ):
                        qualified = f"{class_node.name}.{node.name}"
                        if qualified not in deprioritized:
                            return {
                                "path": path_text,
                                "symbol": qualified,
                                "source": ast.get_source_segment(source, node) or "",
                            }
            for node in tree.body:
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == symbol_name
                    and node.lineno <= line <= int(node.end_lineno or node.lineno)
                    and node.name not in deprioritized
                ):
                    return {
                        "path": path_text,
                        "symbol": node.name,
                        "source": ast.get_source_segment(source, node) or "",
                    }
    production_callables: dict[str, dict[str, str]] = {}
    for path_text, _original, source in generated_files:
        if _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                production_callables[node.name] = {
                    "path": path_text,
                    "symbol": node.name,
                    "source": ast.get_source_segment(source, node) or "",
                }
    if "assertionerror" in failure_text.lower() and failing_tests:
        for path_text, _original, source in generated_files:
            if not _is_test_path(Path(path_text)):
                continue
            try:
                tree = ast.parse(source, filename=path_text)
            except SyntaxError:
                continue
            for test_node in [
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name in failing_tests
            ]:
                called_production = list(dict.fromkeys(
                    child.func.id
                    for child in ast.walk(test_node)
                    if isinstance(child, ast.Call)
                    and isinstance(child.func, ast.Name)
                    and child.func.id in production_callables
                    and child.func.id not in deprioritized
                ))
                if len(called_production) == 1:
                    return production_callables[called_production[0]]
    for path_text, _original, source in generated_files:
        if not _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
            if failure_text.lower().count("permissionerror") > 1:
                setup = next(
                    (
                        node for node in class_node.body
                        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == "setUp"
                    ),
                    None,
                )
                if setup is not None:
                    return {
                        "path": path_text,
                        "symbol": f"{class_node.name}.setUp",
                        "source": ast.get_source_segment(source, setup) or "",
                    }
            ordered_failures = sorted(
                failing_tests,
                key=lambda name: f"{class_node.name}.{name}" in deprioritized,
            )
            for failing_test in ordered_failures:
                qualified = f"{class_node.name}.{failing_test}"
                if qualified in deprioritized:
                    continue
                node = next(
                    (
                        child for child in class_node.body
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and child.name == failing_test
                    ),
                    None,
                )
                if node is not None:
                    return {
                        "path": path_text,
                        "symbol": qualified,
                        "source": ast.get_source_segment(source, node) or "",
                    }

    frames = re.findall(
        r'File "[^"]*[\\/](?P<name>[^"\\/]+\.py)", line (?P<line>\d+), in (?P<symbol>[A-Za-z_]\w*)',
        failure_text,
    )
    for filename, line_text, symbol_name in reversed(frames):
        for path_text, _original, source in generated_files:
            if Path(path_text).name.lower() != filename.lower():
                continue
            try:
                tree = ast.parse(source, filename=path_text)
            except SyntaxError:
                continue
            line = int(line_text)
            for class_node in [node for node in tree.body if isinstance(node, ast.ClassDef)]:
                for node in class_node.body:
                    if (
                        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == symbol_name
                        and node.lineno <= line <= int(node.end_lineno or node.lineno)
                    ):
                        return {
                            "path": path_text,
                            "symbol": f"{class_node.name}.{node.name}",
                            "source": ast.get_source_segment(source, node) or "",
                        }
            for node in tree.body:
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == symbol_name
                    and node.lineno <= line <= int(node.end_lineno or node.lineno)
                ):
                    return {
                        "path": path_text,
                        "symbol": node.name,
                        "source": ast.get_source_segment(source, node) or "",
                    }
    return {}
