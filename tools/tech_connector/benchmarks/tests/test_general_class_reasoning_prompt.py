import unittest

from tech_connector.services.project_edit_agent_service import ProjectEditPromptStage
from tech_connector.services.project_edit_workflow_runner_attempt_validate import (
    _compact_local_class_repair_stage,
)


def _stage(objective: str) -> ProjectEditPromptStage:
    return ProjectEditPromptStage(
        key="class_set_repair",
        label="Repair class",
        system_prompt="Return source.",
        user_prompt="large planning context",
        metadata={
            "symbols": ["UnfamiliarState"],
            "full_objective": objective,
            "owner_source": (
                "class UnfamiliarState:\n"
                "    def __init__(self):\n"
                "        self.items = []\n"
                "    def update(self, value):\n"
                "        self.items.append(value)\n"
            ),
            "all_validation_errors": [
                "[owner:UnfamiliarState] [repair-scope:class] shared state mismatch"
            ],
            "repair_attempt": 1,
        },
    )


class GeneralClassReasoningPromptTests(unittest.TestCase):
    def test_unfamiliar_domains_receive_the_same_invariant_method(self):
        prompts = [
            _compact_local_class_repair_stage(_stage(objective)).user_prompt
            for objective in (
                "Implement a satellite packet reconciler.",
                "Implement a theatre seat reservation ledger.",
            )
        ]

        for prompt in prompts:
            self.assertIn("derive a compact invariant ledger", prompt)
            self.assertIn("initializer, writer methods, reader methods", prompt)
            self.assertIn("preserve state on rejection", prompt)
            self.assertIn("Treat None separately from other falsey values", prompt)

    def test_prompt_contains_no_fixture_specific_solution_recipe(self):
        prompt = _compact_local_class_repair_stage(
            _stage("Track sequence values with a capacity and since(cursor).")
        ).user_prompt

        for fixture_recipe in (
            "Bounded journal invariant",
            "next-ID counter",
            "deepcopy(payload)",
            "since compares stored IDs",
        ):
            self.assertNotIn(fixture_recipe, prompt)


if __name__ == "__main__":
    unittest.main()
