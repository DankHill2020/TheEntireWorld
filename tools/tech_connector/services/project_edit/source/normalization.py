"""Normalize generated Python and enforce file and symbol ownership."""
from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path

from tech_connector.services.project_edit.planning.manifest import _is_test_path
from tech_connector.services.project_edit.validation.requirements import (
    _public_definition_map,
    _requested_identifier_contracts,
    _tree_uses_identifier,
)


def ensure_project_edit_requested_docstrings(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
    force: bool = False,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Insert project-style docstrings for every generated public callable.

    :param generated_files: generated candidate files
    :param request_prompt: original project-edit request
    :param force: whether docstrings are required independent of prompt wording
    :return: updated files and descriptions of inserted docstrings
    """
    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        if _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
        except SyntaxError:
            continue
        lines = source.splitlines(keepends=True)
        edits: list[tuple[int, str]] = []
        docstrings_requested = force or bool(re.search(
            r"\bdocstrings?\b|restructuredtext\s+fields?|"
            r":param\s+[a-z_][a-z0-9_]*:",
            request_prompt,
            flags=re.IGNORECASE,
        ))
        if docstrings_requested and ast.get_docstring(tree) is None:
            module_name = Path(path_text).stem.replace("_", " ").strip()
            package_name = Path(path_text).parent.name.replace("_", " ").strip()
            if module_name == "__init__":
                summary = f"Public interface for the {package_name} package."
            else:
                summary = (
                    f"{module_name.capitalize()} operations for the "
                    f"{package_name} package."
                )
            edits.append((0, f'"""{summary}"""\n\n'))
            fixes.append(f"{Path(path_text).name}:<module>")
        original_defs = {}
        if original:
            try:
                original_defs = _public_definition_map(ast.parse(original))
            except SyntaxError:
                pass
        from tech_connector.services.explicit_edit_scope_service import protected_declarations
        protected = protected_declarations(request_prompt, original_defs)
        for name, node in _public_definition_map(tree).items():
            if name in protected or (not docstrings_requested and name in original_defs):
                continue
            if ast.get_docstring(node) or not getattr(node, "body", None):
                continue
            bare_name = name.rsplit(".", 1)[-1]
            words = re.sub(r"(?<!^)(?=[A-Z])", " ", bare_name).replace("_", " ").strip().lower()
            description = (
                f"Provide {words} behavior."
                if isinstance(node, ast.ClassDef)
                else f"{words.capitalize()}."
            )
            indent = " " * (int(node.col_offset or 0) + 4)
            first_body_node = node.body[0]
            insertion_lineno = int(first_body_node.lineno)
            if isinstance(first_body_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                insertion_lineno = min(
                    [insertion_lineno]
                    + [
                        int(decorator.lineno)
                        for decorator in first_body_node.decorator_list
                    ]
                )
            structured_fields_requested = bool(
                re.search(
                    r"(?:restructuredtext\s+fields?|:param\s+[a-z_][a-z0-9_]*:)",
                    request_prompt,
                    flags=re.IGNORECASE,
                )
            )
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and structured_fields_requested
            ):
                parameters = [
                    argument.arg
                    for argument in [
                        *node.args.posonlyargs,
                        *node.args.args,
                        *node.args.kwonlyargs,
                    ]
                    if argument.arg not in {"self", "cls"}
                ]
                if node.args.vararg is not None:
                    parameters.append(node.args.vararg.arg)
                if node.args.kwarg is not None:
                    parameters.append(node.args.kwarg.arg)
                fields = [
                    f"{indent}:param {parameter}: {parameter.replace('_', ' ')}"
                    for parameter in parameters
                ]
                fields.append(f"{indent}:return: {words} result")
                docstring = "\n".join(
                    [
                        f'{indent}"""{description}',
                        "",
                        *fields,
                        f'{indent}"""',
                        "",
                    ]
                )
            else:
                docstring = f'{indent}"""{description}"""\n'
            edits.append((insertion_lineno - 1, docstring))
            fixes.append(f"{Path(path_text).name}:{name}")
        for insertion_line, docstring in sorted(edits, reverse=True):
            lines[insertion_line:insertion_line] = [docstring]
        updated[index] = (path_text, original, "".join(lines))
    return updated, fixes


