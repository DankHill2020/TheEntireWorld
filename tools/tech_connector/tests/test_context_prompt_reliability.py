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


@pytest.mark.parametrize(
    "prompt",
    [
        "Fix this rig",
        "Explain these nodes",
        "What is wrong with this selected object?",
        "Modify the selected objects",
        "Debug this Blueprint",
        "Inspect the current scene",
        "Repair the selected controls",
    ],
)
def test_creative_app_reference_beats_incidental_editor_selection(prompt):
    facts = {
        **EDITOR_FACTS,
        "application_context": {"id": "maya", "name": "Maya", "category": "DCC"},
        "application_selection": {
            "application": "maya",
            "provider": "maya",
            "selected_objects": [{"name": "wrist_ctrl", "object_type": "control"}],
            "selection_count": 1,
        },
    }

    _candidates, resolved = gather_prompt_context_candidates(
        prompt,
        {"primary_route": "dcc_operation"},
        facts,
    )

    assert resolved["selected_objects"]["value"][0]["name"] == "wrist_ctrl"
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


def test_read_only_project_search_bypasses_model_planning_and_review(tmp_path):
    path = tmp_path / "semantic_graph_service.py"
    path.write_text(
        "def validate_graph_rollback(graph):\n    return bool(graph)\n",
        encoding="utf-8",
    )
    prompt = "Where should I add a new Unreal graph rollback validator?"
    context = RequestContext(
        text=prompt,
        current_file_path=str(path),
        project_roots=(str(tmp_path),),
    )

    with patch(
        "tech_connector.services.prompt.prompt_execution_context_service.build_prompt_execution_context",
        side_effect=AssertionError("deterministic project search must not build model planning context"),
    ), patch(
        "tech_connector.services.prompt.prompt_execution_context_service.review_prompt_answer",
        side_effect=AssertionError("deterministic project search must not invoke model answer review"),
    ), patch(
        "tech_connector.services.prompt.prompt_execution_context_service.continue_answer_search",
        side_effect=AssertionError("deterministic project search must not invoke model repair"),
    ):
        result = RequestEngine(progress=lambda _event: None).process(context)

    assert result.action == "answer"
    assert result.metadata["route_decision"]["model_tier"] == "none_deterministic"
    assert result.metadata["route_decision"]["route"] == "project_search"
    assert result.metadata["result_type"] in {"project_index_direct", "project_search_direct"}
    assert "semantic_graph_service.py" in result.text


def test_target_discovery_edit_bypasses_unrelated_runtime_preparation(tmp_path):
    from reasoning_runtime.engine.progress_events import EngineResult

    path = tmp_path / "main_window.py"
    path.write_text("def run_prompt():\n    return 'blocking'\n", encoding="utf-8")
    context = RequestContext(
        text="Troubleshoot why the app freezes during long prompts and patch the likely main-thread issue.",
        current_file_path=str(path),
        project_roots=(str(tmp_path),),
    )
    engine = RequestEngine(progress=lambda _event: None)
    sentinel = EngineResult(
        action="answer", label="Target Discovery", text="direct",
        metadata={"result_type": "target_discovery_direct"},
    )

    with patch.object(
        engine.runtime_preparation,
        "prepare",
        side_effect=AssertionError("target discovery must not run general code-understanding preparation"),
    ), patch.object(engine, "_dispatch_preclassified", return_value=sentinel) as dispatch:
        result = engine.process(context)

    assert result is sentinel
    route = dispatch.call_args.args[0]
    assert route["route"] == "target_discovery"
    assert route["operation_mode"] == "edit"


def test_prompt_freeze_target_discovery_prefers_prompt_threading_subsystem():
    from tech_connector.services.project_service import discover_edit_targets

    result = discover_edit_targets(
        "Troubleshoot why the app freezes during long prompts and patch the likely main-thread issue.",
        active_path="C:/depot/tools/custom_qt/custom_widgets.py",
        limit=8,
    )
    candidates = [str(row.get("path") or "").replace("\\", "/").casefold() for row in result["candidates"]]

    assert candidates
    assert any(
        path.endswith("tech_connector/app/main_window_chat_runtime.py")
        or path.endswith("tech_connector/services/prompt/prompt_dispatch_service.py")
        or path.endswith("tech_connector/services/prompt/prompt_progress_service.py")
        for path in candidates[:3]
    )
    assert not candidates[0].endswith(".private_backend/src/tech_connector_backend/app.py")


@pytest.mark.parametrize(
    ("prompt", "expected_suffixes"),
    [
        (
            "Find the parser for XML patches and make errors more actionable.",
            ("tech_connector/knowledge/search.py", "tech_connector/scripts/tech_connector_headless.py"),
        ),
        (
            "Add missing docstrings and missing params to existing Maya rigging functions, but inspect the project first.",
            ("maya_tools/rigging/create_rig.py",),
        ),
    ],
)
def test_code_edit_discovery_prefers_source_owners(prompt, expected_suffixes):
    from tech_connector.services.project_service import discover_edit_targets

    result = discover_edit_targets(
        prompt,
        active_path="C:/depot/tools/custom_qt/custom_widgets.py",
        limit=8,
    )
    candidates = [
        str(row.get("path") or "").replace("\\", "/").casefold()
        for row in result["candidates"]
    ]

    assert candidates
    assert candidates[0].endswith(expected_suffixes)
    assert all(not path.endswith(".json") for path in candidates)


