"""Bridge-backed context shared by UI and public-API development planning."""

from __future__ import annotations

import json
import re


# A package immediately naming a Blueprint is explicit regardless of whether
# the project uses Epic's naming conventions. Keep ordinary BP_ mentions too.
_BLUEPRINT_REFERENCE = re.compile(
    r"\b(?:(?P<verb>create|build|make|generate|author|scaffold)\s+(?:(?:an?|the|new)\s+){0,3})?"
    r"(?:Unreal(?:\s+Engine)?\s+)?(?:(?:actor|character)\s+)?Blueprint\s+"
    r"(?:(?:at|in|named|called)\s+)?[`'\"]?(?P<package>/Game/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+)"
    r"(?=$|[\s`'\"),;:!?]|\.(?![\w.]))"
    r"|(?P<conventional>(?:/Game/(?:[A-Za-z0-9_]+/)*|\b)(?:ABP|BP|BPC|BPI|WBP)_[A-Za-z0-9_]+)(?![\w/])",
    re.I | re.ASCII,
)


def blueprint_context_bindings(prompt, understanding=None):
    """Return ordered inspection targets and the exact new packages allowed to be absent."""
    understanding = understanding or {}
    if str(understanding.get("host") or "").lower() != "unreal":
        return (), frozenset()
    if not re.search(r"\b(?:blueprints?|character|abilities|ability|(?:ABP|BP|BPC|BPI|WBP)_\w+)\b", prompt, re.I):
        return (), frozenset()
    references = []
    destinations = set()
    affirmative = None
    for match in _BLUEPRINT_REFERENCE.finditer(prompt):
        path = match["package"] or match["conventional"]
        references.append(path)
        if match["verb"] and path.startswith("/Game/"):
            # Keep quoted paths, but quoted instructions and prohibitions
            # cannot turn a required read into a successful absence check.
            if affirmative is None:
                from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
                affirmative = _affirmative_action_prose(prompt)
            if affirmative[match.start("verb"):match.end("verb")].strip():
                destinations.add(path)
    packages = {value.rsplit("/", 1)[-1].casefold():value for value in references if value.startswith("/")}
    references = list(dict.fromkeys(packages.get(value.casefold(), value) if not value.startswith("/") else value
                                    for value in references))
    named_character = re.search(
        r"\b(?:character(?:\s+blueprint)?|blueprint)\s+(?:named|called|for)\s+[`'\"]?([A-Za-z_]\w*)[`'\"]?"
        r"(?=\s*(?:[,.;]|\band\b|$))|\b([A-Za-z_]\w*)['’]s\s+(?:character\s+)?blueprint\b",
        prompt, re.I,
    )
    if named_character:
        name = next(value for value in named_character.groups() if value)
        if name.casefold() not in {"this", "that", "its", "my", "our"}:
            path = next((value for value in references if value.rsplit("/", 1)[-1].casefold()
                         in {name.casefold(), "bp_" + name.casefold()}), name)
            references = list(dict.fromkeys([path, *references]))
    return tuple(references or [""]), frozenset(destinations)


def blueprint_context_targets(prompt, understanding=None):
    """Separate an explicit character subject from other named Blueprint references."""
    return blueprint_context_bindings(prompt, understanding)[0]


def blueprint_context_target(prompt, understanding=None):
    targets = blueprint_context_targets(prompt, understanding)
    return targets[0] if targets else None


