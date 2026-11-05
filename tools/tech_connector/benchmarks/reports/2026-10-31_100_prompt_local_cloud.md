# 100 prompt attempts: local and cloud

Readiness: failed. These are synthetic coding projects using Tech Connector’s production edit workflow, not live Maya, Blender, or Unreal execution.

22 distinct cases with repetitions and six additional DCC attempts per route. 50 local and 50 cloud attempts were scored. Two local Windows-path runner failures were repeated from a shorter output directory; both resulting scores are included. No hidden tests were supplied to the models.

## local

Full workflow and hidden-check passes: 21/50.
All hidden behavior checks passed (including incomplete workflows): 36/50.
Median all attempts: 67.70s; p95: 180.05s.
Median successful attempts: 33.91s.

## cloud

Full workflow and hidden-check passes: 33/50.
All hidden behavior checks passed (including incomplete workflows): 33/50.
Median all attempts: 88.86s; p95: 180.09s.
Median successful attempts: 80.78s.

Timings include concurrently running cloud/local workloads. Success-only medians use different case mixes and do not establish a matched speed advantage.

## Changes and reruns

Cloud preview now permits focused temporary unittest files in staging, executes them, and excludes them from the project patch. This resolves a conflict between forbidding extra files and requiring automated proof. Exact rejection details are retained.
Planning now avoids demanding a new method from an unrequested existing passive dataclass. The engine operation case still fails later ownership validation; the planning problem is not fully fixed.
Local repair instructions emphasize required-record validation before filtering, string normalization, and requested exception types. The Blender rerun did not improve; no reliability gain is claimed.

14 focused regression checks passed. Full test discovery encountered a pre-existing untracked test_kingdom_viewport_editing.py containing null bytes; a clean full-suite result is not claimed.

- cloudfix1: dcc_shared_path_policy — preview_ok, 21/21, 207.54s.
- cloudfix1: game_engine_operation_contract — plan_correction_required, 0/26, 83.25s.
- cloudfix1: maya_blender_unreal_handoff_manifest — timeout, 1/12, 240.06s.
- cloudfix1: project_cleanup_action_registry — method_contract_incomplete, 4/10, 25.71s.
- cloudproof: dcc_shared_path_policy — preview_ok, 20/21, 119.40s.
- cloudproof: holdout_envelope_codec — method_contract_incomplete, 8/13, 19.84s.
- cloudproof: holdout_event_journal — timeout, 0/14, 180.06s.
- cloudproof: holdout_json_merge_patch — timeout, 0/11, 180.04s.
- cloudproof: project_cleanup_action_registry — method_contract_incomplete, 4/10, 14.49s.
- planfix: game_engine_operation_contract — plan_correction_required, 0/26, 41.03s.
- localfix2: blender_selected_mesh_export_plan — symbol_repair_stalled, 9/12, 126.27s.
- localfix2: holdout_motionbuilder_take_export — timeout, 2/15, 180.04s.
- localfix2: unreal_fbx_import_plan — behavioral_proof_deferred, 3/13, 59.56s.

Not all failed cases have been fixed or individually rerun. Remaining blockers include generated-proof correctness, incomplete metadata/registry ownership contracts, strict malformed-input handling, and multi-file timeout recovery. No Codex parity or demo-readiness claim is supported.
