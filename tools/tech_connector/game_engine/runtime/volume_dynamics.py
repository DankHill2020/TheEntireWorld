"""Cell-centered SI scalar fields and a staggered, divergence-free liquid velocity.

Arrays use z, y, x storage. Vector components, dimensions and lengths always use
x, y, z. These grids are distinct from the gameplay sparse smoke approximation.
"""

from __future__ import annotations

import base64
import math

import numpy as np

from .experiment_runner import MODES, _check_fields, _digest, _positive_int, run_experiment
from .physical_quantities import material_properties, si

DOMAIN = "volume_3d"
SOLVER = "garden.grid3d.v1"
AXES = (2, 1, 0)
PRESETS = {
    "gas_cloud": "Expanding pocket of warm air",
    "heated_liquid": "Buoyant dye in a liquid",
    "thermal_diffusion": "Heat spreading through a solid",
}


def template(name):
    volume = dict(shape=[16, 16, 16], size=[1., 1., 1.], boundary="periodic",
                  profile="gaussian", center=[.43, .37, .53], radius=.135, temperature=300.)
    if name == "gas_cloud":
        volume.update(model="ideal_gas", density=1.18, temperature_delta=200., thermal_conductivity=.026,
                      gas_constant=287.05, gamma=1.4, boundary="reflecting")
        dt = 1.e-5
    elif name == "heated_liquid":
        volume.update(model="liquid", density=1000., temperature_delta=35., thermal_conductivity=.6,
                      specific_heat=4184., viscosity=.001, expansion=.00021, acceleration=[0., -9.80665, 0.])
        dt = .06
    elif name == "thermal_diffusion":
        volume.update(model="solid", density=8960., specific_heat=385., temperature_delta=220.,
                      size=[.1, .1, .1], boundary="reflecting", thermal_conductivity=401.)
        dt = .025
    else:
        raise ValueError(f"Unknown 3D experiment {name!r}")
    return dict(domain=DOMAIN, backend="auto", mode="scientific", step=dt, steps=24,
                sample_every=4, bodies=[], volume=volume)


def _xyz(values, dimension):
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ValueError(f"Supply three {dimension} components in XYZ order.")
    return tuple(si(x, dimension) for x in values)


def _positive(value, dimension):
    v = si(value, dimension)
    if v <= 0:
        raise ValueError(f"Expected positive {dimension}.")
    return v


def _next(values, axis, walls):
    result = np.roll(values, -1, axis=axis)
    if walls:
        index = [slice(None)]*values.ndim
        index[axis] = -1
        result[tuple(index)] = values[tuple(index)]
    return result


def _diffusion(values, spacing, walls):
    """Divergence of shared face gradients, zero heat flux on reflecting boundaries."""
    derivative = np.zeros_like(values)
    for axis, dx in zip(AXES, spacing):
        flux = (_next(values, axis, walls)-values)/(dx*dx)
        derivative += flux - np.roll(flux, 1, axis=axis)
    return derivative


def _divergence(faces, spacing):
    return sum((u-np.roll(u, 1, axis=axis))/dx for u, axis, dx in zip(faces, AXES, spacing))


def _transport(values, faces, spacing):
    """Conservative first-order upwind transport. faces[i] is on the high side of each cell."""
    fluxes = [u*np.where(u >= 0, values, np.roll(values, -1, axis=axis))
              for u, axis in zip(faces, AXES)]
    return -_divergence(fluxes, spacing)


def _gas_fields(q, gamma, gas_constant):
    rho = q[..., 0]
    if not np.isfinite(q).all() or rho.min() <= 0:
        raise ValueError("Invalid density or nonfinite gas state. Reduce the interval or check input scales.")
    velocity = q[..., 1:4]/rho[..., None]
    pressure = (gamma-1.)*(q[..., 4]-.5*np.einsum("...k,...k->...", q[..., 1:4], velocity))
    if pressure.min() <= 0 or not np.isfinite(pressure).all():
        raise ValueError("Unphysical gas pressure. Check conditions and CFL.")
    return rho, velocity, pressure, pressure/(rho*gas_constant)


