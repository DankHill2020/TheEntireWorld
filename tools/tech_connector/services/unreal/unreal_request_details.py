"""Read asset paths, names, colors and editor navigation targets from Unreal requests."""

from __future__ import annotations

import re
from typing import Any


def normalize_unreal_package_path(path: str, default_name: str = "Asset") -> str:
    if not path:
        return f"/Game/{default_name}"
    p = path.replace("\\", "/").strip().strip("\"'")
    if p.endswith("/") and len(p) > 1:
        p = p.rstrip("/")
    lower = p.lower()
    mounted_content_path = bool(
        re.match(r"^/[A-Za-z][A-Za-z0-9_]*/[^/]+", p)
    )
    if not mounted_content_path and not any(
        lower.startswith(root) for root in ("/game", "/engine", "/script", "/plugin")
    ):
        if any(lower.startswith(root) for root in ("game/", "engine/", "script/", "plugin/")):
            p = "/" + p
        elif p.lower() in {"game", "engine", "script", "plugin"}:
            p = f"/{p.capitalize()}/{default_name}"
        else:
            p = f"/Game/{p}"
    if p.lower() in {"/game", "/engine", "/script", "/plugin"}:
        p = f"{p}/{default_name}"
    elif p.count("/") == 1:
        p = f"{p}/{default_name}"
    return p


def normalize_unreal_folder_path(path: str) -> str:
    if not path:
        return "/Game"
    p = path.replace("\\", "/").strip().strip("\"'")
    if not p:
        return "/Game"
    lower = p.lower()
    if not any(lower.startswith(root) for root in ("/game", "/engine", "/plugin")):
        if lower.startswith(("game/", "engine/", "plugin/")):
            p = "/" + p
        else:
            p = "/Game/" + p.lstrip("/")
    return p.rstrip("/") or "/Game"


def extract_unreal_package_like_path(text: str) -> str:
    match = re.search(r"['\"]((?:/Game|/Engine|/Plugin)/[^'\"]+)['\"]", text or "", re.IGNORECASE)
    if match:
        return match.group(1).strip()
    match = re.search(r"((?:/Game|/Engine|/Plugin)/[A-Za-z0-9_./-]+)", text or "", re.IGNORECASE)
    if match:
        return match.group(1).rstrip(".,;:)")
    return ""


