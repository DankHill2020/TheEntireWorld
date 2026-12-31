"""Keep imported references out of local declaration ownership planning."""
from __future__ import annotations
import ast,re
from pathlib import Path


def verified_local_manifest_symbols(manifest: list[dict], prompt: str) -> tuple[list[dict],list[str]]:
    """Filter imported-only names unless an actual or explicit local definition exists."""
    result=[];notes=[]
    for item in manifest:
        entry=dict(item)
        if item.get('is_test'):
            result.append(entry);continue
        path=Path(str(item.get('absolute_path') or item.get('path') or ''))
        try:tree=ast.parse(path.read_text(encoding='utf-8'))
        except (OSError,UnicodeError,SyntaxError):result.append(entry);continue
        declared={node.name for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
        imported={alias.asname or alias.name for node in tree.body if isinstance(node,ast.ImportFrom) for alias in node.names}
        imported.update(alias.asname or alias.name.split('.')[0] for node in tree.body if isinstance(node,ast.Import) for alias in node.names)
        from .explicit_edit_scope_service import protected_declarations
        protected = protected_declarations(prompt, declared)
        kept=[]
        for symbol in item.get('public_symbols') or []:
            name=str(symbol.get('qualified_name') or symbol.get('name') or symbol.get('owner') or '') if isinstance(symbol,dict) else str(symbol).split('(',1)[0].strip()
            if name in protected:
                notes.append(f"Kept {name} read-only in {path.name}.")
                continue
            if name not in imported or name in declared:
                kept.append(symbol);continue
            file=re.escape(path.name);owner=re.escape(name)
            scope=r'(?:[A-Za-z0-9_./\\-]+[/\\])?'+file
            define=r'(?:define|implement|create|add|replace)\s+(?:a\s+|the\s+)?(?:local\s+)?(?:function\s+)?`?'+owner+r'`?'
            explicit=bool(re.search(r'\b(?:in|inside)\s+`?'+scope+r'`?\s*[:,]?\s*(?:please\s+)?'+define+r'\b',prompt,re.I)
                or re.search(r'\b'+define+r'\s*(?:\([^)]*\))?\s+(?:locally\s+)?(?:in|inside)\s+`?'+scope+r'`?',prompt,re.I)
                or re.search(r'\breplace\s+(?:the\s+)?imported\s+`?'+owner+r'`?[^.;]*\blocal\b',prompt,re.I))
            if explicit:kept.append(symbol)
            else:notes.append('Excluded imported reference '+name+' from local declaration ownership in '+path.name+'.')
        if not protected and not kept and not item.get('public_symbols'):
            kept=[{'name':node.name,'kind':'class' if isinstance(node,ast.ClassDef) else 'function','existing_declaration':True,'inferred_from_request':False}
                  for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))]
            if kept:notes.append('Resolved '+str(len(kept))+' existing declarations from '+path.name+' for ownership planning.')
        entry['public_symbols']=kept;result.append(entry)
    return result,notes
