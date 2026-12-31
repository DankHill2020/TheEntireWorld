"""Scoped closest-surface skin transfer using the existing weight transaction.

Previews create mesh data in memory, never DAG nodes. Physical world-space
triangles avoid nonuniform object-scale distortions in nearest-surface queries.
"""
import hashlib
import json
import math
import time
from array import array

import maya.cmds as cmds
import maya.api.OpenMaya as om

from maya_tools.Rigging import skin_quality as quality


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _indices(path, mesh_fn, vertex_indices):
    if vertex_indices is None:
        from maya_tools.development_context import _selection_context
        entries = _selection_context(cmds)['entries']
        if not entries or any(row['kind'] != 'vertex' or row.get('shape') != path.fullPathName() for row in entries):
            raise ValueError('Select vertices from only the exact target mesh, or supply explicit vertex_indices')
        vertex_indices = sorted({i for row in entries for i in row['indices']})
    if (not isinstance(vertex_indices, (list, tuple)) or not 1 <= len(vertex_indices) <= 2048
            or any(type(i) is not int or not 0 <= i < mesh_fn.numVertices for i in vertex_indices)
            or len(set(vertex_indices)) != len(vertex_indices)):
        raise ValueError('Supply 1-2048 unique valid target vertex indices')
    return sorted(vertex_indices)


def _outside_digest(path, skin_fn, excluded):
    digest = hashlib.sha256()
    count = om.MFnMesh(path).numVertices
    for start in range(0, count, 1024):
        indices = [i for i in range(start, min(count, start + 1024)) if i not in excluded]
        if indices:
            values, _ = skin_fn.getWeights(path, quality.component(indices))
            digest.update(array('d', values).tobytes())
    return digest.hexdigest()


def _structure(node, path, skin, influences):
    state = quality._context_state(node, influences, include_weights=False)
    # Weight edits legitimately move evaluated target vertices. Audit the mesh
    # transform, topology, rig, identities and settings independently instead.
    state.pop('points')
    state.update(shape_uuid=om.MFnDependencyNode(path.node()).uuid().asString(),
                 skin_uuid=(cmds.ls(skin, uuid=True) or [None])[0], matrix=list(path.inclusiveMatrix()))
    return state


