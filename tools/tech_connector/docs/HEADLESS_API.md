# Tech Connector Headless API

Tech Connector can be used without the Qt desktop UI through the official
headless Python API:

For a concept-first explanation of API version 2 reasoning, contextual threads,
progress events, runtime tools, modular feature discovery, extensions, and
complete examples, read
[REASONING_RUNTIME_API.md](REASONING_RUNTIME_API.md).

```python
from tech_connector.api import TechConnectorHeadlessAPI

api = TechConnectorHeadlessAPI(
    project_root="C:/project",
)

status = api.verify_license()
graph = api.plan_prompt("Create a Maya-to-Unreal export pipeline")
dry_run = api.execute_action_graph(graph, dry_run=True)
```

The same process can run with or without the desktop UI. The UI is the visual
front end for review, confirmation, node editing, and status. The headless API
uses the same planner, action graph, DCC bridge, execution, repair, and
provenance stack for scripts, CI, local services, or another application.

Process-wide LLM queue telemetry and targeted cancellation are also available
through `api.llm_queue_status()` and `api.cancel_llm_request(request_id)`. See
[LLM_QUEUE_MANAGEMENT.md](LLM_QUEUE_MANAGEMENT.md) for scheduling categories,
configuration, deadlines, superseding, and cancellation semantics.

## Simple AI API

For direct generation, use the provider-neutral `api.ai` namespace. It keeps
credentials out of results and makes routing inspectable before a paid call:

```python
from tech_connector.api import create_api

api = create_api(project_root="C:/project")

catalog = api.ai.models()
local = api.ai.local_recommendation()
route = api.ai.route(depth="deep")
result = api.ai.generate(
    "Explain the safest way to refactor this Maya exporter.",
    system="Be concise and cite affected symbols.",
    depth="deep",
)

if not result.ok:
    raise RuntimeError(result.error)
print(result.result["text"])
print(result.result["route"])
```

`local_recommendation()` reports the detected GPU, target models, currently
active installed fallbacks, missing recommended downloads, and runtime guidance.
Use `api.ai.benchmark_local()` for a short Ollama speed probe; it reports load
time and generated tokens per second and does not contact a cloud provider.

Depths are `fast`, `balanced`, `deep`, and `maximum`. With OpenAI automatic
selection enabled they map to GPT-6 Luna, GPT-6.1 Sol, GPT-6.1 Sol with higher
reasoning, and GPT-6 Astra respectively. An explicit unrelated model is
preserved. Cloud failure never silently changes the model during a run;
`allow_local_fallback=True` must be set explicitly.

Use `api.reasoning` when you need project context, planning, tools, progress
events, or the full Tech Connector orchestration pipeline.

## Discovering operations and handling errors

The API is self-describing, so integrations do not need to hard-code every
feature or signature:

```python
overview = api.describe()
matches = api.features.search("material generation")
help_payload = api.features.describe("ai.generate", "generate")

for parameter in help_payload["operations"][0]["parameters"]:
    print(parameter["name"], parameter["required"], parameter["default"])
```

Every `APIResult` keeps the existing `ok`, `result`, and `error` fields and now
also includes `error_detail` with a stable code, retry guidance, and a suggested
next action. Small scripts can use `unwrap()`:

```python
try:
    text = api.ai.generate("Summarize this scene").unwrap()["text"]
except TechConnectorAPIError as exc:
    print(exc.code, exc.retryable, exc.suggestion)
```

### Complete public surface inventory

Use `api.surface()` when building wrappers, bindings, or documentation. It
returns every supported core and namespace operation with its current Python
signature and documentation. Dynamic catalogs are identified separately so a
caller can enumerate them from their authoritative runtime source:

```python
surface = api.surface()

for operation in surface["operations"]:
    print(operation["path"], operation["signature"])

# Dynamic surfaces
dcc_functions = api.dcc.catalog()
dcc_capabilities = api.dcc.capabilities()
dcc_workflows = api.dcc.workflows()
editor_operations = api.kingdom.editor_capabilities().unwrap()
engine_coverage = api.kingdom.capability_report().unwrap()["value"]
runtime_tools = api.reasoning.tools().unwrap()
ui_actions = api.ui.catalog().unwrap()  # requires an attached UI for actions
```

`api.features.get("api.surface")` and
`api.features.invoke("api.surface", "list")` expose the same inventory through
the modular feature registry. The checked-in
[API_FUNCTION_CATALOG.md](API_FUNCTION_CATALOG.md) is generated from the current
DCC packages and documents every public module-level host function, including
functions without a friendly alias.

### Engine asset reimport and Level mesh binding

The editor Python API can keep a source-linked imported mesh and bind it to a
uniquely named Level actor. Reimport preserves the asset ID and advances its
revision; the next cook/package uses the updated source:

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI("C:/project")
mesh = editor.import_asset("C:/source/Character.obj", type_id="tc.static_mesh")
editor.set_level_actor_render_mesh(level_asset_id, "Player", mesh.asset_id)

# After editing C:/source/Character.obj:
editor.reimport_asset(mesh.asset_id)
```

The current native graphical player imports OBJ render meshes. This binding is
not a full skeletal DCC reimport workflow; preserve vertex topology when using
an existing skin binding, and verify the packaged character before release.

### First-class rendering products

`TCEditorAPI` exposes the same rendering-product path used by editor prompts.
All specialized rendering assets can be validated, cooked deterministically,
and executed without starting a play session. Execution covers portable graph
evaluation, texture and LUT sampling, atlas and virtual-texture addressing,
material parameters, light/HDRI profiles, render-pass planning, shader-library
permutations, and bake jobs:

```python
from tech_connector.game_engine.assets.editor_python_api import TCEditorAPI

editor = TCEditorAPI("C:/project")
lut = editor.create_rendering_asset(
    "tc.color_lut", "GameplayGrade", properties={"size": 32}
)
issues = editor.validate_rendering_asset(lut.asset_id)
artifact = editor.cook_rendering_asset(lut.asset_id, platform="desktop")
sample = editor.execute_rendering_asset(
    lut.asset_id, context={"color": [0.18, 0.5, 0.9]}
)
```

Use `editor.capability_contract()["rendering_operations"]` to discover this
surface. `native.execute_rendering_asset` is also available to the shared
prompt operation catalog for context-aware editor requests.

Simulation and FX products use the equivalent
`editor.execute_simulation_asset(asset_id, context=...)` operation. It executes
particle systems and modules, caches, rigid/soft/rope/fluid/pyro/ocean solvers,
destruction, crowds, fields, flipbooks, vertex-animation textures, and
procedural simulation graphs. The prompt catalog exposes the same operation as
`native.execute_simulation_asset`.

Reusable physics products execute through
`editor.execute_physics_product(asset_id, context=...)`, including collision
responses and channels, physical-material masks, joint drives, destructibles
and fracture collections, fields, tire/drive behavior, and buoyancy. Prompt
requests use the same `native.execute_physics_product` operation.

Canonical geometry uses
`editor.execute_canonical_geometry(asset_id, context=...)` for editable meshes,
curves and surfaces, morphs and deformers, UV/attribute/LOD products,
instancing, subdivision, point and volume data, heightfields, CAD/scan plans,
sculpt layers, and procedural modeling graphs. Context-aware prompts route to
the same `native.execute_canonical_geometry` operation.

Build and shipping assets use `editor.execute_pipeline_asset(...)` to resolve
platform/device/quality settings, bundles and labels, cook/package/patch plans,
localization targets, automated-test steps, performance budgets, import/export
presets, validation rules, and plugin dependencies. Prompt requests share the
`native.execute_pipeline_asset` operation.

Audio production assets use `editor.execute_audio_production_asset(...)` for
sample-block graph and DSP processing, submix and bus routing, modulation,
parameters, concurrency, dialogue and voice selection, music timing, and
impulse-response convolution. Capture profiles expose deterministic buffer
plans but remain preview-only until a real input device is opened and verified.

Media production assets use `editor.execute_media_production_asset(...)` for
source and playlist timing, proxy selection, subtitle cue lookup, image-sequence
frame resolution, compositing, camera optics, lens distortion, and color
transforms. Capture profiles expose deterministic recording plans but remain
preview-only until a native encoder or capture device is opened and verified.
Imported video remains separately qualified by real decoded-frame evidence.

Cinematic production uses `editor.execute_animation_production_asset(...)` for
camera-channel sampling, shot selection, filmback and focus calculations, lens
calibration interpolation, and render-queue planning. A render plan reports
whether a renderer was actually started; portable execution alone does not
claim native rendered-frame evidence.

UI/2D products use `editor.execute_ui_2d_asset(...)` for deterministic widget,
style, animation, localization, sprite, tile, font-family, and atlas resolution.
Font-family and atlas products are runtime-ready at the data-contract level;
raw imported fonts and UI documents remain separately gated on native glyph
rasterization and rendered-layout evidence.

Legacy World assets also execute through `editor.execute_world_asset(...)`:
terrain sampling, foliage eligibility, biome instances, navigation queries,
lighting resolution, data-layer state, HLOD selection, and partition residency.
Procedural graphs retain their dedicated cook, simulation, and native-adapter
APIs. These products are promoted only by the connected World qualification.

## Connected Services and Smart Functions

`api.integrations` is the official boundary for Slack, Discord, Jira,
Confluence, ClickUp, connected-account state, and chat smart references such as
`@Slack.pipeline-alerts` and `@Maya.scene.select`.

```python
status = api.integrations.status("slack").unwrap()["value"]
applications = api.integrations.applications().unwrap()["value"]

