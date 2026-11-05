"""Compose explicit default and validation clauses without generating solutions."""
import re

def input_contract_composition_guidance(clauses):
    text = ' '.join(str(c.get('text', '')) if isinstance(c, dict) else str(c) for c in clauses)
    if not re.search(r'\b(?:missing|absent|default)\b', text, re.I) or not re.search(r'\b(?:reject|raises?|throws?|insufficient|nonpositive)\b', text, re.I):
        return ''
    return ('Read default/missing-value clauses together with every rejection clause. '
            'Unless the original request explicitly exempts the missing/default case, its substituted value is subject to the same validation as a present value. '
            'A default-value clause alone does not authorize a success outcome when another original condition requires rejection. '
            'Do not invent additional restrictions, exception precedence, fixture values or expected outputs. ')
