from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import math
import re
from typing import Any, Iterable, Mapping


@dataclass
class PhysicalAnimationState:
    blend: float = 0.0
    target_blend: float = 0.0
    recovery_seconds: float = 0.35
    muscle_strengths: dict[str, float] = field(default_factory=dict)
    pose_drive_strength: float = 0.8

    def step(self, dt: float) -> float:
        speed = float(dt) / max(1.0e-4, float(self.recovery_seconds))
        self.blend += max(-speed, min(speed, self.target_blend - self.blend))
        self.blend = max(0.0, min(1.0, self.blend))
        return self.blend

    def muscle_strength(self, joint_id: str) -> float:
        return max(0.0, min(1.0, float(self.muscle_strengths.get(str(joint_id), 1.0))))


def generate_ragdoll(
    rig_graph: Any,
    runtime_world: dict[str, Any],
    *,
    root_joint: str = "",
    density: float = 985.0,
    include_leaf_joints: bool = False,
    actor: str = "",
    joint_selection: str = "auto",
    include_joints: Iterable[str] = (),
    exclude_joints: Iterable[str] = (),
) -> dict[str, Any]:
    """Generate editable bodies and constraints, optionally owned by a runtime character.

    Use the same actor name for the graph's ragdoll and recovery actions.
    Omitting it keeps the single-skeleton body names and manifest.
    Auto skips detail branches, while "all" uses the original joint hierarchy.
    Include individual IDs to force a body even on a leaf. Excluding a joint
    reconnects its retained descendants to their nearest physical ancestor.
    """

    joints = dict(getattr(rig_graph, "joints", {}) or {})
    if not joints:
        raise ValueError("The rig graph has no joints to convert into a ragdoll.")
    children: dict[str, list[str]] = {joint_id: [] for joint_id in joints}
    for joint_id, joint in joints.items():
        parent = str(joint.get("parent_id") or "")
        if parent in children:
            children[parent].append(joint_id)
    included = _descendants(children, root_joint) if root_joint else set(joints)
    actor = actor.strip()
    owner = None
    if actor:
        owner = next((entity for entity in runtime_world.get("entities", [])
                      if isinstance(entity, dict) and entity.get("name") == actor), None)
        if not owner or not owner.get("rigid_body"):
            raise ValueError(f"Ragdoll owner {actor!r} must be an existing character with a rigid body.")
    scope = f"{actor}::" if actor else ""
    poses = _joint_world_poses(joints, children, (owner or {}).get("transform") or {})
    selected, selection, labels = _select_bodies(
        joints, children, included, poses, getattr(rig_graph, "metadata", {}) or {},
        mode=joint_selection, include=include_joints, exclude=exclude_joints,
        leaves=include_leaf_joints, root=root_joint,
    )
    parents = selection["parent_joints"]
    bodies = {key: f"Ragdoll::{scope}{key}" for key in selected}
    previous = (runtime_world.get("ragdolls", {}).get(actor) if actor else runtime_world.get("ragdoll")) or {}
    # Never report a newly filtered rig while stale colliders or links from
    # an earlier selection are still live. Existing bodies may be hand-edited.
    prior_links = previous.get("joint_selection", {}).get("parent_joints", {})
    stale = set(previous.get("body_names", ())) - set(bodies.values())
    stale.update(bodies[key] for key in prior_links.keys() & parents.keys() if prior_links[key] != parents[key])
    if stale and any(row.get("name") in stale for row in runtime_world.get("entities", ()) if isinstance(row, dict)):
        raise ValueError("This selection conflicts with previously generated bodies. "
                         "Review the current rig or generate in a fresh scene copy.")
    entities = runtime_world.setdefault("entities", [])
    physics_joints = runtime_world.setdefault("physics_joints", [])
    existing_entities = {str(item.get("name") or "") for item in entities if isinstance(item, dict)}
    existing_constraints = {str(item.get("id") or "") for item in physics_joints if isinstance(item, dict)}
    created_entities: list[str] = []
    created_constraints: list[str] = []
    if actor:
        reserved = {name: joint_id for joint_id, name in bodies.items()}
        for entity in entities:
            if not isinstance(entity, dict) or entity.get("name") not in reserved:
                continue
            binding = entity.get("physical_animation") or {}
            if binding.get("actor") != actor or binding.get("joint_id") != reserved[entity["name"]]:
                raise ValueError(f"Ragdoll body name already in use: {entity['name']}")
    geometry = _fit_body_shapes(poses, selected, parents, labels, selection["inferred_heads"]) if actor else {}
    for joint_id, entity_name in bodies.items():
        child_ids = selected[joint_id]
        if entity_name not in existing_entities:
            start = poses[joint_id][12:15]
            if actor:
                length, collider = geometry[joint_id]
                radius = collider["radius"]
            else:
                end = poses[child_ids[0]][12:15] if child_ids else (start[0], start[1] + 0.1, start[2])
                length = max(0.05, math.dist(start, end))
                radius = max(0.025, min(0.25, length * 0.2))
                collider = {"shape": "capsule", "radius": radius, "half_height": max(0.0, length * 0.5 - radius)}
            volume = math.pi * radius * radius * length
            entities.append({
                "name": entity_name,
                "transform": {"position": list(start), "rotation": _joint_rotation(poses[joint_id])},
                "rigid_body": {"dynamic": True, "mass": max(0.01, volume * float(density)), "linear_damping": 0.08, "angular_damping": 0.18},
                "collider": collider,
                "physical_animation": {"joint_id": joint_id, "pose_drive_strength": 0.8, "muscle_strength": 1.0,
                                       **({"actor": actor} if actor else {})},
            })
            existing_entities.add(entity_name)
            created_entities.append(entity_name)
    # All bodies must exist before connecting them, regardless of lexical joint order.
    constraints = {}
    axes = _hinge_axes(poses, labels, parents, selected)
    for joint_id, entity_name in bodies.items():
        parent_id = parents[joint_id]
        if parent_id not in bodies:
            continue
        parent_entity = bodies[parent_id]
        constraint_id = f"RagdollJoint::{scope}{joint_id}"
        constraints[joint_id] = constraint_id
        if constraint_id not in existing_constraints:
            hinge = joint_id in axes
            physics_joints.append({
                "id": constraint_id, "type": "hinge" if hinge else "cone_twist",
                "first": parent_entity, "second": entity_name,
                "first_anchor": _parent_anchor(poses[parent_id], poses[joint_id]), "second_anchor": [0.0, 0.0, 0.0],
                "axis": axes.get(joint_id, [1.0, 0.0, 0.0]), "minimum_limit": -5.0 if hinge else -35.0,
                "maximum_limit": 145.0 if hinge else 35.0, "limits_enabled": True,
                "stiffness": 0.9, "damping": 0.45, "collision_enabled": False, "enabled": True,
                "pose_drive": {"enabled": True, "strength": 0.8, "damping": 0.5},
            })
            existing_constraints.add(constraint_id)
            created_constraints.append(constraint_id)
    manifest = {
        "schema": "tech_connector.ragdoll.v1", "root_joint": root_joint,
        "body_names": sorted(bodies.values()),
        "constraint_ids": sorted(constraints.values()),
        "created_body_count": len(created_entities), "created_constraint_count": len(created_constraints),
        "animation_binding": bodies, "joint_selection": selection,
    }
    if actor:
        manifest["actor"] = actor
        manifest["bind_check"] = _check_generated_capsules(poses, geometry, parents)
        runtime_world.setdefault("ragdolls", {})[actor] = deepcopy(manifest)
    else:
        runtime_world["ragdoll"] = deepcopy(manifest)
    return manifest


