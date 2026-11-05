import ast
import unittest
from tech_connector.services.project_edit_agent_part_02 import _format_generated_long_statements

class NegatedGeneratorFormatTests(unittest.TestCase):
    def test_long_negated_all_wraps_without_changing_semantics(self):
        source="def validate(sizes):\n    if not all(((isinstance(size, int) and not isinstance(size, bool)) and size > 0 for size in sizes)):\n        raise ValueError('invalid')\n    return True\n"
        result=_format_generated_long_statements(source)
        self.assertEqual(ast.dump(ast.parse(source)),ast.dump(ast.parse(result)))
        self.assertLessEqual(max(map(len,result.splitlines())),100)
        namespace={}
        exec(result,namespace)
        self.assertTrue(namespace['validate']([1,2]))
        with self.assertRaises(ValueError): namespace['validate']([True])
