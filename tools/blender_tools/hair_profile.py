"""Editable Blender hair cross-sections with live surface-weight sampling."""
import hashlib
import json


def preview_hair_profile(hair, surface, profile, vertex_group):
    import bpy
    from blender_tools.development_context import collect_development_context
    ctx = collect_development_context([hair, surface, profile], max_chars=48000)
    if not ctx.get("safe_to_bind") or not ctx.get("ok"):
        raise ValueError("Resolve the hair, emitter and profile before editing")
    strands, mesh, shape = (bpy.data.objects[n] for n in (hair, surface, profile))
    if (strands.type, mesh.type, shape.type) != ("CURVES", "MESH", "CURVE"):
        raise ValueError("Choose hair Curves, a mesh surface and a curve profile")
    if not strands.select_get() or bpy.context.active_object != strands or bpy.context.mode != "OBJECT":
        raise ValueError("Make the hair the active selection in Object mode")
    if strands.library or strands.override_library or any(o.modifiers for o in (strands, mesh, shape)):
        raise ValueError("Use editable hair and unmodified source geometry")
    if len(shape.data.splines) != 1 or not shape.data.splines[0].use_cyclic_u:
        raise ValueError("Use one closed profile spline")
    group = mesh.vertex_groups.get(vertex_group)
    if not group or not mesh.data.polygons or len(mesh.data.vertices)>200000:
        raise ValueError("Provide an existing width group on a surface up to 200,000 vertices")
    digest = hashlib.sha256(json.dumps([ctx["fingerprints"],group.index,vertex_group],sort_keys=True).encode())
    weighted = 0
    for vertex in mesh.data.vertices:
        for entry in vertex.groups:
            if entry.group == group.index and entry.weight > 0:
                digest.update(repr((vertex.index,entry.weight)).encode())
                weighted += 1
    if not weighted:
        raise ValueError("Width group contains no positive weights")
    return dict(ok=True, read_only=True, weighted_vertices=weighted, context_fingerprint=digest.hexdigest())


def apply_hair_profile(hair, surface, profile, vertex_group, expected_context_fingerprint):
    import bpy
    if preview_hair_profile(hair,surface,profile,vertex_group)["context_fingerprint"] != expected_context_fingerprint:
        raise ValueError("Hair, profile or surface weights changed. Preview again.")
    strands = bpy.data.objects[hair]
    tree = bpy.data.node_groups.new(hair+" Hair Profile","GeometryNodeTree")
    modifier = None
    try:
        for direction in ("INPUT","OUTPUT"):
            tree.interface.new_socket(name="Geometry",in_out=direction,socket_type="NodeSocketGeometry")
        for label,kind,value,minimum in (("Spacing","Float",.5,.0001),("Profile Resolution","Int",4,3),("Width","Float",.1,0.)):
            socket=tree.interface.new_socket(name=label,in_out="INPUT",socket_type="NodeSocket"+kind)
            socket.min_value=minimum
            socket.default_value=value
        def node(kind,x,y):
            item=tree.nodes.new(kind)
            item.location=(x,y)
            return item
        def link(src,out,dst,slot):
            tree.links.new(src.outputs[out],dst.inputs[slot])
        controls=node("NodeGroupInput",-1000,400)
        result=node("NodeGroupOutput",500,400)
        length=node("GeometryNodeResampleCurve",-400,500)
        if length.inputs.get("Mode") is not None:
            length.inputs["Mode"].default_value="Length"
        else:
            length.mode="LENGTH"
        link(controls,"Geometry",length,"Curve")
        link(controls,"Spacing",length,"Length")
        section=node("GeometryNodeObjectInfo",-1000,100)
        section.inputs["Object"].default_value=bpy.data.objects[profile]
        count=node("GeometryNodeResampleCurve",-400,100)
        link(section,"Geometry",count,"Curve")
        link(controls,"Profile Resolution",count,"Count")
        emitter=node("GeometryNodeObjectInfo",-1000,-300)
        emitter.transform_space="RELATIVE"
        emitter.inputs["Object"].default_value=bpy.data.objects[surface]
        attr=node("GeometryNodeInputNamedAttribute",-1000,-650)
        attr.data_type="FLOAT"
        attr.inputs["Name"].default_value=vertex_group
        sample=node("GeometryNodeSampleNearestSurface",-620,-350)
        sample.data_type="FLOAT"
        link(emitter,"Geometry",sample,"Mesh")
        link(attr,"Attribute",sample,"Value")
        link(node("GeometryNodeInputPosition",-1000,-900),"Position",sample,"Sample Position")
        width=node("ShaderNodeMath",-260,-300)
        width.operation="MULTIPLY"
        link(sample,"Value",width,0)
        link(controls,"Width",width,1)
        tube=node("GeometryNodeCurveToMesh",100,400)
        link(length,"Curve",tube,"Curve")
        link(count,"Curve",tube,"Profile Curve")
        link(width,0,tube,"Scale")
        link(tube,"Mesh",result,"Geometry")
        modifier=strands.modifiers.new("Editable Hair Profile","NODES")
        modifier.node_group=tree
        strands.update_tag()
        bpy.context.view_layer.update()
        _probe_controls(strands, modifier, section, count)
        return inspect_hair_profile(hair, surface, profile, vertex_group)
    except Exception:
        if modifier is not None:
            strands.modifiers.remove(modifier)
        if not tree.users:
            bpy.data.node_groups.remove(tree)
        raise


