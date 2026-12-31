"""Explicit, conflict-checked TC override write-back to source applications."""

from __future__ import annotations

import json
import hashlib
import math
from typing import Any
import uuid

from tech_connector.game_engine.scene.coordinate_space_service import (
    shared_matrix_to_provider_native,
    shared_to_provider_native,
)
from tech_connector.game_engine.scene.federated_scene_service import source_file_fingerprint


WRITEBACK_SCHEMA = "tech_connector.round_trip_writeback_plan.v2"
_ALLOWED_CHANGES = frozenset({
    "translation", "world_matrix", "visible", "animation_curves",
    "animation_layers", "material_parameters", "material_graph",
    "rig_attributes", "rig_graph", "topology_positions", "topology_mesh",
})
_PROVIDER_CHANGE_CAPABILITIES = {
    "maya": frozenset({
        "translation", "world_matrix", "visible", "animation_curves", "animation_layers",
        "material_parameters", "rig_attributes", "topology_positions",
    }),
    "blender": _ALLOWED_CHANGES,
    "unity": _ALLOWED_CHANGES,
    "houdini": frozenset({"translation", "world_matrix", "visible"}),
    "3dsmax": frozenset({"translation", "world_matrix", "visible"}),
    "motionbuilder": frozenset({"translation", "world_matrix", "visible"}),
    "unreal": frozenset({"translation", "visible"}),
}


