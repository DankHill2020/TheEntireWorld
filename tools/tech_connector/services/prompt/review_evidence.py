"""Check positive review claims against the cited graph, independently of the critic."""
from __future__ import annotations

import re

# Neither a status word nor a paraphrase of the verdict describes an operation.
_ASSERTION = re.compile(
    r"(?:all |the )?(?:(?:requested |required |specified |provided )?"
    r"(?:\w+ )?(?:requirements?|values?|settings?|clauses?|actions?|steps?|parameters?|"
    r"properties|constraints?|arguments?|outcomes?|checks?) (?:are |is |were |have been )?)?"
    r"(?:ok|yes|done|valid|verified|passed?|correct|covered|confirmed|satisfied|"
    r"match(?:es|ed)?(?: (?:the )?(?:request|requirements?|specification))?|as requested)[.!]?",
    re.I,
)
_CONFLICT = re.compile(
    r"(?<!no )(?<!without )(?<!not a )(?<![^\W_])(?:mismatch(?:ed)?|contradiction|contradicts|"
    r"inconsistent|discrepancy|does not match|do not match)(?![^\W_])", re.I)
_CONTRAST = re.compile(r"(?<![\w.])([-+]?\d+(?:\.\d+)?)([a-z%]*)\s*(?:vs\.?|versus|!=|≠)\s*"
                       r"([-+]?\d+(?:\.\d+)?)([a-z%]*)(?!\w|\.\d|\s*[-+*/])", re.I)


def unsupported_assertion(detail):
    """Evidence may be insufficient, but it can never authorize a write by itself."""
    text = " ".join(str(detail or "").split())
    return bool(not text or _ASSERTION.fullmatch(text) or _CONFLICT.search(text)
                or any(float(m[1]) != float(m[3]) and (not m[2] or not m[4] or m[2].lower() == m[4].lower())
                       for m in _CONTRAST.finditer(text)))


def collection_evidence_gap(requirement, evidence):
    """Check the members actually cited, not the size of the whole inventory."""
    text = str(evidence or "")
    if counts := requirement.get("member_counts"):
        actual = sum(counts.values())
        if actual != requirement["requested"]:
            return f"The planned groups for {requirement['phrase']!r} produce {actual} members. Correct the repeat counts."
        # A single row can produce multiple objects. Count it exactly once.
        return ""
    members = [name for name in requirement["candidate_labels"]
               if re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.I)]
    if not members:
        return ""  # No enumerated group. Other proof forms remain subject to review.
    # Do not treat comparisons, ranges or a list of exclusions as a membership list.
    remainder = re.sub(r"(?<!\w)(?:" + "|".join(map(re.escape, members)) + r")(?!\w)", "", text, flags=re.I)
    if re.sub(r"\band\b|[\s,;.&+]", "", remainder, flags=re.I):
        return ""
    if len(members) != requirement["requested"]:
        return (f"The cited list for {requirement['phrase']!r} contains {len(members)} distinct members. "
                "Identify the matching members and their producing operations or correct the plan.")
    return ""


def restated_claim(clause, evidence, calls):
    """A copied requirement alone isn't evidence. Accept concrete operation,
    argument, check or implementation details even when also in the request.
    Ignore free-form plan titles, rationales and proposed success messages.
    """
    def terms(value):
        return re.findall(r"[a-z0-9_]+", str(value).casefold())

    def facts(value):
        if isinstance(value, dict):
            for key, item in value.items():
                yield str(key)
                yield from facts(item)
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from facts(item)
        elif value is not None:
            yield str(value)

    words = terms(clause)
    detail = terms(evidence)
    if len(words) < 4 or not calls:
        return False
    # Require a substantial verbatim span. This is a negative control only,
    # never a means of accepting or crediting an operation.
    width = max(4, len(words) // 2)
    text = " " + " ".join(detail) + " "
    if not any(" " + " ".join(words[i:i+width]) + " " in text for i in range(len(words)-width+1)):
        return False
    for call in calls:
        args = call.get("arguments") or {}
        for check in call.get("expected_outcomes") or ():
            if not isinstance(check, dict):
                continue
            leaf = str(check.get("path", "")).rsplit(".", 1)[-1].casefold()
            if leaf and leaf in detail and any(
                " " + " ".join(terms(check[key])) + " " in text
                for key in ("equals", "approx") if key in check and isinstance(check[key], (str, int, float))
            ):
                return False
        for source in (args.get("operation"), args.get("tool"), args.get("params", args.get("arguments")),
                       call.get("expected_outcomes"), call.get("invocation_effect")):
            for literal in facts(source):
                if len(literal) >= 3 and " " + " ".join(terms(literal)) + " " in text:
                    return False
    return True


def _identities(value):
    if isinstance(value, list):
        for item in value:
            yield from _identities(item)
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, str) and key in {
                "name", "label", "actor_name", "asset_name", "actor_label", "asset_path",
                "target_name", "object_name", "component_name", "parameter_name"
            }:
                name = item.rsplit("/", 1)[-1]
                if len(name) >= 3:
                    yield name
            elif isinstance(item, (dict, list)):
                yield from _identities(item)


def _producer_ids(value):
    if isinstance(value, list):
        for item in value:
            yield from _producer_ids(item)
    if isinstance(value, dict):
        if isinstance(value.get("from_action"), str):
            yield value["from_action"]
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from _producer_ids(child)


def citation_targets(calls):
    """Index names once. A linked read can refer to its producer without restating its name."""
    targets = {}
    for key, call in calls.items():
        args = call.get("arguments") or {}
        params = args.get("params", args.get("arguments", args))
        names = set(_identities(params))
        for origin in _producer_ids(params):
            names.update(targets.get(origin, ()))
        for binding in (call.get("input_sources") or {}).values():
            if isinstance(binding, dict) and isinstance(binding.get("call_id"), str):
                names.update(targets.get(binding["call_id"], ()))
        targets[key] = names
    return targets


def mentioned_targets(clause, targets):
    """Only check explicit identities already present on competing calls.

    Exclusions may name targets that must remain untouched. Conditions and
    comparisons can refer to a different object as an operand.
    """
    if len(targets) < 2 or re.search(
            r"\b(?:never|without|avoid|not|preserve|leave|except|if|unless|from|than|instead)\b|n't\b",
            clause, re.I):
        return set()
    mentioned = set()
    words = set(re.findall(r"\w+", clause.casefold()))
    for name in set().union(*targets.values()):
        if re.fullmatch(r"\w+", name):
            if name.casefold() in words:
                mentioned.add(name.casefold())
        elif re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", clause, re.I):
            mentioned.add(name.casefold())
    return mentioned


def wrong_subject(clause, citations, targets):
    mentioned = mentioned_targets(clause, targets)
    if not mentioned:
        return ""
    cited = {name.casefold() for key in citations for name in targets.get(key, ())}
    if cited and cited.isdisjoint(mentioned):
        return "Cited actions refer to other targets. Check the named target and its producer or readback."
    return ""