def explicit_blueprint_write_scope(prompt):
    """Resolve only positive, explicit write limits on exact packages."""
    package = r"(/Game/(?:[A-Za-z0-9_]+/)*(?:ABP|BP|BPC|BPI|WBP)_[A-Za-z0-9_]+)"
    qualifier = r"(?:(?:the|this|new|temporary|animation|combat|character|test|copy|blueprint)\s+){0,8}"
    patterns = (r"\b(?:on|in|inside)\s+" + qualifier + package + r"\s+only\b",
                r"\bonly\s+(?:on|in|inside)\s+" + qualifier + package + r"(?![\w/])")
    from tech_connector.services.prompt.request_language_contract_service import _affirmative_action_prose
    affirmative = _affirmative_action_prose(prompt, preserve_literals=True)
    individual = [match[1] for pattern in patterns for match in re.finditer(pattern, affirmative, re.I)]
    token = package[1:-1]
    listed = re.compile(
        r"\b(?:modify|edit|change|update)\s+only\s+(" + token
        + r"(?:\s*(?:,\s*(?:and\s+)?|\s+and\s+)" + token + r")*)"
        + r"(?=\s*(?:[.;!\n]|$))", re.I)
    for match in listed.finditer(affirmative):
        individual.extend(re.findall(package, match[1], re.I))
    return tuple(dict.fromkeys(individual))


def blueprint_write_scope_findings(plan, scope):
    """Allow read context outside the write scope, never opaque code or aliases for writes."""
    if not scope:
        return []
    from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
    findings = []
    for call in plan.get("function_calls") or []:
        args = call.get("arguments") or {}
        if args.get("host") != "unreal" or call.get("action_type") != "execute_dcc":
            continue
        key = args.get("operation")
        op = UNREAL_OPERATIONS.get(key)
        if op and not op.mutates_project:
            continue
        params = args.get("params") or {}
        targets = [params[field] for field in ("blueprint_path", "asset_path", "bp_path") if field in params]
        if (not op or not str(key).startswith("blueprint.") or not targets
                or any(not isinstance(target, str) or target not in scope for target in targets)):
            findings.append(f"{key} cannot prove its write stays on the explicitly permitted Blueprint package(s): {', '.join(scope)}.")
    return findings


def read_blueprint_development_context(*, target="", query="", session_port=None, graph_names=None,
                                       max_assets=12, max_chars=14000, allow_missing=False):
    from unreal_tools.assets import validate_asset_reference
    try:
        target = validate_asset_reference(target)
    except ValueError as exc:
        return {'ok':False,'error':str(exc),'invalid_asset_target':True,'host_read_performed':False}
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    if session_port is None:
        from tech_connector.services.host_mcp_facade_service import HostMcpFacade
        ports = HostMcpFacade("unreal")._find_ports()
        if len(ports) != 1:
            return {"ok": False, "error": "Select one connected Unreal session before reading Blueprint context."}
        session_port = ports[0]
    bridge = UnrealBridge(forced_port=int(session_port))
    try:
        ok, payload = bridge.call(
            "tech_connector.bridges.unreal.unreal_development_context.collect_blueprint_development_context",
            kwargs={"asset_path": target, "query": query, "graph_names": graph_names,
                    "max_assets": max_assets, "max_chars": max_chars,
                    **({"allow_missing": True} if allow_missing else {})}, timeout=15)
        value = json.loads(payload) if isinstance(payload, str) else payload
        if not ok or not isinstance(value, dict):
            return {"ok": False, "error": str(value)[:500], "session_port": int(session_port)}
        return {**value, "session_port": int(session_port)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:500], "session_port": int(session_port)}


def blueprint_context_snapshot(candidates):
    rows = [row.get("value") for row in candidates if row.get("kind") == "unreal_blueprint_context"
            and isinstance(row.get("value"), dict) and row["value"].get("ok")]
    ports = {row.get("session_port") for row in rows}
    if not rows:
        return {}
    if len(ports) != 1 or None in ports:
        return {"invalid": True, "error": "Blueprint context spans different or unbound sessions"}
    identities = [row["scene_identity"] for row in rows if row.get("scene_identity")]
    if identities and (len(identities) != len(rows) or any(item != identities[0] for item in identities)):
        return {"invalid": True, "error": "Unreal restarted or changed projects during planning"}
    fingerprints = {}
    for row in rows:
        for path, fingerprint in row.get("fingerprints", {}).items():
            if path in fingerprints and fingerprints[path] != fingerprint:
                return {"invalid": True, "error": f"Blueprint changed during planning: {path}"}
            fingerprints[path] = fingerprint
    return {"session_port": ports.pop(), **({"scene_identity": identities[0]} if identities else {}), "fingerprints": fingerprints}


