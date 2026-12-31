"""Dispatch viewport commands and track their background work."""
from __future__ import annotations

import copy
import base64
import array
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import logging
import math
import mmap
import os
import random
import shutil
import socket
from pathlib import Path
import tempfile
import threading
import time
from typing import Any

try:
    import numpy as np
except ImportError:  # The painter keeps a slower compatibility path for minimal installs.
    np = None

from PySide6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, Signal, Slot
from PySide6.QtCore import QTimer
from PySide6.QtGui import QActionGroup, QBrush, QColor, QCursor, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QVector3D
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QCheckBox,
    QApplication,
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedLayout,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from tech_connector.game_engine.scene.coordinate_space_service import (
    SceneNormalization,
    convert_camera_payload_between_providers,
    provider_axis_basis,
    provider_bbox_to_shared,
    provider_native_to_shared,
    provider_scale_diagnostic,
    shared_to_provider_native,
    snapshot_scale_diagnostics,
    unit_to_centimeters,
)
from tech_connector.game_engine.scene.federated_scene_service import (
    EditableRigGraph,
    FederatedSceneDocument,
    IDENTITY_MATRIX,
    dcc_session_state_from_snapshot,
    federated_scene_lookdev_report,
    load_federated_scene,
    save_federated_scene,
    source_snapshot_blob_name,
    source_file_fingerprint,
    stable_scene_source_id,
)
from tech_connector.game_engine.deformation.deformation_contract import (
    build_top4_skinning_buffers,
    build_top8_skinning_buffers,
    deformation_parity_metrics,
    reconstruct_linear_blend_positions,
    reconstruct_top4_linear_blend_positions,
    reconstruct_top8_linear_blend_positions,
)
from tech_connector.game_engine.deformation.gpu_skinning_contract import select_exact_gpu_skinning_mode
from tech_connector.game_engine.scene.scene_delta_contract import normalize_frame_delta
from tech_connector.game_engine.integration.shaded_frame_provider import (
    blender_shaded_frame_code,
    maya_shaded_frame_code,
    motionbuilder_shaded_frame_code,
    parse_shaded_frame_output,
    unreal_shaded_frame_code,
)
from tech_connector.services.perspective_guide_solver_service import solve_perspective_guides
from tech_connector.ui.dcc_viewer.scene_document_lifecycle import SceneDocumentLifecycle
from tech_connector.ui.dcc_viewer.scene_document_controller import finalize_adaptive_command
from tech_connector.ui.dcc_viewer.component_picker import (
    edges_in_rectangle,
    faces_in_rectangle,
    nearest_edge,
    nearest_vertex_index,
    unique_polygon_edges,
    update_selection,
    vertices_in_rectangle,
)


LOGGER = logging.getLogger(__name__)


THE_GARDEN_DCC_VIEWER_NAME = "The Garden"
THE_GARDEN_DCC_VIEWER_WINDOW_TITLE = f"{THE_GARDEN_DCC_VIEWER_NAME} - Adaptive DCC Scene"
WHOLE_PICTURE_VIEWER_NAME = "Ophanim"
WHOLE_PICTURE_WINDOW_TITLE = f"{WHOLE_PICTURE_VIEWER_NAME} - Adaptive DCC Scene"
HEPHAESTUS_SECTION_ANVIL = "Gaia (Modeling)"
HEPHAESTUS_SECTION_HAMMER = "Hephaestus (Sculpting)"
HEPHAESTUS_SECTION_KILN = "Midas (Materials)"
HEPHAESTUS_SECTION_EMBER = "Prometheus (VFX)"
HEPHAESTUS_SECTION_BELLOWS = "Gihon (Simulation)"
HEPHAESTUS_SECTION_FORGE = "Charon (Rigging)"
HEPHAESTUS_SECTION_THREAD = "Chronos (Animation)"
HEPHAESTUS_SECTION_LOOM = "Loom (Groom/Cloth)"
HEPHAESTUS_SECTION_HELIOS = "Helios (Lighting)"
HEPHAESTUS_SECTION_ORACLE = "Oracle (Rendering)"

from tech_connector.ui.dcc_viewer.mesh_painter.workers import (
    DccCameraPossessionWorker,
    DccDeformationBindingWorker,
    DccResolvedFrameWorker,
    DccSceneImportDialog,
    DccSceneModelCompileWorker,
    DccSceneRestoreWorker,
    DccSceneSnapshotWorker,
    DccTimelineCacheWorker,
    DesktopColorSamplerOverlay,
    EffectBakeWorker,
    MeshBrushProfile,
    MeshDefaultPose,
    MeshLodGenerationWorker,
    MeshVertex3D,
    NativeFbxImportWorker,
    PortBoundDccBridge,
    RuntimeGeometryCompileWorker,
    SceneProxyInstance,
    SceneProxyMaterialBinding,
    SceneProxyMeshData,
    ShotTakeProfile,
    SkinWeightFileWorker,
    TCSceneConversionWorker,
    TimelineFrameArchive,
    UsdCompositionWorker,
    _ProjectedMeshRaycaster,
    _brush_alpha_array,
    _brush_alpha_from_image,
    _load_brush_alpha_image,
    _rgba_image_from_alpha,
    _shift_alpha_array,
    brush_alpha_at,
    build_brush_alpha_preview,
    build_brush_stamp_image,
    scene_snapshot_bridge_for_provider,
)

from tech_connector.ui.dcc_viewer.mesh_painter.geometry import (
    FBXMeshModel,
    MayaViewportCamera,
    ThreeDMeshCanvas,
    _rotate_vec_around_axis,
    _stable_right_axis,
    _vec_add,
    _vec_cross,
    _vec_dot,
    _vec_length,
    _vec_normalize,
    _vec_scale,
    _vec_sub,
    dcc_provider_base_key,
    provider_view_colors,
    provider_view_to_world,
    provider_world_to_view,
    scene_proxy_draws_filled_surface,
)

from tech_connector.ui.dcc_viewer.mesh_painter.support import (
    AnimatedFBXClipContainer,
    DCCProceduralPrimitiveFactory,
    FBXCameraObject,
    FBXMaterialContainer,
    MayaCameraMatrix,
    MayaComponentSelectionSuite,
    MayaSoftSelectionEngine,
    PerFrameSyncSketchMarkupStore,
    SyncSketchMarkupOverlay,
    SyncSketchMarkupStroke,
    ThreeDMeshPaintLayer,
    ThreeDMeshPaintLayerStack,
    TransformManipulatorGizmo,
    extract_cameras_from_fbx,
    extract_materials_from_fbx,
    push_updated_textures_to_dcc_asset_files,
)


from .skin_weights import SkinWeights
from .scene_conversion import SceneConversion
from .simulation_playback import SimulationPlayback
from .physics_joint_handles import PhysicsJointHandles
from .mesh_editing import MeshEditing


