from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from tech_connector.game_engine.integration.release_scorecard_guard_service import (
    BASELINE_SCHEMA,
    compare_release_scorecard,
    load_release_scorecard_baseline,
)


def _baseline():
    return {
        "schema": BASELINE_SCHEMA,
        "baseline_version": "previous",
        "require_exact_high_water_recording": True,
        "minimum_subsystem_score": 80,
        "minimum_metrics": {"overall.industry_readiness": 74, "domain.editor_ux": 100},
        "required_passing_gates": ["ux.viewport", "runtime.rendering"],
    }


def test_scorecard_guard_passes_equal_scores():
    result = compare_release_scorecard({
        "source_fingerprint": "current",
        "metrics": {"overall.industry_readiness": 74, "domain.editor_ux": 100},
        "passing_gates": ["ux.viewport", "runtime.rendering"],
        "stale_source_evidence": [],
    }, _baseline())
    assert result["status"] == "passed"
    assert result["blockers"] == []


def test_scorecard_guard_requires_improvements_and_new_gates_to_be_recorded():
    result = compare_release_scorecard({
        "metrics": {"overall.industry_readiness": 75, "domain.editor_ux": 100},
        "passing_gates": ["ux.viewport", "runtime.rendering", "runtime.physics"],
        "stale_source_evidence": [],
    }, _baseline())
    assert result["status"] == "blocked"
    assert result["unrecorded_improvements"][0]["metric"] == "overall.industry_readiness"
    assert result["unrecorded_passing_gates"] == ["runtime.physics"]


def test_scorecard_guard_applies_floor_to_new_subsystems():
    baseline = _baseline()
    snapshot = {
        "metrics": {
            "overall.industry_readiness": 80,
            "domain.editor_ux": 100,
            "domain.new_subsystem": 79,
        },
        "passing_gates": ["ux.viewport", "runtime.rendering"],
        "stale_source_evidence": [],
    }
    result = compare_release_scorecard(snapshot, baseline)
    assert result["status"] == "blocked"
    assert any(
        row["metric"] == "domain.new_subsystem"
        and row["reason"] == "subsystem_below_minimum"
        for row in result["regressions"]
    )


@pytest.mark.parametrize("current", [73, None])
def test_scorecard_guard_blocks_decreased_or_missing_scores(current):
    metrics = {"domain.editor_ux": 100}
    if current is not None:
        metrics["overall.industry_readiness"] = current
    result = compare_release_scorecard({
        "metrics": metrics,
        "passing_gates": ["ux.viewport", "runtime.rendering"],
        "stale_source_evidence": [],
    }, _baseline())
    assert result["status"] == "blocked"
    assert result["regressions"][0]["metric"] == "overall.industry_readiness"


def test_scorecard_guard_blocks_lost_gate_and_stale_evidence():
    result = compare_release_scorecard({
        "metrics": {"overall.industry_readiness": 74, "domain.editor_ux": 100},
        "passing_gates": ["ux.viewport"],
        "stale_source_evidence": ["report.fx_authoring"],
    }, _baseline())
    assert result["status"] == "blocked"
    assert result["lost_passing_gates"] == ["runtime.rendering"]
    assert result["stale_source_evidence"] == ["report.fx_authoring"]


def test_baseline_loader_fails_closed_on_invalid_schema(tmp_path):
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps({"schema": "wrong", "minimum_metrics": {}}), encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported schema"):
        load_release_scorecard_baseline(path)


def test_scorecard_guard_cli_can_import_project_when_run_as_a_script():
    repository_root = Path(__file__).resolve().parents[2]
    script = repository_root / "tech_connector" / "scripts" / "check_release_scorecard_regression.py"
    completed = subprocess.run(
        [sys.executable, str(script), "--help"],
        cwd=repository_root,
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
    assert "--source-root" in completed.stdout
