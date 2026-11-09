from __future__ import annotations

"""Fresh-process readback for the disposable Unreal character fixture."""

import json
import os
from pathlib import Path

import unreal


def main() -> None:
    source = Path(os.environ["TC_CHARACTER_IMPORT_REPORT"]).resolve()
    report_path = Path(os.environ["TC_CHARACTER_REOPEN_REPORT"]).resolve()
    imported = json.loads(source.read_text(encoding="utf-8"))
    rows = {}
    for name, path in imported.get("assets", {}).items():
        asset = unreal.EditorAssetLibrary.load_asset(str(path)) if path else None
        rows[name] = {
            "path": path,
            "loaded": asset is not None,
            "class": asset.get_class().get_name() if asset is not None else "",
        }
    animation = unreal.EditorAssetLibrary.load_asset(str(imported.get("assets", {}).get("animation") or ""))
    skeleton = unreal.EditorAssetLibrary.load_asset(str(imported.get("assets", {}).get("skeleton") or ""))
    skeleton_match = bool(animation is not None and skeleton is not None and animation.get_editor_property("skeleton") == skeleton)
    pose_search_runtime = {"ok": False, "status": "bridge_unavailable"}
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    database_path = str(imported.get("assets", {}).get("pose_search_database") or "")
    if bridge is not None and database_path:
        pose_search_runtime = json.loads(bridge.qualify_pose_search_decisions(database_path, []))
    report = {
        "schema": "tech_connector.unreal_character_animation_reopen.v1",
        "status": "passed" if (
            rows and all(row["loaded"] for row in rows.values()) and skeleton_match
            and bool(pose_search_runtime.get("ok"))
        ) else "failed",
        "assets": rows,
        "animation_skeleton_match": skeleton_match,
        "pose_search_runtime": pose_search_runtime,
        "engine_version": unreal.SystemLibrary.get_engine_version(),
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("TC_CHARACTER_ANIMATION_REOPEN=" + json.dumps(report, sort_keys=True))


main()
