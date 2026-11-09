"""Create and independently reopen a Maya fixture for native qualification."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _close(left: list[float], right: list[float], tolerance: float = 1e-4) -> bool:
    return len(left) == len(right) and all(abs(a - b) <= tolerance for a, b in zip(left, right))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    options = parser.parse_args()
    output = Path(options.output).resolve()
    output.mkdir(parents=True, exist_ok=True)

    import maya.standalone
    maya.standalone.initialize(name="python")
    import maya.cmds as cmds

    scene_path = output / "maya_roundtrip_source.ma"
    fbx_path = output / "maya_roundtrip.fbx"
    reopened_path = output / "maya_roundtrip_reimport.ma"
    report_path = output / "maya_roundtrip_report.json"
    report: dict[str, object] = {
        "schema": "tech_connector.maya_native_roundtrip.v1",
        "maya_version": str(cmds.about(version=True)),
    }
    try:
        cmds.file(new=True, force=True)
        root = cmds.createNode("transform", name="QualificationRoot")
        cube_result = cmds.polyCube(
            name="MayaRoundTrip",
            width=2.0,
            height=3.0,
            depth=4.0,
            constructionHistory=False,
        )
        cube = str(cube_result[0])
        cmds.parent(cube, root)
        cmds.setAttr(f"{root}.translate", 10.0, 20.0, -30.0, type="double3")
        cmds.setAttr(f"{cube}.translate", 1.25, 2.5, -3.75, type="double3")
        cmds.setAttr(f"{cube}.rotate", 12.0, 24.0, 36.0, type="double3")
        cmds.addAttr(root, longName="tcQualificationMarker", dataType="string")
        cmds.setAttr(f"{root}.tcQualificationMarker", "maya-unreal-v1", type="string")
        shader = cmds.shadingNode("lambert", asShader=True, name="QualificationMaterial")
        cmds.setAttr(f"{shader}.color", 0.1, 0.5, 0.9, type="double3")
        shading_group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="QualificationMaterialSG")
        cmds.connectAttr(f"{shader}.outColor", f"{shading_group}.surfaceShader", force=True)
        cmds.sets(cube, edit=True, forceElement=shading_group)
        source_matrix = [float(value) for value in cmds.xform(cube, query=True, worldSpace=True, matrix=True)]
        source_bounds = [float(value) for value in cmds.exactWorldBoundingBox(cube)]
        source_vertices = int(cmds.polyEvaluate(cube, vertex=True))
        cmds.file(rename=str(scene_path))
        cmds.file(save=True, type="mayaAscii", force=True)

        cmds.file(str(scene_path), open=True, force=True, ignoreVersion=True)
        reopened_cube = "|QualificationRoot|MayaRoundTrip"
        reopened_matrix = [float(value) for value in cmds.xform(reopened_cube, query=True, worldSpace=True, matrix=True)]
        reopened_marker = str(cmds.getAttr("|QualificationRoot.tcQualificationMarker"))
        reopened_vertices = int(cmds.polyEvaluate(reopened_cube, vertex=True))

        cmds.loadPlugin("fbxmaya", quiet=True)
        cmds.select("|QualificationRoot", hierarchy=True, replace=True)
        cmds.file(
            str(fbx_path),
            force=True,
            options="v=0;",
            type="FBX export",
            preserveReferences=True,
            exportSelected=True,
        )
        cmds.file(new=True, force=True)
        cmds.file(str(fbx_path), i=True, force=True, type="FBX", ignoreVersion=True)
        mesh_shapes = cmds.ls(type="mesh", long=True) or []
        mesh_transforms = sorted(set(cmds.listRelatives(mesh_shapes, parent=True, fullPath=True) or []))
        imported_vertices = sum(int(cmds.polyEvaluate(node, vertex=True)) for node in mesh_transforms)
        imported_bounds = [float(value) for value in cmds.exactWorldBoundingBox(mesh_transforms)]
        cmds.file(rename=str(reopened_path))
        cmds.file(save=True, type="mayaAscii", force=True)

        report.update({
            "source_scene": str(scene_path),
            "fbx": str(fbx_path),
            "reimported_scene": str(reopened_path),
            "source_vertices": source_vertices,
            "reopened_vertices": reopened_vertices,
            "imported_vertices": imported_vertices,
            "source_bounds": source_bounds,
            "imported_bounds": imported_bounds,
            "marker": reopened_marker,
            "scene_matrix_preserved": _close(source_matrix, reopened_matrix),
            "fbx_bounds_preserved": _close(source_bounds, imported_bounds, tolerance=1e-3),
        })
        report["status"] = "passed" if (
            source_vertices == reopened_vertices == imported_vertices == 8
            and reopened_marker == "maya-unreal-v1"
            and report["scene_matrix_preserved"]
            and report["fbx_bounds_preserved"]
            and scene_path.is_file()
            and fbx_path.is_file()
            and reopened_path.is_file()
        ) else "failed"
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        maya.standalone.uninitialize()
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
