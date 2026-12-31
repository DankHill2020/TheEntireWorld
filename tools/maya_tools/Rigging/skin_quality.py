"""Bulk skin observations and temporary, restoring deformation tests in Maya."""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from threading import Lock

import maya.cmds as cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

MAX_WEIGHT_VALUES = 2_000_000
_POSE_LOCK = Lock()


def unique_node(name, node_type=None):
    matches = cmds.ls(name, long=True, type=node_type) if node_type else cmds.ls(name, long=True)
    if len(matches or []) != 1:
        raise ValueError('Expected one exact {}: {}'.format(node_type or 'node', name))
    return matches[0]


def mesh_context(mesh_name, require_skin=True):
    node = unique_node(mesh_name)
    shapes = [node] if cmds.nodeType(node) == 'mesh' else (cmds.listRelatives(node, shapes=True, noIntermediate=True, fullPath=True, type='mesh') or [])
    if len(shapes) != 1:
        raise ValueError('Choose a transform with exactly one visible polygon shape')
    selection = om.MSelectionList(); selection.add(shapes[0])
    path = selection.getDagPath(0)
    if path.isInstanced():
        raise ValueError('Make an explicit mesh instance unique before editing its skin')
    fn = om.MFnMesh(path)
    skins = cmds.ls(cmds.listHistory(shapes[0], pruneDagObjects=True) or [], type='skinCluster') or []
    if len(skins) > 1:
        raise ValueError('Multiple skinClusters require an explicit deformer workflow')
    skin = skins[0] if skins else None
    if require_skin and not skin:
        raise ValueError('No skinCluster on '+node)
    skin_fn = None
    if skin:
        selection.clear(); selection.add(skin)
        skin_fn = oma.MFnSkinCluster(selection.getDependNode(0))
    return node, path, fn, skin, skin_fn


def component(indices):
    fn = om.MFnSingleIndexedComponent(); value = fn.create(om.MFn.kMeshVertComponent)
    fn.addElements(om.MIntArray(indices))
    return value


def weight_state(mesh_name):
    node, path, mesh_fn, skin, skin_fn = mesh_context(mesh_name)
    if mesh_fn.numVertices*len(skin_fn.influenceObjects())>MAX_WEIGHT_VALUES:
        raise ValueError('This skin edit exceeds the bounded weight-memory budget; use a smaller explicit mesh/influence scope')
    weights, count = skin_fn.getWeights(path, component(range(mesh_fn.numVertices)))
    influences = [p.fullPathName() for p in skin_fn.influenceObjects()]
    locked = [i for i,n in enumerate(influences) if cmds.getAttr(n+'.liw')]
    return node, path, mesh_fn, skin, skin_fn, weights, count, influences, locked


