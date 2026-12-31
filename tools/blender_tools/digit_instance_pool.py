"""Editable Geometry Nodes digit pool for procedurally instanced grids."""

import re

import bpy


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _-]{0,37}", value):
        raise ValueError("Use a unique object name of up to 38 ordinary characters.")
    return value


def _int_socket(sockets):
    return next(socket for socket in sockets if socket.type == "INT" and socket.enabled
                and socket.name in {"Min", "Max", "Value"})


def create_digit_instance_pool(name: str, digits: str = "0123456789", columns: int = 12,
                               rows: int = 12, seed: int = 7) -> dict:
    """Author a new local, editable grid and single dynamically sized glyph pool. Never replace or save assets."""
    name = _name(name)
    if not isinstance(digits, str) or not re.fullmatch(r"[0-9]{1,10}", digits) or len(set(digits)) != len(digits):
        raise ValueError("Use one to ten distinct ASCII digits in pool order.")
    if any(type(v) is not int or not 2 <= v <= 32 for v in (columns, rows)):
        raise ValueError("Use 2 to 32 grid points per side.")
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError("Use a nonnegative 32-bit random seed.")
    if bpy.app.version < (4, 0, 0) or bpy.context.mode != "OBJECT":
        raise ValueError("Use Blender 4.0 or later in Object Mode.")
    mesh_name, group_name = name + " Mesh", name + " Digit Pool"
    if bpy.data.objects.get(name) or bpy.data.meshes.get(mesh_name) or bpy.data.node_groups.get(group_name):
        raise ValueError("That object or one of its generated asset names already exists.")
    if bpy.context.scene is None:
        raise ValueError("Open a target Blender scene.")
    mesh = obj = group = None
    try:
        mesh = bpy.data.meshes.new(mesh_name)
        obj = bpy.data.objects.new(name, mesh)
        group = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
        for output in ("Geometry", "Pool"):
            group.interface.new_socket(name=output, in_out="OUTPUT", socket_type="NodeSocketGeometry")
        for key, st, value, limits in (
            ("Digits", "NodeSocketString", digits, None),
            ("Columns", "NodeSocketInt", columns, (2, 32)),
            ("Rows", "NodeSocketInt", rows, (2, 32)),
            ("Seed", "NodeSocketInt", seed, (0, 2147483647)),
        ):
            socket = group.interface.new_socket(name=key, in_out="INPUT", socket_type=st)
            if limits:
                socket.min_value, socket.max_value = limits
            socket.default_value = value

        def node(node_type, label, xy):
            n = group.nodes.new(node_type)
            n.name = n.label = label
            n.location = xy
            return n

        source = node("NodeGroupInput", "Editable Inputs", (-1000, 260))
        sink = node("NodeGroupOutput", "Glyph Grid and Pool", (900, 260))
        glyphs = node("GeometryNodeStringToCurves", "Generate Glyph Curves", (-790, 260))
        glyphs.inputs["Size"].default_value = 0.66
        position = node("GeometryNodeInputPosition", "Read Glyph Instance Origins", (-790, -310))
        negate = node("ShaderNodeVectorMath", "Cancel Text Layout Offset", (-570, -310))
        negate.operation = "SCALE"
        negate.inputs["Scale"].default_value = -1.0
        center = node("GeometryNodeTranslateInstances", "Place Each Glyph at Its Own Origin", (-360, 260))
        center.inputs["Local Space"].default_value = False
        pool = node("GeometryNodeJoinGeometry", "Live Pool of Individual Glyph Instances", (-140, 260))
        domain = node("GeometryNodeAttributeDomainSize", "Read Current Pool Length", (70, 30))
        domain.component = "INSTANCES"
        last = node("ShaderNodeMath", "Maximum Valid Index", (290, 30))
        last.operation = "SUBTRACT"
        last.inputs[1].default_value = 1.0
        random = node("FunctionNodeRandomValue", "Choose One Glyph Per Point", (490, 30))
        random.data_type = "INT"
        grid = node("GeometryNodeMeshGrid", "Editable Grid Points", (270, 630))
        grid.inputs["Size X"].default_value = 24.0
        grid.inputs["Size Y"].default_value = 24.0
        pick = node("GeometryNodeInstanceOnPoints", "Pick Individual Glyph", (690, 260))
        pick.inputs["Pick Instance"].default_value = True
        link = group.links.new
        link(source.outputs["Digits"], glyphs.inputs["String"])
        link(position.outputs["Position"], negate.inputs[0])
        link(glyphs.outputs["Curve Instances"], center.inputs["Instances"])
        link(negate.outputs["Vector"], center.inputs["Translation"])
        link(center.outputs["Instances"], pool.inputs["Geometry"])
        link(pool.outputs["Geometry"], sink.inputs["Pool"])
        link(pool.outputs["Geometry"], domain.inputs["Geometry"])
        link(pool.outputs["Geometry"], pick.inputs["Instance"])
        link(domain.outputs["Instance Count"], last.inputs[0])
        link(last.outputs["Value"], next(s for s in random.inputs if s.name == "Max" and s.enabled and s.type == "INT"))
        link(source.outputs["Seed"], random.inputs["Seed"])
        link(_int_socket(random.outputs), pick.inputs["Instance Index"])
        for key, target in (("Columns", "Vertices X"), ("Rows", "Vertices Y")):
            link(source.outputs[key], grid.inputs[target])
        link(grid.outputs["Mesh"], pick.inputs["Points"])
        link(pick.outputs["Instances"], sink.inputs["Geometry"])
        modifier = obj.modifiers.new("Editable Digit Instance Pool", "NODES")
        modifier.node_group = group
        for socket in group.interface.items_tree:
            if socket.item_type == "SOCKET" and socket.in_out == "INPUT":
                modifier[socket.identifier] = socket.default_value
        bpy.context.scene.collection.objects.link(obj)
        return {"ok": True, "name": obj.name}
    except Exception:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
        if group is not None and not group.users:
            bpy.data.node_groups.remove(group)
        if mesh is not None and not mesh.users:
            bpy.data.meshes.remove(mesh)
        raise


