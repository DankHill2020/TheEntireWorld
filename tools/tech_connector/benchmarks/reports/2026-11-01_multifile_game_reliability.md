# Multi-file game development reliability — 2026-11-01

Both cases run Tech Connector’s production project-edit workflow in disposable projects. Implementations and tests are model-generated. The bounded record compiler is excluded by regression tests. Hidden evaluators are created after generation and never included in prompts.

## Repeated confirmation

- multifile_cloud_verified / game_multifile_damage: 3/3 complete passes; all-attempt median 59.53s, range 50.47–59.65s. Statuses: preview_ok, preview_ok, preview_ok.
  Passing-attempt median: 59.53s.
- multifile_cloud_verified / game_multifile_asset_dependencies: 3/3 complete passes; all-attempt median 69.01s, range 65.13–71.63s. Statuses: preview_ok, preview_ok, preview_ok.
  Passing-attempt median: 69.01s.
- multifile_local_final / game_multifile_damage: 0/3 complete passes; all-attempt median 58.75s, range 5.52–64.95s. Statuses: worker_error, behavioral_proof_deferred, behavioral_proof_deferred.
- multifile_local_final / game_multifile_asset_dependencies: 0/3 complete passes; all-attempt median 76.34s, range 61.28–81.84s. Statuses: symbol_repair_stalled, behavioral_proof_deferred, symbol_repair_stalled.

A complete pass requires preview_ok, route eligibility, all independent hidden checks, and no quality issues. Correct code with failed generated proof is recorded as a workflow failure. No local passing-time comparison is implied when the local route has no complete passes.

The local matrix includes one Ollama runner HTTP 500 after the model-switch diagnostics. That is an availability failure, not a hidden behavioral failure, and remains recorded rather than being counted as a pass.

## Cases and exact prompts

- game_multifile_damage: change combat damage/armor behavior and integrate ordered replay in two modules; 11 independent checks include initial/zero health, validation after death, malformed pairs, generators, nonmutation and actual shared-helper use.
- game_multifile_asset_dependencies: root-reachable ordered depth-first asset publishing and exclusion filtering across two modules; 10 checks include shared prerequisites, missing leaves, unreachable/reachable cycles, generator roots, exclusions that must not hide cycles, and actual helper use.
- Full prompts and seeds: tech_connector/benchmarks/code_agent/multifile_game_cases.py. Every attempt directory also retains the exact tech_request.json, generated source, score.json and logs.

## Verified framework corrections

- Keep separate requirement sentences separate when detecting selective returns; valid replay output no longer triggers a filtering repair.
- Treat module functions as functions, retaining construction requirements only for real class owners.
- Do not derive rejection polarity from generic planner boilerplate. Keep positive clauses observable without inventing exceptions.
- Restrict sorted batch/layer guidance to explicit batch/layer requests; depth-first traversal no longer receives contradictory algorithm instructions.
- Preserve closure-captured state during unused-local validation and cleanup using lexical symbol tables. Shadowed unused locals can still be removed.
- Permit replacement of rejected docstrings, classify presentation failures separately from appended repair context, and wrap negated Boolean guards with AST equality checks.
- Fix Python dotted-import binding validation and bind the verified unittest.mock.call helper when a generated mock fixture omits it.
- Recognize actual generated functions imported under verified aliases as owner execution, without accepting unrelated or shadowed aliases.
- Preserve original rejection authorization through disposable execution and audit validation; valid cycle tests now reach the implementation.
- Ground caller proof prompts in verified project collaborator signatures and exact lookup bindings. Use compact, single-behavior capsules for small multi-file Python tasks.
- Give pure-function test writers API interfaces instead of candidate implementations, and exact original clauses instead of derived planner boilerplate. This preserves independent runtime checks while reducing prompt noise.
- Verify explicitly preserved immutable module constants against original source; changed constants and later writes fail validation. This is source validation, not implementation generation.
- Skip federated symbol lookup when owner findings do not require external API evidence. A real cProfile run previously spent 102.2 of 148.2 seconds inside evidence gathering; this is a measured bottleneck, not a claim that all requests became that much faster.
- Clarify cloud requirements for newly introduced nested-helper docstrings.

- Honor explicit local inference timeouts below thirty seconds. Stalled-stream regression checks cover both requested timeout and a shorter wall-clock ceiling.

## Experiments and limitations

Exploratory batches include failed and aborted runs. The initial cloud batch lacked session-state permissions and is not a coding-quality result. An early asset helper spy assumed only module-level imports; it was corrected to accept valid local imports while still verifying helper invocation. Earlier asset scores are not directly comparable.

Default 7B proof generation produced incorrect arithmetic expectations even when combat code passed all 11 hidden checks. A same-model independent audit did not reliably correct those expectations, so the extra audit is opt-in via an explicitly configured proof model. The 4B and 9B proof-model experiments did not justify changing saved preferences: earlier 4B runs had naming/output-limit failures; the 9B model partly ran on CPU and hit per-call timeouts. A subsequent compact 9B experiment uses one behavior, a 4K context when the prompt fits, and a smaller prefill batch; report it separately until repeated full passes exist. No benchmark-specific implementation compiler or hidden answer was added.

An exact-test-body scaffold is available only behind TECH_CONNECTOR_SINGLE_BODY_PROOFS=1. It supplies the verified function alias and test-method name, but every fixture and assertion still comes from the model. Unit checks prove that wrong expected answers still fail. The live structured-output pilot remained unsuccessful and was stopped; the experiment is not enabled by default. A tiny 9B transport probe timed out in both text and JSON modes, so the evidence does not isolate a JSON-only bug. The experimental model was unloaded and the 7B worker answered READY again.

Remaining real failures: the 7B test writer invents sequential arithmetic or ordering expectations, sometimes omits the required owner call, and sometimes constructs malformed positive fixtures. Asset traversal implementations also still miss reachable/self cycles. Incorrect proof routing then stalls repairs. These two new families are not local-demo-ready.

All completed attempts remain in results.json with original paths. Aborted batches lack completed attempt records and must not be counted as passes. Some exploratory timing batches overlapped. Cloud confirmation preceded final local proof-context refinements; its successful direct agent path does not use those local proof stages.

These are two synthetic project families, not live DCC validation or proof of general parity. Overall demo readiness is not established.

## Validation evidence

- Machine-readable attempts: C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\multifile_game_20261101\results.json
- Latest regression log: C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\multifile_latest_regression.log
- Baseline profile: C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\multifile_profile\profile.txt
- Changed-file git diff --check passed. Broad unittest discovery retains the pre-existing test_kingdom_viewport_editing.py null-byte import error; consult the latest log for the exact test count.

## Prior passing-case preservation

3/3 prior cases passed their one-run local smoke check. These are not repeated timing measurements. The migration case retains its previously documented bounded contract path; it is separate from the two new non-compiled multi-file cases.

- asset_texture_budget: preview_ok, 8/8, 30.44s.
- gameplay_save_migration: preview_ok, 8/8, 38.26s.
- gameplay_spawn_budget: preview_ok, 8/8, 40.87s.

Final broad regression discovery: 371 attempted; 370 passed and the existing null-byte test import failed. This is not a clean full-suite pass.
