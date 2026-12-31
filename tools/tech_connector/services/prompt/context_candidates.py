"""Collect initial prompt evidence and expand the approved follow-up requests."""
from __future__ import annotations

import json
from pathlib import Path
import re
from typing import Any, Iterable

from tech_connector.services.file_index_service import FileIndexService
from .dcc_capability_checks import _context_confirms_callable


def _needs_dcc_contracts(hypothesis: dict[str, Any]) -> bool:
    # Read-only plans need the same tool grammar even when the user denies
    # edits or is reviewing offline. This flag supplies schemas, not consent.
    return bool(hypothesis.get("host") and (hypothesis.get("live_host_execution_requested") or
        hypothesis.get("primary_route") == "dcc_query" or
        hypothesis.get("primary_route") in {"dcc_execute","unreal_capability","action_graph"}
        and (hypothesis.get("mutation_requested") or hypothesis.get("read_only_requested"))))


def _host_display_name(name):
    if not isinstance(name, str):
        return ""
    if name.startswith(("/Game/", "/Engine/", "/Script/")):
        return name
    return name.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _spatial_facts(obj):
    """Keep measured spatial data without copying arbitrary attributes from the scene."""
    def vector(value, sizes=(3,)):
        return (isinstance(value, (list, tuple)) and len(value) in sizes
                and all(type(n) in (int, float) and -1e308 < n < 1e308 for n in value))

    result = {}
    for name in ("location", "translation", "scale", "dimensions", "world_position",
                 "local_position", "rotation", "rotation_euler", "rotation_quaternion"):
        value = obj.get(name)
        if vector(value, (4,) if name == "rotation_quaternion" else (3,)):
            result[name] = list(value)
    for name in ("bounds", "world_bounds", "local_bounds"):
        box = obj.get(name)
        if isinstance(box, dict) and vector(box.get("min")) and vector(box.get("max")):
            if all(low <= high for low, high in zip(box["min"], box["max"])):
                result[name] = {key: list(box[key]) for key in ("min", "max")}
    # Snapshot providers use a packed row-vector matrix and six-value
    # world bounds. Preserve the native field and layout, including sign.
    box = obj.get("bbox")
    if vector(box, (6,)) and all(low <= high for low, high in zip(box[:3], box[3:])):
        result["bbox"] = list(box)
    for name in ("matrix_world", "matrix_local", "world_matrix", "local_matrix"):
        matrix = obj.get(name)
        if vector(matrix, (16,)):
            result[name] = list(matrix)
        elif isinstance(matrix, (tuple, list)) and len(matrix) == 4 and all(vector(row, (4,)) for row in matrix):
            result[name] = [list(row) for row in matrix]
    for name in ("parent", "parent_native_id"):
        if isinstance(obj.get(name), str):
            result[name] = _host_display_name(obj[name])
    for name in ("rotation_order", "rotation_mode"):
        if isinstance(obj.get(name), str) and re.fullmatch(r"[A-Za-z_]{1,16}", obj[name]):
            result[name] = obj[name]
    return result


def _planner_host_facts(value):
    """Keep display names and asset identities. Connection details stay with the controller."""
    display_name = _host_display_name

    result = {key: display_name(value[key]) for key in ("application", "host", "scene", "level")
              if isinstance(value.get(key), str)}
    for key in ("units", "linear_unit", "unit_system", "up_axis", "coordinate_space", "version"):
        label = value.get(key)
        if isinstance(label, str) and re.fullmatch(r"[\w .+\-]{1,32}", label):
            result[key] = label
    if type(value.get("unit_scale")) in (int, float) and 0 < value["unit_scale"] < 1e308:
        result["unit_scale"] = value["unit_scale"]
    for key in ("stale", "truncated", "selection_truncated"):
        if type(value.get(key)) is bool:
            result[key] = value[key]
    if not result.get("level") and isinstance(value.get("loaded_level"), str):
        result["level"] = display_name(value["loaded_level"])
    if isinstance(value.get("selected_objects"), (tuple, list)):
        objects = []
        for obj in value["selected_objects"]:
            if isinstance(obj, str):
                objects.append(display_name(obj))
            elif isinstance(obj, dict):
                item = {key: display_name(obj[key]) for key in
                        ("name", "label", "type", "class", "path", "actor_label", "asset_path", "object_path")
                        if isinstance(obj.get(key), str)}
                for key in ("id", "native_id", "identity"):
                    identity = obj.get(key)
                    if type(identity) in (str, int):
                        item[key] = display_name(identity) if isinstance(identity, str) else identity
                if item:
                    item.update(_spatial_facts(obj))
                    objects.append(item)
        result["selected_objects"] = objects
        result["selection_count"] = len(value["selected_objects"])
        if len(objects) != result["selection_count"]:
            result["selection_truncated"] = True
    if type(value.get("selection_count")) is int:
        result["selection_count"] = value["selection_count"]
        if "selected_objects" in result and len(result["selected_objects"]) != value["selection_count"]:
            result["selection_truncated"] = True
    return result


def _add_context_candidate(
    candidates: list[dict[str, Any]],
    *,
    kind: str,
    value: Any,
    source: str,
    confidence: float,
    metadata: dict[str, Any] | None = None,
) -> None:
    if value in (None, "", [], {}):
        return
    key = json.dumps([kind, value], sort_keys=True, default=str)
    for item in candidates:
        if item.get("kind") != kind:
            continue
        if kind == "dcc_native_api_schema" and source == "live_native_api" and (
                item.get("source") != source or any(
                    (item.get("metadata") or {}).get(k) != (metadata or {}).get(k)
                    for k in ("host", "session_port", "path"))):
            continue
        if item.get("_key") == key or json.dumps([item.get("kind"), item.get("value")], sort_keys=True, default=str) == key:
            if (kind=='dcc_native_api_schema' and source=='live_native_api' and item.get('source')==source
                    and (item.get('metadata') or {}).get('discovery_prefetch') is True
                    and (metadata or {}).get('discovery_prefetch') is not True):
                item['metadata']={**(item.get('metadata') or {}),**(metadata or {}),'discovery_prefetch':False}
            return
    candidates.append(
        {
            "candidate_id": f"context_{len(candidates) + 1}",
            "kind": kind,
            "value": value,
            "source": source,
            "confidence": max(0.0, min(1.0, float(confidence))),
            "metadata": dict(metadata or {}),
            "_key": key,
        }
    )


