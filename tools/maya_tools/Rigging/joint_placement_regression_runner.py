"""Mayapy command-line runner for the joint-placement regression corpus."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import maya.standalone

TOOLS_ROOT = Path(__file__).resolve().parents[2]
if str(TOOLS_ROOT) not in sys.path:
    sys.path.insert(0, str(TOOLS_ROOT))


def _resolve(value: str, base: Path) -> str:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path
    return str(path.resolve()).replace("\\", "/")


def _resolve_scene_mesh(cmds, requested: str) -> str:
    """Resolve a recorded mesh path without silently choosing ambiguity."""
    if cmds.objExists(requested):
        return requested
    leaf = str(requested).rsplit("|", 1)[-1].rsplit(":", 1)[-1]
    candidates = []
    for pattern in (leaf, "*:" + leaf):
        for node in cmds.ls(pattern, type="transform", long=True) or []:
            shapes = cmds.listRelatives(
                node,
                shapes=True,
                noIntermediate=True,
                type="mesh",
                fullPath=True,
            ) or []
            if shapes and node not in candidates:
                candidates.append(node)
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise RuntimeError("Mesh does not exist: {0}".format(requested))
    raise RuntimeError(
        "Mesh path is ambiguous for {0}: {1}".format(
            requested, ", ".join(sorted(candidates))
        )
    )


def _import_fbx_in_namespace(cmds, scene: str, namespace: str) -> None:
    """Import FBX DAG nodes into a predictable namespace.

    Maya 2023's FBX plug-in can ignore the ``cmds.file(namespace=...)`` flag.
    Capture the imported nodes and namespace their transforms/joints explicitly so
    source skeleton names cannot collide with the studio template built afterward.
    """
    namespace = str(namespace or "source").strip(":") or "source"
    if not cmds.namespace(exists=namespace):
        cmds.namespace(add=namespace)
    imported = cmds.file(
        scene,
        i=True,
        type="FBX",
        ignoreVersion=True,
        mergeNamespacesOnClash=False,
        returnNewNodes=True,
    ) or []
    dag_nodes = []
    for node_type in ("joint", "transform"):
        dag_nodes.extend(cmds.ls(imported, type=node_type, long=True) or [])
    for node in sorted(set(dag_nodes), key=lambda value: value.count("|"), reverse=True):
        if not cmds.objExists(node):
            continue
        leaf = node.rsplit("|", 1)[-1]
        if ":" in leaf:
            continue
        cmds.rename(node, "{0}:{1}".format(namespace, leaf))


def run_manifest(manifest_path: str):
    from maya_tools.Rigging import joint_placement_regression as regression

    import maya.cmds as cmds

    manifest_source = Path(manifest_path).expanduser().resolve()
    manifest = json.loads(manifest_source.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != regression.SCHEMA_VERSION:
        raise RuntimeError("Unsupported regression manifest schema.")
    results = []
    for entry in manifest.get("cases", []):
        case_id = str(entry.get("id") or "unnamed")
        try:
            scene = _resolve(entry["scene"], manifest_source.parent)
            if bool(entry.get("optional", False)) and not Path(scene).exists():
                results.append({
                    "case_id": case_id,
                    "passed": True,
                    "skipped": True,
                    "failures": [],
                    "skip_reason": "optional scene is unavailable: {0}".format(scene),
                })
                continue
            smoke_only = bool(entry.get("smoke_only", False))
            baseline = (
                _resolve(entry["baseline"], manifest_source.parent)
                if not smoke_only else ""
            )
            template = _resolve(
                entry.get(
                    "template",
                    getattr(regression.joint_placer, "DEFAULT_PLACEMENT_TEMPLATE", ""),
                ),
                manifest_source.parent,
            )
            cmds.file(new=True, force=True)
            if Path(scene).suffix.lower() == ".fbx":
                try:
                    cmds.loadPlugin("fbxmaya", quiet=True)
                except Exception:
                    pass
                _import_fbx_in_namespace(
                    cmds,
                    scene,
                    str(entry.get("source_namespace") or "source"),
                )
            else:
                cmds.file(scene, open=True, force=True, prompt=False)
            mesh = _resolve_scene_mesh(cmds, entry["mesh"])
            build_skeleton = bool(entry.get("build_skeleton", True))
            foot_namespace = ""
            if smoke_only:
                foot_namespace = str(
                    entry.get("template_namespace") or "__placement_smoke__"
                ).strip(":")
                result = regression.joint_placer.build_basic_biped_skeleton(
                    mesh,
                    solver="production",
                    template_path=template,
                    template_namespace=foot_namespace,
                    replace_existing=True,
                    create_guides=False,
                    require_interior=False,
                    use_topology_reference=bool(
                        entry.get("use_topology_reference", False)
                    ),
                )
                smoke_failures = []
                auxiliary_surface_pattern = re.compile(
                    r"(?:eye|eyelid|lid|brow|lip|cheek|chin|mandible|nose|"
                    r"nostril|ear|teeth|tongue|jaw|adams|temple|face|mouth|"
                    r"undereye)",
                    re.IGNORECASE,
                )
                deform_outside = [
                    name for name in result.outside_joints
                    if not auxiliary_surface_pattern.search(name)
                    and str(name).rsplit(":", 1)[-1]
                    not in {"head_tip", "head1_Tip", "l_toeTip", "r_toeTip"}
                ]
                if deform_outside:
                    smoke_failures.append(
                        "outside joints: " + ", ".join(deform_outside)
                    )
                if result.anatomical_issues:
                    smoke_failures.extend(
                        "anatomy: " + issue for issue in result.anatomical_issues
                    )
                if result.reverse_foot_joint_count != 12:
                    smoke_failures.append(
                        "reverse-foot joint count {0}".format(
                            result.reverse_foot_joint_count
                        )
                    )
                report = {
                    "passed": not smoke_failures,
                    "failures": smoke_failures,
                    "smoke_only": True,
                    "method": result.method,
                    "template_joint_count": result.template_joint_count,
                    "reverse_foot_joint_count": result.reverse_foot_joint_count,
                    "requires_review": result.requires_review,
                }
            else:
                report = regression.evaluate_mesh_against_baseline(
                    mesh,
                    baseline,
                    template_path=template,
                    build_skeleton=build_skeleton,
                    use_topology_reference=bool(
                        entry.get("use_topology_reference", False)
                    ),
                )
            if not smoke_only and not build_skeleton:
                # Maya retains namespace definitions across file-new operations in
                # the same standalone process.  Reusing one fixed namespace makes
                # later cases import as ``__foot_contract__1`` while the contract
                # evaluator still looks in ``__foot_contract__``.  Give every
                # corpus case a deterministic namespace of its own.
                namespace_case_id = re.sub(
                    r"[^A-Za-z0-9_]+", "_", str(case_id)
                ).strip("_") or "case"
                foot_namespace = "__foot_contract_{0}__".format(
                    namespace_case_id
                )
                regression.joint_placer.build_basic_biped_skeleton(
                    mesh,
                    solver="production",
                    template_path=template,
                    template_namespace=foot_namespace,
                    replace_existing=True,
                    create_guides=False,
                    require_interior=False,
                    use_topology_reference=bool(
                        entry.get("use_topology_reference", False)
                    ),
                )
            foot_contract = regression.evaluate_studio_foot_contract(
                namespace=foot_namespace,
                mesh=mesh,
                require_mirror=not bool(
                    entry.get("use_topology_reference", False)
                ),
            )
            report["foot_contract"] = foot_contract
            if not foot_contract["passed"]:
                report["failures"].extend(
                    "foot contract: " + failure
                    for failure in foot_contract["failures"]
                )
                report["passed"] = False
            pelvis_contract = regression.evaluate_studio_pelvis_contract(
                mesh,
                namespace=foot_namespace,
            )
            report["pelvis_contract"] = pelvis_contract
            if not pelvis_contract["passed"]:
                report["failures"].extend(
                    "pelvis contract: " + failure
                    for failure in pelvis_contract["failures"]
                )
                report["passed"] = False
            report["case_id"] = case_id
            report["scene"] = scene
        except Exception as exc:
            expected_rejection = str(
                entry.get("expected_rejection_contains") or ""
            )
            rejected_as_expected = bool(
                expected_rejection
                and expected_rejection.lower() in str(exc).lower()
            )
            report = {
                "case_id": case_id,
                "passed": rejected_as_expected,
                "failures": (
                    [] if rejected_as_expected
                    else ["runner exception: {0}".format(exc)]
                ),
            }
            if rejected_as_expected:
                report["expected_rejection"] = str(exc)
            # A failed production smoke build is most useful when it preserves
            # the partial fitted pivots.  Record a compact anatomical snapshot
            # in the JSON report; this is read-only and the runner still opens
            # a fresh scene for the next case without saving the source file.
            if bool(entry.get("smoke_only", False)):
                try:
                    namespace = str(
                        entry.get("template_namespace")
                        or "__placement_smoke__"
                    ).strip(":")
                    diagnostic_names = (
                        "origin", "pelvis",
                        "l_thigh", "l_knee", "l_ankle", "l_toe", "l_toeTip",
                        "r_thigh", "r_knee", "r_ankle", "r_toe", "r_toeTip",
                        "l_hand", "r_hand",
                        "l_index_01", "l_index_02", "l_index_03",
                        "l_index_04", "l_index_05",
                        "r_index_01", "r_index_02", "r_index_03",
                        "r_index_04", "r_index_05",
                    )
                    partial = {}
                    for name in diagnostic_names:
                        joint = regression.joint_placer._find_template_joint(
                            name, namespace
                        )
                        if joint:
                            partial[name] = tuple(cmds.xform(
                                joint,
                                query=True,
                                worldSpace=True,
                                translation=True,
                            ))
                    report["partial_joint_positions"] = partial
                    if cmds.objExists(entry["mesh"]):
                        bounds = regression.joint_placer.get_mesh_bounds(
                            entry["mesh"]
                        )
                        report["mesh_bounds"] = {
                            "min": tuple(bounds["min"]),
                            "max": tuple(bounds["max"]),
                            "height": float(bounds["height"]),
                        }
                except Exception as diagnostic_exc:
                    report["diagnostic_error"] = str(diagnostic_exc)
        results.append(report)
    passed = sum(bool(result.get("passed")) for result in results)
    skipped = sum(bool(result.get("skipped")) for result in results)
    return {
        "schema_version": regression.SCHEMA_VERSION,
        "manifest": str(manifest_source).replace("\\", "/"),
        "passed": passed == len(results) and bool(results),
        "summary": {
            "case_count": len(results),
            "passed_count": passed,
            "failed_count": len(results) - passed,
            "skipped_count": skipped,
        },
        "cases": results,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args(argv)
    maya.standalone.initialize(name="python")
    try:
        report = run_manifest(args.manifest)
        destination = Path(args.report).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        print(json.dumps(report["summary"], sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        maya.standalone.uninitialize()


if __name__ == "__main__":
    sys.exit(main())
