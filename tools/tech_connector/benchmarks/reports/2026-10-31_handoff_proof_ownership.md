# Cross-package local prompt follow-up — 2026-10-31

Official code-agent case: `maya_blender_unreal_handoff_manifest`; model: `ollama:qwen2.5-coder:7b`; hidden evaluator: 12 assertions. All three attempts used the same prompt and model. The project repository's existing changes were preserved.

| Attempt | Status | Hidden | Wall | Model calls in log | Proof calls in log |
| --- | --- | ---: | ---: | ---: | ---: |
| `handoff_path_validator` | `symbol_repair_stalled` | 4/12 | 457.08 s | 19 | 15 |
| `handoff_repair_ownership` | `timeout` | 1/12 diagnostic only | 480.10 s | 20 | 13 |
| `handoff_compact_proof` | `timeout` | 1/12 diagnostic only | 480.07 s | 15 | 7 |

The two timeout scores reflect an unchanged workspace, not generated patch quality. The completed `handoff_path_validator` run produced an invalid manifest: it called `.endswith` on `Path` and `.stem` on `str`, among other behavior failures. Its generated proof then sent the error to a test-method repair. The ownership fix subsequently routed the same class of runtime error to the production `handoff_manifest` function, as shown in both later run logs. The compact proof path reduced the first capsule input from 3,954 to 3,157 tokens and cut logged proof calls from 13 to 7 in these single attempts, but neither result completed within 480 seconds. The timing reduction is not enough to claim a faster successful workflow.

Changes installed: preserve `/Game/...` in requirement parsing; allow that literal path in plan validation while rejecting other placeholder ellipses; exclude a pure file-placement clause from runtime proof; require matching exception types before treating a production traceback as a test-fixture error; identify top-level production functions from tracebacks; use a shorter proof prompt for one standard-library-only module function; guide generation to normalize `str | Path` inputs before calling path methods. The last generation-guidance change has not yet received an end-to-end benchmark result.

Targeted behavior tests pass, and the full `tech_connector/benchmarks/tests` suite passed 252/252 after the compact prompt change. The suite prints two expected SQLite error tracebacks from an existing UI test but exits successfully. This case remains below live-demo readiness; no Maya → Blender → Unreal host execution or Codex-level parity is established by these results.

## Later local proof runs

The same hidden 12-assertion case was rerun after the formatter, proof ownership, and source-grounded fixture changes. Output reports are under `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results`.

| Run folder | Status | Hidden | Wall | Logged model calls |
| --- | --- | ---: | ---: | ---: |
| `2026-10-31_handoff_formatter_fix` | `symbol_repair_stalled` | 3/12 | 279.25 s | 16 |
| `2026-10-31_handoff_proof_guard` | `behavioral_proof_deferred` | 3/12 | 161.12 s | 16 |
| `2026-10-31_handoff_derived_proof` | `symbol_repair_stalled` | 3/12 | 310.41 s | 18 |

The formatter let a candidate reach runtime proof. Its generated proof then contradicted the request: examples used `Mesh`/`Material` asset types, non-`/Game` folders, and expected lowercase paths containing `path/to` or `.fbx` where the contract required `folder/stem`. A literal fixture guard now rejects those tests before execution; bounded proof prompts retain the original request. A source-derived repair corrects simple positive FBX fixtures and exact output dictionaries. In the third run, valid proofs exposed actual production errors and kept invalid test repairs separate from production repairs. The 7B model still ended with 3/12 hidden assertions, including missed validation branches, and took longer. The measured quality is insufficient for this local coding case. Do not extrapolate the 161-second deferred run as a successful speed improvement.

The full benchmark test suite passed 276/276 after these changes; `git diff --check` passed. The separate `2026-10-31_live_maya_blender_unreal_bevel.md` records fresh Maya → Blender → Unreal host execution for static mesh lanes. That host proof does not establish reliable prompt-driven code editing, animation, or rig retargeting.

An opt-in `project_edit_manager_model` setting now routes plan, reasoning, and semantic verification stages to a separately chosen model while keeping code generation and focused repair on the selected worker. Its saved default is blank; benchmark CLI exposes `--tech-manager-model` without changing saved preferences. No-network cloud routing tests pass; the full suite passes 281/281. This is an architectural option, not a measured cloud speed or quality gain: `codex login status` says `Not logged in`, Tech Connector reports both Anthropic and OpenAI accounts disconnected, and no Claude CLI is installed, so a cloud manager/worker run could not be executed here.

The official `debug_pipeline_falsey_step_result` case was run with `--tech-manager-model ollama:qwen3.5:4b` and `--tech-model ollama:qwen2.5-coder:7b`. Telemetry confirms the 4B manager handled `function_repair_plan` and 7B handled `function_repair`. Result: 11/11 hidden assertions but noneligible `symbol_repair_stalled`, 103.20 seconds, report `2026-10-31_local_manager_4b_worker_7b`. The same prompt and 7B-only route had three eligible `preview_ok` runs at 97.19, 87.96, and 88.24 seconds in `2026-10-31_local_speed_reliability.md`. On this machine, the local 4B/7B split increased latency and lost completion status in this single comparison. It is not a demonstrated performance improvement.

## Codex manager fallback check

The opt-in cloud manager now routes an unconnected account to the selected local worker for planning and reasoning stages. An authenticated cloud transport error uses the router's explicit local fallback. The manager setting remains blank by default; no persistent cloud selection was saved. Focused tests exercise both disconnected and transport-failure paths, and the full benchmark test suite passed 282/282.

Live disconnected-account probe: `project_edit_manager_model=openai:gpt-6.1-sol`, selected worker `ollama:qwen2.5-coder:7b`, `local_plan` stage. The Codex CLI was not logged in. The stage used `qwen2.5-coder:7b`, returned `READY`, recorded `manager_not_connected`, and completed in 6.5 seconds. A 4B local probe consumed its output budget without a final response, so the fallback is not reliable with every local model/prompt combination. Cloud-manager quality and speed remain unmeasured until account sign-in succeeds; the cross-package hidden case remains 3/12.

The official `debug_pipeline_falsey_step_result` benchmark was also run with the per-run manager flag set to `openai:gpt-6.1-sol` and 7B local worker. It returned `preview_ok`, 11/11 hidden assertions, in 51.58 seconds (report folder `2026-10-31_codex_manager_offline_fallback`). This case took a deterministic plan path and invoked only worker/proof model calls; it did **not** exercise a manager stage, so its score and time are not evidence of Codex-manager or fallback quality. The separate live `local_plan` probe above is the manager fallback evidence.

The chat composer now offers an unchecked **Codex plan once** option. The flag travels through request preparation into the project-edit provider, selects the OpenAI manager only for that request, and resets after Send. The saved manager preference remains blank. A connected-account transport failure now falls back to the selected local worker instead of the generic 4B fallback; stage timing records the actual local model and `manager_transport_failure`. Focused tests cover composer propagation/reset, provider opt-in without settings mutation, disconnected routing, transport fallback, and timing attribution. The full benchmark suite passed 285/285; the changed Python files parsed and `git diff --check` passed (line-ending warnings only). The Codex CLI is still not logged in, so no live cloud-manager result is claimed.
