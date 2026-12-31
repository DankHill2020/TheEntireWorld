# Tech Connector API reference

The desktop interface and the Python API use the same project context, action
graphs, DCC bridges, and execution services. Use the API for scripts, CI, local
services, or custom interfaces. A planned action or successful dispatch is not
proof that a DCC operation changed an asset; inspect the destination output.

Use **Search API and guide** in the desktop Help window to find a function by
name and jump to its entry. On the website, the [searchable API explorer](../API_FUNCTION_CATALOG.md)
links directly to each host function and includes a separate Python method
reference. The index is generated from the current source and should be
regenerated when API functions change.

## Start with the public Python API

- [Headless API](../HEADLESS_API.md): setup, `create_api`, AI generation,
  discovery, action graphs, prompt chains, Python calls, DCC calls, results,
  errors, and complete examples.
- [Reasoning runtime API](../REASONING_RUNTIME_API.md): contextual requests,
  routing, progress events, runtime tools, and modular feature discovery.
- [Connected service API](../INTEGRATIONS_API.md): Slack, Discord, Jira,
  Confluence, and ClickUp workflows and their approval rules.
- [Ophanim image editor tools](OPHANIM_TOOLS.md): desktop image and texture
  actions, separated from the public Python methods.
- [Complete DCC function catalog](../API_FUNCTION_CATALOG.md): generated from
  the current source, with host, call form, arguments, and source location for
  every indexed public module-level DCC function. Some names are ambiguous;
  those entries show the required full target path.
- [Native host APIs](../NATIVE_DCC_API.md): Maya commands, OpenMaya,
  and Unreal Python call patterns, live discovery, and the complete versioned
  vendor references. Native host functions are separate from bundled wrappers.

The website also has a **source function index** for engine and DCC modules.
It includes module functions and class methods, including internal helpers,
for code navigation. Those definitions are not all supported Python API entry
points or bridge-callable operations. Host pages separately show registered
planner and bridge operations; a registered operation is not proof of a live
connection or successful asset edit.

## Garden development reference

This guide tracks the development source. Downloaded builds can have fewer methods.
Use `api.surface()` for the installed namespaces, `api.garden.capabilities()` for the
combined workspace and `api.garden.editor_capabilities()` for the project's callable
editor commands. A direct Python method may require a project, an active host or a
newer build. Inspect the operation before sending changes to a connected editor.

### From an idea to a project

Use `api.project_context` to retrieve the active project context. `api.plan_development_project`
and `api.plan_development_part` support staged planning. Review proposed work with
`api.preview_development_edit` before calling `api.build_development_project`.
For a playable project, inspect `api.plan_playable_game` and `api.build_playable_game`.
Use `api.capability_inventory`, `api.operation_coverage` and `api.describe_operation_contract`
to check the target and its requirements. A submitted operation still needs application
readback. Inspect `api.prepare_recoverable_submission` and `api.reconcile_submission`
before retrying an interrupted write.

### Direct editor workflows

The following names are methods of `TCEditorAPI`. Use the Python methods page for
arguments, return annotations and individual method descriptions.

| Goal | Start here | Verify |
|---|---|---|
| Layer and animate materials | `describe_material_surfaces`, `check_material_shader`, `set_material_layers`, `set_material_animation` | Sample with `sample_material_animation` and review both the viewport and player. |
| Set up waves and buoyancy | `set_wave_surface`, `sample_wave_surface` | Inspect support height over time, then play with a dynamic body and check displacement. |
| Bake and display a simulation | `scientific_volume_from_mesh`, `bake_scientific_volume`, `set_volume_appearance` | Inspect the baked frames and compare camera views. |
| Configure a vehicle | `vehicle_reference_rig`, `bind_level_vehicle_rig`, `vehicle_tire_footprint` | Read the rig with `get_vehicle_rig` and measure travel with `capture_vehicle_motion`. |
| Work with cloth and characters | `auto_setup_cloth`, `set_cloth_map`, `create_pose_space_deformer` | Inspect the painted region and evaluate poses with `evaluate_pose_space_deformer`. |
| Diagnose a running game | `begin_native_play_session`, `inject_native_play_input`, `validate_native_play_session` | Capture the game state and call `end_native_play_session` when finished. |

### Water example

