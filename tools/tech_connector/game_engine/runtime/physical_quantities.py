"""Convert authored scientific quantities to SI and resolve physical material presets.

Presets are constant, illustrative parameters, not reference property tables.
In particular, the cloud and plasma presets do not model an equation of state,
ionization kinetics or radiative transport. Rendering materials are independent.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from copy import deepcopy
from numbers import Real
from typing import Any

from .tc_simulation_service import MATERIAL_PRESETS


# JPL astrodynamic parameters (https://ssd.jpl.nasa.gov/astro_par.html).
_AU = 149_597_870_700.0
_YEAR = 365.25 * 86_400.0
_PARSEC = _AU * (648_000.0 / math.pi)
_NUMBER = re.compile(r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)\s*(.*)")
_SUPERSCRIPTS = str.maketrans("²³¹⁻·⋅µ", "231-**μ")

# Symbols are case sensitive (mW vs MW). Only explicitly supported products are
# accepted. Never evaluate user-authored units as expressions.
_UNITS = {
    "length": {
        "m": 1., "meter": 1., "meters": 1., "metre": 1., "metres": 1.,
        "mm": 1e-3, "cm": 1e-2, "μm": 1e-6, "um": 1e-6, "nm": 1e-9,
        "km": 1e3, "kilometers": 1e3, "kilometres": 1e3,
        "AU": _AU, "au": _AU, "astronomical*unit": _AU, "astronomical*units": _AU,
        "ly": 299_792_458. * _YEAR, "light-year": 299_792_458. * _YEAR,
        "light-years": 299_792_458. * _YEAR, "light*year": 299_792_458. * _YEAR,
        "light*years": 299_792_458. * _YEAR, "pc": _PARSEC, "parsec": _PARSEC,
        "parsecs": _PARSEC, "kpc": _PARSEC*1e3, "Mpc": _PARSEC*1e6,
    },
    "mass": {"kg": 1., "kilograms": 1., "kilogram": 1., "mg": 1e-6, "g": 1e-3,
             "t": 1e3, "tonne": 1e3, "M_sun": 1.98847e30, "Msun": 1.98847e30,
             "M☉": 1.98847e30, "M_earth": 5.9722e24},
    "time": {"s": 1., "sec": 1., "second": 1., "seconds": 1., "μs": 1e-6, "us": 1e-6,
             "ms": 1e-3, "ns": 1e-9, "min": 60., "h": 3600., "hr": 3600.,
             "d": 86400., "day": 86400., "days": 86400., "yr": _YEAR,
             "year": _YEAR, "years": _YEAR, "kyr": _YEAR*1e3, "Myr": _YEAR*1e6},
    "velocity": {"m/s": 1., "m*s-1": 1., "km/s": 1e3, "km/h": 1./3.6, "cm/s": 1e-2,
                 "AU/yr": _AU/_YEAR, "AU/d": _AU/86400.},
    "acceleration": {"m/s2": 1., "m*s-2": 1., "km/s2": 1e3, "cm/s2": .01, "g0": 9.80665},
    "momentum": {"kg*m/s": 1., "kg*m*s-1": 1., "N*s": 1., "g*m/s": 1e-3},
    "temperature": {"K": 1., "kelvin": 1., "Kelvin": 1., "°C": 1., "degC": 1.,
                    "°F": 5./9., "degF": 5./9.},
    "power": {"W": 1., "mW": 1e-3, "kW": 1e3, "MW": 1e6, "GW": 1e9, "J/s": 1.},
    "area": {"m2": 1., "mm2": 1e-6, "cm2": 1e-4, "km2": 1e6},
    "volume": {"m3": 1., "mm3": 1e-9, "cm3": 1e-6, "km3": 1e9,
               "L": 1e-3, "l": 1e-3, "mL": 1e-6},
    "conductance": {"W/K": 1., "W*K-1": 1., "mW/K": 1e-3, "kW/K": 1e3},
    "energy": {"J": 1., "joule": 1., "joules": 1., "kJ": 1e3, "MJ": 1e6,
               "GJ": 1e9, "mJ": 1e-3, "Wh": 3600., "kWh": 3.6e6, "eV": 1.602176634e-19},
    "pressure": {"Pa": 1., "pascal": 1., "pascals": 1., "hPa": 1e2, "kPa": 1e3,
                 "MPa": 1e6, "GPa": 1e9, "atm": 101325., "bar": 1e5, "N/m2": 1.},
    "density": {"kg/m3": 1., "kg*m-3": 1., "g/cm3": 1e3, "g/mL": 1e3, "kg/L": 1e3,
                "g/L": 1., "g/m3": 1e-3},
    "specific_heat": {"J/(kg*K)": 1., "J/kg/K": 1., "J/kg*K": 1., "J*kg-1*K-1": 1.,
                      "kJ/(kg*K)": 1e3, "kJ/kg/K": 1e3, "J/(g*K)": 1e3, "J/g/K": 1e3},
    "thermal_conductivity": {"W/(m*K)": 1., "W/m/K": 1., "W/m*K": 1., "W*m-1*K-1": 1.,
                             "kW/(m*K)": 1e3, "mW/(m*K)": 1e-3},
    "viscosity": {"Pa*s": 1., "mPa*s": 1e-3, "cP": 1e-3, "kg/(m*s)": 1.},
    "electrical_conductivity": {"S/m": 1., "mS/m": 1e-3, "kS/m": 1e3, "MS/m": 1e6},
    "specific_energy": {"J/kg": 1., "kJ/kg": 1000.},
    "temperature_difference": {"K": 1., "mK": 1.e-3},
    "expansion": {"1/K": 1., "K-1": 1.},
    "dimensionless": {"1": 1., "%": .01, "ppm": 1e-6},
}

_PROPERTY_DIMENSIONS = {
    "elasticity": "pressure",  # Young's modulus, not coefficient of restitution.
    "emissivity": "dimensionless",
    "magnetic_susceptibility": "dimensionless",
    "ionization_state": "dimensionless",  # Fraction ionized.
    "melting_point": "temperature",
    "boiling_point": "temperature",
    "specific_heat_capacity": "specific_heat",
    "thermal_conductance": "conductance",
    "dynamic_viscosity": "viscosity",
}


def si(value: Any, dimension: str) -> float:
    """Return a finite SI scalar. Bare numbers are SI. Temperature is absolute."""
    if not isinstance(dimension, str):
        raise ValueError("Specify a physical dimension.")
    dimension = _PROPERTY_DIMENSIONS.get(dimension, dimension)
    if dimension not in _UNITS:
        raise ValueError(f"Unknown physical dimension {dimension!r}.")
    if isinstance(value, str):
        match = _NUMBER.fullmatch(value.strip())
        if not match:
            raise ValueError(f"Expected a number and optional {dimension} unit, got {value!r}.")
        number, unit = match.groups()
        unit = re.sub(r"\s*([*/])\s*", r"\1", unit.translate(_SUPERSCRIPTS))
        unit = re.sub(r"\s+", "*", re.sub(r"\^(-?[123])", r"\1", unit))
        if unit and unit not in _UNITS[dimension]:
            raise ValueError(f"Unsupported {dimension} unit in {value!r}.")
        raw = float(number)
        if unit in ("°C", "degC"):
            result = raw + 273.15
        elif unit in ("°F", "degF"):
            result = (raw + 459.67) * (5./9.)
        else:
            result = raw * _UNITS[dimension].get(unit, 1.)
            if result == 0. and (raw != 0. or re.search("[1-9]", re.split("[Ee]", number)[0])):
                raise ValueError(f"Quantity underflows SI precision: {value!r}.")
    elif isinstance(value, Real) and not isinstance(value, bool):
        try:
            result = float(value)
        except OverflowError as exc:
            raise ValueError(f"Value exceeds finite {dimension} range.") from exc
    else:
        raise ValueError(f"Expected a real {dimension} value.")
    if not math.isfinite(result) or (dimension == "temperature" and result < 0.):
        raise ValueError(f"Expected finite {dimension} within its physical range.")
    return result

# The older SimulationMaterial.temperature is in Celsius and its viscosity
# drives a particle solver. Reuse shared bulk densities only, without mutating
# those materials or interpreting solver coefficients as SI transport data.
_PRESETS = {
    "steel": dict(phase="solid", density=MATERIAL_PRESETS["metal"].density, specific_heat=500.,
                  thermal_conductivity=50., emissivity=.8, elasticity=200e9,
                  electrical_conductivity=6e6, melting_point=1723.15),
    "aluminum": dict(phase="solid", density=2700., specific_heat=900.,
                     thermal_conductivity=237., emissivity=.1, elasticity=69e9,
                     electrical_conductivity=35e6, melting_point=933.47, boiling_point=2792.),
    "copper": dict(phase="solid", density=8960., specific_heat=385., thermal_conductivity=401.,
                   emissivity=.05, elasticity=110e9, electrical_conductivity=58e6,
                   melting_point=1357.77, boiling_point=2835.),
    "glass": dict(phase="solid", density=MATERIAL_PRESETS["glass"].density, specific_heat=840.,
                  thermal_conductivity=1., emissivity=.9),
    "rock": dict(phase="solid", density=2700., specific_heat=790., thermal_conductivity=2.5,
                 emissivity=.9),
    "water": dict(phase="liquid", density=MATERIAL_PRESETS["water"].density, specific_heat=4184.,
                  thermal_conductivity=.6, emissivity=.96, viscosity=.001,
                  chemical_composition={"H2O": 1.}, melting_point=273.15, boiling_point=373.15),
    "air": dict(phase="gas", density=1.204, specific_heat=1005., thermal_conductivity=.026,
                emissivity=0., viscosity=1.81e-5, pressure=101325.),
    "hydrogen_plasma": dict(phase="plasma", density=1e-8, temperature=1e6, specific_heat=41200.,
                            thermal_conductivity=0., emissivity=0., ionization_state=1.,
                            chemical_composition={"H": 1.}),
    "molecular_cloud": dict(phase="astrophysical", density=1e-17, temperature=10.,
                            specific_heat=6200., thermal_conductivity=0., emissivity=0.,
                            chemical_composition={"H2": 1.}),
}
_ALIASES = {"metal": "steel", "aluminium": "aluminum", "plasma": "hydrogen_plasma"}
_POSITIVE = {"mass", "volume", "density", "specific_heat"}
_NONNEGATIVE = {"pressure", "thermal_conductivity", "viscosity", "elasticity", "electrical_conductivity"}
_FRACTIONS = {"emissivity", "ionization_state"}
_VECTORS = {"velocity", "acceleration", "momentum"}
_SCALARS = _POSITIVE | _NONNEGATIVE | _FRACTIONS | {
    "temperature", "melting_point", "boiling_point", "magnetic_susceptibility",
}


def _composition(value: Any) -> dict[str, float]:
    if not isinstance(value, Mapping) or not value:
        raise ValueError("chemical_composition must map species to mass fractions.")
    fractions = {}
    for species, amount in value.items():
        if not isinstance(species, str) or not species.strip() or species.strip() in fractions:
            raise ValueError("Specify unique nonempty chemical species.")
        fraction = si(amount, "dimensionless")
        if not 0. <= fraction <= 1.:
            raise ValueError("Mass fractions must be between zero and one.")
        fractions[species.strip()] = fraction
    if not math.isclose(math.fsum(fractions.values()), 1., rel_tol=1e-9):
        raise ValueError("Chemical mass fractions must sum to one.")
    return fractions


def material_properties(name: str, overrides: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return independent SI values. Composition uses mass fractions, vectors XYZ.

    State fields are optional. Supplying temperature outside the phase limits
    does not trigger an implicit phase change or alter the heat capacity.
    """
    key = name.strip().lower() if isinstance(name, str) else ""
    key = _ALIASES.get(key, key)
    if key not in _PRESETS:
        raise ValueError(f"Unknown physical material {name!r}.")
    result = {"name": key, "temperature": 293.15, **deepcopy(_PRESETS[key])}
    if overrides is None:
        return result
    if not isinstance(overrides, Mapping):
        raise ValueError("Physical material properties must be a mapping.")
    if "specific_heat_capacity" in overrides and "specific_heat" in overrides:
        raise ValueError("Provide specific_heat only once.")
    for prop, raw in overrides.items():
        if prop == "specific_heat_capacity":
            prop = "specific_heat"
        if prop in {"name", "phase"} and raw == result[prop]:
            continue
        if prop == "chemical_composition":
            result[prop] = _composition(raw)
            continue
        if prop in _VECTORS:
            if not isinstance(raw, (list, tuple)) or len(raw) != 3:
                raise ValueError(f"Supply three {prop} components.")
            result[prop] = [si(component, prop) for component in raw]
            continue
        if prop not in _SCALARS:
            raise ValueError(f"Unknown or immutable physical material property {prop!r}.")
        value = si(raw, prop)
        if prop in _POSITIVE and value <= 0.:
            raise ValueError(f"{prop} must be positive.")
        if prop in _NONNEGATIVE and value < 0.:
            raise ValueError(f"{prop} cannot be negative.")
        if prop in _FRACTIONS and not 0. <= value <= 1.:
            raise ValueError(f"{prop} must be between zero and one.")
        result[prop] = value
    if result.get("boiling_point", math.inf) < result.get("melting_point", 0.):
        raise ValueError("Boiling point cannot be below the melting point at the same pressure.")
    if "mass" in result and "volume" in result:
        if not math.isclose(result["mass"], result["volume"] * result["density"], rel_tol=1e-8):
            raise ValueError("Mass, volume and density are inconsistent.")
    return result


def material_presets() -> dict[str, dict[str, Any]]:
    """Return editable copies of all physical presets for authoring."""
    return {name: material_properties(name) for name in _PRESETS}
