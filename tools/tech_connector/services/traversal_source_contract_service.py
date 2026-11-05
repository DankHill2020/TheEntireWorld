"""Conservative diagnostics for explicit missing-leaf traversal contracts."""
from __future__ import annotations
import ast,re


def missing_leaf_return_errors(function: ast.FunctionDef | ast.AsyncFunctionDef, requirements: list[str]) -> list[str]:
    """Flag a direct missing-adjacency return that omits a required reachable leaf."""
    text=' '.join(requirements).casefold()
    if not ('missing' in text and 'leaf' in text and re.search(r'depth[- ]first',text)):return []
    parameters={a.arg for a in [*function.args.posonlyargs,*function.args.args,*function.args.kwonlyargs]}
    for node in ast.walk(function):
        if not isinstance(node,ast.If) or len(node.body)!=1 or not isinstance(node.body[0],ast.Return):continue
        condition=node.test;value=node.body[0].value
        empty=value is None or isinstance(value,ast.Constant) and value.value is None or isinstance(value,(ast.List,ast.Tuple)) and not value.elts
        if (empty and isinstance(condition,ast.Compare) and len(condition.ops)==1 and isinstance(condition.ops[0],ast.NotIn)
                and isinstance(condition.left,ast.Name) and isinstance(condition.comparators[0],ast.Name) and condition.comparators[0].id in parameters):
            return ['The explicit missing-leaf contract is contradicted by an immediate empty return when a reachable node lacks an adjacency entry. Such a node still belongs in the ordered result with zero outgoing edges. Preserve cycle checks and caller inputs; do not skip the node before recording it.']
    return []
