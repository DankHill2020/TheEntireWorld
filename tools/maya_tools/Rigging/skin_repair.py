"""Bounded local weight repair judged by actual, restoring Maya pose tests."""
from __future__ import annotations

from array import array
from collections import OrderedDict
from contextlib import contextmanager
from copy import deepcopy
from threading import Lock
import hashlib
import json
import math
import time

import maya.cmds as cmds
import maya.api.OpenMaya as om

from maya_tools.Rigging import skin_quality as quality


# Keep pre-commit candidates in the Maya process. A missing candidate after a
# host restart must be reconciled, never reproduced by rerunning a pose test.
_REPAIR_TARGETS = OrderedDict()
_REPAIR_LOCK = Lock()


@contextmanager
def _repair_session():
    """Maya callbacks must not treat temporary weights as committed state."""
    if not _REPAIR_LOCK.acquire(blocking=False):
        raise RuntimeError('A Maya skin repair or inspection is already in progress')
    try:
        yield
    finally:
        _REPAIR_LOCK.release()


def _repair_key(mesh_name, poses, fingerprint, vertices, max_influences,
                stretch, collapse, movement, require_all):
    request = (mesh_name, poses, fingerprint, vertices, max_influences, float(stretch),
               float(collapse), float(movement), require_all)
    return hashlib.sha256(json.dumps(request, sort_keys=True, allow_nan=False).encode()).digest()


def inspect_pose_repair(mesh_name, poses, expected_context_fingerprint, vertex_indices=None,
                        max_influences=8, max_edge_stretch=3.0, max_collapsed_fraction=.02,
                        min_movement=.0001, require_all_poses_pass=True, check_intersections=False) -> dict:
    """Check all live weights and the evaluated pose against the independently sampled trial."""
    with _repair_session():
        key = _repair_key(mesh_name, poses, expected_context_fingerprint, vertex_indices, max_influences,
                          max_edge_stretch, max_collapsed_fraction, min_movement, require_all_poses_pass)
        target = _REPAIR_TARGETS.get(key)
        if target is None:
            raise ValueError("The measured candidate is unavailable for this exact request")
        result = _compare_repair(mesh_name, max_influences, target)
        if _REPAIR_TARGETS.get(key) is not target:
            raise RuntimeError("Repair evidence changed during inspection")
        return result


def _compare_repair(mesh_name, max_influences, target):
    def observe():
        skin = quality.inspect_skin(mesh_name, max_influences)
        identity = deepcopy(skin["identities"])
        weights = skin["weight_fingerprint"]
        pose = quality._context_fingerprint(mesh_name, skin["influences"], include_weights=False)
        return identity, weights, pose

    observed = observe()
    if observed != observe():
        raise RuntimeError("Maya skin or geometry changed during repair inspection")
    return {"same_binding": observed[0] == target[0],
            "all_weights_match": observed[1] == target[1],
            "evaluated_geometry_matches": observed[2] == target[2]}


def _remember_repair(key, target):
    previous = _REPAIR_TARGETS.copy()
    try:
        _REPAIR_TARGETS[key] = target
        _REPAIR_TARGETS.move_to_end(key)
        while len(_REPAIR_TARGETS) > 16:
            _REPAIR_TARGETS.popitem(last=False)
    except BaseException:
        _REPAIR_TARGETS.clear()
        _REPAIR_TARGETS.update(previous)
        raise


def _score(report):
    return sum(p['deformation_error'] for p in report['poses'])


def _crossings(pose):
    return {tuple(pair) for pair in pose.get("intersections", {}).get("triangle_pairs", [])}


def _not_worse(candidate, baseline):
    if len(candidate['poses']) != len(baseline['poses']) or not candidate['poses']:
        return False
    return all(a['name'] == b['name'] and a['finite'] and a['deformation_error'] <= b['deformation_error'] + 1e-8
               and _crossings(a) <= _crossings(b)
               and a['deformation_error'] - len(_crossings(a)) <= b['deformation_error'] - len(_crossings(b)) + 1.e-8
               and a['max_edge_stretch'] <= b['max_edge_stretch'] + 1e-6
               and a['collapsed_edge_fraction'] <= b['collapsed_edge_fraction'] + 1e-8
               and a['moved_vertices'] >= b['moved_vertices'] * .9
               and a['max_displacement'] >= b['max_displacement'] * .9
               for a, b in zip(candidate['poses'], baseline['poses']))


