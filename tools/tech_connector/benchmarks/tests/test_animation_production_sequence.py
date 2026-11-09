"""Animation-production catalog and full sequence editorial checks."""

from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tech_connector.game_engine.assets.animation_production_service import (
    ANIMATION_PRODUCTION_ASSET_TYPES, AnimationProductionService,
)
from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_schema_service import asset_property_schema
from tech_connector.game_engine.assets.asset_type_registry import builtin_asset_type_registry
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.sequence_asset_service import (
    SequenceAssetService, evaluate_sequence, new_level_blend_section,
)


class AnimationProductionSequenceTests(unittest.TestCase):
    def test_complete_animation_catalog_has_schema_and_editor_contract(self) -> None:
        with TemporaryDirectory() as directory:
            registry = builtin_asset_type_registry(); api = TCEditorAPI(Path(directory))
            self.assertEqual(len(ANIMATION_PRODUCTION_ASSET_TYPES), 16)
            for index, type_id in enumerate(ANIMATION_PRODUCTION_ASSET_TYPES):
                descriptor = registry.require(type_id)
                self.assertTrue(descriptor.creatable)
                self.assertEqual(descriptor.maturity, "authoring_preview")
                self.assertTrue(asset_property_schema(type_id), type_id)
                self.assertEqual(api.create_animation_production_asset(type_id, f"Animation{index}").type_id, type_id)
            self.assertIn("cook_animation_production_asset", api.capability_contract()["animation_production_operations"])
            self.assertIn("split_sequence_section", api.capability_contract()["sequence_operations"])

    def test_nested_sequence_level_transition_and_editorial_operations(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            sequences = SequenceAssetService(root, database)
            child = sequences.create("Child", duration_frames=48, fps=24)
            level = sequences.operations.create_asset("tc.level", "Interior", folder="Assets/World")
            parent = sequences.create("Master", duration_frames=120, fps=24)
            sub_track = sequences.add_track(parent.asset_id, "sub_sequence", "Nested Shots")
            sub = sequences.add_section(parent.asset_id, sub_track["id"], "Child Shot", 12, 60, referenced_asset_id=child.asset_id)
            blend_track = sequences.add_track(parent.asset_id, "level_blend", "Level Transitions")
            sequences.add_section(parent.asset_id, blend_track["id"], "Enter Interior", 24, 72, referenced_asset_id=level.asset_id)
            duplicate = sequences.duplicate_section(parent.asset_id, sub_track["id"], sub["id"], frame_offset=60)
            left, right = sequences.split_section(parent.asset_id, sub_track["id"], duplicate["id"], 84)
            trimmed = sequences.trim_section(parent.asset_id, sub_track["id"], right["id"], end_frame=108)
            self.assertEqual(left["end_frame"], 84)
            self.assertEqual(trimmed["end_frame"], 108)
            self.assertGreaterEqual(sequences.ripple_sections(parent.asset_id, 84, 12), 1)
            evaluated = evaluate_sequence(sequences.properties(parent.asset_id), 30)
            self.assertEqual(evaluated["sub_sequences"][0]["sequence_asset_id"], child.asset_id)
            self.assertEqual(evaluated["level_blends"][0]["level_asset_id"], level.asset_id)
            self.assertFalse([issue for issue in sequences.validate(parent.asset_id) if issue.severity == "error"])

    def test_render_preset_is_dependency_and_cooks_deterministically(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory); database = AssetDatabase(root / ".tech_connector" / "assets.sqlite3")
            animation = AnimationProductionService(root, database)
            preset = animation.create("tc.render_queue_preset", "Final", properties={"resolution": [3840, 2160], "format": "exr"})
            sequence = SequenceAssetService(root, database); master = sequence.create("Master")
            settings = sequence.apply_render_queue_preset(master.asset_id, preset.asset_id)
            self.assertEqual(settings["resolution"], [3840, 2160])
            self.assertIn((preset.asset_id, "sequence_reference"), database.dependency_edges(master.asset_id))
            first = animation.cook(preset.asset_id); second = animation.cook(preset.asset_id)
            self.assertEqual(first.content_hash, second.content_hash)


if __name__ == "__main__":
    unittest.main()