def mesh_topology_sha256(vertex_count: int, faces: list[list[int]]) -> str:
    """Return the canonical precondition signature used by connectivity patches."""
    payload = {"vertex_count": int(vertex_count), "faces": [[int(index) for index in face] for face in faces]}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def prepare_round_trip_writeback(
    document: Any,
    blobs: dict[str, bytes | bytearray | memoryview],
    overrides: list[dict[str, Any]],
    *,
    source_id: str = "",
) -> dict[str, Any]:
    """Validate overrides and prepare source-native changes without mutation."""
    contract = getattr(document, "rig_graph", None)
    metadata = getattr(contract, "metadata", {}) if contract is not None else {}
    round_trip = metadata.get("round_trip_contract") if isinstance(metadata, dict) else None
    if not isinstance(round_trip, dict):
        raise ValueError("The scene has no round-trip contract.")
    sources = [
        source for source in getattr(document, "sources", [])
        if isinstance(source, dict) and str(source.get("authority") or "") == "source_capture"
    ]
    if source_id:
        sources = [source for source in sources if str(source.get("source_id") or "") == str(source_id)]
    if len(sources) != 1:
        raise ValueError("Select exactly one captured source for write-back.")
    source = dict(sources[0])
    provider = str(source.get("provider") or round_trip.get("source_provider") or "").lower().split(":", 1)[0]
    source_path = str(source.get("source_path") or "")
    saved_fingerprint = source.get("source_fingerprint") if isinstance(source.get("source_fingerprint"), dict) else {}
    current_fingerprint = source_file_fingerprint(source_path) if source_path else {"exists": False}
    conflict = bool(
        saved_fingerprint.get("exists")
        and current_fingerprint.get("exists")
        and any(
            saved_fingerprint.get(key) != current_fingerprint.get(key)
            for key in ("size", "mtime_ns", "head_sha256")
        )
    )
    source_packet = _source_packet(document, blobs)
    unit_linear = str(source_packet.get("unit_linear") or "") or None
    up_axis = str(source_packet.get("up_axis") or "") or None
    mapping = round_trip.get("source_to_tc_object_ids")
    if not isinstance(mapping, dict):
        mapping = {}
    reverse_mapping = {str(tc_id): str(native_id) for native_id, tc_id in mapping.items()}
    operations: list[dict[str, Any]] = []
    errors: list[str] = []
    for index, override in enumerate(overrides or []):
        if not isinstance(override, dict):
            errors.append(f"override[{index}] is not an object")
            continue
        tc_id = str(override.get("tc_id") or override.get("id") or "")
        native_id = str(override.get("source_native_id") or reverse_mapping.get(tc_id) or "")
        if not native_id or str(mapping.get(native_id) or "") != tc_id:
            errors.append(f"override[{index}] has no verified source-to-TC identity mapping")
            continue
        changes = override.get("changes") if isinstance(override.get("changes"), dict) else {}
        unsupported = sorted(set(changes).difference(_ALLOWED_CHANGES))
        if unsupported:
            errors.append(f"override[{index}] contains unsupported changes: {', '.join(unsupported)}")
            continue
        provider_unsupported = sorted(
            set(changes).difference(_PROVIDER_CHANGE_CAPABILITIES.get(provider, frozenset()))
        )
        if provider_unsupported:
            errors.append(
                f"override[{index}] is not supported by the {provider} transactional adapter: "
                + ", ".join(provider_unsupported)
            )
            continue
        native_changes: dict[str, Any] = {}
        if "translation" in changes:
            value = changes["translation"]
            if not isinstance(value, (list, tuple)) or len(value) < 3:
                errors.append(f"override[{index}] translation must have three values")
                continue
            native_changes["translation"] = list(
                shared_to_provider_native(provider, value, unit_linear, up_axis)
            )
        if "world_matrix" in changes:
            value = changes["world_matrix"]
            try:
                native_changes["world_matrix"] = list(
                    shared_matrix_to_provider_native(provider, value, unit_linear, up_axis)
                )
            except (TypeError, ValueError) as exc:
                errors.append(f"override[{index}] world_matrix is invalid: {exc}")
                continue
        if "visible" in changes:
            native_changes["visible"] = bool(changes["visible"])
        for animation_field in ("animation_curves", "animation_layers"):
            if animation_field not in changes:
                continue
            curves = changes[animation_field]
            if not isinstance(curves, list):
                errors.append(f"override[{index}] {animation_field} must be a list")
                break
            normalized_curves = []
            for curve in curves:
                if not isinstance(curve, dict):
                    errors.append(f"override[{index}] contains an invalid animation curve")
                    break
                attribute = str(curve.get("attribute") or curve.get("property") or "")
                if not attribute:
                    errors.append(f"override[{index}] contains an animation curve without an attribute")
                    break
                if provider == "unity" and not str(curve.get("clip_path") or ""):
                    errors.append(f"override[{index}] Unity animation curve {attribute} requires clip_path")
                    break
                if attribute.lower().startswith(("translate", "rotate", "scale")) and str(curve.get("value_space") or "") != "source_native":
                    errors.append(
                        f"override[{index}] transform animation curve {attribute} requires value_space=source_native"
                    )
                    break
                keys = curve.get("keys")
                if not isinstance(keys, list) or any(
                    not isinstance(key, dict)
                    or not _finite(key.get("frame"))
                    or not _finite(key.get("value"))
                    for key in keys
                ):
                    errors.append(f"override[{index}] animation curve {attribute} has invalid keys")
                    break
                normalized = {
                    "attribute": attribute,
                    "value_space": str(curve.get("value_space") or "scalar"),
                    "keys": [dict(key) for key in keys],
                }
                for metadata_key in (
                    "clip_path", "relative_path", "component_type", "layer", "blend_mode",
                    "weight", "pre_wrap_mode", "post_wrap_mode", "rotation_order",
                ):
                    if metadata_key in curve:
                        normalized[metadata_key] = curve[metadata_key]
                normalized_curves.append(normalized)
            else:
                native_changes[animation_field] = normalized_curves
            if len(normalized_curves) != len(curves):
                break
        if any(field in changes and field not in native_changes for field in ("animation_curves", "animation_layers")):
            continue
        for field in ("material_parameters", "rig_attributes"):
            if field not in changes:
                continue
            values = changes[field]
            if not isinstance(values, dict) or any(
                not isinstance(name, str) or not _json_scalar_or_vector(value)
                for name, value in values.items()
            ):
                errors.append(f"override[{index}] {field} must contain JSON scalar/vector values")
                break
            native_changes[field] = dict(values)
        else:
            pass
        if any(field in changes and field not in native_changes for field in ("material_parameters", "rig_attributes")):
            continue
        for field in ("material_graph", "rig_graph"):
            if field not in changes:
                continue
            graph_patch = changes[field]
            if not isinstance(graph_patch, dict) or not isinstance(graph_patch.get("nodes", []), list) or not isinstance(graph_patch.get("connections", []), list):
                errors.append(f"override[{index}] {field} must contain nodes and connections lists")
                break
            native_changes[field] = json.loads(json.dumps(graph_patch))
        if any(field in changes and field not in native_changes for field in ("material_graph", "rig_graph")):
            continue
        if "topology_positions" in changes:
            positions = changes["topology_positions"]
            if not isinstance(positions, list) or any(
                not isinstance(point, (list, tuple)) or len(point) < 3
                for point in positions
            ):
                errors.append(f"override[{index}] topology_positions must be a point list")
                continue
            native_changes["topology_positions"] = [
                list(shared_to_provider_native(provider, point, unit_linear, up_axis))
                for point in positions
            ]
        if "topology_mesh" in changes:
            try:
                native_changes["topology_mesh"] = _normalize_topology_mesh(
                    changes["topology_mesh"], provider, unit_linear, up_axis
                )
            except (TypeError, ValueError) as exc:
                errors.append(f"override[{index}] topology_mesh is invalid: {exc}")
                continue
        operations.append({
            "tc_id": tc_id,
            "source_native_id": native_id,
            "changes": native_changes,
        })
    domains = sorted({key for operation in operations for key in operation.get("changes", {})})
    return {
        "schema": WRITEBACK_SCHEMA,
        "provider": provider,
        "source_id": str(source.get("source_id") or ""),
        "source_path": source_path,
        "saved_source_fingerprint": saved_fingerprint,
        "current_source_fingerprint": current_fingerprint,
        "source_conflict": conflict,
        "operations": operations,
        "errors": errors,
        "valid": not conflict and not errors and bool(operations),
        "approval_required": True,
        "approved": False,
        "dry_run": True,
        "transaction_id": str(uuid.uuid4()),
        "domains": domains,
        "mutation_scope": "mapped_transactional_overrides_only",
        "rollback_policy": "host_undo_transaction_on_any_failure",
        "topology_policy": "connectivity_replacement_requires_expected_signature_and_host_undo",
        "provider_capabilities": sorted(_PROVIDER_CHANGE_CAPABILITIES.get(provider, frozenset())),
    }


