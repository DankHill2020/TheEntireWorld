"""SI experiments on Garden's existing particle world, with a separate physical clock."""

from __future__ import annotations

from collections.abc import Callable, Mapping
import csv
from copy import deepcopy
import json
import math
from pathlib import Path
from typing import Any

from .experiment_runner import MODES, _check_fields, _digest, _positive_int, checkpoint_at, run_experiment
from .physical_quantities import material_properties, si
from .tc_simulation_service import ParticleInteractionSettings, SimulationParticle, SimulationWorld
from .thermal_exchange import ThermalNetwork
from . import volume_dynamics

G = 6.67430e-11
SCHEMA = "tc.science.v1"
SOLVER = "garden.verlet.thermal.v1"
ZERO = (0., 0., 0.)
_TEMPLATES = {
    **volume_dynamics.PRESETS,
    "binary_star": "Two stars in a circular orbit",
    "orbit": "Planet and moon",
    "irradiated_orbit": "A moving body heated by a luminous source",
    "projectile": "Projectile under uniform gravity",
    "heat_exchange": "Two blocks exchanging heat",
    "heated_rod": "Heat spreading through a copper rod",
    "radiative_cooling": "Radiative cooling in vacuum",
    "shock_tube": "Pressure wave in a gas tube",
}


def templates() -> dict[str, str]:
    return dict(_TEMPLATES)


def template(preset_id: str) -> dict[str, Any]:
    """Initial conditions for idealized experiments. No ephemerides or observational data."""
    if preset_id not in _TEMPLATES:
        raise ValueError(f"Unknown experiment {preset_id!r}. Choose from {', '.join(_TEMPLATES)}.")
    if preset_id in volume_dynamics.PRESETS:
        return volume_dynamics.template(preset_id)
    if preset_id == "shock_tube":
        from .gas_dynamics import shock_tube
        return shock_tube()
    spec = dict(mode="scientific", gravity=False, steps=240, step=1., sample_every=1)
    bodies = []
    if preset_id == "irradiated_orbit":
        radius = 149597870700.
        mass = 2.e30
        # Elliptical test orbit starting at apoapsis. The light source is externally maintained.
        speed = math.sqrt(.7*G*mass/radius)
        bodies.extend([
            dict(name="Star", mass=mass, position=[0., 0., 0.], material="hydrogen_plasma",
                 luminosity=3.828e26),
            dict(name="Absorber", mass=1.e8, position=[radius, 0., 0.], velocity=[0., speed, 0.],
                 temperature=260., absorption_area=100., radiating_area=400., material="rock"),
        ])
        period = math.tau * math.sqrt((radius/1.3)**3/(G*mass))
        spec.update(gravity=True, step=period/3600., steps=3600, sample_every=15, ambient_temperature=3.)
    elif preset_id in ("orbit", "binary_star"):
        binary = preset_id == "binary_star"
        m1, m2, separation = ((2.e30, 2.e30, 149597870700.) if binary else
                              (5.972e24, 7.342e22, 384400000.))
        omega = math.sqrt(G * (m1 + m2) / separation ** 3)
        for name, mass, x in (("Star A" if binary else "Planet", m1, -separation * m2 / (m1 + m2)),
                              ("Star B" if binary else "Moon", m2, separation * m1 / (m1 + m2))):
            bodies.append(dict(name=name, position=[x, 0., 0.], velocity=[0., omega * x, 0.],
                               mass=mass, material="hydrogen_plasma" if binary else "rock"))
        spec.update(gravity=True, step=math.tau / (omega * 1440), steps=1440, sample_every=6)
    elif preset_id == "projectile":
        bodies.append(dict(name="Ball", mass=1., position=[0., 0., 0.], velocity=[4., 12., 0.]))
        spec.update(acceleration=[0., -9.80665, 0.], step=.01)
    elif preset_id == "radiative_cooling":
        bodies.append(dict(name="Plate", mass=.3, material="steel", position=[0., 0., 0.],
                           temperature=600., radiating_area=.12, properties={"emissivity": .9}))
        spec.update(ambient_temperature=293.15)
    else:
        rod = preset_id == "heated_rod"
        for i in range(12 if rod else 2):
            bodies.append(dict(name=f"Cell {i+1}" if rod else ("Hot" if i == 0 else "Cold"),
                               mass=.1 if rod else 1., material="copper" if rod else "steel",
                               temperature=400. if not i else 300., position=[.01*i, 0., 0.]))
        spec["thermal_links"] = [dict(a=a["name"], b=b["name"], conductance=4. if rod else 10.)
                                 for a, b in zip(bodies, bodies[1:])]
    spec["bodies"] = bodies
    return spec