suggestions = api.integrations.suggest("Slack.pipe").unwrap()["value"]
context = api.integrations.resolve(
    "Send the validation report to @Slack.pipeline-alerts"
).unwrap()["value"]
```

Status results never return raw credentials. Secret fields are either empty or
masked by the connected-account service.

Cached channel/user discovery is side-effect free. Set `refresh=True` only when
the caller wants a live provider request:

```python
cached = api.integrations.targets("slack").unwrap()["value"]
live = api.integrations.targets("slack", refresh=True).unwrap()["value"]
setup = api.integrations.oauth_url("slack").unwrap()["value"]
```

Dispatch is fail-closed. Previewing requires no mutation approval; execution
requires `approved=True` and preserves explicit targets rather than silently
falling back to a different Slack or Discord destination:

```python
preview = api.integrations.dispatch(
    "@Slack.pipeline-alerts Build completed successfully",
    dry_run=True,
)

sent = api.integrations.dispatch(
    "@Slack.pipeline-alerts Build completed successfully",
    approved=True,
)
```

The same operations are discoverable as feature
`integrations.connected_services`. Small scripts may import
`integration_status`, `integration_suggestions`, and `dispatch_integration`
directly from `tech_connector.api`.

## Namespace Coverage

The supported high-level namespaces are:

| Namespace | Purpose | Dynamic discovery |
| --- | --- | --- |
| `api.ai` | Model catalog, routing, local recommendations, benchmarks, generation | `api.ai.models()` |
| `api.reasoning` / `api.runtime` | Context preparation, reasoning, chains, tools | `api.reasoning.capabilities()`, `api.reasoning.tools()` |
| `api.features` | Feature search, signatures, manifests, generic invocation | `api.features.manifest()` |
| `api.integrations` | Connected services, smart references, targets, approved dispatch | `api.integrations.applications()` |
| `api.dcc` | Bundled host wrappers, bridge execution, live native Python discovery | `api.dcc.catalog()`, `api.dcc.native_catalog("maya")` |
| `api.kingdom` / `api.game_engine` | Game-engine runtime and project editor | `api.kingdom.editor_capabilities()` |
| `api.garden` / `api.scene_viewer` | Active scene-viewer commands | `api.garden.commands()` |
| `api.ophanim` / `api.image_editor` | Viewport capture and image editing | `api.describe()` |
| `api.ui` | Actions on an explicitly attached desktop window | `api.ui.catalog()` |

Call `api.describe()` for the stable namespace map and `api.surface()` for the
exact operation list used by the installed version.

Kingdom's API namespace also exposes the full project editor contract without
requiring callers to import internal engine modules:

```python
operations = api.kingdom.editor_capabilities().unwrap()
coverage = api.kingdom.capability_report().unwrap()["value"]
readiness = api.kingdom.competitive_readiness_report().unwrap()["value"]
help_payload = api.kingdom.editor_describe("asset_dependency_graph").unwrap()
graph = api.kingdom.editor_call(
    "asset_dependency_graph",
    asset_id="tc.asset.example",
).unwrap()["value"]
```

`capability_report()` lists all registered asset types by family and maturity,
plus the declared editor operation groups and any missing callable handlers.
`competitive_readiness_report()` translates that inventory into complete user
jobs: creating and prototyping, producing DCC content, building gameplay, and
shipping and supporting a game. It explicitly reports external-host
dependencies, missing competitive workflows, evidence counts, and the next
action without treating registration as parity. The same contract drives the
Game Home production-path summary so headless clients and the desktop UI show
the same readiness truth.

Network and fighting qualifications are available through the same public
surface. `api.qualify_networked_runtime()` covers adverse transport,
prediction, reconciliation, and deterministic fighting replay together;
`api.qualify_fighting_rollback_runtime()` runs the two-player late-input gate
independently. `api.qualify_multiplayer_session_continuity()` verifies signed
reconnect tickets, replay rejection, deterministic host migration, seamless
travel, ownership preservation, and restorable migration snapshots.
`api.qualify_combat_replication_runtime()` independently exercises signed,
server-authored damage receipts through loss, delay, duplication, and
reordering. It requires exact health convergence, one-time presentation replay,
tamper rejection, and a bounded delivery queue.
Project-scoped callers can use
`api.kingdom.editor_call("qualify_fighting_rollback_runtime", frames=240)`.

Temporal debugging uses the same public and prompt-driven surface. Participating
runtime systems write bounded events and checkpoints to a shared timeline, with
entity and correlation identifiers so input, gameplay graphs, animation, AI,
physics, networking, and logs can be inspected together:

```python
timeline = api.temporal_debug_capture()
physics = api.temporal_debug_query(
    start_frame=120, end_frame=180, subsystems=("physics",),
    entity_id="PlayerOne",
)
cause = api.temporal_debug_why("actors.PlayerOne.health", frame=180)
rewind = api.temporal_debug_rewind(180)  # checkpoint plus replayable event range
frame = api.temporal_debug_frame(180)  # subsystem cost and thread-event summary
replication = api.inspect_network_replication(correlation_id="match-42")
memory = api.temporal_debug_memory(correlation_id="play-session-42")
receipt = api.qualify_temporal_debug_runtime(".tech_connector/qualification/temporal_debug")
```

The editor operations `temporal_debug_capture`, `temporal_debug_query`,
`temporal_debug_rewind`, `temporal_debug_why`,
`temporal_debug_frame`, `inspect_network_replication`, `temporal_debug_memory`,
`export_temporal_debug_capture`, and `clear_temporal_debug_capture` are all
read-only with respect to project assets. Rewind returns reconstruction data; it
does not silently mutate a live play session. Natural requests such as “show the
runtime timeline,” “rewind gameplay to frame 180,” and “why did this change?”
route to the same operations. `qualify_temporal_debug_runtime` verifies bounded
history, subsystem correlation, filtering, causality, checkpoint selection,
frame/thread summaries, replication and rollback drill-down, allocation
tracking, export, and record latency, but does not by itself establish the broader
production-profiling parity gate.

The short `api.kingdom` method list is not the entire editor surface. Use
`editor_describe(operation)` and `editor_call(operation, **kwargs)` for every
declared editor operation. Existing runtime instances can be passed to
`audit_runtime`, `qualify_runtime`, `solve_grounded_animation`, and
`step_vehicle`. For Garden, use `api.garden.search(query, department=...)`
and `api.garden.describe(key)` to inspect its scene-command registry before
`route(key, target)` or an active-viewer execution.
`runtime_ready` describes a usable runtime path; only `production_ready` claims
production qualification. Registry entries, editor pages, and API methods alone
do not establish Unreal or Unity parity. See the
[engine parity program](ENGINE_PARITY_PROGRAM.md) for the required workflows and
evidence gates.

Offline DCC qualification is available without launching vendor applications:

```python
receipt = api.dcc.offline_qualification()
unreal = api.dcc.offline_qualification("unreal")
refreshed = api.dcc.offline_qualification(refresh=True)
```

The normal call reuses a process-local, immutable structural receipt so status
panels and repeated API clients do not rescan the 28k-reference catalog. Each
caller receives an isolated copy. Use `refresh=True` after changing bridge,
plugin, or operation-registry source during development. Direct Unreal Python
contracts are verified against both the plugin capability manifest and their
declared and defined C++ implementation, including split `.inl` sources; this
remains offline contract evidence and does not claim a live Unreal execution.

Durable live-host, source-parity, and production-workflow evidence is exposed
separately from offline capability coverage:

```python
readiness = api.dcc.release_readiness()
maya = api.dcc.release_readiness("maya")
active_maya = api.dcc.release_readiness("maya", verify_live_sessions=True)

