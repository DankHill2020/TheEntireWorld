"""Dependency-free Unreal scene capture code shared by live and offline callers."""

from __future__ import annotations


def unreal_scene_snapshot_code(*, selected_only: bool = False, include_materials: bool = True, limit: int = 500) -> str:
    return f"""
import json
import os
import unreal

selected_only = {bool(selected_only)!r}
include_materials = {bool(include_materials)!r}
limit = int({int(limit)!r})

def _vec(v):
    return [float(v.x), float(v.y), float(v.z)]

def _rot(r):
    return [float(r.roll), float(r.pitch), float(r.yaw)]

def _quat(q):
    return [float(q.x), float(q.y), float(q.z), float(q.w)]

def _transform_matrix(transform):
    q = transform.rotation
    s = transform.scale3d
    t = transform.translation
    x, y, z, w = float(q.x), float(q.y), float(q.z), float(q.w)
    return [
        (1.0 - 2.0*y*y - 2.0*z*z) * float(s.x), (2.0*x*y + 2.0*z*w) * float(s.x), (2.0*x*z - 2.0*y*w) * float(s.x), 0.0,
        (2.0*x*y - 2.0*z*w) * float(s.y), (1.0 - 2.0*x*x - 2.0*z*z) * float(s.y), (2.0*y*z + 2.0*x*w) * float(s.y), 0.0,
        (2.0*x*z + 2.0*y*w) * float(s.z), (2.0*y*z - 2.0*x*w) * float(s.z), (1.0 - 2.0*x*x - 2.0*y*y) * float(s.z), 0.0,
        float(t.x), float(t.y), float(t.z), 1.0,
    ]

def _blueprint_asset_path(class_path):
    value = str(class_path or "")
    if value.endswith("_C"):
        value = value[:-2]
    if value.startswith("/Game/") and "." in value:
        return value.split(".", 1)[0]
    return value if value.startswith("/Game/") else ""

def _blueprint_snapshot(class_path):
    asset_path = _blueprint_asset_path(class_path)
    if not asset_path:
        return {{}}
    if asset_path in _blueprint_cache:
        return _blueprint_cache[asset_path]
    result = {{"asset_path": asset_path, "generated_class_path": str(class_path), "graphs": [], "variables": [], "capture_errors": []}}
    try:
        blueprint = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not blueprint:
            raise RuntimeError("Blueprint asset could not be loaded")
        try:
            editor_subsystem = unreal.get_editor_subsystem(unreal.AssetEditorSubsystem)
            if editor_subsystem:
                editor_subsystem.open_editor_for_assets([blueprint])
        except Exception as open_exc:
            result["capture_errors"].append("Blueprint editor open failed: " + str(open_exc))
        try:
            generated_class = blueprint.generated_class()
            default_object = unreal.get_default_object(generated_class) if generated_class else None
        except Exception:
            default_object = None
        for variable_name in unreal.BlueprintEditorLibrary.list_member_variable_names(blueprint) or []:
            variable_row = {{"name": str(variable_name), "type": "", "default_value": None}}
            try:
                variable_row["type"] = str(unreal.BlueprintEditorLibrary.get_member_variable_type(blueprint, variable_name))
            except Exception:
                pass
            if default_object is not None:
                try:
                    variable_row["default_value"] = default_object.get_editor_property(str(variable_name))
                except Exception:
                    pass
            result["variables"].append(variable_row)
        for graph in unreal.BlueprintEditorLibrary.list_graphs(blueprint) or []:
            graph_name = str(graph.get_name())
            graph_row = {{"name": graph_name, "nodes": [], "connections": []}}
            editor = unreal.BlueprintGraphEditor.get_graph_editor_by_name(blueprint, graph_name)
            nodes = unreal.BlueprintGraphEditor.list_all_nodes(editor) if editor else []
            connection_keys = set()
            for node in nodes or []:
                node_name = str(node.get_name())
                try:
                    title = str(unreal.BlueprintEditorLibrary.get_node_title(node))
                except Exception:
                    title = node_name
                try:
                    position = unreal.BlueprintEditorLibrary.get_node_pos(node)
                    xy = [float(position.x), float(position.y)]
                except Exception:
                    xy = [0.0, 0.0]
                node_row = {{
                    "name": node_name,
                    "class": str(node.get_class().get_name()),
                    "title": title,
                    "position": xy,
                    "pins": [],
                }}
                try:
                    pins = unreal.BlueprintEditorLibrary.list_all_pins(node) or []
                except Exception:
                    pins = list(getattr(node, "pins", []) or [])
                for pin in pins:
                    try:
                        pin_name = str(unreal.BlueprintGraphPinLibrary.get_pin_name(pin))
                    except Exception:
                        pin_name = str(pin.get_name()) if hasattr(pin, "get_name") else ""
                    try:
                        direction = str(unreal.BlueprintGraphPinLibrary.get_pin_direction(pin))
                    except Exception:
                        direction = str(getattr(pin, "direction", ""))
                    try:
                        pin_value = unreal.BlueprintGraphPinLibrary.get_pin_value(pin)
                    except Exception:
                        pin_value = ""
                    node_row["pins"].append({{"name": pin_name, "direction": direction, "default_value": pin_value}})
                    try:
                        linked_pins = unreal.BlueprintGraphPinLibrary.list_connected_pins(pin) or []
                    except Exception:
                        linked_pins = list(getattr(pin, "linked_to", []) or [])
                    for linked in linked_pins:
                        try:
                            owner = unreal.BlueprintGraphPinLibrary.get_owning_node(linked)
                            linked_name = str(unreal.BlueprintGraphPinLibrary.get_pin_name(linked))
                            linked_direction = str(unreal.BlueprintGraphPinLibrary.get_pin_direction(linked))
                        except Exception:
                            owner = linked.get_owning_node() if hasattr(linked, "get_owning_node") else None
                            linked_name = str(linked.get_name()) if hasattr(linked, "get_name") else ""
                            linked_direction = str(getattr(linked, "direction", ""))
                        if owner is None:
                            continue
                        owner_name = str(owner.get_name())
                        current_is_output = "output" in direction.lower()
                        linked_is_output = "output" in linked_direction.lower()
                        if current_is_output or not linked_is_output:
                            from_node, from_pin, to_node, to_pin = node_name, pin_name, owner_name, linked_name
                        else:
                            from_node, from_pin, to_node, to_pin = owner_name, linked_name, node_name, pin_name
                        key = (from_node, from_pin, to_node, to_pin)
                        reverse = (to_node, to_pin, from_node, from_pin)
                        if reverse in connection_keys:
                            continue
                        connection_keys.add(key)
                        graph_row["connections"].append({{
                            "from_node": from_node, "from_pin": from_pin,
                            "to_node": to_node, "to_pin": to_pin,
                        }})
                graph_row["nodes"].append(node_row)
            result["graphs"].append(graph_row)
    except Exception as exc:
        result["capture_errors"].append(str(exc))
    _blueprint_cache[asset_path] = result
    return result

def _niagara_snapshot(component):
    try:
        asset = component.get_editor_property("asset")
        asset_path = str(asset.get_path_name()) if asset else ""
    except Exception:
        asset_path = ""
    if not asset_path:
        return {{"component_path": str(component.get_path_name()), "capture_errors": ["Niagara component has no asset"]}}
    if asset_path in _niagara_cache:
        return _niagara_cache[asset_path]
    result = {{"asset_path": asset_path, "component_path": str(component.get_path_name()), "capture_errors": []}}
    try:
        import unreal_tools.niagara as tc_niagara
        inspected = tc_niagara.inspect_system(asset_path)
        if isinstance(inspected, str):
            inspected = json.loads(inspected)
        if isinstance(inspected, dict):
            result.update(inspected)
        else:
            result["capture_errors"].append("Niagara inspector returned a non-object payload")
        module_inventory = tc_niagara.list_module_inputs(asset_path)
        if isinstance(module_inventory, str):
            module_inventory = json.loads(module_inventory)
        if isinstance(module_inventory, dict):
            result["emitters"] = module_inventory.get("emitters") or []
            result["module_inventory"] = module_inventory
        native_topology = tc_niagara.list_module_inputs(asset_path, include_topology=True)
        if isinstance(native_topology, str):
            native_topology = json.loads(native_topology)
        if isinstance(native_topology, dict):
            result["native_topology"] = native_topology
    except Exception as exc:
        result["capture_errors"].append(str(exc))
    _niagara_cache[asset_path] = result
    return result

def _actor_procedural(actor):
    try:
        components = list(actor.get_components_by_class(unreal.ActorComponent) or [])
    except Exception:
        components = []
    component_rows = []
    niagara_rows = []
    for component in components[:256]:
        try:
            row = {{
                "name": component.get_name(),
                "class": component.get_class().get_name(),
                "path": component.get_path_name(),
            }}
            component_rows.append(row)
            if "niagara" in row["class"].lower():
                niagara_rows.append(_niagara_snapshot(component))
        except Exception:
            pass
    class_path = actor.get_class().get_path_name()
    return {{
        "blueprint": _blueprint_snapshot(class_path),
        "niagara": niagara_rows,
        "components": component_rows,
    }}

def _camera_role(actor, actor_class):
    class_name = str(actor_class or "")
    label = ""
    try:
        label = str(actor.get_actor_label() if hasattr(actor, "get_actor_label") else actor.get_name())
    except Exception:
        label = ""
    lowered = (class_name + " " + label).lower()
    if "cinecamera" in lowered or "sequence" in lowered or "shot" in lowered or "cinematic" in lowered:
        return "sequence"
    if "playercamera" in lowered or "gameplay" in lowered or "followcamera" in lowered or "springarm" in lowered:
        return "gameplay"
    return "level"

def _actor_bbox(actor):
    try:
        origin, extent = actor.get_actor_bounds(False)
        return [
            float(origin.x - extent.x),
            float(origin.y - extent.y),
            float(origin.z - extent.z),
            float(origin.x + extent.x),
            float(origin.y + extent.y),
            float(origin.z + extent.z),
        ]
    except Exception:
        loc = actor.get_actor_location()
        return [float(loc.x)-1, float(loc.y)-1, float(loc.z)-1, float(loc.x)+1, float(loc.y)+1, float(loc.z)+1]

def _actor_static_mesh_geometry(actor):
    # Read editor MeshDescriptions and bake component offsets into actor-local space.
    try:
        components = list(actor.get_components_by_class(unreal.StaticMeshComponent) or [])
    except Exception:
        components = []
    vertices = []
    faces = []
    actor_transform = actor.get_actor_transform()
    for component in components:
        try:
            static_mesh = component.get_editor_property("static_mesh")
            if static_mesh is None or not hasattr(static_mesh, "get_mesh_description"):
                continue
            description = static_mesh.get_mesh_description(0)
            if description is None:
                continue
            vertex_ids = list(description.get_vertices() or [])
            triangle_ids = list(description.get_triangles() or [])
            if not vertex_ids or not triangle_ids:
                continue
            component_transform = component.get_component_transform()
            vertex_map = {{}}
            for vertex_id in vertex_ids:
                point = description.get_vertex_position(vertex_id)
                world_point = component_transform.transform_location(point)
                local_point = actor_transform.inverse_transform_location(world_point)
                vertex_map[str(vertex_id)] = len(vertices)
                vertices.append(_vec(local_point))
            for triangle_id in triangle_ids:
                triangle_vertices = list(description.get_triangle_vertices(triangle_id) or [])
                face = [vertex_map.get(str(vertex_id), -1) for vertex_id in triangle_vertices]
                if len(face) == 3 and min(face) >= 0:
                    faces.append(face)
        except Exception:
            continue
    if not vertices or not faces:
        return None
    return {{
        "representation": "mesh",
        "coordinate_space": "object",
        "vertices": vertices,
        "faces": faces,
    }}

def _actor_skeletal_source(actor):
    try:
        components = list(actor.get_components_by_class(unreal.SkeletalMeshComponent) or [])
    except Exception:
        components = []
    for component in components:
        skeletal_mesh = None
        for property_name in ("skeletal_mesh_asset", "skeletal_mesh"):
            try:
                skeletal_mesh = component.get_editor_property(property_name)
            except Exception:
                skeletal_mesh = None
            if skeletal_mesh is not None:
                break
        if skeletal_mesh is None:
            continue
        package_path = skeletal_mesh.get_path_name() if hasattr(skeletal_mesh, "get_path_name") else ""
        try:
            import_data = skeletal_mesh.get_editor_property("asset_import_data")
            filenames = list(import_data.extract_filenames() or []) if import_data else []
            source_file = str(filenames[0]) if filenames else ""
        except Exception:
            source_file = ""
        return source_file, package_path
    return "", ""

def _parameter_value(material, getter_name, parameter_name):
    getter = getattr(material, getter_name, None)
    if not callable(getter):
        return None
    try:
        result = getter(parameter_name)
        if isinstance(result, (tuple, list)) and len(result) == 2 and isinstance(result[0], bool):
            return result[1] if result[0] else None
        return result
    except Exception:
        return None

def _texture_source_path(texture):
    if texture is None:
        return "", ""
    package_path = texture.get_path_name() if hasattr(texture, "get_path_name") else str(texture)
    source_path = ""
    try:
        import_data = texture.get_editor_property("asset_import_data")
        filenames = list(import_data.extract_filenames() or []) if import_data else []
        source_path = str(filenames[0]) if filenames else ""
    except Exception:
        pass
    return source_path or package_path, package_path

def _material_payload(material):
    name = material.get_name() if hasattr(material, "get_name") else str(material)
    material_id = material.get_path_name() if hasattr(material, "get_path_name") else name
    color = [0.5, 0.5, 0.5, 1.0]
    for param_name in ("BaseColor", "Base Color", "Color", "Tint"):
        value = _parameter_value(material, "get_vector_parameter_value", param_name)
        if value is not None:
            color = [float(value.r), float(value.g), float(value.b), float(value.a)]
            break
    def scalar(names, fallback):
        for param_name in names:
            value = _parameter_value(material, "get_scalar_parameter_value", param_name)
            if value is not None:
                return float(value)
        return float(fallback)
    textures = {{}}
    for channel, parameter_names in (
        ("base_color", ("BaseColor", "Base Color", "Albedo")),
        ("normal", ("Normal", "NormalMap")),
        ("metalness", ("Metallic", "Metalness")),
        ("specular_roughness", ("Roughness",)),
        ("emission_color", ("Emissive", "EmissiveColor")),
        ("opacity", ("Opacity", "OpacityMask")),
    ):
        for parameter_name in parameter_names:
            texture = _parameter_value(material, "get_texture_parameter_value", parameter_name)
            path, package_path = _texture_source_path(texture)
            if path:
                textures[channel] = {{
                    "path": path,
                    "color_space": "sRGB - Texture" if channel in ("base_color", "emission_color") else "Raw",
                    "uv_set": "uv0",
                    "source_channel": parameter_name,
                    "host_asset_path": package_path,
                }}
                break
    try:
        source_shader = material.get_class().get_name()
    except Exception:
        source_shader = type(material).__name__
    return {{
        "name": name,
        "source_material_id": material_id,
        "source_shader": source_shader,
        "color": color,
        "roughness": max(0.0, min(1.0, scalar(("Roughness",), 0.5))),
        "metalness": max(0.0, min(1.0, scalar(("Metallic", "Metalness"), 0.0))),
        "specular": max(0.0, min(1.0, scalar(("Specular",), 0.5))),
        "opacity": max(0.0, min(1.0, scalar(("Opacity",), color[3]))),
        "emission_color": [0.0, 0.0, 0.0],
        "textures": textures,
    }}

def _material_state(actor):
    if not include_materials:
        return [], []
    try:
        components = actor.get_components_by_class(unreal.MeshComponent)
    except Exception:
        components = []
    materials = {{}}
    assignments = []
    for component in components:
        try:
            slot_count = int(component.get_num_materials())
        except Exception:
            slot_count = 1
        for slot_index in range(max(0, slot_count)):
            try:
                material = component.get_material(slot_index)
            except Exception:
                material = None
            if material is None:
                continue
            payload = _material_payload(material)
            material_id = payload["source_material_id"]
            materials.setdefault(material_id, payload)
            assignments.append({{
                "material_id": material_id,
                "slot_index": slot_index,
                "face_indices": [],
                "uv_set": "",
                "component_native_id": component.get_path_name() if hasattr(component, "get_path_name") else str(component),
            }})
    return list(materials.values()), assignments

try:
    editor_actor_subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
except Exception:
    editor_actor_subsystem = None

if selected_only and editor_actor_subsystem:
    source = list(editor_actor_subsystem.get_selected_level_actors())
elif editor_actor_subsystem:
    source = list(editor_actor_subsystem.get_all_level_actors())
else:
    source = []

objects = []
for actor in source[:limit]:
    try:
        actor_class = actor.get_class().get_name()
        actor_name = actor.get_actor_label() if hasattr(actor, "get_actor_label") else actor.get_name()
        lowered_name = str(actor_name).lower()
        if isinstance(actor, unreal.CameraActor) or "CameraActor" in str(actor_class):
            continue
        if actor_class in {"WorldDataLayers", "WorldSettings", "LevelScriptActor", "Brush"}:
            continue
        if "sky" in lowered_name or "skysphere" in lowered_name or "background" in lowered_name:
            continue
        transform = actor.get_actor_transform()
        loc = transform.translation
        rot = transform.rotation.rotator()
        scale = transform.scale3d
        item = {{
            "native_id": actor.get_path_name(),
            "name": actor_name,
            "type": actor_class,
            "shape_types": [actor_class],
            "bbox": _actor_bbox(actor),
            "translation": _vec(loc),
            "rotation": _rot(rot),
            "rotation_order": "unreal_rotator_yaw_pitch_roll",
            "rotation_quaternion": _quat(transform.rotation),
            "scale": _vec(scale),
            "world_matrix": _transform_matrix(transform),
            "procedural": _actor_procedural(actor),
            "visible": not bool(actor.is_hidden_ed()) if hasattr(actor, "is_hidden_ed") else True,
        }}
        geometry = _actor_static_mesh_geometry(actor)
        if geometry is not None:
            item["geometry"] = geometry
        source_file, source_asset_path = _actor_skeletal_source(actor)
        if source_file:
            item["source_asset_absolute_path"] = source_file
            item["source_asset_path"] = source_asset_path
        materials, material_assignments = _material_state(actor)
        if materials:
            item["material"] = materials[0]
            item["materials"] = materials
            item["material_assignments"] = material_assignments
        objects.append(item)
    except Exception as exc:
        objects.append({{"native_id": actor.get_path_name(), "name": actor.get_name(), "type": "error", "error": str(exc)}})

cameras = []
for actor in source:
    try:
        actor_class = actor.get_class().get_name()
        looks_like_camera = isinstance(actor, unreal.CameraActor) or "Camera" in str(actor_class)
        if not looks_like_camera:
            continue
        transform = actor.get_actor_transform()
        loc = transform.translation
        rot = transform.rotation.rotator()
        cam = None
        for getter in ("get_cine_camera_component", "get_camera_component"):
            if cam is None and hasattr(actor, getter):
                try:
                    cam = getattr(actor, getter)()
                except Exception:
                    cam = None
        if cam is None and hasattr(actor, "camera_component"):
            try:
                cam = actor.camera_component
            except Exception:
                cam = None
        if cam is None and hasattr(actor, "get_editor_property"):
            for prop_name in ("camera_component", "CameraComponent"):
                try:
                    cam = actor.get_editor_property(prop_name)
                    if cam is not None:
                        break
                except Exception:
                    pass
        if cam is None and hasattr(actor, "get_component_by_class"):
            try:
                cam = actor.get_component_by_class(unreal.CameraComponent)
            except Exception:
                cam = None
        cameras.append({{
            "native_id": actor.get_path_name(),
            "name": actor.get_actor_label() if hasattr(actor, "get_actor_label") else actor.get_name(),
            "type": "camera",
            "camera_role": _camera_role(actor, actor_class),
            "translation": _vec(loc),
            "rotation": _rot(rot),
            "rotation_order": "unreal_rotator_yaw_pitch_roll",
            "rotation_quaternion": _quat(transform.rotation),
            "world_matrix": _transform_matrix(transform),
            "focal_length_mm": float(cam.current_focal_length) if cam is not None and hasattr(cam, "current_focal_length") else 35.0,
            "aspect_ratio": float(cam.aspect_ratio) if cam is not None and hasattr(cam, "aspect_ratio") else 16.0 / 9.0,
            "near_clip": 10.0,
            "far_clip": 100000.0,
            "visible": True,
        }})
    except Exception:
        pass

for actor in source:
    try:
        if isinstance(actor, unreal.CameraActor):
            continue
        actor_class = actor.get_class().get_name()
        actor_name = actor.get_actor_label() if hasattr(actor, "get_actor_label") else actor.get_name()
        camera_components = []
        try:
            camera_components = list(actor.get_components_by_class(unreal.CameraComponent) or [])
        except Exception:
            camera_components = []
        for index, cam in enumerate(camera_components[:4]):
            try:
                transform = cam.get_world_transform()
                loc = transform.translation
                rot = transform.rotation.rotator()
                component_name = cam.get_name() if hasattr(cam, "get_name") else f"CameraComponent{{index}}"
                cameras.append({{
                    "native_id": actor.get_path_name() + "::" + component_name,
                    "name": f"{{actor_name}} / {{component_name}}",
                    "type": "camera_component",
                    "camera_role": "gameplay",
                    "translation": _vec(loc),
                    "rotation": _rot(rot),
                "rotation_order": "unreal_rotator_yaw_pitch_roll",
                "rotation_quaternion": _quat(transform.rotation),
                "world_matrix": _transform_matrix(transform),
                "focal_length_mm": float(cam.current_focal_length) if hasattr(cam, "current_focal_length") else 35.0,
                "aspect_ratio": float(cam.aspect_ratio) if hasattr(cam, "aspect_ratio") else 16.0 / 9.0,
                    "near_clip": 10.0,
                    "far_clip": 100000.0,
                    "visible": True,
                }})
            except Exception:
                pass
    except Exception:
        pass

try:
    level_name = unreal.EditorLevelLibrary.get_editor_world().get_name()
except Exception:
    level_name = ""

payload = {{
    "schema": "tech_connector.unreal.scene_snapshot.v1",
    "provider_id": "unreal",
    "process_id": int(os.getpid()),
    "scene": level_name,
    "unit_linear": "centimeters",
    "up_axis": "z",
    "current_time": 0.0,
    "objects": objects,
    "cameras": cameras,
    "active_camera": "",
    "isolation": {{
        "selected_only": selected_only,
        "include_geometry": True,
        "include_materials": include_materials,
        "transparent_background": True,
        "excluded_categories": ["background", "grid", "hud", "manipulators"],
    }},
}}
print(json.dumps(payload))
"""