def blend_physical_animation(
    animated_pose: Mapping[str, Mapping[str, Any]],
    physics_pose: Mapping[str, Mapping[str, Any]],
    state: PhysicalAnimationState,
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for joint_id in sorted(set(animated_pose) | set(physics_pose)):
        animated = dict(animated_pose.get(joint_id) or {})
        physical = dict(physics_pose.get(joint_id) or animated)
        amount = state.blend * state.muscle_strength(joint_id)
        result[joint_id] = {
            key: _blend_value(animated.get(key), physical.get(key), amount)
            for key in set(animated) | set(physical)
        }
    return result


def request_animation_recovery(state: PhysicalAnimationState, *, upright_error_degrees: float, speed: float) -> bool:
    ready = abs(float(upright_error_degrees)) <= 35.0 and abs(float(speed)) <= 1.5
    state.target_blend = 0.0 if ready else 1.0
    return ready


def _blend_value(first: Any, second: Any, amount: float) -> Any:
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return float(first) * (1.0 - amount) + float(second) * amount
    if isinstance(first, (list, tuple)) and isinstance(second, (list, tuple)) and len(first) == len(second):
        return [_blend_value(a, b, amount) for a, b in zip(first, second)]
    return deepcopy(second if amount >= 0.5 else first)


def _descendants(children: dict[str, list[str]], root: str) -> set[str]:
    if root not in children:
        raise KeyError(f"Unknown ragdoll root joint: {root}")
    result, pending = set(), [root]
    while pending:
        joint_id = pending.pop()
        if joint_id in result:
            continue
        result.add(joint_id)
        pending.extend(children.get(joint_id, ()))
    return result


def _joint_words(label: str) -> set[str]:
    """Read the actual bone label, never a namespace or a parent in a DAG path."""
    leaf = str(label).rsplit("|", 1)[-1].rsplit(":", 1)[-1]
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", leaf)
    return set(re.findall(r"[a-z]+", split.casefold()))


# Anatomical end joints remain rigid. Their fine-grained animation travels
# with them, without separate colliders on the jaw, eyelids or each phalanx.
_HIPS = {"pelvis", "hips", "sacrum"}
_TRUNK = {"spine", "chest", "torso", "abdomen"}
_ENDS = {"head", "skull", "hand", "wrist", "foot", "ankle", "paw", "hoof"}
_DETAIL = {
    "face": {"face", "facial", "facs", "eye", "eyelid", "brow", "lip", "jaw", "tongue", "teeth"},
    "digit": {"finger", "index", "thumb", "pinky", "little", "ring", "metacarpal", "toe", "toes"},
    "accessory": {"cloth", "sleeve", "skirt", "cape", "hair", "garment", "jiggle", "weapon", "socket"},
}
_HELPERS = {"helper", "control", "ctrl", "ik", "fk", "pole", "twist", "roll", "corrective", "offset", "rfl"}


def _upper_leg(words):
    return bool(words & {"thigh", "upleg", "upperleg", "hip"} or (
        "leg" in words and words & {"up", "upper"}
    ))


def _override_ids(values: Iterable[str], field_name: str) -> set[str]:
    if isinstance(values, (str, bytes, Mapping)) or not isinstance(values, Iterable):
        raise ValueError(f"Pass {field_name} as a collection of joint IDs.")
    result = set()
    for value in values:
        if not isinstance(value, str) or not value:
            raise ValueError(f"Expected a nonempty joint ID in {field_name}.")
        result.add(value)
    return result


def _select_bodies(
    joints, children, included, poses, metadata, *, mode: str,
    include: Iterable[str], exclude: Iterable[str], leaves: bool, root: str,
) -> tuple[dict[str, list[str]], dict[str, Any], dict[str, set[str]]]:
    """Collapse helper joints into the next physical link without changing the rig."""
    if mode not in ("auto", "all"):
        raise ValueError("joint_selection must be 'auto' or 'all'.")
    include, exclude = _override_ids(include, "include_joints"), _override_ids(exclude, "exclude_joints")
    unknown = (include | exclude) - included
    if unknown:
        raise ValueError(f"Unknown joint or outside ragdoll root: {sorted(unknown)}")
    if include & exclude:
        raise ValueError(f"Cannot include and exclude the same joint: {sorted(include & exclude)}")

    labels = {}
    for key in included:
        joint = joints[key]
        role = (joint.get("attributes") or {}).get("joint_role")
        labels[key] = _joint_words(role or joint.get("name") or key)
    # Explicit character and foot mappings take precedence over inferred labels.
    identity = metadata.get("rig_mapping_identity")
    definition = identity.get("definition") if isinstance(identity, Mapping) else None
    mapped = definition.get("slots") if isinstance(definition, Mapping) else None
    for slots in (mapped, metadata.get("foot_lock_slots")):
        if not isinstance(slots, Mapping):
            continue
        for slot, key in slots.items():
            if isinstance(key, str) and key in included:
                labels[key] = _joint_words(slot)

    skipped, parents, endpoints = {}, {}, {}
    head_caps = []
    roots = [key for key in included if joints[key].get("parent_id") not in included]
    stack = [(key, "", "") for key in sorted(roots, reverse=True)]
    while stack:
        key, parent, detail = stack.pop()
        words = labels[key]
        branch = [child for child in children[key] if child in included]
        reason = ""
        if mode == "auto" and key not in include and key != root:
            if not detail:
                detail = next((group for group, names in _DETAIL.items() if words & names), "")
            reason = detail
            if not reason and words & _HELPERS:
                reason = "helper"
            if not parent and words & {"root", "reference", "origin"} and any(
                labels[child] & {"pelvis", "hips"} for child in branch
            ):
                reason = "scene root"
            if not reason and parent and math.dist(poses[parent][12:15], poses[key][12:15]) < 1e-8:
                reason = "coincident pivot"
            # A hip control may branch back from the lumbar spine to the
            # pelvis pivot. Keep its animation but avoid two colliding bodies
            # at that pivot. Connect both legs to the actual pelvis instead.
            pelvis = parents.get(parent)
            if (not reason and pelvis and labels[pelvis] & _HIPS
                    and sum(_upper_leg(labels[child]) for child in branch) >= 2
                    and math.dist(poses[pelvis][12:15], poses[key][12:15]) <=
                    1e-4 * math.dist(poses[pelvis][12:15], poses[parent][12:15])):
                parent = pelvis
                reason = "shared pelvis pivot"
        if key in exclude:
            reason = "excluded"
        if not reason and mode == "auto" and parent and words & {"head", "skull"} and not branch:
            # Many FBX rigs end at the head pivot. The neck alone leaves the
            # skull unprotected, so infer its volume from the incoming link.
            head_caps.append(key)
        elif not reason and not (branch or leaves or key in include):
            reason = "leaf"
        if reason:
            skipped[key] = reason
            if parent and reason == "leaf":
                endpoints[parent].append(key)
        else:
            parents[key] = parent
            endpoints[key] = []
            if parent:
                endpoints[parent].append(key)
            parent = key
        if mode == "auto" and words & _ENDS and not reason:
            detail = "below " + min(words & _ENDS)
            # Keep the real terminal span for fitting, including finger roots
            # and toe bases. A head tip is a better endpoint than a facial branch.
            tips = [child for child in branch if "tip" in labels[child]]
            endpoints[key].extend(tips or branch)
        for child in sorted(branch, reverse=True):
            stack.append((child, parent, detail))
    # Keep body and constraint ordering independent of source dictionary order.
    if not parents:
        raise ValueError("No physical joints remain. Check the root, include a joint explicitly or enable leaf joints.")
    targets = {key: sorted(set(endpoints[key])) for key in sorted(parents)}
    return targets, {"mode": mode, "selected": sorted(parents), "skipped": skipped,
                     "parent_joints": parents, "inferred_heads": head_caps}, labels


def _hinge_axes(poses, labels, parents, endpoints):
    """Find the flexion plane in bind space, then express it in the parent body."""
    def difference(a, b):
        return tuple(x - y for x, y in zip(a, b))

    def unit(v):
        length = math.hypot(*v)
        return tuple(x / length for x in v) if length > 1e-9 else ()

    def cross(a, b):
        return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])

    def dot(a, b):
        return sum(x*y for x, y in zip(a, b))

    links, knee_pairs, roots = {}, {}, {}
    for key, parent in parents.items():
        # Selection visits parents first, and may contain multiple armatures.
        roots[key] = roots[parent] if parent else key
        words = labels[key]
        if not parent or words & _HELPERS:
            continue
        knee = bool(words & {"knee", "calf", "shin", "stifle", "lowerleg"}) or (
            "leg" in words and not words & {"upper", "up"} and _upper_leg(labels[parent])
        )
        elbow = bool(words & {"elbow", "forearm", "lowerarm"}) or (
            "arm" in words and bool(words & {"fore", "lower"})
        )
        if not knee and not elbow:
            continue
        pivot = poses[key][12:15]
        incoming = unit(difference(pivot, poses[parent][12:15]))
        ends = {"foot", "ankle", "hock"} if knee else {"hand", "wrist", "carpus"}
        tip = max(endpoints[key], default=None, key=lambda child: (
            bool(labels[child] & ends), math.dist(pivot, poses[child][12:15])
        ))
        outgoing = unit(difference(poses[tip][12:15], pivot)) if tip else ()
        links[key] = (incoming, outgoing, knee)
        if knee:
            # Pair by common pelvis, so independent skeletons cannot set each
            # other's facing. Unknown or extra limbs still use their bend plane.
            side = words | labels[parent]
            left, right = bool(side & {"l", "left"}), bool(side & {"r", "right"})
            if left != right and parents[parent]:
                knee_pairs.setdefault(parents[parent], []).append((left, parent, incoming))

    forwards, root_directions = {}, {}
    for pelvis, pair in knee_pairs.items():
        if len(pair) != 2 or pair[0][0] == pair[1][0]:
            continue
        (_, left, l_down), (_, right, r_down) = sorted(pair, reverse=True)
        across = difference(poses[left][12:15], poses[right][12:15])
        up = tuple(-(a+b) for a, b in zip(l_down, r_down))
        if up:
            forwards[pelvis] = unit(cross(across, up))
            root_directions.setdefault(roots[pelvis], []).append(forwards[pelvis])

    result = {}
    for key, (incoming, outgoing, knee) in links.items():
        parent = parents[key]
        distal = outgoing or incoming
        axis = cross(incoming, outgoing) if incoming and outgoing else ()
        # A straight limb has no reliable cross product. Knees fold backward,
        # elbows forward. For bent limbs preserve the actual hinge plane.
        facing = forwards.get(parents[parent], ())
        directions = root_directions.get(roots[key], ())
        if not facing and len(directions) == 1:
            facing = directions[0]
        if facing and distal:
            preferred = unit(cross(facing, distal) if knee else cross(distal, facing))
            if preferred:
                if math.hypot(*axis) < 0.025:
                    axis = preferred
                elif dot(axis, preferred) < 0:
                    axis = tuple(-x for x in axis)
        basis = [unit(poses[parent][i:i+3]) for i in (0, 4, 8)]
        if math.hypot(*axis) <= 1e-9:
            # A lone, straight chain has no facing reference. Pick a stable
            # perpendicular from its rest frame rather than twisting the limb.
            guide = min(basis, key=lambda row: abs(dot(row, distal)))
            projection = dot(guide, distal)
            axis = difference(guide, tuple(projection*x for x in distal)) if distal else guide
        result[key] = list(unit(tuple(dot(row, axis) for row in basis)))
    return result


