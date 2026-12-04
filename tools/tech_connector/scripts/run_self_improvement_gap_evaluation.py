"""Run the persistent semantic, coding, and art-pipeline gap evaluation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def main() -> int:
    _bootstrap()
    from tech_connector.services.self_improvement_gap_evaluation_service import (
        run_self_improvement_gap_evaluation,
    )

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--state-directory", default="")
    args = parser.parse_args()
    result = run_self_improvement_gap_evaluation(
        args.output,
        source_root=args.source_root,
        state_directory=args.state_directory or None,
    )
    print(json.dumps({
        key: result[key]
        for key in (
            "schema", "total", "passed", "failed", "success_rate",
            "new_gaps", "persistent_gaps", "resolved_gaps", "elapsed_seconds", "domains",
            "report_path",
        )
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
