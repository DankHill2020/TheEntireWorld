"""Mixed string and Path operations are found before model-backed proof."""

import ast
import unittest

from tech_connector.services.implementation_plan_quality_part_04 import (
    _path_union_attribute_gaps,
)


def gaps(source: str) -> list[str]:
    plan = {"chunks": [{
        "path": "pipeline/handoff.py", "owner": "handoff_manifest",
        "requirements": [{"text": "fbx_path must be a str or pathlib.Path"}],
    }]}
    from pathlib import Path
    path = str(Path("pipeline/handoff.py").resolve())
    return _path_union_attribute_gaps(plan, {path: ast.parse(source)})


class PathUnionStaticGuardTests(unittest.TestCase):
    def test_direct_stem_on_union_is_rejected(self) -> None:
        source = "def handoff_manifest(row):\n    fbx_path = row['fbx_path']\n    return fbx_path.stem\n"
        self.assertIn("Path-only", gaps(source)[0])

    def test_endswith_on_path_is_rejected(self) -> None:
        source = (
            "from pathlib import Path\n"
            "def handoff_manifest(row):\n"
            "    fbx_path = Path(row['fbx_path'])\n"
            "    return fbx_path.endswith('.fbx')\n"
        )
        self.assertIn("str-only", gaps(source)[0])

    def test_separate_normalized_path_is_accepted(self) -> None:
        source = (
            "from pathlib import Path\n"
            "def handoff_manifest(row):\n"
            "    fbx_path = row['fbx_path']\n"
            "    parsed_path = Path(fbx_path)\n"
            "    return str(fbx_path), parsed_path.stem\n"
        )
        self.assertEqual(gaps(source), [])


if __name__ == "__main__":
    unittest.main()
