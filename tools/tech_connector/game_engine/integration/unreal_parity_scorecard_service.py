"""Fail-closed, evidence-backed Unreal parity scorecard.

The scorecard deliberately separates registered surface area from demonstrated
parity. A dimension reaches 100 only when every weighted gate for the pinned
Unreal reference passes with fresh, inspectable evidence.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from tech_connector.game_engine.authoring.game_template_service import audit_game_template_parity
from tech_connector.game_engine.integration.engine_prompt_parity_service import (
    engine_prompt_parity_report,
    validate_engine_prompt_parity,
)
from tech_connector.game_engine.integration.playable_project_qualification_service import (
    load_playable_project_qualification,
    playable_project_source_fingerprint,
    validate_playable_project_qualification,
)


UNREAL_PARITY_SCORECARD_SCHEMA = "tech_connector.unreal_parity_scorecard.v1"
UNREAL_PARITY_EVIDENCE_SCHEMA = "tech_connector.unreal_parity_evidence.v1"
DEFAULT_UNREAL_REFERENCE = "5.8"
DEFAULT_MAX_EVIDENCE_AGE_SECONDS = 30.0 * 24.0 * 60.0 * 60.0
PRODUCTION_SOAK_BENCHMARK_ID = "unreal-5.8-seven-project-core-slice-soak-v2"
PRODUCTION_SOAK_CORE_SLICES = frozenset({
    "third_person/combat",
    "fighting/versus",
    "first_person/arena_shooter",
})
EVIDENCE_PAYLOAD_DIRECTORIES = frozenset({
    ".git", "assets", "binaries", "cache", "content", "derived_data",
    "intermediate", "node_modules", "packages", "runs", "saved", "workspace",
    "workspaces",
})
EVIDENCE_ROOT_DIRECTORIES = frozenset({
    "acceptance", "benchmark", "benchmarks", "evidence", "qualification", "qualifications",
})


@dataclass(frozen=True)
class ParityGateDefinition:
    gate_id: str
    label: str
    weight: int
    evidence_kind: str
    next_action: str


@dataclass(frozen=True)
class ParityDimensionDefinition:
    dimension_id: str
    label: str
    gates: tuple[ParityGateDefinition, ...]


def _gate(gate_id: str, label: str, weight: int, evidence_kind: str, next_action: str) -> ParityGateDefinition:
    return ParityGateDefinition(gate_id, label, weight, evidence_kind, next_action)


PARITY_DIMENSIONS: tuple[ParityDimensionDefinition, ...] = (
    ParityDimensionDefinition("prompt_driven", "Prompt-driven creation and editing", (
        _gate("prompt.registered_surface", "Registered operation coverage", 15, "automatic", "Pair every Unreal prompt operation with a truthful native implementation or shared-platform equivalent."),
        _gate("prompt.safety_contracts", "Preview, validation and recovery contracts", 15, "automatic", "Close every prompt parity validation issue."),
        _gate("prompt.context_resolution", "Active and referential context task corpus", 20, "benchmark", "Pass the pinned this/here/selection/function/object context corpus without manual attachment."),
        _gate("prompt.local_models", "Local-model task completion", 20, "benchmark", "Meet the pinned local-model success, structured-output and recovery thresholds."),
        _gate("prompt.cloud_models", "Cloud-model task completion", 15, "benchmark", "Meet the same task contract with configured cloud models and permissions."),
        _gate("prompt.multistep_recovery", "Multi-step debugging and recovery", 15, "benchmark", "Pass repository exploration, multi-file repair, tests and retry scenarios end to end."),
    )),
    ParityDimensionDefinition("starter_templates", "Starter templates and playable prototypes", (
        _gate("templates.catalog", "Unreal template and variant catalog", 10, "automatic", "Add every missing Unreal reference template and variant."),
        _gate("templates.runtime_contracts", "Complete native runtime contracts", 20, "automatic", "Promote every core/fallback template only after all required behavior is native and qualified."),
        _gate("templates.desktop_matrix", "Packaged desktop template matrix", 25, "qualification", "Run the fresh 20-template generate/cook/package/render/performance qualification."),
        _gate("templates.device_matrix", "Native XR, AR and target-device matrix", 15, "benchmark", "Qualify VR and AR on real target devices rather than desktop fallback."),
        _gate("templates.task_parity", "Reference gameplay task parity", 20, "benchmark", "Pass matched Unreal gameplay and authoring tasks for every template family."),
        _gate("templates.visual_performance", "Visual and performance comparison", 10, "benchmark", "Meet pinned frame, fidelity and interaction baselines on the supported hardware matrix."),
    )),
    ParityDimensionDefinition("traditional_editor_ux", "Traditional editor UX", (
        _gate("ux.viewport", "Viewport selection, transforms, snapping and placement", 25, "benchmark", "Pass mouse, keyboard, gizmo, placement and multi-selection workflows."),
        _gate("ux.assets", "Asset import, reimport, inspect and dependency workflows", 15, "benchmark", "Pass lossless import/reimport, dependency and revision task benchmarks."),
        _gate("ux.specialized_editors", "Specialized graph, animation, VFX and sequence editors", 20, "benchmark", "Reach the pinned task coverage in each specialized editor."),
        _gate("ux.undo_recovery", "Undo, checkpoints, crash recovery and tab safety", 15, "benchmark", "Prove transactional undo/redo and recovery across destructive editor workflows."),
        _gate("ux.accessibility_latency", "Accessibility and interaction latency", 10, "benchmark", "Meet keyboard, screen-reader, DPI and input-latency thresholds."),
        _gate("ux.comparative_tasks", "Comparative completion time and error rate", 15, "benchmark", "Match the pinned Unreal task-time and error-rate envelope."),
    )),
    ParityDimensionDefinition("core_runtime", "Core runtime breadth", (
        _gate("runtime.rendering", "Rendering, materials, lighting and shaders", 20, "benchmark", "Pass golden scenes and supported-GPU rendering baselines."),
        _gate("runtime.physics", "Physics, collision and vehicles", 15, "benchmark", "Pass stability, determinism, scale and vehicle behavior suites."),
        _gate("runtime.animation", "Animation, deformation, IK and rig runtime", 15, "benchmark", "Pass character, blend, retargeting, IK and deformation golden scenes."),
        _gate("runtime.audio_ui", "Audio and runtime UI", 10, "benchmark", "Pass mixing, spatial audio, accessibility and responsive UI suites."),
        _gate("runtime.world_ai", "Navigation, AI and streamed worlds", 15, "benchmark", "Pass large-world streaming, navigation, crowd and AI workload suites."),
        _gate("runtime.networking", "Replication, prediction and multiplayer", 15, "benchmark", "Pass multiple-client, cross-machine, ownership, travel and adverse-network suites."),
        _gate("runtime.platforms", "Supported runtime platform matrix", 10, "benchmark", "Qualify every claimed desktop, console, mobile and XR runtime target."),
    )),
    ParityDimensionDefinition("production_depth", "Production/AAA depth and scale", (
        _gate("production.large_worlds", "Large-world authoring and collaboration", 15, "benchmark", "Qualify partitioned worlds, data layers, HLODs, collaboration and source-control scale."),
        _gate("production.renderer", "Production renderer and content scale", 15, "benchmark", "Qualify shader compilation, streaming, high-density scenes and supported hardware."),
        _gate("production.asset_pipeline", "Production import, build and cooking pipeline", 15, "benchmark", "Pass incremental build, reimport, derived-data and large-depot benchmarks."),
        _gate("production.network_scale", "Multi-machine server and client scale", 15, "benchmark", "Pass dedicated-server, multi-client, security and long-running network tests."),
        _gate("production.profiling", "CPU, GPU, memory, asset, UI, audio and network profiling", 10, "benchmark", "Provide correlated capture and actionable drill-down for every production subsystem."),
        _gate("production.shipping", "Packaging, deployment and platform certification", 15, "benchmark", "Pass shipping builds, updates, signing and target-platform certification gates."),
        _gate("production.save_recovery", "Save migration, crash recovery and rollback", 10, "benchmark", "Qualify version migration, autosave recovery, checkpoints and rollback."),
        _gate("production.soak_golden", "Soak, scale and golden-project qualification", 5, "benchmark", "Pass long-running soak and representative production-project gates."),
    )),
)


def build_unreal_parity_scorecard(
    source_root: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    receipts: Iterable[Mapping[str, Any]] = (),
    playable_project_receipt: Mapping[str, Any] | None = None,
    max_evidence_age_seconds: float = DEFAULT_MAX_EVIDENCE_AGE_SECONDS,
) -> dict[str, Any]:
    """Build a strict scorecard; missing or stale evidence fails closed."""

    root = Path(source_root).expanduser().resolve()
    receipt_index = _valid_receipt_index(
        receipts, unreal_reference=unreal_reference,
        max_age_seconds=max_evidence_age_seconds,
        artifact_root=root,
    )
    automatic = _automatic_gate_evidence(root, playable_project_receipt)
    dimensions: list[dict[str, Any]] = []
    for definition in PARITY_DIMENSIONS:
        gate_rows: list[dict[str, Any]] = []
        for gate in definition.gates:
            automatic_evidence = automatic.get(gate.gate_id)
            receipt_evidence = receipt_index.get(gate.gate_id)
            evidence = (
                automatic_evidence if automatic_evidence and automatic_evidence.get("passed")
                else receipt_evidence if receipt_evidence and receipt_evidence.get("passed")
                else automatic_evidence or receipt_evidence
            )
            passed = bool(evidence and evidence.get("passed"))
            gate_rows.append({
                **asdict(gate),
                "status": "passed" if passed else "blocked",
                "earned_weight": gate.weight if passed else 0,
                "evidence": dict(evidence or {}),
                "blocker": "" if passed else gate.next_action,
            })
        score = sum(row["earned_weight"] for row in gate_rows)
        dimensions.append({
            "dimension_id": definition.dimension_id,
            "label": definition.label,
            "score": score,
            "status": "parity_demonstrated" if score == 100 else "blocked",
            "gates": gate_rows,
            "blockers": [row["blocker"] for row in gate_rows if row["blocker"]],
        })
    overall_score = min((row["score"] for row in dimensions), default=0)
    overall = {
        "dimension_id": "overall_practical_parity",
        "label": "Overall practical parity",
        "score": overall_score,
        "status": "parity_demonstrated" if overall_score == 100 else "blocked",
        "scoring_rule": "weakest_dimension",
        "blockers": [
            f"{row['label']}: {row['score']}%"
            for row in dimensions if row["score"] < 100
        ],
    }
    return {
        "schema": UNREAL_PARITY_SCORECARD_SCHEMA,
        "unreal_reference": str(unreal_reference),
        "source_root": str(root),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dimensions": dimensions,
        "overall": overall,
        "all_dimensions_at_100": overall_score == 100 and all(row["score"] == 100 for row in dimensions),
        "interpretation": (
            "A score is the sum of passed weighted gates, not an estimate of feature count. "
            "Overall parity uses the weakest dimension and reaches 100 only when every gate passes."
        ),
    }


def load_parity_evidence(
    directory: str | Path,
    *,
    recursive: bool = True,
    max_file_bytes: int = 16 * 1024 * 1024,
) -> tuple[dict[str, Any], ...]:
    """Load versioned receipts recursively while rejecting unrelated JSON.

    Qualification runs intentionally live in nested, run-specific folders.  A
    top-level-only scan silently under-reported completed gates, while parsing
    every project JSON made the scorecard needlessly expensive.  This loader
    accepts only the evidence schema, bounds file size, stays inside the
    requested root, and de-duplicates copied receipts.
    """

    folder = Path(directory).expanduser().resolve()
    if not folder.is_dir():
        return ()
    if recursive:
        iterator = _bounded_evidence_paths(folder, suffix=".json")
    else:
        iterator = list(folder.glob("*.json"))
    rows_by_identity: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for path in sorted(iterator, key=lambda item: str(item).casefold()):
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(folder)
            if path.is_symlink() or not resolved.is_file():
                continue
            size = resolved.stat().st_size
            if size <= 0 or size > max(1, int(max_file_bytes)):
                continue
            value = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        candidates: list[tuple[str, Any]] = [("", value)]
        if isinstance(value, Mapping):
            candidates.append(("receipt", value.get("receipt")))
            candidates.extend(
                (f"receipts[{index}]", item)
                for index, item in enumerate(value.get("receipts") or ())
            )
        for locator, candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            row = dict(candidate)
            if row.get("schema") != UNREAL_PARITY_EVIDENCE_SCHEMA:
                continue
            identity = (
                str(row.get("gate_id") or ""),
                str(row.get("benchmark_id") or ""),
                str(row.get("unreal_reference") or ""),
                str(row.get("verified_at") or ""),
            )
            if not all(identity):
                continue
            row["receipt_path"] = str(resolved)
            if locator:
                row["receipt_locator"] = locator
            rows_by_identity.setdefault(identity, row)
    return tuple(rows_by_identity[key] for key in sorted(rows_by_identity))


def load_latest_playable_project_qualification(
    source_root: str | Path,
    evidence_directory: str | Path,
) -> dict[str, Any]:
    """Return the newest source-matched full template matrix, or an empty dict."""

    root = Path(source_root).expanduser().resolve()
    folder = Path(evidence_directory).expanduser().resolve()
    if not root.is_dir() or not folder.is_dir():
        return {}
    fingerprint = playable_project_source_fingerprint(root)
    candidates: list[tuple[float, dict[str, Any]]] = []
    for path in _bounded_evidence_paths(
        folder, exact_name="playable_project_qualification.json"
    ):
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(folder)
            if path.is_symlink() or not resolved.is_file() or resolved.stat().st_size > 32 * 1024 * 1024:
                continue
            row = load_playable_project_qualification(resolved)
        except (OSError, ValueError):
            continue
        validation = validate_playable_project_qualification(
            root, row, source_fingerprint=fingerprint,
        )
        if validation.get("valid"):
            candidates.append((_timestamp(row.get("verified_at")), row | {"receipt_path": str(resolved)}))
    if not candidates:
        return {}
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _bounded_evidence_paths(
    folder: Path,
    *,
    suffix: str = "",
    exact_name: str = "",
) -> list[Path]:
    """Walk evidence roots without descending into generated project payloads."""

    def matches(name: str) -> bool:
        folded = name.casefold()
        return (
            folded == exact_name.casefold() if exact_name
            else folded.endswith(suffix.casefold())
        )

    candidates = [path for path in folder.iterdir() if path.is_file() and matches(path.name)]
    preferred_roots = [
        child for child in folder.iterdir()
        if child.is_dir() and child.name.casefold() in EVIDENCE_ROOT_DIRECTORIES
    ]
    scan_roots = preferred_roots or [folder]
    for scan_root in scan_roots:
        for current, directories, files in os.walk(scan_root, followlinks=False):
            current_path = Path(current)
            depth = len(current_path.relative_to(scan_root).parts)
            directories[:] = [
                name for name in directories
                if depth < (3 if preferred_roots else 6)
                and name.casefold() not in EVIDENCE_PAYLOAD_DIRECTORIES
                and not (current_path / name).is_symlink()
            ]
            candidates.extend(current_path / name for name in files if matches(name))
    return candidates


def _automatic_gate_evidence(
    source_root: Path,
    playable_project_receipt: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    prompt_report = engine_prompt_parity_report()
    prompt_issues = validate_engine_prompt_parity()
    template_report = audit_game_template_parity()
    runtime_rows = [
        row
        for family in template_report.get("families") or ()
        for row in family.get("variants") or ()
    ]
    evidence: dict[str, dict[str, Any]] = {
        "prompt.registered_surface": {
            "passed": not prompt_report.get("gaps")
            and prompt_report.get("unreal_operation_count")
            == len(prompt_report.get("unreal_operation_classifications") or ()),
            "source": "engine_prompt_parity_report",
            "operation_count": prompt_report.get("unreal_operation_count", 0),
            "gaps": list(prompt_report.get("gaps") or ()),
        },
        "prompt.safety_contracts": {
            "passed": not prompt_issues,
            "source": "validate_engine_prompt_parity",
            "issues": prompt_issues,
        },
        "templates.catalog": {
            "passed": bool(template_report.get("catalog_parity")),
            "source": "audit_game_template_parity",
            "missing_variants": list(template_report.get("missing_variants") or ()),
        },
        "templates.runtime_contracts": {
            "passed": bool(runtime_rows) and all(row.get("runtime_status") == "playable" for row in runtime_rows),
            "source": "audit_game_template_parity",
            "non_parity_variants": [
                {"variant_id": row.get("variant_id"), "runtime_status": row.get("runtime_status")}
                for row in runtime_rows if row.get("runtime_status") != "playable"
            ],
        },
    }
    if playable_project_receipt:
        validation = validate_playable_project_qualification(source_root, playable_project_receipt)
        evidence["templates.desktop_matrix"] = {
            "passed": bool(validation.get("valid")),
            "source": "validate_playable_project_qualification",
            "validation": validation,
        }
        # A source-matched full matrix is stronger evidence than the catalog's
        # descriptive maturity labels: every variant was generated, validated,
        # cooked, deterministically compiled, packaged, executed, rendered, and
        # kept within its runtime budgets.  Never promote from a partial or stale
        # matrix because the shared validator fails closed on both conditions.
        if validation.get("valid"):
            evidence["templates.runtime_contracts"] = {
                "passed": True,
                "source": "validate_playable_project_qualification",
                "validation": validation,
                "completed_variants": int(playable_project_receipt.get("completed_variants") or 0),
                "total_variants": int(playable_project_receipt.get("total_variants") or 0),
            }
    return evidence


def _valid_receipt_index(
    receipts: Iterable[Mapping[str, Any]],
    *,
    unreal_reference: str,
    max_age_seconds: float,
    artifact_root: Path,
) -> dict[str, dict[str, Any]]:
    known = {gate.gate_id for dimension in PARITY_DIMENSIONS for gate in dimension.gates}
    now = datetime.now(timezone.utc).timestamp()
    valid: dict[str, dict[str, Any]] = {}
    for source in receipts:
        row = dict(source)
        gate_id = str(row.get("gate_id") or "")
        verified_at = _timestamp(row.get("verified_at"))
        age = now - verified_at if verified_at > 0 else float("inf")
        metrics = dict(row.get("metrics") or {})
        gate_contract_valid = True
        if gate_id == "production.soak_golden":
            gate_contract_valid = (
                str(row.get("benchmark_id") or "") == PRODUCTION_SOAK_BENCHMARK_ID
                and PRODUCTION_SOAK_CORE_SLICES.issubset(
                    {str(value) for value in metrics.get("qualified_template_ids") or ()}
                )
                and int(metrics.get("representative_project_count") or 0) >= 7
            )
        passed = (
            row.get("schema") == UNREAL_PARITY_EVIDENCE_SCHEMA
            and gate_id in known
            and row.get("status") == "passed"
            and str(row.get("unreal_reference") or "") == str(unreal_reference)
            and 0.0 <= age <= max(0.0, float(max_age_seconds))
            and bool(row.get("benchmark_id"))
            and bool(row.get("artifacts"))
            and gate_contract_valid
            and _artifact_evidence_valid(row, artifact_root)
        )
        if passed:
            candidate = {
                "passed": True,
                "source": "benchmark_receipt",
                "benchmark_id": row["benchmark_id"],
                "verified_at": row["verified_at"],
                "age_seconds": age,
                "metrics": metrics,
                "artifacts": list(row.get("artifacts") or ()),
                "receipt_path": str(row.get("receipt_path") or ""),
            }
            current = valid.get(gate_id)
            if current is None or float(candidate["age_seconds"]) < float(current["age_seconds"]):
                valid[gate_id] = candidate
    return valid


def _artifact_evidence_valid(receipt: Mapping[str, Any], artifact_root: Path) -> bool:
    """Require bounded, in-workspace artifacts and a corroborating passed report."""
    root = artifact_root.expanduser().resolve()
    artifacts = list(receipt.get("artifacts") or ())
    if not root.is_dir() or not artifacts:
        return False
    resolved_artifacts: list[Path] = []
    for value in artifacts:
        candidate = Path(str(value or "")).expanduser()
        if not candidate.is_absolute():
            return False
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError):
            return False
        if candidate.is_symlink() or not (resolved.is_file() or resolved.is_dir()):
            return False
        resolved_artifacts.append(resolved)

    gate_id = str(receipt.get("gate_id") or "")
    benchmark_id = str(receipt.get("benchmark_id") or "")
    reference = str(receipt.get("unreal_reference") or "")
    verified_at = str(receipt.get("verified_at") or "")
    for artifact in resolved_artifacts:
        if not artifact.is_file() or artifact.suffix.casefold() != ".json":
            continue
        try:
            if artifact.stat().st_size <= 0 or artifact.stat().st_size > 32 * 1024 * 1024:
                continue
            report = json.loads(artifact.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(report, Mapping):
            continue
        report_gate = str(report.get("gate_id") or "")
        checks = report.get("checks")
        failed_checks = report.get("failed_checks")
        corroborates = (
            report.get("status") == "passed"
            and str(report.get("benchmark_id") or "") == benchmark_id
            and str(report.get("unreal_reference") or "") == reference
            and str(report.get("verified_at") or "") == verified_at
            and (not report_gate or report_gate == gate_id)
            and not failed_checks
            and (not isinstance(checks, Mapping) or all(value is True for value in checks.values()))
        )
        if corroborates:
            return True
    return False


def _timestamp(value: Any) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


__all__ = [
    "DEFAULT_MAX_EVIDENCE_AGE_SECONDS",
    "DEFAULT_UNREAL_REFERENCE",
    "PARITY_DIMENSIONS",
    "UNREAL_PARITY_EVIDENCE_SCHEMA",
    "UNREAL_PARITY_SCORECARD_SCHEMA",
    "build_unreal_parity_scorecard",
    "load_latest_playable_project_qualification",
    "load_parity_evidence",
]
