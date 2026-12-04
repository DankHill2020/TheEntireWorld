from __future__ import annotations

import math
import heapq
from pathlib import Path
import struct
import time
from typing import Any

from PySide6.QtCore import QByteArray, QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QKeySequence, QPainter, QPen, QPolygonF, QVector3D, QVector4D
from PySide6.QtQml import qmlRegisterType
from PySide6.QtQuick3D import QQuick3DGeometry, QQuick3DInstancing, QQuick3DTextureData
from PySide6.QtQuickWidgets import QQuickWidget
from PySide6.QtWidgets import QLabel, QWidget

from tech_connector.game_engine.scene.coordinate_space_service import provider_axis_basis, unit_to_centimeters
from tech_connector.game_engine.deformation.gpu_skinning_contract import (
    GpuSkinMeshSpec,
    build_skin_matrix_palette,
    sparse_render_influence_texels,
)
from tech_connector.game_engine.rendering.render_graph_service import (
    build_fx_render_graph,
    qualify_render_graph,
)
from tech_connector.game_engine.rendering.media_texture_service import (
    normalize_media_texture_source,
    plan_media_texture_residency,
)
from tech_connector.game_engine.rendering.procedural_shader_service import (
    lower_qt_quick3d_shader,
    render_procedural_preview,
)
from tech_connector.services.project_directory_service import resolve_project_asset_path

try:
    import numpy as np
except Exception:  # pragma: no cover - exercised only in stripped runtime builds.
    np = None


def static_scene_excluded_proxy_keys(mesh: Any, skinned_keys=()) -> set[tuple[str, str]]:
    """Keep rig helpers out of the shaded static mesh without hiding mesh fallbacks."""
    excluded = set(skinned_keys)
    for proxy in getattr(mesh, "scene_proxy_objects", []) or []:
        if proxy.get("curve_paths") or (
            str(proxy.get("representation") or "").lower() == "bounds"
            and str(proxy.get("object_type") or "").lower() != "mesh"
            and not any("mesh" in str(kind).lower() for kind in (proxy.get("shape_types") or []))
        ):
            excluded.add((str(proxy.get("provider_id") or "").lower(), str(proxy.get("native_id") or "")))
    return excluded


def scene_requires_interactive_performance_mode(
    mesh: Any,
    *,
    triangle_threshold: int = 250_000,
    vertex_threshold: int = 200_000,
) -> bool:
    """Use a stable lighter render profile for dense editor scenes."""
    return bool(
        len(getattr(mesh, "faces", ()) or ()) >= max(1, int(triangle_threshold))
        or len(getattr(mesh, "vertices", ()) or ()) >= max(1, int(vertex_threshold))
    )


class DynamicEditorGridGeometry(QQuick3DGeometry):
    """Small, single-buffer ground grid for editor orientation."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        extent = 10.0
        divisions = 20
        values: list[float] = []
        for index in range(divisions + 1):
            offset = -extent + (extent * 2.0 * index / divisions)
            values.extend((-extent, 0.0, offset, extent, 0.0, offset))
            values.extend((offset, 0.0, -extent, offset, 0.0, extent))
        self.clear()
        self.setStride(3 * 4)
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Lines)
        self.addAttribute(
            QQuick3DGeometry.Attribute.Semantic.PositionSemantic,
            0,
            QQuick3DGeometry.Attribute.ComponentType.F32Type,
        )
        self.setVertexData(QByteArray(struct.pack(f"{len(values)}f", *values)))
        self.setBounds(QVector3D(-extent, 0.0, -extent), QVector3D(extent, 0.0, extent))
        self.update()


def _mesh_scene_bounds(mesh: Any) -> tuple[tuple[float, float, float], tuple[float, float, float]] | None:
    """Return finite render bounds without forcing a GPU upload."""
    points = []
    for vertex in list(getattr(mesh, "vertices", []) or []):
        try:
            point = (float(vertex.x), float(vertex.y), float(vertex.z))
        except (AttributeError, TypeError, ValueError):
            continue
        if all(math.isfinite(component) for component in point):
            points.append(point)
    if not points:
        return None
    return (
        tuple(min(point[axis] for point in points) for axis in range(3)),
        tuple(max(point[axis] for point in points) for axis in range(3)),
    )


class DynamicSceneGeometry(QQuick3DGeometry):
    """Qt Quick 3D geometry backed by the viewer's static mesh cache."""

    STRIDE = 12 * 4

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._vertex_matrix = None
        self._vertex_count = 0
        self._index_count = 0
        self._topology_signature = ""
        self._proxy_render_maps: dict[tuple[str, str], tuple[int, int, Any, int]] = {}
        self._scene_center = (0.0, 0.0, 0.0)
        self._scene_scale = 1.0
        self._bounds_min = None
        self._bounds_max = None
        self.last_static_upload_ms = 0.0
        self.last_position_upload_ms = 0.0
        self.last_position_upload_bytes = 0

    @property
    def vertex_count(self) -> int:
        return self._vertex_count

    @property
    def index_count(self) -> int:
        return self._index_count

    @property
    def topology_signature(self) -> str:
        return self._topology_signature

    def upload_mesh(
        self,
        mesh: Any,
        *,
        topology_signature: str = "",
        excluded_proxy_keys: set[tuple[str, str]] | None = None,
    ) -> None:
        started = time.perf_counter()
        vertices = list(getattr(mesh, "vertices", []) or [])
        faces = list(getattr(mesh, "faces", []) or [])
        if not vertices or not faces:
            self.clear()
            self._vertex_matrix = None
            self._vertex_count = 0
            self._index_count = 0
            self._topology_signature = ""
            self._proxy_render_maps = {}
            self.update()
            return
        if np is None:
            raise RuntimeError("The GPU viewport requires NumPy for efficient scene-buffer construction.")

        positions = np.fromiter(
            (component for vertex in vertices for component in (vertex.x, vertex.y, vertex.z)),
            dtype=np.float32,
            count=len(vertices) * 3,
        ).reshape((-1, 3))
        texcoords = np.fromiter(
            (component for vertex in vertices for component in (vertex.u, vertex.v)),
            dtype=np.float32,
            count=len(vertices) * 2,
        ).reshape((-1, 2))
        colors = np.ones((len(vertices), 4), dtype=np.float32)
        for proxy in getattr(mesh, "scene_proxy_objects", []) or []:
            mesh_data = proxy.get("mesh_data")
            try:
                vertex_start = int(mesh_data.get("vertex_start") if isinstance(mesh_data, dict) else mesh_data.vertex_start)
                vertex_count = int(mesh_data.get("vertex_count") if isinstance(mesh_data, dict) else mesh_data.vertex_count)
            except (AttributeError, TypeError, ValueError):
                continue
            materials = proxy.get("materials") or []
            source_color = getattr(materials[0], "color", None) if materials else None
            if not isinstance(source_color, QColor):
                source_color = proxy.get("material_color") or proxy.get("fill_color")
            color = QColor(source_color) if isinstance(source_color, QColor) else QColor(125, 145, 170, 255)
            start = max(0, vertex_start)
            end = min(len(colors), start + max(0, vertex_count))
            if start < end:
                colors[start:end] = (
                    color.redF(), color.greenF(), color.blueF(), color.alphaF(),
                )
        indices = np.asarray(faces, dtype=np.uint32).reshape((-1, 3))
        excluded = set(excluded_proxy_keys or ())
        if excluded:
            keep = np.ones(len(indices), dtype=bool)
            for proxy in getattr(mesh, "scene_proxy_objects", []) or []:
                key = (str(proxy.get("provider_id") or "").lower(), str(proxy.get("native_id") or ""))
                if key not in excluded:
                    continue
                mesh_data = proxy.get("mesh_data")
                face_start = int(mesh_data.get("face_start") if isinstance(mesh_data, dict) else mesh_data.face_start)
                face_count = int(mesh_data.get("face_count") if isinstance(mesh_data, dict) else mesh_data.face_count)
                keep[max(0, face_start) : min(len(keep), face_start + max(0, face_count))] = False
            indices = indices[keep]
            if not len(indices):
                indices = np.empty((0, 3), dtype=np.uint32)
        if len(indices) and int(indices.max(initial=0)) >= len(vertices):
            raise ValueError("GPU mesh contains a face index outside its vertex buffer.")

        normals = np.zeros_like(positions, dtype=np.float32)
        if len(indices):
            edge_a = positions[indices[:, 1]] - positions[indices[:, 0]]
            edge_b = positions[indices[:, 2]] - positions[indices[:, 0]]
            face_normals = np.cross(edge_a, edge_b)
            for corner in range(3):
                np.add.at(normals, indices[:, corner], face_normals)
        lengths = np.linalg.norm(normals, axis=1)
        valid = lengths > 1.0e-10
        normals[valid] /= lengths[valid, None]
        normals[~valid] = (0.0, 1.0, 0.0)

        vertex_matrix = np.empty((len(vertices), 12), dtype=np.float32)
        vertex_matrix[:, 0:3] = positions
        vertex_matrix[:, 3:6] = normals
        vertex_matrix[:, 6:8] = texcoords
        vertex_matrix[:, 8:12] = colors

        bounds_min = positions.min(axis=0)
        bounds_max = positions.max(axis=0)
        self.clear()
        self.setStride(self.STRIDE)
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.addAttribute(
            QQuick3DGeometry.Attribute.Semantic.PositionSemantic,
            0,
            QQuick3DGeometry.Attribute.ComponentType.F32Type,
        )
        self.addAttribute(
            QQuick3DGeometry.Attribute.Semantic.NormalSemantic,
            3 * 4,
            QQuick3DGeometry.Attribute.ComponentType.F32Type,
        )
        self.addAttribute(
            QQuick3DGeometry.Attribute.Semantic.TexCoordSemantic,
            6 * 4,
            QQuick3DGeometry.Attribute.ComponentType.F32Type,
        )
        self.addAttribute(
            QQuick3DGeometry.Attribute.Semantic.ColorSemantic,
            8 * 4,
            QQuick3DGeometry.Attribute.ComponentType.F32Type,
        )
        self.addAttribute(
            QQuick3DGeometry.Attribute.Semantic.IndexSemantic,
            0,
            QQuick3DGeometry.Attribute.ComponentType.U32Type,
        )
        self.setVertexData(QByteArray(vertex_matrix.tobytes(order="C")))
        self.setIndexData(QByteArray(indices.reshape(-1).tobytes(order="C")))
        self.setBounds(
            QVector3D(float(bounds_min[0]), float(bounds_min[1]), float(bounds_min[2])),
            QVector3D(float(bounds_max[0]), float(bounds_max[1]), float(bounds_max[2])),
        )
        self._vertex_matrix = vertex_matrix
        self._vertex_count = len(vertices)
        self._index_count = int(indices.size)
        self._topology_signature = str(topology_signature or f"{len(vertices)}:{len(faces)}")
        self._scene_center = tuple(float(value) for value in (getattr(mesh, "scene_center", (0.0, 0.0, 0.0)) or (0.0, 0.0, 0.0))[:3])
        self._scene_scale = float(getattr(mesh, "scene_scale", 1.0) or 1.0)
        self._bounds_min = bounds_min.copy()
        self._bounds_max = bounds_max.copy()
        self._proxy_render_maps = {}
        for proxy in getattr(mesh, "scene_proxy_objects", []) or []:
            try:
                mesh_data = proxy.get("mesh_data")
                vertex_start = int(mesh_data.get("vertex_start") if isinstance(mesh_data, dict) else mesh_data.vertex_start)
                vertex_count = int(mesh_data.get("vertex_count") if isinstance(mesh_data, dict) else mesh_data.vertex_count)
                source_indices = (
                    mesh_data.get("source_vertex_indices", [])
                    if isinstance(mesh_data, dict)
                    else mesh_data.source_vertex_indices
                )
                if vertex_count <= 0 or len(source_indices) != vertex_count:
                    continue
                key = (str(proxy.get("provider_id") or "").lower(), str(proxy.get("native_id") or ""))
                if key in excluded:
                    continue
                expected_source_count = int(
                    mesh_data.get("source_vertex_count", vertex_count)
                    if isinstance(mesh_data, dict)
                    else getattr(mesh_data, "source_vertex_count", vertex_count)
                    or vertex_count
                )
                self._proxy_render_maps[key] = (
                    vertex_start,
                    vertex_count,
                    np.asarray(source_indices, dtype=np.int64),
                    expected_source_count,
                )
            except Exception:
                continue
        self.last_static_upload_ms = (time.perf_counter() - started) * 1000.0
        self.update()


    def upload_positions(self, mesh: Any) -> bool:
        if np is None or self._vertex_matrix is None:
            return False
        vertices = list(getattr(mesh, "vertices", []) or [])
        if len(vertices) != self._vertex_count:
            return False
        started = time.perf_counter()
        positions = np.fromiter(
            (component for vertex in vertices for component in (vertex.x, vertex.y, vertex.z)),
            dtype=np.float32,
            count=self._vertex_count * 3,
        ).reshape((-1, 3))
        self._vertex_matrix[:, 0:3] = positions
        bounds_min = positions.min(axis=0)
        bounds_max = positions.max(axis=0)
        self.setVertexData(QByteArray(self._vertex_matrix.tobytes(order="C")))
        self.setBounds(
            QVector3D(float(bounds_min[0]), float(bounds_min[1]), float(bounds_min[2])),
            QVector3D(float(bounds_max[0]), float(bounds_max[1]), float(bounds_max[2])),
        )
        self.last_position_upload_ms = (time.perf_counter() - started) * 1000.0
        self.last_position_upload_bytes = int(self._vertex_matrix.nbytes)
        self.update()
        return True

    def upload_proxy_positions(self, mesh: Any, proxy: Any) -> bool:
        """Upload only one baked proxy range after an editor transform.

        Static Garden geometry is currently stored in one interleaved buffer.
        A transform-only edit must not promote that representation detail into
        a whole-scene geometry invalidation.  Keep the untouched ranges GPU
        resident and hand off only the selected actor's contiguous range.
        """
        if np is None or self._vertex_matrix is None or proxy is None:
            return False
        getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
        mesh_data = getter("mesh_data")
        if mesh_data is None:
            return False
        value = mesh_data.get if hasattr(mesh_data, "get") else lambda key, default=None: getattr(mesh_data, key, default)
        try:
            start = max(0, int(value("vertex_start", 0) or 0))
            count = max(0, int(value("vertex_count", 0) or 0))
        except (TypeError, ValueError):
            return False
        vertices = getattr(mesh, "vertices", ()) or ()
        end = min(len(vertices), self._vertex_count, start + count)
        if start >= end:
            return False
        started = time.perf_counter()
        positions = np.fromiter(
            (
                component
                for vertex in vertices[start:end]
                for component in (vertex.x, vertex.y, vertex.z)
            ),
            dtype=np.float32,
            count=(end - start) * 3,
        ).reshape((-1, 3))
        self._vertex_matrix[start:end, 0:3] = positions
        payload = self._vertex_matrix[start:end].tobytes(order="C")
        self.setVertexData(start * self.STRIDE, QByteArray(payload))

        # Conservatively expand bounds without scanning every scene vertex.
        # A later structural/full update recomputes tight bounds.
        changed_min = positions.min(axis=0)
        changed_max = positions.max(axis=0)
        self._bounds_min = changed_min if self._bounds_min is None else np.minimum(self._bounds_min, changed_min)
        self._bounds_max = changed_max if self._bounds_max is None else np.maximum(self._bounds_max, changed_max)
        self.setBounds(
            QVector3D(*(float(value) for value in self._bounds_min)),
            QVector3D(*(float(value) for value in self._bounds_max)),
        )
        self.last_position_upload_ms = (time.perf_counter() - started) * 1000.0
        self.last_position_upload_bytes = len(payload)
        self.update()
        return True

    def upload_fast_snapshots(self, snapshots: dict[str, dict[str, Any]]) -> bool:
        """Map packed source points into only the GPU ranges that changed.

        Maya live samples intentionally contain a small affected set.  Replacing
        the complete interleaved scene buffer here made a control edit stall the
        UI in proportion to the whole loaded scene, rather than the edited DAG
        branch.  Validate every range before mutation, then use Qt Quick 3D's
        offset upload so static meshes remain resident.
        """
        self.last_fast_snapshot_error = ""
        self.last_position_upload_bytes = 0
        if np is None or self._vertex_matrix is None or not snapshots:
            return False
        started = time.perf_counter()
        updates: list[tuple[int, int, Any]] = []
        center = np.asarray(self._scene_center, dtype=np.float32)
        for provider, snapshot in snapshots.items():
            if not isinstance(snapshot, dict) or snapshot.get("contract_errors"):
                continue
            provider_key = str(provider or snapshot.get("provider_id") or "").lower()
            provider_base = provider_key.split(":", 1)[0]
            basis = provider_axis_basis(provider_base, snapshot.get("up_axis"))
            axes = (basis.shared_x_from_native, basis.shared_y_from_native, basis.shared_z_from_native)
            axis_indices = [int(axis[0]) for axis in axes]
            axis_signs = np.asarray([float(axis[1]) for axis in axes], dtype=np.float32)
            unit_scale = float(unit_to_centimeters(snapshot.get("unit_linear"), provider_base))
            for obj in snapshot.get("objects") or []:
                if not isinstance(obj, dict):
                    continue
                render_map = self._proxy_render_maps.get((provider_key, str(obj.get("native_id") or "")))
                if render_map is None and ":" in provider_key:
                    render_map = self._proxy_render_maps.get((provider_base, str(obj.get("native_id") or "")))
                geometry = obj.get("geometry") if isinstance(obj.get("geometry"), dict) else {}
                packed = geometry.get("vertices_f32") if isinstance(geometry, dict) else None
                if render_map is None or packed is None:
                    continue
                vertex_start, vertex_count, source_indices, expected_source_count = render_map
                source_count = int(geometry.get("vertex_count", 0) or 0)
                float_offset = max(0, int(geometry.get("vertex_float_offset", 0) or 0))
                if source_count <= 0 or source_count != expected_source_count:
                    self.last_fast_snapshot_error = (
                        f"{provider_key}:{obj.get('native_id')}: vertex count "
                        f"{source_count} != loaded {expected_source_count}"
                    )
                    return False
                if len(packed) < float_offset + source_count * 3:
                    self.last_fast_snapshot_error = f"{provider_key}:{obj.get('native_id')}: incomplete point packet"
                    return False
                source = np.frombuffer(
                    packed, dtype=np.float32, count=source_count * 3, offset=float_offset * 4
                ).reshape((-1, 3))
                if str(geometry.get("coordinate_space") or "world").lower() == "object":
                    matrix_values = obj.get("world_matrix")
                    if not isinstance(matrix_values, (list, tuple)) or len(matrix_values) < 16:
                        continue
                    matrix = np.asarray(matrix_values[:16], dtype=np.float32)
                    linear = np.asarray(
                        [
                            [matrix[0], matrix[1], matrix[2]],
                            [matrix[4], matrix[5], matrix[6]],
                            [matrix[8], matrix[9], matrix[10]],
                        ],
                        dtype=np.float32,
                    )
                    source_world = source @ linear + matrix[[12, 13, 14]]
                else:
                    source_world = source
                shared = source_world[:, axis_indices] * axis_signs * unit_scale
                local = (shared - center) * self._scene_scale
                if not np.isfinite(local).all():
                    self.last_fast_snapshot_error = f"{provider_key}:{obj.get('native_id')}: non-finite point packet"
                    return False
                if len(source_indices) != vertex_count or int(source_indices.max(initial=0)) >= source_count:
                    self.last_fast_snapshot_error = f"{provider_key}:{obj.get('native_id')}: incompatible vertex mapping"
                    return False
                next_positions = local[source_indices]
                previous_positions = self._vertex_matrix[vertex_start : vertex_start + vertex_count, 0:3]
                previous_extent = np.linalg.norm(previous_positions.max(axis=0) - previous_positions.min(axis=0))
                next_extent = np.linalg.norm(next_positions.max(axis=0) - next_positions.min(axis=0))
                if previous_extent > 1.0e-5 and next_extent > previous_extent * 4.0:
                    self.last_fast_snapshot_error = (
                        f"{provider_key}:{obj.get('native_id')}: implausible deformation extent"
                    )
                    return False
                updates.append((vertex_start, vertex_start + vertex_count, next_positions))
        if not updates:
            return False

        # All packets are known-safe at this point, preserving the previous
        # atomic rejection behavior when one object has a bad count or extent.
        for start, end, next_positions in updates:
            self._vertex_matrix[start:end, 0:3] = next_positions

        # Coalesce adjacent proxy ranges to minimize render-thread handoffs.
        merged_ranges: list[list[int]] = []
        for start, end, _positions in sorted(updates, key=lambda item: item[0]):
            if merged_ranges and start <= merged_ranges[-1][1]:
                merged_ranges[-1][1] = max(merged_ranges[-1][1], end)
            else:
                merged_ranges.append([start, end])
        uploaded_bytes = 0
        for start, end in merged_ranges:
            payload = self._vertex_matrix[start:end].tobytes(order="C")
            self.setVertexData(start * self.STRIDE, QByteArray(payload))
            uploaded_bytes += len(payload)

        positions = self._vertex_matrix[:, 0:3]
        bounds_min = positions.min(axis=0)
        bounds_max = positions.max(axis=0)
        self.setBounds(
            QVector3D(float(bounds_min[0]), float(bounds_min[1]), float(bounds_min[2])),
            QVector3D(float(bounds_max[0]), float(bounds_max[1]), float(bounds_max[2])),
        )
        self.last_position_upload_ms = (time.perf_counter() - started) * 1000.0
        self.last_position_upload_bytes = uploaded_bytes
        self.update()
        return True