def _requires_behavior_test(prompt: str) -> bool:
    """Keep behavioral obligations when the same request also asks for prose edits."""
    from tech_connector.services.prompt.request_evidence import mask_literals

    text = mask_literals(str(prompt or "")).casefold()
    mutations = r"(?:add|build|create|fix|implement|improve|patch|refactor|repair|update|wire)"
    objects = (
        r"(?:behaviou?r|classes|class|features?|functions?|functionality|helpers?|"
        r"methods?|pipelines?|tools?|ui|workflows?|tests?|unittests?|coverage)"
    )
    prose = r"(?:docstrings?|docs?|documentation|comments?|formatting|rename only)"
    if not re.search(rf"\b{prose}\b", text):
        return bool(re.search(rf"\b{mutations}\b", text) and re.search(rf"\b{objects}\b", text))

    # Scope a prose exemption to its object. In "add documentation and
    # tests" the shared verb still governs tests. A new sentence resets it.
    for unit in re.split(r"[.;\n]", text):
        action = ""
        for part in re.split(r"\s*(?:,|\b(?:and|then|but|plus|also)\b)\s*", unit):
            if not part:
                continue
            target = re.split(r"\b(?:do not|don['’]t|never|without)\b", part, 1)[0].strip()
            if not target:
                action = ""
                continue
            change = re.search(rf"\b(?:{mutations}|change|edit|modify)\b", target)
            if change:
                action = change[0]
                target = target[change.end():].strip()
            if not action:
                continue
            # A trailing modifier describes the implementation rather than
            # making its executable target a documentation-only request.
            head = re.split(r"\b(?:with|including|alongside)\b", target, 1)[0]
            if re.search(rf"\b{prose}\b", head):
                if re.search(r"\b(?:for|of|on|about|in)\b", head):
                    # Further coordinated subjects still belong to the prose.
                    action = ""
                continue
            if re.search(rf"\b{objects}\b", head) or (
                change and action in {"fix", "implement", "patch", "repair", "refactor", "wire"}
            ):
                return True
    return False


def _requested_public_symbol_names(prompt: str) -> set[str]:
    text = str(prompt or "")
    patterns = (
        r"\b(?:function|class|method|helper)\s+(?:named|called)\s+`?([A-Za-z_]\w*)`?",
        r"\b(?:add|create|implement)\s+(?:a\s+)?(?:new\s+)?(?:function|class|method|helper)\s+(?!(?:named|called|to|for|that|which|with)\b)`?([A-Za-z_]\w*)`?",
    )
    return {
        match.group(1)
        for pattern in patterns
        for match in re.finditer(pattern, text, flags=re.IGNORECASE)
    }


