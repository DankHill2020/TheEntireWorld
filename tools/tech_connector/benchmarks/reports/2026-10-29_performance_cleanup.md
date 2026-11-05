# Tech Connector performance cleanup — 2026-10-29

## Changes

- Pipeline graph symbol inventory now reuses its merged list while discovery inputs are unchanged. It skips duplicate object work, updates the graph tool catalog only when the inventory changes, and starts one pending scan poll/message per scan. Replacing or extending discovery inputs still refreshes the graph.
- Pipeline selector fuzzy fallback uses the exact `SequenceMatcher` upper-bound checks before the more expensive similarity calculation. This preserves the original `ratio > 0.4` acceptance rule.
- Unreal Python API search reuses the parsed 5.8 landing-page index until its local cache file changes. When enough cached member matches exist, it returns them before opening additional class pages. Cloud providers and model routing were not changed.
- Python function discovery now prunes `.tech_connector` and `benchmarks/results` generated staging trees during traversal. It still scans real project, DCC, and benchmark source functions.

## Measured results

Measurements used a 25,091-symbol synthetic catalog, comparable to the observed UI count. Five repeated calls on this Windows Python 3.9 host, medians below:

| Operation | Before | After |
| --- | ---: | ---: |
| Warm Pipeline graph entry | 299.26 ms | under 0.01 ms after first load |
| Graph catalog rebuilds over five entries | 5 | 1 |
| Unmatched fuzzy selector search | 389.25 ms | 216.42 ms |

Offline `get asset tools` search used the actual local Unreal 5.8 documentation cache, with network disabled. It returned the same first eight API names before and after:

| Operation | Before | After |
| --- | ---: | ---: |
| Repeated Unreal API search median | 778.08 ms | 132.81 ms |
| First search after process start | 1919.95 ms | 1899.06 ms |

The first Unreal search still parses cached member pages. The Pipeline selector's regular `export` search did not materially improve (166.29 ms before, 184.22 ms after in these small samples); this pass targeted unnecessary graph refreshes and fuzzy misses. These are local component timings, not end-to-end prompt, cloud, DCC host, or release performance claims.

An unbounded first discovery scan of `C:/depot/tools` did not finish after more than 150 seconds before pruning. A 20-second bounded profile found duplicate staged package files under `.tech_connector` and `benchmarks/results`; the latter held 7,623 generated Python files. After pruning, the full scan completed in **19.76 seconds**, returning **19,954** real source symbols, and a warm repeat took **1.94 seconds**. The previous run was stopped, so its elapsed time is a lower bound, not an exact before timing. This remains a substantial first-load cost and should stay off the UI thread.

## Verification

- Four new Pipeline catalog regression tests passed, including warm reuse, changed inventory refresh, duplicate handling, and one pending poll.
- Two new Unreal documentation cache tests passed, covering reuse/invalidation and early result return.
- One new discovery-pruning test passed; it keeps real Maya and benchmark functions while omitting generated copies.
- Thirteen existing Pipeline route/workspace tests passed on the first combined run.
- Both edited Python files passed read-only syntax parsing; `git diff --check` passed. An attempted `py_compile` only failed because Python tried to write a bytecode file beside a protected source file, so it was replaced with read-only parsing.

Test and measurement scripts are in `C:/Users/Aaron/Documents/ChatGPT/TechConnect/performance_pass_20261029/tests/`.
