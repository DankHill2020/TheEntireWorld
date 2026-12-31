# Garden engine audit and development roadmap

**[Critical repairs and verification](critical-repairs-20261231.md)** · 31 December 2026

**31 December 2026 · [Latest engine audit and priorities](engine-pass-20261231.md)** · [Interactive results](../../../.tech_connector/qualification/garden_audit_20261231/index.html) · [Rendering and memory](render-pass-20261231.md) · [Simulation](simulation-pass-20261231.md) · [World](world-pass-20261231.md) · [Runtime](runtime-pass-20261231.md) · [Editor](studio-pass-20261231.md)

**[Open the full production review](engine-review.md)** · [Editor coverage](authoring-coverage.md) · [Developer tools](debugging-depth.md) · [Animation and characters](animation-systems-depth.md)

The production review follows projects across disciplines and links to 11 detailed chapters. It includes a fresh [asset tab inventory](asset-workflows.csv) and [native graph map](native-graph-map.csv). The original register below preserves its earlier assessment.

**Approved roadmap · Audit baseline of 28 December 2026**

[First implementation record](foundation.md) · [Latest scoped evidence](foundation-evidence.json)

The register, baseline counts and source line references below describe the original audit. Follow the implementation record for changes since that snapshot.

**Build one dependable path from editable project to installed game. Make the render, simulation and extension boundaries part of that path from the start.** Garden has working foundations under a broad set of authoring surfaces. The largest gap is the distance between what creators specify and what the packaged player actually consumes. More presets, another assistant model or additional export buttons would leave that gap in place.

[Review the ordered roadmap](roadmap.md) · [Open the 246-row capability register](capabilities.csv) · [Inspect the proposed architecture](architecture.md) · [Check the verification record](verification.md)

## What matters most

1. **Creative control.** The style picker exposes ten choices. Five styles use one default toon-lighting selection, while a material source generator emits node operations as comments. A separate Qt path can run a different graph. Map every important control to an executable representation and an observable change. Give authors independent control of silhouette, lighting, shader, lens, tone curve, temporal behavior, effects and typography. A quality tier must preserve the project's identifying traits or report an explicit conflict. [Rendering, lighting and FX](render-review.md)
2. **Characters.** Ragdoll construction uses a child-length heuristic that cannot reliably size a body to a character's actual volume. Garment authoring, simulation and native playback have separate paths. Begin with a clothed character whose contacts, pin constraints, fall and recovery can be measured on a slope, including interruptions and different proportions. [Technical animation and physics](motion-review.md)
3. **Runtime truth.** The traced native event effect can produce six cubes. A render preset can request EXR while the traced sequence writer outputs BMP files. A validated plug-in manifest does not establish that its module loaded. Keep each useful authoring feature, but make diagnostics and stand-ins visible. [Risk register](risk-register.md)
4. **Deployment.** Windows D3D11 is the clearest graphical baseline. D3D12 currently uses interop, Linux and macOS packaging is headless on the traced path, and the examined Web and Android clients draw proxy rectangles. A single device and artifact registry should drive both the editor and automation. Start with a Linux graphical portability experiment before committing to a new graphics library. [Deployment and multiplayer](delivery-review.md)
5. **Workflow and trust.** The previously edited Third Person scene reopened with 34 entities intact and passed three headless replay paths. That is encouraging. The full creation receipt remains unverified. The editor also has competing Play controls, hidden disabled commands and inconsistent target lists. Require recoverable edits, actual startup evidence and a clear explanation of what will change. [Editor UX and accessibility](editor-experience.md)
6. **Commercial use.** Before asking a studio to ship, resolve the runtime redistribution terms, executable and content provenance, update path, save compatibility and clean-machine installation evidence. Treat permissions and distribution terms as questions for the appropriate rightsholders and qualified review. [Dependency and rights inventory](dependencies.md)

## Recommended first proof

Take a copy of the existing Third Person level and preserve its input trace, gameplay state and camera. Change one custom material graph and one lighting response. Capture the result in Garden's player-backed preview and the packaged Windows player. Undo, save, close and reopen. Replay the objectives, attack, defeat and recovery. Repeat on a second graphics provider with a different approved treatment. Verify that the controls changed the intended pixels while protected gameplay and unrelated assets stayed unchanged.

In parallel, force one interrupted creation and one competing edit. Recover only the unfinished work. The creator must see the selected asset, pending writes, failed check and safe next step. Test the same operation manually and through the typed API. Models can be requalified later against those same contracts.

## Evidence and interpretation

**The original audit stopped at its first failure.** There were 136 passes and one failure. The FX fixture assumes an unavailable GPU and iterates zero initial particles in this environment. The separate one-step observation found a GPU provider, with residency changing after execution. This result does not establish real GPU workload throughput. The subsequent [FX work and rerun](foundation.md) resolved this failure. [Case records](offline-cases.json) · [Diagnostic](fx-observation.json)

**Original audit scope.** The static inventory covers 559 files in the engine and its two UI trees, with targeted inspection of related services and tests. The register includes 857 path-and-line references to 193 distinct local files. A reference supports the indicated finding, not every possible implementation of a feature. Real device, live host, assistive technology, artist, multi-machine, model and commercial certification trials were not performed. Historical results are identified separately. This is a source-backed architecture review, not an exhaustive security, performance or certification assessment. That audit preceded engine changes and did not include model runs or releases.

