"""3ds Max PRS wheel tracks. Preserve unwrapped spin in the Euler controller."""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from math import cos, dist, sin


class MaxVehicle:
    z_up = True

    def __init__(self):
        import pymxs

        self.pymxs = pymxs
        self.rt = pymxs.runtime
        self.units = float(self.rt.units.decodeValue("1m"))
        if self.units <= 0:
            raise ValueError("Cannot resolve 3ds Max scene length units.")
        self.frame = None
        self.tracks = {}
        self.scales = {}
        # A Max scene can contain duplicate display names, even among siblings.
        self.index = {}
        for node in self.rt.objects:
            self.index.setdefault(str(node.name), []).append(node)

    def root(self, name):
        matches = self.index.get(name, [])
        if len(matches) != 1:
            raise ValueError("Identify exactly one Max node: " + name)
        return matches[0]

    def wheel(self, root, name):
        node = self.root(name)
        if node.parent != root:
            raise ValueError("Use a wheel transform directly beneath the chassis: " + name)
        channels = []
        for attr in ("position", "rotation"):
            controller = self.rt.getPropertyController(node, self.rt.name(attr))
            for axis in "XYZ":
                key = self.rt.name(axis + "_" + attr)
                curve = self.rt.getPropertyController(controller, key)
                if curve is None:
                    raise ValueError("Use Position XYZ and Euler XYZ controllers on " + name)
                channels.append(curve)
        self.tracks[name] = channels
        return node

    def property(self, node, key):
        value = self.rt.getUserProp(node, key)
        if value is None:
            return None
        if not str(value).startswith("TC1_"):
            raise ValueError("Reserved vehicle property already in use: " + key)
        return bytes.fromhex(str(value)[4:]).decode("utf-8")

    def set_property(self, node, key, value):
        # Keep user properties free of quotes, line breaks and Max type coercion.
        self.rt.setUserProp(node, key, "TC1_" + value.encode("utf-8").hex())

    def preflight(self, root, nodes, *, links=(), bound=False):
        rt = self.rt
        if any(abs(rt.length(row) - 1) > 1e-6
               for row in (root.transform.row1, root.transform.row2, root.transform.row3)):
            raise ValueError("Use a unit-scale chassis.")
        for node in nodes:
            tracks = self.tracks[str(node.name)]
            if any(rt.numKeys(track) != 0 or rt.classOf(track) not in (rt.Bezier_Float, rt.Linear_Float)
                   for track in tracks):
                raise ValueError("Protecting an animated or driven wheel: " + str(node.name))
            if node in links:
                scale = rt.getPropertyController(node, rt.name("scale"))
                if (scale is None or rt.classOf(scale) not in (rt.Bezier_Scale, rt.Linear_Scale)
                        or rt.numKeys(scale) != 0 or rt.length(scale.value - rt.Point3(1, 1, 1)) > 1e-6):
                    raise ValueError("Use a clean unit-scale Bezier or Linear scale controller on " + str(node.name))
                self.scales[str(node.name)] = scale
            if (node not in links or not bound) and any(abs(float(track.value)) > 1e-6 for track in tracks[3:]):
                raise ValueError("Use an aligned XYZ vehicle transform: " + str(node.name))

    @contextmanager
    def edit(self, root, nodes, properties):
        # pymxs.undo rolls back and suppresses block exceptions. Propagate the failure.
        failure = None
        with self.pymxs.undo(True, "Bind or bake vehicle wheels"):
            try:
                yield
            except Exception as exc:
                failure = exc
                raise
        if failure is not None:
            raise failure

    def seek(self, frame):
        self.frame = frame

    def apply(self, node, center, steer, spin, *, frame):
        self._write(node, center, (spin, 0.0, steer), None, frame)

    def apply_link(self, node, center, angles, scale_x, *, frame):
        self._write(node, center, angles, scale_x, frame)

    def _write(self, node, center, angles, scale_x, frame):
        x, y, z = (v * self.units for v in center)
        with self.pymxs.animate(frame is not None):
            with self.pymxs.attime(frame) if frame is not None else nullcontext():
                for track, value in zip(self.tracks[str(node.name)], (x, -z, y, *angles)):
                    track.value = value
                if scale_x is not None:
                    self.scales[str(node.name)].value = self.rt.Point3(scale_x, 1., 1.)

    def measure_link(self, node):
        with self.pymxs.attime(self.frame) if self.frame is not None else nullcontext():
            matrix = node.transform * self.rt.inverse(node.parent.transform)
            p = matrix.row4
            axes = tuple((row.x, row.y, row.z) for row in (matrix.row1, matrix.row2, matrix.row3))
            return [v / self.units for v in (p.x, p.z, -p.y)], axes

    def read_roll(self, node):
        with self.pymxs.attime(self.frame) if self.frame is not None else nullcontext():
            return float(self.tracks[str(node.name)][3].value)

    def measure(self, node):
        with self.pymxs.attime(self.frame) if self.frame is not None else nullcontext():
            tracks = self.tracks[str(node.name)]
            spin = float(tracks[3].value)
            steer = float(tracks[5].value)
            matrix = node.transform * self.rt.inverse(node.parent.transform)
            for row, axis in ((matrix.row1, (cos(steer), sin(steer), 0)),
                              (matrix.row2, (-sin(steer)*cos(spin), cos(steer)*cos(spin), sin(spin)))):
                v = self.rt.normalize(row)
                if dist((v.x, v.y, v.z), axis) > 1e-5:
                    raise RuntimeError("Max wheel rotation disagrees with its local axes: " + str(node.name))
            p = matrix.row4
            return [v / self.units for v in (p.x, p.z, -p.y)], steer, spin