def _vector(row, key, dim):
    values = row.get(key, ZERO)
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ValueError(f"{key} needs three {dim} components in XYZ order.")
    return tuple(si(x, dim) for x in values)


def _dot(a, b):
    return math.fsum(x*y for x, y in zip(a, b))


def _add_scaled(a, b, dt):
    return tuple(x + dt*y for x, y in zip(a, b))


def _world(bodies, gravity, softening):
    particles = []
    for body in bodies:
        _check_fields(body, {"name", "mass", "position", "velocity", "temperature", "material",
                             "properties", "power", "radiating_area", "luminosity", "absorption_area"}, "body")
        if not isinstance(body.get("name"), str) or not body["name"].strip():
            raise ValueError("Each body needs a name.")
        if "mass" not in body or "position" not in body:
            raise ValueError(f"{body['name']} needs mass and position.")
        mass = si(body["mass"], "mass")
        if mass <= 0 or not math.isfinite(1 / mass):
            raise ValueError("Mass must be positive and representable.")
        properties = body.get("properties", {})
        if not isinstance(properties, Mapping) or set(properties).intersection(
                {"mass", "velocity", "momentum", "acceleration"}):
            raise ValueError("Use body fields for dynamic state. Material properties cannot override it.")
        particles.append(SimulationParticle(position=_vector(body, "position", "length"),
                                            velocity=_vector(body, "velocity", "velocity"),
                                            inverse_mass=1./mass, mass=mass, material=body.get("material", "steel")))
    interactions = ParticleInteractionSettings(gravity_constant=G if gravity else 0.,
                                               softening=softening, long_range_method="exact")
    return SimulationWorld(particles=particles, interactions=interactions, fields=[], self_collision=False)


