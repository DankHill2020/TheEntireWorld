# Garden engine audit · 31 December 2026

[Interactive results](../../../.tech_connector/qualification/garden_audit_20261231/index.html) · [Player and memory](render-pass-20261231.md) · [Gameplay and shipping](runtime-pass-20261231.md) · [Editor and assets](studio-pass-20261231.md) · [World](world-pass-20261231.md) · [Simulation](simulation-pass-20261231.md)

**Release decision — hold general release.** The highest-risk findings involve silent loss of edits, different behavior after export and inability to overwrite a save after a normal gameplay action. Fix these before exposing a project to collaborative editing or promising a reliable build. The tested shoreline has ample steady-state headroom on this PC. The next performance work should address latency, memory ownership and how the editor decides a session has passed.

## What changed since the earlier review

* Save All and compile handling have improved. The remaining [undo and draft failures](studio-pass-20261231.md) involve two independent writers. A single-session save test misses them.
* [Nine native CTest suites](../../../.tech_connector/qualification/garden_audit_20261231/ctest.log) passed. The [current catalog](../../../.tech_connector/qualification/garden_audit_20261231/catalog-summary.json) passed **17 of 20** generated starter projects. Both desktop XR substitutes are included. The [earlier catalog](../../../.tech_connector/qualification/garden_loops_20261229/) used a different player. Keep it as historical evidence.
* [Actual player runs](runtime-pass-20261231.md) gave five rewards over five idle frames for both a disabled action and an interaction-only action. A save before picking up an item succeeded, overwriting it after collection failed, and saving into a new slot worked. The original slot survived. These failures occur with deterministic input, without any model.
* Terrain editing, navigation and high-speed contacts have concrete counterexamples. Physics queries, agents, visible geometry and saved editor state must use the same world revision. [World probes](world-pass-20261231.md) · [Simulation probes](simulation-pass-20261231.md)
* Three backend paths now render on the Windows test system. All nine retained Third Person debug snapshots matched, even at different resolutions. Their costs differ substantially. A visible local light disappeared entirely when eight distant lights were added. [Evidence and limitations](render-pass-20261231.md)

## Cross-system register

The 17 domains map to the 246 rows of the [earlier register](capabilities.csv). Counts define scope, not passes. The linked chapters separately identify direct observations, historical evidence, source risks and proposed checks. P0 blocks relying on the affected workflow. P1 affects quality, scale or wider deployment. A domain carries its most urgent finding.

| Domain | Priority | Current technical or workflow limit | Next engineering test or change |
|---|---|---|---|
| [Gameplay · 12](runtime-pass-20261231.md) | P0 | Interaction-only and disabled actions ran on every tick. A pickup blocked overwriting a save. | Compile validated events and guards once. Test save, collect, overwrite, reload and equip. |
| [Interchange · 11](studio-pass-20261231.md) | P0 | Undo overwrote a later edit. A simulated DCC reconnect accepted the wrong scene. | Check every revision before restoring files. Require scene identity and readback. |
| [Interface · 11](studio-pass-20261231.md) | P0 | Saving in one editor erased another’s draft. Runtime accessibility is incompletely verified. | Separate drafts by session and revision. Test recovery and conflicts with keyboard and narration. |
| [World · 12](world-pass-20261231.md) | P0 | A zero-strength brush changed heights. An unloaded wall blocked walking. Teleport prediction missed the destination. | Keep one height field. Invalidate routes on cell changes. Load the destination before prediction. |
| [Physics · 26](simulation-pass-20261231.md) | P0 | Triggers clipped travel. Cloth maps edited fluid particles. All three driving routes failed. | Separate sensors from contacts. Scope edits by owner. Verify driving with the wheel model. |
| [Performance · 4](render-pass-20261231.md) | P0 | PIE accepted missing timings and a 50 ms interval. Fresh captures show startup stalls and retained memory. | Require measured frame intervals. Track per-owner memory and resource lifetime. |
| [Tech Connector · 7](studio-pass-20261231.md) | P0 | A recorder mixed sessions. A broken queue blocked a valid request. | Scope receipts by session and revision. Quarantine malformed entries and confirm the target changed. |
| [Rendering · 30](render-pass-20261231.md) | P1 | The 1080p route took 9.93 s via D3D11On12 and 3.42 s via D3D11. Vulkan used the most memory. | Trace submission, shader preparation and readback per pass. Compare output and pacing. |
| [Lighting · 15](render-pass-20261231.md) | P1 | Eight distant lights erased a visible nearby lamp. | Rank visible influence. Expose dropped lights and shadow budgets. |
| [Animation · 30](simulation-pass-20261231.md) | P1 | Archived 64-walker timings spent 6.26 of 9.23 ms on feet. Rig mapping still limits transfer. | Reuse stable contacts. Test feet, facial motion, LOD and recovery on imported rigs. |
| [FX · 20](simulation-pass-20261231.md) | P1 | 18 of 30 prior presets changed sampled pixels. 17 of those carried approximation warnings. | Show fallback modes. Require visible, correctly timed changes from multiple cameras. |
| [Audio · 6](runtime-pass-20261231.md) | P1 | Reordering connected nodes doubled sample amplitude. WAV playback can block the window callback. | Order by dependencies. Compare output samples and stream off the callback. |
| [Cinematics · 6](runtime-pass-20261231.md) | P1 | Preview suppressed preload. A seek retained a preroll-only level in bookkeeping. | Isolate preview. Reconcile active levels on seek, cancellation and replay. |
| [Networking · 16](runtime-pass-20261231.md) | P1 | Localhost fracture reconnect has evidence. Cross-machine behavior remains open. | Test loss, join, reconnect and travel across machines. Verify state hashes and bounded queues. |
| [Deployment · 23](runtime-pass-20261231.md) | P1 | Three Windows routes rendered. XR and AR exercised desktop fallback. | Qualify build, launch, rendering, controls, audio and persistence per physical device. |
| [Extensions · 2](studio-pass-20261231.md) | P1 | Selected registries accept replacements. An end-to-end native rendering extension remains unproven. | Demonstrate project install, overrides, version checks, isolation, removal and rollback. |
| [Production · 15](runtime-pass-20261231.md) | P1 | Nine native suites passed while starter, graph and persistence workflows failed. | Tie release gates to source, player, content and settings. Test interrupted updates and rollback. |

