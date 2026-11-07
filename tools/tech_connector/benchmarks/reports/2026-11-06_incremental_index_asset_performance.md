# Incremental indexing, asset graph, and UI refresh performance

Date: 2026-11-06

## Outcome

This pass removes avoidable whole-file I/O, transaction churn, query-per-node asset traversal, unbounded workflow discovery caches, repository-wide scope scans for valid direct paths, and periodic source-file polling from Qt's UI thread.

## Implemented changes

- Knowledge indexing uses one immutable source snapshot for decoding, hashing, chunking, and Python AST parsing instead of reading Python sources up to three times.
- The command-line indexer wraps each file in a SQLite savepoint and commits up to 50 successful files together. A malformed file rolls back independently without discarding the rest of the batch.
- Asset dependency closure and reverse impact use cycle-safe recursive SQLite queries rather than one database query per graph node.
- Asset-database WAL and synchronization policy is configured once at database startup rather than renegotiated on every read connection.
- Explicit valid `@project/path.py` workflow scopes bypass the repository-wide basename fallback scan.
- Project and scoped workflow-symbol caches use four-entry LRU bounds in addition to their existing freshness timeout.
- The Content Browser's periodic imported-source watch runs its database and filesystem metadata scan in the shared worker pool instead of Qt's UI thread.

## Measurements

- A 10,000-asset dependency closure plus a 10,000-asset reverse-impact traversal completed in approximately 0.23 seconds in the focused run.
- The same test remained below 0.54 seconds while the complete test suite and other processes were active.
- A Python indexing regression test proves one source read supplies both hashing and AST parsing.
- A transaction regression test proves `commit=False` file indexing remains rollback-safe for batched callers.
- Direct scope resolution is tested to fail if it attempts repository-wide traversal when the requested relative path already exists.

## Validation

- Incremental index, asset database, build lock, and source ingestion: 22 passed.
- Workflow routing, scoped context, and cache behavior: 30 passed.
- Asset Browser and editor UI behavior: 24 passed.
- Full benchmark and unit-test surface: 1,783 passed, 1 skipped, 1 unrelated failure in 65.70 seconds.
- The remaining failure is the pre-existing generated engine inventory mismatch for `tc.buoyancy_profile`, outside this performance change set.

## Next performance layers

The next largest user-visible opportunities remain revisioned DCC scene deltas, virtualized large-asset views, incremental evaluated-output caching, and local-model context/session reuse. Those require separate measurements and rollback gates because they change live transport or evaluation behavior rather than only removing redundant work.
