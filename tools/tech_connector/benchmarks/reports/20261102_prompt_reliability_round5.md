# Prompt reliability round 5

Current-source confirmation: professional and rough debug prompts each completed twice on local and twice on cloud (8/8 strict completions, 11/11 hidden assertions per run). The two new multi-file cases both completed on cloud; local still failed full completion on both. All 738 regression tests passed in 53.515 seconds. Source hashes match between the final cohort and confirmation.

Local professional: 46.35 / 45.72 seconds. Local rough: 53.76 / 50.55 seconds. Cloud professional: 30.81 / 43.71 seconds. Cloud rough: 32.52 / 36.06 seconds. Local successful runs used two fixture-generation batches, not recursive singleton repair loops. These samples establish a focused improvement, not a zero failure rate.

The cloud route uses the official Codex single-turn preview path. Local uses the official project-edit workflow with an opt-in fixture/reference profile; these are different route policies, not identical agent harnesses. Shared parser/scope/repair fixes are implemented, but the experimental profile has not been promoted to ordinary UI defaults.

New multi-file cloud results: combat 49.60 seconds (11/11), dependency publisher 64.79 seconds (10/10). Local combat remained deferred at 27.71 seconds despite 11/11 candidate hidden checks; local dependency publisher deferred at 93.79 seconds with 5/10. Do not count either as a completed workflow.

The newer local 4B worker experiment was worse: 165.47 seconds, deferred, 10/11 hidden checks. It was stopped after the first scored case; the application model preference was not changed.

Open failures: local reference review incorrectly rejects valid combat reference code and supplies no correction; dependency traversal/filtering behavior still fails real checks. Cloud asset planning adds 13.119 seconds before the 51.010-second edit preview. This is not demo-ready across the expanded suite.


Official project-edit workflow synthetic workspaces; no live DCC operations or full UI timing. Optimized proof profile remains opt-in.

Strict pass: eligible + ok/preview_ok + metadata.ok + all unchanged hidden assertions + syntax + no scope or quality issues.

## matched_fixture_local

- debug_pipeline_falsey_step_result_professional: 3/3 strict completions; seconds 41.38, 38.53, 37.81.
- debug_pipeline_falsey_step_result_rough: 3/3 strict completions; seconds 41.56, 41.42, 41.41.

## matched_fixture_cloud

- debug_pipeline_falsey_step_result_professional: 3/3 strict completions; seconds 34.13, 36.93, 30.54.
- debug_pipeline_falsey_step_result_rough: 3/3 strict completions; seconds 34.60, 34.53, 27.44.

## normalized_multifile_pilot_local

- game_multifile_asset_dependencies: 0/1 strict completions; seconds 57.61.
- game_multifile_damage_professional: 0/1 strict completions; seconds 29.83.

## normalized_multifile_pilot_cloud

- game_multifile_asset_dependencies: 1/1 strict completions; seconds 52.09.
- game_multifile_damage_professional: 1/1 strict completions; seconds 32.03.

## complete_reference_pilot_local

- game_multifile_asset_dependencies: 0/1 strict completions; seconds 129.57.
- game_multifile_damage_professional: 1/1 strict completions; seconds 58.89.

## final_matched_round5_local

- debug_pipeline_falsey_step_result_professional: 0/2 strict completions; seconds 66.69, 65.93.
- debug_pipeline_falsey_step_result_rough: 0/2 strict completions; seconds 33.28, 31.80.
- game_multifile_damage_professional: 0/1 strict completions; seconds 28.53.

## isolated_fixture_round5_local

- debug_pipeline_falsey_step_result_professional: 0/1 strict completions; seconds 66.76.
- debug_pipeline_falsey_step_result_rough: 0/1 strict completions; seconds 36.11.
- game_multifile_damage_professional: 0/1 strict completions; seconds 28.37.

## salvaged_fixture_round5_local

- debug_pipeline_falsey_step_result_professional: 0/1 strict completions; seconds 52.59.
- debug_pipeline_falsey_step_result_rough: 0/1 strict completions; seconds 33.92.

## salvaged_fixture_round5_cloud

- debug_pipeline_falsey_step_result_professional: 1/1 strict completions; seconds 37.33.
- debug_pipeline_falsey_step_result_rough: 1/1 strict completions; seconds 34.38.

## retained_inputs_round5_local

- debug_pipeline_falsey_step_result_professional: 0/1 strict completions; seconds 43.50.
- debug_pipeline_falsey_step_result_rough: 0/1 strict completions; seconds 35.61.
- game_multifile_damage_professional: 0/1 strict completions; seconds 28.03.

## normalized_expression_round5_local

- debug_pipeline_falsey_step_result_professional: 0/1 strict completions; seconds 45.90.
- debug_pipeline_falsey_step_result_rough: 1/1 strict completions; seconds 49.97.
- game_multifile_damage_professional: 0/1 strict completions; seconds 27.95.

## guarded_sentinel_round5_local

- debug_pipeline_falsey_step_result_professional: 1/1 strict completions; seconds 46.35.
- debug_pipeline_falsey_step_result_rough: 1/1 strict completions; seconds 53.76.
- game_multifile_asset_dependencies: 0/1 strict completions; seconds 93.79.
- game_multifile_damage_professional: 0/1 strict completions; seconds 27.71.

## guarded_sentinel_round5_cloud

- debug_pipeline_falsey_step_result_professional: 1/1 strict completions; seconds 30.81.
- debug_pipeline_falsey_step_result_rough: 1/1 strict completions; seconds 32.52.
- game_multifile_asset_dependencies: 1/1 strict completions; seconds 64.79.
- game_multifile_damage_professional: 1/1 strict completions; seconds 49.60.

## modern_local_round5_local

- debug_pipeline_falsey_step_result_professional: 0/1 strict completions; seconds 165.47.

## confirm_guarded_sentinel_round5_local

- debug_pipeline_falsey_step_result_professional: 1/1 strict completions; seconds 45.72.
- debug_pipeline_falsey_step_result_rough: 1/1 strict completions; seconds 50.55.

## confirm_guarded_sentinel_round5_cloud

- debug_pipeline_falsey_step_result_professional: 1/1 strict completions; seconds 43.71.
- debug_pipeline_falsey_step_result_rough: 1/1 strict completions; seconds 36.06.

## Changes and limits

Model-selected named fixtures replace free-form disposable test syntax for the experimental pure-function profile. Clause-specific rejection coverage, lexical scope handling, None preconditions, reference contract guards, normalized repair transport and reachable-missing-entry witnesses prevent invalid or vacuous proofs. Small function references receive at most one correction: a literal edit for a missing executable None precondition, or a complete correction for other structural findings. Valid sibling proofs survive malformed fixture data. Outer expression whitespace is normalized without changing string contents. All production edits and reference algorithms remain model-written.

The local dependency publisher remains the key risk unless the final matched cohort demonstrates full completions. Do not present candidate-only hidden passes as completed workflows.

- Small repeated cohorts do not establish zero failure rate or Codex parity.
- Failures and incomplete attempts retained; no rescoring or hidden checker modifications.
- Cloud uses Fast policy; local uses Balanced. These are selected route policy timings, not identical provider inference settings.
- Source changes between pilot profiles; do not pool them as a causal speed comparison.
- No production UI-default promotion or publication in this round.

All completed attempts retained: 95. See companion JSON for stage timings, errors, evidence paths and unchanged hidden evaluator hashes.
Regression log: C:\Users\Aaron\Documents\ChatGPT\TechConnect\cp1102\iteration5\guarded_sentinel_regressions.log.
