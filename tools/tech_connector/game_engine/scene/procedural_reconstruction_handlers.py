"""Connected-host implementations for approved procedural reconstruction hooks."""

from __future__ import annotations

import json
from typing import Any, Callable

from tech_connector.game_engine.scene.procedural_interchange_service import provider_reconstruction_hooks


def connected_reconstruction_hook_adapters(
    provider: str,
    bridge: Any,
    *,
    timeout: float = 120.0,
) -> dict[str, Callable[[dict[str, Any]], Any]]:
    """Bind registered hook names to one connected, explicitly supplied host bridge."""
    provider_key = str(provider or "").strip().lower().split(":", 1)[0]
    hooks = provider_reconstruction_hooks(provider_key)

    def invoke(operation: dict[str, Any]) -> Any:
        typed = getattr(bridge, "reconstruct_procedural_feature", None)
        if callable(typed):
            return typed(dict(operation), timeout=float(timeout))
        source = _reconstruction_source(provider_key, operation)
        execute = getattr(bridge, "execute", None) or getattr(bridge, "execute_python", None)
        if not source or not callable(execute):
            raise RuntimeError(
                f"The connected {provider_key} bridge has no implementation for {operation.get('hook')}."
            )
        response = execute(source, timeout=float(timeout))
        if isinstance(response, tuple) and len(response) >= 2 and not response[0]:
            raise RuntimeError(str(response[1]))
        return response[1] if isinstance(response, tuple) and len(response) >= 2 else response

    return {hook: invoke for hook in set(hooks.values())}


def _reconstruction_source(provider: str, operation: dict[str, Any]) -> str:
    payload = json.dumps(operation, separators=(",", ":"))
    literal = repr(payload)
    if provider == "blender":
        return "\n".join((
            "import json", "import bpy", f"operation = json.loads({literal})",
            "target = bpy.data.objects.get(operation.get('source_native_id', ''))",
            "if target is None: raise RuntimeError('Missing Blender reconstruction target')",
            "feature = operation.get('feature', '')", "payload = operation.get('native_payload')",
            "applied = 0", "unresolved = []",
            "def rebuild_tree(tree, graph):",
            "    global applied",
            "    created = {}",
            "    for item in graph.get('nodes', []):",
            "        node_id = str(item.get('id') or item.get('node_id') or item.get('name') or '')",
            "        node = tree.nodes.get(str(item.get('name') or node_id))",
            "        if node is None: node = tree.nodes.new(str(item.get('type') or item.get('operation') or 'ShaderNodeValue'))",
            "        if item.get('name'): node.name = str(item['name'])",
            "        for key, value in (item.get('parameters') or item.get('properties') or {}).items():",
            "            if hasattr(node, key): setattr(node, key, value)",
            "        created[node_id] = node; applied += 1",
            "    for edge in graph.get('connections', []):",
            "        source = created.get(str(edge.get('source') or edge.get('from') or ''))",
            "        destination = created.get(str(edge.get('target') or edge.get('to') or ''))",
            "        if source is None or destination is None: unresolved.append('connection'); continue",
            "        output = source.outputs.get(str(edge.get('source_socket') or '')) if edge.get('source_socket') else source.outputs[0]",
            "        input_socket = destination.inputs.get(str(edge.get('target_socket') or '')) if edge.get('target_socket') else destination.inputs[0]",
            "        tree.links.new(output, input_socket)",
            "if feature == 'modifiers':",
            "    for item in payload or []:",
            "        name = str(item.get('name') or item.get('type') or 'Modifier')", "        kind = str(item.get('type') or '')",
            "        modifier = target.modifiers.get(name)",
            "        if modifier is None:",
            "            try: modifier = target.modifiers.new(name=name, type=kind)",
            "            except Exception: unresolved.append(name); continue",
            "        modifier.show_viewport = bool(item.get('enabled', True)); applied += 1",
            "elif feature == 'geometry_nodes':",
            "    modifier = next((item for item in target.modifiers if item.type == 'NODES'), None)",
            "    if modifier is None: modifier = target.modifiers.new(name='GeometryNodes', type='NODES')",
            "    if modifier.node_group is None: modifier.node_group = bpy.data.node_groups.new(str((payload or {}).get('name') or 'TC Geometry Nodes'), 'GeometryNodeTree')",
            "    rebuild_tree(modifier.node_group, payload or {})",
            "elif feature in ('shader_graph', 'node_tree'):",
            "    material = target.active_material",
            "    if material is None: raise RuntimeError('Target has no active material')",
            "    material.use_nodes = True", "    tree = material.node_tree",
            "    rebuild_tree(tree, payload or {})",
            "else: unresolved.append(feature)",
            "print(json.dumps({'ok': not unresolved, 'applied': applied, 'unresolved': unresolved}))",
        ))
    if provider == "houdini":
        return "\n".join((
            "import json", "import hou", f"operation = json.loads({literal})",
            "payload = operation.get('native_payload') or {}", "graph = payload.get('node_graph', payload)",
            "path = str(graph.get('path') or operation.get('source_native_id') or '')", "node = hou.node(path)",
            "if node is None:",
            "    parent_path, _, name = path.rpartition('/')", "    parent = hou.node(parent_path)",
            "    if parent is None: raise RuntimeError('Missing Houdini parent network: ' + parent_path)",
            "    type_name = str(graph.get('type') or '').split('/')[-1]", "    node = parent.createNode(type_name, node_name=name)",
            "applied = 0", "unresolved = []",
            "for name, value in (graph.get('parameters') or {}).items():",
            "    parm = node.parm(name)",
            "    if parm is None: unresolved.append(name); continue",
            "    try: parm.set(value); applied += 1",
            "    except Exception: unresolved.append(name)",
            "print(json.dumps({'ok': not unresolved, 'applied': applied, 'unresolved': unresolved, 'path': node.path()}))",
        ))
    if provider == "unreal":
        return "raise RuntimeError('Unreal procedural reconstruction requires UnrealBridge.reconstruct_procedural_feature so backup, compile, and readback cannot be bypassed')"
    return ""
