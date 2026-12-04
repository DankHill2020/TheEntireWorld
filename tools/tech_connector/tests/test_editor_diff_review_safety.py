from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from tech_connector.services.project_edit_agent_service import (
    ProjectEditPlan,
    apply_reviewed_project_changes,
    build_project_edit_model_stages,
    build_project_edit_repair_stage,
)
from tech_connector.ui.game_engine.unreal_editor_dialogs import EditorDiffWidget


def _pending(path: Path, before: str, after: str, *, action: str = "modify"):
    return {
        str(path): {
            "action": action,
            "original": before,
            "current": after,
        }
    }


def _isolated_change_history(monkeypatch, tmp_path: Path) -> None:
    import tech_connector.services.change_history_service as history

    root = tmp_path / "change_history"
    monkeypatch.setattr(history, "HISTORY_DIR", root)
    monkeypatch.setattr(history, "ACTIVE_SESSION_PATH", root / "active.json")


def test_reviewed_diff_applies_valid_change_and_saves_undo(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    path = tmp_path / "feature.py"
    path.write_text("value = 1\n", encoding="utf-8")

    result = apply_reviewed_project_changes(
        _pending(path, "value = 1\n", "value = 2\n"),
        project_root=str(tmp_path),
        request_prompt="Change value to two.",
    )

    assert result.ok is True
    assert result.status == "applied"
    assert path.read_text(encoding="utf-8") == "value = 2\n"
    assert Path(result.change_session_path).is_file()


def test_focused_hik_preview_applies_without_broad_revalidation(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    from tech_connector.services.project_edit_workflow_part_10 import (
        _render_hik_quadruped_t_pose_function,
    )
    import tech_connector.services.project_edit_agent_part_06 as agent

    path = tmp_path / "setup_hik.py"
    before = "from maya import cmds\n"
    after = before + "\n\n" + _render_hik_quadruped_t_pose_function() + "\n"
    path.write_text(before, encoding="utf-8")
    pending = _pending(path, before, after)
    pending[str(path)]["validation_profile"] = "deterministic_hik_quadruped"
    monkeypatch.setattr(
        agent,
        "_validate_candidate_changes",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("focused preview must not rerun broad validation")
        ),
    )

    result = apply_reviewed_project_changes(
        pending,
        project_root=str(tmp_path),
        request_prompt=(
            "Create set_t_pose_quadruped with body_mapping using Maya's HIK UI."
        ),
    )

    assert result.ok is True, result.errors
    assert result.status == "applied"
    assert path.read_text(encoding="utf-8") == after


def test_reviewed_diff_refuses_stale_source_without_overwriting(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    path = tmp_path / "feature.py"
    path.write_text("value = 3\n", encoding="utf-8")

    result = apply_reviewed_project_changes(
        _pending(path, "value = 1\n", "value = 2\n"),
        project_root=str(tmp_path),
    )

    assert result.ok is False
    assert result.status == "stale_source"
    assert path.read_text(encoding="utf-8") == "value = 3\n"


def test_reviewed_create_refuses_existing_target(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    path = tmp_path / "existing.py"
    path.write_text("owned = True\n", encoding="utf-8")

    result = apply_reviewed_project_changes(
        _pending(path, "", "owned = False\n", action="create"),
        project_root=str(tmp_path),
    )

    assert result.ok is False
    assert result.status == "stale_source"
    assert path.read_text(encoding="utf-8") == "owned = True\n"


def test_reviewed_diff_can_edit_or_clear_an_empty_file(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    empty = tmp_path / "empty.txt"
    filled = tmp_path / "filled.txt"
    empty.write_text("", encoding="utf-8")
    filled.write_text("content\n", encoding="utf-8")

    fill_result = apply_reviewed_project_changes(
        _pending(empty, "", "content\n"),
        project_root=str(tmp_path),
    )
    clear_result = apply_reviewed_project_changes(
        _pending(filled, "content\n", ""),
        project_root=str(tmp_path),
    )

    assert fill_result.ok is True
    assert clear_result.ok is True
    assert empty.read_text(encoding="utf-8") == "content\n"
    assert filled.read_text(encoding="utf-8") == ""


def test_reviewed_diff_rejects_outside_project_and_invalid_syntax(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("value = 1\n", encoding="utf-8")
    outside_result = apply_reviewed_project_changes(
        _pending(outside, "value = 1\n", "value = 2\n"),
        project_root=str(root),
    )
    assert outside_result.status == "review_invalid"
    assert outside.read_text(encoding="utf-8") == "value = 1\n"

    inside = root / "inside.py"
    inside.write_text("value = 1\n", encoding="utf-8")
    invalid_result = apply_reviewed_project_changes(
        _pending(inside, "value = 1\n", "def broken(\n"),
        project_root=str(root),
    )
    assert invalid_result.status == "validation_failed_before_apply"
    assert inside.read_text(encoding="utf-8") == "value = 1\n"


def test_reviewed_multifile_write_failure_rolls_back(monkeypatch, tmp_path):
    _isolated_change_history(monkeypatch, tmp_path)
    first = tmp_path / "first.py"
    second = tmp_path / "second.py"
    first.write_text("value = 1\n", encoding="utf-8")
    second.write_text("value = 10\n", encoding="utf-8")

    import tech_connector.services.project_edit_agent_part_06 as agent

    real_write = agent._write_text_atomically
    calls = []

    def fail_second(path, content):
        calls.append(str(path))
        if Path(path) == second:
            raise OSError("simulated second-file failure")
        return real_write(path, content)

    monkeypatch.setattr(agent, "_write_text_atomically", fail_second)
    pending = {
        **_pending(first, "value = 1\n", "value = 2\n"),
        **_pending(second, "value = 10\n", "value = 20\n"),
    }

    result = apply_reviewed_project_changes(pending, project_root=str(tmp_path))

    assert result.status == "write_failed_rolled_back"
    assert first.read_text(encoding="utf-8") == "value = 1\n"
    assert second.read_text(encoding="utf-8") == "value = 10\n"
    assert len(calls) == 2


def test_diff_widget_blocks_failed_evidence_and_invalid_python():
    app = QApplication.instance() or QApplication([])
    widget = EditorDiffWidget()
    widget.set_changes([{
        "path": "feature.py",
        "action": "modify",
        "original_content": "value = 1\n",
        "new_content": "value = 2\n",
    }])
    assert widget.accept_btn.isEnabled() is True
    assert "-value = 1" in widget.unified_diff_editor.toPlainText()
    assert "+value = 2" in widget.unified_diff_editor.toPlainText()

    widget.set_validation_evidence({
        "validation": [{"ok": False, "message": "Focused test failed."}],
        "errors": ["Validation incomplete."],
    })
    assert widget.accept_btn.isEnabled() is False
    assert widget.repair_btn.isEnabled() is True

    widget.set_validation_evidence({"validation": [{"ok": True, "message": "Passed."}]})
    widget.right_editor.setPlainText("def broken(\n")
    app.processEvents()
    assert widget.accept_btn.isEnabled() is False
    widget.close()


def _edit_plan(tmp_path: Path) -> ProjectEditPlan:
    target = tmp_path / "feature.py"
    target.write_text("def calculate(value):\n    return value\n", encoding="utf-8")
    return ProjectEditPlan(
        prompt="Update this function to validate negative values and add focused tests.",
        discovery={
            "best_target": {"path": str(target)},
            "candidates": [{"path": str(target)}],
        },
        discovery_context=f"Target: {target}\nSymbol: calculate",
        model_prompt="",
        active_path=str(target),
    )


def test_patch_prompt_enforces_complete_grounded_output(monkeypatch, tmp_path):
    import tech_connector.services.ollama_resource_service as resources

    monkeypatch.setattr(resources, "choose_project_edit_coder_profile", lambda **_kwargs: "micro")
    stages = build_project_edit_model_stages(_edit_plan(tmp_path))
    patch_stage = next(stage for stage in stages if stage.key == "patch_generation")
    prompt = patch_stage.user_prompt

    assert patch_stage.response_format
    assert patch_stage.num_predict >= 1600
    assert "Return exactly one JSON object" in prompt
    assert "exact function or class" in prompt
    assert "mentally apply operations in order" in prompt
    assert "one entry per requested behavior" in prompt
    assert "return an empty changes list" in prompt
    assert "Never return a partial patch while claiming completion" in prompt


def test_repair_prompt_requires_full_coverage_or_explicit_blocker(monkeypatch, tmp_path):
    import tech_connector.services.ollama_resource_service as resources

    monkeypatch.setattr(resources, "choose_project_edit_coder_profile", lambda **_kwargs: "small")
    stage = build_project_edit_repair_stage(
        _edit_plan(tmp_path),
        '{"changes": [], "report": {}, "blocked_reason": ""}',
        ["Requested public symbols are missing.", "Focused test file is missing."],
        attempt=1,
        approved_plan="Modify calculate and add focused tests.",
    )

    assert stage.response_format
    assert stage.num_predict >= 1800
    assert "exactly one JSON object" in stage.user_prompt
    assert "every requested behavior is assigned to and implemented by an exact function or class" in stage.user_prompt
    assert "report.requirement_coverage accounts for the full objective" in stage.user_prompt
    assert "Never claim completion" in stage.user_prompt
    assert "empty changes list" in stage.user_prompt
