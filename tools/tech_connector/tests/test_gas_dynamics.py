"""Check the physical solution separately from the conservation audit."""

import json
import math

import pytest

from tech_connector.game_engine.runtime import scientific_simulation as science
from tech_connector.game_engine.runtime.gas_dynamics import inspect_spec, shock_tube, simulate


def sod_reference(spec):
    """Solve the expansion/contact/shock solution independently at output time.

    Both initial states are at rest. Match pressure and velocity across the
    contact by bisection on the expansion and shock curves.
    """
    gas = spec["gas"]
    gamma = gas["gamma"]
    t = spec["step"] * spec["steps"]
    rho_l, p_l = gas["left"]["density"], gas["left"]["pressure"]
    rho_r, p_r = gas["right"]["density"], gas["right"]["pressure"]
    a_l = math.sqrt(gamma*p_l/rho_l)
    lo, hi = p_r, p_l
    for _ in range(64):
        p = .5*(hi+lo)
        a = a_l*(p/p_l)**((gamma-1)/(2*gamma))
        u = 2*(a_l-a)/(gamma-1)
        jump = (gamma+1)*p + (gamma-1)*p_r
        downstream_speed = (p-p_r)*math.sqrt(2/(rho_r*jump))
        if u > downstream_speed:
            lo = p
        else:
            hi = p
    shock = math.sqrt(jump/(2*rho_r))

    def density(x):
        similarity = (x-gas["diaphragm"])/t
        if similarity <= -a_l:
            return rho_l
        if similarity < u-a:
            sound = (2*a_l-(gamma-1)*similarity)/(gamma+1)
            return rho_l*(sound/a_l)**(2/(gamma-1))
        if similarity < u:
            return rho_l*(p/p_l)**(1/gamma)
        if similarity < shock:
            return rho_r * jump/((gamma-1)*p + (gamma+1)*p_r)
        return rho_r

    return density, gas["diaphragm"] + shock*t, p


def sod_errors(spec, result):
    exact, shock_x, _ = sod_reference(spec)
    cells = result["frames"][-1]["bodies"]
    dx = spec["gas"]["length"]/len(cells)
    density_error = math.fsum(abs(row["density"]-exact(row["position"][0])) for row in cells)/len(cells)
    largest_drop = max(range(1, len(cells)), key=lambda i: cells[i-1]["pressure"]-cells[i]["pressure"])
    return density_error, abs(largest_drop*dx-shock_x)


def test_shock_and_density_converge_toward_independent_riemann_solution():
    def run(cells):
        spec = shock_tube()
        spec["gas"]["cells"] = cells
        result = simulate(spec)
        d = result["diagnostics"]
        assert result["complete"] and result["verified"]
        assert d["max_relative_energy_error"] < 1e-13
        assert d["max_relative_mass_error"] < 1e-13
        assert d["momentum_residual_kg_m_s"] < 1e-10
        assert d["refined_substeps"] > d["substeps"] > spec["steps"]
        assert d["max_cfl"] <= spec["gas"]["cfl"]
        assert d["hll_fallbacks"] == d["refined_hll_fallbacks"] == 0
        return sod_errors(spec, result), d["max_relative_state_difference"]

    (coarse, first_front), first = run(64)
    (fine, last_front), second = run(128)
    assert fine < .018 and fine < .75 * coarse
    assert last_front < first_front and last_front < 1./128.
    assert second < first


def test_stationary_contact_stays_in_place_even_for_non_aligned_diaphragm():
    spec = shock_tube()
    gas = spec["gas"]
    spec.update(step="1 ms", steps=2)
    gas.update(cells=17, length="100 cm", area="25 cm^2", diaphragm="47 cm")
    gas["right"]["pressure"] = "100 kPa"
    run = simulate(spec)
    assert run["verified"]
    assert run["frames"][0]["bodies"] == run["frames"][-1]["bodies"]
    expected_mass = .0025*(.47 + .53*.125)
    assert run["diagnostics"]["mass_kg"] == pytest.approx(expected_mass)
    assert run["frames"][0]["bodies"][0]["temperature"] == pytest.approx(1e5/287.05)


def test_reflecting_walls_supply_impulse_but_no_mass_or_work():
    spec = shock_tube()
    spec.update(mode="realtime", step=.003, steps=2)
    spec["gas"].update(cells=36)
    spec["gas"]["left"]["velocity"] = 150.
    result = simulate(spec)
    d = result["diagnostics"]
    assert d["wall_impulse_kg_m_s"] != 0.
    assert d["max_relative_energy_error"] < 1e-12
    assert d["max_relative_mass_error"] < 1e-12
    assert d["momentum_residual_kg_m_s"] < 1e-10
    assert d["external_heat_j"] == 0.


