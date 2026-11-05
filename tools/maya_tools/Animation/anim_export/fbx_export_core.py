"""Shared current-session Maya FBX command execution and file verification."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable


def export_fbx_with_settings(
    filepath: str | Path,
    *,
    settings: Iterable[str],
    selected_only: bool = True,
    cmds_module=None,
    mel_module=None,
) -> Path:
    if cmds_module is None:
        import maya.cmds as cmds_module
    if mel_module is None:
        import maya.mel as mel_module

    target = Path(filepath).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    if not cmds_module.pluginInfo("fbxmaya", query=True, loaded=True):
        cmds_module.loadPlugin("fbxmaya")
    mel_module.eval("FBXResetExport")
    for command in settings:
        mel_module.eval(command)
    escaped = str(target).replace("\\", "/").replace('"', '\\"')
    mel_module.eval(f'FBXExport -f "{escaped}"' + (" -s" if selected_only else ""))
    if not target.is_file() or target.stat().st_size <= 0:
        raise RuntimeError(f"Maya reported FBX export success but no file exists: {target}")
    return target


__all__ = ["export_fbx_with_settings"]
