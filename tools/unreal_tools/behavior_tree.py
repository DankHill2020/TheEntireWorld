"""Behavior Tree authoring helpers backed by AIStudioBridge."""

from __future__ import annotations

import json


def author_baseline(
    behavior_tree_path,
    blackboard_path="",
    wait_seconds=1.0,
    save=True,
):
    """
        Authors a Root to Selector to Wait Behavior Tree baseline.
    :param behavior_tree_path: Unreal Behavior Tree content path
    :param blackboard_path: optional Blackboard Data content path
    :param wait_seconds: Wait task duration
    :param save: whether to save the Behavior Tree package
    :return: JSON plugin authoring receipt
    """
    import unreal

    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    if bridge is None or not hasattr(bridge, "author_behavior_tree_baseline"):
        return json.dumps({
            "ok": False,
            "status": "plugin_update_required",
            "error": "AIStudioBridge must be rebuilt and Unreal restarted for Behavior Tree authoring.",
            "asset_path": behavior_tree_path,
        }, indent=2)
    return bridge.author_behavior_tree_baseline(
        str(behavior_tree_path),
        str(blackboard_path or ""),
        float(wait_seconds),
        bool(save),
    )


def author_wait_graph(
    behavior_tree_path,
    blackboard_path="",
    composite_type="selector",
    wait_seconds=(1.0,),
    save=True,
):
    """
        Authors a Selector or Sequence with one or more Wait task children.
    :param behavior_tree_path: Unreal Behavior Tree content path
    :param blackboard_path: optional Blackboard Data content path
    :param composite_type: selector or sequence
    :param wait_seconds: ordered Wait task durations
    :param save: whether to save the Behavior Tree package
    :return: JSON plugin authoring receipt
    """
    import unreal

    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    if bridge is None or not hasattr(bridge, "author_behavior_tree_wait_graph"):
        return json.dumps({
            "ok": False,
            "status": "plugin_update_required",
            "error": "AIStudioBridge must be rebuilt and Unreal restarted for generalized Behavior Tree authoring.",
            "asset_path": behavior_tree_path,
        }, indent=2)
    return bridge.author_behavior_tree_wait_graph(
        str(behavior_tree_path),
        str(blackboard_path or ""),
        str(composite_type or "selector"),
        [float(value) for value in list(wait_seconds or [])],
        bool(save),
    )


def author_task_graph(
    behavior_tree_path,
    blackboard_path,
    tasks,
    composite_type="sequence",
    save=True,
):
    """
        Authors a mixed Move To and Wait Behavior Tree task graph.
    :param behavior_tree_path: Unreal Behavior Tree content path
    :param blackboard_path: Blackboard Data content path used by Move To tasks
    :param tasks: ordered task specifications
    :param composite_type: selector or sequence
    :param save: whether to save the Behavior Tree package
    :return: JSON plugin authoring receipt
    """
    import unreal

    blackboard = unreal.EditorAssetLibrary.load_asset(blackboard_path)
    if blackboard is None or not isinstance(blackboard, unreal.BlackboardData):
        raise ValueError("Mixed task graphs require a valid Blackboard Data asset")
    entries = {str(entry.get_editor_property("entry_name")).casefold(): entry
               for entry in blackboard.get_editor_property("keys")}
    for task in list(tasks or []):
        if str(task.get("type") or "").casefold() not in {"move_to", "moveto"}:
            continue
        key = str(task.get("blackboard_key") or "")
        entry = entries.get(key.casefold())
        if entry is None:
            raise ValueError("Move To Blackboard key was not found: " + key)
        key_type = entry.get_editor_property("key_type")
        key_class_path = str(key_type.get_class().get_path_name()) if key_type else ""
        if key_class_path == "/Script/AIModule.BlackboardKeyType_Vector":
            continue
        base_class = key_type.get_editor_property("BaseClass") if key_class_path == "/Script/AIModule.BlackboardKeyType_Object" else None
        if base_class is None or not unreal.MathLibrary.class_is_child_of(base_class, unreal.Actor.static_class()):
            raise ValueError("Move To key " + key + " requires Vector or Object with base_class=/Script/Engine.Actor (or an Actor subclass)")
    bridge = getattr(unreal, "AIStudioBridgeLibrary", None)
    if bridge is None or not hasattr(bridge, "author_behavior_tree_task_graph"):
        return json.dumps({
            "ok": False,
            "status": "plugin_update_required",
            "error": "AIStudioBridge must be rebuilt and Unreal restarted for mixed Behavior Tree task authoring.",
            "asset_path": behavior_tree_path,
        }, indent=2)
    return bridge.author_behavior_tree_task_graph(
        str(behavior_tree_path),
        str(blackboard_path or ""),
        str(composite_type or "sequence"),
        json.dumps({"tasks": list(tasks or [])}),
        bool(save),
    )
