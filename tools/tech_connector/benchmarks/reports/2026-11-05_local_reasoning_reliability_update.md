# LOCAL reasoning reliability update — 2026-11-05

All measurements below are fresh, blind, first-pass runs with registered
whole-solution compilers disabled (`--raw-reasoning`). The selected worker was
`ollama:qwen2.5-coder:14b`; stage routing could use the installed local quality
model where the production workflow selected it.

| Scenario | Earlier result | Best fresh result | Wall time | Evidence |
| --- | ---: | ---: | ---: | --- |
| Dependency execution batches | 0/11 | 11/11 | 234.92s | `2026-11-05_reasoning_v9_dependency` |
| Thread-safe backoff tracker | 0/11 | 11/11 | 117.84s | `2026-11-05_reasoning_v3_backoff` |
| TTL + LRU image cache | 0/15 | 14/15 | 178.96s | `2026-11-05_reasoning_v8_lru` |

The remaining LRU miss is constructor capacity rejection. The independent
semantic reviewer identified the exact missing `capacity < 1` guard, but the
focused repair transaction rejected that semantic finding because it was not
present in the preceding static-error baseline. This is the next minimal-delta
reliability target: admit independently grounded semantic findings as
first-class repair evidence without weakening monotonic repair checks.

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

Focused regression suite: **37 passed**.
