import ast
import json
import unittest
from pathlib import Path
from tech_connector.services.explicit_numeric_contract_service import explicit_numeric_contract_errors


class ExplicitNumericContractTests(unittest.TestCase):
    clauses = ['Frame may be negative', 'All three inputs must be integers excluding bool',
               'both rates must be positive', 'do not use float arithmetic']

    def check(self, body, clauses=None):
        fn = ast.parse('def convert_frame(frame, source_fps, target_fps):\n' + body).body[0]
        return explicit_numeric_contract_errors(fn, self.clauses if clauses is None else clauses)

    def test_direct_sign_ban_and_float_ratio_are_detected(self):
        findings = self.check('    if frame < 0 or source_fps <= 0:\n        raise ValueError()\n    return frame * target_fps / source_fps\n')
        self.assertEqual(2, len(findings))
        self.assertIn('permitted negative', findings[0])
        self.assertIn('Forbidden floating-point', findings[1])

    def test_scope_and_unrelated_validation_are_preserved(self):
        self.assertEqual([], self.check('    if source_fps <= 0:\n        raise ValueError()\n    return frame * target_fps // source_fps\n'))
        self.assertEqual([], self.check('    if frame < 0:\n        if target_fps <= 0:\n            raise ValueError()\n    return frame\n'))
        self.assertEqual([], self.check('    frame = Fraction(frame)\n    return frame / source_fps\n'))
        self.assertEqual([], self.check('    return frame / source_fps\n', ['Return a float ratio.']))

    def test_calibrated_reference_algorithms_are_not_rejected(self):
        references = json.loads((Path(__file__).with_name('fixtures')/'edge_references_20261103.json').read_text(encoding='utf-8'))
        from tech_connector.benchmarks.code_agent.edge_cases import edge_cases
        for case in edge_cases():
            for function in ast.parse(references[case.case_id]).body:
                if isinstance(function, ast.FunctionDef):
                    with self.subTest(case=case.case_id, owner=function.name):
                        self.assertEqual([], explicit_numeric_contract_errors(function, [case.prompt]))

    def test_reference_exact_number_imports_remain_isolated(self):
        from tech_connector.services.executable_reference_service import parse_reference
        files = [('task.py', '', 'def probe(value):\n    pass\n')]
        source = 'from fractions import Fraction\ndef probe(value):\n    return Fraction(value)\n'
        parsed, errors = parse_reference(source, files, 'probe', ['Return an exact number.'])
        self.assertEqual([], errors)
        self.assertIn('Fraction', parsed)
        _, errors = parse_reference(source.replace('fractions', 'os'), files, 'probe', ['Return an exact number.'])
        self.assertTrue(errors)

    def test_nested_helper_return_does_not_complete_the_owner_algorithm(self):
        findings = self.check('    def validate(value):\n        return value\n    frame=validate(frame)\n    # Algorithm is not implemented.\n', ['Return an integer.'])
        self.assertEqual(1, len(findings))
        self.assertIn('Missing numeric value return', findings[0])
        self.assertEqual([], self.check('    return frame\n', ['Return an integer.']))
