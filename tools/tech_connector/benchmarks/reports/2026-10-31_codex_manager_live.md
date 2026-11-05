# Request-scoped Codex manager check — 2026-10-31

Tech Connector's **Codex plan once** composer option is unchecked by default. It selects `openai:gpt-6.1-sol` for project-edit planning/review only for that request, keeps the selected local code worker, and resets after Send. Disconnected accounts and cloud transport failures fall back to the selected local worker; timing records that fallback. No persistent cloud default was saved. The official Codex CLI signed in under Aaron's normal Windows profile and returned `READY` from a live manager stage in 9.3 seconds without fallback.

All code-agent benchmark runs below used disposable workspaces, the same `ollama:qwen2.5-coder:7b` worker, one attempt each, and the official hidden evaluator. Report folders are under `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results`.

| Case and configuration | Status | Hidden | Wall | Manager evidence |
| --- | --- | ---: | ---: | --- |
| Maya animation bake, local only (`2026-10-31_local_only_maya_bake_compare`) | `symbol_repair_stalled` | 11/13 | 83.96 s | None |
| Maya bake, Codex plan before schema fix (`2026-10-31_codex_manager_maya_bake`) | `symbol_repair_stalled` | 11/13 | 105.77 s | One 24.6 s plan; missing required fields, discarded |
| Maya bake, schema in CLI prompt (`2026-10-31_codex_manager_maya_bake_schema_fix`) | `symbol_repair_stalled` | 11/13 | 99.07 s | Valid plan; local worker returned unchanged repair |
| Maya bake, Codex repair escalation (`2026-10-31_codex_manager_maya_bake_escalation`) | `symbol_repair_stalled` | 11/13 | 148.46 s | Changed repair rejected for one line over 100 characters |
| Maya bake, schema + escalation + AST-checked formatting (`2026-10-31_codex_manager_maya_bake_formatter`) | `preview_ok` | **13/13** | **119.91 s** | Codex plan 16.4 s, accepted Codex focused repair 7.0 s |
| Blender selected mesh export, same final manager route (`2026-10-31_codex_manager_blender_export`) | `behavioral_proof_deferred` | 3/12 | 123.95 s | No manager stage called; local proof omitted the mixed-case duplicate test |

The accepted Maya repair fixed the off-grid end-frame and negative-range hidden checks that the local-only run missed. The gain is correctness on this case, with about 36 seconds more wall time than the local-only run. One attempt per configuration cannot establish a stable speed or quality distribution. The Blender failure remains a proof-generation bottleneck: three local retries still did not produce a valid `R9_B01` case-insensitive deduplication proof, and model throughput fell during the repeated calls. These are coding benchmarks, not live Blender/Maya host or Unreal asset results. No Codex-level parity or general demo readiness is claimed.

The production changes in this pass are the request-scoped UI routing, connected/disconnected local fallback with actual-model timing, structured JSON schema sent to the Codex CLI, a bounded Codex repair attempt after local focused repair stalls, and AST-equivalent wrapping of long `if any(...)` generated conditions. Cloud options remain available.

After the formatter change, the full `tech_connector/benchmarks/tests` suite passed 287/287. The eight changed Python files parsed, and `git diff --check` passed with only Windows line-ending warnings. The suite prints expected SQLite error traces from an existing asset-browser test but exits successfully.

## Blender proof eligibility follow-up

The disposable proof guard had treated every deduplication case as `enabled` unless the requirement said “first active spelling.” `collect_selected_meshes` instead has `selected` and `hidden` fields. The guard now derives `selected` from the approved owner/requirement and counts mixed-case duplicates only when both rows are eligible visible meshes. Three focused tests cover the accepted fixture and an ineligible hidden duplicate.

| Local-only run | Status | Hidden | Wall | Observation |
| --- | --- | ---: | ---: | --- |
| `2026-10-31_blender_selected_proof_guard_local`, qwen2.5-coder:7b | `preview_ok` | 8/12 | 97.26 s | Blank, nonbool selected/hidden, and missing-field rejection failed |
| `2026-10-31_blender_selected_proof_guard_local_preserved`, qwen2.5-coder:7b | `preview_ok` | 10/12 | 125.36 s | Blank-name and nonstring-type rejection failed; workspace retained for inspection |
| `2026-10-31_blender_selected_proof_guard_qwen35_9b`, qwen3.5:9b | `timeout` | 1/12 | 240.06 s | Proof generation repeatedly timed out; not a viable speed improvement here |

The preserved 10/12 candidate called `name = obj.get('name')`, never stripped it, and skipped non-MESH types before validating `type` as a string. The generated disposable proof still marked the related requirements covered. The local worker is therefore producing plausible but incomplete validation code, and the proof gate can miss subclauses. Results vary between runs; these are not a quality distribution. The local path remains below the all-hidden-check benchmark threshold. No live DCC host execution was done in these runs.

Automatic approval review rejected rerunning this case with the cloud manager because the benchmark may transmit project-derived code/context to OpenAI and this specific payload/destination had not been approved. That rejection was not bypassed. These three follow-up runs were local only. After the guard change, the full unit suite passed 290/290, including the new regression tests.

### Follow-up diagnostic experiment

The proof compiler also discarded an `assertRaises` for the strict-field clause because the adjacent “reject malformed rows” clause fell in a different proof shard. The checker now accepts that negative fixture when the same approved request explicitly requires malformed-row rejection. A focused regression test covers the sharded case. The local `qwen2.5-coder:7b` rerun (`2026-10-31_blender_schema_full_prompt_local`) then exposed `R6_B01` to the repair loop but still stalled at **9/12 in 125.67 s**. Missing-field, whitespace-only name, and non-string type checks failed in the preserved generated file.

An additional row-validation repair-prompt experiment (`2026-10-31_blender_row_repair_local`) regressed to **7/12 in 134.75 s** and was rolled back. The diagnostic proof change remains; it makes the missing validation observable but does not yet make the local worker solve it. The current Blender path is not demo-ready on this benchmark.
