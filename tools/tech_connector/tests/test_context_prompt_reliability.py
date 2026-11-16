from __future__ import annotations

import pytest
from unittest.mock import patch

from reasoning_runtime.engine.request_context import RequestContext

from tech_connector.engine.request_engine import RequestEngine
from tech_connector.services.editor_action_context_service import (
    editor_action_context_from_source,
)
from tech_connector.services.prompt.prompt_execution_context_service import (
    gather_prompt_context_candidates,
)


EDITOR_FACTS = {
    "active_path": "C:/project/rig.py",
    "active_editor": {
        "path": "C:/project/rig.py",
        "cursor_line": 12,
        "cursor_column": 9,
        "selection_start_line": 11,
        "selection_end_line": 13,
        "selection_text": "broken_call()",
        "current_function": "repair",
        "current_class": "Rig",
        "imports": ["maya.cmds", "pathlib.Path"],
        "diagnostics": [{"line": 12, "message": "undefined name"}],
        "runtime_output": "Traceback: NameError: broken_call",
    },
}


@pytest.mark.parametrize(
    ("prompt", "reference"),
    [
        ("Explain this file", "that_file"),
        ("Review the current file", "that_file"),
        ("Analyze the active script", "that_file"),
        ("Summarize the open buffer", "that_file"),
        ("What functions are in this module?", "that_file"),
        ("Explain this function", "that_function"),
        ("Review the current method", "that_function"),
        ("How do I use the active callable?", "that_function"),
        ("Show the selected handler", "that_function"),
        ("Explain the function at the cursor", "that_function"),
        ("What does this function call?", "that_function"),
        ("Who calls this method?", "that_function"),
        ("Explain this class", "that_class"),
        ("Review the current class", "that_class"),
        ("Show the class at the cursor", "that_class"),
        ("Explain this selection", "editor_selection"),
        ("Review the current selection", "editor_selection"),
        ("Fix the highlighted code", "editor_selection"),
        ("Debug the selected block", "editor_selection"),
        ("Explain these selected lines", "editor_selection"),
        ("What is wrong here?", "cursor_location"),
        ("Explain the current line", "cursor_location"),
        ("Review the code under the cursor", "cursor_location"),
        ("Fix these errors", "editor_diagnostics"),
        ("Explain the current diagnostics", "editor_diagnostics"),
        ("Review the visible warnings", "editor_diagnostics"),
        ("Why is this error happening?", "editor_diagnostics"),
        ("Explain this traceback", "runtime_output"),
        ("Review the current console output", "runtime_output"),
        ("Debug the last exception", "runtime_output"),
        ("Explain the visible log output", "runtime_output"),
        ("Clean up these imports", "editor_imports"),
        ("Review the current imports", "editor_imports"),
        ("Explain the imports in this file", "editor_imports"),
    ],
)
def test_context_prompt_synonym_matrix(prompt, reference):
    _candidates, resolved = gather_prompt_context_candidates(
        prompt,
        {"primary_route": "project_search"},
        EDITOR_FACTS,
    )

    assert reference in resolved, prompt
    assert resolved[reference]["confidence"] == 1.0, prompt


@pytest.mark.parametrize(
    "prompt",
    [
        "Explain this",
        "Review this",
        "Fix this",
        "Debug this",
        "Analyze this",
        "Summarize this",
    ],
)
def test_generic_this_prefers_automatic_editor_selection(prompt):
    _candidates, resolved = gather_prompt_context_candidates(
        prompt,
        {"primary_route": "project_search"},
        EDITOR_FACTS,
    )

    assert resolved["editor_selection"]["value"] == "broken_call()"
    assert resolved["that_file"]["value"] == "C:/project/rig.py"


