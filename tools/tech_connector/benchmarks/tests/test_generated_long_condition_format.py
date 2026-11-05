"""Generated nested validation stays readable without a model repair pass."""

import ast
import unittest

from tech_connector.services.project_edit_agent_part_02 import (
    format_project_edit_generated_python,
)


class GeneratedLongConditionFormatTests(unittest.TestCase):
    def test_nested_condition_and_exception_message_are_wrapped(self) -> None:
        source = (
            "def validate(asset_type, frame_range):\n"
            "    if asset_type == 'static_mesh' and frame_range is not None or "
            "(asset_type == 'skeletal_mesh' and (not isinstance(frame_range, tuple) "
            "or len(frame_range) != 2 or not all(isinstance(x, int) "
            "for x in frame_range) or frame_range[1] < frame_range[0])):\n"
            "        raise ValueError('frame_range must be None for static meshes, "
            "or a two-integer tuple with end >= start for skeletal meshes')\n"
        )
        records, _ = format_project_edit_generated_python([
            ("pipeline/validate.py", "", source)
        ])
        formatted = records[0][2]
        self.assertEqual(ast.dump(ast.parse(source), include_attributes=False),
                         ast.dump(ast.parse(formatted), include_attributes=False))
        self.assertLessEqual(max(map(len, formatted.splitlines())), 100)

    def test_nested_elif_condition_is_wrapped(self) -> None:
        source = (
            "def validate(asset_type, frame_range):\n"
            "    if asset_type == 'static_mesh':\n"
            "        return None\n"
            "    elif asset_type == 'skeletal_mesh' and (not isinstance(frame_range, "
            "tuple) or len(frame_range) != 2 or not all(isinstance(x, int) "
            "for x in frame_range) or frame_range[1] < frame_range[0]):\n"
            "        raise ValueError('invalid')\n"
        )
        records, _ = format_project_edit_generated_python([
            ("pipeline/validate.py", "", source)
        ])
        formatted = records[0][2]
        self.assertEqual(ast.dump(ast.parse(source), include_attributes=False),
                         ast.dump(ast.parse(formatted), include_attributes=False))
        self.assertLessEqual(max(map(len, formatted.splitlines())), 100)

    def test_tuple_of_dict_list_comprehension_is_wrapped(self) -> None:
        source = (
            "def handoff_manifest(exports, unreal_folder):\n"
            "    return tuple([{'source_dcc': row['source_dcc'].lower(), "
            "'source_file': row['fbx_path'], 'asset_type': row['asset_type'], "
            "'frame_range': row.get('frame_range'), 'unreal_path': "
            "unreal_folder.rstrip('/') + '/' + row['fbx_path']} "
            "for row in exports])\n"
        )
        records, _ = format_project_edit_generated_python([("pipeline/handoff.py", "", source)])
        formatted = records[0][2]
        self.assertEqual(ast.dump(ast.parse(source), include_attributes=False),
                         ast.dump(ast.parse(formatted), include_attributes=False))
        self.assertLessEqual(max(map(len, formatted.splitlines())), 100)


if __name__ == "__main__":
    unittest.main()
