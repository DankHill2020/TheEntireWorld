"""Block packaging when the current exact-source scorecard regresses."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from tech_connector.game_engine.integration.release_scorecard_guard_service import (
    enforce_release_scorecard,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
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
