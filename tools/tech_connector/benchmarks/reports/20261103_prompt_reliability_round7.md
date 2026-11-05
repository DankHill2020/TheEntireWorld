# Prompt reliability and timing: round 7

Status: ongoing. The complete cloud cohort passed; broad local demo readiness is not established.

## Verified changes

- Rejected model source is no longer returned as an applicable repair. Exact rejection evidence survives formatting and reaches bounded retries.
- Static source failures can use exact-source edits in the normal workflow. Experimental runtime edit authoring remains opt-in.
- Independent references retain explicit shared scalar validation on empty inputs; a helper inside a loop/comprehension cannot establish that boundary.
- Proof validation and cleanup now agree on the original unambiguous exception for explicit empty-input validation. Correct rejection assertions are preserved.
- Pure file-target directives are classified from their authoritative text, including rough wording and model role-name variants.
- Missing-proof paths return unresolved findings instead of crashing on an uninitialized error list.
- Generic boolean-boundary probes use valid fixture seeds and the original exception contract. Original model probes and reference preflight remain intact.
- Fixture calls remain bounded; smaller batches retain every original requirement. Cloud setup/preflight timing coverage was added.

## Latest complete cloud cohort

12/12 strict passes; every professional/rough case ran twice.
- game_multifile_asset_dependencies_professional: 59.89s (10/10), 74.71s (10/10)
- game_multifile_asset_dependencies_rough: 54.97s (10/10), 66.66s (10/10)
- game_multifile_cooldowns_professional: 48.33s (14/14), 34.42s (14/14)
- game_multifile_cooldowns_rough: 64.82s (14/14), 57.49s (14/14)
- game_multifile_damage_professional: 85.94s (11/11), 90.72s (11/11)
- game_multifile_damage_rough: 67.53s (11/11), 60.50s (11/11)

## Verified local improvement

Professional cooldown previously passed all 14 independent checks but remained proof-deferred at 117.23s and 115.24s. Four redundant model audit calls consumed 36.39s and 34.74s. After preserving its valid empty-input rejection proof, it completed strictly at 78.51s and 77.88s with zero such audit calls. Professional combat also repeatedly completes around 48–52s.

Remaining local failures include rough-code binding/validation mistakes, missing-leaf and input-preservation errors, and reference/fixture correctness. A safe early rejection or a partial hidden score is a failure. The added interpretation-pass experiment was 0/6 and was not promoted.

## Checker revision

The combat spy now accepts the valid armor keyword. All 11 checks remain; old results were not rescored. The new keyword_revision cohorts were run fresh. Smaller-model rough code passed hidden checks twice but independent reference generation still deferred completion.

## Cohort inventory

- consumer_scope_round7_local: 2/12 strict completions.
- focused_retry_round7_local: 0/2 strict completions.
- gpu24_paired_round7_local: 0/3 strict completions.
- interpreted_round7_local: 0/6 strict completions.
- keyword_revision_4b_round7_local: 0/4 strict completions.
- keyword_revision_7b_round7_local: 2/4 strict completions.
- keyword_revision_round7_cloud: 4/4 strict completions.
- literal_owner_round7_local: 4/12 strict completions.
- modern_worker_probe_round7_local: 0/2 strict completions.
- normal_workflow_round7_local: 0/6 strict completions.
- paired_round7_local: 0/3 strict completions.
- postfix_round7_cloud: 1/2 strict completions.
- postfix_round7_local: 2/12 strict completions.
- repaired_boundary_round7_cloud: 11/12 strict completions.
- repaired_boundary_round7_local: 2/12 strict completions.
- rough_planning_round7_cloud: 2/2 strict completions.
- stable_round7_cloud: 12/12 strict completions.
- verified_final_round7_local: 2/12 strict completions.

122 scored attempts currently retained; 3 interrupted or still-running request artifacts are unscored. These are attempts, not unique tasks.

## Evidence and limits

The adjacent JSON contains exact prompts, identical seed/grader hashes for each wording pair, every retained attempt, stage timings, failures, evidence paths, and source hashes. Full regression suite: 802 passed in 44.175 seconds. The normal workflow control completed with no strict passes. Fresh combat cohorts use the corrected keyword-compatible spy; previous scores are unchanged.

These cohorts span source revisions. GPU/background state changed, and cloud/local run different agent workflows. Do not infer Codex parity, zero failure rate, controlled throughput, or live DCC demo readiness from these results. Saved local preferences and cloud authentication remain intact.
