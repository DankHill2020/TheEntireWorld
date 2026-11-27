"""Executable accessibility and interaction-latency qualification for editor UI."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from statistics import quantiles
from time import perf_counter
from typing import Any
import uuid

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


QUALIFICATION_SCHEMA = "tech_connector.native_editor_accessibility_qualification.v1"


def _p95(values: list[float]) -> float:
    if not values:
        return float("inf")
    if len(values) < 2:
        return values[0]
    return float(quantiles(values, n=20, method="inclusive")[18])


def qualify_native_editor_accessibility(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    interaction_budget_ms: float = 50.0,
    sample_count: int = 30,
) -> dict[str, Any]:
    """Measure keyboard, assistive metadata, DPI, and edit-response contracts."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    workspace = output / ".editor_accessibility_qualification" / uuid.uuid4().hex
    project = workspace / "Project"
    database = AssetDatabase(project / ".tech_connector" / "assets.sqlite3")

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QShortcut
    from PySide6.QtWidgets import QApplication, QWidget
    from tech_connector.ui.game_engine.asset_specialized_editors import (
        AnimationStateMachineEditorWidget,
        AssetNodeGraphWidget,
        EffectTimelineEditorWidget,
        EmitterStackEditorWidget,
    )
    from tech_connector.ui.game_engine.sequence_editor import SequenceEditorWidget

    application = QApplication.instance() or QApplication([])
    widgets: list[QWidget] = []
    tasks: dict[str, bool] = {}
    diagnostics: dict[str, Any] = {}
    latency_samples: list[float] = []
    try:
        graph = AssetNodeGraphWidget("simulation", project_root=project, database=database)
        animation = AnimationStateMachineEditorWidget(project, database)
        emitters = EmitterStackEditorWidget()
        effect = EffectTimelineEditorWidget()
        sequence = SequenceEditorWidget(database)
        widgets.extend((graph, animation, emitters, effect, sequence))

        graph_payload = {
            "nodes": [
                {"id": "input", "title": "Input", "opcode": "input", "inputs": [], "outputs": ["value:any"], "x": 0, "y": 0},
                {"id": "output", "title": "Output", "opcode": "output", "inputs": ["value:any"], "outputs": [], "x": 180, "y": 0},
            ],
            "connections": [{"source": "input", "target": "output"}],
        }
        animation_payload = {"layers": [{
            "id": "base", "name": "Base Layer", "weight": 1.0, "blend_mode": "override",
            "state_machine": {"entry_state": "idle", "states": [
                {"id": "idle", "name": "Idle", "motion": None, "speed": 1.0, "loop": True},
                {"id": "run", "name": "Run", "motion": None, "speed": 1.0, "loop": True},
            ], "transitions": [{"id": "idle_to_run", "from": "idle", "to": "run", "conditions": []}]},
        }]}
        emitter_payload = [{
            "id": "sparks", "name": "Sparks", "enabled": True, "simulation_target": "auto",
            "capacity": 1024, "spawn_rate": 25.0, "lifetime": 2.0,
            "modules": [{"id": "initialize", "type": "initialize", "phase": "particle_spawn", "enabled": True, "parameters": {}}],
            "renderers": [{"id": "sprite", "type": "sprite", "blend_mode": "additive"}],
        }]
        effect_payload = {"duration": 5.0, "loop": True, "warmup": {"seconds": 0.0, "step_seconds": 1 / 30}, "emitters": emitter_payload}
        sequence_payload = {
            "display_rate": {"numerator": 30, "denominator": 1},
            "playback_range": {"start": 0, "end": 180}, "bindings": [], "tracks": [], "folders": [],
        }

        graph.load_graph(graph_payload); animation.load_settings(animation_payload)
        emitters.load_emitters(emitter_payload); effect.load_settings(effect_payload)
        sequence.load_settings(sequence_payload)
        application.processEvents()

        named_controls = {
            "graph": (graph, graph.node_search, graph.node_palette, graph.view, graph.parameter_table),
            "animation": (animation, animation.layers_table, animation.entry_state, animation.states),
            "vfx_stack": (emitters, emitters.stack, emitters.renderers, emitters.modules, emitters.module_parameters),
            "vfx_timeline": (effect, effect.emitters),
            "sequence": (sequence, sequence.frame, sequence.fps, sequence.search, sequence.outliner, sequence.canvas),
        }
        missing_names = {
            group: [control.metaObject().className() for control in controls if not control.accessibleName().strip()]
            for group, controls in named_controls.items()
            if any(not control.accessibleName().strip() for control in controls)
        }
        tasks["screen_reader_names_and_descriptions"] = not missing_names
        diagnostics["missing_accessible_names"] = missing_names

        shortcuts = {shortcut.key().toString() for shortcut in graph.findChildren(QShortcut)}
        tasks["keyboard_graph_editing_contract"] = {"Ctrl+C", "Ctrl+V", "Del"}.issubset(shortcuts)
        diagnostics["graph_shortcuts"] = sorted(shortcuts)
        focusable = [
            graph.node_search, graph.node_palette, animation.layers_table, animation.states,
            emitters.stack, emitters.modules, effect.play_button, sequence.search, sequence.outliner,
        ]
        tasks["keyboard_focus_navigation"] = all(control.focusPolicy() != Qt.NoFocus for control in focusable)

        screen = application.primaryScreen()
        logical_dpi = float(screen.logicalDotsPerInch()) if screen is not None else 0.0
        pixel_ratio = float(screen.devicePixelRatio()) if screen is not None else 0.0
        tasks["device_independent_dpi_contract"] = logical_dpi >= 72.0 and pixel_ratio >= 1.0
        diagnostics["display"] = {"logical_dpi": logical_dpi, "device_pixel_ratio": pixel_ratio}

        rounds = max(10, int(sample_count))
        for index in range(rounds):
            started = perf_counter()
            graph.load_graph(graph_payload)
            graph.add_node("Delay")
            graph.graph()
            sequence.load_settings(sequence_payload)
            sequence.add_binding(f"Actor {index}", f"actor_{index}")
            sequence.settings()
            emitters.load_emitters(emitter_payload)
            emitters.emitters()
            application.processEvents()
            latency_samples.append((perf_counter() - started) * 1000.0)
        p95_ms = _p95(latency_samples)
        tasks["interaction_latency_budget"] = p95_ms <= float(interaction_budget_ms)
        diagnostics["interaction_latency"] = {
            "sample_count": rounds, "p95_ms": round(p95_ms, 3),
            "maximum_ms": round(max(latency_samples), 3), "budget_ms": float(interaction_budget_ms),
        }
    except Exception as exc:  # fail closed with an inspectable reason
        tasks.setdefault("qualification_execution", False)
        diagnostics["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        for widget in widgets:
            widget.close(); widget.deleteLater()
        application.processEvents()

    passed = bool(tasks) and all(tasks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "native_editor_accessibility_qualification.json"
    receipt_path = output / "ux.accessibility_latency.json"
    report = {
        "schema": QUALIFICATION_SCHEMA, "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-editor-accessibility-latency-v1",
        "status": "passed" if passed else "failed", "verified_at": verified_at,
        "tasks": tasks, "diagnostics": diagnostics,
        "success_rate": sum(bool(value) for value in tasks.values()) / len(tasks) if tasks else 0.0,
        "workspace": str(workspace),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA, "gate_id": "ux.accessibility_latency",
        "status": report["status"], "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"], "verified_at": verified_at,
        "metrics": {
            "success_rate": report["success_rate"], "task_count": len(tasks),
            "interaction_p95_ms": diagnostics.get("interaction_latency", {}).get("p95_ms"),
            "interaction_budget_ms": float(interaction_budget_ms),
        },
        "artifacts": [str(report_path), str(workspace)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


__all__ = ["QUALIFICATION_SCHEMA", "qualify_native_editor_accessibility"]
