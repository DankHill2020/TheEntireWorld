"""Scaffolding owns syntax and bindings, never expected answers."""
import json
import ast
import unittest
from tech_connector.services.single_body_proof_service import scaffold_test_body, prune_unused_test_bindings
from tech_connector.services.project_edit_workflow_runner_attempt_prepare import _single_behavior_repair_system_prompt
from tech_connector.services.project_edit_workflow_part_06 import (
    _ephemeral_harness_behavior_contract_errors,
    _merge_ephemeral_harness_sources,
    _bind_disposable_module_aliases,
    _repair_unapproved_ephemeral_rejections,
)
from tech_connector.services.project_edit_workflow_part_07 import _ensure_ephemeral_behavior_bindings


class SingleBodyProofTests(unittest.TestCase):
    def test_unused_bindings_keep_owner_calls_and_failing_assertions(self):
        raw = ('import unittest\nfrom unittest.mock import patch\n'
               'class Proof(unittest.TestCase):\n'
               '    def test_probe(self):\n'
               '        with patch("builtins.print") as unused_mock:\n'
               '            result = probe()\n'
               '        self.assertEqual(1, 2)\n')
        tree = ast.parse(raw)
        prune_unused_test_bindings(tree, {'probe'})
        calls = []
        namespace = {'probe':lambda: calls.append('executed')}
        exec(compile(tree,'<proof>','exec'),namespace)
        result = unittest.TestResult(); namespace['Proof']('test_probe').run(result)
        self.assertEqual(calls,['executed'])
        self.assertEqual(len(result.failures),1)
        self.assertNotIn('as unused_mock',ast.unparse(tree))
        self.assertNotIn('result =',ast.unparse(tree))

    def test_split_validation_rejection_is_not_deleted(self):
        source = ('import unittest\nfrom game.replay import simulate_hits\n'
                  '__TECH_CONNECTOR_BEHAVIOR_BINDINGS__ = {"test_empty": ["R1"]}\n'
                  'class TestReplay(unittest.TestCase):\n'
                  '    def test_empty(self):\n'
                  '        with self.assertRaises(ValueError):\n'
                  '            simulate_hits(-1, [])\n')
        owner = [{'callable_name':'simulate_hits'}]
        rows = [{'behavior_id':'R1','operation':'Validate initial health even for no hits',
                 'production_owners':owner},
                {'behavior_id':'R2','operation':'Validate malformed pairs with ValueError',
                 'production_owners':owner,'polarity':'rejection'}]
        repaired, notes = _repair_unapproved_ephemeral_rejections(source,rows)
        self.assertEqual(repaired,source)
        self.assertFalse(notes)

    def test_audited_method_can_use_verified_public_spelling(self):
        source = scaffold_test_body(json.dumps({'body':'self.assertEqual(target(-3),3)'}),
                                    module='builtins',owner='abs',test_name='test_exact')
        tree = ast.parse(source)
        method = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef))
        method.body = ast.parse('self.assertEqual(abs(-3),3)').body
        _bind_disposable_module_aliases(tree)
        namespace = {}; exec(compile(tree,'<proof>','exec'),namespace)
        result = unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        self.assertTrue(result.wasSuccessful(), result.errors)

    def test_callable_form_rejection_recognizes_verified_alias(self):
        files = [('game/task.py','','def probe(value):\n    raise ValueError("bad")\n')]
        row = {'behavior_id':'R1_B01','requirement_id':'R1','test_name':'test_exact',
               'requirement_text':'Reject invalid input with ValueError',
               'operation':'Reject invalid input with ValueError','polarity':'rejection',
               'production_owners':[{'path':'game/task.py','symbol':'probe','callable_name':'probe'}],
               'owner_execution':{'callable_name':'probe','symbol':'probe','class_name':''}}
        for body in ['self.assertRaises(ValueError, target, -1)',
                     'self.assertRaisesRegex(ValueError, "bad", target, -1)']:
            source = scaffold_test_body(json.dumps({'body':body}), module='game.task',
                                        owner='probe',test_name='test_exact')
            source = _ensure_ephemeral_behavior_bindings(source,['R1_B01'],['test_exact'])
            errors = _ephemeral_harness_behavior_contract_errors(
                source,[row],generated_files=files,request_prompt=row['requirement_text'])
            self.assertFalse(any('does not execute' in error for error in errors),errors)

    def test_alias_still_proves_the_exact_production_owner(self):
        source = scaffold_test_body(json.dumps({'body':'self.assertEqual(target(3),3)'}),
                                    module='game.task',owner='probe',test_name='test_exact')
        source = _ensure_ephemeral_behavior_bindings(source,['R1_B01'],['test_exact'])
        row = {'behavior_id':'R1_B01','requirement_id':'R1','test_name':'test_exact',
               'requirement_text':'Return the input value','operation':'Return the input value',
               'production_owners':[{'path':'game/task.py','symbol':'probe','callable_name':'probe'}],
               'owner_execution':{'callable_name':'probe','symbol':'probe','class_name':''}}
        errors = _ephemeral_harness_behavior_contract_errors(
            source,[row],generated_files=[('game/task.py','','def probe(value):\n    return value\n')],
            request_prompt='Return the input value')
        self.assertFalse(any('does not execute' in error for error in errors), errors)
        binding = next(node.names[0].asname for node in ast.parse(source).body
                       if isinstance(node, ast.ImportFrom) and node.module == 'game.task')
        for changed in [source.replace('from game.task import', 'from unrelated import'),
                        source.replace('class GeneratedProof', binding + ' = lambda value: value\nclass GeneratedProof')]:
            errors = _ephemeral_harness_behavior_contract_errors(
                changed,[row],generated_files=[('game/task.py','','def probe(value):\n    return value\n')],
                request_prompt='Return the input value')
            self.assertTrue(any('does not execute' in error for error in errors),errors)

    def test_rescue_retains_the_json_body_protocol(self):
        original = 'Return JSON only: {"body":"Python statements"}.'
        self.assertEqual(_single_behavior_repair_system_prompt(original,3),original)

    def execute(self,body):
        source = scaffold_test_body(json.dumps({'body':body}),module='builtins',owner='abs',test_name='test_exact')
        namespace = {}; exec(source,namespace)
        result = unittest.TestResult(); namespace['GeneratedProof']('test_exact').run(result)
        return source,result

    def test_exact_name_and_target_binding_execute(self):
        source,result = self.execute('self.assertEqual(target(-3),3)')
        self.assertTrue(result.wasSuccessful())
        self.assertIn('def test_exact(self)',source)

    def test_actual_owner_spelling_is_also_a_verified_binding(self):
        source,result = self.execute('self.assertEqual(abs(-3),3)')
        self.assertTrue(result.wasSuccessful())
        self.assertIn('from builtins import abs',source)

    def test_wrong_model_expected_value_still_fails(self):
        source,result = self.execute('self.assertEqual(target(-3),4)')
        self.assertEqual(len(result.failures),1)
        self.assertIn('(-3), 4',source)

    def test_merged_capsules_keep_distinct_owner_bindings(self):
        sources = [scaffold_test_body(json.dumps({'body': body}), module='builtins',
                                     owner=owner, test_name=name)
                   for owner, name, body in [
                       ('abs', 'test_abs', 'self.assertEqual(target(-3), 3)'),
                       ('len', 'test_len', 'self.assertEqual(target([1, 2]), 2)')]]
        namespace = {}; exec(_merge_ephemeral_harness_sources(sources), namespace)
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(namespace['GeneratedProof']).run(result)
        self.assertEqual(result.testsRun, 2)
        self.assertTrue(result.wasSuccessful(), (result.errors, result.failures))

    def test_helpers_are_imported_only_when_used(self):
        source,result = self.execute('self.assertEqual(call(target(-3)),call(3))')
        self.assertTrue(result.wasSuccessful())
        self.assertIn('from unittest.mock import call',source)
        self.assertNotIn('patch',source)

    def test_invalid_model_source_remains_rejected(self):
        for raw in ('not json',json.dumps({'body':None})):
            self.assertEqual(scaffold_test_body(raw,module='builtins',owner='abs',test_name='test_exact'),raw)

    def test_invalid_body_reports_python_syntax_instead_of_another_json_protocol(self):
        source = scaffold_test_body(json.dumps({'body':'if ('}),module='builtins',owner='abs',test_name='test_exact')
        self.assertIn('def test_exact(self)',source)
        with self.assertRaises(SyntaxError):
            ast.parse(source)
        self.assertNotIn('"body"',source)


if __name__ == '__main__': unittest.main()
