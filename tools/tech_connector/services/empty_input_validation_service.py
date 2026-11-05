"""Carry explicit empty-input validation independently of draft annotations."""
import re

def empty_input_validation_contract(clauses,parameters,request):
    """Return named scalar/container obligations and original rejection clauses."""
    if not re.search(r'\b(?:empty|no\s+(?:items|entries|rows))\b',clauses,re.I):return {'scalars':[],'containers':[],'rejection_clauses':[]}
    scalars=[name for name in parameters if re.search(r'\b(?:validat\w*|check)\s+`?'+re.escape(name)+r'`?\b',clauses,re.I)]
    containers=[name for name in parameters if re.search(r'\b'+re.escape(name)+r'\s+(?:(?:is|are)\s+)?empty\b|\bempty\s+'+re.escape(name)+r'\b',clauses,re.I)]
    rejection=[]
    if scalars:
        for sentence in re.split(r'(?<=[.!?;])\s+',request):
            if any(re.search(r'\b'+re.escape(name)+r'\b',sentence) for name in scalars) and re.search(r'\b(?:reject\w*|rais\w*|throw\w*)\b',sentence,re.I) and re.search(r'\b[A-Za-z_]\w*(?:Error|Exception)\b',sentence):rejection.append(sentence)
    return {'scalars':scalars,'containers':containers,'rejection_clauses':list(dict.fromkeys(rejection))}
