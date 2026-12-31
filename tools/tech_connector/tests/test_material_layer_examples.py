"""Validate complete layered materials through the artist's project and CPU bake paths."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.assets.material_asset_service import material_preset
from tech_connector.game_engine.rendering.material_layer_examples import layer_example, layer_examples
from tech_connector.game_engine.rendering.material_layers import compiled_layers, effective_layer, sample_mask
from tech_connector.game_engine.rendering.procedural_shader_service import (
    render_procedural_channels, surface_texture_graph, validate_procedural_shader_graph,
)


def _render(material, time=0., width=87, height=69):
    graph = surface_texture_graph(material, time_seconds=time)
    validation = validate_procedural_shader_graph(graph)
    assert validation["valid"], validation["errors"]
    return render_procedural_channels(graph, width=width, height=height, time_seconds=time)


@pytest.mark.parametrize("key", layer_examples())
def test_examples_expand_to_independent_editable_materials(key):
    material = layer_example(key)
    original = json.dumps(material, sort_keys=True, allow_nan=False)
    assert "asset_id" not in original
    passes = compiled_layers(material)
    assert len(passes) == len(material["material_layers"])
    assert all(0 < len(layer["mask"]) <= 64 for layer in passes)
    start = _render(material)
    later = _render(material, 4.)
    assert np.ptp(start["base_color"][..., :3]) > .05
    assert np.abs(start["base_color"] - later["base_color"]).max() > .02
    if "opacity" in start:
        assert np.array_equal(start["base_color"][..., 3], start["opacity"])
    assert np.allclose(np.linalg.norm(start["normal"] * 2 - 1, axis=-1), 1., atol=1e-6)
    assert all(np.isfinite(data).all() for data in start.values())
    assert json.dumps(material, sort_keys=True, allow_nan=False) == original
    material["material_layers"][0]["surface"]["base_color"] = "#00ffcc"
    assert json.loads(original) == layer_example(key)


def test_waves_move_wet_sand_water_and_foam_together():
    material = layer_example("shoreline")
    u = np.full(401, .5)
    v = np.linspace(0., 1., len(u))

    def rows(t):
        return [sample_mask(effective_layer(material, layer), u, v, t)
                for layer in material["material_layers"]]

    wet, shallow, deep, foam = rows(0.)
    assert wet[0] == shallow[0] == deep[0] == foam[0] == 0.
    assert wet[-1] == deep[-1] == 1.
    assert np.argmax(wet > .4) < np.argmax(shallow > .4) < np.argmax(deep > .4)
    assert abs(np.argmax(foam) - np.argmax(shallow > .4)) < 35
    assert all(np.abs(old - new).max() > .16 for old, new in zip(rows(.7), rows(3.2)))
    material["material_layer_parameters"]["waterline"] += .19
    for old, new in zip([wet, shallow, deep, foam], rows(0.)):
        assert np.argmax(new > .4) > np.argmax(old > .4) + 35
    passes = compiled_layers(material)
    assert passes[0]["state"]["decay"] < passes[-1]["state"]["decay"]
    assert any(passes[-1]["state"]["flow"])


def test_opaque_and_transparent_over_preserve_straight_alpha_and_linear_light():
    base = material_preset("default_lit")
    base.update(base_color="#000000", roughness=.8, metalness=1., emissive_color="#ffffff", emissive_intensity=1.)
    pane = material_preset("glass")
    pane.update(base_color="#ffffff", opacity=.5, roughness=.4)
    base["material_layers"] = [dict(surface=pane, mask="0.5")]
    opaque = _render(base, width=1, height=1)
    # Mask 1/2 * pane opacity 1/2 contributes 1/4 of the linear white.
    assert np.allclose(opaque["base_color"][0, 0], [.537099, .537099, .537099, 1.], atol=1e-6)
    assert opaque["roughness"].item() == pytest.approx(.7)
    assert opaque["metalness"].item() == pytest.approx(.75)
    assert opaque["emissive"][0, 0, 0] == pytest.approx(.880825, abs=1e-6)
    base.update(shading_model="thin_translucent", blend_mode="translucent", opacity=.5, transmission=1.)
    transparent = _render(base, width=1, height=1)
    assert transparent["opacity"].item() == pytest.approx(.625)
    assert transparent["base_color"][0, 0, 3] == pytest.approx(.625)
    assert transparent["metalness"].item() == pytest.approx(.6)


def test_nested_mask_paint_reordering_and_disabling_change_the_export():
    base = dict(base_color="#000000")
    paint = dict(source="0", resolution=2, initial=[0., 1., 0., 1.])
    nested = dict(surface=dict(base_color="#00ff00"), mask="field(u, v)", state=paint)
    parent = dict(surface=dict(base_color="#ff0000", material_layers=[nested]), mask="0.5")
    blue = dict(surface=dict(base_color="#0000ff"), mask="0.5")
    base["material_layers"] = [parent, blue]
    first = _render(base, width=11, height=1)["base_color"]
    assert first[0, 0, 1] < first[0, -1, 1]
    assert np.allclose(first[..., 2], .735357, atol=1e-6)
    base["material_layers"].reverse()
    second = _render(base, width=11, height=1)["base_color"]
    assert np.all(second[..., 2] < first[..., 2])
    expected_linear = .5 * (10.5 / 11)
    assert second[0, -1, 1] == pytest.approx(1.055 * expected_linear ** (1/2.4) - .055, abs=1e-6)
    parent["enabled"] = False
    third = _render(base, width=11, height=1)["base_color"]
    assert not third[..., :2].any()
    assert np.allclose(third[..., 2], .735357, atol=1e-6)


def test_project_shoreline_bake_and_roundtrip_keep_editable_masks_and_history(tmp_path):
    editor = TCEditorAPI(tmp_path)
    asset = editor.create_material("Surf").asset_id
    editor.materials.update_properties(asset, layer_example("shoreline"), replace=True)
    source = editor.materials.resolve(asset).properties
    size = {"width": 91, "height": 63}
    baked = editor.bake_material_textures(asset, **size)
    snapshot = Path(baked["source"])
    contents = json.loads(snapshot.read_text(encoding="utf8"))
    assert "simulation" in contents["graph"]["metadata"]["scope"]
    expected = _render(source, **size)
    with Image.open(snapshot.parent / "base_color.png") as image:
        assert np.array_equal(np.asarray(image), np.rint(expected["base_color"] * 255))
    result = editor.import_material_bundle(str(snapshot.relative_to(tmp_path)), "SurfCopy")
    copy = TCEditorAPI(tmp_path).materials.resolve(result["asset_id"]).properties
    assert result["verified"] and copy == source
    assert copy["material_layers"][0]["state"]["decay"] > 0.
    assert copy["material_layer_functions"]["depth"] == source["material_layer_functions"]["depth"]


def test_nested_derivatives_and_independent_normals_keep_strip_edges():
    graph = {
        "nodes": [
            {"id": "h", "type": "wave", "parameters": {"axis": 1, "frequency": 21}},
            {"id": "n", "type": "normal_from_height", "inputs": {"height": "@h"}},
            {"id": "slope", "type": "channel", "inputs": {"value": "@n"}, "parameters": {"component": 1}},
            {"id": "curve", "type": "normal_from_height", "inputs": {"height": "@slope"},
             "parameters": {"strength": .01}},
            {"id": "flat", "type": "normal_from_height", "inputs": {"height": .5}},
            {"id": "blend", "type": "normal_mix", "inputs": {"a": "@curve", "b": "@flat", "factor": .5}},
        ],
        "outputs": {"height": "@slope", "normal": "@blend"},
    }
    width, height = 397, 199
    maps = render_procedural_channels(graph, width=width, height=height)
    slope = maps["height"]
    dy = (np.roll(slope, 1, 0) - np.roll(slope, -1, 0)) * (.005 * height)
    # Averaging the unit normal with the vertical normal halves the angle.
    assert np.allclose(2. * maps["normal"][..., 1] - 1., np.sin(.5 * np.arctan(dy)), atol=2e-6)


@pytest.mark.parametrize("target", ["weight", "parameters.amount"])
def test_layer_keys_scrub_in_a_saved_procedural_recipe(target):
    layer = {
        "surface": {"metalness": 1.},
        "mask": "amount" if target == "parameters.amount" else "1",
        "parameters": {"amount": .25},
        "animation": {
            "duration": 2., "loop": False, "interpolation": "linear",
            "tracks": {target: [[0., .25], [2., .75]]},
        },
    }
    recipe = surface_texture_graph({"metalness": 0., "material_layers": [layer]})
    graph = json.loads(json.dumps(recipe, allow_nan=False))
    for seconds in (2., 1., 0., 1.):
        image = render_procedural_channels(graph, width=1, height=1, time_seconds=seconds)
        assert image["metalness"].item() == pytest.approx(.25 + seconds * .25)
    node = next(n for n in graph["nodes"] if n["type"] == "layer_mask")
    node["parameters"]["animation"]["tracks"][target][0][1] = "bogus"
    assert not validate_procedural_shader_graph(graph)["valid"]
