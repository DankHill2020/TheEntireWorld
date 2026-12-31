# Unreal Smart Operations

## Project-aware Blueprint development

The updated Unreal bridge can save a writable Blueprint package under `/Game/`
when revision control is enabled but disconnected. It writes just that package,
without attempting checkout or changing filesystem permissions. Read-only
files and older bridge builds without the non-interactive writer are rejected
before editing. Use `save=false` to leave edits open for review.

UI and public-API planning now share `blueprint.development_context`. It uses
the existing semantic collector to read the actual target's parent, component
classes, variable types/defaults, graph inventories and referenced Blueprints.
References are followed from project evidence rather than fixed ability or
manager naming patterns. This query does not open editors, compile or save.

The default context is bounded to 12 assets and 14,000 characters, preserving
each inspected asset's identity before adding detail. Truncation and unavailable
sections are explicit. Use `graph_names` with an exact target path to obtain
node names, pin types/defaults, directions and links. Existing variable getter
and setter pin signatures carry their observed graph/node provenance. A graph named in the request
is included automatically when it fits. The planner requests missing detailed
graph evidence before rewiring a known existing graph.

For example, use the MCP/public DCC gateway operation:

```json
{"operation":"blueprint.development_context","params":{"asset_path":"BP_Hero","query":"Explain the current activation gate","graph_names":["CanActivate"]}}
```

Live evidence supplies full implementation revision fingerprints to the shared
ActionGraph executor. A changed/deleted referenced Blueprint blocks an edit
until a fresh proposal is generated. Exact user targets outrank Content Browser
selection; resolving "our character" excludes selected non-pawn components.
Unique display-name references such as "on LesterPhoenix" resolve from registry
metadata before selection. Duplicate names require disambiguation; a request to
add Sprint to the current character does not silently target a Sprint component.

`blueprint.apply_graph_spec` can reuse an inspected node with
`{"id":"return","existing_node":"K2Node_FunctionResult_0"}`. It also supports
`variable_get`/`variable_set` member names and `function_entry:true` /
`function_result:true` selectors. Function selectors require exactly one match;
multiple return nodes require an exact inspected name. A node specifies exactly
one creation/selection mode. Existing nodes retain their layout unless a new
position is explicitly requested. Requested links are read back after compile
and before saving.

Failed graph edits explicitly restore added nodes/variables, original links,
pin defaults, layout and binding metadata, then compare the full implementation
fingerprint. Cancelling an Unreal transaction alone is not a rollback. An
incomplete restoration is reported and must not be automatically replayed.

The native node-action inspector reads actual pins through Unreal's cached
node templates without duplicating project assets. Older loaded bridge binaries
that return only action metadata stop planning with a repair diagnostic rather
than repeat model calls or guess pins. The legacy disposable-probe operation
requires a mounted `/Game/` destination, verified ownership/cleanup and available
revision control when enabled; it is not a read-only discovery fallback.

Blueprint saving checks Unreal's revision-control availability first, preventing
the disconnected-provider checkout dialog path. `save:false` keeps a compiled
edit available for review without saving or attempting checkout. This does not
disable or change the project's revision-control configuration.

These mechanisms provide context and safe editing; they do not by themselves
qualify arbitrary prompt comprehension or prove gameplay, rendering, networking,
or world-dependent ability behavior. A failed/slow model plan remains a failure.

## Safe development and AI Blackboard contracts

`blueprint.create_variable` accepts `instance_editable` so a requested gameplay
flag can be exposed without a separate native-call workaround. Omitting it
preserves existing editability.

`blueprint.evaluate_boolean_gate` evaluates explicit Boolean cases through the
real Blueprint VM on temporary component instances or deferred Actor/Pawn/Character
instances in an isolated preview world. It reports actual results,
member defaults/editability and a source-fingerprint comparison. It does not
write class defaults, save assets or invoke global undo. The native validator
accepts only no-argument Boolean functions built from self-member Boolean reads,
Boolean-only pure Kismet math, entry/return and reroute nodes. It rejects custom
native constructors, Blueprint teardown-event overrides on Actors, and
world-dependent or side-effecting graphs. Actor construction scripts and BeginPlay
are not run; the active level is never used for evaluation.
This proves the tested gate behavior, not an entire ability or a gameplay world.

