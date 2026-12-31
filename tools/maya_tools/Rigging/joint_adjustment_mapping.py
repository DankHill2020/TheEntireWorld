"""Operation-local anatomical roles and world-space symmetry for manual placement.

Only build_mapping needs Maya. A rig retains its initial plane throughout editing
so the landmarks moved by one gesture cannot move the plane for the next one.
"""

import math


# Segment roles, dependent role format and joint count in the production rig.
TWIST_SEGMENTS = (
    ("upperarm", "lowerarm", "upperarm{}_twist", 4),
    ("lowerarm", "hand", "lowerarm{}_twist", 4),
    ("thigh", "knee", "thigh_twist{}", 4),
    ("knee", "ankle", "knee_twist{}", 3),
)
_PLANE_PAIRS = (("thigh", "clavicle", "upperarm"), ("eye", "ankle", "hand"))


def _point(value):
    point = tuple(float(component) for component in value)
    if len(point) != 3 or not all(map(math.isfinite, point)):
        raise ValueError("Expected a finite 3D point or vector.")
    return point


def _offset(a, b, scale=1.0):
    return tuple(x + scale * y for x, y in zip(a, b))


def _dot(a, b):
    return math.fsum(x * y for x, y in zip(a, b))


def _unit(vector):
    length = math.sqrt(_dot(vector, vector))
    if length > 1.0e-10:
        return tuple(component / length for component in vector)
    return None


def reflect(source_start, target_start, source, plane, mode):
    """Reflect one drag from its starting positions, never from the last update."""
    if mode == "Off":
        return _point(target_start)
    if mode not in ("Mirror Delta", "Mirror Absolute"):
        raise ValueError("Unknown adjustment symmetry mode: " + str(mode))
    if plane is None:
        raise ValueError("Symmetry requires a reliable anatomical plane.")
    point, normal = map(_point, plane)
    normal = _unit(normal)
    if normal is None:
        raise ValueError("A symmetry plane requires a non-zero normal.")
    if mode == "Mirror Delta":
        vector = _offset(_point(source), _point(source_start), -1)
        base = _offset(_point(target_start), vector)
    else:
        base = _point(source)
        vector = _offset(base, point, -1)
    return _offset(base, normal, -2.0 * _dot(vector, normal))


def symmetry_plane(points):
    """Estimate a sagittal plane from mapped proximal pairs and the torso axis."""
    points = {role: _point(value) for role, value in points.items()}
    center = points.get("pelvis")
    top = points.get("neck1") or points.get("head1")
    up = _unit(_offset(top, center, -1)) if center and top else None
    # Prefer the pelvis and shoulder girdle to distal or facial landmarks.
    for group in _PLANE_PAIRS:
        directions = []
        midpoints = []
        for name in group:
            left, right = points.get("l_" + name), points.get("r_" + name)
            if left is None or right is None:
                continue
            axis = _offset(left, right, -1)
            if up:
                axis = _offset(axis, up, -_dot(axis, up))
            normal = _unit(axis)
            if normal:
                directions.append(normal)
                midpoints.append(tuple((x + y) / 2 for x, y in zip(left, right)))
        if directions:
            normal = _unit(tuple(map(math.fsum, zip(*directions))))
            if not normal or any(_dot(normal, axis) <= 0 for axis in directions):
                return None
            anchor = center or top or tuple(
                math.fsum(coords) / len(midpoints) for coords in zip(*midpoints)
            )
            return anchor, normal
    return None


def _pairs(nodes):
    """Match canonical role IDs only. Scene paths are deliberately opaque."""
    result = {}
    for role in nodes:
        side, _, part = role.partition("_")
        if side == "l" and "r_" + part in nodes:
            other = "r_" + part
            result[role] = other
            result[other] = role
    return result


