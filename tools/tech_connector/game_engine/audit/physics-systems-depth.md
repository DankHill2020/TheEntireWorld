# Physics systems, contact mechanics and simulation tools

[Audit overview](README.md) · [Character-specific findings](animation-systems-depth.md) · [World production](world-production-depth.md) · [Simulation foundation](foundation.md)

**Production question.** Can a designer build a forklift, a loading dock, a breakable gate and a floating pallet, tune them in the editor, and predict their behavior in a packaged game? Garden has enough pieces to investigate this seriously. The first priority is resolving discrepancies in contact behavior and controls that expose more precision than the solver provides.

This chapter reviews the current source. Examples are deductions from named implementation paths. No new runtime tests or performance measurements were taken. Proposed acceptance checks appear at the end.

## 1. What happens when bodies touch?

The native [body and collider definitions](../native/include/tc_runtime_core.h#L156) include dynamic and kinematic modes, mass, diagonal inertia, damping, sleep, layer filters and six shape categories. The engine has [cooked geometry](../assets/tc_collision_cook_service.py#L65), [parallel collider preparation](../native/src/tc_runtime_core.cpp#L9238), sorted candidate pairs and [joint solving](../native/src/tc_runtime_core.cpp#L8702). Several details directly affect game design.

### A fast body can be moved by a trigger

The [integration step](../native/src/tc_runtime_core.cpp#L9181) saves the previous position for a body using continuous collision detection. When two shapes finish apart, the [continuous fallback](../native/src/tc_runtime_core.cpp#L9327) checks a swept bound using the sum of their extent lengths. On an estimated hit it repositions dynamic bodies at that time. Only afterward does the [trigger check](../native/src/tc_runtime_core.cpp#L9352) skip the response. A projectile passing through a nonblocking checkpoint can therefore lose travel. Long, thin objects also risk false hits where their bounding volumes overlap but their surfaces miss.

Separate detection from response. Refine candidate hits using the actual shapes, centers, rotation and travel interval. Emit ordered sensor crossings without changing motion. For solid collisions, resolve the earliest confirmed hit and account for remaining travel. Reconcile the crossing with the [end-of-step overlap scan](../native/src/tc_runtime_core.cpp#L8623) to avoid missed or duplicate begin and end events.

### A solver setting cancels itself out

The [player export](../runtime/tc_player_build_service.py#L407) writes a contact iteration count between 1 and 16. The [pair solver](../native/src/tc_runtime_core.cpp#L9368) computes an intermediate fraction and immediately combines it into a single correction.

```text
per_step = 1 − 0.2^(1/n)
resolved = 1 − (1 − per_step)^n = 0.8
```

For any positive count the correction is 80%, apart from rounding. That path does one correction per pair. Raising the count cannot iteratively propagate impulses through a stack there. Joint iterations have a separate loop. Implement repeated contact passes that update shared bodies, or expose the actual correction parameter. Report performed iterations and residual error so users can tell whether tuning helped.

### Rotation, surface materials and rest

The [contact response](../native/src/tc_runtime_core.cpp#L9374) applies normal and tangent impulses to linear velocities. It does not use the contact lever arm to update angular velocity in that path. An off-center blow to a crate needs a rotational response derived from its inertia and the contact point. Include kinematic surface velocity for conveyor belts and moving platforms.

The [global floor](../native/src/tc_runtime_core.cpp#L9209) damps horizontal velocity by friction and elapsed time. The [collider pair](../native/src/tc_runtime_core.cpp#L9377) uses a friction impulse limited by normal impulse and the geometric mean of the two coefficients. Replacing the floor with a mesh can change stopping distance. Decide whether to treat the floor as a normal collider or identify it clearly as a special fallback. Expose material combination and show the resolved pair values. [Unreal physical material properties](https://dev.epicgames.com/documentation/en-us/unreal-engine/physical-materials-reference-for-unreal-engine)

Every [solid contact resets sleep timers](../native/src/tc_runtime_core.cpp#L9357) before the [rest check](../native/src/tc_runtime_core.cpp#L9394). Persistent touching can keep a stack awake even at low speeds. Track connected resting groups and wake them on meaningful impulse, force or support changes. Measure actual active counts and CPU cost.

## 2. Designer tools, filters and queries

Garden exposes [body and constraint editing](../../ui/game_engine/asset_editors/physics.py#L40), [collision previews](../../ui/game_engine/asset_editors/physics.py#L243) and [solver profiles](../../ui/game_engine/asset_editors/physics.py#L413). Different settings reach different stages. Selecting a body should reveal authored and effective mass, center of mass, inertia, cooked shape, units, owner, active constraints and a reason for any override.

The [portable profile evaluator](../runtime/physics_product_runtime_service.py#L27) reads named responses. Physical pairs check reciprocal masks and disabled joint pairs. The [raycast](../native/src/tc_runtime_core.cpp#L9703) filters by query mask, ignored entity and trigger policy. Distinct semantics can be intentional. Present a matrix showing the result for simulation, overlap, weapon trace, ground probe and camera sweep. Pick two objects and inspect exactly which rule chose the result. Compare [Unreal collision responses](https://dev.epicgames.com/documentation/en-us/unreal-engine/collision-response-reference-in-unreal-engine).

The inspected raycast loops over the collider collection. The trigger scan also loops across colliders for each trigger. Profile dense scenes before choosing an acceleration structure. Compare indexed queries with exhaustive results, including unloaded cells, sleeping objects, ties and starting inside geometry. Preserve the exhaustive path as a correctness reference.

## 3. Machines, fluids, breakage and secondary motion

| System | Existing evidence | Next production requirement |
| --- | --- | --- |
| Machines | [Joint definitions](../native/include/tc_runtime_core.h#L193) cover fixed, ball, hinge, slider, distance, spring, cone-twist and six-axis constraints. | Show anchor frames, limits, target and achieved velocity, motor saturation, break load and accumulated drift on the moving machine. |
| Vehicles | [Python dynamics](../runtime/tc_vehicle_dynamics_service.py#L85) accepts wheel rigs. The [native suspension operation](../native/src/tc_runtime_core.cpp#L6978) derives four mounts from chassis extents and casts downward. | Compile authored axle counts, offsets, tire curves and surface channels. Verify steering, braking and lost wheel contact on an asymmetric vehicle. |
| Water | The [pontoon evaluator](../runtime/tc_buoyancy_runtime_service.py#L41) computes forces and torque. The [product helper](../runtime/physics_product_runtime_service.py#L75) returns scalar lift and submerged count. | Use one surface sample for buoyancy, current, drag, splashes, camera and sound. Show each force and prove that shifting cargo changes the hull's attitude. |
| Destruction | [Damage and strain helpers](../runtime/physics_product_runtime_service.py#L47) return threshold and released-piece data. [Simulation fracture](../runtime/simulation_product_runtime_service.py#L111) also selects pieces. | Trace a source bond through actual separation, collision replacement, navigation update, debris pooling, saved state and replicated authority. |
| Cloth, ropes and flexible props | [Secondary motion](../deformation/secondary_motion.py#L96), [coupling](../runtime/tc_multiphysics_coupling_service.py#L99) and [cloth controls](../runtime/tc_cloth_authoring_service.py#L26) establish useful individual stages. | Declare the owner of each attachment, whether reaction forces return to the rigid body, and when visual-only simulation is permissible. |

One additional tuning risk appears in the [portable tire helper](../runtime/physics_product_runtime_service.py#L62). For a curve beginning above zero slip, a sample below the first knot retains the last coefficient. Require a zero starting knot or define endpoint clamping. Inspect tire load against observed traction in the actual player.

Use [Unreal's pontoon workflow](https://dev.epicgames.com/documentation/en-us/unreal-engine/water-buoyancy-component-in-unreal-engine) as a simple visual benchmark. For a character holding the machine controls, make physical IK sample the accepted handle transform. If a hard stop blocks the lever, the hand follows that stop. Prevent the hand target, motor and lever from each correcting the same displacement.

## 4. Timing, portability and diagnosis

The [substep routine](../native/src/tc_runtime_core.cpp#L8676) bounds incoming time and divides it across steps. Use an authoritative fixed interval with carried remainder and a declared backlog policy. Publish the physical units for distances, density, gravity, impulses, torque and damping. Verify equivalent scenes imported in centimeters and meters. Keep display interpolation separate from events and force application. [Box2D simulation stepping](https://box2d.org/documentation/md_simulation.html)

Garden's [simulation provider registry](../runtime/tc_simulation_ir_service.py#L140) offers a customization point. The native rigid-body solver still lives inside the player. Define a narrow provider contract covering body creation, shape cooking, step, query, event delivery, state capture and restoration. Identify unsupported features before building. Version baked collision and save data separately. A second provider should demonstrate compatibility on the common subset while documenting differences. [Godot and Jolt](https://docs.godotengine.org/en/stable/tutorials/physics/using_jolt_physics.html)

Connect [native timing and counts](../native/include/tc_runtime_core.h#L546), [frame replay](../runtime/tc_physics_replay_service.py#L30) and [replication](../runtime/tc_physics_network_service.py#L121) in an inspector. Scrub a recorded frame, select a pair, inspect the first divergent impulse and return to the authored setting. Require a bounded recording budget, visible dropped samples and a clean exit from capture. [Chaos Visual Debugger](https://dev.epicgames.com/documentation/en-us/unreal-engine/capturing-data-with-chaos-visual-debugger)

## 5. Proposed acceptance order

1. **Contact correctness.** Fire identical projectiles with and without a thin trigger. Require matching transforms and velocities, one crossing, no false near-miss hit and no penetration through a solid barrier.
2. **Authoring truth.** Compare center and edge impacts, stack 20 crates and vary contact passes. Record angular response, maximum overlap, time to sleep and actual iteration count.
3. **Integration.** Drive a loaded forklift onto a dock, lift a pallet, break a gate and float the load. Verify mass ownership, limits, current, navigation changes and restored state after reload.
4. **Scale and resilience.** Replay identical inputs at 30, 60 and 144 display FPS, with a stalled frame and a network correction. Require the same authoritative contact order under the declared deterministic configuration. Measure frame-time percentiles, memory and retained resources after ten resets on each qualified target.
