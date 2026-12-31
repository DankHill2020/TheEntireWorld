"""Short-lived operation memory for active routed requests.

This is not long-term user memory. It is a small working context for the active
operation so follow-up replies like "use Maya" or "preview it first" can modify
the current request without restarting from scratch.
"""

from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field
import time
from typing import Any


@dataclass
class OperationMemory:
    operation_id: str = ""
    selected_host: str = ""
    selected_workflow: str = ""
    selected_graph: str = ""
    # Compatibility fields. The canonical source is conversation_workspace.
    selected_file: str = ""
    selected_callable: str = ""
    selected_objects: list[str] = field(default_factory=list)
    selected_assets: list[str] = field(default_factory=list)
    output_directory: str = ""
    selected_project: str = ""
    session_scope: dict[str, Any] = field(default_factory=dict)
    slot_origins: dict[str, str] = field(default_factory=dict)
    resolved_slots: dict[str, Any] = field(default_factory=dict)
    recent_results: list[dict[str, Any]] = field(default_factory=list)
    conversation_workspace: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    status: str = "active"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        try:
            from tech_connector.services.conversation_workspace_service import compatibility_snapshot

            compat = compatibility_snapshot(self.conversation_workspace)
            for key, value in compat.items():
                if key == "recent_results" and self.recent_results:
                    # Workspace frames are reference history, not execution receipts.
                    continue
                if value not in ("", [], None):
                    data[key] = value
        except Exception:
            pass
        return data


def operation_memory_from_dict(data: dict[str, Any] | None) -> OperationMemory:
    data = copy.deepcopy(dict(data or {}))
    if data.get("status") == "cleared":
        return OperationMemory(status="cleared")
    allowed = set(OperationMemory.__dataclass_fields__.keys())
    memory = OperationMemory(**{key: value for key, value in data.items() if key in allowed})
    if not memory.conversation_workspace:
        try:
            from tech_connector.services.conversation_workspace_service import merge_workspace_update, file_entity_payload

            entities = []
            if memory.selected_file:
                entities.append(file_entity_payload(memory.selected_file, source="operation_memory", confidence=0.9))
            update = {
                "entities": entities,
                "selected_assets": list(memory.selected_assets or []),
                "selected_actors": list(memory.selected_objects or []),
                "result_summary": "Legacy operation memory import" if entities or memory.selected_assets or memory.selected_objects else "",
            }
            if entities or memory.selected_assets or memory.selected_objects:
                memory.conversation_workspace = merge_workspace_update({}, update)
        except Exception:
            pass
    return memory


def _session_scope(decision):
    snapshot = decision.get("host_session_snapshot") or {}
    scope = {k:snapshot[k] for k in ("pid","session_id","project_dir","scene") if snapshot.get(k) is not None}
    if decision.get("project_root"):
        scope["project_root"] = str(decision["project_root"])
    if decision.get("dcc_session_ports"):
        scope["ports"] = dict(decision["dcc_session_ports"])
    return scope


def _context_changed(current, decision):
    host = decision.get("host") or decision.get("execution_environment")
    scope = _session_scope(decision)
    return bool(current.status == "cleared" or
                (host and current.selected_host and str(host).lower() != current.selected_host) or
                any(scope[k] != current.session_scope[k] for k in scope.keys() & current.session_scope.keys()))