def _candidate(source_mesh, target_mesh, vertex_indices, max_influences, max_distance_cm):
    started = time.perf_counter()
    if type(max_influences) is not int or not 1 <= max_influences <= 16:
        raise ValueError('max_influences must be an integer from 1 to 16')
    if type(max_distance_cm) not in (int, float) or not math.isfinite(max_distance_cm) or max_distance_cm <= 0:
        raise ValueError('max_distance_cm must be a finite positive physical distance')
    source, spath, smesh, sskin, sfn = quality.mesh_context(source_mesh)
    target, tpath, tmesh, tskin, tfn = quality.mesh_context(target_mesh)
    if spath.node() == tpath.node() or sskin == tskin:
        raise ValueError('Use distinct source and target meshes with distinct existing skinClusters')
    for mesh in (smesh, tmesh):
        if not 0 < mesh.numVertices <= 200000 or mesh.numFaceVertices > 1000000:
            raise ValueError('Narrow skin transfer to meshes within 200,000 vertices and 1,000,000 face vertices')
    indices = _indices(tpath, tmesh, vertex_indices)
    source_influences = [p.fullPathName() for p in sfn.influenceObjects()]
    target_influences = [p.fullPathName() for p in tfn.influenceObjects()]
    if max(len(source_influences), len(target_influences)) > 256:
        raise ValueError('Use a focused transfer with at most 256 influences per skin')
    inspections = {}
    for mesh in (source, target):
        inspections[mesh] = quality.inspect_skin(mesh, 16)
        if not inspections[mesh]['ok']:
            raise ValueError('Repair invalid existing weights before a scoped transfer: ' + mesh)
    source_fingerprint = quality.context_fingerprint(source, source_influences)
    target_fingerprint = quality.context_fingerprint(target, target_influences)
    counts, connectivity = smesh.getVertices()
    data = om.MFnMeshData().create()
    world_mesh = om.MFnMesh()
    world_object = world_mesh.create(smesh.getPoints(om.MSpace.kWorld), counts, connectivity, parent=data)
    intersector = om.MMeshIntersector(); intersector.create(world_object)
    target_points = tmesh.getPoints(om.MSpace.kWorld)
    samples = []
    for index in indices:
        hit = intersector.getClosestPoint(target_points[index], max_distance_cm)
        if hit is None:
            raise ValueError('Target vertex {} has no source surface within max_distance_cm'.format(index))
        vertices = list(world_mesh.getPolygonTriangleVertices(hit.face, hit.triangle))
        u, v = hit.barycentricCoords
        bary = [float(u), float(v), 1.0 - u - v]
        if any(not math.isfinite(w) or w < -1e-5 or w > 1.00001 for w in bary):
            raise ValueError('Closest-surface interpolation returned invalid coordinates')
        bary = [max(0.0, min(1.0, w)) for w in bary]
        total = sum(bary); bary = [w / total for w in bary]
        samples.append((vertices, bary, (target_points[index] - om.MPoint(hit.point)).length()))
    needed = sorted({i for vertices, _, _ in samples for i in vertices})
    source_weights, width = sfn.getWeights(spath, quality.component(needed))
    offsets = {i: n * width for n, i in enumerate(needed)}
    target_lookup = {name: i for i, name in enumerate(target_influences)}
    previous, target_width = tfn.getWeights(tpath, quality.component(indices))
    locked = [i for i, name in enumerate(target_influences) if cmds.getAttr(name + '.liw')]
    values = []
    for row_index, (vertices, bary, _) in enumerate(samples):
        row = [0.0] * target_width
        for j, name in enumerate(source_influences):
            weight = sum(source_weights[offsets[i] + j] * b for i, b in zip(vertices, bary))
            if name not in target_lookup:
                if weight > 1e-12:
                    raise ValueError('A weighted source influence is absent from the target: ' + name)
            else:
                row[target_lookup[name]] = weight
        if (any(not math.isfinite(w) or w < -1e-8 for w in row) or abs(sum(row) - 1) > 1e-5
                or sum(w > 1e-7 for w in row) > max_influences):
            raise ValueError('Interpolated weights violate the normalization or influence limit; no pruning was applied')
        if any(abs(row[j] - previous[row_index * target_width + j]) > 1e-8 for j in locked):
            raise ValueError('Transfer conflicts with locked target influence weights; locks were preserved')
        values.extend(row)
    candidate_digest = hashlib.sha256(array('d', values).tobytes()).hexdigest()
    context = _digest({'source': source_fingerprint, 'target': target_fingerprint, 'indices': indices,
                       'max_influences': max_influences, 'max_distance_cm': max_distance_cm,
                       'source_identity': inspections[source]['identities'], 'target_identity': inspections[target]['identities'],
                       'candidate_digest': candidate_digest})
    report = {'ok': True, 'read_only': True, 'source_mesh': source, 'target_mesh': target,
              'source_skin': sskin, 'target_skin': tskin, 'vertex_indices': indices,
              'vertices_to_update': len(indices), 'context_fingerprint': context, 'candidate_digest': candidate_digest,
              'influences': target_influences, 'maximum_distance_cm': max(row[2] for row in samples),
              'method': 'world-space closest triangle with barycentric skin interpolation',
              'solver_seconds': time.perf_counter() - started}
    return report, (source_fingerprint, tpath, tskin, tfn, indices, list(previous), values, target_influences)


def preview_selected_skin_transfer(source_mesh, target_mesh, vertex_indices=None, max_influences=16, max_distance_cm=10.0):
    """Preview a scoped update to an existing skin; None means exact selected vertices.

    No bind, influence addition, pruning, unlocking, selection change or weight
    mutation occurs. The preview fingerprint is required by the matching apply.
    """
    result = _candidate(source_mesh, target_mesh, vertex_indices, max_influences, max_distance_cm)[0]
    # Planning freshness compares the native receipt byte-for-byte. Host
    # telemetry is recorded separately so it can't invalidate an unchanged skin.
    result.pop('solver_seconds', None)
    return result


