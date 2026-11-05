"""Run 204 separate local edit attempts: 12 task families x 17 prompt variants.

This is a repeatability and prompt-robustness matrix. Cases use disposable
Python fixtures and independent post-preview behavior checks; they do not
exercise live DCC hosts. Each result is appended so interrupted waves resume.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from tech_connector.benchmarks.code_agent import focused_lane_smoke as lane
from tech_connector.benchmarks.tests import local_agentic_edit_matrix as fresh


BASE_CASES = tuple(lane.CASES) + tuple(fresh.CASES)
BASE_HIDDEN_CHECKS = {**lane._HIDDEN_CHECKS, **fresh.HIDDEN_CHECKS}
VARIANT_NOTES = (
    "Use the approved existing function and verify the changed behavior.",
    "Make the smallest scoped edit that satisfies every requirement.",
    "Pay attention to boundary inputs in the requested behavior.",
    "Include focused tests using only the approved test path.",
    "Check the return value on both included and excluded inputs.",
    "Preserve the input ordering wherever the request requires it.",
    "Use fake input objects in tests if the host SDK is unavailable.",
    "Keep the source compatible with the installed Python runtime.",
    "Check the negative examples before you consider the edit complete.",
    "Do not import invented helpers into the disposable test.",
    "Use the stated return type and keep the original callable name.",
    "Cover falsey and empty values when they are meaningful.",
    "Keep validation separate from output construction where possible.",
    "Check duplicate and order behavior when the task mentions them.",
    "Run the focused test after changing the approved function.",
    "Read the approved source and respect its existing input shape.",
    "Finish with a scoped patch and an executable proof test.",
)
TOTAL_ATTEMPTS = len(BASE_CASES) * len(VARIANT_NOTES)


def _case(index: int):
    # Interleave families so each early wave covers all six host surfaces.
    base = BASE_CASES[index % len(BASE_CASES)]
    variant = index // len(BASE_CASES)
    family, relative, source, prompt = base
    case_id = f"{family}__v{variant + 1:02d}"
    return (case_id, relative, source, prompt + " " + VARIANT_NOTES[variant]), family, variant


def run_wave(
    model: str, output: Path, start: int, count: int, *, family_filter: str = "",
) -> None:
    """Run a bounded wave, skipping case IDs already present in the output."""

    output.parent.mkdir(parents=True, exist_ok=True)
    completed = set()
    if output.exists():
        for line in output.read_text(encoding="utf-8").splitlines():
            try:
                completed.add(str(json.loads(line)["case"]))
            except (KeyError, ValueError):
                continue
    loop_source = Path(lane.try_focused_edit.__code__.co_filename)
    loop_hash = hashlib.sha256(loop_source.read_bytes()).hexdigest()[:16]
    for index in range(start, min(TOTAL_ATTEMPTS, start + count)):
        case, family, variant = _case(index)
        if family_filter and family != family_filter:
            continue
        case_id = case[0]
        if case_id in completed:
            continue
        lane.CASES = (case,)
        lane._HIDDEN_CHECKS = {case_id: BASE_HIDDEN_CHECKS[family]}
        row = lane.run(model, case_id)[0]
        row.update({
            "family": family,
            "variant": variant + 1,
            "index": index,
            "tool_loop_sha256": loop_hash,
            "finished_at": datetime.now(timezone.utc).isoformat(),
        })
        with output.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(json.dumps({
            "case": case_id,
            "eligible": row.get("eligible"),
            "preview_ok": row.get("preview_ok"),
            "seconds": row.get("seconds"),
            "model_calls": row.get("model_calls"),
        }), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", nargs="?", default="ollama:qwen2.5-coder:7b")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument("--count", type=int, default=TOTAL_ATTEMPTS)
    parser.add_argument(
        "--family", choices=sorted({case[0] for case in BASE_CASES}), default="",
    )
    args = parser.parse_args()
    if args.start < 0 or args.count < 1:
        parser.error("--start must be nonnegative and --count positive")
    run_wave(
        args.model, args.output, args.start, args.count,
        family_filter=args.family,
    )
