# Live prompt pipeline proof — 2026-10-31

Two realistic static-mesh prompts were compiled by `plan_prompt_to_action_graph` and executed by `ActionExecutionEngine` against fresh headless Maya 2023, Blender 5.1, and Unreal 5.8 hosts. These were real DCC calls and Unreal asset writes, not UI graph validation. They did not operate on the user's open DCC sessions.

## Prompts and results

1. **Single mesh:** “Export the static mesh MayaPromptCube from Maya as FBX to [proof folder]/maya_source.fbx, import into Blender, bevel its edges by 0.1 with 3 segments, re-export FBX to [proof folder]/blender_edited.fbx, then import into Unreal /Game/TCProbe/MayaBlenderBevelActionV1 and verify registry readback.” **Passed:** 6/6 stages in 58.31 s. Maya FBX 21,792 bytes; Blender FBX 18,172 bytes; Unreal `blender_edited.uasset` 77,060 bytes. Registry readback found `/Game/TCProbe/MayaBlenderBevelActionV1/blender_edited.blender_edited` with no missing assets. Full report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\benchmarks\live_demo_20261031_bevel_queue_fix\report.json`.
2. **Two mesh lanes:** “Export two separate static meshes named Crate_A and Barrel_B from Maya as separate FBX files, import each into Blender, bevel each mesh by 0.1 with 3 segments, re-export each as FBX, then import both into Unreal /Game/TCProbe/TwoBeveledPropsActionV1 and verify registry readback.” **Passed:** 12/12 stages in 65.42 s. Four nonempty FBX artifacts and two Unreal assets (`Crate_A_blender.uasset`, 77,030 bytes; `Barrel_B_blender.uasset`, 77,337 bytes). Both lanes returned successful registry readback. Full report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\benchmarks\live_demo_20261031_two_props\report.json`.

The Blender transfer stage reported bevel width `0.1` and 3 segments for each mesh. The pipeline exported with mesh modifiers enabled. Unreal import and registry readback ran through the official asset transfer adapter.

Independent fresh Blender reimports confirmed that the saved FBX geometry changed: the single mesh went from 6 to 98 polygons; Crate_A from 6 to 98; Barrel_B from 14 to 86. Each check verified the FBX hash against the action report. See each proof folder's `geometry_reimport.json`.

A fresh Unreal 5.8.1 process then loaded all three persisted assets as `StaticMesh` objects and read them back from the registry, including both two-lane assets in one readback. See each proof folder's `unreal_reopen.json`. The cross-app checks were followed by `python -m unittest discover -s tech_connector/benchmarks/tests -p 'test_*.py'`: 263 tests passed in 7.411 s. This suite also exposed a prefixed diagnostic path crash, which was fixed before the passing rerun.

## Failure found and fixed

The first two runs failed in live preflight even though the Unreal HTTP port was open. Unreal's startup script owned the listener and request queue, while the commandlet proof imported a second module copy and pumped its empty queue. The requests were processed only during editor shutdown, after the client had timed out. `unreal_tools/http_server.py` now exposes the registered tick callback on the Unreal Python module. The headless proof uses that callback and waits for the pump to start before preflight. The two passing runs above verify the fix end to end.

## Limits

This proves two static-mesh paths through isolated hosts. It does not prove interactive UI execution, skeletal animation or rig retargeting, arbitrary prompt coverage, or reliable local-model code editing. A separate local 7B code-edit handoff case still fails hidden behavior checks, so the full system is not yet justified as live-demo ready across the requested scenarios. Cloud routing was not changed.
