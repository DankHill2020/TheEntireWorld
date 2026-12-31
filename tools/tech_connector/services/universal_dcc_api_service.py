"""Fast, progressive disclosure over every addressable DCC API layer.

Typed operations remain the safest fast path.  This resolver deliberately does
not pretend that the curated operation count is the API ceiling: it combines
typed operations, project-indexed wrappers, bundled vendor references, and
live native reflection into a small execution plan that can be validated just
before it runs in the selected host.
"""

from __future__ import annotations

import re
from itertools import combinations
from functools import lru_cache
from typing import Any, Callable, Iterable

from tech_connector.game_engine.integration.dcc_prompt_matching import DCC_NEW_OBJECT_VERBS
from tech_connector.game_engine.integration.dcc_operation_service import (
    is_ring_weight_request,
    dcc_operation_registry, dcc_prompt_to_operation, dcc_request_stages,
    dcc_operation_uncovered_outcomes,
    dcc_request_is_diagnostic,
)
from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS
from tech_connector.services.official_api_reference_service import (
    official_api_index_status,
    search_official_api_references,
)


DEFAULT_STAGE_SUGGESTIONS = 8


HOST_ALIASES = {
    "garden": "tech_connector", "the garden": "tech_connector", "tech connector engine": "tech_connector",
    "max": "3dsmax", "3ds max": "3dsmax", "3dsmax": "3dsmax",
    "substance": "substance_painter", "painter": "substance_painter",
    "motion builder": "motionbuilder", "mobu": "motionbuilder",
}

# Some hosts expose their complete public automation surface through a
# structured non-Python protocol. Keep that distinct from Python reflection so
# coverage reports remain useful rather than equating "not Python" with
# "limited to the curated operation catalog".
STRUCTURED_API_ADAPTERS = {
    "photoshop": {
        "kind": "action_manager_batch_play",
        "entry_point": "document.batch_play",
        "retains_native_objects": False,
    },
}

_STOPWORDS = frozenset({
    "a", "an", "and", "as", "at", "be", "by", "do", "for", "from",
    "i", "in", "into", "it", "make", "my", "of", "on", "or", "our",
    "please", "the", "then", "this", "to", "using", "want", "with",
    "create", "build", "add", "set", "run", "execute", "maya", "blender", "unreal",
    "active", "selected", "current", "original", "keep", "preserve", "without",
    "its", "should", "before", "after", "unexpected", "fix",
})


def normalize_host(host: str) -> str:
    key = " ".join(str(host or "").strip().casefold().split())
    return HOST_ALIASES.get(key, key.replace(" ", "_"))


def _words(value: str) -> tuple[str, ...]:
    expanded = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(value or ""))
    # Native SDK names also put acronyms/single-letter prefixes before a
    # capitalized word: MMatrix, FBModel, UVMap, HDA and AIController.
    expanded = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", expanded)
    result = []
    for token in re.findall(r"[A-Za-z][A-Za-z0-9]*", expanded.casefold().replace("_", " ")):
        # Retrieval only: reimporting may mean replacement or a comparison
        # copy. Offer import tools without prescribing either behavior.
        if token == 'reimport':
            token = 'import'
        if token.endswith(("shes", "ches", "xes", "sses")) and len(token) > 4:
            token = token[:-2]
        elif token.endswith("ies") and len(token) > 4:
            token = token[:-3] + "y"
        elif token.endswith("s") and not token.endswith(("ss", "us")) and len(token) > 4:
            token = token[:-1]
        if len(token) > 1 and token not in _STOPWORDS and token not in result:
            result.append(token)
    return tuple(result)


def _stages(request: str, host: str = "") -> list[str]:
    return dcc_request_stages(request, host=host)


def _authoring_focus(request: str) -> str:
    """Separate prohibitions/preservation for retrieval, never execution."""
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    affirmative=_affirmative_action_prose(request,preserve_literals=True)
    sentences = re.split(r'(?<=[.!?])\s+', affirmative)
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS, protect_dcc_preservation_nouns
    edits = '|'.join(re.escape(verb) for verb in sorted(DCC_CHANGE_REQUEST_VERBS - {'restore'}))
    focused = [sentence for sentence in sentences if not re.match(
        r'\s*(?:keep|preserve|leave|restore)\b', sentence, re.I) or re.search(
            r'\b(?:and|then|also|but)\s+(?:(?:then|also)\s+)?(?:' + edits + r')\b',
            protect_dcc_preservation_nouns(sentence)[0], re.I)]
    return ' '.join(focused).strip() or affirmative.strip() or request


@lru_cache(maxsize=2048)
def _catalog_terms(value: str) -> frozenset[str]:
    return frozenset(_words(value))


def _requested_change(query: str) -> frozenset[str]:
    """A specific leading change verb must have evidence in a proposed edit.
    Generic creation/editing verbs can be realized by many different tools.
    """
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
    words = re.findall(r"[a-z]+", query.casefold())
    for word in words:
        if word in {"inspect", "scan", "list", "read", "show", "check", "find", "validate"}:
            break
        if word in DCC_CHANGE_REQUEST_VERBS:
            if word in {"make", "create", "build", "apply", "fix", "change", "modify", "set", "add", "update", "repair"}:
                break
            for group in ({"duplicate","copy","clone"}, {"remove","delete"}, {"bind","skin"}, {"attach","parent"}):
                if word in group:
                    return frozenset(group)
            return frozenset({word})
    return frozenset()


def observation_fragments(text):
    """Retain every command. Candidate ranking owns the retrieval budget."""
    from .prompt.request_evidence import split_instructions
    return list(split_instructions(text,
        r"(?:[?.!;,]\s+|\s+(?:and then|and|then)\s+)(?=(?:list|count|show|inspect|check|tell|find|identify|trace|compare|scan|explain)\b)"))


def rank_observation_candidates(rows, query, limit=2):
    return _rank_rows(rows, _authoring_focus(query), ("key", "label", "description"), limit)


