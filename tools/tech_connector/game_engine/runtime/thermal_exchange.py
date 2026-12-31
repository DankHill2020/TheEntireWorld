"""Conservative, lumped thermal exchange for a coupled simulation step.

Each body is isothermal, with constant mass and specific heat. Interfaces are
linear conductances. Radiation exchanges heat only with a prescribed, uniform
environment (gray surface, view factor one). No sub-grid temperature gradients,
phase change, advection, work or inter-body radiation are inferred.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from .physical_quantities import material_properties, si


# NIST CODATA 2022, https://physics.nist.gov/cuu/pdf/wallet_2022.pdf
STEFAN_BOLTZMANN = 5.670374419e-8  # W / (m^2 K^4)


def _interface_conductance(link: Mapping[str, Any], left: float, right: float) -> float:
    """K = k A / L. Without an explicit k, use two equal-thickness layers."""
    fields = set(link) - {"a", "b"}
    if fields == {"conductance"}:
        result = si(link["conductance"], "conductance")
    else:
        keys = fields - {"area", "length"}
        if not {"area", "length"} <= fields or keys not in (set(), {"conductivity"}, {"thermal_conductivity"}):
            raise ValueError("Use either conductance or area, length and optional thermal_conductivity.")
        area = si(link["area"], "area")
        length = si(link["length"], "length")
        if min(area, length) <= 0.:
            raise ValueError("Thermal contact area and length must be positive.")
        if keys:
            conductivity = si(link[next(iter(keys))], "thermal_conductivity")
        else:
            low, high = sorted((left, right))
            conductivity = low / (.5 + .5 * low / high) if high else 0.
        result = conductivity * (area / length)
    if not math.isfinite(result) or result < 0.:
        raise ValueError("Interface conductance must be finite and nonnegative.")
    return result


def _check_temperatures(values: Sequence[float]) -> None:
    if any(not math.isfinite(value) or value < 0. for value in values):
        raise ValueError("Temperature outside finite absolute range. Reduce the thermal step or check power.")


class ThermalNetwork:
    """Expose a stable outer step and integrate all thermal couplings together.

    Temperature state is in K and restorable by assigning a list in body order.
    A failed step never publishes an intermediate state. The returned energy is
    the integrated heat from sources and the environment, in joules.
    """

    def __init__(
        self, bodies: Sequence[Mapping[str, Any]], links: Sequence[Mapping[str, Any]] = (),
        ambient_temperature: Any = 293.15,
    ) -> None:
        self.ambient_temperature = si(ambient_temperature, "temperature")
        self.temperatures: list[float] = []
        self.names: list[str] = []
        self.capacities: list[float] = []
        self._powers: list[float] = []
        self._radiation: list[float] = []
        self._edges: list[tuple[int, int, float]] = []
        lookup: dict[str, int] = {}
        conductivity = []
        for body in bodies:
            if not isinstance(body, Mapping):
                raise ValueError("Supply thermal bodies as named records.")
            name = body.get("name")
            if not isinstance(name, str) or not name.strip() or name in lookup:
                raise ValueError("Each thermal body must have a unique nonempty name.")
            properties = material_properties(body.get("material", "steel"), body.get("properties"))
            mass = si(body.get("mass", properties.get("mass", 1.)), "mass")
            if "mass" in properties and not math.isclose(mass, properties["mass"], rel_tol=1e-12):
                raise ValueError(f"{name} has conflicting body and physical property masses.")
            if "volume" in properties and not math.isclose(
                mass, properties["density"] * properties["volume"], rel_tol=1e-8
            ):
                raise ValueError(f"{name} has inconsistent mass, density and volume.")
            capacity = mass * properties["specific_heat"]
            area = si(body.get("radiating_area", 0.), "area")
            if not math.isfinite(capacity) or capacity <= 0. or area < 0.:
                raise ValueError(f"{name} needs positive, finite heat capacity and nonnegative radiating area.")
            lookup[name] = len(self.names)
            self.names.append(name)
            self.temperatures.append(si(body.get("temperature", properties["temperature"]), "temperature"))
            self.capacities.append(capacity)
            self._powers.append(si(body.get("power", 0.), "power"))
            self._radiation.append(STEFAN_BOLTZMANN * properties["emissivity"] * area)
            conductivity.append(properties["thermal_conductivity"])
        self._conductances = [0.] * len(self.names)
        for link in links:
            if not isinstance(link, Mapping):
                raise ValueError("Supply heat links as records with endpoints a and b.")
            a, b = link.get("a"), link.get("b")
            if not isinstance(a, str) or not isinstance(b, str) or a not in lookup or b not in lookup or a == b:
                raise ValueError("Heat links require two different, known body names.")
            i, j = lookup[a], lookup[b]
            conductance = _interface_conductance(link, conductivity[i], conductivity[j])
            if conductance:
                self._edges.append((i, j, conductance))
                self._conductances[i] += conductance
                self._conductances[j] += conductance
        self._coupled = bool(self._edges) or any(self._radiation)

    def _validate_state(self) -> None:
        if not isinstance(self.temperatures, list) or len(self.temperatures) != len(self.capacities):
            raise ValueError("Restored temperature list must match the thermal body count.")
        if any(not isinstance(t, (float, int)) or isinstance(t, bool) for t in self.temperatures):
            raise ValueError("Restored temperatures must be numeric kelvin values.")
        _check_temperatures(self.temperatures)

    def thermal_energy(self) -> float:
        """Sensible heat in joules, referenced to absolute zero for constant c."""
        self._validate_state()
        energy = math.fsum(c*t for c, t in zip(self.capacities, self.temperatures))
        if not math.isfinite(energy):
            raise ValueError("Thermal energy exceeds finite SI range.")
        return energy

    def _stable_step(self, temperatures: Sequence[float]) -> float:
        limit = math.inf
        for capacity, conductance, coefficient, temp in zip(
            self.capacities, self._conductances, self._radiation, temperatures
        ):
            if coefficient:
                hot = max(temp, self.ambient_temperature)
                conductance += 4. * coefficient * hot * hot * hot
            if conductance:
                limit = min(limit, .25 * (capacity / conductance))
        if limit <= 0.:
            raise ValueError("Thermal coupling is outside representable timestep range.")
        return limit

    def stable_step(self) -> float:
        """Conservative local step in seconds from the heat-flux Jacobian."""
        self._validate_state()
        return self._stable_step(self.temperatures) if self._coupled else math.inf

    def _rates(self, temperatures: Sequence[float], powers: list[float]) -> tuple[list[float], float]:
        _check_temperatures(temperatures)
        flux = powers.copy()
        ambient = self.ambient_temperature
        for i, coefficient in enumerate(self._radiation):
            if coefficient:
                t = temperatures[i]
                # Factoring Ta^4 - T^4 avoids cancellation near equilibrium.
                flux[i] += coefficient * (ambient-t) * (ambient+t) * (ambient*ambient+t*t)
        external = math.fsum(flux)
        for i, j, conductance in self._edges:
            heat = conductance * (temperatures[j] - temperatures[i])
            flux[i] += heat
            flux[j] -= heat
        return [q/c for q, c in zip(flux, self.capacities)], external

    def _rk4(self, start: list[float], dt: float, powers: list[float]) -> tuple[list[float], float]:
        a, qa = self._rates(start, powers)
        b, qb = self._rates([t + .5 * dt * v for t, v in zip(start, a)], powers)
        c, qc = self._rates([t + .5 * dt * v for t, v in zip(start, b)], powers)
        d, qd = self._rates([t + dt * v for t, v in zip(start, c)], powers)
        # Accumulate the independent boundary flux with the same quadrature.
        result = [t + (dt/6.) * (v1 + 2.*v2 + 2.*v3 + v4)
                  for t, v1, v2, v3, v4 in zip(start, a, b, c, d)]
        _check_temperatures(result)
        return result, (dt/6.) * (qa + 2.*qb + 2.*qc + qd)

    def step(self, dt: float, extra_power: Sequence[float] | None = None) -> float:
        """Advance in seconds with RK4 step doubling and explicit error control.

        Local target is 1e-10 K absolute plus 1e-11 relative per body. For an
        uncoupled source, integrate the constant power analytically instead.
        Optional extra_power gives external watts in body order for this step
        only. The prescribed inputs are held fixed over all internal substeps.
        """
        dt = si(dt, "time")
        if dt <= 0.:
            raise ValueError("The thermal timestep must be positive.")
        self._validate_state()
        powers = self._powers
        if extra_power is not None:
            if not isinstance(extra_power, (list, tuple)) or len(extra_power) != len(powers):
                raise ValueError("Specify one external heat input in watts per body, in body order.")
            powers = [base + si(extra, "power") for base, extra in zip(powers, extra_power)]
            if not all(map(math.isfinite, powers)):
                raise ValueError("Combined thermal power exceeds finite SI range.")
        state = list(self.temperatures)
        if not self._coupled:
            if not any(powers):
                return 0.
            state = [t + (q/c)*dt for t, q, c in zip(state, powers, self.capacities)]
            external = math.fsum(powers) * dt
        else:
            external = elapsed = 0.
            interval = dt
            while elapsed < dt:
                remaining = dt - elapsed
                h = min(interval, remaining, self._stable_step(state))
                if h <= 0. or elapsed + h <= elapsed or h * .5 == 0.:
                    raise ValueError("Thermal timestep cannot advance. Reduce the requested interval.")
                if h < remaining and not any(self._rates(state, powers)[0]):
                    # An exactly stationary solution stays stationary for the
                    # entire interval, including very long astronomical steps.
                    break
                coarse, _ = self._rk4(state, h, powers)
                middle, first = self._rk4(state, h * .5, powers)
                fine, second = self._rk4(middle, h * .5, powers)
                error = max(abs(a-b) / (15. * (1e-10 + 1e-11 * abs(a))) for a, b in zip(fine, coarse))
                if error > 1.:
                    interval = h * .5
                    continue
                external += first + second
                elapsed = dt if h == remaining else elapsed + h
                state = fine
                interval = h * 2. if error < 1./32. else h
        _check_temperatures(state)
        if not math.isfinite(external):
            raise ValueError("External heat exceeds finite SI range.")
        self.temperatures[:] = state
        return external
