"""Resolve direct order constraints on a pair of known semantic roles."""
import re


def first_role(text, vocabulary):
    """Abstain on conflicting, conditional, negated or ambiguous relationships."""
    found = set()
    for clause in re.split(r"[;,.\n]", text.lower()):
        if re.search(r"\b(?:never|not|avoid|without|unless|except|if|instead|only when)\b|n't", clause):
            continue
        sides = re.split(r"\b(before|after|prior to|followed by|precede[sd]?|follows?)\b", clause)
        if len(sides) != 3:
            continue
        def role(side):
            words = re.findall(r"\w+", side)
            if len(words) > 10:
                return None
            choices = {key for key, terms in vocabulary.items() if set(words).intersection(terms)}
            return next(iter(choices)) if len(choices) == 1 else None
        a, b = role(sides[0]), role(sides[2])
        if a is None or b is None or a == b:
            continue
        found.add(b if sides[1] in ("after", "follow", "follows") else a)
    return next(iter(found)) if len(found) == 1 else None
