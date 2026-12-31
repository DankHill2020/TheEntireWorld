"""Resolve request scope and references, fill plan defaults and apply approved fields."""
from __future__ import annotations

import re
from typing import Any


def _live_dcc_planning(hypothesis: dict[str, Any]) -> bool:
    return bool(hypothesis.get("host") and (hypothesis.get("live_host_execution_requested") or
        hypothesis.get("primary_route") in {"dcc_execute","unreal_capability","action_graph"} and hypothesis.get("mutation_requested")))


def _complete_planning_result(
    plan: dict[str, Any],
    fallback: dict[str, Any],
    understanding: dict[str, Any],
) -> dict[str, Any]:
    """Complete partial planner JSON and preserve explicit semantic facts."""
    completed = dict(fallback)
    for key, value in dict(plan or {}).items():
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        completed[key] = value

    confidence = float(understanding.get("confidence") or 0.0)
    intent = str(understanding.get("primary_intent") or "")
    if confidence >= 0.9 and intent in {
        "project_search",
        "code_generation_guidance",
        "read_only_ui_wrapper_planning",
        "read_only_code_planning",
        "comparison",
        "project_code_edit",
        "dcc_query",
        "graph_read_or_navigation",
        "asset_navigation",
    }:
        completed["intent_category"] = intent
        completed["primary_route"] = str(understanding.get("primary_route") or completed.get("primary_route") or "chat")
        completed["goal_type"] = str(understanding.get("goal_type") or completed.get("goal_type") or "respond")
        if completed["primary_route"] in {"dcc_query", "dcc_execute"}:
            completed["scope"] = "host"
            completed["host"] = str(understanding.get("host") or fallback.get("host") or "")
            if str(completed.get("target") or "").casefold() == str(completed.get("host") or "").casefold():
                completed["target"] = str(fallback.get("target") or completed.get("behavior") or "")

    if bool(understanding.get("mutation_requested")):
        completed["mutation_requested"] = True
    elif bool(understanding.get("read_only_requested")):
        completed["mutation_requested"] = False
    if bool(understanding.get("live_host_execution_requested")):
        completed["execution_requested"] = True

    artifact = str(understanding.get("requested_artifact") or "")
    if confidence >= 0.9:
        if artifact == "project_symbol_location":
            completed["deliverable"] = str(
                understanding.get("requested_member_type") or "file"
            )
        elif artifact in {"comparison", "ui_wrapper_plan"}:
            completed["deliverable"] = artifact
    return completed


def _looks_like_file(value: str) -> bool:
    return bool(re.search(r"\.(?:py|pyi|cpp|cc|c|h|hpp|cs|qml|ui)$", str(value or ""), re.I))


def _fallback_planning_result(
    prompt: str,
    understanding: dict[str, Any],
    contract: dict[str, Any],
    resolved_references: dict[str, Any],
) -> dict[str, Any]:
    primary_route = str(understanding.get("primary_route") or "")
    if primary_route in {"dcc_query", "dcc_execute"}:
        target = str(
            understanding.get("target_symbol")
            or understanding.get("behavior_description")
            or contract.get("subject_text")
            or ""
        )
    else:
        target = str(understanding.get("target_file") or contract.get("container_query") or "")
    if not target and resolved_references.get("that_file"):
        target = str(resolved_references["that_file"].get("value") or "")
    deliverable = str(contract.get("deliverable_type") or understanding.get("requested_artifact") or "answer")
    scope = (
        "selected_files"
        if resolved_references.get("those_files")
        else "exact_file"
        if target and _looks_like_file(target)
        else "host"
        if primary_route in {"dcc_query", "dcc_execute"}
        else "project"
        if primary_route in {"project_search", "target_discovery"}
        else "conversation"
    )
    unknowns = [
        f"unresolved context reference: {key}"
        for key in _missing_context_reference_keys(prompt, resolved_references, understanding=understanding)
    ]
    return {
        "interpreted_request": str(understanding.get("normalized_goal") or prompt),
        "intent_category": str(understanding.get("primary_intent") or "general_chat"),
        "primary_route": str(understanding.get("primary_route") or "chat"),
        "goal_type": str(understanding.get("goal_type") or contract.get("goal_type") or "respond"),
        "deliverable": deliverable,
        "behavior": str(understanding.get("member_behavior") or understanding.get("behavior_description") or contract.get("behavior") or ""),
        "scope": scope,
        "target": target,
        "host": str(understanding.get("host") or contract.get("host_domain") or ""),
        "resolved_references": dict(resolved_references),
        "mutation_requested": bool(understanding.get("mutation_requested")),
        "execution_requested": bool(understanding.get("live_host_execution_requested")),
        "steps": list(contract.get("plan_steps") or []),
        "function_calls": [],
        "answer_contract": {
            "must_answer": [str(contract.get("success_definition") or "Satisfy the requested deliverable.")],
            "must_not_include": ["evidence outside a locked exact-file scope"] if scope == "exact_file" else [],
            "success_condition": str(contract.get("success_definition") or "The request is answered directly."),
        },
        "unknowns": unknowns,
        "context_requests": [],
        "clarification_question": "",
        "confidence": float(understanding.get("confidence") or 0.5),
        "reasons": ["Planning model unavailable; deterministic contract retained."],
    }


