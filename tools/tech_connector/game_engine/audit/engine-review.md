# Garden as a production engine

**28 December 2026 · Full product review after the first foundation changes**

**Decision.** Continue developing Garden as an integrated Windows prototyping and authoring environment. Keep commercial game delivery, large collaborative productions, alternative graphical targets and unrestricted engine replacement outside the supported scope until demonstrated. A small team can explore real mechanics today. I would still expect its programmers to intervene when the team needs a new runtime behavior, a reproducible bug report, or a target-specific release.

The defining problem is continuity of work. Garden represents many more things than a creator can currently edit, inspect and preserve through delivery. The geometry in an artist's file, the values in a form, the object in the viewport, the simulated result and the package can all be different versions of what appears to be one thing. That issue affects every discipline and is the most important competitive gap.

## Read this as a team

| Who is asking? | Decision the chapter supports |
| --- | --- |
| Studio lead, producer | [Can the team build, collaborate, diagnose, patch and recover a real product?](production-depth.md) |
| Designer, new creator, accessibility lead | [Can people find the right control, change it, discover the result and preserve their work?](editor-workflows-depth.md) |
| Tools engineer, technical artist | [What is behind each editor tab and what does a successful operation establish?](authoring-coverage.md) |
| Gameplay programmer, designer | [Can we invent mechanics outside the starter rules and retain state?](gameplay-depth.md) |
| Programmer, QA, support | [Can we stop the right game, inspect a decision, replay the fault and attribute cost?](debugging-depth.md) |
| Animator, character artist, rigger | [Can we import, retarget, author motion, diagnose foot contact and recover from a fall?](animation-systems-depth.md) |
| Physics engineer, technical designer | [Are collision, constraint, vehicle, water and destruction controls physically meaningful?](physics-systems-depth.md) |
| Artist, lighting lead, FX developer | [How far do authored choices survive through the renderer and how can we change the look?](render-pipeline-depth.md) |
| Level designer, environment artist | [Can we sculpt, generate, stream, edit and revisit a world without losing intent?](world-production-depth.md) |
| Sound designer, cinematic artist | [Do authored sound, camera, subtitle and capture settings reach the actual output?](sound-and-media-depth.md) |
| Pipeline engineer, AI user | [Can people and agents use the same API and verify exactly what changed?](automation-depth.md) |

The [engine comparison](competitive-status.md) and [primary references](competitive-review.md) explain the external standards. The [246-item baseline](capabilities.csv) supplies detailed original requirements. The new [tab-level inventory](asset-workflows.csv) and [native graph mapping](native-graph-map.csv) record the current scope of two specific interfaces.

## Findings that change the priorities

1. **Give creators a reliable definition of saved, playing and verified.** Save All has a narrower scope than its name implies. A stale session can appear current. An asset-level test can pass without observed outcomes. A successful graph call can be a simulation separate from the selected game. These are related risks to every editor, build and AI integration. The first investment should be explicit ownership of documents, versions, running instances and observations.
2. **Redesign the experience around tasks.** A large catalog is real work, but a label such as Runtime Debug sets a promise. Of 19 default tab names containing Debug, four lead to a specialized branch in the shared asset editor. Of 11 containing Profiler, one does. A generic panel can be perfectly appropriate for data. Where a title promises an action, take the user to the real tool or name the page accurately. Do not spend a release manufacturing tabs.
3. **Agree on the meaning of each feature across implementations.** Portable AI evaluation and C++ resolve some utility selections differently. A retargeted clip can acquire a destination skeleton ID before a motion solve has been established. A lowered terrain resolution can select generated noise in place of authored heights. These problems cannot be solved by adding a new prompt, model or preset.
4. **Debugging is a customer feature.** A developer must be able to select an instance in Play, see who last wrote a value, identify the frame where it diverged, compare before and after, and share a reproducible recording. Garden already has useful individual tools. They need common identity, clocks, source mapping and retention.
5. **Artistic control must reach the shipped frame.** The unit of progress is an author independently changing how a game looks and retaining that change across profiles. A universal default look would undermine the reason for choosing Garden. Artists need explicit authority over scene lighting, material response, deformation, motion cadence, camera, FX, UI and color. A renderer should say which choice it could not preserve.

