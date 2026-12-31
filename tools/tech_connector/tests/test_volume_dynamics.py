"""Independent references and archived playback through Garden, no external model or GUI."""
from copy import deepcopy
import csv
import json
import math
import struct

import numpy as np
import pytest

from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI
from tech_connector.game_engine.runtime import scientific_simulation as science, volume_dynamics as dynamics
from tech_connector.game_engine.runtime.volume_playback import bake, compile_volume, BLOB

PRESETS = tuple(dynamics.PRESETS)


def scalar(frame, key="temperature"):
    return np.asarray(frame["volume"]["fields"][key]).reshape(frame["volume"]["shape"][::-1])


def run(api, settings):
    result = api.evaluate_scientific_simulation(spec=settings, include_frames=True)["experiment"]
    assert result["verified"], result["diagnostics"]
    return result


@pytest.mark.parametrize("name", PRESETS)
def test_non_cubic_roundtrip_resume_and_corruption(name):
    spec = science.template(name)
    spec.update(steps=7, sample_every=3)
    spec["volume"]["shape"] = [9, 8, 7]
    original = deepcopy(spec)
    graph = science.to_graph(spec)
    assert science.from_graph(graph) == spec
    result = science.simulate(spec)
    assert spec == original and result["verified"]
    assert scalar(result["frames"][0]).shape == (7, 8, 9)
    paused = science.simulate(spec, until_step=3)
    assert not paused["verified"]
    with pytest.raises(ValueError):
        bake(paused)
    checkpoint = paused["checkpoint"]
    resumed = science.simulate(spec, checkpoint=checkpoint)
    assert resumed["frames"] == result["frames"][1:]
    checkpoint["frame"]["volume"]["fields"]["temperature"][0] += 1.
    with pytest.raises(ValueError):
        science.simulate(spec, checkpoint=checkpoint)
    graph["nodes"].append(dict(id="another", operation="volume_grid", values=spec["volume"]))
    with pytest.raises(ValueError):
        science.from_graph(graph)


def cosine_reference(n):
    v = np.cos(math.tau*(np.arange(n)+.5)/n)
    return v[:, None, None]*v[None, :, None]*v[None, None, :]


def reference_errors(api, n):
    # A periodic Fourier mode has known decay under conduction and oscillates
    # at c*|k| under the linearized Euler equations. Measure the actual field.
    k = math.tau*math.sqrt(3.)
    heat = science.template("thermal_diffusion")
    heat.update(step=.00025, steps=40, sample_every=40)
    heat["volume"].update(shape=[n]*3, size=[1.]*3, thermal_conductivity=.1,
                          specific_heat=1., density=1., profile="cosine", boundary="periodic",
                          temperature_delta=100.)
    end = run(api, heat)["frames"][-1]
    mode = cosine_reference(n)
    expected = 350.+50.*mode*np.exp(-.1*k*k*.01)
    conduction = np.linalg.norm(scalar(end)-expected)/np.linalg.norm(expected-350.)
    air = science.template("gas_cloud")
    air.update(step=.00001, steps=10, sample_every=10, backend="cpu")
    air["volume"].update(shape=[n]*3, profile="cosine", boundary="periodic",
                         thermal_conductivity=0., temperature_delta=.006)
    end = run(api, air)["frames"][-1]
    rho, gas_r = 1.18, 287.05
    mean = 300.003*gas_r*rho
    amplitude = gas_r*rho*.003
    sound = math.sqrt(1.4*gas_r*300.003)
    expected = amplitude*mode*math.cos(k*sound*.0001)
    acoustic = np.linalg.norm(scalar(end, "pressure")-mean-expected)/np.linalg.norm(expected)
    return dict(heat_relative_l2=float(conduction), pressure_wave_relative_l2=float(acoustic))


def test_convergence_against_analytic_modes(tmp_path):
    api = TCEditorAPI(tmp_path)
    coarse, fine = (reference_errors(api, n) for n in (12, 24))
    assert fine["heat_relative_l2"] < min(.001, coarse["heat_relative_l2"]*.4)
    assert fine["pressure_wave_relative_l2"] < min(.10, coarse["pressure_wave_relative_l2"]*.7)


def test_three_axis_liquid_advection_and_pressure_projection(tmp_path):
    api = TCEditorAPI(tmp_path)
    s = science.template("heated_liquid")
    s.update(step=.01, steps=10, sample_every=10)
    s["volume"].update(shape=[16, 19, 18], velocity=[.25, -.12, .09], expansion=0.,
                       viscosity=0., profile="gaussian", radius=.055, center=[.5]*3)
    result = run(api, s)
    start, end = [scalar(f, "tracer") for f in result["frames"]]
    assert end.sum() == pytest.approx(start.sum(), rel=1.e-12)
    for axis, v in zip((2, 1, 0), s["volume"]["velocity"]):
        x = np.indices(start.shape)[axis]/start.shape[axis]
        assert ((end-start)*x).sum()/start.sum() == pytest.approx(v*.1, abs=1.e-6)
    warm = run(api, science.template("heated_liquid"))
    assert warm["diagnostics"]["max_divergence_per_s"] < 1.e-10
    a, b = [scalar(warm["frames"][i], "tracer") for i in (0, -1)]
    assert ((b-a)*np.indices(b.shape)[1]).sum() > 0.