Use a disposable level with an upright static cube. The identifiers below must come
from your project. The first call changes the saved actor.

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI(project_root)
editor.set_wave_surface(
    level_asset_id, actor_id, amplitude=0.12, wavelength=3.0, period=2.0,
    water={"density": 1000.0, "depth": 2.0, "flow": [0.5, 0.0]},
)
sample = editor.sample_wave_surface(level_asset_id, actor_id, time_seconds=0.5)
```

Flow is world X and Z velocity in metres per second. Omit `water` to preserve the
existing settings. Pass `water=False` to return to solid waves. Pass `enabled=False`
to disable the surface.

### Debugging multiple runs

In builds supporting scoped timelines, `editor.temporal_debug_capture()` returns
`timeline_ids`. Select the intended run by checking its events and correlation ID.
A restart creates a separate timeline. Graph checkpoints use the instruction index.
Other producers can use simulation frames.

```python
events = editor.temporal_debug_query(timeline_id=chosen_timeline)
result = editor.temporal_debug_rewind(frame, timeline_id=chosen_timeline)
```

When several runs are available, an unscoped rewind returns
`restorable=False` and `reason="select_timeline"`. The result describes a recorded
checkpoint and events. It does not modify the running world. In Play in Editor
performance history, missing timings produce insufficient evidence. Inspect
the update and frame interval separately. An adapter's capacity does not
measure memory currently used by a game.

## Project Intelligence API

Project Intelligence is the shared context and outcome layer used by prompts,
the desktop **Tools > Project Intelligence** workspace, local models, cloud
models, and headless clients. It composes the existing editor context,
capability platform, maintenance, permissions, and project memory systems; it
does not run a second agent or poll DCC hosts in the background.

```python
intent = api.understand_project_intent(
    "Fix this function without changing its signature",
    context={"path": "rig.py", "current_function": "build_rig"},
)
context = api.build_project_context_snapshot(
    project_root,
    editor={"path": "rig.py", "current_function": "build_rig"},
    application={"id": "maya", "name": "Maya"},
    selection={"name": "origin"},
)
checkpoint = api.save_project_context_snapshot(project_root, context, name="Before rig edit")
workflow = api.plan_project_outcome_workflow(
    "Fix this function without changing its signature",
    context={"path": "rig.py", "current_function": "build_rig"},
)
preview = api.preview_project_changes(
    intent=intent,
    changes=[{"path": "rig.py", "kind": "modify"}],
    context_fingerprint=context["fingerprint"],
    validation=["Compile rig.py", "Run focused rig tests"],
)
```

The project-local store is bounded and atomic. Facts can carry source
fingerprints and are automatically excluded when their source changes. Context
snapshots can be compared without changing editor state. Mutating workflows
always expose their targets, approval boundary, stale-context behavior,
validation plan, checkpoint, and rollback path before execution.

Additional public entry points cover project knowledge, root-cause health
grouping, creative-direction profiles, creative consistency evidence, review
handoffs, accessibility behavior, first-hour onboarding, honest capability
answers, and the unified dashboard. Capability answers distinguish a registered
route from a live connected host and never treat a planned or scripted fallback
as proof of successful host execution.

## Unified Garden API

The desktop Garden now combines engine authoring and the connected DCC scene
viewport, and the public API mirrors that design. New integrations should use
`api.garden`; the older `api.kingdom`, `api.game_engine`, and
`api.scene_viewer` names remain compatibility aliases.

```python
contract = api.garden.editor_capabilities()
details = api.garden.editor_describe("create_animation_production_asset")
created = api.garden.editor_call(
    "create_animation_production_asset",
    type_id="tc.animation_take",
    name="Hero_Performance",
    properties={"frame_range": [1001, 1120], "sample_rate": 24.0},
)

# The same namespace also reaches the live Garden viewport command surface.
commands = api.garden.commands()
selection = api.garden.execute_active("focus_selected")
```

`TCEditorAPI.capability_contract()` is the runtime source of truth. It currently
declares every public editor method across asset/source/pipeline, rendering,
rigging, animation and sequences, simulation/FX, world/physics, gameplay/AI,
UI/2D/localization, audio/dialogue, media/capture, geometry, qualification,
build, and runtime workflows. `api.garden.editor_describe()` returns signatures
and documentation directly from the installed version so automation does not
depend on a stale copied method list.

Ophanim follows the same rule. `api.ophanim.actions()` now reports each action's
category, signature, documentation, and installed availability. Its invoke path
works with both standalone Ophanim windows and the normal embedded workspace,
including layer ordering/renaming, masks and linked layers, view transforms,
selection/clipboard operations, adjustments and filters, PBR packing/baking,
background tools, and DCC texture sync.

## Animation, motion matching, IK and physics qualification

Use `api.qualify_animation_physics_runtime(...)` to run the same receipt-backed
gate exposed by **Animation > Animation & Physics Qualification…** and
**Physics > Animation & Physics Qualification…** in Garden. The local checks
exercise blend spaces and state transitions, trajectory-aware motion matching,
ground IK, authoritative root-motion correction with prediction replay,
deterministic physics replay, and optional native-player stress
scenarios. The Unreal 5.8 stage uses disposable projects; it does not modify the
active game project.

```python
receipt = api.qualify_animation_physics_runtime(
    "C:/project/.tech_connector/qualification/animation_physics",
    include_native_player=True,
    include_unreal=True,
    include_character_fixture=True,
    unreal_timeout_seconds=240,
)

