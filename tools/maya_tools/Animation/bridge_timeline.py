"""Read the actual animation key range in the current Maya scene."""
from __future__ import annotations

from typing import Any, Iterable


def inspect_animation_range(objects: Iterable[str] | None = None) -> dict[str, Any]:
    import maya.cmds as cmds

    scope = set()
    if objects is not None:
        for raw in objects:
            name = str(raw)
            matches = cmds.ls(name, long=True) or []
            if not matches:
                raise ValueError(f"Maya animation range object does not exist: {name}")
            for node in matches:
                scope.add(node)
                scope.update(cmds.listRelatives(node, allDescendents=True, fullPath=True) or [])
                parent = node
                while True:
                    parents = cmds.listRelatives(parent, parent=True, fullPath=True) or []
                    if not parents:
                        break
                    parent = parents[0]
                    scope.add(parent)
        if not scope:
            raise ValueError("No Maya objects supplied for a scoped animation range")
        curves = sorted({curve for node in scope for curve in (
            cmds.listConnections(node, source=True, destination=False, type="animCurve") or []
        )})
    else:
        curves = cmds.ls(type="animCurve") or []
    if not curves:
        raise ValueError("Maya scene has no animation curves in the requested scope")
    times = cmds.keyframe(curves, query=True, timeChange=True) or []
    if not times:
        raise ValueError("Maya animation curves contain no keys to determine a frame range")
    start = min(float(value) for value in times)
    end = max(float(value) for value in times)
    return {
        "ok": True,
        "start_frame": start,
        "end_frame": end,
        "curve_count": len(curves),
        "key_count": len(times),
        "source": "scoped_animation_curves" if scope else "scene_animation_curves",
        "scope_count": len(scope),
    }


__all__ = ["inspect_animation_range"]