def test_latent_heat_plateau_energy_and_release():
    spec = science.template("thermal_diffusion")
    spec.update(mode="realtime", step=.1, steps=1)
    spec["volume"].update(shape=[3]*3, size=[3.]*3, radius=.01, center=[.5]*3,
                          temperature_delta="100 K", thermal_conductivity=2., density=1.,
                          specific_heat=2., cfl=.8, melting_point="350 K", latent_heat="100 J/kg")
    result = science.simulate(spec)
    # Central cell loses 6*2*100*0.1 = 120 J to its six neighbours.
    # 100 J cools it to 350 K. The remaining 20 J freezes one fifth of it.
    last = result["frames"][-1]
    assert result["verified"] and result["diagnostics"]["liquid_mass_kg"] == pytest.approx(.8)
    assert scalar(last)[1, 1, 1] == 350.
    assert scalar(last)[0, 1, 1] == 310.
    assert scalar(last, "solid_fraction")[1, 1, 1] == pytest.approx(.2)
    assert result["diagnostics"]["energy_j"] == pytest.approx(26*600+900)


@pytest.mark.parametrize("name", PRESETS)
def test_uniform_control_and_invalid_inputs(name):
    s = science.template(name)
    s.update(steps=3, sample_every=2)
    s["volume"].update(shape=[4, 6, 5], profile="uniform", temperature_delta=0.)
    result = science.simulate(s)
    assert result["verified"]
    assert np.allclose(scalar(result["frames"][-1]), 300.)
    with pytest.raises(InterruptedError):
        science.simulate(s, cancelled=lambda: True)
    for invalid in ({"cfl": 1.1}, {"density": -1.}, {"shape": [4, 2, 9]}, {"source": {}},
                    {"temperature": 0.}, {"temperature_delta": "5 m"}, {"temperature": float("nan")}):
        with pytest.raises(ValueError):
            science.inspect_spec({**s, "volume": {**s["volume"], **invalid}})
    with pytest.raises(ValueError, match="estimate"):
        science.inspect_spec({**s, "memory_budget_bytes": 250})


