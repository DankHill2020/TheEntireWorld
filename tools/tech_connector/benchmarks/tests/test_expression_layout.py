import ast
import unittest
from tech_connector.services.preview_presentation_service import equivalent_preview_presentation


class ExpressionLayoutTests(unittest.TestCase):
    def test_nested_parenthesized_generator_and_elif_keep_behavior(self):
        source = '''def collect(values, frame_range):
    if frame_range is None:
        return ()
    elif not isinstance(frame_range, tuple) or len(frame_range) != 2 or not all(type(item) is int for item in frame_range):
        raise ValueError('range')
    return tuple((payload for time, payload in values if frame_range[0] < time <= frame_range[1] and payload is not None))
'''
        formatted, notes = equivalent_preview_presentation([('module.py', '', source)])
        result = formatted[0][2]
        self.assertTrue(notes)
        self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(result)))
        self.assertLessEqual(max(map(len, result.splitlines())), 100)
        before, after = {}, {}
        exec(source, before); exec(result, after)
        for rows, span in [([(1, False), (2, 'item')], (0, 2)), ([], None), ([], (2, 0))]:
            self.assertEqual(before['collect'](rows, span), after['collect'](rows, span))
        with self.assertRaises(ValueError):
            after['collect']([], (False, 3))

    def test_string_data_and_comment_are_not_reflowed(self):
        source = 'def probe():\n    return ' + repr('data ' * 45) + ' # exact comment\n'
        files, _ = equivalent_preview_presentation([('module.py', '', source)])
        self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(files[0][2])))
        self.assertIn('# exact comment', files[0][2])
