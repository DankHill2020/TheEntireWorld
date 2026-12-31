from __future__ import annotations

"""Executed inside Unreal Editor to verify installed 5.8 feature surfaces."""

import json
import math
import os
from pathlib import Path
import time

import unreal


SYMBOLS = {
    "animation": ("AnimSequence", "AnimBlueprint", "AnimationAsset", "BlendSpace"),
    "ik_retarget": ("IKRigDefinition", "IKRigController", "IKRetargeter", "IKRetargeterController"),
    "motion_matching": ("PoseSearchDatabase", "PoseSearchSchema"),
    "physics": ("PhysicsAsset", "PhysicsConstraintComponent", "PhysicalMaterial"),
    "control_rig": ("ControlRigBlueprint", "ControlRigBlueprintLibrary"),
    "sequencer": ("LevelSequence", "MovieSceneSequence"),
}

ASSET_FIXTURES = {
    "control_rig": ("ControlRigBlueprint", "ControlRigBlueprintFactory", "TC_ControlRig"),
    "ik_rig": ("IKRigDefinition", "IKRigDefinitionFactory", "TC_IKRig"),
    "ik_retargeter": ("IKRetargeter", "IKRetargetFactory", "TC_IKRetargeter"),
    "physics_material": ("PhysicalMaterial", "PhysicalMaterialFactoryNew", "TC_PhysicalMaterial"),
    "sequence": ("LevelSequence", "LevelSequenceFactoryNew", "TC_LevelSequence"),
}


CONTROL_RIG_CHAINS = (
    ("root", "pelvis", "spine_01", "spine_02", "spine_03", "neck", "head"),
    ("spine_03", "clavicle_l", "upperarm_l", "lowerarm_l", "hand_l"),
    ("spine_03", "clavicle_r", "upperarm_r", "lowerarm_r", "hand_r"),
    ("pelvis", "thigh_l", "calf_l", "foot_l", "ball_l"),
    ("pelvis", "thigh_r", "calf_r", "foot_r", "ball_r"),
)


