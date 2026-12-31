# What is behind Garden’s asset editors?

[Full review](engine-review.md) · [1,438 tab routes](asset-workflows.csv) · [85 player operation names](native-graph-map.csv) · [Workflow walkthrough](editor-workflows-depth.md)

**The most important distinction is between an asset people can describe and a feature they can direct, debug and ship.** The current system gives many products similar names in the registry, editor and execution APIs. Those names often represent different levels of capability. The examples below identify exactly where to investigate.

## A new count of the current source

On 28 December 2026 I compared every built-in [asset descriptor](../assets/asset_type_registry.py#L252) with the [default tab definitions](../../ui/game_engine/asset_editor_workspace.py#L83) and [nine page builders](../../ui/game_engine/asset_editor_workspace.py#L765). I evaluated the 90 top-level routing conditions against each declared asset type and page name, in dispatch order. All conditions matched at least one declaration. This is a static routing analysis. It did not construct or interact with Qt widgets.

* All 267 asset types have named tabs. The registry marks 262 creatable and 178 importable. The populations overlap. It assigns 255 the label runtime_ready and 12 production_ready. Those 12 are all Source products. These are [descriptor policies](../assets/asset_type_registry.py#L225), distinct from the independent production review. A source manifest can be complete for handoff even if the player never loads it.
* 81 types reach a specialized branch on at least one declared tab. The other 186 rely on the shared tab fallback in this editor for their default tabs. Of 1,438 type-and-tab pairs, 157 match a specialized guard and 1,281 route to a [guidance label](../../ui/game_engine/asset_editor_workspace.py#L736). This count includes deliberately descriptive pages. Shared properties, dynamic Structure tabs, menu actions, separate workspaces and custom editors elsewhere are outside the count. A level has a separate viewport, for example.
* The [guidance](../../ui/game_engine/asset_editor_workspace.py#L1717) can direct the user to Preview, Validate, properties or Cook. It may promise a live surface. Validate whether the button actually opens that surface on this asset. A specialized route can also be a viewer rather than an editable tool.
* The mismatch is most important where a title promises an action. Of 19 tab names containing “Debug”, four match specialized branches. Of 11 containing “Profiler”, one does. Of 168 containing “Preview”, 22 do. The groups can overlap. These are leads for inspecting UX, never a product completion percentage.

### Shared asset editor routing and declared reload behavior

Counts by family from the current source. “Types with route” means one or more specialized guard matches. “Routed tabs” counts those matches. The last three columns count asset types by declared change policy. They make no claim of successful delivery to a running game.

| Family | Types | Types with route | Default tabs | Routed tabs | Hot swap | Migrate | Restart |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Animation | 42 | 32 | 216 | 67 | 15 | 26 | 1 |
| Audio | 17 | 5 | 96 | 5 | 11 | 4 | 2 |
| Build | 16 | 1 | 80 | 1 | 3 | 2 | 11 |
| Cinematics | 6 | 1 | 31 | 4 | 6 | 0 | 0 |
| FX | 22 | 4 | 129 | 8 | 9 | 13 | 0 |
| Gameplay | 33 | 8 | 173 | 16 | 15 | 18 | 0 |
| Geometry | 21 | 3 | 129 | 9 | 5 | 13 | 3 |
| Media | 11 | 0 | 65 | 0 | 6 | 4 | 1 |
| Physics | 16 | 7 | 82 | 10 | 6 | 10 | 0 |
| Project | 1 | 1 | 9 | 1 | 0 | 0 | 1 |
| Rendering | 27 | 6 | 134 | 15 | 21 | 4 | 2 |
| Source | 12 | 0 | 62 | 0 | 0 | 4 | 8 |
| UI | 19 | 3 | 100 | 3 | 11 | 5 | 3 |
| World | 24 | 10 | 132 | 18 | 6 | 15 | 3 |
| **Total** | **267** | **81** | **1,438** | **157** | **114** | **118** | **35** |

### Which tabs should get attention first?

1. **Behavior tree.** All five tabs, including Blackboard and Runtime Debug, go through the shared fallback. Yet there is [native tree evaluation](../native/src/tc_runtime_core.cpp#L774). Begin with the selected AI instance, live conditions, last selected path and reason a branch failed. Let designers change a threshold, replay and compare.
2. **Sound mixer.** Mixer routes to a dedicated page. DSP Chains, Sends, Snapshots, Meters and Profiler do not in this shell. Let the designer follow a sound through the actual buses, inspect levels and isolate an inaudible voice. If a page only contains explanation, link to the working control or rename it.
3. **Automatic testing and release.** The five automated-test tabs, including Run Test and Run History, do not reach dedicated branches here. The Build Profile has a specialized Validation tab. Target, Included Levels, Quality and Package Output use guidance. Provide one place to run a named scenario, see the exact failing step and open its evidence.
4. **Sky and water.** Sky Preview, Planet, Scattering, Sun & Clouds and Validation have no dedicated guard for the sky profile. Water is similar in this shell. Selecting one should focus the actual world with a split preview, active time of day and supported target options. An unsupported layer should explain what will disappear in a build.
5. **Positive patterns.** All five Animation Controller tabs and all six Navigation Mesh tabs match specialized routes. Material covers four of five, Effect System five of seven. Follow the layout pattern, then prove the controls work in the actual session. Avoid building a new bespoke window for every guidance page.

## Why the API count can be high while the tool feels shallow

The [capability reporter](../assets/engine_capability_report_service.py#L32) can check whether a named member is callable. The asset descriptor separately declares a loader, cooker and editor. Those are useful for discovery. There is a second question per feature. Which executable consumes the authored value, and what can an artist independently observe?

A separate static comparison found **85 matching operation names in 33 groups** between [player graph argument mapping](../runtime/player_graph_arguments.py#L32) and explicit comparisons in [native execution](../native/src/tc_runtime_core.cpp#L4798). This is good structural alignment within one serializer. It is not the full API, and it does not establish matching argument or execution semantics. The map covers 84 named key tuples plus the boolean gate special case. It excludes other graph engines, raw positional bypasses, asset loaders and plug-ins. [Inspect every name and line](native-graph-map.csv).

There are 15 combat and 13 AI entries, but one each under audio, presentation, save and UI. Those are different kinds of operations. A single entry can delegate to a large subsystem. For example, save.write raises an event with a real [windowed save handler](../native/src/tc_player.cpp#L3765). Meanwhile presentation.event_fx can acknowledge an effect ID while [creating primitive renderables](../native/src/tc_runtime_core.cpp#L8126). Both names match. A useful development assistant must distinguish their outcomes.

## Three problems with reported success

### 1. Tests and budgets can pass without observations

[Pipeline execution](../runtime/pipeline_product_runtime_service.py#L10) returns a successful handler status. The [test evaluator](../runtime/pipeline_product_runtime_service.py#L54) fills missing step outcomes with true and counts assertions. The [budget evaluator](../runtime/pipeline_product_runtime_service.py#L58) substitutes zero for a missing measurement in the comparison. An absent positive-budget sample can therefore pass. The [content qualification scenario](../integration/content_production_qualification_service.py#L745) supplies synthetic outcomes and measurements, then checks the handler status and type. That exercises data handling. It cannot establish that Play opened or that the frame took 10 ms. This finding concerns the asset evaluator and this qualification path. It does not invalidate the independent pytest results.

**Required behavior.** Distinguish described, scheduled, observed, passed, failed, blocked and stale. A missing timestamp, partial result or unknown revision must remain unverified. Require runner identity and observed values. Exercise a partial reply, a false result, an omitted result, a real zero and a stale previously passing result. The UI, command line, agent and release summary must agree.

### 2. Live updates can acknowledge the wrong version

The [browser](../../ui/game_engine/asset_browser.py#L1417) can show the descriptor’s reload classification. The [live scene publisher](../runtime/tc_live_game_sync_service.py#L72) independently classifies several logical scene chunks. It updates the remembered hash set before delivering anything. The [delivery loop](../runtime/tc_live_game_sync_service.py#L115) marks any normal transport return as updated, without checking an application acknowledgement. Failed and late-joining receivers have no independent last-applied hash in that publisher.

**Source-derived failure scenario.** Save while receiver B is disconnected or throws. Save again without changing the file. The shared comparison can find no delta and report the game up to date. B may never have received the first change. A force-full path exists. The normal path still needs a known revision per receiver. Also scope scene identity by project and session, as a path stem alone can collide.

**Required behavior.** Show the saved, sent, applied and observed versions separately. Recover a missed change with a targeted resend. When an incompatible change needs migration or restart, say which state can survive before the author confirms. Test two sessions, a late join, a rejected acknowledgement and a reconnect. A disconnected player cannot be counted as current.

### 3. The displayed result can belong to another execution layer

[Game participation](../runtime/runtime_participation_service.py#L19) evaluates authoring helpers, source references and explicit preferences. The [asset audit](../assets/asset_production_service.py#L55), [scene publisher](../runtime/tc_live_game_sync_service.py#L213) and [platform builder](../runtime/tc_player_build_service.py#L937) each make related decisions. A visible source object can legitimately be absent from Play. A successful cook can produce data intended only for authoring. Users need those distinctions at the point of selection.

**Recommended design.** Put a small status line in the inspector with the active project, source revision, preview path, game participation, last observed player revision and export target. Expand for dependencies, unsupported substitutions and cost. Keep actions close to the issue. Select an excluded object and offer promotion or a reason it must remain editor-only. Select a stale resource and show the pending change. Let the same records drive the API and release report.

## How to prioritize the work

First prevent false positives and protect saves. Next connect meaningful controls to real runtime consumers and inspectors. Then consolidate descriptive tabs into a concise overview with links to functional actions. Keep dedicated editors where the task needs spatial or time-based interaction. Measure completed tasks with creators, including switching assets, undoing, closing and reopening. Spending the next release filling 1,281 tabs would optimize the wrong metric.
