"""Exercise real in-project collection files, including stale and interrupted publication."""

import json

import pytest

from tech_connector.game_engine.assets import collection_state as state
from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation


@pytest.fixture
def project(tmp_path, monkeypatch):
    from tech_connector.models import constants
    monkeypatch.setattr(constants, "HISTORY_DIR", tmp_path)
    return open_editor_api(str(tmp_path / "project"))


def execute(project, operation, params):
    return execute_native_editor_operation(str(project.project_root), project.database,
                                           "native." + operation, params)


def test_native_collection_creation_update_and_removal(project):
    root = project.project_root
    asset = project.create_gameplay_class("Robot").asset_id
    params = {"name": "Cast", "asset_ids": [asset, asset]}
    original = state.read(root, params)
    assert original == {"exists": False, "sha256": "",
                        "document": {"schema": state.CONTENT_BROWSER_STATE_SCHEMA, "collections": []}}
    assert not project.content_browser.state_path.exists()
    target = state.expected(original, params, "editor." + state.SAVE)
    assert not original["document"]["collections"]
    with state.guard(root, original["sha256"]):
        result = execute(project, state.SAVE, params)
    assert result["verified"] and result["effect_inspection"]["passed"]
    assert state.read(root, params) == target
    assert project.content_browser.collection_asset_ids("Cast") == (asset,)
    project.content_browser.save_collection("Unrelated", asset_ids=[asset])
    path = project.content_browser.state_path
    document = json.loads(path.read_bytes())
    document["columns"] = ["asset_id", "status"]
    document["collections"][0]["color"] = "#552244"
    path.write_text(json.dumps(document), encoding="utf-8")
    update = {"name": "CAST", "query": " type:character ", "kind": "dynamic"}
    original = state.read(root, update)
    target = state.expected(original, update, state.SAVE)
    execute(project, state.SAVE, update)
    current = state.read(root, update)
    assert current == target
    assert current["document"]["collections"][0] == {
        "name": "CAST", "kind": "dynamic", "query": "type:character", "asset_ids": [], "color": "#552244"}
    assert current["document"]["columns"] == document["columns"]
    remove = {"name": "cast"}
    target = state.expected(current, remove, "editor." + state.DELETE)
    result = execute(project, state.DELETE, remove)
    assert result["verified"] and state.read(root, remove) == target
    assert target["document"]["collections"] == [document["collections"][1]]


def test_no_receipt_can_prove_unwritten_collection(project, monkeypatch):
    from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
    monkeypatch.setattr(TCEditorAPI, state.SAVE, lambda self, **params: {"verified": True})
    with pytest.raises(ValueError, match="protected document"):
        execute(project, state.SAVE, {"name": "Characters"})
    assert not project.content_browser.state_path.exists()


def test_guard_matches_absence_and_version(project):
    root = project.project_root
    project.content_browser.save_collection("One")
    baseline = state.read(root, {})
    project.content_browser.save_collection("Two")
    current = state.read(root, {})
    for digest in ("", baseline["sha256"]):
        with state.guard(root, digest):
            with pytest.raises(ValueError, match="after review"):
                execute(project, state.DELETE, {"name": "One"})
            with pytest.raises(ValueError, match="after review"):
                project.content_browser.save_collection("Three")
        assert state.read(root, {}) == current


def test_edit_after_read_is_preserved(project, monkeypatch):
    from tech_connector.services.project_edit import publication
    browser = project.content_browser
    browser.save_collection("Original")
    write = publication.write_reviewed_file
    concurrent = browser.state_path.read_bytes().replace(b"Original", b"Different")

    def edit_first(path, before, after):
        path.write_bytes(concurrent)
        write(path, before, after)

    monkeypatch.setattr(publication, "write_reviewed_file", edit_first)
    with pytest.raises((OSError, RuntimeError, ValueError)):
        browser.delete_collection("Original")
    assert browser.state_path.read_bytes() == concurrent


@pytest.mark.parametrize("data", [b"", b"broken", b"{}", b'{"collections":[],"collections":[]}',
    json.dumps({"schema": state.CONTENT_BROWSER_STATE_SCHEMA,
                "collections": [{"name": "One"}, {"name": "one"}]}).encode()])
def test_unreadable_or_ambiguous_collections_are_never_replaced(project, data):
    path = project.content_browser.state_path
    path.write_bytes(data)
    with pytest.raises(ValueError):
        project.content_browser.save_collection("New")
    assert path.read_bytes() == data


def test_unregistered_member_cannot_drop_previous_members(project):
    browser = project.content_browser
    asset = project.create_gameplay_class("Robot").asset_id
    browser.save_collection("Cast", asset_ids=[asset])
    with pytest.raises(ValueError, match="Unknown collection members"):
        browser.save_collection("Cast", asset_ids=["missing"])
    assert browser.collection_asset_ids("Cast") == (asset,)


def test_add_remove_preserve_static_members(project):
    browser = project.content_browser
    first = project.create_gameplay_class("Robot").asset_id
    second = project.create_gameplay_class("Crane").asset_id
    browser.add_to_collection("Cast", [first])
    browser.add_to_collection("Cast", [second])
    assert browser.collection_asset_ids("Cast") == (first, second)
    browser.remove_from_collection("Cast", [first])
    assert browser.collection_asset_ids("Cast") == (second,)


def test_content_browser_can_import_first_and_editor_instance_api_is_preserved(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    # An editor-first import masks a package lazy-export cycle. Start from
    # a fresh interpreter outside the checkout and use the public signatures.
    source = """
import inspect
import sys
sys.path.insert(0, sys.argv[1])
from tech_connector.game_engine.assets.content_browser_lifecycle_service import ContentBrowserLifecycleService
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.services.engine_editor_operation_service import _DETACHED_CATALOGS
for name in _DETACHED_CATALOGS:
    method = getattr(TCEditorAPI, name)
    assert tuple(inspect.signature(method).parameters)[0] == "self", name
assert tuple(inspect.signature(ContentBrowserLifecycleService._write_collections).parameters) == ("self", "collections")
assert tuple(inspect.signature(TCEditorAPI.gameplay_graph_operation_catalog).parameters) == ("self", "query")
assert tuple(inspect.signature(TCEditorAPI.describe_gameplay_graph_operation).parameters) == ("self", "operation")
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", source, str(Path(__file__).resolve().parents[2])],
                            cwd=tmp_path, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
