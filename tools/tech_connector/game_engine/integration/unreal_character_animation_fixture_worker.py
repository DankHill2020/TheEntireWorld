from __future__ import annotations

"""Import and persist a real skeletal/animation fixture inside disposable Unreal."""

import json
import os
from pathlib import Path
import time

import unreal


def _save(asset) -> bool:
    return bool(asset is not None and unreal.EditorAssetLibrary.save_loaded_asset(asset))


def _import_skeletal_mesh(source: Path, destination: str, name: str):
    options = unreal.FbxImportUI()
    options.set_editor_property("automated_import_should_detect_type", False)
    options.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_SKELETAL_MESH)
    options.set_editor_property("import_as_skeletal", True)
    options.set_editor_property("import_mesh", True)
    options.set_editor_property("import_animations", False)
    options.set_editor_property("import_materials", False)
    options.set_editor_property("import_textures", False)
    options.set_editor_property("create_physics_asset", True)
    task = unreal.AssetImportTask()
    for key, value in {
        "filename": str(source), "destination_path": destination, "destination_name": name,
        "automated": True, "save": True, "replace_existing": False, "options": options,
    }.items():
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    assets = [unreal.EditorAssetLibrary.load_asset(str(path)) for path in task.get_editor_property("imported_object_paths")]
    mesh = next((asset for asset in assets if isinstance(asset, unreal.SkeletalMesh)), None)
    if mesh is None:
        mesh = unreal.EditorAssetLibrary.load_asset(f"{destination}/{name}")
    if not isinstance(mesh, unreal.SkeletalMesh):
        raise RuntimeError("Skeletal carrier import produced no SkeletalMesh")
    return task, mesh


def _import_animation(source: Path, skeleton, destination: str, name: str):
    options = unreal.FbxImportUI()
    options.set_editor_property("automated_import_should_detect_type", False)
    options.set_editor_property("mesh_type_to_import", unreal.FBXImportType.FBXIT_ANIMATION)
    options.set_editor_property("original_import_type", unreal.FBXImportType.FBXIT_ANIMATION)
    options.set_editor_property("import_as_skeletal", False)
    options.set_editor_property("import_mesh", False)
    options.set_editor_property("import_animations", True)
    options.set_editor_property("import_materials", False)
    options.set_editor_property("import_textures", False)
    options.set_editor_property("create_physics_asset", False)
    options.set_editor_property("skeleton", skeleton)
    task = unreal.AssetImportTask()
    for key, value in {
        "filename": str(source), "destination_path": destination, "destination_name": name,
        "automated": True, "save": True, "replace_existing": False, "options": options,
    }.items():
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    assets = [unreal.EditorAssetLibrary.load_asset(str(path)) for path in task.get_editor_property("imported_object_paths")]
    animation = next((asset for asset in assets if isinstance(asset, unreal.AnimSequence)), None)
    if animation is None:
        animation = unreal.EditorAssetLibrary.load_asset(f"{destination}/{name}")
    if not isinstance(animation, unreal.AnimSequence):
        raise RuntimeError("Animation FBX import produced no AnimSequence")
    return task, animation


