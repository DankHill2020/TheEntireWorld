# LOCAL reasoning reliability update — 2026-11-05

All measurements below are fresh, blind, first-pass runs with registered
whole-solution compilers disabled (`--raw-reasoning`). The selected worker was
`ollama:qwen2.5-coder:14b`; stage routing could use the installed local quality
model where the production workflow selected it.

| Scenario | Earlier result | Best fresh result | Wall time | Evidence |
| --- | ---: | ---: | ---: | --- |
| Dependency execution batches | 0/11 | 11/11 | 234.92s | `2026-11-05_reasoning_v9_dependency` |
| Thread-safe backoff tracker | 0/11 | 11/11 | 117.84s | `2026-11-05_reasoning_v3_backoff` |
| TTL + LRU image cache | 0/15 | 15/15 | 440.79s | `2026-11-05_reasoning_v12_lru` |

The 15/15 LRU run retained behaviorally correct source, but the adapter status
was `symbol_repair_stalled` because the semantic reviewer incorrectly asked
`__len__` to stop removing expired entries. That finding contradicts both live
length semantics and the deterministic TTL validator. Subsequent changes admit
source-grounded implementation/API/validation findings as focused-repair
evidence, detect reversed TTL age arithmetic, recognize injected callable
attributes such as `self._clock`, and discard the contradictory lazy-expiry
review finding. Fresh class synthesis remains variable, so repeatable eligible
15/15—not merely a best behavioral run—is the next gate before the full panel.

Implemented in this update:

- structured owner checklists for high-clause local function repairs;
- lossless dependency/state-machine reasoning guidance;
- coherent-class routing to the installed deep local model;
- model-specific routing that leaves cloud models on the same contract,
  permission, validation, and verification architecture;
- correct first-pass proof accounting (skipped runtime proof is not mislabeled
  as structural proof);
- behavior-role semantic ledger coverage and larger first-pass review batches;
- independent registered-contract proof at the final synthesis boundary;
- ordinary support imports in isolated class contract verification;
- dead-expression and unused-state validation improvements;
- redundant diagnosis avoidance when an exact static finding already exists.
- prefix-safe semantic repair evidence, including validation findings;
- current-minus-stored TTL direction validation;
- injected callable attributes distinguished from unresolved private methods;
- deterministic arbitration of semantic-review claims contradicted by owner AST.

Focused regression suites: **37 passed** before the follow-up and **7 passed**
for the new semantic/TTL evidence checks.
