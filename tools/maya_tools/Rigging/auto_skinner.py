"""
auto_skinner.py

First-pass automatic skin weighting for Maya.

Design goal:
    mesh + skeleton -> connected surface solve -> validated skinCluster

This is a practical starting point, not a final deformation solver. It gives a
repeatable base bind that can be improved later with region masks, pose tests,
and joint-specific polish rules.
"""

from __future__ import annotations

from array import array
import hashlib
import json
import math
import os
import uuid
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

import maya.cmds as cmds
import maya.api.OpenMaya as om


DEFAULT_MAX_INFLUENCES = 4
DEFAULT_BIND_METHOD = 0
GEODESIC_VOXEL_BIND_METHOD = 3


BindSegment = Tuple[str, str, om.MVector, om.MVector]
WeightList = List[Tuple[str, float]]


IGNORE_WEIGHT_JOINT_TERMS = (
    "_tip",
    "end",
    "ikh",
    "ik_",
    "fk_",
    "driver",
    "ctrl",
    "fol",
)


def _as_mesh_transform(node: str) -> str:
    if not node or not cmds.objExists(node):
        cmds.error("Mesh does not exist: {0}".format(node))

    if cmds.nodeType(node) == "mesh":
        parent = cmds.listRelatives(node, parent=True, fullPath=False) or []
        if not parent:
            cmds.error("Mesh shape has no transform parent: {0}".format(node))
        return parent[0]

    shapes = cmds.listRelatives(node, shapes=True, noIntermediate=True, fullPath=False) or []
    mesh_shapes = [s for s in shapes if cmds.nodeType(s) == "mesh"]
    if not mesh_shapes:
        cmds.error("Selected object is not a mesh transform: {0}".format(node))
    return node


def find_skin_cluster(mesh: str) -> Optional[str]:
    mesh = _as_mesh_transform(mesh)
    history = cmds.listHistory(mesh) or []
    skins = cmds.ls(history, type="skinCluster") or []
    return skins[0] if skins else None


def get_joint_position(joint: str) -> om.MVector:
    selection=om.MSelectionList();selection.add(joint)
    return om.MTransformationMatrix(selection.getDagPath(0).inclusiveMatrix()).translation(om.MSpace.kWorld)


def _world_vertex_position(vertex):
    selection=om.MSelectionList();selection.add(vertex)
    path,component=selection.getComponent(0)
    point=om.MItMeshVertex(path,component).position(om.MSpace.kWorld)
    return om.MVector(point.x,point.y,point.z)


def _short_name(node: str) -> str:
    return node.split("|")[-1].split(":")[-1]


def _find_joint_by_terms(joints: Sequence[str], terms: Sequence[str]) -> Optional[str]:
    for joint in joints:
        name = _short_name(joint).lower()
        if all(term in name for term in terms):
            return joint
    return None


def _find_first_existing_joint(joints: Sequence[str], term_sets: Sequence[Sequence[str]]) -> Optional[str]:
    for terms in term_sets:
        joint = _find_joint_by_terms(joints, terms)
        if joint:
            return joint
    return None


def get_skin_joints(root_joint: str, include_ignored: bool = False) -> List[str]:
    if not root_joint or not cmds.objExists(root_joint):
        cmds.error("Root joint does not exist: {0}".format(root_joint))

    from maya_tools.Rigging.skin_quality import unique_node
    root_joint = unique_node(root_joint, 'joint')
    descendants = cmds.listRelatives(root_joint, allDescendents=True, type="joint", fullPath=True) or []
    descendants.reverse()
    joints = [root_joint] + descendants

    if include_ignored:
        return joints

    filtered = []
    for joint in joints:
        low = _short_name(joint).lower()
        import re
        if set(re.split(r'[^a-z]+',low)).intersection({'tip','end','ikh','ik','fk','driver','ctrl','fol'}):
            continue
        filtered.append(joint)

    return filtered


def build_bone_segments(joints: Sequence[str]) -> List[Tuple[str, str]]:
    joint_set = set(joints)
    segments = []

    for parent in joints:
        children = cmds.listRelatives(parent, children=True, type="joint", fullPath=True) or []
        for child in children:
            if child in joint_set:
                segments.append((parent, child))

    return segments


def build_cached_bone_segments(joints: Sequence[str]) -> List[BindSegment]:
    position_cache = {joint: get_joint_position(joint) for joint in joints}
    return [
        (parent, child, position_cache[parent], position_cache[child])
        for parent, child in build_bone_segments(joints)
    ]


def closest_point_on_segment(point: om.MVector, a: om.MVector, b: om.MVector) -> Tuple[om.MVector, float]:
    ab = b - a
    length_sq = ab * ab

    if length_sq <= 0.000001:
        return a, 0.0

    t = ((point - a) * ab) / length_sq
    t = max(0.0, min(1.0, t))
    return a + (ab * t), t


def get_mesh_vertices(mesh: str) -> List[str]:
    mesh = _as_mesh_transform(mesh)
    return cmds.ls("{0}.vtx[*]".format(mesh), flatten=True) or []


def normalize_and_limit_weights(weights: WeightList, max_influences: int = DEFAULT_MAX_INFLUENCES) -> WeightList:
    merged: Dict[str, float] = {}
    for joint, value in weights:
        if not joint or value <= 0.0:
            continue
        merged[joint] = merged.get(joint, 0.0) + float(value)

    top = sorted(merged.items(), key=lambda item: item[1], reverse=True)[:max_influences]
    total = sum(value for _, value in top) or 1.0
    return [(joint, value / total) for joint, value in top]