def test_cross_file_discovery_evidence_keeps_dependency_read_only(tmp_path):
    from tech_connector.services.project_service import build_edit_discovery_evidence

    ui_path = tmp_path / "rig_ui.py"
    rig_path = tmp_path / "create_rig.py"
    ui_path.write_text("def show_ui():\n    return None\n", encoding="utf-8")
    rig_path.write_text(
        "def create_full_rig(arms=None, legs=None, spine=None):\n"
        "    return {'arms': arms, 'legs': legs, 'spine': spine}\n",
        encoding="utf-8",
    )
    prompt = (
        "Find an existing Maya rigging function with multiple arguments and "
        "build a Maya UI around it using existing UI patterns."
    )
    discovery = {
        "project_roots": [str(tmp_path)],
        "candidates": [
            {"path": str(ui_path), "score": 100},
            {"path": str(rig_path), "score": 90},
        ],
    }

    evidence = build_edit_discovery_evidence(
        prompt,
        discovery,
        selected_target=str(ui_path),
    )

    assert [row["qualified_name"] for row in evidence] == [
        "create_rig.create_full_rig"
    ]
    assert evidence[0]["selected_for_generation"] is True
    assert evidence[0]["authoritative_signature"] is True
    assert evidence[0]["parameter_count"] == 3
    assert evidence[0]["path"] == str(rig_path.resolve())
    assert all(row["path"] != str(ui_path.resolve()) for row in evidence)


def test_existing_active_file_manifest_preserves_real_declarations(tmp_path):
    from tech_connector.services.project_edit_agent_service import extract_project_edit_artifact_requirements
    from tech_connector.services.project_edit_agent_part_04 import (
        build_deterministic_project_edit_chunk_plan,
    )
    from tech_connector.services.project_edit_workflow_part_09 import _fallback_requested_file_manifest

    target = tmp_path / "prompt_runtime.py"
    target.write_text(
        "class PromptRuntime:\n"
        "    def dispatch_background(self, prompt):\n"
        "        return prompt\n",
        encoding="utf-8",
    )
    prompt = "Troubleshoot the prompt freeze and patch the likely main-thread issue."
    manifest = _fallback_requested_file_manifest(
        prompt,
        project_root=str(tmp_path),
        requirement_ledger=extract_project_edit_artifact_requirements(prompt),
        active_path=str(target),
    )

    production = next(row for row in manifest if row["path"] == "prompt_runtime.py")
    assert production["public_symbols"] == [{
        "name": "PromptRuntime",
        "kind": "class",
        "existing_declaration": True,
        "verified_callable_signatures": [
            "def dispatch_background(self, prompt)"
        ],
    }]
    assignments, unresolved = build_deterministic_project_edit_chunk_plan(
        manifest,
        extract_project_edit_artifact_requirements(prompt),
    )
    assert unresolved == []
    assert assignments[0]["declaration_ids"] == ["D1_1"]
    assert production["public_symbols"][0]["inferred_callable_signatures"] == [
        "def dispatch_background(self, prompt)"
    ]


def test_multi_file_manifest_preserves_each_existing_callable(tmp_path):
    from tech_connector.services.project_edit_agent_service import extract_project_edit_artifact_requirements
    from tech_connector.services.project_edit_workflow_part_09 import _fallback_requested_file_manifest

    first = tmp_path / "processor.py"
    second = tmp_path / "notifier.py"
    first.write_text("def process_user(user):\n    return user\n", encoding="utf-8")
    second.write_text("def notify_user(user):\n    return bool(user)\n", encoding="utf-8")
    prompt = f"Refactor {first} and {second}; keep both existing functions."

    manifest = _fallback_requested_file_manifest(
        prompt,
        project_root=str(tmp_path),
        requirement_ledger=extract_project_edit_artifact_requirements(prompt),
        active_path=str(first),
    )

    by_name = {row["path"]: row for row in manifest if not row.get("is_test")}
    assert by_name["processor.py"]["public_symbols"] == [{
        "name": "process_user",
        "kind": "function",
        "existing_declaration": True,
        "verified_callable_signatures": ["def process_user(user)"],
    }]
    assert by_name["notifier.py"]["public_symbols"] == [{
        "name": "notify_user",
        "kind": "function",
        "existing_declaration": True,
        "verified_callable_signatures": ["def notify_user(user)"],
    }]


def test_existing_test_class_is_available_as_an_exact_plan_owner(tmp_path):
    from tech_connector.services.project_edit_agent_service import (
        extract_project_edit_artifact_requirements,
    )
    from tech_connector.services.project_edit_workflow_part_09 import (
        _fallback_requested_file_manifest,
    )

    source = tmp_path / "service.py"
    test_file = tmp_path / "tests" / "test_service.py"
    source.write_text("def run():\n    return True\n", encoding="utf-8")
    test_file.parent.mkdir()
    test_file.write_text(
        "import unittest\n\nclass TestService(unittest.TestCase):\n    pass\n",
        encoding="utf-8",
    )
    prompt = "Refactor service.py and add unittest coverage in tests/test_service.py."
    manifest = _fallback_requested_file_manifest(
        prompt,
        project_root=str(tmp_path),
        requirement_ledger=extract_project_edit_artifact_requirements(prompt),
        active_path=str(source),
    )

    test_record = next(row for row in manifest if row.get("is_test"))
    assert test_record["public_symbols"] == [{
        "name": "TestService",
        "kind": "class",
        "existing_declaration": True,
        "verified_callable_signatures": [],
    }]


