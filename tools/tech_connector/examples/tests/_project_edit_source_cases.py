from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from tech_connector.services.project_edit_agent_service import (
    ProjectEditPlan,
    apply_project_edit_missing_symbol,
    build_project_edit_leaf_candidate,
    build_project_edit_leaf_stage,
    build_project_edit_missing_symbol_stage,
    build_project_edit_plan_from_leaf_work_units,
    compile_project_edit_leaf_work_units,
    enforce_project_edit_explicit_cleanup,
    enforce_project_edit_requested_test_contracts,
    ensure_project_edit_requested_docstrings,
    format_project_edit_generated_python,
    infer_project_edit_generated_dependencies,
    isolate_project_edit_generated_test_fixture,
    normalize_project_edit_async_test_lifecycle,
    parse_project_edit_generated_file,
    parse_project_edit_leaf_source,
    preview_project_edit_agent_response,
    project_edit_leaf_work_units_handoff,
    remove_project_edit_unused_imports,
    repair_project_edit_duplicate_dependency_symbols,
    resolve_project_edit_cross_file_symbols,
    resolve_project_edit_standard_library_symbols,
    restore_project_edit_leaf_work_units,
    stabilize_project_edit_import_cycles,
    summarize_project_edit_generated_interface,
    validate_project_edit_generated_module_graph,
)


