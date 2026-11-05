"""Drop only unchanged, evidenced literal context echoed around one owner."""
from __future__ import annotations
import ast
from typing import Any


def normalize_literal_context_echo(source: str, owner: str, interfaces: list[str]) -> tuple[str,bool]:
    """Extract one function only when every extra assignment exactly echoes evidence."""
    try:tree=ast.parse(source)
    except SyntaxError:return source,False
    functions=[node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and node.name==owner]
    if len(functions)!=1 or len(tree.body)==1:return source,False
    known: dict[str,set[str]]={}
    def literal_assignment(node: Any) -> tuple[str,str] | None:
        if not isinstance(node,ast.Assign) or len(node.targets)!=1 or not isinstance(node.targets[0],ast.Name):return None
        try:ast.literal_eval(node.value)
        except (ValueError,TypeError):return None
        return node.targets[0].id,ast.dump(node.value,include_attributes=False)
    for interface in interfaces:
        body=str(interface).partition(': ')[2] or str(interface)
        for fragment in body.split(';'):
            try:parsed=ast.parse(fragment.strip())
            except SyntaxError:continue
            if len(parsed.body)!=1:continue
            item=literal_assignment(parsed.body[0])
            if item:known.setdefault(item[0],set()).add(item[1])
    for node in tree.body:
        if node is functions[0]:continue
        item=literal_assignment(node)
        if item is None or known.get(item[0])!={item[1]}:return source,False
    return ast.unparse(functions[0]),True