`blueprint.set_boolean_expression` authors an existing no-argument Boolean function
through `blueprint.apply_graph_spec`'s underlying transaction implementation. For example:

```python
api.dcc.unreal.call("unreal_tools.boolean_graph.set_boolean_expression", kwargs={
    "blueprint_path": "/Game/Abilities/BPC_AbilityGate", "graph_name": "CanActivate",
    "expression": "not bAlreadyActive and (not bInputBlocked or bIgnoreInputBlock)",
    "variables": [
        {"name": "bInputBlocked", "default_value": False, "instance_editable": True},
        {"name": "bIgnoreInputBlock", "default_value": False, "instance_editable": True},
    ], "save": False,
})
```

Expressions accept exact Boolean member names, parentheses, `and`/`or`/`not`, Boolean
literals and comparisons to Boolean literals. Calls, attribute access, arbitrary code,
and more than six input flags are rejected. New declarations cannot overwrite existing
members. Native nodes and variables are compiled, every input combination is evaluated
in the actual VM, and defaults/editability are checked before any optional save.
The original graph is restored on failure. This is a restricted Boolean authoring
operation; it does not implement arbitrary gameplay, latent functions or event graphs.

For an additive restriction, pass `preserve_existing=True` and make `expression`
only the new guard, such as `not bStunned`. The compiler retains the original
return-value subgraph and ANDs its output with this guard. It observes the old
function in the actual VM first, then verifies every combined input against that
independent baseline. Repeated guard additions preserve existing node identities;
they do not ask the model to reconstruct previous AND/OR or bypass logic.
The six-input limit covers the original function and the guard together.

Focused supported functions include a compact `boolean_baseline`: exact member
order and actual VM outputs, with unchanged-source confirmation. Unsupported
graphs have no such proof. Explicit preservation requests are checked against
these observations before preview. New flags cannot shadow inherited members;
parent members are resolved through actual inheritance rather than unrelated
component assets. The native counterpart accepts the same `preserve_existing`
option and verifies the combined result through its own runtime.

The shared planner validates expression syntax and verified member identities before
preview. Explicit rules such as “returns false when bActive is true” also receive a
counterexample check. This catches that precise contradiction; it is not a proof that
all natural-language requirements were understood. Focused Boolean context preserves
all node/pin connections while compacting repetitive scalar type exports. Mutating
requests cannot complete with inspection alone, and explicit unsaved requests bind
supported `save` arguments to `False`.

An isolated local-GPU follow-up added a stun restriction in 7.6 seconds of planning
and 0.4 seconds of execution, then passed 16 independently specified VM cases.
A second native guard passed 32 cases. A separate 100-query context soak executed
1,600 VM cases, preserved the source fingerprint, and kept the preview-world count
at two after each synchronous collection. Its mean context collection time was
11.5 ms. These are measured fixtures, not general latency or gameplay guarantees.
Headless commandlet fixtures explicitly retain references to unsaved assets;
unreferenced unsaved assets can otherwise be unloaded by forced collection.

The native engine counterpart is `native.set_gameplay_boolean_expression`. It edits
one `logic.boolean_gate` output node in an existing native event graph, preserves
other nodes/connections, and verifies all cases through the actual native graph runtime.
The shared bounded Boolean semantics lower to native postfix instructions for the
packaged player as well. Native event-graph output nodes and Unreal named functions
have different interfaces; this pairing claims Boolean behavior support, not identical
graph layouts or whole-engine parity.

The native editor counterpart, `evaluate_gameplay_boolean_gate`, executes an
existing gameplay-class graph in isolated runtime contexts and checks an exact
output path for each case. Native event graphs and Unreal function graphs have
different layouts; the counterpart uses the actual native graph runtime.

Plans that mix edits with unresolved capability discovery remain incomplete.
The shared planner resolves those prerequisites before permitting partial edits.

`blueprint.add_function` reuses matching input/output pins when repeated and
rejects incompatible parameter types. `blueprint.apply_graph_spec` persists
the mapping from logical node IDs to Unreal node names, avoiding duplicate
nodes on retries. A node may use an exact reflected `function_path` such as
`/Script/Engine.KismetMathLibrary:Subtract_DoubleDouble` instead of an ambiguous
palette caption. Compilation status and save success must pass before success
is reported.