def _fit_body_shapes(poses, selected, parents, labels, head_caps):
    """Fit in metres, including imported centimetre rigs and small chains."""
    siblings = {}
    for key, parent in parents.items():
        if parent:
            siblings.setdefault(parent, []).append(key)
    result = {}
    for key in selected:
        parent = parents[key]
        children = selected[key]
        if labels[key] & _TRUNK:
            # Branching spines often have accessory, shoulder and chest bones.
            children = [c for c in children if labels[c] & (_TRUNK | {"neck"})] or children
        offsets = [_parent_anchor(poses[key], poses[child]) for child in children]
        # Capsules extend along local Y. Prefer the longest projection on
        # that axis at a branch, and center the shape on the actual segment.
        offset = max(offsets, key=lambda v: (abs(v[1]), math.hypot(*v)), default=[0, 0, 0])
        length = max(.01, math.hypot(*offset))
        radius = min(.25, .2 * length)
        if key in head_caps:
            incoming = _parent_anchor(poses[key], poses[parent])
            length = max(.01, 2 * math.hypot(*incoming))
            offset = [-2 * v for v in incoming]
            radius = .5 * length
        for other in siblings.get(parent, ()):
            if other != key:
                spacing = math.dist(poses[key][12:15], poses[other][12:15])
                radius = min(radius, .45 * spacing)
        radius = max(.005, radius)
        result[key] = length, {
            "shape": "capsule", "radius": radius,
            "half_height": max(0.0, .5 * abs(offset[1]) - radius),
            "center_offset": [value * .5 for value in offset],
        }
    _fit_torso_and_head(result, poses, parents, selected, labels)
    return result