class Experiment:
    """Fixed-time sampling with optional shorter solver steps. Positions stay local to the origin."""

    def __init__(self, spec, *, refinement=False):
        _check_fields(spec, {"mode", "step", "steps", "sample_every", "gravity", "acceleration",
                            "thermal_links", "bodies", "ambient_temperature", "softening", "origin",
                            "energy_tolerance", "state_tolerance", "adaptive", "memory_budget_bytes", "backend"}, "experiment")
        self.mode = spec.get("mode", "scientific")
        if self.mode not in MODES:
            raise ValueError(f"Unknown accuracy mode. Choose one of {MODES}.")
        if spec.get("backend", "auto") not in ("cpu", "auto"):
            raise ValueError("This coupled solver requires CPU float64. Choose cpu or auto explicitly.")
        # Mode controls defaults only. Explicit user controls and accuracy always win.
        self.step = si(spec.get("step"), "time")
        self.steps = _positive_int(spec.get("steps"), "steps")
        self.every = _positive_int(spec.get("sample_every", 1), "sample_every")
        if self.steps > 2**53 or self.step <= 0 or not math.isfinite(self.step * self.steps):
            raise ValueError("Provide a positive time step with finite duration.")
        default_tolerance = {"scientific": 1.e-5, "realtime": 1.e-3, "hybrid": 1.e-4, "cinematic": 1.e-4}
        self.limit = si(spec.get("energy_tolerance", default_tolerance[self.mode]), "dimensionless")
        if self.limit <= 0:
            raise ValueError("Energy tolerance must be positive.")
        self.state_limit = si(spec.get("state_tolerance", 1.e-4), "dimensionless")
        if self.state_limit <= 0:
            raise ValueError("State tolerance must be positive.")
        self.refinement = refinement
        self.compare = self.mode == "scientific" and not refinement
        self.max_difference = 0.
        self.uniform = _vector(spec, "acceleration", "acceleration")
        self.origin = _vector(spec, "origin", "length")
        self.softening = si(spec.get("softening", 0.), "length")
        if self.softening < 0:
            raise ValueError("Gravity softening must be nonnegative.")
        self.gravity = spec.get("gravity", False)
        self.adaptive = spec.get("adaptive", self.mode in ("scientific", "hybrid"))
        if type(self.gravity) is not bool or type(self.adaptive) is not bool:
            raise ValueError("Choose true or false for gravity and adaptive.")
        self.bodies = spec.get("bodies")
        if not isinstance(self.bodies, list) or not self.bodies:
            raise ValueError("Supply at least one physical body.")
        self.samples = 1 + (self.steps + self.every - 1)//self.every
        self.memory = (len(self.bodies)*2048 + 2048)*self.samples + len(self.bodies)*4096
        if self.compare:
            self.memory *= 2
        budget = _positive_int(spec.get("memory_budget_bytes", 64*1024**2), "memory_budget_bytes")
        if self.memory > budget:
            raise ValueError(f"Estimate {self.memory} bytes exceeds budget {budget}. Increase sample_every or the budget.")
        self.world = _world(self.bodies, self.gravity, self.softening)
        self.particles = self.world.particles
        self.names = [b["name"] for b in self.bodies]
        if len(set(self.names)) != len(self.names):
            raise ValueError("Body names must be unique.")
        links = spec.get("thermal_links", [])
        if not isinstance(links, list):
            raise ValueError("thermal_links must be a list of connections.")
        self.thermal = ThermalNetwork(self.bodies, links, spec.get("ambient_temperature", 293.15))
        self.lamps = []
        self.receivers = []
        for i, body in enumerate(self.bodies):
            watts = si(body.get("luminosity", 0.), "power")
            area = si(body.get("absorption_area", 0.), "area")
            if watts < 0 or area < 0:
                raise ValueError("Luminosity and effective absorbing area must be nonnegative.")
            if watts:
                self.lamps.append((i, watts))
            if area:
                self.receivers.append((i, area))
        if self.receivers and not self.lamps:
            raise ValueError("An absorbing area needs an external light source.")
        self.thermal_active = bool(self.receivers or links or any(
            "radiating_area" in b or "power" in b for b in self.bodies))
        self.external_heat = 0.
        self.max_error = 0.
        self.index = self.substeps = 0
        self.key = _digest([SOLVER, spec])
        self.initial_heat = self.thermal.thermal_energy()
        self.initial_positions = [p.position for p in self.particles]
        self.peak_speeds = [math.hypot(*p.velocity) for p in self.particles]
        self._measured = None
        self.initial_mechanical, self.scale, _ = self._mechanics()
        self.initial_momentum = self._momentum()
        self.mass = math.fsum(p.mass for p in self.particles)
        self.acceleration = self._acceleration()
        self.limitations = [
            "Local Cartesian XYZ in metres relative to origin_m. Positions and velocities use binary64.",
            "Point masses without collisions, drag, relativity or radiation pressure.",
            "Fixed material properties. Temperatures describe uniform bodies linked by fixed conductances.",
            "Energy balance is an internal consistency check. Validate trajectory and temperatures independently.",
        ]
        if self.lamps:
            self.limitations.append("Prescribed isotropic luminosity, inverse-square flux and effective area. "
                                    "No shadowing, light travel delay or source depletion.")
            self._absorbed_power()
        if self.softening:
            self.limitations.append(f"Plummer softening {self.softening:g} m modifies short-distance gravity.")

        self.reference = Experiment(spec, refinement=True) if self.compare else None

    def _momentum(self):
        return [math.fsum(p.mass*p.velocity[i] for p in self.particles) for i in range(3)]

    def _mechanics(self):
        """Return mechanical energy, characteristic energy and minimum dynamical time."""
        if self._measured is not None:
            return self._measured
        terms = []
        timescale = math.inf
        for i, p in enumerate(self.particles):
            terms.append(.5*p.mass*_dot(p.velocity, p.velocity))
            terms.append(-p.mass*_dot(p.position, self.uniform))
            if self.gravity:
                potentials = []
                for j in range(i):
                    q = self.particles[j]
                    distance = math.hypot(math.dist(p.position, q.position), self.softening)
                    if distance < 1.e-15:
                        raise ValueError("Unresolved close encounter. Check positions or specify physical softening.")
                    potentials.append(-G*p.mass*q.mass/distance)
                    relative_speed = math.dist(p.velocity, q.velocity)
                    timescale = min(timescale, distance * math.sqrt(distance/(G*(p.mass+q.mass))),
                                    distance/relative_speed if relative_speed else math.inf)
                terms.append(math.fsum(potentials))
        if not all(math.isfinite(x) for x in terms):
            raise ValueError("Mechanical state exceeds floating-point range.")
        self._measured = math.fsum(terms), math.fsum(map(abs, terms)), timescale
        return self._measured

    def _acceleration(self):
        if not self.gravity:
            return [self.uniform]*len(self.particles)
        return self.world.interaction_accelerations(self.uniform)

    def _absorbed_power(self):
        power = [0.] * len(self.particles)
        for i, watts in self.lamps:
            fraction = 0.
            for j, area in self.receivers:
                if i == j:
                    raise ValueError("Source and absorber must be separate bodies.")
                r = math.dist(self.particles[i].position, self.particles[j].position)
                if r <= 0:
                    raise ValueError("Radiation source and receiver coincide.")
                factor = area / (4*math.pi*r*r)
                fraction += factor
                power[j] += factor*watts
            if fraction > 1:
                raise ValueError("Receivers intercept more than the available luminosity.")
        return power

    def _advance(self, dt):
        incident = self._absorbed_power() if self.receivers else None
        # Kick / drift / kick. The second force evaluation becomes the next step's first.
        for p, a in zip(self.particles, self.acceleration):
            p.velocity = _add_scaled(p.velocity, a, .5*dt)
            p.position = _add_scaled(p.position, p.velocity, dt)
        self._measured = None
        self.acceleration = self._acceleration()
        for p, a in zip(self.particles, self.acceleration):
            p.velocity = _add_scaled(p.velocity, a, .5*dt)
        if self.thermal_active:
            if incident is None:
                self.external_heat += self.thermal.step(dt)
            else:
                mean = [.5*(a+b) for a, b in zip(incident, self._absorbed_power())]
                self.external_heat += self.thermal.step(dt, extra_power=mean)
        self.substeps += 1

    def advance_sample_clock(self, cancelled):
        left = self.step
        while left > 0:
            if cancelled and cancelled():
                raise InterruptedError("Simulation cancelled.")
            _, _, scale = self._mechanics()
            dt = min(left, .02*scale) if self.adaptive else left
            if self.mode == "cinematic":
                dt = min(dt, .5*self.step)
            if self.thermal_active:
                dt = min(dt, self.thermal.stable_step())
            if self.refinement:
                # Halve the solver interval, never the authored sampling clock.
                dt = min(dt, .5*self.step)
                if self.adaptive:
                    dt = min(dt, .01*scale)
                if self.thermal_active:
                    dt = min(dt, .5*self.thermal.stable_step())
            if left-dt == left or not 0 < dt <= left:
                raise ValueError("Cannot resolve physical time scale. Reduce step or revise initial conditions.")
            self._advance(dt)
            left -= dt
        self.index += 1
        self.world.time_seconds = self.index*self.step
        if self.reference:
            self.reference.advance_sample_clock(cancelled)

    def _state_difference(self):
        # Use local travel, not a distant origin or another body's mass, as the scale.
        differences = []
        duration = self.step * self.steps
        for i, (p, q) in enumerate(zip(self.particles, self.reference.particles)):
            # A body can return to rest at an orbital turning point. Retain its own
            # characteristic speed so a vanishing denominator cannot dominate the run.
            speed = max(self.peak_speeds[i], math.hypot(*q.velocity), math.hypot(*p.velocity))
            self.peak_speeds[i] = speed
            length = max(math.dist(q.position, self.initial_positions[i]), duration*speed/math.tau)
            temp = self.reference.thermal.temperatures[i]
            differences.extend((math.dist(p.position, q.position)/max(1.e-300, length),
                                math.dist(p.velocity, q.velocity)/max(1.e-300, speed),
                                abs(temp-self.thermal.temperatures[i])/max(1.e-300, temp)))
        return max(differences)

    def diagnostics(self):
        mechanical, scale, _ = self._mechanics()
        heat = self.thermal.thermal_energy()
        momentum = self._momentum()
        expected = _add_scaled(self.initial_momentum, self.uniform, self.mass*self.world.time_seconds)
        residual = math.dist(momentum, expected)
        mech_error = abs(mechanical-self.initial_mechanical)/max(self.scale, scale, 1.e-300)
        heat_error = abs(math.fsum((heat, -self.initial_heat, -self.external_heat)))/max(
            abs(heat), abs(self.initial_heat), abs(self.external_heat), 1.e-300)
        if not all(math.isfinite(x) for x in (heat, heat_error, mech_error, residual, mechanical+heat)):
            raise ValueError("Non-finite state. Check the solver step and input units.")
        error = max(mech_error, heat_error)
        self.max_error = max(self.max_error, error)
        comparisons = {}
        if self.reference:
            refined = self.reference.diagnostics()
            self.max_error = max(self.max_error, refined["max_relative_energy_error"])
            difference = self._state_difference()
            if not math.isfinite(difference):
                raise ValueError("Non-finite step refinement error.")
            self.max_difference = max(self.max_difference, difference)
            comparisons = dict(refined_energy_error=refined["relative_energy_error"],
                               max_relative_state_difference=self.max_difference, peak_speeds_m_s=self.peak_speeds.copy(),
                               refined_substeps=self.reference.substeps)
        return dict(energy_j=mechanical+heat, mechanical_j=mechanical, thermal_j=heat, **comparisons,
                    external_heat_j=self.external_heat, momentum_kg_m_s=momentum,
                    momentum_residual_kg_m_s=residual, relative_energy_error=error,
                    mechanical_relative_error=mech_error, thermal_relative_error=heat_error,
                    max_relative_energy_error=self.max_error, substeps=self.substeps)

    def frame(self, diagnostics):
        bodies = [dict(name=name, position=list(p.position), velocity=list(p.velocity),
                       acceleration=list(a), mass=p.mass, material=p.material, temperature=t)
                  for name, p, a, t in zip(self.names, self.particles, self.acceleration, self.thermal.temperatures)]
        if self.receivers:
            for body, power in zip(bodies, self._absorbed_power()):
                body["absorbed_power_w"] = power
        data = dict(step=self.index, time_s=self.world.time_seconds, bodies=bodies, diagnostics=diagnostics)
        if self.reference:
            data["refinement"] = self.reference.frame(self.reference.diagnostics())
        return data

    def restore(self, checkpoint):
        if not isinstance(checkpoint, Mapping) or checkpoint.get("experiment") != self.key:
            raise ValueError("Checkpoint belongs to another experiment or solver revision.")
        frame = checkpoint.get("frame")
        if not isinstance(frame, Mapping) or _digest(frame) != checkpoint.get("checksum"):
            raise ValueError("Checkpoint is incomplete or corrupt.")
        self.index = frame["step"]
        if (type(self.index) is not int or not 0 <= self.index <= self.steps
                or frame["time_s"] != self.index*self.step
                or [row["name"] for row in frame["bodies"]] != self.names):
            raise ValueError("Incompatible checkpoint state.")
        self.world.time_seconds = frame["time_s"]
        for i, row in enumerate(frame["bodies"]):
            p = self.particles[i]
            p.position = _vector(row, "position", "length")
            p.velocity = _vector(row, "velocity", "velocity")
            self.thermal.temperatures[i] = si(row["temperature"], "temperature")
        self._measured = None
        self.acceleration = self._acceleration()
        d = frame["diagnostics"]
        self.external_heat = d["external_heat_j"]
        self.max_error = si(d["max_relative_energy_error"], "dimensionless")
        if self.max_error < 0:
            raise ValueError("Invalid maximum error in checkpoint.")
        self.substeps = d["substeps"]
        if type(self.substeps) is not int or self.substeps < self.index:
            raise ValueError("Invalid checkpoint step count.")
        if self.reference:
            finer = frame.get("refinement")
            self.reference.restore(dict(experiment=self.key, frame=finer, checksum=_digest(finer)))
            self.max_difference = si(d["max_relative_state_difference"], "dimensionless")
            self.peak_speeds = [si(v, "velocity") for v in d["peak_speeds_m_s"]]
            if len(self.peak_speeds) != len(self.names) or min(self.peak_speeds) < 0 or self.max_difference < 0:
                raise ValueError("Invalid motion history in checkpoint.")
        if self.frame(self.diagnostics()) != frame:
            raise ValueError("Checkpoint does not match recomputed physical state.")

    def verification(self):
        return (self.max_error <= self.limit and self.max_difference <= self.state_limit,
                "Mechanical and thermal energy balances and half-step state comparison."
                if self.compare else "Mechanical and thermal energy balances only.")

    def material_records(self):
        return [material_properties(b.get("material", "steel"), b.get("properties")) for b in self.bodies]

    def describe(self):
        return dict(backend="cpu", solver=SOLVER, mode=self.mode, precision="float64",
                    gravity="pairwise" if self.gravity else "off", adaptive=self.adaptive,
                    energy_tolerance=self.limit, state_tolerance=self.state_limit if self.compare else None,
                    estimated_frames=self.samples,
                    estimated_bytes=self.memory, duration_s=self.step*self.steps, origin_m=list(self.origin),
                    limitations=self.limitations, experiment=self.key,
                    units=dict(position="m", velocity="m/s", acceleration="m/s^2", time_s="s",
                               temperature="K", mass="kg", energy_j="J"))