Runtime function checks can instantiate a generated component class and invoke
its reflected methods through `Object.call_method`. Check both returned values
and stored variables: pure Blueprint expressions can reevaluate after a state
write, so a compiled graph can still return the wrong result. These function
checks do not require taking desktop focus or launching PIE; gameplay worlds,
animation, rendering and networking still need their own live qualification.

`asset.create_by_class_path` preserves an existing asset. A matching class and
empty creation properties returns `already_exists`; a different class or new
properties on an existing asset requires an explicit edit. Creation never
silently replaces an existing asset through this Python operation.

`blackboard.set_schema` validates all keys before allocating subobjects,
supports `base_class` for Object/Class keys, reuses an identical schema, and
restores the previous keys when readback or saving fails. Use an Actor class
for a Move To target, for example:

```json
{"name": "Enemy", "type": "object", "base_class": "/Script/Engine.Actor"}
```

`behavior_tree.author_task_graph` checks Move To keys before editing a graph.
They must be Vector keys or Object keys constrained to Actor (or a subclass).
An unconstrained UObject key cannot supply a valid navigation target. Both
editor connections and runtime key selectors must pass readback; graph
creation alone does not prove gameplay navigation or perception.

The public Python API and MCP gateway share `run_native_transaction` for
composed native workflows. See [Native host APIs](NATIVE_DCC_API.md) for
postconditions, session binding, bounded readbacks, and recovery contracts.

Tech Connector should treat Unreal as a project-aware editor host, not as a place to
run arbitrary generated Python.

The intended flow is:

```text
scan -> classify -> plan -> execute approved operation -> validate -> report
```

## UI Entry Points

```text
Tools > Connected Applications > Unreal Engine > Open Unreal Engine
Tools > Connected Applications > Unreal Engine > Start / Stop Unreal Indexer
Tools > Connected Applications > Unreal Engine > Scan Project
Tools > Connected Applications > Unreal Engine > Index Unreal Docs
Tools > Connected Applications > Unreal Engine > Project Asset Scan
Tools > Connected Applications > Unreal Engine > Project Snapshot
Tools > Connected Applications > Unreal Engine > Debug Project / Find Broken
Tools > Connected Applications > Unreal Engine > Loaded Level Scan
Tools > Connected Applications > Unreal Engine > Inspect Asset / Blueprint
Tools > Connected Applications > Unreal Engine > Create Python Wrapper from C++
Tools > Connected Applications > Unreal Engine > Show Safe Operation Catalog
Tools > Connected Applications > Unreal Engine > Capability Validation
Tools > Connected Applications > Unreal Engine > Skeletons
Tools > Connected Applications > Unreal Engine > Meshes
Tools > Connected Applications > Unreal Engine > Call Function
Tools > Connected Applications > Unreal Engine > Undo Last Command
```

`Project Asset Scan` uses the current HTTP bridge and the existing
`unreal_tools.get_skeletons.get_all_assets_of_type` function to inventory core
asset classes under `/Game/`.

`Project Snapshot` runs a loaded-level scan and a project asset scan, then
returns both as one structured context bundle. Use this before asking the model
to create or modify gameplay, animation, Blueprint, or motion matching systems.

Tech Connector automatically runs `Project Snapshot` once when the Unreal HTTP bridge
is detected as connected. The cached snapshot is added to later Unreal prompts
so the model starts from real project facts instead of guessing asset paths.

`Loaded Level Scan` targets a stable Unreal-side endpoint:

```text
unreal_tools.level.scan_loaded_level
```

If the Unreal project does not expose that function yet, add it on the Unreal
Python side instead of letting the model improvise raw editor code.

## Operation Catalog

Character distance optimization uses `skeletal.configure_distance_lods` and
`skeletal.inspect_lods`. Requests can specify `triangle_ratios` and
`screen_sizes`; the native bridge reads back actual triangle counts and refuses
to report completion when successive LODs do not reduce geometry. The base LOD
is preserved by the native distance workflow. These operations require a bridge
build containing `ConfigureSkeletalMeshDistanceLODs` and
`InspectSkeletalMeshLODs` for complete native readback.

