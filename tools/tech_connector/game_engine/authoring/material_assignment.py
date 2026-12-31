"""Publish resolved Garden materials to saved actor surfaces and portable map bundles."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..assets.asset_database_service import _file_hash
from ..assets.material_asset_service import material_finish, resolve_surface_graph, _expected_color_space

_TEXTURES = {"base_color": "base_color_texture", "roughness": "roughness_texture",
             "normal": "normal_texture", "metalness": "metallic_texture", "emissive": "emission_texture"}
# Only fields owned by the previous finish may be cleared. Preserve character bindings and LODs.
_FINISH = frozenset({
    "material_animation", "material_layers", "emissive_radiance", "surface_detail", "subsurface_color", "subsurface_weight", "sheen", "transmission",
    "micro_normal_strength", "detail_normal_strength", "skin_primary_specular",
    "skin_secondary_specular", "skin_secondary_roughness", "pupil_radius",
    "limbus_strength", "iris_parallax", "caustic_strength",
})


def _resolve(api, asset_id):
    return _resolved_surface(api.materials, asset_id)


def _resolved_surface(service, asset_id):
    material = service.resolve(asset_id)
    errors = [issue.message for issue in service.validate(asset_id) if issue.severity == "error"]
    if errors:
        raise ValueError(" ".join(errors))
    return material, resolve_surface_graph(material.properties)


def _project_asset(api, asset_id):
    record = api.database.asset(asset_id)
    if not record or not record.source_path.resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError(f"Missing project asset {asset_id}.")
    if _file_hash(record.source_path) != record.content_hash:
        raise ValueError(f"{record.source_path.name} changed on disk. Refresh the asset before applying.")
    return record


def _bound_maps(api, properties, dependencies):
    maps = {}
    for name, binding in properties.get("texture_bindings", {}).items():
        if name not in _TEXTURES or binding.get("uv_set", 0) != 0 or binding.get("sampler", "linear_wrap") != "linear_wrap":
            raise ValueError(f"Map {name} needs a supported surface slot, UV0 and linear_wrap.")
        expected = _expected_color_space(name)
        if binding.get("color_space", expected) != expected:
            raise ValueError(f"Map {name} requires {expected} data.")
        if binding.get("channel", "rgba") not in (("rgba", "r") if name in {"roughness", "metalness"} else ("rgba", "rgb")):
            raise ValueError(f"Unpack {name} into a separate image before applying.")
        texture = _project_asset(api, binding["asset_id"])
        if texture.source_path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
            raise ValueError(f"Map {name} needs an imported raster image for the player.")
        dependencies.append(texture)
        maps[_TEXTURES[name]] = str(texture.source_path)
    return maps


def _apply_finish(render, finish, maps, remove_maps=(), *, tint_existing_color=False):
    for field in _FINISH:
        render.pop(field, None)
    for field in _TEXTURES.values():
        if field in remove_maps:
            render.pop(field, None)
    render.update(copy.deepcopy(finish))
    render.update(maps)
    # Garden multiplies sampled albedo by base color. A retained paint map already
    # contains that pigment. Only multiply it again when explicitly requested.
    if render.get("base_color_texture") and "base_color_texture" not in maps and not tint_existing_color:
        render["base_color"] = [1., 1., 1.]


def _registry_for_scene(scene):
    for root in scene.parents:
        for name in ("assets.sqlite3", "assets.sqlite"):
            registry = root / ".tech_connector" / name
            if registry.is_file() and registry.resolve().is_relative_to(root):
                return root, registry
    raise ValueError("Linked materials need the original Garden project. Open the level in its project.")


def resolve_actor_materials(scene, entities):
    """Resolve shared materials once per compile, never in the render loop or on the editor's objects."""
    linked = [e for e in entities if "surface_source" in e]
    if not linked:
        return {}
    from ..assets.asset_database_service import AssetDatabase
    from ..assets.material_asset_service import MaterialService

    root, registry = _registry_for_scene(scene)
    sources, resolved = {}, {}
    with AssetDatabase.read_only_snapshot(registry) as db:
        service = MaterialService(root, db)
        for entity in linked:
            source = entity["surface_source"]
            key = source.get("asset_id") if isinstance(source, dict) else None
            if not isinstance(key, str) or not key or not isinstance(entity.get("render"), dict):
                raise ValueError(f"Repair the material link on {entity.get('name')}.")
            if key not in resolved:
                try:
                    material, properties = _resolved_surface(service, key)
                    records = [_project_asset(service, ref) for ref in material.inheritance_chain]
                    maps = _bound_maps(service, properties, records)
                    resolved[key] = material_finish(properties), maps
                except (KeyError, ValueError) as exc:
                    raise ValueError(f"Cannot render {entity.get('name')} with material {key}. {exc}") from exc
                for item in records:
                    sources[item.asset_id] = {"path": str(item.source_path), "sha256": item.content_hash}
            finish, maps = resolved[key]
            _apply_finish(entity["render"], finish, maps, source.get("mapped_slots", ()),
                          tint_existing_color=source.get("tint_existing_color", False))
    return sources


