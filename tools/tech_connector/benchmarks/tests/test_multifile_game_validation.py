"""Prevent cross-requirement false positives without weakening real filters."""
import ast
from pathlib import Path
import unittest

from tech_connector.services.implementation_plan_declaration_validation_service import (
    validate_approved_declaration_contracts,
)
from tech_connector.services.record_contract_service import compile_record_contract
from tech_connector.services.proof_collaborator_service import local_collaborator_bindings, module_function_proof_interface
from tech_connector.benchmarks.code_agent.multifile_game_cases import multifile_game_cases
from tech_connector.services.project_edit_workflow_part_06 import (
    _is_simple_module_function_proof, _ephemeral_harness_behavior_contract_errors,
    _expanded_ephemeral_behavior_rows,
    _bind_disposable_module_aliases,
)
from tech_connector.services.project_edit_agent_part_03 import _imported_call_api_contracts


class MultiFileGameValidationTests(unittest.TestCase):
    def test_proof_interface_keeps_api_without_leaking_candidate_algorithm(self):
        source = 'from typing import Iterable\nLIMIT = 10\ndef transform(values: Iterable[int]) -> list[int]:\n    """A misleading candidate summary."""\n    return [value + 999 for value in values]\n'
        interface = module_function_proof_interface(source)
        self.assertIn('LIMIT = 10',interface)
        self.assertIn('def transform(values: Iterable[int]) -> list[int]',interface)
        self.assertNotIn('999',interface)
        self.assertNotIn('misleading',interface)

    def test_dotted_import_retains_root_binding(self):
        for source in [
            'import unittest.mock\nimport unittest\nunittest.main()\n',
            'import unittest\nimport unittest.mock\nunittest.main()\n',
            'import unittest.mock as mocks\nmocks.patch("os.getcwd")\n',
        ]:
            invalid, unresolved = _imported_call_api_contracts(
                ast.parse(source),current_module='test_example',candidate_module_trees={})
            self.assertFalse(invalid,invalid)
            self.assertFalse(unresolved,unresolved)

    def test_mock_call_fixture_binding_is_completed_without_changing_logic(self):
        source = ('from __future__ import annotations\nfrom unittest.mock import patch\n'
                  'def probe():\n    return call(3)\n')
        tree = ast.parse(source)
        _bind_disposable_module_aliases(tree)
        namespace = {}; exec(compile(tree,'<proof>','exec'),namespace)
        from unittest.mock import call
        self.assertEqual(namespace['probe'](),call(3))

    def test_collaborator_bindings_follow_import_lookup_and_aliases(self):
        files = [('game/ops.py','','def step(state,value):\n    return value\n'),
                 ('game/run.py','','from game.ops import step as apply\ndef run(state,value):\n    return apply(state,value)\n')]
        binding = local_collaborator_bindings('game/run.py','run',files)
        self.assertEqual(binding[0]['binding'],'game.run.apply')
        self.assertEqual(binding[0]['signature'],'step(state, value)')
        files[1] = ('game/run.py','','def run(state,value):\n    from game.ops import step\n    return step(state,value)\n')
        self.assertEqual(local_collaborator_bindings('game/run.py','run',files)[0]['binding'],'game.ops.step')
        files[1] = ('game/run.py','','from missing import step\ndef run(state,value):\n    return step(state,value)\n')
        self.assertEqual(local_collaborator_bindings('game/run.py','run',files),[])

    def test_module_function_is_not_a_constructible_class_owner(self):
        for symbol, source, expected_class in [
            ('probe','def probe(value):\n    return value\n',''),
            ('Probe','class Probe:\n    def run(self):\n        return 1\n','Probe'),
        ]:
            plan = {'requirements':[{'id':'R1','text':'Return the input value'}],
                    'behavior_contracts':[{'behavior_id':'R1_B01','requirement_id':'R1',
                      'production_owners':[{'path':'game/task.py','symbol':symbol,'callable_name':symbol}],
                      'operation':'Return the input value','expected_observations':['Returned value equals input'],
                      'execution_steps':[]}]}
            rows = _expanded_ephemeral_behavior_rows(plan,generated_files=[('game/task.py','',source)])
            self.assertEqual(rows[0]['owner_execution']['class_name'],expected_class)
            self.assertEqual(rows[0]['owner_execution']['must_construct_real_owner'],bool(expected_class))

    def validate(self, requirements):
        path = str(Path('game/replay.py').resolve())
        source = 'def replay(rows):\n    results = []\n    for row in rows:\n        results.append(row)\n    return tuple(results)\n'
        errors = []
        validate_approved_declaration_contracts(
            {'chunks': [{'path': path, 'owner': 'replay', 'declaration_contract': {},
                         'requirements': requirements}]},
            {path: ast.parse(source)}, errors, {})
        return errors

    def test_validation_in_other_requirement_is_not_a_filter(self):
        errors = self.validate([
            {'text': 'Return a tuple of health after every hit'},
            {'text': 'Validate initial health even for no hits'},
            {'text': 'Reject invalid damage with ValueError'},
        ])
        self.assertFalse(errors, errors)

    def test_validation_in_other_sentence_is_not_a_filter(self):
        errors = self.validate([{'text': 'Return a tuple for every hit. Reject invalid damage.'}])
        self.assertFalse(errors, errors)

    def test_real_selective_return_still_rejects_unfiltered_loop(self):
        errors = self.validate([{'text': 'Return records for active assets'}])
        self.assertTrue(any('eligibility predicate' in error for error in errors), errors)

    def test_new_cases_cannot_use_record_compiler(self):
        for case in multifile_game_cases():
            for relative, source in case.seed_files.items():
                root = str(Path('compiler_exclusion').resolve())
                actual, notes = compile_record_contract(
                    source, case.prompt, str(Path(root) / relative), root)
                self.assertEqual(actual, source)
                self.assertFalse(notes)

    def test_small_cross_module_functions_use_compact_model_proof(self):
        for case in multifile_game_cases():
            files = [(path, '', source) for path, source in case.seed_files.items()
                     if not path.endswith('__init__.py')]
            self.assertTrue(_is_simple_module_function_proof(files))
        self.assertFalse(_is_simple_module_function_proof([
            ('game/task.py', '', 'import bpy\ndef run():\n    return 0\n')]))

    def test_split_validation_clause_can_use_its_stated_exception(self):
        source = ("__TECH_CONNECTOR_BEHAVIOR_BINDINGS__={'test_health':['R1_B01']}\n"
                  'import unittest\nfrom game.combat import apply_hit\n'
                  'class Proof(unittest.TestCase):\n def test_health(self):\n'
                  '  with self.assertRaises(ValueError): apply_hit(True,0)\n')
        row = {'behavior_id':'R1_B01', 'test_name':'test_health',
               'requirement_text':'Validate initial health even for no hits',
               'operation':'Validate initial health',
               'owner_execution':{'callable_name':'apply_hit'}}
        files = [('game/combat.py','','def apply_hit(h,d):\n raise ValueError()\n')]
        errors = _ephemeral_harness_behavior_contract_errors(
            source,[row],generated_files=files,
            request_prompt='Validate initial health. Validate malformed pairs with ValueError.')
        self.assertFalse(any('invents assertRaises' in error for error in errors), errors)
        row['requirement_text'] = 'Return health after every hit'
        errors = _ephemeral_harness_behavior_contract_errors(
            source,[row],generated_files=files,
            request_prompt='Return health after every hit. Validate malformed pairs with ValueError.')
        self.assertTrue(any('invents assertRaises' in error for error in errors), errors)


if __name__ == '__main__':
    unittest.main()
