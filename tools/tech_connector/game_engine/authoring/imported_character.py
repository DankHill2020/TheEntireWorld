"""Garden character fitting, measured pose tests and playback on imported bodies."""
from __future__ import annotations

from copy import deepcopy
import hashlib

import numpy as np

from ..assets.rig_asset_service import RIG_MAPPING_MARKER_SCHEMA
from ..deformation.character_binding import (
    _Surface, _evaluate, _matrix_table, _pack, bind_character, inspect_deformation, inspect_skin_locality,
)
from ..deformation.character_correctives import _edge_strain, corrected_positions, deform_character, fit_correctives
from ..deformation.character_motion import inspect_transition, share_motion_samples
from ..deformation.character_layers import check_layers, posed_layers
from ..deformation.character_junctions import junction_probes, check_junction_motion
from .character_digits import fit_character_digits, finger_test_poses, check_finger_motion
from .character_modules import fit_character_with_modules, limb_motion_probes
from .character_limbs import character_limbs, character_test_poses, match_character_limb, solve_character_pose
from .character_mesh import load_character_mesh


def _geometry_hash(mesh):
    """Guard vertex ordering as well as file identity across importer updates."""
    digest = hashlib.sha256()
    for name, dtype in (("vertices", "<f8"), ("faces", "<i8"), ("render_indices", "<i8"),
                        ("render_faces", "<i8"), ("uvs", "<f8")):
        values = mesh[name]
        if values is not None:
            data = np.asarray(values, dtype=dtype)
            digest.update(str(data.shape).encode("ascii"))
            digest.update(data.tobytes())
    return digest.hexdigest()


def character_fit_from_document(document):
    """Recover the approved pivots without consulting a newer template."""
    metadata = document["capture_metadata"]
    return dict(template_id=metadata["template_id"], family=metadata["family"], slots=document["mapping"],
                digits=metadata.get("digits", {}), modules=metadata.get("modules", []),
                parents={j["name"]: j["parent"] for j in document["joints"]},
                positions={j["name"]: j["position"] for j in document["joints"]})


def _controls(fit, poses, solved):
    """Test a bent IK/FK handoff on every limb, including descendants and twist."""
    controls = [dict(name="FK_" + key, type="fk", target=key) for key in fit["positions"]]
    errors = {}
    for limb, chain in character_limbs(fit).items():
        name = limb + "_bend"
        pose = poses[name]
        ik = match_character_limb(fit, pose, limb, "ik")
        reached = solve_character_pose(fit, ik)
        restored = solve_character_pose(fit, match_character_limb(fit, ik, limb, "fk"))
        errors[limb] = max(float(np.max(np.abs(np.subtract(expected, result["matrices"][joint]))))
                           for result in (reached, restored)
                           for joint, expected in solved[name]["matrices"].items())
        rest = match_character_limb(fit, {}, limb, "ik")["ik"][limb]
        controls.append(dict(name="IK_" + limb, type="ik", limb=limb, blend=0., target=chain[-1],
                             position=rest["target"], rotation=rest["rotation"], pole=rest["pole"],
                             **({"hock": rest["hock"]} if "hock" in rest else {})))
    if max(errors.values()) > 1.e-6:
        raise ValueError("Switching IK/FK changed a limb transform. Check the fitted bend planes.")
    return controls, errors


def _check_limb_motion(surface, points, solution, probes, report):
    """Compare the actual end of a limb and its opposite with rigid tip motion."""
    tip, near, opposite = probes
    delta = np.asarray(solution["matrices"][tip]).reshape(4, 4)
    bind = surface.points[near]
    expected = bind @ delta[:3, :3] + delta[3, :3] - bind
    distance = float(np.linalg.norm(expected))
    if distance < 1.e-9:
        report["issues"].append("stationary_tip")
        return
    progress = float(np.sum((points[near] - bind) * expected)) / distance**2
    leakage = float(np.linalg.norm(points[opposite] - surface.points[opposite])) / distance
    report.update(tip_motion_fraction=progress, opposite_motion_fraction=leakage)
    if not .5 <= progress <= 1.5:
        report["issues"].append("tip_motion_mismatch")
    if leakage > .25:
        report["issues"].append("opposite_limb_moved")


