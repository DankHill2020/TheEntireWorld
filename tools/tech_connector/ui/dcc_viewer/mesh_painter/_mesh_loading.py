"""Construct mesh models from files, provider snapshots and combined scenes."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import threading
from typing import TYPE_CHECKING, Any

from PySide6.QtGui import QColor, QImage

from tech_connector.game_engine.scene.coordinate_space_service import (
    SceneNormalization,
    provider_axis_basis,
    provider_bbox_to_shared,
    unit_to_centimeters,
)
from tech_connector.game_engine.scene.federated_scene_service import IDENTITY_MATRIX
from tech_connector.ui.dcc_viewer.mesh_painter.scene_display import (
    dcc_provider_base_key,
    normalization_scene_objects,
    provider_view_colors,
)
from tech_connector.ui.dcc_viewer.mesh_painter.workers import (
    MeshVertex3D,
    SceneProxyInstance,
    SceneProxyMaterialBinding,
    SceneProxyMeshData,
)

if TYPE_CHECKING:
    from tech_connector.ui.dcc_viewer.mesh_painter.geometry import FBXMeshModel


def from_obj(
    cls, mesh_path: str, *, normalize: bool = True, for_assembly: bool = False,
) -> "FBXMeshModel":
    path = Path(mesh_path)
    positions: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    vertices: list[MeshVertex3D] = []
    faces: list[tuple[int, int, int]] = []
    vertex_lookup: dict[tuple[int, int], int] = {}
    mtllibs: list[str] = []
    face_tokens: dict[str, int] = {}

    def vertex_index(token: str) -> int:
        # Face corners usually repeat verbatim. Keep the position/UV lookup
        # too, since distinct normal references can still share one vertex.
        found = face_tokens.get(token)
        if found is not None:
            return found
        parts = token.split("/")
        pos_index = int(parts[0]) - 1
        uv_index = int(parts[1]) - 1 if len(parts) > 1 and parts[1] else -1
        key = (pos_index, uv_index)
        if key in vertex_lookup:
            return vertex_lookup[key]
        x, y, z = positions[pos_index]
        if 0 <= uv_index < len(uvs):
            u, v = uvs[uv_index]
        else:
            u, v = 0.0, 0.0
        face_tokens[token] = vertex_lookup[key] = len(vertices)
        vertices.append(MeshVertex3D(x, y, z, u, v))
        return vertex_lookup[key]

    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("v "):
            parts = line.split()
            if len(parts) >= 4:
                positions.append((float(parts[1]), float(parts[2]), float(parts[3])))
        elif line.startswith("mtllib "):
            mtllibs.extend(line.split()[1:])
        elif line.startswith("vt "):
            parts = line.split()
            if len(parts) >= 3:
                uvs.append((float(parts[1]), float(parts[2])))
        elif line.startswith("f "):
            tokens = line.split()[1:]
            if len(tokens) < 3:
                continue
            first = vertex_index(tokens[0])
            previous = vertex_index(tokens[1])
            for corner in tokens[2:]:
                current = vertex_index(corner)
                faces.append((first, previous, current))
                previous = current

    if not vertices or not faces:
        raise ValueError("OBJ file did not contain usable vertices and faces.")

    if normalize:
        min_x = min(v.x for v in vertices)
        max_x = max(v.x for v in vertices)
        min_y = min(v.y for v in vertices)
        max_y = max(v.y for v in vertices)
        min_z = min(v.z for v in vertices)
        max_z = max(v.z for v in vertices)
        center = ((min_x + max_x) * 0.5, (min_y + max_y) * 0.5, (min_z + max_z) * 0.5)
        scale = max(max_x - min_x, max_y - min_y, max_z - min_z, 0.0001) / 3.0
    for v in vertices:
        if normalize:
            v.x = (v.x - center[0]) / scale
            v.y = (v.y - center[1]) / scale
            v.z = (v.z - center[2]) / scale
        if v.u == 0.0 and v.v == 0.0 and not uvs:
            v.u = max(0.0, min(1.0, (v.x + 1.5) / 3.0))
            v.v = max(0.0, min(1.0, (v.z + 1.5) / 3.0))

    model = cls(path.name, demo_sphere=False)
    model.vertices = vertices
    model.faces = faces
    if for_assembly:
        # This temporary component is read-only. The final editable mesh
        # takes its own per-face copies and records the transformed rest pose.
        model.face_colors = [QColor(190, 196, 205, 255)] * len(faces)
        return model
    model.face_colors = [QColor(190, 196, 205, 255) for _ in faces]
    model.quad_faces = []
    model.quad_face_colors = []
    # Source-unit scene components need only a solid swatch until textured.
    resolution = 1024 if normalize or mtllibs else 1
    model.albedo_texture = QImage(resolution, resolution, QImage.Format_ARGB32_Premultiplied)
    model.albedo_texture.fill(QColor(190, 196, 205, 255))
    texture_path = cls._first_diffuse_texture_from_mtls(path.parent, mtllibs)
    if texture_path:
        model.sample_albedo_path = str(texture_path)
        model._albedo_texture_loaded = False
    model.update_default_pose()
    return model


def from_native_fbx_asset(cls, asset: Any) -> "FBXMeshModel":
    """Build editable render geometry from the Blender-backed native FBX contract."""
    import numpy as np

    manifest = copy.deepcopy(dict(getattr(asset, "manifest", {}) or {}))
    packed_floats = getattr(asset, "floats", None)
    packed_integers = getattr(asset, "integers", None)
    if packed_floats is None or packed_integers is None:
        raise ValueError("Native FBX asset buffers are missing.")
    vertices: list[MeshVertex3D] = []
    faces: list[tuple[int, int, int]] = []
    proxies: list[SceneProxyInstance] = []
    all_positions: list[tuple[float, float, float]] = []
    centimeters_per_blender_unit = max(
        1.0e-12,
        float(manifest.get("unit_scale", 1.0) or 1.0) * 100.0,
    )
    for mesh_index, item in enumerate(manifest.get("meshes") or []):
        source_count = int(item.get("vertex_count", 0) or 0)
        triangle_count = int(item.get("triangle_count", 0) or 0)
        if source_count <= 0 or triangle_count <= 0:
            continue
        position_offset = int(item.get("position_float_offset", 0) or 0)
        index_offset = int(item.get("triangle_index_offset", 0) or 0)
        uv_offset = int(item.get("uv_float_offset", 0) or 0)
        positions = np.frombuffer(
            packed_floats,
            dtype=np.float32,
            count=source_count * 3,
            offset=position_offset * 4,
        ).reshape((-1, 3))
        world = np.asarray(item.get("world_matrix") or IDENTITY_MATRIX, dtype=np.float64).reshape((4, 4))
        positions_h = np.ones((source_count, 4), dtype=np.float64)
        positions_h[:, :3] = positions
        world_positions = (world @ positions_h.T).T[:, :3] * centimeters_per_blender_unit
        authored_transform = (
            dict(item.get("tech_connector_transform") or {})
            if isinstance(item.get("tech_connector_transform"), dict)
            else {}
        )
        authored_translation = np.asarray(
            list(authored_transform.get("translation_shared_cm") or (0.0, 0.0, 0.0))[:3],
            dtype=np.float64,
        )
        authored_rotation = [
            math.radians(float(value))
            for value in list(authored_transform.get("rotation_degrees") or (0.0, 0.0, 0.0))[:3]
        ]
        authored_scale = np.asarray(
            list(authored_transform.get("scale") or (1.0, 1.0, 1.0))[:3],
            dtype=np.float64,
        )
        if len(authored_translation) < 3:
            authored_translation = np.zeros(3, dtype=np.float64)
        if len(authored_rotation) < 3:
            authored_rotation = [0.0, 0.0, 0.0]
        if len(authored_scale) < 3:
            authored_scale = np.ones(3, dtype=np.float64)
        rx, ry, rz = authored_rotation
        cx, sx = math.cos(rx), math.sin(rx)
        cy, sy = math.cos(ry), math.sin(ry)
        cz, sz = math.cos(rz), math.sin(rz)
        rotation_matrix = np.asarray(
            [
                [cy * cz, cz * sx * sy - cx * sz, sx * sz + cx * cz * sy],
                [cy * sz, cx * cz + sx * sy * sz, cx * sy * sz - cz * sx],
                [-sy, cy * sx, cx * cy],
            ],
            dtype=np.float64,
        )
        base_pivot = (world_positions.min(axis=0) + world_positions.max(axis=0)) * 0.5
        world_positions = (
            ((world_positions - base_pivot) * authored_scale) @ rotation_matrix.T
            + base_pivot
            + authored_translation
        )
        source_indices = np.frombuffer(
            packed_integers,
            dtype=np.uint32,
            count=triangle_count * 3,
            offset=index_offset * 4,
        ).astype(np.int64, copy=False)
        uvs = None
        if bool(item.get("has_uvs")):
            uvs = np.frombuffer(
                packed_floats,
                dtype=np.float32,
                count=triangle_count * 3 * 2,
                offset=uv_offset * 4,
            ).reshape((-1, 2))
        vertex_start = len(vertices)
        face_start = len(faces)
        render_source_indices: list[int] = []
        for corner_index, source_index in enumerate(source_indices):
            point = world_positions[int(source_index)]
            uv = uvs[corner_index] if uvs is not None else (0.0, 0.0)
            vertices.append(
                MeshVertex3D(
                    float(point[0]),
                    float(point[1]),
                    float(point[2]),
                    float(uv[0]),
                    float(uv[1]),
                )
            )
            all_positions.append((float(point[0]), float(point[1]), float(point[2])))
            render_source_indices.append(int(source_index))
        for triangle_index in range(triangle_count):
            base = vertex_start + triangle_index * 3
            faces.append((base, base + 1, base + 2))
        materials = []
        texture_bindings: dict[str, str] = {}
        for material in item.get("materials") or []:
            from tech_connector.game_engine.rendering.material_contract import (
                normalize_portable_material,
                viewer_material_approximation,
            )

            portable = normalize_portable_material(
                material,
                source_provider=f"native_{getattr(asset, 'source_format', 'scene')}",
                source_path=str(getattr(asset, "source_path", "") or ""),
            )
            approximation = viewer_material_approximation(portable)
            color_values = list(approximation.get("base_color") or (0.75, 0.78, 0.82, 1.0))
            color = QColor.fromRgbF(*[max(0.0, min(1.0, float(value))) for value in color_values[:4]])
            textures = {
                str(key): str(value)
                for key, value in (approximation.get("textures") or {}).items()
                if value
            }
            if textures and not texture_bindings:
                texture_bindings.update(textures)
            materials.append(SceneProxyMaterialBinding(
                name=str(approximation.get("name") or "Material"),
                color=color,
                texture_paths=textures,
                source_material_id=str(approximation.get("source_material_id") or ""),
                approximation=str(approximation.get("approximation") or "openpbr"),
                roughness=float(approximation.get("roughness", 0.5)),
                metalness=float(approximation.get("metallic", 0.0)),
                specular=float(approximation.get("specular", 0.5)),
                emission_color=tuple(approximation.get("emission_color") or (0.0, 0.0, 0.0)),
                opacity=float(approximation.get("opacity", 1.0)),
                transmission=float(approximation.get("transmission", 0.0)),
                ior=float(approximation.get("ior", 1.5)),
                clearcoat=float(approximation.get("clearcoat", 0.0)),
                texture_color_spaces=dict(approximation.get("texture_color_spaces") or {}),
                texture_sources=dict(approximation.get("texture_sources") or {}),
                procedural_shader=dict(approximation.get("procedural_shader") or {}),
                portable_material=dict(approximation.get("portable_material") or {}),
            ))
        proxy_color = materials[0].color if materials else QColor(190, 196, 205, 255)
        mesh_min = world_positions.min(axis=0)
        mesh_max = world_positions.max(axis=0)
        mesh_center = (mesh_min + mesh_max) * 0.5
        proxies.append(SceneProxyInstance(
            index=mesh_index,
            provider_id="native_fbx",
            native_id=str(item.get("native_id") or item.get("name") or f"Mesh{mesh_index}"),
            name=str(item.get("name") or f"Mesh {mesh_index + 1}"),
            object_type="mesh",
            representation="mesh",
            center=tuple(float(value) for value in mesh_center),
            source_bbox=tuple(float(value) for value in (*mesh_min, *mesh_max)),
            mesh_data=SceneProxyMeshData(
                vertex_start=vertex_start,
                vertex_count=triangle_count * 3,
                face_start=face_start,
                face_count=triangle_count,
                has_uvs=uvs is not None,
                source_vertex_count=source_count,
                source_vertex_indices=render_source_indices,
                topology_state="mesh",
            ),
            materials=materials,
            material_color=QColor(proxy_color),
            fill_color=QColor(proxy_color),
            texture_bindings=texture_bindings,
            source_key=f"native_fbx:{str(item.get('native_id') or item.get('name') or f'Mesh{mesh_index}')}",
            source_transform={
                "world_matrix": list(item.get("world_matrix") or IDENTITY_MATRIX),
                "translation": [float(value) for value in authored_translation],
                "rotation": [math.degrees(value) for value in authored_rotation],
                "scale": [float(value) for value in authored_scale],
            },
            local_transform={
                "world_matrix": list(item.get("world_matrix") or IDENTITY_MATRIX),
                "translation": [float(value) for value in authored_translation],
                "rotation": [math.degrees(value) for value in authored_rotation],
                "scale": [float(value) for value in authored_scale],
            },
        ))
    if not vertices or not faces:
        raise ValueError("The FBX did not contain renderable mesh triangles.")
    mins = tuple(min(point[axis] for point in all_positions) for axis in range(3))
    maxs = tuple(max(point[axis] for point in all_positions) for axis in range(3))
    center = tuple((mins[axis] + maxs[axis]) * 0.5 for axis in range(3))
    extent = max(maxs[axis] - mins[axis] for axis in range(3))
    scale = 4.0 / max(extent, 1.0e-6)
    for vertex in vertices:
        vertex.x = (vertex.x - center[0]) * scale
        vertex.y = (vertex.y - center[1]) * scale
        vertex.z = (vertex.z - center[2]) * scale
    for proxy in proxies:
        proxy.center = tuple((float(proxy.center[axis]) - center[axis]) * scale for axis in range(3))
    model = cls(Path(getattr(asset, "source_path", "Native FBX")).name)
    model.vertices = vertices
    model.faces = faces
    model.face_colors = [QColor(190, 196, 205, 255) for _ in faces]
    model.quad_faces = []
    model.quad_face_colors = []
    model.scene_proxy_objects = proxies
    model.provider_id = "native_fbx"
    model.unit_linear = "meters"
    model.scene_center = center
    model.scene_scale = scale
    model.source_path = str(getattr(asset, "source_path", "") or "")
    model.native_fbx_manifest = manifest
    model.albedo_texture = QImage(1024, 1024, QImage.Format_ARGB32_Premultiplied)
    model.albedo_texture.fill(QColor(190, 196, 205, 255))
    first_texture = next(
        (path for proxy in proxies for path in proxy.texture_bindings.values() if path),
        "",
    )
    if first_texture:
        model.sample_albedo_path = first_texture
        model._albedo_texture_loaded = False
    model.update_default_pose()
    return model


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
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Scene model compilation canceled.")
    provider_id = str(snapshot.get("provider_id") or "provider")
    objects = [
        obj for obj in (snapshot.get("objects") or [])
        if isinstance(obj, dict)
        and obj.get("type") != "error"
        and cls._include_snapshot_object_as_scene_element(obj)
        and len(obj.get("bbox") or []) == 6
    ]
    if not objects:
        raise ValueError("Scene snapshot did not contain visible element bounds.")
    total_faces = sum(
        len((obj.get("geometry") or {}).get("faces") or [])
        for obj in objects if isinstance(obj.get("geometry"), dict)
    )
    processed_faces = 0

    def report_progress(label: str) -> None:
        if callable(progress_callback):
            progress_callback(processed_faces, max(1, total_faces), label)

    report_progress("Preparing scene geometry")
    unit_linear = str(snapshot.get("unit_linear") or "")
    up_axis = str(snapshot.get("up_axis") or "")
    provider_base = dcc_provider_base_key(provider_id)
    basis = provider_axis_basis(provider_base, up_axis)
    source_axes = (
        basis.shared_x_from_native,
        basis.shared_y_from_native,
        basis.shared_z_from_native,
    )
    source_unit_scale = unit_to_centimeters(unit_linear, provider_base)

    def bbox_to_view_bounds(bbox_values: list[Any]) -> tuple[float, float, float, float, float, float]:
        return provider_bbox_to_shared(provider_id, bbox_values, unit_linear, up_axis)

    all_bounds = [bbox_to_view_bounds(obj["bbox"]) for obj in normalization_scene_objects(objects)]
    min_x = min(float(b[0]) for b in all_bounds)
    min_y = min(float(b[1]) for b in all_bounds)
    min_z = min(float(b[2]) for b in all_bounds)
    max_x = max(float(b[3]) for b in all_bounds)
    max_y = max(float(b[4]) for b in all_bounds)
    max_z = max(float(b[5]) for b in all_bounds)
    center = scene_center or (
        (min_x + max_x) * 0.5,
        (min_y + max_y) * 0.5,
        (min_z + max_z) * 0.5,
    )
    extent = max(max_x - min_x, max_y - min_y, max_z - min_z, 0.001)
    scale = float(scene_scale) if scene_scale is not None else 4.0 / extent

    model = object.__new__(cls)
    model.name = "Scene Snapshot"
    model.vertices = []
    model.faces = []
    model.quad_faces = []
    model.face_colors = []
    model.quad_face_colors = []
    model.face_proxy_indices = []
    model.quad_proxy_indices = []
    model.scene_proxy_objects = []
    model.source_texture_images = {}
    model.provider_id = provider_id
    model.unit_linear = unit_linear
    model.up_axis = up_axis
    model.scene_center = center
    model.scene_scale = scale
    model.proxy_fill_color, model.proxy_wire_color = provider_view_colors(model.provider_id)
    model.albedo_texture = QImage(1024, 1024, QImage.Format_ARGB32_Premultiplied)
    model.albedo_texture.fill(model.proxy_fill_color)

    def normalize_point(x: float, y: float, z: float) -> tuple[float, float, float]:
        return (
            (float(x) - center[0]) * scale,
            (float(y) - center[1]) * scale,
            (float(z) - center[2]) * scale,
        )

    def source_point_to_view(point: list[Any] | tuple[Any, ...]) -> tuple[float, float, float]:
        native = (float(point[0]), float(point[1]), float(point[2]))
        shared = tuple(
            native[axis_index] * axis_sign * source_unit_scale
            for axis_index, axis_sign in source_axes
        )
        return normalize_point(shared[0], shared[1], shared[2])

    real_mesh_count = 0
    bounds_fallback_count = 0

    def material_binding_for_object(obj: dict[str, Any]) -> SceneProxyMaterialBinding:
        material = obj.get("material") if isinstance(obj.get("material"), dict) else {}
        from tech_connector.game_engine.rendering.material_contract import (
            normalize_portable_material,
            viewer_material_approximation,
        )

        portable = normalize_portable_material(
            material,
            source_provider=provider_id,
            source_path=str(snapshot.get("scene") or ""),
        )
        approximation = viewer_material_approximation(portable)
        color_values = list(approximation.get("base_color") or (0.75, 0.78, 0.82, 1.0))
        name = str(approximation.get("name") or "")
        texture_paths = dict(approximation.get("textures") or {})
        roughness = float(approximation.get("roughness", 0.5))
        metalness = float(approximation.get("metallic", 0.0))
        specular = float(approximation.get("specular", 0.5))
        emission_color = tuple(approximation.get("emission_color") or (0.0, 0.0, 0.0))
        opacity = float(approximation.get("opacity", 1.0))
        transmission = float(approximation.get("transmission", 0.0))
        ior = float(approximation.get("ior", 1.5))
        thickness = max(0.0, float(material.get("thickness", material.get("thickness_factor", 0.0)) or 0.0))
        clearcoat = float(approximation.get("clearcoat", 0.0))
        attenuation_color = str(material.get("attenuation_color") or "#ffffff")
        attenuation_distance = max(0.001, float(material.get("attenuation_distance", 1000.0) or 1000.0))
        color = QColor(
            max(0, min(255, int(float(color_values[0]) * 255))),
            max(0, min(255, int(float(color_values[1]) * 255))),
            max(0, min(255, int(float(color_values[2]) * 255))),
            int(opacity * 255),
        )
        return SceneProxyMaterialBinding(
            name=name,
            color=color,
            texture_paths=dict(texture_paths),
            source_material_id=str(approximation.get("source_material_id") or name),
            approximation=str(approximation.get("approximation") or "openpbr"),
            roughness=roughness,
            metalness=metalness,
            specular=specular,
            emission_color=emission_color,
            opacity=opacity,
            transmission=transmission,
            ior=ior,
            thickness=thickness,
            clearcoat=clearcoat,
            attenuation_color=attenuation_color,
            attenuation_distance=attenuation_distance,
            texture_color_spaces=dict(approximation.get("texture_color_spaces") or {}),
            texture_sources=dict(approximation.get("texture_sources") or {}),
            procedural_shader=dict(approximation.get("procedural_shader") or {}),
            portable_material=dict(approximation.get("portable_material") or {}),
        )

    def material_bindings_for_object(obj: dict[str, Any]) -> list[SceneProxyMaterialBinding]:
        payloads = [
            material for material in (obj.get("materials") or [])
            if isinstance(material, dict)
        ]
        if isinstance(obj.get("material"), dict):
            payloads.insert(0, obj["material"])
        bindings: list[SceneProxyMaterialBinding] = []
        seen: set[str] = set()
        for material in payloads:
            binding = material_binding_for_object({**obj, "material": material})
            material_id = str(binding.source_material_id or binding.name)
            if material_id in seen:
                continue
            seen.add(material_id)
            bindings.append(binding)
        return bindings or [material_binding_for_object(obj)]

    def add_bounds_box(obj: dict[str, Any], index: int, material_color: QColor) -> tuple[float, float, float]:
        bbox = list(bbox_to_view_bounds(obj["bbox"]))
        raw_size = (
            max(0.001, bbox[3] - bbox[0]),
            max(0.001, bbox[4] - bbox[1]),
            max(0.001, bbox[5] - bbox[2]),
        )
        min_proxy_size = max(0.025, extent * 0.006)
        if raw_size[0] <= 0.001:
            bbox[0] -= min_proxy_size
            bbox[3] += min_proxy_size
        if raw_size[1] <= 0.001:
            bbox[1] -= min_proxy_size
            bbox[4] += min_proxy_size
        if raw_size[2] <= 0.001:
            bbox[2] -= min_proxy_size
            bbox[5] += min_proxy_size

        corners = [
            normalize_point(bbox[0], bbox[1], bbox[2]),
            normalize_point(bbox[3], bbox[1], bbox[2]),
            normalize_point(bbox[3], bbox[4], bbox[2]),
            normalize_point(bbox[0], bbox[4], bbox[2]),
            normalize_point(bbox[0], bbox[1], bbox[5]),
            normalize_point(bbox[3], bbox[1], bbox[5]),
            normalize_point(bbox[3], bbox[4], bbox[5]),
            normalize_point(bbox[0], bbox[4], bbox[5]),
        ]
        start = len(model.vertices)
        for x, y, z in corners:
            model.vertices.append(MeshVertex3D(x, y, z, 0.5, 0.5))

        quads = [
            (0, 1, 2, 3),
            (4, 7, 6, 5),
            (0, 4, 5, 1),
            (1, 5, 6, 2),
            (2, 6, 7, 3),
            (3, 7, 4, 0),
        ]
        for q1, q2, q3, q4 in quads:
            model.quad_faces.append((start + q1, start + q2, start + q3, start + q4))
            model.quad_face_colors.append(QColor(material_color))
            model.quad_proxy_indices.append(index)
            model.faces.append((start + q1, start + q2, start + q3))
            model.face_colors.append(QColor(material_color))
            model.face_proxy_indices.append(index)
            model.faces.append((start + q1, start + q3, start + q4))
            model.face_colors.append(QColor(material_color))
            model.face_proxy_indices.append(index)

        return normalize_point(
            (bbox[0] + bbox[3]) * 0.5,
            (bbox[1] + bbox[4]) * 0.5,
            (bbox[2] + bbox[5]) * 0.5,
        )

    def add_mesh_geometry(
        obj: dict[str, Any],
        proxy_index: int,
        material_color: QColor,
        material_colors_by_face: dict[int, QColor] | None = None,
    ) -> tuple[tuple[float, float, float] | None, list[int], int, bool]:
        nonlocal processed_faces
        geometry = obj.get("geometry") or {}
        if geometry.get("representation") != "mesh":
            return None, [], 0, False
        source_vertices = geometry.get("vertices") or []
        source_faces = geometry.get("faces") or []
        if not source_vertices or not source_faces:
            return None, [], 0, False
        # Shaded editor startup does not sample textures. Avoid splitting
        # source vertices at every UV seam until textured mode is actually
        # requested; the raw snapshot retains the authored UV arrays.
        source_uvs = (geometry.get("uvs") or []) if use_texture_coordinates else []
        face_uv_indices = (geometry.get("face_uv_indices") or []) if use_texture_coordinates else []
        start = len(model.vertices)
        faces_before = len(model.faces)
        quads_before = len(model.quad_faces)
        face_colors_before = len(model.face_colors)
        quad_colors_before = len(model.quad_face_colors)
        render_vertex_by_corner: dict[tuple[int, int], int] = {}
        render_source_indices: list[int] = []

        def render_vertex(source_index: int, uv_index: int) -> int | None:
            if not 0 <= source_index < len(source_vertices):
                return None
            valid_uv_index = uv_index if 0 <= uv_index < len(source_uvs) else -1
            key = (source_index, valid_uv_index)
            cached = render_vertex_by_corner.get(key)
            if cached is not None:
                return cached
            point = source_vertices[source_index]
            if not isinstance(point, (list, tuple)) or len(point) < 3:
                return None
            x, y, z = source_point_to_view(point)
            if valid_uv_index >= 0:
                uv = source_uvs[valid_uv_index]
                u = float(uv[0]) if isinstance(uv, (list, tuple)) and len(uv) >= 2 else 0.5
                v = float(uv[1]) if isinstance(uv, (list, tuple)) and len(uv) >= 2 else 0.5
            else:
                u, v = 0.5, 0.5
            render_index = len(model.vertices)
            model.vertices.append(MeshVertex3D(x, y, z, u, v))
            render_source_indices.append(source_index)
            render_vertex_by_corner[key] = render_index
            return render_index

        for face_index, face in enumerate(source_faces):
            if face_index % 2048 == 0 and cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Scene model compilation canceled.")
            if face_index % 4096 == 0:
                report_progress("Building viewport geometry")
            if not isinstance(face, (list, tuple)) or len(face) < 3:
                processed_faces += 1
                continue
            source_face_uvs = face_uv_indices[face_index] if face_index < len(face_uv_indices) else []
            indices: list[int] = []
            for corner_index, raw_index in enumerate(face):
                try:
                    source_index = int(raw_index)
                except Exception:
                    continue
                try:
                    uv_index = int(source_face_uvs[corner_index]) if corner_index < len(source_face_uvs) else -1
                except Exception:
                    uv_index = -1
                index = render_vertex(source_index, uv_index)
                if index is not None:
                    indices.append(index)
            if len(indices) < 3:
                continue
            face_color = (material_colors_by_face or {}).get(face_index, material_color)
            if len(indices) == 4:
                model.quad_faces.append(tuple(indices))
                model.quad_face_colors.append(QColor(face_color))
                model.quad_proxy_indices.append(proxy_index)
            for offset in range(1, len(indices) - 1):
                model.faces.append((indices[0], indices[offset], indices[offset + 1]))
                model.face_colors.append(QColor(face_color))
                model.face_proxy_indices.append(proxy_index)
            processed_faces += 1
        if len(model.faces) == faces_before:
            model.vertices = model.vertices[:start]
            model.quad_faces = model.quad_faces[:quads_before]
            model.face_colors = model.face_colors[:face_colors_before]
            model.quad_face_colors = model.quad_face_colors[:quad_colors_before]
            model.face_proxy_indices = model.face_proxy_indices[:face_colors_before]
            model.quad_proxy_indices = model.quad_proxy_indices[:quad_colors_before]
            return None, [], 0, False
        bbox = list(bbox_to_view_bounds(obj["bbox"]))
        return (
            normalize_point(
                (bbox[0] + bbox[3]) * 0.5,
                (bbox[1] + bbox[4]) * 0.5,
                (bbox[2] + bbox[5]) * 0.5,
            ),
            render_source_indices,
            len(source_vertices),
            bool(source_uvs and face_uv_indices),
        )

    for index, obj in enumerate(objects):
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Scene model compilation canceled.")
        material_bindings = material_bindings_for_object(obj)
        material_binding = material_bindings[0]
        material_color = QColor(material_binding.color)
        material_color_by_id = {
            str(binding.source_material_id or binding.name): QColor(binding.color)
            for binding in material_bindings
        }
        material_colors_by_face: dict[int, QColor] = {}
        for assignment in obj.get("material_assignments") or []:
            if not isinstance(assignment, dict):
                continue
            assignment_color = material_color_by_id.get(str(
                assignment.get("material_id") or assignment.get("source_material_id") or ""
            ))
            if assignment_color is None:
                continue
            for raw_face_index in assignment.get("face_indices") or assignment.get("faces") or []:
                try:
                    material_colors_by_face[int(raw_face_index)] = assignment_color
                except (TypeError, ValueError):
                    continue
        vertex_start = len(model.vertices)
        face_start = len(model.faces)
        quad_start = len(model.quad_faces)
        center_point, source_vertex_indices, source_vertex_count, has_uvs = add_mesh_geometry(
            obj,
            index,
            material_color,
            material_colors_by_face,
        )
        representation = "mesh"
        if center_point is None:
            center_point = add_bounds_box(obj, index, material_color)
            representation = "bounds"
            source_vertex_indices = list(range(len(model.vertices) - vertex_start))
            source_vertex_count = len(source_vertex_indices)
            has_uvs = False
            bounds_fallback_count += 1
        else:
            real_mesh_count += 1
        cx, cy, cz = center_point
        raw_transform_pivot = obj.get("rotate_pivot")
        transform_pivot = (
            source_point_to_view(raw_transform_pivot)
            if isinstance(raw_transform_pivot, (list, tuple)) and len(raw_transform_pivot) >= 3
            else None
        )
        source_transform = {
            "translation": obj.get("translation"),
            "rotation": obj.get("rotation"),
            "scale": obj.get("scale"),
            "world_matrix": obj.get("world_matrix"),
            "parent_native_id": obj.get("parent_native_id") or obj.get("dag_parent_native_id"),
            "rotate_pivot": obj.get("rotate_pivot"),
            "scale_pivot": obj.get("scale_pivot"),
        }
        geometry = obj.get("geometry") if isinstance(obj.get("geometry"), dict) else {}
        source_signature = json.dumps(
            {
                "bbox": obj.get("bbox"),
                "transform": source_transform,
                "geometry": {
                    "representation": geometry.get("representation"),
                    "vertex_count": len(geometry.get("vertices") or []),
                    "face_count": len(geometry.get("faces") or []),
                },
            },
            sort_keys=True,
            default=str,
        )
        native_id = str(obj.get("native_id") or "")
        source_display_color = obj.get("display_color")
        object_wire_color = QColor(model.proxy_wire_color)
        if isinstance(source_display_color, (list, tuple)) and len(source_display_color) >= 3:
            object_wire_color = QColor.fromRgbF(
                max(0.0, min(1.0, float(source_display_color[0]))),
                max(0.0, min(1.0, float(source_display_color[1]))),
                max(0.0, min(1.0, float(source_display_color[2]))),
                1.0,
            )
        proxy = SceneProxyInstance(
            index=index,
            provider_id=model.provider_id,
            native_id=native_id,
            name=str(obj.get("name") or obj.get("native_id") or f"{model.provider_id}_object_{index}"),
            object_type=str(obj.get("type") or "mesh"),
            representation=representation,
            center=(cx, cy, cz),
            transform_pivot=transform_pivot,
            source_bbox=tuple(float(v) for v in bbox_to_view_bounds(obj["bbox"])),
            curve_paths=[
                [source_point_to_view(point) for point in path if isinstance(point, (list, tuple)) and len(point) >= 3]
                for path in (obj.get("curve_paths") or [])[:4]
                if isinstance(path, list)
            ],
            mesh_data=SceneProxyMeshData(
                vertex_start=vertex_start,
                vertex_count=len(model.vertices) - vertex_start,
                face_start=face_start,
                face_count=len(model.faces) - face_start,
                quad_start=quad_start,
                quad_count=len(model.quad_faces) - quad_start,
                has_uvs=has_uvs,
                source_vertex_count=source_vertex_count,
                source_vertex_indices=source_vertex_indices,
                topology_state=representation,
            ),
            materials=material_bindings,
            material_color=material_color,
            fill_color=QColor(model.proxy_fill_color),
            wire_color=object_wire_color,
            source_transform=source_transform,
            light_data=dict(obj.get("light") or {}),
            local_transform=dict(source_transform),
            source_signature=source_signature,
            source_key=f"{model.provider_id}:{native_id or obj.get('name') or index}",
            texture_bindings={
                channel: path
                for binding in material_bindings
                for channel, path in binding.texture_paths.items()
            },
            visible=bool(obj.get("visible", True)),
        )
        model.scene_proxy_objects.append(proxy)
    scene_name = Path(str(snapshot.get("scene") or "")).name or "Untitled Scene"
    provider_name = model.provider_id[:1].upper() + model.provider_id[1:]
    model.name = (
        f"{provider_name}: {scene_name} "
        f"({real_mesh_count} meshes, {bounds_fallback_count} bounds)"
    )
    processed_faces = total_faces
    report_progress("Viewport geometry ready")
    model.texture_coordinates_compiled = bool(use_texture_coordinates)
    model.update_default_pose()
    return model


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
    valid_snapshots = []
    all_bounds = []
    normalization_entries = []
    for snapshot in snapshots:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Scene model compilation canceled.")
        objects = [
            obj for obj in (snapshot.get("objects") or [])
            if isinstance(obj, dict)
            and obj.get("type") != "error"
            and cls._include_snapshot_object_as_scene_element(obj)
            and len(obj.get("bbox") or []) == 6
        ]
        if objects:
            valid_snapshots.append(snapshot)
            provider_id = str(snapshot.get("provider_id") or "provider")
            unit_linear = str(snapshot.get("unit_linear") or "")
            up_axis = str(snapshot.get("up_axis") or "")
            for obj in objects:
                normalization_entries.append((obj, provider_bbox_to_shared(provider_id, obj["bbox"], unit_linear, up_axis)))
    selected_objects = {id(obj) for obj in normalization_scene_objects([obj for obj, _bounds in normalization_entries])}
    all_bounds = [bounds for obj, bounds in normalization_entries if id(obj) in selected_objects]
    retained = [model for model in (retained_models or []) if model and getattr(model, "vertices", None)]
    all_bounds.extend(cls._shared_bounds_for_model(model) for model in retained)
    if not all_bounds:
        raise ValueError("No scene sources contained renderable geometry.")

    if scene_center is None or scene_scale is None:
        normalization = SceneNormalization.from_bounds(all_bounds)
        center = normalization.center
        scale = normalization.scale
    else:
        center = scene_center
        scale = float(scene_scale)
    models = []
    for snapshot in valid_snapshots:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Scene model compilation canceled.")
        models.append(cls.from_scene_snapshot(
            snapshot,
            scene_center=center,
            scene_scale=scale,
            use_texture_coordinates=use_texture_coordinates,
            cancel_event=cancel_event,
        ))
    models.extend(retained)
    if len(models) == 1 and not retained:
        models[0].name = name
        return models[0]
    combined = cls.combine_scene_models(
        models,
        name=name,
        scene_center=center,
        scene_scale=scale,
        cancel_event=cancel_event,
    )
    combined.texture_coordinates_compiled = bool(use_texture_coordinates)
    return combined


def shared_bounds_for_model(model: "FBXMeshModel") -> tuple[float, float, float, float, float, float]:
    """Recover source-space bounds from a model's normalized render vertices."""
    vertices = list(getattr(model, "vertices", []) or [])
    if not vertices:
        raise ValueError("A retained scene model has no vertices.")
    center = tuple(float(value) for value in getattr(model, "scene_center", (0.0, 0.0, 0.0)))
    scale = max(1.0e-12, float(getattr(model, "scene_scale", 1.0) or 1.0))
    shared = [
        (
            float(vertex.x) / scale + center[0],
            float(vertex.y) / scale + center[1],
            float(vertex.z) / scale + center[2],
        )
        for vertex in vertices
    ]
    return (
        min(point[0] for point in shared),
        min(point[1] for point in shared),
        min(point[2] for point in shared),
        max(point[0] for point in shared),
        max(point[1] for point in shared),
        max(point[2] for point in shared),
    )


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
    valid_models = [model for model in models if model and getattr(model, "vertices", None)]
    if not valid_models:
        raise ValueError("No scene models contained renderable geometry.")

    center = tuple(
        float(value)
        for value in (
            scene_center
            if scene_center is not None
            else getattr(valid_models[0], "scene_center", (0.0, 0.0, 0.0))
        )
    )
    scale = float(
        scene_scale
        if scene_scale is not None
        else getattr(valid_models[0], "scene_scale", 1.0)
    )
    scale = max(1.0e-12, scale)

    combined = object.__new__(cls)
    combined.name = name
    combined.vertices = []
    combined.faces = []
    combined.quad_faces = []
    combined.face_colors = []
    combined.quad_face_colors = []
    combined.face_proxy_indices = []
    combined.quad_proxy_indices = []
    combined.scene_proxy_objects = []
    combined.source_texture_images = {}
    combined.provider_id = "federated"
    combined.unit_linear = "centimeters"
    combined.up_axis = "Y"
    combined.scene_center = center
    combined.scene_scale = scale
    combined.proxy_fill_color, combined.proxy_wire_color = provider_view_colors("tech_connector")
    combined.albedo_texture = QImage(1024, 1024, QImage.Format_ARGB32_Premultiplied)
    combined.albedo_texture.fill(QColor(125, 145, 170, 255))

    for model in valid_models:
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("Scene model compilation canceled.")
        combined.source_texture_images.update(getattr(model, "source_texture_images", {}) or {})
        source_center = tuple(float(value) for value in getattr(model, "scene_center", center))
        source_scale = max(1.0e-12, float(getattr(model, "scene_scale", scale) or scale))

        def reframe(point: tuple[float, float, float]) -> tuple[float, float, float]:
            shared = tuple(float(point[axis]) / source_scale + source_center[axis] for axis in range(3))
            return tuple((shared[axis] - center[axis]) * scale for axis in range(3))

        offset = len(combined.vertices)
        face_offset = len(combined.faces)
        quad_offset = len(combined.quad_faces)
        proxy_offset = len(combined.scene_proxy_objects)
        for vertex_index, vertex in enumerate(model.vertices):
            if vertex_index % 4096 == 0 and cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Scene model compilation canceled.")
            x, y, z = reframe((vertex.x, vertex.y, vertex.z))
            combined.vertices.append(MeshVertex3D(x, y, z, float(vertex.u), float(vertex.v)))
        combined.faces.extend((a + offset, b + offset, c + offset) for a, b, c in getattr(model, "faces", []))
        combined.face_colors.extend(getattr(model, "face_colors", []) or [getattr(model, "proxy_fill_color", QColor(125, 145, 170, 255)) for _ in getattr(model, "faces", [])])
        source_face_proxy_indices = list(getattr(model, "face_proxy_indices", []) or [])
        source_proxy_count = len(getattr(model, "scene_proxy_objects", []) or [])
        for source_face_index in range(len(getattr(model, "faces", []) or [])):
            raw_proxy_index = (
                int(source_face_proxy_indices[source_face_index])
                if source_face_index < len(source_face_proxy_indices) else -1
            )
            combined.face_proxy_indices.append(
                proxy_offset + raw_proxy_index
                if 0 <= raw_proxy_index < source_proxy_count else -1
            )
        combined.quad_faces.extend(
            (a + offset, b + offset, c + offset, d + offset)
            for a, b, c, d in getattr(model, "quad_faces", [])
        )
        combined.quad_face_colors.extend(getattr(model, "quad_face_colors", []) or [getattr(model, "proxy_fill_color", QColor(125, 145, 170, 255)) for _ in getattr(model, "quad_faces", [])])
        source_quad_proxy_indices = list(getattr(model, "quad_proxy_indices", []) or [])
        for source_quad_index in range(len(getattr(model, "quad_faces", []) or [])):
            raw_proxy_index = (
                int(source_quad_proxy_indices[source_quad_index])
                if source_quad_index < len(source_quad_proxy_indices) else -1
            )
            combined.quad_proxy_indices.append(
                proxy_offset + raw_proxy_index
                if 0 <= raw_proxy_index < source_proxy_count else -1
            )
        for proxy in getattr(model, "scene_proxy_objects", []) or []:
            cloned_proxy = copy.deepcopy(proxy)
            if isinstance(cloned_proxy, SceneProxyInstance):
                cloned_proxy.index = len(combined.scene_proxy_objects)
                cloned_proxy.center = reframe(tuple(cloned_proxy.center))
                cloned_proxy.curve_paths = [
                    [reframe(tuple(point)) for point in path]
                    for path in cloned_proxy.curve_paths
                ]
                cloned_proxy.mesh_data.vertex_start += offset
                cloned_proxy.mesh_data.face_start += face_offset
                cloned_proxy.mesh_data.quad_start += quad_offset
            elif isinstance(cloned_proxy, dict):
                cloned_proxy["index"] = len(combined.scene_proxy_objects)
                if isinstance(cloned_proxy.get("center"), (list, tuple)) and len(cloned_proxy["center"]) >= 3:
                    cloned_proxy["center"] = reframe(tuple(cloned_proxy["center"][:3]))
                mesh_data = cloned_proxy.get("mesh_data")
                if isinstance(mesh_data, dict):
                    mesh_data["vertex_start"] = int(mesh_data.get("vertex_start", 0) or 0) + offset
                    mesh_data["face_start"] = int(mesh_data.get("face_start", 0) or 0) + face_offset
                    mesh_data["quad_start"] = int(mesh_data.get("quad_start", 0) or 0) + quad_offset
            combined.scene_proxy_objects.append(cloned_proxy)

        native_manifest = getattr(model, "native_fbx_manifest", None)
        if isinstance(native_manifest, dict) and native_manifest:
            combined.native_fbx_manifest = copy.deepcopy(native_manifest)
            combined.source_path = str(getattr(model, "source_path", "") or "")

    provider_counts: dict[str, int] = {}
    for item in combined.scene_proxy_objects:
        provider = str(item.get("provider_id") or "provider")
        provider_counts[provider] = provider_counts.get(provider, 0) + 1
    if provider_counts:
        summary = ", ".join(f"{provider}:{count}" for provider, count in sorted(provider_counts.items()))
        combined.name = f"{name} ({summary})"
    combined.update_default_pose()
    return combined