def round_trip_writeback_capabilities(provider: str) -> dict[str, Any]:
    key = str(provider or "").strip().lower().split(":", 1)[0]
    if key == "max":
        key = "3dsmax"
    changes = sorted(_PROVIDER_CHANGE_CAPABILITIES.get(key, frozenset()))
    return {
        "provider": key,
        "transactional_changes": changes,
        "available": bool(changes),
        "approval_required": True,
        "source_fingerprint_required": True,
        "connectivity_topology_replacement": "topology_mesh" in changes,
        "semantic_conditions": {
            "animation_layers": "Each curve retains clip_path, binding path, component type, layer, wrap modes, and weighted tangents.",
            "material_parameters": "Target-native property names and typed scalar/vector/texture values are required.",
            "graph_patches": "Graph node kinds must exist in the target host or a registered graph handler.",
            "topology_mesh": "The canonical expected_topology_sha256 precondition must match before replacement.",
        },
    }


def execute_round_trip_writeback(
    plan: dict[str, Any],
    bridge: Any,
    *,
    approved: bool,
    dry_run: bool = True,
    timeout: float = 60.0,
) -> dict[str, Any]:
    """Execute an already validated plan only after explicit approval."""
    if str(plan.get("schema") or "") != WRITEBACK_SCHEMA:
        raise ValueError("Unsupported round-trip write-back plan.")
    if plan.get("source_conflict"):
        return {"ok": False, "status": "source_conflict", "mutated": False}
    if plan.get("errors") or not plan.get("operations"):
        return {"ok": False, "status": "invalid_plan", "mutated": False, "errors": list(plan.get("errors") or [])}
    if not approved:
        return {"ok": False, "status": "approval_required", "mutated": False}
    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "mutated": False,
            "operation_count": len(plan.get("operations") or []),
        }
    apply_patch = getattr(bridge, "apply_round_trip_patch", None)
    if callable(apply_patch):
        response = apply_patch(
            list(plan.get("operations") or []),
            source_path=str(plan.get("source_path") or ""),
            expected_fingerprint=dict(plan.get("current_source_fingerprint") or {}),
            transaction_id=str(plan.get("transaction_id") or ""),
            timeout=float(timeout),
        )
        ok, payload = _normalize_bridge_response(response)
    else:
        source = _writeback_source(str(plan.get("provider") or ""), list(plan.get("operations") or []))
        execute = getattr(bridge, "execute", None) or getattr(bridge, "execute_python", None)
        if not source or not callable(execute):
            return {"ok": False, "status": "adapter_unavailable", "mutated": False}
        response = execute(source, timeout=float(timeout))
        ok, payload = _normalize_bridge_response(response)
    return {
        "ok": bool(ok),
        "status": "applied" if ok else "apply_failed",
        "mutated": bool(ok),
        "operation_count": len(plan.get("operations") or []),
        "result": payload,
    }


