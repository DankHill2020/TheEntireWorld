"""Import an FBX asset into the current Maya scene and report created nodes."""
from __future__ import annotations

from pathlib import Path
from typing import Any
from math import isfinite
import re

from maya_tools.scene_identity import snapshot_scene_nodes


def _native_fbx_filename(path):
    """Use a verified same-file alias for legacy Windows FBX path handling."""
    value = str(path)
    if value.isascii():
        return path.as_posix()
    import os
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.WinDLL('kernel32',use_last_error=True)
        kernel.GetShortPathNameW.argtypes = [ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_ulong]
        kernel.GetShortPathNameW.restype = ctypes.c_ulong
        buffer = ctypes.create_unicode_buffer(32768)
        count = kernel.GetShortPathNameW(value,buffer,len(buffer))
        if 0<count<len(buffer) and buffer.value.isascii() and path.samefile(buffer.value):
            return Path(buffer.value).as_posix()
        raise ValueError('This legacy FBX command requires an ASCII-compatible file path; Windows has no verified same-file alias for this path')
    return path.as_posix()


def import_fbx(filepath: str, namespace: str = "", preserve_undo_history: bool = False) -> dict[str, Any]:
    import maya.cmds as cmds

    path = Path(str(filepath)).expanduser().resolve()
    if path.suffix.lower() != ".fbx" or not path.is_file():
        raise ValueError(f"Maya FBX import requires an existing .fbx file: {path}")
    if type(preserve_undo_history) is not bool:
        raise ValueError('preserve_undo_history must be a boolean')
    if not cmds.pluginInfo("fbxmaya", query=True, loaded=True):
        undo = cmds.undoInfo(q=True,state=True)
        if preserve_undo_history:
            cmds.undoInfo(stateWithoutFlush=False)
        try:
            cmds.loadPlugin("fbxmaya", quiet=True)
        finally:
            if preserve_undo_history:
                cmds.undoInfo(stateWithoutFlush=undo)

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
        if preserve_undo_history:
            # Maya's file-import command flushes older history even with undo
            # recording suspended. The FBX native command respects suspension.
            # Use a fresh namespace so add mode cannot merge existing assets.
            if cmds.namespace(exists=':'+import_namespace.strip(':')):
                raise ValueError('History-preserving FBX import requires a fresh namespace')
            import maya.api.OpenMaya as om
            import json
            undo = cmds.undoInfo(q=True,state=True)
            current_ns = cmds.namespaceInfo(currentNamespace=True,absoluteName=True)
            selection = om.MGlobal.getActiveSelectionList()
            relative_names = cmds.namespace(q=True,relativeNames=True)
            before = snapshot_scene_nodes(max_nodes=50000)
            cmds.undoInfo(stateWithoutFlush=False)
            try:
                cmds.namespace(relativeNames=False);cmds.namespace(setNamespace=':')
                cmds.namespace(addNamespace=import_namespace.strip(':'))
                cmds.namespace(setNamespace=':'+import_namespace.strip(':'))
                mel.eval('FBXImport -f '+json.dumps(_native_fbx_filename(path),ensure_ascii=False)+';')
                created = snapshot_scene_nodes().created_names_since(before)
            finally:
                errors = []
                for restore in (lambda:cmds.namespace(setNamespace=current_ns),
                        lambda:cmds.namespace(relativeNames=relative_names),
                        lambda:om.MGlobal.setActiveSelectionList(selection),
                        lambda:cmds.undoInfo(stateWithoutFlush=undo)):
                    try:
                        restore()
                    except Exception as exc:
                        errors.append(str(exc))
                if errors:
                    raise RuntimeError('Could not restore native FBX import context: '+'; '.join(errors))
        else:
            created = cmds.file(str(path), **options) or []
    finally:
        # FBX settings are session-global; do not alter the user's next import.
        if previous_import_mode in {"add", "merge", "exmerge"}:
            mel.eval(f'FBXImportMode -v "{previous_import_mode}"')
    existing = [str(node) for node in created if cmds.objExists(node)]
    if not existing:
        raise RuntimeError(f"Maya FBX importer returned no scene nodes for {path}")

    joints = cmds.ls(*existing, type="joint", long=True) or []
    meshes = [
        mesh for mesh in (cmds.ls(*existing, type="mesh", long=True) or [])
        if not cmds.getAttr(f"{mesh}.intermediateObject")
    ]
    curves = cmds.ls(*existing, type="animCurve") or []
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


