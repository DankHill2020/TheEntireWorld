"""Check that throughput includes unsuccessful local coding attempts."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from tech_connector.benchmarks.code_agent.cli import build_parser
from tech_connector.benchmarks.code_agent.reporting import aggregate_runs
from tech_connector.services.project_edit_tool_loop_service import (
    _explicit_numeric_requirement_gaps,
    _explicit_id_projection_gaps,
    _explicit_sequence_requirement_gaps,
    _explicit_unreal_path_requirement_gaps,
    _normalize_test_owner_imports,
    try_focused_edit,
)


def _run(status, seconds, passed, *, quality_issues=None):
    return {
        "agent": "tech_connector",
        "model": "local-test",
        "status": status,
        "eligible": status == "preview_ok",
        "wall_seconds": seconds,
        "score": {
            "total_points": 100 if status == "preview_ok" else 95,
            "assertions_passed": passed,
            "assertions_total": 2,
            "changed_files": ["owner.py"],
            "out_of_scope_files": [],
            "quality_issues": quality_issues or [],
            "lines_added": 2,
            "lines_removed": 1,
        },
    }


class CompletionMetricsTests(unittest.TestCase):
    def test_failed_attempts_count_in_rate_and_time(self):
        runs = [
            _run("preview_ok", 30, 2),
            _run("repair_analysis_failed", 90, 2),
            _run("preview_ok", 60, 1),
            _run("preview_ok", 60, 2, quality_issues=["vague docstring"]),
        ]
        row = aggregate_runs(runs)[0]
        self.assertEqual(row["attempts"], 4)
        self.assertEqual(row["completed_attempts"], 1)
        self.assertEqual(row["completion_rate"], 0.25)
        self.assertEqual(row["completed_tasks_per_hour"], 15.0)
        self.assertEqual(row["failure_categories"]["repair_ownership"], 1)
        self.assertEqual(row["failure_categories"]["execution"], 1)
        self.assertEqual(row["failure_categories"]["quality"], 1)

    def test_comparison_parser_exposes_cold_and_repeated_modes(self):
        args = build_parser().parse_args([
            "--agent", "both",
            "--repeat", "3",
            "--comparison-grade",
            "--cold-model",
            "--raw-reasoning",
        ])
        self.assertTrue(args.comparison_grade)
        self.assertTrue(args.cold_model)
        self.assertTrue(args.raw_reasoning)
        self.assertEqual(args.repeat, 3)

    def test_fast_preview_rejects_missing_inclusive_frame_and_bool_rules(self):
        changes = [{
            "action": "replace_symbol", "path": "motionbuilder_tools/take_interval.py",
            "new_content": "def count(start, end):\n    return end - start\n",
        }]
        gaps = _explicit_numeric_requirement_gaps(
            "Return inclusive frames; reject bool bounds", changes,
        )
        self.assertEqual(len(gaps), 2)
        changes[0]["new_content"] = (
            "def count(start, end):\n"
            "    if isinstance(start, bool) or isinstance(end, bool):\n"
            "        raise ValueError('bool')\n"
            "    return end - start + 1\n"
        )
        self.assertEqual(_explicit_numeric_requirement_gaps(
            "Return inclusive frames; reject bool bounds", changes,
        ), [])
        self.assertEqual(len(_explicit_numeric_requirement_gaps(
            "Reject boolean order values", [{
                "action": "replace_symbol",
                "path": "tech_connector/services/stage_order.py",
                "new_content": (
                    "def order(stages):\n"
                    "    if not all(isinstance(s['order'], int) for s in stages):\n"
                    "        raise ValueError('order')\n"
                    "    return stages\n"
                ),
            }],
        )), 1)

    def test_fast_preview_rejects_missing_parent_and_casefold_rules(self):
        changes = [{
            "action": "replace_symbol", "path": "blender_tools/export_roots.py",
            "new_content": "def names(items):\n    return [item.name for item in items]\n",
        }]
        gaps = _explicit_sequence_requirement_gaps(
            "Export selected root objects with no parent", changes,
        )
        self.assertTrue(any("parent" in gap for gap in gaps))
        changes[0]["new_content"] = (
            "def names(items):\n"
            "    return [item.name for item in items if item.parent is None]\n"
        )
        self.assertFalse(any("parent" in gap for gap in
            _explicit_sequence_requirement_gaps(
                "Export selected root objects with no parent", changes,
            )))
        changes[0]["new_content"] = (
            "def names(items):\n"
            "    return [item.name for item in items if item.enabled]\n"
        )
        gaps = _explicit_sequence_requirement_gaps(
            "Deduplicate enabled names case-insensitively", changes,
        )
        self.assertTrue(any("case-insensitive" in gap for gap in gaps))

    def test_only_unambiguous_approved_test_owner_import_is_normalized(self):
        changes = [
            {
                "action": "create", "path": "maya_tools/test_joint_names.py",
                "new_content": (
                    "from maya_tools import short_joint_name as owner\n"
                    "from maya_tools import unrelated\n"
                ),
            },
            {
                "action": "replace_symbol", "path": "maya_tools/joint_names.py",
                "new_content": "def short_joint_name(name):\n    return name\n",
            },
        ]
        repaired = _normalize_test_owner_imports(
            changes, "maya_tools.joint_names", ["short_joint_name"],
        )
        self.assertEqual(repaired, 1)
        self.assertIn(
            "from maya_tools.joint_names import short_joint_name as owner",
            changes[0]["new_content"],
        )
        self.assertIn("from maya_tools import unrelated", changes[0]["new_content"])
        self.assertEqual(changes[1]["new_content"],
                         "def short_joint_name(name):\n    return name\n")

    def test_first_seen_order_rejects_list_of_set(self):
        changes = [{
            "action": "replace_symbol", "path": "substance_painter_tools/channels.py",
            "new_content": (
                "def names(items):\n"
                "    seen = set()\n"
                "    for item in items:\n"
                "        if item.enabled: seen.add(item.name)\n"
                "    return list(seen)\n"
            ),
        }]
        gaps = _explicit_sequence_requirement_gaps(
            "Return each enabled name once in first-seen order", changes,
        )
        self.assertTrue(any("list(seen_set)" in gap for gap in gaps))

    def test_requested_ids_must_be_projected_from_sorted_records(self):
        prompt = "Return stage IDs sorted by order. Each stage is a mapping."
        changes = [{
            "action": "replace_symbol", "path": "tech_connector/services/order.py",
            "new_content": (
                "def ids(stages):\n"
                "    return sorted(stages, key=lambda s: s['order'])\n"
            ),
        }]
        self.assertEqual(len(_explicit_id_projection_gaps(prompt, changes)), 1)
        changes[0]["new_content"] = (
            "def ids(stages):\n"
            "    return [s['id'] for s in sorted(stages, key=lambda s: s['order'])]\n"
        )
        self.assertEqual(_explicit_id_projection_gaps(prompt, changes), [])

    def test_unreal_prefix_guard_catches_slash_removed_before_check(self):
        changes = [{
            "action": "replace_symbol", "path": "unreal_tools/import_destination.py",
            "new_content": (
                "def destination(folder, name):\n"
                "    folder = folder.strip('/')\n"
                "    if folder.startswith('/Game/'):\n"
                "        folder = folder[6:]\n"
                "    return '/Game/' + folder + '/' + name\n"
            ),
        }]
        prompt = "Avoid duplicate /Game in import destination"
        self.assertEqual(len(_explicit_unreal_path_requirement_gaps(
            prompt, changes,
        )), 1)
        changes[0]["new_content"] = (
            "def destination(folder, name):\n"
            "    if folder.startswith('/Game/'):\n"
            "        folder = folder[6:]\n"
            "    folder = folder.strip('/')\n"
            "    return '/Game/' + folder + '/' + name\n"
        )
        self.assertEqual(_explicit_unreal_path_requirement_gaps(
            prompt, changes,
        ), [])

    def test_repeated_rejected_candidate_falls_back_without_third_model_call(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            owner = root / "sample" / "owner.py"
            owner.parent.mkdir()
            owner.write_text("def compute(value):\n    return value\n", encoding="utf-8")
            response = {
                "action": "propose_changes",
                "changes": [{
                    "action": "replace_symbol", "path": "sample/owner.py",
                    "target_symbol": "compute",
                    "new_content": "def compute(value: int) -> int:\n    return value + 1\n",
                }],
            }
            import json
            workflow = SimpleNamespace(
                root=root, dry_run=True,
                approved_plan_id="approved", approval_id="approved",
                manifest=[{"path": "sample/owner.py", "is_test": False}],
                user_prompt="Increment the value", selected_model="ollama:local-test",
                timeout=20, settings={"experimental_focused_tool_loop": True},
                timings=[], implementation_plan={}, status_callback=None,
                focused_tool_loop_diagnostics=[],
            )
            route = SimpleNamespace(model="local-test", provider="ollama")
            with patch(
                "tech_connector.services.project_edit_tool_loop_service.generate_llm_response",
                return_value=json.dumps(response),
            ) as model, patch(
                "tech_connector.services.project_edit_tool_loop_service.preview_project_edit_agent_response",
                return_value=SimpleNamespace(ok=False, errors=["same failure"]),
            ) as preview, patch(
                "tech_connector.services.project_edit_tool_loop_service.current_model_provider_route",
                return_value=None,
            ), patch(
                "tech_connector.services.project_edit_tool_loop_service.resolve_llm_provider_route",
                return_value=route,
            ):
                self.assertIsNone(try_focused_edit(workflow))
            self.assertEqual(model.call_count, 2)
            self.assertEqual(preview.call_count, 1)
            self.assertTrue(all(
                call.kwargs["provider_route"] is route for call in model.call_args_list
            ))
            self.assertIn("stalled_repeated_candidate",
                          workflow.focused_tool_loop_diagnostics)


if __name__ == "__main__":
    unittest.main()