def _source_packet(document: Any, blobs: dict[str, bytes | bytearray | memoryview]) -> dict[str, Any]:
    name = str(getattr(document, "metadata", {}).get("source_scene_packet_blob") or "")
    payload = blobs.get(name)
    if payload is None:
        raise ValueError("The preserved source packet is missing.")
    value = json.loads(bytes(payload).decode("utf-8"))
    if not isinstance(value, dict):
        raise ValueError("The preserved source packet is invalid.")
    return value


def _normalize_topology_mesh(
    value: Any,
    provider: str,
    unit_linear: str | None,
    up_axis: str | None,
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TypeError("must be an object")
    positions = value.get("positions")
    indices = value.get("indices")
    if not isinstance(positions, list) or not positions or any(
        not isinstance(point, (list, tuple)) or len(point) < 3 or not all(_finite(component) for component in point[:3])
        for point in positions
    ):
        raise ValueError("positions must be a non-empty finite point list")
    if not isinstance(indices, list) or not indices or any(
        isinstance(item, bool) or not isinstance(item, int) or item < 0 or item >= len(positions)
        for item in indices
    ):
        raise ValueError("indices must reference the supplied positions")
    face_sizes = value.get("face_sizes")
    if face_sizes is None:
        if len(indices) % 3:
            raise ValueError("triangle indices must be divisible by three when face_sizes is omitted")
        face_sizes = [3] * (len(indices) // 3)
    if not isinstance(face_sizes, list) or any(
        isinstance(size, bool) or not isinstance(size, int) or size < 3 for size in face_sizes
    ) or sum(face_sizes) != len(indices):
        raise ValueError("face_sizes must describe every index exactly once")
    expected = str(value.get("expected_topology_sha256") or "")
    if not expected:
        raise ValueError("expected_topology_sha256 is required for connectivity replacement")
    result: dict[str, Any] = {
        "positions": [list(shared_to_provider_native(provider, point, unit_linear, up_axis)) for point in positions],
        "indices": list(indices),
        "face_sizes": list(face_sizes),
        "expected_topology_sha256": expected,
    }
    for field in ("normals", "uvs", "submesh_face_counts", "material_slots"):
        if field in value:
            result[field] = json.loads(json.dumps(value[field]))
    return result


def _writeback_source(provider: str, operations: list[dict[str, Any]]) -> str:
    payload = json.dumps(operations, separators=(",", ":"))
    literal = repr(payload)
    advanced = {
        key for operation in operations for key in operation.get("changes", {})
        if key in {
            "animation_curves", "animation_layers", "material_parameters", "material_graph",
            "rig_attributes", "rig_graph", "topology_positions", "topology_mesh",
        }
    }
    if advanced and provider not in {"maya", "blender"}:
        return ""
    if provider == "maya":
        return "\n".join((
            "import json", "import maya.cmds as cmds", f"operations = json.loads({literal})",
            "cmds.undoInfo(openChunk=True, chunkName='Tech Connector Round Trip')",
            "try:",
            "    for operation in operations:",
            "        node = operation['source_native_id']", "        changes = operation['changes']",
            "        if not cmds.objExists(node): raise RuntimeError('Missing source node: ' + node)",
            "        if 'world_matrix' in changes: cmds.xform(node, worldSpace=True, matrix=changes['world_matrix'])",
            "        elif 'translation' in changes: cmds.xform(node, worldSpace=True, translation=changes['translation'])",
            "        if 'visible' in changes: cmds.setAttr(node + '.visibility', bool(changes['visible']))",
            "        for curve in changes.get('animation_curves', []) + changes.get('animation_layers', []):",
            "            layer = str(curve.get('layer') or '')",
            "            if layer and not cmds.objExists(layer): cmds.animLayer(layer)",
            "            if layer: cmds.animLayer(layer, edit=True, attribute=node + '.' + curve['attribute'])",
            "            for key in curve['keys']:",
            "                kwargs = {'attribute': curve['attribute'], 'time': key['frame'], 'value': key['value']}",
            "                if layer: kwargs['animLayer'] = layer",
            "                cmds.setKeyframe(node, **kwargs)",
            "        for attribute, value in changes.get('rig_attributes', {}).items():",
            "            target = attribute if '.' in attribute else node + '.' + attribute",
            "            if not cmds.objExists(target): raise RuntimeError('Missing rig attribute: ' + target)",
            "            cmds.setAttr(target, *value) if isinstance(value, list) else cmds.setAttr(target, value)",
            "        for attribute, value in changes.get('material_parameters', {}).items():",
            "            if '.' not in attribute or not cmds.objExists(attribute): raise RuntimeError('Material parameter must be an existing node.attribute: ' + attribute)",
            "            cmds.setAttr(attribute, *value) if isinstance(value, list) else cmds.setAttr(attribute, value)",
            "        points = changes.get('topology_positions')",
            "        if points is not None:",
            "            count = int(cmds.polyEvaluate(node, vertex=True))",
            "            if count != len(points): raise RuntimeError('Topology vertex count changed; refusing positional patch')",
            "            for index, point in enumerate(points): cmds.xform(f'{node}.vtx[{index}]', objectSpace=True, translation=point)",
            "except Exception:",
            "    cmds.undoInfo(closeChunk=True)", "    cmds.undo()", "    raise",
            "else:", "    cmds.undoInfo(closeChunk=True)",
            "print(json.dumps({'ok': True, 'applied': len(operations)}))",
        ))
    if provider == "blender":
        return "\n".join((
            "import json", "import hashlib", "import bpy", "from mathutils import Matrix, Vector", f"operations = json.loads({literal})",
            "def tc_apply_node_graph(tree, graph):",
            "    created = {}",
            "    for row in graph.get('nodes', []):",
            "        node_id = str(row.get('id') or row.get('node_id') or row.get('name') or '')",
            "        node = tree.nodes.get(str(row.get('name') or node_id))",
            "        if node is None: node = tree.nodes.new(str(row.get('type') or row.get('operation') or 'ShaderNodeValue'))",
            "        if row.get('name'): node.name = str(row['name'])",
            "        for key, value in (row.get('parameters') or row.get('properties') or {}).items():",
            "            if hasattr(node, key): setattr(node, key, value)",
            "        created[node_id] = node",
            "    for edge in graph.get('connections', []):",
            "        source = created.get(str(edge.get('source') or edge.get('from') or ''))",
            "        target = created.get(str(edge.get('target') or edge.get('to') or ''))",
            "        if source is None or target is None: raise RuntimeError('Graph connection references a missing node')",
            "        source_socket = source.outputs.get(str(edge.get('source_socket') or '')) if edge.get('source_socket') else source.outputs[0]",
            "        target_socket = target.inputs.get(str(edge.get('target_socket') or '')) if edge.get('target_socket') else target.inputs[0]",
            "        tree.links.new(source_socket, target_socket)",
            "bpy.ops.ed.undo_push(message='Before Tech Connector Round Trip')",
            "try:",
            "    for operation in operations:",
            "        node = bpy.data.objects.get(operation['source_native_id'])",
            "        if node is None: raise RuntimeError('Missing source object: ' + operation['source_native_id'])",
            "        changes = operation['changes']",
            "        if 'world_matrix' in changes:",
            "            rows = [changes['world_matrix'][index:index + 4] for index in range(0, 16, 4)]",
            "            node.matrix_world = Matrix(rows).transposed()",
            "        elif 'translation' in changes: node.matrix_world.translation = Vector(changes['translation'])",
            "        if 'visible' in changes: node.hide_viewport = not bool(changes['visible'])",
            "        for curve in changes.get('animation_curves', []) + changes.get('animation_layers', []):",
            "            layer = str(curve.get('layer') or '')",
            "            if layer:",
            "                action = bpy.data.actions.get(layer) or bpy.data.actions.new(layer)",
            "                if getattr(action, 'fcurves', None) is not None:",
            "                    channel = action.fcurves.find(curve['attribute']) or action.fcurves.new(curve['attribute'])",
            "                else:",
            "                    channel = action.fcurve_ensure_for_datablock(node, curve['attribute'])",
            "                for key in curve['keys']:",
            "                    point = channel.keyframe_points.insert(key['frame'], key['value'])",
            "                    if 'in_tangent' in key: point.handle_left.y = key['value'] - key['in_tangent'] / 3.0",
            "                    if 'out_tangent' in key: point.handle_right.y = key['value'] + key['out_tangent'] / 3.0",
            "                if node.animation_data is None: node.animation_data_create()",
            "                track = node.animation_data.nla_tracks.get(layer) or node.animation_data.nla_tracks.new(); track.name = layer",
            "                if not track.strips: track.strips.new(layer, int(curve['keys'][0]['frame']), action)",
            "            else:",
            "                for key in curve['keys']:",
            "                    setattr(node, curve['attribute'], key['value']); node.keyframe_insert(data_path=curve['attribute'], frame=key['frame'])",
            "        for attribute, value in changes.get('rig_attributes', {}).items(): node[attribute] = value",
            "        material = node.active_material",
            "        for attribute, value in changes.get('material_parameters', {}).items():",
            "            if material is None: raise RuntimeError('Object has no active material: ' + node.name)",
            "            setattr(material, attribute, value) if hasattr(material, attribute) else material.__setitem__(attribute, value)",
            "        if changes.get('material_graph'):",
            "            if material is None: raise RuntimeError('Material graph requires an active material')",
            "            material.use_nodes = True; tc_apply_node_graph(material.node_tree, changes['material_graph'])",
            "        if changes.get('rig_graph'):",
            "            for row in changes['rig_graph'].get('nodes', []):",
            "                if str(row.get('kind') or row.get('category') or '') != 'constraint': raise RuntimeError('Blender portable rig graph accepts constraint nodes only')",
            "                constraint = node.constraints.new(str(row.get('type') or 'COPY_TRANSFORMS'))",
            "                constraint.name = str(row.get('name') or row.get('id') or constraint.name)",
            "        points = changes.get('topology_positions')",
            "        if points is not None:",
            "            if node.type != 'MESH' or len(node.data.vertices) != len(points): raise RuntimeError('Topology vertex count changed; refusing positional patch')",
            "            for vertex, point in zip(node.data.vertices, points): vertex.co = point",
            "        topology = changes.get('topology_mesh')",
            "        if topology is not None:",
            "            if node.type != 'MESH': raise RuntimeError('Topology replacement requires a mesh object')",
            "            current = {'vertex_count': len(node.data.vertices), 'faces': [list(face.vertices) for face in node.data.polygons]}",
            "            signature = hashlib.sha256(json.dumps(current, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()",
            "            if signature != topology['expected_topology_sha256']: raise RuntimeError('Mesh connectivity changed after capture')",
            "            indices = topology['indices']; sizes = topology['face_sizes']; cursor = 0; faces = []",
            "            for size in sizes: faces.append(indices[cursor:cursor + size]); cursor += size",
            "            if cursor != len(indices): raise RuntimeError('Topology face sizes do not consume the index buffer')",
            "            node.data.clear_geometry(); node.data.from_pydata(topology['positions'], [], faces); node.data.update()",
            "except Exception:", "    bpy.ops.ed.undo()", "    raise",
            "print(json.dumps({'ok': True, 'applied': len(operations)}))",
        ))
    if provider == "houdini":
        return "\n".join((
            "import json", "import hou", f"operations = json.loads({literal})",
            "for operation in operations:",
            "    node = hou.node(operation['source_native_id'])",
            "    if node is None: raise RuntimeError('Missing source node: ' + operation['source_native_id'])",
            "    changes = operation['changes']",
            "    if 'world_matrix' in changes: node.setWorldTransform(hou.Matrix4(tuple(changes['world_matrix'])))",
            "    elif 'translation' in changes:",
            "        matrix = node.worldTransform()", "        matrix.setAt(3, 0, changes['translation'][0])",
            "        matrix.setAt(3, 1, changes['translation'][1])", "        matrix.setAt(3, 2, changes['translation'][2])",
            "        node.setWorldTransform(matrix)",
            "    if 'visible' in changes: node.setDisplayFlag(bool(changes['visible']))",
            "print(json.dumps({'ok': True, 'applied': len(operations)}))",
        ))
    if provider == "3dsmax":
        return "\n".join((
            "import json", "import pymxs", "rt = pymxs.runtime", f"operations = json.loads({literal})",
            "for operation in operations:",
            "    node = rt.getAnimByHandle(int(operation['source_native_id']))",
            "    if node is None: raise RuntimeError('Missing source node: ' + operation['source_native_id'])",
            "    changes = operation['changes']",
            "    if 'world_matrix' in changes:",
            "        m = changes['world_matrix']",
            "        node.transform = rt.matrix3(rt.point3(*m[0:3]), rt.point3(*m[4:7]), rt.point3(*m[8:11]), rt.point3(*m[12:15]))",
            "    elif 'translation' in changes: node.position = rt.point3(*changes['translation'])",
            "    if 'visible' in changes: node.isHidden = not bool(changes['visible'])",
            "print(json.dumps({'ok': True, 'applied': len(operations)}))",
        ))
    if provider == "motionbuilder":
        return "\n".join((
            "import json", "from pyfbsdk import FBFindModelByLabelName, FBMatrix, FBVector3d", f"operations = json.loads({literal})",
            "for operation in operations:",
            "    node = FBFindModelByLabelName(operation['source_native_id'].split('|')[-1])",
            "    if node is None: raise RuntimeError('Missing source model: ' + operation['source_native_id'])",
            "    changes = operation['changes']",
            "    if 'world_matrix' in changes:",
            "        matrix = FBMatrix()", "        values = changes['world_matrix']",
            "        for index in range(16): matrix[index] = values[index]", "        node.SetMatrix(matrix)",
            "    elif 'translation' in changes: node.Translation = FBVector3d(*changes['translation'])",
            "    if 'visible' in changes: node.Show = bool(changes['visible'])",
            "print(json.dumps({'ok': True, 'applied': len(operations)}))",
        ))
    if provider == "unreal" and all("world_matrix" not in operation.get("changes", {}) for operation in operations):
        return "\n".join((
            "import json", "import unreal", f"operations = json.loads({literal})",
            "for operation in operations:",
            "    actor = unreal.load_object(None, operation['source_native_id'])",
            "    if actor is None: raise RuntimeError('Missing source actor: ' + operation['source_native_id'])",
            "    changes = operation['changes']",
            "    if 'translation' in changes: actor.set_actor_location(unreal.Vector(*changes['translation']), False, False)",
            "    if 'visible' in changes: actor.set_is_temporarily_hidden_in_editor(not bool(changes['visible']))",
            "print(json.dumps({'ok': True, 'applied': len(operations)}))",
        ))
    return ""


def _normalize_bridge_response(response: Any) -> tuple[bool, Any]:
    if isinstance(response, tuple) and len(response) >= 2:
        return bool(response[0]), response[1]
    if isinstance(response, dict):
        return bool(response.get("ok", True)), response
    return True, response


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _json_scalar_or_vector(value: Any) -> bool:
    if isinstance(value, (str, bool, int, float)) or value is None:
        return not isinstance(value, float) or math.isfinite(value)
    return isinstance(value, (list, tuple)) and len(value) <= 16 and all(
        isinstance(item, (str, bool, int, float)) and (not isinstance(item, float) or math.isfinite(item))
        for item in value
    )
