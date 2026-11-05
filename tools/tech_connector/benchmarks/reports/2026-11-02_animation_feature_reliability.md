# Animation feature reliability pass — 2026-11-02

Changes verified:
- 1D blend spaces interpolate between bracketing samples, clamp outside their range and aggregate repeated clip references. Sparse 0/1/10 samples queried at 5 now blend 1 and 10 instead of selecting two samples on one side.
- Animation controller evaluation returns consumed triggers only when a transition commits. The editor debugger clears those preview inputs without recursively evaluating; controller assets remain unmodified.
- Debugger time no longer wraps before exit times greater than one cycle can be reached. This remains a symbolic editor preview, not sampled skeletal playback.
- Unity controller conversion preserves ordinary source states; the prior conditional expression discarded them unless any_state was true.
- Host motion selector accepts elapsed_seconds for FPS-based continuity, including loop wrap and zero-time hold; omitted input preserves legacy one-frame prediction. Invalid nonfinite velocity/time and negative time are rejected.
- Public scripting-runtime ground IK accepts is_grounded=False and exactly bypasses at zero weight. Both clear cached anchors and pelvis offset so landing replants at the new location. Disabled IK skips collision queries and preserves authored knee/foot positions. The public solve_grounded_animation API already forwards these options.

Verification: 11 focused checks passed (0.013s); full benchmark discovery 508/508 passed (38.195s), exit 0. Focused whitespace check passed. Qt checks ran offscreen without desktop focus. New tests live in benchmarks/tests/test_animation_runtime_behaviors.py.

Limits: 2D blend-space interpolation and state-transition interruption blending are unchanged. Host motion matching is not the native player's selector. The C++ measured-sole terrain IK is unchanged; no native GPU/player visual run was made in this pass. No Unreal/Unity quality parity claim. Full-suite logs retain known temporary-database timer cleanup tracebacks and expected model failure-path diagnostics despite passing assertions.

Raw evidence: C:/Users/Aaron/Documents/ChatGPT/TechConnect/animation_features_20261102/focused.log and full.log. Existing repository changes preserved.
