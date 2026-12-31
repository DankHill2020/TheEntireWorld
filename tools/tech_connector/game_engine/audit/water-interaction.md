# Garden water interaction

A wave sheet can support walking or behave as water. Choose the interaction separately from the material. A glossy blue surface can stay solid, and a matte surface can float rigid bodies. Existing levels keep their solid waves.

## First setup

1. Place a static Garden cube. Its pivot is the still-water height. Use positive scale and zero pitch and roll. Yaw is supported.
2. In **Physics → Wave Surface…** select the cube. Set **Width (X)** and **Depth (Z)** for the horizontal footprint. Choose **Water, floats rigid bodies** under **Interaction**.
3. Set the vertical **Water depth**, density and current. Add a separate floor and banks if the pool should contain sinking objects. The depth sets where water forces stop. It does not build collision walls.
4. Place a dynamic rigid body with a box, sphere or capsule collider. Use a positive mass, matching collision layers and a realistic inertia diagonal. A 1 m cube at 500 kg should float halfway down in still fresh water at the default gravity scale. A 1 m cube at 1,500 kg sinks.
5. Save and inspect in Lit. The sheet animates during editing. Run Play in Editor to advance rigid bodies, generate wakes and test interaction. Choose **Solid, supports walking** to retain the waves and turn off water forces. **Restore Cube** removes the wave grid and restores the original collider.

Keep the sheet free of attachments, other deformers, rigid bodies, navigation obstacles and ground responses. The editor preserves custom collision meshes by refusing to replace them. An overlapping solid collider or the global simulation floor can still hold a body above its expected draft. Use an explicit lower floor or disable the global floor for a deep basin.

## Controls

Wave size, amplitude and wavelength use level distance units. Period uses seconds. Direction follows the sheet's local X and Z axes. The current uses world axes. The grid must resolve the shortest projected wavelength with at least four samples. More divisions improve geometry at additional mesh update and rendering cost.

| Water setting | Default | Range | Effect |
|---|---:|---|---|
| `density` | 1000 | (0, 50000] kg/m³ | Higher density gives more lift at equal displacement. |
| `depth` | 4 | (0, 100000] m | Vertical extent below the instantaneous surface. |
| `drag` | 1 | [0, 10] | Quadratic resistance against relative velocity. Zero disables current-driven drift. |
| `angular_damping` | 2 | [0, 100] per second | Reduces spin in proportion to immersion. |
| `flow` | [0, 0] | Each component within ±1000 m/s | Horizontal current along world X and Z. |
| `wake_strength` | 0.35 | [0, 1] | Impact and trail ring amplitude. Zero stops new wakes. |

These ranges validate input. Extreme combinations still require a sensible mass, inertia, world scale, wave resolution and physics timestep. Use smaller timesteps when fast objects could cross the water depth in one step.

## Editor API example

Run this inside a Tech Connector environment with a built native player. Set `project_root` to a disposable project directory. The example creates a level, a 6 × 6 m sheet and a 500 kg test cube. It uses the default material to make the independence of rendering and physics explicit.

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

