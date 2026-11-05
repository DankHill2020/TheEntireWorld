# Prompt repairs and paired reruns — 2026-11-03

Local is not demo-ready. All results below require a completed workflow, clean scope/syntax/quality, and every original hidden assertion passing. Passing a subset is not completion.

The same seven varied prompts were rerun on both routes. Additional breadth cases cover cleanup, caches, queues, host export planning and multi-file dependency edits. Every attempt, exact request, grader hash and timing is retained in the adjacent JSON.

## Separate cohorts

- breadth_round10_cloud: 10/11 strict completions; median 63.54s; maximum 158.51s.
- checklist_round10_cloud: 7/7 strict completions; median 44.28s; maximum 80.67s.
- checklist_round10_local: 0/7 strict completions; median 30.16s; maximum 70.35s.
- class_plan_round10_cloud: 2/4 strict completions; median 206.88s; maximum 300.06s.
- class_plan_round10_local: 0/4 strict completions; median 34.75s; maximum 71.36s.
- final_source_round10_local: 0/7 strict completions; median 76.52s; maximum 193.39s.
- instruct_round10_local: 0/11 strict completions; median 35.87s; maximum 136.13s.
- protocol_round10_cloud: 0/7 strict completions; median 0.24s; maximum 0.25s.
- protocol_round10_local: 0/7 strict completions; median 146.38s; maximum 240.02s.
- protocol_valid_round10_cloud: 7/7 strict completions; median 79.62s; maximum 214.87s.
- raw_round10_local: 1/18 strict completions; median 33.81s; maximum 135.28s.
- runtime_round10_cloud: 34/36 strict completions; median 82.64s; maximum 268.86s.
- source_round10_cloud: 7/7 strict completions; median 65.44s; maximum 89.08s.
- source_round10_local: 0/7 strict completions; median 11.82s; maximum 125.11s.

## Changes and remaining failures

- AST-preserving expression layout with final staged proof rerun.
- One bounded missing-proof cloud completion with source-immutability gate.
- Skip a repeated rejected cached cloud preview; preserve its failed timing evidence.
- Catch explicit numeric contradictions, missing isolated reference bindings and a canonical nonterminating iterator loop.
- Allow exact-number standard-library references and preserve generic protocol types.
- Opt-in complete-source generation experiments; no local model default was changed.

Cloud timeline and handoff presentation rejection was repaired without regenerating executable logic. Missing-test fallback and repeated cached-preview calls were separate slowdowns. A cloud test-only follow-up may create proofs but cannot modify the staged production source; real subprocess tests exercise this gate.

The local checklist did not improve results. A structured-thinking experiment returned empty final responses and was removed. Non-thinking final-source trials remain experimental; neither partial hidden scores nor faster failures are called speed improvements.

The completed source regression run passed 871 tests in 52.410s. These are infrastructure regression checks, not 854 successful model prompts.

The unused 3B coder model was removed (approximately 1.8 GB reclaimed). Configured models and the user-requested background 14B download were preserved. The download is not yet tested. Broad-cloud and class-pilot jobs overlapped, so their timings are not a controlled causal comparison.

No live Blender/Maya/Unreal export, local/cloud parity, zero-failure rate, or whole-product demo-readiness claim is supported by this report.