receipt = api.dcc.qualify_release_host(
    "maya",
    workspace=".tech_connector/qualification/dcc_release/maya",
    session_port=7003,
    confirm_mutating=False,
)
```

The default readiness call validates durable signed and fingerprint-bound
receipts without requiring all vendor applications to remain open. The active
form verifies current session continuity. `qualify_release_host` performs
read-only identity and source checks by default; production workflow mutations
require the explicit `confirm_mutating=True` argument.

Engine, DCC, FX, production, and current performance evidence can be read from
one fail-closed endpoint:

```python
assessment = api.industry_readiness_report()
```

This endpoint is the canonical product-level claim boundary. It reports the
assessment policy scores alongside current asset maturity, DCC qualification,
UI latency, and local-model performance evidence. It always keeps registration,
offline contract proof, live-host execution, production qualification, and
human evaluation as separate evidence classes.

Starter-template runtime contracts can be qualified independently of device
execution:

```python
receipt = api.qualify_template_runtime_contracts(
    ".tech_connector/qualification/template_runtime_contracts"
)
```

The receipt verifies every catalog variant's input actions, required scene
roles, executable graph operations, entity targets, default gameplay state, and
declared features against the native runtime operation surface. Physical VR and
AR execution remains a separate device-matrix gate; passing this contract check
does not substitute desktop fallback evidence for a real headset or phone.

Combat templates have an additional bounded qualification and an intentionally
separate human-evidence gate:

```python
combat = api.qualify_combat_templates(
    ".tech_connector/qualification/combat_templates"
)
campaign = api.create_combat_playtest_campaign(
    ".tech_connector/playtests/combat_templates", sessions_per_template=5
)
human = api.evaluate_combat_playtests(
    ".tech_connector/playtests/combat_templates"
)
```

The automated receipt verifies native operations, entity targets, hit-reaction
coverage, respawn, authoritative-damage declarations, bounded presentation
pools, rollback policy, and inspection latency for Arena Shooter, Third Person
Combat, and Fighting. The human gate remains blocked until distinct real
participants observe each template's required hits, reactions, AI response,
defeat/restart, marks, penetration or melee sweep, and fighting round behavior.
No participant results are synthesized by qualification.

Crash diagnostics and symbol inventory are also available without an implicit
network transfer:

```python
crash = api.capture_local_crash_report(
    ".tech_connector/crashes",
    exception_type="RuntimeError",
    message="Native player stopped unexpectedly",
    traceback_text=traceback_text,
    app_version="1.4.0",
    build_id="windows-1.4.0-1842",
)
symbols = api.create_symbol_manifest(
    "dist/windows/player",
    ".tech_connector/symbols/windows-1.4.0-1842.json",
    product_id="my-game",
    version="1.4.0",
    build_id="windows-1.4.0-1842",
)
receipt = api.qualify_crash_reporting_runtime(
    ".tech_connector/qualification/crash_reporting"
)
```

Crash reports redact common credential fields, bearer values, and Windows user
names, and can include bounded temporal-debug breadcrumbs. Symbol manifests
content-bind local PDB/MAP/SYM/DBG/DWARF files. Both results explicitly report
that no upload was attempted. Sending reports or symbols to an external service
requires a separate, configured, user-authorized destination. The qualification
proves local redaction, capture, breadcrumb, and hashing behavior; production
shipping still requires protected signing, real symbol storage, clean-machine
installer tests, and operational crash ingestion evidence.

Shipping manifests can be assigned to stable, beta, preview, or internal
channels with deterministic percentage rollouts:

```python
channel = api.create_release_channel_manifest(
    "dist/game/shipping-manifest.json",
    ".tech_connector/release_channels/stable.json",
    channel="stable",
    rollout_percent=10.0,
    minimum_supported_version="1.2.0",
    rollout_salt=rollout_salt,
)
decision = api.release_update_decision(
    channel["manifest_path"],
    installation_id=installation_id,
    current_version="1.4.0",
    requested_channel="stable",
)
```

The installation ID produces a stable cohort bucket, so users do not move in
and out of a rollout between checks. A decision never downloads or activates a
package: eligible clients must still verify the content-bound shipping manifest
and signature, stage the update, and use the existing rollback-safe activation
path. Channel manifests deliberately do not claim publisher authenticity; that
remains the signed-package gate. `qualify_release_channel_runtime()` verifies
content binding, deterministic cohorts, channel isolation, and the absence of
implicit activation.

The first UI authoring tranche is available through the same project editor
surface. It creates and validates a widget hierarchy, evaluates anchor-based
layouts at chosen viewport sizes, and stores a layout preview cook artifact:

```python
created = api.kingdom.editor_call("create_ui_document", name="MainMenu").unwrap()["value"]
asset_id = created["asset_id"]
preview = api.kingdom.editor_call(
    "preview_ui_document", asset_id=asset_id, viewport=(390, 844)
).unwrap()["value"]
```

`update_ui_document`, `validate_ui_document`, and `cook_ui_document` are also
declared editor operations. A Level can bind the validated document's properties
as `runtime_world.ui_document`; the Windows/D3D11 package compiler then embeds
panel, text, button, and packaged-texture image records for the native player.
An image widget must reference a registered `tc.texture` asset and the scene's
`runtime_world.assets` must declare that texture's ID, source, and hash. Missing
packaged textures fail compilation. A button with `on_activate: "save_game"`
invokes the packaged save path. The player now reflows authored anchors and
parent layout at window resize; legacy packages retain their scaled layout.
The acceptance project checks real D3D11 captures at two window sizes. A UI
Document may set `canvas.safe_area` to `[left, top, right, bottom]` pixel
insets; preview and packaged runtime root anchors use the inset rectangle,
including mouse hit-testing. Widgets may also set `min_viewport_width` in
pixels; narrower viewports hide that widget and its descendants from drawing,
mouse activation, and keyboard/gamepad focus. The acceptance project checks
inset and narrow D3D11 captures plus Save button activation. This is still a
limited runtime slice:
platform accessibility, localization, DPI and narrow-device layout matrices,
console-safe-area policies, and cross-platform player UI are not yet qualified,
so the asset remains
`authoring_preview`.

### Player target selection

The explicit target API prevents a Windows package from being mistaken for a
console release:

```python
from tech_connector.game_engine.runtime.tc_player_build_service import (
    build_player_for_target, runtime_platform_capabilities,
)

targets = runtime_platform_capabilities()["targets"]
pc_build = build_player_for_target(scene_path, output_dir, target="windows_pc")
```

`windows_pc` builds the current D3D11/XInput player. `xbox_series_xs` and `ps5`
are visible in the capabilities report but deliberately reject package builds
until native platform implementations and device acceptance exist. The shared
gamepad actions use south/east/west face-button positions; Xbox A/B/X and
PlayStation Cross/Circle/Square are mapped to those positions by platform input
adapters. Today, only the Windows XInput adapter is implemented. Xbox requires
a GDKX console project and Xbox renderer/platform services; PS5 requires
PlayStation partner SDK access and a native renderer/platform layer. Neither
console has a shippable binary, certification result, or hardware acceptance
receipt yet.

Gameplay and UI buttons can be configured in a Level's `runtime_world` before
compilation:

```python
runtime_world["gamepad_bindings"] = {
    "jump": "NORTH", "crouch": "LEFT_SHOULDER", "crawl": "RIGHT_SHOULDER",
    "ui_confirm": "WEST", "ui_cancel": "EAST", "ui_menu": "MENU",
}
```

Supported button names are `SOUTH`, `EAST`, `WEST`, `NORTH`, `LEFT_SHOULDER`,
`RIGHT_SHOULDER`, and `MENU`. Defaults are south/east/west for
jump/crouch/crawl, and south/east/menu for UI confirm/cancel/menu. The compiler
rejects unknown names and duplicate bindings within gameplay or UI context.
In the Windows player, UI buttons with `on_activate` values `rebind_jump`,
`rebind_crouch`, and `rebind_crawl` prompt for the next gamepad face or shoulder
button and update the corresponding gameplay action; an
occupied gameplay button or Menu is rejected without changing the mapping.
The Windows player persists successful rebinds to a versioned, checksummed,
atomically replaced per-scene profile under `%LOCALAPPDATA%/TechConnector/TCPlayer/profiles`.
`--input-profile <path>` overrides that location, including for acceptance runs.
Malformed or checksum-invalid profiles are rejected and authored bindings stay
in force. A failed profile write also rejects the proposed rebind, leaving the
current mapping and button label unchanged. The acceptance harness verifies
save/load across two processes for Jump, Crouch, and Crawl, corrupt-load
rejection, and failed-write rollback with simulated input only. The authored
third-person HUD includes Save and Load buttons. A simulated Xbox Menu → D-pad
→ Confirm route checks that Load receives focus, is visibly highlighted, and
restores the saved slot across player processes. Save/Load actions and F5/F6
now show a temporary HUD result (`Saved`, `Loaded`, `Save failed`, or
`Load failed`); the missing-save path is exercised and captured separately.
A complete settings screen and
physical Xbox/PS5 controller qualification remain open.
When Windows gamepad input is lost, controller-owned UI focus and a pending
rebind are cleared so keyboard controls can resume. The packaged simulated
disconnect check opens UI focus, drops input, then records movement from the
keyboard. It also simulates reconnection and verifies the controller can
reopen UI focus. On reconnect, already-held buttons and a deflected stick are
ignored until released/neutral; fresh movement works before a deliberate Menu
press refocuses the HUD. This does not prove physical hot-plug behavior.
A second route starts a Jump rebind before input loss, then verifies that the
pending capture is cancelled, the original Jump label returns, keyboard
movement works, and reconnecting input can navigate the HUD again.
When XInput ownership moves directly from one connected controller slot to
another, the Windows player clears controller-owned focus and pending capture.
It treats buttons already held on the new controller as held, not fresh presses;
the new owner must release and press Menu again to focus the HUD. A packaged
scripted slot-switch check verifies the owner-change signal, keyboard fallback,
and visibly refocused Save button. Gameplay buttons and a deflected movement
stick present at handoff are also ignored until each returns to neutral; a
later deliberate stick input is accepted. This is simulated input, not physical
multi-controller hot-plug qualification.
The soak verifier accepts `--min-draw-calls` and `--require-motion-search`
for an explicitly scoped imported-character package; the default remains the
260-draw synthetic stress check. Timing and memory receipts must be interpreted
within their named scene, hardware, renderer, and scripted route.
`--require-mixed-motion` additionally checks each complete 240-frame route
cycle for strafing, crouch, crawl, jump, and idle, plus bounded character
position. The player provides `--scripted-motion-soak` to generate that route
after the 380-frame traversal.
The acceptance project also captures a 480×270 outer window (464×231 client)
and clicks the lowest Crawl control, proving that the compact two-column
controls remain reachable in this short Windows viewport. This is not a DPI
or device-scale matrix.

Save migration accepts v1 `POS` and v2 `BODY` records (plus `VAR`) only when records are
complete, finite, non-duplicated, and newline-terminated. Malformed legacy
primaries are rejected without changing the world; a valid `.bak` can still
restore the prior state. This does not cover future save-schema versions or a
full platform storage matrix.
New v3 saves include the source scene ID in a checksummed `SCENE` record. A
save bound to another scene is rejected before applying any world state, even
if entity names match. Older v3 files without `SCENE` remain readable for
migration; their scene origin cannot be authenticated retroactively. Backup
rotation also refuses to copy a valid but foreign-scene primary over this
scene's `.bak`, preserving the last compatible recovery point.

Windows audio telemetry now distinguishes a buffer accepted by XAudio2
(`submitted`) from a buffer-end callback (`completed`). Packaged acceptance
requires a matching completion for the authored cue. This does not establish
audible output quality, latency, or behavior across audio devices.
Source-voice volume setup now fails the cue immediately if XAudio2 rejects it,
rather than reporting a successfully submitted cue with an unusable voice.
The exploration HUD has an `Audio: On` / `Audio: Muted` button that adjusts the
Windows mastering voice volume. A short-window packaged test clicks it twice,
checks both states, and still requires the cue buffer completion receipt. The
mute preference is saved per scene under `%LOCALAPPDATA%/TechConnector/TCPlayer/profiles`
as a versioned, checksummed `.tcaudio` file. `--audio-profile <path>` isolates
acceptance runs. Corrupt preferences fall back to Audio On, and a failed write
rolls the live mute state back. The desired mute state is retained if XAudio2
has no output device at launch and applied when a mastering voice can be
created later. The player opens XAudio2 lazily on the first cue, so a transient
startup device outage is not treated as a failed launch; a failed cue is still
reported as a failed `audio_event`. The audio-device matrix remains open.

Windowed PC saves now use `%LOCALAPPDATA%/TechConnector/TCPlayer/saves/<scene-key>`
instead of writing into installed `Content`. F5 saves and F6 loads the active
slot; authored `save_game` and `load_game` UI actions use the same path.
`--save-dir <path>` isolates a run or lets a distributor choose a stable
location. New packages derive the key from the source scene's persistent ID,
so moving an installation does not change it. On F6, a missing new-format save
can be migrated from the previous path-keyed directory or legacy installed
`Content`; existing legacy files are preserved. Older manifests without a
scene ID retain path-keyed behavior. Headless `--verify-save-roundtrip` still
writes its explicit fixture path.
See Microsoft's [GDK/GDKX overview](https://learn.microsoft.com/en-us/gaming/gdk/_content/gc/intro/overviews/introduction)
and Sony's [PlayStation partner onboarding](https://sonyinteractive.com/en/news/blog/showing-your-game-to-playstation/)
for the platform access paths.

## Reasoning Runtime API

API version 2 exposes the same shared reasoning runtime used by Tech Connector's
request engine:

```python
events = []
result = api.reasoning.run(
    "Find the rig export implementation and explain its dependencies",
    context={
        "active_tab": "Editor",
        "current_file_path": "C:/project/tools/exporter.py",
        "open_file_paths": ["C:/project/tools/exporter.py"],
        "selection_text": "def export_fbx(...): ...",
        "thread": [
            {"role": "user", "content": "We are improving the rig exporter."},
            {"role": "assistant", "content": "The Maya export path is the current focus."},
        ],
    },
    progress_callback=events.append,
)

