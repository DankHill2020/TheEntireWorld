"""Generate Python for Maya operations without loading the host application."""

from __future__ import annotations

import json
from typing import Any


def maya_operation_code(operation: str, params: dict[str, Any]) -> str:
    """
        Generate reviewed Maya Python for built-in Tech Connector Maya operations.
    :param operation: operation
    :param params: list of params
    :return: result
    """
    if operation in ("rigging.load_biped_template", "rigging.load_quadruped_template"):
        from tech_connector.game_engine.integration.dcc_operation_service import validate_dcc_operation_arguments

        failures = validate_dcc_operation_arguments("maya", operation, params, allow_result_references=False)
        if failures:
            raise ValueError(" ".join(failures))
    params = dict(params or {})
    payload = json.dumps(params, default=str)
    return f"""
import importlib
import json
import traceback

import maya.cmds as cmds

try:
    import maya.api.OpenMaya as om2
except Exception:
    om2 = None
try:
    import maya.OpenMaya as om
except Exception:
    om = None

params = json.loads({payload!r})
operation = {operation!r}

def _as_list(value):
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]

def _require_objects(names):
    missing = [name for name in _as_list(names) if not cmds.objExists(name)]
    if missing:
        raise RuntimeError("Missing Maya object(s): " + ", ".join(missing))

def _skin_cluster_for(mesh):
    history = cmds.listHistory(mesh) or []
    clusters = cmds.ls(history, type="skinCluster") or []
    if not clusters:
        raise RuntimeError("No skinCluster found for " + mesh)
    return clusters[0]

def _material_sg(material):
    sgs = cmds.listConnections(material, type="shadingEngine") or []
    if sgs:
        return sgs[0]
    sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=material + "SG")
    cmds.connectAttr(material + ".outColor", sg + ".surfaceShader", force=True)
    return sg

def _coerce_color(value):
    if not value:
        return None
    if isinstance(value, str):
        named = {{
            "red": (1.0, 0.0, 0.0), "green": (0.0, 1.0, 0.0), "blue": (0.0, 0.0, 1.0),
            "yellow": (1.0, 1.0, 0.0), "orange": (1.0, 0.5, 0.0), "purple": (0.5, 0.0, 1.0),
            "black": (0.0, 0.0, 0.0), "white": (1.0, 1.0, 1.0), "gray": (0.5, 0.5, 0.5), "grey": (0.5, 0.5, 0.5),
        }}
        if value.lower() in named:
            return named[value.lower()]
    vals = list(value)
    if len(vals) < 3:
        raise RuntimeError("Color must contain three values")
    vals = [float(v) for v in vals[:3]]
    if any(v > 1.0 for v in vals):
        vals = [max(0.0, min(v / 255.0, 1.0)) for v in vals]
    return tuple(vals)

def _template_destination(path, namespace, merge, quadruped):
    import re
    from pathlib import Path

    if merge or cmds.namespaceInfo(currentNamespace=True, absoluteName=True) != ":":
        raise RuntimeError("Load templates in a new namespace from the Maya root namespace.")
    if cmds.namespace(exists=":" + namespace):
        raise RuntimeError("Namespace already exists. Inspect its contents or choose a new name: " + namespace)
    source = Path(path)
    if not source.is_file():
        raise RuntimeError("Rig template is missing on the connected Maya host: " + str(source))
    tagged = False
    joints = set()
    with source.open("rb") as stream:
        for line in stream:
            if b".tcRigTemplateSchema" in line:
                if b"tech_connector.quadruped_rig.v1" not in line:
                    raise RuntimeError("This Maya scene declares an incompatible rig schema.")
                tagged = True
            if line.lstrip().startswith(b"createNode joint"):
                name = re.search(rb'-n\\s+"([^"]+)"', line)
                if name:
                    joints.add(name.group(1).split(b":")[-1].lower())
    is_biped = any(profile <= joints for profile in (
        {{b"pelvis", b"l_upperarm", b"r_upperarm", b"l_thigh", b"r_thigh"}},
        {{b"hips", b"leftarm", b"rightarm", b"leftupleg", b"rightupleg"}},
    ))
    if tagged != quadruped or is_biped == quadruped:
        raise RuntimeError("Unrecognized or conflicting template anatomy. Check the source file.")
    return str(source), namespace

def _import_callable(path):
    if path.startswith("cmds."):
        path = "maya.cmds." + path[len("cmds."):]
    if path.startswith("om2."):
        path = "maya.api.OpenMaya." + path[len("om2."):]
    if path.startswith("om."):
        path = "maya.OpenMaya." + path[len("om."):]
    parts = path.split(".")
    if len(parts) < 2 or not all(part.isidentifier() for part in parts):
        raise ValueError("Invalid Python function path")
    for split in range(len(parts) - 1, 0, -1):
        module_name = ".".join(parts[:split])
        try:
            target = importlib.import_module(module_name)
        except ModuleNotFoundError as exc:
            if exc.name != module_name and not module_name.startswith(exc.name + "."):
                raise
            continue
        for attribute in parts[split:]:
            target = getattr(target, attribute)
        return target
    raise ModuleNotFoundError(path)

try:
    if operation == "navigation.frame_selection":
        objects = _as_list(params.get("objects"))
        if objects:
            _require_objects(objects)
            cmds.select(objects, replace=True)
        cmds.viewFit()
        print("Framed Maya selection: " + str(cmds.ls(selection=True)))

    elif operation == "navigation.open_panel":
        panel = str(params.get("panel") or "").lower()
        commands = {{
            "outliner": lambda: cmds.OutlinerWindow(),
            "node_editor": lambda: cmds.NodeEditorWindow(),
            "graph_editor": lambda: cmds.GraphEditor(),
            "hypershade": lambda: cmds.HypershadeWindow(),
            "script_editor": lambda: cmds.ScriptEditor(),
            "connection_editor": lambda: cmds.ConnectionEditor(),
            "attribute_editor": lambda: cmds.AttributeEditor(),
            "channel_box": lambda: cmds.ChannelBoxWindow(),
        }}
        if panel not in commands:
            raise RuntimeError("Unknown Maya panel: " + panel)
        commands[panel]()
        print("Opened Maya panel: " + panel)

    elif operation == "scene.select":
        objects = _as_list(params.get("objects"))
        if not objects:
            raise RuntimeError("No objects supplied")
        _require_objects(objects)
        cmds.select(objects, replace=bool(params.get("replace", True)))
        print("Selected Maya objects: " + str(cmds.ls(selection=True)))

    elif operation == "scene.move":
        from maya_tools.Animation.bridge_import import move_world_transforms
        result = move_world_transforms(
            _as_list(params.get("objects")), _as_list(params.get("translation")),
            params.get("relative", True), params.get("select_after", False),
        )
        print("Moved Maya objects: " + str(result))

    elif operation == "scene.list_joints":
        paths = cmds.ls(type="joint", long=True) or []
        descendant_counts = {{path: sum(other.startswith(path + "|") for other in paths)
                             for path in paths}}
        paths.sort(key=lambda path: (-descendant_counts[path], path.lower()))
        joints = paths if params.get("long") else [path.rsplit("|", 1)[-1] for path in paths]
        limit = 1 if params.get("first_only") else int(params.get("limit") or 20)
        items = joints[:limit] if limit > 0 else joints
        print(json.dumps({{"ok": True, "kind": "maya.joints", "items": items,
                          "count": len(items), "total_count": len(joints),
                          "first_joint": joints[0] if joints else ""}}))

    elif operation == "scene.ls":
        flags = {{}}
        if params.get("selection"):
            flags["selection"] = True
        if params.get("type"):
            flags["type"] = params.get("type")
        if params.get("long"):
            flags["long"] = True
        if params.get("flatten"):
            flags["flatten"] = True
        patterns = _as_list(params.get("name_patterns"))
        items = []
        if patterns:
            for pattern in patterns:
                for item in cmds.ls(pattern, **flags) or []:
                    if item not in items:
                        items.append(item)
        else:
            items = cmds.ls(**flags) or []
        total_count = len(items)
        limit = 1 if params.get("first_only") else int(params.get("limit") or 50)
        if limit > 0:
            items = items[:limit]
        print(json.dumps({{"kind": "maya.cmds.ls", "items": items, "count": len(items),
                          "total_count": total_count, "flags": flags, "patterns": patterns}}))

    elif operation == "scene.create_locator":
        name = str(params.get("name") or "locator")
        if cmds.objExists(name):
            raise RuntimeError("Locator name is already in use: " + name)
        created = cmds.spaceLocator(name=name)
        if bool(params.get("select", True)):
            cmds.select(created[0], replace=True)
        print("Created Maya locator: " + created[0])

    elif operation == "scene.create_control":
        name = str(params.get("name") or "control_ctrl")
        shape = str(params.get("shape") or "circle").lower()
        if bool(params.get("if_missing", False)) and cmds.objExists(name):
            created = name
        else:
            if shape not in {{"circle"}}:
                raise RuntimeError("Unsupported control shape: " + shape)
            if cmds.objExists(name):
                raise RuntimeError("Control name is already in use: " + name)
            created = cmds.circle(name=name, normal=(0, 1, 0), radius=1.0)[0]
        position = params.get("position")
        if position:
            if len(position) != 3:
                raise RuntimeError("position must be [x, y, z]")
            cmds.xform(created, ws=True, t=[float(position[0]), float(position[1]), float(position[2])])
        if bool(params.get("select", True)):
            cmds.select(created, replace=True)
        print(json.dumps({{"created_or_reused": created, "position": cmds.xform(created, q=True, ws=True, t=True), "selection": cmds.ls(selection=True) or []}}))

    elif operation == "maya.scan_facial_rig":
        patterns = _as_list(params.get("control_patterns")) or ["*_ctrl", "*CTRL*", "*face*", "*jaw*", "*brow*", "*eye*", "*mouth*"]
        controls = []
        seen = set()
        for pattern in patterns:
            for node in cmds.ls(pattern, type="transform") or []:
                if node in seen:
                    continue
                seen.add(node)
                attrs = cmds.listAttr(node, keyable=True) or []
                controls.append({{"name": node, "keyable_attrs": attrs[:40]}})
        result = {{
            "ok": True,
            "controls": controls[:200],
            "control_count": len(controls),
            "selection": (cmds.ls(selection=True) or []) if params.get("include_selection", True) else [],
            "playback_range": [cmds.playbackOptions(q=True, min=True), cmds.playbackOptions(q=True, max=True)],
        }}
        print(json.dumps(result))

    elif operation == "maya.adjust_facial_control_rig":
        controls = params.get("controls") or {{}}
        expression = str(params.get("expression") or "")
        frame_range = params.get("frame_range") or []
        export_path = str(params.get("export_path") or "")
        keyed = []
        missing = []
        if controls:
            from maya_tools.operation_readback import remember_facial_controls
            remember_facial_controls(controls)
        elif expression or not export_path:
            raise ValueError("Supply explicit numeric controls before keying a facial expression")
        for plug, value in controls.items():
            node = str(plug).split(".", 1)[0]
            if not cmds.objExists(node):
                missing.append(str(plug))
                continue
            try:
                cmds.setAttr(str(plug), float(value))
                cmds.setKeyframe(str(plug))
                keyed.append({{"plug": str(plug), "value": value}})
            except Exception as exc:
                missing.append(str(plug) + ": " + str(exc))
        exported = False
        if export_path:
            try:
                selected = cmds.ls(selection=True) or []
                kwargs = {{"force": True, "type": "FBX export", "exportSelected": bool(selected)}}
                cmds.file(export_path, **kwargs)
                exported = True
            except Exception as exc:
                missing.append("export: " + str(exc))
        print(json.dumps({{"ok": not missing, "expression": expression, "frame_range": frame_range, "keyed": keyed, "export_path": export_path, "exported": exported, "warnings": missing}}))

    elif operation == "modeling.create_primitive":
        primitive = str(params.get("primitive_type") or "cube").lower()
        name = params.get("name") or primitive
        size = float(params.get("size", 1.0))
        commands = {{
            "cube": lambda: cmds.polyCube(name=name, width=size, height=size, depth=size),
            "sphere": lambda: cmds.polySphere(name=name, radius=size * 0.5),
            "cylinder": lambda: cmds.polyCylinder(name=name, radius=size * 0.5, height=size),
            "cone": lambda: cmds.polyCone(name=name, radius=size * 0.5, height=size),
            "plane": lambda: cmds.polyPlane(name=name, width=size, height=size),
            "torus": lambda: cmds.polyTorus(name=name, majorRadius=size * 0.5, minorRadius=size * 0.125),
        }}
        if primitive not in commands:
            raise RuntimeError("Unsupported primitive type: " + primitive)
        if cmds.objExists(name):
            raise RuntimeError("Primitive name is already in use: " + name)
        created = commands[primitive]()
        cmds.select(created[0], replace=True)
        print("Created Maya primitive: " + created[0])

    elif operation == "node.connect_attr":
        source = params.get("source_attr")
        dest = params.get("destination_attr")
        if not source or not dest:
            raise RuntimeError("source_attr and destination_attr are required")
        cmds.connectAttr(source, dest, force=bool(params.get("force", True)))
        print("Connected " + source + " -> " + dest)

    elif operation == "node.disconnect_attr":
        source = params.get("source_attr")
        dest = params.get("destination_attr")
        if not source or not dest:
            raise RuntimeError("source_attr and destination_attr are required")
        cmds.disconnectAttr(source, dest)
        print("Disconnected " + source + " -> " + dest)

    elif operation == "constraints.create":
        ctype = str(params.get("constraint_type") or "parent").lower()
        targets = _as_list(params.get("targets"))
        driven = params.get("driven")
        _require_objects(targets + [driven])
        commands = {{
            "parent": cmds.parentConstraint,
            "orient": cmds.orientConstraint,
            "point": cmds.pointConstraint,
            "scale": cmds.scaleConstraint,
            "aim": cmds.aimConstraint,
        }}
        if ctype not in commands:
            raise RuntimeError("Unsupported constraint type: " + ctype)
        from maya_tools.operation_readback import remember_constraint_sources
        remember_constraint_sources(ctype, targets, driven, bool(params.get("maintain_offset", True)))
        result = commands[ctype](targets, driven, maintainOffset=bool(params.get("maintain_offset", True)))
        cmds.select(driven, replace=True)
        print("Created " + ctype + " constraint: " + str(result[0] if result else ""))

    elif operation == "material.create":
        name = params.get("material_name")
        if not name:
            raise RuntimeError("material_name is required")
        shader = params.get("shader_type") or "lambert"
        material = name if cmds.objExists(name) else cmds.shadingNode(shader, asShader=True, name=name)
        sg = _material_sg(material)
        color = _coerce_color(params.get("color"))
        if color is not None and cmds.attributeQuery("color", node=material, exists=True):
            cmds.setAttr(material + ".color", color[0], color[1], color[2], type="double3")
        print("Created Maya material: " + material + " shadingGroup=" + sg)

    elif operation == "material.assign":
        material = params.get("material_name")
        if not material or not cmds.objExists(material):
            raise RuntimeError("Material does not exist: " + str(material))
        objects = _as_list(params.get("objects")) or cmds.ls(selection=True)
        if not objects:
            raise RuntimeError("No objects selected or supplied for material assignment")
        _require_objects(objects)
        sg = _material_sg(material)
        cmds.sets(objects, edit=True, forceElement=sg)
        print("Assigned material " + material + " to " + str(objects))

    elif operation == "material.set_color":
        material = params.get("material_name")
        if not material or not cmds.objExists(material):
            raise RuntimeError("Material does not exist: " + str(material))
        color = _coerce_color(params.get("color"))
        if color is None:
            raise RuntimeError("color is required")
        cmds.setAttr(material + ".color", color[0], color[1], color[2], type="double3")
        print("Set material color " + material + " -> " + str(color))

    elif operation == "skin.bind":
        mesh = params.get("mesh")
        influences = _as_list(params.get("influences"))
        if params.get("to_selected") and (not mesh or not influences):
            selected = cmds.ls(selection=True) or []
            if len(selected) >= 2:
                mesh = selected[-1]
                influences = selected[:-1]
        _require_objects(influences + [mesh])
        cluster = cmds.skinCluster(
            influences,
            mesh,
            toSelectedBones=True,
            maximumInfluences=int(params.get("maximum_influences", 4)),
            dropoffRate=float(params.get("dropoff_rate", 4.0)),
        )
        print("Bound skinCluster: " + str(cluster[0] if cluster else ""))

    elif operation == "skin.add_influence":
        mesh = params.get("mesh")
        influence = params.get("influence")
        _require_objects([mesh, influence])
        cluster = _skin_cluster_for(mesh)
        cmds.skinCluster(cluster, edit=True, addInfluence=influence, weight=float(params.get("weight", 0.0)))
        print("Added influence " + influence + " to " + cluster)

    elif operation == "skin.remove_influence":
        mesh = params.get("mesh")
        influence = params.get("influence")
        _require_objects([mesh, influence])
        cluster = _skin_cluster_for(mesh)
        cmds.skinCluster(cluster, edit=True, removeInfluence=influence)
        print("Removed influence " + influence + " from " + cluster)

    elif operation == "skin.set_weights":
        mesh = params.get("mesh")
        influence = params.get("influence")
        weight = params.get("weight")
        _require_objects([mesh, influence])
        if weight is None:
            raise RuntimeError("weight is required")
        cluster = _skin_cluster_for(mesh)
        components = _as_list(params.get("components")) or cmds.ls(selection=True, flatten=True) or [mesh]
        cmds.skinPercent(cluster, components, transformValue=[(influence, float(weight))])
        print("Set skin weight " + str(weight) + " for " + influence + " on " + str(components))

    elif operation == "rigging.load_biped_template":
        from maya_tools.Rigging import rig_template
        source, namespace = _template_destination(
            params.get("template_path") or rig_template.DEFAULT_BIPED_RIG_TEMPLATE,
            params.get("namespace", "TC_Biped"),
            params.get("merge_namespaces_on_clash", False), quadruped=False)
        result = rig_template.load_biped_rig_template(
            template_path=source, namespace=namespace, reference=params.get("reference", False),
            merge_namespaces_on_clash=False)
        if not result.get("ok") or not result.get("joint_count"):
            raise RuntimeError("The template loader reported no new verified joints.")
        print(json.dumps(result))

    elif operation == "rigging.load_quadruped_template":
        from maya_tools.Rigging import rig_template
        source, namespace = _template_destination(
            params.get("template_path") or rig_template.DEFAULT_QUADRUPED_RIG_TEMPLATE,
            params.get("namespace", "TC_Quadruped"),
            params.get("merge_namespaces_on_clash", False), quadruped=True)
        result = rig_template.load_quadruped_rig_template(
            template_path=source, namespace=namespace, reference=params.get("reference", False),
            merge_namespaces_on_clash=False)
        if not result.get("ok") or not result.get("joint_count"):
            raise RuntimeError("The template loader reported no new verified joints.")
        print(json.dumps(result))

    elif operation == "rigging.create_rig":
        import os
        expected = params.get("expected_scene")
        if expected:
            current = cmds.file(query=True, sceneName=True) or ""
            def _scene_name(path):
                path = path.replace("\\\\", "/")
                return path[:-3] if path.lower().endswith((".ma", ".mb")) else path
            actual = _scene_name(current)
            wanted = _scene_name(expected)
            if "/" not in wanted:
                actual = os.path.basename(actual)
            if not wanted or os.path.normcase(actual) != os.path.normcase(wanted):
                raise RuntimeError("Open the requested Maya scene before rigging: " + expected)

        control = params.get("required_control")
        def _control_exists():
            if any(char in control for char in "*?[]"):
                raise RuntimeError("A single literal control name is required.")
            matches = cmds.ls(control, long=True) or []
            if len(matches) > 1 or (matches and not cmds.objectType(matches[0], isAType="transform")):
                raise RuntimeError("The control must resolve to one unambiguous transform: " + control)
            return bool(matches)

        if control and _control_exists():
            print(json.dumps({{"ok": True, "existing_control": control, "created_control_count": 0}}))
        else:
            from maya_tools.Rigging.mocap import setup_hik
            from maya_tools.Rigging import create_rig
            roots = cmds.ls(params["root_joint"], type="joint", long=True) or []
            if len(roots) != 1:
                raise RuntimeError("Select one unambiguous existing root joint before rigging.")
            root_joint = roots[0]
            before_controls = set(cmds.ls("*ctrl*", type="transform") or [])
            before_nodes = set(cmds.ls() or [])
            cmds.undoInfo(openChunk=True, chunkName="Prompt Create Rig")
            try:
                body_joint_map, face_joint_map = setup_hik.create_rig_mapping(root_joint or None)
                if not body_joint_map:
                    raise RuntimeError("No body joint mapping could be resolved from the current Maya scene.")
                result = create_rig.create_rig_from_mapping(body_joint_map, face_joint_map)
            finally:
                try:
                    cmds.undoInfo(closeChunk=True)
                except Exception:
                    pass
            if control and not _control_exists():
                raise RuntimeError("The rig was built but the requested control is missing: " + control)
            after_controls = set(cmds.ls("*ctrl*", type="transform") or [])
            after_nodes = set(cmds.ls() or [])
            mapped_body = [
                {{"slot": key, "joint": value.get("joint") if isinstance(value, dict) else value}}
                for key, value in sorted((body_joint_map or {{}}).items())
            ]
            mapped_face_count = len(face_joint_map or {{}})
            created_controls = sorted(after_controls - before_controls)
            created_nodes = sorted(after_nodes - before_nodes)
            print(json.dumps({{
                "ok": True,
                "result": result,
                "root_joint": root_joint,
                "body_mapping_count": len(body_joint_map or {{}}),
                "face_mapping_count": mapped_face_count,
                "mapped_body_sample": mapped_body[:40],
                "created_control_count": len(created_controls),
                "created_controls": created_controls[:120],
                "created_node_count": len(created_nodes),
                "created_node_sample": created_nodes[:120],
            }}))

    elif operation == "script.run":
        code = str(params.get("code") or "")
        if not code.strip():
            raise RuntimeError("code is required")
        exec(code, {{"cmds": cmds, "om": om, "om2": om2, "json": json}})

    elif operation in {{"api.call", "tool.call"}}:
        function = params.get("function")
        if not function:
            raise RuntimeError("function is required")
        callable_obj = _import_callable(function)
        result = callable_obj(*_as_list(params.get("args")), **(params.get("kwargs") or {{}}))
        print(result)

    else:
        raise RuntimeError("Unsupported Maya generated operation: " + operation)
except Exception:
    traceback.print_exc()
    raise
"""
