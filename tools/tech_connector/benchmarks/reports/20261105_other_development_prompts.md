# Other development prompts: inventory, dependency scheduling, registry cleanup and search

This round used three different frozen synthetic development cases through official project-edit prompting on qwen2.5-coder:7b local and authenticated native gpt-6.1-sol cloud. Solution compilers remained disabled. Exact prompts, source hashes, case hashes, reports and generated files are under cp1103/iteration16. No real asset/project source was uploaded; cloud saw generated fixture inputs only.

## Initial matched coding results

- Rough two-file inventory transactions: local 12/12 independent checks but behavioral_proof_deferred, 87.58s; cloud strict pass 12/12, 97.93s. Local was counted failed because its generated proof omitted two required isolated tests.
- Dependency batches and cycle detection: local behavioral_proof_deferred, evaluator stopped at a KeyError for a task appearing only as a dependency, 55.05s; cloud strict pass 11/11, 48.52s. The local candidate also reverses edge semantics and reports incomplete cycle information. Its failed evaluator is not a completed 11-check assessment.
- Registry cleanup: local symbol_repair_stalled, 5/10 checks, 11.70s; duplicate mapping and KeyError behavior remain wrong. Cloud preview_ok, 9/10 checks, 70.48s, was counted failed. The cloud dictionary is semantically correct and annotated (AnnAssign), but the frozen checker only detects ast.Assign; two unchanged seed-helper docstrings also fail its quality checks. The grader and old scores were not changed.

## Search fixes

The same five function searches ran twice under each configured route. Initial results: 12/20. Two genuine problems were reproduced: host-before-function wording returned an unrelated rig function, and a new unindexed declaration was not found.

Exact lookup now recognizes host-qualified names, verifies freshly saved declarations with bounded breadth-first source lookup when the maintained index misses them, and respects explicit source-module names when multiple definitions exist. Source fallback excludes generated directories and links and does not write to the index or call a model. New controls cover comments, newly created files, ignored generated results and module disambiguation.

Final fresh search confirmation: 20/20, median 0.632s, zero model calls. These are configured-route search measurements, not inference speed comparisons. The confirmation checker also accepts the explicit named_symbol_unverified abstention message as well as the older no-current-function wording, provided no best match is invented. Earlier records were not rescored. Source fallback remains bounded and may abstain rather than claiming a nonexistent or unverified symbol is found.

## Inventory proof repairs

The proof compiler had introduced a three-statement reference-iterator materialization scaffold, while the default-state exception authorizer still recognized only its older single-statement form. The fix recognizes that exact scaffold only; an adversarial substitution that calls production inside the reference try block is rejected. Original default-state and same-owner exception contracts remain required.

A first rerun after this fix retained one missing declaration-only test: source still passed 12/12, workflow failed, 72.93s. A second fix makes declaration-input reuse follow the actual selected fixture protocol rather than a global JSON preference. Only previously model-authored, reference-validated complete literal argument sets may be reused for declaration-only acceptance. Behavioral, order, rejection and freshness clauses retain their own independent setups and checks. No production solution or expected result is synthesized.

The next unchanged local run completed strictly: 12/12, preview_ok, 73.13s. A further matched local/cloud confirmation is recorded in the companion JSON when complete. This is a repair of a workflow gate, not retroactive promotion of earlier failed runs.

## Remaining work

Local dependency scheduling, local module-level registry cleanup, and the registry checker's annotated-dictionary limitation remain open. Passing the inventory and search cases does not make the whole application demo-ready. Timing observations include overlapping local/cloud jobs and some regression checks; no isolated-hardware speed claim is made. No UI, DCC or image-editor changes were performed in this coding round.

## Final confirmation

The same inventory prompt passed strictly on local in 75.26s and cloud in 83.44s, 12/12 independent checks and every workflow gate. Captured source and selected-case hashes matched for this pair. Local now has two consecutive post-fix passes (73.13s, 75.26s), which is bounded evidence, not a broad zero-failure claim. Full regression suite: 1,350 passed in 60.43s. All owned model jobs completed.
