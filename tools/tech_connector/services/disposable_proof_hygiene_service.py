"""Remove provably inert unused literal setup from generated unittest methods."""
from __future__ import annotations
import ast


def prune_unused_literal_fixtures(source: str) -> tuple[str, list[str]]:
    """Leave calls, assertions, exceptions and all executable proof unchanged."""
    try:tree=ast.parse(source)
    except SyntaxError:return source,[]
    removed=[]
    for method in ast.walk(tree):
        if not isinstance(method,ast.FunctionDef) or not method.name.startswith("test_"):continue
        if any(isinstance(n,(ast.Global,ast.Nonlocal)) or (isinstance(n,ast.Name) and n.id in {"locals","vars","eval","exec"}) or (isinstance(n,ast.Attribute) and n.attr in {"f_locals","currentframe","_getframe"}) for n in ast.walk(method)):
            continue
        loaded={n.id for n in ast.walk(method) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}
        body=[]
        for statement in method.body:
            if isinstance(statement,ast.Assign) and len(statement.targets)==1 and isinstance(statement.targets[0],ast.Name):
                name=statement.targets[0].id
                if name not in loaded and not name.startswith('_'):
                    try:ast.literal_eval(statement.value)
                    except (ValueError,TypeError,SyntaxError,MemoryError,RecursionError):pass
                    else:
                        removed.append(method.name+":"+name);continue
            body.append(statement)
        # Do not turn an empty method into a passing test or invent a pass body.
        if body:method.body=body
        else:removed=[name for name in removed if not name.startswith(method.name+":")]
    if not removed:return source,[]
    ast.fix_missing_locations(tree)
    return ast.unparse(tree).rstrip()+"\n",removed
