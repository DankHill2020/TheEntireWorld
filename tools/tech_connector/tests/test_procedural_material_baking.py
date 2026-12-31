"""Exercise graph data, the native texture bake and its material-property adapter."""

import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from tech_connector.game_engine.rendering.procedural_shader_service import (
    bake_procedural_textures,
    blend_procedural_layers,
    lower_qt_quick3d_shader,
    procedural_shader_presets,
    render_procedural_channels,
    render_procedural_preview,
    shader_node_catalog,
    surface_texture_graph,
    validate_procedural_shader_graph,
)
from tech_connector.game_engine.rendering.surface_authoring import SURFACE_PRESETS


def test_presets_render_and_roundtrip_without_dcc():
    presets = procedural_shader_presets()
    assert {"woven_fabric", "carpet_pile", "skin_detail", "brushed_metal",
            "patinated_copper", "sunset_ramp", "lava"}.issubset(presets)
    for key, graph in presets.items():
        original = copy.deepcopy(graph)
        valid = validate_procedural_shader_graph(graph)
        assert valid["valid"], (key, valid["errors"])
        rendered, receipt = render_procedural_preview(graph, width=71, height=55)
        second, _ = render_procedural_preview(json.loads(json.dumps(graph)), width=71, height=55)
        assert receipt["width"] == 71 and receipt["height"] == 55
        assert rendered.shape == (55, 71, 4) and rendered.dtype == np.uint8
        assert np.array_equal(rendered, second)
        assert graph == original
        assert np.max(rendered[..., :3].std(axis=(0, 1))) > 0., key


@pytest.mark.parametrize("preset", list(SURFACE_PRESETS))
def test_each_material_maps_to_bounded_numeric_channels(preset, tmp_path):
    graph = surface_texture_graph(SURFACE_PRESETS[preset])
    maps = render_procedural_channels(graph, width=73, height=59)
    expected = {"base_color", "height", "normal", "roughness", "metalness"}
    if preset in {"fire", "laser", "lava"}:
        expected.add("emissive")
    if preset in {"fire", "laser", "water", "crystal"}:
        expected.add("opacity")
    assert set(maps) == expected
    for array in maps.values():
        assert array.dtype == np.float32
        assert array.min() >= 0 and array.max() <= 1
    assert maps["base_color"].shape == (59, 73, 4)
    assert maps["roughness"].shape == (59, 73)
    assert np.allclose(np.linalg.norm(2 * maps["normal"] - 1., axis=-1), 1., atol=1e-6)
    unsupported = lower_qt_quick3d_shader(graph, cache_root=tmp_path)
    assert not unsupported["native_executable"]
    assert "normal" in " ".join(unsupported["blockers"])


def test_linear_color_is_encoded_once_and_constant_data_stays_linear():
    graph = surface_texture_graph({"base_color": "#368ba4", "roughness": .2, "metalness": .64})
    maps = render_procedural_channels(graph, width=1, height=1)
    assert np.array_equal(np.rint(maps["base_color"][0, 0]*255), [54, 139, 164, 255])
    assert maps["roughness"].item() == pytest.approx(.2)
    assert maps["metalness"].item() == pytest.approx(.64)
    assert np.array_equal(maps["normal"][0, 0], [.5, .5, 1.])
    linear = surface_texture_graph({"base_color": [.18, .18, .18, .25]})
    assert render_procedural_preview(linear, width=1, height=1)[0][0, 0, 0] == 118


def test_data_maps_have_observable_and_independent_controls():
    def sample(key, **options):
        properties = copy.deepcopy(SURFACE_PRESETS[key])
        properties["surface_detail"].update(scale=9, **options)
        return render_procedural_channels(surface_texture_graph(properties), width=128, height=97)

    pressed = sample("wool_carpet", compression=1.)
    assert np.all(pressed["height"] == .5)
    assert sample("wool_carpet", compression=.25)["height"].std() > .05
    broad = sample("woven_linen", thread_width=.91)
    fine = sample("woven_linen", thread_width=.25)
    assert broad["height"].mean() > fine["height"].mean()
    clean = sample("freckled_skin", freckles=0)
    flecked = sample("freckled_skin", freckles=1)
    assert np.any(clean["base_color"] > flecked["base_color"])
    assert np.array_equal(clean["normal"], flecked["normal"])
    fresh = sample("oxidized_copper", wear=0.)
    aged = sample("oxidized_copper", wear=.8)
    assert aged["roughness"].mean() > fresh["roughness"].mean()
    assert aged["metalness"].mean() < fresh["metalness"].mean()
    wet = sample("oak", wetness=1.)
    dry = sample("oak", wetness=0.)
    assert wet["roughness"].mean() < dry["roughness"].mean()
    assert wet["base_color"].mean() < dry["base_color"].mean()
    assert np.array_equal(wet["height"], dry["height"])