`physics.create_physics_asset` fits capsules to weighted mesh vertices, orients
them to their bones, and generates hierarchy constraints. Its small-bone cutoff
scales with model bounds. Physics inspection includes each capsule's radius,
cylinder length, total length, center, and rotation. Existing mismatched assets
are rejected instead of overwritten.

Generated PBR parameters and owned MetaSound oscillator frequencies update in
place. Unknown graph layouts require inspection rather than delete/recreate.
The native save helper returns failure for read-only assets instead of routing
an ordinary save failure through Unreal's fatal error device.

The typed operation catalog lives in:

```text
services/unreal_operation_service.py
```

It defines read-only and mutating operations with:

```text
operation key
display label
Unreal function path
required parameters
default optional parameters
whether the operation mutates the project
```

Representative operation keys:

```text
project.snapshot
level.scan_loaded
navigation.open_content_browser
navigation.open_asset
navigation.open_window
navigation.load_level
assets.dependencies
assets.inspect
blueprint.scan
blueprint.add_component
animation.find_compatible
animation.create_anim_bp
motion_matching.create_database
niagara.*
physics.*
blueprint.create_from_template
blueprint.compile
gameplay.prototype_from_template
validate.references
project.debug
rollback.latest
```

This list is intentionally representative. The authoritative current list is
the live catalog returned by `operation_catalog()` in
`services/unreal/unreal_operation_service.py` or by the menu action
`Show Safe Operation Catalog`. The catalog now also includes asset management,
level selection/deletion, Blueprint graph/function/variable operations,
animation state-machine operations, Sequencer, Niagara, PhysicsAsset,
retargeting, Control Rig, Motion Matching, and project reference/refactor
operations. Mutating entries are flagged with `mutates_project` and must pass
confirmation policy before execution.

Navigation requests such as opening a bare Blueprint name, Content Browser
folder, editor window, or level are parsed into the `navigation.*` operations.
These operations use the existing Unreal HTTP bridge and should inspect the
parsed bridge response payload, not only the outer transport envelope.

## Project Snapshot

Before asking the model to build animation trees, motion matching sets,
Blueprint setups, or gameplay prototypes, gather a snapshot:

```json
{
  "current_level": "/Game/Maps/TestArena",
  "actors": [],
  "skeletal_meshes": [],
  "skeletons": [],
  "animation_sequences": [],
  "animation_blueprints": [],
  "pose_search_databases": [],
  "blueprints": [],
  "input_actions": [],
  "input_mapping_contexts": [],
  "game_modes": [],
  "plugins_enabled": [],
  "warnings": []
}
```

The model should reason over this snapshot instead of guessing asset names or
paths.

## Safe Mutation Rule

Mutating operations should be explicit and typed. The model should produce an
intent like this:

```json
{
  "intent": "create_animation_prototype",
  "operation": "motion_matching.create_database",
  "requires_approval": true,
  "params": {
    "skeleton_path": "/Game/Characters/Hero/SK_Hero_Skeleton",
    "animation_paths": [
      "/Game/Characters/Hero/Animations/Run_Fwd",
      "/Game/Characters/Hero/Animations/Stop"
    ],
    "asset_path": "/Game/Characters/Hero/MotionMatching/MM_Hero_Locomotion"
  },
  "validation": ["validate.references", "blueprint.compile"]
}
```

The Unreal side owns the actual implementation. Tech Connector sends a known
operation payload through the HTTP bridge.

When a capability is not reachable from current Python/editor APIs, Tech Connector
can preview a reflected C++ wrapper plugin through:

```text
Tools > Connected Applications > Unreal Engine > Create Python Wrapper from C++
```

This path is opt-in through the `Allow Unreal C++ bridge` / `UE C++` setting.
It generates an `AIStudioBridge` wrapper plan first and only writes wrapper
files when the apply step is explicitly requested.

## Unreal-Side Endpoints To Add

The next Unreal Python package should implement these stable functions:

