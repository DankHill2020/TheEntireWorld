from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    PARITY_DIMENSIONS,
    PRODUCTION_SOAK_BENCHMARK_ID,
    PRODUCTION_SOAK_CORE_SLICES,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
    build_unreal_parity_scorecard,
    load_latest_playable_project_qualification,
    load_parity_evidence,
)


def _receipt(
    gate_id: str, *, reference: str = "5.8", age_days: int = 0,
    artifact_root: Path | None = None,
) -> dict:
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": gate_id,
        "status": "passed",
        "unreal_reference": reference,
        "benchmark_id": f"benchmark:{gate_id}",
        "verified_at": (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat(),
        "metrics": {"success_rate": 1.0},
        "artifacts": [f"artifact:{gate_id}"],
    }
    if gate_id == "production.soak_golden":
        receipt["benchmark_id"] = PRODUCTION_SOAK_BENCHMARK_ID
        receipt["metrics"] = {
            "representative_project_count": 7,
            "qualified_template_ids": sorted(PRODUCTION_SOAK_CORE_SLICES),
        }
    if artifact_root is not None:
        artifact_root.mkdir(parents=True, exist_ok=True)
        stem = f"{gate_id.replace('.', '_')}-{age_days}"
        artifact = artifact_root / f"{stem}-{len(list(artifact_root.glob(stem + '-*.json')))}.json"
        artifact.write_text(json.dumps(receipt), encoding="utf-8")
        receipt["artifacts"] = [str(artifact.resolve())]
        artifact.write_text(json.dumps(receipt), encoding="utf-8")
    return receipt


def test_each_primary_dimension_has_exactly_one_hundred_weight():
    assert {row.dimension_id for row in PARITY_DIMENSIONS} == {
        "prompt_driven", "starter_templates", "traditional_editor_ux", "core_runtime", "production_depth",
    }
    assert all(sum(gate.weight for gate in row.gates) == 100 for row in PARITY_DIMENSIONS)
    assert len({gate.gate_id for row in PARITY_DIMENSIONS for gate in row.gates}) == sum(
        len(row.gates) for row in PARITY_DIMENSIONS
    )


def test_scorecard_fails_closed_and_reports_real_automatic_evidence(tmp_path):
    report = build_unreal_parity_scorecard(tmp_path)
    rows = {row["dimension_id"]: row for row in report["dimensions"]}

    assert report["schema"] == "tech_connector.unreal_parity_scorecard.v1"
    assert rows["prompt_driven"]["score"] == 30
    assert rows["starter_templates"]["score"] == 10
    assert rows["traditional_editor_ux"]["score"] == 0
    assert report["overall"]["score"] == 0
    assert report["overall"]["scoring_rule"] == "weakest_dimension"
    assert report["all_dimensions_at_100"] is False
    template_runtime = next(
        gate for gate in rows["starter_templates"]["gates"]
        if gate["gate_id"] == "templates.runtime_contracts"
    )
    assert template_runtime["status"] == "blocked"
    assert template_runtime["evidence"]["non_parity_variants"]


def test_every_gate_requires_fresh_versioned_artifact_evidence(tmp_path):
    benchmark_gates = [
        gate.gate_id
        for dimension in PARITY_DIMENSIONS
        for gate in dimension.gates
        if gate.evidence_kind == "benchmark"
    ]
    receipts = [_receipt(gate_id, artifact_root=tmp_path) for gate_id in benchmark_gates]
    receipts.extend([
        _receipt("ux.viewport", reference="5.7", artifact_root=tmp_path),
        _receipt("ux.assets", age_days=60, artifact_root=tmp_path),
        {
            **_receipt("ux.specialized_editors", artifact_root=tmp_path),
            "artifacts": [],
        },
    ])
    report = build_unreal_parity_scorecard(tmp_path, receipts=receipts)
    rows = {row["dimension_id"]: row for row in report["dimensions"]}

    # Later invalid duplicates may not erase an already-valid receipt.
    assert rows["traditional_editor_ux"]["score"] == 100
    assert rows["core_runtime"]["score"] == 100
    assert rows["production_depth"]["score"] == 100
    # Automatic template runtime and desktop qualification remain independent blockers.
    assert rows["starter_templates"]["score"] == 55
    assert report["overall"]["score"] == 55