def _rank_rows(rows: Iterable[dict[str, Any]], query: str, fields: tuple[str, ...], limit: int) -> list[dict[str, Any]]:
    terms = set(_words(query))
    typed = fields[0] == "key"
    # Distinguish the thing being operated on from the action. A shared verb
    # alone cannot establish that e.g. a tool even accepts the requested type.
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
    actions = DCC_CHANGE_REQUEST_VERBS | {"read", "show", "get", "list", "inspect", "check", "scan",
        "validate", "verify", "compare", "preview", "find", "query", "use", "return", "only", "all", "view"}
    # Discourse and order words qualify a request. They are not evidence
    # that its subject belongs to an operation's domain.
    ordering = {"first", "next", "last", "finally", "also", "every", "each", "once", "again",
                "should", "must", "need", "require", "include", "their", "these", "those", "just"}
    subjects = terms - actions - ordering
    # Retain adjacent phrases including scope qualifiers discarded as
    # stopwords in unigram ranking (e.g. "current" or "selected").
    tokens = re.findall(r"[a-z0-9]+", query.casefold())[:128]
    phrases = {" " + a + " " + b + " " for a, b in zip(tokens, tokens[1:])
               if b in subjects and a not in {"a","an","the","my","our","your","with","and","or","for","to","on","in"}}
    change = _requested_change(query) if typed else frozenset()
    ranked: list[tuple[int, str, dict[str, Any]]] = []
    for row in rows:
        primary = str(row.get(fields[0]) or "").casefold()
        primary_terms = _catalog_terms(str(row.get(fields[0]) or ""))
        description = " ".join(str(row.get(field) or "") for field in fields)
        if typed:
            # Limitations are useful to the planner but are negative evidence
            # for ranking an operation (e.g. "Excludes drivers").
            description = re.sub(r"\b(?:excludes?|does not support|cannot|not supported)\b[^.]*",
                                 "", description, flags=re.I)
        haystack_terms = _catalog_terms(description) if len(description) <= 1500 else set(_words(description))
        if typed and subjects and primary not in query.casefold() and not subjects & haystack_terms:
            continue
        score = sum((7 if term in primary_terms else 2) for term in terms if term in haystack_terms)
        if terms and score <= 0:
            continue
        if typed:
            anchors = primary_terms | _catalog_terms(str(row.get("label") or ""))
            # Prefer a direct object match over a long description mentioning
            # many incidental words. Unanchored actions remain discoverable
            # through explicit identifiers or the wider native catalog.
            if row.get("mutates_project") and primary not in query.casefold():
                if subjects and change and not change.intersection(haystack_terms):
                    continue
                if subjects and terms & anchors and not (terms & anchors) - actions:
                    continue
            contract = row.get("invocation_contract") or {}
            if contract.get("list_filter") and re.search(r"\b(?:list|count|show)\b", query, re.I):
                aliases = contract.get("value_aliases", {}).get(contract["list_filter"], {})
                if any(re.search(r"\b"+re.escape(alias)+r"\b", query, re.I)
                       for group in aliases.values() for alias in group):
                    score += 25
            # Required input names are direct evidence of applicability.
            # Prefer an inspector accepting the requested object to one
            # needing a different object or many unrelated prerequisites.
            required = row.get("required") or []
            if not row.get("mutates_project") and primary not in query.casefold():
                if phrases:
                    normalized = " " + re.sub(r"[^a-z0-9]+", " ", description.casefold()) + " "
                    score += 14 * min(3, sum(phrase in normalized for phrase in phrases))
                inputs = [_catalog_terms(name) - {"name", "id", "path"} for name in required]
                score += 12 * len(subjects & set().union(*inputs))
                score -= 5 * sum(bool(field and not field & subjects) for field in inputs)
            score += 11 * len(subjects & anchors)
            if subjects & anchors and terms & actions & anchors:
                score += 9
            if primary and primary in query.casefold():
                score += 100
        ranked.append((score, primary, dict(row)))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [row for _score, _primary, row in ranked[: max(1, int(limit))]]


@lru_cache(maxsize=4096)
def _official_candidate_rows(host: str, stage: str, limit: int) -> tuple[dict[str, Any], ...]:
    # Vendor indexes contain API names, not prose.  Merge focused token searches
    # so a natural-language request can still discover relevant members.
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    # Constraint prose must remain in the request, but need not outrank the
    # operation being sought (e.g. preserving weights is not weight painting).
    focus = _authoring_focus(stage)
    terms = list(_words(focus))[:12]
    # Discovery aliases translate common user vocabulary to vendor naming;
    # these are retrieval hints, never permission or an executable route.
    aliases = {'swap': 'flip', 'reversed': 'flip', 'rename': 'name', 'naming': 'name',
               'key': 'keyframe', 'bone': 'armature'} if host == 'blender' else {}
    if host=='unreal' and re.search(r'\bstatic[- ]meshes?\b|\bstatic[- ]mesh\b',focus,re.I):
        aliases = {'static':'StaticMeshEditorSubsystem', 'lod':'set_lods', 'screen':'set_lod_screen_sizes'}
    expanded = list(dict.fromkeys([*terms, *(aliases[t] for t in terms if t in aliases)]))
    alias_terms = list(dict.fromkeys(aliases[t] for t in terms if t in aliases))
    pairs = list(combinations(alias_terms, 2)) + list(combinations(expanded, 2))
    searches = [focus, *expanded, *(' '.join(pair) for pair in pairs)]
    for query in list(dict.fromkeys(searches))[:64]:
        payload = search_official_api_references(str(query), host=host, limit=max(8, limit * 3))
        for row in payload.get("results") or []:
            merged[(str(row.get("name")), str(row.get("version")))] = dict(row)
    return tuple(_rank_rows(merged.values(), ' '.join(expanded), ("name", "family", "version"), limit))


def _official_candidates(host: str, stage: str, limit: int) -> list[dict[str, Any]]:
    # Return fresh rows so callers can enrich a plan without mutating the
    # shared discovery cache used by retries and repair passes.
    return [dict(row) for row in _official_candidate_rows(host, stage, limit)]


def typed_operation_descriptors(host: str) -> list[dict[str, Any]]:
    """The one descriptor shape used by retrieval and contextual toolboxes."""
    from tech_connector.services.dcc_argument_schema_service import operation_argument_schema
    from tech_connector.services.result_contracts import result_contract

    return [
        {"key": key, "label": str(getattr(operation, "label", key)),
         "description": str(getattr(operation, "description", "")),
         "required": list(getattr(operation, "required", ()) or ()), "optional": dict(getattr(operation, "optional", {}) or {}),
         "mutates_project": bool(getattr(operation, "mutates_project", False)), "idempotent": bool(getattr(operation, "idempotent", False)),
         'context_read_safe': bool(getattr(operation, 'context_read_safe', False)),
         **({"inspection": operation.inspection} if getattr(operation, "inspection", {}) else {}),
         **({'preview': dict(operation.preview)} if getattr(operation, 'preview', {}) else {}),
         **({'invocation_contract': dict(operation.invocation_contract)} if getattr(operation, 'invocation_contract', {}) else {}),
         **({"literal_planning": operation.literal_planning} if getattr(operation, "literal_planning", {}) else {}),
         "input_schema": operation_argument_schema(operation), **result_contract(operation),
         "execution_mode": getattr(operation, "execution_mode", "host_native"),
         **({"delegation": dict(operation.delegation)} if getattr(operation, "delegation", {}) else {}),
         **({'script_globals': list(operation.script_globals)} if getattr(operation, 'script_globals', None) is not None else {}),
         **({'script_global_modules': dict(operation.script_global_modules)} if getattr(operation, 'script_global_modules', {}) else {})}
        for key, operation in dcc_operation_registry(normalize_host(host)).items()]


def _explicit_operation_reference(operation: dict[str, Any] | None, request: str) -> bool:
    """Only a declared catalog reference establishes the intended single tool.

    Lexical ranking discovers useful building blocks. It cannot establish that
    one of them implements a natural-language production workflow.
    """
    if not operation:return False
    compact=' '+re.sub(r'[^a-z0-9]+',' ',request.casefold()).strip()+' '
    return any(' '+surface+' ' in compact for field in ('key','label','description')
        for surface in [re.sub(r'[^a-z0-9]+',' ',str(operation.get(field) or '').casefold()).strip()] if surface)


def _additional_changes(request, operation):
    """Spot coordinated commands with no corresponding contract vocabulary.

    This only opens composition and discovery. Never infer that the absence
    of lexical gaps proves a candidate implements the request.
    """
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
    if not operation:
        return []
    words = set(re.findall(r"[a-z]+", " ".join([
        operation["key"], operation.get("label", ""), *operation.get("required", []),
        *(operation.get("optional") or {})]).casefold()))
    commands = DCC_CHANGE_REQUEST_VERBS | {"compile", "group", "expose", "wire", "put", "link", "instance"}
    extra = []
    prose = _affirmative_action_prose(request)
    # A comma after an address ("In <application>, ...") precedes
    # the main instruction, not a second goal.
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_primary_verb
    primary = dcc_request_primary_verb(prose)
    start = re.search(r"\b" + re.escape(primary) + r"\b", prose, re.I) if primary else None
    parts = re.split(r"[,;.!?]\s+|\s+(?:and|then|also)\s+", prose[start.start():] if start else prose, flags=re.I)
    for part in parts[1:]:
        verb = re.match(r"(?:(?:and|then|also|please)\s+)*([a-z]+)\s+\S", part, re.I)
        if verb and verb[1].casefold() in commands - words:
            extra.append("check_additional_action:" + verb[1].casefold())
    return list(dict.fromkeys(extra))


