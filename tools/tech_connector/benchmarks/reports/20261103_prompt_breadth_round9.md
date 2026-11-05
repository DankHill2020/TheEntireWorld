# Prompt breadth and edge cases — 2026-11-03

18 distinct tasks, 258 fixed independent checks, plus 118 supplemental edge probes across six new tasks. Local is not demo-ready.

New coverage: exact signed frame conversion; ordered asset-slot remapping; transactional inventory; Windows export names; callable execution and exception causes; stable looping timeline events.

Other coverage: project cleanup, function edits, caches, queues, optional export ranges, Blender export planning, Maya bake samples, Unreal import planning, multi-file handoff, Painter textures, MotionBuilder takes and asset dependency cycles.

Fixes: numeric type-domain planning; requested callable declarations overriding stale stubs; callable-valued inputs routed to executable proofs; AST-checked cloud presentation repair with final proof rerun. Product defaults remain unchanged.

## Separate experimental cohorts

- breadth_round9_cloud: 11/12 strict completions. See JSON for every time, error and supplemental audit.
- breadth_round9_local: 4/12 strict completions. See JSON for every time, error and supplemental audit.
- declaration_fix_round9_cloud: 6/7 strict completions. See JSON for every time, error and supplemental audit.
- declaration_fix_round9_local: 0/7 strict completions. See JSON for every time, error and supplemental audit.
- edge_ablation_round9_cloud: 2/4 strict completions. See JSON for every time, error and supplemental audit.
- edge_ablation_round9_local: 0/9 strict completions. See JSON for every time, error and supplemental audit.
- edge_v2_round9_cloud: 8/9 strict completions. See JSON for every time, error and supplemental audit.
- edge_v2_round9_local: 0/9 strict completions. See JSON for every time, error and supplemental audit.
- new_edges_round9_local: 0/6 strict completions. See JSON for every time, error and supplemental audit.
- nineb_verified_round9_local: 0/7 strict completions. See JSON for every time, error and supplemental audit.
- presentation_check_round9_cloud: 2/3 strict completions. See JSON for every time, error and supplemental audit.
- verified_fixes_round9_cloud: 6/7 strict completions. See JSON for every time, error and supplemental audit.
- verified_fixes_round9_local: 0/7 strict completions. See JSON for every time, error and supplemental audit.

## Interpretation

The compiler-enabled 12-task baseline passed 4/12 local and 11/12 cloud; two local successes used whole-solution synthesis. Compiler-disabled tests expose a much larger local generalization gap.

The seven-case verified-fixes cohort passed 0/7 local and 6/7 cloud. Cloud timeline took 127.82s and handoff 121.96s, but a later three-case check regressed: timeline 253.89s and handoff failed after 270.41s. These are intermittent failures, not a solved speed claim.

The 9B comparison is reported separately; a larger local model is not assumed better. Model time limits differ by cohort and all evidence is retained. No parity or zero-failure claim is supported.

Supplemental audits of the verified-fixes cohort: cloud implementations passed 118/118 probes; local implementations passed 53/118. Local failures include exact signed rounding, original-slot versus deduplicated-slot indices, generator callbacks and original exception causes, read-only/general mappings, intermediate overdrafts, reserved device stems, and circular timeline windows. These are implementation probes, not successful workflow completion counts.

All checks use disposable project files through the official Tech Connector code-agent route. These results do not validate live Blender/Maya/Unreal exports or ordinary UI defaults. Supplemental audits never rescore original attempts.

Machine-readable evidence: 20261103_prompt_breadth_round9.json. Raw requests, generated files, graders and timings remain at the absolute evidence paths in that file.

Final regression suite: 838 tests passed in 51.521 seconds.
