# Structurally gated first-pass reasoning — 2026-11-06

## Scope

- Restored 167/250 first-pass orchestration baseline.
- LOCAL `qwen2.5-coder:14b`, raw-reasoning mode, solution compilers disabled.
- One blinded breadth run across 21 scenarios and 250 hidden assertions.
- Three additional fresh repetitions for every changed family and three unaffected controls.
- Structural guidance activates only for strongly detected dependency graphs,
  keyed retry state machines, and bounded monotonic event state.

## Breadth result

| Measure | Proven prior LOCAL | Structurally gated LOCAL | Delta |
|---|---:|---:|---:|
| Hidden assertions | 167 / 250 | 184 / 250 | +17 |
| Clean eligible completions | 14 / 21 | 16 / 21 | +2 |
| Behaviorally perfect scenarios | 10 / 21 | 12 / 21 | +2 |
| Total attempt wall time | 50.8 min | 31.8 min | -19.0 min |

The earlier paired Codex CLI result was 174/250. The new LOCAL result is ten
assertions higher, but this is not a fresh paired Codex rerun and must not be
presented as a current head-to-head comparison.

## Changed-family repeated gate

| Scenario | Repetitions | Worst | Median | Eligible | Median wall | Worst wall |
|---|---:|---:|---:|---:|---:|---:|
| Dependency batches | 3 | 11/11 | 11/11 | 3/3 | 114.83s | 115.68s |
| Backoff tracker | 3 | 11/11 | 11/11 | 3/3 | 372.25s | 374.14s |
| Event journal | 3 | 14/14 | 14/14 | 3/3 | 122.48s | 138.77s |

Backoff correctness is repeatable, but its bimodal class-generation latency is
still a public-demo risk despite remaining below the 420-second attempt cap.

## Unaffected controls

| Scenario | Repetitions | Worst | Eligible | Median wall | Worst wall |
|---|---:|---:|---:|---:|---:|
| Command registry | 3 | 15/15 | 3/3 | 0.97s | 0.97s |
| Optional export | 3 | 11/11 | 3/3 | 63.38s | 73.44s |
| JSON merge patch | 3 | 11/11 | 3/3 | 56.86s | 65.70s |

The executable regression gate rejects fewer than three samples, any assertion
drop below the configured floor, any required eligibility loss, or an attempt
above the configured wall-time bound.

## Remaining breadth gaps

- Multi-file asset dependencies: 2/10, stalled.
- Image-cache TTL/LRU: 0/15, unmapped.
- Blender export planning: 3/12.
- Unreal import planning: 3/13.
- Action registry: 5/10, stalled.
- Cross-DCC handoff manifest: 3/12, stalled.
- Envelope codec: 8/13, plan correction required.

The next safe slice is a separately detected cross-file data-flow/path-policy
lane. It must retain this structural-lane gate and the proven unaffected controls.

## Artifacts

- Breadth report: `%TEMP%/tc_panel250_structural_lane_20261106/report.json`
- Changed-family repetitions: `%TEMP%/tc_structural_lane_targets_r3_20261106/report.json`
- Control repetitions: `%TEMP%/tc_structural_lane_controls_r3_20261106/report.json`
