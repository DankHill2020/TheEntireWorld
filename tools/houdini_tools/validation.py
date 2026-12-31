"""Read-only parity inspectors for Houdini production workflows."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from houdini_tools import operations, simulation


def _composed_stage(target):
    """An empty USD stage still has a pseudo-root. Require an actual composed prim."""
    try:
        from pxr import Usd
        from tech_connector.services.state_inspection import inspect_project_output

        before = inspect_project_output(target.parent, str(target))
        if not before["state"].get("size"):
            return False
        stage = Usd.Stage.Open(str(target))
        root = stage and stage.GetPseudoRoot()
        errors = getattr(stage, "GetCompositionErrors", None)
        if not root or (callable(errors) and errors()):
            return False
        composed = any(prim != root and prim.IsActive() is True and prim.IsDefined() is True
                       and prim.IsLoaded() is True for prim in stage.Traverse())
        return composed and inspect_project_output(target.parent, str(target)) == before
    except Exception:
        # USD providers and composition errors differ by host version.
        return False


def _network_state(hou, paths):
    """Capture native connections and geometry without relying on Python proxy identity."""
    nodes = [hou.node(path) for path in paths]
    owners = tuple(operations._binding(node) if node else None for node in nodes)
    transform = nodes[1]
    if not transform:
        return owners, None, []
    source = transform.input(0)
    wire = operations._binding(source) if source else None
    read = getattr(transform, "geometry", None)
    geometry = read() if callable(read) else None
    bounds = []
    if geometry is not None:
        box = geometry.boundingBox()
        values = [float(v) for v in (*box.minvec(), *box.maxvec())]
        if (len(values) == 6 and all(math.isfinite(v) for v in values)
                and all(lo <= hi for lo, hi in zip(values[:3], values[3:]))):
            bounds = values
    return owners, wire, bounds


def inspect_procedural_fx(
    source_node: str,
    transform_node: str,
    dop_network_path: str,
    usd_path: str,
    start_frame: int = 1,
    end_frame: int = 24,
) -> dict[str, Any]:
    import hou

    if type(start_frame) is not int or type(end_frame) is not int or end_frame < start_frame:
        raise ValueError("Expected an ordered integer frame range")
    paths = [source_node, transform_node, dop_network_path]
    target = Path(usd_path).expanduser().absolute()
    owners, wire, bounds = _network_state(hou, paths)
    usd_ok = _composed_stage(target)
    current, input_node, latest = _network_state(hou, paths)
    topology_ok = all(owners) and owners == current and wire == input_node == owners[0]
    bounds_ok = bool(bounds and owners[1] == current[1] and latest == bounds)
    simulation_ok = simulation._frame_range_observed(dop_network_path, start_frame, end_frame)
    return {
        "ok": True,
        "absolute_path": str(target),
        "node_paths": [owner.path for owner in current if owner],
        "geometry_bounds": bounds if bounds_ok else [],
        "frame_range": [start_frame, end_frame],
        "parity_checks": {
            "node topology": topology_ok,
            "simulation frame range": simulation_ok,
            "geometry bounds": bounds_ok,
            "USD composition": usd_ok,
        },
    }


__all__ = ["inspect_procedural_fx"]