def update_operation_memory(
    memory: dict[str, Any] | OperationMemory | None,
    *,
    route_decision: dict[str, Any] | None = None,
    execution_request: dict[str, Any] | None = None,
    binding: dict[str, Any] | None = None,
    result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    current = memory if isinstance(memory, OperationMemory) else operation_memory_from_dict(memory)
    route_decision = route_decision or {}
    execution_request = execution_request or {}
    binding = binding or {}

    from tech_connector.services.conversation_workspace_service import unconfirmed_execution
    blocked = unconfirmed_execution(result or {})
    host = route_decision.get("host") or route_decision.get("execution_environment") or execution_request.get("execution_environment")
    if _context_changed(current, {**route_decision, "host":host}):
        current = OperationMemory()
    if blocked:
        # A failed operation may have written partial state. Never let proposed
        # files, host objects, or arguments from that attempt become references.
        report = result.get("execution_report") or (result.get("supervised_result") or {}).get("execution_report") or result
        current.recent_results.append({"status":blocked,"timestamp":time.time(),
                                       "execution_id":report.get("execution_id",""),
                                       "outcome":copy.deepcopy(report.get("outcome") or {})})
        current.recent_results = current.recent_results[-8:]
        if blocked == "reconciliation_required":
            current.status = blocked
            current.resolved_slots.clear()
            current.slot_origins.clear()
        current.updated_at = time.time()
        return current.to_dict()
    current.session_scope.update(_session_scope(route_decision))
    if host:
        current.selected_host = str(host).lower()
        current.resolved_slots["execution_environment"] = current.selected_host
    callable_name = route_decision.get("callable_name") or execution_request.get("callable_name")
    if callable_name:
        current.selected_callable = str(callable_name)
    file_path = route_decision.get("file") or execution_request.get("file")
    if file_path:
        current.selected_file = str(file_path)
        try:
            from tech_connector.services.conversation_workspace_service import file_entity_payload, merge_workspace_update

            current.conversation_workspace = merge_workspace_update(
                current.conversation_workspace,
                {
                    "entities": [file_entity_payload(current.selected_file, source="route_decision", confidence=0.92)],
                    "result_summary": "Resolved route file",
                },
            )
        except Exception as exc:
            current.resolved_slots.setdefault("workspace_merge_error", str(exc))
    target = route_decision.get("target_identifier") or execution_request.get("target_identifier")
    if target and current.operation_id != str(target):
        current.operation_id = str(target)
        current.resolved_slots = {k:v for k,v in current.resolved_slots.items()
                                  if k in {"execution_environment", "target_file", "file"}}
        current.slot_origins.clear()

    if binding.get("accepted") is True and binding.get("slot"):
        current.resolved_slots[str(binding["slot"])] = binding.get("value")
        current.slot_origins[str(binding["slot"])] = "user"
    for key, value in dict(route_decision.get("keyword_args") or execution_request.get("keyword_args") or {}).items():
        if current.slot_origins.get(str(key)) != "user":
            current.resolved_slots[str(key)] = value
            current.slot_origins[str(key)] = "proposal"

    if result and (result.get("outcome") or (result.get("execution_report") or {}).get("outcome")):
        outcome = result.get("outcome") or result["execution_report"]["outcome"]
        current.status = outcome.get("state", "active")
        if current.status == "reconciliation_required":
            current.resolved_slots.clear()
            current.slot_origins.clear()
    if result:
        try:
            from tech_connector.services.conversation_workspace_service import (
                compatibility_snapshot,
                merge_workspace_update,
                workspace_update_from_legacy_metadata,
            )

            update = result.get("workspace_update") or workspace_update_from_legacy_metadata(result)
            if update:
                current.conversation_workspace = merge_workspace_update(
                    current.conversation_workspace,
                    update,
                    request_id=str(result.get("request_id") or route_decision.get("request_id") or ""),
                )
            compat = compatibility_snapshot(current.conversation_workspace)
        except Exception as exc:
            current.resolved_slots.setdefault("workspace_merge_error", str(exc))
            compat = {}
        entities = result.get("conversation_entities") or {}
        selected_file = (
            compat.get("selected_file")
            or result.get("selected_file")
            or result.get("resolved_target_file")
            or (entities.get("selected_file") if isinstance(entities, dict) else "")
        )
        selected_callable = result.get("selected_callable") or (entities.get("selected_callable") if isinstance(entities, dict) else "")
        if selected_file:
            current.selected_file = str(selected_file)
            current.resolved_slots["target_file"] = current.selected_file
            current.resolved_slots["file"] = current.selected_file
        if "file" in current.conversation_workspace.get("cleared_selections", []):
            current.selected_file = ""
            current.resolved_slots.pop("target_file", None)
            current.resolved_slots.pop("file", None)
        current.selected_assets = list(compat.get("selected_assets", current.selected_assets))
        current.selected_objects = list(compat.get("selected_objects", current.selected_objects))
        if selected_callable:
            current.selected_callable = str(selected_callable)
        current.recent_results.append(
            {
                "status": result.get("status") or result.get("result_type") or "",
                "operation_mode": result.get("operation_mode") or execution_request.get("operation_mode") or "",
                "target": selected_file or target or callable_name or "",
                "selected_file": str(selected_file or ""),
                "selected_callable": str(selected_callable or ""),
                "timestamp": time.time(),
                "outcome":copy.deepcopy((result.get("execution_report") or {}).get("outcome") or result.get("outcome") or {}),
                "execution_id":(result.get("execution_report") or {}).get("execution_id") or result.get("execution_id", ""),
            }
        )
        current.recent_results = current.recent_results[-8:]
    current.updated_at = time.time()
    return current.to_dict()


def apply_operation_memory_to_decision(decision: dict[str, Any], memory: dict[str, Any] | None) -> dict[str, Any]:
    updated = dict(decision or {})
    mem = operation_memory_from_dict(memory)
    if _context_changed(mem, updated) or mem.status == "reconciliation_required":
        return updated
    explicit_file = any(updated.get(k) for k in ("resolved_target_file","target_file","file"))
    try:
        from tech_connector.services.conversation_workspace_service import resolve_reference

        prompt_text_for_resolution = str(updated.get("original_prompt") or updated.get("prompt") or updated.get("request_text") or "")
        # A default "file" kind from the generic resolver is not evidence
        # that an unrelated new request refers to a remembered file.
        file_reference = re.search(
            r"\b(?:that|this|previous|selected|found|other|top|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|final|bottom|middle|\d+(?:st|nd|rd|th))\s+file\b",
            prompt_text_for_resolution, re.I,
        )
        if file_reference and not explicit_file:
            resolution = resolve_reference(mem.conversation_workspace, prompt_text_for_resolution)
            if resolution.status == "resolved" and resolution.kind == "file":
                from tech_connector.services.conversation_workspace_service import workspace_from_dict

                workspace = workspace_from_dict(mem.conversation_workspace)
                entity = workspace.entities.get(resolution.entity_id)
                if entity and entity.ref and len(resolution.entity_ids)==1:
                    mem.selected_file = entity.ref
                    updated["resolved_target_file"] = entity.ref
                    updated["target_file"] = entity.ref
                    updated["file"] = entity.ref
                    updated["scope"] = "file"
                    updated["reference_scope_locked"] = True
                    updated["reference_resolution"] = {
                        **resolution.to_dict(),
                        "resolved_value": entity.ref,
                    }
    except Exception:
        pass
    missing = list(updated.get("missing_info") or [])
    if "execution_environment" in missing and mem.selected_host:
        updated["host"] = mem.selected_host
        updated["execution_environment"] = mem.selected_host
        missing = [item for item in missing if item != "execution_environment"]
    prompt_text = str(updated.get("original_prompt") or updated.get("prompt") or updated.get("request_text") or "")
    if not explicit_file and not updated.get("resolved_target_file") and mem.selected_file and re.search(
        r"\b(?:in|inside|within|from)\s+(?:that|this|the previous|the selected|the found)\s+file\b|"
        r"\b(?:that|this|the previous|the selected|the found)\s+file\b",
        prompt_text, re.IGNORECASE,
    ):
        updated["resolved_target_file"] = mem.selected_file
        updated["target_file"] = mem.selected_file
        updated["file"] = mem.selected_file
        updated["scope"] = "file"
        updated["reference_scope_locked"] = True
        updated["reference_resolution"] = {
            "reference": "that file", "resolved_value": mem.selected_file,
            "kind": "file", "source": "prior_answer", "confidence": 0.98,
        }
    keyword_args = dict(updated.get("keyword_args") or {})
    for slot in list(missing):
        if (slot in mem.resolved_slots and slot not in keyword_args
                and mem.slot_origins.get(slot) == "user"
                and updated.get("target_identifier") == mem.operation_id
                and _session_scope(updated) == mem.session_scope
                and slot not in {"approved", "confirmation_accepted", "session_port", "project_root"}):
            keyword_args[slot] = copy.deepcopy(mem.resolved_slots[slot])
            missing.remove(slot)
    if keyword_args:
        updated["keyword_args"] = keyword_args
    updated["missing_info"] = missing
    return updated


def clear_operation_memory(memory: dict[str, Any] | None, *, reason: str = "") -> dict[str, Any]:
    current = OperationMemory(status="cleared")
    current.updated_at = time.time()
    if reason:
        current.recent_results.append({"status": "cleared", "reason": reason, "timestamp": current.updated_at})
    return current.to_dict()