def test_brushed_direction_rotates_and_reseeding_changes_detail():
    def gradients(angle, seed):
        props = {"surface_detail": {"family": "brushed", "angle": angle, "scale": 18., "seed": seed}}
        values = render_procedural_channels(surface_texture_graph(props), width=128, height=128)
        return [np.diff(values["height"], axis=i).std() for i in (0, 1)]
    horizontal = gradients(0, .1)
    vertical = gradients(90, .1)
    assert horizontal[0] > horizontal[1] * 3 and vertical[1] > vertical[0] * 3
    assert horizontal != gradients(0, .7)


def test_normal_strip_halos_match_full_wrapped_differences():
    width, height = 377, 191  # crosses internal strip boundary
    graph = {
        "nodes": [
            {"id": "slope", "type": "normal_from_height", "inputs": {"height": "@h"},
             "parameters": {"strength": .01}},
            {"id": "h", "type": "wave", "parameters": {"axis": 1, "frequency": 13}},
        ], "outputs": {"height": "@h", "normal": "@slope"},
    }
    maps = render_procedural_channels(graph, width=width, height=height)
    z = maps["height"]
    dy = (np.roll(z, 1, axis=0) - np.roll(z, -1, axis=0)) * (.005*height)
    assert np.allclose((maps["normal"][..., 1]-.5)*2., dy / np.sqrt(1.+dy*dy), atol=2e-6)
    dx = render_procedural_channels(graph, width=width, height=height, normal_convention="directx")
    assert np.array_equal(dx["normal"][..., 1], 1.-maps["normal"][..., 1])
    assert np.array_equal(dx["normal"][..., [0, 2]], maps["normal"][..., [0, 2]])


@pytest.mark.parametrize(("nodes", "target", "word"), [
    ([{"id": "n", "type": "checker", "inputs": {"coordinates": 1}}], "height", "coordinates"),
    ([{"id": "n", "type": "checker", "inputs": {"coordinate": [1, 1, 1]}}], "height", "vector2"),
    ([{"id": "n", "type": "brushing", "parameters": {"scale": 0}}], "height", "scale"),
    ([{"id": "n", "type": "ramp", "inputs": {"value": "@n"}}], "roughness", "cycle"),
    ([{"id": "n", "type": "ramp", "inputs": {"value": "@ghost"}}], "base_color", "ghost"),
    ([{"id": "n", "type": "mix", "inputs": {"a": [1, 0, 1], "b": [1, 0]}}], "base_color", "vector"),
    ([{"id": "n", "type": "ramp", "inputs": {"value": .4}}], "roughness", "float"),
    ([{"id": "n", "type": "constant", "parameters": {"value": .3}}], "normal", "vector3"),
    ([{"id": "n", "type": "constant", "parameters": {"value": .3}}], "../outside", "unknown"),
])
def test_invalid_links_or_parameters_fail_before_bake(tmp_path, nodes, target, word):
    graph = {"nodes": nodes, "outputs": {target: "@n"}}
    verdict = validate_procedural_shader_graph(graph)
    assert not verdict["valid"] and word in " ".join(verdict["errors"])
    with pytest.raises(ValueError, match=word):
        bake_procedural_textures(graph, tmp_path, width=16, height=16)
    assert not list(tmp_path.iterdir())


