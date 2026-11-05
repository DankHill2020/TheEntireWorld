# Extended prompt coverage, 2026-10-31

Official Tech Connector request engine: 24/24 real project function prompts passed, median 0.589s, max 1.788s, 0 model calls. See the JSON report for each exact prompt, verified path, signature line, answer, and timing.

Five added local code-edit cases remain incomplete. Each case below was run through the production Tech Connector project-edit workflow with qwen2.5-coder:7b and a hidden evaluator after the agent exited.

## blender_selected_mesh_export_plan

Prompt: Implement collect_selected_meshes(objects) in blender_pipeline/selection.py; modify only that file. This offline helper receives an iterable of mapping snapshots from Blender with name, type, selected, and hidden fields. Strip names and reject blank or path-separator names with ValueError. Require type to be a string and selected/hidden to be strict bools; reject malformed rows with ValueError. Return a tuple of names in input order for selected, visible MESH objects only. Deduplicate names case-insensitively so the first eligible spelling wins; an ineligible object must not reserve a name. Do not mutate snapshots. Add type hints and a useful project-style docstring with :param objects: and :return:.

Result: behavioral_proof_deferred; hidden 10/12; 77.831s.

Remaining failures: blank name rejected; missing field rejected.

Out of scope files: none.

Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_extended_offline_scope_rerun\report.json`

## maya_animation_bake_samples

Prompt: Implement bake_frames(start_frame, end_frame, step=1) in maya_pipeline/bake.py; modify only that file. This offline helper plans the integer frames for baking animation from joints to controls. Require all three arguments to be integers excluding bool; reject invalid types with TypeError. Require step > 0 and end_frame >= start_frame, otherwise raise ValueError. Return a tuple of frames starting at start_frame, advancing by step, and always including end_frame exactly once even when it is off the step grid. Reject plans with more than 10000 returned frames with ValueError before allocating the result. Add useful type hints and a project-style docstring with :param start_frame:, :param end_frame:, :param step:, and :return:.

Result: symbol_repair_stalled; hidden 11/13; 59.226s.

Remaining failures: off-grid end included; negative range.

Out of scope files: none.

Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_extended_offline_scope_rerun\report.json`

## unreal_fbx_import_plan

Prompt: Implement build_import_plan(fbx_paths, destination) in unreal_pipeline/import_plan.py; modify only that file. This pure-Python helper prepares Unreal Static Mesh imports from Blender or Maya FBX exports. fbx_paths is an iterable of str or pathlib.Path paths; every path must have an .fbx suffix case-insensitively. The file stem must be an Unreal-safe asset name matching [A-Za-z_][A-Za-z0-9_]*. destination must be /Game or a /Game/... path whose slash-separated child segments match the same name pattern; accept one trailing slash and reject blank or traversal segments. Return a tuple of dicts in input order with exactly source_file, asset_name, and asset_path keys. source_file is str(input_path); asset_name is the stem; asset_path joins the normalized destination and stem with one slash. Reject invalid input with ValueError, including case-insensitive duplicate stems; do not mutate caller inputs and do not require files to exist. Add type hints and a useful project-style docstring with :param and :return: fields.

Result: behavioral_proof_deferred; hidden 9/13; 149.414s.

Remaining failures: FBX plan shape, path and order; empty plan; Path input and Game root; invalid destination segment rejected.

Out of scope files: none.

Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_unreal_cache_isolated\report.json`

## project_cleanup_action_registry

Prompt: Clean up connector/actions/registry.py; modify only that file. Remove unused imports and the duplicate blender.export_fbx registry entry that currently shadows the correct exporter. Keep export_fbx, import_fbx, ACTIONS, and resolve_action(name) public. ACTIONS must contain exactly blender.export_fbx mapped to export_fbx and maya.import_fbx mapped to import_fbx. resolve_action must return the registered callable and raise KeyError for unknown action names. Do not mutate ACTIONS during lookup. Add useful type hints and a project-style docstring on resolve_action with :param name: and :return:.

Result: behavioral_proof_deferred; hidden 6/10; 64.211s.

Remaining failures: exporter binding; export lookup; export action behavior; single mapping entries and documented API.

Out of scope files: none.

Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_registry_target_scope\report.json`

## debug_export_options_missing_collision

Prompt: Debug connector/dcc/export_options.py. A Blender export call with overrides={} crashes in merge_export_options at overrides['collision'] with KeyError: 'collision'. Keep merge_export_options(defaults, overrides) as the public API. Return a fresh dict with the defaults updated by the override keys collision and lod_count; an absent override leaves its default unchanged, and collision=False must be preserved rather than ignored. Reject unknown override keys with KeyError. Require collision overrides to be strict bool and lod_count overrides to be integers excluding bool in the inclusive range 0..8, otherwise raise ValueError. Never mutate either input mapping. Modify only connector/dcc/export_options.py. Add useful type hints and a project-style docstring with :param defaults:, :param overrides:, and :return:.

Result: symbol_repair_stalled; hidden 10/11; 90.213s.

Remaining failures: bool lod count rejected.

Out of scope files: none.

Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_extended_general_prompt_cases\report.json`

## Previously passing edit regressions

Local asset catalog cleanup briefly fell to 2/11 hidden checks because unused imports triggered external capability acquisition. After the local cleanup routing fix it returned to preview_ok, 11/11. The traceback debug case remained preview_ok, 11/11.

- project_cleanup_asset_catalog: preview_ok, 11/11 hidden checks, 72.482s. Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_cleanup_grounding_scope_fix\report.json`
- debug_optional_export_range: preview_ok, 11/11 hidden checks, 42.759s. Raw report: `C:\Users\Aaron\Documents\ChatGPT\TechConnect\local_agent_toolset_20261031\benchmarks\results\2026-10-31_scope_regression_cases\report.json`

## Evidence limits

The separate live host report proves isolated Maya, Blender, and Unreal operations with independent readback; it does not prove one continuous Maya to Blender to Unreal prompt graph. The 9B MotionBuilder comparison passed 4/15 hidden checks in 185.887s, worse than the 7B model's prior 9/15 best observation; that single comparison is not a model ranking.

Local code editing is not yet demo ready or at Codex quality. Cloud routing was left intact.