def initial_frame(spec: Mapping[str, Any]) -> dict:
    """Read cell or body initial state without advancing a time step."""
    return simulate(spec, until_step=0)["frames"][0]


def inspect_spec(spec: Mapping[str, Any]) -> dict:
    """Validate the complete experiment and estimate sample storage before running it."""
    if isinstance(spec, Mapping) and spec.get("domain") == "ideal_gas_1d":
        from . import gas_dynamics
        return gas_dynamics.inspect_spec(spec)
    if isinstance(spec, Mapping) and spec.get("domain") == volume_dynamics.DOMAIN:
        return volume_dynamics.VolumeExperiment(spec).describe()
    return Experiment(spec).describe()


def simulate(spec: Mapping[str, Any], *, progress: Callable | None = None,
             cancelled: Callable | None = None, on_sample: Callable | None = None,
             checkpoint: Mapping | None = None, until_step: int | None = None) -> dict:
    """Advance exactly the selected physical interval. Never decimate or switch solvers to fit a budget."""
    if isinstance(spec, Mapping) and spec.get("domain") == "ideal_gas_1d":
        from . import gas_dynamics
        return gas_dynamics.simulate(spec, progress=progress, cancelled=cancelled, on_sample=on_sample,
                                     checkpoint=checkpoint, until_step=until_step)
    factory = (volume_dynamics.VolumeExperiment if isinstance(spec, Mapping) and
               spec.get("domain") == volume_dynamics.DOMAIN else Experiment)
    return run_experiment(factory, spec, progress=progress, cancelled=cancelled, on_sample=on_sample,
                          checkpoint=checkpoint, until_step=until_step)