def material_sources_match(scene, sources):
    """Check identity, tracked revision and on-disk edits, including inherited materials."""
    if not isinstance(sources, dict):
        return False
    if not sources:
        return True
    from ..assets.asset_database_service import AssetDatabase
    try:
        root, registry = _registry_for_scene(scene)
        with AssetDatabase.read_only_snapshot(registry) as db:
            for key, signature in sources.items():
                item = db.asset(key)
                if (not item or not item.source_path.resolve().is_relative_to(root)
                        or signature != {"path": str(item.source_path), "sha256": item.content_hash}
                        or _file_hash(item.source_path) != item.content_hash):
                    return False
    except (OSError, ValueError):
        return False
    return True


def apply_to_actors(api, level_asset_id, actor_ids, material_asset_id, *, preserve_maps, tint_existing_color=False):
    """Compile a whole selection before publishing. The saved level keeps a linked source and an editable snapshot."""
    from ..runtime.tc_player_build_service import compile_tcscene_for_runtime

    if (not isinstance(actor_ids, (list, tuple)) or not actor_ids or
            not all(isinstance(key, str) and key for key in actor_ids) or len(set(actor_ids)) != len(actor_ids)):
        raise ValueError("Select one or more distinct renderable actor IDs.")
    if type(preserve_maps) is not bool or type(tint_existing_color) is not bool:
        raise ValueError("preserve_maps and tint_existing_color must be Booleans.")
    record, document, blobs, world = api.level_authoring._load(level_asset_id, editing=True)
    if not record.source_path.resolve().is_relative_to(Path(api.project_root).resolve()):
        raise ValueError("Select a level in this project.")
    wanted = set(actor_ids)
    rows = [e for e in world["entities"] if e.get("entity_id") in wanted]
    if len(rows) != len(wanted) or {e["entity_id"] for e in rows} != wanted:
        raise ValueError("One or more actor IDs are missing or ambiguous.")
    material, properties = _resolve(api, material_asset_id)
    dependencies = [_project_asset(api, key) for key in material.inheritance_chain]
    finish = material_finish(properties)
    maps = _bound_maps(api, properties, dependencies)
    source = {"asset_id": material_asset_id, "fingerprint": material.fingerprint}
    if tint_existing_color and preserve_maps:
        source["tint_existing_color"] = True
    if maps:
        source["mapped_slots"] = sorted(maps)
    expected = {}
    for entity in rows:
        render = entity.get("render")
        if entity.get("editor_locked") or not isinstance(render, dict) or not render:
            raise ValueError(f"Actor {entity.get('name')} is locked or has no render surface.")
        _apply_finish(render, finish, maps, () if preserve_maps else _TEXTURES.values(),
                      tint_existing_color=tint_existing_color)
        entity["surface_source"] = source
        expected[entity["entity_id"]] = copy.deepcopy(render)
    document.metadata["runtime_world"] = world
    with TemporaryDirectory(prefix="tc_surface_", dir=api.project_root) as tmp:
        compile_tcscene_for_runtime(record.source_path, Path(tmp)/"scene.tcruntime", _document=document, _blobs=blobs)
    if api.materials.resolve(material_asset_id).fingerprint != material.fingerprint:
        raise ValueError("The material changed during compilation. Refresh and apply again.")
    api.level_authoring._save(record, document, blobs, anchors=dependencies)
    observed = {e["entity_id"]: e.get("render") for e in api.level_actors(level_asset_id)
                if e.get("entity_id") in wanted and e.get("surface_source") == source}
    if observed != expected:
        raise RuntimeError("Saved render fields changed after publication. Inspect the level before retrying.")
    return dict(operation="apply_material", level_asset_id=level_asset_id, material_asset_id=material_asset_id,
                fingerprint=material.fingerprint, actor_ids=list(actor_ids), changed_count=len(rows),
                verified=True, verification="saved_actor_values", binding="linked")


