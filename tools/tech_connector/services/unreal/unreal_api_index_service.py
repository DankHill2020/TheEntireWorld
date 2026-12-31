from __future__ import annotations

"""Canonical discovery for Tech Connector's Unreal Python API indexes.

The checked-in Epic documentation cache is the offline source of truth. A
project-local SQLite reflection index can enrich it when Unreal is running,
but callers must not report the API index as missing merely because that
optional live database has not been populated for the current working folder.
"""

from functools import lru_cache
import logging
import json
import os
from pathlib import Path
from typing import Any

from tech_connector.services.official_api_reference_service import (
    INDEX_PATH,
    iter_api_member_references,
)


TOOLS_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_VERSION = "5.8"
DEFAULT_CACHE_ROOT = TOOLS_ROOT / "tech_connector" / "data" / "unreal_docs" / "cache"
INDEX_FILENAME = "parsed_index_v1.json"
MEMBERS_FILENAME = "parsed_members_v1.json"


def resolve_unreal_api_cache_root() -> Path:
    """Return the single canonical root for cached Unreal API documentation."""
    override = os.environ.get("TECH_CONNECTOR_UNREAL_API_CACHE", "").strip()
    return Path(override).expanduser().resolve() if override else DEFAULT_CACHE_ROOT


def resolve_unreal_api_index_path(version: str = DEFAULT_VERSION) -> Path:
    return resolve_unreal_api_cache_root() / str(version) / INDEX_FILENAME


def resolve_unreal_api_members_path(version: str = DEFAULT_VERSION) -> Path:
    return resolve_unreal_api_cache_root() / str(version) / MEMBERS_FILENAME


def _read_records(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    records = payload.get("records") if isinstance(payload, dict) else []
    return [dict(row) for row in (records or []) if isinstance(row, dict)]


@lru_cache(maxsize=8)
def load_cached_unreal_api_records(version: str = DEFAULT_VERSION) -> dict[str, dict[str, Any]]:
    """Prefer parsed signatures, then fill gaps with version-matched Epic references."""
    rows: dict[str, dict[str, Any]] = {}
    for source_kind, path in (
        ("official_docs_index", resolve_unreal_api_index_path(version)),
        ("official_docs_member", resolve_unreal_api_members_path(version)),
    ):
        for record in _read_records(path):
            qualified_name = str(record.get("qualified_name") or "").strip()
            if not qualified_name:
                continue
            row = dict(record)
            row["qualified_name"] = qualified_name
            row["source_kind"] = source_kind
            row["docs_version"] = str(version)
            row["cache_file"] = str(path)
            rows[qualified_name] = row

    # A custom cache is an isolated snapshot. Never mix in bundled definitions.
    if rows and resolve_unreal_api_cache_root() == DEFAULT_CACHE_ROOT:
        member_file = str(INDEX_PATH.with_name("api_members_unreal.json"))
        try:
            for member in iter_api_member_references("unreal"):
                name = member["name"]
                if member["version"] != str(version) or name in rows or not name.startswith("unreal."):
                    continue
                rows[name] = {
                    "qualified_name": name,
                    "object_type": member["family"],
                    "title": name,
                    "url": member["url"],
                    "source_kind": "official_docs_reference",
                    "docs_version": member["version"],
                    "cache_file": member_file,
                    "requires_live_schema": True,
                    "signature": "",
                    "summary": "",
                }
        except (OSError, ValueError, TypeError, KeyError) as exc:
            logging.getLogger(__name__).warning("Unreal supplemental API index unavailable: %s", exc)
    return rows


def resolve_cached_unreal_api_item(
    qualified_name: str,
    version: str = DEFAULT_VERSION,
) -> dict[str, Any] | None:
    return load_cached_unreal_api_records(str(version)).get(str(qualified_name or "").strip())


def unreal_api_index_status(version: str = DEFAULT_VERSION) -> dict[str, Any]:
    version = str(version)
    index_path = resolve_unreal_api_index_path(version)
    members_path = resolve_unreal_api_members_path(version)
    records = load_cached_unreal_api_records(version)
    return {
        "available": bool(records),
        "version": version,
        "record_count": len(records),
        "cache_root": str(resolve_unreal_api_cache_root()),
        "index_file": str(index_path),
        "member_file": str(members_path),
        "index_file_exists": index_path.is_file(),
        "member_file_exists": members_path.is_file(),
        "source": "checked_in_official_epic_docs_cache",
        "override_environment_variable": "TECH_CONNECTOR_UNREAL_API_CACHE",
    }


__all__ = [
    "DEFAULT_VERSION",
    "load_cached_unreal_api_records",
    "resolve_cached_unreal_api_item",
    "resolve_unreal_api_cache_root",
    "resolve_unreal_api_index_path",
    "resolve_unreal_api_members_path",
    "unreal_api_index_status",
]
