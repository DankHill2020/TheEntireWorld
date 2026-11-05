# Chat reliability investigation â€” 2026-11-02, round 3

Status: not demo-ready. No model parity claim. Cloud options remain intact.

The matched five-case matrix used professional and rough debug prompts, spawn-budget code, and professional/rough multi-file damage prompts. Each case ran twice per route with unchanged hidden evaluators. Strict completion requires successful workflow completion, every hidden behavior check, syntax, quality and scope checks.

- Local 7B: 4/10 strict completions. Passing debug attempts took 34.66â€“38.65 seconds. A reported preview success on spawn passed only 7/8 hidden checks and remains a failure.
- Cloud: 10/10 strict completions, 29.82â€“73.80 seconds. Cloud used Fast depth; local used Balanced. This is not an equal reasoning-budget comparison.
- A narrower earlier local probe completed twice at 34.51 and 33.49 seconds after restoring the original request to proof generation. Broader repeats did not establish reliable completion.
- Regression suite: 649 tests passed in 50.604 seconds. Four focused owner-suite checks also passed after the last revision. These checks do not supersede real workflow failures.

Implemented safeguards include full request retention for proof/reference authoring, structured documentation repair, explicit None-rejection coverage, and candidate-blind reference fixture preflight. Experimental contract-first generation and owner-suite grouping remain opt-in; the latter has not established a reliability or speed gain.

Latest owner-suite paired probe: local 0/2 strict completions (65.16 and 65.15 seconds; one candidate passed all hidden checks but proof remained deferred); cloud 2/2 (30.56 and 40.39 seconds). No local speed or completion gain established.

Remaining failures: generated fixtures with multiple invalid arguments, incomplete None rejection in production, repeated proof calls, and missing required proof methods after retries. Correct production with deferred proof still counts as incomplete.

Evidence: iteration3_evidence.json retains attempt statuses, hidden-check counts, timings and experiment labels. Experiments span source revisions and must not be pooled into a causal timing claim. Raw workspaces and failed outputs are retained locally. No old attempts were rescored.

GitHub request: inventory found TheEntireWorld and TechConnector-Backend, the latter in two checkouts. Remote references were refreshed. Working trees contain unrelated pending changes. Publication remains pending completion/review of the relevant changes; nothing has been pushed by this round.