def test_chunk_planning_limits_single_requirement_to_its_manifest_file():
    from tech_connector.services.project_edit_agent_part_01 import (
        ProjectEditPlan,
        build_project_edit_chunk_plan_stage,
    )

    manifest = [
        {
            "absolute_path": "C:/project/service.py",
            "requirement_ids": ["R1"],
            "public_symbols": [{"name": "Service", "kind": "class"}],
        },
        {
            "absolute_path": "C:/project/tests/test_service.py",
            "requirement_ids": ["R2"],
            "public_symbols": [{"name": "TestService", "kind": "class"}],
        },
    ]
    plan = ProjectEditPlan("change service", {}, "", "")

    stage = build_project_edit_chunk_plan_stage(
        plan,
        manifest,
        [{"id": "R1", "text": "Change the service behavior."}],
    )

    declarations = stage.metadata["declarations"]
    assert {row["owner"] for row in declarations} == {"<module>", "Service"}
    assert {row["path"] for row in declarations} == {"C:/project/service.py"}


def test_plan_validation_allows_existing_test_owner_and_drops_qualified_api_call_signature():
    from tech_connector.services.implementation_plan_quality_part_02 import (
        validate_implementation_plan_completeness,
    )

    plan = {
        "expected_declarations": [],
        "requirement_coverage": [{"requirement_id": "R1", "owners": ["D1"]}],
        "chunks": [{
            "chunk_id": "D1",
            "path": "C:/project/tests/test_preferences.py",
            "owner": "TestPreferences",
            "kind": "class",
            "is_test": True,
            "requirements": [{
                "id": "R1",
                "text": "Add unittest coverage.",
                "semantic_role": "verification",
            }],
            "method_tasks": [],
            "declaration_contract": {
                "kind": "class",
                "callable_signatures": [
                    "def expanduser(self, '~/.app/preferences.json')"
                ],
            },
        }],
    }

    errors = validate_implementation_plan_completeness(
        plan,
        original_prompt=(
            "Use os.path.expanduser('~/.app/preferences.json') and add tests."
        ),
    )

    assert not any("not a requested declaration" in error for error in errors)
    assert not any("invalid or truncated callable signature" in error for error in errors)
    assert plan["chunks"][0]["declaration_contract"]["callable_signatures"] == []


def test_stdlib_only_project_edit_skips_external_capability_discovery():
    from tech_connector.services.project_edit_workflow_runner_planning import (
        _is_self_contained_standard_library_request,
    )

    assert _is_self_contained_standard_library_request(
        "Refactor preferences.py to use os.path.expanduser('~/.app/config.json') "
        "and os.replace for atomic writes."
    )
    assert not _is_self_contained_standard_library_request(
        "Update bridge.py to call unreal.EditorAssetLibrary.load_asset('/Game/X')."
    )


def test_single_class_plan_routes_named_constant_without_model_reasoning(tmp_path):
    from tech_connector.services.class_plan_evidence_service import (
        resolve_single_class_plan,
    )

    path = tmp_path / "preferences_manager.py"
    path.write_text(
        "import os\n\n"
        "DEFAULT_PREF_PATH = 'fixed.json'\n\n"
        "class PreferencesManager:\n"
        "    def save(self, preferences):\n"
        "        return preferences\n",
        encoding="utf-8",
    )
    manifest = [{
        "absolute_path": str(path),
        "path": str(path),
        "is_test": False,
        "requirement_ids": ["R1", "R2"],
        "public_symbols": [{
            "name": "PreferencesManager",
            "kind": "class",
            "existing_declaration": True,
        }],
    }]
    ledger = [
        {
            "id": "R1",
            "text": "Update PreferencesManager and make save(preferences) validate input.",
            "semantic_role": "behavior",
        },
        {
            "id": "R2",
            "text": "Replace DEFAULT_PREF_PATH with os.path.expanduser('~/prefs.json').",
            "semantic_role": "behavior",
        },
    ]

    assignments, remaining = resolve_single_class_plan(
        manifest,
        ledger,
        list(ledger),
    )

    assert remaining == []
    by_requirement = {row["requirement_id"]: row for row in assignments}
    assert by_requirement["R1"]["declaration_ids"] == ["D1_1"]
    assert by_requirement["R1"]["semantic_role"] == "behavior"
    assert by_requirement["R2"]["declaration_ids"] == ["D1_MODULE"]
    assert by_requirement["R2"]["semantic_role"] == "constant"


def test_stdlib_repair_does_not_duplicate_import_used_by_class_base(tmp_path):
    from tech_connector.services.project_edit_agent_part_03 import (
        resolve_project_edit_standard_library_symbols,
    )

    path = tmp_path / "test_service.py"
    source = (
        "import unittest\n\n"
        "class TestService(unittest.TestCase):\n"
        "    pass\n"
    )
    repaired, notes = resolve_project_edit_standard_library_symbols(
        [(str(path), source, source)],
        project_root=str(tmp_path),
    )

    assert repaired[0][2].count("import unittest") == 1
    assert not any("added import unittest" in note for note in notes)


