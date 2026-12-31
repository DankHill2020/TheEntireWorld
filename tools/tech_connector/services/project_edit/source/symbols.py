"""Resolve missing symbols and summarize generated interfaces."""
from __future__ import annotations

import ast
import builtins
import re
import textwrap
from pathlib import Path

from tech_connector.services.project_edit.validation.requirements import _callable_definition_map


def _parse_repair_source(path: str, source: str) -> ast.Module | None:
    """Return a syntax tree for a repair pass, or None for invalid Python."""
    try:
        return ast.parse(source, filename=path)
    except SyntaxError:
        return None


def _render_repaired_source(tree: ast.AST) -> str:
    """Fill locations on inserted nodes and emit exactly one final newline."""
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _find_repair_method(
    tree: ast.Module, owner: str,
) -> tuple[ast.ClassDef | None, ast.FunctionDef | ast.AsyncFunctionDef | None]:
    """Match the first direct method on the first top-level class with this name."""
    class_name, _, method_name = owner.partition(".")
    for class_node in tree.body:
        if isinstance(class_node, ast.ClassDef) and class_node.name == class_name:
            for method in class_node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)) and method.name == method_name:
                    return class_node, method
            return class_node, None
    return None, None


def _dotted_name(node: ast.AST, *, direct: bool = False, root: str | None = None) -> str:
    """Return a dotted name or suffix. Direct paths require a named base and a member."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if direct or root is not None:
        if not parts or not isinstance(node, ast.Name):
            return ""
        if root is not None and node.id != root:
            return ""
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _render_ast_arguments(arguments: ast.arguments, *, drop_first: bool = False) -> str:
    positional = [*arguments.posonlyargs, *arguments.args]
    if drop_first and positional:
        positional = positional[1:]
    defaults_offset = len(positional) - len(arguments.defaults)
    rendered: list[str] = []
    for index, argument in enumerate(positional):
        value = argument.arg
        default_index = index - defaults_offset
        if default_index >= 0:
            value += "=" + ast.unparse(arguments.defaults[default_index])
        rendered.append(value)
    if arguments.vararg:
        rendered.append("*" + arguments.vararg.arg)
    elif arguments.kwonlyargs:
        rendered.append("*")
    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        value = argument.arg
        if default is not None:
            value += "=" + ast.unparse(default)
        rendered.append(value)
    if arguments.kwarg:
        rendered.append("**" + arguments.kwarg.arg)
    return "(" + ", ".join(rendered) + ")"


def summarize_project_edit_generated_interface(path: str, source: str) -> str:
    """Render a compact AST readback for the next incremental file worker."""

    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError:
        return f"{Path(path).name}: interface unavailable because source did not parse"

    entries: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_"):
                continue
            entries.append(f"{node.name}{_render_ast_arguments(node.args)}")
        elif isinstance(node, ast.ClassDef):
            dataclass_declared = any(
                isinstance(decorator, ast.Name) and decorator.id == "dataclass"
                or isinstance(decorator, ast.Attribute) and decorator.attr == "dataclass"
                or isinstance(decorator, ast.Call) and (
                    isinstance(decorator.func, ast.Name)
                    and decorator.func.id == "dataclass"
                    or isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "dataclass"
                )
                for decorator in node.decorator_list
            )
            dataclass_fields = [
                child
                for child in node.body
                if isinstance(child, ast.AnnAssign)
                and isinstance(child.target, ast.Name)
                and not (
                    isinstance(child.annotation, ast.Subscript)
                    and isinstance(child.annotation.value, (ast.Name, ast.Attribute))
                    and (
                        child.annotation.value.id
                        if isinstance(child.annotation.value, ast.Name)
                        else child.annotation.value.attr
                    ) == "ClassVar"
                )
            ] if dataclass_declared else []
            constructor = next(
                (
                    child
                    for child in node.body
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and child.name == "__init__"
                ),
                None,
            )
            class_signature = (
                _render_ast_arguments(constructor.args, drop_first=True)
                if constructor is not None
                else "(" + ", ".join(
                    f"{field.target.id}: {ast.unparse(field.annotation)}"
                    + (" = ..." if field.value is not None else "")
                    for field in dataclass_fields
                ) + ")"
                if dataclass_declared
                else "()"
            )
            entries.append(f"{node.name}{class_signature}")
            entries.extend(
                f"{node.name}.{field.target.id}: {ast.unparse(field.annotation)}"
                for field in dataclass_fields
                if not (
                    isinstance(field.annotation, ast.Subscript)
                    and isinstance(field.annotation.value, (ast.Name, ast.Attribute))
                    and (
                        field.annotation.value.id
                        if isinstance(field.annotation.value, ast.Name)
                        else field.annotation.value.attr
                    ) == "InitVar"
                )
            )
            entries.extend(
                f"{node.name}.{child.name}{_render_ast_arguments(child.args, drop_first=True)}"
                for child in node.body
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef))
                and not child.name.startswith("_")
            )
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            value = node.value
            for target in targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    try:
                        rendered_value = repr(ast.literal_eval(value))
                    except (TypeError, ValueError):
                        rendered_value = "<computed>"
                    entries.append(f"{target.id}={rendered_value}")
    return f"{Path(path).name}: " + ("; ".join(entries) if entries else "(no public API)")


def _unresolved_generated_names_by_callable(tree: ast.AST) -> dict[int, list[str]]:
    """Return unresolved names for each callable independently."""

    module_names = set(dir(builtins)) | {
        "__builtins__", "__cached__", "__doc__", "__file__",
        "__loader__", "__name__", "__package__", "__spec__",
    }
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            module_names.add(node.name)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            module_names.update(alias.asname or alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            module_names.update(
                child.id
                for target in targets
                for child in ast.walk(target)
                if isinstance(child, ast.Name)
            )

    parent_by_node = {
        id(child): parent
        for parent in ast.walk(tree)
        for child in ast.iter_child_nodes(parent)
    }
    def has_enclosing_function(node: ast.AST) -> bool:
        parent = parent_by_node.get(id(node))
        while parent is not None:
            if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                return True
            parent = parent_by_node.get(id(parent))
        return False

    unresolved_by_callable: dict[int, list[str]] = {}
    for function in [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not has_enclosing_function(node)
    ]:
        arguments = (
            list(function.args.posonlyargs)
            + list(function.args.args)
            + list(function.args.kwonlyargs)
            + ([function.args.vararg] if function.args.vararg else [])
            + ([function.args.kwarg] if function.args.kwarg else [])
        )
        local_names = {argument.arg for argument in arguments}
        for node in ast.walk(function):
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                local_names.add(node.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                local_names.update(alias.asname or alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                local_names.add(node.name)
            elif isinstance(node, ast.Lambda):
                local_names.update(
                    argument.arg
                    for argument in (
                        list(node.args.posonlyargs)
                        + list(node.args.args)
                        + list(node.args.kwonlyargs)
                        + ([node.args.vararg] if node.args.vararg else [])
                        + ([node.args.kwarg] if node.args.kwarg else [])
                    )
                )
            elif (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node is not function
            ):
                local_names.add(node.name)
                local_names.update(
                    argument.arg
                    for argument in (
                        list(node.args.posonlyargs)
                        + list(node.args.args)
                        + list(node.args.kwonlyargs)
                        + ([node.args.vararg] if node.args.vararg else [])
                        + ([node.args.kwarg] if node.args.kwarg else [])
                    )
                )
            elif isinstance(node, ast.ClassDef):
                local_names.add(node.name)
        unresolved_body = {
            node.id
            for node in ast.walk(function)
            if isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id not in local_names
            and node.id not in module_names
        }
        # Function signatures are evaluated in the enclosing/module scope,
        # before any import inside the body runs. Do not let a local typing
        # import hide an unresolved public annotation such as `-> Tuple[...]`.
        annotation_roots = [
            *(argument.annotation for argument in arguments
              if argument.annotation is not None),
            *([function.returns] if function.returns is not None else []),
        ]
        unresolved_signatures = {
            child.id
            for annotation in annotation_roots
            for child in ast.walk(annotation)
            if isinstance(child, ast.Name) and child.id not in module_names
        }
        unresolved_by_callable[id(function)] = sorted(
            unresolved_body | unresolved_signatures
        )
    return unresolved_by_callable


def _unresolved_generated_names(tree: ast.AST) -> list[str]:
    """Return obvious undefined globals without importing generated modules."""

    return sorted({
        name
        for names in _unresolved_generated_names_by_callable(tree).values()
        for name in names
    })


def resolve_project_edit_cross_file_symbols(
    generated_files: list[tuple[str, str, str]],
    *,
    project_root: str,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Wire uniquely owned generated symbols into callables that reference them."""

    root = Path(project_root).resolve()
    module_by_path: dict[str, str] = {}
    owners: dict[str, list[str]] = {}
    modules_by_binding: dict[str, list[str]] = {}
    trees: dict[str, ast.Module] = {}
    for path_text, _original, generated in generated_files:
        try:
            module = ".".join(Path(path_text).resolve().relative_to(root).with_suffix("").parts)
            tree = ast.parse(generated, filename=path_text)
        except (ValueError, SyntaxError):
            continue
        module_by_path[path_text] = module
        modules_by_binding.setdefault(module.rsplit(".", 1)[-1], []).append(module)
        trees[path_text] = tree
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                owners.setdefault(node.name, []).append(module)

    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        tree = trees.get(path_text)
        module = module_by_path.get(path_text)
        if tree is None or module is None:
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
        uniquely_owned = {
            name: modules[0]
            for name, modules in owners.items()
            if name in unresolved and len(modules) == 1 and modules[0] != module
        }
        uniquely_owned_modules = {
            name: modules[0]
            for name, modules in modules_by_binding.items()
            if name in unresolved
            and len(modules) == 1
            and modules[0] != module
            and name not in uniquely_owned
        }
        if not uniquely_owned and not uniquely_owned_modules:
            continue
        lines = source.splitlines(keepends=True)
        edits: list[tuple[int, str]] = []
        callables = [
            node for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        definition_time_module_aliases: set[str] = set()
        for function in callables:
            definition_expressions: list[ast.AST] = [
                *function.decorator_list,
                *function.args.defaults,
                *[
                    value
                    for value in function.args.kw_defaults
                    if value is not None
                ],
                *[
                    argument.annotation
                    for argument in [
                        *function.args.posonlyargs,
                        *function.args.args,
                        *function.args.kwonlyargs,
                        *([function.args.vararg] if function.args.vararg else []),
                        *([function.args.kwarg] if function.args.kwarg else []),
                    ]
                    if argument.annotation is not None
                ],
                *([function.returns] if function.returns is not None else []),
            ]
            definition_time_module_aliases.update(
                child.id
                for expression in definition_expressions
                for child in ast.walk(expression)
                if isinstance(child, ast.Name)
                and child.id in uniquely_owned_modules
            )
        for class_node in (
            node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
        ):
            definition_time_module_aliases.update(
                child.id
                for expression in [
                    *class_node.bases,
                    *class_node.decorator_list,
                    *[keyword.value for keyword in class_node.keywords],
                ]
                for child in ast.walk(expression)
                if isinstance(child, ast.Name)
                and child.id in uniquely_owned_modules
            )
        if definition_time_module_aliases:
            insertion_line = 0
            for statement in tree.body:
                if (
                    isinstance(statement, ast.Expr)
                    and isinstance(statement.value, ast.Constant)
                    and isinstance(statement.value.value, str)
                    and statement is tree.body[0]
                ) or isinstance(statement, (ast.Import, ast.ImportFrom)):
                    insertion_line = max(
                        insertion_line,
                        int(statement.end_lineno or statement.lineno),
                    )
                    continue
                break
            imports = "".join(
                f"import {uniquely_owned_modules[name]} as {name}\n"
                for name in sorted(definition_time_module_aliases)
            )
            edits.append((insertion_line, imports))
            fixes.extend(
                f"{Path(path_text).name}:<module> -> "
                f"{uniquely_owned_modules[name]} as {name}"
                for name in sorted(definition_time_module_aliases)
            )
        for function in callables:
            used = sorted({
                node.id
                for node in ast.walk(function)
                if isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id in uniquely_owned
            })
            used_modules = sorted({
                node.id
                for node in ast.walk(function)
                if isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id in uniquely_owned_modules
                and node.id not in definition_time_module_aliases
            })
            if not used and not used_modules:
                continue
            insertion_line = function.lineno
            if function.body:
                first = function.body[0]
                insertion_line = first.lineno - 1
                if (
                    isinstance(first, ast.Expr)
                    and isinstance(first.value, ast.Constant)
                    and isinstance(first.value.value, str)
                ):
                    insertion_line = int(first.end_lineno or first.lineno)
            indent = " " * (int(function.col_offset or 0) + 4)
            imports = "".join(
                f"{indent}from {uniquely_owned[name]} import {name}\n"
                for name in used
            )
            imports += "".join(
                f"{indent}import {uniquely_owned_modules[name]} as {name}\n"
                for name in used_modules
            )
            edits.append((insertion_line, imports))
            fixes.extend(
                f"{Path(path_text).name}:{function.name} -> {uniquely_owned[name]}.{name}"
                for name in used
            )
            fixes.extend(
                f"{Path(path_text).name}:{function.name} -> {uniquely_owned_modules[name]} as {name}"
                for name in used_modules
            )
        for insertion_line, import_text in sorted(edits, reverse=True):
            lines[insertion_line:insertion_line] = [import_text]
        updated[index] = (path_text, original, "".join(lines))
    return updated, fixes


def apply_project_edit_missing_symbol(
    source: str,
    *,
    path: str,
    symbol: str,
    response: str,
    objective: str = "",
) -> tuple[str, list[str]]:
    """Insert one validated missing module declaration before its entry point."""

    text = str(response or "").strip()
    text = re.sub(r"^```(?:python|py)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    try:
        tree = ast.parse(text, filename=f"<missing:{symbol}>")
    except SyntaxError as exc:
        return source, [f"Missing symbol {symbol} did not parse: {exc}"]
    declarations = [
        node
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == symbol
    ]
    declaration: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef
    container_name = ""
    if len(declarations) == 1 and len(tree.body) == 1:
        declaration = declarations[0]
    elif len(tree.body) == 1 and isinstance(tree.body[0], ast.ClassDef):
        container = tree.body[0]
        member_declarations = [
            node
            for node in container.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == symbol
        ]
        if len(member_declarations) != 1:
            return source, [
                f"Missing symbol repair must return exactly one top-level declaration named {symbol}."
            ]
        declaration = member_declarations[0]
        container_name = container.name
    else:
        return source, [
            f"Missing symbol repair must return exactly one top-level declaration named {symbol}."
        ]
    placeholder_callables = [
        name
        for name, node in _callable_definition_map(tree).items()
        if any(
            isinstance(statement, ast.Pass)
            or (
                isinstance(statement, ast.Expr)
                and isinstance(statement.value, ast.Constant)
                and statement.value.value is Ellipsis
            )
            for statement in node.body
        )
    ]
    if placeholder_callables:
        return source, [
            f"Missing symbol {symbol} contains placeholder callables: "
            + ", ".join(placeholder_callables)
        ]
    declaration_source = ast.get_source_segment(text, declaration) or ast.unparse(declaration)
    try:
        owner_tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        return source, [f"Missing symbol owner did not parse: {exc}"]
    source_lines = source.rstrip().splitlines()
    if container_name:
        owner_containers = [
            node
            for node in owner_tree.body
            if isinstance(node, ast.ClassDef) and node.name == container_name
        ]
        if len(owner_containers) != 1:
            return source, [
                f"Missing member {symbol} requires one existing class named {container_name}."
            ]
        owner_container = owner_containers[0]
        existing_members = [
            node
            for node in owner_container.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == symbol
        ]
        member_source = textwrap.indent(declaration_source.strip(), " " * 4)
        if existing_members:
            existing = existing_members[0]
            start = int(existing.lineno) - 1
            decorators = list(getattr(existing, "decorator_list", []) or [])
            if decorators:
                start = min(int(item.lineno) for item in decorators) - 1
            end = int(existing.end_lineno)
            inserted_lines = [
                *source_lines[:start],
                *member_source.splitlines(),
                *source_lines[end:],
            ]
        else:
            insertion_index = int(owner_container.end_lineno)
            inserted_lines = [
                *source_lines[:insertion_index],
                "",
                *member_source.splitlines(),
                *source_lines[insertion_index:],
            ]
        corrected = "\n".join(inserted_lines).strip() + "\n"
        try:
            compile(ast.parse(corrected, filename=path), path, "exec")
        except (SyntaxError, ValueError) as exc:
            return source, [f"Missing member {container_name}.{symbol} did not integrate: {exc}"]
        return corrected, []

    existing_declarations = [
        node
        for node in owner_tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == symbol
    ]
    main_nodes = [
        node
        for node in owner_tree.body
        if isinstance(node, ast.If)
        and "__name__" in ast.unparse(node.test)
        and "__main__" in ast.unparse(node.test)
    ]
    if len(existing_declarations) > 1:
        return source, [
            f"Missing symbol owner contains duplicate top-level declarations named {symbol}."
        ]
    if existing_declarations:
        existing = existing_declarations[0]
        start = int(existing.lineno) - 1
        decorators = list(getattr(existing, "decorator_list", []) or [])
        if decorators:
            start = min(int(item.lineno) for item in decorators) - 1
        end = int(existing.end_lineno)
        inserted_lines = [
            *source_lines[:start],
            *declaration_source.rstrip().splitlines(),
            *source_lines[end:],
        ]
    else:
        insertion_index = (
            min(int(node.lineno) for node in main_nodes) - 1
            if main_nodes
            else len(source_lines)
        )
        inserted_lines = [
            *source_lines[:insertion_index],
            "",
            "",
            *declaration_source.rstrip().splitlines(),
            "",
            "",
            *source_lines[insertion_index:],
        ]
    corrected = "\n".join(inserted_lines).strip() + "\n"
    direct_main_relation = bool(
        re.search(
            rf"__main__[^\n.;]*?\b(?:runs?|calls?|invokes?)\s+"
            rf"{re.escape(symbol)}\s*\(",
            objective,
            flags=re.IGNORECASE,
        )
    )
    if direct_main_relation:
        corrected_tree = ast.parse(corrected, filename=path)
        offsets = [0]
        for line in corrected.splitlines(keepends=True):
            offsets.append(offsets[-1] + len(line))
        replacements: list[tuple[int, int, str]] = []
        for main_node in corrected_tree.body:
            if not (
                isinstance(main_node, ast.If)
                and "__name__" in ast.unparse(main_node.test)
                and "__main__" in ast.unparse(main_node.test)
            ):
                continue
            for call in ast.walk(main_node):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == symbol
                ):
                    start = offsets[call.lineno - 1] + call.col_offset
                    end = offsets[call.end_lineno - 1] + call.end_col_offset
                    replacements.append((start, end, f"{symbol}()"))
        for start, end, replacement in sorted(replacements, reverse=True):
            corrected = corrected[:start] + replacement + corrected[end:]
    try:
        compile(ast.parse(corrected, filename=path), path, "exec")
    except (SyntaxError, ValueError) as exc:
        return source, [f"Missing symbol {symbol} did not integrate: {exc}"]
    return corrected, []
