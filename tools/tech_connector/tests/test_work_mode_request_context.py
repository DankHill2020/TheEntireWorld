from __future__ import annotations

from types import SimpleNamespace

from tech_connector.engine.request_context import snapshot_from_window
from tech_connector.services.app_context_service import application_selection_context_label
from tech_connector.services.code_prompt_profile_service import CodePromptProfile
from tech_connector.services.editor_action_context_service import (
    capture_editor_action_context,
    editor_action_context_from_source,
    resolve_bound_editor,
)
from tech_connector.services.prompt.prompt_execution_context_service import (
    gather_prompt_context_candidates,
)


class _Cursor:
    def __init__(self, block=6):
        self.block = block

    def selectedText(self):
        return "broken_call()"

    def blockNumber(self):
        return self.block

    def positionInBlock(self):
        return 3

    def selectionStart(self):
        return 20

    def selectionEnd(self):
        return 33


class _Document:
    def __init__(self, editor=None):
        self.editor = editor

    def isModified(self):
        return True

    def revision(self):
        return 4

    def findBlock(self, position):
        text = self.editor.toPlainText() if self.editor is not None else ""
        return SimpleNamespace(blockNumber=lambda: text[:position].count("\n"))


class _Editor:
    def __init__(self, source="def run():\n    broken_call()\n", path="", cursor_block=6):
        self.source = source
        self.file_path = path
        self.cursor_block = cursor_block

    def textCursor(self):
        return _Cursor(self.cursor_block)

    def document(self):
        return _Document(self)

    def toPlainText(self):
        return self.source


class _ProblemItem:
    def text(self):
        return "E0602 line 2: undefined name 'broken_call'"

    def data(self, _role):
        return {"line": 2, "column": 5, "path": "C:/project/tool.py"}


class _Problems:
    def count(self):
        return 1

    def item(self, _index):
        return _ProblemItem()


class _Tabs:
    def currentIndex(self):
        return 1

    def tabText(self, _index):
        return "Editor"


def test_snapshot_carries_active_editor_app_scope_and_safe_edit_profile(tmp_path):
    active = tmp_path / "tool.py"
    window = SimpleNamespace(
        workspace_tabs=_Tabs(),
        current_file_path=str(active),
        open_editors={str(active): _Editor()},
        code_editor=_Editor(),
        editor_problems_list=_Problems(),
        settings={"open_files": [str(active)], "api_key": "must-not-leak"},
        attached_images=[],
        attached_files=[],
        project_roots=lambda: [tmp_path],
        selected_mcphost_model=lambda: "ollama:qwen3.5:4b",
        code_prompt_profile=lambda: CodePromptProfile(
            mode="edit",
            scope="project",
            permission="apply_after_review",
        ),
    )

    context = snapshot_from_window(window, "/Blender debug this file")

    assert context.current_file_path == str(active)
    assert context.selection_text == "broken_call()"
    assert context.extras["host_hint"] == "blender"
    assert context.extras["application_context"]["id"] == "blender"
    assert context.extras["active_editor"]["modified"] is True
    assert "broken_call" in context.extras["active_editor"]["buffer_text"]
    assert context.extras["active_editor"]["diagnostics"][0]["line"] == 2
    assert context.extras["edit_safety"]["has_unsaved_active_buffer"] is True
    assert "api_key" not in context.extras["settings"]
    assert context.extras["code_prompt_profile"]["permission"] == "apply_after_review"


def test_current_editor_file_and_explicit_attachment_keep_the_submitted_path(tmp_path):
    active = str(tmp_path / "active.py")
    attached = str(tmp_path / "attached.py")
    window = SimpleNamespace(current_file_path=active, open_editors={active: _Editor(path=active)},
                             settings={}, project_roots=lambda: [tmp_path])
    assert snapshot_from_window(window, "In the current Editor file, add a function `samplePose`").current_file_path == active
    window._pending_editor_prompt_context = editor_action_context_from_source(attached, "def samplePose(): pass")
    context = snapshot_from_window(window, "Explain this")
    assert context.current_file_path == attached
    assert context.extras["active_editor"]["explicitly_attached"] is True


def test_prompt_context_candidates_include_cross_app_debug_and_safety_state():
    candidates, resolved = gather_prompt_context_candidates(
        "debug this selection",
        {"primary_route": "target_discovery"},
        {
            "application_context": {
                "id": "maya",
                "name": "Maya",
                "category": "DCC",
                "mention_kinds": ["selection", "node"],
            },
            "application_selection": {
                "application": "maya",
                "provider": "maya",
                "selected_objects": [{"name": "wrist_ctrl", "object_type": "control"}],
                "selection_count": 1,
                "source": "cached_garden_workspace",
            },
            "active_editor": {
                "path": "C:/project/tool.py",
                "modified": True,
                "cursor_line": 7,
                "buffer_text": "def broken(:\n",
                "diagnostics": [{"line": 1, "message": "invalid syntax"}],
            },
            "edit_safety": {
                "allowed_roots": ["C:/project"],
                "permission": "review",
            },
        },
    )

    by_kind = {item["kind"]: item for item in candidates}
    assert resolved["application_context"]["value"] == "maya"
    assert by_kind["application_context"]["value"]["name"] == "Maya"
    assert by_kind["application_selection"]["value"]["selected_objects"][0]["name"] == "wrist_ctrl"
    assert by_kind["active_editor_state"]["value"]["modified"] is True
    assert by_kind["active_editor_state"]["value"]["diagnostics"][0]["line"] == 1
    assert by_kind["edit_safety"]["value"]["permission"] == "review"


