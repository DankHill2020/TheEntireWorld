"""Keep generated selection filters readable without changing their behavior."""

import ast
import unittest

from tech_connector.services.project_edit_agent_part_02 import (
    _format_generated_long_statements,
    format_project_edit_generated_python,
)


class LongSetComprehensionConditionFormatTests(unittest.TestCase):
    def test_wraps_long_selection_filter_without_changing_ast(self):
        source = '''def collect(takes, selected_names):
    chosen = []
    for take in takes:
        if selected_names is not None and str(take['name']).strip().casefold() not in {n.strip().casefold() for n in selected_names}:
            continue
        chosen.append(take)
    return chosen
'''
        formatted = _format_generated_long_statements(source)
        self.assertLessEqual(max(map(len, formatted.splitlines())), 100)
        self.assertEqual(
            ast.dump(ast.parse(source), include_attributes=False),
            ast.dump(ast.parse(formatted), include_attributes=False),
        )
        namespace = {}
        exec(formatted, namespace)
        self.assertEqual(
            namespace["collect"](
                [{"name": "Walk"}, {"name": "Run"}], [" walk "]
            ),
            [{"name": "Walk"}],
        )
        generated, fixes = format_project_edit_generated_python(
            [("mobu_pipeline/takes.py", "", source)]
        )
        self.assertTrue(fixes)
        self.assertLessEqual(
            max(map(len, generated[0][2].splitlines())), 100
        )

    def test_leaves_complex_comprehension_untouched(self):
        source = '''if enabled and value not in {item for item in items if item.is_valid() and item.is_selected()}:
    pass
'''
        self.assertEqual(_format_generated_long_statements(source), source)


if __name__ == "__main__":
    unittest.main()
