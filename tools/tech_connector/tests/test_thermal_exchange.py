"""Check heat exchange against analytical solutions, without a rendering backend."""

import math

import pytest

from tech_connector.game_engine.runtime.thermal_exchange import ThermalNetwork


def test_unequal_heat_capacity_exponential_equilibration_and_restart():
    net = ThermalNetwork([
        {"name": "hot", "temperature": 500., "mass": "2 kg"},
        {"name": "cold", "temperature": 250., "mass": 1.},
    ], [{"a": "hot", "b": "cold", "conductance": "100 W/K"}])
    equilibrium = (1000*500+500*250)/1500
    initial = net.thermal_energy()
    checkpoint = net.temperatures.copy()
    assert net.stable_step() == pytest.approx(1.25)
    assert net.step(3.) == 0.
    expected_difference = 250 * math.exp(-100*(1/1000+1/500)*3)
    assert net.temperatures == pytest.approx([equilibrium + expected_difference / 3,
                                              equilibrium - 2 * expected_difference / 3], abs=1e-6)
    assert net.thermal_energy() == pytest.approx(initial, abs=5e-10)
    run = net.temperatures.copy()
    net.temperatures = checkpoint
    net.step(3.)
    assert net.temperatures == run
    net.step(120.)
    assert net.temperatures == pytest.approx([equilibrium]*2, abs=1e-9)


def test_interface_conductance_uses_both_layers_and_matches_specified_conductance():
    bodies = [{"name": "left", "temperature": 200., "properties": {"thermal_conductivity": 10.}},
              {"name": "right", "temperature": 400., "properties": {"thermal_conductivity": 30.}}]
    # Two 5 mm thick layers in series, total area 100 cm², harmonic mean k=15.
    contact = {"a": "left", "b": "right", "length": "1 cm", "area": "100 cm²"}
    nets = [ThermalNetwork(bodies, [c]) for c in [
        contact, {**contact, "thermal_conductivity": "15 W/(m K)"},
        {"a": "right", "b": "left", "conductance": 15.},
    ]]
    for network in nets:
        network.step(5.)
    for other in nets[1:]:
        assert other.temperatures == pytest.approx(nets[0].temperatures, abs=1e-12)


def test_neumann_rod_mode_matches_discrete_laplacian():
    cells = 12
    mode = [math.cos(math.pi * (i+.5) / cells) for i in range(cells)]
    bodies = [{"name": str(i), "mass": ".1 kg", "material": "copper",
               "temperature": 300 + 80*v} for i, v in enumerate(mode)]
    links = [{"a": str(i), "b": str(i+1), "conductance": 4.} for i in range(cells-1)]
    net = ThermalNetwork(bodies, links)
    before = net.thermal_energy()
    for _ in range(240):
        assert net.step(1.) == 0.
    decay = math.exp(-4 * (4/38.5) * math.sin(math.pi/(2*cells))**2 * 240)
    assert net.temperatures == pytest.approx([300 + 80*v*decay for v in mode], abs=2e-8)
    assert net.thermal_energy() == pytest.approx(before, abs=1e-9)


def test_exact_equilibrium_step_over_stellar_timescales():
    net = ThermalNetwork([{"name": "A"}, {"name": "B"}], [{"a": "A", "b": "B", "conductance": 100}])
    assert net.step(1e12) == 0.
    assert net.temperatures == [293.15, 293.15]


def test_constant_power_and_radiation_are_opt_in():
    net = ThermalNetwork([{"name": "source", "mass": "250 g", "power": ".125 kW"},
                          {"name": "isolated", "temperature": 1000}], ambient_temperature=0.)
    initial = net.thermal_energy()
    assert math.isinf(net.stable_step())
    assert net.step(10.) == 1250.
    assert net.thermal_energy() - initial == pytest.approx(1250.)
    assert net.temperatures == pytest.approx([303.15, 1000.])


def test_transient_external_power_is_integrated_once_and_never_overwrites_authored_power():
    net = ThermalNetwork([{"name": "sunlit", "power": 100., "temperature": 300.}, {"name": "shadow"}])
    before = net.thermal_energy()
    assert net.step(2., extra_power=[400., 0.]) == 1000.
    assert net.temperatures == [302., 293.15]
    assert net.thermal_energy() - before == pytest.approx(1000.)
    for invalid in ([], [1], [math.inf, 1.], [False, 1.], [-1.e9, 0.], [1., "1 J"]):
        with pytest.raises(ValueError):
            net.step(1., extra_power=invalid)
        assert net.temperatures == [302., 293.15]
    assert net.step(1.) == 100.
    assert net.temperatures == pytest.approx([302.2, 293.15])


