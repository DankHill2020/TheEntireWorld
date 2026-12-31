# Native host APIs

## Blender selected shape-key repair

The plan previews the mesh, selected vertices, reference key, existing target
keys, and requested blend samples before it edits anything.
`rigging.propagate_shape_key_basis` restores only the selected coordinates
from Basis. The follow-up `rigging.inspect_shape_key_propagation` temporarily
poses the existing keys to check evaluated geometry and restores their
values. That call still requires execution approval. It is not a safe read
to run during planning and does not save or create keys.

## Maya selected skin weight transfer

`rigging.preview_selected_skin_transfer` previews the exact selected
vertices of an existing target skin when no explicit indices are provided.
`rigging.transfer_selected_skin_weights` binds that preview to one undoable
weight edit. `rigging.inspect_selected_skin_transfer` independently re-reads
the selected rows and verifies the untouched rows, existing rig, influence
locks, source skin, selection, and frame. A plan review can show the bound
target vertex IDs before any weights are changed.

## Native editor chunk persistence rehearsal

`editor.preview_chunk_persistence` accepts a bounded tile scenario with a
player timeline, animal goal, static obstacle tiles, dated flood changes, and
a checkpoint tick. It reports the player's resident 3×3 window, offscreen
movement, visible and expiring trails, and whether resuming sparse serialized
state matches uninterrupted simulation. It does not render or write a level,
simulate flood propagation, or replace a shipping save system.

## Blender cross-object shape-key links

Use `animation.preview_shape_key_driver` with `source_object`,
`source_key`, `target_object`, and `target_key` to check the exact
relative shape keys. Pass the preview fingerprint as
`expected_context_fingerprint` to `animation.link_shape_key_driver`.
The link leaves the source slider manual and adds only one native value
driver to the destination. It refuses stale previews, shared shape-key
ownership, existing target drivers, and Shape Key Actions or NLA tracks.
`animation.inspect_shape_key_driver` checks the actual binding and the
current evaluated destination value without changing the sliders.
The isolated Blender 5.1.2 qualification separately changes the source at
five values and checks the resulting mesh deformation.

## Focused context and local planning

`scene.development_context` now uses the same context snapshots, freshness checks,
operation registry and SDK/MCP gateway for Maya and Blender. Maya reads exact
root-anchored node names or the current selection, UUID/reference ownership,
current namespace/time/units, authored scalar/string attributes (including rig
mapping/library metadata), connections, joint transforms and direct animation
times/values. Explicit `node.attribute` references can retrieve their owning
nodes before inference. Missing, ambiguous, unsupported and oversized reads are
reported rather than silently treated as complete evidence. No selection,
namespace, time, undo or scene settings are changed by these reads.

Maya context captures exact active vertex, edge, face and curve-CV indices with
their owning node and shape, rather than treating component strings as node
names. Selection is included in the existing freshness fingerprint. Node and
component reads share the same context/action system; no selection conversion
or geometry-position evaluation is performed. Each selection is bounded to 64
entries and each component entry to 4,096 elements. Unsupported component kinds
or larger selections require focused inspection instead of a partial binding.

Maya context does not fingerprint mesh topology, skin weights, animation tangent
shape/layers or evaluated deformation. Use the existing specialized inspectors
for those requirements. Blender context additionally reports armature hierarchy,
rest/local-pose revisions, related deform-group names and version-correct bone
selection in Object/Pose/Edit modes. Direct parent/modifier/constraint object
targets include bounded identity/world-transform summaries; changing one of
those transforms invalidates the selected object's preview. Dependent geometry
and transitive dependencies are not evaluated. Selected animation channels include their
actual current RNA values. The shared controller can bind an unambiguous single
selected channel/current integer-frame key request without inventing its value;
multi-channel and fractional-frame requests still need explicit planning.

The SDK/MCP operation catalog, planner and runtime validator reuse explicit
argument schemas. Wrappers without one can obtain types from their actual local
source annotations and literal catalog defaults, without importing vendor modules
or evaluating source. Unknown types remain unknown. The annotation cache is
bounded and keyed by file revision. This does not establish behavioral coverage
for a wrapper merely because its arguments are typed.

Local compact planning keeps host-specific context kinds and controller-owned
read budgets/session ports, retrieves a small batch of relevant installed API
schemas before inference, and retains existing wrapper signatures. Vendor search
handles common naming differences such as swap/flip and bone/armature;
preservation sentences remain task requirements without forcing unrelated
authoring tools into retrieval. Native paths remain discovery hints until live
reflection confirms them. Existing approval and result-validation gates apply.

On this installation, a `maxItems=2048` array bound prevented local grammar
compilation, while 1,024 compiled successfully. The compact transport omits
upper bounds above 1,024 from its decoder hints
and validates every returned plan against the **original** complete schema,
including the original upper bounds, before execution. Constants and user data
are preserved. This avoids falling back to unconstrained JSON for an entire
toolbox because one tool accepts up to 2,048 vertex indices. Repair feedback
contains concise findings instead of full grammar dumps and rejected code.
Already-blocked plans stop before redundant semantic verification/repair model
calls; successful candidates still undergo their normal alignment and native checks.

These changes are not general model-quality qualification: the active sourced
campaign records failed planning and rejected edits separately from actual
bridge execution and independent acceptance checks.

### Native script and repair evidence

Registered `script.run` descriptors expose optional `script_globals`: the exact
namespace supplied by that host adapter. The planner, SDK/MCP operation catalog
and validator share it. Optional `script_global_modules` maps aliases to real
module paths; for example Maya's `cmds` is `maya.cmds`, `om` is API 1.0 and
`om2` is API 2.0. Aliases are not importable top-level package names.
Static Python scope analysis rejects definitely missing
global bindings before dispatch. Unknown namespaces, dynamic namespace access,
star imports and oversized source disclose incomplete coverage; this check does
not prove API validity, execution order or behavior. Each call remains isolated.

An explicit retry of the same goal can include bounded `dcc_execution_failure`
context from the previous canonical execution receipt. It must match the current
host, port, scene and freshly inspected targets. Error locations and source
excerpts are diagnostic data, never permission, current object references or an
instruction to replay successful edits. Independent behavioral failures remain
distinct from transport completion. The original request, normal proposal
approval, freshness validation and execution gates still apply.

Live-host selection references are resolved through the host context adapter;
preserving Maya's selection does not require an editor-code attachment. Explicit
highlighted-code references retain editor ownership. Leading copy requests use
the shared host-action classifier. Literal binding does not turn qualifiers
such as “only the selected vertices” into native mesh names, or force a
whole-mesh transfer for a selected-component request. Registered-operation
availability and argument completeness are checked separately, including in
composed and deterministic fallback plans. The generated Maya skin setter has
explicit scalar/component argument types instead of accepting fictional wrapper
objects as native values.

Local model projection omits redundant transport metadata and controller-only
revision IDs while the controller retains the complete original evidence for
preflight. Requests explicitly asking for those IDs keep them in model context.
Long source already proven invalid is represented by a bounded error excerpt;
valid proposed source remains intact. Context that still exceeds the configured
window stops explicitly instead of truncating user requirements.

Native schema inspection includes a `return_contract` when the installed
docstring supplies `:rtype:`. Blender reflection additionally resolves RNA
properties absent from ordinary class attribute lookup. Exact property paths
can return `property_contract` with native type, read-only status, vector length,
enum identifiers and pointer/collection target type. Class inspection reports up
to 256 properties and an explicit completeness flag; enums are bounded to 64
identifiers with their own completeness flag. This is read-only declaration
evidence, not a creation or behavioral qualification. Development context reports
installed host versions and modifier/constraint `native_type` names to support
focused discovery without guessing API class names.

## Bridge-backed composed-build checks

### Maya skinning and deformation checks

Real character pose tests also accept exact rig transform channels via
`poses=[{"name":"elbow","controls":{"elbow_ctrl.rotateZ":70}}]`, using
current Maya units. Connected joints are not disconnected automatically.
No-motion controls fail the movement check instead of claiming a pose pass.
Weight fingerprints stream the full skin, so pose inspection and sparse repair
work on production meshes exceeding the full auto-bind solver's dense budget.

`rigging.preview_skin_repair` tests actual poses, identifies distorted edge
vertices, evaluates up to four local topology interpolation candidates, and
restores exact source weights. `rigging.repair_skin_from_poses` requires that
preview's context fingerprint and applies one native undoable edit. It preserves
locked influences and unscoped vertices, checks actual weight readback, reruns
poses, and rolls back on failure. The default requires every supplied pose to
pass; a partial improvement returns `ok=False, applied=False`. Stale previews,
invalid channels, ambiguous meshes, and oversized repair neighborhoods stop.
Local edits are limited to 2,048 vertices and two million neighborhood weight
values. Joint names and test poses must come from actual scene evidence.

The shared prompt controller keeps preview and apply as separate dependent
actions and supplies the fingerprint reference. Model-facing schemas never ask
the model to invent revision hashes. Explicit `poses=[...]` and vertex-index
arrays retain their values through the compact planning path. Operation argument
validation checks schema alternatives and dynamically named control values before
dispatch, while preserving canonical cross-action references.

Qualification used an isolated copy of the LJ character: 29,094 body vertices,
202 influences, plus hoodie and jogger deformation checks. A measured knee
stretch defect was repaired with exact undo/redo, lock preservation, untouched
vertex readback and injected-failure recovery. This does not establish general
anatomical quality, collision-free skinning, or complete elbow/shoulder repair.
Full weight audits surround the owned candidate transaction; internal pose trials
avoid repeatedly rereading the entire skin. Measured preview time fell from
18.6 seconds to about 4.1 seconds on that scene; timings depend on the character.

`rigging.auto_skinner` now resolves to the implemented
`maya_tools.Rigging.auto_skinner.auto_skin`, with matching typed arguments.
`rigging.preview_skin` computes the same candidate without writes;
`rigging.inspect_skin` independently reads actual weights in bounded chunks;
`rigging.test_skin_poses` temporarily poses explicit influence joints and restores
their rotations, selection, time, autokey, undo state and source fingerprint.
Pose tests are approval-required temporary mutations, not read-only queries.

`rigging.inspect_skin_topology(mesh_name)` compares evaluated geometry at
the skin input, the skin output, and the visible mesh without changing the
scene. Differences flag when visible vertex indices should not be assumed
to match the skin's component domain. Matching topology is not proof of an
unchanged component mapping. Use explicit `vertex_indices` with
`rigging.test_skin_poses` to report each sampled visible vertex's displacement
and whether it moved past the requested threshold.

Provide `mesh_name` and exact `influence_joints` or `root_joint`. The distance-to-bone
solver supports influence limits, deterministic topology smoothing, vertex subsets,
explicit region masks (`{vertices:[...], influences:[...]}`), and exact locked-weight
preservation. Existing weights require `overwrite_existing_weights=True` and must
be in their bind pose. A matching preview's context fingerprint is attached to its
later write by the shared controller; stale geometry, joints, locks, units or weights
stop the edit. Duplicate names, instanced meshes and ambiguous deformer stacks fail
before writes. The ordinary distance-mode `auto_skin_mesh` UI callable reuses this
implementation; specialist geodesic and learned-shoulder modes retain their adapters.

Bulk writes use a Maya-native undoable command. Failed edits restore the original
weights, and independent readback checks normalization, finite/nonnegative values,
influence counts and the computed candidate. NumPy is optional; bounded scalar
fallback is available. Solves are bounded to two million dense weight values,
200,000 vertices and 500,000 polygons; inspection streams weights rather than
retaining the complete matrix. Maya API internal centimeters are used consistently,
including when the UI uses meters. Pose inputs use the current Maya angular unit.

Example operation sequence through the existing SDK/MCP gateway:

```python
preview = api.dcc.maya.call("maya_tools.Rigging.auto_skinner.preview_auto_skin", kwargs={
    "mesh_name": "Sleeve", "influence_joints": ["Shoulder", "Elbow", "Wrist"],
    "max_influences": 3, "smooth_iterations": 2,
})
# Review the candidate and use its context_fingerprint for the approved write.
# Existing weights additionally require explicit overwrite_existing_weights.
```

The Maya 2023 rehearsal covered two nearby meshes with separate influence regions,
90-degree bends, exact undo/redo, locked weights, stale previews, injected post-write
failure recovery, unit changes, and refused connected/locked pose channels. A
10,304-vertex mesh solved/applied in 0.38 seconds and passed actual deformation checks.
Thirty repeated pose batches preserved weights, node counts and undo history, with
no pending command payloads. These are fixture timings, not production guarantees.
This remains distance-based skinning: edge distortion and movement tests do not
establish anatomical correctness, self-intersection freedom, facial quality or
production-character deformation parity.

### Complete compound requests

The compact wire format can carry controller-bound required actions in dependency
order, alongside optional model-proposed actions and context requests. Explicit
asset creation, declarations, assignment and distinct animation keys cannot be
silently dropped or collapsed into one operation. Repeated operations retain each
clause's own values. This uses the existing planner and ActionGraph executor;
native API discovery remains available for requirements beyond typed operations.
The coverage guard concerns proven explicit catalog clauses, not arbitrary language.
Boolean fast-path narrowing cannot hide component/material/input work in mixed
Unreal builds. A preview-only answer to a mutation request receives bounded repair
and remains blocked if no actual requested edit is produced.

Blender exposes `modeling.inspect_mesh` and `animation.inspect_key` through the same
operation registry, SDK and MCP facade used for edits. Mesh inspection reads identity,
transforms, topology counts and local bounds. Key inspection reads actual keys and
F-curve values from the object's active Action slot without moving the timeline.
It does not claim to evaluate NLA, drivers, constraints or final deformation.
Object preview fingerprints now include active Action keys/handles/interpolation and
constraint settings. A future-key edit invalidates an old preview; keys in another
object's slot do not. Primitive creation refuses duplicate names, restores selection,
and removes its own partial mesh if creation fails.

The planner retains verified absence of new objects/materials during pre-build reads,
keeps the namespaces separate, and checks that an explicitly requested named creation
was not omitted before applying partial edits. Post-build observations stay after edits.
Initial retrieval favors the relevant internal actions; the full offline/native API
remains discoverable when the focused tools do not cover the request. Invalid structured
output gets one bounded repair attempt under the existing total planning deadline.
Inspection-only plans never satisfy a requested edit.

GIMP's Python adapter returns both explicit `result` values and printed inspection
evidence, including `False` results. Capture namespaces are released after each call.
Reads honor a total deadline and an 8 MiB response cap, and explicit session binding
also applies to `execute_python`. Native GIMP file handles are available through the
existing structured API root `gi.repository.Gio`. Godot discovery validates its actual
editor identity; a different application's open JSON port cannot qualify it or receive
development commands. Godot responses also share one request deadline.

The same controller resolves exact object/material names from the maintained project
inventory before inference, retrieves their scoped live implementations, and binds
unambiguous native identities into tool arguments. Index keys are not host object names.
Request-local model context retains explicitly named assets and recorded dependencies;
aggregate/all-asset requests retain the broader inventory. Numeric animation frames do
not match viewport framing, and change/revise clauses retain their separate outcomes.
The API-discovery tool is explicitly read-only; it cannot execute or verify a build.
Unreal script failures that already contain a runner receipt are never replayed through
alternate dynamic-Python entry points, including failures in the submitted script's imports.