assert receipt["systems"]["motion_matching"]["status"] == "passed"
print(receipt["systems"]["ik"]["timing"]["p95_ms"])
print(receipt["unreal_character_fixture"]["stages"]["motion_database_parity"])
print(receipt["unreal_character_fixture"]["stages"]["cook"])
```

The character fixture qualifies skeletal import, skeleton/animation binding,
Anim Blueprint, Pose Search, IK Rig, Physics Asset, five normalized Maya/Unreal
golden-pose comparisons, save, fresh-process reopen, and cook. The Unreal API
stage also creates a Control Rig hierarchy, recompiles and executes its VM, then
saves and reloads the asset. The character fixture builds a meaningful 36-value
Pose Search schema, forces Unreal's derived-data index to complete, imports a
two-clip database, and runs indexed plus blended/perturbed off-index queries
through `UPoseSearchDatabase::Search`. TC independently checks the same feature
vectors with its canonical weighted-vector selector. Modern Unreal package-store cooks are recognized through package
counts and cook artifacts as well as loose `.uasset` files. Visual golden-pose
comparison beyond the sampled fixture, larger production motion libraries, and
packaged gameplay evaluation are not implied by a successful API or cook receipt.

For the four deeper gates, build a Windows package and run:

```python
receipt = api.close_animation_physics_parity_gates(
    "C:/project/.tech_connector/qualification/deep_animation_physics",
    "C:/project/Build/Windows",
)
assert receipt["status"] == "passed"
```

This runs a 23-bone/23-control production-scale Control Rig graph with 46
authored nodes and observable output, separate packaged server/client processes
over UDP with deliberate prediction error and correction, equivalent TC/Chaos
discrete/CCD/eight-substep projectile scenarios, and a scripted D3D11 gameplay
capture with skinned draws, landmark pixels, UI pixels and a debug snapshot.
Each result is stored under `receipt["gates"]`; missing behavior fails rather
than being reported as supported.

### Native character-contact API

`tc_runtime_core.h` now provides the shared collision contract for character
movement and future traversal/cover/ragdoll recovery systems:

```cpp
PhysicsSweepHit hit;
runtime.sweep_capsule(start, delta, radius, half_height, hit, layer_mask, self);

const CharacterMoveResult move = runtime.move_capsule(
    start, desired_delta, radius, half_height, 0.01, 4, layer_mask, self);

const std::vector<EntityId> overlaps = runtime.overlap_capsule(
    position, radius, half_height, layer_mask, self);
```

Sweep results include entity, point, outward normal, distance, normalized
travel fraction, penetration, and start-overlap state. Movement results retain
the final safe position, unconsumed delta, ordered hit list, iteration count,
and whether depenetration was required. Queries reject non-finite or invalid
dimensions, filter triggers and layers, and break equal-contact ties by stable
entity ID. Native `character.move` uses the same sweep-and-slide path and
publishes per-frame query/hit counts in `RuntimeProfile`.

The same native surface exposes an explicit ragdoll lifecycle:

```cpp
runtime.enter_ragdoll("HeroSkeleton", player_entity, 0.15, 0.0);
const RagdollDiagnostic* state = runtime.ragdoll_diagnostic("HeroSkeleton");
runtime.recover_ragdoll(
    "HeroSkeleton", 0.35, 0.45, "GetUpFaceUp", "GetUpFaceDown");
```

The fourth entry argument is retained muscle strength, so `0.0` is a full
ragdoll and values above zero provide partial physical animation. Recovery
aligns the character root to the simulated body, chooses `face_up` or
`face_down`, and keeps move/jump locked through the get-up blend. Packaged graph
assets call the equivalent `character.ragdoll(target, skeleton, blend_seconds,
muscle_strength)` and `character.recover(target, skeleton, recovery_seconds,
get_up_seconds)` operations. Lifecycle events use `RagdollRequested`,
`RagdollEntered`, `RagdollRecoveryStarted`, `RagdollGetUpStarted`, and
`RagdollRecovered` prefixes.

Set `physical_animation.ragdoll_weight` per body to mask the lifecycle blend;
zero remains animation-driven and one receives the full ragdoll blend. The
replication companion is `tc_ragdoll_network_service.RagdollAuthoritySession`.
It emits and consumes `tech_connector.ragdoll_replication.v1` packets with
monotonic sequences and tamper-evident state hashes. Server sessions author
transitions; client sessions only reconcile verified authoritative snapshots.
For packaged evidence, call `qualify_packaged_ragdoll_transport(package)` and
`qualify_packaged_ragdoll_capture(package)`. These run separate UDP player
processes and an actual D3D11 skinned capture respectively; neither reports a
pass from schema inspection alone.

## First-class rig asset API

Rig conversion is available through the same project-scoped editor API used by the UI. `capture_live_maya_rig(...)` performs a lightweight structural Maya capture and feeds the same durable importer used by `ingest_dcc_rig(...)`. The importer recognizes the TC rig-mapping marker when present and otherwise preserves the captured hierarchy, controls, connections, evaluation order, source-owned nodes, and explicit bake fallbacks through auto-detection. It never generates an artificial FK hierarchy merely because a mapping is absent. `export_rig_document(...)` emits the portable `tech_connector.rig_interchange.v1` packet for round-trip tests, audit, or another supported host adapter.

```python
receipt = api.kingdom.editor_call(
    "ingest_dcc_rig",
    source_asset_id=scene_asset_id,
    document=captured_rig_document,
)
rig_id = receipt["rig_definition_asset_id"]
issues = api.kingdom.editor_call("validate_rig_asset", asset_id=rig_id)
artifact = api.kingdom.editor_call("cook_rig_asset", asset_id=rig_id)
portable = api.kingdom.editor_call("export_rig_document", rig_definition_asset_id=rig_id)
transfer = api.kingdom.editor_call(
    "build_corrective_transfer_package",
    blend_shape_rig_asset_id=blend_shape_rig_id,
    destinations=["maya", "blender", "houdini", "unreal", "unity", "usd", "fbx", "gltf"],
)
```

Corrective transfer keeps one canonical sparse-delta sidecar while producing destination-specific mappings. Maya receives blendShape targets, in-betweens, target weights and drivers; Blender receives shape keys, vertex groups, drivers and F-curves; Houdini receives Blend Shapes SOP/channel mappings; Unreal receives Skeletal Mesh morph targets and animation curves; Unity receives SkinnedMeshRenderer blend shapes; USD, FBX and glTF receive their native morph representations. When a destination cannot preserve masks, in-betweens or live drivers, the manifest explicitly requests pre-applied masks, expanded channels, baked driver curves or point-cache fallback rather than dropping the behavior.

The declared rig operations also include `create_first_class_rig_asset`, `first_class_rig_properties`, `update_first_class_rig_asset`, `capture_live_maya_rig`, `export_rig_document`, and `build_corrective_transfer_package`, alongside the existing Control Rig, IK Rig, and IK Retargeter API. Use `api.kingdom.editor_capabilities()["rig_operations"]` as the runtime source of truth.

## Source and build-pipeline asset API

The editor API exposes the same foundation workflows as the dedicated editors. Source ingestion accepts progress and cancellation hooks so large DCC scenes, caches, and MaterialX documents do not need to appear frozen. Pipeline editing updates the small authoring document and direct dependency edges; dependency closure and deterministic manifest generation happen during validation/cook.

```python
source = editor.ingest_source_asset("C:/incoming/lookdev.mtlx")
variants = editor.create_source_variant_set(
    "HeroLooks", source.asset_id,
    [{"name": "day", "asset_id": source.asset_id}, {"name": "night", "overrides": {"exposure": -1}}],
)
publish = editor.create_dcc_publish_package("HeroPublish", [variants.asset_id], version="1.0.0")

