# Prompt reliability evidence — 2026-11-02 round 4

Official Tech Connector project-edit workflow, fresh seeded workspaces and unchanged hidden evaluators. A passing hidden candidate is not counted as completed unless the workflow also completes its own proof, syntax, quality and scope checks.

## Verified changes

- Retained exact effective behavior IDs across initial and fallback proof generation.
- Kept raw test-body protocol consistent through retries.
- Removed contradictory None/falsey repair advice; retained explicit parameter binding in compact proof prompts.
- Added candidate-blind reference preflight before proof acceptance and before execution. Actual assertions are retained.
- Recognized exact public API retention as a source-backed property rather than inventing an extra runtime test.
- Tested a stronger global-versus-bound clause instruction; rejected it after only 1/4 local completions and reverted that wording.

## Runs

Each bullet is a separate source/profile experiment. Do not pool experiments as a causal before/after comparison. Deferred results, including 11/11 hidden candidates, remain failures.
- bound_rows_fix / local: 0/2 strict completions. Run times: 76.76s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 95.7s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred).
- bound_rows_fix / cloud: 2/2 strict completions. Run times: 43.78s (debug_pipeline_falsey_step_result_rough, preview_ok), 38.2s (debug_pipeline_falsey_step_result_rough, preview_ok).
- prompt_contract_fix / local: 0/2 strict completions. Run times: 29.74s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 22.56s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred).
- prompt_contract_fix / cloud: 2/2 strict completions. Run times: 33.12s (debug_pipeline_falsey_step_result_rough, preview_ok), 30.26s (debug_pipeline_falsey_step_result_rough, preview_ok).
- native_reference_matrix / local: 0/6 strict completions. Run times: 24.79s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 24.38s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 96.72s (gameplay_spawn_budget, symbol_repair_stalled), 72.77s (gameplay_spawn_budget, symbol_repair_stalled), 127.45s (game_multifile_damage_professional, behavioral_proof_deferred), 147.15s (game_multifile_damage_professional, symbol_repair_stalled).
- native_reference_matrix / cloud: 6/6 strict completions. Run times: 33.64s (debug_pipeline_falsey_step_result_rough, preview_ok), 38.83s (debug_pipeline_falsey_step_result_rough, preview_ok), 35.32s (gameplay_spawn_budget, preview_ok), 31.57s (gameplay_spawn_budget, preview_ok), 50.92s (game_multifile_damage_professional, preview_ok), 46.16s (game_multifile_damage_professional, preview_ok).
- boundary_verified / local: 0/4 strict completions. Run times: 24.32s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 23.67s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 75.22s (gameplay_spawn_budget, behavioral_proof_deferred), 87.27s (gameplay_spawn_budget, behavioral_proof_deferred).
- boundary_verified / cloud: 4/4 strict completions. Run times: 32.11s (debug_pipeline_falsey_step_result_rough, preview_ok), 39.03s (debug_pipeline_falsey_step_result_rough, preview_ok), 31.77s (gameplay_spawn_budget, preview_ok), 37.1s (gameplay_spawn_budget, preview_ok).
- prepared_parameters / local: 0/2 strict completions. Run times: 73.5s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 54.52s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred).
- prepared_parameters / cloud: 2/2 strict completions. Run times: 33.24s (debug_pipeline_falsey_step_result_rough, preview_ok), 38.39s (debug_pipeline_falsey_step_result_rough, preview_ok).
- role_prepared_parameters / local: 0/2 strict completions. Run times: 74.55s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 64.79s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred).
- role_prepared_parameters / cloud: 2/2 strict completions. Run times: 31.69s (debug_pipeline_falsey_step_result_rough, preview_ok), 37.66s (debug_pipeline_falsey_step_result_rough, preview_ok).
- retained_parameter_context / local: 1/2 strict completions. Run times: 58.56s (debug_pipeline_falsey_step_result_rough, preview_ok), 63.61s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred).
- retained_parameter_context / cloud: 2/2 strict completions. Run times: 26.34s (debug_pipeline_falsey_step_result_rough, preview_ok), 38.5s (debug_pipeline_falsey_step_result_rough, preview_ok).
- source_contract_verified / local: 2/2 strict completions. Run times: 50.57s (debug_pipeline_falsey_step_result_rough, preview_ok), 51.9s (debug_pipeline_falsey_step_result_rough, preview_ok).
- source_contract_verified / cloud: 2/2 strict completions. Run times: 31.9s (debug_pipeline_falsey_step_result_rough, preview_ok), 28.97s (debug_pipeline_falsey_step_result_rough, preview_ok).
- professional_source_verified / local: 1/2 strict completions. Run times: 65.58s (debug_pipeline_falsey_step_result_professional, preview_ok), 61.25s (debug_pipeline_falsey_step_result_professional, behavioral_proof_deferred).
- professional_source_verified / cloud: 2/2 strict completions. Run times: 31.73s (debug_pipeline_falsey_step_result_professional, preview_ok), 29.14s (debug_pipeline_falsey_step_result_professional, preview_ok).
- scoped_fixture_verified / local: 1/4 strict completions. Run times: 53.12s (debug_pipeline_falsey_step_result_professional, preview_ok), 56.32s (debug_pipeline_falsey_step_result_professional, behavioral_proof_deferred), 76.15s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred), 70.68s (debug_pipeline_falsey_step_result_rough, behavioral_proof_deferred).
- scoped_fixture_verified / cloud: 4/4 strict completions. Run times: 31.64s (debug_pipeline_falsey_step_result_professional, preview_ok), 38.62s (debug_pipeline_falsey_step_result_professional, preview_ok), 32.48s (debug_pipeline_falsey_step_result_rough, preview_ok), 32.71s (debug_pipeline_falsey_step_result_rough, preview_ok).

## Limits and timing interpretation

The final profile uses a 4B local preparation role and a 7B code/proof worker; cloud uses GPT-6.1-sol. Local is Balanced, cloud Fast, so this is an application-route comparison, not an equal-effort model benchmark. Experimental proof/reference/preparation flags remain opt-in and ordinary UI defaults are unchanged. No model downloaded. Cloud and local/offline choices retained.

The JSON includes per-run actual model-call stage time, counting failed calls and excluding overlapping workflow-phase timers. First-token time is not a measured model-load duration. Short deferred runs are not speed improvements. Broader local spawn and multi-file cases still failed in earlier profiles and have not been established reliable. Two repeats per wording are insufficient for a general reliability claim. Not demo-ready and no Codex parity claim.

## Validation

694 regression tests passed in 48.386 seconds. A focused four-test proof-context run also passed after adding prompt-scope assertions. The suite emitted UI asset-database callback exceptions while still returning OK; these are not proof of a clean interactive UI. Scoped diff whitespace check passed. Full logs and raw reports remain under C:\Users\Aaron\Documents\ChatGPT\TechConnect\cp1102\iteration4. Hidden evaluators were not modified or old results rescored.

Machine-readable evidence contains every attempted profile, strict completion criteria, raw-report paths, timings and current source hashes.

The rejected v47 instruction was reverted exactly; hashes of overlapping retained modules match the earlier measured v46 profile. After reverting, 17 focused tests passed. Retained-profile narrow debug results: local 3/4 strict completions (successful runs 50.57, 51.90, 65.58 seconds); cloud 4/4 (28.97–31.90 seconds). This excludes the separately reported rejected experiment and is not a pooled round-wide success rate.
