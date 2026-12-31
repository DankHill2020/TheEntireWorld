# Tech Connector game engine

This package contains the headless scene-authoring and runtime systems. It is
safe to use without constructing the desktop UI.

- `assets/` — asset database and collision cooking.
- `authoring/` — rigs, procedural tools, graph programs, and world authoring.
- `deformation/` — skinning, anatomy, weight maps, and deformation contracts.
- `integration/` — DCC bridges, viewer commands, host policy, and transfer.
- `rendering/` — materials, lighting, and upscaling contracts.
- `runtime/` — graph, simulation, geometry, build, and console runtimes.
- `scene/` — coordinate spaces, conversion, USD/FBX, and scene deltas.

Qt editor surfaces live in `tech_connector.ui.game_engine`. DCC-connected
scene presentation lives in `tech_connector.ui.dcc_viewer`.

The [vehicle rig and mechanical IK audit](VEHICLE_RIG_AUDIT.md) traces wheel
settings from the editor to simulation and compares Garden with the Maya,
Blender and 3ds Max rigging tools. See [Bind and bake vehicle wheels](../docs/HEADLESS_API.md#vehicle-rigs-and-wheel-animation) for the current editor workflow, physics settings and host examples. [Mechanical IK](../docs/HEADLESS_API.md#mechanical-ik-for-vehicles) adds unequal wishbones, camber, caster, steering geometry and CV shaft motion. [Geared drive and tire grip](../docs/HEADLESS_API.md#suspension-alignment-and-drivetrain) includes editable four- and six-wheel references. [Surface finishes](../docs/HEADLESS_API.md#hard-surface-finishes) covers paint, brushed metal and rubber.

`tech_connector.engine` is intentionally separate: it is the AI request engine,
not the game engine.

## Windows PC mouse and keyboard preview

The native Player reads movement keys from the packaged scene. New scenes
default to WASD walk, Shift run/sprint, Space jump, C crouch, V prone,
and F melee; the third-person acceptance
fixture deliberately remaps movement to I/J/K/L to test scene-defined bindings.
Drag empty world space with the left, middle, or right mouse button to orbit a
scene's `camera.follow` camera.
Left-click UI buttons, or use Tab/Shift+Tab and Enter; Esc dismisses focused UI
or exits. F5 saves and F6 loads. The fallback HUD shows the scene's actual
movement and jump bindings rather than always claiming WASD.

Mouse-drag orbit is a desktop input path, not a completed third-person camera
or controller acceptance result. In free-3D character scenes, movement and
character facing now follow the horizontal camera orbit: W advances into the
view, while A/D strafe left/right. The 2D movement mode remains world-aligned.
Mouse feel, camera-obstruction feel, visual save/resume facing, and graphical UI
acceptance need an explicit windowed test when the user allows those tests again. No
controller is required to use the keyboard/mouse preview.

The default third-person character is John, with a 167-clip exact 241-joint
baked-pose corpus from Quaternius, 100STYLE, ACCAD, and KayKit. The bundled
caches use integrity-checked, 32-frame random-access compression; a project
materializes only its selected native runtime clips, so the full training and
authoring library does not inflate every game. Idle, walk, jog, sprint, crouch,
four-point prone crawl,
takeoff, airborne, landing, and melee are connected to native motion-matching
and runtime state rather than being editor-only animation samples.

## Get a character back on its feet

Start from a clean copy of the level and generate the ragdoll from the pelvis.
Inspect the selected joints and bind overlaps before saving. Use the existing
walker's animation mapping for the legs. A positive get-up duration lets an
eligible biped brace and stand when the matching authored clip is absent.
Test the fall from both directions and watch the transition back to movement.
On Windows, replay with `mesh_contacts=True` to find the frame, skin influence
and collider with the deepest measured penetration. The check samples the
posed vertices against the floor, oriented boxes and cooked triangle meshes.
Use `mesh_contacts="all"` to catch contact loss between screenshots. Check
the reported frame if the mesh clears the ground during a foot plant or rise.

For crowds, use `add_navigating_characters` to place skinned walkers and editable
goals. Turn on `follow_terrain=True` for ramps, stairs, stacked floors and cooked
triangle terrain. Set the start and goal heights on the intended surfaces,
then set `agent_height` for overhead clearance, the maximum slope in degrees
and the step height in world units. A goal on another floor needs a walkable
connection even when it has the same X and Z as the start.

A walker rides the surface it stands on. To keep the destination on a moving
platform as well, set `goal_platform` to the kinematic entity name. Use the
initial world positions when placing the walker and its destination. Check
arrivals and motion with `review_navigating_crowd`. Set `minimum_carry_m`
to check how far the deck transported the rider. See the
[authoring and replay examples](../docs/HEADLESS_API.md#character-motion-in-shared-scenes).

To let a crowd board or transfer between scheduled platforms, define
`rigid_body.shuttle` on level kinematic boxes. Set the two ends of each trip
with the initial position and an offset. Walkers choose their connections
from the touching dock edges. See [the two-deck example](../docs/HEADLESS_API.md#automatic-boarding-transfers-and-disembarking).

### Walk on a deforming surface

For a rolling surface, set the following fields on an existing centered,
non-trigger triangle collider. Supply the path of your cooked terrain asset.

```json
{
  "shape": "triangle_mesh",
  "collision_asset": "Assets/Surfaces/Dunes.tccollider",
  "terrain_wave": {
    "amplitude": 0.14, "wavelength": 5.5, "period": 4.0,
    "direction": [1, 0], "phase": 0
  }
}
```

Here each vertex rises and falls by 0.14 local units along Y. Crests move
along local X, 5.5 units apart, with one cycle every four seconds. Direction
is a nonzero XZ vector, normalized automatically. Phase is in degrees. Use
positive amplitude, wavelength and period. The actor transform applies after
deformation. Keep the slope and speed within your walkers' movement limits.

Give the entity a render component. Leave its mesh at the default to draw
the cooked triangles with planar UVs, or supply an OBJ with the same triangle
order and positions to retain its UVs. Each simulation tick updates the
surface used by physics, crowd navigation, feet and native rendering. For
waves without pitch or roll, unchanged XZ projections reuse the spatial index.
This control animates a fixed mesh through a traveling wave. It does not
change topology or simulate material flow.

## Animate faces independently on a shared rig

Use `animation.play` or `animation.locomotion` to bind each named character to
its skeleton. Set the optional `actor` input on `facial.set_control` and
`facial.look_at` to the character name, even when the face is a separate skin
attached to that character. For example, two calls in the same graph can use
these `facial.set_control` inputs when the imported rig exposes `jaw_open`.

```json
[
  {"actor": "Lead", "rig": "expressions", "control": "jaw_open", "value": 0.2},
  {"actor": "Partner", "rig": "expressions", "control": "jaw_open", "value": 0.6}
]
```

The native player shares the source rig and mesh data. It evaluates morph
curves on each actor’s own animation clock and applies joint, eye and wrinkle
responses to that actor. Keep both eye positions and the `facial.look_at`
target in the same coordinate system. Yaw and pitch limits default to 38 and
28 degrees. Omitting `actor` addresses the primary character in play or the
standalone preview when there are no characters. An unknown actor fails the
operation. Import a matching facial setup first. A body skeleton alone does
not provide expression controls or morph deltas.

## Starter project behavior

The starter catalog separates catalog coverage from executable runtime parity.
First-person, third-person, side-scroller, top-down, vehicle, VR fallback, AR
fallback, and their named variants author editable input, scene-role, camera,
movement, gameplay-state, and native graph contracts. Validation compiles the
generated level and rejects missing actions, roles, movement modes, or native
operations instead of treating a collection of placeholder assets as playable.
The base first- and third-person contracts explicitly require Move, Look, and
Jump; a player, active player camera, and collidable floor; and native movement,
jump, locomotion-animation, and follow-camera operations. Variant requirements
extend that shared baseline rather than replacing it, and the parity audit
reports the complete action, scene-role, and executable-operation contract.
Each recipe also declares its exact generated spawn identity and transform,
camera identity, FOV and placement, character-controller tuning, and required
starter actors. Project validation reports drift from those defaults without
rejecting an intentional user customization. Native graph entity arguments are
resolved against the authored scene during validation, preventing a starter
project from packaging operations that point at renamed or nonexistent actors.

Top Down and Top Down Strategy author a bounded XZ navigation grid and explicit
scene obstacles. The native Player expands those obstacles by the configured
agent radius, projects a blocked destination to the nearest reachable cell,
and uses deterministic eight-neighbor A* without diagonal corner cutting.
Click-move and strategy command-move share the resulting waypoint follower, so
both avoid the same authored blockers instead of steering directly through
them. An explicit obstacle moved onto the next active waypoint triggers a route
replan to the original destination. Grid manifests fail closed above 262,144
cells. Authored navigation areas apply bounded traversal costs during A*; the
highest-priority area wins when volumes overlap, with stable name ordering as a
tie-breaker. Named one-way or bidirectional off-mesh links add validated graph
edges; link-enabled searches use a zero heuristic so low-cost shortcuts remain
optimal rather than violating A* assumptions. Links may walk directly, teleport
once, apply a one-shot authored jump impulse, or run timed climb and vault
motion. Climb/vault traversal uses smooth interpolation, optional vertical
endpoints, a configurable vault arc, temporary kinematic ownership, progress
state, cancellation, and deterministic restoration of the body's prior physics
mode; start and completion events expose traversal to gameplay and UI.
Per-agent navigation profiles can override collision radius and area costs,
exclude named areas, and allow only the authored walk, jump, teleport, climb,
or vault link types. This lets
different unit classes share one authored navigation world without silently
using capabilities they do not possess.
Strategy crowd movement predicts closest approach over an authored time
horizon instead of waiting for units to overlap. Reciprocal steering accounts
for both agents' preferred velocities, radii, radius multipliers, avoidance
weights, and priorities, publishes neighbor/time-to-collision diagnostics, and
uses stable pair ordering when two trajectories converge exactly.
Obstacle occupancy is cached per agent in bounded authored tiles. Moving,
adding, or removing an obstacle dirties only the old/new intersecting tiles;
those tiles are rebuilt, revisioned, and reported before active routes are
proactively replanned. Agent radius or grid/tile topology changes correctly
force a full cache rebuild.
Each A* result is converted into a compact path corridor with deterministic
line-of-sight string pulling. Smoothing never crosses blocked cells or diagonal
corners, never increases the authored traversal cost, and preserves the entry
cell and typed metadata for every smart link. Raw and optimized waypoint counts
are exposed for profiling and validation.

Runtime lighting distinguishes directional, point, and spot sources. Local
lights retain authored range, color, intensity, enable state, and inner/outer
cone angles through packaging; the CPU fallback and D3D11 PBR path apply range
attenuation and spot falloff. Bounded entity attachments inherit parent motion
and rotation after physics, so the Survival Horror flashlight follows the
player and Vehicle headlights follow steering instead of merely toggling a UI
variable. The GPU selects only enabled directional sources for sun/shadow work
and deterministically submits the eight highest-impact local lights. Up to four
shadow-casting spotlights receive independent 1024-pixel depth-array layers
with filtered sampling; the Survival Horror flashlight exercises that path in
every graphical template qualification, while both Vehicle headlights are
ready to cast independent shadows when toggled on. The highest-impact
shadow-casting point light receives a six-face 128-pixel depth array with
single-submit layered rendering; the
Survival Horror emergency light exercises the complete cube-shadow path in
graphical qualification. Larger point/spot shadow budgets, IES profiles, light
functions, cookies, and volumetric scattering remain explicit rendering gaps.

This is bounded starter navigation, not full Unreal NavMesh parity: arbitrary
polygonal navmesh generation, animation montage/root-motion binding for smart
links, funnel optimization across polygon portals, and large Detour-style
crowd simulation remain explicit capability gaps.

Top Down Strategy starts with a four-unit squad rather than a single decorative
unit. Raw cursor magnitude is preserved independently from normalized combat
aim, so point selection and click destinations are not forced onto a fixed
radius. Point selection selects every strategy unit inside the authored radius;
drag-release selection replaces it with every unit in the world-space marquee.
Both publish a selected-unit count for UI binding. Command-move assigns stable
grid formation slots in entity order, and each slot receives its own
obstacle-aware route so the squad does not collapse onto one point. While
following, deterministic local separation steers nearby strategy units apart
without exceeding their requested speed and exposes the neighbor count for
debugging. Ctrl+1–9 assigns the current valid squad to a control group and 1–9
recalls it; destroyed units are pruned on recall, while count and active-group
values remain available to UI bindings. Full Detour-style RVO crowds remain
separate parity work.

Playable-project qualification covers the complete starter catalog rather than
only variants labeled production. Every row is generated, cooked, compiled
twice for determinism, packaged, executed headlessly, and rendered through
D3D11 with timing budgets and a captured frame. Graphical qualification
discards 15 startup frames, then measures at least 60 resolved GPU timestamp
samples and fails the row when p95 exceeds the authored 60-fps GPU budget;
CPU frame, graph, and physics budgets remain independent gates. VR and AR rows explicitly
qualify their desktop fallbacks while continuing to report device runtime as
pending; passing the matrix is not presented as headset or mobile-AR parity.
The qualification report checkpoints atomically after every variant. A cook,
compile, package, native-runtime, or D3D failure is bounded to that row with an
explicit failure stage and diagnostic; remaining templates continue so one bad
variant cannot erase the rest of the matrix evidence.

The standalone Side Scroller and 8-Bit Platformer use the same native dash,
wall-jump, pickup, and drop-through operations as the character-template
variants. Both constrain the player to the authored movement plane and include
a small playable platform course. The 8-bit project additionally carries its
320 × 180 canvas, nearest texture filtering, integer-scale request, and disabled
motion blur through the packaged manifest. D3D11 renders the scene at that
authored canvas size, point-samples it at the largest whole-number scale, and
centers the result with letterboxing when the window aspect does not match;
these values are runtime behavior rather than editor-only style labels.

First Person Arena Shooter uses a native weapon-state operation rather than an
instant infinite reload hidden inside its fire operation. Magazine and reserve
ammunition are separate bounded values; manual or empty-magazine automatic
reloads take authored time, prevent firing until completion, publish progress
and can-fire state, and emit start/completion events. The starter HUD binds both
values as `ammo / reserve`. Existing custom graphs that only use fire operations
retain their legacy immediate-reload behavior until they opt into managed weapon
state, avoiding silent project breakage. Managed weapons also support held
aim-down-sights input with authored hip/aim FOV transitions, aim-state events,
blend and spread variables, and deterministic shot spread that tightens as the
camera reaches the aimed FOV. Arena Shooter binds this path to right mouse.
Arena Shooter also carries two persistent weapon slots. Mouse wheel or D-pad
left/right switches between the rifle and heavy launcher, preserving each
magazine/reserve independently and applying the active slot's damage, projectile
speed, and fire cooldown rather than changing only a HUD index.

Fighting — Versus now authors two runtime fighters, a shared plane, distinct
combat inputs, health and round UI state, and a camera that frames both bodies.
The native round controller executes independently bound attack, guard damage reduction, throws,
opponent approach/attacks, a round timer, first-to-N scoring, deterministic
round resets, and match completion. Generic sprint/crouch/prone bindings are
removed from this template so Guard cannot also trigger Sprint.
The shared controller snapshot carries both sticks, analog triggers, and shoulder
buttons: right-stick aim feeds twin-stick/FPS targeting, triggers feed primary
and secondary combat, and Fighting maps the authored left/right shoulder defaults
to Guard and Throw instead of silently falling back to unrelated actions.
Right-stick input rotates orbit/first-person/vehicle cameras, while templates
with an explicit `character.aim` graph keep the stick independent from camera
orbit for twin-stick behavior.
Default controller face/D-pad actions also drive reload, interaction, flashlight,
target lock, dodge, dash, drop-through, handbrake, headlights, and vehicle reset,
so the generated input asset and packaged player agree for those starter controls.
Vehicle driving receives independent normalized trigger throttle/brake and
left-stick steering, publishes those control values for UI/debugging, and keeps
the legacy movement-axis fallback for older embedding clients.
VR and AR fallbacks likewise consume their named Teleport, Grab, Place Object,
and Reset Session actions directly, with generic Jump/Melee retained only as a
legacy embedding fallback.
Third Person Side Scroller's Interact action now resolves the nearest authored
interactable, toggles stable runtime state, and emits activation/deactivation
events instead of existing only in the generated input asset.
Production character attachment applies John and the shared runtime skin to
both fighters while retaining their opposing gameplay yaw and distinct colors;
the mesh-axis correction no longer overwrites the authored facing direction.

Starter HUD declarations are lowered into the same responsive UI document used
by the editor and native Player. Crosshairs, ammo/score, stamina prompts,
combat health/target/combo state, strategy controls, vehicle timing, and
fighting health/round displays therefore compile as safe-area-aware,
accessible `UIWIDGET` records rather than remaining template metadata.
Widgets may bind to one or two native gameplay variables with deterministic
prefix, separator, suffix, and numeric precision formatting. The runtime
refreshes those labels after graph execution, and the renderer's content cache
invalidates when the visible value changes. Template health, ammo, stamina,
speed, lap timing, score, combo, and fighting round displays use this path.
Numeric bindings support fixed precision and clock formatting; time-trial lap
and best-time values render as minute/second/millisecond clocks rather than raw
floating-point seconds.

## Audio asset pipeline

The portable audio slice treats source media as immutable and stores import,
streaming, compression, looping, and normalization settings in asset metadata.
First-class Sound Cue, Audio Mixer, Attenuation, and Reverb assets expose typed
editor pages, deterministic validation/cooking, dependency tracking, and the
same operations through `TCEditorAPI`. Unreal Sound Cue/Attenuation exports and
Unity AudioSource/AudioMixer-style payloads can be converted into the native
asset vocabulary while preserving unknown source extensions for later adapters.

```python
from tech_connector.game_engine.assets import TCEditorAPI

editor = TCEditorAPI("C:/Game")
attenuation = editor.create_audio_attenuation("World3D")
cue = editor.create_sound_cue(
    "Impact",
    properties={"attenuation_asset_id": attenuation.asset_id},
)
editor.validate_audio_asset(cue.asset_id)
editor.cook_audio_asset(cue.asset_id, platform="windows", quality="high")
```

## Typed gameplay foundation

Project Settings, Data Schema, Struct, Enum, Data Asset, Data Table, Component
Archetype, and Character Definition are first-class authored assets. Schemas can
inherit fields; consumers are validated against resolved field types; component
hierarchies retain stable IDs; and every asset records UUID dependencies before
producing deterministic runtime data. The dedicated Project Settings, field,
and component editors use the same `TCEditorAPI` operations available to Python.

Unreal Data Asset reflection payloads and Unity ScriptableObject payloads can be
converted into native schemas plus typed data assets. Unknown engine behavior is
not silently represented as equivalent runtime logic.

## Runtime production-readiness

Simulation assets compile through one backend-independent IR. Runtime instances
now expose explicit lifecycle state, fixed-step command scheduling, bounded
history, rollback checkpoints, deterministic cache capture, authored-asset
fingerprints, per-tick state hashes, actual backend/residency telemetry, and an
evidence-backed qualification report.

```python
from tech_connector.game_engine.runtime import engine

configured = engine.create_effect("sparks", target="desktop")
runtime = configured.runtime
runtime.enable_cache()
for _ in range(60):
    runtime.advance(runtime.fixed_dt)

qualification = engine.qualify_runtime(
    runtime, ticks=30, repeats=3, minimum_performance_samples=30,
)
```

`qualified` is intentionally strict: a valid graph or available GPU does not by
itself prove production readiness. Qualification requires an executable backend,
bounded runtime state, required outputs, independent deterministic replays, and
measured p95 performance evidence. Compiled and actual execution backends are
reported separately so a domain-limited GPU path cannot hide a CPU fallback.

The largest remaining engine programs are broader GPU domain coverage and
native graphics-API shared handles, shader/pipeline compilation, decompression
and GPU-resource streaming, production mesh reduction/material baking, broader
animation/streaming/simulation
jobification, live multi-process/multi-machine network transport qualification,
save migration, and golden-scene qualification across supported hardware.

### Native job scheduling

The packaged runtime owns a bounded, lazy-start native worker pool with
fixed-grain parallel dispatch, future-based error propagation, recovery after a
failed job, and queue/worker telemetry. Collider extent, oriented-box basis, and
swept broadphase-proxy preparation now execute through that scheduler for
larger worlds; contact resolution remains deterministically ordered. The D3D11
renderer also prepares camera and shadow visibility through the same scheduler,
then submits visible geometry in stable entity order while all device, cache,
and draw work remains on the render thread. CPU fallback skinning now evaluates
source vertices and scatters duplicated render vertices through bounded parallel
jobs; palette construction, cache ownership, and D3D11 uploads remain on the
render thread.

Physics stress qualification requires the worker path to execute, all submitted
jobs to complete, queue capacity to remain bounded, and the existing stability
and frame-budget gates to pass. Broader renderer, animation, streaming, and
simulation-stage jobification remains separate work. Renderer visibility has a
separate 68-renderable, 60-frame D3D11 qualification receipt that requires real
parallel dispatch, completed jobs, off-camera culling, matching draw counts, and
a captured frame. CPU skinning has a separate imported-character qualification
that disables GPU skinning, crosses both deformation grains, requires shared
scheduler convergence, captures a rendered frame, and measures post-warm-up p95
cost. Packaged asset lookup accepts both manifest-relative paths and the
compiler's package-root-relative `Content/Assets` records.

### Native world streaming

Packaged worlds can compile deterministic `STREAMSETTINGS` and `STREAMCELL`
records from the shared runtime-world document. Projects can author multiple
entity-bound streaming sources with independent ranges and priorities; without
them, the runtime falls back to the active camera or player. The native runtime
ranks cells across those sources, includes predicted movement, applies cell,
memory, and per-frame request budgets, queues excess loads deterministically,
and delays unloads with authored hysteresis. Cell residency now gates rendering,
rigid-body simulation, collision broadphase, raycasts, capsule sweeps, and
capsule overlaps. Load/unload events and per-frame residency, queue, request,
memory, and timing telemetry are available in the runtime profile.

Cells may also name a render-only HLOD proxy entity. The detailed actors and
proxy exchange visibility atomically with cell residency, while manifest
validation prevents an HLOD proxy from acquiring gameplay, collision, physics,
camera, light, or particle responsibilities.

Cells marked `generate_hlod` receive a deterministic render-only proxy during
runtime compilation. Its bounds come from the authored cell and its vertical
extent and representative PBR values come from the detailed renderables. The
compiler reports the generated-proxy count and emits the same `STREAMHLOD`
contract used by explicitly authored proxies. Cells made from built-in cube
primitives and imported OBJ geometry are triangulated, transformed, and merged
into one deterministic OBJ sidecar with one consolidated material and one
runtime draw. Mixed primitive/OBJ cells and negative OBJ indices are supported;
bounded vertex and triangle limits fail safely to the bounds proxy for malformed
or unsupported sources. Merge and fallback counts remain explicit in the
compile receipt. An authored `hlod_reduction_ratio` applies deterministic
bounded vertex clustering, rebuilds triangles, and removes degenerate and
duplicate faces. Receipts expose source and output vertex/triangle totals so the
achieved reduction is measurable. Cluster signatures preserve material slots,
topological boundaries, averaged normal bands, and UV bands rather than merging
across visible seams. Generated OBJ proxies include deterministic face normals,
so walls and other hard features do not fall back to the loader's upward normal.
Feature-preserving edge collapse and impostor generation remain separate backend
work.

Merged HLODs generate deterministic UVs and content-addressed BMP atlases for
base color, metallic, and roughness. Each source renderable owns an atlas tile;
vertex clustering includes the material slot in its key so reduction cannot
blend unrelated materials. The consolidated runtime material uses white base
color and unit scalar factors, allowing the three packaged maps to preserve the
source PBR values in one draw. Atlas size is bounded through
`hlod_atlas_tile_size`, and receipts expose generated atlas and texture counts.
File-backed or packaged base-color, metallic, roughness, normal, and emission textures are
decoded, deterministically resampled into their material tile, and counted in
`hlod_source_textures_resampled`. OBJ import retains `vt` coordinates and
expands position/UV seams before triangulation; reduction carries averaged UVs
and atlas remapping writes distinct runtime texture coordinates. Sources with
no usable UVs use deterministic planar coordinates, while unavailable image
decoders or invalid images fail closed to the authored base color.

FBX, GLTF/GLB, Blend, USD, Alembic, and STL HLOD sources reuse Tech Connector's
existing isolated Blender extraction backend and canonical scene snapshot
contract. Extracted world-space geometry is cached by source-content hash beside
the compiled runtime, so repeat builds do not relaunch Blender. Missing backends,
invalid scenes, and unsupported content fail closed to the bounds proxy; receipts
count cells that used native-scene extraction separately from OBJ-only merges.

Runtime Data Layers support explicit `unloaded`, `loaded`, and `activated`
states. Unloaded layers suppress their cells, loaded layers permit detailed
rendering without physics or gameplay participation, and activated layers
enable both. Layer state is authorable in the shared runtime-world document and
can be changed during play through the native `world.set_data_layer_state`
graph operation; cell activation and deactivation emit deterministic events.

File-backed assets referenced by a requested cell are prefetched on the bounded
native worker pool. Detailed residency waits for the asynchronous completion
receipt while the HLOD remains available; failed reads keep the cell
nonresident, emit a diagnostic event, and return it to the bounded request path
for recovery. Runtime profiles expose pending, completed, and failed IO counts
plus prefetched bytes. Built-in assets and cells without file dependencies keep
the immediate path.

Streaming-source priority is preserved through worker-queue submission rather
than being reduced to alphabetical cell order. The shared job system executes
higher-priority queued work first while retaining FIFO order at equal priority.
When hysteresis releases a cell, its pending read receives a cooperative
cancellation token; a late completion cannot make obsolete content resident.
Cancellation receipts and counts remain distinct from IO failures.

Native tests cover priority and distance ordering, budget enforcement, queued
load order, motion prediction, unload hysteresis, deterministic replay, manifest
integration, event emission, and physics/render residency. This is the spatial
residency foundation, not a claim of complete Unreal World Partition parity:
compressed/encrypted package reads, hard cancellation of platform IO, GPU upload
residency, feature-preserving HLOD edge-collapse reduction,
nested/editor-authored Data
Layer workflows, editor minimap workflows, and authoritative network streaming
sources remain explicit follow-on programs.

### Adverse-network qualification

`qualify_networked_runtime()` now runs prediction and authoritative
reconciliation through a deterministic, bounded virtual network. The network
injects configured latency, jitter, loss, duplication, reordering, and reliable
retry behavior. Qualification requires the impairment path to be exercised,
stale packets to be rejected, prediction errors to be corrected and replayed,
the queue to remain within its authored limit, the terminal authoritative state
to converge exactly, and an isolated repeat with the same seed to produce the
same trace hash. The receipt is available from both `tech_connector.api` and
`TCEditorAPI`.

The same qualification now includes authoritative combat receipts. Server-only
signed damage packets carry health and presentation events; clients reject
tampered, stale, and duplicate receipts and replay presentation only for an
accepted trace. `qualify_combat_replication_runtime()` exposes that combat gate
independently for editor automation and release evidence.

`qualify_combat_templates()` adds a fast fail-closed authoring gate for the
shipped Arena Shooter, Third Person Combat, and Fighting slices. It rejects
missing native operations, unresolved actor names, duplicate graph nodes,
missing combat UI, incomplete AI damage reactions, unbounded mark pools, and
incorrect gore or rollback policy. Each template inspection is budgeted below
100 ms and the combined pass below 250 ms so release validation does not make
the editor feel blocked. `create_combat_playtest_campaign()` and
`evaluate_combat_playtests()` keep hands-on combat feel separate: they require
real participant observations and never manufacture sessions to satisfy a gate.

The packaged two-process UDP qualification path also carries a bounded,
allow-listed set of named numeric world variables alongside authoritative
movement and ragdoll phase. Clients reject stale or schema-invalid packets,
apply only the variables requested at launch, and report both applied values
and intentional client-divergence corrections. This provides real
packaged-process evidence for replicated scalar gameplay state rather than
limiting the network probe to root motion. The same bidirectional socket now
qualifies a bounded client-to-server variable-add RPC: the server applies only
allow-listed targets, rejects replayed sequences and unauthorized variables,
and replicates the authoritative result until client and server state hashes
match. Ordered entity snapshots use the same bounded protocol to replicate
authoritative spawn, transform updates, and destruction for allow-listed entity
names; the packaged gate requires the client to observe every lifecycle phase
and finish with the same combined scalar-and-entity state hash as the server.
A player-centered relevancy radius distinguishes temporarily out-of-range
entities from destroyed entities: clients cull on relevancy exit, recreate on
re-entry, and retain a separate authoritative-destruction transition even when
the object is already absent locally. Client-to-server mutations also carry an
entity identity and require that entity to belong to the connection's explicit
ownership set; an otherwise valid request against a non-owned entity is rejected
separately from replayed sequences and unauthorized variables. A packaged
server can bind multiple simultaneous client ports to distinct owned entities,
publishes the same authoritative frame stream to every endpoint, and scopes
replay protection to each connection. The multi-client qualification requires
every client to reconcile and converge to the server's combined state hash
while cross-owner mutations are rejected.

This closes deterministic impairment qualification; it does not claim that
Internet routing, NAT traversal, encryption/authentication, cross-machine clock
synchronization, bandwidth saturation, or long-running dedicated-server soak
tests have executed. Structured component properties, ownership transfer,
relevancy graphs beyond distance, dormancy, general typed RPC schemas,
rollback for non-movement gameplay,
seamless travel, and production session discovery remain explicit follow-on
networking programs.

### Resident rendering and multiphysics

`build_simulation_render_stream()` exposes particle positions, velocities,
radii, and alive masks from persistent native or provider-owned GPU buffers.
Receipts distinguish source-buffer reuse, consumer upload, forced readback, and
true end-to-end zero-copy. The current Qt Quick consumer can read native host
SoA state directly but still uploads geometry; GPU device-handle sharing remains
an explicit qualification blocker.

`build_fx_render_graph()` now compiles the portable scheduling layer needed by
that handoff: compute culling/compaction, indirect draw preparation,
transparency and refraction, temporal reconstruction, presentation, inferred
RAW/WAR/WAW barriers, graphics/compute/copy queue synchronization, and bounded
transient-resource aliasing. When an end-to-end shared resource is unavailable,
the graph inserts an explicit copy pass and records why; it does not report the
fallback as zero-copy. Native D3D12/Vulkan/Metal resource import, descriptor
binding, shader compilation, and command-list execution remain backend work and
must qualify independently before the shared-resource blocker can be cleared.

### Media texture sources

Portable material texture slots accept still images, animated images (GIF/APNG),
numbered image sequences (`####` or `%04d` patterns), and video sources through
`MediaTextureSource`. Source type can be inferred from
the extension or authored explicitly. Each animated slot preserves autoplay,
looping, playback rate, start/end trim, mute, frame-rate intent, synchronization
mode, and fallback-frame policy. The Qt Quick 3D viewer binds animated media via
`Texture.sourceItem` for regular and skinned materials; static images continue
through the existing mipmapped file-texture path. Video decode and hardware
acceleration remain codec/platform dependent and are reported by runtime
capability and qualification receipts.

Timeline-synchronized sources now seek from the authoritative viewer frame and
FPS, so scrubbing, offline rendering, and export do not depend on decoder clock
drift. Real-time and manual clock modes remain available for live displays.
Concurrent animated sources and video decoders are bounded by a deterministic
residency plan; over-budget slots are reported and deferred instead of silently
creating unbounded decoder work.

### Procedural shader graphs

`procedural_shader_service` defines a versioned, portable graph vocabulary for
coordinates and animation, linear/radial/angular ramps, editable color ramps,
checker/brick/dot/hex/wave patterns, value and gradient noise, Voronoi/Worley,
fBm, turbulence, ridged fractals, math/remap/mask nodes, layer blends, color
adjustment, Fresnel, height-to-normal, and triplanar intent. Graph validation
detects missing references, cycles, excessive octaves, and estimated cost before
rendering. Built-in ramp, marble, lava, electric-cell, ripple, cloud, brick, and
hologram presets are available from the selected-material controls.

The Qt viewport now lowers supported graphs into graph-specific executable
`CustomMaterial` fragment shaders. Sources are content-addressed and cached;
Qt Quick 3D's RHI compiles and caches the backend pipeline for the active
D3D/Vulkan/Metal/OpenGL renderer. Timeline animation changes a GPU uniform and
does not rebake pixels. The bounded deterministic RGBA preview remains an
explicit recovery path for nodes that the native Qt lowering library does not
yet support. GLSL/HLSL/MaterialX interchange manifests remain separate and are
not mislabeled as directly executable in another host without its native graph
translator.

`compile_multiphysics_coupling()` adds ordered pre-solve, contact, exchange, and
post-solve stages for fields, particles, fluids, cloth, soft bodies, rigid
bodies, volumes, effects, and reactive surfaces. Exchange buffers are bounded.
If a selected backend lacks any required coupling kernel, the runtime currently
falls back for the whole tick; hybrid per-stage device scheduling is not yet
claimed or hidden.