def _json_bytes(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf8")


def bake_maps(api, asset_id, width, height, normal_convention):
    """Export the procedural layer and original graph, keyed by input and baked content."""
    from ..rendering.procedural_shader_service import bake_procedural_textures, surface_texture_graph

    material, properties = _resolve(api, asset_id)
    if properties.get("domain") != "surface":
        raise ValueError("Texture export currently supports the surface domain.")
    graph = surface_texture_graph(properties)
    root = Path(api.project_root).resolve()
    parent = root / "Exports" / "Materials" / material.fingerprint
    if not parent.resolve().is_relative_to(root):
        raise ValueError("Export directory must be within the project.")
    result = bake_procedural_textures(graph, parent, width=width, height=height,
                                      normal_convention=normal_convention, pack_orm=True)
    target = Path(result["manifest"]).parent
    if target.resolve().parent != parent.resolve():
        raise ValueError("Exported directory must be within the material bundle.")
    if api.materials.resolve(asset_id).fingerprint != material.fingerprint:
        raise ValueError("Material changed during export. Refresh and bake again.")
    limitations = ["UV maps approximate surface relief. Lighting, live simulation, outlines and scattering stay in Garden."]
    if properties.get("material_layers"):
        limitations.append("Layer maps capture UVs at time zero. Geometry, view inputs, volume samples, shader code and field history require Garden.")
    if properties.get("material_animation") or "intensity" in properties.get("surface_detail", {}):
        limitations.append("Textures are a static procedural sample at time zero. Motion and keyframes stay in material.json.")
    if properties.get("texture_bindings"):
        limitations.append("Source images are preserved by reference and excluded from the procedural maps.")
    if normal_convention != "opengl":
        limitations.append("Use OpenGL normals for a glTF material sample.")
    channels = copy.deepcopy(result["channels"])
    for channel in channels.values():
        channel["path"] = Path(channel["path"]).name
    bundle = {"schema": "tech_connector.material_bundle.v1", "asset_id": asset_id,
              "material": material.properties, "material_fingerprint": material.fingerprint,
              "graph": graph, "normal_convention": normal_convention, "channels": channels,
              "width": width, "height": height, "limitations": limitations}
    source = target / "material.json"
    _write_export(source, bundle)
    gltf = ""
    if normal_convention == "opengl":
        sample = target / "sample.gltf"
        _write_export(sample, _gltf_swatch(channels))
        gltf = str(sample)
    return dict(result, directory=str(target), source=str(source), gltf=gltf,
                material_fingerprint=material.fingerprint, limitations=limitations, verified=True)


def _write_export(path, data):
    """Publish a sidecar without replacing edited files or following stale export links."""
    payload = _json_bytes(data)
    try:
        with path.open("xb") as stream:
            stream.write(payload)
    except FileExistsError:
        pass
    if path.is_symlink() or path.read_bytes() != payload:
        raise ValueError(f"An edited export exists at {path}. Keep it separate before re-exporting.")


def _gltf_swatch(channels):
    """A portable one-metre card. Keep shading losses explicit in the sibling source document."""
    import base64
    import struct

    data = bytearray()
    views, accessors = [], []
    for kind, values in (
        ("VEC3", [-.5,-.5,0, .5,-.5,0, .5,.5,0, -.5,-.5,0]),
        ("VEC3", [0,0,1]*4),
        ("VEC2", [0,1, 1,1, 1,0, 0,0]),
        ("SCALAR", [0,1,2, 0,2,3]),
    ):
        index = kind == "SCALAR"
        block = struct.pack("<" + ("H" if index else "f") * len(values), *values)
        accessors.append(dict(bufferView=len(views), componentType=5123 if index else 5126,
                              count=6 if index else 4, type=kind))
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(block)))
        data.extend(block)
    accessors[0].update(min=[-.5,-.5,0], max=[.5,.5,0])
    uri = "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii")
    textures = ["base_color", "normal", "orm"]
    appearance = {}
    if "emissive" in channels:
        appearance.update(emissiveTexture={"index": len(textures)}, emissiveFactor=[1., 1., 1.])
        textures.append("emissive")
    if "opacity" in channels:
        # The base color bake also carries straight alpha.
        appearance["alphaMode"] = "BLEND"
    return {
        "asset": {"version": "2.0", "generator": "Garden"},
        "buffers": [dict(uri=uri, byteLength=len(data))], "bufferViews": views, "accessors": accessors,
        "images": [dict(uri=channels[key]["path"]) for key in textures],
        "textures": [dict(source=i) for i in range(len(textures))],
        "materials": [{**appearance, "pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                                                "metallicRoughnessTexture": {"index": 2}},
                       "normalTexture": {"index": 1}, "occlusionTexture": {"index": 2}, "doubleSided": True}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                                    "indices": 3, "material": 0}]}],
        "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0,
    }