def build_default_shoulder_profile(joints: Sequence[str]) -> dict:
    profile = {"sides": {}}
    spine = _find_first_existing_joint(
        joints,
        [
            ("spine_04",),
            ("spine4",),
            ("spine_03",),
            ("spine3",),
            ("spine",),
        ],
    )

    for side in ("l", "r"):
        clavicle = _find_first_existing_joint(joints, [(side, "clavicle"), (side, "shoulder")])
        upperarm = _find_first_existing_joint(joints, [(side, "upperarm"), (side, "upper", "arm")])
        lowerarm = _find_first_existing_joint(joints, [(side, "lowerarm"), (side, "forearm"), (side, "lower", "arm")])
        if not upperarm:
            continue

        weights = []
        weights.append((upperarm, 0.65))
        if clavicle:
            weights.append((clavicle, 0.25))
        if spine:
            weights.append((spine, 0.10))

        radius = 1.0
        if lowerarm and cmds.objExists(lowerarm):
            radius = max((get_joint_position(lowerarm) - get_joint_position(upperarm)).length() * 0.45, 0.001)

        profile["sides"][side] = {
            "center_joint": upperarm,
            "radius": radius,
            "weights": dict(normalize_and_limit_weights(weights)),
        }

    return profile


def save_shoulder_profile(profile: dict, path: str) -> str:
    folder = os.path.dirname(os.path.normpath(path))
    if folder and not os.path.exists(folder):
        os.makedirs(folder)
    with open(path, "w") as handle:
        json.dump(profile, handle, indent=2, sort_keys=True)
    return path


def load_shoulder_profile(path: str) -> dict:
    with open(path, "r") as handle:
        return json.load(handle)


def _vertex_weight_for_joint(skin: str, vertex: str, joint: str) -> float:
    try:
        value = cmds.skinPercent(skin, vertex, query=True, transform=joint)
        if isinstance(value, (list, tuple)):
            return float(value[0]) if value else 0.0
        return float(value or 0.0)
    except Exception:
        return 0.0


def learn_shoulder_profile_from_skin(
    mesh: str,
    root_joint: str = "origin",
    radius_scale: float = 0.45,
    min_vertices: int = 6,
) -> dict:
    mesh = _as_mesh_transform(mesh)
    skin = find_skin_cluster(mesh)
    if not skin:
        cmds.error("No skinCluster found on {0}".format(mesh))

    joints = get_skin_joints(root_joint)
    vertices = get_mesh_vertices(mesh)
    profile = build_default_shoulder_profile(joints)
    learned = {"sides": {}}

    for side, side_profile in profile.get("sides", {}).items():
        center_joint = side_profile.get("center_joint")
        if not center_joint or not cmds.objExists(center_joint):
            continue
        center = get_joint_position(center_joint)
        radius = max(float(side_profile.get("radius", 1.0)) * float(radius_scale), 0.001)
        influence_names = list(side_profile.get("weights", {}).keys())
        sums = {joint: 0.0 for joint in influence_names}
        count = 0

        for vertex in vertices:
            pos = _world_vertex_position(vertex)
            if (pos - center).length() > radius:
                continue
            count += 1
            for joint in influence_names:
                sums[joint] += _vertex_weight_for_joint(skin, vertex, joint)

        if count < min_vertices:
            learned["sides"][side] = side_profile
            continue

        averaged = [(joint, value / float(count)) for joint, value in sums.items()]
        learned["sides"][side] = {
            "center_joint": center_joint,
            "radius": radius,
            "weights": dict(normalize_and_limit_weights(averaged)),
            "sample_count": count,
        }

    return learned


def learn_shoulder_profile_from_selected(
    root_joint: str = "origin",
    output_path: Optional[str] = None,
    radius_scale: float = 0.45,
) -> dict:
    selection = cmds.ls(selection=True, long=False) or []
    if not selection:
        cmds.error("Select a corrected skinned mesh first.")

    profile = learn_shoulder_profile_from_skin(
        _as_mesh_transform(selection[0]),
        root_joint=root_joint,
        radius_scale=radius_scale,
    )
    if output_path:
        save_shoulder_profile(profile, output_path)
    return profile


def apply_shoulder_profile_to_weights(
    pos: om.MVector,
    weights: WeightList,
    shoulder_profile: Optional[dict],
    blend_strength: float,
    max_influences: int,
) -> WeightList:
    if not shoulder_profile or blend_strength <= 0.0:
        return weights

    current = dict(weights)
    blended = dict(current)

    for side_profile in (shoulder_profile.get("sides") or {}).values():
        center_joint = side_profile.get("center_joint")
        if not center_joint or not cmds.objExists(center_joint):
            continue
        radius = max(float(side_profile.get("radius", 0.0)), 0.001)
        distance = (pos - get_joint_position(center_joint)).length()
        if distance > radius:
            continue

        falloff = 1.0 - (distance / radius)
        influence = max(0.0, min(1.0, blend_strength * falloff * falloff))
        target_weights = side_profile.get("weights") or {}
        for joint, target in target_weights.items():
            if not cmds.objExists(joint):
                continue
            blended[joint] = (blended.get(joint, 0.0) * (1.0 - influence)) + (float(target) * influence)

    return normalize_and_limit_weights(list(blended.items()), max_influences=max_influences)


