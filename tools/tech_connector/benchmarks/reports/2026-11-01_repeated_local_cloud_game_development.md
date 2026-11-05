# Repeated matched coding trials and new game-development cases

Readiness: not established. The local workflow still generates incorrect tests and stalls on novel tasks. No reliable broad speed improvement is claimed.

Three trials per matched case per route: 24 attempts. Local is pinned to qwen2.5-coder:7b; cloud uses authenticated openai:gpt-6.1-sol. Fixtures are disposable synthetic projects, not live engine or DCC operations. Routes ran concurrently; timing includes system and network variability.

## repeatlocal

- debug_optional_export_range: 3/3 complete passes; median 30.61s; range 30.20–30.81s. preview_ok 11/11, preview_ok 11/11, preview_ok 11/11
- debug_pipeline_falsey_step_result: 3/3 complete passes; median 55.56s; range 55.06–57.94s. preview_ok 11/11, preview_ok 11/11, preview_ok 11/11
- holdout_dependency_batches: 2/3 complete passes; median 46.34s; range 45.26–51.10s. preview_ok 11/11, preview_ok 11/11, behavioral_proof_deferred 11/11
- maya_animation_bake_samples: 3/3 complete passes; median 51.59s; range 51.01–54.74s. preview_ok 13/13, preview_ok 13/13, preview_ok 13/13

## repeatcloud

- debug_optional_export_range: 3/3 complete passes; median 40.56s; range 38.99–48.29s. preview_ok 11/11, preview_ok 11/11, preview_ok 11/11
- debug_pipeline_falsey_step_result: 2/3 complete passes; median 33.08s; range 31.97–180.11s. preview_ok 11/11, preview_ok 11/11, timeout 1/11
- holdout_dependency_batches: 3/3 complete passes; median 38.47s; range 30.88–42.98s. preview_ok 11/11, preview_ok 11/11, preview_ok 11/11
- maya_animation_bake_samples: 3/3 complete passes; median 38.88s; range 37.94–72.88s. preview_ok 13/13, preview_ok 13/13, preview_ok 13/13

## gamelocal2

- asset_texture_budget: 0/1 complete passes; median 73.70s; range 73.70–73.70s. symbol_repair_stalled 3/8
- gameplay_save_migration: 0/1 complete passes; median 83.38s; range 83.38–83.38s. symbol_repair_stalled 0/8
- gameplay_spawn_budget: 0/1 complete passes; median 57.61s; range 57.61–57.61s. behavioral_proof_deferred 7/8

## gamecloud2

- asset_texture_budget: 1/1 complete passes; median 39.52s; range 39.52–39.52s. preview_ok 8/8
- gameplay_save_migration: 1/1 complete passes; median 80.37s; range 80.37–80.37s. preview_ok 8/8
- gameplay_spawn_budget: 1/1 complete passes; median 27.03s; range 27.03–27.03s. preview_ok 8/8

## spawnproofverify2

- gameplay_spawn_budget: 0/1 complete passes; median 69.55s; range 69.55–69.55s. behavioral_proof_deferred 7/8

## Changes and limits

Added a deterministic correction for a narrowly identified invalid non-mutation assertion: comparing returned names to input mappings with zip. An explicitly bound non-mutation test now snapshots the input before the call and compares input afterward. Existing output assertions remain. Focused regression tests show acceptance of a pure implementation and rejection of real nested input mutation. This corrects one defect; the repeated four cases did not exercise this exact correction, so their timing changes cannot be attributed to it.

Added strict-integer proof guidance explaining that bool subclasses int. A separate spawn-budget verification is recorded above. The rule is request-derived, not a hidden-test implementation.

Added spawn allocation, mip-budget selection, and save migration cases, each with eight independent checks. Initial fixtures used artificial *args seed signatures; those exploratory runs (gamelocal/gamecloud) are excluded. Corrected fixtures use requested public parameters. One short overlapping local verification was stopped and excluded; corrected local texture timing had brief overlap and is not clean speed evidence.

17 focused regression tests pass. General full-suite cleanliness remains unestablished because of the previously identified unrelated null-byte test file.

Remaining blockers: incorrect generated literal expectations; strict numeric/boolean and falsey-value handling; incomplete proof causing deferred completion; slow cloud fallback after rejected previews. Live cross-package smoke tests remain necessary before a demo-ready claim.