class DynamicSceneWireGeometry(QQuick3DGeometry):
    """Indexed edge buffer used by the editor's true wireframe display mode."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.index_count = 0

    def upload_mesh(self, mesh: Any, *, excluded_proxy_keys: set[tuple[str, str]] | None = None) -> None:
        vertices = list(getattr(mesh, "vertices", []) or [])
        faces = list(getattr(mesh, "faces", []) or [])
        quads = list(getattr(mesh, "quad_faces", []) or [])
        if np is None or not vertices or not (faces or quads):
            self.clear(); self.index_count = 0; self.update(); return
        excluded = set(excluded_proxy_keys or ())
        proxies = list(getattr(mesh, "scene_proxy_objects", []) or [])
        face_proxy_indices = list(getattr(mesh, "face_proxy_indices", []) or [])
        quad_proxy_indices = list(getattr(mesh, "quad_proxy_indices", []) or [])

        def included(proxy_index: int | None) -> bool:
            if proxy_index is None or not (0 <= proxy_index < len(proxies)):
                return True
            proxy = proxies[proxy_index]
            key = (str(proxy.get("provider_id") or "").lower(), str(proxy.get("native_id") or ""))
            return bool(proxy.get("visible", True)) and key not in excluded

        edge_batches = []
        if faces:
            face_array = np.asarray(faces, dtype=np.uint32).reshape((-1, 3))
            if face_proxy_indices:
                keep = np.fromiter(
                    (included(face_proxy_indices[index] if index < len(face_proxy_indices) else None) for index in range(len(face_array))),
                    dtype=bool,
                    count=len(face_array),
                )
                face_array = face_array[keep]
            if len(face_array):
                edge_batches.append(face_array[:, (0, 1)])
                edge_batches.append(face_array[:, (1, 2)])
                edge_batches.append(face_array[:, (2, 0)])
        # Compiled models already contain triangulated faces for source quads.
        # Only use the quad list when no triangle list is available.
        if quads and not faces:
            quad_array = np.asarray(quads, dtype=np.uint32).reshape((-1, 4))
            if quad_proxy_indices:
                keep = np.fromiter(
                    (included(quad_proxy_indices[index] if index < len(quad_proxy_indices) else None) for index in range(len(quad_array))),
                    dtype=bool,
                    count=len(quad_array),
                )
                quad_array = quad_array[keep]
            if len(quad_array):
                edge_batches.extend(quad_array[:, pair] for pair in ((0, 1), (1, 2), (2, 3), (3, 0)))
        positions = np.fromiter(
            (component for vertex in vertices for component in (vertex.x, vertex.y, vertex.z)),
            dtype=np.float32,
            count=len(vertices) * 3,
        )
        if edge_batches:
            edge_matrix = np.concatenate(edge_batches, axis=0)
            # Keep shared edges duplicated: avoiding a global unique/sort keeps the
            # first wireframe switch responsive on production-scale meshes.
            indices = edge_matrix.reshape(-1)
        else:
            indices = np.empty(0, dtype=np.uint32)
        self.clear()
        self.setStride(3 * 4)
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Lines)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.PositionSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.IndexSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.U32Type)
        self.setVertexData(QByteArray(positions.tobytes()))
        self.setIndexData(QByteArray(indices.tobytes()))
        bounds = _mesh_scene_bounds(mesh)
        if bounds is not None:
            self.setBounds(QVector3D(*bounds[0]), QVector3D(*bounds[1]))
        self.index_count = int(indices.size)
        self.update()

    def upload_positions(self, mesh: Any) -> bool:
        vertices = list(getattr(mesh, "vertices", []) or [])
        if np is None or not vertices:
            return False
        positions = np.fromiter(
            (component for vertex in vertices for component in (vertex.x, vertex.y, vertex.z)),
            dtype=np.float32,
            count=len(vertices) * 3,
        ).reshape((-1, 3))
        return self.upload_position_matrix(positions)

    def upload_position_matrix(self, positions) -> bool:
        if np is None or positions is None or not len(positions):
            return False
        values = np.asarray(positions, dtype=np.float32).reshape((-1, 3))
        self.setVertexData(QByteArray(values.reshape(-1).tobytes()))
        minimum, maximum = values.min(axis=0), values.max(axis=0)
        self.setBounds(
            QVector3D(*(float(value) for value in minimum)),
            QVector3D(*(float(value) for value in maximum)),
        )
        self.update()
        return True


class DynamicEffectGeometry(QQuick3DGeometry):
    """Camera-facing HDR effect quads streamed into the real 3D viewport."""

    STRIDE = 12 * 4

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.particle_count = 0
        self.source_count = 0
        self.dropped_count = 0
        self.last_stream_receipt: dict[str, Any] = {}
        self.last_upload_ms = 0.0

    def upload_world(
        self,
        world: Any,
        camera_eye: tuple[float, float, float],
        camera_target: tuple[float, float, float],
        *,
        maximum_particles: int = 20000,
        maximum_distance: float = 250.0,
        render_group: str = "additive",
        render_stream: Any | None = None,
        particle_indices: list[int] | tuple[int, ...] | None = None,
    ) -> None:
        started = time.perf_counter()
        if np is None:
            return
        system = getattr(world, "effect_system", None)
        if render_stream is None:
            from tech_connector.game_engine.runtime.tc_simulation_render_bridge_service import build_simulation_render_stream
            render_stream = build_simulation_render_stream(
                world, consumer="qt_quick3d", allow_synchronization=True,
            )
        stream = render_stream
        self.last_stream_receipt = stream.receipt()
        position_buffer = stream.buffers.get("positions")
        stream_positions = position_buffer.handle if position_buffer is not None else None
        renderers = {
            emitter.emitter_id: dict(emitter.renderer)
            for emitter in list(getattr(system, "emitters", []) or [])
        }

        def particle_group(particle: Any) -> str:
            renderer = renderers.get(str(getattr(particle, "emitter_id", "")), {})
            if str(renderer.get("type") or "").lower() == "mesh":
                return "mesh"
            mode = str(renderer.get("material_mode") or "").lower()
            if mode in {"refractive", "refraction", "transmission"} or float(renderer.get("transmission", 0.0) or 0.0) > 0.0:
                return "refractive"
            return "additive" if str(renderer.get("blend") or "additive").lower() == "additive" else "alpha"

        world_particles = list(getattr(world, "particles", []) or [])
        if particle_indices is None:
            matched_particles = [
                (index, particle) for index, particle in enumerate(world_particles)
                if bool(getattr(particle, "alive", True))
                and bool(getattr(particle, "emitter_id", ""))
                and particle_group(particle) == render_group
            ]
        else:
            matched_particles = [
                (int(index), world_particles[int(index)])
                for index in particle_indices
                if 0 <= int(index) < len(world_particles)
            ]
        self.source_count = len(matched_particles)
        maximum_distance_squared = max(0.0, float(maximum_distance)) ** 2
        if maximum_distance_squared > 0.0:
            matched_particles = [
                item for item in matched_particles
                if sum((float(stream_positions[item[0]][axis] if stream_positions is not None else item[1].position[axis])
                        - float(camera_eye[axis])) ** 2 for axis in range(3))
                <= maximum_distance_squared
            ]
        limit = max(0, int(maximum_particles))
        if len(matched_particles) > limit:
            particles = heapq.nsmallest(
                limit,
                matched_particles,
                key=lambda item: sum(
                    (float(stream_positions[item[0]][axis] if stream_positions is not None else item[1].position[axis])
                     - float(camera_eye[axis])) ** 2 for axis in range(3)
                ),
            )
        else:
            particles = matched_particles
        self.dropped_count = max(0, self.source_count - len(particles))
        if not particles:
            self.clear()
            self.particle_count = 0
            self.last_upload_ms = (time.perf_counter() - started) * 1000.0
            self.update()
            return
        eye = np.asarray(camera_eye, dtype=np.float32)
        target = np.asarray(camera_target, dtype=np.float32)
        forward = target - eye
        forward /= max(1.0e-8, float(np.linalg.norm(forward)))
        right = np.cross(forward, np.asarray((0.0, 1.0, 0.0), dtype=np.float32))
        if float(np.linalg.norm(right)) <= 1.0e-6:
            right = np.asarray((1.0, 0.0, 0.0), dtype=np.float32)
        right /= max(1.0e-8, float(np.linalg.norm(right)))
        up = np.cross(right, forward)
        up /= max(1.0e-8, float(np.linalg.norm(up)))
        radial_segments = 16 if render_group == "refractive" else 0
        vertices_per_particle = radial_segments + 1 if radial_segments else 4
        indices_per_particle = radial_segments * 3 if radial_segments else 6
        vertices = np.empty((len(particles) * vertices_per_particle, 12), dtype=np.float32)
        indices = np.empty((len(particles) * indices_per_particle,), dtype=np.uint32)
        if not radial_segments:
            source_indices = np.fromiter((item[0] for item in particles), dtype=np.int64, count=len(particles))
            if stream_positions is not None:
                centers = np.asarray(stream_positions, dtype=np.float32)[source_indices]
            else:
                centers = np.asarray([item[1].position for item in particles], dtype=np.float32)
            half_sizes = np.asarray([
                max(
                    0.003,
                    float(particle.radius) * float(particle.size)
                    / max(1.0e-6, float(particle.effect_attributes.get("initial_size", 1.0))),
                )
                for _source_index, particle in particles
            ], dtype=np.float32)
            colors = np.asarray([particle.color for _source_index, particle in particles], dtype=np.float32)
            corner_horizontal = np.asarray((-1.0, 1.0, 1.0, -1.0), dtype=np.float32)
            corner_vertical = np.asarray((-1.0, -1.0, 1.0, 1.0), dtype=np.float32)
            positions_view = vertices.reshape((len(particles), 4, 12))
            positions_view[:, :, :3] = (
                centers[:, None, :]
                + right[None, None, :] * half_sizes[:, None, None] * corner_horizontal[None, :, None]
                + up[None, None, :] * half_sizes[:, None, None] * corner_vertical[None, :, None]
            )
            positions_view[:, :, 3:6] = -forward
            positions_view[:, :, 6:10] = colors[:, None, :]
            positions_view[:, :, 10:12] = np.asarray(((0, 1), (1, 1), (1, 0), (0, 0)), dtype=np.float32)
            bases = (np.arange(len(particles), dtype=np.uint32) * 4)[:, None]
            indices[:] = (bases + np.asarray((0, 1, 2, 0, 2, 3), dtype=np.uint32)).reshape(-1)
        else:
            for particle_index, (source_index, particle) in enumerate(particles):
                center = np.asarray(
                    stream_positions[source_index] if stream_positions is not None else particle.position,
                    dtype=np.float32,
                )
                initial_size = max(1.0e-6, float(particle.effect_attributes.get("initial_size", 1.0)))
                half_size = max(0.003, float(particle.radius) * float(particle.size) / initial_size)
                base = particle_index * vertices_per_particle
                color = np.asarray(particle.color, dtype=np.float32)
                vertices[base, :3] = center
                vertices[base, 3:6] = -forward
                vertices[base, 6:10] = color
                vertices[base, 10:12] = (0.5, 0.5)
                index_base = particle_index * indices_per_particle
                for segment in range(radial_segments):
                    angle = (segment / radial_segments) * math.tau
                    horizontal, vertical = math.cos(angle), math.sin(angle)
                    vertex = base + 1 + segment
                    vertices[vertex, :3] = center + right * half_size * horizontal + up * half_size * vertical
                    rim_normal = right * horizontal * 0.94 + up * vertical * 0.94 - forward * 0.34
                    rim_normal /= max(1.0e-8, float(np.linalg.norm(rim_normal)))
                    vertices[vertex, 3:6] = rim_normal
                    vertices[vertex, 6:10] = color
                    vertices[vertex, 10:12] = (0.5 + horizontal * 0.5, 0.5 - vertical * 0.5)
                    indices[index_base + segment * 3:index_base + segment * 3 + 3] = (
                        base,
                        vertex,
                        base + 1 + ((segment + 1) % radial_segments),
                    )
        positions = vertices[:, :3]
        self.clear()
        self.setStride(self.STRIDE)
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.PositionSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.NormalSemantic, 3 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.ColorSemantic, 6 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.TexCoordSemantic, 10 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.IndexSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.U32Type)
        self.setVertexData(QByteArray(vertices.tobytes(order="C")))
        self.setIndexData(QByteArray(indices.tobytes(order="C")))
        self.setBounds(QVector3D(*map(float, positions.min(axis=0))), QVector3D(*map(float, positions.max(axis=0))))
        self.particle_count = len(particles)
        self.last_upload_ms = (time.perf_counter() - started) * 1000.0
        self.update()


class DynamicEffectMeshGeometry(QQuick3DGeometry):
    """One normalized source mesh shared by the native GPU instance table."""

    STRIDE = 10 * 4

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.instance_count = 0
        self.emitter_id = ""
        self._source_signature = ""

    def upload_world(self, world: Any) -> str:
        if np is None:
            return ""
        system = getattr(world, "effect_system", None)
        emitters = {emitter.emitter_id: emitter for emitter in list(getattr(system, "emitters", []) or [])}
        for emitter_id, emitter in emitters.items():
            renderer = dict(emitter.renderer or {})
            if str(renderer.get("type") or "").lower() != "mesh":
                continue
            source_vertices = np.asarray(renderer.get("source_vertices") or (), dtype=np.float32).reshape((-1, 3))
            polygons = [tuple(int(value) for value in face) for face in renderer.get("source_faces") or ()]
            triangles = []
            for face in polygons:
                triangles.extend((face[0], face[index], face[index + 1]) for index in range(1, len(face) - 1))
            source_faces = np.asarray(triangles, dtype=np.uint32).reshape((-1, 3)) if triangles else np.empty((0, 3), dtype=np.uint32)
            if not len(source_vertices) or not len(source_faces):
                continue
            source_signature = f"{emitter_id}:{len(source_vertices)}:{len(source_faces)}:{hash(source_vertices.tobytes())}"
            self.emitter_id = str(emitter_id)
            self.instance_count = sum(
                1 for particle in world.particles if particle.alive and particle.emitter_id == emitter_id
            )
            if source_signature == self._source_signature:
                return self.emitter_id
            center = (source_vertices.min(axis=0) + source_vertices.max(axis=0)) * 0.5
            source_vertices = source_vertices - center
            extent = max(1.0e-6, float(np.max(np.ptp(source_vertices, axis=0))))
            source_vertices /= extent
            normals = _vertex_normals(source_vertices, source_faces)
            vertices = np.empty((len(source_vertices), 10), dtype=np.float32)
            vertices[:, 0:3] = source_vertices
            vertices[:, 3:6] = normals
            vertices[:, 6:10] = 1.0
            self.clear()
            self.setStride(self.STRIDE)
            self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
            self.addAttribute(QQuick3DGeometry.Attribute.Semantic.PositionSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.F32Type)
            self.addAttribute(QQuick3DGeometry.Attribute.Semantic.NormalSemantic, 3 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
            self.addAttribute(QQuick3DGeometry.Attribute.Semantic.ColorSemantic, 6 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
            self.addAttribute(QQuick3DGeometry.Attribute.Semantic.IndexSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.U32Type)
            self.setVertexData(QByteArray(vertices.tobytes(order="C")))
            self.setIndexData(QByteArray(source_faces.reshape(-1).tobytes(order="C")))
            self.setBounds(QVector3D(*map(float, vertices[:, :3].min(axis=0))), QVector3D(*map(float, vertices[:, :3].max(axis=0))))
            self._source_signature = source_signature
            self.update()
            return self.emitter_id
        self.clear()
        self.instance_count = 0
        self.emitter_id = ""
        self._source_signature = ""
        self.update()
        return ""


class DynamicEffectInstancing(QQuick3DInstancing):
    """Compact live particle transforms rendered in one native GPU draw path."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._buffer = QByteArray()
        self.instance_count = 0
        self.last_upload_ms = 0.0
        self.source_count = 0
        self.dropped_count = 0
        self.last_stream_receipt: dict[str, Any] = {}
        self.setHasTransparency(True)
        self.setDepthSortingEnabled(False)

    def getInstanceBuffer(self) -> tuple[QByteArray, int]:
        return self._buffer, self.instance_count

    def upload_world(
        self,
        world: Any,
        emitter_id: str,
        *,
        maximum_instances: int = 100000,
        camera_eye: tuple[float, float, float] = (0.0, 0.0, 0.0),
        maximum_distance: float = 250.0,
        render_stream: Any | None = None,
        particle_indices: list[int] | tuple[int, ...] | None = None,
    ) -> None:
        started = time.perf_counter()
        if render_stream is None:
            from tech_connector.game_engine.runtime.tc_simulation_render_bridge_service import build_simulation_render_stream
            render_stream = build_simulation_render_stream(world, consumer="qt_quick3d", allow_synchronization=True)
        stream = render_stream
        self.last_stream_receipt = stream.receipt()
        position_buffer = stream.buffers.get("positions")
        stream_positions = position_buffer.handle if position_buffer is not None else None
        world_particles = list(getattr(world, "particles", []) or [])
        if particle_indices is None:
            matched_particles = [
                (index, particle) for index, particle in enumerate(world_particles)
                if particle.alive and str(particle.emitter_id) == str(emitter_id)
            ]
        else:
            matched_particles = [
                (int(index), world_particles[int(index)])
                for index in particle_indices
                if 0 <= int(index) < len(world_particles)
            ]
        self.source_count = len(matched_particles)
        maximum_distance_squared = max(0.0, float(maximum_distance)) ** 2
        if maximum_distance_squared > 0.0:
            matched_particles = [
                item for item in matched_particles
                if sum((float(stream_positions[item[0]][axis] if stream_positions is not None else item[1].position[axis])
                        - float(camera_eye[axis])) ** 2 for axis in range(3))
                <= maximum_distance_squared
            ]
        limit = max(0, int(maximum_instances))
        particles = (
            heapq.nsmallest(
                limit,
                matched_particles,
                key=lambda item: sum(
                    (float(stream_positions[item[0]][axis] if stream_positions is not None else item[1].position[axis])
                     - float(camera_eye[axis])) ** 2 for axis in range(3)
                ),
            )
            if len(matched_particles) > limit else matched_particles
        )
        self.dropped_count = max(0, self.source_count - len(particles))
        payload = bytearray(len(particles) * 80)
        offset = 0
        rendered_positions = []
        for source_index, particle in particles:
            particle_position = (
                stream_positions[source_index] if stream_positions is not None else particle.position
            )
            rendered_positions.append(particle_position)
            scale = max(0.004, float(particle.radius), float(particle.size) * 0.03)
            color_values = tuple(max(0.0, min(1.0, float(value))) for value in particle.color)
            color = QColor.fromRgbF(*color_values[:4])
            lifetime = max(1.0e-8, float(particle.lifetime))
            custom_data = QVector4D(
                max(0.0, min(1.0, float(particle.age) / lifetime)),
                float(particle.angular_velocity),
                float(particle.radius),
                float(particle.size),
            )
            entry = self.calculateTableEntry(
                QVector3D(*map(float, particle_position)),
                QVector3D(scale, scale, scale),
                QVector3D(0.0, math.degrees(float(particle.rotation)), 0.0),
                color,
                custom_data,
            )
            values = [
                component
                for vector in (entry.row0, entry.row1, entry.row2, entry.color, entry.instanceData)
                for component in (vector.x(), vector.y(), vector.z(), vector.w())
            ]
            struct.pack_into("20f", payload, offset, *values)
            offset += 80
        self._buffer = QByteArray(bytes(payload))
        self.instance_count = len(particles)
        self.setInstanceCountOverride(self.instance_count)
        if particles:
            positions = np.asarray(rendered_positions, dtype=np.float32)
            maximum_scale = max(
                max(0.004, float(particle.radius), float(particle.size) * 0.03) for _index, particle in particles
            )
            minimum = positions.min(axis=0) - maximum_scale
            maximum = positions.max(axis=0) + maximum_scale
            self.setShadowBoundsMinimum(QVector3D(*map(float, minimum)))
            self.setShadowBoundsMaximum(QVector3D(*map(float, maximum)))
        self.last_upload_ms = (time.perf_counter() - started) * 1000.0
        self.markDirty()


