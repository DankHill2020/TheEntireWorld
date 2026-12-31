# Verification record and performance plan

## Foundation rerun

[Implementation record](foundation.md) · [Case list and numerical readbacks](foundation-evidence.json)

The revised 59-module run passed 494 cases with one warning and no skips. It includes D3D11 compute and a simulated provider handoff. Packaged display output remains a separate test. The original run and its evidence follow.

## What the original audit measured

| Evidence level | Result | Boundary |
| --- | --- | --- |
| Audit pass | **136 passed, 1 failed** before stop, 1 warning reported. [Case list and selected modules](offline-cases.json) | Project Python, Qt offscreen and an offline guard blocking model calls, external requests and live host launches. The saved list includes modules scheduled after the stop. They have no new result. No tests were edited. |
| Single diagnostic | GPU provider available. Zero initial particles when the fixture attempts to retag them. GPU selected and residency true in compile metadata. After one simulation step, backend still GPU, residency false. [Receipt](fx-observation.json) | No workload count, timing or independent visual readback proves GPU accuracy. Empty at setup does not exclude spawning later. |
| Prior saved-project exercise | 34 reopened entities, no world differences. Course, combat and respawn replays completed over 516, 242 and 900 frames respectively. [Prior evidence](../../../.tech_connector/qualification/garden_playable_20261228/workbench_verification.json) | Offscreen window observed the Play request. The optimized native player replay ran separately. No physical input, graphics parity or production verdict. |
| Prior prompt path | Template preview, project creation and confirmed asset duplication reached engine tools. Original level hash stayed unchanged. [Original and copy](../../../.tech_connector/qualification/garden_playable_20261228/prompt_followup.json) | Same 516-frame objective replay. The multi-file create operation still returned unverified. Deterministic routing gives no model-comprehension score. |
| Prior performance observations | Offscreen character load UI portion about 400–462 ms before and 47–92 ms after, plus 56–101 ms worker time. Software draw sample 729 to 216 ms. [Prior report](../../../.tech_connector/qualification/garden_playable_20261228/garden_audit.md) | Individual observations. These would still be slow for continuous motion. No present-time percentile or GPU speed can be inferred. |

