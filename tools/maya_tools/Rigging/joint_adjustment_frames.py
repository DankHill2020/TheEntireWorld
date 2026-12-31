"""World-space joint placement for independent anatomical adjustment controls.

All keys are anatomical roles resolved by the placement mapping. Only the write
pass modifies Maya. The adjustment session owns the undo chunk and rollback.
"""

import math

import maya.api.OpenMaya as om
import maya.cmds as cmds

from maya_tools.Rigging import joint_placer as placer
from maya_tools.Rigging.joint_adjustment_mapping import TWIST_SEGMENTS
from maya_tools.Rigging.placement.joint_axes import _upright_aim_basis
from maya_tools.Rigging.placement.joint_mapping import _eye_chains
from maya_tools.Rigging.placement.spine_and_face_orientation import _brow_basis, _lip_curve_bases


def _unit(vector, label):
    length = vector.length()
    if not math.isfinite(length) or length < 1.0e-8:
        raise ValueError("Cannot determine the direction of " + label)
    return vector / length


def _ordered_inside(distances, length):
    return all(a < b for a, b in zip([0.0] + distances, distances + [length]))


def _world(node):
    return cmds.xform(node, query=True, worldSpace=True, matrix=True)


def _nearest_normal(candidate, reference):
    """Keep the same roll hemisphere when the signed bend passes through zero."""
    if candidate.length() < 1.0e-8:
        return reference
    return candidate.normal() * (-1.0 if candidate * reference < 0.0 else 1.0)


def digit_chains():
    """Use the same ordered HIK roles for positioning and orientation."""
    for digit, slots in placer.setup_hik.digit_slots():
        yield digit, tuple(f"{digit}_{i:02d}" for i in range(1, len(slots) + 1))


def inner_digit_chain(role):
    """Resolve either free knuckle from the mapped HIK span, including thumbs."""
    return next((chain for _, chain in digit_chains() if role in chain[-3:-1]), None)


def _bend_normal(chord, origin, interior):
    return max((chord ^ (point - origin) for point in interior),
               key=lambda normal: normal.length(), default=om.MVector())


def knuckle_normal(chain, points, initial, axes):
    """Freeze the curl plane at gesture start, before the control is moved."""
    # As in the production finger check, exclude the in-hand joint or thumb root.
    start, *middle, tip = chain[1:]
    origin = om.MVector(points[start])
    chord = _unit(om.MVector(points[tip]) - origin, start + " to " + tip)
    bend = _bend_normal(chord, origin, (om.MVector(points[k]) for k in middle))
    if bend.length() > 1e-8:
        return bend.normal()

    # A straight digit has no geometric normal. Carry the authored bend axis
    # with the chord so moving either endpoint does not introduce a world axis.
    rest = _unit(om.MVector(initial[tip]) - om.MVector(initial[start]), start + " to " + tip)
    z = om.MVector(axes[start]["z"])
    normal = z - rest * (rest * z)
    if normal.length() < 1e-8:
        normal = rest ^ om.MVector(axes[start]["y"])
    return _unit(placer._rotate_vector_between_directions(normal, rest, chord), start + " curl plane")


def digit_offsets(chain, initial, base_delta, tip_delta):
    """Blend the endpoint deltas by rest arc length, retaining the artist's curl."""
    # The four phalanx slots follow the optional in-hand metacarpal.
    span = chain[-4:]
    lengths = [math.dist(initial[a], initial[b]) for a, b in zip(span, span[1:])]
    total = sum(lengths)
    if total < 1e-8:
        raise ValueError("Cannot distribute movement along a collapsed digit at " + span[0])
    for i, role in enumerate(span[1:-1], 1):
        t = sum(lengths[:i]) / total
        yield role, base_delta * (1.0 - t) + tip_delta * t


