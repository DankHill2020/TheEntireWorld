"""Persistent change-session history for Tech Connector code edits.

This stores enough information to undo the last accepted AI edit even after the
UI has closed and reopened. It is intentionally local-only and simple JSON.
"""

from __future__ import annotations

import json
import os
import tempfile
from uuid import uuid4
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from tech_connector.services.project_edit.publication import (
    PublishedWriteError, RecoveryRequired, write_reviewed_file,
)

try:
    from tech_connector.models.constants import APP_ROOT
except Exception:  # fallback for older builds
    APP_ROOT = Path.cwd()


HISTORY_DIR = Path(APP_ROOT) / ".ai_studio" / "change_history"
ACTIVE_SESSION_PATH = HISTORY_DIR / "latest_change_session.json"


def _write_text_atomically(path: Path, content: str | Mapping[str, str | None]) -> None:
    """Write private history metadata or restore a reviewed source version.

    :param path: Destination path.
    :param content: Complete text content.
    :return: None.
    """

    if isinstance(content, Mapping):
        write_reviewed_file(path, content["before"], content["after"])
        return
    # Only private session metadata uses unconditional replacement.
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.tech-connector-",
        suffix=".tmp",
        dir=str(path.parent),
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline=None) as stream:
            descriptor = None  # fdopen now owns it, even if a later replace fails.
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
    finally:
        if descriptor is not None:
            os.close(descriptor)
        temporary_path.unlink(missing_ok=True)


@dataclass
class FileSnapshot:
    path: str
    action: str
    before: str
    after: str


@dataclass
class ChangeSession:
    session_id: str
    created_at: str
    summary: str
    files: list[FileSnapshot]


def _now_id() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f_") + uuid4().hex


def ensure_history_dir() -> Path:
    """Ensure the local change-history directory exists.

    :return: Change-history directory.
    """

    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    return HISTORY_DIR


def create_change_session(pending_changes: dict[str, dict[str, Any]], summary: str = "AI code changes") -> ChangeSession:
    """Capture proposed changes before they are written.

    :param pending_changes: Changes keyed by destination path.
    :param summary: Human-readable session summary.
    :return: In-memory change session.
    """

    files: list[FileSnapshot] = []
    for raw_path, data in pending_changes.items():
        path = str(Path(raw_path).resolve())
        action = str(data.get("action") or "modify")
        after = data.get("current")
        if after is None:
            after = data.get("new_content")
        before = data.get("original")
        if before is None:
            before = data.get("original_content")
        if action == "modify" and before is None:
            try:
                before = Path(path).read_text(encoding="utf-8", errors="replace")
            except Exception:
                before = ""
        files.append(FileSnapshot(path=path, action=action, before=str(before or ""), after=str(after or "")))
    return ChangeSession(
        session_id=_now_id(),
        created_at=datetime.now().isoformat(timespec="seconds"),
        summary=summary,
        files=files,
    )


def save_change_session(session: ChangeSession) -> Path:
    """Persist a change session and make it the active undo target.

    :param session: Change session to save.
    :return: Saved session path.
    """

    ensure_history_dir()
    path = HISTORY_DIR / f"{session.session_id}.json"
    if path.parent != HISTORY_DIR or path == ACTIVE_SESSION_PATH or path.exists():
        raise ValueError("Expected a new change session in the history directory.")
    try:
        previous = ACTIVE_SESSION_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        previous = None
    payload = asdict(session)
    if previous is not None:
        payload["previous_session"] = Path(json.loads(previous)["path"]).name
    _write_text_atomically(path, json.dumps(payload, indent=2))
    write_reviewed_file(ACTIVE_SESSION_PATH, previous, json.dumps({"path": str(path)}, indent=2))
    return path


def load_change_session(path: str | Path | None = None) -> ChangeSession | None:
    """Load an explicit or active change session.

    :param path: Optional saved session path.
    :return: Loaded session or None.
    """

    active = path is None
    try:
        if active:
            pointer = json.loads(ACTIVE_SESSION_PATH.read_text(encoding="utf-8"))
            path = pointer["path"]
        p = Path(path)
        seen = set()
        while p not in seen:
            seen.add(p)
            if active and (p.parent != HISTORY_DIR or p == ACTIVE_SESSION_PATH or p.is_symlink()):
                return None
            data = json.loads(p.read_text(encoding="utf-8"))
            # Explicit paths remain available for inspection even after rollback.
            if active and data.get("rolled_back"):
                previous = data.get("previous_session")
                if not previous or Path(previous).name != previous:
                    return None
                p = HISTORY_DIR / previous
                continue
            return ChangeSession(
                session_id=data.get("session_id") or p.stem,
                created_at=data.get("created_at") or "",
                summary=data.get("summary") or "",
                files=[FileSnapshot(**item) for item in data.get("files", [])],
            )
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return None


