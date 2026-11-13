"""Paraphrase and grounding checks for natural-language pipeline requests."""

from time import perf_counter
import unittest

from tech_connector.services.prompt.pipeline_language_intent_service import (
    compile_pipeline_language_intent,
    has_pipeline_artifact_language,
    looks_like_pipeline_language_candidate,
)


TARGET = "maya_tools.Rigging.create_rig.create_rig_from_mapping"


def _target_symbol():
    return {
        "name": "create_rig_from_mapping",
        "function_path": TARGET,
        "qualified_name": TARGET,
        "kind": "function",
        "usage_patterns": [{"title": "Human IK UI workflow"}],
    }


class PipelineLanguageIntentServiceTest(unittest.TestCase):
    def test_artifact_detection_tolerates_bounded_typing_noise(self):
        families = {
            "pipeline": ("pipeline", "pipline", "piepline", "pipleine", "pipelne"),
            "workflow": ("workflow", "workfow", "wrokflow", "workflo", "workflwo"),
        }
        for canonical, variants in families.items():
            for variant in variants:
                with self.subTest(canonical=canonical, variant=variant):
                    self.assertTrue(
                        has_pipeline_artifact_language(
                            f'Please build a {variant} named "Example" with context.'
                        )
                    )

    def test_context_intent_is_tense_and_word_order_independent(self):
        relation_phrases = (
            "add context",
            "added context",
            "adding context",
            "include its project usage",
            "included with its dependencies",
            "including the prerequisites",
            "bring in the upstream steps",
            "pull in the normal setup",
        )
        templates = (
            "Build a pipeline for @{target} and {relation}.",
            "With {relation}, make @{target} into a workflow.",
            "I need {relation} in a graph using @{target}.",
        )

        for relation in relation_phrases:
            for template in templates:
                prompt = template.format(target=TARGET, relation=relation)
                with self.subTest(relation=relation, template=template):
                    intent = compile_pipeline_language_intent(
                        prompt,
                        symbols=[_target_symbol()],
                    )
                    self.assertEqual("indexed_usage", intent.context_policy)
                    self.assertTrue(intent.ready_to_compose)

    def test_creation_paraphrases_share_one_grounded_contract(self):
        prompts = (
            f'@{TARGET}, create a pipeline with context named "Test Pipe".',
            f'Please build me a workflow called "Test Pipe" for @{TARGET} and add its use case.',
            f'I want a pipeline named "Test Pipe" using @{TARGET}, including the usual context.',
            f'Can you compose a graph around @{TARGET} with its project dependencies? Call it "Test Pipe".',
            f'Put together a node graph for @{TARGET}; include how it is used and name it "Test Pipe".',
            f'Turn this into a pipeline with the normal setup pattern: @{TARGET}. Name it "Test Pipe".',
            f'Give me a workflow for @{TARGET}, with prerequisites, titled "Test Pipe".',
            f'Wire up @{TARGET} with what normally feeds it and save the pipeline as "Test Pipe".',
            f'Assemble a recipe called "Test Pipe" from @{TARGET} and its upstream steps.',
            f'Set up @{TARGET} as a pipeline, Add From Context, named "Test Pipe".',
            f'Create "Test Pipe" as a workflow using @{TARGET} the same way the UI does.',
            f'Build @{TARGET} into a pipeline and include the real project usage; call this pipeline "Test Pipe".',
            f'I want to create a pipeline from @{TARGET} with added context, and name that "Test Pipe".',
            f'Use @{TARGET} and its context; title that workflow "Test Pipe".',
            f'Please make the graph around @{TARGET} with its normal context; the pipeline name: "Test Pipe".',
            f'Compose @{TARGET} with its normal setup under the name "Test Pipe".',
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                intent = compile_pipeline_language_intent(prompt, symbols=[_target_symbol()])
                self.assertEqual("create", intent.action)
                self.assertEqual("indexed_usage", intent.context_policy)
                self.assertEqual("Test Pipe", intent.requested_name)
                self.assertTrue(intent.ready_to_compose)
                self.assertEqual(TARGET, intent.grounded_targets[0]["function_path"])

    def test_nonstandard_wording_can_use_bounded_semantic_interpretation(self):
        calls = []

        def resolver(prompt, evidence):
            calls.append((prompt, evidence))
            return {
                "action": "create",
                "target_references": [TARGET],
                "context_policy": "indexed_usage",
                "requested_name": "Semantic Pipe",
                "confidence": 0.92,
            }

        intent = compile_pipeline_language_intent(
            f'Could @{TARGET} become the pipeline version with its surrounding pieces?',
            symbols=[_target_symbol()],
            semantic_resolver=resolver,
        )

        self.assertEqual(1, len(calls))
        self.assertEqual("semantic", intent.source)
        self.assertEqual("create", intent.action)
        self.assertTrue(intent.ready_to_compose)

    def test_semantic_interpreter_cannot_invent_callable(self):
        invented = "maya_tools.fake.destroy_everything"

        def resolver(_prompt, _evidence):
            return {
                "action": "create",
                "target_references": [invented],
                "context_policy": "indexed_usage",
            }

        intent = compile_pipeline_language_intent(
            f'Could @{TARGET} become the pipeline version?',
            symbols=[_target_symbol()],
            semantic_resolver=resolver,
        )

        self.assertEqual((TARGET,), intent.target_references)
        self.assertNotIn(invented, intent.canonical_prompt())

    def test_unknown_and_duplicate_targets_are_not_silently_selected(self):
        unknown = compile_pipeline_language_intent(
            "Create a pipeline with context for @pkg.missing.",
            symbols=[_target_symbol()],
        )
        self.assertFalse(unknown.ready_to_compose)
        self.assertIn("No indexed callable", unknown.ambiguities[0])

        duplicate = dict(_target_symbol())
        duplicate["file_path"] = "C:/other/create_rig.py"
        ambiguous = compile_pipeline_language_intent(
            f"Create a pipeline with context for @{TARGET}.",
            symbols=[_target_symbol(), duplicate],
        )
        self.assertFalse(ambiguous.ready_to_compose)
        self.assertIn("Multiple indexed callables", ambiguous.ambiguities[0])

    def test_read_only_questions_do_not_become_graph_mutations(self):
        prompts = (
            "Where is the pipeline code?",
            "Explain this function's context.",
            "What does the workflow do?",
            f"Find references to @{TARGET} in the project.",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                intent = compile_pipeline_language_intent(prompt, symbols=[_target_symbol()])
                self.assertFalse(intent.ready_to_compose)

    def test_deterministic_path_does_not_call_semantic_model_and_is_fast(self):
        calls = []

        def resolver(*args):
            calls.append(args)
            raise AssertionError("grounded common wording must not invoke a model")

        prompt = f'Create a pipeline with context using @{TARGET} named "Fast".'
        started = perf_counter()
        for _index in range(250):
            intent = compile_pipeline_language_intent(
                prompt,
                symbols=[_target_symbol()],
                semantic_resolver=resolver,
            )
            self.assertTrue(intent.ready_to_compose)
        elapsed = perf_counter() - started

        self.assertFalse(calls)
        self.assertLess(elapsed, 1.0)

    def test_candidate_gate_accepts_reference_plus_implicit_graph_language(self):
        self.assertTrue(
            looks_like_pipeline_language_candidate(
                f"Could @{TARGET} become the pipeline version with its surrounding pieces?"
            )
        )


if __name__ == "__main__":
    unittest.main()
