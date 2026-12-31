"""Inspect saved character LOD files independently of the mesh export worker."""
from __future__ import annotations

import json
import math
import mmap
import struct
from pathlib import Path

from tech_connector.services.state_inspection import _project_target

from .asset_operations_service import _import_file


def source_versions(sources):
    """Bind input containers and their relative glTF buffers and images to one review."""
    from urllib.parse import unquote, urlsplit

    versions = {}
    for path in sources:
        version = _import_file(path)
        versions[path] = version
        suffix = path.suffix.casefold()
        if not version or suffix not in {".gltf", ".glb"}:
            continue
        with path.open("rb") as stream:
            if suffix == ".glb":
                header = stream.read(20)
                if len(header) != 20:
                    raise ValueError("Missing GLB header.")
                magic, fmt, length, size, tag = struct.unpack("<4sIII4s", header)
                if magic != b"glTF" or fmt != 2 or tag != b"JSON" or length != version[0][2] or size > length - 20:
                    raise ValueError("Invalid source GLB header.")
                doc = json.loads(stream.read(size))
            else:
                doc = json.load(stream)
        for item in (*doc.get("buffers", ()), *doc.get("images", ())):
            raw = item.get("uri")
            if raw is None or isinstance(raw, str) and raw.startswith("data:"):
                continue
            if not isinstance(raw, str):
                raise ValueError("Expected a local glTF resource.")
            parts = urlsplit(raw)
            name = unquote(parts.path, errors="strict")
            if (not name or parts.scheme or parts.netloc or parts.query or parts.fragment or ":" in name
                    or Path(name).anchor or ".." in Path(name).parts):
                raise ValueError("Review requires local glTF resources beside the scene.")
            linked = path.parent / name
            current = _import_file(linked)
            if not current or versions.setdefault(linked, current) != current:
                raise ValueError("A referenced glTF resource is missing or changed.")
        if _import_file(path) != version:
            raise ValueError("The glTF source changed during discovery.")
    return versions


def _entry(rows, index):
    if type(index) is not int or index < 0 or index >= len(rows):
        raise ValueError("Invalid glTF object index.")
    return rows[index]


def _accessor(doc, index, kind, allowed, start, size):
    accessor = _entry(doc["accessors"], index)
    if "sparse" in accessor or accessor["type"] != kind or accessor["componentType"] not in allowed:
        raise ValueError("Unsupported LOD accessor.")
    view = _entry(doc["bufferViews"], accessor["bufferView"])
    code = {5121: "B", 5123: "H", 5125: "I", 5126: "f"}[accessor["componentType"]]
    fmt = struct.Struct("<" + {"SCALAR": "", "VEC2": "2", "VEC3": "3", "VEC4": "4", "MAT4": "16"}[kind] + code)
    count = accessor["count"]
    offset, length = view.get("byteOffset", 0), view["byteLength"]
    local, stride = accessor.get("byteOffset", 0), view.get("byteStride", fmt.size)
    if (view["buffer"] != 0 or any(type(n) is not int or n < 0 for n in (offset, length, count, local, stride))
            or not count or stride < fmt.size or offset + length > size
            or local + (count - 1) * stride + fmt.size > length):
        raise ValueError("An LOD accessor extends outside its buffer.")
    return count, fmt, start + offset + local, stride


def _values(data, accessor):
    count, fmt, first, stride = accessor
    for i in range(count):
        yield fmt.unpack_from(data, first + i * stride)


def _read_glb(data):
    """Read one embedded buffer and return its start and unpadded size."""
    magic, version, length, header, tag = struct.unpack_from("<4sIII4s", data)
    if magic != b"glTF" or version != 2 or length != len(data) or tag != b"JSON" or header > length - 28:
        raise ValueError("Invalid binary glTF header.")
    doc = json.loads(data[20:20 + header])
    size, kind = struct.unpack_from("<I4s", data, 20 + header)
    start = 28 + header
    if (kind != b"BIN\x00" or start + size != length or len(doc["buffers"]) != 1
            or "uri" in doc["buffers"][0] or not 0 <= size - doc["buffers"][0]["byteLength"] <= 3):
        raise ValueError("The mesh needs a single embedded geometry buffer.")
    if doc["asset"]["version"] != "2.0":
        raise ValueError("Unsupported glTF asset version.")
    return doc, start, doc["buffers"][0]["byteLength"]


