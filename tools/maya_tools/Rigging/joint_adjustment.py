"""Temporary independent Maya controls for the mapped deformation skeleton.

The native move command owns its undo entry. Attribute callbacks run inside it,
so the session retains exact local before/after values for the other transforms.
One-shot operations use a single undoable revision attribute on the same group.
"""
from contextlib import contextmanager
import json
import math

import maya.api.OpenMaya as om
import maya.cmds as cmds

from maya_tools.Rigging import joint_adjustment_face as face_rig
from maya_tools.Rigging import joint_adjustment_frames as frames
from maya_tools.Rigging import joint_adjustment_mapping as mapping
from maya_tools.Rigging.joint_adjustment_handles import (
    create_face_handle, create_follow_handle, create_handle, create_move_all_handle, orient_handle,
)
from maya_tools.Rigging import joint_placer as placer
from maya_tools.Rigging.placement import joint_axes


MODES = ("Off", "Mirror Delta", "Mirror Absolute")
SCOPES = ("Selected Controls", "Anatomical Region", "Entire Mapped Skeleton")
REGIONS = ("Legs", "Arms", "Torso", "Head", "Hands", "Face")
DEFAULT_VISIBLE_REGIONS = frozenset(REGIONS)
DEFAULT_MODE = "Mirror Delta"
DIRECTIONS = ("Mirror Left to Right", "Mirror Right to Left", "Mirror Selected to Opposite Side")
_CHAINS = [(side + a, side + b, side + c) for side in ("l_", "r_")
           for a, b, c in (("thigh", "knee", "ankle"), ("upperarm", "lowerarm", "hand"))]
_FOOT_CHAINS = [(side + "ankle", side + "toe", side + "toeTip") for side in ("l_", "r_")]
_FOLLOW_CHAINS = {"Move All": _CHAINS, "Adjust Limb": _CHAINS, "Adjust Foot": _FOOT_CHAINS}
_HANDLE_PREFIX = {"Move": "adjust_", "Move All": "adjustMoveAll_",
                  "Adjust Limb": "adjustLimb_", "Adjust Foot": "adjustFoot_",
                  "Adjust Surface": "adjustSurface_", "Move Face Section": "adjustSection_"}
_ALIGN_LIPS = "Align Lip Frames"
_SPINE_MIDDLE = ("spine1", "spine3", "spine5")
_MOVE_TOOL = "moveSuperContext"
_MOVE_OBJECT = 0
_MOVE_CUSTOM = 6
_ACTIVE = None
_LAST_APPLIED = None
_CONTROL_SELECTIONS = []


def applied_for_selection(namespace=""):
    """Return provenance only for the same live skeleton, mesh and accepted pose."""
    if not _LAST_APPLIED or _ACTIVE:
        return None
    pose, root_handle, mesh_handle = _LAST_APPLIED
    if not root_handle.isValid() or not mesh_handle.isValid():
        return None
    selected = cmds.ls(selection=True, long=True) or []
    if not selected:
        return None
    mesh = placer._as_mesh_transform(selected[0])
    if not cmds.objExists(pose["mesh"]) or not cmds.objExists(pose["root"]):
        return None
    if (_object(mesh) != mesh_handle.object() or _object(pose["mesh"]) != mesh_handle.object()
            or _object(pose["root"]) != root_handle.object()):
        return None
    if namespace and namespace.strip(":") != pose["root"].rsplit("|", 1)[-1].rpartition(":")[0]:
        return None
    for key, node in pose["nodes"].items():
        if not cmds.objExists(node) or math.dist(_world(node), pose["after"][key]) > 1e-6:
            return None
    return pose


def active_session():
    return _ACTIVE


def _object(node):
    return om.MSelectionList().add(node).getDependNode(0)


def _selection_memory(root):
    """Keep one selection per live skeleton without writing to the scene."""
    node = _object(root)
    _CONTROL_SELECTIONS[:] = [entry for entry in _CONTROL_SELECTIONS if entry[0].isValid()]
    for handle, memory in _CONTROL_SELECTIONS:
        if handle.object() == node:
            return memory
    memory = {}
    _CONTROL_SELECTIONS.append((om.MObjectHandle(node), memory))
    return memory


def _world(node):
    return tuple(cmds.xform(node, query=True, worldSpace=True, matrix=True))


def _channels(nodes):
    values = {}
    for node in nodes:
        attrs = ["translate", "rotate", "scale", "shear", "rotateAxis"]
        if cmds.nodeType(node) == "joint":
            attrs.extend(("jointOrient", "preferredAngle"))
        for attr in attrs:
            plug = node + "." + attr
            values[plug] = cmds.getAttr(plug)[0]
    return values


def _restore(channels):
    for plug, values in channels.items():
        if cmds.getAttr(plug)[0] != values:
            cmds.setAttr(plug, *values)


def _source_mesh(root, mesh):
    if not mesh:
        link = root + "." + placer.PLACEMENT_MESH_MESSAGE_ATTR
        linked = cmds.listConnections(link, source=True, destination=False) if cmds.objExists(link) else []
        if linked:
            mesh = linked[0]
        else:
            stored = root + "." + placer.PLACEMENT_MESH_ATTR
            if cmds.objExists(stored):
                mesh = cmds.getAttr(stored)
    if not mesh:
        selected = cmds.ls(selection=True, long=True)
        if len(selected) != 1:
            raise ValueError("Select the body mesh or fit the mapped skeleton first.")
        mesh = selected[0]
    matches = cmds.ls(placer._as_mesh_transform(mesh), long=True)
    if len(matches) != 1:
        raise ValueError("Select one unambiguous body mesh.")
    return matches[0]


@contextmanager
def _chunk(name):
    cmds.undoInfo(openChunk=True, chunkName=name)
    try:
        yield
    finally:
        cmds.undoInfo(closeChunk=True)


def _remove(ids):
    while ids:
        om.MMessage.removeCallback(ids.pop())


