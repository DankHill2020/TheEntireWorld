"""Behavioral checks against independent limits, not image appearance or tool receipts."""

import json
import math
from copy import deepcopy

import pytest

from tech_connector.game_engine.assets.editor_python_api import open_editor_api
from tech_connector.game_engine.integration.native_editor_operation_service import (
    execute_native_editor_operation, native_editor_operation_from_text,
)
from tech_connector.game_engine.runtime import scientific_simulation as science
from tech_connector.services import engine_editor_operation_service as editor


@pytest.mark.parametrize("name", science.templates())
def test_physical_trajectory_restarts_without_changing_samples(name):
    spec = science.template(name)
    initial = deepcopy(spec)
    run = science.simulate(spec)
    assert spec == initial
    assert run["verified"] and run["complete"]
    sample = len(run["frames"])//2
    state = json.loads(json.dumps(science.checkpoint_at(run, sample)))
    resumed = science.simulate(spec, checkpoint=state)
    assert resumed["frames"] == run["frames"][sample:]
    assert science.from_graph(science.to_graph(spec)) == spec


def test_two_body_orbit_returns_to_start_and_converges_quadratically():
    spec = science.template("orbit")
    errors = []
    for steps in [360, 720, 1440]:
        run = science.simulate(dict(spec, steps=steps, step=spec["step"]*1440/steps))
        start, end = [frame["bodies"] for frame in [run["frames"][0], run["frames"][-1]]]
        errors.append(math.dist(start[1]["position"], end[1]["position"])/math.hypot(*start[1]["position"]))
        initial_p = math.hypot(*start[1]["velocity"])*start[1]["mass"]
        assert run["diagnostics"]["momentum_residual_kg_m_s"] < 1.e-12*initial_p
    assert errors[2] < 5.e-5
    assert 3.99 < errors[0]/errors[1] < 4.01
    assert 3.99 < errors[1]/errors[2] < 4.01
    assert run["diagnostics"]["max_relative_energy_error"] < 1.e-9


def test_gravity_accelerates_all_three_bodies_from_the_same_state():
    bodies = [{"name": str(i), "position": [i, 0, 0], "mass": "2 kg"} for i in (-1, 0, 1)]
    run = science.simulate(dict(gravity=True, step=.1, steps=4, bodies=bodies))
    left, middle, right = run["frames"][0]["bodies"]
    assert left["acceleration"][0] == pytest.approx(6.67430e-11 * 2 * 1.25, abs=1.e-22)
    assert middle["acceleration"] == [0, 0, 0]
    assert right["acceleration"][0] == -left["acceleration"][0]
    assert run["frames"][-1]["diagnostics"]["momentum_kg_m_s"] == [0., 0., 0.]


@pytest.mark.parametrize("vx", [0., 7.5])
def test_uniform_gravity_is_independent_of_reference_origin_and_sample_interval(vx):
    spec = dict(step="10 ms", steps=300, sample_every=100, acceleration=[0., -9.80665, 0.],
                bodies=[dict(name="Free fall", mass="5 kg", position=[0., 100., 0.], velocity=[vx, 0., 0.])])
    run = science.simulate(dict(spec, origin=["1 pc", "3 au", "2 km"]))
    assert run["verified"]
    assert run["frames"] == science.simulate(spec)["frames"]
    end = run["frames"][-1]["bodies"][0]
    assert end["position"] == pytest.approx([vx*3, 100-.5*9.80665*9, 0.], abs=1.e-10)
    assert end["velocity"] == pytest.approx([vx, -9.80665*3, 0.], abs=1.e-10)


def test_coupled_orbit_absorbed_flux_changes_with_actual_distance():
    spec = science.template("irradiated_orbit")
    run = science.simulate(spec)
    heat = []
    for frame in run["frames"]:
        a, b = frame["bodies"]
        expected = 3.828e26 * 100 / (4*math.pi*math.dist(a["position"], b["position"])**2)
        assert b["absorbed_power_w"] == pytest.approx(expected, rel=1.e-12)
        heat.append(b["absorbed_power_w"])
    assert 3.4 < max(heat)/min(heat) < 3.5
    assert run["frames"][-1]["bodies"][1]["temperature"] > 260
    assert run["diagnostics"]["max_relative_state_difference"] < 1.e-5


def test_conduction_with_independently_known_solution():
    run = science.simulate(science.template("heat_exchange"))
    for frame in run["frames"]:
        hot, cold = frame["bodies"]
        expected = 50*math.exp(-2*10/500*frame["time_s"])
        assert hot["temperature"] == pytest.approx(350+expected, abs=1.e-6)
        assert cold["temperature"] == pytest.approx(350-expected, abs=1.e-6)


@pytest.mark.parametrize("key, value", [
    ("step", "2 kg"), ("step", 0), ("steps", True), ("sample_every", -2), ("step", float("nan")),
    ("mode", "guessed"), ("backend", "gpu"), ("memory_budget_bytes", 512), ("origin", [1, 2]),
    ("adaptive", "off"), ("energy_tolerance", 0), ("gravity", "yes"), ("unknown_solver", True),
])
def test_rejects_invalid_requests_instead_of_substituting_defaults(key, value):
    with pytest.raises(ValueError):
        science.simulate({**science.template("binary_star"), key: value})


def test_pause_cancel_and_reject_stale_or_modified_checkpoints():
    spec = science.template("heated_rod")
    ticks = []
    with pytest.raises(InterruptedError):
        science.simulate(spec, progress=lambda i, n: ticks.append(i), cancelled=lambda: len(ticks) > 9)
    assert ticks == list(range(10))
    run = science.simulate(spec, until_step=40)
    assert not run["verified"] and run["status"] == "paused"
    checkpoint = run["checkpoint"]
    with pytest.raises(ValueError):
        science.simulate(dict(spec, step=.5), checkpoint=checkpoint)
    checkpoint["frame"]["bodies"][0]["temperature"] += .01
    with pytest.raises(ValueError):
        science.simulate(spec, checkpoint=checkpoint)


