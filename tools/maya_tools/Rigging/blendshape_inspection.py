"""Bounded, non-materializing reads of Maya blendShape per-vertex masks."""
from __future__ import annotations

import math
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

from maya_tools.Rigging.skin_quality import unique_node


def sparse_numeric_weights(plug, vertex_count):
    """Read only existing logical elements; absent elements keep the default."""
    if type(vertex_count) is not int or not 1<=vertex_count<=100000:
        raise ValueError('Focus the mask on a mesh with at most 100,000 vertices')
    indices = list(plug.getExistingArrayAttributeIndices())
    if len(indices)>vertex_count or any(index<0 or index>=vertex_count for index in indices):
        raise ValueError('Mask storage addresses vertices outside the inspected topology')
    default = float(om.MFnNumericAttribute(plug.attribute()).default)
    values = [(index,plug.elementByLogicalIndex(index).asDouble()) for index in indices]
    if not math.isfinite(default) or any(not math.isfinite(value) for _,value in values):
        raise ValueError('Mask contains non-finite values')
    if list(plug.getExistingArrayAttributeIndices())!=indices:
        raise RuntimeError('Mask storage changed while it was being inspected')
    return default, values


def inspect_target_weights(blendshape, geometry_index=0, target_index=0, include_dense=False, max_vertices=100000):
    """Read a target's vertex mask, including the numeric attribute default.

    Target weights are not the deformer weight aliases or skin influences.
    Reading a missing vertex must not create an array entry to discover 1.0.
    """
    if (type(geometry_index) is not int or geometry_index<0 or type(target_index) is not int
            or target_index<0 or type(include_dense) is not bool or type(max_vertices) is not int
            or not 1<=max_vertices<=100000):
        raise ValueError('Use nonnegative logical geometry/target indices and a 1-100,000 vertex budget')
    node_name = unique_node(blendshape,'blendShape')
    selection = om.MSelectionList();selection.add(node_name)
    node = selection.getDependNode(0);fn = om.MFnDependencyNode(node)
    bases = fn.findPlug('inputTarget',False)
    if geometry_index not in bases.getExistingArrayAttributeIndices():
        raise ValueError('The requested logical base geometry does not exist')
    base = bases.elementByLogicalIndex(geometry_index)
    groups = base.child(fn.attribute('inputTargetGroup'))
    if target_index not in groups.getExistingArrayAttributeIndices():
        raise ValueError('The requested logical target does not exist')
    target = groups.elementByLogicalIndex(target_index)
    path = oma.MFnGeometryFilter(node).getPathAtIndex(geometry_index)
    if not path.node().hasFn(om.MFn.kMesh):
        raise ValueError('This inspector supports polygon mesh target masks')
    count = om.MFnMesh(path).numVertices
    if count>max_vertices:
        raise ValueError('The mesh exceeds the requested mask inspection vertex budget')
    default, stored = sparse_numeric_weights(target.child(fn.attribute('targetWeights')),count)
    result = {'ok':True,'read_only':True,'blendshape':node_name,'geometry_index':geometry_index,
        'target_index':target_index,'mesh':path.fullPathName(),'vertex_count':count,
        'default_value':default,'stored_weights':[{'vertex':index,'value':value} for index,value in stored],
        'storage_indices_unchanged':True,
        'scope':'Per-vertex blendShape target mask; not deformer weight aliases, skin weights or deformation quality.'}
    if include_dense:
        dense = [default]*count
        for index,value in stored:dense[index] = value
        result['weights'] = dense
    return result
