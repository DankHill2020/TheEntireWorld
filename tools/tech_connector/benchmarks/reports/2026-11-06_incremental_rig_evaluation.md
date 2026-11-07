# Incremental rig evaluated-output cache

Date: 2026-11-06

## Outcome

Local rig evaluation now preserves verified node outputs between evaluations and recooks only edited nodes plus their downstream consumers. Transform matrices, constraints, pose readers, and final result assembly remain deterministic on every request.

## Implemented behavior

- Each editable rig graph owns a private evaluated-attribute cache separate from serialized authoring data.
- Native edits mark both direct-propagation and full-evaluation dirty state; consuming one path no longer incorrectly clears the other.
- The compiled dependency schedule converts dirty roots into an affected downstream mask.
- Unaffected node outputs are reused; affected nodes begin with their previous connected inputs plus current authored values and are reevaluated in topological order.
- Structural edits clear the evaluated-output cache alongside the compiled schedule.
- `invalidate_evaluated_outputs(node_ids)` supports integrations that directly mutate graph dictionaries while preserving narrow downstream invalidation.
- Mutable generated outputs are copied at the result/cache boundary so a result caller cannot corrupt future evaluations.
- `TECH_CONNECTOR_EVALUATION_CACHE_MAX_NODES` bounds cache eligibility; the default is 100,000 nodes. Larger graphs continue through the uncached evaluator.
- Runtime diagnostics report cooked, reused, dirty-root, cache-enabled, cache-size, and wall-time values.

## Measurements

Local synthetic chain with 10,000 unit-conversion nodes and 9,999 directed edges:

| Evaluation | Time | Nodes cooked | Nodes reused |
| --- | ---: | ---: | ---: |
| First full evaluation | 156.7 ms | 10,000 | 0 |
| Clean reevaluation | 28.9 ms | 0 | 10,000 |
| Dirty tail from node 9,990 | 28.5 ms | 10 | 9,990 |

Clean reevaluation is approximately 5.4 times faster. Dirty-tail wall time is dominated by returning the complete 10,000-node result mapping; actual node cooking remains limited to the ten affected nodes.

## Validation

- Incremental graph tests cover clean reuse, dirty downstream evaluation, direct-propagation isolation, structural invalidation, third-party invalidation, mutable result isolation, cache-budget fallback, profiling counts, cycles, and a 5,000-node executable regression.
- Rig, conversion, scene-delta, and DCC handoff focused surface: 99 passed.

## Remaining work

- Consumers that only need changed outputs should receive a changed-only result view, avoiding full result-map materialization on small dirty waves.
- Safe evaluator classes can later execute independent schedule batches concurrently.
- The existing uncommitted DCC bridge/viewport revision work should be integrated in a separate commit after its ownership boundary is clean.