def _region(role):
    if role == "origin":
        return "Root"
    if role in ("pelvis", "hipswing") or role.startswith("spine"):
        return "Torso"
    if role.startswith(("head", "neck")):
        return "Head"
    if "twist" in role:
        return "Twists"
    part = role.partition("_")[2]
    if part in ("clavicle", "upperarm", "lowerarm", "hand", "handTip"):
        return "Arms"
    if part in ("thigh", "knee", "ankle", "toe", "toeTip"):
        return "Legs"
    if part.startswith(("thumb_", "index_", "middle_", "ring_", "pinky_")):
        return "Hands"
    return "Face"


def _extra_slots(hik, core_slots):
    """Extend joint_placer's core roles with the HIK digit, roll and tip slots."""
    slots = {"Neck1": "neck2", "HipSwing": "hipswing", "HeadTip": "head1_Tip"}
    for digit, chain in hik.digit_slots():
        for number, slot in enumerate(chain, 1):
            slots[slot] = f"{digit}_{number:02d}"
    for side, prefix in (("Left", "l"), ("Right", "r")):
        slots[side + "HandTip"] = prefix + "_handTip"
        slots[side + "ToeTip"] = prefix + "_toeTip"
    by_role = {role: slot for slot, role in core_slots.items()}
    # HIK uses ForeArm for the primary roll and Forearm for leaf rolls.
    spellings = {slot.lower(): slot for slot in hik.DEFAULT_JOINT_MAP}
    for prefix in ("l_", "r_"):
        for bone, _, pattern, count in TWIST_SEGMENTS:
            roll = by_role[prefix + bone] + "Roll"
            for index in range(1, count + 1):
                slot = roll if index == 1 else "Leaf" + roll + str(index - 1)
                slots[spellings.get(slot.lower(), slot)] = prefix + pattern.format(index)
    return slots


def _face_landmark_slots():
    """Additional face assignments use the same slot-to-role convention as HIK."""
    slots = {"NoseUpper": "nose_upper", "NoseBase": "nose_base", "NoseTip": "nose_tip",
             "Chin": "chin", "Mandible": "mandible"}
    for side, prefix in (("Left", "l_"), ("Right", "r_")):
        for slot, part in (("Chin", "chin"), ("Mandible", "mandible"),
                           ("Nostril", "nostril"), ("BrowEnd", "brow_end")):
            slots[side + slot] = prefix + part
    return slots


def _face_roles(hik, face, source, paths, issues):
    """Honor explicit complete arcs, preserving the indices of sparse studio arcs."""
    nodes = hik.face_role_nodes(face)
    for slot, role in _face_landmark_slots().items():
        row = (face or {}).get(slot) or {}
        if row.get("joint"):
            nodes[role] = row["joint"]
        elif ((source or {}).get(slot) or {}).get("joint"):
            raise RuntimeError("Missing or ambiguous face assignment for " + slot)
    defaults = hik.populate_default_face_map_from_scene()
    for name, row in (face or {}).items():
        if not isinstance(row, dict):
            continue
        arc = row.get("joints") or []
        labels = defaults.get(name, {}).get("joints") or []
        if not arc or not labels or len(arc) == len(labels):
            continue
        # The shared HIK resolver omits missing elements. Never zip a shortened
        # eyelid or lip list to the full template, which would shift all indices.
        found = {label: paths[label] for label in labels if paths.get(label) in arc}
        # Brows and tongue have ordered, variable-length UI slots. Use their
        # order only when no elements disappeared during path resolution.
        supplied = (source or {}).get(name, {}).get("joints") or []
        if (name in ("LeftBrow", "RightBrow", "TongueChain") and not found
                and len(supplied) == len(arc) < len(labels)):
            found = dict(zip(labels, arc))
        if len(found) != len(arc):
            issues.append("Incomplete face arc, skipped unassigned roles: " + name)
        for label, path in found.items():
            nodes.setdefault(label, path)
    return nodes