### Capability distribution by domain

The counts represent scoped audit entries. Areas were split by decision and test boundary. Row counts are unsuitable for a parity percentage. Each P0 flag applies to the affected claim. The first phase addresses shared failures before optional expansion.

| Area | Rows | Functional | Partial | Experimental | Placeholder | Missing | P0 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rendering | 30 | 5 | 17 | 0 | 4 | 4 | 6 |
| Lighting | 15 | 3 | 8 | 0 | 1 | 3 | 2 |
| Physics | 26 | 7 | 12 | 5 | 1 | 1 | 10 |
| Animation | 30 | 11 | 13 | 2 | 0 | 4 | 6 |
| FX | 20 | 5 | 13 | 1 | 1 | 0 | 3 |
| World | 12 | 0 | 10 | 2 | 0 | 0 | 1 |
| Gameplay | 12 | 1 | 9 | 1 | 0 | 1 | 3 |
| Audio | 6 | 0 | 3 | 2 | 1 | 0 | 0 |
| Cinematics | 6 | 0 | 4 | 1 | 1 | 0 | 0 |
| Interface | 11 | 1 | 9 | 1 | 0 | 0 | 2 |
| Networking | 16 | 0 | 7 | 5 | 0 | 4 | 1 |
| Deployment | 23 | 1 | 9 | 2 | 2 | 9 | 5 |
| Interchange | 11 | 1 | 8 | 2 | 0 | 0 | 3 |
| Extensions | 2 | 0 | 1 | 0 | 1 | 0 | 1 |
| Tech Connector | 7 | 1 | 6 | 0 | 0 | 0 | 4 |
| Performance | 4 | 0 | 4 | 0 | 0 | 0 | 2 |
| Production | 15 | 1 | 12 | 0 | 1 | 1 | 7 |
| **Total** | **246** | **37** | **145** | **24** | **13** | **27** | **56** |

No entries were promoted to Production-ready, Competitive or Differentiating. A functional row may cover only a correctly working subsystem. The test and platform columns constrain every rating.

### How to review an entry

The [CSV](capabilities.csv) is a spreadsheet-ready snapshot of [render](render.tsv), [motion](motion.tsv), [delivery](delivery.tsv) and [core](core.tsv) source tables. The 17 fields are ID, domain, capability, maturity, technical evidence, workflow and access, extensibility, source paths, test evidence, competitive comparison, dependencies, limitation, proposed change, complexity, priority, platform scope and acceptance criterion. Source references are relative to the Tech Connector directory, with line numbers at the audited snapshot. TSV source files omit headers and use the CSV column order.

Read **technical completeness**, **workflow completeness** and **extensibility** independently. A developer API can work while its UI is inaccessible. An editor effect can work while the player cannot render it. A feature can be usable but require a fork to change. Treat untested axes as unknown. The release gates require separate verdicts and retained evidence. Do not average the three.

| Rating | Meaning in this review |
| --- | --- |
| Missing | No implementation established for the precise pathway in the reviewed scope. This leaves room for additional evidence. |
| Placeholder | A proxy, label or descriptor occupies the requested pathway without delivering the named end result. |
| Experimental | Limited evaluator, prototype or hardware-dependent path requiring further evidence. |
| Partially implemented | Meaningful pieces work but a necessary link, scope or reliable workflow remains incomplete. |
| Functional | The bounded capability has a concrete working path. Refer to its test column for the strength of evidence. |
| Production-ready | Repeatable user and device evidence, performance, failure recovery and supported distribution for a stated scope. |
| Competitive | Comparable tasks independently measured against a relevant reference under matched conditions. |
| Differentiating | Users measurably do something better or uniquely valuable across real projects. |

P0 blocks a stated claim, P1 enables initial production, P2 extends production depth, P3 is a specialist option. S is localized, M is a subsystem change, L spans multiple systems and XL requires multiple stages or external work. These are relative estimates.

## Review packet

| Review question | Document |
| --- | --- |
| What can we learn from the nine named engines, specialist tools and shipped games? | [Competitive research and primary references](competitive-review.md) |
| What is wired today, what should be replaceable and how should AI participate? | [Current and proposed architecture, interfaces and Tech Connector audit](architecture.md) |
| How do we support seven different visual identities? | [Rendering, lighting, materials and FX](render-review.md) |
| Can a clothed, animated character fall, recover and keep playing? | [Simulation, ragdoll, rigging, animation and DCC workflows](motion-review.md) |
| What can actually run on each target? | [Platform strategy, network architecture and production](delivery-review.md) |
| Can creators discover and use it? | [Editor and runtime access, six user journeys](editor-experience.md) |
| Where are source risks, performance or lifecycle issues? | [Risk register](risk-register.md) · [Static inventory](source-inventory.json) |
| What may we distribute, and what needs further review? | [Dependencies and licensing](dependencies.md) |
| Which benchmarks and tests will count? | [Verification strategy and performance targets](verification.md) · [Twelve proposed project trials](project-validation.md) |
| What gets funded first and what would block release? | [Ordered backlog, phases and acceptance conditions](roadmap.md) |

For detailed world, gameplay, audio, cinematic, asset and automation findings filter [the register](capabilities.csv) by domain. Start with W02, G02, A02, C03, I04 and T05. Follow the [approved roadmap](roadmap.md) for the order of work and [current progress](foundation.md) for the remaining checks.