def _test_skin(fit, mesh, document, solved, selected):
    """Measure the composed mesh from the portable data, including all active drivers."""
    surface = _Surface.from_mesh(mesh["vertices"], mesh["faces"])
    names = {name: i for i, name in enumerate(fit["positions"])}
    packed = _pack(document["deformers"][0]["weights"], names, len(surface.points))
    probes = limb_motion_probes(fit, surface.points)
    junctions = junction_probes(fit, surface.points)

    def evaluate(matrices):
        corrected, active = corrected_positions(fit, surface.points, document, matrices)
        return _evaluate(corrected, packed, _matrix_table(names, matrices)), active

    rest, weights = evaluate(solve_character_pose(fit, {})["matrices"])
    if any(weights.values()) or not np.allclose(surface.points, rest, rtol=0., atol=1.e-8):
        raise ValueError("The skin changed its neutral pose.")
    locality = inspect_skin_locality(fit, surface.points, document["deformers"][0]["weights"])
    issues, affected, results = list(locality["issues"]), set(locality["affected_vertices"]), {}
    for key, solution in solved.items():
        points, active = evaluate(solution["matrices"])
        if key == selected:
            display = points.tolist()
        report = surface.measure(points)
        if key in probes:
            _check_limb_motion(surface, points, solution, probes[key], report)
        check_junction_motion(junctions, surface.points, points, solution["matrices"], report)
        check_finger_motion(fit, surface.points, points, key, solution, report)
        report["strain"] = _edge_strain(surface, points)
        motion = inspect_transition(fit, surface, packed, document, solution["matrices"])
        report["transition"] = motion
        if not motion["ok"]:
            affected.update(motion["affected_vertices"])
            report["issues"].append("distorted_between_poses")
        report["corrective_weights"] = {k: v for k, v in active.items() if v}
        _check_solve(report, solution, allow_rest=key == "requested")
        affected.update(report.pop("affected_vertices"))
        issues.extend(f"{issue}:{key}" for issue in report.pop("issues"))
        results[key] = report
    return dict(ok=not issues, poses=results, issues=issues, affected_vertices=sorted(affected), locality=locality,
                distortion_count=sum(row["distortion_count"] for row in results.values()),
                transition_distortions=sum(row["transition"]["distortion_count"] for row in results.values()),
                loss=locality["loss"] + sum(row["loss"] for row in results.values())), display


def _check_solve(report, solution, *, allow_rest):
    """Use the same reach and length checks on previews and saved rigs."""
    issues = report["issues"]
    if allow_rest and not report["moved_vertices"] and _is_rest(solution):
        issues.remove("no_movement")
    report["max_length_error"] = solution["max_length_error"]
    if solution["max_length_error"] > 1.e-6:
        issues.append("bone_length_changed")
    for limb in solution["limbs"].values():
        if limb["clamped"] and limb["blend"] > 0.:
            issues.append("unreachable_target")
        elif limb["blend"] == 1. and limb["target_error"] > 1.e-6:
            issues.append("missed_target")
    report["ok"] = not issues


def _is_rest(solution):
    return np.allclose(list(solution["matrices"].values()), np.eye(4).ravel(), rtol=0., atol=1.e-10)


