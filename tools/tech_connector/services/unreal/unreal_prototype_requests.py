"""Collect gameplay prototype and Niagara settings from the user request."""

from __future__ import annotations

import re
from typing import Any

from .unreal_request_details import (
    extract_attachment_bone_name,
    extract_requested_color,
    extract_target_blueprint_name,
    extract_unreal_asset_name,
)


UNREAL_PROTOTYPE_VERBS = (
    "prototype",
    "create",
    "implement",
    "build",
    "make",
    "add",
    "set up",
    "setup",
    "connect",
    "attach",
    "link",
    "wire",
    "bind",
)

UNREAL_PROTOTYPE_FEATURE_ALIASES = {
    "rock_climbing": (
        "rock climbing",
        "climbing",
        "climb",
        "ledge grab",
        "mantle",
        "mantling",
    ),
    "motion_matching_locomotion": ("motion matching", "pose search", "motion matched", "locomotion", "locomotion template"),
    "combat_combo": ("combat combo", "combo attack", "melee combo", "attack chain", "combat", "combat template"),
    "time_rewind": ("rewind", "time rewind", "personal rewind", "world rewind"),
    "dash": ("dash", "air dash", "dodge"),
    "interaction": ("interact", "interaction", "pickup", "usable"),
}


def is_unreal_niagara_create_request(text: str) -> bool:
    q = (text or "").lower()
    if "unreal" not in q:
        return False
    if not any(verb in q for verb in UNREAL_PROTOTYPE_VERBS):
        return False
    return any(
        term in q for term in ("niagara", "niagra", "emitter", "particle system", "vfx")
    )


def build_unreal_niagara_create_params(
    text: str,
    target_root: str = "/Game/AIStudio/Prototypes/Niagara",
) -> dict[str, Any]:
    q = (text or "").lower()
    wants_emitter = any(
        term in q for term in ("emitter", "niagara emitter", "niagra emitter")
    )
    requested_name = extract_unreal_asset_name(text)
    base_name = requested_name or ("NE_AIStudioEmitter" if wants_emitter else "NS_AIStudioSystem")
    parameters: dict[str, Any] = {
        "request_text": text,
        "return_created_name": True,
        "asset_kind": "emitter" if wants_emitter else "system",
    }
    color = extract_requested_color(text)
    if color:
        parameters["requested_color"] = color
    target_blueprint = extract_target_blueprint_name(text, exclude_asset=base_name)
    if target_blueprint:
        parameters["target_blueprint"] = target_blueprint
        parameters["add_to_selected_blueprint"] = True
    attach_bone = extract_attachment_bone_name(text)
    if attach_bone:
        parameters["attach_bone"] = attach_bone
    return {
        "asset_path": f"{target_root.rstrip('/')}/{base_name}",
        "template": "empty_emitter" if wants_emitter else "empty_system",
        "asset_name": base_name,
        "parameters": parameters,
    }


def is_unreal_prototype_request(text: str) -> bool:
    q = (text or "").lower()
    if "unreal" not in q:
        return False
    if not any(verb in q for verb in UNREAL_PROTOTYPE_VERBS):
        return False
    return any(
        term in q
        for term in (
            "feature",
            "prototype",
            "gameplay",
            "blueprint",
            "anim",
            "animation",
            "graph",
            "slot",
            "system",
            "mechanic",
            "ability",
            "setup",
            "set up",
        )
    )


def infer_unreal_prototype_template(text: str) -> str:
    q = (text or "").lower()
    for template, aliases in UNREAL_PROTOTYPE_FEATURE_ALIASES.items():
        if any(alias in q for alias in aliases):
            return template
    feature_match = re.search(
        r"\b(?:prototype|create|implement|build|make|add|set up|setup)\s+(?:a|an|the|new)?\s*([A-Za-z0-9 _-]{3,60}?)(?:\s+(?:feature|system|mechanic|ability|prototype|in|for|inside|with)\b|$)",
        text or "",
        re.IGNORECASE,
    )
    raw = feature_match.group(1) if feature_match else "gameplay_feature"
    slug = re.sub(r"[^A-Za-z0-9]+", "_", raw.strip().lower()).strip("_")
    return slug or "gameplay_feature"


