"""Explicit graphical backends shared by Garden previews, PIE and captured replays."""
from __future__ import annotations

from collections.abc import Mapping
import json

PREVIEW_DEVICE = "TC_PREVIEW_DEVICE "
DEFAULT_RENDERER = "d3d11"
PLAYER_RENDERERS = {
    "d3d11": "Direct3D 11",
    "d3d12": "Direct3D 12 via D3D11On12",
    "vulkan": "Vulkan via DXVK (optional)",
}


def player_renderer(value: str) -> str:
    """Select an exact device API. Only simulation-only launches can omit the GPU."""
    if isinstance(value, str) and value.strip().casefold() in PLAYER_RENDERERS:
        return value.strip().casefold()
    raise ValueError(f"Choose a player renderer from {', '.join(PLAYER_RENDERERS)}.")


def checked_adapter(report: Mapping, renderer: str, *, legacy=False) -> str:
    """Read the actual initialized device. Unknown or substituted backends are never verified."""
    if not isinstance(report, Mapping) or report.get("renderer_backend") != renderer:
        raise ValueError(f"The player did not use the requested {renderer} renderer.")
    name = report.get("gpu_adapter_name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("The player did not identify the graphics adapter.")
    if report.get("gpu_software_adapter", False if legacy else None) is not False:
        raise ValueError("The player did not confirm a hardware graphics adapter.")
    return name.strip()


def preview_adapter(line: str, renderer: str) -> str:
    """Check a device receipt emitted by the same hidden player that produces the image."""
    if not line.startswith(PREVIEW_DEVICE):
        raise ValueError("Update the Windows player to verify the preview device.")
    return checked_adapter(json.loads(line[len(PREVIEW_DEVICE):]), renderer)
