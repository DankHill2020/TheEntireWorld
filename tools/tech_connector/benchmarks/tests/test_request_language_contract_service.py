"""Shared language-understanding checks across request categories."""

import unittest
from unittest.mock import Mock, patch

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

    def test_keyword_heuristics_never_bypass_semantic_interpretation(self):
        seen = []

        def resolver(_prompt, evidence):
            seen.append(evidence)
            return {
                "normalized_goal": "Explain the prior outcome.",
                "action": "explain",
                "read_only_requested": True,
                "confidence": 0.94,
            }

        # Cross the heuristic categories that previously short-circuited the
        # model. The assertion is about orchestration, not any fixed sentence.
        prompt_families = (
            ("fix", "that result"),
            ("build", "the same workflow"),
            ("run", "it again"),
            ("find", "the one we discussed"),
            ("review", "what just happened"),
        )
        contracts = [
            compile_request_language_contract(
                f"Please {verb} {subject}",
                semantic_resolver=resolver,
                conversation_context={"previous_assistant_message": "A prior operation completed."},
            )
            for verb, subject in prompt_families
        ]

        self.assertTrue(all(contract.source == "semantic" for contract in contracts))
        self.assertTrue(all(contract.action == "explain" for contract in contracts))
        self.assertEqual(len(prompt_families), len(seen))
        self.assertTrue(all("conversation_context" in evidence for evidence in seen))

    def test_conversation_context_reaches_prompt_understanding(self):
        with patch(
            "tech_connector.services.prompt.request_language_contract_service.resolve_request_language_semantics"
        ) as resolver:
            resolver.return_value = {
                "normalized_goal": "Explain the previous pipeline failure.",
                "action": "explain",
                "read_only_requested": True,
                "confidence": 0.92,
            }
            understand_prompt_request(
                "Why didn't that work?",
                context={
                    "conversation_turn_context": {
                        "previous_assistant_message": "The pipeline run failed."
                    },
                    "operation_memory": {"selected_workflow": "Test_Pipe"},
                },
            )

        evidence = resolver.call_args.args[1]
        semantic_context = evidence["conversation_context"]
        self.assertEqual(
            "The pipeline run failed.",
            semantic_context["previous_turn"]["previous_assistant_message"],
        )
        self.assertEqual("Test_Pipe", semantic_context["operation"]["selected_workflow"])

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

    def test_structurally_complete_reference_does_not_queue_semantic_model(self):
        resolver = Mock(
            side_effect=AssertionError("explicit grounded syntax should stay deterministic")
        )
        contract = compile_request_language_contract(
            'Build a pipline from @pkg.tools.publish with context named "Daily Build".',
            semantic_resolver=resolver,
        )

        resolver.assert_not_called()
        self.assertEqual("deterministic", contract.source)
        self.assertEqual(("pkg.tools.publish",), contract.target_references)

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