api = TCEditorAPI(project_root)
level = api.create_asset("tc.level", "FloatLab", folder="Assets/Levels").asset_id
sheet = api.create_level_actor(
    level, "cube", name="Pool", location=(0., 2., 0.), scale=(6., 1., 6.)
)["actor_ids"][0]
wave = dict(amplitude=.05, wavelength=3., period=2., direction=(0., 1.), divisions=48)
api.set_wave_surface(level, sheet, **wave, water={
    "density": 1000., "depth": 2., "flow": [.15, 0.],
    "drag": 1., "angular_damping": 2., "wake_strength": .35,
})
inertia = 500. / 6.
api.apply_playable_world_part(level, {
    "simulation": {"meters_per_world_unit": 1., "floor_enabled": True},
    "entities": [
        {"name": "Float", "transform": {"position": [0., 3., 0.]},
         "render": {"mesh": "builtin:cube", "base_color": [1., .55, .1]},
         "collider": {"shape": "box", "half_extents": [.5, .5, .5]},
         "rigid_body": {"mass": 500., "dynamic": True,
                        "inertia_diagonal": [inertia, inertia, inertia]}},
        {"name": "View", "transform": {"position": [0., 4., -7.]},
         "camera": {"active": True, "look_at": [0., 2., 0.]}}
    ],
})
print(api.sample_wave_surface(level, sheet, u=.5, v=.5, time_seconds=1.))
result = api.inspect_level_runtime_replay(level, [{"frames": 240}])
print(next(a["position"] for a in result["state"]["entities"] if a["name"] == "Float"))
```

To change the current, keep the same wave parameters and supply a partial water mapping. Omitted water keys retain their saved values. Omit `water` entirely to keep the current interaction while editing the waves. The following calls illustrate three separate edits.

```python
api.set_wave_surface(level, sheet, **wave, water={"flow": [-.15, 0.]})
api.set_wave_surface(level, sheet, **wave, water=False)
api.set_wave_surface(level, sheet, enabled=False)
```

`sample_wave_surface` evaluates the authored displaced triangles at the requested UV and time. It cannot observe transient wakes or report a moving body's immersion. Use the runtime diagnostics below for those measurements.

## Solver and limits

- [Wave authoring](../authoring/wave_surfaces.py) cooks the rest triangles. [Player records](../runtime/player_actor_records.py) adds an optional `WATER_V1` row after the wave collider. The fields are the encoded sheet name, density, depth, drag, angular damping, world X and Z current, and wake strength. No row means solid terrain.
- [Runtime core](../native/src/tc_runtime_core.cpp) evaluates the moving mesh from its rest positions before gameplay queries. Water uses the actual displaced triangles and a separate spatial index. It stays out of solid collision, trigger overlap, walkable-ground and movement sweep queries. A wet body still collides normally with other solids. The renderer and solver use the same surface snapshots. Physics substeps share that frame's surface.
- [Water solver](../native/src/tc_water.cpp) samples a 6 × 6 grid of columns on the most vertical box axis. Spheres and capsules use three annular bands and eight angular sectors with analytic end-cap integrals. A column is clipped against its local triangle plane and finite depth. At overlapping sheets, the highest intersecting surface wins per sample, with entity ID breaking exact ties. The dominant sampled sheet labels the contact. This avoids double-counting but does not mix layers of different liquids.
- Density times displaced volume times vertical gravity determines lift. The solver converts lengths to metres with `meters_per_world_unit`. The derivative of displaced volume at the waterline supplies implicit heave stiffness. This stabilizes light props without clipping lift or overriding their equilibrium depth. Reported lift is the instantaneous hydrostatic force before timestep stabilization. The centre of displacement generates pitch and roll torque for boxes and freely rotating capsules. Spin damping still applies to spheres.
- Drag uses projected area, immersed fraction and speed relative to the configured horizontal current. The quadratic velocity change is solved implicitly. The model omits wave orbital velocity, added mass, planing, hull lift, propulsion, trapped air and pressure exchange between neighboring bodies. The finite column footprint approximates narrow banks and steep waves. Large slopes, very low mass, incorrect inertia or sparse grids can still cause intermittent contact.
- Partly immersed moving bodies can generate up to 12 concurrent decaying rings per sheet, with a 1.6 s lifetime and at least 0.14 s between emissions from the same body. The rings travel with the current and affect the displaced surface on subsequent frames. Combined displacement stays within the authored wave amplitude. The rings approximate interaction. They do not conserve fluid volume or model spray.
- The supported interaction is a stationary Y-up free surface for dynamic primitive colliders in standard rigid-body scenes. Kinematic bodies, triggers and arbitrary triangle hulls do not receive buoyancy. A horizontal current does not move the emitter. Swimming controllers, underwater rendering and separate pontoon profile assets are independent workflows.

## Diagnostics and verification

Read `Runtime::water_contacts()` after a tick, or run a cooked level with `tc_player --headless --frames 720 --trace-graph --scene <level.tcruntime>`. Each **TC_WATER** JSON line reports the frame, environment seconds, body and surface names, post-step position, volume-weighted sampled surface height, submerged fraction, displaced cubic metres, lift in newtons, relative speed in m/s and active ring count. Contacts describe the final physics substep. Dry bodies have no row. The trace alone cannot establish a dry control's height.

[Authoring tests](../../tests/test_wave_surfaces.py) cover saved settings, edits, restore and invalid bindings. [Native tests](../native/tests/tc_runtime_core_tests.cpp) check analytic half-box, spherical cap and capsule displacement, off-centre torque, shallow and dry cases, masks, kinematic exclusion, flow, wake reset, unit conversion, tilted sheets and a one-kilogram cube settling to a 1 mm draft within 0.1 mm.

A 720-frame Windows headless replay at 60 Hz placed identical 255 kg boxes in a wet basin and a dry control. The wet body recorded 704 contact frames starting at frame 17. The dry body recorded none. Over frames 181–720 the wet centre averaged 1.568 m and the displaced volume averaged 253.31 L. The still-water equilibrium is 255 L, a 0.66% difference on this moving surface. Reversing the current reversed drift, zero drag stopped drift, zero wake strength suppressed rings and higher fluid density reduced the displaced volume. These are observations for this setup. They do not guarantee the same tolerances for every hull or timestep.

Local qualification evidence is under `.tech_connector/qualification/garden_water_20261231` at the depot root. Refer to `solver-replay.json`, `solver-replay.log`, `sensitivity-current.json`, `solver-ctest.log` and `solver-api-example.log`.