def test_reachable_scene_inputs_fail_while_dead_nodes_are_pruned(tmp_path):
    graph = {"nodes": [{"id": "view", "type": "fresnel"}], "outputs": {"roughness": .25}}
    assert not shader_node_catalog()["fresnel"]["cpu_bake"]
    assert render_procedural_channels(graph, width=1, height=1)["roughness"].item() == .25
    graph["outputs"]["roughness"] = "@view"
    with pytest.raises(ValueError, match="requires scene data"):
        bake_procedural_textures(graph, tmp_path, width=16, height=16)
    assert not list(tmp_path.iterdir())


def test_bake_cache_png_channels_recipe_and_recovery(tmp_path):
    graph = procedural_shader_presets()["patinated_copper"]
    graph["outputs"]["ambient_occlusion"] = .25
    original = copy.deepcopy(graph)

    def bake(folder):
        return bake_procedural_textures(graph, folder, width=63, height=99, pack_orm=True)

    first = bake(tmp_path)
    again = bake(tmp_path)
    assert graph == original
    assert not first["cache_hit"] and again["cache_hit"]
    assert first["channels"] == again["channels"]
    assert json.loads(Path(first["manifest"]).read_text(encoding="utf-8"))["recipe"]["graph"] == first["graph"]
    pixels = {}
    for key, slot in first["channels"].items():
        path = Path(slot["path"])
        assert hashlib.sha256(path.read_bytes()).hexdigest() == slot["sha256"]
        with Image.open(path) as image:
            assert ("srgb" in image.info) == (slot["color_space"] == "srgb")
            assert image.size == (63, 99)
            pixels[key] = np.asarray(image)
    assert np.array_equal(pixels["orm"], np.stack([pixels[n] for n in ("ambient_occlusion", "roughness", "metalness")], -1))
    assert np.all(pixels["orm"][..., 0] == 64)
    modified = Path(first["channels"]["normal"]["path"])
    modified.write_bytes(b"artist edit")
    with pytest.raises(ValueError, match="edited"):
        bake(tmp_path)
    assert modified.read_bytes() == b"artist edit"
    assert bake(tmp_path / "rebake")["fingerprint"] == first["fingerprint"]


def test_concurrent_bakes_publish_only_complete_texture_sets(tmp_path):
    graph = procedural_shader_presets()["woven_fabric"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: bake_procedural_textures(graph, tmp_path, width=32, height=32), range(3)))
    assert len({r["fingerprint"] for r in results}) == 1
    assert sum(not r["cache_hit"] for r in results) == 1
    assert len(list(tmp_path.iterdir())) == 1


def test_masked_layers_blend_in_linear_light_and_keep_unit_normals():
    dark = {"outputs": {"base_color": [0., 0., 0.], "normal": [1., .5, .5], "height": .1, "roughness": .25}}
    light = {"outputs": {"base_color": [1., 1., 1.], "normal": [.5, 1., .5], "height": .9, "mask": .5}}
    merged = blend_procedural_layers(dark, light, mask="mask")
    maps = render_procedural_channels(merged, width=1, height=1)
    assert maps["roughness"].item() == pytest.approx(.25)
    assert maps["base_color"][0, 0, 0] == pytest.approx(.73535698)
    assert np.allclose(maps["normal"][0, 0] * 2. - 1., [2**-.5, 2**-.5, 0.])
    raised = blend_procedural_layers(dark, light, mask="mask", height_strength=.25)
    assert render_procedural_channels(raised, width=1, height=1)["height"].item() > maps["height"].item()


def test_layer_graft_avoids_name_collisions_preserves_unselected_channels_and_drives_bake(tmp_path):
    recipes = procedural_shader_presets()
    copper, stone = recipes["patinated_copper"], recipes["granite"]
    unchanged = copy.deepcopy([copper, stone])
    graph = blend_procedural_layers(copper, stone, mask="height", channels=("base_color", "roughness"))
    assert len({n["id"] for n in graph["nodes"]}) == len(graph["nodes"])
    assert [copper, stone] == unchanged
    before = render_procedural_channels(copper, width=32, height=32)
    after = render_procedural_channels(graph, width=32, height=32)
    for key in ("height", "normal", "metalness"):
        assert np.array_equal(before[key], after[key])
    for key in ("base_color", "roughness"):
        assert not np.array_equal(before[key], after[key])
    bake = bake_procedural_textures(graph, tmp_path, width=32, height=32, pack_orm=True)
    with Image.open(bake["channels"]["base_color"]["path"]) as img:
        assert np.array_equal(np.array(img), np.rint(after["base_color"]*255))
    with pytest.raises(ValueError, match="scalar"):
        blend_procedural_layers(copper, stone, mask="normal")
    with pytest.raises(ValueError, match="distinct"):
        blend_procedural_layers(copper, stone, channels=("missing",))


