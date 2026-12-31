# Garden material authoring

## Starting evidence · 31 December 2026

[Baseline checks](../../../.tech_connector/qualification/garden_surfaces_20261231/baseline.json) exercised 12 editor presets and three character presets through the stock finish adapter. Seven converted. Skin, production skin, cloth, hair and iris could not reach actors through this route. Post effects, unlit and decals need separate handling. This measures the adapter, not every possible importer.

| Stage | Existing evidence | Decision |
| --- | --- | --- |
| [Assets](../assets/material_asset_service.py) | Versioned files, dependency tracking, instances, dotted overrides and permutations. The graph compiler listed operations in comments while emitting constant white. | Keep the asset format. Separate program descriptions from evidence of executable shading. |
| [Procedural graph](../rendering/procedural_shader_service.py) | CPU base color evaluation and a restricted Qt renderer. Unknown nodes could return diagnostic magenta. | Extend this graph, require explicit channel and socket validation and report unsupported rendering. |
| [Editor](../../ui/game_engine/asset_editors/materials.py) | A painted gradient with roughness and coat cues. Environment choice was a label. | Give controls observable results, preserve advanced data and label approximations. |
| [Actor compiler](../runtime/player_actor_records.py) | Existing render records include a mesh, PBR parameters, five sampled textures, three wrinkle maps and character fields. | Preserve older rows and add an optional versioned description for surface structure and lighting. |
| [Player](../native/src/tc_runtime_shaders.h) | GGX, anisotropic finish, environment lighting, local scattering, eyes, hair, thin transparency, global styles and separate volume draws. | Reuse the light path and add per-object controls independent of scene style. Verify compiled pixels and cost. |
| [Interchange](../rendering/material_contract.py) | Provider-specific capture and a portable material with retained graphs. MaterialX, OpenColorIO and USD Python modules unavailable in this runtime. | Preserve the Garden source, describe export loss and keep transfer demonstrable offline. |

## References and boundaries

