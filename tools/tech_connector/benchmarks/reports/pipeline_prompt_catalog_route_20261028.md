# Pipeline prompt and catalog regression, 2026-10-28

## Reproduction

Prompt: `Build a pipeline to export the selected mesh and skeleton hierarchy from maya , to unreal using our existing functions`

Before this change, chat classified the request as project search, waited about 90 seconds in the supplied log, then asked which project index to use. The Pipeline function selector showed only five matches for a nonempty query, hiding valid export functions. Maya's `maya_tools.Animation.anim_export.bridge_export.export_fbx` is present and discoverable as a module function.

## Changes and observed result

- Explicit build requests now route to `pipeline_graph` before generic model preparation and return a plan for graph materialization instead of executing DCC actions. This composition route works while the separate project text index is warming up.
- Successful chat plans materialize a visible Pipeline graph and report node/link counts plus **unsaved draft** status. Materialization rejects missing nodes or links.
- Function search shows up to 80 matches with an overflow hint. The catalog includes configured tools, game, art source, and the Unreal Setup `.uproject` folder in addition to project roots. A full scan of `maya_tools` found 1,196 symbols and 78 matches for `Export`; the official `bridge_export.export_fbx` ranked **23rd**, which explains why the old five-result limit hid it.
- Selected skeletal export resolves the skinned mesh and skeleton influences together; it requires a selection and a skinCluster. Unreal skeletal import checks that the imported SkeletalMesh references an existing Skeleton asset.
- The semantic plan critic's invented requirements remain in audit evidence but cannot block a graph unless the missing fragment is grounded in the original prompt words.

The official prompt resolver produced a successful three-node Maya FBX export → Unreal verified FBX import → Unreal registry readback plan. The Maya stage uses `rig_contents` with `require_selection=true`. Observed planning time: **5.19 seconds** in this local process. A full `RequestEngine.process` call with `index_state='missing'` returned `action='pipeline_plan'`, `route='pipeline_graph'`, `flow_ok=true`, and three nodes in **5.67 seconds**. This measures request-to-plan processing, not UI interaction or a live Maya/Unreal run.

## Checks

- 27 focused and adjacent unit tests passed, including route selection, bypass of generic model preparation and project index warmup, no DCC execution during composition, catalog inclusion, selector visibility, graph receipt, skeletal scope, Unreal mesh/skeleton link validation, and explicit versus invented requirement gaps.
- Python source parsed; scoped `git diff --check` found no whitespace errors.

## Remaining live proof

The revised graph has not been executed in Maya and Unreal in this run. A live check should select one skinned Maya mesh, send the prompt in Tech Connector chat, inspect the three nodes in Pipelines, save/compile the draft, then run it and read back both SkeletalMesh and Skeleton paths in Unreal. Do not treat the planning result as an imported asset proof.
