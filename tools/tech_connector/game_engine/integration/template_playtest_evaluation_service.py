"""Human playtest capture and fail-closed fun-parity evaluation for starter templates."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import median
from time import time_ns
from typing import Any, Mapping
from uuid import uuid4

from tech_connector.game_engine.authoring.game_template_service import available_game_templates


SCHEMA = "tech_connector.template_playtest_session.v1"
REPORT_SCHEMA = "tech_connector.template_playtest_evaluation.v1"
COMBAT_REPORT_SCHEMA = "tech_connector.combat_playtest_evaluation.v1"
REQUIRED_REPRESENTATIVE_TEMPLATES = (
    "third_person/none", "first_person/arena_shooter", "fighting/versus",
    "side_scroller/platformer", "vehicle/time_trial",
)
REQUIRED_CATALOG_TEMPLATES = tuple(
    str(row["qualified_id"]) for row in available_game_templates()
)
COMBAT_PLAYTEST_REQUIREMENTS: dict[str, frozenset[str]] = {
    "first_person/arena_shooter": frozenset({
        "hit_landed", "directional_reaction_seen", "enemy_damage_response",
        "penetration_hit", "impact_mark_seen", "player_defeated", "player_respawned",
    }),
    "third_person/combat": frozenset({
        "hit_landed", "directional_reaction_seen", "enemy_damage_response",
        "melee_sweep_connected", "impact_mark_seen", "player_defeated", "player_respawned",
    }),
    "fighting/versus": frozenset({
        "hit_landed", "directional_reaction_seen", "guard_used", "throw_landed",
        "round_finished", "round_restarted",
    }),
}


def create_playtest_session(
    output_directory: str | Path, template_id: str, *, player_id: str = "anonymous",
) -> dict[str, Any]:
    from .manifest_readback import publish_collection, reserved_session_id

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    session = {
        "schema": SCHEMA,
        "session_id": reserved_session_id(f"playtest-{time_ns()}-{uuid4().hex[:12]}"),
        "template_id": str(template_id),
        "player_id": str(player_id or "anonymous"),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "events": [],
    }
    path = output / f"{session['session_id']}.json"
    publish_collection(path, session, _write)
    return {**session, "session_path": str(path)}


CAMPAIGN_INSTRUCTIONS = (
    "Use a distinct non-anonymous player ID for every participant.",
    "Record confusion, stuck, retry, quit, and objective-progress events during play.",
    "Complete the session with honest 1-5 fun, clarity, and feel ratings.",
    "Do not copy, synthesize, or pre-fill participant results.",
)
COMBAT_INSTRUCTION = "Record every required combat observation only when the participant sees it during play."


def _campaign_fields(sessions_per_template, required_templates):
    required = max(1, int(sessions_per_template))
    campaign = {
        "schema": "tech_connector.template_playtest_campaign.v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "sessions_per_template": required,
        "scope": "catalog" if tuple(required_templates) == REQUIRED_CATALOG_TEMPLATES else "custom",
        "required_session_count": required * len(required_templates),
        "templates": [
            {"template_id": template_id, "required_sessions": required}
            for template_id in required_templates
        ],
        "instructions": list(CAMPAIGN_INSTRUCTIONS),
    }
    return campaign


def _save_campaign(output_directory, campaign):
    from .manifest_readback import publish_collection

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    path = output / "playtest_campaign.json"
    publish_collection(path, campaign, _write)
    return {**campaign, "campaign_path": str(path)}


def create_playtest_campaign(
    output_directory: str | Path, *, sessions_per_template: int = 5,
    required_templates: tuple[str, ...] = REQUIRED_CATALOG_TEMPLATES,
) -> dict[str, Any]:
    """Create a truthful collection plan without inventing participant sessions."""

    return _save_campaign(output_directory, _campaign_fields(sessions_per_template, required_templates))


def record_playtest_event(
    session_path: str | Path, event_type: str, elapsed_seconds: float,
    *, details: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    path, session = _load(session_path)
    if session.get("status") != "running":
        raise RuntimeError("Completed playtest sessions are immutable.")
    session["events"].append({
        "event_type": str(event_type),
        "elapsed_seconds": max(0.0, float(elapsed_seconds)),
        "details": dict(details or {}),
    })
    _write(path, session)
    return {**session, "session_path": str(path)}


def complete_playtest_session(
    session_path: str | Path, *, completed: bool, duration_seconds: float,
    fun_rating: int, clarity_rating: int, feel_rating: int, notes: str = "",
) -> dict[str, Any]:
    path, session = _load(session_path)
    if session.get("status") != "running":
        raise RuntimeError("Completed playtest sessions are immutable.")
    ratings = {"fun": int(fun_rating), "clarity": int(clarity_rating), "feel": int(feel_rating)}
    if any(value < 1 or value > 5 for value in ratings.values()):
        raise ValueError("Playtest ratings must be between 1 and 5.")
    session.update({
        "status": "completed", "completed": bool(completed),
        "duration_seconds": max(0.0, float(duration_seconds)),
        "ratings": ratings, "notes": str(notes),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    })
    _write(path, session)
    return {**session, "session_path": str(path)}


def evaluate_template_playtests(
    directory: str | Path, *, minimum_sessions: int = 5,
    minimum_completion_rate: float = 0.8, minimum_median_rating: float = 4.0,
    required_templates: tuple[str, ...] = REQUIRED_CATALOG_TEMPLATES,
) -> dict[str, Any]:
    root = Path(directory).expanduser().resolve()
    sessions = []
    for path in sorted(root.glob("playtest-*.json")) if root.is_dir() else ():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema") == SCHEMA and payload.get("status") == "completed":
            sessions.append(payload)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for session in sessions:
        grouped.setdefault(str(session.get("template_id") or "unknown"), []).append(session)
    templates = []
    template_ids = sorted(set(grouped) | {str(value) for value in required_templates})
    for template_id in template_ids:
        rows = grouped.get(template_id, [])
        completion_rate = (
            sum(bool(row.get("completed")) for row in rows) / len(rows) if rows else 0.0
        )
        medians = {
            key: median(int(dict(row.get("ratings") or {}).get(key) or 0) for row in rows) if rows else 0.0
            for key in ("fun", "clarity", "feel")
        }
        distinct_players = {
            str(row.get("player_id") or "").strip()
            for row in rows if str(row.get("player_id") or "").strip().casefold() != "anonymous"
        }
        friction_events = sum(
            str(event.get("event_type") or "") in {"confused", "stuck", "retry", "quit"}
            for row in rows for event in row.get("events") or ()
        )
        checks = {
            "enough_sessions": len(rows) >= int(minimum_sessions),
            "distinct_human_players": len(distinct_players) >= int(minimum_sessions),
            "completion_rate": completion_rate >= float(minimum_completion_rate),
            "median_fun": medians["fun"] >= float(minimum_median_rating),
            "median_clarity": medians["clarity"] >= float(minimum_median_rating),
            "median_feel": medians["feel"] >= float(minimum_median_rating),
        }
        templates.append({
            "template_id": template_id, "session_count": len(rows),
            "distinct_player_count": len(distinct_players),
            "completion_rate": completion_rate, "median_ratings": medians,
            "friction_event_count": friction_events,
            "status": "passed" if all(checks.values()) else "blocked", "checks": checks,
        })
    return {
        "schema": REPORT_SCHEMA,
        "status": "passed" if templates and all(row["status"] == "passed" for row in templates) else "blocked",
        "template_count": len(templates), "required_template_count": len(required_templates),
        "required_session_count": int(minimum_sessions) * len(required_templates),
        "accepted_distinct_session_count": sum(
            min(int(minimum_sessions), int(row["distinct_player_count"])) for row in templates
        ),
        "remaining_session_count": sum(
            max(0, int(minimum_sessions) - int(row["distinct_player_count"])) for row in templates
        ),
        "session_count": len(sessions), "templates": templates,
    }


def create_combat_playtest_campaign(
    output_directory: str | Path, *, sessions_per_template: int = 5,
) -> dict[str, Any]:
    """Create the combat-observation campaign without inventing participant results."""

    campaign = _campaign_fields(sessions_per_template, tuple(COMBAT_PLAYTEST_REQUIREMENTS))
    campaign["schema"] = "tech_connector.combat_playtest_campaign.v1"
    campaign["required_observations"] = {
        template_id: sorted(events)
        for template_id, events in COMBAT_PLAYTEST_REQUIREMENTS.items()
    }
    campaign["instructions"].append(COMBAT_INSTRUCTION)
    return _save_campaign(output_directory, campaign)


def evaluate_combat_playtests(
    directory: str | Path, *, minimum_sessions: int = 5,
    minimum_completion_rate: float = 0.8, minimum_median_rating: float = 4.0,
) -> dict[str, Any]:
    """Require combat-specific observed behavior in every accepted human session."""

    base = evaluate_template_playtests(
        directory, minimum_sessions=minimum_sessions,
        minimum_completion_rate=minimum_completion_rate,
        minimum_median_rating=minimum_median_rating,
        required_templates=tuple(COMBAT_PLAYTEST_REQUIREMENTS),
    )
    root = Path(directory).expanduser().resolve()
    completed: dict[str, list[dict[str, Any]]] = {}
    for path in sorted(root.glob("playtest-*.json")) if root.is_dir() else ():
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("schema") == SCHEMA and payload.get("status") == "completed":
            completed.setdefault(str(payload.get("template_id") or ""), []).append(payload)
    rows = []
    base_rows = {str(row["template_id"]): row for row in base["templates"]}
    for template_id, required in COMBAT_PLAYTEST_REQUIREMENTS.items():
        sessions = completed.get(template_id, [])
        observed_sessions = 0
        missing_by_session: dict[str, list[str]] = {}
        for session in sessions:
            observed = {str(event.get("event_type") or "") for event in session.get("events") or ()}
            missing = sorted(required - observed)
            if missing:
                missing_by_session[str(session.get("session_id") or "unknown")] = missing
            else:
                observed_sessions += 1
        base_row = dict(base_rows[template_id])
        checks = dict(base_row["checks"])
        checks["combat_observations_complete"] = observed_sessions >= int(minimum_sessions)
        base_row.update({
            "checks": checks,
            "combat_observation_session_count": observed_sessions,
            "required_observations": sorted(required),
            "missing_observations_by_session": missing_by_session,
            "status": "passed" if all(checks.values()) else "blocked",
        })
        rows.append(base_row)
    return {
        **base, "schema": COMBAT_REPORT_SCHEMA, "templates": rows,
        "status": "passed" if rows and all(row["status"] == "passed" for row in rows) else "blocked",
        "accepted_combat_observation_session_count": sum(
            int(row["combat_observation_session_count"]) for row in rows
        ),
    }


def _load(session_path: str | Path) -> tuple[Path, dict[str, Any]]:
    path = Path(session_path).expanduser().resolve()
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema") != SCHEMA:
        raise ValueError("Not a Tech Connector template playtest session.")
    return path, payload


def _write(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(dict(payload), indent=2, sort_keys=True) + "\n", encoding="utf-8")


__all__ = [
    "SCHEMA", "REPORT_SCHEMA", "COMBAT_REPORT_SCHEMA", "REQUIRED_REPRESENTATIVE_TEMPLATES", "REQUIRED_CATALOG_TEMPLATES",
    "COMBAT_PLAYTEST_REQUIREMENTS", "create_combat_playtest_campaign", "evaluate_combat_playtests",
    "create_playtest_campaign", "create_playtest_session", "record_playtest_event",
    "complete_playtest_session", "evaluate_template_playtests",
]
