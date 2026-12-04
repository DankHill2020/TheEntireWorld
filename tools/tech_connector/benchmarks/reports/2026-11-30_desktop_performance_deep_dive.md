# Desktop performance deep dive — 2026-11-30

## Scope

This pass measured and improved the user-visible desktop paths that had been
reported as slow: startup, first Garden open, editor/context interaction,
workspace tabs, asset browsing, Play in Editor preparation, first playable
frame visibility, and shutdown. Measurements were made from the local
`C:\depot\tools` checkout; they are directional results for this workstation,
not universal hardware guarantees.

## Measured improvements

- Full real-UI smoke startup in the repository virtual environment improved
  from **2,820 ms** to **1,611 ms** (**42.9% faster**).
- Main-window construction fell from **1,291 ms** cumulative to about
  **421 ms** (**67.4% faster**). The hidden Assets workspace had previously
  imported the broad engine/bridge API graph and scanned assets during startup.
- Fresh Garden construction fell from approximately **574 ms** to **411 ms**
  under the original matched profiler, with subsequent isolated construction
  samples at **251–351 ms** (median **266 ms**).
- Built-in asset registry creation is now an independent copy-on-write clone:
  1,000 calls measured a **15.4 microsecond median** and **16.3 microsecond
  p95** while retaining plugin mutation isolation.
- Deterministic context/index/cache qualification completed **148 tests in
  3.77 seconds**. The slowest representative current-file prompt route was
  **270 ms**; most measured routes were **20–160 ms**.

## Changes

- The Assets workspace is now truly on demand. A lightweight placeholder paints
  first; the browser hydrates on first activation and inventory refresh runs in
  the thread pool. Closing during an in-flight refresh no longer emits against
  deleted Qt signal objects.
- The broad mobile/runtime command surface is lazy. Merely assigning the active
  desktop window no longer imports engine execution, bridge, and reasoning
  modules during startup.
- Garden no longer rescans platform toolchains while constructing hidden build
  UI. Toolchains refresh when Build & Deploy is opened.
- Built-in asset descriptors and extension indexes are cloned copy-on-write
  instead of re-registering hundreds of immutable descriptors for every editor.
- Dirty Play in Editor requests build a runtime-only document rather than a
  full archival DCC/restoration snapshot on the GUI thread.
- Clean and dirty PIE manifests have separate caches. The same unsaved editor
  revision reuses its verified runtime snapshot; a changed revision recompiles.
- PIE now measures the first actual frame, not just `Popen` return time. The UI
  reports request-to-first-frame latency and records it against a 1,500 ms
  interaction budget.
- Cursor/status and prompt-context work is coalesced. Syntax diagnostics and
  first-use structure parsing remain off the Qt event thread.
- Closing hides the window first, records visible-close latency, and runs every
  optional integration cleanup under one bounded daemon coordinator. A stuck
  bridge or model server can no longer retain the Python process after the last
  window closes.
- Recent p50, p95, maximum, budget, and violation counts are available from the
  UI Diagnostic Report and public `tech_connector.api.ui_performance_health()`.
- New declarations now receive a complete small-code first-pass budget instead
  of the micro-edit lane. A focused repair ladder no longer invokes the same
  local model twice without a model or strategy change.
- Local inference diagnostics now separate first-token wait, prompt ingestion,
  generation, throughput, rejection, timeout, and skipped deterministic stages
  by model and stage. They are available in the UI Diagnostic Report and public
  `tech_connector.api.local_model_performance_health()`.
- Every completed PIE session now writes a bounded real-hardware history beside
  its native profile. It records request-to-first-frame and warm-frame CPU, GPU,
  physics, and graph percentiles without blocking the editor thread.

## Validation

- Final combined performance, runtime, context, startup, Assets, Garden,
  local-model orchestration, and PIE-history regression run:
  **298 passed, 1 skipped in 17.26 s**.
- Focused local-model orchestration, exact current-file prompts, and PIE history
  follow-up: **191 passed in 6.40 s**.
- Full real-UI smoke launch: passed, exit code 0.
- Core performance/runtime/context regression set: **206 passed in 5.22 s**.
- Rendering, Garden, template visual, dependency runtime, and detach set:
  **43 passed in 4.69 s**.
- Startup, mobile command, project library, shutdown, and performance set:
  **30 passed, 1 skipped in 2.38 s**.
- Asset editor/Garden interaction follow-up: **38 passed in 8.78 s**.
- Syntax compilation and whitespace validation passed for the edited files.

## Remaining evidence and follow-up

- Local-model generation remains the dominant multi-minute code-edit cost.
  Deterministic routing is subsecond; model output and repeated repair calls are
  the slow portion. Provider/model qualification should be reported separately
  from UI latency.
- Native player first-frame measurements now exist, but broad real GPU/hardware
  samples still need to be collected through normal play sessions before setting
  hardware-tier budgets.
- A broad in-progress asset suite exposed stale exact catalog-count assertions
  (tests expect 265/16 while the working catalog has 267/17) and one stricter
  FACS ingestion compatibility failure. These are pre-existing catalog/schema
  consistency items, not performance regressions, and were not hidden or
  rewritten during this pass.

## Local inference and native hardware follow-up

The local server was started and measured on this workstation's NVIDIA GeForce
RTX 3060 Ti (8 GB). Each model produced 96 tokens with a 4,096-token context:

- `qwen3.5:4b`: 73.33 tokens/s cold and 73.78 tokens/s warm. Wall time fell
  from 8.016 s (6.535 s load) to 1.890 s (0.480 s load).
- `qwen2.5-coder:7b`: 67.40 tokens/s cold and 67.94 tokens/s warm. Wall time
  fell from 8.703 s (7.160 s load) to 1.688 s (0.248 s load).

The evidence supports keeping one code model resident: cold swaps cost roughly
6-7 seconds while resident generation is fast. It also supports eliminating
same-model duplicate repair calls rather than reducing validation.

A bounded native D3D11 player run captured 180 frames; 15 warm-up frames were
discarded. On the remaining 165 frames, engine CPU p95 was 0.094 ms, GPU p95
was 2.336 ms, graph p95 was 0.057 ms, and physics p95 was 0.034 ms. Presented
frame interval p50/p95 was 16.655/16.874 ms with VSync enabled. This is a valid
single-host baseline but a light scene (7 entities, 4 draw calls), not a
catalog-wide or stress-scene qualification.