def _fit_torso_and_head(geometry, poses, parents, selected, labels):
    """Use anatomical width even when local Y is perpendicular to the spine."""
    hip_width, spheres = {}, {}
    for key, parent in parents.items():
        words = labels[key]
        if words & _HIPS:
            legs = [c for c in selected[key] if _upper_leg(labels[c])]
            if len(legs) != 2:
                continue
            a, b = (_parent_anchor(poses[key], poses[child]) for child in legs)
            width = math.dist(a, b)
            if width <= .01:
                continue
            hip_width[key] = width
            # Hip sockets sit inside the pelvis. Cover their midpoint plus
            # a soft-tissue margin, independent of the first spine length.
            spheres[key] = ([.5 * (x + y) for x, y in zip(a, b)], .6 * width)
        elif words & _TRUNK and parent in hip_width:
            hip_width[key] = hip_width[parent]
            length, shape = geometry[key]
            if any(labels[c] & (_TRUNK | {"neck"}) for c in selected[key]):
                spheres[key] = (shape["center_offset"], min(.6 * hip_width[key], .8 * length))
        elif words & {"head", "skull"} and any("tip" in labels[c] for c in selected[key]):
            length, shape = geometry[key]
            spheres[key] = (shape["center_offset"], .5 * length)

    if not spheres:
        return
    spans = {key: _capsule_span(poses[key], shape) for key, (_, shape) in geometry.items()}
    for key, (offset, radius) in spheres.items():
        shape = {"shape": "capsule", "center_offset": offset, "half_height": 0.0, "radius": 0.0}
        point = _capsule_span(poses[key], shape)
        # A constraint disables collision only between its direct neighbors.
        # Leave clearance to all other capsules, including on folded rigs.
        for other, span in spans.items():
            if other == key or parents[key] == other or parents[other] == key:
                continue
            start, axis, size = span
            # Skip distant body parts before projecting onto a capsule.
            if math.dist(point[0], start) - math.hypot(*axis) - size < radius / .98:
                radius = min(radius, .98 * _capsule_gap(point, span))
        if radius < .005:
            continue
        shape["radius"] = radius
        spans[key] = point[0], point[1], radius
        geometry[key] = (4.0 * radius / 3.0, shape)  # equivalent length for mass = density * pi*r^2 * length


