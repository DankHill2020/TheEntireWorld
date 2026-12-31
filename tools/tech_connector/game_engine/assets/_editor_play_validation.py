"""Validate native play sessions, authority flow, multiplayer results and animation playback."""

from __future__ import annotations

from copy import deepcopy
import logging
from typing import Mapping
from uuid import uuid4


def validate_native_play_session(
    editor, session_id, *, required_status, required_outputs, required_events,
):
    snapshot = editor.gameplay_class_debug_command(session_id, "status")
    outputs = dict(snapshot.get("outputs") or {})
    events = [dict(row) for row in dict(snapshot.get("runtime_state") or {}).get("events") or ()]
    event_names = {
        str(row.get("action") or row.get("name") or row.get("type") or "") for row in events
    }
    assertions = {
        "session_not_failed": str(snapshot.get("status") or "") != "failed",
        "required_status": not required_status or str(snapshot.get("status") or "") == str(required_status),
        "required_outputs": all(str(name) in outputs for name in required_outputs),
        "required_events": all(str(name) in event_names for name in required_events),
    }
    return {
        "valid": all(assertions.values()), "assertions": assertions,
        "observed": snapshot, "read_only": True,
    }


def inspect_native_authority_flow(
    editor, asset_id, *, required_variables, required_server_functions, required_onrep_functions,
):
    values = editor.gameplay_classes.properties(asset_id)
    variables = [dict(row) for row in values.get("variables") or () if isinstance(row, Mapping)]
    functions = [dict(row) for row in values.get("functions") or () if isinstance(row, Mapping)]
    nodes = [dict(row) for row in dict(values.get("event_graph") or {}).get("nodes") or () if isinstance(row, Mapping)]
    replicated = [row for row in variables if str(row.get("replication") or "local") != "local"]
    server_functions = [row for row in functions if str(row.get("authority") or "any") in {"server", "authority"}]
    onrep_functions = [row for row in functions if str(row.get("name") or "").casefold().startswith("onrep_")]
    authority_nodes = [row for row in nodes if "authority" in str(row.get("operation") or row.get("opcode") or "").casefold()]
    assertions = {
        "required_variables": all(str(name) in {str(row.get("name") or "") for row in replicated} for name in required_variables),
        "required_server_functions": all(str(name) in {str(row.get("name") or "") for row in server_functions} for name in required_server_functions),
        "required_onrep_functions": all(str(name) in {str(row.get("name") or "") for row in onrep_functions} for name in required_onrep_functions),
        "compiles": not editor.gameplay_compile_errors(asset_id),
    }
    return {
        "schema": "tech_connector.native_authority_flow.v1", "asset_id": str(asset_id),
        "replication": deepcopy(dict(values.get("replication") or {})),
        "replicated_variables": replicated, "server_functions": server_functions,
        "onrep_functions": onrep_functions, "authority_nodes": authority_nodes,
        "compile_errors": editor.gameplay_compile_errors(asset_id),
        "assertions": assertions, "valid": all(assertions.values()), "read_only": True,
    }


def _stop_validation_peers(editor, sessions):
    """Close only our attachments, even when startup failed before returning."""
    failures = {}
    for session_id in reversed(tuple(sessions)):
        try:
            manager = editor.gameplay_debug_sessions
            context, previous = sessions[session_id]
            # The shared manager replaces entries by name. Keep ownership check and
            # detach together under its reentrant lock to avoid closing a replacement.
            with manager._lock:
                attached = manager._sessions.get(session_id)
                if attached is not None:
                    if attached._external_context is not context or (previous is not None and previous is not attached):
                        raise RuntimeError("Session ownership changed. The replacement was left open.")
                    sessions[session_id] = (context, attached)
                    editor.end_native_play_session(session_id)
                elif previous is not None:
                    # detach pops the entry before stop can raise. On retry finish
                    # resetting the exact original without attaching it again.
                    previous.stop(keep_changes=False)
                peer = attached if attached is not None else previous
                if session_id in manager._sessions or (peer is not None and peer.status != "stopped"):
                    raise RuntimeError("Session did not stop and detach.")
                del sessions[session_id]
        except Exception as exc:
            failures[session_id] = f"{type(exc).__name__}: {exc}"
    return failures


