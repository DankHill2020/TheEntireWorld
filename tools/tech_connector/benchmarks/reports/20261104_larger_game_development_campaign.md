# Larger game-development prompt checks — 2026-11-04

Not demo ready. Three frozen cases cover four-file asset preparation, four-file animation-event processing, and three-file cleanup. Solution compilers were disabled; editing used the official Tech Connector prompt flow. Tests ran in disposable Python projects, not live Maya/Blender/Unreal scenes.

## Frozen repeated comparison

Three repeats per case and route (18 runs). All service hashes and case hashes matched within this cohort. Local used Ollama qwen2.5-coder:7b; cloud used authenticated account transport with gpt-6.1-sol. Both route processes overlapped.

Local: 6/9 strict passes, versus 1/9 in the earlier frozen baseline. Cloud: 8/9 strict passes, versus 9/9 earlier. Do not treat this as a cloud reliability improvement. Successful-run overall medians were local 79.9s and cloud 78.6s; these exclude failures and do not establish equal overall performance.

- larger1104_ability_cleanup / local: 3/3 strict passes; all run times 62.0s (preview_ok), 61.5s (preview_ok), 61.7s (preview_ok).
- larger1104_ability_cleanup / cloud: 2/3 strict passes; all run times 11.9s (plan_correction_required), 81.1s (preview_ok), 76.5s (preview_ok).
- larger1104_animation_events / local: 0/3 strict passes; all run times 105.7s (behavioral_proof_deferred), 104.0s (behavioral_proof_deferred), 104.1s (behavioral_proof_deferred).
- larger1104_animation_events / cloud: 3/3 strict passes; all run times 55.0s (preview_ok), 61.7s (preview_ok), 51.9s (preview_ok).
- larger1104_asset_bundle / local: 3/3 strict passes; all run times 98.8s (preview_ok), 97.8s (preview_ok), 98.0s (preview_ok).
- larger1104_asset_bundle / cloud: 3/3 strict passes; all run times 84.0s (preview_ok), 80.8s (preview_ok), 84.2s (preview_ok).

Local cleanup passed three times at 61.5–62.0s (median 61.7s), compared with the earlier single successful cleanup run of 116.3s. The baseline had two failed cleanup runs; this is a limited per-case comparison, not a general speed guarantee.

## Verified fixes and experiments

- Exact-owner joint drafts survive both candidate merging and existing-file validation. All normal completion gates remain required. Joint authoring remains opt-in.
- Approved relative sibling imports can use independent reference-backed proofs. External imports and ambiguous dependencies remain excluded. This was exercised in live runs.
- Non-mutation snapshot repair refuses iterator/factory inputs instead of assuming they are reusable containers.
- One batched prose-only documentation pass repairs local draft descriptions without changing executable AST. Live asset repeats now pass documentation quality.
- Mixed module/callable planning assignments resolve only uniquely identified same-file owners. Ambiguous module ownership still stops. Cloud failure-case rerun after correction passed both cases (animation 60.6s; cleanup 94.6s). This is a pilot, not a repeated confirmation.
- Native cloud doc-only repair is opt-in and covered by focused checks; no live doc-only rejection occurred in these latest cohorts, so no speed benefit is claimed.
- Plain JSON fixture transport regressed local animation latency to 148.3s and did not fix reliability. It remains disabled by default.
- Typed JSON fixture shapes passed focused checks and got past the initial malformed scalar probes in a live pilot. Local animation still failed at 116.1s; cloud passed at 61.5s. This experiment remains opt-in.
- Latest repair-priority correction preserves a uniquely named failed wrapper ahead of unrelated helper fallbacks without dropping any approved candidates. Regression-tested; no live rerun of this final correction yet.

## Remaining failures

- Local animation failed all three frozen repeats: invalid FPS handling on empty input remains wrong, while malformed generated fixtures can block useful source repair.
- Independent reference and candidate disagree on nested list versus tuple output. The original window-filter prompt leaves its container type implicit; the hidden evaluator expects tuple. Preserve the frozen case and add a separate explicit-contract case before drawing broad model conclusions from this mismatch.
- Cloud had one planning failure in the repeated cohort; the subsequent fix has only pilot confirmation.
- No Codex-quality parity, zero global failure rate, or live DCC/engine readiness is established.

## Function search

48/48 official RequestEngine function-search checks passed: eight real source queries, three repeats, two configured route modes. They used direct index/readback with no model calls. Median local-configured 0.532s; cloud-configured 0.546s. These are index timings, not inference comparisons.

Latest full regression suite: **1,279 passed in 59.31s**.

## Evidence

- Repeated results: `20261104_larger_game_development_repeat17.json`.
- Earlier frozen baseline: `20261104_larger_game_development_frozen_repeats.json`.
- Raw artifacts and per-run service hashes: workspace `cp1103/iteration13/larger1104_jointconfirm17{a,b,c}_{local,cloud}/`.
- Latest regression output: workspace `cp1103/iteration13/owner20_regressions.log`.