def _capsule_gap(a, b) -> float:
    """Closest point distance between two finite axes, less their radii."""
    start_a, axis_a, radius_a = a
    start_b, axis_b, radius_b = b
    delta = [x-y for x, y in zip(start_a, start_b)]
    def dot(u, v):
        return sum(x*y for x, y in zip(u, v))

    def limit(value):
        return min(1.0, max(0.0, value))

    aa, ab, bb = dot(axis_a, axis_a), dot(axis_a, axis_b), dot(axis_b, axis_b)
    ad, bd = dot(axis_a, delta), dot(axis_b, delta)
    determinant = aa * bb - ab * ab
    s = limit((ab * bd - bb * ad) / determinant) if determinant > 1e-12 * aa * bb else 0.0
    t = limit((ab * s + bd) / bb) if bb else 0.0
    s = limit((ab * t - ad) / aa) if aa else 0.0
    return math.hypot(*(d + s*x - t*y for d, x, y in zip(delta, axis_a, axis_b))) - radius_a - radius_b


def _capsule_span(pose, collider):
    basis = [tuple(v / math.hypot(*pose[i:i+3]) for v in pose[i:i+3]) for i in (0, 4, 8)]
    offset = collider["center_offset"]
    center = [pose[12+i] + sum(c * row[i] for c, row in zip(offset, basis)) for i in range(3)]
    axis = [v * 2 * collider["half_height"] for v in basis[1]]
    return [c - v*.5 for c, v in zip(center, axis)], axis, collider["radius"]