def test_legacy_soak_receipt_cannot_skip_core_vertical_slices(tmp_path):
    receipt = _receipt("production.soak_golden", artifact_root=tmp_path)
    receipt["benchmark_id"] = "unreal-5.8-five-project-300-second-soak-v1"
    receipt["metrics"] = {
        "representative_project_count": 5,
        "qualified_template_ids": ["third_person/combat"],
    }
    artifact = Path(receipt["artifacts"][0])
    artifact.write_text(json.dumps(receipt), encoding="utf-8")

    report = build_unreal_parity_scorecard(tmp_path, receipts=[receipt])
    production = next(
        row for row in report["dimensions"] if row["dimension_id"] == "production_depth"
    )
    soak = next(
        gate for gate in production["gates"] if gate["gate_id"] == "production.soak_golden"
    )

    assert soak["status"] == "blocked"


def test_fresh_full_template_matrix_promotes_runtime_contracts_and_desktop_matrix(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.unreal_parity_scorecard_service as service

    monkeypatch.setattr(
        service, "validate_playable_project_qualification",
        lambda *_args, **_kwargs: {"valid": True, "gates": [], "age_seconds": 1.0},
    )
    report = build_unreal_parity_scorecard(
        tmp_path,
        playable_project_receipt={"completed_variants": 20, "total_variants": 20},
    )
    templates = next(row for row in report["dimensions"] if row["dimension_id"] == "starter_templates")
    gates = {row["gate_id"]: row for row in templates["gates"]}

    assert gates["templates.runtime_contracts"]["status"] == "passed"
    assert gates["templates.runtime_contracts"]["evidence"]["completed_variants"] == 20
    assert gates["templates.desktop_matrix"]["status"] == "passed"
    assert templates["score"] == 55


def test_overall_reaches_one_hundred_only_when_every_primary_gate_passes(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.unreal_parity_scorecard_service as service

    receipts = [
        _receipt(gate.gate_id, artifact_root=tmp_path)
        for dimension in PARITY_DIMENSIONS
        for gate in dimension.gates
        if gate.evidence_kind == "benchmark"
    ]
    monkeypatch.setattr(service, "_automatic_gate_evidence", lambda *_args, **_kwargs: {
        gate.gate_id: {"passed": True, "source": "test"}
        for dimension in PARITY_DIMENSIONS
        for gate in dimension.gates
        if gate.evidence_kind != "benchmark"
    })

    report = build_unreal_parity_scorecard(tmp_path, receipts=receipts)

    assert all(row["score"] == 100 for row in report["dimensions"])
    assert report["overall"]["score"] == 100
    assert report["all_dimensions_at_100"] is True


def test_evidence_loader_recurses_filters_unrelated_json_and_reads_envelopes(tmp_path):
    nested = tmp_path / "qualification" / "run-1"
    nested.mkdir(parents=True)
    direct = _receipt("prompt.context_resolution")
    (nested / "direct.json").write_text(json.dumps(direct), encoding="utf-8")
    envelope = {"receipt": _receipt("prompt.local_models"), "debug": {"large": "ignored"}}
    (nested / "envelope.json").write_text(json.dumps(envelope), encoding="utf-8")
    (nested / "unrelated.json").write_text('{"status":"passed"}', encoding="utf-8")
    (nested / "broken.json").write_text("{", encoding="utf-8")

    loaded = load_parity_evidence(tmp_path)

    assert {row["gate_id"] for row in loaded} == {
        "prompt.context_resolution", "prompt.local_models",
    }
    assert all(Path(row["receipt_path"]).is_absolute() for row in loaded)
    enveloped = next(row for row in loaded if row["gate_id"] == "prompt.local_models")
    assert enveloped["receipt_locator"] == "receipt"
    assert load_parity_evidence(tmp_path, recursive=False) == ()


def test_evidence_loader_bounds_files_and_deduplicates_copied_receipts(tmp_path):
    receipt = _receipt("runtime.rendering")
    payload = json.dumps(receipt)
    (tmp_path / "one.json").write_text(payload, encoding="utf-8")
    copied = tmp_path / "nested"
    copied.mkdir()
    (copied / "copy.json").write_text(payload, encoding="utf-8")
    (tmp_path / "oversized.json").write_text(payload + (" " * 500), encoding="utf-8")

    loaded = load_parity_evidence(tmp_path, max_file_bytes=len(payload) + 20)

    assert len(loaded) == 1
    assert loaded[0]["gate_id"] == "runtime.rendering"


def test_newest_valid_receipt_wins_for_each_gate(tmp_path):
    older = _receipt("ux.viewport", age_days=2, artifact_root=tmp_path)
    newer = _receipt("ux.viewport", age_days=1, artifact_root=tmp_path)
    older["benchmark_id"] = "older"
    newer["benchmark_id"] = "newer"
    Path(older["artifacts"][0]).write_text(json.dumps(older), encoding="utf-8")
    Path(newer["artifacts"][0]).write_text(json.dumps(newer), encoding="utf-8")

    report = build_unreal_parity_scorecard(tmp_path, receipts=[newer, older])
    ux = next(row for row in report["dimensions"] if row["dimension_id"] == "traditional_editor_ux")
    viewport = next(row for row in ux["gates"] if row["gate_id"] == "ux.viewport")

    assert viewport["status"] == "passed"
    assert viewport["evidence"]["benchmark_id"] == "newer"


def test_forged_or_contradicted_receipt_cannot_promote_a_gate(tmp_path):
    missing_artifact = _receipt("production.shipping")
    contradicted = _receipt("runtime.networking", artifact_root=tmp_path)
    report_path = Path(contradicted["artifacts"][0])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["status"] = "failed"
    report["failed_checks"] = ["physical_hosts"]
    report_path.write_text(json.dumps(report), encoding="utf-8")

    scorecard = build_unreal_parity_scorecard(
        tmp_path, receipts=[missing_artifact, contradicted],
    )
    gates = {
        gate["gate_id"]: gate
        for dimension in scorecard["dimensions"]
        for gate in dimension["gates"]
    }

    assert gates["production.shipping"]["status"] == "blocked"
    assert gates["runtime.networking"]["status"] == "blocked"


def test_latest_valid_playable_matrix_is_discovered_from_nested_evidence(tmp_path, monkeypatch):
    import tech_connector.game_engine.integration.unreal_parity_scorecard_service as service

    source = tmp_path / "source"
    evidence = tmp_path / "evidence"
    old_dir = evidence / "run-old"
    new_dir = evidence / "run-new"
    source.mkdir()
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)
    older = {"verified_at": "2026-01-01T00:00:00+00:00", "name": "old"}
    newer = {"verified_at": "2026-01-02T00:00:00+00:00", "name": "new"}
    (old_dir / "playable_project_qualification.json").write_text(json.dumps(older), encoding="utf-8")
    (new_dir / "playable_project_qualification.json").write_text(json.dumps(newer), encoding="utf-8")
    monkeypatch.setattr(service, "playable_project_source_fingerprint", lambda _root: "source")
    monkeypatch.setattr(
        service, "validate_playable_project_qualification",
        lambda _root, _row, **_kwargs: {"valid": True},
    )

    found = load_latest_playable_project_qualification(source, evidence)

    assert found["name"] == "new"
    assert Path(found["receipt_path"]).parent.name == "run-new"