## The driving regression

The [official catalog runner](../integration/template_loop_qualification_service.py#L305) stops at its first discrepancy. I kept that failure and ran the remaining templates individually in new projects. There are 53 passing checkpoints across 17 successful templates. For diagnosis, I replayed the entire cumulative input at each of the 16 driving checkpoints with the original predicates, preserving failed outcomes. Eight predicates passed and eight failed. Some passing reset predicates followed an unsuccessful lap, so they cannot prove recovery from a successful lap.

| Scenario | Earlier result | Current result | Interpretation |
|---|---:|---:|---|
| Road, tick 16, throttle 0.30 | 3.715 m/s | 0.412 m/s | Lights enabled, count 2. Yaw 0.163° also missed the >0.3° condition. |
| Road after finish recording | z 31.45 | z 13.02 | Goal not met. |
| Offroad climb | z 11.31 | z 2.00 | Vehicle has not reached the expected incline. |
| Offroad after finish recording | z 31.43 | z 11.93 | Goal not met. |
| Trial opening | z 6.00 | z 0.73 | First checkpoint missed. Neither timed lap passed. |

[Measured driving comparison and exact inputs](../../../.tech_connector/qualification/garden_audit_20261231/driving.json) · [Original predicates](../integration/template_driving_checks.py#L32) · [Starter rig](../authoring/game_template_service.py#L2326) · [Graph dispatch](../native/src/tc_runtime_core.cpp#L10052) · [Wheel forces](../native/src/tc_runtime_core.cpp#L12935)

The current template cooks a 1,500 kg rig with an 8,500 N engine-force setting. The graph passes a 32 m/s maximum and a 14 m/s² acceleration parameter. The rigged branch consumes throttle and continues before the target-speed acceleration path. For the starter without a gearbox, nominal 30% force predicts 0.453 m/s after 16 ticks at 60 Hz before resistance. The simpler controller would add about 3.73 m/s. At 18% and 13%, the former target-speed calculation gives 5.76 and 4.16 m/s, matching the old cruise observations. This explains the different driving contract. It does not identify a particular introducing commit.

In separate straight 340-tick full-input controls both courses set the completion flag. Both vehicles ended near spawn. This establishes that a finish can register. It does not establish correct finish placement, restart behavior, offroad grip or a playable timed lap. Keep the original recordings. Expose which controls govern the rig, validate acceleration, braking, lateral response and course scale, then add a feedback-driven driver which follows landmarks using observed speed, position and heading. Require two laps, finish position at the event, best-time retention and restart. Never substitute a weaker speed threshold for the missing gameplay loop.

## Performance and memory decision

Fresh 1080p full-scale measurements on one Windows RTX 3060 Ti. Short native replays, VSync off. The following are measured p95 values after 30 initial frames and before the final capture. CPU update and render submission can overlap GPU work. Values across those columns must not be added.

| Scene and path | Host update + render p95 | GPU p95 | Sampled private peak | Dedicated GPU peak |
|---|---:|---:|---:|---:|
| Third Person, D3D11 | 1.64 ms | 1.78 ms | 647 MiB | 177 MiB |
| Third Person, D3D11On12 | 4.99 ms | 5.14 ms | 621 MiB | 231 MiB |
| Third Person, DXVK | 1.37 ms | 1.47 ms | 999 MiB | 297 MiB |
| Current water, D3D11 repeat | 5.63 ms | 5.52 ms | 367 MiB | 97 MiB |

**Do not lower quality globally.** D3D12 repeatedly stalled at frames 15 and 144. Vulkan spent over 360 ms in its second present region. A separate 80-load viewport run showed private memory at the same settled scene moving from 388 to 476 MiB with intermediate declines. This warrants tracing retained resources, with insufficient evidence for a leak verdict. In contrast, 1080p water stayed near 169 MiB private from midpoint to the end of a 55-second run. The editor's existing readiness test accepted a synthetic 50 ms interval and missing timings. Treat green performance badges as inconclusive until fixed.

**Other costs worth fixing.** A 4,000-particle Python cloth edit took 237 ms with omitted optional maps versus 11 ms with explicit equivalent maps. Building repeated per-particle default arrays is avoidable. A 30,000-row editor log parse took 125 ms median. A 2,000-node undo history retained about 43 MiB of Python allocations and plateaued. The archived crowd trace placed about two thirds of median update time in foot placement. See the linked chapters for test conditions. These costs occur in different workloads and are not cumulative.

## Order of work

1. **Protect edits and saved games.** Check the complete revision set before undo, isolate recovery drafts and preserve supported changes to entity membership. Require two independent writers, interrupted save, undo conflict, prior-slot recovery and a working same-slot pickup round trip. A rejected change must leave all affected documents and history intact.
2. **Make the same content mean the same thing everywhere.** Share an event-aware intermediate graph, explicit active state and stable object IDs across editor, build and player. Make terrain, streaming, navigation, collision and simulation consume the same published revision. Require identical event counts, nonblocking triggers, unchanged zero-strength edits, unloaded obstacles cleared and unrelated cloth particles unchanged.
3. **Make results trustworthy.** Separate queued, applied and observed operations. Bind traces to the right session, world, build and measurement window. Unknown timing or a failed prerequisite cannot become a pass. Keep the existing 17 working templates green and require all three driving routes to complete independently.
4. **Recover time and memory.** Measure present waits, cache invalidation, warmup and per-owner memory. Introduce bounded resource reuse and incremental log reading. Keep the same renders, contacts, behavior and animation. Recheck the same host plus a constrained device, followed by sustained editor cycles and a streamed world.
5. **Qualify production workflows.** Prove the actual FX treatment, interactive audio, accessible controls, application handoffs, extension overrides, multi-machine play and signed update recovery on each claimed target. Keep unverified paths explicitly labeled in the UI.

## Scope and provenance

This pass inspected each domain with representative source and workflow traces. The [inventory](../../../.tech_connector/qualification/garden_audit_20261231/source-inventory.json) fingerprints 654 files and 308,801 lines across engine Python, Garden and DCC viewer UI, native source and headers. Ten files exceed 3,000 lines, led by the 14,391-line runtime core. Split responsibilities around graph compilation, world state and resource lifetime when correcting defects, with compatibility tests on each boundary. Inventory counts do not mean every line or capability was independently exercised.

The base revision was `7a169154` with existing workspace changes. The Release player SHA-256 was `cdfa903370f3d57f8fadf42c2e7acefb1704a478b823e755b00b705e82c608d8`. No inventoried native source had a later write time. This is weaker than a reproducible clean build. The world chapter also records separate CPU-only source builds. The audit used temporary projects and headless runs. Desktop interaction, live DCC and model sessions, non-Windows hardware, full-project soak, accessibility trials and human playtesting remain open. The detailed captures live in the local qualification directory. This review changes documentation only.
