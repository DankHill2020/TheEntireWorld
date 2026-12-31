"""Read-only mesh observations shared by prompts and the public bridge API."""
from __future__ import annotations

import math


_SURFACE_LIMITS = {"vertices":100000,"edges":200000,"corners":400000}
_INSTANCE_LIMITS = {"dependency_graph_entries":10000,"matching_instances":1024,"source_objects":128,"detail_rows":32}


def _identity(obj):
    original = obj.original
    return {"name":original.name_full,"uid":str(original.session_uid) if hasattr(original,'session_uid') else None,
            "library":original.library.filepath if original.library else None}


def _summarize_instances(obj, depsgraph):
    """Copy ephemeral iterator values; never realize or retain host instances."""
    scanned=0;count=0;details=[];sources={};types={};bounds=None;bounded=0;show_self=0
    for instance in depsgraph.object_instances:
        scanned+=1
        if scanned>_INSTANCE_LIMITS['dependency_graph_entries']:
            raise ValueError('Instance inspection exceeded 10000 dependency-graph entries; no partial summary returned')
        parent=instance.parent
        if not instance.is_instance or parent is None or parent.original!=obj.original:
            continue
        count+=1
        if count>_INSTANCE_LIMITS['matching_instances']:
            raise ValueError('Instance inspection exceeded 1024 matching instances; no partial summary returned')
        source=instance.object
        identity=_identity(source)
        source_key=source.original.as_pointer()
        if source_key not in sources:
            if len(sources)>=_INSTANCE_LIMITS['source_objects']:
                raise ValueError('Instance inspection exceeded 128 source objects; no partial summary returned')
            sources[source_key]={'identity':identity,'type':source.type,'count':0}
        sources[source_key]['count']+=1
        types[source.type]=types.get(source.type,0)+1
        matrix=tuple(tuple(float(v) for v in row) for row in instance.matrix_world)
        if not all(math.isfinite(v) for row in matrix for v in row):
            raise ValueError('Instance has a non-finite transform; instance summary is unavailable')
        show_self+=bool(instance.show_self)
        # Evaluated bounding boxes are observations, not sampled/rendered
        # surfaces. Curves, volumes and nested component bounds stay excluded.
        if source.type=='MESH':
            corners=[tuple(float(v) for v in corner) for corner in source.bound_box]
            if not all(corner==(-1.0,-1.0,-1.0) for corner in corners):
                points=[tuple(math.fsum(matrix[i][j]*corner[j] for j in range(3))+matrix[i][3] for i in range(3)) for corner in corners]
                if not all(math.isfinite(v) for point in points for v in point):
                    raise ValueError('Instance has non-finite bounds; instance summary is unavailable')
                low=[min(point[i] for point in points) for i in range(3)]
                high=[max(point[i] for point in points) for i in range(3)]
                if bounds is None:bounds={'minimum':low,'maximum':high}
                else:
                    bounds['minimum']=[min(a,b) for a,b in zip(bounds['minimum'],low)]
                    bounds['maximum']=[max(a,b) for a,b in zip(bounds['maximum'],high)]
                bounded+=1
        if len(details)<_INSTANCE_LIMITS['detail_rows']:
            details.append({'source':identity,'type':source.type,'matrix_world':[list(row) for row in matrix],
                'persistent_id':list(instance.persistent_id),'show_self':bool(instance.show_self),
                'show_particles':bool(instance.show_particles)})
    return {'complete':True,'scope':'Current dependency-graph instances whose generating parent is this original object',
        'matching_instances':count,'types':types,'source_objects':sorted(sources.values(),key=lambda row:(row['identity']['name'],row['identity']['uid'] or '')),
        'source_identity_scope':'Native evaluated instance object original; anonymous generated geometry may identify the owner. Geometry Nodes input provenance is not traced.',
        'details':details,'details_complete':count<=len(details),'dependency_graph_entries_scanned':scanned,
        'show_self_count':show_self,'mesh_instance_world_bounds':bounds,'mesh_instances_with_bounds':bounded,
        'bounds_scope':'Union of evaluated mesh instance bounding boxes; excludes the owner mesh component and non-mesh instances',
        'full_render_geometry_verified':False,'limits':dict(_INSTANCE_LIMITS),
        'not_measured':['rendered_visibility','surface_geometry','nested_geometry_components','non_mesh_bounds','render_dependency_graph','geometry_nodes_input_provenance']}


