from __future__ import annotations

import json
from pathlib import Path

from tech_connector.game_engine.integration.device_template_matrix_qualification_service import (
    REQUIRED_CLAIMS,
    TARGET_SCHEMA,
    device_template_target_contract,
    qualify_device_template_matrix,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
)


def _target_report(root: Path, target: str, *, kind: str = "physical") -> Path:
    folder = root / target
    folder.mkdir(parents=True)
    log = folder / "runtime.log"; log.write_text("device runtime completed\n", encoding="utf-8")
    capture = folder / "capture.png"; capture.write_bytes(b"rendered-device-capture")
    report = folder / "qualification.json"
    report.write_text(json.dumps({
        "schema": TARGET_SCHEMA, "target": target, "status": "passed_hardware",
        "device": {
            "kind": kind, "model": f"{target}-device", "runtime": f"{target}-runtime",
            "fingerprint": ("a" if target == "openxr" else "b") * 64,
        },
        "claims": {name: True for name in REQUIRED_CLAIMS[target]},
        "metrics": {"frame_p95_ms": 11.2, "duration_seconds": 120},
        "artifacts": [str(log), str(capture)],
    }), encoding="utf-8")
    return report


def test_physical_xr_ar_matrix_promotes_device_template_gate(tmp_path):
    openxr = _target_report(tmp_path / "source", "openxr")
    handheld = _target_report(tmp_path / "source", "handheld_ar")

    result = qualify_device_template_matrix(openxr, handheld, tmp_path / "evidence")
    scorecard = build_unreal_parity_scorecard(tmp_path, receipts=[result["receipt"]])
    templates = next(row for row in scorecard["dimensions"] if row["dimension_id"] == "starter_templates")
    gate = next(row for row in templates["gates"] if row["gate_id"] == "templates.device_matrix")

    assert result["status"] == "passed"
    assert all(result["checks"].values())
    assert result["receipt"]["status"] == "passed"
    assert result["receipt"]["metrics"]["qualified_target_count"] == 2
    assert gate["status"] == "passed"
    assert all(Path(path).is_file() for path in result["receipt"]["artifacts"])


def test_emulator_or_desktop_fallback_cannot_promote_device_gate(tmp_path):
    openxr = _target_report(tmp_path / "source", "openxr", kind="emulator")
    handheld = _target_report(tmp_path / "source", "handheld_ar")

    result = qualify_device_template_matrix(openxr, handheld, tmp_path / "evidence")

    assert result["status"] == "failed"
    assert result["checks"]["openxr_physical_template"] is False
    assert result["receipt"]["status"] == "failed"


def test_malformed_metrics_fail_closed_without_crashing(tmp_path):
    openxr = _target_report(tmp_path / "source", "openxr")
    row = json.loads(openxr.read_text(encoding="utf-8"))
    row["metrics"]["frame_p95_ms"] = "not-a-number"
    openxr.write_text(json.dumps(row), encoding="utf-8")
    handheld = _target_report(tmp_path / "source", "handheld_ar")

    result = qualify_device_template_matrix(openxr, handheld, tmp_path / "evidence")

    assert result["status"] == "failed"
    target = next(row for row in result["targets"] if row["target"] == "openxr")
    assert target["checks"]["frame_budget"] is False


def test_device_matrix_contract_and_prompt_surface_are_exposed():
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        native_editor_operation_catalog,
        native_editor_operation_from_text,
    )

    contract = device_template_target_contract()
    assert set(contract["targets"]) == {"openxr", "handheld_ar"}
    assert "camera_passthrough" in contract["targets"]["handheld_ar"]["required_claims"]
    operation = native_editor_operation_catalog()["native.qualify_device_template_matrix"]
    assert operation.mutates_project is False
    assert native_editor_operation_from_text(
        "Qualify the VR headset and AR phone device template matrix"
    ) == "native.qualify_device_template_matrix"
