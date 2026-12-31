"""Run focused unittest checks and collect outcomes outside the test output stream."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile


# Use the interpreter's stdlib runner even when a project contains a file
# named unittest.py. Restore project imports after loading the controller.
_PROGRAM = '''import importlib.abc
import importlib.machinery
import json
import os
import sys
import unittest
root = os.getcwd()
receipt = sys.argv.pop(1)
sys.path[:0] = [root, *(p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p)]
# Fresh bytecode for every candidate, even when same-size edits share an mtime.
sys.dont_write_bytecode = True
sys.pycache_prefix = os.path.join(root, '_tc_unwritten_proof_bytecode')
class StagedFirst(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if path is None and '.' not in fullname:
            return importlib.machinery.PathFinder.find_spec(fullname, [root])
        return None
sys.meta_path.insert(0, StagedFirst())
class Results(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.successes = []
    def addSuccess(self, test):
        super().addSuccess(test)
        self.successes.append(test.id())
class Runner(unittest.TextTestRunner):
    resultclass = Results
    def run(self, suite):
        discovered = suite.countTestCases()
        result = super().run(suite)
        if receipt:
            with open(receipt, "x", encoding="utf-8") as handle:
                json.dump(dict(discovered=discovered, ran=result.testsRun,
                    passed=result.successes, skipped=len(result.skipped),
                    expected_failures=len(result.expectedFailures),
                    unexpected_successes=len(result.unexpectedSuccesses),
                    failures=len(result.failures), errors=len(result.errors)), handle)
        return result
program = unittest.main(module=None, testRunner=Runner, exit=False)
raise SystemExit(0 if program.result.wasSuccessful() and program.result.testsRun else 1)
'''


def native_proof_command(executable: str) -> list[str]:
    """Standalone staged-package discovery, also used by the proof rehearsals."""
    return [executable, "-I", "-c", _PROGRAM, "", "discover", "-s", "_tc_validation", "-p", "test_*.py"]


def _snapshot(changes):
    records = sorted((str(Path(item["path"]).resolve()), item.get("after")) for item in changes)
    return hashlib.sha256(json.dumps(records, ensure_ascii=False).encode("utf-8")).digest()


class MeasuredRun(dict):
    """A JSON projection can describe a run, but cannot become fresh in-process evidence."""

    def __init__(self, counts=(), ids=()):
        super().__init__(counts)
        self._counts = dict(self)
        self.cases = frozenset(ids)
        self._snapshot = None

    def bind(self, changes):
        if self._snapshot is not None:
            raise ValueError("Cannot reuse a test run for another patch")
        self._snapshot = _snapshot(changes)
        return self

    def verifies(self, changes):
        return (self._snapshot is not None and self == self._counts and self.get("ok") is True
                and len(self.cases) == self.get("passed") and bool(self.cases)
                and self._snapshot == _snapshot(changes))


def _outcome(report, exit_code):
    """Only actual addSuccess events count. Partial coverage stays explicit."""
    counts = ("discovered", "ran", "skipped", "expected_failures", "unexpected_successes", "failures", "errors")
    if (not isinstance(report, dict)
            or any(type(report.get(k)) is not int or report[k] < 0 for k in counts)
            or not isinstance(report.get("passed"), list)
            or not all(isinstance(name, str) and name.strip() for name in report["passed"])):
        return MeasuredRun({"ok": False, "reason": "No valid test runner receipt", "passed": 0}, [])
    outcome = {key: report[key] for key in counts}
    ids = report["passed"]
    outcome["passed"] = len(set(ids))
    outcome["ok"] = (
        type(exit_code) is int and exit_code == 0
        and 0 < report["discovered"] == report["ran"] == len(ids) == outcome["passed"]
        and not any(report[k] for k in counts[2:])
    )
    if not outcome["ok"]:
        outcome["reason"] = "The focused test run was incomplete or unsuccessful"
    return MeasuredRun(outcome, ids)


def run_unit_tests(command, *, cwd, timeout, env=None):
    """Return the process and its own structured counts. Never scrape stdout or stderr."""
    if command[1:3] == ["-m", "unittest"]:
        args = command[3:]
    elif command[1:5] == ["-I", "-c", _PROGRAM, ""]:
        args = command[5:]
    else:
        raise ValueError("Expected a unittest command")
    with tempfile.TemporaryDirectory(prefix="tc_test_receipt_") as folder:
        receipt = Path(folder) / "outcomes.json"
        completed = subprocess.run(
            [command[0], "-I", "-c", _PROGRAM, str(receipt), *args],
            cwd=cwd, env=env, timeout=timeout, capture_output=True, text=True, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            report = json.loads(receipt.read_text(encoding="utf-8")) if not receipt.is_symlink() else None
        except (ValueError, OSError, RecursionError):
            report = None
    return completed, _outcome(report, completed.returncode)
