"""Discover module controls and cleanup nodes, and persist the module records."""

from __future__ import annotations

import json
import re

import maya.cmds as cmds

from maya_tools.Rigging.create_rig_core import MODULE_STORE_NODE
from maya_tools.Rigging.limb_cleanup import (
    _base_from_joint,
    _pad_for_ctrl,
    _short_node_name,
    _unique_existing_nodes,
)


def _controls_from_joint_controls(joints):
    """
        Controls from joint controls.
    :param joints: list of joints
    :return: result
    """
    controls = []
    for joint in joints or []:
        base = _base_from_joint(joint)
        if not base:
            continue
        controls.extend([f"{base}_ctrl", f"{base}_fk_ctrl", f"{base}_ik_ctrl"])
    return controls


def _is_rfl_pivot_joint(node):
    """
        Is rfl pivot joint.
    :param node: node
    :return: result
    """
    short = _short_node_name(node)
    leaf = short.rsplit(":", 1)[-1]
    if not leaf.lower().endswith("_rfl"):
        return False
    # Missing/stale metadata names still need to be treated as protected RFL
    # candidates. For live nodes, verify the type without replacing the exact
    # DAG path with a potentially ambiguous short name.
    matches = cmds.ls(node, long=True) or []
    if not matches:
        return True
    return any(cmds.nodeType(match) == "joint" for match in matches)


def _rfl_pivot_joints(side=None):
    """
        Rfl pivot joints.
    :param side: side
    :return: result
    """
    requested_side = str(side or "").lower()
    pivots = []
    for joint in cmds.ls(type="joint", long=True) or []:
        leaf = _short_node_name(joint).rsplit(":", 1)[-1]
        if not leaf.lower().endswith("_rfl"):
            continue
        if requested_side and not leaf.lower().startswith(requested_side + "_"):
            continue
        pivots.append(joint)
    return pivots


def preserve_rfl_pivot_joints(side=None):
    """
        Preserve rfl pivot joints.
    :param side: side
    :return: result
    """
    rfl_joints = _rfl_pivot_joints(side)
    rfl_uuids = {
        uuid for rfl_jnt in rfl_joints
        for uuid in (cmds.ls(rfl_jnt, uuid=True) or [])
    }
    external_roots = []
    for rfl_jnt in rfl_joints:
        if not cmds.objExists(rfl_jnt):
            continue
        for con in (cmds.listRelatives(rfl_jnt, type="constraint") or []):
            if cmds.objExists(con):
                cmds.delete(con)
        parent = cmds.listRelatives(rfl_jnt, parent=True, fullPath=True) or []
        parent_uuid = (cmds.ls(parent[0], uuid=True) or [""])[0] if parent else ""
        if parent and parent_uuid not in rfl_uuids:
            external_roots.append(rfl_jnt)
    # Only detach hierarchy roots. Detaching every child changes authored RFL
    # parenting and invalidates the long paths collected above.
    for root in external_roots:
        if cmds.objExists(root):
            cmds.parent(root, world=True)
    return _rfl_pivot_joints(side)


def _metadata_joint_nodes(metadata):
    """
        Metadata joint nodes.
    :param metadata: metadata
    :return: result
    """
    joint_nodes = []
    skip_keys = {"controls", "cleanup_nodes", "nodes", "custom_space_switches", "orphaned_roles"}
    for key, value in (metadata or {}).items():
        if key in skip_keys:
            continue
        if isinstance(value, (list, tuple)):
            joint_nodes.extend(item for item in value if isinstance(item, str))
        elif key in {"joint", "jaw_jnt"} and isinstance(value, str):
            joint_nodes.append(value)
    return _unique_existing_nodes(joint_nodes, include_missing=True)


_MODULE_CLEANUP_SUFFIXES = (
    "_ctrl",
    "_ctrl_pad",
    "_ctrl_sdk_pad",
    "_sub_ctrl",
    "_sub_ctrl_pad",
    "_sub_ctrl_sdk",
    "_fk",
    "_ik",
    "_driver",
    "_driver_pad",
    "_twist_driver",
    "_folJoint",
    "_ikh",
    "_loc",
    "_md",
    "_rev",
    "_surface",
    "_surface_grp",
    "_follicles",
    "_space",
)

_MODULE_CLEANUP_NODE_TYPES = {
    "aimConstraint",
    "blendColors",
    "condition",
    "follicle",
    "ikEffector",
    "ikHandle",
    "joint",
    "multiplyDivide",
    "multDoubleLinear",
    "orientConstraint",
    "parentConstraint",
    "pointConstraint",
    "plusMinusAverage",
    "reverse",
    "scaleConstraint",
    "skinCluster",
    "transform",
}


