# Garden architecture and extension decisions

**Decision for review.** Keep the existing Python/Qt authoring system, asset database, C++ player, scene format readers and working Windows graphics path. Require one set of resolved project data and observable execution results. Replace implementations behind small boundaries only when a second consumer or a measured bottleneck justifies it. No new engine systems were implemented for this audit.

## How it works today

| Entry | Actual flow and limit |
| --- | --- |
| Make Game Template | [Qt picker](../../ui/game_engine/game_template_dialog.py#L171) chooses a [catalog recipe](../authoring/game_template_catalog.py#L69). [GameTemplateService](../authoring/game_template_service.py#L348) authors gameplay and a character, then [chooses lighting defaults again](../authoring/game_template_service.py#L1344). The [presentation plan](../authoring/presentation_profile_service.py#L268) does not exclusively control the pixels. |
| Edit and preview | [Workspace](../../ui/game_engine/engine_workspace.py#L1769) loads level data, [mesh painter](../../ui/dcc_viewer/mesh_painter/geometry.py#L638) and [Qt GPU viewport](../../ui/dcc_viewer/gpu_viewport.py#L2500) show authoring representations. The [player renderer](../native/src/tc_gpu_renderer.cpp#L321) has different shaders and OS services. A shared asset ID cannot guarantee a matching frame. |
| Build and run | [Database](../assets/asset_database_service.py#L519) tracks dependencies. [Player build](../runtime/tc_player_build_service.py#L354) serializes settings and [graph operands](../runtime/player_graph_arguments.py#L12). [C++ core](../native/src/tc_runtime_core.cpp#L2761) reads records and dispatches operations. [Host shell](../native/src/tc_player.cpp#L4256) supplies input and presentation. The same world can run headlessly while its graphics fail. |
| Diagnose and edit by prompt | [Router](../../services/prompt/prompt_route_service.py#L1369) selects an operation. [Dispatcher](../../services/prompt/prompt_dispatch_service.py#L371) checks context and approval. [Native service](../integration/native_editor_operation_service.py#L701) executes against the API and [undo journal](../integration/native_editor_undo_service.py#L738). Evidence varies by operation. The UI can also call services directly. |
| Production and export | [Platform profiles](../assets/build_profile_service.py#L15), [production controls](../../ui/game_engine/production_tools.py#L174), [dispatcher](../runtime/tc_player_build_service.py#L1421) and [matrix](../integration/runtime_platform_matrix_service.py#L31) differ. A declared target can lack a graphical shell or exporter. |

## Proposed boundaries

```text
Garden panels     CLI / scripts     Tech Connector agent      DCC bridges
        \             |                    |                       /
                Typed commands + scoped queries + review
                      |                 |
            Authoritative project      Transaction and evidence log
            IDs, revisions, sources    expected delta, protected state
                      |
      Resolve recipe, art intent, hardware budget and extensions
                      |
             Validate and cook dependency graph
                     / \
          Editor preview  Target artifacts + versioned runtime data
                     \   /
             World simulation + stable gameplay events
                 |                 |                 |
             pose and FX      frame and audio     save and network
                 |                 |                 |
         Portable services and selected device providers
```

These are responsibilities, not proposed processes. Keep shared data in the existing project assets. A compiled view is disposable and tied to a source revision. Keep editor overlays outside the player frame and never serialize viewport selection into a shipping scene.

**Authority.** A hand-authored value wins over a starter default. Each overridable field carries an owner, stable ID, source revision, units, inheritance and reset target. A game rule may refer to a named visual event, never to a specific renderer or graphics tier. Replacing a costume may change collision only through an explicit proxy change. References cross DCC boundaries by persistent IDs and a mapping table with units, axes, coordinate handedness, skeleton rest transforms, color space and declared information loss.

**Resolution.** Base project → optional modules and starter → scene and authored region → entity or material overrides → view-specific overrides. The resolver lists legal scopes per field, blend rule and stable priority for overlaps. Camera settings only change view properties. Hardware profiles override costs and supported implementations, never protected creative or gameplay choices. At equal priority on a nonblendable field, ask for a resolution. Save the resolution chain for inspection.

**Example.** A project specifies four light bands, no temporal history, hard silhouette lines and UI rendered at display resolution. Mobile can replace geometric outlines with a mask pass if the author allows it. Reduce fog samples and shadow distance first. If neither line technique is supported, show affected assets and block a release for that profile. Do not silently select PBR. Ship one authored project with separate derived packages.

## Replaceable systems and stable responsibilities

| Surface | Keep stable in Garden | Let projects provide | First independent proof |
| --- | --- | --- | --- |
| Graphics, lighting and compositor | Scene extraction, scheduling, ownership of buffers, color transforms and error diagnostics | Backend, render passes, BRDF, shadow sampling, tone curve, material functions and view recipes | A separately developed outline pass runs on an animated subject. Disable it without changing other passes or gameplay. |
| Physics and animation | Units, fixed ticks, query definitions, pose buffers, event order, authoritative state and rewind boundary | Rigid solver, collision adapter, retargeter, constraints, IK, cloth, physical animation and secondary motion providers | Swap one solver behind identical queries. Compare domains and tolerances. A weaker provider rejects unsupported constraints. |
| Gameplay, UI and scripting | Entity identity, event types, serialization version and lifecycle | Data-driven classes, systems, rules, scripts, HUD theme and editor widgets | Add an ability, save field and custom inspector to two genres from a separate package. |
| Audio and media | Sample clock, listeners, buses, channel layouts, decoded frame ownership | Mixer backend, DSP nodes, transcoders, adaptive score rules and licensed voice service | Replace a reverb path, measure rendered samples and verify the same cue timing. |
| Network | Authority, tick IDs, ownership, input history, snapshot schema and replay | Transport, authentication, lobbies, matchmaking, voice and anti-cheat providers | Reuse a server scenario over loopback and real transport. Remove a provider and show a precise error. |
| Imports, saves and builds | IDs, dependency closure, versions, provenance, minimum reader and content hashing | Importers, serializers, migrations, target exporters and automation runners | External importer and build adapter publish, reimport, migrate and roll back a project without private imports. |
| Editor and AI | Command metadata, document revisions, preview, approval and undo | Panels, gestures, workspaces, planners, language model providers and scripted workflows | A third-party action appears in the palette, API and prompt tool list with matching side effects and permissions. |

### Extension lifecycle

1. Discover manifests without running code. Require stable vendor and module IDs, version range, ABI, platforms, editor/runtime roles, dependencies, capabilities, resource needs, permissions, migrations and rights metadata.
2. Resolve a version lock. Reject cycles, duplicate ownership, incompatible architecture or missing required dependencies. Distinguish optional extensions from missing required data. Match using exact compatibility ranges.
3. Load trusted binaries through a narrow versioned interface. Prefer plain buffers, handles, host allocators and explicit error returns across native module boundaries. Keep Python authoring hooks off real-time threads. Start with data-only user mods. Native extensions are privileged. Do not promise arbitrary runtime downloads on restricted targets.
4. Register typed services. Validate before world open. Start in dependency order. Each job declares read/write access and affinity. Show the actual chosen backend, fallback reason and unsupported outputs.
5. Quiesce jobs and in-flight GPU work, serialize compatible state, migrate in isolation and atomically replace at a safe point. Roll back to the previous lock and state on failure. Require a restart where hot reload cannot be made safe. Unregister in reverse order.
6. Provide a small SDK, compatibility suite, supported API examples, deprecation and migration policy. Prove extensibility with a separate consumer outside the engine source tree. Exercise missing dependency, old version and failed unload.

### Keep, consolidate, replace and defer

- **Keep** editable local assets, offline/manual use, headless replays, typed API, existing registry, recovery and working Windows backend. Preserve identifiers and support the previous two project schemas through tested readers before changing any writers.
- **Consolidate** target selection, render settings, material graph execution, operation schemas, world dependency indexing and typed readback. Introduce shadow comparisons on copies. Only cut over when the new path preserves old results. One active writer at a time.
- **Replace** silent fallback behavior, implicit test input in graphical proofs, fixed event-cube rendering as a default runtime effect, and any success badge based solely on a manifest or API return. Keep diagnostic fixtures clearly labeled and isolated.
- **Defer** a wholesale ECS rewrite, a second full physics stack, mandatory hardware ray tracing, a custom language, arbitrary native mods and the pursuit of every graphics backend at once. Prove a second implementation of the narrow contracts first.

## Tech Connector control and verification

The [development session](../../services/development_session.py#L138) and native editor commands provide useful foundations. Today [tool descriptions](../integration/native_editor_operation_service.py#L108) infer required names and use read-only name prefixes plus a list of observers to help classify operations. [The dispatcher](../../services/prompt/prompt_dispatch_service.py#L375) fills an active asset for an `asset_id` argument. That does not by itself bind a specific `level_asset_id`, actor list or unsaved world. A parameter name is insufficient evidence of user intent.

Publish a single operation contract available to a human, script, local model or cloud model. It includes typed input and return schemas, target and version constraints, unit semantics, allowed contexts, required permissions, state readers, declared writes, dependencies, undo scope and postconditions. Build candidate actions from enabled operations for the active project. The model proposes a plan. Deterministic services resolve references, validate dependency order, preview deltas, run approved actions and grade observable outcomes. A model can request missing facts through tools. It cannot mark its own work verified.

The same underlying information should be reachable for both model classes. Keep sensitive project data local according to user policy. When cloud access excludes evidence, report the missing scope or evaluate it locally and return approved facts. Preserve a full local fact store, requirement IDs, binding versions, verified checkpoints and negative constraints across small requests. Record what evidence a provider could actually see.

**Recovery example.** A game template request wrote assets and successfully replayed a level. Its [native creation receipt](../../../.tech_connector/qualification/garden_playable_20261228/prompt_run.json) remained unverified. Use a predeclared inventory for shared files, generated levels, driver assets, source metadata, dependencies and startup settings. Reopen each in an independent reader and replay actual gameplay. Reconcile a lost reply by durable transaction ID and observed revisions. Resume missing steps only. If changes diverge from the approved state, show a three-way diff and keep unrelated user changes. A failed verification never triggers blind recreation. [Existing guard](../../tests/test_native_journal_reconciliation.py#L410).

**Observability.** Record the user's outcome and protected constraints, capability versions, chosen operation and reason, resolved arguments with sensitive data removed, observed changes, timings, independent results, recovery and outstanding work. Show action summaries, evidence links and next safe action. Exclude credentials and private model reasoning. No UI automation is required for routine engine operations. Verify code changes by compilation, controlled behavior tests and exact revision identity, in addition to source diffs.
