import ast
from pathlib import Path

from tech_connector.services.implementation_plan_quality_part_04 import (
    _explicit_boundary_contract_gaps,
)
from tech_connector.services.project_edit_workflow_part_04 import (
    _repair_explicit_boundary_contracts,
)


def _plan(path: str) -> dict:
    return {"chunks": [{
        "kind": "function",
        "owner": "build",
        "path": path,
        "requirements": [
            {"text": "Reject duplicate stems ignoring case with ValueError."},
            {"text": "Every virtual path segment must match [A-Za-z_][A-Za-z0-9_]*."},
            {"text": "Add useful type hints."},
        ],
    }]}


def test_safe_segment_and_duplicate_rejection_probes(tmp_path) -> None:
    path = str((tmp_path / "owner.py").resolve())
    weak = ast.parse(
        "def build(rows):\n"
        "    seen = set()\n"
        "    out = []\n"
        "    for stem in rows:\n"
        "        if stem.lower() not in seen:\n"
        "            seen.add(stem.lower()); out.append(stem)\n"
        "    return tuple(out)\n"
    )
    gaps = _explicit_boundary_contract_gaps(_plan(path), {path: weak})
    assert any("full-string ASCII" in gap for gap in gaps)
    assert any("silently skips" in gap for gap in gaps)
    assert any("concrete type hints" in gap for gap in gaps)

    strong = ast.parse(
        "import re\n"
        "def build(rows: object) -> tuple[object, ...]:\n"
        "    seen = set()\n"
        "    out = []\n"
        "    for stem in rows:\n"
        "        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', stem): raise ValueError\n"
        "        key = stem.lower()\n"
        "        if key in seen: raise ValueError\n"
        "        seen.add(key); out.append(stem)\n"
        "    return tuple(out)\n"
    )
    assert not _explicit_boundary_contract_gaps(_plan(path), {path: strong})


def test_deduplication_policy_is_not_rewritten_as_duplicate_rejection(tmp_path) -> None:
    path = str((tmp_path / "owner.py").resolve())
    plan = {"chunks": [{
        "kind": "function",
        "owner": "build",
        "path": path,
        "requirements": [
            {"text": "Reject invalid records and unsafe names with ValueError."},
            {"text": "Deduplicate names case-insensitively, retaining first spelling."},
            {"text": "Names match [A-Za-z_][A-Za-z0-9_]*."},
        ],
    }]}
    source = ast.parse(
        "import re\n"
        "def build(rows):\n"
        "    seen = set(); out = []\n"
        "    for name in rows:\n"
        "        if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name): raise ValueError\n"
        "        if name.casefold() not in seen:\n"
        "            seen.add(name.casefold()); out.append(name)\n"
        "    return tuple(out)\n"
    )
    gaps = _explicit_boundary_contract_gaps(plan, {path: source})
    assert not any("silently skips or filters" in gap for gap in gaps)


def test_string_discriminator_rejection_is_split_from_filtering(tmp_path) -> None:
    path = str((tmp_path / "owner.py").resolve())
    plan = {"chunks": [{
        "kind": "function",
        "owner": "build",
        "path": path,
        "requirements": [
            {"text": "Require type to be a string."},
            {"text": "Return selected MESH records only."},
        ],
    }]}
    source = (
        "def build(rows):\n"
        "    out = []\n"
        "    for row in rows:\n"
        "        kind = row['type']\n"
        "        if not isinstance(kind, str) or kind != 'MESH':\n"
        "            continue\n"
        "        out.append(row)\n"
        "    return tuple(out)\n"
    )
    gaps = _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})
    assert any("required string discriminator" in gap for gap in gaps)
    files, notes = _repair_explicit_boundary_contracts(
        [(path, source, source)], gaps,
    )
    namespace = {}
    exec(files[0][2], namespace)
    assert namespace["build"]([{"type": "LIGHT"}]) == ()
    try:
        namespace["build"]([{"type": 4}])
    except ValueError:
        pass
    else:
        raise AssertionError("non-string discriminator was silently filtered")
    assert notes


