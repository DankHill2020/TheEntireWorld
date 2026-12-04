from __future__ import annotations

from tech_connector.game_engine.assets.asset_type_registry import (
    AssetTypeDescriptor,
    builtin_asset_type_registry,
)


def test_builtin_registry_clones_are_independent_after_extension_mutation() -> None:
    first = builtin_asset_type_registry()
    second = builtin_asset_type_registry()
    original_count = len(second.all())
    shared_extension = first.require("tc.level").extensions[0]

    first.unregister("tc.level")
    first.register(
        AssetTypeDescriptor(
            type_id="tc.test_level_override",
            display_name="Test Level Override",
            family="Test",
            extensions=(shared_extension,),
        )
    )

    assert len(second.all()) == original_count
    assert second.require("tc.level").type_id == "tc.level"
    assert second.infer("Example.tcscene").type_id == "tc.level"
    assert first.infer("Example.tcscene").type_id == "tc.test_level_override"


def test_builtin_registry_clone_reuses_immutable_descriptor_instances() -> None:
    first = builtin_asset_type_registry()
    second = builtin_asset_type_registry()

    assert first.require("tc.level") is second.require("tc.level")
