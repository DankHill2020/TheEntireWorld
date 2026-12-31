"""Draw simulation constraints, particles, emitters and diagnostic overlays."""
from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF

from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import (
    MayaViewportCamera,
    _add_vectors as _vec_add,
    _normalize_vector as _vec_normalize,
    _scale_vector as _vec_scale,
)


def draw_simulation_world(owner: Any, painter: QPainter, w: int, h: int) -> None:
    world = getattr(owner, "simulation_world", None)
    if world is None:
        return
    camera = getattr(owner, "viewport_camera", MayaViewportCamera())

    def project(point) -> tuple[float, float, float]:
        display = owner.shared_local_to_display_local(tuple(float(value) for value in point))
        return camera.project_world_to_screen(display, float(w), float(h))

    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    for curve in list(getattr(world, "curve_fields", []) or []):
        projected = [project(point) for point in curve.points]
        painter.setPen(QPen(QColor(245, 205, 70, 210), 2, Qt.DashLine))
        for first, second in zip(projected, projected[1:]):
            if first[2] > camera.near_clip and second[2] > camera.near_clip:
                painter.drawLine(QPointF(first[0], first[1]), QPointF(second[0], second[1]))
        if curve.closed and len(projected) > 2 and projected[-1][2] > camera.near_clip and projected[0][2] > camera.near_clip:
            painter.drawLine(QPointF(projected[-1][0], projected[-1][1]), QPointF(projected[0][0], projected[0][1]))
    for constraint in list(getattr(world, "constraints", []) or [])[:6000]:
        if not constraint.enabled:
            continue
        first = world.particles[constraint.first]
        second = world.particles[constraint.second]
        ax, ay, ad = project(first.position)
        bx, by, bd = project(second.position)
        if ad <= camera.near_clip or bd <= camera.near_clip:
            continue
        if constraint.constraint_type == "bend":
            color = QColor(90, 145, 255, 80)
        elif constraint.constraint_type == "shear":
            color = QColor(255, 165, 65, 105)
        else:
            color = QColor(80, 235, 170, 135)
        painter.setPen(QPen(color, 1))
        painter.drawLine(QPointF(ax, ay), QPointF(bx, by))
    colors = {
        "water": QColor(45, 155, 255, 210),
        "goo": QColor(90, 230, 95, 220),
        "gravy": QColor(165, 95, 45, 225),
        "soup": QColor(215, 145, 55, 225),
        "jello": QColor(235, 70, 125, 215),
        "playdoh": QColor(230, 75, 95, 230),
        "glass": QColor(175, 225, 245, 150),
        "metal": QColor(165, 175, 190, 235),
        "cotton": QColor(230, 230, 225, 220),
        "silk": QColor(225, 130, 210, 220),
        "denim": QColor(55, 95, 185, 225),
        "fire": QColor(255, 105, 20, 225),
        "plasma": QColor(80, 225, 255, 235),
    }
    surface_faces = list(getattr(world, "surface_faces", []) or [])
    for face in surface_faces[:6000]:
        if len(face) < 3 or min(face) < 0 or max(face) >= len(world.particles):
            continue
        projected = [project(world.particles[index].position) for index in face]
        if any(point[2] <= camera.near_clip for point in projected):
            continue
        material = world.particles[face[0]].material
        face_color = QColor(colors.get(material, QColor(210, 220, 230, 210)))
        face_color.setAlpha(90 if material == "glass" else 65)
        painter.setPen(QPen(face_color.lighter(135), 1))
        painter.setBrush(QBrush(face_color))
        painter.drawPolygon(QPolygonF([QPointF(point[0], point[1]) for point in projected]))
    effect_system = getattr(world, "effect_system", None)
    if effect_system is not None:
        handle = owner.fx_emitter_screen_handle() if getattr(
            owner, "_fx_manipulator_emitter_id", ""
        ) else None
        if handle is not None and float(handle["depth"]) > camera.near_clip:
            center = handle["screen"]
            pulse = 1.0 + 0.08 * math.sin(time.monotonic() * 7.0)
            painter.setBrush(QBrush(QColor(45, 225, 255, 65)))
            painter.setPen(QPen(QColor(80, 235, 255, 245), 2.5))
            painter.drawEllipse(center, 13.0 * pulse, 13.0 * pulse)
            painter.setPen(QPen(QColor(220, 252, 255, 235), 1.5))
            painter.drawLine(QPointF(center.x() - 20.0, center.y()), QPointF(center.x() + 20.0, center.y()))
            painter.drawLine(QPointF(center.x(), center.y() - 20.0), QPointF(center.x(), center.y() + 20.0))
            painter.setPen(QPen(QColor(190, 248, 255, 245), 1.0))
            painter.drawText(QPointF(center.x() + 18.0, center.y() - 14.0), "LIVE EMITTER")
        for emitter in effect_system.emitters:
            renderer_type = str(emitter.renderer.get("type") or "sprite").lower()
            emitter_particles = [
                particle for particle in world.particles
                if particle.alive and particle.emitter_id == emitter.emitter_id
            ]
            if renderer_type == "beam":
                points = [project(particle.position) for particle in sorted(emitter_particles, key=lambda item: item.particle_id)]
                painter.setPen(QPen(QColor(150, 220, 255, 220), 2))
                for first, second in zip(points, points[1:]):
                    if first[2] > camera.near_clip and second[2] > camera.near_clip:
                        painter.drawLine(QPointF(first[0], first[1]), QPointF(second[0], second[1]))
            elif renderer_type == "ribbon":
                for particle in emitter_particles[:4000]:
                    trail = effect_system.trail_history.get(particle.particle_id, ())
                    points = [project(position) for position in trail]
                    color = QColor.fromRgbF(*particle.color)
                    painter.setPen(QPen(color, max(1.0, particle.size * 1.5)))
                    for first, second in zip(points, points[1:]):
                        if first[2] > camera.near_clip and second[2] > camera.near_clip:
                            painter.drawLine(QPointF(first[0], first[1]), QPointF(second[0], second[1]))
    exotic_view = dict(getattr(owner, "_exotic_simulation_view", {}) or {})
    if exotic_view.get("trails"):
        painter.setPen(QPen(QColor(95, 205, 255, 155), 1.25))
        for history in list((getattr(owner, "_exotic_particle_trails", {}) or {}).values())[:4096]:
            points = [project(position) for position in history]
            for first, second in zip(points, points[1:]):
                if first[2] > camera.near_clip and second[2] > camera.near_clip:
                    painter.drawLine(QPointF(first[0], first[1]), QPointF(second[0], second[1]))
    if exotic_view.get("field_lines"):
        painter.setBrush(Qt.NoBrush)
        for force in list(getattr(world, "fields", ()) or ())[:64]:
            if not getattr(force, "enabled", True):
                continue
            center = tuple(float(value) for value in force.center)
            vector = _vec_normalize(tuple(float(value) for value in force.vector))
            magnitude = max(0.25, min(3.0, abs(float(force.strength))))
            start = project(center)
            end = project(_vec_add(center, _vec_scale(vector, magnitude)))
            if start[2] <= camera.near_clip or end[2] <= camera.near_clip:
                continue
            color = QColor(100, 190, 255, 210) if "magnetic" in str(force.field_type) else QColor(255, 205, 75, 210)
            painter.setPen(QPen(color, 2.0, Qt.DashLine))
            painter.drawLine(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
            painter.drawEllipse(QPointF(start[0], start[1]), 4.0, 4.0)
        painter.setPen(QPen(QColor(80, 225, 255, 130), 1.0))
        for grid in list(getattr(world, "pic_grids", ()) or ())[:4]:
            electric = getattr(grid, "electric_field", None)
            if electric is None:
                continue
            resolution = electric.shape[:3]
            strides = tuple(max(1, int(value) // 5) for value in resolution)
            for x in range(0, resolution[0], strides[0]):
                for y in range(0, resolution[1], strides[1]):
                    for z in range(0, resolution[2], strides[2]):
                        vector = tuple(float(value) for value in electric[x, y, z])
                        magnitude = math.sqrt(sum(value * value for value in vector))
                        if magnitude <= 1.0e-8:
                            continue
                        position = tuple(
                            float(grid.bounds_min[axis])
                            + (float(grid.bounds_max[axis]) - float(grid.bounds_min[axis]))
                            * (index / max(1, resolution[axis] - 1))
                            for axis, index in enumerate((x, y, z))
                        )
                        direction = tuple(value / magnitude for value in vector)
                        glyph_length = max(0.06, min(0.4, math.log1p(magnitude) * 0.15))
                        field_end = _vec_add(position, _vec_scale(direction, glyph_length))
                        start = project(position)
                        end = project(field_end)
                        if start[2] > camera.near_clip and end[2] > camera.near_clip:
                            painter.drawLine(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
        for grid in list(getattr(world, "magnetic_grids", ()) or ())[:4]:
            magnetic = getattr(grid, "magnetic_field", None)
            current = getattr(grid, "current_density", None)
            if magnetic is None:
                continue
            resolution = magnetic.shape[:3]
            strides = tuple(max(1, int(value) // 5) for value in resolution)
            for x in range(0, resolution[0], strides[0]):
                for y in range(0, resolution[1], strides[1]):
                    for z in range(0, resolution[2], strides[2]):
                        position = tuple(
                            float(grid.bounds_min[axis])
                            + (float(grid.bounds_max[axis]) - float(grid.bounds_min[axis]))
                            * (index / max(1, resolution[axis] - 1))
                            for axis, index in enumerate((x, y, z))
                        )
                        vector = tuple(float(value) for value in magnetic[x, y, z])
                        magnitude = math.sqrt(sum(value * value for value in vector))
                        if magnitude > 1.0e-8:
                            direction = tuple(value / magnitude for value in vector)
                            field_end = _vec_add(position, _vec_scale(direction, max(0.08, min(0.45, math.log1p(magnitude) * 0.18))))
                            start, end = project(position), project(field_end)
                            if start[2] > camera.near_clip and end[2] > camera.near_clip:
                                painter.setPen(QPen(QColor(185, 105, 255, 150), 1.2))
                                painter.drawLine(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
                        if current is not None:
                            current_vector = tuple(float(value) for value in current[x, y, z])
                            current_magnitude = math.sqrt(sum(value * value for value in current_vector))
                            if current_magnitude > 1.0e-5:
                                direction = tuple(value / current_magnitude for value in current_vector)
                                current_end = _vec_add(position, _vec_scale(direction, max(0.05, min(0.25, math.log1p(current_magnitude) * 0.12))))
                                start, end = project(position), project(current_end)
                                if start[2] > camera.near_clip and end[2] > camera.near_clip:
                                    painter.setPen(QPen(QColor(255, 135, 55, 120), 1.0))
                                    painter.drawLine(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
    if bool(getattr(owner, "show_simulation_diagnostics", False)):
        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(QColor(255, 196, 55, 210), 1.5, Qt.DashLine))
        for collider in list(getattr(world, "plane_colliders", []) or [])[:64]:
            normal = tuple(float(value) for value in collider.normal)
            origin = tuple(float(value) * float(collider.offset) for value in normal)
            start = project(origin)
            end = project(tuple(origin[index] + normal[index] for index in range(3)))
            if start[2] > camera.near_clip and end[2] > camera.near_clip:
                painter.drawLine(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
                painter.drawEllipse(QPointF(start[0], start[1]), 5.0, 5.0)
        for collider in list(getattr(world, "sphere_colliders", []) or [])[:512]:
            center = tuple(float(value) for value in collider.center)
            projected_center = project(center)
            edge_x = project((center[0] + float(collider.radius), center[1], center[2]))
            edge_y = project((center[0], center[1] + float(collider.radius), center[2]))
            if projected_center[2] <= camera.near_clip:
                continue
            radius = max(
                3.0,
                math.hypot(edge_x[0] - projected_center[0], edge_x[1] - projected_center[1]),
                math.hypot(edge_y[0] - projected_center[0], edge_y[1] - projected_center[1]),
            )
            painter.drawEllipse(QPointF(projected_center[0], projected_center[1]), radius, radius)
        painter.setPen(QPen(QColor(255, 135, 45, 150), 1.0))
        remaining_edges = 6000
        for collider in list(getattr(world, "mesh_colliders", []) or []):
            vertices = list(getattr(collider, "vertices", []) or [])
            for face in list(getattr(collider, "faces", []) or []):
                if remaining_edges <= 0 or len(face) < 2:
                    break
                for first_index, second_index in zip(face, (*face[1:], face[0])):
                    if min(first_index, second_index) < 0 or max(first_index, second_index) >= len(vertices):
                        continue
                    first, second = project(vertices[first_index]), project(vertices[second_index])
                    if first[2] > camera.near_clip and second[2] > camera.near_clip:
                        painter.drawLine(QPointF(first[0], first[1]), QPointF(second[0], second[1]))
                        remaining_edges -= 1
        for contact in list(getattr(world, "debug_contacts", []) or [])[-4096:]:
            point = tuple(contact.get("point") or (0.0, 0.0, 0.0))
            normal = tuple(contact.get("normal") or (0.0, 1.0, 0.0))
            penetration = max(0.0, float(contact.get("penetration", 0.0) or 0.0))
            start = project(point)
            normal_length = max(0.08, min(0.75, 0.15 + penetration))
            end = project(tuple(float(point[index]) + float(normal[index]) * normal_length for index in range(3)))
            if start[2] <= camera.near_clip or end[2] <= camera.near_clip:
                continue
            color = QColor(255, 72, 95, 235)
            painter.setPen(QPen(color, 2.0))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QPointF(start[0], start[1]), 3.0, 3.0)
            painter.drawLine(QPointF(start[0], start[1]), QPointF(end[0], end[1]))
        for joint in list(getattr(world, "debug_physics_joints", []) or [])[:2048]:
            first_anchor = tuple(joint.get("first_anchor") or (0.0, 0.0, 0.0))
            second_anchor = tuple(joint.get("second_anchor") or first_anchor)
            first_point, second_point = project(first_anchor), project(second_anchor)
            if first_point[2] <= camera.near_clip or second_point[2] <= camera.near_clip:
                continue
            broken = bool(joint.get("broken", False))
            color = QColor(255, 72, 95, 235) if broken else QColor(80, 225, 155, 235)
            painter.setPen(QPen(color, 2.0, Qt.DashLine if broken else Qt.SolidLine))
            painter.setBrush(QBrush(color))
            painter.drawLine(QPointF(first_point[0], first_point[1]), QPointF(second_point[0], second_point[1]))
            painter.drawEllipse(QPointF(first_point[0], first_point[1]), 6.0, 6.0)
            painter.drawEllipse(QPointF(second_point[0], second_point[1]), 6.0, 6.0)
            axis = _vec_normalize(tuple(float(value) for value in joint.get("axis") or (1.0, 0.0, 0.0)))
            axis_end = project(_vec_add(first_anchor, _vec_scale(axis, 0.75)))
            if axis_end[2] > camera.near_clip:
                painter.setPen(QPen(QColor(80, 180, 255, 245), 3.0))
                painter.setBrush(QBrush(QColor(80, 180, 255, 245)))
                painter.drawLine(QPointF(first_point[0], first_point[1]), QPointF(axis_end[0], axis_end[1]))
                painter.drawEllipse(QPointF(axis_end[0], axis_end[1]), 5.0, 5.0)
            arc_points = [project(tuple(point)) for point in joint.get("limit_arc") or ()]
            painter.setPen(QPen(QColor(255, 196, 55, 225), 2.0))
            for arc_first, arc_second in zip(arc_points, arc_points[1:]):
                if arc_first[2] > camera.near_clip and arc_second[2] > camera.near_clip:
                    painter.drawLine(QPointF(arc_first[0], arc_first[1]), QPointF(arc_second[0], arc_second[1]))
            if bool(joint.get("motor_enabled", False)):
                speed = float(joint.get("motor_speed", 0.0) or 0.0)
                motor_end = project(tuple(first_anchor[index] + axis[index] * (0.35 if speed >= 0.0 else -0.35) for index in range(3)))
                if motor_end[2] > camera.near_clip:
                    painter.setPen(QPen(QColor(80, 180, 255, 235), 3.0))
                    painter.drawLine(QPointF(first_point[0], first_point[1]), QPointF(motor_end[0], motor_end[1]))
    for particle in list(getattr(world, "particles", []) or [])[:12000]:
        if not particle.alive:
            continue
        sx, sy, depth = project(particle.position)
        if depth <= camera.near_clip:
            continue
        color = QColor.fromRgbF(*particle.color) if particle.emitter_id else QColor(colors.get(particle.material, QColor(220, 225, 235, 220)))
        if particle.frozen:
            color = QColor(170, 235, 255, 235)
        elif particle.state == "molten":
            color = QColor(255, 105, 20, 240)
        elif particle.burn_damage > 0.0:
            color = QColor(255, max(30, int(170 * (1.0 - particle.burn_damage))), 20, 235)
        radius = max(1.0, min(16.0, float(particle.radius) * max(0.1, particle.size) * 900.0 / max(0.2, depth)))
        painter.setPen(QPen(color.lighter(130), 1))
        painter.setBrush(QBrush(color))
        painter.drawEllipse(QRectF(sx - radius, sy - radius, radius * 2.0, radius * 2.0))
    for volume_name, volume in (getattr(world, "volumes", {}) or {}).items():
        plasma = "plasma" in str(volume_name).lower()
        for key, cell in list(volume.cells.items())[:8000]:
            point = tuple(float(value) * volume.voxel_size for value in key)
            sx, sy, depth = project(point)
            if depth <= camera.near_clip:
                continue
            alpha = max(20, min(220, int((cell.density + cell.flame + cell.emission * 0.15) * 130)))
            color = QColor(60, 210, 255, alpha) if plasma else QColor(255, 95 + int(80 * cell.flame), 20, alpha)
            radius = max(3.0, min(12.0, volume.voxel_size * 1100.0 / max(0.2, depth)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QRectF(sx - radius, sy - radius, radius * 2.0, radius * 2.0))
    for surface in list(getattr(world, "deformable_surfaces", []) or []):
        for mark in surface.marks[-2000:]:
            sx, sy, depth = project(mark.position)
            if depth <= camera.near_clip:
                continue
            radius = max(3.0, min(80.0, mark.radius * 850.0 / max(0.2, depth)))
            color = QColor(15, 20, 28, 190) if mark.penetrated else QColor(70, 105, 135, 135)
            painter.setPen(QPen(color.lighter(150), 1))
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QRectF(sx - radius, sy - radius * 0.45, radius * 2.0, radius * 0.9))
    painter.restore()