def _is_deterministic_project_lookup(
    prompt: str,
    understanding: dict[str, Any],
    contract: dict[str, Any],
    formulation: dict[str, Any],
) -> bool:
    """Return whether semantic understanding already defines a complete lookup."""
    if str(understanding.get("primary_route") or "") != "project_search":
        return False
    if str(understanding.get("primary_intent") or "") != "project_search":
        return False
    if str(understanding.get("requested_artifact") or "") != "project_symbol_location":
        return False
    if str(understanding.get("goal_type") or "") not in {"locate", "verify", "inspect"}:
        return False
    if float(understanding.get("confidence") or 0.0) < 0.9:
        return False
    if bool(understanding.get("mutation_requested") or understanding.get("live_host_execution_requested")):
        return False
    if not bool(understanding.get("read_only_requested")):
        return False
    if list(contract.get("unresolved_fields") or formulation.get("blocking_unknowns") or []):
        return False
    if bool(formulation.get("requires_clarification")):
        return False
    return not bool(re.search(
        r"\b(?:and then|after that|also (?:change|edit|modify|create|build|run|execute))\b",
        str(prompt or ""),
        re.IGNORECASE,
    ))


def _needs_context_reference_resolution(prompt: str) -> bool:
    return bool(_required_context_reference_keys(prompt))


_PLURAL_FILES = re.compile(r"\b(?:those|these|selected)\s+(?:selected\s+)?files\b", re.I)
_RANKED_FILE = re.compile(
    r"\b(?:top|bottom|middle|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|"
    r"last|final|\d+(?:st|nd|rd|th))\s+file\b", re.I,
)


def _required_context_reference_keys(prompt: str) -> list[tuple[str, ...]]:
    """Return alternative reference keys required by deictic editor language."""

    lower = str(prompt or "").lower()
    requirements: list[tuple[str, ...]] = []

    def add(*keys: str) -> None:
        row = tuple(keys)
        if row and row not in requirements:
            requirements.append(row)

    if re.search(
        r"\b(?:this|the|current|active)\s+selection\b|"
        r"\b(?:highlighted|selected)\s+(?:code|text|lines?|block)\b|"
        r"\bthese\s+(?:selected\s+)?lines\b",
        lower,
    ):
        add("editor_selection")
    if re.search(
        r"\b(?:this|that|current|active|selected|previous|last|same)\s+"
        r"(?:function|method|callable|handler)\b|"
        r"\b(?:function|method|callable|handler)\s+(?:here|at\s+the\s+cursor|under\s+the\s+cursor)\b|"
        r"\b(?:the\s+)?(?:function|method|callable|handler)\s+under\s+the\s+cursor\b",
        lower,
    ):
        add("that_function")
    if re.search(
        r"\b(?:this|that|current|active|selected|previous|last|same)\s+(?:class|type)\b|"
        r"\b(?:class|type)\s+(?:here|at\s+the\s+cursor|under\s+the\s+cursor)\b",
        lower,
    ):
        add("that_class")
    if _PLURAL_FILES.search(lower):
        add("those_files")
    if _RANKED_FILE.search(lower) or re.search(
        r"\b(?:that|this|current|active|open|selected|previous|last|same)\s+"
        r"(?:file|script|buffer|module)\b", lower,
    ):
        add("that_file")
    if re.search(
        r"\b(?:right\s+)?here\b|\bat\s+the\s+cursor\b|"
        r"\b(?:this|current)\s+line\b|\bunder\s+the\s+cursor\b",
        lower,
    ):
        add("cursor_location")
    if re.search(
        r"\b(?:these|the|current|visible)\s+(?:errors?|warnings?|diagnostics?|problems?)\b|"
        r"\b(?:this|the)\s+(?:error|warning|diagnostic|problem)\b",
        lower,
    ):
        add("editor_diagnostics")
    if re.search(
        r"\b(?:this|the|current|last|visible)\s+(?:traceback|stack\s+trace|"
        r"console(?:\s+output)?|runtime\s+output|log(?:\s+output)?|exception)\b",
        lower,
    ):
        add("runtime_output")
    if re.search(
        r"\b(?:these|the|current|selected)\s+imports?\b|"
        r"\bimports?\s+(?:here|in\s+this\s+file)\b",
        lower,
    ):
        add("editor_imports")
    if not requirements and re.search(
        r"\b(?:explain|review|fix|debug|analy[sz]e|refactor|document|format|"
        r"comment\s+on|summari[sz]e)\s+(?:this|here)\b|"
        r"\bwhat(?:'s|\s+is)\s+wrong\s+(?:here|with\s+this)\b|"
        r"\bwhat\s+does\s+this\s+do\b|\bhow\s+does\s+this\s+work\b",
        lower,
    ):
        add("editor_selection", "that_function", "that_class", "that_file")
    return requirements