```text
unreal_tools.level.scan_loaded_level
unreal_tools.navigation.open_content_browser
unreal_tools.navigation.open_asset
unreal_tools.navigation.open_window
unreal_tools.navigation.load_level
unreal_tools.assets.get_dependencies
unreal_tools.assets.inspect_asset
unreal_tools.blueprint.scan_blueprint
unreal_tools.animation.find_compatible_animations
unreal_tools.animation.create_or_update_animation_blueprint
unreal_tools.motion_matching.create_pose_search_database
unreal_tools.blueprint.create_from_template
unreal_tools.blueprint.compile_blueprint
unreal_tools.gameplay.prototype_from_template
unreal_tools.validate.references
unreal_tools.rollback.latest
```

Prefer template-backed creation first. Add raw Blueprint graph editing later,
after scan, validation, and rollback are reliable.

## Example Endpoint: Loaded Level Scan

The Unreal-side function should return simple JSON-serializable data. Avoid
returning raw UObject instances.

```python
import unreal


def scan_loaded_level():
    editor_subsystem = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
    level_subsystem = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    world = editor_subsystem.get_editor_world()

    actors = []
    for actor in unreal.EditorLevelLibrary.get_all_level_actors():
        components = []
        for component in actor.get_components_by_class(unreal.ActorComponent):
            components.append({
                "name": component.get_name(),
                "class": component.get_class().get_name(),
            })
        actors.append({
            "name": actor.get_name(),
            "class": actor.get_class().get_name(),
            "path": actor.get_path_name(),
            "label": actor.get_actor_label(),
            "tags": [str(tag) for tag in actor.tags],
            "components": components,
        })

    selected = [
        actor.get_path_name()
        for actor in unreal.EditorLevelLibrary.get_selected_level_actors()
    ]

    return {
        "current_level": world.get_outer().get_path_name() if world else "",
        "actor_count": len(actors),
        "actors": actors,
        "selected_actors": selected,
        "dirty": bool(level_subsystem.get_levels(world)) if world else False,
    }
```

## Example Endpoint: Asset Dependencies

```python
import unreal


def get_dependencies(asset_path, recursive=True):
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    options = unreal.AssetRegistryDependencyOptions(
        include_soft_package_references=True,
        include_hard_package_references=True,
        include_searchable_names=False,
        include_soft_management_references=True,
        include_hard_management_references=True,
    )
    deps = registry.get_dependencies(asset_path, options)
    result = {
        "asset_path": asset_path,
        "dependencies": [str(dep) for dep in deps],
    }
    if recursive:
        seen = set(result["dependencies"])
        queue = list(seen)
        while queue:
            item = queue.pop(0)
            for dep in registry.get_dependencies(item, options):
                dep = str(dep)
                if dep not in seen:
                    seen.add(dep)
                    queue.append(dep)
        result["recursive_dependencies"] = sorted(seen)
    return result
```

## Example Endpoint: Inspect Asset

Use this for any specific asset path. It should return the generic facts first,
then specialized data when the asset class is known.

```python
import unreal


def inspect_asset(asset_path):
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    asset_data = registry.get_asset_by_object_path(asset_path)
    if not asset_data.is_valid():
        asset_data = registry.get_asset_by_package_name(asset_path)
    if not asset_data.is_valid():
        raise RuntimeError("Asset not found: {}".format(asset_path))

    tags = {}
    for key, value in asset_data.tags_and_values:
        tags[str(key)] = str(value)

    return {
        "asset_path": str(asset_data.object_path),
        "package_name": str(asset_data.package_name),
        "asset_name": str(asset_data.asset_name),
        "asset_class": str(asset_data.asset_class_path.asset_name),
        "package_path": str(asset_data.package_path),
        "tags": tags,
    }
```

## Example Endpoint: Scan Blueprint

The goal is to explain what a Blueprint does without opening graph editing yet.
Return functions, variables, components, interfaces, parent class, and high-level
graph feature names.

