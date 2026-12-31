"""Host-local capability lookup. Discovery supplies schemas, never steps or argument values."""
from __future__ import annotations

from collections import defaultdict
from itertools import zip_longest
import re

from tech_connector.services.tool_retrieval_service import explicit_tool_names, rank_inventory
from tech_connector.services.universal_dcc_api_service import (
    DEFAULT_STAGE_SUGGESTIONS, normalize_host, typed_operation_descriptors,
)


def _families(row):
    contract = row.get("invocation_contract") or {}
    groups = contract.get("editor_capability_groups") or ()
    return tuple(g.removesuffix("_operations") for g in groups) or (row["key"].rpartition(".")[0],)


def _catalog(host, *, read_only=False):
    from tech_connector.game_engine.integration.dcc_operation_service import (
        dcc_observation_candidate, dcc_receipt_inputs,
    )
    receipts = dcc_receipt_inputs(host) if read_only else ()
    return {op["key"]: op for op in typed_operation_descriptors(host)
            if not read_only or (not op.get("mutates_project") and op["key"] not in receipts
                                 and dcc_observation_candidate(op["key"]))}


def _groups(catalog):
    groups = defaultdict(list)
    for key, row in catalog.items():
        for family in _families(row):
            groups[family].append(key)
    return groups


def _rank(catalog, query, *, host=""):
    # Match field names as well as the operation vocabulary. Do not turn
    # examples, return values or untrusted model prose into new contracts.
    rows = [op for op in catalog.values() if op.get("execution_mode") != "user_delegated"
            and not op["key"].startswith(("script.", "native_api."))]
    ranked = rank_inventory(rows, query, matches_only=True, provider=host)
    return [row["key"] for row in ranked]


def _alternatives(purpose, spelling):
    """Preserve the best matches from both signals, with the goal first."""
    return list(dict.fromkeys(key for pair in zip_longest(purpose, spelling) for key in pair if key))


def catalog_guide(host, prompt, visible, *, read_only=False, broaden=False, candidates=()):
    """A directory is cheap even when exposing the full argument grammar wouldn't fit."""
    from tech_connector.services.dcc.native_api_catalog_service import NATIVE_API_ROOTS

    catalog = _catalog(host, read_only=read_only)
    visible = set(visible)
    unseen = {k: row for k, row in catalog.items() if k not in visible}
    # The catalog describes operations. It cannot answer questions that
    # require actual reflection or a selected editor's graph context.
    evidence = {}
    if host in NATIVE_API_ROOTS and visible.intersection({"script.run", "native_api.transaction"}):
        evidence["dcc_native_api_schema"] = "Live API definition: target=exact qualified API path."
    if host == "unreal" and visible.intersection({"blueprint.search_node_actions", "blueprint.describe_node_action"}):
        evidence["unreal_blueprint_node_actions"] = (
            "Live palette: target=existing Blueprint path, graph_names=[existing graph], query=keywords. "
            "Pins: describe=true, query=verified palette ID. Never inspect a planned asset.")
    if not unseen and not evidence:
        return {}
    guide = {"lookup": "needs [{kind:dcc_api_resolution,target:operation ID, family or search words}]. "
             "Request missing contracts together. Directory entries are not callable.",
             "families": sorted(_groups(unseen))}
    if evidence:
        guide["evidence_kinds"] = {"dcc_api_resolution": "Definitions only, never live results.", **evidence}
    # Keep a way back to secondary clauses lost at the writer/reader filter.
    # List names, not their full schemas, until the model asks for them.
    deferred = {}
    for item in candidates:
        if item.get("kind") != "dcc_api_resolution":
            continue
        value = item.get("value") or {}
        if value.get("host") != host:
            continue
        for stage in value.get("stages", ()):
            for op in stage.get("typed_candidates", ()):
                key = op.get("key")
                if key in unseen and unseen[key].get("execution_mode") != "user_delegated":
                    deferred[key] = None
    if broaden:
        deferred.update(dict.fromkeys(_rank(unseen, prompt, host=host)))
    if deferred:
        named = dict.fromkeys(explicit_tool_names(prompt, deferred, provider=host))
        guide["other_matches"] = list({**named, **deferred})[:max(24, len(named))]
    return guide


def _resolution(host, rows, exact="", names=()):
    # Keep the canonical envelope for all clients. No lookup can supply
    # creation obligations, literals, live objects, or outcome coverage.
    return {"host": host, "schema": "tech_connector.universal_dcc_api_resolution.v1",
            "discovery_only": True, "stages": [{
                "request": "", "candidate": exact, "candidate_match": "retrieval_hint",
                "requires_workflow_composition": True, "outcome_coverage_verified": False,
                "typed_candidates": [], "workflow_operations": rows}],
            **({"catalog_matches": list(names)} if names else {})}