class _WeightTrial(quality._SkinBinding):
    """Restore only weight rows this trial still owns on the original binding."""

    def __init__(self, node, path, mesh, skin, cluster):
        super().__init__(node, path, mesh, skin, cluster)
        self.frame = cmds.currentTime(q=True)

    def fingerprint(self, source, poses, vertices, limit, options):
        # The scene digest alone cannot distinguish a replacement deformer,
        # another requested pose or a different edit selection.
        identity = [(handle.hashCode(), om.MFnDependencyNode(handle.object()).uuid().asString())
                    for handle in self.handles]
        request = [source, identity, self.path, self.skin, self.frame, poses, vertices, limit, options]
        return hashlib.sha256(json.dumps(request, sort_keys=True, allow_nan=False).encode()).hexdigest()

    def watch(self, vertices, original, *, protect_outside=False):
        self.vertices = list(vertices)
        self.original = self.expected = original
        self.pending = None
        # A preview or commit evaluates deformation of the whole mesh.
        # Native undo/redo still owns only the originally edited rows.
        self.protected = self.weight_digest(self.vertices) if protect_outside else None

    def _check_protected(self):
        if self.protected is not None and self.weight_digest(self.vertices) != self.protected:
            raise RuntimeError('A protected skin weight changed during candidate evaluation')

    def _read(self):
        selection = quality.component(self.vertices)
        previous = None
        for _ in range(2):
            path, cluster = self.binding()
            values, width = cluster.getWeights(path, selection)
            if width != len(self.influences) or len(values) != len(self.original):
                raise RuntimeError('The selected skin weight dimensions changed')
            current = array('d', values)
            if previous is not None and current != previous:
                raise RuntimeError('Selected skin weights changed during native readback')
            previous = current
        path, cluster = self.binding()
        return path, cluster, current

    def verify(self):
        self._check_protected()
        path, cluster, current = self._read()
        if cmds.currentTime(q=True) != self.frame:
            raise RuntimeError('Maya frame changed during the weight trial')
        if current != self.expected:
            raise RuntimeError('Selected skin weights changed or differ from the requested values')
        return path, cluster

    def write(self, values, *, guard=None):
        if len(values) != len(self.original) or not all(math.isfinite(v) for v in values):
            raise ValueError('Expected complete finite skin weight rows')
        if guard is not None:
            from maya_tools.Rigging.skin_weight_command import apply_weights

        if guard is None:
            selection = quality.component(self.vertices)
            indices = om.MIntArray(range(len(self.influences)))
            weights = om.MDoubleArray(values)
        path, cluster = self.verify()
        # The native setter can throw after writing some or all rows. Keep
        # both possibilities until a fresh read confirms the entire batch.
        if guard is None:
            self.pending = values
            cluster.setWeights(path, selection, indices, weights, False, False)
        else:
            # The plugin owns its writes through its own post-dispatch check.
            # Only a confirmed handoff authorizes this outer scope to restore.
            apply_weights(self.skin, self.path, self.vertices, values, guard=guard)
            self.pending = values
        if self._read()[2] != values or cmds.currentTime(q=True) != self.frame:
            raise RuntimeError('Skin weight readback or current frame differs from the request')
        self.expected, self.pending = values, None
        self._check_protected()

    def restore(self):
        if self.expected is self.original and self.pending is None:
            return
        path, cluster, current = self._read()
        ids, previous = [], array('d')
        width = len(self.influences)
        for index, vertex in enumerate(self.vertices):
            row = slice(index * width, (index + 1) * width)
            actual = current[row]
            if actual == self.original[row]:
                continue
            if actual == self.expected[row] or (self.pending is not None and actual == self.pending[row]):
                ids.append(vertex)
                previous.extend(self.original[row])
        if ids:
            cluster.setWeights(path, quality.component(ids), om.MIntArray(range(width)),
                               om.MDoubleArray(previous), False, False)
        self.expected, self.pending = self.original, None
        # Unknown row contents are left untouched and block completion.
        self.verify()


