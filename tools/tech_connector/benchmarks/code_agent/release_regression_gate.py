"""Release gate for repeated first-pass code-agent benchmark evidence."""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable


@dataclass(frozen=True)
class CaseFloor:
    """Minimum assertion and eligibility evidence for one scenario."""

    assertions: int
    total: int
    require_all_eligible: bool
    max_wall_seconds: float = 420.0


@dataclass(frozen=True)
class CaseGateResult:
    """Repeated evidence summary for one gated scenario."""

    case_id: str
    repetitions: int
    worst_assertions: int
    median_assertions: float
    total_assertions: int
    eligible_repetitions: int
    worst_wall_seconds: float
    median_wall_seconds: float
    passed: bool
    violations: tuple[str, ...]


# High-water evidence from the blinded 167/250 first-pass panel. Asterisks in
# its report were ineligible attempts; behavior floors remain useful evidence.
PROVEN_167_FLOORS: dict[str, CaseFloor] = {
    "game1104_clip_publish_professional": CaseFloor(10, 10, True),
    "dev1104_asset_paths_professional": CaseFloor(1, 4, True),
    "game_multifile_asset_dependencies": CaseFloor(7, 10, False),
    "dcc_falsey_result": CaseFloor(12, 12, True),
    "image_viewer_lru_cache": CaseFloor(0, 15, False),
    "game_engine_command_registry": CaseFloor(15, 15, True),
    "project_cleanup_asset_catalog": CaseFloor(11, 11, True),
    "debug_optional_export_range": CaseFloor(11, 11, True),
    "blender_selected_mesh_export_plan": CaseFloor(3, 12, True),
    "maya_animation_bake_samples": CaseFloor(13, 13, True),
    "unreal_fbx_import_plan": CaseFloor(3, 13, True),
    "project_cleanup_action_registry": CaseFloor(5, 10, False),
    "maya_blender_unreal_handoff_manifest": CaseFloor(3, 12, False),
    "debug_pipeline_falsey_step_result": CaseFloor(11, 11, True),
    "holdout_dependency_batches": CaseFloor(0, 11, True),
    "holdout_json_merge_patch": CaseFloor(11, 11, True),
    "holdout_event_journal": CaseFloor(14, 14, False),
    "holdout_backoff_tracker": CaseFloor(0, 11, False),
    "holdout_envelope_codec": CaseFloor(8, 13, False),
    "holdout_painter_export_manifest": CaseFloor(15, 15, True),
    "edge_frame_rate_conversion": CaseFloor(14, 16, True),
}


STRUCTURAL_LANE_ACCEPTANCE: dict[str, CaseFloor] = {
    "holdout_dependency_batches": CaseFloor(11, 11, True),
    "holdout_backoff_tracker": CaseFloor(11, 11, True),
    "holdout_event_journal": CaseFloor(14, 14, True),
}


STRUCTURAL_LANE_CONTROLS = (
    "game_engine_command_registry",
    "debug_optional_export_range",
    "holdout_json_merge_patch",
)


REMAINING_LANE_ACCEPTANCE: dict[str, CaseFloor] = {
    "dev1104_asset_paths_professional": CaseFloor(4, 4, True),
    "game_multifile_asset_dependencies": CaseFloor(10, 10, True),
    "image_viewer_lru_cache": CaseFloor(15, 15, True),
    "blender_selected_mesh_export_plan": CaseFloor(12, 12, True),
    "unreal_fbx_import_plan": CaseFloor(13, 13, True),
    "project_cleanup_action_registry": CaseFloor(10, 10, True),
    "maya_blender_unreal_handoff_manifest": CaseFloor(12, 12, True),
    "holdout_envelope_codec": CaseFloor(13, 13, True),
    "edge_frame_rate_conversion": CaseFloor(16, 16, True),
}


REMAINING_LANE_CONTROLS = (
    "game_engine_command_registry",
    "holdout_json_merge_patch",
    "debug_optional_export_range",
)


def evaluate_regression_gate(
    runs: Iterable[dict[str, Any]],
    *,
    floors: dict[str, CaseFloor],
    required_repetitions: int = 3,
) -> list[CaseGateResult]:
    """Evaluate worst, median, and eligibility across fresh repetitions."""

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for run in runs:
        case_id = str(run.get("case_id") or "")
        if case_id in floors:
            grouped[case_id].append(run)
    results: list[CaseGateResult] = []
    for case_id, floor in floors.items():
        rows = grouped.get(case_id, [])
        assertions = [
            int((row.get("score") or {}).get("assertions_passed") or 0)
            for row in rows
        ]
        eligible = sum(bool(row.get("eligible", False)) for row in rows)
        wall_seconds = [float(row.get("wall_seconds") or 0.0) for row in rows]
        violations: list[str] = []
        if len(rows) < required_repetitions:
            violations.append(
                f"requires {required_repetitions} repetitions, found {len(rows)}"
            )
        worst = min(assertions, default=0)
        median = float(statistics.median(assertions)) if assertions else 0.0
        worst_wall = max(wall_seconds, default=0.0)
        median_wall = (
            float(statistics.median(wall_seconds)) if wall_seconds else 0.0
        )
        if len(rows) >= required_repetitions and worst < floor.assertions:
            violations.append(
                f"worst assertions {worst}/{floor.total} below floor "
                f"{floor.assertions}/{floor.total}"
            )
        if (
            floor.require_all_eligible
            and len(rows) >= required_repetitions
            and eligible != len(rows)
        ):
            violations.append(
                f"eligible repetitions {eligible}/{len(rows)}; all are required"
            )
        if (
            len(rows) >= required_repetitions
            and worst_wall > floor.max_wall_seconds
        ):
            violations.append(
                f"worst wall time {worst_wall:.2f}s exceeds "
                f"{floor.max_wall_seconds:.2f}s"
            )
        results.append(
            CaseGateResult(
                case_id=case_id,
                repetitions=len(rows),
                worst_assertions=worst,
                median_assertions=median,
                total_assertions=floor.total,
                eligible_repetitions=eligible,
                worst_wall_seconds=worst_wall,
                median_wall_seconds=median_wall,
                passed=not violations,
                violations=tuple(violations),
            )
        )
    return results


def structural_lane_floors() -> dict[str, CaseFloor]:
    """Return changed-family targets plus unaffected high-water controls."""

    return {
        **STRUCTURAL_LANE_ACCEPTANCE,
        **{
            case_id: PROVEN_167_FLOORS[case_id]
            for case_id in STRUCTURAL_LANE_CONTROLS
        },
    }


def remaining_lane_floors() -> dict[str, CaseFloor]:
    """Protect prior structural wins while closing every remaining panel family."""

    return {
        **REMAINING_LANE_ACCEPTANCE,
        **STRUCTURAL_LANE_ACCEPTANCE,
        **{
            case_id: PROVEN_167_FLOORS[case_id]
            for case_id in REMAINING_LANE_CONTROLS
        },
    }


def main() -> int:
    """Evaluate one or more benchmark reports and emit machine-readable evidence."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", nargs="+", type=Path)
    args = parser.parse_args()
    runs: list[dict[str, Any]] = []
    for path in args.report:
        payload = json.loads(path.read_text(encoding="utf-8"))
        runs.extend(payload.get("runs") or [])
    results = evaluate_regression_gate(runs, floors=remaining_lane_floors())
    print(json.dumps([asdict(result) for result in results], indent=2))
    return 0 if all(result.passed for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