def enforce_project_edit_explicit_cleanup(
    generated_files: list[tuple[str, str, str]],
    *,
    request_prompt: str,
    private_declarations_only: bool = False,
) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Apply explicit identifier cleanup without rewriting unrelated source."""

    removed_identifiers, rename_pairs = _requested_identifier_contracts(request_prompt)
    if not removed_identifiers and not rename_pairs:
        return generated_files, []

    updated = list(generated_files)
    fixes: list[str] = []
    for index, (path_text, original, source) in enumerate(updated):
        if _is_test_path(Path(path_text)):
            continue
        try:
            tree = ast.parse(source, filename=path_text)
            original_tree = ast.parse(original, filename=path_text) if original else ast.parse("")
        except SyntaxError:
            continue

        lines = source.splitlines(keepends=True)
        deletion_ranges: list[tuple[int, int, str]] = []
        for identifier in ([] if private_declarations_only else removed_identifiers):
            statements = [
                node for node in ast.walk(tree)
                if isinstance(node, ast.stmt)
                and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and _tree_uses_identifier(node, identifier)
            ]
            for statement in sorted(
                statements,
                key=lambda node: (int(node.end_lineno or node.lineno) - node.lineno, node.lineno),
            ):
                statement_range = (
                    statement.lineno - 1,
                    int(statement.end_lineno or statement.lineno),
                    identifier,
                )
                if not any(
                    statement_range[0] <= start and statement_range[1] >= end
                    for start, end, _name in deletion_ranges
                ):
                    deletion_ranges.append(statement_range)

        # A requested unused private top-level helper can be removed as a
        # declaration. Refuse this shortcut if any other supplied owner uses it.
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.name.startswith('_') or node.name not in removed_identifiers:
                continue
            referenced=False
            for other_path, _before, other_source in generated_files:
                try: other_tree=ast.parse(other_source)
                except SyntaxError:
                    referenced=True;break
                nodes=[item for statement in other_tree.body if not (other_path==path_text and isinstance(statement,(ast.FunctionDef,ast.AsyncFunctionDef)) and statement.name==node.name) for item in ast.walk(statement)]
                if any(isinstance(item,ast.Name) and isinstance(item.ctx,ast.Load) and item.id==node.name or isinstance(item,ast.Attribute) and item.attr==node.name for item in nodes):
                    referenced=True;break
            if not referenced:
                first=min([node.lineno,*[decorator.lineno for decorator in node.decorator_list]])-1
                deletion_ranges.append((first,int(node.end_lineno or node.lineno),node.name))
        for start, end, identifier in sorted(deletion_ranges, reverse=True):
            del lines[start:end]
            fixes.append(f"{Path(path_text).name}: removed statement using {identifier}")
        cleaned = "".join(lines)

        rename_map = {} if private_declarations_only else dict(rename_pairs)
        if rename_map:
            rewritten = [
                tokenize.TokenInfo(
                    token.type,
                    rename_map.get(token.string, token.string)
                    if token.type == tokenize.NAME else token.string,
                    token.start,
                    token.end,
                    token.line,
                )
                for token in tokenize.generate_tokens(io.StringIO(cleaned).readline)
            ]
            cleaned = tokenize.untokenize(rewritten)
            for source_name, target_name in rename_pairs:
                if _tree_uses_identifier(tree, source_name) and source_name not in removed_identifiers:
                    fixes.append(f"{Path(path_text).name}: renamed {source_name} to {target_name}")

        try:
            cleaned_tree = ast.parse(cleaned, filename=path_text)
        except SyntaxError:
            continue
        before_defs = _public_definition_map(original_tree)
        after_defs = _public_definition_map(cleaned_tree)
        requested_symbols = _requested_public_symbol_names(request_prompt)
        unrequested_nodes = [
            node
            for name, node in after_defs.items()
            if name not in before_defs
            and name.rsplit(".", 1)[-1] not in requested_symbols
            and not re.search(
                rf"\b{re.escape(name.rsplit('.', 1)[-1])}\b",
                request_prompt,
                flags=re.IGNORECASE,
            )
        ]
        cleaned_lines = cleaned.splitlines(keepends=True)
        for node in sorted(unrequested_nodes, key=lambda item: item.lineno, reverse=True):
            del cleaned_lines[node.lineno - 1:int(node.end_lineno or node.lineno)]
            fixes.append(f"{Path(path_text).name}: removed unrequested public {node.name}")
        final_source = "".join(cleaned_lines).rstrip() + "\n"
        try:
            compile(ast.parse(final_source, filename=path_text), path_text, "exec")
        except (SyntaxError, ValueError):
            continue
        updated[index] = (path_text, original, final_source)
    return updated, fixes


def project_edit_has_core_contract_failure(errors: list[str], request_prompt: str) -> bool:
    """Return whether a candidate failed to define a specifically requested symbol."""

    requested = {name.lower() for name in _requested_public_symbol_names(request_prompt)}
    for error in errors:
        lowered = str(error or "").lower()
        if any(
            marker in lowered
            for marker in (
                "requested public symbols",
                "cannot import its requested implementation from itself",
            )
        ):
            return True
        unresolved_requested_symbol = any(name in lowered for name in requested) and any(
            marker in lowered
            for marker in (
                "symbol was not found",
                "could not resolve symbol",
                "cannot resolve",
            )
        )
        if unresolved_requested_symbol:
            return True
    return False


def _remove_foreign_manifest_symbols(
    source: str,
    *,
    path: str,
    symbol_owners: dict[str, str],
) -> str:
    """Remove top-level definitions that the accepted manifest assigns elsewhere."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    retained: list[ast.stmt] = []
    changed = False
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            owner = symbol_owners.get(node.name)
            if owner and owner != path:
                changed = True
                continue
        retained.append(node)
    if not changed:
        return source
    tree.body = retained
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _enforce_manifest_symbol_owners(
    generated_files: list[tuple[str, str, str]],
    symbol_owners: dict[str, str],
    *,
    project_root: str,
) -> list[tuple[str, str, str]]:
    """Relocate generated symbols to explicit owners and import them in consumers."""

    records = [list(item) for item in generated_files]
    trees: dict[str, ast.Module] = {}
    for path, _original, source in records:
        try:
            trees[path] = ast.parse(source)
        except SyntaxError:
            continue

    for symbol, owner_path in symbol_owners.items():
        owner_tree = trees.get(owner_path)
        if owner_tree is None:
            continue
        owner_has_symbol = any(
            isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name == symbol
            for node in owner_tree.body
        )
        donor_path = ""
        donor_node: ast.stmt | None = None
        donor_imports: list[ast.stmt] = []
        for path, tree in trees.items():
            if path == owner_path:
                continue
            match = next(
                (
                    node
                    for node in tree.body
                    if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                    and node.name == symbol
                ),
                None,
            )
            if match is not None:
                donor_path = path
                donor_node = match
                donor_imports = [
                    node
                    for node in tree.body
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                ]
                break
        if not owner_has_symbol and donor_node is not None:
            existing_imports = {
                ast.dump(node)
                for node in owner_tree.body
                if isinstance(node, (ast.Import, ast.ImportFrom))
            }
            insertion = 0
            for import_node in donor_imports:
                if ast.dump(import_node) not in existing_imports:
                    owner_tree.body.insert(insertion, import_node)
                    insertion += 1
            owner_tree.body.append(donor_node)
            owner_has_symbol = True

        for path, tree in trees.items():
            if path == owner_path:
                continue
            removed = any(
                isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == symbol
                for node in tree.body
            )
            if removed:
                tree.body = [
                    node
                    for node in tree.body
                    if not (
                        isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                        and node.name == symbol
                    )
                ]
            uses_symbol = any(
                isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id == symbol
                for node in ast.walk(tree)
            )
            if owner_has_symbol and uses_symbol:
                try:
                    relative_owner = Path(owner_path).resolve().relative_to(
                        Path(project_root).resolve()
                    )
                    module = ".".join(relative_owner.with_suffix("").parts)
                except ValueError:
                    module = ""
                if module and not any(
                    isinstance(node, ast.ImportFrom)
                    and node.module == module
                    and any(alias.name == symbol for alias in node.names)
                    for node in tree.body
                ):
                    tree.body.insert(
                        0,
                        ast.ImportFrom(
                            module=module,
                            names=[ast.alias(name=symbol)],
                            level=0,
                        ),
                    )

    output: list[tuple[str, str, str]] = []
    for path, original, source in records:
        tree = trees.get(path)
        if tree is not None:
            ast.fix_missing_locations(tree)
            source = ast.unparse(tree).rstrip() + "\n"
        output.append((path, original, source))
    return output


