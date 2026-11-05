"""Fixture budgets stop requests without promoting incomplete proofs."""
import unittest
from types import SimpleNamespace
from tech_connector.services.fixture_query_budget_service import FixtureQueryBudget,consume_fixture_query

class FixtureQueryBudgetTests(unittest.TestCase):
    def test_hard_limit_cannot_be_exceeded(self):
        budget=FixtureQueryBudget(2)
        self.assertTrue(budget.consume());self.assertTrue(budget.consume())
        self.assertFalse(budget.consume());self.assertFalse(budget.consume())
        self.assertEqual(2,budget.used)
    def test_request_budget_is_shared_and_reports_unverified_once(self):
        messages=[]
        workflow=SimpleNamespace(settings={},timings=[],status_callback=messages.append,runtime_behavior_rows=[{'production_owners':[{'path':'a.py','callable_name':'a'}]},{'production_owners':[{'path':'b.py','callable_name':'b'}]}])
        first=SimpleNamespace(metadata={'fixture_probe_proofs':{'test_a':{}}})
        second=SimpleNamespace(metadata={'fixture_probe_proofs':{'test_b':{}}})
        self.assertTrue(all(consume_fixture_query(workflow,first if i%2 else second) for i in range(6)))
        self.assertFalse(consume_fixture_query(workflow,first))
        self.assertFalse(consume_fixture_query(workflow,second))
        self.assertEqual(1,len(messages));self.assertIn('unverified',messages[0])
        self.assertEqual(1,len(workflow.timings));self.assertTrue(workflow.timings[0]['model_call_skipped'])
    def test_non_fixture_generation_keeps_existing_policy(self):
        workflow=SimpleNamespace()
        self.assertTrue(consume_fixture_query(workflow,SimpleNamespace(metadata={})))
        self.assertFalse(hasattr(workflow,'_fixture_probe_query_budget'))


class FixtureFirstPassBudgetTests(unittest.TestCase):
    def test_default_budget_can_cover_planned_batches_before_repairs(self):
        workflow=SimpleNamespace(settings={},timings=[],runtime_behavior_rows=[],pending_harness_batches=[[] for _ in range(7)])
        stage=SimpleNamespace(metadata={'fixture_probe_proofs':{'test':{}}})
        self.assertTrue(all(consume_fixture_query(workflow,stage) for _ in range(10)))
        self.assertFalse(consume_fixture_query(workflow,stage))
        self.assertEqual(workflow.timings[0]['required_first_pass_batches'],8)
        self.assertTrue(workflow.timings[0]['coverage_possible_with_budget'])

    def test_explicit_lower_limit_is_not_extended(self):
        workflow=SimpleNamespace(settings={'fixture_probe_call_budget':2},timings=[],runtime_behavior_rows=[],pending_harness_batches=[[] for _ in range(7)])
        stage=SimpleNamespace(metadata={'fixture_probe_proofs':{'test':{}}})
        self.assertTrue(consume_fixture_query(workflow,stage));self.assertTrue(consume_fixture_query(workflow,stage))
        self.assertFalse(consume_fixture_query(workflow,stage))
        self.assertFalse(workflow.timings[0]['coverage_possible_with_budget'])