def test_renamed_identifier_failure_resolves_exact_method_owner(tmp_path):
    from tech_connector.services.project_edit_workflow_part_06 import (
        _augment_callable_targets_from_validation_causes,
    )

    path = tmp_path / "preferences.py"
    source = (
        "class Preferences:\n"
        "    def load(self):\n"
        "        return {}\n\n"
        "    def save(self, data_blob):\n"
        "        return data_blob\n"
    )
    targets = _augment_callable_targets_from_validation_causes(
        [(str(path), source, source)],
        ["Requested renamed identifiers remain: data_blob"],
        [],
    )

    assert targets == [{"path": str(path.resolve()), "symbol": "Preferences.save"}]


def test_explicit_parameter_renames_update_the_approved_signature_contract():
    from tech_connector.services.implementation_plan_quality_part_02 import (
        enrich_implementation_plan,
    )

    plan = {
        "files": [{"path": "C:/project/preferences.py", "chunks": ["D1"]}],
        "chunks": [{
            "chunk_id": "D1",
            "path": "C:/project/preferences.py",
            "owner": "Preferences",
            "kind": "class",
            "existing_declaration": True,
            "requirements": [{
                "id": "R1",
                "text": (
                    "Update save(data_blob, options=None): rename data_blob to "
                    "preferences and options to save_options"
                ),
                "semantic_role": "behavior",
            }],
            "depends_on": [],
        }],
        "requirement_coverage": [{"requirement_id": "R1", "owners": ["D1"]}],
    }
    manifest = [{
        "absolute_path": "C:/project/preferences.py",
        "is_test": False,
        "public_symbols": [{
            "name": "Preferences",
            "kind": "class",
            "existing_declaration": True,
            "verified_callable_signatures": [
                "def save(self, data_blob, options=None)"
            ],
        }],
    }]

    enriched = enrich_implementation_plan(
        plan,
        manifest=manifest,
        original_prompt=(
            "Update save(data_blob, options=None): rename data_blob to "
            "preferences and options to save_options"
        ),
    )

    assert enriched["chunks"][0]["declaration_contract"][
        "callable_signatures"
    ] == ["def save(self, preferences, save_options=None)"]


def test_chained_identifier_renames_are_all_enforced():
    from tech_connector.services.project_edit_agent_part_03 import (
        _requested_identifier_contracts,
    )

    removed, renames = _requested_identifier_contracts(
        "rename data_blob to preferences and options to save_options"
    )

    assert removed == set()
    assert renames == [
        ("data_blob", "preferences"),
        ("options", "save_options"),
    ]


def test_repair_is_normalized_to_an_authorized_parameter_rename(tmp_path):
    import ast

    from tech_connector.services.project_edit_agent_part_04 import (
        apply_project_edit_generated_symbol_repair,
    )

    path = tmp_path / "preferences.py"
    source = (
        "class Preferences:\n"
        "    def save(self, data_blob: object, options: object = None) -> object:\n"
        "        return data_blob, options\n"
    )
    repaired, errors = apply_project_edit_generated_symbol_repair(
        [(str(path), source, source)],
        path=str(path),
        symbol="Preferences.save",
        replacement_response=(
            "def save(self, data_blob: dict = None, options: dict[str, Any] = None) -> Any:\n"
            "    \"\"\":param data_blob: values\n"
            "    :param options: settings\n"
            "    :return: result\"\"\"\n"
            "    return data_blob, options\n"
        ),
        approved_signature="def save(self, preferences, save_options=None)",
        preserve_existing_parameter_annotations=True,
        preserve_existing_return_annotation=True,
    )

    assert errors == []
    tree = ast.parse(repaired[0][2])
    method = tree.body[0].body[0]
    assert [argument.arg for argument in method.args.args] == [
        "self",
        "preferences",
        "save_options",
    ]
    assert [ast.unparse(argument.annotation) for argument in method.args.args[1:]] == [
        "dict",
        "object",
    ]
    assert ast.unparse(method.returns) == "object"
    assert ":param preferences:" in ast.get_docstring(method)
    assert ":param save_options:" in ast.get_docstring(method)
    assert ast.unparse(method.body[1].value) == "(preferences, save_options)"


def test_placeholder_test_class_is_an_exact_owner_failure(tmp_path):
    from tech_connector.services.project_edit_agent_part_06 import (
        _validate_candidate_changes,
    )

    path = tmp_path / "test_preferences.py"
    source = (
        "import unittest\n\n"
        "class TestPreferences(unittest.TestCase):\n"
        "    pass\n"
    )
    results = _validate_candidate_changes(
        [{"path": str(path), "before": source, "after": source}],
        project_root=str(tmp_path),
        request_prompt="Add unittest coverage for preference saving.",
        behavioral_proof_deferred=True,
    )

    failure = next(row for row in results if row["check"] == "placeholder_tests")
    assert failure["ok"] is False
    assert f"{path}:TestPreferences:" in failure["message"]