def _workflow_contract_matches(request, rows):
    """Keep explicit actions from secondary clauses available for composition.

    Match source/destination roles and simple verb/object contracts. Never
    choose values, authorize a write, or turn a retrieval hint into a plan.
    """
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    text = _affirmative_action_prose(request, preserve_literals=True)
    prior = set()
    found = []
    for clause in re.split(r"[.!?;]\s+|\s+(?:then|also)\s+", text, flags=re.I)[:32]:
        paths = re.findall(r"(?<!\w)/[\w.-]+/[\w./-]+", clause)
        terms = set(_words(re.sub(r"(?<!\w)/[\w.-]+/[\w./-]+", "", clause)))
        if not terms:
            continue
        related = terms | prior if re.search(r"\b(?:it|them|both|each)\b", clause, re.I) else terms
        copying = bool(terms & {"duplicate", "copy", "clone"})
        for row in rows:
            domain, _, verb = row["key"].rpartition(".")
            if copying and verb in {"duplicate", "clone", "copy"}:
                fields = set(row.get("required") or ())
                if len(set(paths)) >= 2 and "destination_path" in fields and any(
                        field.endswith("_path") and field != "destination_path" for field in fields):
                    found.append(row["key"])
            if verb not in terms or "_" in verb or not domain:
                continue
            if set(_catalog_terms(domain)) & related and (
                    row.get("mutates_project") or verb in {"inspect", "validate", "list", "describe"}):
                found.append(row["key"])
        prior = terms
    return list(dict.fromkeys(found))[:6]


def _linked_contracts(rows, stages, existing, exclusions, *, limit=None, assemblies=()):
    """Expose one hop of explicitly declared companions without authorizing any call.

    Only a retrieved primary contract can introduce companions, never a
    free-form model/tool response or a weak incidental search neighbour.
    Resolve keys against this host's authoritative, filtered registry.
    """
    index = {r["key"]:r for r in rows if r["key"] not in exclusions}
    seeds = [*assemblies, *(stage.get("candidate") for stage in stages), *existing]
    linked = {}
    for key in dict.fromkeys(seeds):
        op = index.get(key)
        if not op or not op.get("mutates_project"):
            continue
        contract = op.get("invocation_contract") or {}
        related = contract.get("related_operations", ())
        if not isinstance(related, (tuple, list)):
            continue
        if key in assemblies:
            companions = contract.get("assembly", {}).get("related_operations", ())
            if isinstance(companions, (tuple, list)):
                related = [*companions, *related]
        for name in related:
            if not isinstance(name, str) or name in existing or name == key:
                continue
            if name in index and not name.startswith(("script.", "native_api.")):
                linked[name] = index[name]
            if limit is not None and len(linked) >= limit:
                return linked
    return linked


_CREATE_ACTIONS = DCC_NEW_OBJECT_VERBS | frozenset({
    "construct", "instantiate", "assemble", "add", "author", "place", "put",
})


def _creation_clauses(request, *, keep_parts=False):
    """Yield affirmative creation instructions for retrieval, never for binding arguments."""
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_primary_verb

    text = _affirmative_action_prose(request)
    # A destination's folder names describe its identity, not additional edits.
    # A leading destination is an address, not the first instruction.
    text = re.sub(r"(?:^|(?<=[.!?;]))\s*(?:in|under|inside)\s+/[\w.-]+/[\w./-]+\s+", "", text, flags=re.I)
    text = re.sub(r"(?<!\w)/[\w.-]+/[\w./-]+", " ", text)
    boundary = r"[,;.!?]\s+|\s+(?:and|then|also)\s+"
    if keep_parts:
        # Preserve coordinated nouns belonging to one owner, not later actions.
        from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
        verbs = _CREATE_ACTIONS | DCC_CHANGE_REQUEST_VERBS | {"inspect", "check", "read", "show", "verify"}
        boundary = r"[;.!?]\s+|\s+(?:then|also)\s+|(?:,\s+|\s+and\s+)(?=(?:" + "|".join(sorted(verbs)) + r")\b)"
    for clause in re.split(boundary, text, flags=re.I)[:32]:
        verb = dcc_request_primary_verb(clause)
        if (verb in _CREATE_ACTIONS or (verb == "set" and re.search(r"\bset\s+up\b", clause, re.I))
                or (verb == "give" and re.search(r"\bgive\s+me\b", clause, re.I))):
            if not dcc_request_is_diagnostic(clause):
                yield clause


def _assembly_authors(request, rows):
    """Offer a provider's owner and part contracts only for a new composite.

    Product names, source assets and incidental description words are not
    evidence of ownership. A retrieval hint never supplies an argument or
    implies that any of these tools fully implements the requested behavior.
    """
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_primary_verb

    providers = [(row["key"], assembly) for row in rows if row.get("mutates_project")
                 and isinstance(assembly := (row.get("invocation_contract") or {}).get("assembly"), dict)]
    if not providers or dcc_request_is_diagnostic(request):
        return []

    def mentions(text, names):
        words = " " + " ".join(_words(text)) + " "
        return isinstance(names, (list, tuple)) and any(
            isinstance(name, str) and (tokens := _words(name))
            and " " + " ".join(tokens) + " " in words for name in names)

    found = []
    for clause in _creation_clauses(request, keep_parts=True):
        clause = re.split(r"\b(?:without|except|instead|existing|selected|from|using|via|onto|for|not|no)\b",
                          clause, maxsplit=1, flags=re.I)[0]
        pieces = re.split(r"\b(?:with|containing|including|composed of|made of)\b", clause, maxsplit=1, flags=re.I)
        # An explicit construction verb can identify a capability even
        # when the user describes the pieces in a later sentence.
        verb = dcc_request_primary_verb(clause)
        for key, assembly in providers:
            if verb in assembly.get("authoring_verbs", ()):
                found.append(key)
        if len(pieces) != 2:
            continue
        owner, parts = (re.split(r"\b(?:called|named|under)\b", piece, maxsplit=1, flags=re.I)[0]
                        for piece in pieces)
        if not _words(owner) or not _words(parts):
            continue
        for key, assembly in providers:
            if mentions(owner, assembly.get("other_subjects")):
                continue
            custom = assembly.get("accepts_custom_objects") and verb in DCC_NEW_OBJECT_VERBS
            if (mentions(parts, assembly.get("part_subjects")) or
                    ((custom or mentions(owner, assembly.get("authoring_subjects")))
                     and re.search(r",|\band\b", parts, re.I))):
                found.append(key)
    return list(dict.fromkeys(found))[:3]


