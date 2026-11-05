"""Expand inline callable bodies before inserting body documentation."""
import ast,re

def expand_inline_callable_bodies(source):
    """Retain inline statements and comments while giving a docstring its own line."""
    try:tree=ast.parse(source)
    except SyntaxError:return source
    lines=source.splitlines(keepends=True);changes=[]
    for node in ast.walk(tree):
        if not isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) or not node.body or node.body[0].lineno!=node.lineno:continue
        line=lines[node.lineno-1];offset=node.body[0].col_offset
        raw=line.encode('utf-8');header=raw[:offset].decode('utf-8').rstrip();body=raw[offset:].decode('utf-8')
        indent=re.match(r'\s*',line).group(0)+'    '
        changes.append((node.lineno-1,header+'\n'+indent+body))
    for index,replacement in sorted(changes,reverse=True):lines[index]=replacement
    updated=''.join(lines)
    try:ast.parse(updated)
    except SyntaxError:return source
    return updated
