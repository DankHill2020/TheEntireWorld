"""Dimension checks exercise the same conversion and presets used by authoring."""

import math

import pytest

from tech_connector.game_engine.runtime.physical_quantities import material_presets, material_properties, si
from tech_connector.game_engine.runtime.tc_simulation_service import MATERIAL_PRESETS


@pytest.mark.parametrize("raw, dimension, expected", [
    ("1e3 km", "length", 1e6), ("2 AU", "length", 299_195_741_400.),
    ("1 ly", "length", 9_460_730_472_580_800.), ("1 pc", "length", 3.085677581491367e16),
    ("1e-3 Mpc", "length", 3.085677581491367e19), ("1 μm", "length", 1e-6),
    ("2e-3 yr", "time", 63115.2), ("15 min", "time", 900.), ("25 ms", "time", .025),
    ("1.2E3 g", "mass", 1.2), ("300 K", "temperature", 300.), ("-273.15 °C", "temperature", 0.),
    ("32 °F", "temperature", 273.15), ("-54 km/h", "velocity", -15.),
    ("980.665 cm/s²", "acceleration", 9.80665), ("1 kg m s⁻¹", "momentum", 1.),
    ("50 mm²", "area", 5e-5), ("3 L", "volume", .003), ("1.2 g/cm^3", "density", 1200.),
    ("1 atm", "pressure", 101325.), ("200 GPa", "elasticity", 2e11),
    (".5 kW/K", "conductance", 500.), ("1 mW", "power", .001), ("1 MW", "power", 1e6),
    ("1 kWh", "energy", 3.6e6), ("4.184 kJ/(kg K)", "specific_heat", 4184.),
    ("401 W/(m·K)", "thermal_conductivity", 401.), ("1 cP", "viscosity", .001),
    ("58 MS/m", "electrical_conductivity", 58e6), ("20%", "dimensionless", .2),
    ("2 ppm", "magnetic_susceptibility", 2e-6),
])
def test_si_units(raw, dimension, expected):
    assert si(raw, dimension) == pytest.approx(expected, rel=2e-15)
    assert si(expected, dimension) == expected


@pytest.mark.parametrize("raw, dimension", [
    ("10 J", "power"), ("1 W/K", "thermal_conductivity"), ("1 W/(m K)", "conductance"),
    ("2 kg", "temperature"), ("1 m s", "time"), ("12 m3", "area"), ("2 m^2^3", "volume"),
    ("-274 degC", "temperature"), (-1., "temperature"), ("1e309", "length"),
    (math.inf, "time"), (math.nan, "energy"), ("-1e-330 kg", "mass"), (True, "mass"),
    ("5*9", "mass"), (2., "banana"), ("1 kg", "banana"), ("1 °C", "power"), (None, "mass"),
])
def test_reject_wrong_dimensions_and_unrepresentable_values(raw, dimension):
    with pytest.raises(ValueError):
        si(raw, dimension)


def test_material_state_converts_derived_and_vector_quantities_without_mutating_legacy_materials():
    old = MATERIAL_PRESETS["water"]
    original = vars(old).copy()
    result = material_properties("water", {
        "mass": "1200 g", "volume": "1.2 L", "temperature": "23 °C", "pressure": "1 bar",
        "velocity": ["1 cm/s", 0, 0], "momentum": [".012 N s", 0, 0],
        "acceleration": [0, "-9.8 m/s^2", 0], "specific_heat_capacity": "4.18 kJ/kg/K",
        "thermal_conductivity": "635 mW/(m K)", "viscosity": "1 mPa s",
        "electrical_conductivity": ".1 S/m", "magnetic_susceptibility": "-9 ppm",
        "chemical_composition": {"H2O": "97%", "NaCl": ".03"}, "ionization_state": "1%",
        "melting_point": "-1 °C", "boiling_point": "101 °C", "emissivity": "95%",
    })
    assert result["density"] == old.density
    assert result["velocity"] == [.01, 0., 0.]
    assert result["momentum"] == [.012, 0., 0.]
    assert result["acceleration"] == [0., -9.8, 0.]
    assert result["specific_heat"] == 4180
    assert result["thermal_conductivity"] == pytest.approx(.635)
    assert result["chemical_composition"] == {"H2O": .97, "NaCl": .03}
    assert result["temperature"] == pytest.approx(296.15)
    assert result["viscosity"] == .001
    assert result["ionization_state"] == .01
    assert vars(old) == original


def test_authoring_presets_are_independent_including_composition():
    presets = material_presets()
    assert {row["phase"] for row in presets.values()} == {"solid", "liquid", "gas", "plasma", "astrophysical"}
    for key, row in presets.items():
        assert material_properties(key, row) == row
        assert row["specific_heat"] > 0 and row["density"] > 0
    presets["water"]["chemical_composition"].clear()
    assert material_properties("water")["chemical_composition"] == {"H2O": 1.}
    with pytest.raises(ValueError):
        material_properties("unknown_material")


@pytest.mark.parametrize("properties", [
    {"volume": 1, "mass": 1}, {"density": 0}, {"specific_heat": "2 K"},
    {"specific_heat": 1, "specific_heat_capacity": 1}, {"conductivity": 6}, {"viscosity": -1},
    {"emissivity": 1.1}, {"ionization_state": "102%"}, {"melting_point": "400 K"},
    {"velocity": [1, 2]}, {"momentum": ["1 kg", 0, 0]}, {"temperature": "-.1 K"},
    {"chemical_composition": {"ice": .5}}, {"chemical_composition": {"a": 2, "b": -1}},
])
def test_reject_invalid_state(properties):
    with pytest.raises(ValueError):
        material_properties("water", properties)
