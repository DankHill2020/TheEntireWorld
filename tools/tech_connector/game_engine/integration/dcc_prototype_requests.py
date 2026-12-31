"""Recognize DCC prototype and debugging requests and assemble their context."""

from __future__ import annotations

import re
from typing import Any


DCC_HOST_ALIASES = {
    "maya": ("maya",),
    "blender": ("blender",),
    "3dsmax": ("3ds max", "3dsmax", "3d studio max"),
    "substance_painter": ("substance painter", "substance", "painter"),
    "motionbuilder": ("motionbuilder", "motion builder", "mobu"),
    "unity": ("unity",),
    "godot": ("godot", "gdscript", "tscn"),
    "houdini": ("houdini", "hou", "hip", "hdri"),
    "photoshop": ("photoshop", "adobe photoshop"),
    "gimp": ("gimp", "gnu image manipulation program"),
}

DCC_TOOL_DOMAINS = {
    "maya": "maya_tools",
    "blender": "blender_tools",
    "substance_painter": "substance_painter_tools",
    "motionbuilder": "motionbuilder_tools",
    "unity": "unity_tools",
    "godot": "godot.command",
    "houdini": "houdini_tools",
}

PROTOTYPE_VERBS = (
    "prototype",
    "create",
    "implement",
    "build",
    "make",
    "add",
    "set up",
    "setup",
)

DEBUG_TERMS = (
    "debug",
    "diagnose",
    "what is broken",
    "what's broken",
    "broken",
    "fix",
    "validate",
    "errors",
    "warnings",
    "not working",
    "failing",
    "full project",
    "whole project",
)

PROTOTYPE_CONTEXT_TERMS = (
    "feature",
    "prototype",
    "tool",
    "rig",
    "animation",
    "graph",
    "slot",
    "system",
    "mechanic",
    "ability",
    "setup",
    "set up",
    "shader",
    "material",
    "asset",
    "scene",
    "prefab",
    "workflow",
    "pipeline",
)

FEATURE_ALIASES = {
    "rock_climbing": ("rock climbing", "climbing", "climb", "ledge grab", "mantle", "mantling"),
    "motion_matching_locomotion": ("motion matching", "pose search", "motion matched"),
    "combat_combo": ("combat combo", "combo attack", "melee combo", "attack chain"),
    "retargeting_setup": ("retarget", "retargeting", "hik", "human ik"),
    "material_variants": ("material variant", "shader variant", "texture set"),
    "scene_cleanup": ("scene cleanup", "cleanup", "clean up"),
}


def detect_dcc_host(text: str) -> str:
    """
        Detects dcc host.
    :param text: text
    :return: result
    """
    q = (text or "").lower()
    for host, aliases in DCC_HOST_ALIASES.items():
        if any(alias in q for alias in aliases):
            return host
    return ""


def is_dcc_prototype_request(text: str, host: str = "") -> bool:
    """
        Is dcc prototype request.
    :param text: text
    :param host: host
    :return: result
    """
    q = (text or "").lower()
    if not host:
        host = detect_dcc_host(text)
    if not host:
        return False
    try:
        from tech_connector.services.prompt.prompt_route_service import classify_prompt_route
        if classify_prompt_route(text).route != "dcc_prototype":
            return False
    except Exception:
        pass
    if not any(verb in q for verb in PROTOTYPE_VERBS):
        return False
    return any(term in q for term in PROTOTYPE_CONTEXT_TERMS)


def is_dcc_debug_request(text: str, host: str = "") -> bool:
    """
        Is dcc debug request.
    :param text: text
    :param host: host
    :return: result
    """
    q = (text or "").lower()
    if not host:
        host = detect_dcc_host(text)
    if not host:
        return False
    return any(term in q for term in DEBUG_TERMS)


def infer_dcc_template(text: str) -> str:
    """
        Infer dcc template.
    :param text: text
    :return: result
    """
    q = (text or "").lower()
    for template, aliases in FEATURE_ALIASES.items():
        if any(alias in q for alias in aliases):
            return template
    match = re.search(
        r"\b(?:prototype|create|implement|build|make|add|set up|setup)\s+(?:a|an|the|new)?\s*([A-Za-z0-9 _-]{3,60}?)(?:\s+(?:feature|tool|system|mechanic|ability|prototype|in|for|inside|with)\b|$)",
        text or "",
        re.IGNORECASE,
    )
    raw = match.group(1) if match else "dcc_feature"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw.strip().lower()).strip("_")
    return slug or "dcc_feature"


def build_dcc_prototype_params(host: str, text: str, context: str = "") -> dict[str, Any]:
    """
        Builds dcc prototype params.
    :param host: host
    :param text: text
    :param context: context
    :return: result
    """
    template = infer_dcc_template(text)
    return {
        "host": host,
        "template": template,
        "target_path": f"/AIStudio/Prototypes/{template}",
        "parameters": {
            "feature_goal": text,
            "mode": "prototype_or_create_or_implement",
            "context_excerpt": (context or "")[:16000],
            "previous_ai_work_context": "",
            "research_mode": {},
            "awareness": {
                "scan_scene_first": True,
                "inspect_selection": True,
                "inspect_assets_or_dependencies": True,
                "inspect_variables": True,
                "inspect_functions": True,
                "scan_connectable_properties": True,
                "prefer_existing_assets": True,
            },
            "requested_outputs": [
                "operation_plan",
                "created_or_modified_assets",
                "changed_nodes_or_graphs",
                "new_slots_or_parameters",
                "validation_report",
                "rollback_token",
            ],
        },
    }


def attach_operation_context(
    params: dict[str, Any],
    *,
    previous_work_context: str = "",
    research_mode: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
        Attach optional shared planning context to a DCC operation payload.
    :param params: list of params
    :param previous_work_context: previous work context
    :param research_mode: research mode
    :return: result
    """
    updated = dict(params or {})
    parameters = dict(updated.get("parameters") or {})
    parameters["previous_ai_work_context"] = (previous_work_context or "")[:8000]
    parameters["research_mode"] = dict(research_mode or {})
    updated["parameters"] = parameters
    return updated


def build_dcc_debug_params(host: str, text: str, context: str = "") -> dict[str, Any]:
    """
        Builds dcc debug params.
    :param host: host
    :param text: text
    :param context: context
    :return: result
    """
    q = (text or "").lower()
    return {
        "host": host,
        "paths": [],
        "save": False,
        "parameters": {
            "debug_goal": text,
            "scope": "full_project" if any(term in q for term in ("full project", "whole project", "everything", "all")) else "scene_or_selection",
            "context_excerpt": (context or "")[:16000],
            "requested_report": [
                "missing_references",
                "invalid_connections",
                "broken_nodes",
                "compile_or_script_errors",
                "missing_assets",
                "dependency_issues",
                "recommended_fix_order",
                "safe_fix_operations",
            ],
        },
    }


def dcc_operation_function(host: str, mode: str) -> str:
    """
        Dcc operation function.
    :param host: host
    :param mode: mode
    :return: result
    """
    domain = DCC_TOOL_DOMAINS.get(host, f"{host}_tools")
    function_name = "prototype_from_template" if mode == "prototype" else "debug_project"
    return f"{domain}.ai_studio.{function_name}"