def apply_shoulder_profile_to_skin(
    mesh: str,
    skin: str,
    shoulder_profile: Optional[dict],
    blend_strength: float = 0.35,
    max_influences: int = DEFAULT_MAX_INFLUENCES,
) -> None:
    if not shoulder_profile or blend_strength <= 0.0:
        return

    influence_joints = cmds.skinCluster(skin, query=True, influence=True) or []
    vertices = get_mesh_vertices(mesh)
    zero_weights = [(joint, 0.0) for joint in influence_joints]

    for vertex in vertices:
        pos = _world_vertex_position(vertex)
        current = [(joint, _vertex_weight_for_joint(skin, vertex, joint)) for joint in influence_joints]
        weights = apply_shoulder_profile_to_weights(
            pos,
            normalize_and_limit_weights(current, max_influences=max_influences),
            shoulder_profile,
            blend_strength,
            max_influences,
        )
        if not weights:
            continue
        cmds.skinPercent(skin, vertex, transformValue=zero_weights, normalize=False)
        cmds.skinPercent(skin, vertex, transformValue=weights, normalize=True)


def resolve_shoulder_profile(
    shoulder_profile: Optional[object],
    joints: Sequence[str],
) -> Optional[dict]:
    if shoulder_profile is None:
        return None
    if isinstance(shoulder_profile, str):
        if shoulder_profile.lower() == "default":
            return build_default_shoulder_profile(joints)
        return load_shoulder_profile(shoulder_profile)
    if isinstance(shoulder_profile, dict):
        return shoulder_profile
    cmds.warning("Unsupported shoulder profile type: {0}".format(type(shoulder_profile)))
    return None


def bind_mesh(
    mesh: str,
    joints: Sequence[str],
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    replace_existing: bool = False,
    bind_method: int = DEFAULT_BIND_METHOD,
) -> str:
    mesh = _as_mesh_transform(mesh)
    existing = find_skin_cluster(mesh)

    if existing and not replace_existing:
        return existing

    if existing and replace_existing:
        cmds.delete(existing)

    if not joints:
        cmds.error("No skin joints were provided.")

    skin = cmds.skinCluster(
        list(joints),
        mesh,
        toSelectedBones=True,
        bindMethod=bind_method,
        skinMethod=0,
        normalizeWeights=1,
        maximumInfluences=max_influences,
        obeyMaxInfluences=True,
        name="{0}_skinCluster".format(mesh.split("|")[-1]),
    )[0]

    return skin


def run_geodesic_voxel_bind(
    skin_cluster: str,
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    falloff: float = 0.0,
    voxel_resolution: int = 256,
    validate_voxels: bool = True,
) -> bool:
    if not skin_cluster or not cmds.objExists(skin_cluster):
        return False

    try:
        cmds.geomBind(
            skin_cluster,
            bindMethod=GEODESIC_VOXEL_BIND_METHOD,
            falloff=falloff,
            maxInfluences=max_influences,
            geodesicVoxelParams=[voxel_resolution, validate_voxels],
        )
        return True
    except Exception as exc:
        cmds.warning("Geodesic voxel bind failed for {0}: {1}".format(skin_cluster, exc))
        return False


def solve_vertex_weights(
    vertex: str,
    segments: Sequence[Tuple[str, str]],
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    falloff_power: float = 2.0,
) -> List[Tuple[str, float]]:
    cached_segments = [
        (parent, child, get_joint_position(parent), get_joint_position(child))
        for parent, child in segments
    ]
    return solve_vertex_weights_from_position(
        _world_vertex_position(vertex),
        cached_segments,
        max_influences=max_influences,
        falloff_power=falloff_power,
    )


def solve_vertex_weights_from_position(
    pos: om.MVector,
    segments: Sequence[BindSegment],
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    falloff_power: float = 2.0,
) -> List[Tuple[str, float]]:
    weighted: Dict[str, float] = {}

    for parent, child, a, b in segments:
        closest, t = closest_point_on_segment(pos, a, b)
        distance = max((pos - closest).length(), 0.0001)

        score = 1.0 / (distance ** falloff_power)
        weighted[parent] = weighted.get(parent, 0.0) + score * (1.0 - t)
        weighted[child] = weighted.get(child, 0.0) + score * t

    if not weighted:
        return []

    top = sorted(weighted.items(), key=lambda item: item[1], reverse=True)[:max_influences]
    total = sum(value for _, value in top) or 1.0
    return [(joint, value / total) for joint, value in top]


