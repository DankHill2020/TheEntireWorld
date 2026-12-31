"""Require source evidence before a generated complaint can initiate plan repair.

Keep the public verifier protocol unchanged. The model transport adds a
source witness to negative findings only. Unsupported findings are *review*
failures: they can neither authorize an edit nor count as a missing behavior.
"""
from __future__ import annotations

import json
import re

_KINDS = ("behavior", "target", "argument", "dependency", "scope", "observation", "delivery")
_GAP = {
    "type": "object", "additionalProperties": False, "required": ["kind", "unmet"],
    "properties": {"kind": {"enum": list(_KINDS)},
                   "unmet": {"type": "string", "minLength": 1, "maxLength": 160}},
}

FINDING_RULE = (
    " For missing or contradicted supply gap.kind and an exact short quote from that clause in "
    "gap.unmet. Give a concrete effect or difference as evidence. Cite conflicts. Put IDs only in citations."
)


def _source_choices(text, width):
    """Contiguous word spans on the current clause only. Keep grammar size linear."""
    source = " ".join(text.split())
    words = list(re.finditer(r"\S+", source))
    if not words:
        return []
    # Full short phrases plus short excerpts at every word position, including
    # the end of long clauses. Never cut a path, identifier or number in half.
    choices = {}
    if len(source) <= width:
        choices[source] = None
    for start, word in enumerate(words):
        for last in words[start:start+5]:
            value = source[word.start():last.end()].strip(",.;:!?")
            if len(value) > width:
                break
            if any(c.isalnum() for c in value):
                choices[value] = None
    return list(choices)


def require_findings(schema, *, repair_sources=None):
    """Only mutate a fresh per-call schema. The explicit retry avoids union grammars."""
    clauses = schema["properties"]["clause_coverage"]["properties"]
    for key, definition in clauses.items():
        source = (repair_sources or {}).get(key)
        # The wire verifier stores kind, source quote and reason together.
        # Reserve space for all three before a source-proof retry is decoded.
        room = 160 - len(max(_KINDS, key=len)) - len(" [] ")
        spans = _source_choices(source, room // 2) if isinstance(source, str) else []
        for variant in definition.get("oneOf", [definition]):
            properties = variant["properties"]
            statuses = properties.get("status", {}).get("enum") or properties.keys()
            if "missing" not in statuses and "contradicted" not in statuses:
                continue
            properties["gap"] = _GAP
            if spans:
                properties["gap"] = {**_GAP, "properties":{
                    **_GAP["properties"], "unmet":{"type":"string","enum":spans}}}
                if "covered" not in statuses:
                    properties["evidence"]["maxLength"] = room - max(map(len, spans))
            if "covered" not in statuses:
                variant["required"].append("gap")


def _source_span(source, quote):
    if not isinstance(quote, str) or len(quote) > 160:
        return ""
    literal = " ".join(quote.split())
    if not literal or not any(c.isalnum() for c in literal):
        return ""
    # Only whitespace and casing may differ. A fragment of an unrelated
    # longer word or number is not a quotation.
    match = re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)",
                      " ".join(source.split()), re.IGNORECASE)
    return match[0] if match else ""


def bind_findings(raw, clauses, refs):
    """Bind the complaint to the user's words before the generic normalizer
    supplies the clause text itself. Never guess a verdict from free prose.
    Return invalid IDs for independent re-review of the unchanged graph.
    """
    if not raw:
        return raw
    try:
        decoded = json.loads(raw)
    except (ValueError, TypeError):
        return raw  # normal parser rejects or recovers invalid transport
    rows = decoded.get("clause_coverage") if isinstance(decoded, dict) else None
    if not isinstance(rows, dict):
        return raw
    if set(rows) - set(clauses):
        return IncompleteReview({}, tuple(clauses))
    # The window collector can retain partial answers. Apply the same source
    # requirement to each retained verdict, even if a sibling was omitted.
    invalid = []
    reasons = {}
    for key in clauses:
        row = rows.get(key)
        if not isinstance(row, dict):
            reasons[key] = "Return this clause with a verdict and evidence."
            invalid.append(key)
            continue
        status = row.get("status")
        detail = row.get("evidence")
        if isinstance(detail, str) and re.fullmatch(
                r"(?:(?:status\s*[:=]\s*)?(?:missing|absent|contradicted|covered|incomplete|n/?a)"
                r"|(?:planned|mcp|step)_\d+(?:[,\s]+(?:planned|mcp|step)_\d+)*)[.!]?",
                detail.strip(), re.I):
            reasons[key] = "Describe an actual effect or conflict. A status or call ID alone is not evidence."
            invalid.append(key)
            continue
        if status == "covered" and "gap" not in row:
            continue
        gap = row.pop("gap", None)
        cited = row.get(refs)
        reasons[key] = ("Cite conflicting actions and supply gap.kind and gap.unmet for a contradiction. "
                        "For a missing action supply gap.kind and gap.unmet even with no citations.")
        if (status not in ("missing", "contradicted") or not isinstance(gap, dict)
                or set(gap) != {"unmet", "kind"} or gap["kind"] not in _KINDS
                or not isinstance(detail, str) or not detail.strip() or len(detail) > 160
                or (status == "contradicted" and not cited)):
            invalid.append(key)
            continue
        span = _source_span(clauses[key], gap["unmet"])
        if not span or span.casefold() == detail.strip().casefold():
            reasons[key] = ("Copy gap.unmet verbatim from this request clause. Put the difference "
                            "from the candidate in evidence, separate from the quote.")
            invalid.append(key)
            continue
        # Retain the concrete requested part, rather than feeding the whole
        # clause back as a generic instruction to replace everything.
        reason = f"{gap['kind']} [{span}] {detail}"
        if len(reason) > 160:
            reasons[key] = "Shorten the exact quote and explanation to fit 160 characters together."
            invalid.append(key)
            continue
        row["evidence"] = reason
    if invalid:
        # Only this controller may construct an incomplete-review envelope.
        # The consumer requires all original IDs before any positive result.
        return IncompleteReview(rows, invalid, reasons)
    return json.dumps(decoded, ensure_ascii=False, separators=(",", ":"))


class IncompleteReview(str):
    """Deliberately not a complete verdict, even if parsed without the metadata."""

    def __new__(cls, rows, invalid, reasons=None):
        valid = {key: row for key, row in rows.items() if key not in invalid}
        reply = super().__new__(cls, json.dumps({"clause_coverage": valid}, separators=(",", ":")))
        reply.invalid_findings = tuple(invalid)
        reply.finding_errors = {k: (reasons or {}).get(k, "Use only the requested clause IDs.") for k in invalid}
        return reply
