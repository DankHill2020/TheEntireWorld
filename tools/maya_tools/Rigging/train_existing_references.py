"""Stage approved atlas references for training without modifying the live atlas.
Run in Maya standalone (mayapy), never in an open artist scene.
"""
import argparse
import json
import math
import shutil
import stat
import os
import tempfile
from pathlib import Path

if __package__:
    from . import joint_placement_ml as ml
else:
    import joint_placement_ml as ml

# Explicit review list; related age variants share a holdout family.
NEW_CASES = {
    'studio_john_healthy': 'john_healthy',
    'studio_tay_infant': 'tay',
    'studio_coolaid_rig_default_bind_approved_20261023': 'coolaid',
}
UPDATES = {
    'candidate_mayan_woman': 'studio_mayan_woman_approved_20261024',
    'candidate_tay_toddler': 'studio_tay_toddler_approved_20261024',
    'candidate_lost_soul_kid': 'studio_lost_soul_kid_approved_20261023',
}

def read(path):
    return json.loads(path.read_text(encoding='utf-8'))

def write(path, data):
    path = Path(path)
    if path.exists():
        path.chmod(path.stat().st_mode | stat.S_IWRITE)
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=str(path.parent), delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(data, handle, indent=2, sort_keys=True, allow_nan=False)
        except Exception:
            handle.close()
            temp.unlink()
            raise
    try:
        os.replace(str(temp), str(path))
    finally:
        if temp.exists():
            temp.unlink()


def copy_writable(source, destination):
    result = shutil.copyfile(source, destination)
    path = Path(result)
    path.chmod(path.stat().st_mode | stat.S_IWRITE)
    return result

def progress(done, total, message, busy=False):
    print("ATLAS_PROGRESS " + json.dumps({"done": done, "total": total, "message": message, "busy": busy}), flush=True)


def _preferred_labels(atlas, source, manifest):
    """Honor approved revisions only when the indexed geometry is identical."""
    approved = read(atlas / (source + '.json'))
    if approved.get('case_id') != source or not ml.approved_reference(approved, manifest.get(source)):
        raise ValueError('Unapproved reference: ' + source)
    topology = approved['topology']
    fingerprint = topology.get('connectivity_sha256')
    if not fingerprint or not topology.get('vertices'):
        return approved
    priority = manifest.get(source, {}).get('selection_priority', 0)
    for record in sorted(manifest.values(), key=lambda item: -item.get('selection_priority', 0)):
        if record.get('selection_priority', 0) <= priority:
            break
        if not ml.approved_reference(record):
            continue
        path = atlas / (record['case_id'] + '.json')
        try:
            revision = read(path)
        except (OSError, ValueError) as error:
            print('Skipping unreadable revision', path.name, str(error), flush=True)
            continue
        if not ml.approved_reference(revision, record):
            continue
        revised = revision.get('topology') or {}
        if all(topology.get(key) == revised.get(key)
               for key in ('connectivity_sha256', 'vertex_count', 'face_count', 'vertices')):
            _check_geometry(approved, revision)
            return revision
    return approved


def _check_geometry(approved, fresh):
    """Verify indexed evidence before combining labels and captured features."""
    source = approved['case_id']
    old_t, new_t = approved['topology'], fresh['topology']
    for key in ('vertex_count', 'face_count'):
        if not old_t.get(key) or old_t[key] != new_t.get(key):
            raise ValueError('Topology mismatch: ' + source)
    if old_t.get('connectivity_sha256') and old_t['connectivity_sha256'] != new_t.get('connectivity_sha256'):
        raise ValueError('Connectivity mismatch: ' + source)
    old_v, new_v = old_t['vertices'], new_t['vertices']
    common = set(old_v) & set(new_v)
    if (not old_t.get('connectivity_sha256') and not new_t.get('connectivity_sha256')):
        raise ValueError('Missing connectivity on both captures: ' + source)
    if len(common) < 100 or any(
        not ml.finite_point(old_v[k]) or not ml.finite_point(new_v[k])
        or math.dist(old_v[k], new_v[k]) > 1e-5 for k in common
    ):
        raise ValueError('Geometry differs from approved capture: ' + source)
    for key in ('height', 'width_over_height', 'depth_over_height'):
        if not math.isclose(approved['mesh'][key], fresh['mesh'][key], rel_tol=1e-5, abs_tol=1e-6):
            raise ValueError('Bounds mismatch: ' + source)


