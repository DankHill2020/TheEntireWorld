"""Literal disposable proofs must respect the requested FBX handoff contract."""

import unittest

from tech_connector.services.project_edit_workflow_part_06 import (
    _build_ephemeral_behavior_harness_stage,
    _literal_handoff_proof_errors,
    _repair_ephemeral_literal_oracles,
)
import ast


REQUEST = (
    "source_dcc must be 'maya' or 'blender' case-insensitively; "
    "asset_type must be 'static_mesh' or 'skeletal_mesh'. "
    "fbx_path must be a str or pathlib.Path with an .fbx suffix. "
    "frame_range must be None for static meshes, or a two-integer tuple for skeletal meshes. "
    "unreal_folder must be /Game or a /Game/... path of safe segments. "
    "Use unreal_folder/stem joined by one slash."
)


def proof_errors(body: str) -> list[str]:
    tree = ast.parse("def test_handoff(self):\n" + "\n".join(
        "    " + line for line in body.splitlines()
    ))
    return _literal_handoff_proof_errors(tree.body[0], "handoff_manifest", REQUEST)


class HandoffDisposableProofContractTests(unittest.TestCase):
    def test_bounded_proof_keeps_original_request_constraints(self) -> None:
        stage, _ = _build_ephemeral_behavior_harness_stage(
            prompt=REQUEST,
            implementation_plan={},
            generated_files=[("pipeline/handoff.py", "", "def handoff_manifest(exports, unreal_folder):\n    return ()\n")],
            project_root="/project",
            behavior_rows_override=[{
                "behavior_id": "R1_B1",
                "requirement_id": "R1",
                "requirement_text": "Return output rows",
                "test_name": "test_rows",
                "owner_execution": {"callable_name": "handoff_manifest"},
            }],
        )
        self.assertIsNotNone(stage)
        self.assertIn(REQUEST, stage.user_prompt)
        self.assertIn("This capsule covers only:", stage.user_prompt)

    def test_rejects_invalid_fixture_and_wrong_virtual_oracle(self) -> None:
        errors = proof_errors('''
exports = [{'source_dcc': 'Maya', 'fbx_path': 'Crate.fbx',
            'asset_type': 'Mesh', 'frame_range': None}]
unreal_folder = '/Unreal/Props'
result = handoff_manifest(exports, unreal_folder)
expected = ({'unreal_path': '/unreal/props/Crate'},)
self.assertEqual(result, expected)
'''.strip())
        self.assertTrue(any("invalid positive asset_type" in error for error in errors))
        self.assertTrue(any("invalid positive Unreal folder" in error for error in errors))
        self.assertTrue(any("expects unreal_path" in error for error in errors))

    def test_rejects_wrong_stem_oracle_on_otherwise_valid_fixture(self) -> None:
        errors = proof_errors('''
exports = [{'source_dcc': 'blender', 'fbx_path': 'path/to/Hero.fbx',
            'asset_type': 'skeletal_mesh', 'frame_range': (1, 24)}]
unreal_folder = '/Game/Rigs/'
result = handoff_manifest(exports, unreal_folder)
expected = ({'unreal_path': '/game/rigs/path/to/Hero'},)
self.assertEqual(result, expected)
'''.strip())
        self.assertEqual(len(errors), 1)
        self.assertIn("/Game/Rigs/Hero", errors[0])

    def test_accepts_valid_literals(self) -> None:
        errors = proof_errors('''
exports = [{'source_dcc': 'Maya', 'fbx_path': 'Crate.fbx',
            'asset_type': 'static_mesh', 'frame_range': None}]
unreal_folder = '/Game/Props/'
result = handoff_manifest(exports, unreal_folder)
expected = ({'unreal_path': '/Game/Props/Crate'},)
self.assertEqual(result, expected)
'''.strip())
        self.assertEqual(errors, [])

    def test_rejects_wrong_frame_shape(self) -> None:
        errors = proof_errors('''
exports = [{'source_dcc': 'Maya', 'fbx_path': 'Hero.fbx',
            'asset_type': 'skeletal_mesh', 'frame_range': (True, 2)}]
unreal_folder = '/Game/Rigs'
handoff_manifest(exports, unreal_folder)
'''.strip())
        self.assertTrue(any("skeletal mesh an invalid frame range" in error for error in errors))

    def test_repairs_literal_positive_fixture_and_expected_schema(self) -> None:
        source = '''__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_rows": ["R1_B1"]}
import unittest
from pipeline.handoff import handoff_manifest
class TestRows(unittest.TestCase):
    def test_rows(self):
        exports = [{'source_dcc': 'Maya', 'fbx_path': 'path/to/Crate.fbx',
                    'asset_type': 'Mesh', 'frame_range': None}]
        unreal_folder = '/Game/Props/'
        result = handoff_manifest(exports, unreal_folder)
        expected = ({'unreal_path': '/game/props/path/to/Crate.fbx'},)
        self.assertEqual(result, expected)
'''
        request = (
            "Implement handoff_manifest(exports, unreal_folder). " + REQUEST +
            " Return a tuple of new dictionaries in input order with exactly "
            "source_dcc, source_file, asset_type, frame_range, and unreal_path keys."
        )
        repaired, notes = _repair_ephemeral_literal_oracles(source, request, [{
            "behavior_id": "R1_B1", "polarity": "positive",
        }])
        self.assertTrue(notes)
        self.assertIn("'asset_type': 'static_mesh'", repaired)
        self.assertIn("'unreal_path': '/Game/Props/Crate'", repaired)
        self.assertIn("'source_file': 'path/to/Crate.fbx'", repaired)
        compile(repaired, "<repaired proof>", "exec")


if __name__ == "__main__":
    unittest.main()
