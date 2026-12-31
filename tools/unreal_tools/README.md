# Tech Connector Unreal Tools

The Unreal tool root is the first-party project/editor utility layer used by
Tech Connector’s Unreal bridge and smart-operation system. It is part of the
single Official Tools Bundle and is governed by the
[Tech Connector license](../tech_connector/LICENSE.md).

## Included domains

- Project inspection, validation, editor utilities, assets, and level actors.
- Animation import/interchange, sequences, Sequencer, skeletal assets,
  retargeting, motion matching, and Control Rig.
- Blueprint graphs, variables, events, behavior trees, blackboards, widgets,
  and data tables.
- Materials, Niagara, PCG, MetaSound, Sound Cue, navigation, physics,
  networking, gameplay, and runtime helpers.
- Transaction/rollback support and project-aware target resolution.

Core’s Unreal Project Intelligence layer resolves the current project, level,
selection, assets, and available operations before dispatch. Mutating actions
remain subject to the active workflow’s preview/approval policy and the signed
DCC-host capability.

## Where to make changes

Public functions stay at their original paths in the package root. Saved
workflows, bridge calls and offline source discovery use those names.

- `blueprints/` handles pin types, component lookup and graph validation.
- `cinematics/` handles import history and source control for cinematic assets.
- `commandlets/` reads job arguments, returns results and runs the modular
  Control Rig fallback when the live bridge is unavailable.

The launcher in `unreal_subprocess.py` still addresses `sequence_func.py`,
`sequence_preflight_func.py`, `gameplay_import_func.py` and `get_skeletons.py`
directly. Test launcher changes with `tech_connector/tests/test_unreal_commandlet_imports.py`.
It runs the entry scripts from a separate working directory with isolated
Python and a simulated editor API. A live editor is needed to check asset
changes.

## Connection model

### Runtime spline sweeps

`blueprint.create_spline_sweep` creates a new editable Blueprint using native
Geometry Script nodes. Supply an exact new `/Game/.../BP_Name` package path,
`path_points` as local `[x,y,z]` coordinates, and `profile_points` as local
`[right,up]` coordinates in Unreal units. For example, a wall 20 units thick
and 300 units high uses `[[-10,0],[10,0],[10,300],[-10,300]]`.

The actor exposes `PathSpline`, the instance-editable `SweepProfile` array,
and `RebuildSweep`. BeginPlay generates the mesh; call `RebuildSweep` after
runtime path/profile changes. Open sweeps are capped; `closed=true` joins a
closed path. Do not repeat the first path/profile point at the end. Paths
are linear, profiles must be simple polygons, and sharp corners use a bounded
`miter_limit` (default 4). Self-intersecting paths and very sharp turns require
separate geometric review.

The operation requires Geometry Script, rejects existing target assets and
invalid inputs, and defaults to `save=false`. Failed new assets are retained
for inspection. `blueprint.inspect_spline_sweep` reads the real defaults and
graph connections without compiling, saving, spawning actors or starting PIE.
Compile/default verification does not establish rendered visibility, collision,
navigation or packaged-platform support. Qualify these independently.

When editing a live actor through Python, `set_editor_property` can reconstruct
its components even during PIE. Reacquire `PathSpline` after such an edit
before changing its points. Blueprint runtime variable-set nodes avoid that
editor property-change callback.

`blueprint.create_from_template` also accepts `save=false` for unsaved authoring;
its existing default remains `save=true`.

Open the Unreal project through the configured Tech Connector project context,
install/enable the required local bridge components, and select the intended
live session in Tech Connector. The bridge uses local structured requests and
does not send project assets or source content to the licensing service.

The modules in this directory are implementation surfaces, not a promise that
every Unreal feature or engine version is equally qualified. Review
[Unreal smart operations](../tech_connector/docs/UNREAL_SMART_OPERATIONS.md),
[direct DCC bridge behavior](../tech_connector/docs/DIRECT_DCC_BRIDGE.md), and
[industry readiness](../tech_connector/docs/DCC_ENGINE_INDUSTRY_READINESS_2026_08_08.md)
before treating a workflow as production-certified.

Downloading these files does not create an activated entitlement. Official
Tools execution requires the signed `official_tools_bundle` capability.
