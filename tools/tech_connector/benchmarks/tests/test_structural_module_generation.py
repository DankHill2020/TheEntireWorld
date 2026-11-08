import json

from tech_connector.services.structural_module_generation_service import (
    _repair_bare_backslash_literals,
    generate_structural_modules,
)


def test_shallow_projection_receives_bounded_complete_module_pass(tmp_path) -> None:
    path = tmp_path / "selection.py"
    source = "def collect(rows):\n    return tuple(row['name'] for row in rows)\n"
    repaired = (
        "def collect(rows):\n"
        "    seen = set()\n"
        "    result = []\n"
        "    for row in rows:\n"
        "        if 'name' not in row:\n"
        "            raise ValueError('missing name')\n"
        "        key = row['name'].casefold()\n"
        "        if key not in seen:\n"
        "            seen.add(key); result.append(row['name'])\n"
        "    return tuple(result)\n"
    )
    calls = []

    def query(stage, **_kwargs):
        calls.append(stage)
        return json.dumps({"source": repaired}), {"elapsed_ms": 1}

    plan = {"chunks": [{"path": str(path), "kind": "function", "requirements": [
        {"text": "Consume mapping records in input order and return a tuple."},
        {"text": "Reject invalid records and unsafe paths; deduplicate names."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Consume mapping snapshots in input order, deduplicate names, reject invalid records and unsafe paths, and return a tuple of exact dicts.",
        query, "ollama:test", {}, 120,
    )
    import ast
    assert ast.dump(ast.parse(files[0][2])) == ast.dump(ast.parse(repaired))
    assert timings[0]["structural_reasoning_lane"] == "validated_record_projection"
    assert not errors
    assert calls[0].key == "structural_module_generation"


def test_complete_projection_and_unrelated_task_skip_model(tmp_path) -> None:
    path = tmp_path / "selection.py"
    complete = "def collect(rows):\n    if rows is None: raise ValueError('rows')\n    return tuple(rows)\n"

    def query(*_args, **_kwargs):
        raise AssertionError("model should not be called")

    plan = {"chunks": [{"path": str(path), "kind": "function", "requirements": []}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), complete, complete)], plan,
        "Consume mapping snapshots in input order, deduplicate names, reject invalid records and unsafe paths, and return a tuple of exact dicts.",
        query, "ollama:test", {}, 120,
    )
    assert files[0][2] == complete
    assert not timings and not errors
    files, timings, errors = generate_structural_modules(
        [(str(path), complete, complete)], plan, "Rename one label.",
        query, "ollama:test", {}, 120,
    )
    assert not timings and not errors


def test_public_constant_keeps_plain_assignment_shape(tmp_path) -> None:
    path = tmp_path / "registry.py"
    source = "def action():\n    return 1\n\nACTIONS = {'a': action, 'a': action}\n\ndef resolve(name):\n    return ACTIONS.get(name)\n"
    proposed = "from typing import Callable\n\ndef action():\n    return 1\n\nACTIONS: dict[str, Callable] = {'a': action}\n\ndef resolve(name):\n    return ACTIONS[name]\n"

    def query(_stage, **_kwargs):
        return json.dumps({"source": proposed}), {"elapsed_ms": 1}

    plan = {"chunks": [{"path": str(path), "kind": "module", "requirements": [
        {"text": "Clean the duplicate registry entry and unused imports."},
        {"text": "The registry contains exactly the keys and unknown names raise KeyError."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Clean the duplicate registry entry and unused imports that shadow the correct action. The registry must contain exactly the requested keys and unknown names raise KeyError.",
        query, "ollama:test", {}, 120,
    )
    assert "ACTIONS = {'a': action}" in files[0][2]
    assert "ACTIONS:" not in files[0][2]
    assert timings and not errors


def test_rejected_module_response_records_timing_and_reason(tmp_path) -> None:
    path = tmp_path / "selection.py"
    source = "def collect(rows):\n    return tuple(rows)\n"

    def query(_stage, **_kwargs):
        return "not-json", {"elapsed_ms": 7}

    plan = {"chunks": [{"path": str(path), "kind": "function", "requirements": [
        {"text": "Deduplicate mapping records in input order."},
        {"text": "Reject invalid records and unsafe paths; return a tuple."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Consume mapping records in input order, deduplicate them, reject invalid unsafe paths, and return a tuple of exact dicts.",
        query, "ollama:test", {}, 120,
    )
    assert files[0][2] == source
    assert errors and timings[0]["source_rejections"]


def test_codec_lane_skips_preserved_data_model_module(tmp_path) -> None:
    path = tmp_path / "models.py"
    source = "class Envelope:\n    pass\n"

    def query(*_args, **_kwargs):
        raise AssertionError("data model must not receive codec generation")

    plan = {"chunks": [{"path": str(path), "kind": "module", "requirements": [
        {"text": "Preserve the Envelope data model."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Implement encode and decode for canonical JSON with sorted keys and compact separators; reject unknown or missing keys exactly.",
        query, "ollama:test", {}, 120,
    )
    assert files[0][2] == source
    assert not timings and not errors


def test_syntax_rejection_gets_one_bounded_correction(tmp_path) -> None:
    path = tmp_path / "selection.py"
    source = "def collect(rows):\n    return tuple(rows)\n"
    repaired = "def collect(rows):\n    if rows is None:\n        raise ValueError('rows')\n    return tuple(rows)\n"
    responses = iter((
        json.dumps({"source": "def collect(rows)\n    return tuple(rows)"}),
        json.dumps({"source": repaired}),
    ))
    stages = []

    def query(stage, **_kwargs):
        stages.append(stage)
        return next(responses), {"elapsed_ms": 1, "stage": stage.key}

    plan = {"chunks": [{"path": str(path), "kind": "function", "requirements": [
        {"text": "Deduplicate mapping records in input order."},
        {"text": "Reject invalid records and unsafe paths; return a tuple."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Consume mapping records in input order, deduplicate them, reject invalid unsafe paths, and return a tuple of exact dicts.",
        query, "ollama:test", {}, 120,
    )
    assert files[0][2].startswith("def collect")
    assert [stage.key for stage in stages] == [
        "structural_module_generation", "structural_module_syntax_repair"
    ]
    assert len(timings) == 2 and not errors


def test_bare_backslash_literal_transport_is_unambiguously_repaired() -> None:
    import ast
    broken = "if value in ('/', " + "'" + "\\" + "'" + "):\n    pass\n"
    repaired = _repair_bare_backslash_literals(broken)
    ast.parse(repaired)
    assert r"'\\'" in repaired


def test_structural_findings_use_atomic_literal_edits(tmp_path) -> None:
    path = tmp_path / "plan.py"
    source = "def build(rows, destination):\n    return tuple(rows)\n"
    weak = (
        "import re\n"
        "def build(rows, destination):\n"
        "    if not re.match(r'^/Game(/[^/.]+)*$', destination): raise ValueError\n"
        "    seen = set(); out = []\n"
        "    for stem in rows:\n"
        "        if stem.lower() not in seen:\n"
        "            seen.add(stem.lower()); out.append(stem)\n"
        "    return tuple(out)\n"
    )
    fixed_pattern = r"^/Game(?:/[A-Za-z_][A-Za-z0-9_]*)*$"
    calls = []

    def query(stage, **_kwargs):
        calls.append(stage.key)
        if stage.key == "structural_module_generation":
            return json.dumps({"source": weak}), {"elapsed_ms": 1}
        return json.dumps({"edits": [
            {"old": r"^/Game(/[^/.]+)*$", "new": fixed_pattern},
            {
                "old": "if stem.lower() not in seen:\n            seen.add(stem.lower())\n            out.append(stem)",
                "new": "if stem.lower() in seen:\n            raise ValueError('duplicate')\n        seen.add(stem.lower())\n        out.append(stem)",
            },
        ]}), {"elapsed_ms": 1}

    plan = {"chunks": [{"path": str(path), "kind": "function", "owner": "build", "requirements": [
        {"text": "Reject duplicate stems ignoring case with ValueError."},
        {"text": "Destination segments match [A-Za-z_][A-Za-z0-9_]*."},
        {"text": "Return mappings in input order as a tuple."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Consume mapping paths in input order, reject invalid unsafe paths and duplicate stems, and return a tuple of exact dicts.",
        query, "ollama:test", {}, 120,
    )
    assert fixed_pattern in files[0][2]
    assert "raise ValueError('duplicate')" in files[0][2]
    assert calls == ["structural_module_generation", "structural_module_focused_edit"]
    assert any(row["stage"] == "structural_module_focused_edit" for row in timings)
    assert not errors


def test_rejected_atomic_edit_retries_from_untouched_candidate(tmp_path) -> None:
    path = tmp_path / "plan.py"
    source = "def build(rows, destination):\n    return tuple(rows)\n"
    weak = (
        "import re\n"
        "def build(rows, destination):\n"
        "    if not re.match(r'^/Game(/[^/.]+)*$', destination): raise ValueError\n"
        "    seen = set(); out = []\n"
        "    for stem in rows:\n"
        "        if stem.lower() not in seen:\n"
        "            seen.add(stem.lower()); out.append(stem)\n"
        "    return tuple(out)\n"
    )
    fixed_pattern = r"^/Game(?:/[A-Za-z_][A-Za-z0-9_]*)*$"
    stages = []

    def query(stage, **_kwargs):
        stages.append(stage.key)
        if stage.key == "structural_module_generation":
            return json.dumps({"source": weak}), {"elapsed_ms": 1}
        if len(stages) == 2:
            return json.dumps({"edits": [{
                "old": r"^/Game(/[^/.]+)*$", "new": r"^/Game.*$"
            }]}), {"elapsed_ms": 1}
        payload = json.loads(stage.user_prompt)
        assert r"^/Game(/[^/.]+)*$" in payload["source_under_repair"]
        assert r"^/Game.*$" not in payload["source_under_repair"]
        return json.dumps({"edits": [
            {"old": r"^/Game(/[^/.]+)*$", "new": fixed_pattern},
            {
                "old": "if stem.lower() not in seen:\n            seen.add(stem.lower())\n            out.append(stem)",
                "new": "if stem.lower() in seen:\n            raise ValueError('duplicate')\n        seen.add(stem.lower())\n        out.append(stem)",
            },
        ]}), {"elapsed_ms": 1}

    plan = {"chunks": [{"path": str(path), "kind": "function", "owner": "build", "requirements": [
        {"text": "Reject duplicate stems ignoring case with ValueError."},
        {"text": "Destination segments match [A-Za-z_][A-Za-z0-9_]*."},
        {"text": "Return mappings in input order as a tuple."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Consume mapping paths in input order, reject invalid unsafe paths and duplicate stems, and return a tuple of exact dicts.",
        query, "ollama:test", {}, 120,
    )
    assert fixed_pattern in files[0][2]
    assert r"^/Game.*$" not in files[0][2]
    assert "raise ValueError('duplicate')" in files[0][2]
    assert stages == [
        "structural_module_generation",
        "structural_module_focused_edit",
        "structural_module_focused_edit",
    ]
    assert any(row["stage"] == "structural_module_focused_edit_retry" for row in timings)
    assert not errors


def test_first_pass_does_not_spend_second_model_call_on_rejected_edit(tmp_path) -> None:
    path = tmp_path / "plan.py"
    source = "def build(rows, destination):\n    return tuple(rows)\n"
    weak = (
        "import re\n"
        "def build(rows, destination):\n"
        "    if not re.match(r'^/Game(/[^/.]+)*$', destination): raise ValueError\n"
        "    seen = set(); out = []\n"
        "    for stem in rows:\n"
        "        if stem.lower() not in seen:\n"
        "            seen.add(stem.lower()); out.append(stem)\n"
        "    return tuple(out)\n"
    )
    stages = []

    def query(stage, **_kwargs):
        stages.append(stage.key)
        if stage.key == "structural_module_generation":
            return json.dumps({"source": weak}), {"elapsed_ms": 1}
        return json.dumps({"edits": [{
            "old": r"^/Game(/[^/.]+)*$", "new": r"^/Game.*$"
        }]}), {"elapsed_ms": 1}

    plan = {"chunks": [{"path": str(path), "kind": "function", "owner": "build", "requirements": [
        {"text": "Reject duplicate stems ignoring case with ValueError."},
        {"text": "Destination segments match [A-Za-z_][A-Za-z0-9_]*."},
        {"text": "Return mappings in input order as a tuple."},
    ]}]}
    files, timings, errors = generate_structural_modules(
        [(str(path), source, source)], plan,
        "Consume mapping paths in input order, reject invalid unsafe paths and duplicate stems, and return a tuple of exact dicts.",
        query, "ollama:test", {"project_edit_first_pass": True}, 120,
    )
    assert r"^/Game(/[^/.]+)*$" in files[0][2]
    assert r"^/Game.*$" not in files[0][2]
    assert stages == [
        "structural_module_generation",
        "structural_module_focused_edit",
    ]
    assert not any(row["stage"] == "structural_module_focused_edit_retry" for row in timings)
    assert not errors


def test_first_pass_multi_file_existing_owners_use_focused_repairs(tmp_path) -> None:
    dependency_path = tmp_path / "dependencies.py"
    publish_path = tmp_path / "publish.py"
    dependency_source = "def dependency_order(graph, roots):\n    return tuple(roots)\n"
    publish_source = (
        "from dependencies import dependency_order\n\n"
        "def build_bundle(graph, roots):\n    return list(roots)\n"
    )

    def query(*_args, **_kwargs):
        raise AssertionError("verified existing owners must use focused repair")

    plan = {"chunks": [
        {"path": str(dependency_path), "kind": "module", "owner": "<module>",
         "requirements": [{"text": "Modify only this requested module."}]},
        {"path": str(dependency_path), "kind": "function", "owner": "dependency_order",
         "existing_declaration": True, "resolution": ["deterministic structural ownership"],
         "requirements": [{"text": "Traverse dependencies before owners."}]},
        {"path": str(publish_path), "kind": "module", "owner": "<module>",
         "requirements": [{"text": "Preserve public names."}]},
        {"path": str(publish_path), "kind": "function", "owner": "build_bundle",
         "existing_declaration": True, "resolution": ["deterministic structural ownership"],
         "requirements": [{"text": "Call dependency_order before filtering."}]},
    ]}
    files, timings, errors = generate_structural_modules(
        [
            (str(dependency_path), dependency_source, dependency_source),
            (str(publish_path), publish_source, publish_source),
        ],
        plan,
        "Implement reachable dependency order with cycle detection and shared helper delegation.",
        query, "ollama:test", {"project_edit_first_pass": True}, 120,
    )
    assert [row[2] for row in files] == [dependency_source, publish_source]
    assert not timings and not errors
