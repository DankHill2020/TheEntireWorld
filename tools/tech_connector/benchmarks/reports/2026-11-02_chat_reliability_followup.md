# Local chat reliability follow-up — 2026-11-02

## Verified changes

- Apply informal-constraint instructions at enforcement, the actual model boundary. This alone did not establish a reliable completion improvement.
- Preserve authoritative owner clauses verbatim during compaction, even beyond the soft diagnostic budget. Literal case and spacing remain distinct; full objectives are no longer cut at 600 characters.
- Documentation repair can use behavioral source evidence with existing docstrings removed from a separate syntax tree. Executable code and default evidence behavior remain unchanged.
- Align the Ollama socket timeout with the existing initial-token grace, still capped by the caller deadline. Run potentially blocking response cleanup outside the requesting thread.

## Validation

- 612 automated checks passed in 45.208 seconds. Eight focused new checks cover rejected documentation evidence, lossless owner clauses, and stream deadlines.
- The full suite includes other existing/workspace tests; this report does not attribute their creation to this change. Asset-browser teardown traces were logged while the suite still reported OK.

## Retained experiments and failures

- actual_worker_guidance: 0/2 completed; 1/2 passed all hidden checks; median of every attempt 12.25s.
- doc_evidence_fixed: 0/2 completed; 2/2 passed all hidden checks; median of every attempt 38.70s.
- lossless_7b: 0/2 completed; 0/2 passed all hidden checks; median of every attempt 39.43s.
- lossless_9b: 0/2 completed; 0/2 passed all hidden checks; median of every attempt 104.62s.
- resident_9b: 0/2 completed; 0/2 passed all hidden checks; median of every attempt 84.36s.
- timeout_fixed_9b: 0/2 completed; 0/2 passed all hidden checks; median of every attempt 152.57s.
- cloud_regression: 2/2 completed; 2/2 passed all hidden checks; median of every attempt 44.83s.

## Interpretation

The 31K-character intermediate repair prompt was already compacted before inference; it was not established as the direct runtime bottleneck. Actual model-bound inputs and failures are recorded per stage. Earlier guidance in the upstream builder was overwritten by enforcement, so this iteration tests instructions at the actual worker boundary.

The 9B model remained partially CPU-offloaded at both 8K and 6K contexts. The 6K experiment is not proof of full GPU residency or better quality. Its automatic context reduction was withdrawn after the failed trials. No larger local model was made the default. An empty timeout result is not a model-quality measurement; those attempts remain workflow failures. At the recorded hardware snapshot, the RTX 3060 Ti had 7,853/8,192 MiB allocated and the 9B runner reported 12% CPU / 88% GPU. These are observations, not proof that VRAM alone caused the stalls.

These changes do not establish local demo readiness. Generated proof/oracle errors and rough-prompt semantic reliability remain open. Saved provider preferences and cloud options remain intact. Raw stage timing, errors, and failed attempts are in the companion JSON.