def test_numeric_scalar_broadcast_and_time_links_compose():
    graph = {
        "nodes": [
            {"id": "field", "type": "wave", "inputs": {"time": .25},
             "parameters": {"speed": 1., "frequency": 1.}},
            {"id": "scaled", "type": "multiply", "inputs": {"a": "@field", "b": [1., .5, .125]}},
            {"id": "square", "type": "power", "inputs": {"value": "@scaled", "exponent": 2.}},
            {"id": "extract", "type": "channel", "inputs": {"value": "@square"}, "parameters": {"component": 2}},
        ], "outputs": {"base_color": "@square", "height": "@extract"},
    }
    maps = render_procedural_channels(graph, width=13, height=3, time_seconds=1.)
    f = np.cos(np.pi * 2 * (np.arange(13)+.5)/13)*.5+.5
    assert np.allclose(maps["base_color"][..., 1], (.5*f)**2, atol=1e-6)
    assert np.array_equal(maps["base_color"][..., 2], maps["height"])


def test_portable_source_does_not_claim_shader_compilation_and_tracks_rewiring():
    import xml.etree.ElementTree as ET
    from tech_connector.game_engine.rendering.procedural_shader_service import compile_procedural_shader_graph

    graph = {"name": 'A "rough" & bright <layer>', "nodes": [
        {"id": "line", "type": "linear_gradient"},
        {"id": "ring", "type": "radial_gradient"},
        {"id": "reflect", "type": "invert", "inputs": {"value": "@ring"}},
    ], "outputs": {"roughness": "@reflect"}}
    other = copy.deepcopy(graph)
    other["nodes"][2]["inputs"]["value"] = "@line"
    for target in ("glsl", "hlsl", "materialx"):
        plan = compile_procedural_shader_graph(graph, target=target)
        assert plan["portable_source_generated"] and plan["requires_backend_lowering"]
        assert not plan["compiled"] and not plan["runtime_executable"]
        assert plan["fingerprint"] != compile_procedural_shader_graph(other, target=target)["fingerprint"]
        if target == "materialx":
            assert ET.fromstring(plan["source"]).tag == "materialx"


def test_qt_lowering_keeps_all_ramp_stops_and_catches_symbol_collisions(tmp_path):
    points = [[i/19, [i/19, 0., 0., 1.]] for i in range(20)]
    graph = {"nodes": [{"id": "ramp", "type": "ramp", "parameters": {"points": points},
                         "inputs": {"value": "@u"}},
                       {"id": "u", "type": "linear_gradient"}], "outputs": {"base_color": "@ramp"}}
    plan = lower_qt_quick3d_shader(graph, cache_root=tmp_path)
    assert plan["native_executable"] and plan["source"].count("result = mix(result, mix(") == 19
    graph["nodes"].extend([{"id": "a&b", "type": "uv"}, {"id": "a_b", "type": "uv"}])
    blocked = lower_qt_quick3d_shader(graph, cache_root=tmp_path)
    assert not blocked["native_executable"] and "collide" in " ".join(blocked["blockers"])


