"""A positive proof must use the approved virtual Unreal folder."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _ephemeral_harness_behavior_contract_errors,
)


class VirtualAssetProofFixtureTests(unittest.TestCase):
    def test_positive_fixture_outside_game_is_rejected(self) -> None:
        source = '''__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_path": ["R1_B1"]}
import unittest
from pipeline.handoff import handoff_manifest
class TestManifest(unittest.TestCase):
    def test_path(self):
        exports = [{"source_dcc": "maya", "fbx_path": "Crate.fbx",
                    "asset_type": "static_mesh", "frame_range": None}]
        unreal_folder = "/path/to/unreal"
        result = handoff_manifest(exports, unreal_folder)
        self.assertEqual(result, ())
'''
        errors = _ephemeral_harness_behavior_contract_errors(
            source,
            [{
                "behavior_id": "R1_B1",
                "test_name": "test_path",
                "polarity": "positive",
                "requirement_text": "unreal_folder must be /Game or a /Game/... path of safe segments",
                "owner_execution": {"callable_name": "handoff_manifest"},
            }],
            generated_files=[(
                "pipeline/handoff.py", "",
                "def handoff_manifest(exports, unreal_folder):\n    return ()\n",
            )],
            request_prompt="unreal_folder must be /Game or a /Game/... path of safe segments",
        )
        self.assertTrue(any("positive virtual asset fixture" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
