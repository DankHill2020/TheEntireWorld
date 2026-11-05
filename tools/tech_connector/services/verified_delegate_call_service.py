"""Check required arguments against verified project helper signatures."""
import ast

def verified_delegate_call_errors(function, dependencies, *, module_tree=None):
    """Return caller-owned findings for certain missing arguments; never invent fixes."""
    signatures={}
    for row in dependencies:
        try:
            node=ast.parse('def '+row['signature']+':\n    pass').body[0]
        except (KeyError,SyntaxError,TypeError):
            continue
        signatures[row['name']]=node.args
    bindings={name:name for name in signatures}
    imports=[n for n in ast.walk(function) if isinstance(n,ast.ImportFrom)]
    if module_tree is not None:imports += [n for n in module_tree.body if isinstance(n,ast.ImportFrom)]
    for node in imports:
        for alias in node.names:
            if alias.name in signatures:bindings[alias.asname or alias.name]=alias.name
    shadowed={n.id for n in ast.walk(function) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
    shadowed.update(a.arg for a in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs])
    findings=[]
    for call in ast.walk(function):
        if not isinstance(call,ast.Call) or not isinstance(call.func,ast.Name):continue
        if call.func.id in shadowed or call.func.id not in bindings:continue
        if any(isinstance(arg,ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords):continue
        name=bindings[call.func.id];args=signatures[name]
        positional=[*args.posonlyargs,*args.args];required=positional[:len(positional)-len(args.defaults)]
        keywords={kw.arg for kw in call.keywords}
        missing=[arg.arg for i,arg in enumerate(required) if i>=len(call.args) and (arg in args.posonlyargs or arg.arg not in keywords)]
        missing += [arg.arg for arg,default in zip(args.kwonlyargs,args.kw_defaults) if default is None and arg.arg not in keywords]
        if missing:findings.append('Verified project helper call omits required arguments: '+name+'('+', '.join(missing)+'). Repair this caller against the evidenced helper signature; do not change the helper interface.')
    return list(dict.fromkeys(findings))
