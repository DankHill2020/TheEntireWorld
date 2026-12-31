"""Exercise Garden material export, independent map verification and snapshot publication."""
import hashlib
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def _write_json(path, value):
    path.write_bytes(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode())


@pytest.mark.parametrize("orientation", ["directx", "opengl"])
def test_restored_instance_is_an_independent_editable_snapshot(tmp_path, orientation):
    api = TCEditorAPI(tmp_path)
    parent = api.create_material("Base", preset="woven_linen").asset_id
    child = api.create_material_instance(
        "Fine", parent, overrides={"surface_detail.scale": 4.0, "roughness": .7},
        static_switch_overrides={"bonus": True},
    ).asset_id
    source = api.materials.resolve(child)
    baked = api.bake_material_textures(child, width=35, height=22, normal_convention=orientation)
    path = Path(baked["source"])
    original = path.read_bytes()
    restored = api.import_material_bundle(str(path.relative_to(tmp_path)), "Copy", folder="Study/Fabrics")
    key = restored["asset_id"]
    assert restored["verified"] and restored["normal_convention"] == orientation
    assert set(restored["channels"]) == set(baked["channels"])
    assert restored["source_asset_id"] == child and restored["source_fingerprint"] == source.fingerprint
    assert key not in (parent, child)
    reopened = TCEditorAPI(tmp_path)
    assert reopened.database.asset(key).source_path.parent == tmp_path / "Assets/Study/Fabrics"
    surface = reopened.materials.resolve(key)
    assert surface.source_type == "tc.material" and surface.properties == source.properties
    assert surface.inheritance_chain == (key,) and not surface.dependencies
    assert surface.properties["surface_detail"]["scale"] == 4.
    assert surface.properties["static_switches"]["bonus"]
    second = reopened.bake_material_textures(key, width=35, height=22, normal_convention=orientation)
    assert second["fingerprint"] == baked["fingerprint"]
    reopened.materials.update_properties(key, {"roughness": .25})
    assert reopened.materials.resolve(key).properties["roughness"] == .25
    assert api.materials.resolve(child).properties["roughness"] == .7
    assert path.read_bytes() == original


@pytest.fixture
def export(tmp_path):
    api = TCEditorAPI(tmp_path)
    key = api.create_material("Paint", preset="brushed_steel").asset_id
    bake = api.bake_material_textures(key, width=31, height=27)
    return api, key, Path(bake["source"])


def _reject(api, source, **kwargs):
    before = api.database.list_assets()
    contents = set((api.project_root / "Assets").rglob("*"))
    with pytest.raises((ValueError, FileExistsError)):
        api.import_material_bundle(str(source), kwargs.pop("name", "Invalid"), **kwargs)
    assert api.database.list_assets() == before
    assert set((api.project_root / "Assets").rglob("*")) == contents


@pytest.mark.parametrize("key, value", [
    ("schema", "tech_connector.material_bundle.v2"), ("asset_id", "tc.asset.missing"),
    ("normal_convention", "directx"), ("normal_convention", "unknown"), ("width", 32),
    ("height", True), ("height", 5000), ("graph", {}), ("channels", {}), ("material", {}),
    ("material_fingerprint", "0" * 64),
])
def test_edited_recipe_fails_before_publishing(export, key, value):
    api, _, path = export
    doc = json.loads(path.read_bytes())
    doc[key] = value
    _write_json(path, doc)
    _reject(api, path)


@pytest.mark.parametrize("mutation", ["map", "checksum", "channel", "path", "missing", "sample", "both_manifests"])
def test_map_integrity_is_derived_from_source_even_with_two_edited_manifests(export, mutation):
    api, _, path = export
    doc = json.loads(path.read_bytes())
    normal = doc["channels"]["normal"]
    image = path.with_name(normal["path"])
    if mutation in ("map", "both_manifests"):
        image.write_bytes(path.with_name("base_color.png").read_bytes())
        if mutation == "both_manifests":
            normal["sha256"] = hashlib.sha256(image.read_bytes()).hexdigest()
            recipe = path.with_name("bake.json")
            bake = json.loads(recipe.read_bytes())
            bake["hashes"]["normal"] = normal["sha256"]
            recipe.write_text(json.dumps(bake, indent=2, sort_keys=True), encoding="utf8")
    elif mutation == "checksum":
        normal["sha256"] = "f" * 64
    elif mutation == "channel":
        normal["color_space"] = "srgb"
    elif mutation == "path":
        normal["path"] = "../outside.png"
    elif mutation == "missing":
        image.unlink()
    elif mutation == "sample":
        path.with_name("sample.gltf").write_bytes(b"{}")
    _write_json(path, doc)
    _reject(api, path)


def test_rejects_changed_source_output_collisions_and_path_escape(export):
    api, original, path = export
    _reject(api, path, name="Paint")
    _reject(api, path, name="../Paint")
    _reject(api, path, folder="../Elsewhere")
    _reject(api, path, folder=str(api.project_root.parent))
    _reject(api, path.parent / ".." / path.parent.name / path.name)
    _reject(api, api.project_root.parent / "material.json")
    api.materials.update_properties(original, {"roughness": .12})
    _reject(api, path)


def test_rejects_changed_parent(export):
    api, parent, _ = export
    child = api.create_material_instance("Child", parent, overrides={"metalness": .12}).asset_id
    path = api.bake_material_textures(child, width=16, height=19)["source"]
    api.materials.update_properties(parent, {"base_color": "#776645"})
    _reject(api, path)


def test_publication_rechecks_inputs_and_rolls_back_if_a_map_changed(export, monkeypatch):
    from tech_connector.game_engine.assets.asset_database_service import AssetDatabase

    api, _, path = export
    old = AssetDatabase._record_asset
    before = api.database.list_assets()

    def alter_map(self, *args, **kwargs):
        result = old(self, *args, **kwargs)
        path.with_name("normal.png").write_bytes(b"changed concurrently")
        return result

    monkeypatch.setattr(AssetDatabase, "_record_asset", alter_map)
    with pytest.raises(OSError, match="changed during publication"):
        api.import_material_bundle(str(path), "Concurrent")
    assert api.database.list_assets() == before
    assert not list((api.project_root / "Assets").rglob("Concurrent*"))


def test_import_honors_undo_and_leaves_source_unchanged(export):
    api, parent, path = export
    result = api.import_material_bundle(str(path), "New")
    target = api.database.asset(result["asset_id"]).source_path
    assert target.is_file()
    original = api.database.asset(parent)
    api.assets.undo_last()
    assert not target.exists() and api.database.asset(parent) == original
    assert path.is_file()


def test_image_binding_outside_the_procedural_bake_is_not_silently_lost(export):
    api, parent, path = export
    image = api.assets.import_asset(path.with_name("base_color.png"), type_id="tc.texture")
    api.materials.assign_texture(parent, "base_color", image.asset_id)
    result = api.bake_material_textures(parent, width=18, height=14)
    with pytest.raises(ValueError, match="self-contained"):
        api.import_material_bundle(result["source"], "Detached")
    assert not list((api.project_root / "Assets").rglob("Detached*"))


def test_unindexed_edit_to_original_is_rejected(export):
    api, parent, path = export
    record = api.database.asset(parent)
    record.source_path.write_bytes(record.source_path.read_bytes() + b"\n")
    _reject(api, path)