def main() -> None:
    started = time.perf_counter()
    carrier = Path(os.environ["TC_CHARACTER_CARRIER_FBX"]).resolve()
    animation_source = Path(os.environ["TC_CHARACTER_ANIMATION_FBX"]).resolve()
    animation_sources = [animation_source]
    encoded_sources = os.environ.get("TC_CHARACTER_ANIMATION_FBXS", "").strip()
    if encoded_sources:
        animation_sources = [Path(value).resolve() for value in json.loads(encoded_sources)]
    report_path = Path(os.environ["TC_CHARACTER_UNREAL_REPORT"]).resolve()
    golden_receipt_path = Path(os.environ.get("TC_CHARACTER_GOLDEN_RECEIPT", "")).resolve()
    if not carrier.is_file() or not animation_source.is_file():
        raise FileNotFoundError("Character carrier or animation FBX is missing")
    destination = "/Game/TCCharacterQualification"
    tools = unreal.AssetToolsHelpers.get_asset_tools()

    mesh_task, mesh = _import_skeletal_mesh(carrier, destination, "TC_Character")
    skeleton = mesh.get_editor_property("skeleton")
    if not isinstance(skeleton, unreal.Skeleton):
        raise RuntimeError("Imported character has no Skeleton")
    physics_asset = mesh.get_editor_property("physics_asset")
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    physics_bridge_receipt = {}
    if not isinstance(physics_asset, unreal.PhysicsAsset) and bridge is not None:
        physics_bridge_receipt = json.loads(bridge.create_physics_asset(
            mesh.get_path_name(), f"{destination}/TC_Character_PhysicsAsset", True,
        ))
        physics_asset = unreal.EditorAssetLibrary.load_asset(str(physics_bridge_receipt.get("asset_path") or ""))
    imported_animations = []
    for index, source_path in enumerate(animation_sources):
        asset_name = "TC_TestAnimation" if index == 0 else f"TC_TestAnimation_{index + 1}"
        task, imported_animation = _import_animation(source_path, skeleton, destination, asset_name)
        if imported_animation.get_editor_property("skeleton") != skeleton:
            raise RuntimeError(f"Imported animation is not bound to the carrier Skeleton: {source_path}")
        imported_animations.append((task, imported_animation, source_path))
    animation_task, animation, _ = imported_animations[0]

    anim_factory = unreal.AnimBlueprintFactory()
    anim_factory.set_editor_property("target_skeleton", skeleton)
    anim_factory.set_editor_property("parent_class", unreal.AnimInstance)
    anim_blueprint = tools.create_asset("TC_AnimBlueprint", destination, unreal.AnimBlueprint, anim_factory)
    if anim_blueprint is None:
        raise RuntimeError("AnimBlueprint creation failed")
    unreal.BlueprintEditorLibrary.compile_blueprint(anim_blueprint)

    pose_search_error = ""
    try:
        if bridge is not None:
            schema_receipt = json.loads(bridge.create_pose_search_schema(
                skeleton.get_path_name(), f"{destination}/TC_PoseSearchSchema", 30,
            ))
            channel_specs = [
                (
                    "/Script/PoseSearch.PoseSearchFeatureChannel_Trajectory",
                    {"Samples": (
                        "((Offset=-0.2,Flags=160,Weight=1.0),"
                        "(Offset=0.2,Flags=160,Weight=1.0),"
                        "(Offset=0.5,Flags=160,Weight=1.0))"
                    )},
                ),
            ]
            for bone_name in ("l_ankle", "r_ankle", "l_hand", "r_hand"):
                common = {
                    "Bone": f'(BoneName="{bone_name}")',
                    "OriginBone": '(BoneName="origin")',
                    "bDefaultWithRootBone": False,
                    "Weight": 1.0,
                }
                channel_specs.append((
                    "/Script/PoseSearch.PoseSearchFeatureChannel_Position", common,
                ))
                channel_specs.append((
                    "/Script/PoseSearch.PoseSearchFeatureChannel_Velocity", common,
                ))
            channel_receipts = [
                json.loads(bridge.add_pose_search_schema_channel(
                    f"{destination}/TC_PoseSearchSchema", class_path,
                    json.dumps(settings, separators=(",", ":")),
                ))
                for class_path, settings in channel_specs
            ]
            database_receipt = json.loads(bridge.create_pose_search_database(
                f"{destination}/TC_PoseSearchSchema", f"{destination}/TC_PoseSearchDatabase",
            ))
            animation_receipts = [json.loads(bridge.add_pose_search_animation(
                f"{destination}/TC_PoseSearchDatabase", imported_animation.get_path_name(),
            )) for _, imported_animation, _ in imported_animations]
            if not all(row.get("ok") for row in (schema_receipt, *channel_receipts, database_receipt, *animation_receipts)):
                raise RuntimeError(
                    f"Bridge Pose Search setup failed: {schema_receipt}, {channel_receipts}, "
                    f"{database_receipt}, {animation_receipts}"
                )
            pose_schema = unreal.EditorAssetLibrary.load_asset(f"{destination}/TC_PoseSearchSchema")
            pose_database = unreal.EditorAssetLibrary.load_asset(f"{destination}/TC_PoseSearchDatabase")
        else:
            pose_schema = tools.create_asset(
                "TC_PoseSearchSchema", destination, unreal.PoseSearchSchema, unreal.PoseSearchSchemaFactory(),
            )
            if pose_schema is None:
                raise RuntimeError("Pose Search schema creation failed; Tech Connector Bridge is unavailable")
            role = unreal.PoseSearchRoledSkeleton(); role.set_editor_property("skeleton", skeleton); role.set_editor_property("role", unreal.Name("Default"))
            pose_schema.set_editor_property("skeletons", [role])
            pose_database = tools.create_asset(
                "TC_PoseSearchDatabase", destination, unreal.PoseSearchDatabase, unreal.PoseSearchDatabaseFactory(),
            )
            if pose_database is None:
                raise RuntimeError("Pose Search database creation failed")
            pose_database.set_editor_property("schema", pose_schema)
    except Exception as exc:
        pose_schema = None; pose_database = None
        pose_search_error = f"{type(exc).__name__}: {exc}"

    ik_rig = tools.create_asset("TC_CharacterIKRig", destination, unreal.IKRigDefinition, unreal.IKRigDefinitionFactory())
    ik_configured = False
    ik_error = ""
    try:
        controller = unreal.IKRigController.get_controller(ik_rig)
        controller.set_skeletal_mesh(mesh)
        controller.set_retarget_root("origin")
        ik_configured = True
    except Exception as exc:
        ik_error = f"{type(exc).__name__}: {exc}"

    named_assets = {
        "skeletal_mesh": mesh, "skeleton": skeleton, "physics_asset": physics_asset,
        "animation": animation, "animation_blueprint": anim_blueprint,
        "pose_search_schema": pose_schema, "pose_search_database": pose_database, "ik_rig": ik_rig,
    }
    for index, (_, imported_animation, _) in enumerate(imported_animations[1:], start=2):
        named_assets[f"animation_{index}"] = imported_animation
    named_assets = {name: asset for name, asset in named_assets.items() if asset is not None}
    saved = {name: _save(asset) for name, asset in named_assets.items()}
    paths = {name: asset.get_path_name() if asset is not None else "" for name, asset in named_assets.items()}
    reloaded = {
        name: bool(path and unreal.EditorAssetLibrary.load_asset(path) is not None)
        for name, path in paths.items()
    }
    golden_pose_samples = []
    golden_bones = []
    if bridge is not None and golden_receipt_path.is_file():
        golden_receipt = json.loads(golden_receipt_path.read_text(encoding="utf-8"))
        animation_golden = dict(golden_receipt.get("animation") or {})
        golden_bones = [str(name) for name in animation_golden.get("golden_bones") or () if str(name)]
        for source_sample in animation_golden.get("golden_pose_samples") or ():
            fraction = float(source_sample.get("normalized_time", 0.0) or 0.0)
            golden_pose_samples.append(json.loads(
                bridge.sample_animation_pose(paths["animation"], fraction, golden_bones, True)
            ))
    checks = {
        "skeletal_import": isinstance(mesh, unreal.SkeletalMesh),
        "skeleton": isinstance(skeleton, unreal.Skeleton),
        "physics_asset": isinstance(physics_asset, unreal.PhysicsAsset),
        "animation_import": isinstance(animation, unreal.AnimSequence),
        "animation_skeleton_match": animation.get_editor_property("skeleton") == skeleton,
        "animation_blueprint": isinstance(anim_blueprint, unreal.AnimBlueprint),
        "pose_search_schema": isinstance(pose_schema, unreal.PoseSearchSchema),
        "pose_search_database": isinstance(pose_database, unreal.PoseSearchDatabase),
        "ik_rig": isinstance(ik_rig, unreal.IKRigDefinition),
        "saved": all(saved.values()),
        "reloaded": all(reloaded.values()),
        "golden_pose_samples": bool(golden_pose_samples) and all(
            bool(sample.get("ok")) and int(sample.get("sampled_bone_count", 0) or 0) == len(golden_bones)
            for sample in golden_pose_samples
        ),
    }
    report = {
        "schema": "tech_connector.unreal_character_animation_fixture.v1",
        "status": "passed" if all(checks.values()) else "failed",
        "engine_version": unreal.SystemLibrary.get_engine_version(),
        "checks": checks, "assets": paths, "saved": saved, "reloaded": reloaded,
        "ik_configured": ik_configured, "ik_configuration_error": ik_error,
        "pose_search_error": pose_search_error,
        "bridge_available": bridge is not None,
        "golden_pose_samples": golden_pose_samples,
        "motion_database_animation_count": len(imported_animations),
        "motion_database_animation_sources": [str(source) for _, _, source in imported_animations],
        "physics_bridge_receipt": physics_bridge_receipt,
        "mesh_imported_objects": list(mesh_task.get_editor_property("imported_object_paths")),
        "animation_imported_objects": list(animation_task.get_editor_property("imported_object_paths")),
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("TC_CHARACTER_ANIMATION_FIXTURE=" + json.dumps(report, sort_keys=True))


main()