print(result.result["response"]["action"])
print(result.result["runtime"]["model_route"])
```

The `thread` or `messages` collection is canonical request context. It is
independent of any UI render limit and is sanitized before entering the runtime.
Credential-like keys such as API keys, passwords, cookies, and tokens are
removed from context automatically.

Runtime discovery and preparation are available separately:

```python
features = api.reasoning.capabilities()
snapshot = api.reasoning.snapshot("Inspect the current project")
prepared = api.reasoning.prepare(
    "Explain this function",
    context={"current_file_path": "C:/project/tool.py"},
)
tools = api.reasoning.tools()
```

`api.runtime` is an alias for `api.reasoning`. Module-level helpers are also
available:

```python
from tech_connector.api import (
    prepare_reasoning_request,
    reason,
    reasoning_capabilities,
    reasoning_snapshot,
)

result = reason("Find function create_rig_mapping()", settings=settings)
```

Registered runtime tools preserve their mutability and risk contracts. Read-only
tools may execute directly. Mutating tools require explicit approval:

```python
preview = api.reasoning.execute_tool(
    "dcc.execute",
    {"host": "maya", "operation": "create_locator"},
    dry_run=True,
)

executed = api.reasoning.execute_tool(
    "dcc.execute",
    {"host": "maya", "operation": "create_locator"},
    approved=True,
)
```

Every reasoning response is an `APIResult`. Its `result` includes the stable
schema, serialized response, integer progress events, activity events, and the
reasoning-runtime snapshot. No Qt objects or UI modules are required.

### Modular Feature Registry

Capabilities are registered at feature and runtime-adapter granularity rather
than maintained as one hardcoded list:

```python
manifest = api.features.manifest()
context_features = api.features.list(category="runtime.context")
index_features = api.features.list(category="runtime.index")

tech_context = api.features.invoke(
    "runtime.context.tech_connector_context",
    "active_context",
)
```

Each descriptor includes:

- `feature_id`
- `category`
- `version`
- `description`
- `operations`
- `dependencies`
- `permissions`
- `available`
- `source`
- per-operation schemas and metadata

Installed reasoning-runtime adapters are discovered from the actual kernel.
Context, reasoning, capability, validation, code-policy, and rule adapters
register their directly invokable operations. Code-understanding, knowledge,
index, symbol-lookup, and escalation adapters are exposed as independently
discoverable modules and identify the higher-level runtime operation that owns
their typed execution.

External packages can register features without modifying Tech Connector:

```python
from tech_connector.services.api_feature_registry_service import APIFeatureDescriptor

api.features.register(
    APIFeatureDescriptor(
        feature_id="studio.asset_review",
        category="studio",
        version="1.0",
        description="Review an asset against studio rules.",
        operations=("review",),
        source="studio_tools.asset_review",
    ),
    {"review": review_asset},
)
```

Only operations declared by the descriptor can be invoked. Registration rejects
undeclared handlers and duplicate feature IDs unless replacement is explicitly
requested.

## Running Prompt Chains

Prompt chains let callers run an entire multi-step process from natural
language without manually stitching action graphs:

```python
chain = api.execute_prompt_chain(
    [
        "In Maya, select the top two rig roots and export the hierarchy to FBX",
        "In Unreal, import that FBX into /Game/Characters",
        "Find the imported asset and report the package path",
    ],
    approved=True,
)

for step in chain.result["steps"]:
    print(step["understanding"], step["execution"]["status"])
```

For preview/review flows, plan the chain without running it:

```python
planned = api.plan_prompt_chain(
    "Find the rig export function then build the Maya export action graph"
)
```

Each chain step includes the original prompt, what Tech Connector understood,
the generated action graph, execution status, and errors/results. Set
`dry_run=True` to validate the full chain without executing mutating actions.

## Prompt To Action Order

The UI and headless API use the same official sequence. Use these calls when
experimenting outside the desktop app:

```python
# 1. Create/load the same licensed API boundary the UI uses.
api = TechConnectorHeadlessAPI(
    project_root="C:/project",
)

# 2. Preview what the prompt means.
graph = api.plan_prompt(
    "Find function create_rig_mapping()",
    project_roots=["C:/depot/tools/maya_tools/Rigging"],
)

# 3. Preflight the graph without mutating files or DCC state.
dry_run = api.execute_action_graph(graph, dry_run=True)

# 4. Execute only after the caller/user approves mutating work.
report = api.execute_action_graph(graph, approved=True)
```

For multi-step processes, the equivalent UI flow is:

```python
# 1. Plan every prompt step and inspect understanding/graphs.
planned = api.plan_prompt_chain(
    [
        "Find function create_rig_mapping()",
        "Find function create_rig_from_mapping()",
    ],
    project_roots=["C:/depot/tools/maya_tools/Rigging"],
)
chain_prompts = [step["prompt"] for step in planned["steps"]]

# 2. Preflight the entire chain.
preview = api.execute_prompt_chain(
    chain_prompts,
    dry_run=True,
    project_roots=["C:/depot/tools/maya_tools/Rigging"],
)

# 3. Run the same chain after approval.
result = api.execute_prompt_chain(
    chain_prompts,
    approved=True,
    project_roots=["C:/depot/tools/maya_tools/Rigging"],
)
```

`project_roots` is optional. By default Tech Connector uses the primary project,
all secondary folders configured with **+ Add Folder**, and the installed tools
root. The tools root is permanent so built-in APIs remain discoverable even when
the user's project lives on another drive. Passing `project_roots` explicitly
narrows one request to the tagged file/package/workspace scope.

## Calling Functions

Plain Python function access should go through this API boundary:

```python
result = api.call_function(
    "my_tools.exporters.export_fbx",
    kwargs={"selection": ["root"], "path": "C:/tmp/out.fbx"},
    extra_roots=["C:/project"],
    stamp_project_provenance=True,
)

if result.ok:
    print(result.result["value"])
else:
    print(result.error)
```

## Calling DCC Functions

DCC-specific functions should be executed inside their host application instead
of imported in normal Python. Use the official host namespaces for common
operations:

```python
result = api.dcc.maya.create_rig_from_mapping(
    body_joint_map=body_joint_map,
    face_joint_map=face_joint_map,
)