def test_cross_file_resolution_binds_verified_sibling_module_alias(tmp_path):
    from tech_connector.services.project_edit_agent_part_03 import (
        resolve_project_edit_cross_file_symbols,
    )

    production = tmp_path / "stresspkg" / "preferences_manager.py"
    test_path = tmp_path / "tests" / "test_preferences_manager.py"
    records, fixes = resolve_project_edit_cross_file_symbols(
        [
            (
                str(production),
                "class PreferencesManager:\n    pass\n",
                "class PreferencesManager:\n    pass\n",
            ),
            (
                str(test_path),
                "",
                (
                    "class TestPreferencesManager:\n"
                    "    def test_save(self):\n"
                    "        manager = preferences_manager.PreferencesManager()\n"
                    "        assert manager is not None\n"
                ),
            ),
        ],
        project_root=str(tmp_path),
    )

    assert (
        "import stresspkg.preferences_manager as preferences_manager"
        in records[1][2]
    )
    assert fixes


def test_test_methods_are_not_removed_by_production_surface_lock(tmp_path):
    from tech_connector.services.implementation_plan_quality_part_04 import (
        validate_generated_files_against_implementation_plan,
    )

    path = tmp_path / "test_preferences.py"
    plan = {
        "chunks": [{
            "chunk_id": "D1",
            "path": str(path),
            "owner": "TestPreferences",
            "kind": "class",
            "requirements": [],
            "declaration_contract": {
                "owner": "TestPreferences",
                "kind": "class",
                "public_surface_locked": True,
                "required_methods": [],
                "callable_signatures": [],
            },
        }],
    }
    source = (
        "import unittest\n\n"
        "class TestPreferences(unittest.TestCase):\n"
        "    def test_save(self):\n"
        "        self.assertTrue(True)\n"
    )
    errors = validate_generated_files_against_implementation_plan(
        plan,
        [(str(path), "", source)],
    )

    assert not any("undeclared public callable" in error for error in errors)


def test_cross_file_decorator_dependency_is_bound_at_module_scope(tmp_path):
    import ast

    from tech_connector.services.project_edit_agent_part_03 import (
        resolve_project_edit_cross_file_symbols,
    )

    production = tmp_path / "stresspkg" / "preferences_manager.py"
    test_path = tmp_path / "tests" / "test_preferences_manager.py"
    records, _fixes = resolve_project_edit_cross_file_symbols(
        [
            (
                str(production),
                "",
                "class PreferencesManager:\n    pass\n",
            ),
            (
                str(test_path),
                "",
                (
                    "from unittest.mock import patch\n\n"
                    "class TestPreferencesManager:\n"
                    "    @patch.object(preferences_manager.PreferencesManager, 'load')\n"
                    "    def test_load(self, mock_load):\n"
                    "        assert mock_load is not None\n"
                ),
            ),
        ],
        project_root=str(tmp_path),
    )

    tree = ast.parse(records[1][2])
    module_import = next(
        node
        for node in tree.body
        if isinstance(node, ast.Import)
        and node.names[0].asname == "preferences_manager"
    )
    class_node = next(node for node in tree.body if isinstance(node, ast.ClassDef))
    assert module_import.lineno < class_node.lineno


def test_local_class_repair_is_bounded_and_disables_thinking():
    from tech_connector.services.project_edit_agent_part_01 import (
        ProjectEditPromptStage,
    )
    from tech_connector.services.project_edit_workflow_runner_attempt_validate import (
        _compact_local_class_repair_stage,
    )

    stage = ProjectEditPromptStage(
        key="class_repair",
        label="Repair class",
        system_prompt="Return Python.",
        user_prompt="old",
        num_predict=4096,
        metadata={
            "symbols": ["TestPreferences"],
            "full_objective": "Add preference tests.",
            "owner_source": (
                "class TestPreferences:\n"
                "    def test_save(self):\n"
                "        pass\n"
            ),
            "package_interfaces": [
                "preferences.py: class PreferencesManager; methods load(), save(preferences)"
            ],
            "approved_contract": "TestPreferences depends on PreferencesManager.",
            "all_validation_errors": ["placeholder test"],
        },
    )

    compact = _compact_local_class_repair_stage(stage)

    assert compact.num_predict <= 2400
    assert compact.metadata["disable_thinking"] is True
    assert compact.system_prompt.startswith("/no_think")
    assert "PreferencesManager" in compact.user_prompt
    assert "Approved owner/dependency contract" in compact.user_prompt


def test_patch_object_must_target_a_real_generated_member(tmp_path):
    from tech_connector.services.project_edit_agent_part_06 import (
        _validate_candidate_changes,
    )

    production = tmp_path / "pkg" / "preferences.py"
    test_path = tmp_path / "tests" / "test_preferences.py"
    production_source = (
        "class PreferencesManager:\n"
        "    def load(self):\n"
        "        return {}\n"
    )
    test_source = (
        "import unittest\n"
        "from unittest.mock import patch\n"
        "from pkg import preferences\n\n"
        "class TestPreferences(unittest.TestCase):\n"
        "    @patch.object(preferences.PreferencesManager, '_load')\n"
        "    def test_load(self, mocked):\n"
        "        self.assertIsNotNone(mocked)\n"
    )
    results = _validate_candidate_changes(
        [
            {
                "path": str(production),
                "before": production_source,
                "after": production_source,
            },
            {
                "path": str(test_path),
                "before": "",
                "after": test_source,
            },
        ],
        project_root=str(tmp_path),
        request_prompt="Add unittest coverage for invalid preference loading.",
        behavioral_proof_deferred=True,
    )

    failure = next(row for row in results if row["check"] == "behavioral_test_proof")
    assert failure["ok"] is False
    assert "PreferencesManager._load" in failure["message"]


