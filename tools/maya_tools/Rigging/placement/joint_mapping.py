"""Match HIK slots and template joints to one skeleton in the current scene."""

from __future__ import annotations
from contextvars import ContextVar
from functools import lru_cache, wraps
from typing import Dict, Iterable, List, Optional
import maya.cmds as cmds
from maya_tools.Rigging.mocap import setup_hik

from .mesh_sections import (
    clear_mesh_query_cache,
)
from .skeleton_layout import (
    PlacementFrame,
    TEMPLATE_CORE_JOINTS,
    HIGH_RES_TEMPLATE_SIGNATURE,
    HIK_CORE_PLACEMENT_SLOTS,
    REQUIRED_MAPPED_PLACEMENT_SLOTS,
)


_FIT_CACHE = ContextVar("placement_cache", default=None)


def _placement_operation(function):
    """Share immutable reference inputs only within one synchronous Maya operation."""
    @wraps(function)
    def run(*args, **kwargs):
        if _FIT_CACHE.get() is not None:
            return function(*args, **kwargs)
        token = _FIT_CACHE.set({"operation_id": object()})
        clear_mesh_query_cache()
        try:
            return function(*args, **kwargs)
        finally:
            _FIT_CACHE.reset(token)
            clear_mesh_query_cache()
    return run


def _short_name(node: str) -> str:
    return node.split("|")[-1]


def _template_namespace_prefix(namespace: str) -> str:
    value = str(namespace or "").strip().strip(":")
    return "{0}:".format(value) if value else ""


def _find_template_joint(template_name: str, namespace: str = "") -> Optional[str]:
    operation = _FIT_CACHE.get()
    if operation and "role_nodes" in operation:
        assigned = operation["role_nodes"].get(template_name)
        if assigned:
            return assigned
        # Once bound, a missing or ambiguous role must never fall through to
        # a different character, even if it is the only match in the scene.
        node = operation["role_paths"].get(template_name)
        return node if node and node not in operation["reserved_nodes"] else None
    matches = cmds.ls(
        "{0}{1}".format(_template_namespace_prefix(namespace), template_name),
        type="joint",
        long=True,
    ) or []
    return matches[0] if len(matches) == 1 else None


def is_studio_template_skeleton(root_joint: str, namespace: str = "") -> bool:
    if not root_joint or not cmds.objExists(root_joint):
        return False
    roots = cmds.ls(root_joint, type="joint", long=True) or []
    if len(roots) != 1:
        return False
    paths = setup_hik.hierarchy_joint_paths(roots[0])
    prefix = _template_namespace_prefix(namespace)
    return all(paths.get(prefix + role)
               for role in (*TEMPLATE_CORE_JOINTS.values(), *HIGH_RES_TEMPLATE_SIGNATURE))


class _ResolvedBodyMap(dict):
    """Operation-local HIK rows containing unique full paths."""


def _joint_name_from_slot(value):
    if isinstance(value, dict):
        value = value.get("joint")
    elif isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return str(value or "").strip()


