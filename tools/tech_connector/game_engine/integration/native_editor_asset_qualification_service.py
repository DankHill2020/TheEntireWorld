"""Executable Unreal-matched qualification for shared asset and Content Browser workflows."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any
import uuid

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


QUALIFICATION_SCHEMA = "tech_connector.native_editor_asset_qualification.v1"
_OBJ_A = "o Triangle\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n"
_OBJ_B = "o Triangle\nv 0 0 0\nv 2 0 0\nv 0 2 0\nf 1 2 3\n"


def qualify_native_editor_assets(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    scale_sample_count: int = 10_000,
) -> dict[str, Any]:
    """Run import, reimport, inspection, reference, revision, queue, and search tasks."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    workspace = output / ".asset_qualification" / uuid.uuid4().hex
    sources = workspace / "Sources"
    sources.mkdir(parents=True, exist_ok=False)
    database = AssetDatabase(workspace / "Project" / ".tech_connector" / "assets.sqlite3")
    project = workspace / "Project"
    api = TCEditorAPI(project, database=database)
    tasks: dict[str, bool] = {}

    source = sources / "qualification_mesh.obj"
    source.write_text(_OBJ_A, encoding="utf-8")
    imported = execute_native_editor_operation(
        str(project), database, "native.import_asset",
        {"source_path": str(source), "folder": "Assets/Qualification"},
    )
    asset_id = str(imported["result"]["asset_id"])
    record = database.asset(asset_id)
    original_payload = record.source_path.read_bytes()
    tasks["lossless_import_with_provenance"] = bool(
        imported["verified"] and imported["undo_available"] and record.asset_type == "tc.static_mesh"
        and original_payload == source.read_bytes()
        and str(record.metadata.get("import_source") or "") == str(source.resolve())
    )

    source.write_text(_OBJ_B, encoding="utf-8")
    reimported = execute_native_editor_operation(
        str(project), database, "native.reimport_asset", {"asset_id": asset_id},
    )
    updated = database.asset(asset_id)
    tasks["identity_preserving_reimport"] = bool(
        reimported["verified"] and updated.asset_id == asset_id
        and updated.source_path.read_bytes() == source.read_bytes()
        and updated.revision > record.revision
    )
    execute_native_editor_operation(
        str(project), database, "native.undo_last_editor_operation",
        {"undo_token": reimported["undo_token"]},
    )
    tasks["reimport_undo_restores_payload"] = database.asset(asset_id).source_path.read_bytes() == original_payload
    execute_native_editor_operation(
        str(project), database, "native.redo_last_editor_operation",
        {"undo_token": reimported["undo_token"]},
    )

    documents = api.content_browser_assets(query="type:tc.static_mesh path:Assets/Qualification")
    collection = api.save_content_browser_collection("Qualification Meshes", query="type:tc.static_mesh", kind="dynamic")
    collected = api.content_browser_assets(collection="Qualification Meshes")
    tasks["content_browser_inspect_search_and_collections"] = bool(
        len(documents) == 1 and documents[0]["asset_id"] == asset_id
        and collection["kind"] == "dynamic"
        and any(row["asset_id"] == asset_id for row in collected)
    )

    owner = api.create_asset("tc.data", "ReferenceOwner", properties={"mesh_ids": []})
    replacement_source = sources / "replacement_mesh.obj"
    replacement_source.write_text(_OBJ_A, encoding="utf-8")
    replacement_receipt = api.import_asset(replacement_source, folder="Assets/Qualification")
    replacement = database.asset(replacement_receipt.asset_id)
    api.add_asset_array_reference(owner.asset_id, "mesh_ids", asset_id)
    graph = api.asset_dependency_graph(asset_id)
    tasks["dependency_and_referencer_inspection"] = bool(
        any(
            row.get("asset_id") == owner.asset_id and row.get("relationship") == "Referencer"
            for row in graph.get("nodes") or ()
        )
        and database.dependency_edges(owner.asset_id) == ((asset_id, "property:mesh_ids"),)
    )
    plan = api.plan_asset_reference_replacement(asset_id, replacement.asset_id, owner_asset_ids=[owner.asset_id])
    replaced = execute_native_editor_operation(
        str(project), database, "native.replace_asset_references",
        {"asset_id": asset_id, "replacement_asset_id": replacement.asset_id,
         "owner_asset_ids": [owner.asset_id]},
    )["result"]
    tasks["reference_replacement_preview_and_apply"] = bool(
        plan.get("can_execute") is True and owner.asset_id in plan.get("referencers", ())
        and owner.asset_id in replaced.get("updated_assets", ())
        and database.dependency_edges(owner.asset_id) == ((replacement.asset_id, "property:mesh_ids"),)
    )

    queued_source = sources / "queued_mesh.obj"
    queued_source.write_text(_OBJ_A, encoding="utf-8")
    queued = api.queue_asset_imports([queued_source], folder="Assets/Queued")
    processed = api.process_asset_import_queue()
    tasks["recoverable_import_queue"] = bool(
        len(queued) == 1 and len(processed) == 1
        and processed[0]["status"] == "complete"
        and database.asset(str(processed[0].get("asset_id") or "")) is not None
    )
    history = api.asset_revision_history(asset_id)
    tasks["revision_history_tracks_import_lifecycle"] = bool(
        len(history) >= 2 and all(row["asset_id"] == asset_id for row in history)
        and max(int(row["payload"].get("revision") or 0) for row in history) >= 2
    )
    scale = api.qualify_content_browser(sample_count=scale_sample_count)
    tasks["large_inventory_search_budget"] = bool(
        scale["qualified"] and scale["sample_count"] == max(1_000, int(scale_sample_count))
        and scale["maximum_query_ms"] <= scale["query_budget_ms"]
    )
    contract = api.capability_contract()
    tasks["shared_prompt_and_user_tool_contract"] = all(
        operation in contract["asset_operations"] or operation in contract["content_browser_operations"]
        for operation in (
            "import_asset", "reimport_asset", "asset_dependency_graph", "asset_revision_history",
            "content_browser_assets", "queue_asset_imports",
        )
    )

    passed = bool(tasks) and all(tasks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "native_editor_asset_qualification.json"
    receipt_path = output / "ux.assets.json"
    report = {
        "schema": QUALIFICATION_SCHEMA,
        "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-editor-asset-lifecycle-v1",
        "status": "passed" if passed else "failed",
        "verified_at": verified_at,
        "tasks": tasks,
        "success_rate": sum(bool(value) for value in tasks.values()) / len(tasks),
        "performance": scale,
        "workspace": str(workspace),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "ux.assets",
        "status": report["status"],
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "metrics": {
            "success_rate": report["success_rate"], "task_count": len(tasks),
            "maximum_query_ms": scale["maximum_query_ms"],
        },
        "artifacts": [str(report_path), str(workspace)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


__all__ = ["QUALIFICATION_SCHEMA", "qualify_native_editor_assets"]
