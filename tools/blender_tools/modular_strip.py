"""Author an editable, bounded Geometry Nodes strip from a module collection."""

from hashlib import sha256
import json
import math

import bpy


_NAME_SUFFIX = " Modular Strip"


def _bounds(obj, *, mesh_required=True):
    if obj.type != "MESH" or not obj.data.vertices or (mesh_required and obj.modifiers):
        raise ValueError("Use a plain mesh with vertices and no existing modifiers.")
    xs = [v[0] for v in obj.bound_box]
    if not all(math.isfinite(x) for x in xs) or max(xs)-min(xs) <= 1e-6:
        raise ValueError("Every source and the carrier must have a positive finite local X width.")
    return [min(xs),max(xs)]


def _capture(target, modules, seed, max_picks):
    if bpy.app.version < (4, 0, 0) or bpy.context.mode != "OBJECT":
        raise ValueError("Use Blender 4.0 or newer in Object Mode.")
    if any(type(v) is not str or not 1 <= len(v) <= 44 for v in (target, modules)):
        raise ValueError("Provide exact carrier and module collection names.")
    if type(seed) is not int or not 0 <= seed <= 2147483647 or type(max_picks) is not int or not 1 <= max_picks <= 256:
        raise ValueError("Provide a nonnegative 32-bit seed and a placement cap from 1 to 256.")
    obj = bpy.context.scene.objects.get(target)
    collection = bpy.data.collections.get(modules)
    if obj is None or obj.library or obj.override_library or not obj.is_editable:
        raise ValueError("Choose one editable carrier in the current scene.")
    if collection is None or collection.children or obj in list(collection.objects) or not 1 <= len(collection.objects) <= 64:
        raise ValueError("Use one collection with 1 to 64 direct module meshes. Exclude the carrier and child collections.")
    if bpy.data.node_groups.get(target+_NAME_SUFFIX):
        raise ValueError("A node group already uses the planned name.")
    state = {
        "carrier": [obj.name, obj.session_uid, obj.data.session_uid if obj.type=="MESH" else 0, _bounds(obj)],
        "collection": [collection.name, collection.session_uid],
        "scene": [bpy.context.scene.name, bpy.context.scene.session_uid, bpy.data.filepath],
        "modules": [[m.name,m.session_uid,m.data.session_uid if m.type=="MESH" else 0,_bounds(m)]
                    for m in sorted(collection.objects, key=lambda m:m.name)],
        "seed": seed, "max_picks": max_picks,
    }
    key = sha256(json.dumps(state, sort_keys=True, allow_nan=False).encode()).hexdigest()
    return obj, collection, state, key


def preview_modular_strip(target, modules, seed=0, max_picks=128):
    """Read exact carrier and source pool without changing scene data."""
    _, _, state, key = _capture(target,modules,seed,max_picks)
    return {"ok":True,"read_only":True,"target":target,"carrier_bounds":state["carrier"][-1],
            "modules":[{"name":row[0],"local_x_width":row[-1][1]-row[-1][0]} for row in state["modules"]],
            "context_fingerprint":key}