def _prepare(mesh_name, poses, vertex_indices=None, max_influences=8,
             max_edge_stretch=3.0, max_collapsed_fraction=.02, min_movement=.0001, *, capture_target=False, check_intersections=False):
    started=time.perf_counter()
    if type(max_influences) is not int or not 1 <= max_influences <= 16:
        raise ValueError('max_influences must be an integer from 1 to 16')
    node,path,fn,skin,sfn=quality.mesh_context(mesh_name)
    trial = _WeightTrial(node, path, fn, skin, sfn)
    influences = trial.influences
    options=dict(max_edge_stretch=max_edge_stretch,
                 max_collapsed_fraction=max_collapsed_fraction,min_movement=min_movement)
    if type(check_intersections) is not bool:
        raise ValueError("check_intersections must be a Boolean")
    if check_intersections:
        options["check_intersections"] = True
    # Check the full skin at the transaction boundaries and the exact
    # scoped rows before and after every temporary write and pose evaluation.
    baseline=quality.test_skin_poses(node,poses,**options)
    source = baseline['source_fingerprint']
    trial.binding()
    fingerprint = trial.fingerprint(source, poses, vertex_indices, max_influences, options)
    detected=sorted({v for p in baseline['poses'] for v in p['worst_vertices']})
    vertices=detected if vertex_indices is None else list(vertex_indices)
    if any(type(v) is not int or not 0 <= v < fn.numVertices for v in vertices) or len(vertices)!=len(set(vertices)):
        raise ValueError('vertex_indices must contain unique existing vertex numbers')
    if len(vertices)>2048:
        raise ValueError('Narrow each local repair to at most 2048 vertices')
    # Maya canonicalizes sparse components. Keep every flat row aligned to
    # its vertex even when the caller supplies an unsorted selection.
    vertices.sort()
    result={'ok':True,'mesh':node,'skin_cluster':skin,'context_fingerprint':fingerprint,
            'baseline':baseline,'candidate':baseline,'candidate_available':False,
            'vertices_considered':len(vertices),'vertices_changed':0,'candidate_trials':0,
            'scope':'Local topology weight interpolation; geometric pose checks do not prove anatomical quality',
            'read_only':False,'restored':True}
    if not vertices or _score(baseline)<=1e-10:
        result.update(reason='No measured repairable distortion in the supplied poses',compute_ms=round((time.perf_counter()-started)*1000,3))
        return result,None
    neighbors={}
    iterator=om.MItMeshVertex(path)
    for v in vertices:
        iterator.setIndex(v);neighbors[v]=list(iterator.getConnectedVertices())
    # A patch may contain adjacent bad vertices. Search two topology rings for
    # stable boundary weights rather than averaging those defects into each other.
    suspected=set(detected)
    supports={}
    for v in vertices:
        ring=set(neighbors[v])
        if not ring-suspected:
            for n in list(ring):
                iterator.setIndex(n);ring.update(iterator.getConnectedVertices())
        supports[v]=sorted(ring-suspected-{v})
    neighborhood=sorted(set(vertices).union(*(set(x) for x in supports.values())))
    if len(neighborhood)*len(influences)>quality.MAX_WEIGHT_VALUES:
        raise ValueError('The local neighborhood exceeds the bounded weight-memory budget')
    dense,count=sfn.getWeights(path,quality.component(neighborhood))
    if not count or count != len(influences) or len(dense) != count * len(neighborhood):
        raise RuntimeError('Repair neighborhood does not match the skin binding')
    rows={v:[dense[k*count+i] for i in range(count)] for k,v in enumerate(neighborhood)}
    if any(not math.isfinite(w) or w < 0 for row in rows.values() for w in row):
        raise ValueError('Resolve nonfinite/negative weights before deformation repair')
    locked = {i for i, is_locked in enumerate(trial.locks) if is_locked}
    original=array('d',(w for v in vertices for w in rows[v]))
    best=None;best_score=_score(baseline);trials=[]
    trial.watch(vertices, original, protect_outside=True)

    def constrained(v, strength):
        old=rows[v];adjacent=[rows[n] for n in supports[v]]
        if not adjacent:return list(old)
        target=[sum(row[i] for row in adjacent)/len(adjacent) for i in range(count)]
        blend=[(1-strength)*old[i]+strength*target[i] for i in range(count)]
        fixed=sum(old[i] for i in locked);slots=max_influences-sum(old[i]>1e-7 for i in locked)
        if fixed>1+1e-6 or slots<0:raise ValueError('Locked weights conflict with normalization/influence limit')
        chosen=sorted(set(range(count))-locked,key=lambda i:(-blend[i],i))[:slots]
        total=sum(blend[i] for i in chosen)
        if total<=0 and fixed<1-1e-8:raise ValueError('No unlocked influence can fill the remaining weight')
        return [old[i] if i in locked else blend[i]*max(0,1-fixed)/total if i in chosen and total else 0.0 for i in range(count)]

    if quality.context_fingerprint(node, influences) != source:
        raise ValueError('Skin or pose changed while preparing the weight candidates')
    undo = cmds.undoInfo(q=True, state=True)
    try:
        if undo:
            cmds.undoInfo(stateWithoutFlush=False)
        for strength in (.25,.5,.75,1.0):
            if cmds.undoInfo(q=True, state=True):
                raise RuntimeError('Undo state changed during weight evaluation')
            values=array('d',(w for v in vertices for w in constrained(v,strength)))
            trial.write(values)
            candidate=quality._test_skin_poses(node,poses,verify_weights=False,**options)
            trial.verify()
            score = _score(candidate)
            accepted = values != original and _not_worse(candidate, baseline) and score < best_score - 1e-8
            trials.append({'strength':strength,'score':score,'eligible':accepted})
            if accepted:
                best_score=score;best=values;result['candidate']=candidate
                if capture_target:
                    # Independently measure the full temporary skin, including protected vertices.
                    # Retain only digests and immutable IDs, not mesh arrays or Maya handles.
                    observed = quality.inspect_skin(node, max_influences)
                    measured = (observed["identities"], observed["weight_fingerprint"],
                                candidate["source_fingerprint"])
                if candidate['ok'] and score<=1e-10:break
    finally:
        try:
            trial.restore()
        finally:
            if undo and not cmds.undoInfo(q=True, state=True):
                cmds.undoInfo(stateWithoutFlush=True)
        if cmds.undoInfo(q=True, state=True) != undo or quality.context_fingerprint(node, influences) != source:
            raise RuntimeError('Weight-repair preview restoration was incomplete')
        trial.verify()
    result.update(candidate_available=best is not None,candidate_trials=len(trials),trials=trials,
                  baseline_error=_score(baseline),candidate_error=best_score,
                  compute_ms=round((time.perf_counter()-started)*1000,3))
    if best is None:
        result['reason']='No candidate improved every supplied pose without a geometric regression'
        return result,None
    changed=[v for k,v in enumerate(vertices) if any(abs(best[k*count+i]-rows[v][i])>1e-8 for i in range(count))]
    result.update(vertices_changed=len(changed),candidate_fingerprint=hashlib.sha256(best.tobytes()).hexdigest(),
                  remaining_failed_poses=[p['name'] for p in result['candidate']['poses'] if not p['passed']])
    return result, dict(trial=trial, values=best, measured=measured if capture_target else None)


