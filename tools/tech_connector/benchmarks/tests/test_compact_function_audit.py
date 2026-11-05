"""Function audits retain the request and failing test without candidate answers."""
import json
import unittest
from tech_connector.services.project_edit_workflow_part_07 import _build_ephemeral_harness_audit_stage


class CompactFunctionAuditTests(unittest.TestCase):
    def test_failing_method_is_scoped_and_candidate_algorithm_is_hidden(self):
        files = [('game/provider.py','','def step(value):\n    return value + 999\n'),
                 ('game/consumer.py','','from game.provider import step\ndef run(value):\n    return step(value)\n')]
        source = ('import unittest\nclass Proof(unittest.TestCase):\n'
                  '    def test_bad(self):\n        self.assertEqual(1,2)\n'
                  '    def test_good(self):\n        self.assertEqual(1,1)\n')
        rows = [{'test_name':name,'requirement_text':'Forward the helper result'}
                for name in ('test_bad','test_good')]
        stage = _build_ephemeral_harness_audit_stage(behavior_rows=rows,generated_files=files,
            harness_source=source,known_issues=['test_bad: incorrect expected value'],
            request_prompt='Forward the helper result without recalculating it.')
        data = json.loads(stage.user_prompt)
        self.assertEqual(data['original_request'],'Forward the helper result without recalculating it.')
        self.assertEqual([row['test_name'] for row in data['bound_requirements']],['test_bad'])
        self.assertNotIn('def test_good',data['harness'])
        self.assertNotIn('999',stage.user_prompt)
        self.assertNotIn('QThread',stage.user_prompt)
        self.assertTrue(stage.metadata['compact_function_audit'])


if __name__ == '__main__':
    unittest.main()
