"""Tech Connector UI snapshot helpers backed by runtime RequestContext."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from reasoning_runtime.engine.request_context import (
    RequestContext,
    explicitly_requests_open_file_context,
    sanitize_prompt_context,
)


def review_signature(context: RequestContext, payload: dict) -> str:
    """Bind a preview to its request and the editor and application targets it saw."""
    from tech_connector.services.chat_continuation_service import context_signature
    from tech_connector.services.execution_journal import fingerprint

    target = context_signature(context)
    # Index refreshes do not change the reviewed request or its destination.
    target.pop("index_state", None)
    return fingerprint({"payload": payload, "request": context.text, "target": target})


def model_visible_development_facts(value):
    """Project prior evidence without transporting connection or local machine details."""
    import re
    from reasoning_runtime.engine.request_context import redact_sensitive_text

    private = {"pid", "port", "session_id", "session_port", "project_dir", "project_root",
               "database_identity", "database_path", "settings", "headers", "environment"}
    def clean(item):
        if isinstance(item, dict):
            return {k: clean(v) for k, v in item.items() if str(k).casefold() not in private}
        if isinstance(item, (tuple, list)):
            return [clean(v) for v in item]
        if isinstance(item, str):
            text, _ = redact_sensitive_text(item)
            # Keep Unreal content paths and virtual IDs. Local traces and
            # machine endpoints are for the controller's diagnostic report.
            text = re.sub(r"(?i)(?:https?://)?(?:127\.0\.0\.1|localhost|\[::1\]):\d+", "<local endpoint>", text)
            # A private filename in a prior turn must not erase instructions
            # following it. Keep quoted paths opaque, including embedded spaces.
            start = r"(?:\b[a-z]:[\\/]|\\\\[^\\/]+\\|/(?:home|Users|tmp|var|mnt)/)"
            text = re.sub(r"""(?i)(["'])""" + start + r"""[^\n"']*\1""", "<local path>", text)
            return re.sub(r"(?i)" + start + r"""[^\n"']*?(?=\s+(?:and|but|then|without|before|after|while)\s|[,;]\s|["'\n]|\Z)""",
                          "<local path>", text)
        return item
    return clean(sanitize_prompt_context(value))


def development_context(request: RequestContext, host: str, *, workspace_bound: bool,
                        session: dict | None = None) -> dict:
    """Keep host identity and user-supplied facts identical through review and repair.

    The caller binds the actual project and session. Neither history nor this
    model-visible projection may supply permissions, tool bindings or receipts.
    """
    from tech_connector.services.universal_dcc_api_service import HOST_ALIASES, normalize_host

    target = normalize_host(host)
    # Project only referenced fields. UI extras can include the entire project index.
    extras = request.extras or {}
    packet = {
        "host": target, "host_aliases": sorted(name for name, key in HOST_ALIASES.items() if key == target),
        "workspace_bound": bool(workspace_bound),
    }
    selection = extras.get("application_selection") or {}
    if target and isinstance(selection, dict) and normalize_host(selection.get("application") or selection.get("host") or target) == target:
        from tech_connector.services.prompt.context_candidates import _planner_host_facts, _spatial_facts

        fields = _planner_host_facts(selection)
        for key in ("host", "application"):
            fields.pop(key, None)
        for key in ("level", "scene", "active_object", "selected_assets"):
            value = selection.get(key)
            if key in {"scene", "level"} and session and session.get(key):
                value = session[key]
            if value is None or value == "":
                continue
            if isinstance(value, list):
                value = [
                    {**{k: item[k] for k in ("id", "name", "type", "asset_path", "identity", "object_path")
                        if isinstance(item.get(k), (str, int))}, **_spatial_facts(item)}
                    if isinstance(item, dict) else item for item in value
                ]
            if isinstance(value, str) and Path(value).is_absolute() and not value.startswith(("/Game/", "/Engine/")):
                value = Path(value).name
            fields[key] = value
        if fields:
            packet["application_selection"] = fields
    turns = []
    for row in extras.get("conversation_history") or ():
        if not isinstance(row, dict) or row.get("role") not in {"user", "assistant"}:
            continue
        content = row.get("content", row.get("text"))
        if isinstance(content, str) and content.strip():
            turns.append({"role": row["role"], "content": content})
    if turns and turns[-1] == {"role":"user", "content":request.text}:
        turns.pop()
    if not turns:
        turn = extras.get("conversation_turn_context") or {}
        if isinstance(turn, dict):
            previous = turn.get("previous_user_message")
            if isinstance(previous, str) and previous.strip() and previous != request.text:
                turns.append({"role":"user", "content":previous})
    if turns:
        packet["prior_turns_unverified"] = turns
    for field in ("constraints", "acceptance_criteria", "requirements"):
        if extras.get(field):
            packet[field] = extras[field]
    # The execution report originates in the controller. User-supplied history
    # is an unverified hint and must be reconciled against the active session.
    prior = extras.get("prior_result_metadata") or {}
    if isinstance(prior, dict):
        report = prior.get("execution_report") or prior
        if isinstance(report, dict) and report.get("continuation"):
            packet["prior_attempt_to_inspect"] = report["continuation"]
    pending = extras.get("pending_source_verification") or {}
    if pending and target and workspace_bound and request.project_roots:
        from tech_connector.services.prompt.prompt_task_splitter_service import split_prompt_clauses

        if (pending.get("project_root") and Path(pending["project_root"]) == Path(request.project_roots[0])
                and any(c.action == "validate" for c in split_prompt_clauses(request.text).clauses)):
            checks = [row["text"] for row in pending.get("remaining") or []
                      if row.get("text") and normalize_host(row.get("host")) == target]
            if checks:
                # Never credit a source revision as evidence of live host behavior.
                packet["unverified_source_changes"] = {
                    "checks_to_reconcile": checks,
                    "files_to_reinspect": [Path(p).name for p in pending.get("revisions") or {}],
                }
    if not target:
        unbound = {key: model_visible_development_facts(packet[key]) for key in _REQUEST_FACTS if key in packet}
        return {"host": "", **unbound} if unbound else {}
    return model_visible_development_facts(packet)


_REQUEST_FACTS = ("constraints", "acceptance_criteria", "requirements", "prior_turns_unverified")


def bind_development_facts(packet: dict, host: str) -> dict:
    """Resolve late UI routing without attributing the previous app's selection to the new one."""
    from tech_connector.services.universal_dcc_api_service import HOST_ALIASES, normalize_host

    target = normalize_host(host)
    if not packet or not target:
        return {}
    # Existing callers can supply host-neutral, already filtered observations.
    if "host" not in packet or normalize_host(packet.get("host")) == target:
        return dict(packet)
    return {"host": target, "workspace_bound": False,
            "host_aliases": sorted(name for name, key in HOST_ALIASES.items() if key == target),
            **{key: packet[key] for key in _REQUEST_FACTS if key in packet}}


def _active_editor_context(window: Any, current_file_path: str) -> dict[str, Any]:
    """Capture bounded, already-loaded editor state without reading from disk."""

    try:
        from tech_connector.services.editor_action_context_service import (
            capture_editor_action_context,
        )

        context = capture_editor_action_context(window, path=current_file_path)
    except Exception:
        context = {}
    if not context:
        return {}

    diagnostics: list[dict[str, Any]] = []
    try:
        problems = getattr(window, "editor_problems_list", None)
        count = min(int(problems.count()), 40) if problems is not None else 0
        for index in range(count):
            item = problems.item(index)
            location = item.data(0x0100) or {}  # Qt.UserRole without importing Qt.
            diagnostics.append(
                {
                    "message": str(item.text() or "")[:500],
                    "line": int(location.get("line") or 0),
                    "column": int(location.get("column") or 0),
                    "path": str(location.get("path") or current_file_path),
                }
            )
    except Exception:
        diagnostics = []
    if diagnostics:
        context["diagnostics"] = diagnostics
    return context


def should_prioritize_open_file_context(window: Any, text: str = "") -> bool:
    """Decide whether already-open editor files should get ranking weight."""

    from tech_connector.services.file_scope_requirement_service import references_active_editor_context

    if explicitly_requests_open_file_context(text) or references_active_editor_context(text):
        return True
    try:
        widget = getattr(window, "prioritize_open_file_context_checkbox", None)
        if widget is not None:
            return bool(widget.isChecked())
    except Exception:
        pass
    try:
        settings = getattr(window, "settings", {}) or {}
        return bool(settings.get("prioritize_open_file_context", False))
    except Exception:
        return False


def open_file_paths_from_window(window: Any) -> tuple[str, ...]:
    """Return already-known open editor paths without touching the filesystem."""

    paths: list[str] = []
    current = str(getattr(window, "current_file_path", "") or "")
    if current:
        paths.append(current)
    try:
        editors = getattr(window, "open_editors", {}) or {}
        for path in editors.keys():
            if path:
                paths.append(str(path))
    except Exception:
        pass
    try:
        for path in (getattr(window, "settings", {}) or {}).get("open_files", []) or []:
            if path:
                paths.append(str(path))
    except Exception:
        pass

    unique: list[str] = []
    seen: set[str] = set()
    for path in paths:
        key = path.replace("\\", "/").lower()
        if key and key not in seen:
            seen.add(key)
            unique.append(path)
    return tuple(unique[:12])


def snapshot_from_window(window: Any, text: str = "") -> RequestContext:
    """Build a cheap context snapshot from the MainWindow.

    Safe rule: this function must not query SQLite, walk folders, read large
    files, or call live DCC bridges. Tech Connector-specific status helpers are
    sampled only through already-known UI state and non-live checks.
    """

    active_tab = "Chat"
    try:
        if hasattr(window, "workspace_tabs"):
            active_tab = window.workspace_tabs.tabText(window.workspace_tabs.currentIndex()) or "Chat"
    except Exception:
        pass

    current_file_path = str(getattr(window, "current_file_path", "") or "")
    open_file_paths = open_file_paths_from_window(window)
    if current_file_path and not should_prioritize_open_file_context(window, text):
        current_file_path = ""

    captured_editor = _active_editor_context(window, str(getattr(window, "current_file_path", "") or ""))
    pending_editor = getattr(window, "_pending_editor_prompt_context", None)
    if isinstance(pending_editor, dict) and pending_editor.get("path"):
        current_diagnostics = (
            list(captured_editor.get("diagnostics") or [])
            if captured_editor.get("path") == pending_editor.get("path")
            else []
        )
        captured_editor = dict(pending_editor)
        if current_diagnostics:
            captured_editor["diagnostics"] = current_diagnostics
        captured_editor["explicitly_attached"] = True
        # A right-click attachment can outlive a tab switch. Its captured
        # source path, not the new active tab, owns this submitted request.
        current_file_path = str(captured_editor["path"])
    selection_text = str(captured_editor.get("selection_text") or "")[:12_000]

    roots: list[str] = []
    try:
        roots = [str(p) for p in window.project_roots()] if hasattr(window, "project_roots") else []
    except Exception:
        roots = []

    images: list[str] = []
    try:
        images = [str(p) for p in getattr(window, "attached_images", [])]
    except Exception:
        images = []
    files: list[str] = []
    try:
        files = [str(p) for p in getattr(window, "attached_files", [])]
    except Exception:
        files = []
    video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v"}
    videos = [
        path
        for path in [*images, *files]
        if Path(str(path)).suffix.lower() in video_exts
    ]

    model = ""
    try:
        model = window.selected_mcphost_model()
    except Exception:
        pass

    index_state = ""
    try:
        sync = getattr(window, "_last_index_sync_status", None) or {}
        if sync.get("stale"):
            index_state = f"Index stale: {sync.get('total_stale', 0)} files"
        elif sync:
            index_state = "Index synced"
        else:
            from tech_connector.models.constants import project_index_db_path

            index_state = "Index ready" if project_index_db_path().exists() else "Index missing"
    except Exception:
        index_state = "Index unknown"

    extras: dict[str, Any] = {}
    if files:
        extras["attached_files"] = tuple(files)
    if images:
        extras["attached_images"] = tuple(images)
    if videos:
        extras["attached_videos"] = tuple(videos)
    active_editor = captured_editor
    if active_editor:
        extras["active_editor"] = active_editor
    try:
        from tech_connector.services.app_context_service import (
            app_context_prompt_block,
            window_app_context,
            window_application_selection,
        )

        app_context = window_app_context(window, text or "")
        if app_context is not None:
            extras["application_context"] = {
                "id": app_context.id,
                "name": app_context.name,
                "category": app_context.category,
                "mention_kinds": app_context.mention_kinds,
                "source": app_context.source,
                "prompt_block": app_context_prompt_block(text or ""),
            }
            selection = window_application_selection(window, app_context)
            if selection:
                extras["application_selection"] = selection
            if app_context.category in {"DCC", "Engine"}:
                extras["host_hint"] = app_context.id
    except Exception:
        pass
    try:
        profile_value = (
            window.code_prompt_profile()
            if hasattr(window, "code_prompt_profile")
            else {}
        )
        profile = (
            profile_value.to_dict()
            if hasattr(profile_value, "to_dict")
            else dict(profile_value or {})
        )
        if profile:
            extras["code_prompt_profile"] = sanitize_prompt_context(profile)
            extras["edit_safety"] = {
                "allowed_roots": tuple(roots),
                "permission": str(profile.get("permission") or ""),
                "mode": str(profile.get("mode") or ""),
                "scope": str(profile.get("scope") or ""),
                "has_unsaved_active_buffer": bool(active_editor.get("modified")),
            }
    except Exception:
        pass
    try:
        workspace = getattr(window, "_active_conversation_workspace", None)
        if isinstance(workspace, dict):
            extras["conversation_workspace"] = dict(workspace)
    except Exception:
        pass
    try:
        memory = getattr(window, "_active_operation_memory", None)
        if isinstance(memory, dict):
            extras["operation_memory"] = dict(memory)
    except Exception:
        pass
    try:
        prior_result = getattr(window, "_last_engine_result_metadata", None)
        if isinstance(prior_result, dict):
            extras["prior_result_metadata"] = dict(prior_result)
        pending = getattr(window, "_pending_source_verification", None)
        if (pending and roots and pending.get("project_root")
                and Path(pending["project_root"]) == Path(roots[0])):
            extras["pending_source_verification"] = pending
    except Exception:
        pass
    # Language understanding needs the conversational turn that made words
    # such as "that", "it", or "do the same thing" meaningful.  Keep this
    # bounded and text-only; full transcripts remain owned by the chat UI.
    try:
        last_user = str(getattr(window, "last_user_prompt", "") or "").strip()
        last_assistant = str(getattr(window, "last_assistant_output", "") or "").strip()
        transcript = str(getattr(window, "chat_history_raw", "") or "").strip()
        extras["conversation_turn_context"] = {
            "previous_user_message": last_user,
            "previous_assistant_message": last_assistant[-5000:],
            "recent_transcript_excerpt": transcript[-8000:],
        }
    except Exception:
        pass
    try:
        settings = getattr(window, "settings", None)
        if isinstance(settings, dict):
            extras["settings"] = sanitize_prompt_context(settings)
    except Exception:
        pass
    try:
        from tech_connector.services.capability_availability_service import (
            build_capability_availability,
            snapshot_status_cards,
        )

        status_cards = dict(getattr(window, "_status_card_states", {}) or {})
        if not status_cards:
            status_cards = snapshot_status_cards(window)
        extras["status_cards"] = status_cards
        extras["capability_availability"] = build_capability_availability(
            status_cards=status_cards,
            settings=extras.get("settings") or {},
            command_router=getattr(window, "command_router", None),
            include_live_checks=False,
        )
    except Exception:
        pass

    try:
        snapshot_str = getattr(window, "unreal_project_snapshot", None)
        if snapshot_str:
            import json

            snapshot_data = json.loads(snapshot_str)
            data = snapshot_data.get("data") or {}
            folders = data.get("selected_folders") or (snapshot_data.get("health") or {}).get("selected_folders")
            if folders:
                extras["selected_folders"] = folders
    except Exception:
        pass

    return RequestContext(
        text=text or "",
        active_tab=active_tab,
        current_file_path=current_file_path,
        open_file_paths=open_file_paths,
        selection_text=selection_text,
        project_roots=tuple(roots),
        attached_images=tuple(images),
        model=model,
        index_state=index_state,
        extras=sanitize_prompt_context(extras),
    )


__all__ = [
    "RequestContext",
    "explicitly_requests_open_file_context",
    "open_file_paths_from_window",
    "sanitize_prompt_context",
    "should_prioritize_open_file_context",
    "snapshot_from_window",
]
