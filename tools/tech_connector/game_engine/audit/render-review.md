# Garden rendering, lighting and effects

## Implemented lighting and display controls

Open **View → Lighting and Look** in Garden. Choose the lighting environment
and adjust the sun and sky. Select a look and expand **Tune look** to edit its
shading, fill light, contact shading, tone curve, bloom, contrast, saturation,
vignette, texture sampling, backdrop and palette. **Reset tuning** restores the
selected preset. **Revert look** restores the level look loaded into the panel.
Use **Save All** to keep an edit and **Play in Editor** to check the final image.

| Look | Intended use | Display path |
| --- | --- | --- |
| Garden Classic | Existing scenes and comparison | Restores the pre-preset settings |
| Filmic | Bright materials, readable surface contacts | Softer highlight response and optional screen-space contact shading |
| Graphic Toon | Art-directed bands and rims | Stepped directional light and adjustable band count |
| 8-bit Pixel | Chunky silhouettes and color ramps | 320 × 180, 32-color lookup, ordered dither, integer scaling |
| 16-bit Pixel | Finer pixel detail | 426 × 240, 256 RGB 3:3:2 combinations, integer scaling |

**New projects** can select a pixel style in the game template picker.
These starters use small indexed tile textures. Switching the look on an
existing project preserves its textures and gameplay. Choose the scene sky
in the backdrop control to turn off the stepped mountains independently.
[Python authoring controls](../../docs/HEADLESS_API.md#garden-level-lighting-and-display-looks)

**Live preview on Windows.** In **View → Viewport Shading**, choose **Lit**
and enable **Use Play Renderer in Lit View**. A **Live · D3D11** badge
indicates that the native player is drawing. The level stays editable while
the renderer starts. Perspective camera changes stream to a single hidden
player through a shared 1280 × 720 frame. Selection and transform controls
stay in Garden. Unsaved lighting changes update the active renderer without
reloading the meshes. Use **Reload Live Viewport** for external asset edits.

The authored view leaves game scripts and physics stopped. Wireframe,
orthographic, DCC, hidden-object and component editing views and active
object drags use the editor renderer. Lighting can differ in that mode.
When preview is unsupported the badge explains the fallback. Check motion,
gameplay, HUD and platform settings separately in Play in Editor.

**Rendering cost.** Native Windows CMake builds compile HLSL into an embedded
header at build time. A Windows cross-build retains runtime compilation.
The player skips motion and history buffers on non-temporal views, and
does palette conversion during display. The 32-color lookup occupies 128 KiB
when requested. The opt-in native renderer test exercises real shader output
on a hidden target with `tc_gpu_renderer_tests --render-check <empty-directory>`.
It checks pixel blocks, bounded palette size, dither response, temporal
transitions, restoration of the original frame and full-resolution UI.

### Light an outdoor scene

Open **View → Lighting and Look**. Use **Weather** for clear skies, mist,
rain or snow. **Tune look** adjusts strength, crosswind and distance fog.
Wet surfaces keeps the rain sheen after switching back to clear weather.
The weather volume follows the camera, uses scene depth and advances on
simulation time. It uses one additional draw for active rain or snow. Mist
uses the surface and sky shaders. A zero strength setting matches clear skies.

In **Sky and sunlight**, pick a preset or select an hour and press **Set light**
to change the sun and sky colors together. This is a one-time edit. Cloud
movement, exposure, the weather and level materials are retained. Use the
sun controls for a custom direction and brightness after sampling an hour.

For a photographic background, assign a 2:1 equirectangular PNG or JPEG
under **Sky texture**. **Tune look → Panorama** can show it or use it for
lighting only, leaving the procedural sky visible. Rotation applies to the
panorama and its reflections. Authored local reflection probes retain their
orientation. The layered pixel backdrop takes precedence over the panorama.

Filmic enables the sky lighting model and slight aerial perspective.
Use **Fill light** for shaded surfaces, **Reflections** for specular response
and **Environment light** for panorama brightness. Materials use the authored
roughness, metallic and tangent-space normal maps. A shared source texture can
supply both color and linear data without sharing the wrong color conversion.

### Moving reflections and indirect light

Under **Tune look**, select **Moving reflections → Reflect visible objects**
on a glossy or wet floor and **Bounced light → Sample visible surfaces** on
a diffuse surface. These independent effects use the current opaque frame,
including animated objects, changes to local lights, shadows and materials.
Screen-space bounce replaces the approximate object-color sources. The
renderer releases its extra targets when both options are off. Pixel grids,
toon, unlit and scenes with indirect lighting disabled bypass this pass.

**Limits.** A reflected object can disappear at the screen edge. There the
renderer fades back to the sky or local probe. Screen-space bounce can miss
hidden sources and leak between nearby surfaces. Neither effect traces
rays through the full scene. Transparent geometry, weather and UI are
drawn afterwards.

### Covered areas and lasting snow

Select **Roof shelter → Use overhead geometry** to keep precipitation and
surface wetness off sheltered floors. Garden caches an 80-metre overhead
depth map and updates it as geometry or the snapped camera region changes.
The map fades to open air at its edges. It excludes skinned meshes and
transparent surfaces. Fog still applies indoors. Strong wind and openings
smaller than the map texels can leave inaccurate boundaries.

**Starting snow** sets the saved initial coverage. Set **Snow buildup** to
the number of seconds to reach full coverage at maximum snowfall. At half
strength it takes twice as long. Zero keeps the instant weather response.
The accumulation amount follows simulation time and remains after the snow
stops until a restart. Coverage is applied to exposed, upward-facing standard
materials. The engine stores one level-wide amount, so moving a roof can
reveal already accumulated snow. There is no save-game snow history,
melting or local footprint simulation.

New templates use the refreshed scenery and material library. Existing
saved levels retain their geometry. Blank intentionally stays minimal and
AR leaves space for camera imagery.

### Check a lighting edit with the game camera

On Windows, open a saved level and choose **View → Preview Game Camera**
or **Preview game camera** in **Lighting and Look**. Garden renders a
1280 × 720 game view with the HUD hidden. A separate copy runs 12 ticks
at 60 Hz and then holds the pose. Unsaved lighting edits carry through.
With the live renderer turned off, use **Refresh** for a one-shot native
capture. **Back to editing** restores the authoring camera.
Use **Play in Editor** to judge motion, gameplay and UI.

## Earlier audit baseline

Start with one existing Third Person level, one camera replay and seven editable looks. Make the same authored choices drive the editor, Play in Editor and the packaged player. Spend the first engineering effort on whether a material, effect or lighting change reaches the screen. That work benefits every platform, including low-power targets.

[Capability matrix](render.tsv) covers 30 rendering, 15 lighting and 20 FX capabilities. Each row names the access path, extensibility, source locations, limitations, dependencies and a proposed acceptance check. Paths are relative to the Tech Connector source directory. The findings concern the native route and its authoring tools. “Missing” means no active implementation was identified on the inspected route. “Functional” is scoped to the named path. The comparison column gives design benchmarks. No side-by-side GPU test, style render, artist evaluation or paid model run is claimed here.

## What an artist would encounter

An artist can choose from ten styles in the [template picker](../../ui/game_engine/game_template_dialog.py#L171). The [presentation profile](../authoring/presentation_profile_service.py#L63) already describes geometry, materials, lighting, animation, effects, UI, camera and post. Keep this asset. [Template creation](../authoring/game_template_service.py#L1025) records a presentation plan as metadata, then constructs the player world using a parallel set of decisions. [Five styles share one toon lighting branch](../authoring/game_template_service.py#L1344). They may differ in other respects, but the lighting branch alone cannot produce distinctive painted brushwork, retro geometry or character-specific linework.

A project can also request more than this renderer provides. The [higher profiles](../authoring/presentation_profile_service.py#L198) suggest 512 or 1,024 dynamic lights. The [native light arrays](../native/src/tc_gpu_renderer.cpp#L2320) have eight local slots, four spot shadow matrices and one shadowed point-light setup. The [compile plan](../authoring/presentation_profile_service.py#L289) already acknowledges some unavailable features. Carry those warnings through export and show the effective values next to each control.

| Artist action | Working route | Where confidence ends |
| --- | --- | --- |
| Adjust a sky | [Garden world settings](../../ui/game_engine/engine_workspace.py#L217) resolve sky, sun, haze and cloud controls. [Player records](../runtime/tc_player_build_service.py#L354) carry parameters into [native settings](../native/src/tc_runtime_core.cpp#L2761). | Two renderers can interpret the same values differently. Compare the same camera, time and exposure. |
| Edit a material graph | [Material instances](../assets/material_asset_service.py#L126) preserve overrides. Qt [lowers supported procedural nodes](../../ui/dcc_viewer/gpu_viewport.py#L2500). | The [generated material function](../assets/material_asset_service.py#L649) prints opcode names in comments around default surface data. The [portable procedural compiler](../rendering/procedural_shader_service.py#L158) explicitly requires another translation stage. Test the pixels influenced by each connection. |
| Create glass or smoke | The [native shader](../native/src/tc_gpu_renderer.cpp#L232) has eye and skin-specific response. | The [transparent draw predicate](../native/src/tc_gpu_renderer.cpp#L703) checks cornea names. Ordinary translucent effects need a general material domain, depth policy, ordering and an explicit low-cost alternative. |
| Change lighting and grading | Physical, stylized, toon and unlit branches exist. Color controls, bloom and a vignette affect the player. | [Display mapping](../native/src/tc_gpu_renderer.cpp#L310) shares a fixed ACES-like curve. [Dynamic bounce](../native/src/tc_gpu_renderer.cpp#L2286) ranks a few colored proxies. It lacks visibility between source and receiver. |
| Change image reconstruction | [Profiles](../rendering/upscaling_service.py#L64) list native, temporal and optional vendor-specific choices. | The inspected [native selector](../native/src/tc_gpu_renderer.cpp#L620) enables temporal for a non-native selection. Expose actual dispatch and fallback. An SDK name in a menu cannot substantiate GPU execution. |
| Author a pickup effect | Emitter stacks, presets, [debug capture](../runtime/tc_fx_debugger_service.py#L205) and [data channels](../runtime/tc_fx_data_channel_service.py#L186) exist. | The [starter event branch](../native/src/tc_runtime_core.cpp#L8149) creates six temporary default-material cubes. An event counter alone would miss the artist's complaint. |
| Change the game's identity | The profile includes UI and animation settings. | [Native text](../native/src/tc_gpu_renderer.cpp#L1036) creates a Windows GDI font using Segoe UI. Plan licensed project fonts, portable text shaping, accessible sizing, event sounds and transition timing as parts of the look. |

## What to borrow from other engines

- **Unreal.** Reusable parameterized material variants, camera and volume overrides, and an inspectable light transport method are useful benchmarks. Give artists control of the response curve, color and silhouette as well as those parameter values. [Instanced materials](https://dev.epicgames.com/documentation/unreal-engine/instanced-materials-in-unreal-engine), [post processing](https://dev.epicgames.com/documentation/en-us/unreal-engine/post-process-effects-in-unreal-engine) and [Lumen tracing](https://dev.epicgames.com/documentation/en-us/unreal-engine/lumen-technical-details-in-unreal-engine).
- **Unity and Godot.** Unity URP offers defined places to insert a full-screen effect. Godot exposes shader functions for controlling stages such as lighting. Garden could expose typed pass inputs and a safe shader extension surface while preserving a usable built-in path. [Unity Full Screen Pass](https://docs.unity3d.com/6000.0/Documentation/Manual/urp/renderer-features/renderer-feature-full-screen-pass.html) and [Godot shaders](https://docs.godotengine.org/en/stable/tutorials/shaders/introduction_to_shaders.html).
- **Niagara.** Connect game events to effects through typed channels and let an artist inspect which system consumed the event, with per-emitter cost and particle state. Garden already has a useful starting point in F09 and F19. [Niagara data channels](https://dev.epicgames.com/documentation/en-us/unreal-engine/niagara-data-channels-overview) and [debugging and optimization](https://dev.epicgames.com/documentation/en-us/unreal-engine/debugging-and-optimization-in-niagara-effects-for-unreal-engine).
- **Unity VFX Graph.** Validate GPU simulation through a nonempty workload that reaches the actual output renderer. Log copies, residency and rendered counts separately. [Unity Visual Effect Graph](https://docs.unity3d.com/6000.0/Documentation/Manual/VFXGraph.html).
- **Houdini.** Judge fire by simulated fields, optical response, cache reproducibility and iteration. For liquid, test particle and velocity-grid interaction. The local [electrostatic PIC code](../runtime/tc_simulation_gpu_pic_service.py#L1) has a distinct purpose. A liquid preset name cannot prove a FLIP pressure solve. [Sparse Pyro](https://www.sidefx.com/docs/houdini/nodes/dop/pyrosolver_sparse.html) and [FLIP Solver](https://www.sidefx.com/docs/houdini/nodes/dop/flipsolver.html).
- **Dense scenes.** Epic's virtual geometry and virtual shadows solve specific scaling problems. In Garden, first measure conventional mesh LOD, [generated HLOD](../runtime/_player_hlod.py#L24), instancing and shadow caching. Consider paged systems only where measured scene costs justify them. [Nanite](https://dev.epicgames.com/documentation/en-us/unreal-engine/nanite-virtualized-geometry-in-unreal-engine) and [Virtual Shadow Maps](https://dev.epicgames.com/documentation/en-us/unreal-engine/virtual-shadow-maps-in-unreal-engine).

## Seven looks on one level

These are proposed art tests, not shipped presets. Keep the Ridgeline course, collision, gameplay animation timings, pickup IDs, AI and input replay fixed. Give each look a surface treatment, a lighting and edge policy, a camera/display treatment and an effect and HUD language. Change presentation geometry using alternate render meshes bound to the same gameplay IDs. For each look, preserve at least one identifying feature on the lowest target.

| Treatment | Art direction | Minimum device version | Distinct check |
| --- | --- | --- | --- |
| Realistic | Calibrated roughness, grounded contact shadows, soft sky fill, restrained bloom, motivated light and quiet HUD. | Baked ambient response, one sun, local environment capture. | Shadowed interiors stay darker than the sunlit course. A polished metal marker and matte painted wood remain distinguishable. |
| Painterly | Object-aligned brush masks, colored shadows, broken edges, simplified specular response and loose painted dust. | Bake strokes into albedo and use a two-color diffuse ramp. | Track strokes across a moving prop. Brush placement stays attached to the surface through a camera orbit. |
| Cartoon | Broad silhouettes, saturated warm/cool ramps, rounded highlights, variable ink weight, squash on visual bones and star-shaped impacts. | Two bands, painted highlights and selective hull outlines. | An obstacle outline stays readable at distance. Character squash leaves the collision capsule and jump trajectory unchanged. |
| Anime | Face-specific shadow masks, directional hair glints, thin selective lines, stepped visual animation and held impact frames. | Baked face masks, highlight cards and sampled pose timing. | Orbit the sun. The face shadow follows its authored mask while the blink, foot contact and hit time stay synchronized. |
| Retro 3D | Low-poly render meshes, nearest texture sampling, optional affine texture distortion, distance fog, limited color precision and bitmap typography. | Small textures, static fog ramp and coarse geometry. | Pan past the ramp. Distortion can be disabled separately from low-poly silhouettes and fog. |
| Pixel art | Authored sprites or angle cards, integer scaling, snapped camera and palette-indexed flashes. Separate UI scaling from the scene grid. | Fixed internal resolution and a palette atlas. | A one-pixel line remains crisp through a slow pan and two window sizes. Keep all five objectives visible and interactable. |
| Experimental | Draw material IDs as contour bands, feed velocity into short afterimages, and layer graphic masking over the environment while preserving HUD legibility. | Bake contour masks and substitute a low-count echo trail for temporal feedback. | A camera cut clears history. The effect stays out of text and supports a reduced-motion mode. |

## Implementation order and release evidence

1. **Make the current route inspectable.** Preserve the existing profiles and record the source of every visible setting. Resolve project defaults, scene overrides, actor or material bindings and applicable camera or volume overrides by property scope. Device capabilities apply separately. A target can select an approved approximation or report an unsupported feature. It must never write its reduced settings back to the authored look. Show a side-by-side view, reset, undo and a readout of the pass or shader consuming each value.
2. **Close the gaps users can see.** Implement typed expression generation and visible compiler errors for a small complete material vocabulary. Keep an explicitly identified last-good rendering if a new shader fails. Resolve the level's event to an actual effect asset, dispatch its emitters, and record the draw output. Require the pickup, hit and landing to use three different authored effects. Add general blend modes and depth handling so a transparent sprite can actually be seen.
3. **Share the frame.** Keep the existing editor's fast inspection mode and add a clearly identified player-rendered preview using the same compiled resources and camera. Wire the [render graph](../rendering/render_graph_service.py#L148) to executable passes. Support a small set of optional stages before transparency, before tone mapping, after tone mapping and before HUD composition. Show GPU timings, reads, writes, fallback and bypass. Reject a pass that tries to consume unavailable depth, stale history or a cyclic target.
4. **Make style editable at several levels.** Offer visual controls for shadow ramps, outlines, palette, strokes, exposure, visual animation cadence and typography before exposing shader code. Allow material functions, custom passes and simulation modules with declared resources and fallbacks for specialists. Reuse one set of profile operations for hand edits, headless automation and prompt tools. A prompt change should preview a property diff and preserve unrelated overrides.
5. **Scale after measuring.** Add instance submission and residency telemetry before denser geometry. Add clustered lights before a deferred backend. Establish baked or probe lighting plus ordinary shadows for low-power devices before optional traced modes. For heavy simulation, support independently reviewed baked flipbooks, meshes and caches. A cache is a useful delivery format when the alternative cannot run on a target.
6. **Prove each target.** Use existing [native capture flags](../native/src/tc_player.cpp#L472) against fixed replay frames. Collect at least three matched camera views per look in the player preview and installed build plus a motion clip, for a minimum of 42 stills per target. Record the asset graph hash, actual renderer, fallback decisions, pixel comparisons, event trace, peak memory and p50/p95 frame times. Check the same-look match across outputs separately from differences between looks. The latter needs artist review. Require no unexpected fallback, identical gameplay outcomes, intact undo/save/reopen and a verified recovery after an invalid shader change. A headless event replay cannot certify a visual result.

## An observed FX regression

The scoped offline pass reported success for emitter interaction, data channels and debugger tests, then stopped at [the fallback assertion](../../tests/test_fx_workflow_service.py#L101). The test sets phases on the current particle list and assumes the GPU backend is unavailable. [The recorded probe](fx-observation.json) found zero particles when the loop ran and a registered provider reporting support. Compilation selected GPU compute and reported residency. After one step it still selected GPU compute and reported no residency. This observation proves neither valid GPU simulation nor a production fallback defect.

Make the unavailable-provider test explicit and isolated. Add the complementary available-provider case, spawn real particles before mutating them, and assert a nonempty fixture and an actual dispatch count. Compare a small deterministic CPU and device run using documented numeric tolerances. Report requested backend, selected backend, dispatched work, authoritative buffer location and final rendered count separately. Do not weaken the fallback assertion or infer GPU speed from a provider flag.
