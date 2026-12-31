"""Disposable Maya skeletal proxy used for transfer and parity validation."""

from __future__ import annotations

from typing import Any


def create_rigged_proxy(
    name_prefix: str = "AIStudio_Proxy",
    start_frame: int = 1,
    end_frame: int = 24,
    travel_distance: float = 100.0,
) -> dict[str, Any]:
    import maya.cmds as cmds
    import math

    start, end = int(start_frame), int(end_frame)
    travel = float(travel_distance)
    if end < start or not math.isfinite(travel):
        raise ValueError("Choose an ordered frame range and a finite travel distance before creating content.")

    prefix = str(name_prefix or "AIStudio_Proxy")
    import re
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_:]*", prefix):
        raise ValueError("Choose a valid Maya node-name prefix before building the proxy.")
    existing = cmds.ls(prefix + "_*") or []
    if existing:
        raise RuntimeError("Proxy prefix is already in use; choose a new prefix before creating content: " + prefix)
    mesh = cmds.polyCube(name=f"{prefix}_Mesh", width=10.0, height=20.0, depth=10.0)[0]
    cmds.select(clear=True)
    root = cmds.joint(name=f"{prefix}_Root", position=(0.0, -10.0, 0.0))
    tip = cmds.joint(name=f"{prefix}_Tip", position=(0.0, 10.0, 0.0))
    cmds.select(clear=True)
    # Include the semantic body chains expected by the Blender control-rig
    # builder. Root and Tip remain the two skin influences used by older
    # transfer checks, while these joints make the proxy a useful rig test.
    body_joints = []
    def body_joint(label: str, position: tuple[float, float, float], parent: str) -> str:
        cmds.select(parent, replace=True)
        joint = cmds.joint(name=f"{prefix}_{label}", position=position)
        body_joints.append(joint)
        return joint

    hips = body_joint("Hips", (0.0, -5.0, 0.0), root)
    spine = body_joint("Spine", (0.0, 5.0, 0.0), hips)
    neck = body_joint("Neck", (0.0, 15.0, 0.0), spine)
    body_joint("Head", (0.0, 20.0, 0.0), neck)
    for side, sign in (("Left", -1.0), ("Right", 1.0)):
        arm = body_joint(f"{side}Arm", (8.0 * sign, 12.0, 0.0), spine)
        forearm = body_joint(f"{side}ForeArm", (18.0 * sign, 12.0, 0.0), arm)
        body_joint(f"{side}Hand", (25.0 * sign, 12.0, 0.0), forearm)
        thigh = body_joint(f"{side}UpLeg", (5.0 * sign, -10.0, 0.0), hips)
        calf = body_joint(f"{side}Leg", (5.0 * sign, -22.0, 0.0), thigh)
        body_joint(f"{side}Foot", (5.0 * sign, -34.0, 5.0), calf)
    cmds.select(clear=True)
    skin = cmds.skinCluster(
        [root, tip], mesh, name=f"{prefix}_Skin", toSelectedBones=True,
        maximumInfluences=8, obeyMaxInfluences=True,
    )[0]
    material = cmds.shadingNode("lambert", asShader=True, name=f"{prefix}_Material")
    shading_group = cmds.sets(
        renderable=True, noSurfaceShader=True, empty=True, name=f"{prefix}_MaterialSG",
    )
    cmds.connectAttr(material + ".outColor", shading_group + ".surfaceShader", force=True)
    cmds.setAttr(material + ".color", 0.2, 0.5, 0.8, type="double3")
    cmds.sets(mesh, edit=True, forceElement=shading_group)
    cmds.setKeyframe(root, attribute="translateX", time=start, value=0.0)
    cmds.setKeyframe(root, attribute="translateX", time=end, value=travel)
    cmds.setKeyframe(tip, attribute="rotateZ", time=start, value=-20.0)
    cmds.setKeyframe(tip, attribute="rotateZ", time=end, value=20.0)
    cmds.playbackOptions(minTime=start, maxTime=end, animationStartTime=start, animationEndTime=end)
    return {
        "ok": True,
        "maya_scene": True,
        "mesh": mesh,
        "root_joint": root,
        "joints": [root, tip, *body_joints],
        "frame_range": [start, end],
        "selection": [root, mesh],
        "skin_cluster": skin,
        "start_frame": start,
        "end_frame": end,
        "maximum_influences": 8,
        "material": material,
        "shading_group": shading_group,
    }


def inspect_rigged_proxy(
    name_prefix: str = "AIStudio_Proxy",
    start_frame: int = 1,
    end_frame: int = 24,
) -> dict[str, Any]:
    import maya.cmds as cmds

    prefix = str(name_prefix or "AIStudio_Proxy")
    mesh = f"{prefix}_Mesh"
    root = f"{prefix}_Root"
    tip = f"{prefix}_Tip"
    required = [mesh, root, tip]
    existing = {name: bool(cmds.objExists(name)) for name in required}
    parents = cmds.listRelatives(tip, parent=True, fullPath=False) or [] if existing[tip] else []
    hierarchy_ok = all(existing.values()) and root in parents
    history = cmds.listHistory(mesh) or [] if existing[mesh] else []
    clusters = cmds.ls(history, type="skinCluster") or []
    cluster = clusters[0] if clusters else ""
    influences = cmds.skinCluster(cluster, query=True, influence=True) or [] if cluster else []
    maximum = int(cmds.getAttr(cluster + ".maxInfluences")) if cluster else 0
    vertex_count = int(cmds.polyEvaluate(mesh, vertex=True)) if existing[mesh] else 0
    normalized = bool(cluster and vertex_count > 0)
    for index in range(vertex_count):
        values = cmds.skinPercent(cluster, f"{mesh}.vtx[{index}]", query=True, value=True) or []
        if not values or abs(sum(float(value) for value in values) - 1.0) > 1e-4:
            normalized = False
            break
    skin_ok = bool(cluster and 0 < len(influences) <= 8 and maximum <= 8 and normalized)
    keys = sorted(set(float(value) for value in (cmds.keyframe([root, tip], query=True, timeChange=True) or [])))
    start, end = int(start_frame), max(int(start_frame), int(end_frame))
    animation_ok = bool(keys and keys[0] <= start and keys[-1] >= end)
    shapes = cmds.listRelatives(mesh, shapes=True, fullPath=True) or [] if existing[mesh] else []
    shading_groups = []
    for shape in shapes:
        for value in cmds.listConnections(shape, type="shadingEngine") or []:
            if value not in shading_groups:
                shading_groups.append(value)
    material_ok = any(value not in {"initialShadingGroup", "initialParticleSE"} for value in shading_groups)
    return {
        "ok": True,
        "mesh": mesh,
        "joints": [root, tip],
        "skin_cluster": cluster,
        "influences": [str(value) for value in influences],
        "maximum_influences": maximum,
        "normalized_vertex_count": vertex_count if normalized else 0,
        "key_times": keys,
        "animation_start_frame": keys[0] if keys else None,
        "animation_end_frame": keys[-1] if keys else None,
        "root_motion_end": float(cmds.getAttr(root + ".translateX", time=end)) if existing[root] else None,
        "shading_groups": shading_groups,
        "parity_checks": {
            "joint hierarchy": hierarchy_ok,
            "skin influence count and normalization": skin_ok,
            "animation frame range": animation_ok,
            "material assignments": material_ok,
        },
    }


__all__ = ["create_rigged_proxy", "inspect_rigged_proxy"]