def _exact_features(data):
    mesh = data.get('mesh') or {}
    features = mesh.get('profile_features') or []
    return (mesh.get('profile_schema') == ml.SCHEMA_VERSION
            and mesh.get('profile_bins') == ml.PROFILE_BINS
            and len(features) == ml.PROFILE_BINS * ml.FEATURES_PER_BIN
            and all(type(value) in (float, int) and math.isfinite(value) for value in features))


def _frame(bounds):
    height = bounds[4] - bounds[1]
    if not all(map(math.isfinite, bounds)) or height <= 1e-8:
        raise ValueError("Invalid body mesh bounds.")
    origin = ((bounds[0] + bounds[3]) * 0.5, bounds[1], (bounds[2] + bounds[5]) * 0.5)
    return origin, height, {
        "height": height,
        "width_over_height": (bounds[3] - bounds[0]) / height,
        "depth_over_height": (bounds[5] - bounds[2]) / height,
    }


def _verified_features(approved, points, signature, shape_bounds, transform_bounds, stride):
    """Verify every stored sample in its capture frame, then preserve world pivots.

    Legacy captures used the transform bounds, including intermediate shapes.
    Training and inference both use only the evaluated surface today.
    """
    old = approved["topology"]
    samples = old["vertices"]
    if len(points) != signature["vertex_count"] or any(
        not k.isdecimal() or str(int(k)) != k or int(k) >= len(points) for k in samples
    ):
        raise ValueError("Invalid surface indices in approved capture.")
    if any(not math.isfinite(point[axis]) for point in points for axis in range(3)):
        raise ValueError("Non-finite evaluated body geometry.")
    origin, height, metrics = _frame(shape_bounds)
    for frame_name, bounds in (("shape", shape_bounds), ("transform", transform_bounds)):
        start, scale, dimensions = _frame(bounds)
        measured = {
            key: [(points[int(key)][axis] - start[axis]) / scale for axis in range(3)]
            for key in samples
        }
        try:
            _check_geometry(approved, {"mesh": dimensions, "topology": dict(signature, vertices=measured)})
        except ValueError:
            if frame_name == "transform":
                raise
        else:
            break

    def convert(point):
        if not ml.finite_point(point):
            raise ValueError("Invalid normalized label in approved reference.")
        if start == origin and scale == height:
            return point
        return [(start[i] - origin[i] + point[i] * scale) / height for i in range(3)]

    def normalized(point):
        return [(point[i] - origin[i]) / height for i in range(3)]

    mesh = dict(approved["mesh"], **metrics, vertex_count=len(points),
                profile_schema=ml.SCHEMA_VERSION, profile_bins=ml.PROFILE_BINS,
                profile_features=ml._mesh_profile_features(points, shape_bounds, height),
                landmark_vertex_stride=stride, landmark_vertices={
                    str(i): normalized(points[i]) for i in range(0, len(points), stride)
                })
    skeleton = dict(approved["skeleton"], points={
        key: convert(value) for key, value in approved["skeleton"]["points"].items()
    })
    topology = dict(old, vertices={key: convert(value) for key, value in samples.items()})
    verified = dict(approved, mesh=mesh, skeleton=skeleton, topology=topology)
    fresh = dict(verified, topology=dict(topology, **signature, vertices={
        key: normalized(points[int(key)]) for key in samples
    }))
    evidence = {
        "frame": frame_name, "sample_count": len(samples),
        "max_error_over_height": max(math.dist(samples[k], measured[k]) for k in samples),
        "capture_origin": start, "capture_height": scale, "evaluated_origin": origin,
        "evaluated_height": height,
    }
    fresh["geometry_verification"] = evidence
    return verified, fresh


