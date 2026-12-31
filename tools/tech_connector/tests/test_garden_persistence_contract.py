"""Offline Garden scene and project settings read/write boundaries."""

import json
import zipfile

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.gameplay_foundation_service import GameplayFoundationService
from tech_connector.game_engine.scene.federated_scene_service import (
    FEDERATED_SCENE_SCHEMA,
    FederatedSceneDocument,
    load_federated_scene,
    save_federated_scene,
)


def test_legacy_scene_open_is_stable_and_roundtrip_preserves_extensions(tmp_path):
    source = tmp_path / "old.tcscene"
    manifest = {
        "schema": FEDERATED_SCENE_SCHEMA,
        "extension": {"flags": [1, 2]},
        "sources": [{"session_state": {"camera": {"lens_data": 35}, "custom": "retained"}}],
        "rig_graph": {"nodes": [{"id": "root"}], "rig_plugin": [42]},
        "metadata": {"runtime_world": {"entities": [{"name": "legacy"}]}},
    }
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
    original = source.read_bytes(), source.stat().st_mtime_ns
    first, _ = load_federated_scene(source)
    second, _ = load_federated_scene(source)
    assert first.scene_id == second.scene_id
    assert original == (source.read_bytes(), source.stat().st_mtime_ns)
    saved, _ = load_federated_scene(save_federated_scene(tmp_path / "copy.tcscene", first))
    assert saved.scene_id == first.scene_id
    assert saved.to_dict()["extension"] == manifest["extension"]
    assert saved.rig_graph.to_dict()["rig_plugin"] == [42]
    state = saved.sources[0]["session_state"]
    assert state["camera"]["lens_data"] == 35 and state["custom"] == "retained"


@pytest.mark.parametrize("overrides, reason", [
    ({"schema": "tech_connector.federated_scene.v9"}, "schema"),
    ({"scene_id": " "}, "scene_id"),
    ({"rig_graph": {"schema": "tech_connector.editable_rig_graph.v2"}}, "schema"),
    ({"rig_graph": {"joints": [{"id": "a"}, {"id": "a"}]}}, "Duplicate"),
    ({"rig_graph": {"nodes": [{}]}}, "invalid id"),
    ({"sources": [{"source_id": "a"}, {"source_id": "a"}]}, "Duplicate"),
    ({"sources": [{"session_state": {"schema": "tech_connector.dcc_session_state.v2"}}]}, "schema"),
])
def test_incompatible_manifest_is_rejected_without_silent_repair(tmp_path, overrides, reason):
    path = tmp_path / "incoming.tcscene"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"schema": FEDERATED_SCENE_SCHEMA, **overrides}))
    original = path.read_bytes()
    with pytest.raises(ValueError, match=reason):
        load_federated_scene(path)
    assert path.read_bytes() == original


@pytest.mark.parametrize("entities, reason", [
    ([{"entity_id": "a"}, {"entity_id": "a"}], "Duplicate"),
    ([{"entity_id": "a", "parent_entity_id": "b"}], "missing actor parent"),
    ([{"entity_id": "a", "parent_entity_id": "b"}, {"entity_id": "b", "parent_entity_id": "a"}], "cyclic"),
])
def test_bad_entity_links_leave_existing_archive_intact(tmp_path, entities, reason):
    document = FederatedSceneDocument()
    path = save_federated_scene(tmp_path / "level.tcscene", document)
    original = path.read_bytes()
    document.metadata["runtime_world"] = {"entities": entities}
    with pytest.raises(ValueError, match=reason):
        save_federated_scene(path, document)
    assert path.read_bytes() == original


def test_save_preflights_rig_identity_references_and_blob_aliases(tmp_path):
    target = tmp_path / "new" / "level.tcscene"
    scene = FederatedSceneDocument()
    scene.rig_graph.nodes["a"] = {"id": "wrong"}
    with pytest.raises(ValueError, match="key"):
        save_federated_scene(target, scene)
    scene.rig_graph.nodes["a"] = {"id": "a", "dag_parent_id": "missing"}
    with pytest.raises(ValueError, match="missing DAG parent"):
        save_federated_scene(target, scene)
    scene.rig_graph.nodes.clear()
    with pytest.raises(ValueError, match="Duplicate scene blob"):
        save_federated_scene(target, scene, blobs={"path/file": b"1", "path\\file": b"2"})
    scene.sources = [{"reload_policy": "embedded", "snapshot_blob": "source.json"}]
    with pytest.raises(ValueError, match="Missing embedded scene snapshot"):
        save_federated_scene(target, scene)
    assert not target.parent.exists()
    save_federated_scene(target, scene, blobs={"source.json": b"{}"})
    assert load_federated_scene(target)[1]["source.json"] == b"{}"


@pytest.fixture
def settings(tmp_path):
    return GameplayFoundationService(tmp_path, AssetDatabase(tmp_path / "database.sqlite3"))


def test_broken_links_never_publish_defaults_or_replace_an_existing_settings_asset(settings):
    with pytest.raises(ValueError, match="loading_level_asset_id"):
        settings.create_project_settings(properties={"startup": {"loading_level_asset_id": "unknown"}})
    assert not settings.database.list_assets()
    level = settings.operations.create_asset("tc.level", "Demo")
    item = settings.create_project_settings(properties={"startup": {"default_level_asset_id": level.asset_id}})
    path = settings.database.asset(item.asset_id).source_path
    original = path.read_bytes()
    with pytest.raises(ValueError, match="input_map_asset_id"):
        settings.update(item.asset_id, {"gameplay": {"input_map_asset_id": level.asset_id}})
    with pytest.raises(ValueError, match="version"):
        settings.update(item.asset_id, {"version": 2})
    with pytest.raises(ValueError, match="game_instance_asset_id"):
        settings.update(item.asset_id, {"gameplay": {"game_instance_asset_id": []}})
    assert settings.database.dependencies(item.asset_id) == (level.asset_id,)
    assert path.read_bytes() == original


@pytest.mark.parametrize("overrides", [
    {"schema": "tech_connector.asset.project_settings.v2"},
    {"type_id": "tc.other"},
    {"asset_id": "different"},
    {"properties": {"version": 20}},
])
def test_settings_cannot_rewrite_a_mismatched_or_newer_document(settings, overrides):
    item = settings.create_project_settings()
    path = settings.database.asset(item.asset_id).source_path
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, **overrides}), encoding="utf-8")
    original = path.read_bytes()
    with pytest.raises(ValueError):
        settings.properties(item.asset_id)
    with pytest.raises(ValueError):
        settings.update(item.asset_id, {}, replace=True)
    assert path.read_bytes() == original


def test_settings_preserve_nested_extensions_and_accept_unversioned_legacy_assets(settings):
    item = settings.create_project_settings()
    path = settings.database.asset(item.asset_id).source_path
    legacy = {"vendor": "abc", "properties": {"rendering": {"extensions": {"lens": 35}}}}
    path.write_text(json.dumps(legacy), encoding="utf-8")
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    assert settings.properties(item.asset_id)["rendering"]["extensions"]["lens"] == 35
    assert before == (path.read_bytes(), path.stat().st_mtime_ns)
    settings.update(item.asset_id, {"rendering": {"hdr": False}, "project": {"version": "2.1"}})
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["vendor"] == "abc"
    assert saved["properties"]["rendering"]["extensions"]["lens"] == 35
    assert saved["properties"]["project"]["version"] == "2.1"