def test_strong_expansion_identifies_fallback_and_remains_positive():
    spec = shock_tube()
    spec.update(mode="realtime", step=2e-5, steps=2)
    spec["gas"]["cells"] = 40
    spec["gas"]["left"]["velocity"] = "-1 km/s"
    spec["gas"]["right"]["velocity"] = "1 km/s"
    result = simulate(spec)
    assert result["diagnostics"]["hll_fallbacks"] > 0
    assert all(c["density"] > 0. and c["pressure"] > 0. for c in result["frames"][-1]["bodies"])
    assert result["diagnostics"]["max_relative_energy_error"] < 1e-12


def test_conservation_is_insufficient_when_grid_sensitivity_exceeds_user_tolerance():
    spec = shock_tube()
    spec.update(state_tolerance=1.e-12, mode="hybrid", steps=4)
    result = simulate(spec)
    assert result["complete"] and not result["verified"]
    assert result["status"] == "tolerance_exceeded"
    assert result["diagnostics"]["max_relative_state_difference"] > spec["state_tolerance"]
    assert result["diagnostics"]["max_relative_energy_error"] < result["energy_tolerance"]


def test_preview_callbacks_and_exact_json_resume():
    spec = shock_tube()
    spec["gas"]["cells"] = 48
    check = inspect_spec(spec)
    preview = simulate(spec, until_step=0)
    assert preview["status"] == "paused" and len(preview["frames"]) == 1
    assert not preview["verified"] and preview["frames"][0]["step"] == 0
    assert 0 < check["estimated_bytes"] <= 64*1024**2
    samples, progress = [], []

    def record(frame):
        samples.append(frame["step"])
        frame["bodies"].clear()

    uninterrupted = simulate(spec, on_sample=record, progress=lambda step, total: progress.append((step, total)))
    assert len(samples) == check["estimated_frames"]
    assert progress[-1] == (spec["steps"], spec["steps"])
    assert uninterrupted["frames"][0]["bodies"] == preview["frames"][0]["bodies"]
    partial = simulate(spec, until_step=7)
    restored = json.loads(json.dumps(partial["checkpoint"]))
    resumed = simulate(spec, checkpoint=restored)
    assert resumed["frames"][-1] == uninterrupted["frames"][-1]
    with pytest.raises(ValueError):
        simulate({**spec, "step": .02}, checkpoint=restored)
    restored["frame"]["bodies"][0]["pressure"] *= 2
    with pytest.raises(ValueError):
        simulate(spec, checkpoint=restored)
    restored["checksum"] = science._digest(restored["frame"])
    with pytest.raises(ValueError):
        simulate(spec, checkpoint=restored)


def test_cancellation_during_internal_cfl_substeps():
    calls = []

    def cancel():
        calls.append(1)
        return len(calls) == 4

    with pytest.raises(InterruptedError):
        simulate(dict(shock_tube(), step=100.), cancelled=cancel)
    assert len(calls) == 4


@pytest.mark.parametrize("changes", [
    {"mode": "other"}, {"backend": "gpu"}, {"bodies": [{"name": "unexpected"}]},
    {"gravity": True}, {"memory_budget_bytes": 100}, {"steps": False}, {"step": "1 m"},
    {"step": 0}, {"sample_every": 0}, {"mass_tolerance": 0}, {"state_tolerance": -1},
])
def test_invalid_run_controls(changes):
    with pytest.raises(ValueError):
        inspect_spec({**shock_tube(), **changes})


@pytest.mark.parametrize("changes", [
    {"cells": 1}, {"cells": 2.5}, {"cells": 10**12}, {"diaphragm": 1.}, {"area": -1.},
    {"gamma": 1.}, {"cfl": .501}, {"cfl": 0.}, {"gas_constant": "300 W"}, {"boundary": "outflow"},
    {"length": "1 K"}, {"unexpected": True}, {"left": {"density": 0., "pressure": 2.}},
    {"right": {"pressure": -1., "density": 1.}}, {"left": {"pressure": 1., "temperature": 300.}},
])
def test_invalid_gas_initial_conditions(changes):
    spec = shock_tube()
    spec["gas"].update(changes)
    with pytest.raises(ValueError):
        simulate(spec, until_step=0)
