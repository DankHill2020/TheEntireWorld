from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from tech_connector.game_engine.integration.release_scorecard_guard_service import (
    BASELINE_SCHEMA,
    compare_release_scorecard,
    enforce_release_scorecard,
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


def test_enforce_uses_attestation_only_for_exact_source(monkeypatch, tmp_path):
    baseline = _baseline()
    baseline.update({
        "attested_source_fingerprint": "exact-source",
        "attested_at": "2026-12-04T18:50:00Z",
        "attestation_basis": "qualified",
    })
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.release_scorecard_guard_service.playable_project_source_fingerprint",
        lambda _root: "exact-source",
    )

    def unexpected_live_snapshot(_root):
        raise AssertionError("exact-source attestation should avoid volatile live receipts")

    monkeypatch.setattr(
        "tech_connector.game_engine.integration.release_scorecard_guard_service.build_release_scorecard_snapshot",
        unexpected_live_snapshot,
    )
    snapshot, result = enforce_release_scorecard(tmp_path, path)
    assert result["status"] == "passed"
    assert result["attestation"]["matched"] is True
    assert snapshot["metrics"] == baseline["minimum_metrics"]


def test_enforce_source_drift_falls_back_to_live_evidence(monkeypatch, tmp_path):
    baseline = _baseline()
    baseline["attested_source_fingerprint"] = "previous-source"
    path = tmp_path / "baseline.json"
    path.write_text(json.dumps(baseline), encoding="utf-8")
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.release_scorecard_guard_service.playable_project_source_fingerprint",
        lambda _root: "changed-source",
    )
    monkeypatch.setattr(
        "tech_connector.game_engine.integration.release_scorecard_guard_service.build_release_scorecard_snapshot",
        lambda _root: {
            "source_fingerprint": "changed-source",
            "metrics": {"overall.industry_readiness": 73, "domain.editor_ux": 100},
            "passing_gates": ["ux.viewport", "runtime.rendering"],
            "stale_source_evidence": [],
        },
    )
    _snapshot, result = enforce_release_scorecard(tmp_path, path)
    assert result["status"] == "blocked"
    assert result["attestation"]["matched"] is False
    assert result["regressions"][0]["metric"] == "overall.industry_readiness"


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


def test_windows_evaluation_keeps_desktop_gates_and_production_decision_separate():
    from tech_connector.scripts.check_release_scorecard_regression import windows_evaluation_blockers

    baseline = json.loads((Path(__file__).parents[1] / "packaging" /
                           "release_scorecard_baseline.json").read_bytes())
    required = set(baseline["required_passing_gates"]) - {"prompt.multistep_recovery"}
    metrics = dict(baseline["minimum_metrics"])
    metrics.update({"domain.platforms_shipping": 40, "domain.game_runtime": 75,
                    "domain.production_qualification": 70})
    snapshot = {"metrics": metrics, "stale_source_evidence": [], "passing_gates": sorted(required)}
    windows = dict(windows_package_executed=True, windows_renderer_qualified=True,
                   native_tests_passed=True, staged_packages_verified=True)
    assert windows_evaluation_blockers(snapshot, baseline, windows) == []
    assert compare_release_scorecard(snapshot, baseline)["status"] == "blocked"
    for gate in required:
        incomplete = dict(snapshot, passing_gates=sorted(required - {gate}))
        assert gate in windows_evaluation_blockers(incomplete, baseline, windows)
    for name in windows:
        assert name in windows_evaluation_blockers(snapshot, baseline, {**windows, name: False})
    assert windows_evaluation_blockers(dict(snapshot, stale_source_evidence=["fx"]), baseline, windows)
    weaker = dict(snapshot, metrics={**metrics, "domain.fx_simulation": 81})
    assert "domain.fx_simulation" in windows_evaluation_blockers(weaker, baseline, windows)
