"""Maya-hosted extraction of an ordered rig DAG and plug-level dependency graph."""

from __future__ import annotations

from typing import Any


PORTABLE_NODE_TYPES = {
    "transform": "dag.transform",
    "joint": "dag.joint",
    "mesh": "geometry.mesh",
    "nurbsCurve": "control.curve",
    "nurbsSurface": "geometry.nurbs_surface",
    "dagPose": "binding.pose",
    "groupId": "deformation.component_group_id",
    "groupParts": "deformation.component_group",
    "parentConstraint": "constraint.parent",
    "pointConstraint": "constraint.point",
    "orientConstraint": "constraint.orient",
    "scaleConstraint": "constraint.scale",
    "aimConstraint": "constraint.aim",
    "poleVectorConstraint": "constraint.pole_vector",
    "geometryConstraint": "constraint.geometry",
    "normalConstraint": "constraint.normal",
    "tangentConstraint": "constraint.tangent",
    "ikHandle": "solver.ik_handle",
    "ikEffector": "solver.ik_effector",
    "ikRPsolver": "solver.ik_rotate_plane",
    "ikSCsolver": "solver.ik_single_chain",
    "ikSplineSolver": "solver.ik_spline",
    "motionPath": "path.motion",
    "follicle": "surface.follicle",
    "pointOnSurfaceInfo": "surface.sample",
    "closestPointOnSurface": "surface.closest_point",
    "curveInfo": "curve.info",
    "pointOnCurveInfo": "curve.sample",
    "nearestPointOnCurve": "curve.closest_point",
    "multiplyDivide": "math.multiply_divide_power",
    "plusMinusAverage": "math.sum_subtract_average",
    "unitConversion": "math.unit_conversion",
    "reverse": "math.one_minus",
    "clamp": "math.clamp",
    "condition": "math.condition",
    "blendWeighted": "math.weighted_blend",
    "pairBlend": "transform.pair_blend",
    "remapValue": "math.remap",
    "choice": "logic.choice",
    "blendColors": "math.blend",
    "multMatrix": "matrix.multiply",
    "inverseMatrix": "matrix.inverse",
    "composeMatrix": "matrix.compose",
    "decomposeMatrix": "matrix.decompose",
    "pickMatrix": "matrix.pick",
    "fourByFourMatrix": "matrix.literal",
    "wtAddMatrix": "matrix.weighted_add",
    "addMatrix": "matrix.add",
    "quatToEuler": "rotation.quaternion_to_euler",
    "eulerToQuat": "rotation.euler_to_quaternion",
    "skinCluster": "deformer.skin",
    "blendShape": "deformer.blend_shape",
    "cluster": "deformer.cluster",
    "wire": "deformer.wire",
    "ffd": "deformer.lattice",
    "wrap": "deformer.wrap",
    "deltaMush": "deformer.delta_mush",
    "tension": "deformer.tension",
    "sculpt": "deformer.sculpt",
    "softMod": "deformer.soft_mod",
    "nonLinear": "deformer.nonlinear",
    "time": "animation.time",
}

LOCALLY_PORTABLE_SOURCE_TYPES = {
    "transform", "joint", "nurbsCurve", "parentConstraint", "pointConstraint", "orientConstraint",
    "scaleConstraint", "aimConstraint", "poleVectorConstraint", "multiplyDivide",
    "plusMinusAverage", "unitConversion", "reverse", "clamp", "condition",
    "blendWeighted", "pairBlend", "remapValue", "choice", "blendColors", "multMatrix",
    "inverseMatrix", "composeMatrix", "decomposeMatrix", "pickMatrix", "fourByFourMatrix",
    "wtAddMatrix", "addMatrix", "quatToEuler", "eulerToQuat", "motionPath",
}