```python
import unreal


def scan_blueprint(asset_path, include_graphs=True, include_defaults=True):
    asset = unreal.EditorAssetLibrary.load_asset(asset_path)
    if not asset:
        raise RuntimeError("Blueprint not found: {}".format(asset_path))

    generated_class = asset.generated_class() if hasattr(asset, "generated_class") else None
    parent_class = asset.parent_class.get_name() if getattr(asset, "parent_class", None) else ""

    variables = []
    for var in unreal.BlueprintEditorLibrary.get_blueprint_variables(asset):
        variables.append({
            "name": var.var_name,
            "type": str(var.var_type),
            "category": str(var.category),
        })

    functions = []
    for graph in unreal.BlueprintEditorLibrary.get_all_graphs(asset):
        graph_name = graph.get_name()
        nodes = unreal.BlueprintEditorLibrary.get_graph_nodes(graph) if include_graphs else []
        functions.append({
            "name": graph_name,
            "node_count": len(nodes),
            "features": sorted({node.get_class().get_name() for node in nodes})[:100],
        })

    components = []
    if generated_class:
        cdo = unreal.get_default_object(generated_class)
        for comp in cdo.get_components_by_class(unreal.ActorComponent):
            components.append({
                "name": comp.get_name(),
                "class": comp.get_class().get_name(),
            })

    return {
        "asset_path": asset_path,
        "parent_class": parent_class,
        "generated_class": generated_class.get_name() if generated_class else "",
        "variables": variables,
        "functions": functions,
        "components": components,
        "interfaces": [iface.get_name() for iface in getattr(asset, "implemented_interfaces", [])],
    }
```

Some Unreal Python builds expose different Blueprint editor helpers. Keep this
endpoint stable at the Tech Connector boundary even if the implementation needs
version-specific branches inside Unreal.

## Planning Prompt Shape

When a user asks for a prototype, feed the model:

```text
1. Project Snapshot output
2. User goal
3. Safe operation catalog
4. Relevant endpoint examples
```

Ask for a plan first:

```json
{
  "goal": "prototype third-person motion matching",
  "uses_existing_assets": true,
  "required_assets": ["skeleton", "compatible animations", "pose search schema"],
  "proposed_operations": [
    "animation.find_compatible",
    "motion_matching.create_database",
    "animation.create_anim_bp",
    "validate.references"
  ],
  "needs_confirmation": true
}
```

## Prototype / Create / Implement Mode

Natural Unreal requests that include words like `prototype`, `create`, or
`implement` are treated as editor-operation requests, not ordinary chat and not
asset inventory shortcuts.

Example:

```text
Unreal implement a rock climbing feature with animation slots
```

Tech Connector should:

```text
1. Ensure a Project Snapshot exists.
2. Use the snapshot as asset context.
3. Ask the Unreal operation layer to inspect candidate assets and Blueprints.
4. Scan Blueprint variables, functions, components, accessible functions, and
   connectable properties.
5. Find compatible animation assets when animation or anim graph work is needed.
6. Create required animation slots or prototype assets through controlled
   templates.
7. Validate references and compile touched Blueprints without saving unless the
   user explicitly requests save.
```

The UI routes these requests to:

```text
gameplay.prototype_from_template
validate.references
```

The operation payload includes:

```json
{
  "asset_awareness": {
    "scan_all_assets_first": true,
    "inspect_candidate_blueprints": true,
    "scan_blueprint_variables": true,
    "scan_blueprint_functions": true,
    "scan_accessible_functions": true,
    "scan_connectable_properties": true,
    "find_compatible_animations": true,
    "create_animation_slots": true,
    "prefer_existing_assets": true
  }
}
```

## Debug / Diagnose Mode

Natural Unreal requests that include `debug`, `diagnose`, `what is broken`,
`fix`, `errors`, `warnings`, or `not working` are routed to project diagnostics.

Example:

```text
Unreal debug full project and tell me what is broken
```

Tech Connector should:

```text
1. Gather a Project Snapshot.
2. Validate references.
3. Compile Blueprints when supported.
4. Report broken references, missing assets, Blueprint compiler errors/warnings,
   invalid parent classes, missing interfaces/functions, animation mismatches,
   and a recommended fix order.
5. Leave save disabled unless the user explicitly requests saving.
```

The UI routes these requests to:

```text
project.debug
```

Scoped examples:

```text
Unreal diagnose /Game/BP_Player
Unreal fix compile errors in /Game/BP_Player and /Game/UI/WBP_Menu
Unreal debug full project no compile
```