def deactivate_change_session(session: ChangeSession) -> None:
    """Retire only this record. Another process may already own the latest pointer."""
    path = HISTORY_DIR / f"{session.session_id}.json"
    if path.parent != HISTORY_DIR or path == ACTIVE_SESSION_PATH:
        raise ValueError("Invalid change history path.")
    original = path.read_text(encoding="utf-8")
    data = json.loads(original)
    if data.get("session_id") != session.session_id:
        raise ValueError("Change history now refers to a different session.")
    if not data.get("rolled_back"):
        data["rolled_back"] = True
        write_reviewed_file(path, original, json.dumps(data, indent=2))


def undo_change_session(
    session: ChangeSession | None = None,
    *,
    force: bool = False,
) -> tuple[bool, str, list[str]]:
    """Undo a change session without overwriting newer user changes.

    :param session: Change session to undo, or the latest saved session.
    :param force: Whether to overwrite content changed after the session.
    :return: Success flag, message, and changed paths.
    """
    session = session or load_change_session()
    if not session:
        return False, "No saved change session found.", []

    ordered_files = list(reversed(session.files))
    conflicts: list[str] = []
    if force is not True:
        for item in ordered_files:
            path = Path(item.path)
            try:
                if path.is_symlink() or path.resolve() != path.absolute():
                    conflicts.append(f"{path}: undo destination was redirected.")
                    continue
                if item.action == "create":
                    if (
                        path.exists()
                        and path.read_text(encoding="utf-8", errors="replace")
                        != item.after
                    ):
                        conflicts.append(
                            f"{path}: changed after the AI edit; refusing to remove it."
                        )
                elif not path.exists():
                    conflicts.append(
                        f"{path}: removed after the AI edit; refusing to recreate it."
                    )
                elif (
                    path.read_text(encoding="utf-8", errors="replace")
                    != item.after
                ):
                    conflicts.append(
                        f"{path}: changed after the AI edit; refusing to overwrite it."
                    )
            except Exception as exc:
                conflicts.append(f"{path}: could not verify current content: {exc}")
    if conflicts:
        return False, "Undo refused before changing files:\n" + "\n".join(conflicts), []

    changed: list[str] = []
    rollback_snapshots: list[tuple[Path, str | None, str | None]] = []
    try:
        for item in ordered_files:
            path = Path(item.path)
            if path.is_symlink() or path.resolve() != path.absolute():
                raise RuntimeError(f"{path}: undo destination was redirected.")
            current = path.read_text(encoding="utf-8") if path.exists() else None
            if item.action == "create" and current is None:
                continue
            if force is not True and current != item.after:
                raise RuntimeError(f"{path}: changed while undo was starting.")
            restored = None if item.action == "create" else item.before
            try:
                _write_text_atomically(path, {"before": current, "after": restored})
            except PublishedWriteError:
                rollback_snapshots.append((path, restored, current))
                raise
            rollback_snapshots.append((path, restored, current))
            changed.append(str(path))
    except Exception as exc:
        rollback_errors: list[str] = []
        for path, restored, previous in reversed(rollback_snapshots):
            try:
                _write_text_atomically(path, {"before": restored, "after": previous})
            except Exception as rollback_exc:
                rollback_errors.append(f"{path}: {rollback_exc}")
        if rollback_errors or isinstance(exc, RecoveryRequired):
            return (
                False,
                "Undo failed and rollback was incomplete:\n"
                + str(exc)
                + "\n"
                + "\n".join(rollback_errors),
                changed,
            )
        return False, f"Undo failed and was rolled back:\n{exc}", []

    return True, f"Undid change session {session.session_id}.", changed


def list_change_sessions(limit: int = 25) -> list[Path]:
    """List saved sessions without including the active pointer file.

    :param limit: Maximum number of sessions.
    :return: Session paths ordered newest first.
    """

    ensure_history_dir()
    sessions = [
        path for path in HISTORY_DIR.glob("*.json")
        if path.resolve() != ACTIVE_SESSION_PATH.resolve()
    ]
    return sorted(sessions, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
