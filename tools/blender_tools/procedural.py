"""Reviewed, idempotent Blender procedural-model authoring operations."""

from __future__ import annotations

import json
import math


def _material(bpy, name, color, metallic, roughness):
    material = bpy.data.materials.get(name)
    if material is not None:
        return material
    material = bpy.data.materials.new(name)
    material.diffuse_color = (*color, 1.0)
    material.metallic = float(metallic)
    material.roughness = float(roughness)
    material.use_nodes = True
    principled = material.node_tree.nodes.get("Principled BSDF")
    if principled:
        principled.inputs["Base Color"].default_value = (*color, 1.0)
        principled.inputs["Metallic"].default_value = float(metallic)
        principled.inputs["Roughness"].default_value = float(roughness)
    return material


def _input_socket(group, name):
    return next(
        item
        for item in group.interface.items_tree
        if getattr(item, "in_out", "") == "INPUT" and item.name == name
    )


def _build_wall_group(bpy, group_name, stone, metal):
    existing = bpy.data.node_groups.get(group_name)
    if existing and existing.users == 0:
        bpy.data.node_groups.remove(existing)
    elif existing:
        return existing

    group = bpy.data.node_groups.new(group_name, "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    height = group.interface.new_socket(name="Height", in_out="INPUT", socket_type="NodeSocketFloat")
    height.default_value, height.min_value, height.max_value = 3.0, 0.1, 100.0
    thickness = group.interface.new_socket(name="Thickness", in_out="INPUT", socket_type="NodeSocketFloat")
    thickness.default_value, thickness.min_value, thickness.max_value = 0.45, 0.02, 20.0
    radius = group.interface.new_socket(name="Corner Radius", in_out="INPUT", socket_type="NodeSocketFloat")
    radius.default_value, radius.min_value, radius.max_value = 0.35, 0.0, 20.0
    style = group.interface.new_socket(name="Style", in_out="INPUT", socket_type="NodeSocketInt")
    style.default_value, style.min_value, style.max_value = 0, 0, 1

    nodes, links = group.nodes, group.links
    group_input = nodes.new("NodeGroupInput")
    group_input.location = (-700, 0)
    group_output = nodes.new("NodeGroupOutput")
    group_output.location = (620, 0)
    fillet = nodes.new("GeometryNodeFilletCurve")
    fillet.location = (-480, 80)
    profile = nodes.new("GeometryNodeCurvePrimitiveQuadrilateral")
    profile.mode = "RECTANGLE"
    profile.location = (-480, -210)
    curve_to_mesh = nodes.new("GeometryNodeCurveToMesh")
    curve_to_mesh.location = (-200, 70)
    curve_to_mesh.inputs["Fill Caps"].default_value = True
    set_stone = nodes.new("GeometryNodeSetMaterial")
    set_stone.inputs["Material"].default_value = stone
    set_stone.location = (10, 150)
    set_metal = nodes.new("GeometryNodeSetMaterial")
    set_metal.inputs["Material"].default_value = metal
    set_metal.location = (10, -20)
    style_enabled = nodes.new("ShaderNodeMath")
    style_enabled.operation = "GREATER_THAN"
    style_enabled.inputs[1].default_value = 0.5
    style_enabled.location = (0, -190)
    style_switch = nodes.new("GeometryNodeSwitch")
    style_switch.input_type = "GEOMETRY"
    style_switch.location = (220, 80)
    half_height = nodes.new("ShaderNodeMath")
    half_height.operation = "MULTIPLY"
    half_height.inputs[1].default_value = 0.5
    half_height.location = (-180, -300)
    translation = nodes.new("ShaderNodeCombineXYZ")
    translation.location = (70, -300)
    transform = nodes.new("GeometryNodeTransform")
    transform.location = (420, 70)

    links.new(group_input.outputs["Geometry"], fillet.inputs["Curve"])
    links.new(group_input.outputs["Corner Radius"], fillet.inputs["Radius"])
    links.new(group_input.outputs["Thickness"], profile.inputs["Width"])
    links.new(group_input.outputs["Height"], profile.inputs["Height"])
    links.new(fillet.outputs["Curve"], curve_to_mesh.inputs["Curve"])
    links.new(profile.outputs["Curve"], curve_to_mesh.inputs["Profile Curve"])
    links.new(curve_to_mesh.outputs["Mesh"], set_stone.inputs["Geometry"])
    links.new(curve_to_mesh.outputs["Mesh"], set_metal.inputs["Geometry"])
    links.new(group_input.outputs["Style"], style_enabled.inputs[0])
    links.new(style_enabled.outputs[0], style_switch.inputs["Switch"])
    links.new(set_stone.outputs["Geometry"], style_switch.inputs["False"])
    links.new(set_metal.outputs["Geometry"], style_switch.inputs["True"])
    links.new(style_switch.outputs["Output"], transform.inputs["Geometry"])
    links.new(group_input.outputs["Height"], half_height.inputs[0])
    links.new(half_height.outputs[0], translation.inputs["Z"])
    links.new(translation.outputs["Vector"], transform.inputs["Translation"])
    links.new(transform.outputs["Geometry"], group_output.inputs["Geometry"])
    return group


def create_procedural_wall(
    name="ProceduralWall",
    path_points=None,
    height=None,
    thickness=None,
    corner_radius=None,
    style=None,
    collection_name="TechConnector",
):
    """Create or update a curve-driven, Geometry-Nodes procedural wall."""
    import bpy

    if not isinstance(name,str) or not name.strip() or not isinstance(collection_name,str) or not collection_name.strip():
        raise ValueError('Wall and collection names must be nonempty')
    obj = bpy.data.objects.get(name)
    if obj is not None and (obj.type != "CURVE" or not obj.get("tc_procedural_wall_v1")):
        raise TypeError(name + " exists but is not a Tech Connector procedural wall")
    if path_points is None and obj is not None:
        points = [tuple(point.co) for spline in obj.data.splines for point in spline.bezier_points]
    else:
        points = list(path_points if path_points is not None else [(-5.0, 0.0, 0.0), (-2.0, 1.5, 0.0), (2.0, -1.0, 0.0), (5.0, 0.5, 0.0)])
    if len(points) < 2 or any(len(point) != 3 for point in points):
        raise ValueError("path_points must contain at least two XYZ points")
    old_modifier = obj.modifiers.get("TC Procedural Wall Controls") if obj else None
    def current_control(socket_name, requested, fallback):
        if requested is not None:
            return requested
        if old_modifier and old_modifier.node_group:
            socket = _input_socket(old_modifier.node_group, socket_name)
            return old_modifier.get(socket.identifier, socket.default_value)
        return fallback
    height = float(current_control("Height", height, 3.0))
    thickness = float(current_control("Thickness", thickness, 0.45))
    corner_radius = float(current_control("Corner Radius", corner_radius, 0.35))
    style = int(current_control("Style", style, 0))
    if any(not math.isfinite(value) for value in (height, thickness, corner_radius)) or any(not math.isfinite(float(value)) for point in points for value in point):
        raise ValueError("Wall controls and path coordinates must be finite")
    if height <= 0.0 or thickness <= 0.0 or corner_radius < 0.0 or style not in (0, 1):
        raise ValueError("Wall controls require positive height/thickness, non-negative radius, and style 0 or 1")

    bpy.ops.ed.undo_push(message="Before Tech Connector procedural wall")
    collection = obj.users_collection[0] if obj and obj.users_collection else bpy.data.collections.get(collection_name)
    if collection is None:
        collection = bpy.data.collections.new(collection_name)
        bpy.context.scene.collection.children.link(collection)
    created = obj is None
    if obj is None:
        curve = bpy.data.curves.new(name + "_Path", "CURVE")
        curve.dimensions = "3D"
        curve.resolution_u = 12
        obj = bpy.data.objects.new(name, curve)
        collection.objects.link(obj)
        obj["tc_procedural_wall_v1"] = True
    curve = obj.data
    if created or path_points is not None:
        curve.splines.clear()
        spline = curve.splines.new("BEZIER")
        spline.bezier_points.add(len(points) - 1)
        for point, coordinate in zip(spline.bezier_points, points):
            point.co = tuple(float(value) for value in coordinate)
            point.handle_left_type = "AUTO"
            point.handle_right_type = "AUTO"

    existing_materials = list(curve.materials)
    stone = existing_materials[0] if len(existing_materials) > 0 and existing_materials[0] else _material(bpy, name+"_Stone", (0.22, 0.26, 0.32), 0.05, 0.68)
    metal = existing_materials[1] if len(existing_materials) > 1 and existing_materials[1] else _material(bpy, name+"_Metal", (0.04, 0.18, 0.32), 0.78, 0.22)
    curve.materials.clear()
    curve.materials.append(stone)
    curve.materials.append(metal)
    group = _build_wall_group(bpy, name + "_Geometry", stone, metal)
    modifier = obj.modifiers.get("TC Procedural Wall Controls") or obj.modifiers.new(
        "TC Procedural Wall Controls", "NODES"
    )
    modifier.node_group = group
    for socket_name, value in (
        ("Height", height),
        ("Thickness", thickness),
        ("Corner Radius", corner_radius),
        ("Style", style),
    ):
        modifier[_input_socket(group, socket_name).identifier] = value
    obj.update_tag()
    bpy.context.view_layer.update()

    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        vertices = len(mesh.vertices)
        polygons = len(mesh.polygons)
        material_indices = sorted({polygon.material_index for polygon in mesh.polygons})
        evaluated_materials = {mesh.materials[index].original for index in material_indices
            if index < len(mesh.materials) and mesh.materials[index] is not None}
    finally:
        evaluated.to_mesh_clear()
    material_nodes = [node for node in group.nodes if node.bl_idname == "GeometryNodeSetMaterial"]
    expected_material = material_nodes[style].inputs["Material"].default_value if len(material_nodes) == 2 else None
    if vertices <= 0 or polygons <= 0 or expected_material is None or evaluated_materials != {expected_material}:
        raise RuntimeError(
            f"Procedural wall readback failed: vertices={vertices}, polygons={polygons}, materials={material_indices}"
        )
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.ed.undo_push(message="Created Tech Connector procedural wall")
    return {
        "ok": True,
        "status": "created" if created else "updated",
        "object": obj.name,
        "collection": collection.name,
        "path_points": len(points),
        "controls": {
            "height": height,
            "thickness": thickness,
            "corner_radius": corner_radius,
            "style": style,
        },
        "evaluated_vertices": vertices,
        "evaluated_polygons": polygons,
        "material_indices": material_indices,
    }


def assign_wall_material(obj, material):
    """Update the reviewed wall's generated surface, preserving controls."""
    if not obj.get("tc_procedural_wall_v1"):
        return False
    modifier = obj.modifiers.get("TC Procedural Wall Controls")
    if modifier is None or not modifier.node_group:
        raise RuntimeError("The procedural wall has no material authoring graph")
    group = modifier.node_group
    nodes = [node for node in group.nodes if node.bl_idname == "GeometryNodeSetMaterial"]
    if len(nodes) != 2:
        raise RuntimeError("The wall material graph has changed; inspect it before assigning a material")
    if group.users > 1:
        group = group.copy()
        modifier.node_group = group
        nodes = [node for node in group.nodes if node.bl_idname == "GeometryNodeSetMaterial"]
    for node in nodes:
        node.inputs["Material"].default_value = material
    obj.update_tag()
    return True


def create_procedural_wall_json(**kwargs):
    # Agent calls return explicit object identities; they do not need to change
    # the user's active object. Keep the direct interactive builder behavior.
    import bpy
    selected=list(bpy.context.selected_objects)
    active=bpy.context.view_layer.objects.active
    try:
        return json.dumps(create_procedural_wall(**kwargs), indent=2, default=str)
    finally:
        for obj in list(bpy.context.selected_objects):obj.select_set(False)
        for obj in selected:obj.select_set(True)
        bpy.context.view_layer.objects.active=active


def inspect_procedural_wall(name):
    """Read evaluated geometry and live artist controls without modifying the scene."""
    import bpy

    obj = bpy.data.objects.get(name)
    if obj is None or obj.type != "CURVE" or not obj.get("tc_procedural_wall_v1"):
        return {"ok":False,"error":f"{name} is not a Tech Connector procedural wall"}
    modifier = obj.modifiers.get("TC Procedural Wall Controls")
    if modifier is None or not modifier.node_group:
        return {"ok":False,"error":"The wall's editable Geometry Nodes controls are missing"}
    controls = {key:modifier.get(_input_socket(modifier.node_group, label).identifier)
                for key,label in (("height","Height"),("thickness","Thickness"),("corner_radius","Corner Radius"),("style","Style"))}
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        vertices, polygons = len(mesh.vertices), len(mesh.polygons)
        materials = sorted({polygon.material_index for polygon in mesh.polygons})
        surface_materials = {mesh.materials[index].original for index in materials
            if index < len(mesh.materials) and mesh.materials[index] is not None}
        bounds = [[min(vertex.co[i] for vertex in mesh.vertices), max(vertex.co[i] for vertex in mesh.vertices)]
                  for i in range(3)] if vertices else [[0.0,0.0]] * 3
        # evaluated.dimensions can retain Blender's pre-modifier cached bounds;
        # measure the mesh that was actually produced by the dependency graph.
        dimensions = [high-low for low,high in bounds]
    finally:
        evaluated.to_mesh_clear()
    material_nodes = [node for node in modifier.node_group.nodes if node.bl_idname == 'GeometryNodeSetMaterial']
    style = controls['style']
    expected_material = material_nodes[style].inputs['Material'].default_value if len(material_nodes)==2 and style in (0,1) else None
    return {"ok":vertices > 0 and polygons > 0,"object":obj.name,"controls":controls,
            "collections":[collection.name for collection in obj.users_collection],
            "path_points":sum(len(spline.bezier_points) or len(spline.points) for spline in obj.data.splines),
            "path_coordinates":[list(point.co)[:3] for spline in obj.data.splines
                                for point in (spline.bezier_points or spline.points)],
            "evaluated_vertices":vertices,"evaluated_polygons":polygons,"material_indices":materials,
            "dimensions":dimensions,"local_bounds":bounds,"node_count":len(modifier.node_group.nodes),
            "surface_materials":sorted(material.name for material in surface_materials),
            "material_style_matches":expected_material is not None and surface_materials == {expected_material}}


def inspect_procedural_wall_json(**kwargs):
    return json.dumps(inspect_procedural_wall(**kwargs), indent=2, default=str)