def test_energy_balance_alone_cannot_qualify_inaccurate_coarse_orbit():
    spec = science.template("orbit")
    spec.update(step=spec["step"]*4, steps=360)
    run = science.simulate(spec)
    errors = run["diagnostics"]
    assert errors["max_relative_energy_error"] < run["energy_tolerance"]
    assert errors["max_relative_state_difference"] > run["state_tolerance"]
    assert run["status"] == "tolerance_exceeded" and not run["verified"]


def test_editor_authoring_save_reload_and_shared_tool_resume_with_checked_inputs(tmp_path):
    root = str(tmp_path)
    api = open_editor_api(root)

    def call(operation, **params):
        return execute_native_editor_operation(root, api.database, "native."+operation, params)

    spec = editor.call_available_scientific_simulations(project_root=root, preset_id="heat_exchange")["spec"]
    created = call("create_scientific_simulation", name="Conduct", spec=spec)
    ref = created["result"]["asset_id"]
    assert created["verified"] and created["undo_available"]
    readback = editor.call_inspect_scientific_simulation(project_root=root, asset_id=ref)
    assert readback["spec"] == spec
    assert not api.validate_simulation_asset(ref)
    artifact = api.cook_simulation_asset(ref)
    assert artifact is not None
    stop = call("evaluate_scientific_simulation", asset_id=ref, until_step=80)["result"]["experiment"]
    assert stop["status"] == "paused" and not stop["verified"]
    reply = editor.call_evaluate_scientific_simulation(
        project_root=root, asset_id=ref, checkpoint=stop["checkpoint"])["experiment"]
    assert reply["verified"] and reply["complete"]
    assert reply["checkpoint"] == api.execute_simulation_asset(ref)["experiment"]["checkpoint"]
    # A stale revision or a link to a missing body cannot damage the saved experiment.
    with pytest.raises(ValueError):
        api.update_scientific_simulation(ref, spec, expected_experiment="old")
    bad = deepcopy(spec)
    bad["thermal_links"][0]["b"] = "missing"
    with pytest.raises(ValueError):
        api.update_scientific_simulation(ref, bad)
    assert api.inspect_scientific_simulation(ref)["spec"] == spec
    receipt = call("update_scientific_simulation", asset_id=ref,
                   expected_experiment=readback["experiment"], spec=science.template("orbit"))
    assert receipt["verified"] and receipt["undo_available"]
    assert api.inspect_scientific_simulation(ref)["spec"] == science.template("orbit")


def test_unknown_nodes_and_partial_graphs_cannot_be_mistaken_for_a_successful_run():
    graph = science.to_graph(science.template("projectile"))
    graph["nodes"].append(dict(id="extra", operation="unsupported", values={}))
    with pytest.raises(ValueError):
        science.from_graph(graph)


def test_tool_discovery_offers_inspection_without_implied_writes():
    assert native_editor_operation_from_text("Show heat transfer options") == "native.available_scientific_simulations"
    assert native_editor_operation_from_text("Simulate an N-body experiment") == "native.evaluate_scientific_simulation"
    assert native_editor_operation_from_text("Inspect a scientific simulation asset") == "native.inspect_scientific_simulation"


@pytest.mark.parametrize("mode", science.MODES)
def test_mode_keeps_initial_state_and_explicit_accuracy(mode):
    spec = dict(science.template("projectile"), mode=mode, energy_tolerance=1.e-8)
    result = science.simulate(spec)
    assert result["mode"] == mode and result["energy_tolerance"] == 1.e-8
    assert result["frames"][0]["bodies"][0]["velocity"] == [4., 12., 0.]
    assert ("refinement" in result["frames"][0]) == (mode == "scientific")
    assert result["verified"]


def test_unsupported_physics_and_disconnected_lights_are_rejected():
    spec = science.template("irradiated_orbit")
    del spec["bodies"][0]["luminosity"]
    with pytest.raises(ValueError):
        science.initial_frame(spec)
    with pytest.raises(ValueError):
        science.inspect_spec(dict(science.template("orbit"), steps=2**54, sample_every=2**54))


def test_incorrect_units_cannot_overwrite_graph_and_solver_failure_is_not_verified(tmp_path):
    api = open_editor_api(tmp_path)
    spec = science.template("orbit")
    spec.update(step=spec["step"]*4, steps=360)
    saved = api.create_scientific_simulation("Pair", spec)
    bad = deepcopy(spec)
    bad["bodies"][1]["position"][0] = "2 s"
    with pytest.raises(ValueError):
        api.update_scientific_simulation(saved["asset_id"], bad)
    run = api.execute_simulation_asset(saved["asset_id"])
    assert run["status"] == "tolerance_exceeded" and not run["experiment"]["verified"]
    assert run["experiment"]["definition"] == spec


def test_cache_and_export_roundtrip(tmp_path):
    run = science.simulate(science.template("orbit"), until_step=12)
    for ext in ("json", "csv", "vtk"):
        target = tmp_path / f"trajectory.{ext}"
        science.export_data(run, target)
        assert target.stat().st_size > 0
    assert json.loads((tmp_path / "trajectory.json").read_text()) == run
    assert len((tmp_path / "trajectory.csv").read_text().splitlines()) == 7
    assert "POINTS 2 double" in (tmp_path / "trajectory.vtk").read_text()
