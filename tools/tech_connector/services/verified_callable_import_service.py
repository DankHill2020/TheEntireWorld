"""Bind only verified dependency imports in a model-written callable."""
from __future__ import annotations
import ast,re,symtable
from .read_only_dependency_evidence_service import dependency_interfaces

def bind_verified_callable_imports(source: str, owner_path: str, prompt: str, module_source: str='') -> str:
    """Add local imports for unbound evidenced callables without changing algorithms.

    :param source: Model-written single function.
    :param owner_path: Original target file path.
    :param prompt: Original user request naming dependencies.
    :param module_source: Existing module for already-bound name detection.
    :return: Function with verified local imports, or unchanged source.
    """
    try:
        tree=ast.parse(source)
        if len(tree.body)!=1 or not isinstance(tree.body[0],(ast.FunctionDef,ast.AsyncFunctionDef)):return source
        function=tree.body[0]
        # Python 3.14 changed the symtable representation used for function
        # annotations/templates, which can collapse unresolved names into an
        # internal ``.format`` symbol. AST load/store analysis is stable across
        # supported Python versions and is sufficient here because we only bind
        # names backed by verified dependency evidence or stdlib attributes.
        loaded={node.id for node in ast.walk(function) if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load)}
        local={node.id for node in ast.walk(function) if isinstance(node,ast.Name) and isinstance(node.ctx,(ast.Store,ast.Del))}
        local.update(arg.arg for arg in (*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs))
        if function.args.vararg:local.add(function.args.vararg.arg)
        if function.args.kwarg:local.add(function.args.kwarg.arg)
        missing=loaded-local
        existing=symtable.symtable(module_source or 'pass','<module>','exec')
        bound={symbol.get_name() for symbol in existing.get_symbols() if symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()}
        missing-=bound
        evidence=dependency_interfaces(prompt,owner_path)
        bindings={}
        for module,name in re.findall(r'Verified read-only dependency: from ([\w.]+) import (\w+);',evidence):
            bindings.setdefault(name,set()).add(module)
        imports=[]
        for name in sorted(missing):
            modules=bindings.get(name,set())
            if len(modules)==1:imports.append(ast.ImportFrom(module=next(iter(modules)),names=[ast.alias(name=name)],level=0))
            elif name=='OrderedDict':
                import collections
                if hasattr(collections,name):imports.append(ast.ImportFrom(module='collections',names=[ast.alias(name=name)],level=0))
        if not imports:return source
        index=1 if ast.get_docstring(function,clean=False) is not None else 0
        function.body[index:index]=imports
        return ast.unparse(ast.fix_missing_locations(tree))+'\n'
    except (SyntaxError,ValueError,IndexError):return source
