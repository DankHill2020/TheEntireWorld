"""Conservative Python name checks for isolated native-host script calls.

This compiles symbol metadata only. It never imports vendor modules or runs
generated source, and it is not a proof of API validity or requested behavior.
"""
from __future__ import annotations

import ast
import builtins
import symtable


def script_native_references(source, host, provided_modules=None, *, class_paths=()):
    """Resolve only statically bound vendor names, without running source.

    Constructor result types are propagated only for classes confirmed by live
    reflection. Rebindings, parameters, star imports and computed receivers
    remain unresolved; a guessed return type is never an API contract.
    """
    from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS
    roots = NATIVE_API_ROOTS.get(host, ())
    if not roots:
        return {'references': [], 'complete': False, 'reason': 'No declared native API roots.'}
    if not isinstance(source, str) or len(source) > 131072:
        return {'references': [], 'complete': False, 'reason': 'Source exceeds the native-name analysis budget.'}
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                declared = (provided_modules or {}).get(alias.name)
                if declared and declared != alias.name:
                    return {'references': [], 'complete': False,
                        'reason': '{} is a supplied alias for {}, not a verified importable module. '
                                  'Import the qualified module path.'.format(alias.name, declared)}
    if sum(1 for _ in ast.walk(tree)) > 12000:
        return {'references': [], 'complete': False, 'reason': 'Source exceeds the native-name analysis budget.'}
    if any(isinstance(node, ast.ImportFrom) and any(alias.name == '*' for alias in node.names)
           or isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
           and node.func.id in {'exec', 'eval', 'globals', 'locals'} for node in ast.walk(tree)):
        return {'references': [], 'complete': False,
                'reason': 'Dynamic namespaces or star imports prevent native API preflight. Use explicit native imports and calls.'}
    classes = set(class_paths)
    references = {}
    unresolved = 0

    def native(path):
        return any(path == root or path.startswith(root + '.') for root in roots)

    def related(path):
        return native(path) or any(root.startswith(path + '.') for root in roots)

    def scope(body, inherited, parameters=(), *, class_body=False):
        nonlocal unresolved
        nodes = []
        children = []
        pending = list(reversed(body))
        while pending:
            node = pending.pop()
            nodes.append(node)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                children.append(node)
                # Defaults/decorators execute in the enclosing scope.
                pending.extend(reversed([*node.decorator_list,
                    *getattr(getattr(node, 'args', None), 'defaults', []),
                    *(v for v in getattr(getattr(node, 'args', None), 'kw_defaults', []) if v is not None)]))
            elif not isinstance(node, ast.Lambda):
                pending.extend(reversed(list(ast.iter_child_nodes(node))))
        writes = {}
        imports = {}
        def write(name, binding=None):
            writes[name] = writes.get(name, 0) + 1
            if binding is not None:
                imports[name] = binding
        for name in parameters:
            write(name)
        for node in nodes:
            if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                write(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                write(node.name)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                write(node.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    write(alias.asname or alias.name.split('.')[0],
                          alias.name if alias.asname else alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name != '*':
                        write(alias.asname or alias.name, (node.module + '.' + alias.name)
                              if node.module and not node.level else '')
        bindings = {k:v for k,v in inherited.items() if k not in writes}
        bindings.update({k:v for k,v in imports.items() if writes[k] == 1 and v and related(v)})

        def requested_type(call, factory):
            # These accessors return an instance of their *class argument*
            # (or None), not the type of the accessor. Resolve the argument
            # through the same single-assignment aliases as a direct call.
            if host != "unreal" or factory not in {"unreal.get_editor_subsystem","unreal.get_engine_subsystem"}:
                return ""
            if len(call.args) == 1 and not call.keywords:
                arg = call.args[0]
            elif not call.args and len(call.keywords) == 1 and call.keywords[0].arg == "subsystem":
                arg = call.keywords[0].value
            else:
                return ""
            if not isinstance(arg,(ast.Name,ast.Attribute)):
                return ""
            candidate = path_of(arg)
            return candidate if candidate.startswith("unreal.") and candidate.count(".") == 1 else ""

        def path_of(node):
            if isinstance(node, ast.Name):
                return bindings.get(node.id, '')
            if isinstance(node, ast.Attribute):
                parent = path_of(node.value)
                return parent + '.' + node.attr if parent else ''
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == 'getattr' and 'getattr' not in writes
                    and 'getattr' not in bindings and len(node.args) in {2, 3}
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str) and node.args[1].value.isidentifier()):
                parent = path_of(node.args[0])
                return parent + '.' + node.args[1].value if parent else ''
            if isinstance(node, ast.Call):
                constructor = path_of(node.func)
                receiver = requested_type(node,constructor)
                if receiver:
                    return receiver if receiver in classes else ""
                return constructor if constructor in classes else ''
            return ''

        # Resolve single-assignment aliases and known constructor instances.
        for _ in range(3):
            for node in nodes:
                if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                value = path_of(node.value)
                if not value:
                    continue
                for target in targets:
                    if isinstance(target, ast.Name) and writes.get(target.id) == 1:
                        bindings[target.id] = value
        for node in nodes:
            if isinstance(node, ast.Call):
                path = path_of(node.func)
                if path and native(path):
                    # Distinct calls on one line can have different flag contracts.
                    key = (path, node.lineno, node.col_offset, node.end_lineno, node.end_col_offset)
                    names = []
                    dynamic = False
                    for kw in node.keywords:
                        if kw.arg is not None:
                            names.append(kw.arg)
                        elif isinstance(kw.value, ast.Dict):
                            pending = [kw.value]
                            while pending:
                                mapping = pending.pop()
                                for field, value in zip(mapping.keys, mapping.values):
                                    if field is None and isinstance(value, ast.Dict):
                                        pending.append(value)
                                    elif isinstance(field, ast.Constant) and isinstance(field.value, str):
                                        names.append(field.value)
                                    else:
                                        dynamic = True
                        else:
                            dynamic = True
                    references[key] = {'path': path, 'line': node.lineno, 'usage': 'call',
                        'keyword_names': names,
                        'has_kwargs_expansion': dynamic}
                    receiver = requested_type(node,path)
                    if receiver:
                        references[(receiver, *key[1:])] = {
                            'path':receiver, 'line':node.lineno, 'usage':'receiver_class',
                            'keyword_names':[], 'has_kwargs_expansion':False}
                elif isinstance(node.func, ast.Attribute):
                    unresolved += 1
        for child in children:
            if isinstance(child, ast.ClassDef):
                scope(child.body, bindings, class_body=True)
            else:
                args = child.args
                # Class locals are not enclosing lexical bindings of methods.
                scope(child.body, inherited if class_body else bindings, [a.arg for a in
                    [*args.posonlyargs, *args.args, *args.kwonlyargs,
                     *([args.vararg] if args.vararg else []), *([args.kwarg] if args.kwarg else [])]])
    supplied = dict(provided_modules or {})
    # Hosts declaring globals with their native module name need no aliases.
    for root in roots:
        if '.' not in root:
            supplied.setdefault(root, root)
    scope(tree.body, supplied)
    return {'references': list(references.values()), 'complete': unresolved == 0,
            'unresolved_attribute_calls': unresolved,
            'scope': 'Static vendor call paths only. Dynamic receivers, signatures, argument values, control flow and behavior require separate validation.'}


def inspect_script_scope(source: str, provided_globals: tuple[str, ...] | None):
    """Report only globals that cannot be supplied by this script or its host.

    Dynamic namespace writes and star imports make a static conclusion unsafe.
    Those scripts retain their normal execution/permission checks; this check
    reports that its coverage is incomplete instead of rejecting valid Python.
    """
    if provided_globals is None:
        return {'checked': False, 'reason': 'Host script namespace is not declared.', 'undefined': []}
    if len(source) > 131072:
        return {'checked': False, 'reason': 'Source exceeds the bounded name-analysis budget.', 'undefined': []}
    tree = ast.parse(source)
    if any((isinstance(node, ast.ImportFrom) and any(alias.name == '*' for alias in node.names))
           or (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
               and node.func.id in {'exec', 'eval', 'globals', 'locals'}) for node in ast.walk(tree)):
        return {'checked': False, 'reason': 'Dynamic namespace access requires runtime inspection.', 'undefined': []}
    root = symtable.symtable(source, '<host-script>', 'exec')
    tables = []
    pending = [root]
    while pending:
        table = pending.pop()
        # Python 3.14 also exposes lazy annotation/type-parameter scopes. Their
        # names do not necessarily execute when this script runs.
        if table.get_type() not in {'module', 'function', 'class'}:
            continue
        tables.append(table)
        pending.extend(table.get_children())
    supplied = set(dir(builtins)) | set(provided_globals) | {'__builtins__'}
    supplied.update(symbol.get_name() for symbol in root.get_symbols()
                    if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace())
    # A helper can legitimately initialize a global before another function
    # reads it. We do not attempt call-order proof here.
    supplied.update(symbol.get_name() for table in tables for symbol in table.get_symbols()
                    if symbol.is_global() and (symbol.is_assigned() or symbol.is_imported()))
    undefined = []
    seen = set()
    for table in tables:
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if symbol.is_global() and symbol.is_referenced() and name not in supplied:
                key = (table.get_name(), table.get_lineno(), name)
                if key not in seen:
                    seen.add(key)
                    undefined.append({'name': name, 'scope': table.get_name(),
                                      'scope_line': table.get_lineno()})
    return {'checked': True, 'undefined': undefined,
            'scope': 'Missing global bindings only; excludes API/member validity, control flow and behavior.'}


def script_scope_findings(source, provided_globals):
    result = inspect_script_scope(source, provided_globals)
    return ["script.run.code: {!r} is undefined in scope {!r}. Each call has an isolated namespace; "
            "import dependencies or resolve native objects inside this script.".format(row['name'], row['scope'])
            for row in result['undefined']]


def script_is_observation_only(source):
    """Recognize plain inspection scripts for plan completeness, never permission.

    Unknown calls remain potentially mutating. This is deliberately narrower
    than an effect proof and never authorizes execution or automatic replay.
    """
    if not isinstance(source, str) or len(source) > 131072:
        return False
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return False
    read_names = {'print', 'len', 'list', 'dict', 'set', 'tuple', 'str', 'repr', 'int', 'float', 'bool',
        'type', 'isinstance', 'issubclass', 'getattr', 'hasattr', 'enumerate', 'range', 'zip', 'iter', 'next',
        'sorted', 'min', 'max', 'sum', 'all', 'any', 'abs', 'round', 'Exception', 'RuntimeError', 'ValueError',
        'KeyError', 'AssertionError', 'keys', 'values', 'items', 'get', 'find', 'find_by_id', 'copy',
        'as_pointer', 'path_resolve', 'path_from_id', 'ls', 'objExists', 'getAttr', 'listRelatives',
        'listConnections', 'listAttr', 'nodeType', 'polyEvaluate', 'attributeQuery', 'dumps'}
    read_members = read_names - set(dir(builtins))
    pending = list(tree.body)
    while pending:
        node = pending.pop()
        # Decorators, defaults and class bodies can execute at definition
        # time. Keep definitions unknown rather than claiming pure reads.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return False
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
            targets = getattr(node, 'targets', [getattr(node, 'target', None)])
            if any(isinstance(part, (ast.Attribute, ast.Subscript)) for target in targets if target is not None
                    for part in ast.walk(target)):
                return False
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ''
            query = name in {'xform','keyframe','skinCluster','skinPercent'} and any(kw.arg in {'query','q'} and isinstance(kw.value, ast.Constant)
                and kw.value.value is True for kw in node.keywords)
            known_read = name in (read_names if isinstance(node.func, ast.Name) else read_members)
            if not known_read and not query and not (
                    name.startswith(('get_', 'find_', 'list_', 'inspect_', 'is_', 'has_'))
                    and not any(word in name for word in ('create','ensure','update','set_','remove','delete'))):
                return False
        pending.extend(ast.iter_child_nodes(node))
    return True