def inspect_digit_instance_pool(name: str) -> dict:
    """Read the live modifier inputs and confirm wiring of the generated pool. Does not claim rendered or evaluated geometry."""
    obj = bpy.context.scene.objects.get(_name(name))
    group = bpy.data.node_groups.get(name + " Digit Pool")
    if obj is None or group is None:
        raise ValueError("The digit-pool object or its exact node group is missing.")
    modifier = obj.modifiers.get("Editable Digit Instance Pool")
    if modifier is None or modifier.type != "NODES" or modifier.node_group != group:
        raise ValueError("The object no longer uses its generated digit-pool modifier.")
    nodes = group.nodes
    edges = {(e.from_node.name, e.from_socket.name, e.to_node.name, e.to_socket.name) for e in group.links if e.is_valid}
    live = "Live Pool of Individual Glyph Instances"
    pick = nodes.get("Pick Individual Glyph")
    linked = all(row in edges for row in (
        ("Editable Inputs", "Digits", "Generate Glyph Curves", "String"),
        ("Generate Glyph Curves", "Curve Instances", "Place Each Glyph at Its Own Origin", "Instances"),
        ("Place Each Glyph at Its Own Origin", "Instances", live, "Geometry"),
        (live, "Geometry", "Pick Individual Glyph", "Instance"),
        (live, "Geometry", "Read Current Pool Length", "Geometry"),
        ("Read Current Pool Length", "Instance Count", "Maximum Valid Index", "Value"),
        ("Maximum Valid Index", "Value", "Choose One Glyph Per Point", "Max"),
        ("Choose One Glyph Per Point", "Value", "Pick Individual Glyph", "Instance Index"),
        ("Editable Grid Points", "Mesh", "Pick Individual Glyph", "Points"),
        ("Pick Individual Glyph", "Instances", "Glyph Grid and Pool", "Geometry"),
    ))
    return {"name": obj.name, "uses_live_instance_pool": bool(
        linked and pick and pick.bl_idname == "GeometryNodeInstanceOnPoints" and pick.inputs["Pick Instance"].default_value),
        **{s.name.lower(): modifier.get(s.identifier) for s in group.interface.items_tree
           if s.item_type == "SOCKET" and s.in_out == "INPUT"}}
