"""Run prompt and direct-UI demo-readiness lanes without project-local artifacts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter


TOOLS_ROOT = Path(__file__).resolve().parents[2]
TEST_ROOTS = (
    TOOLS_ROOT / "tech_connector" / "tests",
    TOOLS_ROOT / "tech_connector" / "benchmarks" / "tests",
)


@dataclass(frozen=True)
class DemoLane:
    name: str
    purpose: str
    tests: tuple[str, ...]
    live: bool = False


LANES = (
    DemoLane(
        name="direct_ui",
        purpose="Prompt editing, streaming, autocomplete, model selection, and editor progress.",
        tests=(
            "test_image_editor_document_workflow.py",
            "test_editor_asset_navigation.py",
            "test_sequence_editor_layout.py",
            "test_image_editor_session.py",
            "test_work_progress_context.py",
        ),
    ),
    DemoLane(
        name="pipeline_ui",
        purpose="Smart menus, source-aware search, graph intelligence, and safe Python materialization.",
        tests=(
            "test_pipeline_smart_menu_index.py",
            "test_pipeline_library_discovery.py",
            "test_pipeline_prompt_catalog_route.py",
            "test_pipeline_cross_dcc_prompt_variants.py",
            "test_pipeline_external_editor.py",
            "test_pipeline_workspace_runtime.py",
        ),
    ),
    DemoLane(
        name="prompt_runtime",
        purpose="Prompt progress, routing availability, fast previews, understanding, and index fast paths.",
        tests=(
            "test_prompt_contract_semantics.py",
            "test_prompt_clause_semantics.py",
            "test_prompt_wording_pairs.py",
            "test_maya_control_prompt_variants.py",
            "test_model_source_transport.py",
        ),
    ),
    DemoLane(
        name="api_runtime",
        purpose="Headless parity, modular providers, model resolution, and API feature discovery.",
        tests=(
            "test_local_agent_reliability.py",
            "test_packaging_smoke.py",
            "test_garden_kingdom_api.py",
            "test_dcc_host_python_api.py",
            "test_official_api_name_index.py",
            "test_project_library_service.py",
        ),
    ),
    DemoLane(
        name="live_model",
        purpose="Real local-model synthesis with first-token and total inference timing.",
        tests=(),
        live=True,
    ),
    DemoLane(
        name="dcc_preflight",
        purpose="Cross-DCC graph compilation plus live Maya, Blender, and Unreal bridge discovery.",
        tests=(),
        live=True,
    ),
)


def _lane_map() -> dict[str, DemoLane]:
    return {lane.name: lane for lane in LANES}


def _selected_lanes(names: list[str], include_live: bool) -> list[DemoLane]:
    lanes = _lane_map()
    if not names or "all" in names:
        selected = [lane for lane in LANES if not lane.live]
    else:
        unknown = sorted(set(names) - set(lanes))
        if unknown:
            raise ValueError(f"Unknown demo lane(s): {', '.join(unknown)}")
        selected = [lanes[name] for name in names]
    if include_live:
        for lane in LANES:
            if lane.live and lane not in selected:
                selected.append(lane)
    return selected


def _environment() -> dict[str, str]:
    environment = dict(os.environ)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["QT_QPA_PLATFORM"] = environment.get("QT_QPA_PLATFORM", "offscreen")
    environment["PYTEST_ADDOPTS"] = "-p no:cacheprovider"
    python_path = environment.get("PYTHONPATH", "")
    environment["PYTHONPATH"] = (
        str(TOOLS_ROOT)
        if not python_path
        else os.pathsep.join((str(TOOLS_ROOT), python_path))
    )
    return environment


def _resolve_test(name: str) -> Path | None:
    matches = [root / name for root in TEST_ROOTS if (root / name).is_file()]
    if len(matches) > 1:
        raise RuntimeError(f"Demo readiness test name is ambiguous: {name}")
    return matches[0] if matches else None


def _run_lane(lane: DemoLane, run_root: Path) -> dict[str, object]:
    resolved = {name: _resolve_test(name) for name in lane.tests}
    missing = [name for name, path in resolved.items() if path is None]
    if missing:
        return {
            "name": lane.name,
            "purpose": lane.purpose,
            "status": "failed",
            "duration_seconds": 0.0,
            "return_code": 2,
            "error": f"Missing test files: {', '.join(missing)}",
            "tests": list(lane.tests),
        }

    lane_root = run_root / lane.name
    lane_root.mkdir(parents=True, exist_ok=True)
    if lane.name == "live_model":
        command = [
            sys.executable,
            str(TOOLS_ROOT / "tech_connector" / "scripts" / "prompt_smoke_ollama.py"),
            "--require-synthesis",
            "--model",
            "qwen2.5-coder:7b",
            "--project-root",
            str(TOOLS_ROOT),
            "--active-path",
            str(TOOLS_ROOT / "custom_qt" / "custom_widgets.py"),
            "--summary-json",
            str(lane_root / "summary.json"),
            (
                "Write complete runnable PySide6 code for a QWidget containing "
                "a QPushButton and QLabel. Connect the button's clicked signal "
                "to a create_material method. The method must have a real body "
                "that updates the label. Include imports, the class, construction "
                "time signal hookup, and an if __name__ == '__main__' launch block. "
                "Do not modify project files; return the example as read-only guidance."
            ),
        ]
    elif lane.name == "dcc_preflight":
        command = [
            sys.executable,
            str(TOOLS_ROOT / "tech_connector" / "scripts" / "run_official_cross_dcc_ui_flow.py"),
            "--output",
            str(lane_root / "cross_dcc_report.json"),
        ]
    else:
        command = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "--durations=15",
            "--basetemp",
            str(lane_root / "pytest"),
            *(str(resolved[name]) for name in lane.tests),
        ]
    print(f"\n[{lane.name}] {lane.purpose}", flush=True)
    check_count = 1 if lane.live else len(lane.tests)
    print(f"[{lane.name}] checks={check_count}", flush=True)
    started = perf_counter()
    completed = subprocess.run(
        command,
        cwd=TOOLS_ROOT,
        env=_environment(),
        capture_output=True,
        text=True,
        check=False,
    )
    duration = perf_counter() - started
    output_limit = 12_000
    if completed.stdout:
        stdout = completed.stdout.rstrip()
        if len(stdout) > output_limit:
            stdout = stdout[:6_000] + "\n[output truncated; full output is in report.json]\n" + stdout[-6_000:]
        print(stdout, flush=True)
    if completed.stderr:
        stderr = completed.stderr.rstrip()
        if len(stderr) > output_limit:
            stderr = stderr[:6_000] + "\n[output truncated; full output is in report.json]\n" + stderr[-6_000:]
        print(stderr, file=sys.stderr, flush=True)
    status = "passed" if completed.returncode == 0 else "failed"
    print(f"[{lane.name}] {status} in {duration:.2f}s", flush=True)
    return {
        "name": lane.name,
        "purpose": lane.purpose,
        "status": status,
        "duration_seconds": round(duration, 3),
        "return_code": completed.returncode,
        "tests": list(lane.tests),
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lane",
        action="append",
        default=[],
        help="Lane to run; repeat for multiple lanes. Default: all non-live lanes.",
    )
    parser.add_argument(
        "--include-live",
        action="store_true",
        help="Also run the real local-model prompt lane.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List available lanes without running them.",
    )
    args = parser.parse_args()

    if args.list:
        for lane in LANES:
            suffix = " (live)" if lane.live else ""
            print(f"{lane.name}{suffix}: {lane.purpose}")
        return 0

    try:
        selected = _selected_lanes(args.lane, args.include_live)
    except ValueError as exc:
        parser.error(str(exc))

    run_root = Path(tempfile.mkdtemp(prefix="tech_connector_demo_readiness_"))
    print(f"Demo artifacts: {run_root}", flush=True)
    started = perf_counter()
    results = [_run_lane(lane, run_root) for lane in selected]
    duration = perf_counter() - started
    status = "passed" if all(row["status"] == "passed" for row in results) else "failed"
    report = {
        "schema": "tech_connector.live_demo_readiness.v1",
        "status": status,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": round(duration, 3),
        "python": sys.executable,
        "tools_root": str(TOOLS_ROOT),
        "lanes": results,
    }
    report_path = run_root / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print("\nDemo readiness summary", flush=True)
    for row in results:
        print(
            f"- {row['name']}: {row['status']} in {row['duration_seconds']:.2f}s",
            flush=True,
        )
    print(f"Overall: {status} in {duration:.2f}s", flush=True)
    print(f"Report: {report_path}", flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