def transfer_selected_skin_weights(source_mesh, target_mesh, expected_context_fingerprint,
                                   vertex_indices=None, max_influences=16, max_distance_cm=10.0):
    """Apply a matching preview as one undoable scoped bulk write, then audit it."""
    if not isinstance(expected_context_fingerprint, str) or not expected_context_fingerprint:
        raise ValueError('A matching reviewed preview fingerprint is required')
    if not cmds.undoInfo(q=True, state=True):
        raise ValueError('Enable Maya Undo before applying selected skin weights')
    report, state = _candidate(source_mesh, target_mesh, vertex_indices, max_influences, max_distance_cm)
    if report['context_fingerprint'] != expected_context_fingerprint:
        raise ValueError('Skin, geometry, rig or selected vertices changed after preview; refresh it')
    source_fingerprint, path, skin, fn, indices, previous, values, influences = state
    outside = _outside_digest(path, fn, set(indices))
    structure = _structure(report['target_mesh'], path, skin, influences)
    selected = cmds.ls(selection=True, long=True) or []; frame = cmds.currentTime(q=True)
    import uuid
    from maya_tools.Rigging.skin_weight_command import apply_weights
    guard = {}
    chunk = 'Tech Connector Selected Skin Transfer ' + uuid.uuid4().hex
    failure = None
    cmds.undoInfo(openChunk=True, chunkName=chunk)
    try:
        apply_weights(skin, path.fullPathName(), indices, values, guard=guard)
        actual, _ = fn.getWeights(path, quality.component(indices))
        if len(actual) != len(values) or any(abs(a - b) > 1e-7 for a, b in zip(actual, values)):
            raise RuntimeError('Selected weight readback differs from the preview')
        if _outside_digest(path, fn, set(indices)) != outside:
            raise RuntimeError('Unselected target weights changed')
        if _structure(report['target_mesh'], path, skin, influences) != structure:
            raise RuntimeError('Target rig, transform, topology, settings or influence locks changed')
        if quality.context_fingerprint(report['source_mesh'], quality.inspect_skin(report['source_mesh'], 16)['influences']) != source_fingerprint:
            raise RuntimeError('Source weights, geometry or rig changed')
        if (cmds.ls(selection=True, long=True) or []) != selected or cmds.currentTime(q=True) != frame:
            raise RuntimeError('Selection or current frame changed')
    except Exception as exc:
        failure = exc
    finally:
        cmds.undoInfo(closeChunk=True)
    if failure:
        if cmds.undoInfo(q=True, undoName=True) == chunk:
            cmds.undo()
        actual, _ = fn.getWeights(path, quality.component(indices))
        if list(actual) != previous or _outside_digest(path, fn, set(indices)) != outside:
            raise RuntimeError('Selected skin transfer failed and exact weight rollback could not be verified') from failure
        guard['rolled_back'] = True
        raise failure
    audit = {'source_mesh': report['source_mesh'], 'target_mesh': report['target_mesh'],
             'indices': indices, 'source_fingerprint': source_fingerprint, 'structure': _digest(structure),
             'outside': outside, 'selected_weights': hashlib.sha256(array('d', actual).tobytes()).hexdigest(),
             'selection': selected, 'frame': frame}
    return {**report, 'read_only': False, 'undoable': True, 'unselected_weights_preserved': True,
            'audit': audit,
            'source_preserved': True, 'rig_and_locks_preserved': True, 'selection_and_frame_preserved': True}


def inspect_selected_skin_transfer(source_mesh, target_mesh, audit):
    """Read exact native rows and invariant hashes after a guarded bulk write."""
    source, _, source_mesh_fn, _, source_fn = quality.mesh_context(source_mesh)
    target, path, mesh, skin, fn = quality.mesh_context(target_mesh)
    if (not isinstance(audit, dict) or source != audit.get('source_mesh')
            or target != audit.get('target_mesh') or source == target):
        raise ValueError('Inspect the exact source and target of the completed transfer')
    indices = _indices(path, mesh, audit.get('indices', []))
    influences = [p.fullPathName() for p in fn.influenceObjects()]
    source_influences = [p.fullPathName() for p in source_fn.influenceObjects()]
    if (max(len(influences), len(source_influences)) > 256 or
            any(not 0 < m.numVertices <= 200000 or m.numFaceVertices > 1000000 for m in (source_mesh_fn, mesh))):
        raise ValueError('Read back only meshes within the skin transfer size and influence limits')
    selected, width = fn.getWeights(path, quality.component(indices))
    checks = {
        'selected_rows_match': width == len(influences) and len(selected) == width * len(indices)
            and hashlib.sha256(array('d', selected).tobytes()).hexdigest() == audit.get('selected_weights'),
        'unselected_rows_preserved': _outside_digest(path, fn, set(indices)) == audit.get('outside'),
        'source_preserved': quality.context_fingerprint(source, source_influences) == audit.get('source_fingerprint'),
        'rig_and_locks_preserved': _digest(_structure(target, path, skin, influences)) == audit.get('structure'),
        'selection_and_frame_preserved': (cmds.ls(selection=True, long=True) or []) == audit.get('selection')
            and cmds.currentTime(q=True) == audit.get('frame'),
    }
    return {'ok': all(checks.values()), 'vertex_indices': indices, **checks}


