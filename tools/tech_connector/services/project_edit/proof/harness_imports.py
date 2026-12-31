"""Check generated test imports and remove invalid built-in exception imports."""
from __future__ import annotations

from tech_connector.services import project_edit_workflow_runner_dependencies as _deps


_BUILTIN_EXCEPTIONS = frozenset({
    "ValueError", "TypeError", "KeyError", "RuntimeError", "AssertionError",
})


def _disposable_harness_invalid_imports(
    harness_source: str,
    generated_files: list[tuple[str, str, str]],
    *,
    project_root: str | None = None,
) -> list[str]:
    """Reject imports of class members that are not module exports."""

    try:
        harness_tree = _deps.ast.parse(harness_source)
    except SyntaxError:
        return []
    exports_by_stem: dict[str, list[set[str]]] = {}
    candidate_module_trees: dict[str, _deps.ast.Module] = {}
    for path, _original, source in generated_files:
        try:
            module_tree = _deps.ast.parse(source, filename=path)
        except SyntaxError:
            continue
        if project_root:
            try:
                module_name = ".".join(
                    _deps.Path(path).resolve()
                    .relative_to(_deps.Path(project_root).resolve())
                    .with_suffix("").parts
                )
            except (OSError, ValueError):
                module_name = ""
            if module_name:
                candidate_module_trees[module_name] = module_tree
        exports: set[str] = set()
        for node in module_tree.body:
            if isinstance(node, (_deps.ast.ClassDef, _deps.ast.FunctionDef, _deps.ast.AsyncFunctionDef)):
                exports.add(node.name)
            elif isinstance(node, _deps.ast.Import):
                exports.update(alias.asname or alias.name.split(".", 1)[0] for alias in node.names)
            elif isinstance(node, _deps.ast.ImportFrom):
                exports.update(alias.asname or alias.name for alias in node.names)
            elif isinstance(node, _deps.ast.Assign):
                exports.update(target.id for target in node.targets if isinstance(target, _deps.ast.Name))
            elif isinstance(node, _deps.ast.AnnAssign) and isinstance(node.target, _deps.ast.Name):
                exports.add(node.target.id)
        exports_by_stem.setdefault(_deps.Path(path).stem, []).append(exports)
    invalid: list[str] = []
    for node in harness_tree.body:
        if not isinstance(node, _deps.ast.ImportFrom) or not node.module:
            continue
        candidates = exports_by_stem.get(node.module.rsplit(".", 1)[-1], [])
        if len(candidates) != 1:
            continue
        invalid.extend(
            f"{node.module}.{alias.name}"
            for alias in node.names
            if alias.name != "*" and alias.name not in candidates[0]
        )
    if candidate_module_trees:
        module_aliases: dict[str, str] = {}
        for node in harness_tree.body:
            if isinstance(node, _deps.ast.Import):
                for alias in node.names:
                    if alias.asname:
                        module_aliases[alias.asname] = alias.name
                    else:
                        module_aliases[alias.name.split(".", 1)[0]] = alias.name.split(".", 1)[0]
            elif isinstance(node, _deps.ast.ImportFrom) and node.module:
                for alias in node.names:
                    module_aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"

        class _ModuleCallVisitor(_deps.ast.NodeVisitor):
            def __init__(self) -> None:
                self.local_scopes: list[set[str]] = []

            def visit_FunctionDef(self, node: _deps.ast.FunctionDef) -> None:
                locals_here = {name.id for name in _deps.ast.walk(node) if isinstance(name, _deps.ast.Name) and isinstance(name.ctx, _deps.ast.Store)}
                locals_here.update(arg.arg for arg in node.args.posonlyargs + node.args.args + node.args.kwonlyargs)
                if node.args.vararg:
                    locals_here.add(node.args.vararg.arg)
                if node.args.kwarg:
                    locals_here.add(node.args.kwarg.arg)
                self.local_scopes.append(locals_here)
                self.generic_visit(node)
                self.local_scopes.pop()

            visit_AsyncFunctionDef = visit_FunctionDef

            def visit_Call(self, node: _deps.ast.Call) -> None:
                parts: list[str] = []
                cursor = node.func
                while isinstance(cursor, _deps.ast.Attribute):
                    parts.append(cursor.attr)
                    cursor = cursor.value
                if isinstance(cursor, _deps.ast.Name):
                    root_name = cursor.id
                    if root_name in module_aliases and not any(root_name in scope for scope in self.local_scopes):
                        qualified = ".".join([module_aliases[root_name], *reversed(parts)])
                        for module_name, module_tree in candidate_module_trees.items():
                            if not qualified.startswith(module_name + "."):
                                continue
                            member = qualified[len(module_name) + 1:].split(".", 1)[0]
                            exports = exports_by_stem.get(module_name.rsplit(".", 1)[-1], [])
                            if len(exports) == 1 and member not in exports[0]:
                                invalid.append(f"{module_name}.{member}")
                            break
                self.generic_visit(node)

        _ModuleCallVisitor().visit(harness_tree)
    if not invalid:
        return []
    error = (
        "Disposable behavior harness imports nonexistent module-level member(s): "
        + ", ".join(sorted(set(invalid)))
    )
    builtin_names = sorted({
        name.rsplit(".", 1)[-1]
        for name in invalid
        if name.rsplit(".", 1)[-1] in _BUILTIN_EXCEPTIONS
    })
    if builtin_names:
        error += (
            ". " + ", ".join(builtin_names)
            + (" is a Python built-in exception; use it directly in the test "
               if len(builtin_names) == 1 else
               " are Python built-in exceptions; use them directly in the test ")
            + "instead of importing from the generated project module."
        )
    return [error]