EXCLUDED_SOURCE_TYPES = {
    "shadingEngine", "materialInfo", "file", "place2dTexture", "place3dTexture",
    "lambert", "blinn", "phong", "phongE", "standardSurface", "aiStandardSurface",
    "displayLayer", "displayLayerManager", "renderLayer", "renderLayerManager",
    "lightLinker", "defaultLightList", "colorManagementGlobals", "camera",
}


def _dag_root_path(native_id: str) -> str:
    text = str(native_id or "")
    if not text.startswith("|"):
        return ""
    parts = [part for part in text.split("|") if part]
    return "|" + parts[0] if parts else ""


def _namespace_token(native_id: str) -> str:
    """Return the complete Maya namespace prefix for a DAG or DG node."""
    leaf = str(native_id or "").rsplit("|", 1)[-1]
    return leaf.rsplit(":", 1)[0] + ":" if ":" in leaf else ""


def extract_rig_topology(
    target_native_ids: list[str] | tuple[str, ...],
    *,
    max_nodes: int = 6000,
    max_connections: int = 30000,
    include_attribute_values: bool = False,
    cmds_module: Any = None,
) -> dict[str, Any]:
    """Extract relevant upstream rig data once; no part of this runs per frame."""
    import time

    extraction_started = time.perf_counter()
    phase_started = extraction_started
    timings_ms: dict[str, float] = {}

    def mark_phase(name: str) -> None:
        nonlocal phase_started
        now = time.perf_counter()
        timings_ms[name] = round((now - phase_started) * 1000.0, 3)
        phase_started = now

    if cmds_module is None:
        import maya.cmds as cmds_module  # type: ignore

    cmds = cmds_module
    max_nodes = max(1, int(max_nodes))
    max_connections = max(1, int(max_connections))
    nodes: set[str] = set()
    truncated = False
    canonical_cache: dict[str, str] = {}
    node_type_cache: dict[str, str] = {}
    inherited_type_cache: dict[str, set[str]] = {}
    try:
        scene_dag_nodes = [str(item) for item in (cmds.ls(dag=True, long=True) or [])]
    except Exception:
        scene_dag_nodes = []
    dag_aliases: dict[str, Any] = {}
    for full_path in scene_dag_nodes:
        for alias in {full_path, full_path.rsplit("|", 1)[-1]}:
            previous = dag_aliases.get(alias)
            dag_aliases[alias] = full_path if previous in (None, full_path) and alias not in dag_aliases else (
                full_path if previous == full_path else None
            )
    canonical_cache.update({alias: path for alias, path in dag_aliases.items() if path})
    canonical_cache.update({path: path for path in scene_dag_nodes})
    mark_phase("dag_index")

    def canonical(node: str) -> str:
        if not node:
            return ""
        text = str(node)
        cached = canonical_cache.get(text)
        if cached is not None:
            return cached
        if text.startswith("|"):
            canonical_cache[text] = text
            return text
        if "|" not in text and text not in dag_aliases:
            # Dependency nodes have globally unique names in Maya. Unique DAG leaf aliases
            # were pre-indexed above, so this avoids one cmds.ls call per DG plug.
            canonical_cache[text] = text
            return text
        try:
            matches = cmds.ls(text, long=True) or cmds.ls(text) or []
            result = str(matches[0]) if matches else text
        except Exception:
            result = text
        canonical_cache[text] = result
        canonical_cache[result] = result
        return result

    def source_type(node: str) -> str:
        native_id = canonical(node)
        cached = node_type_cache.get(native_id)
        if cached is not None:
            return cached
        try:
            cached = str(cmds.nodeType(native_id) or "unknown")
        except Exception:
            cached = "unknown"
        node_type_cache[native_id] = cached
        return cached

    def populate_source_types(node_ids: list[str]) -> None:
        for start in range(0, len(node_ids), 512):
            chunk = node_ids[start:start + 512]
            try:
                values = list(cmds.ls(chunk, showType=True, long=True) or [])
            except Exception:
                values = []
            for index in range(0, len(values) - 1, 2):
                native_id = canonical(str(values[index]))
                node_type_cache[native_id] = str(values[index + 1] or "unknown")

    def inherited_types(node: str) -> set[str]:
        native_id = canonical(node)
        cached = inherited_type_cache.get(native_id)
        if cached is not None:
            return cached
        try:
            cached = set(cmds.nodeType(native_id, inherited=True) or [])
        except Exception:
            cached = set()
        inherited_type_cache[native_id] = cached
        return cached

    def plug_parts(plug: str) -> tuple[str, str]:
        text = str(plug or "")
        if "." not in text:
            return canonical(text), ""
        node, attribute = text.split(".", 1)
        return canonical(node), attribute

    def add_node(node: str) -> bool:
        nonlocal truncated
        native_id = canonical(node)
        if not native_id or native_id in nodes:
            return False
        if len(nodes) >= max_nodes:
            truncated = True
            return False
        nodes.add(native_id)
        return True

    def add_ancestors(node: str) -> list[str]:
        added: list[str] = []
        current = canonical(node)
        while current:
            if current.startswith("|"):
                current = current.rsplit("|", 1)[0]
                if not current:
                    break
            else:
                parents = cmds.listRelatives(current, parent=True, fullPath=True) or []
                if not parents:
                    break
                current = canonical(parents[0])
            if add_node(current):
                added.append(current)
        return added

    def incoming_pairs(batch: list[str]) -> list[str]:
        if not batch:
            return []
        try:
            return list(cmds.listConnections(
                batch,
                connections=True,
                plugs=True,
                source=True,
                destination=False,
                skipConversionNodes=False,
            ) or [])
        except Exception:
            result: list[str] = []
            for node in batch:
                try:
                    result.extend(cmds.listConnections(
                        node,
                        connections=True,
                        plugs=True,
                        source=True,
                        destination=False,
                        skipConversionNodes=False,
                    ) or [])
                except Exception:
                    pass
            return result

    target_dag_roots: set[str] = set()
    target_namespaces: set[str] = set()
    for target in target_native_ids:
        if not target or not cmds.objExists(target):
            continue
        target = canonical(target)
        target_root = _dag_root_path(target)
        if target_root:
            target_dag_roots.add(target_root)
        target_namespace = _namespace_token(target)
        if target_namespace:
            target_namespaces.add(target_namespace)
        add_node(target)
        add_ancestors(target)
        for shape in cmds.listRelatives(target, shapes=True, fullPath=True) or []:
            add_node(shape)
        for history_node in cmds.listHistory(target, pruneDagObjects=False) or []:
            add_node(history_node)
            try:
                if source_type(history_node) == "skinCluster":
                    for joint in cmds.skinCluster(history_node, q=True, influence=True) or []:
                        joint = canonical(joint)
                        add_node(joint)
                        add_ancestors(joint)
                        joint_namespace = _namespace_token(joint)
                        if joint_namespace:
                            target_namespaces.add(joint_namespace)
            except Exception:
                pass
    mark_phase("seed")

    frontier = list(nodes)
    visited: set[str] = set()
    for _depth in range(64):
        batch = [node for node in frontier if node not in visited]
        if not batch or truncated:
            break
        frontier = []
        visited.update(batch)
        for start in range(0, len(batch), 256):
            chunk = batch[start:start + 256]
            pairs = incoming_pairs(chunk)
            for index in range(0, len(pairs) - 1, 2):
                source_node, _source_attribute = plug_parts(pairs[index + 1])
                if add_node(source_node):
                    frontier.append(source_node)
                    frontier.extend(add_ancestors(source_node))
    mark_phase("upstream_walk")

    # Control shapes carry selectable rig presentation but do not expand the DG
    # walk. Include every control beneath the converted rig root—not only the
    # controls that happen to be upstream of a render mesh. Reverse-foot, PV,
    # facial, tongue and finger-IK controls commonly sit outside that history.
    try:
        curve_shapes = cmds.ls(type="nurbsCurve", long=True, noIntermediate=True) or []
    except Exception:
        curve_shapes = []
    for shape in curve_shapes:
        full_shape = canonical(shape)
        parent = full_shape.rsplit("|", 1)[0] if full_shape.startswith("|") else ""
        curve_namespace = _namespace_token(full_shape) or _namespace_token(parent)
        if (
            parent in nodes
            or _dag_root_path(full_shape) in target_dag_roots
            or bool(curve_namespace and curve_namespace in target_namespaces)
        ):
            add_node(parent)
            add_ancestors(parent)
            add_node(full_shape)
    mark_phase("control_shapes")

    node_list = sorted(nodes)
    populate_source_types(node_list)
    excluded_nodes = {node for node in node_list if source_type(node) in EXCLUDED_SOURCE_TYPES}
    if excluded_nodes:
        nodes.difference_update(excluded_nodes)
        node_list = [node for node in node_list if node not in excluded_nodes]
    mark_phase("node_types")
    connections: list[dict[str, Any]] = []
    connection_keys: set[tuple[str, str, str, str]] = set()
    for start in range(0, len(node_list), 256):
        chunk = node_list[start:start + 256]
        pairs = incoming_pairs(chunk)
        for index in range(0, len(pairs) - 1, 2):
            target_node, target_attribute = plug_parts(pairs[index])
            source_node, source_attribute = plug_parts(pairs[index + 1])
            if source_node not in nodes or target_node not in nodes:
                continue
            key = (source_node, source_attribute, target_node, target_attribute)
            if key in connection_keys:
                continue
            if len(connections) >= max_connections:
                truncated = True
                break
            connection_keys.add(key)
            source_node_type = source_type(source_node)
            target_node_type = source_type(target_node)
            connection_type = "attribute"
            if source_node_type.endswith("Constraint") or target_node_type.endswith("Constraint"):
                connection_type = "constraint"
            elif source_node_type.startswith("animCurve") or target_node_type.startswith("animCurve"):
                connection_type = "animation"
            elif (
                PORTABLE_NODE_TYPES.get(source_node_type, "").startswith("deformer.")
                or PORTABLE_NODE_TYPES.get(target_node_type, "").startswith("deformer.")
            ):
                connection_type = "deformation"
            connections.append({
                "source_node": source_node,
                "source_attribute": source_attribute,
                "target_node": target_node,
                "target_attribute": target_attribute,
                "connection_type": connection_type,
            })
    mark_phase("connections")

    connected_inputs: dict[str, set[str]] = {}
    for connection in connections:
        connected_inputs.setdefault(connection["target_node"], set()).add(connection["target_attribute"])

    source_order_by_node: dict[str, int] = {}
    try:
        dag_traversal = [canonical(item) for item in scene_dag_nodes]
    except Exception:
        dag_traversal = []
    dag_order = {node: index for index, node in enumerate(dag_traversal)}
    fallback_order = len(dag_order)
    for index, node in enumerate(node_list):
        if node.startswith("|"):
            source_order_by_node[node] = dag_order.get(node, fallback_order + index)

    node_payloads = [
        _node_payload(
            cmds,
            node,
            nodes,
            connected_inputs.get(node, set()),
            source_type(node),
            inherited_types(node) if source_type(node) not in PORTABLE_NODE_TYPES and not source_type(node).startswith("animCurve") else set(),
            source_order_by_node.get(node, 0),
            include_attribute_values=include_attribute_values,
        )
        for node in node_list
    ]
    # Complex controller rigs can lazily evaluate curve construction inputs.
    # A bounded second pass fills shapes that returned no geometry during the
    # first DAG traversal, after Maya has evaluated their upstream curve data.
    hydration_passes = 0
    for _retry in range(2):
        pending = [
            payload for payload in node_payloads
            if payload.get("node_type") == "control.curve" and not payload.get("curve_paths")
        ]
        if not pending:
            break
        hydrated = 0
        for payload in pending:
            native_id = str(payload.get("native_id") or "")
            payload["curve_paths"] = _curve_paths_payload(cmds, native_id)
            if payload.get("curve_paths"):
                hydrated += 1
            if payload.get("display_color") is None:
                payload["display_color"] = _curve_display_color(cmds, native_id)
        hydration_passes += 1
        if not hydrated:
            break
    timings_ms["control_curve_hydration_passes"] = hydration_passes
    mark_phase("node_payloads")
    constraints = _constraint_payloads(
        cmds,
        node_list,
        connections,
        canonical,
        node_type_cache,
        include_attribute_values=include_attribute_values,
    )
    mark_phase("constraints")
    timings_ms["total"] = round((time.perf_counter() - extraction_started) * 1000.0, 3)
    return {
        "schema": "tech_connector.maya.rig_topology.v1",
        "provider_id": "maya",
        "scene": str(cmds.file(q=True, sceneName=True) or ""),
        "nodes": node_payloads,
        "connections": connections,
        "constraints": constraints,
        "truncated": bool(truncated),
        "attribute_hydration": "full" if include_attribute_values else "structural",
        "limits": {"max_nodes": max_nodes, "max_connections": max_connections},
        "timings_ms": timings_ms,
    }