class _GeneratedSourceChecks:
    """Generate files and callable bodies, reconcile imports, and check source quality."""

    def test_generated_file_removes_import_time_execution(self) -> None:
        source, errors = parse_project_edit_generated_file(
            "class Runtime:\n    pass\n\nruntime = Runtime()\nruntime.start()\n",
            path="pkg/runtime.py",
            expected_public_symbols=["Runtime"],
        )

        self.assertEqual([], errors)
        self.assertIn("class Runtime", source)
        self.assertNotIn("Runtime()", source)
        self.assertNotIn("runtime.start()", source)

    def test_generated_file_removes_redundant_no_op_constructor(self) -> None:
        source, errors = parse_project_edit_generated_file(
            "class Encoder:\n"
            "    def __init__(self):\n"
            "        pass\n\n"
            "    def encode(self, value):\n"
            "        return bytes(value)\n",
            path="pkg/encoder.py",
            expected_public_symbols=["Encoder", "Encoder.encode"],
        )

        self.assertEqual([], errors)
        self.assertNotIn("def __init__", source)
        self.assertIn("def encode", source)

    def test_generated_module_graph_rejects_undeclared_or_missing_local_modules(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            path = str(Path(root) / "pkg" / "decoder.py")
            errors = validate_project_edit_generated_module_graph(
                "from .config import Config\n\nclass Decoder:\n    pass\n",
                path=path,
                project_root=root,
                generated_files=[],
                declared_dependencies=[],
            )

        self.assertTrue(any("could not be resolved" in error for error in errors))

    def test_generated_consumer_must_reuse_dependency_owned_public_types(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            model_path = str(Path(root) / "pkg" / "model.py")
            consumer_path = str(Path(root) / "pkg" / "consumer.py")
            errors = validate_project_edit_generated_module_graph(
                "class Record:\n    pass\n\nclass Consumer:\n    pass\n",
                path=consumer_path,
                project_root=root,
                generated_files=[
                    (model_path, "", "class Record:\n    pass\n"),
                ],
                declared_dependencies=["pkg/model.py"],
            )

        self.assertTrue(any("duplicates dependency-owned public type" in error for error in errors))
        self.assertTrue(any("Record" in error for error in errors))

    def test_generated_interface_readback_carries_real_defaults_and_constants(self) -> None:
        readback = summarize_project_edit_generated_interface(
            "pkg/runtime.py",
            "LIMIT = 8\n\n"
            "class Runtime:\n"
            "    def __init__(self, limit=LIMIT):\n"
            "        self.limit = limit\n\n"
            "    def run(self, value, *, strict=True):\n"
            "        return value\n",
        )

        self.assertIn("LIMIT=8", readback)
        self.assertIn("Runtime(limit=LIMIT)", readback)
        self.assertIn("Runtime.run(value, *, strict=True)", readback)

    def test_project_edit_leaf_workers_compile_evidence_and_compose_valid_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "service.py"
            tests_dir = root / "tests"
            tests_dir.mkdir()
            test_path = tests_dir / "test_service.py"
            target_before = (
                "def render_errors(results: list[dict[str, object]]) -> list[str]:\n"
                "    \"\"\"Render validation errors.\n\n"
                "    :param results: Validation result dictionaries.\n"
                "    :return: Failure message strings.\n"
                "    \"\"\"\n"
                "    return [str(item.get('message', '')) for item in results if not item.get('ok')]\n"
            )
            test_before = (
                "import unittest\n\n"
                "from service import render_errors\n\n\n"
                "class TestService(unittest.TestCase):\n"
                "    def test_render_errors(self):\n"
                "        self.assertEqual(['bad'], render_errors([{'ok': False, 'message': 'bad'}]))\n"
            )
            target.write_text(target_before, encoding="utf-8")
            test_path.write_text(test_before, encoding="utf-8")
            objective = (
                "In service.py, add a reusable function named summarize_validation_failures that accepts "
                "validation result dictionaries and returns concise failure lines. Reuse it in render_errors "
                "and add focused unittest coverage."
            )
            plan = ProjectEditPlan(
                prompt=objective,
                discovery={
                    "best_target": {"path": str(target)},
                    "project_roots": [str(root)],
                },
                discovery_context="",
                model_prompt="",
                active_path=str(target),
            )
            approved = (
                "Implement summarize_validation_failures in service.py and integrate it into the selected renderer. "
                "Extend TestService.test_render_errors in tests/test_service.py. Verify imports and unittest."
            )

            snapshots = {
                str(target.resolve()).lower(): {
                    "path": str(target.resolve()),
                    "root": str(root.resolve()),
                    "sha1": hashlib.sha1(target.read_bytes()).hexdigest(),
                    "symbols": [{
                        "kind": "function",
                        "name": "render_errors",
                        "qualname": "render_errors",
                        "source": target_before,
                    }],
                },
                str(test_path.resolve()).lower(): {
                    "path": str(test_path.resolve()),
                    "root": str(root.resolve()),
                    "sha1": hashlib.sha1(test_path.read_bytes()).hexdigest(),
                    "symbols": [{
                        "kind": "method",
                        "name": "test_render_errors",
                        "qualname": "TestService.test_render_errors",
                        "source": (
                            "def test_render_errors(self):\n"
                            "    self.assertEqual(['bad'], render_errors([{'ok': False, 'message': 'bad'}]))"
                        ),
                    }],
                },
            }
            with patch(
                "tech_connector.services.file_index_service.file_index_service.get_file_snapshot",
                side_effect=lambda value, **_kwargs: snapshots.get(str(Path(value).resolve()).lower()),
            ):
                work_units = compile_project_edit_leaf_work_units(plan, approved)

            self.assertIsNotNone(work_units)
            assert work_units is not None
            self.assertEqual("render_errors", work_units.integration_symbol)
            self.assertEqual("TestService.test_render_errors", work_units.test_anchor_symbol)
            self.assertEqual("service", work_units.owner_module)
            self.assertEqual("micro", build_project_edit_leaf_stage(
                work_units,
                kind="define",
                attempt=1,
                objective=objective,
                approved_plan=approved,
            ).coder_preference)
            self.assertEqual("small", build_project_edit_leaf_stage(
                work_units,
                kind="integrate",
                attempt=1,
                objective=objective,
                approved_plan=approved,
            ).coder_preference)

            helper_source, helper_errors = parse_project_edit_leaf_source(
                json.dumps({
                    "source": (
                        "def summarize_validation_failures(results: list[dict[str, object]]) -> list[str]:\n"
                        "    \"\"\"Return messages from failed validation results.\n\n"
                        "    :param results: Validation result dictionaries.\n"
                        "    :return: Failure message strings.\n"
                        "    \"\"\"\n"
                        "    return [str(item.get('message', 'Validation failed.')) for item in results "
                        "if not item.get('ok')]"
                    )
                }),
                kind="define",
                expected_symbol="summarize_validation_failures",
                objective=objective,
            )
            integration_source, integration_errors = parse_project_edit_leaf_source(
                json.dumps({
                    "source": (
                        "def render_errors(results: list[dict[str, object]]) -> list[str]:\n"
                        "    \"\"\"Render validation errors.\n\n"
                        "    :param results: Validation result dictionaries.\n"
                        "    :return: Failure message strings.\n"
                        "    \"\"\"\n"
                        "    return summarize_validation_failures(results)"
                    )
                }),
                kind="integrate",
                expected_symbol="render_errors",
                required_reference="summarize_validation_failures",
                objective=objective,
            )
            test_source, test_errors = parse_project_edit_leaf_source(
                json.dumps({
                    "source": (
                        "def test_summarize_validation_failures(self):\n"
                        "    results = [{'ok': True, 'message': 'skip'}, {'ok': False, 'message': 'bad'}]\n"
                        "    self.assertEqual(['bad'], summarize_validation_failures(results))"
                    )
                }),
                kind="test",
                expected_symbol="test_summarize_validation_failures",
                required_reference="summarize_validation_failures",
                objective=objective,
            )
            self.assertEqual([], helper_errors + integration_errors + test_errors)
            candidate = build_project_edit_leaf_candidate(
                work_units,
                helper_source=helper_source,
                integration_source=integration_source,
                test_source=test_source,
            )

            preview = preview_project_edit_agent_response(
                candidate,
                project_root=str(root),
                request_prompt=objective,
            )

            self.assertTrue(preview.ok, preview.errors)
            self.assertEqual(2, len(preview.changes))
            target_after = next(
                item["after"]
                for item in preview.changes
                if Path(item["path"]).resolve() == target.resolve()
            )
            test_after = next(
                item["after"]
                for item in preview.changes
                if Path(item["path"]).resolve() == test_path.resolve()
            )
            self.assertIn("def summarize_validation_failures", target_after)
            self.assertIn("from service import summarize_validation_failures", test_after)
            self.assertEqual(target_before, target.read_text(encoding="utf-8"))
            self.assertEqual(test_before, test_path.read_text(encoding="utf-8"))

            handoff = project_edit_leaf_work_units_handoff(work_units)
            restored, restore_errors = restore_project_edit_leaf_work_units(handoff, objective)
            self.assertEqual([], restore_errors)
            self.assertEqual(work_units.integration_symbol, restored.integration_symbol)
            restored_plan = build_project_edit_plan_from_leaf_work_units(objective, restored)
            self.assertEqual("approved_index_handoff", restored_plan.discovery["evidence_mode"])

            test_path.write_text(test_before + "\n# changed\n", encoding="utf-8")
            stale_units, stale_errors = restore_project_edit_leaf_work_units(handoff, objective)
            self.assertIsNone(stale_units)
            self.assertTrue(any("test file changed" in error for error in stale_errors))

    def test_project_edit_leaf_validation_rejects_unbounded_or_detached_source(self) -> None:
        source, errors = parse_project_edit_leaf_source(
            json.dumps({"source": "import os\n\ndef helper():\n    return 1"}),
            kind="define",
            expected_symbol="helper",
        )
        detached, detached_errors = parse_project_edit_leaf_source(
            json.dumps({"source": "def render(values):\n    return list(values)"}),
            kind="integrate",
            expected_symbol="render",
            required_reference="summarize_validation_failures",
        )

        self.assertEqual("", source)
        self.assertTrue(any("exactly one function" in error for error in errors))
        self.assertEqual("", detached)
        self.assertTrue(any("required symbol" in error for error in detached_errors))

        wrong_contract, contract_errors = parse_project_edit_leaf_source(
            (
                "def summarize_validation_failures(result: ProjectEditApplyResult) -> str:\n"
                "    \"\"\"Return one joined validation report.\"\"\"\n"
                "    return '\\n'.join(item['message'] for item in result.validation)"
            ),
            kind="define",
            expected_symbol="summarize_validation_failures",
            objective=(
                "Add a helper that accepts validation result dictionaries and returns human-readable failure lines."
            ),
        )
        self.assertEqual("", wrong_contract)
        self.assertTrue(any("dictionaries" in error or "individual failure lines" in error for error in contract_errors))

        unfiltered, unfiltered_errors = parse_project_edit_leaf_source(
            (
                "def summarize_validation_failures(results: list[dict[str, object]]) -> list[str]:\n"
                "    \"\"\"Return a line for every validation result.\"\"\"\n"
                "    return [str(item.get('message')) for item in results]"
            ),
            kind="define",
            expected_symbol="summarize_validation_failures",
            objective=(
                "Add a helper that accepts validation result dictionaries and returns human-readable failure lines."
            ),
        )
        self.assertEqual("", unfiltered)
        self.assertTrue(any("ok value is true" in error for error in unfiltered_errors))

    def test_project_edit_leaf_test_normalizes_single_class_wrapper(self) -> None:
        source, errors = parse_project_edit_leaf_source(
            (
                "import unittest\n"
                "from service import summarize_validation_failures\n\n"
                "class TestService(unittest.TestCase):\n"
                "    def test_summarize_validation_failures(self):\n"
                "        self.assertEqual([], summarize_validation_failures([]))\n"
            ),
            kind="test",
            expected_symbol="test_generated_behavior",
            required_reference="summarize_validation_failures",
        )

        self.assertEqual([], errors)
        self.assertTrue(source.startswith("def test_summarize_validation_failures"))
        self.assertNotIn("class TestService", source)
        self.assertNotIn("import unittest", source)

    def test_project_edit_leaf_test_extracts_only_method_using_required_helper(self) -> None:
        source, errors = parse_project_edit_leaf_source(
            (
                "import unittest\n\n"
                "class TestService(unittest.TestCase):\n"
                "    def test_existing_behavior(self):\n"
                "        self.assertTrue(True)\n\n"
                "    def test_summarize_validation_failures(self):\n"
                "        self.assertEqual([], summarize_validation_failures([]))\n"
            ),
            kind="test",
            expected_symbol="test_generated_behavior",
            required_reference="summarize_validation_failures",
        )

        self.assertEqual([], errors)
        self.assertTrue(source.startswith("def test_summarize_validation_failures"))
        self.assertNotIn("test_existing_behavior", source)

    def test_stabilize_generated_import_cycles_moves_import_to_function_use_site(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "sample"
            records = [
                (
                    str(package / "alpha.py"),
                    "",
                    "from sample.beta import read_beta\n\n\ndef read_alpha():\n    return read_beta()\n",
                ),
                (
                    str(package / "beta.py"),
                    "",
                    "from sample.alpha import read_alpha\n\n\ndef read_beta():\n    return 'beta'\n",
                ),
            ]

            stabilized, fixes = stabilize_project_edit_import_cycles(
                records,
                project_root=str(root),
            )

            alpha = stabilized[0][2]
            beta = stabilized[1][2]
            self.assertNotEqual([], fixes)
            self.assertNotIn("from sample.beta import read_beta\n\n\ndef", alpha)
            self.assertIn("    from sample.beta import read_beta", alpha)
            self.assertNotIn("from sample.alpha import read_alpha", beta)
            compile(alpha, "alpha.py", "exec")
            compile(beta, "beta.py", "exec")

    def test_generated_file_gate_requires_manifest_symbols_and_real_bodies(self) -> None:
        _source, missing_errors = parse_project_edit_generated_file(
            "class Runtime:\n    \"\"\"Runtime.\"\"\"\n",
            path="C:/tmp/runtime.py",
            expected_public_symbols=["Runtime", "Task"],
        )
        placeholder_source, placeholder_errors = parse_project_edit_generated_file(
            "class Runtime:\n"
            "    \"\"\"Runtime.\"\"\"\n"
            "    def cancel(self):\n"
            "        \"\"\"Cancel work.\"\"\"\n"
            "        pass\n",
            path="C:/tmp/runtime.py",
            expected_public_symbols=["Runtime"],
        )

        self.assertTrue(any("Task" in error for error in missing_errors))
        self.assertTrue(any("placeholder" in error.lower() for error in placeholder_errors))
        self.assertTrue(any("Runtime.cancel" in error for error in placeholder_errors))
        self.assertIn("def cancel", placeholder_source)

        dataclass_source, dataclass_errors = parse_project_edit_generated_file(
            "from dataclasses import dataclass\n\n"
            "@dataclass\n"
            "class Diff:\n"
            "    \"\"\"Describe changed paths.\"\"\"\n"
            "    additions: tuple[str, ...]\n"
            "    removals: tuple[str, ...]\n",
            path="C:/tmp/diff.py",
            expected_public_symbols=["Diff", "additions", "removals"],
        )
        self.assertEqual([], dataclass_errors)
        self.assertIn("class Diff", dataclass_source)

        inserted, insertion_errors = apply_project_edit_missing_symbol(
            "def existing():\n    return 1\n",
            path="C:/tmp/runtime.py",
            symbol="Runtime",
            response=(
                "class Runtime:\n"
                "    def cancel(self):\n"
                "        return True\n"
            ),
        )
        self.assertEqual([], insertion_errors)
        self.assertIn("class Runtime", inserted)
        method_inserted, method_errors = apply_project_edit_missing_symbol(
            "class ObserverSystem:\n"
            "    def __init__(self):\n"
            "        self.observers = []\n",
            path="C:/tmp/observer_system.py",
            symbol="emit_observer_event",
            response=(
                "class ObserverSystem:\n"
                "    async def emit_observer_event(self, event):\n"
                "        for observer in tuple(self.observers):\n"
                "            await observer(event)\n"
            ),
        )
        self.assertEqual([], method_errors)
        self.assertIn("async def emit_observer_event", method_inserted)
        stage = build_project_edit_missing_symbol_stage(
            path="C:/tmp/runtime.py",
            symbol="Runtime",
            source=inserted,
            objective="Create a runtime.",
        )
        self.assertIn("exactly one complete", stage.system_prompt)

        await_source, await_errors = parse_project_edit_generated_file(
            "async def run():\n"
            "    return 1\n\n"
            "if __name__ == '__main__':\n"
            "    result = await run()\n",
            path="C:/tmp/runtime.py",
            expected_public_symbols=["run"],
        )
        self.assertEqual([], await_errors)
        self.assertIn("async def run", await_source)
        self.assertNotIn("await run()", await_source)

        call_source, call_errors = parse_project_edit_generated_file(
            "def configure():\n"
            "    return True\n\n"
            "configure()\n",
            path="C:/tmp/configure.py",
            expected_public_symbols=["configure"],
        )
        self.assertEqual([], call_errors)
        self.assertEqual(1, call_source.count("configure()"))

        lifecycle_files, lifecycle_fixes = normalize_project_edit_async_test_lifecycle([
            (
                "C:/tmp/test_runtime.py",
                "",
                "import unittest\n\n"
                "class TestRuntime(unittest.IsolatedAsyncioTestCase):\n"
                "    async def setUp(self):\n"
                "        self.runtime = object()\n\n"
                "    async def test_runtime(self):\n"
                "        self.assertIsNotNone(self.runtime)\n",
            )
        ])
        self.assertIn("async def asyncSetUp", lifecycle_files[0][2])
        self.assertEqual(1, len(lifecycle_fixes))

    def test_explicit_cleanup_is_scoped_and_source_preserving(self) -> None:
        original = (
            "class TaskTool:\n"
            "    def add_task(self, t):\n"
            "        self.debug_cache_unused = []\n"
            "        return t\n\n"
            "    def list_tasks(self):\n"
            "        return []\n"
        )
        generated = original + (
            "\n    def unrelated_helper(self):\n"
            "        \"\"\"Return unrelated state.\"\"\"\n"
            "        return True\n"
        )

        cleaned, fixes = enforce_project_edit_explicit_cleanup(
            [("C:/tmp/task_tool.py", original, generated)],
            request_prompt=(
                "Build out TaskTool. Rename t to task. "
                "Remove debug_cache_unused. Add useful docstrings."
            ),
        )

        source = cleaned[0][2]
        self.assertNotEqual([], fixes)
        self.assertIn("def add_task(self, task)", source)
        self.assertNotIn("debug_cache_unused", source)
        self.assertNotIn("unrelated_helper", source)
        self.assertIn("def list_tasks", source)
        compile(source, "task_tool.py", "exec")

    def test_known_standard_library_symbol_is_imported_without_rewriting_method(self) -> None:
        source = (
            "import unittest\n\n"
            "class ToolTests(unittest.TestCase):\n"
            "    def test_temp(self):\n"
            "        with NamedTemporaryFile() as handle:\n"
            "            self.assertTrue(handle.name)\n"
        )

        resolved, fixes = resolve_project_edit_standard_library_symbols(
            [("C:/tmp/test_tool.py", "", source)]
        )

        self.assertNotEqual([], fixes)
        self.assertIn("from tempfile import NamedTemporaryFile", resolved[0][2])
        self.assertIn("with NamedTemporaryFile() as handle:", resolved[0][2])

    def test_unused_generated_imports_are_removed_at_module_and_function_scope(self) -> None:
        source = (
            "import os\n\n"
            "def save_rows(rows):\n"
            "    from sample.report import summarize\n"
            "    return list(rows)\n"
        )

        resolved, fixes = remove_project_edit_unused_imports(
            [("C:/tmp/store.py", "", source)]
        )

        self.assertEqual(2, len(fixes))
        self.assertNotIn("import os", resolved[0][2])
        self.assertNotIn("import summarize", resolved[0][2])
        self.assertIn("return list(rows)", resolved[0][2])

    def test_explicit_path_test_contracts_use_the_disposable_fixture(self) -> None:
        source = (
            "import os\nimport unittest\n"
            "from sample.task_tool import TaskTool\n\n"
            "class TaskToolTests(unittest.TestCase):\n"
            "    def test_invalid_json(self):\n"
            "        from sample.task_store import load_tasks\n"
            "        self.assertEqual(load_tasks('home.json'), [])\n\n"
            "    def test_dynamic_default_path(self):\n"
            "        self.assertTrue(TaskTool().path)\n"
        )

        resolved, fixes = enforce_project_edit_requested_test_contracts(
            [("C:/tmp/test_task_tool.py", "", source)],
            request_prompt=(
                "Use os.path.expanduser('~/tasks.json') and add tests for invalid JSON "
                "and dynamic default path."
            ),
        )

        result = resolved[0][2]
        self.assertEqual(2, len(fixes))
        self.assertIn("open(self.tool.path", result)
        self.assertIn("os.path.expanduser('~/tasks.json')", result)
        self.assertNotIn("load_tasks('home.json')", result)
        compile(result, "test_task_tool.py", "exec")

    def test_generated_python_formatter_normalizes_repaired_method_indentation(self) -> None:
        source = (
            "# coding=utf-8\n\n\nclass ToolTests:\n"
            "    def test_value(self):\n"
            "            value = 1\n"
            "            assert value == 1\n"
        )

        formatted, fixes = format_project_edit_generated_python(
            [("C:/tmp/test_tool.py", "", source)]
        )

        self.assertNotEqual([], fixes)
        self.assertIn("        value = 1", formatted[0][2])
        self.assertNotIn("            value = 1", formatted[0][2])
        compile(formatted[0][2], "test_tool.py", "exec")

    def test_generated_cross_file_symbols_and_requested_docstrings_are_wired(self) -> None:
        records = [
            ("C:/tmp/sample/report.py", "", "def summarize(rows):\n    return len(rows)\n"),
            (
                "C:/tmp/sample/tool.py",
                "",
                "class TaskTool:\n"
                "    def count(self, rows):\n"
                "        return summarize(rows)\n",
            ),
        ]

        wired, symbol_fixes = resolve_project_edit_cross_file_symbols(
            records,
            project_root="C:/tmp",
        )
        documented, docstring_fixes = ensure_project_edit_requested_docstrings(
            wired,
            request_prompt="Add useful docstrings.",
        )

        self.assertNotEqual([], symbol_fixes)
        self.assertNotEqual([], docstring_fixes)
        self.assertIn("from sample.report import summarize", documented[1][2])
        self.assertIn('"""Provide task tool behavior."""', documented[1][2])
        compile(documented[1][2], "tool.py", "exec")

    def test_generated_test_fixture_isolated_without_rewriting_test_methods(self) -> None:
        records = [
            (
                "C:/tmp/sample/tool.py",
                "",
                "class Tool:\n    def __init__(self, path=None):\n        self.path = path\n",
            ),
            (
                "C:/tmp/tests/test_tool.py",
                "",
                "import unittest\n\nclass ToolTests(unittest.TestCase):\n"
                "    def setUp(self):\n        self.tool = Tool()\n\n"
                "    def test_value(self):\n        self.assertIsNotNone(self.tool)\n",
            ),
        ]

        isolated, fixes = isolate_project_edit_generated_test_fixture(records)

        self.assertNotEqual([], fixes)
        self.assertIn("TemporaryDirectory", isolated[1][2])
        self.assertIn("generated_test_data.json", isolated[1][2])
        self.assertIn("def test_value", isolated[1][2])
        compile(isolated[1][2], "test_tool.py", "exec")

    def test_standard_library_resolution_covers_test_class_bases_and_mock(self) -> None:
        source = (
            "class TestWorker(unittest.IsolatedAsyncioTestCase):\n"
            "    async def test_swap(self):\n"
            "        value = Mock()\n"
            "        self.assertIsNotNone(value)\n"
        )

        resolved, fixes = resolve_project_edit_standard_library_symbols([
            ("C:/tmp/test_worker.py", "", source)
        ])

        self.assertIn("import unittest", resolved[0][2])
        self.assertIn("from unittest.mock import Mock", resolved[0][2])
        self.assertEqual(2, len(fixes))

    def test_duplicate_dependency_symbols_are_replaced_with_canonical_imports(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            root_path = Path(root)
            owner_path = root_path / "package" / "owner.py"
            consumer_path = root_path / "package" / "consumer.py"
            owner_source = "class Worker:\n    def run(self):\n        return 1\n"
            consumer_source = (
                "class Worker:\n"
                "    def run(self):\n"
                "        return 2\n\n"
                "class Consumer:\n"
                "    def __init__(self):\n"
                "        self.worker = Worker()\n"
            )

            repaired, fixes = repair_project_edit_duplicate_dependency_symbols(
                consumer_source,
                path=str(consumer_path),
                project_root=root,
                generated_files=[(str(owner_path), "", owner_source)],
            )

        self.assertIn("from package.owner import Worker", repaired)
        self.assertEqual(0, repaired.count("class Worker"))
        self.assertNotIn("class Worker", repaired)
        self.assertTrue(any("removed echoed Worker" in fix for fix in fixes))
        dependencies = infer_project_edit_generated_dependencies(
            repaired,
            path=str(consumer_path),
            project_root=str(root_path),
            generated_files=[(str(owner_path), "", owner_source)],
        )
        self.assertEqual(["package/owner.py"], dependencies)
