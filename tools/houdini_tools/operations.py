"""Concrete Houdini scene, node, material, and scripting operations."""

from __future__ import annotations

import math
import re
from threading import Lock
from typing import Any, Iterable, NamedTuple


def _hou():
    import hou

    return hou


def _node(path: str):
    hou = _hou()
    value = hou.node(str(path))
    if value is None:
        raise KeyError(f"Unknown Houdini node: {path}")
    return value


def scene_select(nodes: Iterable[str], replace: bool = True) -> dict[str, Any]:
    hou = _hou()
    values = [_node(path) for path in nodes]
    if replace:
        for selected in hou.selectedNodes():
            selected.setSelected(False)
    for value in values:
        value.setSelected(True)
    if values:
        values[-1].setCurrent(True, clear_all_selected=False)
    return {"ok": True, "nodes": [value.path() for value in values]}


def scene_list(network: str = "/obj", recursive: bool = True, limit: int = 500) -> dict[str, Any]:
    parent = _node(network)
    values = list(parent.allSubChildren()) if recursive else list(parent.children())
    rows = [
        {"path": value.path(), "name": value.name(), "type": value.type().name()}
        for value in values[: max(1, int(limit))]
    ]
    return {"ok": True, "root": parent.path(), "nodes": rows, "count": len(rows)}


def node_create(node_type: str, parent: str = "/obj", name: str = "") -> dict[str, Any]:
    network = _node(parent)
    if name and _hou().node(network.path().rstrip("/") + "/" + str(name)) is not None:
        raise ValueError("The requested node name is already in use: " + str(name))
    value = network.createNode(str(node_type), node_name=str(name or "") or None)
    return {"ok": True, "node_path": value.path(), "node_type": value.type().name()}


def node_set_parm(node_path: str, parm_name: str, value: Any) -> dict[str, Any]:
    """Set a literal scalar without following references or overwriting a new owner."""
    if not isinstance(parm_name, str) or not parm_name:
        raise ValueError("Provide an exact parameter name.")
    actual = _apply_parameters([node_path], parm_name, value)
    return {"ok": True, "node_path": node_path, "parm": parm_name, "value": actual}


def inspect_connection(source_path: str, destination_path: str, output_index: int = 0,
                       input_index: int = 0) -> dict[str, Any]:
    """Check the actual output port as well as the node at the destination input."""
    if not all(p.startswith("/") for p in (source_path, destination_path)):
        raise ValueError("Restart inspection needs absolute node paths")
    source = _node(source_path)
    destination = _node(destination_path)
    wires = [wire for wire in destination.inputConnections() if wire.inputIndex() == input_index]
    if len(wires) != 1 or wires[0].inputNode() is None:
        return {"connected": False}
    wire = wires[0]
    return {"connected": (wire.inputNode().path() == source.path() and wire.outputIndex() == output_index),
            "input_index": wire.inputIndex(), "output_index": wire.outputIndex(),
            "source_path":wire.inputNode().path(), "destination_path": destination.path()}


def inspect_parameter(node_path: str, parm_name: str) -> dict[str, Any]:
    observed = _inspect_slot(node_path, parm_name)
    return {"node_path": node_path, "parm_name": parm_name, "value": observed.literal}


def node_connect(
    source_path: str,
    destination_path: str,
    output_index: int = 0,
    input_index: int = 0,
) -> dict[str, Any]:
    source = _node(source_path)
    destination = _node(destination_path)
    destination.setInput(int(input_index), source, int(output_index))
    connected = destination.input(int(input_index))
    if connected is None or connected.path() != source.path():
        raise RuntimeError(f"Houdini did not retain connection {source.path()} -> {destination.path()}")
    return {
        "ok": True,
        "source_path": source.path(),
        "destination_path": destination.path(),
        "output_index": int(output_index),
        "input_index": int(input_index),
    }