def blueprint_graph_context_requests(plan, candidates):
    """Existing graph edits require pins/links, not merely an inventory."""
    contexts = [row for row in candidates if row.get("kind") == "unreal_blueprint_context"]
    evidence = [row["value"] for row in contexts
                if isinstance(row.get("value"), dict) and row["value"].get("ok")]
    requests = []
    new_assets = set()
    for call in plan.get("function_calls") or []:
        args = call.get("arguments") or {}
        params = args.get("params") or {}
        if args.get("host") == "unreal" and call.get("action_type") == "execute_dcc":
            from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
            operation = UNREAL_OPERATIONS.get(args.get("operation"))
            if operation and operation.function in {"unreal_tools.blueprint.create_from_template", "unreal_tools.assets.create_by_class_path"}:
                new_assets.add(params.get("asset_path"))
        if args.get("host") != "unreal" or not str(args.get("operation") or "").startswith("blueprint.") or call.get("action_type") != "execute_dcc":
            continue
        path, graph = params.get("blueprint_path"), params.get("graph_name")
        if not isinstance(path, str) or path in new_assets:
            continue
        observed = any(asset["asset_path"] == path for row in evidence for asset in row.get("assets") or [])
        if contexts and not observed:
            request = {"kind": "unreal_blueprint_context", "host": "unreal", "target": path}
            if request not in requests:
                requests.append(request)
            continue
        if not isinstance(graph, str):
            continue
        existing = any(asset["asset_path"] == path and any(item["name"] == graph for item in asset.get("graphs") or [])
                       for row in evidence for asset in row.get("assets") or [])
        named_nodes = {node["existing_node"] for node in (params.get("graph_spec") or {}).get("nodes", [])
                       if isinstance(node, dict) and isinstance(node.get("existing_node"), str)}
        if args.get("operation") == "blueprint.connect_node_pins":
            named_nodes.update(str(params[key]) for key in ("source_node", "target_node") if params.get(key))
        detailed = any(row.get("target_asset") == path and any(
            item["name"] == graph and not item.get("errors") and (
                not item.get("partial") or (
                    args.get("operation") in {"blueprint.apply_graph_spec", "blueprint.connect_node_pins"}
                    and named_nodes <= {node.get("name") for node in item.get("nodes") or []}))
            for item in row.get("focused_graphs") or []) for row in evidence)
        if existing and not detailed:
            request = {"kind": "unreal_blueprint_context", "host": "unreal", "target": path, "graph_names": [graph]}
            if named_nodes:
                request["query"] = "Inspect exact graph nodes " + ", ".join(sorted(named_nodes))
            if request not in requests:
                requests.append(request)
    return requests


def blueprint_discovery_requests(plan):
    """Turn a planning-only lookup into evidence before proposing edits."""
    requests = []
    mutated = False
    for call in plan.get("function_calls") or []:
        args = call.get("arguments") or {}
        if args.get("host") == "unreal" and call.get("action_type") == "execute_dcc":
            from tech_connector.services.unreal.unreal_operation_service import UNREAL_OPERATIONS
            descriptor = UNREAL_OPERATIONS.get(args.get("operation"))
            mutated = mutated or bool(descriptor and descriptor.mutates_project)
        if call.get("action_type") != "query_dcc" or args.get("host") != "unreal":
            continue
        operation, params = args.get("operation"), args.get("params") or {}
        # Readbacks after a proposed edit describe its future result; executing
        # them before that edit would bind the wrong state into the preview.
        if mutated:
            continue
        if operation == "blueprint.development_context":
            requests.append({"kind": "unreal_blueprint_context", "host": "unreal",
                "target": params.get("asset_path", ""), **{key: params[key] for key in
                    ("query", "graph_names", "max_assets", "max_chars", "allow_missing") if key in params}})
        elif operation in {"blueprint.search_node_actions", "blueprint.describe_node_action"}:
            requests.append({"kind": "unreal_blueprint_node_actions", "host": "unreal",
                "target": params.get("blueprint_path", ""), "graph_names": [params.get("graph_name", "")],
                "query": params.get("query") or params.get("palette_action", ""),
                "describe": operation == "blueprint.describe_node_action"})
    return requests


