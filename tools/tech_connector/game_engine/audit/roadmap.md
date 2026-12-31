# Decision roadmap and ordered backlog

**Approved direction · Phase 1 underway.** [First implementation record and open checks](foundation.md)

Preserve the native C++ player and existing Python editor. Make art direction, project ownership and replaceable system boundaries part of the first release architecture. Verify a small, editable game on a clean desktop before promising wider exports. Use two tracks throughout, one for the product and one for independent evidence. Do not infer progress from the number of menu items.

## Priority and sequence

P0 means this blocks a specific claim or foundational dependency. The 56 P0 findings share work and are not 56 simultaneous projects. For example, server authority is mandatory for a competitive multiplayer claim, but a first offline game can ship with multiplayer unavailable. Order below describes the first useful releases. S, M, L and XL mean local work, a subsystem change, cross-subsystem integration and a multi-stage project respectively. They are relative effort classes, not date estimates.

| Order and owner | Work and register IDs | Depends on | Exit check |
| --- | --- | --- | --- |
| 0.1 · QA and FX | Reconcile the failed FX provider assumption and empty fixture, separate compiler, device, resident and pixel observations. F03 | Current evidence | Device-available, provider-absent and unsupported-data cases are deterministic and keep independent numerical assertions. |
| 0.2 · Release | Agree on scope, baseline, commercial runtime rights and content notices. D45, D50, D52 | Product and licensing review | Written distribution policy, per-target bill of materials and test scope. External approvals can begin separately without publishing anything. |
| 1.1 · Runtime and data | Version project, scene, event and capability contracts. Scope stable IDs and units across project, DCC, runtime and replay. W01, G01–02, I01, T01–02 | 0.1, agreed source baselines | Old assets open without implicit rewrites. Invalid links and incompatible extensions fail before writes. |
| 1.2 · Authoring and agents | Make creation a recoverable asset transaction. Reopen all outputs, enforce protected state and fix swallowed cleanup failures. I02, T03–07, U05 | 1.1 | Interrupt each commit step, relaunch and resume exactly once. Preserve a conflicting edit. No false complete or duplicate assets. |
| 1.3 · Rendering and tools | Extract a shared frame from existing scene data. Turn one real material graph into executable shader code, include live parameters and compare Qt, player preview and target. R01, R03, R05, R07–08, L15 | 1.1 | One node or parameter change produces expected material-only pixels in editor preview and packaged Windows frames. Original state returns on undo. |
| 1.4 · Simulation and animation | Establish fixed tick and event order, resource ownership, character body fitting, contact diagnostics, playback, collision and recovery. M04, M06–11, M19, M22–23, M26–29, M51–52 | 1.1 | Same input sequence yields equivalent contact and gameplay outcomes at different frame pacing. Report missing garment execution explicitly until implemented. |
| 1.5 · Platform | Share device profile, target registry and service boundaries for UI, build, API and automation. D01–04, D21, U07 | 1.1 | Every target lists artifact type, availability, reason and next action consistently. Diagnostic artifacts cannot pass as a customer game. |
| 1.6 · Design and access | Make active document, Edit versus Play, cancellation, shortcut discovery, undo and effective values legible. U01–11 | 1.1, 1.2 | Keyboard-only compact window test and real access review. A novice can create, play, stop, recover and edit without an engineer. |
| 2.1 · Graphics and FX | Use the real emitter instead of a default cube proxy. Deliver correct alpha, light masks, color response and legible typography. F01, F09, R12, L01, U10 | 1.3–1.5 | Trace a timed event to an authored particle and captured pixels. Include missing emitter and occlusion controls. |
| 2.2 · Gameplay | Save editable starter recipes, ship a composed action game and a distinct small 2D or platform game using shared controls and state. G03–06, G08–12, X02 | 1.2–1.6, 2.1 | Both loops include objective, loss, save/load, restart, remapping and accessible HUD. A subsequent edit preserves hand-authored work. |
| 2.3 · Release engineering | Clean-machine export, install, update and recovery on Windows. B01–04, D41, D43–48, D50, D52 | 0.2, 2.2 | No development environment required. Verify signatures and notices where applicable, offline play, crash logs, previous save migration and rollback. |
| 3.1 · Technical art | Cook a garment consumed by the player, active ragdoll, controlled recovery, locomotion, facial curves and reusable DCC import tests. M01–56 | 1.4, 2.2 | Pass clothed fall, blocked stand, ground recovery and save/reload with the measured limits in the character and project reviews. |
| 3.2 · Worlds and simulation | Incremental streamed worlds, editable terrain, navigation, destruction, audio, cache and cinematic pipeline. W02–12, A01–06, C01–06 | 1.2–1.5, 2.3 | Traverse, mutate and reload with bounded residency. Render actual frames and audio, then reimport a source without deleting overrides. |
| 3.3 · Online | Dedicated authority, observer snapshots, input reconciliation, relevancy, reconnect and session providers. D24–39 | 1.4, 2.3 | Independent processes on physical machines, eight clients, packet impairment, cross-version rejection and measured correction times. |
| 4.1 · Creator SDK | Implement third-party module lifecycle, custom editor, behavior and renderer insertion points. X01, G10, R03 | 1.1, 1.3, 1.5 and actual game consumers | External developer installs a versioned pack in two templates and removes it safely without changing the engine. |
| 4.2 · Art direction | All seven art treatments, mask-aware passes, world and camera defaults, provider choice, and independent game look test. L15, R01–30, F01–20 | 2.1, 4.1 | Matched-camera captures, gameplay traces and artist feedback show the intended silhouettes, motion, materials, typography and legibility per tier. |
| 5.1 · Platforms | Prove a Linux graphical backend and server, then Steam Deck, Apple and Android, Web and XR through the target adapter path. D05–23 | 1.5, 2.3 and device access | Same game, multiple quality profiles, real hardware, target-native controls, lifecycle, saves, signed or deployable artifact and visible substitute disclosures. |
| 6.1 · Studios | Locking, distributed builds, crash diagnostics, migration and long-lived extension support. D40–54 | Prior gates for each supported product | Two independent contributors and build agents ship, patch and restore a representative project using only published documentation. |

