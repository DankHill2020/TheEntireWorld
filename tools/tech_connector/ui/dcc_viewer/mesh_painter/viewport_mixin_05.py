"""Focused method group for the 3D mesh painter viewport."""
from __future__ import annotations

import copy
import base64
import array
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
import hashlib
import inspect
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
import uuid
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
    runtime_mesh_uses_source_units,
    software_character_preview,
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


class _FederatedSceneLoadUiBridge(QObject):
    """Give worker callbacks an explicit main-thread QObject receiver."""

    def __init__(self, owner: object) -> None:
        super().__init__(owner)
        self.owner = owner

    @Slot(int, str)
    def progress(self, value: int, label: str) -> None:
        self.owner._update_federated_scene_load_progress(value, label)

    @Slot(bool, object, str, float)
    def finished(self, ok: bool, payload: object, error: str, elapsed_ms: float) -> None:
        self.owner._capture_federated_scene_load_result(ok, payload, error, elapsed_ms)


from tech_connector.ui.dcc_viewer.mesh_painter import _scene_capture
from tech_connector.ui.dcc_viewer.mesh_painter.level_actor_editing import LevelActorEditingMixin
from tech_connector.ui.dcc_viewer.mesh_painter.host_viewport_commands import HostViewportCommandsMixin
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


@lru_cache(maxsize=1)
def _runtime_character_preview_model() -> FBXMeshModel:
    """Return a small editor LOD while Play mode keeps the full skinned character."""
    parts: list[FBXMeshModel] = []

    def cylinder(
        radius: float, height: float, position: tuple[float, float, float],
        *, rotation_z: float = 0.0,
    ) -> None:
        model = DCCProceduralPrimitiveFactory.create_cylinder_primitive(
            radius=radius, height=height, sectors=8,
        )
        angle = math.radians(rotation_z)
        cosine, sine = math.cos(angle), math.sin(angle)
        for vertex in model.vertices:
            x, y = vertex.x * cosine - vertex.y * sine, vertex.x * sine + vertex.y * cosine
            vertex.x, vertex.y, vertex.z = (
                x + position[0], y + position[1], vertex.z + position[2],
            )
        model.update_default_pose()
        parts.append(model)

    cylinder(0.32, 0.78, (0.0, 1.18, 0.0))
    cylinder(0.22, 0.38, (0.0, 1.79, 0.0))
    cylinder(0.13, 0.88, (-0.18, 0.46, 0.0))
    cylinder(0.13, 0.88, (0.18, 0.46, 0.0))
    cylinder(0.10, 0.78, (-0.56, 1.25, 0.0), rotation_z=-72.0)
    cylinder(0.10, 0.78, (0.56, 1.25, 0.0), rotation_z=72.0)
    return FBXMeshModel.combine_scene_models(parts, name="Runtime Character Editor LOD")


class _LevelProxyMesh:
    """Shared geometry assembly for an isolated scene loader and interactive edits."""

    def _append_asset_placeholder_proxy(
        self,
        entity: dict[str, Any],
        position: tuple[float, float, float],
        *,
        preview_model: FBXMeshModel | None = None,
        queue_native: bool = True,
        update_default_pose: bool = True,
        preview_error: str = "",
    ) -> SceneProxyInstance:
        entity_id = str(entity.get("entity_id") or uuid.uuid4().hex)
        entity["entity_id"] = entity_id
        asset = dict(entity.get("asset_instance") or {})
        if not asset and entity.get("render"):
            # Duplicating a runtime actor does not create an asset database record.
            render = entity["render"]
            asset = {
                "source": str(render.get("mesh") or ""),
                "type_id": "tc.skeletal_mesh" if render.get("skin_binding") else "tc.static_mesh",
                "preview_normalizes_source_units": not runtime_mesh_uses_source_units(render),
            }
        type_id = str(asset.get("type_id") or "")
        source_path = Path(str(asset.get("source") or ""))
        preview = preview_model
        if preview is None and not preview_error and type_id in {"tc.static_mesh", "tc.skeletal_mesh"} and source_path.suffix.casefold() == ".obj":
            try:
                if runtime_mesh_uses_source_units(entity.get("render") or {}):
                    preview = FBXMeshModel.from_obj(str(source_path), normalize=False)
                else:
                    preview = FBXMeshModel.from_obj(str(source_path))
            except (OSError, ValueError, IndexError) as exc:
                preview_error = str(exc)
        placeholder = preview or DCCProceduralPrimitiveFactory.create_cube_primitive(size=1.0)
        topology_state = "asset_preview" if preview is not None else "asset_placeholder"
        asset["preview_state"] = "native" if preview is not None else "fallback"
        if preview_error:
            asset["preview_error"] = preview_error
        if "asset_instance" in entity:
            entity["asset_instance"] = asset
        vertex_start = len(self.mesh.vertices)
        face_start = len(self.mesh.faces)
        quad_start = len(self.mesh.quad_faces)
        transform = dict(entity.get("transform") or {})
        raw_rotation = list(transform.get("rotation") or (0.0, 0.0, 0.0))
        raw_scale = list(transform.get("scale") or (1.0, 1.0, 1.0))
        rotation = tuple(float(raw_rotation[index] if index < len(raw_rotation) else 0.0) for index in range(3))
        scale = tuple(float(raw_scale[index] if index < len(raw_scale) else 1.0) for index in range(3))
        if bool(asset.get("preview_normalizes_source_units")):
            scale = tuple(1.0 if abs(value) <= 0.02 else value for value in scale)
        if bool(asset.get("preview_ground_align")) and placeholder.vertices:
            source_height = max(vertex.y for vertex in placeholder.vertices) - min(vertex.y for vertex in placeholder.vertices)
            source_width = max(
                max(vertex.x for vertex in placeholder.vertices) - min(vertex.x for vertex in placeholder.vertices),
                max(vertex.z for vertex in placeholder.vertices) - min(vertex.z for vertex in placeholder.vertices),
            )
            # Some runtime OBJ receipts carry centimeters on their primary
            # axis but meters on the two transverse axes. Preserve the real
            # mesh while correcting that import-unit mismatch for the editor.
            if source_height > 0.0 and source_width > 0.0 and source_height / source_width > 8.0:
                transverse = min(4.0, source_height / (source_width * 4.5))
                scale = (scale[0] * transverse, scale[1], scale[2] * transverse)
        if bool(asset.get("preview_uses_editor_axes")):
            # The lightweight character LOD is authored directly in Garden's
            # Y-up coordinates.  Source-mesh import rotations (for example the
            # -90/90 OBJ conversion used by the playable fighter) must not be
            # applied to this already-normalized preview.
            rotation = (0.0, 0.0, 0.0)
        ground_offset_y = 0.0
        if bool(asset.get("preview_ground_align")) and placeholder.vertices:
            ground_offset_y = -min(float(vertex.y) * scale[1] for vertex in placeholder.vertices)
        rx, ry, rz = (math.radians(value) for value in rotation)
        cx, sx = math.cos(rx), math.sin(rx)
        cy, sy = math.cos(ry), math.sin(ry)
        cz, sz = math.cos(rz), math.sin(rz)
        for vertex in placeholder.vertices:
            x, y, z = vertex.x * scale[0], vertex.y * scale[1] + ground_offset_y, vertex.z * scale[2]
            y, z = y * cx - z * sx, y * sx + z * cx
            x, z = x * cy + z * sy, -x * sy + z * cy
            x, y = x * cz - y * sz, x * sz + y * cz
            self.mesh.vertices.append(
                MeshVertex3D(x + position[0], y + position[1], z + position[2], vertex.u, vertex.v)
            )
        self.mesh.faces.extend((a + vertex_start, b + vertex_start, c + vertex_start) for a, b, c in placeholder.faces)
        self.mesh.quad_faces.extend(
            (a + vertex_start, b + vertex_start, c + vertex_start, d + vertex_start)
            for a, b, c, d in placeholder.quad_faces
        )
        colors = {
            "tc.effect_system": QColor("#56e0e0"), "tc.simulation_profile": QColor("#4dd5c7"),
            "tc.audio_clip": QColor("#ff83b7"), "tc.behavior": QColor("#6fb8ff"),
            "tc.gameplay_graph": QColor("#719cff"), "tc.prefab": QColor("#6ed6c2"),
        }
        raw_color = list(dict(entity.get("render") or {}).get("base_color") or ())
        color = (
            QColor.fromRgbF(*(max(0.0, min(1.0, float(value))) for value in raw_color[:3]))
            if len(raw_color) >= 3 else colors.get(type_id, QColor("#7dc4ff"))
        )
        if len(raw_color) >= 3:
            self.mesh.add_uniform_faces(len(placeholder.faces), color)
            self.mesh.quad_face_colors.extend(QColor(color) for _ in placeholder.quad_faces)
        else:
            for faces, authored, destination in (
                (placeholder.faces, getattr(placeholder, "face_colors", ()) or (), self.mesh.face_colors),
                (placeholder.quad_faces, getattr(placeholder, "quad_face_colors", ()) or (), self.mesh.quad_face_colors),
            ):
                destination.extend(
                    QColor(authored[index] if index < len(authored) else color)
                    for index in range(len(faces))
                )
        proxy_index = len(self.mesh.scene_proxy_objects)
        self.mesh.face_proxy_indices.extend([proxy_index] * len(placeholder.faces))
        self.mesh.quad_proxy_indices.extend([proxy_index] * len(placeholder.quad_faces))
        placed_vertices = self.mesh.vertices[vertex_start:]
        min_x = min((vertex.x for vertex in placed_vertices), default=position[0] - 0.75)
        min_y = min((vertex.y for vertex in placed_vertices), default=position[1] - 0.75)
        min_z = min((vertex.z for vertex in placed_vertices), default=position[2] - 0.75)
        max_x = max((vertex.x for vertex in placed_vertices), default=position[0] + 0.75)
        max_y = max((vertex.y for vertex in placed_vertices), default=position[1] + 0.75)
        max_z = max((vertex.z for vertex in placed_vertices), default=position[2] + 0.75)
        render = dict(entity.get("render") or {})
        texture_paths = {
            slot: str(render.get(key) or "")
            for slot, key in {
                "base_color": "base_color_texture", "normal": "normal_texture",
                "roughness": "roughness_texture", "metalness": "metallic_texture",
                "emission": "emission_texture", "opacity": "opacity_texture",
            }.items() if render.get(key)
        }
        proxy = SceneProxyInstance(
            index=proxy_index,
            provider_id="tech_connector",
            native_id=entity_id,
            name=str(entity["name"]),
            object_type=str(entity.get("role") or type_id.removeprefix("tc.")),
            representation="mesh",
            center=position,
            source_bbox=(min_x, min_y, min_z, max_x, max_y, max_z),
            mesh_data=SceneProxyMeshData(
                vertex_start=vertex_start, vertex_count=len(placeholder.vertices),
                face_start=face_start, face_count=len(placeholder.faces),
                quad_start=quad_start, quad_count=len(placeholder.quad_faces),
                has_uvs=True, source_vertex_count=len(placeholder.vertices),
                source_vertex_indices=list(range(len(placeholder.vertices))), topology_state=topology_state,
            ),
            material_color=QColor(color), fill_color=QColor(color),
            materials=[SceneProxyMaterialBinding(
                name=str(render.get("material") or f"{entity['name']} Runtime Material"),
                color=QColor(color), texture_paths=texture_paths,
                roughness=max(0.0, min(1.0, float(render.get("roughness", 0.5)))),
                metalness=max(0.0, min(1.0, float(render.get("metallic", 0.0)))),
                emission_color=tuple(float(value) for value in list(render.get("emission_color") or (0.0, 0.0, 0.0))[:3]),
                opacity=max(0.0, min(1.0, float(render.get("opacity", 1.0)))),
            )],
            source_transform={"translation": list(position), "rotation": list(rotation), "scale": list(scale)},
            local_transform={"translation": list(position), "rotation": list(rotation), "scale": list(scale)},
            source_signature=json.dumps(asset, sort_keys=True),
            source_key=f"entity:{entity_id}",
            visible=bool(entity.get("visible", True)),
        )
        proxy["entity_id"] = entity_id
        if render.get("mesh") == "builtin:cube" and render.get("surface_role") == "metric_grid":
            proxy["surface_role"] = "metric_grid"
        proxy["editor_locked"] = bool(entity.get("editor_locked", False))
        proxy["asset_id"] = str(asset.get("asset_id") or "")
        proxy["asset_path"] = str(asset.get("source") or "")
        self.mesh.scene_proxy_objects.append(proxy)
        if update_default_pose:
            self.mesh.update_default_pose()
        if (
            queue_native and preview is None
            and type_id in {"tc.static_mesh", "tc.skeletal_mesh"}
            and source_path.suffix.casefold() in {".fbx", ".gltf", ".glb", ".stl", ".usd", ".usda", ".usdc", ".usdz", ".abc"}
        ):
            self._queue_native_asset_preview(entity, position, proxy)
        return proxy

    def _assign_missing_scene_actor_ids(self) -> None:
        """Give legacy scene actors stable identities without replacing authored IDs."""
        entities = self._runtime_world_state.get("entities") or ()
        used = {str(row["entity_id"]) for row in entities if isinstance(row, dict) and row.get("entity_id")}
        scope = os.path.normcase(os.path.normpath(getattr(self, "_federated_scene_path", "") or ""))
        ordinals: dict[tuple[str, str], int] = {}
        for row in entities:
            if not isinstance(row, dict) or not (row.get("render") or isinstance(row.get("asset_instance"), dict)):
                continue
            key = (str(row.get("role") or ""), str(row.get("name") or ""))
            ordinal = ordinals.get(key, 0)
            ordinals[key] = ordinal + 1
            if row.get("entity_id"):
                continue
            while True:
                origin = json.dumps([scope, *key, ordinal])
                actor_id = uuid.uuid5(uuid.NAMESPACE_URL, origin).hex
                if actor_id not in used:
                    break
                ordinal += 1
            row["entity_id"] = actor_id
            used.add(actor_id)

    def _restore_runtime_world_proxies(
        self, preloaded_models: dict[str, FBXMeshModel] | None = None,
        *,
        source_models: dict[str, FBXMeshModel] | None = None,
        preview_errors: dict[tuple[str, bool], str] | None = None,
    ) -> int:
        """Materialize ordinary Level actors instead of leaving the demo sphere visible."""
        self._assign_missing_scene_actor_ids()
        renderable = [
            entity for entity in self._runtime_world_state.get("entities") or ()
            if isinstance(entity, dict) and isinstance(entity.get("render"), dict)
            and entity.get("render", {}).get("mesh")
        ]
        # A template or assembled figure owns the entire Level view. The
        # scene can also contain an embedded starter rig (or the viewport's
        # default primitive), but showing that object instead makes a complete
        # fighting/platforming/etc. template look like an empty mesh scene.
        # Preserve existing proxies for ordinary DCC scenes; replace them only
        # when the document carries an explicit level or figure contract.
        is_game_template = isinstance(self._runtime_world_state.get("template_contract"), dict)
        is_figure = isinstance(self._runtime_world_state.get("figure"), dict)
        if not renderable or (
            getattr(self.mesh, "scene_proxy_objects", None) and not (is_game_template or is_figure)
        ):
            return 0
        self.mesh = FBXMeshModel("Runtime Level", demo_sphere=False)
        self.mesh.albedo_texture = QImage(1024, 1024, QImage.Format_ARGB32_Premultiplied)
        self.mesh.albedo_texture.fill(QColor("white"))
        restored = 0
        preview_models = dict(preloaded_models or {})
        if not getattr(self, "gpu_viewport_enabled", False):
            # Software editing uses the existing character LOD only for
            # standalone skinned meshes. Layered parts retain their shared origin.
            for actor in renderable:
                render = actor["render"]
                if render.get("skin_binding") and not runtime_mesh_uses_source_units(render):
                    preview_models.pop(render.get("mesh"), None)
        source_models = dict(source_models or {})
        preview_errors = dict(preview_errors or {})
        software_previews = {}
        for entity in renderable:
            render = dict(entity.get("render") or {})
            source = str(render.get("mesh") or "")
            # The runtime and asset database own the source record. Preview
            # settings belong only to the local proxy, never the saved level.
            preview_entity = dict(entity)
            # Preloaded OBJ previews are individually recentered and rescaled.
            # A multi-part asset needs a single coordinate system for every part.
            preserve_units = runtime_mesh_uses_source_units(render) and Path(source).suffix.casefold() == ".obj"
            cache = source_models if preserve_units else preview_models
            full_preview = cache.get(source)
            is_character = bool(render.get("skin_binding")) and not preserve_units
            preview_entity["asset_instance"] = {
                **dict(entity.get("asset_instance") or {}),
                "type_id": "tc.skeletal_mesh" if render.get("skin_binding") else "tc.static_mesh",
                "source": source,
                "preview_normalizes_source_units": not preserve_units and Path(source).suffix.casefold() == ".obj",
                # The OBJ preview loader has already normalized the playable
                # mesh into Garden's Y-up editor coordinates. Runtime import
                # rotations belong to the native player asset pipeline and
                # would flatten that normalized mesh into the ground here.
                "preview_uses_editor_axes": is_character,
                "preview_ground_align": is_character and full_preview is not None,
            }
            transform = dict(entity.get("transform") or {})
            raw_position = list(transform.get("position") or (0.0, 0.0, 0.0))
            position = tuple(
                float(raw_position[index] if index < len(raw_position) else 0.0)
                for index in range(3)
            )
            preview_model = full_preview
            error_key = (source, preserve_units)
            if preview_model is None and is_character:
                preview_model = _runtime_character_preview_model()
            elif preview_model is None and source in {"builtin:cube", "builtin:sphere"}:
                preview_model = (
                    DCCProceduralPrimitiveFactory.create_sphere_primitive()
                    if source == "builtin:sphere"
                    else DCCProceduralPrimitiveFactory.create_cube_primitive(size=1.0)
                )
                cache[source] = preview_model
            elif preview_model is None and Path(source).suffix.casefold() == ".obj" and error_key not in preview_errors:
                try:
                    preview_model = FBXMeshModel.from_obj(source, normalize=not preserve_units)
                    cache[source] = preview_model
                except (OSError, ValueError, IndexError) as exc:
                    preview_errors[error_key] = str(exc)
            if (preserve_units and preview_model is not None and render.get("skin_binding")
                    and not getattr(self, "gpu_viewport_enabled", False)):
                scale = tuple(float(value) for value in transform.get("scale") or (1, 1, 1))
                scale = (scale + (1.0, 1.0, 1.0))[:3]
                key = (source, scale)
                if key not in software_previews:
                    software_previews[key] = software_character_preview(preview_model, scale)
                preview_model = software_previews[key]
            self._append_asset_placeholder_proxy(
                preview_entity, position, preview_model=preview_model, queue_native=False,
                update_default_pose=False, preview_error=preview_errors.get(error_key, ""),
            )
            restored += 1
        self.mesh.update_default_pose()
        return restored


