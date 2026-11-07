# Dependency graph and long-session memory assessment

Date: 2026-11-06

## Outcome

Tech Connector now uses a persistent compact evaluation schedule for editable rig graphs, incremental dirty propagation for direct attribute connections, linear hierarchy validation, constant-time sibling ordering, bounded analysis caches, and low-overhead evaluation telemetry.

The design follows the same broad mechanisms used by mature DCCs: compile topology into an evaluation schedule, invalidate it only on structural edits, propagate dirtiness only through affected downstream nodes, expose independent evaluation batches, and keep diagnostic profiling opt-in.

## Measured results

Measurements were taken locally on synthetic graphs intended to reveal scaling behavior rather than claim end-user frame times.

| Operation | Previous behavior | Current behavior | Result |
| --- | ---: | ---: | ---: |
| Insert 10,000 root nodes | 10.787 s | 0.032 s | ~338.6x faster |
| Validate a 10,000-node deep hierarchy | 17.847 s | 7.167 ms | ~2,490x faster |
| Reuse a 50,000-node compiled schedule | rebuilt each pass | 0.032 ms | effectively removes warm rebuild cost |
| Propagate a 10-node dirty tail in a 50,000-node chain | whole-graph traversal | 0.089 ms | affected subset only |
| Persistent 50,000-node schedule storage | ephemeral dictionaries | 4.99 MiB owned | compact CSR representation |
| Fully tagged local model route with Ollama unavailable | ~1.5 s inventory timeout | no inventory request | timeout removed |

The first compilation of the 50,000-node schedule is intentionally more expensive than the previous ephemeral traversal: 451.3 ms and a 13.69 MiB construction peak versus 100.7 ms and 9.62 MiB. That cost is amortized across subsequent evaluations. A remaining optimization opportunity is background or incremental compilation for very large topology edits.

## Implemented mechanisms

- Compact CSR-style node and edge storage with stable topology fingerprints.
- Cached topological order, cycle membership, critical-path depth, and independent evaluation batches.
- Explicit topology invalidation on add, remove, connect, disconnect, reparent, merge, and deserialization paths.
- Byte-array downstream dirty masks and affected-only direct-attribute propagation.
- Linear, non-recursive parent-forest validation that remains safe on deeply nested scenes.
- Constant-time sibling order allocation rather than rescanning every sibling on insertion.
- Per-graph compile, cache-hit, dirty-node, schedule-size, critical-path, and maximum-parallel-width telemetry.
- Opt-in per-node cook timing and hotspot reporting through `TECH_CONNECTOR_PROFILE_GRAPH=1`.
- Optional full topology verification for third-party direct mutation through `TECH_CONNECTOR_VERIFY_GRAPH_TOPOLOGY=1`.
- Thread-safe 32 MiB LRU for parsed Python ASTs; oversized sources are not retained.
- Four-project LRU bound for whole-project symbol indexes.
- Five-second negative cache for unavailable Ollama inventory and immediate routing for fully tagged model names.

## Validation

- Focused graph, cache, routing, DCC parity, and handoff checks: 90 passed.
- Full benchmark and unit-test surface: 1,777 passed, 1 skipped, 1 unrelated failure in 60.39 s.
- The remaining failure is the pre-existing generated engine-inventory documentation mismatch for `tc.buoyancy_profile`; it is outside this change set.

## Remaining gap to mature DCC behavior

The schedule exposes safe parallel batches but does not yet execute node evaluators concurrently. Full rig-node outputs are also recomputed during a full evaluation; only direct attribute propagation is currently dirty-subset incremental. The next high-value work is therefore:

1. Cache evaluated node outputs with generation/version stamps and invalidate downstream consumers from authored changes.
2. Classify evaluators by thread safety, then execute only proven-safe independent batches in a bounded worker pool.
3. Compile very large topology changes in the background and atomically swap the completed schedule.
4. Add a shared memory-budget coordinator across AST, symbol, scene, preview, and evaluation caches, with pressure-triggered eviction telemetry.
5. Benchmark real production graphs from Blender, Maya, Houdini, and Unreal imports in addition to synthetic worst cases.

## External design references

- Autodesk Maya Evaluation Manager: forward evaluation graph and scheduling.
- Autodesk Maya dependency graph dirty propagation and `attributeAffects`.
- Blender dependency graph: affected-only evaluation and original/evaluated data separation.
- SideFX Houdini cooking and Performance Monitor documentation.
