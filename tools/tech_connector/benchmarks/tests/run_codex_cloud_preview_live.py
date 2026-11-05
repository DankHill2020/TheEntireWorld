"""Measure one authenticated Codex project-edit preview on disposable DCC files."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from tech_connector.services import project_edit_codex_preview_service as service
from tech_connector.services.implementation_plan_quality_service import (
    implementation_plan_approval_id,
    persist_approved_plan_candidate,
)
from tech_connector.services.project_edit_workflow_part_10 import (
    run_multi_file_project_edit_workflow,
)


def _assert_raises(error_type: type[Exception], operation: object) -> None:
    """Run one hidden failure case without relying on generated tests."""

    try:
        operation()
    except error_type:
        return
    raise AssertionError(f"Expected {error_type.__name__}")


def _hidden_checks(changes: list[dict[str, str]]) -> dict[str, bool]:
    """Execute the edited pure Python helpers against unseen boundary cases."""

    by_name = {Path(row["path"]).name: row["new_content"] for row in changes}
    blender: dict[str, object] = {}
    maya: dict[str, object] = {}
    exec(compile(by_name["mesh.py"], "mesh.py", "exec"), blender)
    exec(compile(by_name["rig.py"], "rig.py", "exec"), maya)
    segments = blender["normalized_bevel_segments"]
    joints = maya["export_joint_names"]
    assert segments(0) == 1
    assert segments(5) == 5
    assert segments(99) == 12
    _assert_raises(TypeError, lambda: segments(True))
    _assert_raises(TypeError, lambda: segments(2.0))
    assert joints([" Hip ", "Spine"]) == ["Hip", "Spine"]
    _assert_raises(ValueError, lambda: joints(["Hip", " hip "]))
    _assert_raises(ValueError, lambda: joints([" "]))
    return {"blender_segments": True, "maya_joint_names": True}


def main() -> None:
    """Write a bounded benchmark result to the requested reports subfolder."""

    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--via-runner", action="store_true")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--two-phase", action="store_true")
    args = parser.parse_args()
    output = Path(args.output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tc_cloud_live_") as folder:
        root = Path(folder)
        blender = root / "blender_tools" / "mesh.py"
        maya = root / "maya_tools" / "rig.py"
        blender.parent.mkdir(parents=True)
        maya.parent.mkdir(parents=True)
        blender.write_text(
            'def normalized_bevel_segments(value):\n'
            '    """Return a safe Blender bevel segment count."""\n'
            '    return value\n',
            encoding="utf-8",
        )
        maya.write_text(
            'def export_joint_names(names):\n'
            '    """Return Maya joint names ready for export."""\n'
            '    return names\n',
            encoding="utf-8",
        )
        original = {path: path.read_bytes() for path in (blender, maya)}
        prompt = (
            "Edit only blender_tools/mesh.py and maya_tools/rig.py. "
            "In Blender's normalized_bevel_segments(value), accept only an int "
            "that is not bool; raise TypeError otherwise; clamp to inclusive 1..12. "
            "In Maya's export_joint_names(names), return a new list of stripped "
            "names in input order; raise ValueError for any blank name or names "
            "that collide case-insensitively after stripping. Preserve both "
            "public names. Give parameters and returns type hints and keep docstrings."
        )
        manifest = [
            {"path": "blender_tools/mesh.py", "is_test": False},
            {"path": "maya_tools/rig.py", "is_test": False},
        ]
        requirements = [
            {"id": "R1", "text": "Blender segment count rejects bool and non-int, clamps 1..12"},
            {"id": "R2", "text": "Maya joint names strip, reject blanks and case-insensitive duplicates"},
        ]
        workflow = SimpleNamespace(
            root=str(root),
            manifest=manifest,
            dry_run=True,
            approved_plan_id="approved-live-fixture",
            approval_id="approved-live-fixture",
            resolved_route=SimpleNamespace(
                provider="openai", transport="account",
                cloud_active=True, model="gpt-6.1-sol",
            ),
            requirement_ledger=requirements,
            user_prompt=prompt,
            timeout=180,
            timings=[],
            implementation_plan={},
            status_callback=lambda message: print(message, flush=True),
        )
        started = time.perf_counter()
        phase_seconds: dict[str, float] = {}
        planning_timings: list[dict[str, object]] = []
        real_run = service.subprocess.run

        def captured_run(*run_args, **run_kwargs):
            completed = real_run(*run_args, **run_kwargs)
            if run_args and "--json" in run_args[0]:
                output.with_suffix(".events.jsonl").write_text(
                    completed.stdout or "", encoding="utf-8"
                )
                output.with_suffix(".stderr.txt").write_text(
                    completed.stderr or "", encoding="utf-8"
                )
            return completed

        real_preview = service.preview_project_edit_agent_response

        def captured_preview(candidate, **preview_kwargs):
            preview = real_preview(candidate, **preview_kwargs)
            output.with_suffix(".candidate.json").write_text(
                candidate, encoding="utf-8"
            )
            output.with_suffix(".preview.json").write_text(
                json.dumps({
                    "ok": preview.ok,
                    "errors": preview.errors,
                    "validation": preview.validation,
                }, indent=2, default=str), encoding="utf-8"
            )
            return preview

        with patch.object(service.subprocess, "run", side_effect=captured_run), \
             patch.object(service, "preview_project_edit_agent_response",
                          side_effect=captured_preview):
            if args.two_phase:
                old_state = os.environ.get("TECH_CONNECTOR_STATE_DIR")
                os.environ["TECH_CONNECTOR_STATE_DIR"] = str(root / "state")
                try:
                    phase_started = time.perf_counter()
                    planned = run_multi_file_project_edit_workflow(
                        prompt, project_root=str(root),
                        selected_model="openai:gpt-6.1-sol",
                        settings={"auto_select_openai_model_by_depth": False},
                        timeout=60, dry_run=True, max_attempts=1,
                        plan_only=True, original_prompt=prompt,
                        status_callback=None,
                    )
                    phase_seconds["planning"] = round(
                        time.perf_counter() - phase_started, 2
                    )
                    planning_timings = list(planned.timings)
                    result = planned
                    if planned.status == "plan_approval_required":
                        phase_started = time.perf_counter()
                        result = run_multi_file_project_edit_workflow(
                            prompt, project_root=str(root),
                            selected_model="openai:gpt-6.1-sol",
                            settings={"auto_select_openai_model_by_depth": False},
                            timeout=180, dry_run=True, max_attempts=1,
                            approved_plan_id=planned.approval_id,
                            original_prompt=prompt,
                            status_callback=workflow.status_callback,
                        )
                        phase_seconds["approved_edit"] = round(
                            time.perf_counter() - phase_started, 2
                        )
                finally:
                    if old_state is None:
                        os.environ.pop("TECH_CONNECTOR_STATE_DIR", None)
                    else:
                        os.environ["TECH_CONNECTOR_STATE_DIR"] = old_state
            elif args.plan_only:
                result = run_multi_file_project_edit_workflow(
                    prompt, project_root=str(root),
                    selected_model="openai:gpt-6.1-sol",
                    settings={"auto_select_openai_model_by_depth": False},
                    timeout=60, dry_run=True, max_attempts=1,
                    plan_only=True, original_prompt=prompt,
                    status_callback=None,
                )
            elif args.via_runner:
                plan = {"objective": prompt, "chunks": [
                    {"path": "blender_tools/mesh.py", "owner": "normalized_bevel_segments",
                     "requirements": [requirements[0]]},
                    {"path": "maya_tools/rig.py", "owner": "export_joint_names",
                     "requirements": [requirements[1]]},
                ]}
                approval_id = implementation_plan_approval_id(plan)
                old_state = os.environ.get("TECH_CONNECTOR_STATE_DIR")
                os.environ["TECH_CONNECTOR_STATE_DIR"] = str(root / "state")
                try:
                    persist_approved_plan_candidate(
                        approval_id, prompt=prompt, project_root=root,
                        implementation_plan=plan, manifest=manifest,
                        requirement_ledger=requirements, assignments=[],
                    )
                    result = run_multi_file_project_edit_workflow(
                        prompt, project_root=str(root),
                        selected_model="openai:gpt-6.1-sol",
                        settings={"auto_select_openai_model_by_depth": False},
                        timeout=180, dry_run=True, max_attempts=1,
                        approved_plan_id=approval_id, original_prompt=prompt,
                        status_callback=workflow.status_callback,
                    )
                finally:
                    if old_state is None:
                        os.environ.pop("TECH_CONNECTOR_STATE_DIR", None)
                    else:
                        os.environ["TECH_CONNECTOR_STATE_DIR"] = old_state
            else:
                result = service.try_codex_cloud_preview(workflow)
        elapsed_seconds = round(time.perf_counter() - started, 2)
        raw_changes = json.loads(result.candidate)["changes"] if result and result.candidate else []
        changed = any(path.read_bytes() != original[path] for path in original)
        evidence = {
            "model": workflow.resolved_route.model,
            "entry_point": (
                "two_phase_workflow" if args.two_phase else
                "first_time_plan" if args.plan_only else
                "workflow_runner" if args.via_runner else "codex_preview_service"
            ),
            "phase_seconds": phase_seconds,
            "planning_timings": planning_timings,
            "workflow_status": result.status if result else "no_result",
            "approval_id": result.approval_id if result else "",
            "errors": result.errors if result else [],
            "elapsed_seconds": elapsed_seconds,
            "preview_ok": bool(result and result.preview and result.preview.ok),
            "live_fixture_mutated": changed,
            "changed_paths": [row["path"] for row in raw_changes],
            "timings": result.timings if result else workflow.timings,
            "hidden_checks": {},
            "changes": raw_changes,
        }
        if raw_changes:
            try:
                evidence["hidden_checks"] = _hidden_checks(raw_changes)
            except Exception as exc:
                evidence["hidden_error"] = f"{type(exc).__name__}: {exc}"
        output.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
        print(json.dumps({
            key: value for key, value in evidence.items() if key != "changes"
        }, indent=2), flush=True)


if __name__ == "__main__":
    main()
