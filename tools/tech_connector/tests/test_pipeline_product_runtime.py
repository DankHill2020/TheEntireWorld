from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI


def test_pipeline_catalog_executes_through_api(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import native_editor_operation_catalog, native_editor_operation_from_text
    api = TCEditorAPI(tmp_path, database=AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")); source = api.create_asset("tc.data", "Source")
    platform = api.create_pipeline_asset("tc.platform_profile", "Windows", properties={"platform": "windows", "overrides": {"renderer": "d3d11"}})
    quality = api.create_pipeline_asset("tc.quality_profile", "High", properties={"quality_level": "high", "rendering": {"shadows": 3}})
    bundle = api.create_pipeline_asset("tc.asset_bundle", "Core", properties={"root_asset_ids": [source.asset_id]})
    cook = api.create_pipeline_asset("tc.cook_manifest", "Cook", properties={"root_asset_ids": [source.asset_id], "platform_profile_asset_id": platform.asset_id, "quality_profile_asset_id": quality.asset_id})
    assets = [platform, api.create_pipeline_asset("tc.device_profile", "Desktop", properties={"device_class": "desktop", "overrides": {"texture_quality": 3}}), quality, bundle,
        api.create_pipeline_asset("tc.asset_label", "Label", properties={"label": "content.core", "asset_ids": [source.asset_id]}), cook,
        api.create_pipeline_asset("tc.packaging_manifest", "Package", properties={"cook_manifest_asset_id": cook.asset_id, "bundles": [bundle.asset_id]}),
        api.create_pipeline_asset("tc.patch_definition", "Patch", properties={"base_version": "1.0", "target_version": "1.1", "asset_ids": [source.asset_id]}),
        api.create_pipeline_asset("tc.localization_build_target", "Localization", properties={"cultures": ["en-US", "es"], "source_asset_ids": [source.asset_id]}),
        api.create_pipeline_asset("tc.automated_test", "Test", properties={"steps": [{"action": "open_project"}, {"action": "play"}]}),
        api.create_pipeline_asset("tc.performance_budget", "Budget", properties={"budgets": {"frame_ms": 16.67, "memory_mb": 2048}}),
        api.create_pipeline_asset("tc.import_preset", "Import", properties={"asset_type": "tc.static_mesh", "source_patterns": ["*.fbx"]}),
        api.create_pipeline_asset("tc.export_preset", "Export", properties={"target": "usd", "asset_types": ["tc.static_mesh"]}),
        api.create_pipeline_asset("tc.validation_rule_set", "Rules", properties={"rules": [{"id": "valid_name", "severity": "error", "check": "name"}]}),
        api.create_pipeline_asset("tc.plugin_manifest", "Plugin", properties={"plugin_id": "example", "version": "1.0.0", "modules": [{"name": "Runtime"}], "dependencies": [{"plugin_id": "core"}]}),
    ]
    contexts = {"tc.asset_bundle": {"dependency_closure": [source.asset_id]}, "tc.asset_label": {"query_matches": [source.asset_id]}, "tc.cook_manifest": {"dependency_closure": [source.asset_id]}, "tc.patch_definition": {"dependency_closure": [source.asset_id]}, "tc.localization_build_target": {"available_cultures": ["en-US"]}, "tc.automated_test": {"step_outcomes": [True, True]}, "tc.performance_budget": {"measurements": {"frame_ms": 10, "memory_mb": 500}}, "tc.import_preset": {"source_path": "hero.fbx"}, "tc.export_preset": {"asset_type": "tc.static_mesh"}, "tc.validation_rule_set": {"subject": {"name": "Hero"}}, "tc.plugin_manifest": {"available_dependencies": ["core"]}}
    results = {api.database.asset(asset.asset_id).asset_type: api.execute_pipeline_asset(asset.asset_id, context=contexts.get(api.database.asset(asset.asset_id).asset_type)) for asset in assets}
    assert results["tc.platform_profile"]["resolved_settings"]["renderer"] == "d3d11"
    assert results["tc.asset_bundle"]["asset_ids"] == [source.asset_id]
    assert results["tc.automated_test"]["passed"] is True
    assert results["tc.performance_budget"]["passed"] is True
    assert results["tc.import_preset"]["matched"] is True
    assert results["tc.plugin_manifest"]["loadable"] is True
    assert all(result["status"] == "succeeded" for result in results.values())
    assert "execute_pipeline_asset" in api.capability_contract()["pipeline_operations"]
    assert native_editor_operation_catalog()["native.execute_pipeline_asset"].mutates_project is False
    assert native_editor_operation_from_text("Plan this packaging manifest") == "native.execute_pipeline_asset"
