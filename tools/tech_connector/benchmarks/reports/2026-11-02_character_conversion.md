# Character conversion gap closure — 2026-11-02

Added characters domain to TCEditorAPI.convert_engine_asset_batch for Unreal/Unity. Partial output coverage rises from 11 to 14 of 65 registered types: tc.skeleton, tc.skeletal_mesh and tc.skin_binding. Counts measure this dispatcher, not separate scene/DCC imports.

Input requires schema tech_connector.character_export.v1 and coordinate_system tc. Source exporters must explicitly normalize axes, units, winding, local reference poses and bind matrices. No arbitrary engine binary decoding or guessed coordinate conversion.

Preserves unique source IDs, bone names, parent hierarchy, local reference poses, positions, triangle order and named vertex-weight rows. Optional same-index vertex normals and UV0 are written to OBJ. Vertices and weights are not reindexed, normalized or pruned. UV seams require split export vertices with corresponding weights. Optional finite 16-value inverse bind matrices remain on authored influence records; incomplete matrices are diagnosed. Original plugin fields remain in the batch source archive.

All characters preflight before creating assets. Invalid hierarchy/cycles, missing weight rows, invalid triangles, unknown influences, malformed matrices, ambiguous coordinates and channel-length mismatches fail explicitly. Creation uses existing TCEditorAPI skeleton, skeletal mesh, skin binding and assignment functions. Mesh dependencies reference skeleton and binding; binding depends on skeleton without a mesh dependency cycle.

Seven focused tests passed in 0.779s: both providers create actual TC files and OBJ artifacts; weights/hierarchy/dependencies survive; skeleton and skin data compile through existing cook functions; normals/UV0 and face indices match. Invalid later characters create no earlier partial assets. Machine-readable coverage, raw logs and synthetic JSON fixture are in C:/Users/Aaron/Documents/ChatGPT/TechConnect/character_conversion_20261102/. New tests stay under benchmarks/tests/ and example fixtures under benchmarks/tests/fixtures/character_conversion/.

Limits: No live Unreal/Unity export or native-player visual comparison. Materials, morphs, cloth and constraints need separate adapters. Inverse bind data is retained but native consumption/deformation is not proven. Result remains needs_review and standalone_runtime_ready=false. Godot remains source-preservation only. No all-engine conversion or parity claim.

Full benchmark verification: 538/538 passed in 42.573s, exit 0. Known temporary-database UI timer cleanup traces and expected failure-path diagnostics remain in full.log.