def material_create(
    material_name: str,
    network: str = "/mat",
    shader_type: str = "principledshader::2.0",
    color: Iterable[float] | None = None,
) -> dict[str, Any]:
    parent = _node(network)
    existing = parent.node(str(material_name))
    material = existing or parent.createNode(str(shader_type), node_name=str(material_name))
    if color is not None:
        rgb = tuple(float(item) for item in color)
        if len(rgb) < 3:
            raise ValueError("Houdini material color requires three values.")
        parm = material.parmTuple("basecolor")
        if parm is not None:
            parm.set(rgb[:3])
    return {"ok": True, "material_path": material.path(), "created": existing is None}


_PARAMETER_BATCH = Lock()
_MATERIAL_PARAMETER = "shop_materialpath"


class _Binding(NamedTuple):
    path: str
    session_id: int


class _Value(NamedTuple):
    literal: Any
    resolved: _Binding | None = None


class _Slot(NamedTuple):
    target: _Binding
    name: str
    parm: Any


def _binding(node):
    session = getattr(node, "sessionId", None)
    uid = session() if callable(session) else None
    if type(uid) is not int or uid < 0:
        raise RuntimeError("Houdini node identity unavailable.")
    return _Binding(node.path(), uid)


def _bind_path(path):
    if not isinstance(path, str) or not path.startswith("/"):
        raise ValueError("Use an absolute Houdini node path.")
    bound = _binding(_node(path))
    if bound.path != path:
        raise ValueError("Use the exact Houdini node path: " + bound.path)
    return bound


def _bound_node(bound):
    node = _node(bound.path)
    if _binding(node) != bound:
        raise RuntimeError("Houdini node replaced: " + bound.path)
    return node


def _take():
    current = getattr(getattr(_hou(), "takes", None), "currentTake", None)
    take = current() if callable(current) else None
    if take is None:
        raise RuntimeError("Cannot determine the active Houdini take.")
    return take


def _bind_slot(path, name):
    target = _bind_path(path)
    parm = _bound_node(target).parm(name)
    if parm is None:
        raise KeyError(f"Houdini node has no {name} parameter: {path}")
    return _Slot(target, name, parm)


def _check_slot(slot, take, *, writing):
    node = _bound_node(slot.target)
    parm = node.parm(slot.name)
    if (parm is None or parm != slot.parm or parm.name() != slot.name
            or _binding(parm.node()) != slot.target or _take() != take):
        raise RuntimeError("Houdini take or parameter changed: " + slot.target.path)
    # Following a channel reference can silently edit a different object.
    getters = ("getReferencedParm", "keyframes", "isTimeDependent", "isPending", "eval")
    if writing:
        getters += ("isLocked", "set")
    if any(not callable(getattr(parm, method, None)) for method in getters):
        raise RuntimeError("Incomplete Houdini parameter API: " + slot.target.path)
    keys = parm.keyframes()
    if (parm.getReferencedParm() != parm or not isinstance(keys, (tuple, list)) or keys
            or parm.isTimeDependent() is not False or parm.isPending() is not False
            or (writing and parm.isLocked() is not False)):
        raise RuntimeError("Expected a direct, stable parameter: " + slot.target.path)
    if writing:
        # Creating an override is a separate edit. Restoring just its value
        # would still leave the parent take disconnected.
        get_root = getattr(_hou().takes, "rootTake", None)
        root = get_root() if callable(get_root) else None
        included = getattr(take, "parmTuples", None)
        if root is None or (take != root and (not callable(included) or parm.tuple() not in included())):
            raise RuntimeError("Parameter is not owned by the active take: " + slot.target.path)
    return parm


def _resolve_material(slot, literal):
    if not literal:
        return None
    node = _bound_node(slot.target).node(literal)
    return _binding(node) if node is not None else None


def _check_scalar(value):
    if type(value) not in (bool, int, float, str) or (type(value) is float and not math.isfinite(value)):
        raise ValueError("A finite scalar or literal string is required.")


