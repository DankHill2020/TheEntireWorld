"""Discard echoed read-only dependency definitions, never apply their bodies."""
from __future__ import annotations
import ast,re
from typing import Any

def normalize_verified_dependency_echo(source: str, owner: str, dependencies: list[dict[str,Any]]) -> tuple[str,bool]:
    """Select one owned callable only when every extra definition is evidenced.

    :param source: Model response after ordinary raw-source normalization.
    :param owner: Exact owned function name.
    :param dependencies: Verified external/sibling callable signatures, not model claims.
    :return: Owned model source only, or unchanged response when any boundary is uncertain.
    """
    try:tree=ast.parse(source)
    except SyntaxError:return source,False
    available={str(row.get('name')) for row in dependencies if row.get('name') and re.search(r'(?<![\w.])'+re.escape(str(row['name']))+r'\s*\(',str(row.get('signature') or ''))}
    matches=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==owner]
    if len(matches)!=1 or len(tree.body)==1:return source,False
    for node in tree.body:
        if node is matches[0]:continue
        if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) or node.name not in available or node.name==owner:return source,False
    return ast.unparse(matches[0]),True
