"""Author, reload, inspect and link animated single and multi-layer materials."""
import json
from copy import deepcopy

import numpy as np
import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.material_asset_service import material_finish, material_preset
from tech_connector.game_engine.integration.native_editor_operation_service import (
    execute_native_editor_operation, native_editor_operation_catalog,
)
from tech_connector.game_engine.rendering.material_animation import normalize_animation, sample_material
from tech_connector.game_engine.rendering.material_layers import compiled_layers, effective_layer, sample_mask
from tech_connector.game_engine.runtime import tc_player_build_service as player


def test_keyframes_readback_and_instance_isolation(tmp_path):
    api = TCEditorAPI(tmp_path)
    root = api.create_material("Mist", preset="water").asset_id
    tracks = {"base_color": [[0,"#000000"],[1,"#ffffff"]], "roughness":[[0,0.],[1,1.]]}
    api.set_material_animation(root, tracks, duration=2., loop=False, interpolation="smooth")
    other = api.create_material_instance("Still", root).asset_id
    assert api.set_material_animation(other, {})["verified"]
    saved = TCEditorAPI(tmp_path)
    assert saved.sample_material_animation(root, .25)["finish"]["roughness"] == .15625
    assert saved.sample_material_animation(root, .5)["finish"]["base_color"][0] == pytest.approx(.5, abs=.004)
    assert saved.sample_material_animation(root, 100)["finish"]["roughness"] == 1.
    assert "material_animation" not in saved.material_finish(other)
    api.set_material_animation(other, tracks, duration=1., interpolation="step")
    assert api.sample_material_animation(other, 1.25)["finish"]["roughness"] == 0.
    assert api.sample_material_animation(root, 1.25)["finish"]["roughness"] == 1.