def resolve_placement_mapping(joint_map=None, face_joint_map=None, root_joint=None):
    """Resolve assignments once, using an explicit Reference to scope short names."""
    operation_id = (_FIT_CACHE.get() or {}).get("operation_id")
    explicit_face = face_joint_map is not None
    source = "explicit"
    if isinstance(joint_map, _ResolvedBodyMap) and (face_joint_map is None or face_joint_map is joint_map.face):
        if operation_id is not None and operation_id is joint_map.operation_id and not root_joint:
            return joint_map, joint_map.face, joint_map.source
        # A manual adjustment or UI profile can outlive a Maya rename or
        # reparent. Revalidate cached paths at the next operation boundary.
        source = joint_map.source
        face_joint_map = joint_map.input_face
        explicit_face = face_joint_map is not None
    if joint_map is None:
        joint_map, detected_face = setup_hik.create_rig_mapping(root_joint=root_joint)
        if face_joint_map is None:
            face_joint_map = detected_face
        source = "setup_hik"
    body = _ResolvedBodyMap()
    body.operation_id = operation_id
    rows = joint_map or {}
    reference = _joint_name_from_slot(rows.get("Reference")) or root_joint
    if reference and any(token in reference for token in "*?[]"):
        raise RuntimeError("Expected an exact HIK Reference: " + reference)
    root = None
    if reference:
        roots = cmds.ls(reference, type="joint", long=True) or []
        if len(roots) != 1:
            raise RuntimeError("Missing or ambiguous HIK Reference: " + reference)
        root = roots[0]

    paths = setup_hik.hierarchy_joint_paths(root) if root else {}

    def resolve(value):
        if not value:
            return ""
        if any(token in value for token in "*?[]"):
            return ""
        if not root and value not in paths:
            matches = cmds.ls(value, type="joint", long=True) or []
            paths[value] = matches[0] if len(matches) == 1 else None
        return paths.get(value) or ""

    owners = {}
    for slot, row in rows.items():
        value = _joint_name_from_slot(row)
        path = resolve(value)
        if value and not path:
            raise RuntimeError(f"Missing, ambiguous or out-of-hierarchy HIK slot {slot}: {value}")
        if path:
            if path in owners and {slot, owners[path]} != {"Reference", "Hips"}:
                raise RuntimeError(f"One joint is assigned to both {owners[path]} and {slot}: {path}")
            owners[path] = slot
        body[slot] = dict(row, joint=path) if isinstance(row, dict) else {"joint": path}
    if not root and paths:
        root = _common_mapped_root([node for node in paths.values() if node])
        if root:
            paths = setup_hik.hierarchy_joint_paths(root)
    if face_joint_map is None and root:
        face_joint_map = setup_hik.populate_default_face_map_from_scene()
    body.paths, body.root, body.source = paths, root, source
    body.input_face = face_joint_map if explicit_face else None
    if face_joint_map is not None:
        def face_path(value):
            path = resolve(value)
            if explicit_face and value and not path:
                raise RuntimeError(f"Missing, ambiguous or out-of-hierarchy face slot {slot}: {value}")
            return path

        face = {}
        for slot, row in face_joint_map.items():
            face.update(setup_hik.resolve_face_mapping({slot: row}, face_path))
        face_joint_map = face
    body.face = face_joint_map
    return body, face_joint_map, source


def _mapped_joint(joint_map: Optional[dict], slot: str) -> Optional[str]:
    value = _joint_name_from_slot((joint_map or {}).get(slot))
    if not value or isinstance(joint_map, _ResolvedBodyMap):
        return value or None
    matches = cmds.ls(value, type="joint", long=True) or []
    return matches[0] if len(matches) == 1 else None


def placement_frame_from_mapping(joint_map: Optional[dict]) -> PlacementFrame:
    """Infer character axes from mapped hips/head and left/right limbs."""
    hips = _mapped_joint(joint_map, "Hips")
    head = _mapped_joint(joint_map, "Head")
    left = _mapped_joint(joint_map, "LeftHand") or _mapped_joint(joint_map, "LeftArm")
    right = _mapped_joint(joint_map, "RightHand") or _mapped_joint(joint_map, "RightArm")
    if not hips or not head or not left or not right:
        return PlacementFrame()
    hips_point = cmds.xform(hips, query=True, worldSpace=True, translation=True)
    head_point = cmds.xform(head, query=True, worldSpace=True, translation=True)
    left_point = cmds.xform(left, query=True, worldSpace=True, translation=True)
    right_point = cmds.xform(right, query=True, worldSpace=True, translation=True)
    up_delta = [head_point[index] - hips_point[index] for index in range(3)]
    up_axis = max(range(3), key=lambda index: abs(up_delta[index]))
    remaining = [index for index in range(3) if index != up_axis]
    side_delta = [left_point[index] - right_point[index] for index in range(3)]
    side_axis = max(remaining, key=lambda index: abs(side_delta[index]))
    depth_axis = next(index for index in range(3) if index not in (up_axis, side_axis))
    return PlacementFrame(
        side_axis=side_axis,
        up_axis=up_axis,
        depth_axis=depth_axis,
        side_sign=1.0 if side_delta[side_axis] >= 0.0 else -1.0,
        up_sign=1.0 if up_delta[up_axis] >= 0.0 else -1.0,
        depth_sign=1.0,
    )