def _build(group, collection, seed, max_picks):
    def socket(name, direction, typ, value=None, bounds=None):
        s=group.interface.new_socket(name=name,in_out=direction,socket_type="NodeSocket"+typ)
        if bounds:s.min_value,s.max_value=bounds
        if value is not None:s.default_value=value
    socket("Geometry","INPUT","Geometry")
    socket("Geometry","OUTPUT","Geometry")
    socket("Modules","INPUT","Collection",collection)
    socket("Seed","INPUT","Int",seed,(0,2147483647))
    socket("Max Picks","INPUT","Int",max_picks,(1,256))

    def node(kind,label,x,y):
        n=group.nodes.new(kind)
        n.name=n.label=label
        n.location=(x,y)
        return n
    def math_node(operation,label,x,y):
        n=node("ShaderNodeMath",label,x,y);n.operation=operation;return n
    def bit(operation,label,x,y):
        n=node("FunctionNodeBooleanMath",label,x,y);n.operation=operation;return n
    def compare(operation,label,x,y):
        n=node("FunctionNodeCompare",label,x,y);n.data_type="FLOAT";n.operation=operation;return n
    def typed(items,name,kind):
        return next(s for s in items if s.name==name and s.type==kind and s.enabled)
    link=group.links.new
    start=node("NodeGroupInput","Editable Carrier, Collection and Seed",-1120,500)
    end=node("NodeGroupOutput","Packed Module Instances",1240,490)
    carrier=node("GeometryNodeBoundBox","Measure Carrier Bounds",-920,500)
    left=node("ShaderNodeSeparateXYZ","Carrier Start X",-700,640)
    right=node("ShaderNodeSeparateXYZ","Carrier End X",-700,420)
    link(start.outputs["Geometry"],carrier.inputs["Geometry"])
    link(carrier.outputs["Min"],left.inputs["Vector"])
    link(carrier.outputs["Max"],right.inputs["Vector"])

    pool=node("GeometryNodeCollectionInfo","Live Module Collection",-920,-10)
    pool.inputs["Separate Children"].default_value=True
    pool.inputs["Reset Children"].default_value=True
    link(start.outputs["Modules"],pool.inputs["Collection"])
    domain=node("GeometryNodeAttributeDomainSize","Count Current Modules",-700,-10)
    domain.component="INSTANCES"
    max_index=math_node("SUBTRACT","Last Valid Module Index",-490,-10)
    max_index.inputs[1].default_value=1
    link(pool.outputs["Instances"],domain.inputs["Geometry"])
    link(domain.outputs["Instance Count"],max_index.inputs[0])
    nonempty=compare("GREATER_THAN","Require a Module Pool",-490,-200)
    link(domain.outputs["Instance Count"],typed(nonempty.inputs,"A","VALUE"))
    typed(nonempty.inputs,"B","VALUE").default_value=0
    cap=math_node("MINIMUM","Limit Work to 256 Picks",-470,760)
    cap.inputs[1].default_value=256
    link(start.outputs["Max Picks"],cap.inputs[0])

    first=node("GeometryNodeRepeatInput","Carry the Cursor and Stop State",-220,500)
    last=node("GeometryNodeRepeatOutput","Collect Only the Fitting Prefix",1020,490)
    last.repeat_items.new("FLOAT","Cursor")
    last.repeat_items.new("BOOLEAN","Open")
    first.pair_with_output(last)
    link(cap.outputs[0],first.inputs["Iterations"])
    link(left.outputs["X"],first.inputs["Cursor"])
    link(nonempty.outputs["Result"],first.inputs["Open"])

    random=node("FunctionNodeRandomValue","Pick One Module Per Iteration",0,-90)
    random.data_type="INT"
    typed(random.inputs,"Min","INT").default_value=0
    link(max_index.outputs[0],typed(random.inputs,"Max","INT"))
    link(first.outputs["Iteration"],random.inputs["ID"])
    link(start.outputs["Seed"],random.inputs["Seed"])
    origin=node("GeometryNodeMeshLine","One Sample Point",0,-410)
    origin.inputs["Count"].default_value=1
    chosen=node("GeometryNodeInstanceOnPoints","Choose Only the Sampled Instance",220,-110)
    chosen.inputs["Pick Instance"].default_value=True
    link(origin.outputs["Mesh"],chosen.inputs["Points"])
    link(first.outputs["Open"],chosen.inputs["Selection"])
    link(pool.outputs["Instances"],chosen.inputs["Instance"])
    link(typed(random.outputs,"Value","INT"),chosen.inputs["Instance Index"])
    real=node("GeometryNodeRealizeInstances","Measure Only the Picked Module",220,-490)
    link(chosen.outputs["Instances"],real.inputs["Geometry"])
    box=node("GeometryNodeBoundBox","Actual Module Bounds",440,-440)
    link(real.outputs["Geometry"],box.inputs["Geometry"])
    low=node("ShaderNodeSeparateXYZ","Module Left Offset",630,-430)
    high=node("ShaderNodeSeparateXYZ","Module Right Offset",630,-630)
    link(box.outputs["Min"],low.inputs["Vector"])
    link(box.outputs["Max"],high.inputs["Vector"])
    width=math_node("SUBTRACT","Measure Actual Module Width",840,-590)
    link(high.outputs["X"],width.inputs[0]);link(low.outputs["X"],width.inputs[1])

    advance=math_node("ADD","Candidate End X",840,-250)
    link(first.outputs["Cursor"],advance.inputs[0]);link(width.outputs[0],advance.inputs[1])
    fits=compare("LESS_EQUAL","Reject Overshooting Pick",1030,-220)
    link(advance.outputs[0],typed(fits.inputs,"A","VALUE"))
    link(right.outputs["X"],typed(fits.inputs,"B","VALUE"))
    positive=compare("GREATER_THAN","Reject Empty or Zero Width Pick",1030,-460)
    link(width.outputs[0],typed(positive.inputs,"A","VALUE"))
    typed(positive.inputs,"B","VALUE").default_value=0.000001
    valid=bit("AND","Check Fit and Width",1250,-230)
    link(fits.outputs["Result"],valid.inputs[0]);link(positive.outputs["Result"],valid.inputs[1])
    accept=bit("AND","Stop Permanently at First Rejection",1460,-230)
    link(first.outputs["Open"],accept.inputs[0]);link(valid.outputs[0],accept.inputs[1])
    link(accept.outputs[0],last.inputs["Open"])

    offset=math_node("SUBTRACT","Align Module Left Edge to Cursor",630,-30)
    link(first.outputs["Cursor"],offset.inputs[0]);link(low.outputs["X"],offset.inputs[1])
    vector=node("ShaderNodeCombineXYZ","Move Along Carrier Local X",840,10)
    link(offset.outputs[0],vector.inputs["X"])
    translated=node("GeometryNodeTranslateInstances","Place Without Resizing",1040,50)
    translated.inputs["Local Space"].default_value=False
    link(chosen.outputs["Instances"],translated.inputs["Instances"])
    link(vector.outputs["Vector"],translated.inputs["Translation"])
    keep=node("GeometryNodeSwitch","Drop First Overshoot and All Later Picks",1650,100)
    keep.input_type="GEOMETRY"
    link(accept.outputs[0],keep.inputs["Switch"]);link(translated.outputs["Instances"],keep.inputs["True"])
    join=node("GeometryNodeJoinGeometry","Append One Independent Instance",1840,320)
    link(keep.outputs["Output"],join.inputs["Geometry"]);link(first.outputs["Geometry"],join.inputs["Geometry"])
    link(join.outputs["Geometry"],last.inputs["Geometry"])
    cursor=node("GeometryNodeSwitch","Advance Only for a Fitting Module",1650,-300)
    cursor.input_type="FLOAT"
    link(accept.outputs[0],cursor.inputs["Switch"])
    link(advance.outputs[0],cursor.inputs["True"]);link(first.outputs["Cursor"],cursor.inputs["False"])
    link(cursor.outputs["Output"],last.inputs["Cursor"])
    last.location=(2060,500);end.location=(2280,500)
    link(last.outputs["Geometry"],end.inputs["Geometry"])


