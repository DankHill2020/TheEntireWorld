"""Mayapy command-line runner for the joint-placement regression corpus."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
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


def _import_fbx_in_namespace(cmds, scene: str, namespace: str, **options) -> None:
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
        **options,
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


def _local_path(value, base):
    """Reject network locations before asking the filesystem to resolve a scene."""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base / path

    def check_local(candidate):
        if candidate.as_posix().startswith("//"):
            raise ValueError("Isolated regression requires local files.")
        if sys.platform == "win32":
            import ctypes

            # DRIVE_REMOVABLE, DRIVE_FIXED and DRIVE_RAMDISK are local.
            if ctypes.windll.kernel32.GetDriveTypeW(candidate.anchor) not in (2, 3, 6):
                raise ValueError("Isolated regression requires a local drive.")

    check_local(path)
    resolved = path.resolve()
    check_local(resolved)
    return resolved


def _require_empty_batch(cmds, om):
    """An isolated run owns its disposable scene for the duration of the call."""
    if (not cmds.about(batch=True)
            or om.MGlobal.mayaState() not in (om.MGlobal.kLibraryApp, om.MGlobal.kBatch)):
        raise RuntimeError("Isolated placement requires Maya standalone or batch.")
    if (cmds.file(query=True, sceneName=True) or cmds.file(query=True, modified=True)
            or set(cmds.ls(assemblies=True, long=True) or []) - {"|persp", "|top", "|front", "|side"}):
        raise RuntimeError("Isolated placement requires an empty, unnamed, unmodified batch scene.")


def _copy_body_geometry(cmds, om, requested):
    """Read only the exact, evaluated, visible mesh. Never guess a similar DAG path."""
    matches = cmds.ls(requested, long=True) or []
    if len(matches) != 1 or requested not in (matches[0], matches[0].rsplit("|", 1)[-1]):
        raise RuntimeError("Expected one exact body mesh: " + requested)
    node = matches[0]
    shapes = [node] if cmds.nodeType(node) == "mesh" else cmds.listRelatives(
        node, shapes=True, noIntermediate=True, type="mesh", fullPath=True
    ) or []
    if len(shapes) != 1 or cmds.getAttr(shapes[0] + ".intermediateObject"):
        raise RuntimeError("Expected one non-intermediate body shape: " + requested)
    selection = om.MSelectionList()
    selection.add(shapes[0])
    fn = om.MFnMesh(selection.getDagPath(0))
    points = fn.getPoints(om.MSpace.kWorld)
    counts, indices = fn.getVertices()
    if not points or not counts or not all(math.isfinite(v) for point in points for v in point):
        raise RuntimeError("Missing or non-finite body geometry.")
    return points, counts, indices


def _isolated_body(cmds, om, scene, entry):
    """Discard the imported scene before creating any solver input."""
    _require_empty_batch(cmds, om)
    options = dict(executeScriptNodes=False, loadReferenceDepth="none", prompt=False)
    if scene.suffix.lower() == ".fbx":
        cmds.loadPlugin("fbxmaya", quiet=True)
        _import_fbx_in_namespace(cmds, scene.as_posix(), entry.get("source_namespace") or "source", **options)
    elif scene.suffix.lower() in {".ma", ".mb"}:
        # An explicitly marked newer file may provide evaluated geometry in
        # an older host. This applies only to the disposable import.
        if entry.get("isolated_ignore_version") is True:
            options["ignoreVersion"] = True
        cmds.file(scene.as_posix(), i=True, defaultNamespace=True, **options)
    else:
        raise ValueError("Isolated placement supports local .ma, .mb or .fbx scenes.")
    points, counts, indices = _copy_body_geometry(cmds, om, entry["mesh"])
    seed = entry.get("shuffle_vertex_order")
    if entry.get("reverse_vertex_order") is True or seed is not None:
        # Rebuild each face with the same world-space corners in the same
        # winding. The two maps are inverses, even for a non-symmetric shuffle.
        new_to_old = list(range(len(points)))
        if seed is None:
            new_to_old.reverse()
        else:
            random.Random(seed).shuffle(new_to_old)
        old_to_new = [0] * len(points)
        for new, old in enumerate(new_to_old):
            old_to_new[old] = new
        points = om.MPointArray([points[old] for old in new_to_old])
        indices = [old_to_new[index] for index in indices]
    cmds.file(new=True, force=True)
    mesh_object = om.MFnMesh().create(points, counts, indices)
    mesh = om.MFnDagNode(mesh_object).fullPathName()
    if cmds.nodeType(mesh) == "mesh":
        mesh = cmds.listRelatives(mesh, parent=True, fullPath=True)[0]
    mesh = cmds.rename(mesh, "placementBody")
    shapes = cmds.ls(type="mesh", long=True) or []
    if (len(shapes) != 1 or cmds.ls(type="joint") or cmds.ls(type="skinCluster")
            or cmds.listConnections(shapes[0] + ".inMesh", source=True, destination=False)
            or cmds.file(query=True, reference=True)):
        raise RuntimeError("The solver input must contain only an independent mesh.")
    cmds.select(clear=True)
    return mesh, {"vertex_count": len(points), "face_count": len(counts)}


def _profile_comparison(core_names, prediction, approved, final_errors, prediction_error=None):
    """Compare normalized points only where the model and approved core labels overlap.

    Coverage is relative to finite, approved core anchors. The model emits
    template joint names while regression labels use canonical role names.
    """
    from maya_tools.Rigging import joint_placement_ml as ml

    eligible = sorted(role for role in core_names if ml.finite_point(approved.get(role)))
    errors = {
        role: math.dist(prediction[core_names[role]], approved[role])
        for role in eligible if ml.finite_point(prediction.get(core_names[role]))
    }
    status = "scored" if errors else "abstained"
    if not eligible:
        status = "insufficient_anchors"
    elif prediction_error:
        status = "unavailable"
    comparison = {
        "status": status,
        "evaluation_only": True,
        "allow_indexed": False,
        "holdout": False,
        "training_overlap": "Unknown. Training disjointness has not been verified.",
        "approved_core_count": len(eligible),
        "supported_count": len(errors),
        "supported_roles": list(errors),
        "abstained_roles": [role for role in eligible if role not in errors],
        "coverage": len(errors) / len(eligible) if eligible else None,
        "errors_over_height": errors,
        "mean_error_over_height": math.fsum(errors.values()) / len(errors) if errors else None,
        "max_error_over_height": max(errors.values(), default=None),
    }
    if prediction_error:
        comparison["prediction_error"] = prediction_error
    if errors and all(role in final_errors and math.isfinite(final_errors[role]) for role in errors):
        same_roles = [final_errors[role] for role in errors]
        comparison["final_fit_same_roles"] = {
            "mean_error_over_height": math.fsum(same_roles) / len(same_roles),
            "max_error_over_height": max(same_roles),
        }
    return comparison


def _isolated_report(cmds, regression, mesh, namespace, result, baseline_path):
    """Score only final Maya transforms. Load evaluation data after the production solve."""
    placer = regression.joint_placer
    anchors = regression._template_anchor_points(namespace, root=result.root_joint)
    studio = placer._capture_studio_joint_positions(result.root_joint)
    volume = result.detail_placement_report.get("studio_volume_fit") or {}
    approved, prediction, prediction_error = {}, {}, None
    if baseline_path is not None:
        # Inference is intentionally complete before reading any answer key.
        # A missing or incompatible model must not change the production verdict.
        from maya_tools.Rigging import joint_placement_ml as ml
        try:
            prediction = ml.predict_mesh(mesh, allow_indexed=False)
        except (OSError, ValueError, RuntimeError, TypeError, KeyError) as exc:
            prediction_error = f"{type(exc).__name__}: {exc}"
        baseline = regression.load_baseline(str(baseline_path))
        expected = baseline["skeleton"]
        approved = expected.get("anchors") or {}
        if not (expected.get("anchors") or expected.get("mapped_joints")):
            raise ValueError("An evaluation baseline must specify anchors or mapped joints.")
        fitted = {}
        for name in expected.get("mapped_joints", {}):
            joint = placer._find_template_joint(name, namespace)
            if joint:
                fitted[name] = tuple(cmds.xform(joint, query=True, worldSpace=True, translation=True))
        report = regression.evaluate_points(
            mesh, anchors, baseline, preview=result, fitted_points=fitted,
            template_joint_count=result.template_joint_count,
            reverse_foot_joint_count=result.reverse_foot_joint_count,
        )
        report["baseline"] = baseline_path.as_posix()
    else:
        report = {"failures": [], "smoke_only": True}
    failures = report["failures"]
    missing = sorted(set(placer.TEMPLATE_CORE_JOINTS) - anchors.keys())
    if missing:
        failures.append("Missing final core joints: " + ", ".join(missing))
    if len(studio) != result.template_joint_count:
        failures.append(f"Read back {len(studio)} of {result.template_joint_count} studio joints")
    if not all(len(point) == 3 and all(math.isfinite(v) for v in point)
               for positions in (anchors, studio) for point in positions.values()):
        failures.append("Non-finite final transforms")
    if result.requires_review:
        failures.append("Production placement requires review")
    if baseline_path is None:
        failures.extend("anatomy: " + issue for issue in result.anatomical_issues)
        if result.outside_joints:
            failures.append("Outside joints: " + ", ".join(result.outside_joints))
    for key, count in (("template_joint_count", result.template_joint_count),
                       ("reverse_foot_joint_count", result.reverse_foot_joint_count)):
        report[key] = count
        thresholds = report.get("thresholds", regression.DEFAULT_THRESHOLDS)
        if (not count or baseline_path is None) and count != int(thresholds["required_" + key]):
            failures.append(f"{key}={count}")
    report.update(
        method=result.method, requires_review=result.requires_review,
        outside_joints=list(result.outside_joints), anatomical_issues=list(result.anatomical_issues),
        final_core_positions=anchors, final_studio_positions=studio,
        reference_match=volume.get("reference_match"),
        profile_proposal=volume.get("profile_proposal"),
        profile_only=_profile_comparison(
            placer.TEMPLATE_CORE_JOINTS, prediction, approved, report.get("anchor_errors", {}), prediction_error
        ),
        foot_contract=regression.evaluate_studio_foot_contract(namespace=namespace, mesh=mesh, require_mirror=True),
        pelvis_contract=regression.evaluate_studio_pelvis_contract(mesh, namespace=namespace),
    )
    # Independent diagnostic. An unavailable template must not change the
    # original verdict, and an authored hinge pass cannot waive a legacy failure.
    try:
        report["template_foot_contract"] = regression.evaluate_template_foot_contract(
            mesh=mesh, namespace=namespace,
            final_toe_ground_rotation=volume.get("final_toe_ground_rotation"),
        )
    except Exception as exc:
        report["template_foot_contract"] = {"passed": False, "failures": [str(exc)]}
    for name in ("foot_contract", "pelvis_contract"):
        if not report[name]["passed"]:
            failures.extend(name + ": " + issue for issue in report[name]["failures"] or ["failed"])
    report["passed"] = not failures
    return report


def _isolated_case(cmds, om, regression, entry, base, index):
    scene = _local_path(entry["scene"], base)
    if not scene.is_file():
        raise FileNotFoundError(scene)
    mesh, geometry = _isolated_body(cmds, om, scene, entry)
    namespace = "__placement_isolated_{}__".format(index)
    placer = regression.joint_placer
    bounds = placer.get_mesh_bounds(mesh)
    geometry.update(minimum=tuple(bounds["min"]), maximum=tuple(bounds["max"]), height=float(bounds["height"]))
    try:
        result = placer.build_basic_biped_skeleton(
            mesh, solver="production", template_path=placer.DEFAULT_PLACEMENT_TEMPLATE,
            template_namespace=namespace, replace_existing=True, create_guides=False,
            require_interior=False, use_topology_reference=bool(entry.get("use_topology_reference", False)),
            joint_map={},
        )
    except Exception as exc:
        rejection = entry.get("expected_rejection_contains")
        if entry.get("smoke_only") and rejection and rejection.casefold() in str(exc).casefold():
            return {"passed": True, "expected_rejection": str(exc), "failures": []}
        raise
    baseline = None if entry.get("smoke_only") else _local_path(entry["baseline"], base)
    report = _isolated_report(cmds, regression, mesh, namespace, result, baseline)
    if entry.get("expected_rejection_contains"):
        report["failures"].append("Expected the production solver to reject this input")
        report["passed"] = False
    report.update(scene=scene.as_posix(), input_mesh=geometry, template_namespace=namespace,
                  use_topology_reference=bool(entry.get("use_topology_reference", False)))
    return report


def run_manifest(manifest_path: str, *, isolated=False, case=None, reverse_vertex_order=False,
                 shuffle_vertex_order=None):
    if (reverse_vertex_order or shuffle_vertex_order is not None) and not isolated:
        raise ValueError("Vertex permutation requires isolated placement.")
    if shuffle_vertex_order is not None:
        if type(shuffle_vertex_order) is not int:
            raise ValueError("Vertex shuffle requires an integer seed.")
        if reverse_vertex_order:
            raise ValueError("Select either a reversal or a seeded vertex shuffle.")
    from maya_tools.Rigging import joint_placement_regression as regression

    import maya.cmds as cmds

    if isolated:
        import maya.api.OpenMaya as om
        _require_empty_batch(cmds, om)
        manifest_source = _local_path(manifest_path, Path.cwd())
    else:
        manifest_source = Path(manifest_path).expanduser().resolve()
    manifest = json.loads(manifest_source.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != regression.SCHEMA_VERSION:
        raise RuntimeError("Unsupported regression manifest schema.")
    cases = manifest.get("cases", [])
    if case is not None:
        cases = [entry for entry in cases if entry.get("id") == case]
        if len(cases) != 1:
            raise ValueError("Expected exactly one manifest case named " + case)
    results = []
    for index, entry in enumerate(cases, 1):
        case_id = str(entry.get("id") or "unnamed")
        if isolated:
            entry = dict(entry, reverse_vertex_order=reverse_vertex_order,
                         shuffle_vertex_order=shuffle_vertex_order)
            try:
                report = _isolated_case(cmds, om, regression, entry, manifest_source.parent, index)
            except Exception as exc:
                report = {"passed": False, "failures": ["isolated runner exception: " + str(exc)]}
            finally:
                cmds.file(new=True, force=True)
            report.update(case_id=case_id, isolated=True, reverse_vertex_order=reverse_vertex_order,
                          shuffle_vertex_order=shuffle_vertex_order)
            results.append(report)
            continue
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
    parser.add_argument("--case", help="Run exactly one manifest case by ID.")
    parser.add_argument("--isolated", action="store_true",
                        help="Build in an empty batch scene using only the body mesh and the default studio template.")
    order = parser.add_mutually_exclusive_group()
    order.add_argument("--reverse-vertex-order", action="store_true",
                       help="Reverse vertex IDs on the disposable mesh.")
    order.add_argument("--shuffle-vertex-order", type=int, metavar="SEED",
                       help="Randomly renumber vertices on the disposable mesh using an integer seed.")
    args = parser.parse_args(argv)
    if (args.reverse_vertex_order or args.shuffle_vertex_order is not None) and not args.isolated:
        parser.error("Vertex permutation requires --isolated")
    if args.isolated:
        os.environ["MAYA_SKIP_USERSETUP_PY"] = os.environ["TC_MAYA_OFFLINE_BATCH"] = "1"
        output = _local_path(args.report, Path.cwd())
        if output.suffix.lower() != ".json" or output.exists():
            parser.error("Choose a new local .json file for the isolated report.")
    maya.standalone.initialize(name="python")
    try:
        report = run_manifest(args.manifest, isolated=args.isolated, case=args.case,
                              reverse_vertex_order=args.reverse_vertex_order,
                              shuffle_vertex_order=args.shuffle_vertex_order)
        destination = output if args.isolated else Path(args.report).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x" if args.isolated else "w", encoding="utf-8") as stream:
            stream.write(json.dumps(report, indent=2, sort_keys=True))
        print(json.dumps(report["summary"], sort_keys=True))
        return 0 if report["passed"] else 1
    finally:
        maya.standalone.uninitialize()


if __name__ == "__main__":
    sys.exit(main())
