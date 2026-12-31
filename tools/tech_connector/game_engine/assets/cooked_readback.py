"""Read-only postconditions for persisted, content-addressed Garden cook products."""
from .asset_database_service import _file_hash

# Persisted artifact keys are storage contracts, independent of the writer reply.
COOK_KEYS = {
    "source_asset":"source_manifest", "pipeline_asset":"pipeline_manifest",
    "rendering_asset":"rendering_runtime", "animation_production_asset":"animation_production",
    "simulation_asset":"simulation_asset", "physics_product":"physics_product",
    "gameplay_system_asset":"gameplay_system", "ui_2d_asset":"ui_2d",
    "audio_production_asset":"audio_production", "media_production_asset":"media_production",
    "canonical_geometry":"canonical_geometry", "static_mesh_runtime":"static_mesh",
    "video_runtime":"video_runtime", "font_runtime":"font_runtime",
    "procedural_graph":"procedural_geometry", "level_sequence":"level_sequence_runtime",
    "material":"material_runtime", "prefab":"prefab_runtime", "audio_asset":"audio_runtime",
    "behavior_graph":"behavior_graph", "image_project":"image_project",
    "gameplay_foundation_asset":"gameplay_foundation", "effect_system":"effect_runtime",
    "locomotion_controller":"locomotion_runtime", "ui_document":"ui_layout_preview",
    "geometry_optimization":"geometry_optimization_plan", "cloth":"cloth_runtime",
    "character_asset":{"tc.skin_binding":"skin_binding_runtime", "tc.skeletal_mesh":"skeletal_mesh_plan",
                       "tc.skeleton":"skeleton_runtime"},
    "physics":{"tc.physics_asset":"physics_asset_runtime","tc.physics_constraint":"physics_constraint_runtime"},
    "groom":{"tc.groom":"groom_runtime","tc.groom_binding":"groom_binding_runtime",
             "tc.hair_material":"hair_material_runtime"},
    "animation_asset":{}, "rig_asset":{},
}


def inspect_product(api, asset_id, family, platform, quality):
    if not all(isinstance(v, str) and v.strip() and ":" not in v for v in (platform, quality)):
        raise ValueError("Expected unambiguous platform and quality keys")
    db = api.database
    source = db.asset(asset_id)
    if source is None or source.status != "ready":
        raise ValueError("Cook source is unavailable")
    kind = COOK_KEYS[family]
    if isinstance(kind, dict):
        from .rig_asset_service import RIG_ASSET_TYPES
        t = source.asset_type
        if family == "animation_asset" and t in api.animation._TYPES:
            kind = t.removeprefix("tc.") + "_runtime"
        elif family == "rig_asset" and t in RIG_ASSET_TYPES:
            kind = "rig_asset"
        elif family == "rig_asset" and t in {"tc.control_rig","tc.ik_rig","tc.ik_retargeter"}:
            kind = t.removeprefix("tc.") + "_runtime"
        else:
            kind = kind.get(t)
        if not kind:
            raise ValueError("Source type cannot produce this artifact")
    key = f"{kind}:{platform}:{quality}"
    item = db.derived(asset_id, key)
    if not item or item.source_hash != source.content_hash:
        raise ValueError("No current product for the requested variant")
    path = item.path
    if (path.is_symlink() or not path.resolve().is_relative_to(db.cache_root.resolve())
            or path.parent.name != item.content_hash[:2] or not path.name.startswith(item.content_hash + ".")
            or path.stat().st_size == 0 or _file_hash(path) != item.content_hash):
        raise ValueError("Invalid or altered cooked product")
    closure = db.dependency_closure([asset_id])
    for dep_id in closure:
        if dep_id == asset_id:
            continue
        dep = db.asset(dep_id)
        if (dep is None or dep.status != "ready" or not dep.source_path.is_file()
                or _file_hash(dep.source_path) != dep.content_hash or db.asset(dep_id) != dep):
            raise ValueError("Cook dependency is missing or changed")
    if db.dependency_closure([asset_id]) != closure:
        raise ValueError("Dependency graph changed during inspection")
    if (_file_hash(source.source_path) != item.source_hash or db.derived(asset_id, key) != item
            or db.asset(asset_id) != source):
        raise ValueError("Source or product changed during inspection")
    if any(item.metadata.get(k, v) != v for k,v in (("platform",platform),("quality",quality))):
        raise ValueError("Stored variant metadata differs from the product key")
    _, stored_platform, stored_quality = item.key.rsplit(":", 2)
    return {"asset_id":item.asset_id,"platform":stored_platform,"quality":stored_quality,
            "key":item.key,"content_hash":item.content_hash,"source_hash":item.source_hash}