def _production_control_rig_fixture(asset) -> dict:
    """Build and execute a character-scale forward-solve graph.

    This is deliberately more demanding than an API-presence probe: every
    authored control feeds a Get Transform -> Set Transform pair, mutable units
    are chained from Begin Execution, and execution must visibly change the
    corresponding runtime bone.
    """

    library = unreal.ControlRigBlueprintLibrary
    hierarchy = library.get_hierarchy(asset)
    hierarchy_controller = library.get_hierarchy_controller(asset)
    graph = asset.get_model()
    graph_controller = asset.get_controller_by_name(graph.get_name())
    if hierarchy is None or hierarchy_controller is None or graph is None or graph_controller is None:
        raise RuntimeError("Control Rig hierarchy or forward-solve graph is unavailable.")

    bone_keys = {}
    control_keys = {}
    ordered_bones = []
    for chain_index, chain in enumerate(CONTROL_RIG_CHAINS):
        for item_index, name in enumerate(chain):
            if name in bone_keys:
                continue
            parent_name = chain[item_index - 1] if item_index else ""
            parent_key = bone_keys.get(parent_name, unreal.RigElementKey())
            transform = unreal.Transform(
                location=unreal.Vector(
                    float(chain_index * 18), float(item_index * 12), float(item_index * 3)
                )
            )
            bone_keys[name] = hierarchy_controller.add_bone(
                name, parent_key, transform, True, unreal.RigBoneType.USER, False,
            )
            ordered_bones.append(name)

    settings = unreal.RigControlSettings()
    for name in ordered_bones:
        control_keys[name] = hierarchy_controller.add_control(
            f"{name}_ctrl", unreal.RigElementKey(), settings,
            unreal.RigControlValue(), False, False,
        )

    begin_node = next(
        (node for node in graph.get_nodes() if node.get_name().startswith("RigUnit_BeginExecution")),
        None,
    )
    if begin_node is None:
        begin_node = graph_controller.add_unit_node_from_struct_path(
            "/Script/ControlRig.RigUnit_BeginExecution", "Execute",
            unreal.Vector2D(0.0, 0.0), "BeginExecution", False,
        )
    if begin_node is None:
        raise RuntimeError("Forward Solve graph could not create a Begin Execution node.")
    execution_pin = begin_node.find_pin("ExecuteContext").get_pin_path()
    graph_nodes = []
    link_count = 0
    for index, name in enumerate(ordered_bones):
        get_defaults = unreal.RigUnit_GetTransform()
        get_defaults.item = control_keys[name]
        get_defaults.space = unreal.BoneGetterSetterMode.GLOBAL_SPACE
        get_defaults.initial = False
        get_node = graph_controller.add_unit_node_with_defaults(
            get_defaults.static_struct(), get_defaults.export_text(), "Execute",
            unreal.Vector2D(260.0, float(index * 180)), f"Get_{name}", False,
        )
        set_defaults = unreal.RigUnit_SetTransform()
        set_defaults.item = bone_keys[name]
        set_defaults.space = unreal.BoneGetterSetterMode.GLOBAL_SPACE
        set_defaults.initial = False
        set_defaults.weight = 1.0
        set_defaults.propagate_to_children = True
        set_node = graph_controller.add_unit_node_with_defaults(
            set_defaults.static_struct(), set_defaults.export_text(), "Execute",
            unreal.Vector2D(650.0, float(index * 180)), f"Set_{name}", False,
        )
        if get_node is None or set_node is None:
            raise RuntimeError(f"Failed to create forward-solve nodes for {name}.")
        if not graph_controller.add_link(
            get_node.find_pin("Transform").get_pin_path(),
            set_node.find_pin("Transform").get_pin_path(), False,
        ):
            raise RuntimeError(f"Failed to connect transform graph for {name}.")
        if not graph_controller.add_link(
            execution_pin, set_node.find_pin("ExecuteContext").get_pin_path(), False,
        ):
            raise RuntimeError(f"Failed to chain mutable graph node for {name}.")
        execution_pin = set_node.find_pin("ExecuteContext").get_pin_path()
        graph_nodes.extend((get_node, set_node))
        link_count += 2

    library.recompile_vm(asset)
    generated_class_method = getattr(asset, "generated_class", None)
    generated_class = generated_class_method() if callable(generated_class_method) else None
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    qualify_execution = getattr(bridge, "qualify_control_rig_execution", None) if bridge else None
    if not callable(qualify_execution):
        raise RuntimeError("The bridge Control Rig runtime qualification helper is unavailable.")
    execution = json.loads(qualify_execution(asset.get_path_name()))
    output_error = execution.get("observable_output_error")
    if type(output_error) not in (int, float) or not math.isfinite(output_error) or output_error < 0:
        raise RuntimeError("Control Rig execution returned missing or invalid observable output error.")
    output_changed = execution.get("observable_output_changed") is True
    executed = execution.get("executed") is True
    return {
        "hierarchy": True,
        "hierarchy_controller": True,
        "bone_count": len(bone_keys),
        "control_count": len(control_keys),
        "graph_node_count": len(graph.get_nodes()),
        "authored_graph_node_count": len(graph_nodes),
        "graph_link_count": link_count,
        "generated_class": generated_class is not None,
        "vm_recompiled": True,
        "vm_executed": executed,
        "observable_output_changed": output_changed,
        "observable_output_error": float(output_error),
        "production_scale": len(bone_keys) >= 20 and len(graph_nodes) >= 40,
        "runtime_execution": execution,
        # Match AIStudioBridgeLibraryCharacterQualification.inl even for stale bridge builds.
        "passed": (execution.get("ok") is True and executed and output_changed
                   and output_error <= 0.01 and generated_class is not None),
    }


def _qualify_asset_roundtrip() -> dict:
    """Create, save and reload dependency-free editor assets in the disposable project."""

    destination = "/Game/TCQualification"
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    rows = {}
    for label, (class_name, factory_name, asset_name) in ASSET_FIXTURES.items():
        asset_path = f"{destination}/{asset_name}"
        try:
            asset_class = getattr(unreal, class_name)
            factory_class = getattr(unreal, factory_name)
            asset = unreal.EditorAssetLibrary.load_asset(asset_path)
            created = asset is None
            if created:
                asset = tools.create_asset(asset_name, destination, asset_class, factory_class())
            control_rig = {}
            if label == "control_rig" and asset is not None:
                control_rig = _production_control_rig_fixture(asset)
            saved = bool(asset is not None and unreal.EditorAssetLibrary.save_loaded_asset(asset))
            reloaded = unreal.EditorAssetLibrary.load_asset(asset_path)
            type_ok = isinstance(reloaded, asset_class)
            if control_rig and reloaded is not None:
                reloaded_graph = reloaded.get_model()
                reloaded_hierarchy = unreal.ControlRigBlueprintLibrary.get_hierarchy(reloaded)
                control_rig["reloaded_graph_node_count"] = len(reloaded_graph.get_nodes())
                control_rig["reloaded_hierarchy_key_count"] = len(reloaded_hierarchy.get_all_keys())
                control_rig["reloaded_production_graph"] = (
                    control_rig["reloaded_graph_node_count"] >= 47
                    and control_rig["reloaded_hierarchy_key_count"] >= 46
                )
            fixture_ok = saved and type_ok and (not control_rig or (
                bool(control_rig.get("passed")) and bool(control_rig.get("reloaded_production_graph"))
            ))
            rows[label] = {
                "status": "passed" if fixture_ok else "failed",
                "asset": asset_path,
                "created": created,
                "saved": saved,
                "reloaded_type": type(reloaded).__name__ if reloaded is not None else "",
                **({"control_rig": control_rig} if control_rig else {}),
            }
        except Exception as exc:
            rows[label] = {
                "status": "failed",
                "asset": asset_path,
                "error": f"{type(exc).__name__}: {exc}",
            }
    return {
        "status": "passed" if all(row["status"] == "passed" for row in rows.values()) else "failed",
        "fixtures": rows,
    }

