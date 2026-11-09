"""Import the Maya qualification FBX into an isolated Unreal project."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

import unreal


tools_root = Path(os.environ["TC_TOOLS_ROOT"]).resolve()
sys.path.insert(0, str(tools_root))

from unreal_tools.asset_transfer_adapter import import_fbx_verified, registry_readback


report_path = Path(os.environ["TC_QUALIFICATION_REPORT"]).resolve()
source_fbx = Path(os.environ["TC_QUALIFICATION_FBX"]).resolve()
report: dict[str, object] = {"schema": "tech_connector.unreal_import_qualification.v1"}
try:
    imported = import_fbx_verified(
        str(source_fbx),
        "/Game/TCQualification",
        subject="static_mesh",
        replace_existing=False,
        save=True,
    )
    readback = registry_readback(imported["imported_paths"])
    asset = unreal.load_asset(imported["asset_path"])
    if not isinstance(asset, unreal.StaticMesh):
        raise RuntimeError("Imported asset is not a StaticMesh")
    level_path = "/Game/TCQualification/QualificationMap"
    if not unreal.EditorLevelLibrary.new_level(level_path):
        raise RuntimeError("Unreal could not create the qualification map")
    actor = unreal.EditorLevelLibrary.spawn_actor_from_object(asset, unreal.Vector(0.0, 0.0, 0.0))
    if actor is None:
        raise RuntimeError("Unreal could not spawn the imported StaticMesh")
    actor.set_actor_label("TC_MayaRoundTrip")
    if not unreal.EditorLevelLibrary.save_current_level():
        raise RuntimeError("Unreal could not save the qualification map")
    report.update({
        "status": "passed" if readback["ok"] else "failed",
        "import": imported,
        "registry": readback,
        "asset_path": imported["asset_path"],
        "level_path": level_path,
        "lod_count": int(asset.get_num_lods()),
    })
except Exception as exc:
    report["status"] = "failed"
    report["error"] = f"{type(exc).__name__}: {exc}"
report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
if report["status"] != "passed":
    raise RuntimeError(str(report.get("error") or "Unreal import qualification failed"))