class _Frames:
    def __init__(self, nodes, mesh, positions, changed, options):
        self.nodes = nodes
        self.mesh = mesh
        self.surface = None
        self.options = options
        self.height = options.get("height")
        self.points = {key: om.MVector(*positions[key]) for key in nodes}
        self.changed = set(changed)
        self.dependent = set()
        self.bases = {}
        self.hinges = {}
        self.parent_aligned = set()
        self.axial_twists = set()
        self.preferred = {}
        self.references = {}
        self.forward = _unit(om.MVector(*options.get("forward", (0, 0, 1))), "forward")

    def reference(self, role):
        if role not in self.references:
            reference = self.options.get("initial_axes", {}).get(role)
            if reference is None:
                reference = placer._joint_world_axes(self.nodes[role])
            self.references[role] = {
                axis: om.MVector(reference[axis]) for axis in "xyz"
            }
        return self.references[role]

    def update_point(self, role, point):
        if (self.points[role] - point).length() < 1.0e-8:
            return
        if role in self.changed:
            raise ValueError("Cannot satisfy the adjusted position and dependency of " + role)
        self.points[role] = point
        self.dependent.add(role)

    def direction(self, start, end, sign):
        return _unit(self.points[end] - self.points[start], start + " to " + end) * sign

    def transport(self, role, axis, direction):
        original = self.reference(role)
        return placer._rotate_vector_between_directions(
            original[axis], original["x"], direction
        )

    def needs_aim(self, start, end):
        return (
            start in self.nodes and end in self.nodes and (
                (start in self.changed and self.options.get("child_aim", True))
                or (end in self.changed and self.options.get("parent_aim", True))
                or start in self.dependent or end in self.dependent
            )
        )

    def aim(self, start, end, sign, forward=False, tip=False):
        if not self.needs_aim(start, end):
            return
        x = self.direction(start, end, sign)
        if forward and "spine5_Tip" in self.nodes:
            y = self.reference("spine5_Tip")["y"]
        else:
            y = self.forward if forward else self.transport(start, "y", x)
        if (x ^ y).length() < 1.0e-8:
            y = self.transport(start, "y", x)
        self.bases[start] = placer._reference_roll_basis(x, y)
        if tip:
            self.bases[end] = self.bases[start]

    def limb(self, start, middle, end, sign, axis):
        if not all(key in self.nodes for key in (start, middle, end)):
            self.aim(start, middle, sign)
            self.aim(middle, end, sign)
            return
        upper = self.needs_aim(start, middle)
        lower = self.needs_aim(middle, end)
        if not (upper or lower):
            return
        if (not self.options.get("hinges", True)
                or not self.options.get("planes", True)
                or not self.options.get("parent_aim", True)
                or not self.options.get("child_aim", True)):
            self.aim(start, middle, sign)
            self.aim(middle, end, sign)
            return

        # With a common transverse axis, the two signed X directions differ
        # only by a local Y rotation at the knee or Z rotation at the elbow.
        top = self.direction(start, middle, sign)
        bottom = self.direction(middle, end, sign)
        roll = self.transport(start, axis, top)
        normal = _nearest_normal(top ^ bottom, roll)
        basis = placer._reference_roll_basis if axis == "y" else placer._reference_z_basis
        self.bases[start] = basis(top, normal)
        self.bases[middle] = basis(bottom, normal)
        bend = math.degrees(math.atan2((top ^ bottom) * normal, top * bottom))
        if self.nodes[middle].rpartition("|")[0] == self.nodes[start]:
            self.hinges[middle] = (0.0, bend, 0.0) if axis == "y" else (0.0, 0.0, bend)
        preferred = 0.0
        if axis == "y":
            # As in enforce_studio_knee_y_hinges, flex toward the back.
            backward = -1 if (normal ^ (bottom * sign)) * self.forward > 0 else 1
            preferred = bend + backward * placer.STUDIO_KNEE_PREFERRED_FLEXION_DEGREES
        self.preferred[middle] = (0.0, preferred, 0.0)

    def twists(self, prefix):
        """Carry axial offsets with each solved bone and distribute length changes."""
        distribute = self.options.get("twists", True)
        # Rebuild from the same authored stations even after a severe shortening
        # or a move with aim disabled. Reprojecting the last solve causes drift.
        start_pose = self.options.get("initial_points" if distribute else "gesture_points")

        def prior(key):
            if start_pose is not None:
                return om.MVector(*start_pose[key])
            return om.MVector(*_world(self.nodes[key])[12:15])

        for start, end, pattern, count in TWIST_SEGMENTS:
            start, end = prefix + start, prefix + end
            if start not in self.nodes or end not in self.nodes:
                continue
            if start not in self.bases and not self.changed.intersection((start, end)):
                continue
            parent_frame = self.bases.get(start)
            if parent_frame is None:
                axes = placer._joint_world_axes(self.nodes[start])
                parent_frame = tuple(axes[axis] for axis in "xyz")
            origin = self.points[start]
            old_segment = prior(end) - prior(start)
            old_axis = _unit(old_segment, start + " to " + end)
            segment = self.points[end] - origin
            # The right-side bone runs along negative local X. Retain that sign
            # even when an optional aim is disabled and the axis stays fixed.
            axis = parent_frame[0].normal()
            if axis * segment < 0.0:
                axis = -axis
            length = segment.length()
            old_length = old_segment.length()
            stretch = length - old_length if distribute else 0.0
            slots = [(i, prefix + pattern.format(i + 1)) for i in range(count)]
            slots = [(i, role) for i, role in slots if role in self.nodes]
            # Twist 1 keeps its proximal distance. Later twists share stretch.
            # If the segment becomes too short for those offsets, use the
            # original fractions so twists cannot cross or pass the endpoint.
            stations = [(prior(role) - prior(start)) * old_axis for _, role in slots]
            distances = [d + stretch * i / count for (i, _), d in zip(slots, stations)]
            if not _ordered_inside(distances, length):
                if _ordered_inside(stations, old_length):
                    distances = [d * length / old_length for d in stations]
                else:
                    distances = [length * (i + 1) / (count + 1) for i, _ in slots]
            for (_, role), distance in zip(slots, distances):
                self.update_point(role, origin + axis * distance)
                self.bases[role] = parent_frame
                self.axial_twists.add(role)
                if self.nodes[role].rpartition("|")[0] == self.nodes[start]:
                    self.parent_aligned.add(role)

    def body(self):
        for prefix, sign in (("l_", 1.0), ("r_", -1.0)):
            self.aim(prefix + "clavicle", prefix + "upperarm", sign)
            self.limb(prefix + "upperarm", prefix + "lowerarm", prefix + "hand", sign, "z")
            hand, tip = prefix + "hand", prefix + "handTip"
            self.aim(hand, tip, sign)
            if hand in self.bases:
                # The palm can have its own authored roll, including a half
                # turn relative to the wrist. Share signed X without losing it.
                x = self.bases[hand][0]
                self.bases[tip] = placer._reference_roll_basis(x, self.transport(tip, "y", x))
            self.limb(prefix + "thigh", prefix + "knee", prefix + "ankle", sign, "y")
            self.aim(prefix + "ankle", prefix + "toe", sign)
            self.aim(prefix + "toe", prefix + "toeTip", sign, tip=True)
            self.twists(prefix)

        # The studio spine has a shared vertical frame even when its pivots
        # are not vertically aligned. Moving these pivots preserves that roll.
        for chain in (("neck1", "neck2", "head1", "head1_Tip"),
                      ("jaw", "jaw_Tip"), ("tongue1", "tongue2", "tongue3", "tongue4")):
            for start, end in zip(chain, chain[1:]):
                self.aim(start, end, 1.0, forward=True, tip=end == chain[-1])

        if self.options.get("neck_midpoint"):
            # Both half-segments are collinear. A shared basis also keeps the
            # second neck joint at exactly zero local rotation on a direct chain.
            x = self.direction("neck1", "head1", 1.0)
            y = self.reference("spine5_Tip")["y"] if "spine5_Tip" in self.nodes else self.forward
            if (x ^ y).length() < 1.0e-8:
                y = self.transport("neck1", "y", x)
            self.bases["neck1"] = self.bases["neck2"] = placer._reference_roll_basis(x, y)
            if self.nodes["neck2"].rpartition("|")[0] == self.nodes["neck1"]:
                self.parent_aligned.add("neck2")

    def digit_plane(self, chain, sign):
        """Keep the knuckle, tip and edited points fixed in the common curl plane."""
        phalanges = chain[1:]
        start, end = phalanges[0], phalanges[-1]
        origin = self.points[start]
        chord = self.direction(start, end, sign)
        reference = self.transport(start, "z", chord)
        interior = phalanges[1:-1]
        locked = self.changed.union(self.options.get("protected", ()))
        tolerance = 1.0e-8
        # An isolated inner-knuckle edit owns only its selected pivot. Leave
        # every neighbor at its accepted position, even on a slightly uneven arc.
        inner_only = self.changed.intersection(phalanges).issubset(chain[-3:-1])
        whole = (inner_only or set(phalanges).issubset(self.options.get("mirrored", ()))
                 or set(chain[-3:-1]).issubset(self.options.get("digit_followers", ())))
        if not whole and set(phalanges).issubset(self.changed):
            # Moving a wrist with distal preservation off translates the
            # entire digit. A non-rigid multi-point edit still needs a solve.
            deltas = [
                self.points[role] - om.MVector(*_world(self.nodes[role])[12:15])
                for role in phalanges
            ]
            whole = all((delta - deltas[0]).length() <= 1.0e-8 for delta in deltas)
        if whole:
            # Keep a complete proportional move, rigid move or reflection
            # together, including small pre-existing deviations from the plane.
            # Check exactly the strongest plane and tolerance used by
            # validate_studio_final_joint_placement, without projecting away
            # a valid asymmetry or moving a requested mirror target.
            if self.height is None:
                self.height = placer.get_mesh_bounds(self.mesh)["height"]
            tolerance = max(1.0e-5, self.height * 0.005)
            locked.update(phalanges)
        anchors = [role for role in interior if role in locked]
        # Project the original dependent point on every update. Projecting
        # a previous projection repeatedly shrinks the arc as the plane rolls.
        baseline = self.options.get("initial_points", {})
        source = {
            role: self.points[role] if role in locked or role not in baseline
            else om.MVector(*baseline[role])
            for role in interior
        }
        # Partial endpoint assignments can leave a free pivot. Use the displaced
        # curve there. Direct inner-knuckle edits have no free neighbors.
        if any(role not in locked for role in interior) and all(k in baseline for k in chain[-4:]):
            base = chain[-4]
            offsets = digit_offsets(chain, baseline,
                                    self.points[base] - om.MVector(baseline[base]),
                                    self.points[end] - om.MVector(baseline[end]))
            for role, delta in offsets:
                if role in source and role not in locked:
                    source[role] += delta
        candidate = _bend_normal(chord, origin, (source[k] for k in anchors or interior))
        normal = _nearest_normal(candidate, reference)
        for role in interior:
            distance = (source[role] - origin) * normal
            if role in locked and abs(distance) > tolerance:
                raise ValueError("Cannot keep all adjusted finger points coplanar for " + role)
            if role not in locked:
                self.update_point(role, source[role] - normal * distance)
        return normal

    def digits(self):
        for digit, chain in digit_chains():
            if not self.changed.intersection(chain):
                continue
            sign = 1.0 if digit.startswith("l_") else -1.0
            phalanges = chain[1:]
            normal = None
            thumb_z = None
            if (self.changed.intersection(phalanges)
                    and all(role in self.nodes for role in phalanges)):
                normal = self.digit_plane(chain, sign)
            for i, (start, end) in enumerate(zip(chain, chain[1:])):
                if (start not in self.nodes or end not in self.nodes
                        or (thumb_z is None and not self.needs_aim(start, end))):
                    continue
                # The signed local offset on an existing digit can override
                # the handedness convention, especially in a rotated thumb.
                offset = cmds.getAttr(self.nodes[end] + ".translateX")
                aim_sign = math.copysign(1.0, offset) if abs(offset) > 1.0e-8 else sign
                x = self.direction(start, end, aim_sign)
                z = self.transport(start, "z", x)
                if digit.endswith("_thumb") and i:
                    # Match the approved roll transported onto the current
                    # thumb knuckle X, then project that Z along the chain.
                    if thumb_z is None:
                        thumb_z = z
                        if i > 1 and phalanges[0] in self.nodes:
                            thumb_z = placer._joint_world_axes(self.nodes[phalanges[0]])["z"]
                    z = thumb_z
                elif i and normal is not None and z * normal > 0.98:
                    # A nearly straight chain has an unstable geometric
                    # normal. Give the approved knuckle roll priority.
                    z = normal
                self.bases[start] = placer._reference_z_basis(x, z)
                if end == chain[-1]:
                    # The terminal aims along the final segment but owns its
                    # own approved roll. It can be 180 degrees from its parent.
                    tip_z = z if digit.endswith("_thumb") else self.transport(end, "z", x)
                    self.bases[end] = placer._reference_z_basis(x, tip_z)

    def _face_surface(self):
        if self.mesh and self.surface is None:
            self.surface = om.MFnMesh(placer._mesh_dag_path(self.mesh))
        return self.surface

    def surface_frame(self, role, up, tangent=None):
        """Orient an independent cheek or under-eye marker on the skin."""
        surface = self._face_surface()
        if tangent is not None:
            basis = _brow_basis(self.points[role], tangent, up, surface)
            if basis is not None:
                self.bases[role] = basis
            return
        if surface is None:
            z = self.reference(role)["z"]
        else:
            _, normal, _ = surface.getClosestPointAndNormal(
                om.MPoint(self.points[role]), om.MSpace.kWorld)
            z = _unit(normal, role + " surface normal")
        x = _unit(up ^ z, role + " surface tangent")
        self.bases[role] = x, z ^ x, z

    def _follow_frame(self, key, old, basis):
        """Apply the geometric change without snapping an authored rotation offset."""
        if basis is None:
            return
        if old is None:
            self.bases[key] = basis
            return
        if all((a - b).length() < 1e-10 for a, b in zip(old, basis)):
            return
        axes = placer._joint_world_axes(self.nodes[key])

        def carry(axis):
            return sum((new * (axis * prior) for prior, new in zip(old, basis)), om.MVector())

        self.bases[key] = placer._reference_roll_basis(carry(axes["x"]), carry(axes["y"]))

    def lips(self):
        """Follow the same curve as placement without snapping an older bind pose."""
        if not any("lip" in key for key in self.changed):
            return
        current = _lip_curve_bases(self.points)
        previous = self.options.get("previous_points")
        if previous is None:
            self.bases.update(current)
            return
        old = _lip_curve_bases(previous)
        for key, basis in current.items():
            if key in old:
                self._follow_frame(key, old[key], basis)

    def _brow(self, chain, up):
        brow = [key for key in chain if key in self.nodes]
        if not self.changed.intersection(brow) or len(brow) < 2:
            return
        previous = self.options.get("previous_points")
        surface = self._face_surface()
        for index, role in enumerate(brow):
            first = min(index, len(brow) - 2)
            start, end = brow[first], brow[first + 1]
            if role not in self.changed and not self.needs_aim(start, end):
                continue
            basis = _brow_basis(self.points[role], self.points[end] - self.points[start], up, surface)
            prior = None
            if previous is not None:
                tangent = om.MVector(previous[end]) - om.MVector(previous[start])
                prior = _brow_basis(om.MVector(previous[role]), tangent, up, surface)
            self._follow_frame(role, prior, basis)

    def _eyelid(self, pivot, tip):
        if not self.needs_aim(pivot, tip):
            return
        x = self.direction(pivot, tip, 1.0)
        basis = _upright_aim_basis(x)
        # Keep any authored roll about the aim, while matching the placement
        # projection exactly for freshly fitted lids.
        reference = self.reference(pivot)
        _, y, z = _upright_aim_basis(reference["x"])
        roll_y = basis[1] * (reference["y"] * y) + basis[2] * (reference["y"] * z)
        self.bases[pivot] = self.bases[tip] = placer._reference_roll_basis(x, roll_y)
        self.parent_aligned.add(tip)

    def face(self):
        up = om.MVector(0, 1, 0)
        if "head1" in self.nodes and "head1_Tip" in self.nodes:
            crown = self.points["head1_Tip"] - self.points["head1"]
            if crown.length() > 1.0e-8 and crown.normal() * up > 0.5:
                up = crown.normal()
        for eye, chain, tips in _eye_chains():
            self._brow(chain, up)
            for tip in tips:
                pivot = tip.replace("eyelidTip", "eyelid")
                if pivot not in self.nodes or tip not in self.nodes:
                    continue
                if eye in self.changed:
                    self.update_point(pivot, self.points[eye])
                self._eyelid(pivot, tip)

        self.lips()
        for role in self.changed:
            if role.startswith(("l_", "r_")) and any(
                    part in role for part in ("cheek", "undereye", "under_eye")):
                self.surface_frame(role, om.MVector(0, 1, 0))

    def write(self):
        """Apply parents first and compensate the first untouched child of each branch."""
        edited = self.changed.union(self.dependent, self.bases)
        roles = {self.nodes[role]: role for role in edited}
        before = {}
        targets = {}
        for node, role in roles.items():
            matrix = _world(node)
            before[node] = matrix[:]
            if role in self.bases:
                for i, axis in enumerate(self.bases[role]):
                    row = slice(i * 4, i * 4 + 3)
                    scale = om.MVector(*matrix[row]).length()
                    matrix[row] = list(axis * scale)
            matrix[12:15] = list(self.points[role])
            targets[node] = matrix
            for child in cmds.listRelatives(
                node, children=True, type="transform", fullPath=True
            ) or []:
                if child not in roles:
                    before[child] = targets[child] = _world(child)

        # A moved parent can produce the exact desired matrix by inheritance.
        # Compare relative transforms before guarding or writing any channel.
        matrices = set()
        preserve = {}
        zero = {}
        preferences = {}
        order = sorted(targets, key=lambda path: (path.count("|"), path))
        for node in order:
            role = roles.get(node)
            parent = node.rpartition("|")[0]
            initial, final = before[node], targets[node]
            if parent in targets:
                initial = om.MMatrix(initial) * om.MMatrix(before[parent]).inverse()
                final = om.MMatrix(final) * om.MMatrix(targets[parent]).inverse()
            attrs = []
            if role is not None:
                if role in self.parent_aligned and any(cmds.getAttr(node + ".rotate")[0]):
                    zero.setdefault(node, []).append("rotate")
                    attrs.append("rotate")
                for attr in ("jointOrient", "rotateAxis"):
                    if any(cmds.getAttr(node + "." + attr)[0]):
                        zero.setdefault(node, []).append(attr)
                        attrs.append(attr)
                if role in self.preferred and not _matches(
                    cmds.getAttr(node + ".preferredAngle")[0], self.preferred[role], 1.0e-8
                ):
                    preferences[node] = self.preferred[role]
                    attrs.append("preferredAngle")
            clean_twist = role in self.axial_twists and any(cmds.getAttr(node + ".translate")[0][1:])
            if node in zero or clean_twist or not _matches(initial, final, 1.0e-10):
                matrices.add(node)
                attrs.extend(("translate", "rotate", "scale", "shear", "rotateAxis"))
                preserve[node] = {
                    attr: cmds.getAttr(node + "." + attr)[0] for attr in ("scale", "shear")
                }
            if attrs:
                _require_editable(node, attrs)

        # The session snapshots precisely the nodes this solve is about to
        # write. No artist changes on unrelated branches enter its rollback.
        before_write = self.options.get("before_write")
        if before_write:
            before_write(order)
        for node in order:
            for attr in zero.get(node, ()):
                cmds.setAttr(node + "." + attr, 0.0, 0.0, 0.0)
            if node in matrices:
                cmds.xform(node, worldSpace=True, matrix=targets[node])
                # A world matrix decomposition may introduce tiny residual
                # shear, or an equivalent three-axis turn at deep knee bends.
                for attr, values in preserve[node].items():
                    if cmds.getAttr(node + "." + attr)[0] != values:
                        cmds.setAttr(node + "." + attr, *values)
                if roles.get(node) in self.parent_aligned and any(cmds.getAttr(node + ".rotate")[0]):
                    cmds.setAttr(node + ".rotate", 0.0, 0.0, 0.0)
                if roles.get(node) in self.axial_twists:
                    # Maya's world matrix decomposition leaves tiny residuals.
                    # Pin both channels exactly, then verify the world target
                    # below just as for any other solved joint.
                    cmds.setAttr(node + ".translate", cmds.getAttr(node + ".translateX"), 0.0, 0.0)
                hinge = self.hinges.get(roles.get(node))
                if hinge and not _matches(cmds.getAttr(node + ".rotate")[0], hinge, 1.0e-8):
                    cmds.setAttr(node + ".rotate", *hinge)
            if node in preferences:
                cmds.setAttr(node + ".preferredAngle", *preferences[node])
            if not _matches(_world(node), targets[node], 1.0e-6):
                raise RuntimeError("Could not preserve the intended world transform of " + node)
        return order


