"""Shared source evidence for intent, task decomposition and implementation review.

Never treat an inferred name as permission to read a file or run a command.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from functools import lru_cache


_LITERAL_SPAN = re.compile(r'''```[\s\S]*?```|`[^`\n]*`|"(?:\\.|[^"\\\n])*"|(?<!\w)'(?:\\.|[^'\\\n])*'(?!\w)|\b(?:e\.g|i\.e)\.''', re.I)


def mask_literals(text):
    """Keep source offsets stable while excluding quoted data from command parsing."""
    return _LITERAL_SPAN.sub(lambda m: "x" * len(m[0]), text)


def split_instructions(text, boundary):
    """Locate boundaries outside quoted strings and code, preserving original spans."""
    start = 0
    for match in re.finditer(boundary, mask_literals(text), re.I):
        if part := text[start:match.start()].strip():
            yield part
        start = match.end()
    if part := text[start:].strip():
        yield part


def request_units(request):
    """Split at source boundaries, preserving decimals, list labels and quoted literals."""
    from .planning_budget import project_once
    text = str(request or "")
    yield from project_once("source_units", text, lambda: list(_source_units(text)))


def _source_units(text):
    # Mask punctuation only while locating offsets. Restore the original words.
    protected = mask_literals(text)
    start = 0
    for match in re.finditer(r"(?<=[.!?;])\s+|\n(?=\s*(?:[-*•]|\d+[.)])\s+)|\n[ \t]*\n+", protected):
        if re.fullmatch(r"\s*\d+[.]", protected[start:match.start()]):
            continue
        if piece := text[start:match.start()].strip():
            yield piece
        start = match.end()
    if piece := text[start:].strip():
        yield piece


def _independent_constraint(phrase):
    """A repeated explicit directive has its own scope. Bare coordinated objects do not."""
    return bool(re.match(
        r"^(?:preserve|keep|leave|avoid|never|do not|don['’]t|must not)\s+\S+",
        phrase, re.I))


def request_clauses(request):
    """Stable source obligations shared across reviews, independent of draft or model."""
    from .planning_budget import project_once
    text = str(request or "")
    return project_once("source_obligations", text, lambda: _source_clauses(text))


def _source_clauses(request):
    from tech_connector.services.prompt.prompt_task_splitter_service import compose_request
    parts = []
    for unit in request_units(request):
        source = " ".join(unit.split())
        # Leading prerequisites must travel with the action they govern.
        if re.match(r"^(?:after|before|if|unless|when|until|once)\b", source, re.I):
            parts.append(source)
            continue
        starts, cursor, previous_role = [0], 0, ""
        literals = [m.span() for m in _LITERAL_SPAN.finditer(source)]
        for clause in compose_request(source).clauses:
            phrase = " ".join(clause.source_text.split())
            start = source.find(phrase, cursor) if phrase else -1
            if start < 0:
                continue
            previous = cursor
            cursor = start + len(phrase)
            # A verb-like noun is not a new command. Preserve leading scope,
            # coordinated prohibitions and alternatives as a single obligation.
            join = source[previous:start].strip(" ,").casefold()
            prior = source[starts[-1]:start].strip()
            scoped = previous_role == "CONTEXT" and join not in {"then", "and then", "next"} and (
                clause.role in {"GOAL", "DEPENDENT_GOAL"} or re.match(r"^(?:on|in|for|using|within|with)\b", prior, re.I))
            linked = (join in {"or", "nor"} or re.search(r"\b(?:or|nor)$", prior, re.I)
                      or (join == "and" and previous_role == "CONSTRAINT"
                          and not (clause.role == "CONSTRAINT" and _independent_constraint(phrase))))
            boundary = "," in source[previous:start] or join in {"and", "then", "and then", "next", "also"}
            if (previous and boundary and not scoped and not linked
                    and not any(a < start < b for a, b in literals) and
                    clause.role in {'GOAL', 'DEPENDENT_GOAL', 'VALIDATION', 'CONSTRAINT', 'OUTPUT_REQUEST'}):
                starts.append(start)
            previous_role = clause.role
        parts.extend(source[start:end].strip() for start, end in zip(starts, [*starts[1:], len(source)]))
    return {f'c{index+1}':text for index,text in enumerate(parts) if text}


def transformation_steps(request):
    """Ordered substeps within sentences. Keep lists of operands, exceptions and quoted data intact."""
    verbs = (r"add|apply|assign|append|prepend|convert|trim|strip|split|join|replace|remove|"
             r"extract|filter|normalize|sort|scale|rotate|translate|export|import|set|compute|"
             r"create|build|rename|save|copy|merge|validate|verify|update|delete|return|emit")
    for unit in request_units(request):
        if re.search(r"\b(?:if|unless|without|never|except|don't|do not)\b", mask_literals(unit),re.I):
            yield unit
        else:
            yield from split_instructions(unit,rf"(?:,\s*(?:and\s+)?|\s+and\s+|\s+)(?:then\s+)(?=(?:{verbs})\b)|(?:,\s*(?:and\s+)?|\s+and\s+)(?=(?:{verbs})\b)")


def review_priorities(clauses):
    """Prefer untested conditional effects over a general introductory objective."""
    tiers = ({}, {}, {})
    for key, text in clauses.items():
        if re.search(r"\b(?:when|whenever|if|unless|otherwise|on failure|except|"
                     r"out of bounds|inverted|invalid|empty|null|undefined|missing)\b", text, re.I):
            index = 0
        elif re.match(r"^(?:fix|update|rework|implement|revise|improve)\s", text, re.I):
            index = 2
        else:
            index = 1
        tiers[index][key] = text
    return {k:v for tier in tiers for k,v in tier.items()}


def snapshot_requirements(request):
    """Preserve simultaneous update semantics independently of any tool or host."""
    sources = []
    for unit in request_units(request):
        text = mask_literals(unit)
        if not re.search(r"\b(?:simultaneous(?:ly)?|all at once|at once|same snapshot|"
                         r"original (?:inputs?|values?|state) only)\b", text, re.I):
            continue
        if (re.search(r"\b(?:not|never|avoid|don't|except|unless|if|instead of)\b", text, re.I)
                or not re.search(r"\b(?:appl\w*|updat\w*|renam\w*|chang\w*|remap\w*|"
                                 r"swap\w*|replac\w*|transform\w*|assign\w*)\b", text, re.I)):
            continue
        sources.append(unit)
    if not sources:
        return {}
    return {"source":sources, "read":"one unchanged snapshot for the indicated group",
            "derive":"compute each new value once from original identifiers and references",
            "commit":"validate complete proposed state before publishing; do not cascade writes"}


def tie_precedence(request):
    """A residual stable order cannot cancel a preceding explicit tie breaker."""
    explicit = []
    for unit in request_units(request):
        for phrase in re.split(r"[,;]",mask_literals(unit)):
            if re.search(r"\b(?:not|never|unless|avoid|ignore|except)\b",phrase,re.I):
                continue
            if re.search(r"\b(?:when|for|at|on|within|with)\s+(?:equal|tied|ties)\b",phrase,re.I):
                directions = re.findall(r"\b(first|last)\b",phrase,re.I)
                if len(directions)==1:
                    explicit.append((phrase.strip(),directions[0].lower()))
    return explicit[0] if len(explicit)==1 else None


def priority_clauses(request):
    """Retain complete source requirements for ties and ordered selection."""
    return [unit for unit in request_units(request)
            if re.search(r"\b(?:tie[- ]?break\w*|ties?|tied|lexicograph\w*|"
                         r"break\s+equal|in\s+order\s+of\s+priority|secondary\s+(?:key|order))\b",
                         mask_literals(unit), re.I)]


def named_definitions(request):
    """Retain direct parameter/subject definitions, never infer roles from names alone."""
    definitions = {}
    for unit in request_units(request):
        match = re.match(r"^(?:the\s+)?([a-z_]\w*)\s+(?:is|are|denotes?|means?|represents?)\s+"
                         r"(?!(?:not|never|sometimes|only|always)\b)(.+)",mask_literals(unit),re.I)
        if match and not re.search(r"\b(?:unless|if|when|except)\b", match[2],re.I):
            definitions.setdefault(match[1].casefold(),[]).append(unit)
    return definitions


def contrast_evidence(request):
    """Keep opposites attached to their operands, including across coordinated lists."""
    pairs = (("include", "exclude"), ("enable", "disable"), ("keep", "remove"),
             ("allow", "deny"), ("add", "subtract"), ("lock", "unlock"),
             ("show", "hide"), ("accept", "reject"), ("increase", "decrease"))
    findings = []
    for source in request_units(request):
        masked = mask_literals(source)
        if re.search(r"\b(?:not|never|without|except|unless|avoid|if|or|instead)\b", masked, re.I):
            continue
        for pair in pairs:
            matches = list(re.finditer(r"(?:^|,\s*|\b(?:and|but|then)\s+)("
                                       + "|".join(pair) + r")\s+", masked, re.I))
            if len(matches) != 2 or {m[1].lower() for m in matches} != set(pair):
                continue
            a,b = matches
            left = source[a.end():b.start()].strip(" ,")
            right = source[b.end():].strip(" .!?;")
            if left and right:
                findings.append({a[1].lower():left, b[1].lower():right})
    return findings


def bind_contrasts(evidence, choices, aliases):
    """Narrow choices only for a bijective pair of explicit, unambiguous operands."""
    candidates = {}
    for pair in evidence:
        found = {}
        for action, operand in pair.items():
            words = set(re.findall(r"\w+", mask_literals(operand).casefold()))
            matches = [name for name, names in aliases.items()
                       if action in choices.get(name, ()) and words.intersection(names)]
            if len(matches) == 1:
                found[matches[0]] = action
        if len(found)==len(pair)==2:
            for key, value in found.items():
                candidates.setdefault(key,set()).add(value)
    if any(len(group)!=1 for group in candidates.values()):
        return choices
    return {k: list(candidates[k]) if k in candidates else v for k,v in choices.items()}


def map_keys(request, name, fields):
    """Identify the input side of a declared map from named record fields."""
    keys = set()
    for unit in request_units(request):
        for match in re.finditer(
                rf"\b{re.escape(name)}\s+(?:maps?|links?|associates?)\s+"
                r"(\w+(?:\s+\w+){0,3}?)\s+(?:to|with)\b", mask_literals(unit), re.I):
            words = match[1].lower().split()
            matches = [v for v in fields if v.casefold() in words or v.casefold()+"s" in words]
            if len(matches) != 1:
                return None
            keys.add(matches[0])
    return keys.pop() if len(keys) == 1 else None


def atomic_branch(request):
    """A whole-state rollback on any failure precludes independent partial commits."""
    guard = mask_literals(branch_dependencies(request).get("decide_before_update", ""))
    if (re.match(r"^(?:if|when)\s+(?:any(?:thing|one)?|even one)\b", guard, re.I)
            and re.search(r"\b(?:return|keep|preserve|restore|leave)\s+(?:the\s+)?"
                          r"(?:original|unchanged|entire|all)\b", guard, re.I)
            and not re.search(r"\b(?:except|only|unless|instead|not)\b", guard, re.I)):
        return guard
    return ""


def positional_domains(request, names):
    """Separate references to source positions from business keys and values."""
    text = mask_literals(request)
    return [name for name in names if re.search(
        rf"\b{re.escape(name)}\s+(?:holds?|contains?|includes?|is|are|lists?|stores?)\s+"
        r"(?:(?:a|the|set|list|array|of|zero[- ]based|original|source|\w+)\s+){0,4}"
        r"(?:indices|indexes|positions)\b", text, re.I)]


def branch_dependencies(request):
    """Resolve condition-first returns and the alternative work that depends on them."""
    units = list(request_units(request))
    for i, unit in enumerate(units[:-1]):
        if (re.match(r"^(?:if|when)\b[^.;]+\b(?:return|abort|reject|report|raise|restore|preserve|keep|leave)\b",
                     mask_literals(unit), re.I)
                and re.match(r"^(?:otherwise|else)\b", mask_literals(units[i+1]), re.I)):
            return {"decide_before_update": unit, "only_if_not_taken": units[i+1]}
    return {}


def mapped_value(request, columns):
    """An explicit mapping target constrains projection, independent of how keys are selected."""
    hits = set()
    for unit in request_units(request):
        clause = mask_literals(unit).strip().rstrip(".!?")
        if re.search(r"\b(?:not|never|except|unless|if|or|instead|plus|sum|mean|count)\b", clause, re.I):
            continue
        target = re.search(r"\b(?:map(?:ped|ping)?\b[^.;]*?\bto|values? (?:is|are|should be))\s+"
                           r"([a-zA-Z_]\w*(?:\s+[a-zA-Z_]\w*)*)$", clause, re.I)
        if not target:
            continue
        words = target[1].lower().split()
        matches = [c for c in columns if c.casefold() in words]
        if len(matches) != 1 or matches[0].casefold() != words[-1]:
            return None
        hits.add(matches[0])
    return hits.pop() if len(hits) == 1 else None


def scalar_sequence(request, parameter):
    """Bind explicit element kinds only to the named input (including singular modifiers)."""
    stem = re.escape(parameter.removesuffix("s")).replace("_","[ _]")
    names = {"integer":"integer","int":"integer","float":"number","number":"number",
             "string":"string","text":"string","boolean":"boolean"}
    hits = set()
    for unit in request_units(request):
        match = re.search(rf"\b{stem}s?(?:\s+\w+s)?\s+(?:are|is|contains?|consists? of)\s+"
                          r"(?:a list of |an? )?(\w+)\b",mask_literals(unit),re.I)
        if match and (kind:=names.get(match[1].lower().removesuffix("s"))):
            hits.add(kind)
    return next(iter(hits)) if len(hits)==1 else None


def syntax_examples(request):
    """Keep punctuation surrounding schematic identifiers, even when prose is split."""
    tokens = []
    for m in re.finditer(r"(?<![\w])([^\s\w.,;:]{1,5})([A-Za-z_]\w*)([^\s\w.,;:]{1,5})",request):
        opening, body, closing = m.groups()
        if (opening[-1],closing[0]) in {("{","}"),("[","]"),("(",")"),("<",">")}:
            tokens.append(dict(example=m[0],opening=opening,variable=body,closing=closing))
    return tokens


def named_comparison(request, candidates):
    """Find a single RHS explicitly linked to a comparison, ignoring quoted and negated examples."""
    relations = {"greater than":">", "above":">", "more than":">", "at least":">=",
                 "less than":"<", "below":"<", "under":"<", "at most":"<=", "exceeds":">"}
    found = set()
    for unit in request_units(request):
        for clause in re.split(r"[,;]",mask_literals(unit)):
            if re.search(r"\b(?:not|never|except|unless|instead|ignore)\b",clause,re.I):
                continue
            for key in candidates:
                for phrase, op in relations.items():
                    if re.search(rf"\b{phrase}\s+(?:the\s+)?{re.escape(key)}\b",clause,re.I):
                        found.add((key,op))
    return found.pop() if len(found)==1 else None


def intervening_count(request):
    """Only an explicit number of permitted gaps or intervening items binds a distance."""
    numbers = dict(single=1,one=1,two=2,three=3,four=4,five=5,six=6,seven=7,eight=8,nine=9)
    found = set()
    for unit in request_units(request):
        text = mask_literals(unit)
        if re.search(r"\b(?:never|not|except|unless|instead|avoid)\b",text,re.I):
            continue
        for m in re.finditer(r"\b(?:bridge|allow|tolerate|skip over)\s+(?:a |an |up to )?"
                             r"(?:gap of (?:up to )?)?(\w+)\s+(?:\w+[\s-]+){0,4}(?:gap[s]?|between)\b",text,re.I):
            word = m[1].lower()
            if word in numbers or word.isdecimal():
                found.add(numbers[word] if word in numbers else int(word))
    return found.pop() if len(found)==1 else None


def lower_bound_test(request, operand):
    """Preserve equality in a named minimum, including units between value and comparison."""
    term = re.escape(operand)
    operators = set()
    for unit in request_units(request):
        clause = mask_literals(unit)
        if re.search(r"\b(?:not|never|except|unless|instead|ignore)\b", clause, re.I):
            continue
        if re.search(rf"\b{term}\b\s+(?:\w+\s+)?or (?:more|greater|above|longer|higher)\b"
                     rf"|\b(?:at least|no less than)\s+{term}\b", clause, re.I):
            operators.add("greater than or equal")
        if re.search(rf"\b(?:more than|greater than|exceeds?|longer than|strictly above)\s+{term}\b", clause, re.I):
            operators.add("greater than")
    return operators.pop() if len(operators) == 1 else None


def temporal_evidence(request):
    """Separate equality, duration and horizon statements without discarding qualifiers."""
    patterns = {
        "equality":r"\b(?:exactly|simultaneous(?:ly)?|coincid\w*|at the same (?:time|instant)|tied)\b",
        "horizon":r"\b(?:after|before|beyond|through|past|until|at)\s+(?:the\s+)?(?:last|final|end)\b",
        "elapsed":r"\b(?:after|for|every|within)\s+\w+\s+(?:\w+\s+)?(?:ticks?|seconds?|minutes?|frames?|hours?|days?)\b"}
    result = {}
    for unit in request_units(request):
        masked = mask_literals(unit)
        for name, pattern in patterns.items():
            if re.search(pattern,masked,re.I):
                result.setdefault(name, []).append(unit)
    return result


def temporal_roles(request, names):
    """Capture explicit instant and time-interval references without using variable names as hints."""
    roles = {}
    clauses = [mask_literals(s) for s in request_units(request)]
    for kind, pattern in (
        ("instant", r"\b(?:as of|snapshot at|at time|up to time|through time)\s+{}"
                    r"|\b(?:return|show|output|display|report|list)\b[^.;]*?\bat\s+{}"),
        ("duration", r"\b(?:gap|interval|duration|lifetime|period|inactivity|delay|age)\s+(?:of\s+)?{}"
                     r"|\b(?:for|after|lasts?)\s+{}\s+(?:ticks|milliseconds|seconds|minutes|frames|hours|days)\b")):
        matches = set()
        for name in names:
            term = re.escape(name) + r"\b"
            for clause in clauses:
                match = re.search(pattern.format(term,term), clause, re.I)
                if match and not re.search(r"\b(?:not|never|except|unless|if|ignore|avoid)\b", clause[:match.end()], re.I):
                    matches.add(name)
        if len(matches) == 1:
            roles[kind] = matches.pop()
    return roles if len(set(roles.values())) == len(roles) else {}


def traversal_evidence(request):
    """Keep execution order attached to its subject and separate from presentation."""
    result = []
    for unit in request_units(request):
        clause = mask_literals(unit).lower()
        action = re.search(r"\b(?:play|sort|replay|process|traverse|consume|iterate|apply|order)\b", clause)
        if not action or re.search(r"\b(?:return|emit|display|report|output|preserve)\b", clause[:action.start()]):
            continue
        if re.search(r"\b(?:not|unless|instead|except|if|or|reverse|descending|newest|never|avoid|ignore)\b", clause):
            return []
        tie = re.search(r"\b(?:break(?:ing)? ties|ties|tie[- ]?break\w*|then by)\b", clause)
        if tie:
            stable = re.search(r"\b(?:original|arrival|input|source) (?:order|index|position)\b", clause)
            if not stable or re.search(r"\b(?:higher|larger|greater|last|highest|later)\b", clause):
                return []
            clause = clause[:min(tie.start(), stable.start())]
        key = re.search(r"\b(?:by (?:time|timestamp|date)|chronologically|in chronological order|"
                        r"in (?:original|arrival|input|source) order)\b", clause[action.end():])
        if not key:
            continue
        subject = clause[action.end():action.end()+key.start()].strip()
        source_order = key[0].startswith("in ") and "chronological" not in key[0]
        result.append(dict(source=unit, subject=subject, primary="source" if source_order else "chronological",
                           explicit_stable_tie=bool(tie)))
    return result


def traversal_order(request, *, subject=None, streams=()):
    results = set()
    for row in traversal_evidence(request):
        if subject:
            names = set(re.findall(r"\w+", row["subject"]))
            if {s for s in streams if s.lower() in names} != {subject}:
                continue
        results.add(row["primary"])
    return results.pop() if len(results) == 1 else None


def ranking_clauses(request):
    """Keep explicit ordering requirements and subordinate tie groups in source order."""
    start = r"\b(?:(?:order|sort|rank)(?:ed|ing)?\s+(?:them\s+)?by|prefer(?:ring)?|break ties (?:by|using))\b"
    pieces = []
    for unit in request_units(request):
        masked = mask_literals(unit)
        marker = re.search(start, masked, re.I)
        if not marker:
            continue
        if re.search(r"\b(?:not|never|ignore|avoid|unless)\b",masked[:marker.start()],re.I):
            return []
        for part in split_instructions(unit[marker.end():], r"\s*,\s*(?:then\s+)?|\s+then\s+"):
            if part.strip(" .;"):
                pieces.append(part.strip(" .;"))
    return pieces


def ranked_fields(request, fields):
    """Expand a shared qualifier to its named operands without inventing additional keys."""
    names = {field.casefold():field for field in fields}
    if len(names)!=len(fields):
        return []
    result = []
    for phrase in ranking_clauses(request):
        words = re.findall(r"\b\w+\b", mask_literals(phrase).casefold())
        operands = [names[w] for w in words if w in names]
        if not operands:
            if words and words[0] in {"other","others","otherwise","remaining","rest","everything"}:
                continue
            return []
        result.extend((field,phrase) for field in operands)
    return result


def ranking_modifier(phrase):
    """Only resolve a single unopposed explicit ordering modifier."""
    text = mask_literals(phrase).casefold()
    if re.search(r"\b(?:not|without|never|reverse|descending|last|unless|except|avoid)\b",text):
        return None
    words = {"exact first":r"\bexact(?:ly)?\b", "length":r"\b(?:shorter|shortest)\b",
             "prefix first":r"\bprefix(?:es)?\b","suffix first":r"\bsuffix(?:es)?\b",
             "original":r"\bcase[- ]sensitive\b","normalized":r"\bcase[- ]insensitive\b"}
    matches = [k for k,pattern in words.items() if re.search(pattern,text)]
    return matches[0] if len(matches)==1 else None


def ordering_evidence(request):
    """Separate a ranking preference from its measurement basis.

    Retain only unambiguous pairs of explicit extrema. Quoted examples,
    negation, multiple criteria and conditional preferences are not mandates.
    """
    high = {"highest", "largest", "greatest", "latest", "newest", "most recent", "maximum"}
    low = {"lowest", "smallest", "least", "earliest", "oldest", "least recent", "minimum"}
    terms = r"\b(?:" + "|".join(sorted(high | low, key=len, reverse=True)) + r")\b"
    pairs = []
    for source in request_units(request):
        clause = mask_literals(source).lower()
        if re.search(r"\b(?:not|never|except|unless|if|avoid|ignore|instead|reverse|last|or)\b", clause):
            continue
        parts = re.split(r"\b(?:based on|according to|measured by|ranked by|by|using)\b", clause, maxsplit=1)
        if len(parts) != 2:
            continue
        outer, inner = (re.findall(terms, side) for side in parts)
        if len(outer) != 1 or len(inner) != 1:
            continue
        pairs.append(dict(source=source, preference=outer[0], basis=inner[0],
                          reduce="maximum" if inner[0] in high else "minimum",
                          order="descending" if outer[0] in high else "ascending"))
    return pairs


def additive_bound(expression, parameters, measures):
    """Normalize one linear inequality without evaluating any generated code.

    measures maps available aggregates to +1 for growing and -1 for falling.
    The test must progress toward true and use each declared scalar exactly once.
    """
    if not isinstance(expression, str) or len(expression) > 512 or set(parameters) & set(measures):
        raise ValueError("Invalid bound inputs")
    expr = ast.parse(expression.strip(), mode="eval").body
    signs = {ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}
    if not isinstance(expr, ast.Compare) or len(expr.ops) != 1 or type(expr.ops[0]) not in signs:
        raise ValueError("Expected one inequality")
    coeff = {}

    def read(node, sign):
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            read(node.left, sign)
            read(node.right, -sign if isinstance(node.op, ast.Sub) else sign)
        elif isinstance(node, ast.Name) and node.id not in coeff:
            coeff[node.id] = sign
        else:
            raise ValueError("Expected distinct additive terms")

    read(expr.left, 1)
    read(expr.comparators[0], -1)
    totals = set(coeff) & set(measures)
    if len(totals) != 1 or set(coeff) - totals != set(parameters):
        raise ValueError("Use one running measure and every scalar parameter")
    total, = totals
    op = signs[type(expr.ops[0])]
    if coeff[total] < 0:
        op = op.translate(str.maketrans("<>", "><"))
    if (op.startswith(">")) != (measures[total] > 0):
        raise ValueError("The stop rule becomes less attainable as processing continues")
    return total, op, tuple((k, "minus" if coeff[k] == coeff[total] else "plus") for k in parameters)


def scalar_references(request):
    """Find possible short references to a previously named scalar and value.

    Require a full, unquoted name/value pair in the source. A numbered
    identifier with its own value is a separate property. Never infer an
    asset, parameter or operation from these hints.
    """
    source = mask_literals(request)
    pairs = re.findall(
        r"\b([A-Za-z_]\w*)(?:\s*(?:==?|:)\s*|\s+(?:(?:is|of|to)\s+)?)(\d+)\b(?!\.\d)",
        source, re.I)
    assigned = {field for field, _ in pairs}
    hints = {}
    for match in re.finditer(r"\b([a-zA-Z]+)(\d+)\b", source):
        short, prefix, value = match[0], match[1].casefold(), match[2]
        if short in assigned:
            continue
        names = sorted({name for name, number in pairs if number == value
                        and name.casefold().startswith(prefix) and name.isalpha()})
        if names:
            hints[short] = {"fields": names, "literal": value}
    return hints


def relational_conditions(sentence, operands, states):
    """Surface a possible omitted subject for review. Never infer a guard by itself."""
    text = mask_literals(sentence)
    matches = re.findall(r"\b(\w+)\s*(?:,\s*|\s+and\s+)(?:if|when)\s+(\w+)\s*,",text,re.I)
    return [(state,arg) for arg,state in matches if arg in operands and state in states]


def text_processing(request):
    """A string identifier is not evidence of a text operation.

    Require an operation on textual content before proposing tokenization,
    linguistic comparisons or normalization. Ignore examples inside literals.
    """
    return bool(re.search(
        r"\b(?:case[- ]?(?:fold(?:ing)?|insensitive|sensitive)|caseless|lowercase|uppercase|"
        r"ignore case|regardless of case|whitespace|characters?|tokeniz\w*|substrings?|"
        r"prefix(?:es)?|suffix(?:es)?|starts? with|ends? with|regular expression|regex|"
        r"search (?:terms?|text)|words?|trim(?:ming)?|split (?:into |on )?(?:tokens?|lines?))\b",
        mask_literals(request), re.I))


def availability_conditions(clauses, calls, context):
    """Scope an existing-input condition to one observed inventory.

    This is review evidence only. Zero project assets says nothing about external
    sources, operations that create inputs, or conditions on other resources.
    """
    hosts = {(row.get("arguments") or {}).get("host") for row in calls}
    if len(hosts) != 1 or not all(hosts):
        return {}
    inventories = [row.get("observations") for row in context if isinstance(row, dict)
                   and row.get("phase") == "project_inventory"]
    if len(inventories) != 1 or not isinstance(inventories[0], dict):
        return {}
    inventory, = inventories
    if inventory.get("host") not in hosts or inventory.get("complete") is not True or inventory.get("assets") != []:
        return {}
    scoped = {}
    for key, clause in clauses.items():
        text = mask_literals(clause)
        if not re.search(r"\bassets?\b", text, re.I) or re.search(
                r"\b(?:external|online|remote|download|unless|otherwise|except|not|unavailable)\b", text, re.I):
            continue
        conditional = re.search(r"\b(?:only\s+)?(?:if|when|where)\s+(?:(?:they|it|those|these)\s+"
                                r"(?:are|is)\s+)?available\b", text, re.I)
        if conditional:
            scoped[key] = {"condition": clause[slice(*conditional.span())],
                           "existing_project_assets": 0, "host": inventory["host"],
                           "review": "For existing project assets the availability condition is false. "
                                     "Check which action it qualifies, all independent obligations, and "
                                     "whether any inputs are created or sourced elsewhere."}
    return scoped


def precondition_contract(request):
    """Retain both sides of restricted actions, including separate failure policy.

    Keep the original clauses intact. The presence of a precondition alone
    never implies raising an exception or silently skipping an action.
    """
    rules, policies = [], []
    for unit in request_units(request):
        prose = mask_literals(unit)
        if re.search(r"\bonly\s+(?:if|when|while|for|after|before)\b", prose, re.I):
            rules.append(unit)
        if re.search(r"\b(?:reject|abort|raise|throw|fail|skip|ignore|otherwise|on failure)\b", prose, re.I):
            policies.append(unit)
    if not rules:
        return {}
    return {"requirements": rules, "failure_clauses": policies,
            "review": "For EACH restricted action separately, keep unrelated prerequisites valid. "
                      "Check both allowed and forbidden states. On the forbidden path follow the "
                      "applicable failure clause. A silent skip and an explicit rejection differ."}


def conditional_outcomes(request):
    """Keep a coordinated consequence attached to each of its alternatives.

    These spans are context, not proof. Preserve the complete source including
    exceptions, and abstain on negated or mixed-scope conditions.
    """
    rows = []
    for sentence in request_units(request):
        text = mask_literals(sentence)
        match = re.match(
            r"(?i)^(?P<effect>(?:raise|throw|return|emit|report|skip|reject|ignore|fail|"
            r"abort|stop|cancel|preserve|retain|leave|keep|disable|enable)\b.*?)"
            r"\s+(?:if|when|for|on|whenever)\s+(?P<conditions>.+?)[.!?]?$", text)
        if not match:
            continue
        conditions = sentence[slice(*match.span("conditions"))]
        # A message or presentation modifier applies to the common consequence.
        # Keep the original sentence in the evidence for every trigger.
        if not re.search(r"\b(?:unless|except|otherwise|instead|but|if|when|only)\b",
                         mask_literals(conditions), re.I):
            modifier = re.search(r",\s+with\s+[^,;]*\b(?:message|report|diagnostic|details)\b",
                                 mask_literals(conditions), re.I)
            if modifier:
                conditions = conditions[:modifier.start()]
        # A coordinated imperative starts a separate action, not another
        # qualifying condition for the first result.
        boundary = re.search(r"\s+and\s+(?:then\s+)?(?=(?:reject|raise|throw|return|emit|abort|cancel|"
                             r"disable|enable|skip|report)\b)", mask_literals(conditions), re.I)
        if boundary:
            conditions = conditions[:boundary.start()]
        if re.search(r"\b(?:unless|except|otherwise|instead|but|and|not|nor)\b|[,;()]",
                     mask_literals(conditions), re.I):
            continue
        effect = sentence[slice(*match.span("effect"))]
        for condition in split_instructions(conditions, r"\s+or\s+"):
            rows.append({"condition": condition, "effect": effect, "source": sentence})
    return rows


def bind_conditional_choices(request, menus, triggers, effects):
    """Resolve only unique, explicit condition -> action links in a tool contract.

    Triggers are whole words. Effects must match the complete imperative, and
    all references to a field must agree. Unresolved fields stay open.
    """
    candidates = {}
    for row in conditional_outcomes(request):
        words = set(re.findall(r"\w+", mask_literals(row["condition"]).casefold()))
        fields = [k for k in menus if words.intersection(triggers.get(k, ()))]
        action = " ".join(row["effect"].casefold().split())
        for key in fields:
            match = [v for v in menus[key] if action in effects.get(v, ())]
            candidates.setdefault(key, set()).add(
                match[0] if len(fields) == len(match) == 1 else None)
    return {k: next(iter(v)) for k, v in candidates.items() if len(v) == 1 and None not in v}


def unchanged_groups(request, groups):
    """Bind affirmative preservation instructions to named groups of records.

    Input immutability alone says nothing about output membership. Abstain on
    negations, exceptions, overlapping groups and unnamed or ambiguous subjects.
    """
    evidence = {}
    for sentence in request_units(request):
        for phrase in re.split(r"[,;]|\band then\b", mask_literals(sentence), flags=re.I):
            match = re.fullmatch(
                r"\s*(?:please\s+)?(?:keep|leave|retain|return)\s+(.+?)\s+"
                r"(?:unchanged|intact|as[- ]is|untouched|unmodified)[.!]?\s*", phrase, re.I)
            if not match:
                continue
            subject = match[1]
            if re.search(r"\b(?:if|unless|not|except|without|outside|other|only|all but|"
                         r"input\w*|parameter\w*|argument\w*|itself)\b", subject, re.I):
                continue
            names = [name for name in groups if re.search(
                r"\b" + re.escape(name).replace("_", r"[_ ]") + r"\b", subject, re.I)]
            if len(names) == 1:
                remainder = re.sub(r"\b" + re.escape(names[0]).replace("_", r"[_ ]") + r"\b",
                                   "", subject, flags=re.I)
                if re.sub(r"\b(?:the|a|an|my|our|each|every|all|any)\b", "", remainder,
                          flags=re.I).strip():
                    evidence[names[0]] = sentence
    return evidence


def preserve_arguments(request):
    """Only unconditional whole-input preservation, never a conditional output clause."""
    for clause in request_units(request):
        if re.search(r"\bpreserve\s+(?:(?:all|the|original)\s+)*(?:inputs|arguments|parameters)\b",
                     clause, re.I) and not re.search(r"\b(if|when|unless|except|until|only|otherwise)\b", clause, re.I):
            return True
        if re.search(r"\b(if|when|unless|except|until|only|otherwise)\b", clause, re.I):
            continue
        if re.search(r"\b(?:never|do not|don['’]t)\s+(?:reorder|sort|reverse|shuffle|edit|change|modify)\s+"
                     r"(?:the\s+)?(?:source|original|input|caller['’]s)\b[^.!?;]*\bin[- ]place\b",
                     mask_literals(clause),re.I):
            return True
        if re.search(r"\b(?:do not|don['’]t|never)\s+(?:change|alter|modify|mutate|overwrite)\s+"
                     r"(?:(?:the|all|original|any|my|our|your|\w+['’]s)\s+)*"
                     r"(?:(?:a|the|any)\s+caller['’]s\s+\w+|inputs|arguments|parameters)\b", clause, re.I):
            return True
        if re.search(r"\b(?:(?:leave|keep)\s+(?:(?:the|all|original)\s+)*"
                     r"(?:inputs|arguments|parameters)\s+(?:unchanged|untouched|unmodified|intact)"
                     r"|(?:do not|don't|never)\s+(?:mutate|modify|alter)\s+"
                     r"(?:(?:the|any|original)\s+)*(?:inputs|arguments|parameters))\b", clause, re.I):
            return True
    return False


_OUTPUT = re.compile(
    r"^\s*(?:[-*•]\s+|\d+[.)]\s+)?(?:please\s+)?"
    r"(?:return(?!\s+(?:to|back)\b)|output|report|summari[sz]e|list|display|print)\b", re.I)
_EXECUTION = re.compile(
    r"(?:^|[.!?;,:]\s*|\b(?:then|and|also|next|finally|please|can you|could you|would you|"
    r"want you to|need you to|go ahead and)\s+)"
    r"\s*(?:run|execute|call|launch|perform)\s+(?:the\s+)?([A-Za-z_][A-Za-z0-9_.]*)\b", re.I)
_EDITOR = re.compile(
    r"\b(?:this|current|active|open|selected)\s+(?:editor\s+)?(?:file|module|script|buffer)\b", re.I)


def return_requirement(text):
    """An output request may mention executable nouns without authorizing actions."""
    return bool(_OUTPUT.match(text) and not re.search(
        r"\b(?:then|and)\s+(?:please\s+)?(?:run|launch|execute|apply|export|import|open|move|select)\b"
        r"(?!\s+(?:settings|order|sequence|options|parameters|status|history|times?)\b)",
        text, re.I))


def action_prose(text):
    """Use only the action portion for verb detection. Retain full units for evidence."""
    parts = []
    for unit in request_units(text):
        parts_of_unit = re.split(r"(?:\s+and\s+|,\s+)(?=(?:return|output|print)\s)",
                                 unit, maxsplit=1, flags=re.I)
        if len(parts_of_unit) == 2 and return_requirement(parts_of_unit[1]):
            unit = parts_of_unit[0]
        if return_requirement(unit) and re.match(r"^(?:return|output|print)\b", unit, re.I):
            continue
        parts.append(unit)
    return " ".join(parts)


def execution_reference(text):
    """A verb's next word is not necessarily the name of a callable."""
    prose = _LITERAL_SPAN.sub(" ", action_prose(text))
    for match in _EXECUTION.finditer(prose):
        name = match[1]
        if name.lower() in {"a", "an", "the", "this", "that"}:
            continue
        # A bare identifier must be the complete object of the command.
        # A longer noun phrase requires discovery, not a missing API adapter.
        tail = prose[match.end(1):].lstrip()
        if (not tail or not tail[0].isalpha() or "_" in name or "." in name
                or re.match(r"(?:in|on|with|using|from|against|inside|via|and|then|for)\b", tail, re.I)):
            return name
    return ""