def _normalize_disposable_builtin_exception_imports(
    harness_source: str,
    generated_files: list[tuple[str, str, str]],
    *,
    project_root: str,
) -> tuple[str, list[str]]:
    """Remove only invalid, unaliased built-in exception imports from tests.

    An exception imported from the generated module is left alone when that
    module actually exports it. The built-in remains available by name after
    removal. This never changes production source or a non-built-in import.
    """

    try:
        tree = _deps.ast.parse(harness_source)
    except SyntaxError:
        return harness_source, []
    exports_by_module: dict[str, set[str]] = {}
    for path, _original, source in generated_files:
        try:
            module_name = ".".join(
                _deps.Path(path).resolve()
                .relative_to(_deps.Path(project_root).resolve())
                .with_suffix("").parts
            )
        except (OSError, ValueError):
            continue
        try:
            module_tree = _deps.ast.parse(source, filename=path)
        except SyntaxError:
            continue
        exports = {
            node.name for node in module_tree.body
            if isinstance(node, (_deps.ast.ClassDef, _deps.ast.FunctionDef,
                                 _deps.ast.AsyncFunctionDef))
        }
        exports.update(
            target.id
            for node in module_tree.body
            if isinstance(node, _deps.ast.Assign)
            for target in node.targets
            if isinstance(target, _deps.ast.Name)
        )
        exports.update(
            alias.asname or alias.name for node in module_tree.body
            if isinstance(node, _deps.ast.ImportFrom) for alias in node.names
        )
        exports_by_module[module_name] = exports

    repairs: list[str] = []
    kept_body: list[_deps.ast.stmt] = []
    for node in tree.body:
        if not isinstance(node, _deps.ast.ImportFrom) or not node.module:
            kept_body.append(node)
            continue
        exports = exports_by_module.get(node.module)
        if exports is None:
            kept_body.append(node)
            continue
        retained = []
        for alias in node.names:
            if (
                alias.asname is None
                and alias.name in _BUILTIN_EXCEPTIONS
                and alias.name not in exports
            ):
                repairs.append(f"{node.module}.{alias.name}")
            else:
                retained.append(alias)
        if retained:
            node.names = retained
            kept_body.append(node)
    if not repairs:
        return harness_source, []
    tree.body = kept_body
    return _deps.ast.unparse(_deps.ast.fix_missing_locations(tree)) + "\n", repairs