def research_mode_from_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    settings = settings or {}
    return {
        "project_snapshot": bool(settings.get("research_project_snapshot", True)),
        "unreal_capabilities": bool(settings.get("research_unreal_capabilities", True)),
        "official_docs": bool(settings.get("research_official_docs", True)),
        "web_techniques": bool(settings.get("research_web_techniques", False)),
        "github_examples": bool(settings.get("research_github_examples", False)),
        "compare_architectures": bool(
            settings.get("research_compare_architectures", True)
        ),
        "generate_plan": bool(settings.get("research_generate_plan", True)),
        "auto_implement": bool(settings.get("research_auto_implement", False)),
        "previous_ai_work": bool(settings.get("ai_work_memory_enabled", True)),
        "locked_knowledge": bool(settings.get("ai_work_memory_include_locked", True)),
    }


def build_unreal_prototype_params(
    text: str,
    snapshot: str = "",
    target_root: str = "/Game/AIStudio/Prototypes",
    settings: dict[str, Any] | None = None,
    previous_work_context: str = "",
) -> dict[str, Any]:
    from tech_connector.services.unreal.semantic_graph_service import build_semantic_graph_analysis

    template = infer_unreal_prototype_template(text)
    target_path = f"{target_root.rstrip('/')}/{template}"
    snapshot_excerpt = (snapshot or "")[:16000]
    semantic_graph = build_semantic_graph_analysis(
        text,
        operation="gameplay.prototype_from_template",
        params={"target_path": target_path, "template": template},
    )
    return {
        "template": template,
        "target_path": target_path,
        "parameters": {
            "feature_goal": text,
            "mode": "prototype_or_create_or_implement",
            "use_project_snapshot": True,
            "snapshot_excerpt": snapshot_excerpt,
            "previous_ai_work_context": (previous_work_context or "")[:8000],
            "research_mode": research_mode_from_settings(settings),
            "asset_awareness": {
                "scan_all_assets_first": True,
                "inspect_candidate_blueprints": True,
                "scan_blueprint_variables": True,
                "scan_blueprint_functions": True,
                "scan_components": True,
                "scan_accessible_functions": True,
                "scan_connectable_properties": True,
                "find_compatible_animations": True,
                "create_animation_slots": True,
                "prefer_existing_assets": True,
            },
            "semantic_graph_understanding": semantic_graph,
            "graph_comprehension_pipeline": [
                "discover graph structure and linked assets",
                "annotate major node clusters by behavior",
                "map execution and data dependencies",
                "map user intent to affected subsystems",
                "choose integration points that preserve existing behavior",
                "validate pins, references, compile status, and rollback path",
            ],
            "visible_edit_workflow": semantic_graph.get("visible_edit_lifecycle") or [],
            "graph_edit_state_machine": semantic_graph.get("lifecycle_states") or [],
            "graph_edit_failure_states": semantic_graph.get("failure_states") or [],
            "graph_layout_contract": semantic_graph.get("layout_contract") or [],
            "graph_edit_progress_stages": semantic_graph.get("progress_stages") or [],
            "graph_edit_threading_contract": semantic_graph.get("threading_contract") or {},
            "pre_edit_proposal_required_fields": semantic_graph.get("pre_edit_proposal_required_fields") or [],
            "open_focus_operations": semantic_graph.get("open_focus_operations") or [],
            "post_edit_report_fields": semantic_graph.get("post_edit_report_fields") or [],
            "requested_outputs": [
                "operation_plan",
                "graph_semantic_summary",
                "intent_graph",
                "integration_point_justification",
                "existing_behavior_preservation_report",
                "created_or_modified_assets",
                "animation_graph_changes",
                "animation_slots",
                "blueprint_variables",
                "blueprint_functions",
                "validation_report",
                "rollback_token",
            ],
        },
    }
