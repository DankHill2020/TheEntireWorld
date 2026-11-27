"""Executable qualification for native graph, animation, VFX, and sequence editors.

The qualification intentionally exercises both public ``TCEditorAPI`` operations
(the prompt surface) and the corresponding Qt editor models (the user-tool
surface).  The parity receipt is emitted only when every domain can author,
validate, execute/evaluate, cook, and round-trip through its visible editor.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Callable
import uuid

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


QUALIFICATION_SCHEMA = "tech_connector.native_editor_specialized_editors_qualification.v1"


def _has_no_errors(issues: list[dict[str, Any]]) -> bool:
    return not any(str(issue.get("severity") or "").casefold() == "error" for issue in issues)


def _run_task(tasks: dict[str, bool], errors: dict[str, str], name: str, callback: Callable[[], bool]) -> None:
    try:
        tasks[name] = bool(callback())
        if not tasks[name]:
            errors[name] = "Task completed without satisfying its read-back assertions."
    except Exception as exc:  # qualification must fail closed and retain diagnostics
        tasks[name] = False
        errors[name] = f"{type(exc).__name__}: {exc}"


def qualify_native_editor_specialized_editors(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Qualify matched prompt and user workflows for four specialized editors."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    workspace = output / ".specialized_editor_qualification" / uuid.uuid4().hex
    project = workspace / "Project"
    database = AssetDatabase(project / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(project, database=database)
    tasks: dict[str, bool] = {}
    errors: dict[str, str] = {}
    authored: dict[str, str] = {}

    behavior_program = {
        "schema": "tech_connector.engine_graph_program.v1",
        "program_id": "qualification_behavior",
        "display_name": "Specialized Editor Qualification",
        "entry_event": "On Begin Play",
        "version": 1,
        "flow": ["set_ready"],
        "nodes": [{
            "node_id": "set_ready", "operation": "variable.set", "display_name": "Set Ready",
            "inputs": {
                "name": {"mode": "literal", "literal": "ready"},
                "value": {"mode": "literal", "literal": True},
            },
            "output_name": "result", "position": [0, 0], "enabled": True,
        }],
    }

    def graph_prompt_task() -> bool:
        asset = api.create_behavior("QualifiedBehavior", program=behavior_program)
        authored["graph"] = asset.asset_id
        issues = api.validate_behavior_graph(asset.asset_id)
        executed = api.execute_behavior_graph(asset.asset_id, {})
        cooked = api.cook_behavior_graph(asset.asset_id)
        variables = dict(executed.get("runtime_state", {}).get("metadata", {}).get("variables", {}))
        return _has_no_errors(issues) and executed.get("status") == "complete" and variables.get("ready") is True and cooked.path.is_file()

    def animation_prompt_task() -> bool:
        skeleton = api.create_skeleton("QualificationSkeleton", bones=[{"name": "root"}])
        idle = api.create_animation_clip("QualificationIdle", skeleton_id=skeleton.asset_id)
        run = api.create_animation_clip("QualificationRun", skeleton_id=skeleton.asset_id)
        controller = api.create_animation_controller(
            "QualificationController", skeleton_id=skeleton.asset_id,
            properties={"parameters": {"Speed": {"type": "float", "default": 0.0}}},
        )
        authored["animation"] = controller.asset_id
        api.add_animation_state(controller.asset_id, "Idle", state_id="idle", motion_asset_id=idle.asset_id)
        api.add_animation_state(controller.asset_id, "Run", state_id="run", motion_asset_id=run.asset_id)
        transition = api.add_animation_transition(
            controller.asset_id, "idle", "run",
            conditions=[{"parameter": "Speed", "operator": ">", "value": 0.1}], duration=0.15,
        )
        machine = api.get_animation_state_machine(controller.asset_id)
        cooked = api.cook_animation_asset(controller.asset_id)
        return (
            _has_no_errors(api.validate_animation_asset(controller.asset_id))
            and {row["id"] for row in machine["states"]} >= {"idle", "run"}
            and transition["transition_id"] in {row["id"] for row in machine["transitions"]}
            and cooked.path.is_file()
        )

    def effect_prompt_task() -> bool:
        effect = api.create_effect_system("QualificationEffect", preset="sparks", seed=17)
        authored["effect"] = effect.asset_id
        emitter = api.add_effect_emitter(effect.asset_id, "Prompt Authored", spawn_rate=24.0)
        module_id = emitter["modules"][0]["id"]
        renderer_id = emitter["renderers"][0]["id"]
        api.set_effect_emitter_property(effect.asset_id, emitter["id"], "capacity", 2048)
        api.set_effect_module_input(effect.asset_id, emitter["id"], module_id, "lifetime", 2.5)
        api.set_effect_renderer_property(effect.asset_id, emitter["id"], renderer_id, "blend_mode", "alpha")
        api.set_effect_user_parameter(effect.asset_id, "TimeScale", 0.5)
        readback = next(row for row in api.effect_emitters(effect.asset_id) if row["id"] == emitter["id"])
        estimate = api.estimate_effect_cost(effect.asset_id)
        cooked = api.cook_effect_system(effect.asset_id)
        return (
            _has_no_errors(api.validate_effect_system(effect.asset_id))
            and readback["capacity"] == 2048
            and readback["modules"][0]["parameters"]["lifetime"] == 2.5
            and readback["renderers"][0]["blend_mode"] == "alpha"
            and bool(estimate) and cooked.path.is_file()
        )

    def sequence_prompt_task() -> bool:
        sequence = api.create_level_sequence("QualificationSequence", duration_frames=180, fps=30)
        authored["sequence"] = sequence.asset_id
        binding = api.add_sequence_binding(sequence.asset_id, "Hero", object_id="hero")
        track = api.add_sequence_track(sequence.asset_id, "transform", "Hero Transform", binding_id=binding["id"])
        section = api.add_sequence_section(sequence.asset_id, track["id"], "Move", 0, 90)
        api.add_sequence_keys(sequence.asset_id, track["id"], section["id"], [
            {"channel_name": "location.x", "frame": 0, "value": 0.0},
            {"channel_name": "location.x", "frame": 90, "value": 900.0},
        ])
        api.transform_sequence_keys(
            sequence.asset_id, track["id"], section["id"], "location.x", frame_offset=3.0,
        )
        values = api.get_level_sequence(sequence.asset_id)
        evaluated = api.evaluate_level_sequence(sequence.asset_id, 48)
        cooked = api.cook_level_sequence(sequence.asset_id)
        channels = values["tracks"][0]["sections"][0].get("channels") or []
        return (
            _has_no_errors([vars(issue) for issue in api.validate_level_sequence(sequence.asset_id)])
            and len(values.get("bindings") or ()) == 1 and len(channels) >= 1
            and isinstance(evaluated, dict) and cooked.path.is_file()
        )

    _run_task(tasks, errors, "graph_prompt_author_validate_execute_cook", graph_prompt_task)
    _run_task(tasks, errors, "animation_prompt_author_validate_cook", animation_prompt_task)
    _run_task(tasks, errors, "vfx_prompt_author_validate_estimate_cook", effect_prompt_task)
    _run_task(tasks, errors, "sequence_prompt_author_evaluate_validate_cook", sequence_prompt_task)

    def user_tool_round_trip() -> bool:
        from PySide6.QtWidgets import QApplication
        from tech_connector.ui.game_engine.asset_specialized_editors import (
            AnimationStateMachineEditorWidget,
            AssetNodeGraphWidget,
            EffectTimelineEditorWidget,
            EmitterStackEditorWidget,
        )
        from tech_connector.ui.game_engine.sequence_editor import SequenceEditorWidget

        application = QApplication.instance() or QApplication([])
        widgets = []
        try:
            graph = AssetNodeGraphWidget("simulation", project_root=project, database=database)
            widgets.append(graph)
            graph.load_graph({
                "nodes": [
                    {"id": "source", "title": "Source", "opcode": "source", "inputs": [], "outputs": ["value:any"], "x": 0, "y": 0},
                    {"id": "sink", "title": "Sink", "opcode": "sink", "inputs": ["value:any"], "outputs": [], "x": 180, "y": 0},
                ],
                "connections": [{"source": "source", "target": "sink"}],
            })
            graph.add_node("Delay")
            graph_ok = len(graph.graph()["nodes"]) == 3 and not graph.validation_issues()

            controller_values = api.animation_properties(authored["animation"])
            animation = AnimationStateMachineEditorWidget(project, database)
            widgets.append(animation); animation.load_settings(controller_values)
            animation_roundtrip = animation.settings()
            animation_ok = not animation.validation_issues() and len(animation_roundtrip["layers"][0]["state_machine"]["states"]) >= 3

            emitters = EmitterStackEditorWidget(); widgets.append(emitters)
            emitters.load_emitters(list(api.effect_emitters(authored["effect"])))
            emitters.add_emitter("User Authored")
            emitter_values = emitters.emitters()
            emitter_ok = len(emitter_values) >= 2 and not emitters.validation_issues()

            timeline = EffectTimelineEditorWidget(); widgets.append(timeline)
            effect_values = api.effect_properties(authored["effect"])
            timeline.load_settings(effect_values)
            timeline.duration.setValue(8.0)
            timeline_ok = timeline.settings()["duration"] == 8.0 and timeline.playback_settings()["fixed_step"] is True

            sequence = SequenceEditorWidget(database); widgets.append(sequence)
            sequence.load_settings(api.get_level_sequence(authored["sequence"]))
            sequence.add_binding("User Camera", "camera_user")
            sequence.add_track("event", "User Events")
            sequence.add_section("Prompt Marker", 12, 24)
            sequence_values = sequence.settings()
            sequence_ok = (
                len(sequence_values.get("bindings") or ()) >= 2
                and any(row.get("type") == "event" for row in sequence_values.get("tracks") or ())
                and not sequence.validation_issues()
            )
            application.processEvents()
            return graph_ok and animation_ok and emitter_ok and timeline_ok and sequence_ok
        finally:
            for widget in widgets:
                widget.close(); widget.deleteLater()
            application.processEvents()

    _run_task(tasks, errors, "visible_editor_models_round_trip", user_tool_round_trip)

    contract = api.capability_contract()
    required_contract = {
        "behavior_graph_operations": {"create_behavior", "validate_behavior_graph", "execute_behavior_graph", "cook_behavior_graph"},
        "animation_operations": {"create_animation_controller", "add_animation_state", "add_animation_transition", "validate_animation_asset", "cook_animation_asset"},
        "effect_operations": {"create_effect_system", "add_effect_emitter", "set_effect_module_input", "validate_effect_system", "cook_effect_system"},
        "sequence_operations": {"create_level_sequence", "add_sequence_binding", "add_sequence_track", "add_sequence_section", "add_sequence_keys", "evaluate_level_sequence", "cook_level_sequence"},
    }
    tasks["shared_prompt_and_user_tool_contract"] = all(
        operations.issubset(set(contract.get(category) or ()))
        for category, operations in required_contract.items()
    ) and contract.get("ui_api_parity") is True
    if not tasks["shared_prompt_and_user_tool_contract"]:
        errors["shared_prompt_and_user_tool_contract"] = "The shared public operation contract is incomplete."

    passed = bool(tasks) and all(tasks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "native_editor_specialized_editors_qualification.json"
    receipt_path = output / "ux.specialized_editors.json"
    report = {
        "schema": QUALIFICATION_SCHEMA,
        "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-specialized-editor-task-parity-v1",
        "status": "passed" if passed else "failed",
        "verified_at": verified_at,
        "tasks": tasks,
        "errors": errors,
        "success_rate": sum(bool(value) for value in tasks.values()) / len(tasks),
        "authored_assets": authored,
        "workspace": str(workspace),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "ux.specialized_editors",
        "status": report["status"],
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "metrics": {"success_rate": report["success_rate"], "task_count": len(tasks), "domain_count": 4},
        "artifacts": [str(report_path), str(workspace)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


__all__ = ["QUALIFICATION_SCHEMA", "qualify_native_editor_specialized_editors"]
