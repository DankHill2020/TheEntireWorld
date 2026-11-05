# Local prompt speed and reliability follow-up — 2026-10-31

Model: `ollama:qwen2.5-coder:7b`; Python 3.9.7; official Tech Connector code-agent workflow, with hidden evaluation and preserved attempt workspaces. No cloud routing was changed.

## Verified improvement

- `debug_pipeline_falsey_step_result`: three consecutive complete `preview_ok` runs, each 11/11 hidden assertions and no out-of-scope file changes. Wall times: 97.19, 87.96, 88.24 seconds; median 88.24 seconds. Reports: `2026-10-31_pipeline_duplicate_proof_rerun`, `2026-10-31_pipeline_repeat_b`, `2026-10-31_pipeline_repeat_c` in the writable benchmark results directory.
- Earlier same-case run before proof fixes: `repair_analysis_failed`, 11/11 hidden assertions, 243.46 seconds, 47 timed model/validation stages. The three complete runs used 16–17 timed stages. This is a matched prompt/model comparison across code revisions, not a controlled estimate of model variance or general coding success.
- Explicit fresh-result, rejection, and duplicate-key requirements now produce coherent disposable proof fixtures. The checker retains valid sibling tests and avoids spending many model calls repairing false failures. Adjacent `value is not None` / `Reject None` clauses retain their argument association. Named normalization gets its own requirement. Focused repair guidance preserves copy-on-write, normalization, and falsey values together.
- Grouped disposable proof execution: 16 modules, median 0.0818 seconds grouped versus 1.0539 seconds as separate processes in three isolated rounds (12.89× process speedup). End-to-end model calls remain the main cost.
- Repeated official function lookup: 72/72 verified answers across three rounds, zero model calls; warm median 0.5184 seconds and warm p95 0.6852 seconds.

## Remaining bottlenecks

- The cross-package `maya_blender_unreal_handoff_manifest` case has not passed. Its earlier local run scored 9/12 hidden assertions and stalled after 261.13 seconds. A follow-up run encountered `socket.timeout` while generating proof after 219.88 seconds and ended `worker_error`; the resulting 1/12 score is not a valid comparison of patch quality. Python 3.9 does not classify `socket.timeout` under built-in `TimeoutError`, so the workflow now catches it as a recoverable stage failure. A socket-timeout regression test passes.
- After that fix, the same handoff case ended `symbol_repair_stalled`, 9/12 hidden assertions, in 402.08 seconds. The code attempted `.stem` on a string FBX path. Proof compilation used 13 shard calls and 7 singleton calls, 249.9 seconds of model time; two focused validation phases consumed 320.8 seconds including nested proof generation. Larger cross-package proof generation remains the dominant latency bottleneck and sometimes slowed to about 14 tokens/second. A complete Maya → Blender → Unreal prompt workflow remains unverified.
- Focused repair now calls out the demonstrated string-to-`pathlib.Path` conversion when a traceback shows `.stem`, `.suffix`, `.name`, or `.parent` on a string. This latest guidance compiled but has not yet been verified by another full handoff run.
- These results do not establish Codex-level parity, zero failure rate, or demo readiness across all DCCs.

## Verification

- Focused local workflow regression suite after all changes: 51/51 tests passed (9.90 seconds), including socket-timeout recovery.
- `git diff --check` passed for the changed workflow files. Existing dirty repository changes were preserved.
