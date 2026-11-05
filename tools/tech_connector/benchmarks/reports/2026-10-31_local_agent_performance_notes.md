# Local coding agent performance: 2026-10-31

Hardware: RTX 3060 Ti, 8 GiB VRAM. `qwen2.5-coder:7b` was observed running
100% on GPU. All measured edits below used disposable Python fixtures, not
live Blender, Maya, Unreal, MotionBuilder, or Substance Painter sessions.

## Full workflow planning fix

The artifact manifest listed `EventJournal` more than once, so the planner
treated identical declarations as separate owners. `_chunk_manifest_declarations`
now merges duplicates within a file, preserving the grounded declaration flag.
Regression tests cover duplicate owners and same-named owners in separate files.

On one rerun of `holdout_event_journal` with the 7B local coder:

- Before: 11 ownership model calls, 18.88 s in ownership planning, 153.21 s
  total, `repair_analysis_failed`, 14/14 independent assertions.
- After: 4 ownership model calls, 5.21 s in ownership planning, 98.94 s
  total, `behavioral_proof_deferred`, 14/14 independent assertions.

The planning stage was 72% faster and the single total rerun was 35% faster.
Generation is stochastic, so the total-time difference is indicative rather
than a repeatability estimate. Neither attempt completed the full proof gate.

## Local model and agent-loop comparisons

For prompt variant 3 of the small focused-edit matrix, the retained 7B loop
completed 3/12 independently checked attempts in 156.32 s. An early-stop 9B
comparison completed 1/7 in 377.54 s. This hardware gives no measured reason
to promote the 9B model to the primary coding route. Cloud routes remain
available and were not changed.

Two opt-in orchestration experiments were rejected and removed:

- Compact combined code-and-test response: 0/6 completed in 74.36 s.
- Separate code and proof calls: 1/12 completed in 68.46 s.

The split pass was faster per attempt but reduced completed work per hour.
The existing focused lane remains experimental and disabled by default. It
can still approve code that fails an independent behavior check, so it should
not be used as evidence of release readiness.

An earlier attempt to move fixture cleanup ahead of proof audit was also
reverted after two full-case reruns did not improve completion. The raw
comparison artifacts remain under `tech_connector/benchmarks/results/` and
`tech_connector/benchmarks/reports/`.

## Reporting rule

The matrix summary counts every attempted edit and its elapsed time, including
failures. Completion requires a preview and an independent behavior pass.
These small fixtures share semantics across prompt variants, so a finite zero
failure count would not establish a zero general error rate or Codex parity.