def _check_generated_capsules(poses, geometry, parents):
    # Only report intersections. Dense facial or corrective branches can
    # be intentional, and previously edited bodies may differ at runtime.
    spans = []
    for key, (_, collider) in geometry.items():
        start, axis, radius = _capsule_span(poses[key], collider)
        end_x = start[0] + axis[0]
        spans.append((min(start[0], end_x)-radius, max(start[0], end_x)+radius, key, (start, axis, radius)))
    spans.sort()
    examples = []
    checked = overlaps = 0
    complete = True
    for i, (_, right, key, capsule) in enumerate(spans):
        for j in range(i+1, len(spans)):
            left, _, other, second = spans[j]
            if left > right:
                break
            if checked >= 8192:
                complete = False
                break
            checked += 1
            if parents[key] == other or parents[other] == key:
                continue  # Neighbor collisions are disabled by their constraint.
            gap = _capsule_gap(capsule, second)
            if gap < -1e-6:
                overlaps += 1
                if len(examples) < 8:
                    examples.append({"first": key, "second": other, "penetration_m": -gap})
        if not complete:
            break
    messages = []
    if overlaps:
        messages.append(f"Found {overlaps} overlapping capsule pairs in the generated bind pose. "
                        "Review their radius, center offset or collision filters before simulation.")
    if not complete:
        messages.append("Overlap review reached its pair budget. Check smaller branches individually.")
    return {"complete": complete, "overlapping_pairs": overlaps, "examples": examples, "warnings": messages}


