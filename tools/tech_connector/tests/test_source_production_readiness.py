import pytest

from tech_connector.game_engine.assets.asset_type_registry import (
    BUILTIN_ASSET_TYPE_REGISTRY,
    QUALIFIED_SOURCE_PRODUCTION_TYPES,
)
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_source_assets_are_classified_separately_from_runtime_assets():
    for type_id in QUALIFIED_SOURCE_PRODUCTION_TYPES:
        assert BUILTIN_ASSET_TYPE_REGISTRY.require(type_id).maturity == "production_ready"


def test_source_reference_manifest_variants_and_publish_are_dependency_tracked(tmp_path):
    api = TCEditorAPI(tmp_path / "project")
    maya_path = tmp_path / "scene.ma"
    usd_path = tmp_path / "stage.usda"
    maya_path.write_text("//Maya ASCII\n", encoding="utf-8")
    usd_path.write_text('#usda 1.0\ndef Xform "Root" {}\n', encoding="utf-8")
    maya = api.ingest_source_asset(maya_path, type_id="tc.dcc_scene", provider="maya")
    usd = api.ingest_source_asset(usd_path, type_id="tc.usd_stage", provider="usd")
    reference = api.create_source_reference("Reference", maya.asset_id, namespace="hero")
    manifest = api.create_source_dependency_manifest("Manifest", [maya.asset_id, usd.asset_id])
    variants = api.create_source_variant_set(
        "Variants", maya.asset_id,
        [{"name": "maya", "asset_id": maya.asset_id}, {"name": "usd", "asset_id": usd.asset_id}],
        selection="maya",
    )
    publish = api.create_dcc_publish_package(
        "Publish", [reference.asset_id, manifest.asset_id, variants.asset_id], status="approved",
    )
    for asset in (maya, usd, reference, manifest, variants, publish):
        assert not [issue for issue in api.validate_source_asset(asset.asset_id, deep_hash=True) if issue["severity"] == "error"]
        assert api.cook_source_asset(asset.asset_id).path.read_bytes() == api.cook_source_asset(asset.asset_id).path.read_bytes()
    assert set(api.database.dependencies(publish.asset_id)) == {reference.asset_id, manifest.asset_id, variants.asset_id}


def test_source_reference_and_manifest_are_public_api(tmp_path):
    operations = TCEditorAPI(tmp_path).capability_contract()["source_operations"]
    assert "create_source_reference" in operations
    assert "create_source_dependency_manifest" in operations


def test_managed_source_reuse_preserves_existing_file_identity(tmp_path):
    api = TCEditorAPI(tmp_path / "project")
    source = tmp_path / "Shelter.ma"
    source.write_bytes(b"// source")
    original = api.ingest_source_asset(source, type_id="tc.dcc_scene", provider="maya")
    managed = api.project_root / "SourceContent" / "maya" / source.name
    before = managed.stat()
    second = api.ingest_source_asset(source, type_id="tc.dcc_scene", provider="maya", name="Next")
    assert original.asset_id != second.asset_id
    assert original.managed_source_path == second.managed_source_path == str(managed)
    assert (managed.stat().st_ino, managed.stat().st_mtime_ns) == (before.st_ino, before.st_mtime_ns)


def test_ingest_never_replaces_a_concurrent_save_or_creates_a_wrapper_for_it(tmp_path):
    api = TCEditorAPI(tmp_path / "project")
    source = tmp_path / "Shelter.ma"
    source.write_bytes(b"// import")
    managed = api.project_root / "SourceContent" / "maya" / source.name

    def competing_save(completed, total):
        if not managed.exists():
            managed.write_bytes(b"// editor")

    with pytest.raises(FileExistsError):
        api.assets.import_asset(source, type_id="tc.dcc_scene", progress_callback=competing_save)
    assert managed.read_bytes() == b"// editor" and not api.database.asset_ids()
    assert list(managed.parent.iterdir()) == [managed]


@pytest.mark.parametrize("key", ["source_hash", "managed_source_path", "original_source_path", "source_size"])
def test_wrapper_metadata_cannot_replace_measured_provenance(tmp_path, key):
    api = TCEditorAPI(tmp_path / "project")
    source = tmp_path / "Building.ma"
    source.write_bytes(b"// fixture")
    with pytest.raises(ValueError, match="provenance"):
        api.ingest_source_asset(source, type_id="tc.dcc_scene", properties={key: "unrelated"})
    assert not (api.project_root / "SourceContent" / "maya" / source.name).exists()
    assert not api.database.asset_ids()


def test_managed_copy_rejects_a_mid_copy_edit_before_publication(tmp_path):
    api = TCEditorAPI(tmp_path / "project")
    source = tmp_path / "Building.ma"
    source.write_bytes(b"a" * (2 * 1024 * 1024))

    def change_last_byte(done, total):
        if done < total:
            with source.open("r+b") as stream:
                stream.seek(-1, 2)
                stream.write(b"x")

    with pytest.raises(OSError, match="staged source"):
        api.assets.import_asset(source, type_id="tc.dcc_scene", progress_callback=change_last_byte)
    assert not (api.project_root / "SourceContent" / "maya" / source.name).exists()
    assert not api.database.asset_ids()
