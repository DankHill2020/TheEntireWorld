"""Set and verify one Maya transform key from a prompt operation."""
from __future__ import annotations

from typing import Any

from maya_tools.Animation.bridge_timeline import inspect_animation_range


_CHANNELS = {
    "translateX", "translateY", "translateZ",
    "rotateX", "rotateY", "rotateZ",
    "scaleX", "scaleY", "scaleZ",
}


def set_keyframe(
    object_name: str,
    attribute: str,
    value: float,
    frame: int | float | str,
) -> dict[str, Any]:
    import maya.cmds as cmds

    node = str(object_name)
    channel = str(attribute)
    if not cmds.objExists(node):
        raise ValueError(f"Maya keyframe object does not exist: {node}")
    if channel not in _CHANNELS or not cmds.attributeQuery(channel, node=node, exists=True):
        raise ValueError(f"Maya keyframe channel is unavailable: {node}.{channel}")
    selector = str(frame).strip().lower()
    detected_range = None
    if selector in {"first", "last"}:
        detected_range = inspect_animation_range([node])
        at_frame = float(detected_range["start_frame" if selector == "first" else "end_frame"])
    else:
        at_frame = float(frame)
    key_value = float(value)
    cmds.setKeyframe(node, attribute=channel, time=(at_frame,), value=key_value)
    cmds.currentTime(at_frame, edit=True)
    actual = float(cmds.getAttr(f"{node}.{channel}"))
    if abs(actual - key_value) > 1e-4:
        raise RuntimeError(
            f"Maya keyframe did not evaluate to {key_value}: "
            f"{node}.{channel} at frame {at_frame} = {actual}"
        )
    return {
        "ok": True,
        "object_name": node,
        "attribute": channel,
        "frame": at_frame,
        "value": actual,
        "frame_selector": selector if detected_range else "explicit",
        "detected_animation_range": detected_range,
    }


__all__ = ["set_keyframe"]
