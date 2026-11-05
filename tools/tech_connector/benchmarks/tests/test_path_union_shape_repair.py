"""Approved union and tuple findings receive bounded source repairs."""

import ast
import unittest
from pathlib import Path

from tech_connector.services.project_edit_workflow_part_04 import (
    _repair_path_union_shape_contracts,
)


class PathUnionShapeRepairTests(unittest.TestCase):
    def test_repairs_direct_type_mismatches_and_list_result(self) -> None:
        path = str(Path("pipeline/handoff.py").resolve())
        source = (
            '"""Handoff."""\n'
            "from __future__ import annotations\n"
            "def handoff_manifest(rows):\n"
            "    fbx_path = rows[0]\n"
            "    result = []\n"
            "    if not fbx_path.endswith('.FBX'):\n"
            "        raise ValueError('bad suffix')\n"
            "    result.append(fbx_path.stem)\n"
            "    return result\n"
        )
        errors = [
            f"{path}:handoff_manifest: `fbx_path` accepts str or Path but uses a "
            "Path-only attribute directly; preserve the raw value and normalize "
            "a separate pathlib.Path value before accessing it.",
            f"{path}:handoff_manifest: `fbx_path` accepts str or Path but calls "
            "str-only endswith directly; use a validated string or pathlib.Path(...).suffix.",
            f"{path}:handoff_manifest: request requires a tuple but the owner returns "
            "a list variable directly.",
        ]
        repaired, notes = _repair_path_union_shape_contracts(
            [(path, "", source)], errors
        )
        self.assertTrue(notes)
        text = repaired[0][2]
        ast.parse(text)
        compile(text, path, "exec")
        self.assertTrue(text.index("from __future__ import annotations") <
                        text.index("import pathlib"))
        self.assertIn("pathlib.Path(fbx_path).stem", text)
        self.assertIn("str(fbx_path).lower().endswith('.fbx')", text)
        self.assertIn("return tuple(result)", text)

    def test_repairs_virtual_path_join_and_duplicate_guard(self) -> None:
        path = str(Path("pipeline/handoff.py").resolve())
        source = (
            "import pathlib\n"
            "def handoff_manifest(unreal_folder, stem, seen):\n"
            "    unreal_path = pathlib.Path(unreal_folder) / stem\n"
            "    if unreal_path.exists() and stem.lower() in seen:\n"
            "        raise ValueError('duplicate')\n"
            "    return str(unreal_path)\n"
        )
        errors = [
            f"{path}:handoff_manifest: `unreal_folder` /Game is a virtual asset "
            "path; validate segments and join with '/', not host filesystem Path.",
            f"{path}:handoff_manifest: virtual asset mapping must not call filesystem "
            "exists(); detect duplicate names in memory.",
        ]
        repaired, notes = _repair_path_union_shape_contracts(
            [(path, "", source)], errors
        )
        self.assertTrue(notes)
        text = repaired[0][2]
        self.assertIn("unreal_folder.rstrip('/') + '/' + stem", text)
        self.assertNotIn("exists()", text)
        ast.parse(text)

    def test_optional_trailing_slash_is_normalized(self) -> None:
        path = str(Path("pipeline/handoff.py").resolve())
        source = (
            "def handoff_manifest(unreal_folder, stem):\n"
            "    if not unreal_folder.endswith('/'):\n"
            "        raise ValueError('slash required')\n"
            "    return unreal_folder + '/' + stem\n"
        )
        errors = [
            f"{path}:handoff_manifest: `unreal_folder` incorrectly requires a "
            "trailing slash; both /Game and one optional trailing slash are approved.",
            f"{path}:handoff_manifest: `unreal_folder` joined with '/' without "
            "removing its optional trailing slash.",
        ]
        repaired, _ = _repair_path_union_shape_contracts(
            [(path, "", source)], errors
        )
        text = repaired[0][2]
        self.assertNotIn("slash required", text)
        self.assertIn("unreal_folder.rstrip('/') + '/' + stem", text)

    def test_direct_list_comprehension_becomes_tuple(self) -> None:
        path = str(Path("pipeline/handoff.py").resolve())
        source = "def handoff_manifest(rows):\n    return [row for row in rows]\n"
        errors = [
            f"{path}:handoff_manifest: request requires a tuple but the "
            "owner returns a list expression directly."
        ]
        repaired, notes = _repair_path_union_shape_contracts([(path, "", source)], errors)
        self.assertTrue(notes)
        self.assertIn("return tuple([row for row in rows])", repaired[0][2])


if __name__ == "__main__":
    unittest.main()