class RadialEffectTextureData(QQuick3DTextureData):
    """Soft radial RGBA sprite used by the live GPU particle renderer."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        size = 64
        pixels = bytearray(size * size * 4)
        for y in range(size):
            for x in range(size):
                dx = (x + 0.5) / size * 2.0 - 1.0
                dy = (y + 0.5) / size * 2.0 - 1.0
                radius = math.sqrt(dx * dx + dy * dy)
                alpha = max(0.0, min(1.0, 1.0 - radius))
                alpha = alpha * alpha * (3.0 - 2.0 * alpha)
                offset = (y * size + x) * 4
                pixels[offset : offset + 4] = bytes((255, 255, 255, int(alpha * 255.0)))
        self.setSize(QSize(size, size))
        self.setFormat(QQuick3DTextureData.Format.RGBA8)
        self.setTextureData(QByteArray(bytes(pixels)))


class DynamicRgba32TextureData(QQuick3DTextureData):
    """Mutable RGBA32F texture storage for skin influences and matrix palettes."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.width = 0
        self.height = 0

    def upload(self, values: Any, *, width: int, height: int) -> None:
        if np is None:
            raise RuntimeError("The GPU skinning path requires NumPy.")
        width = max(1, int(width))
        height = max(1, int(height))
        pixels = np.asarray(values, dtype=np.float32).reshape((height, width, 4))
        self.setSize(QSize(width, height))
        self.setFormat(QQuick3DTextureData.Format.RGBA32F)
        self.setTextureData(QByteArray(pixels.tobytes(order="C")))
        self.width = width
        self.height = height
        self.update()


