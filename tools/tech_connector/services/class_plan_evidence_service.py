"""Resolve unambiguous class interface and ownership metadata from source evidence."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
from typing import Any


def explicit_constructor_interface(owner: str, request: str) -> str:
    """Read a declarative literal constructor signature; never generate its body."""
    if os.environ.get('TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE', '1') != '1':
        return ''
    for match in re.finditer(r'(?<![.\w])' + re.escape(owner) + r'\s*\(',request):
        before=request[max(0,match.start()-70):match.start()]
        if re.search(r'\b(?:example|e\.g\.|call|invoke|using)\b[^.!?]*$',before,re.I):
            continue
        opening=request.find('(',match.start()); level=1; index=opening+1
        quote=None; escaped=False
        while index<len(request) and level:
            char=request[index]
            if quote:
                if escaped: escaped=False
                elif char=='\\': escaped=True
                elif char==quote: quote=None
            elif char in ('"',"'"): quote=char
            elif char=='(': level+=1
            elif char==')': level-=1
            index+=1
        if level or not re.match(r'\s+(?:must|should|shall)\b',request[index:],re.I):
            continue
        parameters=request[opening+1:index-1]
        try:
            definition=ast.parse('def constructor('+parameters+'):\n    pass\n').body[0]
        except SyntaxError:
            continue
        args=definition.args
        positional=[*args.posonlyargs,*args.args]
        if not positional or positional[0].arg!='self':
            (args.posonlyargs if args.posonlyargs else args.args).insert(0,ast.arg(arg='self'))
        return 'def __init__('+ast.unparse(args)+') -> None'
    return ''


def overlay_constructor_interface(signatures: list[str], owner: str, request: str) -> list[str]:
    """Overlay only an explicitly requested constructor; retain all other members."""
    requested=explicit_constructor_interface(owner,request)
    if not requested:
        return signatures
    retained=[signature for signature in signatures if not re.match(r'(?:async\s+)?def\s+__init__\s*\(',signature)]
    return [requested,*retained]


def resolve_single_class_plan(manifest: list[dict[str,Any]], ledger: list[dict[str,Any]],
                              unresolved: list[dict[str,Any]]) -> tuple[list[dict[str,Any]],list[dict[str,Any]]]:
    """Bind file-scoped requirements only when one existing class is the sole owner.

    Modules with other functions, classes, state assignments or explicit module
    behavior retain the existing reasoning path. Every original clause is kept.
    """
    if os.environ.get('TECH_CONNECTOR_SINGLE_CLASS_PLAN_EVIDENCE', '1') != '1':
        return [],unresolved
    from tech_connector.services.class_surface_evidence_service import has_explicit_class_callable
    from tech_connector.services.project_edit.planning.chunks import _chunk_manifest_declarations
    from tech_connector.services.file_scope_requirement_service import is_file_scope_requirement
    declarations=_chunk_manifest_declarations(manifest)
    text=' '.join(str(row.get('text') or '') for row in ledger)
    candidates=[]
    for item in manifest:
        path=Path(str(item.get('absolute_path') or item.get('path') or '')).absolute().resolve()
        try:
            source=path.read_text(encoding='utf-8'); tree=ast.parse(source)
        except (OSError,UnicodeError,SyntaxError):
            continue
        classes=[node for node in tree.body if isinstance(node,ast.ClassDef)]
        constant_names={
            target.id
            for node in tree.body
            if isinstance(node,(ast.Assign,ast.AnnAssign))
            for target in (node.targets if isinstance(node,ast.Assign) else [node.target])
            if isinstance(target,ast.Name) and re.fullmatch(r'[A-Z][A-Z0-9_]*',target.id)
        }
        allowed_top_level=(ast.ClassDef,ast.Import,ast.ImportFrom)
        if len(classes)!=1 or any(
                not isinstance(node,allowed_top_level)
                and not (isinstance(node,ast.Expr) and isinstance(node.value,ast.Constant) and isinstance(node.value.value,str))
                and not (isinstance(node,(ast.Assign,ast.AnnAssign)) and all(
                    isinstance(target,ast.Name) and target.id in constant_names
                    for target in (node.targets if isinstance(node,ast.Assign) else [node.target])
                ))
                for node in tree.body):
            continue
        name=classes[0].name
        owned=[d for d in declarations if Path(d['path']).absolute().resolve()==path and d['kind']!='module']
        owner_or_file_named=(
            bool(re.search(r'\b'+re.escape(name)+r'\b',text))
            or path.name.casefold() in text.casefold()
        )
        existing_methods={
            child.name
            for child in classes[0].body
            if isinstance(child,(ast.FunctionDef,ast.AsyncFunctionDef))
            and child.name != '__init__'
        }
        explicit_existing_method=any(
            re.search(r'(?<![.\w])'+re.escape(method)+r'(?!\w)',text)
            for method in existing_methods
        )
        if (len(owned)!=1 or owned[0]['kind']!='class' or owned[0]['owner']!=name
                or not owned[0].get('existing_declaration') or not owner_or_file_named
                or not (has_explicit_class_callable(source,name,text)
                        or explicit_existing_method)):
            continue
        module=next(d for d in declarations if d['kind']=='module' and Path(d['path']).absolute().resolve()==path)
        candidates.append((item,path,owned[0],module,constant_names))
    assignments=[];remaining=[]
    for row in unresolved:
        rid=str(row.get('id') or row.get('requirement_id') or '')
        possible=[entry for entry in candidates if rid in set(map(str,entry[0].get('requirement_ids') or []))]
        if row.get('path'):
            target=Path(str(row['path'])).absolute().resolve()
            possible=[entry for entry in possible if entry[1]==target]
        clause=str(row.get('text') or '')
        if len(possible)!=1 or re.search(r'\b(?:module[- ]level|top[- ]level|standalone|entry\s+point|__main__|on\s+import|module\s+constant)\b',clause,re.I):
            remaining.append(row);continue
        item,path,owner,module,constant_names=possible[0]
        normalized=re.sub(r'\s+and\s+(?:modify|edit|change|touch)\s+only\s+(?:this|that|the\s+same)\s+file\s*[.]?\s*$', '',clause,flags=re.I)
        plain_scope=is_file_scope_requirement(normalized.rstrip('.'))
        labels={str(item.get('path') or '').replace('\\','/'),str(path).replace('\\','/'),path.name}
        labels.update('/'.join(path.parts[index:]) for index in range(1,len(path.parts)))
        plain_scope=plain_scope or any(re.fullmatch(r'\s*(?:repair|fix|update|edit|refactor)\s+(?:only\s+)?[`\"\']?'
            +re.escape(label)+r'[`\"\']?\s*[.]?\s*',normalized.replace('\\','/'),re.I) for label in labels if label)
        role=str(row.get('semantic_role') or 'behavior')
        explicit_constant=next((name for name in sorted(constant_names)
                                if re.search(r'(?<![A-Z0-9_])'+re.escape(name)+r'(?![A-Z0-9_])',clause)),None)
        declaration=module if plain_scope or explicit_constant else owner
        if plain_scope: role='structure'
        elif explicit_constant: role='constant'
        elif re.search(r'without\s+changing\s+(?:its|the)\s+public\s+class\s+name',clause,re.I): role='export'
        elif role not in {'behavior','quality','export'}:
            remaining.append(row);continue
        assignments.append({'requirement_id':rid,'semantic_role':role,
                            'declaration_ids':[declaration['declaration_id']],'depends_on':[],
                            'reason':'Single existing named class with explicit APIs and no other executable module owner.'})
    return assignments,remaining
