"""Virtual engine paths and tuple manifests receive early source checks."""

import ast
import unittest
from pathlib import Path

from tech_connector.services.implementation_plan_quality_part_04 import (
    _virtual_asset_path_gaps,
)


def gaps(source: str) -> list[str]:
    path = str(Path("pipeline/handoff.py").resolve())
    plan = {"chunks": [{
        "path": path, "owner": "handoff_manifest",
        "requirements": [{"text": text} for text in (
            "unreal_folder must be /Game or a /Game/... path",
            "one trailing slash is allowed",
            "Do not require files to exist",
            "Return a tuple of new dictionaries with str(fbx_path)",
        )],
    }]}
    return _virtual_asset_path_gaps(plan, {path: ast.parse(source)})


class VirtualAssetPathGuardTests(unittest.TestCase):
    def test_rejects_host_path_exists_list_and_overwritten_raw_path(self) -> None:
        source = (
            "import pathlib\n"
            "def handoff_manifest(exports, unreal_folder):\n"
            "    rows = []\n"
            "    fbx_path = pathlib.Path(exports[0])\n"
            "    unreal_path = pathlib.Path(unreal_folder) / fbx_path.stem\n"
            "    if unreal_path.exists():\n        rows.append(str(fbx_path))\n"
            "    return rows\n"
        )
        findings = gaps(source)
        self.assertEqual(len(findings), 4)

    def test_accepts_virtual_string_and_tuple_output(self) -> None:
        source = (
            "from pathlib import Path\n"
            "def handoff_manifest(exports, unreal_folder):\n"
            "    rows = []\n"
            "    fbx_path = exports[0]\n"
            "    parsed = Path(fbx_path)\n"
            "    unreal_path = unreal_folder.rstrip('/') + '/' + parsed.stem\n"
            "    rows.append({'source_file': str(fbx_path), 'unreal_path': unreal_path})\n"
            "    return tuple(rows)\n"
        )
        self.assertEqual(gaps(source), [])

    def test_optional_slash_contract_rejects_required_slash_and_double_join(self) -> None:
        source = (
            "def handoff_manifest(exports, unreal_folder):\n"
            "    if not unreal_folder.endswith('/'):\n"
            "        raise ValueError('slash required')\n"
            "    return unreal_folder + '/' + exports[0]\n"
        )
        findings = gaps(source)
        self.assertTrue(any("requires a trailing slash" in item for item in findings))
        self.assertTrue(any("without removing" in item for item in findings))

    def test_rejects_raw_list_manifest_and_unfiltered_input_mapping(self) -> None:
        path = str(Path("pipeline/handoff.py").resolve())
        plan = {"chunks": [{
            "path": path, "owner": "handoff_manifest",
            "requirements": [{"text": text} for text in (
                "Return a tuple of new dictionaries with exactly source_file, "
                "unreal_path and other keys, not fbx_path",
                "Use unreal_folder/stem joined by one slash",
            )],
        }]}
        source = (
            "def handoff_manifest(exports, unreal_folder):\n"
            "    return [dict(row, unreal_path=unreal_folder + '/' + "
            "row['fbx_path']) for row in exports]\n"
        )
        findings = _virtual_asset_path_gaps(plan, {path: ast.parse(source)})
        self.assertTrue(any("list expression" in item for item in findings))
        self.assertTrue(any("exact output keys" in item for item in findings))
        self.assertTrue(any("raw fbx_path" in item for item in findings))


if __name__ == "__main__":
    unittest.main()
