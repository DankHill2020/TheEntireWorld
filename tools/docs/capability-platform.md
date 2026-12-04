# Unified Capability Platform

Tech Connector capabilities use one canonical contract and execution path across editor prompts,
the native engine, DCC bridges, FX, headless API clients, and community packages.

## Contract

Every executable operation is a `tech_connector.capability.v2` `CapabilitySpec`. The contract includes:

- a stable id and semantic version;
- typed inputs and outputs;
- dependencies and version constraints;
- effects, required permissions, preconditions, and validators;
- a language-neutral entrypoint;
- host/platform compatibility; and
- creator, license, source, and digest provenance.

Raw indexed symbols are evidence, not automatically trusted capabilities. Environment, cache, build,
generated, and third-party package paths are excluded during migration.

## Configuration-first execution

`CapabilityProgram` is the language-neutral intermediate representation. A program is a dependency
ordered set of capability calls and output references. The compiler rejects unknown capabilities,
cycles, missing inputs, invalid references, and unsatisfied dependencies before execution. It does not
generate source code or placeholder stubs.

The runtime resolves registered callables, stops at permission boundaries, enforces named
preconditions, validates outputs, and returns a durable execution receipt. Prompt dispatch selects
this path when its context contains an explicit `capability_program`; it does not reinterpret the
request after a plan is resolved.

Before execution, `preview_capability_program` returns the same presentation contract used by Chat:
context chips with confidence, a human-readable step list, effects and permissions, trust status,
and a target-lock fingerprint. Apply fails closed if the active file, symbol, selection, or scene
target changes after preview. Execution streams per-step progress, records a bounded cross-host
timeline, and surfaces native undo/checkpoint tokens in the receipt.

`discover_capabilities` provides ranked host-aware suggestions with mutation, approval, creator,
version, and trust labels. `capability_platform_health` reports registry coverage, recent success
rate, failure categories, and p50/p95/max latency without scanning every capability contract.

## Safe extension

New capabilities move through `staged -> validated -> promoted`. Promotion requires both a passing
validation receipt and the current one-time approval token. The original request is retained and can
resume only after promotion. Failed or unreviewed candidates never enter the canonical registry.

## Community packages

`.tccap` packages contain only a canonical JSON manifest and Ed25519 signature. Inspection validates
the signature and every embedded capability spec without importing or executing package code.
Manifests carry creator identity, SPDX-style license metadata, compatibility requirements, and an
optional compensation hook. Persistent revocation and idempotent usage ledgers support attribution;
compensation requires an explicit application callback and never initiates a payment by itself.

## Python API

The public entry points in `tech_connector.api` are:

- `register_capability_spec`
- `search_capabilities`
- `compile_capability_program`
- `preview_capability_program`
- `execute_capability_program`
- `discover_capabilities`
- `capability_platform_health`
- `bootstrap_capability_catalogs`
- `capability_platform`

Callers should bind native functions and checks during host startup, compile configuration before
showing an Apply action, and pass approval only after the user accepts the final preview.

## Performance evidence

`benchmark_program` measures bounded compile-plus-execute latency, completion rate, and peak Python
memory. Migration is transactional and bulk-oriented. The first project migration imported 42,979
usable entries and excluded 7,217 noisy environment/generated entries in approximately 10 seconds on
the development workstation.