def _gas_step(q, dt, spacing, gamma, gas_constant, conductivity, walls):
    """Unsplit Euler fluxes with local Lax-Friedrichs dissipation and Fourier conduction."""
    rho, velocity, pressure, temperature = _gas_fields(q, gamma, gas_constant)
    sound = np.sqrt(gamma*pressure/rho)
    result = q.copy()
    for component, (axis, dx) in enumerate(zip(AXES, spacing)):
        u = velocity[..., component]
        speed = np.abs(u)+sound
        physical = q*u[..., None]
        physical[..., 1+component] += pressure
        physical[..., 4] += pressure*u
        flux = .5*(physical + np.roll(physical, -1, axis=axis)
                   - np.maximum(speed, np.roll(speed, -1, axis=axis))[..., None]
                   * (np.roll(q, -1, axis=axis)-q))
        incoming = np.roll(flux, 1, axis=axis)
        if walls:
            # Mirror the normal velocity. Fluxes on opposite ends of a sealed box
            # are different and neither end transports mass or heat through the wall.
            for target, edge, sign in ((flux, -1, 1.), (incoming, 0, -1.)):
                idx = [slice(None)]*3
                idx[axis] = edge
                idx = tuple(idx)
                target[idx] = 0.
                target[idx+(1+component,)] = (pressure[idx] +
                    q[idx+(1+component,)]*(u[idx] + sign*speed[idx]))
        result -= (dt/dx)*(flux-incoming)
    if conductivity:
        result[..., 4] += dt*conductivity*_diffusion(temperature, spacing, walls)
    return result