class DynamicProceduralTextureData(QQuick3DTextureData):
    """Bounded procedural-material preview used until native shader lowering is installed."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.graph: dict[str, Any] = {}
        self.receipt: dict[str, Any] = {}
        self.resolution = 256
        self.animated = False

    def upload_graph(self, graph: dict[str, Any] | None, *, time_seconds: float = 0.0) -> bool:
        self.graph = dict(graph or {})
        if not self.graph:
            self.receipt = {}
            self.animated = False
            return False
        pixels, receipt = render_procedural_preview(
            self.graph, width=self.resolution, height=self.resolution, time_seconds=time_seconds,
        )
        self.setSize(QSize(self.resolution, self.resolution))
        self.setFormat(QQuick3DTextureData.Format.RGBA8)
        self.setTextureData(QByteArray(pixels.tobytes(order="C")))
        self.receipt = receipt
        self.animated = any(str(node.get("type")) in {"time", "panner"} for node in self.graph.get("nodes", ()))
        self.update()
        return True


class DynamicSkinnedSceneGeometry(QQuick3DGeometry):
    """Bind-pose geometry whose exact 4/8 influences are evaluated by a custom shader."""

    STRIDE = 10 * 4

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._mesh_specs: list[GpuSkinMeshSpec] = []
        self._bindings: dict[str, dict[str, Any]] = {}
        self._matrix_palette = np.empty((0, 4, 4), dtype=np.float32) if np is not None else None
        self._scene_center = (0.0, 0.0, 0.0)
        self._scene_scale = 1.0
        self._vertex_count = 0
        self._index_count = 0
        self._excluded_proxy_keys: set[tuple[str, str]] = set()
        self.material_descriptors: list[dict[str, Any]] = []
        self.influence_texture_width = 1
        self.influence_texture_height = 1
        self.max_influence_pairs = 1
        self.last_pose_upload_ms = 0.0

    @property
    def vertex_count(self) -> int:
        return self._vertex_count

    @property
    def index_count(self) -> int:
        return self._index_count

    @property
    def excluded_proxy_keys(self) -> set[tuple[str, str]]:
        return set(self._excluded_proxy_keys)

    def upload_scene(
        self,
        mesh: Any,
        deformation_bindings: dict[str, dict[str, Any]],
        influence_texture: DynamicRgba32TextureData,
        matrix_texture: DynamicRgba32TextureData,
    ) -> set[tuple[str, str]]:
        if np is None:
            raise RuntimeError("The GPU skinning path requires NumPy.")
        bindings = {
            str(provider or "").lower(): binding
            for provider, binding in (deformation_bindings or {}).items()
            if isinstance(binding, dict) and not binding.get("contract_errors")
        }
        entries: list[dict[str, Any]] = []
        palette_offset = 0
        vertex_offset = 0
        influence_texel_offset = 0
        maximum_influences = 0
        for proxy in getattr(mesh, "scene_proxy_objects", []) or []:
            provider = str(proxy.get("provider_id") or "").lower()
            native_id = str(proxy.get("native_id") or "")
            binding = bindings.get(provider)
            if binding is None or not native_id or not bool(proxy.get("visible", True)):
                continue
            skin_mesh = next(
                (
                    item for item in binding.get("meshes") or []
                    if str(item.get("native_id") or "") == native_id
                    and str(item.get("gpu_runtime_mode") or "") == "skeletal"
                    and str(item.get("gpu_influence_mode") or "") in {"fixed4", "fixed8", "sparse"}
                ),
                None,
            )
            if skin_mesh is None:
                continue
            skeleton_id = str(skin_mesh.get("skeleton_id") or "")
            skeleton = next(
                (item for item in binding.get("skeletons") or [] if str(item.get("native_id") or "") == skeleton_id),
                None,
            )
            mesh_data = proxy.get("mesh_data")
            render_start = int(mesh_data.get("vertex_start") if isinstance(mesh_data, dict) else mesh_data.vertex_start)
            render_count = int(mesh_data.get("vertex_count") if isinstance(mesh_data, dict) else mesh_data.vertex_count)
            face_start = int(mesh_data.get("face_start") if isinstance(mesh_data, dict) else mesh_data.face_start)
            face_count = int(mesh_data.get("face_count") if isinstance(mesh_data, dict) else mesh_data.face_count)
            source_indices = list(
                mesh_data.get("source_vertex_indices", [])
                if isinstance(mesh_data, dict)
                else mesh_data.source_vertex_indices
            )
            if skeleton is None or render_count <= 0 or len(source_indices) != render_count or face_count <= 0:
                continue
            joint_count = len(skeleton.get("joints") or [])
            bind_offset = int(skin_mesh.get("bind_vertex_float_offset", 0) or 0)
            source_count = int(skin_mesh.get("vertex_count", 0) or 0)
            source_points = _numpy_float_view(
                skin_mesh.get("bind_vertices_f32"), bind_offset, source_count * 3
            ).reshape((source_count, 3))
            source_map = np.asarray(source_indices, dtype=np.int64)
            if int(source_map.max(initial=0)) >= source_count:
                continue
            local_faces = np.asarray(
                (getattr(mesh, "faces", []) or [])[face_start : face_start + face_count],
                dtype=np.int64,
            ).reshape((-1, 3)) - render_start
            if not len(local_faces) or int(local_faces.min(initial=0)) < 0 or int(local_faces.max(initial=0)) >= render_count:
                continue
            render_points = source_points[source_map]
            normals = _vertex_normals(render_points, local_faces)
            render_vertices = (getattr(mesh, "vertices", []) or [])[render_start : render_start + render_count]
            uvs = np.fromiter(
                (component for vertex in render_vertices for component in (vertex.u, vertex.v)),
                dtype=np.float32,
                count=render_count * 2,
            ).reshape((-1, 2))
            spec = GpuSkinMeshSpec(
                provider,
                native_id,
                skeleton_id,
                palette_offset,
                joint_count,
                vertex_offset,
                render_count,
                int(skin_mesh.get("gpu_influence_width", 0) or 0),
            )
            influence_metadata, influence_texels, mesh_maximum = sparse_render_influence_texels(
                skin_mesh,
                source_indices,
                palette_offset=palette_offset,
            )
            influence_metadata[:, 0] += float(influence_texel_offset)
            entries.append({
                "spec": spec,
                "points": render_points,
                "normals": normals,
                "uvs": uvs,
                "faces": local_faces + vertex_offset,
                "influence_metadata": influence_metadata,
                "influences": influence_texels,
                "material": _proxy_material_descriptor(proxy),
            })
            palette_offset += joint_count
            vertex_offset += render_count
            influence_texel_offset += len(influence_texels)
            maximum_influences = max(maximum_influences, int(mesh_maximum))

        if not entries:
            self.clear()
            self._mesh_specs = []
            self._bindings = bindings
            self._matrix_palette = np.empty((0, 4, 4), dtype=np.float32)
            self._vertex_count = 0
            self._index_count = 0
            self._excluded_proxy_keys = set()
            self.material_descriptors = []
            self.influence_texture_width = 1
            self.influence_texture_height = 1
            self.max_influence_pairs = 1
            self.update()
            return set()

        positions = np.concatenate([entry["points"] for entry in entries], axis=0).astype(np.float32, copy=False)
        normals = np.concatenate([entry["normals"] for entry in entries], axis=0).astype(np.float32, copy=False)
        uvs = np.concatenate([entry["uvs"] for entry in entries], axis=0).astype(np.float32, copy=False)
        faces = np.concatenate([entry["faces"] for entry in entries], axis=0).astype(np.uint32, copy=False)
        influences = np.concatenate([entry["influences"] for entry in entries], axis=0).astype(np.float32, copy=False)
        influence_metadata = np.concatenate(
            [entry["influence_metadata"] for entry in entries], axis=0
        ).astype(np.float32, copy=False)
        vertex_matrix = np.zeros((len(positions), 10), dtype=np.float32)
        vertex_matrix[:, 0:3] = positions
        vertex_matrix[:, 3:6] = normals
        vertex_matrix[:, 6:8] = uvs
        vertex_matrix[:, 8:10] = influence_metadata

        self.clear()
        self.setStride(self.STRIDE)
        self.setPrimitiveType(QQuick3DGeometry.PrimitiveType.Triangles)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.PositionSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.NormalSemantic, 3 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.TexCoordSemantic, 6 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.TexCoord1Semantic, 8 * 4, QQuick3DGeometry.Attribute.ComponentType.F32Type)
        self.addAttribute(QQuick3DGeometry.Attribute.Semantic.IndexSemantic, 0, QQuick3DGeometry.Attribute.ComponentType.U32Type)
        self.setVertexData(QByteArray(vertex_matrix.tobytes(order="C")))
        self.setIndexData(QByteArray(faces.reshape(-1).tobytes(order="C")))
        subset_offset = 0
        material_descriptors = []
        for index, entry in enumerate(entries):
            subset_faces = entry["faces"]
            subset_count = int(subset_faces.size)
            subset_positions = positions[subset_faces.reshape(-1)]
            subset_min = subset_positions.min(axis=0)
            subset_max = subset_positions.max(axis=0)
            self.addSubset(
                subset_offset,
                subset_count,
                QVector3D(*map(float, subset_min)),
                QVector3D(*map(float, subset_max)),
                f"skinMaterial{index}",
            )
            subset_offset += subset_count
            material_descriptors.append(dict(entry["material"]))
        bounds_min = positions.min(axis=0)
        bounds_max = positions.max(axis=0)
        self.setBounds(QVector3D(*map(float, bounds_min)), QVector3D(*map(float, bounds_max)))
        texture_width = min(4096, max(1, len(influences)))
        texture_height = max(1, int(math.ceil(len(influences) / float(texture_width))))
        padded = np.zeros((texture_width * texture_height, 4), dtype=np.float32)
        padded[: len(influences)] = influences
        influence_texture.upload(padded, width=texture_width, height=texture_height)
        self._matrix_palette = np.repeat(np.eye(4, dtype=np.float32)[None, :, :], palette_offset, axis=0)
        matrix_texture.upload(self._matrix_palette, width=4, height=max(1, palette_offset))
        self._mesh_specs = [entry["spec"] for entry in entries]
        self._bindings = bindings
        self._scene_center = tuple(float(value) for value in getattr(mesh, "scene_center", (0.0, 0.0, 0.0))[:3])
        self._scene_scale = float(getattr(mesh, "scene_scale", 1.0) or 1.0)
        self._vertex_count = len(positions)
        self._index_count = int(faces.size)
        self._excluded_proxy_keys = {(spec.provider_id, spec.native_id) for spec in self._mesh_specs}
        self.material_descriptors = material_descriptors
        self.influence_texture_width = texture_width
        self.influence_texture_height = texture_height
        self.max_influence_pairs = max(1, int(math.ceil(maximum_influences / 2.0)))
        self.update()
        return set(self._excluded_proxy_keys)

    def upload_pose(
        self,
        provider: str,
        binding: dict[str, Any],
        frame: dict[str, Any],
        matrix_texture: DynamicRgba32TextureData,
    ) -> bool:
        if np is None or self._matrix_palette is None or not len(self._matrix_palette):
            return False
        provider_key = str(provider or "").lower()
        specs = [spec for spec in self._mesh_specs if spec.provider_id == provider_key]
        if not specs:
            return False
        started = time.perf_counter()
        update = build_skin_matrix_palette(
            binding,
            frame,
            specs,
            scene_center=self._scene_center,
            scene_scale=self._scene_scale,
        )
        for spec in specs:
            start = spec.palette_offset
            end = start + spec.joint_count
            self._matrix_palette[start:end] = update[start:end]
        matrix_texture.upload(self._matrix_palette, width=4, height=len(self._matrix_palette))
        self.last_pose_upload_ms = (time.perf_counter() - started) * 1000.0
        self.update()
        return True


def _numpy_float_view(source: Any, offset: int, count: int) -> Any:
    if source is None:
        raise ValueError("A packed float buffer is missing.")
    try:
        return np.frombuffer(source, dtype=np.float32, count=count, offset=offset * 4)
    except (TypeError, ValueError):
        return np.asarray(source[offset : offset + count], dtype=np.float32)


def _vertex_normals(positions: Any, faces: Any) -> Any:
    normals = np.zeros_like(positions, dtype=np.float32)
    edge_a = positions[faces[:, 1]] - positions[faces[:, 0]]
    edge_b = positions[faces[:, 2]] - positions[faces[:, 0]]
    face_normals = np.cross(edge_a, edge_b)
    for corner in range(3):
        np.add.at(normals, faces[:, corner], face_normals)
    lengths = np.linalg.norm(normals, axis=1)
    valid = lengths > 1.0e-10
    normals[valid] /= lengths[valid, None]
    normals[~valid] = (0.0, 1.0, 0.0)
    return normals


def _proxy_material_descriptor(proxy: Any) -> dict[str, Any]:
    materials = list(proxy.get("materials") or [])
    material = materials[0] if materials else None
    color = QColor(125, 145, 170)
    roughness = 0.5
    metalness = 0.0
    opacity = 1.0
    transmission = 0.0
    ior = 1.5
    thickness = 0.0
    clearcoat = 0.0
    clearcoat_roughness = 0.1
    sheen = 0.0
    anisotropy = 0.0
    subsurface_weight = 0.0
    subsurface_color = "#ff9b88"
    shading_model = "pbr"
    attenuation_color = "#ffffff"
    attenuation_distance = 1000.0
    emission = QColor(0, 0, 0)
    texture_sources: dict[str, dict[str, Any]] = {}
    name = "Viewer Material"
    if material is not None:
        name = str(getattr(material, "name", "") or name)
        source_color = getattr(material, "color", None)
        if isinstance(source_color, QColor):
            color = QColor(source_color)
        roughness = float(getattr(material, "roughness", roughness) or roughness)
        metalness = float(getattr(material, "metalness", metalness) or metalness)
        opacity = max(0.0, min(1.0, color.alphaF()))
        opacity = max(0.0, min(1.0, float(getattr(material, "opacity", opacity))))
        transmission = max(0.0, min(1.0, float(getattr(material, "transmission", 0.0))))
        ior = max(1.0, min(3.0, float(getattr(material, "ior", 1.5))))
        thickness = max(0.0, float(getattr(material, "thickness", 0.0)))
        clearcoat = max(0.0, min(1.0, float(getattr(material, "clearcoat", 0.0))))
        clearcoat_roughness = max(0.02, min(1.0, float(getattr(material, "clearcoat_roughness", 0.1))))
        sheen = max(0.0, min(1.0, float(getattr(material, "sheen", 0.0))))
        anisotropy = max(-1.0, min(1.0, float(getattr(material, "anisotropy", 0.0))))
        subsurface_weight = max(0.0, min(1.0, float(getattr(material, "subsurface_weight", 0.0))))
        subsurface_color = str(getattr(material, "subsurface_color", subsurface_color) or subsurface_color)
        shading_model = str(getattr(material, "shading_model", "") or "").strip().casefold()
        if not shading_model:
            semantic_name = name.casefold()
            if any(token in semantic_name for token in ("skin", "face", "body")):
                shading_model, subsurface_weight = "subsurface", max(0.28, subsurface_weight)
            elif any(token in semantic_name for token in ("eye", "cornea")):
                shading_model, clearcoat = "clear_coat", max(0.65, clearcoat)
            elif "hair" in semantic_name:
                shading_model, sheen = "hair", max(0.35, sheen)
            elif any(token in semantic_name for token in ("cloth", "shirt", "pants", "fabric")):
                shading_model, sheen = "cloth", max(0.25, sheen)
            else:
                shading_model = "pbr"
        attenuation_color = str(getattr(material, "attenuation_color", "#ffffff") or "#ffffff")
        attenuation_distance = max(0.001, float(getattr(material, "attenuation_distance", 1000.0)))
        emission_values = getattr(material, "emission_color", (0.0, 0.0, 0.0)) or (0.0, 0.0, 0.0)
        emission = QColor.fromRgbF(*[max(0.0, min(1.0, float(value))) for value in emission_values[:3]])
        paths = dict(getattr(material, "texture_paths", {}) or {})
        paths.update(dict(getattr(material, "texture_sources", {}) or {}))
        for slot in ("base_color", "normal", "roughness", "metalness", "emission", "opacity"):
            descriptor = _viewport_media_descriptor(paths.get(slot))
            if descriptor:
                texture_sources[slot] = descriptor
    texture_urls = {slot: source["path"] for slot, source in texture_sources.items()}
    return {
        "name": name,
        "color": color.name(QColor.NameFormat.HexArgb),
        "roughness": max(0.0, min(1.0, roughness)),
        "metalness": max(0.0, min(1.0, metalness)),
        "opacity": opacity,
        "transmission": transmission,
        "ior": ior,
        "thickness": thickness,
        "clearcoat": clearcoat,
        "clearcoatRoughness": clearcoat_roughness,
        "sheen": sheen,
        "anisotropy": anisotropy,
        "subsurfaceWeight": subsurface_weight,
        "subsurfaceColor": subsurface_color,
        "shadingModel": shading_model,
        "shadingModelCode": {
            "subsurface": 1, "skin": 1, "clear_coat": 2, "clearcoat": 2, "eye": 2,
            "cloth": 3, "hair": 4, "unlit": 5,
        }.get(shading_model, 0),
        "attenuationColor": attenuation_color,
        "attenuationDistance": attenuation_distance,
        "emission": emission.name(QColor.NameFormat.HexRgb),
        "baseColorTexture": texture_urls.get("base_color", ""),
        "useBaseColorTexture": "base_color" in texture_urls,
        "baseColorTextureSource": texture_sources.get("base_color", {}),
        "normalTexture": texture_urls.get("normal", ""),
        "useNormalTexture": "normal" in texture_urls,
        "normalTextureSource": texture_sources.get("normal", {}),
        "roughnessTexture": texture_urls.get("roughness", ""),
        "useRoughnessTexture": "roughness" in texture_urls,
        "roughnessTextureSource": texture_sources.get("roughness", {}),
        "metalnessTexture": texture_urls.get("metalness", ""),
        "useMetalnessTexture": "metalness" in texture_urls,
        "metalnessTextureSource": texture_sources.get("metalness", {}),
        "emissionTexture": texture_urls.get("emission", ""),
        "useEmissionTexture": "emission" in texture_urls,
        "emissionTextureSource": texture_sources.get("emission", {}),
        "opacityTexture": texture_urls.get("opacity", ""),
        "useOpacityTexture": "opacity" in texture_urls,
        "opacityTextureSource": texture_sources.get("opacity", {}),
        "proceduralShader": dict(getattr(material, "procedural_shader", {}) or {}) if material is not None else {},
    }


def _viewport_media_descriptor(payload: Any) -> dict[str, Any]:
    if not payload:
        return {}
    try:
        source = normalize_media_texture_source(payload)
    except (TypeError, ValueError):
        return {}
    path = source.path
    if "://" not in path:
        if source.source_type == "image_sequence" and Path(path).is_absolute():
            resolved = Path(path)
        else:
            resolved = resolve_project_asset_path(path)
            if not resolved or not Path(resolved).is_file():
                return {}
        path = QUrl.fromLocalFile(str(resolved)).toString()
    result = source.to_dict()
    result["path"] = path
    result["playback"] = {
        "autoplay": source.autoplay,
        "loop": source.loop,
        "playback_rate": source.playback_rate,
        "start_time_seconds": source.start_time_seconds,
        "end_time_seconds": source.end_time_seconds,
        "frame_rate": source.frame_rate,
        "muted": source.muted,
        "synchronization": source.synchronization,
        "fallback_frame": source.fallback_frame,
        "sequence_start": source.sequence_start,
        "sequence_end": source.sequence_end,
        "sequence_padding": source.sequence_padding,
    }
    return result


qmlRegisterType(DynamicSceneGeometry, "TechConnector", 1, 0, "DynamicSceneGeometry")
qmlRegisterType(DynamicSceneWireGeometry, "TechConnector", 1, 0, "DynamicSceneWireGeometry")
qmlRegisterType(DynamicEffectGeometry, "TechConnector", 1, 0, "DynamicEffectGeometry")
qmlRegisterType(DynamicEffectMeshGeometry, "TechConnector", 1, 0, "DynamicEffectMeshGeometry")
qmlRegisterType(DynamicEffectInstancing, "TechConnector", 1, 0, "DynamicEffectInstancing")
qmlRegisterType(RadialEffectTextureData, "TechConnector", 1, 0, "RadialEffectTextureData")
qmlRegisterType(DynamicSkinnedSceneGeometry, "TechConnector", 1, 0, "DynamicSkinnedSceneGeometry")
qmlRegisterType(DynamicRgba32TextureData, "TechConnector", 1, 0, "DynamicRgba32TextureData")
qmlRegisterType(DynamicProceduralTextureData, "TechConnector", 1, 0, "DynamicProceduralTextureData")
qmlRegisterType(DynamicEditorGridGeometry, "TechConnector", 1, 0, "DynamicEditorGridGeometry")


class _EditorGizmoOverlay(QWidget):
    """Mouse-transparent actor marker and projected world-axis transform gizmo."""

    AXIS_COLORS = {
        "x": QColor(244, 82, 82),
        "y": QColor(92, 224, 126),
        "z": QColor(82, 146, 255),
    }

    def __init__(self, owner: "ThreeDGpuViewport") -> None:
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAutoFillBackground(False)

    def paintEvent(self, _event) -> None:
        geometry = self.owner._selected_gizmo_geometry()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        hull = self.owner._selected_screen_hull()
        if len(hull) >= 3:
            painter.setPen(QPen(QColor(84, 214, 255, 225), 2))
            painter.setBrush(QBrush(QColor(50, 180, 240, 28)))
            painter.drawPolygon(QPolygonF(hull))
        if geometry is not None:
            center, endpoints = geometry
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(126, 224, 255, 220), 2))
            painter.drawEllipse(center, 11, 11)
            painter.setFont(QFont("Arial", 8, QFont.Bold))
            if self.owner._editor_mode == "rotate":
                for axis, radius in self.owner._rotation_ring_radii().items():
                    color = self.AXIS_COLORS[axis]
                    width = 4 if axis == self.owner._editor_axis else 2
                    painter.setPen(QPen(color, width))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawEllipse(center, radius, radius)
                    painter.drawText(int(center.x() + radius + 4), int(center.y() + 4), axis.upper())
            elif self.owner._editor_mode != "select":
                for axis, endpoint in endpoints.items():
                    color = self.AXIS_COLORS[axis]
                    width = 4 if axis == self.owner._editor_axis else 2
                    painter.setPen(QPen(QColor(0, 0, 0, 190), width + 3))
                    painter.drawLine(center, endpoint)
                    painter.setPen(QPen(color, width))
                    painter.drawLine(center, endpoint)
                    painter.setBrush(QBrush(color))
                    if self.owner._editor_mode == "scale":
                        painter.drawRect(QRectF(endpoint.x() - 5, endpoint.y() - 5, 10, 10))
                    else:
                        painter.drawEllipse(endpoint, 5, 5)
                    painter.setPen(QPen(color, 1))
                    painter.drawText(int(endpoint.x() + 7), int(endpoint.y() + 4), axis.upper())
        if self.owner._marquee_start is not None and self.owner._marquee_end is not None:
            rect = QRectF(self.owner._marquee_start, self.owner._marquee_end).normalized()
            painter.setPen(QPen(QColor(95, 215, 255, 230), 1, Qt.DashLine))
            painter.setBrush(QBrush(QColor(40, 160, 230, 38)))
            painter.drawRect(rect)
        painter.end()


class ThreeDGpuViewport(QQuickWidget):
    """Embedded Qt Quick 3D viewport for the compiled scene surface."""

    backend_failed = Signal(str)
    camera_changed = Signal(object, object, float)
    editor_selection_requested = Signal(str, bool)
    editor_multi_selection_requested = Signal(object, bool)
    editor_transform_requested = Signal(str, object)
    editor_action_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.geometry: DynamicSceneGeometry | None = None
        self.wire_geometry: DynamicSceneWireGeometry | None = None
        self.skin_geometry: DynamicSkinnedSceneGeometry | None = None
        self.skin_influence_texture: DynamicRgba32TextureData | None = None
        self.skin_matrix_texture: DynamicRgba32TextureData | None = None
        self.procedural_texture: DynamicProceduralTextureData | None = None
        self.effect_geometry: DynamicEffectGeometry | None = None
        self.effect_alpha_geometry: DynamicEffectGeometry | None = None
        self.effect_refractive_geometry: DynamicEffectGeometry | None = None
        self.effect_mesh_geometry: DynamicEffectMeshGeometry | None = None
        self.effect_mesh_instancing: DynamicEffectInstancing | None = None
        self.effect_stats: dict[str, Any] = {}
        self.media_texture_stats: dict[str, Any] = {}
        self.effect_adaptive_budget_enabled = True
        self.effect_target_upload_ms = 4.0
        self.effect_particle_budget = 20000
        self.effect_mesh_instance_budget = 100000
        self.effect_cull_distance = 250.0
        self._effect_upload_ema_ms = 0.0
        self._camera_eye = (0.0, 1.2, 6.0)
        self._camera_target = (0.0, 0.0, 0.0)
        self._last_camera_state: tuple[Any, ...] | None = None
        self._pending_camera_state: tuple[Any, ...] | None = None
        self._last_lighting_profile = ""
        self._pending_lighting_profile = ""
        self._viewport_mode = "shaded"
        self._viewport_exposure = 1.0
        self._grid_visible = True
        self._last_material_state: tuple[Any, ...] | None = None
        self._last_scene_key: tuple[Any, ...] | None = None
        self._pending_scene_key: tuple[Any, ...] | None = None
        self._wire_mesh_dirty = True
        self._last_error = ""
        self._pending_mesh: Any = None
        self._pending_topology_signature = ""
        self._scene_mesh: Any = None
        self._editor_mode = "select"
        self._editor_axis = ""
        self._editor_orientation = "world"
        self._editor_snap_increment = 0.0
        self._editor_snap_target = "increment"
        self._editor_parent_rotation = (0.0, 0.0, 0.0)
        self._editor_pivot_mode = "object"
        self._editor_custom_pivot: tuple[float, float, float] | None = None
        self._editor_selected_actor_id = ""
        self._editor_selected_actor_ids: set[str] = set()
        self._pointer_start = QPointF()
        self._pointer_last = QPointF()
        self._pointer_button = Qt.NoButton
        self._pointer_navigation = ""
        self._pointer_actor_id = ""
        self._pointer_moved = False
        self._marquee_start: QPointF | None = None
        self._marquee_end: QPointF | None = None
        self._fly_keys: set[int] = set()
        self._fly_fast = False
        self._fly_timer = QTimer(self)
        self._fly_timer.setInterval(16)
        self._fly_timer.timeout.connect(self._fly_tick)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self._editor_feedback_label = QLabel("SELECT · FREE", self)
        self._editor_feedback_label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._editor_feedback_label.setStyleSheet(
            "background:rgba(5,12,18,210); color:#8fdcff; border:1px solid #28516b; "
            "border-radius:4px; padding:4px 8px; font-size:10px; font-weight:700;"
        )
        self._editor_feedback_label.adjustSize()
        self._editor_feedback_label.move(12, 12)
        self._editor_gizmo_overlay = _EditorGizmoOverlay(self)
        self._editor_gizmo_overlay.setGeometry(self.rect())
        self._editor_gizmo_overlay.show()
        self._editor_gizmo_overlay.raise_()
        self._editor_feedback_label.raise_()
        self.setResizeMode(QQuickWidget.ResizeMode.SizeRootObjectToView)
        self.statusChanged.connect(self._on_status_changed)
        qml_path = Path(__file__).resolve().parent / "qml" / "ThreeDMeshGpuViewport.qml"
        self.setSource(QUrl.fromLocalFile(str(qml_path)))
        self._bind_qml_objects()
        if self.geometry is None and self.status() == QQuickWidget.Status.Ready:
            self._report_missing_geometry()
        self.set_lighting_profile("daylight")

    def _bind_qml_objects(self) -> None:
        root = self.rootObject()
        if root is None:
            return
        self.geometry = root.findChild(DynamicSceneGeometry, "sceneGeometry")
        self.wire_geometry = root.findChild(DynamicSceneWireGeometry, "sceneWireGeometry")
        self.skin_geometry = root.findChild(DynamicSkinnedSceneGeometry, "skinGeometry")
        self.skin_influence_texture = root.findChild(DynamicRgba32TextureData, "skinInfluenceTexture")
        self.skin_matrix_texture = root.findChild(DynamicRgba32TextureData, "skinMatrixTexture")
        self.procedural_texture = root.findChild(DynamicProceduralTextureData, "proceduralTexture")
        self.effect_geometry = root.findChild(DynamicEffectGeometry, "effectGeometry")
        self.effect_alpha_geometry = root.findChild(DynamicEffectGeometry, "effectAlphaGeometry")
        self.effect_refractive_geometry = root.findChild(DynamicEffectGeometry, "effectRefractiveGeometry")
        self.effect_mesh_geometry = root.findChild(DynamicEffectMeshGeometry, "effectMeshGeometry")
        self.effect_mesh_instancing = root.findChild(DynamicEffectInstancing, "effectMeshInstancing")

    def _report_missing_geometry(self) -> None:
        self._last_error = "Qt Quick 3D did not create the dynamic scene geometry."
        self.backend_failed.emit(self._last_error)

    @property
    def ready(self) -> bool:
        return self.status() == QQuickWidget.Status.Ready and self.rootObject() is not None

    @property
    def last_error(self) -> str:
        return self._last_error

    def _on_status_changed(self, status: QQuickWidget.Status) -> None:
        if status == QQuickWidget.Status.Ready:
            self._bind_qml_objects()
            if self.geometry is None:
                self._report_missing_geometry()
                return
            self._last_error = ""
            self._flush_pending_camera()
            self._flush_pending_lighting_profile()
            self._apply_viewport_options()
            QTimer.singleShot(0, self._flush_pending_mesh)
            return
        if status != QQuickWidget.Status.Error:
            return
        self._last_error = "; ".join(error.toString() for error in self.errors()) or "Qt Quick 3D failed to initialize."
        self.backend_failed.emit(self._last_error)

    def set_mesh(self, mesh: Any, *, topology_signature: str = "") -> None:
        self._pending_mesh = mesh
        self._pending_topology_signature = str(topology_signature or "")
        if self.geometry is None:
            self._bind_qml_objects()
        if self.geometry is None and self.status() == QQuickWidget.Status.Error:
            raise RuntimeError(self._last_error or "GPU geometry is unavailable.")
        if self.geometry is None and self.status() == QQuickWidget.Status.Ready:
            self._report_missing_geometry()
            raise RuntimeError(self._last_error)
        if self.isVisible():
            self._flush_pending_mesh()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._editor_gizmo_overlay.raise_()
        self._editor_feedback_label.raise_()
        QTimer.singleShot(0, self._flush_pending_mesh)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._editor_gizmo_overlay.setGeometry(self.rect())
        self._editor_gizmo_overlay.raise_()
        self._editor_feedback_label.move(12, 12)
        self._editor_feedback_label.raise_()

    def _flush_pending_mesh(self) -> None:
        if self.geometry is None or self._pending_mesh is None or not self.isVisible():
            return
        mesh = self._pending_mesh
        self._sync_scene_performance_mode(mesh)
        topology_signature = self._pending_topology_signature
        scene_key = self._pending_scene_key
        self._pending_mesh = None
        self._pending_topology_signature = ""
        self._pending_scene_key = None
        bindings = getattr(self, "_pending_deformation_bindings", {}) or {}
        self._pending_deformation_bindings = {}
        excluded: set[tuple[str, str]] = set()
        if self.skin_geometry and self.skin_influence_texture and self.skin_matrix_texture:
            excluded = self.skin_geometry.upload_scene(
                mesh,
                bindings,
                self.skin_influence_texture,
                self.skin_matrix_texture,
            )
        excluded = static_scene_excluded_proxy_keys(mesh, excluded)
        self.geometry.upload_mesh(
            mesh,
            topology_signature=topology_signature,
            excluded_proxy_keys=excluded,
        )
        self._wire_mesh_dirty = True
        if self.wire_geometry is not None and self._viewport_mode == "wireframe":
            self.wire_geometry.upload_mesh(mesh, excluded_proxy_keys=excluded)
            self._wire_mesh_dirty = False
        self._last_scene_key = scene_key
        root = self.rootObject()
        if root is not None:
            root.setProperty("skinReady", False)
            root.setProperty(
                "skinMaterialDescriptors",
                list(getattr(self.skin_geometry, "material_descriptors", []) or []),
            )
            root.setProperty(
                "skinInfluenceTextureWidth",
                float(getattr(self.skin_geometry, "influence_texture_width", 1) or 1),
            )
            root.setProperty(
                "skinInfluenceTextureHeight",
                float(getattr(self.skin_geometry, "influence_texture_height", 1) or 1),
            )
            root.setProperty(
                "skinMaxInfluencePairs",
                float(getattr(self.skin_geometry, "max_influence_pairs", 1) or 1),
            )
        for provider, binding in bindings.items():
            pose = binding.get("initial_pose") if isinstance(binding, dict) else None
            if isinstance(pose, dict):
                self.update_deformation_pose(provider, binding, pose)

    def set_scene(
        self,
        mesh: Any,
        deformation_bindings: dict[str, dict[str, Any]],
        *,
        topology_signature: str = "",
        geometry_revision: int | None = None,
    ) -> None:
        self._scene_mesh = mesh
        self._sync_scene_performance_mode(mesh)
        root = self.rootObject()
        if root is not None:
            root.setProperty(
                "twoSidedScene",
                bool(getattr(mesh, "scene_proxy_objects", []) or []),
            )
        self._editor_gizmo_overlay.update()
        bindings = dict(deformation_bindings or {})
        binding_token = tuple(sorted(
            (
                str(provider),
                id(binding),
                int(binding.get("scene_revision", 0) or 0) if isinstance(binding, dict) else 0,
            )
            for provider, binding in bindings.items()
        ))
        scene_key = (
            id(mesh),
            str(topology_signature or ""),
            int(geometry_revision) if geometry_revision is not None else None,
            binding_token,
        )
        if geometry_revision is not None and scene_key in {self._last_scene_key, self._pending_scene_key}:
            return
        if (
            geometry_revision is not None
            and self.geometry is not None
            and self._last_scene_key is not None
            and self._last_scene_key[0] == id(mesh)
            and self._last_scene_key[1] == str(topology_signature or "")
            and self._last_scene_key[3] == binding_token
            and self.update_positions(mesh)
        ):
            self._last_scene_key = scene_key
            return
        self._pending_deformation_bindings = bindings
        self._pending_scene_key = scene_key
        self.set_mesh(mesh, topology_signature=topology_signature)

    def _sync_scene_performance_mode(self, mesh: Any) -> bool:
        enabled = scene_requires_interactive_performance_mode(mesh)
        root = self.rootObject()
        if root is not None:
            root.setProperty("largeScenePerformanceMode", enabled)
        self._large_scene_performance_mode = enabled
        return enabled

    def update_deformation_pose(
        self,
        provider: str,
        binding: dict[str, Any],
        frame: dict[str, Any],
    ) -> bool:
        changed = bool(
            self.skin_geometry
            and self.skin_matrix_texture
            and self.skin_geometry.upload_pose(provider, binding, frame, self.skin_matrix_texture)
        )
        if changed:
            root = self.rootObject()
            if root is not None:
                root.setProperty("skinReady", True)
                root.setProperty("skinMatrixHeight", max(1.0, float(self.skin_matrix_texture.height)))
        return changed

    def update_positions(self, mesh: Any) -> bool:
        changed = bool(self.geometry and self.geometry.upload_positions(mesh))
        if changed and self.wire_geometry is not None and self._viewport_mode == "wireframe":
            self.wire_geometry.upload_positions(mesh)
            self._wire_mesh_dirty = False
        elif changed:
            self._wire_mesh_dirty = True
        return changed

    def update_proxy_positions(self, mesh: Any, proxy: Any) -> bool:
        """Apply a local editor preview without invalidating scene geometry."""
        changed = bool(self.geometry and self.geometry.upload_proxy_positions(mesh, proxy))
        if changed:
            # Wire geometry is rebuilt only if/when wireframe is requested;
            # shaded editing stays on the bounded partial-upload path.
            self._wire_mesh_dirty = True
        return changed

    def update_fast_snapshots(self, snapshots: dict[str, dict[str, Any]]) -> bool:
        changed = bool(self.geometry and self.geometry.upload_fast_snapshots(snapshots))
        self.last_fast_snapshot_error = (
            str(getattr(self.geometry, "last_fast_snapshot_error", "") or "")
            if self.geometry is not None else ""
        )
        if changed and self.wire_geometry is not None and self._viewport_mode == "wireframe":
            self.wire_geometry.upload_position_matrix(self.geometry._vertex_matrix[:, 0:3])
            self._wire_mesh_dirty = False
        elif changed:
            self._wire_mesh_dirty = True
        return changed

    def set_camera(
        self,
        eye: tuple[float, float, float],
        target: tuple[float, float, float],
        fov_degrees: float,
        aspect_ratio: float = 0.0,
    ) -> None:
        state = (
            tuple(float(value) for value in eye[:3]),
            tuple(float(value) for value in target[:3]),
            max(5.0, min(150.0, float(fov_degrees))),
            max(0.0, float(aspect_ratio or 0.0)),
        )
        self._camera_eye = state[0]
        self._camera_target = state[1]
        if hasattr(self, "_editor_gizmo_overlay"):
            self._editor_gizmo_overlay.update()
        if state == self._last_camera_state:
            return
        self._pending_camera_state = state
        ThreeDGpuViewport._flush_pending_camera(self)

    def _flush_pending_camera(self) -> None:
        state = self._pending_camera_state
        if state is None:
            return
        root = self.rootObject()
        if root is None:
            return
        root.setProperty("cameraEye", QVector3D(*state[0]))
        root.setProperty("cameraTarget", QVector3D(*state[1]))
        root.setProperty("cameraFov", state[2])
        root.setProperty("cameraAspect", state[3])
        self._last_camera_state = state
        self._pending_camera_state = None

    def frame_scene(
        self,
        mesh: Any,
        *,
        fov_degrees: float = 45.0,
        aspect_ratio: float = 0.0,
        padding: float = 1.2,
    ) -> bool:
        """Center and fit a mesh while preserving the current viewing direction."""
        bounds = _mesh_scene_bounds(mesh)
        if bounds is None:
            return False
        minimum, maximum = bounds
        center = tuple((minimum[axis] + maximum[axis]) * 0.5 for axis in range(3))
        half_extent = tuple((maximum[axis] - minimum[axis]) * 0.5 for axis in range(3))
        radius = max(0.001, math.sqrt(sum(component * component for component in half_extent)))
        direction = tuple(self._camera_eye[axis] - self._camera_target[axis] for axis in range(3))
        length = math.sqrt(sum(component * component for component in direction))
        if length <= 1.0e-6 or not math.isfinite(length):
            direction = (0.0, 0.2, 1.0)
            length = math.sqrt(1.04)
        direction = tuple(component / length for component in direction)
        vertical_half = math.radians(max(5.0, min(150.0, float(fov_degrees))) * 0.5)
        aspect = max(0.01, float(aspect_ratio or (self.width() / max(1, self.height()))))
        horizontal_half = math.atan(math.tan(vertical_half) * aspect)
        limiting_half = max(math.radians(2.5), min(vertical_half, horizontal_half))
        distance = max(0.1, radius * max(1.0, float(padding)) / math.sin(limiting_half))
        eye = tuple(center[axis] + direction[axis] * distance for axis in range(3))
        self.set_camera(eye, center, fov_degrees, aspect_ratio)
        self.camera_changed.emit(self._camera_eye, self._camera_target, float(fov_degrees))
        return True

    def set_editor_mode(self, mode: str) -> str:
        """Choose how an ordinary left drag is interpreted by an editor host."""
        value = str(mode or "select").strip().lower()
        aliases = {"selection": "select", "move": "translate"}
        value = aliases.get(value, value)
        if value not in {"select", "translate", "rotate", "scale"}:
            value = "select"
        self._editor_mode = value
        self._update_editor_feedback()
        self._editor_gizmo_overlay.update()
        return value

    def set_editor_axis(self, axis: str = "") -> str:
        value = str(axis or "").strip().lower()
        self._editor_axis = value if value in {"x", "y", "z"} else ""
        self._update_editor_feedback()
        self._editor_gizmo_overlay.update()
        return self._editor_axis

    def set_editor_orientation(self, orientation: str = "world") -> str:
        value = str(orientation or "world").strip().lower()
        self._editor_orientation = value if value in {"world", "local", "parent"} else "world"
        self._update_editor_feedback()
        self._editor_gizmo_overlay.update()
        return self._editor_orientation

    def set_editor_snap_increment(self, increment: float = 0.0) -> float:
        self._editor_snap_increment = max(0.0, float(increment or 0.0))
        self._update_editor_feedback()
        return self._editor_snap_increment

    def set_editor_snap_target(self, target: str = "increment") -> str:
        value = str(target or "increment").strip().lower()
        self._editor_snap_target = value if value in {"increment", "grid", "vertex", "surface"} else "increment"
        self._update_editor_feedback()
        return self._editor_snap_target

    def set_editor_parent_rotation(self, rotation) -> tuple[float, float, float]:
        values = list(rotation or (0.0, 0.0, 0.0)); values += [0.0] * (3 - len(values))
        self._editor_parent_rotation = tuple(float(values[index]) for index in range(3))
        self._editor_gizmo_overlay.update()
        return self._editor_parent_rotation

    def set_editor_pivot(self, mode: str = "object", position=None) -> str:
        value = str(mode or "object").strip().lower()
        self._editor_pivot_mode = value if value in {"object", "selection", "world", "custom"} else "object"
        if position is not None:
            values = list(position); values += [0.0] * (3 - len(values))
            self._editor_custom_pivot = tuple(float(values[index]) for index in range(3))
        self._update_editor_feedback()
        self._editor_gizmo_overlay.update()
        return self._editor_pivot_mode

    def set_editor_selection(self, actor_id: str = "", actor_ids=None) -> str:
        self._editor_selected_actor_id = str(actor_id or "")
        values = {str(value) for value in list(actor_ids or ()) if str(value)}
        if self._editor_selected_actor_id:
            values.add(self._editor_selected_actor_id)
        self._editor_selected_actor_ids = values
        self._update_editor_feedback("SELECTED" if self._editor_selected_actor_id else "")
        self._editor_gizmo_overlay.update()
        return self._editor_selected_actor_id

    def _update_editor_feedback(self, suffix: str = "") -> None:
        axis = self._editor_axis.upper() if self._editor_axis else "FREE"
        snap = (
            self._editor_snap_target.upper()
            if self._editor_snap_target in {"vertex", "surface"}
            else f"{self._editor_snap_target.upper()} {self._editor_snap_increment:g}"
            if self._editor_snap_increment > 0.0 else "SNAP OFF"
        )
        text = (
            f"{self._editor_mode.upper()} · {self._editor_orientation.upper()} · {axis} · "
            f"PIVOT {self._editor_pivot_mode.upper()} · {snap}"
        )
        if suffix:
            text += f" · {suffix}"
        self._editor_feedback_label.setText(text)
        self._editor_feedback_label.adjustSize()
        self._editor_feedback_label.raise_()

    @staticmethod
    def _normal(vector: tuple[float, float, float]) -> tuple[float, float, float]:
        length = math.sqrt(sum(value * value for value in vector))
        if length <= 1.0e-9:
            return (0.0, 0.0, 0.0)
        return tuple(value / length for value in vector)

    @staticmethod
    def _cross(a: tuple[float, float, float], b: tuple[float, float, float]) -> tuple[float, float, float]:
        return (
            a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0],
        )

    @staticmethod
    def _proxy_center(proxy: Any) -> tuple[float, float, float] | None:
        getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
        values = getter("center")
        if not isinstance(values, (list, tuple)) or len(values) < 3:
            transform = getter("local_transform", {}) or {}
            values = transform.get("translation") or transform.get("position")
        if not isinstance(values, (list, tuple)) or len(values) < 3:
            return None
        try:
            return tuple(float(values[index]) for index in range(3))
        except (TypeError, ValueError):
            return None

    def _project_point(self, point: tuple[float, float, float]) -> tuple[float, float, float] | None:
        forward = self._normal(tuple(self._camera_target[i] - self._camera_eye[i] for i in range(3)))
        right = self._normal(self._cross(forward, (0.0, 1.0, 0.0)))
        if right == (0.0, 0.0, 0.0):
            right = self._normal(self._cross(forward, (0.0, 0.0, 1.0)))
        up = self._normal(self._cross(right, forward))
        relative = tuple(point[i] - self._camera_eye[i] for i in range(3))
        depth = sum(relative[i] * forward[i] for i in range(3))
        if depth <= 1.0e-5:
            return None
        horizontal = sum(relative[i] * right[i] for i in range(3))
        vertical = sum(relative[i] * up[i] for i in range(3))
        tangent = math.tan(math.radians(45.0) * 0.5)
        if self._last_camera_state is not None:
            tangent = math.tan(math.radians(float(self._last_camera_state[2])) * 0.5)
        aspect = max(0.01, self.width() / max(1.0, float(self.height())))
        x = self.width() * (0.5 + horizontal / (2.0 * depth * tangent * aspect))
        y = self.height() * (0.5 - vertical / (2.0 * depth * tangent))
        return x, y, depth

    def _selected_proxy(self) -> Any | None:
        actor_id = self._editor_selected_actor_id
        if not actor_id:
            return None
        for proxy in list(getattr(self._scene_mesh, "scene_proxy_objects", []) or []):
            getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
            if str(getter("entity_id") or getter("native_id") or "") == actor_id:
                return proxy
        return None

    def _proxy_render_center(self, proxy: Any) -> tuple[float, float, float] | None:
        """Find the selected actor's center from the geometry actually rendered."""
        mesh = self._scene_mesh
        vertices = list(getattr(mesh, "vertices", []) or [])
        faces = list(getattr(mesh, "faces", []) or [])
        getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
        mesh_data = getter("mesh_data")
        if vertices and mesh_data is not None:
            value = mesh_data.get if hasattr(mesh_data, "get") else lambda key, default=None: getattr(mesh_data, key, default)
            start = max(0, int(value("vertex_start", 0) or 0))
            count = max(0, int(value("vertex_count", 0) or 0))
            indices = list(range(start, min(len(vertices), start + count))) if count else []
            if not indices and faces:
                face_start = max(0, int(value("face_start", 0) or 0))
                face_count = max(0, int(value("face_count", 0) or 0))
                indices = sorted({
                    int(index)
                    for face in faces[face_start : min(len(faces), face_start + face_count)]
                    for index in face[:3]
                    if 0 <= int(index) < len(vertices)
                })
            if indices:
                try:
                    return tuple(
                        sum(float(getattr(vertices[index], axis)) for index in indices) / len(indices)
                        for axis in ("x", "y", "z")
                    )
                except (AttributeError, TypeError, ValueError):
                    pass
        return self._proxy_center(proxy)

    def _proxy_vertex_indices(self, proxy: Any) -> list[int]:
        mesh = self._scene_mesh
        vertices = list(getattr(mesh, "vertices", []) or [])
        faces = list(getattr(mesh, "faces", []) or [])
        getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
        mesh_data = getter("mesh_data")
        if not vertices or mesh_data is None:
            return []
        value = mesh_data.get if hasattr(mesh_data, "get") else lambda key, default=None: getattr(mesh_data, key, default)
        start = max(0, int(value("vertex_start", 0) or 0)); count = max(0, int(value("vertex_count", 0) or 0))
        if count:
            return list(range(start, min(len(vertices), start + count)))
        face_start = max(0, int(value("face_start", 0) or 0)); face_count = max(0, int(value("face_count", 0) or 0))
        result: set[int] = set()
        for face in faces[face_start : min(len(faces), face_start + face_count)]:
            for raw in face[:3]:
                try: index = int(raw)
                except (TypeError, ValueError): continue
                if 0 <= index < len(vertices): result.add(index)
        return sorted(result)

    @staticmethod
    def _convex_hull(points: list[QPointF]) -> list[QPointF]:
        values = sorted({(round(point.x(), 3), round(point.y(), 3)) for point in points})
        if len(values) <= 2:
            return [QPointF(x, y) for x, y in values]
        def cross(origin, a, b): return (a[0] - origin[0]) * (b[1] - origin[1]) - (a[1] - origin[1]) * (b[0] - origin[0])
        lower = []
        for point in values:
            while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0: lower.pop()
            lower.append(point)
        upper = []
        for point in reversed(values):
            while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0: upper.pop()
            upper.append(point)
        return [QPointF(x, y) for x, y in lower[:-1] + upper[:-1]]

    def _selected_screen_hull(self) -> list[QPointF]:
        proxy = self._selected_proxy()
        if proxy is None:
            return []
        vertices = list(getattr(self._scene_mesh, "vertices", []) or [])
        indices = self._proxy_vertex_indices(proxy)
        stride = max(1, len(indices) // 1024)
        points: list[QPointF] = []
        for index in indices[::stride]:
            try: point = tuple(float(getattr(vertices[index], axis)) for axis in ("x", "y", "z"))
            except (AttributeError, IndexError, TypeError, ValueError): continue
            projected = self._project_point(point)
            if projected is not None: points.append(QPointF(projected[0], projected[1]))
        return self._convex_hull(points)

    def _editor_pivot_position(self) -> tuple[float, float, float] | None:
        if self._editor_pivot_mode == "world":
            return (0.0, 0.0, 0.0)
        if self._editor_pivot_mode == "custom" and self._editor_custom_pivot is not None:
            return self._editor_custom_pivot
        if self._editor_pivot_mode == "selection" and self._editor_selected_actor_ids:
            centers = []
            for proxy in list(getattr(self._scene_mesh, "scene_proxy_objects", []) or []):
                getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
                actor_id = str(getter("entity_id") or getter("native_id") or "")
                if actor_id in self._editor_selected_actor_ids:
                    center = self._proxy_render_center(proxy)
                    if center is not None: centers.append(center)
            if centers:
                return tuple(sum(center[index] for center in centers) / len(centers) for index in range(3))
        proxy = self._selected_proxy()
        return self._proxy_render_center(proxy) if proxy is not None else None

    def _selected_gizmo_geometry(self) -> tuple[QPointF, dict[str, QPointF]] | None:
        center = self._editor_pivot_position()
        projected = self._project_point(center) if center is not None else None
        if projected is None:
            return None
        center_screen = QPointF(projected[0], projected[1])
        distance = math.sqrt(sum((center[i] - self._camera_eye[i]) ** 2 for i in range(3)))
        world_length = max(0.05, distance * 0.14)
        endpoints: dict[str, QPointF] = {}
        for axis, vector in {
            "x": (world_length, 0.0, 0.0),
            "y": (0.0, world_length, 0.0),
            "z": (0.0, 0.0, world_length),
        }.items():
            vector = self._orient_translation(vector)
            endpoint = tuple(center[i] + vector[i] for i in range(3))
            screen = self._project_point(endpoint)
            if screen is not None:
                endpoints[axis] = QPointF(screen[0], screen[1])
        return center_screen, endpoints

    @staticmethod
    def _rotation_ring_radii() -> dict[str, float]:
        return {"x": 36.0, "y": 45.0, "z": 54.0}

    @staticmethod
    def _point_segment_distance(point: QPointF, start: QPointF, end: QPointF) -> float:
        dx = end.x() - start.x(); dy = end.y() - start.y()
        length_squared = dx * dx + dy * dy
        if length_squared <= 1.0e-9:
            return math.hypot(point.x() - start.x(), point.y() - start.y())
        amount = max(0.0, min(1.0, ((point.x() - start.x()) * dx + (point.y() - start.y()) * dy) / length_squared))
        nearest_x = start.x() + amount * dx; nearest_y = start.y() + amount * dy
        return math.hypot(point.x() - nearest_x, point.y() - nearest_y)

    def _gizmo_axis_at(self, position: QPointF) -> str:
        geometry = self._selected_gizmo_geometry()
        if geometry is None or self._editor_mode == "select":
            return ""
        center, endpoints = geometry
        if self._editor_mode == "rotate":
            radial = math.hypot(position.x() - center.x(), position.y() - center.y())
            matches = sorted((abs(radial - radius), axis) for axis, radius in self._rotation_ring_radii().items())
            return matches[0][1] if matches and matches[0][0] <= 7.0 else ""
        matches = [
            (self._point_segment_distance(position, center, endpoint), axis)
            for axis, endpoint in endpoints.items()
        ]
        matches.sort()
        return matches[0][1] if matches and matches[0][0] <= 9.0 else ""

    def _orient_translation(self, values: tuple[float, float, float]) -> tuple[float, float, float]:
        if self._editor_orientation == "world":
            return values
        if self._editor_orientation == "parent":
            raw = list(self._editor_parent_rotation)
        else:
            proxy = self._selected_proxy()
            getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
            transform = getter("local_transform", {}) if proxy is not None else {}
            raw = list((transform or {}).get("rotation") or (0.0, 0.0, 0.0))
        raw += [0.0] * (3 - len(raw))
        rx, ry, rz = (math.radians(float(raw[index])) for index in range(3))
        x, y, z = values
        y, z = y * math.cos(rx) - z * math.sin(rx), y * math.sin(rx) + z * math.cos(rx)
        x, z = x * math.cos(ry) + z * math.sin(ry), -x * math.sin(ry) + z * math.cos(ry)
        x, y = x * math.cos(rz) - y * math.sin(rz), x * math.sin(rz) + y * math.cos(rz)
        return x, y, z

    def _snap_transform_payload(self, mode: str, values: tuple[float, float, float]) -> tuple[float, float, float]:
        increment = self._editor_snap_increment
        if increment <= 0.0:
            return values
        if mode == "scale":
            step = increment / 100.0
            return tuple(1.0 + round((value - 1.0) / step) * step for value in values)
        return tuple(round(value / increment) * increment for value in values)

    def _screen_ray(self, position: QPointF) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        forward = self._normal(tuple(self._camera_target[i] - self._camera_eye[i] for i in range(3)))
        right = self._normal(self._cross(forward, (0.0, 1.0, 0.0)))
        if right == (0.0, 0.0, 0.0):
            right = self._normal(self._cross(forward, (0.0, 0.0, 1.0)))
        up = self._normal(self._cross(right, forward))
        fov = float(self._last_camera_state[2]) if self._last_camera_state is not None else 45.0
        tangent = math.tan(math.radians(fov) * 0.5)
        aspect = max(0.01, self.width() / max(1.0, float(self.height())))
        nx = (float(position.x()) / max(1.0, float(self.width())) - 0.5) * 2.0
        ny = (0.5 - float(position.y()) / max(1.0, float(self.height()))) * 2.0
        direction = self._normal(tuple(
            forward[i] + right[i] * nx * tangent * aspect + up[i] * ny * tangent
            for i in range(3)
        ))
        return self._camera_eye, direction

    @staticmethod
    def _ray_triangle_distance(origin, direction, a, b, c) -> float | None:
        edge_a = tuple(b[i] - a[i] for i in range(3))
        edge_b = tuple(c[i] - a[i] for i in range(3))
        pvec = ThreeDGpuViewport._cross(direction, edge_b)
        determinant = sum(edge_a[i] * pvec[i] for i in range(3))
        if abs(determinant) <= 1.0e-9:
            return None
        inverse = 1.0 / determinant
        tvec = tuple(origin[i] - a[i] for i in range(3))
        u = sum(tvec[i] * pvec[i] for i in range(3)) * inverse
        if u < 0.0 or u > 1.0:
            return None
        qvec = ThreeDGpuViewport._cross(tvec, edge_a)
        v = sum(direction[i] * qvec[i] for i in range(3)) * inverse
        if v < 0.0 or u + v > 1.0:
            return None
        distance = sum(edge_b[i] * qvec[i] for i in range(3)) * inverse
        return distance if distance > 1.0e-6 else None

    def _proxy_ray_distance(self, proxy: Any, origin, direction) -> float | None:
        mesh = self._scene_mesh
        vertices = list(getattr(mesh, "vertices", []) or [])
        faces = list(getattr(mesh, "faces", []) or [])
        getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
        mesh_data = getter("mesh_data")
        if not vertices or not faces or mesh_data is None:
            return None
        value = mesh_data.get if hasattr(mesh_data, "get") else lambda key, default=None: getattr(mesh_data, key, default)
        start = max(0, int(value("face_start", 0) or 0))
        count = max(0, int(value("face_count", 0) or 0))
        if count <= 0:
            return None
        nearest = None
        # Picking remains responsive on production meshes while still testing
        # the actor's actual rendered surface rather than its label/center.
        stride = max(1, count // 12000)
        for face in faces[start : min(len(faces), start + count) : stride]:
            try:
                indices = tuple(int(index) for index in face[:3])
                points = [
                    tuple(float(getattr(vertices[index], axis)) for axis in ("x", "y", "z"))
                    for index in indices
                ]
            except (AttributeError, IndexError, TypeError, ValueError):
                continue
            distance = self._ray_triangle_distance(origin, direction, *points)
            if distance is not None and (nearest is None or distance < nearest):
                nearest = distance
        return nearest

    def _surface_snap_point(self, position: QPointF) -> tuple[float, float, float] | None:
        origin, direction = self._screen_ray(position)
        nearest: float | None = None
        for proxy in list(getattr(self._scene_mesh, "scene_proxy_objects", []) or []):
            getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
            actor_id = str(getter("entity_id") or getter("native_id") or "")
            if actor_id in self._editor_selected_actor_ids:
                continue
            distance = self._proxy_ray_distance(proxy, origin, direction)
            if distance is not None and (nearest is None or distance < nearest): nearest = distance
        if nearest is None:
            return None
        return tuple(origin[index] + direction[index] * nearest for index in range(3))

    def _vertex_snap_point(self, position: QPointF) -> tuple[float, float, float] | None:
        mesh = self._scene_mesh
        vertices = list(getattr(mesh, "vertices", []) or [])
        excluded: set[int] = set()
        for proxy in list(getattr(mesh, "scene_proxy_objects", []) or []):
            getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
            actor_id = str(getter("entity_id") or getter("native_id") or "")
            if actor_id in self._editor_selected_actor_ids: excluded.update(self._proxy_vertex_indices(proxy))
        best = None
        stride = max(1, len(vertices) // 25000)
        for index in range(0, len(vertices), stride):
            if index in excluded: continue
            try: point = tuple(float(getattr(vertices[index], axis)) for axis in ("x", "y", "z"))
            except (AttributeError, TypeError, ValueError): continue
            projected = self._project_point(point)
            if projected is None: continue
            distance = math.hypot(projected[0] - position.x(), projected[1] - position.y())
            candidate = (distance, projected[2], point)
            if distance <= 24.0 and (best is None or candidate[:2] < best[:2]): best = candidate
        return best[2] if best else None

    def _actors_in_rect(self, rectangle: QRectF) -> list[str]:
        result = []
        for proxy in list(getattr(self._scene_mesh, "scene_proxy_objects", []) or []):
            getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
            actor_id = str(getter("entity_id") or getter("native_id") or "")
            if not actor_id or bool(getter("deleted", False)) or not bool(getter("visible", True)): continue
            center = self._proxy_render_center(proxy)
            projected = self._project_point(center) if center is not None else None
            if projected is not None and rectangle.contains(QPointF(projected[0], projected[1])): result.append(actor_id)
        return result

    def _constrain_world_delta(self, delta: tuple[float, float, float]) -> tuple[float, float, float]:
        if not self._editor_axis:
            return delta
        axis_index = {"x": 0, "y": 1, "z": 2}[self._editor_axis]
        basis = [0.0, 0.0, 0.0]; basis[axis_index] = 1.0
        oriented = self._orient_translation(tuple(basis))
        amount = sum(delta[index] * oriented[index] for index in range(3))
        return tuple(oriented[index] * amount for index in range(3))

    def _apply_translation_snap_target(self, payload, position: QPointF) -> tuple[float, float, float]:
        pivot = self._editor_pivot_position()
        if pivot is None: return payload
        if self._editor_snap_target == "vertex": target = self._vertex_snap_point(position)
        elif self._editor_snap_target == "surface": target = self._surface_snap_point(position)
        else: target = None
        if target is not None:
            return self._constrain_world_delta(tuple(target[index] - pivot[index] for index in range(3)))
        if self._editor_snap_target == "grid":
            step = self._editor_snap_increment if self._editor_snap_increment > 0.0 else 1.0
            destination = tuple(pivot[index] + payload[index] for index in range(3))
            snapped = tuple(round(value / step) * step for value in destination)
            return self._constrain_world_delta(tuple(snapped[index] - pivot[index] for index in range(3)))
        return payload

    def actor_at(self, position: QPointF) -> str:
        """Return the closest editable actor projected under a viewport position."""
        mesh = self._scene_mesh
        origin, direction = self._screen_ray(position)
        surface_hit: tuple[float, str] | None = None
        best: tuple[float, float, str] | None = None
        for proxy in list(getattr(mesh, "scene_proxy_objects", []) or []):
            getter = proxy.get if hasattr(proxy, "get") else lambda key, default=None: getattr(proxy, key, default)
            actor_id = str(getter("entity_id") or getter("native_id") or "")
            if not actor_id or bool(getter("deleted", False)) or not bool(getter("visible", True)):
                continue
            ray_distance = self._proxy_ray_distance(proxy, origin, direction)
            if ray_distance is not None and (surface_hit is None or ray_distance < surface_hit[0]):
                surface_hit = (ray_distance, actor_id)
            center = self._proxy_center(proxy)
            projected = self._project_point(center) if center is not None else None
            if projected is None:
                continue
            distance = math.hypot(projected[0] - position.x(), projected[1] - position.y())
            if distance > 36.0:
                continue
            candidate = (distance, projected[2], actor_id)
            if best is None or candidate[:2] < best[:2]:
                best = candidate
        return surface_hit[1] if surface_hit else best[2] if best else ""

    def _emit_camera(self) -> None:
        fov = float(self._last_camera_state[2]) if self._last_camera_state is not None else 45.0
        self.set_camera(self._camera_eye, self._camera_target, fov, self.width() / max(1, self.height()))
        self.camera_changed.emit(self._camera_eye, self._camera_target, fov)
        self._editor_gizmo_overlay.update()

    def _orbit(self, dx: float, dy: float) -> None:
        offset = tuple(self._camera_eye[i] - self._camera_target[i] for i in range(3))
        radius = max(0.01, math.sqrt(sum(value * value for value in offset)))
        yaw = math.atan2(offset[0], offset[2]) - dx * 0.008
        pitch = math.asin(max(-0.99, min(0.99, offset[1] / radius))) + dy * 0.008
        pitch = max(-1.52, min(1.52, pitch))
        horizontal = radius * math.cos(pitch)
        self._camera_eye = (
            self._camera_target[0] + math.sin(yaw) * horizontal,
            self._camera_target[1] + math.sin(pitch) * radius,
            self._camera_target[2] + math.cos(yaw) * horizontal,
        )
        self._emit_camera()

    def _pan(self, dx: float, dy: float) -> None:
        forward = self._normal(tuple(self._camera_target[i] - self._camera_eye[i] for i in range(3)))
        right = self._normal(self._cross(forward, (0.0, 1.0, 0.0)))
        up = self._normal(self._cross(right, forward))
        distance = math.sqrt(sum((self._camera_target[i] - self._camera_eye[i]) ** 2 for i in range(3)))
        scale = max(0.001, distance * 0.0015)
        delta = tuple((-dx * right[i] + dy * up[i]) * scale for i in range(3))
        self._camera_eye = tuple(self._camera_eye[i] + delta[i] for i in range(3))
        self._camera_target = tuple(self._camera_target[i] + delta[i] for i in range(3))
        self._emit_camera()

    def _fly(self, key: int, fast: bool = False) -> None:
        forward = self._normal(tuple(self._camera_target[i] - self._camera_eye[i] for i in range(3)))
        right = self._normal(self._cross(forward, (0.0, 1.0, 0.0)))
        distance = math.sqrt(sum((self._camera_target[i] - self._camera_eye[i]) ** 2 for i in range(3)))
        speed = max(0.002, distance * (0.018 if fast else 0.006))
        directions = {
            Qt.Key_W: forward,
            Qt.Key_S: tuple(-value for value in forward),
            Qt.Key_D: right,
            Qt.Key_A: tuple(-value for value in right),
            Qt.Key_E: (0.0, 1.0, 0.0),
            Qt.Key_Q: (0.0, -1.0, 0.0),
        }
        direction = directions.get(key)
        if direction is None:
            return
        delta = tuple(value * speed for value in direction)
        self._camera_eye = tuple(self._camera_eye[i] + delta[i] for i in range(3))
        self._camera_target = tuple(self._camera_target[i] + delta[i] for i in range(3))
        self._emit_camera()

    def _fly_tick(self) -> None:
        if self._pointer_navigation != "orbit" or not self._fly_keys:
            self._fly_timer.stop(); return
        for key in tuple(self._fly_keys): self._fly(key, self._fly_fast)

    def mousePressEvent(self, event) -> None:
        self.setFocus(Qt.MouseFocusReason)
        self._pointer_start = QPointF(event.position())
        self._pointer_last = QPointF(event.position())
        self._pointer_button = event.button()
        self._pointer_moved = False
        alt = bool(event.modifiers() & Qt.AltModifier)
        if event.button() == Qt.MiddleButton or (alt and event.button() == Qt.MiddleButton):
            self._pointer_navigation = "pan"
        elif event.button() == Qt.RightButton or (alt and event.button() == Qt.LeftButton):
            self._pointer_navigation = "orbit"
        else:
            self._pointer_navigation = ""
            gizmo_axis = self._gizmo_axis_at(event.position())
            if gizmo_axis:
                self.set_editor_axis(gizmo_axis)
                self.editor_action_requested.emit(f"axis:{gizmo_axis}")
                self._pointer_actor_id = self._editor_selected_actor_id
            else:
                self._pointer_actor_id = self.actor_at(event.position())
            if self._pointer_actor_id:
                self.set_editor_selection(self._pointer_actor_id)
                self._update_editor_feedback("SELECTED")
                self.editor_selection_requested.emit(
                    self._pointer_actor_id, bool(event.modifiers() & Qt.ControlModifier)
                )
            elif self._editor_mode == "select":
                self._marquee_start = QPointF(event.position())
                self._marquee_end = QPointF(event.position())
                self._editor_gizmo_overlay.update()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        delta = event.position() - self._pointer_last
        total = event.position() - self._pointer_start
        self._pointer_last = QPointF(event.position())
        self._pointer_moved = self._pointer_moved or abs(total.x()) + abs(total.y()) > 3.0
        if self._pointer_navigation == "orbit":
            self._orbit(delta.x(), delta.y())
        elif self._pointer_navigation == "pan":
            self._pan(delta.x(), delta.y())
        elif self._marquee_start is not None:
            self._marquee_end = QPointF(event.position())
            self._editor_gizmo_overlay.update()
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        total = event.position() - self._pointer_start
        if self._marquee_start is not None and self._marquee_end is not None:
            self._marquee_end = QPointF(event.position())
            rectangle = QRectF(self._marquee_start, self._marquee_end).normalized()
            actor_ids = self._actors_in_rect(rectangle) if rectangle.width() > 3.0 or rectangle.height() > 3.0 else []
            self._marquee_start = None; self._marquee_end = None
            self._editor_gizmo_overlay.update()
            if actor_ids:
                self.editor_multi_selection_requested.emit(actor_ids, bool(event.modifiers() & Qt.ControlModifier))
        if (
            not self._pointer_navigation and self._pointer_moved and self._pointer_actor_id
            and self._editor_mode in {"translate", "rotate", "scale"}
        ):
            distance = math.sqrt(sum((self._camera_target[i] - self._camera_eye[i]) ** 2 for i in range(3)))
            if self._editor_mode == "translate":
                forward = self._normal(tuple(self._camera_target[i] - self._camera_eye[i] for i in range(3)))
                right = self._normal(self._cross(forward, (0.0, 1.0, 0.0)))
                up = self._normal(self._cross(right, forward))
                scale = distance * 0.0015
                payload = tuple(
                    right[i] * float(total.x()) * scale + up[i] * float(-total.y()) * scale
                    for i in range(3)
                )
                if self._editor_axis:
                    axis_index = {"x": 0, "y": 1, "z": 2}[self._editor_axis]
                    payload = tuple(payload[i] if i == axis_index else 0.0 for i in range(3))
                payload = self._orient_translation(payload)
                payload = self._apply_translation_snap_target(payload, event.position())
            elif self._editor_mode == "rotate":
                axis_index = {"x": 0, "y": 1, "z": 2}.get(self._editor_axis, 1)
                amount = float(total.x() - total.y()) * 0.5
                payload = tuple(amount if i == axis_index else 0.0 for i in range(3))
            else:
                factor = max(0.05, 1.0 + float(total.x() - total.y()) * 0.01)
                if self._editor_axis:
                    axis_index = {"x": 0, "y": 1, "z": 2}[self._editor_axis]
                    payload = tuple(factor if i == axis_index else 1.0 for i in range(3))
                else:
                    payload = (factor, factor, factor)
            if self._editor_snap_target == "increment":
                payload = self._snap_transform_payload(self._editor_mode, payload)
            self.editor_transform_requested.emit(self._editor_mode, payload)
            self._update_editor_feedback("APPLIED")
        self._pointer_navigation = ""
        self._pointer_button = Qt.NoButton
        self._pointer_actor_id = ""
        self._fly_keys.clear(); self._fly_timer.stop()
        event.accept()

    def wheelEvent(self, event) -> None:
        delta = float(event.angleDelta().y())
        if not delta:
            return
        forward = self._normal(tuple(self._camera_target[i] - self._camera_eye[i] for i in range(3)))
        distance = math.sqrt(sum((self._camera_target[i] - self._camera_eye[i]) ** 2 for i in range(3)))
        step = max(0.01, distance * min(0.8, abs(delta) / 1200.0)) * (1.0 if delta > 0 else -1.0)
        if step > 0:
            step = min(step, max(0.0, distance - 0.02))
        self._camera_eye = tuple(self._camera_eye[i] + forward[i] * step for i in range(3))
        self._emit_camera()
        event.accept()

    def keyPressEvent(self, event) -> None:
        # Q/W/E/S are editor tool shortcuts whenever the camera gesture is no
        # longer physically active.  QQuickWidget can occasionally miss the
        # mouse release when focus moves to an overlay; relying only on the
        # cached navigation string then made E continue flying the camera
        # instead of selecting Rotate.
        if (
            self._pointer_navigation == "orbit"
            and self._pointer_button == Qt.RightButton
            and event.key() in {
                Qt.Key_W, Qt.Key_A, Qt.Key_S, Qt.Key_D, Qt.Key_Q, Qt.Key_E,
            }
        ):
            self._fly_keys.add(event.key()); self._fly_fast = bool(event.modifiers() & Qt.ShiftModifier)
            if not self._fly_timer.isActive(): self._fly_timer.start()
            event.accept(); return
        if event.matches(QKeySequence.Undo):
            self.editor_action_requested.emit("undo"); event.accept(); return
        if event.matches(QKeySequence.Redo):
            self.editor_action_requested.emit("redo"); event.accept(); return
        if event.key() == Qt.Key_D and bool(event.modifiers() & Qt.ControlModifier):
            self.editor_action_requested.emit("duplicate"); event.accept(); return
        actions = {
            Qt.Key_Q: "select", Qt.Key_W: "translate", Qt.Key_E: "rotate",
            Qt.Key_S: "scale", Qt.Key_R: "scale", Qt.Key_K: "key_selected",
            Qt.Key_F: "frame_selected", Qt.Key_Delete: "delete",
        }
        action = actions.get(event.key()) if not (
            event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
        ) else None
        if action:
            if action == "key_selected" and event.isAutoRepeat():
                event.accept(); return
            if action in {"select", "translate", "rotate", "scale"}:
                self.set_editor_mode(action)
            self.editor_action_requested.emit(action); event.accept(); return
        if event.key() in {Qt.Key_X, Qt.Key_Y, Qt.Key_Z} and self._editor_mode != "select":
            axis = {Qt.Key_X: "x", Qt.Key_Y: "y", Qt.Key_Z: "z"}[event.key()]
            self.set_editor_axis("" if self._editor_axis == axis else axis)
            self.editor_action_requested.emit(f"axis:{self._editor_axis}")
            event.accept(); return
        if event.key() == Qt.Key_Escape and self._editor_axis:
            self.set_editor_axis(""); self.editor_action_requested.emit("axis:"); event.accept(); return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() in self._fly_keys:
            self._fly_keys.discard(event.key())
            if not self._fly_keys: self._fly_timer.stop()
            event.accept(); return
        super().keyReleaseEvent(event)

    def update_effects(self, world: Any) -> bool:
        started = time.perf_counter()
        if self.effect_geometry is None:
            return False
        from tech_connector.game_engine.runtime.tc_simulation_render_bridge_service import build_simulation_render_stream

        # Resolve/synchronize the simulation handoff once, then partition live
        # particles once for every renderer. Previously each stream rebuilt the
        # same host arrays and rescanned the whole particle collection.
        render_stream = build_simulation_render_stream(
            world, consumer="qt_quick3d", allow_synchronization=True,
        )
        system = getattr(world, "effect_system", None)
        renderer_by_emitter = {
            str(emitter.emitter_id): dict(emitter.renderer or {})
            for emitter in list(getattr(system, "emitters", []) or [])
        }
        grouped_indices: dict[str, list[int]] = {
            "additive": [], "alpha": [], "refractive": [],
        }
        mesh_indices: dict[str, list[int]] = {}
        for index, particle in enumerate(list(getattr(world, "particles", []) or [])):
            if not bool(getattr(particle, "alive", True)):
                continue
            emitter_id = str(getattr(particle, "emitter_id", "") or "")
            if not emitter_id:
                continue
            renderer = renderer_by_emitter.get(emitter_id, {})
            if str(renderer.get("type") or "").lower() == "mesh":
                mesh_indices.setdefault(emitter_id, []).append(index)
                continue
            mode = str(renderer.get("material_mode") or "").lower()
            if (
                mode in {"refractive", "refraction", "transmission"}
                or float(renderer.get("transmission", 0.0) or 0.0) > 0.0
            ):
                grouped_indices["refractive"].append(index)
            elif str(renderer.get("blend") or renderer.get("blend_mode") or "additive").lower() == "additive":
                grouped_indices["additive"].append(index)
            else:
                grouped_indices["alpha"].append(index)
        self.effect_geometry.upload_world(
            world, self._camera_eye, self._camera_target,
            render_group="additive", maximum_particles=self.effect_particle_budget,
            maximum_distance=self.effect_cull_distance,
            render_stream=render_stream,
            particle_indices=grouped_indices["additive"],
        )
        if self.effect_alpha_geometry is not None:
            self.effect_alpha_geometry.upload_world(
                world, self._camera_eye, self._camera_target,
                render_group="alpha", maximum_particles=self.effect_particle_budget,
                maximum_distance=self.effect_cull_distance,
                render_stream=render_stream,
                particle_indices=grouped_indices["alpha"],
            )
        if self.effect_refractive_geometry is not None:
            self.effect_refractive_geometry.upload_world(
                world, self._camera_eye, self._camera_target,
                render_group="refractive", maximum_particles=self.effect_particle_budget,
                maximum_distance=self.effect_cull_distance,
                render_stream=render_stream,
                particle_indices=grouped_indices["refractive"],
            )
        if self.effect_mesh_geometry is not None:
            emitter_id = self.effect_mesh_geometry.upload_world(world)
            if self.effect_mesh_instancing is not None:
                self.effect_mesh_instancing.upload_world(
                    world,
                    emitter_id,
                    maximum_instances=self.effect_mesh_instance_budget,
                    camera_eye=self._camera_eye,
                    maximum_distance=self.effect_cull_distance,
                    render_stream=render_stream,
                    particle_indices=mesh_indices.get(str(emitter_id), []),
                )
        root = self.rootObject()
        refractive = next((
            dict(emitter.renderer) for emitter in list(getattr(system, "emitters", []) or [])
            if str(emitter.renderer.get("material_mode") or "").lower() in {"refractive", "refraction", "transmission"}
            or float(emitter.renderer.get("transmission", 0.0) or 0.0) > 0.0
        ), None)
        if root is not None and refractive:
            root.setProperty("effectTransmission", max(0.0, min(1.0, float(refractive.get("transmission", 0.92)))))
            root.setProperty("effectIor", max(1.0, min(3.0, float(refractive.get("ior", 1.33)))))
            root.setProperty("effectThickness", max(0.0, float(refractive.get("thickness", 0.18))))
            root.setProperty("effectRoughness", max(0.0, min(1.0, float(refractive.get("roughness", 0.06)))))
            root.setProperty("effectClearcoat", max(0.0, min(1.0, float(refractive.get("clearcoat", 0.45)))))
            root.setProperty("effectAttenuationColor", QColor(str(refractive.get("attenuation_color") or "#b8e8ff")))
            root.setProperty("effectAttenuationDistance", max(0.001, float(refractive.get("attenuation_distance", 2.0))))
        streams = {
            "additive": self.effect_geometry,
            "alpha": self.effect_alpha_geometry,
            "refractive": self.effect_refractive_geometry,
        }
        stream_stats = {
            name: {
                "rendered": int(getattr(geometry, "particle_count", 0)),
                "source": int(getattr(geometry, "source_count", 0)),
                "dropped": int(getattr(geometry, "dropped_count", 0)),
                "upload_ms": float(getattr(geometry, "last_upload_ms", 0.0)),
                "buffer_handoff": dict(getattr(geometry, "last_stream_receipt", {}) or {}),
            }
            for name, geometry in streams.items() if geometry is not None
        }
        mesh_instances = int(getattr(self.effect_mesh_instancing, "instance_count", 0))
        mesh_bytes = len(self.effect_mesh_instancing.getInstanceBuffer()[0]) if self.effect_mesh_instancing is not None else 0
        total_upload_ms = (time.perf_counter() - started) * 1000.0
        self._effect_upload_ema_ms = (
            total_upload_ms if self._effect_upload_ema_ms <= 0.0
            else self._effect_upload_ema_ms * 0.85 + total_upload_ms * 0.15
        )
        if self.effect_adaptive_budget_enabled:
            if self._effect_upload_ema_ms > self.effect_target_upload_ms * 1.2:
                self.effect_particle_budget = max(1000, int(self.effect_particle_budget * 0.86))
                self.effect_mesh_instance_budget = max(1000, int(self.effect_mesh_instance_budget * 0.86))
            elif self._effect_upload_ema_ms < self.effect_target_upload_ms * 0.55:
                self.effect_particle_budget = min(100000, max(self.effect_particle_budget + 1, int(self.effect_particle_budget * 1.08)))
                self.effect_mesh_instance_budget = min(250000, max(self.effect_mesh_instance_budget + 1, int(self.effect_mesh_instance_budget * 1.08)))
        primary_handoff = dict(getattr(self.effect_geometry, "last_stream_receipt", {}) or {})
        render_graph = build_fx_render_graph(primary_handoff)
        render_graph_receipt = render_graph.to_dict()
        render_graph_receipt["qualification"] = qualify_render_graph(render_graph)
        self.effect_stats = {
            "streams": stream_stats,
            "mesh_instances": mesh_instances,
            "mesh_source_particles": int(getattr(self.effect_mesh_instancing, "source_count", 0)),
            "mesh_dropped": int(getattr(self.effect_mesh_instancing, "dropped_count", 0)),
            "mesh_instance_bytes": int(mesh_bytes),
            "mesh_upload_ms": float(getattr(self.effect_mesh_instancing, "last_upload_ms", 0.0)),
            "mesh_buffer_handoff": dict(getattr(self.effect_mesh_instancing, "last_stream_receipt", {}) or {}),
            "draw_calls": sum(1 for item in stream_stats.values() if item["rendered"] > 0) + (1 if mesh_instances else 0),
            "total_rendered": sum(item["rendered"] for item in stream_stats.values()) + mesh_instances,
            "total_dropped": sum(item["dropped"] for item in stream_stats.values()) + int(getattr(self.effect_mesh_instancing, "dropped_count", 0)),
            "total_upload_ms": total_upload_ms,
            "upload_ema_ms": self._effect_upload_ema_ms,
            "target_upload_ms": self.effect_target_upload_ms,
            "adaptive_budget": self.effect_adaptive_budget_enabled,
            "particle_budget_per_stream": self.effect_particle_budget,
            "mesh_instance_budget": self.effect_mesh_instance_budget,
            "cull_distance": self.effect_cull_distance,
            "render_handoff": primary_handoff,
            "render_graph": render_graph_receipt,
        }
        return True

    def configure_effect_budget(
        self,
        *,
        target_upload_ms: float | None = None,
        particle_budget: int | None = None,
        mesh_instance_budget: int | None = None,
        cull_distance: float | None = None,
        adaptive: bool | None = None,
    ) -> dict[str, Any]:
        if target_upload_ms is not None:
            self.effect_target_upload_ms = max(0.25, min(33.0, float(target_upload_ms)))
        if particle_budget is not None:
            self.effect_particle_budget = max(100, min(100000, int(particle_budget)))
        if mesh_instance_budget is not None:
            self.effect_mesh_instance_budget = max(100, min(250000, int(mesh_instance_budget)))
        if cull_distance is not None:
            self.effect_cull_distance = max(0.0, min(100000.0, float(cull_distance)))
        if adaptive is not None:
            self.effect_adaptive_budget_enabled = bool(adaptive)
        result = {
            "target_upload_ms": self.effect_target_upload_ms,
            "particle_budget_per_stream": self.effect_particle_budget,
            "mesh_instance_budget": self.effect_mesh_instance_budget,
            "adaptive": self.effect_adaptive_budget_enabled,
        }
        if cull_distance is not None:
            result["cull_distance"] = self.effect_cull_distance
        return result

    def set_lighting_profile(self, profile_id: str) -> None:
        """Apply a shared engine lighting profile to the interactive DCC viewport."""
        from tech_connector.game_engine.rendering.lighting_profile_service import lighting_profile

        profile = lighting_profile(profile_id)
        profile_key = profile.profile_id
        if profile_key == self._last_lighting_profile and not self._pending_lighting_profile:
            return
        self._pending_lighting_profile = profile_key
        rendering = dict(profile.rendering)
        sun = dict(profile.sun)
        root = self.rootObject()
        if root is None:
            return

        def color(values: Any, fallback: tuple[float, float, float]) -> QColor:
            components = list(values) if isinstance(values, (list, tuple)) else list(fallback)
            components = (components + list(fallback))[:3]
            return QColor.fromRgbF(*(max(0.0, min(1.0, float(item))) for item in components))

        direction = [float(item) for item in list(sun.get("direction") or (-0.45, -1.0, -0.3))[:3]]
        while len(direction) < 3:
            direction.append(0.0)
        length = max(1.0e-8, math.sqrt(sum(item * item for item in direction)))
        direction = [item / length for item in direction]
        pitch = math.degrees(math.asin(max(-1.0, min(1.0, direction[1]))))
        yaw = math.degrees(math.atan2(-direction[0], -direction[2]))
        intensity = max(0.0, float(sun.get("intensity", 4.0)))
        indirect = max(0.0, float(rendering.get("indirect_intensity", 1.0)))
        root.setProperty("lightingModel", str(rendering.get("lighting_model") or "physically_based"))
        sky_color = color(rendering.get("sky_color"), (0.08, 0.18, 0.42))
        ground_color = color(rendering.get("ground_color"), (0.025, 0.035, 0.045))
        sun_color = color(sun.get("color"), (1.0, 0.95, 0.86))
        root.setProperty("sceneClearColor", sky_color)
        root.setProperty("skyGroundColor", ground_color)
        root.setProperty("skyHorizonColor", color(rendering.get("horizon_color"), tuple(
            sky_color.getRgbF()[index] * 0.58 + sun_color.getRgbF()[index] * 0.42
            for index in range(3)
        )))
        root.setProperty("realisticSky", bool(rendering.get("realistic_sky", rendering.get("atmosphere_enabled", True))))
        root.setProperty("cloudCoverage", max(0.0, min(1.0, float(rendering.get("cloud_coverage", 0.42)))))
        root.setProperty("cloudDensity", max(0.0, min(2.0, float(rendering.get("cloud_density", 0.72)))))
        root.setProperty("keyLightColor", sun_color)
        root.setProperty("keyLightBrightness", intensity / 3.65)
        root.setProperty("keyLightEulerX", pitch)
        root.setProperty("keyLightEulerY", yaw)
        root.setProperty("fillLightColor", color(rendering.get("sky_color"), (0.66, 0.79, 1.0)))
        root.setProperty("fillLightBrightness", indirect * 0.38 if intensity > 0.0 else 0.0)
        root.setProperty("environmentExposure", max(0.0, min(16.0, float(rendering.get("exposure", 1.0)))))
        self._last_lighting_profile = profile_key
        self._pending_lighting_profile = ""

    def set_runtime_rendering(
        self,
        rendering: dict[str, Any] | None,
        sun: dict[str, Any] | None = None,
    ) -> bool:
        """Mirror the active runtime world's authored lighting in Garden."""

        root = self.rootObject()
        if root is None or not isinstance(rendering, dict):
            return False
        settings = dict(rendering)
        light = dict(sun or {})

        def color(values: Any, fallback: tuple[float, float, float]) -> QColor:
            components = list(values) if isinstance(values, (list, tuple)) else list(fallback)
            components = (components + list(fallback))[:3]
            return QColor.fromRgbF(*(max(0.0, min(1.0, float(item))) for item in components))

        direction = [float(value) for value in list(light.get("direction") or (-0.35, -1.0, 0.65))[:3]]
        direction += [0.0] * (3 - len(direction))
        length = max(1.0e-8, math.sqrt(sum(value * value for value in direction)))
        direction = [value / length for value in direction]
        intensity = max(0.0, float(light.get("intensity", 2.6)))
        indirect = max(0.0, float(settings.get("indirect_intensity", 1.0)))
        root.setProperty("lightingModel", str(settings.get("lighting_model") or "physically_based"))
        sky_color = color(settings.get("sky_color"), (0.08, 0.18, 0.42))
        ground_color = color(settings.get("ground_color"), (0.025, 0.035, 0.045))
        sun_color = color(light.get("color"), (1.0, 0.96, 0.88))
        root.setProperty("sceneClearColor", sky_color)
        root.setProperty("skyGroundColor", ground_color)
        root.setProperty("skyHorizonColor", color(settings.get("horizon_color"), tuple(
            sky_color.getRgbF()[index] * 0.58 + sun_color.getRgbF()[index] * 0.42
            for index in range(3)
        )))
        root.setProperty("realisticSky", bool(settings.get("realistic_sky", settings.get("atmosphere_enabled", True))))
        root.setProperty("cloudCoverage", max(0.0, min(1.0, float(settings.get("cloud_coverage", 0.42)))))
        root.setProperty("cloudDensity", max(0.0, min(2.0, float(settings.get("cloud_density", 0.72)))))
        root.setProperty("keyLightColor", sun_color)
        root.setProperty("keyLightBrightness", intensity / 3.65)
        root.setProperty("keyLightEulerX", math.degrees(math.asin(max(-1.0, min(1.0, direction[1])))))
        root.setProperty("keyLightEulerY", math.degrees(math.atan2(-direction[0], -direction[2])))
        root.setProperty("fillLightColor", color(settings.get("sky_color"), (0.66, 0.79, 1.0)))
        root.setProperty("fillLightBrightness", indirect * 0.38 if intensity > 0.0 else 0.0)
        root.setProperty("environmentExposure", max(0.0, min(16.0, float(settings.get("exposure", 1.0)))))
        return True

    def _flush_pending_lighting_profile(self) -> None:
        profile_id = self._pending_lighting_profile
        if profile_id:
            self.set_lighting_profile(profile_id)

    def set_viewport_mode(self, mode: str) -> str:
        """Switch editor-only visualization without changing scene assets."""
        normalized = str(mode or "lit").strip().casefold().replace(" ", "_")
        normalized = {
            "lighting": "lighting_only", "lightingonly": "lighting_only",
            "solid": "shaded", "shader": "textured", "lit": "textured",
        }.get(normalized, normalized)
        if normalized not in {"wireframe", "shaded", "textured", "unlit", "lighting_only"}:
            raise ValueError("Viewport mode must be wireframe, shaded, textured, unlit, or lighting_only.")
        self._viewport_mode = normalized
        if (
            normalized == "wireframe"
            and self._wire_mesh_dirty
            and self.wire_geometry is not None
            and self._scene_mesh is not None
        ):
            excluded = static_scene_excluded_proxy_keys(self._scene_mesh)
            self.wire_geometry.upload_mesh(self._scene_mesh, excluded_proxy_keys=excluded)
            self._wire_mesh_dirty = False
        ThreeDGpuViewport._apply_viewport_options(self)
        return normalized

    def set_viewport_exposure(self, multiplier: float) -> float:
        """Set fixed editor exposure without mutating level lighting."""
        self._viewport_exposure = max(0.1, min(8.0, float(multiplier)))
        ThreeDGpuViewport._apply_viewport_options(self)
        return self._viewport_exposure

    def set_grid_visible(self, visible: bool) -> bool:
        self._grid_visible = bool(visible)
        ThreeDGpuViewport._apply_viewport_options(self)
        return self._grid_visible

    def _apply_viewport_options(self) -> None:
        root = self.rootObject()
        if root is None:
            return
        root.setProperty("viewportMode", self._viewport_mode)
        root.setProperty("viewportExposure", self._viewport_exposure)
        root.setProperty("showEditorGrid", self._grid_visible)

    def set_material(
        self,
        *,
        color: QColor,
        roughness: float = 0.5,
        metalness: float = 0.0,
        base_color_texture: str = "",
        normal_texture: str = "",
        roughness_texture: str = "",
        metalness_texture: str = "",
        emission_texture: str = "",
        opacity_texture: str = "",
        emission_color: QColor | str = "#000000",
        environment_texture: str = "",
        exposure: float = 1.0,
        opacity: float = 1.0,
        transmission: float = 0.0,
        ior: float = 1.5,
        thickness: float = 0.0,
        clearcoat: float = 0.0,
        attenuation_color: QColor | str = "#ffffff",
        attenuation_distance: float = 1000.0,
        texture_sources: dict[str, Any] | None = None,
        procedural_shader: dict[str, Any] | None = None,
    ) -> None:
        root = self.rootObject()
        if root is None:
            return
        state = (
            int(QColor(color).rgba()), float(roughness), float(metalness), str(base_color_texture),
            str(normal_texture), str(roughness_texture), str(metalness_texture), str(emission_texture),
            str(opacity_texture), int(QColor(emission_color).rgba()), str(environment_texture), float(exposure),
            float(opacity), float(transmission), float(ior), float(thickness), float(clearcoat),
            int(QColor(attenuation_color).rgba()), float(attenuation_distance),
            repr(sorted(dict(texture_sources or {}).items())), repr(procedural_shader or {}),
        )
        if state == self._last_material_state:
            return
        root.setProperty("materialColor", QColor(color))
        root.setProperty("materialRoughness", max(0.0, min(1.0, float(roughness))))
        root.setProperty("materialMetalness", max(0.0, min(1.0, float(metalness))))
        root.setProperty("materialOpacity", max(0.0, min(1.0, float(opacity))))
        root.setProperty("materialTransmission", max(0.0, min(1.0, float(transmission))))
        root.setProperty("materialIor", max(1.0, min(3.0, float(ior))))
        root.setProperty("materialThickness", max(0.0, float(thickness)))
        root.setProperty("materialClearcoat", max(0.0, min(1.0, float(clearcoat))))
        root.setProperty("materialAttenuationColor", QColor(attenuation_color))
        root.setProperty("materialAttenuationDistance", max(0.001, float(attenuation_distance)))
        root.setProperty("materialEmission", QColor(emission_color))
        root.setProperty("environmentExposure", max(0.0, min(16.0, float(exposure))))
        legacy_sources = {
            "base_color": base_color_texture,
            "normal": normal_texture,
            "specular_roughness": roughness_texture,
            "metalness": metalness_texture,
            "emission_color": emission_texture,
            "opacity": opacity_texture,
        }
        authored_sources = dict(texture_sources or {})
        media_descriptors: dict[str, dict[str, Any]] = {}
        for channel, fallback in legacy_sources.items():
            descriptor = _viewport_media_descriptor(authored_sources.get(channel) or fallback)
            if descriptor:
                media_descriptors[channel] = descriptor
        self.media_texture_stats = plan_media_texture_residency(media_descriptors)
        for deferred_slot in self.media_texture_stats["deferred_slots"]:
            media_descriptors[deferred_slot]["deferred"] = True
        root.setProperty("mediaTextureDescriptors", media_descriptors)
        native_shader = lower_qt_quick3d_shader(procedural_shader) if procedural_shader else {}
        native_ready = bool(native_shader.get("native_executable"))
        preview_ready = False
        if self.procedural_texture is not None:
            preview_ready = bool(procedural_shader) and not native_ready and self.procedural_texture.upload_graph(procedural_shader)
            if native_ready:
                self.procedural_texture.graph = {}
                self.procedural_texture.animated = False
        root.setProperty("proceduralNativeReady", native_ready)
        root.setProperty(
            "proceduralFragmentShader",
            QUrl.fromLocalFile(str(native_shader["shader_path"])) if native_ready else QUrl(),
        )
        root.setProperty("proceduralTextureReady", preview_ready)
        self.media_texture_stats["procedural_shader"] = dict(native_shader)
        if preview_ready:
            self.media_texture_stats["procedural_shader"]["preview"] = dict(self.procedural_texture.receipt)
        self.media_texture_stats.update({"timeline_frame": 0, "timeline_seconds": 0.0, "playing": False})
        for property_name, authored_path in (
            ("baseColorTexture", base_color_texture),
            ("normalTexture", normal_texture),
            ("roughnessTexture", roughness_texture),
            ("metalnessTexture", metalness_texture),
            ("emissionTexture", emission_texture),
            ("opacityTexture", opacity_texture),
            ("environmentTexture", environment_texture),
        ):
            channel = {
                "baseColorTexture": "base_color", "normalTexture": "normal",
                "roughnessTexture": "specular_roughness", "metalnessTexture": "metalness",
                "emissionTexture": "emission_color", "opacityTexture": "opacity",
            }.get(property_name)
            if channel and channel in media_descriptors:
                root.setProperty(property_name, QUrl(media_descriptors[channel]["path"]))
                continue
            texture_path = resolve_project_asset_path(authored_path)
            root.setProperty(
                property_name,
                QUrl.fromLocalFile(str(texture_path)) if texture_path else QUrl(),
            )
        self._last_material_state = state

    def set_media_timeline(
        self,
        frame: int,
        fps: float,
        *,
        frame_start: int = 0,
        playing: bool = False,
    ) -> dict[str, Any]:
        """Seek timeline-synchronized media without advancing decoder clocks independently."""
        relative_frame = max(0, int(frame) - int(frame_start))
        safe_fps = max(1.0, float(fps))
        seconds = relative_frame / safe_fps
        root = self.rootObject()
        if root is not None:
            root.setProperty("mediaTimelineSeconds", float(seconds))
            root.setProperty("mediaTimelinePlaying", bool(playing))
        self.media_texture_stats.update({
            "timeline_frame": int(frame), "relative_frame": relative_frame,
            "timeline_fps": safe_fps, "timeline_seconds": seconds, "playing": bool(playing),
        })
        procedural_receipt = self.media_texture_stats.get("procedural_shader")
        if isinstance(procedural_receipt, dict) and procedural_receipt.get("gpu_execution"):
            procedural_receipt["uniform_time_seconds"] = seconds
            procedural_receipt["cpu_rebake"] = False
        if self.procedural_texture is not None and self.procedural_texture.animated:
            self.procedural_texture.upload_graph(self.procedural_texture.graph, time_seconds=seconds)
            self.media_texture_stats["procedural_shader"] = dict(self.procedural_texture.receipt)
        return dict(self.media_texture_stats)

    def frame_duration_ms(self, fps: float) -> int:
        return max(1, int(math.ceil(1000.0 / max(1.0, float(fps)))))

