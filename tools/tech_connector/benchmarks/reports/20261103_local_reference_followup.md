# Local reference reliability follow-up

Demo readiness remains unproven. The experimental repair is OFF by default. No 14B inference was used.

Official original Painter prompt, unchanged hidden checker, selected solution compilers disabled. Independent references never receive production code or outputs. No live DCC execution.

- witness_round11_local7b: 0/2 strict completions; frozen timing comparison valid=True.
  - behavioral_proof_deferred: 15/15 hidden checks; 99.44s.
  - behavioral_proof_deferred: 15/15 hidden checks; 99.32s.
- counterexample_round11_local7b: 0/2 strict completions; frozen timing comparison valid=False.
  - behavioral_proof_deferred: 15/15 hidden checks; 110.28s.
  - behavioral_proof_deferred: 15/15 hidden checks; 98.88s.
- regeneration_round11_local7b: 0/2 strict completions; frozen timing comparison valid=True.
  - behavioral_proof_deferred: 15/15 hidden checks; 101.70s.
  - behavioral_proof_deferred: 15/15 hidden checks; 99.01s.

Generated production code continues passing 15/15 hidden checks in these runs, but generated proofs remain incomplete. No demonstrated end-to-end reliability or speed improvement; do not promote this experimental route. Regeneration must preserve every earlier proof, not merely pass the disputed input.

Regression suite passed: 983 executions, including seven inherited duplicates; 976 distinct tests. After removing duplicate inheritance, the dedicated 11-test reference suite also passed. Counts describe infrastructure tests, not successful LLM tasks.

The regenerated reference is adopted atomically only after the original disputed proof and every previously accepted proof pass unchanged. Invalid syntax, changed public signatures, sibling/global changes and proof regressions retain the old reference.

Raw Python transport removes one JSON source-escaping failure mode. Repeated diagnostic failures remain recorded; a single successful repair replay does not establish reliability.