def include_snapshot_object_as_scene_element(obj: dict[str, Any]) -> bool:
    object_type = str(obj.get("type") or "").lower()
    name = str(obj.get("name") or obj.get("native_id") or "").lower()
    shape_types = {str(item).lower() for item in (obj.get("shape_types") or [])}
    if "camera" in object_type or "camera" in shape_types or name.startswith("techconnector_camera"):
        return False
    if "sky" in name or "skysphere" in name or "background" in name:
        return False
    if object_type in {"worlddatalayers", "worldsettings", "levelscriptactor", "brush"}:
        return False
    template_tokens = {
        "joint",
        "follicle",
        "nurbssurface",
        "nurbscurve",
        "locator",
        "ikhandle",
        "constraint",
        "rigidbody",
        "rigid_body",
        "physics",
        "collision",
        "collider",
        "light",
        "pointlight",
        "spotlight",
        "directionallight",
        "arealight",
        "volumelight",
        "ambientlight",
    }
    if object_type in template_tokens or shape_types.intersection(template_tokens):
        return True
    return True


def first_diffuse_texture_from_mtls(base_dir: Path, mtllibs: list[str]) -> Path | None:
    for mtllib in mtllibs:
        mtl_path = (base_dir / mtllib).resolve()
        if not mtl_path.exists():
            continue
        for raw in mtl_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            lower = line.lower()
            if lower.startswith("map_kd "):
                texture_name = line.split(None, 1)[1].strip().strip('"')
                texture_path = (mtl_path.parent / texture_name).resolve()
                if texture_path.exists():
                    return texture_path
    return None
