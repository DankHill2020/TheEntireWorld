"""Resolve import dependencies and remove redundant module code."""
from __future__ import annotations

import ast
import importlib.util
import os
import re
import sys
from pathlib import Path

from tech_connector.services.project_edit.source.symbols import _unresolved_generated_names
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES


def _remove_generated_top_level_await(source: str, *, path: str) -> str:
    """Remove forbidden module-execution blocks containing top-level await."""

    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return source
    removals = [
        statement
        for statement in tree.body
        if not isinstance(
            statement,
            (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
        )
        and any(isinstance(node, ast.Await) for node in ast.walk(statement))
    ]
    if not removals:
        return source
    lines = source.splitlines(keepends=True)
    for statement in sorted(removals, key=lambda item: item.lineno, reverse=True):
        del lines[statement.lineno - 1:int(statement.end_lineno or statement.lineno)]
    return "".join(lines)


def _remove_generated_top_level_calls(source: str, *, tree: ast.Module) -> str:
    """Remove generated module-level call expressions forbidden by the file contract."""

    removals = [
        statement
        for statement in tree.body
        if (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Call)
        )
        or (
            isinstance(statement, (ast.Assign, ast.AnnAssign))
            and isinstance(statement.value, ast.Call)
        )
    ]
    if not removals:
        return source
    lines = source.splitlines(keepends=True)
    for statement in sorted(removals, key=lambda item: item.lineno, reverse=True):
        del lines[statement.lineno - 1:int(statement.end_lineno or statement.lineno)]
    return "".join(lines)


def _remove_redundant_generated_initializers(source: str, tree: ast.Module) -> str:
    """Remove no-op constructors from classes that already expose real behavior."""

    removals: list[tuple[int, int]] = []
    for class_node in (
        node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    ):
        methods = [
            node
            for node in class_node.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if not any(method.name != "__init__" for method in methods):
            continue
        for method in methods:
            if method.name != "__init__":
                continue
            meaningful_body = [
                statement
                for statement in method.body
                if not (
                    isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Constant)
                    and isinstance(statement.value.value, str)
                )
            ]
            if len(meaningful_body) == 1 and isinstance(meaningful_body[0], ast.Pass):
                removals.append((method.lineno - 1, method.end_lineno or method.lineno))
    if not removals:
        return source
    lines = source.splitlines(keepends=True)
    for start, end in sorted(removals, reverse=True):
        del lines[start:end]
    return "".join(lines)


def _generated_module_import_side_effects(tree: ast.Module) -> list[str]:
    """Return top-level executable statements that make importing generated code unsafe."""

    issues: list[str] = []
    for statement in tree.body:
        if isinstance(statement, ast.Expr):
            if isinstance(statement.value, ast.Constant) and isinstance(statement.value.value, str):
                continue
            if isinstance(statement.value, ast.Call):
                issues.append(f"call on line {statement.lineno}")
        elif isinstance(statement, (ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith)):
            issues.append(f"{statement.__class__.__name__} on line {statement.lineno}")
        elif isinstance(statement, ast.Try):
            issues.append(f"Try on line {statement.lineno}")
    return issues