[OpenPBR](https://github.com/AcademySoftwareFoundation/OpenPBR) informs the separation of base, scattering, fuzz and coat. [MaterialX](https://github.com/AcademySoftwareFoundation/MaterialX) provides a graph exchange reference. [UsdShade](https://openusd.org/release/api/usd_shade_page_front.html) separates material networks from binding. [glTF](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html) and [KHR_materials_sheen](https://github.com/KhronosGroup/glTF/tree/main/extensions/2.0/Khronos/KHR_materials_sheen) describe common transfer parameters. [OSL closures](https://open-shading-language.readthedocs.io/en/latest/intro.html) offer a reference for separating scattering from integration. [Filament](https://google.github.io/filament/main/filament.html) is a real-time shading reference. This work uses original implementations with existing dependencies. No third-party shader code, content packs or runtime SDKs were incorporated.

## What now reaches a frame

Use [Apply to level and Lit view](../../docs/HEADLESS_API.md#link-an-editable-material-to-the-garden-viewport-and-player). [Local gallery](../../../.tech_connector/qualification/garden_surfaces_20261231/index.html) · [Same-camera check](../../../.tech_connector/qualification/garden_surfaces_20261231/stream-matched/stream-check.json) · [Gameplay change](../../../.tech_connector/qualification/garden_surfaces_20261231/gameplay/change.json).

| Capability | Evidence and boundary |
| --- | --- |
| Shared artist controls | [Nine structural families](../rendering/surface_authoring.py), 21 scalar controls, two detail colors and 17 new presets. Cel bands, rim, ink and halftone are independent of the underlying family. UI, graphs, instance overrides and headless calls use one document. Ink operates inside the silhouette. |
| Native material binding | [Assignment](../authoring/material_assignment.py) validates locked actors, verifies the selection, compiles before publication, records one dependency per material and checks the saved fields. The same [scene compiler](../runtime/tc_player_build_service.py) resolves links in Lit view, both Play cache paths and full builds. Revisions include parent materials and bound maps. The player receives numeric records without editable graph dependencies. Unsupported render paths or missing sources must be resolved before deployment. |
| Skin and textiles | [D3D11 shaders](../native/src/tc_runtime_shaders.h) add procedural variation, local scattering, pigment, surface grain, directional highlights, interlaced threads and pile. Static close-up carpet can use instanced geometry with distance fallback. The current ceiling is 16,384 ribbons per draw and 65,536 per frame. Skinned and deforming meshes use analytic pile. Some grazing-angle aliasing remains. Local scattering and artistic values have no measured tissue or spectral calibration. |
| Editor and play | The material asset editor supports direct level assignment, scope-aware refresh and inherited overrides. A Qt offscreen workspace with a minimal viewport shell and the native stream showed denim, copper and instance tint. Frame arrival measured 268 and 231 ms from save return in one repeat. Real gameplay was checked through the native replay player with the Play compiler. The interactive Play button, long user sessions and other GPUs still need qualification. |
| Graph and procedural generation | [Uniform graph evaluation](../assets/material_asset_service.py) rejects ambiguous, incompatible and non-uniform connections during lowering. Stored portable operations remain editable. [UV processing](../rendering/procedural_shader_service.py) offers 54 nodes, 22 graph presets, masked or height-based layering and multichannel baking. The CPU layer combiner is a Python workflow. Portable source generation does not compile a custom pixel shader. |
| Export and recovery | [Bundle import](../authoring/material_bundle_import.py) validates the original source, recipe and regenerated images in the same project. Texture bundles preserve an editable snapshot. External image references are excluded from reimport. The glTF card is a transfer sample. No round trip through a vendor DCC was tested. |
| Automation | Native discovery, saved actor assignment, map export and bundle restore ran through the native editor operation dispatcher. Automated source and frame checks cover supported operations. Prompt understanding and third-party bridge execution were outside this test. |

## Performance and next work

[Raw measurements](../../../.tech_connector/qualification/garden_surfaces_20261231/comparison.json) cover three interleaved 90-frame runs per variant in the Third Person starter at 1280 × 720 on Windows D3D11. The control removes only the eight optional detail records. Existing inline surface parameters are identical. Median of the three per-run median GPU readings, excluding the first 12 frames, was 0.682 ms in the original player, 0.682 ms for the updated player without detail and 0.970 ms with the eight detail records. These are renderer GPU samples, not end-to-end frame times. Remaining uncertainty includes clock scaling, resident applications, large scenes, memory pressure, thermals and driver variation. Recheck at target resolution and with representative production meshes.

Next, validate face closeups and animation with calibrated references, quantify temporal shimmer and GPU memory use, add per-section artist assignments, and evaluate pixel graphs on more backends. Additional gaps include paint tools, arbitrary layered GPU graphs, custom shader compilation and debugging, volumetric and temperature coupling, scene-linear interchange and DCC round trips. The original brief's cinematic, scientific and cross-renderer goals remain open. Existing eye, hair, water, weather and FX features have separate qualification histories. No claim of matching reference renderers follows from this pass.

## Editable layers, procedural motion and field history · 2026-12-31

[Artist and scripting guide](../../docs/HEADLESS_API.md#mix-surfaces-on-a-single-mesh) · [Captured Garden frames and measurements](../../../.tech_connector/qualification/garden_elements_20261231/index.html)

The old graph resolver folds uniform inputs before drawing. It could not compute a different mix per fragment, so assigning several finishes to an actor replaced the previous one. The editor now stores ordered copies and named scalar expressions in the same material document. The base and each child surface keep their own uniform graph and finish. One mesh remains the owner of collision, skinning, transforms and shadow casting. Saving the material changes the linked level on the next compile.

| Path | Responsibility and evidence |
| --- | --- |
| [Layers](../rendering/material_layers.py) | Parse numeric expressions, resolve scoped symbols, share subexpressions, validate the program and compile nested coverage. The preview and UV export use the same mask language. Unsupported expressions and forward operand references fail before use. |
| [Surface curves](../rendering/material_animation.py) | Base, surface and layer parameters support independent rate, offset and looping. Animation uses seconds. Layer tracks travel with the layer. Scalar parameters with identical default values keep different animation slots. |
| [Native layer state](../native/src/tc_material_field.h) | Fixed-step 2D history with input, decay, painted initial state and advection. Runtime tests cover transport direction, cadence, half-life, world restart and malformed programs. Static painted fields need no solver tick. |
| [Native rendering](../native/src/tc_runtime_shaders.h) | The D3D11 player draws lit contributions in order with scalar coverage. This permits combinations of existing lighting responses, including emissive and transparent surfaces. The compositing model uses alpha coverage and does not solve optical transport through thick layers. |
| [Examples](../rendering/material_layer_examples.py) | Eight editable data examples use the same public pipeline. The shoreline computes a moving signed front in UV space, retains dampness and transports residual foam. The seasonal snow example uses slope and requires an upward-facing surface. The nebula is an emissive sheet. |
| [Interchange](../authoring/material_assignment.py) | The source is stored with the generated maps. UV baking samples time zero. The CPU swatch and baked maps do not reconstruct played simulation history. Existing source texture bindings are supported on the base. |

### Limits and follow-up

The procedural surface primitives support authored functions, animated parameters and state. Static maps preserve a UV sample. Field history resets on start or reload. Independent image sets for each layer, a general spatial node canvas, shader debugging and calibrated optical scattering remain open.

### Volumes, geometry and extension points

| Authoring path | Runtime path and verification boundary |
| --- | --- |
| [Volume layers](../runtime/volume_playback.py) | Up to 16 active linear-color transfer functions operate per ray sample. A hidden grid can drive surface layers. The two normalized channels are a selected scalar and temperature. Only one placed grid per world is supported. |
| [Simulation preview](../../ui/game_engine/live_game_viewport.py) | A running experiment can share the newest sample with the native viewer through bounded Windows shared memory. The editor retains the in-flight mapping until acknowledgement. Grid size, source identity and ranges come from the existing bake. A direct native push API is available between ticks. |
| [Wave Surface](../authoring/wave_surfaces.py) | Fixed upright block to reversible indexed surface. Lit preview, Play and CPU sampling share the traveling-wave convention. Game contacts and drawing use the displaced triangles. Choose solid contact or [water interaction](water-interaction.md) with displacement, torque, current, drag and wakes. Breaking waves and pressure-based flow remain outside this model. |
| [Pixel program](../rendering/material_shader.py) | A local Windows editor tool compiles a restricted HLSL function body before saving an active layer. The native player loads shared bytecode and retains mask and motion outputs. It does not expose arbitrary passes, plug-in code or custom compute kernels. |
| [Mask comparison](../rendering/material_mask_gpu.py) | The editor checks device readback against the independent CPU interpreter at a chosen time. D3D11, Vulkan and D3D12 mask execution have physical Windows coverage. Full-scene tests now include D3D11, D3D11On12 and Vulkan through DXVK on one Windows GPU. The device check and renderer are described in the [setup guide](../../docs/HEADLESS_API.md#select-and-qualify-a-windows-gameplay-renderer). Metal, other operating systems and installed release packages require separate qualification. |

See the [editor and API workflow](../../docs/HEADLESS_API.md#connect-materials-to-3d-fields-waves-and-custom-pixel-shaders) for authoring steps and constraints.

## Animated shoreline

The [compiler](../rendering/material_shader.py) emits straight-line math for eligible graphs. Each generated shader shares the existing surface lighting, coverage and blend path. Program constants are uploaded in original row order. Changing a material family requires a new cook. A numerical or animated change within a family can reuse the same program. Unsupported tools and legacy players retain interpreted masks. [Native render evidence and timing method](../../../.tech_connector/qualification/garden_water_20261231/README.md).
