"""One-dimensional inviscid ideal gas in an insulated tube, entirely in SI.

A first-order finite-volume Euler update uses the HLLC contact flux and
Davis wave-speed estimates. An inadmissible intermediate contact uses the
two-wave HLL flux, reported in diagnostics. No density or pressure floor.
References for the equations, not runtime dependencies:
https://www.clawpack.org/riemann_book/html/Euler_approximate.html
https://www.clawpack.org/v5.11.x/pyclaw/rp.html
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import NamedTuple

from .physical_quantities import si
from . import experiment_runner as science


SOLVER = "garden.euler.hllc.1d.v1"
DOMAIN = "ideal_gas_1d"


def shock_tube() -> dict:
    """Sod pressure and density ratios, scaled to a metre and 100 kPa."""
    return dict(domain=DOMAIN, backend="cpu", mode="scientific", step=.2/(math.sqrt(1e5)*32),
                steps=32, sample_every=2, bodies=[],
                gas=dict(cells=128, length=1., area=1., diaphragm=.5, gamma=1.4, gas_constant=287.05,
                         cfl=.45, boundary="reflecting",
                         left=dict(density=1., pressure=1e5, velocity=0.),
                         right=dict(density=.125, pressure=1e4, velocity=0.)))


def _positive(value, dimension):
    result = si(value, dimension)
    if result <= 0.:
        raise ValueError(f"Gas {dimension} must be positive.")
    return result


class _Cell(NamedTuple):
    density: float
    momentum: float
    energy: float
    speed: float
    pressure: float
    sound: float


def _cell(density, momentum, energy, gamma):
    if not math.isfinite(density) or density <= 0.:
        raise ValueError("Gas density must stay finite and positive. Reduce the CFL number.")
    speed = momentum / density
    pressure = (gamma-1.) * (energy - .5 * momentum * speed)
    sound_squared = gamma * pressure / density
    if not (pressure > 0. and 0. < sound_squared < math.inf and math.isfinite(speed)):
        raise ValueError("Gas pressure or sound speed lost positivity or precision. Review units and CFL.")
    return _Cell(density, momentum, energy, speed, pressure, math.sqrt(sound_squared))


def _initial(data, gamma):
    science._check_fields(data, {"density", "pressure", "velocity"}, "gas state")
    rho = _positive(data.get("density"), "density")
    pressure = _positive(data.get("pressure"), "pressure")
    speed = si(data.get("velocity", 0.), "velocity")
    return _cell(rho, rho*speed, pressure/(gamma-1.) + .5*rho*speed*speed, gamma)


def _flux(cell):
    return cell.momentum, cell.momentum*cell.speed + cell.pressure, cell.speed*(cell.energy+cell.pressure)


def _interface(left, right):
    """Return one shared face flux for both adjacent cells and a fallback count."""
    if left == right:
        return _flux(left), 0
    low = min(left.speed-left.sound, right.speed-right.sound)
    high = max(left.speed+left.sound, right.speed+right.sound)
    if low >= 0.:
        return _flux(left), 0
    if high <= 0.:
        return _flux(right), 0
    a = left.density * (left.speed-low)
    b = right.density * (high-right.speed)
    contact = (left.pressure-right.pressure + a*left.speed + b*right.speed) / (a+b)
    if low < contact < high:
        side, wave = (left, low) if contact >= 0. else (right, high)
        mass_flux = side.density*(wave-side.speed)
        star_density = mass_flux / (wave-contact)
        star_pressure = side.pressure + mass_flux*(contact-side.speed)
        star_energy = ((wave-side.speed)*side.energy +
                       star_pressure*contact - side.pressure*side.speed) / (wave-contact)
        if star_pressure > 0. and star_energy > .5*star_density*contact*contact:
            transport = star_density * contact
            return (transport, transport*contact + star_pressure, (star_energy+star_pressure)*contact), 0
    # Strong rarefactions can leave the approximate contact pressure negative.
    first, last = _flux(left), _flux(right)
    return tuple((high*first[i] - low*last[i] + high*low*(right[i]-left[i]))/(high-low)
                 for i in range(3)), 1


def _wall(cell, outward_speed, gamma):
    """Exact fixed-wall Riemann pressure for an initially uniform half-space.

    A receding gas forms an isentropic expansion fan (possibly vacuum at
    the wall), an approaching gas a compression shock. Neither wall moves.
    """
    if outward_speed < 0.:
        factor = max(0., 1. + .5*(gamma-1.)*outward_speed/cell.sound)
        return cell.pressure * factor**(2.*gamma/(gamma-1.))
    speed = .25*(gamma+1.) * outward_speed
    return cell.pressure + cell.density*outward_speed*(speed + math.hypot(cell.sound, speed))


class _Grid:
    def __init__(self, count, length, area, diaphragm, gamma, cfl, left, right):
        self.gamma = gamma
        self.dx = length/count
        self.area = area
        self.volume = area*self.dx
        self.cfl = cfl
        if not (self.dx > 0. and 0. < self.volume < math.inf):
            raise ValueError("Cell width and volume must be representable.")
        split = diaphragm / self.dx
        self.cells = []
        for index in range(count):
            # Volume-average the conserved state when a diaphragm cuts a cell.
            fraction = split-index
            if 0. < fraction < 1.:
                mixed = [left[k]*fraction + right[k]*(1.-fraction) for k in range(3)]
                self.cells.append(_cell(*mixed, gamma))
            else:
                self.cells.append(left if fraction >= 1. else right)
        self.initial = self.totals()
        self.impulse = self.peak_cfl = 0.
        self.substeps = self.fallbacks = 0

    def totals(self):
        return tuple(self.volume * math.fsum(cell[i] for cell in self.cells) for i in range(3))

    def advance(self, interval, cancelled):
        left = interval
        while left > 0.:
            if cancelled and cancelled():
                raise InterruptedError("Simulation cancelled.")
            fastest = max(abs(c.speed)+c.sound for c in self.cells)
            dt = min(left, self.cfl*self.dx/fastest)
            # Round down if floating point division put the face Courant
            # number one ULP above the caller's requested limit.
            if dt/self.dx*fastest > self.cfl:
                dt = math.nextafter(dt, 0.)
            if not 0. < dt <= left or left-dt == left:
                raise ValueError("CFL interval is below time precision. Check gas parameters and step.")
            scale = dt/self.dx
            self.peak_cfl = max(self.peak_cfl, scale*fastest)
            begin, end = self.cells[0], self.cells[-1]
            first = _wall(begin, -begin.speed, self.gamma)
            last = _wall(end, end.speed, self.gamma)
            incoming = (0., first, 0.)
            updated = []
            for i, cell in enumerate(self.cells):
                if i+1 < len(self.cells):
                    outgoing, fallback = _interface(cell, self.cells[i+1])
                    self.fallbacks += fallback
                else:
                    outgoing = (0., last, 0.)
                updated.append(_cell(
                    cell.density + scale*(incoming[0]-outgoing[0]),
                    cell.momentum + scale*(incoming[1]-outgoing[1]),
                    cell.energy + scale*(incoming[2]-outgoing[2]), self.gamma,
                ))
                incoming = outgoing
            self.cells = updated
            self.impulse += dt*self.area*(first-last)
            self.substeps += 1
            left -= dt

    def counters(self):
        return dict(substeps=self.substeps, max_cfl=self.peak_cfl, hll_fallbacks=self.fallbacks,
                    wall_impulse_kg_m_s=self.impulse)

    def restore(self, counters, states, step):
        if len(states) != len(self.cells):
            raise ValueError("Checkpoint mesh has the wrong cell count.")
        if any(len(row) != 3 or any(type(x) not in (float, int) or not math.isfinite(x) for x in row)
               for row in states):
            raise ValueError("Each checkpoint cell needs three finite conserved densities in SI.")
        self.cells = [_cell(*row, self.gamma) for row in states]
        self.substeps = counters["substeps"]
        self.peak_cfl = si(counters["max_cfl"], "dimensionless")
        self.fallbacks = counters["hll_fallbacks"]
        self.impulse = si(counters["wall_impulse_kg_m_s"], "momentum")
        if (type(self.substeps) is not int or self.substeps < step or
                type(self.fallbacks) is not int or not 0 <= self.fallbacks <= self.substeps*(len(states)-1)
                or not 0. <= self.peak_cfl <= self.cfl*(1.+1e-12)):
            raise ValueError("Invalid gas checkpoint counters.")

    def budget(self):
        mass, momentum, energy = self.totals()
        mass0, momentum0, energy0 = self.initial
        mass_residual = mass-mass0
        energy_residual = energy-energy0
        impulse_error = math.fsum((momentum, -momentum0, -self.impulse))
        kinetic = self.volume*math.fsum(.5*c.speed*c.momentum for c in self.cells)
        if not (mass > 0. and energy > 0. and mass0 > 0. and energy0 > 0.
                and all(map(math.isfinite, (mass, energy, kinetic, impulse_error)))):
            raise ValueError("Gas conservation integral is outside finite SI range.")
        return dict(**self.counters(), mass_kg=mass, momentum_kg_m_s=(momentum, 0., 0.),
                    momentum_residual_kg_m_s=abs(impulse_error), energy_j=energy, mechanical_j=kinetic,
                    thermal_j=energy-kinetic, external_heat_j=0., mass_residual_kg=mass_residual,
                    energy_residual_j=energy_residual, relative_mass_error=abs(mass_residual)/mass0,
                    relative_energy_error=abs(energy_residual)/energy0)

    def discrepancy(self, finer):
        """Relative L1 errors against pairs of finer cells on the same physical grid."""
        mass, _, energy = self.initial
        momentum_scale = math.sqrt(mass)*math.sqrt(energy)
        differences = [0., 0., 0.]
        for i, coarse in enumerate(self.cells):
            a, b = finer.cells[2*i], finer.cells[2*i+1]
            for k in range(3):
                differences[k] += abs(coarse[k] - .5*(a[k]+b[k]))
        error = max(value*self.volume / scale
                    for value, scale in zip(differences, (mass, momentum_scale, energy)))
        if not math.isfinite(error):
            raise ValueError("Non-finite grid comparison.")
        return error


class _Tube:
    def __init__(self, spec):
        science._check_fields(spec, {"domain", "backend", "mode", "gas", "bodies", "step", "steps",
                                     "sample_every", "energy_tolerance", "mass_tolerance",
                                     "state_tolerance", "memory_budget_bytes"}, "gas experiment")
        if spec.get("domain") != DOMAIN or spec.get("bodies") != []:
            raise ValueError("Specify ideal_gas_1d with an empty bodies list. Cells are generated from gas.")
        if spec.get("backend", "auto") not in ("auto", "cpu"):
            raise ValueError("Gas dynamics requires a CPU float64 backend.")
        self.mode = spec.get("mode", "scientific")
        if self.mode not in science.MODES:
            raise ValueError("Unknown gas accuracy mode.")
        self.step = _positive(spec.get("step"), "time")
        self.steps = science._positive_int(spec.get("steps"), "steps")
        self.every = science._positive_int(spec.get("sample_every", 1), "sample_every")
        self.mass_limit = _positive(spec.get("mass_tolerance", 1e-9), "dimensionless")
        self.energy_limit = _positive(spec.get("energy_tolerance", 1e-9), "dimensionless")
        compare = self.mode == "scientific" or "state_tolerance" in spec
        self.state_limit = _positive(spec.get("state_tolerance", .05), "dimensionless") if compare else None
        gas = spec.get("gas")
        science._check_fields(gas, {"cells", "length", "area", "diaphragm", "gamma", "gas_constant",
                                    "cfl", "boundary", "left", "right"}, "gas")
        if gas.get("boundary", "reflecting") != "reflecting":
            raise ValueError("Only reflecting, insulated end walls are supported.")
        count = science._positive_int(gas.get("cells"), "cells")
        length = _positive(gas.get("length"), "length")
        area = _positive(gas.get("area", 1.), "area")
        split = _positive(gas.get("diaphragm", .5*length), "length")
        gamma = _positive(gas.get("gamma", 1.4), "dimensionless")
        self.constant = _positive(gas.get("gas_constant", 287.05), "specific_heat")
        cfl = _positive(gas.get("cfl", .45), "dimensionless")
        if count < 2 or split >= length or gamma <= 1. or cfl > .5:
            raise ValueError("Need >=2 cells, an interior diaphragm, gamma >1 and CFL in (0, 0.5].")
        self.samples = 1 + (self.steps+self.every-1)//self.every
        # Include working buffers, sampled frames, checkpoint and optional fine states.
        self.memory = (self.samples+2)*(2048+count*(1550 + (432 if compare else 0))) + count*2600
        budget = science._positive_int(spec.get("memory_budget_bytes", 64*1024**2), "memory_budget_bytes")
        if self.memory > budget:
            raise ValueError(f"Gas estimate {self.memory} bytes exceeds budget {budget}. "
                             "Increase sample_every or the budget.")
        if self.steps > 2**53 or not math.isfinite(self.step*self.steps):
            raise ValueError("Gas time axis cannot be represented in float64.")
        parameters = (length, area, split, gamma, cfl,
                      _initial(gas.get("left"), gamma), _initial(gas.get("right"), gamma))
        self.grid = _Grid(count, *parameters)
        self.fine = _Grid(2*count, *parameters) if compare else None
        self.index = 0
        self.mass_peak = self.energy_peak = self.state_peak = 0.
        self.key = science._digest([SOLVER, spec])
        self.diagnostics()

    def describe(self):
        return dict(domain=DOMAIN, backend="cpu", solver=SOLVER, mode=self.mode, precision="float64",
                    gravity="off", adaptive=True, energy_tolerance=self.energy_limit,
                    mass_tolerance=self.mass_limit, state_tolerance=self.state_limit,
                    estimated_frames=self.samples, estimated_bytes=self.memory, duration_s=self.step*self.steps,
                    origin_m=[0., 0., 0.], experiment=self.key,
                    limitations=["Fixed uniform 1D cells, reflecting insulated walls and constant heat capacity ratio.",
                                 "Inviscid first-order HLLC diffuses sharp fronts. HLL fallback count is reported.",
                                 "Cells are Eulerian samples. State comparison measures grid sensitivity, not exactness."],
                    units=dict(position="m", velocity="m/s", density="kg/m^3", pressure="Pa",
                               momentum_density="kg/(m^2 s)", total_energy_density="J/m^3", time_s="s",
                               temperature="K", mass="kg", energy_j="J"))

    def diagnostics(self):
        d = self.grid.budget()
        budgets = [d]
        if self.fine:
            finer = self.fine.budget()
            budgets.append(finer)
            self.state_peak = max(self.state_peak, self.grid.discrepancy(self.fine))
            d.update(max_relative_state_difference=self.state_peak, refined_substeps=self.fine.substeps,
                     refined_hll_fallbacks=self.fine.fallbacks)
        for budget in budgets:
            self.energy_peak = max(self.energy_peak, budget["relative_energy_error"])
            self.mass_peak = max(self.mass_peak, budget["relative_mass_error"])
        d.update(max_relative_mass_error=self.mass_peak, max_relative_energy_error=self.energy_peak)
        return d

    def frame(self, d):
        bodies = []
        for i, cell in enumerate(self.grid.cells):
            temperature = cell.pressure / cell.density / self.constant
            if not 0. < temperature < math.inf:
                raise ValueError("Gas cell temperature lies outside finite SI range.")
            bodies.append(dict(name=f"Cell {i+1}", position=[(i+.5)*self.grid.dx, 0., 0.],
                               velocity=[cell.speed, 0., 0.], mass=cell.density*self.grid.volume,
                               temperature=temperature, material="gas", density=cell.density,
                               pressure=cell.pressure, momentum_density=cell.momentum,
                               total_energy_density=cell.energy))
        frame = dict(step=self.index, time_s=self.index*self.step, bodies=bodies, diagnostics=d)
        if self.fine:
            frame["refinement"] = dict(**self.fine.counters(), conserved=[list(c[:3]) for c in self.fine.cells])
        return frame

    def restore(self, checkpoint):
        if not isinstance(checkpoint, Mapping) or checkpoint.get("experiment") != self.key:
            raise ValueError("Gas checkpoint belongs to another experiment or solver revision.")
        frame = checkpoint.get("frame")
        if not isinstance(frame, Mapping) or science._digest(frame) != checkpoint.get("checksum"):
            raise ValueError("Gas checkpoint is incomplete or corrupt.")
        try:
            self.index = frame["step"]
            if type(self.index) is not int or not 0 <= self.index <= self.steps:
                raise ValueError("Invalid gas checkpoint step.")
            d = frame["diagnostics"]
            states = [(r["density"], r["momentum_density"], r["total_energy_density"]) for r in frame["bodies"]]
            self.grid.restore(d, states, self.index)
            self.mass_peak = si(d["max_relative_mass_error"], "dimensionless")
            self.energy_peak = si(d["max_relative_energy_error"], "dimensionless")
            if self.fine:
                refinement = frame["refinement"]
                self.fine.restore(refinement, refinement["conserved"], self.index)
                self.state_peak = si(d["max_relative_state_difference"], "dimensionless")
        except (KeyError, TypeError, IndexError) as exc:
            raise ValueError("Invalid gas checkpoint fields.") from exc
        if science._digest(self.frame(self.diagnostics())) != checkpoint["checksum"]:
            raise ValueError("Gas checkpoint disagrees with reconstructed physical state.")


    def advance_sample_clock(self, cancelled):
        self.grid.advance(self.step, cancelled)
        if self.fine:
            self.fine.advance(self.step, cancelled)
        self.index += 1

    def verification(self):
        within = self.mass_peak <= self.mass_limit and self.energy_peak <= self.energy_limit
        scope = "Conservation of mass and total energy in a closed tube."
        if self.fine:
            within = within and self.state_peak <= self.state_limit
            scope += " Relative L1 comparison with twice as many cells and corresponding CFL substeps."
        return within, scope

    def material_records(self):
        return [dict(name="gas", phase="gas", gamma=self.grid.gamma, gas_constant=self.constant)]


def inspect_spec(spec: Mapping) -> dict:
    """Validate a closed tube experiment and its memory budget before running."""
    return _Tube(spec).describe()


def simulate(spec: Mapping, progress=None, cancelled=None, on_sample=None,
             checkpoint=None, until_step=None) -> dict:
    """Advance by output intervals, subcycling each mesh at its own wave speed."""
    return science.run_experiment(_Tube, spec, progress=progress, cancelled=cancelled, on_sample=on_sample,
                                  checkpoint=checkpoint, until_step=until_step)
