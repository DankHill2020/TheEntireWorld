"""One evidence boundary for Engine, DCC, FX, and performance readiness."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any

from tech_connector.game_engine.assets.asset_type_registry import BUILTIN_ASSET_TYPES
from tech_connector.game_engine.integration.dcc_offline_api_qualification_service import (
    qualify_offline_dcc_api_contracts,
)
from tech_connector.game_engine.integration.dcc_host_qualification_service import (
    HOST_ROLE_PROFILES,
    qualification_ledger,
    validate_host_qualification_receipt,
)
from tech_connector.game_engine.integration.fx_qualification_service import (
    load_realtime_fx_qualification,
    validate_realtime_fx_qualification,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
    load_latest_playable_project_qualification,
    load_parity_evidence,
)
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    playable_project_source_fingerprint,
)
from tech_connector.services.local_model_performance_service import (
    local_model_performance_health,
)
from tech_connector.services.ui_performance_service import ui_performance_health


INDUSTRY_READINESS_SCHEMA = "tech_connector.industry_readiness.v1"
PLATFORM_EVIDENCE_MAX_AGE_SECONDS = 7.0 * 24.0 * 60.0 * 60.0
CHARACTER_EVIDENCE_MAX_AGE_SECONDS = 7.0 * 24.0 * 60.0 * 60.0
PRODUCTION_EVIDENCE_MAX_AGE_SECONDS = 7.0 * 24.0 * 60.0 * 60.0


def _load_live_dcc_evidence() -> dict[str, Any]:
    """Validate canonical live-host receipts rather than reusing an offline-only count."""

    ledger = qualification_ledger()
    receipts = dict(ledger.get("receipts") or {})
    hosts: list[dict[str, Any]] = []
    for host in HOST_ROLE_PROFILES:
        receipt = receipts.get(host)
        validation = validate_host_qualification_receipt(
            host, receipt, require_live_sessions=False,
        )
        hosts.append({
            "host": host,
            "recorded": isinstance(receipt, dict),
            "live_readback": bool(dict(receipt or {}).get("live_readback")),
            "valid": validation.get("valid") is True,
            "status": str(validation.get("status") or "invalid"),
            "gates": list(validation.get("gates") or ()),
            "receipt_id": str(validation.get("receipt_id") or ""),
            "age_seconds": validation.get("age_seconds"),
            "live_session_count": len(dict(receipt or {}).get("responding_sessions") or ()),
        })
    return {
        "ledger_path": str(ledger.get("path") or ""),
        "host_count": len(hosts),
        "recorded_hosts": sum(row["recorded"] for row in hosts),
        "live_host_verified": sum(row["valid"] for row in hosts),
        "hosts": hosts,
    }


def _load_platform_evidence(source_root: Path, evidence_root: Path) -> dict[str, Any]:
    """Load a fresh source-matched platform receipt without promoting planned targets."""

    path = evidence_root / "runtime_platforms" / "runtime_platform_matrix_readiness.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        report = {}
    if not isinstance(report, dict):
        report = {}
    gates: list[str] = []
    if report.get("schema") != "tech_connector.runtime_platform_matrix_readiness.v2":
        gates.append("schema")
    expected_fingerprint = playable_project_source_fingerprint(source_root)
    if report.get("source_fingerprint") != expected_fingerprint:
        gates.append("source_fingerprint")
    age_seconds: float | None = None
    try:
        verified_at = datetime.fromisoformat(str(report.get("verified_at") or "").replace("Z", "+00:00"))
        age_seconds = max(0.0, (datetime.now(timezone.utc) - verified_at).total_seconds())
        if age_seconds > PLATFORM_EVIDENCE_MAX_AGE_SECONDS:
            gates.append("freshness")
    except ValueError:
        gates.append("verified_at")
    targets = list(report.get("targets") or ())
    checks = dict(report.get("checks") or {})
    if not targets:
        gates.append("targets")
    return {
        "valid": not gates,
        "gates": gates,
        "age_seconds": age_seconds,
        "path": str(path),
        "checks": checks,
        "targets": targets,
        "report_status": str(report.get("status") or "missing"),
        "source_fingerprint": str(report.get("source_fingerprint") or ""),
        "windows_renderer_qualification": dict(report.get("windows_renderer_qualification") or {}),
    }


def _platform_shipping_score(evidence: dict[str, Any]) -> int:
    """Score only executed platform evidence; signing/certification remains outside this gate."""

    if not evidence.get("valid"):
        return 0
    checks = dict(evidence.get("checks") or {})
    score = 0
    if all(checks.get(key) is True for key in (
        "all_reference_targets_reported",
        "supported_claims_have_builders",
        "unavailable_targets_not_claimed_supported",
    )):
        score += 20
    if checks.get("current_host_package_executed") is True:
        score += 8
    if checks.get("windows_package_executed") is True:
        score += 8
    if checks.get("android_runtime_executed") is True:
        score += 6
    if checks.get("android_app_bundle_deployed") is True:
        score += 6
    if checks.get("web_runtime_executed") is True:
        score += 6
    if checks.get("full_reference_hardware_matrix") is True:
        score += 18
    renderer = dict(evidence.get("windows_renderer_qualification") or {})
    if (
        renderer.get("valid") is True
        and renderer.get("status") == "passed"
        and renderer.get("backend") == "d3d12"
    ):
        score += 4
    return min(76, score)


def _load_production_qualification(
    source_root: Path,
    evidence_root: Path,
    *,
    directory: str,
    filename: str,
    schema: str,
) -> dict[str, Any]:
    """Load a fresh, source-bound qualification whose executable checks all passed."""

    path = evidence_root / directory / filename
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        report = {}
    if not isinstance(report, dict):
        report = {}
    gates: list[str] = []
    if report.get("schema") != schema:
        gates.append("schema")
    if report.get("source_fingerprint") != playable_project_source_fingerprint(source_root):
        gates.append("source_fingerprint")
    age_seconds: float | None = None
    try:
        verified_at = datetime.fromisoformat(str(report.get("verified_at") or "").replace("Z", "+00:00"))
        age_seconds = max(0.0, (datetime.now(timezone.utc) - verified_at).total_seconds())
        if age_seconds > PRODUCTION_EVIDENCE_MAX_AGE_SECONDS:
            gates.append("freshness")
    except ValueError:
        gates.append("verified_at")
    checks = dict(report.get("checks") or {})
    if report.get("status") != "passed":
        gates.append("status")
    if not checks or not all(value is True for value in checks.values()):
        gates.append("checks")
    return {
        "valid": not gates,
        "gates": list(dict.fromkeys(gates)),
        "age_seconds": age_seconds,
        "path": str(path),
        "status": str(report.get("status") or "missing"),
        "checks": checks,
        "metrics": dict(report.get("metrics") or {}),
        "source_fingerprint": str(report.get("source_fingerprint") or ""),
    }


def _load_character_evidence(source_root: Path, evidence_root: Path) -> dict[str, Any]:
    """Load current action/facial evidence and distinguish source checks from native execution."""

    path = evidence_root / "action_motion_facial" / "action_motion_facial_qualification.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        report = {}
    if not isinstance(report, dict):
        report = {}
    gates: list[str] = []
    if report.get("schema") != "tech_connector.action_motion_facial_qualification.v2":
        gates.append("schema")
    if report.get("source_fingerprint") != playable_project_source_fingerprint(source_root):
        gates.append("source_fingerprint")
    age_seconds: float | None = None
    try:
        verified_at = datetime.fromisoformat(str(report.get("verified_at") or "").replace("Z", "+00:00"))
        age_seconds = max(0.0, (datetime.now(timezone.utc) - verified_at).total_seconds())
        if age_seconds > CHARACTER_EVIDENCE_MAX_AGE_SECONDS:
            gates.append("freshness")
    except ValueError:
        gates.append("verified_at")
    checks = dict(report.get("checks") or {})
    source_contract_passed = report.get("status") == "passed" and bool(checks) and all(checks.values())
    native_execution = dict(dict(report.get("facial_animation") or {}).get("native_runtime_execution") or {})
    return {
        "valid": not gates,
        "gates": gates,
        "age_seconds": age_seconds,
        "path": str(path),
        "source_contract_passed": source_contract_passed,
        "native_runtime_executed": native_execution.get("status") == "passed",
        "native_runtime_execution": native_execution,
    }


def _animation_character_score(
    evidence: dict[str, Any], production_evidence: dict[str, Any] | None = None,
) -> int:
    """Keep human/art-content parity gated while crediting executable native facial proof."""

    score = 50
    if evidence.get("valid") and evidence.get("source_contract_passed"):
        score += 12
    if evidence.get("valid") and evidence.get("native_runtime_executed"):
        score += 10
    if dict(production_evidence or {}).get("valid") is True:
        score += 12
    return min(84, score)

def build_industry_readiness_report(*, refresh: bool = False) -> dict[str, Any]:
    """Return the shared, fail-closed industry assessment used by API clients."""

    source_root = Path(__file__).resolve().parents[3]
    evidence_root = source_root / ".tech_connector" / "qualification"
    maturity = Counter(asset.maturity for asset in BUILTIN_ASSET_TYPES)
    dcc = qualify_offline_dcc_api_contracts(refresh=refresh)
    live_dcc = _load_live_dcc_evidence()
    ui_health = ui_performance_health()
    model_health = local_model_performance_health()
    parity_receipts = load_parity_evidence(evidence_root)
    playable = load_latest_playable_project_qualification(source_root, evidence_root)
    parity = build_unreal_parity_scorecard(
        source_root, receipts=parity_receipts,
        playable_project_receipt=playable or None,
    )
    parity_scores = {
        str(row["dimension_id"]): int(row["score"])
        for row in parity["dimensions"]
    }
    parity_gates = {
        str(gate["gate_id"]): gate
        for dimension in parity["dimensions"] for gate in dimension["gates"]
    }
    fx_path = evidence_root / "realtime_fx" / "realtime_fx_qualification.json"
    fx_receipt = load_realtime_fx_qualification(fx_path)
    fx_validation = validate_realtime_fx_qualification(
        source_root, fx_receipt, require_production_backend=True,
    )
    platform_evidence = _load_platform_evidence(source_root, evidence_root)
    platform_score = _platform_shipping_score(platform_evidence)
    character_evidence = _load_character_evidence(source_root, evidence_root)
    character_production_evidence = _load_production_qualification(
        source_root, evidence_root,
        directory="character_production",
        filename="character_production_qualification.json",
        schema="tech_connector.character_production_qualification.v3",
    )
    fx_authoring_evidence = _load_production_qualification(
        source_root, evidence_root,
        directory="fx_authoring",
        filename="fx_authoring_qualification.json",
        schema="tech_connector.fx_authoring_qualification.v1",
    )
    dcc_total = max(1, int(dcc["summary"].get("host_count") or 0))
    dcc_offline = int(dcc["summary"].get("offline_api_qualified") or 0)
    dcc_live = int(live_dcc.get("live_host_verified") or 0)
    dcc_score = round(55 * dcc_offline / dcc_total + 45 * dcc_live / dcc_total)
    domain_scores = {
        "unified_prompt_context": parity_scores.get("prompt_driven", 0),
        "dcc_integration": dcc_score,
        "game_runtime": parity_scores.get("core_runtime", 0),
        "templates_gameplay": parity_scores.get("starter_templates", 0),
        "animation_characters": _animation_character_score(
            character_evidence, character_production_evidence,
        ),
        "editor_ux": parity_scores.get("traditional_editor_ux", 0),
        "fx_simulation": min(
            82,
            (70 if fx_validation["valid"] else 45)
            + (12 if fx_authoring_evidence["valid"] else 0),
        ),
        "native_specialist_dcc_depth": 43 if dcc_live == 0 else min(100, 43 + round(57 * dcc_live / dcc_total)),
        "production_qualification": parity_scores.get("production_depth", 0),
        "platforms_shipping": platform_score,
    }
    overall = round(sum(domain_scores.values()) / len(domain_scores))
    blocked_gates = [
        gate for dimension in parity["dimensions"] for gate in dimension["gates"]
        if gate["status"] != "passed"
    ]
    blockers = [
        str(gate.get("blocker") or gate.get("next_action") or gate["label"])
        for gate in blocked_gates
    ]
    if maturity.get("authoring_preview", 0) or maturity.get("experimental", 0):
        blockers.append("Promote representative preview and experimental asset families only after runtime and production qualification.")
    if dcc_live < dcc_total:
        blockers.append("Complete live-host version matrices and repeatable golden DCC roundtrips.")
    if not fx_validation["valid"]:
        blockers.append("Pass the current production-backend realtime FX qualification.")
    if not fx_authoring_evidence["valid"]:
        blockers.append("Pass the source-bound FX authoring, inspection, debugging, and profiling qualification.")
    if not character_production_evidence["valid"]:
        blockers.append("Pass the source-bound FACS, groom, facial-performance, and character-LOD qualification.")
    blockers.append("Collect the required real artist, animator, developer, and player evaluation sessions.")
    if int(dcc["summary"].get("failed") or 0):
        blockers.insert(0, "Repair every failing offline DCC callable and workflow contract.")
    if ui_health.get("status") == "over_budget":
        blockers.insert(0, "Resolve recorded UI interaction budget violations.")
    elif (
        ui_health.get("status") == "no_evidence"
        and dict(parity_gates.get("ux.accessibility_latency") or {}).get("status") != "passed"
    ):
        blockers.insert(0, "Collect UI interaction telemetry before making a release performance claim.")
    if model_health.get("status") == "degraded":
        blockers.insert(0, "Reduce recorded local-model timeouts and rejected repair calls.")
    elif (
        model_health.get("status") == "no_evidence"
        and dict(parity_gates.get("prompt.local_models") or {}).get("status") != "passed"
    ):
        blockers.insert(0, "Collect local-model inference telemetry before making a release performance claim.")

    return {
        "schema": INDUSTRY_READINESS_SCHEMA,
        "claim": "unified_ai_production_cockpit_with_capable_native_runtime",
        "standalone_industry_parity": False,
        "overall_percent": overall,
        "domain_scores": domain_scores,
        "score_basis": {
            "unreal_parity": {
                "overall": parity["overall"],
                "dimensions": parity_scores,
            },
            "dcc_offline_weight": 55,
            "dcc_live_weight": 45,
            "fx_production_qualification": fx_validation,
            "fx_authoring_qualification": fx_authoring_evidence,
            "runtime_platform_qualification": platform_evidence,
            "animation_character_qualification": character_evidence,
            "character_production_qualification": character_production_evidence,
        },
        "evidence": {
            "asset_type_count": len(BUILTIN_ASSET_TYPES),
            "asset_maturity_counts": dict(sorted(maturity.items())),
            "dcc": {
                "host_count": dcc["summary"]["host_count"],
                "offline_api_qualified": dcc["summary"]["offline_api_qualified"],
                "failed": dcc["summary"]["failed"],
                "typed_operation_count": dcc["summary"]["typed_operation_count"],
                "live_host_verified": dcc_live,
                "live_qualification": live_dcc,
                "failed_hosts": [
                    row["host"] for row in dcc["hosts"] if row["status"] == "failed"
                ],
            },
            "ui_performance": ui_health,
            "local_model_performance": model_health,
            "persistent_performance_qualification": {
                "ui": dict(parity_gates.get("ux.accessibility_latency") or {}),
                "local_models": dict(parity_gates.get("prompt.local_models") or {}),
            },
            "realtime_fx": {
                "receipt_path": str(fx_path),
                "validation": fx_validation,
                "production_backend_qualification": dict(
                    fx_receipt.get("production_backend_qualification") or {}
                ),
                "gpu_qualification": dict(fx_receipt.get("gpu_qualification") or {}),
            },
            "fx_authoring": fx_authoring_evidence,
            "runtime_platforms": platform_evidence,
            "animation_characters": character_evidence,
            "character_production": character_production_evidence,
        },
        "priority_blockers": list(dict.fromkeys(blockers)),
        "limitations": [
            "Character, specialist-DCC, and platform percentages retain explicit policy components where no complete cross-product benchmark exists.",
            "Offline DCC qualification does not claim that a vendor application executed.",
            "Registered asset and operation counts do not establish production parity.",
            "Human quality and playtest evidence cannot be synthesized by repository tests.",
        ],
    }


__all__ = ["INDUSTRY_READINESS_SCHEMA", "build_industry_readiness_report"]