def apply_auto_weights(
    mesh: str,
    root_joint: str,
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    replace_existing_skin: bool = False,
    falloff_power: float = 2.0,
    bind_method: int = DEFAULT_BIND_METHOD,
    custom_distance_weights: bool = True,
    geodesic_voxel_falloff: float = 0.0,
    geodesic_voxel_resolution: int = 256,
    shoulder_profile: Optional[object] = None,
    shoulder_blend_strength: float = 0.0,
) -> str:
    mesh = _as_mesh_transform(mesh)
    joints = get_skin_joints(root_joint)
    segments = build_cached_bone_segments(joints)
    resolved_shoulder_profile = resolve_shoulder_profile(shoulder_profile, joints)

    if custom_distance_weights and not segments:
        cmds.error("No valid bone segments found under: {0}".format(root_joint))

    skin = bind_mesh(
        mesh,
        joints,
        max_influences=max_influences,
        replace_existing=replace_existing_skin,
        bind_method=bind_method,
    )

    if not custom_distance_weights:
        if bind_method == GEODESIC_VOXEL_BIND_METHOD:
            run_geodesic_voxel_bind(
                skin,
                max_influences=max_influences,
                falloff=geodesic_voxel_falloff,
                voxel_resolution=geodesic_voxel_resolution,
            )
        apply_shoulder_profile_to_skin(
            mesh,
            skin,
            resolved_shoulder_profile,
            blend_strength=shoulder_blend_strength,
            max_influences=max_influences,
        )
        cmds.skinCluster(skin, edit=True, forceNormalizeWeights=True)
        return skin

    vertices = get_mesh_vertices(mesh)

    cmds.progressWindow(
        title="Auto Skinning",
        progress=0,
        maxValue=max(len(vertices), 1),
        status="Solving skin weights...",
        isInterruptable=True,
    )

    try:
        zero_weights = [(joint, 0.0) for joint in joints]

        for index, vertex in enumerate(vertices):
            if cmds.progressWindow(query=True, isCancelled=True):
                break

            pos = _world_vertex_position(vertex)
            weights = solve_vertex_weights_from_position(
                pos,
                segments,
                max_influences=max_influences,
                falloff_power=falloff_power,
            )
            weights = apply_shoulder_profile_to_weights(
                pos,
                weights,
                resolved_shoulder_profile,
                shoulder_blend_strength,
                max_influences,
            )

            if not weights:
                continue

            cmds.skinPercent(skin, vertex, transformValue=zero_weights, normalize=False)
            cmds.skinPercent(skin, vertex, transformValue=weights, normalize=True)

            if index % 25 == 0:
                cmds.progressWindow(edit=True, progress=index)

    finally:
        cmds.progressWindow(endProgress=True)

    cmds.skinCluster(skin, edit=True, forceNormalizeWeights=True)
    return skin


def smooth_skin_weights(mesh: str, iterations: int = 2) -> Optional[str]:
    mesh = _as_mesh_transform(mesh)
    skin = find_skin_cluster(mesh)
    if not skin:
        cmds.warning("No skinCluster found on {0}".format(mesh))
        return None

    cmds.select(mesh, replace=True)
    for _ in range(max(0, int(iterations))):
        try:
            cmds.SmoothSkinWeights()
        except Exception:
            # Available as a runtime command in many Maya installs, but not all.
            break

    return skin


def auto_skin_mesh(
    mesh: str,
    root_joint: str = "origin",
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    smooth_iterations: int = 2,
    replace_existing_skin: bool = False,
    falloff_power: float = 2.0,
    bind_method: int = DEFAULT_BIND_METHOD,
    custom_distance_weights: bool = True,
    geodesic_voxel_falloff: float = 0.0,
    geodesic_voxel_resolution: int = 256,
    shoulder_profile: Optional[object] = None,
    shoulder_blend_strength: float = 0.0,
) -> str:
    if custom_distance_weights and bind_method == DEFAULT_BIND_METHOD and not replace_existing_skin and not shoulder_blend_strength:
        # Keep the established UI callable on the same reviewed bulk path.
        # Geodesic binding and learned shoulder-profile modes retain their
        # specialist implementations below.
        return auto_skin(mesh,root_joint=root_joint,max_influences=max_influences,
            smooth_iterations=smooth_iterations,falloff=falloff_power,
            overwrite_existing_weights=False)['skin_cluster']
    skin = apply_auto_weights(
        mesh=mesh,
        root_joint=root_joint,
        max_influences=max_influences,
        replace_existing_skin=replace_existing_skin,
        falloff_power=falloff_power,
        bind_method=bind_method,
        custom_distance_weights=custom_distance_weights,
        geodesic_voxel_falloff=geodesic_voxel_falloff,
        geodesic_voxel_resolution=geodesic_voxel_resolution,
        shoulder_profile=shoulder_profile,
        shoulder_blend_strength=shoulder_blend_strength,
    )

    if smooth_iterations:
        smooth_skin_weights(mesh, iterations=smooth_iterations)

    return skin


def auto_skin_selected(
    root_joint: str = "origin",
    max_influences: int = DEFAULT_MAX_INFLUENCES,
    smooth_iterations: int = 2,
    replace_existing_skin: bool = False,
    falloff_power: float = 2.0,
    bind_method: int = DEFAULT_BIND_METHOD,
    custom_distance_weights: bool = True,
    geodesic_voxel_falloff: float = 0.0,
    geodesic_voxel_resolution: int = 256,
    shoulder_profile: Optional[object] = None,
    shoulder_blend_strength: float = 0.0,
) -> str:
    selection = cmds.ls(selection=True, long=False) or []
    if not selection:
        cmds.error("Select a mesh first, or pass a mesh explicitly to auto_skin_mesh().")

    mesh = _as_mesh_transform(selection[0])
    return auto_skin_mesh(
        mesh=mesh,
        root_joint=root_joint,
        max_influences=max_influences,
        smooth_iterations=smooth_iterations,
        replace_existing_skin=replace_existing_skin,
        falloff_power=falloff_power,
        bind_method=bind_method,
        custom_distance_weights=custom_distance_weights,
        geodesic_voxel_falloff=geodesic_voxel_falloff,
        geodesic_voxel_resolution=geodesic_voxel_resolution,
        shoulder_profile=shoulder_profile,
        shoulder_blend_strength=shoulder_blend_strength,
    )


def _body_drivers(root_joint):
    return _root_palette(root_joint)[0]


