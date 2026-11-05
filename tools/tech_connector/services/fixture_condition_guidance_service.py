"""Input-state reminders derived from explicit rejection wording and parameter names."""
from __future__ import annotations
import re

def rejection_fixture_conditions(clause: str, parameters: list[str]) -> tuple[list[str],int]:
    """Describe separate invalid inputs without choosing outputs or generating code.

    :param clause: Exact original rejection clause, already bound to an exception.
    :param parameters: Verified public parameter names.
    :return: Input-only reminders and the minimum distinct scenarios explicitly named.
    """
    hints=[];minimum=1
    blank=re.search(r'\bblank\s+(.+?)(?=\s+(?:with|raises?|throws?)\b|[.;]|$)',clause,re.I)
    if blank:
        targets=[name for name in parameters if re.search(r'\b'+re.escape(name)+r'\b',blank.group(1))]
        if targets:
            hints.append('For EACH named blank parameter '+', '.join(targets)+', supply a SEPARATE rejection probe with a raw empty or whitespace-only string for only that parameter. Keep every other input valid. None, a different blank argument, and a Path constructed from an empty string do not prove this raw blank-string condition.')
            minimum=max(minimum,len(targets))
    if re.search(r'\bunknown\b',clause,re.I) and re.search(r'\bdisabled\b',clause,re.I) and re.search(r'\bor\b',clause,re.I):
        hints.append('Use TWO separate rejection probes for the two stated conditions. A disabled selected item must be present in the source but excluded by its stated enabled/disabled state; an unknown selected item must be absent. Keep the selection as an iterable containing one complete name, not a bare string iterated into characters. Keep other inputs valid. These are input states, not expected return values.')
        minimum=max(minimum,2)
    if not hints:
        rejection=re.search(r'\breject\s+(.+?)\s+with\s+[A-Za-z_]\w*(?:Error|Exception)\b',clause,re.I)
        if rejection:
            conditions=re.split(r'\s+or\s+',rejection.group(1),flags=re.I)
            if 1<len(conditions)<=6:
                hints.append('Supply a SEPARATE rejection probe for EACH independent condition: '+ '; '.join(conditions)+'. Trigger only that condition while keeping all other arguments valid; one input invalid in several ways does not prove each branch.')
                minimum=max(minimum,len(conditions))
            if re.search(r'\bnon[- ]?positive\b',rejection.group(1),re.I):
                hints.append('For the nonpositive rejection, include a zero-boundary probe and a separate negative-value probe. Keep other inputs valid, including other disjunctive conditions.')
                targets=[parameter for parameter in parameters if re.search(r'\bnon[- ]?positive\s+`?'+re.escape(parameter)+r'`?\b',rejection.group(1),re.I)]
                if targets:hints.append('The nonpositive condition applies ONLY to named parameter(s) '+', '.join(targets)+'. Put zero and negative values in those parameters, keeping every other argument from known_valid_arguments valid. A negative value in a different parameter is not this rejection.')
                starts=[parameter for parameter in parameters if re.fullmatch(r'(?:start|begin)(?:_(?:frame|time|index))?',parameter,re.I)]
                ends=[parameter for parameter in parameters if re.fullmatch(r'(?:end|stop)(?:_(?:frame|time|index))?',parameter,re.I)]
                if re.search(r'\breversed\s+(?:ranges?|bounds?)\b',rejection.group(1),re.I) and len(starts)==len(ends)==1:
                    hints.append('For the reversed-range condition, make '+ends[0]+' less than '+starts[0]+' while keeping any stride/step valid and positive. Merely making '+starts[0]+' negative does not reverse a range.')
                minimum=max(minimum,len(conditions)+1)
    return hints,minimum