def _weight_rows(mesh_name, influences, rows):
    """Resolve columns by joint identity, with one component read for all rows."""
    if not rows or not influences or len(rows) * len(influences) > 1000000:
        raise ValueError("Supply a nonempty batch of at most one million weights")
    if any(not isinstance(n, str) or not n or any(c in n for c in "*?[]") for n in [mesh_name, *influences]):
        raise ValueError("Choose exact mesh and influence names")
    node, path, mesh, skin, fn = quality.mesh_context(mesh_name)
    if cmds.referenceQuery(skin, isNodeReferenced=True) or cmds.lockNode(skin, q=True, lock=True)[0]:
        raise ValueError("Choose an editable skinCluster")
    names = [j.fullPathName() for j in fn.influenceObjects()]
    columns = {quality.unique_node(n, "joint"):i for i,n in enumerate(influences)}
    if len(columns) != len(influences) or set(columns) != set(names):
        raise ValueError("Specify each current influence exactly once")
    order = [columns[n] for n in names]
    structure = _structure(node, path, skin, names)
    settings = structure["settings"]
    limit = settings["maxInfluences"] if settings["maintainMaxInfluences"] else len(names)
    indexed = {}
    for row in rows:
        v = row["vertex"]
        values = row["weights"]
        if type(v) is not int or not 0 <= v < mesh.numVertices or v in indexed:
            raise ValueError("Duplicate or invalid vertex ID")
        if (len(values) != len(names) or any(type(x) not in (float,int) or not 0 <= x <= 1 for x in values)
                or abs(math.fsum(values)-1) > 1e-7 or sum(x > 0 for x in values) > limit):
            raise ValueError("Provide normalized full rows within the skin influence limit")
        indexed[v] = [float(values[i]) for i in order]
    ids = sorted(indexed)
    before, width = fn.getWeights(path, quality.component(ids))
    if width != len(names) or len(before) != width * len(ids):
        raise RuntimeError("Unexpected Maya component dimensions")
    after = array('d', (x for v in ids for x in indexed[v]))
    for j in structure["locked"]:
        if any(before[i] != after[i] for i in range(names.index(j),len(after),width)):
            raise ValueError("Cannot change locked influence "+j)
    fingerprint = _digest([structure, ids, hashlib.sha256(array('d',before)).hexdigest(),
                           hashlib.sha256(after).hexdigest()])
    return dict(ok=True, context_fingerprint=fingerprint, vertices=len(ids), influences=names,
                matches=all(abs(a-b)<=1e-7 for a,b in zip(before,after))), skin, path, ids, after


def preview_weight_rows(mesh_name, influences, rows):
    return _weight_rows(mesh_name, influences, rows)[0]


def apply_weight_rows(mesh_name, influences, rows, expected_context_fingerprint):
    from maya_tools.Rigging.skin_weight_command import apply_weights
    result, skin, path, ids, values = _weight_rows(mesh_name, influences, rows)
    if result["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("Skin or supplied rows changed. Preview again.")
    if not result["matches"]:
        if not cmds.undoInfo(q=True, state=True):
            raise RuntimeError("Enable Maya undo before editing weights")
        apply_weights(skin, path.fullPathName(), ids, values, guard={})
    return dict(ok=True, vertices=len(ids), changed=not result["matches"])


def _indexed_transfer(source_mesh, target_mesh):
    if any(not n or any(c in n for c in '*?[]') for n in (source_mesh,target_mesh)):
        raise ValueError('Specify exact source and target meshes')
    src, path, mesh, skin, fn = quality.mesh_context(source_mesh)
    dst, _, target, other, target_fn = quality.mesh_context(target_mesh)
    if skin == other or mesh.numVertices != target.numVertices:
        raise ValueError('Select different skins with identical topology')
    names = [p.fullPathName() for p in fn.influenceObjects()]
    columns = [p.fullPathName() for p in target_fn.influenceObjects()]
    if not set(names) <= set(columns):
        raise ValueError('Target is missing source influences')
    if not 0 < mesh.numVertices <= 200000 or mesh.numVertices * len(columns) > 1000000:
        raise ValueError('Limit index transfer to 200000 vertices and one million weights')
    state = _structure(src, path, skin, names)
    if state['faces'] != quality._context_state(dst, [], False)['faces']:
        raise ValueError('Face connectivity differs. Choose surface transfer instead.')
    values, width = fn.getWeights(path, quality.component(range(mesh.numVertices)))
    lookup = {n:i for i,n in enumerate(names)}
    order = [lookup.get(n) for n in columns]
    rows = [dict(vertex=v, weights=[values[v*width+i] if i is not None else 0.0 for i in order])
            for v in range(mesh.numVertices)]
    result, cluster, dag, ids, weights = _weight_rows(dst, columns, rows)
    result['context_fingerprint'] = _digest([state,result['context_fingerprint']])
    return result, cluster, dag, ids, weights


def preview_index_transfer(source_mesh, target_mesh):
    return _indexed_transfer(source_mesh, target_mesh)[0]


def apply_index_transfer(source_mesh, target_mesh, expected_context_fingerprint):
    from maya_tools.Rigging.skin_weight_command import apply_weights
    result, cluster, dag, ids, weights = _indexed_transfer(source_mesh, target_mesh)
    if result['context_fingerprint'] != expected_context_fingerprint:
        raise ValueError('Indexed transfer context changed. Preview again.')
    if not result['matches']:
        if not cmds.undoInfo(q=True, state=True):
            raise RuntimeError('Enable Maya undo before editing weights')
        apply_weights(cluster, dag.fullPathName(), ids, weights, guard={})
    return dict(ok=True, vertices=len(ids), changed=not result['matches'])