def to_graph(spec):
    """Represent bodies and thermal edges using the existing procedural simulation graph asset."""
    inspect_spec(spec)
    controls = {k: deepcopy(v) for k, v in spec.items() if k not in ("bodies", "thermal_links")}
    gas = controls.pop("gas", None)
    nodes = [dict(id="domain", operation="physical_domain", values=controls)]
    if "volume" in controls:
        nodes.append(dict(id="grid", operation="volume_grid", values=controls.pop("volume")))
    if gas is not None:
        nodes.append(dict(id="gas", operation="gas_column", values=gas))
    nodes.extend(dict(id=f"body{i}", operation="physical_body", values=deepcopy(body))
                 for i, body in enumerate(spec["bodies"]))
    nodes.extend(dict(id=f"heat{i}", operation="thermal_contact", values=deepcopy(link))
                 for i, link in enumerate(spec.get("thermal_links", ())))
    return dict(schema=SCHEMA, nodes=nodes)


def from_graph(graph):
    _check_fields(graph, {"schema","nodes"}, "scientific graph")
    if graph.get("schema") != SCHEMA or not isinstance(graph.get("nodes"), list):
        raise ValueError("Expected a tc.science.v1 procedural simulation graph.")
    objects, contacts, seen, domain, gas = [], [], set(), None, None
    grid = None
    for node in graph["nodes"]:
        _check_fields(node, {"id","operation","values"}, "scientific node")
        key, op, data = node.get("id"), node.get("operation"), node.get("values")
        if not isinstance(key, str) or not key.strip() or key in seen or not isinstance(data, Mapping):
            raise ValueError("Simulation nodes require unique IDs and named values.")
        seen.add(key)
        if op == "physical_domain" and domain is None and not {"bodies","thermal_links"}.intersection(data):
            domain = dict(data)
        elif op == "volume_grid" and grid is None:
            grid = data
        elif op == "gas_column" and gas is None:
            gas = data
        elif op == "physical_body":
            objects.append(data)
        elif op == "thermal_contact":
            contacts.append(data)
        else:
            raise ValueError(f"Unknown or conflicting scientific node: {op}.")
    if domain is None:
        raise ValueError("Provide one physical_domain node.")
    if "volume" in domain or (domain.get("domain") == volume_dynamics.DOMAIN) != (grid is not None):
        raise ValueError("A 3D domain needs exactly one volume_grid node.")
    if grid is not None:
        if contacts or objects:
            raise ValueError("Volume grids cannot contain point objects or contact links.")
        domain["volume"] = grid
    if "gas" in domain or (domain.get("domain") == "ideal_gas_1d") != (gas is not None):
        raise ValueError("An ideal gas domain needs exactly one gas_column node.")
    if gas is not None:
        domain["gas"] = gas
    domain["bodies"] = objects
    if contacts:
        domain["thermal_links"] = contacts
    return deepcopy(domain)


