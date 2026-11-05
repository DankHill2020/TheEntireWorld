"""Recognize explicitly supplied class APIs without inventing callable surfaces."""
from __future__ import annotations

import ast
import re


def has_explicit_class_callable(source: str, owner: str, requirements: str) -> bool:
    """Identify literal existing members or explicitly declared API signatures.

    :param source: Original source used as declaration evidence only.
    :param owner: Exact class owner, including nested-class qualification.
    :param requirements: Original approved owner clauses.
    :return: Whether the public callable surface is explicitly supplied already.
    """
    try:
        node: ast.AST = ast.parse(source)
        for part in owner.split('.'):
            matches = [child for child in getattr(node,'body',[])
                       if isinstance(child,ast.ClassDef) and child.name == part]
            if len(matches) != 1:
                return False
            node = matches[0]
    except SyntaxError:
        return False
    methods = [child.name for child in node.body if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef))
               and child.name != '__init__']
    if any(re.search(r'(?<![.\w])' + re.escape(method) + r'\s*\(', requirements)
           for method in methods):
        return True
    modifiers = r'(?:an?|the|new|public|private|static|instance|class|method|function|callable|named|thread-safe|threadsafe|atomic|asynchronous|synchronous|async|sync|bounded|lock-protected)'
    pattern = (r'\b(?:define|implement|provide|expose|add|support|offer)\w*\s+'
               + r'(?:' + modifiers + r'\s+){0,5}([A-Za-z_]\w*)\s*\(')
    return any(match.group(1)[0].islower() or match.group(1).startswith('_')
               for match in re.finditer(pattern,requirements,re.I))
