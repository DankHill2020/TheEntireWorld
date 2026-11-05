# Animation and multi-file reliability: frozen repeat 27

All 18 measured runs passed strict gates: three unchanged synthetic cases, three repetitions per route. Local used Ollama qwen2.5-coder:7b; cloud used authenticated native Codex openai:gpt-6.1-sol. All cohort service hashes and case hashes matched. Solution compilers were disabled. This is the official Tech Connector project-edit workflow with an opt-in benchmark profile, not normal UI default or live DCC validation.

## Results (seconds, repetitions a / b / c)

- Animation: local 77.65 / 78.06 / 78.35; cloud 60.81 / 62.17 / 59.49. All 20 independent behavioral checks passed each time.
- Ability cleanup: local 73.31 / 73.29 / 73.67; cloud 77.30 / 364.34 / 85.49. All 18 checks passed each time.
- Asset bundle: local 96.65 / 97.84 / 97.48; cloud 135.83 / 95.54 / 98.68. All 18 checks passed each time.

Animation local latency improved from the preceding passing 112–119 second cohort to about 78 seconds, approximately 31 percent. This is a sequential cohort comparison, not randomized timing evidence. Route processes overlapped, so hardware/network variation remains possible.

## Repairs verified

Empty-input scalar validation now comes from explicit prompt requirements even when generated annotations are weak. Fixture generation requires an actual empty-input rejection witness. References preserve explicitly requested return shapes and documented named-helper containers unless conversion is requested. Initial drafts must invoke mandatory project helpers, including aliases. Joint owner drafting receives verified helper signatures and shared scalar rejection requirements. Repair targeting selects the failing caller instead of unrelated helper owners. User-named standard-library imports are restored only when unbound and allowlisted.

The frozen cases, prompts and hidden graders were not relaxed or rescored. Previous cohorts had real failures: repeat24 local 3/9 and cloud 8/9; repeat25 local 6/9 and cloud 9/9. Repeat27 local 9/9 and cloud 9/9 is the new evidence, not a claim that earlier failures passed.

## Cloud timeout follow-up (after frozen cohort)

The 364.34-second cleanup encountered a 120-second native timeout with no executable proof methods, followed by a full fallback. New opt-in TECH_CONNECTOR_NATIVE_SOURCE_TIMEOUT_RECOVERY=1 can retain modified, parseable, scoped source only after static validation, freeze it into a separate workspace, request only missing tests, execute those tests and retain final gates. The command workspace is rebased to the frozen copy. Default behavior remains strict. Unsafe, incomplete or unapproved snapshots are rejected.

Four focused controls include actual proof execution and an old-workspace writer attempting to mutate the source; frozen output remains unchanged. Full benchmark regression suite: 1329 passed in 55.13 seconds. Recovery latency improvement is not yet established by an actual timeout benchmark. Revision27 timings precede this follow-up change.

## Release limits

This bounded cohort is green; the application is not declared demo-ready. Optimized flags remain opt-in, broader prompt coverage is finite, cloud tail latency remains a concern, and no live Maya, Blender or Unreal operation was exercised in this cohort. No claim of Codex parity or general zero failure rate is supported. Raw reports, actual provider readbacks, per-run checks, source hashes and report paths are linked in the companion JSON.

Post-change real cloud cleanup smoke: strict pass, 18/18 checks, 83.86 seconds, actual cloud route verified, recovery flag enabled. This healthy completion does not measure a natural timeout recovery.