def test_grid_export_and_linear_playback(tmp_path):
    s = science.template("heated_liquid")
    s.update(steps=5, sample_every=3)
    s["volume"]["shape"] = [7, 6, 5]
    result = science.simulate(s)
    for ext in ("csv", "json", "vtk"):
        science.export_data(result, tmp_path/f"grid.{ext}")
    with (tmp_path/"grid.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 3*210
    assert float(rows[1]["x_m"]) == pytest.approx(1.5/7)
    assert "DIMENSIONS 7 6 5" in (tmp_path/"grid.vtk").read_text()
    assert json.loads((tmp_path/"grid.json").read_text())["frames"] == result["frames"]
    metadata, blob = bake(result, channel="tracer", value_range=(0, 1), playback_seconds=3.)
    assert struct.unpack_from("<8s4I", blob) == (b"TCVOL2\0\0", 7, 6, 5, 3)
    assert struct.unpack_from("<3f", blob, 24) == pytest.approx((0., 1.8, 3.))
    values = np.frombuffer(blob, dtype="<f4", offset=36).reshape(3, 2, 5, 6, 7)
    for i, frame in enumerate(result["frames"]):
        assert np.allclose(values[i, 0], scalar(frame, "tracer"))
    with pytest.raises(ValueError):
        compile_volume(metadata, {BLOB: blob[:-1]}, tmp_path/"test.tcruntime")
    with pytest.raises(ValueError):
        bake(result, channel="missing")
    with pytest.raises(ValueError):
        bake(result, value_range=(1., 0.))


def test_level_package_relocation_and_replacement(tmp_path):
    from tech_connector.game_engine.runtime.tc_player_build_service import (
        compile_tcscene_for_runtime, _collect_player_assets, validate_packaged_assets,
    )
    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Level", folder="Assets/Levels")
    graph = api.create_scientific_simulation("Solid", science.template("thermal_diffusion"))
    key = level.asset_id
    receipt = api.bake_scientific_volume(key, graph["asset_id"], playback_seconds=2.)
    assert receipt["samples"] == 7
    with pytest.raises(ValueError, match="confirm|Confirm"):
        api.bake_scientific_volume(key, "")
    directory = tmp_path/"Package"
    manifest = directory/"Content"/"main.tcruntime"
    compile_tcscene_for_runtime(receipt["path"], manifest)
    _collect_player_assets(manifest, directory)
    directory.rename(tmp_path/"Moved")
    output = tmp_path/"Moved"
    path = output/"Content"/"main.tcruntime"
    assert "volume_"+receipt["sha256"] in validate_packaged_assets(path, output)["verified_assets"]
    api.bake_scientific_volume(key, "", replace_existing=True)
    _, _, blobs, world = api.level_authoring._load(key)
    assert "scientific_volume" not in world and BLOB not in blobs


def test_transport_uses_different_geometry_and_original_fields_unchanged():
    from tech_connector.game_engine.runtime.volume_playback import fit_target

    spec = science.template("gas_cloud")
    spec.update(steps=3, sample_every=2)
    spec["volume"]["shape"] = [9, 12, 8]
    result = science.simulate(spec)
    original = deepcopy(result)
    target = dict(kind="static", asset_id="polygon", clip="", time_s=0.,
                  vertices=[[0., 0., 0.], [2., 0., 0.], [1., 1., 0.]], triangles=[[0, 1, 2]])
    info, blob = bake(result, playback_seconds=.25, target=target, form_seconds=2.)
    assert info["samples"] == 15
    times = np.frombuffer(blob, dtype="<f4", count=15, offset=24)
    assert times[-1] == 2.25 and np.all(np.diff(times) > 0.)
    planes = np.frombuffer(blob, dtype="<f4", offset=84).reshape(15, 2, -1)
    assert np.isfinite(planes).all()
    assert np.array_equal(planes[-1, 0], fit_target(target, info["shape"], info["size"]))
    assert np.any(planes[8, 0] > np.maximum(planes[2, 0], planes[-1, 0])+.001)
    assert result == original
    with pytest.raises(ValueError, match="target mesh"):
        bake(result, form_seconds=1.)
    with pytest.raises(ValueError, match="empty"):
        bake(result, form_seconds=1., target=target, value_range=(999., 1000.))


def test_shared_editor_tools_mesh_to_field_and_back(tmp_path):
    from tech_connector.game_engine.integration.native_editor_operation_service import execute_native_editor_operation
    from tech_connector.game_engine.runtime.tc_player_build_service import compile_tcscene_for_runtime
    from tech_connector.services import engine_editor_operation_service as editor

    api = TCEditorAPI(tmp_path)
    level = api.create_asset("tc.level", "Study", folder="Assets/Levels").asset_id
    path = tmp_path/"pyramid.obj"
    path.write_text("v 0 0 0\nv 0.1 0 0\nv 0 0.1 0\nv 0 0 0.1\nf 1 3 2\nf 1 2 4\nf 2 3 4\nf 3 1 4\n")
    source = api.import_asset(path, type_id="tc.static_mesh").asset_id
    before = api.database.asset(source).source_path.read_bytes()
    spec = science.template("thermal_diffusion")
    spec.update(steps=4, sample_every=2)
    spec["volume"].update(temperature_delta=-100., temperature=400., melting_point=350., latent_heat=1000.)
    seeded = editor.call_scientific_volume_from_mesh(project_root=str(tmp_path), mesh_asset_id=source, spec=spec)
    assert seeded["occupied_cells"] > 0 and "source" not in spec["volume"]
    graph = api.create_scientific_simulation("Thermal", seeded["spec"])["asset_id"]
    result = api.execute_simulation_asset(graph)["experiment"]
    assert result["verified"]
    assert result["diagnostics"]["solid_mass_kg"] > 0
    for method, kwargs in (
        ("place_mesh_effect", dict(mesh_asset_id=source, name="Reform",
                                   stages=[dict(kind="melt", amount=.75, duration=1., hold=.25, return_duration=1.)])),
        ("bake_scientific_volume", dict(simulation_asset_id=graph, channel="solid_fraction",
                                        playback_seconds=.6, target_mesh_asset_id=source, form_seconds=1.)),
    ):
        response = execute_native_editor_operation(str(tmp_path), api.database, "native."+method,
                                                   dict(level_asset_id=level, **kwargs))
        assert response["verified"] and response["undo_available"]
    assert api.database.asset(source).source_path.read_bytes() == before
    target = api.database.asset(level).source_path
    manifest = compile_tcscene_for_runtime(target, tmp_path/"out"/"level.tcruntime").runtime_manifest
    text = manifest.read_text()
    assert "SCIENTIFIC_VOLUME\t" in text and "MESHDEFORMERS\tReform\tmelt" in text and "\treform\t" in text
    saved = target.read_bytes()
    with pytest.raises(ValueError):
        api.place_mesh_effect(level, source, "Reform", [{"kind":"melt", "amount":.7}])
    assert target.read_bytes() == saved