@dataclass(frozen=True)
class RequestEvidence:
    units: tuple[str, ...]
    returns: tuple[str, ...]
    active_editor: bool
    preserve_inputs: bool

    def reconcile_roles(self, proposed):
        """Explicit control flow survives classification even when its label is wrong."""
        resolved = dict(proposed)
        for number, unit in enumerate(self.units, 1):
            key = f"c{number}"
            if key not in resolved:
                continue
            if re.match(r"^(?:if|unless|otherwise|except when|in case of)\b", unit, re.I):
                resolved[key] = "exception"
            elif unit in self.returns and re.match(r"^(?:return|output|print)\b", unit, re.I):
                resolved[key] = "result"
            elif preserve_arguments(unit):
                resolved[key] = "invariant"
        return resolved

    def declarations(self, source):
        """Only explicit names in the affirmative edit, never incidental output words."""
        if not source:
            return []
        try:
            nodes = ast.parse(source).body
        except (SyntaxError, ValueError, RecursionError, TypeError):
            return []
        prose = action_prose(" ".join(self.units))
        names = set(re.findall(r"\b[A-Za-z_]\w*\b", prose))
        return [node for node in nodes if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and node.name in names]


@lru_cache(maxsize=128)
def request_evidence(text: str) -> RequestEvidence:
    units = tuple(request_units(text))
    return RequestEvidence(units, tuple(part for part in units if return_requirement(part)),
                           bool(_EDITOR.search(text)), preserve_arguments(text))


