"""Keep Garden levels, viewport selection and play sessions in sync with Kingdom."""

from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu, QTreeWidgetItem


class GardenLevelSyncMixin:
    """Keep Garden levels, viewport selection and play sessions in sync with Kingdom."""

    def _garden_viewer_widget(self):
        garden_tab = getattr(self, "_garden_workspace_tab", None)
        if garden_tab is None:
            return None
        return getattr(garden_tab, "garden_viewer", garden_tab)

    def _remember_garden_level(self, path: str) -> bool:
        """Keep the last real Garden level available across tab and app restarts."""
        scene = str(Path(path).expanduser().resolve()) if path else ""
        if not scene or not Path(scene).is_file():
            return False
        self.settings["last_tc_player_scene"] = scene
        service = getattr(self, "service", None)
        save_settings = getattr(service, "save_settings", None)
        if callable(save_settings):
            try:
                save_settings(self.settings)
            except TypeError:
                save_settings()
        return True

    def _restore_last_garden_level(self) -> bool:
        viewer = self._garden_viewer_widget()
        if viewer is None or str(getattr(viewer, "_federated_scene_path", "") or ""):
            return False
        path = str(self.settings.get("last_tc_player_scene") or "")
        if not path or not Path(path).is_file():
            return False
        if getattr(getattr(viewer, "_scene_lifecycle", None), "dirty", False):
            return False
        workspace = getattr(self, "engine_workspace", None)
        if getattr(workspace, "viewport", None) is viewer:
            return workspace.load_level(path, show_viewport=False)
        async_loader = getattr(viewer, "load_federated_scene_file_async", None)
        if callable(async_loader):
            return bool(async_loader(path))
        loader = getattr(viewer, "load_federated_scene_file", None)
        if not callable(loader):
            return False
        loaded, _message = loader(path, interactive=False)
        return bool(loaded)

    def _show_kingdom_preview_failure(self, message: str) -> None:
        self._kingdom_preview_error = str(message or "Runtime preview failed to initialize.")
        status = getattr(self, "kingdom_viewport_status", None)
        if status is not None:
            status.setText(f"Preview unavailable: {self._kingdom_preview_error}")

    def _set_kingdom_lighting_profile(self, profile_id: str, *, persist: bool = True) -> str:
        from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile

        profile = lighting_profile(profile_id)
        self._kingdom_lighting_profile = profile.profile_id
        self._kingdom_lighting_display_name = profile.display_name
        settings = getattr(self, "settings", None)
        if isinstance(settings, dict):
            settings["kingdom_lighting_profile"] = profile.profile_id
        preview = getattr(self, "kingdom_runtime_viewport", None)
        apply_profile = getattr(preview, "set_lighting_profile", None)
        if callable(apply_profile):
            apply_profile(profile.profile_id)
        combo = getattr(self, "kingdom_lighting_combo", None)
        if combo is not None and combo.currentData() != profile.profile_id:
            index = combo.findData(profile.profile_id)
            if index >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        if persist:
            save_settings = getattr(getattr(self, "service", None), "save_settings", None)
            if callable(save_settings):
                try:
                    save_settings(settings)
                except TypeError:
                    save_settings()
        self._update_kingdom_level_context()
        return profile.profile_id

    def _store_kingdom_viewport_setting(self, key: str, value) -> None:
        settings = getattr(self, "settings", None)
        if isinstance(settings, dict):
            settings[key] = value
        save_settings = getattr(getattr(self, "service", None), "save_settings", None)
        if callable(save_settings):
            try:
                save_settings(settings)
            except TypeError:
                save_settings()

    def _set_kingdom_view_mode(self, mode: str) -> str:
        normalized = str(mode or "lit")
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_viewport_mode", None)
        if callable(setter):
            normalized = str(setter(normalized))
        self._store_kingdom_viewport_setting("kingdom_view_mode", normalized)
        return normalized

    def _set_kingdom_viewport_exposure(self, multiplier: float) -> float:
        value = max(0.1, min(8.0, float(multiplier)))
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_viewport_exposure", None)
        if callable(setter):
            value = float(setter(value))
        self._store_kingdom_viewport_setting("kingdom_viewport_exposure", value)
        return value

    def _set_kingdom_grid_visible(self, visible: bool) -> bool:
        enabled = bool(visible)
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_grid_visible", None)
        if callable(setter):
            enabled = bool(setter(enabled))
        self._store_kingdom_viewport_setting("kingdom_show_grid", enabled)
        return enabled

    def _frame_kingdom_level(self) -> bool:
        viewer = self._garden_viewer_widget()
        preview = getattr(self, "kingdom_runtime_viewport", None)
        frame_scene = getattr(preview, "frame_scene", None)
        if viewer is None or not callable(frame_scene):
            return False
        camera = getattr(viewer, "viewport_camera", None)
        framed = bool(frame_scene(
            viewer.mesh,
            fov_degrees=float(getattr(camera, "fov_degrees", 45.0)),
            aspect_ratio=float(getattr(camera, "aspect_ratio", 0.0)),
        ))
        if framed:
            self._update_kingdom_level_context()
        return framed

    def _set_kingdom_editor_mode(self, mode: str) -> str:
        value = str(mode or "select").strip().lower()
        aliases = {"move": "translate", "selection": "select"}
        value = aliases.get(value, value)
        if value not in {"select", "translate", "rotate", "scale"}:
            value = "select"
        for key, button in dict(getattr(self, "kingdom_editor_mode_buttons", {}) or {}).items():
            button.blockSignals(True)
            button.setChecked(key == value)
            button.blockSignals(False)
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_mode", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        garden_mode = {"select": "Selection", "translate": "Translate", "rotate": "Rotate", "scale": "Scale"}[value]
        set_mode = getattr(viewer, "set_viewport_interaction_mode", None)
        if callable(set_mode):
            set_mode(garden_mode)
        return value

    def _set_kingdom_editor_axis(self, axis: str = "") -> str:
        value = str(axis or "").strip().lower()
        if value not in {"x", "y", "z"}:
            value = ""
        buttons = dict(getattr(self, "kingdom_editor_axis_buttons", {}) or {})
        for key, button in buttons.items():
            button.blockSignals(True)
            button.setChecked(key == value)
            button.blockSignals(False)
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_axis", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        if viewer is not None:
            viewer.active_transform_axis = value.upper()
            canvas = getattr(viewer, "canvas", None)
            if canvas is not None:
                canvas.update()
        return value

    def _set_kingdom_editor_orientation(self, orientation: str = "world") -> str:
        value = str(orientation or "world").strip().lower()
        if value not in {"world", "local", "parent"}:
            value = "world"
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_orientation", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        garden_value = {"local": "object", "parent": "parent"}.get(value, "world")
        change = getattr(viewer, "change_transform_orientation_mode", None)
        if callable(change):
            change(garden_value)
        elif viewer is not None:
            viewer.transform_orientation_mode = garden_value
        self._update_kingdom_editor_spatial_context()
        return value

    def _set_kingdom_editor_snap(self, increment: float = 0.0) -> float:
        value = max(0.0, float(increment or 0.0))
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_snap_increment", None)
        if callable(setter):
            setter(value)
        viewer = self._garden_viewer_widget()
        configure = getattr(viewer, "configure_transform_snapping", None)
        if callable(configure):
            configure(
                enabled=value > 0.0,
                translation=value,
                rotation=value,
                scale=value / 100.0 if value > 0.0 else 0.0,
            )
        return value

    def _set_kingdom_editor_snap_target(self, target: str = "increment") -> str:
        value = str(target or "increment").strip().lower()
        if value not in {"increment", "grid", "vertex", "surface"}:
            value = "increment"
        preview = getattr(self, "kingdom_runtime_viewport", None)
        setter = getattr(preview, "set_editor_snap_target", None)
        if callable(setter): setter(value)
        viewer = self._garden_viewer_widget()
        configure = getattr(viewer, "configure_transform_snapping", None)
        if callable(configure):
            configure(enabled=True, target="point" if value in {"vertex", "surface"} else value)
        return value

    def _set_kingdom_editor_pivot(self, mode: str = "object") -> str:
        value = str(mode or "object").strip().lower()
        if value not in {"object", "selection", "world", "custom"}: value = "object"
        viewer = self._garden_viewer_widget()
        configure = getattr(viewer, "configure_transform_pivot", None)
        if callable(configure): configure(value)
        self._update_kingdom_editor_spatial_context()
        return value

    def _center_kingdom_editor_pivot(self) -> bool:
        viewer = self._garden_viewer_widget()
        center = getattr(viewer, "center_selected_transform_pivot", None)
        changed = bool(center()) if callable(center) else False
        combo = getattr(self, "kingdom_pivot_combo", None)
        if combo is not None:
            index = combo.findData("custom")
            if index >= 0: combo.setCurrentIndex(index)
        self._update_kingdom_editor_spatial_context()
        return changed

    def _update_kingdom_editor_spatial_context(self) -> None:
        viewer = self._garden_viewer_widget()
        preview = getattr(self, "kingdom_runtime_viewport", None)
        if viewer is None or preview is None: return
        selected = getattr(viewer, "_selected_scene_proxy", None)
        entity = getattr(viewer, "_runtime_entity_for_proxy", lambda _proxy: None)(selected)
        parent_rotation = (0.0, 0.0, 0.0)
        if isinstance(entity, dict):
            parent_id = str(entity.get("parent_entity_id") or "")
            parent = next((item for item in getattr(viewer, "_runtime_world_state", {}).get("entities") or () if str(item.get("entity_id") or "") == parent_id), None)
            if isinstance(parent, dict): parent_rotation = tuple(dict(parent.get("transform") or {}).get("rotation") or parent_rotation)
        set_parent = getattr(preview, "set_editor_parent_rotation", None)
        if callable(set_parent): set_parent(parent_rotation)
        pivot_mode = str(getattr(viewer, "transform_pivot_mode", "object") or "object")
        pivot_position = getattr(viewer, "transform_pivot_display", lambda _proxy=None: None)(selected)
        set_pivot = getattr(preview, "set_editor_pivot", None)
        if callable(set_pivot): set_pivot(pivot_mode, pivot_position)

    def _select_kingdom_actors(self, actor_ids, additive: bool = False, primary_id: str = "") -> bool:
        viewer = self._garden_viewer_widget()
        requested = [str(value) for value in list(actor_ids or ()) if str(value)]
        if viewer is None or not requested:
            return False
        selected_ids = list(requested)
        if additive:
            selected_ids = [
                str(proxy.get("entity_id") or proxy.get("native_id") or "")
                for proxy in list(getattr(viewer, "selected_level_actor_proxies", lambda: [])() or [])
            ] + selected_ids
        selected_ids = list(dict.fromkeys(value for value in selected_ids if value))
        primary = str(primary_id or requested[-1])
        setter = getattr(viewer, "set_selected_level_actor_ids", None)
        if not callable(setter):
            return False
        setter(selected_ids, primary_id=primary)
        preview_selection = getattr(getattr(self, "kingdom_runtime_viewport", None), "set_editor_selection", None)
        if callable(preview_selection):
            preview_selection(primary, selected_ids)
        outliner = getattr(self, "kingdom_world_outliner", None)
        if outliner is not None:
            outliner.blockSignals(True)
            selected_set = set(selected_ids)

            def visit(item):
                item.setSelected(str(item.data(0, Qt.UserRole) or "") in selected_set)
                if str(item.data(0, Qt.UserRole) or "") == primary:
                    outliner.setCurrentItem(item)
                    self.kingdom_details_title.setText(item.text(0))
                for child_index in range(item.childCount()):
                    visit(item.child(child_index))

            for index in range(outliner.topLevelItemCount()):
                visit(outliner.topLevelItem(index))
            outliner.blockSignals(False)
        inspector = getattr(self, "kingdom_actor_details", None)
        if inspector is not None:
            inspector.request_refresh()
        self._update_kingdom_editor_spatial_context()
        return True

    def _select_kingdom_actor(self, actor_id: str, additive: bool = False) -> bool:
        return self._select_kingdom_actors([actor_id], additive, primary_id=str(actor_id or ""))

    def _show_kingdom_outliner_context_menu(self, position) -> None:
        tree = getattr(self, "kingdom_world_outliner", None)
        if tree is None:
            return
        item = tree.itemAt(position)
        if item is not None and not item.isSelected():
            tree.setCurrentItem(item)
        menu = QMenu(tree)
        menu.addAction("Frame Selected", lambda: self._run_kingdom_editor_action("frame_selected"))
        menu.addAction("Duplicate", lambda: self._run_kingdom_editor_action("duplicate"))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self._run_kingdom_editor_action("delete"))
        menu.exec(tree.viewport().mapToGlobal(position))

    def _apply_kingdom_viewport_transform(self, mode: str, values) -> bool:
        viewer = self._garden_viewer_widget()
        transform = getattr(viewer, "transform_selected_level_actors", None)
        if not callable(transform):
            return False
        vector = tuple(float(value) for value in list(values or ())[:3])
        if len(vector) != 3:
            return False
        kind = str(mode or "")
        if kind == "translate":
            changed = int(transform(translation=vector) or 0)
        elif kind == "rotate":
            changed = int(transform(rotation=vector) or 0)
        elif kind == "scale":
            changed = int(transform(scale_multiplier=vector) or 0)
        else:
            return False
        if changed:
            self._sync_kingdom_preview_from_garden()
            inspector = getattr(self, "kingdom_actor_details", None)
            if inspector is not None:
                inspector.request_refresh()
        return changed > 0

    def _run_kingdom_editor_action(self, action: str) -> bool:
        viewer = self._garden_viewer_widget()
        if viewer is None:
            return False
        key = str(action or "").strip().lower()
        if key.startswith("axis:"):
            self._set_kingdom_editor_axis(key.partition(":")[2])
            return True
        if key in {"select", "translate", "rotate", "scale"}:
            self._set_kingdom_editor_mode(key)
            return True
        handlers = {
            "undo": "undo_viewer_action",
            "redo": "redo_viewer_action",
            "duplicate": "duplicate_selected_level_actors",
            "delete": "delete_selected_level_actors",
        }
        if key == "frame_selected":
            handler = getattr(viewer, "focus_selected_scene_element", None)
            changed = bool(handler()) if callable(handler) else False
            if changed:
                camera = getattr(viewer, "viewport_camera", None)
                preview = getattr(self, "kingdom_runtime_viewport", None)
                if camera is not None and preview is not None:
                    preview.set_camera(camera.eye, camera.target, camera.fov_degrees, camera.aspect_ratio)
            return changed
        handler = getattr(viewer, handlers.get(key, ""), None)
        if not callable(handler):
            return False
        result = handler()
        self._sync_kingdom_preview_from_garden()
        inspector = getattr(self, "kingdom_actor_details", None)
        if inspector is not None:
            inspector.request_refresh()
        return result is None or bool(result)

    def _sync_kingdom_editor_if_changed(self) -> None:
        viewer = self._garden_viewer_widget()
        lifecycle = getattr(viewer, "_scene_lifecycle", None)
        revision = int(getattr(lifecycle, "revision", 0) or 0)
        if revision == int(getattr(self, "_kingdom_last_editor_revision", -1)):
            return
        self._kingdom_last_editor_revision = revision
        self._sync_kingdom_preview_from_garden()
        inspector = getattr(self, "kingdom_actor_details", None)
        if inspector is not None:
            inspector.request_refresh()

    def _garden_level_changed(self, path: str) -> None:
        self._remember_garden_level(path)
        self._sync_kingdom_preview_from_garden()

    def _update_kingdom_level_context(self) -> None:
        viewer = self._garden_viewer_widget()
        level_label = getattr(self, "kingdom_level_label", None)
        status_label = getattr(self, "kingdom_viewport_status", None)
        outliner = getattr(self, "kingdom_world_outliner", None)
        try:
            from shiboken6 import isValid
            if level_label is not None and not isValid(level_label): level_label = None
            if status_label is not None and not isValid(status_label): status_label = None
            if outliner is not None and not isValid(outliner): outliner = None
        except ImportError:
            pass
        if viewer is None:
            self._kingdom_outliner_signature = None
            self._kingdom_effects_signature = None
            if level_label is not None:
                level_label.setText("Level: No Garden level connected — choose ‘Edit Level in Garden’ to begin")
            return
        path = str(getattr(viewer, "_federated_scene_path", "") or "")
        dirty = bool(getattr(getattr(viewer, "_scene_lifecycle", None), "dirty", False))
        level_name = Path(path).name if path else "Untitled Garden Level"
        if level_label is not None:
            level_label.setText(f"Level: {level_name}{'  •  Unsaved changes' if dirty else '  •  Synced'}")
        if outliner is not None:
            proxies = list(getattr(getattr(viewer, "mesh", None), "scene_proxy_objects", []) or [])
            entities = {
                str(entity.get("entity_id") or ""): entity
                for entity in list(getattr(viewer, "_runtime_world_state", {}).get("entities") or [])
                if isinstance(entity, dict) and str(entity.get("entity_id") or "")
            }
            rows = []
            for index, proxy in enumerate(proxies):
                getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
                name = str(getter("name") or getter("object_name") or getter("path") or f"Actor {index + 1}")
                kind = str(getter("type") or getter("object_type") or getter("provider_id") or "Scene object")
                actor_id = str(getter("entity_id") or getter("native_id") or "")
                entity = entities.get(actor_id, {})
                parent_id = str(entity.get("parent_entity_id") or "")
                if bool(entity.get("editor_locked", False)):
                    state = "Locked"
                elif not bool(entity.get("visible", getter("visible", True))):
                    state = "Hidden"
                elif str(getter("provider_id") or "") != "tech_connector":
                    state = "Source-owned"
                else:
                    state = "Editable"
                rows.append((name, kind, actor_id, parent_id, state))
            if not rows:
                rows.append(("No compiled actors yet", "Open or create assets in Garden", "", "", ""))
            signature = tuple(rows)
            if signature != getattr(self, "_kingdom_outliner_signature", None):
                outliner.clear()
                selected_ids = {
                    str(proxy.get("entity_id") or proxy.get("native_id") or "")
                    for proxy in list(getattr(viewer, "selected_level_actor_proxies", lambda: [])() or [])
                }
                items = {}
                for name, kind, actor_id, _parent_id, state in rows:
                    item = QTreeWidgetItem([name, kind, state])
                    item.setData(0, Qt.UserRole, actor_id)
                    item.setSelected(bool(actor_id and actor_id in selected_ids))
                    items[actor_id] = item
                for _name, _kind, actor_id, parent_id, _state in rows:
                    item = items[actor_id]
                    parent_item = items.get(parent_id)
                    if parent_item is not None and parent_item is not item:
                        parent_item.addChild(item)
                    else:
                        outliner.addTopLevelItem(item)
                outliner.expandAll()
                outliner.resizeColumnToContents(0)
                self._kingdom_outliner_signature = signature
                preview_selection = getattr(getattr(self, "kingdom_runtime_viewport", None), "set_editor_selection", None)
                if callable(preview_selection):
                    preview_selection(next(iter(selected_ids), ""), selected_ids)
        if status_label is not None:
            preview_error = str(getattr(self, "_kingdom_preview_error", "") or "")
            mesh = getattr(viewer, "mesh", None)
            vertices = getattr(mesh, "vertices", ()) or ()
            faces = getattr(mesh, "faces", ()) or ()
            if preview_error:
                status_label.setText(f"Preview unavailable: {preview_error}")
            elif not vertices or not faces:
                status_label.setText("No renderable geometry yet — add or connect scene meshes in Garden")
            else:
                actor_count = len(list(getattr(mesh, "scene_proxy_objects", []) or []))
                source = "Garden scene" if path else "unsaved Garden scene"
                from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile
                selected_lighting = lighting_profile(
                    str(getattr(self, "_kingdom_lighting_profile", "") or "daylight")
                )
                lighting_name = selected_lighting.display_name
                lighting_model = str(selected_lighting.rendering.get("lighting_model") or "physically_based")
                renderer_name = {"unlit": "Unlit", "toon": "Stylized"}.get(lighting_model, "PBR")
                geometry = getattr(getattr(self, "kingdom_runtime_viewport", None), "geometry", None)
                upload_ms = max(
                    float(getattr(geometry, "last_static_upload_ms", 0.0) or 0.0),
                    float(getattr(geometry, "last_position_upload_ms", 0.0) or 0.0),
                )
                upload_text = f" · upload {upload_ms:.1f} ms" if upload_ms > 0.0 else ""
                status_label.setText(
                    f"Previewing {source} · {lighting_name} · {renderer_name} · "
                    f"{actor_count} actors · {len(faces):,} triangles{upload_text}"
                )

    def _sync_kingdom_preview_from_garden(self) -> bool:
        viewer = self._garden_viewer_widget()
        preview = getattr(self, "kingdom_runtime_viewport", None)
        if viewer is None:
            self._update_kingdom_level_context()
            return False
        if preview is not None:
            try:
                self._kingdom_preview_error = ""
                mesh = viewer.mesh
                topology_signature = str(getattr(viewer, "_last_scene_topology_signature", "") or "")
                lifecycle_revision = int(getattr(getattr(viewer, "_scene_lifecycle", None), "revision", 0) or 0)
                paint_revision = int(getattr(viewer, "_paint_geometry_revision", 0) or 0)
                preview.set_scene(
                    mesh,
                    dict(getattr(viewer, "_dcc_deformation_bindings", {}) or {}),
                    topology_signature=topology_signature,
                    geometry_revision=(paint_revision << 32) + lifecycle_revision,
                )
                camera = getattr(viewer, "viewport_camera", None)
                if camera is not None:
                    preview.set_camera(camera.eye, camera.target, camera.fov_degrees, camera.aspect_ratio)
                lighting_profile = str(
                    getattr(self, "_kingdom_lighting_profile", "")
                    or (getattr(self, "settings", {}) or {}).get("kingdom_lighting_profile")
                    or getattr(viewer, "viewport_lighting_profile", "")
                    or "daylight"
                )
                set_lighting_profile = getattr(preview, "set_lighting_profile", None)
                if callable(set_lighting_profile):
                    set_lighting_profile(lighting_profile)
                vertices = getattr(mesh, "vertices", ()) or ()
                faces = getattr(mesh, "faces", ()) or ()
                level_signature = (
                    id(mesh),
                    str(getattr(viewer, "_federated_scene_path", "") or ""),
                    topology_signature or f"{len(vertices)}:{len(faces)}",
                )
                if level_signature != getattr(self, "_kingdom_framed_scene_signature", None):
                    frame_scene = getattr(preview, "frame_scene", None)
                    framed = bool(frame_scene(
                        mesh,
                        fov_degrees=float(getattr(camera, "fov_degrees", 45.0)),
                        aspect_ratio=float(getattr(camera, "aspect_ratio", 0.0)),
                    )) if callable(frame_scene) else False
                    if framed:
                        self._kingdom_framed_scene_signature = level_signature
                world = getattr(viewer, "simulation_world", None)
                if world is not None:
                    system = getattr(world, "effect_system", None)
                    emitter_signature = tuple(
                        (
                            str(getattr(emitter, "emitter_id", "")),
                            repr(dict(getattr(emitter, "renderer", {}) or {})),
                        )
                        for emitter in list(getattr(system, "emitters", []) or [])
                    )
                    effects_signature = (
                        id(world), id(system), float(getattr(world, "time_seconds", 0.0)),
                        int(getattr(viewer, "simulation_frame", 0)),
                        len(getattr(world, "particles", ()) or ()), emitter_signature,
                    )
                    if effects_signature != getattr(self, "_kingdom_effects_signature", None):
                        preview.update_effects(world)
                        self._kingdom_effects_signature = effects_signature
                else:
                    self._kingdom_effects_signature = None
            except Exception as exc:
                self._kingdom_preview_error = str(exc)
        self._update_kingdom_level_context()
        return True

    def _save_and_sync_garden_level(self) -> str:
        viewer = self._garden_viewer_widget()
        if viewer is None:
            self.open_garden_workspace_tab()
            viewer = self._garden_viewer_widget()
        if viewer is None:
            return ""
        # Keep Play useful even when the user is not ready to name/save a
        # newly authored level yet. Playing still correctly requires a file.
        self._sync_kingdom_preview_from_garden()
        path = str(getattr(viewer, "_federated_scene_path", "") or "")
        saved = viewer._save_federated_scene_to_path(path) if path else viewer.save_federated_scene_dialog()
        if not saved:
            self._set_kingdom_session_state("ready", "Level was not saved; playtest was not changed.")
            return ""
        path = str(getattr(viewer, "_federated_scene_path", "") or "")
        self._remember_garden_level(path)
        self._sync_kingdom_preview_from_garden()
        self._set_kingdom_session_state("ready", "Garden changes saved and synchronized.")
        garden_status = getattr(self, "garden_sync_status", None)
        if garden_status is not None:
            garden_status.setText("SYNCED")
        return path

    def _play_current_garden_level(self) -> bool:
        path = self._save_and_sync_garden_level()
        if not path:
            return False
        self.open_the_garden_workspace_tab()
        self._set_kingdom_session_state("launching", f"Launching {Path(path).name}…")
        return self.play_tc_scene_path(path)

    def _set_kingdom_session_state(self, state: str, message: str) -> None:
        badge = getattr(self, "kingdom_mode_badge", None)
        status = getattr(self, "kingdom_viewport_status", None)
        labels = {
            "playing": ("PLAYING", "background:#183b2d; color:#65f2a7; border-color:#2b8b61;"),
            "launching": ("LAUNCHING", "background:#29334a; color:#8fd4ff; border-color:#42658c;"),
            "error": ("NEEDS ATTENTION", "background:#46252b; color:#ff9ca8; border-color:#88424e;"),
            "ready": ("EDIT READY", "background:#123029; color:#63f2ad; border-color:#246b53;"),
        }
        text, colors = labels.get(str(state), labels["ready"])
        if badge is not None:
            badge.setText(text)
            badge.setStyleSheet(f"{colors} border-style:solid; border-width:1px; border-radius:9px; padding:2px 8px; font-size:10px; font-weight:700;")
        if status is not None:
            status.setText(str(message))
        play_button = getattr(self, "kingdom_play_btn", None)
        stop_button = getattr(self, "kingdom_stop_btn", None)
        if play_button is not None:
            play_button.setEnabled(state not in {"playing", "launching"})
        if stop_button is not None:
            stop_button.setEnabled(state == "playing")
        garden_play = getattr(self, "garden_play_mode_btn", None)
        garden_edit = getattr(self, "garden_edit_mode_btn", None)
        garden_status = getattr(self, "garden_sync_status", None)
        if garden_play is not None:
            active = state in {"playing", "launching"}
            garden_play.setChecked(active)
            if active and garden_edit is not None:
                garden_edit.setChecked(False)
            elif not active and garden_edit is not None and not getattr(
                getattr(self, "garden_simulate_mode_btn", None), "isChecked", lambda: False
            )():
                garden_edit.setChecked(True)
        notify = getattr(getattr(self, "engine_workspace", None), "_sync_player_status", None)
        if callable(notify):
            notify(state, message)
        elif garden_status is not None and state in {"playing", "launching", "error"}:
            garden_status.setText({"playing": "PLAYING", "launching": "LAUNCHING", "error": "ERROR"}[state])
