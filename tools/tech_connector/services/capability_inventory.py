"""Federated offline discovery. A record identifies evidence, never permission to run it."""
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
import sqlite3

from tech_connector.models.constants import active_project_root, project_index_db_path
from .capability_platform.registry import is_indexable_source


def _read(path):
    return closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=1))


def _location(root, source):
    path = root / source
    if not source or not is_indexable_source(source):
        return None, "excluded"
    try:
        path = path.resolve()
        if not path.is_relative_to(root):
            return None, "outside_project"
        return path, "present" if path.is_file() else "missing"
    except (OSError, RuntimeError, ValueError):
        return None, "unavailable"


def _symbols(root, issues):
    from .api_catalog_service import DCC_HOST_PACKAGES
    owners = {name: host for host, names in DCC_HOST_PACKAGES.items() for name in names}
    owners["tech_connector"] = "tech_connector"
    path = project_index_db_path(root)
    if not path.is_file():
        issues["project"] = "missing_index"
        return
    statement = """SELECT f.id,f.path,f.module,f.size,f.mtime,s.qualname,s.signature,
                          s.kind,s.start_line,s.id FROM symbols s JOIN files f ON f.id=s.file_id
                   WHERE s.kind IN ('function','method','class') ORDER BY f.id,s.id"""
    with _read(path) as db:
        previous = None
        for fid, source, module, size, mtime, symbol, signature, kind, line, sid in db.execute(statement):
            if fid != previous:
                previous = fid
                file, state = _location(root, source)
                if state == "present":
                    try:
                        info = file.stat()
                        if info.st_size != size or info.st_mtime != mtime:
                            state = "changed"
                    except OSError:
                        state = "unavailable"
            owner = owners.get((module or "").split(".")[0], "project")
            yield owner, ".".join(filter(None, [module, symbol])), {
                "kind": kind, "index_id": sid, "file": str(file.relative_to(root)) if file else "",
                "line": line, "signature": signature, "source_state": state,
                "route": "resolve_source_before_use" if state == "present" else "refresh_required"}


def _canonical(root, issues):
    path = root / ".tech_connector/capability-platform/capabilities-v2.sqlite3"
    if not path.is_file():
        issues["registry"] = "missing_index"
        return
    with _read(path) as db:
        locations = {}
        for uid, version, category, name, endpoint, enabled in db.execute(
                "SELECT id,version,category,name,entrypoint,enabled FROM capabilities ORDER BY id,version"):
            row = {"id": uid, "version": version, "kind": category,
                   "route": "resolve_registry_entry" if enabled else "disabled"}
            host = "registry"
            if category == "indexed_symbol":
                if endpoint not in locations:
                    locations[endpoint] = _location(root, endpoint or "")[1]
                row.update(source_state=locations[endpoint], route="index_snapshot" if enabled else "disabled")
            elif category == "native_editor_operation":
                host = "tech_connector"
            elif category == "dcc_operation" and uid.startswith("dcc."):
                host = uid.split(".")[1]
            yield host, name, row


def _reflection(root, issues):
    path = root / ".ai_studio/intelligence/dcc_local_intelligence.sqlite"
    if not path.is_file():
        issues["reflection"] = "missing_index"
        return
    with _read(path) as db:
        for table, columns in (("classes", "class_name,module_name"), ("functions", "qualified_name,signature"),
                               ("capabilities", "name,entrypoint")):
            for app, project, identity, detail in db.execute(
                    f"SELECT dcc,project_id,{columns} FROM {table} ORDER BY id"):
                yield str(app).casefold(), identity, {"kind": table, "project_id": project,
                    "signature": detail if table == "functions" else "", "route": "reinspect_host"}


def _mcp(listings, issues):
    if not listings:
        issues["mcp"] = "no_server_inventory_supplied"
    for server, listing in sorted(listings.items()):
        tools = listing.get("tools") if isinstance(listing, dict) else None
        if (not isinstance(tools, list) or listing.get("ok") is not True or listing.get("server") != server
                or listing.get("tool_count", len(tools)) != len(tools) or listing.get("nextCursor")):
            issues["mcp:" + server] = "incomplete_or_mismatched_inventory"
            continue
        seen = Counter(t.get("name") for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str))
        for tool in tools:
            name = tool.get("name") if isinstance(tool, dict) else None
            if not isinstance(name, str) or not name or seen[name] != 1:
                issues["mcp:" + server] = "invalid_or_ambiguous_names"
                continue
            schema = tool.get("inputSchema")
            yield "mcp:" + server, name, {"kind": "server_tool", "input_schema": schema,
                "output_schema": tool.get("outputSchema"),
                "route": "revalidate_server" if isinstance(schema, dict) else "missing_schema"}


