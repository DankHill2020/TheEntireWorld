"""Capture and restore scene and rig changes for undo and redo."""

from __future__ import annotations

import copy
from typing import Any
from PySide6.QtGui import QColor, QImage
from tech_connector.game_engine.scene.federated_scene_service import EditableRigGraph
from tech_connector.ui.dcc_viewer.mesh_painter.workers import MeshDefaultPose, SceneProxyInstance
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import MayaViewportCamera


class ViewportHistory:
    """Capture and restore scene and rig changes for undo and redo."""

    def _capture_viewer_state(self, label: str = "Viewer action") -> dict[str, Any]:
        mesh = getattr(self, "mesh", None)
        selected_proxy = getattr(self, "_selected_scene_proxy", None)
        selected_key = ""
        selected_entity_id = ""
        if isinstance(selected_proxy, (dict, SceneProxyInstance)):
            selected_key = str(selected_proxy.get("source_key") or "")
            selected_entity_id = str(selected_proxy.get("entity_id") or selected_proxy.get("native_id") or "")
        selected_provider = getattr(self, "selected_level_actor_proxies", None)
        selected_entity_ids = [
            str(proxy.get("entity_id") or proxy.get("native_id") or "")
            for proxy in (selected_provider() if callable(selected_provider) else ())
            if str(proxy.get("entity_id") or proxy.get("native_id") or "")
        ]
        return {
            "label": label,
            "mesh_name": str(getattr(mesh, "name", "")),
            "vertices": copy.deepcopy(getattr(mesh, "vertices", [])),
            "faces": list(getattr(mesh, "faces", [])),
            "quad_faces": list(getattr(mesh, "quad_faces", [])),
            "default_pose": copy.deepcopy(getattr(mesh, "default_pose", None)),
            "face_colors": [QColor(color) for color in (getattr(mesh, "face_colors", []) or [])],
            "quad_face_colors": [QColor(color) for color in (getattr(mesh, "quad_face_colors", []) or [])],
            "albedo_texture": getattr(mesh, "albedo_texture", QImage()).copy(),
            "scene_proxy_objects": copy.deepcopy(getattr(mesh, "scene_proxy_objects", []) or []),
            "face_proxy_indices": list(getattr(mesh, "face_proxy_indices", []) or []),
            "quad_proxy_indices": list(getattr(mesh, "quad_proxy_indices", []) or []),
            "provider_id": getattr(mesh, "provider_id", "tech_connector"),
            "unit_linear": getattr(mesh, "unit_linear", "centimeters"),
            "scene_center": tuple(getattr(mesh, "scene_center", (0.0, 0.0, 0.0))),
            "scene_scale": float(getattr(mesh, "scene_scale", 1.0) or 1.0),
            "proxy_fill_color": QColor(getattr(mesh, "proxy_fill_color", QColor(125, 145, 170, 255))),
            "proxy_wire_color": QColor(getattr(mesh, "proxy_wire_color", QColor(185, 230, 255, 235))),
            "camera": copy.deepcopy(getattr(self, "viewport_camera", MayaViewportCamera())),
            "selected_key": selected_key,
            "selected_entity_id": selected_entity_id,
            "selected_entity_ids": selected_entity_ids,
            "syncsketch_markup_store": copy.deepcopy(getattr(self, "syncsketch_markup_store", None)),
            "syncsketch_markup_enabled": bool(getattr(self, "syncsketch_markup_enabled", False)),
            "editable_rig_graph": copy.deepcopy(getattr(self, "editable_rig_graph", EditableRigGraph())),
            "simulation_world": copy.deepcopy(getattr(self, "simulation_world", None)),
            "simulation_initial_world": copy.deepcopy(getattr(self, "simulation_initial_world", None)),
            "simulation_cache": copy.deepcopy(getattr(self, "simulation_cache", None)),
            "simulation_frame": int(getattr(self, "simulation_frame", 1)),
            "character_world": copy.deepcopy(getattr(self, "character_world", None)),
            "world_intelligence_runtime": copy.deepcopy(getattr(self, "world_intelligence_runtime", None)),
            "game_experience_profile": copy.deepcopy(getattr(self, "game_experience_profile", None)),
            "deformation_weight_maps": copy.deepcopy(getattr(self, "deformation_weight_maps", {})),
            "runtime_world_state": copy.deepcopy(getattr(self, "_runtime_world_state", {})),
            "engine_world_settings": copy.deepcopy(getattr(self, "_engine_world_settings", {})),
        }

    def push_viewer_undo_state(self, label: str = "Viewer action") -> None:
        stack = getattr(self, "_viewer_undo_stack", None)
        if stack is None:
            self._viewer_undo_stack = []
            stack = self._viewer_undo_stack
        stack.append(self._capture_viewer_state(label))
        limit = int(getattr(self, "_viewer_undo_limit", 40) or 40)
        if len(stack) > limit:
            del stack[: len(stack) - limit]
        self._viewer_redo_stack = []
        self._scene_lifecycle.mark_dirty()
        self.update_viewport_status()

    def push_rig_undo_state(self, label: str = "Rig action") -> None:
        stack = getattr(self, "_viewer_undo_stack", None)
        if stack is None:
            self._viewer_undo_stack = []
            stack = self._viewer_undo_stack
        stack.append({
            "label": label,
            "rig_only": True,
            "editable_rig_graph": copy.deepcopy(getattr(self, "editable_rig_graph", EditableRigGraph())),
        })
        limit = int(getattr(self, "_viewer_undo_limit", 40) or 40)
        if len(stack) > limit:
            del stack[: len(stack) - limit]
        self._viewer_redo_stack = []
        self._scene_lifecycle.mark_dirty()
        self.update_viewport_status()

    def _restore_viewer_state(self, state: dict[str, Any]) -> None:
        if bool(state.get("rig_only")):
            rig_graph = state.get("editable_rig_graph")
            if isinstance(rig_graph, EditableRigGraph):
                self.editable_rig_graph = copy.deepcopy(rig_graph)
            available_takes = {
                key for key, value in self.editable_rig_graph.animation.items()
                if isinstance(value, dict) and value.get("type") == "animation_take"
            }
            if self.active_animation_take_id not in available_takes:
                self.active_animation_take_id = next(iter(sorted(available_takes)), "")
            if "native_fbx" in (getattr(self, "_dcc_deformation_bindings", {}) or {}):
                try:
                    self._refresh_native_fbx_rig_pose()
                except Exception as exc:
                    self._resolved_shaded_status = f"Native rig restore failed: {exc}"
            self.refresh_scene_outliner()
            self.update_viewport_status()
            return
        mesh = getattr(self, "mesh", None)
        if mesh is None:
            return
        mesh.name = str(state.get("mesh_name") or getattr(mesh, "name", "Mesh"))
        mesh.vertices = copy.deepcopy(state.get("vertices") or [])
        mesh.faces = list(state.get("faces") or [])
        mesh.quad_faces = list(state.get("quad_faces") or [])
        default_pose = state.get("default_pose")
        if isinstance(default_pose, MeshDefaultPose):
            mesh.default_pose = copy.deepcopy(default_pose)
        elif not isinstance(getattr(mesh, "default_pose", None), MeshDefaultPose):
            mesh.update_default_pose()
        mesh.face_colors = [QColor(color) for color in (state.get("face_colors") or [])]
        mesh.quad_face_colors = [QColor(color) for color in (state.get("quad_face_colors") or [])]
        image = state.get("albedo_texture")
        if isinstance(image, QImage):
            mesh.albedo_texture = image.copy()
        mesh.scene_proxy_objects = copy.deepcopy(state.get("scene_proxy_objects") or [])
        mesh.face_proxy_indices = list(state.get("face_proxy_indices") or [])
        mesh.quad_proxy_indices = list(state.get("quad_proxy_indices") or [])
        mesh.provider_id = state.get("provider_id", getattr(mesh, "provider_id", "tech_connector"))
        mesh.unit_linear = state.get("unit_linear", getattr(mesh, "unit_linear", "centimeters"))
        mesh.scene_center = tuple(state.get("scene_center") or getattr(mesh, "scene_center", (0.0, 0.0, 0.0)))
        mesh.scene_scale = float(state.get("scene_scale") or getattr(mesh, "scene_scale", 1.0) or 1.0)
        mesh.proxy_fill_color = QColor(state.get("proxy_fill_color", getattr(mesh, "proxy_fill_color", QColor(125, 145, 170, 255))))
        mesh.proxy_wire_color = QColor(state.get("proxy_wire_color", getattr(mesh, "proxy_wire_color", QColor(185, 230, 255, 235))))
        camera = state.get("camera")
        if isinstance(camera, MayaViewportCamera):
            self.viewport_camera = copy.deepcopy(camera)
        markup_store = state.get("syncsketch_markup_store")
        if markup_store is not None:
            self.syncsketch_markup_store = copy.deepcopy(markup_store)
        self.syncsketch_markup_enabled = bool(state.get("syncsketch_markup_enabled", getattr(self, "syncsketch_markup_enabled", False)))
        rig_graph = state.get("editable_rig_graph")
        if isinstance(rig_graph, EditableRigGraph):
            self.editable_rig_graph = copy.deepcopy(rig_graph)
        self.simulation_world = copy.deepcopy(state.get("simulation_world"))
        self.simulation_initial_world = copy.deepcopy(state.get("simulation_initial_world"))
        self.simulation_cache = copy.deepcopy(state.get("simulation_cache"))
        self.simulation_frame = int(state.get("simulation_frame", 1))
        character_world = state.get("character_world")
        if character_world is not None:
            self.character_world = copy.deepcopy(character_world)
        world_intelligence_runtime = state.get("world_intelligence_runtime")
        if world_intelligence_runtime is not None:
            self.world_intelligence_runtime = copy.deepcopy(world_intelligence_runtime)
        self.game_experience_profile = copy.deepcopy(state.get("game_experience_profile"))
        self._sync_viewer_visual_actions()
        self.deformation_weight_maps = copy.deepcopy(state.get("deformation_weight_maps") or {})
        self._runtime_world_state = copy.deepcopy(state.get("runtime_world_state") or {"entities": [], "physics_joints": []})
        self._engine_world_settings = copy.deepcopy(state.get("engine_world_settings") or {})
        self.sync_gpu_viewport(full=True)
        if "native_fbx" in (getattr(self, "_dcc_deformation_bindings", {}) or {}):
            try:
                self._refresh_native_fbx_rig_pose()
            except Exception as exc:
                self._resolved_shaded_status = f"Native rig restore failed: {exc}"
        if hasattr(self, "syncsketch_markup_btn"):
            self.syncsketch_markup_btn.blockSignals(True)
            self.syncsketch_markup_btn.setChecked(self.syncsketch_markup_enabled)
            self.syncsketch_markup_btn.blockSignals(False)
        selected_key = str(state.get("selected_key") or "")
        self._selected_scene_proxy = None
        if selected_key:
            for proxy in getattr(mesh, "scene_proxy_objects", []) or []:
                if isinstance(proxy, (dict, SceneProxyInstance)) and str(proxy.get("source_key") or "") == selected_key:
                    self._selected_scene_proxy = proxy
                    break
        self.refresh_scene_outliner()
        selection_setter = getattr(self, "set_selected_level_actor_ids", None)
        if callable(selection_setter) and state.get("selected_entity_ids"):
            selection_setter(
                list(state.get("selected_entity_ids") or ()),
                primary_id=str(state.get("selected_entity_id") or ""),
            )
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def undo_viewer_action(self) -> None:
        if not getattr(self, "_viewer_undo_stack", []):
            self._resolved_shaded_status = "Nothing to undo."
            self.update_viewport_status()
            return
        state = self._viewer_undo_stack.pop()
        if bool(state.get("rig_only")):
            self._viewer_redo_stack.append({
                "label": "Redo state",
                "rig_only": True,
                "editable_rig_graph": copy.deepcopy(getattr(self, "editable_rig_graph", EditableRigGraph())),
            })
        else:
            self._viewer_redo_stack.append(self._capture_viewer_state("Redo state"))
        self._restore_viewer_state(state)
        self._scene_lifecycle.mark_dirty()
        self._resolved_shaded_status = f"Undid: {state.get('label') or 'viewer action'}"
        self.update_viewport_status()

    def redo_viewer_action(self) -> None:
        if not getattr(self, "_viewer_redo_stack", []):
            self._resolved_shaded_status = "Nothing to redo."
            self.update_viewport_status()
            return
        state = self._viewer_redo_stack.pop()
        if bool(state.get("rig_only")):
            self._viewer_undo_stack.append({
                "label": "Undo state",
                "rig_only": True,
                "editable_rig_graph": copy.deepcopy(getattr(self, "editable_rig_graph", EditableRigGraph())),
            })
        else:
            self._viewer_undo_stack.append(self._capture_viewer_state("Undo state"))
        self._restore_viewer_state(state)
        self._scene_lifecycle.mark_dirty()
        self._resolved_shaded_status = f"Redid: {state.get('label') or 'viewer action'}"
        self.update_viewport_status()
