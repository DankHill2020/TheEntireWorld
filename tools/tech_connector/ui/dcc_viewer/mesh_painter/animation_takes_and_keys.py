"""Preview poses, blend animation and set keys on a take."""

from __future__ import annotations

import logging
from typing import Any
from PySide6.QtWidgets import QInputDialog, QMessageBox
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SceneProxyInstance
from tech_connector.ui.dcc_viewer.mesh_painter.geometry import dcc_provider_base_key

LOGGER = logging.getLogger("tech_connector.ui.dcc_viewer.mesh_painter.viewport_mixin_01")


class AnimationTakesAndKeys:
    """Preview poses, blend animation and set keys on a take."""

    def prompt_create_animation_take(self) -> None:
        name, ok = QInputDialog.getText(self, "Create Animation Take", "Take name:", text="Take 001")
        if not ok or not str(name).strip():
            return
        try:
            result = self.execute_adaptive_scene_command(
                "animation.create_take",
                {
                    "name": str(name).strip(),
                    "start_frame": int(getattr(self, "_dcc_timeline_frame_start", 1)),
                    "end_frame": int(getattr(self, "_dcc_timeline_frame_end", 120)),
                    "force_local": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or "Animation take created.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Create Animation Take Failed", str(exc))

    def preview_selected_assisted_pose(self) -> None:
        selected = self.selected_local_rig_node_ids()
        if not selected:
            QMessageBox.information(
                self, "Assisted Pose", "Select one or more native rig controls to pin first.",
            )
            return
        pins = []
        chains = []
        graph = self.editable_rig_graph
        for node_id in selected:
            node = graph.nodes.get(node_id) or {}
            position = list((node.get("attributes") or {}).get("translate") or (0.0, 0.0, 0.0))[:3]
            is_contact = any(token in node_id.casefold() for token in ("foot", "ankle", "toe", "hoof", "paw"))
            pins.append({
                "control_id": node_id, "target": position,
                "contact": is_contact, "ground_height": 0.0,
            })
            joint_id = str(node.get("dag_parent_id") or "")
            joint = graph.nodes.get(joint_id) or {}
            root_id = str(joint.get("dag_parent_id") or "")
            if joint_id and root_id in graph.nodes:
                chains.append({
                    "chain_id": node_id, "root": root_id, "joint": joint_id,
                    "end": node_id, "pole": [0.0, 0.0, 1.0], "maximum_stretch": 1.05,
                })
        pelvis = next((node_id for node_id in graph.nodes if any(
            token in node_id.casefold() for token in ("pelvis", "hips", "root_ctrl")
        )), "")
        try:
            result = self.execute_adaptive_scene_command(
                "animation.assist_preview",
                {"pins": pins, "chains": chains, "pelvis_control": pelvis, "force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Assisted pose preview ready.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Assisted Pose Preview Failed", str(exc))

    def apply_assisted_pose_preview(self) -> None:
        try:
            result = self.execute_adaptive_scene_command(
                "animation.assist_apply", {"force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Assisted pose applied.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Apply Assisted Pose Failed", str(exc))

    def undo_last_assisted_pose(self) -> None:
        try:
            result = self.execute_adaptive_scene_command(
                "animation.assist_undo", {"force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Assisted pose undone.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Undo Assisted Pose Failed", str(exc))

    def _sample_active_animation_take_pose(self, frame: int) -> dict[str, list[float]]:
        from tech_connector.game_engine.authoring.tc_animation_take_service import evaluate_curve

        take_id = str(getattr(self, "active_animation_take_id", "") or "")
        if take_id not in self.editable_rig_graph.animation:
            raise ValueError("Create or select an animation take first.")
        pose = {}
        for node_id, node in self.editable_rig_graph.nodes.items():
            base = list((node.get("attributes") or {}).get("translate") or (0.0, 0.0, 0.0))[:3]
            if len(base) != 3:
                base = [0.0, 0.0, 0.0]
            for index, axis in enumerate("XYZ"):
                sampled = evaluate_curve(
                    self.editable_rig_graph, take_id, str(node_id), f"translate{axis}", float(frame),
                )
                if sampled is not None:
                    base[index] = float(sampled)
            pose[str(node_id)] = [float(value) for value in base]
        return pose

    def _active_take_training_examples(self) -> tuple[list[dict[str, list[float]]], list[int]]:
        take_id = str(getattr(self, "active_animation_take_id", "") or "")
        take = self.editable_rig_graph.animation.get(take_id)
        if not isinstance(take, dict):
            raise ValueError("Create or select an animation take first.")
        frames = sorted({
            int(key.get("frame", 0))
            for layer in (take.get("layers") or {}).values()
            for curve in (layer.get("curves") or {}).values()
            for key in curve.get("keys") or ()
        })
        if len(frames) < 2:
            raise ValueError("The current take needs keys on at least two frames before it can teach the assistant.")
        return [self._sample_active_animation_take_pose(frame) for frame in frames], frames

    def learn_animation_assistant_from_take(self) -> None:
        try:
            examples, frames = self._active_take_training_examples()
            result = self.execute_adaptive_scene_command(
                "animation.learn_model",
                {
                    "pose_examples": examples, "motion_examples": [examples],
                    "style": str((self.editable_rig_graph.animation.get(self.active_animation_take_id) or {}).get("name") or "current_take"),
                    "force_local": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or f"Learned frames {frames[0]}–{frames[-1]}.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Learn Animation Failed", str(exc))

    def preview_learned_pose_from_selected(self) -> None:
        selected = self.selected_local_rig_node_ids()
        if not selected:
            QMessageBox.information(self, "Learned Pose", "Select the controls that should guide the pose.")
            return
        pose = self._sample_active_animation_take_pose(int(getattr(self, "_current_dcc_frame", 1)))
        targets = {control: pose[control] for control in selected if control in pose}
        locked_contacts = [
            control for control in pose
            if control not in selected and any(token in control.casefold() for token in ("foot", "ankle", "toe", "hoof", "paw"))
        ]
        try:
            result = self.execute_adaptive_scene_command(
                "animation.learned_pose_preview",
                {
                    "sparse_targets": targets, "locked_controls": locked_contacts,
                    "strength": 0.8, "force_local": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or "Learned pose preview ready.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Learned Pose Failed", str(exc))

    def preview_ai_inbetweens(self) -> None:
        start = int(getattr(self, "_current_dcc_frame", 1))
        end, ok = QInputDialog.getInt(
            self, "AI Inbetweening", "End frame:", start + 12, start + 1, start + 240,
        )
        if not ok:
            return
        try:
            start_pose = self._sample_active_animation_take_pose(start)
            end_pose = self._sample_active_animation_take_pose(end)
            self._animation_inbetween_endpoint_poses = (start_pose, end_pose, start)
            result = self.execute_adaptive_scene_command(
                "animation.inbetween_preview",
                {
                    "start_pose": start_pose, "end_pose": end_pose,
                    "frame_count": end - start + 1, "force_local": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or "AI inbetween preview ready.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "AI Inbetween Preview Failed", str(exc))

    def apply_ai_inbetweens(self) -> None:
        endpoints = getattr(self, "_animation_inbetween_endpoint_poses", None)
        if not isinstance(endpoints, tuple) or len(endpoints) != 3:
            QMessageBox.information(self, "AI Inbetweening", "Preview an inbetween range before applying it.")
            return
        start_pose, end_pose, start_frame = endpoints
        try:
            result = self.execute_adaptive_scene_command(
                "animation.inbetween_apply",
                {
                    "start_frame": start_frame, "current_start_pose": start_pose,
                    "current_end_pose": end_pose, "force_local": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or "AI inbetweens applied.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Apply AI Inbetweens Failed", str(exc))

    def _sample_active_animation_take_rotations(self, frame: int) -> dict[str, list[float]]:
        from tech_connector.game_engine.authoring.tc_animation_take_service import evaluate_curve
        take_id = str(getattr(self, "active_animation_take_id", "") or "")
        rotations = {}
        for node_id, node in self.editable_rig_graph.nodes.items():
            attributes = dict(node.get("attributes") or {})
            base = list(attributes.get("rotation_quaternion") or attributes.get("rotationQuaternion") or (0.0, 0.0, 0.0, 1.0))[:4]
            if len(base) != 4: base = [0.0, 0.0, 0.0, 1.0]
            for index, axis in enumerate("XYZW"):
                sampled = evaluate_curve(self.editable_rig_graph, take_id, str(node_id), f"rotationQuaternion{axis}", float(frame))
                if sampled is not None: base[index] = float(sampled)
            rotations[str(node_id)] = [float(value) for value in base]
        return rotations

    def learn_temporal_animation_from_take(self) -> None:
        try:
            poses, frames = self._active_take_training_examples()
            take = self.editable_rig_graph.animation.get(self.active_animation_take_id) or {}
            style = str(take.get("name") or "current_take")
            examples = [
                {"source_id": f"{style}_{frame}", "pose": pose,
                 "rotations": self._sample_active_animation_take_rotations(frame),
                 "style": {style: 1.0},
                 "contacts": [key for key in pose if any(token in key.casefold() for token in ("foot", "ankle", "toe", "hoof", "paw"))]}
                for pose, frame in zip(poses, frames)
            ]
            result = self.execute_adaptive_scene_command("animation.train_temporal_model", {"examples": examples, "force_local": True})
            self._resolved_shaded_status = str(result.get("message") or "Temporal animation model learned.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Learn Temporal Animation Failed", str(exc))

    def preview_temporal_pose_from_selected(self) -> None:
        selected = self.selected_local_rig_node_ids()
        if not selected:
            QMessageBox.information(self, "Temporal Pose", "Select the controls that should guide the temporal pose."); return
        frame = int(getattr(self, "_current_dcc_frame", 1))
        pose = self._sample_active_animation_take_pose(frame); rotations = self._sample_active_animation_take_rotations(frame)
        try:
            result = self.execute_adaptive_scene_command("animation.temporal_pose_preview", {
                "sparse_targets": {key: pose[key] for key in selected if key in pose},
                "base_rotations": rotations, "rotation_targets": {key: rotations[key] for key in selected if key in rotations},
                "environment_colliders": [{"type": "plane", "height": 0.0}], "force_local": True,
            })
            self._resolved_shaded_status = str(result.get("message") or "Temporal pose preview ready."); self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Temporal Pose Preview Failed", str(exc))

    def preview_temporal_inbetweens(self) -> None:
        start = int(getattr(self, "_current_dcc_frame", 1))
        end, ok = QInputDialog.getInt(self, "Temporal Inbetweening", "End frame:", start + 12, start + 1, start + 480)
        if not ok: return
        try:
            start_pose, end_pose = self._sample_active_animation_take_pose(start), self._sample_active_animation_take_pose(end)
            self._animation_temporal_endpoint_poses = (start_pose, end_pose, start)
            result = self.execute_adaptive_scene_command("animation.temporal_inbetween_preview", {
                "start_pose": start_pose, "end_pose": end_pose,
                "start_rotations": self._sample_active_animation_take_rotations(start),
                "end_rotations": self._sample_active_animation_take_rotations(end),
                "frame_count": end - start + 1, "force_local": True,
            })
            self._resolved_shaded_status = str(result.get("message") or "Temporal inbetween preview ready."); self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Temporal Inbetween Preview Failed", str(exc))

    def apply_temporal_inbetweens(self) -> None:
        endpoints = getattr(self, "_animation_temporal_endpoint_poses", None)
        if not isinstance(endpoints, tuple) or len(endpoints) != 3:
            QMessageBox.information(self, "Temporal Inbetweening", "Preview a temporal range before applying it."); return
        start_pose, end_pose, start_frame = endpoints
        try:
            result = self.execute_adaptive_scene_command("animation.temporal_inbetween_apply", {
                "start_frame": start_frame, "current_start_pose": start_pose, "current_end_pose": end_pose, "force_local": True,
            })
            self._resolved_shaded_status = str(result.get("message") or "Temporal inbetweens applied."); self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Apply Temporal Inbetweens Failed", str(exc))

    def _load_auto_key_enabled(self) -> bool:
        try:
            from tech_connector.services.settings_service import load_settings

            return bool(load_settings().get("scene_viewer_auto_key_enabled", False))
        except Exception:
            return False

    def set_auto_key_enabled(self, enabled: bool) -> None:
        self.auto_key_enabled = bool(enabled)
        try:
            from tech_connector.services.settings_service import load_settings, save_settings

            settings = load_settings()
            settings["scene_viewer_auto_key_enabled"] = self.auto_key_enabled
            save_settings(settings)
        except Exception:
            LOGGER.warning("Could not persist the Auto Key preference.", exc_info=True)
        action = getattr(self, "auto_key_action", None)
        if action is not None and action.isChecked() != self.auto_key_enabled:
            action.blockSignals(True)
            action.setChecked(self.auto_key_enabled)
            action.blockSignals(False)
        self._resolved_shaded_status = f"Auto Key {'enabled' if self.auto_key_enabled else 'disabled'}."
        if getattr(self, "viewport_status_label", None) is not None:
            self.update_viewport_status()

    def auto_key_committed_transform(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
        channel_group: str,
    ) -> tuple[bool, str]:
        if not self.auto_key_enabled:
            return False, "Auto Key is disabled."
        provider = str(proxy.get("provider_id") or "")
        native_id = str(proxy.get("native_id") or "")
        frame = int(getattr(self, "_current_dcc_frame", 1))
        group = str(channel_group or "translate").strip().lower()
        if group == "translation":
            group = "translate"
        try:
            node_id = native_id if native_id in self.editable_rig_graph.nodes else ""
            selected_rig_node = str(getattr(self, "_selected_rig_node_id", "") or "")
            if not node_id and selected_rig_node in self.editable_rig_graph.nodes:
                node_id = selected_rig_node
            if node_id and dcc_provider_base_key(provider) in {"native_fbx", "tech_connector", "tc", "local"}:
                return self._auto_key_local_node(proxy, node_id, group, frame)
            return self._auto_key_bridge_target(provider, native_id, group, frame)
        except Exception as exc:
            self._resolved_shaded_status = f"Transform committed; Auto Key failed: {exc}"
            self.update_viewport_status()
            return False, str(exc)

    def _auto_key_local_node(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
        node_id: str,
        channel_group: str,
        frame: int,
    ) -> tuple[bool, str]:
        from tech_connector.game_engine.authoring.tc_animation_take_service import create_take, set_keyframe

        take_id = str(self.active_animation_take_id or "")
        if take_id not in self.editable_rig_graph.animation:
            take_id = create_take(
                self.editable_rig_graph,
                "Take 001",
                start_frame=int(getattr(self, "_dcc_timeline_frame_start", 1)),
                end_frame=int(getattr(self, "_dcc_timeline_frame_end", 120)),
            )
            self.active_animation_take_id = take_id
        transform = dict(proxy.get("local_transform") or proxy.get("source_transform") or {})
        source_key = {"translate": "translation", "rotate": "rotation", "scale": "scale"}[channel_group]
        default = (1.0, 1.0, 1.0) if channel_group == "scale" else (0.0, 0.0, 0.0)
        values = transform.get(source_key, default)
        if not isinstance(values, (list, tuple)) or len(values) < 3:
            values = default
        take = self.editable_rig_graph.animation[take_id]
        layer = str(take.get("active_layer") or "BaseAnimation")
        for axis, value in zip("XYZ", values[:3]):
            set_keyframe(
                self.editable_rig_graph,
                take_id,
                node_id,
                channel_group + axis,
                frame,
                float(value),
                layer=layer,
                interpolation="auto",
            )
        self.refresh_scene_outliner()
        message = f"Auto Key: {node_id}.{channel_group} on frame {frame}."
        self._resolved_shaded_status = message
        self.update_viewport_status()
        return True, message

    def _auto_key_bridge_target(
        self,
        provider: str,
        native_id: str,
        channel_group: str,
        frame: int,
    ) -> tuple[bool, str]:
        provider_base = dcc_provider_base_key(provider)
        if not native_id:
            raise ValueError("The selected bridge target has no native ID.")
        if provider_base == "maya":
            groups = ("translate", "rotate", "scale") if channel_group == "all" else (channel_group,)
            attributes = [group + axis for group in groups for axis in "XYZ"]
            code = (
                "import maya.cmds as cmds\n"
                f"target = {native_id!r}\n"
                "if not cmds.objExists(target):\n"
                "    raise RuntimeError('Object does not exist: ' + target)\n"
                f"cmds.setKeyframe(target, attribute={attributes!r}, time={int(frame)})\n"
            )
        elif provider_base == "blender":
            data_paths = ("location", "rotation_euler", "scale") if channel_group == "all" else (
                {"translate": "location", "rotate": "rotation_euler", "scale": "scale"}[channel_group],
            )
            code = (
                "import bpy\n"
                f"target = bpy.data.objects.get({native_id!r})\n"
                "if target is None:\n"
                f"    raise RuntimeError('Object does not exist: ' + {native_id!r})\n"
                f"for data_path in {data_paths!r}:\n"
                f"    target.keyframe_insert(data_path=data_path, frame={int(frame)}, group='Tech Connector')\n"
            )
        elif provider_base == "motionbuilder":
            properties = ("Translation", "Rotation", "Scaling") if channel_group == "all" else (
                {"translate": "Translation", "rotate": "Rotation", "scale": "Scaling"}[channel_group],
            )
            code = (
                "from pyfbsdk import FBFindModelByLabelName, FBTime\n"
                f"target = FBFindModelByLabelName({native_id!r})\n"
                "if target is None:\n"
                f"    raise RuntimeError('Model does not exist: ' + {native_id!r})\n"
                f"time = FBTime(0, 0, 0, {int(frame)})\n"
                f"for property_name in {properties!r}:\n"
                "    prop = getattr(target, property_name)\n"
                "    prop.SetAnimated(True)\n"
                "    node = prop.GetAnimationNode()\n"
                "    for child in node.Nodes:\n"
                "        child.FCurve.KeyAdd(time, child.ReadData()[0])\n"
            )
        else:
            raise ValueError(f"Auto Key is not implemented for {provider_base.title()} bridge targets yet.")
        ok, response = self._scene_snapshot_bridge(provider).execute(code, timeout=5.0)
        if not ok:
            raise RuntimeError(str(response))
        label = "Key" if channel_group == "all" else "Auto Key"
        message = f"{label}: {provider_base}:{native_id}.{channel_group} on frame {frame}."
        self._resolved_shaded_status = message
        self.update_viewport_status()
        return True, message

    def prompt_add_animation_layer(self) -> None:
        name, ok = QInputDialog.getText(self, "Add Animation Layer", "Layer name:", text="Polish")
        if not ok or not str(name).strip():
            return
        try:
            result = self.execute_adaptive_scene_command(
                "animation.add_layer",
                {"name": str(name).strip(), "take_id": self.active_animation_take_id, "force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Animation layer created.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Add Animation Layer Failed", str(exc))

    def key_selected_scene_element(self) -> None:
        """Key the selected rig control or DCC object's transform on the current frame."""
        if self.selected_local_rig_node_ids():
            self.key_selected_rig_controls()
            return
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not isinstance(proxy, (dict, SceneProxyInstance)):
            self._resolved_shaded_status = "Select a scene object or rig control before setting a key."
            self.update_viewport_status()
            return
        provider = str(proxy.get("provider_id") or "")
        native_id = str(proxy.get("native_id") or "")
        frame = int(getattr(self, "_current_dcc_frame", 1))
        try:
            if dcc_provider_base_key(provider) in {"native_fbx", "tech_connector", "tc", "local"}:
                node_id = native_id if native_id in self.editable_rig_graph.nodes else str(
                    getattr(self, "_selected_rig_node_id", "") or ""
                )
                if node_id not in self.editable_rig_graph.nodes:
                    raise ValueError("This local object has no keyable rig control.")
                for group in ("translate", "rotate", "scale"):
                    ok, message = self._auto_key_local_node(proxy, node_id, group, frame)
                    if not ok:
                        raise RuntimeError(message)
                self._resolved_shaded_status = f"Key: {node_id} transform on frame {frame}."
            else:
                self._auto_key_bridge_target(provider, native_id, "all", frame)
        except Exception as exc:
            self._resolved_shaded_status = f"Keying failed: {exc}"
        self.update_viewport_status()

    def key_selected_rig_controls(self) -> None:
        try:
            selected = self.selected_local_rig_node_ids()
            if not selected:
                raise ValueError("Select one or more local joints or controls before keying.")
            result = self.execute_adaptive_scene_command(
                "animation.set_keyframe",
                {
                    "node_ids": selected,
                    "frame": int(getattr(self, "_current_dcc_frame", 1)),
                    "take_id": self.active_animation_take_id,
                    "force_local": True,
                },
            )
            self._resolved_shaded_status = str(result.get("message") or "Keyframes set.")
            self.update_viewport_status()
        except Exception as exc:
            self._resolved_shaded_status = f"Keying failed: {exc}"
            self.update_viewport_status()
