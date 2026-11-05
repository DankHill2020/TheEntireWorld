# 2D animation blend spaces — 2026-11-02

Implemented deterministic triangulated, barycentric 2D sampling through the existing evaluate_blend_space service, editor Python API and Blend Space editor. Replaces approximate nearest-three inverse-distance weighting. Interior weights reproduce the query position; outside the convex hull the query projects to the closest boundary edge. Collinear/two-point layouts interpolate along segments; single points clamp. Duplicate positions share influence and repeated clip keys aggregate. Sample ordering does not change geometry. Nonfinite inputs are rejected.

Added an interactive Qt plot with authored positions, live weight labels and draggable query. Inputs update together with signals blocked, avoiding intermediate evaluations. Labels stay inside the plot. Existing tables and persisted preview values remain in use. No scientific dependency added. Topology is cached for 128 layouts.

Verification: 13 focused tests passed, including 300 seeded randomized interior queries, aim-grid continuity, boundaries, duplicate samples, collinear layouts, cache reuse and an actual Qt mouse click updating editor preview inputs. Qt ran offscreen without stealing desktop focus. Inspected artifacts/blend_space_editor.png; the offscreen screenshot host needed an application font for readable labels. That registration was removed from the regression test after it changed an unrelated sequence-layout test; screenshots and test isolation are treated separately.

Timing (100 samples, 3,000 cached queries): cold triangulation 17.449 ms; median evaluation 0.281 ms; p95 0.374 ms. This is a host-side sampling microbenchmark, not complete animation/render frame time.

Limits: Native player skeletal pose playback is not connected to this evaluator in this pass. This does not add sync-marker pose blending, animation layers or transition interruption. No whole-engine parity claim. Native player integration and visual animation validation remain necessary.

Raw logs and timing evidence: C:/Users/Aaron/Documents/ChatGPT/TechConnect/blend_space_20261102/. New tests are in benchmarks/tests/test_blend_space_2d.py. Existing edits were preserved.

Validation history: initial 520-test suite passed in 37.046s before adding the Qt mouse check. The first 521-test run exposed a font-registration side effect in the new test; it is retained in full_final.log. Production animation behavior was not changed to satisfy that layout test. Full-suite temporary-database cleanup tracebacks and expected failure-path diagnostics remain a known separate issue.

Final verification after removing test font registration: 521/521 tests passed in 38.581s, exit 0 (full_verified.log).