def move_world_transforms(objects, translation, relative=True, select_after=False):
    """Apply each translation exactly once, in the same world space measured during recovery."""
    import maya.cmds as cmds
    from maya_tools.operation_readback import _targets

    if (not isinstance(translation, (tuple, list)) or len(translation) != 3
            or not all(type(value) in (int, float) and isfinite(value) for value in translation)
            or type(relative) is not bool or type(select_after) is not bool):
        raise ValueError("Expected three finite translation values and Boolean movement options")
    paths = _targets(cmds, objects)
    names = set(paths)
    selected = cmds.ls(selection=True, long=True) or []
    before, expected = {}, {}
    seen = set()
    for path in paths:
        parent = path.rpartition("|")[0]
        while parent:
            if parent in names:
                raise ValueError("Move either a parent or its child, not both")
            parent = parent.rpartition("|")[0]
        ids = cmds.ls(path, uuid=True) or []
        if (not cmds.objectType(path, isAType="transform") or len(ids) != 1
                or ids[0] in seen or len(cmds.ls(path, allPaths=True, long=True) or []) != 1):
            raise ValueError("Expected a unique, non-instanced transform: " + path)
        seen.add(ids[0])
        prior = list(cmds.xform(path, query=True, worldSpace=True, translation=True))
        goal = [float(v + d if relative else d) for v, d in zip(prior, translation)]
        if len(prior) != 3 or not all(isfinite(value) for value in prior + goal):
            raise ValueError("Invalid world position: " + path)
        before[path], expected[path] = prior, goal
        if goal != prior:
            for channel in ("translateX", "translateY", "translateZ"):
                plug = path + "." + channel
                if cmds.listConnections(plug, source=True, destination=False, plugs=True):
                    raise RuntimeError("Maya move would be overwritten by driven animation: " + plug)
                if not cmds.getAttr(plug, settable=True):
                    raise RuntimeError("Cannot move locked transform: " + plug)

    for path in paths:
        if expected[path] != before[path]:
            cmds.xform(path, worldSpace=True, translation=expected[path])
    after = {path: list(cmds.xform(path, query=True, worldSpace=True, translation=True)) for path in paths}
    mismatches = [path for path in paths if len(after[path]) != 3 or any(
        not isfinite(value) or abs(value - goal) > 1e-5 for value, goal in zip(after[path], expected[path])
    )]
    if mismatches:
        raise RuntimeError("Incomplete world-space movement. Inspect these targets before continuing: " + str(mismatches))
    if (cmds.ls(selection=True, long=True) or []) != selected:
        raise RuntimeError("Selection changed during movement. Inspect the scene before continuing.")
    if select_after:
        cmds.select(paths, replace=True)
        selected = cmds.ls(selection=True, long=True) or []
        if len(selected) != len(paths) or set(selected) != names:
            raise RuntimeError("The moved targets could not be selected exactly")
    return {"before_world_positions": before, "after_world_positions": after, "selection": selected}


def translate_imported_meshes(
    objects: list[str], translation: list[float], relative: bool = True,
) -> dict[str, Any]:
    """Move the topmost visible mesh owners supplied by a complete Maya import."""
    import maya.cmds as cmds
    from maya_tools.operation_readback import mesh_motion_targets

    roots, count = mesh_motion_targets(cmds, objects)
    movement = move_world_transforms(roots, translation, relative, select_after=True)
    return {
        "ok": True, "objects": roots, "mesh_count": count, **movement,
        "translation": [float(v) for v in translation], "relative": relative,
    }


__all__ = ["import_fbx", "translate_imported_meshes"]
