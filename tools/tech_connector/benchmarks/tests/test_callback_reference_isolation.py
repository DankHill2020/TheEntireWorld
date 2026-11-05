"""Behavioral checks for stateful callback proof isolation."""
import ast
import unittest
from tech_connector.services.executable_reference_service import normalize_reference_assertions

class CallbackIsolationTests(unittest.TestCase):
    def test_closure_fixture_runs_only_once(self):
        source = '''events = []
callback = lambda: events.append('called')
callbacks = [callback]
alias = callbacks
result = target(alias)
self.assertEqual(result, 1)
self.assertEqual(events, ['called'])'''
        tree = ast.parse(source)
        self.assertEqual(normalize_reference_assertions(tree, {'target':'run_callbacks'}), 0)
        def target(callbacks):
            for callback in callbacks:
                callback()
            return len(callbacks)
        exec(compile(ast.fix_missing_locations(tree), '<fixture>', 'exec'), {'target':target,'self':self})

    def test_mock_and_inline_lambda_are_not_differentially_replayed(self):
        for body in ("result = target([Mock(return_value=3)])", "result = target([lambda: 3])"):
            tree=ast.parse(body+'\nself.assertEqual(result, [3])')
            self.assertEqual(normalize_reference_assertions(tree, {'target':'run_callbacks'}),0)
            self.assertNotIn('_tc_reference_value',ast.unparse(tree))

    def test_fresh_reference_preflight_rejects_wrong_expected_value(self):
        from tech_connector.services.single_body_proof_service import scaffold_test_body
        from tech_connector.services.reference_fixture_preflight_service import reference_fixture_preflight
        reference = 'def run_callbacks(callbacks):\n    return [callback() for callback in callbacks]\n'
        files = [('task.py', '', 'def run_callbacks(callbacks):\n    raise RuntimeError("candidate must not run")\n')]
        body = "events = []\ncallback = lambda: events.append('x') or len(events)\nresult = target([callback])\nself.assertEqual(result, [1])\nself.assertEqual(events, ['x'])"
        source = scaffold_test_body(body, module='task', owner='run_callbacks', test_name='test_callbacks', reference_source=reference, raw_body=True)
        self.assertEqual(reference_fixture_preflight(source, files), [])
        wrong = source.replace('self.assertEqual(result, [1])', 'self.assertEqual(result, [999])')
        self.assertTrue(reference_fixture_preflight(wrong, files))

    def test_plain_data_still_uses_independent_reference(self):
        tree=ast.parse('result = target([1,2])\nself.assertEqual(result, 3)')
        normalize_reference_assertions(tree, {'target':'sum_values'})
        self.assertIn('_tc_reference_value',ast.unparse(tree))

if __name__ == '__main__': unittest.main()
