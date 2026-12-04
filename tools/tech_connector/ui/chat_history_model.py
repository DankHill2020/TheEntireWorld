"""Read-only presentation metadata for locally saved chat threads."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
import json
from pathlib import Path
import re
from typing import Any, Iterable


@dataclass(frozen=True)
class ChatHistoryEntry:
    """Small, display-ready summary of a saved conversation."""

    filename: str
    title: str
    preview: str
    group: str
    timestamp: datetime
    message_count: int
    route_label: str
    pinned: bool = False

    @property
    def search_text(self) -> str:
        return " ".join(
            (self.title, self.preview, self.route_label, self.filename)
        ).casefold()


def _text_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        return "\n".join(part for part in parts if part)
    if value is None:
        return ""
    return str(value)


def _messages(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        rows = payload.get("messages") or payload.get("session") or []
        if isinstance(rows, list):
            return [item for item in rows if isinstance(item, dict)]
    return []


def _collapse_preview(text: str, *, limit: int = 112) -> str:
    text = re.sub(r"```.*?```", " Code attachment ", text or "", flags=re.DOTALL)
    text = re.sub(r"[#*_`>|]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .,-")
    if len(text) <= limit:
        return text
    shortened = text[: limit + 1].rsplit(" ", 1)[0].rstrip(" .,-")
    return (shortened or text[:limit]).rstrip() + "..."


def _filename_parts(path: Path) -> tuple[datetime, str]:
    match = re.match(
        r"^chat_(\d{8})_(\d{6})(?:_(.+))?$",
        path.stem,
        flags=re.IGNORECASE,
    )
    if match:
        date_text, time_text, slug = match.groups()
        try:
            timestamp = datetime.strptime(date_text + time_text, "%Y%m%d%H%M%S")
        except ValueError:
            timestamp = datetime.fromtimestamp(path.stat().st_mtime)
        title = (slug or "Conversation").replace("_", " ").strip().title()
        return timestamp, title
    return (
        datetime.fromtimestamp(path.stat().st_mtime),
        path.stem.replace("_", " ").strip().title(),
    )


def _conversation_title(messages: Iterable[dict[str, Any]], fallback: str) -> str:
    for message in messages:
        if "user" not in str(message.get("role") or "").casefold():
            continue
        candidate = _collapse_preview(_text_content(message.get("content")), limit=72)
        if len(candidate) >= 8:
            return candidate[:1].upper() + candidate[1:]
    return fallback or "New Conversation"


def _conversation_preview(messages: Iterable[dict[str, Any]]) -> str:
    rows = list(messages)
    for preferred in ("assistant", "user"):
        for message in reversed(rows):
            role = str(message.get("role") or "").casefold()
            if preferred not in role:
                continue
            candidate = _collapse_preview(_text_content(message.get("content")))
            if candidate:
                return candidate
    return "Saved conversation"


def _route_label(messages: Iterable[dict[str, Any]]) -> str:
    route_fields = []
    for message in messages:
        for key in ("model", "provider", "route", "session"):
            value = message.get(key)
            if value:
                route_fields.append(str(value))
        metadata = message.get("metadata")
        if isinstance(metadata, dict):
            route_fields.append(json.dumps(metadata, default=str))
    evidence = " ".join(route_fields).casefold()
    if any(token in evidence for token in ("ollama", "qwen", "local model", '"local"')):
        return "LOCAL"
    if any(
        token in evidence
        for token in ("openai", "anthropic", "claude", "gemini", "codex", "cloud model")
    ):
        return "CLOUD"
    return ""


def history_group(timestamp: datetime, *, now: datetime | None = None) -> str:
    now = now or datetime.now()
    today = now.date()
    day = timestamp.date()
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    if day >= today - timedelta(days=7):
        return "Previous 7 days"
    if day.year == today.year:
        return timestamp.strftime("%B")
    return timestamp.strftime("%Y")


def load_chat_history_entry(
    path: Path,
    *,
    now: datetime | None = None,
) -> ChatHistoryEntry:
    """Load one legacy or envelope-style chat file without modifying it."""

    timestamp, fallback_title = _filename_parts(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        payload = []
    messages = _messages(payload)
    return ChatHistoryEntry(
        filename=path.name,
        title=_conversation_title(messages, fallback_title),
        preview=_conversation_preview(messages),
        group=history_group(timestamp, now=now),
        timestamp=timestamp,
        message_count=len(messages),
        route_label=_route_label(messages),
    )


def load_history_metadata(history_dir: Path) -> dict[str, dict[str, Any]]:
    """Return optional UI metadata without changing conversation payloads."""

    path = history_dir / ".chat_history_metadata.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        str(filename): dict(value)
        for filename, value in payload.items()
        if isinstance(value, dict)
    }


def save_history_metadata(
    history_dir: Path,
    metadata: dict[str, dict[str, Any]],
) -> None:
    """Atomically save history presentation metadata beside local chats."""

    history_dir.mkdir(parents=True, exist_ok=True)
    path = history_dir / ".chat_history_metadata.json"
    temporary = history_dir / ".chat_history_metadata.json.tmp"
    cleaned = {
        filename: value
        for filename, value in metadata.items()
        if value and isinstance(value, dict)
    }
    temporary.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
    temporary.replace(path)


def apply_history_metadata(
    entry: ChatHistoryEntry,
    metadata: dict[str, Any] | None,
) -> ChatHistoryEntry:
    values = metadata or {}
    title = re.sub(r"\s+", " ", str(values.get("title") or "")).strip()
    return replace(
        entry,
        title=title[:96] or entry.title,
        pinned=bool(values.get("pinned", False)),
        group="Pinned" if values.get("pinned", False) else entry.group,
    )


def filter_history_entries(
    entries: Iterable[ChatHistoryEntry],
    query: str,
) -> list[ChatHistoryEntry]:
    words = [word.casefold() for word in re.findall(r"\S+", query or "")]
    if not words:
        return list(entries)
    return [entry for entry in entries if all(word in entry.search_text for word in words)]


def select_history_paths(
    paths: Iterable[Path],
    metadata: dict[str, dict[str, Any]],
    query: str,
    *,
    warm_limit: int = 260,
) -> list[Path]:
    """Bound initial history hydration while preserving search and pinned rows.

    Chat filenames are timestamp-prefixed, so sorting names gives the newest
    ordinary conversations without opening or stat-ing every JSON file. A
    text search still loads the complete collection because message previews
    are part of the searchable surface.
    """
    rows = list(paths)
    if str(query or "").strip():
        return rows
    pinned_names = {
        str(filename)
        for filename, values in (metadata or {}).items()
        if isinstance(values, dict) and bool(values.get("pinned"))
    }
    pinned = [path for path in rows if path.name in pinned_names]
    newest = sorted(rows, key=lambda path: path.name.casefold(), reverse=True)[: max(1, int(warm_limit))]
    selected = {path.name: path for path in newest}
    selected.update({path.name: path for path in pinned})
    return list(selected.values())