def _missing_context_reference_keys(
    prompt: str,
    resolved_references: dict[str, Any] | None,
    *, understanding: dict[str, Any] | None = None,
) -> list[str]:
    resolved = dict(resolved_references or {})
    missing: list[str] = []
    for alternatives in _required_context_reference_keys(prompt):
        if (understanding and _live_dcc_planning(understanding)
                and alternatives in {('editor_selection',), ('editor_selection', 'that_function', 'that_class', 'that_file')}
                and not re.search(r'\b(?:highlighted|selected)\s+(?:code|text|lines?|block)\b|\b(?:editor|source|code)\s+selection\b', prompt, re.I)):
            # Bare selection and "fix this" in a live host are resolved by its
            # context adapter. Restoring Maya selection is not an unresolved
            # editor-code attachment. Explicit code references stay required.
            continue
        if not any(key in resolved for key in alternatives):
            missing.append("|".join(alternatives))
    return missing


def _is_function_backed_artifact_request(prompt: str) -> bool:
    lower = str(prompt or "").lower()
    return bool(
        re.search(r"\b(build|create|add|implement|write|generate|prototype|scaffold)\b", lower)
        and re.search(r"\b(qt|pyside|ui|user interface|tool panel|panel|window|widget|table|operation runner|tool|wrapper|script|cli|command|pipeline|workflow|test harness|service|operator)\b", lower)
        # A pipeline/workflow alone is a host task, not evidence of a source
        # artifact. Otherwise "without hard-coded rig-build edits" can steal
        # a valid live corrective workflow merely because it mentions build.
        and re.search(r"\b(function|functions|operation|operations|operator|operators|catalog|registry|backend|commandrouter|execution services?|api|apis|callable|callables)\b", lower)
    )


def has_bound_authoring_targets(prompt: str, host: str) -> bool:
    """Prefer concrete host operations over a broad feature keyword.

    Only use the normal planner's evidence at this stage. A binding still
    requires the entire request, validation, review and write permissions.
    """
    from .request_language_contract_service import foreground_instruction, instruction_hosts
    if (not host or foreground_instruction(prompt) != (host, "author")
            or instruction_hosts(prompt) != [host]):
        return False
    from .context_candidates import _discover_prompt_api
    from .dcc_planning_schema import _required_named_creations
    evidence = _discover_prompt_api(host, prompt)
    targets = _required_named_creations([{
        "kind": "dcc_api_resolution", "source": "offline_dcc_api_resolver",
        "value": evidence,
    }])
    return any(row.get("host") == host and row.get("params") for row in targets)


