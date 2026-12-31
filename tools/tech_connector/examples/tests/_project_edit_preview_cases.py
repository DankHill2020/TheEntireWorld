from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import patch

from tech_connector.services.change_history_service import (
    load_change_session,
    undo_change_session,
)
from tech_connector.services.project_edit_agent_service import (
    apply_project_edit_agent_response,
    preview_project_edit_agent_response,
    render_project_edit_agent_report,
    validate_project_edit_paths,
)


class _ChangePreviewChecks:
    """Preview patches, reject invalid changes, and verify writes and undo."""

    def _isolate_change_history(self, root: str) -> None:
        """Keep the user's active undo session intact when testing real writes."""
        history = Path(root) / ".history"
        paths = patch.multiple(
            "tech_connector.services.change_history_service",
            HISTORY_DIR=history,
            ACTIVE_SESSION_PATH=history / "latest_change_session.json",
        )
        paths.start()
        self.addCleanup(paths.stop)

    def test_project_edit_preview_accepts_structured_json_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "values.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            response = json.dumps(
                {
                    "changes": [
                        {
                            "action": "modify",
                            "path": str(source),
                            "original_content": "VALUE = 1\n",
                            "new_content": "VALUE = 2\n",
                        }
                    ],
                    "report": {"changed": ["VALUE"], "verification": ["compile"]},
                    "blocked_reason": "",
                }
            )

            preview = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertTrue(preview.ok)
            self.assertEqual("VALUE = 2\n", preview.changes[0]["after"])
            self.assertEqual("VALUE = 1\n", source.read_text(encoding="utf-8"))

    def test_project_edit_preview_resolves_nested_symbol_replacement_with_ast(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sample.py"
            source.write_text(
                "class Example:\n"
                "    def value(self) -> int:\n"
                "        return 1\n",
                encoding="utf-8",
            )
            response = json.dumps(
                {
                    "changes": [
                        {
                            "action": "replace_symbol",
                            "path": str(source),
                            "target_symbol": "value",
                            "original_content": "",
                            "new_content": "def value(self) -> int:\n    return 2",
                        }
                    ],
                    "report": {"changed": ["Example.value"], "reused": [], "verification": ["compile"], "remaining_gaps": []},
                    "blocked_reason": "",
                }
            )

            preview = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertTrue(preview.ok)
            self.assertIn("    def value(self) -> int:", preview.changes[0]["after"])
            self.assertIn("        return 2", preview.changes[0]["after"])

    def test_project_edit_preview_composes_symbol_operations_on_one_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sample.py"
            source.write_text(
                "def value() -> int:\n"
                "    return 1\n",
                encoding="utf-8",
            )
            response = json.dumps(
                {
                    "changes": [
                        {
                            "action": "insert_before_symbol",
                            "path": str(source),
                            "target_symbol": "value",
                            "original_content": "",
                            "new_content": "def helper() -> int:\n    \"\"\"Return the replacement value.\n\n    :return: Replacement integer value.\n    \"\"\"\n    return 2",
                        },
                        {
                            "action": "replace_symbol",
                            "path": str(source),
                            "target_symbol": "value",
                            "original_content": "",
                            "new_content": "def value() -> int:\n    return helper()",
                        },
                    ],
                    "report": {"changed": ["helper", "value"], "reused": [], "verification": ["compile"], "remaining_gaps": []},
                    "blocked_reason": "",
                }
            )

            preview = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertTrue(preview.ok, preview.errors)
            self.assertEqual(1, len(preview.changes))
            self.assertIn("def helper() -> int:", preview.changes[0]["after"])
            self.assertIn(":return: Replacement integer value.", preview.changes[0]["after"])
            self.assertIn("def value() -> int:", preview.changes[0]["after"])
            self.assertIn("    return helper()", preview.changes[0]["after"])

    def test_project_edit_preview_resolves_unique_bare_filename_within_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            service_dir = Path(tmp) / "services"
            service_dir.mkdir()
            source = service_dir / "sample.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            response = json.dumps(
                {
                    "changes": [
                        {
                            "action": "modify",
                            "path": "sample.py",
                            "target_symbol": "",
                            "original_content": "VALUE = 1\n",
                            "new_content": "VALUE = 2\n",
                        }
                    ],
                    "report": {"changed": ["VALUE"], "reused": [], "verification": ["compile"], "remaining_gaps": []},
                    "blocked_reason": "",
                }
            )

            preview = preview_project_edit_agent_response(response, project_root=tmp)

            # Even a unique basename must not silently redirect a missing target.
            self.assertFalse(preview.ok)
            self.assertTrue(any(
                f"Cannot modify missing file: {Path(tmp).resolve() / 'sample.py'}" in error
                and "provide the exact existing path" in error
                for error in preview.errors
            ), preview.errors)
            self.assertFalse((Path(tmp) / "sample.py").exists())

            payload = json.loads(response)
            payload["changes"][0]["path"] = source.relative_to(tmp).as_posix()
            preview = preview_project_edit_agent_response(json.dumps(payload), project_root=tmp)
            self.assertTrue(preview.ok, preview.errors)
            self.assertEqual(1, len(preview.changes))
            self.assertEqual("VALUE = 2\n", preview.changes[0]["after"])
            self.assertEqual("VALUE = 1\n", source.read_text(encoding="utf-8"))
            self.assertEqual(source.resolve(), Path(preview.changes[0]["path"]).resolve())

    def test_project_edit_preview_supports_exact_text_edits_for_cpp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "Bridge.cpp"
            source.write_text("#include \"Core.h\"\n\nvoid Existing() {}\n", encoding="utf-8")
            response = json.dumps({
                "changes": [
                    {
                        "action": "insert_after_text",
                        "path": str(source),
                        "target_symbol": "#include \"Core.h\"\n",
                        "original_content": "",
                        "new_content": "#include \"NiagaraSystem.h\"\n",
                    },
                    {
                        "action": "insert_after_text",
                        "path": str(source),
                        "target_symbol": "void Existing() {}\n",
                        "original_content": "",
                        "new_content": "\nvoid Added() {}\n",
                    },
                ],
                "report": {"changed": [], "reused": [], "verification": [], "remaining_gaps": []},
                "blocked_reason": "",
            })

            preview = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertTrue(preview.ok, preview.errors)
            after = preview.changes[0]["after"]
            self.assertIn('#include "Core.h"\n#include "NiagaraSystem.h"', after)
            self.assertIn("void Existing() {}\n\nvoid Added() {}", after)

    def test_project_edit_preview_rejects_ambiguous_text_anchor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "Bridge.cpp"
            source.write_text("anchor\nanchor\n", encoding="utf-8")
            response = json.dumps({
                "changes": [{
                    "action": "insert_after_text",
                    "path": str(source),
                    "target_symbol": "anchor",
                    "original_content": "",
                    "new_content": "new",
                }],
                "report": {"changed": [], "reused": [], "verification": [], "remaining_gaps": []},
                "blocked_reason": "",
            })

            preview = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertFalse(preview.ok)
            self.assertTrue(any("found 2" in error for error in preview.errors))

    def test_project_edit_preview_rejects_self_import_missing_symbol_and_missing_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "service.py"
            source.write_text("VALUE = 1\n", encoding="utf-8")
            response = json.dumps(
                {
                    "changes": [
                        {
                            "action": "modify",
                            "path": str(source),
                            "target_symbol": "",
                            "original_content": "VALUE = 1\n",
                            "new_content": "from service import requested_helper\n\nVALUE = 1\n",
                        }
                    ],
                    "report": {"changed": [], "reused": [], "verification": [], "remaining_gaps": []},
                    "blocked_reason": "",
                }
            )

            preview = preview_project_edit_agent_response(
                response,
                project_root=tmp,
                request_prompt="Add a function named requested_helper and focused unittest coverage.",
            )

            self.assertFalse(preview.ok)
            self.assertTrue(any("cannot import" in error.lower() for error in preview.errors))
            self.assertTrue(any("requested_helper" in error for error in preview.errors))
            self.assertTrue(any("focused test file" in error for error in preview.errors))

    def test_preview_resolves_modify_file_with_existing_resilient_parser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "tool.py"
            source.write_text("def run() -> str:\n    return 'old'\n", encoding="utf-8")
            response = f"""<modify_file path="{source}">
<<<< ORIGINAL
def run() -> str:
    return 'old'
====
def run() -> str:
    return 'new'
>>>>
</modify_file>"""

            result = preview_project_edit_agent_response(response, project_root=str(root))

            self.assertTrue(result.ok)
            self.assertEqual("preview_ready", result.status)
            self.assertEqual(1, len(result.changes))
            self.assertIn("return 'new'", result.changes[0]["after"])
            self.assertEqual("def run() -> str:\n    return 'old'\n", source.read_text(encoding="utf-8"))

    def test_apply_writes_change_validates_python_and_creates_undo_session(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_change_history(tmp)
            root = Path(tmp)
            source = root / "tool.py"
            source.write_text("def run() -> str:\n    return 'old'\n", encoding="utf-8")
            response = f"""<modify_file path="{source}">
<<<< ORIGINAL
def run() -> str:
    return 'old'
====
def run() -> str:
    return 'new'
>>>>
</modify_file>"""

            result = apply_project_edit_agent_response(response, project_root=str(root))

            self.assertTrue(result.ok)
            self.assertEqual("applied", result.status)
            self.assertIn("return 'new'", source.read_text(encoding="utf-8"))
            self.assertTrue(result.change_session_path)
            self.assertTrue(any(item.get("ok") for item in result.validation))

            session = load_change_session(result.change_session_path)
            ok, _message, changed = undo_change_session(session)
            self.assertTrue(ok)
            self.assertIn(str(source.resolve()), changed)
            self.assertIn("return 'old'", source.read_text(encoding="utf-8"))

    def test_apply_reports_validation_failure_for_invalid_python(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_change_history(tmp)
            root = Path(tmp)
            source = root / "broken.py"
            source.write_text("def run():\n    return 'old'\n", encoding="utf-8")
            response = f"""<modify_file path="{source}">
<<<< ORIGINAL
def run():
    return 'old'
====
def run(
    return 'new'
>>>>
</modify_file>"""

            result = apply_project_edit_agent_response(response, project_root=str(root))
            report = render_project_edit_agent_report(result)

            self.assertFalse(result.ok)
            self.assertEqual("preview_failed", result.status)
            self.assertTrue(any(
                not item["ok"] and item["command"] == "candidate:syntax"
                and Path(item["path"]).resolve() == source.resolve()
                for item in result.validation
            ), result.validation)
            self.assertIn("Python syntax validation failed", report)
            self.assertIn("broken.py, line 1", report)
            self.assertIn("Warnings / Errors:", report)
            self.assertEqual("def run():\n    return 'old'\n", source.read_text(encoding="utf-8"))

    def test_create_file_is_supported_and_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_change_history(tmp)
            root = Path(tmp)
            response = '''<create_file path="new_tool.py">
def created() -> bool:
    \"\"\"Return whether the generated tool was created successfully.

    :return: True when the tool was created.
    \"\"\"
    return True
</create_file>'''

            result = apply_project_edit_agent_response(response, project_root=str(root))
            report = render_project_edit_agent_report(result)

            self.assertTrue(result.ok)
            created = root / "new_tool.py"
            self.assertTrue(created.is_file())
            self.assertEqual("applied", result.status)
            self.assertIn(f"create {created.resolve()}", report)
            self.assertTrue(any(
                item["ok"] and item["command"] == "py_compile new_tool.py"
                for item in result.validation
            ), result.validation)
            self.assertIn("created", compile(created.read_bytes(), str(created), "exec").co_names)
            self.assertIn("No verified passing test run", report)

    def test_preview_rejects_unresolved_new_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            response = """<create_file path="broken_import_tool.py">
import package_that_does_not_exist_tech_connector

def build_report():
    \"\"\"Build the report.\"\"\"
    return package_that_does_not_exist_tech_connector.report()
</create_file>"""

            result = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertFalse(result.ok)
            self.assertTrue(any("could not be resolved" in error for error in result.errors))

    def test_preview_rejects_new_public_callable_without_docstring(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            response = """<create_file path="undocumented_tool.py">
def normalize_records(records):
    return list(records)
</create_file>"""

            result = preview_project_edit_agent_response(response, project_root=tmp)

            self.assertFalse(result.ok)
            self.assertTrue(any("docstrings" in error for error in result.errors))

    def test_whole_tool_preview_requires_and_accepts_focused_behavior_test(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_change_history(tmp)
            response_without_test = '''<create_file path="record_tool.py">
def normalize_records(records: list[str]) -> list[str]:
    \"\"\"Normalize records by trimming whitespace and removing empty values.

    :param records: Record values to normalize.
    :return: Normalized non-empty record values.
    \"\"\"
    return [value.strip() for value in records if value.strip()]
</create_file>'''
            prompt = "Create a reusable record normalization tool with working behavior."

            rejected = preview_project_edit_agent_response(
                response_without_test,
                project_root=tmp,
                request_prompt=prompt,
            )

            self.assertFalse(rejected.ok)
            self.assertTrue(any("focused test file" in error for error in rejected.errors))

            response_with_test = response_without_test + """
<create_file path="test_record_tool.py">
import unittest

from record_tool import normalize_records


class RecordToolTests(unittest.TestCase):
    def test_normalize_records_trims_and_drops_empty_values(self):
        self.assertEqual(["alpha", "beta"], normalize_records([" alpha ", "", "beta"]))


if __name__ == "__main__":
    unittest.main()
</create_file>"""
            accepted = preview_project_edit_agent_response(
                response_with_test,
                project_root=tmp,
                request_prompt=prompt,
            )

            self.assertTrue(accepted.ok, accepted.errors)
            self.assertTrue(all(item.get("ok") for item in accepted.validation))

            applied = apply_project_edit_agent_response(
                response_with_test,
                project_root=tmp,
                request_prompt=prompt,
            )
            self.assertTrue(applied.ok, applied.errors)
            self.assertTrue(any("Focused behavior tests passed" in item.get("message", "") for item in applied.validation))

    def test_preview_rejects_placeholder_test_that_discovers_zero_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            response = '''<create_file path="record_tool.py">
def normalize_records(records: list[str]) -> list[str]:
    \"\"\"Normalize records by trimming whitespace and removing empty values.

    :param records: Record values to normalize.
    :return: Normalized non-empty record values.
    \"\"\"
    return [value.strip() for value in records if value.strip()]
</create_file>
<create_file path="test_record_tool.py">
import unittest


class RecordToolTests(unittest.TestCase):
    pass
</create_file>'''

            result = preview_project_edit_agent_response(
                response,
                project_root=tmp,
                request_prompt="Create a reusable record normalization tool with working behavior and tests.",
            )

            self.assertFalse(result.ok)
            self.assertEqual("preview_failed", result.status)
            self.assertTrue(any(
                "test_record_tool.py" in error and "RecordToolTests" in error
                and "no substantive test methods" in error
                for error in result.errors
            ), result.errors)
            self.assertFalse((Path(tmp) / "record_tool.py").exists())
            self.assertFalse((Path(tmp) / "test_record_tool.py").exists())

    def test_preview_rejects_cross_file_import_failure_in_disposable_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            response = '''<create_file path="cycle_a.py">
from cycle_b import read_b


def read_a() -> object:
    """Read the A value.

    :return: Value read from the B module.
    """
    return read_b()
</create_file>
<create_file path="cycle_b.py">
from cycle_a import read_a


def read_b() -> object:
    """Read the B value.

    :return: Value read from the A module.
    """
    return read_a()
</create_file>
<create_file path="test_cycle.py">
import unittest

from cycle_a import read_a


class CycleTests(unittest.TestCase):
    def test_cycle_imports(self):
        self.assertTrue(callable(read_a))
</create_file>'''

            result = preview_project_edit_agent_response(
                response,
                project_root=tmp,
                request_prompt="Create a working multi-file cycle tool with behavior tests.",
            )

            self.assertFalse(result.ok)
            self.assertTrue(any("ImportError" in error for error in result.errors))

    def test_preview_rejects_dynamic_path_test_that_never_checks_expanduser(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            response = """<create_file path="task_tool.py">
import os


class TaskTool:
    \"\"\"Track tasks.\"\"\"

    def __init__(self, path=None):
        self.path = path or os.path.expanduser("~/tasks.json")
</create_file>
<create_file path="test_task_tool.py">
import unittest

from task_tool import TaskTool


class TaskToolTests(unittest.TestCase):
    def test_dynamic_default_path(self):
        tool = TaskTool("explicit.json")
        self.assertTrue(tool.path)
</create_file>"""

            result = preview_project_edit_agent_response(
                response,
                project_root=tmp,
                request_prompt=(
                    "Create TaskTool and add unittest coverage for dynamic default path."
                ),
            )

            self.assertFalse(result.ok)
            self.assertTrue(any("stronger behavioral proof" in error for error in result.errors))

    def test_preview_enforces_explicit_identifier_cleanup_and_public_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "task_tool.py"
            source.write_text(
                'def process_task(t):\n    """Process one task."""\n    return t\n',
                encoding="utf-8",
            )
            response = f"""<modify_file path="{source}">
<<<< ORIGINAL
def process_task(t):
    \"\"\"Process one task.\"\"\"
    return t
====
def process_task(t):
    \"\"\"Process one task.\"\"\"
    debug_cache_unused = []
    return t


def unrelated_helper():
    \"\"\"Return an unrelated value.\"\"\"
    return True
>>>>
</modify_file>"""

            result = preview_project_edit_agent_response(
                response,
                project_root=tmp,
                request_prompt=(
                    "Create process_task. Rename t to task. "
                    "Remove debug_cache_unused. Add useful docstrings."
                ),
            )

            self.assertFalse(result.ok)
            self.assertTrue(any("removed identifiers remain" in error for error in result.errors))
            self.assertTrue(any("renamed identifiers remain" in error for error in result.errors))
            self.assertTrue(any("Unrequested public callables" in error for error in result.errors))

    def test_apply_withholds_completion_when_generated_behavior_test_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._isolate_change_history(tmp)
            response = '''<create_file path="calculator_tool.py">
def add_values(left: int, right: int) -> int:
    """Return the sum of two integer values.

    :param left: Left integer value.
    :param right: Right integer value.
    :return: Sum of both values.
    """
    return left - right
</create_file>
<create_file path="test_calculator_tool.py">
import unittest

from calculator_tool import add_values


class CalculatorToolTests(unittest.TestCase):
    def test_add_values_returns_sum(self):
        self.assertEqual(5, add_values(2, 3))


if __name__ == "__main__":
    unittest.main()
</create_file>'''

            result = apply_project_edit_agent_response(
                response,
                project_root=tmp,
                request_prompt="Create a reusable calculator tool with working behavior.",
            )

            self.assertFalse(result.ok)
            self.assertEqual("preview_failed", result.status)
            self.assertTrue(any("FAILED" in error or "failed" in error.lower() for error in result.errors))

    def test_validate_project_edit_paths_reuses_python_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "checked.py"
            source.write_text("def checked():\n    return True\n", encoding="utf-8")

            result = validate_project_edit_paths([str(source)])

            self.assertEqual(1, len(result))
            self.assertTrue(result[0]["ok"])
            self.assertIn("py_compile checked.py", result[0]["command"])
