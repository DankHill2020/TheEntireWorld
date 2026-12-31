"""Parse literal requirements before consulting any proposed operation."""
import ast
import math
import re

# Parse explicit assignments before consulting the proposed operations. Unknown
# prose is not converted to defaults. Callers can supply reviewed constraints.
_NUMBER = r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:e[-+]?\d+)?(?![\w]|\.\d|,\d{3}\b)"
_LITERAL = r"""(?:true|false|"[^"\n]*"|'[^'\n]*'|\[[^\]\n]*\]|\([^()\n]*\)|""" + _NUMBER + ")"
_END = r"(?=\s*(?:$|[.,;!\n]|\b(?:and|but|while|then|without|on|for)\b))"
_VERB = r"(?:set|change|update|make|adjust)"
_ASSIGN = r"\s*(?:\bto\b|=|:)\s*("+_LITERAL+r")"
# Do not swallow an intervening verb or convert part of a number into a value.
_CHANGE = re.compile(r"\b"+_VERB+r"\s+((?:(?!\b"+_VERB+r"\s)[^,;\n]){1,140}?)"+_ASSIGN,re.I)
_PROTECT = (r"(?:keep|leave|preserve|retain|(?:do not|don['’]t|never)\s+"
            r"(?:modify|alter|change|edit|touch|overwrite|update)|"
            r"without\s+(?:modifying|altering|changing|editing|touching|overwriting|updating))")
_UNCHANGED = r"(?:unchanged|untouched|intact|the same|as is)"
_KEEP = re.compile(r"\b"+_PROTECT+r"\s+(.{1,120}?)(?:\s+"+_UNCHANGED+r")?(?:\s+at\s+("+_LITERAL+r"))?"+_END,re.I)
_LIST_ITEM = r"""(?!(?:"""+_VERB+"|"+_PROTECT+r""")\b)[\w-]+(?:\.[\w-]+)*"""
_SEPARATOR = r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)"
_KEEP_LIST = re.compile(r"\b"+_PROTECT+r"\s+("+_LIST_ITEM+"(?:"+_SEPARATOR+_LIST_ITEM+r")+)(?:\s+"+_UNCHANGED+r")?"+_END,re.I)
_MORE = re.compile(_SEPARATOR+r"([\w.]+)"+_ASSIGN,re.I)


def _assignment_value(match,text):
    if not re.match(_END,text[match.end():],re.I):
        raise ValueError("An assignment has an unresolved unit, expression or qualifier")
    return _literal(match[2])


def _literal(token):
    if token.lower() in ("true","false"):
        return token.lower() == "true"
    try:
        value = ast.literal_eval(token)
    except (ValueError, SyntaxError):
        raise ValueError("Cannot resolve requested literal") from None
    def scalar(v):
        return type(v) in (str,bool,int) or type(v) is float and math.isfinite(v)
    if isinstance(value,(tuple,list)) and all(scalar(v) for v in value):
        return list(value)
    if not scalar(value):
        raise ValueError("Expected a finite value or flat sequence")
    return value


def _key(name):
    return re.sub(r"[\s_\-]+","",name.casefold())


def _protected_lists(text):
    """Read coordinated, possibly multiword fields with a shared unchanged qualifier."""
    pattern = re.compile(
        r"\b" + _PROTECT + r"\s+([^;.!?\n]{1,240}?)\s+" + _UNCHANGED + _END,
        re.I,
    )
    for match in pattern.finditer(text):
        fields = re.split(_SEPARATOR, match[1], flags=re.I)
        if len(fields) < 2 or any(
            re.search(r"\b(?:" + _VERB + "|" + _PROTECT + r"|at|then|but)\b", field, re.I)
            or not re.fullmatch(r"[\w.-]+(?:\s+[\w.-]+)*", field)
            for field in fields
        ):
            continue
        yield match.span(), fields


def constraints(text):
    changes, fixed, spans = [], [], []
    for match in _CHANGE.finditer(text):
        if re.search(r"\b(?:not|never|don['’]t)\s*$", text[:match.start()],re.I):
            raise ValueError("A prohibited assignment needs an explicit exclusion contract")
        phrase = match[1].strip(" '\x22\x60")
        if re.search(r"[,;]|\b(?:and|then)\b",phrase,re.I):
            raise ValueError("An assignment spans several subjects. Separate their requested values.")
        suffix = re.match(r"\s+(?:on|for)\s+((?:the\s+)?[\w/-]+(?:\.[\w/-]+)*)"+_END,text[match.end():],re.I)
        if suffix:
            phrase = suffix[1]+" "+phrase
        changes.append((phrase,_assignment_value(match,text)))
        pos = match.end() + (suffix.end() if suffix else 0)
        while extra := _MORE.match(text,pos):
            changes.append((extra[1],_assignment_value(extra,text)))
            pos = extra.end()
        spans.append((match.start(),pos))
    remaining = list(text)
    for (start, end), fields in _protected_lists(text):
        spans.append((start, end))
        remaining[start:end] = " " * (end - start)
        for field in fields:
            if _key(field) in {"everythingelse", "allotherproperties", "allothersettings", "therest"}:
                field = "*"
            fixed.append((field, None))
    text = "".join(remaining)
    for match in _KEEP_LIST.finditer(text):
        spans.append(match.span())
        fixed.extend((name,None) for name in re.split(_SEPARATOR,match[1],flags=re.I))
    for match in _KEEP.finditer(_KEEP_LIST.sub(lambda m:" "*len(m[0]),text)):
        phrase = match[1].strip(" '\x22\x60")
        # "Keep ... editable" describes a desired capability, not a snapshot.
        if not match[2] and not re.search(r"\b(?:unchanged|untouched|intact|the same|as is)$",match[0],re.I):
            if re.match(r"keep\b",match[0],re.I) and len(phrase.split()) > 1 and not re.fullmatch(
                    r"(?:(?:the|its)\s+)?[\w.]+|everything else|all other (?:properties|settings)|the rest",phrase,re.I):
                continue
        if _key(phrase) in {"everythingelse","allotherproperties","allothersettings","therest"}:
            phrase = "*"
        fixed.append((phrase,_literal(match[2]) if match[2] else None))
        spans.append(match.span())
    # A fully parsed property edit does not authorize additional effects.
    # Uncovered prose stays visible as unresolved scope, never implicit evidence.
    residual = list(text)
    for start,end in spans:
        residual[start:end] = " "*(end-start)
    other = re.sub(r"\b(?:and|but|while|then|please|only)\b|[.,;!\s]", "", "".join(residual), flags=re.I)
    return changes, fixed, bool(changes) and not other


def facts(text):
    return constraints(text)[:2]
