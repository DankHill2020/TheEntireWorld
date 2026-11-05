# Chat local/cloud performance — 2026-11-02

Models are pinned to local qwen2.5-coder:7b and cloud gpt-6.1-sol. The separate local proof-role experiment uses qwen3.5:4b; saved UI preferences are unchanged. Production workflow tests use three fresh synthetic code-edit prompts: pipeline falsey results (11 hidden checks), game spawn budget (8), and multi-file damage calculation (11). No bounded compiler or hidden evaluator was supplied to the models. Function searches use real project source, signatures and live line numbers. These do not test GUI latency or live DCC execution.

## Changes

- Add paired professional and rough prompts with identical seed files, allowed paths and hidden graders. Fix informal repair text being misclassified as connection status or read-only search; assert all four variants retain the edit route.
- Preserve execution settings when resuming approved cloud edits; Fast now reaches the CLI as low reasoning effort.
- Report cloud staging time, full agent-turn time and actual reported token counters. Agent-turn time includes model, network and tool execution.
- Retry malformed function-proof batches instead of silently dropping required groups.
- Remove only provably unused literal fixture assignments; leave assertions, expected values and side effects intact.
- Improve fixture isolation and collaborator/cardinality instructions. Audit failed single-file proofs once using request clauses and public interfaces.
- Withdraw default multi-file audit expansion: measured runs were slower and still failed. Explicit proof-role experiments remain available.

## All experiments

67 attempts were retained: 64 model/workflow attempts and three cloud-access infrastructure failures. Repeats and variants cover three base tasks, not 67 distinct tasks.

- baseline_local: 1/3 full workflow passes; 3/3 hidden behavior passes; all-attempt median 41.08s.
- baseline_cloud: 0/3 full workflow passes; 0/3 hidden behavior passes; all-attempt median 1.44s.
- baseline_cloud_access: 3/3 full workflow passes; 3/3 hidden behavior passes; all-attempt median 44.30s.
- after_local: 0/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 47.34s.
- after_cloud: 6/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 40.71s.
- verified_local: 1/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 49.04s.
- verified_cloud: 6/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 50.26s.
- final_local: 2/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 56.08s.
- final_cloud_fast: 6/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 50.92s.
- cloud_fast_verified: 6/6 full workflow passes; 6/6 hidden behavior passes; all-attempt median 44.52s.
- local_split_proof: 0/4 full workflow passes; 4/4 hidden behavior passes; all-attempt median 105.88s.
- wording_local: 1/4 full workflow passes; 2/4 hidden behavior passes; all-attempt median 52.78s.
- wording_cloud: 4/4 full workflow passes; 4/4 hidden behavior passes; all-attempt median 46.00s.
- wording_local_repaired: 0/4 full workflow passes; 0/4 hidden behavior passes; all-attempt median 72.83s.

## Repeated matched cases

- verified_cloud / debug_pipeline_falsey_step_result: 2/2 complete; seconds 47.96, 49.58.
- verified_cloud / gameplay_spawn_budget: 2/2 complete; seconds 45.12, 50.94.
- verified_cloud / game_multifile_damage: 2/2 complete; seconds 65.12, 63.22.
- final_local / debug_pipeline_falsey_step_result: 2/2 complete; seconds 40.53, 39.19.
- final_local / gameplay_spawn_budget: 0/2 complete; seconds 62.58, 49.57.
- final_local / game_multifile_damage: 0/2 complete; seconds 97.97, 97.84.
- cloud_fast_verified / debug_pipeline_falsey_step_result: 2/2 complete; seconds 43.82, 40.67.
- cloud_fast_verified / gameplay_spawn_budget: 2/2 complete; seconds 37.20, 49.13.
- cloud_fast_verified / game_multifile_damage: 2/2 complete; seconds 48.24, 45.22.
- local_split_proof / gameplay_spawn_budget: 0/2 complete; seconds 77.39, 103.34.
- local_split_proof / game_multifile_damage: 0/2 complete; seconds 137.42, 108.42.

`baseline_cloud` contains infrastructure failures caused by restricted access to CLI state. The authenticated normal-access cloud runs are recorded separately. `final_cloud_fast` was an unsuccessful profile-propagation experiment and actually ran Balanced; only `cloud_fast_verified` is Fast. These failed trials remain in the evidence.

## Wording attempts

- wording_local / debug_pipeline_falsey_step_result_professional: preview_ok, 11/11 hidden checks, 41.08s.
- wording_local / debug_pipeline_falsey_step_result_rough: symbol_repair_stalled, 9/11 hidden checks, 9.17s.
- wording_local / game_multifile_damage_professional: symbol_repair_unmapped, 11/11 hidden checks, 64.48s.
- wording_local / game_multifile_damage_rough: behavioral_proof_deferred, 9/11 hidden checks, 134.32s.
- wording_cloud / debug_pipeline_falsey_step_result_professional: preview_ok, 11/11 hidden checks, 36.13s.
- wording_cloud / debug_pipeline_falsey_step_result_rough: preview_ok, 11/11 hidden checks, 37.52s.
- wording_cloud / game_multifile_damage_professional: preview_ok, 11/11 hidden checks, 54.48s.
- wording_cloud / game_multifile_damage_rough: preview_ok, 11/11 hidden checks, 73.52s.
- wording_local_repaired / debug_pipeline_falsey_step_result_rough: symbol_repair_stalled, 9/11 hidden checks, 9.57s.
- wording_local_repaired / debug_pipeline_falsey_step_result_rough: symbol_repair_stalled, 9/11 hidden checks, 9.02s.
- wording_local_repaired / game_multifile_damage_rough: behavioral_proof_deferred, 9/11 hidden checks, 136.80s.
- wording_local_repaired / game_multifile_damage_rough: behavioral_proof_deferred, 9/11 hidden checks, 136.09s.

## Validation

- 578 automated tests passed in 45.439s on the final state. Some asset-browser timer tests emitted database teardown traces; the suite still reported OK.
- Real project function searches: 48/48 passed, zero model calls. First-round median 0.6311s; repeated-round median 0.5765s, p95 0.7357s, maximum 0.7488s.

## Limits and remaining work

The variant named wording_local_repaired is an attempted guidance experiment, not a successful repair. It failed and the added worker guidance was withdrawn. The separate 4b proof-model experiment also failed all four attempts and was not enabled by default.

Wording runs use the production edit backend; router parity is checked separately, not through the GUI. Rough wording is semantically complete, not missing requirements. A no-project-context request-engine probe was stopped without results, so ambiguous-prompt clarification remains unverified. Rich route serialization was also observed at roughly 0.5–0.8MB per paired request and remains a performance follow-up.

Local candidate code often passes all hidden behavior checks while its generated proof is wrong; those are incomplete workflows, not successes. Rough wording also exposed real candidate-code defects (9/11 hidden checks), including mutation of caller data. Broader wording reliability is not established. Single-file debugging passed both final local repeats, but spawn and damage remain unreliable. No broad local reliability, speed, Codex parity or demo-readiness claim is supported. Cloud repeatability is stronger on these cases; Fast speed improvement must be assessed from effective-profile telemetry, not the requested label.

Raw attempts, failures, per-stage timing and lookup evidence are in the companion JSON. Existing cloud choices, local fallback and user settings remain intact.
