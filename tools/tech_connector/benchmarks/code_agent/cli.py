"""Run reproducible Tech Connector versus Codex coding benchmarks."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from .cases import benchmark_cases
from .blinding import (
    blind_candidate_id,
    build_blind_packet,
    completed_attempt,
    paired_recovery_summary,
    write_blind_artifacts,
)
from .models import BenchmarkReport
from .reporting import aggregate_runs, write_report
from .runners import run_codex, run_tech_connector
from .scoring import materialize_case, score_attempt, snapshot_workspace


BENCHMARK_VERSION = "1.5.0"


def _reset_local_model(model: str) -> dict[str, Any]:
    """Unload one Ollama model so an explicit cold run is measurable."""

    if not str(model).startswith("ollama:"):
        return {"attempted": False, "reason": "not_an_ollama_model"}
    executable = shutil.which("ollama")
    if not executable:
        return {"attempted": False, "reason": "ollama_not_found"}
    resolved = str(model).split(":", 1)[1]
    try:
        completed = subprocess.run(
            [executable, "stop", resolved],
            capture_output=True,
            text=True,
            timeout=30,
            **({"creationflags": int(getattr(subprocess, "CREATE_NO_WINDOW", 0))} if os.name == "nt" else {}),
        )
        return {
            "attempted": True,
            "ok": completed.returncode == 0,
            "model": resolved,
            "exit_code": completed.returncode,
            "message": (completed.stdout or completed.stderr).strip()[-500:],
        }
    except (OSError, subprocess.SubprocessError) as exc:
        return {"attempted": True, "ok": False, "model": resolved, "message": str(exc)}


def _slug(value: str) -> str:
    """Convert an identifier into a filesystem-safe label.

    :param value: Raw model or agent identifier.
    :return: Filesystem-safe label.
    """

    return "".join(character if character.isalnum() else "_" for character in value).strip("_") or "default"


def _codex_version(executable_override: str = "") -> str:
    """Return the installed Codex version without failing the benchmark.

    :param executable_override: Optional explicit executable path.
    :return: Version output or an availability explanation.
    """

    executable = (
        executable_override
        or os.environ.get("TECH_CONNECTOR_CODEX_EXECUTABLE", "")
        or shutil.which("codex")
    )
    if not executable:
        return "not found"
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return (completed.stdout or completed.stderr).strip() or f"exit {completed.returncode}"
    except (OSError, subprocess.SubprocessError) as exc:
        return f"unavailable: {type(exc).__name__}: {exc}"


def _selected_cases(case_ids: list[str]) -> list[Any]:
    """Resolve requested cases and reject unknown identifiers.

    :param case_ids: Optional requested case identifiers.
    :return: Selected benchmark cases.
    """

    available = {case.case_id: case for case in benchmark_cases()}
    if not case_ids:
        return list(available.values())
    unknown = sorted(set(case_ids) - set(available))
    if unknown:
        raise ValueError(
            f"Unknown cases: {', '.join(unknown)}. Available: {', '.join(available)}"
        )
    return [available[case_id] for case_id in case_ids]


def _attempt_root(
    output_dir: Path,
    case_id: str,
    agent: str,
    model: str,
    repetition: int,
    lane: str = "standard",
) -> Path:
    """Return the deterministic artifact directory for one attempt.

    :param output_dir: Benchmark output root.
    :param case_id: Case identifier.
    :param agent: Agent adapter name.
    :param model: Model identifier.
    :param repetition: One-based repetition number.
    :return: Attempt artifact path.
    """

    return (
        output_dir
        / "attempts"
        / case_id
        / agent
        / _slug(model)
        / lane
        / f"run_{repetition:02d}"
    )


def run_benchmark(args: argparse.Namespace) -> BenchmarkReport:
    """Execute the requested benchmark matrix.

    :param args: Parsed command-line arguments.
    :return: Completed report.
    """

    started = datetime.now(timezone.utc)
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    cases = _selected_cases(args.case)
    agents = [args.agent] if args.agent != "both" else ["tech", "codex"]
    codex_models = args.codex_model or ["default"]
    tech_proof_model = str(getattr(args, "tech_proof_model", "") or "")
    records: list[dict[str, Any]] = []
    blind_packets: list[dict[str, Any]] = []
    blind_results: list[dict[str, Any]] = []
    private_mapping: list[dict[str, Any]] = []
    blind_enabled = bool(getattr(args, "blind", False))
    blind_secret = str(getattr(args, "blind_seed", "") or secrets.token_hex(32))
    lane_mode = str(getattr(args, "evaluation_lane", "standard") or "standard")
    if bool(getattr(args, "raw_reasoning", False)) and lane_mode == "standard":
        lane_mode = "first_pass"
    lanes = ["first_pass", "standard"] if lane_mode == "both" else [lane_mode]

    for case in cases:
        for agent in agents:
            models = [args.tech_model] if agent == "tech" else codex_models
            for model in models:
                for lane in lanes:
                    for repetition in range(1, args.repeat + 1):
                        attempt_dir = _attempt_root(
                            output_dir, case.case_id, agent, model, repetition, lane
                        )
                        attempt_dir.mkdir(parents=True, exist_ok=False)
                        workspace = attempt_dir / "workspace"
                        before = materialize_case(case, workspace)
                        print(
                            f"[{case.case_id}] {agent}:{model} {lane} "
                            f"run {repetition}/{args.repeat}",
                            flush=True,
                        )
                        cold_reset = (
                            _reset_local_model(model)
                            if bool(getattr(args, "cold_model", False)) and agent == "tech"
                            else {"attempted": False, "reason": "not_requested"}
                        )
                        first_pass = lane == "first_pass"
                        if agent == "tech":
                            run = run_tech_connector(
                                case,
                                workspace,
                                attempt_dir,
                                model=model,
                                manager_model=args.tech_manager_model,
                                proof_model=tech_proof_model,
                                repetition=repetition,
                                timeout_seconds=args.tech_timeout,
                                llm_timeout_seconds=args.llm_timeout,
                                raw_reasoning=first_pass,
                            )
                        else:
                            run = run_codex(
                                case,
                                workspace,
                                attempt_dir,
                                model=model,
                                repetition=repetition,
                                timeout_seconds=args.codex_timeout,
                                executable=args.codex_executable,
                                first_pass=first_pass,
                            )
                        run.metadata["process_isolated"] = True
                        run.metadata["fresh_workspace"] = True
                        run.metadata["cold_model_reset"] = cold_reset
                        run.metadata["evaluation_lane"] = lane
                        score = score_attempt(case, run, workspace, attempt_dir, before)
                        after = snapshot_workspace(workspace)
                        candidate_id = blind_candidate_id(
                            blind_secret,
                            case_id=case.case_id,
                            agent=run.agent,
                            model=run.model,
                            repetition=repetition,
                            lane=lane,
                        )
                        record = {
                            **run.to_dict(),
                            "score": score.to_dict(),
                            "evaluation_lane": lane,
                            "blind_candidate_id": candidate_id,
                        }
                        record["human_intervention_required"] = not completed_attempt(record)
                        records.append(record)
                        blind_packets.append(
                            build_blind_packet(
                                candidate_id=candidate_id,
                                case_id=case.case_id,
                                category=case.category,
                                allowed_paths=case.allowed_paths,
                                before=before,
                                after=after,
                                lane=lane,
                            )
                        )
                        blind_results.append(
                            {
                                "candidate_id": candidate_id,
                                "score": score.to_dict(),
                                "completed": completed_attempt(record),
                            }
                        )
                        private_mapping.append(
                            {
                                "candidate_id": candidate_id,
                                "agent": run.agent,
                                "model": run.model,
                                "case_id": case.case_id,
                                "repetition": repetition,
                                "evaluation_lane": lane,
                            }
                        )
                        (attempt_dir / "attempt.json").write_text(
                            json.dumps(record, indent=2, default=str), encoding="utf-8"
                        )
                        print(
                            f"  candidate={candidate_id} status={run.status} "
                            f"score={score.total_points:.1f} "
                            f"assertions={score.assertions_passed}/{score.assertions_total} "
                            f"time={run.wall_seconds:.2f}s",
                            flush=True,
                        )
                        if not args.keep_workspaces:
                            shutil.rmtree(workspace, ignore_errors=True)

    finished = datetime.now(timezone.utc)
    blind_evaluation = (
        write_blind_artifacts(
            output_dir,
            packets=blind_packets,
            results=blind_results,
            private_mapping=private_mapping,
            secret=blind_secret,
        )
        if blind_enabled
        else {"enabled": False, "protocol": "disabled"}
    )
    return BenchmarkReport(
        benchmark_version=BENCHMARK_VERSION,
        started_at=started.isoformat(),
        finished_at=finished.isoformat(),
        environment={
            "platform": platform.platform(),
            "python": sys.version,
            "python_executable": sys.executable,
            "codex_version": _codex_version(args.codex_executable),
            "codex_executable": (
                args.codex_executable
                or os.environ.get("TECH_CONNECTOR_CODEX_EXECUTABLE", "")
                or shutil.which("codex")
                or ""
            ),
            "openai_api_key_present": bool(os.environ.get("OPENAI_API_KEY")),
            "codex_api_key_present": bool(os.environ.get("CODEX_API_KEY")),
            "case_ids": [case.case_id for case in cases],
            "repetitions": args.repeat,
            "tech_proof_model": tech_proof_model,
            "single_body_proofs": os.environ.get('TECH_CONNECTOR_SINGLE_BODY_PROOFS') == '1',
            "process_isolated_attempts": True,
            "fresh_workspace_per_attempt": True,
            "cold_model_requested": bool(getattr(args, "cold_model", False)),
            "model_server_cache": (
                "explicitly_unloaded_before_local_attempt"
                if bool(getattr(args, "cold_model", False))
                else "uncontrolled"
            ),
            "comparison_grade": bool(getattr(args, "comparison_grade", False)),
            "evaluation_lanes": lanes,
            "raw_reasoning": lanes == ["first_pass"],
        },
        runs=records,
        summary=aggregate_runs(records),
        paired_recovery=paired_recovery_summary(records),
        blind_evaluation=blind_evaluation,
    )


def build_parser() -> argparse.ArgumentParser:
    """Create the benchmark command-line parser.

    :return: Configured argument parser.
    """

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    default_output = (
        Path(tempfile.gettempdir())
        / "tech_connector_code_agent_benchmarks"
        / timestamp
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("tech", "codex", "both"), default="both")
    parser.add_argument("--case", action="append", default=[], help="Case ID; repeat to select multiple cases.")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--tech-model", default="ollama:qwen2.5-coder:7b")
    parser.add_argument(
        "--tech-manager-model", default="",
        help="Optional plan/review manager; the selected tech model remains the code worker.",
    )
    parser.add_argument(
        "--tech-proof-model",
        default="",
        help="Experimental local-only model for disposable behavior proof; leaves the main model unchanged.",
    )
    parser.add_argument("--codex-model", action="append", default=[], help="Codex model; repeat for a model matrix. Default uses the CLI default.")
    parser.add_argument(
        "--codex-executable",
        default="",
        help=(
            "Explicit Codex CLI path. Also configurable with "
            "TECH_CONNECTOR_CODEX_EXECUTABLE."
        ),
    )
    parser.add_argument("--tech-timeout", type=int, default=1200)
    parser.add_argument("--codex-timeout", type=int, default=900)
    parser.add_argument("--llm-timeout", type=int, default=300)
    parser.add_argument("--output-dir", type=Path, default=default_output)
    parser.add_argument("--keep-workspaces", action="store_true")
    parser.add_argument(
        "--cold-model",
        action="store_true",
        help="Unload the selected Ollama model before each local attempt.",
    )
    parser.add_argument(
        "--comparison-grade",
        action="store_true",
        help="Require both agents, at least three repeats, and retained workspaces.",
    )
    parser.add_argument(
        "--evaluation-lane",
        choices=("standard", "first_pass", "both"),
        default="standard",
        help="Run repair-enabled, constrained first-pass, or paired fresh attempts.",
    )
    parser.add_argument(
        "--blind",
        action="store_true",
        help="Write identity-free judge packets and a separate private unblinding map.",
    )
    parser.add_argument(
        "--blind-seed",
        default="",
        help="Optional reproducibility secret for opaque candidate IDs; never shared with judges.",
    )
    parser.add_argument(
        "--raw-reasoning",
        action="store_true",
        help=(
            "Disable registered whole-solution compilers and limit Tech Connector "
            "to one implementation attempt."
        ),
    )
    return parser


def main() -> int:
    """Run the benchmark CLI and print report locations.

    :return: Process exit code.
    """

    parser = build_parser()
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least one")
    if args.comparison_grade:
        if args.agent != "both":
            parser.error("--comparison-grade requires --agent both")
        if args.repeat < 3:
            parser.error("--comparison-grade requires --repeat 3 or greater")
        args.keep_workspaces = True
        args.blind = True
        if args.evaluation_lane == "standard":
            args.evaluation_lane = "both"
    try:
        report = run_benchmark(args)
    except ValueError as exc:
        parser.error(str(exc))
    json_path, markdown_path = write_report(report, args.output_dir.resolve())
    print(f"JSON report: {json_path}")
    print(f"Markdown report: {markdown_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
