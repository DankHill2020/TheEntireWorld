"""Choose and paint a skin or deformer and apply secondary motion."""

from __future__ import annotations

import copy
from typing import Any


class DeformationPainting:
    """Choose and paint a skin or deformer and apply secondary motion."""

    def deformation_weight_map(self, key: str):
        from tech_connector.game_engine.deformation import DeformationWeightMap

        maps = getattr(self, "deformation_weight_maps", None)
        if maps is None:
            self.deformation_weight_maps = {}
            maps = self.deformation_weight_maps
        vertex_count = len(getattr(self.mesh, "vertices", ()) or ())
        result = maps.get(str(key))
        if result is None or len(result.values) != vertex_count:
            default = 1.0 if str(key) in {"skin_output", "cloth_skin_simulation"} else 0.0
            result = DeformationWeightMap.create(str(key), vertex_count, default_value=default)
            maps[str(key)] = result
        if str(key) == "emission_source":
            result.semantics = "mesh_emission_density"
        elif str(key) == "cloth_skin_simulation":
            result.semantics = "cloth_skin_to_simulation_influence"
        elif str(key) == "cloth_animation_drive":
            result.semantics = "cloth_animation_drive"
        elif str(key) == "cloth_max_distance":
            result.semantics = "cloth_max_distance_normalized"
        return result

    def _sync_deformation_weight_map_contract(self, key: str, influence_map: Any) -> None:
        from tech_connector.game_engine.deformation import attach_deformation_map

        prefix, separator, source_id = str(key).partition(":")
        if str(key) == "emission_source":
            world = getattr(self, "simulation_world", None)
            topology, _colors, _proxies = self._canonical_mesh_topology()
            for emitter in getattr(world, "emitters", ()) or ():
                if len(emitter.vertices) == len(topology.vertices):
                    emitter.set_source_weights(
                        influence_map.values,
                        name=influence_map.name,
                        revision=influence_map.revision,
                    )
            if world is not None:
                self.simulation_initial_world = copy.deepcopy(world)
            return
        cloth_map_names = {
            "cloth_skin_simulation": "skin_simulation",
            "cloth_animation_drive": "animation_drive",
            "cloth_max_distance": "max_distance",
        }
        if str(key) in cloth_map_names:
            world = getattr(self, "simulation_world", None)
            if world is not None:
                from tech_connector.game_engine.runtime.tc_cloth_authoring_service import (
                    apply_cloth_property_maps,
                )

                authored = dict((getattr(world, "cloth_settings", {}) or {}).get("property_maps") or {})
                authored[cloth_map_names[str(key)]] = list(influence_map.values)
                apply_cloth_property_maps(world, authored)
                self.simulation_initial_world = copy.deepcopy(world)
            return
        if prefix in {"skin", "deformer"} and separator and source_id:
            attach_deformation_map(self.editable_rig_graph, source_id, influence_map)
            return
        if prefix == "jiggle" and separator and source_id:
            for deformer in self.editable_rig_graph.deformers.values():
                settings = deformer.get("settings") if isinstance(deformer.get("settings"), dict) else {}
                if str(deformer.get("type") or "") == "jiggle" and str(settings.get("source_id") or "") == source_id:
                    settings["influence_map"] = influence_map.to_dict()
        if prefix == "flesh" and separator and source_id:
            for deformer in self.editable_rig_graph.deformers.values():
                settings = deformer.get("settings") if isinstance(deformer.get("settings"), dict) else {}
                if str(deformer.get("type") or "") == "flesh" and str(settings.get("source_id") or "") == source_id:
                    settings["influence_map"] = influence_map.to_dict()
        if prefix == "secondary" and separator and source_id:
            for skin_id, skin in self.editable_rig_graph.skins.items():
                for preset in skin.get("secondary_motion_presets") or []:
                    preset_key = f"{skin_id}:{preset.get('preset_id', '')}"
                    if preset_key != source_id:
                        continue
                    for deformer_id in preset.get("deformer_ids") or []:
                        deformer = self.editable_rig_graph.deformers.get(str(deformer_id)) or {}
                        settings = deformer.get("settings") if isinstance(deformer.get("settings"), dict) else {}
                        settings["influence_map"] = influence_map.to_dict()

    def _selected_skin_or_deformer(self) -> tuple[str, str, str]:
        item = self.scene_outliner.currentItem() if getattr(self, "scene_outliner", None) is not None else None
        data = self._scene_outliner_item_data(item)
        kind = str(data.get("kind") or "")
        if kind == "rig_skin":
            source_id = str(data.get("skin_id") or "")
            source = self.editable_rig_graph.skins.get(source_id) or {}
            return source_id, "skin", str(source.get("mesh_id") or getattr(self.mesh, "name", "mesh"))
        if kind == "rig_deformer":
            source_id = str(data.get("deformer_id") or "")
            source = self.editable_rig_graph.deformers.get(source_id) or {}
            return source_id, "deformer", str(source.get("mesh_id") or getattr(self.mesh, "name", "mesh"))
        raise ValueError("Select a skin or deformer in the Scene Outliner first.")

    def _select_deformation_paint_target(self, key: str, label: str) -> None:
        index = self.paint_target_combo.findData(key)
        if index < 0:
            self.paint_target_combo.addItem(label, key)
            index = self.paint_target_combo.count() - 1
        self.paint_target_combo.setCurrentIndex(index)
        self.gizmo_mode_combo.setCurrentText("Paint (P)")

    def paint_selected_deformer_influence(self) -> None:
        try:
            from tech_connector.game_engine.deformation import attach_deformation_map

            source_id, source_kind, _mesh_id = self._selected_skin_or_deformer()
            key = f"{source_kind}:{source_id}"
            influence_map = self.deformation_weight_map(key)
            self.push_rig_undo_state(f"Attach paint map to {source_id}")
            attach_deformation_map(self.editable_rig_graph, source_id, influence_map)
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} Influence")
            self._resolved_shaded_status = f"Painting {source_kind} influence for {source_id}. Hold Ctrl to erase."
        except Exception as exc:
            self._resolved_shaded_status = f"Deformer map unavailable: {exc}"
        self.update_viewport_status()

    def add_jiggle_to_selected_deformer(self) -> None:
        try:
            from tech_connector.game_engine.deformation import attach_jiggle_deformer

            source_id, _source_kind, mesh_id = self._selected_skin_or_deformer()
            key = f"jiggle:{source_id}"
            influence_map = self.deformation_weight_map(key)
            self.push_rig_undo_state(f"Add jiggle after {source_id}")
            jiggle_id = attach_jiggle_deformer(
                self.editable_rig_graph,
                source_id,
                mesh_id,
                influence_map,
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} Jiggle")
            self.refresh_scene_outliner()
            self._resolved_shaded_status = f"Added jiggle after {source_id}. Paint green where secondary motion should follow."
        except Exception as exc:
            self._resolved_shaded_status = f"Jiggle unavailable: {exc}"
        self.update_viewport_status()

    def enable_fleshy_selected_skin(self) -> None:
        try:
            from tech_connector.game_engine.deformation import attach_flesh_deformer

            source_id, source_kind, mesh_id = self._selected_skin_or_deformer()
            if source_kind != "skin":
                raise ValueError("Fleshy mode must start from a skin cluster so canonical weights remain portable.")
            key = f"flesh:{source_id}"
            influence_map = self.deformation_weight_map(key)
            self.push_rig_undo_state(f"Enable fleshy collision on {source_id}")
            flesh_id = attach_flesh_deformer(
                self.editable_rig_graph, source_id, mesh_id, influence_map
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} Flesh")
            self.refresh_scene_outliner()
            self._resolved_shaded_status = (
                f"Fleshy collision enabled after {source_id} as {flesh_id}. "
                "Canonical skin weights remain unchanged for export; paint green where tissue should respond."
            )
        except Exception as exc:
            self._resolved_shaded_status = f"Fleshy skin unavailable: {exc}"
        self.update_viewport_status()

    def add_muscle_to_selected_skin(self) -> None:
        try:
            from tech_connector.game_engine.deformation import attach_muscle_deformer

            source_id, source_kind, mesh_id = self._selected_skin_or_deformer()
            if source_kind != "skin":
                raise ValueError("Muscle tissue must start from a skin cluster so canonical weights remain portable.")
            key = f"muscle:{source_id}"
            activation_map = self.deformation_weight_map(key)
            self.push_rig_undo_state(f"Add muscle tissue to {source_id}")
            muscle_id = attach_muscle_deformer(
                self.editable_rig_graph, source_id, mesh_id, activation_map,
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} Muscle")
            self.refresh_scene_outliner()
            self._resolved_shaded_status = (
                f"Muscle tissue added as {muscle_id}. Paint activation, then drive activation or pose values live; "
                "canonical skin weights remain unchanged for export."
            )
        except Exception as exc:
            self._resolved_shaded_status = f"Muscle tissue unavailable: {exc}"
        self.update_viewport_status()

    def add_secondary_motion_preset_to_selected_skin(self, preset_id: str) -> None:
        try:
            from tech_connector.game_engine.deformation import (
                attach_secondary_motion_preset,
                secondary_motion_preset,
            )

            source_id, source_kind, mesh_id = self._selected_skin_or_deformer()
            if source_kind != "skin":
                raise ValueError("Secondary-motion presets start from a skin cluster to preserve portable weights.")
            preset = secondary_motion_preset(preset_id)
            key = f"secondary:{source_id}:{preset.preset_id}"
            influence_map = self.deformation_weight_map(key)
            self.push_rig_undo_state(f"Add {preset.label} to {source_id}")
            deformer_ids = attach_secondary_motion_preset(
                self.editable_rig_graph, source_id, mesh_id, influence_map, preset.preset_id
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} {preset.label}")
            self.refresh_scene_outliner()
            self._resolved_shaded_status = (
                f"Added {preset.label} ({', '.join(deformer_ids)}). Paint its shared response region; "
                "all physical properties remain editable and canonical skin weights stay export-safe."
            )
        except Exception as exc:
            self._resolved_shaded_status = f"Secondary-motion preset unavailable: {exc}"
        self.update_viewport_status()
