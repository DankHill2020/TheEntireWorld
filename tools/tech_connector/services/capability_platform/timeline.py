from __future__ import annotations

from datetime import datetime, timezone
import json
import os
import tempfile
from threading import RLock
from pathlib import Path
from typing import Any, Mapping


_update_lock = RLock()


class CapabilityTimeline:
    """Bounded durable activity stream shared by editor, engine, and DCC hosts."""

    def __init__(self, path: str | Path, *, max_events: int = 500) -> None:
        self.path = Path(path)
        self.max_events = max(20, int(max_events))

    def append(self, event: Mapping[str, Any]) -> dict[str, Any]:
        with _update_lock:
            return self._append_event(event)

    def _append_event(self, event: Mapping[str, Any]) -> dict[str, Any]:
        rows = self.events(limit=self.max_events)
        payload = dict(event)
        payload.setdefault("occurred_at", datetime.now(timezone.utc).isoformat())
        rows.append(payload)
        rows = rows[-self.max_events:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False, mode="w", encoding="utf-8")
        temporary = Path(stream.name)
        try:
            with stream:
                json.dump(rows, stream, indent=2, sort_keys=True, default=str)
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        return payload

    def events(self, *, program_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows = json.loads(self.path.read_text(encoding="utf-8"))
        if program_id:
            rows = [row for row in rows if row.get("program_id") == program_id]
        return rows[-max(1, int(limit)):]
