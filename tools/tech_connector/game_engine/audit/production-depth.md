# Studio production and delivery

[Platform and network baseline](delivery-review.md) · [Distribution policy](foundation.md) · [Dependencies](dependencies.md) · [Debugging](debugging-depth.md)

**Decision.** Keep Windows desktop as the first candidate for a shippable creator game. In parallel, exercise the headless runtime on Linux. Before offering more export targets, make Garden reliably answer three questions. Which inputs produced these bytes? Which environment actually ran them? Who can activate or roll them back?

This chapter follows source paths and proposes release criteria. It makes no new execution, throughput, hardware, licensing or shipping claims. Priorities apply to publishing a game through Garden. The editor installer has a separate lifecycle.

## 1. Three places a studio could trust the wrong result

| Priority | Source observation | Consequence and required correction |
| --- | --- | --- |
| P0 | [Pipeline assets](../assets/pipeline_asset_service.py#L118) invoke [product evaluators](../runtime/pipeline_product_runtime_service.py#L10). At lines 54–59, missing step outcomes default to true, missing numeric measurements are compared as zero, and assertions are counted. | A well-formed description can return a passing result without observations. This finding is specific to that evaluator. Require measured, failed, skipped or unobserved states per step. Include expected and observed values, run ID, artifact digest and producer. A missing mandatory item must block promotion. |
| P0 | [Build & Deploy](../../ui/game_engine/production_tools.py#L115) collects configuration, incremental mode and quality. The [worker](../../ui/game_engine/production_tools.py#L32) calls the compiler with scene and destination. It can restore a completed compile when the manifest exists. [Resume](../../ui/game_engine/production_tools.py#L267) checks the scene path and prior stage. [Windows packaging](../runtime/tc_player_build_service.py#L879) accepts a supplied receipt. | The inspected route does not establish that all chosen settings reached compilation or that the resumed output still represents current inputs. Even correct [packaged asset hashes](../runtime/tc_player_build_service.py#L1629) can validate the contents of an older manifest. Snapshot resolved options and dependencies per stage. Invalidate downstream stages on any mismatch. |
| P0 | [The score guard](../integration/release_scorecard_guard_service.py#L193) may reuse attested minimum scores and required passing gates for a matching source fingerprint. | Legitimate source regression evidence has a narrower scope than a specific signed binary, driver, installed content or dependency set. Show the attestation date and basis. Keep source floors intact. Require separate current receipts for every game and destination offered to customers. |

**Acceptance.** Supply a missing step result, a missing cost metric and a partial run. None should become a verified success. Pause after compilation and change the active level, a transitive texture, the compiler or one profile value separately. Each run must identify the invalid stage and preserve unrelated outputs. Repeat without changes and show why exact reuse was safe.

## 2. Architecture for teams and build farms

**One build request.** The editor, Python API and CI should submit the same immutable job description. Include product and revision, lockfile, level roots, target, configuration, quality overrides, languages, accessibility resources, input schemes, engine and extension versions, toolchain and allowed worker capabilities. Resolve a dependency graph, then produce separate receipts for validation, cooking, staging, launch, signing and distribution. Let users compare two resolved jobs before spending build time. Epic's graph-based automation demonstrates a useful division of tasks and agents. [Unreal BuildGraph](https://dev.epicgames.com/documentation/unreal-engine/buildgraph-for-unreal-engine?application_version=5.9)

**Cook and cache.** Garden already has a [dependency closure](../assets/asset_database_service.py#L519), [content-addressed storage](../assets/asset_database_service.py#L570) and [target-specific pipeline manifests](../assets/pipeline_asset_service.py#L100). The closure returns sorted IDs. [The cook planner](../runtime/pipeline_product_runtime_service.py#L38) deduplicates the supplied sequence. Neither step establishes dependency-first execution. Cache lookup checks validity, source hash and file presence. Distinguish a recipe key from an output hash. Include all imported settings and transitive input versions in the former. Verify bytes at shared cache boundaries. Publish atomically, coalesce identical requests and make all cached data reconstructible. [Unreal derived data cache](https://dev.epicgames.com/documentation/unreal-engine/using-derived-data-cache-in-unreal-engine?lang=en-US)

**Team workflow.** Connect [world locks](../authoring/world_collaboration_service.py#L125), source control, asset identity and undo to the same change list. Show a review grouped by actor and property, including renames, binaries and dependent generated assets. Distinguish local file coordination from a remote lease. Preserve an offline edit when checkout fails or the lease expires. Support a conflict preview, explicit merge or save-as-copy and safe abandonment of only the author's changes.

**Acceptance.** From two clean checkout locations, produce identical canonical unsigned content with provenance for any unavoidable variation. Use a 50,000-asset project. Rebuild a single texture and verify that every affected artifact changes or is revalidated, with no unrelated recook. Cancel one worker and retry on another. Simultaneously edit independent actors, then the same property. Preserve both independent edits and expose the conflict.

## 3. Extension lifecycle and trust

[The asset registry](../assets/asset_type_registry.py#L135) supports registration, replacement, cloning and removal. [The plug-in evaluator](../runtime/pipeline_product_runtime_service.py#L78) considers a nonempty module list and declared dependency availability. That leaves actual loading, version compatibility and ownership of resources unproven. [Solver registration](../runtime/tc_simulation_ir_service.py#L140) illustrates a narrower, useful execution contract.

Separate project data, editor automation, import workers and trusted runtime code. Authorize each independently. Make the lifecycle visible in project settings through discovery, dependency resolution, compatibility checks, explicit activation, health, disablement and removal. Keep descriptors for unavailable types so a project can open read-only without destroying artist data. Track commands, resources, tasks and callbacks by provider. Refuse a replacement while it still owns live work. Use restart-required status when unloading cannot be made safe. Godot's editor extensions illustrate explicit ownership of UI setup and teardown. [Godot editor plug-ins](https://docs.godotengine.org/en/4.7/tutorials/plugins/editor/making_main_screen_plugins.html)

**Acceptance.** Try incompatible dependencies, a cycle, a failed initializer and an unavailable optional importer. No partially active commands or damaged documents should remain. After 100 enable/disable cycles, registries and worker counts must return to baseline. Build without editor-only modules, cloud accounts or model workers.

## 4. Multiplayer as a separate product commitment

[Session ownership and travel](../runtime/tc_multiplayer_session_service.py#L145), [native network controls](../native/src/tc_player.cpp#L145) and [distributed qualification](../integration/distributed_network_qualification_service.py#L583) are useful foundations. The distributed checks demand physical separation, identified binaries, shared scene, clean exits, corrections, authority and convergence. The [supplement reader](../integration/distributed_network_qualification_service.py#L481) checks schema and passing status for adverse network, reconnect and travel. Require each supplement to match the same game revision, participating builds, topology, scene and run.

Keep ownership, replication, prediction, reconciliation and authoritative simulation in the engine. Allow identity, matchmaking, lobby, voice, moderation and fleet providers to vary. Separate a player identity from a temporary connection. Define lifecycle rules for stale sessions, version mismatches, abandoned matches, authority transfer and partially applied inventory changes.

**Acceptance.** Run one dedicated server and eight clients across at least two physical machines. Exercise a 60-minute match, simulated latency and packet loss, late join, reconnect and level travel. Check convergence per actor and objective, no duplicate inventory or damage, bounded correction history and clear disconnect reasons. Compare bandwidth per client and server tick p95 before and after adding spectators. Do not infer a complete gameplay path from movement convergence.

## 5. Destination-specific promotion

Use [one target dispatcher](../runtime/tc_player_build_service.py#L1429) for editor, CLI and automation. Separate artifact kind, local toolchain availability, remote worker availability, last successful execution and current release eligibility. Preserve one editable project with explicit platform overrides.

| Destination | Current route | Minimum evidence before offering a game |
| --- | --- | --- |
| Windows | Native D3D11 candidate, [D3D12 interop](../native/src/tc_gpu_renderer.cpp#L338). | Two hardware classes, clean install without developer tools, controller and keyboard, offline save, graphics recovery, upgrade and uninstall. |
| Linux, macOS, Steam Deck | [Host-matched headless packages](../runtime/tc_player_build_service.py#L1438). | Server startup and recovery independently. Desktop requires windowed graphics, audio, input and suspend/resume. Deck needs handheld UI and device measurements. |
| Android, iOS | [Android debug packaging](../integration/android_apk_build_service.py#L109) and [diagnostic rendering](../native/src/tc_android_app.cpp#L338). No equivalent iOS game route established. | Physical multitouch, thermal and memory pressure, interruption, storage and platform-specific signing. Disable automatic motion for manual acceptance. |
| Browser | [Web client](../native/src/tc_web_app.cpp#L41) uses a visual probe. | Manual gameplay in three browser families, cached reload, focus loss, audio activation, persistent saves and rendering context restoration. |
| Console, XR, AR, cloud and embedded | [Target list](../integration/runtime_platform_matrix_service.py#L31) is partial. [Physical XR evidence](../integration/device_template_matrix_qualification_service.py#L83) checks device claims and artifact types. | Obtain applicable platform access. Match logs and decoded captures to the actual build. For streaming measure control-to-display latency. For embedded devices record board, memory, input and graphics constraints. |

## 6. Updating and supporting a shipped game

The [signed installer workflow](../../packaging/github/signed-windows-release.yml#L54) concerns Tech Connector itself. Give each creator game its own publisher policy, channel, signing identity, support window, symbol store and save migration plan. The [Windows qualification routine](../integration/production_shipping_qualification_service.py#L37) expects signatures, pinned publisher and timestamps. Lower-level [activation](../integration/shipping_package_service.py#L437) makes signature requirements optional. Enforce the chosen policy throughout promotion. Keep signing credentials on designated workers. [Microsoft SignTool guidance](https://learn.microsoft.com/en-us/windows/desktop/SecCrypto/using-signtool-to-sign-a-file)

[Update eligibility](../integration/release_channel_service.py#L90) selects cohorts. Activation moves installed content to rollback and then staging to installed. An exception handler covers ordinary failures, while process termination between moves needs durable recovery. Record intended and active versions, retain the prior save, and check game health before retiring rollback data.

**Acceptance.** Interrupt every transition, including the gap between moves. The launcher must recover one complete playable version without deleting user data. Decline stale releases, preserve an unsupported newer save and rehearse a halted rollout. Provide a local support bundle with exact build identity, redacted errors and opt-in sharing. Document retention limits and who can resume distribution.

