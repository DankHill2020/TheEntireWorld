"""Build hierarchical level-of-detail (HLOD) proxies for streamed player cells."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import struct
from typing import Any, Iterable, Mapping

from tech_connector.game_engine.runtime.player_record_values import _real, _vector


def _empty_hlod_validation() -> dict[str, int]:
    return {"generated_hlods": 0, "merged_hlod_meshes": 0, "bounds_hlods": 0,
            "extracted_scene_hlods": 0,
            "hlod_material_atlases": 0, "hlod_atlas_textures": 0,
            "hlod_source_textures_resampled": 0,
            "hlod_source_vertices": 0, "hlod_output_vertices": 0,
            "hlod_source_triangles": 0, "hlod_output_triangles": 0}


def _generate_streaming_hlod_entities(
    runtime: dict[str, Any], entities: list[dict[str, Any]], destination: Path, blobs: dict[str, bytes],
) -> dict[str, int]:
    """Create deterministic render-only cell proxies before asset collection."""

    raw_streaming = runtime.get("world_streaming")
    if not raw_streaming:
        return _empty_hlod_validation()
    if not isinstance(raw_streaming, dict):
        raise ValueError("world_streaming must be an object.")
    streaming = dict(raw_streaming)
    cells = [dict(cell) if isinstance(cell, dict) else cell for cell in streaming.get("cells") or ()]
    streaming["cells"] = cells
    runtime["world_streaming"] = streaming
    by_name = {str(entity.get("name") or entity.get("id") or "Entity"): entity for entity in entities}
    names = set(by_name)
    generated = 0
    merged_meshes = 0
    bounds_proxies = 0
    extracted_scene_hlods = 0
    material_atlases = atlas_textures = 0
    source_textures_resampled = 0
    source_vertex_total = output_vertex_total = 0
    source_triangle_total = output_triangle_total = 0
    for cell in cells:
        if not isinstance(cell, dict) or not bool(cell.get("generate_hlod")) or cell.get("hlod_entity"):
            continue
        cell_id = str(cell.get("id") or "").strip()
        bounds = list(cell.get("bounds") or ())
        if not cell_id or len(bounds) != 4 or not all(math.isfinite(float(value)) for value in bounds):
            raise ValueError(f"Generated HLOD cell {cell_id!r} needs four finite XZ bounds.")
        renderables = []
        for member in cell.get("entities") or ():
            entity = by_name.get(str(member))
            if entity is not None and isinstance(entity.get("render"), dict):
                renderables.append(entity)
        if not renderables:
            raise ValueError(f"Generated HLOD cell {cell_id!r} has no renderable members.")
        minimum_x, minimum_z, maximum_x, maximum_z = map(float, bounds)
        minimum_x, maximum_x = sorted((minimum_x, maximum_x))
        minimum_z, maximum_z = sorted((minimum_z, maximum_z))
        minimum_y = math.inf
        maximum_y = -math.inf
        colors: list[tuple[float, float, float]] = []
        metallic: list[float] = []
        roughness: list[float] = []
        base_color_textures: list[str] = []
        metallic_textures: list[str] = []
        roughness_textures: list[str] = []
        normal_textures: list[str] = []
        emission_textures: list[str] = []
        for entity in renderables:
            transform = dict(entity.get("transform") or {})
            position = _vector(transform.get("position"), 3, (0.0, 0.0, 0.0))
            scale = _vector(transform.get("scale"), 3, (1.0, 1.0, 1.0))
            half_height = max(0.005, abs(float(scale[1])) * 0.5)
            minimum_y = min(minimum_y, float(position[1]) - half_height)
            maximum_y = max(maximum_y, float(position[1]) + half_height)
            render = dict(entity["render"])
            color = _vector(render.get("base_color"), 3, (0.18, 0.62, 0.82))
            colors.append(tuple(float(value) for value in color))
            metallic.append(float(render.get("metallic", 0.0)))
            roughness.append(float(render.get("roughness", 0.45)))
            base_color_textures.append(str(render.get("base_color_texture") or ""))
            metallic_textures.append(str(render.get("metallic_texture") or ""))
            roughness_textures.append(str(render.get("roughness_texture") or ""))
            normal_textures.append(str(render.get("normal_texture") or ""))
            emission_textures.append(str(render.get("emission_texture") or ""))
        safe_id = "".join(character if character.isalnum() or character == "_" else "_" for character in cell_id)
        name = f"__HLOD__{safe_id or 'Cell'}"
        if name in names:
            suffix = hashlib.sha256(cell_id.encode("utf-8")).hexdigest()[:8]
            name = f"{name}_{suffix}"
        if name in names:
            raise ValueError(f"Could not allocate a unique generated HLOD entity for {cell_id!r}.")
        names.add(name)
        count = float(len(colors))
        color = [sum(row[index] for row in colors) / count for index in range(3)]
        geometries = [
            _hlod_source_geometry(
                str(dict(entity["render"]).get("mesh") or "builtin:cube"), destination, blobs,
            )
            for entity in renderables
        ]
        uses_scene_extraction = any(
            Path(str(dict(entity["render"]).get("mesh") or "")).suffix.casefold()
            in {".fbx", ".glb", ".gltf", ".blend", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".stl"}
            for entity in renderables
        )
        mergeable = all(geometry is not None for geometry in geometries)
        mesh_source = "builtin:cube"
        proxy_transform = {
            "position": [(minimum_x + maximum_x) * 0.5, (minimum_y + maximum_y) * 0.5, (minimum_z + maximum_z) * 0.5],
            "scale": [max(0.01, maximum_x - minimum_x), max(0.01, maximum_y - minimum_y), max(0.01, maximum_z - minimum_z)],
        }
        if mergeable:
            combined_vertices: list[tuple[float, float, float]] = []
            combined_faces: list[tuple[int, int, int]] = []
            combined_materials: list[int] = []
            combined_uvs: list[tuple[float, float]] = []
            vertex_offset = 0
            for material_index, (entity, geometry) in enumerate(zip(renderables, geometries)):
                assert geometry is not None
                source_vertices, source_faces, source_uvs = geometry
                transform = dict(entity.get("transform") or {})
                position = tuple(float(value) for value in _vector(transform.get("position"), 3, (0.0, 0.0, 0.0)))
                scale = tuple(float(value) for value in _vector(transform.get("scale"), 3, (1.0, 1.0, 1.0)))
                rotation = tuple(math.radians(float(value)) for value in _vector(transform.get("rotation"), 3, (0.0, 0.0, 0.0)))
                cx, sx = math.cos(rotation[0]), math.sin(rotation[0])
                cy, sy = math.cos(rotation[1]), math.sin(rotation[1])
                cz, sz = math.cos(rotation[2]), math.sin(rotation[2])
                for source_vertex in source_vertices:
                    x, y, z = (source_vertex[index] * scale[index] for index in range(3))
                    y, z = y * cx - z * sx, y * sx + z * cx
                    x, z = x * cy + z * sy, -x * sy + z * cy
                    x, y = x * cz - y * sz, x * sz + y * cz
                    combined_vertices.append((x + position[0], y + position[1], z + position[2]))
                    combined_materials.append(material_index)
                combined_uvs.extend(source_uvs)
                for face in source_faces:
                    combined_faces.append(tuple(vertex_offset + index for index in face))
                vertex_offset += len(source_vertices)
            source_vertex_total += len(combined_vertices)
            source_triangle_total += len(combined_faces)
            ratio = float(cell.get("hlod_reduction_ratio", cell.get("reduction_ratio", 1.0)))
            if not math.isfinite(ratio) or not 0.0 < ratio <= 1.0:
                raise ValueError(f"Generated HLOD cell {cell_id!r} reduction ratio must be above zero and at most one.")
            combined_vertices, combined_faces, combined_materials, combined_uvs = _simplify_hlod_geometry(
                combined_vertices, combined_faces, ratio, combined_materials, combined_uvs,
            )
            output_vertex_total += len(combined_vertices)
            output_triangle_total += len(combined_faces)
            lines = [f"o {name}"]
            lines.extend(f"v {_real(x)} {_real(y)} {_real(z)}" for x, y, z in combined_vertices)
            _atlas_size, atlas_layout, atlas_payloads, sampled_textures = _build_hlod_material_atlases(
                colors, metallic, roughness, int(cell.get("hlod_atlas_tile_size", 16)),
                {"base_color": base_color_textures, "metallic": metallic_textures,
                 "roughness": roughness_textures, "normal": normal_textures,
                 "emission": emission_textures}, destination, blobs,
            )
            columns, rows = atlas_layout
            atlas_uvs = [
                ((material % columns + max(0.0, min(1.0, uv[0]))) / columns,
                 (rows - material // columns - 1 + max(0.0, min(1.0, uv[1]))) / rows)
                for material, uv in zip(combined_materials, combined_uvs)
            ]
            lines.extend(f"vt {_real(uv[0])} {_real(uv[1])}" for uv in atlas_uvs)
            face_normals = _hlod_face_normals(combined_vertices, combined_faces)
            lines.extend(f"vn {_real(normal[0])} {_real(normal[1])} {_real(normal[2])}" for normal in face_normals)
            lines.extend(
                "f " + " ".join(f"{index}/{index}/{normal_index}" for index in face)
                for normal_index, face in enumerate(combined_faces, 1)
            )
            payload = ("\n".join(lines) + "\n").encode("utf-8")
            digest = hashlib.sha256(payload).hexdigest()[:16]
            logical_source = f"RuntimeAssets/hlod_{digest}.obj"
            target = destination.parent / logical_source
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(payload)
            blobs[logical_source] = payload
            mesh_source = logical_source
            proxy_transform = {"position": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0]}
            atlas_sources: dict[str, str] = {}
            for channel, atlas_payload in atlas_payloads.items():
                atlas_digest = hashlib.sha256(atlas_payload).hexdigest()[:16]
                atlas_source = f"RuntimeAssets/hlod_{channel}_{atlas_digest}.bmp"
                atlas_target = destination.parent / atlas_source
                atlas_target.write_bytes(atlas_payload)
                blobs[atlas_source] = atlas_payload
                atlas_sources[channel] = atlas_source
            material_atlases += 1
            atlas_textures += len(atlas_sources)
            source_textures_resampled += sampled_textures
            merged_meshes += 1
            extracted_scene_hlods += int(uses_scene_extraction)
        else:
            bounds_proxies += 1
        proxy = {
            "name": name,
            "transform": proxy_transform,
            "render": {
                "mesh": mesh_source, "material": "builtin:default_pbr",
                "base_color": [1.0, 1.0, 1.0] if mergeable else color,
                "metallic": 1.0 if mergeable else sum(metallic) / count,
                "roughness": 1.0 if mergeable else sum(roughness) / count,
                "base_color_texture": atlas_sources.get("base_color", "") if mergeable else "",
                "metallic_texture": atlas_sources.get("metallic", "") if mergeable else "",
                "roughness_texture": atlas_sources.get("roughness", "") if mergeable else "",
                "normal_texture": atlas_sources.get("normal", "") if mergeable else "",
                "emission_texture": atlas_sources.get("emission", "") if mergeable else "",
                "casts_shadow": True,
            },
        }
        entities.append(proxy)
        by_name[name] = proxy
        cell["hlod_entity"] = name
        generated += 1
    return {"generated_hlods": generated, "merged_hlod_meshes": merged_meshes,
            "bounds_hlods": bounds_proxies, "extracted_scene_hlods": extracted_scene_hlods,
            "hlod_material_atlases": material_atlases, "hlod_atlas_textures": atlas_textures,
            "hlod_source_textures_resampled": source_textures_resampled,
            "hlod_source_vertices": source_vertex_total,
            "hlod_output_vertices": output_vertex_total,
            "hlod_source_triangles": source_triangle_total,
            "hlod_output_triangles": output_triangle_total}


def _hlod_face_normals(
    vertices: list[tuple[float, float, float]], faces: list[tuple[int, int, int]],
) -> list[tuple[float, float, float]]:
    """Return deterministic flat normals so reduced hard features shade correctly."""

    normals: list[tuple[float, float, float]] = []
    for face in faces:
        first, second, third = (vertices[index - 1] for index in face)
        ab = tuple(second[axis] - first[axis] for axis in range(3))
        ac = tuple(third[axis] - first[axis] for axis in range(3))
        normal = (
            ab[1] * ac[2] - ab[2] * ac[1],
            ab[2] * ac[0] - ab[0] * ac[2],
            ab[0] * ac[1] - ab[1] * ac[0],
        )
        length = math.sqrt(sum(value * value for value in normal))
        normals.append(
            tuple(value / length for value in normal) if length > 1.0e-12 else (0.0, 1.0, 0.0)
        )
    return normals


def _build_hlod_material_atlases(
    colors: list[tuple[float, float, float]], metallic: list[float], roughness: list[float],
    tile_size: int, texture_sources: Mapping[str, list[str]], destination: Path, blobs: Mapping[str, bytes],
) -> tuple[tuple[int, int], tuple[int, int], dict[str, bytes], int]:
    tile = max(2, min(128, int(tile_size)))
    columns = max(1, int(math.ceil(math.sqrt(len(colors)))))
    rows = max(1, int(math.ceil(len(colors) / columns)))
    width, height = columns * tile, rows * tile
    sampled_textures = 0

    def bmp(values: list[tuple[float, float, float]]) -> bytes:
        pixels = bytearray(width * height * 4)
        for index, value in enumerate(values):
            column, row = index % columns, index // columns
            red, green, blue = (max(0, min(255, int(round(float(channel) * 255.0)))) for channel in value)
            for y in range(row * tile, (row + 1) * tile):
                target_y = height - 1 - y
                for x in range(column * tile, (column + 1) * tile):
                    offset = (target_y * width + x) * 4
                    pixels[offset:offset + 4] = bytes((blue, green, red, 255))
        file_size = 54 + len(pixels)
        header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
        dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, len(pixels), 2835, 2835, 0, 0)
        return header + dib + bytes(pixels)

    atlas_payloads = {
        "base_color": bmp(colors),
        "metallic": bmp([(value, value, value) for value in metallic]),
        "roughness": bmp([(value, value, value) for value in roughness]),
    }
    if any(texture_sources.get("normal") or ()):
        atlas_payloads["normal"] = bmp([(0.5, 0.5, 1.0) for _ in colors])
    if any(texture_sources.get("emission") or ()):
        atlas_payloads["emission"] = bmp([(0.0, 0.0, 0.0) for _ in colors])
    try:
        from PIL import Image
        from io import BytesIO
        for channel, sources in texture_sources.items():
            if channel not in atlas_payloads:
                continue
            atlas = Image.open(BytesIO(atlas_payloads[channel])).convert("RGBA")
            for index, source in enumerate(sources):
                if not source:
                    continue
                payload = blobs.get(source) or blobs.get(source.removeprefix("blobs/"))
                if payload is None:
                    path = Path(source).expanduser()
                    candidates = (path,) if path.is_absolute() else (destination.parent / path, Path.cwd() / path)
                    resolved = next((candidate for candidate in candidates if candidate.is_file()), None)
                    if resolved is None:
                        continue
                    payload = resolved.read_bytes()
                try:
                    image = Image.open(BytesIO(payload)).convert("RGBA").resize((tile, tile), Image.Resampling.LANCZOS)
                except (OSError, ValueError):
                    continue
                atlas.paste(image, ((index % columns) * tile, (index // columns) * tile))
                sampled_textures += 1
            output = BytesIO()
            atlas.save(output, format="BMP")
            atlas_payloads[channel] = output.getvalue()
    except ImportError:
        sampled_textures = 0

    return (width, height), (columns, rows), atlas_payloads, sampled_textures


def _simplify_hlod_geometry(
    vertices: list[tuple[float, float, float]], faces: list[tuple[int, int, int]], ratio: float,
    materials: list[int], uvs: list[tuple[float, float]],
) -> tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[int], list[tuple[float, float]]]:
    target = max(4, int(math.ceil(len(vertices) * float(ratio))))
    if target >= len(vertices) or len(vertices) < 5:
        return vertices, faces, materials, uvs
    minimum = tuple(min(vertex[axis] for vertex in vertices) for axis in range(3))
    maximum = tuple(max(vertex[axis] for vertex in vertices) for axis in range(3))
    spans = tuple(maximum[axis] - minimum[axis] for axis in range(3))
    edge_counts: dict[tuple[int, int], int] = {}
    normal_sums = [[0.0, 0.0, 0.0] for _ in vertices]
    for face in faces:
        indices = [index - 1 for index in face]
        first, second, third = (vertices[index] for index in indices)
        ab = tuple(second[axis] - first[axis] for axis in range(3))
        ac = tuple(third[axis] - first[axis] for axis in range(3))
        normal = (ab[1] * ac[2] - ab[2] * ac[1], ab[2] * ac[0] - ab[0] * ac[2],
                  ab[0] * ac[1] - ab[1] * ac[0])
        length = math.sqrt(sum(value * value for value in normal))
        if length > 1.0e-12:
            normal = tuple(value / length for value in normal)
            for index in indices:
                for axis in range(3):
                    normal_sums[index][axis] += normal[axis]
        for start, end in zip(indices, indices[1:] + indices[:1]):
            edge = tuple(sorted((start, end)))
            edge_counts[edge] = edge_counts.get(edge, 0) + 1
    boundary_vertices = {index for edge, count in edge_counts.items() if count == 1 for index in edge}
    vertex_normals = []
    for values in normal_sums:
        length = math.sqrt(sum(value * value for value in values))
        vertex_normals.append(tuple(value / length for value in values) if length > 1.0e-12 else (0.0, 1.0, 0.0))
    maximum_resolution = max(2, int(math.ceil(target ** (1.0 / 3.0))) + 1)
    best: tuple[list[tuple[float, float, float]], list[tuple[int, int, int]], list[int], list[tuple[float, float]]] | None = None
    for resolution in range(maximum_resolution, 1, -1):
        clusters: dict[tuple[int, ...], list[int]] = {}
        vertex_keys: list[tuple[int, ...]] = []
        for index, vertex in enumerate(vertices):
            spatial = tuple(
                0 if spans[axis] <= 1.0e-12 else min(
                    resolution - 1,
                    int(math.floor((vertex[axis] - minimum[axis]) / spans[axis] * resolution)),
                )
                for axis in range(3)
            )
            normal_signature = tuple(int(round(value * 2.0)) for value in vertex_normals[index])
            uv_signature = tuple(int(round(max(0.0, min(1.0, value)) * resolution)) for value in uvs[index])
            key = (materials[index], int(index in boundary_vertices), *normal_signature, *uv_signature, *spatial)
            vertex_keys.append(key)
            clusters.setdefault(key, []).append(index)
        if len(clusters) > target or len(clusters) < 4:
            continue
        ordered_keys = sorted(clusters)
        cluster_index = {key: index + 1 for index, key in enumerate(ordered_keys)}
        simplified_vertices = [
            tuple(sum(vertices[index][axis] for index in clusters[key]) / len(clusters[key]) for axis in range(3))
            for key in ordered_keys
        ]
        simplified_materials = [key[0] for key in ordered_keys]
        simplified_uvs = [
            tuple(sum(uvs[index][axis] for index in clusters[key]) / len(clusters[key]) for axis in range(2))
            for key in ordered_keys
        ]
        simplified_faces: list[tuple[int, int, int]] = []
        seen_faces: set[tuple[int, int, int]] = set()
        for face in faces:
            remapped = tuple(cluster_index[vertex_keys[index - 1]] for index in face)
            if len(set(remapped)) < 3:
                continue
            canonical = tuple(sorted(remapped))
            if canonical in seen_faces:
                continue
            seen_faces.add(canonical)
            simplified_faces.append(remapped)
        if simplified_faces:
            best = (simplified_vertices, simplified_faces, simplified_materials, simplified_uvs)
            break
    return best if best is not None else (vertices, faces, materials, uvs)


def _hlod_source_geometry(
    source: str, destination: Path, blobs: Mapping[str, bytes],
) -> tuple[tuple[tuple[float, float, float], ...], tuple[tuple[int, int, int], ...], tuple[tuple[float, float], ...]] | None:
    if source == "builtin:cube":
        return (
            (
                (-0.5, -0.5, -0.5), (0.5, -0.5, -0.5), (0.5, 0.5, -0.5), (-0.5, 0.5, -0.5),
                (-0.5, -0.5, 0.5), (0.5, -0.5, 0.5), (0.5, 0.5, 0.5), (-0.5, 0.5, 0.5),
            ),
            (
                (1, 2, 3), (1, 3, 4), (5, 7, 6), (5, 8, 7),
                (1, 5, 6), (1, 6, 2), (4, 3, 7), (4, 7, 8),
                (1, 4, 8), (1, 8, 5), (2, 6, 7), (2, 7, 3),
            ),
            ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0),
             (0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)),
        )
    suffix = Path(source).suffix.casefold()
    payload = blobs.get(source) or blobs.get(source.removeprefix("blobs/"))
    file_path: Path | None = None
    if payload is None:
        path = Path(source).expanduser()
        candidates = (path,) if path.is_absolute() else (destination.parent / path, Path.cwd() / path)
        file_path = next((candidate.resolve() for candidate in candidates if candidate.is_file()), None)
        if file_path is None:
            return None
        payload = file_path.read_bytes()
    if suffix in {".fbx", ".glb", ".gltf", ".blend", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".stl"}:
        if file_path is None:
            cache_source = destination.parent / ".tech_connector" / "hlod_source_materialization"
            cache_source.mkdir(parents=True, exist_ok=True)
            file_path = cache_source / f"{hashlib.sha256(payload).hexdigest()}{suffix}"
            if not file_path.is_file():
                file_path.write_bytes(payload)
        return _hlod_native_scene_geometry(file_path, destination)
    if suffix != ".obj":
        return None
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    source_vertices: list[tuple[float, float, float]] = []
    source_uvs: list[tuple[float, float]] = []
    vertices: list[tuple[float, float, float]] = []
    uvs: list[tuple[float, float]] = []
    faces: list[tuple[int, int, int]] = []
    expanded: dict[tuple[int, int], int] = {}
    try:
        for line in text.splitlines():
            row = line.strip().split()
            if not row or row[0].startswith("#"):
                continue
            if row[0] == "v" and len(row) >= 4:
                vertex = tuple(float(value) for value in row[1:4])
                if not all(math.isfinite(value) for value in vertex):
                    return None
                source_vertices.append(vertex)
                if len(source_vertices) > 1_000_000:
                    return None
            elif row[0] == "vt" and len(row) >= 3:
                uv = tuple(float(value) for value in row[1:3])
                if not all(math.isfinite(value) for value in uv):
                    return None
                source_uvs.append(uv)
            elif row[0] == "f" and len(row) >= 4:
                polygon: list[int] = []
                for token in row[1:]:
                    parts = token.split("/")
                    raw_index = int(parts[0])
                    index = raw_index if raw_index > 0 else len(source_vertices) + raw_index + 1
                    if index <= 0 or index > len(source_vertices):
                        return None
                    uv_index = 0
                    if len(parts) > 1 and parts[1]:
                        raw_uv = int(parts[1])
                        uv_index = raw_uv if raw_uv > 0 else len(source_uvs) + raw_uv + 1
                        if uv_index <= 0 or uv_index > len(source_uvs):
                            return None
                    key = (index, uv_index)
                    if key not in expanded:
                        expanded[key] = len(vertices) + 1
                        vertices.append(source_vertices[index - 1])
                        uvs.append(source_uvs[uv_index - 1] if uv_index else (0.5, 0.5))
                    polygon.append(expanded[key])
                for offset in range(1, len(polygon) - 1):
                    faces.append((polygon[0], polygon[offset], polygon[offset + 1]))
                    if len(faces) > 2_000_000:
                        return None
    except (ValueError, OverflowError):
        return None
    return (tuple(vertices), tuple(faces), tuple(uvs)) if vertices and faces else None


def _hlod_native_scene_geometry(
    source: Path, destination: Path,
) -> tuple[tuple[tuple[float, float, float], ...], tuple[tuple[int, int, int], ...], tuple[tuple[float, float], ...]] | None:
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cache_directory = destination.parent / ".tech_connector" / "hlod_geometry_cache"
    cache = cache_directory / f"{digest}.json"
    if cache.is_file():
        try:
            payload = json.loads(cache.read_text(encoding="utf-8"))
            if payload.get("schema") == "tech_connector.hlod_geometry_cache.v1":
                vertices = tuple(tuple(float(value) for value in row) for row in payload["vertices"])
                faces = tuple(tuple(int(value) for value in row) for row in payload["faces"])
                if vertices and faces:
                    uvs = tuple(tuple(float(value) for value in row) for row in payload.get("uvs") or ())
                    if len(uvs) != len(vertices):
                        uvs = _planar_hlod_uvs(vertices)
                    return vertices, faces, uvs
        except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
            pass
    try:
        from tech_connector.game_engine.scene.native_fbx_service import import_native_scene
        snapshot = import_native_scene(source).to_scene_snapshot(source_provider="hlod_extractor")
    except (OSError, RuntimeError, ValueError, TimeoutError):
        return None
    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    for item in snapshot.get("objects") or ():
        geometry = dict(item.get("geometry") or {}) if isinstance(item, Mapping) else {}
        source_vertices = list(geometry.get("vertices") or ())
        source_faces = list(geometry.get("faces") or ())
        offset = len(vertices)
        for row in source_vertices:
            vertex = tuple(float(value) for value in list(row)[:3])
            if len(vertex) != 3 or not all(math.isfinite(value) for value in vertex):
                return None
            vertices.append(vertex)
            if len(vertices) > 1_000_000:
                return None
        for row in source_faces:
            polygon = [int(value) + 1 + offset for value in row]
            if any(index <= offset or index > len(vertices) for index in polygon):
                return None
            for index in range(1, len(polygon) - 1):
                faces.append((polygon[0], polygon[index], polygon[index + 1]))
                if len(faces) > 2_000_000:
                    return None
    if not vertices or not faces:
        return None
    uvs = _planar_hlod_uvs(vertices)
    payload = {"schema": "tech_connector.hlod_geometry_cache.v1", "source_hash": digest,
               "vertices": vertices, "faces": faces, "uvs": uvs}
    cache_directory.mkdir(parents=True, exist_ok=True)
    temporary = cache.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    temporary.replace(cache)
    return tuple(vertices), tuple(faces), tuple(uvs)


def _planar_hlod_uvs(vertices: Iterable[tuple[float, float, float]]) -> tuple[tuple[float, float], ...]:
    rows = tuple(vertices)
    minimum_x = min(row[0] for row in rows); maximum_x = max(row[0] for row in rows)
    minimum_z = min(row[2] for row in rows); maximum_z = max(row[2] for row in rows)
    span_x = max(1.0e-9, maximum_x - minimum_x); span_z = max(1.0e-9, maximum_z - minimum_z)
    return tuple(((row[0] - minimum_x) / span_x, (row[2] - minimum_z) / span_z) for row in rows)