budget = editor.create_pipeline_asset("tc.performance_budget", "DesktopBudget")
bundle = editor.create_pipeline_asset("tc.asset_bundle", "Core", properties={"root_asset_ids": [budget.asset_id]})
cook = editor.create_pipeline_asset("tc.cook_manifest", "DesktopCook", properties={"root_asset_ids": [bundle.asset_id]})
issues = editor.validate_pipeline_asset(cook.asset_id)
artifact = editor.cook_pipeline_asset(cook.asset_id, platform="windows", quality="high")
```

Use `editor.capability_contract()["source_operations"]` and `editor.capability_contract()["pipeline_operations"]` as the current operation lists. Validation returns structured `severity`, `code`, `message`, and `subject` fields so scripts and UI surfaces can focus the exact property requiring correction.

## Animation production and full sequence API

Animation products that used to be hidden inside a clip or controller are first-class assets: takes, layer stacks, poses, montages, additive animation, motion matching databases and trajectories, sync markers, event tracks, root-motion profiles, curve sets, camera animation, shot sequences, cinematic cameras, lens calibration and render queue presets. Direct edits update only the small authoring document and its direct dependency edges; closure and indexing are deferred to validation/cook.

```python
take = editor.create_animation_production_asset(
    "tc.animation_take", "Hero_Performance",
    properties={"skeleton_asset_id": skeleton_id, "frame_range": [1001, 1120], "sample_rate": 24.0},
)
master = editor.create_level_sequence("Opening", duration_frames=240, fps=24)
shots = editor.add_sequence_track(master.asset_id, "sub_sequence", "Shots")
editor.add_sequence_section(master.asset_id, shots["id"], "Shot 010", 0, 96, referenced_asset_id=shot_sequence_id)
levels = editor.add_sequence_track(master.asset_id, "level_blend", "Level Transitions")
editor.add_sequence_section(master.asset_id, levels["id"], "Enter Interior", 72, 120, referenced_asset_id=level_id)
editor.add_sequence_keys(master.asset_id, animation_track_id, animation_section_id, captured_keys)
editor.split_sequence_section(master.asset_id, shots["id"], section_id, frame=48)
editor.ripple_sequence_sections(master.asset_id, from_frame=96, delta_frames=24)
editor.apply_sequence_render_preset(master.asset_id, render_preset_id)
```

Nested sequences evaluate a local frame derived from the parent section offset and time scale. Level blends retain streaming mode, preload, lighting/post/audio/gameplay blending, player/persistent-actor preservation and unload policy. Use `animation_production_operations` and `sequence_operations` in `capability_contract()` as the runtime source of truth.

## Simulation, FX and cache asset API

Simulation products are separately searchable and cookable instead of being hidden inside Effect System. Particle systems/emitters/modules, shared FX parameters, generic/cloth/groom caches, rigid/soft/rope/fluid/pyro/ocean/destruction/crowd setups, force/vector fields, flipbooks, VAT and procedural simulation graphs share one project-scoped service.

```python
receipt = editor.ingest_simulation_products(
    "houdini", source_scene_id,
    [
        {"source_id": "/obj/sparks", "name": "Sparks", "type_id": "tc.emitter",
         "properties": {"modules": [{"type": "spawn_rate"}], "renderers": [{"type": "sprite"}]}},
        {"source_id": "/obj/custom_solver", "name": "CustomSolver",
         "type_id": "houdini.custom_solver",
         "properties": {"frame_range": [1, 96], "channels": ["P", "v"]}},
    ],
)
cache_id = receipt.source_to_asset["/obj/custom_solver"]
issues = editor.validate_simulation_asset(cache_id)
runtime = editor.cook_simulation_asset(cache_id, platform="windows", quality="high")
```

Recognized products remain editable canonical assets. Unknown solver products are preserved as source-linked Simulation Cache assets with an explicit fallback policy and warning. Direct edits update the authoring document and direct references only; dependency closure is resolved during cook. Use `simulation_asset_operations` in `capability_contract()` for the current operation list.

Effect System assets use the same runtime world as Garden rather than a separate preview renderer. `Open Preview` loads the saved authored emitters, modules, renderers, event bindings, quality, seed and backend preference into the existing Garden viewport. Runtime callers can build that same world directly:

```python
from tech_connector.game_engine.assets import effect_world_from_properties
from tech_connector.game_engine.runtime.tc_simulation_runtime_service import SimulationRuntimeInstance

