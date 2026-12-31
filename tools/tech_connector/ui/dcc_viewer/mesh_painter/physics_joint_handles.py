"""Show, pick and move physics joint anchors."""

from __future__ import annotations

import math
from typing import Any
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    _vec_add,
    _vec_normalize,
    _vec_scale,
    _vec_sub,
)


class PhysicsJointHandles:
    """Show, pick and move physics joint anchors."""

    def show_physics_joint_editor(self) -> None:
        from tech_connector.game_engine.authoring.tc_physics_joint_editor_service import PhysicsJointEditorModel
        from tech_connector.ui.physics_joint_editor_widget import PhysicsJointEditorWidget

        dialog = getattr(self, "_physics_joint_editor_dialog", None)
        if dialog is not None:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return
        model = PhysicsJointEditorModel(self._runtime_world_state)
        editor = PhysicsJointEditorWidget(model)
        editor.changed.connect(self._refresh_physics_joint_visual_guides)
        editor.anchorPickRequested.connect(self._set_physics_joint_anchor_to_view_target)
        dialog = QDialog(self)
        dialog.setWindowTitle("Physics Joint Editor")
        dialog.setModal(False)
        dialog.setAttribute(Qt.WA_DeleteOnClose, True)
        dialog.resize(820, 720)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(editor)
        dialog.finished.connect(lambda _result: setattr(self, "_physics_joint_editor_dialog", None))
        self._physics_joint_editor_model = model
        self._physics_joint_editor_dialog = dialog
        self._refresh_physics_joint_visual_guides()
        dialog.show()

    def _runtime_entity_positions(self) -> dict[str, tuple[float, float, float]]:
        positions: dict[str, tuple[float, float, float]] = {}
        for entity in self._runtime_world_state.get("entities") or ():
            if not isinstance(entity, dict):
                continue
            position = list(dict(entity.get("transform") or {}).get("position") or (0.0, 0.0, 0.0))
            if len(position) == 3:
                positions[str(entity.get("name") or entity.get("id") or "")] = tuple(float(value) for value in position)
        return positions

    def _refresh_physics_joint_visual_guides(self) -> None:
        model = getattr(self, "_physics_joint_editor_model", None)
        world = getattr(self, "simulation_world", None)
        if model is not None and world is not None:
            world.debug_physics_joints = model.visual_guides(self._runtime_entity_positions())
        viewport = getattr(self, "viewport", None)
        if viewport is not None:
            viewport.update()

    def _physics_joint_screen_handles(self, view_w: float, view_h: float) -> list[dict[str, Any]]:
        model = getattr(self, "_physics_joint_editor_model", None)
        camera = getattr(self, "viewport_camera", None)
        if model is None or camera is None:
            return []
        selected = set(model.selected_ids)
        handles: list[dict[str, Any]] = []
        for guide in model.visual_guides(self._runtime_entity_positions()):
            joint_id = str(guide.get("id") or "")
            if selected and joint_id not in selected:
                continue
            first = tuple(float(value) for value in guide["first_anchor"])
            second = tuple(float(value) for value in guide["second_anchor"])
            axis = _vec_normalize(tuple(float(value) for value in guide["axis"]), (1.0, 0.0, 0.0))
            for kind, world_point in (
                ("first_anchor", first),
                ("second_anchor", second),
                ("axis", _vec_add(first, _vec_scale(axis, 0.75))),
            ):
                display = self.shared_local_to_display_local(world_point)
                sx, sy, depth = camera.project_world_to_screen(display, view_w, view_h)
                if depth > camera.near_clip:
                    handles.append({
                        "joint_id": joint_id, "kind": kind, "screen": QPointF(sx, sy),
                        "world": world_point, "depth": depth, "axis": axis,
                    })
        return handles

    def hit_test_physics_joint_handle(
        self, pos: QPointF, view_w: float, view_h: float, radius_px: float = 11.0
    ) -> dict[str, Any] | None:
        best: dict[str, Any] | None = None
        best_distance = float(radius_px)
        for handle in self._physics_joint_screen_handles(view_w, view_h):
            point = handle["screen"]
            distance = math.hypot(float(pos.x()) - point.x(), float(pos.y()) - point.y())
            if distance <= best_distance:
                best, best_distance = handle, distance
        self._hover_physics_joint_handle = best
        return best

    def begin_physics_joint_handle_drag(self, handle: dict[str, Any], pos: QPointF) -> None:
        model = getattr(self, "_physics_joint_editor_model", None)
        if model is None:
            return
        model.selected_ids = [str(handle["joint_id"])]
        model.begin_interaction()
        self._active_physics_joint_handle = dict(handle)
        self._active_physics_joint_handle["start_screen"] = QPointF(pos)
        self._active_physics_joint_handle["start_world"] = tuple(handle["world"])
        self._active_physics_joint_handle["start_axis"] = tuple(handle["axis"])
        self._refresh_physics_joint_visual_guides()

    def update_physics_joint_handle_drag(self, pos: QPointF, view_w: float, view_h: float) -> None:
        handle = getattr(self, "_active_physics_joint_handle", None)
        model = getattr(self, "_physics_joint_editor_model", None)
        camera = getattr(self, "viewport_camera", None)
        if not handle or model is None or camera is None:
            return
        delta_x = float(pos.x() - handle["start_screen"].x())
        delta_y = float(pos.y() - handle["start_screen"].y())
        depth = max(camera.near_clip, float(handle["depth"]))
        world_per_pixel = 2.0 * depth * math.tan(math.radians(camera.fov_degrees * 0.5)) / max(1.0, view_h)
        _forward, right, up = camera.view_axes()
        display_delta = _vec_add(
            _vec_scale(right, delta_x * world_per_pixel),
            _vec_scale(up, -delta_y * world_per_pixel),
        )
        shared_origin = self.display_local_to_shared_local((0.0, 0.0, 0.0))
        shared_delta_end = self.display_local_to_shared_local(display_delta)
        shared_delta = _vec_sub(shared_delta_end, shared_origin)
        if handle["kind"] == "axis":
            axis = _vec_normalize(_vec_add(handle["start_axis"], _vec_scale(shared_delta, 1.0 / 0.75)), handle["start_axis"])
            model.preview_selected({"axis": list(axis)})
        else:
            world_point = _vec_add(handle["start_world"], shared_delta)
            joint = next(item for item in model.joints if str(item.get("id") or "") == str(handle["joint_id"]))
            body = "first" if handle["kind"] == "first_anchor" else "second"
            entity_name = str(joint.get(body) or "")
            entity_origin = self._runtime_entity_positions().get(entity_name, (0.0, 0.0, 0.0))
            model.preview_selected({handle["kind"]: list(_vec_sub(world_point, entity_origin))})
        self._refresh_physics_joint_visual_guides()

    def end_physics_joint_handle_drag(self, commit: bool = True) -> None:
        model = getattr(self, "_physics_joint_editor_model", None)
        self._active_physics_joint_handle = None
        if model is None:
            return
        model.end_interaction(commit=commit)
        from tech_connector.ui.physics_joint_editor_widget import PhysicsJointEditorWidget
        editor = self._physics_joint_editor_dialog.findChild(PhysicsJointEditorWidget) if self._physics_joint_editor_dialog else None
        if editor is not None:
            editor.refresh()
        self._refresh_physics_joint_visual_guides()

    def _set_physics_joint_anchor_to_view_target(self, joint_id: str, body: str) -> None:
        from tech_connector.ui.physics_joint_editor_widget import PhysicsJointEditorWidget

        model = getattr(self, "_physics_joint_editor_model", None)
        camera = getattr(self, "viewport_camera", None)
        if model is None or camera is None:
            return
        joint = next((item for item in model.joints if str(item.get("id") or "") == joint_id), None)
        if joint is None:
            return
        entity_name = str(joint.get("first" if body == "first" else "second") or "")
        origin = self._runtime_entity_positions().get(entity_name, (0.0, 0.0, 0.0))
        target = tuple(float(value) for value in (camera.target or (0.0, 0.0, 0.0)))
        model.set_anchor(joint_id, body, [target[index] - origin[index] for index in range(3)])
        editor = self._physics_joint_editor_dialog.findChild(PhysicsJointEditorWidget) if self._physics_joint_editor_dialog else None
        if editor is not None:
            editor.refresh()
        self._refresh_physics_joint_visual_guides()