def _root_palette(root_joint):
    """A full studio template contains controls and hundreds of facial points.

    Restrict implicit body binding to deforming body and articulated finger
    joints. A caller can still supply an explicit list for detailed work.
    """
    from maya_tools.Rigging.placement.joint_mapping import is_studio_template_skeleton
    from maya_tools.Rigging.placement.skeleton_layout import TEMPLATE_CORE_JOINTS

    root = root_joint.rsplit('|', 1)[-1]
    namespace = root.rpartition(':')[0]
    joints = get_skin_joints(root_joint)
    if not is_studio_template_skeleton(root_joint, namespace):
        return joints, False
    roles = {value for key, value in TEMPLATE_CORE_JOINTS.items()
             if key != 'origin' and not value.lower().endswith('tip')}
    roles.add('neck2')
    roles.update(f'{side}_{digit}_{i:02d}' for side in ('l', 'r')
                 for digit in ('thumb', 'index', 'middle', 'ring', 'pinky')
                 for i in range(1, 4 if digit == 'thumb' else 5))
    prefix = namespace + ':' if namespace else ''
    qualified = {prefix + name for name in roles}
    return [j for j in joints if j.rsplit('|', 1)[-1] in qualified], True


def _surface_weights(node, fn, joints, regions, max_influences, falloff, smooth_iterations):
    """Seed nearest bones, then propagate along permitted mesh edges only."""
    from tech_connector.game_engine.deformation.skinning_tool_service import (
        SkinInfluence, auto_skin_cluster,
    )

    # The nearest included ancestor may be above a non-deforming helper.
    # Never connect independent roots by name or straight-line proximity.
    selected = set(joints)
    influences = []
    for joint in joints:
        parent = joint.rpartition('|')[0]
        while parent and parent not in selected:
            parent = parent.rpartition('|')[0]
        position = get_joint_position(joint)
        influences.append(SkinInfluence(joint, tuple(position), metadata={'parent_id': parent}))

    points = fn.getPoints(om.MSpace.kWorld)
    vertices = [(p.x, p.y, p.z) for p in points]
    counts, indices = fn.getVertices()
    faces = []
    offset = 0
    for count in counts:
        faces.append(tuple(indices[offset:offset + count]))
        offset += count
    result = auto_skin_cluster(
        mesh_id=node, vertices=vertices, faces=faces, influences=influences,
        max_influences=max_influences, region_influences=regions,
        falloff=falloff, smooth_iterations=smooth_iterations, prune_threshold=0.0,
    )
    if not result.ok or result.cluster is None or result.cluster.vertex_count != len(vertices):
        raise RuntimeError("The surface solver did not return one weight row per vertex")
    return result.cluster.vertex_weights, vertices, influences


def _studio_digit_weights(fit, points, triangles, rows):
    """Refine a new bind only where the measured hand agrees with the live joints."""
    import numpy as np
    from tech_connector.game_engine.authoring.character_digits import (
        fit_character_digits, refine_digit_weights,
    )

    # The production palette omits tip markers. Infer the caps on an
    # independent copy and use only existing Maya pivots for actual weights.
    slots = dict(fit['slots'])
    positions = dict(fit['positions'])
    parents = dict(fit['parents'])
    digits = ('Thumb', 'Index', 'Middle', 'Ring', 'Pinky')
    for side in ('Left', 'Right'):
        for digit in digits:
            role = side + 'Hand' + digit
            if not all(role + str(i) in slots for i in (1, 2, 3)):
                continue
            penultimate, last = slots[role + '2'], slots[role + '3']
            cap = role + '4'
            slots[cap] = cap
            parents[cap] = last
            positions[cap] = 2.*positions[last] - positions[penultimate]
    probe = dict(fit, slots=slots, positions=positions, parents=parents, joints=[])
    hands = fit_character_digits(probe, points, triangles)['hands']
    for side, hand in list(hands.items()):
        for finger in hand.values():
            chain = finger['chain']
            length = np.linalg.norm(np.subtract(positions[chain[0]], positions[chain[-1]]))
            if any(np.linalg.norm(positions[k] - fit['positions'][k]) > .10*length for k in chain[:-1]):
                del hands[side]
                break
    if not hands:
        return rows, {}, {}
    positions.update(fit['positions'])
    from tech_connector.game_engine.authoring.character_digits import finger_test_poses, thumb_test_poses
    # A shared finger curl can hide strain at the thumb-index web. Exercise
    # opposition with the other fingers still, on the same live bind pivots.
    poses = finger_test_poses(probe)
    poses.update(thumb_test_poses(probe))
    return refine_digit_weights(probe, points, triangles, rows, set()), hands, poses


def _check_studio_bends(fit, points, triangles, rows, support):
    """Condition only a new, complete four-weight bind in the measured body frame."""
    from tech_connector.game_engine.authoring.character_limbs import character_test_poses, solve_character_pose
    from tech_connector.game_engine.deformation.character_binding import (
        _Surface, _anchor_torso, _check_transitions, _condition_bends, _matrix_table, _test,
    )
    from tech_connector.game_engine.deformation.character_junctions import junction_probes
    from tech_connector.game_engine.deformation.character_motion import share_motion_samples

    roles = {'Hips', 'Spine1', 'Spine3'}
    roles.update(side + part for side in ('Left', 'Right')
                 for part in ('Arm', 'ForeArm', 'Hand', 'UpLeg', 'Leg', 'Foot'))
    if not roles.issubset(fit['slots']):
        return dict(edited_vertices=0, skipped='incomplete limb or spine mapping')
    surface = _Surface.from_mesh(points, triangles)
    names = {key: i for i, key in enumerate(fit['positions'])}
    original = [rows[i] for i in range(len(points))]
    candidate, hands, curls = _studio_digit_weights(fit, points, triangles, original)
    tests = character_test_poses(fit)
    tests.update(curls)
    poses = {label: solve_character_pose(fit, pose)['matrices'] for label, pose in tests.items()}
    tables = {key: _matrix_table(names, matrices) for key, matrices in poses.items()}
    with share_motion_samples():
        probes = junction_probes(fit, points)
        if probes is not None:
            # The top guide is a distance reference only. Let the final
            # deforming vertebra take the thoracic load instead.
            candidate = _anchor_torso(candidate, probes, support, {fit['slots']['Spine3']})
        proposal, stress = _condition_bends(fit, surface, names, candidate, tables, set())
        changed = [i for i, row in enumerate(proposal) if row != original[i]]
        # This is the first pose check of this Maya bind. Include every
        # face, even on limbs that needed no edits.
        measured = _test(surface, names, tables, proposal, support, probes)
        verified, _ = _check_transitions(fit, surface, names, proposal, poses, measured)
        if not verified['ok']:
            return dict(edited_vertices=0, probes=stress, rejected=verified['issues'])
        for i in changed:
            rows[i] = proposal[i]
        return dict(edited_vertices=len(changed), probes=stress, measured_hands=sorted(hands))