def assigned_roles(placer, body, face, input_face, paths, issues):
    """Resolve authored roles identically for automatic fits and manual edits."""
    hik = placer.setup_hik
    core = placer.mapped_anatomical_joints(body)
    nodes = {placer.TEMPLATE_CORE_JOINTS[key]: path for key, path in core.items()}
    extras = _extra_slots(hik, placer.HIK_CORE_PLACEMENT_SLOTS)
    for slot, role in extras.items():
        node = placer._mapped_joint(body, slot)
        if node:
            nodes[role] = node
    nodes.update(_face_roles(hik, face, input_face, paths, issues))
    # A skeleton may start at its pelvis, with no separate origin pivot.
    if nodes.get("origin") == nodes.get("pelvis"):
        nodes.pop("origin", None)
    assigned = {}
    for role, node in nodes.items():
        if paths.get(node) != node:
            raise RuntimeError("Joint outside the mapped skeleton: " + str(node))
        if node in assigned:
            raise RuntimeError(f"One joint is assigned to both {assigned[node]} and {role}: {node}")
        assigned[node] = role
    return nodes, assigned, extras


def build_mapping(body, face, root_joint=None):
    """Resolve roles once, under one joint root, without changing the scene."""
    from maya_tools.Rigging import joint_placer as placer

    hik = placer.setup_hik
    input_face = face
    if body is not None and root_joint and not placer._slot_value(body.get("Reference")):
        body = dict(body, Reference={"joint": root_joint})
    body, face, _ = placer.resolve_placement_mapping(body, face, root_joint)
    core = placer.mapped_anatomical_joints(body)
    root = core.get("origin") or placer._common_mapped_root(core.values())
    if not root:
        raise RuntimeError("Select a mapped skeleton with a joint root.")
    if root_joint and placer.cmds.ls(root_joint, long=True, type="joint") != [root]:
        raise RuntimeError("The supplied root does not match the mapped HIK Reference.")
    paths = hik.hierarchy_joint_paths(root)
    issues = []
    missing = placer.mapped_hierarchy_missing_slots(body)
    if missing:
        issues.append("Missing HIK slots: " + ", ".join(missing))

    nodes, assigned, extras = assigned_roles(placer, body, face, input_face, paths, issues)

    # HIK has no slots for some studio pivots. Supplement only from this
    # hierarchy's unique index, never from a scene-wide leaf-name search.
    optional = set(placer.INTERNAL_HEAD_REFERENCE_JOINTS) | set(extras.values())
    optional.update(placer.TEMPLATE_CORE_JOINTS.values())
    defaults = hik.populate_default_face_map_from_scene()
    optional.update(hik.face_role_nodes(defaults))
    optional.update(_face_landmark_slots().values())
    for role in sorted(optional - nodes.keys()):
        path = paths.get(role)
        if path and path not in assigned:
            nodes[role] = path
            assigned[path] = role
    # A body-only mapping has no eyelid dependencies. Load placement
    # helpers only for mapped tips in the current HIK template.
    if any(tip in nodes for side in ("Left", "Right")
           for tip in defaults.get(side + "Eyelid", {}).get("joints", ())):
        from maya_tools.Rigging.placement.joint_mapping import _eyelid_pivots
        nodes.update(_eyelid_pivots(nodes, paths))

    pairs = _pairs(nodes)
    landmarks = {"pelvis", "neck1", "head1"}
    for group in _PLANE_PAIRS:
        landmarks.update(role for role in pairs if role.partition("_")[2] in group)
    plane = symmetry_plane({
        role: placer.cmds.xform(nodes[role], query=True, worldSpace=True, translation=True)
        for role in landmarks if role in nodes
    })
    if plane is None:
        issues.append("Could not infer an anatomical symmetry plane from the mapped joints.")
    return {
        "root": root, "nodes": nodes, "pairs": pairs,
        "regions": {role: _region(role) for role in nodes},
        "plane": plane, "issues": issues, "body": body, "face": face,
    }
