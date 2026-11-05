# Real-file pipeline examples — 2026-10-30

Three new `real_20261030_*` entries were built with Tech Connector's `resolve_pipeline_prompt_flow`, code generator, Python graph round trip, and UI graph materializer, then saved as `.workflow.json` plus runnable `.py` in `C:/depot/tools/workflows/cross_dcc/`. Each ran through its saved generated function against isolated, real DCC/Unreal hosts. The production Time Fighters Unreal project was not modified.

## Prompt and live result

1. **Maya → Blender character transfer**
   - Prompt: `Build a pipeline: import C:/depot/ArtSource/Rigs/mocap_rigs/Juice_rig_update.fbx into Maya, export its skeleton and mesh to C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/outputs/JuiceRig_clean.fbx, import that FBX into Blender.`
   - Saved: `real_20261030_juice_maya_blender` (3 stages: official Maya FBX import, Maya animation FBX export, Blender FBX import).
   - Live: passed. Output FBX is 18,110,960 bytes, SHA256 `1d51ef43d0d88d3987d3bfe18e61e3d51ed824b77a200e9b17bd845b77be2884`. Blender read back 1 armature and 17 meshes. The source has no animation actions, so this proves character transfer rather than animation transfer. Total with Maya/Blender host startup: 35.587 s. Evidence: `live_juice_rerun/report.json`.

2. **Blender → Unreal skeletal asset publish**
   - Prompt: `Build a pipeline: import C:/depot/tools/maya_tools/Rigging/joint_placement_regression_cases/assets/quaternius_universal_base/Superhero_Male_FullBody.fbx into Blender, export the rigged character as FBX to C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/outputs/Superhero_Male_Publish.fbx, then import into Unreal /Game/TechConnector/Examples/SuperheroMale and verify registry readback.`
   - Saved: `real_20261030_superhero_blender_unreal` (4 stages: Blender FBX import/export, official Unreal verified import, registry readback).
   - Live: passed in a disposable UE 5.8 project. Output FBX is 871,836 bytes, SHA256 `f300fbfc2e9313bbfb47320c2d13f969cff560cfed972180fa67d43a0e0a2b54`. Unreal created the skeletal mesh and Skeleton `.uasset` files; registry readback found both with `missing=[]`. Total with host startup: 34.043 s. Evidence: `live_superhero/report.json` and `live_superhero/UnrealProject/Content/TechConnector/Examples/SuperheroMale/`.

3. **Maya animation FBX → Unreal cinematic shot**
   - Prompt: `Build a pipeline in Unreal: create a cinematic sequence from C:/Users/Aaron/Documents/ChatGPT/TechConnect/real_pipeline_examples_20261030/sequence/TesBoi_Motion_Shot_Pipeline.json at /Game/TechConnector/Examples/Cinematics.`
   - Saved: `real_20261030_tesboi_cinematic` (official `unreal_tools.sequence_importer.create_cinematic_sequence_from_json`). Manifest points to a real TesBoi FBX previously exported from Maya and the matching skeleton in the disposable HIK proof project.
   - Live: passed in UE 5.8. Created `/Game/TechConnector/Examples/Cinematics/TesBoi_Motion_Shot_Pipeline/TesBoi_Motion_Shot_Pipeline`, a `_Shot01` sequence, and `TesBoi_Demo` animation asset. Independent Unreal readback found one `MovieSceneSkeletalAnimationTrack` bound to `TesBoi` in the shot and the animation asset exists. Pipeline stage: 1.239 s; total with Unreal startup: 18.192 s. Evidence: `sequence/saved_pipeline_run/report.json`, `sequence/shot_readback/report.json`, and the project's `Content/TechConnector/Examples/Cinematics/TesBoi_Motion_Shot_Pipeline/` folder.

## Repairs and checks

- File-path scope discovery now ignores binary FBX inputs instead of parsing them as Python. This removed a real `ValueError` from prompt planning.
- The deterministic cross-DCC compiler now preserves an explicit first-host FBX import for Maya and Blender. Generated pipelines resolve later export context immediately before the dependent stage, after import has populated the scene.
- The Unreal cinematic manifest prompt now selects the registered sequence importer instead of a generic ten-stage plan with unresolved inputs. UE 5.8 map discovery in the importer now uses `TopLevelAssetPath`.
- Four local behavioral checks passed (`tests/test_real_prompt_examples.py`): binary input handling, exact prompt routing for all three cases, import-before-export context order, and saved code compilation. Thirteen existing targeted pytest cases displayed as passed, but their process did not exit after completion and was interrupted; they are not counted as a clean pytest run. `git diff --check` passed for touched source files.

These are three verified examples, not evidence that arbitrary prompts or all asset types are reliable. Paths and target skeleton are local demo assets. Cloud provider configuration was untouched.
