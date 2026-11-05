# Operation grounding and GitHub UX — 2026-11-05

Fixed four reproduced failures in official planning/ingest paths: unknown unquoted named operations silently ignored; fabricated index symbols accepted as candidates; requested GitHub refs discarded; explicit repository URLs routed into search instead of ingest.

External candidates now require a unique declaration in current repository source. Signatures refresh from AST without importing downloaded code. Candidate results explicitly distinguish static verification from untested import/execution. Unknown explicitly requested functions block pipeline readiness; existing fully qualified Maya/Blender functions still resolve in order.

Removed fake triangle reconstruction and guessed successful repository paths from the generated image-rig scaffold. Unsupported reconstruction now stops with an actionable error. Ingest reports show the actual folder/ref and state runtime verification remains outstanding. Dry runs explicitly state that files and connected hosts were not changed.

Validation: 13 focused behavioral checks passed in 1.46s. Complete benchmark test suite: 1,364 passed in 56.26s. Changed existing source files passed scoped git diff whitespace checks. Existing unrelated repository whitespace findings were left untouched.

Limits: focused ingest transport is mocked; no new network download or live DCC execution qualification. This is no local/cloud LLM accuracy or timing comparison and establishes no general parity or demo readiness. Before/after probe evidence is in the companion JSON; scratch logs are in cp1103/iteration17.
