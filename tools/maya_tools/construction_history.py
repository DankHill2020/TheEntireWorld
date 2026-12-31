"""Resolve and edit Maya primitive history without relying on generated names."""

import hashlib
import json
import math


def _pipe_state(object_name, marker_attr):
    from maya import cmds

    if not object_name or any(ch in object_name for ch in "*?[]"):
        raise ValueError("Specify the exact object or resolve the active selection first")
    if marker_attr and not marker_attr.isidentifier():
        raise ValueError("Use a single custom attribute name")
    targets = cmds.ls(object_name, long=True) or []
    if len(targets) != 1:
        raise ValueError("Choose a single unambiguous mesh")
    target = targets[0]
    if cmds.nodeType(target) == "transform":
        shapes = cmds.listRelatives(target, shapes=True, noIntermediate=True, type="mesh", fullPath=True) or []
    else:
        shapes = [target] if cmds.nodeType(target) == "mesh" else []
    if len(shapes) != 1:
        raise ValueError("Target must have exactly one visible mesh shape")
    history = cmds.listHistory(shapes[0], pruneDagObjects=True) or []
    nodes = list(dict.fromkeys(n for n in history if cmds.nodeType(n) == "polyPipe"
                              and (not marker_attr or cmds.attributeQuery(marker_attr, node=n, exists=True))))
    if len(nodes) != 1:
        raise ValueError(f"Expected one matching polyPipe upstream of {target}, found {len(nodes)}")
    node = nodes[0]
    return {
        "object": target, "shape": shapes[0], "history_node": node, "marker": marker_attr,
        "shape_uuid": cmds.ls(shapes[0], uuid=True)[0],
        "node_uuid": cmds.ls(node, uuid=True)[0], "radius": float(cmds.getAttr(node + ".radius")),
    }


def inspect_pipe_radius(object_name, marker_attr="", radius=None):
    """Find a polyPipe by upstream type and optional marker, and read its radius."""
    state = _pipe_state(object_name, marker_attr)
    fingerprint = hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()
    return dict(ok=True, context_fingerprint=fingerprint, **state,
                matches=radius is None or math.isclose(state["radius"], radius, rel_tol=1e-7, abs_tol=1e-8))


def set_pipe_radius(object_name, radius, expected_context_fingerprint, marker_attr=""):
    """Set only the named object's resolved construction node's radius."""
    from maya import cmds

    if type(radius) not in (int, float) or not math.isfinite(radius) or radius <= 0:
        raise ValueError("Specify a finite positive radius")
    before = inspect_pipe_radius(object_name, marker_attr, radius)
    if before["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("Pipe construction history changed. Inspect again before editing.")
    plug = before["history_node"] + ".radius"
    if before["matches"]:
        return {**before, "changed": False}
    if not cmds.undoInfo(query=True, state=True) or not cmds.getAttr(plug, settable=True):
        raise ValueError("Enable Maya undo and choose a writable pipe radius")
    cmds.setAttr(plug, radius)
    after = inspect_pipe_radius(object_name, marker_attr, radius)
    after["changed"] = True
    after["ok"] = after["matches"] and after["node_uuid"] == before["node_uuid"]
    return after