def extract_unreal_asset_name(text: str) -> str:
    match = re.search(r"\b((?:ABP|BP|BPC|BPI|WBP|MI|M|T|SK|SM|NS|NE|GA|GE|IK|RT|RTG)_[A-Za-z0-9_]+)\b", text or "", re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return ""


def extract_unreal_asset_names(text: str) -> list[str]:
    names = []
    for match in re.finditer(r"\b((?:ABP|BP|BO|BPC|BPI|WBP|MI|M|T|SK|SM|NS|NE|GA|GE|IK|RT|RTG)_[A-Za-z0-9_]+)\b", text or "", re.IGNORECASE):
        name = match.group(1).strip()
        if name and name not in names:
            names.append(name)
    return names


def extract_requested_color(text: str) -> str:
    q = text or ""
    for color in (
        "orange", "red", "blue", "green", "yellow", "purple", "pink",
        "white", "black", "cyan", "magenta", "teal", "gold",
    ):
        if re.search(rf"\b{re.escape(color)}\b", q, re.IGNORECASE):
            return color
    match = re.search(r"\b(?:color|colour)\s+(?:of\s+(?:the\s+)?)?(?:effect|emitter|system|it)?\s*(?:to|=|as)?\s*([A-Za-z][A-Za-z0-9_-]*)", q, re.IGNORECASE)
    if match:
        return match.group(1).strip().lower()
    return ""


def extract_target_blueprint_name(text: str, exclude_asset: str = "") -> str:
    names = extract_unreal_asset_names(text)
    excluded = {exclude_asset.lower()} if exclude_asset else set()
    for pattern in (
        r"\b(?:import|add|attach|put|insert)\s+[A-Za-z0-9_]+\s+(?:into|to|onto|on)\s+((?:BP|BO|ABP|BPC)_[A-Za-z0-9_]+)\b",
        r"\b(?:into|to|onto|on)\s+((?:BP|BO|ABP|BPC)_[A-Za-z0-9_]+)\b",
    ):
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match:
            candidate = match.group(1).strip()
            if candidate.lower() not in excluded:
                return candidate
    for name in names:
        lower = name.lower()
        if lower in excluded:
            continue
        if lower.startswith(("bp_", "bo_", "abp_", "bpc_")):
            return name
    return ""


def extract_attachment_bone_name(text: str) -> str:
    q = text or ""
    match = re.search(r"\b(?:to|onto|on|at)\s+(?:the\s+)?([A-Za-z][A-Za-z0-9_]*)(?:\s+(?:bone|joint|socket))\b", q, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    match = re.search(r"\b([lr]_[A-Za-z0-9_]*(?:hand|foot|arm|leg)[A-Za-z0-9_]*)\b", q, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    lower = q.lower()
    if "left hand" in lower:
        return "l_hand"
    if "right hand" in lower:
        return "r_hand"
    return ""


def extract_unreal_window_name(text: str) -> str:
    patterns = (
        r"\b(?:open|show|focus|bring up|launch)\s+(?:the\s+)?(.+?)\s+(?:window|panel|tab|tool)\b",
        r"\b(?:open|show|focus|bring up|launch)\s+(?:the\s+)?(.+)$",
    )
    for pattern in patterns:
        match = re.search(pattern, text or "", re.IGNORECASE)
        if match:
            value = re.sub(r"\b(?:in|inside)\s+(?:unreal|ue5|ue4)\b", "", match.group(1), flags=re.IGNORECASE)
            value = re.sub(r"\b(?:window|panel|tab|tool)\b", "", value, flags=re.IGNORECASE)
            value = value.strip(" .,'\"")
            if value and "content browser" not in value.lower():
                return value
    return ""


def asks_about_active_editor_context(text: str) -> bool:
    """Distinguish an existing project or level from an instruction to open one."""
    query = text.casefold()
    if not re.search(r"\b(?:project|map|world|level)\b", query):
        return False
    if not re.search(r"\b(?:what|which|where|identify|report|tell|show)\b", query):
        return False
    if re.search(r"\b(?:and|then|also|please)\s+(?:open|load|change|create|edit|save|switch)\b", query):
        return False
    return bool(re.search(
        r"\b(?:is|are|was|were)\s+(?:currently\s+)?(?:open|active|loaded)\b"
        r"|\b(?:active|loaded|open)\s+(?:project|level|map|world)\b",
        query,
    ))


def unreal_navigation_operation_from_text(text: str) -> tuple[str, dict[str, Any]]:
    q = (text or "").lower()
    if asks_about_active_editor_context(q):
        return "", {}
    package_path = extract_unreal_package_like_path(text)
    asset_name = extract_unreal_asset_name(text)
    if "content browser" in q:
        return (
            "navigation.open_content_browser",
            {
                "folder_path": normalize_unreal_folder_path(package_path or "/Game"),
                "asset_name": asset_name,
                "new_browser": bool(re.search(r"\b(new|another|second|separate)\b", q)),
            },
        )
    if re.search(r"\b(load|open)\b", q) and re.search(r"\b(level|map|world)\b", q):
        return ("navigation.load_level", {"level_path": normalize_unreal_package_path(package_path, default_name="Level") if package_path else ""})
    open_match = re.search(r"\b(?:open|edit|load|focus)\s+([A-Za-z0-9_\-\/\s]+(?:\s+[A-Za-z0-9_\-\/\s]+)*)\b", q)
    if open_match and "content browser" not in q and not any(w in q for w in ("level", "map", "world", "window", "panel", "tab", "tool")):
        target_name = open_match.group(1).strip()
        clean_target = target_name
        for suffix in ("in unreal", "unreal", "in ue5", "ue5", "in ue4", "ue4"):
            if clean_target.endswith(suffix):
                clean_target = clean_target[:-len(suffix)].strip()
        is_generic = clean_target.lower() in {"asset", "an asset", "the asset", "selected asset", "active asset", "current asset"}
        if is_generic:
            resolved_asset_ref = ""
        else:
            resolved_asset_ref = package_path or asset_name or clean_target
        if resolved_asset_ref:
            return (
                "navigation.open_asset",
                {
                    "asset_path": normalize_unreal_package_path(resolved_asset_ref, default_name=resolved_asset_ref) if "/" in resolved_asset_ref else resolved_asset_ref,
                    "asset_name": asset_name or clean_target,
                },
            )
        else:
            return (
                "navigation.open_asset",
                {}
            )
    if re.search(r"\b(open|show|focus|bring up|launch)\b", q) and re.search(r"\b(window|panel|tab|tool|outliner|details|sequencer|console|world settings|place actors)\b", q):
        window_name = extract_unreal_window_name(text)
        return ("navigation.open_window", {"window_name": window_name or "Content Browser"})
    return "", {}
