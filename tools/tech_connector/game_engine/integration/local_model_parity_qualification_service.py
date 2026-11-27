"""Strict parity qualification over local-model prompt smoke artifacts."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Any, Mapping

from tech_connector.game_engine.integration.unreal_parity_scorecard_service import (
    DEFAULT_UNREAL_REFERENCE,
    UNREAL_PARITY_EVIDENCE_SCHEMA,
)


LOCAL_MODEL_PARITY_BENCHMARK_ID = "tech_connector.local_model_prompt_parity.v1"


def qualify_local_model_prompt_parity(
    summary_path: str | Path,
    results_path: str | Path,
    output_directory: str | Path,
    *,
    unreal_reference: str = DEFAULT_UNREAL_REFERENCE,
    minimum_cases: int = 15,
    maximum_total_p95_ms: int = 30_000,
    maximum_first_token_p95_ms: int = 5_000,
) -> dict[str, Any]:
    """Reject shallow smoke success unless coverage, behavior and latency all qualify."""

    summary_file = Path(summary_path).expanduser().resolve()
    results_file = Path(results_path).expanduser().resolve()
    summary = _read_object(summary_file)
    results = _read_jsonl(results_file)
    blockers: list[str] = []
    case_count = int(summary.get("count") or 0)
    failed_count = int(summary.get("failed") or 0)
    total_p95 = int(dict(summary.get("total_ms") or {}).get("p95") or 0)
    first_token_p95 = int(dict(summary.get("first_token_ms") or {}).get("p95") or 0)
    if case_count < max(1, int(minimum_cases)):
        blockers.append("case_coverage")
    if len(results) != case_count:
        blockers.append("result_count")
    if failed_count or any(not row.get("passed") for row in results):
        blockers.append("smoke_failures")
    if any(not row.get("route_ok") for row in results):
        blockers.append("route_failures")
    if any(
        str(row.get("deterministic_action") or "").casefold() == "error"
        or (
            str(row.get("deterministic_action") or "").casefold() == "clarify"
            and "result:project_edit_plan" not in {
                str(value).casefold() for value in row.get("planned_path") or []
            }
        )
        for row in results
    ):
        blockers.append("incomplete_actions")
    if any(not str(row.get("output_excerpt") or "").strip() for row in results):
        blockers.append("empty_outputs")
    if total_p95 <= 0 or total_p95 > max(1, int(maximum_total_p95_ms)):
        blockers.append("total_latency")
    if first_token_p95 <= 0 or first_token_p95 > max(1, int(maximum_first_token_p95_ms)):
        blockers.append("first_token_latency")
    models = sorted({str(row.get("ollama_model") or "") for row in results if row.get("ollama_model")})
    if not models:
        blockers.append("local_model_execution")

    output = Path(output_directory).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    captured = output / "inputs"
    captured.mkdir(parents=True, exist_ok=True)
    captured_summary = captured / "local_model_summary.json"
    captured_results = captured / "local_model_results.jsonl"
    if summary_file.is_file():
        shutil.copy2(summary_file, captured_summary)
    else:
        captured_summary.write_text("{}\n", encoding="utf-8")
    if results_file.is_file():
        shutil.copy2(results_file, captured_results)
    else:
        captured_results.write_text("", encoding="utf-8")
    report_path = output / "local_model_prompt_parity.json"
    receipt: dict[str, Any] = {
        "schema": UNREAL_PARITY_EVIDENCE_SCHEMA,
        "gate_id": "prompt.local_models",
        "status": "passed" if not blockers else "failed",
        "unreal_reference": str(unreal_reference),
        "benchmark_id": LOCAL_MODEL_PARITY_BENCHMARK_ID,
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "metrics": {
            "case_count": case_count,
            "minimum_cases": max(1, int(minimum_cases)),
            "failed_count": failed_count,
            "total_p95_ms": total_p95,
            "maximum_total_p95_ms": max(1, int(maximum_total_p95_ms)),
            "first_token_p95_ms": first_token_p95,
            "maximum_first_token_p95_ms": max(1, int(maximum_first_token_p95_ms)),
            "models": models,
        },
        "blockers": sorted(set(blockers)),
        "artifacts": [str(report_path), str(captured_summary), str(captured_results)],
    }
    temporary = report_path.with_suffix(".tmp")
    temporary.write_text(json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(report_path)
    return receipt | {"report": str(report_path)}


def _read_object(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return rows
    for line in lines:
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(value, Mapping):
            rows.append(dict(value))
    return rows


__all__ = ["LOCAL_MODEL_PARITY_BENCHMARK_ID", "qualify_local_model_prompt_parity"]
