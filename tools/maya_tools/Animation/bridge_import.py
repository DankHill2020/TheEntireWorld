"""Import an FBX asset into the current Maya scene and report created nodes."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from math import isfinite
import re


def import_fbx(filepath: str, namespace: str = "") -> dict[str, Any]:
    import maya.cmds as cmds

    path = Path(str(filepath)).expanduser().resolve()
    if path.suffix.lower() != ".fbx" or not path.is_file():
        raise ValueError(f"Maya FBX import requires an existing .fbx file: {path}")
    if not cmds.pluginInfo("fbxmaya", query=True, loaded=True):
        cmds.loadPlugin("fbxmaya", quiet=True)

    options: dict[str, Any] = {
        "i": True,
        "type": "FBX",
        "ignoreVersion": True,
        "returnNewNodes": True,
        "mergeNamespacesOnClash": False,
        "prompt": False,
    }
    requested_namespace = str(namespace).strip()
    import_namespace = requested_namespace
    if not import_namespace:
        # FBX can merge animation into same-named existing joints even when
        # file import reports newly created mesh/curve nodes. Isolate default
        # asset imports; retarget/merge is a separate explicit operation.
        base = re.sub(r"[^A-Za-z0-9_]", "_", path.stem).strip("_") or "fbx_import"
        if base[0].isdigit():
            base = "fbx_" + base
        import_namespace = base
        suffix = 1
        while cmds.namespace(exists=import_namespace):
            import_namespace = f"{base}_{suffix}"
            suffix += 1
    options["namespace"] = import_namespace
    import maya.mel as mel
    previous_import_mode = mel.eval("FBXImportMode -q")
    try:
        mel.eval('FBXImportMode -v "add"')
        created = cmds.file(str(path), **options) or []
    finally:
        # FBX settings are session-global; do not alter the user's next import.
        if previous_import_mode in {"add", "merge", "exmerge"}:
            mel.eval(f'FBXImportMode -v "{previous_import_mode}"')
    existing = [str(node) for node in created if cmds.objExists(node)]
    if not existing:
        raise RuntimeError(f"Maya FBX importer returned no scene nodes for {path}")

    joints = cmds.ls(existing, type="joint", long=True) or []
    meshes = [
        mesh for mesh in (cmds.ls(existing, type="mesh", long=True) or [])
        if not cmds.getAttr(f"{mesh}.intermediateObject")
    ]
    curves = cmds.ls(existing, type="animCurve") or []
    scene_path = cmds.file(query=True, sceneName=True) or ""
    return {
        "ok": True,
        "filepath": str(path),
        "maya_scene": scene_path,
        "namespace": import_namespace,
        "objects": existing,
        "joints": joints,
        "meshes": meshes,
        "animations": curves,
        "node_count": len(existing),
        "joint_count": len(joints),
        "mesh_count": len(meshes),
        "animation_curve_count": len(curves),
    }


def translate_imported_meshes(
    objects: list[str], translation: list[float], relative: bool = True,
) -> dict[str, Any]:
    """Move only visible meshes supplied by the preceding Maya import stage."""
    import maya.cmds as cmds

    if len(translation) != 3:
        raise ValueError("Maya mesh translation requires exactly X, Y, Z values")
    vector = [float(value) for value in translation]
    if not all(isfinite(value) for value in vector):
        raise ValueError("Maya mesh translation values must be finite")
    existing = [str(node) for node in objects if cmds.objExists(node)]
    if not existing:
        raise ValueError("No imported Maya nodes exist for the requested mesh edit")
    shapes = [
        mesh for mesh in (cmds.ls(existing, dag=True, type="mesh", long=True) or [])
        if not cmds.getAttr(f"{mesh}.intermediateObject")
    ]
    transforms = list(dict.fromkeys(
        parent
        for shape in shapes
        for parent in (cmds.listRelatives(shape, parent=True, fullPath=True) or [])
    ))
    if not transforms:
        raise ValueError("The imported nodes contain no visible mesh to translate")
    # Moving both a parent and its child would apply the offset twice.
    roots = [
        node for node in transforms
        if not any(node.startswith(parent + "|") for parent in transforms if parent != node)
    ]
    before = {node: cmds.xform(node, query=True, worldSpace=True, translation=True) for node in roots}
    for node in roots:
        prior = before[node]
        target = [prior[index] + vector[index] for index in range(3)] if relative else vector
        cmds.xform(node, worldSpace=True, translation=target)
    after = {node: cmds.xform(node, query=True, worldSpace=True, translation=True) for node in roots}
    for node in roots:
        expected = [before[node][i] + vector[i] for i in range(3)] if relative else vector
        if any(abs(after[node][i] - expected[i]) > 1e-4 for i in range(3)):
            raise RuntimeError(f"Maya mesh edit readback failed for {node}")
    cmds.select(roots, replace=True)
    return {
        "ok": True,
        "selection": roots,
        "objects": roots,
        "mesh_count": len(shapes),
        "translation": vector,
        "relative": bool(relative),
        "before_world_positions": before,
        "after_world_positions": after,
    }


__all__ = ["import_fbx", "translate_imported_meshes"]