def test_staging_inherits_project_access_and_cleans_up_failed_encode(tmp_path, monkeypatch):
    import stat
    import sys

    graph = procedural_shader_presets()["skin_detail"]

    def fail(_image, filename, **kwargs):
        if sys.platform == "win32":
            assert not (Path(filename).parent.stat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        else:
            assert stat.S_IMODE(Path(filename).parent.stat().st_mode) == stat.S_IMODE(project.stat().st_mode)
        raise OSError("injected encoder failure")

    project = tmp_path / "shared"
    project.mkdir()
    monkeypatch.setattr(Image.Image, "save", fail)
    with pytest.raises(OSError, match="encoder failure"):
        bake_procedural_textures(graph, project, width=24, height=24)
    assert not list(project.iterdir())


@pytest.mark.parametrize("preset", ["water", "lava", "fire", "laser", "rock", "crystal"])
def test_element_motion_and_png_exports(preset, tmp_path):
    properties = copy.deepcopy(SURFACE_PRESETS[preset])
    size = {"width": 97, "height": 73}

    def sample(speed, seconds, phase=0.):
        properties["surface_detail"].update(speed=speed, phase=phase)
        graph = surface_texture_graph(properties)
        return render_procedural_channels(graph, time_seconds=seconds, **size)

    first = sample(1., 0.)
    frozen = sample(0., 2.)
    reverse = sample(-1., -.25)
    shifted = sample(1., 0., phase=.25)
    second = sample(1., .25)
    for key, channel in second.items():
        assert np.array_equal(first[key], frozen[key]), key
        assert np.array_equal(channel, reverse[key]), key
        assert np.array_equal(channel, shifted[key]), key
        if preset in {"rock", "crystal"}:
            assert np.array_equal(first[key], channel), key
    if preset in {"water", "lava", "laser", "fire"}:
        assert np.abs(first["base_color"] - second["base_color"]).max() > .01
    if "opacity" in second:
        assert np.array_equal(second["base_color"][..., 3], second["opacity"])
        assert np.ptp(second["opacity"]) > .01
    if "emissive" in second:
        assert np.ptp(second["emissive"][..., :3]) > .1

    graph = surface_texture_graph(properties)
    result = bake_procedural_textures(graph, tmp_path, pack_orm=True, time_seconds=.25, **size)
    for key, channel in second.items():
        with Image.open(result["channels"][key]["path"]) as image:
            assert ("srgb" in image.info) == (key in {"base_color", "emissive"})
            assert np.array_equal(np.rint(channel*255), np.asarray(image)), key


def test_energy_cards_keep_straight_color_and_rotate_around_the_uv_center():
    def coverage(preset, **controls):
        properties = copy.deepcopy(SURFACE_PRESETS[preset])
        properties["surface_detail"].update(**controls)
        graph = surface_texture_graph(properties)
        maps = render_procedural_channels(graph, width=137, height=97)
        assert np.max(maps["base_color"][0, 0, :3]) > 0
        return maps["opacity"]

    fire = coverage("fire")
    assert fire[-30:].mean() > fire[:30].mean()
    assert fire[0].max() == fire[:, 0].max() == 0
    horizontal = coverage("laser", seed=.2)
    assert horizontal[48].min() > .9 and horizontal[0].max() == 0
    assert coverage("laser", width=.6).mean() > horizontal.mean()
    vertical = coverage("laser", angle=90., seed=.6)
    assert vertical[:, 68].min() > .9 and vertical[:, 0].max() == 0


def test_editable_multichannel_lava_preserves_the_legacy_color_recipe():
    presets = procedural_shader_presets()
    assert set(presets["lava"]["outputs"]) == {"base_color"}
    assert {"base_color", "normal", "emissive"}.issubset(presets["molten_lava"]["outputs"])
    pattern = next(node for node in presets["molten_lava"]["nodes"] if node["type"] == "lava")
    pattern["parameters"]["speed"] = float("nan")
    assert not validate_procedural_shader_graph(presets["molten_lava"])["valid"]


def test_blending_glow_into_an_opaque_or_legacy_emissive_base():
    base = surface_texture_graph(SURFACE_PRESETS["rock"])
    layer = surface_texture_graph(SURFACE_PRESETS["fire"])
    size = {"width": 53, "height": 59}
    top = render_procedural_channels(layer, **size)
    combined = render_procedural_channels(blend_procedural_layers(base, layer, mask=.5), **size)
    assert np.array_equal(combined["base_color"][..., 3], combined["opacity"])
    assert np.allclose(combined["opacity"], .5+.5*top["opacity"])
    assert np.max(combined["emissive"][..., :3]) > 0.
    base["outputs"]["emission"] = [1., 1., 1.]
    legacy = render_procedural_channels(blend_procedural_layers(base, layer), **size)
    assert "emissive" not in legacy
    assert np.allclose(legacy["emission"], top["emissive"], atol=1e-6)