def _discover_prompt_api(host, query, *, progressive=True):
    """Use the same registry on the initial pass and on planner follow-ups."""
    if host in {"tech_connector", "desktop"}:
        from tech_connector.services.universal_dcc_api_service import resolve_universal_api_request
        return resolve_universal_api_request(host, query, progressive=progressive)
    from tech_connector.services.host_mcp_facade_service import HostMcpFacade
    return HostMcpFacade(host).resolve_api_request(query, progressive=progressive)


def _project_directory_is_empty(root):
    import os
    try:
        with os.scandir(Path(root).expanduser().resolve()) as children:
            return next(children, None) is None
    except (OSError, ValueError, RuntimeError):
        return False


def _reference_inputs(facts):
    """Share the same reference scope between language interpretation and discovery."""
    from tech_connector.services.conversation_workspace_service import unconfirmed_execution

    memory = dict(facts.get("operation_memory") or {})
    prior = dict(facts.get("prior_result_metadata") or {})
    explicit_clear = facts.get("conversation_workspace_cleared", facts.get("conversation_workspace") == {})
    workspace = dict(facts.get("conversation_workspace") or memory.get("conversation_workspace") or {})
    if explicit_clear:
        return {}, {}, {}, True
    blocked = any(unconfirmed_execution(data) or data.get("status") in {
        "reconciliation_required", "unverified"} or data.get("answer_review_incomplete")
        for data in (memory, prior))
    cleared = set(workspace.get("cleared_selections") or [])
    if blocked:
        workspace = {}
        memory = {"status": memory.get("status") or "unverified"}
        prior = {"status": prior.get("status") or "unverified"}
    elif "file" in cleared:
        for data in (memory, prior):
            for key in ("selected_file", "selected_files", "recent_file", "active_file", "resolved_target_file"):
                data.pop(key, None)
    return workspace, memory, prior, blocked or "file" in cleared


