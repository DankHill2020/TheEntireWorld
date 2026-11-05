"""Refresh discovered symbols from current source without importing external code."""
from pathlib import Path
from tech_connector.services.tool_discovery_service import extract_symbols_from_file

def grounded_external_symbols(repo_dir, symbols):
    root=Path(repo_dir).resolve();verified=[];rejected=[];cache={}
    for supplied in symbols:
        name=str(supplied.get('name') or '');raw=Path(str(supplied.get('file_path') or ''))
        path=(raw if raw.is_absolute() else root/raw).resolve()
        if not path.is_relative_to(root) or not path.is_file() or path.suffix not in {'.py','.pyi'}:
            rejected.append({'name':name,'reason':'source_file_missing_or_out_of_scope'});continue
        if path not in cache:cache[path]=extract_symbols_from_file(path)
        matches=[row for row in cache[path] if row.get('name')==name and row.get('kind')==supplied.get('kind') and Path(str(row.get('file_path') or path)).resolve().is_relative_to(root)]
        qualifier=supplied.get('qualified_name') or supplied.get('qualname')
        if qualifier:matches=[row for row in matches if (row.get('qualified_name') or row.get('qualname') or row.get('name'))==qualifier]
        if len(matches)!=1:
            rejected.append({'name':name,'reason':'declaration_missing_or_ambiguous'});continue
        verified.append({**supplied,**matches[0],'source_verified':True})
    return verified,rejected
