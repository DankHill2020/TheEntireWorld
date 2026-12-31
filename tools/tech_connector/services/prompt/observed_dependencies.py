"""Short-lived hints from independently checked host dependencies.

Keep only registered operation and input names. Never replay a graph, infer
permission, bind arguments or supply a past outcome as evidence for a new run.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from collections import OrderedDict
from threading import Lock
from time import monotonic


def _signature(host, key):
    from tech_connector.game_engine.integration.dcc_operation_service import registered_dcc_operation

    if not key or key.startswith(("script.", "native_api.", "api.")):
        return None
    op = registered_dcc_operation(host, key)
    if not op or not op.mutates_project:
        return None
    identity = [getattr(op, field, None) for field in (
        "function", "input_schema", "required", "optional", "invocation_contract", "inspection")]
    return hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode()).digest()


def _references(value, depth=0):
    if depth > 8:
        return
    if isinstance(value, dict):
        if set(value) == {"from_action", "result_path"}:
            if isinstance(value["from_action"], str) and value["result_path"]:
                yield value["from_action"]
            return
        for item in value.values():
            yield from _references(item, depth+1)
    elif isinstance(value, list):
        for item in value:
            yield from _references(item, depth+1)


class ObservedDependencies:
    """Learn ordering only after two runs with distinct inputs pass readback."""

    def __init__(self):
        self._lock = Lock()
        self._salt = secrets.token_bytes(32)
        self._entries = OrderedDict()

    def observe(self, graph, report):
        review = graph.get("planning_review") or {}
        actions = graph.get("actions") or []
        if (not 3 <= len(actions) <= 40 or report.get("status") != "completed"
                or not report["validation"].get("valid") or review.get("status") != "verified"
                or any(row.get("status") != "covered" for row in review.get("coverage", []))):
            return 0
        trace = {row["id"]: row for row in report["action_trace"]}
        if len(actions) != len(trace):
            return 0
        host, writers, linked, seen = None, {}, [], set()
        for action in actions:
            aid, args = action["id"], action["args"]
            row = trace[aid]
            host = host or args.get("host")
            params = args.get("params") or {}
            op = args.get("operation")
            if (not host or host != args.get("host") or host != row["host"]
                    or row["operation"] != op or row["status"] != "completed"
                    or row.get("requires_reconciliation") or row.get("failure_category")
                    or action.get("source") != "canonical_prompt_plan"
                    or params.get("dry_run") or not report["results"][aid].get("ok")):
                return 0
            if action["type"] == "query_dcc":
                if (row["checks_total"] > 0 and row["checks_total"] == row["checks_passed"]
                        and report["results"][aid].get("observed_outcomes")):
                    seen.update(ref for ref in _references(params) if ref in writers)
                continue
            if action["type"] != "execute_dcc" or not action.get("requires_approval"):
                return 0
            stamp = _signature(host, op)
            if not stamp:
                return 0
            for key, val in params.items():
                if not isinstance(key,str) or not key.isidentifier() or len(key)>64:
                    continue
                for ref in _references(val):
                    if ref in writers and writers[ref][0] != op:
                        linked.append((host, *writers[ref], op, stamp, key))
            writers[aid] = (op, stamp)
        if not linked or not set(writers) <= seen:
            return 0
        # Per-process keyed digests detect replays. Neither the prompt nor
        # parameter values are retained, logged or included in a future plan.
        snapshot = json.dumps([a["args"]["params"] for a in actions if a["id"] in writers],
                              sort_keys=True, separators=(",", ":")).encode()
        fingerprint = hashlib.blake2b(snapshot, digest_size=16, key=self._salt).digest()
        now = monotonic()
        with self._lock:
            for key in set(linked):
                first, previous, active, when = self._entries.pop(key,(None,None,False,now))
                if now - when > 1800:
                    first, previous, active = None, None, False
                run = report["execution_id"]
                active = active or (bool(first) and first != run and previous != fingerprint)
                self._entries[key] = (first or run, previous or fingerprint, active, now)
            while len(self._entries) > 96:
                self._entries.popitem(last=False)
        return len(set(linked))

    def hints(self, host, bindings):
        with self._lock:
            candidates = [key for key, (_, _, ready, when) in reversed(self._entries.items())
                          if ready and key[0] == host and monotonic()-when < 1800]
        if not candidates:
            return []
        ids = {row["fixed_arguments"]["operation"]: key for key, row in bindings.items()
               if row.get("action_type") == "execute_dcc" and row.get("fixed_arguments",{}).get("operation")}
        hints = []
        for _, src, old_src, dst, old_dst, name in candidates:
            if (src in ids and dst in ids and
                    name in bindings[ids[dst]]["args_schema"].get("properties", {})
                    and _signature(host,src) == old_src and _signature(host,dst) == old_dst):
                hints.append({"producer":ids[src], "consumer":ids[dst], "input":name})
                if len(hints) == 3:
                    break
        return hints


observations = ObservedDependencies()
