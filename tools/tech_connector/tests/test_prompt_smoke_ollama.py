from __future__ import annotations

import json

from tech_connector.scripts.prompt_smoke_ollama import (
    PromptEvalCase,
    PromptSmokeResult,
    _compact_editor_evidence,
    _enforce_engine_action_success,
    _force_synthesis_cases,
    _post_ollama_streamed,
    _requested_code_contract_failures,
    _requires_standalone_code_output,
    _score_result,
    _target_discovery_preview,
    _write_incremental_reports,
)


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def __iter__(self):
        yield json.dumps({"message": {"content": "visible "}, "done": False}).encode()
        yield json.dumps({"message": {"content": "answer"}, "done": True}).encode()


class _Opener:
    def __init__(self):
        self.payload = {}

    def open(self, request, timeout):
        self.payload = json.loads(request.data.decode("utf-8"))
        assert timeout > 0
        return _Response()


def test_forced_ollama_cases_are_scored_as_required_synthesis():
    cases = _force_synthesis_cases([PromptEvalCase(id="context", prompt="Explain this")])

    assert cases[0].suite == "synthesis"
    assert cases[0].llm_mode == "required"


def test_prompt_smoke_requests_visible_non_thinking_output(monkeypatch):
    opener = _Opener()
    monkeypatch.setattr(
        "tech_connector.scripts.prompt_smoke_ollama.urllib.request.build_opener",
        lambda *_args: opener,
    )

    response, first_token_ms = _post_ollama_streamed(
        "qwen3.5:4b",
        "system",
        "user",
        num_ctx=2048,
        num_predict=256,
        timeout=30,
    )

    assert opener.payload["think"] is False
    assert response["message"]["content"] == "visible answer"
    assert first_token_ms >= 0


def test_unrelated_editor_buffer_is_excluded_from_synthesis_evidence():
    context = {
        "path": "C:/project/active.py",
        "language": "python",
        "cursor_line": 7,
        "cursor_column": 3,
        "buffer_text": "SECRET_UNRELATED_BUFFER" * 100,
    }

    compact = _compact_editor_evidence(context, include_buffer=False)

    assert "Path: C:/project/active.py" in compact
    assert "SECRET_UNRELATED_BUFFER" not in compact


def test_incremental_reports_preserve_completed_cases(tmp_path):
    result = PromptSmokeResult(
        case_id="context", run_index=1, prompt="Explain this", suite="synthesis",
        llm_mode="required", expected_route="project_search", route_ok=True,
        route="project_search", execution_route="search", provider="local",
        model_route_role="coding", model_route_model="qwen3.5:4b",
        deterministic_action="send_raw", deterministic_label="Context",
        planned_path=[], target_paths=[], deterministic_ms=3, prompt_build_ms=2,
        ollama_model="qwen3.5:4b", ollama_first_token_ms=10, ollama_ms=20,
        total_ms=25, prompt_eval_count=12, eval_count=8, output_excerpt="Useful answer",
        usability="good", passed=True, notes=[], failures=[],
    )
    jsonl = tmp_path / "results.jsonl"
    summary = tmp_path / "summary.json"

    _write_incremental_reports([result], jsonl_path=jsonl, summary_path=summary)

    assert json.loads(jsonl.read_text(encoding="utf-8"))["case_id"] == "context"
    assert json.loads(summary.read_text(encoding="utf-8"))["passed"] == 1


def test_smoke_result_rejects_errors_and_unresolved_clarification():
    assert _enforce_engine_action_success(True, [], "error") == (
        False, ["engine_action_error"],
    )
    assert _enforce_engine_action_success(True, [], "clarify") == (
        False, ["engine_action_clarify"],
    )
    assert _enforce_engine_action_success(
        True, [], "clarify", "project_edit_plan"
    ) == (True, [])
    assert _enforce_engine_action_success(True, [], "answer") == (True, [])


def test_validated_project_edit_plan_is_not_mistaken_for_generated_code():
    passed, failures = _score_result(
        case=PromptEvalCase(
            id="safe_plan",
            prompt="Build a Maya UI around an existing rigging function.",
        ),
        route="target_discovery",
        deterministic_ms=10,
        prompt_build_ms=0,
        ollama_first_token_ms=0,
        ollama_ms=0,
        total_ms=10,
        output_text='{"chunks": [{"owner": "RigDialog"}]}',
        usability="needs_review",
        result_type="project_edit_plan",
    )

    assert passed is True
    assert failures == []


def test_descriptive_function_phrase_is_not_mistaken_for_exact_callable_name():
    output = """```python
class RigDialog:
    def build(self):
        return True
```"""

    failures = _requested_code_contract_failures(
        "Build a Maya UI around an existing rigging function.", output
    )

    assert "missing_requested_callable_rigging" not in failures


def test_explicit_snake_case_function_contract_is_still_enforced():
    failures = _requested_code_contract_failures(
        "Write a set_t_pose_quadruped function.",
        "```python\ndef other():\n    return True\n```",
    )

    assert "missing_requested_callable_set_t_pose_quadruped" in failures


def test_target_discovery_smoke_does_not_duplicate_full_code_generation():
    prompt = "Find an existing rigging function and build a Maya UI around it."

    assert _requires_standalone_code_output(prompt, "target_discovery") is False
    assert _requires_standalone_code_output(prompt, "passthrough") is True

    passed, failures = _score_result(
        case=PromptEvalCase(
            id="preview", prompt=prompt, min_usability="mixed", llm_mode="required"
        ),
        route="target_discovery",
        deterministic_ms=1,
        prompt_build_ms=1,
        ollama_first_token_ms=1,
        ollama_ms=1,
        total_ms=3,
        output_text="Use the indexed build_rig callable in rig.py.",
        usability="mixed",
        result_type="target_discovery_preview",
    )
    assert passed is True
    assert failures == []


def test_target_discovery_preview_does_not_execute_project_edit_workflow(monkeypatch):
    discovery = {
        "project_roots": ["C:/project"], "scope": "project", "active_path": "C:/project/a.py",
        "terms": ["rig"], "confidence": "high",
        "best_target": {"path": "C:/project/rig.py", "score": 100},
        "candidates": [{"path": "C:/project/rig.py", "score": 100, "symbols": [], "chunks": []}],
    }
    monkeypatch.setattr(
        "tech_connector.services.project_service.discover_edit_targets",
        lambda *_args, **_kwargs: discovery,
    )

    result = _target_discovery_preview("Build a rig UI", "C:/project/a.py")

    assert result.action == "answer"
    assert result.metadata["discovery"] == discovery
    assert "C:/project/rig.py" in result.text
