"""Distinct project cleanup prompts with hidden behavioral checks."""

from __future__ import annotations

from .models import BenchmarkCase


def cleanup_cases() -> tuple[BenchmarkCase, ...]:
    """Return cleanup cases separate from functional feature requests."""
    return (BenchmarkCase(
        case_id="project_cleanup_asset_catalog",
        title="Remove a shadowed asset selector and dead imports",
        category="project_cleanup",
        prompt=(
            "Clean up connector/assets/catalog.py. It has two shadowing definitions of "
            "active_asset_names and unused imports. Leave exactly one definition and remove "
            "the dead imports. Keep active_asset_names(records) as the public API. Each record "
            "must be a mapping with a nonblank string name and a strict bool active field; "
            "reject malformed records with ValueError. Return a tuple of active asset names "
            "in input order, keeping the first active spelling of case-insensitive duplicates. "
            "A disabled record must not reserve its name. Do not mutate the input. Add useful "
            "type hints and a project-style docstring with :param records: and :return:. "
            "Modify only connector/assets/catalog.py."
        ),
        seed_files={
            "connector/__init__.py": "",
            "connector/assets/__init__.py": "",
            "connector/assets/catalog.py": (
                '"""Asset catalog helpers."""\n'
                "import json\nimport os\nfrom pathlib import Path\n\n"
                "def active_asset_names(records):\n"
                "    return [row['name'] for row in records if row.get('active')]\n\n"
                "def active_asset_names(records):\n"
                "    return tuple({row['name']: row for row in records}.keys())\n"
            ),
        },
        allowed_paths=("connector/assets/catalog.py",),
        assertion_count=11,
        evaluator_source=r'''from __future__ import annotations
import ast
import importlib
import inspect
import json
import sys
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
path = root / "connector/assets/catalog.py"
source = path.read_text(encoding="utf-8")
tree = ast.parse(source)
selector = importlib.import_module("connector.assets.catalog").active_asset_names
checks = []
def check(condition, label): checks.append((bool(condition), label))

records = [
    {"name": "Hero", "active": False},
    {"name": "hero", "active": True},
    {"name": "HERO", "active": True},
    {"name": "Prop", "active": True},
    {"name": "off", "active": False},
]
original = [dict(row) for row in records]
check(selector(records) == ("hero", "Prop"), "active order and first active spelling")
check(records == original, "input unchanged")
check(selector([]) == (), "empty catalog")
check(selector([{"name": "A", "active": False}, {"name": "a", "active": True}]) == ("a",), "disabled name not reserved")
for bad, label in [
    ({"name": " ", "active": True}, "blank name rejected"),
    ({"name": 4, "active": True}, "nonstring name rejected"),
    ({"name": "Hero", "active": 1}, "nonbool active rejected"),
    ({"name": "Hero"}, "missing active rejected"),
]:
    try: selector([bad])
    except ValueError: check(True, label)
    else: check(False, label)
check(sum(isinstance(node, ast.FunctionDef) and node.name == "active_asset_names" for node in tree.body) == 1, "one selector definition")
imports = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
check(not any(any(alias.name in {"json", "os", "pathlib"} for alias in node.names) for node in imports), "dead imports removed")
annotations = selector.__annotations__
doc = inspect.getdoc(selector) or ""
check("records" in annotations and "return" in annotations and ":param records:" in doc and ":return:" in doc, "hints and project docstring")
passed = sum(ok for ok, _ in checks)
print(json.dumps({"passed": passed, "total": len(checks), "failures": [label for ok, label in checks if not ok]}))
raise SystemExit(0 if passed == len(checks) else 1)
''',
    ),)
