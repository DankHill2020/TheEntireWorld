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

    def test_bounded_attempt_state_machine_gets_count_transition_invariants(self):
        prompt = _compact_local_class_repair_stage(_stage(
            "Implement Tracker(max_attempts, base_delay, max_delay); "
            "record_failure(key) increments per-key attempts and remaining(key) "
            "reports available attempts."
        )).user_prompt

        self.assertIn("reads must use a non-inserting lookup", prompt)
        self.assertIn("reject when current >= max_attempts before mutation", prompt)
        self.assertIn("attempt - 1 exponent starts at zero", prompt)
        self.assertIn("Falsey hashable keys use normal membership", prompt)

    def test_ttl_lru_state_machine_keeps_expiry_and_recency_separate(self):
        prepared = _compact_local_class_repair_stage(_stage(
            "Implement a TTL cache that evicts the least-recently-used live "
            "entry. A successful get refreshes recency but not the TTL timestamp."
        ))
        prompt = prepared.user_prompt

        self.assertIn("mapping from key to (value, insertion_timestamp)", prompt)
        self.assertIn("moves the key to the most-recent end", prompt)
        self.assertIn("without changing its timestamp", prompt)
        self.assertIn("stored None remain distinguishable from a miss", prompt)
        self.assertIn("threading.RLock exactly once", prompt)
        self.assertIn("which already removes the entry", prompt)
        self.assertIn("move-to-end operation directly", prompt)
        self.assertIn("while len(items) exceeds capacity", prompt)
        self.assertIn("never deletes the returned key again", prompt)
        self.assertIn("get runs entirely inside the shared lock", prompt)
        self.assertIn("now - timestamp >= ttl", prompt)
        self.assertIn("snapshot of mapping items", prompt)
        self.assertIn("injected clock parameter", prompt)
        self.assertIn("never replace it with a direct time.monotonic call", prompt)
        self.assertIn("if capacity < 1: raise ValueError", prompt)
        self.assertIn("never accept, clamp, or normalize", prompt)
        self.assertIn("Every get control-flow path", prompt)
        self.assertIn("never use `result or default`", prompt)
        self.assertIn("rather than hiding it in a nested helper", prompt)
        self.assertIn("Live length calls the injected clock", prompt)


if __name__ == "__main__":
    unittest.main()
