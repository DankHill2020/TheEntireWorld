# Tech Connector performance follow-up — 2026-10-30

## Changes

- Unreal Python API lookup now saves parsed index and member records as private sidecars beside the existing local 5.8 documentation cache. Source file names, sizes, and modification times invalidate the member sidecar; the index sidecar checks its source file. Malformed sidecars are rebuilt from local HTML. Writes are atomic and a write failure does not interrupt lookup.
- Exact cached member matches now return before broad index ranking when they fill the requested result limit. The raw Unreal documentation and existing cloud/model routing were not changed. The sidecars are inside the already excluded `tech_connector/data/unreal_docs/cache` directory, outside the public release package.
- Function discovery reuses each function's computed return names for its output metadata, avoiding a second syntax-tree walk. A proposed return-annotation cache showed no reliable improvement and was not applied.

## Measurements

- A first offline `get asset tools` search against a copied 119-file cache took **1,737.95 ms** while creating the sidecars. A new Python process using those sidecars took **177.10 ms** before the exact-match fast path and **29.20–31.46 ms** after it. The actual local cache was initialized and a fresh process returned the same eight names in **31.88 ms**.
- The four representative offline Unreal prompts `get asset tools`, `import static mesh`, `spawn actor`, and `edit texture property` returned the same ordered API names and counts as the prior implementation.
- Three representative symbol files produced byte-for-byte equivalent symbol dictionaries. Individual cold parse times changed from **444.52 to 368.55 ms** (`joint_placer.py`), **121.55 to 100.82 ms** (`pipeline_node_view.py`), and **134.50 to 107.95 ms** (`project_edit_agent_part_02.py`) in one comparison run.
- A complete cold discovery scan of `C:/depot/tools` took **18.70 s** after the return traversal change, compared with **19.76 s** in the previous report. Single whole-scan samples vary; this is a modest change, not a general speed guarantee.

## Verification and limits

- Seven focused Unreal cache tests passed, including cross-process reuse simulation, file-change invalidation, corrupt and malformed sidecar recovery, and exact-match index bypass.
- Read-only syntax parsing and `git diff --check` passed for both edited source files.
- The first lookup before sidecars exist still parses local HTML. New installations without the private Unreal docs cache still need the separate first-run documentation indexing path. This report measures local component paths only; it does not establish end-to-end cloud, local model, or live DCC prompt latency.
- Test and profiling files are contained in `C:/Users/Aaron/Documents/ChatGPT/TechConnect/performance_pass_20261030/tests/`.