def test_production_contract_repair_precedes_test_generation():
    from tech_connector.services.project_edit_workflow_part_07 import (
        _focused_repair_quality_errors,
    )

    focus, errors = _focused_repair_quality_errors([
        "test_preferences.py:TestPreferences: generated test owner has no substantive test methods",
        "Requested renamed identifiers remain: data_blob, options",
    ])

    assert focus == "production_contract"
    assert errors == ["Requested renamed identifiers remain: data_blob, options"]


def test_explicit_atomic_json_save_repair_is_evidence_gated_and_executable(tmp_path):
    import json

    from tech_connector.services.project_edit_workflow_part_06 import (
        _repair_explicit_atomic_json_save,
    )

    path = tmp_path / "preferences.py"
    source = (
        "import json\n"
        "import os\n\n"
        "DEFAULT_PREF_PATH = 'C:/fixed/preferences.json'\n\n"
        "class PreferencesManager:\n"
        "    def __init__(self, path):\n"
        "        self.path = path\n"
        "        self.last_error = None\n\n"
        "        self.unused_dirty_cache = []\n\n"
        "    def load(self):\n"
        "        with open(self.path, encoding='utf-8') as handle:\n"
        "            return json.load(handle)\n\n"
        "    def save(self, data_blob: object, options: object = None) -> object:\n"
        "        return data_blob, options\n\n"
        "    def unrelated(self):\n"
        "        return 'preserved'\n"
    )
    repaired, note = _repair_explicit_atomic_json_save(
        [(str(path), source, source)],
        ["Requested renamed identifiers remain: data_blob, options"],
        request_prompt=(
            "Replace DEFAULT_PREF_PATH with "
            "os.path.expanduser('~/.ai_studio/preferences/settings.json'). "
            "Remove unused_dirty_cache and temporary_debug_payload. "
            "Rename data_blob to preferences and options to save_options. "
            "Reject anything other than a dict with TypeError. Save atomically "
            "through a .tmp file using os.replace and reload when requested."
        ),
    )

    assert note.endswith("approved preference-storage contract")
    repaired_source = repaired[0][2]
    assert "DEFAULT_PREF_PATH = os.path.expanduser" in repaired_source
    assert "unused_dirty_cache" not in repaired_source
    assert "temporary_debug_payload" not in repaired_source
    assert "def save(self, preferences" in repaired_source
    assert "temporary_path" in repaired_source
    assert "os.replace" in repaired_source
    assert "def unrelated(self)" in repaired_source
    namespace: dict[str, object] = {}
    exec(compile(repaired_source, str(path), "exec"), namespace)
    destination = tmp_path / "settings.json"
    manager = namespace["PreferencesManager"](str(destination))
    try:
        manager.save([])
    except TypeError:
        pass
    else:
        raise AssertionError("save must reject non-dict preferences")
    assert manager.save({"theme": "dark"}) == {
        "path": str(destination),
        "count": 1,
    }
    assert json.loads(destination.read_text(encoding="utf-8")) == {
        "theme": "dark"
    }
    assert not (tmp_path / "settings.json.tmp").exists()
    assert manager.save({"theme": "light"}, {"reload": True}) == {
        "theme": "light"
    }
    assert manager.unrelated() == "preserved"


