"""Prompt edit holdouts for cross-package handoffs and pipeline result handling."""

from __future__ import annotations

from .models import BenchmarkCase


def extended_workflow_cases() -> tuple[BenchmarkCase, ...]:
    """Return independent workflow and traceback cases with hidden behavior checks."""
    return (
        BenchmarkCase(
            case_id="maya_blender_unreal_handoff_manifest",
            title="Build a Maya to Blender to Unreal FBX handoff manifest",
            category="cross_package_workflow",
            prompt=(
                "Implement handoff_manifest(exports, unreal_folder) in pipeline/handoff.py; "
                "modify only that file. This offline helper receives an iterable of mapping "
                "records from a Maya or Blender export step. Each record has source_dcc, "
                "fbx_path, asset_type, and frame_range. source_dcc must be 'maya' or "
                "'blender' case-insensitively; asset_type must be 'static_mesh' or "
                "'skeletal_mesh'. fbx_path must be a str or pathlib.Path with an .fbx "
                "suffix and a safe stem matching [A-Za-z_][A-Za-z0-9_]*. frame_range "
                "must be None for static meshes, or a two-integer tuple (excluding bool) "
                "with end >= start for skeletal meshes. unreal_folder must be /Game or "
                "a /Game/... path of safe segments; one trailing slash is allowed. Reject "
                "invalid records, unsafe paths, and duplicate stems ignoring case with "
                "ValueError. Return a tuple of new dictionaries in input order with exactly "
                "source_dcc, source_file, asset_type, frame_range, and unreal_path keys. "
                "Use normalized lowercase source_dcc, str(fbx_path), original asset_type "
                "and frame_range, and unreal_folder/stem joined by one slash. Do not "
                "require files to exist and do not mutate inputs. Add useful type hints "
                "and a project-style docstring with :param and :return: fields."
            ),
            seed_files={
                "pipeline/__init__.py": "",
                "pipeline/handoff.py": (
                    '"""Cross-package asset handoff manifest."""\n\n'
                    "def handoff_manifest(exports, unreal_folder):\n"
                    "    return [dict(row, unreal_path=unreal_folder + '/' + row['fbx_path']) "
                    "for row in exports]\n"
                ),
            },
            allowed_paths=("pipeline/handoff.py",),
            assertion_count=12,
            evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
handoff = importlib.import_module("pipeline.handoff").handoff_manifest
checks = []
def check(ok, label): checks.append((bool(ok), label))
def result(rows, folder):
    try: return handoff(rows, folder)
    except Exception as exc: return ("error", type(exc).__name__)
def rejected(rows, folder="/Game/Props"):
    try: handoff(rows, folder)
    except ValueError: return True
    except Exception: return False
    return False
mesh = {"source_dcc":"MAYA","fbx_path":"C:/exports/Crate_A.fbx","asset_type":"static_mesh","frame_range":None}
rig = {"source_dcc":"blender","fbx_path":Path("Hero_Run.FBX"),"asset_type":"skeletal_mesh","frame_range":(-2,24)}
rows = [mesh,rig]
snapshot = [dict(row) for row in rows]
expected = ({"source_dcc":"maya","source_file":"C:/exports/Crate_A.fbx","asset_type":"static_mesh","frame_range":None,"unreal_path":"/Game/Props/Crate_A"}, {"source_dcc":"blender","source_file":"Hero_Run.FBX","asset_type":"skeletal_mesh","frame_range":(-2,24),"unreal_path":"/Game/Props/Hero_Run"})
check(result(rows,"/Game/Props/") == expected, "cross-package paths, order and exact rows")
check(rows == snapshot, "input records unchanged")
check(result([],"/Game") == (), "empty input")
check(result([mesh],"/Game") == (dict(expected[0], unreal_path="/Game/Crate_A"),), "Game root")
check(rejected([mesh,dict(mesh, fbx_path="crate_a.fbx")]), "duplicate stems rejected")
check(rejected([dict(mesh, source_dcc="houdini")]), "unknown source rejected")
check(rejected([dict(mesh, fbx_path="../Bad-Name.fbx")]), "unsafe stem rejected")
check(rejected([dict(mesh, fbx_path="Crate_A.obj")]), "non-FBX rejected")
check(rejected([dict(mesh, frame_range=(1,3))]), "static animation range rejected")
check(rejected([dict(rig, frame_range=(True,3))]) and rejected([dict(rig, frame_range=(5,3))]), "skeletal frame range rejected")
check(rejected([mesh],"/Game/../Props") and rejected([mesh],"/Game//Props"), "unsafe Unreal folder rejected")
doc = inspect.getdoc(handoff) or ""
check(all(key in handoff.__annotations__ for key in ("exports","unreal_folder","return")) and all(":param " + key + ":" in doc for key in ("exports","unreal_folder")) and ":return:" in doc, "typed documented API")
passed = sum(ok for ok,_ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
        BenchmarkCase(
            case_id="debug_pipeline_falsey_step_result",
            title="Keep falsey but valid pipeline step results",
            category="pipeline_traceback_debugging",
            prompt=(
                "Debug pipeline/results.py; modify only that file. A successful node "
                "returning zero is reported as missing because record_step uses 'if not "
                "value'. Keep record_step(results, node_name, value) public. results is a "
                "mapping of previous node results. Return a fresh dict with node_name "
                "mapped to value when value is not None, including 0, False, empty "
                "strings, empty tuples and empty dictionaries. Reject None with "
                "ValueError. Reject a blank or whitespace-only node_name with ValueError "
                "and strip surrounding whitespace from valid names. Reject an existing "
                "node_name with KeyError; never overwrite previous results. Do not mutate "
                "results or value. Add useful type hints and a project-style docstring "
                "with :param results:, :param node_name:, :param value:, and :return:."
            ),
            seed_files={
                "pipeline/__init__.py": "",
                "pipeline/results.py": (
                    '"""Pipeline node result bookkeeping."""\n\n'
                    "def record_step(results, node_name, value):\n"
                    "    if not value:\n        raise ValueError('missing result')\n"
                    "    results[node_name] = value\n    return results\n"
                ),
            },
            allowed_paths=("pipeline/results.py",),
            assertion_count=11,
            evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
record = importlib.import_module("pipeline.results").record_step
checks = []
def check(ok, label): checks.append((bool(ok), label))
def result(previous, name, value):
    try: return record(previous,name,value)
    except Exception as exc: return ("error",type(exc).__name__)
def rejects(previous, name, value, kind):
    try: record(previous,name,value)
    except kind: return True
    except Exception: return False
    return False
check(result({},"zero",0) == {"zero":0}, "zero retained")
check(result({},"false",False) == {"false":False}, "false retained")
check(result({},"empty","") == {"empty":""}, "empty string retained")
check(result({},"tuple",()) == {"tuple":()}, "empty tuple retained")
value = {}
check(result({},"dict",value) == {"dict":{}} and value == {}, "empty mapping retained")
previous = {"first":1}
output = result(previous," second ",2)
check(output == {"first":1,"second":2}, "trimmed name and prior result retained")
check(previous == {"first":1} and output is not previous, "fresh result without mutation")
check(rejects({},"x",None,ValueError), "None rejected")
check(rejects({},"  ",1,ValueError), "blank name rejected")
check(rejects({"first":1}," first ",2,KeyError) and previous == {"first":1}, "duplicate rejected without overwrite")
doc = inspect.getdoc(record) or ""
check(all(key in record.__annotations__ for key in ("results","node_name","value","return")) and all(":param " + key + ":" in doc for key in ("results","node_name","value")) and ":return:" in doc, "typed documented API")
passed = sum(ok for ok,_ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
    )
