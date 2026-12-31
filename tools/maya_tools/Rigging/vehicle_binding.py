"""Maya channel access for the portable vehicle binding and verified wheel bake."""
from __future__ import annotations

from contextlib import contextmanager
import math
import uuid


_CHANNELS = ("tx", "ty", "tz", "ry", "rx")


class MayaVehicle:
    z_up = False

    def __init__(self):
        import maya.cmds as cmds
        from .vehicle_rig import _add_string, _scene_units_per_meter

        self.cmds = cmds
        self.set_property = _add_string
        self.units = _scene_units_per_meter()
        self.degrees = self.cmds.currentUnit(query=True, angle=True) == "deg"

    def root(self, name):
        matches = self.cmds.ls(name, long=True, transforms=True) or []
        if len(matches) != 1 or name not in (matches[0], matches[0].split("|")[-1]):
            raise ValueError("Identify one Maya transform by its exact name or path: " + name)
        return matches[0]

    def wheel(self, root, name):
        node = self.root(name)
        if self.cmds.nodeType(node) != "transform" or node.rsplit("|", 1)[0] != root:
            raise ValueError("Use a wheel transform directly beneath the chassis: " + name)
        return node

    def property(self, node, key):
        plug = node + "." + key
        return self.cmds.getAttr(plug) if self.cmds.objExists(plug) else None

    def preflight(self, root, nodes, *, links=(), bound=False):
        if any(abs(v - 1) > 1e-6 for v in self.cmds.xform(root, query=True, worldSpace=True, scale=True)):
            raise ValueError("Use a unit-scale chassis.")
        for node in [root, *nodes]:
            if self.cmds.referenceQuery(node, isNodeReferenced=True) or self.cmds.lockNode(node, query=True, lock=True)[0]:
                raise ValueError("Referenced or locked vehicle node: " + node)
            if node == root:
                continue
            offsets = ("rotateAxis", "rotatePivot", "scalePivot", "rotatePivotTranslate",
                       "scalePivotTranslate", "shear")
            if node not in links or not bound:
                offsets += ("rotate",)
            if (self.cmds.getAttr(node + ".rotateOrder") != 0 or not self.cmds.getAttr(node + ".inheritsTransform")
                    or any(abs(v) > 1e-6 for attr in offsets for v in self.cmds.getAttr(node + "." + attr)[0])
                    or any(abs(v - int(i % 5 == 0)) > 1e-6
                           for i, v in enumerate(self.cmds.getAttr(node + ".offsetParentMatrix")))):
                raise ValueError("Use an aligned XYZ transform with centered pivots: " + node)
            channels = (*_CHANNELS, "rz", "offsetParentMatrix")
            if node in links:
                if any(abs(v - 1.) > 1e-6 for v in self.cmds.getAttr(node + ".scale")[0]):
                    raise ValueError("Use a unit-scale mechanical link: " + node)
                channels += ("sx", "sy", "sz")
            for channel in channels:
                plug = node + "." + channel
                if (self.cmds.getAttr(plug, lock=True)
                        or self.cmds.listConnections(plug, source=True, destination=False)):
                    raise ValueError("Protecting a locked or driven channel: " + plug)

    @contextmanager
    def edit(self, root, nodes, properties):
        from .undo_utils import undo_chunk

        # Only touch a new chunk. Never undo an earlier artist operation.
        if not self.cmds.undoInfo(query=True, state=True):
            raise RuntimeError("Enable undo before editing a vehicle.")
        name = "Vehicle wheels " + uuid.uuid4().hex
        time = self.cmds.currentTime(query=True)
        try:
            with undo_chunk(name):
                try:
                    yield
                finally:
                    self.seek(time)
        except Exception:
            if self.cmds.undoInfo(query=True, undoName=True) == name:
                self.cmds.undo()
            raise

    def seek(self, frame):
        self.cmds.currentTime(frame, edit=True)

    def _write(self, node, channels, values, frame):
        for channel, value in zip(channels, values):
            if frame is None:
                self.cmds.setAttr(node + "." + channel, value)
            else:
                self.cmds.setKeyframe(node, attribute=channel, time=frame, value=value,
                                      inTangentType="linear", outTangentType="linear")

    def apply(self, node, center, steer, spin, *, frame):
        angles = (steer, spin)
        if self.degrees:
            angles = tuple(map(math.degrees, angles))
        if frame is None:
            self.cmds.setAttr(node + ".rz", 0.)
        self._write(node, _CHANNELS, (*(v * self.units for v in center), *angles), frame)

    def apply_link(self, node, center, angles, scale_x, *, frame):
        if self.degrees:
            angles = tuple(map(math.degrees, angles))
        self._write(node, ("tx", "ty", "tz", "rx", "ry", "rz", "sx"),
                    (*(v * self.units for v in center), *angles, scale_x), frame)

    def measure_link(self, node):
        matrix = self.cmds.xform(node, query=True, objectSpace=True, matrix=True)
        return [v / self.units for v in matrix[12:15]], tuple(matrix[i:i+3] for i in (0, 4, 8))

    def read_roll(self, node):
        value = self.cmds.getAttr(node + ".rx")
        return math.radians(value) if self.degrees else value

    def measure(self, node):
        translation = self.cmds.getAttr(node + ".translate")[0]
        spin, steer, _ = self.cmds.getAttr(node + ".rotate")[0]
        if self.degrees:
            spin, steer = math.radians(spin), math.radians(steer)
        return [v / self.units for v in translation], steer, spin