def test_context_references_lock_active_editor_targets_without_a_live_session():
    editor = {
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
        "explicitly_attached": True,
    }
    cases = {
        "Explain the highlighted code": ("editor_selection", "broken_call()"),
        "Explain this function": ("that_function", "Rig.repair"),
        "Review this class": ("that_class", "Rig"),
        "What is wrong here?": ("cursor_location", {"path": "C:/project/rig.py", "line": 12, "column": 9}),
        "Fix these errors": ("editor_diagnostics", editor["diagnostics"]),
        "Explain this traceback": ("runtime_output", editor["runtime_output"]),
        "Clean up these imports": ("editor_imports", editor["imports"]),
        "Analyze this file": ("that_file", editor["path"]),
    }

    for prompt, (reference, expected) in cases.items():
        _candidates, resolved = gather_prompt_context_candidates(
            prompt,
            {"primary_route": "project_search"},
            {"active_path": editor["path"], "active_editor": editor},
        )
        assert resolved[reference]["value"] == expected, prompt
        assert resolved[reference]["confidence"] == 1.0, prompt


def test_this_file_prefers_active_editor_while_that_file_prefers_conversation():
    workspace = {
        "entities": {
            "file_1": {
                "entity_id": "file_1",
                "kind": "file",
                "ref": "C:/project/prior.py",
                "name": "prior.py",
            }
        },
        "primary_entities": {"file": "file_1"},
        "selected_entity_sets": {"file": ["file_1"]},
    }
    facts = {
        "active_path": "C:/project/active.py",
        "active_editor": {"path": "C:/project/active.py"},
        "conversation_workspace": workspace,
    }

    _candidates, current = gather_prompt_context_candidates(
        "Explain this file", {"primary_route": "project_search"}, facts
    )
    _candidates, prior = gather_prompt_context_candidates(
        "Explain that file", {"primary_route": "project_search"}, facts
    )

    assert current["that_file"]["value"] == "C:/project/active.py"
    assert prior["that_file"]["value"] == "C:/project/prior.py"


def test_application_context_does_not_block_active_file_reference_fallback():
    _candidates, resolved = gather_prompt_context_candidates(
        "Analyze this file",
        {"primary_route": "project_search"},
        {
            "active_path": "C:/project/tool.py",
            "application_context": {"id": "editor", "name": "Editor"},
        },
    )

    assert resolved["application_context"]["value"] == "editor"
    assert resolved["that_file"]["value"] == "C:/project/tool.py"


def test_editor_binding_tracks_symbol_and_survives_tab_switch_but_rejects_stale_buffer(tmp_path):
    first_path = str(tmp_path / "first.py")
    second_path = str(tmp_path / "second.py")
    first = _Editor(
        "class Rig:\n    def repair(self):\n        broken_call()\n",
        first_path,
        2,
    )
    second = _Editor("value = 2\n", second_path)
    window = SimpleNamespace(
        current_file_path=first_path,
        open_editors={first_path: first, second_path: second},
        code_editor=second,
    )

    binding = capture_editor_action_context(window)
    assert binding["path"] == first_path
    assert binding["current_function"] == "repair"
    assert binding["current_class"] == "Rig"
    assert binding["available_actions"] == [
        "analyze",
        "format",
        "fix_issues",
        "debug",
        "comment",
    ]

    window.current_file_path = second_path
    resolved, error = resolve_bound_editor(window, binding)
    assert resolved is first
    assert error == ""

    first.source += "# user changed the original tab\n"
    resolved, error = resolve_bound_editor(window, binding)
    assert resolved is None
    assert "changed after the request" in error


def test_headless_editor_binding_uses_same_symbol_and_fingerprint_contract(tmp_path):
    path = str(tmp_path / "rig.py")
    source = "import maya.cmds\n\nclass Rig:\n    def repair(self):\n        return maya.cmds.ls()\n"

    binding = editor_action_context_from_source(path, source, cursor_line=5)

    assert binding["schema"] == "tech_connector.editor_action_context.v1"
    assert binding["language"] == "python"
    assert binding["current_function"] == "repair"
    assert binding["current_class"] == "Rig"
    assert binding["imports"] == ["maya.cmds"]
    assert len(binding["buffer_fingerprint"]) == 64
    assert binding["buffer_text"] == source


def test_snapshot_infers_active_creative_app_and_cached_selection(tmp_path):
    active = str(tmp_path / "tool.py")
    editor = _Editor(path=active)
    garden = SimpleNamespace(
        active_dcc_view_provider="maya",
        selected_level_actor_proxies=lambda: [
            {"name": "root_ctrl", "native_id": "|rig|root_ctrl", "object_type": "control"}
        ],
    )
    window = SimpleNamespace(
        workspace_tabs=_Tabs(),
        current_file_path=active,
        open_editors={active: editor},
        code_editor=editor,
        editor_problems_list=_Problems(),
        settings={},
        attached_images=[],
        attached_files=[],
        project_roots=lambda: [tmp_path],
        selected_mcphost_model=lambda: "ollama:qwen3.5:4b",
        _garden_workspace_tab=garden,
    )

    context = snapshot_from_window(window, "modify the selected object")

    assert context.extras["host_hint"] == "maya"
    assert context.extras["application_context"]["id"] == "maya"
    assert context.extras["application_selection"]["selection_count"] == 1
    assert context.extras["application_selection"]["selected_objects"][0]["name"] == "root_ctrl"


def test_application_selection_context_label_is_specific_and_bounded():
    assert application_selection_context_label({}) == ""
    assert application_selection_context_label({
        "selected_objects": [{"name": "root_ctrl", "object_type": "control"}],
    }) == "Selected root_ctrl"
    assert application_selection_context_label({
        "selected_objects": [{"name": "root_ctrl"}, {"name": "hand_ctrl"}],
    }) == "Selected objects 2"
