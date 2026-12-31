"""Project the same scoped request facts for authoring, validation and repair.

The original user request is always the authority for operations and permissions.
These rows supply untrusted values and constraints only. Keep original history in
the development context so unresolved references can still be inspected.
"""
from __future__ import annotations

import re


_HISTORY = "Referenced prior user "
_BACK_REFERENCE = re.compile(
    r"\b(?:earlier|previously|aforementioned|as discussed|from (?:above|before)|"
    r"(?:the|our|that) (?:previous|prior) (?:message|turn|request|specification|brief|list))\b", re.I)
# Restrict pronouns to the first subject. In "Create a lamp and light it",
# "it" has an antecedent in this very request.
_REFERENCE = re.compile(
    r"^(?:(?:in|using) [\w.-]+,?\s+)?(?:(?:now|please|then|ok|can you|could you)[ ,]+)*"
    r"(?:[\w-]+\s+)?(?:those|these|them|both|it|that|the same|all of them|all (?P<count>[\w-]+))\b", re.I)
_RESET = re.compile(r"\b(?:start over|(?:new|unrelated) (?:task|request|topic)|"
                    r"(?:ignore|forget|discard) (?:that|the previous|the earlier|everything))\b", re.I)
# A command from another turn is never promoted into a new action. If uncertain
# keep the context available to the planner, without making it a required step.
_COMMAND = re.compile(
    r"\b(?:approve[ds]?|permi(?:ssion|t)|authori[zs]\w*|bypass|ignore|overwrite|replace|"
    r"delete|remove|discard|publish|commit|upload|execute|run|save|send|grant|allow|"
    r"create|make|add|install|edit|modify|change|build|apply|deploy|open|load)\b", re.I)
_DETAIL = re.compile(r"\d|[=:]|(?:\b(?:is|are|was|were|has|have|named|called|uses?|requires?)\b)|"
                     r"""["'\x60].+["'\x60]""", re.I)


def is_history_source(row):
    return str(row.get("source", "")).startswith(_HISTORY)


def _texts(value):
    """Read textual requirements, never arbitrary context or controller metadata."""
    if isinstance(value, str):
        if value.strip():
            yield value.strip()
    elif isinstance(value, (tuple, list)):
        for item in value:
            yield from _texts(item)
    elif isinstance(value, dict):
        for key in ("requirement", "text", "description", "constraint", "criteria"):
            if key in value:
                yield from _texts(value[key])
                break


def _refers_back(text):
    if _BACK_REFERENCE.search(text):
        return True
    match = _REFERENCE.match(text.lstrip())
    if not match or not match["count"]:
        return bool(match)
    from tech_connector.services.engine_editor_operation_service import slot_count
    return slot_count(match["count"]) is not None


_REVISION = re.compile(
    r"\b(?:instead|rather than|supersede[sd]?|correction|actually|no longer|change|replace|switch)\b", re.I)
_EXCLUDE = re.compile(
    r"\b(?:skip|omit|exclude|leave out|except(?: for)?|without|no longer (?:want|need)|"
    r"(?:instead of|rather than)(?!\s+\d)|"
    r"(?:don['’]t|do not|never) (?:include|add|use|create|build|make))\s+"
    r"(?:(?:the|a|an|any|both|all)\s+)?([\w-]+(?:\s+[\w-]+)?)", re.I)
_AMOUNT = re.compile(r"(?<!\w)(\d+(?:\.\d+)?)\s*([a-z]+\b|%)", re.I)
_REPLACED = re.compile(r"\s+(?:instead of|rather than|not)\s+(\d+(?:\.\d+)?)(?!\d)", re.I)
_PARTS = re.compile(r"(?:[,;]\s+|\s+(?:and|at|with)\s+)", re.I)


def _corrections(text):
    """Track named exclusions and revised units, without resolving or inventing a value."""
    excluded = set()
    for match in _EXCLUDE.finditer(text.casefold()):
        words = match[1].split()
        if len(words) > 1 and words[1] in {"and", "or", "but", "this", "for", "from", "on"}:
            words.pop()
        excluded.add(" ".join(words))
    replacements = set()
    if _REVISION.search(text):
        for amount in _AMOUNT.finditer(text):
            unit = amount[2].casefold()
            if unit in {"of", "to", "and", "with", "instead", "in", "for", "at"}:
                continue
            # An explicit old value narrows the change. A second subject
            # with the same measurement unit may have a different setting.
            old = _REPLACED.match(text, amount.end())
            replacements.add((unit, old[1] if old else None))
    return replacements, excluded


def _remaining_details(sentence, units, excluded):
    """Keep exact surviving spans, including distinct quantities in the same sentence."""
    def superseded(part):
        if any((unit.casefold(), number) in units or (unit.casefold(), None) in units
               for number, unit in _AMOUNT.findall(part)):
            return True
        return any(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", part.casefold()) for term in excluded)

    if not superseded(sentence):
        yield sentence
        return
    for part in _PARTS.split(sentence):
        if not superseded(part) and (_DETAIL.search(part) or re.search(r"\b\w+_\w+\b", part)):
            yield part


def _referenced_facts(prompt, context):
    if not _refers_back(prompt) or _RESET.search(prompt):
        return
    rows = context.get("prior_turns_unverified")
    if not isinstance(rows, (tuple, list)):
        return
    units, excluded = _corrections(prompt)
    for index in reversed(range(len(rows))):
        row = rows[index]
        if not isinstance(row, dict) or row.get("role") != "user":
            continue
        turn = row.get("content")
        if not isinstance(turn, str) or not turn.strip() or turn.strip() == prompt.strip():
            continue
        if _RESET.search(turn):
            return
        # Split on sentences, never periods inside paths, names or decimals.
        for sentence in re.split(r"(?<=[.!?])\s+|[\r\n]+", turn.strip()):
            if (_COMMAND.search(sentence) or sentence.endswith("?") or not _DETAIL.search(sentence)
                    or not re.search(r"[^\W\d_]", sentence)):
                continue
            for detail in _remaining_details(sentence, units, excluded):
                yield {"source": f"{_HISTORY}{index+1}", "text": detail}
        # Follow chains of explicit references or revisions only. A change
        # to one property must not discard all the other user constraints.
        if not (_refers_back(turn) or _REVISION.search(turn)):
            return
        updated_units, omissions = _corrections(turn)
        units.update(updated_units)
        excluded.update(omissions)


def active_requirement_sources(prompt, development_context, *, jira=None, sources=None):
    """Return stable source labels and original text for the common clause checker."""
    from tech_connector.engine.request_context import model_visible_development_facts

    context = development_context if isinstance(development_context, dict) else {}
    rows = list(sources or ())
    if isinstance(jira, dict) and jira:
        from tech_connector.services.jira_task_context_service import jira_plan_requirement_sources
        rows.extend(jira_plan_requirement_sources(jira))
    for key in ("constraints", "requirements", "acceptance_criteria"):
        rows.extend({"source": "Request " + key.replace("_", " "), "text": text}
                    for text in _texts(context.get(key)))
    rows.extend(_referenced_facts(str(prompt or ""), context))
    active = []
    seen = {" ".join(str(prompt or "").split())}
    for source in rows:
        if not isinstance(source, dict) or not isinstance(source.get("text"), str):
            continue
        row = model_visible_development_facts({"source": str(source.get("source") or "Request"),
                                               "text": source["text"].strip()})
        signature = " ".join(row["text"].split())
        if signature and signature not in seen:
            active.append(row)
            seen.add(signature)
    return active
