"""Build and update the Quick 3D editor grid, scene mesh and wireframe buffers."""
from __future__ import annotations

import math
import struct
import time
from typing import Any

from PySide6.QtCore import QByteArray, QObject
from PySide6.QtGui import QColor, QVector3D
from PySide6.QtQuick3D import QQuick3DGeometry

from tech_connector.game_engine.scene.coordinate_space_service import provider_axis_basis, unit_to_centimeters

try:
    import numpy as np
except Exception:  # pragma: no cover - exercised only in stripped runtime builds.
    np = None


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
