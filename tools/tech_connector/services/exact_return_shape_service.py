"""Reject obvious reference return shapes contradicting explicit literal contracts."""
import ast,re

def exact_mapping_return_errors(function,clauses):
    if any(re.search(r'\breturn\w*\s+(?:an?\s+)?(?:tuple|list|set|None)\b',clause,re.I) for clause in clauses):return []
    shapes=[]
    for clause in clauses:
        if re.search(r'\b(?:if|when|unless|otherwise|else|either)\b',clause,re.I):continue
        match=re.search(r'\breturn\w*\s+exactly\s*(\{.*\})',clause,re.I|re.S)
        if not match:continue
        try:expression=ast.parse(match.group(1),mode='eval').body
        except SyntaxError:continue
        if isinstance(expression,ast.Dict) and all(isinstance(key,ast.Constant) and isinstance(key.value,str) for key in expression.keys):shapes.append(frozenset(key.value for key in expression.keys))
    if len(set(shapes))!=1:return []
    keys=shapes[0];assignments={}
    for node in function.body:
        if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):assignments.setdefault(node.targets[0].id,[]).append(node.value)
    errors=[]
    for node in function.body:
        if not isinstance(node,ast.Return):continue
        value=node.value
        if isinstance(value,ast.Name) and len(assignments.get(value.id,[]))==1:value=assignments[value.id][0]
        if isinstance(value,(ast.Tuple,ast.List,ast.ListComp,ast.Set,ast.SetComp)):
            errors.append('Reference violates exact mapping return shape: the original clause requires a dictionary with keys '+', '.join(sorted(keys))+', not a tuple/list/set. Preserve each requested value expression; do not invent outputs.')
        elif isinstance(value,ast.Dict) and all(isinstance(key,ast.Constant) and isinstance(key.value,str) for key in value.keys) and frozenset(key.value for key in value.keys)!=keys:
            errors.append('Reference violates exact mapping return keys: preserve exactly the original literal keys '+', '.join(sorted(keys))+'. Values must still follow the complete original contract.')
    return list(dict.fromkeys(errors))
