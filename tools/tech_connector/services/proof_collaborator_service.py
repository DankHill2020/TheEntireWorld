"""Ground local unit-test collaborators in actual imports and declarations."""
from __future__ import annotations
import ast
import re
from pathlib import Path


def evidenced_original_project_imports(owner_path: str, files: list[tuple[str, str, str]]) -> list[str]:
    """Recover original project bindings only when their provider still exists.

    :param owner_path: Consumer module being repaired.
    :param files: Original and current generated source overlay.
    :return: Verified original project import statements for repair context.
    """
    original = next((old for path, old, _ in files
                     if Path(path).resolve() == Path(owner_path).resolve()), '')
    try:
        tree = ast.parse(original)
    except SyntaxError:
        return []
    result = []
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            continue
        parts = tuple(node.module.split('.'))
        providers = [source for path, _, source in files
                     if tuple(Path(path).with_suffix('').parts[-len(parts):]) == parts]
        if len(providers) != 1:
            continue
        try:
            provider = ast.parse(providers[0])
        except SyntaxError:
            continue
        public = {item.name for item in provider.body
                  if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
        if all(alias.name in public for alias in node.names):
            result.append(ast.unparse(node))
    return result


def imported_helper_consumer_owner(text: str, declarations: list[dict]) -> str:
    """Resolve imported-helper usage to an unambiguous importing callable.

    :param text: Authoritative requirement clause.
    :param declarations: Verified declarations with paths and declaration IDs.
    :return: Consumer declaration ID, or an empty string when evidence is ambiguous.
    """
    match = re.search(r'\buse\s+(?:the\s+)?imported\s+([A-Za-z_]\w*)\s+helper\b', text, re.I)
    if not match:
        return ''
    helper = match.group(1)
    candidates = []
    for path in dict.fromkeys(str(row.get('path') or '') for row in declarations):
        if not path:
            continue
        try:
            tree = ast.parse(Path(path).read_text(encoding='utf-8'))
        except (OSError, UnicodeError, SyntaxError):
            continue
        imported = any(isinstance(node, ast.ImportFrom) and any(
            alias.name == helper or alias.asname == helper for alias in node.names
        ) for node in tree.body)
        if not imported:
            continue
        functions = [row for row in declarations if str(row.get('path')) == path
                     and row.get('kind') in {'function', 'async_function'}
                     and row.get('owner') != helper]
        if len(functions) == 1:
            candidates.append(str(functions[0]['declaration_id']))
    return candidates[0] if len(candidates) == 1 else ''


def imported_helper_shadow_error(tree: ast.Module, owner: ast.AST, original: str, text: str) -> str:
    """Reject copied local helpers when the contract explicitly requires an import.

    :param tree: Candidate module syntax tree.
    :param owner: Approved consumer declaration.
    :param original: Original consumer module, used only for import provenance.
    :param text: Consumer's authoritative requirements.
    :return: A precise structural failure, or empty text when none is proven.
    """
    match = re.search(r'\buse\s+(?:the\s+)?imported\s+([A-Za-z_]\w*)\s+helper\b', text, re.I)
    if not match:
        return ''
    descriptor = match.group(1)
    try:
        seed = ast.parse(original)
    except SyntaxError:
        return ''
    imports = {(node.module, alias.name) for node in ast.walk(seed)
               if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module
               for alias in node.names if alias.name != '*'}
    matches = {(provider, name) for provider, name in imports if name == descriptor}
    if not matches:
        matches = {(provider, name) for provider, name in imports
                   if provider.rsplit('.', 1)[-1] == descriptor}
        mentioned = {(provider, name) for provider, name in matches
                     if re.search(r'\b' + re.escape(name) + r'\b', text)}
        if mentioned: matches = mentioned
    if len(matches) != 1:
        return ''
    provider, name = next(iter(matches))
    aliases = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and node.module
        and (
            (node.level == 0 and node.module == provider)
            or provider.endswith("." + node.module)
        )
        for alias in node.names
        if alias.name == name
    }
    pending = list(getattr(owner, 'body', []))
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in aliases | {name}:
                return f'Use the imported {provider}.{name} helper; a local declaration shadows it. Remove the copied helper and call the evidenced import.'
            # Declarations in another lexical scope do not shadow this caller.
            continue
        pending.extend(ast.iter_child_nodes(node))
    module_aliases = set()
    for statement in ast.walk(tree):
        if isinstance(statement, ast.Import):
            for alias in statement.names:
                if alias.name == provider:
                    module_aliases.add(alias.asname or alias.name)
        elif isinstance(statement, ast.ImportFrom) and statement.module and statement.level == 0:
            for alias in statement.names:
                if f'{statement.module}.{alias.name}' == provider:
                    module_aliases.add(alias.asname or alias.name)
    for call in ast.walk(owner):
        if not isinstance(call, ast.Call):
            continue
        if isinstance(call.func, ast.Name) and call.func.id in aliases:
            return ''
        if isinstance(call.func, ast.Attribute) and call.func.attr == name and ast.unparse(call.func.value) in module_aliases:
            return ''
    return f'Use the imported {provider}.{name} helper; no call through its evidenced import is present. Import that helper in this consumer and call it instead of duplicating its calculation.'


