"""Resolve exact requested project helpers from verified public syntax trees."""
import ast,re
from pathlib import Path

def verified_project_delegate_apis(trees,owner,clauses):
    """Return only uniquely named helpers; no implementation bodies are exposed."""
    from tech_connector.services.verified_delegation_guidance_service import required_delegate_names
    names={}
    for path,tree in trees.items():
        effective={node.name:node for node in tree.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))}
        for name,node in effective.items():names.setdefault(name,[]).append({'name':name,'path':str(Path(path).resolve()),'signature':name+'('+ast.unparse(node.args)+')'})
    unique={name:rows[0] for name,rows in names.items() if len(rows)==1}
    mandatory=[text for text in clauses if not re.search(r'\b(?:may|can|could)\s+(?:(?:also|optionally)\s+)?(?:use|call|reuse)\b|\b(?:optional|optionally|allowed)\b',text,re.I)]
    required=required_delegate_names(mandatory,'\n'.join(name+'()' for name in unique),owner)
    return [unique[name] for name in required if name in unique]
