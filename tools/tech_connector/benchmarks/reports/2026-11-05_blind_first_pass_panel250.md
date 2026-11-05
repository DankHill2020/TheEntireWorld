# Blinded first-pass 250-assertion comparison

## Scope

- 250 distinct hidden assertions across 21 fresh prompt scenarios and 21 categories.
- One fresh attempt per agent and scenario; this is breadth evidence, not a repeated-run reliability estimate.
- Tech Connector used LOCAL `qwen2.5-coder:14b`; Codex used its CLI default.
- Both used the constrained `first_pass` lane. Whole-solution benchmark compilers were disabled.
- Candidate identities were hidden from evaluation until verdicts were recorded.

## Aggregate result

| Measure | Tech Connector LOCAL | Codex CLI |
|---|---:|---:|
| Hidden assertions passed (all attempts) | 167 / 250 (66.8%) | 174 / 250 (69.6%) |
| Clean eligible completions | 14 / 21 (66.7%) | 17 / 21 (81.0%) |
| 100-point eligible attempts | 9 / 14 (64.3%) | 11 / 17 (64.7%) |
| Eligible assertion result | 130 / 165 (78.8%) | 169 / 209 (80.9%) |
| Mean eligible quality | 85.5 | 87.3 |
| Median attempt time | 94.71 s | 50.40 s |
| Total attempt wall time | 50.8 min | 33.3 min |

Raw correctness was close (seven assertions), while completion eligibility and latency were the larger LOCAL deficits.

## Per-scenario hidden assertions

| Scenario | LOCAL | Codex |
|---|---:|---:|
| Clip publish | 10 / 10 | 10 / 10 |
| Asset paths | 1 / 4 | 0 / 4 |
| Multi-file asset dependencies | 7 / 10* | 2 / 10* |
| DCC falsey result | 12 / 12 | 3 / 12* |
| Image viewer LRU | 0 / 15* | 0 / 15* |
| Command registry | 15 / 15 | 15 / 15 |
| Cleanup asset catalog | 11 / 11 | 11 / 11 |
| Optional export debug | 11 / 11 | 0 / 11 |
| Blender selected export | 3 / 12 | 12 / 12 |
| Maya animation bake | 13 / 13 | 13 / 13 |
| Unreal import plan | 3 / 13 | 13 / 13 |
| Cleanup action registry | 5 / 10* | 9 / 10 |
| Maya/Blender/Unreal handoff | 3 / 12* | 12 / 12 |
| Pipeline falsey debug | 11 / 11 | 11 / 11 |
| Dependency batches | 0 / 11 | 11 / 11 |
| JSON merge patch | 11 / 11 | 11 / 11 |
| Event journal | 14 / 14* | 14 / 14 |
| Backoff tracker | 0 / 11* | 11 / 11 |
| Envelope codec | 8 / 13* | 0 / 13 |
| Painter export manifest | 15 / 15 | 0 / 15 |
| Frame-rate conversion | 14 / 16 | 16 / 16 |

`*` means the attempt was ineligible because it timed out, failed, stalled, or did not reach a clean workflow status.

## Findings and retained improvement

The highest-value defect was not raw model reasoning: the event-journal candidate passed all 14 hidden assertions but was rejected by an overly narrow static check. The check recognized literal three-field tuples but not the equivalent `sequence, *two_field_event` representation. It now proves tuple width through local aliases and starred unpacking without prescribing benchmark-specific names or algorithms.

After that static fix, a real rerun reached clean static validation but exhausted the 420-second attempt budget on a redundant model review of the documentation/type-hint-only requirement. Requirements explicitly classified by the approved plan as `quality` are now accepted from the deterministic quality gates; behavioral, structural, and unclassified clauses still require their existing independent evidence.

Fresh blinded LOCAL rerun after both changes:

- Status: `preview_ok` (eligible)
- Hidden assertions: 14 / 14
- Quality: 100
- Wall time: 244.55 seconds
- Prior panel attempt: 14 / 14 but `symbol_repair_unmapped`, 359.92 seconds
- Intermediate static-only fix: timed out at 420.03 seconds during redundant semantic review

## Next priorities

1. Improve first-pass planning for dependency scheduling, backoff/state machines, and DCC/engine plan construction.
2. Replace remaining stalled/unmapped outcomes with exact owner repair or an evidence-backed clean stop.
3. Reduce repeated class-repair latency; the event-journal correctness fix still takes about four minutes.
4. Rerun a repeated, stratified reliability matrix after the next reasoning changes. This 21-scenario breadth pass must not be presented as 250 independent prompts or as a multi-run reliability estimate.
