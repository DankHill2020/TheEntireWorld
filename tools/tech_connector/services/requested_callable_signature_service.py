"""Extract only explicit requested public declarations, never function behavior."""
from __future__ import annotations
import ast
import re


def explicit_requested_signature(owner: str, requirements: list[str]) -> str | None:
    """Return one unambiguous literal declaration authorized by owner clauses."""
    if not re.fullmatch(r'[A-Za-z_]\w*',owner):return None
    found={}
    for clause in requirements:
        pattern=r'(?<![\w.])'+re.escape(owner)+r'\(([^()\n]{0,500})\)'
        for match in re.finditer(pattern,clause):
            prefix=clause[:match.start()];suffix=clause[match.end():]
            directed_match=re.search(r'\b(?:change|update|replace)\b[^.;]*\bto\s*$',prefix,re.I)
            implement_match=re.search(r'\b(?:implement|define|provide|create)\s+(?:the\s+)?(?:public\s+)?(?:function\s+)?$',prefix,re.I)
            directive=directed_match or implement_match
            negative=bool(directive and re.search(r"(?:\bdo not|\bnever|don't)\s*$",prefix[:directive.start()],re.I))
            directed=bool(directive) and not negative
            declared=bool(re.match(r'\s*(?::|(?:should|must|shall|takes?|accepts?)\b)',suffix,re.I))
            # This extractor only claims a literal parameter declaration. Leave
            # explicit return annotations to the complete contract parser.
            if re.match(r'\s*->',suffix):continue
            if negative or not (directed or declared):continue
            try:node=ast.parse('def '+match.group(0)+':\n    pass').body[0]
            except SyntaxError:continue
            defaults=[*node.args.defaults,*[v for v in node.args.kw_defaults if v is not None]]
            try:
                for default in defaults:ast.literal_eval(default)
            except (ValueError,TypeError):continue
            found[ast.dump(node.args,include_attributes=False)]='def '+match.group(0)+':'
    return next(iter(found.values())) if len(found)==1 else None