def _safe_scene_nodes_by_prefix(prefixes):
    """
        Safe scene nodes by prefix.
    :param prefixes: list of prefixes
    :return: result
    """
    nodes = []
    for node in cmds.ls() or []:
        short = _short_node_name(node)
        if _is_rfl_pivot_joint(short):
            continue
        if not any(short.startswith(prefix) for prefix in prefixes):
            continue
        node_type = cmds.nodeType(node) if cmds.objExists(node) else ""
        is_dag_owned = node_type in {"joint", "transform", "ikHandle"} and short.endswith(_MODULE_CLEANUP_SUFFIXES)
        is_helper_owned = node_type not in {"joint", "transform",
                                            "ikHandle"} and node_type in _MODULE_CLEANUP_NODE_TYPES
        if is_dag_owned or is_helper_owned or short.endswith(_MODULE_CLEANUP_SUFFIXES):
            nodes.append(short)
    return nodes


def _module_prefixes(module_id, metadata):
    """
        Module prefixes.
    :param module_id: module id
    :param metadata: metadata
    :return: result
    """
    prefixes = []
    prefixes.extend(_base_from_joint(joint) for joint in _metadata_joint_nodes(metadata) if joint)

    if module_id in ("Left Arm", "Right Arm"):
        side = "l" if module_id.startswith("Left") else "r"
        prefixes.extend([
            f"{side}_upperarm", f"{side}_lowerarm", f"{side}_hand",
            f"{side}_thumb", f"{side}_index", f"{side}_middle", f"{side}_ring", f"{side}_pinky",
            f"{side}_arm_pv",
        ])
    elif module_id in ("Left Leg", "Right Leg"):
        side = "l" if module_id.startswith("Left") else "r"
        prefixes.extend([
            f"{side}_thigh", f"{side}_knee", f"{side}_ankle", f"{side}_toe", f"{side}_leg_pv",
            f"{side}_heel_RFL", f"{side}_outerBank_RFL", f"{side}_innerBank_RFL",
            f"{side}_toeTip_RFL", f"{side}_toe_RFL", f"{side}_ball_RFL", f"{side}_ankle_RFL",
        ])
    elif module_id in ("Brows (Left)", "Brows (Right)"):
        side = "l" if "Left" in module_id else "r"
        prefixes.append(f"{side}_brow")
    elif module_id in ("Eyelids (Left)", "Eyelids (Right)"):
        side = "l" if "Left" in module_id else "r"
        prefixes.extend([
            f"{side}_eyelid",
            f"{side}_inner_eyelid", f"{side}_upper_inner_eyelid",
            f"{side}_upper_eyelid", f"{side}_upper_outer_eyelid",
            f"{side}_outer_eyelid", f"{side}_lower_outer_eyelid",
            f"{side}_lower_eyelid", f"{side}_lower_inner_eyelid",
        ])
    elif module_id == "Mouth & Lips":
        prefixes.extend(["mouth", "lip", "c_upper_lip", "c_lower_lip", "l_lip", "r_lip"])
    elif module_id == "Eyes Aim":
        prefixes.extend(["eye_aim", "l_eye_aim", "r_eye_aim"])
    elif module_id == "Tongue":
        prefixes.append("tongue")
    elif module_id == "Teeth":
        prefixes.extend(["upper_teeth", "lower_teeth"])
    else:
        prefixes.extend(_base_from_joint(joint) for joint in metadata.get("joints", []) if joint)

    return [prefix for prefix in dict.fromkeys(prefixes) if prefix]


def _connected_module_nodes(seed_nodes, prefixes=None):
    """
        Connected module nodes.
    :param seed_nodes: list of seed nodes
    :param prefixes: list of prefixes
    :return: result
    """
    prefixes = prefixes or []
    module_nodes = set(_unique_existing_nodes(seed_nodes, include_missing=True))
    checked = set()
    queue = [node for node in module_nodes if cmds.objExists(node)]

    while queue:
        node = queue.pop(0)
        if node in checked or not cmds.objExists(node):
            continue
        checked.add(node)

        related = []
        related.extend(cmds.listConnections(node, source=True, destination=True) or [])
        related.extend(cmds.listRelatives(node, children=True, fullPath=False) or [])

        for related_node in related:
            # Keep Maya's resolved DAG path for API queries. Converting a
            # nested node such as |Do_Not_Touch|mouth_surface_grp|mouth to the
            # short name "mouth" can make nodeType fail even when objExists
            # previously reported a match.
            resolved_nodes = cmds.ls(related_node, long=True) or []
            for resolved in resolved_nodes:
                rel = _short_node_name(resolved)
                if not rel or rel in module_nodes:
                    continue
                try:
                    node_type = cmds.nodeType(resolved)
                except RuntimeError:
                    # Cleanup metadata is advisory. A stale history/DAG entry
                    # must never fail an otherwise successful rig build.
                    continue
                if _is_rfl_pivot_joint(rel):
                    continue
                matches_prefix = any(rel.startswith(prefix) for prefix in prefixes)
                is_owned_dag = matches_prefix and node_type in {"joint", "transform", "ikHandle"} and rel.endswith(
                    _MODULE_CLEANUP_SUFFIXES)
                is_owned_helper = node_type not in {"joint", "transform",
                                                    "ikHandle"} and node_type in _MODULE_CLEANUP_NODE_TYPES
                if is_owned_dag or is_owned_helper:
                    module_nodes.add(rel)
                    queue.append(resolved)

    return list(module_nodes)