properties = editor.effect_properties(effect_asset_id)
world = effect_world_from_properties(properties, system_id=effect_asset_id, name="Impact Sparks")
runtime = SimulationRuntimeInstance(world, backend="auto", tick_rate=60.0)

# Interop/replay callers receive full streams and deterministic state hashes.
transport_packet = runtime.advance(1.0 / 60.0)

# A renderer that consumes the resident world directly can skip duplicate CPU transport work.
viewport_packet = runtime.advance(
    1.0 / 60.0,
    materialize_streams=False,
    include_state_hash=False,
)
health = runtime.health_snapshot().to_dict()
```

The lightweight packet mode is intended only for an in-process resident renderer such as Garden. Export, replay, networking and validation should retain the default full transport packet. Garden forwards throttled measured backend, P95, memory, synchronization and renderer-upload samples to the Effect System Profiler without marking the asset dirty.

Garden live preview is transient by default: it does not capture a full `SimulationFrame` on every tick. Cache capture is an explicit authoring operation through `simulation.start_cache_capture` and `simulation.stop_cache_capture`; stopping preserves the recorded frames for transfer, bake or export. This keeps ordinary viewport playback responsive while retaining deterministic caches when the user asks for one. The renderer builds one shared particle render stream per update, partitions it once by renderer mode, and reuses it across billboard, refractive and mesh consumers.

The Effect System timeline controls that same resident Garden world. Play, pause, frame-step and reset do not create another viewport. Preview FPS, time scale and fixed-step determinism update the active runtime without rebuilding the effect. Record Cache and Stop Recording explicitly bracket deterministic capture and keep the captured frames available for bake/export. The emitter editor exposes every authored renderer as a stack entry with its type, material binding, blend mode and enabled state; renderer entries remain ordered and serialized with the emitter.

## World composition and reusable physics API

The world service now includes reusable level instances, templates, splines, landscape/material layers, water, sky, navigation filters/links, spawn sets, streaming profiles, world registries and procedural content rules. These use the existing world API:

```python
instance = editor.create_world_asset(
    "tc.level_instance", "Downtown_Block_A",
    properties={"level_asset_id": downtown_level_id, "packed": True},
)
world_issues = editor.validate_world_asset(instance.asset_id)
world_runtime = editor.compile_world_asset(instance.asset_id, platform="windows")
```

Collision policy, destruction and vehicle subsystems are independently reusable physics products:

```python
profile = editor.create_physics_product(
    "tc.collision_profile", "PlayableCharacter",
    properties={
        "default_response": "block",
        "channel_responses": {"Camera": "ignore", "Trigger": "overlap"},
    },
)
editor.update_physics_product(profile.asset_id, {"query": True})
issues = editor.validate_physics_product(profile.asset_id)
runtime = editor.cook_physics_product(profile.asset_id, platform="windows")
```

Use `physics_product_operations` in `capability_contract()` for the supported methods. Authoring updates rebuild only direct reference edges; cook resolves dependency closure and emits a deterministic runtime product. Target-specific vehicle, destruction, water and solver behavior must still be qualified on the destination runtime.

Run the executable TC runtime qualification before claiming native parity:

```python
receipt = editor.qualify_world_physics_runtime(
    maximum_total_seconds=15.0,
    include_native_player=True,
)
assert receipt["status"] == "passed"
```

The receipt separately records authoring/cook checks, deterministic ocean and buoyancy behavior, raycast-wheel dynamics, fracture/solver behavior, streaming budgets, and the Windows headless player stress results. `qualified_runtimes` names only runtimes that actually executed. Unreal, Unity and Godot remain `not_run` until their target adapter and runtime are available; a TC pass is never relabeled as external-engine parity.

## Gameplay, AI and structured systems API

Behavior trees, blackboards, state trees, environment queries, AI perception, abilities/effects/attributes/tags, dialogue, quests, inventories/items/loot, save schemas, difficulty, camera modes, interactions, damage and localization tables share a consistent authoring surface:

```python
blackboard = editor.create_gameplay_system_asset(
    "tc.blackboard", "GuardMemory",
    properties={"keys": [{"name": "Target", "type": "object", "default": None}]},
)
brain = editor.create_gameplay_system_asset(
    "tc.behavior_tree", "GuardBrain",
    properties={
        "root_node_id": "root",
        "nodes": [{"id": "root", "kind": "sequence", "children": []}],
        "blackboard_asset_id": blackboard.asset_id,
    },
)
preview = editor.preview_gameplay_system_asset(brain.asset_id)
issues = editor.validate_gameplay_system_asset(brain.asset_id)
runtime = editor.cook_gameplay_system_asset(brain.asset_id, platform="windows")
```

Use `gameplay_system_operations` in `capability_contract()` for the current operation list. Hot edits rebuild direct reference edges only. Validation checks graph entries, unique typed names, references and type-specific bounds; deterministic cook resolves dependency closure and produces the runtime product. Preview supports deterministic loot seeds, localized-string fallback, damage evaluation and ability tag checks without launching play mode.

## UI, 2D, localization and accessibility API

Reusable components/styles/themes, UI animation, font families/atlases, localization targets, sprites/atlases, tiles, vector images, cursors, accessibility profiles and input glyphs use one consistent surface:

```python
style = editor.create_ui_2d_asset(
    "tc.ui_style", "PrimaryButton",
    properties={"selector": "button.primary", "properties": {"color": "#ffffff"}},
)
theme = editor.create_ui_2d_asset(
    "tc.ui_theme", "MainTheme",
    properties={"tokens": {"color.primary": "#40bfff"}, "style_asset_ids": [style.asset_id]},
)
preview = editor.preview_ui_2d_asset(theme.asset_id)
issues = editor.validate_ui_2d_asset(theme.asset_id)
runtime = editor.cook_ui_2d_asset(theme.asset_id, platform="windows")
```

Use `ui_2d_asset_operations` in `capability_contract()` for the current methods. Localization preview applies source-locale fallback, sprite animation preview is deterministic at a requested time, and accessibility profiles expose minimum touch target, contrast, text scaling, reduced-motion and screen-reader requirements. Direct edits rebuild only reference edges; cook resolves the dependency closure.

## Audio production, dialogue and music API

Audio graphs, submixes, DSP chains, modulation, shared parameters, concurrency, dialogue/speaker identity, music sequences, impulse responses, buses and capture profiles use the audio-production surface:

```python
chain = editor.create_audio_production_asset(
    "tc.dsp_effect_chain", "MasterFX",
    properties={"effects": [{"kind": "limiter", "ceiling_db": -1.0}]},
)
submix = editor.create_audio_production_asset(
    "tc.audio_submix", "Master",
    properties={
        "effect_chain_asset_id": chain.asset_id,
        "sends": [{"target": "output", "level_db": 0.0}],
    },
)
preview = editor.preview_audio_production_asset(submix.asset_id)
issues = editor.validate_audio_production_asset(submix.asset_id)
runtime = editor.cook_audio_production_asset(submix.asset_id, platform="windows")
```

Use `audio_production_operations` in `capability_contract()` for the current methods. Preview deterministically evaluates music timing, voice concurrency and locale-based dialogue-take selection. Cooked products deliberately record `native_backend_qualified: false` until an actual destination audio backend executes and verifies routing, DSP, capture latency and device behavior.

## Media, camera, compositing and capture API

Managed sources/playlists/proxies, timed captions, image sequences, capture profiles, compositing graphs and calibrated camera/lens/color assets use the media-production surface:

```python
source = editor.create_media_production_asset(
    "tc.media_source", "Master",
    properties={"uri": "media/master.mov", "frame_rate": [24, 1]},
)
proxies = editor.create_media_production_asset(
    "tc.media_proxy_set", "MasterProxies",
    properties={
        "source_asset_id": source.asset_id,
        "proxies": [{"tier": "preview", "uri": "media/master_proxy.mp4"}],
    },
)
preview = editor.preview_media_production_asset(proxies.asset_id)
issues = editor.validate_media_production_asset(proxies.asset_id)
runtime = editor.cook_media_production_asset(proxies.asset_id, platform="windows")
```

Use `media_production_operations` in `capability_contract()` for the supported methods. Preview deterministically resolves playlists, caption cues, image-sequence frames, lens distortion and color matrices. Cooked products record `native_backend_qualified: false` until real codecs, streams, capture devices and target compositors execute and verify them.

## Complete canonical geometry API

The canonical geometry service now covers editable meshes, curves, NURBS, morphs, attributes, UVs, LODs, instancing and deformers plus mesh collections, subdivision surfaces, point clouds, volume geometry, heightfields, CAD/B-Rep, photogrammetry sources, sculpt layers and procedural modeling graphs:

```python
graph = editor.create_canonical_geometry(
    "tc.procedural_modeling_graph", "BuildingGenerator",
    properties={
        "output_node_id": "output",
        "nodes": [{"id": "output", "kind": "output", "inputs": []}],
        "parameters": [{"name": "floors", "type": "int", "default": 4}],
    },
)
issues = editor.validate_canonical_geometry(graph.asset_id)
runtime = editor.cook_canonical_geometry(graph.asset_id, platform="windows")
```

These specialist types use the existing geometry operations and deterministic canonical-geometry cooker. Native CAD tessellation, photogrammetry solving, sparse-volume rendering and point-cloud streaming remain qualification gates rather than inferred capabilities.

## Native asset runtime qualification

Run the executable foundation qualification before claiming native media, audio or specialist-geometry support:

```python
receipt = editor.qualify_native_asset_runtime()
assert receipt["status"] == "passed"
```

The receipt executes and times TC's Pillow image-sequence codec round trip, 48 kHz PCM/DSP path, 250,000-point chunking and bounds pass, heightfield normal generation, and signed-distance volume pass. It also inventories external backends without promoting discovery to parity. FFmpeg/OpenImageIO, audio devices and platform backends, CAD kernels, RealityCapture/photogrammetry solving, PDAL/Open3D streaming, Maya/Blender round trips, and Unreal adapters remain `not_run` until a dedicated adapter test actually executes and records its receipt.

For installed Maya and Unreal hosts, run the isolated cross-host gate:

```python
receipt = editor.qualify_maya_unreal_runtime(
    maximum_stage_seconds=300,
    include_cook=True,
    include_runtime=True,
)
```

The gate records Maya create/save/reopen and FBX reimport, canonical TC scene conversion, Unreal FBX import/save, fresh-process asset and level reopen, Windows cook output, and headless runtime-map launch as separate stages. Downstream stages remain `not_run` if an upstream stage fails. A passing receipt qualifies only the generated static-mesh fixture on the exact recorded host versions; skeletal meshes, animation, complex materials, Niagara, Blueprints and arbitrary production projects require their own fixture matrices.

## Specialized rendering asset API

Rendering umbrellas are available as distinct authoring assets through one consistent API. This covers functions and global parameters; 2D, cube, array, volume and virtual textures; render targets, atlases, channel packs and LUTs; HDRI/IES lighting data; specialized material domains; render/color profiles; shader libraries; and bake sets.

```python
albedo = editor.create_rendering_asset(
    "tc.texture_2d", "HeroAlbedo", properties={"dimensions": [4096, 4096], "color_space": "srgb"},
)
sky = editor.create_rendering_asset(
    "tc.texture_cube", "StudioSky", properties={"source_asset_id": albedo.asset_id},
)
issues = editor.validate_rendering_asset(sky.asset_id, platform="desktop")
runtime = editor.cook_rendering_asset(sky.asset_id, platform="desktop", quality="high")
```

Use `editor.capability_contract()["rendering_operations"]` for the current operation list. Rendering validation includes a suggested `fix` alongside the exact `subject`. Ordinary property edits avoid dependency-closure and shader-permutation work; deterministic cooking performs that heavier work explicitly.

```python
from tech_connector.api import create_api

