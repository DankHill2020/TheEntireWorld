"""Durable handoff from prompt execution to the live native editor workspace."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import time
import uuid
from typing import Any, Mapping


EDITOR_NAVIGATION_SCHEMA = "tech_connector.editor_navigation_request.v1"
NAVIGATION_METHODS = {
    "open_native_asset": "open_asset", "load_native_level": "load_level",
    "open_native_content_browser": "open_content_browser", "open_native_window": "open_window",
    "open_native_graph": "open_graph", "open_native_function": "open_function",
}
EDITOR_NAVIGATION_ACTIONS = frozenset(NAVIGATION_METHODS.values())
_REVIEW = ContextVar("navigation_review", default=None)


def _encode(request):
    return (json.dumps(request, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _request(action, payload):
    return {"schema": EDITOR_NAVIGATION_SCHEMA, "request_id": f"nav-{uuid.uuid4().hex}",
            "action": action, "payload": dict(payload), "created_at": time.time()}


@contextmanager
def review_handoff(project_root, method, arguments):
    """Confirm the exact queue entry, without claiming the live editor opened a tab."""
    from tech_connector.services.state_inspection import inspect_project_output

    if _REVIEW.get() is not None:
        raise ValueError("Cannot replace another editor handoff.")
    queue = EditorNavigationRequestService(project_root)
    expected = _request(NAVIGATION_METHODS[method], {key: str(value) for key, value in arguments.items()})
    filename = expected["request_id"] + ".json"
    pending, processed = queue.queue / filename, queue.processed / filename
    if os.path.lexists(pending) or os.path.lexists(processed):
        raise ValueError("The editor handoff identifier is already occupied.")
    token = _REVIEW.set((queue.project_root, expected))
    try:
        yield
    finally:
        _REVIEW.reset(token)
    target = processed if os.path.lexists(processed) else pending
    actual = bytearray()
    inspect_project_output(queue.project_root, str(target), capture=actual)
    peer = pending if target == processed else processed
    if actual != _encode(expected) or not os.path.lexists(target) or os.path.lexists(peer):
        raise ValueError("The expected editor handoff is absent, changed or duplicated.")


class EditorNavigationRequestService:
    def __init__(self, project_root: str | Path) -> None:
        self.project_root = Path(project_root).expanduser().resolve()
        self.queue = self.project_root / ".tech_connector" / "editor_navigation" / "pending"
        self.processed = self.project_root / ".tech_connector" / "editor_navigation" / "processed"

    def enqueue(self, action: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        resolved = str(action).casefold()
        if resolved not in EDITOR_NAVIGATION_ACTIONS:
            raise ValueError(f"Unsupported editor navigation action: {action}")
        from tech_connector.services.project_edit.publication import write_reviewed_file

        review = _REVIEW.get()
        if review is None:
            request = _request(resolved, payload)
        else:
            root, request = review
            if root != self.project_root or request["action"] != resolved or request["payload"] != dict(payload):
                raise ValueError("Editor handoff differs from the requested project, action or payload.")
        filename = request["request_id"] + ".json"
        if os.path.lexists(self.processed / filename):
            raise ValueError("The editor already claimed this request.")
        write_reviewed_file(self.queue / filename, None, _encode(request))
        return {**request, "payload": dict(request["payload"])}

    def claim(self, *, limit: int = 20) -> tuple[dict[str, Any], ...]:
        from tech_connector.services.project_edit.publication import write_reviewed_file

        limit = max(0, int(limit))
        if not limit or not self.queue.is_dir():
            return ()
        self.processed.mkdir(parents=True, exist_ok=True)
        requests = []
        # A damaged or already claimed entry must not consume a delivery slot.
        # Keep conflicting bytes available for inspection and tolerate a peer
        # removing its claim between enumeration, stat and read.
        candidates = []
        for path in self.queue.glob("*.json"):
            try:
                if not os.path.lexists(self.processed / path.name):
                    candidates.append((path.lstat().st_mtime_ns, path))
            except OSError:
                continue
        for _, path in sorted(candidates, key=lambda row: row[0]):
            if len(requests) >= limit:
                break
            try:
                if path.is_symlink() or path.resolve() != path or not path.is_file():
                    continue
                original = path.read_bytes()
                request = json.loads(original)
            except (OSError, ValueError, RuntimeError):
                continue
            if (not isinstance(request, dict) or request.get("schema") != EDITOR_NAVIGATION_SCHEMA
                    or request.get("request_id") != path.stem
                    or not isinstance(request.get("payload"), dict)
                    or not isinstance(request.get("action"), str)
                    or request["action"] not in EDITOR_NAVIGATION_ACTIONS):
                continue
            try:
                # Claim exclusively, then consume only the bytes we actually read.
                # A conflicting or interrupted claim remains available for inspection.
                write_reviewed_file(self.processed / path.name, None, original)
                write_reviewed_file(path, original, None)
            except (OSError, ValueError, RuntimeError):
                continue
            requests.append(request)
        return tuple(requests)


__all__ = ["EDITOR_NAVIGATION_ACTIONS", "EDITOR_NAVIGATION_SCHEMA", "EditorNavigationRequestService"]
