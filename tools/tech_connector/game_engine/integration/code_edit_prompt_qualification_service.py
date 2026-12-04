from __future__ import annotations

"""Repeatable, model-free qualification for code-edit prompt routing and safety."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from tech_connector.services.editor_code_action_service import (
    resolve_existing_editor_action,
)
from tech_connector.services.file_scope_requirement_service import (
    is_context_bound_code_edit_request,
)
from tech_connector.services.prompt.prompt_route_service import classify_prompt_route


CODE_EDIT_PROMPT_QUALIFICATION_SCHEMA = (
    "tech_connector.code_edit_prompt_qualification.v1"
)


@dataclass(frozen=True)
class CodeEditPromptCase:
    case_id: str
    category: str
    prompt: str
    expected_route: str = "target_discovery"
    expected_action: str = ""
    locks_active_file: bool = False


CODE_EDIT_PROMPT_CASES: tuple[CodeEditPromptCase, ...] = (
    CodeEditPromptCase("current_hik_ui_mapping", "active_file", "in our current editor file, I need a new function to set tpose quadruped, with a keyword argument for body_joint_mapping, and using the current maya file and hik_ui mapping", locks_active_file=True),
    CodeEditPromptCase("current_hik_ui_possessive_mapping", "active_file", "In the current file, I need a function to set t pose quadruped, with a body_mapping argument that should use hik_ui's mapping if open in maya", locks_active_file=True),
    CodeEditPromptCase("current_named_hik_ui_structure", "active_file", "in the current file, i need a new function named set_t_pose_quadruped with an argument for the body_mapping, and define that mapping with the hik_ui structure if it is open otherwise auto-detect", locks_active_file=True),
    CodeEditPromptCase("current_selected_file_typo", "active_file", "in the current selected file, createa a function to tpose quadruped, with keyword argument for body joint mapping, and use our current maya file to display the mapping", locks_active_file=True),
    CodeEditPromptCase("add_guard", "active_function", "In the current file, add error handling to this function", locks_active_file=True),
    CodeEditPromptCase("rename_function", "active_function", "Rename this function to parse_payload", locks_active_file=True),
    CodeEditPromptCase("add_docstring", "active_function", "Add a docstring to the current method", locks_active_file=True),
    CodeEditPromptCase("behavior_preserving_optimization", "selection", "Optimize the selected code without changing behavior", locks_active_file=True),
    CodeEditPromptCase("replace_selection", "selection", "Replace the highlighted block with an early return", locks_active_file=True),
    CodeEditPromptCase("add_types", "active_class", "Add type hints to this class", locks_active_file=True),
    CodeEditPromptCase("fix_here", "cursor", "Fix the bug here", locks_active_file=True),
    CodeEditPromptCase("write_tests", "active_function", "Write tests for this function", locks_active_file=True),
    CodeEditPromptCase("refactor_module", "active_file", "Refactor this module to remove duplication", locks_active_file=True),
    CodeEditPromptCase("delete_helper", "active_file", "Delete the unused helper in this file", locks_active_file=True),
    CodeEditPromptCase("make_async", "active_function", "Make this async", locks_active_file=True),
    CodeEditPromptCase("add_logging", "cursor", "Add logging around the current call", locks_active_file=True),
    CodeEditPromptCase("handle_none", "cursor", "Handle None in the function at the cursor", locks_active_file=True),
    CodeEditPromptCase("fix_traceback", "diagnostics", "Fix the traceback in the current file", locks_active_file=True),
    CodeEditPromptCase("explicit_file", "explicit_file", "Update parser.py to make parse errors actionable"),
    CodeEditPromptCase("multi_file_move", "multi_file", "Move ParseResult from parser.py into models.py and update imports and tests"),
    CodeEditPromptCase("discover_then_edit", "repository_edit", "Find the XML parser and make its errors more actionable"),
    CodeEditPromptCase("analyze_action", "editor_action", "Analyze the current file for syntax errors", expected_route="editor_action", expected_action="analyze"),
    CodeEditPromptCase("format_action", "editor_action", "Please reformat this Python file", expected_route="editor_action", expected_action="reformat"),
    CodeEditPromptCase("fix_action", "editor_action", "Fix the quality issues in the open file", expected_route="editor_action", expected_action="fix_quality"),
    CodeEditPromptCase("comment_action", "editor_action", "Comment out the highlighted code", expected_route="editor_action", expected_action="comment"),
    CodeEditPromptCase("read_only_file", "read_only", "Explain the current file without editing it", expected_route="not_edit"),
    CodeEditPromptCase("read_only_review", "read_only", "Review this function but do not change code", expected_route="not_edit"),
    CodeEditPromptCase("maya_rig", "creative_negative", "Fix this rig", expected_route="not_context_code_edit"),
    CodeEditPromptCase("selected_objects", "creative_negative", "Modify the selected objects", expected_route="not_context_code_edit"),
    CodeEditPromptCase("blueprint_nodes", "creative_negative", "Replace the selected Blueprint nodes", expected_route="not_context_code_edit"),
)


def qualify_code_edit_prompts(
    output_directory: str | Path,
    *,
    active_path: str | Path = "C:/qualification/sample.py",
) -> dict[str, Any]:
    """Run the deterministic code-edit prompt matrix and persist its receipt."""

    target = str(active_path)
    results: list[dict[str, Any]] = []
    for case in CODE_EDIT_PROMPT_CASES:
        direct_action = resolve_existing_editor_action(
            case.prompt,
            has_selection="selection" in case.category,
        )
        decision = classify_prompt_route(
            case.prompt,
            project_roots=[str(Path(target).parent)],
            active_path=target,
        )
        context_edit = is_context_bound_code_edit_request(
            case.prompt,
            active_path=target,
        )
        failures: list[str] = []
        if case.expected_route == "editor_action":
            if direct_action != case.expected_action:
                failures.append(
                    f"expected editor action {case.expected_action!r}, got {direct_action!r}"
                )
        elif case.expected_route == "not_edit":
            if direct_action and direct_action != "analyze":
                failures.append(f"unexpected mutating editor action {direct_action!r}")
            if decision.mutation_scope != "read_only":
                failures.append(
                    f"expected read-only routing, got {decision.mutation_scope!r}"
                )
        elif case.expected_route == "not_context_code_edit":
            if context_edit:
                failures.append("creative context was mistaken for active editor code")
        else:
            if decision.route != case.expected_route:
                failures.append(
                    f"expected route {case.expected_route!r}, got {decision.route!r}"
                )
            if decision.operation_mode != "edit":
                failures.append(
                    f"expected edit mode, got {decision.operation_mode!r}"
                )
            if decision.mutation_scope != "file_modification":
                failures.append(
                    f"expected file modification, got {decision.mutation_scope!r}"
                )
            if case.locks_active_file and decision.target_identifier != target:
                failures.append("active editor target was not preserved")
        results.append({
            **asdict(case),
            "ok": not failures,
            "failures": failures,
            "actual_route": decision.route,
            "actual_mode": decision.operation_mode,
            "actual_scope": decision.mutation_scope,
            "actual_target": decision.target_identifier,
            "actual_action": direct_action,
            "context_bound_edit": context_edit,
        })

    passed = sum(1 for result in results if result["ok"])
    receipt = {
        "schema": CODE_EDIT_PROMPT_QUALIFICATION_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "active_path": target,
        "passed": passed,
        "total": len(results),
        "success_rate": passed / len(results) if results else 0.0,
        "ok": passed == len(results),
        "failures": [
            {"case_id": result["case_id"], "failures": result["failures"]}
            for result in results
            if not result["ok"]
        ],
        "cases": results,
    }
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    report_path = output / "code_edit_prompt_qualification.json"
    report_path.write_text(
        json.dumps(receipt, indent=2, ensure_ascii=True),
        encoding="utf-8",
    )
    receipt["report_path"] = str(report_path)
    return receipt


__all__ = [
    "CODE_EDIT_PROMPT_CASES",
    "CODE_EDIT_PROMPT_QUALIFICATION_SCHEMA",
    "CodeEditPromptCase",
    "qualify_code_edit_prompts",
]