def _exact_documentation(host, query):
    """Preserve explicitly named vendor dependencies without treating names as executable."""
    from tech_connector.services.dcc.native_api_catalog_service import validate_native_namespace
    from tech_connector.services.official_api_reference_service import search_official_api_references

    dotted = r"(?<![\w./\\:-])[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+(?![\w/\\]|\.\w)"
    names = list(dict.fromkeys(re.findall(dotted, query)))
    if host == "unreal":
        from tech_connector.services.unreal.unreal_capability_inventory_service import unreal_reflection_hints

        yield from unreal_reflection_hints(names)
    for name in names:
        try:
            validate_native_namespace(host, name)
        except ValueError:
            continue
        if any(part.startswith("_") for part in name.split(".")):
            continue
        try:
            matches = search_official_api_references(name, host=host)["results"]
        except (OSError, ValueError):
            # A missing or invalid optional documentation index cannot
            # invalidate the independently registered primary operation.
            return
        versions = {row.get("version") for row in matches if row["name"] == name and row["host"] == host}
        for version in sorted(versions, key=str):
            yield {"name": name, "version": version}


def _named_wrappers(host, query):
    """A wrapper is evidence only when its full path exists in this host's index."""
    names = set(re.findall(r"(?<![\w./\\:-])[A-Za-z_]\w*_tools(?:\.[A-Za-z_]\w*)+(?![\w/\\]|\.\w)", query))
    if not names:
        return []
    from tech_connector.services.api_catalog_service import discover_dcc_api_catalog

    rows = discover_dcc_api_catalog(hosts=(host,)).get("hosts", {}).get(host, ())
    return [{key: row.get(key) for key in ("name", "entry_point", "signature")}
            for row in rows if row.get("entry_point") in names]


def _previous_schemas(host, candidates):
    # Only skip definitions actually returned to this host by prior discovery.
    # A directory, a model suggestion or a previous search hit is not a schema.
    for row in candidates:
        if row.get("kind") != "dcc_api_resolution" or row.get("source") != "planner_api_discovery":
            continue
        value = row.get("value") or {}
        if value.get("host") != host:
            continue
        for stage in value.get("stages", ()):
            for op in stage.get("workflow_operations", ()):
                yield op["key"]


def lookup(host, target, query, *, fallback, read_only=False, catalogs=None, previous=()):
    """Resolve the actual need before considering a broad vendor/reference search."""
    host = normalize_host(host)
    target, query = str(target or "").strip(), str(query or "").strip()
    catalogs = {} if catalogs is None else catalogs
    if (host, read_only) not in catalogs:
        catalogs[host, read_only] = _catalog(host, read_only=read_only)
    catalog = catalogs[host, read_only]
    # An identifier wins over arbitrary example prose. Never bind a name
    # from another package even when the same spelling exists elsewhere.
    for key in (target, query):
        if key not in catalog and key.startswith(host + "."):
            key = key[len(host) + 1:]
        if key in catalog:
            # Preserve the exact contract as the only newly offered operation.
            # A secondary question can name other registered tools and native
            # API dependencies. Keep these as discovery hints, never bindings.
            extra = dict.fromkeys(explicit_tool_names(query, catalog, provider=host))
            extra.pop(key, None)
            result = _resolution(host, [catalog[key]], key, names=extra)
            if target and query and query != target:
                secondary = query if key in (target, target.removeprefix(host + ".")) else target
                if not read_only:
                    result["stages"][0]["indexed_candidates"] = _named_wrappers(host, secondary)
                docs = list(_exact_documentation(host, secondary))
                if docs:
                    result["stages"][0]["official_candidates"] = docs
            return result, ""
    subject = target or query
    groups = _groups(catalog)
    if subject in groups and not query:
        return _resolution(host, [], names=sorted(groups[subject])), ""
    unknown = ""
    search = " ".join(dict.fromkeys(filter(None, (target, query))))
    if re.fullmatch(r"[a-zA-Z_]\w*(?:\.\w+)+", subject):
        unknown = f"{subject} is not available in the {host} registry for this scope. Search for another contract."
        # A guessed name is only a secondary hint. Searching its fragments
        # alone can mask the actual goal behind unrelated lexical matches.
        spelling = _rank(catalog, subject.replace("_", " ").replace(".", " "), host=host)
        purpose = _rank(catalog, query, host=host) if query and query != subject else []
        ranked = _alternatives(purpose, spelling)
    else:
        ranked = _rank(catalog, search, host=host)
    if ranked:
        # Keep exact requests together even when the model used one search
        # for several IDs. Page the schemas, keeping the remaining names
        # available to targeted and repeated requests.
        named = dict.fromkeys(explicit_tool_names(search, ranked, provider=host))
        known = set(_previous_schemas(host, previous))
        more = [key for key in ranked if key not in named and key not in known]
        size = max(DEFAULT_STAGE_SUGGESTIONS, len(named))
        page = [*named, *more]
        result = _resolution(host, [catalog[key] for key in page[:size]], names=page[size:])
        # A weak lexical match must not suppress a real vendor symbol.
        # Documentation remains a discovery hint, never a new tool or proof.
        docs = list(_exact_documentation(host, search))
        wrappers = [] if read_only else _named_wrappers(host, search)
        if not named and known and set(ranked[:size]) <= known and not read_only and not docs:
            # The model has already seen the strongest contracts. Check
            # the independent API index rather than repeating the same page.
            try:
                alternate = fallback(host, query or target, progressive=False)
            except (ValueError, OSError):
                alternate = {}
            if alternate.get("host") == host:
                from tech_connector.services.dcc.native_api_catalog_service import validate_native_namespace
                for stage in alternate.get("stages", ()):
                    if not wrappers:
                        wrappers = _named_wrappers(host, " ".join(
                            str(row.get("entry_point") or "") for row in stage.get("indexed_candidates", ())))
                    for item in stage.get("official_candidates") or ():
                        name = item.get("name")
                        if not isinstance(name, str) or any(part.startswith("_") for part in name.split(".")):
                            continue
                        try:
                            validate_native_namespace(host, name)
                        except ValueError:
                            continue
                        evidence = {"name": name, "version": item.get("version")}
                        if item.get("source") == "project_reflection":
                            evidence.update(source="project_reflection", requires_live_schema=True,
                                            family=item.get("family"), signature=item.get("signature"))
                        if evidence not in docs:
                            docs.append(evidence)
        if docs:
            result["stages"][0]["official_candidates"] = docs
        if wrappers:
            result["stages"][0]["indexed_candidates"] = wrappers
        if any(row.get("name") == subject for row in docs) or any(
                row.get("entry_point") == subject for row in wrappers):
            unknown = ""
        return result, unknown
    # The registry isn't the entire API. Keep native references and indexed wrappers
    # discoverable when a typed search misses. No generated name is executable.
    result = fallback(host, search, progressive=False)
    # Preserve vendor results but never reopen excluded writers on a miss.
    for stage in result.get("stages", ()):
        for field in ("typed_candidates", "workflow_operations"):
            if field in stage:
                stage[field] = [op for op in stage[field] if op["key"] in catalog]
        if read_only:
            stage.pop("indexed_candidates", None)
        if any(row.get("name") == subject for row in stage.get("official_candidates", ())) or any(
                row.get("entry_point") == subject for row in stage.get("indexed_candidates", ())):
            unknown = ""
    return result, unknown


