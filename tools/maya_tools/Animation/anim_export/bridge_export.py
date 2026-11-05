"""Current-session Maya FBX export for static and animated bridge operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from maya_tools.Animation.bridge_timeline import inspect_animation_range
from maya_tools.Animation.anim_export.fbx_export_core import export_fbx_with_settings


def export_fbx(
    export_path: str,
    start_frame: int = 1,
    end_frame: int = 120,
    selected_only: bool = True,
    nodes: Iterable[str] | None = None,
    bake_animation: bool = True,
    use_animation_range: bool = False,
) -> dict[str, Any]:
    import maya.cmds as cmds
    target = Path(export_path).expanduser().resolve()
    export_nodes = [str(value) for value in nodes or () if value]
    missing = [value for value in export_nodes if not cmds.objExists(value)]
    if missing:
        raise ValueError("Maya FBX export nodes do not exist: " + ", ".join(missing))
    if export_nodes:
        cmds.select(export_nodes, replace=True)
        selected_only = True
    detected_range = inspect_animation_range(export_nodes if export_nodes else None) if use_animation_range else None
    if detected_range:
        from math import ceil, floor
        start = floor(detected_range["start_frame"])
        end = ceil(detected_range["end_frame"])
    else:
        start, end = int(start_frame), max(int(start_frame), int(end_frame))
    settings = [f"FBXExportBakeComplexAnimation -v {'true' if bake_animation else 'false'}"]
    if bake_animation:
        settings.extend((
            f"FBXExportBakeComplexStart -v {start}",
            f"FBXExportBakeComplexEnd -v {end}",
            "FBXExportBakeComplexStep -v 1",
        ))
    export_fbx_with_settings(target, settings=settings, selected_only=selected_only,
                             cmds_module=cmds)
    return {
        "ok": True,
        "export_path": str(target),
        "start_frame": start,
        "end_frame": end,
        "selected_only": bool(selected_only),
        "bake_animation": bool(bake_animation),
        "use_animation_range": bool(use_animation_range),
        "detected_animation_range": detected_range,
        "nodes": export_nodes,
    }


__all__ = ["export_fbx"]