def export_data(result, path):
    """Write samples to JSON or CSV, or the last sampled point set to legacy ASCII VTK."""
    target = Path(path)
    ext = target.suffix.lower()
    if ext not in (".csv", ".json", ".vtk"):
        raise ValueError("Choose a .csv, .json or .vtk file.")
    if result.get("domain") == volume_dynamics.DOMAIN:
        from .volume_playback import export_grid
        return export_grid(result, target)
    frames = result["frames"]
    scalars = [("temperature","K"),("mass","kg")]
    for key, unit in (("density", "kg_m3"), ("pressure", "Pa"), ("absorbed_power_w","W")):
        if key in frames[0]["bodies"][0]:
            scalars.append((key, unit))
    with target.open("w", encoding="utf-8", newline="") as stream:
        if ext == ".json":
            json.dump(result, stream, allow_nan=False)
        elif ext == ".csv":
            writer = csv.writer(stream)
            writer.writerow(("step","time_s","name","mass_kg","material","x_m","y_m","z_m",
                             "vx_m_s","vy_m_s","vz_m_s","temperature_K","energy_J",
                             "origin_x_m","origin_y_m","origin_z_m", *(k+"_"+u for k, u in scalars[2:])))
            for frame in frames:
                for b in frame["bodies"]:
                    name = b["name"]
                    if name.lstrip().startswith(("=", "+", "-", "@")):
                        name = "'" + name
                    writer.writerow([frame["step"], frame["time_s"], name, b["mass"], b["material"],
                                     *b["position"], *b["velocity"], b["temperature"],
                                     frame["diagnostics"]["energy_j"], *result["origin_m"],
                                     *(b[k] for k, _ in scalars[2:])])
        else:
            last = frames[-1]
            bodies = last["bodies"]
            stream.write(f"# vtk DataFile Version 3.0\nGarden local XYZ metres time_s={last['time_s']}\n")
            stream.write(f"ASCII\nDATASET POLYDATA\nPOINTS {len(bodies)} double\n")
            for b in bodies:
                print(*b["position"], file=stream)
            stream.write(f"VERTICES {len(bodies)} {2*len(bodies)}\n")
            for i in range(len(bodies)):
                print(1, i, file=stream)
            stream.write(f"POINT_DATA {len(bodies)}\nVECTORS velocity_m_s double\n")
            for b in bodies:
                print(*b["velocity"], file=stream)
            for key, unit in scalars:
                stream.write(f"SCALARS {key}_{unit} double\nLOOKUP_TABLE default\n")
                for b in bodies:
                    print(b[key], file=stream)
    return str(target)
