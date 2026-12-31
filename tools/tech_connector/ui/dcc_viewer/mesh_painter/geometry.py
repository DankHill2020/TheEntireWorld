"""3D mesh painter geometry, camera, and canvas models."""
from __future__ import annotations

import copy
import base64
import array
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field, replace
from functools import cached_property
from itertools import repeat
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


MAX_INTERACTIVE_FRAME_SAMPLE_MS = 1_000.0


def interactive_frame_sample_ms(started_s: float, finished_s: float, *, visible: bool = True) -> float:
    """Return a meaningful request-to-paint sample, discarding hidden/stale work."""
    if not visible or started_s <= 0.0 or finished_s < started_s:
        return 0.0
    elapsed_ms = (finished_s - started_s) * 1000.0
    return elapsed_ms if elapsed_ms <= MAX_INTERACTIVE_FRAME_SAMPLE_MS else 0.0

try:
    import numpy as np
except ImportError:  # The painter keeps a slower compatibility path for minimal installs.
    np = None

from PySide6.QtCore import QLineF, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThread, Signal, Slot
from PySide6.QtCore import QTimer
from PySide6.QtGui import QActionGroup, QBrush, QColor, QCursor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPolygonF, QVector3D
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
from tech_connector.ui.dcc_viewer.mesh_painter.workers import (
    MeshDefaultPose,
    MeshVertex3D,
    SceneProxyInstance,
    SceneProxyMaterialBinding,
    SceneProxyMeshData,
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


from tech_connector.ui.dcc_viewer.mesh_painter.scene_display import (
    dcc_provider_base_key as dcc_provider_base_key,
    LIVE_SOURCE_SELECTION_PROVIDERS as LIVE_SOURCE_SELECTION_PROVIDERS,
    scene_proxy_uses_live_source as scene_proxy_uses_live_source,
    PROVIDER_VIEW_COLORS as PROVIDER_VIEW_COLORS,
    provider_view_colors as provider_view_colors,
    active_dcc_plate_provider as active_dcc_plate_provider,
    scene_proxy_draws_filled_surface as scene_proxy_draws_filled_surface,
    scene_proxy_bounds_visible as scene_proxy_bounds_visible,
    scene_proxy_needs_control_marker as scene_proxy_needs_control_marker,
    frameable_scene_points as frameable_scene_points,
    normalization_scene_objects as normalization_scene_objects,
    provider_world_to_view as provider_world_to_view,
    provider_view_to_world as provider_view_to_world,
)


from tech_connector.ui.dcc_viewer.mesh_painter.viewport_camera import (
    MayaViewportCamera as MayaViewportCamera,
    _add_vectors as _vec_add,
    _subtract_vectors as _vec_sub,
    _scale_vector as _vec_scale,
    _dot_product as _vec_dot,
    _cross_product as _vec_cross,
    _rotate_vector_around_axis as _rotate_vec_around_axis,
    _vector_length as _vec_length,
    _normalize_vector as _vec_normalize,
    _right_axis_for_view_direction as _stable_right_axis,
)


from tech_connector.ui.dcc_viewer.mesh_painter import _mesh_loading
from tech_connector.ui.dcc_viewer.mesh_painter._simulation_overlay import draw_simulation_world as _draw_simulation_world


def viewport_visual_style(owner) -> str:
    """Prefer the active level look over the style selected at project creation."""
    runtime = getattr(owner, "_runtime_world_state", None) or {}
    rendering = runtime.get("rendering") or {}
    look = rendering.get("render_look")
    if look:
        return "toon" if look == "graphic" else str(look)
    presentation = getattr(getattr(owner, "game_experience_profile", None), "presentation", None)
    return str(getattr(presentation, "visual_style", "") or "")


class FBXMeshModel:
    """3D Mesh Container supporting FBX, OBJ, glTF, and USD geometry."""

    _sample_albedo_cache: QImage | None = None

    def __init__(self, name: str = "Sphere_Primitive_Demo", *, demo_sphere: bool = True):
        self.name = name
        self.vertices: list[MeshVertex3D] = []
        self.faces: list[tuple[int, int, int]] = []
        self.quad_faces: list[tuple[int, int, int, int]] = []
        self._face_swatches: list[tuple[int, QColor]] = []
        self.quad_face_colors: list[QColor] = []
        self.face_proxy_indices: list[int] = []
        self.quad_proxy_indices: list[int] = []
        self.scene_proxy_objects: list[SceneProxyInstance] = []
        self.source_texture_images: dict[str, QImage] = {}
        self.provider_id = "tech_connector"
        self.unit_linear = "centimeters"
        self.scene_center = (0.0, 0.0, 0.0)
        self.scene_scale = 1.0
        self.proxy_fill_color, self.proxy_wire_color = provider_view_colors(self.provider_id)
        # A loader supplies its own geometry, texture and pose. Creating the
        # demo here would also leak its checkerboard material onto real assets.
        self.albedo_texture = QImage()
        if demo_sphere:
            self._generate_sphere_primitive()
            self.update_default_pose()

    @cached_property
    def face_colors(self) -> list[QColor]:
        """Expand uniform actor materials only when a tool needs per-face colors."""
        colors: list[QColor] = []
        for count, color in self._face_swatches:
            colors.extend(map(QColor.fromRgba64, repeat(color.rgba64(), count)))
        self._face_swatches = []
        return colors

    def add_uniform_faces(self, count: int, color: QColor) -> None:
        # Live rendering and picking use per-actor materials. CPU painting
        # needs the original mutable list with a separate QColor per face.
        if "face_colors" in vars(self):
            self.face_colors.extend(map(QColor.fromRgba64, repeat(color.rgba64(), count)))
        elif count:
            self._face_swatches.append((count, QColor(color)))

    def update_default_pose(self) -> MeshDefaultPose:
        """Make the current undeformed shape this mesh's new default pose."""
        previous = getattr(self, "default_pose", None)
        revision = int(getattr(previous, "revision", 0) or 0) + 1
        self.default_pose = MeshDefaultPose(
            positions=[(float(vertex.x), float(vertex.y), float(vertex.z)) for vertex in self.vertices],
            triangle_faces=[tuple(map(int, face)) for face in self.faces],
            quad_faces=[tuple(map(int, face)) for face in getattr(self, "quad_faces", ())],
            revision=revision,
        )
        return self.default_pose

    def default_pose_matches_topology(self) -> bool:
        pose = getattr(self, "default_pose", None)
        if not isinstance(pose, MeshDefaultPose):
            return False
        return (
            len(pose.positions) == len(self.vertices)
            and pose.triangle_faces == [tuple(face) for face in self.faces]
            and pose.quad_faces == [tuple(face) for face in getattr(self, "quad_faces", ())]
        )

    def restore_default_pose(self) -> int:
        """Restore vertex positions while retaining UV, paint, material, and topology data."""
        pose = getattr(self, "default_pose", None)
        if not isinstance(pose, MeshDefaultPose) or not pose.positions:
            raise ValueError("This mesh does not have a default pose.")
        if not self.default_pose_matches_topology():
            raise ValueError(
                "The mesh topology has changed since its default pose was stored. "
                "Update the default pose for the current topology before restoring it."
            )
        for vertex, position in zip(self.vertices, pose.positions):
            vertex.x, vertex.y, vertex.z = position
        return len(self.vertices)

    def default_pose_to_dict(self) -> dict[str, Any]:
        pose = getattr(self, "default_pose", None)
        return pose.to_dict() if isinstance(pose, MeshDefaultPose) else {}

    def load_default_pose(self, data: dict[str, Any]) -> bool:
        pose = MeshDefaultPose.from_dict(data)
        previous = getattr(self, "default_pose", None)
        self.default_pose = pose
        if not self.default_pose_matches_topology():
            self.default_pose = previous
            return False
        return True

    def source_texture_image(self, texture_path: str) -> QImage | None:
        """Decode an imported material texture only when a material view needs it."""
        path = str(texture_path or "")
        if not path:
            return None
        cached = self.source_texture_images.get(path)
        if path in self.source_texture_images and isinstance(cached, QImage):
            return cached if not cached.isNull() else None
        image = QImage(path)
        if image.isNull():
            self.source_texture_images[path] = QImage()
            return None
        image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.source_texture_images[path] = image
        return image

    def release_source_texture_images(self) -> None:
        """Release decoded source textures when material display is inactive."""
        self.source_texture_images.clear()

    def ensure_albedo_texture_loaded(self) -> QImage:
        """Load a file-backed local albedo only for an active texture view."""
        if getattr(self, "_albedo_texture_loaded", True):
            return self.albedo_texture
        self._albedo_texture_loaded = True
        texture_path = str(getattr(self, "sample_albedo_path", "") or "")
        image = QImage(texture_path) if texture_path else QImage()
        if not image.isNull():
            self.albedo_texture = image.convertToFormat(QImage.Format_ARGB32_Premultiplied).scaled(
                1024,
                1024,
                Qt.IgnoreAspectRatio,
                Qt.SmoothTransformation,
            )
        return self.albedo_texture

    @classmethod
    def from_obj(cls, mesh_path: str, *, normalize: bool = True) -> "FBXMeshModel":
        return _mesh_loading.from_obj(cls, mesh_path, normalize=normalize)

    @classmethod
    def from_native_fbx_asset(cls, asset: Any) -> "FBXMeshModel":
        """Build editable render geometry from the Blender-backed native FBX contract."""
        return _mesh_loading.from_native_fbx_asset(cls, asset)

    @classmethod
    def from_scene_snapshot(
        cls,
        snapshot: dict[str, Any],
        *,
        scene_center: tuple[float, float, float] | None = None,
        scene_scale: float | None = None,
        use_texture_coordinates: bool = True,
        cancel_event: threading.Event | None = None,
        progress_callback: Any = None,
    ) -> "FBXMeshModel":
        """Build isolated provider scene geometry with bounds fallback."""
        return _mesh_loading.from_scene_snapshot(
            cls, snapshot,
            scene_center=scene_center,
            scene_scale=scene_scale,
            use_texture_coordinates=use_texture_coordinates,
            cancel_event=cancel_event,
            progress_callback=progress_callback,
        )

    @classmethod
    def from_maya_scene_snapshot(cls, snapshot: dict[str, Any]) -> "FBXMeshModel":
        """Build isolated Maya scene geometry with bounds fallback."""
        return cls.from_scene_snapshot(snapshot)

    @classmethod
    def from_scene_snapshots(
        cls,
        snapshots: list[dict[str, Any]],
        name: str = "Federated DCC Scene",
        *,
        scene_center: tuple[float, float, float] | None = None,
        scene_scale: float | None = None,
        retained_models: list["FBXMeshModel"] | None = None,
        use_texture_coordinates: bool = True,
        cancel_event: threading.Event | None = None,
    ) -> "FBXMeshModel":
        """Build a federated scene from raw provider snapshots with one shared world transform."""
        return _mesh_loading.from_scene_snapshots(
            cls, snapshots, name,
            scene_center=scene_center,
            scene_scale=scene_scale,
            retained_models=retained_models,
            use_texture_coordinates=use_texture_coordinates,
            cancel_event=cancel_event,
        )

    @staticmethod
    def _shared_bounds_for_model(model: "FBXMeshModel") -> tuple[float, float, float, float, float, float]:
        """Recover source-space bounds from a model's normalized render vertices."""
        return _mesh_loading.shared_bounds_for_model(model)

    @classmethod
    def combine_scene_models(
        cls,
        models: list["FBXMeshModel"],
        name: str = "Federated DCC Scene",
        *,
        scene_center: tuple[float, float, float] | None = None,
        scene_scale: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> "FBXMeshModel":
        """Clone and combine provider models under one shared normalization."""
        return _mesh_loading.combine_scene_models(
            cls, models, name,
            scene_center=scene_center,
            scene_scale=scene_scale,
            cancel_event=cancel_event,
        )

    @staticmethod
    def _include_snapshot_object_as_scene_element(obj: dict[str, Any]) -> bool:
        return _mesh_loading.include_snapshot_object_as_scene_element(obj)

    @staticmethod
    def _first_diffuse_texture_from_mtls(base_dir: Path, mtllibs: list[str]) -> Path | None:
        return _mesh_loading.first_diffuse_texture_from_mtls(base_dir, mtllibs)


    def _generate_sphere_primitive(self, radius: float = 1.5, rings: int = 20, sectors: int = 20):
        """Construct Maya Poly Sphere Quad Topology (Clean 4-corner Quadrilateral Grid)."""
        self.vertices.clear()
        self.faces.clear()
        self.quad_faces: list[tuple[int, int, int, int]] = []

        for r in range(rings + 1):
            v_lat = math.pi * r / float(rings)
            for s in range(sectors + 1):
                u_long = 2.0 * math.pi * s / float(sectors)
                x = radius * math.sin(v_lat) * math.cos(u_long)
                y = radius * math.cos(v_lat)
                z = radius * math.sin(v_lat) * math.sin(u_long)
                u = s / float(sectors)
                v = r / float(rings)
                self.vertices.append(MeshVertex3D(x, y, z, u, v))

        # Generate Maya Poly Sphere Quad Faces (v1 -> v2 -> v3 -> v4)
        for r in range(rings):
            for s in range(sectors):
                v1 = r * (sectors + 1) + s
                v2 = r * (sectors + 1) + s + 1
                v3 = (r + 1) * (sectors + 1) + s + 1
                v4 = (r + 1) * (sectors + 1) + s
                self.quad_faces.append((v1, v2, v3, v4))
                # Triangulated fallback representation
                self.faces.append((v1, v2, v3))
                self.faces.append((v1, v3, v4))

        # Generate Rich Mock PBR Sample Textures (Albedo Checkered Grid, Normal Map, Roughness)
        self._build_sample_pbr_textures()

    def _build_sample_pbr_textures(self):
        """Generate rich mock PBR sample texture files (Checkered Albedo, Normal Map, Roughness) for testing."""
        sample_dir = Path(tempfile.gettempdir()) / "tech_connector_mesh_painter"
        sample_dir.mkdir(parents=True, exist_ok=True)
        self.sample_albedo_path = str(sample_dir / "Sphere_Demo_Albedo.png")
        self.sample_normal_path = str(sample_dir / "Sphere_Demo_Normal.png")
        cached = FBXMeshModel._sample_albedo_cache
        if cached is not None and not cached.isNull():
            self.albedo_texture = QImage(cached)
            return
        w, h = 1024, 1024
        self.albedo_texture = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        self.albedo_texture.fill(QColor(40, 52, 68))

        painter = QPainter(self.albedo_texture)
        painter.setRenderHint(QPainter.Antialiasing)

        # Draw 16x16 Studio Checkered Grid
        grid_size = 64
        c1 = QColor(50, 65, 85)
        c2 = QColor(70, 90, 115)
        for gx in range(0, w, grid_size):
            for gy in range(0, h, grid_size):
                col = c1 if ((gx // grid_size) + (gy // grid_size)) % 2 == 0 else c2
                painter.fillRect(gx, gy, grid_size, grid_size, QBrush(col))

        # Draw Sci-Fi Panel Accents & Center Emblem
        painter.setPen(QPen(QColor(22, 242, 106), 4))
        painter.drawRect(128, 128, 768, 768)
        painter.setPen(QPen(QColor(0, 229, 255), 3))
        painter.drawEllipse(384, 384, 256, 256)
        painter.setFont(QFont("Consolas", 24, QFont.Bold))
        painter.setPen(QPen(QColor(255, 255, 255)))
        painter.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, "TECH CONNECTOR 3D")
        painter.end()

        # Save Sample Texture Files to Disk
        FBXMeshModel._sample_albedo_cache = QImage(self.albedo_texture)
        if not Path(self.sample_albedo_path).is_file():
            self.albedo_texture.save(self.sample_albedo_path)


    def paint_stroke_in_3d_space(
        self,
        hit_x: float,
        hit_y: float,
        hit_z: float,
        color: QColor,
        world_radius: float = 0.3,
        is_fill_bucket: bool = False,
        hardness: float = 0.8,
        hit_u: float | None = None,
        hit_v: float | None = None,
        brush_profile: MeshBrushProfile | None = None,
        symmetry_x: bool = False,
        radius_px_override: float | None = None,
        opacity_scale: float = 1.0,
    ):
        """Paint a stamp from the raycast hit. UV hits get dense brush stamps; world hits remain a fallback."""
        tw, th = self.albedo_texture.width(), self.albedo_texture.height()

        if is_fill_bucket:
            painter = QPainter(self.albedo_texture)
            painter.fillRect(0, 0, tw, th, QBrush(color))
            painter.end()
            return

        if hit_u is not None and hit_v is not None:
            profile = brush_profile or MeshBrushProfile(hardness=hardness)
            radius_px = max(1.0, float(radius_px_override) if radius_px_override is not None else world_radius * 95.0 * profile.radius_scale)
            self._stamp_brush_at_uv(hit_u, hit_v, radius_px, color, profile, opacity_scale)
            if symmetry_x:
                self._stamp_brush_at_uv(1.0 - hit_u, hit_v, radius_px, color, profile, opacity_scale)
            return

        painter = QPainter(self.albedo_texture)
        painter.setRenderHint(QPainter.Antialiasing)

        # For every 3D vertex within world_radius, project smooth 2D texture stroke at vertex UV
        for v in self.vertices:
            dist = math.sqrt((v.x - hit_x) ** 2 + (v.y - hit_y) ** 2 + (v.z - hit_z) ** 2)
            if dist <= world_radius:
                alpha_factor = max(0.0, 1.0 - (dist / world_radius))
                px = int(v.u * tw)
                py = int((1.0 - v.v) * th)

                stamp_rad = max(4, int(world_radius * 24.0 * alpha_factor))
                stamp_color = QColor(color.red(), color.green(), color.blue(), int(color.alpha() * alpha_factor))

                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(stamp_color))
                painter.drawEllipse(QRectF(px - stamp_rad, py - stamp_rad, stamp_rad * 2.0, stamp_rad * 2.0))

        painter.end()

    def _stamp_brush_at_uv(
        self,
        u: float,
        v: float,
        radius_px: float,
        color: QColor,
        profile: MeshBrushProfile,
        opacity_scale: float = 1.0,
    ):
        tw, th = self.albedo_texture.width(), self.albedo_texture.height()
        cx = max(0.0, min(1.0, u)) * float(tw - 1)
        cy = (1.0 - max(0.0, min(1.0, v))) * float(th - 1)
        if profile.scatter > 0.0:
            dither_seed = int(cx * 73856093) ^ int(cy * 19349663) ^ int(radius_px * 83492791)
            rng = random.Random(dither_seed)
            dab_count = max(12, min(48, int(radius_px * 0.45)))
            for _ in range(dab_count):
                ang = rng.random() * math.tau
                dist = (rng.random() ** 0.55) * radius_px * profile.scatter
                dab_radius = max(1.0, radius_px * rng.uniform(0.08, 0.22))
                self._paint_soft_disc(cx + math.cos(ang) * dist, cy + math.sin(ang) * dist, dab_radius, color, profile, opacity_scale)
            return
        self._paint_soft_disc(cx, cy, radius_px, color, profile, opacity_scale)

    def _paint_soft_disc(
        self,
        cx: float,
        cy: float,
        radius_px: float,
        color: QColor,
        profile: MeshBrushProfile,
        opacity_scale: float = 1.0,
    ):
        tw, th = self.albedo_texture.width(), self.albedo_texture.height()
        x0 = max(0, int(cx - radius_px - 1))
        x1 = min(tw - 1, int(cx + radius_px + 1))
        y0 = max(0, int(cy - radius_px - 1))
        y1 = min(th - 1, int(cy + radius_px + 1))
        if x1 < x0 or y1 < y0:
            return
        radius = max(1.0, float(radius_px))
        stamp = build_brush_stamp_image(profile, radius, color)
        if stamp.isNull():
            return
        painter = QPainter(self.albedo_texture)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        painter.setOpacity(max(0.0, min(1.0, float(opacity_scale))))
        painter.drawImage(QRectF(cx - radius, cy - radius, radius * 2.0, radius * 2.0), stamp)
        painter.end()


def _metric_grid_lines(triangle, normal, project, near):
    """Slice a world triangle on the two axes used by the native grid shader."""
    nx, ny, nz = map(abs, normal)
    axes = (0, 2) if ny >= max(nx, nz) else (2, 1) if nx > nz else (0, 1)
    minor, major = [], []
    for axis in axes:
        values = [v[axis] for v in triangle]
        low, high = math.ceil(min(values)), math.floor(max(values))
        # Thin very wide spans on multiples of the major spacing. A huge floor
        # must never create a draw call for every metre out to the horizon.
        step = 1 if high - low <= 160 else 5 * math.ceil((high - low) / 800)
        for mark in range(low + (-low % step), high + 1, step):
            ends = []
            for i, b in enumerate(triangle):
                a = triangle[i - 1]
                if not min(a[axis], b[axis]) <= mark < max(a[axis], b[axis]):
                    continue
                t = (mark - a[axis]) / (b[axis] - a[axis])
                ends.append(_vec_add(a, _vec_scale(_vec_sub(b, a), t)))
            if len(ends) != 2:
                continue
            a, b = ends
            p, q = project(a), project(b)
            if p[2] > q[2]:
                p, q, a, b = q, p, b, a
            if q[2] <= near:
                continue
            if p[2] < near:
                t = (near - p[2]) / (q[2] - p[2])
                p = project(_vec_add(a, _vec_scale(_vec_sub(b, a), t)))
            lines = minor if mark % 5 else major
            lines.append(QLineF(p[0], p[1], q[0], q[1]))
    return minor, major


class ThreeDMeshCanvas(QWidget):
    """3D viewport canvas rendering 360-degree orbit mesh and surface painting."""

    def __init__(self, parent=None, viewport_owner=None):
        super().__init__(parent)
        self.owner = viewport_owner
        self._debug_normal_cache_key: tuple[Any, ...] | None = None
        self._debug_vertex_normals: list[tuple[float, float, float]] = []
        self._debug_face_normals: list[
            tuple[tuple[float, float, float], tuple[float, float, float]]
        ] = []
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat("application/x-tech-connector-asset"):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat("application/x-tech-connector-asset"):
            try:
                payload = json.loads(bytes(event.mimeData().data("application/x-tech-connector-asset")).decode("utf-8"))
                if self.owner is not None and hasattr(self.owner, "preview_asset_placement"):
                    self.owner.preview_asset_placement(
                        payload, event.position(), float(self.width()), float(self.height())
                    )
            except Exception:
                pass
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event):
        if self.owner is not None and hasattr(self.owner, "clear_asset_placement_preview"):
            self.owner.clear_asset_placement_preview()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        mime = event.mimeData()
        if not mime.hasFormat("application/x-tech-connector-asset"):
            super().dropEvent(event)
            return
        try:
            payload = json.loads(bytes(mime.data("application/x-tech-connector-asset")).decode("utf-8"))
            placed = bool(
                self.owner
                and self.owner.place_asset_from_browser(
                    payload,
                    event.position(),
                    float(self.width()),
                    float(self.height()),
                )
            )
        except Exception as exc:
            if self.owner is not None:
                self.owner._resolved_shaded_status = f"Asset placement failed: {exc}"
                self.owner.update_viewport_status()
            placed = False
        if placed:
            event.acceptProposedAction()
        else:
            event.ignore()
        if self.owner is not None and hasattr(self.owner, "clear_asset_placement_preview"):
            self.owner.clear_asset_placement_preview()

    def enterEvent(self, event):
        self.setFocus()
        super().enterEvent(event)

    def paintEvent(self, event):
        if not self.owner:
            return
        paint_started = time.perf_counter()
        painter = QPainter(self)
        presentation = getattr(getattr(self.owner, "game_experience_profile", None), "presentation", None)
        visual_style = viewport_visual_style(self.owner)
        runtime = getattr(self.owner, "_runtime_world_state", None) or {}
        rendering = runtime.get("rendering") or {}
        pixel_preview = visual_style in {"pixel_8bit", "pixel_16bit", "retro_3d"}
        painter.setRenderHint(QPainter.Antialiasing, not pixel_preview)

        live = getattr(self.owner, "live_game_viewport", None)
        player_frame = live is not None and live.paint(painter)
        if not player_frame and getattr(self.owner, "_gpu_install_deferred", False):
            self.owner._gpu_install_deferred = False
            if not self.owner._initial_gpu_install_scheduled:
                self.owner._initial_gpu_install_scheduled = True
                QTimer.singleShot(0, self.owner._finish_initial_gpu_viewport_install)
        if player_frame or self.owner.gpu_surface_active():
            if not player_frame:
                self.owner.sync_gpu_camera()
                painter.setCompositionMode(QPainter.CompositionMode_Source)
                painter.fillRect(self.rect(), QColor(0, 0, 0, 0))
                painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
            self._draw_scene_control_curves(painter)
            self._draw_gpu_interaction_overlay(painter, self.width(), self.height())
            self._draw_world_production_overlay(painter, self.width(), self.height())
            painter.end()
            self.owner._last_viewport_paint_ms = (time.perf_counter() - paint_started) * 1000.0
            request_started = float(getattr(self.owner, "_frame_render_request_started_s", 0.0) or 0.0)
            if request_started > 0.0:
                self.owner._last_frame_total_ms = interactive_frame_sample_ms(
                    request_started,
                    time.perf_counter(),
                    visible=bool(getattr(self.owner, "_frame_render_request_visible", True)),
                )
                self.owner._frame_render_request_started_s = 0.0
                self.owner._frame_render_request_visible = False
            return

        # 3D Viewport Dark Background
        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, QColor(10, 14, 20))

        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        # An absent or stale live plate must fall back to compiled scene meshes.
        dcc_view_provider = active_dcc_plate_provider(self.owner)
        dcc_context_wire = bool(getattr(self.owner, "show_dcc_context_wire", True))
        dcc_plate_rect = self.dcc_viewport_projection_rect()
        if dcc_view_provider:
            dcc_plate_rect = self._draw_dcc_viewport_plate(painter, w, h, dcc_view_provider)
        else:
            self._draw_viewport_backdrop(painter, w, h)

        proxy_objects = getattr(self.owner.mesh, "scene_proxy_objects", []) or []
        camera_forward, paint_camera_right, paint_camera_up = camera.view_axes()
        projection_width = max(1.0, dcc_plate_rect.width())
        projection_height = max(1.0, dcc_plate_rect.height())
        center_x = dcc_plate_rect.x() + projection_width * 0.5
        center_y = dcc_plate_rect.y() + projection_height * 0.5
        focal_length = projection_height * 0.5 / max(1.0e-4, math.tan(math.radians(camera.fov_degrees * 0.5)))

        def provider_matches_dcc_view(provider: str) -> bool:
            provider_key = str(provider or "").lower()
            return bool(
                dcc_view_provider
                and (
                    provider_key == dcc_view_provider
                    or (
                        ":" not in dcc_view_provider
                        and dcc_provider_base_key(provider_key) == dcc_provider_base_key(dcc_view_provider)
                    )
                )
            )

        # Resolve the logical canvas once per frame, before projecting vertices.
        pixel_step = 1
        if pixel_preview:
            resolution = getattr(presentation, "resolution", None)
            if rendering.get("integer_scale", getattr(resolution, "pixel_snap", False)):
                base_width = max(1, int(rendering.get("output_width") or getattr(resolution, "base_width", 320)))
                base_height = max(1, int(rendering.get("output_height") or getattr(resolution, "base_height", 180)))
                pixel_step = max(1, min(int(projection_width) // base_width, int(projection_height) // base_height))

        def project_display_point(point: tuple[float, float, float]) -> tuple[float, float, float]:
            offset = _vec_sub(point, camera.eye)
            depth = _vec_dot(offset, camera_forward)
            scale = focal_length / max(0.1, depth)
            display_x = center_x + _vec_dot(offset, paint_camera_right) * scale
            display_y = center_y - _vec_dot(offset, paint_camera_up) * scale
            if pixel_step > 1:
                display_x = round(display_x / pixel_step) * pixel_step
                display_y = round(display_y / pixel_step) * pixel_step
            return display_x, display_y, depth

        def projected_vertex(v: MeshVertex3D) -> tuple[float, float, float, float, float]:
            point = self.owner.shared_local_to_display_local((v.x, v.y, v.z))
            sx, sy, raw_depth = project_display_point(point)
            return sx, sy, raw_depth, v.u, v.v

        def clip_triangle(indices):
            # Project only the visible part of a surface crossing the eye
            # plane. Dropping the entire triangle hides large floors and walls.
            points = []
            previous = indices[-1]
            for current in indices:
                a = screen_verts[previous][2]
                b = screen_verts[current][2]
                if (a > camera.near_clip) != (b > camera.near_clip):
                    t = (camera.near_clip - a) / (b - a)
                    start = self.owner.mesh.vertices[previous]
                    end = self.owner.mesh.vertices[current]
                    point = MeshVertex3D(
                        start.x + (end.x - start.x) * t,
                        start.y + (end.y - start.y) * t,
                        start.z + (end.z - start.z) * t,
                        start.u + (end.u - start.u) * t,
                        start.v + (end.v - start.v) * t,
                    )
                    points.append(projected_vertex(point))
                if b > camera.near_clip:
                    points.append(screen_verts[current])
                previous = current
            return points

        if dcc_view_provider and proxy_objects:
            screen_verts = [(0.0, 0.0, -1.0, 0.0, 0.0)] * len(self.owner.mesh.vertices)
            for proxy in proxy_objects:
                if not isinstance(proxy, (dict, SceneProxyInstance)) or not bool(proxy.get("visible", True)):
                    continue
                proxy_provider = str(proxy.get("provider_id") or "").lower()
                provider_matches = provider_matches_dcc_view(proxy_provider)
                if not provider_matches and not dcc_context_wire:
                    continue
                mesh_data = proxy.get("mesh_data")
                vertex_start = int(mesh_data.get("vertex_start") if isinstance(mesh_data, dict) else getattr(mesh_data, "vertex_start", 0) or 0)
                vertex_count = int(mesh_data.get("vertex_count") if isinstance(mesh_data, dict) else getattr(mesh_data, "vertex_count", 0) or 0)
                end = min(len(screen_verts), vertex_start + max(0, vertex_count))
                if 0 <= vertex_start < end:
                    for vertex_index in range(vertex_start, end):
                        screen_verts[vertex_index] = projected_vertex(self.owner.mesh.vertices[vertex_index])
        else:
            projection_key = (
                id(self.owner.mesh), id(self.owner.mesh.vertices), len(self.owner.mesh.vertices),
                int(getattr(self.owner, "_paint_geometry_revision", 0)), self.width(), self.height(),
                tuple(camera.eye), tuple(camera.target), tuple(camera.up), float(camera.fov_degrees), paint_camera_right,
                float(camera.aspect_ratio), str(getattr(self.owner, "viewer_coord_space", "")), visual_style,
            )
            if projection_key == getattr(self, "_screen_vertex_cache_key", None):
                screen_verts = self._screen_vertex_cache
            else:
                screen_verts = [projected_vertex(vertex) for vertex in self.owner.mesh.vertices]
                self._screen_vertex_cache_key = projection_key
                self._screen_vertex_cache = screen_verts

        # Render 3D polygons with solid shading plus optional wireframe.
        shader_mode = str(
            getattr(self.owner, "viewport_shading_mode", "Highlight") or "Highlight"
        ).lower() in {"shaded", "shader"}
        dcc_plate_mode = bool(dcc_view_provider)
        local_texture_mode = shader_mode and bool(getattr(self.owner, "show_texture", True)) and not proxy_objects and not dcc_plate_mode
        tex = self.owner.mesh.ensure_albedo_texture_loaded() if local_texture_mode else self.owner.mesh.albedo_texture
        tw, th = tex.width(), tex.height()
        neutral_fill = getattr(self.owner.mesh, "proxy_fill_color", QColor(78, 90, 105))
        wire_color = getattr(self.owner.mesh, "proxy_wire_color", QColor(55, 78, 98, 180))

        def presentation_color(source: QColor) -> QColor:
            color = QColor(source)
            levels = {
                "pixel_8bit": 4,
                "pixel_16bit": 8,
                "retro_3d": 12,
                "toon": rendering.get("toon_bands", 5),
                "vector_flat": 8,
            }.get(visual_style, 0)
            if pixel_preview and rendering.get("palette_limit") == 0:
                return color
            if levels <= 1:
                return color
            step = 255.0 / float(levels - 1)
            return QColor(
                int(round(color.red() / step) * step),
                int(round(color.green() / step) * step),
                int(round(color.blue() / step) * step),
                color.alpha(),
            )

        neutral_fill = presentation_color(neutral_fill)
        wire_color = presentation_color(wire_color)
        wire_pen = QPen(wire_color, 1)
        no_pen = QPen(Qt.NoPen)
        face_proxy_indices = getattr(self.owner.mesh, "face_proxy_indices", []) or []
        quad_proxy_indices = getattr(self.owner.mesh, "quad_proxy_indices", []) or []

        def proxy_for_index(proxy_index: int) -> SceneProxyInstance | dict[str, Any] | None:
            try:
                if 0 <= int(proxy_index) < len(proxy_objects):
                    return proxy_objects[int(proxy_index)]
            except Exception:
                pass
            return None

        def highlight_color_for_proxy(proxy: SceneProxyInstance | dict[str, Any] | None) -> QColor:
            if isinstance(proxy, (dict, SceneProxyInstance)):
                color = proxy.get("fill_color")
                if isinstance(color, QColor):
                    return QColor(color)
                return QColor(provider_view_colors(str(proxy.get("provider_id") or ""))[0])
            return QColor(neutral_fill)

        def material_color_for_proxy(proxy: SceneProxyInstance | dict[str, Any] | None, fallback: QColor) -> QColor:
            if isinstance(proxy, (dict, SceneProxyInstance)):
                color = proxy.get("material_color")
                if isinstance(color, QColor):
                    return QColor(color)
                materials = proxy.get("materials") or []
                if materials and isinstance(materials[0], SceneProxyMaterialBinding):
                    return QColor(materials[0].color)
            return QColor(fallback)

        def base_color_texture_for_proxy(
            proxy: SceneProxyInstance | dict[str, Any] | None,
        ) -> QImage | None:
            if not isinstance(proxy, (dict, SceneProxyInstance)):
                return None
            materials = proxy.get("materials") or []
            texture_path = ""
            if materials and isinstance(materials[0], SceneProxyMaterialBinding):
                texture_path = str(materials[0].texture_paths.get("base_color") or "")
            if not texture_path:
                texture_path = str((proxy.get("texture_bindings") or {}).get("base_color") or "")
            image = self.owner.mesh.source_texture_image(texture_path)
            return image if isinstance(image, QImage) and not image.isNull() else None

        def proxy_draws_filled_surface(proxy: SceneProxyInstance | dict[str, Any] | None) -> bool:
            return scene_proxy_draws_filled_surface(proxy)

        def proxy_bounds_visible(proxy: SceneProxyInstance | dict[str, Any] | None) -> bool:
            selection_query = getattr(self.owner, "is_scene_proxy_selected", None)
            selected = bool(selection_query(proxy)) if callable(selection_query) else proxy is getattr(self.owner, "_selected_scene_proxy", None)
            return scene_proxy_bounds_visible(proxy, selected=selected)

        def proxy_is_light(proxy: SceneProxyInstance | dict[str, Any]) -> bool:
            values = " ".join(
                [
                    str(proxy.get("object_type") or ""),
                    str(proxy.get("type") or ""),
                    str(proxy.get("name") or ""),
                    str((proxy.get("light_data") or {}).get("kind") if isinstance(proxy.get("light_data"), dict) else ""),
                ]
            ).lower()
            return "light" in values

        def visible_scene_lights() -> list[dict[str, Any]]:
            lights = []
            for proxy in proxy_objects:
                if not isinstance(proxy, (dict, SceneProxyInstance)):
                    continue
                if not bool(proxy.get("visible", True)) or not proxy_is_light(proxy):
                    continue
                center = proxy.get("center")
                if not isinstance(center, (list, tuple)) or len(center) < 3:
                    continue
                light_data = proxy.get("light_data") if isinstance(proxy.get("light_data"), dict) else {}
                color_values = light_data.get("color") if isinstance(light_data, dict) else None
                if isinstance(color_values, (list, tuple)) and len(color_values) >= 3:
                    color = (
                        max(0.0, float(color_values[0])),
                        max(0.0, float(color_values[1])),
                        max(0.0, float(color_values[2])),
                    )
                else:
                    color = (1.0, 0.94, 0.78)
                intensity = max(0.05, min(12.0, float(light_data.get("intensity", 1.0) if isinstance(light_data, dict) else 1.0)))
                lights.append(
                    {
                        "provider": str(proxy.get("provider_id") or ""),
                        "kind": str(light_data.get("kind") or proxy.get("type") or "pointLight") if isinstance(light_data, dict) else "pointLight",
                        "position": (float(center[0]), float(center[1]), float(center[2])),
                        "color": color,
                        "intensity": intensity,
                    }
                )
            return lights

        scene_lights = visible_scene_lights()
        native_level = isinstance(runtime.get("template_contract"), dict) or isinstance(runtime.get("figure"), dict)
        runtime_shaded = native_level and shader_mode and not dcc_plate_mode and not scene_lights
        exposure = max(0.55, min(1.15, float(rendering.get("exposure", 1.0))))

        def lit_color(
            base: QColor,
            world_points: list[tuple[float, float, float]],
            proxy: SceneProxyInstance | dict[str, Any] | None = None,
        ) -> QColor:
            if not shader_mode or len(world_points) < 3:
                return QColor(base)
            p0, p1, p2 = world_points[0], world_points[1], world_points[2]
            normal = _vec_normalize(_vec_cross(_vec_sub(p1, p0), _vec_sub(p2, p0)), (0.0, 1.0, 0.0))
            face_center = (
                sum(point[0] for point in world_points) / len(world_points),
                sum(point[1] for point in world_points) / len(world_points),
                sum(point[2] for point in world_points) / len(world_points),
            )
            roughness = 0.5
            metalness = 0.0
            specular_weight = 0.5
            emission = (0.0, 0.0, 0.0)
            if isinstance(proxy, (dict, SceneProxyInstance)):
                materials = proxy.get("materials") or []
                if materials and isinstance(materials[0], SceneProxyMaterialBinding):
                    binding = materials[0]
                    roughness = max(0.0, min(1.0, float(binding.roughness)))
                    metalness = max(0.0, min(1.0, float(binding.metalness)))
                    specular_weight = max(0.0, min(1.0, float(binding.specular)))
                    emission = binding.emission_color
            view_direction = _vec_normalize(_vec_sub(camera.eye, face_center), (0.0, 0.0, -1.0))
            if _vec_dot(normal, view_direction) < 0.0:
                normal = tuple(-value for value in normal)
            key_direction = _vec_normalize(
                _vec_add(
                    view_direction,
                    _vec_add(_vec_scale(paint_camera_up, 0.45), _vec_scale(paint_camera_right, 0.3)),
                ),
                view_direction,
            )
            fill_direction = _vec_normalize(
                _vec_sub(view_direction, _vec_scale(paint_camera_right, 0.55)), view_direction,
            )
            key_response = max(0.0, _vec_dot(normal, key_direction))
            fill_response = max(0.0, _vec_dot(normal, fill_direction))
            # Keep the editor preview readable even when a template contains a
            # very strong production light.  This painter is a fast material
            # preview, not the native HDR renderer; feeding raw light energy
            # into 8-bit colors caused black/yellow faces and clipped props.
            accum = [0.46 + 0.42 * key_response + 0.12 * fill_response] * 3
            for light in scene_lights[:12]:
                kind = str(light.get("kind") or "").lower()
                light_pos = light["position"]
                to_light = _vec_sub(light_pos, face_center)
                distance = max(0.25, _vec_length(to_light))
                direction = _vec_normalize(to_light, (0.0, 1.0, 0.0))
                ndotl = max(0.0, _vec_dot(normal, direction))
                if "directional" in kind:
                    attenuation = 1.0
                else:
                    attenuation = 1.0 / (1.0 + 0.06 * distance * distance)
                strength = min(4.0, float(light.get("intensity") or 1.0)) * ndotl * attenuation * 0.16
                color = light.get("color") or (1.0, 1.0, 1.0)
                accum[0] += strength * float(color[0])
                accum[1] += strength * float(color[1])
                accum[2] += strength * float(color[2])
            highlight_power = 8.0 + (1.0 - roughness) * 56.0
            half_vector = _vec_normalize(_vec_add(key_direction, view_direction), view_direction)
            highlight = (max(0.0, _vec_dot(normal, half_vector)) ** highlight_power) * specular_weight * 0.12
            diffuse_weight = 1.0 - metalness * 0.45
            # A soft filmic shoulder retains material hue instead of clipping
            # individual channels independently.
            mapped = [
                0.62 + 0.38 * (1.0 - math.exp(-max(0.0, value) * exposure))
                for value in accum
            ]
            return presentation_color(QColor(
                max(0, min(255, int(base.red() * mapped[0] * diffuse_weight + 255.0 * (highlight + emission[0])))),
                max(0, min(255, int(base.green() * mapped[1] * diffuse_weight + 255.0 * (highlight + emission[1])))),
                max(0, min(255, int(base.blue() * mapped[2] * diffuse_weight + 255.0 * (highlight + emission[2])))),
                base.alpha(),
            ))

        def texture_sample_color(
            u: float,
            v: float,
            world_points: list[tuple[float, float, float]] | None = None,
            proxy: SceneProxyInstance | dict[str, Any] | None = None,
        ) -> QColor:
            source_texture = base_color_texture_for_proxy(proxy) or tex
            source_width, source_height = source_texture.width(), source_texture.height()
            tx = max(0, min(source_width - 1, int(max(0.0, min(1.0, u)) * float(source_width - 1))))
            ty = max(0, min(source_height - 1, int((1.0 - max(0.0, min(1.0, v))) * float(source_height - 1))))
            sampled = source_texture.pixelColor(tx, ty)
            return lit_color(sampled, world_points or [], proxy) if shader_mode else presentation_color(sampled)

        def patch_steps(points: list[QPointF]) -> int:
            if len(points) < 2:
                return 1
            min_x = min(point.x() for point in points)
            max_x = max(point.x() for point in points)
            min_y = min(point.y() for point in points)
            max_y = max(point.y() for point in points)
            max_span = max(max_x - min_x, max_y - min_y)
            return max(1, min(6, int(max_span / 42.0) + 1))

        def draw_subpath(vertices: list[QPointF], fill: QColor) -> None:
            if len(vertices) < 3:
                return
            subpath = QPainterPath()
            subpath.moveTo(vertices[0])
            for vertex in vertices[1:]:
                subpath.lineTo(vertex)
            subpath.closeSubpath()
            painter.setPen(no_pen)
            painter.setBrush(QBrush(fill))
            painter.drawPath(subpath)

        def lerp_point(a: QPointF, b: QPointF, t: float) -> QPointF:
            return QPointF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t)

        def lerp_uv(a: tuple[float, float], b: tuple[float, float], t: float) -> tuple[float, float]:
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

        def draw_textured_quad(
            points: list[QPointF],
            uvs: list[tuple[float, float]],
            world_points: list[tuple[float, float, float]],
            proxy: SceneProxyInstance | dict[str, Any] | None = None,
        ) -> None:
            steps = patch_steps(points)
            for sy_idx in range(steps):
                v0 = sy_idx / float(steps)
                v1 = (sy_idx + 1) / float(steps)
                left0 = lerp_point(points[0], points[3], v0)
                right0 = lerp_point(points[1], points[2], v0)
                left1 = lerp_point(points[0], points[3], v1)
                right1 = lerp_point(points[1], points[2], v1)
                uv_left0 = lerp_uv(uvs[0], uvs[3], v0)
                uv_right0 = lerp_uv(uvs[1], uvs[2], v0)
                uv_left1 = lerp_uv(uvs[0], uvs[3], v1)
                uv_right1 = lerp_uv(uvs[1], uvs[2], v1)
                for sx_idx in range(steps):
                    u0 = sx_idx / float(steps)
                    u1 = (sx_idx + 1) / float(steps)
                    p00 = lerp_point(left0, right0, u0)
                    p10 = lerp_point(left0, right0, u1)
                    p11 = lerp_point(left1, right1, u1)
                    p01 = lerp_point(left1, right1, u0)
                    sample_a = lerp_uv(uv_left0, uv_right0, (u0 + u1) * 0.5)
                    sample_b = lerp_uv(uv_left1, uv_right1, (u0 + u1) * 0.5)
                    sample = lerp_uv(sample_a, sample_b, 0.5)
                    draw_subpath([p00, p10, p11, p01], texture_sample_color(sample[0], sample[1], world_points, proxy))

        def tri_point(a: QPointF, b: QPointF, c: QPointF, ba: float, bb: float, bc: float) -> QPointF:
            return QPointF(a.x() * ba + b.x() * bb + c.x() * bc, a.y() * ba + b.y() * bb + c.y() * bc)

        def tri_uv(
            uva: tuple[float, float],
            uvb: tuple[float, float],
            uvc: tuple[float, float],
            ba: float,
            bb: float,
            bc: float,
        ) -> tuple[float, float]:
            return (uva[0] * ba + uvb[0] * bb + uvc[0] * bc, uva[1] * ba + uvb[1] * bb + uvc[1] * bc)

        def draw_textured_triangle(
            points: list[QPointF],
            uvs: list[tuple[float, float]],
            world_points: list[tuple[float, float, float]],
            proxy: SceneProxyInstance | dict[str, Any] | None = None,
        ) -> None:
            steps = patch_steps(points)
            pa, pb, pc = points
            uva, uvb, uvc = uvs
            for row in range(steps):
                for col in range(steps - row):
                    a0 = 1.0 - (row + col) / float(steps)
                    b0 = col / float(steps)
                    c0 = row / float(steps)
                    a1 = 1.0 - (row + col + 1) / float(steps)
                    b1 = (col + 1) / float(steps)
                    c1 = row / float(steps)
                    a2 = 1.0 - (row + col + 1) / float(steps)
                    b2 = col / float(steps)
                    c2 = (row + 1) / float(steps)
                    sample = tri_uv(uva, uvb, uvc, (a0 + a1 + a2) / 3.0, (b0 + b1 + b2) / 3.0, (c0 + c1 + c2) / 3.0)
                    draw_subpath(
                        [tri_point(pa, pb, pc, a0, b0, c0), tri_point(pa, pb, pc, a1, b1, c1), tri_point(pa, pb, pc, a2, b2, c2)],
                        texture_sample_color(sample[0], sample[1], world_points, proxy),
                    )
                    if col < steps - row - 1:
                        a3 = 1.0 - (row + col + 2) / float(steps)
                        b3 = (col + 1) / float(steps)
                        c3 = (row + 1) / float(steps)
                        sample = tri_uv(uva, uvb, uvc, (a1 + a3 + a2) / 3.0, (b1 + b3 + b2) / 3.0, (c1 + c3 + c2) / 3.0)
                        draw_subpath(
                            [tri_point(pa, pb, pc, a1, b1, c1), tri_point(pa, pb, pc, a3, b3, c3), tri_point(pa, pb, pc, a2, b2, c2)],
                            texture_sample_color(sample[0], sample[1], world_points, proxy),
                        )

        # The software level view shares one material per actor. Resolve it
        # once per frame instead of querying the object tree and reloading
        # texture bindings for every triangle of every character surface.
        runtime_materials = {}
        if runtime_shaded:
            light = next((
                row.get("light") for row in runtime.get("entities", ())
                if isinstance(row, dict) and (row.get("light") or {}).get("direction")
            ), {})
            direction = light.get("direction") or (-0.4, -0.8, 0.35)
            key = _vec_normalize(tuple(-float(value) for value in direction), (0.0, 1.0, 0.0))
            tint = light.get("color") or (1.0, 0.96, 0.88)
            for index, proxy in enumerate(proxy_objects):
                if not isinstance(proxy, (dict, SceneProxyInstance)) or proxy.get("provider_id") != "tech_connector":
                    continue
                if proxy.get("representation") != "mesh" or not proxy.get("visible", True) or not proxy_bounds_visible(proxy):
                    continue
                color = material_color_for_proxy(proxy, neutral_fill)
                binding = next(iter(proxy.get("materials") or ()), None)
                emission = getattr(binding, "emission_color", (0.0, 0.0, 0.0))
                texture = base_color_texture_for_proxy(proxy)
                if texture is not None:
                    # Shaded mode uses the texture's diffuse average. Textured
                    # mode samples the UVs below, with one sample per tiny face.
                    color = texture.scaled(16, 16).scaled(
                        1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation,
                    ).pixelColor(0, 0)
                else:
                    # The runtime uses linear authored colors. QPainter needs
                    # display values, unlike the GPU's lighting inputs.
                    color = QColor.fromRgbF(*(c ** (1.0 / 2.2) for c in color.getRgbF()[:3]))
                runtime_materials[index] = (
                    color, texture if getattr(self.owner, "show_texture", False) else None,
                    emission, {}, proxy.get("center") if proxy.get("surface_role") == "metric_grid" else None,
                )

        def draw_runtime_face(material, indices, points):
            vertices = self.owner.mesh.vertices
            first, second, third = vertices[indices[0]], vertices[indices[1]], vertices[indices[2]]
            ax, ay, az = second.x - first.x, second.y - first.y, second.z - first.z
            bx, by, bz = third.x - first.x, third.y - first.y, third.z - first.z
            nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length < 1.0e-12:
                return
            base, texture, emission, brushes, grid_center = material
            eye_side = nx * (camera.eye[0] - first.x) + ny * (camera.eye[1] - first.y) + nz * (camera.eye[2] - first.z)
            if grid_center is not None:
                # A closed box must not paint its underside over the visible grid.
                # Comparing against its center also handles mirrored transforms.
                inside = nx * (grid_center[0] - first.x) + ny * (grid_center[1] - first.y) + nz * (grid_center[2] - first.z)
                if inside * eye_side >= 0:
                    return
            if eye_side < 0:
                length = -length
            direct = max(0.0, (nx * key[0] + ny * key[1] + nz * key[2]) / length)
            level = round(64 * (0.62 + 0.24 * ny / length + 0.39 * direct))
            if texture is not None:
                u = (first.u + second.u + third.u) / 3.0
                v = (first.v + second.v + third.v) / 3.0
                base = texture.pixelColor(
                    round(max(0.0, min(1.0, u)) * (texture.width() - 1)),
                    round(max(0.0, min(1.0, 1.0 - v)) * (texture.height() - 1)),
                )
            shade = (level, base.rgba())
            brush = brushes.get(shade)
            if brush is None:
                light_factor = exposure * level / 64
                channels = [
                    min(255, max(0, round(channel * light_factor * (0.84 + 0.16 * tint[i]) + 255 * emission[i])))
                    for i, channel in enumerate(base.getRgb()[:3])
                ]
                brush = QBrush(presentation_color(QColor(*channels, base.alpha())))
                brushes[shade] = brush
            painter.setPen(no_pen)
            painter.setBrush(brush)
            painter.drawConvexPolygon(QPolygonF([QPointF(p[0], p[1]) for p in points]))
            if grid_center is not None:
                triangle = [(v.x, v.y, v.z) for v in (first, second, third)]
                minor, major = _metric_grid_lines(
                    triangle, (nx, ny, nz),
                    lambda pos: project_display_point(self.owner.shared_local_to_display_local(pos)),
                    camera.near_clip,
                )
                painter.save()
                painter.setRenderHint(QPainter.Antialiasing, not pixel_preview)
                for lines, alpha in ((minor, 40), (major, 94)):
                    if lines:
                        painter.setPen(QPen(QColor(255, 255, 255, alpha), 1))
                        painter.drawLines(lines)
                painter.restore()

        quad_colors = getattr(self.owner.mesh, "quad_face_colors", []) or []
        face_colors = getattr(self.owner.mesh, "face_colors", []) or []
        render_face_indices: range | list[int] = range(len(self.owner.mesh.faces))
        if dcc_plate_mode and proxy_objects:
            visible_ranges: list[range] = []
            for proxy in proxy_objects:
                if not isinstance(proxy, (dict, SceneProxyInstance)) or not bool(proxy.get("visible", True)):
                    continue
                proxy_provider = str(proxy.get("provider_id") or "").lower()
                provider_matches = provider_matches_dcc_view(proxy_provider)
                if not provider_matches and not dcc_context_wire:
                    continue
                mesh_data = proxy.get("mesh_data")
                face_start = int(mesh_data.get("face_start") if isinstance(mesh_data, dict) else getattr(mesh_data, "face_start", 0) or 0)
                face_count = int(mesh_data.get("face_count") if isinstance(mesh_data, dict) else getattr(mesh_data, "face_count", 0) or 0)
                end = min(len(self.owner.mesh.faces), face_start + max(0, face_count))
                if 0 <= face_start < end:
                    visible_ranges.append(range(face_start, end))
            render_face_indices = [index for face_range in visible_ranges for index in face_range]
        if not self.owner.mesh.faces and hasattr(self.owner.mesh, 'quad_faces') and self.owner.mesh.quad_faces:
            quad_order = sorted(
                range(len(self.owner.mesh.quad_faces)),
                key=lambda index: sum(screen_verts[vertex][2] for vertex in self.owner.mesh.quad_faces[index]) / 4.0,
                reverse=True,
            )
            for quad_index in quad_order:
                i1, i2, i3, i4 = self.owner.mesh.quad_faces[quad_index]
                proxy = proxy_for_index(quad_proxy_indices[quad_index]) if quad_index < len(quad_proxy_indices) else None
                proxy_provider = str(proxy.get("provider_id") or "").lower() if isinstance(proxy, (dict, SceneProxyInstance)) else ""
                if isinstance(proxy, (dict, SceneProxyInstance)) and not bool(proxy.get("visible", True)):
                    continue
                if not proxy_bounds_visible(proxy):
                    continue
                proxy_matches_dcc_view = provider_matches_dcc_view(proxy_provider)
                if dcc_plate_mode and not dcc_context_wire and not proxy_matches_dcc_view:
                    continue
                sv1, sv2, sv3, sv4 = screen_verts[i1], screen_verts[i2], screen_verts[i3], screen_verts[i4]
                if min(sv1[2], sv2[2], sv3[2], sv4[2]) <= camera.near_clip:
                    continue
                v1 = QPointF(sv1[0], sv1[1])
                v2 = QPointF(sv2[0], sv2[1])
                v3 = QPointF(sv3[0], sv3[1])
                v4 = QPointF(sv4[0], sv4[1])

                cross = (v2.x() - v1.x()) * (v3.y() - v1.y()) - (v2.y() - v1.y()) * (v3.x() - v1.x())
                if cross < 0 or (dcc_plate_mode and abs(cross) > 1.0e-6):
                    u_sub = (sv1[3] + sv2[3] + sv3[3] + sv4[3]) / 4.0
                    v_sub = (sv1[4] + sv2[4] + sv3[4] + sv4[4]) / 4.0
                    tx = max(0, min(tw - 1, int(u_sub * tw)))
                    ty = max(0, min(th - 1, int((1.0 - v_sub) * th)))
                    quad_color = quad_colors[quad_index] if quad_index < len(quad_colors) else neutral_fill
                    fill_proxy_surface = proxy_draws_filled_surface(proxy)
                    if not fill_proxy_surface:
                        quad_color = QColor(0, 0, 0, 0)
                    if dcc_plate_mode:
                        quad_color = QColor(0, 0, 0, 0)
                    elif shader_mode:
                        quad_color = material_color_for_proxy(proxy, quad_color)
                    else:
                        quad_color = highlight_color_for_proxy(proxy)
                    if local_texture_mode:
                        quad_color = tex.pixelColor(tx, ty)
                    elif shader_mode and getattr(self.owner, "show_texture", True) and base_color_texture_for_proxy(proxy):
                        quad_color = texture_sample_color(u_sub, v_sub, proxy=proxy)
                    if shader_mode:
                        quad_color = lit_color(
                            quad_color,
                            [
                                (self.owner.mesh.vertices[i1].x, self.owner.mesh.vertices[i1].y, self.owner.mesh.vertices[i1].z),
                                (self.owner.mesh.vertices[i2].x, self.owner.mesh.vertices[i2].y, self.owner.mesh.vertices[i2].z),
                                (self.owner.mesh.vertices[i3].x, self.owner.mesh.vertices[i3].y, self.owner.mesh.vertices[i3].z),
                                (self.owner.mesh.vertices[i4].x, self.owner.mesh.vertices[i4].y, self.owner.mesh.vertices[i4].z),
                            ],
                            proxy,
                        )

                    path = QPainterPath()
                    path.moveTo(v1)
                    path.lineTo(v2)
                    path.lineTo(v3)
                    path.lineTo(v4)
                    path.closeSubpath()

                    if dcc_plate_mode:
                        overlay_pen = QPen(provider_view_colors(proxy_provider)[1], 1)
                        painter.setPen(overlay_pen)
                        painter.setBrush(Qt.NoBrush)
                        painter.drawPath(path)
                    elif fill_proxy_surface and (
                        local_texture_mode
                        or (shader_mode and getattr(self.owner, "show_texture", True) and base_color_texture_for_proxy(proxy))
                    ):
                        quad_world_points = [
                            (self.owner.mesh.vertices[i1].x, self.owner.mesh.vertices[i1].y, self.owner.mesh.vertices[i1].z),
                            (self.owner.mesh.vertices[i2].x, self.owner.mesh.vertices[i2].y, self.owner.mesh.vertices[i2].z),
                            (self.owner.mesh.vertices[i3].x, self.owner.mesh.vertices[i3].y, self.owner.mesh.vertices[i3].z),
                            (self.owner.mesh.vertices[i4].x, self.owner.mesh.vertices[i4].y, self.owner.mesh.vertices[i4].z),
                        ]
                        draw_textured_quad(
                            [v1, v2, v3, v4],
                            [(sv1[3], sv1[4]), (sv2[3], sv2[4]), (sv3[3], sv3[4]), (sv4[3], sv4[4])],
                            quad_world_points,
                            proxy,
                        )
                        if not shader_mode and getattr(self.owner, "show_wireframe", True):
                            painter.setPen(wire_pen)
                            painter.setBrush(Qt.NoBrush)
                            painter.drawPath(path)
                    else:
                        if fill_proxy_surface:
                            painter.setPen(wire_pen if (not shader_mode and getattr(self.owner, "show_wireframe", True)) else no_pen)
                            painter.setBrush(QBrush(presentation_color(quad_color)))
                        else:
                            painter.setPen(wire_pen)
                            painter.setBrush(Qt.NoBrush)
                        painter.drawPath(path)
        else:
            visible_face_depths = []
            clipped_faces = {}
            for index in render_face_indices:
                face_i1, face_i2, face_i3 = self.owner.mesh.faces[index]
                face_sv1, face_sv2, face_sv3 = screen_verts[face_i1], screen_verts[face_i2], screen_verts[face_i3]
                if min(face_sv1[2], face_sv2[2], face_sv3[2]) <= camera.near_clip:
                    if max(face_sv1[2], face_sv2[2], face_sv3[2]) <= camera.near_clip:
                        continue
                    points = clip_triangle((face_i1, face_i2, face_i3))
                    clipped_faces[index] = points
                    # A broad grid spanning the camera can reach behind every
                    # actor. Its clipped midpoint would sort over their feet.
                    material = runtime_materials.get(face_proxy_indices[index]) if index < len(face_proxy_indices) else None
                    depth = (max(point[2] for point in points) if material and material[4] is not None else
                             sum(point[2] for point in points) / len(points))
                    visible_face_depths.append((depth, index))
                    continue
                if index < len(face_proxy_indices) and face_proxy_indices[index] in runtime_materials:
                    # Opaque faces are rasterized without edge antialiasing.
                    # A projected box containing no pixel center draws nothing.
                    if (int(face_sv1[0] + 0.5) == int(face_sv2[0] + 0.5) == int(face_sv3[0] + 0.5)
                            or int(face_sv1[1] + 0.5) == int(face_sv2[1] + 0.5) == int(face_sv3[1] + 0.5)):
                        continue
                face_cross = (
                    (face_sv2[0] - face_sv1[0]) * (face_sv3[1] - face_sv1[1])
                    - (face_sv2[1] - face_sv1[1]) * (face_sv3[0] - face_sv1[0])
                )
                source_proxy = proxy_for_index(face_proxy_indices[index]) if index < len(face_proxy_indices) else None
                imported_mesh = isinstance(source_proxy, (dict, SceneProxyInstance)) and str(source_proxy.get("representation") or "").lower() == "mesh"
                if face_cross < 0 or ((dcc_plate_mode or imported_mesh) and abs(face_cross) > 1.0e-6):
                    visible_face_depths.append(((face_sv1[2] + face_sv2[2] + face_sv3[2]) / 3.0, index))
            face_order = [index for _depth, index in sorted(visible_face_depths, reverse=True)]
            if runtime_materials:
                # Antialiasing adjacent opaque triangle edges independently
                # leaves dark cracks even where the surface is continuous.
                painter.setRenderHint(QPainter.Antialiasing, False)
            for face_index in face_order:
                i1, i2, i3 = self.owner.mesh.faces[face_index]
                if runtime_materials and face_index < len(face_proxy_indices):
                    material = runtime_materials.get(face_proxy_indices[face_index])
                    if material is not None:
                        points = clipped_faces.get(face_index) or (screen_verts[i1], screen_verts[i2], screen_verts[i3])
                        draw_runtime_face(material, (i1, i2, i3), points)
                        continue
                proxy = proxy_for_index(face_proxy_indices[face_index]) if face_index < len(face_proxy_indices) else None
                proxy_provider = str(proxy.get("provider_id") or "").lower() if isinstance(proxy, (dict, SceneProxyInstance)) else ""
                if isinstance(proxy, (dict, SceneProxyInstance)) and not bool(proxy.get("visible", True)):
                    continue
                if not proxy_bounds_visible(proxy):
                    continue
                proxy_matches_dcc_view = provider_matches_dcc_view(proxy_provider)
                if dcc_plate_mode and not dcc_context_wire and not proxy_matches_dcc_view:
                    continue
                clipped = clipped_faces.get(face_index)
                if clipped:
                    sv1, sv2, sv3 = clipped[:3]
                else:
                    sv1, sv2, sv3 = screen_verts[i1], screen_verts[i2], screen_verts[i3]
                v1 = QPointF(sv1[0], sv1[1])
                v2 = QPointF(sv2[0], sv2[1])
                v3 = QPointF(sv3[0], sv3[1])
                cross = (v2.x() - v1.x()) * (v3.y() - v1.y()) - (v2.y() - v1.y()) * (v3.x() - v1.x())
                imported_mesh = isinstance(proxy, (dict, SceneProxyInstance)) and str(proxy.get("representation") or "").lower() == "mesh"
                if cross >= 0 and not (dcc_plate_mode or imported_mesh):
                    continue
                u_sub = (sv1[3] + sv2[3] + sv3[3]) / 3.0
                v_sub = (sv1[4] + sv2[4] + sv3[4]) / 3.0
                tx = max(0, min(tw - 1, int(u_sub * tw)))
                ty = max(0, min(th - 1, int((1.0 - v_sub) * th)))
                tri_color = face_colors[face_index] if face_index < len(face_colors) else neutral_fill
                fill_proxy_surface = proxy_draws_filled_surface(proxy)
                if not fill_proxy_surface:
                    tri_color = QColor(0, 0, 0, 0)
                if dcc_plate_mode:
                    tri_color = QColor(0, 0, 0, 0)
                elif shader_mode:
                    tri_color = material_color_for_proxy(proxy, tri_color)
                else:
                    tri_color = highlight_color_for_proxy(proxy)
                if local_texture_mode:
                    tri_color = tex.pixelColor(tx, ty)
                elif shader_mode and getattr(self.owner, "show_texture", True) and base_color_texture_for_proxy(proxy):
                    tri_color = texture_sample_color(u_sub, v_sub, proxy=proxy)
                if shader_mode:
                    tri_color = lit_color(
                        tri_color,
                        [
                            (self.owner.mesh.vertices[i1].x, self.owner.mesh.vertices[i1].y, self.owner.mesh.vertices[i1].z),
                            (self.owner.mesh.vertices[i2].x, self.owner.mesh.vertices[i2].y, self.owner.mesh.vertices[i2].z),
                            (self.owner.mesh.vertices[i3].x, self.owner.mesh.vertices[i3].y, self.owner.mesh.vertices[i3].z),
                        ],
                        proxy,
                    )

                path = QPainterPath()
                path.moveTo(v1)
                path.lineTo(v2)
                path.lineTo(v3)
                if clipped and len(clipped) == 4:
                    path.lineTo(QPointF(*clipped[3][:2]))
                path.closeSubpath()

                if dcc_plate_mode:
                    overlay_pen = QPen(provider_view_colors(proxy_provider)[1], 1)
                    painter.setPen(overlay_pen)
                    painter.setBrush(Qt.NoBrush)
                    painter.drawPath(path)
                elif fill_proxy_surface and (
                    local_texture_mode
                    or (shader_mode and getattr(self.owner, "show_texture", True) and base_color_texture_for_proxy(proxy))
                ):
                    tri_world_points = [
                        (self.owner.mesh.vertices[i1].x, self.owner.mesh.vertices[i1].y, self.owner.mesh.vertices[i1].z),
                        (self.owner.mesh.vertices[i2].x, self.owner.mesh.vertices[i2].y, self.owner.mesh.vertices[i2].z),
                        (self.owner.mesh.vertices[i3].x, self.owner.mesh.vertices[i3].y, self.owner.mesh.vertices[i3].z),
                    ]
                    if clipped and len(clipped) == 4:
                        draw_textured_triangle(
                            [v1, v3, QPointF(*clipped[3][:2])],
                            [sv1[3:5], sv3[3:5], clipped[3][3:5]],
                            tri_world_points, proxy,
                        )
                    draw_textured_triangle(
                        [v1, v2, v3],
                        [(sv1[3], sv1[4]), (sv2[3], sv2[4]), (sv3[3], sv3[4])],
                        tri_world_points,
                        proxy,
                    )
                    if not shader_mode and getattr(self.owner, "show_wireframe", True):
                        painter.setPen(wire_pen)
                        painter.setBrush(Qt.NoBrush)
                        painter.drawPath(path)
                else:
                    if fill_proxy_surface:
                        painter.setPen(wire_pen if (not shader_mode and getattr(self.owner, "show_wireframe", True)) else no_pen)
                        painter.setBrush(QBrush(presentation_color(tri_color)))
                    else:
                        painter.setPen(wire_pen)
                        painter.setBrush(Qt.NoBrush)
                    painter.drawPath(path)

            if runtime_materials:
                painter.setRenderHint(QPainter.Antialiasing, not pixel_preview)
        self._draw_scene_control_curves(painter)

        if proxy_objects:
            painter.setFont(QFont("Arial", 8))
            for proxy in proxy_objects[:40]:
                if isinstance(proxy, (dict, SceneProxyInstance)) and not bool(proxy.get("visible", True)):
                    continue
                if dcc_plate_mode and isinstance(proxy, (dict, SceneProxyInstance)) and provider_matches_dcc_view(str(proxy.get("provider_id") or "")):
                    continue
                cx, cy, cz = proxy.get("center") or (0.0, 0.0, 0.0)
                point = self.owner.shared_local_to_display_local((float(cx), float(cy), float(cz)))
                sx, sy, _depth = project_display_point(point)
                name = str(proxy.get("name") or "maya_object")
                selection_query = getattr(self.owner, "is_scene_proxy_selected", None)
                selected = bool(selection_query(proxy)) if callable(selection_query) else proxy is getattr(self.owner, "_selected_scene_proxy", None)
                if selected:
                    painter.setPen(QPen(QColor(255, 245, 110, 230), 2))
                    painter.setBrush(QBrush(QColor(255, 245, 110, 22 if shader_mode else 35)))
                    painter.drawEllipse(QRectF(sx - 13, sy - 13, 26, 26))
                if (shader_mode or dcc_plate_mode) and not selected:
                    continue
                painter.setPen(QPen(QColor(5, 12, 18, 220), 3))
                painter.drawText(int(sx + 7), int(sy - 7), name[:42])
                label_color = proxy.get("wire_color") or wire_color
                if selected:
                    label_color = QColor(255, 245, 110)
                painter.setPen(QPen(label_color, 1))
                painter.drawText(int(sx + 7), int(sy - 7), name[:42])
        # Selection is independent of the 40-label cap and source DCC plate.
        self._draw_selected_transform_gizmo(painter)

        if dcc_plate_mode and dcc_context_wire:
            self._draw_dcc_context_template_markers(painter, w, h, dcc_view_provider, camera, dcc_plate_rect)

        if not dcc_plate_mode:
            self._draw_resolved_frame_strip(painter, w, h)

        # Maya-style On-Screen Visual Brush Circle Overlay
        show_brush_preview = (
            getattr(self.owner, "viewport_mode", "Paint") == "Paint"
            or getattr(self.owner, "is_b_key_held", False)
            or getattr(self.owner, "is_resizing_brush", False)
        )
        if show_brush_preview and hasattr(self.owner, 'current_mouse_pos') and self.owner.current_mouse_pos:
            if getattr(self, 'is_b_key_held', False) and getattr(self, 'b_center_pos', None):
                mx, my = self.b_center_pos.x(), self.b_center_pos.y()
            else:
                mx, my = self.owner.current_mouse_pos.x(), self.owner.current_mouse_pos.y()

            profile = self.owner.active_brush_profile() if hasattr(self.owner, "active_brush_profile") else MeshBrushProfile()
            r = float(self.owner.brush_size) * profile.radius_scale

            preview_size = max(8, min(384, int(r * 2.0)))
            preview = build_brush_alpha_preview(profile, preview_size, QColor(22, 242, 106))
            painter.drawImage(QRectF(mx - r, my - r, r * 2.0, r * 2.0), preview)
            painter.setPen(QPen(QColor(22, 242, 106, 220), 2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            if str(getattr(profile, "alpha_mask", "round")) == "square":
                painter.drawRect(QRectF(mx - r, my - r, r * 2.0, r * 2.0))
            else:
                painter.drawEllipse(QRectF(mx - r, my - r, r * 2.0, r * 2.0))

            if getattr(self.owner, 'is_b_key_held', False):
                painter.setFont(QFont("Consolas", 11, QFont.Bold))
                painter.setPen(QPen(QColor(255, 255, 255)))
                painter.drawText(int(mx + r + 10), int(my), f"Maya Brush Radius: {int(r)}px")

        overlay = self.owner.current_syncsketch_markup_overlay(create=False) if hasattr(self.owner, "current_syncsketch_markup_overlay") else None
        if overlay is not None:
            overlay.draw_markups(painter)

        self._draw_deformation_weight_overlay(painter, w, h)
        self._draw_debug_vectors(painter, w, h)
        self._draw_simulation_world(painter, w, h)
        self._draw_world_production_overlay(painter, w, h)
        self._draw_viewport_hud(painter, w, h)
        self._draw_component_marquee(painter)
        placement = getattr(self.owner, "_asset_placement_preview", None)
        if isinstance(placement, dict) and len(placement.get("screen") or ()) >= 2:
            px, py = (float(value) for value in placement["screen"][:2])
            painter.setPen(QPen(QColor(105, 240, 174, 235), 2, Qt.DashLine))
            painter.setBrush(QColor(70, 201, 150, 48))
            painter.drawRoundedRect(QRectF(px - 34, py - 34, 68, 68), 7, 7)
            painter.setPen(QColor(225, 255, 240))
            painter.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
            world = placement.get("world") or (0.0, 0.0, 0.0)
            snap = f" · snap {placement.get('grid_size'):g}" if placement.get("grid_snap") else ""
            painter.drawText(
                QRectF(px - 110, py + 39, 220, 38), Qt.AlignHCenter | Qt.AlignTop,
                f"{placement.get('name') or 'Asset'}{snap}\n"
                f"{world[0]:.2f}, {world[1]:.2f}, {world[2]:.2f}",
            )
        painter.end()
        self.owner._last_viewport_paint_ms = (time.perf_counter() - paint_started) * 1000.0
        request_started = float(getattr(self.owner, "_frame_render_request_started_s", 0.0) or 0.0)
        if request_started > 0.0:
            self.owner._last_frame_total_ms = interactive_frame_sample_ms(
                request_started,
                time.perf_counter(),
                visible=bool(getattr(self.owner, "_frame_render_request_visible", True)),
            )
            self.owner._frame_render_request_started_s = 0.0
            self.owner._frame_render_request_visible = False

    def _draw_scene_control_curves(self, painter: QPainter) -> None:
        camera = getattr(self.owner, "viewport_camera", None)
        if camera is None:
            return
        active_provider = active_dcc_plate_provider(self.owner)
        dcc_plate_mode = bool(active_provider)
        rect = self.dcc_viewport_projection_rect()
        camera_signature = tuple(round(float(value), 6) for vector in (camera.eye, camera.target, camera.up) for value in vector) + (
            round(float(camera.fov_degrees), 5), camera.left_handed,
            round(float(rect.x()), 2), round(float(rect.y()), 2),
            round(float(rect.width()), 2), round(float(rect.height()), 2),
            str(getattr(self.owner, "viewer_coord_space", "maya") or "maya"),
            str(getattr(self.owner, "viewer_coord_up_axis", "") or ""),
        )
        projection_cache = getattr(self.owner, "_control_curve_projection_cache", None)
        if not isinstance(projection_cache, dict):
            projection_cache = {}
            self.owner._control_curve_projection_cache = projection_cache
        if len(projection_cache) > 2048:
            projection_cache.clear()
        for proxy in getattr(self.owner.mesh, "scene_proxy_objects", []) or []:
            if not isinstance(proxy, (dict, SceneProxyInstance)) or not bool(proxy.get("visible", True)):
                continue
            paths = proxy.get("curve_paths") or []
            marker_only = scene_proxy_needs_control_marker(proxy)
            if not paths and not marker_only:
                continue
            provider = str(proxy.get("provider_id") or "").lower()
            if dcc_plate_mode and provider != active_provider and not getattr(self.owner, "show_dcc_context_wire", True):
                continue
            selection_query = getattr(self.owner, "is_scene_proxy_selected", None)
            selected = bool(selection_query(proxy)) if callable(selection_query) else proxy is getattr(self.owner, "_selected_scene_proxy", None)
            # Preserve the source DCC's curve override color. Selection is
            # communicated by line weight and the transform gizmo, not by
            # replacing a rigger's control-color language with TC yellow.
            color = QColor(proxy.get("wire_color") or provider_view_colors(provider)[1])
            painter.setPen(QPen(color, 2.5 if selected else 1.5))
            painter.setBrush(Qt.NoBrush)
            if marker_only:
                center = proxy.get("center") or (0.0, 0.0, 0.0)
                display_point = self.owner.shared_local_to_display_local(tuple(float(v) for v in center[:3]))
                x, y, depth = camera.project_world_to_screen(display_point, max(1.0, rect.width()), max(1.0, rect.height()))
                if depth > camera.near_clip:
                    screen = QPointF(x + rect.x(), y + rect.y())
                    if rect.contains(screen):
                        radius = 6 if selected else 4
                        painter.drawEllipse(screen, radius, radius)
                        if selected:
                            painter.drawText(screen + QPointF(10, -8), str(proxy.get("name") or "control")[:40])
                continue
            cache_key = (
                str(proxy.get("source_key") or proxy.get("native_id") or proxy.get("name") or ""),
                id(paths),
                tuple(len(points) for points in paths),
                camera_signature,
            )
            projected_paths = projection_cache.get(cache_key)
            if projected_paths is None:
                projected_paths = []
                for points in paths:
                    path = QPainterPath()
                    started = False
                    for point in points:
                        display_point = self.owner.shared_local_to_display_local(tuple(point))
                        x, y, depth = camera.project_world_to_screen(display_point, max(1.0, rect.width()), max(1.0, rect.height()))
                        if depth <= camera.near_clip:
                            started = False
                            continue
                        screen_point = QPointF(x + rect.x(), y + rect.y())
                        if started:
                            path.lineTo(screen_point)
                        else:
                            path.moveTo(screen_point)
                            started = True
                    projected_paths.append(path)
                projection_cache[cache_key] = projected_paths
            for path in projected_paths:
                painter.drawPath(path)

    def _draw_world_production_overlay(self, painter: QPainter, w: int, h: int) -> None:
        visualization = getattr(self.owner, "_tc_world_visualization", None)
        if not isinstance(visualization, dict):
            return
        kind = str(visualization.get("kind") or "")
        payload = dict(visualization.get("payload") or {})
        panel_width = min(420.0, max(220.0, w * 0.34)); panel_height = min(310.0, max(170.0, h * 0.38))
        area = QRectF(w - panel_width - 16.0, h - panel_height - 42.0, panel_width, panel_height)
        painter.fillRect(area, QColor(4, 12, 18, 218)); painter.setPen(QPen(QColor(99, 175, 220, 210), 1)); painter.drawRect(area)
        content = area.adjusted(10, 28, -10, -10)
        painter.setPen(QColor("#e7f6ff")); painter.setFont(QFont("Segoe UI", 9, QFont.Bold))
        painter.drawText(QRectF(area.left() + 10, area.top() + 5, area.width() - 20, 20), Qt.AlignLeft | Qt.AlignVCenter,
                         f"WORLD • {kind.replace('_', ' ').upper()}")
        if kind in {"navigation", "partition"}:
            key = "tiles" if kind == "navigation" else "cells"
            columns, rows = max(1, int(payload.get("columns", 1))), max(1, int(payload.get("rows", 1)))
            cell_w, cell_h = content.width() / columns, content.height() / rows
            color = QColor("#45d6bb" if kind == "navigation" else "#55aaff")
            for cell in payload.get(key) or ():
                rect = QRectF(content.left() + int(cell.get("x", 0)) * cell_w,
                              content.top() + int(cell.get("z", 0)) * cell_h, cell_w, cell_h)
                active = str(cell.get("state") or "built") in {"built", "loaded"}
                fill = QColor(color); fill.setAlpha(90 if active else 12); painter.fillRect(rect, fill)
                painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 145), 1)); painter.drawRect(rect)
        elif kind == "terrain":
            columns, rows = int(payload.get("width", 0)), int(payload.get("depth", 0)); heights = list(payload.get("heights") or ())
            if columns and len(heights) == columns * rows:
                minimum, maximum = min(heights), max(heights); span = max(1e-9, maximum - minimum)
                sample_step = max(1, math.ceil(max(columns / 96, rows / 72)))
                cell_w, cell_h = content.width() / columns * sample_step, content.height() / rows * sample_step
                for z in range(0, rows, sample_step):
                    for x in range(0, columns, sample_step):
                        value = (float(heights[z * columns + x]) - minimum) / span
                        painter.fillRect(QRectF(content.left() + x / columns * content.width(),
                                                content.top() + z / rows * content.height(), cell_w + 1, cell_h + 1),
                                         QColor.fromHsvF(0.30 - value * 0.22, 0.58, 0.3 + value * 0.65, 0.92))
        elif kind in {"foliage", "biome"}:
            instances = list(payload.get("instances") or payload.get("manual_instances") or ())
            painter.setPen(Qt.NoPen); painter.setBrush(QColor("#78d65b"))
            for row in instances[:10000]:
                if "u" in row: u, v = float(row.get("u", 0.0)), float(row.get("v", 0.0))
                else:
                    position = list(row.get("position") or [0, 0, 0]); u = (float(position[0]) % 10000.0) / 10000.0; v = (float(position[2]) % 10000.0) / 10000.0
                painter.drawEllipse(QPointF(content.left() + u * content.width(), content.top() + v * content.height()), 2, 2)
        elif kind == "hlod":
            source, proxy = int(payload.get("source_triangles", 0)), int(payload.get("proxy_triangles", 0))
            painter.setPen(QColor("#dcecff")); painter.drawText(content, Qt.AlignCenter,
                f"SOURCE  {source:,} tris\n\n⇄\n\nPROXY  {proxy:,} tris\n{payload.get('triangle_reduction_percent', 0)}% reduction")
        elif kind == "lighting":
            painter.setPen(QColor("#f3cf62")); painter.drawText(content, Qt.AlignCenter,
                f"{str(payload.get('mode', 'hybrid')).title()} Lighting\n{payload.get('estimated_texels', 0):,} estimated texels\n{payload.get('reflection_capture_count', 0)} reflection capture(s)")

    def _draw_selected_transform_gizmo(self, painter: QPainter) -> None:
        proxy = getattr(self.owner, "_selected_scene_proxy", None)
        mode = str(getattr(self.owner, "viewport_mode", "Selection") or "Selection")
        if not isinstance(proxy, (dict, SceneProxyInstance)) or not proxy.get("visible", True):
            return
        if mode not in {"Translate", "Rotate", "Scale"}:
            return
        center = self.owner.transform_pivot_display(proxy)
        if center is None:
            return
        rect = self.dcc_viewport_projection_rect()
        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        sx, sy, depth = camera.project_world_to_screen(center, max(1.0, rect.width()), max(1.0, rect.height()))
        if depth <= camera.near_clip:
            return
        handles = self.owner.transform_gizmo_screen_handles(proxy)
        TransformManipulatorGizmo(
            mode,
            getattr(self.owner, "active_transform_axis", ""),
            getattr(self.owner, "transform_orientation_mode", "world"),
            getattr(self.owner, "hover_transform_axis", ""),
        ).draw_gizmo(painter, float(sx + rect.x()), float(sy + rect.y()), 68.0, handles=handles)

    def _draw_gpu_interaction_overlay(self, painter: QPainter, w: int, h: int) -> None:
        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        primary = getattr(self.owner, "_selected_scene_proxy", None)
        selection_provider = getattr(self.owner, "selected_level_actor_proxies", None)
        selected_items = list(selection_provider()) if callable(selection_provider) else []
        if not selected_items and isinstance(primary, (dict, SceneProxyInstance)): selected_items = [primary]
        rect = self.dcc_viewport_projection_rect()
        for selected in selected_items:
            if not isinstance(selected, (dict, SceneProxyInstance)) or not bool(selected.get("visible", True)): continue
            cx, cy, cz = selected.get("center") or (0.0, 0.0, 0.0)
            point = self.owner.shared_local_to_display_local((float(cx), float(cy), float(cz)))
            sx, sy, depth = camera.project_world_to_screen(point, rect.width(), rect.height())
            sx += rect.x()
            sy += rect.y()
            if depth > camera.near_clip:
                painter.setPen(QPen(QColor(255, 245, 110, 230), 2))
                painter.setBrush(QBrush(QColor(255, 245, 110, 22)))
                painter.drawEllipse(QRectF(sx - 13, sy - 13, 26, 26))
        self._draw_selected_transform_gizmo(painter)

        show_brush_preview = (
            getattr(self.owner, "viewport_mode", "Paint") == "Paint"
            or getattr(self.owner, "is_b_key_held", False)
            or getattr(self.owner, "is_resizing_brush", False)
        )
        if show_brush_preview and hasattr(self.owner, "current_mouse_pos") and self.owner.current_mouse_pos:
            if getattr(self, "is_b_key_held", False) and getattr(self, "b_center_pos", None):
                mx, my = self.b_center_pos.x(), self.b_center_pos.y()
            else:
                mx, my = self.owner.current_mouse_pos.x(), self.owner.current_mouse_pos.y()
            profile = self.owner.active_brush_profile() if hasattr(self.owner, "active_brush_profile") else MeshBrushProfile()
            radius = float(self.owner.brush_size) * profile.radius_scale
            preview_size = max(8, min(384, int(radius * 2.0)))
            preview = build_brush_alpha_preview(profile, preview_size, QColor(22, 242, 106))
            painter.drawImage(QRectF(mx - radius, my - radius, radius * 2.0, radius * 2.0), preview)
            painter.setPen(QPen(QColor(22, 242, 106, 220), 2, Qt.DashLine))
            painter.setBrush(Qt.NoBrush)
            shape = QRectF(mx - radius, my - radius, radius * 2.0, radius * 2.0)
            if str(getattr(profile, "alpha_mask", "round")) == "square":
                painter.drawRect(shape)
            else:
                painter.drawEllipse(shape)

        overlay = self.owner.current_syncsketch_markup_overlay(create=False) if hasattr(self.owner, "current_syncsketch_markup_overlay") else None
        if overlay is not None:
            overlay.draw_markups(painter)
        self._draw_deformation_weight_overlay(painter, w, h)
        self._draw_debug_vectors(painter, w, h)
        self._draw_simulation_world(painter, w, h)
        self._draw_resolved_frame_strip(painter, w, h)
        self._draw_viewport_hud(painter, w, h)
        self._draw_component_marquee(painter)

    def _draw_component_marquee(self, painter: QPainter) -> None:
        if not getattr(self.owner, "_component_marquee_dragging", False):
            return
        start = getattr(self.owner, "_component_marquee_start", None)
        current = getattr(self.owner, "_component_marquee_current", None)
        if start is None or current is None:
            return
        rectangle = QRectF(start, current).normalized()
        painter.setPen(QPen(QColor(70, 190, 255, 230), 1, Qt.DashLine))
        painter.setBrush(QBrush(QColor(40, 145, 225, 35)))
        painter.drawRect(rectangle)

    def _draw_debug_vectors(self, painter: QPainter, w: int, h: int) -> None:
        show_axes = bool(getattr(self.owner, "show_object_vector_handles", False))
        show_vertex_normals = bool(getattr(self.owner, "show_vertex_normals", False))
        show_face_normals = bool(getattr(self.owner, "show_face_normals", False))
        if not (show_axes or show_vertex_normals or show_face_normals):
            return

        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        projection_rect = self.dcc_viewport_projection_rect()
        projection_width = max(1.0, projection_rect.width())
        projection_height = max(1.0, projection_rect.height())

        def project(point: tuple[float, float, float]) -> tuple[QPointF, float]:
            display_point = self.owner.shared_local_to_display_local(point)
            sx, sy, depth = camera.project_world_to_screen(
                display_point, projection_width, projection_height
            )
            return QPointF(sx + projection_rect.x(), sy + projection_rect.y()), depth

        if show_axes:
            self._draw_object_axes(painter, project, camera)
        if show_vertex_normals or show_face_normals:
            self._draw_mesh_normals(
                painter,
                project,
                camera,
                show_vertex_normals=show_vertex_normals,
                show_face_normals=show_face_normals,
            )

    def _draw_object_axes(self, painter: QPainter, project: Any, camera: MayaViewportCamera) -> None:
        proxies = [
            proxy
            for proxy in (getattr(self.owner.mesh, "scene_proxy_objects", []) or [])
            if isinstance(proxy, (dict, SceneProxyInstance)) and bool(proxy.get("visible", True))
        ]
        selected = getattr(self.owner, "_selected_scene_proxy", None)
        if isinstance(selected, (dict, SceneProxyInstance)) and selected not in proxies:
            proxies.insert(0, selected)
        if not proxies:
            proxies = [{"center": getattr(self.owner.mesh, "scene_center", (0.0, 0.0, 0.0))}]

        axis_length = max(
            0.08,
            float(getattr(self.owner, "debug_vector_length", 0.35)),
        )
        colors = {
            "X": QColor(245, 76, 76, 235),
            "Y": QColor(62, 222, 112, 235),
            "Z": QColor(78, 145, 255, 235),
        }
        fallback_basis = {
            "X": (1.0, 0.0, 0.0),
            "Y": (0.0, 1.0, 0.0),
            "Z": (0.0, 0.0, 1.0),
        }
        painter.setFont(QFont("Consolas", 8, QFont.Bold))
        for proxy in proxies[:256]:
            center_value = proxy.get("center") or (0.0, 0.0, 0.0)
            center = tuple(float(value) for value in center_value[:3])
            rotation = dict(proxy.get("local_transform") or proxy.get("source_transform") or {}).get("rotation")
            basis_display = self.owner._rotation_basis_display(proxy, rotation)
            basis_local: dict[str, tuple[float, float, float]] = {}
            if basis_display:
                for axis, vector in basis_display.items():
                    basis_local[axis] = _vec_normalize(self.owner.display_local_to_shared_local(vector))
            else:
                basis_local = fallback_basis
            start, start_depth = project(center)
            if start_depth <= camera.near_clip:
                continue
            for axis, vector in basis_local.items():
                end_world = _vec_add(
                    center,
                    _vec_scale(_vec_normalize(vector, fallback_basis[axis]), axis_length),
                )
                end, end_depth = project(end_world)
                if end_depth <= camera.near_clip:
                    continue
                color = colors[axis]
                painter.setPen(QPen(color, 2.0))
                painter.drawLine(start, end)
                dx, dy = end.x() - start.x(), end.y() - start.y()
                screen_length = math.hypot(dx, dy)
                if screen_length > 3.0:
                    ux, uy = dx / screen_length, dy / screen_length
                    side_x, side_y = -uy, ux
                    arrow = QPolygonF([
                        end,
                        QPointF(end.x() - ux * 8.0 + side_x * 4.0, end.y() - uy * 8.0 + side_y * 4.0),
                        QPointF(end.x() - ux * 8.0 - side_x * 4.0, end.y() - uy * 8.0 - side_y * 4.0),
                    ])
                    painter.setBrush(QBrush(color))
                    painter.drawPolygon(arrow)
                    painter.drawText(QPointF(end.x() + side_x * 5.0, end.y() + side_y * 5.0), axis)
            painter.setBrush(Qt.NoBrush)

    def _ensure_debug_normal_cache(self) -> None:
        mesh = self.owner.mesh
        key = (
            id(mesh),
            id(mesh.vertices),
            id(mesh.faces),
            len(mesh.vertices),
            len(mesh.faces),
            int(getattr(self.owner, "_paint_geometry_revision", 0)),
        )
        if key == self._debug_normal_cache_key:
            return
        vertices = [(float(v.x), float(v.y), float(v.z)) for v in mesh.vertices]
        accumulated = [(0.0, 0.0, 0.0) for _vertex in vertices]
        face_normals: list[tuple[tuple[float, float, float], tuple[float, float, float]]] = []
        for face in mesh.faces:
            if len(face) < 3 or any(index < 0 or index >= len(vertices) for index in face[:3]):
                continue
            a, b, c = (vertices[face[index]] for index in range(3))
            cross = _vec_cross(_vec_sub(b, a), _vec_sub(c, a))
            if _vec_length(cross) <= 1.0e-12:
                continue
            normal = _vec_normalize(cross, (0.0, 1.0, 0.0))
            center = tuple((a[index] + b[index] + c[index]) / 3.0 for index in range(3))
            face_normals.append((center, normal))
            for vertex_index in face[:3]:
                accumulated[vertex_index] = _vec_add(accumulated[vertex_index], cross)
        self._debug_vertex_normals = [_vec_normalize(normal, (0.0, 1.0, 0.0)) for normal in accumulated]
        self._debug_face_normals = face_normals
        self._debug_normal_cache_key = key

    def _draw_mesh_normals(
        self,
        painter: QPainter,
        project: Any,
        camera: MayaViewportCamera,
        *,
        show_vertex_normals: bool,
        show_face_normals: bool,
    ) -> None:
        self._ensure_debug_normal_cache()
        length = max(0.001, float(getattr(self.owner, "debug_normal_length", 0.2)))
        stride = max(1, int(getattr(self.owner, "debug_normal_stride", 8)))
        max_vectors = 5000

        def draw_vector(origin: tuple[float, float, float], normal: tuple[float, float, float], color: QColor) -> None:
            start, start_depth = project(origin)
            end, end_depth = project(_vec_add(origin, _vec_scale(normal, length)))
            if start_depth <= camera.near_clip or end_depth <= camera.near_clip:
                return
            painter.setPen(QPen(color, 1.25))
            painter.drawLine(start, end)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(end, 1.8, 1.8)

        if show_vertex_normals:
            vertices = self.owner.mesh.vertices
            effective_stride = max(stride, int(math.ceil(max(1, len(vertices)) / max_vectors)))
            color = QColor(56, 225, 238, 210)
            for index in range(0, min(len(vertices), len(self._debug_vertex_normals)), effective_stride):
                vertex = vertices[index]
                draw_vector((float(vertex.x), float(vertex.y), float(vertex.z)), self._debug_vertex_normals[index], color)
        if show_face_normals:
            effective_stride = max(stride, int(math.ceil(max(1, len(self._debug_face_normals)) / max_vectors)))
            color = QColor(255, 183, 65, 220)
            for center, normal in self._debug_face_normals[::effective_stride]:
                draw_vector(center, normal, color)
        painter.setBrush(Qt.NoBrush)

    def _draw_viewport_backdrop(self, painter: QPainter, w: int, h: int) -> None:
        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        runtime = dict(getattr(self.owner, "_runtime_world_state", {}) or {})
        rendering = dict(runtime.get("rendering") or {})
        is_game_level = isinstance(runtime.get("template_contract"), dict)

        def display_color(key: str, fallback: tuple[int, int, int]) -> QColor:
            values = rendering.get(key)
            if not isinstance(values, (list, tuple)) or len(values) < 3:
                return QColor(*fallback)
            channels = []
            for value in values[:3]:
                number = float(value)
                channels.append(max(0, min(255, int(round(number * 255.0 if number <= 1.0 else number)))))
            return QColor(*channels)

        sky = display_color("sky_color", (24, 50, 86) if is_game_level else (10, 14, 20))
        ground = display_color("ground_color", (12, 18, 25))
        top = QColor(
            max(0, int(sky.red() * 0.45)),
            max(0, int(sky.green() * 0.55)),
            max(0, int(sky.blue() * 0.72)),
        )
        horizon = QColor(
            min(255, int(sky.red() * 1.15 + 14)),
            min(255, int(sky.green() * 1.12 + 16)),
            min(255, int(sky.blue() * 1.08 + 18)),
        )
        horizon_position = 0.68
        if is_game_level and rendering.get("realistic_sky"):
            horizon = display_color("horizon_color", horizon.getRgb()[:3])
            top = sky
            forward, _right, up = camera.view_axes()
            if abs(up[1]) > 0.001:
                tangent = math.tan(math.radians(camera.fov_degrees * 0.5))
                horizon_position = max(0.05, min(0.95, 0.5 + 0.5 * forward[1] / (up[1] * tangent)))
        gradient = QLinearGradient(0.0, 0.0, 0.0, float(max(1, h)))
        gradient.setColorAt(0.0, top)
        gradient.setColorAt(horizon_position, horizon)
        gradient.setColorAt(1.0, ground)
        painter.fillRect(QRectF(0.0, 0.0, float(w), float(h)), QBrush(gradient))

        extent = max(6.0, min(80.0, float(getattr(camera, "distance", 8.0)) * 3.0))
        step = self._nice_grid_step(extent / 12.0)
        line_count = max(6, min(40, int(math.ceil(extent / step))))
        coord = str(getattr(self.owner, "viewer_coord_space", "maya") or "maya").lower()

        def point(a: float, b: float) -> tuple[float, float, float]:
            if coord == "maya":
                return (a, 0.0, b)
            return (a, b, 0.0)

        def draw_segment(p1: tuple[float, float, float], p2: tuple[float, float, float], pen: QPen) -> None:
            sx1, sy1, z1 = camera.project_world_to_screen(p1, float(w), float(h))
            sx2, sy2, z2 = camera.project_world_to_screen(p2, float(w), float(h))
            if z1 <= 0.11 and z2 <= 0.11:
                return
            if max(abs(sx1), abs(sx2), abs(sy1), abs(sy2)) > 100000:
                return
            painter.setPen(pen)
            painter.drawLine(QPointF(sx1, sy1), QPointF(sx2, sy2))

        grid_alpha = 38 if is_game_level else 95
        minor_pen = QPen(QColor(38, 58, 74, grid_alpha), 1)
        major_pen = QPen(QColor(78, 111, 137, min(125, grid_alpha + 34)), 1)
        axis_x_pen = QPen(QColor(135, 65, 65, min(135, grid_alpha + 42)), 1)
        axis_z_pen = QPen(QColor(65, 135, 85, min(135, grid_alpha + 42)), 1)
        limit = line_count * step
        for i in range(-line_count, line_count + 1):
            value = i * step
            pen = major_pen if i % 5 == 0 else minor_pen
            draw_segment(point(-limit, value), point(limit, value), axis_z_pen if i == 0 else pen)
            draw_segment(point(value, -limit), point(value, limit), axis_x_pen if i == 0 else pen)

    def _nice_grid_step(self, raw_step: float) -> float:
        raw = max(0.01, float(raw_step))
        power = 10.0 ** math.floor(math.log10(raw))
        normalized = raw / power
        if normalized <= 1.0:
            nice = 1.0
        elif normalized <= 2.0:
            nice = 2.0
        elif normalized <= 5.0:
            nice = 5.0
        else:
            nice = 10.0
        return nice * power

    def dcc_viewport_projection_rect(self) -> QRectF:
        w = float(max(1, self.width()))
        h = float(max(1, self.height()))
        source_aspect = 0.0
        if str(getattr(self.owner, "viewport_display_source", "") or "").lower() == "dcc":
            frame = getattr(self.owner, "_dcc_stream_frame", QImage())
            provider = str(getattr(self.owner, "active_dcc_view_provider", "") or "").lower()
            frame_provider = str(getattr(self.owner, "_dcc_stream_provider", "") or "").lower()
            if isinstance(frame, QImage) and not frame.isNull() and provider == frame_provider:
                source_aspect = float(frame.width()) / max(1.0, float(frame.height()))
        else:
            camera = getattr(self.owner, "viewport_camera", None)
            source_aspect = max(0.0, float(getattr(camera, "aspect_ratio", 0.0) or 0.0))
        if source_aspect <= 0.0:
            return QRectF(0.0, 0.0, w, h)
        target_aspect = w / h
        target = QRectF(0.0, 0.0, w, h)
        if source_aspect > target_aspect:
            target_height = w / max(1.0e-6, source_aspect)
            target.setY((h - target_height) * 0.5)
            target.setHeight(target_height)
        elif source_aspect < target_aspect:
            target_width = h * source_aspect
            target.setX((w - target_width) * 0.5)
            target.setWidth(target_width)
        return target

    def _draw_dcc_viewport_plate(self, painter: QPainter, w: int, h: int, provider: str) -> QRectF:
        frame = getattr(self.owner, "_dcc_stream_frame", QImage())
        frame_provider = str(getattr(self.owner, "_dcc_stream_provider", "") or "").lower()
        if isinstance(frame, QImage) and not frame.isNull() and frame_provider == str(provider or "").lower():
            target = self.dcc_viewport_projection_rect()
            painter.fillRect(0, 0, w, h, QColor(5, 8, 11))
            painter.drawImage(target, frame, QRectF(0.0, 0.0, float(frame.width()), float(frame.height())))
            return target
        painter.fillRect(0, 0, w, h, QColor(8, 11, 15))
        self._draw_viewport_backdrop(painter, w, h)
        return QRectF(0.0, 0.0, float(w), float(h))

    def _draw_dcc_context_template_markers(
        self,
        painter: QPainter,
        w: int,
        h: int,
        active_provider: str,
        camera: MayaViewportCamera,
        projection_rect: QRectF,
    ) -> None:
        snapshots = getattr(self.owner, "_dcc_scene_snapshots", {}) or {}
        proxy_objects = getattr(self.owner.mesh, "scene_proxy_objects", []) or []
        painter.setFont(QFont("Arial", 8, QFont.Bold))

        def project_shared(point: tuple[float, float, float]) -> tuple[float, float, float]:
            display = self.owner.shared_local_to_display_local(point)
            sx, sy, depth = camera.project_world_to_screen(
                display,
                max(1.0, projection_rect.width()),
                max(1.0, projection_rect.height()),
            )
            return sx + projection_rect.x(), sy + projection_rect.y(), depth

        def draw_cross_marker(sx: float, sy: float, color: QColor, label: str, radius: float = 8.0) -> None:
            painter.setPen(QPen(QColor(2, 6, 9, 210), 3))
            painter.drawLine(QPointF(sx - radius, sy), QPointF(sx + radius, sy))
            painter.drawLine(QPointF(sx, sy - radius), QPointF(sx, sy + radius))
            painter.setPen(QPen(color, 1))
            painter.drawLine(QPointF(sx - radius, sy), QPointF(sx + radius, sy))
            painter.drawLine(QPointF(sx, sy - radius), QPointF(sx, sy + radius))
            if label:
                painter.setPen(QPen(QColor(2, 6, 9, 220), 3))
                painter.drawText(int(sx + radius + 4), int(sy - 4), label[:32])
                painter.setPen(QPen(color, 1))
                painter.drawText(int(sx + radius + 4), int(sy - 4), label[:32])

        def kind_for_proxy(proxy: SceneProxyInstance | dict[str, Any]) -> str:
            values = " ".join(
                [
                    str(proxy.get("object_type") or ""),
                    str(proxy.get("type") or ""),
                    " ".join(str(item) for item in (proxy.get("shape_types") or [])),
                    str(proxy.get("name") or ""),
                ]
            ).lower()
            if any(token in values for token in ("joint", "skeleton", "bone", "ik", "constraint")):
                return "joint"
            if "follicle" in values:
                return "fol"
            if any(token in values for token in ("nurbssurface", "nurbs surface", "nurbscurve", "nurbs curve", "curve")):
                return "nurbs"
            if any(token in values for token in ("physics", "rigid", "collision", "collider", "body", "cloth")):
                return "phys"
            if "light" in values:
                return "light"
            if "camera" in values:
                return "cam"
            if "mesh" in values or str(proxy.get("representation") or "") == "mesh":
                return ""
            return "tmpl"

        for proxy in proxy_objects:
            if not isinstance(proxy, (dict, SceneProxyInstance)):
                continue
            provider = str(proxy.get("provider_id") or "").lower()
            provider_matches_active = (
                provider == active_provider
                or (":" not in active_provider and dcc_provider_base_key(provider) == dcc_provider_base_key(active_provider))
            )
            if not provider or provider_matches_active:
                continue
            if not bool(proxy.get("visible", True)):
                continue
            kind = kind_for_proxy(proxy)
            if not kind:
                continue
            center = proxy.get("center")
            if not isinstance(center, (list, tuple)) or len(center) < 3:
                continue
            sx, sy, depth = project_shared((float(center[0]), float(center[1]), float(center[2])))
            if depth <= 0.11:
                continue
            color = provider_view_colors(provider)[1]
            label = f"{kind}:{proxy.get('name') or proxy.get('native_id') or provider}"
            radius = 10.0 if kind in {"joint", "phys", "nurbs"} else 8.0
            draw_cross_marker(sx, sy, color, label, radius)

        for provider, snapshot in snapshots.items():
            provider_key = str(provider or "").lower()
            provider_matches_active = (
                provider_key == active_provider
                or (":" not in active_provider and dcc_provider_base_key(provider_key) == dcc_provider_base_key(active_provider))
            )
            if provider_matches_active:
                continue
            unit_linear = str(snapshot.get("unit_linear") or "")
            up_axis = str(snapshot.get("up_axis") or "")
            color = provider_view_colors(provider_key)[1]
            for cam in (snapshot.get("cameras") or [])[:80]:
                if not isinstance(cam, dict):
                    continue
                translation = cam.get("translation")
                if not isinstance(translation, (list, tuple)) or len(translation) < 3:
                    continue
                try:
                    shared = provider_world_to_view(
                        provider_key,
                        float(translation[0]),
                        float(translation[1]),
                        float(translation[2]),
                        unit_linear,
                        up_axis,
                    )
                except Exception:
                    continue
                sx, sy, depth = project_shared(shared)
                if depth <= 0.11:
                    continue
                draw_cross_marker(sx, sy, color, f"cam:{cam.get('name') or cam.get('native_id') or provider_key}", 9.0)

    def _draw_resolved_frame_strip(self, painter: QPainter, w: int, h: int) -> None:
        resolved_frames = getattr(self.owner, "_resolved_shaded_frames", {}) or {}
        if not getattr(self.owner, "show_resolved_shaded_frames", False):
            return
        if not resolved_frames:
            status = getattr(self.owner, "_resolved_shaded_status", "")
            if status:
                self._draw_pill(painter, 16, h - 44, status[:120], QColor(20, 31, 42, 210), QColor(125, 178, 205))
            return
        thumb_w = min(260, max(170, int(w * 0.19)))
        first_image = next((image for image in resolved_frames.values() if not image.isNull()), None)
        aspect = (float(first_image.height()) / max(1.0, float(first_image.width()))) if first_image is not None else 9.0 / 16.0
        thumb_h = max(90, min(190, int(thumb_w * aspect)))
        margin = 14
        x = w - thumb_w - margin
        y = margin + 24
        panel_h = (thumb_h + 30) * min(4, len(resolved_frames)) + 12
        painter.fillRect(QRectF(x - 10, y - 30, thumb_w + 20, panel_h), QColor(5, 9, 14, 185))
        painter.setPen(QPen(QColor(52, 88, 112, 185), 1))
        painter.drawRect(QRectF(x - 10, y - 30, thumb_w + 20, panel_h))
        painter.setFont(QFont("Arial", 8, QFont.Bold))
        painter.setPen(QPen(QColor(210, 235, 245)))
        painter.drawText(x, y - 12, "Resolved material frames")
        for provider, image in list(resolved_frames.items())[:4]:
            if image.isNull():
                continue
            image_aspect = float(image.height()) / max(1.0, float(image.width()))
            item_h = max(80, min(210, int(thumb_w * image_aspect)))
            painter.setPen(QPen(provider_view_colors(provider)[1], 1))
            painter.drawText(x, y + item_h + 14, provider)
            painter.drawImage(QRectF(x, y, thumb_w, item_h), image)
            painter.setPen(QPen(provider_view_colors(provider)[1], 1))
            painter.drawRect(x, y, thumb_w, item_h)
            y += item_h + 30

    def _draw_deformation_weight_overlay(self, painter: QPainter, w: int, h: int) -> None:
        combo = getattr(self.owner, "paint_target_combo", None)
        target = str(combo.currentData() or "color") if combo is not None else "color"
        if target == "color" or str(getattr(self.owner, "viewport_mode", "")) != "Paint":
            return
        maps = getattr(self.owner, "deformation_weight_maps", {}) or {}
        weight_map = maps.get(target)
        mesh = getattr(self.owner, "mesh", None)
        if weight_map is None or mesh is None or len(weight_map.values) != len(mesh.vertices):
            return
        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        projected = [
            camera.project_world_to_screen(
                self.owner.shared_local_to_display_local((vertex.x, vertex.y, vertex.z)),
                float(w),
                float(h),
            )
            for vertex in mesh.vertices
        ]
        faces = list(getattr(mesh, "faces", ()) or ())
        depth_order = sorted(
            (
                (sum(projected[index][2] for index in face) / len(face), face)
                for face in faces
                if len(face) >= 3 and min(face) >= 0 and max(face) < len(projected)
            ),
            reverse=True,
            key=lambda item: item[0],
        )
        painter.save()
        for _depth, face in depth_order:
            points = [projected[index] for index in face]
            if min(point[2] for point in points) <= camera.near_clip:
                continue
            amount = sum(weight_map.values[index] for index in face) / len(face)
            color = QColor(
                int(30 + 20 * amount),
                int(80 + 165 * amount),
                int(220 - 170 * amount),
                145,
            )
            painter.setPen(QPen(color.lighter(125), 1))
            painter.setBrush(QBrush(color))
            painter.drawPolygon(QPolygonF([QPointF(point[0], point[1]) for point in points]))
        painter.restore()

    def _draw_simulation_world(self, painter: QPainter, w: int, h: int) -> None:
        _draw_simulation_world(self.owner, painter, w, h)

    def _draw_viewport_hud(self, painter: QPainter, w: int, h: int) -> None:
        selected = getattr(self.owner, "_selected_scene_proxy", None)
        providers = ", ".join(getattr(self.owner, "_loaded_scene_providers", []) or ["local"])
        mode = getattr(self.owner, "viewport_mode", "Paint")
        shading = getattr(self.owner, "viewport_shading_mode", "Highlight")
        if str(getattr(self.owner, "viewport_display_source", "compiled") or "compiled").lower() == "dcc":
            wire = "wire9:on" if getattr(self.owner, "show_dcc_context_wire", True) else "wire9:off"
            shading = f"DCC:{getattr(self.owner, 'active_dcc_view_provider', '') or 'viewport'} {wire}"
        frame = int(getattr(self.owner, "_current_dcc_frame", 1) or 1)
        selected_name = "none"
        selected_provider = ""
        if isinstance(selected, (dict, SceneProxyInstance)):
            selected_name = str(selected.get("name") or selected.get("native_id") or "object")[:42]
            selected_provider = str(selected.get("provider_id") or "")
            selection_provider = getattr(self.owner, "selected_level_actor_proxies", None)
            selection_count = len(selection_provider()) if callable(selection_provider) else 1
            if selection_count > 1: selected_name = f"{selected_name} +{selection_count - 1}"
        orientation = str(getattr(self.owner, "transform_orientation_mode", "world") or "world").title()
        active_axis = str(getattr(self.owner, "active_transform_axis", "") or "free").upper()
        pivot_mode = str(getattr(self.owner, "transform_pivot_mode", "object") or "object").replace("_", " ").title()
        snap_target = str(getattr(self.owner, "_transient_snap_target", "") or (getattr(self.owner, "_transform_snap_settings", {}) or {}).get("target", "off")).title()
        pivot_edit = "  |  EDIT PIVOT" if bool(getattr(self.owner, "pivot_edit_mode", False)) else ""
        transform_suffix = f"  |  {orientation} {active_axis}  |  Pivot: {pivot_mode}  |  Snap: {snap_target}{pivot_edit}" if mode in {"Translate", "Rotate", "Scale"} else ""
        self._draw_pill(painter, 16, 14, f"{mode} / {shading}{transform_suffix}  |  frame {frame}  |  {providers}", QColor(8, 15, 22, 215), QColor(145, 215, 235))
        if selected_name != "none":
            color = provider_view_colors(selected_provider)[1]
            self._draw_pill(painter, 16, 46, f"Selected: {selected_provider}:{selected_name}", QColor(8, 15, 22, 215), color)
        counts = f"{len(getattr(self.owner.mesh, 'vertices', []) or [])} verts / {len(getattr(self.owner.mesh, 'faces', []) or [])} tris"
        paint_ms = float(getattr(self.owner, "_last_viewport_paint_ms", 0.0) or 0.0)
        total_ms = float(getattr(self.owner, "_last_frame_total_ms", 0.0) or 0.0)
        if total_ms > float(getattr(self.owner, "max_interactive_frame_sample_ms", MAX_INTERACTIVE_FRAME_SAMPLE_MS)):
            total_ms = 0.0
        sync_ms = float(getattr(self.owner, "_last_live_sample_ms", 0.0) or 0.0)
        if paint_ms > 0.0:
            counts += f"  |  draw {paint_ms:.0f} ms"
        if total_ms > 0.0:
            counts += f"  |  frame {total_ms:.0f} ms"
        if sync_ms > 0.0:
            counts += f"  |  sync {sync_ms:.0f} ms"
        self._draw_pill(painter, 16, h - 44, counts, QColor(8, 15, 22, 190), QColor(170, 195, 205))
        self._draw_perspective_guides(painter, w, h)
        self._draw_world_coord_handles(painter, w, h)

    def _draw_perspective_guides(self, painter: QPainter, w: int, h: int) -> None:
        if not getattr(self.owner, "shot_guides_enabled", False):
            return
        mode = str(getattr(self.owner, "shot_guide_mode", "Off") or "Off")
        if mode == "Off":
            return
        points = self.owner.shot_guide_points_for_view(float(w), float(h))
        active = self.owner.active_shot_guide_names()
        if not active:
            return

        colors = {
            "VP1": QColor(30, 155, 255, 190),
            "VP2": QColor(240, 140, 30, 190),
            "VP3": QColor(200, 60, 255, 190),
            "VP4": QColor(30, 220, 120, 190),
            "VP5": QColor(255, 40, 120, 210),
            "VP6": QColor(255, 210, 40, 190),
        }

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        density = 12

        def draw_ray_fan(name: str) -> None:
            point = points.get(name)
            if point is None:
                return
            color = QColor(colors.get(name, QColor(125, 210, 235)))
            color.setAlpha(115)
            painter.setPen(QPen(color, 1, Qt.DashLine))
            for index in range(max(6, density)):
                angle = (math.pi * 2.0 / float(max(6, density))) * index
                end = QPointF(point.x() + math.cos(angle) * 6000.0, point.y() + math.sin(angle) * 6000.0)
                painter.drawLine(point, end)

        if mode.startswith("1-Point"):
            draw_ray_fan("VP1")
        elif mode.startswith(("2-Point", "3-Point")):
            vp1 = points.get("VP1")
            vp2 = points.get("VP2")
            if vp1 and vp2:
                painter.setPen(QPen(QColor(22, 242, 106, 210), 2, Qt.SolidLine))
                painter.drawLine(vp1, vp2)
            draw_ray_fan("VP1")
            draw_ray_fan("VP2")
            if mode.startswith("3-Point"):
                draw_ray_fan("VP3")
        else:
            center = points.get("VP5") or QPointF(w * 0.5, h * 0.5)
            vp_names = ["VP1", "VP2", "VP3", "VP4"]
            painter.setPen(QPen(QColor(22, 242, 106, 145), 1, Qt.DashLine))
            for name in vp_names:
                if name in points:
                    painter.drawLine(center, points[name])
            rx = max(1.0, (abs(center.x() - points.get("VP1", center).x()) + abs(points.get("VP2", center).x() - center.x())) * 0.5)
            ry = max(1.0, (abs(center.y() - points.get("VP3", center).y()) + abs(points.get("VP4", center).y() - center.y())) * 0.5)
            painter.setPen(QPen(QColor(255, 40, 120, 125), 1.5, Qt.DotLine))
            painter.drawEllipse(center, rx, ry)
            for index in range(12):
                angle = math.pi * index / 12.0
                p1 = QPointF(center.x() - math.cos(angle) * rx, center.y() - math.sin(angle) * ry)
                p2 = QPointF(center.x() + math.cos(angle) * rx, center.y() + math.sin(angle) * ry)
                painter.drawLine(p1, p2)
            if mode.startswith("6-Point") and "VP6" in points:
                painter.setPen(QPen(QColor(255, 210, 40, 185), 1.5, Qt.SolidLine))
                painter.drawLine(center, points["VP6"])

        painter.setFont(QFont("Arial", 8, QFont.Bold))
        for name in active:
            point = points.get(name)
            if point is None:
                continue
            color = colors.get(name, QColor(220, 240, 245))
            painter.setPen(QPen(QColor(0, 0, 0, 210), 4))
            painter.drawEllipse(point, 8, 8)
            painter.setPen(QPen(color, 2))
            painter.setBrush(QBrush(QColor(5, 11, 18, 185)))
            painter.drawEllipse(point, 8, 8)
            painter.setPen(QPen(color, 1))
            painter.drawText(QRectF(point.x() + 11, point.y() - 10, 120, 20), Qt.AlignLeft | Qt.AlignVCenter, name)

        solved = getattr(self.owner, "last_shot_guide_solution", None)
        if isinstance(solved, dict) and solved.get("projection_model"):
            camera = solved.get("camera_settings") or {}
            text = f"{solved.get('projection_model')}  FOV {float(camera.get('fov_degrees', 0.0)):.1f}  conf {float(solved.get('confidence', 0.0)):.0%}"
            self._draw_pill(painter, 16, 78, text, QColor(8, 15, 22, 210), QColor(255, 210, 40))
        painter.restore()

    def _draw_world_coord_handles(self, painter: QPainter, w: int, h: int) -> None:
        camera = getattr(self.owner, "viewport_camera", MayaViewportCamera())
        _forward, cam_right, cam_up = camera.view_axes()
        origin = QPointF(float(w) - 76.0, float(h) - 76.0)
        axis_len = 42.0
        axes = [
            ("X", (1.0, 0.0, 0.0), QColor(240, 78, 78)),
            ("Y", (0.0, 1.0, 0.0), QColor(95, 225, 120)),
            ("Z", (0.0, 0.0, 1.0), QColor(88, 145, 255)),
        ]
        projected = []
        for label, axis, color in axes:
            sx = _vec_dot(axis, cam_right)
            sy = -_vec_dot(axis, cam_up)
            depth = _vec_dot(axis, _vec_sub(camera.target, camera.eye))
            projected.append((depth, label, sx, sy, color))
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(QPen(QColor(2, 8, 12, 220), 1))
        painter.setBrush(QBrush(QColor(5, 12, 18, 185)))
        painter.drawEllipse(QRectF(origin.x() - 48, origin.y() - 48, 96, 96))
        for _depth, label, sx, sy, color in sorted(projected, key=lambda item: item[0]):
            end = QPointF(origin.x() + sx * axis_len, origin.y() + sy * axis_len)
            painter.setPen(QPen(QColor(0, 0, 0, 190), 4))
            painter.drawLine(origin, end)
            painter.setPen(QPen(color, 2))
            painter.drawLine(origin, end)
            painter.setBrush(QBrush(color))
            painter.drawEllipse(QRectF(end.x() - 4, end.y() - 4, 8, 8))
            painter.setFont(QFont("Arial", 9, QFont.Bold))
            painter.setPen(QPen(QColor(2, 6, 9, 230), 3))
            painter.drawText(int(end.x() + 7), int(end.y() + 4), label)
            painter.setPen(QPen(color, 1))
            painter.drawText(int(end.x() + 7), int(end.y() + 4), label)
        painter.setBrush(QBrush(QColor(225, 235, 240)))
        painter.setPen(QPen(QColor(2, 8, 12, 220), 1))
        painter.drawEllipse(QRectF(origin.x() - 3, origin.y() - 3, 6, 6))

    def _draw_pill(self, painter: QPainter, x: int, y: int, text: str, fill: QColor, pen: QColor) -> None:
        painter.setFont(QFont("Arial", 8, QFont.Bold))
        metrics = painter.fontMetrics()
        width = min(max(130, metrics.horizontalAdvance(text) + 22), max(160, self.width() - 32))
        rect = QRectF(x, y, width, 24)
        painter.setPen(QPen(pen, 1))
        painter.setBrush(QBrush(fill))
        painter.drawRoundedRect(rect, 5, 5)
        painter.setPen(QPen(pen, 1))
        painter.drawText(QRectF(x + 10, y + 2, width - 18, 20), Qt.AlignVCenter | Qt.AlignLeft, text)


    def keyPressEvent(self, event):
        key = event.key()
        mode = str(getattr(self.owner, "viewport_mode", "Selection") or "Selection")
        if key == Qt.Key_Escape:
            if mode in {"Vertex", "Edge", "Face"}:
                self.owner.clear_mesh_component_selection()
                self.update()
                return
        if key == Qt.Key_A and (event.modifiers() & Qt.ControlModifier):
            if mode in {"Vertex", "Edge", "Face"}:
                if event.modifiers() & Qt.ShiftModifier:
                    self.owner.clear_mesh_component_selection()
                else:
                    self.owner.select_all_mesh_components(mode)
                self.update()
                return
        if event.matches(QKeySequence.Undo):
            if hasattr(self.owner, "undo_viewer_action"):
                self.owner.undo_viewer_action()
            return
        if event.matches(QKeySequence.Redo):
            if hasattr(self.owner, "redo_viewer_action"):
                self.owner.redo_viewer_action()
            return
        if key == Qt.Key_M and (event.modifiers() & Qt.ControlModifier) and (event.modifiers() & Qt.ShiftModifier):
            if hasattr(self.owner, "clear_all_syncsketch_markups"):
                self.owner.clear_all_syncsketch_markups()
            return
        if key == Qt.Key_M and (event.modifiers() & Qt.ControlModifier):
            if hasattr(self.owner, "toggle_syncsketch_markup_mode"):
                self.owner.toggle_syncsketch_markup_mode()
            return
        if key == Qt.Key_H and (event.modifiers() & Qt.ControlModifier):
            if hasattr(self.owner, "show_all_level_actors"):
                self.owner.show_all_level_actors()
            return
        if key == Qt.Key_H and (event.modifiers() & Qt.ShiftModifier):
            if hasattr(self.owner, "isolate_selected_level_actors"):
                self.owner.isolate_selected_level_actors()
            return
        if key == Qt.Key_H and not event.modifiers():
            if hasattr(self.owner, "hide_selected_level_actors"):
                self.owner.hide_selected_level_actors()
            return
        if key in {Qt.Key_Q, Qt.Key_W, Qt.Key_E, Qt.Key_S, Qt.Key_R, Qt.Key_K} and (
            event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
        ):
            super().keyPressEvent(event)
            return
        if key == Qt.Key_K and event.isAutoRepeat():
            event.accept()
            return
        if key == Qt.Key_B:
            self.owner.is_b_key_held = True
            self.is_b_key_held = True
            self.b_center_pos = getattr(self.owner, 'current_mouse_pos', None)
            self.b_initial_radius = float(self.owner.brush_size)
            self.setCursor(Qt.SizeHorCursor)
            self.update()
        elif key == Qt.Key_Q:
            # Maya Q Key = Selection Mode
            if hasattr(self.owner, "set_viewport_interaction_mode"):
                self.owner.set_viewport_interaction_mode("Selection")
            else:
                self.owner.viewport_mode = "Selection"
                self.setCursor(Qt.ArrowCursor)
            self.update()
        elif key == Qt.Key_W:
            # Maya W Key = Translate Mode
            if hasattr(self.owner, "set_viewport_interaction_mode"):
                self.owner.set_viewport_interaction_mode("Translate")
            else:
                self.owner.viewport_mode = "Translate"
                self.setCursor(Qt.ArrowCursor)
            self.update()
        elif key == Qt.Key_E:
            # Maya E Key = Rotate Mode
            if hasattr(self.owner, "set_viewport_interaction_mode"):
                self.owner.set_viewport_interaction_mode("Rotate")
            else:
                self.owner.viewport_mode = "Rotate"
                self.setCursor(Qt.ArrowCursor)
            self.update()
        elif key in (Qt.Key_S, Qt.Key_R):
            # S is the DCC viewer's scale shortcut; keep R as an existing alias.
            if hasattr(self.owner, "set_viewport_interaction_mode"):
                self.owner.set_viewport_interaction_mode("Scale")
            else:
                self.owner.viewport_mode = "Scale"
                self.setCursor(Qt.ArrowCursor)
            self.update()
        elif key == Qt.Key_K:
            if hasattr(self.owner, "key_selected_scene_element"):
                self.owner.key_selected_scene_element()
            self.update()
        elif key in (Qt.Key_D, Qt.Key_Insert):
            if hasattr(self.owner, "toggle_transform_pivot_edit"):
                self.owner.toggle_transform_pivot_edit()
            self.update()
        elif key == Qt.Key_X and mode == "Translate":
            self.owner._transient_snap_target = "grid"
            if hasattr(self.owner, "update_viewport_status"): self.owner.update_viewport_status()
            self.update()
        elif key == Qt.Key_V and mode == "Translate":
            self.owner._transient_snap_target = "point"
            if hasattr(self.owner, "update_viewport_status"): self.owner.update_viewport_status()
            self.update()
        elif key == Qt.Key_C and mode == "Translate":
            self.owner._transient_snap_target = "curve"
            if hasattr(self.owner, "update_viewport_status"): self.owner.update_viewport_status()
            self.update()
        elif key == Qt.Key_P:
            # Maya P Key = Paint Mode
            if hasattr(self.owner, "set_viewport_interaction_mode"):
                self.owner.set_viewport_interaction_mode("Paint")
            else:
                self.owner.viewport_mode = "Paint"
                self.setCursor(Qt.CrossCursor)
            self.update()
        elif key == Qt.Key_F8:
            self.owner.set_viewport_interaction_mode("Vertex")
            self.update()
        elif key == Qt.Key_F9:
            self.owner.set_viewport_interaction_mode("Edge")
            self.update()
        elif key == Qt.Key_F10:
            self.owner.set_viewport_interaction_mode("Face")
            self.update()
        elif key == Qt.Key_1:
            if hasattr(self.owner, "set_dcc_viewport_display"):
                self.owner.set_dcc_viewport_display("maya")
            self.update()
        elif key == Qt.Key_2:
            if hasattr(self.owner, "set_dcc_viewport_display"):
                self.owner.set_dcc_viewport_display("unreal")
            self.update()
        elif key == Qt.Key_3:
            if hasattr(self.owner, "set_dcc_viewport_display"):
                self.owner.set_dcc_viewport_display("blender")
            self.update()
        elif key == Qt.Key_4:
            if hasattr(self.owner, "set_viewport_display_preset"):
                self.owner.set_viewport_display_preset("wire")
            self.update()
        elif key == Qt.Key_5:
            if hasattr(self.owner, "set_viewport_display_preset"):
                self.owner.set_viewport_display_preset("solid")
            self.update()
        elif key == Qt.Key_6:
            if hasattr(self.owner, "set_viewport_display_preset"):
                self.owner.set_viewport_display_preset("shader")
            self.update()
        elif key == Qt.Key_9:
            if hasattr(self.owner, "toggle_dcc_context_wire"):
                self.owner.toggle_dcc_context_wire()
            self.update()
        elif key in (Qt.Key_F, Qt.Key_A):
            if key == Qt.Key_F and hasattr(self.owner, "focus_selected_scene_element"):
                self.owner.focus_selected_scene_element()
            elif hasattr(self.owner, "frame_mesh_camera"):
                self.owner.frame_mesh_camera()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_B:
            self.owner.is_b_key_held = False
            self.is_b_key_held = False
            if hasattr(self.owner, "refresh_viewport_cursor"):
                self.owner.refresh_viewport_cursor()
            else:
                self.setCursor(Qt.CrossCursor)
            self.update()
        elif event.key() in (Qt.Key_X, Qt.Key_V, Qt.Key_C):
            self.owner._transient_snap_target = ""
            if hasattr(self.owner, "update_viewport_status"): self.owner.update_viewport_status()
            self.update()
        else:
            super().keyReleaseEvent(event)

    def _world_production_stroke(self, position: QPointF, erase: bool) -> bool:
        visualization = getattr(self.owner, "_tc_world_visualization", None)
        callback = getattr(self.owner, "_tc_world_brush_callback", None)
        if not isinstance(visualization, dict) or not callable(callback):
            return False
        if str(visualization.get("kind") or "") not in {"terrain", "foliage"}:
            return False
        panel_width = min(420.0, max(220.0, self.width() * 0.34)); panel_height = min(310.0, max(170.0, self.height() * 0.38))
        content = QRectF(self.width() - panel_width - 6.0, self.height() - panel_height - 14.0,
                         panel_width - 20.0, panel_height - 38.0)
        if not content.contains(position):
            return False
        u = (position.x() - content.left()) / max(1.0, content.width())
        v = (position.y() - content.top()) / max(1.0, content.height())
        callback(max(0.0, min(1.0, u)), max(0.0, min(1.0, v)), bool(erase))
        self.update()
        return True

    def mousePressEvent(self, event):
        self.setFocus()
        self.owner.last_mouse_pos = event.position()
        mods = event.modifiers()
        btn = event.button()

        if btn in {Qt.LeftButton, Qt.RightButton} and self._world_production_stroke(event.position(), btn == Qt.RightButton):
            self._world_production_drag = True
            return

        if (
            btn == Qt.LeftButton
            and not (mods & Qt.AltModifier)
            and getattr(self.owner, "_fx_manipulator_emitter_id", "")
            and self.owner.begin_fx_emitter_drag(event.position())
        ):
            self.setCursor(Qt.ClosedHandCursor)
            self.update()
            return

        if btn == Qt.LeftButton:
            joint_handle = self.owner.hit_test_physics_joint_handle(
                event.position(), float(self.width()), float(self.height())
            )
            if joint_handle:
                self.owner.begin_physics_joint_handle_drag(joint_handle, event.position())
                self.setCursor(Qt.ClosedHandCursor)
                self.update()
                return

        if getattr(self.owner, 'is_b_key_held', False):
            # Holding B disables surface painting and enters pure brush radius resizing
            self.owner.is_resizing_brush = True
            self.owner.is_painting = False
            self.setCursor(Qt.SizeHorCursor)
            return

        if btn == Qt.LeftButton and getattr(self.owner, "shot_guides_enabled", False):
            hit = self.owner.hit_test_shot_guide_handle(event.position(), float(self.width()), float(self.height()))
            if hit:
                self.owner._active_shot_guide_handle = hit
                if hasattr(self.owner, "refresh_viewport_cursor"):
                    self.owner.refresh_viewport_cursor()
                else:
                    self.setCursor(Qt.SizeAllCursor)
                self.update()
                return

        if btn == Qt.LeftButton and (mods & Qt.AltModifier):
            # Maya Orbit (Alt + Left Click Drag)
            self.owner.is_orbiting = True
            self.setCursor(Qt.ClosedHandCursor)
        elif btn == Qt.MiddleButton and (mods & Qt.AltModifier):
            # Maya Track (Alt + Middle Mouse Drag)
            self.owner.is_panning = True
            self.setCursor(Qt.SizeAllCursor)
        elif btn == Qt.RightButton and (mods & Qt.AltModifier):
            # Maya Zoom (Alt + Right Click Drag)
            self.owner.is_zooming = True
            self.owner._suppress_next_context_menu = True
            self.setCursor(Qt.SizeVerCursor)
        elif btn == Qt.LeftButton:
            mode = getattr(self.owner, "viewport_mode", "")
            if mode in {"Vertex", "Edge", "Face"}:
                self.owner._component_marquee_start = QPointF(event.position())
                self.owner._component_marquee_current = QPointF(event.position())
                self.owner._component_marquee_mode = mode
                self.owner._component_marquee_modifiers = mods
                self.owner._component_marquee_dragging = False
                self.owner.select_mesh_component_at_viewport_position(event.position(), mode, mods)
                self.update()
                return
            if mode == "Paint" and getattr(self.owner, "syncsketch_markup_enabled", False):
                if mods & Qt.ControlModifier:
                    self.owner.begin_syncsketch_markup_erase(event.position())
                else:
                    self.owner.begin_syncsketch_markup_stroke(event.position())
                self.setCursor(Qt.CrossCursor)
                self.update()
                return
            # In a live DCC plate a control curve can overlap the manipulator.
            # Give the selected object's handle first chance to start a drag.
            if mode in {"Translate", "Rotate", "Scale"}:
                axis = self.owner.hit_test_transform_gizmo_axis(event.position())
                if axis:
                    selected_proxy = getattr(self.owner, "_selected_scene_proxy", None)
                    entity_lookup = getattr(self.owner, "_runtime_entity_for_proxy", None)
                    selected_entity = entity_lookup(selected_proxy) if callable(entity_lookup) else None
                    if isinstance(selected_entity, dict) and bool(selected_entity.get("editor_locked", False)):
                        self.owner._resolved_shaded_status = "Selected actor is locked. Unlock it before transforming."
                        self.owner.update_viewport_status(); self.update(); return
                    self.owner.push_viewer_undo_state(f"{mode} {axis}")
                    self.owner.active_transform_axis = axis
                    self.owner.hover_transform_axis = axis
                    self.owner.is_transform_dragging = True
                    self.owner._transform_drag_start_pos = event.position()
                    self.owner._transform_drag_last_pos = event.position()
                    begin_drag = getattr(self.owner, "begin_selected_proxy_transform_drag", None)
                    if callable(begin_drag):
                        begin_drag()
                    if hasattr(self.owner, "refresh_viewport_cursor"):
                        self.owner.refresh_viewport_cursor()
                    else:
                        self.setCursor(Qt.SizeAllCursor)
                    self.update()
                    return
            active_provider = str(getattr(self.owner, "active_dcc_view_provider", "") or "").lower()
            if (
                str(getattr(self.owner, "viewport_display_source", "compiled") or "compiled").lower() == "dcc"
                and active_provider
            ):
                def active_control(proxy: SceneProxyInstance | dict[str, Any]) -> bool:
                    proxy_provider = str(proxy.get("provider_id") or "").lower()
                    provider_matches = (
                        proxy_provider == active_provider
                        or (
                            ":" not in active_provider
                            and dcc_provider_base_key(proxy_provider) == dcc_provider_base_key(active_provider)
                        )
                    )
                    return provider_matches and not scene_proxy_draws_filled_surface(proxy)

                proxy = self.owner.proxy_at_viewport_position(
                    event.position(),
                    max_distance_px=28.0,
                    candidate_filter=active_control,
                )
                if proxy:
                    selector = getattr(self.owner, "select_level_actor_proxy", None)
                    if callable(selector):
                        selector(proxy)
                    else:
                        self.owner._selected_scene_proxy = proxy
                    self.owner.update_instance_details_panel()
                    self.owner.update_viewport_status()
                    if scene_proxy_uses_live_source(proxy):
                        QTimer.singleShot(0, self.owner.select_selected_proxy_in_source)
                    self.update()
                    return
            if mode in {"Translate", "Rotate", "Scale"}:
                proxy = self.owner.proxy_at_viewport_position(event.position(), max_distance_px=28.0)
                if proxy:
                    selector = getattr(self.owner, "select_level_actor_proxy", None)
                    if callable(selector): selector(proxy, additive=bool(mods & Qt.ShiftModifier), toggle=bool(mods & Qt.ControlModifier))
                    else: self.owner._selected_scene_proxy = proxy
                    self.owner.active_transform_axis = ""
                    self.owner.hover_transform_axis = ""
                    self.owner.update_instance_details_panel()
                    self.owner.update_viewport_status()
                    if scene_proxy_uses_live_source(proxy):
                        QTimer.singleShot(0, self.owner.select_selected_proxy_in_source)
                    if hasattr(self.owner, "refresh_viewport_cursor"):
                        self.owner.refresh_viewport_cursor()
                    else:
                        self.setCursor(Qt.ArrowCursor)
                    self.update()
                    return
                return
            if mode == "Selection":
                proxy = self.owner.proxy_at_viewport_position(event.position(), max_distance_px=28.0)
                if proxy:
                    selector = getattr(self.owner, "select_level_actor_proxy", None)
                    if callable(selector): selector(proxy, additive=bool(mods & Qt.ShiftModifier), toggle=bool(mods & Qt.ControlModifier))
                    else: self.owner._selected_scene_proxy = proxy
                    self.owner.active_transform_axis = ""
                    self.owner.hover_transform_axis = ""
                    self.owner.update_instance_details_panel()
                    self.owner.update_viewport_status()
                    if scene_proxy_uses_live_source(proxy):
                        QTimer.singleShot(0, self.owner.select_selected_proxy_in_source)
                else:
                    selector = getattr(self.owner, "select_level_actor_proxy", None)
                    if callable(selector) and not (mods & (Qt.ShiftModifier | Qt.ControlModifier)): selector(None)
                    elif not callable(selector): self.owner._selected_scene_proxy = None
                    self.owner.active_transform_axis = ""
                    self.owner.hover_transform_axis = ""
                    self.owner.update_instance_details_panel()
                    self.owner.update_viewport_status()
                if hasattr(self.owner, "refresh_viewport_cursor"):
                    self.owner.refresh_viewport_cursor()
                else:
                    self.setCursor(Qt.ArrowCursor)
                self.update()
                return
            # Standard 3D Surface Paint
            self.owner.push_viewer_undo_state("Paint stroke")
            self.owner._last_paint_hit = None
            self.owner._last_paint_screen_pos = None
            self.setCursor(Qt.CrossCursor)
            self.owner._paint_at_viewport_position(event.position())
            brush_name = self.owner.medium_combo.currentText() if getattr(self.owner, "medium_combo", None) is not None else ""
            self.owner.is_painting = brush_name != "FillBucket"

    def mouseMoveEvent(self, event):
        self.owner.current_mouse_pos = event.position()

        if getattr(self, "_world_production_drag", False) and event.buttons() & (Qt.LeftButton | Qt.RightButton):
            self._world_production_stroke(event.position(), bool(event.buttons() & Qt.RightButton))
            return

        marquee_start = getattr(self.owner, "_component_marquee_start", None)
        if marquee_start is not None and (event.buttons() & Qt.LeftButton):
            self.owner._component_marquee_current = QPointF(event.position())
            delta = event.position() - marquee_start
            if abs(delta.x()) + abs(delta.y()) >= 5.0:
                self.owner._component_marquee_dragging = True
            self.update()
            return

        if getattr(self.owner, "_fx_emitter_drag", None):
            self.owner.update_fx_emitter_drag(event.position())
            self.setCursor(Qt.ClosedHandCursor)
            self.update()
        elif getattr(self.owner, "_active_physics_joint_handle", None):
            self.owner.update_physics_joint_handle_drag(
                event.position(), float(self.width()), float(self.height())
            )
            self.setCursor(Qt.ClosedHandCursor)
            self.update()
        elif getattr(self.owner, 'is_b_key_held', False) or getattr(self.owner, 'is_resizing_brush', False):
            # Pure Maya B + Left Click Drag brush sizing without painting
            delta_x = event.position().x() - self.owner.last_mouse_pos.x()
            new_size = max(1, min(300, int(self.owner.brush_size + delta_x * 0.5)))
            self.owner.brush_size = new_size
            if hasattr(self.owner, 'size_spin'):
                self.owner.size_spin.setValue(new_size)
            self.owner.last_mouse_pos = event.position()
            self.owner.schedule_paint_canvas_update(interval_ms=16)
        elif getattr(self.owner, 'is_panning', False):
            # Maya Pan Track
            delta = event.position() - self.owner.last_mouse_pos
            self.owner.last_mouse_pos = event.position()
            self.owner.viewport_camera.track(delta.x(), delta.y(), float(self.width()), float(self.height()))
            self.owner.schedule_dcc_camera_drive("pan")
            self.owner.schedule_paint_canvas_update(interval_ms=16)
        elif getattr(self.owner, 'is_zooming', False):
            # Maya Zoom Dolly
            delta = event.position() - self.owner.last_mouse_pos
            self.owner.last_mouse_pos = event.position()
            self.owner.dolly_camera(delta.y())
            self.owner.schedule_dcc_camera_drive("dolly")
            self.owner.schedule_paint_canvas_update(interval_ms=16)
        elif getattr(self.owner, 'is_orbiting', False):
            # Maya Orbit Tumble
            delta = event.position() - self.owner.last_mouse_pos
            self.owner.last_mouse_pos = event.position()
            dx = delta.x()
            dy = delta.y()
            if event.modifiers() & Qt.ShiftModifier:
                if abs(dx) >= abs(dy):
                    dy = 0.0
                else:
                    dx = 0.0
            if bool(getattr(self.owner, "invert_orbit_x", False)):
                dx = -dx
            if bool(getattr(self.owner, "invert_orbit_y", False)):
                dy = -dy
            self.owner.viewport_camera.tumble(dx, dy)
            self.owner.schedule_dcc_camera_drive("orbit")
            self.owner.schedule_paint_canvas_update(interval_ms=16)
        elif getattr(self.owner, 'is_transform_dragging', False):
            ctrl_snap = bool(event.modifiers() & Qt.ControlModifier)
            if ctrl_snap and not str(getattr(self.owner, "_transient_snap_target", "") or ""):
                self.owner._transient_snap_target = "increment"
                self.owner._ctrl_transform_snap_active = True
            elif not ctrl_snap and bool(getattr(self.owner, "_ctrl_transform_snap_active", False)):
                self.owner._transient_snap_target = ""
                self.owner._ctrl_transform_snap_active = False
            delta = event.position() - self.owner._transform_drag_last_pos
            self.owner._transform_drag_last_pos = event.position()
            snap_settings = dict(getattr(self.owner, "_transform_snap_settings", {}) or {})
            snap_target = str(
                getattr(self.owner, "_transient_snap_target", "")
                or (snap_settings.get("target") if snap_settings.get("enabled", False) else "")
                or ""
            ).casefold()
            snapped_to_scene = False
            if snap_target in {"point", "vertex", "curve"}:
                snap_preview = getattr(self.owner, "preview_snap_selected_proxy_to_viewport_target", None)
                if callable(snap_preview):
                    snapped_to_scene = bool(snap_preview(event.position(), snap_target))
            if not snapped_to_scene:
                self.owner.preview_selected_proxy_transform_from_screen_delta(delta.x(), delta.y())
            self.owner.schedule_paint_canvas_update(interval_ms=16)
        elif getattr(self.owner, "_active_shot_guide_handle", ""):
            self.owner.move_shot_guide_handle(
                str(self.owner._active_shot_guide_handle),
                event.position(),
                float(self.width()),
                float(self.height()),
            )
            self.owner.schedule_paint_canvas_update(interval_ms=16)
        elif getattr(self.owner, 'is_painting', False):
            # Surface Paint Stroke
            self.owner._paint_at_viewport_position(event.position())
        elif getattr(self.owner, "is_syncsketch_markup_drawing", False):
            self.owner.extend_syncsketch_markup_stroke(event.position())
            self.update()
        elif getattr(self.owner, "_syncsketch_markup_erase_active", False):
            self.owner.erase_syncsketch_markup_at(event.position())
            self.update()
        else:
            emitter_handle = self.owner.fx_emitter_screen_handle() if getattr(
                self.owner, "_fx_manipulator_emitter_id", ""
            ) else None
            if emitter_handle is not None:
                screen = emitter_handle["screen"]
                if math.hypot(
                    float(event.position().x() - screen.x()), float(event.position().y() - screen.y())
                ) <= 28.0:
                    self.setCursor(Qt.OpenHandCursor)
                    self.update()
                    return
            joint_handle = self.owner.hit_test_physics_joint_handle(
                event.position(), float(self.width()), float(self.height())
            )
            if joint_handle:
                self.setCursor(Qt.OpenHandCursor)
                self.update()
                return
            if getattr(self.owner, "viewport_mode", "") in {"Translate", "Rotate", "Scale"}:
                axis = self.owner.hit_test_transform_gizmo_axis(event.position())
                self.owner.hover_transform_axis = axis
                if hasattr(self.owner, "refresh_viewport_cursor"):
                    self.owner.refresh_viewport_cursor(hover_axis=axis)
                else:
                    self.setCursor(Qt.SizeAllCursor if axis else Qt.ArrowCursor)
            else:
                self.owner.hover_transform_axis = ""
                if hasattr(self.owner, "refresh_viewport_cursor"):
                    self.owner.refresh_viewport_cursor()
                else:
                    self.setCursor(Qt.CrossCursor)
            self.update()

    def mouseReleaseEvent(self, event):
        if getattr(self, "_world_production_drag", False):
            self._world_production_drag = False
            return
        if getattr(self.owner, "_component_marquee_start", None) is not None:
            if getattr(self.owner, "_component_marquee_dragging", False):
                self.owner.select_mesh_components_in_viewport_rectangle(
                    self.owner._component_marquee_start,
                    getattr(self.owner, "_component_marquee_current", event.position()),
                    str(getattr(self.owner, "_component_marquee_mode", "Vertex")),
                    getattr(self.owner, "_component_marquee_modifiers", Qt.NoModifier),
                )
            self.owner._component_marquee_start = None
            self.owner._component_marquee_current = None
            self.owner._component_marquee_dragging = False
            self.update()
        navigated = bool(self.owner.is_orbiting or self.owner.is_panning or self.owner.is_zooming)
        if getattr(self.owner, "_active_physics_joint_handle", None):
            self.owner.end_physics_joint_handle_drag(commit=True)
        if getattr(self.owner, "_fx_emitter_drag", None):
            self.owner.end_fx_emitter_drag()
        self.owner.is_orbiting = False
        self.owner.is_painting = False
        self.owner.is_panning = False
        self.owner.is_zooming = False
        if navigated:
            self.owner.mark_scene_dirty()
        if hasattr(self.owner, "schedule_paint_canvas_update"):
            self.owner.schedule_paint_canvas_update(force=True)
        transform_was_dragging = bool(getattr(self.owner, "is_transform_dragging", False))
        # Release the interactive frame-budget lock before dispatching the
        # commit.  The commit is asynchronous and its targeted sample is then
        # free to start as soon as the DCC acknowledges the edit.
        self.owner.is_transform_dragging = False
        if transform_was_dragging:
            self.owner.commit_selected_proxy_transform()
            end_drag = getattr(self.owner, "end_selected_proxy_transform_drag", None)
            if callable(end_drag):
                end_drag()
        if getattr(self.owner, "is_syncsketch_markup_drawing", False):
            self.owner.end_syncsketch_markup_stroke()
        if getattr(self.owner, "_syncsketch_markup_erase_active", False):
            self.owner.end_syncsketch_markup_erase()
        self.owner._active_shot_guide_handle = ""
        self.owner.active_transform_axis = ""
        if bool(getattr(self.owner, "_ctrl_transform_snap_active", False)):
            self.owner._transient_snap_target = ""
            self.owner._ctrl_transform_snap_active = False
        self.owner.is_resizing_brush = False
        self.owner._last_paint_hit = None
        self.owner._last_paint_screen_pos = None
        if hasattr(self.owner, "refresh_viewport_cursor"):
            self.owner.refresh_viewport_cursor()
        else:
            self.setCursor(Qt.CrossCursor)
        self.owner.schedule_resolved_shaded_refresh("navigation released")

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta:
            self.owner.dolly_camera(-delta / 24.0)
            self.owner.mark_scene_dirty()
            self.owner.schedule_dcc_camera_drive("wheel dolly")
            self.owner.schedule_resolved_shaded_refresh("wheel dolly")
            self.update()
            event.accept()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event):
        """Mode-aware polygon marking menu plus texture/material utilities."""
        if (event.modifiers() & Qt.AltModifier) or getattr(self.owner, "_suppress_next_context_menu", False):
            self.owner._suppress_next_context_menu = False
            event.ignore()
            return
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { background:#080d14; color:#ddffe9; border:1px solid #12324a; } QMenu::item:selected { background:#12324a; color:#16f26a; }")

        self._populate_polygon_marking_menu(menu)
        menu.addSeparator()

        action_show_in_editor = menu.addAction("Show Face / UV Island in Image Editor")
        action_paint_face = menu.addAction("Paint Active Color on Selected Face")
        action_inspect_uv = menu.addAction("Inspect Polygon UV Bounds")
        menu.addSeparator()
        action_sync_dcc = menu.addAction("Sync Material Asset to Active DCC")

        pos = event.pos()
        chosen = menu.exec_(self.mapToGlobal(pos))

        if chosen == action_show_in_editor:
            self.owner.show_face_in_image_editor(pos)
        elif chosen == action_paint_face:
            self.owner._paint_at_viewport_position(pos)
        elif chosen == action_inspect_uv:
            u = pos.x() / float(self.width())
            v = pos.y() / float(self.height())
            QMessageBox.information(self, "Polygon UV Inspection", f"Selected 3D Face UV Coordinates: U={u:.4f}, V={v:.4f}")
        elif chosen == action_sync_dcc:
            self.owner.bake_and_sync_textures()

    def _populate_polygon_marking_menu(self, menu: QMenu) -> None:
        """Add Maya-style component modes and context-sensitive modeling actions."""
        owner = self.owner
        mode = str(getattr(owner, "viewport_mode", "Selection") or "Selection")
        mode_menu = menu.addMenu("Component Mode")
        for label in ("Selection", "Vertex", "Edge", "Face"):
            action = mode_menu.addAction(("✓  " if mode == label else "") + label)
            action.triggered.connect(
                lambda _checked=False, value=label: owner.set_viewport_interaction_mode(value)
            )

        if mode not in {"Vertex", "Edge", "Face"}:
            menu.addAction("Vertex Mode", lambda: owner.set_viewport_interaction_mode("Vertex"))
            menu.addAction("Edge Mode", lambda: owner.set_viewport_interaction_mode("Edge"))
            menu.addAction("Face Mode", lambda: owner.set_viewport_interaction_mode("Face"))
            return

        header = menu.addAction(f"— {mode.upper()} MARKING —")
        header.setEnabled(False)
        selection = owner._component_selection_for_mode(mode)

        select_all = menu.addAction("Select All Components")
        select_all.triggered.connect(lambda: owner.select_all_mesh_components(mode))
        clear = menu.addAction("Clear Selection")
        clear.setEnabled(bool(selection))
        clear.triggered.connect(owner.clear_mesh_component_selection)
        grow = menu.addAction("Grow Selection")
        grow.setEnabled(bool(selection))
        grow.triggered.connect(owner.grow_mesh_component_selection)
        shrink = menu.addAction("Shrink Selection")
        shrink.setEnabled(bool(selection))
        shrink.triggered.connect(owner.shrink_mesh_component_selection)
        menu.addSeparator()

        if mode == "Face":
            extrude = menu.addAction("Extrude Faces…")
            extrude.setEnabled(bool(selection))
            extrude.triggered.connect(owner.prompt_extrude_selected_faces)
            delete = menu.addAction("Delete Faces")
            delete.setEnabled(bool(selection))
            delete.triggered.connect(
                lambda: owner.run_modeling_command_from_ui("modeling.delete_faces")
            )
            triangulate = menu.addAction("Triangulate Faces")
            triangulate.setEnabled(bool(selection))
            triangulate.triggered.connect(
                lambda: owner.run_modeling_command_from_ui("modeling.triangulate_faces")
            )
        elif mode == "Edge":
            bevel = menu.addAction("Bevel Edges…")
            bevel.setEnabled(bool(selection))
            bevel.triggered.connect(owner.prompt_bevel_selected_edges)
            loop = menu.addAction("Insert Edge Loop…")
            loop.setEnabled(len(selection) == 1)
            loop.triggered.connect(owner.prompt_split_selected_edge_loop)
            bridge = menu.addAction("Bridge Two Edge Loops")
            bridge.setEnabled(len(selection) >= 6)
            bridge.triggered.connect(owner.prompt_bridge_selected_edge_loops)
        else:
            merge = menu.addAction("Merge Vertices")
            merge.setEnabled(len(selection) >= 2)
            merge.triggered.connect(
                lambda: owner.run_modeling_command_from_ui("modeling.merge_vertices")
            )
