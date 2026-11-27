import json

from tech_connector.game_engine.integration.local_model_parity_qualification_service import (
    qualify_local_model_prompt_parity,
)


def _artifacts(tmp_path, rows, *, total_p95=20_000, first_token_p95=2_000):
    results = tmp_path / "results.jsonl"
    results.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    summary = tmp_path / "summary.json"
    summary.write_text(json.dumps({
        "count": len(rows), "passed": sum(bool(row.get("passed")) for row in rows),
        "failed": sum(not bool(row.get("passed")) for row in rows),
        "total_ms": {"p95": total_p95}, "first_token_ms": {"p95": first_token_p95},
    }), encoding="utf-8")
    return summary, results


def _row(index, **updates):
    row = {
        "case_id": f"case-{index}", "passed": True, "route_ok": True,
        "deterministic_action": "answer", "output_excerpt": "Grounded useful answer",
        "ollama_model": "qwen3.5:4b",
    }
    row.update(updates)
    return row


def test_local_model_parity_passes_only_complete_fast_actionable_matrix(tmp_path):
    summary, results = _artifacts(tmp_path, [_row(index) for index in range(15)])

    receipt = qualify_local_model_prompt_parity(summary, results, tmp_path / "out")

    assert receipt["status"] == "passed"
    assert receipt["blockers"] == []
    assert receipt["metrics"]["case_count"] == 15


def test_local_model_parity_accepts_validated_safe_edit_preview(tmp_path):
    rows = [_row(index) for index in range(15)]
    rows[3].update({
        "deterministic_action": "clarify",
        "planned_path": ["engine:target_discovery", "result:project_edit_plan"],
    })
    summary, results = _artifacts(tmp_path, rows)

    receipt = qualify_local_model_prompt_parity(summary, results, tmp_path / "out")

    assert receipt["status"] == "passed"
    assert "incomplete_actions" not in receipt["blockers"]


def test_local_model_parity_rejects_small_slow_or_non_actionable_probe(tmp_path):
    summary, results = _artifacts(
        tmp_path,
        [_row(1), _row(2, deterministic_action="error"), _row(3)],
        total_p95=65_000,
        first_token_p95=7_000,
    )

    receipt = qualify_local_model_prompt_parity(summary, results, tmp_path / "out")

    assert receipt["status"] == "failed"
    assert set(receipt["blockers"]) == {
        "case_coverage", "first_token_latency", "incomplete_actions", "total_latency",
    }
