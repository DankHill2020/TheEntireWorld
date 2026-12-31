"""Search typed and MCP catalogs before paging. A match is never execution authority."""
from __future__ import annotations

from functools import lru_cache
import re


def _terms(text):
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)
    words = set(re.findall(r"[^\W_]+", text.casefold())) - {
        "an", "and", "for", "in", "mcp", "of", "on", "the", "this", "to", "use", "with",
    }
    return frozenset(w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")) else w
                     for w in words if len(w) > 1)


_catalog_terms = lru_cache(maxsize=8192)(_terms)


def explicit_tool_names(query, names, *, provider=""):
    """Preserve exact catalog IDs, including repeated mentions, never guessed calls.

    Names are case-sensitive and local to a previously selected provider. A
    qualified name cannot nominate a different host. Paths and suffixes of
    other IDs are not requests for an operation with the same basename.
    """
    known = set(names)
    matches = []
    for word in re.findall(r"(?<![\w./\\:-])[\w.-]+(?::{1,2}[\w.-]+)?(?![\w./\\-])", str(query or "")):
        token = word if word in known else word.rstrip(".")
        if token not in known and provider:
            for sep in (".", "::", ":"):
                prefix = provider + sep
                if token.startswith(prefix):
                    token = token[len(prefix):]
                    break
        if token and token in known:
            matches.append(token)
    return matches


def planning_call_limit(mentions, *, stages=1, request=""):
    """Allow dependencies and checks to expand independently of the prose length."""
    mentions = tuple(mentions)
    if request:
        from tech_connector.services.prompt.planning_window_service import request_focuses
        # Stage extraction is a retrieval heuristic. A compound operation can
        # expand into many concrete invocations and independent inspections.
        # This changes neither the reply budget nor an explicit lower host limit.
        focuses = len(request_focuses(request))
        if stages > 1 or focuses > 2:
            # The workflow can span multiple decoder windows. Keep the
            # normal allowance but reserve space for each distinct item.
            return max(64, 2 * max(stages, focuses, len(set(mentions))) + 4)
    return max(2 * len(set(mentions)) + 4, 2 * stages + 4,
               min(64, max(12, 2 * len(mentions) + 4)))


def rank_inventory(tools, query, *, matches_only=False, provider=""):
    """Rank names, labels, fields and positive descriptions without filtering by a guessed verb."""
    tools = list(tools)
    identifiers = set(explicit_tool_names(query, (row.get("name") or row.get("key") for row in tools),
                                          provider=provider))
    folded = {s.rstrip(".").casefold() for s in re.findall(r"[\w.-]+", query)}
    requested = _terms(query)
    # Include abbreviations of qualifying phrases only when supported by
    # the catalog itself (e.g. a level of detail and its LOD fields).
    initials = {a[0] + b[0] + c[0] for a, b, c in re.findall(
        r"\b([a-z]+)\s+(of|by|to)\s+([a-z]+)\b", query.casefold())}
    scored = []
    for item in tools:
        name = str(item.get("name") or item.get("key") or "")
        schema = item.get("inputSchema") or item.get("input_schema") or {}
        fields = schema.get("properties") if isinstance(schema, dict) else None
        anchors = _catalog_terms(name) | _catalog_terms(str(item.get("label") or ""))
        named = requested & anchors
        description = re.split(r"\b(?:excludes?|cannot|does not|unsupported|unavailable|no)\b",
                               str(item.get("description") or "")[:1500], maxsplit=1, flags=re.I)[0]
        described = requested & _catalog_terms(description)
        params = requested & _catalog_terms(" ".join(fields)) if isinstance(fields, dict) else set()
        if hits_acronym := initials & anchors:
            named |= hits_acronym
        hits = named | described | params
        if matches_only and not hits and name not in identifiers and name.casefold() not in folded:
            continue
        # A focused operation outranks incidental matches in longer prose.
        rank = (name not in identifiers, name.casefold() not in folded,
                -(3 * len(named) + 2 * len(params - named) + len(hits - named - params)),
                -len(named), len(anchors - named), name.casefold(), name)
        scored.append((rank, item))
    return [item for _, item in sorted(scored, key=lambda pair: pair[0])]
