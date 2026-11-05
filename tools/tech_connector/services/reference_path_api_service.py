"""Conservative missing-member findings for definitely constructed lexical paths."""
from __future__ import annotations
import ast
from pathlib import Path

def missing_path_api_errors(tree: ast.Module) -> list[str]:
    """Find missing Path methods without executing reference code.

    :param tree: Parsed independently authored reference module.
    :return: Findings for definitely typed, uniquely bound Path receivers only.
    """
    errors=[]
    imports={a.asname or a.name for n in ast.walk(tree) if isinstance(n,ast.ImportFrom) and n.module=='pathlib' for a in n.names if a.name in {'Path','PurePath','PosixPath','WindowsPath','PurePosixPath','PureWindowsPath'}}
    modules={a.asname or a.name for n in ast.walk(tree) if isinstance(n,ast.Import) for a in n.names if a.name=='pathlib'}
    for function in [n for n in tree.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))]:
        if any(isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.Lambda)) for statement in function.body for n in ast.walk(statement)): continue
        nodes=[n for statement in function.body for n in ast.walk(statement)]
        stores={n.id for n in nodes if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)}
        params={a.arg for a in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
        shadowed=stores|params
        constructors=imports-shadowed; qualifiers=modules-shadowed; known=set()
        def path(value: ast.AST) -> bool:
            if isinstance(value,ast.Name): return value.id in known
            if isinstance(value,ast.Call):
                f=value.func
                if isinstance(f,ast.Name) and f.id in constructors: return True
                if isinstance(f,ast.Attribute) and isinstance(f.value,ast.Name) and f.value.id in qualifiers and f.attr in {'Path','PurePath','PosixPath','WindowsPath','PurePosixPath','PureWindowsPath'}: return True
                if isinstance(f,ast.Attribute) and f.attr in {'with_name','with_suffix','joinpath','relative_to'}:return path(f.value)
            if isinstance(value,ast.Attribute) and value.attr=='parent': return path(value.value)
            if isinstance(value,ast.BinOp) and isinstance(value.op,ast.Div): return path(value.left)
            return False
        bindings={name:sum(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store) and n.id==name for n in nodes) for name in stores}
        for _ in range(3):
            for n in nodes:
                if isinstance(n,ast.Assign) and path(n.value):
                    known.update(t.id for t in n.targets if isinstance(t,ast.Name) and bindings[t.id]==1 and t.id not in params)
                elif isinstance(n,ast.AnnAssign) and n.value is not None and path(n.value) and isinstance(n.target,ast.Name) and bindings[n.target.id]==1 and n.target.id not in params:
                    known.add(n.target.id)
        for n in nodes:
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and path(n.func.value) and not hasattr(Path,n.func.attr):
                errors.append('Independent reference calls missing pathlib.Path.'+n.func.attr+'; use an evidenced lexical Path API or validate text before constructing a Path.')
    return list(dict.fromkeys(errors))