## How much is there today?

The [original assessment](README.md) split 246 capabilities into 37 functional, 145 partial, 24 experimental, 13 placeholders and 27 missing. The 56 P0 classifications apply to particular claims. No row met the stronger production, competitive or differentiation standards. This is the historical baseline. One capability can be a small working loader or a whole multiplayer workflow. Averaging them would obscure release blockers.

**Fresh static analysis** covered all 267 built-in descriptors across 14 asset families, 1,438 declared tab placements, 90 specialization conditions in nine builders and 85 named graph operations in 33 groups. The Python argument table and native operation comparisons agree on those 85 names. The editor comparison found 157 matching tab routes across 81 types. The other 1,281 placements use guidance in that shell. Additional property panels, dynamic pages, separate editors, APIs and native runtime systems exist. These counts measure routing, not the number of useful assets or functions.

**Evidence boundary.** I checked the 44 Python hashes in the [last foundation record](foundation-evidence.json) against this workspace. They match. That earlier run had 494 passes in 59 modules, no failures or skips and one warning. It demonstrated scoped numerical GPU work, reference handoff and better pinned cloth behavior. Historical replay records cover a saved Third Person exercise. None of these independently qualifies a complete shipped game. This pass inspected source, reference material, prior captures and records. No new live session, model benchmark, performance trial, certification or head-to-head engine test was run.

## System assessment

Each column asks a different question. Technical means an actual consumer or result exists. Workflow concerns the person completing the job. Extension concerns changing behavior without maintaining a private engine fork. Judgments apply to the paths reviewed. A missing demonstration remains an open question, even where source code looks promising.

