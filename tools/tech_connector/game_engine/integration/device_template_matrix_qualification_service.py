"""Fail-closed physical OpenXR and handheld-AR starter-template qualification."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
from typing import Any, Mapping

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


SCHEMA = "tech_connector.device_template_matrix_qualification.v1"
TARGET_SCHEMA = "tech_connector.device_template_target_qualification.v1"
BENCHMARK_ID = "unreal-5.8-physical-xr-ar-template-matrix-v1"
REQUIRED_CLAIMS = {
    "openxr": (
        "native_package_installed", "stereo_rendered", "headset_pose_tracked",
        "controllers_tracked", "template_input_actions", "haptics_executed",
        "composition_submitted", "lifecycle_completed",
    ),
    "handheld_ar": (
        "native_package_installed", "camera_passthrough", "world_tracking",
        "hit_test_executed", "anchor_created", "object_placed",
        "session_reset", "touch_input", "lifecycle_completed",
    ),
}


def device_template_target_contract() -> dict[str, Any]:
    """Describe the exact report contract expected from device-specific adapters."""
    return {
        "schema": TARGET_SCHEMA,
        "targets": {
            target: {
                "required_status": "passed_hardware",
                "required_device_kind": "physical",
                "required_claims": list(claims),
                "required_metrics": {
                    "frame_p95_ms": "0 < value <= 16.667",
                    "duration_seconds": "value >= 60",
                },
                "required_artifacts": ["runtime log", "rendered capture"],
            }
            for target, claims in REQUIRED_CLAIMS.items()
        },
    }


def _load(path: str | Path) -> tuple[Path, dict[str, Any]]:
    candidate = Path(path).expanduser().resolve()
    try:
        value = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return candidate, {}
    return candidate, dict(value) if isinstance(value, Mapping) else {}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _validate_target(path: Path, report: Mapping[str, Any], target: str) -> dict[str, Any]:
    claims = dict(report.get("claims") or {})
    metrics = dict(report.get("metrics") or {})
    device = dict(report.get("device") or {})
    artifact_paths: list[Path] = []
    artifacts_valid = True
    for value in report.get("artifacts") or ():
        candidate = Path(str(value or "")).expanduser()
        if not candidate.is_absolute():
            candidate = path.parent / candidate
        try:
            resolved = candidate.resolve(strict=True)
        except OSError:
            artifacts_valid = False
            continue
        if candidate.is_symlink() or not resolved.is_file() or resolved.stat().st_size <= 0:
            artifacts_valid = False
            continue
        artifact_paths.append(resolved)
    fingerprint = str(device.get("fingerprint") or "").casefold()
    artifact_suffixes = {path.suffix.casefold() for path in artifact_paths}
    checks = {
        "schema": report.get("schema") == TARGET_SCHEMA,
        "target": str(report.get("target") or "") == target,
        "passed_hardware": report.get("status") == "passed_hardware",
        "physical_device": device.get("kind") == "physical",
        "device_identity": bool(device.get("model") and device.get("runtime"))
        and bool(re.fullmatch(r"[0-9a-f]{64}", fingerprint)),
        "required_claims": all(claims.get(name) is True for name in REQUIRED_CLAIMS[target]),
        "frame_budget": 0.0 < _number(metrics.get("frame_p95_ms")) <= 16.667,
        "duration": _number(metrics.get("duration_seconds")) >= 60.0,
        "artifacts": artifacts_valid and len(artifact_paths) >= 2
        and bool(artifact_suffixes & {".log", ".txt", ".jsonl"})
        and bool(artifact_suffixes & {".bmp", ".jpg", ".jpeg", ".png"}),
    }
    return {
        "target": target, "passed": all(checks.values()), "checks": checks,
        "device": device, "claims": claims, "metrics": metrics,
        "source_report": str(path), "artifact_paths": artifact_paths,
    }


def qualify_device_template_matrix(
    openxr_qualification: str | Path,
    handheld_ar_qualification: str | Path,
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
) -> dict[str, Any]:
    """Aggregate real headset and phone runs into the starter-device parity gate."""
    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    target_rows: list[dict[str, Any]] = []
    for target, source in (
        ("openxr", openxr_qualification),
        ("handheld_ar", handheld_ar_qualification),
    ):
        path, report = _load(source)
        target_rows.append(_validate_target(path, report, target))

    captured: list[str] = []
    captured_hashes: dict[str, str] = {}
    for row in target_rows:
        target_root = output / "inputs" / row["target"]
        target_root.mkdir(parents=True, exist_ok=True)
        source_report = Path(row["source_report"])
        report_destination = target_root / "qualification.json"
        if source_report.is_file():
            shutil.copy2(source_report, report_destination)
            captured.append(str(report_destination))
            captured_hashes[str(report_destination)] = _sha256(report_destination)
        for index, source in enumerate(row.pop("artifact_paths"), start=1):
            destination = target_root / f"artifact-{index:02d}{source.suffix}"
            shutil.copy2(source, destination)
            captured.append(str(destination))
            captured_hashes[str(destination)] = _sha256(destination)

    checks = {
        "openxr_physical_template": next(row["passed"] for row in target_rows if row["target"] == "openxr"),
        "handheld_ar_physical_template": next(row["passed"] for row in target_rows if row["target"] == "handheld_ar"),
        "target_matrix_complete": {row["target"] for row in target_rows} == set(REQUIRED_CLAIMS),
        "distinct_physical_devices": len({
            str(row["device"].get("fingerprint") or "") for row in target_rows
        }) == len(REQUIRED_CLAIMS),
        "artifacts_captured": len(captured) >= 6,
    }
    passed = all(checks.values())
    verified_at = datetime.now(timezone.utc).isoformat()
    report_path = output / "device_template_matrix_qualification.json"
    receipt_path = output / "templates.device_matrix.json"
    report = {
        "schema": SCHEMA, "gate_id": "templates.device_matrix",
        "benchmark_id": BENCHMARK_ID, "unreal_reference": str(unreal_reference),
        "status": "passed" if passed else "failed", "verified_at": verified_at,
        "checks": checks, "failed_checks": [name for name, value in checks.items() if not value],
        "targets": target_rows, "captured_artifacts": captured,
        "captured_artifact_sha256": captured_hashes,
    }
    report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    receipt = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "templates.device_matrix", "status": report["status"],
        "unreal_reference": str(unreal_reference), "benchmark_id": BENCHMARK_ID,
        "verified_at": verified_at,
        "metrics": {
            "qualified_target_count": sum(row["passed"] for row in target_rows),
            "target_count": len(target_rows),
            "device_models": [str(row["device"].get("model") or "") for row in target_rows],
        },
        "artifacts": [str(report_path), *captured],
    }
    receipt_path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return {
        **report, "report_path": str(report_path), "receipt": receipt,
        "receipt_path": str(receipt_path),
    }


__all__ = [
    "BENCHMARK_ID", "REQUIRED_CLAIMS", "SCHEMA", "TARGET_SCHEMA",
    "device_template_target_contract", "qualify_device_template_matrix",
]