def _joint_world_poses(joints, children, transform):
    """Compose row matrices in the same scale, Z-X-Y, translation order as character_to_world."""
    x, y, z = (math.radians(float(v)) for v in transform.get("rotation") or (0, 0, 0))
    cx, cy, cz = math.cos(x), math.cos(y), math.cos(z)
    sx, sy, sz = math.sin(x), math.sin(y), math.sin(z)
    a, b, c = (float(v) for v in transform.get("scale") or (1, 1, 1))
    tx, ty, tz = (float(v) for v in transform.get("position") or (0, 0, 0))
    root = (
        a * (cz*cy + sz*sx*sy), a * sz*cx, a * (sz*sx*cy - cz*sy), 0,
        b * (cz*sx*sy - sz*cy), b * cz*cx, b * (cz*sx*cy + sz*sy), 0,
        c * cx*sy, -c * sx, c * cx*cy, 0,
        tx, ty, tz, 1,
    )
    identity = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    pending = [key for key, joint in joints.items() if not joint.get("parent_id")]
    poses = {}
    while pending:
        key = pending.pop()
        joint = joints[key]
        absolute = joint.get("bind_world_matrix") or joint.get("world_matrix")
        parent = root if absolute else poses.get(joint.get("parent_id"), root)
        local = tuple(float(v) for v in absolute or joint.get("local_matrix") or identity)
        if len(local) != 16:
            raise ValueError(f"Joint {key!r} requires a 4x4 transform.")
        # This path runs for every source joint, including omitted facial and
        # corrective bones. Avoid building 16 temporary iterators per transform.
        pose = tuple(
            sum((local[row] * parent[col], local[row+1] * parent[col+4],
                 local[row+2] * parent[col+8], local[row+3] * parent[col+12]))
            for row in (0, 4, 8, 12) for col in range(4)
        )
        if not all(math.isfinite(v) for v in pose) or any(math.hypot(*pose[i:i+3]) < 1e-12 for i in (0, 4, 8)):
            raise ValueError(f"Invalid or zero scale transform at joint {key!r}.")
        poses[key] = pose
        pending.extend(children[key])
    if len(poses) != len(joints):
        raise ValueError("The rig joint hierarchy contains a cycle or missing parent.")
    return poses


def _joint_rotation(pose: tuple[float, ...]) -> list[float]:
    # Rigid body Euler channels use XYZ, even when the actor uses ZXY.
    x, y, z = (tuple(v / math.hypot(*pose[i:i+3]) for v in pose[i:i+3]) for i in (0, 4, 8))
    horizontal = math.hypot(x[0], x[1])
    pitch = math.atan2(-x[2], horizontal)
    if horizontal < 1e-10:
        return [math.degrees(math.atan2(-z[1], y[1])), math.degrees(pitch), 0.0]
    return [math.degrees(math.atan2(y[2], z[2])), math.degrees(pitch), math.degrees(math.atan2(x[1], x[0]))]


def _parent_anchor(parent: tuple[float, ...], child: tuple[float, ...]) -> list[float]:
    # Coincident zero anchors collapse the limb. Measure the child's pivot
    # in the parent's rigid basis, with actor scale already in the distance.
    offset = [child[i] - parent[i] for i in range(12, 15)]
    return [sum(parent[i+j] * offset[j] for j in range(3)) / math.hypot(*parent[i:i+3]) for i in (0, 4, 8)]


__all__ = ["PhysicalAnimationState", "blend_physical_animation", "generate_ragdoll", "request_animation_recovery"]
