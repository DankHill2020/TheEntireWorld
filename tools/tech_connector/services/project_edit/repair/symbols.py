"""Apply generated class, class set, and callable edits."""
from __future__ import annotations

import ast
import os
import re
import textwrap
from pathlib import Path
from typing import Any

from tech_connector.services.project_edit.source.formatting import _format_generated_long_statements
from tech_connector.services.project_edit.source.imports import resolve_project_edit_standard_library_symbols
from tech_connector.services.project_edit.source.patches import _edit_python_symbol_source
from tech_connector.services.project_edit.source.symbols import (
    _unresolved_generated_names,
    resolve_project_edit_cross_file_symbols,
)
from tech_connector.services.project_edit.validation.hosts import _HOST_RUNTIME_MODULES
from tech_connector.services.project_edit.validation.widgets import (
    _is_placeholder_callable,
    _verified_installed_qt_symbol,
)


def apply_project_edit_generated_class_repair(
    generated_files: list[tuple[str, str, str]],
    *,
    path: str,
    class_name: str,
    replacement_response: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Splice one complete class replacement into a newly generated module."""

    replacement = str(replacement_response or "").strip()
    replacement = re.sub(r"^```(?:python|py)?\s*", "", replacement, flags=re.IGNORECASE)
    replacement = re.sub(r"\s*```$", "", replacement)
    try:
        replacement_tree = ast.parse(
            textwrap.dedent(replacement),
            filename=f"<class-repair:{class_name}>",
        )
    except SyntaxError as exc:
        return generated_files, [f"Class repair did not parse: {exc}"]
    declarations = [
        node
        for node in replacement_tree.body
        if isinstance(node, ast.ClassDef) and node.name == class_name
    ]
    if len(declarations) != 1:
        return generated_files, [
            f"Class repair must contain exactly one class named {class_name}."
        ]
    class_node = declarations[0]
    placeholders = [
        node.name
        for node in class_node.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and _is_placeholder_callable(node)
    ]
    if placeholders:
        return generated_files, [
            f"Class repair contains placeholder methods: {', '.join(placeholders)}"
        ]
    replacement_lines = textwrap.dedent(replacement).splitlines()
    class_start = min(
        [class_node.lineno, *(decorator.lineno for decorator in class_node.decorator_list)]
    )
    class_source = _format_generated_long_statements(
        "\n".join(replacement_lines[class_start - 1:class_node.end_lineno])
    ).strip()
    updated = list(generated_files)
    for index, (path_text, original, source) in enumerate(updated):
        if Path(path_text).resolve() != Path(path).resolve():
            continue
        try:
            unresolved_before = set(
                _unresolved_generated_names(ast.parse(source, filename=path_text))
            )
        except SyntaxError as exc:
            return generated_files, [f"Generated class owner did not parse: {exc}"]
        matched, corrected, error = _edit_python_symbol_source(
            source,
            target_symbol=class_name,
            replacement=class_source,
            filename=path_text,
            operation="replace_symbol",
        )
        if not matched:
            return generated_files, [
                error or f"Could not replace generated class {class_name}."
            ]
        try:
            corrected_tree = ast.parse(corrected, filename=path_text)
            compile(corrected_tree, path_text, "exec")
        except (SyntaxError, ValueError) as exc:
            return generated_files, [f"Repaired class owner did not compile: {exc}"]
        corrected_records, _fixes = resolve_project_edit_standard_library_symbols(
            [(path_text, original, corrected)]
        )
        corrected = corrected_records[0][2]
        cross_file_records = list(updated)
        cross_file_records[index] = (path_text, original, corrected)
        try:
            inferred_project_root = os.path.commonpath([
                str(Path(record_path).resolve().parent)
                for record_path, _record_original, _record_source in cross_file_records
            ])
        except ValueError:
            inferred_project_root = ""
        if inferred_project_root:
            cross_file_records, _cross_file_fixes = (
                resolve_project_edit_cross_file_symbols(
                    cross_file_records,
                    project_root=inferred_project_root,
                )
            )
            corrected = cross_file_records[index][2]
        corrected_tree = ast.parse(corrected, filename=path_text)
        package_symbols: set[str] = set()
        for package_path, _package_original, package_source in generated_files:
            try:
                package_tree = ast.parse(package_source, filename=package_path)
            except SyntaxError:
                continue
            package_symbols.update(
                node.name
                for node in package_tree.body
                if isinstance(
                    node,
                    (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
                )
            )
        unresolved = sorted(
            (
                set(_unresolved_generated_names(corrected_tree))
                - unresolved_before
            )
            - package_symbols
        )
        unresolved = [
            name for name in unresolved if not _verified_installed_qt_symbol(name)
        ]
        if "hashable" in unresolved:
            class NormalizeHashableAnnotation(ast.NodeTransformer):
                """Replace the invalid lowercase pseudo-type with object.

                :return: AST transformer for repaired class annotations.
                """

                def visit_Name(self, node: ast.Name) -> ast.AST:
                    if node.id == "hashable" and isinstance(node.ctx, ast.Load):
                        return ast.copy_location(
                            ast.Name(id="object", ctx=node.ctx),
                            node,
                        )
                    return node

            corrected_tree = NormalizeHashableAnnotation().visit(corrected_tree)
            ast.fix_missing_locations(corrected_tree)
            corrected = ast.unparse(corrected_tree).rstrip() + "\n"
            compile(corrected_tree, path_text, "exec")
            unresolved.remove("hashable")
        if unresolved:
            return generated_files, [
                "Repaired class owner references undefined names: "
                + ", ".join(unresolved)
            ]
        updated[index] = (path_text, original, corrected)
        return updated, []
    return generated_files, [f"Generated class repair path was not found: {path}"]


def apply_project_edit_generated_class_set_repair(
    generated_files: list[tuple[str, str, str]],
    *,
    class_targets: list[tuple[str, str]],
    replacement_response: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Extract and splice a coherent response as separate class-only patches."""

    raw_text = str(replacement_response or "").strip()
    fenced_blocks = re.findall(
        r"```(?:python|py)?\s*(.*?)```",
        raw_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    candidates = fenced_blocks or [raw_text]
    by_name: dict[str, list[ast.ClassDef]] = {}
    imports_by_name: dict[str, list[ast.Import | ast.ImportFrom]] = {}
    # A parseable prefix is not a complete class replacement.
    for candidate in candidates:
        text = candidate.strip()
        try:
            tree = ast.parse(text, filename="<class-set-repair>")
        except SyntaxError as exc:
            return generated_files, [f"Class-set repair did not parse: {exc}"]
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                by_name.setdefault(node.name, []).append(node)
                imports_by_name.setdefault(node.name, []).extend(
                    import_node
                    for import_node in tree.body
                    if isinstance(import_node, (ast.Import, ast.ImportFrom))
                )
    if len({name for _, name in class_targets}) != len(class_targets):
        return generated_files, ["Ambiguous class names across repair targets. Repair each file separately."]
    missing = [
        name
        for _path, name in class_targets
        if not by_name.get(name)
    ]
    if missing:
        return generated_files, [
            "Class-set repair is missing required target(s): "
            + ", ".join(missing)
        ]
    if any(len(by_name[name]) != 1 for _, name in class_targets):
        return generated_files, ["Multiple declarations returned for the same class repair target."]
    selected_classes = {name: by_name[name][0] for _, name in class_targets}
    updated = generated_files
    for path, class_name in class_targets:
        required_imports = list(dict.fromkeys(
            ast.unparse(node)
            for node in imports_by_name.get(class_name, [])
        ))
        if required_imports:
            preimported = list(updated)
            for index, (path_text, original, source) in enumerate(preimported):
                if Path(path_text).resolve() != Path(path).resolve():
                    continue
                source_tree = ast.parse(source, filename=path_text)
                existing_imports = {
                    ast.unparse(node)
                    for node in source_tree.body
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                }
                missing_imports = [
                    statement
                    for statement in required_imports
                    if statement not in existing_imports
                ]
                if not missing_imports:
                    break
                lines = source.splitlines(keepends=True)
                insertion_line = 0
                for node in source_tree.body:
                    if (
                        isinstance(node, ast.Expr)
                        and isinstance(node.value, ast.Constant)
                        and isinstance(node.value.value, str)
                        and node is source_tree.body[0]
                    ) or isinstance(node, (ast.Import, ast.ImportFrom)):
                        insertion_line = max(
                            insertion_line,
                            int(node.end_lineno or node.lineno),
                        )
                        continue
                    break
                lines[insertion_line:insertion_line] = [
                    statement + "\n" for statement in missing_imports
                ]
                corrected = "".join(lines)
                compile(corrected, path_text, "exec")
                preimported[index] = (path_text, original, corrected)
                break
            updated = preimported
        class_source = _format_generated_long_statements(
            ast.unparse(selected_classes[class_name])
        ).strip()
        updated, errors = apply_project_edit_generated_class_repair(
            updated,
            path=path,
            class_name=class_name,
            replacement_response=class_source,
        )
        if errors:
            return generated_files, errors
    return updated, []


def apply_project_edit_generated_symbol_repair(
    generated_files: list[tuple[str, str, str]],
    *,
    path: str,
    symbol: str,
    replacement_response: str,
    forbidden_names: list[str] | None = None,
    approved_signature: str = "",
    allow_return_annotation_repair: bool = False,
    allow_parameter_annotation_repair: set[str] | None = None,
    preserve_existing_parameter_annotations: bool = False,
    preserve_existing_return_annotation: bool = False,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Parse and splice one model-repaired callable into a generated file."""

    replacement = str(replacement_response or "").strip()
    replacement = re.sub(r"^```(?:python|py)?\s*", "", replacement, flags=re.IGNORECASE)
    replacement = re.sub(r"\s*```$", "", replacement)
    try:
        tree = ast.parse(textwrap.dedent(replacement), filename=f"<repair:{symbol}>")
        compile(tree, f"<repair:{symbol}>", "exec")
    except (SyntaxError, ValueError) as exc:
        return generated_files, [f"Repaired symbol did not parse and compile: {exc}"]
    expected_name = symbol.rsplit(".", 1)[-1]
    definitions = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == expected_name
    ]
    if len(definitions) != 1:
        return generated_files, [f"Repair must return exactly one function named {expected_name}."]
    nested_definitions = [
        node
        for node in ast.walk(definitions[0])
        if node is not definitions[0]
        and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    ]
    is_disposable_test = Path(path).name.startswith("test_")
    existing_nested_names: set[str] = set()
    current_definition: ast.AST | None = None
    for current_path, _original, current_source in generated_files:
        if str(Path(current_path).resolve()) != str(Path(path).resolve()):
            continue
        try:
            current_tree = ast.parse(current_source, filename=current_path)
        except SyntaxError:
            break
        if "." in symbol:
            class_name, method_name = symbol.split(".", 1)
            class_node = next(
                (
                    node
                    for node in current_tree.body
                    if isinstance(node, ast.ClassDef)
                    and node.name == class_name
                ),
                None,
            )
            if class_node is not None:
                current_definition = next(
                    (
                        node
                        for node in class_node.body
                        if isinstance(
                            node,
                            (ast.FunctionDef, ast.AsyncFunctionDef),
                        )
                        and node.name == method_name
                    ),
                    None,
                )
        else:
            current_definition = next(
                (
                    node
                    for node in current_tree.body
                    if isinstance(
                        node,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and node.name == expected_name
                ),
                None,
            )
        if current_definition is not None:
            existing_nested_names = {
                str(getattr(node, "name", "") or "")
                for node in ast.walk(current_definition)
                if node is not current_definition
                and isinstance(
                    node,
                    (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef),
                )
            }
        break
    introduced_nested_classes = [
        node
        for node in nested_definitions
        if isinstance(node, ast.ClassDef)
        if str(getattr(node, "name", "") or "") not in existing_nested_names
    ]
    verification_callable = (
        expected_name in {"run_self_test", "self_test"}
        or expected_name.startswith("test_")
    )
    if (
        introduced_nested_classes
        and not is_disposable_test
        and not verification_callable
    ):
        nested_names = ", ".join(
            sorted({
                str(getattr(node, "name", "") or "")
                for node in introduced_nested_classes
            })
        )
        return generated_files, [
            (
                f"Repair for {expected_name} introduced local class declaration(s): "
                f"{nested_names}. Return only the owned callable implementation; "
                "new classes require their own declared symbol owners."
            )
        ]
    parsed_replacement = textwrap.dedent(replacement)
    replacement_lines = parsed_replacement.splitlines()
    replacement_definition = definitions[0]
    replacement_start = min(
        [int(replacement_definition.lineno)]
        + [
            int(decorator.lineno)
            for decorator in replacement_definition.decorator_list
        ]
    )
    replacement_end = int(
        replacement_definition.end_lineno or replacement_definition.lineno
    )
    replacement = "\n".join(
        replacement_lines[replacement_start - 1:replacement_end]
    ).strip()
    repaired_tree = ast.parse(replacement, filename=f"<repair:{symbol}>")
    repaired_definition = repaired_tree.body[0]
    if current_definition is not None and ast.dump(
        repaired_definition,
        include_attributes=False,
    ) == ast.dump(
        current_definition,
        include_attributes=False,
    ):
        return generated_files, [
            (
                f"Repair response for {symbol} is AST-equivalent to the "
                "rejected source."
            )
        ]
    meaningful_body = [
        statement
        for statement in repaired_definition.body
        if not (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        )
    ]
    if meaningful_body and all(
        isinstance(statement, ast.Pass)
        or (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and statement.value.value is Ellipsis
        )
        for statement in meaningful_body
    ):
        return generated_files, [f"Repaired symbol {expected_name} contains a placeholder pass body."]
    forbidden_set = set(forbidden_names or ())
    retained_forbidden = sorted(
        {
            node.id
            for node in ast.walk(repaired_definition)
            if isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id in forbidden_set
        }
        | {
            node.attr
            for node in ast.walk(repaired_definition)
            if isinstance(node, ast.Attribute)
            and node.attr in forbidden_set
        }
    )
    if retained_forbidden:
        return generated_files, [
            f"Repaired symbol {expected_name} retained proven-invalid names: "
            + ", ".join(retained_forbidden)
        ]

    updated = list(generated_files)
    for index, (path_text, original, source) in enumerate(updated):
        if Path(path_text).resolve() != Path(path).resolve():
            continue
        try:
            owner_tree = ast.parse(source, filename=path_text)
        except SyntaxError as exc:
            source_lines = source.splitlines(keepends=True)
            target_indent = ""
            target_start = -1
            target_end = len(source_lines)
            class_name = symbol.split(".", 1)[0] if "." in symbol else ""
            class_indent = -1
            active_class = ""
            for line_index, line in enumerate(source_lines):
                stripped = line.lstrip()
                if not stripped:
                    continue
                indent_text = line[:len(line) - len(stripped)]
                indent_size = len(indent_text.expandtabs(4))
                class_match = re.match(
                    r"class\s+([A-Za-z_][A-Za-z0-9_]*)\b",
                    stripped,
                )
                if class_match:
                    active_class = class_match.group(1)
                    class_indent = indent_size
                    continue
                if active_class and indent_size <= class_indent:
                    active_class = ""
                    class_indent = -1
                function_match = re.match(
                    rf"(?:async\s+)?def\s+{re.escape(expected_name)}\s*\(",
                    stripped,
                )
                if not function_match:
                    continue
                if class_name and active_class != class_name:
                    continue
                if not class_name and active_class:
                    continue
                target_indent = indent_text
                target_start = line_index
                while (
                    target_start > 0
                    and source_lines[target_start - 1].lstrip().startswith("@")
                    and source_lines[target_start - 1].startswith(target_indent)
                ):
                    target_start -= 1
                for following_index in range(line_index + 1, len(source_lines)):
                    following = source_lines[following_index]
                    if not following.strip():
                        continue
                    following_indent = len(following) - len(following.lstrip())
                    if following_indent <= len(target_indent):
                        target_end = following_index
                        break
                break
            if target_start < 0:
                return generated_files, [
                    f"Generated repair owner did not parse and lexical owner "
                    f"{symbol} was not found: {exc}"
                ]
            indented_replacement = "\n".join(
                target_indent + line if line.strip() else ""
                for line in replacement.splitlines()
            ).rstrip() + "\n"
            corrected = "".join([
                *source_lines[:target_start],
                indented_replacement,
                *source_lines[target_end:],
            ])
            try:
                compile(ast.parse(corrected, filename=path_text), path_text, "exec")
            except (SyntaxError, ValueError) as repaired_exc:
                return generated_files, [
                    f"Lexical repair for {symbol} did not restore module syntax: "
                    f"{repaired_exc}"
                ]
            updated[index] = (path_text, original, corrected)
            return updated, []
        symbol_parts = symbol.split(".")
        if len(symbol_parts) == 2:
            owner_class = next(
                (
                    node
                    for node in owner_tree.body
                    if isinstance(node, ast.ClassDef) and node.name == symbol_parts[0]
                ),
                None,
            )
            original_definitions = [
                node
                for node in (owner_class.body if owner_class is not None else [])
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == expected_name
            ]
        else:
            original_definitions = [
                node
                for node in owner_tree.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == expected_name
            ]
        if len(original_definitions) != 1:
            return generated_files, [
                f"Generated repair owner does not contain exactly one {expected_name} callable."
            ]
        original_definition = original_definitions[0]
        def argument_shape(arguments: ast.arguments) -> tuple[Any, ...]:
            return (
                tuple(item.arg for item in arguments.posonlyargs),
                tuple(item.arg for item in arguments.args),
                arguments.vararg.arg if arguments.vararg else "",
                tuple(item.arg for item in arguments.kwonlyargs),
                arguments.kwarg.arg if arguments.kwarg else "",
                tuple(
                    ast.dump(item, include_attributes=False)
                    for item in arguments.defaults
                ),
                tuple(
                    ast.dump(item, include_attributes=False)
                    if item is not None else ""
                    for item in arguments.kw_defaults
                ),
            )

        approved_definition: ast.FunctionDef | ast.AsyncFunctionDef | None = None
        if approved_signature:
            try:
                approved_tree = ast.parse(
                    approved_signature.rstrip().rstrip(":")
                    + ":\n    pass",
                    filename=f"<approved:{symbol}>",
                )
                approved_candidate = approved_tree.body[0]
                if isinstance(
                    approved_candidate,
                    (ast.FunctionDef, ast.AsyncFunctionDef),
                ):
                    approved_definition = approved_candidate
            except (IndexError, SyntaxError):
                approved_definition = None

        def positional_parameter_names(
            definition: ast.FunctionDef | ast.AsyncFunctionDef,
        ) -> list[str]:
            return [
                *[item.arg for item in definition.args.posonlyargs],
                *[item.arg for item in definition.args.args],
                *[item.arg for item in definition.args.kwonlyargs],
                *([definition.args.vararg.arg] if definition.args.vararg else []),
                *([definition.args.kwarg.arg] if definition.args.kwarg else []),
            ]

        if (
            approved_definition is not None
            and argument_shape(original_definition.args)
            != argument_shape(approved_definition.args)
        ):
            repaired_names = positional_parameter_names(repaired_definition)
            approved_names = positional_parameter_names(approved_definition)
            if len(repaired_names) == len(approved_names):
                repaired_parameters = [
                    *repaired_definition.args.posonlyargs,
                    *repaired_definition.args.args,
                    *repaired_definition.args.kwonlyargs,
                    *([repaired_definition.args.vararg] if repaired_definition.args.vararg else []),
                    *([repaired_definition.args.kwarg] if repaired_definition.args.kwarg else []),
                ]
                approved_parameters = [
                    *approved_definition.args.posonlyargs,
                    *approved_definition.args.args,
                    *approved_definition.args.kwonlyargs,
                    *([approved_definition.args.vararg] if approved_definition.args.vararg else []),
                    *([approved_definition.args.kwarg] if approved_definition.args.kwarg else []),
                ]
                rename_map = {
                    source_name: target_name
                    for source_name, target_name in zip(
                        repaired_names,
                        approved_names,
                    )
                    if source_name != target_name
                }

                class _ApprovedParameterRename(ast.NodeTransformer):
                    def visit_Name(self, node: ast.Name) -> ast.AST:
                        node.id = rename_map.get(node.id, node.id)
                        return node

                    def visit_arg(self, node: ast.arg) -> ast.AST:
                        node.arg = rename_map.get(node.arg, node.arg)
                        return self.generic_visit(node)

                    def visit_keyword(self, node: ast.keyword) -> ast.AST:
                        if node.arg:
                            node.arg = rename_map.get(node.arg, node.arg)
                        return self.generic_visit(node)

                transformer = _ApprovedParameterRename()
                repaired_definition.body = [
                    transformer.visit(statement)
                    for statement in repaired_definition.body
                ]
                if (
                    repaired_definition.body
                    and isinstance(repaired_definition.body[0], ast.Expr)
                    and isinstance(repaired_definition.body[0].value, ast.Constant)
                    and isinstance(repaired_definition.body[0].value.value, str)
                ):
                    docstring = repaired_definition.body[0].value.value
                    for source_name, target_name in rename_map.items():
                        docstring = docstring.replace(
                            f":param {source_name}:",
                            f":param {target_name}:",
                        )
                    repaired_definition.body[0].value.value = docstring
                for repaired_parameter, approved_parameter in zip(
                    repaired_parameters,
                    approved_parameters,
                ):
                    approved_parameter.annotation = repaired_parameter.annotation
                repaired_definition.args = approved_definition.args
                approved_return = repaired_definition.returns
                repaired_definition.returns = approved_return
                ast.fix_missing_locations(repaired_tree)
                replacement = ast.unparse(repaired_tree).rstrip() + "\n"
                repaired_definition = repaired_tree.body[0]
        approved_signature_correction = bool(
            approved_definition is not None
            and argument_shape(original_definition.args)
            != argument_shape(approved_definition.args)
            and argument_shape(repaired_definition.args)
            == argument_shape(approved_definition.args)
        )
        if (
            original_definition.decorator_list
            and not repaired_definition.decorator_list
            and not approved_signature_correction
        ):
            original_decorators = [
                ast.get_source_segment(source, decorator) or ast.unparse(decorator)
                for decorator in original_definition.decorator_list
            ]
            replacement = "\n".join([
                *(
                    decorator
                    if decorator.lstrip().startswith("@")
                    else "@" + decorator
                    for decorator in original_decorators
                ),
                replacement,
            ])
            repaired_tree = ast.parse(
                replacement,
                filename=f"<repair:{symbol}>",
            )
            repaired_definition = repaired_tree.body[0]
        if isinstance(original_definition, ast.AsyncFunctionDef) != isinstance(
            repaired_definition, ast.AsyncFunctionDef
        ):
            return generated_files, [f"Repair changed async form for {symbol}."]

        if argument_shape(original_definition.args) != argument_shape(
            repaired_definition.args
        ) and not approved_signature_correction:
            return generated_files, [f"Repair changed the callable signature for {symbol}."]

        original_parameters = [
            *original_definition.args.posonlyargs,
            *original_definition.args.args,
            *original_definition.args.kwonlyargs,
            *(
                [original_definition.args.vararg]
                if original_definition.args.vararg
                else []
            ),
            *(
                [original_definition.args.kwarg]
                if original_definition.args.kwarg
                else []
            ),
        ]
        repaired_parameters = [
            *repaired_definition.args.posonlyargs,
            *repaired_definition.args.args,
            *repaired_definition.args.kwonlyargs,
            *(
                [repaired_definition.args.vararg]
                if repaired_definition.args.vararg
                else []
            ),
            *(
                [repaired_definition.args.kwarg]
                if repaired_definition.args.kwarg
                else []
            ),
        ]
        restored_parameter_annotations = False
        for original_parameter, repaired_parameter in zip(
            original_parameters,
            repaired_parameters,
        ):
            original_annotation_text = (
                ast.unparse(original_parameter.annotation)
                if original_parameter.annotation is not None
                else ""
            )
            explicitly_invalid_annotation = (
                original_parameter.arg in (allow_parameter_annotation_repair or set())
                and original_parameter.annotation is not None
                and any(
                    (
                        isinstance(child, ast.Name)
                        and child.id in {"Any", "object"}
                    )
                    or (
                        isinstance(child, ast.Attribute)
                        and child.attr == "Any"
                    )
                    for child in ast.walk(original_parameter.annotation)
                )
                and repaired_parameter.annotation is not None
                and not any(
                    (
                        isinstance(child, ast.Name)
                        and child.id in {"Any", "object"}
                    )
                    or (
                        isinstance(child, ast.Attribute)
                        and child.attr == "Any"
                    )
                    for child in ast.walk(repaired_parameter.annotation)
                )
            )
            if (
                original_parameter.annotation is not None
                and (
                    repaired_parameter.annotation is None
                    or any(
                        isinstance(child, ast.Name) and child.id == "Any"
                        for child in ast.walk(repaired_parameter.annotation)
                    )
                )
                and preserve_existing_parameter_annotations
            ):
                repaired_parameter.annotation = ast.parse(
                    original_annotation_text, mode="eval"
                ).body
                restored_parameter_annotations = True
                continue
            if (
                original_parameter.annotation is not None
                and original_annotation_text not in {"Any", "object"}
                and not explicitly_invalid_annotation
                and (
                    repaired_parameter.annotation is None
                    or ast.dump(
                        original_parameter.annotation,
                        include_attributes=False,
                    )
                    != ast.dump(
                        repaired_parameter.annotation,
                        include_attributes=False,
                    )
                )
            ):
                if preserve_existing_parameter_annotations:
                    repaired_parameter.annotation = ast.parse(
                        original_annotation_text, mode="eval"
                    ).body
                    restored_parameter_annotations = True
                    continue
                return generated_files, [
                    f"Repair changed the annotation for "
                    f"{symbol}.{original_parameter.arg}."
                ]
        if restored_parameter_annotations:
            # The approved callable interface wins over incidental model edits.
            # Salvage the behavioral repair without accepting a type change.
            replacement = ast.unparse(repaired_definition)
        original_return = (
            ast.dump(original_definition.returns, include_attributes=False)
            if original_definition.returns is not None
            else ""
        )
        repaired_return = (
            ast.dump(repaired_definition.returns, include_attributes=False)
            if repaired_definition.returns is not None
            else ""
        )
        original_return_text = (
            ast.unparse(original_definition.returns)
            if original_definition.returns is not None
            else ""
        )
        repaired_return_text = (
            ast.unparse(repaired_definition.returns)
            if repaired_definition.returns is not None
            else ""
        )
        return_container_aliases = {
            "Tuple": "tuple",
            "List": "list",
            "Dict": "dict",
            "Set": "set",
        }
        original_container = original_return_text.split("[", 1)[0]
        repaired_container = repaired_return_text.split("[", 1)[0]
        coarse_container_return = bool(
            original_container in {"tuple", "list", "dict", "set"}
            and "[" in original_return_text
            and any(token in original_return_text for token in ("object", "Any"))
            and return_container_aliases.get(repaired_container, repaired_container)
            == original_container
        )
        if (
            original_return
            and (
                repaired_definition.returns is None
                or any(
                    isinstance(child, ast.Name) and child.id == "Any"
                    for child in ast.walk(repaired_definition.returns)
                )
            )
            and preserve_existing_return_annotation
        ):
            repaired_definition.returns = ast.parse(
                original_return_text, mode="eval"
            ).body
            replacement = ast.unparse(repaired_definition)
            repaired_return = ast.dump(
                repaired_definition.returns,
                include_attributes=False,
            )
            repaired_return_text = ast.unparse(repaired_definition.returns)
        if (
            original_return
            and original_return_text not in {"Any", "object"}
            and original_return != repaired_return
            and str(original or "").strip()
            and not coarse_container_return
            and not allow_return_annotation_repair
        ):
            if preserve_existing_return_annotation:
                repaired_definition.returns = ast.parse(
                    original_return_text, mode="eval"
                ).body
                replacement = ast.unparse(repaired_definition)
            else:
                return generated_files, [f"Repair changed the return annotation for {symbol}."]
        if [
            ast.dump(item, include_attributes=False)
            for item in original_definition.decorator_list
        ] != [
            ast.dump(item, include_attributes=False)
            for item in repaired_definition.decorator_list
        ]:
            return generated_files, [f"Repair changed decorators for {symbol}."]
        unresolved_before = set(_unresolved_generated_names(owner_tree))
        matched, corrected, error = _edit_python_symbol_source(
            source,
            target_symbol=symbol,
            replacement=replacement,
            filename=path_text,
            operation="replace_symbol",
        )
        if not matched:
            return generated_files, [error or f"Could not replace generated symbol {symbol}."]
        try:
            formatted = _format_generated_long_statements(corrected)
            if ast.dump(ast.parse(formatted), include_attributes=False) == ast.dump(
                ast.parse(corrected), include_attributes=False
            ):
                corrected = formatted
            corrected_tree = ast.parse(corrected, filename=path_text)
            compile(corrected_tree, path_text, "exec")
        except (SyntaxError, ValueError) as exc:
            return generated_files, [f"Repaired owner module did not compile: {exc}"]
        introduced_unresolved = sorted(
            set(_unresolved_generated_names(corrected_tree)) - unresolved_before
        )
        introduced_unresolved = [
            name
            for name in introduced_unresolved
            if not _verified_installed_qt_symbol(name)
        ]
        introduced_unresolved = [
            name
            for name in introduced_unresolved
            if name.split(".", 1)[0] not in _HOST_RUNTIME_MODULES
        ]
        if introduced_unresolved:
            resolved_records, _import_fixes = (
                resolve_project_edit_standard_library_symbols([
                    (path_text, original, corrected)
                ])
            )
            corrected = resolved_records[0][2]
            corrected_tree = ast.parse(corrected, filename=path_text)
            compile(corrected_tree, path_text, "exec")
            introduced_unresolved = sorted(
                set(_unresolved_generated_names(corrected_tree)) - unresolved_before
            )
        invented_exceptions = {
            name
            for name in introduced_unresolved
            if name.endswith(("Error", "Exception"))
        }
        if introduced_unresolved and invented_exceptions == set(introduced_unresolved):
            class _UseRuntimeError(ast.NodeTransformer):
                def visit_Name(self, child: ast.Name) -> ast.AST:
                    if (
                        isinstance(child.ctx, ast.Load)
                        and child.id in invented_exceptions
                    ):
                        return ast.copy_location(
                            ast.Name(id="RuntimeError", ctx=child.ctx),
                            child,
                        )
                    return child

            corrected_tree = _UseRuntimeError().visit(corrected_tree)
            ast.fix_missing_locations(corrected_tree)
            corrected = ast.unparse(corrected_tree).rstrip() + "\n"
            compile(corrected_tree, path_text, "exec")
            introduced_unresolved = sorted(
                set(_unresolved_generated_names(corrected_tree)) - unresolved_before
            )
        if introduced_unresolved and len(updated) > 1:
            try:
                candidate_paths = [
                    Path(record[0]).resolve() for record in updated
                ]
                project_root = Path(os.path.commonpath([
                    str(candidate.parent) for candidate in candidate_paths
                ]))
                while (project_root / "__init__.py").is_file():
                    project_root = project_root.parent
                cross_file_records, _cross_file_fixes = (
                    resolve_project_edit_cross_file_symbols(
                        [
                            (record_path, record_original,
                             corrected if record_index == index else record_source)
                            for record_index, (
                                record_path, record_original, record_source
                            ) in enumerate(updated)
                        ],
                        project_root=str(project_root),
                    )
                )
                corrected = cross_file_records[index][2]
                corrected_tree = ast.parse(corrected, filename=path_text)
                compile(corrected_tree, path_text, "exec")
                introduced_unresolved = sorted(
                    set(_unresolved_generated_names(corrected_tree))
                    - unresolved_before
                )
            except (OSError, ValueError, SyntaxError):
                pass
        if introduced_unresolved:
            return generated_files, [
                "Repaired owner module introduces undefined names: "
                + ", ".join(introduced_unresolved)
            ]
        updated[index] = (path_text, original, corrected)
        return updated, []
    return generated_files, [f"Generated repair path was not found: {path}"]
