# Prompt context and reliability: round 6

Implemented observed progress findings and contextual final results in normal chat/editor project-edit paths. Reports identify affected files, actual checks, elapsed time, recorded model errors, and next actions. Preview results explicitly say files have not been saved. Progress formatting adds no model calls and does not expose private model reasoning.

Validation: 765 regression tests passed in 74.570 seconds. UI behavior is covered by tests; the running application was not restarted or visually verified.

32 scored benchmark attempts were retained across successive revisions. Interrupted requests are unscored. These are real project-edit workflow runs, not unit tests; independent hidden checks determine strict completion.

## Latest cloud cohort

- debug_pipeline_falsey_step_result_professional: preview_ok, 11/11 hidden checks, 44.37s; strict pass=True.
- game_multifile_cooldowns_professional: preview_ok, 14/14 hidden checks, 78.03s; strict pass=True.
- game_multifile_cooldowns_rough: preview_ok, 14/14 hidden checks, 66.82s; strict pass=True.

## Local findings

- Combat professional passed twice: 59.35s and 58.08s, 11/11 hidden checks.
- Broader local reliability is not ready: rough combat binding errors, asset traversal/missing-leaf errors, and reference authors omitting required input validation remain.
- One local cooldown result reported preview_ok but passed only 10/14 hidden checks. It remains a failed result; isolated boolean and empty-input proof coverage was strengthened afterward.
- Latest local cohort stalled before useful generation (140.87s debug; 135.69s cooldown). Another request was interrupted and unscored.
- A bounded 30-second health check also timed out. With no other active model clients, only the stalled model runner was recycled. A fresh health check returned READY in 9.10s. This establishes serving recovery, not coding correctness.

## Changes and boundaries

Added professional/rough cooldown prompts, import ownership resolution, annotation-free reference interfaces, one bounded reference-review reconciliation, bounded reference correction fallback, concrete fixture container schemas, and a request-wide fixture generation call budget. Existing cloud options and local preferences remain intact. No bounded production solution compiler or hidden-check weakening was added.

The optional local proof profile remains opt-in. Cloud and local have different route policies. Source revisions and serving contention prevent treating all attempts as a controlled timing comparison. Budget speed improvement is not yet live verified. No demo-readiness or Codex-parity claim is supported.

Full per-attempt status, timings, errors, evidence paths and current source hashes are in the adjacent JSON. Regression output is in the adjacent log.
