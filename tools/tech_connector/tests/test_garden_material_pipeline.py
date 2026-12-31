"""Artist settings, graph lowering and saved/unsaved viewport and Play builds."""
import copy
import json
from pathlib import Path

import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.material_asset_service import material_finish, material_preset
from tech_connector.game_engine.authoring.material_preview import _store_preview
from tech_connector.game_engine.rendering.surface_authoring import SURFACE_PRESETS, SURFACE_FAMILIES, ELEMENT_FAMILIES, surface_fields
from tech_connector.game_engine.runtime import tc_player_build_service as player
from tech_connector.game_engine.runtime.player_actor_records import _entity_records


@pytest.mark.parametrize("preset", sorted(SURFACE_PRESETS))
def test_authoring_controls_reach_player_without_per_asset_translators(preset):
    props = material_preset(preset)
    before = copy.deepcopy(props)
    render = material_finish(props)
    detail = render["surface_detail"]
    rows = _entity_records({"name": "Study", "render": render}, [], [])
    assert before == props
    row, = [line.split("\t") for line in rows if line.startswith("SURFACE_V")]
    element = detail["family"] in ELEMENT_FAMILIES
    assert row[0] == ("SURFACE_V2" if element else "SURFACE_V1") and row[1] == "Study"
    assert len(row) == (34 if element else 30)
    assert int(row[2]) == SURFACE_FAMILIES.index(detail["family"])
    assert [float(v) for v in row[2:]] == pytest.approx(surface_fields(detail))
    assert all(not r.startswith("SURFACE") for r in _entity_records(
        {"render": material_finish(material_preset("default_lit"))}, [], []))


@pytest.mark.parametrize("invalid", [
    {"bands": 2.5}, {"seed": float("nan")}, {"scatter": True}, {"family": "unknown"},
    {"speckel": 0.2}, {"secondary_color": "#xxxxxx"}, {"schema": "future"},
])
def test_invalid_authoring_is_rejected_before_touching_files(tmp_path, invalid):
    api = TCEditorAPI(tmp_path)
    asset_id = api.create_material("A", preset="freckled_skin").asset_id
    path = api.database.asset(asset_id).source_path
    before = path.read_bytes()
    with pytest.raises(ValueError):
        api.materials.update_properties(asset_id, {"surface_detail": invalid})
    assert path.read_bytes() == before


def test_graph_override_cook_and_preset_edits_preserve_artist_work(tmp_path):
    api = TCEditorAPI(tmp_path)
    receipt = api.create_material_from_spec(
        "Printed",
        nodes=[
            {"id": "scale", "opcode": "multiply", "parameters": {"b": .5}},
            {"id": "spare", "opcode": "noise"},
            {"id": "p", "opcode": "parameter", "parameters": {"name": "weight", "default": .8}},
        ],
        connections=[{"source": "p", "target": "scale", "target_input": "a"}],
        outputs=[{"source": "scale", "material_property": "surface_detail.wetness"}],
        material_properties={"parameters": {"weight": .7}, "custom_notes": "keep"},
    )
    assert receipt["verified"] and receipt["uniform_surface_supported"]
    parent = receipt["asset_id"]
    result = api.apply_material_preset(parent, "brushed_steel")
    api.materials.update_properties(parent, {"surface_detail": {"seed": .26}})
    props = api.materials.resolve(parent).properties
    assert result and props["custom_notes"] == "keep"
    assert props["graph"] == receipt["properties"]["graph"]
    assert api.material_finish(parent)["surface_detail"]["wetness"] == .35
    child = api.create_material_instance(
        "Paint", parent, overrides={"parameters.weight": .3, "surface_detail.toon": .8},
    ).asset_id
    data = json.loads(api.cook_material(child).path.read_bytes())
    assert data["source_scope"] == "uniform_parameters"
    assert data["connections"] == props["graph"]["connections"]
    controls = data["parameters"]["surface_detail"]
    assert controls == api.material_finish(child)["surface_detail"]
    assert controls["family"] == "brushed" and controls["seed"] == .26
    assert controls["toon"] == .8 and controls["wetness"] == .15


def test_unlowered_expression_is_never_published_as_working_shader(tmp_path):
    api = TCEditorAPI(tmp_path)
    receipt = api.create_material_from_spec(
        "Noise", nodes=[{"id": "noise_1", "opcode": "noise"}],
        outputs=[{"source": "noise_1", "material_property": "roughness"}],
    )
    key = receipt["asset_id"]
    assert receipt["verified"] and receipt["verification"] == "saved_graph"
    assert not receipt["uniform_surface_supported"]
    with pytest.raises(ValueError, match="noise_1"):
        api.material_finish(key)
    data = json.loads(api.cook_material(key).path.read_bytes())
    assert data["source_scope"] == "portable_ir_only"
    assert "noise_1" in data["shader_diagnostic"] and not data["generated_source"]


