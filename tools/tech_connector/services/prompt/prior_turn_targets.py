"""Resolve subjects from earlier messages without carrying over permission to edit."""

from __future__ import annotations
import re


def _prior_subject_contracts(host, prior, request):
    """Retain distinct subjects when the current turn supplies the action.

    Rank by each product rather than the whole paragraph. A large family
    of related methods can otherwise hide a second requested product before
    even the first page of tools is built. Only registry descriptors leave
    this lookup. History supplies neither permissions nor argument bindings.
    """
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    from tech_connector.services.universal_dcc_api_service import (
        _CREATE_ACTIONS, _authoring_focus, _words, typed_operation_descriptors)
    from tech_connector.game_engine.integration.dcc_operation_service import DCC_CHANGE_REQUEST_VERBS

    action = _affirmative_action_prose(request)
    if not re.search(r"\b(?:this|that|it|those|these|them|both|all|each|above|earlier|previous|discussed)\b",
                     action, re.I):
        return {}
    verbs = set(re.findall(r"[a-z]+", action.casefold())) & (DCC_CHANGE_REQUEST_VERBS | _CREATE_ACTIONS)
    if verbs & _CREATE_ACTIONS or re.search(r"\bset\s+(?:\w+\s+){0,4}up\b", action, re.I):
        verbs.update(("create", "author", "place"))
    if not verbs:
        return {}
    prose = re.sub(r"(?<!\w)/[\w.-]+/[\w./-]+", " ", _authoring_focus(_affirmative_action_prose(prior)))
    subjects = []
    for clause in re.split(r"[,;.!?]\s+|\s+(?:and|then|also)\s+", prose, flags=re.I):
        clause = re.split(r"\b(?:from|using|via|named|called|under|without|except|existing|selected|current|inside)\b",
                          clause, maxsplit=1, flags=re.I)[0]
        if not re.match(r"\s*(?:keep|preserve|leave|restore|not|no|use)\b", clause, re.I):
            subjects.append(_words(clause))

    # A namespace can be the product (domain.create) or only the provider
    # (scene.create_product). Prefer an exact name. A shorter head noun is
    # useful only when it uniquely identifies a producer in this registry.
    products = {}
    matches = {}
    generic = {"asset", "file", "project", "object", "scene", "name", "value", "source", "path"}
    phrases = [" " + " ".join(words) + " " for words in subjects if words]
    for op in typed_operation_descriptors(host):
        key = op["key"]
        family, _, method = key.rpartition(".")
        verb, _, product = method.partition("_")
        if (verb not in verbs or not op.get("mutates_project")
                or key.startswith(("native_api.", "script."))):
            continue
        # "create_from_X" names the product in the namespace, while
        # "create_Y_from_X" names a product and its source in one method.
        product = "" if product.startswith("from_") else product.partition("_from_")[0]
        words = _words(product or family)
        if words and set(words) - generic:
            products.setdefault((verb, words[-1]), []).append((set(words), op))
        # Some factories declare their actual products as registry aliases.
        aliases = (op.get("invocation_contract") or {}).get("authoring_subjects")
        if isinstance(aliases, (list, tuple)):
            for alias in aliases:
                tokens = _words(alias) if isinstance(alias, str) else ()
                if tokens and any(" " + " ".join(tokens) + " " in phrase for phrase in phrases):
                    matches[key] = op
                    break
    for subject in subjects:
        for (verb, head), group in products.items():
            if head not in subject:
                continue
            for nouns, op in group:
                unique_head = verb == "create" and head not in generic and len(group) == 1 and subject[-1] == head
                if nouns.issubset(subject) or unique_head:
                    matches[op["key"]] = op
    return matches


def _include_prior_target_contracts(candidates, host, context, *, request=""):
    """Offer relevant registered contracts, without importing past actions or permissions."""
    from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
    prior = next((turn.get("content") for turn in reversed(context.get("prior_turns_unverified") or [])
                  if isinstance(turn, dict) and turn.get("role") == "user" and isinstance(turn.get("content"), str)), "")
    if not host or not prior.strip() or len(prior) > 8192:
        return candidates
    # Lookup has its own bounded input. Full turns remain in development_context.
    result = list(candidates)
    for index, candidate in enumerate(candidates):
        packet = candidate.get("value")
        if (candidate.get("kind") != "dcc_api_resolution" or not isinstance(packet, dict)
                or packet.get("host") != host or not packet.get("stages") or packet.get("history_contracts")):
            continue
        # A prior turn can describe the subjects and values, with the verb
        # supplied only by the current turn. Retrieve on both, passing on
        # descriptors only. Neither stage text nor parsed bindings are copied.
        lookup = prior + ("\n" + request if request else "")
        discovery = resolve_universal_api_request(host, lookup, limit_per_stage=4, progressive=True)
        subjects = _prior_subject_contracts(host, prior, request)
        hints = {}
        for stage in discovery["stages"]:
            for item in stage.get("workflow_operations") or ():
                hints.setdefault(item["key"], item)
            for item in stage.get("typed_candidates") or ():
                if (item["key"] == stage.get("candidate") or
                        (not stage.get("candidate") and item.get("mutates_project"))):
                    hints.setdefault(item["key"], item)
        if not hints and not subjects:
            break
        stages = list(packet["stages"])
        existing = {op["key"]:op for op in stages[0].get("workflow_operations") or ()}
        added = []
        def rank(pair):
            key, descriptor = pair
            # Broad family verbs can otherwise crowd specific creators out.
            verb = key.rsplit(".", 1)[-1].split("_", 1)[0]
            return (not descriptor.get("mutates_project"),
                    not re.search(r"\b" + re.escape(verb) + r"\b", lookup, re.I))

        # Preserve direct hits independently of the heuristic neighbour
        # budget. Additional matches are optional, never a tool ceiling.
        for name, op in sorted(hints.items(), key=rank):
            if name in existing or name.startswith(("native_api.", "script.")):
                continue
            existing[name] = op
            added.append(name)
            if len(added) == 6:
                break
        direct = [key for key in subjects if key not in existing]
        existing.update((key, subjects[key]) for key in direct)
        added = direct + added
        stages[0] = {**stages[0], "workflow_operations": [
            *(existing[key] for key in added),
            *(item for key, item in existing.items() if key not in added)]}
        result[index] = {**candidate, "value": {**packet, "stages": stages, "history_contracts": added,
            **({"prior_subject_contracts": list(subjects)} if subjects else {})}}
        break
    return result