| System | Technical position | Creator workflow still needed | Extension boundary still needed |
| --- | --- | --- | --- |
| Projects and scenes | IDs, compatibility checks, undo journals and selected recovery paths exist. | One dirty-document list, project-wide save results, conflict comparison, restore and safe reopen. | Versioned serializers and migrations with shared references, units and unknown-field preservation. |
| General editing | Menus, palette, dockable tools, viewport and asset tabs exist. | Consistent selection, local/global undo scope, multi-edit, visible overrides, workspaces, focus and cancellation across tools. | Register commands with applicability, undo, shortcuts, accessibility text and one API operation. |
| Assets and DCC | Importers, source relationships, validation and cooking exist. | Trace source to derived file, reimport changed topology, compare losses, preserve manual work, find every affected consumer. | Publish conversion capabilities and round-trip loss reports per format, host version and target. |
| Gameplay code and graphs | Classes, graph instances, events and native mechanics work in bounded paths. | Edit reusable behavior, navigate referenced functions, debug on the selected object and preserve state across reload. | Project-defined components and typed functions with lifecycle, versioning and native bindings. |
| Starter games and 2D | Editable level generation and real native replay paths exist. | Change intentional defaults without false validation errors. Compose input, interactions, win, loss, saves and accessibility. Offer a direct room and tile workflow. | Optional systems, reusable recipes and adoption of modified defaults without regeneration. |
| Input and camera | Native keyboard, controller and camera behavior exists. | Conflict-aware rebinding, focus transitions, per-player devices, camera collision and visible input consumption. | Data-driven action contexts, devices, camera rigs and blend policies. |
| AI, abilities and progression | Portable behavior and ability evaluators coexist with native gameplay branches. | Trace decision scores, suppressed actions, navigation and cost, interrupt, refund and save outcomes. | Custom tasks, scoring, target filters, ability actions and persistence with one meaning in each runtime. |
| Motion and rigs | Skeletal playback, controls, pose tools and authoring workflows exist. | Reliable retargeting, retime and layer editing, root motion, pose search, foot locks and state-machine diagnosis on imported characters. | Skeleton mapping, solver ordering, per-instance clocks and LOD-aware evaluation. |
| Faces and deformation | Facial controls, shapes and shading paths provide useful building blocks. | See joint and morph contributions, correctives, eye alignment, lips, wrinkles and final skinned output through LODs. | Editable response profiles and deformation stages with declared order and cost. |
| Physics and vehicles | Native contact, joints, CCD, wheel and query paths exist. | Reliable filters, contact impulse overlays, meaningful iteration settings, constraint tuning, sleeping bodies and repeatable falls. | Units, tick, shape and query semantics shared by any replacement solver. |
| Cloth and simulation | Stronger solver choice and small numerical checks. | Garment binding and collision on moving characters, scale-aware pinning, paint, cache, reset and troubleshooting. | Per-domain compatibility, resource transfer, replay and explicit fidelity loss on fallback. |
| Rendering and materials | D3D11 forward shading and several graph/preview paths. | Compile authored nodes to a target, inspect textures by role, compare images and diagnose pass costs. | Pass dependencies, shader and resource interfaces independent of the device and editor. |
| Lighting and art direction | Sky, lighting and presentation controls with bounded native lights. | Editable light selection, shadows, exposure, grading, temporal behavior and material response. Show target limitations and approved substitutes. | Artist-owned lighting and compositing stages, per-camera profiles, protected style choices. |
| FX | Particle calculation and tracing work in selected domains. | Run real authored emitters on events, inspect multiple impacts, alpha, depth, ribbons, volumes, cache playback and budgets. | Custom modules sharing data layouts and event identities across CPU, GPU and baked playback. |
| Worlds and procedural content | Cells, world products, procedural tools and asynchronous reads exist. | Preserve authored extent, layers, splines, foliage, water, navigation and edits through rebuild and streaming. | Deterministic generation inputs, stable placement IDs, partial rebuild and measurable residency. |
| UI and accessibility | UI documents, preview data and native HUD paths. | Responsive bindings, localized text, font fallback, subtitles, pointer-free navigation, high DPI, narration and touch on device. | Widgets, input adapters and accessible semantics shared with automation. |
| Audio | Mixer output, authoring controls and portable evaluation. | Spatial audition, sends, real voice meters, occlusion, DSP, dialogue, transition and device recovery. | Custom routing, processors and optional middleware with time and channel contracts. |
| Cinematics and media | Timelines, camera data, commands and a BMP sequence path. | Calibrated lenses, seeking without side effects, reliable cuts, frame-accurate audio, layers, EXR and queue resumption. | Camera, capture, color, codecs and timecode providers with frame provenance. |
| Multiplayer | Headless network probes, selected reconciliation and replay. | Playable clients, authority, per-user relevance, reconnect, travel and diagnostics under loss. | Optional lobby, identity and transport providers separate from gameplay state and authority. |
| Debugging and performance | Snapshots, stepping, graph traces, CPU and GPU timings exist. | One timeline from input and gameplay to presentation with reliable attachment, sample coverage, memory ownership and comparisons. | Common typed events, debugger adapters, trace readers and device counters. |
| Build and platform | Windows is the strongest desktop path. Diagnostics exist on other targets. | Profile selection, limits, correct artifact names, install, update, recovery and save migration. | Platform adapters for device, graphics, sound, input, storage, threading and networking. |
| Teams and shipping | Local coordination, build recipes and inventory checks exist. | Semantic diffs, locking, merge and conflict resolution, build provenance, symbols, incident response and patch rehearsal. | Versioned extension lifecycle and reproducible build inputs across workers. |
| AI and automation | Shared editor methods and transport paths. | Explicit scope and preview, protected changes, real completion, recovery after interruptions and user-readable diagnostics. | Identical operations and evidence for manual work, local models, cloud models and headless automation. |

## Competitive position

Garden's best opportunity is to preserve creative intent across tools while showing developers the practical consequences of every choice. It has yet to demonstrate that advantage through production use.

