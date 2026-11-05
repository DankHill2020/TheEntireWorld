"""Exercise real project function lookups through Tech Connector's request engine."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter

from reasoning_runtime.engine.request_context import RequestContext
from tech_connector.engine.request_engine import RequestEngine
from tech_connector.services.tool_discovery_service import extract_symbols_from_file


CASES = (
    (
        "maya_skeletal_export",
        "Find the Maya export_skeletal_fbx function that publishes a skeleton and mesh to Unreal. Give its file path and signature.",
        "maya_tools/Rigging/unreal_skeletal_export.py", "export_skeletal_fbx",
    ),
    (
        "maya_skeletal_export_description",
        "Which function in Maya exports a skeletal rig and mesh to FBX for Unreal? Give path and signature.",
        "maya_tools/Rigging/unreal_skeletal_export.py", "export_skeletal_fbx",
    ),
    (
        "maya_full_rig_description",
        "Which function in Maya creates a full control rig? Give path and signature.",
        "maya_tools/Rigging/create_rig.py", "create_full_rig",
    ),
    (
        "blender_fbx_import",
        "Find the Blender import_fbx function for bringing an FBX into the current scene. Give its file path and signature.",
        "blender_tools/io.py", "import_fbx",
    ),
    (
        "blender_fbx_import_description",
        "What function in Blender imports an FBX and returns imported objects? Give file path and signature.",
        "blender_tools/io.py", "import_fbx",
    ),
    (
        "blender_fbx_export",
        "Which file has the function export_fbx_file for exporting a Blender object? Give its signature.",
        "blender_tools/io.py", "export_fbx_file",
    ),
    (
        "unreal_retarget",
        "Find the Unreal retarget_animation function. Give its file path and signature.",
        "unreal_tools/retargeting.py", "retarget_animation",
    ),
    (
        "motionbuilder_fbx_export",
        "Find the MotionBuilder export_fbx function for exporting the selected take. Give its file path and signature.",
        "motionbuilder_tools/io.py", "export_fbx",
    ),
    (
        "motionbuilder_fbx_import_description",
        "Which function imports an FBX in MotionBuilder? Give path and signature.",
        "motionbuilder_tools/io.py", "import_fbx",
    ),
    (
        "substance_texture_export",
        "Find the Substance Painter export_textures function. Give its file path and signature.",
        "substance_painter_tools/textures.py", "export_textures",
    ),
    (
        "substance_texture_export_description",
        "Where is the function that exports textures from Substance Painter? Give file path and signature.",
        "substance_painter_tools/textures.py", "export_textures",
    ),
    (
        "cross_package_workflow",
        "Find the review_substance_tech_connector_texture_publish function for the cross-package texture workflow. Give its file path and signature.",
        "workflows/cross_dcc/review_substance_tech_connector_texture_publish.py",
        "review_substance_tech_connector_texture_publish",
    ),
    (
        "internal_function_lookup",
        "Find the Tech Connector _function_location_rows function used to search symbols. Give its file path and signature.",
        "tech_connector/services/project_search_service.py", "_function_location_rows",
    ),
    (
        "maya_hik_fbx_retarget",
        "Find the Maya retarget_fbx_hik function for retargeting an animation FBX with HumanIK. Give path and signature.",
        "maya_tools/Rigging/mocap/hik_retarget.py", "retarget_fbx_hik",
    ),
    (
        "maya_fbx_control_bake",
        "Find transfer_fbx_animation_to_control_rig in Maya for baking imported animation onto controls. Give path and signature.",
        "maya_tools/Rigging/mocap/fbx_to_control_rig.py", "transfer_fbx_animation_to_control_rig",
    ),
    (
        "maya_bridge_fbx_export",
        "Find the Maya bridge_export export_fbx function that exports an FBX for another DCC. Give path and signature.",
        "maya_tools/Animation/anim_export/bridge_export.py", "export_fbx",
    ),
    (
        "blender_rebuild_control_rig",
        "Find build_control_rig_from_import in Blender for rebuilding controls on imported skeleton and mesh. Give path and signature.",
        "blender_tools/Rigging/rigging_host_adapter.py", "build_control_rig_from_import",
    ),
    (
        "blender_clean_skeletal_import",
        "Find clean_imported_skeletal_fbx in Blender for cleaning an imported skeletal FBX. Give path and signature.",
        "blender_tools/io.py", "clean_imported_skeletal_fbx",
    ),
    (
        "unreal_verified_fbx_import",
        "Find import_fbx_verified in Unreal for importing and verifying an FBX asset. Give path and signature.",
        "unreal_tools/asset_transfer_adapter.py", "import_fbx_verified",
    ),
    (
        "unreal_registry_readback",
        "Find registry_readback in Unreal for checking the imported asset registry. Give path and signature.",
        "unreal_tools/asset_transfer_adapter.py", "registry_readback",
    ),
    (
        "motionbuilder_character_inspection",
        "Find inspect_character in MotionBuilder for reading a characterized actor. Give path and signature.",
        "motionbuilder_tools/io.py", "inspect_character",
    ),
    (
        "unreal_ik_retargeter_search",
        "Find discover_matching_ik_retargeters in Unreal for finding an existing IK retargeter. Give path and signature.",
        "unreal_tools/retargeting.py", "discover_matching_ik_retargeters",
    ),
    (
        "blender_retarget_bake",
        "Find _op_retarget_bake in Blender's rigging host adapter. Give path and signature.",
        "blender_tools/Rigging/rigging_host_adapter.py", "_op_retarget_bake",
    ),
    (
        "nonexistent_identifier",
        "Find the project function totally_nonexistent_abcdefg that exports an FBX. Give its file path and signature.",
        "", "",
    ),
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    project_root = arguments.project_root.resolve()
    engine = RequestEngine()
    rows = []
    for case_id, prompt, expected_path, expected_name in CASES:
        start = perf_counter()
        result = engine.process(RequestContext(
            text=prompt, project_roots=(str(project_root),),
            model="ollama:qwen2.5-coder:7b", index_state="ready",
        ))
        seconds = round(perf_counter() - start, 3)
        answer = result.text
        if expected_path:
            symbols = extract_symbols_from_file(project_root / expected_path)
            matching = [symbol for symbol in symbols if symbol.get("name") == expected_name]
            if len(matching) != 1:
                raise RuntimeError(f"Expected one live {expected_name} in {expected_path}")
            line = matching[0]["lineno"]
            route = result.metadata.get("engine_path")
            verified_line = (
                f"on line `{line}`" in answer
                or f":{line}`" in answer
            )
            passed = (
                result.action == "answer"
                and route in {"project_search", "exact_symbol_lookup"}
                and expected_path.replace("/", "\\").lower() in answer.lower()
                and f"def {expected_name}(" in answer
                and verified_line
                and not result.metadata.get("llm_model_calls")
            )
        else:
            line = None
            passed = "could not find a current project function" in answer.lower() and "Best match:" not in answer
        rows.append({
            "case_id": case_id, "prompt": prompt, "seconds": seconds,
            "route": result.metadata.get("engine_path"),
            "result_type": result.metadata.get("result_type"),
            "model_call_count": len(result.metadata.get("llm_model_calls") or []),
            "expected_path": expected_path, "expected_name": expected_name,
            "expected_line": line, "passed": bool(passed), "answer": answer,
        })
        print(f"{case_id}: {'PASS' if passed else 'FAIL'} {seconds:.3f}s", flush=True)
    arguments.output.parent.mkdir(parents=True, exist_ok=True)
    arguments.output.write_text(json.dumps({
        "project_root": str(project_root),
        "pass_count": sum(row["passed"] for row in rows),
        "total": len(rows), "cases": rows,
    }, indent=2), encoding="utf-8")
    if not all(row["passed"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
