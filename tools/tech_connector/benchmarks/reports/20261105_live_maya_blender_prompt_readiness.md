# Live Maya / Blender prompt readiness — 2026-11-05

## Scope

Real open Maya 2023 and Blender 5.1.2 sessions were exercised through authenticated canonical bridges, the official UI pipeline resolver `resolve_pipeline_prompt_flow`, and `ActionExecutionEngine`. User requested bridge-only operation after an initial UI inspection. No further screen control was used. These are not end-to-end UI-click tests or visual appearance reviews.

Maya initially had unsaved `Coolaid_rig.mb` open. Tests added a distinct TC_Live1105 two-joint skinned animated cube. Only that fixture was exported. Selection and current time were restored; the original scene file was not saved. Disposable fixture/import nodes remain in the unsaved scene. Blender was launched with the canonical bridge installer. All test artifacts live in cp1103/iteration14, not a top-level folder.

## Verified live workflows

Three Maya-to-Blender repeats each exported a 40,192-byte FBX, imported one mesh and one two-bone armature, and verified animation movement from frame 1 to frame 24. Official functions: `maya_tools.Animation.anim_export.bridge_export.export_fbx` and `blender_tools.io.import_fbx`. Planning took 0.299 / 0.219 / 0.192 seconds; execution took 0.495 / 0.234 / 0.228 seconds.

Three corrected Blender-to-Maya repeats used `blender_tools.io.export_fbx` and `maya_tools.Animation.bridge_import.import_fbx`. Each produced two new joints and preserved exact root X positions of 50 cm at frame 1 and 55 cm at frame 24. Planning took 0.339 / 0.327 / 0.307 seconds; execution took 0.312 / 0.319 / 0.309 seconds.

Independent live deformation checks found two Maya skin influences and a 5 cm evaluated mesh-vertex displacement; all three Blender meshes had the correct armature modifier and 0.05 m evaluated vertex displacement. This verifies actual skin deformation, not only bone motion. Independent Maya readback found keys at frames 1 through 24 and the original global FBX mode restored to merge. Empty-selection export was rejected in 0.010 seconds before exporter dispatch.

Saved `animated_roundtrip_demo.blend` reopened successfully in a fresh hidden Blender process; three armatures retained two bones, action ranges 1–24 and the expected root motion. The scene contains the three repeated fixtures plus Blender startup objects, not a rebuilt production control rig.

These transfer planning/execution times exclude model inference: the official rule-based pipeline planner selected verified functions. They must not be presented as a local-versus-cloud LLM comparison.

## Live failures found and fixed

1. Fully qualified Blender `io.import_fbx` references also matched the suffix of a Maya operation, adding an unrequested Maya re-import. Exact callable boundaries now prevent the collision while allowing sentence punctuation.
2. Generic “Build a pipeline” caused an unrequested Blender rig-build stage through loose token matching. Rig building now requires a concrete rig/controls construction request or explicit callable.
3. “Selected animated mesh” failed to require selection. Animated/skinned/skeletal modifiers now retain the selected-only obligation.
4. Initial return import reported success but produced zero new joints: the live Maya session had FBX merge mode enabled. A namespace-only pilot still failed. The official importer now uses a fresh sanitized namespace by default, temporarily selects FBX add mode, and restores prior mode even on errors.
5. Blender all-actions export rebased a 1–24 take to 0–23 in Maya. Official scene export now disables all-actions and NLA-strip takes; the current scene animation preserves 1–24. Three corrected repeats and evaluated skin movement passed.

## Coding reliability and timing

Separate unchanged synthetic animation coding prompts ran through official project-edit prompting with solution compilers disabled. The first matched cohort in this pass exposed a real local failure on all three repeats: 12/20 hidden checks and repair_analysis_failed, at 126.05 / 111.50 / 109.56 seconds. Cloud passed all three with 20/20 checks at 63.56 / 63.75 / 61.06 seconds. No failed result was rescored as passing.

The local defect was a missing fps argument to a verified helper. Initial validation now checks definite missing required arguments against verified helper signatures and targets the caller. The first pilot stopped correctly but failed repair at 62.42 seconds. A focused context pilot completed all checks at 130.02 seconds. Investigation found incomplete owner requirements and unrelated historical index evidence in repair context. Definite interface repairs now retain every approved owner obligation, use compact verified context with the original task, and joint drafting explicitly requires complete helper argument forwarding. Final frozen repeats and stage timings are in the companion JSON.

Regression controls cover exact callable resolution, required selection, rig-build intent, FBX namespace/mode restoration, current-scene export options, helper argument binding, aliases, defaults, keyword-only arguments, conservative dynamic-call handling, complete owner obligations and compact context preservation. Final full suite: 1,344 passed in 58.11 seconds.

## Remaining release limits

This is a bounded two-bone animation roundtrip and synthetic coding qualification. Full production-rig retargeting, animator controls, engine publishing, visually judged animation quality and UI-click interaction remain unqualified here. The observed UI badge used qwen3.5:4b; coding measurements use qwen2.5-coder:7b and authenticated native cloud gpt-6.1-sol under opt-in benchmark flags. Do not extrapolate to UI defaults or claim general parity/zero failures. Live-host work and regressions overlapped portions of coding measurements, so timings are operational observations rather than isolated hardware comparisons. The earlier rare cloud timeout recovery improvement was not naturally triggered in these cloud runs.

## Final frozen coding repeats

All six final runs passed strict eligibility, actual provider route, workflow status/metadata, syntax, scope, quality and all 20 hidden checks. Local qwen2.5-coder:7b: 82.73 / 94.06 / 82.78 seconds (median 82.78). Cloud gpt-6.1-sol: 63.13 / 64.68 / 57.58 seconds (median 63.13). Captured inference-service hashes and frozen case hashes matched across this cohort. The earlier 0/3 local cohort and failed repair pilot remain failures. Cloud latency is similar to its earlier passing cohort; no new broad cloud speedup is claimed.

## Production-asset blocker

A separate official prompt attempted to export the actual selected Coolaid character skeleton and skinned meshes. The live scope resolver stopped in 0.30 seconds of planning plus a scope check: Selected Maya rig has no skinCluster connecting mesh and skeleton. Read-only inspection found only the test fixtures' skinClusters; there is no non-test skin binding in the open scene. No production FBX was exported, no false success was recorded, and selection/time were restored. A skinned production scene or FBX was requested for the next qualification.

The running GUI has not been restarted to load these source changes. Bridge/service tests do not establish that its cached UI process or saved default model profile is demo-qualified. Full demo readiness is not declared.

A final selection guard control also covers host-qualified phrases such as selected Maya character skeleton and selected Blender rig. These must require selection rather than falling back to scene contents. The focused eight-test scope suite and final full suite (1,344 tests, 58.11 seconds) pass. This last guard does not change model-inference services.

Follow-up: the production body bind was restored with the existing internal skin importer. See 20261105_coolaid_internal_skin_import.md/json for the verified 269-joint, 28,874-vertex production-body transfer and its limits. The earlier missing-bind attempt remains a recorded failure.
