"""Presentation failures must not force behavior-changing repairs."""
import ast
import unittest
from pathlib import Path
from tech_connector.services.implementation_plan_quality_part_04 import validate_generated_files_against_implementation_plan
from tech_connector.services.project_edit_agent_part_02 import _format_generated_long_statements
from tech_connector.services.project_edit_workflow_runner_attempt_finalize import _presentation_failure_flags
from tech_connector.services.repair_prompt_enforcement_service import _algorithmic_repair_guidance
from tech_connector.services.implementation_plan_quality_part_01 import _observable_actions
from tech_connector.services.project_edit_workflow_part_08 import _disable_local_thinking_for_code_repair


class MultiFilePresentationTests(unittest.TestCase):
    def test_requested_nested_documentation_routes_to_containing_owner(self):
        path = str(Path('sample.py').resolve())
        source = ('def outer(value: int) -> int:\n'
                  '    """Double the supplied value.\n\n:param value: Integer to double.\n:return: Twice the value.\n"""\n'
                  '    def inner(item: int) -> int:\n'
                  '        return item * 2\n'
                  '    return inner(value)\n')
        plan = {'chunks':[{'path':path,'owner':'outer','kind':'function','requirements':[
            {'text':'Add useful :param and :return: docstrings'}]}]}
        errors = validate_generated_files_against_implementation_plan(plan,[(path,'',source)])
        self.assertTrue(any(path + ':outer:' in error and 'nested helper inner' in error for error in errors),errors)
        documented = source.replace('        return item * 2',
            '        """Multiply an integer by two.\n:param item: Integer operand.\n:return: Doubled operand.\n"""\n        return item * 2')
        errors = validate_generated_files_against_implementation_plan(plan,[(path,'',documented)])
        self.assertFalse(any('nested helper inner' in error for error in errors),errors)

    def test_structured_local_proof_does_not_need_reasoning_output(self):
        self.assertTrue(_disable_local_thinking_for_code_repair('qwen3.5:9b','ephemeral_behavior_harness'))
        self.assertFalse(_disable_local_thinking_for_code_repair('qwen3.5:9b','project_edit_plan'))

    def test_planner_boilerplate_does_not_invent_rejection(self):
        actions = _observable_actions('R1', [
            'Implement the approved callable as one atomic operation and return, '
            'preserve, or reject exactly as required by this authoritative clause: '
            'return a tuple of health after every hit'], ['Assert returned health'])
        self.assertEqual([row['kind'] for row in actions], ['return'])
        actions = _observable_actions('R2', [
            'Implement the approved callable as one atomic operation and return, '
            'preserve, or reject exactly as required by this authoritative clause: '
            'Missing graph entries are leaf assets'], ['Assert leaf output'])
        self.assertEqual([row['kind'] for row in actions], ['verified_call'])

    def test_generic_cycles_do_not_inject_batch_sort_algorithm(self):
        text = 'Return dependencies before dependents using depth-first traversal preserving root and dependency order. Reject reachable cycles.'
        self.assertNotIn('ready = sorted', _algorithmic_repair_guidance([text]))
        self.assertIn('ready = sorted', _algorithmic_repair_guidance([
            'Return topological batches of dependencies with cycle rejection.']))

    def test_context_does_not_hide_documentation_only_failure(self):
        errors = ['Requested useful docstrings are too vague: apply_hit needs a concrete summary',
                  'CONTRACT PRECEDENCE: preserve behavior',
                  'APPROVED BEHAVIOR CONTRACTS FOR THIS OWNER: {}']
        self.assertEqual(_presentation_failure_flags(errors), (True, True, True))
        self.assertEqual(_presentation_failure_flags(errors + [
            'Generated Python presentation defects: line exceeds 100 characters']),
            (True, False, True))
        self.assertEqual(_presentation_failure_flags(errors + ['RuntimeError: broken']),
                         (True, False, False))

    def test_negated_boolean_guard_wraps_without_behavior_change(self):
        source = ('def check(health, damage, armor):\n'
                  '    if not ((isinstance(health, int) and not isinstance(health, bool)) and '
                  '(isinstance(damage, int) and not isinstance(damage, bool)) and '
                  '(isinstance(armor, int) and not isinstance(armor, bool))):\n'
                  '        raise ValueError("strict integers required")\n'
                  '    return health\n')
        formatted = _format_generated_long_statements(source)
        self.assertLessEqual(max(map(len,formatted.splitlines())),100)
        self.assertEqual(ast.dump(ast.parse(source)), ast.dump(ast.parse(formatted)))
        namespace = {}; exec(formatted,namespace)
        self.assertEqual(namespace['check'](0,0,0),0)
        with self.assertRaises(ValueError): namespace['check'](True,0,0)


if __name__ == '__main__': unittest.main()
