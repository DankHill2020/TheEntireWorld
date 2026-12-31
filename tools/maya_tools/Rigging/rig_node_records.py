"""Store rig metadata and resolve scene nodes after renaming or reparenting."""

from __future__ import annotations
import json

import maya.cmds as cmds
from maya_tools.Rigging.create_rig_core import MODULE_STORE_NODE


def _node_name_without_parents(node):
    return str(node or "").split("|")[-1]


def _extension_base_name(node):
    """Return the authored system stem for a joint/control hierarchy node."""
    name = _node_name_without_parents(node)
    suffixes = (
        "_ctrl_sdk_pad", "_ctrl_pad", "_sub_ctrl_sdk", "_sub_ctrl_pad",
        "_driver_pad", "_ctrl", "_sub_ctrl", "_driver", "_pad",
    )
    changed = True
    while changed:
        changed = False
        for suffix in suffixes:
            if name.endswith(suffix):
                name = name[:-len(suffix)]
                changed = True
                break
    return name


_BUILDER_CONTROL_ROOT_SUFFIXES = (
    "_ctrl_pad",
    "_ctrl_sdk_pad",
    "_sub_ctrl_pad",
    "_sub_ctrl_sdk",
)
USER_AUTHORED_EXTENSION_STEMS = (
    # Baby Neck is a separately authored control system, not part of the
    # fixed face module, even when its source joint belongs to the skeleton.
    "baby_neck",
)


def _is_builder_owned_extension_root(node, owned, known_bases):
    """Return whether an apparent extension root belongs to a fixed module.

    Old extension manifests can outlive the metadata bug that originally
    misclassified a face control. Match generated control-root naming only;
    custom systems with unrelated stems remain visible as external systems.
    """
    short = _node_name_without_parents(node)
    stem = _extension_base_name(short)
    if stem in USER_AUTHORED_EXTENSION_STEMS:
        return False
    if short in set(owned or ()):
        return True
    if not short.endswith(_BUILDER_CONTROL_ROOT_SUFFIXES):
        return False
    return stem in set(known_bases or ())


def _save_rig_record(attribute, value):
    if not cmds.objExists(MODULE_STORE_NODE):
        cmds.createNode("network", name=MODULE_STORE_NODE)
    if not cmds.attributeQuery(attribute, node=MODULE_STORE_NODE, exists=True):
        cmds.addAttr(MODULE_STORE_NODE, longName=attribute, dataType="string")
    cmds.setAttr(
        "{}.{}".format(MODULE_STORE_NODE, attribute),
        json.dumps(value, sort_keys=True, separators=(",", ":")),
        type="string",
    )


def _read_rig_record(attribute, default=None):
    plug = "{}.{}".format(MODULE_STORE_NODE, attribute)
    if not cmds.objExists(plug):
        return default
    raw = cmds.getAttr(plug) or ""
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _node_reference(node):
    """Return a rename-tolerant scene reference with a readable fallback."""
    matches = cmds.ls(node, long=True) or []
    if not matches:
        return {"name": str(node or ""), "uuid": ""}
    resolved = matches[0]
    uuids = cmds.ls(resolved, uuid=True) or []
    return {"name": resolved, "uuid": uuids[0] if uuids else ""}


def _find_saved_node(reference):
    """Resolve a stored node reference by UUID first and name second."""
    if isinstance(reference, str):
        reference = {"name": reference, "uuid": ""}
    reference = reference or {}
    uuid_value = reference.get("uuid")
    if uuid_value:
        matches = cmds.ls(uuid_value, long=True) or []
        if len(matches) == 1:
            return matches[0]
    name = reference.get("name") or ""
    matches = cmds.ls(name, long=True) or []
    if len(matches) == 1:
        return matches[0]
    short_name = _node_name_without_parents(name)
    matches = cmds.ls(short_name, long=True) or []
    return matches[0] if len(matches) == 1 else None
