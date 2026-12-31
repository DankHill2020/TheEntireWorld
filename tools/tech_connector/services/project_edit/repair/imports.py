"""Repair imports in generated code."""
from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

from tech_connector.services.project_edit.source.symbols import _dotted_name
from tech_connector.services.project_edit.planning.context import _indexed_requested_base_owner_context
from tech_connector.services.project_edit.repair.qt_bindings import _resolve_generated_qt_symbols
from tech_connector.services.project_edit.source.imports import resolve_project_edit_standard_library_symbols


def _repair_unrequested_frozen_dataclass(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    request_prompt: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Unfreeze only stateful generated classes not requested as immutable."""

    diagnostics = "\n".join(errors)
    if "FrozenInstanceError" not in diagnostics:
        return generated_files, []
    repaired_files: list[tuple[str, str, str]] = []
    repairs: list[str] = []
    for path, original, source in generated_files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            repaired_files.append((path, original, source))
            continue
        changed_classes: list[str] = []
        for class_node in [
            node for node in tree.body if isinstance(node, ast.ClassDef)
        ]:
            if class_node.name not in diagnostics:
                continue
            immutable_requested = bool(
                re.search(
                    rf"\b(?:immutable|frozen)\b.{{0,80}}\b"
                    rf"{re.escape(class_node.name)}\b"
                    rf"|\b{re.escape(class_node.name)}\b.{{0,80}}"
                    r"\b(?:immutable|frozen)\b",
                    request_prompt,
                    flags=re.IGNORECASE | re.DOTALL,
                )
            )
            if immutable_requested:
                continue
            for decorator in class_node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, (ast.Name, ast.Attribute))
                    and (
                        getattr(decorator.func, "id", "") == "dataclass"
                        or getattr(decorator.func, "attr", "") == "dataclass"
                    )
                ):
                    continue
                retained_keywords = [
                    keyword
                    for keyword in decorator.keywords
                    if not (
                        keyword.arg == "frozen"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is True
                    )
                ]
                if len(retained_keywords) == len(decorator.keywords):
                    continue
                decorator.keywords = retained_keywords
                changed_classes.append(class_node.name)
        if changed_classes:
            ast.fix_missing_locations(tree)
            source = ast.unparse(tree).rstrip() + "\n"
            repairs.append(
                f"{path}: removed unrequested frozen dataclass state from "
                + ", ".join(changed_classes)
                + "."
            )
        repaired_files.append((path, original, source))
    return repaired_files, repairs


def _repair_proven_import_surface(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    prompt: str,
    project_root: str,
    verified_import_statements: Iterable[str] = (),
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Apply exact import fixes proven by validation and indexed ownership."""

    prepared, standard_notes = resolve_project_edit_standard_library_symbols(
        generated_files,
        project_root=project_root,
    )
    generated_files = []
    qt_notes: list[str] = []
    for path, original, source in prepared:
        resolved_source = _resolve_generated_qt_symbols(source)
        if resolved_source != source:
            qt_notes.append(
                f"{path}: added unresolved Qt symbols from their verified "
                "installed owner modules."
            )
        generated_files.append((path, original, resolved_source))

    diagnostics = "\n".join(errors)
    owner_context = _indexed_requested_base_owner_context(prompt, project_root)
    indexed_owners = {
        name: module
        for name, module in re.findall(
            r"`([A-Z][A-Za-z0-9_]*)` is owned by `([A-Za-z_][A-Za-z0-9_.]*)`",
            owner_context,
        )
    }
    placeholder_names = set(re.findall(
        r"Class `([A-Z][A-Za-z0-9_]*)` looks like a local placeholder API base",
        diagnostics,
    ))
    missing_indexed_bases = set(re.findall(
        r"approved base `([A-Z][A-Za-z0-9_]*)` is referenced but neither "
        r"imported nor defined",
        diagnostics,
        flags=re.IGNORECASE,
    ))
    unresolved_imports = set(re.findall(
        r"(?:New import could not be resolved or accounted for|"
        r"Capability gap: imported calls lack project, plugin, catalog, "
        r"installed, or official API evidence):\s*"
        r"([A-Za-z_][A-Za-z0-9_.]*)",
        diagnostics,
    ))
    missing_host_modules = {
        module
        for module, marker in (
            ("unreal", "Add Unreal host-module access"),
            ("maya.cmds", "Add Maya host-module access"),
            ("bpy", "Add Blender host-module access"),
            ("pyfbsdk", "Add MotionBuilder host-module access"),
        )
        if marker in diagnostics
    }
    undefined_names = {
        name
        for group in [
            *re.findall(
                r"(?:reference|introduces) undefined names?[^:]*:\s*"
                r"([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)",
                diagnostics,
                flags=re.IGNORECASE,
            ),
            *re.findall(
                r"callable roots are neither imported nor defined in scope:\s*"
                r"([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)",
                diagnostics,
                flags=re.IGNORECASE,
            ),
        ]
        for name in (item.strip() for item in group.split(","))
    }
    verified_import_nodes: dict[str, tuple[ast.stmt, str]] = {}
    for statement in verified_import_statements:
        try:
            parsed_import = ast.parse(str(statement).strip()).body
        except SyntaxError:
            continue
        if len(parsed_import) != 1 or not isinstance(
            parsed_import[0],
            (ast.Import, ast.ImportFrom),
        ):
            continue
        import_node = parsed_import[0]
        aliases = (
            import_node.names
            if isinstance(import_node, (ast.Import, ast.ImportFrom))
            else []
        )
        for alias in aliases:
            binding = alias.asname or (
                alias.name
                if isinstance(import_node, ast.ImportFrom)
                else alias.name.split(".", 1)[0]
            )
            qualified_target = (
                f"{import_node.module}.{alias.name}"
                if isinstance(import_node, ast.ImportFrom)
                and import_node.module
                else alias.name
            )
            qualified_root = qualified_target.split(".", 1)[0]
            if binding in undefined_names or qualified_root in undefined_names:
                verified_import_nodes[binding] = (
                    import_node,
                    qualified_target,
                )
    for host_name, module in (
        ("unreal", "unreal"),
        ("maya", "maya.cmds"),
        ("cmds", "maya.cmds"),
        ("bpy", "bpy"),
        ("pyfbsdk", "pyfbsdk"),
    ):
        if host_name in undefined_names:
            missing_host_modules.add(module)
    if (
        not placeholder_names
        and not missing_indexed_bases
        and not missing_host_modules
        and not unresolved_imports
        and not verified_import_nodes
    ):
        return generated_files, [*standard_notes, *qt_notes]

    repaired: list[tuple[str, str, str]] = []
    notes: list[str] = [*standard_notes, *qt_notes]
    for path, original, source in generated_files:
        if Path(path).name.startswith("test_"):
            repaired.append((path, original, source))
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            repaired.append((path, original, source))
            continue
        changed = False
        imported_bindings: dict[str, set[str]] = {}
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module:
                for alias in node.names:
                    imported_bindings.setdefault(
                        alias.asname or alias.name,
                        set(),
                    ).add(f"{node.module}.{alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imported_bindings.setdefault(
                        alias.asname or alias.name.split(".", 1)[0],
                        set(),
                    ).add(alias.name)
        cleaned_body: list[ast.stmt] = []
        for node in tree.body:
            if not isinstance(node, ast.ImportFrom) or not node.module:
                cleaned_body.append(node)
                continue
            kept_aliases: list[ast.alias] = []
            for alias in node.names:
                qualified = f"{node.module}.{alias.name}"
                binding = alias.asname or alias.name
                alternatives = imported_bindings.get(binding, set()) - {
                    qualified
                }
                if qualified in unresolved_imports and alternatives:
                    notes.append(
                        f"{path}: removed unresolved redundant import "
                        f"{qualified}; {binding} is already provided by "
                        f"{sorted(alternatives)[0]}."
                    )
                    changed = True
                    continue
                kept_aliases.append(alias)
            if kept_aliases:
                node.names = kept_aliases
                cleaned_body.append(node)
        tree.body = cleaned_body
        insertion_index = 0
        if (
            tree.body
            and isinstance(tree.body[0], ast.Expr)
            and isinstance(tree.body[0].value, ast.Constant)
            and isinstance(tree.body[0].value.value, str)
        ):
            insertion_index = 1
        while (
            insertion_index < len(tree.body)
            and isinstance(tree.body[insertion_index], ast.ImportFrom)
            and tree.body[insertion_index].module == "__future__"
        ):
            insertion_index += 1
        existing_import_text = {
            ast.unparse(node)
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
        }
        approved_call_bindings = {
            qualified_target: binding
            for binding, (_import_node, qualified_target)
            in verified_import_nodes.items()
        }

        class ApprovedCallBindingRewriter(ast.NodeTransformer):
            def visit_Call(self, node: ast.Call) -> ast.AST:
                node = self.generic_visit(node)
                binding = approved_call_bindings.get(_dotted_name(node.func))
                if binding:
                    node.func = ast.copy_location(
                        ast.Name(id=binding, ctx=ast.Load()),
                        node.func,
                    )
                return node

        if approved_call_bindings:
            tree = ApprovedCallBindingRewriter().visit(tree)
            ast.fix_missing_locations(tree)
        for binding, (import_node, _qualified_target) in (
            verified_import_nodes.items()
        ):
            rendered_import = ast.unparse(import_node)
            if rendered_import in existing_import_text:
                continue
            tree.body.insert(insertion_index, import_node)
            insertion_index += 1
            existing_import_text.add(rendered_import)
            notes.append(
                f"{path}: added approved verified import for `{binding}`."
            )
            changed = True
        defined_classes = {
            node.name for node in tree.body if isinstance(node, ast.ClassDef)
        }
        for base_name in sorted(missing_indexed_bases):
            owner_module = indexed_owners.get(base_name)
            if not owner_module:
                continue
            base_referenced = False
            for class_node in (
                node for node in tree.body if isinstance(node, ast.ClassDef)
            ):
                rewritten_bases: list[ast.expr] = []
                for base in class_node.bases:
                    qualified_base = _dotted_name(base)
                    if qualified_base.rsplit(".", 1)[-1] == base_name:
                        rewritten_bases.append(
                            ast.copy_location(
                                ast.Name(id=base_name, ctx=ast.Load()),
                                base,
                            )
                        )
                        base_referenced = True
                    else:
                        rewritten_bases.append(base)
                class_node.bases = rewritten_bases
            if not base_referenced:
                continue
            already_imported = any(
                isinstance(node, ast.ImportFrom)
                and node.module == owner_module
                and any(alias.name == base_name for alias in node.names)
                for node in tree.body
            )
            if not already_imported:
                tree.body.insert(
                    insertion_index,
                    ast.ImportFrom(
                        module=owner_module,
                        names=[ast.alias(name=base_name)],
                        level=0,
                    ),
                )
                insertion_index += 1
            notes.append(
                f"{path}: normalized approved base `{base_name}` and imported it "
                f"from indexed owner `{owner_module}`."
            )
            changed = True
        for base_name in sorted(placeholder_names & defined_classes):
            owner_module = indexed_owners.get(base_name)
            if not owner_module:
                continue
            tree.body = [
                node
                for node in tree.body
                if not (isinstance(node, ast.ClassDef) and node.name == base_name)
            ]
            already_imported = any(
                isinstance(node, ast.ImportFrom)
                and node.module == owner_module
                and any(alias.name == base_name for alias in node.names)
                for node in tree.body
            )
            if not already_imported:
                tree.body.insert(
                    0,
                    ast.ImportFrom(
                        module=owner_module,
                        names=[ast.alias(name=base_name)],
                        level=0,
                    ),
                )
            notes.append(
                f"{path}: replaced placeholder {base_name} with indexed import "
                f"from {owner_module}."
            )
            changed = True
        rendered = ast.unparse(tree)
        for module in sorted(missing_host_modules):
            root_name = module.split(".", 1)[0]
            if not re.search(rf"\b{re.escape(root_name)}\.", rendered):
                continue
            if module == "maya.cmds":
                import_node: ast.stmt = ast.Import(
                    names=[ast.alias(name=module, asname="cmds")]
                )
            else:
                import_node = ast.Import(names=[ast.alias(name=module)])
            if not any(
                isinstance(node, ast.Import)
                and any(alias.name == module for alias in node.names)
                for node in tree.body
            ):
                tree.body.insert(0, import_node)
                notes.append(f"{path}: added proven required import {module}.")
                changed = True
        if changed:
            ast.fix_missing_locations(tree)
            source = ast.unparse(tree).rstrip() + "\n"
        repaired.append((path, original, source))
    return repaired, notes


def _repair_invalid_patch_targets(
    generated_files: list[tuple[str, str, str]],
    errors: list[str],
    project_root: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Replace invented mock targets with a verified production boundary."""

    diagnostics = "\n".join(errors)
    if "patch targets do not resolve to real generated or installed API symbols" not in diagnostics:
        return generated_files, []

    root = Path(project_root).resolve()
    module_trees: dict[str, ast.Module] = {}
    production_boundaries: list[str] = []
    invalid_target_terminals = {
        value.rsplit(".", 1)[-1]
        for value in re.findall(
            r"symbols:\s*([A-Za-z_][A-Za-z0-9_.]*)",
            diagnostics,
        )
    }
    for path, _original, source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        try:
            relative = Path(path).resolve().relative_to(root).with_suffix("")
            parts = list(relative.parts)
            if parts and parts[-1] == "__init__":
                parts.pop()
            module_name = ".".join(parts)
            tree = ast.parse(source, filename=path)
        except (SyntaxError, ValueError):
            continue
        module_trees[module_name] = tree
        imported_modules = {
            alias.asname or alias.name.split(".")[0]: alias.name
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        all_from_bindings = {
            alias.asname or alias.name: (
                str(node.module or ""),
                alias.name,
                node in tree.body,
            )
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        }
        for call in [
            node for node in ast.walk(tree) if isinstance(node, ast.Call)
        ]:
            chain = _dotted_name(call.func)
            chain_parts = chain.split(".")
            if (
                isinstance(call.func, ast.Name)
                and call.func.id in all_from_bindings
            ):
                imported_module, imported_name, is_top_level = (
                    all_from_bindings[call.func.id]
                )
                boundary = (
                    f"{module_name}.{call.func.id}"
                    if is_top_level
                    else f"{imported_module}.{imported_name}"
                )
                if (
                    not invalid_target_terminals
                    or imported_name in invalid_target_terminals
                ):
                    production_boundaries.append(boundary)
                continue
            if (
                len(chain_parts) < 2
                or chain_parts[0] not in imported_modules
                or not re.search(
                    r"(?:create_subprocess(?:_shell|_exec)?|popen|urlopen|request|send|connect|"
                    r"execute|spawn|launch|system|run)$",
                    chain_parts[-1],
                    flags=re.IGNORECASE,
                )
            ):
                continue
            production_boundaries.append(f"{module_name}.{chain}")
    production_boundaries = list(dict.fromkeys(production_boundaries))
    if len(production_boundaries) != 1:
        return generated_files, []
    verified_boundary = production_boundaries[0]

    def generated_target_exists(target: str) -> bool:
        module_name = next(
            (
                name
                for name in sorted(module_trees, key=len, reverse=True)
                if target.startswith(name + ".")
            ),
            "",
        )
        if not module_name:
            return False
        remaining = target[len(module_name) + 1 :].split(".")
        tree = module_trees[module_name]
        top_level_names = {
            node.name
            for node in tree.body
            if isinstance(
                node,
                (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
            )
        }
        imported_names = {
            alias.asname or alias.name.split(".")[0]
            for node in tree.body
            if isinstance(node, ast.Import)
            for alias in node.names
        }
        imported_names.update({
            alias.asname or alias.name
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        })
        return bool(
            remaining
            and remaining[0] in (top_level_names | imported_names)
        )

    class PatchTargetRepair(ast.NodeTransformer):
        def __init__(self) -> None:
            self.changed = False

        def visit_Call(self, node: ast.Call) -> ast.AST:
            node = self.generic_visit(node)
            is_patch = (
                isinstance(node.func, ast.Name)
                and node.func.id == "patch"
            ) or (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "patch"
            )
            if (
                is_patch
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and not generated_target_exists(node.args[0].value)
            ):
                node.args[0].value = verified_boundary
                self.changed = True
            return node

    repaired_files: list[tuple[str, str, str]] = []
    repairs: list[str] = []
    for path, original, source in generated_files:
        if not Path(path).name.startswith("test_"):
            repaired_files.append((path, original, source))
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            repaired_files.append((path, original, source))
            continue
        transformer = PatchTargetRepair()
        tree = transformer.visit(tree)
        if transformer.changed:
            ast.fix_missing_locations(tree)
            source = ast.unparse(tree).rstrip() + "\n"
            repairs.append(
                f"{path}: replaced invented patch target(s) with verified "
                f"{verified_boundary}."
            )
        repaired_files.append((path, original, source))
    return repaired_files, repairs


def _hoist_generated_test_project_imports(
    generated_files: list[tuple[str, str, str]],
    project_root: str,
) -> list[tuple[str, str, str]]:
    """Hoist generated sibling imports so decorators can resolve their modules."""

    root = Path(project_root).resolve()
    production_modules: set[str] = set()
    for path, _original, _source in generated_files:
        if Path(path).name.startswith("test_"):
            continue
        try:
            relative = Path(path).resolve().relative_to(root).with_suffix("")
        except ValueError:
            continue
        production_modules.add(".".join(relative.parts))

    updated: list[tuple[str, str, str]] = []
    for path, original, source in generated_files:
        if not Path(path).name.startswith("test_"):
            updated.append((path, original, source))
            continue
        try:
            tree = ast.parse(source, filename=path)
        except SyntaxError:
            updated.append((path, original, source))
            continue
        hoisted: list[ast.ImportFrom] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            retained: list[ast.stmt] = []
            for statement in node.body:
                if (
                    isinstance(statement, ast.ImportFrom)
                    and statement.module in production_modules
                ):
                    hoisted.append(statement)
                else:
                    retained.append(statement)
            node.body = retained
        if not hoisted:
            updated.append((path, original, source))
            continue
        existing = {
            (
                node.module,
                node.level,
                tuple((alias.name, alias.asname) for alias in node.names),
            )
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
        }
        insertion_index = next(
            (
                index
                for index, node in enumerate(tree.body)
                if not isinstance(node, (ast.Import, ast.ImportFrom))
                and not (
                    isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                )
            ),
            len(tree.body),
        )
        for import_node in hoisted:
            key = (
                import_node.module,
                import_node.level,
                tuple((alias.name, alias.asname) for alias in import_node.names),
            )
            if key in existing:
                continue
            tree.body.insert(insertion_index, import_node)
            insertion_index += 1
            existing.add(key)
        ast.fix_missing_locations(tree)
        updated.append((path, original, ast.unparse(tree).rstrip() + "\n"))
    return updated


def _remove_generated_self_imports(path: str, source: str) -> str:
    """Drop only unaliased self imports, never an unrelated module with the same stem."""
    try:
        tree = ast.parse(source, filename=path)
    except (SyntaxError, ValueError):
        return source
    local_names = {
        node.name for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    if not local_names or not Path(path).name:
        return source
    module = Path(path).with_suffix("")
    lines = source.splitlines(keepends=True)
    for node in reversed(tree.body):
        if not isinstance(node, ast.ImportFrom) or not node.module or node.level > 1:
            continue
        parts = tuple(node.module.split("."))
        if node.level and len(parts) != 1:
            continue
        if module.parts[-len(parts):] != parts:
            continue
        if len(parts) == 1 and not node.level and (module.parent / "__init__.py").is_file():
            continue  # Absolute imports in a package may refer to a different top-level module.
        if not all(a.name in local_names and a.asname in (None, a.name) for a in node.names):
            continue
        text = "".join(lines[node.lineno - 1:node.end_lineno])
        if "#" not in text and ";" not in text:
            del lines[node.lineno - 1:node.end_lineno]
    return "".join(lines)


def _remove_shadowed_and_duplicate_generated_imports(
    generated_files: list[tuple[str, str, str]],
    project_root: str,
) -> list[tuple[str, str, str]]:
    """Collapse exact adjacent imports in generated code without choosing between providers.

    Importing two submodules binds the same package name. Distinct providers and
    unresolved names belong to the import repair pass, which has resolution evidence.
    """
    updated = []
    for path, original, source in generated_files:
        try:
            tree = ast.parse(source, filename=path)
        except (SyntaxError, ValueError):
            updated.append((path, original, source))
            continue
        lines = source.splitlines(keepends=True)
        previous = None
        for node in tree.body:
            if not isinstance(node, (ast.Import, ast.ImportFrom)) or node.lineno != node.end_lineno:
                previous = None
                continue
            line = lines[node.lineno - 1]
            text = line.rstrip("\r\n")
            if (
                text == previous and "#" not in text and ";" not in text and "*" not in text
                and text + "\n" + text not in original
            ):
                lines[node.lineno - 1] = ""
            previous = text
        updated.append((path, original, "".join(lines)))
    return updated