class AdjustmentSession:
    """One rig with a fixed anatomical plane, stable roll references and no constraints."""

    def __init__(self, body=None, face=None, root_joint=None, mesh=None, notify=None):
        data = mapping.build_mapping(body, face, root_joint)
        self.root = data["root"]
        self.mesh = _source_mesh(self.root, mesh)
        self.nodes = data["nodes"]
        self.regions = data["regions"]
        self.pairs = data["pairs"]
        self.plane = data["plane"]
        self.issues = data["issues"]
        self.notify = notify
        self.mode = DEFAULT_MODE if self.plane and self.pairs else "Off"
        self.options = dict(parent_aim=True, child_aim=True, planes=True, hinges=True,
                            twists=True, preserve_distal=True, move_face=False, plane_mode="Auto")
        self.controls = {}
        self.move_all_controls = {}
        self.limb_controls = {}
        self.foot_controls = {}
        self.surface_controls = {}
        self.face_main_controls = {}
        self._face_weights = {}
        self.lines = {}
        self.history = []
        self.manual_rotations = {}
        self.redo = []
        self._listeners = []
        self._lifetime = []
        self._busy = False
        self._unmatched = set()
        self._handle_inputs = {}
        self._drag = None
        self._drivers = set()
        self._pending = None
        self._revision = 0
        self._spine_drag = None
        self._spine_state = (0, None)
        self._previous_move_space = None
        self._previous_tool = None
        self._previous_selection = []
        self.visible_regions = DEFAULT_VISIBLE_REGIONS
        self.error = ""
        self.group = None

    @property
    def active(self):
        return _ACTIVE is self

    def _status(self, message, error=False):
        self.error = message if error else ""
        if error:
            cmds.warning(message)
        if self.notify:
            self.notify(message)

    def _snapshot(self):
        self.before = {key: _world(node) for key, node in self.nodes.items()}
        self._matrices = self.before.copy()
        self.points = {key: mat[12:15] for key, mat in self.before.items()}
        self.initial = self.points.copy()
        self.options["initial_points"] = self.initial
        self.options["initial_axes"] = {
            k: {axis: tuple(om.MVector(*m[i:i+3]).normal())
                for axis, i in zip("xyz", (0, 4, 8))}
            for k, m in self.before.items()
        }
        if self.plane and {"neck1", "pelvis"} <= self.points.keys():
            up = om.MVector(self.points["neck1"]) - om.MVector(self.points["pelvis"])
            self.options["forward"] = tuple((om.MVector(self.plane[1]) ^ up).normal())
        nodes = set(self.nodes.values())
        nodes.update(cmds.listRelatives(list(nodes), children=True, type="transform",
                                        fullPath=True) or [])
        self._original = _channels(sorted(nodes))
        self._local = self._original.copy()
        self._axes = {k: cmds.getAttr(node + ".displayLocalAxis") for k, node in self.nodes.items()}
        attr = self.root + "." + placer.REFERENCE_ATLAS_ATTR
        self.references = json.loads(cmds.getAttr(attr) or "[]") if cmds.objExists(attr) else []

    def enable(self):
        if _ACTIVE or self.group:
            raise RuntimeError("Finish the current adjustment session first.")
        if not cmds.undoInfo(query=True, state=True):
            raise RuntimeError("Enable Maya undo before starting manual adjustment.")
        if cmds.listConnections(list(self.nodes.values()), type="skinCluster",
                                source=False, destination=True):
            raise RuntimeError("Adjust the unskinned deformation skeleton before binding skin.")
        self._snapshot()
        # Building the plane curves can change the Maya selection.
        self._previous_selection = cmds.ls(selection=True, long=True) or []
        self._previous_tool = cmds.currentCtx()
        with _chunk("Enable Anatomical Adjustment"):
            self.group = "|" + cmds.createNode("transform", name="anatomicalAdjustment",
                                              skipSelect=True).split("|")[-1]
            try:
                self._create_controls()
                for name in ("armed", "revision"):
                    cmds.addAttr(self.group, longName=name, attributeType="long", hidden=True)
                obj = _object(self.group)
                self._lifetime.append(om.MNodeMessage.addAttributeChangedCallback(obj, self._state))
                self._lifetime.append(om.MNodeMessage.addNodeDestroyedCallback(obj, self._destroyed))
                cmds.setAttr(self.group + ".armed", 1)
                if not self.active:
                    raise RuntimeError("Could not attach adjustment callbacks.")
                self._select_initial_control()
            except Exception:
                self._detach()
                _remove(self._lifetime)
                cmds.delete(self.group)
                raise
        return self

    def _create_controls(self):
        size = max(0.01, placer.get_mesh_bounds(self.mesh)["height"] / 145.0)
        for attr in ("translate", "rotate", "scale"):
            cmds.setAttr(self.group + "." + attr, lock=True)
        for key, point in self.points.items():
            region = self.regions[key]
            if (region not in REGIONS or self.nodes[key] == self.root
                    or ("eyelid" in key and "eyelidTip" not in key)):
                continue
            self.controls[key] = self._create_handle(key, size)
        self._create_follow_controls(size)
        self._create_face_controls(size)
        self._orient_handles(self._matrices)
        for chain in _CHAINS:
            if not set(chain) <= self.points.keys():
                continue
            points = [self.points[key] for key in chain + chain[:1]]
            line = cmds.curve(degree=1, point=points, name="adjustPlane_" + chain[1])
            line = cmds.parent(line, self.group, relative=True)[0]
            self.lines[chain] = cmds.ls(line, long=True)[0]
            cmds.setAttr(line + ".template", True)
            cmds.setAttr(line + ".visibility", False)

    def _control_sets(self):
        return {"Move": self.controls, "Move All": self.move_all_controls,
                "Adjust Limb": self.limb_controls, "Adjust Foot": self.foot_controls,
                "Adjust Surface": self.surface_controls, "Move Face Section": self.face_main_controls}

    def _create_handle(self, key, size, command="Move"):
        prefix = _HANDLE_PREFIX[command]
        name = cmds.createNode("transform", parent=self.group, name=prefix + key,
                               skipSelect=True)
        node = self.group + "|" + name.split("|")[-1]
        if command in self._face_weights:
            create_face_handle(node, key, size, self._matrices[key], main=command == "Move Face Section")
        elif command == "Move All":
            create_move_all_handle(node, key, size)
        elif command in _FOLLOW_CHAINS:
            # Point back along the mapped chain, opposite its signed X aim.
            create_follow_handle(node, key, size, -1 if key.startswith("l_") else 1)
        else:
            create_handle(node, key, self.regions[key], size)
        cmds.setAttr(node + ".translate", *self.points[key])
        for attr in ("rx", "ry", "rz", "sx", "sy", "sz"):
            cmds.setAttr(node + "." + attr, lock=True, keyable=False)
        if self.regions[key] not in self.visible_regions:
            cmds.setAttr(node + ".visibility", False)
        return node

    def _create_follow_controls(self, size):
        for command, chains in _FOLLOW_CHAINS.items():
            controls = self._control_sets()[command]
            for chain in chains:
                key = chain[-1]
                if key not in controls and all(k in self.controls for k in chain):
                    controls[key] = self._create_handle(key, size, command)

    def _create_face_controls(self, size):
        defaults = placer.setup_hik.populate_default_face_map_from_scene()
        surface, main = face_rig.face_weights(defaults, self.initial)
        self._face_weights = {"Adjust Surface": surface, "Move Face Section": main}
        for command, groups in self._face_weights.items():
            controls = self._control_sets()[command]
            for key in groups:
                controls[key] = self._create_handle(key, size, command)

    def _handles(self, key):
        for controls in self._control_sets().values():
            if key in controls:
                yield controls[key]

    def _selection_roles(self, paths):
        """Resolve selected handles and mapped joints in Maya's selection order."""
        roles = {node: key for key in self.controls for node in self._handles(key)}
        roles.update({self.nodes[key]: key for key in self.controls})
        return tuple(dict.fromkeys(roles[node] for node in paths if node in roles))

    def _select_initial_control(self):
        if not self.controls:
            return
        incoming = self._selection_roles(self._previous_selection)
        memory = _selection_memory(self.root)
        remembered = memory.get("controls", ())
        # A scene joint automatically restored at finish is not a new request.
        # An explicit change of joint while the rig was off takes precedence.
        choices = (remembered, incoming) if incoming == memory.get("restored") else (incoming, remembered)
        for choice in choices:
            kinds = memory.get("kinds", {}) if choice is remembered else {}
            sets = self._control_sets()
            visible = [sets.get(kinds.get(k), self.controls).get(k, self.controls[k])
                       for k in choice if k in self.controls and self.regions[k] in self.visible_regions]
            if visible:
                cmds.select(visible, replace=True)
                return

        preferred = list(reversed(incoming))
        if "pelvis" in self.controls:
            preferred.append("pelvis")
        preferred.extend(self.controls)
        key = next((k for k in preferred if self.regions[k] in self.visible_regions), None)
        if key is None:
            # No enabled region has a mapped handle. Reveal the preferred one.
            key = preferred[0]
            region = self.regions[key]
            self.visible_regions = self.visible_regions.union({region})
            self.set_visibility(region, True)
        cmds.select(self.controls[key], replace=True)

    def _restore_selection(self, selected):
        if not selected or any(not node.startswith(self.group + "|") for node in selected):
            return  # Respect a new scene selection made by the artist.
        previous = [node for node in self._previous_selection if cmds.objExists(node)]
        if previous:
            cmds.select(previous, replace=True, noExpand=True)
        else:
            cmds.select(clear=True)

    def _state(self, msg, plug, other, data):
        if not msg & om.MNodeMessage.kAttributeSet:
            return
        name = plug.partialName(useLongNames=True)
        if name == "armed":
            if plug.asInt():
                self._attach()
            else:
                self._detach()
        elif name == "revision" and self.active:
            self._changed(None)

    def _set_move_space(self, entering):
        """Own the Move axis orientation only while the handles are active."""
        try:
            if not cmds.manipMoveContext("Move", exists=True):
                return  # Maya standalone has no interactive Move context.
            mode = cmds.manipMoveContext("Move", query=True, mode=True)
            current = {"mode": mode}
            if mode == _MOVE_CUSTOM:
                current["orientAxes"] = tuple(cmds.manipMoveContext(
                    "Move", query=True, orientAxes=True))
            if entering:
                self._previous_move_space = current
                target = {"mode": _MOVE_OBJECT}
            else:
                target = self._previous_move_space
            if target and target != current:
                cmds.manipMoveContext("Move", edit=True, **target)
        except (RuntimeError, TypeError) as exc:
            cmds.warning("Could not update the Move tool axis orientation: " + str(exc))
        finally:
            if not entering:
                self._previous_move_space = None

    def _switch_tool(self, entering):
        """Follow the armed state, including when Maya replays a rig transition."""
        recording = cmds.undoInfo(query=True, state=True)
        if recording:
            cmds.undoInfo(stateWithoutFlush=False)
        try:
            if entering and self._previous_tool is None:
                self._previous_tool = cmds.currentCtx()
            self._set_move_space(entering)
            target = _MOVE_TOOL if entering else self._previous_tool
            if target and cmds.currentCtx() != target and cmds.contextInfo(target, exists=True):
                cmds.setToolTo(target)
        except (RuntimeError, TypeError) as exc:
            cmds.warning("Could not switch Maya tools: " + str(exc))
        finally:
            if not entering:
                self._previous_tool = None
            if recording:
                cmds.undoInfo(stateWithoutFlush=True)

    def _attach(self):
        global _ACTIVE
        if self.active:
            return
        if om.MGlobal.isUndoing() or om.MGlobal.isRedoing():
            # Undo can restore a set of handles created before a frame update.
            self._orient_handles(self._matrices)
        self._listen()
        _ACTIVE = self
        self._switch_tool(entering=True)
        self._status("Rings move locally. Boxes carry limbs. Arrows move the middle joint. "
                     "Facial diamonds shape a curve. Wide bars move a brow or the mouth. " +
                     " ".join(self.issues))

    def _listen(self):
        for command, controls in self._control_sets().items():
            for role, node in controls.items():
                self._listeners.append(om.MNodeMessage.addAttributeChangedCallback(
                    _object(node), self._moved, (role, command)))
        for role in self.controls:
            self._listeners.append(om.MNodeMessage.addAttributeChangedCallback(
                _object(self.nodes[role]), self._rotated, role))
        for event in ("Undo", "Redo"):
            self._listeners.append(om.MEventMessage.addEventCallback(event, self._after_replay))
        for event in (om.MSceneMessage.kBeforeNew, om.MSceneMessage.kBeforeOpen):
            self._listeners.append(om.MSceneMessage.addCallback(event, self._scene_change))
        self._listeners.append(om.MSceneMessage.addCheckCallback(
            om.MSceneMessage.kBeforeSaveCheck, self._before_save))

    def _before_save(self, *_):
        self._status("Uncheck Enable Adjustment Rig to apply, or discard edits before saving.", True)
        return False

    def _scene_change(self, *_):
        self._detach()
        _remove(self._lifetime)

    def _destroyed(self, *_):
        self._detach()
        self._lifetime.clear()

    def _detach(self):
        global _ACTIVE
        _remove(self._listeners)
        self.end_spine_drag()
        self.end_drag()
        if self.active:
            _ACTIVE = None
            self._switch_tool(entering=False)
            self._status("Adjustment rig disabled.")

    def set_visibility(self, region, visible):
        if region in REGIONS:
            if visible:
                self.visible_regions = self.visible_regions.union({region})
            else:
                self.visible_regions = self.visible_regions.difference({region})
        with _chunk("Adjustment Display"):
            if region == "Planes":
                for line in self.lines.values():
                    cmds.setAttr(line + ".visibility", visible)
            elif region == "Axes":
                for key, node in self.nodes.items():
                    cmds.setAttr(node + ".displayLocalAxis", visible or self._axes[key])
            else:
                for key in self.controls:
                    if self.regions[key] == region:
                        for node in self._handles(key):
                            cmds.setAttr(node + ".visibility", visible)

    def begin_drag(self):
        self._drivers.clear()
        self._drag = self.points.copy()

    def end_drag(self):
        self._drivers.clear()
        self._drag = None

    def selected(self):
        lookup = {node: key for key in self.controls for node in self._handles(key)}
        return list(dict.fromkeys(lookup[node] for node in cmds.ls(selection=True, long=True)
                                  if node in lookup))

    def _moved(self, msg, plug, other, role):
        if (not self._busy and msg & om.MNodeMessage.kAttributeSet
                and plug.partialName(useLongNames=True) in
                ("translate", "translateX", "translateY", "translateZ")):
            key, command = role
            self._changed(key, component=plug.isChild, command=command)

    def _rotated(self, msg, plug, other, role):
        if (self.active and not self._busy and msg & om.MNodeMessage.kAttributeSet
                and plug.partialName(useLongNames=True) in ("rotate", "rotateX", "rotateY", "rotateZ")):
            try:
                self._observe_rotation(role)
            except Exception as exc:
                self._status(str(exc), True)

    def _observe_rotation(self, role):
        """A channel-box edit owns the joint rotation. Follow its actual subtree.

        Only a free Rotate channel can establish a new accepted frame here.
        Translation, driver, hierarchy, or scale changes still block validation.
        Maya owns undo of the rotation itself, including the inverse notification.
        """
        node = self.nodes[role]
        plug = node + ".rotate"
        rotation = cmds.getAttr(plug)[0]
        previous = self._local[plug]
        if math.dist(rotation, previous) < 1e-9:
            return
        frames._require_editable(node, ("rotate",))
        affected = {k: n for k, n in self.nodes.items() if n == node or n.startswith(node + "|")}
        for attr, value in _channels(affected.values()).items():
            if attr != plug and math.dist(value, self._local[attr]) > 1e-7:
                raise RuntimeError("Resolve the separate joint edit at " + attr)
        before = {k: self._matrices[k] for k in affected}
        after = {k: _world(path) for k, path in affected.items()}
        moved = {k for k, matrix in after.items() if math.dist(matrix[12:15], self.points[k]) > 1e-9}
        for key in moved:
            if key in self.controls:
                frames._require_editable(self.controls[key], ("translate",))
        self._busy = True
        suspend = cmds.undoInfo(query=True, state=True)
        try:
            if suspend:
                cmds.undoInfo(stateWithoutFlush=False)
            self.points.update({k: after[k][12:15] for k in moved})
            self._sync(moved)
            self._orient_handles(after)
        finally:
            if suspend:
                cmds.undoInfo(stateWithoutFlush=True)
            self._busy = False
        self._matrices.update(after)
        self._local[plug] = rotation
        prior = self.manual_rotations.get(role)
        if prior:
            previous = prior["start"]
            before = prior["event"]["before_matrices"]
        if math.dist(previous, rotation) < 1e-9:
            self.manual_rotations.pop(role, None)
        else:
            event = dict(command="Rotate joint", component="rotate", mode="Off",
                         direct=[role], mirrored=[], frames=[], source=[role], targets={},
                         dependent=sorted(k for k in affected if k != role and
                                          math.dist(before[k], after[k]) > 1e-9),
                         before_matrices=before, after_matrices=after,
                         before={role: previous}, after={role: rotation})
            self.manual_rotations[role] = dict(index=len(self.history), start=previous, event=event)
        self._status("Handles updated from " + role + " rotation.")

    def sync_joint_rotations(self):
        """Reconcile a direct rotation made before a listener was attached."""
        for key, node in self.nodes.items():
            if key in self.controls:
                self._observe_rotation(key)

    def _orient_handles(self, matrices, moved=None):
        """Align the handle rings and object axes, leaving Translate in world space."""
        for key, matrix in matrices.items():
            if key not in self.controls:
                continue
            # The proxy group is identity. Extract only the joint's world rotation
            # so scale and shear cannot distort its rings or translation distances.
            rotation = om.MTransformationMatrix(om.MMatrix(matrix)).rotation()
            angles = tuple(om.MAngle(angle).asUnits(om.MAngle.uiUnit()) for angle in rotation)
            hold_shape = (moved is not None and key.endswith("_hand")
                          and key not in moved and key + "Tip" in moved)
            for node in self._handles(key):
                if cmds.objExists(node):
                    overlay = node in (self.surface_controls.get(key), self.face_main_controls.get(key))
                    orient_handle(node, angles, hold_shape or (overlay and self.active))

    def _sync(self, changed, inputs=None):
        """Match the visible pivot without rewriting Maya's pending XYZ input."""
        inputs = inputs or {}
        for key in changed:
            for node in self._handles(key):
                if not cmds.objExists(node):
                    continue
                point = self.points[key]
                raw = inputs.get(key, point)
                if math.dist(cmds.getAttr(node + ".translate")[0], raw) > 1e-10:
                    cmds.setAttr(node + ".translate", *raw)
                # setAttr can deliver X, Y and Z separately. Writing a projected
                # vector into Translate between them corrupts the remaining
                # components and their native undo values. Offset the handle
                # pivot and rings together until the next full translation.
                if math.dist(raw, point) > 1e-10:
                    offset = om.MTransformationMatrix()
                    unit = om.MDistance(1.0, om.MDistance.uiUnit()).asCentimeters()
                    offset.setTranslation((om.MVector(point) - om.MVector(raw)) * unit,
                                          om.MSpace.kTransform)
                    cmds.setAttr(node + ".offsetParentMatrix", *offset.asMatrix(), type="matrix")
                    self._handle_inputs[key] = raw
                elif key in self._handle_inputs:
                    cmds.setAttr(node + ".offsetParentMatrix", *om.MMatrix(), type="matrix")
                    self._handle_inputs.pop(key)
        for chain, line in self.lines.items():
            if changed.intersection(chain):
                for i, role in enumerate(chain + chain[:1]):
                    cmds.xform(line + ".cv[%d]" % i, translation=self.points[role])

    def _replay(self, driver, undo, command):
        source, target = (self.history, self.redo) if undo else (self.redo, self.history)
        index = 0 if undo else 1
        # A viewport drag can produce many samples, yet Maya may replay a single
        # final translate. Match the destination rather than counting callbacks.
        controls = self._control_sets()[command]
        value = (cmds.getAttr(controls[driver] + ".translate")[0] if driver
                 else cmds.getAttr(self.group + ".revision"))
        for offset, entry in enumerate(reversed(source), 1):
            if entry["driver"] != driver or (driver and entry["event"]["command"] != command):
                break
            if driver is None and entry["revision"][index] != value:
                break
            native = entry.get("native", entry["points"])
            if (driver is None or math.dist(native[index][driver], value) < 1e-7
                    or (not undo and math.dist(entry["input"], value) < 1e-7)):
                self._unmatched.discard(driver)
                touched = set()
                channels = {}
                inputs = {}
                matrices = {}
                last_value = self.spine_straightness
                for _ in range(offset):
                    item = source.pop()
                    target.append(item)
                    if "spine" in item:
                        self._spine_state = item["spine"][index]
                    channels.update(item["local"][index])
                    self.points.update(item["points"][index])
                    inputs.update(item.get("native", item["points"])[index])
                    touched.update(item["points"][index])
                    field = "before_matrices" if undo else "after_matrices"
                    matrices.update(item["event"][field])
                self._matrices.update(matrices)
                _restore(channels)
                self._local.update(channels)
                self._sync(touched, inputs)
                self._orient_handles(matrices, touched)
                if last_value != self.spine_straightness:
                    self._status("Spine Straightness %d%%" % self.spine_straightness)
                return
        # Relative moves can replay each translate component separately.
        # Leave intermediate values intact until the full target matches.
        if driver:
            self._unmatched.add(driver)

    def _after_replay(self, *_):
        # A rejected edit has a native source move but no committed pose.
        # Correct that proxy only after Maya has replayed every translate axis.
        if self._unmatched and not self._busy:
            self._busy = True
            recording = cmds.undoInfo(query=True, state=True)
            try:
                if recording:
                    cmds.undoInfo(stateWithoutFlush=False)
                self._sync(self._unmatched, self._handle_inputs)
            finally:
                self._unmatched.clear()
                if recording:
                    cmds.undoInfo(stateWithoutFlush=True)
                self._busy = False

    def _changed(self, driver, component=False, command="Move"):
        if self._busy:
            return
        self._busy = True
        # Maya records callback writes even inside native undo/redo. Those
        # writes would otherwise bury the preceding gesture under pose edits.
        suspend = cmds.undoInfo(query=True, state=True)
        try:
            if suspend:
                cmds.undoInfo(stateWithoutFlush=False)
            if om.MGlobal.isUndoing() or om.MGlobal.isRedoing():
                self._replay(driver, om.MGlobal.isUndoing(), command)
            elif driver is None:
                self._commit(*self._pending)
            else:
                controls = self._control_sets()[command]
                point = cmds.getAttr(controls[driver] + ".translate")[0]
                if math.dist(self._handle_inputs.get(driver, self.points[driver]), point) > 1e-10:
                    if self._drag and self.mode != "Off":
                        # A multi-selection can also cause Maya to deliver a
                        # native move for the control we just mirrored.
                        if self.pairs.get(driver) in self._drivers:
                            self._sync({driver})
                            return
                        self._drivers.add(driver)
                    self._move(driver, point, command, component)
        except Exception as exc:
            if driver:
                self._sync({driver}, self._handle_inputs)
                if (self._drag and self.history and self.history[-1]["drag"] is self._drag
                        and self.history[-1]["driver"] == driver):
                    self.history[-1]["input"] = self._raw_input
            self._status(str(exc), True)
        finally:
            if suspend:
                cmds.undoInfo(stateWithoutFlush=True)
            self._busy = False

    def _plane_normal(self, key, points):
        for chain in _CHAINS:
            if key in chain and set(chain) <= points.keys():
                a, b, c = (om.MVector(points[role]) for role in chain)
                normal = (b - a) ^ (c - b)
                axis = "y" if chain[1].endswith("_knee") else "z"
                return (normal.normal() if normal.length() > 1e-8 else
                        om.MVector(self.options["initial_axes"][chain[0]][axis]))
        return None

    def _partner(self, key):
        partner = self.pairs.get(key)
        if partner not in self.controls:
            raise ValueError("Missing opposite control for %s (%s)." % (key, self.nodes[key]))
        return partner

    def _hand_target(self, key, point, start):
        """Constrain the displacement, preserving any existing out-of-plane offset."""
        chain = frames.inner_digit_chain(key)
        normal = None
        if chain and all(k in start for k in chain[1:]):
            normal = frames.knuckle_normal(chain, start, self.initial, self.options["initial_axes"])
        delta = om.MVector(point) - om.MVector(start[key])
        if self.options.get("finger_section"):
            axis = om.MVector(self.options["initial_axes"][key]["x"])
            # Intersect the two planes. Sequential projections can push the
            # result out of one plane when the normals are not perpendicular.
            if normal is not None:
                axis -= normal * (axis * normal)
            if axis.length() > 1e-8:
                axis.normalize()
                delta -= axis * (delta * axis)
        if normal is not None:
            delta -= normal * (delta * normal)
        return tuple(om.MVector(start[key]) + delta)

    def _move(self, key, point, command="Move", component=False):
        self._raw_input = point
        start = self._drag or self.points
        if self.options["plane_mode"] == "Preserve plane" and command in _HANDLE_PREFIX:
            normal = self._plane_normal(key, start)
            if normal is not None:
                delta = om.MVector(point) - om.MVector(start[key])
                point = tuple(om.MVector(point) - (delta * normal) * normal)
        if self.regions[key] == "Hands":
            point = self._hand_target(key, point, start)
            if math.dist(point, self.points[key]) <= 1e-9:
                self._sync({key}, self._handle_inputs)
                return
        targets = {key: point}
        links = {}
        if self.mode != "Off" and key in self.pairs:
            other = self._partner(key)
            targets[other] = mapping.reflect(start[key], start[other], point, self.plane, self.mode)
            if self.regions[key] == "Hands" and frames.inner_digit_chain(key):
                projected = self._hand_target(other, targets[other], start)
                if self.mode == "Mirror Absolute" and math.dist(projected, targets[other]) > 1e-6:
                    raise ValueError("Absolute reflection leaves the curl plane of " + other)
                targets[other] = projected
            links[other] = key
        if command in _HANDLE_PREFIX:
            self._commit(targets, links, command, key,
                         component=component and self.regions[key] == "Hands")
        else:
            self._dispatch(targets, links, command)

    @property
    def spine_straightness(self):
        return self._spine_state[0]

    @property
    def has_spine_span(self):
        return ("pelvis" in self.points and "spine5_Tip" in self.points
                and any(key in self.controls for key in _SPINE_MIDDLE))

    def _spine_axis(self):
        # Pick the height axis once from the initial pose, even on a tilted torso.
        return max(range(3), key=lambda i: abs(
            self.initial["spine5_Tip"][i] - self.initial["pelvis"][i]))

    def begin_spine_drag(self):
        self._spine_drag = object()

    def end_spine_drag(self):
        self._spine_drag = None

    def set_spine_straightness(self, percent):
        """Blend the unmodified offsets against the current pelvis-to-tip line."""
        if not self.active or not self.has_spine_span:
            raise ValueError("Spine straightness requires a pelvis, a spine pivot and Spine5_Tip.")
        if not 0 <= percent <= 100:
            raise ValueError("Spine straightness must be between 0 and 100 percent.")
        if percent == self.spine_straightness:
            return
        up = self._spine_axis()
        low = om.MVector(self.points["pelvis"])
        span = om.MVector(self.points["spine5_Tip"]) - low
        if abs(span[up]) < 1e-8:
            raise ValueError("Keep the pelvis and upper spine separated in height.")

        # Keep the original residual even at 100%, where the current shape
        # contains no information about the artist's curve.
        offsets = self._spine_state[1]
        targets = {}
        reference = {}
        for key in _SPINE_MIDDLE:
            if key not in self.controls:
                continue
            point = om.MVector(self.points[key])
            weight = (point[up] - low[up]) / span[up]
            if not 0 < weight < 1:
                raise ValueError("Place " + key + " between the pelvis and Spine5_Tip first.")
            line = low + span * weight
            line[up] = point[up]
            reference[key] = offsets[key] if offsets else tuple(point - line)
            targets[key] = tuple(line + om.MVector(reference[key]) * (1.0 - percent / 100.0))

        self._dispatch(targets, {}, "Spine Straightness", spine=(percent, reference))

    def _follow_spine(self, targets, start, follow):
        """Blend endpoint movement without changing the curve or the joint frames."""
        base, tip = "pelvis", "spine5_Tip"
        if base not in targets and tip not in targets:
            return
        if base not in start or tip not in start:
            return

        up = self._spine_axis()
        low, high = start[base], start[tip]
        new_low, new_high = targets.get(base, low), targets.get(tip, high)
        height = high[up] - low[up]
        new_height = new_high[up] - new_low[up]
        if abs(height) < 1e-8 or abs(new_height) < 1e-8 or height * new_height < 0:
            raise ValueError("Keep the pelvis and upper spine separated in height.")

        lower_delta = om.MVector(new_low) - om.MVector(low)
        upper_delta = om.MVector(new_high) - om.MVector(high)
        for key in _SPINE_MIDDLE:
            if key not in start or key in targets:
                continue
            # The residual from the pelvis-to-tip line is preserved exactly.
            # A manual change to an intermediate pivot becomes the new curve.
            weight = (start[key][up] - low[up]) / height
            follow(key, lower_delta * (1.0 - weight) + upper_delta * weight)

    def _follow_digits(self, targets, start, follow):
        """Carry only the middle two knuckles between each mapped base and tip."""
        if not any(self.regions[key] == "Hands" for key in targets):
            return
        for _, chain in frames.digit_chains():
            base, middle, distal, tip = chain[-4:]
            if base not in targets and tip not in targets:
                continue
            if middle in targets and distal in targets:
                continue
            if not all(key in self.controls for key in chain[-4:]):
                continue
            base_delta = om.MVector(targets.get(base, start[base])) - om.MVector(start[base])
            tip_delta = om.MVector(targets.get(tip, start[tip])) - om.MVector(start[tip])
            for key, delta in frames.digit_offsets(chain, self.initial, base_delta, tip_delta):
                follow(key, delta)

    def _distal_controls(self, end):
        branch = self.nodes[end] + "|"
        return (key for key in self.controls if self.nodes[key].startswith(branch))

    def _face_followers(self, weights, source, mirrored):
        """Include every mapped station reached by either side of a paired gesture."""
        followers = set(weights[source])
        if mirrored:
            opposite = self.pairs.get(source)
            followers.update(self.pairs[k] for k in weights.get(opposite, {}) if k in self.pairs)
        return followers

    def _selected_group(self, mirror=False):
        """Use the same moving group for a drag, reset and one-shot mirror."""
        roles = self.selected()
        selected = set(cmds.ls(selection=True, long=True) or [])
        for command, chains in _FOLLOW_CHAINS.items():
            controls = self._control_sets()[command]
            for _, middle, end in chains:
                if controls.get(end) in selected:
                    roles.append(middle)
                    if command == "Move All":
                        roles.extend(self._distal_controls(end))
        for command, weights in self._face_weights.items():
            for key, node in self._control_sets()[command].items():
                if node in selected:
                    paired = mirror or self.mode != "Off"
                    roles.extend(sorted(self._face_followers(weights, key, paired)))
        return list(dict.fromkeys(roles))

    def _follow_limb(self, targets, start, follow, command):
        """Distribute endpoint motion by the two initial lengths on each side."""
        controls = self._control_sets()[command]
        for base, middle, end in _FOLLOW_CHAINS[command]:
            if end not in targets:
                continue
            if end not in controls:
                raise ValueError("Incomplete limb mapping for " + end)
            upper = math.dist(self.initial[base], self.initial[middle])
            lower = math.dist(self.initial[middle], self.initial[end])
            if min(upper, lower) < 1e-8:
                raise ValueError("Cannot distribute motion along a collapsed limb at " + middle)
            delta = om.MVector(targets[end]) - om.MVector(start[end])
            follow(middle, delta * (upper / (upper + lower)))
            if command == "Move All":
                for key in self._distal_controls(end):
                    follow(key, delta)

    def _follow_face(self, targets, start, follow, command, links):
        """Reflect one surface gesture, including all of its weighted followers."""
        weights = self._face_weights[command]
        for source, point in list(targets.items()):
            if source in links:
                continue
            opposite = self.pairs.get(source)
            mirrored = opposite in links
            if mirrored and opposite not in weights:
                raise ValueError("Missing opposite facial control for " + source)
            delta = om.MVector(point) - om.MVector(start[source])
            if mirrored:
                # An optional station (for example a brow end) may exist on
                # only one side. It follows its own driver from either side.
                opposite_point = targets.get(opposite, self.points[opposite])
                opposite_delta = om.MVector(opposite_point) - om.MVector(start[opposite])
                for key, weight in weights[opposite].items():
                    if key not in self.pairs:
                        follow(key, opposite_delta * weight)
            for key in sorted(self._face_followers(weights, source, mirrored)):
                weight = weights[source].get(key, 0.0)
                partner = self.pairs.get(key)
                if not mirrored or not partner:
                    follow(key, delta * weight)
                    continue
                # Left and right profiles can differ slightly. A common weight
                # lets either side reverse the other without accumulating drift.
                weight = (weight + weights[opposite].get(partner, 0.0)) * .5
                offset = delta * weight
                follow(key, offset)
                reflected = mapping.reflect(start[key], start[partner],
                                            tuple(om.MVector(start[key]) + offset),
                                            self.plane, self.mode)
                follow(partner, om.MVector(reflected) - om.MVector(start[partner]))

    def _extend(self, targets, start, requested, command, links):
        """Derive linked articulation targets before solving either side's frames."""
        derived = set()

        def follow(key, delta):
            if key in self.controls and key not in targets and key not in requested:
                point = tuple(om.MVector(start[key]) + delta)
                if math.dist(point, self.points[key]) > 1e-9:
                    targets[key] = point
                    derived.add(key)

        if command in self._face_weights:
            self._follow_face(targets, start, follow, command, links)
            return derived, set()

        self._follow_spine(targets, start, follow)
        if "pelvis" in targets:
            delta = om.MVector(targets["pelvis"]) - om.MVector(start["pelvis"])
            follow("hipswing", delta)
            # The sagittal plane contains both anatomical up and forward.
            # Project out lateral motion so hip offsets stay independent.
            if self.plane:
                lateral = om.MVector(self.plane[1])
                along_body = delta - lateral * (delta * lateral)
                for thigh in ("l_thigh", "r_thigh"):
                    follow(thigh, along_body)

        if ({"neck1", "head1"}.intersection(targets) and "neck2" not in targets
                and {"neck1", "neck2", "head1"} <= self.controls.keys()):
            a, b = (om.MVector(targets.get(k, self.points[k])) for k in ("neck1", "head1"))
            targets["neck2"] = tuple((a + b) * 0.5)
            derived.add("neck2")

        if command in _FOLLOW_CHAINS:
            self._follow_limb(targets, start, follow, command)
            return derived, set()

        # An explicitly addressed endpoint owns its downstream scope, including
        # a grouped mirror or reset where only its middle pivot needs to change.
        grouped = {middle for _, middle, end in _CHAINS + _FOOT_CHAINS if end in requested}
        for key, point in list(targets.items()):
            if key in grouped or key.endswith(("_hand", "_ankle", "_handTip", "_toeTip")):
                continue
            limb = self.regions[key] in ("Legs", "Arms", "Hands")
            face = self.options["move_face"] and key == "head1"
            if not (face or (limb and not self.options["preserve_distal"])):
                continue
            if self.regions[key] == "Hands" and frames.inner_digit_chain(key):
                continue
            delta = om.MVector(point) - om.MVector(start[key])
            for child in self.controls:
                if child in targets or not self.nodes[child].startswith(self.nodes[key] + "|"):
                    continue
                if face and self.regions[child] != "Face":
                    continue
                follow(child, delta)
        # A rigid distal move or a whole-hand mirror already owns its targets.
        previous = derived.copy()
        self._follow_digits(targets, start, follow)
        return derived, derived - previous

    def _commit(self, targets, links, command, driver, spine=None, component=False):
        # A whole-region mirror or reset owns even points that already match.
        # Reserve them before filtering no-op writes so followers cannot move them.
        requested = targets.keys()
        align_lips = command == _ALIGN_LIPS
        targets = {k: tuple(v) for k, v in targets.items()
                   if align_lips or math.dist(v, self.points[k]) > 1e-9}
        if not targets:
            if driver:
                self._sync({driver}, self._handle_inputs)
            return
        mirrored = sorted(targets.keys() & links.keys())
        direct = (sorted(targets.keys() - links.keys())
                  if command not in ("Reset", _ALIGN_LIPS) and spine is None else [])
        start = self._drag if driver and self._drag else self.points
        dependent, digit_followers = self._extend(targets, start, requested, command, links)
        for key in targets:
            for node in self._handles(key):
                if not cmds.objExists(node):
                    raise RuntimeError("Missing adjustment control for %s (%s)." % (key, node))
                frames._require_editable(node, ("translate",))
            if self.options["plane_mode"] == "Preserve plane" and command != "Reset":
                normal = self._plane_normal(key, self.points)
                if normal is not None and abs((om.MVector(targets[key]) -
                                               om.MVector(self.points[key])) * normal) > 1e-6:
                    raise ValueError("Movement conflicts with the preserved plane of " + key)
        rollback = {}
        old_inputs = self._handle_inputs

        def before_write(nodes):
            current = _channels(nodes)
            for plug, value in current.items():
                if plug not in self._local or math.dist(value, self._local[plug]) > 1e-7:
                    raise RuntimeError("Skeleton changed outside the adjustment rig at " + plug)
            rollback.update(current)

        options = dict(self.options, mirrored=set(links), before_write=before_write,
                       previous_points=None if align_lips else self.points,
                       gesture_points=start, neck_midpoint="neck2" in dependent,
                       digit_followers=digit_followers)
        options["protected"] = {key for rec in self.history for key in
                                rec["event"]["direct"] + rec["event"]["mirrored"]}
        options["protected"].update(requested)
        if options["plane_mode"] == "Preserve roll":
            options["planes"] = False
        proposed = dict(self.points, **targets)
        old_points = self.points
        previous_spine = self._spine_state
        next_spine = previous_spine
        if spine is not None:
            next_spine = spine
        elif any(key in targets and key not in dependent for key in _SPINE_MIDDLE):
            next_spine = (0, None)
        try:
            solved = frames.solve(self.nodes, self.root, self.mesh, proposed, targets, options)
            dependent.update(solved["dependent"])
            for key in dependent:
                proposed[key] = _world(self.nodes[key])[12:15]
            touched = set(targets).union(dependent)
            rebuilt = touched.union(solved["frames"])
            after = {key: _world(self.nodes[key]) for key in rebuilt}
            before = {key: self._matrices[key] for key in rebuilt}
            local = _channels(solved["affected_nodes"])
            updated = {p: v for p, v in local.items() if self._local[p] != v}
            previous = {k: old_points[k] for k in touched}
            current = {k: proposed[k] for k in touched}
            old_inputs = {k: self._handle_inputs.get(k, previous[k]) for k in touched}
            new_inputs = current.copy()
            if component and driver in touched:
                new_inputs[driver] = self._raw_input
            self.points = proposed
            self._sync(touched, new_inputs)
            self._orient_handles(after, touched)
        except Exception:
            self.points = old_points
            _restore(rollback)
            self._sync(set(targets), old_inputs)
            if rollback:
                self._orient_handles({k: self._matrices[k] for k in self.controls
                                      if self.nodes[k] + ".rotate" in rollback})
            raise
        event = dict(command=command, mode=self.mode if not command.startswith("Mirror ") else MODES[2],
                     direct=direct, mirrored=mirrored, frames=solved["frames"],
                     dependent=sorted(dependent), source=sorted(set(direct).union(links.values())),
                     targets={k: links[k] for k in mirrored})
        if spine is not None:
            event.update(component="spine_straightness", percent=spine[0], dependent=sorted(touched))
        old_local = {p: self._local[p] for p in updated}
        # A viewport drag or one slider scrub owns a single undo record.
        gesture = self._spine_drag if spine is not None else self._drag
        if (gesture is not None and self.history and self.history[-1]["drag"] is gesture
                and self.history[-1]["driver"] == driver
                and self.history[-1]["event"]["command"] == command):
            prior = self.history.pop()
            previous_spine = prior["spine"][0]
            before.update(prior["event"]["before_matrices"])
            after = {**prior["event"]["after_matrices"], **after}
            prior_inputs = prior.get("native", prior["points"])
            old_inputs.update(prior_inputs[0])
            new_inputs = {**prior_inputs[1], **new_inputs}
            previous.update(prior["points"][0])
            current = {**prior["points"][1], **current}
            old_local.update(prior["local"][0])
            updated = {**prior["local"][1], **updated}
            for kind in ("dependent", "frames"):
                event[kind] = sorted(set(event[kind]).union(prior["event"][kind]))
        event.update(before=previous, after=current, before_matrices=before, after_matrices=after)
        self._matrices.update(after)
        self._spine_state = next_spine
        self.history.append(dict(driver=driver, drag=gesture, event=event,
                                 spine=(previous_spine, next_spine),
                                 revision=None if driver else self._marker,
                                 input=self._raw_input if driver else None,
                                 points=(previous, current), native=(old_inputs, new_inputs),
                                 local=(old_local, updated)))
        self._local.update(updated)
        self.redo.clear()
        if spine is not None:
            self._status("Spine Straightness %d%%" % spine[0])
            return
        self._status(command + "  " + ", ".join(event["source"][:3]) +
                     ("  →  " + ", ".join(mirrored[:3]) if mirrored else ""))

    def _dispatch(self, targets, links, command, spine=None):
        if not targets:
            raise ValueError("Select mapped controls or choose a region with paired controls.")
        if command != _ALIGN_LIPS and all(
                math.dist(self.points[k], point) < 1e-9 for k, point in targets.items()):
            self._status("Already at the requested positions.")
            return
        self.end_drag()
        self.error = ""
        self._pending = (targets, links, command, None, spine)
        try:
            if (spine is not None and self._spine_drag is not None and self.history
                    and self.history[-1]["drag"] is self._spine_drag):
                # The first sample created the Maya revision. Subsequent
                # samples replace only its final pose, never the undo start.
                self._changed(None)
                if self.error:
                    raise RuntimeError(self.error)
                return
            self._revision += 1
            self._marker = (cmds.getAttr(self.group + ".revision"), self._revision)
            with _chunk(command):
                cmds.setAttr(self.group + ".revision", self._revision)
            if self.error:
                raise RuntimeError(self.error)
        finally:
            self._pending = None

    def mirror(self, direction, scope=SCOPES[0], region=None):
        if direction not in DIRECTIONS or scope not in SCOPES:
            raise ValueError("Unknown mirror command or scope.")
        selected = [k for k in self._selected_group(mirror=True) if k.startswith(("l_", "r_"))]
        candidates = selected if scope == SCOPES[0] else [
            k for k in self.controls if k.startswith(("l_", "r_"))
            and (scope == SCOPES[2] or self.regions[k] == region)]
        if direction == DIRECTIONS[2]:
            if not selected or any(self._partner(k) in selected for k in selected):
                raise ValueError("Select one source per pair to establish mirror direction.")
            if scope != SCOPES[0] and len({k[:2] for k in selected}) != 1:
                raise ValueError("Select a source on one side for this scope.")
            side = None if scope == SCOPES[0] else selected[-1][:2]
        else:
            side = "l_" if direction == DIRECTIONS[0] else "r_"
        sources = {k if not side or k.startswith(side) else self._partner(k) for k in candidates}
        links = {self._partner(k): k for k in sorted(sources)}
        targets = {k: mapping.reflect(self.points[src], self.points[k], self.points[src],
                                      self.plane, MODES[2]) for k, src in links.items()}
        self._dispatch(targets, links, direction)

    def align_lip_frames(self):
        """Bring existing side lip rotations onto the fit curve in one Maya undo."""
        if not self.active:
            raise RuntimeError("Enable the adjustment rig before aligning lip frames.")
        bases = frames._lip_curve_bases(self.points)
        if not bases:
            raise ValueError("No mapped lip arcs with centers and corners.")
        self._dispatch({key: self.points[key] for key in bases}, {}, _ALIGN_LIPS)

    def reset_selected(self):
        self._dispatch({key: self.initial[key] for key in self._selected_group()}, {}, "Reset")

    def rotate_plane(self, degrees):
        selected = self.selected()
        chains = [chain for chain in _CHAINS if set(chain).intersection(selected)]
        if len(chains) != 1 or chains[0] not in self.lines:
            raise ValueError("Select a control on one arm or leg to rotate its plane.")
        start, middle, end = chains[0]
        a, b, c = (om.MVector(self.points[k]) for k in chains[0])
        if ((b - a) ^ (c - a)).length() < 1e-8:
            raise ValueError("Bend the limb before rotating its plane.")
        rotation = om.MQuaternion(math.radians(degrees), (c - a).normal())
        self._move(middle, tuple(a + (b - a).rotateBy(rotation)), "Rotate plane")

    def validate(self):
        self.sync_joint_rotations()
        for role, point in self.points.items():
            node = self.nodes[role]
            world = _world(node)
            if math.dist(world[12:15], point) > 1e-5 or math.dist(world, self._matrices[role]) > 1e-5:
                raise ValueError("The skeleton moved outside adjustment mode at " + node)
            if any(not cmds.objExists(handle) for handle in self._handles(role)):
                raise RuntimeError("Missing control for " + role + ". Undo deletion or discard.")
        namespace = self.root.rsplit("|", 1)[-1].rpartition(":")[0]
        if placer.is_studio_template_skeleton(self.root, namespace):
            return placer.validate_studio_final_joint_placement(
                self.mesh, self.root, fitted_positions=self.points, validate_orientations=True,
                validate_center_face_alignment=not self.references, validate_fingertip_centering=True,
                validate_neck2_midpoint=not self.references, validate_nose_root_local_zero=False)
        core = {key: self.points[name] for key, name in placer.TEMPLATE_CORE_JOINTS.items()
                if name in self.points}
        issues = placer.validate_anatomical_layout(core, placer.get_mesh_bounds(self.mesh))
        if issues:
            raise RuntimeError("\n".join(issues))
        return {"joint_count": len(self.nodes)}

    def _finish(self, discard):
        if not self.active:
            raise RuntimeError("Adjustment rig is not active.")
        changed = {}
        if discard:
            owned = {plug for item in self.history for plug in item["local"][1]}
            changed = {p: self._original[p] for p in owned if self._original[p] != self._local[p]}
            for plug in changed:
                node, attr = plug.rsplit(".", 1)
                frames._require_editable(node, (attr,))
        selected = cmds.ls(selection=True, long=True) or []
        roles = self._selection_roles(selected)
        with _chunk("Discard Adjustments" if discard else "Apply Adjustments"):
            # Native undo reselects the last handle after the rig reattaches.
            self._restore_selection(selected)
            # Disarm before restoring channels so undo restores them before reattaching.
            if cmds.objExists(self.group):
                cmds.setAttr(self.group + ".armed", 0)
            else:
                self._detach()
            _restore(changed)
            for key, value in self._axes.items():
                plug = self.nodes[key] + ".displayLocalAxis"
                if cmds.objExists(plug) and cmds.getAttr(plug) != value:
                    cmds.setAttr(plug, value)
            if cmds.objExists(self.group):
                cmds.delete(self.group)
        if roles and cmds.objExists(self.root):
            # Only a completed apply or discard replaces the last selection.
            restored = self._selection_roles(cmds.ls(selection=True, long=True) or [])
            kinds = {key: command for command, controls in self._control_sets().items()
                     for key, node in controls.items() if node in selected}
            _selection_memory(self.root).update(controls=roles, restored=restored, kinds=kinds)

    def discard(self):
        self._finish(True)

    def _helper_orientations(self):
        """Find pre-existing offsets on unmapped children tracked by the solver."""
        mapped = set(self.nodes.values())
        candidates = {
            plug.rsplit(".", 1)[0] for plug, values in self._original.items()
            if plug.endswith((".jointOrient", ".rotateAxis")) and max(map(abs, values)) > 1e-8
        } - mapped
        if not candidates:
            return {}
        namespace = self.root.rsplit("|", 1)[-1].rpartition(":")[0]
        if not placer.is_studio_template_skeleton(self.root, namespace):
            return {}

        pending = {}
        for node in sorted(candidates):
            if not cmds.objExists(node) or cmds.nodeType(node) != "joint":
                continue
            attrs = ("rotate", "jointOrient", "rotateAxis")
            for attr in attrs:
                plug = node + "." + attr
                if math.dist(cmds.getAttr(plug)[0], self._local[plug]) > 1e-7:
                    raise RuntimeError("Skeleton changed outside the adjustment rig at " + plug)
            frames._require_editable(node, attrs)
            if cmds.listConnections(node, type="skinCluster", source=False, destination=True):
                raise RuntimeError("Cannot adjust a skinned helper joint: " + node)
            pending[node] = {node + "." + attr: self._local[node + "." + attr] for attr in attrs}
        return pending

    def apply(self):
        # A studio fit stores the entire bind frame on Rotate. Imported helper
        # joints can still have offsets even when no handle touched that branch.
        # Keep the conversion and handle removal in one reversible Maya edit.
        if not self.active:
            raise RuntimeError("Adjustment rig is not active.")
        pending = self._helper_orientations()
        if not pending:
            return self._apply_pose()
        with _chunk("Apply Adjustments"):
            try:
                for node in pending:
                    joint_axes._move_joint_orientation_to_rotate(node, prepare_channels=False)
                return self._apply_pose()
            except Exception:
                for channels in pending.values():
                    _restore(channels)
                raise

    def _apply_pose(self):
        # Validate the live pose without refitting or changing accepted positions.
        global _LAST_APPLIED
        self.validate()
        events = [r["event"] for r in self.history]
        for rotation in reversed(list(self.manual_rotations.values())):
            events.insert(rotation["index"], rotation["event"])
        pose = dict(root=self.root, mesh=self.mesh, nodes=self.nodes.copy(), before=self.before,
                    after={k: _world(node) for k, node in self.nodes.items()},
                    reference_cases=self.references, events=events)
        self._finish(False)
        if events:
            _LAST_APPLIED = (pose, om.MObjectHandle(_object(self.root)),
                             om.MObjectHandle(_object(self.mesh)))
        return pose
