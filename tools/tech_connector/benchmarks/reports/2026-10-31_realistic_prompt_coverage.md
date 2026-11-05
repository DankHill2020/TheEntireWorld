# Realistic prompt coverage — 2026-10-31

Official project-edit flow: **10/15 preview complete**, **14/15 hidden behavior pass**; 13 cases invoked the local model. Median edit time 37.273 s.
Official request-engine function lookup on the real repository: **14/14** grounded checks; median 0.589 s. This path used the index and current source with no LLM calls.
Edit counts use the best observed run for each distinct case; separate reruns show results can vary.

## Edit prompt outcomes

- `dcc_shared_path_policy` (dcc_consolidation): `preview_ok`, hidden 21/21, 19.335 s, local tokens 7351/364.
- `game_engine_operation_contract` (game_engine_integration): `preview_ok`, hidden 26/26, 25.093 s, local tokens 11131/596.
- `holdout_motionbuilder_take_export` (dcc_multi_file_workflow): `symbol_repair_stalled`, hidden 9/15, 42.845 s, local tokens 8420/1460.
- `holdout_painter_export_manifest` (dcc_multi_file_workflow): `preview_ok`, hidden 15/15, 76.778 s, local tokens 50420/3648.
- `dcc_falsey_result` (dcc_correctness): `preview_ok`, hidden 12/12, 0.623 s, local tokens 0/0.
- `image_viewer_lru_cache` (image_viewer_performance): `preview_ok`, hidden 15/15, 13.345 s, local tokens 2986/371.
- `game_engine_command_registry` (game_engine_functionality): `preview_ok`, hidden 15/15, 0.748 s, local tokens 0/0.
- `prompt_priority_job_queue` (prompt_queue_reliability): `preview_ok`, hidden 18/18, 4.806 s, local tokens 1209/170.
- `holdout_dependency_batches` (novel_algorithm): `preview_ok`, hidden 11/11, 33.734 s, local tokens 19560/1443.
- `holdout_json_merge_patch` (data_correctness): `symbol_repair_stalled`, hidden 11/11, 56.374 s, local tokens 17250/1535.
- `holdout_event_journal` (concurrency_and_state): `repair_analysis_failed`, hidden 14/14, 116.441 s, local tokens 44847/4182.
- `holdout_backoff_tracker` (state_machine): `symbol_repair_stalled`, hidden 11/11, 56.351 s, local tokens 11673/1746.
- `holdout_envelope_codec` (multi_file_serialization): `behavioral_proof_deferred`, hidden 13/13, 72.226 s, local tokens 25128/2452.
- `project_cleanup_asset_catalog` (project_cleanup): `preview_ok`, hidden 11/11, 55.506 s, local tokens 22601/2115.
- `debug_optional_export_range` (traceback_debugging): `preview_ok`, hidden 11/11, 37.273 s, local tokens 17974/1647.

## Verified changes

- Exact and descriptive function lookup rechecks current source; 14 real-project prompts passed, including a nonexistent symbol.
- Generated Python proof imports `unittest.mock` when needed. Painter export reached `preview_ok` with 15/15 hidden checks.
- Traceback-driven optional frame-range debug reached `preview_ok` with 11/11 hidden checks. Grounding stays within the named Python file when no host API is requested.
- Project cleanup now removes earlier shadowed definitions when explicitly requested. Its generated proof repairs derive expected active names from literal fixtures and no longer require an unrequested exact error message.

## Remaining failures

- Backoff tracker: best rerun 11/11 hidden checks, but preview stalled on a generic docstring. A later rerun omitted the rejection guard and passed 10/11. Both raw runs are in the JSON report.
- MotionBuilder latest rerun passed 8/15; the selected best run passed 9/15. Selection and plan semantics remain incorrect.
- JSON merge patch, EventJournal, and Envelope codec passed hidden checks but did not complete preview because proof or repair analysis failed.
- Coding cases use isolated workspaces and the official edit workflow. No live DCC host or Unreal editor run is claimed; neither zero failures nor Codex parity is established.

Exact prompts, timing, tokens, and raw attempt paths: `2026-10-31_realistic_prompt_coverage.json`. Function-search answers: `2026-10-31_live_project_function_prompt_sweep.json`.