def inspect_hair_profile(hair, surface, profile, vertex_group):
    import bpy
    strands = bpy.data.objects[hair]
    modifier, = strands.modifiers
    tree = modifier.node_group
    controls = {s.name for s in tree.interface.items_tree
                if s.item_type == "SOCKET" and s.in_out == "INPUT"}
    if not {"Spacing", "Profile Resolution", "Width"} <= controls:
        raise ValueError("Missing hair profile controls")
    sources = {n.inputs["Object"].default_value for n in tree.nodes
               if n.bl_idname == "GeometryNodeObjectInfo" and n.outputs["Geometry"].is_linked}
    if sources != {bpy.data.objects[surface], bpy.data.objects[profile]}:
        raise ValueError("Unexpected surface or cross-section connection")
    if not any(n.bl_idname == "GeometryNodeInputNamedAttribute" and
               n.inputs["Name"].default_value == vertex_group and n.outputs["Attribute"].is_linked
               for n in tree.nodes):
        raise ValueError("Missing width attribute connection")
    evaluated = strands.evaluated_get(bpy.context.evaluated_depsgraph_get())
    geometry = bpy.types.GeometrySet.from_evaluated_object(evaluated)
    mesh = geometry.mesh
    if mesh is None or not mesh.polygons or not any(face.area > 0 for face in mesh.polygons):
        raise ValueError("Hair generated no visible surface")
    return dict(ok=True, modifier=modifier.name, group=tree.name,
                vertices=len(mesh.vertices), faces=len(mesh.polygons))


def _probe_controls(strands, modifier, section, count):
    from array import array
    import bpy
    tree = modifier.node_group

    def signature():
        strands.update_tag()
        bpy.context.view_layer.update()
        obj = strands.evaluated_get(bpy.context.evaluated_depsgraph_get())
        geometry = bpy.types.GeometrySet.from_evaluated_object(obj)
        mesh = geometry.mesh
        if mesh is None or not 0 < len(mesh.vertices) <= 1000000:
            raise ValueError("Use a smaller nonempty hair selection for verification")
        coords = array('f', [0]) * (3 * len(mesh.vertices))
        mesh.vertices.foreach_get("co", coords)
        return len(mesh.vertices), hashlib.sha256(coords).digest()

    initial = signature()
    for label, value in (("Spacing", .25), ("Profile Resolution", 5), ("Width", .15)):
        key = tree.interface.items_tree[label].identifier
        previous = modifier[key]
        try:
            modifier[key] = value
            current = signature()
            if current == initial or (label != "Width" and current[0] == initial[0]):
                raise ValueError(label + " did not change the evaluated hair")
        finally:
            modifier[key] = previous
    # Perturb only the profile geometry entering the new graph.
    scale = tree.nodes.new("GeometryNodeTransform")
    try:
        scale.inputs["Scale"].default_value = (1.25, 1.25, 1.25)
        tree.links.new(section.outputs["Geometry"], scale.inputs["Geometry"])
        tree.links.new(scale.outputs["Geometry"], count.inputs["Curve"])
        if signature() == initial:
            raise ValueError("The cross-section did not affect the hair")
    finally:
        tree.nodes.remove(scale)
        tree.links.new(section.outputs["Geometry"], count.inputs["Curve"])
    if signature() != initial:
        raise ValueError("Hair did not return to the original generated shape")
