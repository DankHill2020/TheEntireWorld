# Direct DCC Bridge

The Studio separates two kinds of requests.

## Local authorization boundary

Official direct-host requests include a short-lived random bridge capability
issued after Tech Connector validates the signed entitlement. The capability is
restricted to supported host IDs, lasts no more than 12 hours, and is removed
when the standalone application exits, the installation is deactivated, or the
user signs out. It contains no account, project, scene, or financial metadata.

The capability is added automatically. Do not place it in scripts, logs,
screenshots, bug reports, project files, or source control. A bridge reporting
`bridge_authorization_required` should be recovered by opening and activating
Tech Connector—not by disabling the bridge check.

This is a local same-user authorization boundary, not a sandbox against malware
already running as that operating-system user. The session file is a bearer
capability protected by a short lifetime and the user's application-data
permissions. Any process that can read that user's private files or modify the
installed client must be treated as already inside the local trust boundary.

## 1. Direct Host Actions

Fast deterministic calls that do not need the LLM.

```text
UI -> Maya authenticated JSON socket -> result
UI -> Unreal HTTP bridge -> result
UI -> Blender socket bridge -> result
UI -> Substance Painter socket bridge -> result
UI -> MotionBuilder socket bridge -> result
UI -> Unity socket bridge -> result
```

Use these for:

```text
current selection
current file
scene objects
asset lists
logs
simple tool calls
prototype/create/implement requests through known host package endpoints
debug/diagnose requests through known host package endpoints
```

For adding more apps, see `BRIDGE_ARCHITECTURE.md`.

For project-aware prototype/debug behavior across hosts, see
`DCC_SMART_OPERATIONS.md`.

## 2. LLM Reasoning

Requests that require planning, searching, generation, or explanation.

```text
UI -> MCPHost / LLM -> tools -> result
```

Use this for:

```text
find the right function
explain code
generate a tool
plan a rigging workflow
modify a system
```

## Maya

Maya direct actions use a bounded localhost JSON socket. The server validates
the automatically supplied host session before decoding code, then schedules
execution on Maya's main thread and returns structured JSON. Natural chat
prompts can route built-in generated Maya operations through that bridge for
navigation, selection, connections, constraints,
materials, skinning, `maya.cmds`, `maya.api.OpenMaya`, legacy `maya.OpenMaya`,
and importable `maya_tools.*` calls.

Examples:

```text
Maya frame selection.
Maya connect ctrl.tx to joint.rx.
Maya parent constrain hand_CTRL to wrist_JNT with offset.
Maya bind skin mesh body_GEO with root_JNT spine_JNT.
Maya call maya.cmds.setAttr args ["ctrl.tx", 4].
Maya use maya.api.OpenMaya.MSelectionList.
```

## Unreal

Unreal direct actions use the Tech Connector HTTP bridge:

```text
http://127.0.0.1:12347
```

Payload:

```json
{
  "function": "unreal_tools.get_skeletons.get_all_assets_of_type",
  "args": ["Skeleton", "/Game/"],
  "kwargs": {},
  "bridge_session": "<automatically supplied; never hardcode>"
}
```

`Unreal Call` reads the input box as either a function path:

```text
unreal_tools.get_skeletons.get_all_assets_of_type
```

or JSON:

```json
{"function":"unreal_tools.get_skeletons.get_all_assets_of_type","args":["Skeleton","/Game/"],"kwargs":{}}
```

The Unreal menu also exposes indexer/doc-index actions, project/debug scans,
capability validation, typed operation catalog display, and preview-first C++
wrapper generation for Python-inaccessible capabilities. Natural navigation
prompts can route to typed operations for opening Content Browser folders,
assets, editor windows, and levels.

## Blender

Blender direct actions use the Blender Tech Connector add-on, which starts a
localhost socket bridge inside Blender.
Natural chat prompts can route generated Blender operations through this bridge
for `bpy` scripting/API calls, navigation, selection, primitive creation, and
material edits even before a repository `blender_tools` package exists.

Examples:

```text
Blender run bpy.ops.mesh.primitive_cube_add kwargs {"size": 2}.
Blender create cube named TestCube.
Blender frame selection.
Blender create material heroMat red.
```

Setup:

```text
Start Tech Connector. It will install/update the Blender startup bridge when it can
find a Blender user folder.
Restart Blender if Tech Connector says the bridge was installed or updated.
Use Tools > Connected Applications > Blender in Tech Connector.
```

Manual options:

```text
Tools > Connected Applications > Blender > Install Startup Bridge
Tools > Connected Applications > Blender > Copy Script Editor Setup Snippet
Install_Blender_AI_Studio_Bridge.bat
```

The Script Editor snippet installs the startup bridge and starts the bridge in
the current Blender session. For a one-session manual test only, you can still
open Blender's Scripting workspace and run `blender_command_port_setup.py`.

Default port:

```text
127.0.0.1:7021
```

## MotionBuilder

MotionBuilder direct actions use the Tech Connector startup bridge and the
`MotionBuilderAdapter`.

Default port:

```text
127.0.0.1:7011
```

Direct actions currently expose:

```text
selection
current file
scene objects
takes
characters
context summary
raw Python execution
motionbuilder_tools / mobu_tools function calls
```

The context summary is the important awareness layer. It combines file state,
current take, component count, selected models, takes, characters, constraints,
and devices so planning can start from real MotionBuilder scene state.

## Unity

Unity direct actions use a socket bridge inside the Unity Editor.

Default port:

```text
127.0.0.1:7041
```

Direct actions currently expose:

```text
selection
current scene
scene GameObjects
debug project / find broken
prototype / create / implement
typed asset, material, prefab, scene, and inspection commands
```

Arbitrary C# evaluation is disabled in the Unity Editor bridge. Each typed
request carries the automatically supplied host session and is rejected before
main-thread dispatch when activation is absent or expired.

## Photoshop development status

The current Photoshop UXP bridge prototype cannot read Tech Connector's
protected session file without a UXP-compatible pairing flow. It is therefore
disabled in ordinary and frozen builds and is not an official licensed
endpoint. Source developers can opt into the prototype only by enabling both
the explicit development license bypass and
`TECH_CONNECTOR_ENABLE_EXPERIMENTAL_PHOTOSHOP_BRIDGE=1`.

## UI Buttons

```text
Maya Selection
Maya File
Maya Objects
Unreal Skeletons
Unreal Meshes
Unreal Call
Blender Selection
Blender File
Blender Objects
Blender Call / Execute
Substance Painter Project
Substance Painter Texture Sets
Substance Painter Call / Execute
MotionBuilder Selection
MotionBuilder File
MotionBuilder Scene Objects
MotionBuilder Takes
MotionBuilder Characters
MotionBuilder Context Summary
MotionBuilder Call / Execute
Unity Selection
Unity Current Scene
Unity Scene GameObjects
Unity Call / Execute
Per-host Debug Scene / Find Broken
Per-host Prototype / Create / Implement
```

### Blender mesh output measurements

The existing `modeling.inspect_mesh` API keeps its default read lightweight:
identity, local transform, base topology counts and `object.bound_box`.
That bounding box may already include modifier output; its source is now
explicit in the response.

Set `surface_metrics=true` to measure the actual mesh component in world
coordinates: polygon side counts, face planarity, edge length range and edge
incidence. `evaluated=true` includes the evaluated modifier mesh; set it to
false to inspect the base mesh. For example, three array copies are counted
separately in evaluated metrics while the top-level base counts stay unchanged.
`planarity_tolerance` is an absolute distance in Blender units, default `1e-6`.
The scene's unit system and scale are reported separately.

The optional read is bounded to 100,000 vertices, 200,000 edges and 400,000
corners, rejects stale Edit Mode geometry, and releases its evaluated temporary
mesh on success or failure. It does not modify geometry, modifiers, selection
or time. Unrealized instances and non-mesh Geometry Nodes components are
outside these measurements. Edge incidence alone does not prove vertex
manifoldness, consistent winding, absence of intersections, CAD compatibility
or fabrication suitability. Those require their own checks.

Set `instance_summary=true` on the same operation to inspect current evaluated
instances generated by the target object without realizing them. This is
independent of `evaluated`, which controls only surface measurements. The
summary includes counts by source and type, up to 32 copied transform/identity
records with a completeness flag, and the union of evaluated mesh-instance
bounding boxes. It excludes the owner's mesh component and non-mesh bounds.
Source identities refer to native instance objects' originals, which can be
the generating owner for anonymous geometry; they do not trace upstream
Geometry Nodes input provenance.
The scan refuses more than 10,000 dependency-graph entries, 1,024 matching
instances or 128 source objects rather than returning partial counts. Default
reads do not scan instances. Instance counts, draw flags and bounding boxes
remain separate from rendered visibility and full nested geometry proof.

