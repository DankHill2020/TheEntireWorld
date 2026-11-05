# Engine asset conversion audit and batch importer — 2026-11-02

The project does not yet convert all foreign engine asset types. This pass provides an executable, loss-aware batch route and explicit coverage gaps rather than claiming universal conversion.

## Implemented
- Public TCEditorAPI.engine_conversion_coverage(provider) accounts for all 65 currently registered TC types and accepts custom registries.
- Public TCEditorAPI.convert_engine_asset_batch(document, folder=...) dispatches animation, audio, effects, data and cinematics to existing official Unreal/Unity services. It creates actual asset files/registry entries rather than fabricated success receipts.
- Each import uses a unique project-contained subfolder with source.json and report.json. Unsupported providers/domains and unknown fields survive verbatim in the source archive. No native package decoding is claimed.
- Reports distinguish converted_needs_validation, needs_review, adapter_required, no_output and failed. Runtime readiness remains false pending validation. Partial assets from a failing adapter are reported; repeated imports do not overwrite earlier output.
- Fixed the existing animation-only converter: unsupported rows formerly received a misleading preservation warning and were discarded. The original exported document now has a persisted Source archive returned in the receipt.
- Existing Unreal Level Sequence and Unity Timeline converters are now reachable through the batch route; binding/custom-track review is explicit.

## Coverage and missing capabilities
The batch dispatcher currently has partial translators producing 11 of 65 registered types for Unreal/Unity; 54 need additional batch adapters. Godot has no batch translators and is retained as source only. These counts deliberately exclude separate scene/DCC geometry imports and file-interchange paths: adapter absence here does not imply the corresponding TC authoring capability is absent.

Priority adapter gaps: skeleton/skin bindings/skeletal meshes and IK/control rigs; material/shader graphs; physics/constraints; prefab/level hierarchies and cross-asset references; terrain/navigation; UI; gameplay/code/plugin behavior. Generic copying of foreign serialized fields into a TC asset would not establish equivalent execution. Per-type fixtures, dependency remapping, validation/cook checks and live behavior comparisons are required before promoting coverage.

The machine-readable coverage.json enumerates every current TC type, family and status. It is intentionally conservative; source JSON retention is not a semantic converter or an executable proxy. Native .uasset/.unity/.tres packages still require appropriate extractors. Cross-section foreign references are retained, not globally rewritten or runtime-verified by this batch dispatcher.

## Input example
```json
{"schema":"tech_connector.engine_asset_batch.v1","provider":"unity","sections":[{"id":"animations","domain":"animation","payload":{"animation_clips":[{"name":"Walk","guid":"walk","length":1.2}]}},{"id":"cinematics","domain":"cinematics","payload":{"timelines":[{"name":"Intro","duration":6,"frame_rate":24}]}}]}
```

## Evidence
10 focused real-project tests passed in 1.023s. Includes mixed Unreal assets, Unity assets, both sequence translators, actual output source files, registry-wide coverage, unknown Godot/custom resources, unsupported animation payload retention, path escape rejection, empty-output reporting, repeated imports and intentional partial adapter failure.
Initial full benchmark suite: 530 passed in 40.088s before the cinematics test was added. Raw logs and full coverage are in C:/Users/Aaron/Documents/ChatGPT/TechConnect/conversion_20261102/. New tests stay in benchmarks/tests/. Full-suite known temporary-database UI timer cleanup traces and expected model failure-path diagnostics remain separate concerns. No live source-engine extraction or native-player equivalence was tested.

Final full benchmark verification: 531/531 passed in 40.749s, exit 0 (full_final.log).
