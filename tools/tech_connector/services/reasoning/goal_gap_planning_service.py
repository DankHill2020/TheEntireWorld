"""Goal-driven capability gap planning.

This service is deterministic and intentionally lightweight. It does not execute
work or perform research. It turns a user goal into capability nodes, missing
links, gap resolution options, and learning recommendations so planning can account for
the real A-to-Z path instead of assuming a direct implementation step exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import Any, Iterable

from tech_connector.services.reasoning.goal_gap_action_templates import (
    _qt_runner_contract as _qt_runner_contract,
    _rollback_journal_contract as _rollback_journal_contract,
    _router_evidence_contract as _router_evidence_contract,
    _default_code_contract as _default_code_contract,
    _operation_runner_files as _operation_runner_files,
    _validation_commands_for_python_files as _validation_commands_for_python_files,
    _code_action_plans as _code_action_plans,
    _unreal_graph_plans as _unreal_graph_plans,
    _animation_transfer_plans as _animation_transfer_plans,
)
from tech_connector.services.reasoning.goal_gap_capability_rules import (
    CapabilityNode,
    GapResolutionOption,
    CapabilityResolutionStrategy,
    OperationActionType,
    ArtifactType,
    CapabilityPattern,
    _uniq,
    _slug,
    _function_slug,
    _goal_from_prompt,
    _build_problem_formulation,
    _capability_nodes_from_problem_formulation,
    _problem_formulation_requires_pause,
    _terms,
    _node,
    RESOLUTION_STRATEGIES,
    ACTION_TYPES,
    ARTIFACT_TYPES,
    PATTERNS,
    _matched_patterns,
    _generic_pattern,
    _is_quick_direct_action,
    _quick_direct_pattern,
    _contextual_knowledge_evidence,
    _capability_registry_evidence,
    _known_capability_evidence,
    _strategy_by_key,
    _strategy_keys_for_node,
    _is_animation_source_node,
    _is_external_asset_source_node,
    _prompt_wants_generated_asset,
    _provider_candidates_for_node,
    _resolution_strategy_plan,
    _choose_strategy_for_node,
    _adaptive_sequence,
    _action_type_by_key,
    _action_keys_for_sequence_item,
)

def _operation_action_catalog() -> list[dict[str, Any]]:
    return [action_type.to_dict() for action_type in ACTION_TYPES]


def _planned_call_for_action(item: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    action_type = str(item.get("action_type") or "")
    capability = str(item.get("capability") or "")
    prompt = str(decision.get("prompt") or decision.get("original_prompt") or "")
    host = _execution_context_for_action(item).get("host", "")
    capability_text = f"{capability} {prompt}".lower()
    wants_qt_operation_runner = any(
        term in capability_text
        for term in (
            "operation runner",
            "operation catalog",
            "registered unreal/dcc operation",
            "edit its arguments as json",
        )
    )
    wants_rollback_journal = any(term in capability_text for term in ("rollback journal", "failed write", "recovery after a failed"))
    wants_prompt_router_evidence = any(term in capability_text for term in ("prompt router", "fuzz regression", "attribution paths", "route evidence"))
    if wants_qt_operation_runner:
        expected_code_dependencies, expected_code_payload = _qt_runner_contract()
    elif wants_rollback_journal:
        expected_code_dependencies, expected_code_payload = _rollback_journal_contract()
    elif wants_prompt_router_evidence:
        expected_code_dependencies, expected_code_payload = _router_evidence_contract()
    else:
        expected_code_dependencies, expected_code_payload = _default_code_contract()
    common = {
        "callable": action_type,
        "implementation_status": "registered_or_adapter_required",
        "capability": capability,
        "host": host,
        "source_prompt": prompt,
        "required_context": [
            "active project root",
            "focused target resolution",
            "operation registry entry",
            "rollback/validation policy",
        ],
        "arguments": {},
        "dependencies": [],
        "expected_outputs": [],
        "readback_validation": list(item.get("validates_with") or []),
        "fallback": "stop and report missing callable, target, permission, or validation evidence before execution",
    }
    plans: dict[str, dict[str, Any]] = {
        **_code_action_plans(
            prompt, expected_code_dependencies, expected_code_payload, wants_qt_operation_runner
        ),
        **_unreal_graph_plans(capability),
        **_animation_transfer_plans(),
    }
    generic_plans = {
        "execute_internal_function": {
            "callable": "operation_catalog.resolve_and_execute",
            "implementation_status": "registry_lookup_required",
            "arguments": {
                "query": capability or str(item.get("label") or ""),
                "host": host,
                "required_capability": capability,
                "inputs": "resolved from operation contract artifacts",
            },
            "dependencies": ["authoritative operation catalog", "resolved callable metadata"],
            "expected_outputs": ["execution result", "called function id"],
        },
        "run_dcc_operation": {
            "callable": "dcc_operation_service.execute_registered_operation",
            "implementation_status": "registry_lookup_required",
            "arguments": {
                "host": host,
                "operation_key": capability or "resolved host operation",
                "target": "resolved active asset/scene/node",
                "inputs": "resolved from host context and prompt slots",
            },
            "dependencies": ["host status green or plan-only fallback", "operation registry entry", "target resolver"],
            "expected_outputs": ["host operation result", "host readback"],
        },
        "run_python_function": {
            "callable": "local_python.execute_validated_helper",
            "implementation_status": "generated_or_registry_lookup_required",
            "arguments": {
                "function": "resolved indexed helper or generated wrapper",
                "inputs": "typed artifacts from previous step",
                "timeout_seconds": 60,
            },
            "dependencies": ["py_compile", "function signature contract"],
            "expected_outputs": ["return value", "files/artifacts produced"],
        },
        "validate_result": {
            "callable": "validation_planner.run_readback_checks",
            "implementation_status": "registered_operation",
            "arguments": {
                "capability": capability,
                "checks": list(item.get("validates_with") or []),
                "artifacts": "outputs from previous operation",
            },
            "dependencies": ["previous operation output"],
            "expected_outputs": ["validation report", "warnings/errors"],
        },
    }
    payload = dict(common)
    payload.update(plans.get(action_type) or generic_plans.get(action_type) or {})
    return payload


def _mixed_operation_sequence(adaptive_sequence: list[dict[str, Any]], decision: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    decision = dict(decision or {})
    steps: list[dict[str, Any]] = []
    index = 1
    for item in adaptive_sequence:
        for action_key in _action_keys_for_sequence_item(item, decision):
            action_type = _action_type_by_key(action_key)
            row = {
                "step": index,
                "capability": item.get("capability", ""),
                "strategy": item.get("strategy", ""),
                "action_type": action_type.key,
                "label": action_type.label,
                "category": action_type.category,
                "host": action_type.host,
                "requires_network": action_type.requires_network,
                "requires_approval": action_type.requires_approval,
                "requires_license_check": action_type.requires_license_check,
                "report_sources": action_type.report_sources,
                "validates_with": list(action_type.validates_with),
            }
            row["planned_call"] = _planned_call_for_action(row, decision)
            steps.append(row)
            index += 1
    return steps


def _artifact_type_by_key(key: str) -> ArtifactType:
    for artifact_type in ARTIFACT_TYPES:
        if artifact_type.key == key:
            return artifact_type
    return ARTIFACT_TYPES[0]


def _artifact_catalog() -> list[dict[str, Any]]:
    return [artifact_type.to_dict() for artifact_type in ARTIFACT_TYPES]


def _artifacts_for_action(action_type: str, capability: str, *, output: bool) -> list[dict[str, Any]]:
    mapping = {
        "execute_internal_function": (("executable_function",), ("execution_result",)),
        "run_python_function": (("source_code", "file"), ("execution_result", "compatibility_report")),
        "run_dcc_operation": (("blender_object", "maya_node", "unreal_asset"), ("execution_result", "skeleton", "skeletal_mesh")),
        "web_knowledge_search": (("documentation",), ("documentation", "asset_candidate_list")),
        "github_candidate_review": (("documentation",), ("repository", "license_record", "provenance_record")),
        "plugin_candidate_review": (("documentation",), ("plugin", "license_record", "provenance_record")),
        "download_or_ingest_asset": (("asset_candidate_list", "license_record"), ("file", "animation_clip", "provenance_record")),
        "import_unreal_asset": (("file", "animation_clip", "skeleton"), ("unreal_asset", "execution_result")),
        "blueprint.scan": (("unreal_asset",), ("workflow", "execution_result")),
        "anim_graph.add_state": (("unreal_asset", "animation_clip"), ("unreal_asset", "execution_result")),
        "anim_graph.add_transition_rule": (("unreal_asset", "workflow"), ("unreal_asset", "execution_result")),
        "anim_graph.wire_state_machine_to_output_pose": (("unreal_asset", "workflow"), ("unreal_asset", "execution_result")),
        "blueprint.compile_and_save": (("unreal_asset",), ("unreal_asset", "validation_report")),
        "niagara.create_emitter": (("unreal_asset", "source_code"), ("unreal_asset", "execution_result")),
        "blueprint.add_event": (("unreal_asset", "workflow"), ("unreal_asset", "execution_result")),
        "blueprint.attach_to_socket": (("unreal_asset", "workflow"), ("unreal_asset", "execution_result")),
        "unreal.create_validation_map": (("unreal_asset", "workflow"), ("validation_report", "unreal_asset")),
        "blender.clean_animation": (("blender_object", "animation_clip"), ("animation_clip", "execution_result")),
        "blender.export_fbx": (("animation_clip", "blender_object"), ("file", "provenance_record")),
        "unreal.retarget_animation": (("unreal_asset", "skeleton"), ("unreal_asset", "compatibility_report")),
        "unreal.create_blendspace": (("unreal_asset", "animation_clip", "skeleton"), ("unreal_asset", "execution_result")),
        "maya.adjust_facial_control_rig": (("maya_node",), ("animation_clip", "file", "execution_result")),
        "metahuman.propagate_dna": (("file", "animation_clip"), ("file", "provenance_record", "compatibility_report")),
        "unreal.hook_facial_animbp_slot": (("unreal_asset", "animation_clip"), ("unreal_asset", "execution_result")),
        "sequencer.validate_playback": (("unreal_asset", "animation_clip"), ("validation_report",)),
        "generate_code_or_wrapper": (("documentation", "compatibility_report"), ("source_code", "executable_function")),
        "register_capability": (("execution_result", "validation_report"), ("workflow", "executable_function")),
        "validate_result": (("execution_result",), ("validation_report",)),
    }
    inputs, outputs = mapping.get(action_type, (("file",), ("execution_result",)))
    selected = outputs if output else inputs
    return [
        {
            "artifact_type": key,
            "label": _artifact_type_by_key(key).label,
            "capability": capability,
            "required": not output,
        }
        for key in selected
    ]


def _execution_context_for_action(item: dict[str, Any]) -> dict[str, Any]:
    action_type = str(item.get("action_type") or "")
    host = str(item.get("host") or "")
    capability = str(item.get("capability") or "").lower()
    if not host:
        if action_type == "import_unreal_asset" or "unreal" in capability:
            host = "unreal"
        elif "blender" in capability:
            host = "blender"
        elif "maya" in capability:
            host = "maya"
        elif action_type in {"run_python_function", "generate_code_or_wrapper"}:
            host = "local_python"
        elif item.get("requires_network"):
            host = "web_service"
        else:
            host = "local"
    return {
        "host": host,
        "workspace": "job_workspace",
        "project": "active_project",
        "active_asset": "",
    }


def _provider_id_for_action(item: dict[str, Any]) -> str:
    action_type = str(item.get("action_type") or "")
    host = _execution_context_for_action(item).get("host", "local")
    if action_type == "web_knowledge_search":
        return "source_policy.research"
    if action_type == "github_candidate_review":
        return "github_ingest_service"
    if action_type == "plugin_candidate_review":
        return "plugin_registry"
    if action_type == "import_unreal_asset":
        return "unreal_bridge"
    if action_type == "run_dcc_operation":
        return f"{host}_bridge"
    if action_type == "run_python_function":
        return "local_python"
    if action_type.startswith("code."):
        return "local_code_operation_catalog"
    if action_type.startswith(("blueprint.", "anim_graph.", "niagara.", "unreal.", "sequencer.")):
        return "unreal_operation_catalog"
    if action_type.startswith("blender."):
        return "blender_operation_catalog"
    if action_type.startswith("maya."):
        return "maya_operation_catalog"
    if action_type.startswith("metahuman."):
        return "external_tools.metahuman_dna"
    return "tech_connector"


def _operation_action_contracts(mixed_sequence: list[dict[str, Any]], decision: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    decision = dict(decision or {})
    contracts: list[dict[str, Any]] = []
    for item in mixed_sequence:
        action_type = str(item.get("action_type") or "")
        capability = str(item.get("capability") or "")
        requires_network = bool(item.get("requires_network", False))
        requires_approval = bool(item.get("requires_approval", False))
        requires_license = bool(item.get("requires_license_check", False))
        planned_call = dict(item.get("planned_call") or _planned_call_for_action(item, decision))
        contracts.append(
            {
                "id": f"action_{int(item.get('step') or 0):03d}_{action_type}",
                "action_type": action_type,
                "capability": capability,
                "planned_call": planned_call,
                "callable": planned_call.get("callable", action_type),
                "call_arguments": planned_call.get("arguments", {}),
                "call_dependencies": planned_call.get("dependencies", []),
                "inputs": _artifacts_for_action(action_type, capability, output=False),
                "outputs": _artifacts_for_action(action_type, capability, output=True),
                "preconditions": [
                    "required inputs are present",
                    "execution context is available",
                    "user approval is recorded" if requires_approval else "",
                    "network is available" if requires_network else "",
                    "license is acceptable" if requires_license else "",
                ],
                "postconditions": [
                    "declared outputs are produced or failure is reported",
                    "validation evidence is captured",
                    "provenance is recorded for external resources" if requires_network else "",
                ],
                "execution_context": _execution_context_for_action(item),
                "execution_host": _execution_context_for_action(item).get("host", ""),
                "provider_id": _provider_id_for_action(item),
                "permissions": [
                    "network" if requires_network else "",
                    "user_approval" if requires_approval else "",
                    "license_review" if requires_license else "",
                ],
                "approval_policy": "required_before_execution" if requires_approval else "not_required",
                "network_requirement": "required" if requires_network else "not_required",
                "estimated_cost": None,
                "estimated_duration": None,
                "confidence": 0.72 if requires_network else 0.84,
                "retry_policy": {
                    "max_attempts": 2,
                    "retry_on": ["transient_failure", "timeout"] if requires_network else ["transient_failure"],
                },
                "rollback_policy": {
                    "strategy": "remove_outputs_or_restore_previous_state",
                    "requires_snapshot": action_type in {"import_unreal_asset", "download_or_ingest_asset", "generate_code_or_wrapper", "code.apply_patch"},
                },
                "validation_steps": list(planned_call.get("readback_validation") or item.get("validates_with") or []),
                "provenance": {
                    "trust_state": "approved_external" if requires_approval else ("source_reported" if requires_network else "trusted_internal_candidate"),
                    "source_url_required": bool(item.get("report_sources", False)),
                    "license_required": requires_license,
                    "security_review_required": action_type in {"github_candidate_review", "plugin_candidate_review", "download_or_ingest_asset"},
                },
            }
        )
    for contract in contracts:
        contract["preconditions"] = [item for item in contract["preconditions"] if item]
        contract["postconditions"] = [item for item in contract["postconditions"] if item]
        contract["permissions"] = [item for item in contract["permissions"] if item]
    return contracts


def _mixed_operation_graph(contracts: list[dict[str, Any]]) -> dict[str, Any]:
    nodes = []
    edges = []
    for index, contract in enumerate(contracts):
        nodes.append(
            {
                "id": contract["id"],
                "action_type": contract["action_type"],
                "capability": contract["capability"],
                "execution_host": contract["execution_host"],
                "provider_id": contract["provider_id"],
                "planned_call": contract.get("planned_call", {}),
                "inputs": contract["inputs"],
                "outputs": contract["outputs"],
            }
        )
        if index > 0:
            previous = contracts[index - 1]
            edges.append(
                {
                    "from": previous["id"],
                    "to": contract["id"],
                    "artifact_flow": [
                        artifact.get("artifact_type", "")
                        for artifact in previous.get("outputs", [])
                        if artifact.get("artifact_type")
                    ][:3],
                    "condition": "previous action validated or produced recoverable warning",
                }
            )
    return {
        "framework": "mixed_operation_graph_v1",
        "base_graph": "reasoning_runtime.action.action_graph_service.ActionGraph",
        "supports": [
            "typed_artifact_edges",
            "conditionals",
            "fallback_providers",
            "parallel_discovery",
            "approval_gates",
            "retries",
            "rollback",
            "human_interaction",
            "async_waits",
        ],
        "nodes": nodes,
        "edges": edges,
    }


def _action_graph_type_for_contract(contract: dict[str, Any]) -> str:
    action_type = str(contract.get("action_type") or "")
    mapping = {
        "execute_internal_function": "execute_dcc_capability",
        "run_python_function": "execute_python",
        "run_dcc_operation": "execute_dcc",
        "web_knowledge_search": "search_docs",
        "github_candidate_review": "github_search",
        "plugin_candidate_review": "resolve_dcc_capability",
        "download_or_ingest_asset": "github_ingest",
        "import_unreal_asset": "execute_unreal_python",
        "generate_code_or_wrapper": "generate_python",
        "register_capability": "index_repository",
        "validate_result": "validate",
    }
    if action_type.startswith(("blueprint.", "anim_graph.", "niagara.", "unreal.", "sequencer.")):
        return "execute_unreal_python"
    if action_type.startswith("code."):
        return "execute_python"
    if action_type.startswith("blender."):
        return "execute_dcc"
    if action_type.startswith("maya."):
        return "execute_dcc"
    if action_type.startswith("metahuman."):
        return "execute_python"
    return mapping.get(action_type, "validate")


def _canonical_action_graph(
    goal: str,
    contracts: list[dict[str, Any]],
    graph: dict[str, Any],
    materialization_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Represent mixed operations using the existing ActionGraph-compatible shape."""
    actions: list[dict[str, Any]] = []
    previous_id = ""
    for contract in contracts:
        action_id = contract.get("id", "")
        action_type = _action_graph_type_for_contract(contract)
        action = {
            "id": action_id,
            "action_id": action_id,
            "type": action_type,
            "action_type": action_type,
            "title": str(contract.get("action_type") or action_type).replace("_", " ").title(),
            "description": f"{contract.get('action_type', action_type)} for {contract.get('capability', '')}",
            "args": {
                "capability": contract.get("capability", ""),
                "provider_id": contract.get("provider_id", ""),
                "execution_context": contract.get("execution_context", {}),
                "planned_call": contract.get("planned_call", {}),
                "operation_contract": contract,
            },
            "input": {
                "capability": contract.get("capability", ""),
                "provider_id": contract.get("provider_id", ""),
                "execution_context": contract.get("execution_context", {}),
                "planned_call": contract.get("planned_call", {}),
                "operation_contract": contract,
            },
            "depends_on": [previous_id] if previous_id else [],
            "dependency_action_ids": [previous_id] if previous_id else [],
            "target_refs": contract.get("outputs", []),
            "source_refs": contract.get("inputs", []),
            "requires_approval": contract.get("approval_policy") == "required_before_execution",
            "status": "planned",
            "validation_status": "not_validated",
            "diagnostics": [
                "Generated from goal gap planner universal operation contract.",
                "Typed artifacts and execution context are carried in args.operation_contract.",
            ],
            "pipeline_materialization": (materialization_plan or {}).get("by_action_id", {}).get(action_id, {}),
        }
        actions.append(action)
        previous_id = action_id
    try:
        from reasoning_runtime.action.action_graph_service import normalize_action_graph, validate_action_graph

        data = normalize_action_graph(
            {
                "goal": goal,
                "intent": "mixed_operation",
                "planner": "goal_gap_planning_service",
                "confidence": 0.72,
                "diagnostics": [
                    "Uses canonical ActionGraph with universal operation contracts attached.",
                    "mixed_operation_graph carries typed artifact edges and future graph features.",
                ],
                "actions": actions,
                "mixed_operation_graph": graph,
                "pipeline_materialization_plan": materialization_plan or {},
            }
        )
        data["validation"] = validate_action_graph(data)
        return data
    except Exception:
        return {
            "goal": goal,
            "intent": "mixed_operation",
            "planner": "goal_gap_planning_service",
            "confidence": 0.72,
            "diagnostics": ["ActionGraph normalization unavailable."],
            "actions": actions,
            "mixed_operation_graph": graph,
            "pipeline_materialization_plan": materialization_plan or {},
            "validation": {"valid": False, "errors": ["ActionGraph normalization unavailable."], "warnings": []},
        }


