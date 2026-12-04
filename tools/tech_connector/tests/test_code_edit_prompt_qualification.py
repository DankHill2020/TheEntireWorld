from __future__ import annotations

import json

from tech_connector.game_engine.integration.code_edit_prompt_qualification_service import (
    CODE_EDIT_PROMPT_CASES,
    CODE_EDIT_PROMPT_QUALIFICATION_SCHEMA,
    qualify_code_edit_prompts,
)


def test_code_edit_prompt_qualification_matrix_is_complete_and_green(tmp_path):
    active = tmp_path / "project" / "sample.py"
    active.parent.mkdir()
    active.write_text("def parse_payload(value):\n    return value\n", encoding="utf-8")

    result = qualify_code_edit_prompts(
        tmp_path / "qualification",
        active_path=active,
    )

    assert len(CODE_EDIT_PROMPT_CASES) >= 25
    assert result["schema"] == CODE_EDIT_PROMPT_QUALIFICATION_SCHEMA
    assert result["ok"] is True, result["failures"]
    assert result["passed"] == result["total"]
    assert result["success_rate"] == 1.0
    saved = json.loads((tmp_path / "qualification" / "code_edit_prompt_qualification.json").read_text(encoding="utf-8"))
    assert saved["passed"] == saved["total"]


def test_code_edit_prompt_qualification_is_exposed_by_public_api(tmp_path):
    from tech_connector.api import qualify_code_edit_prompt_reliability

    active = tmp_path / "sample.py"
    active.write_text("pass\n", encoding="utf-8")
    result = qualify_code_edit_prompt_reliability(
        tmp_path / "api_qualification",
        active_path=active,
    )

    assert result["ok"] is True, result["failures"]
