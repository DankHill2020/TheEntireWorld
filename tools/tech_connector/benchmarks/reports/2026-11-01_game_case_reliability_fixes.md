# Game development case reliability confirmation — 2026-11-01

Production project-edit workflow; disposable synthetic projects; independent hidden evaluator (8 checks per case). Three repetitions per case per route: 9/9 local and 9/9 cloud previews passed, each with 8/8 hidden checks.

## Confirmed timings

- local / gameplay_spawn_budget: 3/3 passes; median 49.27s, range 46.53–49.89s.
- local / asset_texture_budget: 3/3 passes; median 40.53s, range 40.43–40.73s.
- local / gameplay_save_migration: 3/3 passes; median 46.91s, range 46.42–51.99s.
- cloud / gameplay_spawn_budget: 3/3 passes; median 39.49s, range 32.97–47.02s.
- cloud / asset_texture_budget: 3/3 passes; median 41.62s, range 41.08–51.05s.
- cloud / gameplay_save_migration: 3/3 passes; median 37.14s, range 36.80–38.43s.

## What changed

- Preserve the requested ValueError contract when rejecting bool values as integers; cover mapping fields and collection elements.
- Correct impossible literal budget expectations from the explicit request and fixture, without consulting candidate behavior or hidden answers. Preserve and strengthen input nonmutation assertions.
- Accept schema constraints with explicit malformed-input rejection without authorizing invented exceptions for positive requirements.
- Format negated aggregate guards without changing their AST, preventing repeated formatting repair cycles.
- Repair missing cloud annotations/docstrings deterministically and revalidate rather than regenerate the implementation.
- Route failures on demonstrably valid literal records to production repair instead of rewriting the fixture. Skip redundant local diagnosis when deterministic schema counterexamples already identify the owner.
- Compile fully recognized versioned-record normalization contracts to a bounded implementation. Unknown clauses decline and use the agent path. This is a supported deterministic capability, not evidence of improved general LLM reasoning. The local migration confirmations use this capability plus local proof generation.

## Baseline and scope

Clean named-parameter baseline: gamelocal2 had spawn 7/8 in 57.61s, texture 3/8 in 73.70s, and migration 0/8 in 83.38s. These are single failed attempts, not statistically matched passing timing measurements. Earlier *args fixture runs are excluded. Cloud baseline gamecloud2 passed once per case in 27.03s, 39.52s, and 80.37s; repeated cloud results show variability, not a universal speedup.

Confirmations were frozen after each case fix, rather than one monolithic frozen 18-run batch. Local and cloud batches overlapped, so hardware contention may affect timings. The cloud route includes an agent turn and tool execution; it is not one inference. Experimental structured/data proofs remain disabled by default. The 4B model pilot did not improve results and did not change model preferences.

Only these three synthetic case families are established here. Three repetitions cannot establish a zero general failure rate, Codex parity, live DCC interoperability, or overall demo readiness. Exploratory failures remain in their original batch folders.

## Regression checks

Final unittest discovery: 342 tests attempted; 341 passed, one existing test module failed to import because test_kingdom_viewport_editing.py contains null bytes. Asset database warnings were also emitted. The full suite is therefore not clean. Focused changed-file git diff --check passed; the repository-wide check has unrelated existing whitespace findings.

## Evidence

- Per-attempt statuses, scores and exact timing paths: C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\gamefix_confirmed_20261101\results.json
- Regression log: C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\gamefix_final_regression.log
- Prompts and independent hidden evaluator: tech_connector/benchmarks/code_agent/game_dev_cases.py; exact submitted requests are retained alongside each attempt in tech_request.json.
- Local budget confirmation batches: game_verified_local. Local migration: record_compiler_verified_local. Cloud: game_verified_cloud.
- Full attempt logs, generated code, requests and nested timing events remain in those folders. Nested timers overlap and must not be summed as independent phases.
