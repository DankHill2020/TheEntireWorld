# General performance pass — 2026-11-06

## Scope

This pass measured UI-adjacent routing, AI/project-context lookup, and general
runtime/service tests on the current development checkout. Existing in-progress
editor, engine, bridge, and documentation changes were not modified.

## Bottlenecks found and fixed

### Starter project generation

Creating the public third-person starter project spent almost all of its time in
procedural mannequin mesh generation. A profile recorded 48.64 seconds in the
geometry path, including roughly 2.95 million capsule-distance calls. The dense
sampler repeatedly recomputed capsule endpoints, inverse radii, and segment
lengths, and triangle orientation estimated gradients with six additional
distance calls.

The implementation now prepares invariant capsule values once, uses the prepared
values for field and skin-weight sampling, and computes the selected capsule's
analytic gradient for triangle orientation. Mesh resolution, primitive set,
skinning limits, generated asset structure, and public APIs are unchanged.

- Before, full-suite sample: 24.23 seconds for the starter-project test.
- After, fresh-process samples: 4.68–4.89 seconds.
- Improvement: about 80% for this path.

### Exact project symbol lookup

An exact function-name request could build the entire in-memory prefix index on
its first lookup. On the current repository this made an indexed exact lookup
take about 2.08 seconds. Exact identifier requests now use a narrow read-only
database query; natural-language and prefix searches retain the existing hot
cache.

- Before: about 2.08 seconds for the duplicate-index exact-name case.
- After, fresh-process samples: 0.16–0.18 seconds.
- Improvement: about 92% for that indexed exact-name path.
- A deliberately stale-index case still takes about 1.2 seconds because it
  verifies live source. That fallback remains correct and is the next lookup
  optimization candidate.

## UI and AI observations

- Twenty UI-focused tests passed, covering detachable Garden behavior, asset
  navigation, background inventory refresh, and dense-scene viewport profile
  selection. The slowest detach/reattach integration test was 1.90 seconds;
  missing-inventory refresh remained off the UI thread.
- The 250-assertion AI panel's long wall times are dominated by local model
  generation rather than deterministic orchestration. Representative independent
  function repairs took about 47 seconds each at roughly 5 generated tokens per
  second. The backoff class-set repair took about 154 seconds for a larger source
  response. Deterministic planning and validation stages were generally
  milliseconds. This pass improves the context lookup feeding both local and
  cloud routes, but does not claim an inference-speed improvement.
- Cloud and local models continue to share the same routing, context evidence,
  verification, and result handling. Provider-specific acceleration should be
  measured separately from orchestration CPU work.

## Validation

- Focused performance/correctness set: 14 passed.
- UI-focused set: 20 passed.
- Full benchmark-test directory: 1,520 passed in 60.19 seconds.
- Comparable pre-change run: 1,518 passed in 83.07 seconds.
- Suite wall-time improvement: 22.88 seconds, or about 27.5%.
- One pre-existing documentation inventory failure remained in both runs:
  `tc.buoyancy_profile` is registered by uncommitted engine work but is not yet
  listed verbatim in the concurrently edited engine-editor documentation.

The timing samples are local directional measurements, not universal hardware
guarantees. Live Blender/Unreal rendering, network provider latency, and an
interactive monitor frame-time capture were outside this isolated pass.