def repair_project_edit_duplicate_dependency_symbols(
    source: str,
    *,
    path: str,
    project_root: str,
    generated_files: list[tuple[str, str, str]],
) -> tuple[str, list[str]]:
    """Remove echoed dependency definitions and import canonical owners when used."""

    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return source, []
    root = Path(project_root).resolve()
    target = Path(path).resolve()
    owners: dict[str, tuple[str, str]] = {}
    ambiguous: set[str] = set()
    for dependency_path, _original, dependency_source in generated_files:
        dependency = Path(dependency_path).resolve()
        if dependency == target:
            continue
        try:
            dependency_tree = ast.parse(dependency_source, filename=dependency_path)
            module = ".".join(dependency.relative_to(root).with_suffix("").parts)
        except (SyntaxError, ValueError):
            continue
        for node in dependency_tree.body:
            if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("_"):
                continue
            if node.name in owners:
                ambiguous.add(node.name)
            else:
                owners[node.name] = (module, str(dependency))

    duplicates = [
        node
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in owners
        and node.name not in ambiguous
    ]
    if not duplicates:
        return source, []

    lines = source.splitlines(keepends=True)
    removed_names = {node.name for node in duplicates}
    for node in sorted(duplicates, key=lambda item: item.lineno, reverse=True):
        del lines[node.lineno - 1:int(node.end_lineno or node.lineno)]
    repaired = "".join(lines)
    repaired_tree = ast.parse(repaired, filename=path)
    loaded_names = {
        node.id
        for node in ast.walk(repaired_tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    }
    required_imports = {
        name: owners[name][0]
        for name in removed_names & loaded_names
    }
    if required_imports:
        import_lines = [
            f"from {module} import {name}\n"
            for name, module in sorted(required_imports.items())
        ]
        insertion = 1 if lines and re.match(r"^#.*coding[:=]", lines[0]) else 0
        while insertion < len(lines) and (
            not lines[insertion].strip()
            or lines[insertion].startswith("import ")
            or lines[insertion].startswith("from ")
        ):
            insertion += 1
        lines[insertion:insertion] = import_lines
        repaired = "".join(lines)
    compile(ast.parse(repaired, filename=path), path, "exec")
    fixes = [
        f"{Path(path).name}: removed echoed {name} owned by "
        f"{Path(owners[name][1]).name}"
        for name in sorted(removed_names)
    ]
    fixes.extend(
        f"{Path(path).name}: imported {name} from {module}"
        for name, module in sorted(required_imports.items())
    )
    return repaired, fixes


def stabilize_project_edit_import_cycles(
    generated_files: list[tuple[str, str, str]],
    *,
    project_root: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Move project-local imports into their use sites when generated modules form a cycle."""

    root = Path(project_root).resolve()
    module_by_path: dict[str, str] = {}
    source_by_module: dict[str, str] = {}
    record_by_module: dict[str, tuple[str, str, str]] = {}
    for record in generated_files:
        path_text, original, generated = record
        path = Path(path_text).resolve()
        try:
            relative = path.relative_to(root).with_suffix("")
        except ValueError:
            continue
        module = ".".join(relative.parts)
        module_by_path[path_text] = module
        source_by_module[module] = generated
        record_by_module[module] = (path_text, original, generated)

    graph: dict[str, set[str]] = {module: set() for module in source_by_module}
    imports_by_module: dict[str, list[ast.ImportFrom]] = {}
    for module, source in source_by_module.items():
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        local_imports = [
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.level == 0
            and str(node.module or "") in source_by_module
        ]
        imports_by_module[module] = local_imports
        graph[module].update(str(node.module) for node in local_imports)

    def reaches(start: str, target: str) -> bool:
        pending = [start]
        seen: set[str] = set()
        while pending:
            current = pending.pop()
            if current == target:
                return True
            if current in seen:
                continue
            seen.add(current)
            pending.extend(graph.get(current, set()) - seen)
        return False

    stabilized = list(generated_files)
    fixes: list[str] = []
    for module, import_nodes in imports_by_module.items():
        cyclic_nodes = [
            node for node in import_nodes
            if reaches(str(node.module), module)
        ]
        if not cyclic_nodes:
            continue
        path_text, original, source = record_by_module[module]
        tree = ast.parse(source)
        lines = source.splitlines(keepends=True)
        edits: list[tuple[int, int, str]] = []
        callable_nodes: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                callable_nodes.append(node)
            elif isinstance(node, ast.ClassDef):
                callable_nodes.extend(
                    child
                    for child in node.body
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                )
        for import_node in cyclic_nodes:
            local_names = {alias.asname or alias.name for alias in import_node.names}
            non_callable_body = [
                node
                for node in tree.body
                if node is not import_node
                and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            ]
            if any(
                isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in local_names
                for statement in non_callable_body
                for node in ast.walk(statement)
            ):
                continue
            import_text = "".join(lines[import_node.lineno - 1: import_node.end_lineno]).strip()
            users = [
                function
                for function in callable_nodes
                if any(
                    isinstance(node, ast.Name)
                    and isinstance(node.ctx, ast.Load)
                    and node.id in local_names
                    for node in ast.walk(function)
                )
            ]
            edits.append((import_node.lineno - 1, import_node.end_lineno, ""))
            for function in users:
                body = list(function.body)
                insertion_line = function.lineno
                if body:
                    first = body[0]
                    insertion_line = first.lineno - 1
                    if (
                        isinstance(first, ast.Expr)
                        and isinstance(first.value, ast.Constant)
                        and isinstance(first.value.value, str)
                    ):
                        insertion_line = int(first.end_lineno or first.lineno)
                indent = " " * (int(function.col_offset or 0) + 4)
                insertion = "".join(indent + part + "\n" for part in import_text.splitlines())
                edits.append((insertion_line, insertion_line, insertion))
            fixes.append(
                f"{Path(path_text).name}: moved cyclic import from {import_node.module} "
                f"into {len(users)} callable use site(s)"
            )
        for start, end, replacement in sorted(edits, key=lambda item: (item[0], item[1]), reverse=True):
            lines[start:end] = [replacement] if replacement else []
        corrected = "".join(lines)
        for index, record in enumerate(stabilized):
            if record[0] == path_text:
                stabilized[index] = (path_text, original, corrected)
                break
    return stabilized, fixes


def remove_project_edit_unused_imports(
    generated_files: list[tuple[str, str, str]],
    *,
    protected_names: set[str] | None = None,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Remove unused generated import aliases without discarding used siblings."""

    updated = list(generated_files)
    fixes: list[str] = []
    protected_names = set(protected_names or ())
    for index, (path_text, original, source) in enumerate(updated):
        if Path(path_text).name == "__init__.py":
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        loaded_names = {
            node.id for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        loaded_names.update(protected_names)
        module_import_ids = {
            id(node) for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
        }
        module_bindings = {
            alias.asname or (
                alias.name.split(".", 1)[0]
                if isinstance(node, ast.Import)
                else alias.name
            )
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
            if alias.name != "*"
        }
        replacements: list[tuple[int, int, str]] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            kept_aliases = [
                alias
                for alias in node.names
                if alias.name == "*"
                or (
                    alias.asname or (
                        alias.name.split(".", 1)[0]
                        if isinstance(node, ast.Import)
                        else alias.name
                    )
                ) in loaded_names
            ]
            bindings = [
                alias.asname or (
                    alias.name.split(".", 1)[0]
                    if isinstance(node, ast.Import)
                    else alias.name
                )
                for alias in node.names
                if alias.name != "*"
            ]
            if id(node) not in module_import_ids and set(bindings) <= module_bindings:
                kept_aliases = []
            if len(kept_aliases) == len(node.names):
                continue
            if kept_aliases:
                node.names = kept_aliases
                replacement = ast.unparse(node)
            else:
                replacement = ""
            replacements.append((
                node.lineno - 1,
                int(node.end_lineno or node.lineno),
                replacement,
            ))
        if not replacements:
            continue
        fixes_start = len(fixes)
        lines = source.splitlines(keepends=True)
        for start, end, replacement in sorted(replacements, reverse=True):
            lines[start:end] = [replacement + "\n"] if replacement else []
            fixes.append(f"{Path(path_text).name}: removed unused import alias")
        final_source = "".join(lines)
        try:
            compile(
                ast.parse(final_source, filename=path_text),
                path_text,
                "exec",
            )
        except (SyntaxError, ValueError):
            del fixes[fixes_start:]
            continue
        updated[index] = (path_text, original, final_source)
    return updated, fixes


def _import_specs(tree: ast.AST) -> list[tuple[str, int, str]]:
    specs: list[tuple[str, int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            specs.extend((alias.name, 0, "") for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            specs.extend((node.module or "", int(node.level or 0), alias.name) for alias in node.names)
    return list(dict.fromkeys(specs))


def _resolve_local_module_symbol_fallback(
    module_path: Path,
    module_source: str | None,
    symbol: str,
) -> str | None:
    if not symbol or module_path.suffix != ".py":
        return None

    try:
        parsed = ast.parse(
            module_source
            if module_source is not None
            else module_path.read_text(encoding="utf-8", errors="replace"),
            filename=str(module_path),
        )
    except (OSError, SyntaxError):
        return None

    candidate_bases: list[tuple[str, str]] = []
    for node in ast.walk(parsed):
        if isinstance(node, ast.Import):
            for alias in node.names:
                base = alias.name
                binding = alias.asname or alias.name.rsplit(".", 1)[-1]
                candidate_bases.append((base, binding))
        elif isinstance(node, ast.ImportFrom):
            if not node.module:
                continue
            base = node.module
            for alias in node.names:
                if alias.name == "*":
                    continue
                binding = alias.asname or alias.name
                candidate_bases.append((base, binding))
                candidate_bases.append((f"{base}.{binding}", binding))

    for base_module, binding in candidate_bases:
        try:
            module_spec = importlib.util.find_spec(base_module)
        except (AttributeError, ImportError, ModuleNotFoundError, ValueError):
            continue
        if module_spec is None:
            continue
        try:
            base_imported = importlib.import_module(base_module)
        except Exception:
            continue
        if hasattr(base_imported, symbol):
            return base_module
        attribute = getattr(base_imported, binding, None)
        if attribute is not None and hasattr(attribute, symbol):
            return f"{base_module}.{binding}"
    return None


def _existing_module_path(candidate: Path, *, candidate_paths: set[str]) -> Path | None:
    if candidate.with_suffix(".py").is_file():
        return candidate.with_suffix(".py")
    if str(candidate.with_suffix(".py").resolve()) in candidate_paths:
        return candidate.with_suffix(".py")
    package_init = candidate / "__init__.py"
    if package_init.is_file() or str(package_init.resolve()) in candidate_paths:
        return package_init
    return None


def _local_module_path(
    target_path: Path,
    module: str,
    level: int,
    *,
    project_root: str | None,
    candidate_paths: set[str],
) -> Path | None:
    if level:
        base = target_path.parent
        for _index in range(max(0, level - 1)):
            base = base.parent
        candidate = base.joinpath(*[part for part in module.split(".") if part])
        return _existing_module_path(candidate, candidate_paths=candidate_paths)

    roots: list[Path] = []
    if project_root:
        roots.append(Path(project_root))
    if "TOOLSROOT" in os.environ:
        tools_root = Path(os.environ["TOOLSROOT"]).resolve()
        if tools_root.exists():
            roots.append(tools_root)
    package_root = target_path.parent
    while (package_root / "__init__.py").is_file():
        package_root = package_root.parent
    roots.append(package_root)
    for root in roots:
        candidate = root.joinpath(*[part for part in module.split(".") if part])
        resolved = _existing_module_path(candidate, candidate_paths=candidate_paths)
        if resolved is not None:
            return resolved
    return None


def infer_project_edit_generated_dependencies(
    source: str,
    *,
    path: str,
    project_root: str,
    generated_files: list[tuple[str, str, str]],
) -> list[str]:
    """Return completed generated files imported by the current generated source."""

    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return []
    root = Path(project_root).resolve()
    target = Path(path).resolve()
    candidate_paths = {
        str(Path(file_path).resolve())
        for file_path, _original, _generated in generated_files
    }
    dependencies: list[str] = []
    for module, level, imported_name in _import_specs(tree):
        local_path = _local_module_path(
            target,
            module,
            level,
            project_root=project_root,
            candidate_paths=candidate_paths,
        )
        if local_path is None or str(local_path.resolve()) not in candidate_paths:
            continue
        try:
            relative = local_path.resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        dependencies.append(relative)
    return list(dict.fromkeys(dependencies))


def _local_module_exports(path: Path, name: str, *, source_override: str | None = None) -> bool:
    try:
        source = source_override if source_override is not None else path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError):
        return False
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any((alias.asname or alias.name.rsplit(".", 1)[-1]) == name for alias in node.names):
                return True
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == name for target in targets):
                return True
    return False


def _repair_local_module_fallback_imports(
    source: str,
    *,
    target_path: Path,
    project_root: str | None,
) -> tuple[str, list[str]]:
    """
    Replace from-imports that target a local module but request symbols that are
    only exposed through that module's imported dependencies.
    """
    try:
        tree = ast.parse(source, filename=str(target_path))
    except SyntaxError:
        return source, []

    replacements: list[tuple[int, int, list[str]]] = []
    lines = source.splitlines(keepends=True)
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom):
            continue
        if node.lineno is None or node.end_lineno is None:
            continue
        if node.module is None:
            continue

        local_path = _local_module_path(
            target_path,
            node.module,
            0,
            project_root=project_root,
            candidate_paths=set(),
        )
        if local_path is None:
            continue
        try:
            local_source = local_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            local_source = None

        if local_source is None:
            continue

        keep: list[ast.alias] = []
        fallback: dict[str, list[ast.alias]] = {}
        for alias in node.names:
            if _local_module_exports(
                local_path,
                alias.name,
                source_override=local_source,
            ):
                keep.append(alias)
                continue
            fallback_module = _resolve_local_module_symbol_fallback(
                local_path,
                local_source,
                alias.name,
            )
            if fallback_module is None:
                keep.append(alias)
                continue
            fallback.setdefault(fallback_module, []).append(alias)

        if not fallback:
            continue

        replacement_lines: list[str] = []
        if keep:
            keep_text = ", ".join(
                f"{alias.name} as {alias.asname}" if alias.asname else alias.name
                for alias in keep
            )
            replacement_lines.append(f"from {node.module} import {keep_text}")
        for fallback_module, fallback_aliases in sorted(fallback.items()):
            alias_text = ", ".join(
                f"{alias.name} as {alias.asname}" if alias.asname else alias.name
                for alias in fallback_aliases
            )
            replacement_lines.append(f"from {fallback_module} import {alias_text}")

        replacements.append((node.lineno - 1, node.end_lineno, replacement_lines))

    if not replacements:
        return source, []

    for start, end, replacement_lines in sorted(replacements, reverse=True):
        lines[start:end] = [f"{item}\n" for item in replacement_lines]
    return "".join(lines), [
        f"{target_path.name}: rewrote local imports using fallback symbol providers."
    ]


def _qualify_sibling_package_imports(
    source: str,
    *,
    target_path: Path,
    project_root: str | None,
) -> tuple[str, list[str]]:
    """Qualify bare sibling imports that would fail inside a Python package."""

    if not project_root:
        return source, []
    root = Path(project_root).resolve()
    parent = target_path.resolve().parent
    try:
        package_parts = parent.relative_to(root).parts
    except ValueError:
        return source, []
    if not package_parts or not (parent / "__init__.py").is_file():
        return source, []
    try:
        tree = ast.parse(source, filename=str(target_path))
    except SyntaxError:
        return source, []
    lines = source.splitlines(keepends=True)
    replacements: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            continue
        if "." in node.module or node.lineno != node.end_lineno:
            continue
        sibling = parent / f"{node.module}.py"
        if not sibling.is_file() or sibling.resolve() == target_path.resolve():
            continue
        line = lines[node.lineno - 1]
        indent = line[: len(line) - len(line.lstrip())]
        qualified = ".".join((*package_parts, node.module))
        aliases = ", ".join(
            f"{alias.name} as {alias.asname}" if alias.asname else alias.name
            for alias in node.names
        )
        newline = "\r\n" if line.endswith("\r\n") else "\n" if line.endswith("\n") else ""
        replacements.append(
            (node.lineno - 1, f"{indent}from {qualified} import {aliases}{newline}")
        )
    if not replacements:
        return source, []
    for line_index, replacement in replacements:
        lines[line_index] = replacement
    return "".join(lines), [
        f"{target_path.name}: qualified {len(replacements)} package sibling import(s)."
    ]


def resolve_project_edit_standard_library_symbols(
    generated_files: list[tuple[str, str, str]],
    *,
    project_root: str | None = None,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """
    Add known standard-library imports required by otherwise complete generated code.
    Also normalize imports when local modules expose symbols through dependencies.
    """

    symbol_imports = {
        "AsyncMock": "from unittest.mock import AsyncMock",
        "MagicMock": "from unittest.mock import MagicMock",
        "Mock": "from unittest.mock import Mock",
        "NamedTemporaryFile": "from tempfile import NamedTemporaryFile",
        "Path": "from pathlib import Path",
        "pathlib": "import pathlib",
        "re": "import re",
        "copy": "import copy",
        "defaultdict": "from collections import defaultdict",
        "deepcopy": "from copy import deepcopy",
        "deque": "from collections import deque",
        "Lock": "from threading import Lock",
        "RLock": "from threading import RLock",
        "TemporaryDirectory": "from tempfile import TemporaryDirectory",
        "json": "import json",
        "os": "import os",
        "tempfile": "import tempfile",
        "unittest": "import unittest",
        "mock": "from unittest import mock",
        "patch": "from unittest.mock import patch",
    }
    import typing as typing_module

    typing_symbols = set(getattr(typing_module, "__all__", ()))
    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        source, package_fixes = _qualify_sibling_package_imports(
            source,
            target_path=Path(path_text),
            project_root=project_root,
        )
        fixes.extend(package_fixes)
        source, repair_fixes = _repair_local_module_fallback_imports(
            source,
            target_path=Path(path_text),
            project_root=project_root,
        )
        if repair_fixes:
            fixes.extend(repair_fixes)
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        unresolved = set(_unresolved_generated_names(tree))
        for class_node in (
            node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
        ):
            for expression in [
                *class_node.bases,
                *[keyword.value for keyword in class_node.keywords],
                *class_node.decorator_list,
            ]:
                unresolved.update(
                    child.id
                    for child in ast.walk(expression)
                    if isinstance(child, ast.Name)
                )
        updated[index] = (path_text, original, source)
        module_bindings = {
            alias.asname or (
                alias.name.split(".", 1)[0]
                if isinstance(node, ast.Import)
                else alias.name
            )
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
            if alias.name != "*"
        }
        unresolved.difference_update(module_bindings)
        imports = [
            symbol_imports[name]
            for name in sorted(unresolved & symbol_imports.keys())
        ]
        imports.extend(
            f"import {name}"
            for name in sorted(unresolved & set(getattr(sys, "stdlib_module_names", ())))
            if name not in symbol_imports
        )
        imports.extend(
            f"from typing import {name}"
            for name in sorted(unresolved & typing_symbols)
            if name not in module_bindings
        )
        annotation_roots: list[ast.AST] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.arg) and node.annotation is not None:
                annotation_roots.append(node.annotation)
            elif isinstance(node, ast.AnnAssign):
                annotation_roots.append(node.annotation)
            elif isinstance(
                node,
                (ast.FunctionDef, ast.AsyncFunctionDef),
            ) and node.returns is not None:
                annotation_roots.append(node.returns)
        annotation_names = {
            child.id
            for annotation in annotation_roots
            for child in ast.walk(annotation)
            if isinstance(child, ast.Name)
        }
        inferred_typevars = sorted(
            name
            for name in unresolved & annotation_names
            if re.fullmatch(
                r"(?:[TUVK]|KT|VT)(?:_(?:co|contra))?",
                name,
            )
        )
        if inferred_typevars:
            if "TypeVar" not in module_bindings:
                imports.append("from typing import TypeVar")
            imports.extend(
                f'{name} = TypeVar("{name}")'
                for name in inferred_typevars
            )
        if not imports:
            continue
        lines = source.splitlines(keepends=True)
        insertion = 1 if lines and re.match(r"^#.*coding[:=]", lines[0]) else 0
        if (
            tree.body
            and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
            and isinstance(tree.body[0].value.value, str)
        ):
            insertion = max(
                insertion,
                int(tree.body[0].end_lineno or tree.body[0].lineno),
            )
        while insertion < len(lines) and (
            not lines[insertion].strip()
            or lines[insertion].startswith("import ")
            or lines[insertion].startswith("from ")
        ):
            insertion += 1
        lines[insertion:insertion] = [statement + "\n" for statement in imports]
        updated[index] = (path_text, original, "".join(lines))
        fixes.extend(f"{Path(path_text).name}: added {statement}" for statement in imports)
    return updated, fixes


def _resolve_import_spec(
    target_path: Path,
    module: str,
    level: int,
    imported_name: str,
    *,
    project_root: str | None,
    candidate_sources: dict[str, str],
) -> tuple[bool, str]:
    top_level = module.split(".", 1)[0] if module else imported_name.split(".", 1)[0]
    if top_level in _HOST_RUNTIME_MODULES:
        return True, f"Host-provided runtime import is explicitly accounted for: {top_level}."
    if level == 0 and top_level in getattr(sys, "stdlib_module_names", set()):
        if imported_name and imported_name != "*":
            try:
                stdlib_module = importlib.import_module(module)
            except (ImportError, ModuleNotFoundError) as exc:
                return False, f"Standard-library import failed: {module}: {exc}"
            public_exports = getattr(stdlib_module, "__all__", None)
            is_public_attribute = (
                hasattr(stdlib_module, imported_name)
                and (
                    public_exports is None
                    or imported_name in public_exports
                )
            )
            if not is_public_attribute:
                try:
                    child_spec = importlib.util.find_spec(
                        f"{module}.{imported_name}"
                    )
                except (ImportError, ModuleNotFoundError, ValueError):
                    child_spec = None
                if child_spec is None:
                    return False, (
                        f"Standard-library module {module!r} does not expose "
                        f"{imported_name!r}."
                    )
        return True, f"Standard-library import resolved: {module or imported_name}."

    local_path = _local_module_path(
        target_path,
        module,
        level,
        project_root=project_root,
        candidate_paths=set(candidate_sources),
    )
    if local_path is not None:
        if imported_name and imported_name != "*" and local_path.suffix == ".py":
            child = local_path.parent / imported_name
            child_file = child.with_suffix(".py")
            child_init = child / "__init__.py"
            source_override = candidate_sources.get(str(local_path.resolve()))
            if not _local_module_exports(local_path, imported_name, source_override=source_override):
                if not (
                    child_file.is_file()
                    or child_init.is_file()
                    or str(child_file.resolve()) in candidate_sources
                    or str(child_init.resolve()) in candidate_sources
                ):
                    fallback_module = _resolve_local_module_symbol_fallback(
                        local_path,
                        source_override,
                        imported_name,
                    )
                    if fallback_module is not None:
                        return True, (
                            f"Project-local import does not expose {imported_name!r}; "
                            f"resolved via {fallback_module}."
                        )
                    return False, f"Project-local import does not expose {imported_name!r}: {local_path}."
        return True, f"Project-local import resolved statically: {local_path}."

    if level == 0:
        try:
            if importlib.util.find_spec(top_level) is not None:
                return True, f"Installed dependency resolved: {top_level}."
        except (ImportError, AttributeError, ValueError):
            pass
    import_label = "." * level + module + (f".{imported_name}" if imported_name else "")
    return False, f"New import could not be resolved or accounted for: {import_label}."