@pytest.mark.parametrize("tracks", [
    {"roughness": [[1, .1],[0, .2]]}, {"roughness": [[0,.1],[0,.2]]},
    {"base_color": [[0,"#zzz"]]}, {"base_color": [[float("nan"),"#aaaaaa"]]},
    {"surface_detail.unknown": [[0, .5]]}, {"metalness": [[0,2]]},
    {"surface_detail.phase": [[0, .1]]}, {"metalness": [[0,True]]},
])
def test_bad_animation_does_not_replace_valid_keys(tracks, tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Slate", preset="rock").asset_id
    api.set_material_animation(asset, {"roughness": [[1.,.55]]})
    original = api.database.asset(asset).source_path.read_bytes()
    with pytest.raises(ValueError):
        api.set_material_animation(asset, tracks)
    assert api.database.asset(asset).source_path.read_bytes() == original


def test_card_channels_and_emission():
    values = material_preset("fire")
    with pytest.raises(ValueError, match="Cannot animate"):
        normalize_animation({"tracks": {"metalness": [[0.,.3]]}}, values)
    values.update(emissive_color="#00ffff", emissive_intensity=4.,
                  material_animation={"tracks":{"surface_detail.intensity":[[0.,1.],[1.,5.]]}})
    assert material_finish(sample_material(values,.5))["emissive_radiance"] == [0.,4.,4.]
    assert sample_material(values,.5)["surface_detail"]["intensity"] == 3.


def test_layer_programs_round_trip_and_live_link(tmp_path):
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Beach", folder="Assets/Levels").asset_id
    actor = api.create_level_actor(level, "cube", name="Bank")["actor_ids"][0]
    sand = api.create_material("Coast", preset="shoreline").asset_id
    source = api.materials.resolve(sand).properties
    instance = api.create_material_instance("Inlet", sand, overrides={"material_layer_parameters.waterline":.23}).asset_id
    assert api.material_finish(instance) != api.material_finish(sand)
    assert api.material_finish(instance) == json.loads(json.dumps(api.material_finish(instance)))
    assert api.apply_material_to_level_actors(level, [actor], instance, preserve_maps=False)["verified"]
    scene = api.database.asset(level).source_path
    path = tmp_path / "play.tcruntime"
    player._compile_pie_runtime_if_changed(scene, path)
    original = path.read_text()
    assert original.count("LAYER_RENDER_V1") == len(source["material_layers"])
    assert original.count("LAYER_STATE_V1") == 2
    api.materials.set_instance_overrides(instance, {"material_layer_parameters.waterline":.15})
    player._compile_pie_runtime_if_changed(scene, path)
    assert path.read_text() != original
    assert api.materials.resolve(sand).properties == source
    assert api.set_material_layers(instance, [])["passes"] == []
    player._compile_pie_runtime_if_changed(scene, path)
    assert "LAYER_" not in path.read_text()


def test_native_catalog_layer_and_clip_authoring(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Copper", preset="brushed_aluminum").asset_id

    def call(operation, **params):
        return execute_native_editor_operation(str(tmp_path), api.database, "native."+operation, params)["result"]

    catalog = native_editor_operation_catalog()
    assert catalog["native.set_material_layers"].mutates_project
    assert catalog["native.set_material_animation"].mutates_project
    assert not catalog["native.sample_material_animation"].mutates_project
    info = call("describe_material_surfaces")["layers"]
    assert "shoreline" in info["examples"]
    assert call("set_material_layers", asset_id=asset, layers=[info["layer"]])["verified"]
    call("set_material_animation", asset_id=asset, tracks={"roughness":[[0,.1],[2.,.9]]})
    result = call("sample_material_animation", asset_id=asset, seconds=1.)
    assert result["finish"]["roughness"] == pytest.approx(.5)
    assert len(result["finish"]["material_layers"]) == 1


def test_mask_arithmetic_painted_state_and_overrides():
    values = {"material_layer_parameters":{"bias":.25}, "material_layer_functions":{"alpha":"mix(u, v, bias)"}}
    mask = effective_layer(values, {"parameters":{"bias":.5}, "weight":.4, "mask":"alpha + x/0"})
    u, v = np.meshgrid(np.linspace(0,1,5),np.linspace(0,1,5))
    assert sample_mask(mask, u, v) == pytest.approx(.2*(u+v),abs=1e-6)
    assert sample_mask(dict(mask,mask="smoothstep(1,0,time)"),u,v,.5).mean() == pytest.approx(.2)
    paint = dict(mask="field(u,v)", state=dict(resolution=2,initial=[1,0,0,1]))
    assert sample_mask(paint,.5,.5) == pytest.approx(.5)
    assert sample_mask(paint,1,0) == 0.


def test_nested_masks_preserve_sources_and_order():
    sub = dict(mask="v",name="Inlay",surface={"base_color":"#ffffff"})
    props = dict(material_layers=[dict(name="Finishing", mask="u",
                                       surface={"base_color":"#ff0000","material_layers":[sub]})])
    prior = deepcopy(props)
    result = compiled_layers(props, include_source=True)
    assert [p["name"] for p in result] == ["Finishing","Inlay"]
    assert [m["mask"] for m in result[1]["masks"]] == ["u","v"]
    assert result[1]["mask"][-1][0] == 12
    assert props == prior
    props["material_layers"][0]["enabled"] = False
    assert not compiled_layers(props)


@pytest.mark.parametrize("changes", [
    dict(mask="__import__('os')"), dict(mask="sin.__class__"), dict(mask="missing(u)"),
    dict(mask="time",weight=float("inf")), dict(mask="step(v)"), dict(mask="field(u,v)"),
    dict(mask="a", functions={"a":"b","b":"a"}), dict(mask="field(u,v)", state={"source":"slope"}),
    dict(mask="field(u,v)", state={"initial":[1,0],"resolution":2}),
    dict(mask="+".join(f"{n}*u" for n in range(40))),
])
def test_invalid_graph_does_not_mutate_material(tmp_path, changes):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Tile", preset="rock").asset_id
    fingerprint = api.materials.resolve(asset).fingerprint
    with pytest.raises(ValueError):
        api.set_material_layers(asset, [dict(surface={"roughness": .55},**changes)])
    assert api.materials.resolve(asset).fingerprint == fingerprint


@pytest.mark.parametrize("rate, offset, ping, t, expected", [
    (1., 0., True, 1.25, .75), (-1., 0., False, 1., 1.), (0., .25, False, 8., .25),
    (2., 0., False, .25, .5), (-1., .1, True, 1.25, .15),
])
def test_material_and_layer_share_animation_clock(rate, offset, ping, t, expected):
    options = dict(duration=1., loop=True, playback_rate=rate, offset=offset, ping_pong=ping)
    keys = [[0,0.],[1.,1.]]
    animated = dict(material_animation=dict(options,tracks={"roughness":keys}))
    layer = dict(surface={"metalness":.5},weight=0.,animation=dict(options,tracks={"weight":keys}))
    assert sample_material(animated,t)["roughness"] == pytest.approx(expected)
    assert sample_mask(layer,.4,.8,t) == pytest.approx(expected)
    assert len(compiled_layers({"material_layers":[layer]})) == 1


def test_parameter_animation_does_not_change_equal_literals():
    layer = dict(surface={"roughness":.1}, mask="fade + 0.25",
                 animation={"tracks":{"parameters.fade":[[0,.2],[1,.7]]}},
                 parameters={"fade":.25})
    assert sample_mask(layer,.4,.8,1.) == pytest.approx(.95)
    compiled = compiled_layers({"material_layers":[layer]})[0]
    assert compiled["mask"][0][2] != compiled["mask"][1][2]
    layer["mask"] = "u"
    with pytest.raises(ValueError,match="must drive"):
        compiled_layers({"material_layers":[layer]})


def test_animated_layer_exposure_and_layer_costs(tmp_path):
    api = TCEditorAPI(tmp_path)
    asset = api.create_material("Finish").asset_id
    layer = dict(surface={"roughness":.2,"material_animation":{"tracks":{"roughness":[[0,.2],[1,.6]]}}},
                 mask="edge * u", animation={"tracks":{"parameters.edge":[[0,.8],[2,.2]], "weight":[[0,0],[1,1]]}})
    api.set_material_layers(asset,[layer],parameters={"edge":.6})
    stats = api.material_graph_statistics(asset)["statistics"]
    assert stats["additional_surface_draws"] == 1
    assert stats["layer_inputs"][0]["animated_mask"] and stats["mask_instructions"] > 2
    assert not api.sample_material_animation(asset,0.)["finish"]["material_layers"]
    sampled = api.sample_material_animation(asset,.5)["finish"]["material_layers"][0]
    assert "mask_animation" not in sampled
    assert sampled["surface"]["roughness"] == pytest.approx(.4)
    assert any(op[0] == 0 and op[1] == pytest.approx(.65) for op in sampled["mask"])


def test_slope_sample_has_horizontal_surface():
    snow = material_preset("thawing_snow")
    assert snow["preview_mesh"] == "Pool"
    top = effective_layer(snow,snow["material_layers"][-1])
    assert float(sample_mask(top,.5,.5,1.5,slope=0.)) > 0
    assert float(sample_mask(top,.5,.5,1.5,slope=1.)) == 0
