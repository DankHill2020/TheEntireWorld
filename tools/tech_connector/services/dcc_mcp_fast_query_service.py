"""Deterministic, read-only MCP queries that do not need an agent plan."""

from __future__ import annotations

import re
from typing import Any

from tech_connector.services.dcc_transport_service import (
    dcc_transport_preference,
    external_mcp_providers,
)
from tech_connector.services.native_mcp_client_service import NativeMcpClientService


_MUTATION_WORDS = re.compile(
    r"\b(?:select|set|change|create|make|delete|remove|rename|move|rotate|scale|"
    r"export|import|save|open|close|assign|connect|disconnect|run|execute)\b",
    re.IGNORECASE,
)

_HOST_ALIASES = {
    "maya": ("maya",),
    "blender": ("blender",),
    "unreal": ("unreal", "ue5", "unreal engine"),
    "houdini": ("houdini",),
    "motionbuilder": ("motionbuilder", "motion builder", "mobu"),
    "unity": ("unity",),
    "3dsmax": ("3ds max", "3dsmax"),
    "substance_painter": ("substance painter", "painter"),
    "photoshop": ("photoshop",),
    "gimp": ("gimp",),
    "godot": ("godot",),
}

_INTENT_TOOLS = {
    "selection": ("selection.get", "get_selection", "selection", "get_scene_info"),
    "status": ("health.check", "status", "get_addon_status", "connection.status"),
    "scene_info": ("scene.info", "get_scene_info", "scene.status", "scene.snapshot"),
    "nodes": ("nodes.list", "list_nodes", "objects.list", "get_scene_info"),
    "time": ("animation.get_time_range", "timeline.get", "current_time", "get_scene_info"),
}


def resolve_fast_mcp_dcc_query(
    prompt: str,
    settings: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Resolve only high-confidence, zero-argument, read-only DCC questions."""
    text = " ".join(str(prompt or "").strip().split())
    lower = text.casefold().replace("’", "'")
    if not text or _MUTATION_WORDS.search(lower):
        return None
    host = next(
        (
            name
            for name, aliases in _HOST_ALIASES.items()
            if any(re.search(rf"\b{re.escape(alias)}\b", lower) for alias in aliases)
        ),
        "",
    )
    if not host:
        return None
    selection_query = bool(
        re.search(r"\bwhat(?:'s| is) selected\b", lower)
        or re.search(r"\bcurrent (?:\w+ )?selection\b", lower)
        or re.search(r"\bselection\b", lower)
    )
    if selection_query:
        intent = "selection"
    elif re.search(r"\b(?:connected|connection|health|status|ready)\b", lower):
        intent = "status"
    elif re.search(r"\b(?:scene info|scene status|what(?:'s| is) (?:in|open in) the scene)\b", lower):
        intent = "scene_info"
    elif re.search(r"\b(?:list|show|what).*\b(?:nodes|objects|actors)\b", lower):
        intent = "nodes"
    elif re.search(r"\b(?:current frame|current time|time range|playback range)\b", lower):
        intent = "time"
    else:
        return None
    preference = dcc_transport_preference(settings, host)
    if not preference.startswith("mcp:"):
        return None
    server = preference[4:]
    provider = next(
        (
            item
            for item in external_mcp_providers(settings, host)
            if str(item.get("server") or "") == server
        ),
        None,
    )
    if provider is None:
        return None
    return {
        "host": host,
        "host_label": host.replace("_", " ").title().replace("3Dsmax", "3ds Max"),
        "server": server,
        "config": str(provider["config"]),
        "tool_candidates": list(_INTENT_TOOLS[intent]),
        "arguments": {},
        "result_key": "selection" if intent == "selection" else "result",
    }


def execute_fast_mcp_dcc_query(query: dict[str, Any]) -> dict[str, Any]:
    """Execute a resolved read-only query in one MCP session."""
    client = NativeMcpClientService(str(query["config"]))
    listing = client.list_tools(str(query["server"]), timeout=8.0)
    if not listing.get("ok"):
        return {
            **dict(listing),
            "host": str(query.get("host") or ""),
            "host_label": str(query.get("host_label") or "DCC"),
            "result_key": str(query.get("result_key") or "result"),
        }
    by_normalized_name = {
        re.sub(r"[^a-z0-9]+", ".", str(item.get("name") or "").casefold()).strip("."): item
        for item in listing.get("tools") or []
    }
    descriptor = None
    for candidate in query.get("tool_candidates") or []:
        normalized = re.sub(r"[^a-z0-9]+", ".", str(candidate).casefold()).strip(".")
        descriptor = by_normalized_name.get(normalized)
        if descriptor is not None:
            break
        descriptor = next(
            (item for name, item in by_normalized_name.items() if name.endswith(f".{normalized}")),
            None,
        )
        if descriptor is not None:
            break
    if descriptor is None:
        return {
            "ok": False,
            "host": str(query.get("host") or ""),
            "host_label": str(query.get("host_label") or "DCC"),
            "result_key": str(query.get("result_key") or "result"),
            "error": "The connected MCP does not expose a direct read-only tool for this request.",
        }
    receipt = client.call_tool(
        str(query["server"]),
        str(descriptor.get("name") or ""),
        dict(query.get("arguments") or {}),
        timeout=8.0,
        require_read_only=True,
    )
    result = dict(receipt)
    result["host"] = str(query.get("host") or "")
    result["host_label"] = str(query.get("host_label") or query.get("host") or "DCC")
    result["result_key"] = str(query.get("result_key") or "result")
    return result


def format_fast_mcp_dcc_result(result: dict[str, Any]) -> str:
    """Format a compact user answer from an MCP receipt."""
    label = str(result.get("host_label") or "DCC")
    if not result.get("ok"):
        return f"Could not read {label} through MCP: {result.get('error') or 'The MCP server did not answer.'}"
    structured = result.get("structured_content")
    key = str(result.get("result_key") or "result")
    value = structured.get(key) if isinstance(structured, dict) else None
    if value is None and isinstance(structured, dict):
        nested = structured.get("result")
        value = nested.get(key) if isinstance(nested, dict) else nested
    if value is None:
        for item in result.get("content") or []:
            if isinstance(item, dict) and item.get("text"):
                return str(item["text"])
    if isinstance(value, (list, tuple)):
        return f"{label} selection: " + (", ".join(str(item) for item in value) if value else "Nothing selected")
    return f"{label} {key}: {value if value is not None else 'No result returned'}"
