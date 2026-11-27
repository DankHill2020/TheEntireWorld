"""Persistent, conflict-checked multi-user world authoring transactions."""

from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any, Iterable, Mapping
from uuid import uuid4


SCHEMA = "tech_connector.world_collaboration.v1"
TRANSACTION_SCHEMA = "tech_connector.world_collaboration_transaction.v1"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _key(target_id: str, property_path: str) -> str:
    return f"{target_id}\x1f{property_path}"


class WorldCollaborationConflict(RuntimeError):
    """Raised before mutation when a shared edit cannot be applied safely."""

    def __init__(self, conflicts: Iterable[Mapping[str, Any]]):
        self.conflicts = tuple(dict(item) for item in conflicts)
        super().__init__("World collaboration transaction conflicts with current shared state.")


class WorldCollaborationService:
    """Coordinate multiple editor processes through one atomic project journal."""

    def __init__(self, project_root: str | Path):
        self.project_root = Path(project_root).expanduser().resolve()
        self.directory = self.project_root / ".tech_connector" / "collaboration"
        self.state_path = self.directory / "world_session.json"
        self.lock_path = self.directory / "world_session.lock"
        self.checkpoint_directory = self.directory / "checkpoints"

    @contextmanager
    def _locked(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        self.lock_path.touch(exist_ok=True)
        with self.lock_path.open("r+b") as stream:
            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"0"); stream.flush()
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
                try: yield
                finally:
                    stream.seek(0); msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
                try: yield
                finally: fcntl.flock(stream.fileno(), fcntl.LOCK_UN)

    def _load(self) -> dict[str, Any]:
        if not self.state_path.is_file(): return {}
        try: value = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): return {}
        return dict(value) if isinstance(value, dict) else {}

    def _save(self, state: Mapping[str, Any]) -> None:
        payload = json.dumps(dict(state), indent=2, sort_keys=True, default=str) + "\n"
        temporary = self.state_path.with_suffix(f".{uuid4().hex}.tmp")
        temporary.write_text(payload, encoding="utf-8")
        temporary.replace(self.state_path)

    def create_session(self, name: str, owner_name: str) -> dict[str, Any]:
        session_name = str(name).strip(); display_name = str(owner_name).strip()
        if not session_name or not display_name: raise ValueError("Session and owner names are required.")
        with self._locked():
            current = self._load()
            if current.get("active"):
                raise RuntimeError("An active world collaboration session already exists for this project.")
            participant_id = uuid4().hex; created = _now()
            state = {
                "schema": SCHEMA, "session_id": uuid4().hex, "name": session_name,
                "active": True, "owner_participant_id": participant_id,
                "created_at": created, "updated_at": created, "revision": 0,
                "participants": {participant_id: {"participant_id": participant_id,
                    "display_name": display_name, "joined_at": created, "last_seen": created,
                    "connected": True}},
                "locks": {}, "objects": {}, "field_revisions": {}, "transactions": [],
            }
            self._save(state)
            return {"session_id": state["session_id"], "participant_id": participant_id,
                    "revision": 0, "state_path": str(self.state_path)}

    def join_session(self, session_id: str, display_name: str, *, participant_id: str = "") -> dict[str, Any]:
        name = str(display_name).strip()
        if not name: raise ValueError("Participant display name is required.")
        with self._locked():
            state = self._require_session(session_id); identity = str(participant_id).strip() or uuid4().hex
            now = _now(); existing = dict(state["participants"].get(identity) or {})
            state["participants"][identity] = {**existing, "participant_id": identity,
                "display_name": name, "joined_at": existing.get("joined_at", now),
                "last_seen": now, "connected": True}
            state["updated_at"] = now; self._save(state)
            return {"session_id": state["session_id"], "participant_id": identity,
                    "revision": int(state["revision"]), "state_path": str(self.state_path)}

    def leave_session(self, session_id: str, participant_id: str) -> dict[str, Any]:
        with self._locked():
            state = self._require_participant(session_id, participant_id)
            state["participants"][participant_id]["connected"] = False
            state["participants"][participant_id]["last_seen"] = _now()
            released = [target for target, row in state["locks"].items()
                        if row.get("participant_id") == participant_id]
            for target in released: state["locks"].pop(target, None)
            state["updated_at"] = _now(); self._save(state)
            return {"status": "left", "released_locks": released, "revision": int(state["revision"])}

    def acquire_lock(self, session_id: str, participant_id: str, target_id: str) -> dict[str, Any]:
        target = str(target_id).strip()
        if not target: raise ValueError("A target ID is required.")
        with self._locked():
            state = self._require_participant(session_id, participant_id); existing = state["locks"].get(target)
            if existing and existing.get("participant_id") != participant_id:
                raise WorldCollaborationConflict(({"code": "target_locked", "target_id": target,
                    "owner_participant_id": existing.get("participant_id")},))
            state["locks"][target] = {"participant_id": participant_id,
                "acquired_revision": int(state["revision"]), "acquired_at": _now()}
            self._touch(state, participant_id); self._save(state)
            return {"status": "acquired", "target_id": target, "participant_id": participant_id,
                    "revision": int(state["revision"])}

    def release_lock(self, session_id: str, participant_id: str, target_id: str) -> dict[str, Any]:
        with self._locked():
            state = self._require_participant(session_id, participant_id); existing = state["locks"].get(target_id)
            if existing and existing.get("participant_id") != participant_id:
                raise WorldCollaborationConflict(({"code": "lock_owned_by_other", "target_id": target_id,
                    "owner_participant_id": existing.get("participant_id")},))
            released = state["locks"].pop(target_id, None) is not None
            self._touch(state, participant_id); self._save(state)
            return {"status": "released" if released else "not_locked", "target_id": target_id,
                    "revision": int(state["revision"])}

    def submit_transaction(
        self, session_id: str, participant_id: str, operations: Iterable[Mapping[str, Any]], *,
        base_revision: int, summary: str = "Shared world edit", require_locks: bool = False,
    ) -> dict[str, Any]:
        edits = [self._normalize_operation(item) for item in operations]
        if not edits: raise ValueError("A collaboration transaction requires at least one operation.")
        if len(edits) > 1000: raise ValueError("A collaboration transaction supports at most 1000 operations.")
        if len({_key(item["target_id"], item["property_path"]) for item in edits}) != len(edits):
            raise ValueError("A collaboration transaction cannot edit the same property twice.")
        with self._locked():
            state = self._require_participant(session_id, participant_id); current = int(state["revision"])
            base = int(base_revision)
            if base < 0 or base > current: raise ValueError("Base revision is outside the current session history.")
            conflicts: list[dict[str, Any]] = []
            for edit in edits:
                target = edit["target_id"]; field = _key(target, edit["property_path"])
                lock = state["locks"].get(target)
                if lock and lock.get("participant_id") != participant_id:
                    conflicts.append({"code": "target_locked", "target_id": target,
                                      "property_path": edit["property_path"],
                                      "owner_participant_id": lock.get("participant_id")})
                elif require_locks and (not lock or lock.get("participant_id") != participant_id):
                    conflicts.append({"code": "lock_required", "target_id": target,
                                      "property_path": edit["property_path"]})
                previous = dict(state["field_revisions"].get(field) or {})
                if int(previous.get("revision", 0)) > base and previous.get("participant_id") != participant_id:
                    conflicts.append({"code": "property_changed_since_base", "target_id": target,
                                      "property_path": edit["property_path"],
                                      "changed_revision": previous.get("revision"),
                                      "changed_by": previous.get("participant_id")})
            if conflicts: raise WorldCollaborationConflict(conflicts)
            revision = current + 1; before: list[dict[str, Any]] = []
            for edit in edits:
                fields = state["objects"].setdefault(edit["target_id"], {})
                existed = edit["property_path"] in fields
                before.append({"target_id": edit["target_id"], "property_path": edit["property_path"],
                               "existed": existed, "value": deepcopy(fields.get(edit["property_path"]))})
                if edit["operation"] == "delete": fields.pop(edit["property_path"], None)
                else: fields[edit["property_path"]] = deepcopy(edit["value"])
                state["field_revisions"][_key(edit["target_id"], edit["property_path"])] = {
                    "revision": revision, "participant_id": participant_id}
            transaction_id = uuid4().hex
            row = {"schema": TRANSACTION_SCHEMA, "transaction_id": transaction_id,
                   "revision": revision, "base_revision": base, "participant_id": participant_id,
                   "summary": str(summary).strip() or "Shared world edit", "created_at": _now(),
                   "operations": deepcopy(edits), "before": before, "status": "applied"}
            state["revision"] = revision; state["transactions"].append(row)
            state["transactions"] = state["transactions"][-5000:]
            self._touch(state, participant_id); self._save(state)
            return {"status": "applied", "transaction_id": transaction_id,
                    "revision": revision, "merged_from_revision": base,
                    "operation_count": len(edits), "state_hash": self._state_hash(state)}

    def undo_transaction(self, session_id: str, participant_id: str, transaction_id: str) -> dict[str, Any]:
        with self._locked():
            state = self._require_participant(session_id, participant_id)
            transaction = next((row for row in reversed(state["transactions"])
                                if row.get("transaction_id") == transaction_id), None)
            if not transaction or transaction.get("status") != "applied":
                raise ValueError("The requested applied transaction is unavailable.")
            if (transaction.get("participant_id") != participant_id and
                    state.get("owner_participant_id") != participant_id):
                raise PermissionError("Only the transaction author or session owner may undo this shared edit.")
            conflicts = []
            for edit in transaction["operations"]:
                revision = dict(state["field_revisions"].get(_key(edit["target_id"], edit["property_path"])) or {})
                if int(revision.get("revision", 0)) != int(transaction["revision"]):
                    conflicts.append({"code": "property_changed_after_transaction",
                                      "target_id": edit["target_id"], "property_path": edit["property_path"]})
            if conflicts: raise WorldCollaborationConflict(conflicts)
            revision = int(state["revision"]) + 1
            for prior in transaction["before"]:
                fields = state["objects"].setdefault(prior["target_id"], {})
                if prior["existed"]: fields[prior["property_path"]] = deepcopy(prior["value"])
                else: fields.pop(prior["property_path"], None)
                state["field_revisions"][_key(prior["target_id"], prior["property_path"])] = {
                    "revision": revision, "participant_id": participant_id}
            transaction["status"] = "undone"; transaction["undone_at"] = _now()
            transaction["undone_by"] = participant_id; state["revision"] = revision
            self._touch(state, participant_id); self._save(state)
            return {"status": "undone", "transaction_id": transaction_id,
                    "revision": revision, "state_hash": self._state_hash(state)}

    def snapshot(self, session_id: str) -> dict[str, Any]:
        with self._locked():
            state = self._require_session(session_id)
            return deepcopy(state) | {"state_hash": self._state_hash(state),
                                      "state_path": str(self.state_path)}

    def write_checkpoint(self, session_id: str, participant_id: str, name: str) -> dict[str, Any]:
        label = "".join(character if character.isalnum() or character in "-_" else "_"
                        for character in str(name).strip())[:80]
        if not label: raise ValueError("A checkpoint name is required.")
        with self._locked():
            state = self._require_participant(session_id, participant_id)
            self.checkpoint_directory.mkdir(parents=True, exist_ok=True)
            path = self.checkpoint_directory / f"{int(state['revision']):08d}_{label}.json"
            if path.exists():
                raise FileExistsError("A collaboration checkpoint with this revision and name already exists.")
            payload = deepcopy(state) | {"checkpoint_name": str(name), "checkpointed_at": _now(),
                                         "state_hash": self._state_hash(state)}
            path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            return {"status": "written", "revision": int(state["revision"]),
                    "state_hash": payload["state_hash"], "checkpoint_path": str(path)}

    def _require_session(self, session_id: str) -> dict[str, Any]:
        state = self._load()
        if state.get("schema") != SCHEMA or not state.get("active"):
            raise RuntimeError("No active world collaboration session exists.")
        if str(state.get("session_id")) != str(session_id):
            raise PermissionError("The collaboration session ID does not match this project.")
        return state

    def _require_participant(self, session_id: str, participant_id: str) -> dict[str, Any]:
        state = self._require_session(session_id); participant = state["participants"].get(participant_id)
        if not participant or not participant.get("connected"):
            raise PermissionError("The participant is not connected to this collaboration session.")
        return state

    @staticmethod
    def _touch(state: dict[str, Any], participant_id: str) -> None:
        now = _now(); state["updated_at"] = now
        state["participants"][participant_id]["last_seen"] = now

    @staticmethod
    def _normalize_operation(value: Mapping[str, Any]) -> dict[str, Any]:
        row = dict(value); target = str(row.get("target_id") or "").strip()
        path = str(row.get("property_path") or "").strip(); operation = str(row.get("operation") or "set").strip().lower()
        if not target or len(target) > 256 or not path or len(path) > 512:
            raise ValueError("Each operation requires bounded target_id and property_path values.")
        if operation not in {"set", "delete"}: raise ValueError("Operation must be set or delete.")
        return {"target_id": target, "property_path": path, "operation": operation,
                "value": deepcopy(row.get("value"))}

    @staticmethod
    def _state_hash(state: Mapping[str, Any]) -> str:
        canonical = json.dumps(state.get("objects") or {}, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["SCHEMA", "TRANSACTION_SCHEMA", "WorldCollaborationConflict", "WorldCollaborationService"]