print(result.result["output"])
```

Official aliases mean callers do not need to remember package paths for common
operations:

```python
rig = api.dcc.maya.create_rig(body_joint_map=body_map, face_joint_map=face_map)
mapping = api.dcc.maya.create_rig_mapping(root_joint="origin")
asset = api.dcc.unreal.find_assets("BP_Player", expected_class="Blueprint")
```

Every discovered public DCC function is documented in
[API_FUNCTION_CATALOG.md](API_FUNCTION_CATALOG.md) with its friendly call form,
resolved target function, signature, args/defaults, docstring summary, and
source location. Catalog entries also include related functions, known
prerequisites/consumers, and likely same-module helpers when that relationship
can be inferred from source or workflow rules.

The same aliases are also available under the callable `call_dcc_function`
namespace:

```python
asset = api.call_dcc_function.unreal.find_assets(
    "BP_Player",
    expected_class="Blueprint",
)
```

You can inspect the current alias map:

```python
aliases = api.dcc.aliases()
print(aliases["maya"]["create_rig"])
```

You can inspect the generated catalog in code:

```python
catalog = api.dcc.catalog()
maya_functions = catalog["hosts"]["maya"]
```

For custom or newly discovered functions, use the host namespace escape hatch:

```python
result = api.dcc.maya.call(
    "custom_tools.rig.cleanup",
    kwargs={"delete_unused": True},
)
```

The lower-level form is still available when the full package path is known:

```python
result = api.call_dcc_function(
    "unreal_tools.assets.find_asset_path_by_name",
    "BP_Player",
    host="unreal",
    kwargs={"expected_class": "Blueprint"},
)
```

The API verifies the current entitlement before execution. Personal,
commercial, and enterprise license tokens include `official_api_access`.
Offline community/source-view mode does not unlock programmable API access.

## Argument Reference

### `TechConnectorHeadlessAPI(...)`

- `settings`: Optional non-secret settings dictionary. If omitted, Tech
  Connector loads saved settings and the OS-protected entitlement cache.
- `project_root`: Optional project directory used for prompt planning,
  provenance markers, and Python import roots.
- `licensing_context`: Optional licensing adapter override for embedded hosts and
  tests. Production clients verify cached entitlements using the public keys in
  `config/licensing.json`; no shared verification secret belongs in a client.
- `commercial_use`: Declares whether the current operation is commercial so
  Community project-registration and accepted-terms rules can be evaluated.
- `app_major_version`: Optional host-version override for embedded tests. Normal
  clients use the current Tech Connector major version automatically.
- `require_entitlement`: Retained for source-development compatibility. Official
  execution remains entitled unless an explicit non-frozen contributor bypass
  is enabled; status and diagnostics remain available while locked.
- `command_router`: Optional router override, mainly for tests or embedded
  services. Normal callers can omit it.

### `api.call_function(entry_point, *args, kwargs=None, extra_roots=None, stamp_project_provenance=False)`

- `entry_point`: Full Python callable path, such as
  `"my_tools.exporters.export_fbx"` or `"my_tools.exporters:export_fbx"`.
- `*args`: Positional arguments passed to the callable.
- `kwargs`: Keyword arguments passed to the callable.
- `extra_roots`: Extra directories added to `sys.path` before importing the
  callable.
- `stamp_project_provenance`: When `True`, writes a transparent
  `.tech_connector/provenance.json` record in `project_root`.

Use this for normal Python functions that can import and run in the current
Python process.

### `api.dcc.<host>.<alias>(*args, **kwargs)`

- `host`: One of the official host namespaces, such as `maya`, `unreal`,
  `blender`, `motionbuilder`, `substance_painter`, `houdini`, or `unity`.
- `alias`: Friendly official API name, such as `create_rig`, `create_rig_mapping`,
  or `find_assets`.
- `*args`: Positional arguments passed through the host bridge to the resolved
  DCC function.
- `**kwargs`: Keyword arguments passed through the host bridge to the resolved
  DCC function.

Use this for the cleanest official API calls. The alias resolves to a canonical
package function and still executes through the same DCC bridge stack.

### `api.dcc.<host>.call(name, *args, kwargs=None, stamp_project_provenance=True)`

- `name`: Either an official alias or a full function path. Full paths are used
  directly, for example `"custom_tools.rig.cleanup"`.
- `*args`: Positional arguments for the DCC function.
- `kwargs`: Keyword arguments for the DCC function.
- `stamp_project_provenance`: Writes a provenance marker by default.

Use this when a function has no friendly alias yet.

### `api.call_dcc_function(entry_point, *args, host="", kwargs=None, stamp_project_provenance=True)`

- `entry_point`: Full DCC function path, such as
  `"maya_tools.Rigging.create_rig.create_rig_from_mapping"`.
- `*args`: Positional arguments passed through the DCC bridge.
- `host`: Optional explicit host. If omitted, Tech Connector tries to infer the
  host from known package domains.
- `kwargs`: Keyword arguments passed through the DCC bridge.
- `stamp_project_provenance`: Writes a provenance marker by default.

Use this lower-level form when you already know the package path.

### `api.plan_prompt(prompt, project_roots=None)`

- `prompt`: Natural-language request to turn into a deterministic action graph.
- `project_roots`: Optional list of directories to search for functions,
  workflows, and dependencies. Defaults to the API project root and Tech
  Connector tools root.

Returns an action graph dictionary.

### `api.plan_prompt_chain(prompts, project_roots=None)`

- `prompts`: Either a list/tuple of prompt steps or a simple text chain split by
  lines, arrows, or the word `then`.
- `project_roots`: Optional list of directories to search for functions,
  workflows, and dependencies.

Returns a prompt-chain dictionary where each step includes the prompt,
understanding, intent, confidence, and generated action graph.

### `api.execute_prompt_chain(prompts, approved=False, dry_run=False, stop_on_error=True, policy=None, project_roots=None)`

- `prompts`: Prompt steps to plan and execute in order.
- `approved`: Set `True` only when the caller has approval to run mutating
  actions.
- `dry_run`: Set `True` to preflight every planned step without executing.
- `stop_on_error`: When `True`, later steps are skipped after the first failed
  execution report.
- `policy`: Optional execution policy overrides applied to each step.
- `project_roots`: Optional planning/search roots.

Returns `APIResult` with per-step prompt understanding, action graph, execution
report, and stop reason when the chain fails.

### `api.execute_action_graph(graph, approved=False, dry_run=False, policy=None)`

- `graph`: Action graph returned by `plan_prompt` or created by another
  official planner.
- `approved`: Set `True` only when the caller has approval to run mutating
  actions.
- `dry_run`: Set `True` to validate/preflight without executing actions.
- `policy`: Optional execution policy overrides. Tech Connector automatically
  adds `official_api`, `license_tier`, and prompt/project metadata.

Returns an execution report dictionary.

### `api.generate_pipeline_from_prompt(prompt, name="headless_pipeline", stamp_provenance=True)`

- `prompt`: Request to resolve into a pipeline graph and generated Python.
- `name`: Function name base for generated pipeline code.
- `stamp_provenance`: When `True`, inserts a Tech Connector provenance header in
  generated code.

Returns `APIResult` with `result["code"]`, `result["graph"]`, and
`result["workflow_plan"]` when successful.

### `api.integrations.status(account_id="")`

- `account_id`: Optional connected-account ID such as `slack`, `discord`,
  `atlassian`, `github`, or `perforce`. Empty returns every account.

Returns a sanitized `APIResult`; configured secrets are masked.

### `api.integrations.suggest(query="", active_hosts=(), limit=20)`

- `query`: Text after the chat `@`, for example `Slack.pipe`, `Maya.scene`, or
  `Jira.ART.b`.
- `active_hosts`: Optional live DCC host identifiers used to prioritize roots.
- `limit`: Maximum suggestions, clamped to 1–100.

### `api.integrations.resolve(text)`

Returns deterministic context for smart references, including connection
readiness and unresolved-target warnings.

### `api.integrations.targets(provider, refresh=False)`

- `provider`: `slack` or `discord`.
- `refresh`: When `False`, returns cached channels/users. When `True`, performs
  live provider discovery and updates only this API instance's in-memory cache.

### `api.integrations.oauth_url(provider, client_id="", redirect_uri="")`

Returns the provider's official setup or OAuth authorization URL. Supported
providers are Slack, Discord, Atlassian/Jira/Confluence, and ClickUp.

### `api.integrations.dispatch(text, default_title="Tech Connector Output", approved=False, dry_run=False)`

- `text`: Inline integration command containing one or more supported `@`
  references.
- `default_title`: Title applied to generated messages, issues, or pages.
- `approved`: Required for external writes.
- `dry_run`: Parses and returns references without contacting an external
  service.

Explicit Slack and Discord targets fail rather than using an unrelated default
webhook.

### `api.surface()`

Returns the complete supported operation inventory, per-namespace counts,
signatures, documentation, and links to dynamic discovery surfaces.

## AI-assisted temporal animation (`TCEditorAPI`)

The temporal assistant extends the deterministic pose preview/apply/undo path
with portable local learning. Approved examples can contain control positions,
xyzw quaternion rotations, named style weights, future root trajectories, and
contact labels.

- `train_temporal_animation_assistant(examples, ...)` creates a deterministic,
  inspectable transform/style/trajectory model.
- `predict_temporal_animation_pose(model, base_pose, targets, ...)` supports
  sparse translation and rotation targets, style and trajectory conditioning,
  environment collision shapes, control locks, and optional ONNX inference.
- `generate_temporal_animation_frames(...)` generates style-timed translation,
  quaternion, root-trajectory, and planted-contact channels.
- `apply_temporal_animation_frames(...)` writes reviewed frames to a separate
  override layer with stale-endpoint checks, atomic rollback, and an exact undo
  snapshot.
- `solve_animation_environment_collisions(...)` projects controls out of
  planes, spheres, and axis-aligned boxes.
- `solve_animation_interactions(...)` resolves shared character, hand, and prop
  contacts without moving explicitly locked endpoints.

ONNX models use an explicit ordered feature manifest. Missing packages, model
files, invalid outputs, and incompatible manifests produce a recorded fallback
diagnostic and retain the local temporal result.

The packaged runtime now includes ONNX and ONNX Runtime plus a content-hashed
`john_temporal_rotation.onnx` model. `bundled_temporal_animation_model()` verifies
its file hash and held-out qualification receipt before use; pass
`neural_model_path="bundled"` to `predict_temporal_animation_pose(...)` to select
it. The model was trained deterministically from 167 attributed John motion clips
across Quaternius, 100STYLE, ACCAD, and KayKit. Thirty-five whole clips are
excluded from training with the split stratified by source. Its normalized
eight-frame translation/quaternion RMSE is 0.460 versus a 0.494 persistence
baseline. Its reviewed scope is deliberately bounded: John-compatible
eight-control temporal prediction with quaternion rotations and a root-trajectory
input. It is not described as general motion synthesis or a
Cascadeur-equivalent system. The earlier pose-completion model remains packaged
as a diagnostic comparison artifact.

Production qualification adds mesh-BVH and SDF collision contacts, one- and
two-hand prop sockets, look-at constraints, multi-actor synthesis, and measured
quality gates for foot sliding, ground penetration, jerk, quaternion continuity,
and trajectory error. `audit_animation_training_library(...)` rejects training
clips without a declared license, required attribution, source file, and matching
content hash. The 167 source caches are stored in the versioned
`tech_connector.pose_cache.v1` format: independently compressed 32-frame chunks
permit partial reads, every decoded chunk is hashed, and hot chunks are cached.
The migration reduced 104,250,816 raw bytes to 46,534,662 packaged bytes while
preserving the source bytes exactly. Native game builds materialize only the
selected runtime clips. Broader quality claims still require recorded human
quality sessions; the deterministic fallback is never relabeled as neural.

Human qualification is collected separately through
`create_animation_fx_human_review(...)`,
`complete_animation_fx_human_review(...)`, and
`evaluate_animation_fx_human_reviews(...)`. The evaluator accepts only unique,
attested sessions lasting at least three minutes, requires 25 by default, and
fails closed for low ratings or any recorded critical issue. It creates no
synthetic sessions and reports **no human quality parity claim** until the real
threshold is met.

## Character facial authoring (`TCEditorAPI`)

- `facs_control_catalog()` returns the editable bilateral FACS Action Unit catalog and ARKit-compatible outputs.
- `create_facs_facial_rig(name, ..., controls=None, correctives=())` creates a first-class `tc.facial_rig` asset.
- `evaluate_facs_facial_rig(rig, values)` resolves animator controls into morph weights and compound correctives.
- `facs_transfer_contract(rig, destination)` describes native Maya, Blender, Houdini, Unreal, or Unity mapping and bake fallback.
- `build_facial_dcc_transfer_package(rig, destination)` packages controls, expressions, RBF correctives, calibrated corrective joints, wrinkle drivers, and the complete skin/eye/mouth/hair profile for Maya, Blender, Houdini, Unreal, Unity, USD, FBX, or glTF. Every layer is marked `native`, `adapter_required`, or `bake_required`; a successful container export is never treated as proof that the face survived.
- `validate_facial_dcc_transfer_package(package)` verifies required layers, transfer routes, and the deterministic content hash before a DCC adapter may apply the package.
- `build_facial_asset_transfer_package(facial_rig_asset_id, destination)` performs the same transfer from a saved `tc.facial_rig` asset and refuses to package it when cross-layer validation has errors.
- `build_facial_dcc_application_plan(package)` converts the package into ordered, transactional host/export operations with a checkpoint, stale-context guard, rollback policy, expected counts, and per-layer readback requirements.
- `verify_facial_dcc_readback(package, readback)` fails closed if any control, expression, corrective, joint, wrinkle region, or surface profile was skipped or changed. A receipt is marked `live_host` only when the adapter supplies an explicit live session identifier; offline contract checks never masquerade as live DCC proof.
- `calibrate_facial_corrective_joint_rig(rig, landmarks, head_origin=..., uniform_scale=...)` fits the corrective skeleton and its motion scale to an individual character without replacing the shared FACS contract.
- `create_pose_space_deformer(name, correctives, ...)` creates multi-driver RBF pose correctives linked to the rig and base mesh.
- `evaluate_pose_space_deformer(correctives, pose_values)` evaluates corrective target weights deterministically for preview, tests, and tools.
- `create_viseme_curves(phonemes, anticipation=..., release=...)` creates normalized, coarticulated speech-shape curves from timed phonemes.
- `evaluate_viseme_curves(curves, time_seconds)` resolves speech shapes and jaw opening for the requested time.
- `evaluate_facial_wrinkles(controls)` drives wrinkle normal, roughness, and micro-displacement regions from FACS values.
- `facial_expression_controls(rig, expression, weight=...)` resolves a named or inline expression/viseme into bounded semantic controls.
- `evaluate_facial_performance(rig, controls=None, expression=..., lod_level=..., surface_material_profile=..., tongue_joint_count=..., oral_cavity_profile=...)` evaluates shapes, corrective joints, wrinkle regions, skin, eye optics, mouth materials, and optional collision-safe tongue/oral contact in one canonical call.
- `compile_facial_evaluation_plan(rig)` validates static FACS controls, pose-space correctives, corrective joints, LOD tiers, and anatomical limits once. Pass the returned process-local plan as `evaluation_plan=` to repeated `evaluate_facial_performance(...)` calls to avoid reparsing the rig on every preview frame.
- `solve_tongue_oral_contact(tongue_solution, jaw_open=..., cavity_width_m=..., cavity_height_m=..., cavity_depth_m=...)` clamps a volume-preserving tongue solve against the teeth, palate, mouth floor, and corners and returns every correction for review.
- `resolve_facial_control_interactions(controls)` exposes the same deterministic conflict policy used by editor and native playback for opposing gaze/jaw directions, blink versus wide-eye, and lip contact versus an opening jaw.
- `solve_eye_gaze(left_eye, right_eye, target, ...)` and `evaluate_eye_gaze_controls(solution, ...)` provide bounded binocular aim, vergence, lid follow, semantic FACS controls, and collision-safe lid aperture diagnostics.
- `evaluate_eye_pupil_adaptation(iris_profile, scene_luminance_lux=..., focus_distance_m=..., previous_pupil_radius=..., delta_seconds=...)` evaluates asymmetric temporal light adaptation and near-focus constriction without mutating the authored iris profile.
- `character_surface_material_profile(quality=...)` returns the unified editable skin, sclera, iris, cornea, tearline, teeth, tongue, hair, and platform-fallback profile.
- `resolve_character_surface_material_lod(profile, distance_m=..., requested_quality=..., platform=...)` resolves the effective texture budget, skin scattering, eye refraction, wet-surface, wrinkle, and hair fallback tier without mutating the authored profile.
- `create_character_surface_materials(name, quality=...)` creates the separate editable material assets while preserving their shared physical profile.
- `plan_character_surface_bindings(mesh_slots, material_set=..., overrides=...)` maps imported mesh/material names onto skin, sclera, iris, cornea, tearline, mouth, hair, lash, and brow roles. Specific semantic names are inferred deterministically; generic names such as `Eye` remain blocked for review rather than being assigned to the wrong shader.
- `validate_character_surface_bindings(plan)` reports ambiguous, unknown, duplicate, unmapped, and missing recommended surfaces. `TCEditorAPI.compile_character_surface_bindings(plan)` emits an apply-ready payload only after all blocking ambiguity is resolved.
- `solve_eye_gaze(left_eye, right_eye, target)` returns bounded binocular gaze and vergence.
- `solve_tongue(joint_count, curl=..., side=..., extension=...)` evaluates a portable procedural tongue-chain pose.

Facial controls and correctives use the same blend-shape deformation stack as
Garden and DCC interchange; they are not stored in a separate character-only
format.

First-class facial assets are validated as one dependency graph. Expressions
and pose-space correctives must reference real controls; corrective-joint
drivers must reference controls or corrective outputs; calibration values must
be finite; wrinkle gains must be valid; and the complete character surface
profile must pass skin, iris, cornea, tearline, mouth, and hair checks. Legacy
minimal rigs remain loadable with explicit upgrade warnings, while malformed
authored layers fail before cook or transfer.

Packaged-player builds preserve sparse blend-shape targets and authored
in-betweens. Morph offsets are evaluated before skeletal skinning in both the
native GPU path and its CPU fallback. Runtime graphs can drive the same
semantic controls with `facial.set_control(rig, control, value)`; the native
runtime resolves FACS outputs into their associated morph targets instead of
requiring baked facial poses.

On the native GPU path, sparse morph deltas are uploaded once as immutable
`MorphInfluence` records. Each frame updates only one compact float per
authored target frame, then the vertex shader accumulates those deltas before
joint skinning. It does not allocate or rewrite the complete skinned vertex
stream when a facial control changes. The guarded limits are 4,096 target
frames, 256 sparse entries per source vertex, and 10 million total entries;
content beyond those limits keeps the quality-preserving CPU deformation
fallback instead of truncating shapes. Frame profiles expose
`gpu_morphed_draws`, `gpu_morph_channels`, `gpu_morph_influences`, and
`gpu_morph_weight_updates`, plus the persistent sparse allocation size in
`gpu_morph_buffer_bytes`. `summarize_gpu_morph_profile(...)` qualifies a
recorded run by requiring GPU-only skinning, exercised morph animation, stable
stream/palette/history allocation counts, bounded p95 and peak render time,
and bounded end-to-end and peak private-memory growth. Stability is measured
as a bounded, constant resource
set rather than an artificial one-surface limit: production characters may
legitimately keep separate GPU skin streams and palettes for body, eyes, mouth,
hair, and clothing.

Runtime graphs can also use
`facial.look_at(rig, left_x, left_y, left_z, right_x, right_y, right_z,
target_x, target_y, target_z, maximum_yaw, maximum_pitch)`. It uses the same
binocular yaw/pitch conventions as `solve_eye_gaze`, clears opposing gaze
directions, and updates both eyes plus collision-safe lid-follow controls in a
single morph/material evaluation. The native API exposes the identical path as
`Runtime::look_at_facial_target(...)`. Continuous targets replace fixed-size
per-rig state rather than appending frame history. Packaged frame diagnostics
expose `facial_gaze_ms` and `facial_gaze_solves` alongside the existing facial
joint, oral-contact, and LOD counters.

The bundled production character assembles skin, sclera, iris, cornea,
tearline, teeth, gums, tongue, hair, eyelashes, and eyebrows as distinct
runtime surface components. Sclera and iris use separate skinned geometry and
textures; eyelashes and eyebrows no longer inherit the scalp-hair slot, and
gums no longer inherit the tongue slot. Character qualification executes this
assembly and verifies every required texture file and surface assignment.
John's facial shape deformer is generated against the actual assembled
`john::combined` vertex topology from sparse facial skin weights. It replaces
the portable starter mannequin deformer when John is attached, retains at
least 40 unique surface-detail shapes, and shares the same `face_facs` control
rig as the corrective-joint skeleton. The production gate rejects stale
starter shapes, mismatched vertex counts, invalid sparse indices, or a FACS rig
that points at another deformer. Macro motion remains joint-driven while the
topology-matched shapes provide eyelid, lip, cheek, nose, and brow surface
detail, avoiding duplicate large deformations. Qualification resolves every
loaded FACS output in the native manifest: all 56 controls must reach a real
shape or mapped corrective joint. The nine intentionally joint-only controls
are the eight binocular eye-look directions and tongue extension; an extra or
unresolved joint-only control fails the production and native-runtime gates.
The bundled John character also ships with a deterministic, source-hash-bound
native extraction cache. Editor and headless startup read the verified 5.30 MB
compressed cache directly instead of launching Blender to extract the immutable
FBX in every fresh process. `qualify_default_character()` and the production
character gate fail closed when the cache is missing, corrupted, or belongs to
another source FBX. Release tooling can reproduce it with
`build_default_character_native_cache()`; this preserves the normal importer's
geometry, skinning, facial targets, and material quality rather than substituting
a reduced preview asset.
Qualification reports both compressed and resident native-buffer bytes. The
resident payload is shared through a one-entry process cache (rather than one
copy per document), is currently below 20 MB, and repeated verification must
hit that same entry. Large-file hashes are streamed, avoiding another complete
FBX or cache-sized allocation during startup integrity checks.
The production-character gate also measures complete John assembly and fails at
eight seconds, preventing a future change from quietly restoring the old
per-launch DCC extraction path or otherwise making character creation
non-interactive.
The Skin, Eyes & Hair editor also accepts imported rows in
`mesh | material slot | current material` form, shows its proposed role per
row, and lets the artist resolve uncertain assignments before Save Asset.

Corrective-joint evaluation applies additive transforms from bind pose, then
normalizes compound scale to a unit determinant so simultaneous smile, cheek,
lip, and jaw drivers do not collapse facial tissue volume. Authoring evaluation
accepts `lod_level=0..3`: LOD0 keeps fine correctives, LOD1 drops tertiary
detail, LOD2 retains primary articulation, and LOD3 uses baked shapes only.
The packaged runtime indexes facial controls once per evaluation, skips the
skeleton traversal when no driver is active, and exposes
`facial_joint_ms`, `facial_driver_candidates`, and `facial_active_drivers` in
the frame profile.

The packaged runtime also exposes `Runtime::set_facial_control(...)` for native
tools and tests. It deliberately executes the same `facial.set_control` graph
operation, so direct calls cannot bypass morph targets, mapped corrective
joints, or material response. Skin materials may bind
`wrinkle_forehead_texture`, `wrinkle_eye_texture`, and
`wrinkle_mouth_texture`; brow, blink/squint/cheek, and smile/frown/lip/jaw
controls respectively drive those normal channels at runtime. The default John
character ships deterministic maps for all three regions. His body, cloth,
shoes, watch, nails, hair, iris/sclera, cornea, tearline, teeth, and tongue are
distinct skinned surface groups with their own material contracts. Small
intra-oral and transmissive surfaces do not submit redundant shadow draws, and
each surface has an authored distance budget.

Eye materials additionally serialize `pupil_min_radius`,
`pupil_max_radius`, and `pupil_adaptation_speed`. The packaged runtime derives
scene luminance from enabled lights and smoothly constricts or dilates every
`eye_iris` surface within those authored limits; this is evaluated in native
play rather than being a preview-only material parameter. Iris depth offsets
the authored radial texture from the tangent-space view direction, and limbus,
caustic, and pupil response are evaluated after that parallax lookup. Cornea
and tearline surfaces render in a late alpha-blended, depth-tested/no-depth-
write pass with Fresnel reflection and IOR-based environment refraction. The
renderer reports `transparent_draws` independently; these surfaces are also
excluded from redundant character shadow submissions.

Skin materials serialize `skin_primary_specular`,
`skin_secondary_specular`, and `skin_secondary_roughness`. The native skin
shader evaluates both microfacet lobes after subsurface/backscatter response,
allowing a broad skin highlight and a tighter oil layer to remain independently
art-directable in Garden, APIs, and packaged play.

### Groom runtime geometry

`TCEditorAPI.qualify_groom_runtime_geometry(asset_id)` distinguishes authored
curve counts from actual playable data. A runtime-qualified Groom must contain
finite point arrays for every strand group plus triangle geometry for each
configured card and mesh fallback. `cook_groom(...)` stores those arrays in the
`tech_connector.groom_runtime.v2` payload and records measured curve, point,
card-index, and mesh-index counts. Older counts-only assets remain editable and
cook with migration warnings, but return `geometry_complete: false` and cannot
serve as evidence of runtime hair playback. Dense geometry is stored once in
integrity-hashed little-endian binary streams (double-precision positions and
UVs, 32-bit indices) rather than duplicated as verbose JSON arrays;
`decode_groom_runtime_payload(...)` verifies and reconstructs those streams for
runtime loaders and tests.

`TCEditorAPI.create_runtime_groom_descriptor(asset_id, representation="auto")`
cooks a qualified asset and returns a row ready for `runtime_world.grooms`.
The scene compiler integrity-checks the cook and selects representations from
the cooked platform and quality: desktop High/Hero/Cinematic retains strands,
then switches to cards at 6 m and mesh at 20 m; medium or constrained
platforms start with cards and switch to mesh at 18 m; low tiers prefer mesh.
The native renderer applies both minimum and maximum draw distances to the
camera and shadow passes, preventing overlapping LOD draws. The compiler
materializes content-addressed OBJ geometry for
the hardened native mesh loader. Explicit strand mode converts each curve to a
width-preserving ribbon; card and mesh modes preserve authored triangles and
UVs. Generated geometry is reused across unchanged PIE launches, and incomplete
counts-only assets fail before packaging rather than silently rendering a cube.

Every simulated strand group emits its own native `GROOMSIM` contract and
strand mesh for the near LOD, preserving its solver, stiffness, damping,
gravity, displacement limit, representative guide tip, and collision state.
An authored `simulation.cluster_count` from 1 through 8 spatially partitions
the group's curve roots at cook time, giving bangs, long hair, tails, and fur
regions independent guide-proxy motion without allocating curve state during
play. Clusters are balanced and deterministic; they inherit the group's solver
settings and receive their own animated root-skin subset.
`TCEditorAPI.configure_groom_simulation(asset_id, group_name, ...)` updates the
group transactionally, validates solver limits and cluster count before saving,
and returns the measured runtime batch summary for prompt and editor feedback.
Non-simulated strand groups remain combined, while card and mesh LODs remain
shared to avoid multiplying distant draw calls. Packaging caps the result at
16 bounded strand batches. `create_runtime_groom_descriptor(...)` exposes bounded
`gravity_scale`, `maximum_displacement`, and `collision_radius` overrides.
Packaged play evaluates a fixed-size spring state from attachment acceleration;
the vertex shader applies the result with squared root-to-tip weighting, so
roots remain pinned and no strand vertex buffer is rebuilt or uploaded each
frame. Current and previous displacements feed motion vectors and every shadow
path. Cards and mesh LODs remain static. Runtime profiles report
`groom_simulation_ms`, `groom_simulated_entities`, and
`groom_collision_corrections`. Profiles also expose the load-stable
`groom_collision_sdf_fields` and `groom_collision_sdf_bytes`, making accidental
per-cluster field duplication visible in automated soaks. The collision radius is an inexpensive bounded
root-shell guard.

`project_groom_binding(..., root_joint_weights=[...])` can additionally store
one normalized animated-joint map per projected root. During packaging, strand
ribbon vertices inherit their curve root's weights and are emitted as ordinary
native skin sidecars. The generated Groom uses the character skeleton's
inverse-bind palette and the existing GPU skinning path before root-to-tip
secondary motion is applied. Invalid, missing, non-normalized, or unknown-joint
maps fail packaging; they never silently fall back to a rigid scalp. Cards and
mesh LODs retain rigid attachment unless they have their own authored skinning.

The descriptor also accepts up to 16 bounded `collision_spheres`. Each sphere
may name a skeleton joint and provide a joint-local center and radius. Native
play transforms those proxies from the current animated joint pose and projects
each simulated group's representative guide tip outside them while removing inward
velocity. This is deterministic, allocation-free guide-proxy collision suited
to head, neck, shoulders, and simple accessories.

The descriptor can also carry up to four sampled `collision_sdfs`. Each field
defines a joint-local center, positive half extents, 2–32 samples per axis, and
at most 32,768 finite signed-distance samples. Packaging writes a
content-addressed float32 sidecar; spatial Groom clusters that use the same
field share one immutable native sample array instead of duplicating it. Native
play performs bounded trilinear sampling and finite-difference gradient
projection at each cluster's representative guide tip. Sampling creates no
per-frame containers and follows the current joint transform. This adds
arbitrary sampled collision volumes for head, shoulders, clothing, and props,
but remains cluster-guide collision—not a claim that every strand vertex is a
separate SDF particle.

Default-character assembly preserves the FBX's authored per-corner UV seams and
tiled coordinates. When a seam requires multiple render vertices, the cooker
remaps the original sparse skin influences to every expanded vertex before
writing the runtime binding. Procedural eye/cornea projection and generated
tearline UVs remain intentionally separate. Qualification metadata reports the
number of source meshes and runtime vertices using authored UVs.

## AI-assisted FX authoring (`TCEditorAPI`)

AI FX uses the normal Effect System asset format and its existing emitter,
module, renderer, event, data-channel, scalability, compiler, and profiler
tools. It does not create an opaque model-only particle format.

- `preview_ai_effect(asset_id, prompt, platform=..., quality=..., seed=...)`
  returns a non-mutating structured proposal containing the exact properties,
  graph-level changes, design decisions, validation diagnostics, and cost.
- `apply_ai_effect(asset_id, proposal)` applies only a validated, in-budget
  proposal and rejects it when the asset changed after preview. Failed applies
  roll back atomically.
- `undo_ai_effect(asset_id, receipt)` restores the exact pre-apply properties
  unless a newer edit would be overwritten.
- `create_ai_effect(name, prompt, ...)` creates a normal editable Effect System
  and runs the same preview/validation/apply path.
- `preview_ai_effect_media(asset_id, prompt, ...)` plans non-mutating native
  flipbook, texture, mesh, material, and audio generation with provenance and
  disk estimates.
- `generate_ai_effect_media(asset_id, proposal)` generates real PNG, OBJ, native
  material, and WAV sources; imports them through the asset database; validates
  them; and wires normal asset references into the emitter graph.
- `undo_ai_effect_media(asset_id, receipt)` restores the previous graph without
  destructively deleting recoverable generated source assets.

The Effect System editor exposes this as the **AI Create** page. Applying a
preview stages it in the standard editor session, so emitter-stack inspection,
viewport playback, Save, Undo, cooking, and profiling remain authoritative.
**Preview Native Media** and **Generate Media Assets** expose the referenced-asset
workflow without embedding opaque generated blobs in an Effect System.

## Character damage, hit reactions, and gore (`TCEditorAPI`)

Combat uses one authoritative hit receipt for editor previews, prompt actions,
and native runtime graphs. Gameplay damage and optional presentation are kept
separate so accessibility or age-rating settings never change game balance.

- `create_combat_damage_profile(name, ...)` creates a safe humanoid profile
  with head, torso, arm, and leg zones. Dismemberment starts disabled.
- `configure_combat_body_zone(profile_asset_id, zone_id, ...)` edits one zone
  without replacing other mappings. Enabling severing requires valid detached
  mesh and wound-cap assets.
- `set_combat_gore_mode(profile_asset_id, gore_mode)` selects `none`, `reduced`,
  or `full`; the selected mode affects presentation only.
- `preview_combat_hit(profile_asset_id, hit=..., base_damage=...)` returns the
  authoritative damage receipt plus the bounded FX/audio/reaction presentation
  plan that would be used for the hit.
- Runtime graph operation `combat.resolve_hit` accepts attacker, target, damage,
  body-zone, armor/reaction/sever thresholds, gore mode, and an idempotent trace
  ID. Duplicate hit IDs cannot apply damage twice.
- `combat.melee_sweep` performs a bounded, visibility-tested capsule-style arc
  against multiple targets; `combat.fire_penetrating_hitscan` applies
  material-thickness resistance and retained damage across bounded penetrations.
- `combat.detach_body_zone` hides an explicitly authored skinned zone, creates a
  physics-driven detached mesh and wound cap, and enforces count/lifetime pools.
  `combat.restore_body_zones` restores the source renderable transactionally and
  is also invoked automatically when a player respawns.
- `ai.react_to_damage` consumes the same damage stimulus and deterministically
  selects retaliate, seek-cover, or flee behavior with bounded memory.

Presentation plans can spawn impact FX/audio, drive directional hit reactions,
request knockdown or death reactions, and—only when fully configured—hide a body
zone, attach its wound cap, and spawn a lifetime- and count-bounded detached
part. Missing presentation assets never alter the health result.

### `APIResult`

- `ok`: `True` when the call succeeded.
- `result`: Call-specific return payload.
- `error`: Error text when `ok` is `False`.
- `entitlement`: Verified license/tier metadata used for the call.
- `provenance`: Transparent usage marker generated for the call.

## Provenance

API calls can stamp transparent project provenance in:

```text
.tech_connector/provenance.json
```

The provenance record includes license tier, hashed account/license identifiers,
operation name, no-resale flags, no-AI-training flags, and official-API-required
flags. It does not include raw emails, secrets, or private tokens.

## Policy

This is the authorized path for programmatic function calls. Copying,
extracting, wrapping, reimplementing, training on, or building competing systems
from Tech Connector source, docs, prompts, traces, signatures, or call plans is
not permitted by the license.
# Imported static-mesh runtime

Imported `tc.static_mesh` OBJ assets have a portable runtime path through
`inspect_static_mesh_runtime`, `cook_static_mesh_runtime`, and
`execute_static_mesh_runtime`. The decoder triangulates polygon faces, resolves
positive and negative OBJ indices, preserves UVs and authored normals, generates
missing vertex normals, calculates bounds, and supports deterministic triangle
ray queries. Static-mesh runtime readiness is gated by the content-production
qualification receipt.

# UI document runtime

`execute_ui_document` evaluates responsive `tc.ui_document` assets as a runtime
frame. It emits deterministic render commands, resolves live text bindings,
maintains accessible keyboard/gamepad focus order, and reports pointer or focused
button activation events. `cook_ui_document` produces a runtime-qualified layout
artifact after hierarchy, dependency, safe-area, and accessibility validation.

# Portable video runtime

`inspect_video_runtime`, `cook_video_runtime`, and `execute_video_runtime`
provide deterministic animated GIF/APNG decode, frame timing, loop/clamp sampling,
and pixel inspection. Compressed movie containers such as MP4, MOV, WebM, MKV,
and AVI remain fail-closed unless a movie decoder backend is configured.

# Font runtime

`inspect_font_runtime`, `cook_font_runtime`, and `execute_font_runtime` load
TrueType/OpenType faces, expose real metrics, package source bytes deterministically,
and rasterize text with measurable coverage and advance. WOFF/WOFF2 sources remain
fail-closed until a web-font decoder is configured.

# Source-production readiness

DCC scenes and references, USD stages/layers, geometry/point/volume caches,
MaterialX packages, animation takes, variant sets, dependency manifests, and DCC
publish packages are classified as `production_ready` after provenance hashing,
deep validation, dependency-closure tracking, and deterministic source-manifest
cooking. This is intentionally distinct from `runtime_ready`.

## Self-maintenance and repair

The public Python API exposes incident capture, diagnosis, approved research,
approved repair execution, status, and isolated GitHub candidate staging through
the `maintenance_*` functions in `tech_connector.api`.

GitHub staging is optional and fail-closed. A candidate must come from approved
research for the same incident, is resolved to an exact commit, downloads in a
cancellable background worker, and remains inert under the maintenance state
directory. License, dependency, executable-file, activity, size, per-incident,
and retention checks run before any separate adoption decision. External clients
cannot finalize asynchronous repairs; only the matching internal worker event can
record success and train repair confidence.