def _weight_blocks(path, cluster, vertices, width):
    if not 0 < width <= MAX_WEIGHT_VALUES or vertices <= 0:
        raise RuntimeError('Cannot measure an empty or unsupported weight table')
    batch = min(1024, MAX_WEIGHT_VALUES // width)
    for offset in range(0, vertices, batch):
        indices = range(offset, min(offset + batch, vertices))
        weights, columns = cluster.getWeights(path, component(indices))
        if columns != width or len(weights) != len(indices) * width:
            raise RuntimeError('Skin weight dimensions changed during sampling')
        yield indices, weights


def _weight_digest(path, cluster, vertices, width, excluded=()):
    """Hash native double rows, omitting only a trial's explicitly owned vertices."""
    from array import array

    digest = hashlib.sha256()
    omitted = iter(sorted(excluded))
    skip = next(omitted, None)
    for indices, weights in _weight_blocks(path, cluster, vertices, width):
        try:
            data = memoryview(weights)
        except TypeError:
            data = None
        if data is None or not data.c_contiguous or data.format != 'd':
            data = memoryview(array('d', weights))
        first = 0
        while skip is not None and skip < indices.stop:
            offset = (skip - indices.start) * width
            if offset < first:
                raise ValueError('Invalid or duplicate excluded vertex')
            digest.update(data[first:offset])
            first = offset + width
            skip = next(omitted, None)
        digest.update(data[first:])
    if skip is not None:
        raise ValueError('Invalid excluded vertex')
    return digest.hexdigest()


def inspect_skin(mesh_name, max_influences=4):
    if type(max_influences) is not int or not 1<=max_influences<=16:
        raise ValueError('max_influences must be an integer from 1 to 16')
    node,path,mesh_fn,skin,skin_fn=mesh_context(mesh_name)
    influence_paths=skin_fn.influenceObjects()
    influences=[p.fullPathName() for p in influence_paths];count=len(influences)
    locked=[i for i,n in enumerate(influences) if cmds.getAttr(n+'.liw')]
    bad_sums = nonfinite = negative = excess = unweighted = 0
    highest = 0; max_error = 0.0
    digest = hashlib.sha256()
    # MDoubleArray offers a compact binary buffer in Maya's Python API.
    from array import array
    try:import numpy as np
    except ImportError:np=None
    for vertices, weights in _weight_blocks(path, skin_fn, mesh_fn.numVertices, count):
        if np is not None:
            rows=np.asarray(weights,dtype=float).reshape((len(vertices),count))
            digest.update(rows.tobytes())
            finite=np.isfinite(rows).all(axis=1);totals=rows.sum(axis=1);errors=np.abs(totals-1)
            active=(rows>1e-7).sum(axis=1)
            nonfinite+=int((~finite).sum());negative+=int((rows < -1e-8).any(axis=1).sum())
            bad_sums+=int(((errors>1e-5)|~finite).sum());excess+=int((active>max_influences).sum())
            unweighted+=int((totals<1e-8).sum());highest=max(highest,int(active.max()))
            max_error=max(max_error,float(errors.max()) if finite.all() else float('inf'))
        else:
            digest.update(array('d',weights).tobytes())
            for vertex in range(len(vertices)):
                row=[weights[vertex*count+i] for i in range(count)]
                finite=all(math.isfinite(v) for v in row);nonfinite+=not finite;negative+=any(v < -1e-8 for v in row)
                total=sum(row);error=abs(total-1) if finite else float('inf');max_error=max(max_error,error);bad_sums+=error>1e-5
                active=sum(v>1e-7 for v in row);highest=max(highest,active);excess+=active>max_influences;unweighted+=total<1e-8
    return {'ok':not (bad_sums or nonfinite or negative or excess or unweighted), 'mesh':node,
        'skin_cluster':skin,'vertices':mesh_fn.numVertices,'influences':influences,
        'locked_influences':[influences[i] for i in locked], 'maximum_observed_influences':highest,
        'max_sum_error':max_error if math.isfinite(max_error) else None,'invalid_sum_vertices':bad_sums,'nonfinite_vertices':nonfinite,
        'negative_vertices':negative,'unweighted_vertices':unweighted,'excess_influence_vertices':excess,
        'weight_fingerprint':digest.hexdigest(),
        'identities':{'mesh_uuid':(cmds.ls(node,uuid=True) or [None])[0],
            'shape_uuid':om.MFnDependencyNode(path.node()).uuid().asString(),
            'skin_uuid':om.MFnDependencyNode(skin_fn.object()).uuid().asString(),
            'influence_uuids':[om.MFnDependencyNode(p.node()).uuid().asString() for p in influence_paths]}}


def _topology_fingerprint(mesh_fn):
    from array import array

    counts, indices = mesh_fn.getVertices()
    fingerprint = hashlib.sha256()
    # Counts and connectivity are separate, length-delimited arrays. Positions
    # do not participate, so posed but topologically equal meshes compare equal.
    for data in ((mesh_fn.numVertices, len(counts), len(indices)), counts, indices):
        fingerprint.update(array('I', data))
    return fingerprint.hexdigest()


def _topology_observation(mesh_fn):
    if mesh_fn.numVertices > 250_000 or mesh_fn.numFaceVertices > 600_000:
        raise ValueError('Topology probe exceeds its vertex or face-corner budget')
    return {'vertices':mesh_fn.numVertices,'faces':mesh_fn.numPolygons,
            'face_corners':mesh_fn.numFaceVertices,'topology_sha256':_topology_fingerprint(mesh_fn)}


def inspect_skin_topology(mesh_name):
    """Compare evaluated skin input/output data and visible topology without posing or editing."""
    node,path,visible,skin,sfn = mesh_context(mesh_name)
    connections = sfn.numOutputConnections()
    if connections != 1:
        raise ValueError('Choose a skin cluster with one unambiguous output connection')
    index = sfn.indexForOutputConnection(0)
    if sfn.getPathAtIndex(index).fullPathName() != path.fullPathName():
        raise ValueError('Could not bind this visible mesh to the skin output; inspect the deformer chain first')
    dependency = om.MFnDependencyNode(sfn.object())
    input_mesh = dependency.findPlug('input',False).elementByLogicalIndex(index).child(
        dependency.attribute('inputGeometry'))
    output_mesh = dependency.findPlug('outputGeometry',False).elementByLogicalIndex(index)
    stages = {'skin_input':_topology_observation(om.MFnMesh(input_mesh.asMObject())),
              'skin_output':_topology_observation(om.MFnMesh(output_mesh.asMObject())),
              'visible_output':_topology_observation(visible)}
    history = cmds.listHistory(path.fullPathName(),pruneDagObjects=True,levels=128) or []
    suspects = []
    for item in history[:256]:
        if len(suspects) >= 32:
            break
        kind = cmds.nodeType(item)
        if kind in {'deleteComponent','polyDelFacet','polyDelVertex','polyDelEdge','polyMergeVert',
                    'polyMergeEdge','polyUnite','polySeparate','polyReduce','polySubdFace','polyTriangulate'}:
            suspects.append({'node':item,'type':kind})
    same_input = stages['skin_input']==stages['skin_output']
    same_visible = stages['skin_output']==stages['visible_output']
    return {'ok':True,'read_only':True,'mesh':node,'skin_cluster':skin,'geometry_index':index,
            'stages':stages,'skin_input_matches_output':same_input,
            'skin_output_matches_visible':same_visible,'possible_topology_history':suspects,
            'history_scan_limits':{'levels':128,'nodes':256,'reported_suspects':32},
            'component_mapping':'unverified' if same_input and same_visible else 'do_not_assume_index_equivalence',
            'scope':'Topology comparison only; not a per-vertex weight or deformation diagnosis.'}


def context_fingerprint(mesh_name, joints):
    return _context_fingerprint(mesh_name,joints,include_weights=True)


def _context_fingerprint(mesh_name,joints,include_weights):
    return hashlib.sha256(json.dumps(_context_state(mesh_name,joints,include_weights),sort_keys=True,allow_nan=False).encode()).hexdigest()


def _skin_settings(skin, path, cluster, vertex_count):
    settings = {name: cmds.getAttr(skin + '.' + name) for name in
                ('skinningMethod', 'normalizeWeights', 'maintainMaxInfluences', 'maxInfluences', 'envelope')}
    # Weight-blended skins use a separate per-vertex mix of linear and dual quaternion deformation.
    if settings['skinningMethod'] == 2:
        from array import array
        digest = hashlib.sha256()
        for start in range(0, vertex_count, 1024):
            indices = range(start, min(start + 1024, vertex_count))
            values = cluster.getBlendWeights(path, component(indices))
            if len(values) != len(indices) or any(not 0 <= value <= 1 for value in values):
                raise RuntimeError('Unexpected skin blend weights')
            digest.update(array('d', values))
        settings['blend_weights'] = digest.hexdigest()
    return settings


def _point_digest(points):
    from array import array
    xyz = array('d', (v for p in points for v in (p.x, p.y, p.z)))
    if not all(math.isfinite(value) for value in xyz):
        raise RuntimeError('Nonfinite neutral geometry')
    return hashlib.sha256(xyz).hexdigest()


def _context_state(mesh_name,joints,include_weights):
    node,path,fn,skin,sfn = mesh_context(mesh_name,False)
    points = fn.getPoints(om.MSpace.kWorld)
    counts, connectivity = fn.getVertices()
    from array import array
    payload = {'mesh_uuid':cmds.ls(node,uuid=True),
        'points': _point_digest(points),
        'faces':hashlib.sha256(array('i',counts).tobytes()+array('i',connectivity).tobytes()).hexdigest(),'joints':[],
        'units':{'linear':cmds.currentUnit(q=True,linear=True),'angle':cmds.currentUnit(q=True,angle=True)}}
    for joint in joints:
        selected=om.MSelectionList();selected.add(joint)
        payload['joints'].append((cmds.ls(joint,uuid=True),list(selected.getDagPath(0).inclusiveMatrix())))
    if skin:
        # Inspection and local repairs must not allocate a full production skin.
        if include_weights:
            inspection=inspect_skin(mesh_name,16)
            payload['weights']=inspection['weight_fingerprint']
            payload['influences']=inspection['influences'];payload['locked']=inspection['locked_influences']
        else:
            payload['influences']=[p.fullPathName() for p in sfn.influenceObjects()]
            payload['locked']=[j for j in payload['influences'] if cmds.getAttr(j+'.liw')]
        payload['settings'] = _skin_settings(skin, path, sfn, fn.numVertices)
    return payload


class _SkinBinding:
    """Keep pose samples and weight edits on the same native vertices and influences."""

    def __init__(self, node, path, mesh, skin, cluster):
        self.node = node
        self.skin = skin
        self.path = path.fullPathName()
        joints = list(cluster.influenceObjects())
        self.influences = [joint.fullPathName() for joint in joints]
        self.handles = [om.MObjectHandle(obj) for obj in
                        (path.node(), cluster.object(), *(joint.node() for joint in joints))]
        self.topology = _topology_fingerprint(mesh)
        self.vertex_count = mesh.numVertices
        self.settings = _skin_settings(skin, path, cluster, mesh.numVertices)
        self.locks = [bool(cmds.getAttr(name + '.liw')) for name in self.influences]

    def binding(self):
        node, path, mesh, skin, cluster = mesh_context(self.node)
        joints = list(cluster.influenceObjects())
        objects = [path.node(), cluster.object(), *(joint.node() for joint in joints)]
        if (node != self.node or skin != self.skin or path.fullPathName() != self.path
                or len(objects) != len(self.handles)
                or any(not handle.isValid() or handle.object() != obj
                       for handle, obj in zip(self.handles, objects))
                or [j.fullPathName() for j in joints] != self.influences
                or _topology_fingerprint(mesh) != self.topology
                or _skin_settings(skin, path, cluster, mesh.numVertices) != self.settings
                or [bool(cmds.getAttr(name + '.liw')) for name in self.influences] != self.locks):
            raise RuntimeError('Skin binding, topology, influence order or locks changed during skin evaluation')
        return path, cluster

    def weight_digest(self, excluded=()):
        path, cluster = self.binding()
        digest = _weight_digest(path, cluster, self.vertex_count, len(self.influences), excluded)
        self.binding()
        return digest


class _PoseChannel:
    """Own a native plug only while it still holds our last exact value."""

    def __init__(self, name):
        self.name = name
        if not cmds.getAttr(name, settable=True) or cmds.getAttr(name, lock=True):
            raise ValueError('Pose channel is connected or locked: ' + name)
        self.plug = self._resolve()
        self.owner = om.MObjectHandle(self.plug.node())
        self.angle = name.rsplit('.', 1)[1].startswith('rotate')
        self.unit = (om.MAngle if self.angle else om.MDistance).uiUnit()
        self.original = self.expected = self._read()
        if not math.isfinite(self.original):
            raise ValueError('Pose channel is nonfinite: ' + name)
        self.check()

    def _resolve(self):
        selection = om.MSelectionList()
        selection.add(self.name)
        return selection.getPlug(0)

    def _read(self):
        if self.angle:
            return self.plug.asMAngle().asRadians()
        return self.plug.asMDistance().asCentimeters()

    def check(self):
        current = self._resolve()
        if not self.owner.isValid() or current.node() != self.owner.object() or current != self.plug:
            raise RuntimeError('Pose target changed: ' + self.name)
        if self.plug.isDestination or self.plug.isLocked:
            raise ValueError('Pose channel is connected or locked: ' + self.name)
        if self._read() != self.expected:
            raise RuntimeError('Pose channel changed externally: ' + self.name)

    def set_native(self, value):
        self.check()
        if self.expected == value:
            return
        self.expected = value
        if self.angle:
            self.plug.setMAngle(om.MAngle(value, om.MAngle.kRadians))
        else:
            self.plug.setMDistance(om.MDistance(value, om.MDistance.kCentimeters))
        self.check()

    def pose(self, value):
        if self.angle:
            native = om.MAngle(value, self.unit).asRadians()
        else:
            native = om.MDistance(value, self.unit).asCentimeters()
        if not math.isfinite(native):
            raise ValueError('Pose value exceeds native units: ' + self.name)
        self.set_native(native)


def test_skin_poses(mesh_name, poses, max_edge_stretch=3.0, max_collapsed_fraction=0.02, min_movement=0.0001,
                    vertex_indices=None, check_intersections=False):
    """Test explicit influence rotations or rig controls; restore and audit the full skin."""
    return _test_skin_poses(mesh_name,poses,max_edge_stretch,max_collapsed_fraction,min_movement,
                            verify_weights=True,vertex_indices=vertex_indices,check_intersections=check_intersections)


def _test_skin_poses(mesh_name, poses, max_edge_stretch=3.0, max_collapsed_fraction=0.02,
                     min_movement=0.0001, verify_weights=True, vertex_indices=None, check_intersections=False):
    # Undo and auto-key are session-wide. A callback cannot safely run a
    # second sampler, even on another mesh, while these controls are owned.
    if not _POSE_LOCK.acquire(blocking=False):
        raise RuntimeError('Maya pose sampling is already in progress')
    try:
        return _sample_skin_poses(mesh_name, poses, max_edge_stretch, max_collapsed_fraction,
                                  min_movement, verify_weights, vertex_indices, check_intersections)
    finally:
        _POSE_LOCK.release()


def _sample_skin_poses(mesh_name, poses, max_edge_stretch, max_collapsed_fraction,
                       min_movement, verify_weights, vertex_indices, check_intersections):
    """Pose actual influences, measure evaluated points, and restore every channel.

    This is a temporary mutation requiring approval. Connected/locked rotation
    channels are rejected before editing. Optional triangle tests track new
    non-neighbor crossings relative to this exact skin's initial geometry.
    """
    if type(check_intersections) is not bool:
        raise ValueError('check_intersections must be a Boolean')
    if not isinstance(poses,list) or not 1 <= len(poses) <= 24:
        raise ValueError('Provide 1-24 explicit named poses with joint rotations')
    if (not all(math.isfinite(float(v)) for v in (max_edge_stretch,max_collapsed_fraction,min_movement))
            or max_edge_stretch < 1 or not 0 <= max_collapsed_fraction <= 1 or min_movement < 0):
        raise ValueError('Invalid deformation thresholds')

    def editor_state():
        return (cmds.ls(sl=True, long=True) or [], cmds.currentTime(q=True),
                cmds.autoKeyframe(q=True, state=True), cmds.undoInfo(q=True, state=True))

    # Scene queries can invoke callbacks before any pose plug is resolved.
    poses = deepcopy(poses)
    if isinstance(vertex_indices, list):
        vertex_indices = list(vertex_indices)
    selected, current_time, auto_key, undo = editor_state()
    sampling_state = (selected, current_time, False, False)

    node,path,fn,skin,sfn = mesh_context(mesh_name)
    if vertex_indices is not None and (
        not isinstance(vertex_indices,list) or not 1 <= len(vertex_indices) <= 128
        or any(type(i) is not int or not 0 <= i < fn.numVertices for i in vertex_indices)
        or len(set(vertex_indices)) != len(vertex_indices)
    ):
        raise ValueError('Choose 1 to 128 unique visible vertex indices for the displacement report')
    if fn.numVertices*len(poses)>2_000_000:
        raise ValueError('Narrow the pose batch to stay within its evaluated-vertex budget')
    target = _SkinBinding(node, path, fn, skin, sfn)
    influences = target.influences
    validated = []
    channels = {}
    native_names = set()
    for pose in poses:
        if not isinstance(pose,dict) or set(pose)-{'name','rotations','controls'} or not isinstance(pose.get('name'),str) or not pose['name']:
            raise ValueError('A pose requires a name and rotations or controls mapping')
        rotations=pose.get('rotations',{})
        controls=pose.get('controls',{})
        if not isinstance(rotations,dict) or not isinstance(controls,dict) or not (rotations or controls):
            raise ValueError('Each pose requires explicit joint rotations or rig-control channels')
        if len(rotations)+len(controls)>64:
            raise ValueError('Each pose is limited to 64 exact joint/control entries')
        resolved={}
        for name,values in rotations.items():
            joint=unique_node(name,'joint')
            if joint not in influences:
                raise ValueError('Pose rotations must identify unique actual skin influences')
            if not isinstance(values,(list,tuple)) or len(values)!=3 or any(type(v) not in (int,float) or not math.isfinite(v) for v in values):
                raise ValueError('Rotations require three finite numeric values in current Maya angular units')
            for axis, value in zip('XYZ', values):
                plug = joint + '.rotate' + axis
                if plug in resolved:
                    raise ValueError('Pose rotations must identify unique actual skin influences')
                resolved[plug] = value
        for name,value in controls.items():
            control,separator,attribute=name.rpartition('.')
            if not separator or attribute not in {'rotateX','rotateY','rotateZ','translateX','translateY','translateZ'}:
                raise ValueError('Controls accept exact translate/rotate scalar channels only')
            control=unique_node(control)
            if cmds.nodeType(control) not in {'transform','joint'}:
                raise ValueError('A pose control must be a transform or joint')
            plug=control+'.'+attribute
            if plug in resolved or type(value) not in (int,float) or not math.isfinite(value):
                raise ValueError('Pose channels must be unique finite numeric values')
            resolved[plug] = value
        for plug in resolved:
            if plug in channels:
                continue
            channel = _PoseChannel(plug)
            # Different DAG paths can address the same instanced transform.
            # Reject aliases and ambiguous handle hashes before any writes.
            identity = (channel.owner.hashCode(), plug.rsplit('.', 1)[1])
            if identity in native_names:
                raise ValueError('Multiple paths address one native pose channel: ' + plug)
            native_names.add(identity)
            channels[plug] = channel
        validated.append((pose['name'],resolved))
    before_state=_context_state(node,influences,include_weights=verify_weights)
    before_fingerprint=hashlib.sha256(json.dumps(before_state,sort_keys=True,allow_nan=False).encode()).hexdigest()
    # Local trials have a separate outer commit fingerprint. They still
    # require a full, independent measurement while the pose is active.
    expected_weights = before_state['weights'] if verify_weights else target.weight_digest()

    baseline = fn.getPoints(om.MSpace.kWorld)
    if len(baseline) != target.vertex_count or _point_digest(baseline) != before_state['points']:
        raise RuntimeError('Neutral mesh changed during baseline evaluation')
    edges=[];iterator=om.MItMeshEdge(path)
    while not iterator.isDone():
        a,b=iterator.vertexId(0),iterator.vertexId(1)
        length=(baseline[a]-baseline[b]).length()
        if length>1e-10:edges.append((a,b,length))
        iterator.next()
    try:import numpy as np
    except ImportError:np=None
    if np is not None:
        base_array=np.asarray([(p.x,p.y,p.z) for p in baseline],dtype=float)
        edge_array=np.asarray([(a,b) for a,b,_ in edges],dtype=int).reshape((-1,2))
        edge_lengths=np.asarray([length for _,_,length in edges],dtype=float)
    if check_intersections:
        if np is None:
            raise RuntimeError("Triangle checks require NumPy in this Maya installation.")
        from tech_connector.game_engine.deformation.surface_contacts import crossing_pairs, crossing_report
        faces = np.asarray(fn.getTriangles()[1], dtype=int).reshape(-1, 3)
        original_contacts = crossing_pairs(base_array, faces)

    def require_sampling_state():
        if editor_state() != sampling_state:
            raise RuntimeError('Maya editor state changed during the pose test')

    def check_pose_inputs():
        if target.weight_digest() != expected_weights:
            raise RuntimeError('Skin weights changed during pose evaluation')
        for channel in channels.values():
            if (om.MAngle if channel.angle else om.MDistance).uiUnit() != channel.unit:
                raise RuntimeError('Maya pose units changed while sampling')
            channel.check()

    def check_active_pose():
        check_pose_inputs()
        require_sampling_state()

    reports = []
    restore_errors = []
    cancellation = None
    changed_undo = changed_auto = False
    check_pose_inputs()
    if editor_state() != (selected, current_time, auto_key, undo):
        raise RuntimeError('Maya editor state changed during baseline evaluation')
    try:
        if undo:
            changed_undo = True
            cmds.undoInfo(stateWithoutFlush=False)
            if editor_state() != (selected, current_time, auto_key, False):
                raise RuntimeError('Maya editor state changed when suspending undo')
        if auto_key:
            changed_auto = True
            cmds.autoKeyframe(state=False)
        for name, rotations in validated:
            require_sampling_state()
            for channel in channels.values():
                if channel.original != channel.expected:
                    require_sampling_state()
                    channel.set_native(channel.original)
            for plug, value in rotations.items():
                require_sampling_state()
                channel = channels[plug]
                if (om.MAngle if channel.angle else om.MDistance).uiUnit() != channel.unit:
                    raise RuntimeError('Maya pose units changed before setting ' + plug)
                channel.pose(value)
            # Neutral-state measurements cannot see a transient change made
            # by a pose callback and removed as soon as the controls reset.
            check_active_pose()
            current_path, _ = target.binding()
            points = om.MFnMesh(current_path).getPoints(om.MSpace.kWorld)
            check_active_pose()
            if len(points) != len(baseline):
                raise RuntimeError('Evaluated vertex count changed during the pose; component displacement is unverified')
            if np is not None:
                point_array=np.asarray([(p.x,p.y,p.z) for p in points],dtype=float)
                finite=bool(np.isfinite(point_array).all())
                displacements=np.linalg.norm(point_array-base_array,axis=1)
                edge_ratios=np.linalg.norm(point_array[edge_array[:,0]]-point_array[edge_array[:,1]],axis=1)/edge_lengths
                ratios=np.sort(edge_ratios)
                collapsed=float((ratios<.05).sum())/max(1,len(ratios))
                stretch=float(ratios[-1]) if len(ratios) else 1.0
                movement=float(displacements.max()) if len(displacements) else 0.0
                error=float((np.maximum(ratios/max_edge_stretch-1,0)**2+np.maximum((.05-ratios)/.05,0)**2).sum())
                bad_indices=np.flatnonzero((edge_ratios>max_edge_stretch)|(edge_ratios<.05)).tolist()
                moved=int((displacements>min_movement).sum())
            else:
                displacements=[(point-original).length() for point,original in zip(points,baseline)]
                finite=all(math.isfinite(v) for p in points for v in (p.x,p.y,p.z))
                edge_ratios=[(points[a]-points[b]).length()/length for a,b,length in edges]
                ratios=sorted(edge_ratios)
                collapsed=sum(r<0.05 for r in ratios)/float(max(1,len(ratios)))
                stretch=max(ratios,default=1.0);movement=max(displacements,default=0.0)
                error=sum(max(r/max_edge_stretch-1,0)**2+max((.05-r)/.05,0)**2 for r in ratios)
                bad_indices=[i for i,r in enumerate(edge_ratios) if r>max_edge_stretch or r<.05]
                moved=sum(d>min_movement for d in displacements)
            if not finite:raise RuntimeError('The pose produced nonfinite mesh positions')
            passed=finite and stretch<=max_edge_stretch and collapsed<=max_collapsed_fraction and movement>=min_movement
            suspects={}
            for i in bad_indices:
                a,b,_=edges[i];ratio=float(edge_ratios[i])
                severity=max(ratio/max_edge_stretch-1,0)+max((.05-ratio)/.05,0)
                if severity:
                    suspects[a]=max(suspects.get(a,0),severity);suspects[b]=max(suspects.get(b,0),severity)
            if check_intersections:
                contacts = crossing_report(point_array, faces, original_contacts)
                if contacts["new_pairs"]:
                    passed = False
                    error += contacts["new_pairs"]
                    for vertex in contacts["affected_vertices"]:
                        suspects[vertex] = suspects.get(vertex, 0.) + 1.
            worst=sorted(suspects,key=lambda v:(-suspects[v],v))[:128]
            reports.append({'name':name,'passed':passed,'finite':finite,'max_displacement':movement,
                'moved_vertices':moved,'max_edge_stretch':stretch,
                'p95_edge_stretch':float(ratios[min(len(ratios)-1,int(.95*len(ratios)))]) if len(ratios) else 1,
                'collapsed_edge_fraction':collapsed,'deformation_error':error,
                'suspect_vertex_count':len(suspects),'worst_vertices':worst})
            if check_intersections:
                reports[-1]["intersections"] = contacts
            if vertex_indices is not None:
                reports[-1]['vertex_displacements'] = [
                    {'vertex':i,'distance':float(displacements[i]),'moved':bool(displacements[i]>min_movement)}
                    for i in vertex_indices
                ]
    finally:
        # Only restore writes still owned by this sampler. Selection and time
        # are observed, never authored, so an external change must be preserved.
        try:
            for channel in channels.values():
                try:
                    channel.set_native(channel.original)
                except Exception as exc:
                    restore_errors.append(channel.name + ': ' + str(exc))
                except BaseException as exc:
                    # Cancellation can arrive *after* Maya writes the original
                    # value. Finish the remaining independent plugs first.
                    cancellation = exc
        finally:
            try:
                if changed_auto and not cmds.autoKeyframe(q=True, state=True):
                    cmds.autoKeyframe(state=True)
            finally:
                if changed_undo and not cmds.undoInfo(q=True, state=True):
                    cmds.undoInfo(stateWithoutFlush=True)
        after_state=_context_state(node,influences,include_weights=verify_weights)
        changed=[key for key in before_state if before_state[key]!=after_state.get(key)]
        try:
            target.binding()
            if not verify_weights and target.weight_digest() != expected_weights:
                changed.append('skin weights')
        except (RuntimeError, ValueError) as exc:
            changed.append('skin binding: ' + str(exc))
        if cmds.currentTime(q=True) != current_time:
            changed.append('time')
        if (cmds.ls(sl=True,long=True) or []) != selected:
            changed.append('selection')
        if cmds.autoKeyframe(q=True,state=True) != auto_key or cmds.undoInfo(q=True,state=True) != undo:
            changed.append('auto-key or undo')
        for channel in channels.values():
            try:
                channel.check()
            except Exception as exc:
                restore_errors.append(str(exc))
        restored=not restore_errors and not changed
        if not restored:
            raise RuntimeError('Pose-test restoration incomplete: channel errors '+str(restore_errors)+'; changed state fields '+str(changed))
        if cancellation is not None:
            raise cancellation
    return {'ok':all(row['passed'] for row in reports),'mesh':node,'poses':reports,'restored':restored,
        'weight_restoration_audit':'full' if verify_weights else 'owned outer repair transaction',
        'distance_unit':'centimeter (Maya API internal unit)',
        'source_fingerprint':before_fingerprint,
        'scope': ('Evaluated geometry, edge distortion and new non-neighbor triangle crossings'
                  if check_intersections else 'Evaluated geometry and edge distortion only')}
