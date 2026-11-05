"""Traceback-driven debugging prompts for the official edit workflow."""

from __future__ import annotations

from .models import BenchmarkCase


def debug_cases() -> tuple[BenchmarkCase, ...]:
    """Return distinct traceback-driven debugging cases."""
    return (BenchmarkCase(
        case_id="debug_optional_export_range",
        title="Debug a DCC export frame range with an omitted end frame",
        category="traceback_debugging",
        prompt=(
            "Debug connector/dcc/frame_range.py. A Maya export with start_frame=10 and "
            "end_frame=None crashes in export_frames at `if end_frame < start_frame` "
            "with `TypeError: '<' not supported between instances of 'NoneType' and 'int'`. "
            "Keep export_frames(start_frame, end_frame=None) as the public API. An omitted end "
            "frame means a one-frame export. Return an inclusive tuple of frame integers. "
            "Reject bool or non-integer bounds with TypeError, reversed ranges with ValueError, "
            "and ranges longer than 10000 frames with ValueError. Do not change any other file. "
            "Add type hints and a useful project-style docstring with :param and :return: fields."
        ),
        seed_files={
            "connector/__init__.py": "",
            "connector/dcc/__init__.py": "",
            "connector/dcc/frame_range.py": (
                '"""DCC frame-range utilities."""\n\n'
                "def export_frames(start_frame, end_frame=None):\n"
                "    if end_frame < start_frame:\n"
                "        return []\n"
                "    return range(start_frame, end_frame)\n"
            ),
        },
        allowed_paths=("connector/dcc/frame_range.py",),
        assertion_count=11,
        evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
function = importlib.import_module("connector.dcc.frame_range").export_frames
checks = []
def check(condition, label): checks.append((bool(condition), label))
check(function(10) == (10,), "omitted end uses one frame")
check(function(10, None) == (10,), "explicit None uses one frame")
check(function(2, 4) == (2, 3, 4), "inclusive range")
check(function(0, 0) == (0,), "single zero frame")
check(function(-2, 0) == (-2, -1, 0), "negative frame range")
for args, exception, label in [
    ((True, 2), TypeError, "bool start rejected"),
    ((1, False), TypeError, "bool end rejected"),
    ((1, 1.5), TypeError, "float rejected"),
    ((4, 2), ValueError, "reverse rejected"),
    ((0, 10000), ValueError, "oversize rejected"),
]:
    try: function(*args)
    except exception: check(True, label)
    except Exception: check(False, label)
    else: check(False, label)
annotations = function.__annotations__
docstring = inspect.getdoc(function) or ""
check("start_frame" in annotations and "end_frame" in annotations and "return" in annotations and ":param start_frame:" in docstring and ":param end_frame:" in docstring and ":return:" in docstring, "hints and project docstring")
passed = sum(ok for ok, _ in checks)
print(json.dumps({"passed": passed, "total": len(checks), "failures": [label for ok, label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
    ),)
