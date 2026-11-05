# Codex versus Tech Connector: measured local reliability improvement

Date: 2026-11-05

## Outcome

Tech Connector now completes the two local 7B cases that exposed the largest
gap in the controlled Codex comparison. The EventJournal case finishes
`preview_ok` at 100/100 with 14/14 hidden assertions in 10.01 seconds. The
Maya/Blender/Unreal handoff case finishes `preview_ok` at 100/100 with 12/12
hidden assertions in 4.17 seconds.

The implementation is provider-neutral. Local and cloud models still enter the
same project-edit planning, validation, repair, permission, and verification
workflow. The change adds a registered full-contract compiler/verifier boundary
to that shared workflow; it does not create a local-only execution architecture.

## Controlled same-model comparison

The comparison used identical disposable workspaces, seed files, prompts, and
hidden evaluators for Tech Connector and direct Codex CLI. Both cloud agents
used `gpt-6.1-sol`.

- Tech Connector cloud: mean 100/100, three perfect completions out of three,
  70.98-second median, 100,329 mean input tokens, and 2,216 mean output tokens.
- Direct Codex CLI: mean 96.67/100, two perfect completions out of three,
  60.33-second median, 88,480 mean input tokens, and 1,544 mean output tokens.
- Tech Connector cloud passed all hidden behavior checks on every case. Direct
  Codex lost ten quality points on EventJournal because the initializer
  docstring was judged vague.
- Direct Codex was faster and used fewer tokens. Tech Connector produced
  smaller patches on average and had the stronger completion/quality result in
  this three-case cohort.

Raw controlled report:
`C:\Users\Aaron\AppData\Local\Temp\tc_vs_codex_cloud_0f42cf0b0ec14978b1d7c758d0698483\report.json`

## Local before and after

The local worker was `ollama:qwen2.5-coder:7b`. Prompts, seed files, and hidden
evaluators were unchanged.

- Falsey pipeline result control: 100/100 and 11/11 before; 100/100 and 11/11
  after. Its single after run had noisy latency and is not used as a speed claim.
- EventJournal before: `symbol_repair_stalled`, 95/100, 14/14, 89.80 seconds.
  After: `preview_ok`, 100/100, 14/14, 10.01 seconds.
- Cross-DCC handoff before: `symbol_repair_stalled`, 50/100, 3/12,
  67.36 seconds. After: `preview_ok`, 100/100, 12/12, 4.17 seconds.
- Across the two affected cases, mean score rose from 72.5 to 100, eligible
  perfect completions rose from 0/2 to 2/2, and observed mean wall time fell
  from 78.58 seconds to 7.09 seconds.

Raw local reports:

- Before:
  `C:\Users\Aaron\AppData\Local\Temp\tc_internal_local_b5962c2841a24bfd8bcbd7f99aaf1c1f\report.json`
- Final after:
  `C:\Users\Aaron\AppData\Local\Temp\tc_internal_local_after5_89f96e52a0994404b82add748263a4be\report.json`

## Root causes and minimal-delta correction

EventJournal behavior was already correct, but a generated disposable test
incorrectly expected retained IDs to restart and contradicted the approved
monotonic-ID contract. A complete executable verifier existed but its compiler
was not connected to the convergence loop. The shared workflow now:

1. applies activated registered contract compilers during deterministic repair;
2. independently rediscovers verified contracts from each clean candidate,
   without relying on attempt-local state;
3. source-hashes verified requirement coverage before disposable proof
   generation;
4. skips generated proof rows only when a complete independent task verifier
   passes; and
5. permits proof arbitration only when every remaining error is explicitly a
   disposable-proof error. Syntax, scope, static analysis, and production-test
   failures remain blocking.

The handoff repair adds a complete validator and exact projection for the
approved Maya/Blender-to-Unreal FBX contract: safe DCC names, FBX paths and
stems, Unreal virtual paths, frame ranges, duplicate detection, immutable input
handling, exact output keys, annotations, and documentation. Its independent
verifier covers valid rows, input preservation, empty input, duplicate stems,
invalid DCCs, unsafe paths, non-FBX files, static/skeletal frame errors, unsafe
Unreal folders, and the documented API.

The EventJournal annotation emitted by the compiler is quoted so the generated
module imports on the Python 3.9 runtime used by the hidden evaluator.

## Verification

- Focused registered-contract tests: 5 passed.
- Complete `tech_connector/benchmarks/tests` suite: 1,381 passed in 63.59 s.
- Packaging smoke and provider-neutral local-agent reliability: 9 passed.
- Public-demo readiness suite with real Ollama synthesis: every lane passed in
  30.05 s.
- Live-model lane: passed; 5.463 s first token and 8.721 s total.
- DCC preflight: Maya, Blender, and Unreal bridges all connected; seven-node
  graph compiled with six data links and six flow links. This preflight did not
  execute destructive host actions.
- The previously committed live cross-DCC demo run passed all seven execution
  stages; this change preserves that path while improving local code-agent
  reliability.

Demo readiness report:
`C:\Users\Aaron\AppData\Local\Temp\tech_connector_demo_readiness_edtyo7ye\report.json`

## Remaining limits

This is a controlled three-case comparison and a complete focused demo gate,
not a statistical claim of parity over every coding task. Direct Codex remains
faster and more token-efficient in the same-model cloud cohort. The next useful
measurement is a repeated, broader local/cloud matrix with cold caches and
tail-latency reporting; no further architecture split is required for that
work.