The procedural wall inspector also checks the material on evaluated polygons against
the actual style-switch surface, rather than trusting only the style control value.
Empty object/collection names are rejected before authoring.

On the isolated 2026-12-08 rehearsal, local qwen3.5:4b planned a Blender mesh/material/
two-key animation build in 9.9 s and executed it in 0.25 s on the latest retest. Revising
its shader and final key took 8.3 s to plan and 0.20 s to execute; independent native
reads confirmed unchanged object/material IDs and the preserved first key. A 12-node
editable procedural wall build took 8.3 s to plan; its height/style revision took 3.3 s
with a warm model. Both passed evaluated-geometry/material checks. A three-input Unreal Boolean
edit took 11.9 s to plan (cold load plus two corrections) and 0.35 s to execute with all
eight VM cases passing. A Maya skinned/animated proxy build took 6.2 s to plan. These are
specific functional rehearsals, not general quality or latency guarantees. A separate
26-step GIMP native transaction saved/reopened a layered image, passed 13 assertions in
0.45 s and preserved the original image IDs and foreground color; this GIMP run tests
native execution rather than model comprehension. Further complex local planning failures
must remain visible rather than being reported as host limitations or successes.

## Request outcomes and internal operations

The resolver preserves each requested development outcome. For example,
`create a mesh and rig it with controls` requires both modeling and rigging;
creating only the mesh does not complete the request.

For a single internal builder with a registered inspector, the shared planner
also binds omitted explicit parameters through the existing host prompt parser.
For example, "4 metres high, 60 cm thick, metal procedural wall" supplies literal
height, thickness and style values before independent readback checks are built.
Conflicting values fail before execution. This binding does not invent tools or
spread one object's dimensions across a multi-object workflow. Fully covered
typed requests use shorter planning instructions; uncovered outcomes and native
schema work retain the broader planning path.

For one fully covered inspected builder, explicit literal values also constrain
the decoder's existing typed argument schema. Coordinate triples are bound only
from an explicit path clause. Conflicting or negated values remain semantic
planning work; they are not forced into an edit. The controller retains the
canonical call format and independent inspectors. Small typed inputs use an
appropriately sized local context window; larger requirements still stop rather
than silently truncate when they exceed the configured window.
Wall inspection checks ordered curve coordinates as well as point count, so a
different path with the same number of points cannot satisfy the request.

The CPU-only Blender wall rehearsal completed in 64.6 seconds with qwen3.5:4b,
four CPU threads, a 4,096-token window and no GPU. The previous 92.9-second
measurement used two threads and an 8,192-token window. These runs vary both
planning input and resource settings, so they do not isolate a software-only
speedup. Prompt ingestion fell from 956 to 783 tokens. Cold local planning is
still a substantial latency; no model/configuration switch is made silently.

Use a matching internal operation for each covered stage. Keep uncovered
requirements in the workflow and inspect indexed wrappers or native API schemas
for those stages. A ranked API name is discovery evidence, not permission to
execute it or proof that it implements the requested behavior.

The same resolver is used by the prompt execution engine and the host MCP
gateway, including Unreal. Native fallback retains the original request,
selection captured at submission, prerequisites, and readback requirements.

### Verified literal planning and latency diagnostics

A registered operation may opt into `literal_planning` with a repository-owned
complete-request parser and a concrete target parameter. The first qualified
contract is new Blender procedural walls with an explicit name, material style,
height, thickness, and ordered coordinate path. The parser reports the spans it
consumed. Extra behavior, ambiguity, unsupported clauses, external Jira/task
requirements, and existing targets continue through generative planning.

This contract is recognized at the shared language/context entry point, so a
native modeling request is not relabeled as source-code generation and sent to
additional semantic or alignment models. It still builds the same canonical
ActionGraph, requires the same edit approval, and appends the registered native
inspector. `dcc_literal_planning_enabled=false` retains generative planning for
measurement or troubleshooting; the selected model/provider is unchanged.

`scene.development_context(allow_missing=True)` can bind an explicitly absent
named target to its actual scene/session. If that target appears, the scene
changes, or the session restarts before Apply, the shared preflight rejects the
proposal. Missing connections report their prerequisite without spending a
model call. Default context inspection still treats missing targets as errors.

With an already running Blender 5.1 test session, five literal previews measured
0.090 seconds initially and a 0.042-second median for the remaining previews.
The complete language/context/planning/understanding-validation chain measured
0.182 seconds and subsequently passed native execution and property readbacks.
The normal `RequestEngine.process` route through the actual review dispatcher
measured 0.720 seconds initially and 0.251/0.235 seconds on repeats, with zero
inference calls. Its unchanged reviewed graph passed native execution; without
approval it stopped at `approval_required`. A pure scene graph with a bound
context snapshot does not require an unrelated source project/index, while
mixed scene/file graphs retain those project prerequisites.
Application startup is excluded. This wall-creation contract has live mutation
qualification; these are not arbitrary-task latency claims.

Two identical frozen synthetic planning requests containing only public tool
metadata were also sent through the Codex account model `gpt-6.1-sol`. Requested
low effort took 8.719 seconds and requested high effort took 9.259 seconds; both
preserved the exact requested parameters. These measure model-call wall time,
including client startup, with no host edits. They are not a Ludus benchmark or
a matched-model comparison with the CPU-only Qwen run above.

`planning_result.planning_timing` exposes preparation, model-call wall time,
finalization, cache hits, and the chosen planning path. Full chat context also
adds `context_total_ms` and `context_pipeline_overhead_ms`. When the provider
reports them, inference records include model loading, prompt ingestion,
generation, first-token latency, and throughput. Missing provider measurements
remain absent. Reading these metrics does not consume the existing UI
diagnostics. JSON-returning bridge tools now expose decoded object/array
results consistently through the MCP facade, including double-encoded tools.

### Context collection and bridge round trips

Context expansion deduplicates equivalent reads before applying its six-read
budget (with the existing additional native-schema allowance). Different
session ports, missing-target policies, queries and selected-object reads remain
distinct. Compatible named-object reads share one development-context collector
call, retaining their combined character budget up to the collector's 48,000
character and 25-target limits. This is request-local scheduling, not a live
scene cache. The executor still rereads the captured scene/session fingerprint
before applying an edit.

Native signature reads bind once per host/session and inspect up to sixteen
paths in one bridge command within the existing eight-second context expansion
budget. Every path remains restricted to the host's approved native namespaces;
inspection does not invoke the inspected callable. Missing paths return
individual failures, while incomplete, duplicate or wrong-path host evidence
cannot populate the signature cache. The existing facade-instance signature
cache is scoped by session port and cleared when selecting a session. An
explicit session never borrows the foreground session of a different host.

The SDK and host MCPs share this implementation:

```python
schemas = api.dcc.native_schemas("blender", [
    "bpy.data.meshes.new", "bpy.data.objects.new", "bpy.data.materials.new",
], session_port=24525)
# Same operation through a selected host namespace:
schemas = api.dcc.blender.native_schemas(["bpy.context.view_layer.update"], session_port=24525)
```

The MCP tool is `<host>_native_api_schemas(paths, timeout=20)`, annotated read-only.
Its receipt reports per-path results, actual schema-command `bridge_round_trips`
and `cache_hits`; discovery/binding is separate from that command count.
`planning_timing.context_retrieval` reports requested/coalesced/scheduled reads,
schema session bindings, schema-command round trips and scene collector reads
for context expansion. It does not count every collector used elsewhere in the
planning or execution pipeline.

An isolated background Blender 5.1 rehearsal read four real native definitions
in four separate commands (76.7 ms), then one batch (30.6 ms). The resulting
definitions were identical, and repeating the batch used zero bridge commands.
No model call, scene edit, UI takeover or production session was involved.
These are small lookup measurements, not full-workflow speed/parity evidence.
Unreal already collects bounded asset references and dependencies through its
existing development-context collector; this change reuses that architecture
and does not claim a continuously synchronized whole-project model.

### Continuously updated project context

`continuous_project_context_service` coordinates one bounded background worker
across bridge sessions and the native engine. Desktop bridge discovery starts
observation away from the UI thread; SDK/MCP callers can also start/read/stop it.
The default interval is two seconds, with 128 inventory records per bridge
batch. Large catalogs take multiple polls. Catalog revisions restart a scan if
ordering changes; deletions are applied only after a complete coherent cycle.
Session/process and scene/project identity changes discard the previous view.
Disconnects use bounded retry backoff and stale evidence is withheld from the
planner. An edit invalidates discovery context, including an in-flight refresh
that began before that edit completed.

The worker updates the existing DCC intelligence semantic entities and
relationships, replaces obsolete dependencies and retires old scene records.
It does not append poll histories, create a parallel index, load a model or
start a renderer. Connections are closed after writes. Bounds are 5,000 assets
and 5 MiB of encoded records per session, 16 sessions and 16 MiB total; inactive
sessions expire after 30 minutes. These are encoded payload budgets rather than
process-RSS guarantees. Capacity failures are explicit; they do not qualify an
incomplete inventory as a complete project. Shutdown does not wait on a host
command indefinitely.

Blender inventories objects, materials, node groups, meshes, armatures and
actions with their declared relationships, without evaluating project meshes.
Up to two watched targets additionally refresh their node-graph fingerprints.
Unreal reuses the semantic asset-registry collector and follows focused
Blueprint/animation implementations, including unsaved changes. Other hosts
reuse their existing session/scene query bridge and report inventory-only
coverage; specialist dependency coverage still requires their host adapters and
live qualification. The native engine reads its canonical asset revisions and
dependencies using a single read-only SQLite snapshot, without opening an editor.

The planner receives relevant, bounded inventory hints, with native names kept
distinct from index keys. Hints never authorize edits. Exact object, material
and Blueprint context remains independently bound and rechecked before Apply.
Material bindings have their own namespace and cannot be satisfied by an
object with the same name. Poll-age telemetry is excluded from model inputs
and planning cache keys; identities, revisions and fingerprints remain in the
key, so a changed asset invalidates reuse.

```python
view = api.project_context(host="blender", session_port=7021, refresh=True)
view = api.dcc.unreal.project_context("BP_Player", session_port=12347)
view = api.project_context(host="tech_connector", refresh=True)
api.dcc.blender.project_context(session_port=7021, stop=True)
```

The host MCP tool is `<host>_project_context(query="", refresh=False, stop=False)`.
Select the target session first. The composite MCP overlay also accepts
`session_port`. `continuous_project_context_enabled=false` disables automatic
desktop/planner observation; explicit SDK/MCP observation remains available.
Readiness, coverage, age, encoded size, poll duration and errors are reported
without making an LLM request.

Multi-asset retrieval retains relevant operation families within its small
budget. Sentence boundaries preserve decimal values and each registered
builder's literal parameters are bound to its own request clause. New-asset
creation does not receive an unrelated graph-editing toolbox by default.
Compact responses retain canonical argument types and are validated locally,
even if a provider ignores its structured-output schema. Blender material
builders/assignments have independent color and evaluated-surface readbacks;
procedural wall assignments update the owned Geometry Nodes surface and copy
shared node groups before changing them. Unrelated artist graphs are protected.

### Shared planning across hosts

