# Prompt pipeline qualification with project functions — 2026-10-31

## Scope and result

Four realistic prompts went through Tech Connector's official `resolve_pipeline_prompt_flow` and generated graph compiler. All four planned successfully and generated code dispatched the expected calls in an isolated recording runtime. Three generated pipelines then ran successfully against real host processes: Maya 2023 → Unreal 5.8, Blender 5.1 → Unreal 5.8, and Maya 2023 → Blender 5.1. The Unreal sequence prompt also ran in a real host as an expected-failure case because its Skeleton is absent from the disposable project. This is a bounded demo proof, not broad prompt or asset-type reliability evidence.

| Prompt intent | Project functions chosen | Live host result | Total incl. host startup |
| --- | --- | --- | ---: |
| Selected Maya static mesh → FBX → Unreal → registry readback | `maya_tools.Animation.anim_export.bridge_export.export_fbx`; `unreal_tools.asset_transfer_adapter.import_fbx_verified`; `registry_readback` | 3/3 passed; one StaticMesh imported | 15.58 s |
| Selected Blender prop → FBX → Unreal → registry readback, explicitly using `blender_tools.io.export_fbx` | `blender_tools.io.export_fbx`; official Unreal importer and registry readback | 3/3 passed; one StaticMesh imported | 19.50 s |
| Import real `Juice_rig_update.fbx` in Maya → export rig contents → import FBX in Blender → clean import → build editable controls | Maya `bridge_import.import_fbx` and `bridge_export.export_fbx`; Blender `io.import_fbx`, `io.clean_imported_skeletal_fbx`, `Rigging.rigging_host_adapter.build_control_rig_from_import` | 5/5 passed; saved 295-bone rig with 255 controls and 248 constraints | 34.77 s |
| Unreal cinematic sequence from the existing `TesBoi_Motion_Shot_Pipeline.json` | `unreal_tools.sequence_importer.create_cinematic_sequence_from_json` | Expected failure confirmed in real Unreal host: missing Skeleton; stage now reports failed | 14.90 s |

The two mesh exports and the rig build use project-authored functions. The explicit Blender export is the direct `blender_tools.io.export_fbx` callable, rather than `ai_studio.blender.generated.blender_export_fbx`. The Maya exporter lives in a project module named `bridge_export`; that module name does not mean the generated Blender bridge exporter was used. The Maya static mesh path uses this general Maya FBX exporter with animation baking disabled.

## Reproduction and readbacks

- Exact prompts, planned operations, and plan times: `local_agent_toolset_20261031/benchmarks/results/pipeline_prompt_matrix_20261031.json`. Plan times were 1.68 s cold for Maya→Unreal and 0.12–0.19 s for the other three; these exclude model inference and host startup.
- Generated code and recording-runtime dispatch proof: `local_agent_toolset_20261031/benchmarks/results/pipeline_generated_runtime_20261031/`. This verifies argument propagation and stage order, but does not substitute for host execution.
- Real Maya→Unreal execution: `local_agent_toolset_20261031/benchmarks/results/live_generated_maya_unreal_20261031/report.json`. Stage times: 58.6 ms export, 116.2 ms import, 59.9 ms registry readback. Source selection was `|MayaPromptCube`. Export path was passed to the Unreal importer.
- Real Blender→Unreal execution: `local_agent_toolset_20261031/benchmarks/results/live_generated_blender_unreal_20261031/report.json`. Stage times: 98.1 ms direct export, 262.9 ms import, 93.7 ms registry readback. Source selection was `Demo Prompt Cube`.
- Fresh Unreal commandlet process readback: `local_agent_toolset_20261031/benchmarks/results/live_generated_blender_unreal_20261031/fresh_unreal_both_readback.json`. Both saved `/Game/TechConnector/Probe/MayaStatic/maya_static` and `/Game/TechConnector/Probe/BlenderProp/blender_prop` are registry-valid, loadable `StaticMesh` assets. This is stronger evidence than checking the first process's in-memory registry.
- Real Maya→Blender rig execution: `local_agent_toolset_20261031/benchmarks/results/live_generated_maya_blender_controls_20261031/report.json`. Stage times: 17.05 s Maya FBX import, 4.26 s Maya export, 1.83 s Blender import, 4.27 s cleanup, 0.39 s controls. The saved `Juice_controls.blend` is 13.52 MB. Independent fresh Blender reopen (`fresh_blender_readback.json`) found one armature, 17 meshes, 295 bones, 255 control objects, 248 constraints, and `rig_complete=true`.
- Isolated direct-function checks also exported and reimported disposable cubes in Maya and Blender, with readbacks under `local_agent_toolset_20261031/benchmarks/results/live_direct_{maya,blender}_project_export/`.
- Real Unreal expected-failure check: `local_agent_toolset_20261031/benchmarks/results/live_generated_unreal_sequence_missing_skeleton_20261031/report.json`. First run exposed a false success (`status=failed`, `ok=false`, yet pipeline stage `ok=true`). After the runtime fix, the same generated code raised with `Skeleton could not be loaded: /Game/TCProbe/TesBoiCarrierV1/SK_TesBoiCarrier_Skeleton`, and its trace marked stage `ok=false`.
- `python -m unittest discover -s tech_connector/benchmarks/tests -p 'test_*.py'`: **298 tests passed in 8.31 s** after the runtime fix. Log: `local_agent_toolset_20261031/benchmarks/results/pipeline_unit_suite_20261031.txt`. The suite prints pre-existing asset-browser SQLite traces but exits successfully.

All new test scripts and test artifacts live under the workspace's `local_agent_toolset_20261031/benchmarks/tests/` and `benchmarks/results/` subfolders, not at a top level. The disposable Unreal project is under the results folder.

## Failure found and fixed

1. The planner initially ignored a fully qualified `blender_tools.io.export_fbx` named in the prompt and chose the generated exporter. Explicitly named registered callables now receive priority in contract scoring. A regression test checks this selection.
2. “Build editable controls on the imported armature” was silently dropped from a Maya→Blender prompt. The planner now adds cleanup and the official Blender rig builder. A regression test checks both stages.
3. The first live rig run failed at build stage: the automatic Hips slot chose namespaced `hipswing`, a child of Spine. The imported-rig builder now finds the pelvis/hips ancestor of the mapped Spine before validation. Repeating the real-host pipeline and reopening the `.blend` passed.
4. The initial fresh Unreal readback script passed a `SoftObjectPath` to an API binding expecting a name/string. The test script was corrected and both assets passed in a new editor process. This was a readback harness error, not an import failure.
5. A real Unreal sequence import returned a structured failure with a missing Skeleton, but the generated pipeline treated the presence of `sequence_path=""`, `status="failed"`, and `ok=false` fields as success. The shared operation runner now raises on structured `ok=false` or `status=failed/error`, publishes a failed event, and includes the host's error. Three regression tests cover failure and success results. The same live sequence run now fails visibly at its stage.

## Current limits

The sequence prompt still needs a real Unreal project with the referenced Skeleton for a successful cinematic qualification. These runs do not prove all arbitrary assets, animation retargeting, or a complete UI-driven build-and-run click path. Full host startup dominates the short static mesh pipelines; measured stage execution is under 0.5 s combined after sessions are ready. Local model code-edit reliability and cloud manager behavior are separate qualifications; no Codex-level parity is claimed. Cloud provider options were not changed in this pass.