def normalize_editor_context(facts):
    """Mirror an already supplied path, without reading disk or replacing a real buffer."""
    result = dict(facts or {})
    editor = dict(result.get("active_editor") or {})
    path = editor.get("path") or result.get("active_path")
    if path:
        result["active_path"] = editor["path"] = str(path)
        result["active_editor"] = editor
    return result


def bind_edit_evidence(result, text, context):
    """Attach original requirements and ground the destination independently of summaries."""
    evidence = request_evidence(text)
    if result.primary_route != "target_discovery" or not result.mutation_requested:
        return result
    result.expected_outputs = list(dict.fromkeys([*result.expected_outputs, *evidence.returns]))
    if not evidence.active_editor:
        return result
    editor = context.get("active_editor") or {}
    path = editor.get("path")
    if not path or (result.target_file and result.target_file != path):
        return result
    result.target_file = path
    if result.primary_action == "modify":
        names = evidence.declarations(editor.get("buffer_text"))
        if len(names) == 1 and not result.target_symbol:
            result.target_symbol = names[0].name
        if len(evidence.units) > 1:
            # A summary is advisory. Keep every source sentence available to the owner.
            result.behavior_description = text
            for task in result.tasks:
                if task.task_id in {"inspect_existing", "apply_code_change", "validate_code_change"}:
                    task.target = path
                    if result.target_symbol:
                        task.metadata["target_symbol"] = result.target_symbol
                if task.task_id in {"apply_code_change", "validate_code_change"}:
                    task.metadata["requirement_ids"] = [f"c{i}" for i in range(1, len(evidence.units) + 1)]
                    task.metadata["preserve_inputs"] = evidence.preserve_inputs
                if task.task_id == "apply_code_change":
                    task.objective = text
                elif task.task_id == "validate_code_change":
                    task.success_condition = "Verify every original requirement, including interactions and forbidden effects."
    return result