def _is_control_orchestration_action(action_type: str) -> bool:
    return action_type in {"github_candidate_review", "plugin_candidate_review"}


def _has_registered_callable(contract: dict[str, Any]) -> bool:
    action_type = str(contract.get("action_type") or "")
    provider = str(contract.get("provider_id") or "")
    if action_type == "execute_internal_function":
        return True
    if action_type == "run_dcc_operation" and provider.endswith("_bridge"):
        return True
    if action_type == "import_unreal_asset" and provider == "unreal_bridge":
        return True
    if action_type in {
        "code.search_project",
        "code.inspect_symbols",
        "code.plan_patch",
        "code.plan_expected_code",
        "code.validate_expected_code",
        "code.validate_patch_in_temp_workspace",
        "code.apply_patch",
        "code.update_tests",
        "code.run_tests",
        "blueprint.scan",
        "anim_graph.add_state",
        "anim_graph.add_transition_rule",
        "anim_graph.wire_state_machine_to_output_pose",
        "blueprint.compile_and_save",
        "blueprint.attach_to_socket",
        "blueprint.add_event",
        "niagara.create_emitter",
        "unreal.create_validation_map",
        "unreal.retarget_animation",
        "unreal.create_blendspace",
        "unreal.hook_facial_animbp_slot",
        "sequencer.validate_playback",
        "blender.scan_animation",
        "blender.clean_animation",
        "blender.export_fbx",
        "maya.scan_facial_rig",
        "maya.adjust_facial_control_rig",
        "metahuman.propagate_dna",
    }:
        return True
    if action_type in {"register_capability", "validate_result"}:
        return True
    return False


