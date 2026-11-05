"""Import a disposable skinned FBX carrier as a saved Unreal Skeleton."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import unreal


source = Path(os.environ["TC_CARRIER_FBX"]).resolve()
report = Path(os.environ["TC_CARRIER_UNREAL_RECEIPT"]).resolve()
destination = os.environ["TC_CARRIER_DESTINATION"].rstrip("/")
name = os.environ["TC_CARRIER_ASSET_NAME"]
target = destination + "/" + name
if not source.is_file() or source.suffix.lower() != ".fbx":
    raise FileNotFoundError(source)
if not destination.startswith("/Game/") or not name.isidentifier():
    raise ValueError("Carrier destination must be a new /Game package")
if report.exists() or unreal.EditorAssetLibrary.does_asset_exist(target):
    raise FileExistsError("Refusing existing carrier receipt or Unreal asset")

options = unreal.FbxImportUI()
options.set_editor_property("automated_import_should_detect_type", False)
options.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_SKELETAL_MESH)
options.set_editor_property("import_as_skeletal", True)
options.set_editor_property("import_mesh", True)
options.set_editor_property("import_animations", False)
options.set_editor_property("create_physics_asset", False)
task = unreal.AssetImportTask()
task.set_editor_property("filename", str(source))
task.set_editor_property("destination_path", destination)
task.set_editor_property("destination_name", name)
task.set_editor_property("automated", True)
task.set_editor_property("save", True)
task.set_editor_property("replace_existing", False)
task.set_editor_property("options", options)
unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])

mesh = unreal.load_asset(target)
if not isinstance(mesh, unreal.SkeletalMesh):
    raise RuntimeError("Carrier FBX did not produce a SkeletalMesh")
skeleton = mesh.get_editor_property("skeleton")
if not isinstance(skeleton, unreal.Skeleton):
    raise RuntimeError("Carrier FBX did not produce a Skeleton")
unreal.EditorAssetLibrary.save_loaded_asset(mesh)
unreal.EditorAssetLibrary.save_loaded_asset(skeleton)
proof = {
    "schema": "tech_connector.real_animation_carrier_unreal.v1",
    "ok": True,
    "unreal_version": unreal.SystemLibrary.get_engine_version(),
    "carrier_fbx": str(source),
    "carrier_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
    "skeletal_mesh": mesh.get_path_name(),
    "skeleton": skeleton.get_path_name(),
    "imported_object_paths": list(task.get_editor_property("imported_object_paths")),
}
report.parent.mkdir(parents=True, exist_ok=True)
report.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
print("TC_REAL_CARRIER_IMPORT=" + json.dumps(proof))
