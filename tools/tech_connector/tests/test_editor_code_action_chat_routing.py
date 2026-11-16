from __future__ import annotations

from tech_connector.services.editor_code_action_service import resolve_existing_editor_action


def test_routes_unambiguous_existing_editor_actions():
    assert resolve_existing_editor_action("Analyze the current file for syntax errors") == "analyze"
    assert resolve_existing_editor_action("Please reformat this Python file") == "reformat"
    assert resolve_existing_editor_action("Format this", has_selection=True) == "reformat"
    assert resolve_existing_editor_action("Fix the quality issues in the open file") == "fix_quality"
    assert resolve_existing_editor_action("Fix these imports", has_selection=True) == "fix_quality"
    assert resolve_existing_editor_action("Clean up this file") == "fix_quality"
    assert resolve_existing_editor_action("Comment out the highlighted code") == "comment"


def test_does_not_intercept_broad_or_explanatory_requests():
    assert resolve_existing_editor_action("Format JSON returned by this API") == ""
    assert resolve_existing_editor_action("How should I format this file?") == ""
    assert resolve_existing_editor_action("Fix the application architecture") == ""
    assert resolve_existing_editor_action("Analyze this Maya scene") == ""
    assert resolve_existing_editor_action("Add explanatory comments here") == ""