def _measure_surface(mesh, matrix_world, tolerance):
    counts={"vertices":len(mesh.vertices),"edges":len(mesh.edges),"corners":len(mesh.loops)}
    if any(counts[key]>maximum for key,maximum in _SURFACE_LIMITS.items()):
        raise ValueError("Surface inspection budget exceeded; no partial geometry proof was returned: "+str(counts))
    matrix=tuple(tuple(float(v) for v in row) for row in matrix_world)
    points=[]
    for vertex in mesh.vertices:
        xyz=tuple(float(v) for v in vertex.co)
        # Keep affine calculations in Python doubles, including large world
        # translations, instead of quantizing intermediate mathutils vectors.
        point=tuple(math.fsum(matrix[i][j]*xyz[j] for j in range(3))+matrix[i][3] for i in range(3))
        if not all(math.isfinite(v) for v in point):
            raise ValueError("Mesh contains non-finite world coordinates; surface proof is unavailable")
        points.append(point)
    lengths=[math.dist(points[e.vertices[0]],points[e.vertices[1]]) for e in mesh.edges]
    mean=math.fsum(lengths)/len(lengths) if lengths else None
    smallest=min(lengths) if lengths else None
    largest=max(lengths) if lengths else None
    incidence=[0]*len(mesh.edges)
    sides={};max_distance=0.0;nonplanar=0;degenerate=0
    for polygon in mesh.polygons:
        indices=list(polygon.vertices);count=len(indices)
        sides[str(count)]=sides.get(str(count),0)+1
        for index in polygon.loop_indices:
            edge=mesh.loops[index].edge_index
            if not 0<=edge<len(incidence):
                raise ValueError("Polygon refers to an invalid mesh edge")
            incidence[edge]+=1
        if count<3:
            degenerate+=1;continue
        origin=points[indices[0]]
        offsets=[tuple(points[index][k]-origin[k] for k in range(3)) for index in indices]
        normal=[0.0,0.0,0.0]
        for i in range(1,count-1):
            a,b=offsets[i],offsets[i+1]
            normal[0]+=a[1]*b[2]-a[2]*b[1]
            normal[1]+=a[2]*b[0]-a[0]*b[2]
            normal[2]+=a[0]*b[1]-a[1]*b[0]
        magnitude=math.hypot(*normal)
        if magnitude==0.0:
            degenerate+=1;continue
        normal=tuple(v/magnitude for v in normal)
        center=tuple(math.fsum(v[k] for v in offsets)/count for k in range(3))
        distance=max(abs(math.fsum((v[k]-center[k])*normal[k] for k in range(3))) for v in offsets)
        max_distance=max(max_distance,distance)
        nonplanar+=distance>tolerance
    return {"complete":True,"component_scope":"object mesh component only","full_render_geometry_verified":False,
        "vertices":counts["vertices"],"edges":counts["edges"],"polygons":len(mesh.polygons),
        "coordinate_space":"world","distance_unit":"Blender unit",
        "polygon_sides":sides,
        "planarity":{"method":"area-normal plane through vertex centroid","tolerance":tolerance,
            "max_distance":max_distance,"nonplanar_faces":nonplanar,"degenerate_faces":degenerate},
        "edge_lengths":{"minimum":smallest,"maximum":largest,"mean":mean,
            "relative_range":(largest-smallest)/mean if mean else None,
            "zero_length_edges":sum(v==0.0 for v in lengths)},
        "topology":{"boundary_edges":sum(n==1 for n in incidence),"nonmanifold_edges":sum(n>2 for n in incidence),
            "loose_edges":sum(n==0 for n in incidence)},
        "limits":dict(_SURFACE_LIMITS),
        "not_measured":["unrealized_instances_or_non_mesh_components","self_intersections","vertex_manifoldness","winding_consistency","CAD_import","fabrication_suitability"]}


