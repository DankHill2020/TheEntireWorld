"""Distinct offline DCC and engine coding prompts with hidden behavior checks."""

from __future__ import annotations

from .models import BenchmarkCase


def extended_dcc_cases() -> tuple[BenchmarkCase, ...]:
    """Return prompt-driven export, bake, and engine import tasks."""
    return (
        BenchmarkCase(
            case_id="blender_selected_mesh_export_plan",
            title="Select visible Blender meshes for FBX export",
            category="blender_export_selection",
            prompt=(
                "Implement collect_selected_meshes(objects) in blender_pipeline/selection.py; "
                "modify only that file. This offline helper receives an iterable of mapping "
                "snapshots from Blender with name, type, selected, and hidden fields. Strip "
                "names and reject blank or path-separator names with ValueError. Require type "
                "to be a string and selected/hidden to be strict bools; reject malformed rows "
                "with ValueError. Return a tuple of names in input order for selected, visible "
                "MESH objects only. Deduplicate names case-insensitively so the first eligible "
                "spelling wins; an ineligible object must not reserve a name. Do not mutate "
                "snapshots. Add type hints and a useful project-style docstring with :param "
                "objects: and :return:."
            ),
            seed_files={
                "blender_pipeline/__init__.py": "",
                "blender_pipeline/selection.py": (
                    '"""Select Blender export objects."""\n\n'
                    "def collect_selected_meshes(objects):\n"
                    "    return [obj['name'] for obj in objects if obj.get('selected')]\n"
                ),
            },
            allowed_paths=("blender_pipeline/selection.py",),
            assertion_count=12,
            evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
select = importlib.import_module("blender_pipeline.selection").collect_selected_meshes
checks = []
def check(ok, label): checks.append((bool(ok), label))
def rejected(row):
    try: select([row])
    except ValueError: return True
    except Exception: return False
    return False
rows = [
    {"name":"Cube", "type":"MESH", "selected":False, "hidden":False},
    {"name":"cube", "type":"MESH", "selected":True, "hidden":False},
    {"name":"CUBE", "type":"MESH", "selected":True, "hidden":False},
    {"name":"Camera", "type":"CAMERA", "selected":True, "hidden":False},
    {"name":"Hidden", "type":"MESH", "selected":True, "hidden":True},
    {"name":"Prop", "type":"MESH", "selected":True, "hidden":False},
]
original = [dict(row) for row in rows]
check(select(rows) == ("cube", "Prop"), "selection, visibility, order and duplicate spelling")
check(rows == original, "input unchanged")
check(select([]) == (), "empty input")
check(select([{"name":"A", "type":"EMPTY", "selected":True, "hidden":False}, {"name":"a", "type":"MESH", "selected":True, "hidden":False}]) == ("a",), "ineligible type does not reserve")
check(select([{"name":"A", "type":"MESH", "selected":True, "hidden":True}, {"name":"a", "type":"MESH", "selected":True, "hidden":False}]) == ("a",), "hidden name does not reserve")
check(rejected({"name":" ","type":"MESH","selected":True,"hidden":False}), "blank name rejected")
check(rejected({"name":"A/B","type":"MESH","selected":True,"hidden":False}), "separator rejected")
check(rejected({"name":"A","type":"MESH","selected":1,"hidden":False}), "nonbool selected rejected")
check(rejected({"name":"A","type":"MESH","selected":True,"hidden":0}), "nonbool hidden rejected")
check(rejected({"name":"A","type":None,"selected":True,"hidden":False}), "nonstring type rejected")
check(rejected({"name":"A","type":"MESH","selected":True}), "missing field rejected")
doc = inspect.getdoc(select) or ""
check(all(key in select.__annotations__ for key in ("objects","return")) and ":param objects:" in doc and ":return:" in doc, "typed documented API")
passed = sum(ok for ok, _ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
        BenchmarkCase(
            case_id="maya_animation_bake_samples",
            title="Build inclusive Maya control-bake frame samples",
            category="maya_animation_bake",
            prompt=(
                "Implement bake_frames(start_frame, end_frame, step=1) in "
                "maya_pipeline/bake.py; modify only that file. This offline helper plans the "
                "integer frames for baking animation from joints to controls. Require all "
                "three arguments to be integers excluding bool; reject invalid types with "
                "TypeError. Require step > 0 and end_frame >= start_frame, otherwise raise "
                "ValueError. Return a tuple of frames starting at start_frame, advancing by "
                "step, and always including end_frame exactly once even when it is off the "
                "step grid. Reject plans with more than 10000 returned frames with ValueError "
                "before allocating the result. Add useful type hints and a project-style "
                "docstring with :param start_frame:, :param end_frame:, :param step:, and :return:."
            ),
            seed_files={
                "maya_pipeline/__init__.py": "",
                "maya_pipeline/bake.py": (
                    '"""Maya animation bake sample planning."""\n\n'
                    "def bake_frames(start_frame, end_frame, step=1):\n"
                    "    return range(start_frame, end_frame, step)\n"
                ),
            },
            allowed_paths=("maya_pipeline/bake.py",),
            assertion_count=13,
            evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
bake = importlib.import_module("maya_pipeline.bake").bake_frames
checks = []
def check(ok, label): checks.append((bool(ok), label))
def raises(args, kind):
    try: bake(*args)
    except kind: return True
    except Exception: return False
    return False
check(bake(1, 4) == (1, 2, 3, 4), "inclusive default step")
check(bake(1, 6, 2) == (1, 3, 5, 6), "off-grid end included")
check(bake(1, 5, 2) == (1, 3, 5), "on-grid end once")
check(bake(-3, 1, 3) == (-3, 0, 1), "negative range")
check(bake(7, 7, 3) == (7,), "single frame")
check(raises((True, 3), TypeError), "bool start rejected")
check(raises((1, False), TypeError), "bool end rejected")
check(raises((1, 3, True), TypeError), "bool step rejected")
check(raises((1, 3, 1.5), TypeError), "float step rejected")
check(raises((3, 1), ValueError), "reversed bounds rejected")
check(raises((1, 3, 0), ValueError) and raises((1, 3, -1), ValueError), "nonpositive step rejected")
check(raises((0, 10000), ValueError) and len(bake(0, 9999)) == 10000, "size cap")
doc = inspect.getdoc(bake) or ""
check(all(key in bake.__annotations__ for key in ("start_frame","end_frame","step","return")) and all(":param " + key + ":" in doc for key in ("start_frame","end_frame","step")) and ":return:" in doc, "typed documented API")
passed = sum(ok for ok, _ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
        BenchmarkCase(
            case_id="unreal_fbx_import_plan",
            title="Plan Unreal asset imports from DCC FBX paths",
            category="unreal_import_planning",
            prompt=(
                "Implement build_import_plan(fbx_paths, destination) in "
                "unreal_pipeline/import_plan.py; modify only that file. This pure-Python "
                "helper prepares Unreal Static Mesh imports from Blender or Maya FBX exports. "
                "fbx_paths is an iterable of str or pathlib.Path paths; every path must have "
                "an .fbx suffix case-insensitively. The file stem must be an Unreal-safe asset "
                "name matching [A-Za-z_][A-Za-z0-9_]*. destination must be /Game or a "
                "/Game/... path whose slash-separated child segments match the same name "
                "pattern; accept one trailing slash and reject blank or traversal segments. "
                "Return a tuple of dicts in input order with exactly source_file, asset_name, "
                "and asset_path keys. source_file is str(input_path); asset_name is the stem; "
                "asset_path joins the normalized destination and stem with one slash. Reject "
                "invalid input with ValueError, including case-insensitive duplicate stems; "
                "do not mutate caller inputs and do not require files to exist. Add type hints "
                "and a useful project-style docstring with :param and :return: fields."
            ),
            seed_files={
                "unreal_pipeline/__init__.py": "",
                "unreal_pipeline/import_plan.py": (
                    '"""Unreal FBX import plans."""\n\n'
                    "def build_import_plan(fbx_paths, destination):\n"
                    "    return [str(path) for path in fbx_paths]\n"
                ),
            },
            allowed_paths=("unreal_pipeline/import_plan.py",),
            assertion_count=13,
            evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
plan = importlib.import_module("unreal_pipeline.import_plan").build_import_plan
checks = []
def check(ok, label): checks.append((bool(ok), label))
def rejected(paths, destination):
    try: plan(paths, destination)
    except ValueError: return True
    except Exception: return False
    return False
def result(paths, destination):
    try: return plan(paths, destination)
    except Exception as exc: return ("error", type(exc).__name__)
sources = ["exports/Hero.fbx", "exports/Crate.FBX"]
before = list(sources)
expected = (
    {"source_file":"exports/Hero.fbx","asset_name":"Hero","asset_path":"/Game/Props/Hero"},
    {"source_file":"exports/Crate.FBX","asset_name":"Crate","asset_path":"/Game/Props/Crate"},
)
check(result(sources, "/Game/Props/") == expected, "FBX plan shape, path and order")
check(sources == before, "sources unchanged")
check(result([], "/Game") == (), "empty plan")
check(result([Path("Hero.fbx")], "/Game") == ({"source_file":str(Path("Hero.fbx")),"asset_name":"Hero","asset_path":"/Game/Hero"},), "Path input and Game root")
check(rejected(["Hero.fbx", "hero.FBX"], "/Game"), "case-insensitive duplicate rejected")
check(rejected(["Hero.obj"], "/Game"), "wrong extension rejected")
check(rejected(["No Extension"], "/Game"), "missing extension rejected")
check(rejected(["bad-name.fbx"], "/Game"), "invalid asset stem rejected")
check(rejected(["9Hero.fbx"], "/Game"), "digit-leading stem rejected")
check(rejected(["Hero.fbx"], "/Game/../Props"), "traversal destination rejected")
check(rejected(["Hero.fbx"], "Game/Props"), "non-Game destination rejected")
check(rejected(["Hero.fbx"], "/Game/Bad-Name"), "invalid destination segment rejected")
doc = inspect.getdoc(plan) or ""
check(all(key in plan.__annotations__ for key in ("fbx_paths","destination","return")) and ":param fbx_paths:" in doc and ":param destination:" in doc and ":return:" in doc, "typed documented API")
passed = sum(ok for ok, _ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
    )
