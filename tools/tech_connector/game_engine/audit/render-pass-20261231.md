# Rendering, lighting and memory · 31 December 2026

[System audit](engine-pass-20261231.md) · [Measurements](../../../.tech_connector/qualification/garden_audit_20261231/frame-review.json) · [Memory and image comparisons](../../../.tech_connector/qualification/garden_audit_20261231/comparison.json) · [Previous water work](water-interaction.md)

**Keep D3D11 as the Windows reference for now.** Lighting selection can erase a visible light. Scene replacement causes long stalls. The two additional backends produced gameplay images and equal final simulation state for the tested route. They have very different costs. Prioritize scene correctness and frame pacing before turning down resolution or shading.

## A visible lamp can disappear

[Four D3D11 images](../../../.tech_connector/qualification/garden_audit_20261231/index.html#lights) were captured at frame 12 of disposable Third Person manifests, with identical player input and camera. The control contained the authored sun. A non-shadowing red point light at (0, 1.4, 1), range 6, intensity 8 changed **342,031** of 921,600 pixels by more than 5 levels in a color channel. Adding seven equal-range lights at x = 2,000 + 12i, intensity 9, left the near-light frame byte-identical. Adding an eighth remote light made the frame byte-identical to sun alone. The fixtures exercised the native loader directly. They do not prove the editor can author all four cases.

[Local selection](../native/src/tc_gpu_renderer.cpp#L4293) sorts by intensity × range with entity ID for ties. The [fixed arrays](../native/src/tc_gpu_renderer.cpp#L4413) admit eight local lights, four spot shadow matrices and one point shadow cube. A lamp which cannot reach any visible surface can outrank the one lighting the hero. Raising the cap postpones the same bug.

**P1.** Exclude noncontributing lights before ranking. Measure projected influence on visible receivers, stabilize ties across camera motion and show selected and rejected lights plus the reason in the editor. Let projects choose a bounded fallback or tiled light lists. Test an interior, two cameras, a moving headlamp and offscreen shadow casters. In this fixture the eight-remote result should match near-only within 1 level, and adding a ninth visible light should produce a budget diagnostic. Preserve intentional exposure, stylized ramps and pixel-grid profiles.

## Measured gameplay costs

Windows, GeForce RTX 3060 Ti, hardware adapters, full internal scale, dynamic resolution and VSync off. Fresh runs used the existing Release player via hidden native replay. Each Third Person trial ran the 1,550-frame trail, fall and recovery recording. The water trial ran the Current shoreline with its floating prop and no control input. No change to content quality. [Full HD Third Person](../../../.tech_connector/qualification/garden_audit_20261231/hd-d3d11-final.png) · [Full HD water](../../../.tech_connector/qualification/garden_audit_20261231/hd-current-final.png)

| Fresh run | Frames | First render ms | Update + render p95 ms | GPU p95 ms | Host frames over 16.67 ms | Process elapsed s |
|---|---:|---:|---:|---:|---:|---:|
| Third Person 720p D3D11, twice | 1,550 each | 540–593 | 1.42–1.67 | 0.88–0.96 | 0 / 0 | 3.25–3.61 |
| Third Person 720p D3D12, twice | 1,550 each | 929–931 | 4.66–4.67 | 4.76–4.77 | 1 / 1 | 9.20–9.21 |
| Third Person 720p Vulkan, twice | 1,550 each | 526–570 | 1.24–1.28 | 0.77 | 0 / 0 | 3.80 |
| Third Person 1080p D3D11 | 1,550 | 547 | 1.64 | 1.78 | 0 | 3.42 |
| Third Person 1080p D3D12 | 1,550 | 1,005 | 4.99 | 5.14 | 1 | 9.93 |
| Third Person 1080p Vulkan | 1,550 | 506 | 1.37 | 1.47 | 0 | 3.80 |
| Current 720p D3D11 | 5,400 | 1,175 | 4.90 | 3.41 | 1 | 18.60 |
| Current 1080p D3D11, repeat | 10,800 | 1,086 | 5.63 | 5.52 | 0 | 55.42 |

**How to read this.** Rows exclude ticks 0–29 and the final readback from percentiles and misses. Count actual asynchronous GPU query results, skipping unavailable measurements. Host times sum paired [runtime update](../native/src/tc_player.cpp#L1388) and [render wall time](../native/src/tc_player.cpp#L2459) on each frame. Host and GPU times overlap. Logging, waiting, process creation and monitoring extend elapsed time. The clock includes fixed-step simulation run as fast as possible. A 60 Hz display or interactive editor may still miss deadlines. Frame zero is measured inside render, excluding loader time. Recorded peaks can change with driver, background activity and cache warmth.

A [first 1080p water trial](../../../.tech_connector/qualification/garden_audit_20261231/first-current-1080.jsonl.gz) gave host p95 6.23 ms, GPU p95 5.66 ms and three slow host frames near the end, with 12–21 ms in presentation. Another preview probe overlapped the tail. The separate repeat above had no misses. Do not claim permanent hitch elimination. 720p and 1080p match across all nine Third Person runs on the entire final debug snapshot, including tracks and event counts. A preliminary lit 1080p variant was detected by its different entity list, excluded and replaced using the same unmodified template manifest. Per-run frame numbers restart at zero because the [player appends logs](../native/src/tc_player.cpp#L1384). The retained 1080p profiles use the last complete run only.

### The backend costs are workload-dependent

* [D3D12](../native/src/tc_gpu_renderer.cpp#L317) executes the D3D11 stream through D3D11On12. At 720p Third Person its median GPU measurement was 4.10 ms versus 0.74 ms on D3D11. The same 38 geometry, 38 shadow and 24 GPU-skinned draws were submitted at the median. In contrast, the same-binary archived Current test measured median GPU times of 3.01 and 2.73 ms. This warrants isolating character draw, HUD and resource transitions. It does not establish a general slowdown for every game.
* On all three fresh D3D12 runs, frame 15 needed about 22–24 ms of rendering and frame 144 needed 35–44 ms. At 144, present was under 1 ms. At steady state the 1080p present region alone took 3.04 ms median versus 0.04 ms on D3D11. That region includes [release, flush and Present](../native/src/tc_gpu_renderer.cpp#L1055). The [wrapped-buffer path](../native/src/tc_gpu_renderer.cpp#L1229) and deferred device work need separate timestamps. Timing a region cannot attribute all of its cost to the API inside it.
* [Vulkan uses optional DXVK on Windows](../native/src/tc_vulkan_device.h#L14). Its second frame spent 363–405 ms inside the present region on all three runs. Budget first interaction separately from steady state. Capture pipeline creation, queue waits and shader warmup before deciding what to precompile. No Linux, Android, native Vulkan command encoder, independent D3D12 render graph or Metal execution was established.
* D3D12 differed by at most 1/255 in a channel in the final matched captures. Vulkan differed by more than 5 in 4,313 pixels at 720p and 20,475 at 1080p, peak differences 32 and 54 respectively. These are image deltas, not a verdict on perceptual quality. Compare geometry silhouettes, shadow edges, text, transparencies and color transforms separately over motion and on a second driver. [D3D12](../../../.tech_connector/qualification/garden_audit_20261231/hd-d3d12-final.png) · [Vulkan](../../../.tech_connector/qualification/garden_audit_20261231/hd-vulkan-final.png)

## Private memory, working set and GPU residency

| Workload | Private peak MiB | Working set high water MiB | Dedicated GPU peak MiB | Shared GPU peak MiB |
|---|---:|---:|---:|---:|
| Third Person 1080p D3D11 | 647.1 | 470.8 | 176.9 | 42.4 |
| Third Person 1080p D3D12 | 621.2 | 419.4 | 230.7 | 103.3 |
| Third Person 1080p Vulkan | 999.1 | 593.6 | 296.6 | 82.5 |
| Current 1080p D3D11 | 367.4 | 311.2 | 96.6 | 10.7 |
| Current 720p D3D11 | 326.1 | 297.4 | 68.3 | 10.7 |

The monitor sampled Windows GetProcessMemoryInfo and handle count approximately every 180 ms plus polling overhead. Dedicated and shared values come from per-PID GPU Process Memory counters, not the GPU's advertised capacity. Peaks may occur at different times. Never sum the columns. Except for the working set high-water counter this sampling can miss transients. Figures cover the player process, excluding Python, the editor, helper processes, system-wide pressure and driver allocations outside this PID.

In the 55-second Current run private usage was 168.68 MiB at the midpoint and 168.69 MiB near exit. Dedicated was 96.61 MiB at both points. This suggests a plateau in this replay only. Vulkan used about 352 MiB more private memory and 120 MiB more dedicated memory than D3D11 on the same 1080p route. Compare shader caches and staging allocations before changing defaults on low-memory PCs.

## Editor switching and resource lifetime

[24-scene check](../../../.tech_connector/qualification/garden_audit_20261231/viewport.json) · [80-scene repeat](../../../.tech_connector/qualification/garden_audit_20261231/viewport-repeat.json) · [12-tick control](../../../.tech_connector/qualification/garden_audit_20261231/viewport-twelve.json)

The actual shared-memory preview worker alternated two scenes at 720p. The 80-load pass used 10 warmup ticks and six further game-frame reads each. Excluding the first visit per scene, ready acknowledgments took 40 ms and 154 ms median, yet the first image arrived at 644 ms for Current and 835 ms for Third Person. Follow-up reads took 9.36 and 8.70 ms median. Settled samples two seconds after returning to Current moved from 388.4 MiB private at zero-based load 6 to 475.9 at 78, dipping to 412.3 at 54. Handles moved from 465 to 470. Dedicated usage was near 115.5 MiB at both ends. **Investigate retention.** This pattern can include allocator high water, warm caches or a leak. It cannot identify an owner.

With the [editor's 12-tick setting](../../ui/game_engine/live_game_viewport.py#L495), first Third Person images on alternating loads took 976, 913 and 882 ms. Eight subsequent same-scene reloads took 292 ms median. All 11 Third Person first-image hashes matched. The 10-tick run showed a different first hash on the first visit only. Compare at the configured tick count before using a pixel gate. These probes cover the worker and readback. They exclude Qt event delivery, cooking, hierarchy refresh and desktop composition.

[Scene replacement](../native/src/tc_editor_preview.h#L97) resets render state. The [game switch](../native/src/tc_editor_preview.h#L220) loads gameplay state and runs warmup renders. The [renderer](../native/src/tc_gpu_renderer.cpp#L608) traverses asset signatures, joints and morph data periodically. When signatures change it empties whole mesh, texture and skin caches. [Reset](../native/src/tc_gpu_renderer.cpp#L1100) also drops material fields and custom shaders. [Readback](../native/src/tc_gpu_renderer.cpp#L1128) uses staging and a flush. A valid fast path already exists for [some lighting edits](../../ui/game_engine/live_game_viewport.py#L331).

**P1.** Instrument parse, warmup, upload, draw, readback and Qt handoff separately. Cache immutable resources under asset revisions with byte budgets, account for outstanding GPU use before reclaiming and discard only changed dependencies. Keep simulation and temporal history scoped to each scene. Compare 200 A/B switches plus a no-change control after 20 warmups. Require repeatable images, no retained deleted assets and a bounded last-50 window in CPU, GPU and handles. Suggested goals for this host are repeat p95 under 250 ms for an already resident scene and under 16.67 ms for continued reads. Measure cold start separately.

## Rendering architecture and artistic control

| System | Current evidence | Improve next and prove it |
|---|---|---|
| Materials and shaders | [Mask language](../rendering/material_layers.py#L31), editable animated surfaces, overlays, field inputs and [layer draws](../native/src/tc_gpu_renderer.cpp#L862) are real. Current had one visible draw item and six submitted geometry draws at median. | Show cost by layer, texture, mask and pass. Test one, four and eight layers under grazing angles, wetness transitions, distance and partial transparency. Fuse only when order, depth and blend math are preserved. |
| Light transport and sky | [Profiles](../rendering/lighting_profile_service.py#L23) feed a renderer with [screen-space reflection and bounce conditions](../native/src/tc_gpu_renderer.cpp#L753), environment probes and finite shadow slots. | Show effective techniques and what got culled. Test offscreen emitters, disocclusion, probe seams, moving reflective surfaces, changing sky and exposure. No hardware ray/path tracing or offline bake equivalence established. |
| Render graph and backend extensions | [Python schedule](../rendering/render_graph_service.py#L148) computes useful resource ordering, barriers and lifetimes. The inspected [native draw path](../native/src/tc_gpu_renderer.cpp#L775) calls its own passes in a fixed sequence. | Export requested versus executed pass IDs, attachments, formats, samples and timings. Demonstrate one project-defined pass in both viewport and gameplay without editing core. |
| Resolution and post | [Upscaler choice](../rendering/upscaling_service.py#L89) handles missing runtimes. [Temporal history](../native/src/tc_gpu_renderer.cpp#L998) and integer grid policies are visible in source. These runs used full scale. | Require runtime receipts and image comparisons before advertising a vendor upscaler. Test pixel snaps, outlines, motion vectors, camera cuts and output transfer on HDR and SDR. |
| Resource failure | The [draw constants](../native/src/tc_gpu_renderer.cpp#L3844) and [post constants](../native/src/tc_gpu_renderer.cpp#L3965) immediately dereference the mapped pointer without checking the result. This is a source risk. No device loss was injected. | Check mapping and device status, stop submitting the failed frame, retain the last good image and rebuild device-owned state once. Inject map failure, resize during reload and device removal. |
| Environment and character presentation | [Third Person](../../../.tech_connector/qualification/garden_audit_20261231/third-final.png) shows a readable character and camera, a simplified courtyard and repeated hard edges. The completed trail still instructs the user to follow the trail. [Guidance](../authoring/template_hud.py#L66) and [goal text](../authoring/game_template_service.py#L1948) are separate. | Drive objectives and tips from the same state. Review selected cameras, silhouettes, contact shadows, material scale, shadow continuity and goal readability across all templates, including successful and failed endings. |

**Performance gate proposal.** Keep D3D11, D3D11On12 and DXVK distinct. Compare equal content, cameras, warmup, resolution, simulation revision and frame count. Collect update, end-to-end present intervals, asynchronous GPU timings, hitch counts and memory deltas. Require an actual windowed 60 Hz run with pacing and input delivery before claiming interactive 60 fps. Exercise a busy hub, two viewport workers, high-overdraw FX and a large streamed world. Add frame 1, 15 and 144 checkpoints. Test 30-minute steady and repeated travel with allocation owners and residual deltas. The present short runs do not certify that gate.
