import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from tech_connector.benchmarks.code_agent.blinding import (
    blind_candidate_id,
    build_blind_packet,
    paired_recovery_summary,
    write_blind_artifacts,
)
from tech_connector.benchmarks.code_agent.cli import build_parser
from tech_connector.benchmarks.code_agent.models import BenchmarkReport
from tech_connector.benchmarks.code_agent.reporting import aggregate_runs, write_report


def _record(lane: str, score: float, passed: int) -> dict:
    return {
        "case_id": "case-a",
        "agent": "tech_connector",
        "model": "local",
        "repetition": 1,
        "evaluation_lane": lane,
        "status": "preview_ok",
        "eligible": True,
        "wall_seconds": 1.0,
        "input_tokens": 10,
        "output_tokens": 5,
        "tool_calls": 1,
        "command_calls": 1,
        "score": {
            "total_points": score,
            "assertions_passed": passed,
            "assertions_total": 2,
            "changed_files": ["owner.py"],
            "out_of_scope_files": [],
            "quality_issues": [],
            "lines_added": 1,
            "lines_removed": 1,
        },
    }


class BlindCodeAgentComparisonTests(unittest.TestCase):
    def test_candidate_identifier_is_stable_and_opaque(self):
        first = blind_candidate_id(
            "secret",
            case_id="case-a",
            agent="tech_connector",
            model="local-model",
            repetition=1,
            lane="first_pass",
        )
        second = blind_candidate_id(
            "secret",
            case_id="case-a",
            agent="tech_connector",
            model="local-model",
            repetition=1,
            lane="first_pass",
        )
        self.assertEqual(first, second)
        self.assertNotIn("tech", first)
        self.assertNotIn("local", first)

    def test_judge_packet_contains_patch_but_no_identity(self):
        packet = build_blind_packet(
            candidate_id="candidate_123",
            case_id="case-a",
            category="general",
            allowed_paths=("owner.py",),
            before={"owner.py": "def value():\n    return 1\n"},
            after={"owner.py": "def value():\n    return 2\n"},
            lane="first_pass",
        )
        self.assertIn("return 2", packet["patch"])
        self.assertNotIn("agent", packet)
        self.assertNotIn("model", packet)

    def test_recovery_summary_pairs_fresh_lanes(self):
        summary = paired_recovery_summary(
            [_record("first_pass", 70.0, 1), _record("standard", 100.0, 2)]
        )[0]
        self.assertEqual(1, summary["paired_attempts"])
        self.assertEqual(1, summary["recovered_after_first_pass_failure"])
        self.assertEqual(1.0, summary["recovery_rate"])
        self.assertEqual(30.0, summary["mean_score_uplift"])

    def test_private_identity_map_is_separate_from_public_results(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            metadata = write_blind_artifacts(
                root,
                packets=[{"candidate_id": "candidate_a", "patch": "diff"}],
                results=[{"candidate_id": "candidate_a", "completed": True}],
                private_mapping=[
                    {
                        "candidate_id": "candidate_a",
                        "agent": "codex",
                        "model": "gpt",
                    }
                ],
                secret="secret",
            )
            public = json.loads(Path(metadata["public_results"]).read_text())
            private = json.loads(Path(metadata["private_mapping"]).read_text())
            self.assertNotIn("codex", json.dumps(public))
            self.assertIn("codex", json.dumps(private))

    def test_parser_exposes_paired_blind_lane(self):
        args = build_parser().parse_args(
            ["--evaluation-lane", "both", "--blind", "--blind-seed", "stable"]
        )
        self.assertEqual("both", args.evaluation_lane)
        self.assertTrue(args.blind)
        self.assertEqual("stable", args.blind_seed)

    def test_report_renders_lane_and_recovery_metrics(self):
        runs = [_record("first_pass", 70.0, 1), _record("standard", 100.0, 2)]
        report = BenchmarkReport(
            benchmark_version="test",
            started_at="start",
            finished_at="finish",
            environment={},
            runs=runs,
            summary=aggregate_runs(runs),
            paired_recovery=paired_recovery_summary(runs),
            blind_evaluation={"protocol": "candidate_blind_v1"},
        )
        with TemporaryDirectory() as directory:
            _json_path, markdown_path = write_report(report, Path(directory))
            markdown = markdown_path.read_text(encoding="utf-8")
        self.assertIn("candidate_blind_v1", markdown)
        self.assertIn("first_pass", markdown)
        self.assertIn("Recovery", markdown)


if __name__ == "__main__":
    unittest.main()