def extend_mcp_inventory(inventory, requests, fetch):
    """Return an extended snapshot, or reject drift without partially updating it."""
    server = inventory["selected_server"]
    tools = {tool["name"]: tool for tool in inventory["tools"]}
    if not inventory.get("truncated"):
        return inventory
    pages = {}

    def matches(search):
        if search in pages:
            return pages[search]
        page = fetch(selected_server=server, query=search)
        if (page.get("selected_server") != server or not inventory.get("inventory_revision")
                or page.get("inventory_revision") != inventory["inventory_revision"]):
            raise ValueError("The selected MCP inventory changed or became unavailable. Refresh before planning.")
        ranked = rank_inventory(page["tools"], search, matches_only=True, provider=server)
        pages[search] = {row["name"]: row for row in ranked}
        return pages[search]

    for request in requests:
        target = str(request.get("target") or "").strip()
        query = str(request.get("query") or "").strip()
        search = target or query
        if not search or search in tools:
            continue
        primary = matches(search)
        exact = dict.fromkeys(explicit_tool_names(search, primary, provider=server))
        secondary = {}
        if not exact and query and query != search:
            # Same server, same revision. A bad guess must not crowd out
            # a real tool described in the other half of the request.
            secondary = matches(query)
            exact = dict.fromkeys(explicit_tool_names(query, secondary, provider=server))
        names = exact or _alternatives(secondary, primary)
        additions = [key for key in names if key not in tools]
        for key in additions[:max(3, len(exact))]:
            tools[key] = secondary.get(key) or primary[key]
    return {**inventory, "tools": list(tools.values()), "truncated": len(tools) < inventory["tool_count"]}


def requested_contracts(candidates):
    """Count genuinely new discovery evidence, independent of retrieval phrasing."""
    keys = set()
    for row in candidates:
        if row.get("kind") != "dcc_api_resolution" or row.get("source") != "planner_api_discovery":
            continue
        value = row.get("value") or {}
        keys.update(("name", name) for name in value.get("catalog_matches", ()))
        for stage in value.get("stages", ()):
            keys.update(("schema", op["key"]) for op in stage.get("workflow_operations", ()))
            keys.update(("vendor", api["name"]) for api in stage.get("official_candidates", ()))
            keys.update(("index", op["entry_point"]) for op in stage.get("indexed_candidates", ()))
    return keys