def _capture_approved_features(approved, scene):
    """Import only in an empty batch process. Do not read or fit scene joints."""
    import maya.api.OpenMaya as om
    import maya.cmds as cmds
    from maya_tools.Rigging import joint_placement_reference_builder as builder
    from maya_tools.Rigging import joint_placement_regression_runner as runner

    path = runner._local_path(scene, Path.cwd())
    if path.suffix.lower() not in (".ma", ".mb") or not path.is_file():
        raise ValueError("Expected a local Maya scene: " + str(path))
    runner._require_empty_batch(cmds, om)
    try:
        cmds.file(path.as_posix(), i=True, defaultNamespace=True, executeScriptNodes=False,
                  loadReferenceDepth="none", prompt=False)
        node = approved["mesh"]["node"]
        mesh = runner._resolve_scene_mesh(cmds, node)
        signature = ml.mesh_topology_signature(mesh)
        if not signature:
            raise ValueError("Expected a single evaluated polygon mesh: " + node)
        shapes = cmds.listRelatives(mesh, shapes=True, noIntermediate=True, type="mesh", fullPath=True)
        verified, fresh = _verified_features(
            approved, builder._mesh_points(mesh), signature, cmds.exactWorldBoundingBox(shapes),
            cmds.exactWorldBoundingBox(mesh), builder.MESH_LANDMARK_STRIDE,
        )
        fresh["mesh"]["node"] = mesh
        fresh["source_scene"] = path.as_posix()
        return verified, fresh
    finally:
        cmds.file(new=True, force=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('atlas', type=Path)
    p.add_argument('staging', type=Path)
    p.add_argument('--recapture', action='store_true', help='Open source scenes in standalone to recover exact mesh features; retain approved JSON joint labels.')
    p.add_argument('--approve-new', action='store_true', help='Confirm the three new reference rigs are approved training targets.')
    p.add_argument('--case', action='append', help='Stage only this planned target ID. Repeat for several targets.')
    args = p.parse_args()
    atlas, stage = args.atlas.resolve(), args.staging.resolve()
    if stage.exists() or atlas == stage or atlas in stage.parents:
        raise RuntimeError('Use a new staging directory outside the live atlas.')
    registry = read(atlas / 'training_registry.json')
    manifest_rows = read(atlas / 'manifest.json')['captured']
    manifest = {row['case_id']: row for row in manifest_rows}
    if len({name.casefold() for name in manifest}) != len(manifest_rows):
        raise ValueError('Duplicate reference identifiers in the atlas manifest.')
    records = {r['case_id']: r for r in registry['cases']}
    if len({name.casefold() for name in records}) != len(registry['cases']):
        raise ValueError('Duplicate reference identifiers in the training registry.')
    plan = []
    for old, source in UPDATES.items():
        plan.append((old, source, None))
    if args.approve_new:
        plan.extend((source, source, family) for source, family in NEW_CASES.items())
    if args.case:
        selected = set(args.case)
        unknown = selected.difference(target for target, _, _ in plan)
        if unknown:
            p.error("Not in the selected approval plan: " + ", ".join(sorted(unknown)))
        plan = [item for item in plan if item[0] in selected]
    if not args.recapture:
        for target, source, family in plan:
            try:
                d = _preferred_labels(atlas, source, manifest)
                print(target, '<-', d['case_id'], '|', d.get('source_scene'), '| exact profile:', _exact_features(d))
            except (OSError, ValueError, KeyError, TypeError) as error:
                print('Skipped', source, str(error))
        print('Dry run only. No files changed. Use --recapture in mayapy to stage exact features.')
        return
    total = len(plan)
    progress(0, total, "Initializing Maya standalone", True)
    import maya.standalone
    maya.standalone.initialize(name='python')
    try:
        progress(0, total, "Preparing writable staging copies", True)
        stage.mkdir(parents=True)
        examples = stage / 'training_examples'
        shutil.copytree(atlas / 'training_examples', examples, copy_function=copy_writable)
        for name in ('training_registry.json', 'trained_profile_model.json', 'training_history.json'):
            copy_writable(atlas / name, stage / name)
        raw = stage / 'recaptured'
        raw.mkdir()
        required = set(ml.CORE_JOINTS).union(*ml.REGION_JOINTS.values())
        failures = {}
        results = {}
        for index, (target, source, family) in enumerate(plan):
            progress(index, total, "Capturing " + source)
            try:
                approved = _preferred_labels(atlas, source, manifest)
                if required.difference(approved['skeleton']['points']):
                    raise ValueError('Missing required joints: ' + approved['case_id'])
                if target in records and not ml.approved_reference(records[target]):
                    raise ValueError('Training record is not approved: ' + target)
                if target not in records and not family:
                    raise ValueError('Missing training record: ' + target)
                scene = approved['source_scene']
                example = examples / (target + '.json')
                current = read(example) if example.is_file() and target in records else None
                fresh = None
                if _exact_features(approved):
                    fresh = dict(approved, case_id=target)
                    action = 'approved_features'
                elif current and ml.approved_reference(current, records[target]) and _exact_features(current):
                    try:
                        _check_geometry(approved, current)
                    except ValueError:
                        pass  # Different shape or pose needs new feature extraction.
                    else:
                        fresh = dict(current, topology=dict(current['topology']))
                        action = 'reused_features'
                if fresh is None:
                    if approved['case_id'] != source and not Path(scene).is_file():
                        scene = read(atlas / (source + '.json'))['source_scene']
                    if not Path(scene).is_file():
                        raise RuntimeError('Missing source scene: ' + scene)
                    approved, fresh = _capture_approved_features(approved, scene)
                    fresh["case_id"] = target
                    write(raw / (target + ".json"), fresh)
                    action = 'recaptured'
                _check_geometry(approved, fresh)
                old_t = approved['topology']
                if not old_t.get('connectivity_sha256'):
                    # A recapture can verify the shape but cannot retroactively
                    # prove vertex connectivity of the approved legacy file.
                    fresh['topology'].pop('connectivity_sha256', None)
                    fresh['mesh'].pop('landmark_vertices', None)
                    action += '_profile_only'
                fresh['skeleton'] = approved['skeleton']
                fresh['approved_target_id'] = approved['case_id']
                fresh.pop('adjustment', None)
                if 'adjustment' in approved:
                    fresh['adjustment'] = approved['adjustment']
                # Keep joint-neighbor associations paired with the approved labels.
                fresh['topology']['joint_vertices'] = old_t['joint_vertices']
                fresh['topology']['vertices'] = old_t['vertices']
                fresh['topology']['neighbor_count'] = old_t['neighbor_count']
                record = dict(records.get(target, {'case_id': target, 'family': family, 'status': 'approved'}))
                record['source_scene'] = fresh['source_scene']
                record.pop('adjustment_summary', None)
                if 'adjustment' in approved:
                    record['adjustment_summary'] = ml.adjustment_summary(approved['adjustment'])
                if fresh == current:
                    action = 'unchanged'
                else:
                    write(example, fresh)
                records[target] = record
                results[target] = {'action': action, 'approved_target_id': approved['case_id'],
                                   'geometry_verification': fresh.get("geometry_verification")}
            except Exception as exc:
                failures[source] = str(exc)
                print("Skipped", source, str(exc), flush=True)
            progress(index + 1, total, "Processed " + source + (" (skipped)" if source in failures else ""))
        registry['cases'] = sorted(records.values(), key=lambda r: r['case_id'])
        write(stage / 'training_registry.json', registry)
        write(stage / 'capture_report.json', {'failures': failures, 'results': results})
        progress(total, total, "Training candidate model and evaluating holdouts", True)
        candidate = ml.train_model(examples, stage / 'training_registry.json', stage / 'trained_profile_model.candidate.json')
        regressions = ml.model_regressions(read(stage / 'trained_profile_model.json'), candidate)
        write(stage / 'review.json', {
            'failures': failures, 'regressions': regressions, 'results': results,
            'eligible_for_scene_review': bool(candidate.get('active')) and not failures and not regressions,
        })
        print('Candidate active:', candidate.get('active'), 'Regions:', candidate.get('active_regions'))
        progress(total, total, 'Candidate staged; %d capture(s) skipped' % len(failures))
        print('Staged only. Existing model preserved. Review candidate and run Maya regression before promotion.')
    finally:
        maya.standalone.uninitialize()

if __name__ == '__main__':
    main()
