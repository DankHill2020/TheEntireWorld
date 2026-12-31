"""Show and edit transforms, visibility, textures and playback for the selected scene item."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QVBoxLayout,
)
from tech_connector.ui.dcc_viewer.mesh_painter.workers import (
    SceneProxyInstance,
    SceneProxyMaterialBinding,
    SceneProxyMeshData,
)
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    dcc_provider_base_key,
    provider_world_to_view,
)


class SceneItemSettings:
    """Show and edit transforms, visibility, textures and playback for the selected scene item."""

    def update_instance_details_panel(self) -> None:
        title = getattr(self, "instance_title_label", None)
        source = getattr(self, "instance_source_label", None)
        mesh = getattr(self, "instance_mesh_label", None)
        material = getattr(self, "instance_material_label", None)
        textures = getattr(self, "instance_texture_label", None)
        context = getattr(self, "instance_context_label", None)
        visibility_btn = getattr(self, "instance_visibility_btn", None)
        show_only_btn = getattr(self, "instance_show_only_btn", None)
        actions_btn = getattr(self, "instance_context_btn", None)
        visible_checkbox = getattr(self, "instance_visible_checkbox", None)
        visibility_section_btn = getattr(self, "instance_visibility_section_btn", None)
        if not all((title, source, mesh, material, textures, context)):
            return
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            title.setText("Instance Details")
            source.setText("Source: none")
            mesh.setText("Mesh: none")
            material.setText("Material: none")
            textures.setText("Textures: none")
            context.setText("Context: none")
            for button in (visibility_btn, show_only_btn, actions_btn):
                if button is not None:
                    button.setEnabled(False)
            if visible_checkbox is not None:
                visible_checkbox.blockSignals(True)
                visible_checkbox.setChecked(False)
                visible_checkbox.setEnabled(False)
                visible_checkbox.blockSignals(False)
            if visibility_section_btn is not None:
                visibility_section_btn.setEnabled(False)
            self._set_instance_transform_channel_values(None)
            sync_editor = getattr(self, "sync_gpu_editor_state", None)
            if callable(sync_editor):
                sync_editor()
            return
        for button in (visibility_btn, show_only_btn, actions_btn):
            if button is not None:
                button.setEnabled(True)
        if visibility_section_btn is not None:
            visibility_section_btn.setEnabled(True)
        provider = str(proxy.get("provider_id") or "")
        name = str(proxy.get("name") or proxy.get("native_id") or "object")
        native_id = str(proxy.get("native_id") or "")
        sync_state = str(proxy.get("sync_state") or "clean")
        object_type = str(proxy.get("type") or proxy.get("object_type") or "object")
        representation = str(proxy.get("representation") or "")
        is_visible = bool(proxy.get("visible", True))
        title.setText(name[:56])
        source_transform = dict(proxy.get("source_transform") or {})
        local_transform = dict(proxy.get("local_transform") or source_transform)
        source_t = source_transform.get("translation")
        local_t = local_transform.get("translation")
        transform_note = ""
        if isinstance(source_t, (list, tuple)) and len(source_t) >= 3:
            transform_note = f"  |  Src T: {float(source_t[0]):.3g}, {float(source_t[1]):.3g}, {float(source_t[2]):.3g}"
        if isinstance(local_t, (list, tuple)) and len(local_t) >= 3 and list(local_t[:3]) != list((source_t or [])[:3]):
            transform_note += f"  |  Local T: {float(local_t[0]):.3g}, {float(local_t[1]):.3g}, {float(local_t[2]):.3g}"
        source.setText(f"Source: {provider}:{native_id or name}  |  Sync: {sync_state}  |  Vis: {'on' if is_visible else 'off'}")
        if transform_note:
            source.setText(source.text() + transform_note)

        mesh_data = proxy.get("mesh_data")
        if isinstance(mesh_data, SceneProxyMeshData):
            mesh.setText(
                f"Mesh: {mesh_data.vertex_count} verts / {mesh_data.face_count} tris / {mesh_data.quad_count} quads  |  {representation}"
            )
        else:
            mesh.setText(f"Mesh: {representation or 'unknown'}")

        materials = proxy.get("materials") or []
        if materials and isinstance(materials[0], SceneProxyMaterialBinding):
            binding = materials[0]
            material.setText(
                f"Material: {binding.name or 'source material'}  |  {binding.approximation}  |  {binding.color.name()}"
            )
            texture_bindings = dict(binding.texture_paths or {})
        else:
            color = proxy.get("material_color")
            color_name = color.name() if isinstance(color, QColor) else "none"
            material.setText(f"Material: base color  |  {color_name}")
            texture_bindings = dict(proxy.get("texture_bindings") or {})
        if texture_bindings:
            media_sources = dict(binding.texture_sources or {}) if materials and isinstance(materials[0], SceneProxyMaterialBinding) else {}
            parts = [
                f"{slot}:{Path(path).name}"
                + (f" [{str(media_sources.get(slot, {}).get('source_type')).replace('_', ' ')}]" if media_sources.get(slot, {}).get("source_type") not in {None, "", "image"} else "")
                for slot, path in sorted(texture_bindings.items()) if path
            ]
            textures.setText("Textures: " + (", ".join(parts) if parts else "none"))
        else:
            textures.setText("Textures: none")
        if visibility_btn is not None:
            visibility_btn.setText("Hide" if is_visible else "Show")
        if visible_checkbox is not None:
            visible_checkbox.blockSignals(True)
            visible_checkbox.setEnabled(True)
            visible_checkbox.setChecked(is_visible)
            visible_checkbox.blockSignals(False)
        context.setText("Context: " + self._selected_proxy_context_summary(provider, object_type, representation))
        self._set_instance_transform_channel_values(local_transform)
        sync_editor = getattr(self, "sync_gpu_editor_state", None)
        if callable(sync_editor):
            sync_editor()

    def _set_instance_transform_channel_values(self, transform: dict[str, Any] | None) -> None:
        controls = getattr(self, "instance_transform_channels", {}) or {}
        self._updating_transform_channels = True
        try:
            for group, default in (("translation", (0.0, 0.0, 0.0)), ("rotation", (0.0, 0.0, 0.0)), ("scale", (1.0, 1.0, 1.0))):
                values = list((transform or {}).get(group) or default)
                values += list(default[len(values):])
                for index, control in enumerate(controls.get(group, ())):
                    enabled = transform is not None
                    target = float(values[index])
                    if control.isEnabled() != enabled:
                        control.setEnabled(enabled)
                    if abs(float(control.value()) - target) > 1.0e-9:
                        control.blockSignals(True)
                        control.setValue(target)
                        control.blockSignals(False)
        finally:
            self._updating_transform_channels = False

    def commit_instance_transform_channels(self, channel: str) -> None:
        if bool(getattr(self, "_updating_transform_channels", False)):
            return
        proxy = getattr(self, "_selected_scene_proxy", None)
        controls = getattr(self, "instance_transform_channels", {}) or {}
        group = str(channel or "").strip().lower()
        if not isinstance(proxy, (dict, SceneProxyInstance)) or group not in controls:
            return
        values = tuple(float(control.value()) for control in controls[group])
        transform = dict(proxy.get("local_transform") or proxy.get("source_transform") or {})
        self.push_viewer_undo_state(f"Edit {group} channels")
        if group == "translation":
            previous = list(transform.get("translation") or (0.0, 0.0, 0.0))
            previous += [0.0] * (3 - len(previous))
            native_delta = tuple(values[index] - float(previous[index]) for index in range(3))
            provider = str(proxy.get("provider_id") or "")
            snapshot = (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(provider, {})
            shared_delta = provider_world_to_view(
                provider, *native_delta, str(snapshot.get("unit_linear") or ""), str(snapshot.get("up_axis") or "")
            )
            proxy["_pending_shared_delta"] = tuple(float(value) for value in shared_delta)
            self._offset_proxy_preview(proxy, tuple(float(value) for value in shared_delta))
            self.commit_selected_proxy_translation()
        else:
            transform[group] = list(values)
            proxy["local_transform"] = transform
            pending_key = "_pending_rotation_absolute" if group == "rotation" else "_pending_scale_absolute"
            proxy[pending_key] = values
            old_mode = str(getattr(self, "viewport_mode", "Selection") or "Selection")
            self.viewport_mode = "Rotate" if group == "rotation" else "Scale"
            try:
                self.commit_selected_proxy_transform()
            finally:
                self.viewport_mode = old_mode
        self.update_instance_details_panel()
        provider_base = dcc_provider_base_key(str(proxy.get("provider_id") or ""))
        if provider_base in {"maya", "blender", "motionbuilder", "houdini", "3dsmax", "unreal"}:
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()
        else:
            self.sync_gpu_viewport(full=True)

    def set_instance_visibility_section_open(self, open_: bool) -> None:
        section = getattr(self, "instance_visibility_section", None)
        button = getattr(self, "instance_visibility_section_btn", None)
        if section is not None:
            section.setVisible(bool(open_))
        if button is not None:
            button.setText("Visibility v" if open_ else "Visibility >")

    def set_selected_proxy_visibility(self, visible: bool) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return
        proxy["visible"] = bool(visible)
        if str(proxy.get("provider_id") or "") == "tech_connector":
            entity = getattr(self, "_runtime_entity_for_proxy", lambda _proxy: None)(proxy)
            if isinstance(entity, dict): entity["visible"] = bool(visible); self._scene_lifecycle.mark_dirty()
        name = str(proxy.get("name") or proxy.get("native_id") or "object")
        self._resolved_shaded_status = f"{'Show' if visible else 'Hide'} {proxy.get('provider_id')}:{name}"
        self.refresh_scene_outliner()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def _selected_proxy_context_summary(self, provider: str, object_type: str, representation: str) -> str:
        provider_label = {
            "maya": "Maya DAG",
            "blender": "Blender object",
            "unreal": "Unreal actor/component",
            "unity": "Unity object",
            "houdini": "Houdini node",
            "motionbuilder": "MotionBuilder model",
            "3dsmax": "3ds Max node",
        }.get(str(provider or "").lower(), str(provider or "DCC"))
        type_text = str(object_type or representation or "object")
        type_key = type_text.lower()
        if "joint" in type_key or "bone" in type_key:
            role = "joint/skeleton"
        elif "follicle" in type_key:
            role = "follicle attachment"
        elif "nurbs" in type_key or "curve" in type_key:
            role = "NURBS/curve"
        elif any(token in type_key for token in ("physics", "rigid", "collision", "collider", "body")):
            role = "physics/collision"
        elif "light" in type_key:
            role = "light"
        elif "camera" in type_key:
            role = "camera"
        elif "mesh" in type_key:
            role = "mesh"
        else:
            role = type_text
        return f"{provider_label} | {role} | {representation or 'proxy'}"

    def toggle_selected_proxy_visibility(self) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return
        self.set_selected_proxy_visibility(not bool(proxy.get("visible", True)))

    def show_only_selected_proxy(self) -> None:
        selected = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(selected, (dict, SceneProxyInstance)):
            return
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if isinstance(proxy, (dict, SceneProxyInstance)):
                proxy["visible"] = proxy is selected
                if str(proxy.get("provider_id") or "") == "tech_connector":
                    entity = getattr(self, "_runtime_entity_for_proxy", lambda _proxy: None)(proxy)
                    if isinstance(entity, dict): entity["visible"] = proxy is selected
        self._scene_lifecycle.mark_dirty()
        self._resolved_shaded_status = f"Solo {selected.get('provider_id')}:{selected.get('name') or selected.get('native_id')}"
        self.refresh_scene_outliner()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def show_all_scene_proxies(self) -> None:
        changed = 0
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if isinstance(proxy, (dict, SceneProxyInstance)) and not bool(proxy.get("visible", True)):
                proxy["visible"] = True
                if str(proxy.get("provider_id") or "") == "tech_connector":
                    entity = getattr(self, "_runtime_entity_for_proxy", lambda _proxy: None)(proxy)
                    if isinstance(entity, dict): entity["visible"] = True
                changed += 1
        if changed: self._scene_lifecycle.mark_dirty()
        self._resolved_shaded_status = f"Show all scene elements ({changed} restored)"
        self.refresh_scene_outliner()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def show_selected_proxy_actions_menu(self) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        button = getattr(self, "instance_context_btn", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)) or button is None:
            return
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { background:#080d14; color:#ddffe9; border:1px solid #12324a; } QMenu::item:selected { background:#12324a; color:#16f26a; }")
        action_focus = menu.addAction("Frame / Focus Selection")
        action_visibility = menu.addAction("Hide in TC View" if bool(proxy.get("visible", True)) else "Show in TC View")
        action_solo = menu.addAction("Show Only This Element")
        menu.addSeparator()
        provider = str(proxy.get("provider_id") or "").lower()
        provider_base = dcc_provider_base_key(provider)
        object_type = str(proxy.get("type") or proxy.get("object_type") or "object").lower()
        source_action_label = {
            "maya": "Select in Maya",
            "blender": "Select in Blender",
            "unreal": "Select in Unreal",
        }.get(provider_base, f"Select in {provider or 'Source'}")
        action_select_source = menu.addAction(source_action_label)
        if provider_base not in {"maya", "blender", "unreal"}:
            action_select_source.setEnabled(False)
        action_reset_channels = menu.addAction("Reset Transform Channels to Defaults")
        action_reset_channels.setEnabled(provider_base == "maya")
        if "joint" in object_type or "bone" in object_type:
            menu.addAction("Context: joint/skeleton controls").setEnabled(False)
        elif "follicle" in object_type:
            menu.addAction("Context: follicle attachment controls").setEnabled(False)
        elif "nurbs" in object_type or "curve" in object_type:
            menu.addAction("Context: NURBS/curve controls").setEnabled(False)
        elif any(token in object_type for token in ("physics", "rigid", "collision", "collider", "body")):
            menu.addAction("Context: physics/collision controls").setEnabled(False)
        elif "mesh" in object_type:
            menu.addAction("Context: mesh/material controls").setEnabled(False)
        chosen = menu.exec_(button.mapToGlobal(button.rect().bottomLeft()))
        if chosen == action_focus:
            self.focus_selected_scene_element()
        elif chosen == action_visibility:
            self.toggle_selected_proxy_visibility()
        elif chosen == action_solo:
            self.show_only_selected_proxy()
        elif chosen == action_select_source:
            self.select_selected_proxy_in_source()
        elif chosen == action_reset_channels:
            self.reset_selected_dcc_channels_to_defaults()

    def reset_selected_dcc_channels_to_defaults(self) -> tuple[bool, str]:
        """Reset a selected source-owned transform through its DCC channel defaults."""
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return False, "No scene proxy is selected."
        provider = str(proxy.get("provider_id") or "").lower()
        native_id = str(proxy.get("native_id") or "")
        if dcc_provider_base_key(provider) != "maya" or not native_id:
            return False, "Channel reset currently requires a selected Maya object."
        candidates = self._loaded_mesh_native_ids_for_provider(provider)
        operation = lambda: self._execute_transform_and_resolve_affected_meshes(
            provider,
            native_id,
            lambda: self._reset_maya_transform_channels(provider, native_id),
            candidates,
        )
        self._queue_async_dcc_transform_commit(
            provider,
            operation,
            {
                "proxy": proxy,
                "native_id": native_id,
                "label": f"Reset Maya channels: {proxy.get('name') or native_id}",
            },
        )
        self._resolved_shaded_status = "Resetting Maya transform channels to their authored defaults…"
        self.update_viewport_status()
        return True, self._resolved_shaded_status

    def _reset_maya_transform_channels(self, provider: str, native_id: str) -> None:
        bridge = self._scene_snapshot_bridge(provider)
        code = (
            "import maya.cmds as cmds\n"
            f"node = {native_id!r}\n"
            "if not cmds.objExists(node):\n"
            "    raise RuntimeError('Object does not exist: ' + node)\n"
            "attrs = ('translateX','translateY','translateZ','rotateX','rotateY','rotateZ','scaleX','scaleY','scaleZ')\n"
            "changed = []\n"
            "cmds.undoInfo(openChunk=True, chunkName='Tech Connector Reset Channels')\n"
            "try:\n"
            "    for attr in attrs:\n"
            "        plug = node + '.' + attr\n"
            "        if not cmds.objExists(plug) or not cmds.getAttr(plug, settable=True):\n"
            "            continue\n"
            "        defaults = cmds.attributeQuery(attr, node=node, listDefault=True) or []\n"
            "        value = float(defaults[0]) if defaults else (1.0 if attr.startswith('scale') else 0.0)\n"
            "        cmds.setAttr(plug, value)\n"
            "        changed.append(attr)\n"
            "    cmds.select(node, replace=True)\n"
            "finally:\n"
            "    cmds.undoInfo(closeChunk=True)\n"
            "print('OK:' + ','.join(changed))"
        )
        ok, raw = bridge.execute(code, timeout=8.0)
        if not ok:
            raise RuntimeError(str(raw))

    def select_selected_proxy_in_source(self) -> tuple[bool, str]:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            return False, "No scene proxy is selected."
        provider = str(proxy.get("provider_id") or "").lower()
        native_id = str(proxy.get("native_id") or "")
        name = str(proxy.get("name") or native_id or "object")
        if not provider or not native_id:
            return False, "Selected proxy does not have a native target."
        provider_base = dcc_provider_base_key(provider)
        if provider_base in {"tech_connector", "tc_native_converted", "tc", "local", "native_fbx"}:
            self._resolved_shaded_status = f"Selected local TC object {name}"
            self.update_viewport_status()
            return True, self._resolved_shaded_status
        try:
            bridge = self._scene_snapshot_bridge(provider)
            if provider_base == "maya":
                code = (
                    "import maya.cmds as cmds\n"
                    f"node = {native_id!r}\n"
                    "if not cmds.objExists(node):\n"
                    "    raise RuntimeError('Object does not exist: ' + node)\n"
                    "cmds.select(node, replace=True)\n"
                    "print('OK')"
                )
                ok, raw = bridge.execute(code, timeout=5.0)
            elif provider_base == "blender":
                code = (
                    "import bpy\n"
                    f"name = {native_id!r}\n"
                    "obj = bpy.data.objects.get(name)\n"
                    "if obj is None:\n"
                    "    raise RuntimeError('Object does not exist: ' + name)\n"
                    "bpy.ops.object.select_all(action='DESELECT')\n"
                    "obj.select_set(True)\n"
                    "bpy.context.view_layer.objects.active = obj\n"
                    "print('OK')"
                )
                ok, raw = bridge.execute(code, timeout=5.0)
            elif provider_base == "unreal":
                response = bridge.execute_python(self._unreal_select_actor_code(native_id), timeout=8.0, reset_globals=True)
                ok = bool(response.get("ok"))
                raw = response.get("error") or response.get("stdout") or response.get("output") or response.get("result") or response.get("raw") or str(response)
            else:
                return False, f"Source selection is not implemented for {provider} yet."
            if not ok:
                raise RuntimeError(str(raw))
            self._resolved_shaded_status = f"Selected source object {provider}:{name}"
            self.update_viewport_status()
            return True, self._resolved_shaded_status
        except Exception as exc:
            self._resolved_shaded_status = f"Source select failed: {exc}"
            self.update_viewport_status()
            if self.isVisible():
                QMessageBox.warning(self, "Source Select Failed", str(exc))
            return False, str(exc)

    def bind_texture_to_selected_proxy(self, slot: str) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, SceneProxyInstance):
            if self.isVisible():
                QMessageBox.information(self, "No Proxy Selected", "Select a scene proxy instance before binding a texture.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            f"Bind {slot.replace('_', ' ').title()} Texture",
            "",
            "All Texture Sources (*.png *.jpg *.jpeg *.tga *.tif *.tiff *.exr *.bmp *.webp *.gif *.apng *.mp4 *.mov *.m4v *.webm *.mkv *.avi *.ogv);;Animated Images (*.gif *.apng);;Video Textures (*.mp4 *.mov *.m4v *.webm *.mkv *.avi *.ogv);;Still Images (*.png *.jpg *.jpeg *.tga *.tif *.tiff *.exr *.bmp *.webp);;All Files (*)",
            options=QFileDialog.DontUseNativeDialog,
        )
        if not path:
            return
        proxy.bind_texture_file(slot, path)
        source_type = proxy.materials[0].texture_sources.get(slot, {}).get("source_type", "image") if proxy.materials else "image"
        self._resolved_shaded_status = f"Bound {source_type.replace('_', ' ')} {slot} texture to {proxy.provider_id}:{proxy.name}"
        self.update_instance_details_panel()
        self.update_viewport_status()
        if getattr(self, "scene_outliner", None) is not None:
            self.refresh_scene_outliner()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def edit_selected_proxy_media_playback(self) -> None:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, SceneProxyInstance) or not proxy.materials:
            if self.isVisible():
                QMessageBox.information(self, "No Media Texture", "Select a proxy with an animated image, sequence, or video texture first.")
            return
        sources = dict(proxy.materials[0].texture_sources or {})
        animated_slots = [
            slot for slot, source in sources.items()
            if str(source.get("source_type") or "image") != "image"
        ]
        if not animated_slots:
            if self.isVisible():
                QMessageBox.information(self, "No Media Texture", "This material only has still-image textures. Bind a GIF, APNG, sequence, or video first.")
            return
        slot, accepted = QInputDialog.getItem(
            self, "Media Texture Playback", "Texture slot", animated_slots, 0, False,
        )
        if not accepted:
            return
        source = sources[str(slot)]
        playback = dict(source.get("playback") or source)
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{str(slot).replace('_', ' ').title()} Playback")
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        autoplay = QCheckBox("Start automatically")
        autoplay.setChecked(bool(playback.get("autoplay", True)))
        loop = QCheckBox("Loop")
        loop.setChecked(bool(playback.get("loop", True)))
        rate = QDoubleSpinBox()
        rate.setRange(0.05, 8.0)
        rate.setDecimals(2)
        rate.setSingleStep(0.05)
        rate.setValue(float(playback.get("playback_rate", 1.0)))
        start = QDoubleSpinBox()
        start.setRange(0.0, 86400.0)
        start.setDecimals(3)
        start.setValue(float(playback.get("start_time_seconds", 0.0)))
        end = QDoubleSpinBox()
        end.setRange(0.0, 86400.0)
        end.setDecimals(3)
        end.setSpecialValueText("Media end")
        end.setValue(float(playback.get("end_time_seconds") or 0.0))
        synchronization = QComboBox()
        synchronization.addItem("Timeline locked (deterministic)", "timeline")
        synchronization.addItem("Real time", "realtime")
        synchronization.addItem("Manual", "manual")
        selected_sync = synchronization.findData(str(playback.get("synchronization") or "timeline"))
        synchronization.setCurrentIndex(max(0, selected_sync))
        form.addRow("Playback", autoplay)
        form.addRow("Repeat", loop)
        form.addRow("Speed", rate)
        form.addRow("Start (seconds)", start)
        form.addRow("End (seconds)", end)
        form.addRow("Clock", synchronization)
        layout.addLayout(form)
        hint = QLabel("Timeline locked is recommended for scrubbing, rendering, and export. Real time is useful for live screens and signage.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        controls = {
            "autoplay": autoplay.isChecked(), "loop": loop.isChecked(),
            "playback_rate": rate.value(), "start_time_seconds": start.value(),
            "synchronization": synchronization.currentData(),
        }
        if end.value() > start.value():
            controls["end_time_seconds"] = end.value()
        else:
            controls["end_time_seconds"] = None
        proxy.configure_texture_playback(str(slot), **controls)
        self.sync_gpu_viewport()
        self.update_instance_details_panel()
        self._resolved_shaded_status = f"Updated {slot} media playback for {proxy.name}"
        self.update_viewport_status()

    def apply_selected_proxy_procedural_shader_preset(self) -> None:
        from tech_connector.game_engine.rendering.procedural_shader_service import (
            procedural_shader_presets,
            validate_procedural_shader_graph,
        )

        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, SceneProxyInstance) or not proxy.materials:
            if self.isVisible():
                QMessageBox.information(self, "No Material Selected", "Select a scene proxy with a material first.")
            return
        presets = procedural_shader_presets()
        labels = {str(graph["name"]): key for key, graph in presets.items()}
        selected, accepted = QInputDialog.getItem(
            self, "Procedural Shader", "Start from a preset", list(labels), 0, False,
        )
        if not accepted:
            return
        graph = copy.deepcopy(presets[labels[str(selected)]])
        validation = validate_procedural_shader_graph(graph)
        if not validation["valid"]:
            QMessageBox.warning(self, "Shader Validation Failed", "\n".join(validation["errors"]))
            return
        material = proxy.materials[0]
        material.procedural_shader = graph
        material.approximation = "procedural_shader_gpu"
        proxy.sync_state = "dirty"
        self.sync_gpu_viewport()
        self.update_instance_details_panel()
        detail = f"cost {validation['estimated_cost']}"
        if validation["warnings"]:
            detail += f" | {validation['warnings'][0]}"
        self._resolved_shaded_status = f"Applied {selected} to {proxy.name} ({detail})"
        self.update_viewport_status()