class VolumeExperiment:
    """A finite Cartesian domain advanced by Garden's shared experiment runner."""

    def __init__(self, spec):
        _check_fields(spec, {"domain", "mode", "backend", "step", "steps", "sample_every", "bodies",
                            "memory_budget_bytes", "volume", "energy_tolerance", "state_tolerance",
                            "mass_tolerance", "divergence_tolerance"}, "3D experiment")
        if spec.get("domain") != DOMAIN or spec.get("bodies") != []:
            raise ValueError("3D fields require a volume_3d domain and an empty bodies list.")
        self.mode = spec.get("mode", "scientific")
        self.requested = spec.get("backend", "auto")
        if self.mode not in MODES or self.requested not in ("cpu", "gpu", "auto"):
            raise ValueError("Unsupported accuracy mode or backend.")
        self.step = _positive(spec.get("step"), "time")
        self.steps = _positive_int(spec.get("steps"), "steps")
        self.every = _positive_int(spec.get("sample_every", 1), "sample_every")
        if self.steps > 2**53 or not math.isfinite(self.step*self.steps):
            raise ValueError("Unrepresentable physical timeline.")
        self.samples = 1+(self.steps+self.every-1)//self.every
        v = spec.get("volume")
        if not isinstance(v, dict):
            raise ValueError("Supply a physical volume definition.")
        self.model = v.get("model")
        extras = {"ideal_gas": {"gamma", "gas_constant", "velocity", "density_delta"},
                  "liquid": {"viscosity", "expansion", "acceleration", "velocity", "specific_heat"},
                  "solid": {"specific_heat", "melting_point", "latent_heat"}}
        if not isinstance(self.model, str) or self.model not in extras:
            raise ValueError("Choose ideal_gas, liquid or solid.")
        _check_fields(v, {"model", "size", "shape", "boundary", "profile", "source", "center", "radius",
                          "temperature", "temperature_delta", "density", "thermal_conductivity", "cfl"}
                      | extras[self.model], "volume")
        self.gas = self.model == "ideal_gas"
        self.liquid = self.model == "liquid"
        dims = v.get("shape")
        if not isinstance(dims, (tuple, list)) or len(dims) != 3:
            raise ValueError("Specify three cell counts in XYZ order.")
        self.shape = tuple(_positive_int(n, "cell count") for n in dims)
        if min(self.shape) < 3:
            raise ValueError("Use at least three cells on each axis.")
        count = math.prod(self.shape)
        self.compare = self.mode == "scientific"
        if ("melting_point" in v) != ("latent_heat" in v):
            raise ValueError("Supply both melting_point and latent_heat for phase change.")
        self.melting = "melting_point" in v
        self.nfields = 4 if self.gas else (5 if self.liquid else 3 if self.melting else 1)
        self.nstate = 5 if self.gas else (6 if self.liquid else 1)
        # Includes retained Python lists, restart data, diagnostics and numerical scratch.
        per_cell = self.nfields*40 + (2 if self.compare else 1)*self.nstate*12
        self.memory = ((self.samples+1)*(8192+per_cell*count) + count*1024)
        budget = _positive_int(spec.get("memory_budget_bytes", 128*1024**2), "memory_budget_bytes")
        if self.memory > budget:
            raise ValueError(f"3D estimate {self.memory} bytes exceeds {budget}. Increase sample_every or budget.")
        self.size = _xyz(v.get("size"), "length")
        self.spacing = tuple(w/n for w, n in zip(self.size, self.shape))
        self.cell_volume = math.prod(self.spacing)
        if min(self.spacing) <= 0 or not 0 < self.cell_volume < math.inf:
            raise ValueError("Use positive, representable physical lengths.")
        self.laplacian_scale = sum(1./h**2 for h in self.spacing)
        self.boundary = v.get("boundary", "periodic")
        if self.boundary not in ("periodic", "reflecting") or self.liquid and self.boundary != "periodic":
            raise ValueError("Use periodic boundaries for liquids. Gas and solid also support reflecting walls.")
        self.walls = self.boundary == "reflecting"
        self.cfl = _positive(v.get("cfl", .45), "dimensionless")
        if self.cfl > .9:
            raise ValueError("Use a CFL safety factor at most 0.9.")
        self.material = material_properties({"liquid":"water", "ideal_gas":"air", "solid":"copper"}[self.model])
        self.rho = _positive(v.get("density", self.material["density"]), "density")
        self.base = _positive(v.get("temperature"), "temperature")
        self.delta = si(v.get("temperature_delta", 0.), "temperature_difference")
        self.k = si(v.get("thermal_conductivity", self.material["thermal_conductivity"]), "thermal_conductivity")
        if self.k < 0 or self.base + self.delta <= 0:
            raise ValueError("Conductivity must be nonnegative and temperature must stay above absolute zero.")
        self.gamma = _positive(v.get("gamma", 1.4), "dimensionless")
        self.R = _positive(v.get("gas_constant", 287.05), "specific_heat")
        if self.gamma <= 1.:
            raise ValueError("Heat capacity ratio must exceed one.")
        self.capacity = (self.R/(self.gamma-1) if self.gas else
                         _positive(v.get("specific_heat", self.material["specific_heat"]), "specific_heat"))
        if self.melting:
            self.melting_point = _positive(v["melting_point"], "temperature")
            self.latent_delta = _positive(v["latent_heat"], "specific_energy") / self.capacity
        self.diffusivity = self.k/(self.capacity*self.rho)
        self.viscosity = si(v.get("viscosity", 0.), "viscosity")/self.rho
        self.beta = si(v.get("expansion", 0.), "expansion")
        self.gravity = _xyz(v.get("acceleration", [0.]*3), "acceleration")
        if self.viscosity < 0 or self.beta < 0 or self.beta*abs(self.delta) > .1:
            raise ValueError("Require nonnegative viscosity and expansion, and a small Boussinesq density change (≤10%).")
        self.backend, self.reason = self._choose_backend(count)
        self.is_gpu = self.backend == "gpu"
        self.energy_limit = _positive(spec.get("energy_tolerance", 1.e-5 if self.is_gpu else 1.e-9), "dimensionless")
        self.mass_limit = _positive(spec.get("mass_tolerance", self.energy_limit), "dimensionless")
        self.state_limit = _positive(spec.get("state_tolerance", .05), "dimensionless")
        self.div_limit = _positive(spec.get("divergence_tolerance", 1.e-8), "dimensionless")
        self.key = _digest([SOLVER, self.backend, spec])
        self.q = self._initial(v)
        self.tracer_initial = float(self.q[1].sum()) if self.liquid else 0.
        self.fine = self.q.copy() if self.compare else None
        self.index = self.substeps = 0
        self.gpu_ms = 0.
        self.gpu_timed = True
        self.gpu_dispatches = self.device_bytes = 0
        self.peak_cfl = self.mass_error = self.energy_error = self.state_error = self.div_error = 0.
        self.initial_mass, self.initial_energy = self._totals(self.q)
        self.adapter = ""
        self._frequency(self.q)

    def _choose_backend(self, count):
        if self.requested == "cpu":
            return "cpu", "CPU requested."
        if not self.gas:
            if self.requested == "gpu":
                raise ValueError("D3D11 gas compute cannot run this physical model. Choose CPU or auto.")
            return "cpu", "Pressure projection and standalone conduction use CPU float64."
        if self.requested == "auto" and (self.compare or count < 32768):
            return "cpu", "CPU float64 for scientific accuracy or small volumes."
        from . import gas_compute
        if count > gas_compute.MAX_CELLS:
            if self.requested == "gpu":
                raise ValueError("Volume exceeds the D3D11 gas compute buffer budget.")
            return "cpu", "Grid exceeds the D3D11 gas compute buffer budget."
        if gas_compute.available():
            return "gpu", "D3D11 hardware with float32 GPU fluxes."
        if self.requested == "gpu":
            raise ValueError("D3D11 gas compute is unavailable. An explicit GPU request requires hardware.")
        return "cpu", "D3D11 compute unavailable. Automatic mode selected CPU float64."

    def _initial(self, v):
        xyz = [(np.arange(n)+.5)/n for n in self.shape]
        xx, yy, zz = xyz[0][None, None, :], xyz[1][None, :, None], xyz[2][:, None, None]
        coords = (xx, yy, zz)
        profile = v.get("profile", "gaussian")
        if profile != "mesh" and "source" in v:
            raise ValueError("Remove the baked source when switching to a procedural profile.")
        if profile == "mesh":
            from .mesh_volume import occupancy
            if "source" not in v:
                raise ValueError("Select a mesh source first.")
            signal = occupancy(v["source"], self.shape)
        elif profile == "gaussian":
            center = _xyz(v.get("center", [.5]*3), "dimensionless")
            radius = _positive(v.get("radius", .135), "dimensionless")
            if min(center) < 0 or max(center) > 1:
                raise ValueError("The normalized center must lie within the volume.")
            r2 = sum((axis-c)**2 for axis, c in zip(coords, center))
            signal = np.exp(-.5*r2/(radius*radius))
        elif profile == "cosine":
            signal = .5 + .5*np.cos(math.tau*xx)*np.cos(math.tau*yy)*np.cos(math.tau*zz)
        elif profile == "uniform":
            signal = np.ones(self.shape[::-1])
        else:
            raise ValueError("Unknown initial profile.")
        t = self.base+self.delta*signal
        velocity = _xyz(v.get("velocity", [0.]*3), "velocity")
        if self.gas:
            density = self.rho + si(v.get("density_delta", 0.), "density")*signal
            if density.min() <= 0:
                raise ValueError("Initial gas density must be positive.")
            energy = density*(self.capacity*t+.5*math.hypot(*velocity)**2)
            return np.stack([density, *(density*u for u in velocity), energy], axis=-1)
        if self.liquid:
            # The finite-volume pressure gradient and divergence share the same Laplacian.
            frequencies = [np.fft.fftfreq(self.shape[0])[None, None, :],
                           np.fft.fftfreq(self.shape[1])[None, :, None],
                           np.fft.fftfreq(self.shape[2])[:, None, None]]
            self.laplace = sum(-4.*np.sin(math.pi*f)**2/h**2 for f, h in zip(frequencies, self.spacing))
            self.laplace[0, 0, 0] = 1.
            return np.stack([t, signal, *(np.full_like(t, u) for u in velocity), np.zeros_like(t)])
        if self.melting:
            # Enthalpy divided by heat capacity. A mesh marks the phase-changing
            # region. Surrounding cells conduct heat with the same sensible capacity.
            self.phase_region = signal if profile == "mesh" else np.ones_like(t)
            return t + (t > self.melting_point) * self.latent_delta * self.phase_region
        return t

    def _phase_fields(self, enthalpy):
        liquid = np.clip((enthalpy-self.melting_point)/self.latent_delta, 0., self.phase_region)
        return enthalpy - self.latent_delta*liquid, liquid

    def _frequency(self, q):
        if self.gas:
            rho, velocity, pressure, _ = _gas_fields(q, self.gamma, self.R)
            c = np.sqrt(self.gamma*pressure/rho)
            return (sum(float(np.max(np.abs(velocity[..., i])+c))/dx for i, dx in enumerate(self.spacing))
                    + 2*self.laplacian_scale*self.k/(self.capacity*float(rho.min())))
        diffusion = 2.*self.laplacian_scale*max(self.diffusivity, self.viscosity)
        if not self.liquid:
            return diffusion
        # Include possible buoyant acceleration before choosing the next substep.
        speed = [float(np.abs(u).max())+self.step*self.beta*abs(g)*abs(self.delta)
                 for u, g in zip(q[2:5], self.gravity)]
        return diffusion+sum(u/h for u, h in zip(speed, self.spacing))

    def _liquid_step(self, q, dt):
        t, dye = q[:2]
        faces = q[2:5]
        predicted = []
        for i, (u, axis) in enumerate(zip(faces, AXES)):
            # Interpolate all advecting velocities onto the control volume of u.
            advectors = [.5*(v+np.roll(v, -1, axis=axis)) for v in faces]
            rate = _transport(u, advectors, self.spacing)
            if self.viscosity:
                rate += self.viscosity*_diffusion(u, self.spacing, False)
            rate -= self.beta*self.gravity[i]*(.5*(t+np.roll(t, -1, axis=axis))-self.base)
            predicted.append(u+dt*rate)
        rhs = _divergence(predicted, self.spacing)*(self.rho/dt)
        transformed = np.fft.fftn(rhs) / self.laplace
        transformed[0, 0, 0] = 0.
        p = np.fft.ifftn(transformed).real
        corrected = [u - dt/(self.rho*h)*(np.roll(p, -1, axis=axis)-p)
                     for u, h, axis in zip(predicted, self.spacing, AXES)]
        out = np.empty_like(q)
        out[0] = t+dt*(_transport(t, corrected, self.spacing)+self.diffusivity*_diffusion(t, self.spacing, False))
        out[1] = dye+dt*_transport(dye, corrected, self.spacing)
        out[2:5] = corrected
        out[5] = p
        return out

    def _cpu_step(self, q, dt):
        if self.gas:
            return _gas_step(q, dt, self.spacing, self.gamma, self.R, self.k, self.walls)
        if self.liquid:
            return self._liquid_step(q, dt)
        temperature = self._phase_fields(q)[0] if self.melting else q
        return q + dt*self.diffusivity*_diffusion(temperature, self.spacing, self.walls)

    def _totals(self, q):
        if self.gas:
            return float(q[..., 0].sum())*self.cell_volume, float(q[..., 4].sum())*self.cell_volume
        t = q[0] if self.liquid else q
        mass = self.rho*math.prod(self.size)
        return mass, float(t.mean())*mass*self.capacity

    def _fields(self, q):
        if self.gas:
            rho, velocity, pressure, t = _gas_fields(q, self.gamma, self.R)
            return dict(temperature=t, density=rho, pressure=pressure,
                        speed=np.sqrt(np.einsum("...i,...i->...", velocity, velocity)))
        if self.liquid:
            return dict(temperature=q[0], tracer=q[1], density=np.full_like(q[0], self.rho), pressure=q[5],
                        speed=np.sqrt(np.einsum("i...,i...->...", q[2:5], q[2:5])))
        if self.melting:
            t, liquid = self._phase_fields(q)
            return dict(temperature=t, liquid_fraction=liquid, solid_fraction=self.phase_region-liquid)
        return dict(temperature=q)

    def advance_sample_clock(self, cancelled):
        left = self.step
        while left > 0.:
            if cancelled and cancelled():
                raise InterruptedError("Simulation cancelled.")
            rate = self._frequency(self.q)
            if not math.isfinite(rate):
                raise ValueError("CFL rate outside the representable range.")
            n = max(1, math.ceil(left*rate/self.cfl))
            if self.mode == "cinematic" and left == self.step:
                n = max(n, 2)
            dt = left/n
            if left-dt == left:
                raise ValueError("Unable to resolve requested time scale.")
            if self.is_gpu:
                from . import gas_compute
                # Keep command latency bounded. The shader checks each internal state.
                batch = min(16, n)
                self.q = gas_compute.simulate(self.q, dt=dt, substeps=batch, spacing=self.spacing,
                                              gamma=self.gamma, gas_constant=self.R,
                                              conductivity=self.k, boundary=self.boundary)
                launch = gas_compute.last_dispatch()
                self.adapter = launch.get("adapter", "")
                self.device_bytes = max(self.device_bytes, launch.get("buffer_bytes", 0))
                self.gpu_dispatches += 1
                self.gpu_timed &= launch.get("gpu_ms") is not None
                self.gpu_ms += launch.get("gpu_ms") or 0.
                self.peak_cfl = max(self.peak_cfl, float(launch["max_cfl"]))
            else:
                batch = 1
                self.q = self._cpu_step(self.q, dt)
                self.peak_cfl = max(self.peak_cfl, dt*rate)
            if self.fine is not None:
                for _ in range(batch*2):
                    if cancelled and cancelled():
                        raise InterruptedError("Simulation cancelled.")
                    sub = dt*.5
                    if sub*self._frequency(self.fine) > 1.:
                        raise ValueError("The reference step is unstable. Decrease CFL.")
                    self.fine = self._cpu_step(self.fine, sub)
            self.substeps += batch
            left = 0. if n == batch else left-dt*batch
        self.index += 1

    def diagnostics(self):
        fields = self._fields(self.q)
        if not np.isfinite(self.q).all() or fields["temperature"].min() <= 0:
            raise ValueError("The solver produced an invalid state.")
        mass, energy = self._totals(self.q)
        mass_error = abs(mass-self.initial_mass)/self.initial_mass
        energy_error = abs(energy-self.initial_energy)/self.initial_energy
        if self.liquid:
            mass_error = max(mass_error, abs(float(self.q[1].sum())-self.tracer_initial)/max(1., self.tracer_initial))
            self.div_error = max(self.div_error, float(np.abs(_divergence(self.q[2:5], self.spacing)).max()))
            if self.q[1].min() < -1.e-9 or self.q[1].max() > 1.+1.e-9:
                raise ValueError("Liquid tracer exceeded its initial bounds.")
        self.mass_error = max(self.mass_error, mass_error)
        self.energy_error = max(self.energy_error, energy_error)
        d = dict(mass_kg=mass, energy_j=energy, max_relative_mass_error=self.mass_error,
                 relative_energy_error=energy_error, max_relative_energy_error=self.energy_error,
                 max_cfl=self.peak_cfl, substeps=self.substeps, max_divergence_per_s=self.div_error)
        if self.melting:
            d["liquid_mass_kg"] = float(fields["liquid_fraction"].sum())*self.rho*self.cell_volume
            d["solid_mass_kg"] = float(fields["solid_fraction"].sum())*self.rho*self.cell_volume
        if self.fine is not None:
            reference = self._fields(self.fine)
            # Normalize perturbations independently. A large background temperature
            # must not swamp a poorly resolved thermal front.
            for key, values in reference.items():
                if not np.isfinite(values).all():
                    raise ValueError("Non-finite reference calculation.")
                if key == "temperature":
                    scale = max(abs(self.delta), np.max(np.abs(values-self.base)), self.base*1.e-5)
                elif key in ("liquid_fraction", "solid_fraction", "tracer"):
                    scale = 1.
                elif key == "speed":
                    scale = max(float(values.max()), float(fields[key].max()), 1.e-5)
                elif key == "pressure" and self.liquid:
                    scale = max(float(np.max(np.abs(values))), .01)
                else:
                    scale = max(float(np.max(np.abs(values))), 1.e-12)
                self.state_error = max(self.state_error, float(np.mean(np.abs(values-fields[key]))/scale))
            d["max_relative_state_difference"] = self.state_error
        return d

    def describe(self):
        limits = ["Uniform Cartesian cells with constant material properties. Temperatures are kelvin.",
                  "Display colors and opacity are transfer functions, not measured radiance."]
        if self.gas:
            limits.append("Inviscid ideal gas, first-order Rusanov flux and Fourier heat conduction. Fronts diffuse.")
        elif self.liquid:
            limits.append("Periodic Boussinesq liquid, gauge pressure, small density changes for buoyancy only. "
                          "No free surface. Energy check covers sensible heat, not mechanical work.")
        elif self.melting:
            limits.append("Enthalpy conduction with latent heat at fixed density and position. "
                          "Mesh cells change phase in a thermally matched bath. No material flow or moving boundary.")
        else:
            limits.append("Heat diffusion in a homogeneous stationary solid without phase change.")
        return dict(domain=DOMAIN, model=self.model, backend=self.backend, solver=SOLVER, mode=self.mode,
                    backend_reason=self.reason, precision="float32" if self.is_gpu else "float64",
                    gravity="buoyancy" if self.liquid else "off", adaptive=True, origin_m=[0., 0., 0.],
                    estimated_frames=self.samples, estimated_bytes=self.memory, duration_s=self.step*self.steps,
                    energy_tolerance=self.energy_limit, mass_tolerance=self.mass_limit,
                    state_tolerance=self.state_limit if self.compare else None,
                    divergence_tolerance=self.div_limit, experiment=self.key, limitations=limits,
                    units=dict(position="m", time_s="s", temperature="K", pressure="Pa", speed="m/s",
                               velocity="m/s", density="kg/m^3", tracer="1", liquid_fraction="1", solid_fraction="1", energy_j="J"))

    def execution_details(self):
        return dict(backend=self.backend, adapter=self.adapter, gpu_dispatches=self.gpu_dispatches,
                    gpu_ms=self.gpu_ms if self.gpu_dispatches and self.gpu_timed else None,
                    device_bytes=self.device_bytes, reference="cpu_float64" if self.compare else None)

    def material_records(self):
        record = dict(name=self.model, phase=self.material["phase"], density=self.rho,
                      thermal_conductivity=self.k, heat_capacity_j_kg_k=self.capacity)
        if self.melting:
            record.update(melting_point=self.melting_point, latent_heat=self.latent_delta*self.capacity)
        if self.gas:
            record.update(gas_constant=self.R, gamma=self.gamma)
        if self.liquid:
            record.update(expansion=self.beta, viscosity=self.viscosity*self.rho)
        return [record]

    def verification(self):
        if self.liquid:
            scope = "Mass, tracer, divergence and sensible heat."
        elif self.gas:
            scope = "Mass and total energy."
        elif self.melting:
            scope = "Sensible and latent heat balance."
        else:
            scope = "Sensible heat balance."
        if self.compare:
            scope += " Compared to CPU float64 with two half-steps per solver step on the same grid."
        return (self.mass_error <= self.mass_limit and self.energy_error <= self.energy_limit
                and self.div_error <= self.div_limit and self.state_error <= self.state_limit
                and self.peak_cfl <= 1.), scope

    def frame(self, diagnostics):
        arrays = [self.q] if self.fine is None else [self.q, self.fine]
        raw = b"".join(q.astype("<f8", copy=False).tobytes() for q in arrays)
        volume = dict(shape=list(self.shape), size=list(self.size),
                      fields={k: a.ravel().tolist() for k, a in self._fields(self.q).items()},
                      state_f64le=base64.b64encode(raw).decode("ascii"))
        return dict(step=self.index, time_s=self.index*self.step, bodies=[], volume=volume, diagnostics=diagnostics)

    def restore(self, checkpoint):
        if not isinstance(checkpoint, dict) or checkpoint.get("experiment") != self.key:
            raise ValueError("Checkpoint does not match this experiment, solver and backend.")
        frame = checkpoint.get("frame")
        if not isinstance(frame, dict) or _digest(frame) != checkpoint.get("checksum"):
            raise ValueError("Corrupt volume checkpoint.")
        self.index = frame["step"]
        if type(self.index) is not int or not 0 <= self.index <= self.steps:
            raise ValueError("Invalid volume checkpoint step.")
        raw = frame["volume"]["state_f64le"]
        count = self.q.size*(2 if self.compare else 1)
        if len(raw) != 4*((count*8+2)//3):
            raise ValueError("Invalid checkpoint size.")
        data = np.frombuffer(base64.b64decode(raw, validate=True), dtype="<f8")
        self.q = data[:self.q.size].reshape(self.q.shape).copy()
        if self.compare:
            self.fine = data[self.q.size:].reshape(self.q.shape).copy()
        d = frame["diagnostics"]
        self.substeps = d["substeps"]
        if type(self.substeps) is not int or self.substeps < self.index:
            raise ValueError("Invalid substep count.")
        self.peak_cfl = d["max_cfl"]
        self.mass_error = d["max_relative_mass_error"]
        self.energy_error = d["max_relative_energy_error"]
        self.state_error = d.get("max_relative_state_difference", 0.)
        self.div_error = d["max_divergence_per_s"]
        if any(v < 0 or not math.isfinite(v) for v in
               (self.peak_cfl, self.mass_error, self.energy_error, self.state_error, self.div_error)):
            raise ValueError("Invalid volume error history.")
        if self.frame(self.diagnostics()) != frame:
            raise ValueError("Volume checkpoint does not match the reconstructed fields.")


def simulate(spec, **options):
    return run_experiment(VolumeExperiment, spec, **options)
