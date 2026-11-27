"""Build a disposable skinned carrier from a skeleton-only animation FBX.

Run with mayapy and TC_CARRIER_SOURCE_FBX, TC_CARRIER_OUTPUT_FBX,
TC_CARRIER_RECEIPT. The selected source remains untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import math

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
    # Production animation FBXs frequently include a preview mesh.  The carrier
    # fixture owns its geometry and weights, so remove only imported mesh shape
    # nodes from this disposable Maya scene while preserving joints, hierarchy,
    # animation curves, and the untouched source file on disk.  Deleting parent
    # transforms is unsafe because some DCC exports parent geometry and skeleton
    # under the same root.
    imported_mesh_shapes = cmds.ls(type="mesh", noIntermediate=True, long=True) or []
    if imported_mesh_shapes:
        cmds.delete(imported_mesh_shapes)
    remaining_mesh_shapes = cmds.ls(type="mesh", noIntermediate=True, long=True) or []
    if remaining_mesh_shapes:
        raise RuntimeError(
            f"Unable to isolate animation skeleton; {len(remaining_mesh_shapes)} mesh shapes remain"
        )
    keyed_times = cmds.keyframe(joints, query=True, timeChange=True) or []
    start_frame = float(min(keyed_times)) if keyed_times else float(cmds.playbackOptions(query=True, minTime=True))
    end_frame = float(max(keyed_times)) if keyed_times else float(cmds.playbackOptions(query=True, maxTime=True))
    unit = str(cmds.currentUnit(query=True, time=True) or "film")
    fps_by_unit = {"game": 15.0, "film": 24.0, "pal": 25.0, "ntsc": 30.0,
                   "show": 48.0, "palf": 50.0, "ntscf": 60.0}
    fps = fps_by_unit.get(unit, float(unit.removesuffix("fps")) if unit.endswith("fps") else 24.0)
    short_names = {joint: joint.split("|")[-1].split(":")[-1] for joint in joints}
    body_patterns = (
        ("origin", "root"), ("pelvis", "hips"), ("spine1", "spine_01"),
        ("spine2", "spine_02"), ("spine3", "spine_03"), ("neck1", "neck"), ("head1", "head"),
        ("l_clavicle", "leftshoulder", "l_shoulder"), ("l_upper_arm", "leftarm", "l_arm"),
        ("l_lower_arm", "leftforearm", "l_elbow"), ("l_hand", "leftwrist", "l_wrist"),
        ("r_clavicle", "rightshoulder", "r_shoulder"), ("r_upper_arm", "rightarm", "r_arm"),
        ("r_lower_arm", "rightforearm", "r_elbow"), ("r_hand", "rightwrist", "r_wrist"),
        ("l_upper_leg", "leftupleg", "l_thigh", "l_hip"), ("l_lower_leg", "leftleg", "l_knee"),
        ("l_ankle", "leftfoot", "l_foot"), ("l_toe", "lefttoe"),
        ("r_upper_leg", "rightupleg", "r_thigh", "r_hip"), ("r_lower_leg", "rightleg", "r_knee"),
        ("r_ankle", "rightfoot", "r_foot"), ("r_toe", "righttoe"),
    )
    golden_joints = list(roots)
    for aliases in body_patterns:
        match = next((joint for joint, name in short_names.items()
                      if any(alias in name.casefold() for alias in aliases)), None)
        if match:
            golden_joints.append(match)
    golden_stride = max(1, len(joints) // 12)
    golden_joints = list(dict.fromkeys([*golden_joints, *joints[::golden_stride], joints[-1]]))
    golden_names = [short_names[joint] for joint in golden_joints]
    pose_samples = []
    for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
        frame = start_frame + (end_frame - start_frame) * fraction
        cmds.currentTime(frame, edit=True, update=True)
        positions = {
            name: [float(value) for value in cmds.xform(joint, query=True, worldSpace=True, translation=True)]
            for name, joint in zip(golden_names, golden_joints)
        }
        if not all(math.isfinite(value) for position in positions.values() for value in position):
            raise RuntimeError(f"Non-finite golden pose at frame {frame}")
        pose_samples.append({"normalized_time": fraction, "source_frame": frame, "positions": positions})
    # Give Unreal representative weighted geometry across the hierarchy.  A
    # single root-weighted cube imports as a SkeletalMesh but cannot generate a
    # meaningful PhysicsAsset, which made the old carrier a false parity test.
    stride = max(1, len(joints) // 32)
    sampled_joints = list(dict.fromkeys([*joints[::stride], joints[-1]]))
    pieces = []
    for index, joint in enumerate(sampled_joints):
        position = cmds.xform(joint, query=True, worldSpace=True, translation=True)
        piece = cmds.polyCube(name=f"TCPhysicsCarrierPart{index:02d}", width=1.0, height=1.0, depth=1.0)[0]
        cmds.xform(piece, worldSpace=True, translation=position)
        pieces.append(piece)
    mesh = cmds.polyUnite(pieces, name="TCAnimationSkeletonCarrier", constructionHistory=False)[0]
    cmds.skinCluster(joints, mesh, toSelectedBones=True, normalizeWeights=1, maximumInfluences=4)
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
        "carrier_piece_count": len(pieces),
        "carrier_joint_count": len(joints),
        "source_mesh_shapes_removed": len(imported_mesh_shapes),
        "joint_names": [short_names[joint] for joint in joints],
        "animation": {
            "start_frame": start_frame, "end_frame": end_frame, "fps": fps,
            "duration_seconds": max(0.0, end_frame - start_frame) / fps,
            "golden_bones": golden_names, "golden_pose_samples": pose_samples,
        },
        "maya_version": cmds.about(version=True),
    }
    receipt.parent.mkdir(parents=True, exist_ok=True)
    receipt.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
    print("TC_ANIMATION_CARRIER=" + json.dumps(proof))


try:
    main()
finally:
    maya.standalone.uninitialize()