All twelve supported host scopes (the eleven external MCP/bridge hosts and
Tech Connector's native engine) use the same plan-first path for host actions.
The initial host/action scope is explicitly provisional. The selected planning
model interprets the whole request with bounded API/context evidence, rather
than paying for a separate semantic-model pass first. Source-file edits,
explanation-only requests, explicit no-execution requests and cross-host
workflows retain their established specialized contracts. The setting
`dcc_plan_first_enabled=false` restores the earlier interpretation path.

API evidence is collected for every supported host. The native engine uses
its existing editor operation registry. Explicit application names override a
different foreground application hint; its cached target names and session
port cannot be reused for the requested host. Application settings (including
the selected model and GPU options) reach the shared planner unchanged.

`resolve_universal_api_request(..., progressive=True)` and
`HostMcpFacade.resolve_api_request(..., progressive=True)` defer expensive
wrapper/vendor-reference searches while a registered candidate covers a stage.
`deferred_layers` and `deferred_is_not_missing` distinguish deferred discovery
from missing capability. Uncovered outcomes reopen those layers; callers can
retain the complete original lookup with `progressive=False` (the API default).
`coverage.indexed_tools_loaded=false` and `indexed_tool_count=null` mean the
wrapper inventory was not loaded or counted.

Any registered read operation can also use the schema compiler with its exact
key, callable or label and a JSON argument object, for example:

```text
In Houdini, run scene.list with {"network":"/obj"}
In Blender, query scene.development_context with {"targets":[],"max_chars":8000}
```

The entire request must match. Unknown parameters, missing required parameters,
duplicate JSON keys, non-finite values, additional prose and external task or
attachment requirements cannot be discarded. Query results are deliverables,
not a reason to replan an unrequested edit. A live Blender request reached the
normal review path in 0.530 seconds, then executed through the bound bridge
with zero inference attempts and no edit approval requirement.

For inspected creation operations, metadata identifies target parameters that
can be prefetched once before inference. When all required arguments are
literal and native context already proves the target absent, structured
decoding offers the creation operation rather than a redundant pre-inspection;
the model can still request exact missing native schemas. Final inspectors are
appended by the same controller. Read-only plans cannot complete edit requests,
and a scoped plan cannot change the requested host. Native schemas, unknown
relationships and complex requirement alignment may still require additional
bounded calls; there is no unconditional one-call guarantee.

Configured native MCP evidence reaches the model intact. A validated sequence
retains every planned MCP call and its arguments; tool annotations determine
read-only versus approval-required actions. Undiscovered tool names and changed
servers block the plan rather than silently selecting another tool.

Local inference defaults to Ollama's automatic GPU placement. `ollama_num_gpu=0`
is an explicit CPU override; other configured layer counts request offload.
Inference telemetry exposes `accelerator_policy` and, when supplied,
`requested_gpu_layers`. These report the requested policy, not fabricated actual
GPU residency. Large tasks should use coherent development parts and native
transaction batches, not a separate model call for every low-level operation.
An isolated Qwen 3.5 4B retest, with the literal compiler disabled and eight
layers offloaded, planned in 42.842 seconds using one model call. Native build
and independent inspections passed. Loading took 7.307 seconds, prompt
ingestion 1.673 seconds and generation 33.471 seconds (195 output tokens).
This was partial GPU offload under concurrent application load, not a full-GPU
benchmark. The temporary runner was unloaded after testing; saved user GPU
settings were not changed.
Hardware contention and model capability remain limits; the cross-host tests
are contract/routing evidence, not a live vendor/version qualification matrix.

### Compact local planning protocol

The shared local planner now uses `dcc_compact_planning_enabled=true` by
default when concrete operation schemas are available. The private model wire
returns tool IDs and unresolved arguments, for example `{"calls":[{"op":"t0"}]}`.
The controller restores the host, actual operation key, verified literal
arguments, labels and normal plan structure, then uses the existing validation,
registered inspectors, review, approval and stale-context preflight. This is a
codec over the canonical plan, not a parallel planner or executor. Public API
results remain `function_calls` and `context_requests`.

The codec applies across host registries and schema-backed native MCP tools.
MCP server/tool names and permissions come from discovered descriptors. Complex
MCP reference grammars and missing tool schemas retain the full protocol.
Cloud planning is unchanged. Setting `dcc_compact_planning_enabled=false`
restores the full local wire format for comparison or troubleshooting.

Original request text, Jira requirements, scene evidence, native transaction
references, rollback grammar and development acceptance bindings are retained.
Unknown IDs, host changes, fixed-value overrides, empty completion and unknown
arguments are rejected. Missing information can still request native APIs beyond
the typed catalog. Unresolved context blocks a partial edit. Stable instructions
and tool definitions precede changing request/context data for prefix reuse.
`planning_wire_protocol` and per-call `wire_protocol` identify the protocol in
existing planning diagnostics.

The earlier 42.842-second partial-offload sample generated 195 output tokens.
With the same model and eight requested GPU layers, the compact retest generated
17–19 tokens and planned in 9.493 seconds cold and 3.972 seconds warm. Under
automatic placement, actual Ollama residency reported the model entirely in
VRAM: planning took 6.025 seconds cold and 1.149 seconds warm. A separate natural
wording case requiring the model to interpret “four metres” and “half a metre”
planned in 1.416 seconds (35 tokens). All five builds passed native execution
and independent inspection; unapproved graphs stopped before mutation.

These are isolated Blender task measurements, excluding application startup and
host execution time. GPU contention changed between runs, so they are not a
controlled hardware comparison or arbitrary-task guarantee. Requests needing
new code, graph bodies, missing schemas or complex reasoning still generate
more data. Existing warm/idle model policies and automatic GPU settings are
preserved; the benchmark unloaded its owned runner afterward.

## Carry verified development improvements across hosts

The current Unreal development-context work is the first live proving ground,
not a separate architecture for Unreal. After its rebuilt bridge is loaded and
the full prompt-to-edit rehearsal passes, carry the verified behavior into the
existing integrations and Tech Connector's native engine/DCC. Keep the shared
planner, ActionGraph executor, API gateway, vendor indexes and working bridges.
Use the same capability and permission checks for local and cloud models.

Each host adapter must supply the information its development tasks actually
need: the active project/document and session, stable target identities,
selection captured at submission, existing implementation and relevant
dependencies. Request exact implementation details on demand rather than load
whole projects. This means Blueprint pins and inherited owners in Unreal;
objects, modifiers, node sockets and rig relationships in Blender; DAG/DG
connections and user-defined rig mappings in Maya; node parameters, wires and
cook errors in Houdini; and the equivalent native state in other packages.
Do not treat those different native structures as interchangeable.

Apply these checks before qualifying the improvement on another host:

1. A normal prompt resolves the intended existing target, including references
   such as "this" and "the selected object". An ambiguous name or session needs
   clarification; an unrelated selection must not replace an explicit target.
2. The planner receives exact callable signatures, argument types, node/socket
   details and applicable prerequisites. A missing inspection capability is
   reported for repair instead of guessed or repeatedly sent to the model.
3. The proposed edit reuses the existing implementation where appropriate and
   stays bound to its inspected session and targets. A changed project, deleted
   target or changed implementation requires refreshed evidence before editing.
4. Mutation follows the existing review/permission policy. Failure recovery
   restores the declared affected state and verifies it, or explicitly reports
   incomplete recovery. Cancelling a transaction or invoking global undo is
   not accepted as proof that unrelated user work was preserved.
5. Independent native readback verifies the requested behavior. Include real
   construction, modification, repeat execution, deliberate failure/recovery
   and stale-context cases, not just imports/exports or asset-existence checks.
6. Record context latency, planning/execution time and resource use. Keep
   inspection bounded, release retained host objects and clean owned temporary
   assets. Avoid editor focus changes, modal dialogs and heavy UI-thread work.

Qualification is per host/version and workflow. Shared regression tests can
prove the common contracts; they cannot qualify a package's live behavior.
An unavailable application retains offline API discovery and an explicit
unqualified live status. The Unreal plugin has now passed a full build and two
sequential cloud-generated edits through a separate background Unreal bridge.
The tests exercised four- and eight-case Boolean gates in the Blueprint VM,
repeat execution, stale-context rejection and explicit graph rollback. This
qualifies those component workflows; the interactive user editor still needs
the updated module installed/reloaded, and world-dependent gameplay remains
a separate qualification.

### Maya rigging and animation rehearsal

Maya 2023 has now been exercised through its existing authenticated bridge in an
isolated standalone session. Native transactions built a three-joint skinned
mesh, an animated curve control with an orientation constraint, revised a key,
and authored a connected standard-surface/noise/bump material. Actual joint and
deformed-vertex readbacks verified the pose; a deliberate failed check restored
the prior control state. This is execution evidence for those workflows, not
qualification of every Maya rig or deformation technique.

A CPU local-model prompt also created an 18-joint animated test proxy and passed
seven independent hierarchy, skin-normalization, frame-range, root-motion and
material checks through the shared ActionGraph. The registered builder and
inspector now publish primitive argument types. Duplicate prefixes and invalid
frame/travel inputs stop before creating scene content. Read-only Maya query
commands are recognized for compensation; a model's `read_only` label alone
cannot authorize replay of a mutation.

Registered inspections may declare parameter-bound `checks` and fixed
`assertions`, such as `{"parity_checks.joint hierarchy": {"equals": true}}`.
Assertions evaluate actual inspector output. Create-once builders receive those
checks without being granted automatic repeat/recovery permission. Only a
registered idempotent builder can supply an `inspection_source_calls` recovery
binding. A failed explicit session selection remains bound to the requested
port, preventing fallback to another open scene.

### First Blender context adapter

Blender exposes `scene.development_context` through the same UI/API/MCP
operation registry. It reads explicit object names or current selection,
session/scene identity, transforms, modifier controls, base mesh topology and
positions, curve control points, material bindings, and actual node/socket
types, defaults and links. It does not change selection, save, compile or render.
Fingerprints cover those declared fields, not animation, skin weights, UVs,
evaluated deformation or every external dependency. Specialized workflows must
request the missing native details rather than assume full-scene coverage.

The initial wire budget is 14,000 characters. Large graphs retain revision
fingerprints but disclose only inventories; request `max_chars=48000` for full
graph details before rewiring. Excessive reads return an explicit limitation.
Only successful context with stable native identities can supply the trusted
`dcc_context_snapshots` carried into the shared ActionGraph preflight. Scene
changes, restarted sessions, deleted/replaced targets and changed inspected
fields require a new proposal. Model-authored snapshots are discarded.

Live Blender qualification currently covers a curve-driven procedural wall,
control/path/shader changes, and stale-plan rejection through the shared engine.
One local-model request also built and independently inspected an editable wall
after deterministic literal binding repaired omitted dimensions/style. This is
a combined model-and-validator result, not evidence that the small local model
can reliably plan arbitrary work unaided or deliver cloud-like response times.
Other packages retain their working bridges and offline API discovery; their
equivalent context adapters and live workflow qualification are still pending.

Blender exposes `modeling.create_procedural_wall` through
`blender_tools.procedural.create_procedural_wall_json`. It supports a Bezier
path, height, thickness, corner radius, and stone/metal style. Updating an
existing owned wall preserves controls and the edited path when omitted.

Tech Connector's wrapper and source counts describe code shipped with Tech Connector.
They do **not** count the commands and classes installed by Maya or Unreal. Use
this page to find the native API, learn the call form, and open the vendor's
complete versioned reference. The examples below are starting points, not a
claim that every native object can cross the Tech Connector bridge.

## Inspect capability and workflow proof together

Use the unified manifest when deciding whether a host feature is merely
documented, callable, described by a safe workflow, independently verified, or
fully qualified on the current installation:

```python
manifest = api.dcc.capabilities()
maya = manifest["hosts"]["maya"]

print(maya["official_references"])
print(maya["access"])
print(maya["typed_operations"])
print(maya["workflows"])
print(maya["readiness"])

# The same view is available per host.
maya_only = api.dcc.maya.capabilities()
maya_workflows = api.dcc.maya.workflows()
maya_offline_proof = api.dcc.maya.offline_qualification()
```

Every supported creative host has a versioned production-workflow contract.
Mutating workflows require explicit confirmation. A workflow is counted as
independently verified only when its integrity-bound receipt matches the exact
workflow version and passes separate operation readback, artifact readback,
and declared parity checks. Official documentation and API callability never
become a production-readiness claim on their own.

When a vendor application is unavailable, `api.dcc.offline_qualification()`
tests all eleven integrations against the bundled official API snapshot,
trusted vendor URLs, bridge routes, typed schemas, workflow versions,
permission gates, and independent readback contracts. Its evidence class is
`offline_official_api_contract` and `live_host_claim` is always false.

## Search the same index in Tech Connector

The desktop guide's search field and the Python API use the bundled, offline
vendor-name index. Search results open the original vendor documentation.
They are labeled as references, not executable pipeline functions.
Lookup prepares one in-memory search view of the loaded snapshot, grouped by
host. Names and metadata are case-insensitive. Repeated queries reuse a bounded
cache, returned records are independent copies, and replacing the loaded entry
snapshot invalidates the prepared view. This does not rebuild the vendor index
or require an open application. SDK acronym boundaries such as `MMatrix`,
`FBModel`, and `UVMap` are recognized during natural-language retrieval; the
original request and exact native identifiers remain unchanged.
Local wrapper discovery reuses declaration line numbers within each discovery
pass, avoiding repeated reads of the same source file for every function. It
does not retain that source text across passes; later passes still consult the
existing symbol extractor's file and dependency revision checks.

```python
from tech_connector.api import create_api

api = create_api(project_root="C:/your-project")
found = api.dcc.reference_search("selection", host="maya", limit=20)
for item in found["results"]:
    print(item["name"], item["version"], item["url"])
```

The index reflects a documentation snapshot. Use `api.dcc.native_catalog` in
a connected host to inspect what is installed and callable there.

## Find the complete API in a connected host

### Verified multi-step development

Native discovery and transactions also support the public helper modules used
by real production scripts. Blender includes `bmesh`, `mathutils`, `bpy_extras`,
`aud`, `bl_math`, `blf`, `freestyle`, `gpu`, `gpu_extras`, `idprop`, and `imbuf`
alongside `bpy`. Maya includes `maya.mel` and the legacy `maya.OpenMaya*`
modules alongside `maya.cmds` and API 2.0. Modules are inspected on demand;
their presence and behavior still depend on the installed host version.

For example, inspect `bmesh.ops.bevel` before building editable geometry, or
`maya.mel.eval` when an installed plug-in exposes commands through MEL.
Evaluating MEL remains approval-required native execution, even if a caller
labels it read-only. Catalog/schema responses carry explicit transport status
so words such as "error" in valid vendor documentation do not become execution
failures. Batched discovery still reports unavailable members individually.

The request planner can compose `execute_dcc` actions with
`operation="native_api.transaction"`. Missing native schemas are gathered
before execution, matched to one host session, and followed by a bounded
replan. A discovery-only development plan is explicitly incomplete rather
than reported as successful work. All planned actions survive the handoff to
the action graph. Registered background operations reuse the existing pipeline
runtime and do not require a foreground desktop window.

Reviewed local action graphs use the existing local script approval policy.
Explicit installation denials remain effective, including
`dcc_native_transactions_enabled=false`. External MCP clients retain the
installation opt-in described below. No model can grant its own approval.

`api.dcc.blender.run_native_transaction(steps, approved=True, session_port=7021)`
and the equivalent host MCP tool share one executor. The installation's
`TECH_CONNECTOR_MCP_ALLOW_MUTATION` and `TECH_CONNECTOR_MCP_ALLOW_RAW_EXECUTION`
policies remain required for Python transactions. Binding `session_port`
prevents a workflow from silently targeting another open host session.

Each step supports `call`, `call_method`, `get`, `set`, or `check`. Retain a
native object with `id`; use `target_ref` or nested `{"$ref": "earlier_id"}`
to reuse it without serializing it into the model context. Invalid forward or
self references, malformed arguments, non-finite values, and unsupported API
roots are rejected before host execution.

For nested properties, `get`, `set` and `call_method` accept `member_path`
instead of `member`, relative to their retained target. For example, after
looking up a Blender armature object, `member_path='data.bones["Fore.L"].use_deform'`
reads or writes the actual data bone's flag without additional collection
lookup calls. Development context supplies each observed bone's native owner
path and type, including the distinction between EditBone, Bone and PoseBone.
Paths support public attributes and literal collection names/indices only;
calls, expressions, private attributes, negative indices, and paths longer
than 1,024 characters or 16 segments are rejected before execution. Paths
are parsed into fixed lookup steps, never evaluated as Python source.
Property rollback retains the resolved native owner and key, so later name
changes cannot redirect restoration. A missing property is rejected before
the write. The existing approval and session-freshness policies still apply.

Automatic property snapshots copy plain Python containers recursively, native
Blender RNA arrays and ID-property contents by value, and authenticated
`mathutils` value types. Blender object/datablock references retain their
original identity. The interpreter never calls an arbitrary value's `copy()`:
in particular, a property snapshot must not create a Blender datablock through
`ID.copy()`. Snapshot preparation is bounded to eight nested levels and 65,536
value components per transaction, including container nodes. An exhausted
budget rejects the write before invoking its setter or compensation.

Blender transform edits also snapshot the object's or pose bone's stored
rotation representations and other coupled authoring channels. Child Of
constraint edits retain both `inverse_matrix` and `set_inverse_pending`.
Retained RNA-array references and component edits share the owning property's
snapshot. This covers these known coupled setters; it is not a general
snapshot of every side effect in every host. Unknown value types require
explicit compensation or a reviewed native script. Explicit compensation for
an unsupported snapshot remains `compensated_unverified`, even if its calls
return successfully.

The compact planner can also select observed properties by opaque
IDs. This is a private wire representation of `native_api.transaction`, not
another executor or permission path. Coverage includes Blender bone Boolean
properties declared writable by live RNA and inspected object world matrices,
including direct modifier/constraint/parent references. World matrices on
locked, constrained, animated, linked or overridden objects are read-only
sources in this compact path; explicit native authoring remains available.
`changes=[{property:destination_ID, copy_from:source_ID}]` copies the original
observed value from a compatible source without making the model serialize
the matrix. All source and destination identities and original values are
checked before the first edit. Copies within a batch use original values.
The controller compiles exact object lookups, checks all original values
before the first write, then emits the edits and separate readback checks.
Each batch supports up to 24 unique changes. Unknown IDs, wrong value types,
incomplete context, shared armature bone data and non-editable destinations
are rejected. Copied values must have the same native type. The normal
100-step transaction bound also applies, including identity/source checks.
Unambiguous keep/preserve/retain/leave clauses can protect an inspected
object's world placement/transform or just its world position/location.
The compact compiler enforces the bound components; unresolved references
remain language evidence rather than being assigned to another object.
Normal native calls/scripts remain available for other APIs and broader
scope. Property readback alone does not prove evaluated deformation or
complete production behavior; requested outcome validation is still required.

For local models, an existing-property request can start with a smaller
property/read-tool grammar. Returning `more_tools=true` restores the full
native/script toolkit automatically within the same planning budget and
with the unchanged original request. Registered complete workflows and
required multi-operation builds retain their normal tool surface. Invalid
or incomplete property plans remain failed candidates; a limited first pass
does not redefine the requested task or bypass review.

Blender `mathutils.Matrix` assignments accept row-major JSON values through
the native Matrix constructor. Direct RNA assignment of nested Python lists
transposes the matrix; the shared interpreter avoids that conversion bug and
returns numeric matrix rows in receipts. Rollback restores the native Matrix
snapshot, and readback uses the declared numeric tolerance.

`rigging.inspect_skinning(armature_name='', max_bones=128)` reads Blender's
actual per-bone nonzero weight counts, weight sums, data-bone deform flags,
unweighted vertices, Armature modifier switches and weight/state fingerprints.
It accepts an exact armature or skinned-mesh name; an empty name uses the
active armature or the active mesh's unique rig. Skin/deformation prompts can
prefetch this registered read in the submitted session and recheck it before
edits. It does not change weights, poses, frame, selection or editor mode.
Limits are 32 meshes, 500,000 vertices, two million weight assignments/loops,
one million edges, 256 modifiers, 8,192 vertex groups and 2,048 bones. Omitted bone rows are marked
incomplete. It diagnoses disabled weighted bones without equating unweighted
non-deforming controls with errors. Final pose quality still needs evaluation.

Semantic plan review receives the actual executable calls alongside the step
descriptions. Missing or distorted requirements must cite the original user
request, and unsupported claims must cite the actual candidate. Ungrounded
diagnoses are retained as rejected reviewer findings; they never become new
repair requirements or evidence of a successful plan. An ungrounded verdict
or incomplete executable-call view stops review without triggering a rewrite
from those invented requirements. These checks complement native argument,
freshness and outcome validation; a semantic match is not execution proof.

For a request that requires edits, a plan made entirely of inspections is
incomplete. This also recognizes plain observation-only Python scripts and
transactions composed solely of trusted native reads, even when they use an
execution tool. Script effect classification is conservative and used only
for plan completeness. Unknown calls remain potentially mutating; this does
not validate their APIs or prove their behavior. It never grants permission,
changes script approval policy or makes arbitrary scripts safe for automatic
context retrieval.

The understanding gate and graph provider also honor explicit planning
failures, unresolved deeper-planning flags and failed alignment verdicts.
They return a repairable planning result with no executable actions and do
not fall back to another operation list or ask the user to restate clear
intent. The campaign runner uses this same normal gate before graph review.

Use `{"$tuple": [...]}` where a vendor requires a tuple, including Unreal's
reflected `Object.call_method(..., args=(...))`. Tuple elements may themselves
contain retained-object references.

Use `expect={"op": "equals", "value": ...}` on a read or write, or a `check`
step with `value` and `expect`. Operators are `equals`, `not_equals`, `is_none`,
`not_none`, `truthy`, `falsy`, `contains`, `length`, and numeric `approx` with
optional `tolerance`. A normal false query result is valid; require `truthy`
when a false return means the operation failed. A dictionary with `ok: false`
always stops the workflow. A plan without postconditions is explicitly
`executed_unverified`.

On failure the executor stops before later steps, restores previous property
values for `set` steps, and executes supplied per-step `rollback` arrays in
reverse step order. A setter's explicit compensation runs before its automatic
property restoration. After all compensation, the interpreter checks the
earliest recorded value of each property again, so later recovery cannot
silently invalidate an earlier restoration. See
`recovery.final_property_verification` and `recovery.property_snapshots` for
the checked fields and restoration scope. Use explicit recovery for native calls such as object
creation or `set_editor_property`; these calls are not automatically atomic.
Recovery steps may reference that step's result when it exists. A call that
throws before returning cannot provide that result; supply a stable owned
target for recovery when necessary. Recovery never invokes global undo or
assumes that unrelated user work can be discarded.

Calls may declare `read_only: true` for recovery coverage. This is a caller
contract and never bypasses the installation's approval/execution policy.
If several host sessions are reachable, choose one before mutation; a
transaction does not silently select the first session.

Inspect `failed_step`, `verification.requested/passed`, and `recovery.status`.
`restored` means the declared recovery ran successfully and covered the
executed actions, and the final recorded-property checks passed; it does not
prove undeclared side effects were reversible. Removed owners are accepted by
that final check only when the transaction recorded their creation through a
known Blender data/collection `new` factory or an explicit datablock `copy`
call. Removing a pre-existing owner fails verification. Other creation routes
still need explicit outcome checks. `compensated_unverified` means an opaque
property had no supported automatic snapshot. `not_needed` includes preparation
failures before any writer was invoked. These receipts do not claim whole-scene
rollback or provide a persistent undo history.
`incomplete` preserves each recovery error and means partial changes may remain.
Readbacks are bounded summaries, while full native objects remain available
to subsequent steps. Host references are released when the request finishes.

The compact gateway retains `requires_workflow_composition` for multi-stage
requests even when their first stage has an internal operation. A suggested
first tool does not replace the remaining requested outcomes.

```python
from tech_connector.api import create_api

api = create_api(project_root="C:/your-project")
for host, namespace in (
    ("maya", "maya.cmds"),
    ("maya", "maya.api.OpenMaya"),
    ("maya", "maya.api.OpenMayaAnim"),
    ("unreal", "unreal"),
):
    result = api.dcc.native_catalog(host, namespace)
    if result.ok:
        print(namespace, result.result["total"])
        for member in result.result["members"]:
            print("  ", member["path"])
    else:
        print(namespace, result.error)

# Drill into a class returned by the first call:
methods = api.dcc.native_catalog("maya", "maya.api.OpenMaya.MSelectionList")
assets = api.dcc.native_catalog("unreal", "unreal.EditorAssetLibrary")
```

This is **live read-only discovery**. It needs the licensed desktop/runtime and
the host bridge running. The initial result lists callable members of one
module or class; pass a returned class path to list its methods. It does not
recursively traverse every class, include non-callable properties, or test a
method's argument and return types. The website cannot know which plugins and
API version are installed on your machine.

Use the complete vendor references for signatures, flags, return types, and
version notes:

- [Maya Python commands](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/index.html)
- [Maya Python API 2.0 / OpenMaya classes](https://help.autodesk.com/cloudhelp/2026/ENU/MAYA-API-REF/py_ref/namespace_open_maya.html)
- [Unreal Engine Python API](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/?application_version=5.8)

## Call a native function

Functions that take and return JSON-friendly values can be called through a
connected host. Check `result.ok`, `result.error`, and `result.result["output"]`.

```python
selected = api.dcc.maya.call("maya.cmds.ls", kwargs={"selection": True, "long": True})
if selected.ok:
    print(selected.result["output"])

paths = api.dcc.unreal.call(
    "unreal.EditorAssetLibrary.list_assets",
    "/Game",
    kwargs={"recursive": True},
)
if paths.ok:
    print(paths.result["output"])
```

Native calls run in the host, not in Tech Connector's Python process. Objects
such as Maya `MObject`, `MDagPath`, and Unreal `UObject` may not serialize into
a useful bridge result. For workflows that use these objects, send the whole
script through `api.dcc.maya.execute_python(...)` so the objects stay in Maya
during that call. Return simple values through printed output, or use a typed
Tech Connector operation. Reading the catalog does not change a scene; calling
a mutating command or script can.

## Maya commands (`maya.cmds`)

These are **Autodesk commands**, not functions in `maya_tools`. Search the
[complete Maya commands reference](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/index.html)
for every flag and version detail. Tech Connector passes keyword arguments as
Maya command flags.

### maya.cmds.ls

List nodes; `selection=True` limits the result to the current selection.
[Autodesk reference](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/ls.html).

### maya.cmds.select

Change active selection. This edits UI state.
[Autodesk reference](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/select.html).

### maya.cmds.listRelatives

Inspect parents, children, or shapes of DAG nodes; use `fullPath=True` when
names may be ambiguous.
[Autodesk reference](https://help.autodesk.com/cloudhelp/2026/ENU/Maya-Tech-Docs/CommandsPython/listRelatives.html).

### maya.cmds.objExists

Check whether a named object or attribute exists before editing it.

### maya.cmds.nodeType

Read a node's type before choosing a compatible command or function set.

### maya.cmds.getAttr

Read an attribute value. Consult the vendor reference for compound and typed
attributes.

### maya.cmds.setAttr

Write an attribute value. Check locks, connections, and required value type.

### maya.cmds.listConnections

Inspect incoming and outgoing node or plug connections.

### maya.cmds.xform

Query or edit transform values; confirm object space versus world space flags.

### maya.cmds.polyEvaluate

Inspect polygon counts and other mesh statistics.

### maya.cmds.file

Open, reference, import, export, or save files; confirm flags before any write.

### maya.cmds.playbackOptions

Query or change timeline playback limits.

### maya.cmds.keyframe

Query or edit animation keys on a channel or object.

### maya.cmds.setKeyframe

Create animation keys; validate the target and current time first.

## Maya Python API 2.0 (`maya.api.OpenMaya`)

OpenMaya exposes scene objects, DAG paths, plugs, mesh data, and iterators.
These are classes with methods and properties, not `maya.cmds` flags. Inspect
the [complete OpenMaya class reference](https://help.autodesk.com/cloudhelp/2026/ENU/MAYA-API-REF/py_ref/namespace_open_maya.html)
for constructors and method signatures.

```python
from tech_connector.api import create_api

api = create_api(project_root="C:/project")
result = api.dcc.maya.execute_python("""
import json
import maya.api.OpenMaya as om

selection = om.MGlobal.getActiveSelectionList()
names = []
for index in range(selection.length()):
    try:
        names.append(selection.getDagPath(index).fullPathName())
    except TypeError:  # A selected item may not be a DAG node.
        continue
print(json.dumps(names))
""")
if not result.ok:
    raise RuntimeError(result.error)
print(result.result["output"])  # JSON text printed by the host script
```

`execute_python` requires an unlocked Tech Connector license and a connected,
authenticated Maya bridge. It runs one script in Maya's Python process. Keep
`MDagPath` and other Maya objects inside that script; a later call must look
them up again. The response contains captured text, not a live Maya object.
`api.dcc.maya.call("maya.api.OpenMaya.MGlobal.getActiveSelectionList")` is
also a bridge call, but its returned selection object cannot be reused by a
second call in the Tech Connector process.

The same distinction applies to the other connected Python hosts. For an
individual function with simple arguments, use `api.dcc.<host>.call(...)`.
For a multi-step workflow or objects that must stay in the host, use
`api.dcc.<host>.execute_python(source)` and return simple printed values.
For example, `api.dcc.unreal.call("unreal.EditorAssetLibrary.list_assets", ...)`
and `api.dcc.unreal.execute_python(source)` both route to the Unreal Python
bridge; neither imports `unreal` into Tech Connector's process. The Python
script route is also exposed for connected Blender, Houdini, MotionBuilder,
Substance 3D Painter, and 3ds Max bridges. Use
`api.dcc.host("3dsmax")` for 3ds Max. GIMP's Python-Fu bridge supports a
complete script through `api.dcc.host("gimp").execute_python(source)`, but
this build does not expose a general per-member `call` path for GIMP's GI API.
The host must be installed and its bridge
must support Python execution. A reference in the offline index alone does not
prove a callable method or a live connection. Unity's C# and Photoshop's UXP
references do not have this general Python route.

### maya.api.OpenMaya.MGlobal

Application-level selection and messaging helpers, including
`getActiveSelectionList()`.

### maya.api.OpenMaya.MSelectionList

Store and resolve selected objects; inspect `add()`, `length()`, and
`getDagPath(index)`.

### maya.api.OpenMaya.MDagPath

Identify a DAG instance and get its full path.

### maya.api.OpenMaya.MFnDagNode

Inspect hierarchy and names using a DAG node function set.

### maya.api.OpenMaya.MFnDependencyNode

Inspect dependency nodes and plugs, including `findPlug()`.

### maya.api.OpenMaya.MFnMesh

Read mesh topology and geometry through a mesh function set.

### maya.api.OpenMaya.MItSelectionList

Iterate over a selection list, optionally filtering by Maya node type.

### maya.api.OpenMaya.MItMeshVertex

Iterate over vertices of a mesh DAG path or object.

### maya.api.OpenMaya.MPlug

Inspect an attribute connection and its value in the dependency graph.

### maya.api.OpenMaya.MVector

Represent and calculate 3D vectors in host-side scripts.

For animation-specific classes, browse `maya.api.OpenMayaAnim` with
`api.dcc.native_catalog("maya", "maya.api.OpenMayaAnim")`.

## Unreal Editor Python (`unreal`)

The bundled `unreal_tools` functions are Tech Connector wrappers. The Unreal
Python module is much larger and varies by engine version and enabled plugins.
Browse the [complete Unreal Python API](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/?application_version=5.8)
and use live discovery for the installed editor.

### unreal.EditorAssetLibrary.list_assets

List Content Browser asset paths under a directory such as `/Game`.
[Epic reference](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/EditorAssetLibrary?application_version=5.8).

### unreal.EditorAssetLibrary.does_asset_exist

Check a content asset path before loading or editing it.

### unreal.EditorAssetLibrary.load_asset

Load an asset in the editor; the returned `UObject` may need host-side handling.

### unreal.EditorAssetLibrary.save_loaded_asset

Save a loaded asset after changes. This writes to the project.

### unreal.EditorAssetLibrary.find_package_referencers_for_asset

Inspect packages that refer to an asset before renaming or deleting it.

### unreal.AssetRegistryHelpers.get_asset_registry

Get the registry used to query asset metadata without loading every object.

### unreal.AssetRegistry.get_assets_by_path

Query assets by package path through an `AssetRegistry` instance; this is an
instance method, not a standalone remote call.

### unreal.AssetToolsHelpers.get_asset_tools

Get editor asset-creation and import tools; returned objects should remain in
an in-editor script when subsequent calls need them.

### unreal.EditorActorSubsystem.get_selected_level_actors

Read selected level actors from an editor subsystem instance. See Epic's
[Sequencer Python example](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-scripting-in-sequencer-in-unreal-engine)
for obtaining the subsystem.

### unreal.EditorActorSubsystem.get_all_level_actors

List loaded actors in the current editor level.

### unreal.SystemLibrary.get_engine_version

Read the running engine version before choosing a versioned API reference.

Unreal functions that take an `Actor`, `UObject`, or subsystem instance may
need an in-editor script or Tech Connector's typed Unreal resolver. For example,
you can use `api.dcc.native_catalog("unreal", "unreal.EditorAssetLibrary")`
to inspect the installed class, then consult Epic's versioned method page for
the exact argument contract.

## Other host APIs in the search library

Search also includes names from the official Houdini HOM symbol index and
MotionBuilder 2026 class index, plus official entry points for the other hosts
in Tech Connector's current catalogs. Houdini and MotionBuilder class pages
are lookup references; their methods are not all separately indexed here.
The native APIs vary with host version, installed
plugins, and bridge state. The website links to the vendor's full reference;
use `native_catalog` for supported, connected Python hosts.

- **3ds Max:** `pymxs` and its dynamic `runtime` object. [Autodesk 3ds Max Python](https://help.autodesk.com/cloudhelp/2026/ENU/MAXDEV-Python/files/MAXDEV_Python_about_the_3ds_max_python_api_html.html). Inspect `api.dcc.native_catalog("3dsmax", "pymxs.runtime")` in a connected Max session; the static index cannot enumerate every MAXScript symbol that `pymxs` exposes.
- **Blender:** `bpy`. [Blender Python API](https://docs.blender.org/api/4.5/). Search the indexed Blender 4.5 types and operators, then inspect the installed host with `api.dcc.native_catalog("blender", "bpy.ops.object")` or another module.
- **Houdini:** `hou`. [SideFX HOM reference](https://www.sidefx.com/docs/houdini/hom/). Try `api.dcc.native_catalog("houdini", "hou")`.
- **MotionBuilder:** `pyfbsdk`. [Autodesk Python reference](https://help.autodesk.com/cloudhelp/2026/ENU/MOBU-PYTHON-API-REF/namespacepyfbsdk.html). Try `api.dcc.native_catalog("motionbuilder", "pyfbsdk")`.
- **Substance 3D Painter:** `substance_painter`. [Adobe Python API](https://experienceleague.adobe.com/en/docs/substance-3d-dev/painter-python/substance-3d-painter-python). Search the indexed members, then inspect `api.dcc.native_catalog("substance_painter", "substance_painter.project")` when its Python bridge is available.
- **Unity:** the [Unity C# scripting reference](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/index.html) is linked for lookup. Unity's C# API is not exposed through Python `native_catalog`.
- **Photoshop:** the [Adobe UXP API](https://developer.adobe.com/photoshop/uxp/2022/ps-reference/) is linked for lookup. Tech Connector's Photoshop bridge is disabled in production until entitlement-derived pairing is implemented.
- **GIMP:** the [GIMP 3 Python API](https://developer.gimp.org/api/3.0/) is linked for lookup. Its bridge operations are separate from the Python `native_catalog` path.

**RealFlow** has no connector or registered operation in this build, so it is
not presented as a callable API.

## Prompt-driven development

`TechConnectorHeadlessAPI.plan_development(prompt, host="blender", session_port=7021)`
uses the canonical context planner, existing internal operations, offline API
discovery and live native schemas. It returns a concrete ActionGraph for review.
Execute that exact graph with `execute_action_graph(graph, approved=True)`.

Planning and review use the selected provider for the duration of a request. When a
follow-up explicitly refers to earlier user details, the reviewer can check those
facts alongside the current request, selected Jira requirements and active constraints.
Inspect `request_plan_verification.reviewed_request_clauses` and the optional
`reviewed_clause_sources` map to see what was checked. Earlier instructions and
issue comments cannot grant permission to execute. Explicit corrections replace
superseded details. Ambiguous references remain available for semantic review.

A verified plan still has `execution_verified=False`. Inspect the execution report
and compare the saved result against the requested properties before claiming success.
For a blocked plan, inspect `plan_completion.attempts`, its diagnosis and unresolved
clause IDs. Repeated arguments with a rewritten explanation cannot clear an earlier
rejection. A changed binding, check or fresh observation can be reviewed again.
`build_development(...)` and `api.dcc.blender.develop(...)` / `api.dcc.unreal.develop(...)`
combine these stages and retain the same approval and installation policies.

The desktop and headless development paths use the same host contracts.
Pass `context` to `plan_development`, `plan_development_project`,
`build_development` or `api.dcc.<host>.develop` to supply earlier turns,
requirements, acceptance criteria and a selection. For example, a headless
client can request an editable project change using a prior user instruction.

```python
proposal = api.plan_development(
    "Build both definitions using those limits. Check their saved values.",
    host="tech_connector",
    context={
        "thread": [{"role": "user", "content": previous_user_message}],
        "constraints": ["Leave existing assets unchanged."],
    },
)
```

Treat earlier messages as evidence. Only the current session can bind a
selection, and chat text cannot grant execution rights. A mismatched session
requires fresh context. A saved project carries its original brief, per-part
requirements and available receipts. After an uncertain write, inspect the
affected targets before continuing. Do not automatically replay the write.

The controller pins provider selection across planning, review and repair.
The shared compact response grammar supports local decoder limits. Each tool
still describes its original argument bounds and the controller validates
the full schema before execution. The diagnostic event
`development_model_input` records fingerprints of prepared instructions,
request and response format. Compare equivalent inputs across providers.
Different candidate actions can legitimately produce different review inputs.
A fingerprint alone cannot establish completeness or a successful edit.
Check `action_trace`, validation outcomes and the resulting application state.

Jira issue references use the same full-task loader as chat. Incomplete or
title-only tasks stop before host work. The resulting graph retains the task's
revision snapshot and rechecks it before edits or inspection recovery.

An operation can declare `input_schema`, `idempotent`, and `inspection` in the
canonical catalog. The planner uses those types and attaches the registered
independent inspector with checks bound to the planned parameters. It can
combine adjacent identical proposals for an idempotent operation or a creation
with a declared `creation_identity`. A named asset creation remains unsafe to
retry automatically after dispatch.
The executor can reapply that same approved builder after a failed check and
rerun the unchanged checks. It rejects inspection recovery that points at a
different target or an undeclared writer. The wall and parameterized PBR
builders have these contracts; this is not a claim that every operation does.

Inspection bindings may be a parameter name or a record such as
`{"parameter": "base_color", "normalize": "rgba"}`. The only supported
conversions are RGB-to-RGBA with implicit alpha 1 and array length (`length`).
The material inspector checks color as well as roughness and metallic; the wall
inspector checks requested corner radius and path-point count as well as its
dimensions and style. Cross-action `from_action`/`result_path` values are
resolved in acceptance checks before host execution, so a generated parameter
is compared against its actual value. Missing references stop before host work.
Repair reuses the approved builder arguments, including its overwrite policy;
an inspection failure does not authorize overwriting protected existing content.

Development binds one connected session before planning. Native transactions
must inspect results after their final edit. The shared executor can correct a
failed numeric/structured parameter after verified restoration, without changing
the host, object identities, API paths, compensation or acceptance checks.
Unchanged repairs, incomplete recovery, unverified compensation and requests for
new operations stop instead of replaying partial edits. This is deliberately a
bounded repair capability, not a claim that every host failure can be repaired.

The chat review executes on the existing request worker; bridge and model waits
do not run on the UI thread. Cancellation stops further actions and repair
attempts; an in-flight host command still needs to finish or time out safely.

The planner honors the selected/configured planning model. Local CPU speed and
model capability remain measurable limits; a planning timeout does not imply a
missing application capability and must never start editing Tech Connector's
source to compensate for missing model output.
Stable local context buckets avoid recreating the Ollama runner for small
prompt-size changes. Requests exceeding the configured local context window
stop rather than truncating task requirements. Initial CPU-only local planning
remains considerably slower and less reliable than the bridge execution loop.

### Whole-game requests use suggested parts

A request such as “build a complete horror game” returns a saved suggested
development plan before any host edits. The existing requirement splitter keeps
the original clauses. The selected model classifies each clause under its exact
ID; the controller supplies dependencies, stable IDs, core game parts and result
checks. Explicit application names remain authoritative when a model guesses a
different host. This avoids asking a small model to generate pages of repeated
planning bookkeeping.

Chat offers **Plan the first part**, then the normal concrete edit review.
“Continue” or **Plan the next part** plans the next dependency-ready part using
actual prior observations and artifact references. It does not approve future
unknown edits. Failed or cancelled parts do not unlock their dependents.
The coordinator uses the existing project intelligence store and ActionGraph
engine, with a nonblocking execution lock, graph fingerprints, host-session
checks and revision validation. Changing the selected native engine project
blocks applying a stale part.

The same API is available without the UI:

```python
suggested = api.plan_development_project(brief, host="unreal")
project_id = suggested["project"]["id"]
# Each part carries its assigned requirements, global constraints and referenced user facts.
part = api.plan_development_part(project_id, session_port=12347)
# Review part["graph"]. Execute that exact concrete graph once approved.
report = api.execute_action_graph(part["graph"], approved=True)
```

`plan_development` and `build_development` also split explicit whole-game
requests, including when execution approval was already supplied. A suggested
plan has status `project_planned`; it is not a completed build.

For `host="tech_connector"`, authoring operations are discovered from the
existing `TCEditorAPI.capability_contract` and executed through those same
implementations in the selected project. Catalog discovery does not start the
renderer or open project databases. Only explicitly classified readbacks may
use `query_dcc`; other editor operations conservatively require edit permission.
Cross-action asset IDs use the existing `from_action`/`result_path` contract.

Every part must bind all acceptance checks to actual asserted observations.
Narrative checks, successful setters and constant checks cannot complete a part.
Runtime parts require runtime observers; editor asset inspection cannot stand
in for playing the game. Native-engine runtime observation still needs a
corresponding registered runtime observer before such a part can be completed.
This is staged development infrastructure, not full-game or industry-parity
qualification. A real full-game rehearsal and broader model/host testing remain
necessary.

### Community production workflows

`COMMUNITY_WORKFLOW_REQUIREMENTS.json` contains 72 original, paraphrased workflow
requests informed by 43 Tech-Artists.Org, Epic, Blender Artists, Reddit and
Blender issue threads. They span animation handoff, rig updates, skin weights,
correctives, UVs/materials, procedural geometry, multiplayer, collision, FX,
cinematics, performance and publishing. Native-engine and cross-host variants
are adaptations of those needs. This is a purposive research sample, not a
popularity ranking, a support score or a claim that those workflows passed.

The existing host MCP `workflow_catalog` includes `community_requirements` with
source links and acceptance criteria, separately from executable workflows and
their qualification receipts. Optional research data never gates application
startup, discovery or execution. Community posts inform requirements; they do
not supply trusted repair code or authorize mutations.

Natural-language operation matches now carry `candidate_match=retrieval_hint`,
`requires_workflow_composition=true` and `outcome_coverage_verified=false`.
Lexical relevance cannot prove that a property setter, asset importer or query
implements an entire production request. The compact planner retains adjacent
tools for those requests rather than narrowing its knowledge to one guessed
operation. Explicit catalog references retain their focused path, and native
API discovery remains available for the missing behavior.

Diagnosis-only prompts cannot implicitly launch a simulation or other writer.
Preservation clauses such as “animation and skin weights” do not become a new
auto-skin command. Existing-skin updates are not satisfied by auto-binding a new
skin. Material, normal-map and lightmap baking no longer route to animation
baking; ambiguous bare “bake” requires contextual discovery. Bake frame ranges
come from explicit frame syntax rather than object names or software versions.

### Verified animation and skin editing

Blender `animation.set_key` and `animation.inspect_key` resolve the actual RNA
owner and Action slot for object transforms, pose bones, custom properties and
shape keys. Shared Actions/data, active NLA, drivers and conflicting layers are
protected. Inactive rotation channels are rejected instead of silently keying
Euler rotation on a quaternion rig. Insertion/readback failures restore affected
values, key points and handles.

Blender `animation.bake` uses the existing native baker on separate export
copies with independent Actions. Parameters are `start_frame`, `end_frame`,
`only_selected=true`, optional exact `object_names`, `sample_step=1`, and
`tolerance=0.0001`. The whole rig is sampled, including unselected pose bones.
The source remains intact; copied constraints, drivers and NLA are muted and
copied parents are cleared before independent world-transform comparison.
`baked_objects` identifies the outputs to pass to the next export operation;
selection and timeline remain unchanged. A failed comparison removes the copies
and their new Actions. One bake is bounded to 64 objects, 1,000 frame samples
and 50,000 sampled transforms. This verifies sampled object/bone transforms,
not mesh/B-bone deformation, shape-key animation, simulation or exported-file
fidelity. Those require their own handoff checks.

Blender `io.export_fbx` accepts `object_names`, optional `start_frame` and
`end_frame`, and `overwrite=false`. Exact targets are validated before selection
changes. Selection, active object, timeline and scene range are restored on
success or failure. The exporter writes to a unique sibling temporary and only
publishes a nonempty file; failed exports leave an existing destination intact.
Replacing a file requires explicit `overwrite=true`. The result no longer
labels requested axis settings as verified coordinate parity. Reimport and
motion/material inspection establish fidelity separately.

Maya `rigging.preview_skin_transfer` accepts `source_meshes`, `target_mesh` and
`max_influences=16` and returns a reviewed `context_fingerprint` without writes.
`rigging.transfer_skin_weights` additionally requires
`expected_context_fingerprint`. The controller binds the matching preview
result; models do not invent fingerprints. The existing transfer implementation
preserves source influence locks, weights, selection and target transform
inheritance, inspects the target, and restores its own transaction on failure.
Existing skinned targets are protected. A successful same-topology transfer
does not qualify clothing transfer or artist-quality deformation on new meshes.

Unreal `skeletal.configure_distance_lods` accepts `force_rebuild=false`.
Verified matching LOD geometry is reused only when native vertex/triangle
readback, reduction and screen-size settings match and the mesh package is
clean. Dirty meshes, mismatches or insufficient geometry evidence rebuild.
`skeletal.inspect_lods` includes actual skeleton and assigned physics-asset
paths so subsequent body/constraint inspection follows a real dependency.

Local structured planning may retry one compact decoder grammar failure in
JSON mode within the existing time budget. The complete original schema still
validates that output. This does not switch providers, bypass permissions or
accept malformed arguments.

Native-editor bulk edits retain every compensation inside an undo group even
when it contains more operations than the regular 50-entry history. Nested
groups remain one undo. Recovery attempts all remaining compensations when one
fails and reports incomplete rollback instead of stopping silently.

### Multi-step planning and context limits

Registered operations may declare a `preview` contract containing `operation`,
`fingerprint_parameter` and `result_path`. SDK/MCP descriptors expose the same
contract. The shared planner binds a matching earlier preview result into the
writer; the model is not asked to invent revision hashes. Required workflow
steps are checked before already-captured prefix reads are consumed, so reusing
a valid preview does not incorrectly invalidate its dependent edit.

Blender exposes `rigging.preview_bone_rename`, `rigging.rename_bones`,
`rigging.inspect_bones` and `rigging.undo_bone_rename`. The preview supports native
left/right naming rules or an explicit `name_map`. An empty `armature_name`
uses the active armature. `selected_only=true` uses actual selected bones;
`bone_names` scopes an explicit list. Preview and apply must use the same
parameters. The native two-phase setter preserves physical bone identity and
lets Blender propagate names to matching vertex groups, Action paths and native
constraint, driver and bone-parent references. It does not rebuild the rig or
rewrite custom string metadata/external files.

Apply audits exact painted weights, base geometry, rest/pose channels, animation
keys, native references and current-frame evaluated mesh deformation. A failed
audit attempts an inverse rename and verifies restoration. Destination bone or
unrelated vertex-group collisions fail before editing. Linked/overridden rigs,
shared armature/mesh data, multiple rig deformers and shared/multi-slot Actions
require their explicit ownership-aware workflow rather than a silent rename.
The bounded audit supports 2,048 bones, 64 associated meshes / 500,000 base
vertices, 1,000,000 evaluated vertices, 2,000,000 weight assignments, 20,000 curves
/ constraints and 2,000,000 keys. Current-frame checks do not establish all-pose
production qualification.

Each successful rename returns a guarded `checkpoint_id`. The last 16 are kept
in the current host process; host restart or module reload clears them.
`rigging.undo_bone_rename` verifies captured naming, structural, weight,
animation and reference state before applying the inverse transaction. Timeline
navigation, selection and current posing can change; undo preserves their
current values. Later weight/key/structural edits block stale checkpoint replay.
The inverse produces `redo_checkpoint_id` for the same guarded operation.

Blender object context now includes compact `native_access` metadata derived
from the installed RNA types: an exact object root, actual member paths and the
data type. Display sections such as `armature` and `animation` summarize state;
they are not invented Object properties. Initial selected-object development
reads use a bounded 24 KB budget, while the public context API keeps its existing
default and maximum. Structured context failures preserve `truncated` and
`safe_to_bind` findings instead of flattening them into an opaque error string.

Registered tools now expose `context_read_safe` independently of
`mutates_project`. Only reviewed host-native inspectors opted into this flag
can run as `dcc_registered_inspection` planning context. Both compact `needs`
and ordinary `context_requests` accept `{kind, host, target, params}` where
`target` is the exact operation key and `params` contains literal tool arguments.
This path rejects raw scripts/native transactions, future-result references,
unreviewed tools, and changes to the submitted host/session. A batch accepts
16 reads within an eight-second shared deadline; arguments are limited to
12 KB, 32 fields and 12 nesting levels. Results must fit the requested context
budget, at most 48 KB; oversized observations fail explicitly.

Inspection results are reused only within the current request. Before edits,
the existing executor rechecks the captured host/session/operation/arguments
and complete result fingerprint. Changed or unavailable evidence blocks all
actions before mutation. At most 64 snapshots are accepted. Prefix reads may
be consumed as planning evidence, while required checks and all post-edit
reads remain executable. No inspection grants execution approval. Structured
native quality failures remain failures; MCP receipts can include
`failure_payload` so their actual findings are available for repair. Initial
Maya skin requests can collect exact literal source/target and live-selected
skin facts before model inference. This does not choose a repair or prove its
result. Other hosts use the same protocol through their opted-in inspectors;
registration alone does not establish live behavioral qualification.
An exact native API path submitted as `dcc_api_resolution` is normalized to
schema inspection when a specific live session is already bound and the path
belongs to that host's supported native roots. Natural-language capability
queries and offline discovery keep their existing resolution path. This only
reads the callable description; it never invokes it or authorizes a write.
Native schema inspection also reports actual public enum member paths, bounded
to 64 members and a 1,024-name scan with an explicit completeness flag. Unreal
enum classification requires an actual Python `Enum` or the installed Unreal
`EnumBase` inheritance contract. Static instances such as Maya's
`MMatrix.kIdentity` do not turn an ordinary class into an enum: its constructor
and members remain discoverable. Public Python enum aliases are included.
Opaque vendor types without that inheritance evidence remain browsable classes;
their constant names alone do not establish an enum contract. Unreal
setter schemas include related enum choices from up to 32 documented parameters
and at most eight enum types in the same host read. For example, the installed
collision setter exposes `CollisionResponseType.ECR_BLOCK` rather than inviting
a guess based on the similarly named `CollisionResponse` struct. Reflection
does not invoke the setter or change host state.

Generated `script.run` plans also preflight statically resolved vendor calls
against the bound host before approval. Import aliases and constructor instances
are traced without executing the generated source; constructor types must come
from actual class reflection. Exact definitions are read in batches with a
shared ten-second budget and a maximum of 64 requested paths. Missing calls,
non-callable members, failed inspection, and unresolved inspection budgets block
the candidate and become repair findings. Star imports and dynamic namespace
execution require an explicit, inspectable replacement in a generated plan.

Maya command flags come from the installed command's syntax, Blender operator
parameters from actual RNA, and available Python signatures expose parameter
names. Blender operator proxies are resolved through RNA so an invented operator
name cannot pass merely because its proxy is callable. A positive model review
cannot override failed preflight; its source hash and host session must match
the exact script offered for approval. Changing the script invalidates that
evidence. Offline vendor names alone do not verify a script.

This preflight verifies the resolved static API references and available keyword
contracts. It does not prove dynamic receiver types, all argument types, control
flow, requested behavior, or rollback. Request alignment and independent native
outcome checks remain separate; `behavior_verified` stays false in preflight.
Planning telemetry separates initial planning, context preparation overhead, and
post-planning verification/repair time. Later model repair is not reported as
context-retrieval overhead.

Unreal `level.inspect_actor` reuses the existing loaded-level resolver with
asset lookup disabled. It reports the current editor-world identity, actual
actor GUID text, native object lookup paths, component identity hashes and
bounded component/collision observations. Primitive components include collision
enablement, profile and Visibility/Camera channel responses. Component lists
disclose their count and completeness above 64, and failed component reads are
explicitly incomplete. This inspector is available through the same registered
planning-context and stale-state protection as Maya/Blender inspectors.

Actor names explicitly introduced with "actor named/called" can be inspected
before inference; selected/current actor requests use the host's actual
selection. A headless editor may have no GUI selection, which remains empty
rather than being invented. These reads never search/load project assets, save
maps or prove that a trace hits. Actual collision queries require a separate
native execution check. Actor-specific diagnosis no longer defaults to a
project-wide debug/save pass merely because the request says "diagnose".

Maya `rigging.preview_selected_skin_transfer` and
`rigging.transfer_selected_skin_weights` update an existing skin from one
skinned source. `vertex_indices=null` means only the exact selected target
vertices; explicit indices are also supported. World-space closest-triangle
barycentric interpolation supports different topology and nonuniform transforms.
`max_distance_cm` is a positive physical distance, default 10 cm. The matching
preview's `context_fingerprint` is mandatory for apply. The normal planner binds
that fingerprint from the preview output rather than asking a model to invent it.
The workflow does not bind a new skin, add influences, unlock weights or prune
an interpolation to fit its influence limit. Missing weighted influences,
conflicting locks, stale scope and excessive distances fail before edits.

This scoped workflow limits each request to 2,048 vertices, 256 influences per
skin and meshes of at most 200,000 vertices / 1,000,000 face vertices. The preview
builds only temporary in-memory mesh data. Apply uses the existing native bulk
weight command as one undo step and independently audits selected rows, exact
unselected/source weight preservation, identities, rig, topology, transforms,
locks, selection and time. An unsuccessful audit triggers rollback with exact
weight restoration checks. Production garment fit and anatomical deformation
quality still require representative character and pose evaluation.

The DCC planning schema scales its call allowance with the number of requested
stages, retaining a minimum of 12 and a maximum of 64 calls. The compact codec
uses the same total bound, including controller-required actions. Its optional
call allowance subtracts those required actions. Default output reservation also
scales with request length; explicit model settings, context windows and time
budgets remain authoritative. Larger schemas do not prove step completion.

Live development context accepts up to 64 explicit object/material targets.
Reads larger than eight targets are split into bounded native batches and merged
only when host, session, scene identity and overlapping fingerprints agree.
The merged result must still fit the original context budget; no targets or
requirements are silently dropped. The same batching is used for proposal
freshness validation.

Fully consumed registered literal contracts can compose up to 20 ordered steps
through the existing chat understanding, planner and ActionGraph path. Every
step must match its declared contract; an unknown clause, conflicting identity,
attached task requirements, existing creation target or incomplete context
returns to ordinary planning. One unresolved step cannot authorize executing a
known prefix. New target availability is checked before producing the reviewed
graph, and registered independent inspectors remain required. This is a bounded
compiler path, not general model comprehension.

Procedural-wall path literals accept either XYZ tuples or JSON arrays. Malformed,
non-finite, Boolean or conflicting coordinates cannot form a complete literal
request. The agent-facing JSON wall builder restores selection and active object;
the direct interactive builder retains its existing selection behavior.

Maya `rigging.test_skin_poses` restores angle and distance channels from native
API units. Display-unit conversions can otherwise change the last bits of a
nonzero rotation and fail exact restoration on an imported character. Input
poses still use the current Maya units. The final audit compares evaluated
geometry, topology, joint matrices, weights, locks and skin settings exactly;
restoration failures identify the changed state fields. Local weight-repair
previews use the same restoration path inside their outer weight transaction.

Blender development context also reports the active Action slot's selected
channels and keys, current frame/subframe, and selected/active nodes in collected
graphs. These semantic selections participate in freshness fingerprints. The
channel inventory and selection lists disclose their completeness independently;
an incomplete list needs focused native inspection before an edit targets that
selection. The collector preserves the existing Action and graph limits and
does not read unrelated Actions or change editor state.

Routing distinguishes a leading host action from incidental readback and UI
language. For example, merging animation and reporting its range requires a
mutation plan; a range query cannot fulfill the merge. Temporal references to
the current frame do not select viewport framing. Native host UI, node graphs
and dependency cycles do not imply editing Tech Connector's source files.
Explicit source filenames retain code-edit ownership. Scoped preservation of
other objects and a no-save scene boundary retain the requested in-memory
work, while global no-edit instructions remain authoritative. Confidence-based
routing refinement cannot remove a concrete mutation's review requirement.

Unreal collision diagnosis can use `physics.probe_collision_trace` to perform
an actual editor-world ray query. It accepts explicit world-space endpoints or
a vertical ray through one exact actor's bounds. An optional `expect_hit`
checks whether that actor was hit; an unmet expectation is a failed result,
not a successful verification. The probe does not start PIE or draw debug UI.
`physics.set_collision_responses` changes only requested publicly exposed
channels, reads them back, checks other exposed channels, and restores the
snapshot on failure. Specify an exact PrimitiveComponent name/path when an
actor has several, or explicitly use `*` for all (up to 64). Actor labels must
resolve uniquely. The operation uses an editor transaction without saving a
map; a custom response may change the native profile name to Custom. Channels
not exposed by the installed Python enum still require another native route.

Local property planning retains its host and property-focused schema during
semantic repair. The alignment reviewer receives bounded actual inspector
results alongside proposed calls, including skin/bone evidence when available.
Its context window grows within the configured model ceiling; an oversized or
ungrounded review blocks the candidate rather than silently removing evidence.
The focused schema can request the full existing tool surface before execution.

Compact plans can retain a short proposed `diagnosis` and per-call `why` text.
These explanations accompany the actual calls in alignment review; they do not
authorize execution or claim a completed repair. The canonical action graph
retains the diagnosis for callers that present the reviewed plan.

Blender's observed-property codec can expose complete groups grounded in a
successful skin inspector, such as all writable `use_deform=false` fields with
observed positive weights. Groups contain exact property IDs and preserve
unweighted controls. They require complete bone inspection, matching writable
owners, and at most 24 members. A group describes facts; the model still selects
whether and how to edit it. Expansion uses the existing identity checks,
original-value checks, native transaction, rollback and readback.

Registered inspection contracts can declare request-specific verification
overrides. Only a registered safe read may serve as the override. For example,
a Visibility-to-Block edit explicitly requesting an actual editor-world trace
adds a post-write `physics.probe_collision_trace` with `expect_hit=true` and an
assertion on the actual hit result. This proof cannot disappear when a planner
omits a verification call; the earlier diagnostic miss is not the final proof.

Unreal Blueprint context and shared asset loaders reject transient world roots,
scene-instance paths and filesystem paths before invoking a native asset
loader. Scene objects use live actor/component inspection. `/Game`, `/Engine`,
plugin content and supported native class references retain their existing
resolution paths. This also prevents accidental asset lookup of `/Temp` worlds
when a model requests Blueprint context for a live component.

### Data-driven Maya corrective libraries

The shared operation registry exposes `rigging.preview_corrective_library`,
`rigging.build_corrective_library` and `rigging.inspect_corrective_library`.
They use the existing bridge, SDK/MCP catalog, reviewed action graph and native
undo path. A library is one editable, unreferenced Maya network node. Its
`poseLibrary` string attribute contains JSON data, for example:

```json
{
  "mesh": "CharacterBody",
  "skin": "BodySkin",
  "poses": [
    {
      "id": "elbow_bend",
      "sculpt": "ElbowBendSculpt",
      "drivers": {"Elbow.rotateZ": 60},
      "neutral_drivers": {"Elbow.rotateZ": 0}
    }
  ]
}
```

Each sculpt must have the source mesh's exact topology and vertex order.
Driver values use current Maya display units; temporary evaluation restores
the original native angle/distance values exactly. Drivers must be unlocked,
unconnected scalar numeric, angle or distance attributes. Referenced rigs and
connected animation channels require another reviewed workflow.

The optional `buildContract` JSON attribute selects the output attribute
(`output_attribute`, default `buildManifest`) and manifest schema label
(`schema`). It is data, never executable instructions. Generated targets,
blendShape and driven-key nodes have UUID, owner-tag and message ownership;
rebuild refuses missing ownership or external consumers. The builder derives
neutral-space targets with Maya `invertShape`, places the blendShape before
skin, and uses a piecewise-linear tensor basis over authored driver values.
This is neither an RBF solver nor production facial-quality qualification.

Preview returns the exact revision and replacement scope. Build requires that
revision as `expected_context_fingerprint`; stale revisions are rejected.
`pose_change=null` rebuilds the active set. `pose_change={"id":"elbow_bend",
"enabled":false}` disables that authored record and rebuilds; `enabled=true`
restores the same stored record. Disabling requires at least one other active
pose. Adding a new sculpt means authoring its complete pose record and
previewing the changed library again. No record or sculpt is invented.

Every build validates neutral and full authored sculpt positions, protected
source identities/skin data and restored context, inside one native undo
transaction. Failure rolls back and verifies the prior revision. The strict
default position tolerance is 0.0001 cm; the planner cannot silently relax it.
The result includes `next_context_fingerprint`. Registered preview and
per-stage inspection contracts bind that revision through consecutive builds
of the same library, inserting independent ownership/history/weight readback
after each stage. Inspection distinguishes authored `active_pose_ids` from
`built_pose_ids` and `build_present`; an unbuilt library is not an empty authored
library. It does not itself pose the rig or replace sampled deformation tests.

Revisions cover generated SDK keys, tangent modes/weights/locks and infinity
settings, helper constants, unit conversion factors, stored sculpt deltas and
painted base/target masks, including zero-weight targets. A currently neutral
mesh is insufficient to establish that its corrective behavior is unchanged.
Stored per-vertex mask reads use OpenMaya sparse-array access instead of one
command-layer call per vertex.

Limits are 32 authored poses including disabled records, 24 scalar drivers,
100,000 vertices/200,000 faces per mesh, and one million total sculpt vertices.
The existing skin inspection weight-memory bound also applies. Selection,
time, auto-key and driver values are restored. Nothing is saved to disk.

`rigging.inspect_blendshape_target_weights` independently reads a polygon
blendShape target mask using its logical `geometry_index` and `target_index`.
It returns `vertex_count`, the actual numeric `default_value` and sparse
`stored_weights`. `include_dense=true` expands defaults through the complete
mesh vertex count, including trailing unstored vertices. Missing parent or
vertex entries are never materialized to read them. This read supports a
100,000-vertex maximum and preserves the array's stored indices. It does not
read skin influences or substitute deformer weight aliases for vertex masks.

### Focused planning and conditional call review

Local compact planning can first expose retrieved registered authoring tools
with complete nested argument contracts. It retains the existing full-toolkit
escape for requests requiring native API transactions or scripts. This is
controlled by `dcc_registered_first_planning_enabled`; observed-property
planning keeps priority when appropriate. The registered-first experiment is
off by default while multi-stage local-model coverage remains unqualified.
A focused tool set is not a claim
that those tools cover the entire request.

Registered operations may expose a declarative `invocation_contract` with
common behavior and parameter-schema-selected variants. Alignment review
receives only the effect of each actual call's selected branch. Available
branches in API documentation do not count as actions in the candidate plan.
This metadata is planning evidence, not execution permission or a replacement
for native validation. Ordered state transitions still require actual ordered
calls; the sourced campaign continues to retain incomplete model plans as
failures rather than counting a fast partial answer as successful development.

The local grammar projection also omits unsupported Unicode word-regex hints
when necessary for the installed decoder. Full canonical schemas, including
those regular expressions, still validate every returned argument before
execution. Unicode identifiers are not silently restricted to ASCII.

### Selected animation keys in Blender

`animation.preview_key_duplicate`, `animation.duplicate_selected_keys`,
`animation.inspect_key_duplicate` and `animation.undo_key_duplicate` use the
existing bridge and operation registry. They work directly on the active
Action's bound slot, without context-dependent editor operators or clipboard
state. Preview takes `object_name`, optional `destination_frame` (null means
the current frame plus subframe), and optional `mirror_value`. Duplicate
requires that exact preview's `expected_context_fingerprint` and matching
parameters. The earliest selected key starts at the destination; other copied
keys keep their relative times. A numeric mirror value reflects only copied
key values and their Bezier handles. Original keys, unselected channels,
Action/slot identity, selection and timeline context are preserved.

This operation requires a local editable object and single-user Action. It
refuses drivers, active NLA, tweak mode, overlapping layers, hidden/locked/muted
selected curves, destination collisions and out-of-range values. Limits are
64 selected keys/handles, 2,048 channels and 50,000 total keys including copies.
Readback verifies original and copied key data. If automatic or aligned handle
recalculation would change preserved data, the edit rolls back; this operation
does not silently freeze automatic handles. Evaluation refreshes immediately.

The returned `audit` binds inspection to actual key data and context. The
returned `checkpoint_id` supports undo; undo returns `redo_checkpoint_id` for
the reverse change. Checkpoints stay inside that host process, store compressed
data rather than live object references, and are limited to eight entries,
8 MiB per entry and 16 MiB total. Changed Action identities or later key edits
block undo instead of overwriting them. Timeline navigation alone does not
invalidate a checkpoint. Checkpoints are temporary, not saved-file history.

Live context includes coordinates, values and handles for at most 16 selected
keys, with separate `selected_key_details_count` and
`selected_key_details_complete` indicators. Selection flags and indices remain
bounded to 64 entries; revision hashes still cover the complete bounded Action.

### Planning prerequisite reads

Registered inspection contracts can bind actual writer outputs through
`result_params`, for example the returned animation `audit`. A controller may
retain a complete candidate while resolving its mandatory registered preview
reads, rather than asking the model to regenerate valid edits. This applies
only to exact successful reads bound to their registered writer and matching
parameters. Missing, conflicting or failed reads still block the candidate;
semantic alignment review remains required. A misplaced prerequisite preview
can move before its writer only when it is unambiguously a prerequisite and
carries no post-edit proof. Explicit post-edit inspections are preserved.

The existing `warm_ollama_model` helper accepts bounded integer `num_ctx`,
`num_gpu` and `num_thread` options; warm-up still uses one token, no thinking
and the shared provider queue. The qualification runner records cold warm-up
separately from planning and verifies GPU residency and unchanged memory
reserves before creating fixtures. This does not enable automatic startup
preloading or CPU/cloud fallback.

A completed host read can still be a native failure. Such evidence remains
available for diagnosis but cannot satisfy a prerequisite or be substituted
for a successful preview. Conflicting sessions, changed evidence, native error
payloads and incomplete reads keep the proposal blocked.

When a focused planner requests the full toolkit alongside partial proposed
calls, those calls are discarded completely before the ordinary planner runs
with broader tools. A conflicting blocker or unresolved context request still
fails validation. Semantic repair may also expand a property-only toolkit when
the reviewer identifies missing outcomes. This preserves observed property
bindings, without forcing a multi-operation workflow into property edits.
Retrieval retains candidates from each request clause; a later export clause
must not hide an earlier bake operation. None of these candidates authorize an
edit or prescribe the final sequence.

### Verified Blender skeletal-motion export

`animation.export_verified_fbx` composes the existing animation baker and FBX
IO functions. It takes `armature_name`, a new `filepath`, `start_frame`,
`end_frame` and optional matrix `tolerance` (default 0.0001). It creates an
independent baked skeleton/Action, exports only that skeleton, reimports a
separate skeleton, and compares every bone world matrix at every integer clip
frame. Both native copies remain available for review. The source rig,
constraints, Actions, selection and time are preserved. Failure removes the
new native data and the unchanged FBX published by that operation; an unknown
or concurrently changed file is never deleted.

The result includes an `audit`. `animation.inspect_motion_export` consumes that
exact audit through the registered result binding and checks native identities,
source revision, file checksum and actual motion again. File existence alone
is insufficient. Limits are one local editable armature, 256 bones, 1,000
integer frames, 50,000 sampled transforms and a 128 MiB FBX. Existing output
files are refused. This qualifies skeleton motion; it does not export skinned
meshes/materials, qualify subframe interpolation or prove another vendor's
import behavior. Larger production scenes still need separate performance
qualification.

Registered `invocation_contract.planning_defaults` can name optional numeric
execution thresholds whose defaults the controller binds before generation.
An explicitly named numeric parameter in the prompt remains model-resolved
and undergoes the full schema validation. The animation bake/export tolerance
uses this mechanism, preventing a model from replacing an unspecified valid
default with an invalid zero. It does not prescribe semantic choices such as
which poses or objects to edit.

### Native definition bundles and Unreal scripts

Class discovery includes bounded public member names, with declared names
first. Names identify possible interfaces; they do not establish callable
signatures. The shared planning context reader follows relevant actual member
names and their reflected Unreal struct argument types, including nested
structs. It binds the selected host session once, batches reads, and allows at
most eight additional definitions within the existing eight-second deadline.
It does not instantiate a vendor class or invoke a discovered operation.
Unreal struct categories and enum contracts come from native reflection.

Definition ranking lowers unrequested import/delete/convert interfaces and
excludes preservation clauses from its positive search terms. The complete
bounded name list stays available. These are retrieval priorities, not a
prescribed edit or proof that the model can implement the workflow. Static-mesh
LOD discovery excludes skeletal-only wrappers when no skeletal target is
requested; it does not convert the user's asset to fit a mismatched API.

The compact native-transaction documentation exposes its actual step fields
and required/allowed shapes. Repeated field contracts are factored for the
model; the decoder and executor still validate against the complete canonical
schema. Earlier result IDs remain local to one transaction. Asset paths and
scene names cannot substitute for retained IDs.

Unreal now exposes `script.run` through the same registry and existing
editor-thread Python bridge. Its required `code` is complete Python source,
limited to 131,072 characters. Each call receives builtins, `__name__` and the
`unreal` module in a fresh namespace; later calls must import dependencies and
reacquire objects. No native references are retained by this endpoint. Legacy
dynamic execution endpoints retain their existing namespace behavior.

External MCP callers still need approval, mutation opt-in and raw-execution
opt-in. The operation is mutating, is not a planning-time inspector and is not
automatically replayed. Native exceptions return failed structured receipts.
Each output stream is bounded to 1 MiB; returned structured data is bounded to
8,192 values, 16 nesting levels and 1 MiB of text. Output-budget failures remain
failures, not successful verification. This is reviewed arbitrary Python, not
a sandbox or an automatic scene rollback. Scripts need explicit compensation
where applicable and independent native result inspection.

### Blender shape-key context

Mesh context now covers all coordinates in up to 256 shape-key blocks and two
million total points. Bulk coordinate reads produce revision hashes without
sending whole meshes to the model. The context includes relative-key owners,
mask names, mute/lock/slider settings, active Key Action, active key and the
mesh's selected-vertex revision. Detail is limited to eight keys and 32 selected
points; selected indices are limited to 128, with completeness flags. Mask
weights, drivers, NLA blending and evaluated deformation require separate
inspection. Edit-mode data requires focused inspection rather than a stale
Object-mode read.

Matching native types from the exact bound live target take priority over
lexical vendor-name guesses. Blender collection schemas can follow reflected
element types, such as `ShapeKeyPoint`; generic dictionary `keys`/`values`
methods do not substitute for mesh shape-key APIs. Already attached RNA
property contracts are not redundantly fetched. Qualified modifier/constraint
types remain native types rather than observation aliases.

Observed matrix/deform-flag shortcuts are offered for the property domains
they implement. The mere availability of an object matrix cannot force a
shape-key, topology or animation task into a transform edit. Preserving shape
animation does not request insertion of animation keys. Preservation-only
sentences also do not trigger unrelated pre-planning skin-weight inspection.
All original requirements remain in the planning and validation packet.

Focused planners can explicitly return `more_tools=false`; `true` discards
their partial calls and requests a fresh full-toolkit proposal. The escape is
not a completion flag. Property-focused input omits native definition dumps
that its controller-owned property compiler does not need; the full evidence
remains available if the model requests broader tools.

Consecutive observed-property calls compile against the expected result of
the previous call, while retaining independent native preconditions and
readbacks. This supports explicit toggles and avoids stale initial-value
checks on repeated assignments. The codec's captured bindings remain
immutable across requests. An intervening operation that may mutate the host
invalidates this shortcut and requires fresh inspection; it does not authorize
assuming the old properties still hold.

### Guarded workflows and bounded plan review

In chat, use `Plan only: …` or ask what steps Tech Connector would take to
review a proposed workflow without applying changes. Plan review can read
context and run read-only preflights. It checks step order and registered host
arguments separately from request coverage. Model-generated plans show which
calls cover each reviewed requirement. A fully matched registered workflow
uses its typed contract without an additional model pass. Missing tool calls,
unresolved steps, and mismatched requirements leave the plan as a draft.
Verified plan means the planning checks passed, not that the result was tested
in the host.

Maya proxy-motion transfer uses `rigging.preview_rigid_proxy_frames`,
`rigging.bind_rigid_proxy_frames`, and `rigging.inspect_rigid_proxy_frames`.
Provide the evaluated proxy mesh, up to 16 destination transforms with three
vertex IDs each, and a unique helper prefix. Each triangle must belong to one
connected shell. The preview identifies targets and checks the current
geometry. Apply requires the matching fingerprint and creates native
dependency-graph drivers while preserving bind offsets by default. Fixed
topology and undriven destination channels are required. The inspector checks
native connections and orthogonal frames at the current time. To check
animation, also sample outcomes across the timeline.

Blender's modular strip workflow uses `modeling.preview_modular_strip`,
`modeling.build_modular_strip`, and `modeling.inspect_modular_strip`. It adds an
editable Geometry Nodes modifier to a plain carrier mesh, reading a collection
of direct plain mesh modules. Seeded draws use actual local bounds. The graph
aligns each module to the running cursor and stops without placing the first
one that overflows. Module objects are left untouched and the output keeps
instances. The editable Max Picks control bounds work even for very long
strips. Changing the carrier's mesh width or the module collection re-evaluates
the output. The readback operation checks the installed graph, not the geometry
it produces.

The native editor's `editor.preview_continuous_reach` is a read-only query for
a point unit in a bounded 2D arena. Supply disjoint polygon obstacles, an
origin, a movement budget, overlay spacing, and point probes. Probe paths
charge the distance around visible corners. The optional visualization data
contains outer and hole rings on a conservative sampled overlay. A finer
spacing can reveal more reachable area, but does not change the route costs.
The overlay is not a character-footprint or physics test, and touching an
obstacle boundary is allowed for the point unit. Sampling is capped at 20,000
cells.

The Unreal Sequencer actor repair uses `sequencer.preview_actor_binding_repair`,
`sequencer.repair_actor_binding`, and `sequencer.inspect_actor_binding_repair`.
Provide the exact level sequence, binding name, and existing level actor.
The bridge replaces only the stale native reference on one classic root
possessable. It does not recreate the binding or save the level or sequence.
A live, ambiguous, custom, or multi-object binding is not eligible. The
post-edit read checks that the original binding resolves exactly once. This
operation requires an Unreal bridge build that exposes the targeted repair.

Maya's parent-constraint switch workflow reads the actual target in each
logical slot before it connects a weight. Provide the existing 0–1 switch,
the exact constraint and FK/IK targets for each row, which side is driven
directly, and a new reverse-node name. It handles reversed target order and
gaps in slot indices. It will not overwrite driven or locked weights. The
post-edit inspector checks connections and the evaluated weights at the
current frame.

Local planning now defaults to `dcc_guarded_registered_first_enabled=True`
when the retrieved registry exposes exactly one mutating workflow family with
both a controller-prepared preview and a registered inspection. This starts
with the real project implementation and its safe reads. It avoids eagerly
loading unrelated native definitions. It does not prove that the workflow
covers the whole request. `more_tools=true` discards partial calls and opens the
full toolkit; missing outcomes also broaden semantic repair. The broader
`dcc_registered_first_planning_enabled` experiment remains off by default.

Plan review treats unconditional `invocation_contract.common` behavior as the
effect of its actual invocation. Only real conditional variants can have an
unresolved branch. A fully bound guarded family can use a smaller review view
containing every actual call, its invoked behavior, effective parameter
meanings and exact preview scope. It does not trim arbitrary scripts. Opaque
revision bytes are replaced only in this review view, after checking equality
against the captured native receipt. Execution keeps the exact original hash,
session, target and freshness checks. Unbound or broader workflows retain the
ordinary evidence view.

Requested edits with only reads/catalog lookups are rejected before inference.
Using a preview revision for another target or argument scope is also rejected.
Registry-owned `literal_number_lists` markers bind unambiguous explicit numeric
lists through the existing parameter compiler and independent review gate.
Conflicting lists, units, ranges and overlong lists are not guessed or silently
truncated. `argument_effects` documents actual parameter meanings and null
semantics; descriptions of defaults cannot override explicit arguments. Word
overlap with a candidate no longer dismisses findings about executable calls.
These gates reject concrete errors; they do not establish general semantic
comprehension or replace independent native outcome verification.

For a fully bound guarded workflow, semantic review checks every punctuation-
delimited request clause separately against the actual invocations and their
registered effects. The controller computes acceptance from all clause
statuses. Missing clauses, unknown clause IDs and empty evidence are rejected;
a global positive verdict cannot replace clause coverage. Segmentation retains
the complete original request, including decimal values and asset paths; it
does not generate additional requirements. Local and cloud routes use the same
contract. This strengthens omission detection, but the model can still reject
valid wording or misjudge coverage, so real native outcomes remain necessary.

The compact planning wire also exposes the actual controller-prepared preview,
registered final inspector and unconditional invocation behavior beside each
tool. Their internal checks need not be rediscovered through catalog searches.
Outcomes absent from those contracts still require additional implementation
and verification; the full native/script toolkit remains available.

### Selected-point Blender shape-key repair

`rigging.preview_shape_key_propagation(object_name)` reads the selected indices,
reference key and existing targets without posing the rig. Its revision covers
raw shape coordinates, selection, actual skin weights and local rig poses.
`rigging.propagate_shape_key_basis(object_name, expected_context_fingerprint,
sample_values=None, tolerance=0.0001)` copies reference coordinates only to the
selected points of existing non-reference relative keys. Null samples mean
`[0, 0.5, 1]`. Explicit lists must include zero. Native evaluated mesh samples
must preserve unselected deformation and keep selected points stable; raw
coordinates, rig, weights, animation and user context are checked as well.
Failure restores and verifies the old coordinates.

The operation is limited to one local editable single-user mesh and Key data
in Object mode: 2–32 keys, 100,000 mesh vertices, one million total key points,
1–2,048 selected vertices, bounded skin entries and rig bones. Locked target
keys, driven/active-NLA values, Show Only Shape Key and topology-changing
evaluations are refused. Temporary evaluated meshes are released. Undo stores
compressed coordinate data, not live native objects: eight checkpoints and
16 MiB total, with per-entry limits. `rigging.undo_shape_key_propagation`
reacquires exact native identities and refuses later geometry edits.

`rigging.inspect_shape_key_propagation(audit)` independently re-reads and
evaluates the mesh against the writer's bounded audit. It temporarily poses
shape values, restores them and is explicitly mutating/approval-required; it
is never a planning-time read. These operations reuse the existing registry,
prompt planner, bridge and action executor. Current live evidence is a small
skinned reproduction of a late-added tail corrupting facial shape keys, not
production facial-animation or large-character performance qualification.

### Referenced Maya animation merge

`animation.preview_reference_fbx(filepath, namespace="")` reads the FBX content
revision and exact referenced joint hierarchy/animation state. An empty
namespace resolves the selected reference; an explicit namespace is rooted
with `:`. The controller binds the preview to
`animation.merge_reference_fbx(filepath, expected_context_fingerprint,
namespace="")`. `animation.inspect_reference_fbx(audit)` independently reads
the updated native curves and reference revision.

This updates matching keyed translate/rotate/scale channels on the existing
referenced skeleton. It stages the source in a disposable namespace through
the FBX native import command, then applies curves through a Maya-native
undoable command. The general Maya file-import command cleared older undo
history in live Maya 2023 qualification, including with recording suspended;
the native route preserved it. Settings, selection, namespace, time, timeline
and units are restored even when another restoration step reports an error.
The animation clipboard is not used. No scene or reference file is saved.

FBX staging and history-preserving asset import share
`maya_tools.scene_identity.snapshot_scene_nodes(max_nodes=None)`. It walks the
native dependency graph, excluding its internal world root, without changing
selection, namespace or relative-name mode. Live ownership uses native object
handles, validity and object equality; handles stay inside one synchronous
operation and are never serialized. Hashes only index the snapshot; a collision
is rejected. This distinguishes two referenced rig instances even when their
file UUIDs match, and retains a pre-existing node after a rename.

`scene_uuids(max_nodes=None)` in the same module supplies the existing corrective
metadata's UUID set. UUID sets alone do not prove reference-instance ownership.
Maya 2023's argumentless `ls(uuid=True)` returns names; repeated list-argument
UUID lookups also retained Python strings in native allocation checks. Both
readers use the native graph instead. The 50,000-node import budget is
checked before staging; recovery can still identify newly imported nodes when
an import takes the scene above that entry budget.

Curve verification includes key times/values, weighted/fixed tangents,
infinity modes, breakdown/lock flags and intermediate native evaluations.
Post-edit protection failure undoes the edit and checks the original revision.
Locked, constrained, layered, shared or mismatched destination channels are
refused when the clip needs to edit them. This is animation merging, not
retargeting, rig-control solving, animation-layer composition or skinning.
The bounds are 64 MiB FBX, 256 joints, 50,000 keys and 50,000 scene nodes;
Maya undo must be enabled. Production rigs and other Maya versions still need
live qualification. Autodesk documents the distinction between add and update
import modes in its [FBX import command reference](https://help.autodesk.com/cloudhelp/2022/ENU/Maya-DataExchange/files/GUID-699CDF74-3D64-44B0-967E-7427DF800290.htm).

The existing `io.import_fbx` remains an asset-add operation. Its optional
`preserve_undo_history=True` uses a fresh namespace and the native command;
asset creation itself does not become an undoable curve edit. It cannot be
substituted for merging animation onto an existing reference.

On Windows, legacy FBX native commands use an ASCII-compatible short path for
non-ASCII filenames only after verifying that it identifies the same file.
The source is not renamed or copied. If Windows supplies no valid alias, the
operation reports the vendor-path limitation rather than substituting another
file. This branch was exercised with accented and Chinese filename characters
in Maya 2023; it does not establish platform-wide Unicode compatibility.

### Preservation prose and repeated state assignments

Retrieval/stage detection keeps terminal option labels such as “import
settings” inside explicit preservation prose from becoming an extra import
action. Real coordinated actions such as “preserve UVs and export textures”
or “keep the rig and import settings from a preset” remain available. The
original complete request still goes to planning and review.

An invoked contract can declare `repeat_effect="replace_native_state"` when
it completely assigns the named state. The compact planner rejects unrequested
identical assignments separated only by reads, allowing distinct arguments,
intervening edits and explicit repetition. This is an output-quality guard;
it does not grant automatic retry permission or bypass preview freshness.

## Native editor creation and portable inventory storage

The shared planner exposes bounded native editor creation candidates rather
than discarding every write when no single operation matches a composed
request. Related readback/runtime tools come from the existing Editor Python
API capability families. Discovery still grants no permission to execute.
Explicit simple named creations are omission-checked; exact names, slot counts
and unambiguous stack limits remain attached to their owning declarations.
Explanation requests and unrelated item limits do not become creation inputs.

Editor argument schemas retain array element types, optional defaults and
nonempty required identities. The selected project is supplied by execution
context, not generated by the model. Persistent asset IDs must exist in that
project or reference an earlier action's actual output. Item/inventory creators
return `asset_id`; their registered final inspectors read back capacity, stack
limit and logical item ID. These are create-once operations, not permission to
automatically retry a creation after a partial failure.

`TCEditorAPI.create_inventory_definition(name, capacity=9)` creates storage
capacity separately from optional equipment/quick/ability slot definitions.
`create_item_definition(name, item_id="wood", max_stack=99)` supplies each item's
stack limit. `execute_gameplay_system_asset(inventory_id, context=...)` accepts:

```json
{
  "inventory_slots": [null, null, null, {"asset_id": "ACTUAL_ITEM_ASSET_ID", "quantity": 98}],
  "pickup_requests": [{"asset_id": "ACTUAL_ITEM_ASSET_ID", "quantity": 3, "pickup_id": "pickup_1"}]
}
```

The portable gameplay runtime fills compatible existing stacks before empty
slots. The example fills slot four to 99 and puts the remaining two in slot
one. Returned `runtime_state.pickup_results` records requested, accepted and
remaining quantities, and its pending request list is cleared. Full inventories
retain explicit remainders. Different `instance_state` values (such as quality
or durability) do not merge. Input dictionaries and authored assets are not
modified; apply returned state to the authoritative inventory explicitly.

Storage is bounded to 4,096 slots, 4,096 requests and 128 KiB of instance-state
data per evaluation. Quantities must be positive integers; missing definitions
and malformed batches fail instead of inventing item limits. This is portable
gameplay execution, not graphical-player collision, world pickup deletion,
network authority, or save persistence. Those integrations require their own
end-to-end evidence.

Omitting `item_id` uses the asset name as a stable logical item ID. Inventory
and item definitions share structural validation before creation/update, so
malformed equipment slots, invalid capacities and stack limits fail before
writing an asset. The planner reads the same equipment-slot schema.

The action route reuses the existing native editor operation service and undo
journal for mutations, including its post-edit validation. Canonical receipts
carry the undo token/availability separately from the API result. Checkpoint
identity scans select only asset IDs, avoiding decoding all project metadata.
This is per-operation recovery; it does not claim atomic rollback of an entire
multi-action build.

## Progressive local planning and exact name hints

The compact local planner can begin with retrieved registered operations,
host-native `script.run` and readers, deferring the larger structured native
transaction schema. `dcc_composition_first_planning_enabled` controls this
default-on optimization. It uses the same canonical planner and executor.
An explicit `native_api.transaction` request keeps the complete toolkit.
`more_tools=true` discards every proposed call before restoring that toolkit;
semantic repair also restores it if requested outcomes are missing. No focused
tool list narrows the requested outcome or bypasses approval, scene freshness,
rollback or independent verification. The local context ceiling remains in
force; this does not establish that every request fits an 8K window.

Automatically prefetched API classes can appear as discovery catalogs in the
model projection. Exact reflected definitions remain in controller evidence.
A `dcc_native_api_schema` request for that class or member upgrades the existing
candidate to its full definition. Explicit API paths in the original prompt
also retain their definitions. Catalog names alone are not argument/property
contracts or execution authority; native struct argument definitions remain
available through the existing schema discovery path.
`full_definition_available` is true only when the stored class reflection
explicitly reports complete members and, where present, complete properties.
A truncated or unknown-completeness catalog still offers `definition_request`;
requesting a path does not establish that its entire contract was retrieved.

`planning_timing.input_preparations` reports prepared system/wire sizes, grouped
context sizes, reserved output and the configured context ceiling, including
pre-inference context failures. It contains counts rather than scene values,
object names, prompts or source code. The context reservation is the existing
character-based estimate, not measured model tokens. Decoder-schema size is
reported separately. A prepared input is not a model call or successful task.

Maya and Blender's existing `scene.development_context` accepts optional
`candidate_targets`, up to 16 literal names of at most 1,024 characters each.
The native collector resolves existing exact names and includes their normal
identity/revision fingerprints. Maya resolution is rooted in the root namespace;
ambiguous leaves and wildcard/component hints do not bind targets. Unmatched
hints can be group names, literal values or aliases. They do not establish
absence and never authorize creating or editing anything.

The shared `read_development_context(..., candidate_targets=[...])` wrapper
supports these hints with up to eight explicit targets in a focused read and
uses the existing 16-object host cap. The initial prompt collector supplies
bounded quoted-name hints where this adapter contract is available. Successful
resolutions become ordinary target names in the existing freshness snapshot,
so a later secondary-object edit invalidates the plan. Larger hint lists retain
explicit coverage metadata; remaining names require focused inspection.

Registered reads from the audited stateless Maya/Blender development-context
modules also refresh their accessible Python source when its file revision
(path, nanosecond timestamp and size) changes. Unchanged source reuses the same
module. A changed revision is compiled into fresh globals before publishing
the new module binding, so removed helpers do not linger and a compile/exec
failure keeps the previous binding intact. Missing previously readable source
refuses the opted-in read instead of invoking cached code. Direct source reads
avoid same-second bytecode-cache reuse. Frozen/binary modules without an
accessible source file retain their installed update/restart path.

This policy is restricted to registered nonmutating calls in those two audited
context modules. Ordinary function calls, stateful rigging modules and undo
checkpoint stores do not opt in. Their generated bridge requests do not include
the refresh machinery. Source initialization must remain stateless; this is
not a general plug-in reload or a scene transaction.

### Blender pose-constraint dependency inspection

The existing `scene.inspect_dependencies` accepts
`include_pose_constraints=true` and an optional `pose_bones` array. Without a
bone filter, it scans at most 256 pose bones across visited armatures. A filter
contains up to 32 exact names and requires one exact root armature; only that
armature's named pose bones are scanned. Missing bones, exhausted object/edge
or owner/property budgets, and malformed options fail instead of returning a
partial graph. Default calls do not scan pose bones.

The opt-in v2 result adds `pose_constraints`, native owner paths, writable RNA
settings, target/pole Object edges and bone subtargets. Armature constraint
multi-target entries include their actual weights. Muted constraints remain
inspectable. Unhandled collection inputs are disclosed. Same-armature bone
edges are retained but excluded from object-level cycle components; these
components cannot prove bone evaluation cycles or deformation quality.

Blender dependency/IK/constraint requests receive this existing read operation
in the shared resolver's workflow toolbox, including relevant preservation
clauses. The model must still choose the actual read options and native repair.
No reader automatically changes the rig or grants edit authority. This graph
remains diagnostic evidence and is not an edit freshness binding.

### Blender rig revision binding

The existing `scene.development_context` snapshot now binds authored pose-bone
constraint settings and direct target/pole/custom-space identities, subtargets
and transforms into its armature pose revision. Armature constraint entries
include their weights. Foreign target bones include ancestor rest/local
transforms, channel representation and authored constraint settings. Their
ancestor hashes are memoized within one read, so overlapping chains do not
repeatedly traverse or serialize the same ancestors. No cache survives the read.

Object and direct target revisions include stored local/delta/parent-inverse
inputs as well as the observed world matrix. This detects immediate authored
changes before an explicit dependency-graph refresh. The revision data stays
in controller hashes rather than expanding model context with all constraints
or ancestor chains. Use the existing focused dependency reader for details.

Each armature revision caps 1,024 constraint owners, 65,536 RNA fields, 256
foreign Object/subtarget pairs, 32 targets per Armature constraint, 256 ancestors
per foreign target chain and 2,048 unique foreign ancestor bones. Limits apply
even when a parent chain has already been memoized. Exhaustion refuses an edit
binding; it does not return an apparently complete partial snapshot.

The existing shared preflight re-reads these snapshots before an approved
mutation. This does not cover unlimited transitive target dependencies, target
geometry, constraint Action contents, pose-bone custom control properties,
drivers, NLA or evaluated deformation. Those need focused facts and independent
checks; a revision match alone does not prove a rig works correctly.