def _taper_studio_rows(vertices, influences, rows, regions, limit, *, mesh=None, report=None):
    """Apply native biped distance and sidedness limits to automatic rows."""
    try:
        import numpy as np
    except ImportError:
        return False
    from tech_connector.game_engine.authoring.studio_biped import _studio_roles
    from tech_connector.game_engine.deformation.character_binding import _body_influences, _locality
    from tech_connector.game_engine.deformation.skinning_tool_service import normalize_skin_weights

    # Use the live skeleton rather than loading an authored template. Align
    # the leg and spine axes for the native Y-up anatomical checks.
    paths = {_short_name(j.name): j.name for j in influences}
    if len(paths) != len(influences) or not {'pelvis', 'neck1', 'l_thigh', 'r_thigh'} <= paths.keys():
        return False
    positions = {j.name: np.asarray(j.position) for j in influences}
    x = positions[paths['l_thigh']] - positions[paths['r_thigh']]
    y = positions[paths['neck1']] - positions[paths['pelvis']]
    z = np.cross(x, y)
    if min(np.linalg.norm(x), np.linalg.norm(z)) < 1.e-8:
        return False
    # In a neutral standing pose the spine may lean forward. Respect the
    # scene's vertical when it agrees with the fitted trunk. Keep a local
    # frame for characters rotated onto another axis.
    up = np.eye(3)[1 if cmds.upAxis(query=True, axis=True) == 'y' else 2]
    x /= np.linalg.norm(x)
    if abs(y @ up) > .98 * np.linalg.norm(y) and abs(x @ up) < .2:
        z = np.cross(x, up * np.sign(y @ up))
    z /= np.linalg.norm(z)
    basis = np.column_stack((x, np.cross(z, x), z))
    slots = {slot: paths[j] for j, slot in _studio_roles()[0].items() if j in paths}
    fit = dict(family='biped', slots=slots, positions={k: p @ basis for k, p in positions.items()},
               parents={j.name: j.metadata['parent_id'] for j in influences})
    # Keep a non-deforming upper spine pivot as a distance reference.
    # Giving that pivot weights would add an unnecessary skin influence.
    if 'l_clavicle' in paths:
        pivot = paths['l_clavicle'].rpartition('|')[0]
        if _short_name(pivot) == 'spine5_Tip' and pivot.rpartition('|')[0] == paths.get('spine5'):
            fit['positions'][pivot] = np.asarray(tuple(get_joint_position(pivot))) @ basis
            fit['slots']['Spine3'] = pivot
            fit['parents'][pivot] = paths['spine5']
            for joint in positions:
                if joint.rpartition('|')[0] == pivot:
                    fit['parents'][joint] = pivot
    points = np.asarray(vertices) @ basis
    support = _locality(fit, points, _body_influences(fit, set()))
    ids, costs, _ = support
    if costs is None:
        return False
    # Native _trim_envelopes uses a fixed four-driver budget. Keep the
    # requested Maya budget and leave artist-defined regions untouched.
    for index, row in rows.items():
        if index in regions:
            continue
        votes = {k: w * max(0., min(1., 2. * (1. - costs[index, ids[k]]))) for k, w in row.items()}
        rows[index] = normalize_skin_weights(votes, max_influences=limit) or row
    if mesh is not None and not regions and limit == 4 and report is not None:
        _, indices = mesh.getTriangles()
        triangles = np.asarray(list(indices), dtype=int).reshape(-1, 3)
        report.update(_check_studio_bends(fit, points, triangles, rows, support))
    return True


def _preserve_fixed(rows, vertex_count, path, cluster, influences, fixed, regions, limit):
    """Keep artist locks and influences outside the requested solve unchanged."""
    from maya_tools.Rigging import skin_quality as quality
    from tech_connector.game_engine.deformation.skinning_tool_service import normalize_skin_weights

    fixed_names = {influences[j] for j in fixed}
    for batch, weights in quality._weight_blocks(path, cluster, vertex_count, len(influences)):
        for i, vertex in enumerate(batch):
            if vertex not in rows:
                continue
            row = {k: w for k, w in rows[vertex].items() if k not in fixed_names}
            base = i * len(influences)
            retained = {influences[j]: weights[base + j] for j in fixed if weights[base + j]}
            if any(not math.isfinite(w) or w < 0 for w in retained.values()):
                raise ValueError('Invalid protected skin weight')
            if vertex in regions and any(k not in regions[vertex] for k in retained):
                raise ValueError('A region mask conflicts with a protected influence')
            total = sum(retained.values())
            slots = limit - len(retained)
            if total > 1 + 1.e-8 or slots < 0:
                raise ValueError('Protected weights conflict with normalization or the influence limit')
            if total < 1 - 1.e-8:
                if slots < 1 or not row:
                    raise ValueError('No unlocked influence can fill the remaining skin weight')
                free = normalize_skin_weights(row, max_influences=slots)
                retained.update({k: w * (1.0 - total) for k, w in free.items()})
            rows[vertex] = retained


