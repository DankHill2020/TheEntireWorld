import ast
import unittest
from tech_connector.services.source_syntax_diagnostic_service import syntax_repair_diagnostic

class SyntaxDiagnosticTests(unittest.TestCase):
    def test_location_and_literal_are_preserved(self):
        source = "def example():\n    return 'unterminated\n"
        try:
            ast.parse(source)
        except SyntaxError as error:
            feedback = syntax_repair_diagnostic(error)
        self.assertIn('line 2, column', feedback)
        self.assertIn("return 'unterminated", feedback)
        self.assertIn('Preserve the requested string value', feedback)
        self.assertIn('^', feedback)

    def test_long_source_excerpt_is_bounded(self):
        error = SyntaxError('bad input', ('model.py', 1, 500, 'x' * 10000))
        self.assertLess(len(syntax_repair_diagnostic(error)), 600)
