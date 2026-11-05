# Raw reasoning and first-pass implementation evidence

## Evaluation integrity

The `--raw-reasoning` benchmark mode disables every registered whole-solution
compiler, including the handoff-manifest compiler, and limits the production
project-edit workflow to one implementation attempt. Hidden evaluators and case
prompts are unchanged. Each measured run uses a fresh workspace, a fresh worker
process, and an explicit cold-model reset.

## Baseline

The cold `qwen2.5-coder:7b` five-case baseline passed 40 of 76 hidden assertions:

- Painter export manifest: 15/15, 95 points, 79.34 seconds.
- MotionBuilder take export: 4/15, 51 points, 18.76 seconds.
- Multi-file combat damage: 0/11, 35 points, 25.30 seconds.
- Inventory transaction: 2/15, 43 points, 14.09 seconds.
- Animation events: 19/20, 92 points, 148.35 seconds.

Report: `C:\Users\Aaron\AppData\Local\Temp\tc_raw_reasoning_7b_0be547728034455a939c8d8b052e5fef\report.json`

## Changes

- Added requirement-derived reasoning checklists for interacting sentinel,
  strict-type, normalization, ordering, selection, deduplication, rejection,
  output-shape, and immutability clauses.
- Made small rejected-function correction use a complete owner-scoped rewrite by
  default instead of a fragile literal snippet edit. Explicit literal-edit mode
  remains available.
- Added generic reasoning guidance for pair streams, sequential accumulators,
  single-pass generators, mapping protocols, missing-key defaults, and locally
  imported standard-library abstractions.
- Added complexity-gated local routing: complex first callable implementations
  use an installed deep model, while planning, proof work, simple callables, and
  source-grounded correction remain on the fast selected coder. Cloud selections
  are never replaced by this local route.
- Added trace metadata identifying every deep-local route and its threshold
  decision.

## Measured results

The direct Codex CLI baseline (`gpt-6.1-sol`) passed all 76/76 hidden
assertions across the same five fresh-workspace cases:

- Painter export manifest: 15/15, 100 points, 68.97 seconds.
- MotionBuilder take export: 15/15, 100 points, 88.66 seconds.
- Multi-file combat damage: 11/11, 100 points, 47.41 seconds.
- Inventory transaction: 15/15, 90 points, 49.57 seconds.
- Animation events: 20/20, 100 points, 62.99 seconds.

Report: `C:\Users\Aaron\AppData\Local\Temp\tc_raw_codex_baseline_d50b260fc7f241e9b986989df2c25b62\report.json`

With the checklist and complete correction path, the same cold 7B worker improved
MotionBuilder from 4/15 to 12/15 and one inventory sample from 2/15 to 9/15.
The multi-file combat case remained 0/11 on 7B, demonstrating a real capacity
boundary rather than a missing prompt clause.

Full 9B execution improved the hard cases but was too slow as a global default:

- Multi-file combat: 9/11, 84.1 points, 301.64 seconds.
- Inventory transaction: 11/15, 79 points, 426.04 seconds.

Report: `C:\Users\Aaron\AppData\Local\Temp\tc_raw_reasoning_q35_9b_77a118ef61d040f59b4a9913438f7e8a\report.json`

Selective routing preserved the multi-file result at 9/11 and 84.1 points while
reducing wall time to 133.82 seconds. The 9B model authored only the seven-clause
`simulate_hits` repair; the selected 7B worker handled the rest, including proof.

Report: `C:\Users\Aaron\AppData\Local\Temp\tc_raw_reasoning_selective_c04b0eb745df48a6bbef61d1dd815f5b\report.json`

The inventory route remains variable. One full-9B run reached 11/15, while a
selective run rejected otherwise substantive proposals for undefined names and
retained the original source. The import guidance now closes the observed
`collections.abc.Mapping` rejection, but a subsequent cold stress sample exceeded
the public-demo latency budget and was stopped. This route should be presented as
quality escalation, not guaranteed interactive latency.

The best observed LOCAL results across these cases reached 73/76 hidden
assertions, but that number combines different runs and is not a stable cohort.
MotionBuilder varied from 14/15 to 4/15 across samples. It must not be presented
as parity with Codex's repeatable 76/76 result.

## Unfamiliar-domain generalization

The architecture was also tested on an unrelated dependency-graph scheduling
holdout with registered solution compilers disabled. This test exposed and drove
several general fixes:

- exact module-qualified callable identity and ambiguity handling;
- type-compatible pipeline links without guessed dictionary keys or list index 0;
- clause-ledger planning for complex local functions and initial classes;
- quality-model wall/no-progress budgets aligned with the caller budget;
- advisory checklist transport separated from executable proof;
- a conservative explicit-return guard for implicit-`None` fallthrough;
- a domain-neutral relation algorithm checklist: complete entity universe,
  readiness predicate, state transition, progress measure, and unresolved state;
- removal of a benchmark-specific bounded-journal recipe in favor of a generic
  class state-invariant ledger.

The final measured graph sample still failed (6/11 assertions before the latest
return/progress guards); accepted candidates reached executable behavior proofs
but did not converge within the demo budget. This is an honest remaining local
model reasoning gap. No graph-specific compiler or hidden-evaluator knowledge was
added.

## Regression gates

- Benchmark suite: 1,426 passed after the generalization changes.
- Service suite: 226 passed, 1 skipped.
- Focused raw-mode, routing, checklist, correction, and manager/worker tests:
  27 passed before the full suites.

## Honest conclusion

LOCAL is stronger at first-pass implementation than the original 7B baseline,
especially on multi-clause and multi-file tasks. It is not yet uniformly equivalent
to a frontier cloud coder; direct Codex remains materially stronger and more stable
on unfamiliar algorithmic work. The strongest measured architecture is hybrid within
the local stack: fast coder by default, one observable deep-local implementation
call for high-interaction owners, fast bounded correction, and unchanged strict
verification. Proof generation and deep-model latency remain the largest gaps.
