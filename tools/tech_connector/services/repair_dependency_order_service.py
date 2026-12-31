"""Order selected repairs and invalidate proof from the same local module identities."""
from __future__ import annotations

import ast
from pathlib import Path
from typing import Any


def _path(path):
    return str(Path(path).resolve()).casefold()


def _module_matches(module, level, provider, consumer):
    parts = tuple(module.split(".")) if module else ()
    path = Path(provider).with_suffix("")
    if path.name == "__init__":
        path = path.parent
    if level:
        base = Path(consumer).parent
        for _ in range(level - 1):
            base = base.parent
        return _path(base.joinpath(*parts)) == _path(path)
    return bool(parts and path.parts[-len(parts):] == parts)


def _imports(statements):
    """Yield local spelling, module, relative level and imported symbol."""
    for node in statements:
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.asname or alias.name, alias.name, 0, ""
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                local = alias.asname or alias.name
                yield local, node.module or "", node.level, alias.name
                module = ".".join(filter(None, (node.module, alias.name)))
                yield local, module, node.level, ""


def _dotted(expr):
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        base = _dotted(expr.value)
        return base + "." + expr.attr if base else ""
    return ""


def _declarations(body, prefix=""):
    for node in body:
        if isinstance(node, ast.ClassDef):
            yield from _declarations(node.body, prefix + node.name + ".")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield prefix + node.name, node


def order_selected_repairs(targets: list[dict[str, Any]], files: list[tuple[str, str, str]]):
    """Follow calls through unchanged helpers but only schedule selected owners."""
    if len(targets) < 2:
        return list(targets), set()
    paths, declarations, imports = {}, {}, {}
    for path, original, source in files:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        key = _path(path)
        paths[key] = path
        bindings = list(_imports(tree.body))
        try:
            old = _imports(ast.parse(original).body)
            names = {item[0] for item in bindings}
            bindings.extend(item for item in old if item[0] not in names)
        except SyntaxError:
            pass
        imports[key] = bindings
        declarations.update({(key, name): node for name, node in _declarations(tree.body)})

    edges = {}

    def parents(owner):
        if owner in edges:
            return edges[owner]
        result = edges[owner] = set()
        node = declarations.get(owner)
        if node is None:
            return result
        key, name = owner
        scope = name.rpartition(".")[0]
        local = list(_imports(node.body))
        shadowed = {row[0] for row in local}
        params = {p.arg for p in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
        bindings = local + [row for row in imports[key] if row[0] not in shadowed]
        # A dependency may be passed as a callback instead of called here.
        references = {_dotted(n) for n in ast.walk(node)
                      if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, ast.Load)}
        locals_ = {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        for call in references:
            root, _, tail = call.partition(".")
            if scope and root in {"self", "cls"} and root in params and tail:
                result.add((key, scope + "." + tail))
            if not call or root in params or root in locals_:
                continue
            if (key, call) in declarations and root not in shadowed:
                result.add((key, call))
                continue
            for alias, module, level, member in bindings:
                if call != alias and not call.startswith(alias + "."):
                    continue
                symbol = ".".join(filter(None, (member, call[len(alias):].lstrip("."))))
                matches = [(p, symbol) for p, path in paths.items() if (p, symbol) in declarations
                           and _module_matches(module, level, path, paths[key])]
                if len(matches) == 1:
                    result.add(matches[0])
        return result

    selected = {}
    for item in targets:
        key = (_path(item.get("path") or ""), str(item.get("symbol") or ""))
        selected.setdefault(key, []).append(item)
    dependencies = {}
    for owner in selected:
        seen, pending = set(), [owner]
        while pending:
            child = pending.pop()
            if child not in seen:
                seen.add(child)
                pending.extend(parents(child))
        dependencies[owner] = (seen & selected.keys()) - {owner}

    providers = {(str(t["path"]), t["symbol"]) for deps in dependencies.values()
                 for dep in deps for t in selected[dep]}
    # Mutual reachability identifies a cycle. Retain its original internal
    # order, but still schedule every external producer before that group.
    pending = {a: {b for b in deps if a not in dependencies[b]} for a, deps in dependencies.items()}
    ordered = []
    while pending:
        ready = [key for key, deps in pending.items() if not deps.intersection(pending)]
        for key in ready:
            ordered.extend(selected[key])
            del pending[key]
    return ordered, providers


def expand_proof_dependency_paths(files: list[tuple[str, str, str]], selected_paths: set[str]) -> set[str]:
    """Hash transitive imports, including package initialization, without loading modules."""
    by_path = {_path(path): (path, source) for path, _, source in files}
    selected = {_path(path) for path in selected_paths}
    pending = list(selected)
    while pending:
        item = pending.pop()
        if item not in by_path:
            continue
        path, source = by_path[item]
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        for _, module, level, _ in _imports(ast.walk(tree)):
            for provider, (provider_path, _) in by_path.items():
                if provider in selected:
                    continue
                modules = [module]
                if Path(provider_path).stem == "__init__":
                    parts = module.split(".")
                    modules.extend(".".join(parts[:i]) for i in range(1, len(parts)))
                if any(_module_matches(m, level, provider_path, path) for m in modules):
                    selected.add(provider)
                    pending.append(provider)
    return {by_path[path][0] for path in selected if path in by_path}