def mapped_anatomical_joints(joint_map: Optional[dict]) -> Dict[str, str]:
    """Resolve the active HIK mapping into placement roles.

    Spine roles are distributed across the available HIK spine slots, allowing
    a user hierarchy to contain one through four mapped spine joints.
    """
    mapped = {}
    for slot, canonical_name in HIK_CORE_PLACEMENT_SLOTS.items():
        joint = _mapped_joint(joint_map, slot)
        if joint:
            mapped[canonical_name] = joint

    spine_joints = [
        _mapped_joint(joint_map, slot)
        for slot in ("Spine", "Spine1", "Spine2", "Spine3")
    ]
    spine_joints = [joint for joint in spine_joints if joint]
    spine_targets = {
        1: ("spine_02",),
        2: ("spine_01", "spine_03"),
        3: ("spine_01", "spine_02", "spine_04"),
        4: ("spine_01", "spine_02", "spine_03", "spine_04"),
    }.get(len(spine_joints), ())
    for canonical_name, joint in zip(spine_targets, spine_joints):
        mapped[canonical_name] = joint
    return mapped


def mapped_hierarchy_missing_slots(joint_map: Optional[dict]) -> List[str]:
    return [slot for slot in REQUIRED_MAPPED_PLACEMENT_SLOTS if not _mapped_joint(joint_map, slot)]


def mapped_hierarchy_requested(joint_map: Optional[dict]) -> bool:
    return any(_mapped_joint(joint_map, slot) for slot in REQUIRED_MAPPED_PLACEMENT_SLOTS)


def _common_mapped_root(joints: Iterable[str]) -> Optional[str]:
    paths = [
        (cmds.ls(joint, long=True) or [joint])[0].split("|")[1:]
        for joint in joints
        if joint and cmds.objExists(joint)
    ]
    if not paths:
        return None
    common = []
    for components in zip(*paths):
        if len(set(components)) != 1:
            break
        common.append(components[0])
    while common:
        candidate = "|" + "|".join(common)
        if cmds.objExists(candidate) and cmds.nodeType(candidate) == "joint":
            return candidate
        common.pop()
    raise RuntimeError("Mapped joints do not share a skeleton root.")


def mapped_studio_template_namespace(joint_map: Optional[dict]) -> Optional[str]:
    """Return the namespace when a mapping points at the studio template.

    The UI auto-populates its HIK mapping from any skeleton in the scene. A
    loaded studio template must still use the specialized studio fitting pass;
    treating it as an arbitrary mapped hierarchy skips its digit, twist, foot,
    and orientation contracts.
    """
    mapped = mapped_anatomical_joints(joint_map)
    root = _mapped_joint(joint_map, "Reference") or _common_mapped_root(mapped.values())
    if not root:
        return None
    short_name = _short_name(root)
    namespace = short_name.rsplit(":", 1)[0] if ":" in short_name else ""
    return namespace if is_studio_template_skeleton(root, namespace) else None


@lru_cache(maxsize=1)
def _lip_arcs():
    """Four center-to-corner role sequences from the ordered HIK mouth loop."""
    defaults = setup_hik.populate_default_face_map_from_scene()
    loop = defaults["LipChain"]["joints"]
    corners = {defaults[side + "LipCorner"]["joint"] for side in ("Left", "Right")}
    arcs = []
    for row in ("UpperLipCenter", "LowerLipCenter"):
        center = defaults[row]["joint"]
        start = loop.index(center)
        for step in (1, -1):
            arc = [center]
            for i in range(1, len(loop)):
                key = loop[(start + step * i) % len(loop)]
                arc.append(key)
                if key in corners:
                    break
            if arc[-1] not in corners:
                raise ValueError("The HIK lip chain requires two mapped corners.")
            arcs.append(tuple(arc))
    return tuple(arcs)


@lru_cache(maxsize=1)
def _eye_chains():
    """Canonical HIK eye, ordered brow and eyelid tip roles on each side."""
    defaults = setup_hik.populate_default_face_map_from_scene()
    return tuple(
        (defaults[side + "Eye"]["joint"],
         tuple(defaults[side + "Brow"]["joints"]) + (prefix + "brow_end",),
         tuple(defaults[side + "Eyelid"]["joints"]))
        for side, prefix in (("Left", "l_"), ("Right", "r_"))
    )


def _eyelid_pivots(nodes, paths, reserved=()):
    """Only a dedicated parent of one mapped tip may aim at that tip."""
    assigned = set(nodes.values()).union(reserved)
    parents = {}
    for _, _, tips in _eye_chains():
        for tip in tips:
            if tip in nodes:
                parents.setdefault(nodes[tip].rpartition("|")[0], []).append(tip)
    return {tips[0].replace("eyelidTip", "eyelid"): parent
            for parent, tips in parents.items()
            if len(tips) == 1 and parent not in assigned and paths.get(parent) == parent}


