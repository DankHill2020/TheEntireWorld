# Expanded local agent and cross-DCC benchmark — 2026-10-31

## Account-backed planning readiness

Tech Connector now passes one explicit persistent `CODEX_HOME` to the official Codex CLI for login checks, login, and requests. On Windows, absent an explicit override, it uses `USERPROFILE\.codex`. This resolves a restricted-process profile mismatch that made an existing ChatGPT sign-in appear logged out. No credential content was read or copied.

Fresh-process checks: `provider_account_status('openai', refresh=True)` returned `installed=True`, `connected=True`, `Connected through official account login.` The official CLI returned `Logged in using ChatGPT` with the same home. A routing-only probe selected `openai:gpt-6.1-sol` with account transport in cloud mode and Ollama `qwen3.5:4b` in local-only mode. These checks do not make a cloud inference call; they establish authentication and routing, not cloud response quality. The CLI may still require a new login if the official account session expires or is revoked.

## Prompt-driven code edits

All cases used Tech Connector's production local code-edit path with `qwen2.5-coder:7b` in isolated workspaces. Hidden checks ran against the resulting files; `eligible` also requires the production adapter to finish its own behavior proof.

| Case | Files | Adapter result | Hidden checks | Wall time |
| --- | ---: | --- | ---: | ---: |
| Envelope codec | 2 | `symbol_repair_stalled`; generated proof had 2 failures | 13/13 | 168.00 s |
| Painter export manifest | 2 | timeout | 2/15 | 180.05 s |
| Debug falsey pipeline result | 1 | `symbol_repair_stalled` | 11/11 | 98.41 s |
| Shared DCC path policy | 3 | `preview_ok`, eligible | 21/21 | 63.51 s |
| Debug optional export range | 1 | `preview_ok`, eligible | 11/11 | 34.11 s |

The local editing path is not ready for an unrestricted live demo. Its high-cost repair loop can stall or time out even when hidden checks pass. Raw cases and outputs: `benchmarks/results/expanded_code_edit_20261031/report.json` and `benchmarks/results/expanded_code_edit_controls_20261031/report.json` in the writable TechConnect benchmark workspace.

## Project search and cross-DCC planning

Official `RequestEngine` project search passed 24/24 existing prompts and 7/7 added prompts, including real function path/signature evidence and an appropriate refusal for a nonexistent symbol. Results: `benchmarks/results/project_search_sweep_20261031.json` and `benchmarks/results/expanded_project_search_20261031.json`.

Six new natural-language cross-DCC requests were planned. Five produced complete stage sequences and generated code dispatched the expected number of calls in a recording runtime: MotionBuilder→Unreal animation (3), Maya→MotionBuilder rig (2), Blender bevel→Maya→Unreal (6), Maya skeleton/mesh→Blender controls (4), and Blender props→Maya→Unreal (5). Substance Painter textures→Unreal correctly stopped with an unregistered importer gap. Planning latency was 0.08–1.58 s across the six requests. Exact prompts, stages, and gaps: `benchmarks/results/expanded_cross_dcc_prompt_matrix_20261031.json`; dispatch results: `benchmarks/results/expanded_cross_dcc_generated_runtime_20261031/`.

Fixes made from these behavioral failures: recognize Unreal `_Skeleton` paths, parse spelled-out bevel segments, preserve the requested Blender bevel stage, route explicit Maya→Blender rig requests through the pipeline planner, and avoid inserting an unrequested Maya rig-preparation step. Cloud options remain available.

## Live three-host proof

Prompt: “Build a pipeline to bevel the selected Blender prop by 0.1 with three segments, export it to FBX, import it into Maya, export from Maya to FBX, and import it into Unreal at `/Game/TechConnector/Probe/BeveledProp`.” The exact paths and wording are in the cross-DCC matrix above.

The generated six-stage pipeline ran in isolated Blender 5.1, Maya 2023, and Unreal 5.8 hosts. All six stages returned success in **22.59 s**. Blender reported a bevel modifier with width `0.1`, segments `3`, and exported a 14,700-byte FBX. Maya imported one mesh and re-exported an FBX. Unreal imported a StaticMesh and its registry readback found one asset. A separate fresh Unreal process independently verified `/Game/TechConnector/Probe/BeveledProp/maya_beveled_prop.maya_beveled_prop` as registry-valid, loadable, and class `StaticMesh`. Live report: `benchmarks/results/live_generated_blender_maya_unreal_bevel_20261031/report.json`; independent readback: `benchmarks/results/live_generated_blender_maya_unreal_bevel_20261031/fresh_unreal_asset_readback.json`.

This proves one disposable prop path. MotionBuilder and Substance Painter were planned but not executed in live hosts. No Codex-level parity claim follows from these results.

## Regression gate

`python -m unittest discover -s tech_connector/benchmarks/tests -p 'test_*.py' -q`: **304 tests passed** in 13.96 s after the changes. The suite emitted a pre-existing asset-browser SQLite log warning but exited 0. `git diff --check` found no whitespace errors in the edited production files. Full suite output: `benchmarks/results/expanded_unit_suite_final_20261031.txt`.
