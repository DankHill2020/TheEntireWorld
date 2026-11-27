"""Executable Unreal-matched qualification for native editor undo and recovery."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import (
    execute_native_editor_operation,
)
from tech_connector.game_engine.integration.native_editor_undo_service import (
    NativeEditorUndoJournal,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.services.prompt.prompt_dispatch_service import PromptDispatchService
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


QUALIFICATION_SCHEMA = "tech_connector.native_editor_undo_qualification.v1"


def qualify_native_editor_undo_recovery(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Execute restart, transaction, rollback, redo, and tab-lock tasks."""

    output = Path(output_directory).expanduser().resolve()
    workspace = output / "workspace"
    output.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    database = AssetDatabase(workspace / ".tech_connector" / "assets.sqlite3")
    tasks: dict[str, bool] = {}

    created = execute_native_editor_operation(
        str(workspace),
        database,
        "native.create_material",
        {"name": "M_UndoQualification", "preset": "unlit"},
    )
    created_id = str(created["affected_asset_id"])
    token = str(created["undo_token"])
    reopened = AssetDatabase(workspace / ".tech_connector" / "assets.sqlite3")
    undone = execute_native_editor_operation(
        str(workspace), reopened, "native.undo_last_editor_operation",
        {"undo_token": token},
    )
    tasks["restart_persistent_undo"] = (
        undone["result"]["status"] == "undone"
        and reopened.asset(created_id) is None
    )
    redone = execute_native_editor_operation(
        str(workspace), reopened, "native.redo_last_editor_operation",
        {"undo_token": token},
    )
    tasks["restart_persistent_redo"] = (
        redone["result"]["status"] == "redone"
        and reopened.asset(created_id) is not None
    )

    record = reopened.asset(created_id)
    before = record.source_path.read_bytes()
    modified = execute_native_editor_operation(
        str(workspace), reopened, "native.apply_material_preset",
        {"asset_id": created_id, "preset": "default_lit"},
    )
    changed = record.source_path.read_bytes()
    execute_native_editor_operation(
        str(workspace), reopened, "native.undo_last_editor_operation",
        {"undo_token": modified["undo_token"]},
    )
    restored = record.source_path.read_bytes()
    execute_native_editor_operation(
        str(workspace), reopened, "native.redo_last_editor_operation",
        {"undo_token": modified["undo_token"]},
    )
    tasks["modified_asset_round_trip"] = (
        before != changed and restored == before and record.source_path.read_bytes() == changed
    )

    sequence_prompt = (
        'In our engine run {"operations":['
        '{"operation":"native.create_material","kwargs":{"name":"M_GroupUndo"}},'
        '{"operation":"native.validate_material","kwargs":{}}]}'
    )
    sequence_decision = classify_prompt_route(
        sequence_prompt, project_roots=[str(workspace)]
    ).to_dict()
    sequence_decision["approved"] = True
    sequence = PromptDispatchService().dispatch(
        sequence_decision,
        RequestContext(
            text=sequence_prompt,
            project_roots=(str(workspace),),
            extras={"asset_database": reopened},
        ),
        lambda _event: None,
    )
    sequence_id = str(sequence.metadata.get("affected_asset_id") or "")
    sequence_token = str(sequence.metadata.get("undo_token") or "")
    execute_native_editor_operation(
        str(workspace), reopened, "native.undo_last_editor_operation",
        {"undo_token": sequence_token},
    )
    tasks["grouped_sequence_single_undo"] = bool(
        sequence_id and sequence_token and reopened.asset(sequence_id) is None
    )

    api = TCEditorAPI(workspace, database=reopened)
    first = api.create_material("M_LockedFirst")
    second = api.create_material("M_LockedSecond")
    first_path = reopened.asset(first.asset_id).source_path
    second_path = reopened.asset(second.asset_id).source_path
    first_before = first_path.read_bytes()
    second_before = second_path.read_bytes()
    tab_prompt = (
        'In our engine, run native.apply_material_preset with '
        '{"preset":"unlit"}'
    )
    tab_decision = classify_prompt_route(
        tab_prompt, project_roots=[str(workspace)]
    )
    dispatcher = PromptDispatchService()
    pending = dispatcher.dispatch(
        tab_decision.to_dict(),
        RequestContext(
            text=tab_prompt,
            project_roots=(str(workspace),),
            extras={
                "asset_database": reopened,
                "active_native_asset_id": first.asset_id,
            },
        ),
        lambda _event: None,
    )
    locked = dict(pending.metadata["route_decision"])
    locked["approved"] = True
    dispatcher.dispatch(
        locked,
        RequestContext(
            text=tab_prompt,
            project_roots=(str(workspace),),
            extras={
                "asset_database": reopened,
                "active_native_asset_id": second.asset_id,
            },
        ),
        lambda _event: None,
    )
    tasks["active_tab_target_lock"] = (
        first_path.read_bytes() != first_before
        and second_path.read_bytes() == second_before
    )

    journal = NativeEditorUndoJournal(workspace, reopened)
    latest_before_failure = journal.latest()
    try:
        execute_native_editor_operation(
            str(workspace),
            reopened,
            "native.apply_material_preset",
            {"asset_id": first.asset_id, "preset": "not_a_real_preset"},
        )
    except (KeyError, ValueError):
        pass
    latest_after_failure = journal.latest()
    tasks["failed_edit_does_not_commit_checkpoint"] = bool(
        latest_before_failure
        and latest_after_failure
        and latest_before_failure["token"] == latest_after_failure["token"]
    )
    tasks["atomic_checkpoint_manifests"] = all(
        not path.name.endswith(".tmp")
        for path in journal.root.rglob("*")
        if path.is_file()
    )

    passed = bool(tasks) and all(tasks.values())
    report_path = output / "native_editor_undo_qualification.json"
    receipt_path = output / "ux.undo_recovery.json"
    report = {
        "schema": QUALIFICATION_SCHEMA,
        "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-editor-transaction-recovery-v1",
        "status": "passed" if passed else "failed",
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "tasks": tasks,
        "success_rate": (
            sum(bool(value) for value in tasks.values()) / len(tasks) if tasks else 0.0
        ),
        "workspace": str(workspace),
    }
    report_path.write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "ux.undo_recovery",
        "status": "passed" if passed else "failed",
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": report["verified_at"],
        "metrics": {
            "success_rate": report["success_rate"],
            "task_count": len(tasks),
        },
        "artifacts": [str(report_path), str(journal.root)],
    }
    receipt_path.write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {**report, "report_path": str(report_path), "receipt": receipt,
            "receipt_path": str(receipt_path)}


__all__ = ["QUALIFICATION_SCHEMA", "qualify_native_editor_undo_recovery"]