class ThreeDMeshPainterViewportMixin02(
    SkinWeights,
    SceneConversion,
    SimulationPlayback,
    PhysicsJointHandles,
    MeshEditing,
):
    def _release_background_thread(self, thread: QThread | None) -> None:
        """Request shutdown without freezing tab switches or window hides."""
        if thread is None:
            return
        try:
            thread.requestInterruption()
        except Exception:
            pass
        thread.quit()
        if not thread.isRunning():
            return
        retained = getattr(self, "_detached_background_threads", None)
        if retained is None:
            retained = []
            self._detached_background_threads = retained
        if thread not in retained:
            retained.append(thread)
        try:
            thread.setParent(QApplication.instance())
        except Exception:
            pass

        def forget_finished_thread(current=thread):
            threads = getattr(self, "_detached_background_threads", [])
            if current in threads:
                threads.remove(current)

        thread.finished.connect(forget_finished_thread)

    def _execute_tc_usd_composition_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.scene.usd_composition_command_service import apply_usd_composition_command

        outcome = apply_usd_composition_command(
            command,
            payload,
            composition=getattr(self, "_usd_composition", None),
            result=getattr(self, "_usd_composition_result", None),
        )
        response = dict(outcome.response)
        if not outcome.requires_compose:
            return response
        thread = getattr(self, "_usd_composition_thread", None)
        if thread is not None and thread.isRunning():
            raise RuntimeError("An OpenUSD composition is already running.")
        self._start_usd_composition(outcome.composition, outcome.output_path)
        response["started"] = True
        return response

    def _execute_tc_deformation_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        if command == "deformation.add_blend_shape":
            from tech_connector.game_engine.deformation import (
                attach_blend_shape_deformer,
                blend_shape_target_from_dict,
            )

            mesh_id = str(payload.get("mesh_id") or getattr(self.mesh, "name", "mesh"))
            vertex_count = int(payload.get("vertex_count", len(getattr(self.mesh, "vertices", ()))))
            targets = [blend_shape_target_from_dict(item) for item in payload.get("targets", ())]
            if not targets:
                raise ValueError("At least one blend-shape target is required.")
            self.push_rig_undo_state(f"Add blend shapes to {mesh_id}")
            deformer_id = attach_blend_shape_deformer(
                self.editable_rig_graph, mesh_id, vertex_count, targets,
                deformer_id=str(payload.get("deformer_id") or "") or None,
            )
            self.refresh_scene_outliner()
            return {"deformer_id": deformer_id, "target_ids": [item.target_id for item in targets],
                    "message": f"Added {len(targets)} portable blend-shape target(s) to {mesh_id}."}
        if command == "deformation.set_blend_shape_weights":
            from tech_connector.game_engine.deformation import set_blend_shape_weights

            deformer_id = str(payload.get("deformer_id") or "")
            if not deformer_id:
                deformer_id, source_kind, _mesh_id = self._selected_skin_or_deformer()
                if source_kind != "deformer":
                    raise ValueError("Select a blend-shape deformer or provide deformer_id.")
            self.push_rig_undo_state(f"Set blend-shape weights on {deformer_id}")
            response = set_blend_shape_weights(
                self.editable_rig_graph, deformer_id, dict(payload.get("weights") or {}),
                driver_values=dict(payload.get("driver_values") or {}) or None,
                frame=float(payload["frame"]) if payload.get("frame") is not None else None,
            )
            response["message"] = f"Updated {len(response['weights'])} blend-shape channel(s)."
            return response
        if command == "deformation.add_muscle":
            from tech_connector.game_engine.deformation import (
                DeformationWeightMap,
                MuscleDeformerSettings,
                PoseSpaceTissueDriver,
                attach_muscle_deformer,
            )

            source_id = str(payload.get("skin_id") or payload.get("source_id") or "")
            mesh_id = str(payload.get("mesh_id") or "")
            if not source_id:
                source_id, source_kind, selected_mesh_id = self._selected_skin_or_deformer()
                if source_kind != "skin":
                    raise ValueError("Muscle tissue must start from a skin cluster so canonical weights remain portable.")
                mesh_id = mesh_id or selected_mesh_id
            key = str(payload.get("map_key") or f"muscle:{source_id}")
            activation_map = self.deformation_weight_map(key)
            settings = MuscleDeformerSettings(
                stiffness=float(payload.get("stiffness", 180.0)),
                activation_stiffness=float(payload.get("activation_stiffness", 1.4)),
                damping=float(payload.get("damping", 24.0)), mass=float(payload.get("mass", 1.0)),
                contraction=float(payload.get("contraction", 0.08)), bulge=float(payload.get("bulge", 0.035)),
                max_offset=float(payload.get("max_offset", 0.12)),
                fiber_direction=tuple(float(value) for value in payload.get("fiber_direction", (0.0, 1.0, 0.0))),
                inertial_follow=float(payload.get("inertial_follow", 0.85)),
                teleport_distance=float(payload.get("teleport_distance", 0.75)),
                substeps=int(payload.get("substeps", 4)), quality=str(payload.get("quality") or "realtime"),
            )
            drivers = [PoseSpaceTissueDriver(**dict(item)) for item in payload.get("pose_drivers", ())]
            pose_maps = {
                str(driver_id): DeformationWeightMap.from_dict(dict(value))
                for driver_id, value in dict(payload.get("pose_maps") or {}).items()
            }
            self.push_rig_undo_state(f"Add muscle tissue to {source_id}")
            muscle_id = attach_muscle_deformer(
                self.editable_rig_graph, source_id,
                mesh_id or str(getattr(self.mesh, "name", "mesh")), activation_map,
                settings=settings, pose_drivers=drivers, pose_maps=pose_maps,
                deformer_id=str(payload.get("deformer_id") or "") or None,
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} Muscle")
            self.refresh_scene_outliner()
            return {"deformer_id": muscle_id, "map_key": key,
                    "message": f"Added paintable muscle tissue to {source_id}."}
        if command == "deformation.set_muscle_activation":
            from tech_connector.game_engine.deformation import set_muscle_activation

            deformer_id = str(payload.get("deformer_id") or "")
            if not deformer_id:
                deformer_id, source_kind, _mesh_id = self._selected_skin_or_deformer()
                if source_kind != "deformer":
                    raise ValueError("Select a muscle deformer or provide deformer_id.")
            self.push_rig_undo_state(f"Set muscle activation on {deformer_id}")
            response = set_muscle_activation(
                self.editable_rig_graph, deformer_id, float(payload.get("activation", 1.0)),
                pose_values=dict(payload.get("pose_values") or {}) or None,
            )
            response["message"] = f"Muscle activation is {response['activation']:.3f}."
            return response
        if command == "deformation.add_jiggle":
            from tech_connector.game_engine.deformation import (
                JiggleDeformerSettings,
                attach_jiggle_deformer,
            )

            source_id = str(payload.get("source_id") or "")
            mesh_id = str(payload.get("mesh_id") or "")
            if not source_id:
                source_id, _source_kind, selected_mesh_id = self._selected_skin_or_deformer()
                mesh_id = mesh_id or selected_mesh_id
            key = str(payload.get("map_key") or f"jiggle:{source_id}")
            influence_map = self.deformation_weight_map(key)
            settings = JiggleDeformerSettings(
                stiffness=float(payload.get("stiffness", 85.0)),
                damping=float(payload.get("damping", 14.0)),
                mass=float(payload.get("mass", 1.0)),
                gravity=tuple(float(value) for value in payload.get("gravity", (0.0, 0.0, 0.0))),
                max_offset=float(payload.get("max_offset", 0.25)),
                substeps=int(payload.get("substeps", 2)),
                space=str(payload.get("space") or "object"),
                follow=float(payload.get("follow", 0.72)),
                axis_weights=tuple(float(value) for value in payload.get("axis_weights", (1.0, 1.0, 1.0))),
                max_velocity=float(payload.get("max_velocity", 8.0)),
                settle_speed=float(payload.get("settle_speed", 0.002)),
                collision_radius=float(payload.get("collision_radius", 0.005)),
                friction=float(payload.get("friction", 0.25)),
                restitution=float(payload.get("restitution", 0.08)),
                quality=str(payload.get("quality") or "realtime"),
            )
            self.push_rig_undo_state(f"Add jiggle after {source_id}")
            jiggle_id = attach_jiggle_deformer(
                self.editable_rig_graph,
                source_id,
                mesh_id or str(getattr(self.mesh, "name", "mesh")),
                influence_map,
                settings=settings,
                deformer_id=str(payload.get("deformer_id") or "") or None,
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} Jiggle")
            self.refresh_scene_outliner()
            return {"deformer_id": jiggle_id, "map_key": key, "message": f"Added paintable jiggle after {source_id}."}
        if command == "deformation.add_secondary_motion_preset":
            from tech_connector.game_engine.deformation import (
                attach_secondary_motion_preset,
                secondary_motion_preset,
            )

            source_id = str(payload.get("skin_id") or payload.get("source_id") or "")
            mesh_id = str(payload.get("mesh_id") or "")
            if not source_id:
                source_id, source_kind, selected_mesh_id = self._selected_skin_or_deformer()
                if source_kind != "skin":
                    raise ValueError("Select a skin cluster for a secondary-motion preset.")
                mesh_id = mesh_id or selected_mesh_id
            preset = secondary_motion_preset(str(payload.get("preset_id") or "soft_tissue"))
            key = str(payload.get("map_key") or f"secondary:{source_id}:{preset.preset_id}")
            influence_map = self.deformation_weight_map(key)
            self.push_rig_undo_state(f"Add {preset.label} to {source_id}")
            identifiers = attach_secondary_motion_preset(
                self.editable_rig_graph, source_id, mesh_id, influence_map, preset.preset_id
            )
            self._select_deformation_paint_target(key, f"{source_id.split('::')[-1]} {preset.label}")
            self.refresh_scene_outliner()
            return {"deformer_ids": identifiers, "preset": preset.to_dict(), "map_key": key,
                    "message": f"Added editable {preset.label} secondary motion to {source_id}."}
        if command == "deformation.paint_influence":
            key = str(payload.get("map_key") or "simulation_drive")
            influence_map = self.deformation_weight_map(key)
            vertices = [(vertex.x, vertex.y, vertex.z) for vertex in self.mesh.vertices]
            changed = influence_map.paint(
                vertices,
                tuple(float(value) for value in payload.get("center", (0.0, 0.0, 0.0))),
                float(payload.get("radius", 0.25)),
                value=float(payload.get("value", 1.0)),
                strength=float(payload.get("strength", 1.0)),
                hardness=float(payload.get("hardness", 0.5)),
                mode=str(payload.get("mode") or "replace"),
            )
            self._sync_deformation_weight_map_contract(key, influence_map)
            self._select_deformation_paint_target(key, str(payload.get("label") or key.replace("_", " ").title()))
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()
            return {"map_key": key, "changed_vertices": changed, "message": f"Painted {key} on {len(changed)} vertices."}
        raise ValueError(f"No TC-native deformation executor is registered for {command}.")

    def update_running_game_now(self) -> None:
        try:
            result = self._execute_tc_engine_command("engine.live_update_scene", {})
            self._resolved_shaded_status = str(result.get("message") or "Running game updated.")
        except Exception as exc:
            self._resolved_shaded_status = f"Live game update failed: {exc}"
        self.update_viewport_status()

    def _execute_tc_engine_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        if command in {"engine.compile_point_runtime_proxy", "engine.compile_virtualized_hard_surface"}:
            thread = getattr(self, "_runtime_geometry_thread", None)
            if thread is not None and thread.isRunning():
                raise RuntimeError("A runtime geometry compilation is already running.")
            output_path = str(payload.get("output_path") or "")
            if not output_path:
                raise ValueError("output_path is required for runtime geometry compilation.")
            topology, _colors, _proxies = self._canonical_mesh_topology()
            kind = "point" if command.endswith("point_runtime_proxy") else "virtual"
            arguments: dict[str, Any] = {
                "vertices": [tuple(float(value) for value in point) for point in topology.vertices],
                "faces": [tuple(int(value) for value in face) for face in topology.faces],
                "output_path": output_path,
            }
            if kind == "point":
                arguments.update({
                    "face_material_ids": payload.get("face_material_ids"),
                    "materials": list(payload.get("materials") or ()),
                    "page_size": int(payload.get("page_size", 512)),
                })
            else:
                arguments.update({
                    "max_vertices": int(payload.get("max_vertices", 64)),
                    "max_triangles": int(payload.get("max_triangles", 126)),
                    "meshlets_per_page": int(payload.get("meshlets_per_page", 32)),
                })
            self._start_runtime_geometry_compile(kind, arguments)
            return {
                "started": True,
                "kind": kind,
                "output_path": output_path,
                "message": f"Compiling {len(topology.faces)} polygon faces into a {kind} runtime package in the background.",
            }
        if command == "engine.generate_mesh_lods":
            from tech_connector.game_engine.runtime.mesh_lod_service import MeshLodLevel, MeshLodRequest

            thread = getattr(self, "_mesh_lod_thread", None)
            if thread is not None and thread.isRunning():
                raise RuntimeError("Mesh LOD generation is already running.")
            native_model = getattr(self, "_native_scene_model", None)
            source_path = str(payload.get("source_path") or getattr(native_model, "source_path", "") or "")
            if not source_path or not Path(source_path).is_file():
                raise ValueError("Import or provide a saved FBX/glTF/USD/Alembic/OBJ/STL source before generating LODs.")
            output_dir = str(payload.get("output_dir") or (Path(source_path).parent / (Path(source_path).stem + "_LODs")))
            raw_levels = payload.get("levels") or (
                {"name": "LOD0", "triangle_ratio": 1.0, "screen_error_px": 0.5},
                {"name": "LOD1", "triangle_ratio": 0.5, "screen_error_px": 1.0},
                {"name": "LOD2", "triangle_ratio": 0.2, "screen_error_px": 2.0},
                {"name": "LOD3", "triangle_ratio": 0.05, "screen_error_px": 4.0},
            )
            request = MeshLodRequest(
                source_path,
                output_dir,
                levels=tuple(MeshLodLevel(**dict(level)) for level in raw_levels),
                include_animation=bool(payload.get("include_animation", False)),
            )
            errors = request.validate()
            if errors:
                raise ValueError("Invalid mesh LOD request: " + "; ".join(errors))
            self._start_mesh_lod_generation(request)
            return {"started": True, "source_path": source_path, "output_dir": output_dir, "message": f"Generating {len(request.levels)} mesh LODs in the background."}
        if command == "engine.audit_capability_maturity":
            from tech_connector.game_engine.integration.adaptive_scene_command_service import ADAPTIVE_SCENE_COMMANDS
            from tech_connector.game_engine.integration.capability_maturity_service import audit_capability_maturity

            audit = audit_capability_maturity(ADAPTIVE_SCENE_COMMANDS.values())
            department = str(payload.get("department") or "").strip().lower()
            maturity = str(payload.get("maturity") or "").strip().lower()
            rows = [
                row for row in audit["capabilities"]
                if (not department or ADAPTIVE_SCENE_COMMANDS[row["capability"]].department == department)
                and (not maturity or row["verified_maturity"] == maturity)
            ]
            return {
                "capability_audit": {**audit, "capabilities": rows, "filtered_count": len(rows)},
                "message": (
                    f"Capability audit: {audit['production_ready']} production-ready, "
                    f"{audit['declaration_gap']} declared implementations still below production qualification."
                ),
            }
        if command == "engine.audit_dcc_hosts":
            from tech_connector.game_engine.integration.dcc_capability_audit_service import audit_dcc_capabilities
            from tech_connector.game_engine.integration.dcc_host_qualification_service import qualification_ledger

            audit = audit_dcc_capabilities()
            ledger = qualification_ledger(payload.get("ledger_path") or None)
            profiles = ledger["profiles"]
            receipts = ledger["receipts"]
            audited_hosts = []
            for row in audit["hosts"]:
                profile = profiles.get(row["host"], {})
                receipt = receipts.get(row["host"])
                audited_hosts.append({
                    **row,
                    "role_profile": profile,
                    "qualification": receipt or {
                        "status": "unrecorded",
                        "live_readback": False,
                        "missing_gates": ["live_identity_readback", "install_recovery_readback"],
                    },
                })
            host = str(payload.get("host") or "").strip().lower()
            department = str(payload.get("department") or "").strip().lower()
            hosts = [row for row in audited_hosts if not host or row["host"] == host]
            if department:
                hosts = [
                    {**row, "departments": [item for item in row["departments"] if item["department"] == department]}
                    for row in hosts
                ]
                hosts = [row for row in hosts if row["departments"]]
            external = [row for row in audit["hosts"] if row["host"] != "tech_connector"]
            return {
                "dcc_host_audit": {
                    **audit,
                    "hosts": hosts,
                    "filtered_count": len(hosts),
                    "qualification_summary": ledger["summary"],
                },
                "message": (
                    f"DCC host audit: {sum(row['status'] in {'translated', 'native'} for row in external)}/"
                    f"{len(external)} external host profiles are structurally operational; live-host qualification is tracked separately."
                ),
            }
        if command == "engine.qualify_dcc_host":
            from tech_connector.game_engine.integration.dcc_host_qualification_service import (
                HOST_ROLE_PROFILES,
                probe_dcc_host,
                store_qualification_receipt,
            )

            host = str(payload.get("host") or "").strip().lower()
            if host not in HOST_ROLE_PROFILES:
                raise ValueError(f"Choose one external DCC host to qualify: {', '.join(HOST_ROLE_PROFILES)}")
            receipt = probe_dcc_host(
                host,
                timeout=max(0.25, min(15.0, float(payload.get("timeout", 3.0)))),
                max_sessions=max(1, min(100, int(payload.get("max_sessions", 16)))),
                install_recovery_verified=bool(payload.get("install_recovery_verified", False)),
            )
            ledger = store_qualification_receipt(receipt, payload.get("ledger_path") or None)
            return {
                "dcc_host_qualification": receipt.to_dict(),
                "qualification_summary": ledger["summary"],
                "message": (
                    f"{host} qualification status: {receipt.status}. "
                    f"{len(receipt.responding_sessions)} live session(s) returned identity data; "
                    f"remaining gates: {', '.join(receipt.missing_gates) or 'none'}."
                ),
            }
        if command == "engine.qualify_dcc_release":
            from tech_connector.game_engine.integration.dcc_release_qualification_runner import (
                qualify_dcc_release_host,
            )

            host = str(payload.get("host") or "").strip().lower()
            workspace = str(payload.get("workspace") or "").strip()
            if not workspace:
                raise ValueError("A workspace is required for portable DCC qualification artifacts.")
            release_events: list[dict[str, Any]] = []

            def report_release_progress(event: dict[str, Any]) -> None:
                row = dict(event or {})
                release_events.append(row)
                self._resolved_shaded_status = str(row.get("message") or "Qualifying DCC release evidence")
                update = getattr(self, "update", None)
                if callable(update):
                    update()

            result = qualify_dcc_release_host(
                host,
                workspace=workspace,
                session_port=(int(payload["session_port"]) if payload.get("session_port") not in (None, "") else None),
                confirm_mutating=bool(payload.get("confirm_mutating", False)),
                install_recovery_verified=bool(payload.get("install_recovery_verified", False)),
                progress_callback=report_release_progress,
            )
            return {
                "dcc_release_qualification": result,
                "dcc_release_events": release_events,
                "message": (
                    f"{host} release qualification: {result.get('status', 'unknown')}; "
                    f"session {result.get('session_port') or 'selection required'}."
                ),
            }
        if command == "engine.qualify_dcc_source_parity":
            from tech_connector.bridges.session_preferences import preferred_session_port
            from tech_connector.game_engine.integration.dcc_host_qualification_service import (
                HOST_ROLE_PROFILES,
                bridge_for_host,
            )
            from tech_connector.game_engine.integration.dcc_source_parity_qualification_service import (
                qualify_available_dcc_sources,
                qualify_dcc_source_parity,
                store_source_parity_receipt,
            )

            host = str(payload.get("host") or "").strip().lower()
            if bool(payload.get("all_available")):
                batch = qualify_available_dcc_sources(
                    hosts=payload.get("hosts") or None,
                    session_ports=payload.get("session_ports") or None,
                    timeout=max(0.25, min(30.0, float(payload.get("timeout", 5.0)))),
                    latency_budget_ms=max(1.0, float(payload.get("latency_budget_ms", 5000.0))),
                    object_limit=max(1, min(500, int(payload.get("object_limit", 24)))),
                    persist=True,
                    ledger_path=payload.get("source_parity_ledger_path") or None,
                )
                return {
                    "dcc_source_parity_batch": batch,
                    "message": (
                        f"Source parity: {batch['summary']['qualified']} qualified, "
                        f"{batch['summary']['selection_required']} require session selection, "
                        f"{batch['summary']['unavailable']} unavailable, and "
                        f"{batch['summary']['failed']} failed."
                    ),
                }
            if host not in HOST_ROLE_PROFILES:
                raise ValueError(f"Choose one external DCC host to qualify: {', '.join(HOST_ROLE_PROFILES)}")
            bridge = bridge_for_host(host)
            ports = [int(value) for value in bridge.find_ports()]
            requested_port = payload.get("session_port")
            if requested_port in (None, ""):
                preferred = preferred_session_port(host)
                if preferred in ports:
                    requested_port = preferred
                elif len(ports) == 1:
                    requested_port = ports[0]
                elif len(ports) > 1:
                    raise ValueError(f"Multiple {host} sessions are available; select an exact session port.")
                else:
                    raise ConnectionError(f"No live {host} session is available for source-parity qualification.")
            requested_port = int(requested_port)
            if requested_port not in ports:
                raise ConnectionError(f"The selected {host} session on port {requested_port} is not available.")
            receipt = qualify_dcc_source_parity(
                host,
                requested_port,
                bridge=bridge,
                timeout=max(0.25, min(30.0, float(payload.get("timeout", 5.0)))),
                latency_budget_ms=max(1.0, float(payload.get("latency_budget_ms", 5000.0))),
                object_limit=max(1, min(500, int(payload.get("object_limit", 24)))),
            )
            ledger = store_source_parity_receipt(
                receipt, payload.get("source_parity_ledger_path") or None,
            )
            return {
                "dcc_source_parity_qualification": receipt,
                "source_parity_summary": ledger["summary"],
                "message": (
                    f"{host} source-parity status: {receipt['status']} on port {requested_port}; "
                    f"remaining gates: {', '.join(receipt['missing_gates']) or 'none'}."
                ),
            }
        if command == "engine.audit_dcc_workflows":
            from dataclasses import asdict
            from tech_connector.game_engine.integration.dcc_host_qualification_service import qualification_ledger
            from tech_connector.game_engine.integration.dcc_production_workflow_service import (
                PRODUCTION_WORKFLOWS,
                validate_workflow_catalog,
                workflow_receipt_ledger,
            )
            from tech_connector.game_engine.integration.dcc_release_readiness_service import (
                audit_dcc_release_readiness,
            )
            from tech_connector.game_engine.integration.dcc_source_parity_qualification_service import (
                source_parity_ledger,
            )

            audit = validate_workflow_catalog()
            host = str(payload.get("host") or "").strip().lower()
            workflows = [
                asdict(workflow)
                for workflow in PRODUCTION_WORKFLOWS.values()
                if not host or workflow.host == host
            ]
            ledger = qualification_ledger(payload.get("ledger_path") or None)
            parity_ledger = source_parity_ledger(payload.get("source_parity_ledger_path") or None)
            workflow_ledger = workflow_receipt_ledger(payload.get("workflow_ledger_path") or None)
            workflow_receipts = dict(getattr(self, "_dcc_workflow_receipts", {}) or {})
            workflow_receipts.update(workflow_ledger["receipts"])
            readiness = audit_dcc_release_readiness(
                qualification_receipts=ledger["receipts"],
                workflow_receipts=workflow_receipts,
                source_parity_receipts=parity_ledger["receipts"],
            )
            if host:
                readiness = {
                    **readiness,
                    "hosts": [row for row in readiness["hosts"] if row["host"] == host],
                }
            return {
                "dcc_workflow_audit": {
                    **audit,
                    "workflows": workflows,
                    "filtered_count": len(workflows),
                    "workflow_receipt_summary": workflow_ledger["summary"],
                    "release_readiness": readiness,
                },
                "message": (
                    f"DCC workflow audit: {audit['workflow_count']} role-specific journeys cover "
                    f"{audit['host_count']} external hosts; {readiness['summary']['release_qualified']} "
                    "currently have stored release-qualification evidence."
                ),
            }
        if command == "engine.run_dcc_workflow":
            from tech_connector.game_engine.integration.dcc_production_workflow_service import (
                PRODUCTION_WORKFLOWS,
                execute_dcc_workflow,
                resolve_workflow_session_port,
                store_workflow_receipt,
            )

            workflow_key = str(payload.get("workflow") or "").strip()
            workflow = PRODUCTION_WORKFLOWS.get(workflow_key)
            if workflow is None:
                raise ValueError(f"Choose a DCC production workflow: {', '.join(PRODUCTION_WORKFLOWS)}")
            workspace = str(payload.get("workspace") or "").strip()
            if not workspace:
                raise ValueError("A workflow workspace is required for portable outputs and receipts.")
            requested_port = payload.get("session_port")
            if requested_port in (None, ""):
                session_key = str(payload.get("session_key") or "").strip()
                if ":" in session_key:
                    try:
                        requested_port = int(session_key.rsplit(":", 1)[1])
                    except (TypeError, ValueError):
                        requested_port = None
            session_port = resolve_workflow_session_port(
                workflow.host,
                int(requested_port) if requested_port not in (None, "") else None,
            )
            workflow_events: list[dict[str, Any]] = []

            def report_workflow_progress(event: dict[str, Any]) -> None:
                row = dict(event or {})
                workflow_events.append(row)
                label = str(row.get("label") or row.get("operation") or workflow.label)
                percent = float(row.get("progress_percent") or 0.0)
                self._resolved_shaded_status = f"{label} · {percent:.0f}%"
                update = getattr(self, "update", None)
                if callable(update):
                    update()

            receipt = execute_dcc_workflow(
                workflow_key,
                workspace=workspace,
                step_inputs=dict(payload.get("step_inputs") or {}),
                session_port=session_port,
                confirm_mutating=bool(payload.get("confirm_mutating", False)),
                delegated_step_receipts=dict(payload.get("delegated_step_receipts") or {}),
                progress_callback=report_workflow_progress,
            )
            source_path = str(payload.get("source_path") or "").strip()
            workflow_receipts = getattr(self, "_dcc_workflow_receipts", None)
            if not isinstance(workflow_receipts, dict):
                workflow_receipts = {}
                self._dcc_workflow_receipts = workflow_receipts
            workflow_receipts[workflow_key] = {
                "receipt": receipt.to_dict(),
                "source_path": source_path,
                "session_key": str(payload.get("session_key") or (f"{workflow.host}:{session_port}" if session_port else "")),
                "executable_hint": str(payload.get("executable_hint") or ""),
            }
            if receipt.status == "verified":
                store_workflow_receipt(receipt, payload.get("ledger_path") or None)
            return {
                "dcc_workflow_receipt": receipt.to_dict(),
                "dcc_workflow_events": workflow_events,
                "message": (
                    f"{workflow.label}: {receipt.status}; {len(receipt.steps)} step(s), "
                    f"{len(receipt.artifacts)} portable artifact receipt(s), session {receipt.session_port or 'automatic'}."
                ),
            }
        if command == "engine.build_runtime_geometry_plan":
            from tech_connector.game_engine.runtime.runtime_geometry_scalability_service import (
                build_runtime_geometry_plan,
                validate_runtime_geometry_plan,
            )

            topology, _colors, _proxies = self._canonical_mesh_topology()
            triangle_count = sum(max(0, len(face) - 2) for face in topology.faces)
            plan = build_runtime_geometry_plan(
                str(payload.get("asset_id") or getattr(self.mesh, "name", "TC_Local_Mesh")),
                triangle_count=int(payload.get("triangle_count", triangle_count)),
                material_features=tuple(payload.get("material_features") or ()),
                deforming=bool(payload.get("deforming", False)),
                collision_required=bool(payload.get("collision_required", True)),
                target_platforms=tuple(payload.get("target_platforms") or ("desktop",)),
            )
            errors = validate_runtime_geometry_plan(plan)
            if errors:
                raise ValueError("Invalid runtime geometry plan: " + "; ".join(errors))
            self.runtime_geometry_plan = copy.deepcopy(plan)
            point_candidate = next(
                item for item in plan["representations"] if item["kind"] == "surfel_point_runtime"
            )["candidate"]
            return {
                "runtime_geometry_plan": plan,
                "message": (
                    f"Planned {plan['inputs']['triangle_count']} triangles for mesh LOD and virtualized geometry; "
                    f"the surfel proxy is {'eligible for benchmarking' if point_candidate else 'held to mesh fallback'}."
                ),
            }
        if command == "engine.configure_runtime":
            if self.simulation_world is None:
                raise ValueError("Create an effect or simulation before configuring its game runtime.")
            from tech_connector.game_engine.runtime.engine_runtime_experience_service import build_engine_runtime_experience_plan
            from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance

            plan = build_engine_runtime_experience_plan(
                self.simulation_world,
                target=str(payload.get("target") or "desktop"),
                goal=str(payload.get("goal") or "balanced"),
                quality=str(payload.get("quality") or "auto"),
                backend=str(payload.get("backend_requested") or payload.get("backend") or "auto"),
                adaptive=bool(payload.get("adaptive", True)),
                tick_rate=int(payload.get("tick_rate") or 60),
            )
            selection = plan["selection"]
            if getattr(self.simulation_world, "effect_system", None) is not None:
                self.simulation_world.effect_system.quality = (
                    "high" if selection["quality"] == "photoreal" else selection["quality"]
                )
            self.simulation_runtime = SimulationRuntimeInstance(
                self.simulation_world,
                profile=selection["quality"],
                backend=selection["backend_requested"],
                tick_rate=selection["tick_rate"],
            )
            self.compiled_simulation_ir = self.simulation_runtime.compiled
            self.engine_runtime_experience_plan = plan
            return {
                "runtime_plan": {key: value for key, value in plan.items() if key != "compiled_ir"},
                "message": plan["summary"],
            }
        if command == "engine.live_update_scene":
            from tech_connector.game_engine.runtime.tc_live_game_sync_service import publish_tcscene_save

            document = self.build_federated_scene_document()
            path = str(payload.get("scene_path") or self._federated_scene_path or "Untitled.tcscene")
            receipt = publish_tcscene_save(document.to_dict(), path, force_full=bool(payload.get("force_full", False)))
            return {"live_update": receipt, "message": receipt["message"]}
        if command == "engine.plan_playtest":
            from tech_connector.game_engine.runtime.tc_live_game_sync_service import build_playtest_iteration_plan, live_game_sessions

            plan = build_playtest_iteration_plan(
                target=str(payload.get("target") or "desktop"),
                session_mode=str(payload.get("session_mode") or "play_in_editor"),
                changed_modes=list(payload.get("changed_modes") or ()),
                session_connected=bool(payload.get("session_connected", live_game_sessions())),
            )
            return {"playtest_plan": plan, "message": plan["explanation"]}
        raise ValueError(f"No TC-native engine executor is registered for {command}.")

    def _start_mesh_lod_generation(self, request: object) -> None:
        thread = QThread(self)
        worker = MeshLodGenerationWorker(request)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_mesh_lod_result)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda current=thread: self._finish_mesh_lod_thread(current))
        thread.finished.connect(thread.deleteLater)
        self._mesh_lod_thread = thread
        self._mesh_lod_worker = worker
        thread.start()

    @Slot(bool, object, str)
    def _capture_mesh_lod_result(self, ok: bool, result: object, message: str) -> None:
        if ok and isinstance(result, dict):
            self._mesh_lod_result = dict(result)
            self._resolved_shaded_status = str(message)
        else:
            self._resolved_shaded_status = f"Mesh LOD generation failed: {message}"
            if self.isVisible():
                QMessageBox.warning(self, "Mesh LOD Generation", str(message))
        self.update_viewport_status()

    def _finish_mesh_lod_thread(self, thread: QThread) -> None:
        if self._mesh_lod_thread is thread:
            self._mesh_lod_thread = None
            self._mesh_lod_worker = None

    def _detach_mesh_lod_worker(self) -> None:
        thread = getattr(self, "_mesh_lod_thread", None)
        worker = getattr(self, "_mesh_lod_worker", None)
        self._mesh_lod_thread = None
        self._mesh_lod_worker = None
        if thread is None:
            return
        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self._capture_mesh_lod_result)
            except Exception:
                pass
        self._release_background_thread(thread)

    def _start_runtime_geometry_compile(self, kind: str, arguments: dict[str, Any]) -> None:
        thread = QThread(self)
        worker = RuntimeGeometryCompileWorker(kind, arguments)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_runtime_geometry_result)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda current=thread: self._finish_runtime_geometry_thread(current))
        thread.finished.connect(thread.deleteLater)
        self._runtime_geometry_thread = thread
        self._runtime_geometry_worker = worker
        thread.start()

    @Slot(bool, str, object, str)
    def _capture_runtime_geometry_result(self, ok: bool, kind: str, result: object, message: str) -> None:
        if ok and isinstance(result, dict):
            self._runtime_geometry_results[str(kind)] = dict(result)
            self._resolved_shaded_status = str(message)
        else:
            self._resolved_shaded_status = f"Runtime geometry compilation failed: {message}"
            if self.isVisible():
                QMessageBox.warning(self, "Runtime Geometry", str(message))
        self.update_viewport_status()

    def _finish_runtime_geometry_thread(self, thread: QThread) -> None:
        if self._runtime_geometry_thread is thread:
            self._runtime_geometry_thread = None
            self._runtime_geometry_worker = None

    def _detach_runtime_geometry_worker(self) -> None:
        thread = getattr(self, "_runtime_geometry_thread", None)
        worker = getattr(self, "_runtime_geometry_worker", None)
        self._runtime_geometry_thread = None
        self._runtime_geometry_worker = None
        if thread is None:
            return
        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self._capture_runtime_geometry_result)
            except Exception:
                pass
        self._release_background_thread(thread)

    def _execute_tc_world_intelligence_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.integration.world_intelligence_command_service import (
            WORLD_AI_AUTHORING_COMMANDS,
            execute_gameplay_experience_command,
            execute_world_intelligence_command,
        )

        if command.startswith("gameplay."):
            if command in {
                "gameplay.configure_experience",
                "gameplay.set_visual_style",
                "gameplay.update_visual_setting",
            }:
                self.push_viewer_undo_state("Configure game experience")
            self.game_experience_profile, result = execute_gameplay_experience_command(
                self.game_experience_profile,
                command,
                payload,
            )
            return result
        if command in WORLD_AI_AUTHORING_COMMANDS or (
            command == "world_ai.sense" and bool(payload.get("apply", True))
        ) or command == "world_ai.tick_group":
            self.push_viewer_undo_state(str(command))
        return execute_world_intelligence_command(
            self.character_world,
            self.world_intelligence_runtime,
            command,
            payload,
        )

    def _execute_tc_character_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.authoring.character_intelligence_service import (
            CharacterMemory,
            CharacterObjective,
            CharacterParameterSpec,
            CharacterProfile,
            CharacterRule,
            CharacterState,
            FactCondition,
            NarrativeBeat,
            RelationshipState,
        )
        from tech_connector.game_engine.runtime.character_brain_service import (
            CharacterAction,
            ModelActionProposal,
            apply_narrative_beat,
            choose_character_action,
            execute_character_action,
            record_character_memory,
            select_narrative_beat,
        )

        world = self.character_world

        def conditions(rows: Any) -> tuple[FactCondition, ...]:
            return tuple(
                FactCondition(
                    str(row.get("path") or ""),
                    str(row.get("operator") or "equals"),
                    row.get("value"),
                )
                for row in (rows or ())
                if isinstance(row, dict)
            )

        def objective(row: dict[str, Any]) -> CharacterObjective:
            return CharacterObjective(
                objective_id=str(row.get("objective_id") or row.get("id") or "objective"),
                description=str(row.get("description") or ""),
                desired_facts=dict(row.get("desired_facts") or {}),
                priority=float(row.get("priority", 0.5)),
                status=str(row.get("status") or "active"),
                deadline=float(row["deadline"]) if row.get("deadline") is not None else None,
                source=str(row.get("source") or "designer"),
                parent_objective=str(row.get("parent_objective") or ""),
                tags=tuple(row.get("tags") or ()),
            )

        character_id = str(payload.get("character_id") or "")
        if command == "characters.create":
            character_id = character_id or str(payload.get("id") or f"character_{len(world.characters) + 1}")
            if character_id in world.characters:
                raise ValueError(f"Character already exists: {character_id}")
            specs = {
                str(name): CharacterParameterSpec(
                    name=str(name),
                    default=float(dict(row).get("default", 0.5)),
                    minimum=float(dict(row).get("minimum", 0.0)),
                    maximum=float(dict(row).get("maximum", 1.0)),
                    description=str(dict(row).get("description") or ""),
                    designer_locked=bool(dict(row).get("designer_locked", False)),
                )
                for name, row in dict(payload.get("parameter_specs") or {}).items()
            }
            self.push_viewer_undo_state(f"Create character {character_id}")
            profile = CharacterProfile(
                character_id=character_id,
                display_name=str(payload.get("display_name") or character_id),
                parameter_specs=specs,
                parameters=dict(payload.get("parameters") or {}),
                traits=dict(payload.get("traits") or {}),
                drives=dict(payload.get("drives") or {}),
                values=dict(payload.get("values") or {}),
                knowledge_tags=set(payload.get("knowledge_tags") or ()),
                faction_tags=set(payload.get("faction_tags") or ()),
                dialogue_style=dict(payload.get("dialogue_style") or {}),
            )
            world.characters[character_id] = CharacterState(profile)
            return {"character": world.characters[character_id].to_dict(), "message": f"Created intelligent character {profile.display_name}."}

        if command == "narrative.set_world_fact":
            path = str(payload.get("path") or "")
            if not path:
                raise ValueError("A world-fact path is required.")
            self.push_viewer_undo_state(f"Set world fact {path}")
            world.world_facts[path] = payload.get("value")
            return {"path": path, "value": payload.get("value"), "message": f"Set world fact {path}."}

        if command == "narrative.add_beat":
            beat_id = str(payload.get("beat_id") or payload.get("id") or f"beat_{len(world.narrative_beats) + 1}")
            self.push_viewer_undo_state(f"Add narrative beat {beat_id}")
            beat = NarrativeBeat(
                beat_id=beat_id,
                description=str(payload.get("description") or ""),
                conditions=conditions(payload.get("conditions")),
                effects=dict(payload.get("effects") or {}),
                objectives=tuple(objective(row) for row in payload.get("objectives") or () if isinstance(row, dict)),
                eligible_characters=tuple(payload.get("eligible_characters") or ()),
                priority=float(payload.get("priority", 0.5)),
                cooldown=float(payload.get("cooldown", 0.0)),
                once=bool(payload.get("once", False)),
                tags=tuple(payload.get("tags") or ()),
            )
            world.narrative_beats[beat_id] = beat
            return {"beat": asdict(beat), "message": f"Added narrative beat {beat_id}."}

        if command == "narrative.select_beat":
            now = float(payload.get("now", 0.0))
            receipt = select_narrative_beat(world, now=now, focus_character=character_id)
            applied = None
            if receipt.chosen_beat and bool(payload.get("apply", False)):
                self.push_viewer_undo_state(f"Apply narrative beat {receipt.chosen_beat}")
                applied = apply_narrative_beat(
                    world,
                    world.narrative_beats[receipt.chosen_beat],
                    receipt,
                    now=now,
                    focus_character=character_id,
                )
            return {"narrative_decision": asdict(receipt), "applied": applied, "message": receipt.explanation}

        character = world.characters.get(character_id)
        if character is None:
            raise KeyError(f"Unknown character: {character_id}")
        if command == "characters.set_parameter":
            name = str(payload.get("name") or "")
            self.push_viewer_undo_state(f"Set {character_id}.{name}")
            value = character.profile.set_parameter(name, float(payload.get("value", 0.0)))
            character.revision += 1
            return {"name": name, "value": value, "message": f"Set {character_id}.{name} to {value:.3f}."}
        if command == "characters.add_rule":
            rule = CharacterRule(
                rule_id=str(payload.get("rule_id") or payload.get("id") or f"rule_{len(character.profile.rules) + 1}"),
                conditions=conditions(payload.get("conditions")),
                action_tags=tuple(payload.get("action_tags") or ()),
                outcome=str(payload.get("outcome") or "deny"),
                utility_delta=float(payload.get("utility_delta", 0.0)),
                priority=int(payload.get("priority", 0)),
                explanation=str(payload.get("explanation") or ""),
            )
            self.push_viewer_undo_state(f"Add rule {rule.rule_id}")
            character.profile.rules.append(rule)
            character.revision += 1
            return {"rule": asdict(rule), "message": f"Added rule {rule.rule_id} to {character_id}."}
        if command == "characters.add_objective":
            result = objective(payload)
            self.push_viewer_undo_state(f"Add objective {result.objective_id}")
            character.objectives.append(result)
            character.revision += 1
            return {"objective": asdict(result), "message": f"Added objective {result.objective_id} to {character_id}."}
        if command == "characters.set_relationship":
            target = str(payload.get("target_character") or "")
            if not target:
                raise ValueError("A target_character is required.")
            clamp = lambda value: max(-1.0, min(1.0, float(value)))
            relation = RelationshipState(
                target,
                trust=clamp(payload.get("trust", 0.0)),
                affection=clamp(payload.get("affection", 0.0)),
                fear=clamp(payload.get("fear", 0.0)),
                respect=clamp(payload.get("respect", 0.0)),
                familiarity=max(0.0, min(1.0, float(payload.get("familiarity", 0.0)))),
                obligations=dict(payload.get("obligations") or {}),
            )
            self.push_viewer_undo_state(f"Set relationship {character_id} to {target}")
            character.relationships[target] = relation
            character.revision += 1
            return {"relationship": asdict(relation), "message": f"Updated {character_id}'s relationship with {target}."}
        if command == "characters.record_memory":
            memory = CharacterMemory(
                memory_id=str(payload.get("memory_id") or payload.get("id") or f"memory_{len(character.memories) + 1}"),
                kind=str(payload.get("kind") or "episodic"),
                subject=str(payload.get("subject") or character_id),
                predicate=str(payload.get("predicate") or "experienced"),
                value=payload.get("value"),
                confidence=float(payload.get("confidence", 1.0)),
                salience=float(payload.get("salience", 0.5)),
                created_at=float(payload.get("created_at", 0.0)),
                expires_at=float(payload["expires_at"]) if payload.get("expires_at") is not None else None,
                source=str(payload.get("source") or "experience"),
                private=bool(payload.get("private", False)),
            )
            self.push_viewer_undo_state(f"Record memory for {character_id}")
            result = record_character_memory(character, memory)
            return {"memory": asdict(result), "message": f"Recorded {result.kind} memory for {character_id}."}
        if command == "characters.choose_action":
            actions = [
                CharacterAction(
                    action_id=str(row.get("action_id") or row.get("id") or "action"),
                    description=str(row.get("description") or ""),
                    tags=tuple(row.get("tags") or ()),
                    preconditions=conditions(row.get("preconditions")),
                    effects=dict(row.get("effects") or {}),
                    base_utility=float(row.get("base_utility", 0.0)),
                    parameter_weights=dict(row.get("parameter_weights") or {}),
                    required_affordance=str(row.get("required_affordance") or ""),
                    target_character=str(row.get("target_character") or ""),
                    cost=float(row.get("cost", 0.0)),
                )
                for row in payload.get("actions") or ()
                if isinstance(row, dict)
            ]
            proposal_data = payload.get("model_proposal")
            proposal = ModelActionProposal(**dict(proposal_data)) if isinstance(proposal_data, dict) else None
            receipt = choose_character_action(
                character,
                world,
                actions,
                available_affordances=payload.get("available_affordances") or (),
                now=float(payload.get("now", 0.0)),
                model_proposal=proposal,
            )
            action_receipt = None
            if receipt.chosen_action and bool(payload.get("execute", False)):
                self.push_viewer_undo_state(f"Execute {character_id}:{receipt.chosen_action}")
                chosen = next(item for item in actions if item.action_id == receipt.chosen_action)
                action_receipt = execute_character_action(character, world, chosen, receipt)
            return {"decision": receipt.to_dict(), "action_receipt": action_receipt, "message": receipt.explanation}
        raise ValueError(f"No TC-native character executor is registered for {command}.")

    def _execute_tc_procedural_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.authoring.procedural_biome_service import (
            BiomeDefinition,
            BiomeSpecies,
            generate_noise_heightfield,
        )
        from tech_connector.game_engine.authoring.procedural_generation_service import (
            ProceduralGraph,
            ProceduralGraphCooker,
            attach_procedural_graph,
            create_scatter_graph,
        )
        from tech_connector.game_engine.authoring.procedural_layout_service import GrammarModule, ShapeGrammar
        from tech_connector.game_engine.authoring.procedural_task_graph_service import (
            ProceduralTaskCooker,
            ProceduralTaskGraph,
        )
        from tech_connector.game_engine.integration.procedural_transfer_service import build_procedural_transfer_manifest

        graphs = getattr(self, "_procedural_graphs", None)
        if graphs is None:
            graphs = self._procedural_graphs = {}
        results = getattr(self, "_procedural_results", None)
        if results is None:
            results = self._procedural_results = {}
        task_graphs = getattr(self, "_procedural_task_graphs", None)
        if task_graphs is None:
            task_graphs = self._procedural_task_graphs = {}
        task_results = getattr(self, "_procedural_task_results", None)
        if task_results is None:
            task_results = self._procedural_task_results = {}
        if getattr(self, "_procedural_graph_cooker", None) is None:
            self._procedural_graph_cooker = ProceduralGraphCooker()
        if getattr(self, "_procedural_task_cooker", None) is None:
            self._procedural_task_cooker = ProceduralTaskCooker(max_workers=4)

        def register_graph(graph: ProceduralGraph) -> dict[str, Any]:
            graphs[graph.graph_id] = graph
            self._active_procedural_graph_id = graph.graph_id
            return {
                "graph_id": graph.graph_id,
                "graph": graph.to_dict(),
                "message": f"Created editable procedural graph {graph.graph_id}.",
            }

        def active_graph() -> ProceduralGraph:
            graph_id = str(payload.get("graph_id") or getattr(self, "_active_procedural_graph_id", "") or "")
            graph = graphs.get(graph_id)
            if graph is None:
                raise KeyError("No matching procedural graph is active. Create a graph or provide graph_id.")
            self._active_procedural_graph_id = graph_id
            return graph

        def cook(graph: ProceduralGraph) -> Any:
            result = self._procedural_graph_cooker.cook(graph, output_node=str(payload.get("output_node") or ""))
            results[graph.graph_id] = result
            return result

        if command == "procedural.create_scatter_graph":
            graph = create_scatter_graph(
                assets=payload.get("assets") or ("Instance",),
                count=max(0, min(1_000_000, int(payload.get("count", 100)))),
                bounds_min=tuple(payload.get("bounds_min") or (-10.0, 0.0, -10.0)),
                bounds_max=tuple(payload.get("bounds_max") or (10.0, 0.0, 10.0)),
                seed=int(payload.get("seed", 0)),
                density=float(payload.get("density", 1.0)),
            )
            requested_id = str(payload.get("graph_id") or "").strip()
            if requested_id:
                graph.graph_id = requested_id
            return register_graph(graph)

        if command == "procedural.generate_terrain":
            width = int(payload.get("width", 64))
            depth = int(payload.get("depth", 64))
            if not 2 <= width <= 2048 or not 2 <= depth <= 2048 or width * depth > 4_000_000:
                raise ValueError("Procedural terrain dimensions must be 2-2048 with at most 4,000,000 samples.")
            terrain = generate_noise_heightfield(
                width,
                depth,
                cell_size=float(payload.get("cell_size", 1.0)),
                seed=int(payload.get("seed", 0)),
                amplitude=float(payload.get("amplitude", 10.0)),
                frequency=float(payload.get("frequency", 0.04)),
                octaves=int(payload.get("octaves", 5)),
                lacunarity=float(payload.get("lacunarity", 2.0)),
                gain=float(payload.get("gain", 0.5)),
                origin=tuple(payload.get("origin") or (0.0, 0.0, 0.0)),
            )
            graph = ProceduralGraph(
                name=str(payload.get("name") or "Terrain"),
                graph_id=str(payload.get("graph_id") or f"terrain_{int(payload.get('seed', 0))}"),
                seed=int(payload.get("seed", 0)),
            )
            graph.add_node(
                "terrain",
                "terrain_hydraulic_erosion",
                parameters={
                    "heightfield": terrain.to_dict(),
                    "iterations": max(0, int(payload.get("erosion_iterations", 0))),
                },
            )
            response = register_graph(graph)
            if bool(payload.get("cook", True)):
                response["cook"] = cook(graph).to_dict()
            return response

        if command == "procedural.erode_terrain":
            graph = active_graph()
            previous = results.get(graph.graph_id)
            heightfield = payload.get("heightfield")
            if heightfield is None and previous is not None:
                heightfield = previous.payload.metadata.get("heightfield")
            if heightfield is None:
                for node in reversed(list(graph.nodes.values())):
                    if isinstance(node.parameters.get("heightfield"), dict):
                        heightfield = node.parameters["heightfield"]
                        break
            if not isinstance(heightfield, dict):
                raise ValueError("Terrain erosion requires an active cooked terrain or serialized heightfield.")
            index = 1
            node_id = "erosion"
            while node_id in graph.nodes:
                index += 1
                node_id = f"erosion_{index}"
            graph.add_node(
                node_id,
                "terrain_hydraulic_erosion",
                parameters={
                    "heightfield": heightfield,
                    "iterations": max(0, int(payload.get("iterations", 32))),
                    "rainfall": float(payload.get("rainfall", 0.02)),
                    "evaporation": float(payload.get("evaporation", 0.08)),
                    "flow_rate": float(payload.get("flow_rate", 0.55)),
                    "sediment_capacity": float(payload.get("sediment_capacity", 1.5)),
                    "erosion_rate": float(payload.get("erosion_rate", 0.12)),
                    "deposition_rate": float(payload.get("deposition_rate", 0.18)),
                    "river_threshold": float(payload.get("river_threshold", 0.35)),
                },
            )
            result = cook(graph)
            return {"graph_id": graph.graph_id, "node_id": node_id, "cook": result.to_dict(), "message": "Eroded terrain and retained reusable flow fields."}

        if command == "procedural.generate_biome":
            graph_id = str(payload.get("terrain_graph_id") or getattr(self, "_active_procedural_graph_id", "") or "")
            terrain_result = results.get(graph_id)
            heightfield = payload.get("heightfield")
            if heightfield is None and terrain_result is not None:
                heightfield = terrain_result.payload.metadata.get("heightfield")
            if not isinstance(heightfield, dict):
                raise ValueError("Biome generation requires a cooked terrain graph or serialized heightfield.")
            species_rows = payload.get("species") or ({"asset": "Vegetation"},)
            species = tuple(BiomeSpecies(**dict(row)) if isinstance(row, dict) else BiomeSpecies(str(row)) for row in species_rows)
            biome = BiomeDefinition(
                name=str(payload.get("name") or "Biome"),
                species=species,
                samples_per_cell=max(0, int(payload.get("samples_per_cell", 1))),
                density=float(payload.get("density", 1.0)),
                seed=int(payload.get("seed", 0)),
                metadata=dict(payload.get("metadata") or {}),
            )
            graph = ProceduralGraph(
                name=biome.name,
                graph_id=str(payload.get("graph_id") or f"biome_{biome.seed}"),
                seed=biome.seed,
            )
            graph.add_node("biome", "biome_scatter", parameters={"heightfield": heightfield, "biome": biome.to_dict()})
            response = register_graph(graph)
            response["cook"] = cook(graph).to_dict()
            return response

        if command == "procedural.generate_spline_layout":
            control_points = tuple(tuple(float(axis) for axis in point[:3]) for point in (payload.get("control_points") or ((0, 0, 0), (10, 0, 0))))
            modules_data = payload.get("modules") or ({"symbol": "A", "asset": str(payload.get("asset") or "Module"), "length": float(payload.get("module_length", 1.0))},)
            modules = tuple(GrammarModule(**dict(row)) for row in modules_data)
            grammar = ShapeGrammar(
                axiom=tuple(payload.get("axiom") or (modules[0].symbol,)),
                modules=modules,
                productions=dict(payload.get("productions") or {}),
                seed=int(payload.get("seed", 0)),
                max_depth=int(payload.get("max_depth", 4)),
                max_modules=min(100_000, int(payload.get("max_modules", 10_000))),
                fit=str(payload.get("fit") or "repeat"),
            )
            graph = ProceduralGraph(
                name=str(payload.get("name") or "Spline Layout"),
                graph_id=str(payload.get("graph_id") or f"spline_{grammar.seed}"),
                seed=grammar.seed,
            )
            graph.add_node("layout", "shape_grammar_spline", parameters={"control_points": control_points, "closed": bool(payload.get("closed", False)), "grammar": grammar.to_dict()})
            response = register_graph(graph)
            response["cook"] = cook(graph).to_dict()
            return response

        if command == "procedural.create_mesh_graph":
            graph = ProceduralGraph(
                name=str(payload.get("name") or "Procedural Mesh"),
                graph_id=str(payload.get("graph_id") or "procedural_mesh"),
                seed=int(payload.get("seed", 0)),
            )
            primitive = str(payload.get("primitive") or "cube").lower()
            if primitive == "grid":
                graph.add_node("source", "mesh_grid", parameters={"name": str(payload.get("mesh_name") or "Grid"), "width": float(payload.get("width", 10.0)), "depth": float(payload.get("depth", 10.0)), "columns": int(payload.get("columns", 10)), "rows": int(payload.get("rows", 10))})
            elif primitive == "cube":
                graph.add_node("source", "mesh_cube", parameters={"name": str(payload.get("mesh_name") or "Cube"), "size": tuple(payload.get("size") or (1.0, 1.0, 1.0))})
            else:
                raise ValueError("Procedural mesh graph currently supports cube or grid sources.")
            previous = "source"
            for index, operation in enumerate(payload.get("operations") or (), 1):
                row = dict(operation or {})
                kind = str(row.pop("operation", "")).strip().lower()
                if kind not in {"mesh_transform", "mesh_extrude_faces", "mesh_triangulate"}:
                    raise ValueError(f"Unsupported procedural mesh operation: {kind}")
                node_id = str(row.pop("node_id", "") or f"operation_{index}")
                graph.add_node(node_id, kind, inputs=(previous,), parameters=row)
                previous = node_id
            response = register_graph(graph)
            response["cook"] = cook(graph).to_dict()
            return response

        if command == "procedural.cook_graph":
            graph = active_graph()
            result = cook(graph)
            return {"graph_id": graph.graph_id, "cook": result.to_dict(), "message": f"Cooked {graph.graph_id}; {sum(row.cache_hit for row in result.diagnostics)}/{len(result.diagnostics)} nodes reused cache."}

        if command == "procedural.cook_task_graph":
            graph_data = payload.get("task_graph")
            if isinstance(graph_data, dict):
                task_graph = ProceduralTaskGraph.from_dict(graph_data)
            else:
                task_id = str(payload.get("task_graph_id") or getattr(self, "_active_procedural_task_graph_id", "") or "procedural_tasks")
                task_graph = task_graphs.get(task_id)
                if task_graph is None:
                    task_graph = ProceduralTaskGraph(task_id)
                    task_graph.add_node("work", parameters={"attributes": dict(payload.get("attributes") or {})}, fan_out=max(1, int(payload.get("fan_out", 1))))
            task_graphs[task_graph.graph_id] = task_graph
            self._active_procedural_task_graph_id = task_graph.graph_id
            result = self._procedural_task_cooker.cook(task_graph, initial_attributes=dict(payload.get("initial_attributes") or {}))
            task_results[task_graph.graph_id] = result
            return {
                "task_graph_id": task_graph.graph_id,
                "output_node": result.output_node,
                "work_items": [asdict(item) for item in result.work_items],
                "diagnostics": [asdict(item) for item in result.diagnostics],
                "cache_hits": result.cache_hits,
                "message": f"Cooked {len(result.work_items)} procedural work items.",
            }

        if command == "procedural.attach_to_scene":
            graph = active_graph()
            result = results.get(graph.graph_id)
            if result is None and bool(payload.get("cook", True)):
                result = cook(graph)
            scene = getattr(self, "_procedural_scene_metadata", None)
            if not isinstance(scene, dict):
                scene = self._procedural_scene_metadata = {"metadata": {}}
            entry = attach_procedural_graph(scene, graph, result)
            return {"graph_id": graph.graph_id, "attachment": entry, "message": f"Attached editable graph {graph.graph_id} to the TC scene."}

        if command == "procedural.build_transfer_manifest":
            graph = active_graph()
            result = results.get(graph.graph_id) or cook(graph)
            target = str(payload.get("target") or payload.get("host") or "unreal")
            manifest = build_procedural_transfer_manifest(graph, result, target)
            return {"graph_id": graph.graph_id, "manifest": manifest, "message": f"Built {target} transfer manifest for {graph.graph_id}."}

        raise ValueError(f"Unsupported TC procedural command: {command}")

    def _execute_tc_simulation_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.runtime.tc_simulation_runtime_service import copy_simulation_world
        from tech_connector.game_engine.runtime.tc_simulation_service import (
            CurveFlowField,
            ForceField,
            create_breakable_solid_from_geometry,
            create_cloth_from_geometry,
            create_cloth_grid,
            create_fluid_from_geometry,
            create_particle_block,
            create_reformable_dough_from_geometry,
            create_soft_body_from_geometry,
            create_sparse_fire_volume,
        )

        if command == "simulation.create_physics_joint":
            from tech_connector.game_engine.authoring.tc_physics_joint_editor_service import PhysicsJointEditorModel

            model = getattr(self, "_physics_joint_editor_model", None) or PhysicsJointEditorModel(self._runtime_world_state)
            self._physics_joint_editor_model = model
            joint = model.create(
                str(payload.get("id") or f"Joint {len(model.joints) + 1}"),
                str(payload.get("first") or payload.get("body_a") or ""),
                str(payload.get("second") or payload.get("body_b") or ""),
                preset=str(payload.get("preset") or "weld"), settings=dict(payload.get("settings") or {}),
            )
            self._refresh_physics_joint_visual_guides()
            return {"ok": True, "command": command, "joint": copy.deepcopy(joint)}
        if command == "simulation.edit_physics_joints":
            from tech_connector.game_engine.authoring.tc_physics_joint_editor_service import PhysicsJointEditorModel

            model = getattr(self, "_physics_joint_editor_model", None) or PhysicsJointEditorModel(self._runtime_world_state)
            self._physics_joint_editor_model = model
            model.selected_ids = [str(value) for value in payload.get("joint_ids") or ()]
            changed = model.edit_selected(dict(payload.get("changes") or {}))
            self._refresh_physics_joint_visual_guides()
            return {"ok": changed > 0, "command": command, "changed_joint_count": changed}
        if command == "simulation.generate_ragdoll":
            from tech_connector.game_engine.authoring.tc_ragdoll_service import generate_ragdoll

            manifest = generate_ragdoll(
                self.editable_rig_graph, self._runtime_world_state,
                root_joint=str(payload.get("root_joint") or ""), density=float(payload.get("density", 985.0)),
                include_leaf_joints=bool(payload.get("include_leaf_joints", False)),
                actor=str(payload.get("actor") or ""),
                joint_selection=payload.get("joint_selection", "auto"),
                include_joints=payload.get("include_joints", ()),
                exclude_joints=payload.get("exclude_joints", ()),
            )
            self._refresh_physics_joint_visual_guides()
            skipped = len(manifest["joint_selection"]["skipped"])
            message = (f"Ragdoll has {len(manifest['body_names'])} bodies and "
                       f"{len(manifest['constraint_ids'])} constraints. Skipped {skipped} joints.")
            warnings = manifest.get("bind_check", {}).get("warnings", ())
            return {"ok": True, "command": command, "ragdoll": manifest,
                    "message": " ".join((message, *warnings))}
        if command == "simulation.build_physics_stress_scene":
            from tech_connector.game_engine.runtime.tc_physics_stress_service import audit_physics_stress_scene, build_physics_stress_scene

            world = build_physics_stress_scene(str(payload.get("scenario") or "chain"), int(payload.get("count", 1000)))
            if bool(payload.get("apply", False)):
                self._runtime_world_state = world
                self._physics_joint_editor_model = None
            return {"ok": True, "command": command, "audit": audit_physics_stress_scene(world), "applied": bool(payload.get("apply", False))}

        if command == "simulation.create_cloth":
            from tech_connector.game_engine.runtime.tc_cloth_authoring_service import (
                apply_cloth_property_maps,
                cloth_diagnostics,
                configure_cloth_collision_layers,
                configure_cloth_quality,
                create_cloth_seams,
            )

            material = str(payload.get("material") or "cotton")
            if payload.get("use_current_mesh"):
                topology, _colors, _proxies = self._canonical_mesh_topology()
                pinned_vertices = [int(value) for value in payload.get("pinned_vertices", ())]
                if not pinned_vertices and topology.vertices:
                    maximum_y = max(point[1] for point in topology.vertices)
                    tolerance = max(1.0e-5, (max(point[1] for point in topology.vertices) - min(point[1] for point in topology.vertices)) * 0.02)
                    candidates = [index for index, point in enumerate(topology.vertices) if maximum_y - point[1] <= tolerance]
                    pinned_vertices = candidates[: max(2, min(8, len(candidates)))]
                world = create_cloth_from_geometry(
                    topology.vertices,
                    topology.faces,
                    material=material,
                    pinned_vertices=pinned_vertices,
                    particle_radius=float(payload.get("particle_radius", 0.02)),
                    tear_threshold=float(payload.get("tear_threshold", 0.0)),
                )
            else:
                world = create_cloth_grid(
                    int(payload.get("columns", 12)), int(payload.get("rows", 12)),
                    spacing=float(payload.get("spacing", 0.08)), material=material,
                )
            configure_cloth_quality(
                world, str(payload.get("quality_profile") or "realtime"),
                collision_thickness_scale=float(payload.get("collision_thickness_scale", 1.0)),
                strain_warning=float(payload.get("strain_warning", 1.15)),
            )
            if isinstance(payload.get("property_maps"), dict):
                apply_cloth_property_maps(world, payload["property_maps"])
            if payload.get("seam_pairs"):
                create_cloth_seams(
                    world, payload["seam_pairs"],
                    compliance=float(payload.get("seam_compliance", 1.0e-8)),
                    break_threshold=float(payload.get("seam_break_threshold", 0.0)),
                )
            if payload.get("collision_layers") is not None:
                configure_cloth_collision_layers(
                    world, payload["collision_layers"],
                    priorities=payload.get("collision_priorities", ()),
                    mode=str(payload.get("collision_layer_mode") or "all"),
                )
            self._install_simulation_world(world, material)
            return {
                "message": f"Created {material} cloth with {len(world.particles)} particles and {len(world.constraints)} constraints.",
                "cloth": cloth_diagnostics(world),
                "quality_profile": world.cloth_settings.get("quality_profile", "realtime"),
                "painted_controls": list(world.cloth_settings.get("painted_controls", [])),
            }
        if command == "simulation.add_effect_jiggle":
            if self.simulation_world is None or self.simulation_world.effect_system is None:
                raise ValueError("Create an effect before adding effect jiggle.")
            from tech_connector.game_engine.runtime.tc_effect_system_service import add_effect_jiggle

            emitter_id = str(payload.get("emitter_id") or self.simulation_world.effect_system.emitters[0].emitter_id)
            result = add_effect_jiggle(
                self.simulation_world.effect_system,
                emitter_id,
                stiffness=float(payload.get("stiffness", 35.0)),
                damping=float(payload.get("damping", 8.0)),
                influence=float(payload.get("influence", 1.0)),
                max_offset=float(payload.get("max_offset", 1.0)),
                target=tuple(payload["target"]) if payload.get("target") is not None else None,
            )
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            return {"emitter_id": emitter_id, "module": asdict(result), "message": f"Added jiggle to effect emitter {emitter_id}."}
        if command == "simulation.create_fluid":
            material = str(payload.get("material") or "water")
            dimensions = tuple(int(value) for value in payload.get("dimensions", (4, 4, 4)))
            world = create_particle_block(dimensions, material=material)
            self._install_simulation_world(world, material)
            return {"message": f"Created {material} particle fluid with {len(world.particles)} particles."}
        if command in {"simulation.create_soft_body", "simulation.create_breakable_solid"}:
            topology, _colors, _proxies = self._canonical_mesh_topology()
            material = str(payload.get("material") or ("jello" if command.endswith("soft_body") else "glass"))
            if command == "simulation.create_soft_body":
                world = create_soft_body_from_geometry(
                    topology.vertices, topology.faces, material=material,
                    volume_compliance=float(payload.get("volume_compliance", 2.0e-7)),
                )
            else:
                world = create_breakable_solid_from_geometry(topology.vertices, topology.faces, material=material)
            self._install_simulation_world(world, material)
            return {
                "message": f"Converted current mesh to {material}: {len(world.particles)} particles, "
                           f"{len(world.volume_constraints)} volume constraints.",
                "particle_count": len(world.particles),
            }
        if command == "simulation.fill_geometry_fluid":
            topology, _colors, _proxies = self._canonical_mesh_topology()
            material = str(payload.get("material") or "soup")
            if topology.vertices:
                extents = [
                    max(point[axis] for point in topology.vertices) - min(point[axis] for point in topology.vertices)
                    for axis in range(3)
                ]
                default_spacing = max(0.02, max(extents) / 11.0)
            else:
                default_spacing = 0.08
            world = create_fluid_from_geometry(
                topology.vertices, topology.faces,
                material=material,
                spacing=float(payload.get("spacing", default_spacing)),
                max_particles=int(payload.get("max_particles", 4096)),
            )
            self._install_simulation_world(world, material)
            return {"message": f"Filled current mesh with {len(world.particles)} {material} particles."}
        if command == "simulation.create_reformable_dough":
            topology, _colors, _proxies = self._canonical_mesh_topology()
            extents = [
                max(point[axis] for point in topology.vertices) - min(point[axis] for point in topology.vertices)
                for axis in range(3)
            ] if topology.vertices else [0.8]
            spacing = float(payload.get("spacing", max(0.025, max(extents) / 10.0)))
            material = str(payload.get("material") or "playdoh")
            world = create_reformable_dough_from_geometry(
                topology.vertices, topology.faces,
                spacing=spacing,
                max_particles=int(payload.get("max_particles", 4096)),
                material=material,
            )
            self._install_simulation_world(world, material)
            return {
                "message": f"Created reformable {material}: {len(world.particles)} particles and "
                           f"{len(world.constraints)} plastic bonds.",
                "particle_count": len(world.particles),
                "bond_count": len(world.constraints),
            }
        if command == "simulation.create_volume":
            preset = str(payload.get("preset") or payload.get("material") or "fire")
            world = create_sparse_fire_volume(plasma=preset == "plasma")
            self._install_simulation_world(world, preset)
            return {"message": f"Created sparse {preset} volume."}
        if command == "simulation.create_effect":
            from tech_connector.game_engine.runtime.tc_effect_system_service import create_effect_world

            preset = str(payload.get("preset") or "sparks")
            world = create_effect_world(
                preset,
                quality=str(payload.get("quality") or "high"),
                seed=int(payload.get("seed", 1)),
            )
            self._install_simulation_world(world, preset)
            return {
                "message": f"Created {world.effect_system.name} with {len(world.effect_system.emitters)} modular emitters.",
                "effect_system": world.effect_system.to_dict(),
            }
        if command == "simulation.set_effect_renderer":
            if self.simulation_world is None or self.simulation_world.effect_system is None:
                raise ValueError("Create an FX system before assigning its particle renderer.")
            from tech_connector.game_engine.runtime.tc_effect_system_service import set_emitter_renderer

            topology, _colors, _proxies = self._canonical_mesh_topology()
            system = self.simulation_world.effect_system
            emitter_id = str(payload.get("emitter_id") or system.emitters[0].emitter_id)
            renderer = set_emitter_renderer(
                system, emitter_id, str(payload.get("renderer_type") or "mesh"),
                asset_id=str(payload.get("asset_id") or getattr(self.mesh, "name", "TC_Local_Mesh")),
                renderer_parameters={
                    "source_vertex_count": len(topology.vertices),
                    "source_face_count": len(topology.faces),
                    "source_vertices": [tuple(point) for point in topology.vertices],
                    "source_faces": [tuple(face) for face in topology.faces],
                    **dict(payload.get("renderer_parameters") or {}),
                },
            )
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            return {"message": f"Emitter {emitter_id} now renders with the current mesh.", "renderer": renderer}
        if command == "simulation.set_effect_parameter":
            if self.simulation_world is None or self.simulation_world.effect_system is None:
                raise ValueError("Create an FX system before editing its parameters.")
            from tech_connector.game_engine.runtime.tc_effect_system_service import set_effect_parameter

            value = set_effect_parameter(
                self.simulation_world.effect_system,
                str(payload.get("path") or ""), payload.get("value"),
            )
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            runtime = getattr(self, "simulation_runtime", None)
            path = payload.get("path")
            if (runtime is not None and runtime.world is self.simulation_world
                    and path in {"backend_preference", "solver_profile", "quality"}):
                self.compiled_simulation_ir = runtime.refresh_execution_plan(use_effect_quality=path == "quality")
            return {"message": f"Updated live effect parameter {payload.get('path')}.", "value": value}
        if command == "simulation.bake_effect":
            if self.simulation_world is None or self.simulation_world.effect_system is None:
                raise ValueError("Create an FX system before baking it.")
            start_frame = int(payload.get("start_frame", 1))
            end_frame = int(payload.get("end_frame", 120))
            frame_rate = float(payload.get("frame_rate", self.simulation_frame_rate))
            if bool(payload.get("blocking", False)):
                from tech_connector.game_engine.runtime.tc_effect_system_service import bake_effect_system

                cache = bake_effect_system(
                    self.simulation_world,
                    start_frame=start_frame,
                    end_frame=end_frame,
                    frame_rate=frame_rate,
                )
                self.simulation_cache = cache
                return {"message": f"Baked {len(cache.frames)} effect frames.", "cache": cache.to_dict()}
            return self.start_effect_bake(
                start_frame=start_frame,
                end_frame=end_frame,
                frame_rate=frame_rate,
            )
        if command == "simulation.renderer_stats":
            gpu = getattr(self, "gpu_viewport", None)
            stats = {
                "total_rendered": 0,
                "draw_calls": 0,
                "total_upload_ms": 0.0,
                "upload_ema_ms": 0.0,
                **(dict(getattr(gpu, "effect_stats", {}) or {}) if gpu is not None else {}),
            }
            return {
                "message": (
                    f"FX renderer: {int(stats.get('total_rendered', 0))} particles, "
                    f"{int(stats.get('draw_calls', 0))} draw calls, "
                    f"{float(stats.get('total_upload_ms', 0.0)):.2f} ms upload."
                ),
                "stats": stats,
            }
        if command == "simulation.configure_renderer_budget":
            gpu = getattr(self, "gpu_viewport", None)
            if gpu is not None:
                budget = gpu.configure_effect_budget(
                    target_upload_ms=payload.get("target_upload_ms"),
                    particle_budget=payload.get("particle_budget"),
                    mesh_instance_budget=payload.get("mesh_instance_budget"),
                    cull_distance=payload.get("cull_distance"),
                    adaptive=payload.get("adaptive"),
                )
                message = "Updated the live FX renderer budget."
            else:
                budget = dict(self._effect_renderer_budget)
                if payload.get("target_upload_ms") is not None:
                    budget["target_upload_ms"] = max(0.25, min(33.0, float(payload["target_upload_ms"])))
                if payload.get("particle_budget") is not None:
                    budget["particle_budget_per_stream"] = max(100, min(100000, int(payload["particle_budget"])))
                if payload.get("mesh_instance_budget") is not None:
                    budget["mesh_instance_budget"] = max(100, min(250000, int(payload["mesh_instance_budget"])))
                if payload.get("cull_distance") is not None:
                    budget["cull_distance"] = max(0.0, min(100000.0, float(payload["cull_distance"])))
                if payload.get("adaptive") is not None:
                    budget["adaptive"] = bool(payload["adaptive"])
                message = "Stored the FX renderer budget; it will apply when the GPU viewport is available."
            self._effect_renderer_budget = dict(budget)
            return {"message": message, "budget": budget}
        if command == "simulation.create_deformable_surface":
            from tech_connector.game_engine.runtime.tc_deformable_surface_service import DeformableSurface
            from tech_connector.game_engine.runtime.tc_simulation_service import SimulationWorld

            if self.simulation_world is None:
                self._install_simulation_world(SimulationWorld(fields=[]), "reactive surface")
            surface = DeformableSurface(
                material=str(payload.get("material") or "snow"),
                origin=tuple(float(value) for value in payload.get("origin", (-2.0, 0.0, -2.0))),
                cell_size=float(payload.get("cell_size", 0.08)),
                columns=int(payload.get("columns", 50)), rows=int(payload.get("rows", 50)),
            )
            self.simulation_world.deformable_surfaces.append(surface)
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            return {"message": f"Created reactive {surface.material} surface.", "surface": surface.to_dict()}
        if command in {"simulation.apply_footprint", "simulation.apply_projectile"}:
            if self.simulation_world is None or not self.simulation_world.deformable_surfaces:
                raise ValueError("Create a reactive surface before applying contacts.")
            surface = self.simulation_world.deformable_surfaces[0]
            position = tuple(float(value) for value in payload.get("position", (0.0, 0.0, 0.0)))
            if command == "simulation.apply_footprint":
                mark = surface.apply_footprint(
                    position, size=tuple(float(value) for value in payload.get("size", (0.28, 0.12))),
                    depth=float(payload.get("depth", 0.045)), rotation=float(payload.get("rotation", 0.0)),
                    tread=payload.get("tread"),
                )
            else:
                mark = surface.apply_projectile(
                    position, tuple(float(value) for value in payload.get("direction", (0.0, -1.0, 0.0))),
                    energy=float(payload.get("energy", 8.0)), radius=float(payload.get("radius", 0.015)),
                    thickness=float(payload.get("thickness", 0.1)),
                )
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()
            return {"message": f"Applied {mark.kind} to {surface.material}.", "mark": asdict(mark)}
        if command == "simulation.step":
            count = max(1, int(payload.get("frames", 1)))
            result = {}
            for _index in range(count):
                result = self.step_active_simulation()
            return result
        if command == "simulation.add_geometry_collider":
            return self.add_current_mesh_as_simulation_collider()
        if command == "simulation.add_geometry_emitter":
            return self.add_current_mesh_as_simulation_emitter(str(payload.get("material") or "water"))
        if command == "simulation.paint_emission_source":
            topology, _colors, _proxies = self._canonical_mesh_topology()
            influence_map = self.deformation_weight_map("emission_source")
            self.push_viewer_undo_state("Paint emission source")
            changed: list[int] = []
            if payload.get("values") is not None:
                values = [max(0.0, min(1.0, float(value))) for value in payload.get("values", ())]
                if len(values) != len(topology.vertices):
                    raise ValueError("Emission source values must match the current mesh vertex count.")
                changed = [index for index, (old, new) in enumerate(zip(influence_map.values, values)) if abs(old - new) > 1.0e-12]
                if changed:
                    influence_map.values = values
                    influence_map.revision += 1
            elif payload.get("center") is not None:
                changed = influence_map.paint(
                    topology.vertices,
                    tuple(float(value) for value in payload["center"][:3]),
                    float(payload.get("radius", 1.0)),
                    value=float(payload.get("value", 1.0)),
                    strength=float(payload.get("strength", 1.0)),
                    hardness=float(payload.get("hardness", 0.5)),
                    mode=str(payload.get("mode") or "replace"),
                )
            self._sync_deformation_weight_map_contract("emission_source", influence_map)
            self._select_deformation_paint_target("emission_source", "Emission Source")
            return {
                "message": "Emission Source paint mode is active." if not changed else f"Painted emission source on {len(changed)} vertices.",
                "changed_vertices": sorted(set(changed)),
                "map": influence_map.to_dict(),
            }
        if command == "simulation.add_gravity_source":
            if self.simulation_world is None:
                raise ValueError("Create a simulation before adding a custom gravity source.")
            self.simulation_world.fields.append(ForceField(
                "gravity_source",
                vector=(float(payload.get("softening", 0.05)), 0.0, 0.0),
                center=tuple(float(value) for value in payload.get("center", (0.0, 0.0, 0.0))),
                strength=float(payload.get("strength", 9.81)),
                radius=float(payload.get("radius", 0.0)),
            ))
            return {"message": "Added inverse-square gravity source."}
        if command == "simulation.add_force_field":
            if self.simulation_world is None:
                raise ValueError("Create a simulation before adding a physics field.")
            field_type = str(payload.get("field_type") or "wind").lower()
            supported = {
                "gravity", "wind", "uniform", "gravity_source", "point_gravity", "radial",
                "repulsor", "attractor", "vortex", "turbulence", "drag", "linear_drag",
                "quadratic_drag", "buoyancy",
            }
            if field_type not in supported:
                raise ValueError(f"Unsupported physics field type: {field_type}")
            physics_field = ForceField(
                field_type=field_type,
                vector=tuple(float(value) for value in payload.get("vector", (0.0, 1.0, 0.0))[:3]),
                center=tuple(float(value) for value in payload.get("center", (0.0, 0.0, 0.0))[:3]),
                strength=float(payload.get("strength", 1.0)), radius=float(payload.get("radius", 0.0)),
                seed=int(payload.get("seed", 1)), enabled=bool(payload.get("enabled", True)),
                inner_radius=float(payload.get("inner_radius", 0.0)),
                falloff_power=float(payload.get("falloff_power", 1.0)),
                max_acceleration=float(payload.get("max_acceleration", 0.0)),
                drag=float(payload.get("drag", 0.0)),
                gust_strength=float(payload.get("gust_strength", 0.0)),
                frequency=float(payload.get("frequency", 1.0)),
                noise_scale=float(payload.get("noise_scale", 1.0)),
                ambient_density=float(payload.get("ambient_density", 1.225)),
            )
            self.simulation_world.fields.append(physics_field)
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            return {
                "message": f"Added {field_type.replace('_', ' ')} physics field.",
                "field": asdict(physics_field),
            }
        if command == "simulation.add_curve_flow":
            if self.simulation_world is None:
                raise ValueError("Create a simulation before adding curve flow.")
            points = payload.get("points") or ((-1.2, 0.6, 0.0), (-0.5, 1.0, 0.5), (0.5, 1.0, -0.5), (1.2, 0.6, 0.0))
            curve = CurveFlowField(
                [tuple(float(value) for value in point[:3]) for point in points],
                flow_strength=float(payload.get("flow_strength", 8.0)),
                attraction_strength=float(payload.get("attraction_strength", 12.0)),
                radius=float(payload.get("radius", 1.0)),
                falloff_power=float(payload.get("falloff_power", 1.0)),
                closed=bool(payload.get("closed", False)),
            )
            self.simulation_world.curve_fields.append(curve)
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            return {"message": f"Added curve flow with {len(curve.points)} control points."}
        if command == "simulation.add_temperature_source":
            if self.simulation_world is None:
                raise ValueError("Create a simulation before adding a temperature source.")
            rate = float(payload.get("temperature_rate", 2200.0))
            self.simulation_world.fields.append(ForceField(
                "heat" if rate >= 0.0 else "cold",
                center=tuple(float(value) for value in payload.get("center", (0.0, 0.0, 0.0))),
                strength=rate,
                radius=float(payload.get("radius", 2.0)),
            ))
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            return {"message": f"Added {'heat' if rate >= 0.0 else 'cold'} field at the origin."}
        if command == "simulation.start_cache_capture":
            return self.start_simulation_cache_capture(payload.get("frame_rate"))
        if command == "simulation.stop_cache_capture":
            return self.stop_simulation_cache_capture()
        if command == "simulation.build_transfer_manifest":
            if self.simulation_world is None or self.simulation_cache is None:
                raise ValueError("Create a simulation, start cache capture, step the simulation and stop capture before transfer.")
            from tech_connector.game_engine.runtime.tc_simulation_transfer_service import build_simulation_transfer_manifest

            manifest = build_simulation_transfer_manifest(
                self.simulation_world, self.simulation_cache, str(payload.get("target") or "generic"),
                prefer_live=bool(payload.get("prefer_live", True)),
            ).to_dict()
            return {"manifest": manifest, "message": f"Built {manifest['target']} simulation transfer manifest."}
        if command == "simulation.create_data_channel":
            if self.simulation_world is None or self.simulation_world.effect_system is None:
                raise ValueError("Create an effect system before adding an FX data channel.")
            from tech_connector.game_engine.runtime.tc_fx_data_channel_service import (
                FxChannelField, FxDataChannel, FxDataChannelSchema, impact_data_channel,
            )

            channel_id = str(payload.get("channel_id") or "fx.impacts")
            if payload.get("fields"):
                fields = tuple(FxChannelField(
                    str(item["name"]), str(item["value_type"]), item.get("default"),
                    bool(item.get("required", True)), str(item.get("semantic") or ""),
                ) for item in payload["fields"])
                channel = FxDataChannel(FxDataChannelSchema(
                    channel_id, fields, int(payload.get("capacity", 4096)),
                    str(payload.get("scope") or "world"), int(payload.get("retention_ticks", 2)),
                    str(payload.get("overflow_policy") or "drop_oldest"),
                ))
            else:
                channel = impact_data_channel(channel_id, capacity=int(payload.get("capacity", 8192)))
            self.simulation_world.effect_system.data_channels[channel_id] = channel
            self.simulation_initial_world = copy_simulation_world(self.simulation_world)
            runtime = getattr(self, "simulation_runtime", None)
            if runtime is not None and runtime.world is self.simulation_world:
                self.compiled_simulation_ir = runtime.refresh_execution_plan()
            return {"channel": channel.to_dict(), "message": f"Created typed FX data channel {channel_id}."}
        if command == "simulation.publish_data_channel":
            runtime = getattr(self, "simulation_runtime", None)
            if runtime is None:
                raise ValueError("Create a running effect before publishing FX data.")
            channel_id = str(payload.get("channel_id") or "fx.impacts")
            tick = int(payload.get("tick", runtime.tick_index + 1))
            queued = runtime.queue_data_channel(channel_id, dict(payload.get("values") or {}), tick=tick)
            return {"channel_id": channel_id, "tick": queued.tick,
                    "message": f"Queued {channel_id} payload for simulation tick {queued.tick}."}
        if command == "simulation.inspect_fx_profiler":
            runtime = getattr(self, "simulation_runtime", None)
            if runtime is None:
                raise ValueError("Create and step a simulation before inspecting its profiler.")
            system = runtime.world.effect_system
            report = {
                "compiled_backend": runtime.compiled.backend.backend_id,
                "execution_backend": runtime.compiled.metadata["actual_backend"],
                "planned_backend": runtime.compiled.metadata["planned_backend"],
                "execution_state": runtime.compiled.metadata["execution_state"],
                "gpu_resident": bool(runtime.compiled.metadata.get("gpu_resident", False)),
                "last_execution": dict(runtime.compiled.metadata.get("last_execution") or {}),
                "history": list(runtime.compiled.metadata.get("execution_history") or []),
                "data_channels": {key: value.statistics() for key, value in
                                  (getattr(system, "data_channels", {}) or {}).items()},
                "effect_metrics": dict(getattr(system, "performance_metrics", {}) or {}),
            }
            if report["execution_state"] == "failed":
                message = "Simulation failed. " + runtime.compiled.metadata.get("execution_error", "")
            elif report["execution_backend"] is None:
                message = f"Planned solver is {report['planned_backend']}. Step the simulation for measurements."
            else:
                message = f"Last step ran on {report['execution_backend']}. GPU resident={report['gpu_resident']}."
            return {"profiler": report, "message": message}
        if command in {"simulation.compile_runtime_profile", "simulation.inspect_execution_plan"}:
            if self.simulation_world is None:
                raise ValueError("Create a simulation before compiling a runtime profile.")
            from tech_connector.game_engine.runtime.tc_simulation_ir_service import compile_simulation_world

            profile = str(payload.get("profile") or getattr(getattr(self.simulation_world, "effect_system", None), "quality", "realtime"))
            if profile not in {"cinematic", "photoreal", "realtime", "mobile", "toony", "stylized", "retro"}:
                profile = "realtime"
            if command == "simulation.compile_runtime_profile" or not hasattr(self, "compiled_simulation_ir"):
                self.compiled_simulation_ir = compile_simulation_world(
                    self.simulation_world,
                    profile=profile,
                    backend=str(payload.get("backend") or "auto"),
                )
            compiled = self.compiled_simulation_ir
            summary = {
                "profile": compiled.profile.name,
                "backend": compiled.backend.backend_id,
                "domains": list(compiled.domains),
                "stages": [stage.stage_id for stage in compiled.stages],
                "outputs": list(compiled.outputs),
                "diagnostics": list(compiled.diagnostics),
                "target_frame_ms": compiled.profile.target_frame_ms,
                "particle_budget": compiled.metadata["particle_budget"],
                "execution_backend": compiled.metadata.get("execution_backend", "reference_cpu"),
                "execution_state": compiled.metadata["execution_state"],
                "planned_backend": compiled.metadata["planned_backend"],
                "actual_backend": compiled.metadata["actual_backend"],
                "gpu_resident": bool(compiled.metadata.get("gpu_resident", False)),
                "resources": [resource.resource_id for resource in compiled.resources],
                "last_execution": dict(compiled.metadata.get("last_execution") or {}),
            }
            fallback = next((item["message"] for item in compiled.diagnostics if item.get("severity") == "warning"), "")
            return {
                "execution_plan": summary,
                "message": (
                    f"{compiled.profile.name.title()} plan: {compiled.backend.backend_id}, "
                    f"{len(compiled.stages)} stages, {compiled.profile.target_frame_ms:g} ms simulation target."
                    + (f" {fallback}" if fallback else "")
                ),
            }
        raise ValueError(f"No TC-native simulation executor is registered for {command}.")

    def _execute_tc_animation_command(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        from tech_connector.game_engine.authoring.tc_animation_take_service import (
            add_animation_layer,
            create_take,
            set_keyframe,
        )

        from tech_connector.game_engine.authoring.animation_assistant_service import (
            apply_assisted_pose,
            preview_assisted_pose,
            undo_assisted_pose,
        )
        from tech_connector.game_engine.authoring.animation_learning_service import (
            apply_learned_inbetweens,
            generate_learned_inbetweens,
            preview_learned_assisted_pose,
            train_animation_learning_model,
            train_temporal_animation_model,
            predict_temporal_animation,
            generate_temporal_animation,
            apply_temporal_animation,
            solve_multi_actor_interactions,
        )

        def current_pose() -> dict[str, list[float]]:
            explicit = payload.get("pose")
            if isinstance(explicit, dict):
                return {str(key): list(value) for key, value in explicit.items()}
            result = {}
            for node_id, node in self.editable_rig_graph.nodes.items():
                attributes = dict(node.get("attributes") or {})
                value = attributes.get("translate", (0.0, 0.0, 0.0))
                if isinstance(value, (list, tuple)) and len(value) >= 3:
                    result[str(node_id)] = [float(value[0]), float(value[1]), float(value[2])]
            return result

        if command == "animation.assist_preview":
            preview = preview_assisted_pose(
                current_pose(), pins=payload.get("pins") or (), chains=payload.get("chains") or (),
                masses=payload.get("masses") if isinstance(payload.get("masses"), dict) else None,
                pelvis_control=str(payload.get("pelvis_control") or ""),
                balance=float(payload.get("balance", 1.0)),
                ground_tolerance=float(payload.get("ground_tolerance", 0.02)),
            )
            self._animation_assist_preview = preview
            return {**preview, "message": (
                f"Assisted-pose preview changed {preview['metrics']['changed_controls']} control(s); "
                f"{preview['status'].replace('_', ' ')}. Review before applying."
            )}
        if command == "animation.learn_model":
            model = train_animation_learning_model(
                payload.get("pose_examples") or (),
                motion_examples=payload.get("motion_examples") or (),
                anchor_control=str(payload.get("anchor_control") or "hips"),
                style=str(payload.get("style") or "general"),
            )
            self._animation_learning_model = model
            return {**model, "message": (
                f"Learned {model['style']} animation from {model['pose_example_count']} pose(s) "
                f"and {model['motion_example_count']} motion example(s)."
            )}
        if command == "animation.learned_pose_preview":
            model = payload.get("model") or getattr(self, "_animation_learning_model", None)
            if not isinstance(model, dict):
                raise ValueError("Train or provide an animation learning model first.")
            preview = preview_learned_assisted_pose(
                model, current_pose(), payload.get("sparse_targets") or {},
                pins=payload.get("pins") or (), chains=payload.get("chains") or (),
                locked_controls=payload.get("locked_controls") or (),
                pelvis_control=str(payload.get("pelvis_control") or ""),
                strength=float(payload.get("strength", 0.8)),
                neighbors=int(payload.get("neighbors", 4)),
                masses=payload.get("masses") if isinstance(payload.get("masses"), dict) else None,
            )
            self._animation_assist_preview = preview
            return {**preview, "message": (
                f"Learned pose preview is ready at {preview['learning']['confidence']:.0%} confidence."
            )}
        if command == "animation.inbetween_preview":
            model = payload.get("model") or getattr(self, "_animation_learning_model", None)
            if not isinstance(model, dict):
                raise ValueError("Train or provide an animation learning model first.")
            generation = generate_learned_inbetweens(
                model, payload.get("start_pose") or {}, payload.get("end_pose") or {},
                frame_count=int(payload.get("frame_count", 12)),
                contact_holds=payload.get("contact_holds") if isinstance(payload.get("contact_holds"), dict) else None,
            )
            self._animation_inbetween_generation = generation
            return {**generation, "message": (
                f"Generated {generation['frame_count']} reviewed inbetween frame(s); apply to write a new layer."
            )}
        if command == "animation.train_temporal_model":
            model = train_temporal_animation_model(
                payload.get("examples") or (), anchor_control=str(payload.get("anchor_control") or "hips"),
                timing_profile=payload.get("timing_profile") or (),
            )
            self._animation_temporal_model = model
            return {**model, "message": f"Learned {len(model['examples'])} transform, style, trajectory, and contact example(s)."}
        if command == "animation.temporal_pose_preview":
            model = payload.get("model") or getattr(self, "_animation_temporal_model", None)
            if not isinstance(model, dict): raise ValueError("Train or provide a temporal animation model first.")
            prediction = predict_temporal_animation(
                model, current_pose(), payload.get("sparse_targets") or {},
                base_rotations=payload.get("base_rotations"), rotation_targets=payload.get("rotation_targets"),
                desired_style=payload.get("desired_style"), desired_trajectory=payload.get("desired_trajectory") or (),
                environment_colliders=payload.get("environment_colliders") or (), control_radii=payload.get("control_radii"),
                locked_controls=payload.get("locked_controls") or (), neighbors=int(payload.get("neighbors", 4)),
                strength=float(payload.get("strength", 1.0)), neural_model_path=payload.get("neural_model_path"),
                neural_manifest=payload.get("neural_manifest"),
            )
            self._animation_temporal_prediction = prediction
            return {**prediction, "message": f"Temporal pose preview is ready at {prediction['confidence']:.0%} confidence."}
        if command == "animation.temporal_inbetween_preview":
            model = payload.get("model") or getattr(self, "_animation_temporal_model", None)
            if not isinstance(model, dict): raise ValueError("Train or provide a temporal animation model first.")
            generation = generate_temporal_animation(
                model, payload.get("start_pose") or {}, payload.get("end_pose") or {}, frame_count=int(payload.get("frame_count", 12)),
                start_rotations=payload.get("start_rotations"), end_rotations=payload.get("end_rotations"),
                trajectory=payload.get("trajectory") or (), root_control=str(payload.get("root_control") or "hips"),
                contact_holds=payload.get("contact_holds"),
            )
            self._animation_temporal_generation = generation
            return {**generation, "message": f"Generated {generation['frame_count']} temporal transform frame(s); review before applying."}
        if command == "animation.solve_interactions":
            result = solve_multi_actor_interactions(payload.get("actor_poses") or {}, payload.get("constraints") or (), iterations=int(payload.get("iterations", 6)))
            return {**result, "message": f"Solved {result['constraint_count']} character/prop contact constraint(s)."}
        if command == "animation.assist_undo":
            receipt = payload.get("receipt") or getattr(self, "_animation_assist_receipt", None)
            if not isinstance(receipt, dict):
                raise ValueError("There is no applied animation-assistant result to undo.")
            result = undo_assisted_pose(self.editable_rig_graph, receipt)
            self._animation_assist_receipt = None
            self.refresh_scene_outliner()
            return {**result, "message": "Restored animation state from before the assisted pose."}

        self.push_rig_undo_state(command)
        if command == "animation.create_take":
            take_id = create_take(
                self.editable_rig_graph,
                str(payload.get("name") or "Take"),
                start_frame=int(payload.get("start_frame", 1)),
                end_frame=int(payload.get("end_frame", 120)),
                frame_rate=float(payload.get("frame_rate", 24.0)),
                timecode_start=str(payload.get("timecode_start") or "00:00:00:00"),
            )
            self.active_animation_take_id = take_id
            self.refresh_scene_outliner()
            return {"take_id": take_id, "message": f"Created animation take {payload.get('name') or 'Take'}."}

        take_id = str(payload.get("take_id") or self.active_animation_take_id)
        if not take_id:
            take_id = create_take(
                self.editable_rig_graph,
                "Take 001",
                start_frame=int(getattr(self, "_dcc_timeline_frame_start", 1)),
                end_frame=int(getattr(self, "_dcc_timeline_frame_end", 120)),
            )
            self.active_animation_take_id = take_id
        if command == "animation.add_layer":
            layer = add_animation_layer(
                self.editable_rig_graph,
                take_id,
                str(payload.get("name") or "Layer"),
                weight=float(payload.get("weight", 1.0)),
                additive=bool(payload.get("additive", True)),
            )
            self.refresh_scene_outliner()
            return {"take_id": take_id, "layer": layer, "message": f"Added animation layer {layer}."}
        if command == "animation.assist_apply":
            preview = payload.get("preview") or getattr(self, "_animation_assist_preview", None)
            if not isinstance(preview, dict):
                raise ValueError("Preview an assisted pose before applying it.")
            receipt = apply_assisted_pose(
                self.editable_rig_graph, take_id, preview,
                frame=int(payload.get("frame", getattr(self, "_current_dcc_frame", 1))),
                current_pose=current_pose(),
                layer_name=str(payload.get("layer_name") or "Animation Assistant"),
            )
            self._animation_assist_receipt = receipt
            self.refresh_scene_outliner()
            return {**receipt, "message": (
                f"Applied assisted pose to {receipt['layer']} with {receipt['key_count']} key value(s)."
            )}
        if command == "animation.inbetween_apply":
            generation = payload.get("generation") or getattr(self, "_animation_inbetween_generation", None)
            if not isinstance(generation, dict):
                raise ValueError("Preview AI inbetweens before applying them.")
            receipt = apply_learned_inbetweens(
                self.editable_rig_graph, take_id, generation,
                start_frame=int(payload.get("start_frame", getattr(self, "_current_dcc_frame", 1))),
                current_start_pose=payload.get("current_start_pose") or {},
                current_end_pose=payload.get("current_end_pose") or {},
                layer_name=str(payload.get("layer_name") or "AI Inbetweening"),
            )
            self._animation_assist_receipt = receipt
            self.refresh_scene_outliner()
            return {**receipt, "message": (
                f"Applied {receipt['frame_count']} AI inbetween frame(s) to {receipt['layer']}."
            )}
        if command == "animation.temporal_inbetween_apply":
            generation = payload.get("generation") or getattr(self, "_animation_temporal_generation", None)
            if not isinstance(generation, dict): raise ValueError("Preview temporal inbetweens before applying them.")
            receipt = apply_temporal_animation(
                self.editable_rig_graph, take_id, generation,
                start_frame=int(payload.get("start_frame", getattr(self, "_current_dcc_frame", 1))),
                current_start_pose=payload.get("current_start_pose") or {}, current_end_pose=payload.get("current_end_pose") or {},
                layer_name=str(payload.get("layer_name") or "AI Temporal Animation"),
            )
            self._animation_assist_receipt = receipt; self.refresh_scene_outliner()
            return {**receipt, "message": f"Applied {receipt['frame_count']} temporal frame(s) to {receipt['layer']}."}
        if command != "animation.set_keyframe":
            raise ValueError(f"No TC-native animation executor is registered for {command}.")

        node_ids = [str(value) for value in payload.get("node_ids", ())]
        if payload.get("node_id"):
            node_ids.append(str(payload["node_id"]))
        node_ids = list(dict.fromkeys(node_ids or self.selected_local_rig_node_ids()))
        if not node_ids:
            raise ValueError("Set keyframe requires node_ids or a Viewer rig selection.")
        frame = int(payload.get("frame", getattr(self, "_current_dcc_frame", 1)))
        layer = str(payload.get("layer") or "")
        interpolation = str(payload.get("interpolation") or "auto")
        keyed = []
        explicit_attribute = str(payload.get("attribute") or "")
        for node_id in node_ids:
            node = self.editable_rig_graph.nodes.get(node_id)
            if node is None:
                raise KeyError(f"Unknown animation node: {node_id}")
            if explicit_attribute:
                if "value" not in payload:
                    raise ValueError("An explicit animation attribute requires a value.")
                set_keyframe(
                    self.editable_rig_graph, take_id, node_id, explicit_attribute, frame, float(payload["value"]),
                    layer=layer, interpolation=interpolation,
                )
                keyed.append(f"{node_id}.{explicit_attribute}")
                continue
            attributes = dict(node.get("attributes") or {})
            for base, default in (("translate", (0.0, 0.0, 0.0)), ("rotate", (0.0, 0.0, 0.0)), ("scale", (1.0, 1.0, 1.0))):
                values = attributes.get(base, default)
                if not isinstance(values, (list, tuple)) or len(values) < 3:
                    values = default
                for axis, value in zip("XYZ", values[:3]):
                    attribute = base + axis
                    set_keyframe(
                        self.editable_rig_graph, take_id, node_id, attribute, frame, float(value),
                        layer=layer, interpolation=interpolation,
                    )
                    keyed.append(f"{node_id}.{attribute}")
        self.refresh_scene_outliner()
        return {
            "take_id": take_id,
            "frame": frame,
            "keyed_attributes": keyed,
            "message": f"Set {len(keyed)} keyframe value(s) on frame {frame}.",
        }

    def run_surface_constraint_from_ui(self, command: str) -> None:
        try:
            result = self.execute_adaptive_scene_command(command, {"force_local": True})
            self._resolved_shaded_status = str(result.get("message") or "Surface constraint created.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Surface Constraint Failed", str(exc))

    def prompt_create_mechanical_rig(self) -> None:
        node_ids = sorted(str(value) for value in self.editable_rig_graph.nodes)
        if len(node_ids) < 2:
            QMessageBox.warning(self, "Mechanical Rig", "Create at least two TC rig controls or joints first.")
            return
        mode, ok = QInputDialog.getItem(
            self,
            "Mechanical Rig",
            "Relationship:",
            ["gear", "rack_pinion", "pulley", "hinge", "piston", "hydraulic"],
            0,
            False,
        )
        if not ok:
            return
        driver, ok = QInputDialog.getItem(self, "Mechanical Rig", "Driver:", node_ids, 0, False)
        if not ok:
            return
        driven_options = [value for value in node_ids if value != driver]
        driven, ok = QInputDialog.getItem(self, "Mechanical Rig", "Driven:", driven_options, 0, False)
        if not ok:
            return
        payload: dict[str, Any] = {"mode": str(mode), "driver": str(driver), "driven": str(driven), "force_local": True}
        if str(mode) in {"gear", "rack_pinion", "pulley"}:
            ratio, ok = QInputDialog.getDouble(self, "Mechanical Rig", "Ratio:", -1.0 if mode == "gear" else 1.0, -100000.0, 100000.0, 5)
            if not ok or abs(float(ratio)) <= 1.0e-12:
                return
            payload["ratio"] = float(ratio)
        try:
            result = self.execute_adaptive_scene_command("rigging.create_mechanical_ik", payload)
            self._resolved_shaded_status = str(result.get("message") or "Mechanical relationship created.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Mechanical Rig", str(exc))

    def prompt_create_quadruped_leg(self) -> None:
        joint_ids = sorted(str(value) for value in self.editable_rig_graph.joints)
        if len(joint_ids) < 4:
            QMessageBox.warning(self, "Quadruped Leg IK", "Create or import at least four joints first.")
            return
        labels = ("Hip", "Knee", "Hock", "Ankle")
        chain: list[str] = []
        available = list(joint_ids)
        for label in labels:
            joint_id, ok = QInputDialog.getItem(self, "Quadruped Leg IK", f"{label} joint:", available, 0, False)
            if not ok:
                return
            chain.append(str(joint_id))
            available.remove(str(joint_id))
        module, ok = QInputDialog.getText(self, "Quadruped Leg IK", "Module name:", text="quadruped_leg")
        if not ok or not str(module).strip():
            return
        try:
            result = self.execute_adaptive_scene_command(
                "rigging.create_quadruped_leg_ik",
                {"joint_chain": chain, "module": str(module).strip(), "force_local": True},
            )
            self._resolved_shaded_status = str(result.get("message") or "Quadruped leg created.")
            self.update_viewport_status()
        except Exception as exc:
            QMessageBox.warning(self, "Quadruped Leg IK", str(exc))
