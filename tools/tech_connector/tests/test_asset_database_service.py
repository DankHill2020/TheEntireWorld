from __future__ import annotations

import threading

import pytest

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase, AssetWatchService


def test_asset_database_invalidates_dependency_closed_derived_data(tmp_path) -> None:
    texture_path = tmp_path / "base_color.bin"
    material_path = tmp_path / "hero.material"
    scene_path = tmp_path / "shot.tcscene"
    texture_path.write_bytes(b"texture-v1")
    material_path.write_text("material-v1", encoding="utf-8")
    scene_path.write_text("scene-v1", encoding="utf-8")

    database = AssetDatabase(tmp_path / "assets.sqlite3", tmp_path / "ddc")
    texture = database.register_asset(texture_path, "texture")
    material = database.register_asset(material_path, "material", dependencies=[texture.asset_id])
    scene = database.register_asset(scene_path, "scene", dependencies=[material.asset_id])

    material_cache = database.store_derived(material.asset_id, "compiled", b"material-cache")
    scene_cache = database.store_derived(scene.asset_id, "runtime", b"scene-cache")
    assert material_cache.path.is_file()
    assert scene_cache.path.is_file()
    assert database.dependency_closure([scene.asset_id]) == tuple(
        sorted((scene.asset_id, material.asset_id, texture.asset_id))
    )

    texture_path.write_bytes(b"texture-v2")
    changes = database.scan_changes()

    assert len(changes) == 1
    assert changes[0].asset_id == texture.asset_id
    assert changes[0].affected_assets == tuple(sorted((texture.asset_id, material.asset_id, scene.asset_id)))
    assert database.derived(material.asset_id, "compiled") is None
    assert database.derived(scene.asset_id, "runtime") is None
    assert database.asset(texture.asset_id).revision == 2


def test_asset_database_rejects_dependency_cycles(tmp_path) -> None:
    first_path = tmp_path / "first.asset"
    second_path = tmp_path / "second.asset"
    first_path.write_text("first", encoding="utf-8")
    second_path.write_text("second", encoding="utf-8")
    database = AssetDatabase(tmp_path / "assets.sqlite3")
    first = database.register_asset(first_path, "data")
    second = database.register_asset(second_path, "data", dependencies=[first.asset_id])

    with pytest.raises(ValueError, match="cycle"):
        database.set_dependencies(first.asset_id, [second.asset_id])

    assert database.dependencies(first.asset_id) == ()
    assert database.dependencies(second.asset_id) == (first.asset_id,)


def test_asset_watch_service_emits_changes_off_thread(tmp_path) -> None:
    source_path = tmp_path / "watched.asset"
    source_path.write_text("before", encoding="utf-8")
    database = AssetDatabase(tmp_path / "assets.sqlite3")
    asset = database.register_asset(source_path, "data")
    received = []
    ready = threading.Event()

    def capture(changes) -> None:
        received.extend(changes)
        ready.set()

    watcher = AssetWatchService(database, capture, interval_seconds=0.05)
    watcher.start()
    try:
        source_path.write_text("after-with-different-size", encoding="utf-8")
        assert ready.wait(2.0)
    finally:
        watcher.stop()

    assert not watcher.running
    assert received[0].asset_id == asset.asset_id
    assert received[0].kind == "changed"


def test_prompt_context_finds_assets_beyond_first_page_and_keeps_dependencies(tmp_path) -> None:
    from tech_connector.services.prompt.context_candidates import gather_prompt_context_candidates
    from unittest.mock import patch

    database = AssetDatabase(tmp_path / ".tech_connector" / "assets.sqlite3")
    def asset(name, key, dependencies=()):
        source = tmp_path / (name + ".bin")
        source.write_bytes(b"item")
        return database.register_asset(source, "material", asset_id="tc.asset." + key, dependencies=dependencies)

    for index in range(130):
        asset("Unrelated" + str(index), "a" + str(index))
    texture = asset("Sandstone", "y_dependency")
    material = asset("Dawn Light", "z_material", [texture.asset_id])
    first = database.read_context_batch(database.database_path)
    assert len(first["records"]) == 128
    assert material.asset_id not in {record["key"] for record in first["records"]}
    prompt = "Create a new material named Horizon using Dawn Light in Garden."
    scoped = database.read_prompt_context(database.database_path, prompt, named_only=True)
    expected = [material.asset_id, texture.asset_id]
    assert [record["key"] for record in scoped["records"]] == expected
    assert scoped["complete"] is False
    assert scoped["catalog_revision"] == first["catalog_revision"]
    assert not database.read_prompt_context(
        database.database_path, "Edit Dawn Lighthouse", named_only=True
    )["records"]
    by_id = database.read_prompt_context(database.database_path, "inspect tc.asset.z_material")
    assert [row["key"] for row in by_id["records"][:2]] == expected
    assert len(by_id["records"]) == 128
    with patch("tech_connector.services.prompt.context_candidates._needs_dcc_contracts", return_value=True):
        candidates, _ = gather_prompt_context_candidates(
            prompt, {"host": "tech_connector"}, {"project_root": str(tmp_path)}
        )
    packet = next(item["value"] for item in candidates if item["kind"] == "dcc_project_context")
    assert [item["key"] for item in packet["assets"][:2]] == expected
    assert packet["read_only"] and not packet["complete"]