def _edge_tags(mesh, name):
    """Bounded edge-domain readback with exact counts and local endpoint examples."""
    from collections import Counter
    from array import array
    count=len(mesh.edges)
    if count>_SURFACE_LIMITS['edges']:
        raise ValueError("Edge tag inspection exceeds 200000 edges")
    attr=mesh.attributes.get(name)
    if attr is None:
        raise ValueError(f"Missing mesh attribute {name!r}")
    if attr.domain!='EDGE' or attr.data_type not in ('INT','BOOLEAN') or len(attr.data)!=count:
        raise ValueError(f"Expected EDGE INT or BOOLEAN, got {attr.domain} {attr.data_type}")
    values=array('i' if attr.data_type=='INT' else 'b',[0])*count
    if count:
        attr.data.foreach_get('value',values)
    counts=Counter(values)
    samples=[]
    for index,value in enumerate(values):
        if len(samples)>=64:break
        if not value:continue
        edge=mesh.edges[index]
        samples.append(dict(index=index,value=value,endpoints=[list(mesh.vertices[i].co) for i in edge.vertices]))
    return dict(name=name,data_type=attr.data_type,domain='EDGE',edges=count,
                counts={str(k):v for k,v in counts.most_common(64)},counts_complete=len(counts)<=64,
                nonzero_examples=samples,examples_complete=count-counts[0]==len(samples),space='local')


def inspect_mesh(name: str, surface_metrics: bool=False, evaluated: bool=True, planarity_tolerance: float=1e-6,
                 instance_summary: bool=False, edge_attribute: str="") -> dict:
    """Keep the default read cheap; opt into bounded actual surface measurements."""
    if type(surface_metrics) is not bool or type(evaluated) is not bool or type(instance_summary) is not bool:
        raise ValueError("surface_metrics, evaluated and instance_summary must be Booleans")
    if isinstance(planarity_tolerance,bool) or not isinstance(planarity_tolerance,(int,float)) or not math.isfinite(planarity_tolerance) or not 1e-12<=planarity_tolerance<=1000:
        raise ValueError("planarity_tolerance must be a finite world-unit distance between 1e-12 and 1000")
    import bpy
    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError("Expected an existing mesh object: " + name)
    mesh = obj.data
    result={"ok": True, "name": obj.name, "location": list(obj.location), "scale": list(obj.scale),
            'identity':{'name':obj.name_full,'uid':str(obj.session_uid) if hasattr(obj,'session_uid') else None},
            'data_identity':{'name':mesh.name_full,'uid':str(mesh.session_uid) if hasattr(mesh,'session_uid') else None},
            "vertices": len(mesh.vertices), "edges": len(mesh.edges), "polygons": len(mesh.polygons),
            "local_bounds": [list(corner) for corner in obj.bound_box],
            "local_bounds_source":"object.bound_box; may reflect evaluated modifiers", "scope": "Base mesh and local transform"}
    if not isinstance(edge_attribute,str) or len(edge_attribute)>255:
        raise ValueError("Expected an edge attribute name up to 255 characters")
    measure=bool(surface_metrics or edge_attribute)
    if (measure or instance_summary) and obj.mode=='EDIT':
        raise ValueError("Exit Edit Mode before surface or instance proof; stale geometry is not evaluated as current edit geometry")
    depsgraph=bpy.context.evaluated_depsgraph_get() if (measure and evaluated) or instance_summary else None
    if measure:
        temporary=None
        try:
            if evaluated:
                temporary=obj.evaluated_get(depsgraph)
                measured_mesh=temporary.to_mesh(preserve_all_data_layers=bool(edge_attribute),depsgraph=depsgraph)
                if measured_mesh is None:
                    raise ValueError("Blender did not provide an evaluated mesh")
                matrix=temporary.matrix_world
            else:
                measured_mesh=mesh;matrix=obj.matrix_world
            if edge_attribute:
                result['edge_attribute']=dict(_edge_tags(measured_mesh,edge_attribute),mesh_source='evaluated' if evaluated else 'base')
            if surface_metrics:
                observed=_measure_surface(measured_mesh,matrix,float(planarity_tolerance))
                observed.update(mesh_source='evaluated' if evaluated else 'base',scene_unit_system=bpy.context.scene.unit_settings.system,
                    scene_scale_length=float(bpy.context.scene.unit_settings.scale_length))
                result['surface_metrics']=observed
        finally:
            if temporary is not None:
                temporary.to_mesh_clear()
    if instance_summary:
        result['instance_summary']=_summarize_instances(obj,depsgraph)
    return result