### Architectural experiments that move earlier

Choose the interfaces in phase 1. Test a second backend and a non-default look on a disposable copy as soon as the shared frame and platform boundary exist. Do not defer learning about web threading, memory, shader limitations or touch until phase 5. The later phases finance breadth and qualification. Keep experimental providers outside the default shipping path. The phase numbers do not require a networking team to finish before an offline game can use a custom look.

### Approved project direction

1. **Production baseline.** Recommend Windows desktop offline play with keyboard, mouse and controller first. A real Linux graphical run is the portability test. Keep server and browser diagnostic packages explicitly labeled.
2. **Initial source of visual truth.** Recommend an embedded or side-by-side actual player preview using the same compiled frame representation and camera. Preserve fast editing overlays and a clearly labeled approximate fallback. Compare before replacing any existing viewport.
3. **Creator ownership.** Recommend editable project recipes, open interchange with recorded losses, stable supported extension boundaries and no runtime need for AI. Restrict native plug-ins to trusted build-time choices, keep user data packs separately controlled and settle redistribution terms before commercial release.

## Definition of a supported product

For each target and enabled feature, publish an evidence ledger with a release owner. Required proof comprises clean install and startup, input and accessibility, representative playable content, performance traces on declared hardware, safe saves and update/rollback, documented SDK and extension compatibility, clean notices, crash reproduction, independent comparison with an approved baseline and actual user completion. All applicable technical, workflow and extensibility gates must pass. Unknown, unrun or missing receipts are visible blockers. A waived optional feature is disabled and removed from claims. Verified versions and excluded use cases must be listed. Never translate this into an unweighted engine-wide percentage.

[Project gates](project-validation.md) · [Performance protocol](verification.md) · [Architecture](architecture.md) · [Release and platform boundaries](delivery-review.md)