def _needs_scoped_discovery(prompt: str, hint: dict[str, Any]) -> bool:
    """Keep specific, locally resolved requests out of provisional host execution."""
    from .prompt_intent_service import understand_prompt_request_deterministic
    from .request_evidence import execution_reference

    reference = execution_reference(prompt)
    if reference and ("_" in reference or "." in reference):
        return True
    request = understand_prompt_request_deterministic(prompt, host=hint["host"])
    if request.read_only_requested and request.primary_route in {"project_search", "dcc_query"}:
        from .request_language_contract_service import foreground_instruction, requested_source_lookup
        # A later inspection must not replace the requested authoring pass.
        if (hint.get("action") in {"modify", "generate"} and not requested_source_lookup(prompt)
                and foreground_instruction(prompt) == (hint["host"], "author")):
            return False
        return True
    if request.primary_intent == "host_feature_edit" and request.primary_route == "target_discovery":
        return not (hint.get("action") in {"generate", "modify", "execute"}
                    and has_bound_authoring_targets(prompt, hint["host"]))
    return False


def _is_deterministic_complex_implementation_request(
    prompt: str,
    understanding: dict[str, Any],
    contract: dict[str, Any],
    formulation: dict[str, Any],
) -> bool:
    """Return whether routing/goal contracts are sufficient without model planning."""
    route = str(understanding.get("primary_route") or "")
    intent = str(understanding.get("primary_intent") or "")
    confidence = float(understanding.get("confidence") or 0.0)
    lower = str(prompt or "").lower()
    if confidence < 0.80:
        return False
    if route not in {"target_discovery", "unreal_capability", "native_engine_capability", "pipeline_graph", "action_graph", "dcc_execute"}:
        return False
    if not bool(understanding.get("mutation_requested") or understanding.get("live_host_execution_requested")):
        return False
    if bool(understanding.get("read_only_requested")):
        return False
    if _needs_context_reference_resolution(prompt):
        return False
    if str(understanding.get("host") or "").lower() == "unreal":
        try:
            from tech_connector.services.unreal.unreal_operation_service import (
                UNREAL_OPERATIONS,
                unreal_prompt_to_operation,
            )

            operation = unreal_prompt_to_operation(prompt)
            if operation and operation in UNREAL_OPERATIONS:
                return True
        except Exception:
            pass
    if (
        str(understanding.get("host") or "").lower() == "tech_connector"
        and re.search(r"\bnative\.[a-z_][a-z0-9_]*\b", lower)
    ):
        try:
            from tech_connector.game_engine.integration.native_editor_operation_service import (
                native_editor_operation_catalog,
            )

            reference = re.search(r"\bnative\.[a-z_][a-z0-9_]*\b", lower)
            if reference and reference.group(0) in native_editor_operation_catalog():
                return True
        except Exception:
            pass

    blocking_unknowns = [
        str(item).strip()
        for item in (formulation.get("blocking_unknowns") or [])
        if str(item).strip()
    ]
    target_resolution_unknowns = {
        "resolve one concrete mutation/execution target.",
        "resolve one concrete mutation/execution target",
    }
    tool_owned_target_unknown = bool(blocking_unknowns) and all(
        item.lower() in target_resolution_unknowns
        for item in blocking_unknowns
    )
    if bool(formulation.get("requires_clarification")) and not tool_owned_target_unknown:
        return False
    if blocking_unknowns and not tool_owned_target_unknown:
        return False
    if list(contract.get("unresolved_fields") or []):
        return False
    has_complex_domain = bool(
        re.search(r"\b(unreal|maya|blender|dcc|animblueprint|anim blueprint|blueprint|replicated|rpc|niagara|retarget|motionbuilder|fbx|pipeline|workflow)\b", lower)
    )
    has_build_action = bool(
        re.search(r"\b(build|create|add|implement|make|wire|import|export|retarget|validate|compile|save|generate|synthesize)\b", lower)
    )
    has_multi_clause = bool(re.search(r"\b(and|then|with|including|validate|compile|save|tests?|rollback|readback)\b", lower))
    return has_complex_domain and has_build_action and has_multi_clause and intent not in {"project_search", "general_chat"}


