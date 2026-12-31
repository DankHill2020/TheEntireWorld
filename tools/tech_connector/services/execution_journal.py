"""Local dispatch receipts. No prompt, source, credentials, or raw host payloads on disk."""
from __future__ import annotations

from contextlib import ExitStack, closing, contextmanager
import hashlib
import json
import sqlite3
import time


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=True, sort_keys=True,
        default=str, separators=(",", ":")).encode()).hexdigest()


@contextmanager
def _open():
    from tech_connector.models.constants import HISTORY_DIR
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(HISTORY_DIR / "execution_receipts.sqlite3", timeout=3)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS dispatches(
            submission TEXT PRIMARY KEY, scope TEXT NOT NULL, execution TEXT NOT NULL,
            state TEXT NOT NULL, updated REAL NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS continuations(
            parent TEXT PRIMARY KEY, child TEXT UNIQUE NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS steps(
            submission TEXT NOT NULL, position INTEGER NOT NULL, action TEXT NOT NULL,
            state TEXT NOT NULL, updated REAL NOT NULL, PRIMARY KEY(submission,position))""")
        db.execute("""CREATE TABLE IF NOT EXISTS garden_targets(
            submission TEXT NOT NULL, position INTEGER NOT NULL, asset_id TEXT NOT NULL,
            PRIMARY KEY(submission,position))""")
        db.execute("""CREATE TABLE IF NOT EXISTS original_state(
            submission TEXT PRIMARY KEY, digest_json TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS measurements(
            submission TEXT NOT NULL, position INTEGER NOT NULL, baseline TEXT NOT NULL,
            PRIMARY KEY(submission,position))""")
        db.execute("""CREATE TABLE IF NOT EXISTS asset_versions(
            submission TEXT NOT NULL, asset TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(submission,asset))""")
        db.execute("""CREATE TABLE IF NOT EXISTS inspections(
            submission TEXT NOT NULL, reader TEXT NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(submission,reader))""")
        db.execute("""CREATE TABLE IF NOT EXISTS observed_states(
            submission TEXT NOT NULL, position INTEGER NOT NULL, digest TEXT NOT NULL,
            PRIMARY KEY(submission,position))""")
        db.execute("CREATE INDEX IF NOT EXISTS dispatch_expiry ON dispatches(state,updated)")
        yield db


class BusyTarget(RuntimeError):
    """Another submission still owns the host or project."""


@contextmanager
def hold_targets(graph, project_root):
    """Serialize TC writes and reconciliation across UI and headless processes.

    Lock the host even if two clients refer to it by different ports. Editors can
    share a project with a DCC, so also protect the canonical project path. Locks
    live on the open handles and the OS releases them on process termination.
    """
    import os
    from pathlib import Path
    from tech_connector.models.constants import HISTORY_DIR

    resources = set()
    snapshot = graph.get("host_session_snapshot") or {}
    for root in (project_root, snapshot.get("project_dir")):
        if root:
            resources.add(("project", os.path.normcase(str(Path(root).resolve()))))
    for action in graph.get("actions", ()):
        if action.get("type") not in {"execute_dcc", "mcp_call_tool"}:
            continue
        args = action.get("args") or {}
        host = str(args.get("host") or snapshot.get("host") or args.get("server") or "").casefold()
        if host and not (host == "tech_connector" and project_root):
            resources.add(("host", host))
    with ExitStack() as held:
        for resource in sorted(resources):
            path = HISTORY_DIR / ("execution-" + fingerprint(resource) + ".lock")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                stream = held.enter_context(path.open("a+b"))
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise BusyTarget(f"Cannot reserve the reviewed {resource[0]}. Check running edits before retrying.") from exc
        yield


class ExecutionJournal:
    """Claim one caller submission atomically before the first write.

    Interrupted submissions remain inspectable. Never infer a new approval
    from a reconnect or a changed model proposal. A deliberate new run
    has its own key even when the instruction and operations are identical.
    """
    def __init__(self, submission_id, execution_id):
        self.key = fingerprint(str(submission_id))
        self.execution_id = execution_id

    @staticmethod
    def _scope(graph, root, contracts, original_prompt=None):
        values = [root, graph.get("host_session_snapshot"), graph.get("dcc_session_ports"),
                  graph.get("actions")]
        # Identical actions can be proposed for materially different goals.
        # Scope also binds work with no independently compiled literal checks.
        scope = {key:graph[key] for key in (
            "goal", "prompt", "planning_review", "development_part", "jira_task_snapshot", "reviewed_asset_versions",
            "dcc_context_snapshots", "dcc_inspection_snapshots", "unreal_context_snapshot",
        ) if graph.get(key)}
        if original_prompt:
            scope["original_prompt"] = original_prompt
        elif graph.get("goal") or graph.get("prompt"):
            scope["original_prompt"] = graph.get("goal") or graph["prompt"]
        if scope:
            values.append(scope)
        if contracts:
            values.append(contracts)
        if graph.get("_condition_checks"):
            values.append({"conditions": graph["_condition_checks"]})
        if graph.get("_state_checks"):
            values.append({"state_checks": graph["_state_checks"]})
        if graph.get("_request_checks"):
            values.append(graph["_request_checks"])
        return fingerprint(values)

    def inspect(self, graph, root, contracts=None, *, original_prompt=None):
        with _open() as db:
            # Read one consistent receipt even if another process is finishing a step.
            db.execute("BEGIN")
            prior = db.execute("SELECT scope,execution,state FROM dispatches WHERE submission=?",
                               (self.key,)).fetchone()
            if not prior:
                return None
            baseline = db.execute("SELECT digest_json FROM original_state WHERE submission=?", (self.key,)).fetchone()
            return {"original_state":json.loads(baseline[0]) if baseline else None,
                    "prior_execution_id":prior[1], "prior_state":prior[2],
                    "scope_matches":prior[0] == self._scope(graph, root, contracts, original_prompt),
                    "asset_versions":dict(db.execute(
                        "SELECT asset,digest FROM asset_versions WHERE submission=?", (self.key,))),
                    "inspections":dict(db.execute(
                        "SELECT reader,digest FROM inspections WHERE submission=?", (self.key,))),
                    "measurements":{pos:json.loads(value) for pos,value in db.execute(
                        "SELECT position,baseline FROM measurements WHERE submission=?", (self.key,))},
                    "observed_states":dict(db.execute(
                        "SELECT position,digest FROM observed_states WHERE submission=?", (self.key,))),
                    "garden_targets":dict(db.execute(
                        "SELECT t.position,t.asset_id FROM garden_targets t JOIN steps s "
                        "ON t.submission=s.submission AND t.position=s.position "
                        "WHERE t.submission=? AND s.state='acknowledged'", (self.key,))),
                    "positions":dict(db.execute("SELECT position,state FROM steps WHERE submission=?", (self.key,)))}

    @staticmethod
    def _inherit(db, parent, child, recovery):
        # Inside the same transaction as the child claim. Even a crash before
        # the first new action leaves all inherited writes visible to recovery.
        owner = db.execute("SELECT execution,state FROM dispatches WHERE submission=?", (parent,)).fetchone()
        if not owner or owner != (recovery["prior_execution_id"], recovery["prior_state"]):
            raise ValueError("The parent submission changed during inspection.")
        db.execute("INSERT INTO continuations VALUES(?,?)", (parent, child))
        for old, new, digest in recovery["positions"]:
            row = db.execute("SELECT action,state,updated FROM steps WHERE submission=? AND position=?",
                             (parent, old)).fetchone()
            if not row or row[:2] != (digest, "acknowledged"):
                raise ValueError("The retained action is missing or changed.")
            db.execute("INSERT INTO steps VALUES(?,?,?,?,?)", (child, new, *row))
            for table, column in (("garden_targets", "asset_id"), ("measurements", "baseline"),
                                  ("observed_states", "digest")):
                db.execute(f"INSERT INTO {table} SELECT ?,?,{column} FROM {table} "
                           "WHERE submission=? AND position=?", (child, new, parent, old))
        for table, columns in (("asset_versions", "asset,digest"), ("original_state", "digest_json")):
            db.execute(f"INSERT INTO {table} SELECT ?,{columns} FROM {table} WHERE submission=?", (child, parent))
        for reader in recovery["inspections"]:
            db.execute("INSERT INTO inspections SELECT ?,reader,digest FROM inspections "
                       "WHERE submission=? AND reader=?", (child, parent, fingerprint(reader)))

    def claim(self, graph, root, contracts=None, *, original_prompt=None, recovery=None):
        scope = self._scope(graph, root, contracts, original_prompt)
        with _open() as db:
            now = time.time()
            inserted = db.execute("INSERT OR IGNORE INTO dispatches VALUES(?,?,?,?,?)",
                (self.key, scope, self.execution_id, "running", now)).rowcount
            if not inserted:
                prior, execution, state = db.execute(
                    "SELECT scope,execution,state FROM dispatches WHERE submission=?", (self.key,)).fetchone()
                return {"prior_execution_id":execution, "prior_state":state, "scope_matches":scope == prior,
                        "steps":[{"position":pos, "state":s} for pos,s in db.execute(
                            "SELECT position,state FROM steps WHERE submission=? ORDER BY position", (self.key,))]}
            if recovery is not None:
                parent = fingerprint(str(recovery["parent"]))
                if db.execute("SELECT 1 FROM continuations WHERE parent=?", (parent,)).fetchone():
                    db.rollback()
                    return {"branch_already_claimed": True}
                self._inherit(db, parent, self.key, recovery)
            # Keep the submission identity permanently. Only discard step
            # detail for old completed executions, never unresolved work.
            cutoff = now - 30*86400
            expired = "SELECT submission FROM dispatches WHERE state='completed' AND updated < ?"
            for table in ("steps", "garden_targets", "observed_states", "measurements", "inspections", "asset_versions"):
                db.execute(f"DELETE FROM {table} WHERE submission IN ({expired})", (cutoff,))
            db.execute(f"DELETE FROM original_state WHERE submission IN ({expired})",(cutoff,))
            db.execute("UPDATE dispatches SET state='archived' WHERE state='completed' AND updated < ?", (cutoff,))
        return None

    def _require_dispatch(self, db):
        # Acquire the SQLite writer lock and establish ownership atomically.
        active = db.execute("UPDATE dispatches SET updated=? WHERE submission=? "
                            "AND execution=? AND state='running' "
                            "AND NOT EXISTS(SELECT 1 FROM continuations WHERE parent=?)",
                            (time.time(), self.key, self.execution_id, self.key)).rowcount
        if active != 1:
            raise ValueError("Receipt modification requires the active submitting execution.")

    def original_state(self, digests):
        with _open() as db:
            self._require_dispatch(db)
            db.execute("INSERT INTO original_state VALUES(?,?)", (self.key,json.dumps(digests)))

    def record_inspection(self, reader_id, value):
        """Remember independently observed fields, without persisting host data."""
        digest = fingerprint(value)
        with _open() as db:
            self._require_dispatch(db)
            reader = fingerprint(reader_id)
            prior = db.execute("SELECT digest FROM inspections WHERE submission=? AND reader=?",
                               (self.key, reader)).fetchone()
            if prior:
                if prior[0] != digest:
                    raise ValueError("The retained observation changed.")
            else:
                db.execute("INSERT INTO inspections VALUES(?,?,?)", (self.key, reader, digest))
        return digest

    def checkpoint(self, position, action, state, *, receipt=None, observed_state=None, measurement=None, version=None):
        import re
        args = action.get("args") or {}
        with _open() as db:
            self._require_dispatch(db)
            db.execute("DELETE FROM garden_targets WHERE submission=? AND position=?", (self.key, position))
            db.execute("DELETE FROM observed_states WHERE submission=? AND position=?", (self.key, position))
            if measurement is not None:
                db.execute("INSERT INTO measurements VALUES(?,?,?)",
                           (self.key, position, json.dumps(measurement, allow_nan=False)))
            if version is not None:
                asset, digest = version
                if state != "acknowledged" or not re.fullmatch(r"[a-f0-9]{64}", digest):
                    raise ValueError("Only confirmed writes may advance a saved asset revision.")
                db.execute("INSERT OR REPLACE INTO asset_versions VALUES(?,?,?)",
                           (self.key, fingerprint(asset), digest))
            if observed_state is not None:
                if state != "acknowledged" or not re.fullmatch(r"[a-f0-9]{64}", observed_state):
                    raise ValueError("Expected a digest of an independently observed state.")
                db.execute("INSERT INTO observed_states VALUES(?,?,?)", (self.key, position, observed_state))
            if (state == "acknowledged" and action.get("type") == "execute_dcc"
                    and args.get("host") == "tech_connector" and isinstance(receipt, dict)
                    and receipt.get("host") == args["host"] and receipt.get("operation") == args.get("operation")
                    and receipt.get("status") == "completed" and receipt.get("ok") is True
                    and not receipt.get("requires_reconciliation") and isinstance(receipt.get("result"), dict)):
                target = receipt["result"].get("asset_id")
                if isinstance(target, str) and re.fullmatch(r"tc\.asset\.[a-f0-9]{32}", target):
                    db.execute("INSERT INTO garden_targets VALUES(?,?,?)", (self.key, position, target))
            db.execute("INSERT OR REPLACE INTO steps VALUES(?,?,?,?,?)",
                       (self.key, position, fingerprint(action), state, time.time()))

    def finish(self, status):
        with _open() as db:
            self._require_dispatch(db)
            db.execute("UPDATE dispatches SET state=?,updated=? WHERE submission=? AND execution=?",
                       (status, time.time(), self.key, self.execution_id))
