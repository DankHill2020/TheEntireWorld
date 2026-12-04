"""Qualification for native FX debugging, inspection, and live authoring feedback."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from tech_connector.game_engine.assets.effect_asset_service import effect_system_defaults
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    playable_project_source_fingerprint,
)
from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
    fx_debugger_capabilities,
    inspect_fx_particles,
    run_fx_debug_session,
)


SCHEMA = "tech_connector.fx_authoring_qualification.v1"


def qualify_fx_authoring(
    source_root: str | Path, output_directory: str | Path,
) -> dict[str, Any]:
    """Execute representative particle traces and fail closed on debugger gaps."""

    source = Path(source_root).expanduser().resolve()
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    sessions = {
        preset: run_fx_debug_session(
            effect_system_defaults(preset=preset, quality="realtime", seed=101 + index),
            frame_count=12, particle_limit=64,
        )
        for index, preset in enumerate(("sparks", "shield_impact", "magic_ribbons"))
    }
    breakpoint = run_fx_debug_session(
        effect_system_defaults(preset="explosion", quality="realtime", seed=109),
        frame_count=30,
        breakpoints=({"metric": "alive_particles", "operator": ">=", "value": 1},),
        particle_limit=32,
    )
    inspections = {
        preset: inspect_fx_particles(session, attributes=("position", "velocity", "normalized_age"), limit=16)
        for preset, session in sessions.items()
    }
    capabilities = fx_debugger_capabilities()
    checks = {
        "representative_native_traces_complete": all(row["status"] == "completed" and row["frames_captured"] == 12 for row in sessions.values()),
        "particle_attribute_inspection": all(row["row_count"] > 0 for row in inspections.values()),
        "module_stack_readback": all(row["module_stacks"] for row in sessions.values()),
        "event_timeline_available": all("events" in frame for row in sessions.values() for frame in row["frames"]),
        "performance_overlay_available": all(row["profile_overlay"]["p95_frame_ms"] >= 0.0 for row in sessions.values()),
        "conditional_breakpoint_executes": breakpoint["status"] == "breakpoint" and breakpoint["frames_captured"] == 1,
        "bounded_capture_enforced": all(all(frame["particle_rows_captured"] <= 64 for frame in row["frames"]) for row in sessions.values()),
        "debugger_contract_complete": len(capabilities["supports"]) >= 9 and "frame_ms" in capabilities["breakpoint_metrics"],
    }
    passed = all(checks.values())
    report = {
        "schema": SCHEMA, "status": "passed" if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "source_fingerprint": playable_project_source_fingerprint(source),
        "checks": checks, "failed_checks": [key for key, value in checks.items() if not value],
        "metrics": {
            "qualified_preset_count": len(sessions),
            "captured_frame_count": sum(row["frames_captured"] for row in sessions.values()),
            "inspected_particle_count": sum(row["row_count"] for row in inspections.values()),
            "debugger_feature_count": len(capabilities["supports"]),
        },
    }
    path = output / "fx_authoring_qualification.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)
    return report | {"report": str(path)}


__all__ = ["SCHEMA", "qualify_fx_authoring"]