def _constructor_evidence(request, rows, limit=3):
    """Offer relevant constructors by their declared parameters and subject.

    A workflow can name a product by format or units without naming the
    method. Only retrieve descriptors. Bind no arguments or required steps.
    """
    from collections import Counter
    generic = {"file","new","asset","create","add","name","folder","build","object","value",
               "make","give","project","engine","editor","game","type","property","use","set",
               "save","existing","named","called","each","first","last","native","editable","default","can","path","key","id","an","and",
               "with","for","into","of","to","the","or","at","it","read","before","after","is","me","up"}
    # Never add hits from separate requests, e.g. an object's property plus
    # words in a later readback instruction, to manufacture a strong match.
    queries = [terms for clause in _creation_clauses(request)
               if len(terms := set(_words(clause)) - generic - _CREATE_ACTIONS) >= 2]
    if not queries:
        return []
    rows_by_key = {}
    frequencies = Counter()
    for op in rows:
        key = op["key"]
        if not op["mutates_project"] or not re.search(r"(?:^|\.)create(?:_|$)", key):
            continue
        # Omit negative scope notes. A withheld capability is not an alias.
        desc = re.split(r"\b(?:excludes?|cannot|does not|unsupported|unavailable)\b",
                        str(op.get("description") or ""), maxsplit=1, flags=re.I)[0][:420]
        fields = " ".join((op.get("input_schema") or {}).get("properties", {}))
        terms = (_catalog_terms(key) | _catalog_terms(fields)) - generic
        words = terms | (_catalog_terms(desc) - generic)
        rows_by_key[key] = (terms, words)
        frequencies.update(words)
    scores = {}
    for key, (terms, words) in rows_by_key.items():
        for query in queries:
            hits = query & words
            if len(hits) < 2:
                continue
            specific = {word for word in hits if frequencies[word] <= max(2, len(rows_by_key)//10)}
            # Descriptions may reinforce an operation/field match, but a
            # single incidental parameter plus free prose is insufficient.
            if not specific or (not hits & (_catalog_terms(key) - generic)
                                and len(specific & terms) < 2):
                continue
            score = sum((2 if term in terms else 1) / frequencies[term] for term in sorted(hits))
            if score >= 0.85:
                scores[key] = max(scores.get(key, 0), score)
    ranked = [(-score, key) for key, score in scores.items()]
    return [key for score,key in sorted(ranked)[:limit] if score <= min(ranked)[0] * 0.45]


def _product_configuration(row, terms):
    """Offer a declared setting when a new product is described by that setting.

    A setting must be named by the operation AND the matching inflection
    documented by its provider. Incidental nouns in prose and fuzzy matches
    are insufficient. Never infer target IDs, method arguments or coverage.
    """
    action = row["key"].rpartition(".")[2]
    if not action.startswith("configure_"):
        return False
    setting = action.rsplit("_", 1)[-1]
    if len(setting) < 7 or not setting.endswith("ion"):
        return False
    adjective = setting[:-3] + "ed"
    return adjective in terms and adjective in _catalog_terms(row.get("description") or "")


def _placement_components(request, rows):
    """Find a spatial constructor from its real transform schema.

    Placement briefs often give the layout first, followed by dimensions
    and primitive choices in separate sentences. No type, unit, origin,
    quantity or target is inferred here. This only offers a writer.
    """
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    text = _affirmative_action_prose(request)
    layout = re.search(r"\b(?:lay\s+out|block\s+out|populate|arrange|distribute)\b", text, re.I)
    if not layout:
        return []
    region = text[layout.end():]
    if re.search(r"\b(?:selected|existing|current selection|without creating|do not create)\b",
                 region.split(".", 1)[0], re.I):
        return []
    if not re.search(r"\b(?:scale[ds]?|positions?|locations?|transforms?|dimensions?|"
                     r"cent(?:er|re)[ds]?|spac(?:ed|ing)|units?|met(?:ers?|res?)|cm|mm)\b", region, re.I):
        return []
    result = []
    for row in rows:
        if not row.get("mutates_project") or not row["key"].rpartition(".")[2].startswith(("place_", "create_")):
            continue
        fields = (row.get("input_schema") or {}).get("properties") or {}
        if not isinstance(fields, dict) or "scale" not in fields:
            continue
        placements = [fields] + [f["items"].get("properties") for f in fields.values()
                                 if isinstance(f, dict) and f.get("type") == "array"
                                 and isinstance(f.get("items"), dict)]
        if any(isinstance(props, dict) and "location" in props for props in placements):
            result.append(row["key"])
    return result[:3]


def _authoring_components(request, rows):
    """Find exact creation subjects inside a larger workflow. Retrieval only.

    Never promote a match to full coverage. An operation's namespace can be
    the subject (prefab.create) or just a category (scene.create_node).
    """
    candidates = []
    for clause in _creation_clauses(request):
        # A referenced source or existing target is not a creation subject.
        subject = re.split(r"\b(?:from|using|via|named|called|onto|under|on|for|without|instead|except)\b", clause, maxsplit=1, flags=re.I)[0]
        terms = set(_words(subject))
        # Some operations are factories. Their actual products are choices
        # (a primitive, a template, etc.) rather than words in the method name.
        # Match only declared subjects in this instruction, never a free-text
        # description. A match offers a contract but binds no parameter.
        product_text = re.split(r"\b(?:from|using|via|named|called|under|for|without|instead|except|existing|selected)\b",
                                clause, maxsplit=1, flags=re.I)[0]
        product_words = " " + " ".join(_words(product_text)) + " "
        modifiers = _catalog_terms(re.sub(
            r"\b(?:non[- ]|not\s+|un-)\w+|\b[\w]+_[\w]+\b", " ", product_text, flags=re.I))
        for row in rows:
            if not row.get("mutates_project"):
                continue
            if _product_configuration(row, modifiers):
                candidates.append(row["key"])
                continue
            declared = (row.get("invocation_contract") or {}).get("authoring_subjects", ())
            if isinstance(declared, (list, tuple)) and any(
                    isinstance(item, str) and (words := _words(item))
                    and " " + " ".join(words) + " " in product_words for item in declared):
                candidates.append(row["key"])
                continue
            family, _, action = row["key"].rpartition(".")
            verb, _, product = action.partition("_")
            if verb not in {"create", "author", "add"}:
                continue
            if not product:
                nouns = _catalog_terms(family)
            else:
                # A declared source format is a prerequisite to validate,
                # never a reason to fabricate a file or bind a destination.
                nouns = _catalog_terms(product.partition("_from_")[0])
            # A producer can have a technical suffix that is absent from natural
            # language. Drop it for retrieval only if the registry supplies a
            # typed output family. Never infer a required call or name this way.
            if (row.get("invocation_contract") or {}).get("produces_asset_domain"):
                nouns = nouns - {"system", "definition", "document"}
            # The shared tokenizer preserves four-letter words (e.g. cuts).
            if (nouns - {"object", "asset", "project", "file", "scene", "from"}
                    and all(noun in terms or (len(noun) == 4 and noun.endswith("s") and not noun.endswith(("ss","us"))
                                               and noun[:-1] in terms) for noun in nouns)):
                candidates.append(row["key"])
    return list(dict.fromkeys(candidates))[:6]


def development_stage_resolution(host, objective, tools, *, discovery=None):
    """Keep stage contracts through projection. Discovery suggests, it never authorizes.

    Supply no discovery for scoped reads and creation-only destinations.
    In an authoring stage retain the host's actual indexed wrappers and
    native references alongside the registry's linked workflow contracts.
    """
    stages = [dict(stage) for stage in (discovery or {}).get("stages", ())]
    if not stages:
        stages = [{"request": objective, "typed_candidates": list(tools)}]
    first = stages[0]
    operations = {row["key"]: row for row in first.get("workflow_operations", ())}
    operations.update((row["key"], row) for row in tools)
    first["workflow_operations"] = list(operations.values())
    result = {**(discovery or {}), "schema": "tech_connector.universal_dcc_api_resolution.v1",
              "host": host, "stages": stages}
    if "coverage" in result:
        result["coverage"] = {**result["coverage"], "suggested_operation_count": _suggested_count(stages)}
    return result


def _suggested_count(stages):
    return len({row["key"] for stage in stages
                for group in ("typed_candidates", "workflow_operations") for row in stage.get(group, ())})


def resolve_universal_api_request(
    host: str,
    request: str,
    *,
    indexed_tools: Iterable[dict[str, Any]] | Callable[[], Iterable[dict[str, Any]]] = (),
    limit_per_stage: int = DEFAULT_STAGE_SUGGESTIONS,
    progressive: bool = False,
) -> dict[str, Any]:
    """Resolve prose against all API layers without requiring a live host.

    The result is a validation plan, not an automatic mutation.  Live schema
    inspection and user approval remain mandatory before execution.
    """
    host_key = normalize_host(host)
    authoring_request = _authoring_focus(request)
    limit = max(1, min(int(limit_per_stage), 25))
    typed_rows = typed_operation_descriptors(host_key)
    registered_count = len(typed_rows)
    editor_families = set()
    if host_key == 'tech_connector':
        from tech_connector.services.engine_editor_operation_service import named_creation_requirements
        named = {row['operation'] for row in named_creation_requirements(request)}
        editor_families = {family for row in typed_rows if row['key'] in named
                           for family in row.get('invocation_contract', {}).get('editor_capability_groups', [])}
    storage_only = (host_key == 'tech_connector' and re.search(r'\binventory\b', authoring_request, re.I)
                    and re.search(r'\bstack\w*\b|\bpickup\w*\b', authoring_request, re.I)
                    and not re.search(r'\bequip\w*\b|\bheld\b|\b(?:quick|ability|hand)\s+slots?\b', authoring_request, re.I))
    storage_exclusions = {'editor.assign_inventory_slot','editor.clear_inventory_slot','editor.swap_inventory_slots'} if storage_only else set()
    if storage_only and not re.search(r'\b(?:run|execute|simulate|test|playtest)\b', authoring_request, re.I):
        storage_exclusions.add('editor.execute_gameplay_system_asset')
    storage_exclusions = {key for key in storage_exclusions if key not in request.casefold()}
    if editor_families and not re.search(r'\b(?:cook|package|compile|ship)\b', authoring_request, re.I):
        storage_exclusions.update(row['key'] for row in typed_rows if row['key'].startswith('editor.cook_')
                                  and row['key'] not in request.casefold())
    request_stages = _stages(request, host_key)
    # Preserve candidates for every clause even when another clause's export
    # path or vocabulary dominates the whole-request ranking. These remain
    # discovery hints; the model still owns composition and argument choices.
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_observation_candidate
    # A comma list can be one language stage with many distinct operations.
    # Preserve exact names from this host independently of recommendation
    # limits. They are options, never a step, binding or permission.
    from tech_connector.services.tool_retrieval_service import explicit_tool_names
    named_contracts = set(explicit_tool_names(request, (
        op["key"] for op in typed_rows if op.get("execution_mode") == "host_native"
        and not op["key"].startswith(("script.", "native_api."))), provider=host_key))
    stage_toolbox = set(named_contracts)
    authoring_components = set()
    assemblies = []
    if not dcc_request_is_diagnostic(request):
        stage_toolbox.update(_workflow_contract_matches(request, typed_rows))
        stage_toolbox.update(set(_constructor_evidence(request, typed_rows)) - storage_exclusions)
        authoring_components = set(_authoring_components(request, typed_rows)) - storage_exclusions
        assemblies = [key for key in _assembly_authors(request, typed_rows) if key not in storage_exclusions]
        authoring_components.update(assemblies)
        authoring_components.update(set(_placement_components(request, typed_rows)) - storage_exclusions)
        stage_toolbox.update(authoring_components)
        if host_key == "tech_connector":
            stage_toolbox.update(named)
            # Constructors can be named by their subject without the generic
            # suffix "definition". Keep these as options even when the last
            # follow-up dominates stage ranking.
            for clause in re.split(r"[.!?;]\s+", authoring_request)[:32]:
                if not re.search(r"\b(?:add|create|make|build|generate|construct|set up)\b", clause, re.I):
                    continue
                terms = set(_words(clause))
                stage_toolbox.update(row["key"] for row in typed_rows
                    if row["key"].startswith("editor.create_") and row["key"].endswith("_definition")
                    and (nouns := set(_words(row["key"].removeprefix("editor.create_").removesuffix("_definition")))) and nouns <= terms)
    # Cover coordinated reads independently so a single repeated noun cannot
    # monopolize the budget. Only use these fragments for retrieval.
    observations = observation_fragments(authoring_request)
    if len(observations) > 1:
        readers = [op for op in typed_rows if not op["mutates_project"] and dcc_observation_candidate(op["key"])]
        for part in dict.fromkeys(observations):
            if re.match(r"^(?:list|count|show|inspect|check|tell|find|identify|trace)\b", part, re.I):
                stage_toolbox.update(op["key"] for op in rank_observation_candidates(readers, part))
    indexed_rows = None if callable(indexed_tools) else list(indexed_tools)
    plans = []
    static_lod_only = bool(host_key=='unreal' and re.search(r'\bLODs?\b',request,re.I)
        and re.search(r'\bstatic[- ]mesh(?:es)?\b',request,re.I)
        and not re.search(r'\bskeletal[- ]mesh(?:es)?\b|\bskeletons?\b',request,re.I))
    if static_lod_only:
        typed_rows = [row for row in typed_rows if row['key'] in named_contracts or row['key'] not in {
            'skeletal.configure_distance_lods','skeletal.inspect_lods'}]
    if (host_key=='blender' and re.search(r'\bshape[- ]keys?\b',authoring_request,re.I)
            and not re.search(r'\bkeyframes?\b|\b(?:insert|add|set)\s+keys?\b|\banimat(?:e|ing)\b',authoring_request,re.I)):
        # Geometry in a mesh shape key is not an animation-key insertion task.
        typed_rows=[row for row in typed_rows if row['key'] in named_contracts or row['key'] not in {'animation.set_key','animation.inspect_key'}]
    # A gameplay function has both a declaration and a body. Do not discard
    # implementation or readback contracts because the user omitted a type.
    function_request = bool(re.search(
        r"\b(?:(?:game|gameplay|blueprint|boolean|bool)\s+functions?|functions?\s+(?:named|called)|predicates?)\b",
        authoring_request, re.I))
    blueprint_edit = host_key == "unreal" and (function_request or bool(re.search(
        r"\b(?:blueprints?|BP_\w+|BPC_\w+|ABP_\w+)\b", request, re.I))) and bool(re.search(
        r"\b(?:add|create|build|make|edit|change|improve|modify|implement|fix|refactor|extend|wire|rewire|ensure|prevent|stop|disable|enable|gate|allow|limit|require)\b", request, re.I))
    blueprint_toolbox = {"blueprint.create_from_template", "blueprint.development_context", "blueprint.add_function", "blueprint.create_variable",
                         "blueprint.apply_graph_spec", "blueprint.search_node_actions", "blueprint.describe_node_action",
                         "blueprint.evaluate_boolean_gate", "blueprint.set_boolean_expression"}
    if re.search(r'\b(?:StaticMeshComponent|SkeletalMeshComponent|SceneComponent|ActorComponent|components?)\b',request,re.I):
        blueprint_toolbox.add('blueprint.add_component')
    blueprint_creation = blueprint_edit and bool(re.search(
        r"\b(?:create|build|make)\s+(?:an?\s+)?(?:new\s+)?(?:Actor\s+|Character\s+)?Blueprint\b", request, re.I))
    creation_only = blueprint_creation and not re.search(r"\b(?:functions?|variables?|graphs?|nodes?|pins?|events?|logic|abilities)\b", request, re.I)
    if creation_only:
        blueprint_toolbox = {"blueprint.create_from_template", "blueprint.development_context"}
    if host_key == "tech_connector" and function_request and not dcc_request_is_diagnostic(request):
        # A declaration, its implementation and its reader must survive together.
        stage_toolbox.update(row["key"] for row in typed_rows
                             if "gameplay function" in row.get("invocation_contract", {}).get("authoring_subjects", ()))
    if blueprint_edit and (function_request or re.search(r"\b(?:compile|recompile)\b", authoring_request, re.I)):
        blueprint_toolbox.update({"blueprint.compile", "blueprint.get_compile_errors"})
    if blueprint_edit and re.search(r"\bvariables?\b", authoring_request, re.I) and not (
            blueprint_creation or re.search(r"\b(?:functions?|graphs?|nodes?|pins?|expressions?|logic|wire|connect|events?|gates?)\b",
                                            authoring_request, re.I)):
        blueprint_toolbox &= {"blueprint.create_variable", "blueprint.development_context", "blueprint.compile",
                              "blueprint.get_compile_errors"}
        blueprint_toolbox.add("blueprint.inspect_variable")
    if blueprint_creation and re.search(r"\b(?:with|containing|include|add)\b", authoring_request, re.I):
        blueprint_toolbox.add("blueprint.add_component")
    if blueprint_edit and re.search(r"\b(?:expose|instance[- ]editable)\b", authoring_request, re.I):
        blueprint_toolbox.add("blueprint.create_variable")
    spline_toolbox = {'blueprint.create_spline_sweep','blueprint.inspect_spline_sweep'} if (
        host_key == 'unreal' and re.search(r'\bsplines?\b',authoring_request,re.I)) else set()
    blueprint_toolbox |= spline_toolbox
    context_toolbox = {"scene.development_context"}
    if (host_key == 'unreal' and re.search(r'\b(?:sequencer|level sequence|cinematic)\b', request, re.I)
            and re.search(r'\b(?:capsule|root motion|gameplay|handoff|swap root bone)\b', request, re.I)):
        context_toolbox.update({'sequencer.inspect_character_handoff', 'sequencer.preview_character_handoff',
                                'sequencer.apply_character_handoff','sequencer.inspect_character_handoff_result'})
    if host_key=='blender' and 'edge' in request.lower() and any(word in request.lower() for word in ('attribute','tag')):
        context_toolbox.add('modeling.inspect_mesh')
    # Dependency troubleshooting needs its actual reader even when no write
    # verb ranks that reader. Preservation clauses are useful inspection
    # context too; offering a read grants no mutation or repair authority.
    dependency_toolbox={'scene.inspect_dependencies'} if (
        host_key=='blender' and re.search(
            r'\b(?:IK|inverse[- ]kinematics|constraints?|shrinkwrap|dependenc(?:y|ies)|parenting)\b'
            r'|\bBoolean\s+(?:modifier|cutter)\b',request,re.I)) else set()
    shape_key_toolbox={'rigging.preview_shape_key_propagation','rigging.propagate_shape_key_basis'} if (
        host_key=='blender' and re.search(r'\bshape[- ]keys?\b',authoring_request,re.I)) else set()
    lod_toolbox={'skeletal.configure_distance_lods','skeletal.inspect_lods','physics.list_bodies','physics.list_constraints'} if (
        host_key=='unreal' and re.search(r'\bLODs?\b',request,re.I) and not static_lod_only) else set()
    if static_lod_only:
        lod_toolbox={'assets.preview_static_mesh_lods','assets.configure_static_mesh_lods'}
    material_toolbox = {"material.create", "material.assign", "material.set_color", "material.inspect"} if (
        host_key == "blender" and re.search(r"\b(?:materials?|shaders?|colou?r)\b", request, re.I)) else set()
    if (re.search(r'\bprocedural\s+wall\b',request,re.I)
            and not re.search(r'\bcolou?r\b|\b(?:create|assign|apply|change|edit|set)\b[^.!?]{0,70}\b(?:material|shader)\b',request,re.I)):
        # A wall's native inspector checks its generated surface. "Material
        # style" is not an additional material asset named "style".
        material_toolbox = set()
    if host_key == 'blender' and re.search(r'\b(?:textures?|materials?|UVs?|tiling)\b',request,re.I) and re.search(
            r'\b(?:physical|metric|real[- ]world)\b|\d\s*(?:cm|mm|meters?|metres?|centimeters?|centimetres?|inches)\b',request,re.I):
        material_toolbox.update({'material.preview_metric_uv', 'material.preview_metric_panels', 'material.apply_metric_panels', 'material.inspect_metric_panels'})
    animation_toolbox = {"animation.set_key", "animation.inspect_key"} if (
        host_key == "blender" and re.search(r"\b(?:keyframes?|(?:insert|add|set)\s+keys?|key\s+at\s+frame|animate|pose\s+bones?|Euler\s+rotation)\b", authoring_request, re.I)) else set()
    if (host_key == 'blender' and re.search(r'\b(?:visibility|hide_viewport|hide_render)\b', request, re.I)
            and re.search(r'\b(?:timeline|frame|keys?|keyframes?|animat\w*)\b', request, re.I)):
        animation_toolbox.update({'animation.preview_visibility_keys','animation.apply_visibility_keys',
                                  'animation.inspect_visibility_keys'})
    if (host_key == 'maya' and (re.search(r'\breferenc(?:e|es|ed)\b', request, re.I)
            or re.search(r'\b[A-Za-z_][A-Za-z0-9_:]*RN\b', request))
            and re.search(r'\b(?:swap\w*|replac\w*|high[- ]res\w*|low[- ]res\w*|compatib\w*)\b', request, re.I)):
        animation_toolbox.update({'scene.inspect_reference_swap_inputs','scene.preview_reference_swap',
                                  'scene.apply_reference_swap','scene.inspect_reference_swap_result'})
    if (host_key=='maya' and dcc_prompt_to_operation(host_key,authoring_request,require_complete_outcome=False)
            =='animation.merge_reference_fbx'):
        animation_toolbox |= {'animation.preview_reference_fbx','animation.merge_reference_fbx'}
    if host_key=='blender' and dcc_prompt_to_operation(host_key,request,require_complete_outcome=False)=='animation.bake':
        animation_toolbox={'animation.bake'}
    if (host_key=='blender' and re.search(r'\bbak(?:e|ing)\b',request,re.I)
            and re.search(r'\bFBX\b',request,re.I)
            and re.search(r'\bre[- ]?import\b|\bround[- ]?trip\b',request,re.I)):
        animation_toolbox |= {'animation.bake','io.export_fbx','io.import_fbx',
            'animation.export_verified_fbx','animation.inspect_motion_export'}
    if host_key == 'blender' and re.search(r'\b(?:NLA|non[- ]?linear animation)\b', request, re.I) and re.search(
            r'\b(?:same|identical|duplicate|overlap\w*|topmost|compare|diagnose|inspect|muted?|playing)\b', request, re.I):
        animation_toolbox.add('animation.inspect_nla_motion')
    skin_toolbox = {'rigging.auto_skinner','rigging.preview_skin','rigging.inspect_skin','rigging.test_skin_poses',
                    'rigging.preview_skin_repair','rigging.repair_skin_from_poses',
                    'rigging.preview_skin_transfer','rigging.transfer_skin_weights'} if (
        host_key=='maya' and re.search(r'\b(?:auto[- ]skin|skinning|skin weights|pose tests?|deformations?|bad weights)\b',authoring_request,re.I)) else set()
    if host_key == "maya" and dcc_request_is_diagnostic(request) and re.search(
            r"\b(?:skin|influences?|unweighted|normaliz\w*|normalis\w*)\b", authoring_request, re.I):
        if re.search(r"\b(?:meshes|mesh|weights?|vertices|verts|skin)\b", authoring_request, re.I):
            skin_toolbox.add("rigging.inspect_skin")
    if host_key == 'maya' and is_ring_weight_request(request):
        skin_toolbox = {'rigging.preview_ring_weights', 'rigging.apply_ring_weights', 'rigging.inspect_skin'}
    if skin_toolbox and re.search(r'\b(?:transfer|copy)\b',request,re.I):
        skin_toolbox={'rigging.preview_skin_transfer','rigging.transfer_skin_weights','rigging.inspect_skin'}
        if dcc_prompt_to_operation(host_key,request,require_complete_outcome=False) in {
                'rigging.preview_selected_skin_transfer','rigging.transfer_selected_skin_weights'}:
            skin_toolbox={'rigging.preview_selected_skin_transfer','rigging.transfer_selected_skin_weights','rigging.inspect_skin'}
    from tech_connector.game_engine.integration.dcc_operation_service import is_blender_bone_name_flip_request
    bone_rename_toolbox={'rigging.preview_bone_rename','rigging.rename_bones','rigging.inspect_bones'} if (
        host_key=='blender' and is_blender_bone_name_flip_request(request)) else set()
    collision_toolbox={'physics.set_collision_responses','physics.probe_collision_trace','level.inspect_actor'} if (
        host_key=='unreal' and re.search(r'\bcollision\s+responses?\b|\bvisibility\s+(?:traces?|rays?)\b',request,re.I)) else set()
    corrective_toolbox = {'rigging.preview_corrective_library','rigging.build_corrective_library','rigging.inspect_corrective_library'} if (
        host_key=='maya' and re.search(r'\bcorrective\b|\bcorrective[- ]shapes?\b',request,re.I)
        and re.search(r'\b(?:library|libraries|data[- ]driven|poseLibrary|buildContract)\b',request,re.I)) else set()
    if (host_key=='maya' and re.search(r'(?i)sculpt|blend[ _-]?shape|corrective',request)
            and re.search(r'(?i)propagat|compensat|live|share.*delta',request)):
        corrective_toolbox.update({'rigging.preview_live_deltas','rigging.apply_live_deltas','rigging.inspect_live_deltas'})
    key_duplicate_toolbox={'animation.preview_key_duplicate','animation.duplicate_selected_keys','animation.inspect_key_duplicate'} if (
        host_key=='blender' and re.search(r'\b(?:duplicate|copy|paste|mirror)\b',request,re.I)
        and re.search(r'\b(?:keys|keyframes)\b',request,re.I)) else set()
    for index, stage in enumerate(request_stages, start=1):
        stage_focus = _authoring_focus(stage)
        diagnostic = dcc_request_is_diagnostic(stage)
        ranked = _rank_rows([row for row in typed_rows if row['key'] not in storage_exclusions
            and not (diagnostic and (row['mutates_project'] or not dcc_observation_candidate(row["key"])))
            and ("lods" not in _catalog_terms(row["key"]) and "lod" not in _catalog_terms(row["key"])
                 or re.search(r"\b(?:LODs?|levels? of detail|decimat\w*|mesh reduction)\b", request, re.I)
                 or row["key"] in request.casefold())
            and (not editor_families or editor_families.intersection(row.get('invocation_contract', {}).get('editor_capability_groups', []))
                 or row['key'] in request.casefold())], stage_focus, ("key", "label", "description"), limit * 3)
        # Avoid filling a small retrieval budget with variants of one family
        # while dropping another requested asset family altogether.
        typed, families = [], set()
        for row in ranked:
            family = row["key"].split(".", 1)[0]
            if family not in families:
                typed.append(row)
                families.add(family)
            if len(typed) >= limit:
                break
        typed += [row for row in ranked if row not in typed][:limit - len(typed)]
        editor_toolbox = set()
        if host_key == 'tech_connector':
            # Reuse the editor's declared capability families. A creation
            # schema alone cannot verify its result; offer that same family's
            # existing readback/runtime methods without loading the whole API.
            groups = {group for row in typed for group in
                      row.get('invocation_contract', {}).get('editor_capability_groups', [])}
            editor_toolbox = {row['key'] for row in typed_rows
                if groups.intersection(row.get('invocation_contract', {}).get('editor_capability_groups', []))
                and row['key'].removeprefix('editor.').startswith(('get_', 'execute_', 'validate_'))}
            if not diagnostic and re.search(r'\b(?:build|create|add|generate|make|construct|set up)\b', authoring_request, re.I):
                words = set(_words(authoring_request))
                editor_toolbox.update(row['key'] for row in typed_rows
                    if row['key'].startswith('editor.create_')
                    and (nouns := set(_words(row['key'].removeprefix('editor.create_'))))
                    and nouns != {'asset'}
                    and nouns <= words)
            # When several methods of a small declared family match an
            # authoring request, include its constructors too. A ranked list
            # of instance methods alone cannot create the prerequisite.
            if not diagnostic and re.search(
                    r"\b(?:give|build|create|add|generate|make|construct|set up)\b", stage_focus, re.I):
                for group in groups:
                    family = [row for row in typed_rows if group in
                              row.get("invocation_contract", {}).get("editor_capability_groups", [])]
                    if 1 < len(family) <= 12 and sum(row in typed for row in family) >= 2:
                        editor_toolbox.update(row["key"] for row in family if row["key"].startswith("editor.create_"))
            editor_toolbox -= storage_exclusions
        if creation_only:
            typed = [row for row in typed if not row["key"].startswith("blueprint.") or row["key"] in blueprint_toolbox]
        if blueprint_edit and not function_request and not re.search(r"\b(?:bool|boolean|gate|condition|true|false)\b", request, re.I):
            blueprint_toolbox.difference_update({"blueprint.evaluate_boolean_gate", "blueprint.set_boolean_expression"})
        matched_key = dcc_prompt_to_operation(host_key, stage_focus, require_complete_outcome=False)
        if host_key == "unreal":
            from tech_connector.services.prompt.prompt_route_rules import _known_unreal_operation_from_text
            matched_key = _known_unreal_operation_from_text(stage).get("operation_key")
        matched_operation = next((row for row in typed_rows if row["key"] == matched_key), None)
        if matched_operation and diagnostic and not dcc_observation_candidate(matched_operation["key"]):
            matched_key = matched_operation = None
        if matched_operation and matched_operation['mutates_project'] and (diagnostic or (
                _requested_change(stage_focus) and not _explicit_operation_reference(matched_operation, stage)
                and not _rank_rows([matched_operation], stage_focus, ("key", "label", "description"), 1))):
            matched_key=None
            matched_operation=None
        if matched_operation and matched_operation.get("mutates_project") and not _explicit_operation_reference(matched_operation, stage):
            # A fuzzy match is insufficient for specialized edits with no
            # matching intent, or a continuation requesting a different verb.
            from tech_connector.game_engine.integration.dcc_operation_service import dcc_request_primary_verb
            primary = dcc_request_primary_verb(stage_focus)
            tokens = set(re.findall(r"[a-z]+", matched_key.casefold()))
            if ((primary in {"compile", "save", "export", "import", "delete"} and primary not in tokens)
                    or ("lods" in tokens and not re.search(r"\b(?:LODs?|levels? of detail|decimat\w*|mesh reduction)\b", stage_focus, re.I))
                    or ("prototype" in tokens and not re.search(r"\b(?:prototypes?|templates?|games?|playable)\b", stage_focus, re.I))):
                typed = [row for row in typed if row["key"] != matched_key]
                matched_key = matched_operation = None
        if matched_operation:
            stage_toolbox.add(matched_key)
        uncovered = dcc_operation_uncovered_outcomes(host_key, str(matched_key or ""), stage)
        uncovered += _additional_changes(stage, matched_operation)
        explicit_reference=_explicit_operation_reference(matched_operation,stage)
        # Explicit qualified references survive an unrelated high-ranked typed
        # match and the fuzzy result budget. They never grant call authority.
        identifiers = list(dict.fromkeys(re.findall(
            r"(?<![\w.])(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*", stage)))
        exact = named = []
        deferred = bool(progressive and matched_operation and not uncovered
                        and not any(name != matched_key for name in identifiers))
        if deferred:
            indexed, official = [], []
        else:
            if indexed_rows is None:
                indexed_rows = list(indexed_tools())
            indexed = _rank_rows(indexed_rows, stage, ("name", "entry_point", "signature", "docstring"), limit)
            official = _official_candidates(host_key, stage, limit)
            if identifiers:
                named = [item for item in indexed_rows if item.get("entry_point") in identifiers]
                indexed = named + [item for item in indexed if item not in named]
                exact = [item for name in identifiers
                         for item in search_official_api_references(name, host=host_key)["results"]
                         if item["name"] == name]
            if host_key == "unreal":
                from tech_connector.services.unreal.unreal_capability_inventory_service import unreal_reflection_hints

                hints = unreal_reflection_hints(identifiers, terms=_words(stage_focus), limit=limit)
                exact.extend(item for item in hints if item["name"] in identifiers)
                official.extend(item for item in hints if item["name"] not in identifiers)
            official = exact + [item for item in official if item not in exact]
        if matched_operation:
            typed = [matched_operation, *[row for row in typed if row["key"] != matched_key]][:limit]
            resolution = "typed_operation"
            candidate = str(matched_key)
        elif indexed:
            resolution = "indexed_wrapper_candidate"
            candidate = ""
        elif official:
            resolution = "native_api_candidate"
            candidate = ""
        elif typed:
            # Internal editor tools already expose offline signatures. A ranked
            # set is useful discovery, even when no single action covers prose.
            # Do not require an external application session to describe it.
            resolution = 'typed_candidates'
            candidate = ''
        else:
            resolution = "live_discovery_required"
            candidate = ""
        plans.append({
            "stage": index,
            "request": stage,
            "resolution": resolution,
            "candidate": candidate,
            "candidate_match": 'explicit_catalog_reference' if explicit_reference else 'retrieval_hint',
            "outcome_coverage_verified": False,
            "typed_candidates": typed,
            # A graph edit is a workflow, not one guessed verb-to-operation
            # match. Expose a small cohesive toolbox once, independent of the
            # ranked-candidate cap; exact node actions remain on demand.
            **({"workflow_operations": [row for row in typed_rows if row["key"] in
                 (context_toolbox | dependency_toolbox | stage_toolbox | editor_toolbox | material_toolbox | animation_toolbox | skin_toolbox | bone_rename_toolbox | collision_toolbox | corrective_toolbox | key_duplicate_toolbox | shape_key_toolbox | lod_toolbox | spline_toolbox | (blueprint_toolbox if blueprint_edit else set()))]}
               if index == 1 else {}),
            "indexed_candidates": [
                {
                    "name": str(row.get("name") or ""),
                    "entry_point": str(row.get("entry_point") or ""),
                    "signature": str(row.get("signature") or ""),
                }
                for row in indexed
            ],
            "official_candidates": official,
            **({"deferred_layers": ["indexed_wrappers", "official_references"],
                "deferred_is_not_missing": True} if deferred else {}),
            "requires_live_schema": bool(exact) or resolution not in {"typed_operation",'typed_candidates'},
            **({"explicit_references": list(dict.fromkeys(
                    [row["name"] for row in exact] + [row["entry_point"] for row in named]))}
               if exact or named else {}),
            "requires_workflow_composition": bool(exact or named or uncovered) or not explicit_reference or resolution != "typed_operation",
            "uncovered_outcomes": uncovered,
            "outcome_contract": {
                "requested_outcome": stage,
                "internal_operation_preferred": True,
                "candidate_is_execution_authority": False,
                "resolve_prerequisites_from_active_context": True,
                "verify_all_requested_controls_and_behavior": True,
                "retain_uncovered_requirements_for_native_composition": True,
            },
        })

    if plans:
        # Populate the shared toolbox after *all* stages have been checked.
        existing = {item["key"]:item for item in plans[0].get("workflow_operations", [])}
        existing.update((op["key"], op) for op in typed_rows if op["key"] in stage_toolbox)
        if host_key == "tech_connector" and not dcc_request_is_diagnostic(request):
            from tech_connector.services.engine_editor_operation_service import authored_property_candidate
            suggestion = authored_property_candidate(authoring_request, infer_fields=True)
            if suggestion:
                existing.setdefault(suggestion["key"], suggestion)
        if dcc_request_is_diagnostic(request):
            existing = {key:op for key, op in existing.items()
                        if not op["mutates_project"] and dcc_observation_candidate(key)}
        else:
            from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS
            # Catalog term normalization drops common verbs like "create".
            # Affirmative subject matches still need their declared peers.
            if authoring_components or _catalog_terms(authoring_request) & DCC_CHANGE_REQUEST_VERBS:
                existing.update(_linked_contracts(typed_rows, plans, existing, storage_exclusions, assemblies=assemblies))
        plans[0]["workflow_operations"] = list(existing.values())
    official_status = dict(official_api_index_status().get("hosts", {}).get(host_key) or {})
    native_roots = list(NATIVE_API_ROOTS.get(host_key, ()))
    structured_adapter = dict(STRUCTURED_API_ADAPTERS.get(host_key) or {})
    transaction_available = bool(native_roots or structured_adapter)
    return {
        "schema": "tech_connector.universal_dcc_api_resolution.v1",
        "ok": bool(plans),
        "host": host_key,
        "request": str(request or ""),
        "stages": plans,
        "coverage": {
            "typed_operation_count": registered_count,
            "ranked_limit_per_stage": limit,
            "suggested_operation_count": _suggested_count(plans),
            "indexed_tool_count": len(indexed_rows) if indexed_rows is not None else None,
            "indexed_tools_loaded": indexed_rows is not None,
            "official_reference_count": int(official_status.get("reference_count") or 0),
            "detailed_official_index": bool(official_status.get("detailed_index_available")),
            "live_native_roots": native_roots,
            "structured_transaction_available": transaction_available,
            "structured_api_adapter": structured_adapter,
            "public_api_strategy": "progressive_disclosure",
        },
        "execution_contract": {
            "mode": "single_host_transaction",
            "retain_native_objects_inside_host": True,
            "inspect_live_schema_before_mutation": True,
            "approval_required": True,
            "readback_required": True,
            "rollback_or_undo_required": True,
            "native_transaction_entry_point": "run_native_transaction",
            "postconditions": "expect on readbacks or explicit check steps; no checks means executed_unverified",
            "recovery": "property snapshots plus explicit call compensation; inspect incomplete recovery",
            "selection_binding": "request_submission_snapshot",
            "partial_creation_is_not_completion": True,
        },
        "limitations": ([] if transaction_available else [
            "This host has no general live Python reflection adapter; official references can be planned but only registered host commands can execute in this build."
        ]),
    }