def preview_skin_repair(mesh_name, poses, vertex_indices=None, max_influences=8,
                        max_edge_stretch=3.0,max_collapsed_fraction=.02,min_movement=.0001,check_intersections=False):
    """Temporarily evaluate four local candidates, then restore exact original weights."""
    with _repair_session():
        return _prepare(mesh_name, deepcopy(poses), deepcopy(vertex_indices), max_influences,
                        max_edge_stretch, max_collapsed_fraction, min_movement,
                        check_intersections=check_intersections)[0]


def repair_skin_from_poses(mesh_name, poses, expected_context_fingerprint,
                           vertex_indices=None,max_influences=8,max_edge_stretch=3.0,
                           max_collapsed_fraction=.02,min_movement=.0001,require_all_poses_pass=True,
                           check_intersections=False):
    """Apply only a fresh, independently verified improvement as one native undo step."""
    with _repair_session():
        return _apply_repair(mesh_name, deepcopy(poses), expected_context_fingerprint, deepcopy(vertex_indices),
                             max_influences, max_edge_stretch, max_collapsed_fraction,
                             min_movement, require_all_poses_pass, check_intersections)


def _apply_repair(mesh_name, poses, expected_context_fingerprint, vertex_indices, max_influences,
                  max_edge_stretch, max_collapsed_fraction, min_movement, require_all_poses_pass, check_intersections=False):
    if not isinstance(expected_context_fingerprint,str) or not expected_context_fingerprint:
        raise ValueError('A reviewed preview context fingerprint is required')
    if type(require_all_poses_pass) is not bool:
        raise ValueError('require_all_poses_pass must be a Boolean')
    if not cmds.undoInfo(q=True,state=True):raise ValueError('Enable Maya Undo before applying a repair')
    trial = _WeightTrial(*quality.mesh_context(mesh_name))
    node, influences = trial.node, trial.influences
    options = dict(max_edge_stretch=max_edge_stretch, max_collapsed_fraction=max_collapsed_fraction,
                   min_movement=min_movement)
    if type(check_intersections) is not bool:
        raise ValueError("check_intersections must be a Boolean")
    if check_intersections:
        options["check_intersections"] = True
    source = quality.context_fingerprint(node, influences)
    if trial.fingerprint(source, poses, vertex_indices, max_influences, options) != expected_context_fingerprint:
        raise ValueError('Skin/geometry/rig context or request changed after preview; refresh the repair preview')
    preview, plan = _prepare(node, poses, vertex_indices, max_influences, **options, capture_target=True)
    if preview['context_fingerprint'] != expected_context_fingerprint:
        raise ValueError('Skin repair context changed while rechecking the preview')
    if plan is None:
        return dict(preview, ok=False, applied=False, read_only=False)
    if require_all_poses_pass and preview['remaining_failed_poses']:
        return dict(preview, ok=False, applied=False, read_only=False,
                    reason='Candidate improved but did not pass every supplied pose')
    key = _repair_key(mesh_name, poses, expected_context_fingerprint, vertex_indices, max_influences,
                      max_edge_stretch, max_collapsed_fraction, min_movement, require_all_poses_pass)
    trial = plan['trial']
    guard = {}
    if not cmds.undoInfo(q=True, state=True) or quality.context_fingerprint(node, influences) != source:
        raise ValueError('Skin or undo state changed before applying the repair')
    try:
        # The native weight command is already a single undoable step.
        trial.write(plan['values'], guard=guard)
        verified = quality.test_skin_poses(node, poses, **options)
        if require_all_poses_pass and not all(p["passed"] for p in verified["poses"]):
            raise RuntimeError("Some poses failed after the final weight application")
        if not _not_worse(verified, preview['baseline']) or _score(verified) >= _score(preview['baseline']) - 1e-8:
            raise RuntimeError('Applied repair did not independently improve every supplied pose')
        observed = _compare_repair(mesh_name, max_influences, plan['measured'])
        if not all(observed.values()):
            raise RuntimeError('Live binding, full weights or evaluated geometry differ from the measured trial')
        trial.verify()
        _remember_repair(key, plan['measured'])
    except BaseException:
        # Never invoke global undo: a callback may have queued another edit.
        guard['rolled_back'] = True
        trial.restore()
        if quality.context_fingerprint(node, influences) != source:
            raise RuntimeError('Repair failed and exact restoration could not be verified')
        raise
    preview['restored'] = False
    return dict(preview,applied=True,read_only=False,verification=verified,undoable=True)


