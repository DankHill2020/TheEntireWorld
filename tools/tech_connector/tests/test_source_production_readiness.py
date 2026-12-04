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