def _read_slot(slot, take, *, writing=True):
    parm = _check_slot(slot, take, writing=writing)
    literal = parm.eval()
    _check_scalar(literal)
    if isinstance(literal, str) and parm.unexpandedString() != literal:
        raise RuntimeError("Parameter has a dynamic expansion: " + slot.target.path)
    live = None
    if slot.name == _MATERIAL_PARAMETER:
        if not isinstance(literal, str):
            raise ValueError("Expected a material path parameter.")
        resolved = parm.evalAsNode() if literal else None
        live = _binding(resolved) if resolved is not None else None
        if literal and live is None and not writing:
            raise RuntimeError("The stored material path could not be resolved.")
        if live != _resolve_material(slot, literal):
            raise RuntimeError("Material value resolves to a different node: " + slot.target.path)
    if parm.eval() != literal or (isinstance(literal, str) and parm.unexpandedString() != literal):
        raise RuntimeError("Parameter changed during readback: " + slot.target.path)
    # Evaluation itself can trigger a take switch or rebind the parameter.
    _check_slot(slot, take, writing=writing)
    return _Value(literal, live)


def _inspect_slot(path, name):
    take = _take()
    slot = _bind_slot(path, name)
    observed = _read_slot(slot, take, writing=False)
    if _read_slot(slot, take, writing=False) != observed:
        raise RuntimeError("Houdini parameter changed during inspection: " + path)
    return observed


def _restore_parameters(attempted, desired, take):
    """Revert still-owned entries, including a setter that raised after committing."""
    interrupted = None
    conflicts = []
    for slot, prior in reversed(attempted):
        try:
            current = _read_slot(slot, take)
            if current == prior:
                continue
            if current != desired:
                raise RuntimeError("Parameter was edited externally.")
            if slot.name == _MATERIAL_PARAMETER and _resolve_material(slot, prior.literal) != prior.resolved:
                raise RuntimeError("Original material rebound.")
            slot.parm.set(prior.literal, follow_parm_reference=False)
        except Exception as exc:
            conflicts.append(f"{slot.target.path}: {exc}")
        except BaseException as exc:
            interrupted = exc
    # A callback on the last restoration can change an earlier one.
    for slot, prior in attempted:
        try:
            if _read_slot(slot, take) != prior:
                conflicts.append(slot.target.path)
        except Exception as exc:
            conflicts.append(f"{slot.target.path}: {exc}")
    if conflicts:
        raise RuntimeError("Houdini parameter rollback could not be verified: " + ", ".join(conflicts))
    if interrupted is not None:
        raise interrupted


def _apply_parameters(paths, name, value):
    _check_scalar(value)
    # Never write text which may evaluate as an expression and become
    # impossible to compare to the requested literal during rollback.
    if isinstance(value, str) and re.search(r"`|\$[a-zA-Z0-9_{]", value):
        raise ValueError("A literal parameter value is required. Resolve frame and variable expressions first.")
    if not paths:
        raise ValueError("Supply at least one parameter owner.")
    if not _PARAMETER_BATCH.acquire(blocking=False):
        raise RuntimeError("A Houdini parameter assignment is already in progress.")
    try:
        take = _take()
        material = _bind_path(value) if name == _MATERIAL_PARAMETER and value else None
        desired = _Value(value, material)
        slots = [_bind_slot(path, name) for path in paths]
        baseline = [(slot, _read_slot(slot, take)) for slot in slots]
        for _, prior in baseline:
            if (isinstance(prior.literal, str) != isinstance(value, str)
                    or (type(prior.literal) is bool and value not in (False, True))
                    or (type(prior.literal) is int and type(value) is float and not value.is_integer())):
                raise ValueError("The requested value does not match the parameter type.")
        attempted = []
        try:
            for slot, prior in baseline:
                if _read_slot(slot, take) != prior:
                    raise RuntimeError("Parameter changed before assignment: " + slot.target.path)
                if prior == desired:
                    continue
                if material is not None:
                    _bound_node(material)
                attempted.append((slot, prior))
                slot.parm.set(value, follow_parm_reference=False)
                if _read_slot(slot, take) != desired:
                    raise RuntimeError("Houdini did not retain the parameter: " + slot.target.path)
            for slot in slots:
                observed = _read_slot(slot, take)
                if observed != desired:
                    raise RuntimeError("Parameter changed during assignment: " + slot.target.path)
            if material is not None:
                _bound_node(material)
        except BaseException:
            _restore_parameters(attempted, desired, take)
            raise
        return observed.literal
    finally:
        _PARAMETER_BATCH.release()


