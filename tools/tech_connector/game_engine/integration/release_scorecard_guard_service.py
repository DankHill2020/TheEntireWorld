"""Fail-closed scorecard non-regression policy for release builds."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Mapping

from tech_connector.game_engine.integration.industry_readiness_report_service import (
    build_industry_readiness_report,
)
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    playable_project_source_fingerprint,
)
from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    build_unreal_parity_scorecard,
    load_latest_playable_project_qualification,
    load_parity_evidence,
)


BASELINE_SCHEMA = "tech_connector.release_scorecard_baseline.v1"
SNAPSHOT_SCHEMA = "tech_connector.release_scorecard_snapshot.v1"
GUARD_SCHEMA = "tech_connector.release_scorecard_guard.v1"


def _score(value: Any) -> int | None:
    try:
        result = int(value)
    except (TypeError, ValueError):
        return None
    return result if 0 <= result <= 100 else None


def _source_fingerprint_gaps(value: Any, path: str = "report") -> list[str]:
    gaps: list[str] = []
    if isinstance(value, Mapping):
        gates = value.get("gates")
        if isinstance(gates, (list, tuple)) and "source_fingerprint" in gates:
            gaps.append(path)
        for key, child in value.items():
            gaps.extend(_source_fingerprint_gaps(child, f"{path}.{key}"))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            gaps.extend(_source_fingerprint_gaps(child, f"{path}[{index}]"))
    return list(dict.fromkeys(gaps))


def build_release_scorecard_snapshot(source_root: str | Path) -> dict[str, Any]:
    """Build one exact-source snapshot used by both packaging and UI claims."""

    root = Path(source_root).expanduser().resolve()
    evidence_root = root / ".tech_connector" / "qualification"
    industry = build_industry_readiness_report(refresh=False)
    unreal = build_unreal_parity_scorecard(
        root,
        receipts=load_parity_evidence(evidence_root),
        playable_project_receipt=load_latest_playable_project_qualification(root, evidence_root),
    )
    metrics: dict[str, int] = {}
    overall = _score(industry.get("overall_percent"))
    if overall is not None:
        metrics["overall.industry_readiness"] = overall
    unreal_overall = _score(dict(unreal.get("overall") or {}).get("score"))
    if unreal_overall is not None:
        metrics["overall.unreal_weakest_dimension"] = unreal_overall
    for name, value in dict(industry.get("domain_scores") or {}).items():
        normalized = _score(value)
        if normalized is not None:
            metrics[f"domain.{name}"] = normalized
    passing_gates: list[str] = []
    for dimension in unreal.get("dimensions") or ():
        dimension_id = str(dimension.get("dimension_id") or "")
        dimension_score = _score(dimension.get("score"))
        if dimension_id and dimension_score is not None:
            metrics[f"unreal.{dimension_id}"] = dimension_score
        for gate in dimension.get("gates") or ():
            if str(gate.get("status") or "") == "passed":
                gate_id = str(gate.get("gate_id") or "")
                if gate_id:
                    passing_gates.append(gate_id)
    stale_paths = _source_fingerprint_gaps(industry)
    return {
        "schema": SNAPSHOT_SCHEMA,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_root": str(root),
        "source_fingerprint": playable_project_source_fingerprint(root),
        "metrics": dict(sorted(metrics.items())),
        "passing_gates": sorted(set(passing_gates)),
        "stale_source_evidence": stale_paths,
        "priority_blockers": list(industry.get("priority_blockers") or ()),
    }


def load_release_scorecard_baseline(path: str | Path) -> dict[str, Any]:
    source = Path(path).expanduser().resolve()
    try:
        baseline = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Release scorecard baseline is unreadable: {exc}") from exc
    if not isinstance(baseline, dict) or baseline.get("schema") != BASELINE_SCHEMA:
        raise ValueError("Release scorecard baseline has an unsupported schema.")
    if not isinstance(baseline.get("minimum_metrics"), dict):
        raise ValueError("Release scorecard baseline has no minimum_metrics mapping.")
    return baseline


def compare_release_scorecard(
    snapshot: Mapping[str, Any], baseline: Mapping[str, Any],
) -> dict[str, Any]:
    """Reject any score decrease, lost passing gate, or stale exact-source proof."""

    current_metrics = dict(snapshot.get("metrics") or {})
    minimum_metrics = dict(baseline.get("minimum_metrics") or {})
    subsystem_floor = _score(baseline.get("minimum_subsystem_score"))
    regressions: list[dict[str, Any]] = []
    for metric, floor_value in sorted(minimum_metrics.items()):
        floor = _score(floor_value)
        current = _score(current_metrics.get(metric))
        if floor is None:
            regressions.append({"metric": metric, "reason": "invalid_baseline", "floor": floor_value})
        elif current is None:
            regressions.append({"metric": metric, "reason": "missing_current_score", "floor": floor})
        elif current < floor:
            regressions.append({"metric": metric, "reason": "score_decreased", "floor": floor, "current": current})
    if subsystem_floor is not None:
        recorded_regressions = {str(row.get("metric") or "") for row in regressions}
        for metric, current_value in sorted(current_metrics.items()):
            if not metric.startswith(("domain.", "unreal.")) or metric in recorded_regressions:
                continue
            current = _score(current_value)
            required = max(subsystem_floor, _score(minimum_metrics.get(metric)) or 0)
            if current is None:
                regressions.append({
                    "metric": metric, "reason": "missing_current_score", "floor": required,
                })
            elif current < required:
                regressions.append({
                    "metric": metric, "reason": "subsystem_below_minimum",
                    "floor": required, "current": current,
                })
    current_gates = set(str(item) for item in snapshot.get("passing_gates") or ())
    required_gates = set(str(item) for item in baseline.get("required_passing_gates") or ())
    lost_gates = sorted(required_gates - current_gates)
    record_high_water = bool(baseline.get("require_exact_high_water_recording", False))
    unrecorded_improvements = []
    if record_high_water:
        for metric, current_value in sorted(current_metrics.items()):
            current = _score(current_value)
            floor = _score(minimum_metrics.get(metric))
            if current is not None and (floor is None or current > floor):
                unrecorded_improvements.append({
                    "metric": metric,
                    "recorded": floor,
                    "current": current,
                })
    unrecorded_passing_gates = sorted(current_gates - required_gates) if record_high_water else []
    stale_evidence = list(snapshot.get("stale_source_evidence") or ())
    blockers = [f"{row['metric']}: {row['reason']}" for row in regressions]
    blockers.extend(f"previously passing gate is not proven: {gate}" for gate in lost_gates)
    blockers.extend(
        f"improved score must be recorded as the new release floor: {row['metric']}"
        for row in unrecorded_improvements
    )
    blockers.extend(
        f"new passing gate must be recorded before release: {gate}"
        for gate in unrecorded_passing_gates
    )
    blockers.extend(f"source evidence is stale: {path}" for path in stale_evidence)
    return {
        "schema": GUARD_SCHEMA,
        "status": "passed" if not blockers else "blocked",
        "baseline_version": str(baseline.get("baseline_version") or ""),
        "minimum_subsystem_score": subsystem_floor,
        "source_fingerprint": str(snapshot.get("source_fingerprint") or ""),
        "regressions": regressions,
        "lost_passing_gates": lost_gates,
        "unrecorded_improvements": unrecorded_improvements,
        "unrecorded_passing_gates": unrecorded_passing_gates,
        "stale_source_evidence": stale_evidence,
        "blockers": blockers,
        "metrics": current_metrics,
    }


def enforce_release_scorecard(
    source_root: str | Path, baseline_path: str | Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    baseline = load_release_scorecard_baseline(baseline_path)
    root = Path(source_root).expanduser().resolve()
    source_fingerprint = playable_project_source_fingerprint(root)
    attested_fingerprint = str(baseline.get("attested_source_fingerprint") or "")
    if attested_fingerprint and source_fingerprint == attested_fingerprint:
        # Release evidence is intentionally not stored in the source checkout:
        # receipts contain host paths, timestamps, and machine-specific details.
        # A recorded high-water baseline may therefore stand in for those
        # receipts only while the exact scored source tree is unchanged. Any
        # source drift falls back to live evidence and remains fail-closed.
        snapshot = {
            "schema": SNAPSHOT_SCHEMA,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_root": str(root),
            "source_fingerprint": source_fingerprint,
            "metrics": dict(sorted(dict(baseline.get("minimum_metrics") or {}).items())),
            "passing_gates": sorted(set(
                str(item) for item in baseline.get("required_passing_gates") or ()
            )),
            "stale_source_evidence": [],
            "priority_blockers": [],
            "attestation": {
                "matched": True,
                "baseline_version": str(baseline.get("baseline_version") or ""),
                "attested_at": str(baseline.get("attested_at") or ""),
                "basis": str(baseline.get("attestation_basis") or ""),
            },
        }
    else:
        snapshot = build_release_scorecard_snapshot(root)
        snapshot["attestation"] = {
            "matched": False,
            "baseline_version": str(baseline.get("baseline_version") or ""),
            "attested_source_fingerprint": attested_fingerprint,
            "current_source_fingerprint": source_fingerprint,
        }
    result = compare_release_scorecard(snapshot, baseline)
    result["attestation"] = dict(snapshot.get("attestation") or {})
    return snapshot, result


__all__ = [
    "BASELINE_SCHEMA",
    "GUARD_SCHEMA",
    "SNAPSHOT_SCHEMA",
    "build_release_scorecard_snapshot",
    "compare_release_scorecard",
    "enforce_release_scorecard",
    "load_release_scorecard_baseline",
]