def test_canonical_json_payload_is_not_double_serialized(tmp_path) -> None:
    path = str((tmp_path / "codec.py").resolve())
    source = (
        "import json\n"
        "def encode(envelope):\n"
        "    payload = json.dumps(envelope.payload)\n"
        "    row = {'version': envelope.version, 'kind': envelope.kind, "
        "'payload': payload}\n"
        "    return json.dumps(row, sort_keys=True, "
        "separators=(',', ':')).encode()\n"
    )
    error = (
        f"{path}:encode: approved canonical JSON bytes require json.dumps "
        "with sort_keys=True and compact separators=(',', ':')."
    )
    files, notes = _repair_explicit_boundary_contracts(
        [(path, source, source)], [error],
    )
    namespace = {}
    exec(files[0][2], namespace)
    envelope = type("Envelope", (), {
        "version": 1, "kind": "event", "payload": {"ok": False},
    })()
    assert files[0][2]
    assert namespace["encode"](envelope) == (
        b'{"kind":"event","payload":{"ok":false},"version":1}'
    )
    assert ".encode('utf-8')" in files[0][2]
    assert notes


def test_combined_record_validation_rejects_instead_of_skips(tmp_path) -> None:
    path = str((tmp_path / "handoff.py").resolve())
    plan = {"chunks": [{
        "kind": "function",
        "owner": "build",
        "path": path,
        "requirements": [{"text": "Reject invalid records with ValueError."}],
    }]}
    source = (
        "def build(rows):\n"
        "    def is_valid_name(value): return isinstance(value, str)\n"
        "    def is_valid_kind(value): return value == 'mesh'\n"
        "    result = []\n"
        "    for row in rows:\n"
        "        if is_valid_name(row['name']) and is_valid_kind(row['kind']):\n"
        "            result.append(row['name'])\n"
        "    return tuple(result)\n"
    )
    gaps = _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})
    assert any("invalid record predicate silently skips" in gap for gap in gaps)
    files, notes = _repair_explicit_boundary_contracts(
        [(path, source, source)], gaps,
    )
    namespace = {}
    exec(files[0][2], namespace)
    assert namespace["build"]([{"name": "A", "kind": "mesh"}]) == ("A",)
    try:
        namespace["build"]([{"name": "A", "kind": "light"}])
    except ValueError:
        pass
    else:
        raise AssertionError("invalid record was silently skipped")
    assert notes


def test_decoded_json_is_object_before_keys_are_read(tmp_path) -> None:
    path = str((tmp_path / "codec.py").resolve())
    plan = {"chunks": [{
        "kind": "function",
        "owner": "decode",
        "path": path,
        "requirements": [{
            "text": "The JSON object has exactly version, kind, and payload keys."
        }],
    }]}
    source = (
        "import json\n"
        "def decode(data):\n"
        "    try:\n"
        "        parsed = json.loads(data)\n"
        "    except json.JSONDecodeError as exc:\n"
        "        raise ValueError from exc\n"
        "    if set(parsed.keys()) != {'version', 'kind', 'payload'}:\n"
        "        raise ValueError\n"
        "    return parsed\n"
    )
    gaps = _explicit_boundary_contract_gaps(plan, {path: ast.parse(source)})
    assert any("calls .keys() before proving" in gap for gap in gaps)
    files, notes = _repair_explicit_boundary_contracts(
        [(path, source, source)], gaps,
    )
    namespace = {}
    exec(files[0][2], namespace)
    try:
        namespace["decode"]("[]")
    except ValueError:
        pass
    else:
        raise AssertionError("non-object JSON reached .keys()")
    assert notes


