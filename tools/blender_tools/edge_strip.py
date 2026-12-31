"""Editable strip extrusion with persistent integer top-edge tags."""
import hashlib
import re


def preview_strip(mesh, stages, distance, attribute):
    import bpy
    obj = bpy.context.scene.objects[mesh]
    data = obj.data
    if (obj.type!='MESH' or obj.mode!='OBJECT' or obj.modifiers or obj.library or obj.override_library
            or len(data.vertices)!=2 or len(data.edges)!=1 or data.shape_keys or data.attributes.get(attribute)):
        raise ValueError('Choose an unmodified single edge and an unused attribute')
    a,b = (v.co for v in data.vertices)
    if a.z!=b.z or (a-b).length<1e-6 or not 1<=stages<=32 or not 0.0001<=distance<=10000:
        raise ValueError('Expected a nonzero XY edge and positive local Z extrusion')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,62}',attribute):
        raise ValueError('Invalid edge attribute')
    state=(obj.as_pointer(),data.as_pointer(),mesh,tuple(a),tuple(b),stages,distance,attribute)
    return dict(ok=True,read_only=True,context_fingerprint=hashlib.sha256(repr(state).encode()).hexdigest())


def inspect_strip(mesh, stages, distance, attribute):
    import bpy
    obj=bpy.context.scene.objects[mesh]
    evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    data=evaluated.to_mesh()
    try:
        attr=data.attributes[attribute]
        if attr.domain!='EDGE' or attr.data_type!='INT' or len(data.polygons)!=stages or len(data.edges)!=3*stages+1:
            raise ValueError('Unexpected evaluated topology or attribute')
        levels=[]
        base=obj.data.vertices[0].co.z
        for edge in data.edges:
            a,b=[data.vertices[i].co.z for i in edge.vertices]
            tag=attr.data[edge.index].value
            if a==b:
                if abs((a-base)/distance-tag)>1e-4:
                    raise ValueError('Incorrect top edge tag')
                levels.append(tag)
            elif tag:
                raise ValueError('Side edge inherited a tag')
        if sorted(levels)!=list(range(stages+1)):
            raise ValueError('Missing extrusion stage')
        return dict(ok=True,levels=sorted(levels))
    finally:
        evaluated.to_mesh_clear()


def apply_strip(mesh, stages, distance, attribute, expected_context_fingerprint):
    import bpy
    if preview_strip(mesh,stages,distance,attribute)['context_fingerprint']!=expected_context_fingerprint:
        raise ValueError('Source edge changed. Preview again.')
    obj=bpy.context.scene.objects[mesh]
    tree=bpy.data.node_groups.new(mesh+' Edge Stages','GeometryNodeTree')
    modifier=None
    try:
        for io in ('INPUT','OUTPUT'):
            tree.interface.new_socket(name='Geometry',in_out=io,socket_type='NodeSocketGeometry')
        def node(kind,x,y=0):
            n=tree.nodes.new(kind)
            n.location=(x,y)
            return n
        link=tree.links.new
        def store(source,selection,value,x):
            n=node('GeometryNodeStoreNamedAttribute',x)
            n.domain='EDGE'
            n.data_type='INT'
            n.inputs['Name'].default_value=attribute
            n.inputs['Value'].default_value=value
            link(source,n.inputs['Geometry'])
            link(selection,n.inputs['Selection'])
            return n.outputs[0]
        geo=node('NodeGroupInput',0).outputs[0]
        offset=node('ShaderNodeCombineXYZ',0,-280)
        offset.inputs['Z'].default_value=distance
        top=None
        for index in range(1,stages+1):
            x=index*500-260
            extrude=node('GeometryNodeExtrudeMesh',x)
            extrude.mode='EDGES'
            link(geo,extrude.inputs['Mesh'])
            link(offset.outputs[0],extrude.inputs['Offset'])
            if top is not None:
                link(top,extrude.inputs['Selection'])
            top=extrude.outputs['Top']
            geo=store(extrude.outputs['Mesh'],top,index,x+230)
        # Clear inherited values on edges spanning two local Z levels.
        ends=node('GeometryNodeInputMeshEdgeVertices',x-400,-450)
        diff=node('ShaderNodeVectorMath',x-180,-450)
        diff.operation='SUBTRACT'
        for i in range(2):
            link(ends.outputs['Position '+str(i+1)],diff.inputs[i])
        xyz=node('ShaderNodeSeparateXYZ',x+40,-450)
        link(diff.outputs[0],xyz.inputs[0])
        absolute=node('ShaderNodeMath',x+250,-450)
        absolute.operation='ABSOLUTE'
        link(xyz.outputs['Z'],absolute.inputs[0])
        link(store(geo,absolute.outputs[0],0,x+500),node('NodeGroupOutput',x+740).inputs[0])
        modifier=obj.modifiers.new('Edge Stages','NODES')
        modifier.node_group=tree
        bpy.context.view_layer.update()
        return inspect_strip(mesh,stages,distance,attribute)
    except Exception:
        if modifier is not None:
            obj.modifiers.remove(modifier)
        if not tree.users:
            bpy.data.node_groups.remove(tree)
        raise
