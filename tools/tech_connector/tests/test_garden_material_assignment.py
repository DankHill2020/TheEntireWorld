"""Publish saved Garden materials to real levels and verify persistent state and recovery."""
from pathlib import Path

import pytest
from PIL import Image

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.integration.native_editor_undo_service import NativeEditorUndoJournal
from tech_connector.game_engine.runtime import tc_player_build_service as player


@pytest.fixture
def scene(tmp_path):
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Study", folder="Assets/Levels").asset_id
    actors = [
        api.create_level_actor(level, "cube", name=name, location=(index * 2, 0, 0))["actor_ids"][0]
        for index, name in enumerate(("Left", "Right", "Control"))
    ]
    material = api.create_material("Portrait", preset="freckled_skin").asset_id
    return api, level, actors, material


def saved_state(api, level):
    record = api.database.asset(level)
    return record.source_path.read_bytes(), api.database.dependency_edges(level)


def bind_image(api, material, slot, name):
    path = api.project_root / "Assets" / f"{name}.png"
    Image.new("RGB", (2, 2), "#497da1").save(path)
    texture = api.database.register_asset(path, "tc.texture")
    api.assign_material_texture(material, slot, texture.asset_id)
    return path


def test_apply_shared_instance_reopen_compile_and_undo(scene, tmp_path):
    api, level, actors, material = scene
    variant = api.create_material_instance("Matte", material, overrides={"roughness": .84}).asset_id
    args = dict(level_asset_id=level, actor_ids=actors[1::-1], material_asset_id=variant)
    before = saved_state(api, level)
    original = api.level_actors(level)
    journal = NativeEditorUndoJournal(tmp_path, api.database)
    token = journal.begin("native.apply_material_to_level_actors", args)
    result = api.apply_material_to_level_actors(**args)
    journal.commit(token)
    assert result["verified"] and result["changed_count"] == 2
    assert result["actor_ids"] == args["actor_ids"]
    reopened = TCEditorAPI(tmp_path)
    after = saved_state(reopened, level)
    assert after[1] == ((variant, "surface:material"),)
    current = reopened.level_actors(level)
    assert current[2] == original[2]
    for previous, actor in zip(original[:2], current[:2]):
        assert actor["surface_source"] == {"asset_id": variant, "fingerprint": result["fingerprint"]}
        assert actor["render"]["roughness"] == .84
        assert actor["render"]["surface_detail"]["family"] == "skin"
        assert actor["render"]["mesh"] == previous["render"]["mesh"]
        for key, value in previous.items():
            if key != "render":
                assert actor[key] == value
    destination = tmp_path / "study.tcruntime"
    player.compile_tcscene_for_runtime(reopened.database.asset(level).source_path, destination)
    names = [line.split("\t")[1] for line in destination.read_text().splitlines()
             if line.startswith("SURFACE_V1\t")]
    assert sorted(names) == ["Left", "Right"]
    assert reopened.undo_last_editor_operation(token)["verified"]
    assert saved_state(reopened, level) == before
    assert reopened.redo_last_editor_operation(token)["verified"]
    assert saved_state(reopened, level) == after


def test_reapply_removes_stale_fields_and_tracks_shared_sources_through_actor_edits(scene):
    api, level, actors, skin = scene
    other = api.create_material("Reference").asset_id
    api.database.set_dependencies(level, [(other, "reference")])
    plain = api.create_material("Plain", preset="default_lit").asset_id
    api.apply_material_to_level_actors(level, actors[:2], skin)
    previous = api.level_actors(level)[1]
    assert previous["render"]["skin_primary_specular"] > 0
    api.apply_material_to_level_actors(level, actors[:1], plain)
    first, second, _ = api.level_actors(level)
    assert set(api.database.dependencies(level)) == {skin, plain, other}
    assert second == previous
    assert first["surface_source"]["asset_id"] == plain
    assert first["render"]["shading_model"] == "pbr"
    assert not {"subsurface_color", "subsurface_weight", "skin_primary_specular", "skin_secondary_specular",
                "micro_normal_strength", "detail_normal_strength", "surface_detail"} & first["render"].keys()
    api.apply_material_to_level_actors(level, [actors[1]], plain)
    assert set(api.database.dependencies(level)) == {plain, other}
    duplicate = api.duplicate_level_actors(level, actors[:1])["actor_ids"]
    api.delete_level_actors(level, actors[:2])
    assert set(api.database.dependencies(level)) == {plain, other}
    api.delete_level_actors(level, duplicate)
    assert api.database.dependency_edges(level) == ((other, "reference"),)