def _load_layers(project_root, database, source, options):
    ids = options.get("layer_asset_ids", ())
    if not isinstance(ids, (list, tuple)) or any(not isinstance(k, str) or not k.strip() for k in ids):
        raise ValueError("List clothing asset IDs in order from inner to outer.")
    if len(set(ids)) != len(ids) or source in ids:
        raise ValueError("Choose each clothing layer once and keep the body separate.")
    layers = []
    axes = {k: options[k] for k in ("scale", "up_axis", "forward_axis")}
    for key in ids:
        mesh = load_character_mesh(project_root, database, key, **axes)
        mesh.update(asset_id=key, geometry_hash=_geometry_hash(mesh))
        layers.append(mesh)
    return layers


@share_motion_samples()
def preview_character_rig(source_asset_id, family, *, project_root, database, scale=1., up_axis="Y",
                          forward_axis="Z", landmarks=None, weights=None, locked_joints=None,
                          pose=None, repair=True, correctives=True, template_id=None, layer_asset_ids=None,
                          limb_modules=None):
    """Preview an independent rig and retain the exact inputs needed to verify it again."""
    if type(repair) is not bool or type(correctives) is not bool:
        raise ValueError("Use true or false for repair and correctives.")
    if locked_joints is not None and not isinstance(locked_joints, (list, tuple)):
        raise ValueError("List the joint names whose weights must remain fixed.")
    locks = list(locked_joints or ())
    mesh = load_character_mesh(project_root, database, source_asset_id,
                               scale=scale, up_axis=up_axis, forward_axis=forward_axis)
    vertices, faces = mesh["vertices"], mesh["faces"]
    options = dict(scale=scale, up_axis=up_axis, forward_axis=forward_axis, repair=repair,
                   correctives=correctives, locked_joints=locks, landmarks=deepcopy(landmarks),
                   pose=deepcopy(pose), weights=deepcopy(weights))
    if layer_asset_ids is not None:
        options["layer_asset_ids"] = layer_asset_ids
    layers = _load_layers(project_root, database, source_asset_id, options)
    if limb_modules is not None:
        options["limb_modules"] = deepcopy(limb_modules)
    fit = fit_character_with_modules(family, vertices, faces, landmarks=landmarks, template_id=template_id,
                                     limb_modules=limb_modules)
    digits = fit_character_digits(fit, vertices, faces)
    poses = {**character_test_poses(fit), **finger_test_poses(fit)}
    if pose is not None:
        poses["requested"] = deepcopy(pose)
    selected = "requested" if pose is not None else next(iter(poses))
    solved = {k: solve_character_pose(fit, v) for k, v in poses.items()}
    controls, errors = _controls(fit, poses, solved)
    matrices = {k: v["matrices"] for k, v in solved.items() if k != "requested" or not _is_rest(v)}
    skin = bind_character(fit, vertices, faces, matrices, weights=weights, locked_joints=locks, repair=repair)
    targets, drivers, trials = [], [], []
    if correctives:
        targets, drivers, trials = fit_correctives(fit, vertices, faces, skin["weights"], matrices, locks)
    metadata = dict(native_character=source_asset_id, digits=digits, family=family, template_id=fit["template_id"],
                    source_hash=mesh["source_hash"], geometry_hash=_geometry_hash(mesh), options=options)
    if fit.get("modules"):
        metadata["modules"] = fit["modules"]
    document = dict(
        schema="tech_connector.rig_interchange.v1", name=mesh["name"] + "_Rig",
        capture_metadata=metadata, root_node=next(k for k, parent in fit["parents"].items() if not parent),
        joints=fit["joints"], controls=controls, mapping=fit["slots"],
        rig_mapping_identity=dict(schema=RIG_MAPPING_MARKER_SCHEMA, template_id=fit["template_id"]),
        base_mesh_asset_id=source_asset_id, vertex_count=len(vertices),
        axis_conventions=dict(up="Y", forward="Z", units="metres"),
        deformers=[dict(type="skin", name="BodySkin", vertex_count=len(vertices), weights=skin["weights"])],
        deformer_evaluation_order=["BodySkin"], blend_shapes=targets, pose_space_deformers=drivers,
        blend_shape_evaluation_order=[t["target_id"] for t in targets],
        test_poses=[dict(name=k, pose=v) for k, v in poses.items()])
    after, display = _test_skin(fit, mesh, document, solved, selected)
    document["measurements"] = dict(ik_fk_switch_error=errors, poses=after["poses"])
    warnings = list(fit["warnings"])
    cleanup = mesh["cleanup"]
    removed = cleanup["zero_area_faces"] + cleanup["duplicate_faces"]
    if removed or cleanup["unused_vertices"]:
        warnings.append(f"Rig copy omitted {removed} redundant triangles and "
                        f"{cleanup['unused_vertices']} unused vertices. Source unchanged.")
    if cleanup["winding_conflicts"]:
        warnings.append(f"Check face orientation at {cleanup['winding_conflicts']} edges before export.")
    if cleanup["components"] > 1 and not fit.get("modules"):
        warnings.append(f"Found {cleanup['components']} separate surfaces. Check body parts and garment layers.")
    checks, changes = [], []
    if layers:
        checks, changes = check_layers(fit, mesh, layers, document, solved, bind=True,
                                       repair=repair and correctives)
        for check in checks:
            if check["issues"]:
                warnings.append(f"Check the fit and order of {check['name']} in " + ", ".join(check["issues"]))
    if digits["unresolved"]:
        warnings.append("No separate finger chains measured on " + ", ".join(digits["unresolved"]) +
                        ". Those hands use wrist weights only.")
    warnings.extend(w for s in solved.values() for w in s["warnings"])
    if not after["ok"]:
        warnings.extend(skin["warnings"])
        warnings.extend(after["issues"])
    placement = dict(ok=not fit["uncertain_joints"], review_joints=list(fit["uncertain_joints"]),
                     wrist_only=list(digits["unresolved"]), coupled_fingers=digits.get("coupled", {}))
    return dict(ok=after["ok"] and placement["ok"] and all(c["ok"] for c in checks),
                placement=placement, cleanup=cleanup, source_asset_id=source_asset_id,
                layers=layers, layer_checks=checks,
                fit=fit, document=document, vertices=vertices, faces=faces, posed_vertices=display,
                pose_name=selected, test_poses=poses, before=skin["before"], after_skin=skin["after"],
                after=after, warnings=list(dict.fromkeys(warnings)), repairs=skin["repairs"] + trials + changes)


