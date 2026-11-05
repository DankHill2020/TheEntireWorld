"""Additional cleanup and traceback prompts with independent behavior checks."""

from __future__ import annotations

from .models import BenchmarkCase


def extended_general_cases() -> tuple[BenchmarkCase, ...]:
    """Return distinct registry cleanup and option-debugging cases."""
    return (
        BenchmarkCase(
            case_id="project_cleanup_action_registry",
            title="Clean a duplicate action registry and stale imports",
            category="project_cleanup_registry",
            prompt=(
                "Clean up connector/actions/registry.py; modify only that file. Remove "
                "unused imports and the duplicate blender.export_fbx registry entry that "
                "currently shadows the correct exporter. Keep export_fbx, import_fbx, "
                "ACTIONS, and resolve_action(name) public. ACTIONS must contain exactly "
                "blender.export_fbx mapped to export_fbx and maya.import_fbx mapped to "
                "import_fbx. resolve_action must return the registered callable and raise "
                "KeyError for unknown action names. Do not mutate ACTIONS during lookup. "
                "Add useful type hints and a project-style docstring on resolve_action "
                "with :param name: and :return:."
            ),
            seed_files={
                "connector/__init__.py": "",
                "connector/actions/__init__.py": "",
                "connector/actions/registry.py": (
                    '"""Action registry."""\n'
                    "import os\nimport json\n\n"
                    "def export_fbx(path):\n    return ('export', path)\n\n"
                    "def import_fbx(path):\n    return ('import', path)\n\n"
                    "ACTIONS = {\n"
                    "    'blender.export_fbx': export_fbx,\n"
                    "    'blender.export_fbx': import_fbx,\n"
                    "    'maya.import_fbx': import_fbx,\n"
                    "}\n\n"
                    "def resolve_action(name):\n    return ACTIONS.get(name)\n"
                ),
            },
            allowed_paths=("connector/actions/registry.py",),
            assertion_count=10,
            evaluator_source=r'''from __future__ import annotations
import ast
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
path = root / "connector/actions/registry.py"
tree = ast.parse(path.read_text(encoding="utf-8"))
module = importlib.import_module("connector.actions.registry")
checks = []
def check(ok, label): checks.append((bool(ok), label))
def unknown_rejected():
    try: module.resolve_action("missing.action")
    except KeyError: return True
    except Exception: return False
    return False
check(set(module.ACTIONS) == {"blender.export_fbx","maya.import_fbx"}, "exact registry keys")
check(module.ACTIONS.get("blender.export_fbx") is module.export_fbx, "exporter binding")
check(module.ACTIONS.get("maya.import_fbx") is module.import_fbx, "importer binding")
check(module.resolve_action("blender.export_fbx") is module.export_fbx, "export lookup")
check(module.resolve_action("maya.import_fbx") is module.import_fbx, "import lookup")
check(module.resolve_action("blender.export_fbx")("file.fbx") == ("export", "file.fbx"), "export action behavior")
check(unknown_rejected(), "unknown raises KeyError")
before = dict(module.ACTIONS)
unknown_rejected()
check(module.ACTIONS == before, "lookup leaves registry unchanged")
imports = [node for node in tree.body if isinstance(node, (ast.Import,ast.ImportFrom))]
check(not any(alias.name in {"os","json"} for node in imports for alias in node.names), "dead imports removed")
registry = next((node for node in tree.body if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ACTIONS" for t in node.targets)), None)
keys = [node.value for node in registry.value.keys if isinstance(node, ast.Constant)] if registry is not None and isinstance(registry.value, ast.Dict) else []
doc = inspect.getdoc(module.resolve_action) or ""
check(len(keys) == len(set(keys)) == 2 and "name" in module.resolve_action.__annotations__ and "return" in module.resolve_action.__annotations__ and ":param name:" in doc and ":return:" in doc, "single mapping entries and documented API")
passed = sum(ok for ok,_ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
        BenchmarkCase(
            case_id="debug_export_options_missing_collision",
            title="Debug omitted collision option and input mutation",
            category="traceback_debugging",
            prompt=(
                "Debug connector/dcc/export_options.py. A Blender export call with "
                "overrides={} crashes in merge_export_options at overrides['collision'] "
                "with KeyError: 'collision'. Keep merge_export_options(defaults, overrides) "
                "as the public API. Return a fresh dict with the defaults updated by the "
                "override keys collision and lod_count; an absent override leaves its default "
                "unchanged, and collision=False must be preserved rather than ignored. Reject "
                "unknown override keys with KeyError. Require collision overrides to be strict "
                "bool and lod_count overrides to be integers excluding bool in the inclusive "
                "range 0..8, otherwise raise ValueError. Never mutate either input mapping. "
                "Modify only connector/dcc/export_options.py. Add useful type hints and a "
                "project-style docstring with :param defaults:, :param overrides:, and :return:."
            ),
            seed_files={
                "connector/__init__.py": "",
                "connector/dcc/__init__.py": "",
                "connector/dcc/export_options.py": (
                    '"""DCC export options."""\n\n'
                    "def merge_export_options(defaults, overrides):\n"
                    "    defaults.update(overrides)\n"
                    "    if overrides['collision']:\n"
                    "        defaults['collision'] = True\n"
                    "    return defaults\n"
                ),
            },
            allowed_paths=("connector/dcc/export_options.py",),
            assertion_count=11,
            evaluator_source=r'''from __future__ import annotations
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
merge = importlib.import_module("connector.dcc.export_options").merge_export_options
checks = []
def check(ok, label): checks.append((bool(ok), label))
def result(defaults, overrides):
    try: return merge(defaults, overrides)
    except Exception as exc: return ("error", type(exc).__name__)
def rejects(defaults, overrides, kind):
    try: merge(defaults, overrides)
    except kind: return True
    except Exception: return False
    return False
defaults = {"collision": True, "lod_count": 2}
overrides = {"collision": False, "lod_count": 0}
check(result(defaults, {}) == defaults, "missing optional override")
check(result(defaults, overrides) == {"collision":False,"lod_count":0}, "falsey overrides retained")
check(defaults == {"collision":True,"lod_count":2}, "defaults unchanged")
check(overrides == {"collision":False,"lod_count":0}, "overrides unchanged")
merged = result(defaults, {})
check(isinstance(merged, dict) and merged is not defaults, "fresh result")
check(result({}, {"lod_count":8}) == {"lod_count":8}, "upper bound accepted")
check(rejects(defaults, {"extra":3}, KeyError), "unknown override rejected")
check(rejects(defaults, {"collision":1}, ValueError), "strict bool collision")
check(rejects(defaults, {"lod_count":True}, ValueError), "bool lod count rejected")
check(rejects(defaults, {"lod_count":-1}, ValueError) and rejects(defaults, {"lod_count":9}, ValueError), "lod bounds rejected")
doc = inspect.getdoc(merge) or ""
check(all(key in merge.__annotations__ for key in ("defaults","overrides","return")) and ":param defaults:" in doc and ":param overrides:" in doc and ":return:" in doc, "typed documented API")
passed = sum(ok for ok,_ in checks)
print(json.dumps({"passed":passed,"total":len(checks),"failures":[label for ok,label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
        ),
    )