def _bound_paths(root):
    operation = _FIT_CACHE.get() or {}
    if operation.get("role_root") == root and root:
        return operation["role_paths"]
    return setup_hik.hierarchy_joint_paths(root)


def _mapped_eye_nodes(root):
    """Use assigned DAG paths before unique role names inside this skeleton."""
    paths = _bound_paths(root)
    operation = _FIT_CACHE.get() or {}
    assigned = operation.get("role_nodes", {})
    roles = ["head1", "head1_Tip"]
    for eye, brow, tips in _eye_chains():
        roles.extend((eye, *brow, *tips))
    nodes = {}
    reserved = set(assigned.values())
    for role in roles:
        node = assigned.get(role)
        if not node and paths.get(role) not in reserved:
            node = paths.get(role)
        if node and paths.get(node) == node:
            nodes[role] = node
    nodes.update(_eyelid_pivots(nodes, paths, reserved))
    # Resolve dedicated parents against the complete mapping first. Filtering
    # earlier could turn a shared parent into a seemingly unique lid pivot.
    selected_lids = operation.get("selected_lids")
    if selected_lids is not None and root == operation.get("role_root"):
        return {role: node for role, node in nodes.items()
                if "eyelid" not in role or node in selected_lids}
    return nodes


def _brow_nodes(namespace):
    """Resolve the placement operation's root even for a non-template fit."""
    assigned = (_FIT_CACHE.get() or {}).get("role_nodes", {})
    root = assigned.get("origin") or assigned.get("pelvis")
    if not root and not assigned:
        root = _find_template_joint("origin", namespace)
    if root:
        return _mapped_eye_nodes(root)
    # Standalone brow orientation also supports a head without a body.
    roles = ["head1", "head1_Tip"] + [key for _, chain, _ in _eye_chains() for key in chain]
    return {key: assigned.get(key) or _find_template_joint(key, namespace) for key in roles}


def _mapped_lip_nodes(root):
    """Prefer explicit HIK assignments, with unique fallbacks under this root only."""
    paths = _bound_paths(root)
    assigned = (_FIT_CACHE.get() or {}).get("role_nodes", {})
    reserved = set(assigned.values())
    result = {}
    for arc in _lip_arcs():
        for role in arc:
            node = assigned.get(role)
            if not node and paths.get(role) not in reserved:
                node = paths.get(role)
            if node and paths.get(node) == node:
                result[role] = node
    return result


def _bind_studio_roles(body, namespace, face=None):
    """Use the same validated assignments as the manual adjustment tool."""
    from maya_tools.Rigging import joint_placer, joint_adjustment_mapping

    if not isinstance(body, _ResolvedBodyMap):
        body, face, _ = resolve_placement_mapping(body, face)
    issues = []
    nodes, assigned, _ = joint_adjustment_mapping.assigned_roles(
        joint_placer, body, face, body.input_face, body.paths, issues
    )
    _FIT_CACHE.get().update(studio_namespace=namespace, role_nodes=nodes,
                            role_paths=body.paths, role_root=body.root,
                            reserved_nodes=set(assigned), mapping_issues=issues,
                            selected_lids=None)
    return assigned


def _mapped_finger_chains(joint_map: Optional[dict]) -> List[List[str]]:
    chains = []
    for _, slots in setup_hik.digit_slots():
        # Metacarpals do not curl with the phalangeal hinge chain.
        chain = [_mapped_joint(joint_map, slot) for slot in slots[-4:]]
        if all(chain[:3]):
            chains.append(chain if chain[-1] else chain[:3])
    return chains


def _multiply_joint_local_translations(joints: Iterable[str], multiplier: float) -> None:
    if abs(multiplier - 1.0) <= 1.0e-8:
        return
    for joint in joints:
        if not joint or not cmds.objExists(joint):
            continue
        for axis in "XYZ":
            plug = "{0}.translate{1}".format(joint, axis)
            if not cmds.objExists(plug):
                continue
            try:
                if cmds.getAttr(plug, lock=True) or cmds.listConnections(
                    plug, source=True, destination=False
                ):
                    continue
                cmds.setAttr(plug, cmds.getAttr(plug) * multiplier)
            except RuntimeError:
                continue