def test_virtual_game_root_and_parameter_validation_probes(tmp_path) -> None:
    path = str((tmp_path / "owner.py").resolve())
    plan = {"chunks": [{
        "kind": "function",
        "owner": "build",
        "path": path,
        "requirements": [
            {"text": "destination must be /Game or /Game/... safe segments; allow one trailing slash."},
        ],
    }]}
    broken = ast.parse(
        "def build(rows, destination):\n"
        "    parts = destination.rstrip('/').split('/')\n"
        "    if parts[0] != 'Game': raise ValueError\n"
        "    return destination\n"
    )
    gaps = _explicit_boundary_contract_gaps(plan, {path: broken})
    assert any("leading empty component" in gap for gap in gaps)

    missing = ast.parse(
        "def build(rows, destination):\n"
        "    return destination + '/Asset'\n"
    )
    gaps = _explicit_boundary_contract_gaps(plan, {path: missing})
    assert any("validated as raw" in gap for gap in gaps)


def test_virtual_path_boundary_repair_normalizes_nested_helper(tmp_path) -> None:
    path = str((tmp_path / "owner.py").resolve())
    source = (
        "def build(rows, destination):\n"
        "    def normalize(dest):\n"
        "        parts = dest.strip('/').split('/')\n"
        "        if parts[0].lower() != 'game': raise ValueError\n"
        "        return '/'.join(parts)\n"
        "    return normalize(destination) + '/Asset'\n"
    )
    files, notes = _repair_explicit_boundary_contracts(
        [(path, source, source)],
        [f"{path}:build: virtual asset path parameter `destination` must be validated as raw `/Game` slash-delimited text before it is joined into output paths."],
    )
    namespace = {}
    exec(files[0][2], namespace)
    assert namespace["build"]([], "/Game") == "/Game/Asset"
    assert namespace["build"]([], "/Game/Safe/") == "/Game/Safe/Asset"
    for invalid in ("/game", "/NotGame", "/Game/Bad-Name", "/Game//Bad", 4):
        try:
            namespace["build"]([], invalid)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted unsafe virtual path: {invalid!r}")
    assert notes


def test_projection_boundary_repair_rejects_duplicates_and_preserves_path(tmp_path) -> None:
    path = str((tmp_path / "owner.py").resolve())
    source = (
        "from pathlib import Path\n"
        "def build(rows, unreal_folder):\n"
        "    def validate(record):\n"
        "        fbx_path = Path(record['fbx_path'])\n"
        "        return {'source_file': str(fbx_path), 'unreal_path': f'{unreal_folder}/{fbx_path.stem}'}\n"
        "    seen = set(); out = []\n"
        "    for record in rows:\n"
        "        item = validate(record)\n"
        "        stem = Path(item['source_file']).stem.lower()\n"
        "        if stem not in seen:\n"
        "            seen.add(stem); out.append(item)\n"
        "    return tuple(out)\n"
    )
    errors = [
        f"{path}:build: virtual asset path parameter `unreal_folder` must be validated as raw `/Game` slash-delimited text before it is joined into output paths.",
        f"{path}:build: approved duplicate identities must raise; the seen-set branch silently skips or filters a duplicate instead of rejecting it.",
        f"{path}:build: preserve the original `fbx_path` for str(original) output; normalize a separate Path variable.",
    ]
    files, notes = _repair_explicit_boundary_contracts(
        [(path, source, source)], errors,
    )
    namespace = {}
    exec(files[0][2], namespace)
    result = namespace["build"](
        [{"fbx_path": "Folder/Asset.fbx"}], "/Game/Imports/"
    )
    assert result == ({
        "source_file": "Folder/Asset.fbx",
        "unreal_path": "/Game/Imports/Asset",
    },)
    try:
        namespace["build"](
            [{"fbx_path": "A/Asset.fbx"}, {"fbx_path": "B/asset.fbx"}],
            "/Game",
        )
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate stem was filtered instead of rejected")
    assert len(notes) == 3
