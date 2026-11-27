"""Executable Unreal-matched qualification for native viewport authoring."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
import uuid

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_operation_service import (
    execute_native_editor_operation,
    native_editor_operation_from_text,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_05 import (
    ThreeDMeshPainterViewportMixin05,
)


QUALIFICATION_SCHEMA = "tech_connector.native_editor_viewport_qualification.v1"


class _HeadlessViewport(ThreeDMeshPainterViewportMixin05):
    """Exercise the real viewport editing mixin without constructing a Qt window."""

    def __init__(self, entities: list[dict[str, Any]], selected_ids: tuple[str, ...]) -> None:
        self._runtime_world_state = {"entities": entities}
        self.mesh = SimpleNamespace(scene_proxy_objects=[])
        for entity in entities:
            self.mesh.scene_proxy_objects.append({
                "provider_id": "tech_connector",
                "entity_id": str(entity["entity_id"]),
                "native_id": str(entity["entity_id"]),
                "name": str(entity.get("name") or "Actor"),
                "center": tuple(entity.get("transform", {}).get("position") or (0.0, 0.0, 0.0)),
                "local_transform": {
                    "translation": list(entity.get("transform", {}).get("position") or (0.0, 0.0, 0.0)),
                    "rotation": list(entity.get("transform", {}).get("rotation") or (0.0, 0.0, 0.0)),
                    "scale": list(entity.get("transform", {}).get("scale") or (1.0, 1.0, 1.0)),
                },
            })
        self._selected_ids = set(selected_ids)
        self._transform_snap_settings: dict[str, Any] = {}

    def selected_level_actor_proxies(self):
        return [row for row in self.mesh.scene_proxy_objects if row["entity_id"] in self._selected_ids]

    def _push_level_actor_undo(self, _label: str) -> None:
        return None

    def _offset_proxy_preview(self, proxy, delta) -> None:
        center = tuple(proxy.get("center") or (0.0, 0.0, 0.0))
        proxy["center"] = tuple(float(center[index]) + float(delta[index]) for index in range(3))

    def _finish_level_actor_edit(self, _label: str) -> None:
        return None


def qualify_native_editor_viewport(
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Run saved-level prompt operations and the real viewport interaction layer."""

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    workspace = output / ".viewport_qualification" / uuid.uuid4().hex
    workspace.mkdir(parents=True, exist_ok=False)
    database = AssetDatabase(workspace / ".tech_connector" / "assets.sqlite3")
    api = TCEditorAPI(workspace, database=database)
    level = api.create_asset("tc.level", "ViewportQualification")
    tasks: dict[str, bool] = {}

    first = execute_native_editor_operation(
        str(workspace), database, "native.create_level_actor",
        {"level_asset_id": level.asset_id, "actor_type": "point_light", "name": "Key",
         "location": [13.0, 24.0, 38.0], "placement_snap": 10.0},
    )
    first_id = str(first["result"]["actor_ids"][0])
    first_actor = first["result"]["actor"]
    tasks["prompt_actor_placement_and_grid_snap"] = bool(
        first["verified"] and first["undo_available"]
        and first_actor["transform"]["position"] == [10.0, 20.0, 40.0]
        and first_actor.get("light", {}).get("type") == "point"
    )
    second_id = str(api.create_level_actor(
        level.asset_id, "camera", name="ShotCamera", location=[3.0, 7.0, 0.0],
        select_created=False,
    )["actor_ids"][0])
    selection = api.set_selected_level_actors(level.asset_id, [first_id, second_id])
    tasks["exact_multi_selection"] = bool(
        selection["changed_count"] == 2
        and {row["entity_id"] for row in api.selected_level_actors(level.asset_id)} == {first_id, second_id}
    )

    transform = execute_native_editor_operation(
        str(workspace), database, "native.transform_level_actors",
        {"level_asset_id": level.asset_id, "actor_ids": [first_id, second_id],
         "translation": [6.0, 6.0, 0.0], "rotation": [12.0, 0.0, 0.0],
         "scale_multiplier": [1.13, 1.0, 1.0], "translation_snap": 10.0,
         "rotation_snap": 15.0, "scale_snap": 0.25, "snap_mode": "increment"},
    )
    transformed = {row["entity_id"]: row for row in api.level_actors(level.asset_id)}
    tasks["prompt_snapped_multi_transform"] = bool(
        transform["result"]["changed_count"] == 2
        and transformed[first_id]["transform"]["position"] == [20.0, 30.0, 40.0]
        and transformed[first_id]["transform"]["rotation"] == [15.0, 0.0, 0.0]
        and transformed[first_id]["transform"]["scale"] == [1.25, 1.0, 1.0]
    )
    execute_native_editor_operation(
        str(workspace), database, "native.undo_last_editor_operation",
        {"undo_token": transform["undo_token"]},
    )
    restored = {row["entity_id"]: row for row in api.level_actors(level.asset_id)}
    tasks["saved_level_transform_undo"] = bool(
        restored[first_id]["transform"]["position"] == [10.0, 20.0, 40.0]
        and restored[second_id]["transform"]["position"] == [3.0, 7.0, 0.0]
    )
    execute_native_editor_operation(
        str(workspace), database, "native.redo_last_editor_operation",
        {"undo_token": transform["undo_token"]},
    )

    viewport = _HeadlessViewport(list(transformed.values()), (first_id, second_id))
    configured = viewport.configure_transform_snapping(
        translation=10.0, rotation=15.0, scale=0.25, enabled=True, target="increment",
    )
    changed = viewport.transform_selected_level_actors(
        translation=(6.0, 6.0, 0.0), rotation=(12.0, 0.0, 0.0),
        scale_multiplier=(1.13, 1.0, 1.0),
    )
    viewport_by_id = {row["entity_id"]: row for row in viewport._runtime_world_state["entities"]}
    tasks["user_tool_snapping_matches_prompt_backend"] = bool(
        configured["enabled"] and changed == 2
        and viewport_by_id[first_id]["transform"]["position"] == [30.0, 40.0, 40.0]
        and viewport_by_id[first_id]["transform"]["rotation"] == [30.0, 0.0, 0.0]
        and viewport_by_id[first_id]["transform"]["scale"] == [1.5, 1.0, 1.0]
    )

    api.set_level_actor_lock(level.asset_id, [first_id], True)
    locked_transform = api.transform_level_actors(level.asset_id, [first_id, second_id], translation=[10.0, 0.0, 0.0])
    locked_by_id = {row["entity_id"]: row for row in api.level_actors(level.asset_id)}
    tasks["locked_actor_edit_protection"] = bool(
        locked_transform["changed_count"] == 1
        and locked_by_id[first_id]["transform"]["position"] == [20.0, 30.0, 40.0]
        and locked_by_id[second_id]["transform"]["position"] == [23.0, 17.0, 0.0]
    )
    isolated = api.isolate_level_actors(level.asset_id, [second_id])
    isolation = {row["entity_id"]: row for row in api.level_actors(level.asset_id)}
    shown = api.show_all_level_actors(level.asset_id)
    tasks["visibility_isolation_and_restore"] = bool(
        isolated["changed_count"] == 1
        and isolation[first_id]["visible"] is False and isolation[second_id]["visible"] is True
        and shown["changed_count"] == 2
        and all(row.get("visible") is True for row in api.level_actors(level.asset_id))
    )

    duplicated = api.duplicate_level_actors(level.asset_id, [second_id])
    duplicate_id = str(duplicated["actor_ids"][0])
    deleted = api.delete_level_actors(level.asset_id, [duplicate_id])
    tasks["duplicate_delete_identity_safety"] = bool(
        duplicated["changed_count"] == 1 and deleted["changed_count"] == 1
        and duplicate_id not in {row["entity_id"] for row in api.level_actors(level.asset_id)}
    )
    tasks["natural_language_operation_resolution"] = (
        native_editor_operation_from_text("place a point light actor here") == "native.create_level_actor"
        and native_editor_operation_from_text("move and rotate the selected actors") == "native.transform_level_actors"
        and native_editor_operation_from_text("select these actors") == "native.set_selected_level_actors"
    )
    contract = api.capability_contract()["level_actor_operations"]
    tasks["shared_public_capability_contract"] = all(
        operation in contract
        for operation in ("create_level_actor", "transform_level_actors", "set_selected_level_actors")
    )

    passed = bool(tasks) and all(tasks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "native_editor_viewport_qualification.json"
    receipt_path = output / "ux.viewport.json"
    report = {
        "schema": QUALIFICATION_SCHEMA,
        "unreal_reference": str(unreal_reference),
        "benchmark_id": "unreal-editor-viewport-authoring-v1",
        "status": "passed" if passed else "failed",
        "verified_at": verified_at,
        "tasks": tasks,
        "success_rate": sum(bool(value) for value in tasks.values()) / len(tasks),
        "workspace": str(workspace),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "ux.viewport",
        "status": report["status"],
        "unreal_reference": str(unreal_reference),
        "benchmark_id": report["benchmark_id"],
        "verified_at": verified_at,
        "metrics": {"success_rate": report["success_rate"], "task_count": len(tasks)},
        "artifacts": [str(report_path), str(workspace)],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {**report, "report_path": str(report_path), "receipt": receipt, "receipt_path": str(receipt_path)}


__all__ = ["QUALIFICATION_SCHEMA", "qualify_native_editor_viewport"]
