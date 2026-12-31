"""Place assets, edit actors and keep selection in sync with the GPU viewport."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any
import uuid

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor

from tech_connector.ui.dcc_viewer.component_picker import nearest_vertex_index
from tech_connector.ui.dcc_viewer.mesh_painter.scene_display import dcc_provider_base_key, provider_view_to_world
from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import (
    MayaViewportCamera,
    _add_vectors as _vec_add,
    _normalize_vector as _vec_normalize,
    _scale_vector as _vec_scale,
)
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance, SceneProxyMaterialBinding


class LevelActorEditingMixin:
    def _push_level_actor_undo(self, label: str) -> None:
        handler = getattr(self, "push_viewer_undo_state", None)
        if callable(handler): handler(label)

    def configure_transform_snapping(
        self, *, translation: float | None = None, rotation: float | None = None,
        scale: float | None = None, enabled: bool | None = None,
        target: str | None = None, snap_base: str | None = None,
    ) -> dict[str, Any]:
        """Configure editor transform snapping; zero disables an individual channel."""
        settings = dict(getattr(self, "_transform_snap_settings", {}) or {})
        settings.setdefault("translation", 0.0); settings.setdefault("rotation", 0.0); settings.setdefault("scale", 0.0)
        settings.setdefault("enabled", False); settings.setdefault("target", "increment"); settings.setdefault("snap_base", "pivot")
        for key, value in (("translation", translation), ("rotation", rotation), ("scale", scale)):
            if value is not None: settings[key] = max(0.0, float(value))
        if enabled is not None: settings["enabled"] = bool(enabled)
        if target is not None:
            resolved = str(target or "off").strip().casefold().replace("vertex", "point")
            if resolved not in {"off", "increment", "grid", "point"}: resolved = "increment"
            settings["target"] = resolved
            if enabled is None:
                settings["enabled"] = resolved != "off"
        if snap_base is not None:
            resolved_base = str(snap_base or "pivot").strip().casefold()
            settings["snap_base"] = resolved_base if resolved_base in {"pivot", "active", "median", "closest"} else "pivot"
        self._transform_snap_settings = settings
        return dict(settings)

    def configure_transform_pivot(self, mode: str, custom_position: tuple[float, float, float] | None = None) -> str:
        label = str(mode or "object").strip().casefold()
        if "selection" in label or "median" in label: resolved = "selection"
        elif "world" in label: resolved = "world"
        elif "custom" in label or "cursor" in label: resolved = "custom"
        else: resolved = "object"
        self.transform_pivot_mode = resolved
        if custom_position is not None:
            self.transform_pivot_custom_shared = tuple(float(value) for value in custom_position[:3])
            self.transform_pivot_mode = "custom"
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return self.transform_pivot_mode

    def transform_pivot_display(self, proxy: SceneProxyInstance | dict[str, Any] | None = None) -> tuple[float, float, float] | None:
        proxy = proxy or getattr(self, "_selected_scene_proxy", None)
        mode = str(getattr(self, "transform_pivot_mode", "object") or "object")
        if mode == "world": return self.shared_local_to_display_local((0.0, 0.0, 0.0))
        if mode == "custom" and getattr(self, "transform_pivot_custom_shared", None) is not None:
            return self.shared_local_to_display_local(tuple(self.transform_pivot_custom_shared))
        if mode == "selection":
            selected = list(getattr(self, "selected_level_actor_proxies", lambda: [])())
            centers = [value for value in (self._proxy_center_display(item) for item in selected) if value is not None]
            if centers: return tuple(sum(point[index] for point in centers) / len(centers) for index in range(3))
        if isinstance(proxy, (dict, SceneProxyInstance)):
            pivot = proxy.get("transform_pivot")
            if isinstance(pivot, (list, tuple)) and len(pivot) >= 3:
                return self.shared_local_to_display_local(
                    (float(pivot[0]), float(pivot[1]), float(pivot[2]))
                )
        return self._proxy_center_display(proxy) if isinstance(proxy, (dict, SceneProxyInstance)) else None

    def toggle_transform_pivot_edit(self, enabled: bool | None = None) -> bool:
        self.pivot_edit_mode = not bool(getattr(self, "pivot_edit_mode", False)) if enabled is None else bool(enabled)
        if self.pivot_edit_mode and getattr(self, "transform_pivot_custom_shared", None) is None:
            display = self.transform_pivot_display()
            if display is not None: self.transform_pivot_custom_shared = self.display_local_to_shared_local(display)
            self.transform_pivot_mode = "custom"
        self._resolved_shaded_status = "Edit Pivot: drag the center or axes; X snaps to grid, V snaps to another pivot." if self.pivot_edit_mode else "Pivot editing finished"
        self.update_viewport_status()
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return self.pivot_edit_mode

    def center_selected_transform_pivot(self) -> bool:
        display = self.transform_pivot_display(getattr(self, "_selected_scene_proxy", None))
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)): return False
        display = self._proxy_center_display(proxy)
        if display is None: return False
        self.transform_pivot_custom_shared = self.display_local_to_shared_local(display)
        self.transform_pivot_mode = "custom"
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return True

    def snap_transform_pivot(self, target: str = "grid") -> bool:
        pivot = self.transform_pivot_display()
        if pivot is None: return False
        shared = self.display_local_to_shared_local(pivot)
        kind = str(target or "grid").casefold()
        if kind in {"world", "origin"}: snapped = (0.0, 0.0, 0.0)
        elif kind in {"point", "vertex", "pivot"}:
            selected = getattr(self, "_selected_scene_proxy", None)
            candidates = []
            for item in list(getattr(self.mesh, "scene_proxy_objects", []) or []):
                if item is selected: continue
                center = self._proxy_center_display(item) if isinstance(item, (dict, SceneProxyInstance)) else None
                if center is not None: candidates.append(self.display_local_to_shared_local(center))
            if not candidates: return False
            snapped = min(candidates, key=lambda point: sum((float(point[i]) - float(shared[i])) ** 2 for i in range(3)))
        else:
            step = float((getattr(self, "_transform_snap_settings", {}) or {}).get("translation", 0.0) or 1.0)
            snapped = tuple(round(float(value) / step) * step for value in shared)
        self.transform_pivot_custom_shared = tuple(float(value) for value in snapped)
        self.transform_pivot_mode = "custom"
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return True

    def configure_asset_placement(
        self, *, grid_snap: bool | None = None, grid_size: float | None = None,
        surface_align: bool | None = None,
    ) -> dict[str, Any]:
        settings = dict(getattr(self, "_asset_placement_settings", {}) or {})
        settings.setdefault("grid_snap", False)
        settings.setdefault("grid_size", 0.5)
        settings.setdefault("surface_align", True)
        if grid_snap is not None:
            settings["grid_snap"] = bool(grid_snap)
        if grid_size is not None:
            settings["grid_size"] = max(0.001, float(grid_size))
        if surface_align is not None:
            settings["surface_align"] = bool(surface_align)
        self._asset_placement_settings = settings
        return dict(settings)

    def select_asset_for_authoring(self, path: str, type_id: str, asset_id: str = "") -> bool:
        self._selected_authoring_asset = {
            "path": str(path or ""), "type_id": str(type_id or ""), "asset_id": str(asset_id or ""),
        }
        self._resolved_shaded_status = (
            f"Authoring asset: {Path(path).name}. Drag it from Assets into the viewport to place an instance."
        )
        self.update_viewport_status()
        return True

    def preview_asset_placement(
        self, payload: dict[str, Any], screen_position: QPointF,
        view_width: float, view_height: float,
    ) -> dict[str, Any]:
        """Update the non-destructive placement ghost shown while an asset is dragged."""
        world_position = self._asset_drop_world_position(screen_position, view_width, view_height)
        settings = self.configure_asset_placement()
        preview = {
            "name": Path(str(payload.get("path") or payload.get("name") or "Asset")).stem,
            "type_id": str(payload.get("type_id") or ""),
            "screen": [float(screen_position.x()), float(screen_position.y())],
            "world": [float(value) for value in world_position],
            "grid_snap": bool(settings["grid_snap"]),
            "grid_size": float(settings["grid_size"]),
        }
        self._asset_placement_preview = preview
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        return preview

    def clear_asset_placement_preview(self) -> None:
        self._asset_placement_preview = None
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    def place_asset_from_browser(
        self,
        payload: dict[str, Any],
        screen_position: QPointF | None = None,
        view_width: float = 0.0,
        view_height: float = 0.0,
    ) -> dict[str, Any] | None:
        path = str(payload.get("path") or "")
        type_id = str(payload.get("type_id") or "")
        asset_id = str(payload.get("asset_id") or "")
        if not path or not type_id:
            return None
        self._asset_placement_preview = None
        selected = getattr(self, "_selected_scene_proxy", None)
        if type_id in {"tc.texture", "tc.video", "tc.image_project"} and selected is not None:
            if not selected.get("materials"):
                selected.materials = [SceneProxyMaterialBinding(name="Dropped Texture")]
            selected.bind_texture_file("base_color", path)
            texture_asset_ids = dict(selected.get("texture_asset_ids") or {})
            texture_asset_ids["base_color"] = asset_id
            selected["texture_asset_ids"] = texture_asset_ids
            self._scene_lifecycle.mark_dirty()
            self.sync_gpu_viewport(full=False)
            self.update_instance_details_panel()
            self._resolved_shaded_status = f"Applied {Path(path).name} to the selected asset."
            self.update_viewport_status()
            return {"action": "assign_texture", "asset_id": asset_id, "path": path}
        if type_id in {"tc.material", "tc.material_instance", "tc.shader_graph"} and selected is not None:
            selected["material_asset_id"] = asset_id
            selected["material_asset_path"] = path
            selected.sync_state = "dirty"
            self._scene_lifecycle.mark_dirty()
            self.update_instance_details_panel()
            self._resolved_shaded_status = f"Assigned {Path(path).name} to the selected asset."
            self.update_viewport_status()
            return {"action": "assign_material", "asset_id": asset_id, "path": path}

        position = self._asset_drop_world_position(screen_position, view_width, view_height)
        entities = self._runtime_world_state.setdefault("entities", [])
        base_name = Path(path).name.split(".", 1)[0] or "Asset"
        instance_name = base_name
        existing_names = {str(item.get("name") or "") for item in entities if isinstance(item, dict)}
        suffix = 2
        while instance_name in existing_names:
            instance_name = f"{base_name}_{suffix}"
            suffix += 1
        entity = {
            "entity_id": uuid.uuid4().hex,
            "name": instance_name,
            "transform": {"position": [float(value) for value in position]},
            "asset_instance": {"asset_id": asset_id, "type_id": type_id, "source": path},
            "participation": {"editor": True, "play": True, "build": True, "reason": "tc_asset"},
            "components": [{"component_id": uuid.uuid4().hex, "type": "transform", "enabled": True}],
        }
        if type_id in {"tc.static_mesh", "tc.skeletal_mesh", "tc.prefab"}:
            entity["render"] = {"mesh": path, "material": "builtin:default_pbr"}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": type_id.removeprefix("tc."), "enabled": True, "asset_id": asset_id})
            if type_id == "tc.prefab":
                entity["prefab_instance"] = {
                    "source_asset_id": asset_id, "overrides": {}, "override_state": "inherited",
                }
                try:
                    prefab_payload = json.loads(Path(path).read_text(encoding="utf-8"))
                    prefab_properties = dict(prefab_payload.get("properties") or {})
                    entity["prefab_instance"]["entities"] = copy.deepcopy(
                        list(prefab_properties.get("entities") or ())
                    )
                    entity["prefab_instance"]["exposed_properties"] = copy.deepcopy(
                        dict(prefab_properties.get("exposed_properties") or {})
                    )
                except (OSError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
                    entity["prefab_instance"]["load_state"] = "fallback"
        elif type_id in {"tc.effect_system", "tc.simulation_profile"}:
            entity["effect"] = {"asset": path, "active": True}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "effect", "enabled": True, "asset_id": asset_id})
        elif type_id == "tc.audio_clip":
            entity["audio_source"] = {"asset": path, "autoplay": False, "spatial": True}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "audio_source", "enabled": True, "asset_id": asset_id})
        elif type_id in {"tc.behavior", "tc.gameplay_graph", "tc.game_ruleset", "tc.input_map"}:
            entity["behavior"] = {"asset": path, "enabled": True}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "behavior", "enabled": True, "asset_id": asset_id})
        else:
            entity["data_asset"] = {"asset": path}
        self._push_level_actor_undo(f"Place {instance_name}")
        entities.append(entity)
        proxy = self._append_asset_placeholder_proxy(entity, position)
        self._selected_scene_proxy = proxy
        self._scene_lifecycle.mark_dirty()
        self.refresh_scene_outliner()
        self.update_instance_details_panel()
        self.sync_gpu_viewport(full=True)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        self._resolved_shaded_status = f"Placed {instance_name} from Assets. Save to include it in Play."
        self.update_viewport_status()
        return entity

    def create_level_actor(self, actor_type: str, name: str = "") -> dict[str, Any]:
        """Create a native level actor with engine-ready default components."""
        kind = str(actor_type or "empty").strip().casefold().replace(" ", "_")
        labels = {"empty": "EmptyActor", "point_light": "PointLight", "directional_light": "DirectionalLight", "camera": "CameraActor", "player_start": "PlayerStart", "trigger": "TriggerVolume"}
        entity_id = uuid.uuid4().hex
        entities = self._runtime_world_state.setdefault("entities", [])
        base_name = str(name or labels.get(kind) or kind.title().replace("_", ""))
        existing = {str(item.get("name") or "") for item in entities if isinstance(item, dict)}
        unique_name = base_name; suffix = 2
        while unique_name in existing: unique_name = f"{base_name}_{suffix}"; suffix += 1
        position = tuple(float(value) for value in self.viewport_camera.target)
        entity: dict[str, Any] = {
            "entity_id": entity_id, "name": unique_name,
            "transform": {"position": list(position), "rotation": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]},
            "asset_instance": {"asset_id": "", "type_id": f"tc.{kind}", "source": f"builtin:{kind}"},
            "participation": {"editor": True, "play": True, "build": True, "reason": "engine_actor"},
            "components": [{"component_id": uuid.uuid4().hex, "type": "transform", "enabled": True}],
        }
        if kind in {"point_light", "directional_light"}:
            entity["light"] = {"type": kind.removesuffix("_light"), "color": [1.0, 1.0, 1.0], "intensity": 1000.0 if kind == "point_light" else 10.0, "cast_shadows": True}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "light", "enabled": True})
        elif kind == "camera":
            entity["camera"] = {"fov_degrees": 60.0, "near_clip": 10.0, "far_clip": 100000.0}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "camera", "enabled": True})
        elif kind == "player_start":
            entity["spawn_point"] = {"player_index": 0, "enabled": True}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "player_start", "enabled": True})
        elif kind == "trigger":
            entity["collision"] = {"shape": "box", "is_trigger": True, "size": [100.0, 100.0, 100.0]}
            entity["components"].append({"component_id": uuid.uuid4().hex, "type": "trigger", "enabled": True})
        self._push_level_actor_undo(f"Create {unique_name}")
        entities.append(entity); proxy = self._append_asset_placeholder_proxy(entity, position, queue_native=False)
        self._selected_scene_proxy = proxy; self._finish_level_actor_edit(f"Created {unique_name}")
        return entity

    def _runtime_entity_for_proxy(self, proxy: SceneProxyInstance | dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(proxy, (dict, SceneProxyInstance)): return None
        entity_id = str(proxy.get("entity_id") or proxy.get("native_id") or "")
        for entity in self._runtime_world_state.get("entities") or ():
            if isinstance(entity, dict) and str(entity.get("entity_id") or "") == entity_id:
                for component in entity.setdefault("components", []):
                    if isinstance(component, dict) and not component.get("component_id"): component["component_id"] = uuid.uuid4().hex
                return entity
        return None

    def selected_level_actor_proxies(self) -> list[SceneProxyInstance | dict[str, Any]]:
        tree = getattr(self, "scene_outliner", None); result: list[SceneProxyInstance | dict[str, Any]] = []
        for item in tree.selectedItems() if tree is not None else ():
            data = self._scene_outliner_item_data(item); proxy = data.get("proxy")
            if isinstance(proxy, (dict, SceneProxyInstance)) and str(proxy.get("provider_id") or "") == "tech_connector" and proxy not in result: result.append(proxy)
        selected = getattr(self, "_selected_scene_proxy", None)
        if not result and isinstance(selected, (dict, SceneProxyInstance)) and str(selected.get("provider_id") or "") == "tech_connector": result.append(selected)
        return result

    def is_scene_proxy_selected(self, proxy: SceneProxyInstance | dict[str, Any] | None) -> bool:
        """Return selection state for both the primary actor and outliner multi-selection."""
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return False
        if str(proxy.get("provider_id") or "") != "tech_connector":
            return proxy is getattr(self, "_selected_scene_proxy", None)
        return any(candidate is proxy for candidate in self.selected_level_actor_proxies())

    @staticmethod
    def _gpu_editor_actor_id(proxy: SceneProxyInstance | dict[str, Any] | None) -> str:
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return ""
        return str(proxy.get("entity_id") or proxy.get("native_id") or "")

    def sync_gpu_editor_state(self) -> None:
        gpu = getattr(self, "gpu_viewport", None)
        if gpu is None:
            return
        primary = getattr(self, "_selected_scene_proxy", None)
        actor_id = self._gpu_editor_actor_id(primary)
        selected_ids = [self._gpu_editor_actor_id(proxy) for proxy in self.selected_level_actor_proxies()]
        selected_ids = [value for value in selected_ids if value]
        gpu.set_editor_selection(actor_id, selected_ids)
        gpu.set_editor_mode({
            "Selection": "select", "Translate": "translate", "Rotate": "rotate", "Scale": "scale",
        }.get(str(getattr(self, "viewport_mode", "Selection") or "Selection"), "select"))
        gpu.set_editor_axis(str(getattr(self, "active_transform_axis", "") or "").lower())
        gpu.set_editor_orientation(str(getattr(self, "transform_orientation_mode", "world") or "world").lower())
        settings = dict(getattr(self, "_transform_snap_settings", {}) or {})
        target = str(settings.get("target") or "increment").lower()
        gpu.set_editor_snap_target({"point": "vertex", "off": "increment"}.get(target, target))
        gpu.set_editor_snap_increment(float(settings.get("translation", 0.0) or 0.0))

    def _proxy_for_gpu_editor_actor(self, actor_id: str):
        key = str(actor_id or "")
        return next((
            proxy for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
            if self._gpu_editor_actor_id(proxy) == key
        ), None)

    def select_gpu_editor_actor(self, actor_id: str, additive: bool = False) -> None:
        proxy = self._proxy_for_gpu_editor_actor(actor_id)
        if proxy is None:
            return
        self.select_level_actor_proxy(proxy, additive=bool(additive), toggle=bool(additive))
        self.refresh_scene_outliner()
        self.update_instance_details_panel()
        self.sync_gpu_editor_state()

    def select_gpu_editor_actors(self, actor_ids, additive: bool = False) -> None:
        proxies = [self._proxy_for_gpu_editor_actor(value) for value in list(actor_ids or ())]
        proxies = [proxy for proxy in proxies if proxy is not None]
        level_ids = [
            self._gpu_editor_actor_id(proxy) for proxy in proxies
            if str(proxy.get("provider_id") or "") == "tech_connector"
        ]
        if level_ids:
            self.set_selected_level_actor_ids(level_ids, primary_id=level_ids[-1])
        elif proxies:
            self._selected_scene_proxy = proxies[-1]
            self.update_instance_details_panel()
        self.refresh_scene_outliner()
        self.sync_gpu_editor_state()

    def apply_gpu_editor_transform(self, mode: str, payload) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return
        values = tuple(float(value) for value in list(payload or ())[:3])
        if len(values) != 3:
            return
        self.push_viewer_undo_state(f"{str(mode).title()} with viewport manipulator")
        transform = dict(proxy.get("local_transform") or proxy.get("source_transform") or {})
        if str(mode) == "translate":
            scene_scale = max(1.0e-9, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
            display_delta = tuple(value / scene_scale for value in values)
            shared_delta = self.display_local_to_shared_local(display_delta)
            proxy["_pending_shared_delta"] = shared_delta
            self._offset_proxy_preview(proxy, shared_delta)
            self.commit_selected_proxy_translation()
        elif str(mode) == "rotate":
            current = list(transform.get("rotation") or (0.0, 0.0, 0.0)); current += [0.0] * (3 - len(current))
            updated = tuple(float(current[index]) + values[index] for index in range(3))
            transform["rotation"] = list(updated); proxy["local_transform"] = transform
            proxy["_pending_rotation_absolute"] = updated
            old_mode = self.viewport_mode; self.viewport_mode = "Rotate"
            try: self.commit_selected_proxy_transform()
            finally: self.viewport_mode = old_mode
        elif str(mode) == "scale":
            current = list(transform.get("scale") or (1.0, 1.0, 1.0)); current += [1.0] * (3 - len(current))
            updated = tuple(max(0.001, float(current[index]) * values[index]) for index in range(3))
            transform["scale"] = list(updated); proxy["local_transform"] = transform
            proxy["_pending_scale_absolute"] = updated
            old_mode = self.viewport_mode; self.viewport_mode = "Scale"
            try: self.commit_selected_proxy_transform()
            finally: self.viewport_mode = old_mode
        self.update_instance_details_panel()
        # A transform is not a topology change.  The legacy merged render
        # buffer still needs the selected proxy range refreshed, but all other
        # actor geometry remains resident and the scene revision is untouched.
        gpu = getattr(self, "gpu_viewport", None)
        updated = bool(
            getattr(self, "gpu_viewport_enabled", False)
            and gpu is not None
            and getattr(gpu, "update_proxy_positions", lambda *_args: False)(self.mesh, proxy)
        )
        if not updated:
            self.sync_gpu_viewport()
        else:
            self.sync_gpu_editor_state()

    def handle_gpu_editor_action(self, action: str) -> None:
        value = str(action or "").strip().lower()
        if value in {"select", "translate", "rotate", "scale"}:
            self.set_viewport_interaction_mode({"select": "Selection"}.get(value, value.title()))
        elif value.startswith("axis:"):
            self.active_transform_axis = value.partition(":")[2].upper()
            self.sync_gpu_editor_state()
        elif value == "frame_selected": self.focus_selected_scene_element()
        elif value == "key_selected": self.key_selected_scene_element()
        elif value == "delete": self.delete_selected_level_actors()
        elif value == "duplicate": self.duplicate_selected_level_actors()
        elif value == "undo": self.undo_viewer_action()
        elif value == "redo": self.redo_viewer_action()

    def set_selected_level_actor_ids(self, entity_ids: list[str] | tuple[str, ...], *, primary_id: str = "") -> int:
        tree = getattr(self, "scene_outliner", None)
        wanted = {str(value) for value in entity_ids if str(value)}
        primary = str(primary_id or (next(iter(wanted), "")))
        selected_proxy = None

        def visit(item) -> None:
            nonlocal selected_proxy
            data = self._scene_outliner_item_data(item)
            proxy = data.get("proxy") if isinstance(data, dict) else None
            entity_id = str(proxy.get("entity_id") or proxy.get("native_id") or "") if isinstance(proxy, (dict, SceneProxyInstance)) else ""
            item.setSelected(entity_id in wanted)
            if entity_id == primary: selected_proxy = proxy
            for index in range(item.childCount()): visit(item.child(index))

        if tree is not None and hasattr(tree, "topLevelItemCount"):
            tree.blockSignals(True)
            for index in range(tree.topLevelItemCount()): visit(tree.topLevelItem(index))
            tree.blockSignals(False)
        if selected_proxy is None:
            selected_proxy = next((
                proxy for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
                if isinstance(proxy, (dict, SceneProxyInstance))
                and str(proxy.get("entity_id") or proxy.get("native_id") or "") == primary
            ), None)
        self._selected_scene_proxy = selected_proxy
        self.update_instance_details_panel()
        self.update_viewport_status()
        self.sync_gpu_editor_state()
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return len(wanted)

    def select_level_actor_proxy(
        self, proxy: SceneProxyInstance | dict[str, Any] | None, *, additive: bool = False, toggle: bool = False,
    ) -> int:
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return self.set_selected_level_actor_ids(())
        entity_id = str(proxy.get("entity_id") or proxy.get("native_id") or "")
        if str(proxy.get("provider_id") or "") != "tech_connector" or not entity_id:
            self._selected_scene_proxy = proxy
            self.update_instance_details_panel(); self.update_viewport_status()
            self.sync_gpu_editor_state()
            if getattr(self, "canvas", None) is not None: self.canvas.update()
            return 1
        selected = {
            str(item.get("entity_id") or item.get("native_id") or "")
            for item in self.selected_level_actor_proxies()
        } if additive or toggle else set()
        if toggle and entity_id in selected: selected.remove(entity_id)
        else: selected.add(entity_id)
        return self.set_selected_level_actor_ids(tuple(selected), primary_id=entity_id if entity_id in selected else "")

    def _editable_selected_level_actor_proxies(self) -> list[SceneProxyInstance | dict[str, Any]]:
        result = []
        for proxy in self.selected_level_actor_proxies():
            entity = self._runtime_entity_for_proxy(proxy)
            if entity is not None and not bool(entity.get("editor_locked", False)): result.append(proxy)
        return result

    def set_selected_level_actors_locked(self, locked: bool | None = None) -> int:
        proxies = self.selected_level_actor_proxies()
        if not proxies: return 0
        entities = [self._runtime_entity_for_proxy(proxy) for proxy in proxies]
        entities = [entity for entity in entities if entity is not None]
        target = not all(bool(entity.get("editor_locked", False)) for entity in entities) if locked is None else bool(locked)
        self._push_level_actor_undo(f"{'Lock' if target else 'Unlock'} level actors")
        for proxy in proxies:
            entity = self._runtime_entity_for_proxy(proxy)
            if entity is not None: entity["editor_locked"] = target; proxy["editor_locked"] = target
        self._finish_level_actor_edit(f"{'Locked' if target else 'Unlocked'} {len(entities)} actor(s)")
        return len(entities)

    def hide_selected_level_actors(self) -> int:
        proxies = self.selected_level_actor_proxies()
        if not proxies: return 0
        self._push_level_actor_undo("Hide selected actors")
        changed = 0
        for proxy in proxies:
            entity = self._runtime_entity_for_proxy(proxy)
            if entity is None: continue
            entity["visible"] = False; proxy["visible"] = False; changed += 1
        self._finish_level_actor_edit(f"Hid {changed} actor(s)")
        return changed

    def isolate_selected_level_actors(self) -> int:
        proxies = self.selected_level_actor_proxies()
        selected_ids = {str(proxy.get("entity_id") or proxy.get("native_id") or "") for proxy in proxies}
        if not selected_ids: return 0
        self._push_level_actor_undo("Isolate selected actors")
        previous: dict[str, bool] = {}
        for entity in self._runtime_world_state.get("entities") or ():
            if not isinstance(entity, dict): continue
            entity_id = str(entity.get("entity_id") or ""); previous[entity_id] = bool(entity.get("visible", True))
            entity["visible"] = entity_id in selected_ids
        self._runtime_world_state["editor_isolation_visibility"] = previous
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if isinstance(proxy, (dict, SceneProxyInstance)) and str(proxy.get("provider_id") or "") == "tech_connector":
                proxy["visible"] = str(proxy.get("entity_id") or proxy.get("native_id") or "") in selected_ids
        self._finish_level_actor_edit(f"Isolated {len(selected_ids)} actor(s)")
        return len(selected_ids)

    def show_all_level_actors(self) -> int:
        entities = [entity for entity in self._runtime_world_state.get("entities") or () if isinstance(entity, dict)]
        if not entities: return 0
        self._push_level_actor_undo("Show all actors")
        for entity in entities: entity["visible"] = True
        self._runtime_world_state.pop("editor_isolation_visibility", None)
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if isinstance(proxy, (dict, SceneProxyInstance)) and str(proxy.get("provider_id") or "") == "tech_connector": proxy["visible"] = True
        self._finish_level_actor_edit(f"Showing all {len(entities)} actor(s)")
        return len(entities)

    def create_actor_folder(self, name: str) -> bool:
        value = str(name or "").replace("\\", "/").strip(" /")
        if not value: return False
        folders = self._runtime_world_state.setdefault("editor_folders", [])
        if value not in folders: self._push_level_actor_undo(f"Create folder {value}"); folders.append(value); folders.sort(); self._finish_level_actor_edit(f"Created actor folder {value}")
        return True

    def move_selected_level_actors_to_folder(self, folder: str) -> int:
        proxies = self._editable_selected_level_actor_proxies(); value = str(folder or "").replace("\\", "/").strip(" /")
        if not proxies: return 0
        self._push_level_actor_undo(f"Move actors to {value or 'root'}"); changed = 0
        if value:
            folders = self._runtime_world_state.setdefault("editor_folders", [])
            if value not in folders: folders.append(value); folders.sort()
        for proxy in proxies:
            entity = self._runtime_entity_for_proxy(proxy)
            if entity is not None: entity["editor_folder"] = value; changed += 1
        self._finish_level_actor_edit(f"Moved {changed} actor(s) to {value or 'root'}"); return changed

    def parent_selected_level_actors(self, parent_entity_id: str) -> int:
        proxies = self._editable_selected_level_actor_proxies(); parent_id = str(parent_entity_id or "")
        selected_ids = {str(proxy.get("entity_id") or "") for proxy in proxies}
        if not proxies or parent_id in selected_ids: return 0
        entity_by_id = {str(entity.get("entity_id") or ""): entity for entity in self._runtime_world_state.get("entities") or () if isinstance(entity, dict)}
        known = set(entity_by_id)
        if parent_id and parent_id not in known: return 0
        ancestor = parent_id
        while ancestor:
            if ancestor in selected_ids: return 0
            ancestor = str(dict(entity_by_id.get(ancestor) or {}).get("parent_entity_id") or "")
        self._push_level_actor_undo("Parent level actors"); changed = 0
        for proxy in proxies:
            entity = self._runtime_entity_for_proxy(proxy)
            if entity is not None: entity["parent_entity_id"] = parent_id; changed += 1
        self._finish_level_actor_edit(f"Updated hierarchy for {changed} actor(s)"); return changed

    def transform_selected_level_actors(self, *, translation: tuple[float, float, float] = (0.0, 0.0, 0.0), rotation: tuple[float, float, float] = (0.0, 0.0, 0.0), scale_multiplier: tuple[float, float, float] = (1.0, 1.0, 1.0)) -> int:
        proxies = self._editable_selected_level_actor_proxies()
        if not proxies: return 0
        settings = dict(getattr(self, "_transform_snap_settings", {}) or {})
        snapping = bool(settings.get("enabled", False))
        move_step = float(settings.get("translation", 0.0) or 0.0) if snapping else 0.0
        rotate_step = float(settings.get("rotation", 0.0) or 0.0) if snapping else 0.0
        scale_step = float(settings.get("scale", 0.0) or 0.0) if snapping else 0.0
        snap_target = str(settings.get("target") or "increment")
        snap_value = lambda value, step: round(round(float(value) / step) * step, 10) if step > 0.0 else float(value)
        move = tuple(snap_value(value, move_step) for value in translation) if move_step and snap_target != "grid" else tuple(float(value) for value in translation)
        self._push_level_actor_undo("Transform actor group")
        for proxy in proxies:
            entity = self._runtime_entity_for_proxy(proxy); transform = entity.setdefault("transform", {}) if entity else None
            if transform is None: continue
            position = list(transform.get("position") or (0.0, 0.0, 0.0)); angles = list(transform.get("rotation") or (0.0, 0.0, 0.0)); scale = list(transform.get("scale") or (1.0, 1.0, 1.0))
            raw_position = [float(position[i]) + move[i] for i in range(3)]
            new_position = [snap_value(value, move_step) for value in raw_position] if move_step and snap_target == "grid" else raw_position
            new_rotation = [float(angles[i]) + float(rotation[i]) for i in range(3)]
            if rotate_step: new_rotation = [snap_value(value, rotate_step) for value in new_rotation]
            new_scale = [float(scale[i]) * float(scale_multiplier[i]) for i in range(3)]
            if scale_step: new_scale = [max(0.001, snap_value(value, scale_step)) for value in new_scale]
            transform["position"] = new_position; transform["rotation"] = new_rotation; transform["scale"] = new_scale
            applied_delta = tuple(float(new_position[i]) - float(position[i]) for i in range(3))
            self._offset_proxy_preview(proxy, applied_delta); local = dict(proxy.get("local_transform") or {}); local.update({"translation": new_position, "rotation": transform["rotation"], "scale": transform["scale"]}); proxy["local_transform"] = local
        self._finish_level_actor_edit(f"Transformed {len(proxies)} actor(s)"); return len(proxies)

    def duplicate_selected_level_actors(self) -> int:
        sources = [(proxy, self._runtime_entity_for_proxy(proxy)) for proxy in self._editable_selected_level_actor_proxies()]
        sources = [(proxy, entity) for proxy, entity in sources if entity is not None]
        if not sources: return 0
        self._push_level_actor_undo(f"Duplicate {len(sources)} actor(s)")
        entities = self._runtime_world_state.setdefault("entities", [])
        names = {str(item.get("name") or "") for item in entities if isinstance(item, dict)}
        new_ids: list[str] = []
        step = float((getattr(self, "_transform_snap_settings", {}) or {}).get("translation", 0.0) or 100.0)
        for _proxy, source in sources:
            duplicate = copy.deepcopy(source); duplicate["entity_id"] = uuid.uuid4().hex; duplicate.pop("parent_entity_id", None)
            for component in duplicate.get("components") or (): component["component_id"] = uuid.uuid4().hex
            base_name = str(source.get("name") or "Actor") + "_Copy"; duplicate["name"] = base_name; suffix = 2
            while duplicate["name"] in names: duplicate["name"] = f"{base_name}_{suffix}"; suffix += 1
            names.add(duplicate["name"])
            transform = duplicate.setdefault("transform", {}); position = list(transform.get("position") or (0.0, 0.0, 0.0)); position += [0.0] * (3 - len(position)); position[0] = float(position[0]) + step; transform["position"] = position[:3]
            entities.append(duplicate); self._append_asset_placeholder_proxy(duplicate, tuple(float(value) for value in position[:3])); new_ids.append(duplicate["entity_id"])
        self._finish_level_actor_edit(f"Duplicated {len(new_ids)} actor(s)")
        self.set_selected_level_actor_ids(new_ids, primary_id=new_ids[-1])
        return len(new_ids)

    def duplicate_selected_level_actor(self) -> bool:
        return self.duplicate_selected_level_actors() > 0

    def rename_selected_level_actor(self, name: str) -> bool:
        proxy = getattr(self, "_selected_scene_proxy", None); entity = self._runtime_entity_for_proxy(proxy); value = str(name or "").strip()
        if entity is None or bool(entity.get("editor_locked", False)) or not value: return False
        self._push_level_actor_undo(f"Rename {entity.get('name') or 'actor'}")
        entity["name"] = value; proxy["name"] = value; self._finish_level_actor_edit(f"Renamed actor to {value}")
        return True

    def update_selected_level_actor(self, values: dict[str, Any]) -> bool:
        proxy = getattr(self, "_selected_scene_proxy", None); entity = self._runtime_entity_for_proxy(proxy)
        if entity is None or bool(entity.get("editor_locked", False)): return False
        self._push_level_actor_undo(f"Edit {entity.get('name') or 'actor'}")
        if str(values.get("name") or "").strip(): entity["name"] = str(values["name"]).strip(); proxy["name"] = entity["name"]
        transform = entity.setdefault("transform", {}); local = dict(proxy.get("local_transform") or {})
        old_position = list(transform.get("position") or proxy.get("center") or (0.0, 0.0, 0.0)); old_position += [0.0] * (3 - len(old_position))
        for key, default in (("position", (0.0, 0.0, 0.0)), ("rotation", (0.0, 0.0, 0.0)), ("scale", (1.0, 1.0, 1.0))):
            raw = list(values.get(key) or transform.get(key) or default); raw += list(default[len(raw):]); transform[key] = [float(value) for value in raw[:3]]; local[key if key != "position" else "translation"] = list(transform[key])
        new_position = transform["position"]; delta = tuple(float(new_position[i]) - float(old_position[i]) for i in range(3))
        if max(abs(value) for value in delta) > 1.0e-9: self._offset_proxy_preview(proxy, delta)
        proxy["local_transform"] = local; proxy["visible"] = bool(values.get("visible", entity.get("visible", True)))
        entity["visible"] = bool(proxy.get("visible", True)); entity["mobility"] = str(values.get("mobility") or entity.get("mobility") or "movable")
        entity["tags"] = [str(tag).strip() for tag in values.get("tags", entity.get("tags", [])) if str(tag).strip()]
        self._finish_level_actor_edit(f"Updated {entity['name']}"); return True

    def update_selected_level_actors(self, values: dict[str, Any], *, fields: tuple[str, ...] = ("mobility", "visible", "tags")) -> int:
        """Apply explicitly shared properties without collapsing per-actor transforms."""
        proxies = self._editable_selected_level_actor_proxies()
        allowed = {str(field) for field in fields} & {"mobility", "visible", "tags"}
        if not proxies or not allowed: return 0
        self._push_level_actor_undo(f"Multi-edit {len(proxies)} actors")
        changed = 0
        for proxy in proxies:
            entity = self._runtime_entity_for_proxy(proxy)
            if entity is None: continue
            if "mobility" in allowed: entity["mobility"] = str(values.get("mobility") or entity.get("mobility") or "movable")
            if "visible" in allowed: entity["visible"] = bool(values.get("visible", entity.get("visible", True))); proxy["visible"] = entity["visible"]
            if "tags" in allowed: entity["tags"] = [str(tag).strip() for tag in values.get("tags", entity.get("tags", [])) if str(tag).strip()]
            changed += 1
        self._finish_level_actor_edit(f"Updated shared properties on {changed} actor(s)")
        return changed

    def add_component_to_selected_level_actor(self, component_type: str) -> dict[str, Any] | None:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None))
        if entity is None or bool(entity.get("editor_locked", False)): return None
        kind = str(component_type or "").strip().casefold().replace(" ", "_")
        defaults = {
            "static_mesh": {"mesh_asset_id": "", "materials": []}, "skeletal_mesh": {"mesh_asset_id": "", "skeleton_asset_id": "", "materials": []},
            "camera": {"fov_degrees": 60.0}, "light": {"light_type": "point", "intensity": 1000.0, "color": [1.0, 1.0, 1.0]},
            "collider": {"shape": "box", "is_trigger": False}, "rigid_body": {"mass": 1.0, "kinematic": False},
            "audio_source": {"audio_asset_id": "", "spatial": True}, "behavior": {"behavior_asset_id": "", "enabled": True},
        }
        if kind not in defaults: return None
        self._push_level_actor_undo(f"Add {kind} component")
        component = {"component_id": uuid.uuid4().hex, "type": kind, "enabled": True, **copy.deepcopy(defaults[kind])}
        entity.setdefault("components", []).append(component); self._finish_level_actor_edit(f"Added {kind.replace('_', ' ')} component"); return component

    def move_component_on_selected_level_actor(self, component_id: str, offset: int) -> bool:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None))
        if entity is None or bool(entity.get("editor_locked", False)): return False
        components = list(entity.get("components") or ())
        index = next((position for position, item in enumerate(components) if str(item.get("component_id") or "") == str(component_id)), -1)
        if index < 0 or str(components[index].get("type") or "") == "transform": return False
        destination = max(1, min(len(components) - 1, index + int(offset)))
        if destination == index: return False
        self._push_level_actor_undo(f"Reorder {components[index].get('type') or 'component'}")
        component = components.pop(index); components.insert(destination, component); entity["components"] = components
        self._finish_level_actor_edit(f"Moved {str(component.get('type') or 'component').replace('_', ' ')} component")
        return True

    def remove_component_from_selected_level_actor(self, component_id: str) -> bool:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None))
        if entity is None or bool(entity.get("editor_locked", False)): return False
        components = list(entity.get("components") or []); target = next((item for item in components if str(item.get("component_id") or "") == str(component_id)), None)
        if target is None or str(target.get("type") or "") == "transform": return False
        self._push_level_actor_undo(f"Remove {target.get('type') or 'component'}")
        entity["components"] = [item for item in components if item is not target]; self._finish_level_actor_edit(f"Removed {target.get('type') or 'component'} component"); return True

    def update_component_on_selected_level_actor(self, component_id: str, properties: dict[str, Any]) -> bool:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None))
        if entity is None or bool(entity.get("editor_locked", False)): return False
        component = next((item for item in entity.get("components") or () if str(item.get("component_id") or "") == str(component_id)), None)
        if component is None: return False
        self._push_level_actor_undo(f"Edit {component.get('type') or 'component'}")
        for key, value in dict(properties or {}).items():
            if key not in {"component_id", "type"}: component[str(key)] = copy.deepcopy(value)
        self._finish_level_actor_edit(f"Updated {str(component.get('type') or 'component').replace('_', ' ')} component"); return True

    def set_prefab_override_on_selected_level_actor(self, path: str, value: Any) -> bool:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None)); key = str(path or "").strip()
        instance = entity.get("prefab_instance") if entity else None
        if not isinstance(instance, dict) or bool(entity.get("editor_locked", False)) or not key: return False
        self._push_level_actor_undo(f"Override Prefab {key}"); instance.setdefault("overrides", {})[key] = copy.deepcopy(value); instance["override_state"] = "overridden"; self._finish_level_actor_edit(f"Overrode Prefab property {key}"); return True

    def remove_prefab_override_from_selected_level_actor(self, path: str) -> bool:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None)); instance = entity.get("prefab_instance") if entity else None; key = str(path or "")
        if not isinstance(instance, dict) or bool(entity.get("editor_locked", False)) or key not in dict(instance.get("overrides") or {}): return False
        self._push_level_actor_undo(f"Revert Prefab {key}"); instance["overrides"].pop(key, None); instance["override_state"] = "overridden" if instance["overrides"] else "inherited"; self._finish_level_actor_edit(f"Reverted Prefab property {key}"); return True

    def unpack_selected_prefab_instance(self) -> int:
        """Break a Prefab link and materialize its resolved hierarchy as local actors."""
        root = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None))
        instance = root.get("prefab_instance") if root else None
        if not isinstance(instance, dict) or bool(root.get("editor_locked", False)):
            return 0
        templates = [copy.deepcopy(value) for value in instance.get("entities") or () if isinstance(value, dict)]
        self._push_level_actor_undo(f"Unpack Prefab {root.get('name') or 'instance'}")
        root_id = str(root.get("entity_id") or uuid.uuid4().hex); root["entity_id"] = root_id
        source_id = str(instance.get("source_asset_id") or "")
        root["unpacked_prefab"] = {"source_asset_id": source_id, "override_count": len(instance.get("overrides") or {})}
        root.pop("prefab_instance", None)
        root["components"] = [value for value in root.get("components") or () if str(value.get("type") or "") != "prefab"]
        asset = dict(root.get("asset_instance") or {})
        if asset.get("type_id") == "tc.prefab": asset["type_id"] = "tc.prefab_unpacked"
        root["asset_instance"] = asset
        origin_values = list(dict(root.get("transform") or {}).get("position") or (0.0, 0.0, 0.0))
        origin = tuple(float((origin_values + [0.0, 0.0, 0.0])[index]) for index in range(3))
        materialized: list[str] = []
        entities = self._runtime_world_state.setdefault("entities", [])
        existing_names = {str(value.get("name") or "") for value in entities if isinstance(value, dict)}

        def unique_name(requested: str) -> str:
            base = requested or "PrefabActor"; candidate = base; suffix = 2
            while candidate in existing_names: candidate = f"{base}_{suffix}"; suffix += 1
            existing_names.add(candidate); return candidate

        def materialize(values: list[dict[str, Any]], parent_id: str, parent_position: tuple[float, float, float]) -> None:
            id_map = {str(value.get("entity_id") or index): uuid.uuid4().hex for index, value in enumerate(values)}
            for index, template in enumerate(values):
                old_id = str(template.get("entity_id") or index); actor_id = id_map[old_id]
                transform = dict(template.get("transform") or {})
                local_values = list(transform.get("position") or transform.get("translation") or (0.0, 0.0, 0.0))
                local = tuple(float((local_values + [0.0, 0.0, 0.0])[axis]) for axis in range(3))
                position = tuple(parent_position[axis] + local[axis] for axis in range(3))
                authored_parent = str(template.get("parent_entity_id") or "")
                components = template.get("components") or []
                if isinstance(components, dict):
                    components = [{"component_id": uuid.uuid4().hex, "type": str(kind), "enabled": True, **(dict(data) if isinstance(data, dict) else {"value": data})} for kind, data in components.items()]
                else:
                    components = [dict(value) for value in components if isinstance(value, dict)]
                    for component in components: component.setdefault("component_id", uuid.uuid4().hex); component.setdefault("enabled", True)
                if not any(str(value.get("type") or "") == "transform" for value in components): components.insert(0, {"component_id": uuid.uuid4().hex, "type": "transform", "enabled": True})
                actor = copy.deepcopy(template); actor.update({
                    "entity_id": actor_id, "name": unique_name(str(template.get("name") or "PrefabActor")),
                    "parent_entity_id": id_map.get(authored_parent, parent_id), "components": components,
                    "transform": {**transform, "position": list(position)},
                    "asset_instance": {"asset_id": source_id, "type_id": "tc.prefab_unpacked", "source": ""},
                    "unpacked_from_prefab_asset_id": source_id,
                })
                nested = [copy.deepcopy(value) for value in actor.pop("resolved_prefab_entities", []) if isinstance(value, dict)]
                actor.pop("prefab_asset_id", None); actor.pop("prefab_overrides", None); actor.pop("source_asset_id", None)
                entities.append(actor); self._append_asset_placeholder_proxy(actor, position, queue_native=False); materialized.append(actor_id)
                if nested: materialize(nested, actor_id, position)

        materialize(templates, root_id, origin)
        root["unpacked_prefab"]["child_entity_ids"] = list(materialized)
        self._finish_level_actor_edit(f"Unpacked Prefab into {len(materialized) + 1} editable actor(s)")
        return len(materialized) + 1

    def delete_selected_level_actors(self) -> int:
        proxies = self._editable_selected_level_actor_proxies()
        targets = [(proxy, self._runtime_entity_for_proxy(proxy)) for proxy in proxies]
        targets = [(proxy, entity) for proxy, entity in targets if entity is not None]
        if not targets: return 0
        self._push_level_actor_undo(f"Delete {len(targets)} actor(s)")
        removed_ids = {str(entity.get("entity_id") or "") for _proxy, entity in targets}
        self._runtime_world_state["entities"] = [item for item in self._runtime_world_state.get("entities") or () if str(item.get("entity_id") or "") not in removed_ids]
        for entity in self._runtime_world_state["entities"]:
            if str(entity.get("parent_entity_id") or "") in removed_ids: entity["parent_entity_id"] = ""
        for proxy, _entity in targets: proxy["visible"] = False; proxy["deleted"] = True
        self._selected_scene_proxy = None; self._finish_level_actor_edit(f"Deleted {len(targets)} actor(s)")
        return len(targets)

    def delete_selected_level_actor(self) -> bool:
        return self.delete_selected_level_actors() > 0

    def save_camera_bookmark(self, slot: int) -> bool:
        index = max(1, min(9, int(slot)))
        self._push_level_actor_undo(f"Save camera bookmark {index}")
        camera = self.viewport_camera
        self._runtime_world_state.setdefault("editor_camera_bookmarks", {})[str(index)] = {
            "eye": list(camera.eye), "target": list(camera.target), "up": list(camera.up),
            "fov_degrees": float(camera.fov_degrees), "near_clip": float(camera.near_clip), "far_clip": float(camera.far_clip),
        }
        self._finish_level_actor_edit(f"Saved camera bookmark {index}")
        return True

    def recall_camera_bookmark(self, slot: int) -> bool:
        index = max(1, min(9, int(slot)))
        bookmark = dict(self._runtime_world_state.get("editor_camera_bookmarks", {}).get(str(index)) or {})
        if not bookmark: return False
        self.viewport_camera.eye = tuple(float(value) for value in bookmark["eye"])
        self.viewport_camera.target = tuple(float(value) for value in bookmark["target"])
        self.viewport_camera.up = tuple(float(value) for value in bookmark["up"])
        self.viewport_camera.fov_degrees = float(bookmark.get("fov_degrees", self.viewport_camera.fov_degrees))
        self.viewport_camera.near_clip = float(bookmark.get("near_clip", self.viewport_camera.near_clip))
        self.viewport_camera.far_clip = float(bookmark.get("far_clip", self.viewport_camera.far_clip))
        self._resolved_shaded_status = f"Recalled camera bookmark {index}"; self.update_viewport_status()
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return True

    def pilot_selected_camera_actor(self) -> bool:
        entity = self._runtime_entity_for_proxy(getattr(self, "_selected_scene_proxy", None))
        if entity is None or not (entity.get("camera") or any(str(item.get("type") or "") == "camera" for item in entity.get("components") or ())): return False
        transform = dict(entity.get("transform") or {}); camera = dict(entity.get("camera") or {})
        position = tuple(float(value) for value in (list(transform.get("position") or (0.0, 0.0, 0.0)) + [0.0, 0.0, 0.0])[:3])
        target = tuple(float(value) for value in (list(camera.get("look_at") or (position[0], position[1], position[2] + 1.0)) + [0.0, 0.0, 1.0])[:3])
        self._camera_pilot_previous = copy.deepcopy(self.viewport_camera); self._camera_pilot_entity_id = str(entity.get("entity_id") or "")
        self.viewport_camera.eye = position; self.viewport_camera.target = target; self.viewport_camera.fov_degrees = float(camera.get("fov_degrees", 60.0))
        self._resolved_shaded_status = f"Piloting {entity.get('name') or 'camera'}"; self.update_viewport_status()
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        return True

    def stop_piloting_camera_actor(self, *, commit: bool = True) -> bool:
        entity_id = str(getattr(self, "_camera_pilot_entity_id", "") or "")
        if not entity_id: return False
        entity = next((item for item in self._runtime_world_state.get("entities") or () if str(item.get("entity_id") or "") == entity_id), None)
        if commit and entity is not None and not bool(entity.get("editor_locked", False)):
            self._push_level_actor_undo(f"Pilot {entity.get('name') or 'camera'}")
            entity.setdefault("transform", {})["position"] = list(self.viewport_camera.eye)
            entity.setdefault("camera", {})["look_at"] = list(self.viewport_camera.target)
            entity["camera"]["fov_degrees"] = float(self.viewport_camera.fov_degrees)
            self._finish_level_actor_edit(f"Updated {entity.get('name') or 'camera'} from piloted view")
        self._camera_pilot_entity_id = ""
        if not commit and getattr(self, "_camera_pilot_previous", None) is not None: self.viewport_camera = self._camera_pilot_previous
        self._camera_pilot_previous = None
        return True

    def _finish_level_actor_edit(self, message: str) -> None:
        self._scene_lifecycle.mark_dirty(); self.refresh_scene_outliner(); self.update_instance_details_panel(); self.sync_gpu_viewport(full=True)
        if getattr(self, "canvas", None) is not None: self.canvas.update()
        self._resolved_shaded_status = str(message); self.update_viewport_status()

    def proxy_at_viewport_position(
        self,
        pos: QPointF,
        max_distance_px: float = 24.0,
        candidate_filter: Any = None,
    ) -> dict[str, Any] | None:
        if not getattr(self, "canvas", None):
            return None
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        projection_rect = self.canvas.dcc_viewport_projection_rect()
        best_proxy = None
        best_distance = float(max_distance_px)
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if not isinstance(proxy, (dict, SceneProxyInstance)) or not bool(proxy.get("visible", True)):
                continue
            if candidate_filter is not None and not bool(candidate_filter(proxy)):
                continue
            curve_paths = proxy.get("curve_paths") or []
            if curve_paths:
                for path in curve_paths:
                    previous = None
                    for curve_point in path:
                        display_point = self.shared_local_to_display_local(tuple(curve_point))
                        x, y, depth = camera.project_world_to_screen(
                            display_point, max(1.0, projection_rect.width()), max(1.0, projection_rect.height()),
                        )
                        current = (x + projection_rect.x(), y + projection_rect.y()) if depth > camera.near_clip else None
                        if previous is not None and current is not None:
                            dx, dy = current[0] - previous[0], current[1] - previous[1]
                            length_sq = dx * dx + dy * dy
                            along = max(0.0, min(1.0, ((float(pos.x()) - previous[0]) * dx + (float(pos.y()) - previous[1]) * dy) / length_sq)) if length_sq > 0 else 0.0
                            distance = math.hypot(float(pos.x()) - (previous[0] + along * dx), float(pos.y()) - (previous[1] + along * dy))
                            if distance <= best_distance:
                                best_proxy, best_distance = proxy, distance
                        previous = current
                continue
            center = proxy.get("center") or (0.0, 0.0, 0.0)
            point = self.shared_local_to_display_local((float(center[0]), float(center[1]), float(center[2])))
            sx, sy, _depth = camera.project_world_to_screen(
                point,
                max(1.0, projection_rect.width()),
                max(1.0, projection_rect.height()),
            )
            sx += projection_rect.x()
            sy += projection_rect.y()
            distance = math.hypot(float(pos.x()) - sx, float(pos.y()) - sy)
            if distance <= best_distance:
                best_proxy = proxy
                best_distance = distance
        return best_proxy

    def transform_gizmo_screen_handles(
        self,
        proxy: SceneProxyInstance | dict[str, Any] | None = None,
    ) -> dict[str, dict[str, Any]]:
        proxy = proxy or getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)) or not getattr(self, "canvas", None):
            return {}
        center = self.transform_pivot_display(proxy)
        if center is None:
            return {}
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        projection_rect = self.canvas.dcc_viewport_projection_rect()
        width = max(1.0, projection_rect.width())
        height = max(1.0, projection_rect.height())
        sx, sy, depth = camera.project_world_to_screen(center, width, height)
        sx += projection_rect.x()
        sy += projection_rect.y()
        if depth <= 0.1:
            return {}
        axis_basis = self.transform_axis_basis_display(proxy)
        handle_world = max(0.25, min(2.0, float(getattr(camera, "distance", 6.0)) * 0.12))
        handles: dict[str, dict[str, Any]] = {}
        colors = {
            "X": QColor(255, 72, 72),
            "Y": QColor(76, 230, 112),
            "Z": QColor(86, 152, 255),
        }
        for axis, vector in axis_basis.items():
            end_world = _vec_add(center, _vec_scale(_vec_normalize(vector, (1.0, 0.0, 0.0)), handle_world))
            ex, ey, ez = camera.project_world_to_screen(end_world, width, height)
            ex += projection_rect.x()
            ey += projection_rect.y()
            if ez <= 0.1:
                continue
            handles[axis] = {
                "start": QPointF(float(sx), float(sy)),
                "end": QPointF(float(ex), float(ey)),
                "vector_display": vector,
                "color": colors.get(axis, QColor(230, 230, 230)),
            }
        return handles

    def transform_axis_basis_display(self, proxy: SceneProxyInstance | dict[str, Any]) -> dict[str, tuple[float, float, float]]:
        mode = str(getattr(self, "transform_orientation_mode", "world") or "world").lower()
        world_basis = {
            "X": self.shared_local_to_display_local((1.0, 0.0, 0.0)),
            "Y": self.shared_local_to_display_local((0.0, 1.0, 0.0)),
            "Z": self.shared_local_to_display_local((0.0, 0.0, 1.0)),
        }
        if mode == "world":
            return {axis: _vec_normalize(vector, (1.0, 0.0, 0.0)) for axis, vector in world_basis.items()}
        transform = dict(proxy.get("local_transform") or proxy.get("source_transform") or {})
        rotation = transform.get("rotation")
        object_basis = self._rotation_basis_display(proxy, rotation)
        if object_basis:
            return object_basis
        return {axis: _vec_normalize(vector, (1.0, 0.0, 0.0)) for axis, vector in world_basis.items()}

    def _rotation_basis_display(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
        rotation: Any,
    ) -> dict[str, tuple[float, float, float]] | None:
        if not isinstance(rotation, (list, tuple)) or len(rotation) < 3:
            return None
        provider = str(proxy.get("provider_id") or "").lower()
        rx, ry, rz = (float(rotation[0]), float(rotation[1]), float(rotation[2]))
        if provider != "blender":
            rx, ry, rz = math.radians(rx), math.radians(ry), math.radians(rz)
        cx, sx = math.cos(rx), math.sin(rx)
        cy, sy = math.cos(ry), math.sin(ry)
        cz, sz = math.cos(rz), math.sin(rz)

        def rotate(v: tuple[float, float, float]) -> tuple[float, float, float]:
            x, y, z = v
            y, z = y * cx - z * sx, y * sx + z * cx
            x, z = x * cy + z * sy, -x * sy + z * cy
            x, y = x * cz - y * sz, x * sz + y * cz
            return x, y, z

        return {
            "X": _vec_normalize(self.shared_local_to_display_local(rotate((1.0, 0.0, 0.0))), (1.0, 0.0, 0.0)),
            "Y": _vec_normalize(self.shared_local_to_display_local(rotate((0.0, 1.0, 0.0))), (0.0, 1.0, 0.0)),
            "Z": _vec_normalize(self.shared_local_to_display_local(rotate((0.0, 0.0, 1.0))), (0.0, 0.0, 1.0)),
        }

    def hit_test_transform_gizmo_axis(self, pos: QPointF) -> str:
        handles = self.transform_gizmo_screen_handles()
        if not handles:
            return ""
        center = next((item.get("start") for item in handles.values() if isinstance(item.get("start"), QPointF)), None)
        if isinstance(center, QPointF) and math.hypot(float(pos.x()) - float(center.x()), float(pos.y()) - float(center.y())) <= 13.0:
            return "XYZ"
        best_axis = ""
        best_distance = 14.0
        for axis, handle in handles.items():
            start = handle.get("start")
            end = handle.get("end")
            if not isinstance(start, QPointF) or not isinstance(end, QPointF):
                continue
            distance = self._distance_to_screen_segment(pos, start, end)
            endpoint_distance = math.hypot(float(pos.x()) - float(end.x()), float(pos.y()) - float(end.y()))
            distance = min(distance, endpoint_distance)
            if distance < best_distance:
                best_distance = distance
                best_axis = axis
        return best_axis

    def _distance_to_screen_segment(self, p: QPointF, a: QPointF, b: QPointF) -> float:
        ax, ay = float(a.x()), float(a.y())
        bx, by = float(b.x()), float(b.y())
        px, py = float(p.x()), float(p.y())
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        if length_sq <= 1.0e-6:
            return math.hypot(px - ax, py - ay)
        t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length_sq))
        cx, cy = ax + dx * t, ay + dy * t
        return math.hypot(px - cx, py - cy)

    def begin_selected_proxy_transform_drag(self) -> None:
        """Freeze drag calibration so evaluated rig motion cannot change sensitivity."""
        proxy = getattr(self, "_selected_scene_proxy", None)
        axis = str(getattr(self, "active_transform_axis", "") or "").upper()
        calibration: dict[str, Any] = {"axis": axis}
        if proxy:
            calibration["start_center_local"] = tuple(float(value) for value in (
                proxy.get("transform_pivot") or proxy.get("center") or (0.0, 0.0, 0.0)
            ))
        if proxy and axis in {"X", "Y", "Z"}:
            handle = self.transform_gizmo_screen_handles(proxy).get(axis, {})
            start, end = handle.get("start"), handle.get("end")
            vector = handle.get("vector_display")
            if isinstance(start, QPointF) and isinstance(end, QPointF) and isinstance(vector, tuple):
                sx, sy = float(end.x()) - float(start.x()), float(end.y()) - float(start.y())
                length = math.hypot(sx, sy)
                if length > 1.0e-6:
                    calibration.update({
                        "screen_axis": (sx / length, sy / length),
                        "display_units_per_pixel": self._transform_axis_display_units_per_pixel(proxy, length),
                        "vector_display": _vec_normalize(vector, (1.0, 0.0, 0.0)),
                    })
        self._transform_drag_calibration = calibration

    def end_selected_proxy_transform_drag(self) -> None:
        self._transform_drag_calibration = None

    def _transform_axis_display_units_per_pixel(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
        projected_handle_length: float,
    ) -> float:
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        handle_world = max(0.25, min(2.0, float(camera.distance) * 0.12))
        return self._transform_proxy_drag_sensitivity(proxy) * handle_world / max(1.0e-6, float(projected_handle_length))

    def _transform_proxy_drag_sensitivity(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
    ) -> float:
        sensitivity = 1.0
        if dcc_provider_base_key(str(proxy.get("provider_id") or "")) == "maya":
            kinds = " ".join([
                str(proxy.get("object_type") or proxy.get("type") or ""),
                " ".join(str(value) for value in (proxy.get("shape_types") or [])),
            ]).lower()
            # Rig controls drive broad deformations, so their channel values
            # need finer movement than ordinary scene objects.
            if proxy.get("curve_paths") or any(token in kinds for token in ("nurbscurve", "joint", "ikhandle")):
                sensitivity = 0.10
        return sensitivity

    def preview_translate_selected_proxy_from_screen_delta(self, delta_x: float, delta_y: float) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not proxy:
            return
        scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
        camera = getattr(self, "viewport_camera", MayaViewportCamera())
        rect = self.canvas.dcc_viewport_projection_rect()
        center = self.transform_pivot_display(proxy)
        depth = camera.distance
        if center is not None:
            _sx, _sy, projected_depth = camera.project_world_to_screen(
                center, max(1.0, rect.width()), max(1.0, rect.height())
            )
            depth = max(camera.near_clip, projected_depth)
        screen_to_view = 2.0 * depth * math.tan(math.radians(camera.fov_degrees * 0.5)) / max(1.0, rect.height())
        axis = str(getattr(self, "active_transform_axis", "") or "").upper()
        if axis in {"X", "Y", "Z"}:
            calibration = dict(getattr(self, "_transform_drag_calibration", None) or {})
            if calibration.get("axis") != axis or "screen_axis" not in calibration:
                self.begin_selected_proxy_transform_drag()
                calibration = dict(getattr(self, "_transform_drag_calibration", None) or {})
            screen_axis = calibration.get("screen_axis")
            vector_display = calibration.get("vector_display")
            units_per_pixel = float(calibration.get("display_units_per_pixel", 0.0) or 0.0)
            if isinstance(screen_axis, tuple) and isinstance(vector_display, tuple) and units_per_pixel > 0.0:
                signed_pixels = float(delta_x) * screen_axis[0] + float(delta_y) * screen_axis[1]
                display_delta = _vec_scale(vector_display, signed_pixels * units_per_pixel)
                shared_delta = tuple(value / scale for value in self.display_local_to_shared_local(display_delta))
            else:
                shared_delta = (0.0, 0.0, 0.0)
        else:
            forward, right, up = camera.view_axes()
            sensitivity = self._transform_proxy_drag_sensitivity(proxy)
            display_delta = tuple(
                (float(delta_x) * right[index] - float(delta_y) * up[index]) * screen_to_view * sensitivity
                for index in range(3)
            )
            shared_delta = tuple(value / scale for value in self.display_local_to_shared_local(display_delta))
        if bool(getattr(self, "pivot_edit_mode", False)):
            display = self.transform_pivot_display(proxy)
            if display is None: return
            current = tuple(getattr(self, "transform_pivot_custom_shared", None) or self.display_local_to_shared_local(display))
            self.transform_pivot_custom_shared = tuple(float(current[i]) + float(shared_delta[i]) for i in range(3))
            target = str(getattr(self, "_transient_snap_target", "") or "")
            if target: self.snap_transform_pivot(target)
            if hasattr(self, "canvas") and self.canvas: self.canvas.update()
            return
        raw_total = tuple(
            float(v) + shared_delta[i]
            for i, v in enumerate(proxy.get("_pending_shared_delta") or (0.0, 0.0, 0.0))
        )
        proxy["_pending_shared_delta"] = raw_total
        settings = dict(getattr(self, "_transform_snap_settings", {}) or {})
        transient = str(getattr(self, "_transient_snap_target", "") or "")
        snap_target = transient or (str(settings.get("target") or "off") if settings.get("enabled", False) else "off")
        snap = float(settings.get("translation", 0.0) or (1.0 if snap_target in {"grid", "increment"} else 0.0))
        if snap_target == "grid" and snap > 0.0:
            calibration = getattr(self, "_transform_drag_calibration", None) or {}
            start_local = tuple(calibration.get("start_center_local") or proxy.get("center") or (0.0, 0.0, 0.0))
            scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
            scene_center = tuple(float(value) for value in (getattr(self.mesh, "scene_center", None) or (0.0, 0.0, 0.0)))
            start_shared = tuple(float(start_local[index]) / scale + scene_center[index] for index in range(3))
            desired_shared = tuple(start_shared[index] + raw_total[index] for index in range(3))
            snap_axis = str(calibration.get("axis") or "XYZ").upper()
            snap_mask = self._axis_mask_from_label(snap_axis if snap_axis in {"X", "Y", "Z"} else "XYZ")
            snapped_shared = tuple(
                round(value / snap) * snap if snap_mask[index] else value
                for index, value in enumerate(desired_shared)
            )
            snapped_total = tuple(snapped_shared[index] - start_shared[index] for index in range(3))
            previous = tuple(proxy.get("_pending_shared_snapped_delta") or (0.0, 0.0, 0.0))
            shared_delta = tuple(snapped_total[i] - float(previous[i]) for i in range(3))
            proxy["_pending_shared_snapped_delta"] = snapped_total
        elif snap_target == "increment" and snap > 0.0:
            snapped_total = tuple(round(value / snap) * snap for value in raw_total)
            previous = tuple(proxy.get("_pending_shared_snapped_delta") or (0.0, 0.0, 0.0))
            shared_delta = tuple(snapped_total[i] - float(previous[i]) for i in range(3))
            proxy["_pending_shared_snapped_delta"] = snapped_total
        else:
            proxy.pop("_pending_shared_snapped_delta", None)
        self._offset_proxy_preview(proxy, shared_delta)

    def preview_snap_selected_proxy_to_viewport_target(self, position: QPointF, target: str) -> bool:
        """Snap the selected Move pivot to the mesh vertex or curve under the cursor."""
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return False
        target_key = str(target or "").casefold()
        target_local: tuple[float, float, float] | None = None
        if target_key in {"point", "vertex"}:
            try:
                topology, _raycast, projected, camera = self._project_mesh_component_data()
                indexer = getattr(self, "_component_screen_index", None)
                vertex_index = (
                    indexer.nearest_vertex(position.x(), position.y(), tolerance=28.0)
                    if indexer is not None
                    else nearest_vertex_index(
                        projected,
                        position.x(),
                        position.y(),
                        tolerance=28.0,
                        near_clip=camera.near_clip,
                    )
                )
                if vertex_index is not None and 0 <= int(vertex_index) < len(topology.vertices):
                    target_local = tuple(float(value) for value in tuple(topology.vertices[int(vertex_index)])[:3])
            except Exception:
                target_local = None
        elif target_key == "curve":
            camera = getattr(self, "viewport_camera", MayaViewportCamera())
            rect = self.canvas.dcc_viewport_projection_rect()
            best: tuple[float, tuple[float, float, float]] | None = None
            for candidate in getattr(self.mesh, "scene_proxy_objects", []) or []:
                if candidate is proxy or not isinstance(candidate, (dict, SceneProxyInstance)):
                    continue
                for path in candidate.get("curve_paths") or []:
                    for first, second in zip(path, path[1:]):
                        first_display = self.shared_local_to_display_local(tuple(first))
                        second_display = self.shared_local_to_display_local(tuple(second))
                        ax, ay, ad = camera.project_world_to_screen(first_display, max(1.0, rect.width()), max(1.0, rect.height()))
                        bx, by, bd = camera.project_world_to_screen(second_display, max(1.0, rect.width()), max(1.0, rect.height()))
                        if min(ad, bd) <= camera.near_clip:
                            continue
                        ax, ay, bx, by = ax + rect.x(), ay + rect.y(), bx + rect.x(), by + rect.y()
                        dx, dy = bx - ax, by - ay
                        length_sq = dx * dx + dy * dy
                        amount = max(0.0, min(1.0, ((position.x() - ax) * dx + (position.y() - ay) * dy) / length_sq)) if length_sq > 1.0e-9 else 0.0
                        distance = math.hypot(position.x() - (ax + dx * amount), position.y() - (ay + dy * amount))
                        if distance <= 28.0 and (best is None or distance < best[0]):
                            point = tuple(float(first[index]) + (float(second[index]) - float(first[index])) * amount for index in range(3))
                            best = (distance, point)
            if best is not None:
                target_local = best[1]
        if target_local is None:
            return False
        current = tuple(float(value) for value in (
            proxy.get("transform_pivot") or proxy.get("center") or (0.0, 0.0, 0.0)
        ))
        scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
        active_axis = str(getattr(self, "active_transform_axis", "") or "XYZ").upper()
        axis_mask = self._axis_mask_from_label(active_axis if active_axis in {"X", "Y", "Z"} else "XYZ")
        delta_shared = tuple(
            (target_local[index] - current[index]) / scale if axis_mask[index] else 0.0
            for index in range(3)
        )
        pending = tuple(float(value) for value in (proxy.get("_pending_shared_delta") or (0.0, 0.0, 0.0)))
        proxy["_pending_shared_delta"] = tuple(pending[index] + delta_shared[index] for index in range(3))
        proxy["_pending_shared_snapped_delta"] = proxy.get("_pending_shared_delta")
        self._offset_proxy_preview(proxy, delta_shared)
        return True

    def _offset_proxy_preview(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
        shared_delta: tuple[float, float, float],
        *,
        mark_dirty: bool = True,
    ) -> None:
        view_delta = self._shared_delta_to_view_delta(shared_delta)
        center = proxy.get("center") or (0.0, 0.0, 0.0)
        proxy["center"] = tuple(float(center[i]) + view_delta[i] for i in range(3))
        transform_pivot = proxy.get("transform_pivot")
        if isinstance(transform_pivot, (list, tuple)) and len(transform_pivot) >= 3:
            proxy["transform_pivot"] = tuple(
                float(transform_pivot[i]) + view_delta[i] for i in range(3)
            )
        curve_paths = proxy.get("curve_paths") or []
        if curve_paths:
            # Control curves are stored in normalized viewport-local units,
            # exactly like proxy centers and render vertices. shared_delta is
            # still in scene centimeters here; adding it directly made curves
            # overshoot their pivots by 1 / scene_scale.
            proxy["curve_paths"] = [
                [
                    tuple(float(point[index]) + float(view_delta[index]) for index in range(3))
                    for point in path
                    if isinstance(point, (list, tuple)) and len(point) >= 3
                ]
                for path in curve_paths
            ]
        local_transform = dict(proxy.get("local_transform") or proxy.get("source_transform") or {})
        translation = local_transform.get("translation")
        if isinstance(translation, (list, tuple)) and len(translation) >= 3:
            provider = str(proxy.get("provider_id") or "")
            snapshot = (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(provider, {})
            unit_linear = str(snapshot.get("unit_linear") or "")
            native_delta = provider_view_to_world(provider, *shared_delta, unit_linear, str(snapshot.get("up_axis") or ""))
            local_transform["translation"] = [
                float(translation[i]) + float(native_delta[i])
                for i in range(3)
            ]
            proxy["local_transform"] = local_transform
        if isinstance(proxy, SceneProxyInstance):
            mesh_data = proxy.mesh_data
            for index in range(mesh_data.vertex_start, mesh_data.vertex_start + mesh_data.vertex_count):
                if 0 <= index < len(self.mesh.vertices):
                    vertex = self.mesh.vertices[index]
                    vertex.x += view_delta[0]
                    vertex.y += view_delta[1]
                    vertex.z += view_delta[2]
            if mark_dirty:
                proxy.sync_state = "dirty"
        source_key = getattr(self, "_proxy_source_key", lambda value: str(value.get("source_key") or ""))(proxy)
        if source_key == getattr(self, "_camera_pivot_source_key", ""):
            self._move_camera_pivot_to_proxy(proxy, keep_eye_offset=True)
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def _shared_delta_to_view_delta(self, shared_delta: tuple[float, float, float]) -> tuple[float, float, float]:
        scale = max(1.0e-6, float(getattr(self.mesh, "scene_scale", 1.0) or 1.0))
        return tuple(float(v) * scale for v in shared_delta)

    def preview_selected_proxy_transform_from_screen_delta(self, delta_x: float, delta_y: float) -> None:
        mode = str(getattr(self, "viewport_mode", "Translate") or "Translate")
        if mode == "Translate":
            self.preview_translate_selected_proxy_from_screen_delta(delta_x, delta_y)
            return
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not proxy:
            return
        axis = str(getattr(self, "active_transform_axis", "") or "").upper()
        if axis not in {"X", "Y", "Z"}:
            axis = "XYZ"
        axis_mask = self._axis_mask_from_label(axis)
        local_transform = dict(proxy.get("local_transform") or proxy.get("source_transform") or {})
        curve_delta: tuple[str, tuple[float, float, float]] | None = None
        if mode == "Rotate":
            rotation = list(local_transform.get("rotation") or (0.0, 0.0, 0.0))
            if len(rotation) < 3:
                rotation = [0.0, 0.0, 0.0]
            delta_degrees = (float(delta_x) - float(delta_y)) * 0.35
            for index, enabled in enumerate(axis_mask):
                if enabled:
                    rotation[index] = float(rotation[index]) + delta_degrees
            snap = float((getattr(self, "_transform_snap_settings", {}) or {}).get("rotation", 0.0) or 0.0)
            if snap > 0.0: rotation = [round(float(value) / snap) * snap for value in rotation]
            local_transform["rotation"] = rotation[:3]
            proxy["_pending_rotation_absolute"] = tuple(float(v) for v in rotation[:3])
            curve_delta = (
                "rotate",
                tuple(delta_degrees if enabled else 0.0 for enabled in axis_mask),
            )
        elif mode == "Scale":
            values = list(local_transform.get("scale") or (1.0, 1.0, 1.0))
            if len(values) < 3:
                values = [1.0, 1.0, 1.0]
            factor = max(0.01, 1.0 + (float(delta_x) - float(delta_y)) * 0.006)
            for index, enabled in enumerate(axis_mask):
                if enabled:
                    values[index] = max(0.001, float(values[index]) * factor)
            snap = float((getattr(self, "_transform_snap_settings", {}) or {}).get("scale", 0.0) or 0.0)
            if snap > 0.0: values = [max(0.001, round(float(value) / snap) * snap) for value in values]
            local_transform["scale"] = values[:3]
            proxy["_pending_scale_absolute"] = tuple(float(v) for v in values[:3])
            curve_delta = (
                "scale",
                tuple(factor if enabled else 1.0 for enabled in axis_mask),
            )
        paths = proxy.get("curve_paths") or []
        center = proxy.get("transform_pivot") or proxy.get("center") or (0.0, 0.0, 0.0)
        if paths and curve_delta is not None:
            kind, values = curve_delta

            def transform_curve_point(point: tuple[float, float, float]) -> tuple[float, float, float]:
                x = float(point[0]) - float(center[0])
                y = float(point[1]) - float(center[1])
                z = float(point[2]) - float(center[2])
                if kind == "scale":
                    x, y, z = x * values[0], y * values[1], z * values[2]
                else:
                    rx, ry, rz = (math.radians(float(value)) for value in values)
                    if abs(rx) > 1.0e-12:
                        y, z = y * math.cos(rx) - z * math.sin(rx), y * math.sin(rx) + z * math.cos(rx)
                    if abs(ry) > 1.0e-12:
                        x, z = x * math.cos(ry) + z * math.sin(ry), -x * math.sin(ry) + z * math.cos(ry)
                    if abs(rz) > 1.0e-12:
                        x, y = x * math.cos(rz) - y * math.sin(rz), x * math.sin(rz) + y * math.cos(rz)
                return (
                    x + float(center[0]),
                    y + float(center[1]),
                    z + float(center[2]),
                )

            proxy["curve_paths"] = [
                [transform_curve_point(tuple(point[:3])) for point in path if len(point) >= 3]
                for path in paths
            ]
        proxy["local_transform"] = local_transform
        self._resolved_shaded_status = f"{mode} {axis}"
        self.update_viewport_status()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()