def plan_ring_weights(faces, center_joints, inner_ring, main_joint, steps=2, outer_steps=None):
    """Plan symmetric falloff on clean concentric quad rings without editing Maya."""
    if outer_steps is None: outer_steps=steps
    if any(type(n) is not int or not 1<=n<=64 for n in (steps,outer_steps)) or not main_joint:
        raise ValueError("Provide a positive ring distance and main influence")
    center = set(center_joints)
    inner = set(inner_ring)
    if (len(center)<3 or len(center)!=len(inner) or center & inner or
            len(set(center_joints.values()))!=len(center) or main_joint in center_joints.values()
            or not all(center_joints.values())):
        raise ValueError("Provide separate matching rings and unique eyelid influences")
    edges = {}
    nonquad = set()
    for face in faces:
        if len(face)!=4 or len(set(face))!=4:
            nonquad.update(face)
            continue
        for a,b in zip(face,face[1:]+face[:1]):
            for x,y in ((a,b),(b,a)):
                adj=edges.setdefault(x,{})
                adj[y]=adj.get(y,0)+1
    def ring(vertices):
        around={v:set(edges.get(v,{})) & vertices for v in vertices}
        if any(len(ns)!=2 for ns in around.values()):
            raise ValueError("Expected a closed ring without forks")
        remaining=set(vertices)
        stack=[next(iter(vertices))]
        while stack:
            v=stack.pop()
            if v in remaining:
                remaining.remove(v)
                stack.extend(around[v])
        if remaining:
            raise ValueError("Disconnected loops")
        return around
    base=ring(center)
    rows={v:{joint:1.0} for v,joint in center_joints.items()}
    seen=set(center)
    for inward in (True,False):
        previous={}
        current={v:v for v in center}
        depth=steps if inward else outer_steps
        for distance in range(1,depth+1):
            local=ring(set(current.values()))
            following={}
            for root,v in current.items():
                adj=edges[v]
                if v in nonquad or len(adj)!=4 or any(count!=2 for count in adj.values()):
                    raise ValueError("Ambiguous pole, seam or non-quad in falloff")
                choices=set(adj)-local[v]
                if distance==1:
                    choices=choices & inner if inward else choices-inner
                else:
                    choices.discard(previous[root])
                if len(choices)!=1 or choices & seen:
                    raise ValueError("Ambiguous or overlapping radial branch")
                dest=choices.pop()
                following[root]=dest
                seen.add(dest)
                alpha=distance/depth
                rows[dest]={center_joints[root]:1-alpha,main_joint:alpha}
            adjacent=ring(set(following.values()))
            if any(adjacent[following[v]]!={following[n] for n in base[v]} for v in center):
                raise ValueError("Branch order changed across rings")
            previous,current=current,following
    return rows


