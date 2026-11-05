"""Aggregate and render code-agent benchmark results."""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import statistics
from typing import Any

from .models import BenchmarkReport
from .blinding import completed_attempt
from tech_connector.services.adaptive.reliability_control import classify_failure


def _model_call_evidence(item: dict[str, Any]) -> int | None:
    """Count completed Tech Connector model stages, independent of token telemetry."""

    if item.get("agent") != "tech_connector":
        return None
    timings = (item.get("metadata") or {}).get("timings")
    if not isinstance(timings, list):
        return None
    return sum(
        1
        for stage in timings
        if isinstance(stage, dict)
        and ("prompt_chars" in stage or "inference" in stage)
        and not stage.get("model_call_skipped")
        and not stage.get("call_error")
        and not str(stage.get("model") or "").startswith("deterministic")
        and stage.get("model") != "approved_plan_cache"
    )


def _percentile(values: list[float], percentile: float) -> float:
    """Return a linearly interpolated percentile.

    :param values: Numeric sample values.
    :param percentile: Percentile from zero through one.
    :return: Interpolated percentile value.
    """

    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def aggregate_runs(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate scored runs by agent and model.

    :param runs: Combined run and score dictionaries.
    :return: Sorted aggregate rows.
    """

    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in runs:
        grouped[(
            str(item["agent"]),
            str(item["model"]),
            str(item.get("evaluation_lane") or "standard"),
        )].append(item)
    rows: list[dict[str, Any]] = []
    for (agent, model, lane), items in sorted(grouped.items()):
        completed_items = [item for item in items if completed_attempt(item)]
        all_attempt_seconds = sum(max(0.0, float(item["wall_seconds"])) for item in items)
        eligible_items = [
            item
            for item in items
            if bool(item.get("eligible", item.get("status") in {"ok", "preview_ok"}))
        ]
        scores = [
            float(item["score"]["total_points"]) for item in eligible_items
        ]
        latencies = [float(item["wall_seconds"]) for item in eligible_items]
        input_tokens = [int(item.get("input_tokens") or 0) for item in eligible_items]
        output_tokens = [int(item.get("output_tokens") or 0) for item in eligible_items]
        tool_calls = [int(item.get("tool_calls") or 0) for item in eligible_items]
        command_calls = [int(item.get("command_calls") or 0) for item in eligible_items]
        known_model_calls = [_model_call_evidence(item) for item in eligible_items]
        total_minutes = sum(latencies) / 60.0
        failure_categories: dict[str, int] = defaultdict(int)
        for item in items:
            if item in completed_items:
                continue
            score = dict(item.get("score") or {})
            category = classify_failure([
                item.get("status") or "",
                item.get("error") or "",
                item.get("ineligibility_reason") or "",
                score.get("evaluator_output") or "",
                *(score.get("quality_issues") or []),
            ])
            failure_categories[category] += 1
        rows.append(
            {
                "agent": agent,
                "model": model,
                "evaluation_lane": lane,
                "evaluation_lanes": sorted(
                    {str(item.get("evaluation_lane") or "standard") for item in items}
                ),
                "attempts": len(items),
                "completed_attempts": len(completed_items),
                "completion_rate": round(len(completed_items) / len(items), 4),
                "completed_tasks_per_hour": round(
                    3600.0 * len(completed_items) / all_attempt_seconds, 2
                ) if all_attempt_seconds else 0.0,
                "eligible_attempts": len(eligible_items),
                "ineligible_attempts": len(items) - len(eligible_items),
                "model_backed_attempts": sum(
                    count > 0 for count in known_model_calls if count is not None
                ),
                "deterministic_attempts": sum(count == 0 for count in known_model_calls),
                "perfect_pass_rate": round(
                    sum(score >= 100.0 for score in scores) / len(scores), 4
                ) if scores else 0.0,
                "mean_quality": round(statistics.fmean(scores), 3) if scores else 0.0,
                "median_quality": round(statistics.median(scores), 3) if scores else 0.0,
                "median_wall_seconds": (
                    round(statistics.median(latencies), 3) if latencies else 0.0
                ),
                "p95_wall_seconds": round(_percentile(latencies, 0.95), 3),
                "mean_input_tokens": (
                    round(statistics.fmean(input_tokens), 1) if input_tokens else 0.0
                ),
                "mean_output_tokens": (
                    round(statistics.fmean(output_tokens), 1) if output_tokens else 0.0
                ),
                "mean_tool_calls": (
                    round(statistics.fmean(tool_calls), 2) if tool_calls else 0.0
                ),
                "mean_command_calls": (
                    round(statistics.fmean(command_calls), 2) if command_calls else 0.0
                ),
                "human_intervention_rate": round(
                    sum(
                        bool(item.get("human_intervention_required", not completed_attempt(item)))
                        for item in items
                    )
                    / len(items),
                    4,
                ),
                "quality_points_per_minute": round(
                    sum(scores) / total_minutes if total_minutes else 0.0, 3
                ),
                "mean_patch_lines": round(
                    statistics.fmean(
                        int(item["score"]["lines_added"])
                        + int(item["score"]["lines_removed"])
                        for item in eligible_items
                    ),
                    1,
                ) if eligible_items else 0.0,
                "failure_categories": dict(sorted(failure_categories.items())),
                "human_intervention_rate": round(
                    sum(bool(item.get("human_intervention_required")) for item in items)
                    / len(items),
                    4,
                ),
            }
        )
    return rows


def write_report(report: BenchmarkReport, output_dir: Path) -> tuple[Path, Path]:
    """Write JSON and concise Markdown benchmark reports.

    :param report: Completed benchmark report.
    :param output_dir: Report destination directory.
    :return: JSON and Markdown report paths.
    """

    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    markdown_path = output_dir / "report.md"
    json_path.write_text(
        json.dumps(report.to_dict(), indent=2, default=str), encoding="utf-8"
    )
    lines = [
        "# Tech Connector vs Codex code-agent benchmark",
        "",
        f"Benchmark version: `{report.benchmark_version}`  ",
        f"Started: `{report.started_at}`  ",
        f"Finished: `{report.finished_at}`",
        f"Blind protocol: `{report.blind_evaluation.get('protocol', 'disabled')}`",
        "",
        "## Aggregate results",
        "",
        "| Agent | Model | Lane | Attempts | Completed | Completion | Completed/hour | Eligible | Model-backed | Ineligible | Perfect | Mean quality | Median time | P95 time | Input tokens | Output tokens | Quality/min | Patch lines |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in report.summary:
        lines.append(
            f"| {row['agent']} | {row['model']} | {row['evaluation_lane']} | {row['attempts']} | "
            f"{row['completed_attempts']} | {row['completion_rate'] * 100:.1f}% | "
            f"{row['completed_tasks_per_hour']:.1f} | "
            f"{row['eligible_attempts']} | {row['model_backed_attempts']} | "
            f"{row['ineligible_attempts']} | "
            f"{row['perfect_pass_rate'] * 100:.1f}% | {row['mean_quality']:.1f} | "
            f"{row['median_wall_seconds']:.2f}s | {row['p95_wall_seconds']:.2f}s | "
            f"{row['mean_input_tokens']:.0f} | {row['mean_output_tokens']:.0f} | "
            f"{row['quality_points_per_minute']:.1f} | {row['mean_patch_lines']:.1f} |"
        )
    failure_lines = [
        f"- `{row['agent']}:{row['model']}:{row['evaluation_lane']}`: "
        + ", ".join(
            f"{name}={count}" for name, count in row["failure_categories"].items()
        )
        for row in report.summary
        if row.get("failure_categories")
    ]
    if failure_lines:
        lines.extend(["", "### Failure categories", "", *failure_lines])
    if report.paired_recovery:
        lines.extend(
            [
                "",
                "## Paired first-pass and repair-enabled results",
                "",
                "| Agent | Model | Pairs | First-pass complete | Full complete | First-pass failures | Recovered | Recovery | Mean score uplift |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for row in report.paired_recovery:
            lines.append(
                f"| {row['agent']} | {row['model']} | {row['paired_attempts']} | "
                f"{row['first_pass_completed']} | {row['standard_completed']} | "
                f"{row['first_pass_failures']} | "
                f"{row['recovered_after_first_pass_failure']} | "
                f"{row['recovery_rate'] * 100:.1f}% | "
                f"{row['mean_score_uplift']:.1f} |"
            )
    lines.extend(
        [
            "",
            "## Attempts",
            "",
            "| Case | Agent | Model | Status | Eligible | Model calls | Assertions | Score | Time | Files | Scope violations | Quality issues |",
            "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for item in report.runs:
        score = item["score"]
        model_calls = _model_call_evidence(item)
        lines.append(
            f"| {item['case_id']} | {item['agent']} | {item['model']} | "
            f"{item['status']} | {'yes' if item.get('eligible', True) else 'no'} | "
            f"{model_calls if model_calls is not None else 'n/a'} | "
            f"{score['assertions_passed']}/{score['assertions_total']} | "
            f"{score['total_points']:.1f} | {item['wall_seconds']:.2f}s | "
            f"{len(score['changed_files'])} | {len(score['out_of_scope_files'])} | "
            f"{len(score.get('quality_issues') or [])} |"
        )
    lines.extend(
        [
            "",
            "## Scoring contract",
            "",
            "Each attempt receives up to 60 behavior points from a hidden evaluator, "
            "10 deterministic maintainability points, 10 syntax points, 10 "
            "scope-discipline points, and 10 completion points. Maintainability checks "
            "reject dead string literals, redundant lock nesting, generic public "
            "docstrings, missing public documentation, and lines over 100 characters. "
            "The evaluator is materialized only after the agent exits. Runtime and token "
            "metrics are reported independently from quality; zero tokens means the adapter "
            "did not expose token telemetry, not that inference was free. Infrastructure, "
            "timeout, and process failures keep their diagnostic scores in the attempt table "
            "but are excluded from aggregate quality and performance metrics. "
            "Tech Connector model-call counts come from completed workflow stages: "
            "zero means deterministic workflow evidence, not model-quality or "
            "model-latency evidence. Other adapters without stage telemetry show n/a.",
            "Completed requires adapter success, every hidden assertion, a scoped "
            "file change, and no deterministic quality issue. Its rate uses every "
            "attempt as the denominator. Completed/hour uses all serial attempt "
            "time, including failed attempts. When both evaluation lanes are requested, "
            "fresh first-pass and repair-enabled attempts are paired by case, model, and "
            "repetition. Recovery means repair-enabled uplift after a fresh first-pass "
            "failure; it is not a resumed conversation. Candidate-blind judge packets "
            "omit agent/model identity and keep the unblinding map separate.",
            "",
        ]
    )
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, markdown_path