## Scoped collision response diagnosis

For a procedural actor that misses Visibility traces, inspect that actor's
components, probe the actual editor-world collision, and change the specific
component's Visibility response through `physics.set_collision_responses`.
Use `physics.probe_collision_trace` with `expect_hit=true` afterward. Changing
an entire collision profile is unnecessary when only one channel is requested.
Both operations require an exact current-world actor; multiple components
require an exact component name/path or an explicit all-components selection.
They do not load assets, start PIE, save maps, or display debug drawing.

## Verified batch static-mesh LOD authoring

`assets.preview_static_mesh_lods(asset_paths)` captures exact project mesh
identities, native LOD/reduction/build settings, source positions/topology,
screen thresholds and authored material state. The shared planner binds this
read to `assets.configure_static_mesh_lods(asset_paths, triangle_ratios,
screen_sizes, expected_context_fingerprint)`; models do not invent revisions.
Ratios are fractions, for example `[1, 0.5, 0.25]`, with corresponding manual
screens such as `[1, 0.5, 0.2]`.

The writer generates actual native geometry and checks render triangle counts,
thresholds, unchanged LOD0 source/render geometry and build settings, material
assignments and authored UV-density overrides. Derived automatic UV density
may recalculate. `assets.inspect_static_mesh_lods(audit)` performs separate
native readback using the actual writer result. These operations never save
assets or switch levels. They do not certify visual transitions, UV/normal
fidelity of reduced geometry, Nanite behavior, or production-sized assets.

Each batch has 1–8 project meshes and 1–8 LODs. Source and render geometry are
independently bounded to 100,000 triangle corners plus vertices per batch.
Recovery is proved on disposable native meshes before target edits. Failures
restore and verify touched assets; failed recovery retains its native backups
and reports that attention is required. Unreadable state cannot authorize a
blind undo. `assets.undo_static_mesh_lods(checkpoint_id)` supports verified
undo/redo and refuses later edits. The native checkpoint cache holds two
entries; eviction or closing the host expires a checkpoint.

The native reflection setter now accepts `save=False` for protected properties
needed during unsaved recovery. Existing three-argument native calls retain
`save=True`. A transient object cannot be saved and does not enter project
transaction history. An older plugin without the optional save argument is
reported as requiring an update; the wrapper never silently saves instead.

Watched StaticMesh context now includes bounded native LOD counts, reductions,
screen thresholds, materials and bounds. Unsaved changes in those fields
invalidate focused context. Source geometry/UV changes still require the
focused preview rather than a claim that the asset registry saw them.

## Native runtime spline sweeps

`blueprint.create_spline_sweep(asset_path, path_points, profile_points,
closed=False, miter_limit=4.0, save=False)` creates a new DynamicMeshActor
Blueprint using native Geometry Script nodes. Path points are local 3D
coordinates; the simple, closed profile is a list of `[right, up]` pairs in
Unreal units. Do not repeat the first point. A rectangular wall profile of
`[[-10,0],[10,0],[10,300],[-10,300]]` is 20 units thick and 300 high.

`PathSpline` and `SweepProfile` remain editable. BeginPlay builds the mesh;
call the Blueprint's `RebuildSweep` function after runtime path/profile edits.
No Python interpreter or per-frame polling is used by that generated graph.
Paths are linear. Miters are bounded; self-intersecting paths and very sharp
corners still need geometric review. Creation requires Geometry Script,
refuses existing target packages and defaults to unsaved authoring. A failed
new asset is retained for inspection rather than silently overwritten.

`blueprint.inspect_spline_sweep(asset_path)` independently reads actual path
and profile defaults, closed state and graph connections without compiling,
saving, spawning actors or entering PIE. The creation operation declares this
inspector in the shared action catalog. Runtime visibility, collision,
navigation and packaged-platform support require additional execution evidence.

Blueprint variable/function authoring now resolves primitive, native struct,
object-reference and array pin types through the public type factories.
Unknown type names fail explicitly instead of accepting Unreal's implicit
integer fallback. `create_from_template` accepts `save=False`; existing
callers retain its `save=True` default.