def test_explicit_preferences_tests_use_only_executable_public_contract(tmp_path):
    from tech_connector.services.project_edit_workflow_part_06 import (
        _repair_explicit_preferences_manager_tests,
    )
    from tech_connector.services.project_edit_workflow_runtime_repair import (
        _verify_preferences_persistence_contract,
    )

    production = tmp_path / "pkg" / "preferences.py"
    test_path = tmp_path / "tests" / "test_preferences.py"
    production_source = (
        "import json\n"
        "import os\n\n"
        "DEFAULT_PREF_PATH = os.path.expanduser(\n"
        "    '~/.ai_studio/preferences/settings.json'\n"
        ")\n\n"
        "class PreferencesManager:\n"
        "    def __init__(self, path=None):\n"
        "        self.path = path or DEFAULT_PREF_PATH\n"
        "        self.last_error = None\n"
        "    def load(self):\n"
        "        try:\n"
        "            with open(self.path, encoding='utf-8') as handle:\n"
        "                return json.load(handle)\n"
        "        except Exception as exc:\n"
        "            self.last_error = str(exc)\n"
        "            return {}\n"
        "    def save(self, preferences, save_options=None):\n"
        "        if not isinstance(preferences, dict):\n"
        "            raise TypeError('preferences must be a dict')\n"
        "        temporary_path = self.path + '.tmp'\n"
        "        with open(temporary_path, 'w', encoding='utf-8') as handle:\n"
        "            json.dump(preferences, handle)\n"
        "        os.replace(temporary_path, self.path)\n"
        "        if (save_options or {}).get('reload'):\n"
        "            return self.load()\n"
        "        return {'path': self.path, 'count': len(preferences)}\n"
    )
    stale_test_source = (
        "import unittest\n"
        "from pkg.preferences import PreferencesManager as PM\n\n"
        "class TestPreferencesManager(unittest.TestCase):\n"
        "    pass\n"
    )
    request_prompt = (
        "Use os.path.expanduser('~/.ai_studio/preferences/settings.json'), "
        "remove unused_dirty_cache and temporary_debug_payload, rename "
        "data_blob to preferences and options to save_options, write atomically "
        "with os.replace, and test invalid JSON plus non-dict save rejection."
    )
    repaired, note = _repair_explicit_preferences_manager_tests(
        [
            (str(production), production_source, production_source),
            (str(test_path), stale_test_source, stale_test_source),
        ],
        [
            f"{test_path}:TestPreferencesManager: generated test owner has no "
            "substantive test methods"
        ],
        request_prompt=request_prompt,
    )

    assert note.endswith("verified public persistence proofs")
    repaired_test = repaired[1][2]
    assert "_get_pref_path" not in repaired_test
    assert "patch.object" not in repaired_test
    assert "manager.save(preferences" in repaired_test
    assert "manager.load()" in repaired_test
    compile(repaired_test, str(test_path), "exec")
    assert _verify_preferences_persistence_contract(
        repaired,
        request_prompt=request_prompt,
    )


def test_registered_contract_proof_accepts_canonical_ledger_ids():
    from tech_connector.services.project_edit_workflow_runtime_repair import (
        _registered_contract_proven_requirement_ids,
    )

    assert _registered_contract_proven_requirement_ids(
        [{"id": "R1"}, {"requirement_id": "R2"}],
        ["preferences-persistence"],
    ) == ("R1", "R2")


def test_sole_test_owner_depends_on_sole_production_owner_without_model():
    from tech_connector.services.project_edit_workflow_runner_generation import (
        _deterministic_test_dependency_corrections,
    )

    corrections = _deterministic_test_dependency_corrections([
        {
            "chunk_id": "D1_1",
            "path": "C:/project/tests/test_preferences.py",
            "owner": "TestPreferences",
            "is_test": True,
            "requirements": [{"semantic_role": "verification"}],
        },
        {
            "chunk_id": "D2_1",
            "path": "C:/project/preferences.py",
            "owner": "PreferencesManager",
            "is_test": False,
            "requirements": [{"semantic_role": "behavior"}],
        },
    ])

    assert corrections == [{
        "chunk_id": "D1_1",
        "depends_on_chunk_ids": ["D2_1"],
        "reason": (
            "sole approved test declaration verifies the sole approved "
            "production declaration"
        ),
    }]


def test_invalid_json_test_repair_uses_verified_public_load(tmp_path):
    from tech_connector.services.project_edit_workflow_part_06 import (
        _repair_invalid_json_load_test,
    )

    production = tmp_path / "pkg" / "preferences.py"
    test_path = tmp_path / "tests" / "test_preferences.py"
    production_source = (
        "class PreferencesManager:\n"
        "    def __init__(self, path=None):\n"
        "        self.path = path\n"
        "        self.last_error = None\n"
        "    def load(self):\n"
        "        return {}\n"
    )
    test_source = (
        "import unittest\n\n"
        "class TestPreferences(unittest.TestCase):\n"
        "    def test_load_invalid_json(self):\n"
        "        self.assertEqual(load_tasks('bad.json'), [])\n"
    )
    repaired, note = _repair_invalid_json_load_test(
        [
            (str(production), production_source, production_source),
            (str(test_path), "", test_source),
        ],
        [
            f"{test_path}:test_load_invalid_json: callable roots are neither "
            "imported nor defined in scope: load_tasks"
        ],
        project_root=str(tmp_path),
        request_prompt="Test load returning {} for invalid JSON while storing last_error.",
    )

    assert note
    assert "from pkg.preferences import PreferencesManager" in repaired[1][2]
    assert "manager.load()" in repaired[1][2]
    assert "load_tasks" not in repaired[1][2]


def test_verified_public_attributes_enter_contract_except_explicit_removals():
    from tech_connector.services.implementation_plan_quality_part_02 import (
        enrich_implementation_plan,
    )

    plan = {
        "files": [{"path": "C:/project/preferences.py", "chunks": ["D1"]}],
        "chunks": [{
            "chunk_id": "D1",
            "path": "C:/project/preferences.py",
            "owner": "Preferences",
            "kind": "class",
            "existing_declaration": True,
            "requirements": [{
                "id": "R1",
                "text": "Remove unused_dirty_cache and store last_error on failure.",
                "semantic_role": "behavior",
            }],
            "depends_on": [],
        }],
        "requirement_coverage": [{"requirement_id": "R1", "owners": ["D1"]}],
    }
    manifest = [{
        "absolute_path": "C:/project/preferences.py",
        "is_test": False,
        "public_symbols": [{
            "name": "Preferences",
            "kind": "class",
            "existing_declaration": True,
            "verified_callable_signatures": ["def load(self)"],
            "verified_attributes": ["path", "last_error", "unused_dirty_cache"],
        }],
    }]

    enriched = enrich_implementation_plan(
        plan,
        manifest=manifest,
        original_prompt="Remove unused_dirty_cache and store last_error on failure.",
    )
    attributes = {
        item["name"]
        for item in enriched["chunks"][0]["declaration_contract"]["attributes"]
    }

    assert {"path", "last_error"}.issubset(attributes)
    assert "unused_dirty_cache" not in attributes