def planar_metric_uvs(obj, scene):
    """Return per-loop UVs in meters for one planar surface, without editing it."""
    import math
    from mathutils import Vector
    if obj.type != 'MESH' or obj.mode != 'OBJECT' or obj.modifiers:
        raise ValueError('Choose an unmodified planar mesh in Object mode')
    if scene.unit_settings.system == 'NONE':
        raise ValueError('Set physical scene units first')
    mesh = obj.data
    if not mesh.polygons or len(mesh.loops) > _SURFACE_LIMITS['corners']:
        raise ValueError('Expected a nonempty surface within the corner budget')
    transform = obj.matrix_world.to_3x3()
    scale = scene.unit_settings.scale_length
    origin = mesh.vertices[mesh.loops[0].vertex_index].co
    def point(loop):
        return (transform @ (mesh.vertices[loop.vertex_index].co - origin)) * scale
    axis = point(mesh.loops[1])
    if not math.isfinite(axis.length) or axis.length < 1e-8:
        raise ValueError('Degenerate reference edge')
    axis.normalize()
    normal = Vector((0,0,0))
    for i in mesh.polygons[0].loop_indices:
        normal = axis.cross(point(mesh.loops[i]))
        if normal.length > 1e-8:
            break
    if not math.isfinite(normal.length) or normal.length <= 1e-8:
        raise ValueError('Degenerate reference face')
    normal.normalize()
    vertical = normal.cross(axis)
    result = []
    for loop in mesh.loops:
        p = point(loop)
        if not all(map(math.isfinite,p)) or abs(normal.dot(p)) > 1e-5:
            raise ValueError('Surface needs a non-planar mapping strategy')
        result.append((axis.dot(p),vertical.dot(p)))
    # A valid first face does not prove every projected triangle has area.
    mesh.calc_loop_triangles()
    if len(mesh.loop_triangles) != len(mesh.loops) - 2 * len(mesh.polygons):
        raise ValueError('Incomplete planar triangulation')
    for tri in mesh.loop_triangles:
        a,b,c = (result[i] for i in tri.loops)
        x,y = b[0]-a[0], b[1]-a[1]
        u,v = c[0]-a[0], c[1]-a[1]
        area = x*v-y*u
        if not math.isfinite(area) or abs(area) <= 1e-10 * max(x*x+y*y, u*u+v*v):
            raise ValueError('Collapsed UV triangle on face %d' % tri.polygon_index)
    return result


def _metric_scale(width_cm, height_cm):
    if any(type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in (width_cm,height_cm)):
        raise ValueError("Specify positive finite texture dimensions in centimeters")
    scales = [100.0/width_cm,100.0/height_cm,1.0]
    if not all(1e-30 <= v <= 1e30 for v in scales):
        raise ValueError("Texture dimensions exceed supported scale range")
    return scales


def preview_metric_uv(name: str, width_cm: float, height_cm: float):
    """Bounded read-only plan for flat surfaces with Point mapping and repeating images."""
    import bpy
    scales = _metric_scale(width_cm, height_cm)
    obj = bpy.context.view_layer.objects.get(name)
    if obj is None:
        raise ValueError("Mesh is missing from the active view layer")
    coords = planar_metric_uvs(obj,bpy.context.scene)
    return dict(read_only=True,object=_identity(obj),corners=len(coords),
                point_mapping_scale=scales,uv_sample_meters=coords[:8],
                uv_bounds_meters=[[min(v[i] for v in coords),max(v[i] for v in coords)] for i in (0,1)],
                scope="Proposed planar UVs in meters. Requires a repeating image and Point mapping. Existing material links have not been checked.")


