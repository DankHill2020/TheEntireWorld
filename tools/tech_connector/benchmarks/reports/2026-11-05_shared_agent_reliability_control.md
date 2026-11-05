# Shared local/cloud agent reliability control

Date: 2026-11-05

## Result

Tech Connector now uses one provider-neutral reliability control plane for
local and cloud goal execution. The live chat path, adaptive engine, durable
checkpoints, benchmark runner, and DCC preflight share compact context,
attempt evidence, route recommendations, failure categories, repair ownership,
and trace records.

The architecture does not silently spend cloud resources. A stalled local run
may recommend a cloud code model, but the route remains local until cloud
fallback is explicitly approved. An explicit cloud selection is preserved and
is no longer replaced by a local model-budget setting. Explicit local model
selections are likewise preserved, including unprefixed Ollama tags such as
`qwen2.5-coder:7b`.

## Implemented controls

### Compact context capsules

Each executable goal receives a bounded, source-hashed capsule containing:

- goal ID, objective, and success condition;
- resolved target and narrowest scope;
- dependency IDs and bounded validated outputs;
- bounded relevant evidence;
- proven requirements and current failures;
- recent attempt strategies and signatures; and
- mutation scope, risk, and confirmation requirements.

The same capsule builder is used by the adaptive prompt assembler and the live
chat goal prompt. Large dependency outputs, evidence, and diagnostics are
progressively summarized instead of allowing prompt growth to be unbounded.

### Evidence-aware retries and repair ownership

Every recorded attempt has a stable signature over stage, strategy, candidate
fingerprint, failure category, and diagnostics. Repeating an equivalent failed
strategy is rejected and the next decision requires a changed strategy.

Repair ownership is extracted in descending confidence order from explicit
owner tags, exact `path.py:symbol` diagnostics, and the deepest production
traceback frame. Ambiguous diagnostics remain unresolved rather than assigning
an invented owner.

### Adaptive model routing

- Explicit cloud and local choices are preserved.
- Local convergence failures can recommend the configured cloud code model.
- Cloud fallback remains approval-gated unless the caller supplies an explicit
  approval setting.
- Local and cloud routes use the same goal, capsule, permission, checkpoint,
  validation, and trace state.
- Cloud budgets use cloud context and timeout caps without changing workflow
  semantics.

### Durable continuation

Provider-neutral checkpoints now retain:

- provider/model history;
- the latest context capsule;
- attempt and retry evidence;
- the full shared execution trace; and
- existing goals, validated outputs, evidence, approvals, and verification
  state.

Changing provider does not discard completed goals or restart the request.

### Shared execution traces

Local and cloud stages emit the same trace schema with ordered sequence,
timestamp, stage, status, provider, model, and bounded details. Prompt assembly
records capsule identity and input size; validation records retry decisions and
failure ownership.

### DCC recovery

Bridge discovery now makes bounded reconnection attempts and reports attempt
count, recovery status, diagnostics, and stable failure category. Read-only
preflight probes may retry after connection or timeout failures. Mutating bridge
operations are never replayed unless the caller explicitly declares the
operation safe/idempotent.

### Comparison-grade measurement

Benchmark version 1.4 adds:

- `--comparison-grade`, requiring both agents, at least three repetitions, and
  retained workspaces;
- a fresh source workspace and isolated worker process for every attempt;
- `--cold-model`, which explicitly unloads the selected Ollama model before
  each local attempt;
- environment evidence describing process, workspace, and model-cache state;
  and
- stable failure-category aggregates alongside completion, quality, median,
  p95, tokens, throughput, and patch size.

## Repeated Tech Connector versus Codex result

Configuration:

- three repetitions of EventJournal and Maya/Blender/Unreal handoff;
- fresh workspace and process per attempt;
- local model explicitly unloaded before each local attempt;
- Tech Connector local worker `qwen2.5-coder:7b`;
- direct Codex CLI `gpt-6.1-sol`; and
- identical prompts, seed files, allowed paths, and hidden evaluators.

Tech Connector local:

- six of six eligible perfect completions;
- 100.0 mean and median quality;
- 9.73-second median and 12.61-second p95;
- 2,555 mean input tokens and 245 mean output tokens; and
- every hidden assertion passed in every attempt.

Direct Codex:

- five of six full-quality completions;
- all hidden assertions passed in all six attempts;
- one EventJournal run lost ten deterministic quality points for documentation;
- 98.33 mean quality and 100 median quality;
- 66.31-second median and 88.57-second p95; and
- 89,081 mean input tokens and 1,828 mean output tokens.

This cohort establishes a repeatable advantage for the newly compiled local
contracts, not general superiority over Codex across arbitrary coding tasks.
The broader benchmark matrix remains the appropriate next expansion.

Raw report:
`C:\Users\Aaron\AppData\Local\Temp\tc_comparison_grade_2d6300e25e2547fd935f6fb190f703d9\report.json`

## Live verification

- Shared-control focused tests: 24 passed.
- Complete benchmark suite: 1,382 passed in 62.50 seconds.
- Every public-demo readiness lane passed in 25.13 seconds.
- Real local synthesis passed in 4.16 seconds total with 445 ms to first token.
- Maya, Blender, and Unreal bridge discovery passed.
- The canonical seven-stage live Maya → Blender → Unreal execution completed.
- Unreal imported and read back three uniquely named assets with no missing
  registry entries.
- Live pipeline execution took 18.51 seconds; total route, compile, execute, and
  report time was 21.60 seconds.

Public-demo report:
`C:\Users\Aaron\AppData\Local\Temp\tech_connector_demo_readiness_w678qo6_\report.json`

Live execution report:
`C:\Users\Aaron\AppData\Local\Temp\tc_live_reliability_55b6ae4933e74250b9a1e5a7c0ea1a41.json`

## Limits

The local advantage above is concentrated in two fully registered contracts.
Novel edits still depend more heavily on model reasoning, so broader repeated
coverage is still required. Bridge recovery was exercised through connection
discovery and a complete healthy execution; destructive mid-operation replay
is intentionally prohibited and was tested deterministically rather than by
crashing an active DCC during asset import.