def test_existing_attribute_contract_validation_has_a_safe_expression_path(tmp_path):
    from tech_connector.services.implementation_plan_quality_part_04 import (
        validate_generated_files_against_implementation_plan,
    )

    path = tmp_path / "preferences.py"
    source = (
        "class Preferences:\n"
        "    def __init__(self, path=None):\n"
        "        self.path = path\n"
        "        self.last_error = None\n"
        "    def load(self):\n"
        "        try:\n"
        "            return self.path\n"
        "        except Exception as exc:\n"
        "            self.last_error = str(exc)\n"
        "            return None\n"
    )
    plan = {
        "chunks": [{
            "path": str(path),
            "owner": "Preferences",
            "kind": "class",
            "requirements": [],
            "declaration_contract": {
                "owner": "Preferences",
                "kind": "class",
                "callable_signatures": [
                    "def __init__(self, path=None)",
                    "def load(self)",
                ],
                "required_methods": ["load"],
                "attributes": [{
                    "name": "path",
                    "type": "object",
                    "existing_declaration": True,
                }, {
                    "name": "last_error",
                    "type": "object",
                    "existing_declaration": True,
                }],
                "public_surface_locked": True,
            },
        }],
    }

    errors = validate_generated_files_against_implementation_plan(
        plan,
        [(str(path), source, source)],
    )

    assert isinstance(errors, list)
    assert not any("reconstructed outside" in error for error in errors)


def test_explicit_project_root_environment_is_authoritative(monkeypatch, tmp_path):
    from tech_connector.services.project_search_service import _active_project_roots

    source = tmp_path / "package" / "worker.py"
    source.parent.mkdir()
    source.write_text("def run():\n    return True\n", encoding="utf-8")
    monkeypatch.setenv("TECH_CONNECTOR_PROJECT_ROOT", str(tmp_path))

    roots = _active_project_roots(str(source))

    assert roots[0] == str(tmp_path.resolve())


def test_project_edit_retry_indices_are_strictly_bounded():
    from tech_connector.services.project_edit_workflow_part_10 import (
        _bounded_attempt_indices,
    )

    assert list(_bounded_attempt_indices(0, 5)) == [0, 1, 2, 3, 4]
    assert list(_bounded_attempt_indices(3, 5)) == [3, 4]
    assert list(_bounded_attempt_indices(8, 5)) == [8]


def test_module_guess_yields_to_single_existing_class_for_runtime_behavior():
    from tech_connector.services.project_edit_agent_part_04 import (
        build_deterministic_project_edit_chunk_plan,
    )

    path = "tech_connector/app/main_window_chat_runtime.py"
    manifest = [{
        "path": path,
        "absolute_path": path,
        "requirement_ids": ["R1"],
        "public_symbols": [
            {
                "name": "PROMPT_PROGRESS_QUIET_SECONDS",
                "kind": "constant",
                "existing_declaration": True,
            },
            {
                "name": "MainWindowChatRuntimeMixin",
                "kind": "class",
                "existing_declaration": True,
            },
        ],
    }]
    requirements = [{
        "id": "R1",
        "text": (
            "Troubleshoot why the app freezes during long prompts and patch "
            "the likely main-thread issue."
        ),
        "owner": "<module>",
        "path": path,
    }]

    assignments, unresolved = build_deterministic_project_edit_chunk_plan(
        manifest,
        requirements,
    )

    assert unresolved == []
    assert assignments[0]["declaration_ids"] == ["D1_2"]


def test_progress_bug_and_pronoun_follow_up_bind_to_only_executable_class(tmp_path):
    from tech_connector.services.project_edit_agent_service import extract_project_edit_artifact_requirements
    from tech_connector.services.project_edit_agent_part_04 import (
        build_deterministic_project_edit_chunk_plan,
    )
    from tech_connector.services.project_edit_workflow_part_09 import _fallback_requested_file_manifest

    target = tmp_path / "background_index.py"
    target.write_text(
        "class BuildPhase:\n"
        "    pass\n\n"
        "class BuildWorker:\n"
        "    def run(self):\n"
        "        self.progress = 'ready'\n",
        encoding="utf-8",
    )
    prompt = "Indexing says ready while still running; find that progress bug and fix it."
    ledger = extract_project_edit_artifact_requirements(prompt)
    manifest = _fallback_requested_file_manifest(
        prompt,
        project_root=str(tmp_path),
        requirement_ledger=ledger,
        active_path=str(target),
    )

    assignments, unresolved = build_deterministic_project_edit_chunk_plan(
        manifest, ledger
    )

    assert unresolved == []
    assert [row["requirement_id"] for row in assignments] == ["R1", "R2", "R3"]
    assert all(row["declaration_ids"] == ["D1_2"] for row in assignments)

