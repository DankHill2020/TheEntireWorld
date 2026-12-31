"""Undo/redo and crash-recovery state for dedicated asset editors."""

from __future__ import annotations

from copy import deepcopy
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from glob import escape
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any
from uuid import uuid4


RECOVERY_SCHEMA = "tech_connector.asset_editor_recovery.v1"
_selected_draft = ContextVar("selected_asset_draft", default=None)


@contextmanager
def selected_recovery(path: Path):
    """Carry the exact Recovery Center choice through synchronous asset navigation."""
    selection = {"path": path, "restored": False}
    token = _selected_draft.set(selection)
    try:
        yield selection
    finally:
        _selected_draft.reset(token)


def _reserve_draft(path):
    """Hold an OS lease across atomic JSON replacement. Crashes release the handle."""
    lock = path.with_suffix(".lock")
    if lock.resolve() != lock or lock.is_symlink():
        raise OSError("The recovery lock was redirected.")
    stream = lock.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        stream.close()
        raise
    return stream


@dataclass(frozen=True)
class AssetEditorSnapshot:
    label: str
    values: dict[str, Any]
    created_ns: int


class AssetEditorSession:
    def __init__(self, project_root: str | Path, *, history_limit: int = 80) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.history_limit = max(2, int(history_limit))
        self.asset_id = ""
        self.source_hash = ""
        self._history: list[AssetEditorSnapshot] = []
        self._cursor = -1
        self.saved_cursor = -1
        self._lease = None
        self._draft_path = None

    def _release_draft(self) -> None:
        if self._lease is not None:
            self._lease.close()
            self._lease = None
        self._draft_path = None

    def __del__(self):
        if getattr(self, "_lease", None) is not None:
            self._lease.close()

    @property
    def can_undo(self) -> bool:
        return self._cursor > 0

    @property
    def can_redo(self) -> bool:
        return 0 <= self._cursor < len(self._history) - 1

    @property
    def dirty(self) -> bool:
        return self._cursor != self.saved_cursor

    @property
    def undo_label(self) -> str:
        return self._history[self._cursor].label if self.can_undo else ""

    @property
    def redo_label(self) -> str:
        return self._history[self._cursor + 1].label if self.can_redo else ""

    def begin(self, asset_id: str, source_hash: str, values: dict[str, Any]) -> dict[str, Any] | None:
        self._release_draft()
        self.asset_id = str(asset_id)
        self.source_hash = str(source_hash)
        snapshot = AssetEditorSnapshot("Open Asset", deepcopy(values), time.time_ns())
        self._history = [snapshot]
        self._cursor = 0
        self.saved_cursor = 0
        recovery = self._claim_recovery()
        if recovery is None:
            return None
        recovered = dict(recovery.get("values") or {})
        if recovered == values:
            self.clear_recovery()
            return None
        self.record(recovered, "Recover Autosave")
        selection = _selected_draft.get()
        if selection is not None and selection["path"] == self.recovery_path:
            selection["restored"] = True
        return deepcopy(recovered)

    def record(self, values: dict[str, Any], label: str) -> bool:
        current = self._history[self._cursor].values if self._cursor >= 0 else None
        if current == values:
            return False
        # Editing after undo discards the redo branch, including a saved snapshot
        # that used to have the same index as the incoming edit.
        if self.saved_cursor > self._cursor:
            self.saved_cursor = -1
        del self._history[self._cursor + 1:]
        self._history.append(AssetEditorSnapshot(str(label), deepcopy(values), time.time_ns()))
        if len(self._history) > self.history_limit:
            removed = len(self._history) - self.history_limit
            del self._history[:removed]
            self.saved_cursor = max(-1, self.saved_cursor - removed)
        self._cursor = len(self._history) - 1
        return True

    def undo(self) -> dict[str, Any] | None:
        if not self.can_undo:
            return None
        self._cursor -= 1
        return deepcopy(self._history[self._cursor].values)

    def redo(self) -> dict[str, Any] | None:
        if not self.can_redo:
            return None
        self._cursor += 1
        return deepcopy(self._history[self._cursor].values)

    def mark_saved(self, values: dict[str, Any]) -> None:
        self.record(values, "Save Asset")
        self.saved_cursor = self._cursor
        self.clear_recovery()

    def write_recovery(self, values: dict[str, Any]) -> Path | None:
        if not self.asset_id or not self.dirty:
            if self.asset_id:
                self.clear_recovery()
            return None
        path = self.recovery_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if self._lease is None:
            self._lease = _reserve_draft(path)
        payload = {
            "schema": RECOVERY_SCHEMA,
            "asset_id": self.asset_id,
            "source_hash": self.source_hash,
            "created_ns": time.time_ns(),
            "values": deepcopy(values),
        }
        handle, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.{os.getpid()}.", suffix=".tmp", dir=str(path.parent),
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                stream.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
            for attempt in range(5):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.01 * (2 ** attempt))
        finally:
            temporary.unlink(missing_ok=True)
        return path

    def read_recovery(self) -> dict[str, Any] | None:
        return self._read_draft(self.recovery_path)

    def _claim_recovery(self) -> dict[str, Any] | None:
        base = self._legacy_path
        selection = _selected_draft.get()
        if selection is None:
            candidates = [base, *base.parent.glob(escape(base.stem) + ".*.json")]
        else:
            candidates = [selection["path"]]
        match = None
        for candidate in candidates:
            if (candidate.parent != base.parent or candidate.suffix != ".json"
                    or not candidate.is_file() or candidate.resolve() != candidate):
                continue
            try:
                lease = _reserve_draft(candidate)
            except OSError:
                continue  # A live editor can still be changing this draft.
            payload = self._read_draft(candidate)
            if payload is None:
                lease.close()
                continue
            if match is not None:
                # Two abandoned drafts require a choice in Recovery Center.
                lease.close()
                self._release_draft()
                return None
            self._lease, self._draft_path, match = lease, candidate, payload
        return match

    def _read_draft(self, path: Path) -> dict[str, Any] | None:
        if not path.is_file() or path.resolve() != path:
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if (
            not isinstance(payload, dict)
            or payload.get("schema") != RECOVERY_SCHEMA
            or payload.get("asset_id") != self.asset_id
            or payload.get("source_hash") != self.source_hash
            or not isinstance(payload.get("values"), dict)
        ):
            return None
        return payload

    def clear_recovery(self) -> None:
        if self._lease is None:
            return
        path = self.recovery_path
        try:
            path.unlink(missing_ok=True)
            self._release_draft()
            path.with_suffix(".lock").unlink(missing_ok=True)
        except OSError:
            pass

    @property
    def recovery_path(self) -> Path:
        if self._draft_path is None:
            base = self._legacy_path
            self._draft_path = base.with_name(f"{base.stem}.{uuid4().hex}.json")
        return self._draft_path

    @property
    def _legacy_path(self) -> Path:
        safe_id = self.asset_id.replace(":", "_").replace("/", "_").replace("\\", "_") or "unbound"
        return self.project_root / ".tech_connector" / "recovery" / "assets" / f"{safe_id}.json"