def check_input_effects(request, parameters, statements):
    """Decline proposed writes to protected inputs before handing a strategy to a writer."""
    if not parameters or not request_evidence(request).preserve_inputs:
        return
    protected = set(parameters)
    for statement in statements:
        if not isinstance(statement, str):
            raise ValueError("Invalid behavior statement")
        try:
            tree = ast.parse(statement.strip())
        except (SyntaxError, ValueError, RecursionError):
            tree = None
        writes = []
        if tree:
            for node in ast.walk(tree):
                if (isinstance(node, (ast.Subscript, ast.Attribute))
                        and isinstance(node.ctx, (ast.Store, ast.Del))):
                    writes.append(node.value)
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in {"sort", "reverse", "append", "extend", "pop", "remove",
                                               "clear", "update", "setdefault", "add", "discard", "insert"}):
                    writes.append(node.func.value)
        for obj in writes:
            while isinstance(obj, (ast.Attribute, ast.Subscript)):
                obj = obj.value
            if isinstance(obj, ast.Name) and obj.id in protected:
                raise ValueError(f"Proposed write to protected argument {obj.id}")
        # Plain-language state updates are also proposals, not permission.
        for match in re.finditer(
            r"(?:^|[.;,:]\s*|\band\s+)(?:update|adjust|mutate|modify|overwrite|clear|"
            r"append to|remove from|sort in place)\s+(?:the\s+)?(\w+)\b", statement.strip(), re.I
        ):
            if match[1] in protected and not re.match(
                r"\s+(?:copy|copies|snapshot|clone|locally)\b", statement[match.end():], re.I
            ):
                raise ValueError(f"Proposed write to protected argument {match[1]}")
