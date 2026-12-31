"""Block packaging when the current exact-source scorecard regresses."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from tech_connector.game_engine.integration.release_scorecard_guard_service import (
    enforce_release_scorecard,
)


def check_windows_evaluation(source_root: Path, baseline_path: Path, version: str):
    """Validate a scoped desktop evaluation while retaining the full release decision."""
    from tech_connector.game_engine.integration.playable_project_qualification_service import (
        playable_project_source_fingerprint,
    )
    from tech_connector.game_engine.integration.release_scorecard_guard_service import (
        compare_release_scorecard,
        load_release_scorecard_baseline,
    )

    if not re.fullmatch(r"\d+\.\d+-beta\.\d+", version) or source_root.name != "tools":
        raise ValueError("A versioned desktop beta in the combined repository is required.")
    root = source_root.parent
    approval = root / ".github" / "windows-evaluation.json"
    record = json.loads(approval.read_bytes())

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    if git("status", "--porcelain", "--untracked-files=all", "--", "tools", ".github/windows-evaluation.json"):
        raise ValueError("Evaluation requires a clean source and approval checkout.")
    if record["scope"] != "unsigned-windows-desktop" or record["version"] != version:
        raise ValueError("Approval does not apply to this build.")
    if git("rev-parse", "HEAD:tools") != record["tools_tree"]:
        raise ValueError("Evaluation is for a different Git source tree.")
    snapshot = record["snapshot"]
    if playable_project_source_fingerprint(source_root) != snapshot["source_fingerprint"]:
        raise ValueError("Evaluation is for a different runtime.")
    baseline = load_release_scorecard_baseline(baseline_path)
    production = compare_release_scorecard(snapshot, baseline)
    blockers = windows_evaluation_blockers(snapshot, baseline, record["windows"])
    return snapshot, {
        "scope": record["scope"],
        "status": "blocked" if blockers else "passed",
        "blockers": blockers,
        "production_guard": production,
    }


def windows_evaluation_blockers(snapshot, baseline, windows):
    """Require all desktop gates. Other devices, live DCC and model reruns stay unqualified."""
    required = set(baseline["required_passing_gates"]) - {"prompt.multistep_recovery"}
    blockers = sorted(required.difference(snapshot["passing_gates"]))
    if snapshot["stale_source_evidence"]:
        blockers.append("stale source evidence")
    minimum = {
        "domain.animation_characters": 84,
        "domain.unified_prompt_context": 85,
        "domain.dcc_integration": 55,
        "domain.native_specialist_dcc_depth": 43,
        "domain.platforms_shipping": 40,
        "domain.fx_simulation": 82,
        "domain.game_runtime": 75,
        "domain.editor_ux": 100,
        "domain.templates_gameplay": 85,
        "domain.production_qualification": 70,
    }
    for name, floor in minimum.items():
        value = snapshot["metrics"].get(name)
        if type(value) is not int or not floor <= value <= 100:
            blockers.append(name)
    for name in ("windows_package_executed", "windows_renderer_qualified",
                 "native_tests_passed", "staged_packages_verified"):
        if windows.get(name) is not True:
            blockers.append(name)
    return blockers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--windows-evaluation", metavar="BETA_VERSION")
    args = parser.parse_args(argv)
    if args.windows_evaluation:
        snapshot, result = check_windows_evaluation(
            Path(args.source_root).resolve(), Path(args.baseline), args.windows_evaluation,
        )
        print("Windows desktop evaluation only. Production decision:", result["production_guard"]["status"])
    else:
        snapshot, result = enforce_release_scorecard(args.source_root, args.baseline)
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps({"snapshot": snapshot, "guard": result}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Release scorecard guard: {result['status']}")
    for blocker in result["blockers"]:
        print(f"BLOCKED: {blocker}")
    print(f"Report: {output}")
    return 0 if result["status"] == "passed" else 2


if __name__ == "__main__":
    sys.exit(main())
