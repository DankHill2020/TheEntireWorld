import unittest

from tech_connector.services.project_edit_workflow_runner_attempt_finalize import (
    _bounded_repair_model_sequence,
    _repair_candidate_rank,
    _repair_portfolio_enabled,
    _retained_repair_alternatives,
    _select_repair_candidate,
)
from tech_connector.services.project_edit_workflow_runner_attempt_synthesize import (
    _promote_retained_repair_alternative,
)


class RepairCandidatePortfolioTests(unittest.TestCase):
    def test_first_pass_sequence_keeps_exactly_one_candidate(self):
        self.assertEqual(
            ["local-code"],
            _bounded_repair_model_sequence(
                ["local-code", "strong-code"], one_shot=True
            ),
        )

    def test_single_local_model_is_not_repeated_without_a_strategy_change(self):
        self.assertEqual(
            ["local-code"],
            _bounded_repair_model_sequence(
                ["local-code", "local-code"], one_shot=False
            ),
        )

    def test_only_complex_production_behavior_uses_portfolio(self):
        base = dict(
            behavior_contract_count=6,
            model_count=2,
            mechanical=False,
            verification=False,
            harness=False,
            annotation_only=False,
            documentation_only=False,
        )
        self.assertTrue(_repair_portfolio_enabled(**base))
        for override in (
            {"behavior_contract_count": 3},
            {"model_count": 1},
            {"mechanical": True},
            {"verification": True},
            {"harness": True},
            {"annotation_only": True},
            {"documentation_only": True},
        ):
            with self.subTest(override=override):
                self.assertFalse(_repair_portfolio_enabled(**{**base, **override}))

    def test_remaining_owner_failures_outrank_clause_telemetry(self):
        candidates = [
            {
                "name": "more-complete-plan",
                "owned_errors": ["wrong return"],
                "all_errors": ["wrong return"],
                "missing_clause_ids": [],
                "symbol_attempt": 1,
            },
            {
                "name": "stronger-code",
                "owned_errors": [],
                "all_errors": [],
                "missing_clause_ids": ["R4"],
                "symbol_attempt": 2,
            },
        ]
        self.assertEqual("stronger-code", _select_repair_candidate(candidates)["name"])

    def test_stable_tie_break_prefers_earlier_candidate(self):
        first = {
            "name": "first",
            "owned_errors": [],
            "all_errors": [],
            "missing_clause_ids": [],
            "symbol_attempt": 1,
        }
        second = {**first, "name": "second", "symbol_attempt": 2}
        self.assertLess(_repair_candidate_rank(first), _repair_candidate_rank(second))
        self.assertEqual("first", _select_repair_candidate([second, first])["name"])

    def test_retained_alternatives_follow_next_best_proof_order(self):
        selected = {
            "name": "selected",
            "owned_errors": [],
            "all_errors": [],
            "missing_clause_ids": [],
            "symbol_attempt": 1,
        }
        weaker = {
            **selected,
            "name": "weaker",
            "files": [("worker.py", "", "stale")],
            "owned_errors": ["wrong return"],
            "symbol_attempt": 3,
        }
        runner_up = {**selected, "name": "runner-up", "symbol_attempt": 2}
        self.assertEqual(
            ["runner-up", "weaker"],
            [
                candidate["name"]
                for candidate in _retained_repair_alternatives(
                    [weaker, selected, runner_up], selected
                )
            ],
        )
        self.assertNotIn(
            "files",
            _retained_repair_alternatives([weaker, selected], selected)[0],
        )

    def test_runtime_fallback_skips_invalid_candidate_and_splices_next(self):
        files = [
            (
                "worker.py",
                "",
                "def transform(value: int) -> int:\n    return value + 1\n",
            )
        ]
        alternatives = [
            {"replacement": "not python", "symbol_attempt": 2},
            {
                "replacement": (
                    "def transform(value: int) -> int:\n"
                    "    return value * 2\n"
                ),
                "symbol_attempt": 3,
            },
        ]
        updated, promoted = _promote_retained_repair_alternative(
            files,
            path="worker.py",
            symbol="transform",
            alternatives=alternatives,
        )
        self.assertEqual(3, promoted["symbol_attempt"])
        self.assertIn("return value * 2", updated[0][2])
        self.assertEqual([], alternatives)


if __name__ == "__main__":
    unittest.main()