The prior 635-test count is historical, potentially overlapping, and excluded from this run. The fresh group exercised actual asset and document operations as well as Python evaluators, metadata, source assertions and test doubles. For example, [the character shader tests](../../tests/test_character_rendering_shader.py) do not prove a high-quality skin render. The [sequence test](../../tests/test_level_sequence_render_service.py#L36) replaces the executable and rendering subprocess. A passed test counts only for its oracle.

### The first failure and recommendations at the time of the audit

[The failing FX test](../../tests/test_fx_workflow_service.py#L92) creates a realtime effect, loops over initially absent particles, requests GPU compute and asserts CPU selection. The compiler [consults registered availability](../runtime/tc_simulation_ir_service.py#L408). [Runtime execution](../runtime/tc_simulation_ir_service.py#L448) can choose a different execution path and update residency. The fixture conflates environment availability, domain eligibility, actual execution and data location. We reproduced the contradictory assumptions, not a proven GPU physics fault.

1. Reproduce the current result first. Specify an unavailable provider in a controlled unit environment and require CPU execution plus the correct fallback diagnostic. Test an available provider with an unsupported workload separately.
2. In a real-provider integration case, seed known nonempty input and assert counts before the phase change. Compare particle positions, velocities, finite values, emitted events and final buffer authority against an independent small CPU reference. Require measured kernel dispatch or label the run unproven.
3. Verify switching provider, losing device, and resuming a checkpoint. Recheck resident and readback paths separately. Never change the grader to accept either backend without a reason.
4. After review and correction, rerun that case before the stopped group, then the untouched broader offline suite. Keep paid and local model tests paused. A failure in a blind development campaign stops its batch until resolved.

## Proposed performance contract

Numbers below are initial engineering targets for review. Capture baselines before adopting release thresholds. Compare like hardware, scene, quality, input seed, operating mode and power profile. Do not raise FPS by silently changing visual or simulation requirements.

| Representative class | Fixed workload | Initial gate |
| --- | --- | --- |
| Low desktop, integrated GPU and 8–16 GB shared memory | 720p compatibility profile, controller and 2D plus small 3D route | 30 fps budget, p95 frame interval at most 33.3 ms. No unsupported material without a declared substitute. |
| Reference Windows, RTX 3060 Ti 8 GB and 32 GB system memory | 1080p Third Person replay plus signed-off stylized scene, editor and packaged separately | 60 fps budget, p95 at most 16.7 ms, p99 at most 25 ms. No unexpected shader compilation during warm traversal. |
| Upper tier, 16 GB or more dedicated graphics memory | 1440p with high shadow, hair and FX settings. Report optional 4K separately | 60 fps p95 at 1440p, compare output with quality reference and isolate per-pass costs. |
| Shared workstation | Repeat reference workloads while a representative artist-owned DCC project stays open. Also record an idle-machine control. | Respect OS-reported headroom. No forced app closures, OOM, deadlocks or automatic removal of author-locked settings. Record p95 and peak deltas. |
| Mobile, handheld, browser and XR | Cold install, input, variable refresh, thermal, background and reconnect tests per exact device | Initial sustainable mobile budget 33.3 ms, handheld and browser by selected profile. XR must meet the actual headset refresh budget including compositor timing. Record dropped frames and throttling. |

### Measurement protocol

- **Reproduction.** Record source, asset and executable hashes, scene, seed, action trace, profile, actual backend, OS, driver, display, power, RAM, VRAM and co-running apps. Vary one factor. Distinguish real, synthetic, mocked, headless and missing results. No per-machine grading exceptions.
- **Cold and warm.** Use a new isolated cache namespace for cold tests. Keep the user's caches. Take at least five cold launches and twenty warm launches per approved desktop profile. Report samples and median, gated p95 only on sufficiently repeated runs. For frames use three 10-minute traversals after warm-up. Keep hitch frames and failures.
- **Attribution.** Time project opening, queries, imports, dependency scanning, conversion, serialization, shader compilation, pipeline creation, upload, first present and first accepted player input. Tag CPU, render thread, GPU queries, queues, stalls, audio callback, physics, animation and UI separately. Never sum overlapping spans. Retain traces that link click, frame, asset and operation. Use [Unreal Insights](https://dev.epicgames.com/documentation/unreal-engine/unreal-insights-in-unreal-engine) as an inspectability reference.
- **Editor gate.** Target selection and transform feedback p95 under 100 ms in the reference project, visible progress within 250 ms, no unexplained main-thread stall over 250 ms and cancel acknowledgement under one second. Warm unchanged starter to controllable play p95 under 3 s, cold median under 10 s as proposed targets. Record timeouts separately. Do not cancel a valid operation solely for exceeding a target.
- **Build gate.** No-change cook rewrites zero unaffected payloads. One leaf edit touches only its dependent closure. Compare clean vs incremental content hashes with timestamps, signatures and randomized identifiers accounted for. Report bytes read, disk amplification, cache hit rate and first usable frame. Enforce cache quotas with pinned, reusable and temporary ownership.
- **Memory and stability.** Record allocations, GPU residency, transient peaks, jobs, threads, handles, audio voices, decoded frames, database locks, Python GC and Qt objects by owner. Cycle open, edit, Play, Stop, undo, close 50 times. Compare steady-state live resources after GPU retirement and normal collection. Investigate any growing owner count or over 2% unexplained increase after warm-up. Confirm with a two-hour soak then an overnight run for release candidates. A stable working set alone cannot clear a leak.
- **Regression rule.** Protect every previously accepted case and golden reference. A new correctness, accessibility, dependency or fidelity failure blocks the affected release claim. Investigate sustained paired p95 regression over 5% outside baseline noise, memory regressions and any new visible hitch. Store independent reference images separately from outputs. Updating a baseline requires a reviewed reason, before/after artifacts and a rerun.

### Verification pyramid

For each advertised capability record **technical**, **workflow** and **extensibility** verdicts separately as Pass, Fail, Blocked or Unrun. Keep scope and evidence attached, and do not compute an average that masks a failure. Start with schema and component tests, then real command plus independent readback, then editor and native player, device, accessibility and human review. Repeat with unsupported operations and interruptions. Include reference and protected-state checks before and after each mutation. Do not use authored expected values as model input.

A release record must contain the exact build, target/device, actual chosen providers, input trace, changed and protected objects, observed outputs, errors, recoveries, metrics, evidence locations and reviewer where required. If a GPU counter, assistive device, live host or console is unavailable mark the result Blocked. Revoke stale evidence when a relevant dependency, profile or implementation changes. [Project-by-project gates](project-validation.md) · [Existing performance telemetry](../runtime/pie_performance_history_service.py#L39) · [Profiling checks](../integration/production_profiling_qualification_service.py#L106)