def _dense_batches(plan, order):
    """Only materialize complete Maya rows at the native command boundary."""
    from maya_tools.Rigging import skin_quality as quality

    columns = {name: i for i, name in enumerate(order)}
    size = min(quality.MAX_WEIGHT_VALUES, 262144) // len(order)
    if size < 1:
        raise ValueError('The influence count exceeds the native skin batch limit')
    for start in range(0, len(plan['vertices']), size):
        vertices = plan['vertices'][start:start + size]
        values = array('d', [0.0]) * (len(vertices) * len(order))
        for i, v in enumerate(vertices):
            for name, weight in plan['rows'][v].items():
                values[i * len(order) + columns[name]] = weight
        yield vertices, values


def _skin_plan(mesh_name, influence_joints=None, root_joint=None, max_influences=4,
               falloff=2.0, smooth_iterations=0, vertex_indices=None, region_masks=None):
    """Prepare the same bounded candidate for preview and apply, without writes."""
    import time
    from maya_tools.Rigging import skin_quality as quality
    started=time.perf_counter()
    if type(max_influences) is not int or not 1 <= max_influences <= 16:
        raise ValueError('max_influences must be an integer from 1 to 16')
    if type(smooth_iterations) is not int or not 0 <= smooth_iterations <= 8:
        raise ValueError('smooth_iterations must be an integer from 0 to 8')
    if type(falloff) not in (int,float) or not math.isfinite(falloff) or not 0.25 <= falloff <= 8:
        raise ValueError('falloff must be finite and between 0.25 and 8')
    node,path,fn,skin,sfn=quality.mesh_context(mesh_name,False)
    studio = False
    joints=[quality.unique_node(j,'joint') for j in influence_joints or []]
    if not joints:
        if not root_joint:
            raise ValueError('Provide exact influence_joints or an explicit root_joint from the scene')
        joints, studio = _root_palette(root_joint)
    if len(joints)!=len(set(joints)) or not 1 <= len(joints) <= 256:
        raise ValueError('Choose 1-256 unique influences')
    if fn.numVertices < 1:
        raise ValueError('The mesh has no vertices')
    if fn.numVertices>200_000 or fn.numPolygons>500_000:
        raise ValueError('Split this solve into explicit mesh scopes to stay within its geometry-memory budget')
    influences=joints;locked=[]
    if skin:
        influences = [p.fullPathName() for p in sfn.influenceObjects()]
        locked = [i for i, name in enumerate(influences) if cmds.getAttr(name + '.liw')]
        if set(joints)-set(influences):
            raise ValueError('Existing skin is missing requested influences; add them in a separate reviewed edit')
        # Reweighting a posed skeleton would learn distorted positions as its
        # neutral geometry. Never move the user's rig to manufacture a bind pose.
        for influence in sfn.influenceObjects():
            logical=sfn.indexForInfluenceObject(influence)
            pre=om.MMatrix(cmds.getAttr(skin+'.bindPreMatrix[{}]'.format(logical)))
            current=influence.inclusiveMatrix()
            delta=pre*current
            if any(abs(delta[r*4+c]-(1.0 if r==c else 0.0))>1e-4 for r in range(4) for c in range(4)):
                raise ValueError('Return influences to their bind pose before reweighting: '+influence.fullPathName())
    if len(influences) > 256:
        raise ValueError('Choose a skin with at most 256 influences')
    vertices=list(range(fn.numVertices)) if vertex_indices is None else list(vertex_indices)
    if not vertices or any(type(v) is not int or not 0<=v<fn.numVertices for v in vertices) or len(vertices)!=len(set(vertices)):
        raise ValueError('vertex_indices must be unique existing vertex numbers')
    if not skin and len(vertices)!=fn.numVertices:
        raise ValueError('A new binding must weight the complete mesh')
    # Full-mesh topology prevents a selection boundary from creating a
    # fictitious seam. Only selected rows are retained and written below.
    vertices.sort()
    available = set(joints)
    regions = {}
    for region in region_masks or []:
        if not isinstance(region, dict) or set(region) != {'vertices', 'influences'}:
            raise ValueError('Each region requires vertices and influences')
        allowed = {quality.unique_node(j, 'joint') for j in region['influences']}
        if not allowed or not allowed <= available:
            raise ValueError('Region influences must come from this solve')
        for vertex in region['vertices']:
            if type(vertex) is not int or not 0 <= vertex < fn.numVertices:
                raise ValueError('Region vertex is outside the mesh')
            regions[vertex] = regions.get(vertex, available) & allowed
            if not regions[vertex]:
                raise ValueError('Overlapping region masks exclude every influence')

    scene = quality.context_fingerprint(node, joints)
    surface, points, drivers = _surface_weights(node, fn, joints, regions, max_influences, falloff, smooth_iterations)
    rows = {v: surface[v].weights for v in vertices}
    bends = {}
    taper = studio and _taper_studio_rows(points, drivers, rows, regions, max_influences,
                                          mesh=None if skin else fn, report=bends)
    fixed = sorted(set(locked) | {i for i, name in enumerate(influences) if name not in available})
    if skin and fixed:
        _preserve_fixed(rows, fn.numVertices, path, sfn, influences, fixed, regions, max_influences)
    # Bind the reviewed geometry and scope to the actual sparse proposal. A
    # changed falloff, selection, mask or palette cannot reuse a prior preview.
    digest = hashlib.sha256()
    for v, row in rows.items():
        digest.update(json.dumps([v, row], sort_keys=True, allow_nan=False).encode())
    candidate = digest.hexdigest()
    request = [scene, candidate, max_influences, float(falloff), smooth_iterations,
               [(v, sorted(names)) for v, names in sorted(regions.items())]]
    fingerprint = hashlib.sha256(json.dumps(request).encode()).hexdigest()
    return {'mesh': node, 'skin': skin, 'joints': joints, 'influences': influences, 'vertices': vertices,
            'rows': rows, 'fingerprint': fingerprint, 'scene': scene, 'candidate': candidate, 'locked': locked,
            'max_influences': max_influences, 'solver': 'surface_distance', 'anatomical_taper': taper,
            'bend_repair': bends,
            'compute_ms': round((time.perf_counter() - started) * 1000, 3)}