def test_maps_replace_bound_slots_and_otherwise_respect_preservation(scene):
    api, level, actors, skin = scene
    slots = dict(base_color="base_color_texture", normal="normal_texture", roughness="roughness_texture",
                 metalness="metallic_texture", emissive="emission_texture")
    original = {field: bind_image(api, skin, slot, slot) for slot, field in slots.items()}
    metal = api.create_material("Steel", preset="brushed_steel").asset_id
    metal_color = bind_image(api, metal, "base_color", "SteelColor")
    api.apply_material_to_level_actors(level, actors[:1], skin)
    api.apply_material_to_level_actors(level, actors[:1], metal)
    render = api.level_actors(level)[0]["render"]
    assert render["metallic"] == 1.0
    assert {key: Path(render[key]) for key in original} == dict(original, base_color_texture=metal_color)
    api.apply_material_to_level_actors(level, actors[:1], metal, preserve_maps=False)
    render = api.level_actors(level)[0]["render"]
    assert {key: Path(render[key]) for key in original if key in render} == {"base_color_texture": metal_color}


def test_invalid_partial_and_locked_selections_do_not_mutate_level(scene):
    api, level, actors, material = scene
    camera = api.create_level_actor(level, "camera", name="Eye")["actor_ids"][0]
    api.set_level_actor_lock(level, [actors[1]], True)
    original = saved_state(api, level)
    first = actors[0]
    for selection in ([], first, [first, ""], [first, None], [first, first], [first, "missing"],
                      [first, camera], actors[:2]):
        with pytest.raises(ValueError):
            api.apply_material_to_level_actors(level, selection, material)
        assert saved_state(api, level) == original
    with pytest.raises(ValueError, match="preserve_maps"):
        api.apply_material_to_level_actors(level, [first], material, preserve_maps="false")
    assert saved_state(api, level) == original


@pytest.mark.parametrize("target", ["level", "material", "parent", "map"])
def test_changed_input_during_compilation_preserves_the_other_edit(scene, monkeypatch, target):
    api, level, actors, material = scene
    path = bind_image(api, material, "base_color", "Tint")
    variant = api.create_material_instance("Instance", material).asset_id
    requested = variant if target == "parent" else material
    original = saved_state(api, level)
    compile_scene = player.compile_tcscene_for_runtime
    concurrent = TCEditorAPI(api.project_root)
    published = []

    def edit_while_compiling(*args, **kwargs):
        result = compile_scene(*args, **kwargs)
        if target == "level":
            concurrent.set_level_actor_lock(level, [actors[0]], True)
        elif target == "map":
            Image.new("RGB", (2, 2), "#ae5040").save(path)
        else:
            concurrent.materials.update_properties(material, {"roughness": .76})
        published.append(saved_state(concurrent, level))
        return result

    monkeypatch.setattr(player, "compile_tcscene_for_runtime", edit_while_compiling)
    with pytest.raises(ValueError, match="changed"):
        api.apply_material_to_level_actors(level, actors[:1], requested)
    assert published == [saved_state(api, level)]
    assert "surface_source" not in api.level_actors(level)[0]
    if target == "level":
        assert api.level_actors(level)[0]["editor_locked"]
    else:
        assert published[0] == original
        if target == "map":
            with Image.open(path) as image:
                assert image.getpixel((0, 0)) == (174, 80, 64)
        else:
            assert api.properties(material)["roughness"] == .76