def _metric_batch(names, width_cm, height_cm, material_name="", image_name=""):
    import bpy, hashlib
    from array import array
    if not isinstance(names,list) or not 1 <= len(names) <= 64 or len(set(names)) != len(names):
        raise ValueError('Specify 1-64 unique panels')
    target = _metric_scale(width_cm, height_cm)
    names = sorted(names)
    objects = [bpy.context.view_layer.objects[n] for n in names]
    mat = objects[0].active_material
    if not mat or mat.library or not mat.node_tree or mat.node_tree.animation_data or mat.users != len(objects):
        raise ValueError('Require a local static material used only by the requested panels')
    tree = mat.node_tree
    def source(socket, kind, output):
        if len(socket.links)!=1:
            raise ValueError('Missing shader connection')
        link=socket.links[0]
        node=link.from_node
        if node.type!=kind or node.mute or not link.is_valid or link.from_socket.name!=output:
            raise ValueError('Unsupported material path')
        return node
    shader=source(tree.get_output_node('ALL').inputs['Surface'],'BSDF_PRINCIPLED','BSDF')
    image=source(shader.inputs['Base Color'],'TEX_IMAGE','Color')
    mapping=source(image.inputs['Vector'],'MAPPING','Vector')
    source(mapping.inputs['Vector'],'TEX_COORD','UV')
    if (not image.image or image.extension!='REPEAT' or image.projection!='FLAT'
            or mapping.vector_type!='POINT' or any(mapping.inputs[k].is_linked for k in ('Rotation','Scale','Location'))
            or any(mapping.inputs['Rotation'].default_value) or len(mapping.outputs['Vector'].links)!=1):
        raise ValueError('Require a single flat repeating image and unrotated Point mapping')
    if (material_name and mat.name!=material_name) or (image_name and image.image.name!=image_name):
        raise ValueError('Named material or image does not match the active shader path')
    scale=mapping.inputs['Scale']
    stamp=hashlib.sha256(repr((mat.session_uid,mat.name,image.image.session_uid,image.image.name,mapping.name,tuple(scale.default_value),
                               float(width_cm),float(height_cm))).encode())
    rows=[]
    total=0
    for obj in objects:
        mesh=obj.data
        if (obj.type!='MESH' or mesh.users!=1 or mesh.library or obj.library or
                len(obj.material_slots)!=1 or obj.active_material!=mat or not mesh.uv_layers.active
                or not mesh.uv_layers.active.active_render):
            raise ValueError('Each panel needs private local geometry and one active render UV')
        total+=len(mesh.loops)
        if total>400000:
            raise ValueError('Panel group exceeds corner budget')
        layer=mesh.uv_layers.active
        old=array('f',[0.0])*(2*len(mesh.loops))
        layer.data.foreach_get('uv',old)
        new=array('f',(a for pair in planar_metric_uvs(obj,bpy.context.scene) for a in pair))
        stamp.update(repr((obj.session_uid,mesh.session_uid,layer.name,obj.name)).encode())
        stamp.update(old)
        stamp.update(new)
        rows.append((mesh,layer,old,new))
    return dict(context_fingerprint=stamp.hexdigest(),objects=names,material=mat.name,image=image.image.name,
                corners=total,point_mapping_scale=target,read_only=True),rows,scale


def preview_metric_panels(names, width_cm, height_cm, material_name="", image_name=""):
    return _metric_batch(names,width_cm,height_cm,material_name,image_name)[0]


def apply_metric_panels(names,width_cm,height_cm,expected_context_fingerprint,material_name="",image_name=""):
    report,rows,scale=_metric_batch(names,width_cm,height_cm,material_name,image_name)
    if report['context_fingerprint']!=expected_context_fingerprint:
        raise ValueError('Panel preview changed. Preview again.')
    previous=tuple(scale.default_value)
    changed=[]
    try:
        for mesh,layer,old,new in rows:
            changed.append((mesh,layer,old))
            layer.data.foreach_set('uv',new)
            mesh.update()
            check=new[:]
            layer.data.foreach_get('uv',check)
            if check!=new:
                raise RuntimeError('UV readback failed')
        scale.default_value=report['point_mapping_scale']
        if not all(math.isclose(a,b,rel_tol=1e-6) for a,b in zip(scale.default_value,report['point_mapping_scale'])):
            raise RuntimeError('Mapping scale readback failed')
    except Exception as failure:
        errors=[]
        try:
            if tuple(scale.default_value)!=previous:
                scale.default_value=previous
            if tuple(scale.default_value)!=previous:
                raise RuntimeError('scale readback mismatch')
        except Exception as exc:
            errors.append(f'mapping: {exc}')
        for index,(mesh,layer,old) in reversed(list(enumerate(changed))):
            try:
                layer.data.foreach_set('uv',old)
                mesh.update()
                check=old[:]
                layer.data.foreach_get('uv',check)
                if check!=old:
                    raise RuntimeError('UV readback mismatch')
            except Exception as exc:
                errors.append(f"{report['objects'][index]}: {exc}")
        if errors:
            raise RuntimeError('Panel restoration incomplete: '+' | '.join(errors)) from failure
        raise
    return dict(report,read_only=False,applied=True)


def inspect_metric_panels(names,width_cm,height_cm,material_name="",image_name=""):
    report,rows,scale=_metric_batch(names,width_cm,height_cm,material_name,image_name)
    mismatches=[name for name,(_,_,current,expected) in zip(report['objects'],rows) if current!=expected]
    actual=list(scale.default_value)
    matched=all(math.isclose(a,b,rel_tol=1e-6) for a,b in zip(actual,report['point_mapping_scale']))
    return dict(report,ok=matched and not mismatches,actual_scale=actual,uv_mismatches=mismatches)