def _explicit_prompt_symbol_owners(
    prompt: str,
    paths: list[str],
) -> dict[str, str]:
    """Map explicitly named CamelCase symbols to prompt-named Python files."""

    path_by_filename = {Path(path).name.lower(): path for path in paths}
    owners: dict[str, str] = {}
    owner_confidence: dict[str, int] = {}
    for match in re.finditer(
        r"\b(?:add|create|implement)\s+([A-Za-z_][A-Za-z0-9_]*\.py)\s+"
        r"(?:with|containing|defining)\s+([^.;\n]+)",
        prompt,
        flags=re.IGNORECASE,
    ):
        filename = match.group(1).lower()
        owner_path = path_by_filename.get(filename)
        if not owner_path:
            continue
        stem_tokens = set(Path(filename).stem.split("_"))
        candidates = re.findall(r"\b[A-Z][A-Za-z0-9_]*\b", match.group(2))
        ranked: list[tuple[int, str]] = []
        for symbol in candidates:
            symbol_snake = re.sub(
                r"(?<!^)(?=[A-Z])",
                "_",
                symbol,
            ).lower()
            overlap = len(stem_tokens & set(symbol_snake.split("_")))
            ranked.append((overlap, symbol))
        for overlap, symbol in ranked:
            if overlap > owner_confidence.get(symbol, 0):
                owners[symbol] = owner_path
                owner_confidence[symbol] = overlap
    return owners


def _qualified_reference_member_symbols(prompt: str) -> set[str]:
    """Return members referenced through an existing qualified owner chain."""

    members: set[str] = set()
    for chain in re.findall(
        r"\b[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+\b",
        str(prompt or ""),
    ):
        parts = chain.split(".")
        members.update(
            part for part in parts[1:] if part[:1].isupper()
        )
    return members


