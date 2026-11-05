"""Host-independent names for skeletal assets shared by Maya and Unreal."""

from __future__ import annotations

import re


def sanitize_rig_name(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]+", "_", str(value or "").strip())
    name = re.sub(r"_+", "_", name).strip("_")
    for prefix in ("SKM_", "SK_", "PHYS_"):
        if name.upper().startswith(prefix):
            name = name[len(prefix):]
            break
    if not name:
        raise ValueError("Rig name is required.")
    if name[0].isdigit():
        name = "Rig_" + name
    return name


__all__ = ["sanitize_rig_name"]
