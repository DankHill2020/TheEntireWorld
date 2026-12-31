import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector import api
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.effect_asset_service import effect_system_defaults
from tech_connector.game_engine.runtime.tc_fx_debugger_service import (
    FX_DEBUG_SCHEMA,
    FxDebugBreakpoint,
    inspect_fx_particles,
    run_fx_debug_session,
)
from tech_connector.ui.game_engine.fx_properties import FxPropertiesDialog


def test_fx_debug_session_uses_runtime_particles_events_and_profile_overlay():
    properties = effect_system_defaults(preset="sparks", quality="realtime", seed=7)

    result = run_fx_debug_session(
        properties,
        frame_count=8,
        particle_limit=32,
    )

    assert result["schema"] == FX_DEBUG_SCHEMA
    assert result["status"] == "completed"
    assert result["frames_captured"] == 8
    assert result["deterministic_seed"] == 7
    assert result["profile_overlay"]["p95_frame_ms"] >= 0.0
    assert result["profile_overlay"]["peak_live_particles"] > 0
    assert result["module_stacks"]
    final = result["frames"][-1]
    assert final["emitters"]
    assert final["particle_rows_total"] > 0
    assert final["particle_rows_captured"] <= 32
    assert {"position", "velocity", "normalized_age"} <= set(final["particles"][0])


def test_fx_debug_breakpoint_stops_on_exact_runtime_metric():
    properties = effect_system_defaults(preset="explosion", quality="realtime", seed=2)

    result = run_fx_debug_session(
        properties,
        frame_count=30,
        breakpoints=[FxDebugBreakpoint("alive_particles", ">=", 1)],
    )

    assert result["status"] == "breakpoint"
    assert result["stop_reason"] == "breakpoint"
    assert result["frames_captured"] == 1
    assert result["triggered_breakpoint"]["metric"] == "alive_particles"
    assert result["triggered_breakpoint"]["actual"] >= 1


def test_fx_particle_inspection_filters_emitter_and_attributes():
    session = run_fx_debug_session(
        effect_system_defaults(preset="magic_ribbons"),
        frame_count=3,
        particle_limit=128,
    )
    emitter = session["frames"][-1]["particles"][0]["emitter_id"]

    inspected = inspect_fx_particles(
        session,
        emitter_id=emitter,
        attributes=("position", "speed"),
        limit=4,
    )

    assert 0 < inspected["row_count"] <= 4
    assert all(row["emitter_id"] == emitter for row in inspected["rows"])
    assert all(set(row) <= {"particle_id", "emitter_id", "position", "speed"} for row in inspected["rows"])


def test_fx_debugger_rejects_unbounded_or_unknown_breakpoint_contracts():
    properties = effect_system_defaults(preset="sparks")
    with pytest.raises(ValueError, match="Unsupported FX breakpoint metric"):
        run_fx_debug_session(
            properties,
            breakpoints=[{"metric": "python_expression", "operator": ">", "value": 0}],
        )


def test_public_and_editor_apis_expose_same_fx_debugger_contract(tmp_path):
    capabilities = api.fx_debugger_capabilities()
    direct = api.debug_effect_properties(
        effect_system_defaults(preset="shield_impact"),
        frame_count=2,
        particle_limit=16,
    )
    editor = TCEditorAPI(tmp_path)
    asset_id = editor.create_effect_system("FX_Debug", preset="shield_impact").asset_id
    editor_result = editor.debug_effect_system(asset_id, frame_count=2, particle_limit=16)

    assert capabilities["runtime_source"] == "effect_world_from_properties"
    assert direct["schema"] == editor_result["schema"] == FX_DEBUG_SCHEMA
    assert editor.effect_debugger_capabilities() == capabilities
    report = editor.inspect_effect_execution(asset_id, backend_order=("reference_cpu",))
    assert report["metrics"]["effective_preview_backend"] == "reference_cpu"
    assert report["metrics"]["execution_state"] == "pending"
    assert any(p["backend_id"] == "reference_cpu" and p["available"] for p in report["providers"])
    forced = editor.debug_effect_system(asset_id, frame_count=2, backend_order=("reference_cpu",))
    assert all(f["execution"]["execution_backend"] == "reference_cpu" for f in forced["frames"])
    assert forced["frames"][0]["execution"]["particle_count"] > 0
    assert {
        "effect_debugger_capabilities",
        "inspect_effect_execution",
        "debug_effect_system",
        "inspect_effect_particles",
    } <= set(editor.capability_contract()["effect_operations"])


def test_fx_properties_debug_tab_emits_bounded_capture_and_displays_result():
    app = QApplication.instance() or QApplication([])
    dialog = FxPropertiesDialog()
    captured = []
    dialog.debug_capture_requested.connect(captured.append)
    dialog.debug_frames.setValue(12)
    dialog.debug_particle_limit.setValue(24)
    dialog.debug_breakpoint_enabled.setChecked(True)
    dialog._emit_debug_capture()

    assert captured == [{
        "frame_count": 12,
        "particle_limit": 24,
        "breakpoints": [{"metric": "alive_particles", "operator": ">=", "value": 1.0}],
    }]
    result = run_fx_debug_session(
        effect_system_defaults(preset="sparks"), frame_count=2, particle_limit=8,
    )
    dialog.set_debug_session(result)
    assert dialog.debug_tree.topLevelItemCount() == 2
    assert "p95" in dialog.debug_status.text()
    dialog.close()
    app.processEvents()