def _normalize_generated_python_source_quality(
    source: str,
    *,
    newly_created: bool,
) -> str:
    """Normalize mechanically safe Python source-quality details."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source

    changed = False

    def is_string_expression(statement: ast.stmt) -> bool:
        return (
            isinstance(statement, ast.Expr)
            and isinstance(statement.value, ast.Constant)
            and isinstance(statement.value.value, str)
        )

    for owner in [tree, *(
        node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
    )]:
        body = list(owner.body)
        retained = [
            statement
            for index, statement in enumerate(body)
            if index == 0 or not is_string_expression(statement)
        ]
        if len(retained) != len(body):
            owner.body = retained
            changed = True
    documentable_nodes: list[ast.AST] = [tree]
    documentable_nodes.extend(
        node
        for node in ast.walk(tree)
        if isinstance(
            node,
            (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        )
    )
    for node in documentable_nodes:
        body = getattr(node, "body", None)
        if (
            not body
            or not isinstance(body[0], ast.Expr)
            or not isinstance(body[0].value, ast.Constant)
            or not isinstance(body[0].value.value, str)
        ):
            continue
        cleaned = ast.get_docstring(node, clean=True)
        if cleaned is not None and cleaned != body[0].value.value:
            body[0].value = ast.Constant(value=cleaned)
            changed = True

    for class_node in (
        node for node in tree.body if isinstance(node, ast.ClassDef)
    ):
        is_dataclass = any(
            ast.unparse(decorator.func if isinstance(decorator, ast.Call) else decorator)
            .rsplit(".", 1)[-1]
            == "dataclass"
            for decorator in class_node.decorator_list
        )
        if not is_dataclass:
            continue
        for statement in class_node.body:
            if (
                not isinstance(statement, ast.AnnAssign)
                or not isinstance(statement.value, ast.Call)
                or ast.unparse(statement.value.func).rsplit(".", 1)[-1] != "field"
                or statement.value.args
                or len(statement.value.keywords) != 1
                or statement.value.keywords[0].arg != "default"
            ):
                continue
            statement.value = statement.value.keywords[0].value
            changed = True

    class RedundantReraiseRemover(ast.NodeTransformer):
        """Remove try/except blocks whose only handler action is re-raising."""

        def visit_Try(self, node: ast.Try) -> ast.AST | list[ast.stmt]:
            self.generic_visit(node)
            if (
                node.handlers
                and not node.orelse
                and not node.finalbody
                and all(
                    len(handler.body) == 1
                    and isinstance(handler.body[0], ast.Raise)
                    and handler.body[0].exc is None
                    and handler.body[0].cause is None
                    for handler in node.handlers
                )
            ):
                return node.body
            return node

    class RedundantLockGuardRemover(ast.NodeTransformer):
        """Collapse nested ``self._lock`` contexts inside the same boundary."""

        def __init__(self) -> None:
            self.lock_depth = 0

        @staticmethod
        def is_instance_lock(node: ast.With | ast.AsyncWith) -> bool:
            return (
                len(node.items) == 1
                and isinstance(node.items[0].context_expr, ast.Attribute)
                and isinstance(node.items[0].context_expr.value, ast.Name)
                and node.items[0].context_expr.value.id == "self"
                and node.items[0].context_expr.attr == "_lock"
            )

        def visit_With(self, node: ast.With) -> ast.AST | list[ast.stmt]:
            if not self.is_instance_lock(node):
                return self.generic_visit(node)
            nested = self.lock_depth > 0
            self.lock_depth += 1
            node.body = [
                child
                for statement in node.body
                for child in self._visit_statement(statement)
            ]
            self.lock_depth -= 1
            return node.body if nested else node

        def visit_AsyncWith(
            self,
            node: ast.AsyncWith,
        ) -> ast.AST | list[ast.stmt]:
            if not self.is_instance_lock(node):
                return self.generic_visit(node)
            nested = self.lock_depth > 0
            self.lock_depth += 1
            node.body = [
                child
                for statement in node.body
                for child in self._visit_statement(statement)
            ]
            self.lock_depth -= 1
            return node.body if nested else node

        def _visit_statement(self, statement: ast.stmt) -> list[ast.stmt]:
            visited = self.visit(statement)
            if visited is None:
                return []
            if isinstance(visited, list):
                return visited
            return [visited]

    before_transforms = ast.dump(tree, include_attributes=False)
    normalized_tree = RedundantReraiseRemover().visit(tree)
    normalized_tree = RedundantLockGuardRemover().visit(normalized_tree)
    if isinstance(normalized_tree, ast.Module):
        if ast.dump(normalized_tree, include_attributes=False) != before_transforms:
            changed = True
        tree = normalized_tree

    qt_widget_import_required = False
    for class_node in (
        node for node in tree.body if isinstance(node, ast.ClassDef)
    ):
        qt_ui_class = any(
            ast.unparse(base).rsplit(".", 1)[-1].endswith(
                ("Dialog", "Widget", "Window")
            )
            for base in class_node.bases
        )
        if not qt_ui_class:
            continue
        constructor = next(
            (
                node
                for node in class_node.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == "__init__"
            ),
            None,
        )
        if constructor is None:
            continue
        parent_argument = next(
            (
                argument
                for argument in (
                    *constructor.args.posonlyargs,
                    *constructor.args.args,
                    *constructor.args.kwonlyargs,
                )
                if argument.arg in {"parent", "parent_widget"}
            ),
            None,
        )
        if (
            parent_argument is not None
            and (
                parent_argument.annotation is None
                or ast.unparse(parent_argument.annotation) in {"Any", "object"}
            )
        ):
            parent_argument.annotation = ast.parse(
                "QWidget | None",
                mode="eval",
            ).body
            qt_widget_import_required = True
            changed = True

    if qt_widget_import_required:
        qt_widgets_import = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ImportFrom)
                and node.module == "PySide6.QtWidgets"
                and node.level == 0
            ),
            None,
        )
        if qt_widgets_import is not None and not any(
            alias.name == "QWidget" for alias in qt_widgets_import.names
        ):
            qt_widgets_import.names.append(ast.alias(name="QWidget"))
            changed = True

    if newly_created:
        stdlib_modules = set(
            getattr(__import__("sys"), "stdlib_module_names", ())
        )
        promoted: list[ast.stmt] = []
        existing_imports = {
            ast.dump(node, include_attributes=False)
            for node in tree.body
            if isinstance(node, (ast.Import, ast.ImportFrom))
        }
        for callable_node in (
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ):
            retained_body: list[ast.stmt] = []
            for statement in callable_node.body:
                root_module = ""
                if isinstance(statement, ast.ImportFrom):
                    root_module = str(statement.module or "").split(".", 1)[0]
                elif isinstance(statement, ast.Import):
                    imported_roots = {
                        alias.name.split(".", 1)[0] for alias in statement.names
                    }
                    if len(imported_roots) == 1:
                        root_module = next(iter(imported_roots))
                if (
                    root_module
                    and root_module in stdlib_modules
                    and ast.dump(statement, include_attributes=False)
                    not in existing_imports
                ):
                    promoted.append(statement)
                    existing_imports.add(
                        ast.dump(statement, include_attributes=False)
                    )
                    changed = True
                    continue
                retained_body.append(statement)
            callable_node.body = retained_body

        if promoted:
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
            tree.body[insertion_index:insertion_index] = promoted

    if not changed:
        return source
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _lift_generated_main_block(source: str) -> str:
    """Make a nontrivial script entry block independently repairable."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source

    existing_names = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for index, node in enumerate(tree.body):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        is_main_guard = (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
            and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq)
            and len(test.comparators) == 1
            and isinstance(test.comparators[0], ast.Constant)
            and test.comparators[0].value == "__main__"
        )
        if not is_main_guard or not node.body:
            continue
        if (
            len(node.body) == 1
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Call)
            and isinstance(node.body[0].value.func, ast.Name)
            and node.body[0].value.func.id in existing_names
        ):
            called_name = node.body[0].value.func.id
            entry_function = next(
                (
                    candidate
                    for candidate in tree.body
                    if isinstance(
                        candidate,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and candidate.name == called_name
                ),
                None,
            )
            if entry_function is None:
                return source
            tree.body = [
                candidate
                for candidate in tree.body
                if not (
                    isinstance(
                        candidate,
                        (ast.FunctionDef, ast.AsyncFunctionDef),
                    )
                    and candidate.name.startswith("_run_as_script")
                    and candidate is not entry_function
                )
            ]
            entry_function.name = "_run_as_script"
            node.body[0].value.func.id = "_run_as_script"
            ast.fix_missing_locations(tree)
            return ast.unparse(tree).rstrip() + "\n"
        existing_entry_function = next(
            (
                candidate
                for candidate in tree.body
                if isinstance(candidate, (ast.FunctionDef, ast.AsyncFunctionDef))
                and candidate.name == "_run_as_script"
            ),
            None,
        )
        if existing_entry_function is not None:
            existing_entry_function.body = node.body
            node.body = [
                ast.Expr(
                    value=ast.Call(
                        func=ast.Name(id="_run_as_script", ctx=ast.Load()),
                        args=[],
                        keywords=[],
                    )
                )
            ]
            ast.fix_missing_locations(tree)
            return ast.unparse(tree).rstrip() + "\n"
        function_name = "_run_as_script"
        suffix = 2
        while function_name in existing_names:
            function_name = f"_run_as_script_{suffix}"
            suffix += 1
        function = ast.FunctionDef(
            name=function_name,
            args=ast.arguments(
                posonlyargs=[],
                args=[],
                kwonlyargs=[],
                kw_defaults=[],
                defaults=[],
            ),
            body=node.body,
            decorator_list=[],
            returns=None,
            type_comment=None,
        )
        node.body = [
            ast.Expr(
                value=ast.Call(
                    func=ast.Name(id=function_name, ctx=ast.Load()),
                    args=[],
                    keywords=[],
                )
            )
        ]
        tree.body.insert(index, function)
        ast.fix_missing_locations(tree)
        return ast.unparse(tree).rstrip() + "\n"
    return source


def _ensure_generated_generic_type_parameters(source: str) -> str:
    """Define undeclared type parameters used by ``typing.Generic`` bases."""

    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source

    required: list[str] = []
    for class_node in (
        node for node in tree.body if isinstance(node, ast.ClassDef)
    ):
        for base in class_node.bases:
            if not isinstance(base, ast.Subscript):
                continue
            generic_owner = base.value
            is_generic = (
                isinstance(generic_owner, ast.Name)
                and generic_owner.id == "Generic"
            ) or (
                isinstance(generic_owner, ast.Attribute)
                and generic_owner.attr == "Generic"
            )
            if not is_generic:
                continue
            parameters = (
                base.slice.elts
                if isinstance(base.slice, ast.Tuple)
                else [base.slice]
            )
            for parameter in parameters:
                if isinstance(parameter, ast.Name) and parameter.id not in required:
                    required.append(parameter.id)

    declared = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
    }
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            declared.update(
                child.id
                for target in targets
                for child in ast.walk(target)
                if isinstance(child, ast.Name)
            )
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            declared.update(
                alias.asname or alias.name.split(".", 1)[0]
                for alias in node.names
            )

    missing = [name for name in required if name not in declared]
    if not missing:
        return source

    typing_import = next(
        (
            node
            for node in tree.body
            if isinstance(node, ast.ImportFrom)
            and node.module == "typing"
            and node.level == 0
        ),
        None,
    )
    if typing_import is None:
        typing_import = ast.ImportFrom(
            module="typing",
            names=[ast.alias(name="TypeVar")],
            level=0,
        )
        import_index = next(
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
        tree.body.insert(import_index, typing_import)
    elif not any(alias.name == "TypeVar" for alias in typing_import.names):
        typing_import.names.append(ast.alias(name="TypeVar"))

    assignment_index = max(
        (
            index + 1
            for index, node in enumerate(tree.body)
            if isinstance(node, (ast.Import, ast.ImportFrom))
        ),
        default=0,
    )
    tree.body[assignment_index:assignment_index] = [
        ast.Assign(
            targets=[ast.Name(id=name, ctx=ast.Store())],
            value=ast.Call(
                func=ast.Name(id="TypeVar", ctx=ast.Load()),
                args=[ast.Constant(value=name)],
                keywords=[],
            ),
        )
        for name in missing
    ]
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _normalize_generated_files(
    generated_files: list[tuple[str, str, str]],
    *,
    project_root: str,
    request_prompt: str,
) -> list[tuple[str, str, str]]:
    """Apply the desktop editor's deterministic bounded-file cleanup sequence."""

    from tech_connector.services.project_edit.proof.fixtures import (
        _remove_unrequested_failure_tests,
        enforce_project_edit_requested_test_contracts,
    )
    from tech_connector.services.project_edit.repair.imports import (
        _hoist_generated_test_project_imports,
        _remove_generated_self_imports,
        _remove_shadowed_and_duplicate_generated_imports,
    )
    from tech_connector.services.project_edit.repair.qt_bindings import (
        _ensure_new_qt_ui_main_show,
        _ensure_qt_test_application,
        _normalize_generated_qt_binding,
        _normalize_generated_qt_tests,
        _normalize_qt_entry_application_ownership,
        _resolve_generated_qt_symbols,
    )
    from tech_connector.services.project_edit.source.formatting import format_project_edit_generated_python
    from tech_connector.services.project_edit.source.imports import (
        remove_project_edit_unused_imports,
        resolve_project_edit_standard_library_symbols,
    )

    normalized: list[tuple[str, str, str]] = []
    valid_input_sources: dict[str, str] = {}
    qt_ui_requested = bool(
        re.search(
            r"\b(?:qt|pyside6?|pyqt[56]?|Q[A-Z][A-Za-z0-9_]*|"
            r"Modeless[A-Za-z0-9_]*(?:Dialog|Widget|Window))\b",
            request_prompt,
            re.IGNORECASE,
        )
        and re.search(
            r"\b(?:ui|dialog|window|widget|panel|picker)\b",
            request_prompt,
            re.IGNORECASE,
        )
    )
    for path, original, source in generated_files:
        try:
            compile(ast.parse(source, filename=path), path, "exec")
        except (SyntaxError, ValueError):
            pass
        else:
            valid_input_sources[str(Path(path).resolve())] = source
        if not Path(path).name.startswith("test_"):
            source = _lift_generated_main_block(source)
            if re.search(r"\b(?:duplicate|shadowing|shadowed)\b", request_prompt, re.IGNORECASE):
                source = _remove_shadowed_top_level_functions(source)
        source = _remove_shadowed_class_methods(source)
        source = _remove_generated_self_imports(path, source)
        source = _ensure_generated_generic_type_parameters(source)
        source = _resolve_generated_qt_symbols(
            _normalize_generated_qt_binding(source)
        )
        if Path(path).name.startswith("test_"):
            source = _remove_unrequested_failure_tests(source, request_prompt)
            source = _normalize_generated_qt_tests(source, request_prompt)
            source = _resolve_generated_qt_symbols(source)
        elif not original and qt_ui_requested:
            source = _ensure_new_qt_ui_main_show(source)
            source = _normalize_qt_entry_application_ownership(source)
        from tech_connector.services.inline_callable_layout_service import expand_inline_callable_bodies
        source = expand_inline_callable_bodies(source)
        source = _normalize_generated_python_source_quality(
            source,
            newly_created=not bool(original),
        )
        if not Path(path).name.startswith("test_") and re.search(
            r"\breject\b[^.!?\n]{0,100}\bbool\b|\bbool\b[^.!?\n]{0,100}\breject\b|\bexcluding\s+bool\b",
            request_prompt,
            re.IGNORECASE,
        ):
            source = _enforce_explicit_bool_rejection_for_int_guards(
                source, error_type='ValueError' if 'ValueError' in request_prompt and 'TypeError' not in request_prompt else 'TypeError'
            )
        normalized.append((path, original, source))
    normalized = _remove_shadowed_and_duplicate_generated_imports(
        normalized,
        project_root,
    )
    normalized = _hoist_generated_test_project_imports(
        normalized,
        project_root,
    )
    normalized, _ = ensure_project_edit_requested_docstrings(
        normalized,
        request_prompt=request_prompt,
        force=False,
    )
    normalized, _ = resolve_project_edit_standard_library_symbols(
        normalized,
        project_root=project_root,
    )
    normalized, _ = remove_project_edit_unused_imports(
        normalized,
        protected_names=set(re.findall(r"\b[A-Za-z_]\w*\b", request_prompt or "")),
    )
    normalized, _ = enforce_project_edit_requested_test_contracts(
        normalized,
        request_prompt=request_prompt,
    )
    from tech_connector.services.project_edit.source.normalization import enforce_project_edit_explicit_cleanup
    normalized, _ = enforce_project_edit_explicit_cleanup(normalized, request_prompt=request_prompt, private_declarations_only=True)
    normalized, _ = format_project_edit_generated_python(normalized)
    safe_normalized: list[tuple[str, str, str]] = []
    for path, original, source in normalized:
        candidate_source = (
            _ensure_unittest_mock_module_import(_ensure_qt_test_application(source))
            if Path(path).name.startswith("test_")
            else source
        )
        try:
            compile(ast.parse(candidate_source, filename=path), path, "exec")
        except (SyntaxError, ValueError):
            candidate_source = valid_input_sources.get(
                str(Path(path).resolve()),
                candidate_source,
            )
        safe_normalized.append((path, original, candidate_source))
    return safe_normalized


def _remove_shadowed_top_level_functions(source: str) -> str:
    return _remove_plain_redefinitions(source, methods=False)


def _is_literal_default(value: ast.expr) -> bool:
    """Recognize defaults that cannot run user code or read an earlier definition."""
    if isinstance(value, ast.Constant):
        return True
    if isinstance(value, ast.Tuple):
        return all(_is_literal_default(item) for item in value.elts)
    return (
        isinstance(value, ast.UnaryOp)
        and isinstance(value.op, (ast.UAdd, ast.USub))
        and isinstance(value.operand, ast.Constant)
        and isinstance(value.operand.value, (int, float, complex))
    )


def _remove_plain_redefinitions(source: str, *, methods: bool) -> str:
    """Remove overwritten functions only across plain, inert declarations."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return source

    scopes = (
        [node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
         and not (node.bases or node.keywords or node.decorator_list)]
        if methods else [tree]
    )
    removed = set()
    for scope in scopes:
        pending = {}
        for node in scope.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                pending.clear()
                continue
            args = node.args
            parameters = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
            if (
                node.decorator_list or node.returns or getattr(node, "type_params", ())
                or any(not _is_literal_default(value) for value in args.defaults)
                or any(value is not None and not _is_literal_default(value) for value in args.kw_defaults)
                or any(arg and arg.annotation for arg in parameters)
            ):
                # A decorator, annotation or computed default can consume the earlier binding.
                pending.clear()
                continue
            previous = pending.get(node.name)
            if previous is not None and type(node) is type(previous):
                removed.update(range(previous.lineno, previous.end_lineno + 1))
            pending[node.name] = node

    if not removed:
        return source
    lines = source.splitlines(keepends=True)
    return "".join(line for index, line in enumerate(lines, 1) if index not in removed)


def _enforce_explicit_bool_rejection_for_int_guards(source: str, *, error_type: str = 'TypeError') -> str:
    """Reject booleans explicitly where a requested integer guard would accept them."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    changed = False
    parameter_names={arg.arg for owner in ast.walk(tree) if isinstance(owner,(ast.FunctionDef,ast.AsyncFunctionDef)) for arg in owner.args.args+owner.args.kwonlyargs+owner.args.posonlyargs}
    class StrictIntegerFields(ast.NodeTransformer):
        def visit_BoolOp(self, node):
            if isinstance(node.op, ast.And) and len(node.values) == 2:
                left,right=node.values
                if (isinstance(left,ast.Call) and isinstance(right,ast.UnaryOp)
                    and isinstance(right.op,ast.Not) and isinstance(right.operand,ast.Call)
                    and len(left.args)==2 and len(right.operand.args)==2
                    and isinstance(left.args[1],ast.Name) and left.args[1].id=='int'
                    and isinstance(right.operand.args[1],ast.Name) and right.operand.args[1].id=='bool'
                    and ast.dump(left.args[0])==ast.dump(right.operand.args[0])):
                    return node
            return self.generic_visit(node)
        def visit_Call(self, node):
            nonlocal changed
            self.generic_visit(node)
            if (isinstance(node.func, ast.Name) and node.func.id == 'isinstance'
                    and len(node.args) == 2 and isinstance(node.args[1], ast.Name)
                    and node.args[1].id == 'int' and (isinstance(node.args[0], ast.Subscript) or isinstance(node.args[0],ast.Name) and node.args[0].id not in parameter_names)):
                import copy
                changed = True
                return ast.BoolOp(op=ast.And(), values=[node, ast.UnaryOp(op=ast.Not(), operand=ast.Call(func=ast.Name(id='isinstance',ctx=ast.Load()),args=[copy.deepcopy(node.args[0]),ast.Name(id='bool',ctx=ast.Load())],keywords=[]))])
            return node
    tree = StrictIntegerFields().visit(tree)
    for owner in ast.walk(tree):
        if not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        parameters = {argument.arg for argument in owner.args.args + owner.args.kwonlyargs}
        int_checked: set[str] = set()
        bool_checked: set[str] = set()
        for call in (node for node in ast.walk(owner) if isinstance(node, ast.Call)):
            if not (
                isinstance(call.func, ast.Name) and call.func.id == "isinstance"
                and len(call.args) == 2 and isinstance(call.args[0], ast.Name)
                and isinstance(call.args[1], ast.Name)
            ):
                continue
            name = call.args[0].id
            if name not in parameters:
                continue
            if call.args[1].id == "int":
                int_checked.add(name)
            elif call.args[1].id == "bool":
                bool_checked.add(name)
        missing = sorted(int_checked - bool_checked)
        if not missing:
            continue
        guard = ast.If(
            test=ast.BoolOp(
                op=ast.Or(),
                values=[ast.Call(func=ast.Name(id="isinstance", ctx=ast.Load()), args=[ast.Name(id=name, ctx=ast.Load()), ast.Name(id="bool", ctx=ast.Load())], keywords=[]) for name in missing],
            ),
            body=[ast.Raise(exc=ast.Call(func=ast.Name(id=error_type if error_type in {'ValueError', 'TypeError'} else 'TypeError', ctx=ast.Load()), args=[ast.Constant(value="boolean is not a valid integer bound")], keywords=[]), cause=None)],
            orelse=[],
        )
        insertion = 1 if ast.get_docstring(owner, clean=False) else 0
        owner.body.insert(insertion, guard)
        changed = True
    if not changed:
        return source
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _ensure_unittest_mock_module_import(source: str) -> str:
    """Make generated ``unittest.mock`` attribute access portable to Python 3.9."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    accesses_mock = any(
        isinstance(node, ast.Attribute)
        and node.attr == "mock"
        and isinstance(node.value, ast.Name)
        and node.value.id == "unittest"
        for node in ast.walk(tree)
    )
    if not accesses_mock:
        return source
    loads_mock = any(
        isinstance(node, ast.Import)
        and any(alias.name == "unittest.mock" for alias in node.names)
        or isinstance(node, ast.ImportFrom)
        and (node.module == "unittest.mock" or node.module == "unittest"
             and any(alias.name == "mock" for alias in node.names))
        for node in tree.body
    )
    if loads_mock:
        return source
    insertion = 1 if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str) else 0
    while insertion < len(tree.body) and isinstance(tree.body[insertion], ast.ImportFrom) and tree.body[insertion].module == "__future__":
        insertion += 1
    tree.body.insert(insertion, ast.Import(names=[ast.alias(name="unittest.mock")]))
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip() + "\n"


def _remove_shadowed_class_methods(source: str) -> str:
    return _remove_plain_redefinitions(source, methods=True)