def test_transient_source_works_on_inactive_network_and_with_coupled_boundaries():
    isolated = ThermalNetwork([{"name": "rock", "temperature": 300.}])
    assert isolated.step(2., [500.]) == 1000.
    assert isolated.temperatures == [302.]
    assert isolated.step(2.) == 0.
    base = [{"name": "A", "mass": 1., "radiating_area": .1, "power": 1.},
            {"name": "B", "mass": .5, "radiating_area": .2}]
    links = [{"a": "A", "b": "B", "conductance": 100.}]
    transient = ThermalNetwork(base, links, 0.)
    reference = ThermalNetwork([{**base[0], "power": 41.}, {**base[1], "power": 15.}], links, 0.)
    assert transient.step(10., [40., 15.]) == reference.step(10.)
    assert transient.temperatures == reference.temperatures
    restored = transient.temperatures.copy()
    with pytest.raises(ValueError):
        transient.step(1., [-1.e10, 0.])
    assert transient.temperatures == restored
    expected = ThermalNetwork(base, links, 0.)
    expected.temperatures = restored
    assert transient.step(1.) == expected.step(1.)
    assert transient.temperatures == expected.temperatures


def test_blackbody_in_vacuum_converges_and_accounts_for_external_heat():
    def cooling():
        return ThermalNetwork([{"name": "source", "temperature": 1000., "radiating_area": "1 m²",
                                "properties": {"emissivity": "100%"}}], ambient_temperature=0.)

    # C dT/dt = -sigma A T^4, exact solution using NIST 2022 value independently.
    exact = (1000.**-3 + 3*5.670374419e-8*10/500)**(-1/3)
    errors = []
    for steps in (1, 1000):
        net = cooling()
        start = net.thermal_energy()
        loss = math.fsum(net.step(10./steps) for _ in range(steps))
        assert loss < 0.
        assert loss == pytest.approx(net.thermal_energy() - start, abs=2e-8)
        errors.append(abs(net.temperatures[0] - exact))
    assert errors[1] < errors[0] < 1e-7


def test_mixed_boundary_power_radiation_and_conduction_share_one_timestep():
    hot = {"name": "A", "temperature": 300, "power": "100 W", "radiating_area": "400 cm^2"}
    cold = {"name": "B", "temperature": 250, "radiating_area": .05}
    net = ThermalNetwork([hot, cold], [{"a": "A", "b": "B", "conductance": 8}], 400.)
    start = net.thermal_energy()
    energy = net.step(15.)
    assert energy > 1500.
    assert net.thermal_energy() - start == pytest.approx(energy, abs=1e-8)
    assert net.temperatures[1] > 250.
    assert net.temperatures[0] > net.temperatures[1]


def test_reject_invalid_step_without_mutating_previous_state():
    net = ThermalNetwork([{"name": "A", "temperature": 3., "power": -1500., "radiating_area": .1}],
                         ambient_temperature=0.)
    for dt in (-1., 0., math.nan, math.inf, 2.):
        with pytest.raises(ValueError):
            net.step(dt)
        assert net.temperatures == [3.]
    net.temperatures = []
    with pytest.raises(ValueError):
        net.stable_step()


@pytest.mark.parametrize("bad", [
    {"conductance": -1}, {"conductance": "20 W/(m K)"}, {"conductance": 1, "area": 2},
    {"conductance": 10, "b": "A"}, {"conductance": 10, "b": "missing"},
    {"area": 2, "length": 0}, {"area": "4 m", "length": 1}, {"area": 2},
    {"area": 2, "length": 1, "conductivity": -1}, {"area": 2, "length": 1, "unknown": 3},
])
def test_reject_malformed_thermal_interfaces(bad):
    with pytest.raises(ValueError):
        ThermalNetwork([{"name": "A"}, {"name": "B"}], [{"a": "A", "b": "B", **bad}])


@pytest.mark.parametrize("bad", [
    {"name": "A"}, {"name": ""}, {"temperature": "-1 K"}, {"mass": 0},
    {"power": "20 J"}, {"radiating_area": "-.1 m²"}, {"material": "missing"},
    {"mass": 2, "properties": {"mass": 1}}, {"mass": 1, "properties": {"volume": "1 m³"}},
])
def test_reject_invalid_body(bad):
    with pytest.raises(ValueError):
        ThermalNetwork([{"name": "A"}, {"name": "B", **bad}])
