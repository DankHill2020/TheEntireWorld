# Engine asset editors and feature library

[UI library](README.md) · [Animation and rigs](ENGINE_ANIMATION.md) · [DCC workflows](DCC_WORKFLOWS.md) · [Conversion](CONVERSION.md) · [Shortcuts](HOTKEYS.md)

## Find and open an editor

Open **Tools > Kingdom (Game Engine)** to select the engine context in the shared World Editor, then locate assets through Content Browser. **Ctrl+Space** toggles Content Browser while retaining a viewport-first layout. Use search, folder, type, collection and favorite filters. Open an asset to get its dedicated editor. **Locate in Assets** or **Ctrl+B** from the dedicated editor reveals that asset and clears filters that would hide it. Missing/stale inventory refreshes in the background.

![Actual populated asset browser with sample assets and project actions](../assets/ui/15-populated-assets.png)

The dedicated editor has **Properties**, **Save**, **Undo**, **Redo**, **Compile**, **Reimport**, **Validate**, **References**, **Locate in Assets** and **Preview**, where applicable. Review validation results and dependency references before compiling or saving. Some controls may be disabled for unsupported/imported states. Saving authoring data does not prove the player or a foreign-engine converter consumes it.

## Scene and player work

The World Editor combines the authoritative Garden viewport, Outliner, Details, Content Browser and specialized engine docks. Selecting Garden or Kingdom changes tool context without changing the level, camera, selection, or history. Select an actor/component before editing its transform or properties. Use focus/visibility controls to reclaim viewport space; explicit Content Browser requests remain available on medium-height windows and collapse on very short windows. Viewport focus restores prior dock visibility. See [workspaces](WORKSPACES.md) for DCC tools, DCC Driver and Terminal Tools; [shortcuts](HOTKEYS.md) covers play/simulate/step, transform tools and bookmarks.

Live DCC references can be edited in this viewport, but they are not real project assets and are excluded from Play/build. Use **Create Runtime-Ready TC Asset…** in Details to capture a selected reference into `Assets/Converted`. Registered TC assets participate in Play immediately; editor-only controls and source-link helpers are filtered from the runtime copy.

Inspect the selected level, game rules, input, character components and build target before **Play**, **Simulate** or packaging. A native-player run is the place to qualify movement, render output, contacts and gameplay behavior. Editor previews and cook plans have narrower purposes.

## Feature groups

- **Animation/character**: skeletons, skin bindings, skeletal meshes, animation clips, masks, 1D/2D blend spaces, state controllers, procedural animation, control rigs and IK retargeting. Use the [animation guide](ENGINE_ANIMATION.md).
- **Rendering/geometry**: meshes, materials/instances, shader graphs, textures, geometry optimization, grooms and hair materials. Check source channels, generated/compiled outputs, target backend and render differences.
- **Physics/FX**: physics bodies/constraints/scenes, collision, physical materials, vehicles, simulation/effect systems, cloth and fabric. Authoring or profiling controls do not establish all native solver paths.
- **Gameplay/data**: input maps, gameplay graphs/classes, behaviors, data/schema/struct/enum/table assets, components, characters and game rules. Check references, validation and execution support for the chosen platform.
- **World/cinematics**: levels, prefabs, terrain, foliage, biomes, partitions, data/HLOD layers, lighting, navigation and sequences. Inspect scene bindings, ownership and rebuild/bake outputs.
- **Audio/media/UI/build**: audio clips, sound graphs, mixers, attenuation/reverb, video, fonts, UI documents, image projects and packaging profiles. Source authoring and runtime/backend support differ; verify the specific output.

## Complete installed asset inventory

The following inventory was generated from the actual asset registry and editor tab definitions on 2026-11-02. It covers all 65 registered types. **Maturity is the registry declaration**, not proof of runtime or external-conversion parity. Listed tabs describe the editor shell; individual pages may be specialized controls, properties or guidance-only surfaces. Types without explicit tab definitions use Overview/Properties/Dependencies. Check each editor's validation and output, and consult [conversion coverage](CONVERSION.md#exported-engine-asset-batches) separately.

### Animation