def _should_pause_for_user_context(
    prompt: str,
    understanding: dict[str, Any],
    contract: dict[str, Any],
    formulation: dict[str, Any],
    resolved_references: dict[str, Any],
) -> bool:
    """Pause only for missing meaning or context that tools cannot resolve."""
    confidence = float(understanding.get("confidence") or 0.0)
    unresolved_reference = bool(
        _missing_context_reference_keys(prompt, resolved_references, understanding=understanding)
    )
    malformed_outcome = bool(re.search(
        r"^\s*(?:file|files|function|functions|method|methods|class|classes|code)\s+to\b",
        str(prompt or ""),
        re.IGNORECASE,
    ))
    missing_outcome = (
        confidence < 0.7
        and str(understanding.get("primary_route") or "") == "chat"
        and str(understanding.get("goal_type") or "") in {"", "respond", "unknown"}
        and not str(understanding.get("requested_artifact") or "").strip()
        and not str(
            understanding.get("behavior_description")
            or understanding.get("member_behavior")
            or contract.get("behavior")
            or ""
        ).strip()
    )
    # Unknown implementation facts and tool ordering belong to the planner.
    # Only missing conversational context or an absent user outcome belongs to
    # a clarification turn.
    return unresolved_reference or malformed_outcome or missing_outcome


def _apply_planning_result(
    understanding: Any,
    understanding_data: dict[str, Any],
    contract: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    mapping = {
        "primary_intent": "intent_category",
        "primary_route": "primary_route",
        "goal_type": "goal_type",
        "behavior_description": "behavior",
        "target_file": "target",
        "confidence": "confidence",
        "mutation_requested": "mutation_requested",
        "live_host_execution_requested": "execution_requested",
    }
    for field_name, plan_name in mapping.items():
        value = plan.get(plan_name)
        if value in (None, ""):
            continue
        if field_name == "target_file" and not _looks_like_file(str(value)):
            continue
        setattr(understanding, field_name, value)
        understanding_data[field_name] = value

    deliverable = str(plan.get("deliverable") or "")
    if deliverable:
        understanding.requested_artifact = deliverable
        understanding_data["requested_artifact"] = deliverable
    target = str(plan.get("target") or "")
    if target and _looks_like_file(target):
        understanding.target_container_type = "file"
        understanding.target_container_query = target
        understanding.target_container_path = target
        understanding.reference_scope = "exact_file" if plan.get("scope") == "exact_file" else understanding.reference_scope
        understanding_data.update(
            {
                "target_container_type": "file",
                "target_container_query": target,
                "target_container_path": target,
                "reference_scope": understanding.reference_scope,
            }
        )
    if "function" in deliverable:
        understanding.requested_member_type = "function"
        understanding.member_behavior = str(plan.get("behavior") or "")
        understanding_data["requested_member_type"] = "function"
        understanding_data["member_behavior"] = understanding.member_behavior

    contract.update(
        {
            "goal": str(plan.get("interpreted_request") or contract.get("goal") or ""),
            "goal_type": str(plan.get("goal_type") or contract.get("goal_type") or "respond"),
            "deliverable_type": deliverable or contract.get("deliverable_type") or "answer",
            "action": str((list(plan.get("steps") or [{}]) or [{}])[0].get("action") or contract.get("action") or ""),
            "behavior": str(plan.get("behavior") or contract.get("behavior") or ""),
            "container_type": "file" if target and _looks_like_file(target) else contract.get("container_type") or "",
            "container_query": target or contract.get("container_query") or "",
            "read_only": not bool(plan.get("mutation_requested") or plan.get("execution_requested")),
            "mutation_requested": bool(plan.get("mutation_requested")),
            "execution_requested": bool(plan.get("execution_requested")),
            "confidence": float(plan.get("confidence") or contract.get("confidence") or 0.0),
            "scope": str(plan.get("scope") or ""),
            "target": target,
            "resolved_references": dict(plan.get("resolved_references") or {}),
            "answer_contract": dict(plan.get("answer_contract") or {}),
            "planner_function_calls": [dict(item) for item in plan.get("function_calls") or []],
        }
    )
    if "steps" in plan:
        contract["plan_steps"] = [dict(item) for item in plan.get("steps") or []]
    contract["unresolved_fields"] = [str(item) for item in plan.get("unknowns") or []]
    if plan.get("model_role") == "plan":
        review = plan.get("request_plan_verification") or {}
        contract["source"] = ("planning_model_verified" if review.get("matches_request") is True
                              and not plan.get("planning_failure") else "planning_model")
    else:
        contract["source"] = contract.get("source") or "deterministic"
    understanding_data["semantic_execution_contract"] = dict(contract)