def material_assign(
    material_path: str,
    node_path: str = "",
    nodes: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Apply one explicit material to a preflighted set of directly editable parameters."""
    if isinstance(nodes, (str, bytes)):
        raise ValueError("Supply a sequence of node paths or use node_path.")
    targets = list(dict.fromkeys(nodes or ())) or ([node_path] if node_path else [])
    if not targets or not material_path:
        raise ValueError("Houdini material assignment requires a material and target nodes.")
    observed = _apply_parameters(targets, _MATERIAL_PARAMETER, material_path)
    return {"ok": True, "material_path": observed, "nodes": targets}


def _exact_child(parent, name):
    if not parent.startswith("/") or not name or name in {".", ".."} or "/" in name:
        raise ValueError("Expected an absolute Houdini network and one explicit child name")
    node = _node(parent.rstrip("/") + "/" + name)
    if node.name() != name or node.parent().path() != parent:
        raise ValueError("Houdini node identity changed")
    return node


def inspect_created_node(parent: str, name: str) -> dict:
    node = _exact_child(parent, name)
    return {"name": node.name(), "node_type": node.type().name()}


def inspect_material(network: str, material_name: str) -> dict:
    node = _exact_child(network, material_name)
    return {"name": node.name(), "shader_type": node.type().name()}


def inspect_material_assignment(node_path: str, material_path: str) -> dict:
    """Read the stored path and its live destination without trusting a prior receipt."""
    material = _bind_path(material_path)
    observed = _inspect_slot(node_path, _MATERIAL_PARAMETER)
    if observed.literal == material.path and observed.resolved != material:
        raise RuntimeError("The requested material was not resolved.")
    _bound_node(material)
    return {"node_path": node_path, "parm_name": _MATERIAL_PARAMETER, "value": observed.literal}


def inspect_file_geometry(filepath: str, parent: str, name: str) -> dict:
    """Check the assigned source and actual geometry without forcing a recook or changing frames."""
    from pathlib import Path

    network = _node(parent)
    if network.childTypeCategory().name() == "Object":
        network = _exact_child(parent, name)
        if network.type().name() != "geo":
            raise ValueError("Expected a geometry container")
    node = _exact_child(network.path(), name + "_file")
    if node.type().name() != "file":
        raise ValueError("Expected a File SOP")
    requested = Path(filepath).expanduser()
    actual = Path(node.parm("file").evalAsString())
    if not requested.is_absolute() or not actual.is_absolute():
        raise ValueError("Expected absolute geometry source paths")
    geo = node.geometry()
    return {"source_matches": requested.samefile(actual),
            "geometry_loaded": geo is not None and not node.errors() and geo.intrinsicValue("pointcount") > 0}



def api_call(function: str, args: list[Any] | None = None, kwargs: dict[str, Any] | None = None) -> Any:
    target: Any = _hou()
    for token in str(function).removeprefix("hou.").split("."):
        target = getattr(target, token)
    if not callable(target):
        raise TypeError(f"Houdini API target is not callable: {function}")
    return target(*(args or ()), **dict(kwargs or {}))


def script_run(code: str) -> Any:
    namespace: dict[str, Any] = {"hou": _hou()}
    exec(str(code), namespace, namespace)
    return namespace.get("result")


__all__ = [
    "api_call", "material_assign", "material_create", "node_connect", "node_create",
    "node_set_parm", "scene_list", "scene_select", "script_run",
]