def _inspect_glb(data, require_animation=False):
    doc, start, size = _read_glb(data)

    def stream(index, shape, *formats):
        return _accessor(doc, index, shape, formats, start, size)

    count = 0
    names, required = set(), set()
    nodes = doc["nodes"]
    queue = list(_entry(doc["scenes"], doc.get("scene", 0))["nodes"])
    visited = set()
    while queue:
        key = queue.pop()
        node = _entry(nodes, key)
        if key in visited:
            raise ValueError("Ambiguous scene hierarchy.")
        visited.add(key)
        queue.extend(node.get("children", ()))
        if "mesh" not in node:
            continue
        joints = []
        if "skin" in node:
            skin = _entry(doc["skins"], node["skin"])
            joint_ids = skin["joints"]
            if "inverseBindMatrices" in skin:
                matrices = stream(skin["inverseBindMatrices"], "MAT4", 5126)
                if matrices[0] != len(joint_ids) or any(
                        not all(map(math.isfinite, row)) for row in _values(data, matrices)):
                    raise ValueError("Invalid inverse bind matrices.")
            joints = [_entry(nodes, k)["name"] for k in joint_ids]
            if not joints or not all(joints) or len(set(joints)) != len(joints):
                raise ValueError("Invalid joint palette.")
            names.update(joints)
            required.update(joint_ids)
        for surface in _entry(doc["meshes"], node["mesh"])["primitives"]:
            attrs = surface["attributes"]
            if surface.get("mode", 4) != 4:
                raise ValueError("LOD primitive is not a triangle list.")
            positions = stream(attrs["POSITION"], "VEC3", 5126)
            verts = positions[0]
            if any(not all(map(math.isfinite, xyz)) for xyz in _values(data, positions)):
                raise ValueError("Invalid vertex coordinates.")
            elements = verts
            if "indices" in surface:
                indices = stream(surface["indices"], "SCALAR", 5121, 5123, 5125)
                elements = indices[0]
                if any(v >= verts for v, in _values(data, indices)):
                    raise ValueError("Triangle references a missing vertex.")
            if elements % 3:
                raise ValueError("Incomplete triangle.")
            count += elements // 3
            if joints:
                if any(k.startswith(("JOINTS_", "WEIGHTS_")) and k not in {"JOINTS_0", "WEIGHTS_0"} for k in attrs):
                    raise ValueError("Additional influence streams require a separate skin inspection.")
                weight_info = _entry(doc["accessors"], attrs["WEIGHTS_0"])
                scale = {5121: 255, 5123: 65535, 5126: 1}[weight_info["componentType"]]
                if ((weight_info["componentType"] != 5126) != (weight_info.get("normalized") is True)
                        or _entry(doc["accessors"], attrs["JOINTS_0"]).get("normalized", False)):
                    raise ValueError("Invalid joint or weight normalization.")
                ids = stream(attrs["JOINTS_0"], "VEC4", 5121, 5123)
                weights = stream(attrs["WEIGHTS_0"], "VEC4", 5126, 5121, 5123)
                if ids[0] != verts or weights[0] != verts:
                    raise ValueError("Incomplete skin streams.")
                for palette, row in zip(_values(data, ids), _values(data, weights)):
                    if (not all(map(math.isfinite, row)) or min(row) < 0 or max(row) > scale
                            or not math.isclose(sum(row), scale, rel_tol=1e-5)
                            or any(n >= len(joints) for n, v in zip(palette, row) if v)):
                        raise ValueError("Invalid skin influence.")
            elif "JOINTS_0" in attrs or "WEIGHTS_0" in attrs:
                raise ValueError("Unbound skin.")
    if not required.issubset(visited):
        raise ValueError("The skin references joints outside the active scene.")
    if not count:
        raise ValueError("No triangle geometry in the selected scene.")
    if require_animation:
        animated = False
        for clip in doc.get("animations", ()):
            for channel in clip["channels"]:
                target = channel["target"]
                if target.get("node") not in required or target["path"] not in ("rotation", "scale", "translation"):
                    continue
                sampler = _entry(clip["samplers"], channel["sampler"])
                times = stream(sampler["input"], "SCALAR", 5126)
                frames = stream(sampler["output"], "VEC4" if target["path"] == "rotation" else "VEC3", 5126)
                mode = sampler.get("interpolation", "LINEAR")
                if mode not in ("LINEAR", "STEP", "CUBICSPLINE") or frames[0] != times[0] * (3 if mode == "CUBICSPLINE" else 1):
                    raise ValueError("Invalid animation samples.")
                previous = -1
                for t, in _values(data, times):
                    if not math.isfinite(t) or t < 0 or t <= previous:
                        raise ValueError("Invalid animation timeline.")
                    previous = t
                if any(not all(map(math.isfinite, row)) for row in _values(data, frames)):
                    raise ValueError("Invalid animated transform.")
                animated |= times[0] > 1
        if not animated:
            raise ValueError("No sampled animation on the saved character skeleton.")
    return count, sorted(names)