METHODS = {
    "IKRigController": ("get_controller", "add_retarget_chain", "set_retarget_root"),
    "IKRetargeterController": ("get_controller",),
    "EditorAssetLibrary": ("load_asset", "save_asset", "does_asset_exist"),
    "AssetToolsHelpers": ("get_asset_tools",),
    "ControlRigBlueprintLibrary": (
        "recompile_vm", "request_auto_vm_recompilation", "set_preview_mesh",
        "get_hierarchy", "get_hierarchy_controller",
    ),
    "RigHierarchyController": (
        "add_bone", "add_control", "add_null", "set_parent", "set_transform",
    ),
    "ControlRig": ("initialize", "execute", "evaluate_any_thread", "request_init", "get_hierarchy"),
    "ControlRigBlueprint": ("get_controller", "get_controller_by_name", "get_model", "get_models"),
}


def main() -> None:
    started = time.perf_counter()
    report_path = Path(os.environ["TC_ANIM_PHYS_UNREAL_REPORT"]).resolve()
    groups = {}
    for group, names in SYMBOLS.items():
        rows = []
        for name in names:
            value = getattr(unreal, name, None)
            rows.append({
                "name": f"unreal.{name}",
                "available": value is not None,
                "type": type(value).__name__ if value is not None else "",
            })
        groups[group] = {
            "status": "passed" if all(row["available"] for row in rows) else "partial",
            "symbols": rows,
        }

    methods = {}
    for owner_name, names in METHODS.items():
        owner = getattr(unreal, owner_name, None)
        methods[owner_name] = {
            name: bool(owner is not None and callable(getattr(owner, name, None)))
            for name in names
        }

    asset_roundtrip = _qualify_asset_roundtrip()
    chaos_runtime = {"status": "not_available"}
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    chaos_function = getattr(bridge, "qualify_chaos_ccd_and_substepping", None) if bridge else None
    if callable(chaos_function):
        try:
            chaos_runtime = json.loads(chaos_function())
            chaos_runtime["status"] = "passed" if chaos_runtime.get("ok") is True else "failed"
        except Exception as exc:
            chaos_runtime = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}

    required_groups = ("animation", "control_rig", "ik_retarget", "motion_matching", "physics", "sequencer")
    required_methods = (
        ("IKRigController", "get_controller"),
        ("IKRetargeterController", "get_controller"),
        ("AssetToolsHelpers", "get_asset_tools"),
    )
    passed = all(groups[name]["status"] == "passed" for name in required_groups)
    passed = passed and all(methods[owner][name] for owner, name in required_methods)
    passed = passed and asset_roundtrip["status"] == "passed"
    passed = passed and chaos_runtime["status"] == "passed"
    report = {
        "schema": "tech_connector.unreal_animation_physics_api.v1",
        "status": "passed" if passed else "partial",
        "engine_version": unreal.SystemLibrary.get_engine_version(),
        "groups": groups,
        "methods": methods,
        "asset_roundtrip": asset_roundtrip,
        "chaos_runtime": chaos_runtime,
        "elapsed_ms": round((time.perf_counter() - started) * 1000.0, 3),
        "boundary": (
            "This verifies the installed editor API, enabled feature modules, Control Rig VM fixture execution, "
            "and save/reopen of dependency-free rig, IK, physics-material, and sequence assets. Skeletal animation, motion "
            "database evaluation, cook and packaged runtime require separate character fixtures."
        ),
    }
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("TC_ANIMATION_PHYSICS_API=" + json.dumps(report, sort_keys=True))


main()
