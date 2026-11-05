"""Isolate subprocess overhead for generated proof modules."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from tech_connector.services.project_edit_agent_part_05 import _disposable_test_commands


def _run_commands(commands: list[list[str]], root: Path, expected: int) -> float:
    started = perf_counter()
    observed = 0
    for command in commands:
        completed = subprocess.run(
            [sys.executable, *command[1:]], cwd=root,
            text=True, capture_output=True, timeout=30,
        )
        if completed.returncode:
            raise RuntimeError(completed.stderr)
        match = re.search(r"Ran\s+(\d+)\s+tests?", completed.stderr)
        if match is None:
            raise RuntimeError("Unittest output omitted executed test count")
        observed += int(match.group(1))
    if observed != expected:
        raise RuntimeError(f"Expected {expected} proofs, ran {observed}")
    return perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--modules", type=int, default=16)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.modules < 2 or args.rounds < 1:
        parser.error("Use at least two modules and one round")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        validation = root / "__tech_connector_validation__"
        validation.mkdir()
        paths = []
        for index in range(args.modules):
            name = f"test_requirement_contract_{index:03d}.py"
            (validation / name).write_text(
                "import unittest\n"
                f"class Contract{index:03d}(unittest.TestCase):\n"
                "    def test_observation(self):\n"
                "        self.assertTrue(True)\n",
                encoding="utf-8",
            )
            paths.append(f"__tech_connector_validation__/{name}")
        individual = [
            ["python", "-m", "unittest", "discover", "-s",
             "__tech_connector_validation__", "-p", Path(path).name]
            for path in paths
        ]
        batched = _disposable_test_commands(paths)
        old_times = []
        new_times = []
        for _ in range(args.rounds):
            old_times.append(_run_commands(individual, root, args.modules))
            new_times.append(_run_commands(batched, root, args.modules))
    report = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "modules": args.modules, "rounds": args.rounds,
        "individual_seconds": [round(value, 4) for value in old_times],
        "batched_seconds": [round(value, 4) for value in new_times],
        "median_individual_seconds": round(statistics.median(old_times), 4),
        "median_batched_seconds": round(statistics.median(new_times), 4),
        "median_speedup": round(statistics.median(old_times) / statistics.median(new_times), 2),
        "proofs_verified_each_run": args.modules,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
