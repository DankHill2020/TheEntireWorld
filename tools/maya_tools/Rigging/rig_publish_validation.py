"""Fail-closed validation for Maya skinned-character FBX publishing."""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import re
from typing import Any, Iterable


_LEGAL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_:]*$")


def _cmds():
    try:
        import maya.cmds as cmds  # type: ignore
    except Exception as exc:  # pragma: no cover - available only in Maya
        raise RuntimeError("This operation must run inside Maya.") from exc
    return cmds


def validate_rig_publish_source(selection: Iterable[str] | None = None) -> dict[str, Any]:
    """Validate the live selected skinned character without changing the scene."""
    cmds = _cmds()
    roots = list(selection or cmds.ls(selection=True, long=True) or ())
    if not roots:
        raise RuntimeError("Select the character root, skinned mesh, or skeleton before publishing.")
    nodes = list(dict.fromkeys(
        roots + list(cmds.listRelatives(roots, allDescendents=True, fullPath=True) or ())
    ))
    short_names = [str(node).rsplit("|", 1)[-1] for node in nodes]
    illegal_names = sorted(name for name in short_names if not _LEGAL_NAME.fullmatch(name))
    duplicates = sorted(
        name for name, occurrences in Counter(short_names).items()
        if occurrences > 1
    )
    joints = [node for node in nodes if cmds.nodeType(node) == "joint"]
    mesh_shapes = [
        node for node in nodes
        if cmds.nodeType(node) == "mesh" and not bool(cmds.getAttr(f"{node}.intermediateObject"))
    ]
    skin_clusters = sorted({
        history_node
        for shape in mesh_shapes
        for history_node in (cmds.listHistory(shape, pruneDagObjects=True) or ())
        if cmds.nodeType(history_node) == "skinCluster"
    })
    errors = []
    if illegal_names:
        errors.append("illegal names: {}".format(", ".join(illegal_names)))
    if duplicates:
        errors.append("duplicate short names: {}".format(", ".join(duplicates)))
    if not joints:
        errors.append("no joints were found under the selected character")
    if not mesh_shapes:
        errors.append("no renderable mesh was found under the selected character")
    if mesh_shapes and not skin_clusters:
        errors.append("no skinCluster binds the selected character meshes")
    if errors:
        raise RuntimeError("Rig publish validation failed: " + "; ".join(errors))
    return {
        "ok": True,
        "maya_scene": str(cmds.file(query=True, sceneName=True) or ""),
        "selection": roots,
        "publish_source_report": {
            "node_count": len(nodes),
            "joint_count": len(joints),
            "mesh_count": len(mesh_shapes),
            "skin_clusters": skin_clusters,
        },
    }


def validate_fbx_artifact(filepath: str) -> dict[str, Any]:
    """Verify a newly exported FBX without trusting only its extension."""
    path = Path(str(filepath or "")).expanduser().resolve()
    if path.suffix.casefold() != ".fbx":
        raise ValueError("The publish artifact must have an .fbx extension.")
    if not path.is_file():
        raise FileNotFoundError(f"Published FBX does not exist: {path}")
    size = path.stat().st_size
    if size <= 32:
        raise RuntimeError(f"Published FBX is unexpectedly small ({size} bytes): {path}")
    header = path.read_bytes()[:64]
    if b"Kaydara FBX Binary" not in header and not header.lstrip().startswith((b"; FBX", b"FBX")):
        raise RuntimeError(f"Published file does not contain a recognized FBX header: {path}")
    return {
        "ok": True,
        "publish_artifact_report": {
            "filepath": str(path),
            "size_bytes": size,
            "format": "fbx",
        },
    }
