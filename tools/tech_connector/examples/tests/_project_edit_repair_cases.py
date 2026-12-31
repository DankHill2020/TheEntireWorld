from __future__ import annotations

import json

from tech_connector.services.project_edit_agent_service import (
    apply_project_edit_generated_symbol_repair,
    apply_project_edit_syntax_repair,
    build_project_edit_function_repair_contract,
    build_project_edit_function_repair_plan_stage,
    build_project_edit_function_repair_stage,
    build_project_edit_multi_file_candidate,
    build_project_edit_syntax_repair_stage,
    inspect_project_edit_structured_syntax,
    parse_project_edit_function_repair_plan,
    preview_project_edit_agent_response,
    project_edit_has_core_contract_failure,
    project_edit_preview_error_score,
    project_edit_validation_failure_signature,
    resolve_project_edit_failure_symbol,
    resolve_project_edit_standard_library_symbols,
)


class _ScopedRepairChecks:
    """Identify the source of a failure and repair only the responsible callable."""

    def test_disposable_failure_signature_ignores_temp_paths_and_line_numbers(self) -> None:
        first = project_edit_validation_failure_signature([
            "Disposable generated-patch validation failed:\n"
            "  File \"C:/Temp/tech_connector_patch_validation_alpha/pkg/runtime.py\", line 18\n"
            "TypeError: Runtime.__init__() missing 1 required positional argument: 'limit'"
        ])
        second = project_edit_validation_failure_signature([
            "Disposable generated-patch validation failed:\n"
            "  File \"C:/Temp/tech_connector_patch_validation_beta/pkg/runtime.py\", line 27\n"
            "TypeError: Runtime.__init__() missing 1 required positional argument: 'limit'"
        ])

        self.assertEqual(first, second)
        self.assertTrue(first)

    def test_structural_import_failure_does_not_select_a_test_leaf_for_repair(self) -> None:
        generated = [
            ("C:/tmp/pkg/runtime.py", "", "def run():\n    return 1\n"),
            (
                "C:/tmp/tech_connector/examples/tests/test_runtime.py",
                "",
                "def test_run():\n    assert True\n",
            ),
        ]
        target = resolve_project_edit_failure_symbol(
            generated,
            [
                "New import could not be resolved or accounted for: .missing.Config.",
                "ERROR: test_run",
            ],
        )

        self.assertEqual({}, target)

    def test_project_edit_candidate_scoring_prefers_missing_docs_and_tests_over_invalid_code(self) -> None:
        nearly_complete = project_edit_preview_error_score(
            [
                "New public callables need useful docstrings: summarize_validation_failures",
                "Behavior-changing tool work must add or update a focused test file before preview approval.",
            ]
        )
        malformed = project_edit_preview_error_score(
            ["Structured change JSON did not parse: Unterminated string starting at line 8."]
        )

        self.assertLess(nearly_complete, malformed)

    def test_project_edit_core_failure_recognizes_new_symbol_used_as_replace_target(self) -> None:
        prompt = "Add a function named summarize_validation_failures with focused tests."

        self.assertTrue(project_edit_has_core_contract_failure(
            ["Indexed Python symbol was not found: summarize_validation_failures in service.py"],
            prompt,
        ))
        self.assertFalse(project_edit_has_core_contract_failure(
            ["Indexed Python symbol was not found: unrelated_existing_helper in service.py"],
            prompt,
        ))

    def test_project_edit_syntax_subagent_repairs_one_structured_change(self) -> None:
        candidate = json.dumps(
            {
                "changes": [
                    {
                        "action": "modify",
                        "path": "service.py",
                        "target_symbol": "render_report",
                        "original_content": "old source",
                        "new_content": "def summarize(item):\n    return f'{item.get(\"message\")'",
                    }
                ],
                "report": {"changed": [], "reused": [], "verification": [], "remaining_gaps": []},
                "blocked_reason": "",
            }
        )

        issues = inspect_project_edit_structured_syntax(candidate)
        small_stage = build_project_edit_syntax_repair_stage(issues[0], attempt=1)
        standard_stage = build_project_edit_syntax_repair_stage(issues[0], attempt=2)
        repaired = apply_project_edit_syntax_repair(
            candidate,
            change_index=0,
            repair_response=json.dumps(
                {"corrected_source": "def summarize(item):\n    return str(item.get('message'))"}
            ),
        )

        self.assertEqual(1, len(issues))
        self.assertEqual("small", small_stage.coder_preference)
        self.assertEqual("standard", standard_stage.coder_preference)
        self.assertEqual([], inspect_project_edit_structured_syntax(repaired))

    def test_traceback_repair_targets_and_replaces_only_failing_test_method(self) -> None:
        records = [(
            "C:/tmp/tests/test_tool.py",
            "",
            "import unittest\n\nclass ToolTests(unittest.TestCase):\n"
            "    def test_first(self):\n        self.assertTrue(True)\n\n"
            "    def test_second(self):\n        self.assertTrue(False)\n",
        )]
        target = resolve_project_edit_failure_symbol(
            records,
            ["FAIL: test_second (test_tool.ToolTests.test_second)\nAssertionError"],
        )

        repaired, errors = apply_project_edit_generated_symbol_repair(
            records,
            path=target["path"],
            symbol=target["symbol"],
            replacement_response=(
                "def test_second(self):\n"
                "    self.assertTrue(True)\n"
            ),
        )

        self.assertEqual([], errors)
        self.assertEqual("ToolTests.test_second", target["symbol"])
        self.assertIn("def test_first", repaired[0][2])
        self.assertIn("def test_second", repaired[0][2])
        self.assertNotIn("assertTrue(False)", repaired[0][2])

        wrapped_repair, wrapped_errors = apply_project_edit_generated_symbol_repair(
            records,
            path=target["path"],
            symbol=target["symbol"],
            replacement_response=(
                "class ToolTests:\n"
                "    def test_second(self):\n"
                "        self.assertEqual(2, 1 + 1)\n"
            ),
        )
        self.assertEqual([], wrapped_errors)
        self.assertIn("self.assertEqual(2, 1 + 1)", wrapped_repair[0][2])

    def test_function_repair_contract_is_scoped_to_callable_and_owned_requirements(self) -> None:
        records = [(
            "C:/tmp/snapshot.py",
            "",
            "import hashlib\n\n"
            "def compute_diff(before, after, *, detect_renames=True):\n"
            "    return directory_path\n\n"
            "def hash_file(path):\n"
            "    return hashlib.sha256(path.read_bytes()).hexdigest()\n",
        ), (
            "C:/tmp/test_snapshot.py",
            "",
            "def test_compute_diff():\n"
            "    with fixture() as temp_dir:\n"
            "        before = {'old.txt': 'abc'}\n"
            "        after = {'new.txt': 'abc'}\n"
            "        added, removed, modified, renamed = compute_diff(before, after)\n"
            "        assert renamed == {'old.txt': 'new.txt'}\n",
        )]
        target = resolve_project_edit_failure_symbol(
            records,
            [
                'File "C:/tmp/snapshot.py", line 4, in compute_diff\n'
                "NameError: name 'directory_path' is not defined"
            ],
        )

        contract, errors = build_project_edit_function_repair_contract(
            records,
            target=target,
            validation_errors=[
                "NameError: name 'directory_path' is not defined in compute_diff"
            ],
            objective="Compute deterministic Merkle diffs with rename detection.",
            requirements=["deterministic ordering", "rename detection"],
        )
        stage = build_project_edit_function_repair_stage(contract)
        diagnosis_stage = build_project_edit_function_repair_plan_stage(contract)

        self.assertEqual([], errors)
        self.assertEqual("compute_diff", contract["symbol"])
        self.assertIn("detect_renames=True", contract["signature"])
        self.assertEqual(["deterministic ordering", "rename detection"], contract["requirements"])
        self.assertIn("hash_file", contract["sibling_symbols"])
        self.assertIn("directory_path", contract["forbidden_names"])
        self.assertTrue(any("renamed ==" in value for value in contract["callsite_excerpts"]))
        self.assertFalse(any("temp_dir" in value for value in contract["callsite_excerpts"]))
        self.assertIn("Exact required signature", stage.user_prompt)
        self.assertNotIn("return hashlib.sha256", stage.user_prompt)
        self.assertIn("Do not write Python", diagnosis_stage.system_prompt)

    def test_function_repair_micro_plan_requires_algorithm_and_postconditions(self) -> None:
        plan, errors = parse_project_edit_function_repair_plan(json.dumps({
            "root_cause": "The function reads a nonexistent directory_path global.",
            "algorithm_steps": [
                "Build reverse digest indexes from old_snapshot and new_snapshot.",
                "Pair removed and added paths whose digest values match.",
            ],
            "preserve": ["the exact signature"],
            "postconditions": ["renames maps old paths to new paths deterministically"],
        }))
        _invalid, invalid_errors = parse_project_edit_function_repair_plan(json.dumps({
            "root_cause": "",
            "algorithm_steps": [],
            "preserve": [],
            "postconditions": [],
        }))
        _drift, drift_errors = parse_project_edit_function_repair_plan(
            json.dumps({
                "root_cause": "directory_path is undefined",
                "algorithm_steps": ["Add a directory_path parameter to the signature."],
                "preserve": ["return type"],
                "postconditions": ["the call succeeds"],
            }),
            contract={"forbidden_names": ["directory_path"]},
        )
        _shallow, shallow_errors = parse_project_edit_function_repair_plan(
            json.dumps({
                "root_cause": "Rename logic reads an unavailable path.",
                "algorithm_steps": ["Remove directory_path and return four collections."],
                "preserve": ["signature"],
                "postconditions": ["renames is deterministic"],
            }),
            contract={
                "forbidden_names": ["directory_path"],
                "objective": "Detect renamed files between snapshots.",
            },
        )

        self.assertEqual([], errors)
        self.assertIn("digest", " ".join(plan["algorithm_steps"]))
        self.assertGreaterEqual(len(invalid_errors), 3)
        self.assertTrue(any("signature" in error for error in drift_errors))
        self.assertTrue(any("snapshot digest" in error for error in shallow_errors))

    def test_callable_repair_rejects_signature_drift_and_new_undefined_globals(self) -> None:
        records = [(
            "C:/tmp/snapshot.py",
            "",
            "def compute_diff(before, after, *, detect_renames=True):\n"
            "    return []\n\n"
            "def preserved():\n"
            "    return 42\n",
        )]

        _repaired, signature_errors = apply_project_edit_generated_symbol_repair(
            records,
            path=records[0][0],
            symbol="compute_diff",
            replacement_response=(
                "def compute_diff(before, after):\n"
                "    return []\n"
            ),
        )
        _repaired, name_errors = apply_project_edit_generated_symbol_repair(
            records,
            path=records[0][0],
            symbol="compute_diff",
            replacement_response=(
                "def compute_diff(before, after, *, detect_renames=True):\n"
                "    return missing_index.build(before, after)\n"
            ),
        )
        _repaired, no_progress_errors = apply_project_edit_generated_symbol_repair(
            records,
            path=records[0][0],
            symbol="compute_diff",
            replacement_response=(
                "def compute_diff(before, after, *, detect_renames=True):\n"
                "    return directory_path\n"
            ),
            forbidden_names=["directory_path"],
        )
        exception_repaired, exception_errors = apply_project_edit_generated_symbol_repair(
            records,
            path=records[0][0],
            symbol="compute_diff",
            replacement_response=(
                "def compute_diff(before, after, *, detect_renames=True):\n"
                "    raise InventedSwapError('swap failed')\n"
            ),
        )
        stdlib_repaired, stdlib_errors = apply_project_edit_generated_symbol_repair(
            records,
            path=records[0][0],
            symbol="compute_diff",
            replacement_response=(
                "def compute_diff(before, after, *, detect_renames=True):\n"
                "    return sys.version_info[:2] if importlib.util else []\n"
            ),
        )

        self.assertTrue(any("signature" in error.lower() for error in signature_errors))
        self.assertTrue(any("undefined names" in error.lower() for error in name_errors))
        self.assertTrue(any("proven-invalid" in error for error in no_progress_errors))
        self.assertEqual([], exception_errors)
        self.assertIn("raise RuntimeError('swap failed')", exception_repaired[0][2])
        self.assertEqual([], stdlib_errors)
        self.assertIn("import importlib", stdlib_repaired[0][2])
        self.assertIn("import sys", stdlib_repaired[0][2])

    def test_production_placeholder_repairs_advance_across_callables(self) -> None:
        records = [(
            "C:/tmp/snapshot.py",
            "",
            "def scan_tree(root):\n"
            "    pass\n\n"
            "def compute_diff(before, after):\n"
            "    pass\n",
        )]
        errors = [
            "Generated production callables are placeholders: scan_tree, compute_diff"
        ]

        first = resolve_project_edit_failure_symbol(records, errors)
        second = resolve_project_edit_failure_symbol(
            records,
            errors,
            deprioritized_symbols={first["symbol"]},
        )

        self.assertEqual("scan_tree", first["symbol"])
        self.assertEqual("compute_diff", second["symbol"])

    def test_undefined_name_ownership_does_not_blame_innocent_callables(self) -> None:
        records = [(
            "C:/tmp/snapshot.py",
            "",
            "def snapshot_directory(directory_path):\n"
            "    return directory_path\n\n"
            "def compute_diff(before, after):\n"
            "    return directory_path\n\n"
            "def main():\n"
            "    directory_path = 'fixture'\n"
            "    return snapshot_directory(directory_path)\n",
        )]
        candidate = build_project_edit_multi_file_candidate(records)

        preview = preview_project_edit_agent_response(
            candidate,
            project_root="C:/tmp",
            request_prompt="Create a disposable snapshot utility.",
        )
        undefined_errors = [
            error
            for error in preview.errors
            if "undefined names" in error
        ]

        self.assertTrue(undefined_errors)
        self.assertIn("compute_diff", undefined_errors[0])
        self.assertNotIn("snapshot_directory, main", undefined_errors[0])

    def test_placeholder_repairs_advance_before_undefined_name_repairs(self) -> None:
        records = [(
            "C:/tmp/tests/test_tool.py",
            "",
            "import unittest\n\nclass ToolTests(unittest.TestCase):\n"
            "    def test_dynamic(self):\n        missing_helper()\n\n"
            "    def test_invalid_json(self):\n        pass\n",
        )]

        target = resolve_project_edit_failure_symbol(
            records,
            [
                "Generated test methods are placeholders: ToolTests.test_invalid_json",
                "Generated callables reference undefined names in ToolTests.test_dynamic: missing_helper",
            ],
        )

        self.assertEqual("ToolTests.test_invalid_json", target["symbol"])

    def test_shared_setup_traceback_repairs_setup_before_individual_tests(self) -> None:
        records = [(
            "C:/tmp/tests/test_tool.py",
            "",
            "import unittest\n\nclass ToolTests(unittest.TestCase):\n"
            "    def setUp(self):\n        self.path = 'missing/folder/data.jsonl'\n\n"
            "    def test_first(self):\n        self.assertTrue(self.path)\n\n"
            "    def test_second(self):\n        self.assertTrue(self.path)\n",
        )]

        target = resolve_project_edit_failure_symbol(
            records,
            [
                "ERROR: test_first (test_tool.ToolTests.test_first)\n"
                'File "test_tool.py", line 5, in setUp\nFileNotFoundError',
                "Generated test methods are placeholders: ToolTests.test_second",
            ],
        )

        self.assertEqual("ToolTests.setUp", target["symbol"])

    def test_runtime_traceback_repairs_production_before_the_asserting_test(self) -> None:
        records = [
            (
                "C:/tmp/snapshot.py",
                "",
                "def compute_diff(before, after):\n"
                "    return {'wrong'}\n",
            ),
            (
                "C:/tmp/tests/test_snapshot.py",
                "",
                "import unittest\n\n"
                "class SnapshotTests(unittest.TestCase):\n"
                "    def test_compute_diff(self):\n"
                "        self.assertEqual(compute_diff({}, {}), set())\n",
            ),
        ]

        target = resolve_project_edit_failure_symbol(
            records,
            [
                "FAIL: test_compute_diff (test_snapshot.SnapshotTests.test_compute_diff)\n"
                'File "C:/tmp/tests/test_snapshot.py", line 5, in test_compute_diff\n'
                "AssertionError"
            ],
        )

        self.assertEqual("compute_diff", target["symbol"])
        self.assertEqual("C:/tmp/snapshot.py", target["path"])

    def test_standard_library_symbol_repair_uses_runtime_inventory(self) -> None:
        repaired, fixes = resolve_project_edit_standard_library_symbols([(
            "C:/tmp/worker.py",
            "",
            "def wait_for_retry(delay):\n"
            "    \"\"\"Wait before retrying.\"\"\"\n"
            "    time.sleep(delay)\n",
        )])

        self.assertIn("import time", repaired[0][2])
        self.assertTrue(any("import time" in fix for fix in fixes))

    def test_many_placeholder_tests_request_file_level_repair(self) -> None:
        records = [(
            "C:/tmp/tests/test_tool.py",
            "",
            "import unittest\n\nclass ToolTests(unittest.TestCase):\n"
            "    def test_a(self):\n        pass\n"
            "    def test_b(self):\n        pass\n"
            "    def test_c(self):\n        pass\n"
            "    def test_d(self):\n        pass\n",
        )]

        target = resolve_project_edit_failure_symbol(
            records,
            ["Generated test methods are placeholders: "
             "ToolTests.test_a, ToolTests.test_b, ToolTests.test_c, ToolTests.test_d"],
        )

        self.assertEqual({}, target)

    def test_identifier_contract_failure_targets_only_owning_method(self) -> None:
        records = [(
            "C:/tmp/task_tool.py",
            "",
            "class TaskTool:\n"
            "    def add_task(self, t):\n        return t\n\n"
            "    def list_tasks(self):\n        return []\n",
        )]

        target = resolve_project_edit_failure_symbol(
            records,
            ["Requested renamed identifiers remain: t"],
        )

        self.assertEqual("TaskTool.add_task", target["symbol"])

    def test_function_repair_forbidden_names_are_scoped_to_target_callable(self) -> None:
        source = (
            "import unittest\n\n"
            "class TestWorker(unittest.TestCase):\n"
            "    def test_first(self):\n"
            "        self.assertTrue(Mock())\n\n"
            "    def test_second(self):\n"
            "        self.assertTrue(other_missing)\n"
        )
        generated = [("C:/tmp/test_worker.py", "", source)]

        contract, errors = build_project_edit_function_repair_contract(
            generated,
            target={
                "path": "C:/tmp/test_worker.py",
                "symbol": "TestWorker.test_first",
            },
            validation_errors=[
                "Generated callables reference undefined names in "
                "TestWorker.test_first: Mock",
                "Generated callables reference undefined names in "
                "TestWorker.test_second: other_missing",
            ],
            objective="Repair the failing test.",
        )

        self.assertEqual([], errors)
        self.assertEqual(["Mock"], contract["forbidden_names"])