* **Unreal** sets a useful bar for reusable gameplay frameworks, in-context animation and physics tools, materials, world management, Niagara, live inspection and packaging. Garden should first match the ability to inspect a finished behavior and change it safely. [Gameplay framework](https://dev.epicgames.com/documentation/en-us/unreal-engine/gameplay-framework-quick-reference-in-unreal-engine) · [Physics assets](https://dev.epicgames.com/documentation/en-us/unreal-engine/physics-asset-editor-in-unreal-engine) · [Niagara](https://dev.epicgames.com/documentation/en-us/unreal-engine/overview-of-niagara-effects-for-unreal-engine)
* **Unity and Godot** give useful examples of reusable asset workflows, configurable rendering, target profiles and composable scenes. Small teams should be able to start simply, then replace a system without having to rebuild their game. [Unity asset database](https://docs.unity3d.com/6000.0/Documentation/Manual/AssetDatabase.html) · [Unity build profiles](https://docs.unity3d.com/6000.0/Documentation/Manual/create-build-profile.html) · [Godot scenes](https://docs.godotengine.org/en/stable/getting_started/step_by_step/nodes_and_scenes.html)
* **O3DE, Stride, Flax and Bevy** are useful references for making render passes and systems replaceable. **GameMaker** should inform an intentionally small 2D workspace. **CRYENGINE** is a reference for environmental lighting visualization and documented limitations. [Comparative decisions and links to the primary sources](competitive-status.md)
* **Specialist tools** matter where a general engine often stops. Compare against an animator revising a pose, an FX artist tracing a cached simulation and a sound designer auditioning a bus. Measure the revision loop and what survived the handoff. [Animation](animation-systems-depth.md) · [Effects](render-review.md) · [Sound and media](sound-and-media-depth.md)

## How I would structure the engineering program

Keep the current Python and Qt editor and C++ player. Move responsibility across a boundary when two real consumers need the same information. Give a custom extension exactly the same contract as an engine feature. Start by applying these rules to a saved asset, a running object and a rendered frame.

| Shared responsibility | Must answer for every affected system | Design consequence |
| --- | --- | --- |
| Project and document ownership | Which revision did I open, what changed, who else changed it, what can I undo? | Stable IDs plus revisions, explicit dirty state, atomic commits, recovery records and source-control integration. |
| Runtime identity and time | Which session, world, object, tick, camera and frame did I inspect? | One session selector, event identities, clock conversion and a bounded recording format. Never attach by display name alone. |
| Execution support | Can this product actually run here, with what behavior, cost and fallback? | Versioned capabilities per implementation and device. Distinguish an approximation, compiled output and a live result. |
| Shared data and behavior | What do a graph, skeleton, scene, input, save and effect mean at each stage? | Stable intermediate data with units, compatibility, validation, declared differences and source mapping. Keep task-specific formats where they add value. |
| Extension lifecycle | Who provides an operation, what does it need, which resources can it change and how is it removed? | Dependency checks, cancellation, resource ownership, unload and a safe fallback. Begin with a render pass, component and solver. |
| Independent evidence | What observed output supports the claim and what remained unchanged? | Record source, build, target, observer and actual result. A missing result stays unverified. Revoke stale results. |

### Recommended order within the approved roadmap

**1. Protect work and make results trustworthy.** Resolve partial Save All, deployment of stale revisions, missing observations counted as passes, wrong-instance debugging and live-session acknowledgements. Interrupt every step of one multi-asset authoring transaction. Preserve a competing edit, explain the conflict and resume once. Leave the existing offline player and tests available.

**2. Complete developer iteration.** Connect the editor, asset browser, debugger, graph, player and performance tools to the same run. Record inputs, state and rendered frames together. Expose first divergence, effective values and override sources. Provide save, compare, cancel, retry and revert in context. Use the actual player as the visual reference before replacing any fast preview.

**3. Prove several different types of work.** Run the production trials below. Correct shared semantics for events, motion, physics, world placement and target profiles. A task is incomplete until technical output, usability and extension each meet their own check. Do not compensate for one failing dimension by increasing another.

**4. Establish a minimum shipping engine.** Package two small, substantially different editable games. On a clean Windows machine install, bind controls, change language, play, save, quit, patch, reload and roll back. Trace asset and runtime rights through release review. Have a second developer reproduce the build and diagnose a controlled failure.

**5. Expand by product need.** Broaden open-world, cinematic, specialist simulation and network capabilities. Prove a second graphical implementation on Linux before multiplying targets. Apply one project’s profiles across devices. Validate actual interactions on mobile, Web and XR. Treat restricted platforms as separate readiness decisions. The detailed [platform matrix](delivery-review.md), [target projects](project-validation.md) and [approved sequence](roadmap.md) remain in force.

### Parallel production trials

These are proposed acceptance scenarios. They deliberately use ordinary work, editable projects and negative controls instead of custom showcase code.

| Trial | What must remain true after the change | What must be independently observed |
| --- | --- | --- |
| A designer makes a mechanic the template did not anticipate | A new component works in two games. Removing combat leaves movement, save and interaction functional. | Correct object, execution order, ability cancel and refund, fresh-process inventory, clean undo and no changes outside scope. |
| An animator retargets a character and revises contact | A different skeleton runs, climbs, falls, gets up on a slope and changes detail level without a second authored animation set. | Sample actual transforms and contacts. Check drift, skin, cloth and input recovery at variable frame pacing. |
| An artist makes the same game look different | Alter material response, lighting, camera and FX independently. Keep mechanics, camera path and protected UI unchanged during comparison. | Matched editor and packaged frames, deliberate differences between looks, stable silhouettes, budget and unsupported feature reports. |
| A level designer changes the world with a collaborator | Sculpt, paint, reimport a prop, move one placement and change a layer. Preserve the other artist’s override. | Fixed terrain bounds, matching edges, correct collision, AI paths, persistent changes and measured resource release after unloading. |
| A programmer and QA track a live bug | Two players have identical object names. Stop one, inspect its last writer and replay the issue after restart. | Same instance and event on the selected trace, correct frames and costs, no interference with the other player. |
| A small team ships a pixel game | The workflow can omit heavy 3D systems. Designers edit room layers, collisions, gameplay and text without a native code change. | Pixel stability, focus, readable translated UI, audio, win and loss loops, saves, updates, recovery and a working installation. |
| A sound designer and filmmaker revise a shot | Change camera, localized dialogue and virtual environment at a cut, then rerender only the affected range. | Camera calibration, exact visible and audible frame boundaries, actual file format, no skipped events and reproducible isolated output. |

## What to measure on every milestone

* **Technical.** Measure output state or pixels, negative controls, repeatability, resource ownership and failure recovery. Document exactly which platform and execution path passed.
* **Workflow.** Have another person complete a task without coaching. Record time to first useful result, where help was needed, steps to identify a failure, discarded work, successful undo and whether the user could explain what happened.
* **Extensibility.** Have someone outside the feature team add and remove a component, renderer pass, importer or tool without editing engine internals. Reject an incompatible extension and preserve project data.
* **Performance.** Proposed targets for the reference 3060 Ti are 1080p with p95 frame time at most 16.7 ms and p99 at most 25 ms, warm Play to first accepted input under 3 seconds at p95, and visible editor feedback within 250 ms. Repeat with a DCC open. Track allocations through 50 open/Play/Stop cycles, the first compilation hitch, cancel latency and a two-hour soak. Count displayed frame time separately from simulation. [Measurement protocol](verification.md)
* **Release.** A new build must retain previously verified behaviors, explicitly record any changed baseline, and preserve protected assets and saves. Keep untested support out of the release claim. Publish the tested version and scope beside each result.

The first decision is to make the editor and player describe the same work. That investment makes better animation, rendering, gameplay, debugging and AI more valuable at once. It also gives Garden a credible way to compete on creator control rather than trying to win a catalog count.
