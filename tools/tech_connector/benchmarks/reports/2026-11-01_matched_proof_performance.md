# Matched proof-generation performance

Four matched synthetic coding cases were rerun through the production edit workflow. All times are end-to-end seconds. Baselines are prior successful-attempt medians; reruns are individual observations, with cloud and local running concurrently. These do not establish statistical speed improvements or live DCC readiness.

- Optional export range: baseline local 31.35, cloud 33.24. Rerun local 33.13, cloud 38.06; both complete, 11/11 hidden checks.
- Pipeline falsey-result debugging: baseline local 54.24, cloud 38.46. Initial rerun local 56.65 with 11/11; cloud timed out at 180.04 with 1/11. After restricting optional cloud test artifacts, cloud completed 11/11 in 83.42. The regression recovered completion, but cloud remains slower than baseline.
- Maya bake sampling: baseline local 53.24, cloud 39.91. Rerun local 51.42, cloud 37.26; both complete, 13/13.
- Dependency batching: baseline local 50.04, cloud 32.11. Larger local proof batches returned deferred proof in 51.65 despite 11/11 hidden checks. Experiment reverted; verification completed 11/11 in 46.28. Cloud rerun completed 11/11 in 58.66.

## Retained changes

Stop requesting another disposable-proof repair when the previous rejected test source is repeated exactly. Validation failures remain unresolved and cannot become successes through this guard.

Ask cloud for disposable unittest files only when the existing behavior-test policy requires them; focused edits use inline checks. Existing validation and independently scored hidden checks remain in place.

## Rejected experiment

Increasing proof batch width did not improve the first two local cases and regressed dependency-batching completion. Restored the original width of three.

## Timing interpretation

Local proof generation consumes roughly 15–35 seconds in these baseline cases, with repair validation consuming roughly 16–49 seconds. These are nested measurements: repair-validation time includes proof work and must not be added to shard-generation time. Cloud agent turns dominate simple cases. Prior deterministic cloud fast-path gains remain separate from model inference speed.

Ten focused regression tests pass; targeted diff whitespace checks pass. No broad reliability improvement, statistically established local speedup, or demo readiness is claimed. The remaining problem is generating correct independent tests without repeated model calls; the retry guard only removes provably redundant work.

Raw outputs are in localproofperf, cloudproofperf, localproofverify, and cloudproofverify under C:/Users/Aaron/Documents/ChatGPT/TechConnect. Matched baseline stage details are in local_agent_toolset_20261031/benchmarks/results/hundred_attempts_20261031/matched_timing.json.
