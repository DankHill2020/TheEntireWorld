"""Durable handoff from prompt execution to the live native editor workspace."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
import uuid
from typing import Any, Mapping


EDITOR_NAVIGATION_SCHEMA = "tech_connector.editor_navigation_request.v1"
EDITOR_NAVIGATION_ACTIONS = frozenset({
    "open_asset", "load_level", "open_content_browser", "open_window",
    "open_graph", "open_function",
})


class EditorNavigationRequestService:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.queue = self.project_root / ".tech_connector" / "editor_navigation" / "pending"
        self.processed = self.project_root / ".tech_connector" / "editor_navigation" / "processed"

    def enqueue(self, action: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        resolved = str(action).casefold()
        if resolved not in EDITOR_NAVIGATION_ACTIONS:
            raise ValueError(f"Unsupported editor navigation action: {action}")
        request = {
            "schema": EDITOR_NAVIGATION_SCHEMA, "request_id": f"nav-{uuid.uuid4().hex}",
            "action": resolved, "payload": dict(payload), "created_at": time.time(),
        }
        self.queue.mkdir(parents=True, exist_ok=True)
        destination = self.queue / f"{request['request_id']}.json"
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(request, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, destination)
        return request

    def claim(self, *, limit: int = 20) -> tuple[dict[str, Any], ...]:
        if not self.queue.is_dir(): return ()
        self.processed.mkdir(parents=True, exist_ok=True)
        requests = []
        for path in sorted(self.queue.glob("*.json"), key=lambda item: item.stat().st_mtime_ns)[:max(0, int(limit))]:
            try:
                request = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if request.get("schema") != EDITOR_NAVIGATION_SCHEMA: continue
            try: os.replace(path, self.processed / path.name)
            except OSError: continue
            requests.append(request)
        return tuple(requests)


__all__ = ["EDITOR_NAVIGATION_ACTIONS", "EDITOR_NAVIGATION_SCHEMA", "EditorNavigationRequestService"]