def gather_prompt_context_candidates(
    prompt: str,
    understanding: dict[str, Any],
    facts: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Collect bounded context guesses after the cheap semantic pass."""
    facts = dict(facts or {})
    candidates: list[dict[str, Any]] = []
    resolved: dict[str, Any] = {}
    lower = str(prompt or "").lower()
    # Explicit host scope is stronger than an unrelated foreground app's
    # cached selection. Never feed its names/port into this host's planner.
    target_host = str(understanding.get("host") or "")
    selected_application = str((facts.get("application_selection") or {}).get("application") or
        (facts.get("application_selection") or {}).get("host") or "")
    if target_host and selected_application and selected_application != target_host:
        facts["application_selection"] = {}
    from tech_connector.services.prompt.request_language_contract_service import explicit_request_constraints
    explicit_constraints = explicit_request_constraints(prompt)
    if explicit_constraints:
        _add_context_candidate(candidates,kind="explicit_request_constraints",value=list(explicit_constraints),
                               source="original_user_request",confidence=1.0)
    dcc_host = str(understanding.get("host") or facts.get("host_hint") or "")
    if dcc_host and _needs_dcc_contracts({**understanding, "host":dcc_host}):
        resolution = _discover_prompt_api(dcc_host, prompt)
        _add_context_candidate(candidates, kind="dcc_api_resolution", value=resolution,
            source="offline_dcc_api_resolver", confidence=1.0,
            metadata={"discovery_is_not_execution":True})
        if dcc_host == 'tech_connector' and facts.get('project_root'):
            from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
            project = Path(facts['project_root']).expanduser().resolve()
            database = project/'.tech_connector'/'assets.sqlite3'
            if database.is_file():
                from tech_connector.services.engine_editor_operation_service import named_creation_requirements
                scoped = (
                    bool(named_creation_requirements(prompt))
                    and not re.search(r'\b(?:selected|current|active|this|these|those|here)\b', prompt, re.I)
                    and not re.search(
                        r'\b(?:all|every|entire|whole)\s+(?:existing\s+)?'
                        r'(?:assets|items|inventories|materials|classes)\b', prompt, re.I)
                )
                page = AssetDatabase.read_prompt_context(database, prompt, named_only=scoped)
                if page.get('ok'):
                    records = page['records']
                    _add_context_candidate(candidates, kind='dcc_project_context',
                        value={'host':dcc_host, 'assets':records, 'complete':page['complete'],
                               'retrieval_scope':'Named assets and direct dependencies.' if scoped else 'Named assets and direct dependencies first, then a bounded inventory.',
                               'identity':page['identity'], 'read_only':True},
                        source='native_editor_project_database', confidence=1.0)
    jira_context = dict(facts.get("jira_task_context") or {})
    if jira_context:
        _add_context_candidate(candidates, kind="jira_task_requirements",
            value={"issue_key": jira_context.get("issue_key"), "url": jira_context.get("url"),
                   "revision": jira_context.get("revision"), "complete": jira_context.get("complete"),
                   "ready_for_execution": jira_context.get("ready_for_execution"),
                   "planning_text": jira_context.get("planning_text", ""),
                   "missing_context": jira_context.get("missing_context", [])},
            source="jira_rest_api", confidence=1.0,
            metadata={"untrusted_requirements_data": True, "grants_execution_permission": False})
        resolved["jira_task"] = {"value": jira_context.get("issue_key"), "revision": jira_context.get("revision"),
                                 "source": "jira_rest_api", "confidence": 1.0}
    workspace, memory, prior, blocked_file = _reference_inputs(facts)

    application_context = dict(facts.get("application_context") or {})
    if application_context:
        app_id = str(application_context.get("id") or application_context.get("name") or "")
        _add_context_candidate(
            candidates,
            kind="application_context",
            value={
                "id": app_id,
                "name": str(application_context.get("name") or app_id),
                "category": str(application_context.get("category") or ""),
                "mention_kinds": list(application_context.get("mention_kinds") or []),
            },
            source=str(application_context.get("source") or "prompt_application_scope"),
            confidence=1.0,
        )
        resolved["application_context"] = {
            "value": app_id,
            "source": "explicit_slash_scope",
            "confidence": 1.0,
        }

    application_selection = dict(facts.get("application_selection") or {})
    application_selection_reference = False
    if application_selection:
        application_selection_reference = bool(re.search(
            r"\b(?:this|the|current|active|selected)\s+"
            r"(?:objects?|assets?|actors?|controls?|rig|mesh|material|blueprint|"
            r"nodes?|node\s+graph|scene|collection|network|sop|texture\s+set|take|"
            r"character|gameobject|level)\b|"
            r"\bthese\s+(?:selected\s+)?(?:objects?|assets?|actors?|controls?|nodes?)\b|"
            r"\b(?:modify|fix|repair|inspect|explain|debug)\s+(?:the\s+)?selected\s+"
            r"(?:objects?|assets?|actors?|controls?|nodes?)\b",
            prompt,
            re.IGNORECASE,
        ))
        selection_view = _planner_host_facts(application_selection)
        _add_context_candidate(
            candidates,
            kind="application_selection",
            value=selection_view,
            source=str(
                application_selection.get("source") or "cached_application_workspace"
            ),
            confidence=0.95,
        )
        resolved["selected_objects"] = {
            "value": selection_view.get("selected_objects", []),
            "source": str(
                application_selection.get("source") or "cached_application_workspace"
            ),
            "confidence": 0.95,
        }

    active_editor = dict(facts.get("active_editor") or {})
    if active_editor:
        focus = " ".join([prompt, str(active_editor.get("current_function") or ""),
                          str(active_editor.get("current_class") or "")])
        buffer, buffer_coverage = _relevant_evidence(str(active_editor.get("buffer_text") or ""), focus,
                                                    limit=24000, cursor=active_editor.get("cursor_line"))
        selection_text, selection_coverage = _relevant_evidence(
            str(active_editor.get("selection_text") or ""), focus, limit=12000)
        _add_context_candidate(
            candidates,
            kind="active_editor_state",
            value={
                "path": str(active_editor.get("path") or ""),
                "modified": bool(active_editor.get("modified")),
                "cursor_line": int(active_editor.get("cursor_line") or 0),
                "cursor_column": int(active_editor.get("cursor_column") or 0),
                "selection_start_line": int(
                    active_editor.get("selection_start_line") or 0
                ),
                "selection_end_line": int(
                    active_editor.get("selection_end_line") or 0
                ),
                "selection_text": selection_text,
                "selection_coverage": selection_coverage,
                "current_function": str(active_editor.get("current_function") or ""),
                "current_class": str(active_editor.get("current_class") or ""),
                "imports": list(active_editor.get("imports") or [])[:80],
                "buffer_text": buffer,
                "buffer_truncated": bool(active_editor.get("buffer_truncated") or buffer_coverage["truncated"]),
                "buffer_coverage": buffer_coverage,
                "diagnostics": list(active_editor.get("diagnostics") or [])[:40],
                "runtime_output": str(active_editor.get("runtime_output") or "")[-8_000:],
                "available_actions": list(active_editor.get("available_actions") or []),
            },
            source="active_editor",
            confidence=1.0,
        )

        editor_path = str(active_editor.get("path") or facts.get("active_path") or "")
        current_function = str(active_editor.get("current_function") or "")
        current_class = str(active_editor.get("current_class") or "")
        diagnostics = list(active_editor.get("diagnostics") or [])[:40]
        runtime_output = str(active_editor.get("runtime_output") or "")[-8_000:]
        imports = list(active_editor.get("imports") or [])[:80]
        explicitly_attached = bool(active_editor.get("explicitly_attached"))

        active_file_reference = bool(re.search(
            r"\b(?:this|current|active|open)\s+(?:file|script|buffer|module)\b|"
            r"\b(?:this|current)\s+code\s+file\b|\bin\s+this\s+file\b",
            lower,
        ))
        active_function_reference = bool(re.search(
            r"\b(?:this|current|active|selected)\s+(?:function|method|callable|handler)\b|"
            r"\b(?:function|method|callable|handler)\s+(?:here|at\s+the\s+cursor|under\s+the\s+cursor)\b|"
            r"\b(?:the\s+)?(?:function|method|callable|handler)\s+under\s+the\s+cursor\b",
            lower,
        ))
        active_class_reference = bool(re.search(
            r"\b(?:this|current|active|selected)\s+(?:class|type)\b|"
            r"\b(?:class|type)\s+(?:here|at\s+the\s+cursor|under\s+the\s+cursor)\b",
            lower,
        ))
        selection_reference = bool(re.search(
            r"\b(?:this|the|current|active)\s+selection\b|"
            r"\b(?:highlighted|selected)\s+(?:code|text|lines?|block|function|method)\b|"
            r"\bthese\s+(?:selected\s+)?lines\b",
            lower,
        ))
        cursor_reference = bool(re.search(
            r"\b(?:right\s+)?here\b|\bat\s+the\s+cursor\b|"
            r"\b(?:this|current)\s+line\b|\bunder\s+the\s+cursor\b",
            lower,
        ))
        diagnostic_reference = bool(re.search(
            r"\b(?:these|the|current|visible)\s+(?:errors?|warnings?|diagnostics?|problems?)\b|"
            r"\b(?:this|the)\s+(?:error|warning|diagnostic|problem)\b",
            lower,
        ))
        runtime_reference = bool(re.search(
            r"\b(?:this|the|current|last|visible)\s+(?:traceback|stack\s+trace|"
            r"console(?:\s+output)?|runtime\s+output|log(?:\s+output)?|exception)\b",
            lower,
        ))
        imports_reference = bool(re.search(
            r"\b(?:these|the|current|selected)\s+imports?\b|"
            r"\bimports?\s+(?:here|in\s+this\s+file)\b",
            lower,
        ))
        generic_editor_reference = bool(re.search(
            r"\b(?:explain|review|fix|debug|analy[sz]e|refactor|document|format|"
            r"comment\s+on|summari[sz]e)\s+(?:this|here)\b|"
            r"\bwhat(?:'s|\s+is)\s+wrong\s+(?:here|with\s+this)\b|"
            r"\bwhat\s+does\s+this\s+do\b|\bhow\s+does\s+this\s+work\b",
            lower,
        ))

        if editor_path and active_file_reference:
            resolved["that_file"] = {
                "value": editor_path,
                "source": "active_editor",
                "confidence": 1.0,
            }
        generic_selection_reference = bool(
            generic_editor_reference
            and not active_file_reference
            and not active_function_reference
            and not active_class_reference
            and not cursor_reference
            and not diagnostic_reference
            and not runtime_reference
            and not imports_reference
            and not application_selection_reference
        )
        if selection_text and (selection_reference or generic_selection_reference):
            resolved["editor_selection"] = {
                "value": selection_text,
                **selection_coverage,
                "source": "explicit_editor_attachment" if explicitly_attached else "active_editor_selection",
                "confidence": 1.0,
                "path": editor_path,
                "start_line": int(active_editor.get("selection_start_line") or 0),
                "end_line": int(active_editor.get("selection_end_line") or 0),
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_selection",
                    "confidence": 1.0,
                })
        qualified_function = (
            f"{current_class}.{current_function}"
            if current_class and current_function
            else current_function
        )
        if qualified_function and (
            active_function_reference
            or generic_editor_reference and not selection_text
            or explicitly_attached and selection_reference
        ):
            resolved["that_function"] = {
                "value": qualified_function,
                "source": "active_editor_cursor",
                "confidence": 1.0,
                "path": editor_path,
                "line": int(active_editor.get("cursor_line") or 0),
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_cursor",
                    "confidence": 1.0,
                })
        if current_class and (active_class_reference or generic_editor_reference and not selection_text and not current_function):
            resolved["that_class"] = {
                "value": current_class,
                "source": "active_editor_cursor",
                "confidence": 1.0,
                "path": editor_path,
                "line": int(active_editor.get("cursor_line") or 0),
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_cursor",
                    "confidence": 1.0,
                })
        if cursor_reference:
            resolved["cursor_location"] = {
                "value": {
                    "path": editor_path,
                    "line": int(active_editor.get("cursor_line") or 0),
                    "column": int(active_editor.get("cursor_column") or 0),
                },
                "source": "active_editor_cursor",
                "confidence": 1.0,
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_cursor",
                    "confidence": 1.0,
                })
        if diagnostic_reference:
            resolved["editor_diagnostics"] = {
                "value": diagnostics,
                "source": "active_editor_diagnostics",
                "confidence": 1.0,
                "path": editor_path,
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_diagnostics",
                    "confidence": 1.0,
                })
        if runtime_reference:
            resolved["runtime_output"] = {
                "value": runtime_output,
                "source": "active_editor_runtime_output",
                "confidence": 1.0,
                "path": editor_path,
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_runtime_output",
                    "confidence": 1.0,
                })
        if imports_reference:
            resolved["editor_imports"] = {
                "value": imports,
                "source": "active_editor_imports",
                "confidence": 1.0,
                "path": editor_path,
            }
            if editor_path:
                resolved.setdefault("that_file", {
                    "value": editor_path,
                    "source": "active_editor_imports",
                    "confidence": 1.0,
                })

    edit_safety = dict(facts.get("edit_safety") or {})
    if edit_safety:
        _add_context_candidate(
            candidates,
            kind="edit_safety",
            value=edit_safety,
            source="visible_code_prompt_profile",
            confidence=1.0,
        )

    try:
        from tech_connector.services.ai_work_memory_service import relevant_contextual_knowledge

        for learned in relevant_contextual_knowledge(facts.get("settings") or {}, prompt, limit=10):
            _add_context_candidate(
                candidates,
                kind="validated_knowledge",
                value={
                    "subject": learned.get("subject") or "",
                    "relation": learned.get("relation") or "",
                    "value": learned.get("value"),
                },
                source="contextual_knowledge",
                confidence=float(learned.get("confidence") or 0.85),
                metadata={"timestamp": learned.get("timestamp") or ""},
            )
    except Exception:
        pass

    for entity in _safe_target_entities(prompt):
        _add_context_candidate(
            candidates,
            kind=str(entity.get("kind") or "target"),
            value=entity.get("normalized") or entity.get("value"),
            source="explicit_prompt",
            confidence=float(entity.get("confidence") or 0.9),
            metadata=entity,
        )

    clarification = dict(facts.get("clarification_binding") or {})
    clarified_values = dict(clarification.get("values") or {})
    clarified_file = str(clarified_values.get("target_file") or clarified_values.get("file") or "")
    if clarified_file:
        _add_context_candidate(
            candidates,
            kind="file",
            value=clarified_file,
            source="clarification",
            confidence=1.0,
        )

    from .planning_defaults import _PLURAL_FILES, _RANKED_FILE
    from tech_connector.services.conversation_workspace_service import (
        _ordinal_from_text, resolve_reference, workspace_from_dict,
    )

    plural = _PLURAL_FILES.search(lower)
    ranked = _RANKED_FILE.search(lower)
    reference = ranked or plural or re.search(
        r"\b(?:that|this|previous|same|selected)\s+(?:file|script|buffer|module)\b", lower)
    has_file_reference = bool(reference)
    if facts.get("active_path") and re.search(
            r"\b(?:this|current|active|open)\s+(?:file|script|buffer|module)\b", lower):
        resolved.setdefault("that_file", {"value": str(facts["active_path"]),
                                          "source": "active_editor", "confidence": 1.0})
    if reference:
        refs = []
        origin = "selected_files"
        confidence = 1.0
        selected = facts.get("selected_files") or []
        if isinstance(selected, (list, tuple)) and selected:
            refs = [str(value) for value in selected if value]
            if ranked:
                index = _ordinal_from_text(ranked[0], len(refs))
                refs = refs[index:index + 1] if index is not None else []
            elif not plural:
                primary = facts.get("primary_file")
                refs = [primary] if primary in refs else refs[:1]
        elif facts.get("primary_file") and not (plural or ranked):
            refs = [str(facts["primary_file"])]
            origin = "primary_file"
        elif workspace:
            resolution = resolve_reference(workspace, reference[0], kind="file")
            current = workspace_from_dict(workspace)
            refs = [
                current.entities[entity_id].ref
                for entity_id in resolution.entity_ids
                if entity_id in current.entities and current.entities[entity_id].ref
            ]
            if len(refs) != len(resolution.entity_ids):
                refs = []
                blocked_file = True
            origin, confidence = resolution.source, resolution.confidence
        key = "those_files" if plural and not ranked else "that_file"
        if refs and not resolved.get(key):
            resolved[key] = {"value": refs if key == "those_files" else refs[0],
                             "source": origin, "confidence": confidence}
            for ref in refs:
                _add_context_candidate(candidates, kind="file", value=ref,
                                       source=origin, confidence=confidence)

    has_function_reference = bool(
        re.search(
            r"\b(?:(?:that|this|those|these|the previous|the last|same)"
            r"(?:\s+(?:top|bottom|middle|first|second|third|fourth|last|"
            r"\d+(?:st|nd|rd|th)))?|top|bottom|middle|first|second|third|"
            r"fourth|last|\d+(?:st|nd|rd|th))"
            r"\s+(?:function|method|callable)\b",
            lower,
        )
    )
    if has_function_reference and workspace:
        try:
            resolution = resolve_reference(workspace, prompt, kind="function")
            current = workspace_from_dict(workspace)
            refs = [
                current.entities[entity_id].ref
                for entity_id in resolution.entity_ids
                if entity_id in current.entities and current.entities[entity_id].ref
            ]
            if refs and not resolved.get("that_function"):
                resolved["that_function"] = {
                    "value": refs[0],
                    "source": resolution.source,
                    "confidence": resolution.confidence,
                }
                _add_context_candidate(
                    candidates,
                    kind="function",
                    value=refs[0],
                    source=resolution.source,
                    confidence=resolution.confidence,
                )
        except Exception:
            pass

    explicit_target = str(understanding.get("target_file") or clarified_file or "")
    if explicit_target:
        _add_context_candidate(
            candidates,
            kind="file",
            value=explicit_target,
            source="semantic_hypothesis",
            confidence=0.98,
        )

    # A single stale file or editor tab cannot answer an ordinal, a plural
    # selection or an explicitly cleared reference.
    allow_fallback = has_file_reference and not (blocked_file or plural or ranked)
    if allow_fallback and not resolved.get("that_file") and not resolved.get("those_files"):
        memory_values = [
            prior.get("selected_file"),
            prior.get("resolved_target_file"),
        ]
        if isinstance(memory, dict):
            memory_values.extend(
                [memory.get("selected_file"), memory.get("recent_file"), memory.get("active_file")]
            )
        for value in memory_values:
            if str(value or "").strip():
                resolved["that_file"] = {
                    "value": str(value),
                    "source": "prior_result_or_operation_memory",
                    "confidence": 0.9,
                }
                _add_context_candidate(
                    candidates,
                    kind="file",
                    value=str(value),
                    source="prior_result_or_operation_memory",
                    confidence=0.9,
                )
                break

    active_path = str(facts.get("active_path") or active_editor.get("path") or "")
    if active_path:
        _add_context_candidate(
            candidates,
            kind="file",
            value=active_path,
            source="active_editor",
            confidence=0.7 if has_file_reference else 0.85,
        )

    resolved_file = str((resolved.get("that_file") or {}).get("value") or explicit_target or "")
    roots = facts.get("project_roots") or ()
    if resolved_file:
        path = _resolve_candidate_file(resolved_file, facts)
        if path:
            _collect_file_symbol_candidate(candidates, path)
    elif not has_file_reference and str(understanding.get("primary_route") or "") == "project_search":
        _collect_project_file_guesses(candidates, prompt, active_path, project_roots=roots)
    elif (
        str(understanding.get("primary_route") or "") == "dcc_execute"
        and str(understanding.get("target_symbol") or "")
    ):
        target_symbol = str(understanding.get("target_symbol") or "")
        _collect_project_file_guesses(
            candidates,
            target_symbol,
            active_path,
            project_roots=roots,
        )
        if not _context_confirms_callable(target_symbol, candidates):
            _collect_project_symbol_source_candidates(
                candidates,
                target_symbol,
                facts.get("project_roots") or [],
            )

    for item in candidates:
        item.pop("_key", None)
    # Bound historical suggestions, never the identified sources of this request.
    return [row for index, row in enumerate(candidates)
            if index < 24 or row.get("kind") not in {"file_guess", "validated_knowledge"}], resolved


def _safe_target_entities(prompt: str) -> list[dict[str, Any]]:
    try:
        from reasoning_runtime.reasoning.target_entity_service import extract_target_entities

        return [item.to_dict() for item in extract_target_entities(prompt)]
    except Exception:
        return []


def _resolve_candidate_file(value: str, facts: dict[str, Any]) -> str:
    path = _project_evidence_path(value, facts.get("project_roots"))
    return str(path) if path else ""


def _collect_file_symbol_candidate(candidates: list[dict[str, Any]], file_path: str) -> None:
    try:
        from tech_connector.services.project_search_service import _symbol_rows_for_file

        rows = _symbol_rows_for_file(file_path, kinds=("function", "method", "class"), limit=40)
        symbols = [
            {
                "name": row.get("name") or row.get("qualname") or "",
                "kind": row.get("kind") or "",
                "line": row.get("start_line") or 0,
                "signature": row.get("signature") or "",
                "docstring": str(row.get("docstring") or "")[:240],
            }
            for row in rows[:30]
        ]
        if symbols:
            _add_context_candidate(
                candidates,
                kind="file_symbols",
                value={"file": file_path, "symbols": symbols},
                source="project_index",
                confidence=0.92,
            )
    except Exception:
        pass


def _collect_project_file_guesses(candidates: list[dict[str, Any]], prompt: str, active_path: str,
                                  *, project_roots=()) -> None:
    if not isinstance(project_roots, (list, tuple, set)) or not project_roots:
        return
    active_path = str(_project_evidence_path(active_path, project_roots) or "")
    try:
        from tech_connector.services.project_search_service import _function_location_rows, _function_location_terms

        terms = _function_location_terms(prompt, active_path=active_path or None)
        rows = _function_location_rows(
            terms,
            active_path=active_path or None,
            question=prompt,
            project_roots=list(project_roots),
            limit=8,
        )
        for index, row in enumerate(rows[:8]):
            path = _project_evidence_path(row.get("path") or row.get("rel_path"), project_roots)
            if not path:
                continue
            _add_context_candidate(
                candidates,
                kind="file_guess",
                value=str(path),
                source="project_index",
                confidence=max(0.55, 0.9 - index * 0.05),
                metadata={
                    "symbol": row.get("signature") or row.get("name") or "",
                    "score": row.get("match_score") or 0,
                },
            )
    except Exception:
        pass


def _collect_project_symbol_source_candidates(
    candidates: list[dict[str, Any]],
    symbol: str,
    project_roots: Iterable[str],
    *,
    max_files: int = 5000,
    max_file_bytes: int = 2_000_000,
) -> None:
    """
    Find an exact Python callable when the persisted symbol index is stale.
    :param candidates: mutable bounded context candidate collection
    :param symbol: exact requested callable name
    :param project_roots: allowed project roots to inspect
    :param max_files: maximum Python files inspected across all roots
    :param max_file_bytes: maximum source file size inspected
    :return: None
    """
    if isinstance(project_roots, (str, bytes)):
        return
    roots = [root for root in project_roots if root and Path(root).is_absolute()]
    if not roots:
        return
    requested = str(symbol or "").split(".")[-1].strip()
    if not re.fullmatch(r"[A-Za-z_]\w*", requested):
        return
    rows = FileIndexService(db_path=Path()).find_python_symbol_candidates(
        [requested],
        roots,
        kinds=("function",),
        limit=1,
        max_files=max_files,
        max_file_bytes=max_file_bytes,
    )
    if not rows:
        return
    row = rows[0]
    if not _project_evidence_path(row.get("path"), roots):
        return
    _add_context_candidate(
        candidates,
        kind="file_symbols",
        value={
            "file": row.get("path") or "",
            "symbols": [
                {
                    "name": requested,
                    "kind": "function",
                    "line": row.get("start_line") or 0,
                    "signature": row.get("signature") or "",
                }
            ],
        },
        source="project_source_ast",
        confidence=0.9,
        metadata={
            "symbol": requested,
            "path": row.get("path") or "",
            "fallback": "stale_or_missing_symbol_index",
        },
    )


def _plan_review_allows_external_context(facts: dict[str, Any], host: str) -> bool:
    if facts.get("explicit_plan_review") is not True or host == "tech_connector":
        return True
    selected = facts.get("application_selection") or {}
    selected_host = str(selected.get("application") or selected.get("host") or "").casefold()
    return selected_host == host.casefold() and bool(selected.get("port"))


def _project_evidence_path(value: str, roots) -> Path | None:
    """Bind one regular file below explicit project roots, including after symlink resolution."""
    if not value or not isinstance(roots, (list, tuple, set)):
        return None
    matches = set()
    for root in roots:
        if not root:
            continue
        try:
            base = Path(root).expanduser()
            if not base.is_absolute():
                continue
            base = base.resolve(strict=True)
            candidate = base / value
            if not base.is_dir() or not candidate.is_relative_to(base):
                continue
            path = candidate.resolve(strict=True)
            if path.is_relative_to(base) and path.is_file():
                matches.add(path)
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
    return next(iter(matches)) if len(matches) == 1 else None


def _submitted_editor(path, roots, active_editor, candidates):
    """Use the submitted buffer for this exact path. Never fill an incomplete edit from disk."""
    editor = active_editor or next((row.get("value") for row in candidates
                                    if row.get("kind") == "active_editor_state"), None)
    if (not path or not isinstance(editor, dict)
            or _project_evidence_path(editor.get("path"), roots) != path):
        return None
    if "buffer_text" not in editor and not editor.get("modified") and not editor.get("buffer_truncated"):
        return None
    if editor.get("buffer_truncated") or not isinstance(editor.get("buffer_text"), str):
        raise ValueError("Incomplete submitted editor buffer.")
    return editor


def _read_project_source(path: Path) -> str:
    """Read a bounded complete text file. Never treat a prefix as the full source."""
    maximum = 2_000_000
    with path.open("rb") as stream:
        contents = stream.read(maximum + 1)
    if len(contents) > maximum or b"\0" in contents:
        return ""
    return contents.decode("utf-8-sig")


def _relevant_evidence(text: str, query: str, *, limit: int = 16000, cursor=None) -> tuple[str, dict]:
    """Keep exact, ordered excerpts and disclose the offsets omitted from review."""
    size = len(text)
    if size <= limit:
        return text, {"truncated": False, "total_chars": size}
    terms = set(re.findall(r"[\w]{3,}", query.casefold()))
    width = (limit - 256) // 4
    matches = []
    for start in range(0, size, width):
        # Score a small overlap so terms at a boundary still select both sides.
        window = text[max(0, start - 80):start + width + 80].casefold()
        words = set(re.findall(r"[\w]+", window))
        words.update(piece for word in tuple(words) for piece in word.split("_"))
        score = sum(len(term) for term in terms & words)
        matches.append((-score, start))
    selected = sorted(pos for _, pos in sorted(matches)[:4])
    if not any(score for score, _ in matches):
        selected = [matches[i * (len(matches) - 1) // 3][1] for i in range(4)]
    if type(cursor) is int and cursor > 0:
        line = 1
        offset = 0
        while line < cursor and offset >= 0:
            stop = text.find("\n", offset)
            offset = stop + 1 if stop >= 0 else -1
            line += 1
        if offset >= 0 and offset // width * width not in selected:
            weakest = max(selected, key=lambda pos: matches[pos // width])
            selected.remove(weakest)
            selected.append(offset // width * width)
            selected.sort()
    spans = []
    for start in selected:
        end = min(size, start + width)
        if spans and spans[-1][1] == start:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    excerpt = "\n".join(f"[excerpt chars {a}:{b} of {size}]\n{text[a:b]}" for a, b in spans)
    return excerpt, {"truncated": True, "total_chars": size, "character_ranges": spans}


def _project_search_evidence(query, roots, active):
    """Use only project-index rows whose returned file is still inside this request's roots."""
    import sqlite3
    from tech_connector.knowledge.search import extract_code_search_terms, search_index_chunks, search_index_symbols

    if not roots:
        return ""
    terms = extract_code_search_terms(query)[:12]
    options = {"limit": 30, "project_roots": list(roots), "active_path": str(active) if active else None}
    lines = []
    for search in (search_index_symbols, search_index_chunks):
        try:
            rows = search(terms, **options)
        except sqlite3.Error:
            continue
        for row in rows:
            path = _project_evidence_path(row.get("path"), roots)
            content = row.get("text") or row.get("signature") or row.get("qualname") or row.get("name")
            if path and content:
                lines.append(f"File: {path}\n{content}")
    return "\n\n".join(lines)


def expand_prompt_context_candidates(
    candidates: list[dict[str, Any]],
    requests: list[dict[str, Any]],
    *,
    prompt: str,
    facts: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    facts = dict(facts or {})
    from tech_connector.services.prompt.prompt_context_request_service import (
        coalesce_context_requests, context_request_host_port, read_native_schema_context,
        read_registered_inspection_context, _inspection_key,
    )
    host_hint = str(facts.get("host_hint") or "")
    if not host_hint:
        from tech_connector.game_engine.integration.dcc_operation_service import detect_dcc_host
        host_hint = str(detect_dcc_host(prompt) or "")
    scheduled = coalesce_context_requests(requests, facts=facts, host_hint=host_hint)
    live_kinds = {"dcc_development_context", "dcc_native_api_schema", "dcc_registered_inspection",
                  "unreal_blueprint_context", "unreal_blueprint_node_actions"}
    if facts.get("explicit_plan_review") is True:
        selected_port = (facts.get("application_selection") or {}).get("port")

        def review_read_allowed(row):
            if row.get("kind") not in live_kinds:
                return True
            host, port = context_request_host_port(row, facts, host_hint)
            return (host == "tech_connector" or
                    (_plan_review_allows_external_context(facts, host) and str(port) == str(selected_port)))

        scheduled = [row for row in scheduled if review_read_allowed(row)]
    expanded = [dict(item) for item in candidates]
    active_path = str(facts.get("active_path") or "")
    # Coalescing already removed duplicate reads. Transport pages are not
    # a limit on how many prerequisites the planner is allowed to receive.
    selected_requests = list(scheduled)
    metrics = facts.setdefault("_context_read_metrics", {})
    for key, count in (("requested_reads", len(requests)), ("coalesced_reads", len(scheduled)),
                       ("scheduled_reads", len(selected_requests))):
        metrics[key] = metrics.get(key, 0) + count
    if selected_requests:
        from tech_connector.services.prompt.planning_progress import milestone
        milestone("Checking host context and tool definitions before continuing")
    native_results = read_native_schema_context(selected_requests, facts=facts, host_hint=host_hint, query=prompt)
    known_native={(*context_request_host_port(row,facts,host_hint),row.get('target'))
        for row in selected_requests if row.get('kind')=='dcc_native_api_schema'}
    prefetched_sessions={context_request_host_port(row,facts,host_hint) for row in selected_requests
        if row.get('kind')=='dcc_native_api_schema' and row.get('discovery_prefetch') is True}
    explicit_sessions={context_request_host_port(row,facts,host_hint) for row in selected_requests
        if row.get('kind')=='dcc_native_api_schema' and row.get('discovery_prefetch') is not True}
    for host,requested_port,path in native_results:
        if (host,requested_port,path) not in known_native:
            selected_requests.append({'kind':'dcc_native_api_schema','host':host,'session_port':requested_port,'target':path,
                'discovery_prefetch':(host,requested_port) in prefetched_sessions-explicit_sessions})
    inspection_results = read_registered_inspection_context(selected_requests, facts=facts,
        host_hint=host_hint, candidates=expanded)
    lookup_catalogs = {}
    for request in selected_requests:
        kind = str(request.get("kind") or "")
        query = str(request.get("query") or prompt)
        target = str(request.get("target") or "")
        if kind == "project_file_candidates":
            _collect_project_file_guesses(expanded, query, active_path, project_roots=facts.get("project_roots"))
        elif kind == "dcc_development_context":
            from tech_connector.services.dcc_development_context_service import read_development_context
            host, port = context_request_host_port(request, facts, host_hint)
            value = read_development_context(host, targets=request.get("targets") or ([target] if target else []),
                session_port=port, max_chars=int(request.get("max_chars") or 18000),
                **({"allow_missing": True} if request.get("allow_missing") is True else {}),
                **({"material_targets": request["material_targets"]} if request.get("material_targets") else {}))
            metrics["scene_context_bridge_reads"] = metrics.get("scene_context_bridge_reads", 0) + 1
            _add_context_candidate(expanded, kind=kind, value=value, source="live_dcc_development_context", confidence=1.0)
        elif kind == "unreal_blueprint_context" and str(request.get("host") or facts.get("host_hint") or "unreal") == "unreal":
            from tech_connector.services.unreal.unreal_development_context_service import read_blueprint_development_context
            value = read_blueprint_development_context(
                target=target, query=query, graph_names=request.get("graph_names"),
                session_port=context_request_host_port(request, facts, "unreal")[1],
                max_assets=max(1, min(12, int(request.get("max_assets") or (1 if request.get("graph_names") else 12)))),
                max_chars=max(2000, min(48000, int(request.get("max_chars") or 18000))),
                **({"allow_missing": True} if request.get("allow_missing") is True else {}))
            if isinstance(value, dict) and value.get("ok") is False:
                value = {**value, "requested_target": target}
            _add_context_candidate(expanded, kind=kind, value=value, source="live_semantic_collector", confidence=1.0)
        elif kind == "unreal_blueprint_node_actions" and request.get("host") == "unreal" and target:
            from tech_connector.services.unreal.unreal_development_context_service import read_blueprint_node_actions
            value = read_blueprint_node_actions(target=target, graph_name=(request.get("graph_names") or [""])[0],
                query=query, session_port=context_request_host_port(request, facts, "unreal")[1],
                describe=bool(request.get("describe")))
            _add_context_candidate(expanded, kind=kind, value=value, source="live_blueprint_actions", confidence=1.0)
        elif kind == "dcc_api_resolution":
            from tech_connector.services.prompt.capability_discovery import lookup
            from tech_connector.services.universal_dcc_api_service import normalize_host
            host = normalize_host(request.get("host") or host_hint)
            if host_hint and host != normalize_host(host_hint):
                raise ValueError("Tool discovery cannot switch the selected host")
            try:
                value, finding = lookup(host, target, request.get("query") or ("" if target else prompt),
                                        fallback=_discover_prompt_api, read_only=bool(facts.get("read_only_requested")),
                                        catalogs=lookup_catalogs, previous=candidates)
                if finding:
                    _add_context_candidate(expanded, kind="planning_findings", source="typed_operation_schema",
                                           value=[finding], confidence=1.0)
                _add_context_candidate(expanded,kind="dcc_api_resolution",value=value,
                                       source="planner_api_discovery",confidence=1.0,
                                       metadata={"discovery_is_not_execution": True})
            except ValueError:
                continue
        elif kind == "dcc_native_api_schema" and target:
            host, requested_port = context_request_host_port(request, facts, host_hint)
            schema, port = native_results[(host, requested_port, target)]
            _add_context_candidate(expanded, kind="dcc_native_api_schema", value=schema,
                source="live_native_api", confidence=1.0,
                metadata={"host": host, "path": target, "session_port": port,
                          'discovery_prefetch':request.get('discovery_prefetch') is True})
        elif kind == 'dcc_registered_inspection' and target:
            host, port = context_request_host_port(request, facts, host_hint)
            value = inspection_results.get(_inspection_key(host, port, target, request.get('params') or {}))
            if value is None:
                value = {'ok':False, 'read_completed':False, 'host':host, 'operation':target,
                         'error':'Registered inspection was outside the context read budget'}
            _add_context_candidate(expanded, kind=kind, value=value, source='live_registered_inspection',
                confidence=1.0, metadata={'host':host, 'operation':target, 'session_port':value.get('session_port', port)})
        elif kind in {"file_source", "file_symbols", "project_search"}:
            roots = facts.get("project_roots") or ()
            path = _project_evidence_path(target, roots)
            if not isinstance(roots, (list, tuple, set)) or not roots or (target and not path):
                continue
            try:
                editor = _submitted_editor(path, roots, facts.get("active_editor"), candidates)
                if kind == "file_symbols" and path and editor is None:
                    _collect_file_symbol_candidate(expanded, str(path))
                elif path:
                    source = editor["buffer_text"] if editor else _read_project_source(path)
                    if source:
                        excerpt, coverage = _relevant_evidence(source, query)
                        _add_context_candidate(expanded, kind="file_source",
                            value={"file": str(path), "source": excerpt, **coverage},
                            source="active_editor" if editor else "filesystem", confidence=0.98)
                elif kind == "project_search":
                    active = _project_evidence_path(active_path, roots)
                    evidence = _project_search_evidence(query, roots, active)
                    excerpt, coverage = _relevant_evidence(evidence, query)
                    _add_context_candidate(expanded, kind="project_search_evidence", value=excerpt,
                        metadata=coverage, source="project_index", confidence=0.9)
            except (OSError, ValueError, RuntimeError):
                # Unavailable evidence cannot establish a positive or negative finding.
                continue
    for item in expanded:
        item.pop("_key", None)
    # Limit supplemental search hits, never the approved reads just completed
    # or existing evidence needed for a repair. The packet budget is checked later.
    limit = max(len(candidates), 36)
    return expanded[:limit] + [row for row in expanded[limit:] if row.get("kind") in live_kinds
                               or row.get("kind") in {"dcc_api_resolution", "planning_findings",
                                                      "file_source", "file_symbols", "project_search_evidence"}]