def verified_function_import_aliases(tree: ast.Module, files: list[tuple[str, str, str]]) -> dict[str, str]:
    """Resolve only unambiguous aliases of actual generated declarations.

    :param tree: Disposable test syntax tree.
    :param files: Verified generated module overlay.
    :return: Imported alias to real declaration name; unknown imports are omitted.
    """
    declarations: dict[str, list[str]] = {}
    for path, _original, source in files:
        try:
            module_tree = ast.parse(source)
        except SyntaxError:
            continue
        for node in module_tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                declarations.setdefault(node.name, []).append(path)
    shadowed = {node.id for statement in tree.body
                if not isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                for node in ast.walk(statement)
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
    shadowed.update(node.name for node in tree.body
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
    aliases = {}
    for node in tree.body:
        if not isinstance(node, ast.ImportFrom) or node.level or not node.module:
            continue
        parts = tuple(node.module.split('.'))
        for alias in node.names:
            owners = declarations.get(alias.name, [])
            binding = alias.asname or alias.name
            if binding not in shadowed and len(owners) == 1:
                if tuple(Path(owners[0]).with_suffix('').parts[-len(parts):]) == parts:
                    aliases[binding] = alias.name
    return aliases


def module_function_proof_interface(source: str) -> str:
    """Expose imports, literal constants and signatures without candidate logic.

    :param source: Generated module source, never executed by this renderer.
    :return: API evidence for an independent test writer.
    """
    tree = ast.parse(source)
    lines = []
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            lines.append(ast.unparse(node))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            try:
                ast.literal_eval(node.value)
            except (ValueError, TypeError):
                continue
            lines.append(ast.unparse(node))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            signature = ('async def ' if isinstance(node, ast.AsyncFunctionDef) else 'def ')
            signature += f'{node.name}({ast.unparse(node.args)})'
            if node.returns is not None:
                signature += ' -> ' + ast.unparse(node.returns)
            lines.append(signature)
    return '\n'.join(lines)


def local_collaborator_bindings(
    owner_path: str, owner_symbol: str, files: list[tuple[str, str, str]],
) -> list[dict[str, str]]:
    """Resolve patch bindings for real generated project collaborators.

    :param owner_path: Source module containing the callable being tested.
    :param owner_symbol: Exact module-level function owner.
    :param files: Generated project source overlay.
    :return: Verified import bindings and dependency signatures.
    """
    source = next((source for path, _, source in files
                   if Path(path).resolve() == Path(owner_path).resolve()), '')
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    owner = next((node for node in tree.body if isinstance(node, ast.FunctionDef)
                  and node.name == owner_symbol), None)
    if owner is None:
        return []
    called = {node.func.id for node in ast.walk(owner)
              if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    result = []
    for statement in [*tree.body, *list(ast.walk(owner))]:
        if not isinstance(statement, ast.ImportFrom) or statement.level or not statement.module:
            continue
        parts = statement.module.split('.')
        dependency = next(((path, source) for path, _, source in files
                           if tuple(Path(path).with_suffix('').parts[-len(parts):]) == tuple(parts)), None)
        if dependency is None:
            continue
        try:
            dependency_tree = ast.parse(dependency[1])
            project_root = Path(dependency[0]).parents[len(parts)-1]
            owner_module = '.'.join(Path(owner_path).relative_to(project_root).with_suffix('').parts)
        except (SyntaxError, ValueError, IndexError):
            continue
        for alias in statement.names:
            local_name = alias.asname or alias.name
            declaration = next((node for node in dependency_tree.body
                                if isinstance(node, ast.FunctionDef) and node.name == alias.name), None)
            if local_name not in called or declaration is None:
                continue
            binding = (f'{owner_module}.{local_name}' if statement in tree.body
                       else f'{statement.module}.{alias.name}')
            result.append({'binding': binding, 'local_name': local_name,
                           'return_annotation':ast.unparse(declaration.returns) if declaration.returns else '',
                           'signature': f'{alias.name}({ast.unparse(declaration.args)})'})
    return result
