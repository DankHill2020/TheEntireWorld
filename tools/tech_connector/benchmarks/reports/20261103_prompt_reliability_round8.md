# Prompt reliability: round 8

Local demo readiness remains unestablished. This round tests the same professional and rough combat prompts and retains every failed attempt. The observation-policy cohort measures the concrete fixture fixes after earlier unsuccessful experiments.

## Changes evaluated

- Fixed stale required signatures when the approved request explicitly changes the callable API.
- Literal source edits tolerate unchanged entries only alongside actual exact changes; wholly unchanged or unmatched edits still fail atomically.
- Valid type(value) is bool rejection guards are no longer falsely rejected.
- Only identical evidenced literal constant echoes can be discarded around the exact function; changed constants and extra definitions remain rejected.
- Independent review receives deterministic parameter-shape evidence without candidate bodies.
- Optional fixture identity and helper observations are constrained to the exact bound original clause. Unsupported model assertions are invalid fixture data, not production failures.
- Failed literal edits now retain real source and separate edit diagnostics; error markers never replace source context.
- Unsuccessful complete-source validation-repair experiment is opt-in; expanded initial guidance restored to the prior form.
- Separate newer-model code/proof role control and capped source-reasoning worker experiment.

## Results

- bool_guard_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 23.63s, behavioral_proof_deferred, 11/11 independent assertions.
  - game_multifile_damage_professional: 22.29s, behavioral_proof_deferred, 11/11 independent assertions.
  - game_multifile_damage_rough: 8.24s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 8.14s, symbol_repair_stalled, 0/11 independent assertions.
- concise_transaction_round8_cloud: 4/4 strict completions.
  - game_multifile_damage_professional: 56.56s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_professional: 64.12s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 72.74s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 73.59s, preview_ok, 11/11 independent assertions.
- concise_transaction_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 13.6s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_professional: 11.29s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 8.13s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 8.19s, symbol_repair_stalled, 0/11 independent assertions.
- dependency_context_round8_cloud: 4/4 strict completions.
  - game_multifile_damage_professional: 55.72s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_professional: 80.56s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 76.2s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 92.31s, preview_ok, 11/11 independent assertions.
- dependency_context_round8_local: 1/4 strict completions.
  - game_multifile_damage_professional: 51.57s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_professional: 66.03s, symbol_repair_stalled, 8/11 independent assertions.
  - game_multifile_damage_rough: 13.95s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 35.53s, behavioral_proof_deferred, 11/11 independent assertions.
- echo_review_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 62.04s, symbol_repair_stalled, 11/11 independent assertions.
  - game_multifile_damage_professional: 59.86s, symbol_repair_stalled, 11/11 independent assertions.
  - game_multifile_damage_rough: 14.25s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 13.35s, symbol_repair_stalled, 0/11 independent assertions.
- hybrid_policy_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 51.75s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_professional: 50.0s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 38.52s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 38.36s, symbol_repair_stalled, 0/11 independent assertions.
- instruct_policy_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 136.52s, symbol_repair_stalled, 8/11 independent assertions.
  - game_multifile_damage_professional: 9.05s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 25.17s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 24.4s, symbol_repair_stalled, 0/11 independent assertions.
- larger_local_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 33.79s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_professional: 22.34s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 14.92s, plan_resolution_failed, 0/11 independent assertions.
  - game_multifile_damage_rough: 209.17s, behavioral_proof_deferred, 9/11 independent assertions.
- line_protocol_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 78.38s, symbol_repair_unmapped, 0/11 independent assertions.
  - game_multifile_damage_professional: 55.87s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 7.13s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 6.63s, symbol_repair_stalled, 0/11 independent assertions.
- modern_roles_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 57.13s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_professional: 52.32s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 100.19s, behavioral_proof_deferred, 8/11 independent assertions.
  - game_multifile_damage_rough: 100.77s, behavioral_proof_deferred, 8/11 independent assertions.
- observation_policy_round8_local: 2/4 strict completions.
  - game_multifile_damage_professional: 45.03s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_professional: 43.71s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 13.42s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 13.41s, symbol_repair_stalled, 0/11 independent assertions.
- reasoning_source_round8_local: 0/1 strict completions.
  - game_multifile_damage_rough: 122.16s, symbol_repair_stalled, 0/11 independent assertions.
- signature_handoff_round8_cloud: 4/4 strict completions.
  - game_multifile_damage_professional: 61.78s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_professional: 58.92s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 78.47s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 69.3s, preview_ok, 11/11 independent assertions.
- signature_handoff_round8_local: 0/1 strict completions.
  - game_multifile_damage_professional: 57.96s, symbol_repair_stalled, 0/11 independent assertions.
- signature_serial_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 31.37s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_professional: 28.21s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 63.76s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 63.14s, symbol_repair_stalled, 0/11 independent assertions.
- validation_repair_round8_cloud: 4/4 strict completions.
  - game_multifile_damage_professional: 60.87s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_professional: 62.16s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 73.63s, preview_ok, 11/11 independent assertions.
  - game_multifile_damage_rough: 65.83s, preview_ok, 11/11 independent assertions.
- validation_repair_round8_local: 0/4 strict completions.
  - game_multifile_damage_professional: 16.85s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_professional: 12.65s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 17.36s, symbol_repair_stalled, 0/11 independent assertions.
  - game_multifile_damage_rough: 16.07s, symbol_repair_stalled, 0/11 independent assertions.

## Interpretation

Initial 7B validation-prompt and newer-model experiments regressed; they were not promoted. The observation_policy and hybrid_policy cohorts follow the actual fixture-scope fixes; only strict eligible completions count. The signature_serial cohort is the fresh serial local comparison after the concrete handoff fixes. Capped reasoning produced no source and was stopped. One overlapped local comparison was interrupted and retained unscored; the last 9B wall time is resource-confounded. Cloud cohorts each completed four attempts. Static rejection, partial hidden score, or proof-deferred code is not a completed task.

## Verified fixture improvement

Same professional case: before observation-policy fix, hidden checks were 11/11 but completion stalled at 62.039s and 59.860s. After the fix, strict completions passed at 45.026s and 43.711s. Source repair calls fell from four to two and the extra repair-planning call disappeared. These are two repetitions of one case, not a general throughput guarantee.

## Evidence

820 regression tests; result: passed. Adjacent JSON retains exact prompts, per-attempt grader hashes, source hashes, errors, stage timings, and evidence paths. No tests or expected outputs were weakened.

Two wording variants of one multi-file combat task, repeated; not broad task coverage.
Cohorts span source revisions. Sidecar source snapshots are partial; latest manifest identifies relevant final sources. Do not pool cohorts into a failure-rate claim.
All 11 independent assertions unchanged from round7 keyword-compatible checker. Old attempts not rescored.
Experimental code/proof profiles are opt-in. Reasoning probe uses capped worker-only overrides; saved preferences and cloud authentication untouched.
Rejected source never applied. Headless disposable project edits, not live DCC validation.
