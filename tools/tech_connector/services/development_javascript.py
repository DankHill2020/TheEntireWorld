"""Run explicitly approved node:test references against a disposable draft."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading

from .development_checks import _system_node
from .development_session import DevelopmentBlocked
from .development_workspace import _relative, _text

_TIMEOUT = 15
_MAX_BYTES = 65536

# Read the private receipt id before loading any staged code. Only the controller
# constructs the runner. No command interpolation, file discovery or TAP parsing.
_RUNNER = r"""
(async () => {
  const fs = require('node:fs');
  const {run} = require('node:test');
  const send = fs.writeSync.bind(fs, 2);
  const encode = JSON.stringify;
  const {receipt, files} = JSON.parse(fs.readFileSync(0, 'utf8'));
  if (!process.permission || process.permission.has('child') || process.permission.has('fs.write'))
    throw Error('Node permission restrictions unavailable');
  let summary;
  const events = [];
  for await (const {type, data} of run({files, isolation:'none', concurrency:1, timeout:10000})) {
    if (type === 'test:summary') summary = {counts:data.counts, success:data.success};
    if (type === 'test:pass' || type === 'test:fail') {
      events.push({type, name:data.name, file:data.file, line:data.line, suite:data.details?.type === 'suite',
                   skipped:!!data.skip || !!data.todo});
    }
  }
  send(encode({receipt, events, summary}));
})().catch(() => {process.exitCode = 1;});
"""


def _run(node: Path, root: Path, tests: list[Path]) -> tuple[int, bytes, str]:
    if any(char in str(root) for char in "*,?"):
        raise DevelopmentBlocked("Use a temporary directory without permission pattern characters.")
    receipt = secrets.token_hex(24)
    flags = [str(node), "--permission", "--allow-fs-read=" + str(root), "--no-addons",
             "--preserve-symlinks", "--preserve-symlinks-main",
             "--no-warnings", "--max-old-space-size=192", "-e", _RUNNER]
    env = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" and "SystemRoot" in os.environ else {}
    # Always discard stdout. Read a bounded frame and kill the sole process even
    # when user code loops or blocks before writing to stderr.
    request = json.dumps({"receipt": receipt, "files": [str(root / p) for p in tests]}).encode()
    with subprocess.Popen(
        flags, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, shell=False,
        cwd=root, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as child:
        timer = threading.Timer(_TIMEOUT, child.kill)
        timer.start()
        try:
            # A pipe cannot be rewound to recover the receipt from test code.
            child.stdin.write(request)
            child.stdin.close()
            data = child.stderr.read(_MAX_BYTES + 1)
            if len(data) > _MAX_BYTES:
                child.kill()
                raise DevelopmentBlocked("Node test output exceeded the evidence limit.")
            return child.wait(), data, receipt
        finally:
            timer.cancel()


def _evaluate(root, tests, status, data, receipt):
    try:
        report = json.loads(data)
    except (ValueError, RecursionError):
        report = {}
    if (not isinstance(report, dict) or report.get("receipt") != receipt
            or not isinstance(report.get("events"), list)):
        return {"ok": False, "error": "No valid Node test receipt. Check runtime support or an interrupted test."}

    names = {root / path: path.as_posix() for path in tests}
    pending = set(names)
    passed, failed = [], []
    for row in report["events"]:
        if not isinstance(row, dict) or not isinstance(row.get("file"), str):
            return {"ok": False, "error": "Invalid Node test event."}
        path = Path(row["file"])
        name = row.get("name")
        if (path not in names or not isinstance(name, str) or not name.strip() or name == "<anonymous>"
                or type(row.get("line")) is not int or row["line"] < 1):
            return {"ok": False, "error": "Missing a named test at an approved source location."}
        key = f"{names[path]}:{row['line']} {name}"
        if row.get("type") != "test:pass" or row.get("skipped") is not False:
            failed.append(key)
        elif row.get("suite") is False:
            passed.append(key)
            pending.discard(path)
    summary = report.get("summary")
    counts = summary.get("counts") if isinstance(summary, dict) else None
    if not isinstance(counts, dict):
        return {"ok": False, "error": "Node did not confirm final test counts."}
    expected = {"tests": len(passed), "passed": len(passed), "failed": 0, "skipped": 0, "todo": 0,
                "cancelled": 0, "suites": len(report["events"]) - len(passed)}
    counts_match = all(type(counts.get(key)) is int and counts[key] == n for key, n in expected.items())
    if status or failed or pending or summary.get("success") is not True or not counts_match:
        return {"ok": False, "error": "Every selected file must pass named tests without skips.",
                "failed_cases": failed, "missing": sorted(names[path] for path in pending)}
    return {"ok": True, "passed_cases": sorted(passed)}


def approved_javascript_tests(test_files, approve):
    """Bind trusted read-only test paths. Approval is required for each exact snapshot."""
    if not callable(approve):
        raise DevelopmentBlocked("Supply a local approval handler to run JavaScript tests.")
    if isinstance(test_files, (str, bytes, Path)):
        raise ValueError("Supply a list of test paths.")
    tests = sorted(_relative(p) for p in test_files)
    if (not tests or len(set(tests)) != len(tests)
            or not all(p.suffix in {".js", ".mjs", ".cjs"} and
                       (p.stem.startswith("test_") or p.stem.endswith((".test", ".spec"))) for p in tests)):
        raise ValueError("Use distinct *.test, *.spec or test_* JavaScript references.")

    def check(snapshot):
        staged = {_relative(p): data for p, data in snapshot.items()}
        if len(staged) != len(snapshot) or not set(tests).issubset(staged):
            raise DevelopmentBlocked("A requested test is missing or another path aliases it.")
        for data in staged.values():
            _text(data)  # Reject mutable or non-text inputs before local approval.
        files = {p.as_posix(): data.decode("utf-8") for p, data in staged.items()}
        hashes = {p.as_posix(): hashlib.sha256(data).hexdigest() for p, data in staged.items()}
        proposal = {
            "command": "Run selected node:test files in a disposable workspace",
            "warning": "Only approve trusted code. This runs staged code with your OS permissions, "
                       "including possible network access.",
            "tests": [p.as_posix() for p in tests], "files": files, "sha256": dict(hashes),
        }
        if approve(proposal) is not True:
            raise DevelopmentBlocked("The test run was not approved for these exact files.")
        node = _system_node()
        if node is None:
            raise DevelopmentBlocked("No trusted system Node.js installation.")
        try:
            with tempfile.TemporaryDirectory(prefix="tc_js_review_") as folder:
                root = Path(folder).resolve()
                for path, data in staged.items():
                    target = root / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as stream:
                        stream.write(data)
                result = _evaluate(root, tests, *_run(node, root, tests))
        except OSError as exc:
            raise DevelopmentBlocked("Could not stage or start Node tests.") from exc
        return {**result, "sha256": hashes, "verified_behavior": False}

    return check
