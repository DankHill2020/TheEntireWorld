"""Audit planning authority and validate proposed calls against available evidence."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
from typing import Any

from .dcc_capability_checks import (
    _canonical_dcc_query_call,
    _context_confirms_callable,
    _is_verified_dcc_capability,
    _planned_dcc_call,
)
from .dcc_plan_checks import (
    _boolean_authoring_findings,
    _preview_binding_errors,
    _ring_depth_errors,
)
from .planning_defaults import _is_function_backed_artifact_request
from .script_api_checks import _check_script_api_references as _script_api_state


def _stable_digest(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8", errors="replace")).hexdigest()[:16]


def _deterministic_authority_audit(
    prompt: str,
    understanding: dict[str, Any],
    contract: dict[str, Any],
    plan: dict[str, Any],
    task_graph: dict[str, Any],
) -> dict[str, Any]:
    """Explain when a deterministic plan is strong enough to act as truth."""
    route = str(plan.get("primary_route") or understanding.get("primary_route") or "chat")
    confidence = float(plan.get("confidence") or understanding.get("confidence") or 0.0)
    goals = [
        dict(goal)
        for goal in (
            task_graph.get("ordered_goals")
            or task_graph.get("goals")
            or task_graph.get("tasks")
            or []
        )
        if isinstance(goal, dict)
    ]
    goal_ids = {
        str(goal.get("task_id") or goal.get("goal_id") or goal.get("id") or "")
        for goal in goals
    }
    goal_ids.discard("")
    deps_missing: list[str] = []
    for goal in goals:
        goal_id = str(goal.get("task_id") or goal.get("goal_id") or goal.get("id") or "goal")
        for dep in goal.get("depends_on") or goal.get("dependencies") or []:
            dep_id = str(dep)
            if dep_id and dep_id not in goal_ids:
                deps_missing.append(f"{goal_id}->{dep_id}")

    unknowns = [
        str(item)
        for item in (
            list(plan.get("unknowns") or [])
            + list(contract.get("unresolved_fields") or [])
            + list((task_graph.get("semantic_execution_contract") or {}).get("unresolved_fields") or [])
        )
        if str(item).strip()
    ]
    action_mode = str(contract.get("action_mode") or "").casefold()
    mutation_requested = bool(plan.get("mutation_requested") or understanding.get("mutation_requested"))
    contract_read_only = bool(contract.get("read_only")) or action_mode == "answer"
    read_only = (
        bool(understanding.get("read_only_requested")) or contract_read_only
    ) and not mutation_requested
    mutation_goal_ids = {
        str(goal.get("task_id") or goal.get("goal_id") or goal.get("id") or "")
        for goal in goals
        if str(goal.get("mutation") or goal.get("mode") or goal.get("action_mode") or "").casefold()
        in {"true", "mutate", "modify", "execute", "write"}
        or re.search(r"\b(?:implement|compile|execute|export|import|create|modify|mutate|write|validate)\b", str(goal.get("description") or ""), re.I)
    }
    approval_goal_ids = {
        str(item)
        for item in (
            task_graph.get("approval_goal_ids")
            or task_graph.get("approval_required_goal_ids")
            or []
        )
    }
    target = str(plan.get("target") or understanding.get("target_file") or understanding.get("target_symbol") or "")
    behavior = str(plan.get("behavior") or understanding.get("behavior_description") or contract.get("behavior") or "")
    has_contract_outcome = bool(
        str(plan.get("interpreted_request") or "").strip()
        and (
            behavior.strip()
            or target.strip()
            or str(contract.get("success_definition") or "").strip()
            or str(understanding.get("normalized_goal") or "").strip()
        )
    )
    required_context = list(task_graph.get("required_context") or contract.get("required_context") or [])
    context_declared = (
        bool(required_context)
        or route in {"chat", "dcc_query"}
        or read_only
        or bool(route == "dcc_execute" and str(plan.get("host") or understanding.get("host") or "").strip())
        or bool(goals and route in {"target_discovery", "unreal_capability", "pipeline_graph", "action_graph"})
    )
    ambiguous_mutation_without_target = mutation_requested and not read_only and not target.strip() and route not in {
        "target_discovery",
        "pipeline_graph",
        "unreal_capability",
    }
    has_mutation_gate = (
        read_only
        or not mutation_requested
        or route in {"target_discovery", "pipeline_graph", "unreal_capability"}
        or bool(approval_goal_ids and mutation_goal_ids.issubset(approval_goal_ids | goal_ids))
    )

    checks: list[dict[str, Any]] = []

    def add_check(check_id: str, ok: bool, weight: float, evidence: str) -> None:
        checks.append(
            {
                "id": check_id,
                "ok": bool(ok),
                "weight": float(weight),
                "evidence": evidence,
            }
        )

    add_check(
        "route_confidence",
        confidence >= 0.70,
        0.18,
        f"{route} at {confidence:.2f}",
    )
    add_check(
        "goal_graph_nonempty",
        bool(goals),
        0.18,
        f"{len(goals)} goals",
    )
    add_check(
        "goal_dependencies_resolved",
        not deps_missing,
        0.16,
        ", ".join(deps_missing[:3]) if deps_missing else "all dependencies resolve",
    )
    add_check(
        "contract_has_outcome",
        has_contract_outcome,
        0.16,
        (behavior or target or str(contract.get("success_definition") or "") or str(understanding.get("normalized_goal") or ""))[:160],
    )
    add_check(
        "mutation_scope_gated",
        has_mutation_gate and not ambiguous_mutation_without_target,
        0.14,
        "read-only or mutation routed through discovery/approval-safe planning",
    )
    add_check(
        "unknowns_clear",
        not unknowns,
        0.12,
        ", ".join(sorted(set(unknowns))[:3]) if unknowns else "no unresolved semantic fields",
    )
    add_check(
        "required_context_declared",
        context_declared,
        0.06,
        ", ".join(str(item) for item in required_context[:4])
        if required_context
        else "encoded in ordered goals" if context_declared else "not declared",
    )
    plan_verification = dict(task_graph.get("request_plan_verification") or {})
    if plan_verification:
        add_check(
            "request_plan_verified",
            bool(plan_verification.get("matches_request")),
            0.20,
            str(plan_verification.get("status") or "verification unavailable"),
        )

    total_weight = sum(float(check["weight"]) for check in checks) or 1.0
    score = sum(float(check["weight"]) for check in checks if check["ok"]) / total_weight
    hard_failures = {
        "goal_graph_nonempty",
        "goal_dependencies_resolved",
        "contract_has_outcome",
        "mutation_scope_gated",
        "request_plan_verified",
    }
    failed_hard = [check["id"] for check in checks if not check["ok"] and check["id"] in hard_failures]
    authoritative = score >= 0.86 and not failed_hard
    failed = [str(check["id"]) for check in checks if not check["ok"]]
    reasons = (
        ["Deterministic route, contract, and goal graph agree."]
        if authoritative
        else ["Deterministic preview needs deeper planning: " + ", ".join(failed)]
    )
    return {
        "mode": "deterministic_authority_v1",
        "authoritative": authoritative,
        "requires_deeper_planning": not authoritative,
        "confidence": round(score, 4),
        "checks": checks,
        "failed_checks": failed,
        "hard_failures": failed_hard,
        "reasons": reasons,
        "prompt_digest": _stable_digest(prompt),
    }


def _validate_planning_result(
    plan: dict[str, Any],
    action_catalog: list[dict[str, Any]],
    resolved_references: dict[str, Any],
    *,
    context_candidates: list[dict[str, Any]] | None = None,
    original_prompt: str = "",
    mcp_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cleaned = dict(plan or {})
    # A model can propose search terms, never its own reference bindings.
    cleaned["resolved_references"] = dict(resolved_references or {})
    cleaned.pop("rejected_action_types", None)
    allowed = {str(item.get("action_type") or "") for item in action_catalog}
    calls = []
    rejected = []
    raw_calls = cleaned.get("function_calls", [])
    if not isinstance(raw_calls, list) or any(
            not isinstance(call, dict) or not call.get("action_type")
            or not isinstance(call.get("arguments", {}), dict)
            or (call.get("action_type") in {"execute_dcc", "query_dcc"}
                and not isinstance(call.get("arguments", {}).get("params", {}), dict))
            for call in raw_calls):
        cleaned.update(function_calls=[], execution_requested=False,
                       planning_failure="Invalid call structure. Supply action types and structured argument objects.")
        return cleaned
    for call in raw_calls:
        action_type = str(call.get("action_type") or "")
        if action_type and action_type in allowed:
            calls.append(dict(call))
        elif action_type:
            rejected.append(action_type)
    cleaned["function_calls"] = calls
    from tech_connector.game_engine.integration.dcc_operation_service import (
        registered_dcc_operation, validate_dcc_operation_arguments,
    )

    parameter_errors = []
    for call in calls:
        if call["action_type"] not in {"execute_dcc", "query_dcc"}:
            continue
        arguments = call.get("arguments") or {}
        host = str(arguments.get("host") or cleaned.get("host") or "")
        operation = str(arguments.get("operation") or "")
        # A single unresolved execution request needs capability discovery
        # below. Never discard a stage from a compound plan or bypass the
        # final binding check of the resulting actions.
        if (len(calls) == 1 and call["action_type"] == "execute_dcc"
                and cleaned.get("primary_route") == "dcc_execute"
                and host and host == cleaned.get("host") and operation and operation != "native_api.transaction"
                and registered_dcc_operation(host, operation) is None):
            continue
        parameter_errors.extend(validate_dcc_operation_arguments(
            host, operation, arguments.get("params") or {}, explicit_target=True))
    if not parameter_errors:
        parameter_errors.extend(_preview_binding_errors(calls, cleaned.get('host') or ''))
        parameter_errors.extend(_ring_depth_errors(calls, cleaned.get('host') or '', original_prompt))
    parameter_errors += _boolean_authoring_findings(cleaned, context_candidates or [], original_prompt)
    script_findings, _pending, _reports = _script_api_state(cleaned, context_candidates or [])
    parameter_errors += script_findings
    parameter_errors += [
        'script.run.code: native API preflight is incomplete for ' + row['target']
        for row in _pending]
    if parameter_errors:
        cleaned.update(function_calls=[], execution_requested=False, validation_findings=parameter_errors,
                       planning_failure="The generated DCC arguments do not satisfy the tool contract: " + "; ".join(parameter_errors))
        return cleaned
    call_hosts = {str((call.get("arguments") or {}).get("host") or "") for call in calls}
    call_hosts.discard("")
    if not cleaned.get("host") and len(call_hosts) == 1:
        cleaned["host"] = next(iter(call_hosts))
    if rejected:
        cleaned["rejected_action_types"] = sorted(set(rejected))
        cleaned.setdefault("reasons", []).append(
            "Rejected unsupported planner actions: " + ", ".join(sorted(set(rejected)))
        )
        cleaned["confidence"] = min(float(cleaned.get("confidence") or 0.0), 0.84)
        cleaned.update(function_calls=[], execution_requested=False,
                       planning_failure="Unknown operation in plan. Resolve every rejected action before execution.")
        return cleaned

    prompt_text = str(
        original_prompt
        or cleaned.get("interpreted_request")
        or cleaned.get("raw_prompt")
        or cleaned.get("behavior")
        or ""
    )
    lower_prompt = prompt_text.lower()
    mcp_evidence = dict(mcp_context or {})
    # Only discovery, never the model, supplies the tool's planning contract.
    cleaned.pop("mcp_review_tools", None)
    if mcp_evidence.get("configured") and (re.search(r"\bmcp\b", lower_prompt)
            or any(str(call.get("action_type") or "").startswith("mcp_") for call in calls)):
        server = str(mcp_evidence.get("selected_server") or "")
        tools = [dict(item) for item in mcp_evidence.get("tools") or []]
        planned_mcp_calls = [call for call in calls if str(call.get("action_type") or "").startswith("mcp_")]
        if planned_mcp_calls:
            by_name = {str(tool.get("name") or ""): tool for tool in tools}
            for call in planned_mcp_calls:
                arguments = dict(call.get("arguments") or {})
                if str(arguments.get("server") or server) != server:
                    cleaned.update(function_calls=[], execution_requested=False,
                        planning_failure="The MCP plan changed the selected server. Discover that server before planning its calls.")
                    return cleaned
                arguments["server"] = server
                if call["action_type"] in {"mcp_read_tool", "mcp_call_tool"}:
                    tool = by_name.get(str(arguments.get("tool") or ""))
                    if tool is None:
                        cleaned.update(function_calls=[], execution_requested=False,
                            planning_failure="The MCP plan names a tool absent from the selected server's discovered catalog.")
                        return cleaned
                    call["action_type"] = "mcp_read_tool" if tool.get("read_only") is True else "mcp_call_tool"
                call["arguments"] = arguments
            cleaned.update(primary_route="action_graph", scope="external_tool", execution_requested=True,
                mutation_requested=bool(cleaned.get("mutation_requested") or any(
                    call["action_type"] == "mcp_call_tool" for call in planned_mcp_calls)))
        # A ranking score is not authority to synthesize a call, drop other
        # steps or supply empty arguments. Only an explicitly named, unique
        # read with a discovered zero-input contract may be shorthand.
        named = [tool for tool in tools if tool.get("name") and re.search(
            r"(?<![\w.-])" + re.escape(tool["name"]) + r"(?![\w.-])", lower_prompt, re.I)]
        # Legacy discovery may omit the status probe schema. A uniquely
        # identified connection check can still be proposed, but cannot pass
        # executable review until the server supplies its input contract.
        probe = re.fullmatch(
            r"(?:(?:can|could|would) you )?(?:please )?(?:check|test) (?:the )?"
            + re.escape(server.casefold()) + r"(?: connection| status)? (?:through|via|using) mcp[.?]?",
            lower_prompt.strip()) if server else None
        if probe and not named:
            named = [tool for tool in tools if tool.get("read_only") is True
                     and re.search(r"(?:^|[_.-])(?:status|ping|health)$", tool.get("name", ""), re.I)]
        selected_tool = named[0] if (len(named) == 1 and not mcp_evidence.get("truncated")
                                     and not calls and not cleaned.get("unknowns")) else {}
        schema = selected_tool.get("input_schema") or {}
        if (selected_tool.get("read_only") is not True or (not probe and schema.get("type") != "object")
                or schema.get("required") or schema.get("properties")):
            selected_tool = {}
        list_requested = bool(re.search(r"\b(list|show|discover|what)\b.*\b(tools?|capabilit(?:y|ies))\b", lower_prompt))
        if not planned_mcp_calls and server and selected_tool and not list_requested:
            tool_name = str(selected_tool.get("name") or "")
            read_only = bool(selected_tool.get("read_only"))
            existing_arguments: dict[str, Any] = {}
            for call in calls:
                if str(call.get("action_type") or "").startswith("mcp_"):
                    existing = dict(call.get("arguments") or {})
                    if str(existing.get("tool") or "") == tool_name:
                        existing_arguments = dict(existing.get("arguments") or {})
                        break
            cleaned["function_calls"] = [{
                "action_type": "mcp_read_tool" if read_only else "mcp_call_tool",
                "arguments": {
                    "server": server,
                    "tool": tool_name,
                    "arguments": existing_arguments,
                },
                "reason": (
                    "Use the configured native MCP capability selected from live tool discovery."
                ),
            }]
            cleaned["primary_route"] = "mcp_native"
            cleaned["scope"] = "external_tool"
            cleaned["execution_requested"] = True
            cleaned["mutation_requested"] = not read_only
            cleaned["unknowns"] = []
            calls = list(cleaned["function_calls"])
        elif not calls and server and list_requested:
            cleaned["function_calls"] = [{
                "action_type": "mcp_list_tools",
                "arguments": {"server": server},
                "reason": "Discover the selected configured MCP server before choosing a tool.",
            }]
            cleaned["primary_route"] = "mcp_native"
            cleaned["scope"] = "external_tool"
            cleaned["execution_requested"] = True
            cleaned["mutation_requested"] = False
            cleaned["unknowns"] = []
            calls = list(cleaned["function_calls"])
        elif not calls and server:
            cleaned.update(execution_requested=False,
                planning_failure="No verified MCP binding. Discover the exact tool and its arguments before planning.")
    if mcp_evidence.get("configured") and (server := str(mcp_evidence.get("selected_server") or "")):
        selected_names = {(call.get("arguments") or {}).get("tool")
                          for call in cleaned.get("function_calls") or []
                          if call.get("action_type") in {"mcp_read_tool", "mcp_call_tool"}
                          and (call.get("arguments") or {}).get("server") == server}
        cleaned["mcp_review_tools"] = [
            {"server": server, "tool": tool["name"], "read_only": tool.get("read_only") is True,
             "description": str(tool.get("description") or "")[:240],
             **({"output_schema": tool["output_schema"]} if isinstance(tool.get("output_schema"), dict) else {}),
             "input_schema": tool["input_schema"]}
            for tool in mcp_evidence.get("tools") or [] if tool.get("name") in selected_names
            and isinstance(tool.get("input_schema"), dict) and tool["input_schema"].get("type") == "object"
        ]
    function_backed_artifact_request = _is_function_backed_artifact_request(lower_prompt)
    if function_backed_artifact_request:
        preserved_behavior = prompt_text
        cleaned.update(
            {
                "interpreted_request": prompt_text,
                "intent_category": "function_backed_artifact_generation",
                "primary_route": "target_discovery",
                "goal_type": "modify",
                "deliverable": "working_generated_code",
                "behavior": preserved_behavior,
                "scope": "project",
                "target": cleaned.get("target") or "function-backed generated artifact",
                "mutation_requested": True,
                "execution_requested": False,
                "unknowns": [],
                "clarification_question": "",
                "confidence": max(float(cleaned.get("confidence") or 0.0), 0.92),
                "function_calls": [
                    {
                        "action_type": "search_project",
                        "arguments": {
                            "query": prompt_text,
                            "scope": "project",
                        },
                        "reason": "Discover existing functions, code patterns, operation catalogs, and execution hooks before generating local code.",
                    }
                ]
                if "search_project" in allowed
                else [],
            }
        )
        cleaned.setdefault("reasons", []).append(
            "Converted function-operation wording into local code/artifact generation; do not treat UI/tool/pipeline wording as live function execution."
        )
        calls = list(cleaned["function_calls"])

    # A project search cannot observe live scene state. Fill a missing host
    # query without replacing supplied host arguments or a sequence of reads.
    if (not any(row.get("action_type") != "search_project" for row in calls)
            and not cleaned.get("planning_failure")
            and cleaned.get("primary_route") == "dcc_query" and "query_dcc" in allowed):
        operation, params = _canonical_dcc_query_call(cleaned)
        cleaned["scope"] = "host"
        cleaned["function_calls"] = [
            {
                "action_type": "query_dcc",
                "arguments": {
                    "host": str(cleaned.get("host") or ""),
                    "operation": operation,
                    "params": params,
                    "operation_mode": "query",
                },
                "reason": "Read the requested live host state through the canonical non-mutating DCC query path.",
            }
        ]
        calls = list(cleaned["function_calls"])

    dcc_calls = [call for call in calls if call.get("action_type") in {"execute_dcc", "query_dcc"}]
    if len(dcc_calls) > 1 and len(dcc_calls) == len(calls):
        verified = all(_is_verified_dcc_capability(
            {**cleaned, "host": (call.get("arguments") or {}).get("host") or cleaned.get("host")},
            str((call.get("arguments") or {}).get("operation") or ""),
            (call.get("arguments") or {}).get("params") or {}, context_candidates=context_candidates,
        ) for call in dcc_calls)
        if verified:
            cleaned["primary_route"] = "action_graph"
            cleaned["scope"] = "host"
        else:
            cleaned["function_calls"] = []
            cleaned["execution_requested"] = False
            cleaned.setdefault("unknowns", []).append("One or more DCC stages lack verified API/schema evidence.")
            cleaned["confidence"] = min(float(cleaned.get("confidence") or 0), 0.84)
    if (cleaned.get("primary_route") == "dcc_execute" and len(dcc_calls) <= 1
            and not cleaned.get("planning_failure") and len(calls) == len(dcc_calls)):
        operation, params = _planned_dcc_call(cleaned)
        argument_findings = validate_dcc_operation_arguments(str(cleaned.get('host') or ''), operation, params) if (
            registered_dcc_operation(str(cleaned.get('host') or ''), operation) is not None) else []
        if operation == "api.auto_resolve" and "resolve_dcc_capability" in allowed:
            cleaned["scope"] = "host"
            cleaned["function_calls"] = [
                {
                    "action_type": "resolve_dcc_capability",
                    "arguments": {
                        "host": str(cleaned.get("host") or ""),
                        "request": str(
                            params.get("request")
                            or cleaned.get("interpreted_request")
                            or cleaned.get("behavior")
                            or ""
                        ),
                    },
                    "reason": (
                        "Resolve the request across optimized host tools, indexed wrappers, "
                        "official vendor APIs, and live reflection before composing one transaction."
                    ),
                }
            ]
            cleaned["execution_requested"] = False
            cleaned["requires_replan"] = True
            calls = list(cleaned["function_calls"])
        elif argument_findings:
            cleaned['function_calls'] = []
            cleaned['execution_requested'] = False
            cleaned['planning_failure'] = 'The registered operation is available, but its required arguments are unresolved or invalid: ' + '; '.join(argument_findings)[:1200]
            calls = []
        elif operation == "native_api.transaction" and not _is_verified_dcc_capability(
            cleaned, operation, params, context_candidates=context_candidates,
        ):
            cleaned["function_calls"] = []
            cleaned["execution_requested"] = False
            cleaned["planning_failure"] = "The native development plan lacks verified schemas, session binding, or postconditions after its edits. No changes were made."
            calls = []
        elif (operation != "native_api.transaction"
                and registered_dcc_operation(str(cleaned.get("host") or ""), operation) is None
                and _context_confirms_callable(operation, context_candidates or [])):
            # Source evidence is useful for replanning, but a symbol is not
            # a registered adapter and cannot authorize dispatch.
            cleaned.update(proposed_function_calls=list(calls), function_calls=[],
                           execution_requested=False, requires_replan=True,
                           planning_failure=f"Found project symbol {operation!r}. Resolve its host binding and required arguments before execution.")
            return cleaned
        elif not _is_verified_dcc_capability(
            cleaned,
            operation,
            params,
            context_candidates=context_candidates,
        ):
            from tech_connector.game_engine.integration.dcc_operation_service import build_dcc_capability_gap_plan

            gap = build_dcc_capability_gap_plan(
                str(cleaned.get("host") or ""),
                operation,
                original_request=str(cleaned.get("interpreted_request") or ""),
            )
            search_call = {
                "action_type": "search_project",
                "arguments": {
                    "query": (
                        f"registered {cleaned.get('host') or 'DCC'} operation or bridge adapter "
                        f"for {operation}"
                    ),
                    "scope": "project",
                },
                "reason": "Prove whether an equivalent callable exists before creating a new adapter.",
            }
            cleaned.update(
                {
                    "intent_category": "dcc_capability_acquisition",
                    "primary_route": "target_discovery",
                    "goal_type": "modify",
                    "deliverable": "registered_dcc_capability",
                    "scope": "project",
                    "target": operation,
                    "mutation_requested": True,
                    "execution_requested": False,
                    "steps": list(gap.get("steps") or []),
                    "function_calls": [search_call] if "search_project" in allowed else [],
                    "capability_gap": gap,
                    "unknowns": [f"verified registered DCC callable for {operation}"],
                    "clarification_question": "",
                    "confidence": max(float(cleaned.get("confidence") or 0.0), 0.9),
                }
            )
            cleaned.setdefault("reasons", []).append(
                "Blocked an unregistered DCC callable and planned concrete capability acquisition before execution."
            )
            calls = list(cleaned["function_calls"])
        elif "execute_dcc" in allowed:
            cleaned["scope"] = "host"
            cleaned["function_calls"] = [
                {
                    "action_type": "execute_dcc",
                    "arguments": {
                        "host": str(cleaned.get("host") or ""),
                        "operation": operation,
                        "params": params,
                    },
                    "reason": "Execute the verified registered DCC operation after approval and preflight.",
                }
            ]
            calls = list(cleaned["function_calls"])

    if not calls and str(cleaned.get("primary_route") or "") in {"project_search", "target_discovery"} and "search_project" in allowed:
        target = str(cleaned.get("target") or "")
        cleaned["function_calls"] = [
            {
                "action_type": "search_project",
                "arguments": {
                    "query": str(cleaned.get("behavior") or cleaned.get("interpreted_request") or ""),
                    "target_file": target,
                    "scope": "exact_file" if target else "project",
                },
                "reason": "Gather evidence required by the planned project request.",
            }
        ]
    # Availability is not an argument contract. Apply the same validator to
    # every composed/fallback DCC call before presenting an executable graph.
    from tech_connector.services.action_execution_engine import _bind_dcc_action
    argument_findings = []
    # Validate the final list, including fallback calls created above.
    for call in cleaned.get("function_calls") or []:
        if call.get('action_type') not in {'execute_dcc', 'query_dcc'}:
            continue
        action = {"type": call["action_type"], "args": call.get("arguments") or {}}
        *_, findings = _bind_dcc_action(action, cleaned.get("host") or "")
        argument_findings.extend(findings)
    if argument_findings:
        cleaned.update(function_calls=[], execution_requested=False,
            planning_failure='DCC call arguments are unresolved or invalid: ' + '; '.join(argument_findings)[:1200])
        calls = []

    locked_target = (resolved_references.get("that_file") or {}).get("value")
    selected = (resolved_references.get("those_files") or {}).get("value")
    if "those_files" in resolved_references or (not locked_target and cleaned.get("scope") == "selected_files"):
        if not (isinstance(selected, (list, tuple)) and selected
                and all(isinstance(item, str) and item.strip() for item in selected)):
            cleaned.update(function_calls=[], execution_requested=False,
                           planning_failure="The selected file set is unresolved.")
            return cleaned
        cleaned.update(scope="selected_files", target="")
        binding = {"scope": "selected_files", "target_files": list(selected)}
    elif isinstance(locked_target, str) and locked_target.strip():
        if cleaned.get("target") and Path(str(cleaned["target"])) != Path(locked_target):
            cleaned["reasons"] = [*(cleaned.get("reasons") or []),
                "Replaced a planner target that contradicted the resolved conversation reference."]
        cleaned.update(scope="exact_file", target=locked_target)
        binding = {"scope": "exact_file", "target_file": locked_target}
    elif "that_file" in resolved_references:
        cleaned.update(function_calls=[], execution_requested=False,
                       planning_failure="The referenced file is unresolved.")
        return cleaned
    else:
        binding = {}
    if binding:
        for call in cleaned.get("function_calls") or []:
            if call.get("action_type") == "search_project":
                arguments = dict(call.get("arguments") or {})
                arguments.pop("target_file", None)
                arguments.pop("target_files", None)
                call["arguments"] = {**arguments, **binding}
    cleaned["confidence"] = max(0.0, min(1.0, float(cleaned.get("confidence") or 0.0)))
    raw_unknowns = [str(item) for item in cleaned.get("unknowns") or [] if str(item).strip()]
    has_explicit_dcc_target = bool(
        str(cleaned.get("primary_route") or "") == "dcc_execute"
        and str(cleaned.get("target") or "").strip()
    )
    cleaned["unknowns"] = [
        item
        for item in raw_unknowns
        if not re.search(
            r"observable validation|proves? (?:that )?.*succeed|how .*success .*observed|validation .*success",
            item,
            re.IGNORECASE,
        )
        and not (
            has_explicit_dcc_target
            and re.search(
                r"(?:the )?exact target (?:to|for) (?:modify|execute)",
                item,
                re.IGNORECASE,
            )
        )
    ]
    if len(cleaned["unknowns"]) != len(raw_unknowns):
        cleaned.setdefault("reasons", []).append(
            "Removed planner unknowns already resolved by explicit targets or the standard validation contract."
        )
    cleaned["context_requests"] = [dict(item) for item in cleaned.get("context_requests") or [] if isinstance(item, dict)]
    return cleaned
