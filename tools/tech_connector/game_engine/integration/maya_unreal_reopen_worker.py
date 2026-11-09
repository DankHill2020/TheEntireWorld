"""Verify the saved Unreal asset and level in a fresh editor process."""

from __future__ import annotations

import json
import os
from pathlib import Path

import unreal


report_path = Path(os.environ["TC_QUALIFICATION_REPORT"]).resolve()
asset_path = os.environ["TC_QUALIFICATION_ASSET"]
level_path = os.environ["TC_QUALIFICATION_LEVEL"]
report: dict[str, object] = {"schema": "tech_connector.unreal_reopen_qualification.v1"}
try:
    asset = unreal.load_asset(asset_path)
    if not isinstance(asset, unreal.StaticMesh):
        raise RuntimeError(f"Fresh process could not load StaticMesh: {asset_path}")
    world = unreal.EditorLoadingAndSavingUtils.load_map(level_path)
    if world is None:
        raise RuntimeError(f"Fresh process could not load map: {level_path}")
    actors = unreal.EditorLevelLibrary.get_all_level_actors()
    matching = []
    for actor in actors:
        component = actor.get_component_by_class(unreal.StaticMeshComponent)
        if component is not None and component.get_editor_property("static_mesh") == asset:
            matching.append(actor.get_actor_label())
    report.update({
        "status": "passed" if matching else "failed",
        "asset_path": asset_path,
        "level_path": level_path,
        "lod_count": int(asset.get_num_lods()),
        "matching_actors": matching,
    })
except Exception as exc:
    report["status"] = "failed"
    report["error"] = f"{type(exc).__name__}: {exc}"
report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
if report["status"] != "passed":
    raise RuntimeError(str(report.get("error") or "Unreal reopen qualification failed"))