@pytest.mark.parametrize(
    ("prompt", "reference"),
    [
        ("Explain this function", "that_function"),
        ("Explain this class", "that_class"),
        ("Explain this file", "that_file"),
        ("Explain this traceback", "runtime_output"),
    ],
)
def test_explicit_context_noun_beats_incidental_selection(prompt, reference):
    _candidates, resolved = gather_prompt_context_candidates(
        prompt,
        {"primary_route": "project_search"},
        EDITOR_FACTS,
    )

    assert reference in resolved
    assert "editor_selection" not in resolved


def _context(tmp_path, prompt: str) -> RequestContext:
    path = tmp_path / "sample.py"
    source = '''class Rig:
    """Small test rig."""

    def helper(self, value):
        return value + 1

    def repair(self, value=1):
        """Repair the rig.

        :param value: repair amount
        :return: repaired value
        """
        return self.helper(value)


def run_repair():
    return Rig().repair()
'''
    path.write_text(source, encoding="utf-8")
    editor = editor_action_context_from_source(str(path), source, cursor_line=12)
    return RequestContext(
        text=prompt,
        current_file_path=str(path),
        project_roots=(str(tmp_path),),
        extras={"active_editor": editor},
    )


def test_active_function_context_supports_grounded_symbol_questions(tmp_path):
    engine = RequestEngine.__new__(RequestEngine)
    cases = {
        "Explain this function": ("Signature: `repair", "Calls project helpers"),
        "How do I use the current function?": ("Usage:", "repair("),
        "Who calls this function?": ("Callers found:", "run_repair"),
        "What does this function call?": ("Calls:", "self.helper"),
        "Show the signature of this function": ("Signature: `repair", "value"),
        "Show the implementation of this function": ("Implementation excerpt:", "return self.helper(value)"),
    }

    for prompt, expected in cases.items():
        result = engine._fast_contextual_symbol_inspection(_context(tmp_path, prompt))
        assert result is not None, prompt
        assert result.metadata["selected_callable"] == "Rig.repair", prompt
        assert all(value in result.text for value in expected), prompt


def test_active_class_context_resolves_from_cursor(tmp_path):
    engine = RequestEngine.__new__(RequestEngine)
    result = engine._fast_contextual_symbol_inspection(
        _context(tmp_path, "Explain this class")
    )

    assert result is not None
    assert result.metadata["selected_callable"] == "Rig"
    assert "Definition: `class Rig`" in result.text
    assert "Small test rig" in result.text


def test_repeated_cursor_context_reuses_bounded_python_symbol_index(tmp_path):
    path = str(tmp_path / "large.py")
    source = "import pathlib\n\nclass Rig:\n" + "".join(
        f"    def method_{index}(self):\n        return {index}\n"
        for index in range(600)
    )
    with patch(
        "tech_connector.services.editor_action_context_service.ast.parse",
        wraps=__import__("ast").parse,
    ) as parse:
        first = editor_action_context_from_source(path, source, cursor_line=4)
        second = editor_action_context_from_source(path, source, cursor_line=1202)

    assert parse.call_count == 1
    assert first["current_function"] == "method_0"
    assert second["current_function"] == "method_599"


@pytest.mark.parametrize(
    "prompt",
    [
        "Explain this",
        "What is wrong here?",
        "Review the highlighted code for bugs without changing it.",
    ],
)
def test_generic_editor_questions_bypass_broad_project_search(tmp_path, prompt):
    context = _context(tmp_path, prompt)
    source = context.extras["active_editor"]["buffer_text"]
    context.extras["active_editor"].update(
        {
            "selection_text": "return self.helper(value)",
            "selection_start_line": 12,
            "selection_end_line": 12,
            "diagnostics": [{"line": 12, "message": "example diagnostic"}],
        }
    )
    result = RequestEngine(progress=lambda _event: None).process(context)

    assert result.action == "send_raw"
    assert result.metadata["engine_path"] == "active_editor_context"
    assert "AUTHORITATIVE ACTIVE EDITOR CONTEXT" in result.prompt
    assert "return self.helper(value)" in result.prompt
    assert source in result.prompt
    assert prompt in result.prompt

