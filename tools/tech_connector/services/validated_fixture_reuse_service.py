"""Reuse model-authored admitted inputs only for declaration-only acceptance proofs."""
import ast,re

def declaration_argument_choices(clauses, parameters, examples):
    if len(clauses)!=1 or not examples:return []
    text=str(clauses[0])
    text=re.sub(r'^\s*In\s+.+?\.py\s+','',text,flags=re.I)
    match=re.fullmatch(r'(?:implement|define)\s+[A-Za-z_]\w*\([^)]*\)\s*:\s*(.+)',text,re.I)
    if not match:return []
    domain=match.group(1)
    if re.search(r'\b(?:return|yield|reject|raise|preserve|mutate|copy|empty|signed|negative|exclude|excluding|including|allow|allowed|before|after|validate|once|ordered|iterable|sequence|generator|must)\b',domain,re.I):return []
    if not re.search(r'\b(?:integer|integers|int|string|str|dict|dictionary|mapping|float|counts)\b',domain,re.I):return []
    subjects=r'inputs?|'+ '|'.join(re.escape(name) for name in parameters)
    if not re.match(r'(?:'+subjects+r')\s+(?:is|are|maps?)\b',domain,re.I):return []
    result=[]
    for example in examples:
        if not isinstance(example,dict) or set(example)!=set(parameters) or not all(isinstance(value,str) for value in example.values()):continue
        try:
            for value in example.values():ast.literal_eval(ast.parse(value,mode='eval').body)
        except (SyntaxError,ValueError,TypeError):continue
        if example not in result:result.append(dict(example))
    return result[:3]
