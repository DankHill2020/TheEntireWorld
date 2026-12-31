"""Identify Unreal debug requests and collect their asset, Blackboard and Sequencer details."""

from __future__ import annotations

import re
from typing import Any


UNREAL_DEBUG_TERMS = (
    "debug",
    "diagnose",
    "what is broken",
    "what's broken",
    "broken",
    "fix",
    "validate",
    "errors",
    "warnings",
    "compile errors",
    "not working",
    "failing",
    "full project",
    "whole project",
)


def is_unreal_debug_request(text: str) -> bool:
    q = (text or "").lower()
    if "unreal" not in q:
        return False
    return any(term in q for term in UNREAL_DEBUG_TERMS)


def extract_unreal_asset_paths(text: str) -> list[str]:
    """
        Extracts Unreal content paths from game and plugin mount points.
    :param text: natural-language request
    :return: unique Unreal content paths in prompt order
    """
    paths = []
    for match in re.finditer(r"(/(?:Game|[A-Za-z][A-Za-z0-9_]*)/[A-Za-z0-9_/.-]*)", text or ""):
        path = match.group(1).rstrip(".,;:)")
        if path and path not in paths:
            paths.append(path)
    return paths


def _select_unreal_asset_path(paths, prefixes=()):
    """
        Selects a content path by conventional asset-name prefix.
    :param paths: candidate Unreal content paths
    :param prefixes: accepted basename prefixes
    :return: selected content path or an empty string
    """
    normalized = tuple(str(prefix).casefold() for prefix in prefixes)
    for path in paths:
        name = str(path).rsplit("/", 1)[-1].casefold()
        if any(name.startswith(prefix) for prefix in normalized):
            return str(path)
    return str(paths[0]) if paths else ""


def _extract_blackboard_key_specs(text: str) -> list[dict[str, Any]]:
    """
        Extracts explicit Blackboard key-name and type pairs.
    :param text: natural-language Unreal request
    :return: ordered unique key specifications
    """
    aliases = {
        "boolean": "bool",
        "integer": "int",
    }
    types = "bool|boolean|class|enum|float|int|integer|name|object|rotator|string|vector"
    pairs = []
    patterns = (
        rf"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:(?::|=|\bis\b)\s*|\s+)({types})\b",
        rf"\b({types})\s+(?:key\s+)?(?:named\s+)?([A-Za-z_][A-Za-z0-9_]*)\b",
    )
    for pattern_index, pattern in enumerate(patterns):
        for match in re.finditer(pattern, text or "", re.IGNORECASE):
            if pattern_index == 0:
                name, key_type = match.group(1), match.group(2)
            else:
                key_type, name = match.group(1), match.group(2)
            key_type = aliases.get(key_type.casefold(), key_type.casefold())
            if name.casefold() in {"key", "keys", "blackboard", "schema", "type", "typed"}:
                continue
            pairs.append({"name": name, "type": key_type})
    result = []
    seen = set()
    for row in pairs:
        marker = row["name"].casefold()
        if marker not in seen:
            seen.add(marker)
            result.append(row)
    return result


def _extract_sequencer_key_specs(text: str) -> list[dict[str, Any]]:
    """
        Extracts explicit Sequencer frame and value pairs.
    :param text: natural-language Unreal request
    :return: sorted key specifications
    """
    rows = []
    for match in re.finditer(
        r"\b(?:frame\s*)?(\d+)\s*(?::|=|(?:(?:has|with|to)\s+)?value\s+)(-?\d+(?:\.\d+)?)\b",
        text or "",
        re.IGNORECASE,
    ):
        rows.append({"frame": int(match.group(1)), "value": float(match.group(2))})
    unique = {row["frame"]: row for row in rows}
    return [unique[frame] for frame in sorted(unique)]


def build_unreal_debug_params(text: str, directory: str = "/Game/") -> dict[str, Any]:
    q = (text or "").lower()
    paths = extract_unreal_asset_paths(text)
    full_project = not paths or any(
        term in q
        for term in (
            "full project",
            "whole project",
            "entire project",
            "everything",
            "all",
        )
    )
    compile_blueprints = "no compile" not in q and "don't compile" not in q
    return {
        "directory": directory,
        "paths": [] if full_project else paths,
        "compile_blueprints": compile_blueprints,
        "save": False,
        "parameters": {
            "debug_goal": text,
            "scope": "full_project" if full_project else "selected_assets",
            "requested_report": [
                "broken_references",
                "missing_assets",
                "blueprint_compile_errors",
                "blueprint_compile_warnings",
                "invalid_parent_classes",
                "missing_interfaces_or_functions",
                "animation_asset_mismatches",
                "recommended_fix_order",
                "safe_fix_operations",
            ],
        },
    }