def verify_character_rig(project_root, database, source_id, document):
    """No caller-supplied pass flag authorizes a changed or untested rig."""
    from ..assets.asset_batch_readback import _bytes

    metadata = document["capture_metadata"]
    if source_id != metadata["native_character"]:
        raise ValueError("Select the original mesh for this character rig.")
    expected = preview_character_rig(source_id, metadata["family"], project_root=project_root,
                                     database=database, template_id=metadata["template_id"], **metadata["options"])
    if not expected["ok"]:
        raise ValueError("Resolve the character fit and pose warnings before saving: " + ", ".join(expected["warnings"]))
    if _bytes(expected["document"]) != _bytes(document):
        raise ValueError("The source, skeleton or deformation changed. Preview this character again.")


def load_saved_character(api, rig_definition_asset_id):
    document = api.export_rig_document(rig_definition_asset_id)
    metadata = document.get("capture_metadata", {})
    source = metadata.get("native_character")
    if not source or document.get("base_mesh_asset_id") != source:
        raise ValueError("Choose a saved imported character rig.")
    options = metadata["options"]
    mesh = load_character_mesh(api.project_root, api.database, source,
                               **{k: options[k] for k in ("scale", "up_axis", "forward_axis")})
    if mesh["source_hash"] != metadata["source_hash"] or _geometry_hash(mesh) != metadata["geometry_hash"]:
        raise ValueError("The source body changed. Review the fit and skin again.")
    if len(mesh["vertices"]) != document["deformers"][0]["vertex_count"]:
        raise ValueError("The saved skin no longer matches the body topology.")
    layers = mesh["layers"] = _load_layers(api.project_root, api.database, source, options)
    if len(document["deformers"]) != 1 + len(layers):
        raise ValueError("Restore the original clothing layers before playback.")
    for layer, record in zip(layers, document["deformers"][1:]):
        if (record.get("layer_asset_id") != layer["asset_id"] or record["source_hash"] != layer["source_hash"]
                or record["geometry_hash"] != layer["geometry_hash"] or record["vertex_count"] != len(layer["vertices"])):
            raise ValueError("A clothing layer changed. Review the fit and skin again.")
    return document, mesh


