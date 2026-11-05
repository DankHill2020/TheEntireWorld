"""Fail closed when an older Maya tries to use a newer control rig."""

from pathlib import Path
import unittest
from unittest.mock import mock_open, patch

from maya_tools.Rigging.mocap.fbx_to_control_rig import _require_compatible_maya_scene


class MayaSceneVersionGateTests(unittest.TestCase):
    def test_newer_ascii_scene_is_rejected(self):
        header = '//Maya ASCII 2025ff03 scene\nrequires maya "2025ff03";\n'
        with patch.object(Path, "open", mock_open(read_data=header)):
            with self.assertRaisesRegex(RuntimeError, "saved by Maya 2025.*runs Maya 2023"):
                _require_compatible_maya_scene(Path("rig.ma"), "2023")

    def test_matching_and_older_ascii_scenes_are_allowed(self):
        header = '//Maya ASCII 2023ff03 scene\nrequires maya "2023ff03";\n'
        with patch.object(Path, "open", mock_open(read_data=header)):
            _require_compatible_maya_scene(Path("rig.ma"), "2023")
            _require_compatible_maya_scene(Path("rig.ma"), "2025")

    def test_requires_header_is_used_when_comment_is_missing(self):
        with patch.object(Path, "open", mock_open(read_data='requires maya "2025ff03";\n')):
            with self.assertRaisesRegex(RuntimeError, "Maya 2025"):
                _require_compatible_maya_scene(Path("rig.ma"), "2023")

    def test_binary_scene_is_not_guessed_from_text(self):
        with patch.object(Path, "open", side_effect=AssertionError("should not read")):
            _require_compatible_maya_scene(Path("rig.mb"), "2023")


if __name__ == "__main__":
    unittest.main()