def _ring_plan(mesh_name, center_joints, inner_ring, main_joint, steps, outer_steps=None):
    node,path,fn,skin,sfn=quality.mesh_context(mesh_name)
    order=[p.fullPathName() for p in sfn.influenceObjects()]
    if any(cmds.getAttr(j+'.liw') for j in order) or cmds.referenceQuery(skin,isNodeReferenced=True):
        raise ValueError('Resolve locked influences or referenced skin before weighting')
    if cmds.getAttr(skin+'.maintainMaxInfluences') and cmds.getAttr(skin+'.maxInfluences')<2:
        raise ValueError('Ring blending requires two available influences')
    centers={int(i):quality.unique_node(j,'joint') for i,j in center_joints.items()}
    main=quality.unique_node(main_joint,'joint')
    if len(centers)!=len(center_joints) or not set([main,*centers.values()]).issubset(order):
        raise ValueError('Choose distinct vertices and existing skin influences')
    if len(inner_ring)!=len(set(inner_ring)) or any(type(i)!=int for i in inner_ring):
        raise ValueError('Expected unique inner vertex numbers')
    if outer_steps is None: outer_steps=steps
    if any(type(n) is not int or not 1<=n<=64 for n in (steps,outer_steps)) or len(centers)*(steps+outer_steps+1)>2048:
        raise ValueError('Limit ring repair to 2048 vertices and 64 steps')
    faces=(list(fn.getPolygonVertices(i)) for i in range(fn.numPolygons))
    rows=plan_ring_weights(faces,centers,inner_ring,main,steps,outer_steps)
    ids=sorted(rows)
    if len(ids)*len(order)>quality.MAX_WEIGHT_VALUES:
        raise ValueError('Weight selection exceeds memory budget')
    values=array('d',(rows[i].get(j,0.) for i in ids for j in order))
    comp=quality.component(ids)
    old,_=sfn.getWeights(path,comp)
    state=quality._context_state(node,order,False)
    stamp=hashlib.sha256(repr((state,cmds.ls(skin,uuid=True),ids)).encode())
    stamp.update(array('d',old).tobytes())
    stamp.update(values.tobytes())
    preview=dict(ok=True,matches=len(old)==len(values) and all(abs(a-b)<=1e-7 for a,b in zip(old,values)),
                 context_fingerprint=stamp.hexdigest(),vertex_indices=ids,mesh=path.fullPathName(),
                 weights={str(i):rows[i] for i in ids},read_only=True)
    return preview,skin,path,sfn,comp,values


def preview_ring_weights(mesh_name, center_joints, inner_ring, main_joint, steps=2, outer_steps=None):
    """Preview replacement of all weights on the selected concentric band."""
    return _ring_plan(mesh_name,center_joints,inner_ring,main_joint,steps,outer_steps)[0]


def apply_ring_weights(mesh_name, center_joints, inner_ring, main_joint, expected_context_fingerprint, steps=2, outer_steps=None):
    """Apply a matching ring preview as one undoable weight command."""
    from maya_tools.Rigging.skin_weight_command import apply_weights
    preview,skin,path,sfn,comp,values=_ring_plan(mesh_name,center_joints,inner_ring,main_joint,steps,outer_steps)
    if preview['context_fingerprint']!=expected_context_fingerprint:
        raise ValueError('Ring preview changed. Preview again before applying.')
    if not cmds.undoInfo(q=True,state=True):
        raise RuntimeError('Enable Maya undo before applying ring weights')
    apply_weights(skin,path.fullPathName(),preview['vertex_indices'],values)
    # The native command verifies and restores its own rows without global undo.
    return dict(ok=True,applied=True,vertices=len(preview['vertex_indices']))
