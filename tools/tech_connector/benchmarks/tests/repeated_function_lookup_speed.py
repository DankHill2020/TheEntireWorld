"""Time repeated official RequestEngine function lookups with live source checks."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import statistics
from time import perf_counter

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.services.tool_discovery_service import extract_symbols_from_file

from .live_project_function_prompt_sweep import CASES


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    if args.rounds < 2:
        parser.error("--rounds must be at least two to measure repeated queries")
    root = args.project_root.resolve()
    engine = RequestEngine()
    rows = []
    started = datetime.now(timezone.utc).isoformat()
    for round_number in range(1, args.rounds + 1):
        for case_id, prompt, expected_path, expected_name in CASES:
            began = perf_counter()
            answer = engine.process(RequestContext(
                text=prompt, project_roots=(str(root),),
                model="ollama:qwen2.5-coder:7b", index_state="ready",
            ))
            seconds = perf_counter() - began
            route = answer.metadata.get("engine_path")
            if expected_path:
                symbols = extract_symbols_from_file(root / expected_path)
                names = [symbol for symbol in symbols if symbol.get("name") == expected_name]
                line = names[0]["lineno"] if len(names) == 1 else None
                passed = (
                    answer.action == "answer"
                    and route in {"project_search", "exact_symbol_lookup"}
                    and expected_path.replace("/", "\\").casefold() in answer.text.casefold()
                    and f"def {expected_name}(" in answer.text
                    and line is not None
                    and (f"on line `{line}`" in answer.text or f":{line}`" in answer.text)
                    and not answer.metadata.get("llm_model_calls")
                )
            else:
                passed = (
                    "could not find a current project function" in answer.text.casefold()
                    and "Best match:" not in answer.text
                    and not answer.metadata.get("llm_model_calls")
                )
            rows.append({
                "round": round_number, "case_id": case_id, "prompt": prompt,
                "seconds": round(seconds, 4), "passed": bool(passed),
                "route": route, "model_call_count": len(answer.metadata.get("llm_model_calls") or []),
            })
        print(f"round {round_number}: {sum(row['passed'] for row in rows if row['round'] == round_number)}/{len(CASES)}", flush=True)
    first = [row["seconds"] for row in rows if row["round"] == 1]
    warm = [row["seconds"] for row in rows if row["round"] > 1]
    summary = {
        "samples": len(rows), "passed": sum(row["passed"] for row in rows),
        "first_round_median_seconds": round(statistics.median(first), 4),
        "warm_round_median_seconds": round(statistics.median(warm), 4),
        "warm_round_p95_seconds": round(_percentile(warm, 0.95), 4),
        "warm_round_max_seconds": round(max(warm), 4),
        "model_calls": sum(row["model_call_count"] for row in rows),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({
        "project_root": str(root), "started_at": started,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "rounds": args.rounds, "summary": summary, "cases": rows,
    }, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return 0 if summary["passed"] == len(rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
