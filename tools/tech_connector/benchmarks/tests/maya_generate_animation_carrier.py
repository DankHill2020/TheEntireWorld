"""Build a disposable skinned carrier from a skeleton-only animation FBX.

Run with mayapy and TC_CARRIER_SOURCE_FBX, TC_CARRIER_OUTPUT_FBX,
TC_CARRIER_RECEIPT. The selected source remains untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import maya.standalone

maya.standalone.initialize(name="python")
from maya import cmds, mel  # noqa: E402


def main() -> None:
    source = Path(os.environ["TC_CARRIER_SOURCE_FBX"]).resolve()
    output = Path(os.environ["TC_CARRIER_OUTPUT_FBX"]).resolve()
    receipt = Path(os.environ["TC_CARRIER_RECEIPT"]).resolve()
    if not source.is_file() or source.suffix.lower() != ".fbx":
        raise FileNotFoundError(source)
    for path in (output, receipt):
        if path.exists() or path == source:
            raise FileExistsError(f"Refusing existing or aliased carrier output: {path}")
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    cmds.file(new=True, force=True)
    cmds.loadPlugin("fbxmaya", quiet=True)
    mel.eval("FBXResetImport;")
    mel.eval('FBXImport -f "{}";'.format(source.as_posix()))
    joints = cmds.ls(type="joint", long=True) or []
    roots = [joint for joint in joints if not cmds.listRelatives(joint, parent=True, type="joint")]
    if len(joints) < 17 or len(roots) != 1:
        raise RuntimeError(f"Expected one complete skeleton: {len(joints)} joints, {len(roots)} roots")
    if cmds.ls(type="mesh", noIntermediate=True):
        raise RuntimeError("Source FBX is not skeleton-only")
    mesh = cmds.polyCube(name="TCAnimationSkeletonCarrier", width=0.1, height=0.1, depth=0.1)[0]
    cmds.skinCluster(roots[0], mesh, toSelectedBones=True, normalizeWeights=1)
    cmds.select(roots[0], mesh, replace=True)
    mel.eval("FBXResetExport;")
    mel.eval("FBXExportSkins -v true;")
    mel.eval("FBXExportShapes -v false;")
    mel.eval("FBXExportBakeComplexAnimation -v false;")
    mel.eval("FBXExportInputConnections -v false;")
    mel.eval('FBXExport -f "{}" -s;'.format(output.as_posix()))
    if not output.is_file() or output.stat().st_size == 0:
        raise RuntimeError("Carrier FBX was not exported")
    if hashlib.sha256(source.read_bytes()).hexdigest() != before:
        raise RuntimeError("Source FBX changed during carrier generation")
    proof = {
        "schema": "tech_connector.maya_animation_carrier.v1",
        "source_fbx": str(source),
        "source_sha256": before,
        "carrier_fbx": str(output),
        "carrier_sha256": hashlib.sha256(output.read_bytes()).hexdigest(),
        "joint_count": len(joints),
        "root_joint": roots[0].split("|")[-1],
        "mesh": mesh,
        "maya_version": cmds.about(version=True),
    }
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    print("TC_ANIMATION_CARRIER=" + json.dumps(proof))


try:
    main()
finally:
    maya.standalone.uninitialize()
