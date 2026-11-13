"""Shared language-understanding checks across request categories."""

import unittest
from unittest.mock import patch

from tech_connector.services.prompt.prompt_intent_service import understand_prompt_request
from tech_connector.services.prompt.request_language_contract_service import (
    compile_request_language_contract,
)


class RequestLanguageContractServiceTest(unittest.TestCase):
    def test_every_major_request_kind_gets_a_typed_outcome(self):
        cases = (
            ("Where is create_rig.py?", "locate", "project_search"),
            ("Review the current module for problems", "inspect", "project_search"),
            ("Explain how this function works", "explain", "chat"),
            ("Create a helper function in rig.py", "generate", "target_discovery"),
            ("Fix the broken import in rig.py", "modify", "target_discovery"),
            ("Run the Maya export", "execute", "dcc_execute"),
            ("Verify the project configuration", "validate", "project_search"),
            ("Compare the Maya and Blender adapters", "compare", "project_search"),
            ("Plan an approach for the new UI", "plan", "chat"),
            ("Build a reusable pipeline from @pkg.rig.create", "compose", "pipeline_graph"),
        )
        for prompt, action, route in cases:
            with self.subTest(prompt=prompt):
                contract = compile_request_language_contract(prompt)
                self.assertEqual(action, contract.action)
                self.assertEqual(route, contract.route_hint)
                self.assertGreaterEqual(contract.confidence, 0.78)

    def test_casual_unclear_wording_uses_bounded_semantic_contract(self):
        def resolver(_prompt, evidence):
            self.assertIn("deterministic_baseline", evidence)
            return {
                "normalized_goal": "Locate the function that creates the HIK mapping.",
                "action": "locate",
                "route_hint": "project_search",
                "artifact": "function",
                "object_kind": "function",
                "confidence": 0.91,
            }

        contract = compile_request_language_contract(
            "What about the thing that makes the HIK mapping?",
            semantic_resolver=resolver,
        )

        self.assertEqual("semantic", contract.source)
        self.assertEqual("locate", contract.action)
        self.assertEqual("project_search", contract.route_hint)

    def test_model_cannot_replace_explicit_references(self):
        def resolver(_prompt, _evidence):
            return {
                "action": "modify",
                "route_hint": "target_discovery",
                "target_references": ["invented.py"],
                "confidence": 0.95,
            }

        contract = compile_request_language_contract(
            "Could you deal with @pkg.real_function?",
            semantic_resolver=resolver,
        )

        self.assertEqual(("pkg.real_function",), contract.target_references)

    def test_prompt_understanding_consumes_shared_semantic_contract(self):
        semantic = {
            "normalized_goal": "Locate the HIK mapping creator.",
            "action": "locate",
            "route_hint": "project_search",
            "artifact": "function",
            "object_kind": "function",
            "confidence": 0.93,
        }
        with patch(
            "tech_connector.services.prompt.request_language_contract_service.resolve_request_language_semantics",
            return_value=semantic,
        ), patch(
            "tech_connector.services.prompt.prompt_intent_service._model_understanding",
            side_effect=AssertionError("the legacy long semantic pass should not run"),
        ):
            understanding = understand_prompt_request(
                "What about the thing that makes the HIK mapping?"
            )

        self.assertEqual("project_search", understanding.primary_route)
        self.assertEqual("locate", understanding.primary_action)
        self.assertEqual("semantic", understanding.source)

    def test_read_only_and_mutating_language_stay_distinct(self):
        explain = compile_request_language_contract("Explain the current rig.py implementation")
        fix = compile_request_language_contract("Fix the current rig.py implementation")

        self.assertTrue(explain.read_only_requested)
        self.assertFalse(explain.mutation_requested)
        self.assertTrue(fix.mutation_requested)
        self.assertFalse(fix.read_only_requested)

    def test_semantic_pass_cannot_escalate_explicit_read_only_request(self):
        def resolver(_prompt, _evidence):
            return {
                "action": "modify",
                "route_hint": "target_discovery",
                "mutation_requested": True,
                "live_execution_requested": True,
                "confidence": 0.95,
            }

        contract = compile_request_language_contract(
            "Explain this please",
            semantic_resolver=resolver,
        )

        self.assertTrue(contract.read_only_requested)
        self.assertFalse(contract.mutation_requested)
        self.assertFalse(contract.live_execution_requested)


if __name__ == "__main__":
    unittest.main()