@pytest.mark.parametrize("dirty", [True, False])
def test_pie_reloads_material_and_inherited_changes_without_level_reapply(tmp_path, dirty):
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Demo", folder="Assets/Levels").asset_id
    actors = list(api.create_level_actor(level, "cube", name="Model")["actor_ids"])
    source = api.create_material("Wool", preset="wool_carpet").asset_id
    instance = api.create_material_instance("Runner", source, overrides={"roughness": .71}).asset_id
    assert api.apply_material_to_level_actors(level, actors, instance)["binding"] == "linked"
    record, doc, blobs, _ = api.level_authoring._load(level)
    disk = record.source_path.read_bytes()
    edit = copy.deepcopy(doc.metadata["runtime_world"])
    target = tmp_path / "play.tcruntime"

    def compile_level():
        if dirty:
            player._compile_pie_document_if_changed(
                record.source_path, target, document=doc, blobs=blobs, snapshot_key="identical")
        else:
            player._compile_pie_runtime_if_changed(record.source_path, target)
        return target.read_bytes()

    initial = compile_level()
    stamp = target.stat().st_mtime_ns
    assert compile_level() == initial and target.stat().st_mtime_ns == stamp
    api.materials.update_properties(source, {"surface_detail": {"compression": .92}})
    changed = compile_level()
    assert changed != initial and b"SURFACE_V1\tModel\t" in changed
    assert b"0.92" in changed
    preview = tmp_path / "live.tcruntime"
    player.compile_tcscene_for_runtime(record.source_path, preview, _document=doc, _blobs=blobs, _pie_fast=True)
    assert preview.read_bytes() == changed
    assert doc.metadata["runtime_world"] == edit and record.source_path.read_bytes() == disk
    path = api.database.asset(source).source_path
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ValueError, match="changed"):
        compile_level()
    assert target.read_bytes() == changed


def test_preview_cache_only_evicts_own_frames(tmp_path):
    edited, _ = _store_preview(tmp_path, b"first")
    edited.write_bytes(b"edited")
    external = tmp_path / "study.png"
    external.write_bytes(b"keep")
    for i in range(40):
        current, _ = _store_preview(tmp_path, str(i).encode())
    assert current.is_file() and len(list(tmp_path.glob("garden-*.png"))) <= 33
    assert edited.read_bytes() == b"edited" and external.read_bytes() == b"keep"
    with pytest.raises(ValueError, match="edited"):
        _store_preview(tmp_path, b"first")


def test_retaining_painted_albedo_does_not_double_tint_it(tmp_path):
    from PIL import Image

    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Characters", folder="Assets/Levels").asset_id
    actors = list(api.create_level_actor(level, "cube", name="Model")["actor_ids"])
    painted = api.create_material("Original").asset_id
    path = tmp_path / "paint.png"
    Image.new("RGB", (4, 4), "#e8a985").save(path)
    api.assign_material_texture(painted, "base_color", api.database.register_asset(path, "tc.texture").asset_id)
    skin = api.create_material("Skin", preset="freckled_skin").asset_id
    api.apply_material_to_level_actors(level, actors, painted)
    for tint in (False, True):
        api.apply_material_to_level_actors(level, actors, skin, tint_existing_color=tint)
        render = api.level_actors(level)[0]["render"]
        assert Path(render["base_color_texture"]).samefile(path)
        expected = api.material_finish(skin)["base_color"] if tint else [1., 1., 1.]
        assert render["base_color"] == expected
        play = tmp_path / "game.tcruntime"
        player._compile_pie_runtime_if_changed(api.database.asset(level).source_path, play)
        row, = [s for s in play.read_text().splitlines() if s.startswith("RENDER\tModel\t")]
        assert [float(n) for n in row.split("\t")[4:7]] == pytest.approx(expected)


def test_native_editor_discovers_surfaces_and_recovers_assignment(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import (
        execute_native_editor_operation, native_editor_operation_catalog,
    )

    api = TCEditorAPI(tmp_path)
    operations = native_editor_operation_catalog()
    assert not operations["native.describe_material_surfaces"].mutates_project
    for name in ("apply_material_to_level_actors", "bake_material_textures", "import_material_bundle"):
        assert operations[f"native.{name}"].mutates_project

    def call(operation, **options):
        return execute_native_editor_operation(str(tmp_path), api.database, "native." + operation, options)["result"]

    assert call("describe_material_surfaces")["families"] == list(SURFACE_FAMILIES)
    material = api.create_material("Example", preset="denim").asset_id
    bundle = call("bake_material_textures", asset_id=material, width=32, height=32)
    restored = call("import_material_bundle", name="Recovered", source=bundle["source"])
    assert restored["verified"] and api.material_finish(restored["asset_id"]) == api.material_finish(material)
    level = api.create_asset("tc.level", "Cloth", folder="Assets/Levels").asset_id
    actors = list(api.create_level_actor(level, "cube", name="Box")["actor_ids"])
    applied = call("apply_material_to_level_actors", level_asset_id=level,
                   material_asset_id=restored["asset_id"], actor_ids=actors)
    assert applied["verified"]
    assert api.level_actors(level)[0]["render"]["surface_detail"]["family"] == "weave"