api = create_api(project_root="C:/project")
for operation in api.surface()["operations"]:
    print(operation["path"], operation["signature"])

for host, functions in api.dcc.catalog()["hosts"].items():
    for function in functions:
        print(host, function["api_call"], function["signature"])
```

`api.surface()` is the current public core and namespace inventory. The DCC
catalog is dynamic; use `api.dcc.catalog()` to inspect the functions installed
in your build. Use `api.features.search(...)` and
`api.features.describe(feature, operation)` to inspect an operation before
calling it. The checked-in catalog reflects the source at generation time and
may differ from a packaged build or an unavailable host bridge.

Garden's small Python namespace routes a larger scene-command registry. Call
`api.garden.commands()` for the current command keys and status, or
`api.garden.search("bevel", department="modeling")` to narrow the list.
`api.garden.describe("modeling.bevel_edges")` returns the registered target
types, preferred hosts, maturity, and outstanding gates. Then use
`api.garden.route(command, target)` to inspect the route before execution.
`api.garden.execute_active(command, ...)` needs an open Garden viewer; a route
or registry entry alone does not execute a command. `api.surface()` lists the
Garden command catalog as a dynamic surface so the small facade count is not
mistaken for the total scene-command count.
The website guide includes a searchable Garden command reference. Ophanim's
five Python methods cover opening, capture, listing, and invoking 32 allowlisted
desktop actions. Those actions require an already open editor and the UI thread;
they are not headless image-processing functions.

The Garden exposes runtime creation, character decisions, graphs, and simulation
through direct methods. The project editor has a larger declared contract:
`api.kingdom.editor_capabilities()` groups its operations,
`api.kingdom.editor_describe("create_material")` shows the signature, and
`api.kingdom.editor_call("create_material", ...)` invokes a declared operation.
The runtime facade also exposes `audit_runtime`, `qualify_runtime`,
`solve_grounded_animation`, and `step_vehicle` for an existing runtime.
Qualification returns evidence for the runtime under test; it does not certify
an entire release or platform.

### Unified editor runtime participation

The Garden World Editor uses
`tech_connector.game_engine.runtime.runtime_participation_service` to keep
authoring visibility separate from runtime inclusion:

- `runtime_participation(entity)` resolves the editor, Play, and build policy.
- `runtime_entity_copy(entity)` returns the isolated runtime form or `None` for
  a live source reference/editor helper; editor-only components are removed.
- `runtime_participation_audit(entities)` reports included and excluded actors
  with reasons suitable for build diagnostics.

These are deterministic engine services, not a visibility toggle. A live DCC
object becomes playable only after explicit conversion to a TC asset. The UI
action **Create Runtime-Ready TC Asset…** routes through
`scene.convert_selection_to_tc`, saves the generated `.tcscene`, and refreshes
the project asset inventory.

### Official host APIs

The DCC function catalog counts **bundled Tech Connector wrappers**. It does
not count the host's own API. With an active bridge, call an official Python
function by its full path, for example:

```python
maya = api.dcc.maya.call("maya.cmds.ls", kwargs={"selection": True})
unreal_asset = api.dcc.unreal.call(
    "unreal.EditorAssetLibrary.load_asset", "/Game/Characters/Hero"
)
maya_commands = api.dcc.native_catalog("maya")
unreal_classes = api.dcc.native_catalog("unreal")
asset_methods = api.dcc.native_catalog("unreal", "unreal.EditorAssetLibrary")
vendor_names = api.dcc.reference_search("selection", host="maya", limit=20)
for reference in vendor_names["results"]:
    print(reference["name"], reference["execution"])
