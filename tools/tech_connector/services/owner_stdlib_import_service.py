"""Restore explicit standard-library module imports in exact-owner drafts."""
import ast,re

_ALLOWED={'math','cmath','decimal','fractions','statistics','itertools','functools','operator','collections','re'}

def restore_requested_stdlib_imports(replacement,original_module,request):
    """Add only imports for unbound qualified modules explicitly named by the user."""
    try:
        tree=ast.parse(replacement);original=ast.parse(original_module)
    except SyntaxError:return replacement,[]
    if len(tree.body)!=1 or not isinstance(tree.body[0],(ast.FunctionDef,ast.AsyncFunctionDef)):return replacement,[]
    owner=tree.body[0]
    def bindings(nodes):
        names=set()
        for node in nodes:
            if isinstance(node,ast.Name) and isinstance(node.ctx,(ast.Store,ast.Param)):names.add(node.id)
            if isinstance(node,ast.arg):names.add(node.arg)
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):names.add(node.name)
            if isinstance(node,ast.Import):names.update(alias.asname or alias.name.split('.')[0] for alias in node.names)
            if isinstance(node,ast.ImportFrom):names.update(alias.asname or alias.name for alias in node.names)
        return names
    global_nodes=[node for statement in original.body for node in ([statement] if isinstance(statement,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) else ast.walk(statement))]
    bound=bindings(global_nodes)|bindings(ast.walk(owner))
    used={node.value.id for node in ast.walk(owner) if isinstance(node,ast.Attribute) and isinstance(node.value,ast.Name)}
    missing=sorted(name for name in used & _ALLOWED if name not in bound and re.search(r'\b'+re.escape(name)+r'\.',request))
    if not missing:return replacement,[]
    index=1 if ast.get_docstring(owner) is not None else 0
    owner.body[index:index]=[ast.Import(names=[ast.alias(name=name,asname=None)]) for name in missing]
    return ast.unparse(ast.fix_missing_locations(tree)),missing