def _require_editable(node, attrs):
    selection = om.MSelectionList()
    selection.add(node)
    dependency = om.MFnDependencyNode(selection.getDependNode(0))
    if dependency.isLocked or dependency.isFromReferencedFile:
        raise RuntimeError("Cannot adjust a locked or referenced node: " + node)
    if dependency.findPlug("offsetParentMatrix", False).isDestination:
        raise RuntimeError("Cannot adjust a driven offsetParentMatrix on " + node)
    for attr in attrs:
        plug = dependency.findPlug(attr, False)
        if plug.isFreeToChange(True, True) != om.MPlug.kFreeToChange:
            raise RuntimeError("Locked or driven adjustment channel: " + node + "." + attr)


def _matches(a, b, tolerance):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def solve(nodes, root, mesh, positions, changed, options=None):
    """Solve one user transaction using full DAG paths and accepted world positions."""
    frames = _Frames(nodes, mesh, positions, changed, options or {})
    for role in frames.changed:
        if role == "origin":
            raise ValueError("The skeleton origin cannot be adjusted.")
        if nodes[role] != root and not nodes[role].startswith(root + "|"):
            raise ValueError("Adjusted joint is outside the mapped skeleton: " + role)
        if not all(map(math.isfinite, positions[role])):
            raise ValueError("Invalid position for " + role)
    frames.body()
    frames.digits()
    frames.face()
    affected = frames.write()
    return {
        "frames": sorted(frames.bases),
        "dependent": sorted(frames.dependent),
        "affected_nodes": affected,
    }