def _materialization_kind(contract: dict[str, Any]) -> str:
    action_type = str(contract.get("action_type") or "")
    if action_type in {"download_or_ingest_asset", "github_candidate_review", "plugin_candidate_review"}:
        return "third_party_wrapper"
    if action_type == "web_knowledge_search":
        return "provider_operation"
    if action_type in {"run_python_function", "generate_code_or_wrapper"}:
        return "generated_function"
    return "generated_adapter"


def _generated_capability_path(contract: dict[str, Any]) -> str:
    host = _function_slug(str(contract.get("execution_host") or "local"), fallback="local")
    capability = _function_slug(str(contract.get("capability") or contract.get("action_type") or "operation"))
    action_type = str(contract.get("action_type") or "")
    if action_type in {"download_or_ingest_asset", "github_candidate_review", "plugin_candidate_review"}:
        return f"third_party/wrappers/{capability}/adapter.py"
    if action_type == "web_knowledge_search":
        return f"tool_output/generated_adapters/{host}/{capability}_provider.py"
    return f"tool_output/generated_functions/{host}/{capability}.py"


def _manifest_path_for_implementation(implementation_path: str) -> str:
    base = implementation_path.rsplit(".", 1)[0]
    return f"{base}.manifest.yaml"


def _pipeline_materialization_plan(
    contracts: list[dict[str, Any]],
    graph: dict[str, Any],
    canonical_graph: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Plan how a solved mixed operation can become a reusable pipeline.

    Planning may mention generated files, but it must not write them. Actual
    function generation belongs to an approved materialization/save step.
    """
    candidates: list[dict[str, Any]] = []
    by_action_id: dict[str, dict[str, Any]] = {}
    for contract in contracts:
        action_id = str(contract.get("id") or "")
        action_type = str(contract.get("action_type") or "")
        capability = str(contract.get("capability") or action_type)
        control_node = _is_control_orchestration_action(action_type)
        registered = _has_registered_callable(contract)
        materializable = not control_node
        implementation_path = ""
        manifest_path = ""
        entry_point = ""
        status = "registered_callable" if registered else "planned_not_written"
        if materializable and not registered:
            implementation_path = _generated_capability_path(contract)
            manifest_path = _manifest_path_for_implementation(implementation_path)
            entry_point = "execute"
        node_plan = {
            "action_id": action_id,
            "capability": capability,
            "action_type": action_type,
            "node_kind": "control_flow" if control_node else "executable_operation",
            "pipeline_node_type": "approval_or_selection" if control_node else "operation",
            "registered_callable": registered,
            "materializable": materializable,
            "materialization_kind": "control_node" if control_node else (_materialization_kind(contract) if not registered else "existing_callable"),
            "status": "control_node_no_function_required" if control_node else status,
            "promotion_scope_default": "pipeline_local" if not registered else "internal",
            "trust_state": (
                "orchestration_only"
                if control_node
                else ("trusted_internal" if registered else "untrusted_until_validated")
            ),
            "implementation": {
                "path": implementation_path,
                "entry_point": entry_point,
                "contract": "OperationContext + inputs -> OperationResult",
            },
            "manifest": {
                "path": manifest_path,
                "schema": "tech_connector.operation_manifest.v1" if manifest_path else "",
                "must_declare": [
                    "id",
                    "entry_point",
                    "inputs",
                    "outputs",
                    "host_environment",
                    "dependencies",
                    "provenance",
                    "trust_level",
                    "validation_state",
                    "pipeline_node_metadata",
                ] if manifest_path else [],
            },
            "inputs": list(contract.get("inputs") or []),
            "outputs": list(contract.get("outputs") or []),
            "validation": {
                "required": bool(materializable),
                "steps": list(contract.get("validation_steps") or []),
                "minimum_checks": [
                    "generated implementation imports or host adapter resolves",
                    "declared inputs and outputs match operation contract",
                    "manifest validates",
                    "operation can be called by pipeline runtime",
                ] if materializable and not registered else [],
            },
            "registration": {
                "required_before_pipeline_run": bool(materializable and not registered),
                "registry_target": "capability_registry",
                "replace_temporary_action_with": f"capability:{_function_slug(capability)}" if materializable and not registered else "",
            },
        }
        by_action_id[action_id] = node_plan
        if contract.get("approval_policy") == "required_before_execution":
            candidates.append(
                {
                    "action_id": f"{action_id}_approval",
                    "capability": capability,
                    "action_type": "approval_gate",
                    "node_kind": "control_flow",
                    "pipeline_node_type": "approval_or_selection",
                    "registered_callable": False,
                    "materializable": False,
                    "materialization_kind": "control_node",
                    "status": "control_node_no_function_required",
                    "promotion_scope_default": "pipeline_local",
                    "trust_state": "orchestration_only",
                    "implementation": {
                        "path": "",
                        "entry_point": "",
                        "contract": "approval decision -> continuation state",
                    },
                    "manifest": {
                        "path": "",
                        "schema": "",
                        "must_declare": [],
                    },
                    "inputs": [
                        {
                            "artifact_type": "provenance_record",
                            "label": "ProvenanceRecord",
                            "capability": capability,
                            "required": True,
                        }
                    ],
                    "outputs": [
                        {
                            "artifact_type": "execution_result",
                            "label": "ExecutionResult",
                            "capability": capability,
                            "required": False,
                        }
                    ],
                    "validation": {
                        "required": True,
                        "steps": ["approval is recorded", "selected candidate or operation parameters are explicit"],
                        "minimum_checks": [],
                    },
                    "registration": {
                        "required_before_pipeline_run": False,
                        "registry_target": "pipeline_control_nodes",
                        "replace_temporary_action_with": "",
                    },
                }
            )
        candidates.append(node_plan)

    generated = [item for item in candidates if item["materializable"] and not item["registered_callable"]]
    return {
        "framework": "mixed_operation_materializer_v1",
        "base_graph": graph.get("base_graph", "reasoning_runtime.action.action_graph_service.ActionGraph"),
        "convertible": True,
        "status": "planned_not_written",
        "generated_function_root": "tool_output/generated_functions",
        "generated_adapter_root": "tool_output/generated_adapters",
        "third_party_wrapper_root": "third_party/wrappers",
        "pipeline_package_root": "pipelines/<pipeline_id>",
        "default_promotion_scope": "pipeline_local",
        "promotion_scopes": [
            "temporary_job",
            "pipeline_local",
            "project",
            "user_library",
            "trusted_global",
        ],
        "promotion_policy": [
            "Do not promote generated or third-party code to global trust automatically.",
            "Pipeline-local is the safest default for newly generated functions.",
            "Externally sourced code must be wrapped and must keep license/provenance records.",
            "Credentials must be stored as references, not embedded in generated functions or manifests.",
        ],
        "materialization_steps": [
            "Inspect completed mixed-operation graph.",
            "Reuse registered callables where contracts already match.",
            "Generate functions, adapters, or wrappers only for materializable executable steps without callables.",
            "Write manifests and tests beside generated implementations.",
            "Validate each callable independently.",
            "Register validated capabilities.",
            "Replace temporary action IDs with stable operation IDs.",
            "Emit a pipeline-ready ActionGraph/workflow package.",
        ],
        "pipeline_node_candidates": candidates,
        "generated_callable_candidates": generated,
        "by_action_id": by_action_id,
        "reproducibility_checks": [
            "Every executable step has a callable implementation or generated wrapper plan.",
            "All dependencies, host versions, credentials, approvals, and provenance are explicit.",
            "User choices are represented as pipeline inputs or approval nodes.",
            "External assets are dynamically resolved or safely referenced with license records.",
            "Rollback and validation steps survive conversion from mixed operation to pipeline.",
        ],
        "canonical_action_graph": {
            "framework": "reasoning_runtime.action.action_graph_service.ActionGraph",
            "action_count": len((canonical_graph or {}).get("actions") or []),
            "validation": (canonical_graph or {}).get("validation", {}),
        },
    }


def _approval_gates(strategy_plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    gates: list[dict[str, Any]] = []
    for item in strategy_plan:
        for strategy in list(item.get("strategies") or []):
            if not isinstance(strategy, dict):
                continue
            if not strategy.get("pause_before_execution"):
                continue
            gates.append(
                {
                    "capability": item.get("capability", ""),
                    "label": item.get("label", ""),
                    "strategy": strategy.get("key", ""),
                    "requires_link": True,
                    "requires_fit_explanation": True,
                    "requires_license_check": bool(strategy.get("requires_license_check", False)),
                    "requires_user_approval": True,
                    "approval_prompt": strategy.get("approval_prompt", ""),
                }
            )
    return gates


def _source_report_requirements(strategy_plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    requirements: list[dict[str, Any]] = []
    for item in strategy_plan:
        for strategy in list(item.get("strategies") or []):
            if not isinstance(strategy, dict):
                continue
            if not strategy.get("requires_internet") or strategy.get("pause_before_execution"):
                continue
            requirements.append(
                {
                    "capability": item.get("capability", ""),
                    "label": item.get("label", ""),
                    "strategy": strategy.get("key", ""),
                    "report_links": True,
                    "report_relevance": True,
                    "report_knowledge_added": True,
                    "approval_required": False,
                    "report_prompt": strategy.get("approval_prompt", ""),
                }
            )
    return requirements


def _planned_actions_from_path(path: list[dict[str, Any]], options: list[GapResolutionOption]) -> list[str]:
    actions: list[str] = []
    if path:
        actions.append("Inspect and confirm the current goal, target context, and existing capabilities before editing.")
    for item in path[1:7]:
        label = str(item.get("label") or item.get("capability") or "").strip()
        status = str(item.get("status") or "").strip()
        if not label:
            continue
        if status == "known":
            actions.append(f"Reuse or extend: {label}.")
        elif status == "missing_or_unverified":
            actions.append(f"Resolve missing prerequisite: {label}.")
        else:
            actions.append(f"Discover and verify: {label}.")
    if options:
        actions.append(f"Prefer the highest-confidence resolution option: {options[0].label}.")
    actions.append("Stop for approval before risky, destructive, ambiguous, or broad mutation.")
    actions.append("Report progress at each long-running stage and hand off compact findings to the next stage.")
    return list(_uniq(actions))


def _needs_detailed_progress(
    decision: dict[str, Any],
    missing_links: list[dict[str, Any]],
    path: list[dict[str, Any]],
    patterns: list[CapabilityPattern],
) -> bool:
    if len(patterns) == 1 and patterns[0].key.startswith("quick."):
        return False
    if missing_links:
        return True
    if len(path) > 4:
        return True
    if decision.get("requires_plan") or decision.get("requires_confirmation") or decision.get("requires_dcc_connection"):
        return True
    if str(decision.get("risk_level") or "").lower() in {"medium", "high"}:
        return True
    if str(decision.get("compound_kind") or "atomic") != "atomic":
        return True
    mutation = str(decision.get("mutation_scope") or "")
    return bool(mutation and mutation != "read_only")


def _test_plan_from_path(path: list[dict[str, Any]], options: list[GapResolutionOption]) -> list[str]:
    tests: list[str] = []
    for item in path:
        for check in list(item.get("verify") or [])[:2]:
            tests.append(str(check))
    if options:
        tests.append(f"Validate that the selected resolution option worked: {options[0].label}.")
    tests.extend(
        [
            "Confirm the original user-facing goal works in the target app or project.",
            "Confirm existing related behavior still works and was not duplicated or broken.",
            "Report anything that could not be verified and the next safest validation step.",
        ]
    )
    return list(_uniq(tests))[:12]


def _report_outline(needs_detailed_progress: bool) -> list[str]:
    if not needs_detailed_progress:
        return [
            "Completed action",
            "Result or blocker",
        ]
    return [
        "Goal and context used",
        "Path selected and why",
        "Planned actions before mutation",
        "Targets/files/assets/graphs affected",
        "Edits made or operations performed",
        "What was reused versus created",
        "Validation and user test steps",
        "Warnings, unresolved assumptions, rollback or recovery notes",
        "Learning recommendations for future capability gaps",
        "Final outcome: completed, partially completed, blocked, failed, or rolled back",
    ]


def build_goal_gap_plan(prompt: str, decision: dict[str, Any] | None = None) -> dict[str, Any]:
    try:
        from tech_connector.services.settings_service import load_settings
        settings = load_settings()
        custom_module = settings.get("planning_provider_module")
        if custom_module and custom_module != "default":
            from tech_connector.services.modular_provider_utils import invoke_custom_provider, resolve_custom_provider_binding
            return invoke_custom_provider(
                resolve_custom_provider_binding("planning_module", custom_module, "build_goal_gap_plan", settings),
                _build_goal_gap_plan_impl,
                prompt,
                decision
            )
    except Exception as e:
        print(f"Error calling custom build_goal_gap_plan: {e}", flush=True)
    return _build_goal_gap_plan_impl(prompt, decision)

def _build_goal_gap_plan_impl(prompt: str, decision: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build an A-to-Z plan only after the problem is adequately formulated."""
    decision = dict(decision or {})
    decision.setdefault("prompt", prompt)
    decision.setdefault("original_prompt", prompt)
    problem_formulation = _build_problem_formulation(prompt, decision)
    decision["problem_formulation"] = problem_formulation

    # Capability matching may use the original wording, but the formulated
    # problem is authoritative for goal, prerequisites, success, and whether
    # execution is allowed to continue.
    quick_allowed = (
        bool(problem_formulation.get("adequate"))
        and not _problem_formulation_requires_pause(problem_formulation)
        and _is_quick_direct_action(decision)
    )
    patterns = [_quick_direct_pattern(prompt, decision)] if quick_allowed else _matched_patterns(prompt, decision)
    if not patterns:
        # A request is only "quick direct" after formulation confirms that it
        # is actually an execution/direct-action problem rather than a source
        # question containing executable words.
        patterns = [_generic_pattern(prompt, decision)]

    goal = str(
        problem_formulation.get("interpreted_problem")
        or problem_formulation.get("desired_outcome")
        or _goal_from_prompt(prompt)
    )
    known_evidence = _known_capability_evidence(decision, prompt)
    nodes: list[CapabilityNode] = [
        CapabilityNode(
            key="user_goal",
            label=goal,
            status="target",
            evidence=("current prompt", "problem formulation"),
            produces=tuple(problem_formulation.get("deliverables") or ["desired outcome"]),
            verification=tuple(problem_formulation.get("success_conditions") or ["user-visible outcome is testable"]),
        )
    ]
    formulation_nodes = _capability_nodes_from_problem_formulation(problem_formulation)
    pattern_nodes: list[CapabilityNode] = []
    options: list[GapResolutionOption] = []
    questions: list[str] = []
    learning: list[str] = []
    labels: list[str] = []

    for pattern in patterns:
        labels.extend(pattern.labels)
        pattern_nodes.extend(pattern.required_chain)
        options.extend(pattern.resolution_options)
        questions.extend(pattern.questions)
        learning.extend(pattern.learning_recommendations)
    has_specific_pattern = any(
        not pattern.key.startswith(("generic.", "quick."))
        for pattern in patterns
    )
    if has_specific_pattern:
        nodes.extend(pattern_nodes)
    else:
        nodes.extend(formulation_nodes)
        nodes.extend(pattern_nodes)

    deduped_nodes: list[CapabilityNode] = []
    seen_nodes: set[str] = set()
    for node in nodes:
        if node.key in seen_nodes:
            continue
        seen_nodes.add(node.key)
        status = node.status
        evidence = list(node.evidence)
        if node.key != "user_goal":
            label_terms = _terms(node.label)
            if known_evidence and any(term in " ".join(known_evidence).lower() for term in label_terms if len(term) > 4):
                status = "known"
                evidence.extend(known_evidence[:3])
            elif node.requires:
                status = "missing_or_unverified"
            else:
                status = "discoverable"
        deduped_nodes.append(
            CapabilityNode(
                key=node.key,
                label=node.label,
                status=status,
                evidence=_uniq(evidence),
                requires=node.requires,
                produces=node.produces,
                verification=node.verification,
            )
        )

    ranked_options = sorted(options, key=lambda item: item.confidence, reverse=True)
    missing_links = [
        {
            "from": deduped_nodes[index - 1].key if index > 0 else "start",
            "to": node.key,
            "label": node.label,
            "status": node.status,
            "requires": list(node.requires),
            "verification": list(node.verification),
        }
        for index, node in enumerate(deduped_nodes)
        if node.status in {"missing_or_unverified", "unknown", "discoverable"}
    ]
    recommended_path = [
        {
            "step": index,
            "capability": node.key,
            "label": node.label,
            "status": node.status,
            "verify": list(node.verification[:2]),
        }
        for index, node in enumerate(deduped_nodes, start=1)
    ]
    capability_resolution_plan = _resolution_strategy_plan(deduped_nodes, decision)
    adaptive_sequence = _adaptive_sequence(capability_resolution_plan)
    mixed_operation_sequence = _mixed_operation_sequence(adaptive_sequence, decision)
    operation_contracts = _operation_action_contracts(mixed_operation_sequence, decision)
    mixed_operation_graph = _mixed_operation_graph(operation_contracts)
    pipeline_materialization_plan = _pipeline_materialization_plan(operation_contracts, mixed_operation_graph)
    canonical_action_graph = _canonical_action_graph(
        goal,
        operation_contracts,
        mixed_operation_graph,
        pipeline_materialization_plan,
    )
    pipeline_materialization_plan["canonical_action_graph"] = {
        "framework": "reasoning_runtime.action.action_graph_service.ActionGraph",
        "intent": canonical_action_graph.get("intent", ""),
        "planner": canonical_action_graph.get("planner", ""),
        "action_count": len(canonical_action_graph.get("actions") or []),
        "validation": canonical_action_graph.get("validation", {}),
    }
    canonical_action_graph["pipeline_materialization_plan"] = pipeline_materialization_plan
    approval_gates = _approval_gates(capability_resolution_plan)
    source_report_requirements = _source_report_requirements(capability_resolution_plan)
    needs_detailed_progress = _needs_detailed_progress(decision, missing_links, recommended_path, patterns)
    planned_actions = _planned_actions_from_path(recommended_path, ranked_options) if needs_detailed_progress else []
    test_plan = _test_plan_from_path(recommended_path, ranked_options) if needs_detailed_progress else []

    return {
        "framework": "goal_gap_planning_v2",
        "goal": goal,
        "problem_formulation": problem_formulation,
        "meaning_graph": dict(problem_formulation.get("meaning_graph") or {}),
        "problem_adequate": bool(problem_formulation.get("adequate")),
        "problem_can_plan": bool(problem_formulation.get("can_plan")),
        "problem_requires_clarification": bool(problem_formulation.get("requires_clarification")),
        "matched_patterns": _uniq(pattern.key for pattern in patterns),
        "capability_labels": _uniq(labels),
        "known_evidence": list(known_evidence),
        "capability_nodes": [node.to_dict() for node in deduped_nodes],
        "missing_links": missing_links,
        "resolution_options": [option.to_dict() for option in ranked_options[:6]],
        "recommended_gap_path": recommended_path,
        "capability_resolution_plan": capability_resolution_plan,
        "adaptive_sequence": adaptive_sequence,
        "operation_action_catalog": _operation_action_catalog(),
        "artifact_type_catalog": _artifact_catalog(),
        "mixed_operation_sequence": mixed_operation_sequence,
        "operation_contracts": operation_contracts,
        "mixed_operation_graph": mixed_operation_graph,
        "canonical_action_graph": canonical_action_graph,
        "pipeline_materialization_plan": pipeline_materialization_plan,
        "approval_gates": approval_gates,
        "source_report_requirements": source_report_requirements,
        "progress_mode": "detailed" if needs_detailed_progress else "terse",
        "planned_actions": planned_actions,
        "test_plan": test_plan,
        "report_outline": _report_outline(needs_detailed_progress),
        "questions": _uniq(questions),
        "learning_recommendations": _uniq(learning),
        "planning_rules": [
            "Do not route, retrieve, mutate, or execute until the problem formulation is adequate.",
            "Generate the capability/task graph from the meaning graph and desired deliverables, not from raw token overlap.",
            "A handler result is not completion unless it satisfies the problem formulation success conditions.",
            "Treat every missing prerequisite as a planning node, not a failure.",
            "Ask what produces each missing capability before asking the user.",
            "Rank multiple resolution options before choosing one.",
            "For quick direct actions, keep the user report terse and completion-focused.",
            "For longer, risky, or uncertain work, use a documentation-level breakdown of goal, path, targets, edits, validation, risks, and outcome.",
            "Each capability node may resolve through internal functions, workflows, composition, local/project search, official docs, GitHub/plugin acquisition, generated code, or user approval.",
            "Mixed operation sequences may combine internal functions, Python helpers, DCC operations, asset acquisition, imports, validation, and capability registration.",
            "Use the existing ActionGraph as the canonical graph shape; attach universal operation contracts for typed artifacts, state transitions, context, retry, rollback, and provenance.",
            "Every successful mixed operation should be convertible into a pipeline; every executable step must have a registered callable or a generated/wrapped callable plan before pipeline save/run.",
            "Generated functions belong under tool_output/generated_functions or tool_output/generated_adapters by default; third-party code belongs behind wrappers under third_party/wrappers with license and provenance manifests.",
            "Ask for approval before materializing untrusted generated or external code, then validate and register it before making it a reusable pipeline node.",
            "New action types should be added to the action catalog instead of hardcoding new planner branches.",
            "If a capability is acquired or generated, validate it and register it before continuing the original plan.",
            "Web/official knowledge research may proceed without pausing, but the report must include links found, relevance, and what knowledge was used or added.",
            "Before GitHub/plugin/marketplace ingestion, pause and show links, relevance, license/approval needs, and the intended ingest/use plan.",
            "Use local/project knowledge first and request research only when local confidence is weak.",
            "Keep reporting visible progress during long context, model, tool, daemon, or validation work.",
            "After execution, recommend reusable capability relationships that should be persisted.",
        ],
        "next_action": (
            "clarify_problem"
            if _problem_formulation_requires_pause(problem_formulation)
            else ("resolve_missing_links" if missing_links else "execute_validated_path")
        ),
    }


def goal_gap_planning_context(prompt: str, decision: dict[str, Any] | None = None, *, max_chars: int = 3000) -> str:
    plan = build_goal_gap_plan(prompt, decision)
    formulation = dict(plan.get("problem_formulation") or {})
    lines = [
        "GOAL GAP PLANNING:",
        "Use this to connect the user's A-to-Z goal through required intermediate capabilities before execution.",
        f"Goal: {plan['goal']}",
        f"Problem adequate: {str(bool(plan.get('problem_adequate'))).lower()}",
        f"Can plan: {str(bool(plan.get('problem_can_plan'))).lower()}",
        f"Progress mode: {plan.get('progress_mode', 'detailed')}",
    ]
    if formulation:
        lines.extend([
            "Problem formulation:",
            f"- Literal request: {formulation.get('literal_request', '')}",
            f"- Interpreted problem: {formulation.get('interpreted_problem', '')}",
            f"- Desired outcome: {formulation.get('desired_outcome', '')}",
            f"- Deliverables: {', '.join(formulation.get('deliverables') or [])}",
            f"- Action mode: {formulation.get('action_mode', '')}",
        ])
        if formulation.get("unknowns"):
            lines.append("- Unknowns: " + " | ".join(list(formulation.get("unknowns") or [])[:5]))
        if formulation.get("exclusions"):
            lines.append("- Exclusions: " + " | ".join(list(formulation.get("exclusions") or [])[:4]))
    lines.append("Planning rules:")
    lines.extend(f"- {rule}" for rule in plan.get("planning_rules") or [])
    if plan.get("known_evidence"):
        lines.append("Known evidence:")
        lines.extend(f"- {item}" for item in plan["known_evidence"][:6])
    if plan.get("missing_links"):
        lines.append("Missing or unverified links:")
        for link in plan["missing_links"][:8]:
            req = "; ".join(link.get("requires") or [])
            suffix = f" requires {req}" if req else ""
            lines.append(f"- {link.get('label')} ({link.get('status')}){suffix}")
    if plan.get("resolution_options"):
        lines.append("Resolution options:")
        for option in plan["resolution_options"][:4]:
            lines.append(f"- {option['label']} confidence={option['confidence']:.2f}")
            for step in option.get("steps", [])[:4]:
                lines.append(f"  - {step}")
    if plan.get("capability_resolution_plan"):
        lines.append("Capability resolution strategy per step:")
        for item in plan["capability_resolution_plan"][:8]:
            strategies = item.get("strategies") or []
            chosen = item.get("chosen_strategy") or ""
            detail = ""
            if strategies:
                first = strategies[0]
                detail = (
                    f" confidence={float(first.get('confidence') or 0):.2f}"
                    f" internet={str(bool(first.get('requires_internet'))).lower()}"
                    f" approval={str(bool(first.get('requires_approval'))).lower()}"
                )
            lines.append(f"- {item.get('label')} -> {chosen}{detail}")
    if plan.get("adaptive_sequence"):
        lines.append("Adaptive execution sequence:")
        for item in plan["adaptive_sequence"][:8]:
            lines.append(f"- {item.get('action')}: {item.get('label')} via {item.get('strategy')}")
    if plan.get("mixed_operation_sequence"):
        lines.append("Mixed operation sequence:")
        for item in plan["mixed_operation_sequence"][:10]:
            flags = []
            if item.get("requires_network"):
                flags.append("network")
            if item.get("requires_approval"):
                flags.append("approval")
            if item.get("requires_license_check"):
                flags.append("license")
            flag_text = f" ({', '.join(flags)})" if flags else ""
            planned_call = dict(item.get("planned_call") or {})
            call_arguments = dict(planned_call.get("arguments") or {})
            arg_keys = ", ".join(list(call_arguments.keys())[:6])
            callable_name = planned_call.get("callable", "")
            call_text = f" call={callable_name}" if callable_name else ""
            args_text = f" args=[{arg_keys}]" if arg_keys else ""
            lines.append(f"- {item.get('action_type')}: {item.get('capability')} via {item.get('strategy')}{flag_text}{call_text}{args_text}")
    if plan.get("operation_contracts"):
        lines.append("Universal action contracts:")
        for contract in plan["operation_contracts"][:6]:
            inputs = ", ".join(item.get("artifact_type", "") for item in contract.get("inputs", [])[:3])
            outputs = ", ".join(item.get("artifact_type", "") for item in contract.get("outputs", [])[:3])
            call_arguments = dict(contract.get("call_arguments") or {})
            arg_keys = ", ".join(list(call_arguments.keys())[:6])
            call_text = f" call={contract.get('callable', '')}" if contract.get("callable") else ""
            args_text = f" args=[{arg_keys}]" if arg_keys else ""
            lines.append(
                f"- {contract.get('id')}: {contract.get('action_type')} on {contract.get('execution_host')} "
                f"inputs=[{inputs}] outputs=[{outputs}]{call_text}{args_text}"
            )
    if plan.get("mixed_operation_graph"):
        graph = plan["mixed_operation_graph"]
        lines.append(
            f"Canonical graph basis: {graph.get('base_graph', 'ActionGraph')} "
            f"nodes={len(graph.get('nodes') or [])} edges={len(graph.get('edges') or [])}"
        )
    if plan.get("pipeline_materialization_plan"):
        materializer = plan["pipeline_materialization_plan"]
        lines.append("Pipeline materialization:")
        lines.append(
            f"- Convertible={str(bool(materializer.get('convertible'))).lower()} "
            f"default_scope={materializer.get('default_promotion_scope', '')} "
            f"generated_candidates={len(materializer.get('generated_callable_candidates') or [])}"
        )
        for item in list(materializer.get("generated_callable_candidates") or [])[:5]:
            implementation = item.get("implementation") or {}
            lines.append(
                f"- {item.get('capability')}: {item.get('materialization_kind')} -> "
                f"{implementation.get('path', '')}"
            )
    if plan.get("approval_gates"):
        lines.append("Source review / approval gates:")
        for gate in plan["approval_gates"][:6]:
            lines.append(
                f"- Pause before {gate.get('strategy')} for {gate.get('label')}: "
                "show links, relevance, license/approval needs, and intended use."
            )
    if plan.get("source_report_requirements"):
        lines.append("Knowledge source reporting after research:")
        for item in plan["source_report_requirements"][:6]:
            lines.append(f"- {item.get('strategy')} for {item.get('label')}: report links found, relevance, and knowledge used/added.")
    if plan.get("planned_actions"):
        lines.append("Planned actions to explain before mutation:")
        lines.extend(f"- {item}" for item in plan["planned_actions"][:8])
    if plan.get("test_plan"):
        lines.append("How the user can test or verify this:")
        lines.extend(f"- {item}" for item in plan["test_plan"][:8])
    if plan.get("report_outline"):
        lines.append("Required response/report outline:")
        lines.extend(f"- {item}" for item in plan["report_outline"][:10])
    if plan.get("learning_recommendations"):
        lines.append("Learning recommendations after this workflow:")
        lines.extend(f"- {item}" for item in plan["learning_recommendations"][:5])
    text = "\n".join(lines)
    return text[:max_chars].rstrip()


def compact_goal_gap_plan(
    plan: dict[str, Any] | None,
    *,
    max_links: int = 5,
    max_options: int = 3,
    max_learning: int = 3,
    max_actions: int = 3,
    max_tests: int = 3,
) -> dict[str, Any]:
    """Return a route-metadata friendly gap plan."""
    plan = dict(plan or {})
    formulation = dict(plan.get("problem_formulation") or {})
    return {
        "framework": plan.get("framework", "goal_gap_planning_v2"),
        "goal": plan.get("goal", ""),
        "problem_formulation": {
            "interpreted_problem": formulation.get("interpreted_problem", ""),
            "desired_outcome": formulation.get("desired_outcome", ""),
            "deliverables": list(formulation.get("deliverables") or []),
            "action_mode": formulation.get("action_mode", ""),
            "unknowns": list(formulation.get("unknowns") or [])[:max_links],
            "blocking_unknowns": list(formulation.get("blocking_unknowns") or [])[:max_links],
            "exclusions": list(formulation.get("exclusions") or [])[:max_links],
            "success_conditions": list(formulation.get("success_conditions") or [])[:max_links],
            "candidate_plan": list(formulation.get("candidate_plan") or [])[:max_links * 2],
            "adequate": bool(formulation.get("adequate")),
            "can_plan": bool(formulation.get("can_plan")),
            "requires_clarification": bool(formulation.get("requires_clarification")),
            "confidence": float(formulation.get("confidence") or 0.0),
        },
        "matched_patterns": list(plan.get("matched_patterns") or [])[:6],
        "next_action": plan.get("next_action", ""),
        "progress_mode": plan.get("progress_mode", ""),
        "missing_links": [
            {
                "label": link.get("label", ""),
                "status": link.get("status", ""),
                "requires": list(link.get("requires") or [])[:3],
            }
            for link in list(plan.get("missing_links") or [])[:max_links]
            if isinstance(link, dict)
        ],
        "resolution_options": [
            {
                "key": option.get("key", ""),
                "label": option.get("label", ""),
                "confidence": option.get("confidence", 0),
                "requires_approval": bool(option.get("requires_approval", False)),
            }
            for option in list(plan.get("resolution_options") or [])[:max_options]
            if isinstance(option, dict)
        ],
        "capability_resolution_plan": [
            {
                "capability": item.get("capability", ""),
                "label": item.get("label", ""),
                "status": item.get("status", ""),
                "chosen_strategy": item.get("chosen_strategy", ""),
                "strategies": [
                    {
                        "key": strategy.get("key", ""),
                        "confidence": strategy.get("confidence", 0),
                        "requires_internet": bool(strategy.get("requires_internet", False)),
                        "requires_approval": bool(strategy.get("requires_approval", False)),
                        "requires_license_check": bool(strategy.get("requires_license_check", False)),
                    }
                    for strategy in list(item.get("strategies") or [])[:2]
                    if isinstance(strategy, dict)
                ],
            }
            for item in list(plan.get("capability_resolution_plan") or [])[:max_links]
            if isinstance(item, dict)
        ],
        "adaptive_sequence": [
            {
                "capability": item.get("capability", ""),
                "strategy": item.get("strategy", ""),
                "action": item.get("action", ""),
            }
            for item in list(plan.get("adaptive_sequence") or [])[:max_links]
            if isinstance(item, dict)
        ],
        "mixed_operation_sequence": [
            {
                "step": item.get("step", 0),
                "capability": item.get("capability", ""),
                "strategy": item.get("strategy", ""),
                "action_type": item.get("action_type", ""),
                "planned_call": {
                    "callable": (item.get("planned_call") or {}).get("callable", ""),
                    "implementation_status": (item.get("planned_call") or {}).get("implementation_status", ""),
                    "capability": (item.get("planned_call") or {}).get("capability", ""),
                    "host": (item.get("planned_call") or {}).get("host", ""),
                    "arguments": dict((item.get("planned_call") or {}).get("arguments") or {}),
                    "dependencies": list((item.get("planned_call") or {}).get("dependencies") or [])[:8],
                    "expected_outputs": list((item.get("planned_call") or {}).get("expected_outputs") or [])[:8],
                    "readback_validation": list((item.get("planned_call") or {}).get("readback_validation") or [])[:8],
                },
                "requires_network": bool(item.get("requires_network", False)),
                "requires_approval": bool(item.get("requires_approval", False)),
                "requires_license_check": bool(item.get("requires_license_check", False)),
                "report_sources": bool(item.get("report_sources", False)),
            }
            for item in list(plan.get("mixed_operation_sequence") or [])[:max_links * 3]
            if isinstance(item, dict)
        ],
        "operation_contracts": [
            {
                "id": item.get("id", ""),
                "action_type": item.get("action_type", ""),
                "capability": item.get("capability", ""),
                "execution_host": item.get("execution_host", ""),
                "provider_id": item.get("provider_id", ""),
                "callable": item.get("callable", ""),
                "call_arguments": dict(item.get("call_arguments") or {}),
                "call_dependencies": list(item.get("call_dependencies") or [])[:8],
                "validation_steps": list(item.get("validation_steps") or [])[:8],
                "planned_call": {
                    "callable": (item.get("planned_call") or {}).get("callable", item.get("callable", "")),
                    "implementation_status": (item.get("planned_call") or {}).get("implementation_status", ""),
                    "arguments": dict((item.get("planned_call") or {}).get("arguments") or item.get("call_arguments") or {}),
                    "dependencies": list((item.get("planned_call") or {}).get("dependencies") or item.get("call_dependencies") or [])[:8],
                    "readback_validation": list((item.get("planned_call") or {}).get("readback_validation") or item.get("validation_steps") or [])[:8],
                },
                "approval_policy": item.get("approval_policy", ""),
                "network_requirement": item.get("network_requirement", ""),
            }
            for item in list(plan.get("operation_contracts") or [])[:max_links * 2]
            if isinstance(item, dict)
        ],
        "mixed_operation_graph": {
            "framework": (plan.get("mixed_operation_graph") or {}).get("framework", ""),
            "base_graph": (plan.get("mixed_operation_graph") or {}).get("base_graph", ""),
            "node_count": len((plan.get("mixed_operation_graph") or {}).get("nodes") or []),
            "edge_count": len((plan.get("mixed_operation_graph") or {}).get("edges") or []),
            "supports": list((plan.get("mixed_operation_graph") or {}).get("supports") or [])[:8],
        },
        "canonical_action_graph": {
            "framework": "reasoning_runtime.action.action_graph_service.ActionGraph",
            "intent": (plan.get("canonical_action_graph") or {}).get("intent", ""),
            "planner": (plan.get("canonical_action_graph") or {}).get("planner", ""),
            "action_count": len((plan.get("canonical_action_graph") or {}).get("actions") or []),
            "validation": (plan.get("canonical_action_graph") or {}).get("validation", {}),
        },
        "pipeline_materialization_plan": {
            "framework": (plan.get("pipeline_materialization_plan") or {}).get("framework", ""),
            "convertible": bool((plan.get("pipeline_materialization_plan") or {}).get("convertible", False)),
            "status": (plan.get("pipeline_materialization_plan") or {}).get("status", ""),
            "default_promotion_scope": (plan.get("pipeline_materialization_plan") or {}).get("default_promotion_scope", ""),
            "generated_function_root": (plan.get("pipeline_materialization_plan") or {}).get("generated_function_root", ""),
            "third_party_wrapper_root": (plan.get("pipeline_materialization_plan") or {}).get("third_party_wrapper_root", ""),
            "generated_callable_candidates": [
                {
                    "action_id": item.get("action_id", ""),
                    "capability": item.get("capability", ""),
                    "materialization_kind": item.get("materialization_kind", ""),
                    "status": item.get("status", ""),
                    "implementation_path": (item.get("implementation") or {}).get("path", ""),
                    "manifest_path": (item.get("manifest") or {}).get("path", ""),
                    "promotion_scope_default": item.get("promotion_scope_default", ""),
                    "trust_state": item.get("trust_state", ""),
                }
                for item in list((plan.get("pipeline_materialization_plan") or {}).get("generated_callable_candidates") or [])[:max_links]
                if isinstance(item, dict)
            ],
            "pipeline_node_candidates": [
                {
                    "action_id": item.get("action_id", ""),
                    "node_kind": item.get("node_kind", ""),
                    "pipeline_node_type": item.get("pipeline_node_type", ""),
                    "registered_callable": bool(item.get("registered_callable", False)),
                    "materializable": bool(item.get("materializable", False)),
                }
                for item in list((plan.get("pipeline_materialization_plan") or {}).get("pipeline_node_candidates") or [])[:max_links]
                if isinstance(item, dict)
            ],
        },
        "approval_gates": [
            {
                "capability": item.get("capability", ""),
                "strategy": item.get("strategy", ""),
                "requires_link": bool(item.get("requires_link", False)),
                "requires_fit_explanation": bool(item.get("requires_fit_explanation", False)),
                "requires_license_check": bool(item.get("requires_license_check", False)),
                "requires_user_approval": bool(item.get("requires_user_approval", False)),
            }
            for item in list(plan.get("approval_gates") or [])[:max_links]
            if isinstance(item, dict)
        ],
        "source_report_requirements": [
            {
                "capability": item.get("capability", ""),
                "strategy": item.get("strategy", ""),
                "report_links": bool(item.get("report_links", False)),
                "report_relevance": bool(item.get("report_relevance", False)),
                "report_knowledge_added": bool(item.get("report_knowledge_added", False)),
            }
            for item in list(plan.get("source_report_requirements") or [])[:max_links]
            if isinstance(item, dict)
        ],
        "planned_actions": list(plan.get("planned_actions") or [])[:max_actions],
        "test_plan": list(plan.get("test_plan") or [])[:max_tests],
        "learning_recommendations": list(plan.get("learning_recommendations") or [])[:max_learning],
    }


def render_goal_gap_plan(plan: dict[str, Any] | None, *, max_links: int = 5) -> str:
    if not plan:
        return ""
    formulation = dict(plan.get("problem_formulation") or {})
    lines = [
        "Goal gap plan:",
        f"Goal: {plan.get('goal', '')}",
        f"Next action: {plan.get('next_action', '')}",
    ]
    if formulation:
        lines.extend([
            "Problem formulation:",
            f"- {formulation.get('interpreted_problem', '')}",
            f"- deliverables={', '.join(formulation.get('deliverables') or [])}",
            f"- adequate={str(bool(formulation.get('adequate'))).lower()} confidence={float(formulation.get('confidence') or 0):.2f}",
        ])
    links = list(plan.get("missing_links") or [])
    if links:
        lines.append("Missing or unverified links:")
        for link in links[:max_links]:
            lines.append(f"- {link.get('label', '')}: {link.get('status', '')}")
    options = list(plan.get("resolution_options") or [])
    if options:
        lines.append("Top resolution options:")
        for option in options[:3]:
            lines.append(f"- {option.get('label', '')} ({option.get('confidence', 0):.2f})")
    sequence = list(plan.get("adaptive_sequence") or [])
    if sequence:
        lines.append("Adaptive sequence:")
        for item in sequence[:4]:
            lines.append(f"- {item.get('action', '')}: {item.get('capability', '')} via {item.get('strategy', '')}")
    gates = list(plan.get("approval_gates") or [])
    if gates:
        lines.append("Source review gates:")
        for gate in gates[:3]:
            lines.append(f"- {gate.get('strategy', '')}: show links/relevance before use")
    source_reports = list(plan.get("source_report_requirements") or [])
    if source_reports:
        lines.append("Knowledge source report:")
        for item in source_reports[:3]:
            lines.append(f"- {item.get('strategy', '')}: report links and relevance after research")
    mixed = list(plan.get("mixed_operation_sequence") or [])
    if mixed:
        lines.append("Mixed operations:")
        for item in mixed[:5]:
            planned_call = dict(item.get("planned_call") or {})
            call_arguments = dict(planned_call.get("arguments") or {})
            arg_keys = ", ".join(list(call_arguments.keys())[:6])
            callable_name = planned_call.get("callable", "")
            call_text = f" call={callable_name}" if callable_name else ""
            args_text = f" args=[{arg_keys}]" if arg_keys else ""
            lines.append(f"- {item.get('action_type', '')}: {item.get('capability', '')}{call_text}{args_text}")
    graph = dict(plan.get("mixed_operation_graph") or {})
    if graph:
        lines.append(
            f"Operation graph: {graph.get('base_graph', 'ActionGraph')} "
            f"nodes={len(graph.get('nodes') or [])} edges={len(graph.get('edges') or [])}"
        )
    materializer = dict(plan.get("pipeline_materialization_plan") or {})
    if materializer:
        lines.append("Pipeline materialization:")
        lines.append(
            f"- convertible={str(bool(materializer.get('convertible'))).lower()} "
            f"generated={len(materializer.get('generated_callable_candidates') or [])} "
            f"default_scope={materializer.get('default_promotion_scope', '')}"
        )
        for item in list(materializer.get("generated_callable_candidates") or [])[:max_links]:
            implementation = item.get("implementation") or {}
            lines.append(f"- {item.get('capability', '')}: {implementation.get('path', '')}")
    actions = list(plan.get("planned_actions") or [])
    if actions:
        lines.append("Planned actions:")
        lines.extend(f"- {item}" for item in actions[:4])
    tests = list(plan.get("test_plan") or [])
    if tests:
        lines.append("How to test:")
        lines.extend(f"- {item}" for item in tests[:4])
    outline = list(plan.get("report_outline") or [])
    if outline:
        lines.append("Report outline:")
        lines.extend(f"- {item}" for item in outline[:5])
    learning = list(plan.get("learning_recommendations") or [])
    if learning:
        lines.append("Learning loop:")
        lines.extend(f"- {item}" for item in learning[:3])
    return "\n".join(lines)