def _discover_module_controls(module_id, metadata):
    """
        Discover module controls.
    :param module_id: module id
    :param metadata: metadata
    :return: result
    """
    controls = list(metadata.get("controls", []))
    joints = _metadata_joint_nodes(metadata)
    controls.extend(_controls_from_joint_controls(joints))

    if module_id in ("Left Arm", "Right Arm"):
        side = "l" if module_id.startswith("Left") else "r"
        controls.extend([
            f"{side}_upperarm_fk_ctrl",
            f"{side}_lowerarm_fk_ctrl",
            f"{side}_hand_fk_ctrl",
            f"{side}_hand_ik_ctrl",
            f"{side}_lowerarm_pv_ctrl",
            f"{side}_hand_switch_ctrl",
        ])
        controls.extend([n for n in cmds.ls(f"{side}_*_ctrl", type="transform") or []
                         if any(term in _short_node_name(n) for term in
                                ("upperarm", "lowerarm", "hand", "thumb", "index", "middle", "ring", "pinky"))])

    elif module_id in ("Left Leg", "Right Leg"):
        side = "l" if module_id.startswith("Left") else "r"
        controls.extend([
            f"{side}_thigh_fk_ctrl",
            f"{side}_knee_fk_ctrl",
            f"{side}_ankle_fk_ctrl",
            f"{side}_ankle_ik_ctrl",
            f"{side}_knee_pv_ctrl",
            f"{side}_ankle_switch_ctrl",
        ])
        controls.extend([n for n in cmds.ls(f"{side}_*_ctrl", type="transform") or []
                         if any(term in _short_node_name(n) for term in ("thigh", "knee", "ankle", "toe"))])

    elif module_id in ("Brows (Left)", "Brows (Right)"):
        side = "l" if "Left" in module_id else "r"
        controls.extend(cmds.ls(f"{side}_brow*_ctrl", type="transform") or [])

    elif module_id in ("Eyelids (Left)", "Eyelids (Right)"):
        side = "l" if "Left" in module_id else "r"
        controls.extend(cmds.ls(f"{side}_*eyelid*_ctrl", type="transform") or [])

    elif module_id == "Mouth & Lips":
        controls.extend(cmds.ls("*lip*_ctrl", type="transform") or [])

    elif module_id == "Eyes Aim":
        controls.extend(["eye_aim_ctrl", "l_eye_aim_ctrl", "r_eye_aim_ctrl"])

    controls = [ctrl for ctrl in controls if not _is_rfl_pivot_joint(ctrl)]
    return _unique_existing_nodes(controls, include_missing=True)


def _discover_module_cleanup_nodes(module_id, metadata):
    """
        Discover module cleanup nodes.
    :param module_id: module id
    :param metadata: metadata
    :return: result
    """
    nodes = list(metadata.get("cleanup_nodes", metadata.get("nodes", [])))
    controls = _discover_module_controls(module_id, metadata)
    nodes.extend(_pad_for_ctrl(ctrl) for ctrl in controls)

    joints = _metadata_joint_nodes(metadata)
    nodes.extend(f"{_base_from_joint(joint)}_ctrl_pad" for joint in joints if joint)
    prefixes = _module_prefixes(module_id, metadata)
    nodes.extend(_safe_scene_nodes_by_prefix(prefixes))

    if module_id in ("Left Arm", "Right Arm"):
        side = "l" if module_id.startswith("Left") else "r"
        nodes.extend([f"{side}_arm_pv_handClav_space"])
    elif module_id in ("Left Leg", "Right Leg"):
        side = "l" if module_id.startswith("Left") else "r"
        nodes.extend(
            [f"{side}_ankle_toe_ik", f"{side}_toe_toeTip_ik", f"{side}_knee_twist_md", f"{side}_knee_twist_loc",
             f"{side}_leg_pv_footHip_space"])
    elif module_id == "Eyes Aim":
        nodes.extend(["eye_aim_ctrl_pad", "l_eye_aim_ctrl_pad", "r_eye_aim_ctrl_pad"])

    nodes.extend(_connected_module_nodes(nodes + controls, prefixes))
    nodes = [node for node in nodes if not _is_rfl_pivot_joint(node)]
    return _unique_existing_nodes(nodes, include_missing=True)


