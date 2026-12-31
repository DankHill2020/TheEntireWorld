"""Bounded background observations through existing bridges and intelligence.

Inventory hints are deliberately separate from executable edit fingerprints.
One worker services all watched hosts. No UI calls, models, project-wide asset
loads, history accumulation, or persistent database connections are involved.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
import threading
import time


def read_project_context_batch(host, port, *, cursor=0, focus=()):
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    if host == "unreal":
        from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
        ok, raw = UnrealBridge(forced_port=port).call(
            "tech_connector.bridges.unreal.unreal_semantic_index_collector.collect_project_context_batch",
            kwargs={"cursor": cursor, "batch_size": 128, "detail_paths": list(focus)[:2]},
            timeout=5, retries=0)
        value = json.loads(raw) if isinstance(raw, str) else raw
        if not ok:
            raise RuntimeError(str(value)[:400])
        return value
    facade = HostMcpFacade(host)
    selected = facade.select_session(port)
    if not selected.get("ok"):
        raise RuntimeError(selected.get("error"))
    if host == "blender":
        receipt = facade.run_operation("scene.project_context", {"cursor": cursor, "batch_size": 128, "focus": list(focus)[:2]}, timeout=5)
        if not receipt.get("ok"):
            raise RuntimeError(receipt.get("error") or "Project context read failed")
        return receipt["result"]
    # Other bridges retain their existing scene-query implementation. This is
    # explicitly inventory-only coverage, not invented vendor dependency data.
    bridge = facade.bridge
    info = bridge.session_info(port=port, timeout=3)
    if not info.get("ok"):
        raise RuntimeError(info.get("error") or "Host session unavailable")
    code = getattr(bridge, "get_scene_objects_code", None)
    if not callable(code):
        raise RuntimeError("This bridge has no background scene inventory adapter")
    raw = facade._execute_native_inspection(code(), 3)
    if isinstance(raw, dict):
        raw = raw.get("objects", raw.get("nodes", raw.get("result")))
    if not isinstance(raw, list) or len(raw) > 5000:
        raise ValueError("Host did not return a bounded scene object inventory")
    names = sorted({str(item.get("name") or item.get("path") or "") if isinstance(item, dict) else str(item) for item in raw})
    selected = names[cursor:cursor + 128]
    return {"ok": True, "host": host, "identity": {key: info[key] for key in
        ("pid", "session_id", "scene", "project") if key in info}, "cursor": cursor,
        "next_cursor": cursor + len(selected), "complete": cursor + len(selected) >= len(names),
        "catalog_revision": hashlib.sha256(json.dumps(names).encode()).hexdigest(),
        "records": [{"key": name, "name": name, "kind": "scene_object", "dependencies": [],
            "fingerprint": hashlib.sha256(name.encode()).hexdigest()} for name in selected],
        "coverage": "Scene object inventory only; relationships and implementation require focused live inspection.",
        "authorizes_edits": False}


def _merge_unreal_observations(registry, detail):
    """Combine independent registry and focused observations of one package."""
    dependencies = list(registry.get("dependencies", []))
    for edge in detail.get("dependencies", []):
        if edge not in dependencies:
            dependencies.append(edge)
    fingerprints = [registry["fingerprint"], detail["fingerprint"]]
    return {**registry, "registry_tags": registry.get("properties", {}),
            "focused_kind": detail.get("kind"), "properties": detail.get("properties", {}),
            "dependencies": dependencies,
            "fingerprint": hashlib.sha256(json.dumps(fingerprints).encode()).hexdigest()}


class ProjectContextMonitor:
    MAX_HOSTS = 16
    MAX_ASSETS = 5000
    MAX_BYTES = 5 * 1024 * 1024
    MAX_TOTAL_BYTES = 16 * 1024 * 1024

    def __init__(self, *, reader=read_project_context_batch, interval=2.0, clock=time.monotonic, persist=True):
        self.reader, self.interval, self.clock, self.persist = reader, max(1.0, interval), clock, persist
        self._lock = threading.RLock()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._states, self._thread = {}, None

    def watch(self, host, port, *, project_root=None, focus=(), background=True):
        from tech_connector.services.host_mcp_facade_service import MCP_HOSTS
        if host == "tech_connector":
            if int(port) != 0 or not project_root:
                raise ValueError("Native context requires a selected project and port zero")
        elif host not in MCP_HOSTS or not 0 < int(port) < 65536:
            raise ValueError("Select a supported host and a valid bridge port")
        key = (host, int(port))
        with self._lock:
            if key not in self._states:
                if len(self._states) >= self.MAX_HOSTS:
                    oldest = min(self._states, key=lambda k: self._states[k]["touched"])
                    self._states.pop(oldest)
                self._states[key] = {"host": host, "port": int(port), "cursor": 0, "seen": set(),
                    "records": {}, "identity": None, "generation": 0, "status": "syncing", "next": 0,
                    "last_ok": 0, "failures": 0, "polls": 0, "busy": False, "focus": [], "bytes": 0,
                    "retire_previous": True, "complete_cycle": False}
            state = self._states[key]
            state["touched"] = self.clock()
            if project_root:
                root = str(Path(project_root).resolve())
                if state.get("project_root") not in (None, root):
                    state.update(generation=state["generation"] + 1, status="syncing", records={}, bytes=0, pending={}, pending_bytes=0,
                        cursor=0, seen=set(), next=0, complete_cycle=False, retire_previous=True)
                state["project_root"] = root
            state["focus"] = list(dict.fromkeys(list(focus) + state["focus"]))[:2]
            if background and (self._thread is None or not self._thread.is_alive()):
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="tc-project-context", daemon=True)
                self._thread.start()
        self._wake.set()
        return self.status(host, port)

    def unwatch(self, host, port=None):
        with self._lock:
            for key in list(self._states):
                if key[0] == host and (port is None or key[1] == int(port)):
                    self._states.pop(key)

    def invalidate(self, host, port=None):
        with self._lock:
            for key, state in self._states.items():
                if key[0] == host and (port is None or key[1] == int(port)):
                    state.update(generation=state["generation"] + 1, status="stale", next=0, cursor=0,
                        seen=set(), complete_cycle=False, pending={}, pending_bytes=0)
        self._wake.set()

    def refresh(self, host, port):
        key = (host, int(port))
        with self._lock:
            state = self._states.get(key)
            if state is None or state["busy"]:
                return self.status(host, port)
            state["busy"] = True
            poll_started = self.clock()
            generation, cursor, focus = state["generation"], state["cursor"], list(state["focus"])
        try:
            if host == "tech_connector":
                from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
                value = AssetDatabase.read_context_batch(Path(state["project_root"]) / ".tech_connector" / "assets.sqlite3", cursor=cursor)
            else:
                value = self.reader(host, int(port), cursor=cursor, focus=focus)
            if not isinstance(value, dict) or value.get("ok") is not True or value.get("host") != host or not value.get("identity"):
                raise ValueError("Host returned no trustworthy project inventory identity")
            records = value.get("records")
            if (not isinstance(records, list) or len(records) > 256 or value.get("cursor") != cursor
                    or value.get("next_cursor") != cursor + len(records)
                    or not isinstance(value.get("complete"), bool) or not records and not value["complete"]):
                raise ValueError("Host returned an invalid project inventory page")
            if len(json.dumps(value, default=str).encode()) > self.MAX_BYTES:
                raise ValueError("Project context response exceeded its memory budget")
            focused = value.get("focused_records", [])
            if not isinstance(focused, list) or len(focused) > 2:
                raise ValueError("Host exceeded the focused context budget")
            selected = value.get("selected") or []
            if not isinstance(selected, list) or not all(isinstance(item, str) for item in selected):
                raise ValueError("Invalid selection evidence")
            for row in records + focused:
                path = row.get("key")
                if not isinstance(path, str) or not path or len(path) > 1024 or not row.get("fingerprint"):
                    raise ValueError("Host returned duplicate or invalid asset identities")
                dependencies = row.get("dependencies", [])
                if not isinstance(dependencies, list) or len(dependencies) > 64 or any(
                        not isinstance(item.get("target"), str) for item in dependencies):
                    raise ValueError("Invalid dependency evidence")
            if len({row["key"] for row in records}) != len(records):
                raise ValueError("Host returned duplicate asset identities")
            with self._lock:
                if self._states.get(key) is not state or state["generation"] != generation:
                    return self.status(host, port)
                if state["identity"] is not None and state["identity"] != value["identity"]:
                    state.update(records={}, bytes=0, seen=set(), cursor=0, generation=generation + 1,
                        status="syncing", pending={}, pending_bytes=0, identity=value["identity"], next=0, last_ok=0, complete_cycle=False, retire_previous=True)
                    return self.status(host, port)
                revision = value.get("catalog_revision")
                if cursor and revision != state.get("catalog_revision"):
                    state.update(cursor=0, seen=set(), next=0, status="syncing", complete_cycle=False, pending={}, pending_bytes=0)
                    return self.status(host, port)
                if cursor == 0:
                    state["catalog_revision"] = revision
                state["identity"] = copy.deepcopy(value["identity"])
                # Publish exactly one revision. A page cannot refresh the age
                # of an asset from the previous sweep, including deleted rows.
                pending = state.get("pending", {}) if cursor else {}
                current = dict(pending.get("records", {}))
                details = dict(pending.get("unreal_details", {}))
                if cursor and state["seen"].intersection(row["key"] for row in records):
                    raise ValueError("Inventory pages overlap. Restarting the inventory read.")
                # Unreal repeats deep observations on every page. Its registry
                # hashes the package metadata, while the focused reader hashes
                # implementation details. Compare revisions in each stream
                # before joining them, regardless of the package's page.
                for rows, destination in ((records, current), (focused, details if host == "unreal" else current)):
                    for row in rows:
                        prior = destination.get(row["key"])
                        if prior and prior["fingerprint"] != row["fingerprint"]:
                            raise ValueError("Conflicting records for one asset identity")
                        destination[row["key"]] = copy.deepcopy(row)
                if value["complete"]:
                    for path, detail in details.items():
                        current[path] = _merge_unreal_observations(current[path], detail) if path in current else detail
                pending = {"records": current, "unreal_details": details}
                size = len(json.dumps(current if value["complete"] else pending, default=str).encode())
                if len(current.keys() | details.keys()) > self.MAX_ASSETS or size > self.MAX_BYTES:
                    raise ValueError("Project inventory exceeds the bounded live-context capacity; narrow its scope")
                while (sum(item["bytes"] + item.get("pending_bytes", 0)
                           for other, item in self._states.items() if other != key)
                       + size + state["bytes"] > self.MAX_TOTAL_BYTES):
                    others = [other for other in self._states if other != key]
                    if not others:
                        raise ValueError("Project inventory exceeds the total context memory budget")
                    self._states.pop(min(others, key=lambda other: self._states[other]["touched"]))
                if not value["complete"]:
                    state.update(pending=pending, pending_bytes=size, cursor=value["next_cursor"],
                                 seen=state["seen"].union(row["key"] for row in records),
                                 status="syncing", next=self.clock() + self.interval,
                                 polls=state["polls"] + 1, failures=0, error="")
                    return self.status(host, port)
                updated = [row for name, row in current.items() if state["records"].get(name) != row]
                removed = list(state["records"].keys() - current.keys())
                # Persist changes before publishing them. The worker owns its
                # connection; failed persistence leaves the old view stale.
                self._persist(state, updated, removed)
                state.update(records=current, bytes=size, pending={}, pending_bytes=0, seen=set(),
                    cursor=0, status="ready", complete_cycle=True, published_revision=revision,
                    coverage=value.get("coverage", "inventory"), selected=list(value.get("selected", [])),
                    last_ok=self.clock(), last_cycle=self.clock(),
                    last_poll_ms=round((self.clock() - poll_started) * 1000, 3),
                    next=self.clock() + self.interval, failures=0, error="", polls=state["polls"] + 1)
                return self.status(host, port)
        except Exception as exc:
            with self._lock:
                if self._states.get(key) is state and state["generation"] == generation:
                    failures = min(state["failures"] + 1, 6)
                    state.update(status="stale", error=str(exc)[:400], failures=failures,
                        next=self.clock() + min(60, self.interval * 2 ** failures), cursor=0, seen=set(), complete_cycle=False, pending={}, pending_bytes=0)
            return self.status(host, port)
        finally:
            with self._lock:
                state["busy"] = False

    def _persist(self, state, updated, removed):
        root = state.get("project_root")
        if not self.persist or not root or not (updated or removed or state.get("retire_previous")):
            return
        from tech_connector.bridges.unreal.unreal_intelligence import resolve_db_path
        from tech_connector.dcc_intelligence.store import IntelligenceStore
        store = IntelligenceStore(resolve_db_path(root))
        try:
            identity = state["identity"]
            scope = f"{state['host']}:{state['port']}"
            # Session isolation also applies to unsaved scenes and two projects
            # opened on the same endpoint at different times.
            suffix = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:16]
            project = store.upsert_project(state["host"], scope, Path(root) / ".live-context" / (scope.replace(":", "-") + "-" + suffix))
            store.apply_live_project_context(project.id, state["host"], scope, updated, removed)
            state["retire_previous"] = False
        finally:
            store.close()

    def status(self, host=None, port=None):
        with self._lock:
            rows = []
            for (name, number), state in self._states.items():
                if host is not None and (name != host or port is not None and number != int(port)):
                    continue
                age = max(0, self.clock() - state["last_ok"]) if state["last_ok"] else None
                rows.append({"host": name, "port": number, "status": state["status"], "age_seconds": age,
                    "asset_count": len(state["records"]), "bytes": state["bytes"] + state.get("pending_bytes", 0), "polls": state["polls"],
                    "cursor": state["cursor"], "identity": copy.deepcopy(state["identity"]),
                    "coverage": state.get("coverage", ""), "error": state.get("error", "")})
                rows[-1]["last_poll_ms"] = state.get("last_poll_ms")
            return {"schema": "tech_connector.continuous_project_context.v1", "sessions": rows,
                "worker_running": bool(self._thread and self._thread.is_alive()), "authorizes_edits": False}

    def context(self, host, port, query="", *, max_chars=8000):
        with self._lock:
            state = self._states.get((host, int(port)))
            if (state is None or not state["complete_cycle"] or self.clock() - state["last_ok"] > 15
                    or state["status"] not in {"ready", "syncing"}
                    or state.get("catalog_revision") != state.get("published_revision")):
                return {}
            # Published rows are replaced, never edited in place. Rank outside
            # the monitor lock, then confirm the revision before returning.
            records = state["records"]
            generation = state["generation"]
            selected = set(state.get("selected", []))
            value = {"host": host, "session_port": int(port), "identity": copy.deepcopy(state["identity"]),
                "age_seconds": self.clock() - state["last_ok"], "total_assets": len(records),
                "coverage": state["coverage"], "catalog_revision":state.get("published_revision"),
                "refresh_in_progress": state["status"] == "syncing",
                "authorizes_edits": False, "assets": [], "omitted_assets":len(records),
                "omitted_selected_count":len(selected), "omitted_selected":[]}
        terms = set(re.findall(r"[\w./:-]+", query.casefold()))
        def rank(row):
            exact = any(str(row.get(k) or "").casefold() in terms for k in ("key","name","native_name"))
            description = json.dumps(row).casefold() if terms else ""
            return not exact, row["key"] not in selected, -sum(t in description for t in terms if len(t) >= 3), row["key"]
        # json.dumps defaults to ASCII escaping. Charge separators and
        # metadata too, without serializing the growing context for each row.
        room = max_chars - len(json.dumps(value))
        if room < 0:
            return {}
        for row in sorted(records.values(), key=rank):
            if room < 32:
                break
            display = {**row, "context_key": row["key"], "native_name": row.get("native_name", row.get("name", row["key"]))}
            display.pop("key", None)
            display["dependencies"] = [{"context_target": item["target"],
                "native_name": records.get(item["target"], {}).get("native_name",
                    records.get(item["target"], {}).get("name", item["target"])),
                "relation": item.get("relation", "dependency")} for item in row.get("dependencies", [])]
            cost = len(json.dumps(display)) + (2 if value["assets"] else 0)
            if cost <= room:
                room -= cost
                value["assets"].append(display)
                selected.discard(row["key"])
        value["omitted_assets"] -= len(value["assets"])
        value["omitted_selected_count"] = len(selected)
        for name in sorted(selected):
            cost = len(json.dumps(name)) + 2
            if cost > room:
                break
            room -= cost
            value["omitted_selected"].append(name)
        with self._lock:
            if (self._states.get((host, int(port))) is not state or state["generation"] != generation
                    or state["records"] is not records or not state["complete_cycle"]
                    or state.get("catalog_revision") != value["catalog_revision"]
                    or self.clock() - state["last_ok"] > 15):
                return {}
        return copy.deepcopy(value)

    def _run(self):
        while not self._stop.is_set():
            with self._lock:
                now = self.clock()
                expired = [key for key, state in self._states.items() if now - state["touched"] > 1800]
                for key in expired:
                    self._states.pop(key)
                due = [key for key, state in self._states.items() if state["next"] <= now]
            for host, port in due:
                if self._stop.is_set():
                    break
                self.refresh(host, port)
            self._wake.wait(.5)
            self._wake.clear()

    def close(self, timeout=.2):
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=max(0, timeout))


_monitor = None
_monitor_lock = threading.Lock()


def project_context_monitor():
    global _monitor
    with _monitor_lock:
        if _monitor is None:
            _monitor = ProjectContextMonitor()
        return _monitor