def build_modular_strip(target, modules, expected_context_fingerprint, seed=0, max_picks=128):
    """Attach one reviewed graph to the carrier. Never move sources, select or save."""
    obj,collection,state,key=_capture(target,modules,seed,max_picks)
    if key!=expected_context_fingerprint:
        raise ValueError("The carrier or collection changed after preview. Review the current data.")
    group=modifier=None
    try:
        group=bpy.data.node_groups.new(target+_NAME_SUFFIX,"GeometryNodeTree")
        _build(group,collection,seed,max_picks)
        modifier=obj.modifiers.new("Pack Modules Along X","NODES")
        modifier.node_group=group
        return {"ok":True,"audit":{"target":target,"target_uid":obj.session_uid,"group":group.name,
                                   "group_uid":group.session_uid,"modifier":modifier.name,"collection":collection.name}}
    except Exception:
        if modifier is not None:obj.modifiers.remove(modifier)
        if group is not None:bpy.data.node_groups.remove(group)
        raise


def inspect_modular_strip(audit):
    """Read the exact modifier, collection and native feedback wiring."""
    obj=bpy.context.scene.objects.get(audit["target"])
    group=bpy.data.node_groups.get(audit["group"])
    if not obj or not group or obj.session_uid!=audit["target_uid"] or group.session_uid!=audit["group_uid"]:
        return {"ok":False,"reason":"The modifier target or group changed."}
    mod=obj.modifiers.get(audit["modifier"])
    sockets={s.name:s for s in group.interface.items_tree if s.item_type=="SOCKET" and s.in_out=="INPUT"}
    first=group.nodes.get("Carry the Cursor and Stop State")
    last=group.nodes.get("Collect Only the Fitting Prefix")
    names={(l.from_node.name,l.from_socket.name,l.to_node.name,l.to_socket.name) for l in group.links if l.is_valid}
    needed={("Stop Permanently at First Rejection","Boolean",last.name,"Open"),
            ("Advance Only for a Fitting Module","Output",last.name,"Cursor"),
            ("Append One Independent Instance","Geometry",last.name,"Geometry")} if last else set()
    collection=sockets.get("Modules")
    return {"ok":bool(mod and mod.node_group==group and first and last and first.paired_output==last
                      and collection and collection.default_value and collection.default_value.name==audit["collection"]
                      and "Seed" in sockets and bool(needed) and needed.issubset(names)),
            "target":obj.name,"interface":list(sockets),"linked_edges":len(names)}