### Focused Blender object dependencies

`scene.inspect_dependencies` walks parent links and Object-valued modifier and
object-level constraint inputs from named objects or the current selection. It returns exact
object identities, shared data identities, native member paths, owner enable
flags and strongly connected reference components. It does not evaluate meshes
or change selection, time, geometry or UI state. For example, it can expose the
references between a shrinkwrapped cutter and its Boolean target before trying
to evaluate that geometry.

Default limits are 32 objects, 128 edges and four reference levels. Callers may
request up to 64 objects, 256 edges and 16 levels; the scan also caps owner and RNA
property reads. Object/edge/scan exhaustion refuses partial graphs. A depth
frontier is returned explicitly with `traversal_complete=false`. A reference
cycle can involve different native evaluation components or disabled owners,
so it is a diagnostic lead rather than proof of an evaluated dependency cycle.
Pose-bone constraints can be included with `include_pose_constraints=true`.
That read returns exact constraint owner paths and writable RNA settings,
target/pole pointers and subtargets, including Armature constraint target
weights. It scans at most 256 pose bones across visited armatures. For a larger
rig, `pose_bones=["ExactBone"]` focuses up to 32 literal names on one exact root
armature and excludes other armatures' pose constraints. Missing bones refuse
the read. Object/edge/owner/property limits still apply. Muted constraints stay
visible; enable flags alone do not establish their actual deformation effect.
Same-armature bone links are retained as edges but excluded from object-level
reference-cycle components. Bone evaluation cycles need their own analysis.
The result uses schema v2 when this option is enabled; default reads retain v1
and do not scan pose bones. This read does not add an edit freshness binding.

Drivers, node graphs, general collection inputs, materials and
dependent geometry remain outside this read. Its fingerprint describes this limited snapshot and does not
replace the existing development-context edit freshness checks.

### Blender hair and procedural control context

The existing `scene.development_context` operation also reads modern hair
`Curves` data, separately from legacy `Curve` splines. It records stored offsets
and supported numeric attributes, exact surface identity and the surface UV-map
name, with root/tip samples for up to eight strands. The sample-list completeness
flag describes that sample list; it does not claim all intermediate coordinates
are displayed. The complete bounded attribute values contribute to the revision
fingerprint. Native owner paths identify `data.position_data`, `data.attributes`
and the other installed Curves members.

Reads refuse more than 200,000 points, 20,000 curves, 64 attributes or one million
attribute components, unsupported attribute formats, inconsistent offsets and
non-finite values. Edit-mode stored geometry requires separate inspection.
Surface geometry and vertex-group weights, evaluated groom output, collisions
and appearance are outside this snapshot and need their own reads.

Node-graph snapshots now include curve-mapping points/handles, color-ramp
positions/colors and node-group interface socket defaults. Changes to those
controls invalidate the existing freshness check. Graph reads cap each mapping
at 1,024 points, each ramp at 256 elements, aggregate curve/ramp controls at
4,096 points per graph, and interfaces at 256 items. Revision hashes stay with
the controller; the compact model projection retains the hair facts and native
paths without repeating its new revision hashes.

Live API prefetch prefers observed object-data types as well as observed object
types. Ordinary request words such as "as" and "add" do not by themselves
justify reading inherited pointer or driver methods. Class collection-item
types are read ahead when their full type vocabulary is requested; native
callable parameter structures remain prerequisites. This only schedules
definition reads. It does not remove APIs from discovery, authorize execution,
truncate the request or replace exact schema checks before native calls.

For prompts naming multiple Maya/Blender objects, the same development-context
read can receive `candidate_targets`. Only existing exact native identities
are included; ambiguous or unmatched strings do not become missing-object
claims. Quoted name hints from the request are bounded and carry explicit
coverage when further inspection is needed. Resolved secondary objects use the
same freshness checks as the primary selection, without changing selection,
namespace or time. See `NATIVE_DCC_API.md` for the limits and local-toolkit
disclosure/expansion contract.