def preview_auto_skin(mesh_name, influence_joints=None, root_joint=None, max_influences=4,
                      falloff=2.0, smooth_iterations=0, vertex_indices=None, region_masks=None):
    plan=_skin_plan(mesh_name,influence_joints,root_joint,max_influences,falloff,smooth_iterations,vertex_indices,region_masks)
    return {'ok':True,'mesh':plan['mesh'],'skin_cluster':plan['skin'],'vertex_count':len(plan['vertices']),
        'influences':plan['influences'],'locked_influences':[plan['influences'][i] for i in plan['locked']],
        'context_fingerprint':plan['fingerprint'],'candidate_fingerprint':plan['candidate'],
        'solver':plan['solver'],'anatomical_taper':plan['anatomical_taper'],'bend_repair':plan['bend_repair'],
        'compute_ms':plan['compute_ms'],'existing_weights_require_overwrite':bool(plan['skin']),
        'read_only':True,'max_influences':max_influences}


def auto_skin(mesh_name, influence_joints=None, falloff=2.0, root_joint=None, max_influences=4,
              smooth_iterations=0, vertex_indices=None, region_masks=None,
              overwrite_existing_weights=False, expected_context_fingerprint=None):
    """Reviewed bulk solve with native undo, exact restoration and readback."""
    from maya_tools.Rigging import skin_quality as quality
    from maya_tools.Rigging.skin_weight_command import apply_weights
    if type(overwrite_existing_weights) is not bool:
        raise ValueError('overwrite_existing_weights must be a Boolean')
    if quality.mesh_context(mesh_name,False)[3] and not overwrite_existing_weights:
        raise ValueError('Existing weights are protected; preview first and explicitly allow overwrite_existing_weights')
    if not cmds.undoInfo(q=True,state=True):
        raise ValueError('Enable Maya Undo before applying a skin edit')
    plan=_skin_plan(mesh_name,influence_joints,root_joint,max_influences,falloff,smooth_iterations,vertex_indices,region_masks)
    if expected_context_fingerprint and expected_context_fingerprint!=plan['fingerprint']:
        raise ValueError('Mesh, skeleton, locks or weights changed after the preview; refresh it before applying')
    selection = cmds.ls(sl=True, long=True) or []
    skin = plan['skin']
    failed = False
    chunk = 'Tech Connector Auto Skin ' + uuid.uuid4().hex
    if quality.context_fingerprint(plan['mesh'], plan['joints']) != plan['scene']:
        raise ValueError('The skin changed during automatic binding. Refresh the preview.')
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        if not skin:
            skin = bind_mesh(plan['mesh'], plan['joints'], max_influences=max_influences)
        binding = quality._SkinBinding(*quality.mesh_context(plan['mesh']))
        order = binding.influences
        if set(order) != set(plan['influences']):
            raise RuntimeError('Skin influence identities changed while binding')
        for vertices, values in _dense_batches(plan, order):
            binding.binding()
            apply_weights(skin, binding.path, vertices, values)
        # Verify again after all writes, including earlier batches that a
        # callback might have changed while later commands were executing.
        path, cluster = binding.binding()
        for vertices, expected in _dense_batches(plan, order):
            actual, width = cluster.getWeights(path, quality.component(vertices))
            if (width != len(order) or len(actual) != len(expected)
                    or any(abs(a - b) > 1.e-7 for a, b in zip(actual, expected))):
                raise RuntimeError('Independent skin weight readback disagrees with the candidate')
        inspection = quality.inspect_skin(plan['mesh'], max_influences)
        if not inspection['ok']:
            raise RuntimeError('Skin validation failed: ' + str(inspection))
    except BaseException:
        failed = True
        raise
    finally:
        try:
            if (cmds.ls(sl=True, long=True) or []) != selection:
                cmds.select(selection, replace=True) if selection else cmds.select(clear=True)
        finally:
            cmds.undoInfo(closeChunk=True)
            if failed:
                if cmds.undoInfo(q=True, undoName=True) == chunk:
                    cmds.undo()
                if quality.context_fingerprint(plan['mesh'], plan['joints']) != plan['scene']:
                    raise RuntimeError('Skin edit failed and restoration is incomplete')
    return {'ok':True,'mesh':plan['mesh'],'skin_cluster':skin,'solver':plan['solver'],
        'anatomical_taper':plan['anatomical_taper'],'bend_repair':plan['bend_repair'],
        'compute_ms':plan['compute_ms'],'vertices_written':len(plan['vertices']),
        'inspection':inspection,'undoable':True,'context_fingerprint_before':plan['fingerprint']}
