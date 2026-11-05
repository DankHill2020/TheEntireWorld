"""Resolve explicitly mentioned local dependency interfaces without adding edit targets."""
from __future__ import annotations
import ast,re
from pathlib import Path

def dependency_interfaces(prompt: str, owner_path: str) -> str:
    """Return verified import evidence for explicitly named nearby Python modules.

    :param prompt: User request containing relative Python paths.
    :param owner_path: Existing repair target path.
    :return: Verified import and signature evidence; dependency files remain unchanged.
    """
    owner=Path(owner_path).resolve();evidence=[]
    for relative in dict.fromkeys(re.findall(r'(?<![\w/])([A-Za-z_]\w*(?:/[A-Za-z_]\w*)+\.py)\b',prompt)):
        candidates={parent.joinpath(relative).resolve() for parent in list(owner.parents)[:8] if parent.joinpath(relative).is_file()}
        if len(candidates)!=1:continue
        path=next(iter(candidates))
        if path==owner:continue
        try:tree=ast.parse(path.read_text(encoding='utf-8'))
        except (OSError,SyntaxError,UnicodeError):continue
        module=relative[:-3].replace('/','.')
        for node in tree.body:
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and not node.name.startswith('_'):
                evidence.append(f'Verified read-only dependency: from {module} import {node.name}; signature {node.name}({ast.unparse(node.args)}). Import inside the replacement function if module imports cannot be changed.')
    return '\n'.join(evidence)[:6000]

def original_dependency_sources(prompt: str, files: list[tuple[str,str,str]], owner: str) -> list[dict[str,str]]:
    """Read original dependency definitions while excluding candidate owner code.

    :param prompt: Request naming local dependency modules.
    :param files: Original and candidate overlay sources.
    :param owner: Candidate function whose implementation is excluded.
    :return: Original dependency definitions for independent modeling.
    """
    originals={Path(path).resolve():original for path,original,_ in files};result=[]
    for owner_path,original,candidate in files:
        try:has_owner=any(isinstance(node,ast.FunctionDef) and node.name==owner for node in ast.parse(candidate).body)
        except SyntaxError:continue
        if not has_owner:continue
        base=Path(owner_path).resolve()
        for relative in dict.fromkeys(re.findall(r'(?<![\w/])([A-Za-z_]\w*(?:/[A-Za-z_]\w*)+\.py)\b',prompt)):
            candidates={parent.joinpath(relative).resolve() for parent in list(base.parents)[:8] if parent.joinpath(relative).is_file()}
            if len(candidates)!=1:continue
            path=next(iter(candidates))
            if path==base or path in originals:continue
            try:
                source=path.read_text(encoding='utf-8')
                definitions=[ast.unparse(node) for node in ast.parse(source).body if isinstance(node,ast.FunctionDef) and not node.name.startswith('_') and node.name!=owner]
            except (OSError,SyntaxError,UnicodeError):continue
            if definitions:result.append({'module':relative[:-3].replace('/','.'),'original_definitions':'\n\n'.join(definitions)[:5000]})
    return result
