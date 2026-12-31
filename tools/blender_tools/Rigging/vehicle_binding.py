"""Blender wheel channels in metres with local +X right, +Z up and -Y forward."""
from __future__ import annotations

from contextlib import contextmanager


class BlenderVehicle:
    z_up = True

    def __init__(self):
        import bpy

        self.bpy = bpy
        self.scene = bpy.context.scene
        self.metres = self.scene.unit_settings.scale_length

    def root(self, name):
        node = self.scene.objects.get(name)
        if node is None:
            raise ValueError("Missing Blender object: " + name)
        return node

    def wheel(self, root, name):
        node = self.root(name)
        if node.parent != root or node.parent_type != "OBJECT":
            raise ValueError("Use a wheel transform directly beneath the chassis: " + name)
        return node

    @staticmethod
    def property(node, key):
        return node.get(key)

    @staticmethod
    def set_property(node, key, value):
        node[key] = value

    def preflight(self, root, nodes, *, links=(), bound=False):
        from mathutils import Matrix

        self.bpy.context.view_layer.update()
        if root.library or any(abs(value - 1) > 1e-6 for value in root.matrix_world.to_scale()):
            raise ValueError("Use a local unit-scale chassis.")
        for node in nodes:
            if (node.library or node.constraints or node.animation_data or any(node.lock_location)
                    or any(node.lock_rotation)):
                raise ValueError("Protecting locked, linked, animated or driven wheel: " + node.name)
            if node in links and (any(node.lock_scale) or any(
                    abs(v - 1) > 1e-6 for v in (*node.scale, *node.delta_scale))):
                raise ValueError("Use an unlocked unit-scale mechanical link: " + node.name)
            rotation = () if node in links and bound else node.rotation_euler
            if (node.rotation_mode != "XYZ" or node.matrix_parent_inverse != Matrix.Identity(4)
                    or any(abs(v) > 1e-6 for v in (*rotation, *node.delta_rotation_euler,
                                                  *node.delta_location))):
                raise ValueError("Use a clean XYZ transform, without offsets: " + node.name)

    @contextmanager
    def edit(self, root, nodes, properties):
        # Background Blender has no interactive undo stack. Retain the exact old values.
        state = [(n, n.location.copy(), n.rotation_euler.copy(), n.scale.copy()) for n in nodes]
        tags = [(n, key, n.get(key)) for n in [root, *nodes] for key in properties]
        frame = self.scene.frame_current
        subframe = self.scene.frame_subframe
        try:
            yield
        except Exception:
            for node, center, rotation, scale in state:
                if node.animation_data:
                    action = node.animation_data.action
                    node.animation_data_clear()
                    if action and not action.users:
                        self.bpy.data.actions.remove(action)
                node.location, node.rotation_euler, node.scale = center, rotation, scale
            for node, key, value in tags:
                if value is not None:
                    node[key] = value
                elif key in node:
                    del node[key]
            raise
        finally:
            self.scene.frame_set(frame, subframe=subframe)

    def seek(self, frame):
        self.scene.frame_set(frame)

    def apply(self, node, center, steer, spin, *, frame):
        self._write(node, center, (spin, 0.0, steer), None, frame)

    def apply_link(self, node, center, angles, scale_x, *, frame):
        self._write(node, center, angles, scale_x, frame)

    def _write(self, node, center, angles, scale_x, frame):
        x, y, z = (v / self.metres for v in center)
        node.location = (x, -z, y)
        node.rotation_euler = angles
        if scale_x is not None:
            node.scale.x = scale_x
        if frame is not None:
            for attr in ("location", "rotation_euler"):
                if not node.keyframe_insert(data_path=attr, frame=frame):
                    raise RuntimeError("Failed to key vehicle part " + node.name)
            if scale_x is not None and not node.keyframe_insert(data_path="scale", index=0, frame=frame):
                raise RuntimeError("Failed to key link length " + node.name)

    def refresh_transforms(self):
        self.bpy.context.view_layer.update()

    def measure_link(self, node):
        matrix = node.matrix_local
        x, y, z = (v * self.metres for v in matrix.translation)
        return [x, z, -y], tuple(tuple(matrix.col[i][:3]) for i in range(3))

    def read_roll(self, node):
        return node.rotation_euler.x

    def measure(self, node):
        x, y, z = (v * self.metres for v in node.location)
        return [x, z, -y], node.rotation_euler.z, node.rotation_euler.x