def read_blueprint_node_actions(*, target, graph_name, query, session_port, describe=False):
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    if session_port is None:
        return {"ok": False, "error": "A selected Unreal session is required for node discovery."}
    if describe and "|" not in query:
        search = read_blueprint_node_actions(target=target, graph_name=graph_name, query=query,
            session_port=session_port, describe=False)
        normalize = lambda text: re.sub(r"[^a-z0-9]", "", str(text).lower())
        exact = [row for row in search.get("matches") or [] if normalize(query) in
                 {normalize(row.get("menu_name")), normalize(row.get("palette_action"))}]
        if len(exact) != 1:
            return {**search, "requires_disambiguation": True,
                    "instruction": "Choose an exact palette_action from these matches before requesting its pins."}
        query = exact[0]["palette_action"]
    function = "describe_node_action" if describe else "search_node_actions"
    params = {"blueprint_path": target, "graph_name": graph_name,
              **({"palette_action": query} if describe else {"query": query, "max_results": 6})}
    try:
        ok, payload = UnrealBridge(forced_port=int(session_port)).call(
            "unreal_tools.blueprint." + function, kwargs=params, timeout=8)
        value = json.loads(payload) if isinstance(payload, str) else payload
        if not ok or not isinstance(value, dict):
            return {"ok": False, "error": str(value)[:400]}
        value.pop("python_call", None)
        for row in value.get("matches") or []:
            row.pop("tooltip", None)
        if describe and any(row.get("pin_probe_required") and not row.get("pins") for row in value.get("matches") or []):
            value["pin_introspection_unavailable"] = True
            value["repair"] = "Build/reload the bridge with engine_template_cache pin inspection. Repeating metadata-only discovery cannot resolve the missing pins."
        return {**value, "session_port": session_port, "asset_path": target}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:400]}


def validate_blueprint_context_snapshot(snapshot):
    """Fail closed if a referenced implementation changed after the preview."""
    from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
    if snapshot.get("invalid"):
        return {"ok": False, "error": snapshot.get("error")}
    expected = snapshot.get("fingerprints") or {}
    if not expected:
        return {"ok": True, "status": "not_required"}
    try:
        bridge = UnrealBridge(forced_port=int(snapshot["session_port"]))
        ok, payload = bridge.call(
            "tech_connector.bridges.unreal.unreal_semantic_index_collector.collect_semantic_asset_details",
            kwargs={"asset_paths": list(expected)}, timeout=15)
        value = json.loads(payload) if isinstance(payload, str) else payload
        if snapshot.get("scene_identity") and value.get("scene_identity") != snapshot["scene_identity"]:
            return {"ok": False, "error": "The Unreal process or project changed after planning"}
        current = {row["asset_path"]: row.get("fingerprint") for row in (value or {}).get("details") or []}
        changed = [path for path, fingerprint in expected.items() if current.get(path) != fingerprint]
        return {"ok": bool(ok) and not changed, "changed_assets": changed,
                "error": "Blueprint context changed after planning. Refresh the proposal before editing." if not ok or changed else ""}
    except Exception as exc:
        return {"ok": False, "error": "Blueprint revision could not be verified: " + str(exc)[:400]}