def evaluate_character_pose(api, asset_id, pose):
    document, mesh = load_saved_character(api, asset_id)
    fit = character_fit_from_document(document)
    result = solve_character_pose(fit, pose)
    points, weights = deform_character(fit, mesh["vertices"], document, result["matrices"])
    metrics = inspect_deformation(mesh["vertices"], mesh["faces"], points)
    _check_solve(metrics, result, allow_rest=True)
    if mesh["layers"]:
        checks, _ = check_layers(fit, mesh, mesh["layers"], document, {"requested": result})
        metrics["layers"] = {c["name"]: c["after"]["requested"] for c in checks}
        metrics["issues"].extend("garment_deformation:" + c["name"] for c in checks if not c["ok"])
        metrics["ok"] = not metrics["issues"]
    return dict(positions=result["positions"], matrices=result["matrices"], limbs=result["limbs"],
                max_length_error=result["max_length_error"], warnings=result["warnings"],
                posed_layers=[p.tolist() for p in posed_layers(fit, mesh["layers"], document, result["matrices"])],
                posed_vertices=points.tolist(), corrective_weights=weights, metrics=metrics)


@share_motion_samples()
def export_character_glb(api, asset_id):
    """Expand UV seams after skinning so coincident corners have identical deformation."""
    from .character_exchange import character_glb_bytes

    document, mesh = load_saved_character(api, asset_id)
    fit = character_fit_from_document(document)
    tests = {row["name"]: row["pose"] for row in document["test_poses"]}
    expected = character_test_poses(fit).keys() | finger_test_poses(fit).keys()
    if len(tests) != len(document["test_poses"]) or not expected <= tests.keys():
        raise ValueError("Restore the complete character pose test set before export.")
    solved = {k: solve_character_pose(fit, pose) for k, pose in tests.items()}
    report, _ = _test_skin(fit, mesh, document, solved, next(iter(solved)))
    if not report["ok"]:
        raise ValueError("Saved skin failed its pose tests: " + ", ".join(report["issues"]))
    if mesh["layers"]:
        checks, _ = check_layers(fit, mesh, mesh["layers"], document, solved)
        for check in checks:
            if check["issues"]:
                raise ValueError(f"Saved layer {check['name']} failed in " + ", ".join(check["issues"]))
    for index, surface in enumerate([mesh, *mesh["layers"]]):
        skin = document["deformers"][index]
        _expand_seams(surface, skin, skin if index else document)
        surface["name"] = skin["name"]
    document["vertex_count"] = len(mesh["vertices"])
    return character_glb_bytes(document, mesh["vertices"], mesh["faces"], uvs=mesh["uvs"], layers=mesh["layers"])


def _expand_seams(surface, skin, shapes):
    if surface["uvs"] is None:
        return
    indices = surface["render_indices"]
    surface["vertices"] = [surface["vertices"][i] for i in indices]
    surface["faces"] = surface["render_faces"]
    skin["weights"] = [skin["weights"][i] for i in indices]
    skin["vertex_count"] = len(indices)
    for shape in shapes.get("blend_shapes", ()):
        for frame in shape["frames"]:
            deltas = frame["deltas"]
            frame["deltas"] = {str(i): deltas[str(k)] for i, k in enumerate(indices) if str(k) in deltas}