- **Animation Clip** (`tc.animation_clip`). Registry maturity: `runtime_ready`. Creatable; file import flagged. Editor tabs: Timeline, Curves, Events, Root Motion, Compression.
- **Animation Controller** (`tc.animation_controller`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: State Machine, Parameters, Transitions, Pose Graph, Debugger.
- **Animation Mask** (`tc.animation_mask`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Skeleton, Bone Weights, Feathering, Preview.
- **Blend Space** (`tc.blend_space`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Blend Space, Samples, Axes, Preview, Diagnostics.
- **Cloth** (`tc.cloth`). Registry maturity: `experimental`. Creatable; file import flagged. Editor tabs: Setup & Paint, Fabric Regions, Seams, Collision, Simulation LODs, Validate & Bake.
- **Control Rig** (`tc.control_rig`). Registry maturity: `experimental`. Creatable; file import flagged. Editor tabs: Structure, Rig Graph, Controls, Hierarchy, Variables, Rig LOD, Debugger, Validate & Bake.
- **Fabric Material** (`tc.fabric_material`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Fabric Properties, Drape Preview, Usage.
- **Groom** (`tc.groom`). Registry maturity: `experimental`. Creatable; file import flagged. Editor tabs: Groups, Guides & LODs, Viewport, Cards & Meshes, Materials, Physics, Interpolation, Diagnostics, Platform Overrides, Import & Rebuild.
- **Groom Binding** (`tc.groom_binding`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Binding Setup, Root Projection, Preview, Validation.
- **IK Retargeter** (`tc.ik_retargeter`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Chain Mapping, Retarget Poses, Root Motion, Preview, Validate & Bake.
- **IK Rig** (`tc.ik_rig`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Chains & Goals, Solver Preview, Excluded Bones, Debug, Validate & Cook.
- **Procedural Animation Profile** (`tc.procedural_animation_profile`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Rig Preview, Ground IK, Limb Setup, Pelvis, Runtime Debug.
- **Skeleton** (`tc.skeleton`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Hierarchy, Sockets, Retarget Pose, Validation.
- **Skin Binding** (`tc.skin_binding`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Weights, Deformers, Transfer, Export.

### Audio

- **Audio Attenuation** (`tc.audio_attenuation`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Distance, Spatialization, Occlusion, Reverb Send, Preview.
- **Audio Clip** (`tc.audio_clip`). Registry maturity: `runtime_ready`. Not directly creatable; file import flagged. Editor tabs: Waveform, Playback, Loop & Trim, Compression, Spatial Preview.
- **Audio Mixer** (`tc.audio_mixer`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Mixer, DSP Chains, Sends, Snapshots, Meters, Profiler.
- **Audio Reverb** (`tc.audio_reverb`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Reverb, Impulse Response, Frequency Response, Preview.
- **Sound Cue** (`tc.sound_cue`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Sound Graph, Parameters, Attenuation, Concurrency, Source Effects, Profiler.

### Build

- **Build Profile** (`tc.build_profile`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Target, Included Levels, Quality, Validation, Package Output.

### Cinematics

- **Level Sequence** (`tc.level_sequence`). Registry maturity: `runtime_ready`. Creatable; file import flagged. Editor tabs: Sequence, Curve Editor, Bindings, Render & Export, Validation.

### FX

- **Effect System** (`tc.effect_system`). Registry maturity: `runtime_ready`. Creatable; file import flagged. Editor tabs: Viewport, System Timeline, Emitter Stack, Modules, Scalability, Profiler.
- **Simulation Profile** (`tc.simulation_profile`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Viewport, Solver Graph, Domains, Fields, Cache, Profiler.

### Gameplay

- **Behavior Script** (`tc.behavior`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Overview, Properties, Dependencies.
- **Character Definition** (`tc.character_definition`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Character, Component Setup, Movement, Animation, Input & Camera, Abilities & Attributes, Networking, Validation.
- **Component Archetype** (`tc.component_archetype`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Component Hierarchy, Exposed Properties, Inheritance, Replication, Preview, Validation.
- **Data Asset** (`tc.data`). Registry maturity: `runtime_ready`. Creatable; file import flagged. Editor tabs: Values, Schema, Bundles & Tags, Usage, Validation.
- **Data Schema** (`tc.data_schema`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Fields, Inheritance, Defaults & Constraints, Usage, Validation.
- **Data Table** (`tc.data_table`). Registry maturity: `runtime_ready`. Creatable; file import flagged. Editor tabs: Table, Row Schema, Import & Export, Usage, Validation.
- **Enum** (`tc.enum`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Entries, Usage, Validation.
- **Game Ruleset** (`tc.game_ruleset`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Game Setup, Player & Spawn, Input, Physics, Validation.
- **Gameplay Class** (`tc.gameplay_class`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Class Definition, Components, Event Graph, Debugger, Validation.
- **Gameplay Graph** (`tc.gameplay_graph`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Components, Event Graph, Variables, Debug.
- **Input Map** (`tc.input_map`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Actions, Contexts, Bindings, Live Input Debug.
- **Struct** (`tc.struct`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Fields, Inheritance, Defaults & Constraints, Usage, Validation.

### Geometry

- **Geometry Optimization Profile** (`tc.geometry_optimization_profile`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Pipeline, Material Baking, Skinning, Visibility & Culling, Selection Sets, Reports, Batch & Distributed.
- **Skeletal Mesh** (`tc.skeletal_mesh`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Viewport, Skeleton, Skin, Morphs, LODs & Bone LODs, Materials, Import.
- **Static Mesh** (`tc.static_mesh`). Registry maturity: `authoring_preview`. Not directly creatable; file import flagged. Editor tabs: Viewport, Geometry, LODs, Materials, Collision, Import.

### Media

- **Video** (`tc.video`). Registry maturity: `authoring_preview`. Not directly creatable; file import flagged. Editor tabs: Overview, Properties, Dependencies.

### Physics

- **Collision Geometry** (`tc.collision`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Overview, Properties, Dependencies.
- **Physical Material** (`tc.physical_material`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Surface Response, Collision Preview, Usage.
- **Physics Asset / Ragdoll** (`tc.physics_asset`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Bodies & Constraints, Collision, Physical Animation, Profiles, Validate & Cook.
- **Physics Constraint** (`tc.physics_constraint`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Constraint Setup, Limits & Drives, Breakability, Validate & Cook.
- **Physics Scene** (`tc.physics_scene`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: World Physics, Gravity & Fields, Collision Layers, Solver, Profiler.
- **Vehicle Rig** (`tc.vehicle_rig`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Vehicle Preview, Wheel Setup, Suspension, Steering & Drive, Tire Response, Runtime Debug.

### Project

- **Project Settings** (`tc.project_settings`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Project, Startup, Gameplay, Rendering, Physics, Audio, Build, Platforms, Validation.

### Rendering

- **Hair Material** (`tc.hair_material`). Registry maturity: `experimental`. Creatable; no generic file-import flag. Editor tabs: Fiber Properties, Strand Preview, Card Preview, Usage.
- **Image Project** (`tc.image_project`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Overview, Properties, Dependencies.
- **Material** (`tc.material`). Registry maturity: `runtime_ready`. Creatable; file import flagged. Editor tabs: Preview, Material Graph, Parameters, Compile, Usage.
- **Material Instance** (`tc.material_instance`). Registry maturity: `runtime_ready`. Creatable; no generic file-import flag. Editor tabs: Preview, Parent & Overrides, Permutation Cost.
- **Shader Graph** (`tc.shader_graph`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Preview, Shader Graph, Generated Code, Compile Targets, Errors.
- **Texture** (`tc.texture`). Registry maturity: `authoring_preview`. Not directly creatable; file import flagged. Editor tabs: Preview & Import, Channels, Mips, Compression, Usage.

### UI

- **Font** (`tc.font`). Registry maturity: `authoring_preview`. Not directly creatable; file import flagged. Editor tabs: Overview, Properties, Dependencies.
- **UI Document** (`tc.ui_document`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Layout & Hierarchy, Validation.

### World

- **Biome** (`tc.biome`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Biome Preview, Species, Climate Rules, Masks & Exclusions, Generation, Validation.
- **Data Layer** (`tc.data_layer`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Layer Contents, Hierarchy, Runtime State, Outliner, Validation.
- **Foliage Type** (`tc.foliage_type`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Placement, Terrain Rules, Instance LODs, Collision & Navigation, Wind, Validation.
- **HLOD Layer** (`tc.hlod_layer`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Clustering, Proxy Generation, Material Baking, Transitions, Build Report.
- **Level** (`tc.level`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Overview, Properties, Dependencies.
- **Lighting Scenario** (`tc.lighting_scenario`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Lighting Preview, Environment, Lightmaps, Reflections, Build, Diagnostics.
- **Navigation Mesh** (`tc.navigation_mesh`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: Navigation Preview, Agents, Areas & Costs, Links, Build, Runtime Debug.
- **Prefab** (`tc.prefab`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Prefab Viewport, Hierarchy, Components, Exposed Properties, Overrides.
- **Procedural Geometry Graph** (`tc.procedural_graph`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Graph, Parameters, Geometry Preview, Cook & Cache, Runtime Generation, Interchange, Diagnostics.
- **Terrain** (`tc.terrain`). Registry maturity: `authoring_preview`. Creatable; file import flagged. Editor tabs: Sculpt, Paint, Layers, Erosion, LODs & Collision, Build & Validate.
- **World Partition** (`tc.world_partition`). Registry maturity: `authoring_preview`. Creatable; no generic file-import flag. Editor tabs: World Grid, Data Layers, HLOD, Streaming Sources, Budgets, Diagnostics.