def _assemble_level_mesh(payload: dict, path: str, gpu_enabled: bool) -> None:
    """Finish vertex transforms, materials, picking IDs and rest data off the GUI thread."""
    world = payload["document"].metadata.get("runtime_world") or {}
    # These documents replace the editor mesh entirely. Linked DCC scenes
    # may merge existing proxies, which must stay on the interactive path.
    if not any(isinstance(world.get(key), dict) for key in ("template_contract", "figure")):
        return
    builder = _LevelProxyMesh()
    builder._federated_scene_path = path
    builder._runtime_world_state = world
    builder.gpu_viewport_enabled = gpu_enabled
    builder.mesh = None
    if builder._restore_runtime_world_proxies(
        payload.get("runtime_preview_models"), source_models=payload.get("runtime_source_models"),
        preview_errors=payload.get("runtime_preview_errors"),
    ):
        # Drop the intermediate OBJ collections here, not on the next
        # Qt event turn. A GPU availability change can rebuild from disk.
        payload.pop("runtime_source_models", None)
        payload["assembled_mesh"] = builder.mesh
        payload["assembled_for_gpu"] = gpu_enabled


class ThreeDMeshPainterViewportMixin05(LevelActorEditingMixin, HostViewportCommandsMixin, _LevelProxyMesh):
    """Keep the scene in sync while editing assets, cameras and transforms."""

    def _asset_drop_world_position(
        self,
        screen_position: QPointF | None,
        view_width: float,
        view_height: float,
    ) -> tuple[float, float, float]:
        camera = self.viewport_camera
        target = tuple(float(value) for value in camera.target)
        if screen_position is None or view_width <= 1.0 or view_height <= 1.0:
            return target
        _forward, right, up = camera.view_axes()
        nx = (float(screen_position.x()) / view_width - 0.5) * 2.0
        ny = (float(screen_position.y()) / view_height - 0.5) * 2.0
        half_height = camera.distance * math.tan(math.radians(camera.fov_degrees * 0.5))
        half_width = half_height * (view_width / view_height)
        position = _vec_add(target, _vec_add(_vec_scale(right, nx * half_width), _vec_scale(up, -ny * half_height)))
        settings = self.configure_asset_placement()
        if settings["grid_snap"]:
            step = float(settings["grid_size"])
            position = tuple(round(value / step) * step for value in position)
        return position

    def _queue_native_asset_preview(
        self, entity: dict[str, Any], position: tuple[float, float, float], placeholder_proxy: SceneProxyInstance,
    ) -> bool:
        from tech_connector.game_engine.scene.native_fbx_service import native_scene_import_capabilities

        if not isinstance(self, QObject):
            entity["asset_instance"]["preview_state"] = "fallback_noninteractive_host"
            return False
        source = str(entity.get("asset_instance", {}).get("source") or "")
        extension = Path(source).suffix.casefold()
        capability = dict((native_scene_import_capabilities().get("formats") or {}).get(extension) or {})
        if not capability.get("available"):
            entity["asset_instance"]["preview_state"] = "fallback_backend_unavailable"
            return False
        thread = QThread(self)
        worker = NativeFbxImportWorker(source)
        worker.moveToThread(thread)
        jobs = getattr(self, "_asset_preview_import_jobs", None)
        if not isinstance(jobs, list):
            jobs = []
            self._asset_preview_import_jobs = jobs
        job = {"thread": thread, "worker": worker, "asset_id": entity["asset_instance"].get("asset_id")}
        jobs.append(job)
        entity["asset_instance"]["preview_state"] = "converting"
        thread.started.connect(worker.run)
        worker.finished.connect(
            lambda ok, asset, message, current=job, placed=entity, at=position, old=placeholder_proxy:
            self._complete_native_asset_preview(current, placed, at, old, ok, asset, message)
        )
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._resolved_shaded_status = f"Converting {Path(source).name} for an in-place Garden preview…"
        self.update_viewport_status()
        thread.start()
        return True

    def _complete_native_asset_preview(
        self,
        job: dict[str, Any],
        entity: dict[str, Any],
        position: tuple[float, float, float],
        placeholder_proxy: SceneProxyInstance,
        ok: bool,
        asset: object,
        message: str,
    ) -> None:
        jobs = getattr(self, "_asset_preview_import_jobs", [])
        if job in jobs:
            jobs.remove(job)
        if not ok or asset is None:
            entity["asset_instance"]["preview_state"] = "fallback_import_failed"
            entity["asset_instance"]["preview_error"] = str(message)
            self._resolved_shaded_status = f"Using fallback preview: {message}"
            self.update_viewport_status()
            return
        try:
            model = FBXMeshModel.from_native_fbx_asset(asset)
        except Exception as exc:
            entity["asset_instance"]["preview_state"] = "fallback_import_failed"
            entity["asset_instance"]["preview_error"] = str(exc)
            self._resolved_shaded_status = f"Using fallback preview: {exc}"
            self.update_viewport_status()
            return
        placeholder_proxy.visible = False
        old_mesh = placeholder_proxy.mesh_data
        for index in range(old_mesh.face_start, old_mesh.face_start + old_mesh.face_count):
            if index < len(self.mesh.face_colors):
                self.mesh.face_colors[index].setAlpha(0)
        for index in range(old_mesh.quad_start, old_mesh.quad_start + old_mesh.quad_count):
            if index < len(self.mesh.quad_face_colors):
                self.mesh.quad_face_colors[index].setAlpha(0)
        entity["asset_instance"]["preview_state"] = "native"
        entity["asset_instance"].pop("preview_error", None)
        proxy = self._append_asset_placeholder_proxy(
            entity, position, preview_model=model, queue_native=False
        )
        self._selected_scene_proxy = proxy
        self._scene_lifecycle.mark_dirty()
        self.refresh_scene_outliner()
        self.update_instance_details_panel()
        self.sync_gpu_viewport(full=True)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        self._resolved_shaded_status = f"Native preview ready: {Path(str(asset.source_path)).name}"
        self.update_viewport_status()

    def _restore_asset_placement_proxies(self) -> int:
        existing = {str(proxy.get("source_key") or "") for proxy in self.mesh.scene_proxy_objects}
        restored = 0
        for entity in self._runtime_world_state.get("entities") or ():
            if not isinstance(entity, dict) or not isinstance(entity.get("asset_instance"), dict):
                continue
            if not entity.get("entity_id"):
                self._assign_missing_scene_actor_ids()
            source_key = f"entity:{entity['entity_id']}"
            if source_key in existing:
                continue
            transform = dict(entity.get("transform") or {})
            raw_position = list(transform.get("position") or (0.0, 0.0, 0.0))
            position = tuple(float(raw_position[index] if index < len(raw_position) else 0.0) for index in range(3))
            self._append_asset_placeholder_proxy(entity, position)
            existing.add(source_key)
            restored += 1
        return restored

    def _scene_snapshot_provider_keys(self, provider: str) -> list[str]:
        provider_key = str(provider or "").lower()
        if provider_key == "all_open":
            keys = []
            for key in (
                "maya", "blender", "3dsmax", "motionbuilder", "houdini",
                "substance_painter", "unreal", "unity", "photoshop", "gimp",
            ):
                try:
                    bridge = self._scene_snapshot_bridge(key)
                    if callable(getattr(bridge, "find_ports", None)):
                        keys.extend(f"{key}:{int(port)}" for port in bridge.find_ports() or [])
                    elif callable(getattr(bridge, "find_port", None)):
                        port = bridge.find_port()
                        if port:
                            keys.append(f"{key}:{int(port)}")
                except Exception:
                    continue
            return keys or ["maya"]
        return [provider_key]

    def build_federated_scene_document(self) -> FederatedSceneDocument:
        """Capture stable DCC links and locally authored state for a `.tcscene`."""
        return _scene_capture.build_federated_scene_document(self)

    def build_play_in_editor_document(self) -> FederatedSceneDocument:
        """Capture only runtime-relevant state for low-latency unsaved PIE.

        The full scene archive capture fingerprints every connected DCC source,
        embeds restoration snapshots, and packages look-dev state. None of that
        is needed to compile the isolated player copy, and doing it on the Qt
        thread made the Play button appear frozen on production scenes.
        """
        return _scene_capture.build_play_in_editor_document(self)

    def _save_federated_scene_to_path(self, path: str, *, publish_live: bool = True) -> bool:
        if not path:
            return False
        try:
            document = self.build_federated_scene_document()
            document.name = Path(path).stem
            saved_path = save_federated_scene(
                path,
                document,
                blobs=dict(getattr(self, "_federated_scene_blobs", {}) or {}),
            )
            previous_scene_path = self._federated_scene_path
            self._federated_scene_path = str(saved_path)
            self._scene_lifecycle.mark_clean()
            self._scene_lifecycle.remove_recovery(previous_scene_path)
            self._scene_lifecycle.remove_recovery(self._federated_scene_path)
            live_receipt = None
            live_action = getattr(self, "live_game_save_action", None)
            if publish_live and (live_action is None or live_action.isChecked()):
                try:
                    from tech_connector.game_engine.runtime.tc_live_game_sync_service import publish_tcscene_save
                    live_receipt = publish_tcscene_save(document.to_dict(), saved_path)
                except Exception as exc:
                    self._resolved_shaded_status = f"Saved scene: {saved_path.name}. Live sync failed: {exc}"
                    self.update_viewport_status()
                    return True
            self._resolved_shaded_status = f"Saved scene: {saved_path.name}"
            if live_receipt is not None and live_receipt["connected_sessions"]:
                self._resolved_shaded_status += f". {live_receipt['message']}"
            self.update_viewport_status()
            return True
        except Exception as exc:
            QMessageBox.warning(self, "Scene Save Failed", str(exc))
            return False

    def save_federated_scene_dialog(self) -> bool:
        initial = self._federated_scene_path or "Untitled.tcscene"
        path, _filter = QFileDialog.getSaveFileName(
            self,
            "Save Tech Connector Scene",
            initial,
            "Tech Connector Scene (*.tcscene)",
            options=QFileDialog.DontUseNativeDialog,
        )
        if not path:
            return False
        if not str(path).lower().endswith(".tcscene"):
            path += ".tcscene"
        return self._save_federated_scene_to_path(path)

    def autosave_federated_scene(self) -> str:
        if not self._scene_lifecycle.dirty:
            return ""
        recovery_path = self._scene_lifecycle.recovery_path(self._federated_scene_path)
        try:
            recovery_path.parent.mkdir(parents=True, exist_ok=True)
            document = self.build_federated_scene_document()
            document.name = Path(self._federated_scene_path).stem if self._federated_scene_path else "Untitled (Recovered)"
            # The archive writer stages a unique sibling and publishes atomically.
            save_federated_scene(
                recovery_path,
                document,
                blobs=dict(getattr(self, "_federated_scene_blobs", {}) or {}),
            )
            self._resolved_shaded_status = f"Recovery copy saved: {recovery_path.name}"
            self.update_viewport_status()
            return str(recovery_path)
        except Exception as exc:
            self._resolved_shaded_status = f"Autosave failed: {exc}"
            self.update_viewport_status()
            return ""

    def _offer_startup_scene_recovery(self) -> None:
        recoveries = self._scene_lifecycle.discover_untitled_recoveries()
        if not recoveries or self._scene_lifecycle.dirty or self._federated_scene_path:
            return
        recovery = recoveries[0]
        answer = QMessageBox.question(
            self,
            "Recover Autosaved Scene",
            f"Recover the most recent unsaved scene from {time.ctime(recovery.stat().st_mtime)}?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            return
        restored, _message = self.load_federated_scene_file(str(recovery), interactive=True)
        if restored:
            self._federated_scene_path = ""
            self._scene_lifecycle.mark_dirty()
            self._resolved_shaded_status = "Recovered an autosaved untitled scene. Save it to keep the recovery."
            self.update_viewport_status()

    def open_federated_scene_dialog(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            "Open Tech Connector Scene",
            self._federated_scene_path or "",
            "Tech Connector Scene (*.tcscene)",
            options=QFileDialog.DontUseNativeDialog,
        )
        if path:
            self.load_federated_scene_file_async(path)

    def _cached_dcc_snapshots_from_scene(
        self,
        document: FederatedSceneDocument,
        blobs: dict[str, bytes],
    ) -> dict[str, dict[str, Any]]:
        cached: dict[str, dict[str, Any]] = {}
        self._cached_restored_source_keys_by_id = {}
        self._lookdev_texture_resolution_reports = {}
        for source in document.sources:
            provider = str(source.get("provider") or "").strip().lower()
            if provider in {"native_fbx", "tech_connector"}:
                continue
            blob_name = str(source.get("snapshot_blob") or "")
            payload = blobs.get(blob_name) if blob_name else None
            if not payload:
                continue
            try:
                snapshot = json.loads(payload.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(snapshot, dict):
                continue
            session_key = str(source.get("session_key") or provider).strip().lower()
            source_id = str(source.get("source_id") or stable_scene_source_id(provider, str(source.get("source_path") or ""), session_key))
            lookdev_state = source.get("lookdev_state") if isinstance(source.get("lookdev_state"), dict) else None
            if lookdev_state:
                from tech_connector.game_engine.rendering.material_contract import resolve_embedded_lookdev_textures

                snapshot, resolution_report = resolve_embedded_lookdev_textures(
                    snapshot,
                    lookdev_state,
                    blobs,
                    cache_root=(
                        Path(tempfile.gettempdir())
                        / "tech_connector"
                        / "scene_textures"
                        / str(document.scene_id)
                        / source_id
                    ),
                )
                self._lookdev_texture_resolution_reports[source_id] = resolution_report
            cached[session_key] = snapshot
            self._cached_restored_source_keys_by_id[source_id] = session_key
        return cached

    def _install_restored_dcc_snapshots(
        self,
        snapshots: dict[str, dict[str, Any]],
        *,
        replace_existing: bool = False,
    ) -> bool:
        if not snapshots:
            return False
        if getattr(self, "_dcc_scene_model_thread", None) is not None:
            self._pending_restored_live_snapshots.update(snapshots)
            return True
        normalized = {
            str(provider).lower(): self._snapshot_for_viewer_scale_policy(str(provider), snapshot)
            for provider, snapshot in snapshots.items()
            if isinstance(snapshot, dict)
        }
        if not normalized:
            return False
        previous_proxy_state = self._capture_proxy_refresh_state()
        had_existing = bool(getattr(self, "_dcc_scene_snapshots", {})) and not replace_existing
        if replace_existing:
            self._dcc_scene_snapshots = {}
            self._dcc_snapshot_signatures = {}
            self._clear_dcc_timeline_snapshot_cache()
        self._dcc_scene_snapshots.update(normalized)
        for provider, snapshot in normalized.items():
            self._dcc_snapshot_signatures[provider] = self._snapshot_dirty_signature(snapshot)
        self._loaded_scene_providers = list(self._dcc_scene_snapshots.keys())
        context = {
            "previous_proxy_state": previous_proxy_state,
            "replace_existing": bool(replace_existing),
            "show_message": False,
            "had_existing_snapshots": had_existing,
            "new_provider_keys": list(normalized.keys()),
            "new_snapshots": normalized,
        }
        preserved_center = getattr(self.mesh, "scene_center", None) if had_existing else None
        preserved_scale = getattr(self.mesh, "scene_scale", None) if had_existing else None
        complexity = self._scene_model_compile_complexity()
        if self.isVisible() and complexity >= 50_000:
            return self._start_scene_model_compile(
                scene_center=preserved_center,
                scene_scale=preserved_scale,
                context=context,
                complexity=complexity,
            )
        model = self._compose_loaded_scene_model(scene_center=preserved_center, scene_scale=preserved_scale)
        return self._apply_compiled_scene_model(model, context, compile_ms=0.0)

    def _capture_restored_source_snapshot(
        self,
        session_key: str,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, Any]:
        provider = dcc_provider_base_key(session_key)
        bridge = self._scene_snapshot_bridge(session_key)
        kwargs: dict[str, Any] = {
            "selected_only": False,
            "include_geometry": True,
            "limit": 500,
            "timeout": 90.0,
        }
        if provider in {"blender", "3dsmax", "houdini", "unreal", "unity"}:
            kwargs["include_materials"] = True
        if provider in {"maya", "blender"}:
            kwargs["cancel_event"] = cancel_event
        if provider == "maya":
            kwargs["meshes_only"] = False
        try:
            ok, snapshot_or_error = bridge.get_scene_snapshot(**kwargs)
        except TypeError:
            ok, snapshot_or_error = bridge.get_scene_snapshot(selected_only=False, limit=500, timeout=90.0)
        if ok and isinstance(snapshot_or_error, dict):
            return True, self._snapshot_for_viewer_scale_policy(session_key, snapshot_or_error)
        return False, snapshot_or_error

    def _apply_restored_source_session_state(
        self,
        session_key: str,
        state: dict[str, Any],
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        from tech_connector.game_engine.integration.dcc_scene_restoration_service import (
            dcc_session_state_restore_code,
        )

        provider = dcc_provider_base_key(session_key)
        try:
            code = dcc_session_state_restore_code(provider, state)
        except Exception as exc:
            return False, str(exc)
        bridge = self._scene_snapshot_bridge(session_key)
        if provider == "unreal":
            response = bridge.execute_python(code, timeout=5.0, reset_globals=True)
            ok = bool(response.get("ok")) if isinstance(response, dict) else False
            raw = response.get("data") or response.get("output") or response.get("error") or response if isinstance(response, dict) else response
            return ok, str(raw)
        try:
            return bridge.execute(code, timeout=5.0, cancel_event=cancel_event)
        except TypeError:
            return bridge.execute(code, timeout=5.0)

    def _start_dcc_scene_restore(
        self,
        sources: list[dict[str, Any]],
        *,
        interactive: bool,
    ) -> bool:
        from tech_connector.game_engine.integration.dcc_scene_restoration_service import (
            RESTORE_POLICY_AUTOMATIC,
            RESTORE_POLICY_CACHED_ONLY,
            normalize_restore_policy,
        )

        linked_sources = [
            dict(source) for source in sources
            if str(source.get("provider") or "") not in {"native_fbx", "tech_connector"}
            and str(source.get("reload_policy") or "") != "embedded"
        ]
        if not linked_sources:
            return False
        policy = normalize_restore_policy(getattr(self, "_dcc_scene_restore_policy", "ask"))
        if policy == "ask":
            if not interactive:
                policy = RESTORE_POLICY_CACHED_ONLY
            else:
                launchable = sum(1 for source in linked_sources if source.get("source_path"))
                answer = QMessageBox.question(
                    self,
                    "Restore Linked DCC Sources",
                    f"Restore {len(linked_sources)} linked DCC source(s) now? "
                    f"Up to {launchable} missing application session(s) may be launched.\n\n"
                    "Choose No to keep using the embedded cached scene only.",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                policy = RESTORE_POLICY_AUTOMATIC if answer == QMessageBox.Yes else RESTORE_POLICY_CACHED_ONLY
        if policy == RESTORE_POLICY_CACHED_ONLY:
            return False
        self._detach_dcc_scene_restore()
        thread = QThread(self)
        worker = DccSceneRestoreWorker(
            linked_sources,
            policy,
            self.discover_importable_dcc_scene_sources,
            self._open_saved_source_in_dcc,
            self._capture_restored_source_snapshot,
            self._apply_restored_source_session_state,
        )
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_dcc_scene_restore_report)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finish_dcc_scene_restore)
        thread.finished.connect(thread.deleteLater)
        self._dcc_scene_restore_thread = thread
        self._dcc_scene_restore_worker = worker
        self._dcc_scene_restore_report = None
        self._resolved_shaded_status = "Restoring linked DCC sources in background"
        self.update_viewport_status()
        thread.start()
        return True

    @Slot(object)
    def _capture_dcc_scene_restore_report(self, report: Any) -> None:
        self._dcc_scene_restore_report = dict(report or {})

    @Slot()
    def _finish_dcc_scene_restore(self) -> None:
        sender = self.sender()
        current = getattr(self, "_dcc_scene_restore_thread", None)
        if current is None or (sender is not None and sender is not current):
            return
        report = dict(getattr(self, "_dcc_scene_restore_report", None) or {})
        self._last_dcc_scene_restore_report = {
            "policy": str(report.get("policy") or ""),
            "entries": copy.deepcopy(report.get("entries") or []),
            "canceled": bool(report.get("canceled")),
            "error": str(report.get("error") or ""),
        }
        self._dcc_scene_restore_thread = None
        self._dcc_scene_restore_worker = None
        self._dcc_scene_restore_report = None
        for launch in report.get("launches") or []:
            process = getattr(launch, "process", None)
            if process is not None:
                self._dcc_processes_launched_for_restore[int(process.pid)] = launch
        successful = {"attached", "opened", "launched"}
        for entry in report.get("entries") or []:
            if str(entry.get("status") or "") not in successful:
                continue
            source = dict(entry.get("source") or {})
            source_id = str(source.get("source_id") or "")
            cached_key = self._cached_restored_source_keys_by_id.get(source_id)
            live_key = str(entry.get("session_key") or "")
            if cached_key and cached_key != live_key:
                self._dcc_scene_snapshots.pop(cached_key, None)
                self._dcc_snapshot_signatures.pop(cached_key, None)
            if live_key:
                self.remember_dcc_session_choice(live_key)
        live_snapshots = dict(report.get("snapshots") or {})
        if live_snapshots:
            self._install_restored_dcc_snapshots(live_snapshots, replace_existing=False)
        entries = list(report.get("entries") or [])
        connected = sum(1 for entry in entries if str(entry.get("status") or "") in successful)
        failed = [entry for entry in entries if str(entry.get("status") or "") not in successful]
        if report.get("error"):
            self._resolved_shaded_status = f"DCC source restoration failed: {str(report['error'])[:140]}"
        elif report.get("canceled"):
            self._resolved_shaded_status = "DCC source restoration canceled; cached sources remain available"
        else:
            self._resolved_shaded_status = f"Restored {connected}/{len(entries)} linked DCC source(s)"
            if failed:
                self._resolved_shaded_status += f"; {len(failed)} remain cached/offline"
            changed = sum(1 for entry in entries if bool(entry.get("source_changed")))
            if changed:
                self._resolved_shaded_status += f"; {changed} source file(s) changed since save"
        self.update_viewport_status()

    def _detach_dcc_scene_restore(self) -> None:
        thread = getattr(self, "_dcc_scene_restore_thread", None)
        worker = getattr(self, "_dcc_scene_restore_worker", None)
        if thread is None:
            return
        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self._capture_dcc_scene_restore_report)
            except Exception:
                LOGGER.debug("Scene-restore worker was already disconnected.", exc_info=True)
        try:
            thread.finished.disconnect(self._finish_dcc_scene_restore)
        except Exception:
            pass
        self._dcc_scene_restore_thread = None
        self._dcc_scene_restore_worker = None
        self._dcc_scene_restore_report = None
        thread.setParent(QApplication.instance())

    def load_federated_scene_file(
        self,
        path: str,
        *,
        interactive: bool = True,
        _preloaded: dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """Restore local authoring state and reconnect or reopen linked DCC files."""
        requested_path = Path(path).resolve()
        load_path = requested_path
        recovered_autosave = False
        recovery_path = self._scene_lifecycle.recovery_path(str(requested_path))
        if (
            interactive
            and ".autosave" not in requested_path.stem
            and recovery_path.is_file()
            and (not requested_path.is_file() or recovery_path.stat().st_mtime > requested_path.stat().st_mtime)
        ):
            answer = QMessageBox.question(
                self,
                "Newer Autosave Found",
                f"A newer recovery copy exists for {requested_path.name}. Recover it?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                QMessageBox.Yes,
            )
            if answer == QMessageBox.Cancel:
                return False, "Scene open cancelled."
            if answer == QMessageBox.Yes:
                load_path = recovery_path
                recovered_autosave = True
        if _preloaded is None:
            try:
                document, blobs = load_federated_scene(load_path)
            except Exception as exc:
                if interactive:
                    QMessageBox.warning(self, "Scene Open Failed", str(exc))
                return False, str(exc)
        else:
            document = _preloaded["document"]
            blobs = _preloaded["blobs"]

        self._detach_timeline_cache_for_close()
        self._detach_dcc_scene_restore()
        self._detach_scene_model_compile()
        self._detach_deformation_binding_workers()
        self._pending_restored_live_snapshots = {}
        self._cached_restored_source_keys_by_id = {}
        self._dcc_scene_snapshots = {}
        self._dcc_snapshot_signatures = {}
        self._loaded_scene_providers = []
        self._dcc_deformation_bindings = {}
        self._dcc_deformation_binding_fingerprints = {}
        self._native_scene_model = None
        self._native_fbx_asset = None
        self._native_fbx_current_pose = None
        self._usd_composition = None
        self._usd_composition_result = None
        self._tc_native_scene_snapshot = None
        self._tc_scene_conversion_report = {}
        self._procedural_graphs = {}
        self._procedural_results = {}
        self._procedural_task_graphs = {}
        self._procedural_task_results = {}
        self._procedural_scene_metadata = {"metadata": {}}
        self._active_procedural_graph_id = ""
        self._active_procedural_task_graph_id = ""
        self._procedural_graph_cooker = None
        self._procedural_task_cooker = None
        self._federated_scene_path = str(requested_path)
        self.editable_rig_graph = document.rig_graph
        self._federated_scene_blobs = blobs
        self._cross_dcc_transform_constraints = copy.deepcopy(document.cross_dcc_constraints)
        self._runtime_world_state = copy.deepcopy(dict(document.metadata.get("runtime_world") or {}))
        self._engine_world_settings = copy.deepcopy(dict(document.metadata.get("engine_world_settings") or {}))
        self._saved_mesh_default_pose = copy.deepcopy(dict(document.metadata.get("mesh_default_pose") or {}))
        self._runtime_world_state.setdefault("entities", [])
        self._runtime_world_state.setdefault("physics_joints", [])
        self._physics_joint_editor_model = None
        self._current_dcc_frame = int(document.timeline.get("frame", 1) or 1)
        self._dcc_timeline_frame_start = int(document.timeline.get("start", 1) or 1)
        self._dcc_timeline_frame_end = int(document.timeline.get("end", 120) or 120)
        self.shot_camera_profiles = [
            ShotTakeProfile.from_dict(dict(profile or {})).to_dict()
            for profile in (document.metadata.get("shot_camera_profiles") or [])
            if isinstance(profile, dict)
        ]
        self.active_shot_take_index = int(document.metadata.get("active_shot_take_index", -1))
        guide_state = dict(document.metadata.get("shot_guides") or {})
        self.shot_guides_enabled = bool(guide_state.get("enabled", False))
        self.shot_guide_mode = str(guide_state.get("mode") or "Off")
        self._shot_guide_points_normalized = dict(guide_state.get("points_normalized") or {})
        self.last_shot_guide_solution = dict(guide_state.get("solution") or {})
        usd_composition_data = document.metadata.get("usd_composition")
        if isinstance(usd_composition_data, dict):
            from tech_connector.game_engine.scene.usd_composition_service import (
                UsdComposition,
                UsdCompositionResult,
            )

            self._usd_composition = UsdComposition.from_dict(usd_composition_data)
            last_result = usd_composition_data.get("last_result")
            if isinstance(last_result, dict):
                self._usd_composition_result = UsdCompositionResult(
                    str(last_result.get("output_path") or ""),
                    dict(last_result),
                )
        from tech_connector.game_engine.authoring.character_intelligence_service import CharacterWorldAsset

        character_world_data = document.metadata.get("character_world")
        self.character_world = (
            CharacterWorldAsset.from_dict(dict(character_world_data))
            if isinstance(character_world_data, dict)
            else CharacterWorldAsset()
        )
        from tech_connector.game_engine.authoring.game_experience_service import GameExperienceProfile
        from tech_connector.game_engine.integration.world_intelligence_command_service import WorldIntelligenceRuntimeState
        from tech_connector.game_engine.runtime.world_intelligence_runtime_service import SmartObjectReservationManager

        game_experience_data = document.metadata.get("game_experience")
        self.game_experience_profile = (
            GameExperienceProfile.from_dict(dict(game_experience_data))
            if isinstance(game_experience_data, dict)
            else None
        )
        procedural_workspace = document.metadata.get("procedural_workspace")
        if isinstance(procedural_workspace, dict):
            from tech_connector.game_engine.authoring.procedural_workspace_service import ProceduralWorkspaceState

            workspace = ProceduralWorkspaceState.from_dict(procedural_workspace)
            self._procedural_graphs = workspace.graphs
            self._procedural_task_graphs = workspace.task_graphs
            self._active_procedural_graph_id = workspace.active_graph_id
            self._active_procedural_task_graph_id = workspace.active_task_graph_id
            self._procedural_scene_metadata = workspace.scene_metadata
        self._dcc_workflow_receipts = {
            str(key): {
                "receipt": dict(record.get("receipt") or {}),
                "source_path": str(record.get("source_path") or ""),
                "session_key": str(record.get("session_key") or ""),
                "executable_hint": str(record.get("executable_hint") or ""),
            }
            for key, record in dict(document.metadata.get("dcc_workflow_receipts") or {}).items()
            if isinstance(record, dict) and isinstance(record.get("receipt"), dict)
        }
        intelligence_runtime_data = dict(document.metadata.get("world_intelligence_runtime") or {})
        self.world_intelligence_runtime = WorldIntelligenceRuntimeState(
            reservations=SmartObjectReservationManager.from_dict(
                dict(intelligence_runtime_data.get("reservations") or {})
            ),
            authority_revision=int(intelligence_runtime_data.get("authority_revision", 0)),
        )
        self._sync_viewer_visual_actions()
        from tech_connector.game_engine.deformation import DeformationWeightMap

        self.deformation_weight_maps = {
            str(key): DeformationWeightMap.from_dict(dict(value))
            for key, value in dict(document.metadata.get("deformation_weight_maps") or {}).items()
            if isinstance(value, dict)
        }
        self.refresh_shot_take_combo()
        # Runtime levels use the native player's view convention. A DCC
        # document can also have an empty runtime_world for editing tools.
        runtime_level = (
            isinstance(self._runtime_world_state.get("template_contract"), dict)
            or self.game_experience_profile is not None
            or (not document.sources and any(
                isinstance(entity, dict) and entity.get("camera")
                for entity in self._runtime_world_state["entities"]
            ))
        )
        camera = {}
        try:
            from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import saved_camera

            camera, self.viewport_camera = saved_camera(document, self.viewport_camera)
        except Exception as exc:
            self.record_nonfatal_diagnostic("Saved viewport camera was invalid", exc, surface=interactive)

        self.viewport_camera.left_handed = runtime_level

        native_manifest = document.metadata.get("native_fbx_manifest")
        if isinstance(native_manifest, dict) and native_manifest:
            float_bytes = blobs.get("native_fbx/buffers.f32", b"")
            uint_bytes = blobs.get("native_fbx/buffers.u32", b"")
            if float_bytes and uint_bytes:
                try:
                    from tech_connector.game_engine.scene.native_fbx_service import NativeFbxAsset

                    packed_floats = array.array("f")
                    packed_floats.frombytes(float_bytes)
                    packed_integers = array.array("I")
                    packed_integers.frombytes(uint_bytes)
                    native_source = next(
                        (
                            str(item.get("source_path") or "")
                            for item in document.sources
                            if str(item.get("provider") or "") == "native_fbx"
                        ),
                        "",
                    )
                    asset = NativeFbxAsset(native_source, native_manifest, packed_floats, packed_integers)
                    self._native_scene_model = FBXMeshModel.from_native_fbx_asset(asset)
                    self._native_fbx_asset = asset
                    self.mesh = self._native_scene_model
                    self._install_native_fbx_deformation_runtime(asset)
                    self.sync_gpu_viewport(full=True)
                    self.refresh_scene_outliner()
                except Exception as exc:
                    if interactive:
                        QMessageBox.warning(self, "Embedded FBX Restore Failed", str(exc))

        embedded_snapshot_blob = str(document.metadata.get("tc_native_scene_snapshot_blob") or "")
        if embedded_snapshot_blob:
            try:
                embedded_snapshot = (
                    _preloaded.get("tc_snapshot")
                    if isinstance(_preloaded, dict) and isinstance(_preloaded.get("tc_snapshot"), dict)
                    else json.loads(blobs[embedded_snapshot_blob].decode("utf-8"))
                )
                if not isinstance(embedded_snapshot, dict):
                    raise ValueError("Embedded TC scene snapshot is not a dictionary.")
                self._tc_native_scene_snapshot = embedded_snapshot
                self._tc_scene_conversion_report = dict(document.metadata.get("conversion_report") or {})
                self._dcc_scene_snapshots = {"tc_native_converted": embedded_snapshot}
                self.mesh = (
                    _preloaded.get("tc_model")
                    if isinstance(_preloaded, dict) and _preloaded.get("tc_model") is not None
                    else FBXMeshModel.from_scene_snapshot(
                        embedded_snapshot,
                        use_texture_coordinates=False,
                    )
                )
                self._install_tc_native_deformation_runtime(
                    _preloaded.get("tc_binding") if isinstance(_preloaded, dict) else None
                )
                self.sync_gpu_viewport(full=True)
                self.refresh_scene_outliner()
            except Exception as exc:
                if interactive:
                    QMessageBox.warning(self, "Embedded TC Scene Restore Failed", str(exc))

        cached_snapshots = self._cached_dcc_snapshots_from_scene(document, blobs)
        if cached_snapshots:
            self._install_restored_dcc_snapshots(cached_snapshots, replace_existing=False)
        previews = _preloaded or {}
        if previews.get("assembled_mesh") is not None and (
            previews["assembled_for_gpu"] == bool(getattr(self, "gpu_viewport_enabled", False))
        ):
            self.mesh = previews["assembled_mesh"]
            restored_runtime = len(self.mesh.scene_proxy_objects)
        else:
            restored_runtime = self._restore_runtime_world_proxies(
                previews.get("runtime_preview_models"),
                source_models=previews.get("runtime_source_models"),
                preview_errors=previews.get("runtime_preview_errors"),
            )
        restored_placements = self._restore_asset_placement_proxies()
        if restored_runtime or restored_placements:
            if restored_runtime and not camera:
                # A fresh runtime document has no authored view. Start just
                # above the horizon and frame the asset, independent of the
                # previous document's pivot, zoom and camera roll.
                self.viewport_camera = MayaViewportCamera(
                    eye=self.shared_local_to_display_local((0.35, 0.14, 1.0)),
                    up=self.shared_local_to_display_local((0.0, 1.0, 0.0)),
                )
                self.viewport_camera.left_handed = runtime_level
                self.frame_mesh_camera()
            self.sync_gpu_viewport(full=True)
            self.refresh_scene_outliner()
        self._apply_saved_mesh_default_pose(self.mesh)
        restoration_started = self._start_dcc_scene_restore(document.sources, interactive=interactive)
        timeline = getattr(self, "anim_timeline", None)
        sequence = getattr(timeline, "sequence", None)
        if sequence is not None:
            timeline.scrub_slider.frame_start = self._dcc_timeline_frame_start
            sequence.current_frame_index = max(
                0,
                min(len(sequence.frames) - 1, self._current_dcc_frame - self._dcc_timeline_frame_start),
            )
            if timeline is not None:
                timeline.update_timeline_ui()
        self.sync_gpu_viewport(full=False)
        parts = [f"Opened {Path(path).name}."]
        if cached_snapshots:
            parts.append(f"Restored {len(cached_snapshots)} cached DCC source(s).")
        if restoration_started:
            parts.append("Live DCC restoration is continuing in the background.")
        lookdev_report = federated_scene_lookdev_report(document)
        if lookdev_report["source_count"]:
            counts = lookdev_report["status_counts"]
            parts.append(
                "Lookdev parity: "
                f"{counts['complete']} complete, {counts['partial']} partial, "
                f"{counts['unavailable']} unavailable."
            )
        message = " ".join(parts)
        self._viewer_undo_stack = []
        self._viewer_redo_stack = []
        self._scene_lifecycle.mark_clean()
        if recovered_autosave:
            self._scene_lifecycle.mark_dirty()
            message = f"Recovered newer autosave for {requested_path.name}. Save to preserve it. " + message
        self._resolved_shaded_status = message
        self.update_viewport_status()
        return True, message

    def load_federated_scene_file_async(self, path: str) -> bool:
        """Open a saved scene after its archive, mesh, and rig are compiled in a worker."""
        if getattr(self, "_federated_scene_load_thread", None) is not None:
            return False
        from tech_connector.ui.dcc_viewer.mesh_painter.workers import FederatedSceneLoadWorker

        thread = QThread(self)
        worker = FederatedSceneLoadWorker(str(path))
        worker.assemble_mesh = _assemble_level_mesh
        worker.gpu_enabled = bool(getattr(self, "gpu_viewport_enabled", False))
        live = getattr(self, "live_game_viewport", None)
        if live is not None and live.can_prepare(path):
            worker.prepare_player = live.prepare_level(path)
        bridge = getattr(self, "_federated_scene_load_ui_bridge", None)
        if bridge is None:
            bridge = _FederatedSceneLoadUiBridge(self)
            self._federated_scene_load_ui_bridge = bridge
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(
            bridge.progress,
            Qt.ConnectionType.QueuedConnection,
        )
        self._pending_federated_scene_load_path = str(path)
        self._pending_federated_scene_revision = self._scene_lifecycle.revision
        # Connect to a QObject-bound slot so Qt queues the apply phase onto the
        # UI thread. A lambda has no receiver affinity and previously applied
        # QAction/widget state inside the worker, causing stalls and access
        # violations during real project loads.
        worker.finished.connect(
            bridge.finished,
            Qt.ConnectionType.QueuedConnection,
        )
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._finish_federated_scene_load)
        self._federated_scene_load_thread = thread
        self._federated_scene_load_worker = worker
        self._update_federated_scene_load_progress(0, f"Opening {Path(path).name}")
        thread.start()
        return True

    @Slot(bool, object, str, float)
    def _capture_federated_scene_load_result(
        self, ok: bool, payload: object, error: str, elapsed_ms: float,
    ) -> None:
        path = str(getattr(self, "_pending_federated_scene_load_path", "") or "")
        self._capture_federated_scene_load(
            path, bool(ok), dict(payload or {}) if isinstance(payload, dict) else {},
            str(error or ""), float(elapsed_ms),
        )

    @Slot(int, str)
    def _update_federated_scene_load_progress(self, value: int, label: str) -> None:
        progress = getattr(self, "scene_load_progress", None)
        bounded = max(0, min(100, int(value)))
        if progress is not None:
            progress.setValue(bounded)
            progress.setFormat(f"{str(label or 'Opening scene')} · %p%")
            progress.show()
        self._resolved_shaded_status = f"{str(label or 'Opening scene')}… {bounded}%"
        self.update_viewport_status()

    @Slot(str, bool, object, str, float)
    def _capture_federated_scene_load(
        self,
        path: str,
        ok: bool,
        payload: dict[str, Any],
        error: str,
        elapsed_ms: float,
    ) -> None:
        apply_started = time.perf_counter()
        loaded = False
        message = str(error)
        revision = getattr(self, "_pending_federated_scene_revision", None)
        try:
            if not ok:
                message = error or "Could not read the scene."
            elif revision is not None and revision != self._scene_lifecycle.revision:
                message = "The current scene changed while loading. Your edits were kept. Save them and reopen the level."
            else:
                self._update_federated_scene_load_progress(94, "Applying scene state")
                loaded, message = self.load_federated_scene_file(path, interactive=False, _preloaded=payload)
        except Exception as exc:
            LOGGER.exception("Could not apply Garden scene %s", path)
            message = str(exc) or type(exc).__name__
        elapsed_ms = float(elapsed_ms) + (time.perf_counter() - apply_started) * 1000.0
        try:
            if loaded:
                self._last_federated_scene_load_ms = elapsed_ms
                self._update_federated_scene_load_progress(100, "Scene ready")
            else:
                self._resolved_shaded_status = f"Scene open failed: {message}"
                self.update_viewport_status()
        finally:
            signal = getattr(self, "scene_load_finished", None)
            if signal is not None:
                signal.emit(bool(loaded), path, str(message), elapsed_ms)

    @Slot()
    def _finish_federated_scene_load(self) -> None:
        self._federated_scene_load_thread = None
        self._federated_scene_load_worker = None
        self._pending_federated_scene_load_path = ""
        self._pending_federated_scene_revision = None
        progress = getattr(self, "scene_load_progress", None)
        if progress is not None:
            QTimer.singleShot(900, progress.hide)

    def _detach_tc_native_background_workers(self) -> None:
        """Let local conversion workers finish safely if their viewport closes."""
        for thread_name, worker_name in (
            ("_federated_scene_load_thread", "_federated_scene_load_worker"),
            ("_tc_rig_pose_thread", "_tc_rig_pose_worker"),
        ):
            thread = getattr(self, thread_name, None)
            worker = getattr(self, worker_name, None)
            if thread is None:
                continue
            if worker is not None:
                try:
                    worker.finished.disconnect()
                except (RuntimeError, TypeError):
                    pass
                worker.finished.connect(thread.quit)
            setattr(self, thread_name, None)
            setattr(self, worker_name, None)
            thread.setParent(QApplication.instance())

    def _open_saved_source_in_dcc(
        self,
        session_key: str,
        source_path: str,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bool, str]:
        """Open a saved source without discarding unsaved DCC changes."""
        provider = dcc_provider_base_key(session_key)
        if not source_path or not Path(source_path).is_file():
            return False, f"Source file does not exist: {source_path}"
        bridge = self._scene_snapshot_bridge(session_key)
        if provider == "maya":
            code = f"""
    import maya.cmds as cmds
    path = {source_path!r}
    if cmds.file(q=True, modified=True):
    raise RuntimeError("Maya has unsaved changes; the linked scene was not replaced.")
    cmds.file(path, open=True, force=False, prompt=False)
    print(path)
    """
        elif provider == "blender":
            code = f"""
    import bpy
    path = {source_path!r}
    if bpy.data.is_dirty:
    raise RuntimeError("Blender has unsaved changes; the linked scene was not replaced.")
    bpy.ops.wm.open_mainfile(filepath=path)
    print(path)
    """
        elif provider == "houdini":
            code = f"""
    import hou
    path = {source_path!r}
    if hou.hipFile.hasUnsavedChanges():
    raise RuntimeError("Houdini has unsaved changes; the linked scene was not replaced.")
    hou.hipFile.load(path, suppress_save_prompt=True)
    print(path)
    """
        elif provider == "motionbuilder":
            code = f"""
    from pyfbsdk import FBApplication
    path = {source_path!r}
    if not FBApplication().FileOpen(path):
    raise RuntimeError("MotionBuilder could not open " + path)
    print(path)
    """
        else:
            return False, f"Automatic project reopening is not supported for {provider.title()} yet."
        try:
            return bridge.execute(code, timeout=90.0, cancel_event=cancel_event)
        except TypeError:
            return bridge.execute(code, timeout=90.0)

    def show_import_scene_dialog(self) -> None:
        # Import Scene is intentionally global: it always shows every available
        # DCC session, regardless of the quick picker selection or preference.
        sources = self.discover_importable_dcc_scene_sources()
        if not any(str(source.get("status") or "ready").lower() in {"ready", "connected"} for source in sources):
            QMessageBox.information(
                self,
                "Import DCC Scene",
                "No importable DCC scenes were found. Check the DCC bridge connection and scene, then try again.",
            )
            return
        dialog = DccSceneImportDialog(sources, self)
        if dialog.exec() != QDialog.Accepted:
            return
        keys = [str(source.get("key") or "") for source in dialog.selected_sources if source.get("key")]
        if keys:
            for key in keys:
                self.remember_dcc_session_choice(key)
            # Let the modal picker and its native Qt widgets finish closing before
            # scene compilation refreshes the outliner and viewport.
            QTimer.singleShot(
                0,
                lambda selected_keys=tuple(keys): self._request_async_full_dcc_scene_refresh(
                    list(selected_keys), show_message=True, replace_existing=False,
                ),
            )

    def discover_importable_dcc_scene_sources(self, providers: list[str] | tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        sources: list[dict[str, Any]] = []
        provider_list = [dcc_provider_base_key(provider) for provider in (providers or (
            "maya", "blender", "3dsmax", "motionbuilder", "houdini",
            "substance_painter", "unreal", "unity", "photoshop", "gimp",
        ))]
        for provider in provider_list:
            if not provider:
                continue
            try:
                bridge = self._scene_snapshot_bridge(provider)
            except Exception:
                continue
            ports: list[int] = []
            try:
                if callable(getattr(bridge, "find_ports", None)):
                    ports = [int(port) for port in (bridge.find_ports() or [])]
                elif callable(getattr(bridge, "find_port", None)):
                    port = bridge.find_port()
                    if port:
                        ports = [int(port)]
            except Exception:
                ports = []
            for port in ports:
                key = f"{provider}:{port}"
                provider_base = dcc_provider_base_key(provider)
                session_bridge = self._scene_snapshot_bridge(key)
                kwargs = {
                    "selected_only": False,
                    "include_geometry": False,
                    "include_materials": False,
                    "include_cameras": False,
                    "include_faces": False,
                    "limit": 500,
                    "timeout": 8.0,
                }
                if provider_base == "maya":
                    kwargs["meshes_only"] = False
                try:
                    ok, snapshot = session_bridge.get_scene_snapshot(**kwargs)
                except TypeError:
                    try:
                        ok, snapshot = session_bridge.get_scene_snapshot(selected_only=False, limit=500, timeout=8.0)
                    except Exception as exc:
                        ok, snapshot = False, str(exc)
                except Exception as exc:
                    ok, snapshot = False, str(exc)
                if not ok or not isinstance(snapshot, dict):
                    sources.append(
                        {
                            "provider": provider,
                            "key": key,
                            "port": port,
                            "scene": "",
                            "process_id": 0,
                            "scene_modified": None,
                            "object_count": "",
                            "selection_count": "",
                            # find_ports() already proved that the provider endpoint is
                            # listening. A failed metadata preview must not turn an open
                            # DCC into a disabled, falsely "Unavailable" row. The actual
                            # import performs its own full snapshot and reports failures.
                            "status": "connected",
                            "status_detail": str(snapshot)[:500],
                        }
                    )
                    continue
                objects = snapshot.get("objects") or []
                selection = snapshot.get("selection") or snapshot.get("selected") or []
                sources.append(
                    {
                        "provider": provider,
                        "key": key,
                        "port": port,
                        "scene": snapshot.get("scene") or snapshot.get("file") or snapshot.get("project") or "",
                        "process_id": int(snapshot.get("process_id") or snapshot.get("pid") or 0),
                        "scene_modified": snapshot.get("scene_modified"),
                        "object_count": len(objects) if isinstance(objects, list) else "",
                        "selection_count": len(selection) if isinstance(selection, list) else "",
                        "status": "ready",
                    }
                )
        return sources

    def _set_provider_frame(self, provider: str, frame: int) -> None:
        provider_key = str(provider or "").lower()
        provider_base = dcc_provider_base_key(provider_key)
        bridge = self._scene_snapshot_bridge(provider_key)
        if provider_base == "maya":
            ok, raw = bridge.execute(f"import maya.cmds as cmds\ncmds.currentTime({int(frame)}, edit=True)", timeout=2.0)
        elif provider_base == "blender":
            ok, raw = bridge.execute(f"import bpy\nbpy.context.scene.frame_set({int(frame)})", timeout=2.0)
        elif provider_base == "houdini":
            ok, raw = bridge.execute(f"import hou\nhou.setFrame({int(frame)})", timeout=2.0)
        elif provider_base == "motionbuilder":
            ok, raw = bridge.execute(
                "import pyfbsdk\n"
                f"pyfbsdk.FBSystem().LocalTime = pyfbsdk.FBTime(0, 0, 0, {int(frame)})",
                timeout=2.0,
            )
        elif provider_base == "unreal":
            response = bridge.execute_python(
                self._unreal_set_frame_code(int(frame)),
                timeout=3.0,
                reset_globals=True,
            )
            ok = bool(response.get("ok"))
            raw = response.get("error") or response.get("stdout") or response.get("output") or response.get("result") or str(response)
            try:
                parsed = json.loads(str(raw).strip())
                ok = bool(ok and parsed.get("ok", True))
                raw = parsed.get("message") or raw
            except (json.JSONDecodeError, TypeError, ValueError):
                LOGGER.debug("DCC command response was plain text rather than JSON.", exc_info=True)
        else:
            return
        if not ok:
            raise RuntimeError(str(raw))

    def _unreal_set_frame_code(self, frame: int) -> str:
        return f"""
    import json
    import unreal

    frame = int({int(frame)!r})
    ok = False
    message = "No open Unreal Sequencer timeline was found."
    try:
    seq_lib = unreal.LevelSequenceEditorBlueprintLibrary
    sequence = seq_lib.get_current_level_sequence()
    if sequence is not None:
        fps = sequence.get_display_rate()
        frame_time = unreal.FrameTime(unreal.FrameNumber(frame), 0.0)
        if hasattr(seq_lib, "set_current_time"):
            seq_lib.set_current_time(frame_time)
            ok = True
            message = "Sequencer current time set."
        elif hasattr(seq_lib, "set_current_local_time"):
            seq_lib.set_current_local_time(frame_time)
            ok = True
            message = "Sequencer local time set."
        else:
            message = "Unreal bridge has Sequencer access, but no supported set-current-time function."
    except Exception as exc:
    message = str(exc)
    print(json.dumps({{"ok": ok, "frame": frame, "message": message}}))
    """

    def _scene_snapshot_bridge(self, provider: str):
        provider_raw = str(provider or "").strip().lower()
        provider_key = dcc_provider_base_key(provider_raw)
        preferred = (getattr(self, "_dcc_preferred_session_keys", {}) or {}).get(provider_key, "")
        if ":" not in provider_raw and preferred:
            provider_raw = preferred
            provider_key = dcc_provider_base_key(provider_raw)
        forced_port = None
        if ":" in provider_raw:
            try:
                forced_port = int(provider_raw.split(":", 1)[1])
            except Exception:
                forced_port = None
        if provider_key == "maya":
            from tech_connector.bridges.maya.maya_bridge import MayaBridge
            bridge = MayaBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key == "blender":
            from tech_connector.bridges.blender.blender_bridge import BlenderBridge
            bridge = BlenderBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key == "motionbuilder":
            from tech_connector.bridges.motionbuilder.motionbuilder_bridge import MotionBuilderBridge
            bridge = MotionBuilderBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key == "houdini":
            from tech_connector.bridges.houdini.houdini_bridge import HoudiniBridge
            bridge = HoudiniBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key in {"3dsmax", "max"}:
            from tech_connector.bridges.max.max_bridge import MaxBridge
            bridge = MaxBridge()
            return PortBoundDccBridge("3dsmax", bridge, forced_port) if forced_port else bridge
        if provider_key == "unreal":
            from tech_connector.bridges.unreal.unreal_bridge import UnrealBridge
            return UnrealBridge(forced_port=forced_port)
        if provider_key == "unity":
            from tech_connector.bridges.unity.unity_bridge import UnityBridge
            bridge = UnityBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key == "substance_painter":
            from tech_connector.bridges.substance_painter.substance_painter_bridge import SubstancePainterBridge
            bridge = SubstancePainterBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key == "photoshop":
            from tech_connector.bridges.photoshop.photoshop_bridge import PhotoshopBridge
            bridge = PhotoshopBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        if provider_key == "gimp":
            from tech_connector.bridges.gimp.gimp_bridge import GimpBridge
            bridge = GimpBridge()
            return PortBoundDccBridge(provider_key, bridge, forced_port) if forced_port else bridge
        raise ValueError(f"No scene snapshot bridge is registered for {provider}.")

    def create_primitive_mesh(self, prim_name: str):
        """Instantiate selected Maya 3D Procedural Quad Primitive (Poly Sphere, Poly Cube, Poly Cylinder)."""
        self.push_viewer_undo_state(f"Create {prim_name}")
        if prim_name == "Cube":
            self.mesh = DCCProceduralPrimitiveFactory.create_cube_primitive()
        elif prim_name == "Cylinder":
            self.mesh = DCCProceduralPrimitiveFactory.create_cylinder_primitive()
        else:
            self.mesh = FBXMeshModel("Sphere_Primitive_Demo")
        self.sync_gpu_viewport(full=True)
        self.frame_mesh_camera()
        if hasattr(self, 'canvas') and self.canvas:
            self.canvas.update()
        if self.isVisible():
            QMessageBox.information(
                self,
                f"{THE_GARDEN_DCC_VIEWER_NAME} Primitive Created",
                f"Created TC primitive '{prim_name}' in {THE_GARDEN_DCC_VIEWER_NAME}.",
            )

    def open_or_import_file_dialog(self):
        """Open supported scene assets and texture maps."""
        file_path, filter_selected = QFileDialog.getOpenFileName(
            self,
            "Open or Import 3D Mesh / Texture",
            "",
            "All Supported Files (*.fbx *.obj *.gltf *.glb *.stl *.usd *.usda *.usdc *.usdz *.abc *.png *.jpg *.tga *.psd);;3D Scene Files (*.fbx *.obj *.gltf *.glb *.stl *.usd *.usda *.usdc *.usdz *.abc);;Texture Maps (*.png *.jpg *.tga *.psd *.exr);;All Files (*)",
            options=QFileDialog.DontUseNativeDialog
        )

        if not file_path:
            return

        ext = Path(file_path).suffix.lower()
        if ext in {".fbx", ".obj", ".gltf", ".glb", ".stl", ".usd", ".usda", ".usdc", ".usdz", ".abc"}:
            if ext != ".obj":
                self.start_native_scene_import(file_path)
                return
            try:
                self.push_viewer_undo_state(f"Open {Path(file_path).name}")
                self.mesh = FBXMeshModel.from_obj(file_path)
            except Exception as exc:
                QMessageBox.warning(self, "OBJ Load Failed", str(exc))
                return
            self.sync_gpu_viewport(full=True)
            self.frame_mesh_camera()
            if hasattr(self, 'canvas') and self.canvas:
                self.canvas.update()
                if self.isVisible():
                    QMessageBox.information(self, "File Opened", f"Loaded OBJ geometry '{Path(file_path).name}' into the 3D viewport.")
        elif ext in {".png", ".jpg", ".jpeg", ".tga", ".psd", ".exr"}:
            new_tex = QImage(file_path)
            if not new_tex.isNull():
                self.push_viewer_undo_state(f"Load texture {Path(file_path).name}")
                self.mesh.albedo_texture = new_tex.scaled(1024, 1024, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                self.mesh.sample_albedo_path = file_path
                self.sync_gpu_viewport(full=False)
                if hasattr(self, 'canvas') and self.canvas:
                    self.canvas.update()
                if self.isVisible():
                    QMessageBox.information(self, "Texture Loaded", f"Successfully applied texture map '{Path(file_path).name}' to Albedo channel!")

    def compose_usd_layers_dialog(self) -> None:
        if self._usd_composition_thread is not None:
            QMessageBox.information(self, "OpenUSD Composition", "A USD composition is already running.")
            return
        paths, _filter = QFileDialog.getOpenFileNames(
            self,
            "Select OpenUSD Layers (Strongest First)",
            "",
            "OpenUSD Layers (*.usd *.usda *.usdc *.usdz)",
            options=QFileDialog.DontUseNativeDialog,
        )
        if not paths:
            return
        output_path, _filter = QFileDialog.getSaveFileName(
            self,
            "Save Composed OpenUSD Stage",
            str(Path(paths[0]).with_name(Path(paths[0]).stem + "_composed.usda")),
            "OpenUSD ASCII (*.usda);;OpenUSD (*.usd);;OpenUSD Crate (*.usdc)",
            options=QFileDialog.DontUseNativeDialog,
        )
        if not output_path:
            return
        from tech_connector.game_engine.scene.usd_composition_service import UsdComposition, UsdLayerSpec

        composition = UsdComposition([
            UsdLayerSpec(str(path), role="source" if index else "strongest_override")
            for index, path in enumerate(paths)
        ])
        self._start_usd_composition(composition, output_path)

    def _start_usd_composition(self, composition: object, output_path: str) -> None:
        thread = QThread(self)
        worker = UsdCompositionWorker(composition, output_path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_usd_composition)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda current=thread: self._finish_usd_composition_thread(current))
        thread.finished.connect(thread.deleteLater)
        self._usd_composition_thread = thread
        self._usd_composition_worker = worker
        self._resolved_shaded_status = f"Composing OpenUSD stage: {Path(output_path).name}"
        self.update_viewport_status()
        thread.start()

    @Slot(bool, object, object, str)
    def _capture_usd_composition(self, ok: bool, composition: object, result: object, message: str) -> None:
        if not ok or result is None:
            self._resolved_shaded_status = f"OpenUSD composition failed: {message}"
            self.update_viewport_status()
            if self.isVisible():
                QMessageBox.warning(self, "OpenUSD Composition Failed", str(message))
            return
        self._usd_composition = composition
        self._usd_composition_result = result
        manifest = dict(getattr(result, "manifest", {}) or {})
        self._resolved_shaded_status = (
            f"OpenUSD ready: {manifest.get('prim_count', 0)} prim(s), "
            f"{manifest.get('layer_count', 0)} layer(s)"
        )
        self.update_viewport_status()
        self.start_native_scene_import(str(getattr(result, "output_path", "") or ""))

    def _finish_usd_composition_thread(self, thread: QThread) -> None:
        if self._usd_composition_thread is thread:
            self._usd_composition_thread = None
            self._usd_composition_worker = None

    def _detach_usd_composition_worker(self) -> None:
        thread = getattr(self, "_usd_composition_thread", None)
        worker = getattr(self, "_usd_composition_worker", None)
        self._usd_composition_thread = None
        self._usd_composition_worker = None
        if thread is None:
            return
        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self._capture_usd_composition)
            except Exception:
                pass
        self._release_background_thread(thread)

    def show_usd_composition_status(self) -> None:
        composition = getattr(self, "_usd_composition", None)
        if composition is None:
            QMessageBox.information(self, "USD Composition Status", "No OpenUSD composition is attached to this scene.")
            return
        changes = composition.source_changes()
        result = getattr(self, "_usd_composition_result", None)
        manifest = dict(getattr(result, "manifest", {}) or {})
        lines = [
            f"Layers: {len(composition.layers)}",
            f"Prims: {manifest.get('prim_count', 'not composed')}",
            f"Output: {getattr(result, 'output_path', '') or 'not composed'}",
            "",
        ]
        for index, (layer, change) in enumerate(zip(composition.layers, changes), 1):
            state = "changed" if change.get("changed") else ("available" if change.get("current", {}).get("exists") else "missing")
            lines.append(f"{index}. [{state}] {layer.role}: {layer.path}")
        diagnostics = manifest.get("diagnostics") or []
        if diagnostics:
            lines.extend(["", "Diagnostics:"])
            lines.extend(str(item.get("message") or item) for item in diagnostics[:20])
        QMessageBox.information(self, "USD Composition Status", "\n".join(lines))

    def start_native_scene_import(self, path: str) -> None:
        if getattr(self, "_native_fbx_import_thread", None) is not None:
            QMessageBox.information(self, "Scene Import", "A scene import is already running.")
            return
        from tech_connector.game_engine.scene.native_fbx_service import native_scene_import_capabilities

        capabilities = native_scene_import_capabilities()
        extension = Path(path).suffix.lower()
        format_capability = dict((capabilities.get("formats") or {}).get(extension) or {})
        if not format_capability.get("available"):
            limitations = "\n".join(str(item) for item in capabilities.get("limitations") or [])
            QMessageBox.warning(
                self,
                "Scene Import Backend Unavailable",
                limitations or f"No importer is available for {extension or 'this file type'}.",
            )
            return
        thread = QThread(self)
        worker = NativeFbxImportWorker(path)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_native_fbx_import)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(lambda current=thread: self._finish_native_fbx_import_thread(current))
        thread.finished.connect(thread.deleteLater)
        self._native_fbx_import_thread = thread
        self._native_fbx_import_worker = worker
        self._resolved_shaded_status = f"Importing via external Blender converter: {Path(path).name}"
        self.update_viewport_status()
        thread.start()

    def start_native_fbx_import(self, path: str) -> None:
        """Compatibility entry point retained for existing callers."""
        self.start_native_scene_import(path)

    @Slot(bool, object, str)
    def _capture_native_fbx_import(self, ok: bool, asset: object, message: str) -> None:
        if not ok or asset is None:
            self._resolved_shaded_status = f"Scene import failed: {message}"
            self.update_viewport_status()
            if self.isVisible():
                QMessageBox.warning(self, "Scene Import Failed", str(message))
            return
        try:
            model = FBXMeshModel.from_native_fbx_asset(asset)
            graph, blobs = asset.to_editable_rig_graph()
            self._clear_dcc_timeline_snapshot_cache()
            self._dcc_scene_snapshots = {}
            self._dcc_snapshot_signatures = {}
            self._loaded_scene_providers = []
            self._dcc_deformation_bindings = {}
            self._dcc_deformation_binding_fingerprints = {}
            self._native_scene_model = model
            self._native_fbx_asset = asset
            self._native_scene_asset = asset
            self.mesh = model
            self.editable_rig_graph = graph
            self._federated_scene_blobs = blobs
            self._federated_scene_path = ""
            self._scene_lifecycle.mark_dirty()
            self._scene_lifecycle.mark_dirty()
            self._scene_lifecycle.mark_dirty()
            self._install_native_fbx_deformation_runtime(asset)
            manifest = dict(getattr(asset, "manifest", {}) or {})
            self._dcc_timeline_frame_start = int(manifest.get("frame_start", 1) or 1)
            self._dcc_timeline_frame_end = int(manifest.get("frame_end", self._dcc_timeline_frame_start) or self._dcc_timeline_frame_start)
            self._current_dcc_frame = self._dcc_timeline_frame_start
            timeline = getattr(self, "anim_timeline", None)
            sequence = getattr(timeline, "sequence", None)
            if sequence is not None:
                timeline.scrub_slider.frame_start = self._dcc_timeline_frame_start
                from tech_connector.ui.game_engine.animation_timeline import LayerStack

                frame_count = max(1, self._dcc_timeline_frame_end - self._dcc_timeline_frame_start + 1)
                sequence.frames = [LayerStack(sequence.width, sequence.height) for _ in range(frame_count)]
                sequence.current_frame_index = 0
                sequence.fps = max(1, int(round(float(manifest.get("fps", 24.0) or 24.0))))
                timeline.update_timeline_ui()
            self.sync_gpu_viewport(full=True)
            self.frame_mesh_camera()
            self.refresh_scene_outliner()
            self._resolved_shaded_status = (
                f"Editable {str(manifest.get('source_format') or 'scene').upper()} ready: "
                f"{len(manifest.get('meshes') or [])} mesh(es), "
                f"{len(graph.joints)} joint(s), {len(graph.skins)} skin(s)"
            )
            self.update_viewport_status()
            if hasattr(self, "canvas") and self.canvas:
                self.canvas.update()
        except Exception as exc:
            self._resolved_shaded_status = f"Imported scene build failed: {exc}"
            self.update_viewport_status()
            if self.isVisible():
                QMessageBox.warning(self, "Imported Scene Build Failed", str(exc))

    def _finish_native_fbx_import_thread(self, thread: QThread) -> None:
        if getattr(self, "_native_fbx_import_thread", None) is thread:
            self._native_fbx_import_thread = None
            self._native_fbx_import_worker = None

    def _detach_native_fbx_import_worker(self) -> None:
        thread = getattr(self, "_native_fbx_import_thread", None)
        worker = getattr(self, "_native_fbx_import_worker", None)
        self._native_fbx_import_thread = None
        self._native_fbx_import_worker = None
        if thread is None:
            return
        if worker is not None:
            worker.cancel()
            try:
                worker.finished.disconnect(self._capture_native_fbx_import)
            except Exception:
                pass
        try:
            thread.requestInterruption()
            thread.setParent(QApplication.instance())
        except Exception:
            pass

    def reset_demo_sphere(self):
        """Reset 3D camera transform and restore pristine default checkered grid & sci-fi emblem sample PBR texture map."""
        self.push_viewer_undo_state("Reset sphere")
        self.viewport_camera.left_handed = False
        self._detach_scene_model_compile()
        self._detach_native_fbx_import_worker()
        self.camera_rot_x = 15.0
        self.camera_rot_y = -30.0
        self.camera_zoom = 4.0
        self.camera_pan_x = 0.0
        self.camera_pan_y = 0.0
        self.mesh = FBXMeshModel("Sphere_Primitive_Demo")
        self._native_scene_model = None
        self._native_fbx_asset = None
        self._native_fbx_current_pose = None
        self._dcc_deformation_bindings.pop("native_fbx", None)
        self._dcc_scene_snapshots = {}
        self._dcc_snapshot_signatures = {}
        self._loaded_scene_providers = []
        self._selected_scene_proxy = None
        self._clear_dcc_timeline_snapshot_cache()
        self.sync_gpu_viewport(full=True)
        self.frame_mesh_camera()
        self.refresh_scene_outliner()
        self.update_instance_details_panel()
        self._refresh_camera_authority_choices()
        self._resolved_shaded_status = "Scene reset to the demo sphere"
        self.update_viewport_status()
        if hasattr(self, 'canvas') and self.canvas:
            self.canvas.update()

    def _commit_native_fbx_transform_override(
        self,
        native_id: str,
        *,
        translation_delta_shared: tuple[float, float, float] | None = None,
        rotation: tuple[float, float, float] | None = None,
        scale: tuple[float, float, float] | None = None,
    ) -> None:
        """Persist one local FBX object override and rebuild from immutable source buffers."""
        native_model = getattr(self, "_native_scene_model", None)
        if native_model is None:
            raise RuntimeError("No editable native FBX asset is loaded.")
        manifest = copy.deepcopy(dict(getattr(native_model, "native_fbx_manifest", {}) or {}))
        mesh_item = next(
            (
                item for item in manifest.get("meshes") or []
                if str(item.get("native_id") or item.get("name") or "") == str(native_id)
            ),
            None,
        )
        if mesh_item is None:
            raise KeyError(f"Native FBX object does not exist: {native_id}")
        authored = dict(mesh_item.get("tech_connector_transform") or {})
        if translation_delta_shared is not None:
            previous = list(authored.get("translation_shared_cm") or (0.0, 0.0, 0.0))
            previous = (previous + [0.0, 0.0, 0.0])[:3]
            authored["translation_shared_cm"] = [
                float(previous[index]) + float(translation_delta_shared[index])
                for index in range(3)
            ]
        if rotation is not None:
            authored["rotation_degrees"] = [float(value) for value in rotation[:3]]
        if scale is not None:
            authored["scale"] = [max(0.001, float(value)) for value in scale[:3]]
        mesh_item["tech_connector_transform"] = authored

        float_bytes = (getattr(self, "_federated_scene_blobs", {}) or {}).get("native_fbx/buffers.f32", b"")
        integer_bytes = (getattr(self, "_federated_scene_blobs", {}) or {}).get("native_fbx/buffers.u32", b"")
        if not float_bytes or not integer_bytes:
            raise RuntimeError("The native FBX source buffers are not available for an editable rebuild.")
        from tech_connector.game_engine.scene.native_fbx_service import NativeFbxAsset

        packed_floats = array.array("f")
        packed_floats.frombytes(float_bytes)
        packed_integers = array.array("I")
        packed_integers.frombytes(integer_bytes)
        asset = NativeFbxAsset(
            str(getattr(native_model, "source_path", "") or ""),
            manifest,
            packed_floats,
            packed_integers,
        )
        replacement = FBXMeshModel.from_native_fbx_asset(asset)
        selected_key = f"native_fbx:{native_id}"
        preserved_center = getattr(self.mesh, "scene_center", None)
        preserved_scale = getattr(self.mesh, "scene_scale", None)
        self._native_scene_model = replacement
        self._native_fbx_asset = asset
        self._install_native_fbx_deformation_runtime(asset)
        self.mesh = self._compose_loaded_scene_model(
            scene_center=preserved_center,
            scene_scale=preserved_scale,
        )
        self._selected_scene_proxy = next(
            (
                proxy for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []
                if str(proxy.get("source_key") or "") == selected_key
                or (
                    str(proxy.get("provider_id") or "") == "native_fbx"
                    and str(proxy.get("native_id") or "") == str(native_id)
                )
            ),
            None,
        )
        self.sync_gpu_viewport(full=True)
        self.refresh_scene_outliner()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def _install_native_fbx_deformation_runtime(self, asset: Any) -> dict[str, Any] | None:
        """Compile one native skin once; subsequent rig edits upload only joint matrices."""
        if not isinstance(getattr(self, "editable_rig_graph", None), EditableRigGraph):
            return None
        binding = asset.build_deformation_binding(self.editable_rig_graph)
        if not binding.get("meshes"):
            self._dcc_deformation_bindings.pop("native_fbx", None)
            self._native_fbx_current_pose = None
            return None
        self._dcc_deformation_bindings["native_fbx"] = binding
        self._native_fbx_current_pose = binding.get("initial_pose")
        return binding

    def _apply_native_fbx_animation_frame(self, frame: int) -> tuple[bool, str]:
        asset = getattr(self, "_native_fbx_asset", None)
        binding = (getattr(self, "_dcc_deformation_bindings", {}) or {}).get("native_fbx")
        if asset is None or not isinstance(binding, dict):
            return False, ""
        try:
            pose = asset.deformation_pose_at_frame(
                binding,
                int(frame),
                graph=self.editable_rig_graph,
            )
            binding["current_pose"] = pose
            self._native_fbx_current_pose = pose
            changed = False
            gpu = getattr(self, "gpu_viewport", None)
            if self.gpu_surface_active() and gpu is not None:
                changed = bool(gpu.update_deformation_pose("native_fbx", binding, pose))
            selected_joint_id = str(getattr(self, "_selected_rig_joint_id", "") or "")
            if selected_joint_id:
                self._selected_scene_proxy = self._scene_proxy_for_native_rig_joint(selected_joint_id)
            if getattr(self, "canvas", None) is not None:
                self.canvas.update()
            source = str(pose.get("pose_source") or "local_graph").replace("_", " ")
            return changed, f"Native FBX frame {int(frame)}: {source} pose"
        except Exception as exc:
            return False, f"Native FBX frame {int(frame)} failed: {exc}"

    def _refresh_native_fbx_rig_pose(self) -> tuple[bool, str]:
        binding = (getattr(self, "_dcc_deformation_bindings", {}) or {}).get("native_fbx")
        if not isinstance(binding, dict):
            return False, "The native FBX has no compiled skin binding."
        from tech_connector.game_engine.scene.native_fbx_service import build_native_fbx_deformation_pose

        pose = build_native_fbx_deformation_pose(self.editable_rig_graph, binding)
        binding["current_pose"] = pose
        self._native_fbx_current_pose = pose
        changed = False
        gpu = getattr(self, "gpu_viewport", None)
        if self.gpu_surface_active() and gpu is not None:
            changed = bool(gpu.update_deformation_pose("native_fbx", binding, pose))
        selected_joint_id = str(getattr(self, "_selected_rig_joint_id", "") or "")
        if selected_joint_id:
            self._selected_scene_proxy = self._scene_proxy_for_native_rig_joint(selected_joint_id)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        return changed, "Native rig pose evaluated locally."

    def _install_tc_native_deformation_runtime(self, compiled_binding: Any = None) -> None:
        from tech_connector.game_engine.scene.native_fbx_service import (
            build_rig_graph_deformation_binding,
        )

        binding = compiled_binding if isinstance(compiled_binding, dict) else build_rig_graph_deformation_binding(
            self.editable_rig_graph,
            getattr(self, "_federated_scene_blobs", {}) or {},
            provider_id="tech_connector",
        )
        if not binding.get("meshes") or binding.get("contract_errors"):
            self._dcc_deformation_bindings.pop("tech_connector", None)
            return
        binding["current_pose"] = binding.get("initial_pose")
        self._dcc_deformation_bindings["tech_connector"] = binding

    def _refresh_tc_native_rig_pose(self) -> tuple[bool, str]:
        binding = (getattr(self, "_dcc_deformation_bindings", {}) or {}).get("tech_connector")
        if not isinstance(binding, dict):
            return False, "The converted rig has no executable skin binding."
        from tech_connector.game_engine.scene.native_fbx_service import (
            build_native_fbx_deformation_pose,
        )

        pose = build_native_fbx_deformation_pose(self.editable_rig_graph, binding)
        binding["current_pose"] = pose
        changed = False
        gpu = getattr(self, "gpu_viewport", None)
        if self.gpu_surface_active() and gpu is not None:
            changed = bool(gpu.update_deformation_pose("tech_connector", binding, pose))
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()
        return changed, "Converted rig pose evaluated locally."

    def _request_tc_native_rig_pose_refresh(self) -> None:
        """Coalesce local rig edits and evaluate the settled pose off the UI thread."""
        binding = (getattr(self, "_dcc_deformation_bindings", {}) or {}).get("tech_connector")
        graph = getattr(self, "editable_rig_graph", None)
        if not isinstance(binding, dict) or not isinstance(graph, EditableRigGraph):
            return
        if not isinstance(self, QObject):
            self._refresh_tc_native_rig_pose()
            return
        if getattr(self, "_tc_rig_pose_thread", None) is not None:
            self._tc_rig_pose_pending = True
            return

        # Freeze the authored graph before handing it to a worker. A second
        # drag can safely update the live graph and is coalesced below.
        frozen_graph = EditableRigGraph.from_dict(graph.to_dict())
        from tech_connector.ui.dcc_viewer.mesh_painter.workers import TCRigPoseWorker

        thread = QThread(self)
        worker = TCRigPoseWorker(frozen_graph, binding)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_tc_native_rig_pose)
        worker.finished.connect(thread.quit)
        thread.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(self._finish_tc_native_rig_pose_refresh)
        self._tc_rig_pose_thread = thread
        self._tc_rig_pose_worker = worker
        self._tc_rig_pose_pending = False
        thread.start()

    @Slot(bool, object, str, float)
    def _capture_tc_native_rig_pose(
        self,
        ok: bool,
        pose: dict[str, Any],
        error: str,
        elapsed_ms: float,
    ) -> None:
        if not ok:
            self._resolved_shaded_status = f"Converted rig evaluation failed: {error}"
            self.update_viewport_status()
            return
        binding = (getattr(self, "_dcc_deformation_bindings", {}) or {}).get("tech_connector")
        if not isinstance(binding, dict):
            return
        binding["current_pose"] = pose
        gpu = getattr(self, "gpu_viewport", None)
        if self.gpu_surface_active() and gpu is not None:
            gpu.update_deformation_pose("tech_connector", binding, pose)
        self._last_tc_rig_evaluation_ms = float(elapsed_ms)
        if getattr(self, "canvas", None) is not None:
            self.canvas.update()

    @Slot()
    def _finish_tc_native_rig_pose_refresh(self) -> None:
        self._tc_rig_pose_thread = None
        self._tc_rig_pose_worker = None
        if bool(getattr(self, "_tc_rig_pose_pending", False)):
            self._tc_rig_pose_pending = False
            QTimer.singleShot(0, self._request_tc_native_rig_pose_refresh)

    def _commit_native_fbx_joint_transform(
        self,
        joint_id: str,
        *,
        translation_delta_shared: tuple[float, float, float] | None = None,
        rotation: tuple[float, float, float] | None = None,
        scale: tuple[float, float, float] | None = None,
    ) -> None:
        from tech_connector.game_engine.scene.native_fbx_service import apply_native_joint_matrix_override

        apply_native_joint_matrix_override(
            self.editable_rig_graph,
            joint_id,
            translation_delta=translation_delta_shared,
            rotation_degrees=rotation,
            scale=scale,
        )
        self._refresh_native_fbx_rig_pose()

    def _commit_tc_native_proxy_channels(
        self,
        proxy: SceneProxyInstance | dict[str, Any],
        *,
        translation: tuple[float, float, float] | None = None,
        rotation: tuple[float, float, float] | None = None,
        scale: tuple[float, float, float] | None = None,
    ) -> str:
        """Persist converted TC content locally without consulting its source DCC."""
        native_id = str(proxy.get("native_id") or "")
        graph = getattr(self, "editable_rig_graph", None)
        node_id = native_id if isinstance(graph, EditableRigGraph) and native_id in graph.nodes else str(
            getattr(self, "_selected_rig_node_id", "") or ""
        )
        updated = False
        if isinstance(graph, EditableRigGraph) and node_id in graph.nodes:
            node = graph.nodes[node_id]
            if str(node.get("edit_policy") or "full") != "full":
                raise PermissionError("This converted rig node is not locally editable.")
            attributes = node.setdefault("attributes", {})
            if translation is not None:
                attributes["translate"] = [float(value) for value in translation]
            if rotation is not None:
                attributes["rotate"] = [float(value) for value in rotation]
            if scale is not None:
                attributes["scale"] = [float(value) for value in scale]
            graph.evaluate_direct_attribute_connections()
            updated = True

        snapshot = getattr(self, "_tc_native_scene_snapshot", None)
        if not isinstance(snapshot, dict):
            snapshot = next(
                (
                    value for value in (getattr(self, "_dcc_scene_snapshots", {}) or {}).values()
                    if isinstance(value, dict)
                    and dcc_provider_base_key(str(value.get("provider_id") or "")) == "tech_connector"
                ),
                None,
            )
        if isinstance(snapshot, dict):
            snapshot_object = next(
                (
                    item for item in snapshot.get("objects") or ()
                    if isinstance(item, dict) and str(item.get("native_id") or item.get("id") or "") == native_id
                ),
                None,
            )
            if snapshot_object is not None:
                if translation is not None:
                    snapshot_object["translation"] = [float(value) for value in translation]
                if rotation is not None:
                    snapshot_object["rotation"] = [float(value) for value in rotation]
                if scale is not None:
                    snapshot_object["scale"] = [float(value) for value in scale]
                updated = True

        if not updated:
            raise KeyError(f"Converted TC object does not exist: {native_id}")
        proxy["sync_state"] = "dirty"
        if isinstance(graph, EditableRigGraph) and node_id in graph.nodes:
            refresh_pose = getattr(self, "_request_tc_native_rig_pose_refresh", None)
            if callable(refresh_pose):
                refresh_pose()
        self._scene_lifecycle.mark_dirty()
        return str(proxy.get("name") or native_id)

    def commit_selected_proxy_transform(self) -> tuple[bool, str]:
        mode = str(getattr(self, "viewport_mode", "Translate") or "Translate")
        if mode == "Translate":
            return self.commit_selected_proxy_translation()
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not proxy:
            return False, "No scene proxy is selected."
        provider = str(proxy.get("provider_id") or "")
        native_id = str(proxy.get("native_id") or "")
        if not provider or not native_id:
            return False, "Selected proxy does not have a native target."
        rotation = proxy.pop("_pending_rotation_absolute", None)
        scale = proxy.pop("_pending_scale_absolute", None)
        if rotation is None and scale is None:
            return True, "No transform change to commit."
        try:
            if provider == "tech_connector":
                entity = self._runtime_entity_for_proxy(proxy)
                if entity is None:
                    target_name = self._commit_tc_native_proxy_channels(
                        proxy,
                        rotation=tuple(float(v) for v in rotation) if rotation is not None else None,
                        scale=tuple(float(v) for v in scale) if scale is not None else None,
                    )
                    self._resolved_shaded_status = f"{mode} committed locally: {target_name}"
                    self.auto_key_committed_transform(proxy, "rotate" if rotation is not None else "scale")
                    self.update_viewport_status()
                    return True, self._resolved_shaded_status
                if bool(entity.get("editor_locked", False)): return False, "The selected level actor is locked."
                transform = entity.setdefault("transform", {})
                old_rotation = list(transform.get("rotation") or (0.0, 0.0, 0.0)); old_scale = list(transform.get("scale") or (1.0, 1.0, 1.0))
                if rotation is not None: transform["rotation"] = [float(v) for v in rotation]
                if scale is not None: transform["scale"] = [float(v) for v in scale]
                rotation_delta = [float(transform.get("rotation", old_rotation)[i]) - float(old_rotation[i]) for i in range(3)]
                scale_ratio = [float(transform.get("scale", old_scale)[i]) / max(1.0e-9, float(old_scale[i])) for i in range(3)]
                for other_proxy in self._editable_selected_level_actor_proxies():
                    if other_proxy is proxy: continue
                    other = self._runtime_entity_for_proxy(other_proxy)
                    if other is None: continue
                    other_transform = other.setdefault("transform", {}); local = dict(other_proxy.get("local_transform") or {})
                    if rotation is not None:
                        angles = list(other_transform.get("rotation") or (0.0, 0.0, 0.0)); other_transform["rotation"] = [float(angles[i]) + rotation_delta[i] for i in range(3)]; local["rotation"] = list(other_transform["rotation"])
                    if scale is not None:
                        values = list(other_transform.get("scale") or (1.0, 1.0, 1.0)); other_transform["scale"] = [float(values[i]) * scale_ratio[i] for i in range(3)]; local["scale"] = list(other_transform["scale"])
                    other_proxy["local_transform"] = local; other_proxy["sync_state"] = "dirty"
                proxy["sync_state"] = "dirty"; self._scene_lifecycle.mark_dirty()
                self._resolved_shaded_status = f"{mode} committed: {entity.get('name') or native_id}"
                self.auto_key_committed_transform(proxy, "rotate" if rotation is not None else "scale"); self.update_viewport_status()
                return True, self._resolved_shaded_status
            if dcc_provider_base_key(provider) == "native_fbx":
                if native_id in self.editable_rig_graph.joints:
                    self._commit_native_fbx_joint_transform(
                        native_id,
                        rotation=tuple(float(v) for v in rotation) if rotation is not None else None,
                        scale=tuple(float(v) for v in scale) if scale is not None else None,
                    )
                    target_label = "joint"
                else:
                    self._commit_native_fbx_transform_override(
                        native_id,
                        rotation=tuple(float(v) for v in rotation) if rotation is not None else None,
                        scale=tuple(float(v) for v in scale) if scale is not None else None,
                    )
                    target_label = "object"
                self._resolved_shaded_status = (
                    f"{mode} committed: native FBX {target_label} {proxy.get('name') or native_id}"
                )
                self.auto_key_committed_transform(proxy, "rotate" if rotation is not None else "scale")
                self.update_viewport_status()
                return True, self._resolved_shaded_status
            transaction_id = self._next_dcc_transform_transaction_id(provider, native_id)
            candidates = self._post_edit_sample_targets(provider, native_id)
            operation = lambda: self._execute_transform_and_resolve_affected_meshes(
                provider,
                native_id,
                lambda: self.apply_shared_transform_to_native_object(
                    provider, native_id,
                    rotation=tuple(float(v) for v in rotation) if rotation is not None else None,
                    scale=tuple(float(v) for v in scale) if scale is not None else None,
                    transaction_id=transaction_id,
                ),
                candidates,
            )
            self._queue_async_dcc_transform_commit(
                provider, operation,
                {
                    "proxy": proxy,
                    "native_id": native_id,
                    "transaction_id": transaction_id,
                    "label": f"{mode} {provider}:{proxy.get('name') or native_id}",
                },
            )
            self._resolved_shaded_status = f"{mode} preview applied; syncing {provider}…"
            self.auto_key_committed_transform(proxy, "rotate" if rotation is not None else "scale")
            self.update_viewport_status()
            return True, self._resolved_shaded_status
        except Exception as exc:
            if self.isVisible():
                QMessageBox.warning(self, "Transform Commit Failed", str(exc))
            return False, str(exc)

    def commit_selected_proxy_translation(self) -> tuple[bool, str]:
        proxy = getattr(self, "_selected_scene_proxy", None)
        if not proxy:
            return False, "No scene proxy is selected."
        snapped_delta = proxy.pop("_pending_shared_snapped_delta", None)
        if isinstance(proxy, SceneProxyInstance):
            shared_delta = tuple(float(v) for v in proxy.pending_shared_delta)
            proxy.pending_shared_delta = (0.0, 0.0, 0.0)
        else:
            shared_delta = tuple(float(v) for v in (proxy.pop("_pending_shared_delta", (0.0, 0.0, 0.0)) or (0.0, 0.0, 0.0)))
        if snapped_delta is not None:
            shared_delta = tuple(float(v) for v in snapped_delta)
        if max(abs(v) for v in shared_delta) <= 1.0e-6:
            return True, "No transform change to commit."
        provider = str(proxy.get("provider_id") or "")
        native_id = str(proxy.get("native_id") or "")
        if not provider or not native_id:
            return False, "Selected proxy does not have a native target."
        try:
            if provider == "tech_connector":
                entity = self._runtime_entity_for_proxy(proxy)
                if entity is None:
                    graph = getattr(self, "editable_rig_graph", None)
                    graph_node = graph.nodes.get(native_id) if isinstance(graph, EditableRigGraph) else None
                    if graph_node is None and isinstance(graph, EditableRigGraph):
                        graph_node = graph.nodes.get(str(getattr(self, "_selected_rig_node_id", "") or ""))
                    current_translation = list(
                        (graph_node or {}).get("attributes", {}).get("translate")
                        or (0.0, 0.0, 0.0)
                    )
                    while len(current_translation) < 3:
                        current_translation.append(0.0)
                    target_translation = tuple(
                        float(current_translation[index]) + float(shared_delta[index])
                        for index in range(3)
                    )
                    target_name = self._commit_tc_native_proxy_channels(
                        proxy,
                        translation=target_translation,
                    )
                    self._resolved_shaded_status = f"Moved converted TC object locally: {target_name}"
                    self.auto_key_committed_transform(proxy, "translate")
                    self.update_viewport_status()
                    return True, self._resolved_shaded_status
                if bool(entity.get("editor_locked", False)): return False, "The selected level actor is locked."
                transform = entity.setdefault("transform", {}); transform["position"] = [float(v) for v in (proxy.get("local_transform") or {}).get("translation", proxy.get("center") or (0.0, 0.0, 0.0))]
                for other_proxy in self._editable_selected_level_actor_proxies():
                    if other_proxy is proxy: continue
                    other = self._runtime_entity_for_proxy(other_proxy)
                    if other is None: continue
                    other_transform = other.setdefault("transform", {}); position = list(other_transform.get("position") or (0.0, 0.0, 0.0))
                    position = [float(position[i]) + float(shared_delta[i]) for i in range(3)]; other_transform["position"] = position
                    self._offset_proxy_preview(other_proxy, shared_delta); local = dict(other_proxy.get("local_transform") or {}); local["translation"] = position; other_proxy["local_transform"] = local; other_proxy["sync_state"] = "dirty"
                proxy["sync_state"] = "dirty"; self._scene_lifecycle.mark_dirty()
                self._resolved_shaded_status = f"Moved level actor: {entity.get('name') or native_id}"
                self.auto_key_committed_transform(proxy, "translate"); self.update_viewport_status()
                return True, self._resolved_shaded_status
            if dcc_provider_base_key(provider) == "native_fbx":
                if native_id in self.editable_rig_graph.joints:
                    self._commit_native_fbx_joint_transform(
                        native_id,
                        translation_delta_shared=shared_delta,
                    )
                    target_label = "joint"
                else:
                    self._commit_native_fbx_transform_override(
                        native_id,
                        translation_delta_shared=shared_delta,
                    )
                    target_label = "object"
                self._resolved_shaded_status = (
                    f"Moved native FBX {target_label}: {proxy.get('name') or native_id}"
                )
                self.auto_key_committed_transform(proxy, "translate")
                self.update_viewport_status()
                return True, self._resolved_shaded_status
            transaction_id = self._next_dcc_transform_transaction_id(provider, native_id)
            candidates = self._post_edit_sample_targets(provider, native_id)
            operation = lambda: self._execute_transform_and_resolve_affected_meshes(
                provider,
                native_id,
                lambda: self._apply_shared_translation_transaction(
                    provider, native_id, shared_delta, transaction_id=transaction_id
                ),
                candidates,
            )
            self._queue_async_dcc_transform_commit(
                provider, operation,
                {
                    "proxy": proxy,
                    "native_id": native_id,
                    "transaction_id": transaction_id,
                    "rollback_delta": tuple(-value for value in shared_delta),
                    "label": f"Move {provider}:{proxy.get('name') or native_id}",
                },
            )
            self._resolved_shaded_status = f"Move preview applied; syncing {provider}…"
            self.auto_key_committed_transform(proxy, "translate")
            self.update_viewport_status()
            return True, self._resolved_shaded_status
        except Exception as exc:
            inverse = tuple(-v for v in shared_delta)
            self._offset_proxy_preview(proxy, inverse)
            if self.isVisible():
                QMessageBox.warning(self, "Transform Commit Failed", str(exc))
            return False, str(exc)

    def _queue_async_dcc_transform_commit(
        self,
        provider: str,
        operation: Any,
        context: dict[str, Any],
    ) -> None:
        """Commit a DCC edit without blocking Qt or rebuilding the scene."""
        # Lightweight headless mixin harnesses are not QObjects and cannot own
        # a QThread.  Keep their deterministic direct-execution behavior; the
        # real viewer is a QWidget and always takes the asynchronous path.
        if not isinstance(self, QObject):
            operation()
            return
        # Live polling must not race a TC-authored Maya edit and then treat its
        # intermediate evaluation state as a new user edit.
        self._dcc_transform_echo_suppress_until = time.monotonic() + 1.0
        queue = getattr(self, "_dcc_transform_commit_queue", None)
        if queue is None:
            queue = []
            self._dcc_transform_commit_queue = queue
        item = (str(provider), operation, dict(context or {}))
        if getattr(self, "_dcc_transform_commit_thread", None) is not None:
            queue.append(item)
            self._resolved_shaded_status = f"Queued {context.get('label') or 'DCC transform'}"
            self.update_viewport_status()
            return
        self._start_async_dcc_transform_commit(*item)

    def _loaded_mesh_native_ids_for_provider(self, provider: str) -> list[str]:
        """Return loaded mesh transforms that can be updated in place."""
        result = []
        for proxy in getattr(self.mesh, "scene_proxy_objects", []) or []:
            if not isinstance(proxy, (dict, SceneProxyInstance)):
                continue
            if str(proxy.get("provider_id") or "").lower() != str(provider).lower():
                continue
            mesh_data = proxy.get("mesh_data")
            topology_state = str(
                mesh_data.get("topology_state", "")
                if isinstance(mesh_data, dict)
                else getattr(mesh_data, "topology_state", "")
                or ""
            )
            native_id = str(proxy.get("native_id") or "")
            if native_id and topology_state == "mesh" and bool(proxy.get("visible", True)):
                result.append(native_id)
        return list(dict.fromkeys(result))

    def _next_dcc_transform_transaction_id(self, provider: str, native_id: str) -> str:
        sequence = int(getattr(self, "_dcc_transform_transaction_sequence", 0) or 0) + 1
        self._dcc_transform_transaction_sequence = sequence
        provider_key = dcc_provider_base_key(provider) or "dcc"
        return f"tc-{provider_key}-{sequence}-{time.monotonic_ns()}"

    def _apply_shared_translation_transaction(
        self,
        provider: str,
        native_id: str,
        shared_delta: tuple[float, float, float],
        *,
        transaction_id: str,
    ) -> None:
        operation = self.apply_shared_translation_to_native_object
        # Preserve compatibility with small host/test adapters which override
        # the legacy three-argument method while the full viewer uses the
        # transaction-aware bridge implementation.
        if "transaction_id" in inspect.signature(operation).parameters:
            operation(provider, native_id, shared_delta, transaction_id=transaction_id)
        else:
            operation(provider, native_id, shared_delta)

    def _post_edit_sample_targets(self, provider: str, native_id: str) -> list[str]:
        """Return a bounded settled-pose sample for one outbound DCC edit.

        Maya owns rig evaluation. Garden authors only the selected control,
        then reads back a small visible result after release instead of
        traversing the dependency graph on the interaction's critical path.
        """
        if dcc_provider_base_key(provider) == "maya":
            target_builder = getattr(self, "_fast_dcc_snapshot_kwargs_for_provider", None)
            kwargs = target_builder(provider) if callable(target_builder) else {}
            kwargs = kwargs or {}
            targets = [str(value) for value in (kwargs.get("target_native_ids") or []) if str(value)]
            if native_id and native_id not in targets:
                targets.append(native_id)
            return list(dict.fromkeys(targets))
        return self._loaded_mesh_native_ids_for_provider(provider)

    def _execute_transform_and_resolve_affected_meshes(
        self,
        provider: str,
        native_id: str,
        operation: Any,
        candidate_mesh_ids: list[str],
    ) -> dict[str, Any]:
        """Apply one authored edit and describe the bounded settled sample."""
        operation()
        affected: list[str] = []
        dependency_resolved = False
        if dcc_provider_base_key(provider) == "maya":
            # Do not run listHistory/listConnections after every mouse release.
            # Maya has already evaluated the rig after the xform command. The
            # next command samples this bounded set, including the authored
            # control, and returns the authoritative evaluated result to TC.
            affected = list(dict.fromkeys(str(value) for value in candidate_mesh_ids if str(value)))
            dependency_resolved = True
        return {
            "affected_native_ids": affected,
            "dependency_resolved": dependency_resolved,
            "node_transform": {},
        }

    def _query_maya_affected_meshes(
        self,
        provider: str,
        native_id: str,
        candidate_mesh_ids: list[str],
    ) -> dict[str, Any] | None:
        """Resolve transform/control dependencies using a Maya-side cached index."""
        candidates_json = json.dumps(list(dict.fromkeys(str(item) for item in candidate_mesh_ids if str(item))))
        code = f'''
import json
import maya.cmds as cmds

_tc_changed = {str(native_id)!r}
_tc_candidates = json.loads({candidates_json!r})
_tc_scene = cmds.file(q=True, sceneName=True) or ""
_tc_cache_key = (_tc_scene, tuple(_tc_candidates))
_tc_cache = globals().get("_tech_connector_dependency_mesh_index")
if not isinstance(_tc_cache, dict) or _tc_cache.get("key") != _tc_cache_key:
    _tc_entries = []
    for _tc_mesh in _tc_candidates:
        if not cmds.objExists(_tc_mesh):
            continue
        _tc_drivers = set([_tc_mesh])
        _tc_shapes = cmds.listRelatives(_tc_mesh, shapes=True, fullPath=True) or []
        _tc_drivers.update(_tc_shapes)
        try:
            _tc_history = cmds.listHistory(_tc_shapes or [_tc_mesh], pruneDagObjects=False) or []
        except Exception:
            _tc_history = []
        _tc_drivers.update(_tc_history)
        for _tc_skin in cmds.ls(_tc_history, type="skinCluster") or []:
            try:
                _tc_drivers.update(cmds.skinCluster(_tc_skin, q=True, influence=True) or [])
            except Exception:
                pass
        _tc_entries.append((_tc_mesh, _tc_drivers))
    _tc_cache = {{"key": _tc_cache_key, "entries": _tc_entries, "affected_by_node": {{}}}}
    globals()["_tech_connector_dependency_mesh_index"] = _tc_cache

_tc_affected = _tc_cache.get("affected_by_node", {{}}).get(_tc_changed)
if _tc_affected is None:
    _tc_downstream = set()
    _tc_frontier = [_tc_changed]
    while _tc_frontier and len(_tc_downstream) < 10000:
        _tc_node = _tc_frontier.pop()
        if not _tc_node or _tc_node in _tc_downstream or not cmds.objExists(_tc_node):
            continue
        _tc_downstream.add(_tc_node)
        try:
            _tc_downstream.update(cmds.listRelatives(_tc_node, allDescendents=True, fullPath=True) or [])
        except Exception:
            pass
        try:
            for _tc_next in cmds.listConnections(
                _tc_node, source=False, destination=True, skipConversionNodes=True
            ) or []:
                if _tc_next not in _tc_downstream:
                    _tc_frontier.append(_tc_next)
        except Exception:
            pass

    _tc_affected = [
        _tc_mesh for _tc_mesh, _tc_drivers in _tc_cache.get("entries", [])
        if _tc_downstream.intersection(_tc_drivers)
    ]
    if _tc_changed in _tc_candidates and _tc_changed not in _tc_affected:
        _tc_affected.append(_tc_changed)
    _tc_cache.setdefault("affected_by_node", {{}})[_tc_changed] = list(_tc_affected)
_tc_node_transform = {{}}
if cmds.objExists(_tc_changed):
    try:
        _tc_node_transform = {{
            "translation": [float(value) for value in cmds.xform(_tc_changed, q=True, ws=True, translation=True)],
            "rotation": [float(value) for value in cmds.xform(_tc_changed, q=True, ws=True, rotation=True)],
            "scale": [float(value) for value in cmds.xform(_tc_changed, q=True, relative=True, scale=True)],
            "world_matrix": [float(value) for value in cmds.xform(_tc_changed, q=True, ws=True, matrix=True)],
        }}
    except Exception:
        _tc_node_transform = {{}}
print(json.dumps({{
    "affected_native_ids": _tc_affected,
    "node_transform": _tc_node_transform,
}}, separators=(",", ":")))
'''
        bridge = self._scene_snapshot_bridge(provider)
        ok, raw = bridge.execute(code, timeout=5.0)
        if not ok:
            return None
        try:
            payload = json.loads(str(raw or "{}"))
        except (TypeError, ValueError):
            return None
        allowed = set(candidate_mesh_ids)
        affected = [
            str(item) for item in payload.get("affected_native_ids") or []
            if str(item) in allowed
        ]
        return {
            "affected_native_ids": affected,
            "node_transform": dict(payload.get("node_transform") or {}),
        }

    def _start_async_dcc_transform_commit(
        self,
        provider: str,
        operation: Any,
        context: dict[str, Any],
    ) -> None:
        thread = QThread(self)
        worker = DccCameraPossessionWorker([
            {"provider": provider, "operation": operation, "timeout": 10.0}
        ])
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(self._capture_async_dcc_transform_commit)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._finish_async_dcc_transform_commit)
        thread.finished.connect(thread.deleteLater)
        self._dcc_transform_commit_thread = thread
        self._dcc_transform_commit_worker = worker
        self._dcc_transform_commit_context = dict(context or {})
        self._dcc_transform_commit_provider = str(provider)
        self._dcc_transform_commit_result = None
        self._dcc_transform_echo_suppress_until = time.monotonic() + 1.0
        thread.start()

    @Slot(dict)
    def _capture_async_dcc_transform_commit(self, results: dict[str, dict[str, Any]]) -> None:
        self._dcc_transform_commit_result = dict(results or {})

    @Slot()
    def _finish_async_dcc_transform_commit(self) -> None:
        sender = self.sender()
        current = getattr(self, "_dcc_transform_commit_thread", None)
        if current is None or (sender is not None and sender is not current):
            return
        provider = str(getattr(self, "_dcc_transform_commit_provider", "") or "")
        context = dict(getattr(self, "_dcc_transform_commit_context", {}) or {})
        result = (getattr(self, "_dcc_transform_commit_result", {}) or {}).get(provider.lower(), {})
        self._dcc_transform_commit_thread = None
        self._dcc_transform_commit_worker = None
        self._dcc_transform_commit_context = None
        self._dcc_transform_commit_result = None
        proxy = context.get("proxy")
        if bool(result.get("ok")):
            acknowledged_transform = result.get("node_transform")
            if proxy is not None and isinstance(acknowledged_transform, dict) and acknowledged_transform:
                source_transform = dict(proxy.get("source_transform") or {})
                source_transform.update(copy.deepcopy(acknowledged_transform))
                proxy["source_transform"] = source_transform
                proxy["local_transform"] = copy.deepcopy(source_transform)
                update_details = getattr(self, "update_instance_details_panel", None)
                if callable(update_details):
                    update_details()
            if isinstance(proxy, SceneProxyInstance):
                proxy.sync_state = "clean"
            self._resolved_shaded_status = f"{context.get('label') or 'Transform'} applied; sampling visible geometry…"
        else:
            rollback_delta = context.get("rollback_delta")
            if proxy is not None and rollback_delta is not None:
                self._offset_proxy_preview(proxy, tuple(float(value) for value in rollback_delta), mark_dirty=False)
            message = str(result.get("message") or "DCC transform failed")
            self._resolved_shaded_status = f"Transform failed: {message[:120]}"
        self.update_viewport_status()

        queue = getattr(self, "_dcc_transform_commit_queue", []) or []
        if queue:
            next_provider, next_operation, next_context = queue.pop(0)
            self._start_async_dcc_transform_commit(next_provider, next_operation, next_context)
            return
        if bool(result.get("ok")) and provider:
            self._dcc_transform_echo_suppress_until = time.monotonic() + 1.0
            expected_echoes = dict(getattr(self, "_dcc_expected_transform_echoes", {}) or {})
            expected_echoes[provider] = time.monotonic() + 2.0
            self._dcc_expected_transform_echoes = expected_echoes
            transaction_id = str(context.get("transaction_id") or "")
            if transaction_id:
                expected_transactions = dict(
                    getattr(self, "_dcc_expected_transform_transactions", {}) or {}
                )
                expected_transactions[provider] = transaction_id
                self._dcc_expected_transform_transactions = expected_transactions
            # This preserves topology/material/outliner state and fetches only
            # the loaded mesh buffers downstream of the edited Maya node.
            affected = [str(item) for item in result.get("affected_native_ids") or [] if str(item)]
            if affected:
                QTimer.singleShot(
                    0,
                    lambda key=provider, ids=affected: self._request_async_fast_dcc_scene_refresh(
                        [key], target_native_ids={key: ids}
                    ),
                )
            elif not bool(result.get("dependency_resolved")):
                QTimer.singleShot(0, lambda key=provider: self._request_async_fast_dcc_scene_refresh([key]))
            else:
                self._resolved_shaded_status = f"{context.get('label') or 'Transform'} applied; no mesh dependency changed"
                self.update_viewport_status()
        if hasattr(self, "canvas") and self.canvas:
            self.canvas.update()

    def apply_shared_translation_to_native_object(
        self,
        provider: str,
        native_id: str,
        shared_delta: tuple[float, float, float],
        *,
        transaction_id: str = "",
    ) -> None:
        if dcc_provider_base_key(provider) == "native_fbx":
            self._commit_native_fbx_transform_override(
                native_id,
                translation_delta_shared=shared_delta,
            )
            return
        if not self._allow_dcc_outbound("selected_object", reason="explicit object move"):
            raise RuntimeError("Selected object outbound is disabled by DCC write policy.")
        snapshot = (getattr(self, "_dcc_scene_snapshots", {}) or {}).get(provider, {})
        unit_linear = str(snapshot.get("unit_linear") or "")
        native_delta = provider_view_to_world(provider, *shared_delta, unit_linear, str(snapshot.get("up_axis") or ""))
        bridge = self._scene_snapshot_bridge(provider)
        provider_base = dcc_provider_base_key(provider)
        if provider_base == "maya":
            code = (
                "import maya.cmds as cmds\n"
                f"node = {native_id!r}\n"
                f"delta = {tuple(float(v) for v in native_delta)!r}\n"
                f"transaction_id = {str(transaction_id or '')!r}\n"
                "if not cmds.objExists(node):\n"
                "    raise RuntimeError('Object does not exist: ' + node)\n"
                "globals()['_tech_connector_active_transaction_id'] = transaction_id\n"
                "cmds.undoInfo(openChunk=True, chunkName='Tech Connector Move')\n"
                "try:\n"
                "    pos = cmds.xform(node, q=True, ws=True, translation=True) or [0.0, 0.0, 0.0]\n"
                "    cmds.xform(node, ws=True, translation=[float(pos[0]) + delta[0], float(pos[1]) + delta[1], float(pos[2]) + delta[2]])\n"
                "    cmds.select(node, replace=True)\n"
                "finally:\n"
                "    cmds.undoInfo(closeChunk=True)\n"
                "    globals()['_tech_connector_active_transaction_id'] = ''\n"
                "print('OK')"
            )
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "blender":
            code = (
                "import bpy\n"
                f"name = {native_id!r}\n"
                f"delta = {tuple(float(v) for v in native_delta)!r}\n"
                "obj = bpy.data.objects.get(name)\n"
                "if obj is None:\n"
                "    raise RuntimeError('Object does not exist: ' + name)\n"
                "obj.location.x += delta[0]\n"
                "obj.location.y += delta[1]\n"
                "obj.location.z += delta[2]\n"
                "bpy.ops.object.select_all(action='DESELECT')\n"
                "obj.select_set(True)\n"
                "bpy.context.view_layer.objects.active = obj\n"
                "print('OK')"
            )
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "motionbuilder":
            code = (
                "import pyfbsdk\n"
                f"node = {native_id!r}\n"
                f"delta = {tuple(float(v) for v in native_delta)!r}\n"
                "target = None\n"
                "for comp in pyfbsdk.FBSystem().Scene.Components:\n"
                "    if hasattr(comp, 'Translation') and ((getattr(comp, 'LongName', '') or getattr(comp, 'Name', '')) == node or getattr(comp, 'Name', '') == node):\n"
                "        target = comp\n"
                "        break\n"
                "if target is None:\n"
                "    raise RuntimeError('Object does not exist: ' + node)\n"
                "pos = target.Translation.Data\n"
                "target.Translation = pyfbsdk.FBVector3d(float(pos[0]) + delta[0], float(pos[1]) + delta[1], float(pos[2]) + delta[2])\n"
                "try:\n"
                "    target.Selected = True\n"
                "except Exception:\n"
                "    pass\n"
                "print('OK')\n"
            )
            ok, raw = bridge.execute(code, timeout=5.0)
        elif provider_base == "unreal":
            response = bridge.execute_python(self._unreal_translate_actor_code(native_id, native_delta), timeout=10.0, reset_globals=True)
            ok = bool(response.get("ok"))
            raw = response.get("error") or response.get("stdout") or response.get("output") or response.get("result") or response.get("raw") or str(response)
        else:
            raise ValueError(f"Transform edits are not implemented for {provider} yet.")
        if not ok:
            raise RuntimeError(raw)