def inspect_glb(path, *, require_animation=False):
    """Measure scene triangles and skin palettes without loading a DCC or the whole file."""
    try:
        with path.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return _inspect_glb(data, require_animation)
    except (struct.error, OverflowError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("Malformed binary LOD geometry.") from exc


def measure(path, claimed_count, *, require_glb, require_animation=False):
    if type(claimed_count) is not int or claimed_count <= 0:
        raise ValueError("Invalid LOD triangle count.")
    version = _import_file(path)
    if version is None or not version[0][2] or path.stat().st_nlink != 1:
        raise ValueError("Expected a unique, nonempty LOD file.")
    with path.open("rb") as source:
        binary = source.read(4) == b"glTF"
    joints = None
    if binary or require_glb:
        triangles, joints = inspect_glb(path, require_animation=require_animation)
        if triangles != claimed_count or _import_file(path) != version:
            raise ValueError("The exported LOD disagrees with the proposed triangle count or changed during inspection.")
    return version, joints


def inspect_files(root, values):
    """Check every file and its assigned level. Legacy file checks do not establish skin fidelity."""
    lods, files = values.get("lods") or [], values.get("lod_artifacts") or []
    rows, identities = [], set()
    complete = bool(lods) and len(lods) == len(files)
    for index, level in enumerate(lods):
        expected = f"LOD{index}"
        item = files[index] if index < len(files) and isinstance(files[index], dict) else {}
        count, raw = item.get("triangles"), item.get("path")
        valid = exists = False
        joints = None
        try:
            if isinstance(raw, str) and raw:
                path = _project_target(root, str(root / raw))
                exists = path.is_file() and path.stat().st_size > 0
                if exists and item.get("level") == expected:
                    version, joints = measure(path, count, require_glb=False)
                    key = version[0][:2]
                    valid = (key not in identities and item.get("content_sha256") == version[1]
                             and item.get("file_id", list(key)) == list(key)
                             and version[0][2] == item.get("output_bytes", version[0][2]))
                    identities.add(key)
        except (ValueError, OSError):
            valid = False
        complete &= valid and item.get("skinning_preserved") is True
        rows.append({"lod_index": index, "screen_size": level.get("screen_size"),
                     "triangle_ratio": float(level.get("triangle_percent", 0)) / 100,
                     "triangles": count if type(count) is int else 0, "mesh_file_exists": exists,
                     "verified_file_content": valid, "skinning_preserved": item.get("skinning_preserved") is True,
                     "observed_joints": joints, "path": raw or ""})
    return rows, complete