def _json_value(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        if len(value) == 1 and isinstance(value[0], (list, tuple)):
            return _json_value(value[0])
        return [_json_value(item) for item in value]
    return str(value)


def _attribute_value(cmds: Any, node: str, attribute: str) -> Any:
    if not attribute:
        return None
    try:
        return _json_value(cmds.getAttr(node + "." + attribute))
    except Exception:
        return None


def _nurbs_curve_shapes(cmds: Any, node: str) -> list[str]:
    """Return authored, visible curve shapes below a transform."""
    try:
        shapes = cmds.listRelatives(node, shapes=True, fullPath=True, type="nurbsCurve") or []
    except Exception:
        return []
    result: list[str] = []
    for shape in shapes:
        try:
            if cmds.getAttr(str(shape) + ".intermediateObject"):
                continue
        except Exception:
            pass
        result.append(str(shape))
    return result


def _curve_paths_payload(cmds: Any, node: str) -> list[list[list[float]]]:
    """Sample Maya control curves in world space for DCC-independent display."""
    try:
        import maya.api.OpenMaya as om  # type: ignore
    except Exception:
        return []
    transform = node
    try:
        if str(cmds.nodeType(node)) == "nurbsCurve":
            parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
            transform = str(parents[0]) if parents else node
    except Exception:
        pass
    paths: list[list[list[float]]] = []
    for shape in _nurbs_curve_shapes(cmds, transform):
        cv_path: list[list[float]] = []
        try:
            # Force lazy curve-construction networks to evaluate before the API
            # requests sampled points. This matters for grouped/rebuilt rig
            # controller shapes that otherwise return no data on first access.
            values = list(cmds.xform(shape + ".cv[*]", q=True, ws=True, t=True) or [])
            cv_path = [
                [float(values[index]), float(values[index + 1]), float(values[index + 2])]
                for index in range(0, len(values) - 2, 3)
            ]
        except Exception:
            cv_path = []
        try:
            selection = om.MSelectionList()
            selection.add(shape)
            curve = om.MFnNurbsCurve(selection.getDagPath(0))
        except Exception:
            continue
        try:
            low, high = sorted(float(value) for value in curve.knotDomain)
            segments = max(8, min(32, int(curve.numSpans) * 4))
            path: list[list[float]] = []
            for index in range(segments + 1):
                parameter = low + (high - low) * index / segments
                point = curve.getPointAtParam(parameter, om.MSpace.kWorld)
                path.append([float(point.x), float(point.y), float(point.z)])
            if path:
                paths.append(path)
        except Exception:
            # Some authored controller strokes are degenerate/degree-one
            # curves for which Maya exposes CVs but rejects parametric point
            # sampling. Preserve the visible authored stroke from world CVs.
            try:
                cvs = curve.cvPositions(om.MSpace.kWorld)
                path = [[float(point.x), float(point.y), float(point.z)] for point in cvs] or cv_path
                if len(path) >= 2:
                    try:
                        if int(curve.form) in (1, 2) and path[0] != path[-1]:
                            path.append(list(path[0]))
                    except Exception:
                        pass
                    paths.append(path)
            except Exception:
                if len(cv_path) >= 2:
                    paths.append(cv_path)
                continue
    return paths


def _curve_display_color(cmds: Any, node: str) -> list[float] | None:
    transform = node
    try:
        if str(cmds.nodeType(node)) == "nurbsCurve":
            parents = cmds.listRelatives(node, parent=True, fullPath=True) or []
            transform = str(parents[0]) if parents else node
    except Exception:
        pass
    for shape in _nurbs_curve_shapes(cmds, transform):
        try:
            if cmds.getAttr(shape + ".overrideEnabled"):
                if cmds.getAttr(shape + ".overrideRGBColors"):
                    value = cmds.getAttr(shape + ".overrideColorRGB")
                    if isinstance(value, list) and value:
                        value = value[0]
                    if isinstance(value, (list, tuple)) and len(value) >= 3:
                        return [float(value[0]), float(value[1]), float(value[2])]
                value = cmds.colorIndex(int(cmds.getAttr(shape + ".overrideColor") or 0), query=True)
                if isinstance(value, (list, tuple)) and len(value) >= 3:
                    return [float(value[0]), float(value[1]), float(value[2])]
        except Exception:
            continue
    return None


def _node_payload(
    cmds: Any,
    node: str,
    included_nodes: set[str],
    connected_inputs: set[str],
    source_type: str,
    inherited: set[str],
    source_order: int,
    *,
    include_attribute_values: bool,
) -> dict[str, Any]:
    parent = node.rsplit("|", 1)[0] if node.startswith("|") else ""
    if parent not in included_nodes:
        parent = ""

    neutral_type = PORTABLE_NODE_TYPES.get(source_type)
    control_shapes = _nurbs_curve_shapes(cmds, node) if source_type == "transform" else []
    if control_shapes:
        neutral_type = "dag.control"
    if not neutral_type and source_type.startswith("animCurve"):
        neutral_type = "animation.curve"
    if not neutral_type:
        neutral_type = "deformer.opaque" if "geometryFilter" in inherited else "source.opaque"

    attributes: dict[str, Any] = {}
    common_attributes: list[str] = []
    if include_attribute_values:
        if source_type in ("transform", "joint"):
            common_attributes.extend((
                "translate", "rotate", "scale", "rotateOrder", "visibility", "inheritsTransform",
                "matrix", "worldMatrix[0]",
            ))
        if source_type == "joint":
            common_attributes.extend(("jointOrient", "rotateAxis", "segmentScaleCompensate", "preferredAngle"))
        common_attributes.extend(sorted(connected_inputs))
        for attribute in dict.fromkeys(common_attributes):
            attributes[attribute] = _attribute_value(cmds, node, attribute)
        if source_type.startswith("animCurve"):
            attributes.update(_animation_curve_attributes(cmds, node))

    attribute_specs: dict[str, Any] = {}
    try:
        user_attributes = cmds.listAttr(node, userDefined=True) or [] if include_attribute_values else []
    except Exception:
        user_attributes = []
    for attribute in user_attributes:
        plug = node + "." + attribute
        try:
            attribute_specs[attribute] = {
                "data_type": str(cmds.getAttr(plug, type=True) or ""),
                "value": _attribute_value(cmds, node, attribute),
                "keyable": bool(cmds.getAttr(plug, keyable=True)),
                "channel_box": bool(cmds.getAttr(plug, channelBox=True)),
                "locked": bool(cmds.getAttr(plug, lock=True)),
            }
        except Exception:
            pass
    payload = {
        "native_id": node,
        "name": node.split("|")[-1],
        "node_type": neutral_type,
        "source_type": source_type,
        "dag_parent_native_id": parent,
        "source_order": int(source_order),
        "attributes": attributes,
        "attribute_specs": attribute_specs,
        "portable": bool(source_type in LOCALLY_PORTABLE_SOURCE_TYPES or source_type.startswith("animCurve")),
        "evaluation_mode": "source_proxy",
    }
    if source_type == "nurbsCurve":
        payload["curve_paths"] = _curve_paths_payload(cmds, node)
        payload["display_color"] = _curve_display_color(cmds, node)
        payload["evaluation_mode"] = "local"
    elif source_type == "blendShape":
        payload["blend_shape_channels"] = _blend_shape_channels(cmds, node)
    elif control_shapes:
        payload["control_shape_native_ids"] = list(control_shapes)
        payload["evaluation_mode"] = "local"
    return payload


def _blend_shape_channels(cmds: Any, node: str) -> list[dict[str, Any]]:
    """Capture Maya blendShape aliases, indices, values, and in-between targets."""
    try:
        aliases = list(cmds.aliasAttr(node, query=True) or [])
    except Exception:
        aliases = []
    alias_by_index: dict[int, str] = {}
    for offset in range(0, len(aliases) - 1, 2):
        alias = str(aliases[offset] or "")
        plug = str(aliases[offset + 1] or "")
        try:
            index = int(plug.rsplit("[", 1)[-1].split("]", 1)[0])
        except (TypeError, ValueError):
            continue
        alias_by_index[index] = alias
    try:
        indices = [int(value) for value in (cmds.getAttr(node + ".weight", multiIndices=True) or [])]
    except Exception:
        indices = sorted(alias_by_index)
    channels: list[dict[str, Any]] = []
    for index in sorted(set(indices) | set(alias_by_index)):
        plug = f"{node}.weight[{index}]"
        try:
            value = float(cmds.getAttr(plug) or 0.0)
        except Exception:
            value = 0.0
        try:
            targets = [str(item) for item in (cmds.listConnections(plug, source=True, destination=False) or [])]
        except Exception:
            targets = []
        channels.append({
            "name": alias_by_index.get(index) or f"weight_{index}",
            "index": index, "weight": value, "plug": plug,
            "targets": targets, "in_betweens": [],
        })
    return channels


def _animation_curve_attributes(cmds: Any, node: str) -> dict[str, Any]:
    """Capture editable Maya keys and tangent data without depending on OpenMaya."""
    def query(command: str, **kwargs: Any) -> list[Any]:
        try:
            return list(getattr(cmds, command)(node, q=True, **kwargs) or [])
        except Exception:
            return []

    times = query("keyframe", timeChange=True)
    input_domain = "time"
    if not times:
        times = query("keyframe", floatChange=True)
        input_domain = "unitless"
    values = query("keyframe", valueChange=True)
    in_types = query("keyTangent", inTangentType=True)
    out_types = query("keyTangent", outTangentType=True)
    in_angles = query("keyTangent", inAngle=True)
    out_angles = query("keyTangent", outAngle=True)
    in_weights = query("keyTangent", inWeight=True)
    out_weights = query("keyTangent", outWeight=True)
    keys: list[dict[str, Any]] = []
    for index, (frame, value) in enumerate(zip(times, values)):
        in_type = str(in_types[index]) if index < len(in_types) else "auto"
        out_type = str(out_types[index]) if index < len(out_types) else "auto"
        key = {
            "frame": float(frame),
            "value": float(value),
            "interpolation": "constant" if out_type in {"step", "stepnext"} else out_type,
            "in_tangent": in_type,
            "out_tangent": out_type,
        }
        if index < len(in_angles):
            key["in_angle"] = float(in_angles[index])
        if index < len(out_angles):
            key["out_angle"] = float(out_angles[index])
        if index < len(in_weights):
            key["in_weight"] = float(in_weights[index])
        if index < len(out_weights):
            key["out_weight"] = float(out_weights[index])
        keys.append(key)
    weighted = query("keyTangent", weightedTangents=True)
    return {
        "keys": keys,
        "input_domain": input_domain,
        "weighted_tangents": bool(weighted[0]) if weighted else False,
        "pre_infinity": _attribute_value(cmds, node, "preInfinity"),
        "post_infinity": _attribute_value(cmds, node, "postInfinity"),
    }


def _constraint_payloads(
    cmds: Any,
    nodes: list[str],
    connections: list[dict[str, Any]],
    canonical: Any,
    node_types: dict[str, str],
    *,
    include_attribute_values: bool,
) -> list[dict[str, Any]]:
    command_names = {
        "parentConstraint": "parentConstraint",
        "pointConstraint": "pointConstraint",
        "orientConstraint": "orientConstraint",
        "scaleConstraint": "scaleConstraint",
        "aimConstraint": "aimConstraint",
        "poleVectorConstraint": "poleVectorConstraint",
        "geometryConstraint": "geometryConstraint",
        "normalConstraint": "normalConstraint",
        "tangentConstraint": "tangentConstraint",
    }
    result: list[dict[str, Any]] = []
    incoming_by_target: dict[str, list[dict[str, Any]]] = {}
    outgoing_by_source: dict[str, list[dict[str, Any]]] = {}
    for connection in connections:
        incoming_by_target.setdefault(str(connection.get("target_node") or ""), []).append(connection)
        outgoing_by_source.setdefault(str(connection.get("source_node") or ""), []).append(connection)
    for node in nodes:
        source_type = str(node_types.get(node) or "unknown")
        command_name = command_names.get(source_type)
        if not command_name:
            continue
        command = getattr(cmds, command_name)
        if include_attribute_values:
            try:
                targets = command(node, q=True, targetList=True) or []
            except Exception:
                targets = []
            try:
                aliases = command(node, q=True, weightAliasList=True) or []
            except Exception:
                aliases = []
        else:
            targets = []
            aliases = []
            seen_targets: set[str] = set()
            for connection in incoming_by_target.get(node, []):
                if not str(connection.get("target_attribute") or "").startswith("target["):
                    continue
                candidate = str(connection["source_node"] or "")
                if candidate in seen_targets:
                    continue
                try:
                    if node_types.get(candidate) not in ("transform", "joint"):
                        continue
                except Exception:
                    continue
                seen_targets.add(candidate)
                targets.append(candidate)
        target_payloads: list[dict[str, Any]] = []
        for index, target in enumerate(targets):
            alias = str(aliases[index]) if index < len(aliases) else ""
            target_payloads.append({
                "native_id": canonical(target),
                "weight_attribute": alias,
                "weight": _attribute_value(cmds, node, alias) if alias else None,
            })
        driven = ""
        for connection in outgoing_by_source.get(node, []):
            candidate = connection["target_node"]
            try:
                if node_types.get(candidate) in ("transform", "joint"):
                    driven = candidate
                    break
            except Exception:
                pass
        result.append({
            "native_id": node,
            "type": PORTABLE_NODE_TYPES.get(source_type, "constraint.opaque").split(".", 1)[-1],
            "source_type": source_type,
            "targets": target_payloads,
            "driven_native_id": driven,
            "enabled": bool(_attribute_value(cmds, node, "nodeState") != 1) if include_attribute_values else True,
            "evaluation_mode": "source_proxy",
        })
    return result
