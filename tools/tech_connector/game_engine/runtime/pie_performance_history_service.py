"""Bounded, real-hardware performance history from ordinary PIE sessions."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
from typing import Any


PIE_PERFORMANCE_HISTORY_SCHEMA = "tech_connector.pie_performance_history.v1"


def _renderer_receipt(frame_profiles: list[dict[str, Any]]) -> dict[str, Any]:
    """Return renderer identity already reported by the native player."""

    fields = (
        "gpu_adapter_name",
        "gpu_dedicated_video_memory_bytes",
        "renderer",
        "renderer_backend",
        "feature_level",
    )
    return {
        field: next(
            (
                row.get(field)
                for row in reversed(frame_profiles)
                if row.get(field) not in (None, "")
            ),
            "" if field != "gpu_dedicated_video_memory_bytes" else 0,
        )
        for field in fields
    }


def record_pie_performance_session(
    session: Any,
    *,
    warmup_frames: int = 15,
    history_limit: int = 100,
) -> dict[str, Any]:
    """Summarize one completed PIE run and append it to bounded history.

    The native profile remains the detailed source artifact.  The history file
    contains compact percentiles only, so repeated playtesting does not grow an
    unbounded UI-owned database.
    """

    from tech_connector.game_engine.runtime.tc_player_build_service import (
        summarize_player_profile,
    )

    profile_log = Path(session.profile_log).expanduser().resolve()
    summary = summarize_player_profile(profile_log, warmup_frames=warmup_frames)
    profiles = list(summary.pop("frame_profiles", []) or [])
    startup = {
        key: round(float(value or 0.0), 3)
        for key, value in dict(getattr(session, "startup_timings", {}) or {}).items()
    }
    receipt = getattr(session, "receipt", None)
    scene = str(getattr(receipt, "scene", "") or "")
    sample = {
        "recorded_at": datetime.now(timezone.utc).isoformat(),
        "scene": scene,
        "profile_log": str(profile_log),
        "startup": startup,
        "runtime": summary,
        "renderer": _renderer_receipt(profiles),
        "host": {
            "os": platform.system(),
            "os_release": platform.release(),
            "architecture": platform.machine(),
            "logical_cpu_count": os.cpu_count(),
        },
        "qualification": {
            "minimum_measured_frames": len(profiles) >= 30,
            "first_frame_within_1500_ms": (
                float(startup.get("first_frame_ms", 0.0)) > 0.0
                and float(startup.get("first_frame_ms", 0.0)) <= 1500.0
            ),
            "warm_frame_p95_within_16_67_ms": (
                len(profiles) >= 30
                and float((summary.get("frame") or {}).get("p95_ms", 0.0)) <= 16.67
            ),
        },
    }
    sample["status"] = (
        "passed"
        if all(sample["qualification"].values())
        else "insufficient_evidence"
        if not sample["qualification"]["minimum_measured_frames"]
        else "over_budget"
    )

    history_path = profile_log.parent / "performance-history.json"
    try:
        payload = json.loads(history_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        payload = {}
    sessions = list(payload.get("sessions") or []) if isinstance(payload, dict) else []
    sessions.append(sample)
    limit = max(1, int(history_limit))
    payload = {
        "schema": PIE_PERFORMANCE_HISTORY_SCHEMA,
        "session_count": min(len(sessions), limit),
        "sessions": sessions[-limit:],
    }
    history_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = history_path.with_suffix(history_path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(history_path)
    return {**sample, "history_path": str(history_path)}


def load_pie_performance_history(path: str | Path) -> dict[str, Any]:
    """Load a history artifact without accepting another schema silently."""

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"schema": PIE_PERFORMANCE_HISTORY_SCHEMA, "session_count": 0, "sessions": []}
    if not isinstance(payload, dict) or payload.get("schema") != PIE_PERFORMANCE_HISTORY_SCHEMA:
        return {"schema": PIE_PERFORMANCE_HISTORY_SCHEMA, "session_count": 0, "sessions": []}
    return payload


__all__ = [
    "PIE_PERFORMANCE_HISTORY_SCHEMA",
    "load_pie_performance_history",
    "record_pie_performance_session",
]
