"""Find limb controls, remove leftover nodes and restore the original joint pose."""

from __future__ import annotations
import maya.cmds as cmds

from .rig_node_records import (
    _node_reference,
    _find_saved_node,
)


def _short_node_name(node):
    """
        Short node name.
    :param node: node
    :return: result
    """
    if not node:
        return ""
    return str(node).split("|")[-1].split(":")[-1]


def _base_from_joint(joint):
    """
        Base from joint.
    :param joint: joint
    :return: result
    """
    base = _short_node_name(joint)
    return base.replace("_jnt", "")


def _unique_existing_nodes(nodes, include_missing=False):
    """
        Unique existing nodes.
    :param nodes: list of nodes
    :param include_missing: include missing
    :return: result
    """
    result = []
    seen = set()
    for node in nodes or []:
        if not node:
            continue
        node = _short_node_name(node)
        if node in seen:
            continue
        if include_missing or cmds.objExists(node):
            result.append(node)
            seen.add(node)
    return result


def _has_limb_build_artifacts(node_names):
    """Return whether any exact leaf name from a previous limb build remains.

    Checking leaf names avoids Maya's ambiguous short-name lookup when a
    failed rebuild has already produced duplicate DAG nodes.
    """
    requested = {_short_node_name(node) for node in (node_names or []) if node}
    if not requested:
        return False
    return any(
        _short_node_name(node) in requested
        for node in (cmds.ls(long=True) or [])
    )


def _pad_for_ctrl(ctrl):
    """
        Pad for ctrl.
    :param ctrl: ctrl
    :return: result
    """
    ctrl = _short_node_name(ctrl)
    if not ctrl:
        return None
    return ctrl[:-5] + "_ctrl_pad" if ctrl.endswith("_ctrl") else ctrl + "_pad"


def _safe_delete_nodes(nodes):
    """
        Safe delete nodes.
    :param nodes: list of nodes
    :return: result
    """
    deleted = 0
    for node in _unique_existing_nodes(nodes):
        if cmds.objExists(node):
            cmds.delete(node)
            deleted += 1
    return deleted


_LIMB_TEARDOWN_CHANNELS = tuple(
    f"{group}{axis}"
    for group in ("translate", "rotate", "scale", "jointOrient", "preferredAngle", "inverseScale")
    for axis in "XYZ"
) + ("segmentScaleCompensate",)


def _save_limb_pose(joints):
    """Capture evaluated joint channels before module constraints are removed.

    Maya leaves the last constraint result on a driven channel when the
    constraint is deleted.  Keeping an explicit snapshot lets module removal
    preserve the skeleton pose instead of depending on that side effect.
    """
    records = []
    for joint in _unique_existing_nodes(joints):
        if cmds.nodeType(joint) != "joint":
            continue
        channels = {}
        for attribute in _LIMB_TEARDOWN_CHANNELS:
            plug = f"{joint}.{attribute}"
            if not cmds.objExists(plug):
                continue
            try:
                channels[attribute] = cmds.getAttr(plug)
            except (RuntimeError, TypeError, ValueError):
                continue
        records.append({
            "joint": _node_reference(joint),
            "channels": channels,
        })
    return records


def _restore_limb_pose(records):
    """Restore a limb snapshot after all module-owned drivers are gone."""
    restored = []
    for record in records or []:
        joint = _find_saved_node(record.get("joint"))
        if not joint or not cmds.objExists(joint):
            continue
        for attribute, value in (record.get("channels") or {}).items():
            plug = f"{joint}.{attribute}"
            if not cmds.objExists(plug):
                continue
            # A surviving external connection owns this channel and must not
            # be replaced by a teardown-time value. Module-owned connections
            # have already disappeared with the deleted rig nodes.
            if cmds.listConnections(plug, source=True, destination=False, plugs=True):
                continue
            try:
                cmds.setAttr(plug, value)
            except (RuntimeError, TypeError, ValueError):
                continue
        restored.append(joint)
    return restored