def capability_inventory(*, project_root=None, host="", layers=None, query="", exact=False,
                         offset=0, limit=50, mcp_listings=None):
    """Page declarations and source counts. No imports of project code, host calls or model use."""
    from .action_execution_engine import default_action_handler_registry
    from .official_api_reference_service import iter_api_references
    from .api_catalog_service import discover_dcc_api_catalog
    from .execution_contracts import operation_coverage
    from tech_connector.game_engine.integration.dcc_operation_service import dcc_operation_registry
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog

    root = Path(active_project_root(project_root)).resolve()
    issues, sources, states = {}, Counter(), Counter()
    by_host = defaultdict(Counter)
    links = {}

    def evidence_candidates(app, name, layer, detail):
        # Only link a current exact entry point. Never give an arbitrary
        # vendor method the guarantees of a similarly named local wrapper.
        if layer == "project" and detail.get("source_state") != "present":
            return []
        if layer not in {"project", "wrappers", "native"} or app == "project":
            return []
        if app not in links:
            index = defaultdict(list)
            for op in dcc_operation_registry(app).values():
                index[op.function].append(op)
            links[app] = index
        if layer == "native":
            key = detail.get("same_method")
            candidates = (op for ops in links[app].values() for op in ops if op.key == key)
        else:
            candidates = links[app].get(name, ())
        result = []
        for op in candidates:
            readers = [spec["operation"] for spec in (op.inspection, (op.invocation_contract or {}).get("row_inspection"))
                       if spec and spec.get("operation")]
            result.append({"operation":op.key, "requires_approval":op.mutates_project,
                           "inspection_candidates":readers, "requires_contract_validation":True})
        return result
    needle = str(query).strip().casefold()
    offset, limit = max(0, int(offset)), max(0, int(limit))
    host = str(host).strip().casefold()
    if host == "garden":
        host = "tech_connector"

    def typed():
        for item in operation_coverage()["operations"]:
            app, key = item["host"], item["operation"]
            yield app, key, dict(item, route="registered", kind="operation")

    def native():
        registry = dcc_operation_registry("tech_connector")
        for op in native_editor_operation_catalog().values():
            key = "editor." + op.method
            yield "tech_connector", op.key, {"kind": "native_editor", "signature": op.signature,
                "mutates_project": op.mutates_project, "same_method": key if key in registry else None,
                "route": "native_editor"}

    def wrappers():
        for app, rows in discover_dcc_api_catalog(hosts=[host] if host else None)["hosts"].items():
            for item in rows:
                name = item["entry_point"]
                yield app, name, {"kind": "function", "signature": item["signature"],
                    "route": "resolve_indexed_schema"}

    streams = {
        "typed": typed, "native": native, "wrappers": wrappers,
        "actions": lambda: (("tech_connector", a["action_type"], dict(a, route="action_handler"))
                            for a in default_action_handler_registry().ownership_map()),
        "project": lambda: _symbols(root, issues), "registry": lambda: _canonical(root, issues),
        "reflection": lambda: _reflection(root, issues), "mcp": lambda: _mcp(mcp_listings or {}, issues),
        "vendor": lambda: ((r["host"], r["name"], dict(r, route="documentation_only"))
                           for r in iter_api_references(host)),
    }
    selected = list(streams) if layers is None else list(dict.fromkeys([layers] if isinstance(layers, str) else layers))
    if set(selected) - streams.keys():
        raise ValueError("Unknown capability layer")
    rows, matched = [], 0
    for layer in selected:
        sources[layer] = 0
        try:
            for app, name, detail in streams[layer]():
                if host and host != app.casefold():
                    continue
                sources[layer] += 1
                by_host[app][layer] += 1
                if "source_state" in detail:
                    states[layer + "." + detail["source_state"]] += 1
                names = [str(name or "").casefold(), str(detail.get("id") or "").casefold()]
                if needle and not any(needle == label if exact else needle in label for label in names):
                    continue
                if offset <= matched < offset + limit:
                    row = {**detail, "name": name, "host": app, "layer": layer}
                    if layer != "typed":
                        row["registered_candidates"] = evidence_candidates(app, name, layer, detail)
                        row["recovery"] = "review_registered_contract" if row["registered_candidates"] else "requires_explicit_evidence"
                        if layer == "wrappers":
                            row["same_callable"] = [op["operation"] for op in row["registered_candidates"]]
                    rows.append(row)
                matched += 1
        except (sqlite3.Error, OSError, ValueError) as exc:
            issues[layer] = type(exc).__name__
    return {"schema": "tech_connector.capability_inventory.v1", "by_layer": dict(sources),
            "by_host": {k: dict(v) for k, v in by_host.items()}, "source_states": dict(states),
            "issues": issues, "matched_records": matched, "rows": rows,
            "next_offset": offset + len(rows) if rows and offset + len(rows) < matched else None,
            "live_verified": False, "execution_authority": False,
            "count_basis": "Overlapping source records. Versions, aliases and mirrors can refer to the same behavior."}

