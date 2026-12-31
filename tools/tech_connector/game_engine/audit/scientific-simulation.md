# Garden scientific simulation
31 December 2026 · 3D fields, shape changes and native playback

[Explore eight captured sequences and their controls](../../../.tech_connector/qualification/garden_3d_volumes_20261231/index.html) · [Editor and Python instructions](../../docs/HEADLESS_API.md#shape-an-effect-with-a-mesh)

## Choose what should change

| Goal | What Garden changes | Boundary |
| --- | --- | --- |
| Melt a prop and bring it back | Physics → Mesh Effects → Melt and reform creates a centered, tinted copy of a static OBJ. The [deformer](../native/src/tc_deformers.cpp) updates surface positions, normals and collision. A hold separates melt and return. | Directed motion. It does not conserve material volume. The original asset stays intact. |
| Draw an effect onto a character or prop | Physics → Mesh Effects → Gather particles on mesh links a source actor to a target actor. [Effect playback](../native/src/tc_effects.cpp) supplies seed and age. The [renderer](../native/src/tc_gpu_renderer.cpp) chooses stable points by rest area and follows posed triangles, including attached sections. | World-space particle draws only. Original trajectories, physics, lifetime, alpha and gameplay remain independent. Screen overlays have no spatial target. The target itself stays visible. |
| Start a simulation in the shape of a mesh | In Physics and Simulation use **Use mesh as source**. [Surface sampling](../runtime/mesh_volume.py) handles open geometry. Solid fill requires a closed manifold. Inspect cells and save the graph. | Sampling resolution determines which features survive. A small feature can disappear on a coarse grid. |
| Gather a volume onto a different surface | **Bake to level** can end on a static target or [one sampled pose](../runtime/mesh_targets.py). [Field playback](../runtime/volume_playback.py) moves the display field toward that surface after simulation. | The final formation is art-directed. It is excluded from physical accuracy checks and does not follow subsequent skeletal motion. |

Mesh Effects saves directly to the level, outside viewport undo. Save outstanding edits first. The authoring path checks the mesh, pose and dependencies again before replacing a level. Offline tests include source changes during compilation and an OBJ update that preserved size and timestamp.

## Numerical evidence

[3D solver](../runtime/volume_dynamics.py) · [GPU gas kernel](../native/src/tc_gpu_compute_gas.cpp) · [Analytical checks](../../../.tech_connector/qualification/garden_3d_volumes_20261231/numerics.json) · [Game runs and settings](../../../.tech_connector/qualification/garden_3d_volumes_20261231/gameplay_final/report.json)

- The periodic heat mode's relative L2 error fell from 0.252% on 12³ cells to 0.050% on 24³. The weak pressure wave fell from 14.60% to **7.50%**. Pressure diffusion remains the largest measured accuracy gap. A smaller time step alone cannot establish grid convergence.
- In the default gas case the largest saved-sample differences between CPU double and D3D11 single precision were below 0.00023 K and 0.055 Pa. The mesh-seeded gas example had peak relative mass error below 1.8 × 10⁻⁷ and energy error below 8.3 × 10⁻⁸. Agreement and conservation alone do not establish physical accuracy.
- The CPU liquid case transports heat and dye in a periodic box with a pressure projection. Peak absolute divergence was below 1.7 × 10⁻¹⁵ per second. It has no free surface. The separate CPU thermal case used a 340 K melting point and 46 kJ/kg latent heat. After 1.8 seconds, 0.05207 kg remained solid and 0.12596 kg had melted from an initial 0.17803 kg. Material stays in its cells. Flowing molten material remains open.
- Background for the methods includes the [Euler equations](https://www.clawpack.org/riemann_book/html/Euler.html), [approximate Riemann solvers](https://www.clawpack.org/riemann_book/html/Approximate_solvers.html) and [discrete Fourier transforms](https://numpy.org/doc/stable/reference/routines.fft.html). Measurements above are Garden's own.

## Native render and performance checks

Windows D3D11, RTX 3060 Ti, 1280 × 720. The solver runs before volume playback. One baked field per level, up to 16,777,216 cell samples across the sequence, with two texture samples resident on the GPU. No mobile or other graphics backend was qualified.

- Two passes each exercised 11 Third Person replays of 180 frames. A 2,880-triangle torus seeded 892 cells in a 28 × 28 × 16 grid. Animated output changed from its frozen start and reached its frozen end for all three fields. All nine baked payload hashes and per-sample diagnostics matched between builds. Of 66 paired captures, 58 were identical. Eight had at most six differing pixels, each by one channel level, including in a control. [Depth control](../../../.tech_connector/qualification/garden_3d_volumes_20261231/native/report.json) showed no leakage over 27,040 blocked pixels. The last build measured about 0.68 ms GPU time with no field and 0.76–0.77 ms with playback.
- [Compute timings](../../../.tech_connector/qualification/garden_3d_volumes_20261231/compute_reuse_final.json) cover 15 alternating warm pairs per size, including transfers. The bounded cache reduced 32³ eight-step median wall time from 3.21 to 1.86 ms. All pairs had identical outputs. The uncached 65³ single-step case increased from 15.58 to 15.90 ms.
- [Melt timings](../../../.tech_connector/qualification/garden_3d_volumes_20261231/melt/perf.json) improved from 1.21 to 0.55 ms median active CPU frame time on 3,552 triangles, with 96 unchanged paired captures. The separate reform check matched the original at frames 105 and 120.
- [Particle timings](../../../.tech_connector/qualification/garden_3d_volumes_20261231/formation_perf/comparison.json) cover 3,200 particles with a moving skinned target. Reusing joint matrices, caching triangle selection and parallelizing independent samples reduced median render wall time from 6.34 to 2.48 ms. All 160 release capture pairs matched, including controls. Free particles alone were slightly slower in the concurrent runs. Timings include workload variability.
- [John pose comparison](../../../.tech_connector/qualification/garden_3d_volumes_20261231/workspace/john/mesh.json) used 28,982 vertices and 241 joints. The test import normalized weights, including 881 rows outside tolerance, on a copy. Maximum vertex discrepancy against direct skinning was 0.89 µm for that running pose. This bounds the target calculation only. The grid representation remains coarser.

### Separate CPU particle workload

A 20,000-particle cinematic tick took 376 ms during a concurrent replay and exceeded the existing 250 ms test limit. This isolated peak cannot be attributed to one cause. [The CPU path](../runtime/tc_simulation_native_backend_service.py) gathered full arrays through Boolean masks, calculated a distance field for unbounded uniform forces and materialized two lists of lists before readback. It now uses contiguous slices when possible, broadcasts constant fields, and streams triples directly. Mixed pinned and dynamic rows retain masked updates.

[Ten alternating pairs](../../../.tech_connector/qualification/garden_3d_volumes_20261231/particle_pairs.json) on the same inputs measured 148.16 → 99.15 ms median wall time. Median integration dropped from 27.48 to 3.56 ms and readback from 19.98 to 9.74 ms. All position and velocity hashes matched, including separate mixed-force cases. Upload still took 56.34 ms. This is a stress measurement above a 60 Hz frame budget. The existing threshold was unchanged.

## Earlier baseline

30 December 2026 · Local engineering qualification

[Open the workspace captures and numerical measurements](../../../.tech_connector/qualification/garden_multiphysics_20261230/index.html) · [Reproduce through the editor API](../../docs/HEADLESS_API.md#physics-and-simulation) · [Gameplay FX and deformation](fx-destruction-deformation.md)

Garden can now create, run, inspect, revise, save and export small SI experiments inside Tech Connector. The desktop Python runtime owns these calculations. The existing D3D11 game renderer and interactive FX preview have separate verification. A scientific trajectory is not yet a standalone cooked C++ gameplay solver.

## Architecture examined before the change

| Existing path | Observation | Choice |
| --- | --- | --- |
| [SimulationWorld](../runtime/tc_simulation_service.py) | Particle masses, pair forces, Barnes–Hut, constraints, thermal thresholds and sparse volumes already exist. World stepping includes game-specific constraints, drag and material state changes. Its scale contract accepted symplectic Euler. | Expose its existing force accumulation without advancing state. Use those forces twice per velocity Verlet step with reuse of the last evaluation. Do not change the default game integrator or reinterpret existing temperatures. |
| [Exotic worlds](../runtime/tc_exotic_simulation_service.py) | Includes binary systems, rings, magnetosphere and accretion examples. A preset name or a convincing effect does not validate physical units. | Keep them available. Use separate, explicitly idealized initial conditions for measured experiments. |
| [Simulation IR](../runtime/tc_simulation_ir_service.py), native provider and GPU services | Existing CPU, sparse volume, magnetic and particle-in-cell paths have distinct coverage. They do not establish parity for thermal exchange or adaptive celestial integration. | Keep existing providers. The new solver reports CPU float64 and rejects explicit unsupported backends. Automatic selection uses the only qualified backend for these domains. |
| [Simulation asset service](../assets/simulation_asset_service.py), [product execution](../runtime/simulation_product_runtime_service.py) | A project asset, dependency checks and graph execution exist. The legacy graph is a basic value evaluator. | Store versioned domain, body, gas and thermal contact nodes in the same graph asset family. Reject incompatible connections. Legacy graphs keep their previous runtime. |
| [Garden editor](../../ui/game_engine/engine_workspace.py), render bridge and FX preview | Gameplay previews run on a presentation clock. Technical artists need reproducible spatial and thermal measurements even when an effect is occluded. | Use an analytical XY and one-dimensional view, sampled independently of scene rendering. The UI worker has pause, cancellation, progress and a cached timeline. |
| [Editor API](../assets/editor_python_api.py) and shared operation registry | Native receipts verify transport and writes. Some simulation operations return measurements or paused states. | Separate the inner physical verdict and checkpoint from delivery. Expose discover, create, inspect, update and evaluate operations. Validate graph inputs before writing. A saved graph can still fail its physical tolerances. |

## Implemented numerical models

- [Units and materials](../runtime/physical_quantities.py) convert finite SI values or dimensional strings. Nine illustrative presets cover solids, water, air, plasma and molecular gas. Rendering shaders are independent. A metadata field for a material property does not imply a solver for it. Constant conductivity and heat capacity are approximations. These are not certified material data.
- [Shared runner](../runtime/experiment_runner.py) owns time sampling, callbacks, cancellation, completion and checkpoint identity. [Scientific simulation](../runtime/scientific_simulation.py) supplies local double-precision coordinates, a separate origin, exact pair iteration, velocity Verlet, optional adaptive substeps and uniform acceleration. Gravity scales quadratically in body count. This path does not silently switch to tree gravity. SI gravitational constant and astronomical length follow [JPL](https://ssd.jpl.nasa.gov/astro_par.html).
- [Thermal model](../runtime/thermal_exchange.py) integrates fixed contacts using conductance or area, length and conductivity. It treats each body as one temperature, applies power and gray radiation to a prescribed ambient temperature, and accounts for net heat added. It uses step-doubled RK4 with a stability bound. Thermal radiation uses the [NIST Stefan–Boltzmann value](https://physics.nist.gov/cuu/pdf/wallet_2022.pdf). The moving absorber samples unobstructed inverse-square flux along its computed orbit. The source is externally maintained. Source depletion, occultation, radiation pressure, phase transitions and internal fluid transport are excluded.
- [One-dimensional gas](../runtime/gas_dynamics.py) advances cell mass, momentum and total energy with an explicit first-order finite-volume HLLC flux. It enforces a wave-speed time step, counts HLL fallbacks and includes the reaction impulse from reflecting walls. Constant heat capacity ratio, no viscosity, no material mixing. [Euler reference](https://www.clawpack.org/riemann_book/html/Euler_approximate.html) and [shock tube setup](https://www.clawpack.org/gallery/pyclaw/gallery/shocktube.html).
- [Simulation workspace](../../ui/game_engine/scientific_workspace.py) is available under Tools and Physics. The project stores the definition, not the live worker. Undo and redo edit the setup. Run again after a change. JSON retains measurements and resume data, CSV records time samples, VTK records the final point set. Markers and false colors are analytical. No live DCC round trip was tested.

### What the verdict establishes

The default scientific mode compares the body state against a second integration using shorter steps. Its default normalized limits are 1e-5 for balance and 1e-4 for state differences. The mechanical energy scale uses magnitudes of energy terms. Heat balance uses its own energy scale. A body's near-zero final velocity is compared against its historical speed scale. The gas check uses twice the cell count, 1e-9 relative mass and energy limits and 0.05 normalized grid difference. A refinement comparison measures sensitivity. Correlated errors can survive it.

Realtime, cinematic and hybrid profiles use different budgets or substep defaults and skip the scientific reference pass. They are not separate device backends. Hybrid has no arbitrary per-stage device scheduler yet. The memory check estimates sample storage. It never silently decimates output. Explicitly choose another sampling interval or budget. Step count, sample interval and coordinate origin participate in checkpoint identity. JSON checksums detect accidental changes. They are not proof of trusted provenance.

## Measurements

Three warmed CPU runs per template after authoring, reopening, cooking and executing an isolated asset. All sampled states repeated exactly. The shared editor tool resumed a JSON midpoint checkpoint and produced the same final checkpoint for every template. A separate run measured peak additional Python allocations with tracemalloc. Elapsed times exclude asset creation, UI painting and exports. No FPS, process-wide memory or device-class guarantee is inferred.

| Preset | Samples | Median ms | Peak traced MiB | Peak relative energy error | Refinement difference |
| --- | ---: | ---: | ---: | ---: | ---: |
| binary_star | 241 | 172.41 | 1.28 | 3.021e-11 | 3.125e-05 |
| orbit | 241 | 179.06 | 1.28 | 3.021e-11 | 3.125e-05 |
| irradiated_orbit | 241 | 974.80 | 1.33 | 3.513e-07 | 4.416e-06 |
| projectile | 241 | 19.69 | 0.87 | 1.315e-14 | 1.957e-14 |
| heat_exchange | 241 | 49.98 | 1.22 | 0 | 7.064e-11 |
| heated_rod | 241 | 174.39 | 4.56 | 6.129e-16 | 3.156e-11 |
| radiative_cooling | 241 | 39.25 | 0.89 | 1.374e-15 | 1.738e-12 |
| shock_tube | 17 | 229.41 | 2.36 | 0 | 0.01002 |

[Raw timings](../../../.tech_connector/qualification/garden_multiphysics_20261230/numerical_review.json) · [Test log](../../../.tech_connector/qualification/garden_multiphysics_20261230/final_checks.log)

Independent checks include uniform gravity with a maximum sampled projectile error of 1.30e-13 m or less. Returning to the start after one circular orbit differed by 3.99e-5 of the radius, about 0.004%. Doubling the number of steps reduced this error about fourfold. The two-block hot temperature differed from the analytical exponential by at most 2.50e-8 K. The absorber intercepted about 136–469 kW. That range is a model output, not an observed stellar measurement.

The tube's measured shock front was 1.13 mm from the reference at 128 cells, within one 7.81 mm cell. Mean density errors against the Riemann solution dropped from 0.02385 to 0.01533 to 0.00969 kg/m³ at 64, 128 and 256 cells. A coarse mesh smears the wave even when the global conservation residuals are zero to printed precision.

## Dependency assessment

No new runtime packages or third-party binaries were added. These are candidate evaluations, not approvals for distribution. Review the specific version, build flags, optional dependencies and notices before packaging.

| Candidate | Suitability and constraints |
| --- | --- |
| [REBOUND](https://github.com/hannorein/rebound) | Mature [integrators](https://rebound.hanno-rein.de/integrators/) make it useful as an independent orbital reference. Its repository identifies GPL-3.0. Evaluate in a separate qualification environment before considering redistribution. A second native runtime is unnecessary for the current direct solver. |
| [AMReX](https://github.com/AMReX-Codes/amrex) | Candidate for block-adaptive meshes and heterogeneous devices. The [license](https://raw.githubusercontent.com/AMReX-Codes/amrex/development/LICENSE) includes source and binary notice conditions. Native builds, device toolchains and parallel runtime support need a maintenance and platform matrix. |
| [Castro](https://amrex-astro.github.io/Castro/) | BSD-licensed AMReX application for compressible stellar physics. Useful for future reference cases. Its mesh, parallel and microphysics dependencies exceed the current desktop tube experiment. |
| [Nyx](https://amrex-astro.github.io/Nyx/) | BSD-licensed cosmology application. Evaluate through datasets and offline comparisons before adopting MPI, C++ and Fortran build requirements. |
| [OpenVDB](https://www.openvdb.org/) | Candidate for sparse grid exchange and NanoVDB display. [MPL 2.0](https://www.openvdb.org/license/) and dependency notices need version review. It does not supply a conservation solver. |
| [Clawpack](https://www.clawpack.org/) | Finite-volume comparison reference. Keep the independent tube tests and check [license terms](https://www.clawpack.org/license.html) and platform packaging before optional integration. |

## Remaining work in dependency order

1. Extend the node editor with physical ports, dimensional equation validation, local frame hierarchies, runtime solver registration and asynchronous resource telemetry. Test mixed controls, multiple devices and stricter reference datasets. Provider-independent API routing has offline coverage. Neither paid nor local model benchmarks ran.
2. Extend the tube to multidimensional conservative gas and liquid transport. Couple grids to heat conduction, buoyancy and moving solids. Validate hydrostatics and fluid flow. Add real volume and field rendering, probes, CPU/GPU convergence and cache interchange tests.
3. Add self-gravitating gas, dust, magnetic and radiative transfer coupling before treating nebulae, stellar winds, collapse or disk scenes as measured models. Existing presentation presets cannot substitute for those tests.
4. Require independent references for lensing, relativistic and cosmological approximations. Establish distributed checkpoint equivalence and cross-platform reproducibility. Validate USD, Alembic, OpenVDB and HDF5 export through the individual host bridges.

See the [changed-file inventory](../../../.tech_connector/qualification/garden_multiphysics_20261230/files.txt) and [gameplay evidence](../../../.tech_connector/qualification/garden_fx_execution_20261230/index.html) for the related work.
