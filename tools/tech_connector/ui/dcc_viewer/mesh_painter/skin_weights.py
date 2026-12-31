"""Bind skin, paint weights and move weight files in and out of the viewport."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from PySide6.QtCore import QThread, Slot
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
from tech_connector.ui.dcc_viewer.mesh_painter.workers import SkinWeightFileWorker
from .workers import WHOLE_PICTURE_VIEWER_NAME


class SkinWeights:
    """Bind skin, paint weights and move weight files in and out of the viewport."""

    def _execute_tc_skinning_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        if command in {"skinning.export_weights", "skinning.import_weights"}:
            return self._execute_tc_skin_weight_file_command(command, payload)
        from tech_connector.game_engine.deformation.skinning_tool_service import (
            add_skin_influence,
            apply_skin_cluster_to_rig_graph,
            auto_skin_cluster,
            bind_skin,
            copy_skin_weights,
            influences_from_rig_graph,
            mirror_skin_weights,
            normalize_skin_cluster,
            paint_skin_weight,
            prune_skin_cluster,
            remove_skin_influence,
            SkinningOperationResult,
            skin_cluster_from_rig_graph,
            skin_cluster_summary,
            smooth_skin_weights,
            transfer_skin_weights,
        )

        topology, _colors, _proxies = self._canonical_mesh_topology()
        mesh_id = str(payload.get("mesh_id") or getattr(self.mesh, "name", "mesh"))
        skin_id = str(payload.get("skin_id") or "")
        if not skin_id and command not in {"skinning.bind_skin", "skinning.auto_skin"}:
            skin_id, source_kind, mesh_id = self._selected_skin_or_deformer()
            if source_kind != "skin":
                raise ValueError("Select a skin in the Scene Outliner first.")

        if command in {"skinning.bind_skin", "skinning.auto_skin"}:
            joint_ids = [str(value) for value in payload.get("influences") or self.editable_rig_graph.joints]
            if str(payload.get("bind_method") or "") == "current":
                if not skin_id:
                    candidates = [
                        key for key, value in self.editable_rig_graph.skins.items()
                        if str(value.get("mesh_id") or "") == mesh_id
                    ]
                    skin_id = candidates[0] if candidates else ""
                if not skin_id:
                    raise ValueError("No existing skin weights are attached to this mesh.")
                cluster = skin_cluster_from_rig_graph(self.editable_rig_graph, skin_id)
                return {"skin_id": skin_id, "summary": skin_cluster_summary(cluster), "message": f"Using existing weights from {skin_id}."}
            influences = influences_from_rig_graph(self.editable_rig_graph, joint_ids=joint_ids)
            if not influences:
                raise ValueError("Create or import joints before binding skin.")
            bind_callable = auto_skin_cluster if command == "skinning.auto_skin" else bind_skin
            result = bind_callable(
                mesh_id=mesh_id,
                vertices=topology.vertices,
                influences=influences,
                bind_method=str(payload.get("bind_method") or ("auto" if command.endswith("auto_skin") else "distance")),
                max_influences=max(1, min(32, int(payload.get("max_influences", 8) or 8))),
                falloff=float(payload.get("falloff", 2.0)),
                **({
                    "prune_threshold": float(payload.get("prune_threshold", 0.001)),
                    "smooth_iterations": int(payload.get("smooth_iterations", 1)),
                } if command == "skinning.auto_skin" else {}),
            )
            if not result.ok or result.cluster is None:
                raise ValueError(" ".join(result.warnings) or "Skin bind failed.")
            cluster = result.cluster
            skin_id = str(payload.get("skin_id") or f"tc::{mesh_id}::skin")
        else:
            cluster = skin_cluster_from_rig_graph(self.editable_rig_graph, skin_id)
            if command == "skinning.paint_weights":
                vertex_indices = payload.get("vertex_indices") or payload.get("vertices") or sorted(self.selected_mesh_vertex_indices)
                if not vertex_indices:
                    raise ValueError("Select vertices or provide vertex_indices before painting skin weights.")
                result = paint_skin_weight(
                    cluster,
                    vertex_indices=vertex_indices,
                    influence=str(payload.get("influence") or ""),
                    value=float(payload.get("weight", payload.get("value", 1.0))),
                    mode=str(payload.get("mode") or "replace"),
                    strength=float(payload.get("strength", 1.0)),
                )
            elif command == "skinning.normalize_weights":
                result = normalize_skin_cluster(cluster)
            elif command == "skinning.prune_weights":
                result = prune_skin_cluster(
                    cluster,
                    threshold=float(payload.get("threshold", 0.001)),
                    max_influences=int(payload.get("max_influences", cluster.max_influences)),
                )
            elif command == "skinning.smooth_weights":
                result = smooth_skin_weights(
                    cluster,
                    vertex_indices=payload.get("vertex_indices"),
                    iterations=int(payload.get("iterations", 1)),
                    strength=float(payload.get("strength", 0.5)),
                )
            elif command == "skinning.mirror_weights":
                result = mirror_skin_weights(cluster)
            elif command == "skinning.add_influence":
                influence_id = str(payload.get("influence") or "")
                influences = influences_from_rig_graph(self.editable_rig_graph, joint_ids=[influence_id])
                if not influences:
                    raise ValueError(f"Unknown TC joint influence: {influence_id}")
                result = add_skin_influence(cluster, influences[0])
            elif command == "skinning.remove_influence":
                result = remove_skin_influence(
                    cluster,
                    str(payload.get("influence") or ""),
                    fallback_influence=str(payload.get("fallback_influence") or ""),
                )
            elif command in {"skinning.copy_weights", "skinning.transfer_weights"}:
                target_mesh_id = str(payload.get("target_mesh_id") or payload.get("target_mesh") or "")
                if not target_mesh_id:
                    raise ValueError("target_mesh_id is required when copying or transferring skin weights.")
                if command == "skinning.copy_weights":
                    copied = copy_skin_weights(
                        cluster,
                        target_mesh_id=target_mesh_id,
                        target_vertex_count=payload.get("target_vertex_count"),
                    )
                    result = SkinningOperationResult(
                        True,
                        "copy_skin_weights",
                        copied,
                        changed_vertices=tuple(range(copied.vertex_count)),
                    )
                else:
                    result = transfer_skin_weights(
                        cluster,
                        target_mesh_id=target_mesh_id,
                        target_vertex_count=payload.get("target_vertex_count"),
                        strategy=str(payload.get("strategy") or "index"),
                    )
                skin_id = str(payload.get("target_skin_id") or f"tc::{target_mesh_id}::skin")
            else:
                raise ValueError(f"No TC-native skinning executor is registered for {command}.")
            if not result.ok or result.cluster is None:
                raise ValueError(" ".join(result.warnings) or f"{command} failed.")
            cluster = result.cluster

        self.push_rig_undo_state(command.replace("skinning.", "").replace("_", " ").title())
        native_skin_id = apply_skin_cluster_to_rig_graph(
            self.editable_rig_graph,
            cluster,
            skin_id=skin_id or None,
        )
        self.refresh_scene_outliner()
        warnings = tuple(getattr(result, "warnings", ()) or ())
        summary = skin_cluster_summary(cluster)
        message = (
            f"{command.split('.')[-1].replace('_', ' ').title()} complete on {native_skin_id}: "
            f"{summary['weighted_vertices']}/{summary['vertex_count']} weighted vertices, "
            f"up to {summary['max_influences']} influences."
        )
        if warnings:
            message += f" {warnings[0]}"
        return {"skin_id": native_skin_id, "summary": summary, "warnings": list(warnings), "message": message}

    def _execute_tc_skin_weight_file_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.deformation.skinning_tool_service import (
            skin_cluster_from_rig_graph,
            skin_topology_identity,
        )

        thread = getattr(self, "_skin_weight_io_thread", None)
        if thread is not None and thread.isRunning():
            raise RuntimeError("A skin-weight import or export is already running.")
        topology, _colors, _proxies = self._canonical_mesh_topology()
        vertices = [tuple(float(value) for value in vertex) for vertex in topology.vertices]
        faces = [tuple(int(value) for value in face) for face in topology.faces]
        path = str(payload.get("path") or "").strip()
        if not path:
            raise ValueError("path is required for skin-weight import or export.")

        if command == "skinning.export_weights":
            skin_id = str(payload.get("skin_id") or "")
            if not skin_id:
                skin_id, source_kind, _mesh_id = self._selected_skin_or_deformer()
                if source_kind != "skin":
                    raise ValueError("Select a skin in the Scene Outliner before exporting weights.")
            cluster = skin_cluster_from_rig_graph(self.editable_rig_graph, skin_id)
            operation = "export"
            arguments = {
                "path": path,
                "cluster": cluster,
                "vertex_positions": vertices,
                "faces": faces,
            }
            context = {"skin_id": skin_id}
            message = f"Exporting {cluster.vertex_count} skin-weight row(s) in the background."
        else:
            skin_id = str(payload.get("skin_id") or "")
            target_mesh_id = str(payload.get("target_mesh_id") or getattr(self.mesh, "name", "mesh"))
            if not skin_id:
                try:
                    selected_id, source_kind, selected_mesh_id = self._selected_skin_or_deformer()
                    if source_kind == "skin":
                        skin_id = selected_id
                        target_mesh_id = selected_mesh_id or target_mesh_id
                except ValueError:
                    pass
            identity = skin_topology_identity(vertices, faces)
            operation = "import"
            arguments = {
                "path": path,
                "target_mesh_id": target_mesh_id,
                "expected_vertex_count": len(vertices),
                "expected_topology_fingerprint": identity["fingerprint"],
                "available_influences": tuple(self.editable_rig_graph.joints),
                "influence_map": dict(payload.get("influence_map") or {}),
                "allow_partial": bool(payload.get("allow_partial", False)),
            }
            context = {"skin_id": skin_id, "target_mesh_id": target_mesh_id}
            message = "Validating and importing skin weights in the background."

        self._start_skin_weight_io(operation, arguments, context)
        return {"started": True, "operation": operation, "path": str(Path(path).expanduser()), "message": message}

    def _start_skin_weight_io(self, operation: str, arguments: dict[str, Any], context: dict[str, Any]) -> None:
        thread = QThread(self)
        worker = SkinWeightFileWorker(operation, arguments)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_skin_weight_io)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda current=thread: self._finish_skin_weight_io_thread(current))
        thread.finished.connect(thread.deleteLater)
        self._skin_weight_io_thread = thread
        self._skin_weight_io_worker = worker
        self._skin_weight_io_context = dict(context)
        thread.start()

    @Slot(bool, str, object, str)
    def _capture_skin_weight_io(self, ok: bool, operation: str, result: object, message: str) -> None:
        if not ok or result is None:
            self._resolved_shaded_status = f"Skin-weight {operation} failed: {message}"
            self.update_viewport_status()
            if self.isVisible():
                QMessageBox.warning(self, "Skin Weights", str(message))
            return
        if operation == "import":
            from tech_connector.game_engine.deformation.skinning_tool_service import apply_skin_cluster_to_rig_graph

            context = dict(getattr(self, "_skin_weight_io_context", {}) or {})
            self.push_rig_undo_state("Import skin weights")
            skin_id = apply_skin_cluster_to_rig_graph(
                self.editable_rig_graph,
                result.cluster,
                skin_id=str(context.get("skin_id") or "") or None,
            )
            self.refresh_scene_outliner()
            warnings = tuple(getattr(result, "warnings", ()) or ())
            message = f"Imported skin weights into {skin_id}." + (f" {warnings[0]}" if warnings else "")
        self._resolved_shaded_status = str(message)
        self.update_viewport_status()

    def _finish_skin_weight_io_thread(self, thread: QThread) -> None:
        if self._skin_weight_io_thread is thread:
            self._skin_weight_io_thread = None
            self._skin_weight_io_worker = None
            self._skin_weight_io_context = {}

    def _detach_skin_weight_io_worker(self) -> None:
        thread = getattr(self, "_skin_weight_io_thread", None)
        self._skin_weight_io_thread = None
        self._skin_weight_io_worker = None
        self._skin_weight_io_context = {}
        if thread is None:
            return
        self._release_background_thread(thread)

    def preview_skinning_route(self, command_key: str, label: str, extra_payload: dict[str, Any] | None = None) -> None:
        try:
            from tech_connector.game_engine.integration.adaptive_scene_command_service import resolve_adaptive_scene_command

            payload: dict[str, Any] = dict(extra_payload or {})
            if command_key == "skinning.bind_skin":
                payload.setdefault("bind_method", "heat")
                payload["influences"] = ["Root_JNT", "Spine_JNT"]
                payload["max_influences"] = 4
            elif command_key == "skinning.auto_skin":
                payload.setdefault("bind_method", "auto")
                payload.update({"influences": ["Root_JNT", "Spine_JNT"], "max_influences": 4, "falloff": 4.0})
            elif command_key == "skinning.paint_weights":
                payload.update({"influence": "Spine_JNT", "weight": 0.5, "mode": "replace"})
            elif command_key == "skinning.prune_weights":
                payload.update({"threshold": 0.001, "max_influences": 4})
            elif command_key in {"skinning.transfer_weights", "skinning.copy_weights"}:
                payload.setdefault("source_mesh", "SourceMesh")
                payload.setdefault("target_mesh", self._active_scene_command_target_payload().get("native_id") or "TargetMesh")
                payload.setdefault("strategy", "closestPoint")
            elif command_key in {"skinning.import_weights", "skinning.export_weights"}:
                payload.setdefault("path", "")
            route = resolve_adaptive_scene_command(command_key, self._active_scene_command_target_payload(), payload).to_dict()
            self.viewport_status_label.setText(f"{label}: {route['host']} {route['status']} via {route['execution_mode']}.")
            details = [
                f"Command: {route['command']['label']}",
                f"Target: {route['target'].get('provider')} / {route['target'].get('native_id')}",
                f"Route: {route['host']} -> {route['execution_mode']} ({route['status']})",
                f"Callable: {route.get('callable') or 'planned'}",
            ]
            if route.get("required_payload"):
                details.append("Payload: " + json.dumps(route["required_payload"], indent=2))
            QMessageBox.information(self, f"{WHOLE_PICTURE_VIEWER_NAME} Skinning", "\n".join(details))
        except Exception as exc:
            QMessageBox.warning(self, "Skinning Tool Route Failed", str(exc))

    def run_skinning_command_from_ui(self, command: str, payload: dict[str, Any] | None = None) -> None:
        arguments = {**dict(payload or {}), "force_local": True}
        try:
            result = self.execute_adaptive_scene_command(command, arguments)
            self._resolved_shaded_status = str(result.get("message") or f"Executed {command}.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Skinning Command Failed", str(exc))

    def prompt_paint_skin_weights(self) -> None:
        try:
            skin_id, source_kind, _mesh_id = self._selected_skin_or_deformer()
            if source_kind != "skin":
                raise ValueError("Select a skin in the Scene Outliner first.")
            skin = self.editable_rig_graph.skins.get(skin_id) or {}
            influences = [str(value) for value in skin.get("joint_ids") or []]
            if not influences:
                raise ValueError("The selected skin has no influences.")
            if not self.selected_mesh_vertex_indices:
                raise ValueError("Select one or more mesh vertices before setting skin weights.")
        except Exception as exc:
            QMessageBox.warning(self, "Paint Skin Weights", str(exc))
            return
        influence, ok = QInputDialog.getItem(self, "Paint Skin Weights", "Influence:", influences, 0, False)
        if not ok:
            return
        weight, ok = QInputDialog.getDouble(self, "Paint Skin Weights", "Weight:", 1.0, 0.0, 1.0, 4)
        if not ok:
            return
        self.run_skinning_command_from_ui("skinning.paint_weights", {
            "skin_id": skin_id,
            "vertex_indices": sorted(self.selected_mesh_vertex_indices),
            "influence": str(influence),
            "weight": float(weight),
        })

    def prompt_export_skin_weights(self) -> None:
        try:
            skin_id, source_kind, mesh_id = self._selected_skin_or_deformer()
            if source_kind != "skin":
                raise ValueError("Select a skin in the Scene Outliner before exporting weights.")
        except Exception as exc:
            QMessageBox.warning(self, "Export Skin Weights", str(exc))
            return
        suggested = str(Path.home() / f"{Path(mesh_id).name or 'skin'}_weights.tcskin")
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Export Skin Weights",
            suggested,
            "Tech Connector Skin Weights (*.tcskin);;JSON (*.json)",
            options=QFileDialog.DontUseNativeDialog,
        )
        if not path:
            return
        try:
            result = self.execute_adaptive_scene_command(
                "skinning.export_weights",
                {"path": path, "skin_id": skin_id, "force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Exporting skin weights.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Export Skin Weights", str(exc))