def _prepare_module_metadata_for_save(module_id, data_dict):
    """
        Prepares module metadata for save.
    :param module_id: module id
    :param data_dict: mapping for data dict
    :return: result
    """
    data = dict(data_dict or {})
    # Dynamic modules already carry an exact UUID-derived node inventory.
    # Applying the fixed-module prefix/connection heuristics here can claim
    # unrelated nodes in scenes containing duplicate short names.
    if data.get("dynamic") or data.get("exact_ownership"):
        data["controls"] = _unique_existing_nodes(
            data.get("controls", []), include_missing=True
        )
        data["cleanup_nodes"] = _unique_existing_nodes(
            data.get("cleanup_nodes", []), include_missing=True
        )
        return data
    if data.get("built"):
        data["controls"] = _discover_module_controls(module_id, data)
        data["cleanup_nodes"] = _discover_module_cleanup_nodes(module_id, data)
    return data


def _get_module_controls_for_removal(module_id, fallback_controls=None):
    """
        Gets module controls for removal.
    :param module_id: module id
    :param fallback_controls: list of fallback controls
    :return: result
    """
    meta = load_module_metadata(module_id)
    controls = meta.get("controls") or []
    if not controls:
        controls = fallback_controls or []
    return _unique_existing_nodes(controls, include_missing=True)


def get_module_controls(module_id, existing_only=True):
    """
        Return controls recorded/discovered for a stored rig module.
    :param module_id: unique module identifier
    :param existing_only: only return controls that exist in the current scene
    :return: list[str]
    """
    metadata = load_module_metadata(module_id) or {}
    controls = _discover_module_controls(module_id, metadata)
    return _unique_existing_nodes(controls, include_missing=not existing_only)


def _module_attr_name(module_id):
    """
        Normalise a module ID to a valid Maya attribute name.
    :param module_id: unique module identifier
    :return: str
    """
    name = module_id.replace(" ", "_").replace("(", "").replace(")", "")
    name = name.replace("&", "and").replace("/", "_")
    name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    return "module_" + name.lower()


def save_module_metadata(module_id, data_dict):
    """
        Persist data_dict for module_id on the scene-level store node.
    :param module_id: unique module identifier
    :param data_dict: dictionary containing module properties
    :return: None
    """

    data_dict = _prepare_module_metadata_for_save(module_id, data_dict)

    if not cmds.objExists(MODULE_STORE_NODE):
        cmds.createNode("network", name=MODULE_STORE_NODE)
    attr = _module_attr_name(module_id)
    if not cmds.attributeQuery(attr, node=MODULE_STORE_NODE, exists=True):
        cmds.addAttr(MODULE_STORE_NODE, longName=attr, dataType="string")

    # Merge with existing metadata to preserve other keys
    existing = load_module_metadata(module_id)
    merged = {}
    if existing:
        merged.update(existing)
    merged.update(data_dict)

    cmds.setAttr(f"{MODULE_STORE_NODE}.{attr}", json.dumps(merged), type="string")


def load_module_metadata(module_id):
    """
        Return the stored dict for module_id, or {} if not found.
    :param module_id: unique module identifier
    :return: dict
    """

    if not cmds.objExists(MODULE_STORE_NODE):
        return {}
    attr = _module_attr_name(module_id)
    if not cmds.attributeQuery(attr, node=MODULE_STORE_NODE, exists=True):
        return {}
    raw = cmds.getAttr(f"{MODULE_STORE_NODE}.{attr}") or "{}"
    try:
        return json.loads(raw)
    except Exception:
        return {}


def get_all_module_metadata():
    """
        Return {module_id: data_dict} for every stored module.
    :return: dict
    """
    if not cmds.objExists(MODULE_STORE_NODE):
        return {}
    attrs = cmds.listAttr(MODULE_STORE_NODE, userDefined=True) or []
    result = {}
    for attr in attrs:
        if attr.startswith("module_"):
            raw = cmds.getAttr(f"{MODULE_STORE_NODE}.{attr}") or "{}"
            try:
                result[attr[len("module_"):]] = json.loads(raw)
            except Exception:
                result[attr[len("module_"):]] = {}
    return result


def clear_module_metadata(module_id):
    """
        Mark a module as not built while keeping its joint/parent info.
    :param module_id: unique module identifier
    :return: None
    """
    data = load_module_metadata(module_id)
    data["built"] = False
    save_module_metadata(module_id, data)