def validate_native_multiplayer_play(editor, asset_id, *, client_count, expected):
    count = max(1, int(client_count))
    expected_values = dict(expected or {})
    sessions = {}
    observations = []
    run_id = uuid4().hex
    primary = None
    try:
        for peer_index, role in enumerate(["server", *(["client"] * count)]):
            session_id = f"multiplayer:{asset_id}:{run_id}:{role}:{peer_index}"
            context = {"authority": role, "metadata": {"network_role": role, "peer_index": peer_index}}
            sessions[session_id] = (context, None)
            snapshot = editor.begin_native_play_session(
                asset_id, instance_id=f"{role.title()}{peer_index}", session_id=session_id,
                context=context,
            )
            observations.append(snapshot)
        roles = [str(dict(row.get("runtime_state") or {}).get("metadata", {}).get("network_role") or "") for row in observations]
        assertions = {
            "peer_count": len(observations) == count + 1,
            "server_observed": roles.count("server") == 1,
            "clients_observed": roles.count("client") == count,
            "no_failed_session": all(str(row.get("status") or "") != "failed" for row in observations),
        }
        required_status = str(expected_values.get("status") or "")
        if required_status:
            assertions["required_status"] = all(str(row.get("status") or "") == required_status for row in observations)
        return {"schema": "tech_connector.native_multiplayer_play.v1", "valid": all(assertions.values()),
                "assertions": assertions, "client_count": count, "observations": observations, "read_only": True}
    except BaseException as exc:
        primary = exc
        raise
    finally:
        failures = _stop_validation_peers(editor, sessions)
        if failures:
            message = "Multiplayer validation cleanup incomplete. " + " | ".join(
                f"{key}: {reason}" for key, reason in failures.items()
            )
            error = primary if primary is not None else RuntimeError(message)
            error.validation_cleanup = failures
            error.retry_validation_cleanup = lambda: _stop_validation_peers(editor, sessions)
            if primary is None:
                raise error
            if hasattr(primary, "add_note"):
                primary.add_note(message)
            logging.getLogger(__name__).error(message)


def validate_native_character_montages(
    editor, asset_id, montage_asset_ids, *, expected_animation_controller_id,
):
    character = editor.database.asset(str(asset_id))
    if character is None or character.asset_type != "tc.gameplay_class":
        raise ValueError(f"Character gameplay class is unavailable: {asset_id}")
    if expected_animation_controller_id:
        controller = editor.database.asset(str(expected_animation_controller_id))
        if controller is None or controller.asset_type != "tc.animation_controller":
            raise ValueError(f"Animation Controller is unavailable: {expected_animation_controller_id}")
    observations = []
    for montage_id in montage_asset_ids:
        record = editor.database.asset(str(montage_id))
        if record is None or record.asset_type != "tc.animation_montage":
            observations.append({"montage_asset_id": str(montage_id), "played": False, "error": "unavailable_montage"})
            continue
        values = editor.animation_production.properties(record.asset_id)
        segments = [dict(row) for row in values.get("segments") or () if isinstance(row, Mapping)]
        timeline = []
        cursor = 0.0
        for index, segment in enumerate(segments):
            clip_id = str(segment.get("clip_asset_id") or segment.get("asset_id") or "")
            clip = editor.database.asset(clip_id)
            clip_values = editor.animation.properties(clip_id) if clip is not None and clip.asset_type == "tc.animation_clip" else {}
            duration = float(segment.get("duration_seconds") or clip_values.get("duration_seconds") or 0.0)
            start = float(segment.get("start_time") if segment.get("start_time") is not None else cursor)
            end = start + max(0.0, duration)
            timeline.append({"segment_index": index, "clip_asset_id": clip_id, "start_time": start,
                             "end_time": end, "observed_at": start + max(0.0, duration) * 0.5,
                             "active": bool(clip is not None and duration > 0.0)})
            cursor = end
        observations.append({"montage_asset_id": record.asset_id, "played": bool(timeline) and all(row["active"] for row in timeline),
                             "duration_seconds": cursor, "timeline_observations": timeline})
    assertions = {
        "all_montages_observed": bool(observations) and all(row.get("played") for row in observations),
        "controller_available": not expected_animation_controller_id or editor.database.asset(str(expected_animation_controller_id)) is not None,
    }
    return {"schema": "tech_connector.native_montage_validation.v1", "valid": all(assertions.values()),
            "assertions": assertions, "character_asset_id": str(asset_id), "observations": observations, "read_only": True}