```

For native host objects that need to be used together, run the complete script
through the bridge:

```python
result = api.dcc.maya.execute_python("""
import maya.api.OpenMaya as om
selection = om.MGlobal.getActiveSelectionList()
print([selection.getDagPath(i).fullPathName() for i in range(selection.length())])
""")
if result.ok:
    print(result.result["output"])
else:
    print(result.error)
```

This executes in Maya, so `MSelectionList` and `MDagPath` remain in its process
for the duration of the call. The response is captured text. A connected,
authenticated host bridge and an unlocked Tech Connector license are required.
The same `call` and `execute_python` choice applies to connected Unreal and
other Python host bridges. Search results include an `execution` hint showing
the appropriate route, or `documentation_only` when there is no general Python
route in this build. The hint is a routing guide, not a successful connection
or callability check.

`native_catalog` asks the running host for callable members and can be drilled
down by module or class path. It also supports 3ds Max (`pymxs`), Blender
(`bpy`), Houdini (`hou`), MotionBuilder (`pyfbsdk`), and Substance 3D Painter
(`substance_painter`) when their Python bridge is connected. Unity uses C# and
is not part of this Python discovery path. Photoshop's UXP bridge remains
development-only. No RealFlow connector is present in this build. Calls that need host objects or
non-JSON arguments may require a script running inside the host. A catalog
entry proves discoverability, not successful execution or compatibility with
every host version or plugin.

See Autodesk's [Maya Python command help](https://help.autodesk.com/cloudhelp/2025/ENU/Maya-Scripting/files/GUID-19B8FB68-AF9B-43A2-84EC-5C7A3AE46CB2.htm)
and Epic's [Unreal Python API reference](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/?application_version=5.8)
for the host's versioned method descriptions.

## Other reference areas

- [LLM queue management](../LLM_QUEUE_MANAGEMENT.md): scheduling, cancellation,
  and queue telemetry.
- [Licensing backend contract](../LICENSING_BACKEND_API.md): provider-neutral
  client endpoints and metadata boundaries. This is a contract, not a public
  payment or entitlement issuance endpoint.
- [Engine asset system](../TC_ENGINE_ASSET_SYSTEM_PLAN.md): asset and editor
  Python API context.

For desktop controls and workflows, return to the [desktop guide](../UI_USER_GUIDE.md).

## Engine conversion and pose APIs

`TCEditorAPI` exposes `engine_conversion_coverage`, `convert_engine_asset_batch`, `create_pose_asset`, `preview_skeleton_pose_update`, and `update_skeleton_pose_from_asset`. Start with the [conversion contract](CONVERSION.md) and [pose workflow](ENGINE_ANIMATION.md). Batch converters consume exported JSON, not arbitrary native engine binaries. Pose presets currently use a local-pose schema in tc.data assets. These methods use an explicit project root and existing asset IDs.

### Semantic live-scene deltas

Live DCC and engine sessions use `tech_connector.scene_frame_delta.v1`. Providers should send stable `native_id` values and only the fields that changed. `normalize_frame_delta(packet, provider_id)` classifies packets into `transform`, `hierarchy`, `visibility`, `material_parameters`, `skeleton_pose`, `morph_weights`, `camera`, `deformation_points`, `topology`, or `structure` updates. `object_update_kinds(item)` exposes the same classification for one node.

Normal interaction sends transforms/world matrices, parent identity, visibility, material parameters, joint palettes, and morph weights. It does not send evaluated vertices. `deformation_points` is an explicit compatibility path for unsupported deformers or cache playback; `topology` and `structure` trigger background reconciliation. This contract applies equally to Maya, Blender, Houdini, Unreal, Unity, and future providers.
# Unreal API index discovery

`tech_connector.api.unreal_api_index_status(version="5.8")` returns the
canonical Unreal API cache location, version, provenance and record count.
The offline Epic documentation cache is the baseline index; project-local live
reflection is an optional enrichment and must not be treated as the only index.

```python
from tech_connector import api

status = api.unreal_api_index_status()
assert status["available"]
print(status["record_count"], status["index_file"])
```

## Cross-DCC API health

`api.dcc_api_status()` reconciles the bundled official vendor-name index,
Tech Connector wrapper functions and registered typed operations. Pass a host
name for one host. This is structural availability; live-host qualification is
reported separately and is still required before claiming behavioral parity.

```python
all_hosts = api.dcc_api_status()
maya = api.dcc_api_status("maya")

assert all_hosts["available"]
print(maya["official_reference_count"])
print(maya["wrapper_function_count"])
print(maya["executable_operation_count"])
```
