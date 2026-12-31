"""Unreal-native reconstruction adapters for preserved Blueprint and Niagara evidence."""

from __future__ import annotations

from dataclasses import asdict
import json
from typing import Any

from tech_connector.services.unreal.graph_patch_service import build_patch, execute_patch
from tech_connector.services.unreal.unreal_operation_service import unreal_operation_payload


def execute_unreal_procedural_reconstruction(
    operation: dict[str, Any],
    bridge: Any,
    *,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Reconstruct one preserved Unreal feature through existing typed editor services."""
    feature = str(operation.get("feature") or "").strip().lower()
    if feature == "blueprint" or "blueprint" in str(operation.get("hook") or ""):
        return reconstruct_blueprint_payload(operation, bridge, timeout=timeout)
    if feature == "niagara" or "niagara" in str(operation.get("hook") or ""):
        return reconstruct_niagara_payload(operation, bridge, timeout=timeout)
    apply_typed = getattr(bridge, "apply_unreal_graph_payload", None)
    if callable(apply_typed):
        return apply_typed(dict(operation), timeout=float(timeout))
    raise RuntimeError(f"No Unreal native reconstruction adapter is registered for {feature or 'unknown feature'}.")


def reconstruct_blueprint_payload(
    operation: dict[str, Any],
    bridge: Any,
    *,
    timeout: float = 120.0,
) -> dict[str, Any]:
    payload = operation.get("native_payload")
    if not isinstance(payload, dict):
        raise ValueError("Blueprint reconstruction requires an object payload.")
    graph = _select_graph(payload)
    graph.setdefault("variables", payload.get("variables") or [])
    target_asset = _asset_path(payload, operation)
    target_graph = str(
        graph.get("graph_name") or graph.get("name") or payload.get("graph_name") or payload.get("target_graph") or "EventGraph"
    )
    operations, unsupported = _blueprint_patch_operations(graph)
    graph_spec, graph_spec_errors = _blueprint_graph_spec(graph)
    unsupported.extend(graph_spec_errors)
    if not target_asset:
        raise ValueError("Blueprint reconstruction payload has no /Game asset path.")
    if unsupported:
        return {
            "ok": False,
            "status": "unsupported_blueprint_nodes",
            "reconstructed": False,
            "target_asset": target_asset,
            "target_graph": target_graph,
            "unsupported": unsupported,
        }
    if not operations:
        raise ValueError("Blueprint reconstruction payload contains no writable nodes, pins, or connections.")
    patch = build_patch(
        target_asset,
        target_graph,
        operations,
        metadata={
            "source_path": str(operation.get("source_path") or ""),
            "source_native_id": str(operation.get("source_native_id") or ""),
            "reconstruction": "round_trip_blueprint",
            "round_trip_graph_spec": graph_spec,
            "post_apply_validation": [
                "Compile reconstructed Blueprint",
                "Read back every added node and pin connection",
                "Retain the backup asset until validation succeeds",
            ],
        },
    )
    inspect = getattr(bridge, "inspect_blueprint_graph", None)
    snapshot = _unwrap(inspect(target_asset, timeout=min(float(timeout), 30.0))) if callable(inspect) else {}
    result = execute_patch(
        patch,
        graph_snapshot=snapshot if isinstance(snapshot, dict) else {},
        allow_apply=True,
        bridge=bridge,
    )
    value = asdict(result)
    value.update({
        "status": "reconstructed" if result.ok else result.mode,
        "reconstructed": bool(result.ok and result.applied),
        "target_asset": target_asset,
        "target_graph": target_graph,
        "requested_node_count": sum(1 for item in operations if item.get("op") == "add_node"),
        "requested_connection_count": sum(1 for item in operations if item.get("op") == "connect_pins"),
    })
    if not result.ok and result.rollback.backup_asset:
        value["automatic_rollback"] = _restore_backup(
            bridge, result.rollback.backup_asset, target_asset, timeout
        )
    return value


def reconstruct_niagara_payload(
    operation: dict[str, Any],
    bridge: Any,
    *,
    timeout: float = 120.0,
) -> dict[str, Any]:
    payload = operation.get("native_payload")
    if not isinstance(payload, dict):
        raise ValueError("Niagara reconstruction requires an object payload.")
    target_asset = _asset_path(payload, operation)
    if not target_asset:
        raise ValueError("Niagara reconstruction payload has no /Game asset path.")
    requests, unsupported = _niagara_requests(payload, target_asset)
    if unsupported:
        return {
            "ok": False,
            "status": "unsupported_niagara_features",
            "reconstructed": False,
            "target_asset": target_asset,
            "unsupported": unsupported,
        }
    backup = getattr(bridge, "backup_blueprint_asset", None)
    backup_result = backup(target_asset, backup_root="/Game/AIStudio/NiagaraPatchBackups", timeout=min(float(timeout), 30.0)) if callable(backup) else {}
    backup_data = _unwrap(backup_result)
    if not isinstance(backup_data, dict) or not backup_data.get("backup_asset"):
        return {"ok": False, "status": "backup_failed", "reconstructed": False, "target_asset": target_asset, "backup": backup_result}
    receipts: list[dict[str, Any]] = []
    for request in requests:
        call = getattr(bridge, "call", None)
        if not callable(call):
            return {"ok": False, "status": "adapter_unavailable", "reconstructed": False, "target_asset": target_asset, "receipts": receipts}
        spec = unreal_operation_payload(request["operation"], request["params"])
        ok, raw = call(
            spec["function"], args=spec["args"], kwargs=spec["kwargs"],
            timeout=float(timeout), retry_safe=False, operation=request["operation"],
        )
        decoded = _decode(raw)
        applied = bool(ok and not (isinstance(decoded, dict) and decoded.get("ok") is False))
        receipts.append({"operation": request["operation"], "ok": applied, "result": decoded})
        if not applied:
            rollback = _restore_backup(bridge, str(backup_data.get("backup_asset") or ""), target_asset, timeout)
            return {
                "ok": False, "status": "apply_failed", "reconstructed": False,
                "target_asset": target_asset, "backup_asset": backup_data.get("backup_asset"), "receipts": receipts,
                "automatic_rollback": rollback,
            }
    inspect_spec = unreal_operation_payload("niagara.inspect_system", {"asset_path": target_asset})
    ok, raw = bridge.call(
        inspect_spec["function"], args=inspect_spec["args"], kwargs=inspect_spec["kwargs"],
        timeout=float(timeout), retry_safe=True, operation="niagara.inspect_system",
    )
    readback = _decode(raw)
    verified = bool(
        ok and isinstance(readback, dict) and readback.get("ok") is True
        and (readback.get("asset_path") or readback.get("asset")) == target_asset
    )
    result = {
        "ok": verified,
        "status": "reconstructed" if verified else "readback_failed",
        "reconstructed": verified,
        "target_asset": target_asset,
        "backup_asset": backup_data.get("backup_asset"),
        "operation_count": len(receipts),
        "receipts": receipts,
        "readback": readback,
    }
    if not verified:
        result["automatic_rollback"] = _restore_backup(
            bridge, str(backup_data.get("backup_asset") or ""), target_asset, timeout
        )
    return result


def _blueprint_patch_operations(graph: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    operations: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []
    nodes = graph.get("nodes") if isinstance(graph.get("nodes"), list) else []
    known_names: set[str] = set()
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            continue
        name = str(node.get("name") or node.get("id") or node.get("node_id") or f"ImportedNode_{index}")
        node_class = str(node.get("class") or node.get("node_class") or node.get("type") or "")
        palette = _blueprint_palette(node, node_class)
        if not node_class and not palette:
            unsupported.append({"node": name, "reason": "missing node class and palette identity"})
            continue
        position = node.get("position") if isinstance(node.get("position"), (list, tuple)) else []
        operations.append({
            "op": "add_node", "graph": str(graph.get("name") or "EventGraph"), "node": name,
            "node_class": node_class or palette, "palette_name": palette,
            "x": float(node.get("x", position[0] if len(position) > 0 else 0.0) or 0.0),
            "y": float(node.get("y", position[1] if len(position) > 1 else 0.0) or 0.0),
            "reason": "reconstruct preserved Blueprint node",
        })
        known_names.add(name)
        properties = node.get("editor_properties") or node.get("properties") or {}
        if isinstance(properties, dict):
            for property_name, property_value in properties.items():
                operations.append({
                    "op": "set_property", "graph": str(graph.get("name") or "EventGraph"), "node": name,
                    "property_name": str(property_name), "property_value": property_value,
                    "reason": "restore preserved Blueprint editor property",
                })
        pins = node.get("pins") if isinstance(node.get("pins"), list) else []
        for pin in pins:
            if not isinstance(pin, dict) or "default_value" not in pin and "value" not in pin:
                continue
            pin_value = pin.get("default_value", pin.get("value"))
            if pin_value in (None, "") or "output" in str(pin.get("direction") or "").lower():
                continue
            operations.append({
                "op": "set_pin_default", "graph": str(graph.get("name") or "EventGraph"), "node": name,
                "property_name": str(pin.get("name") or ""),
                "property_value": pin_value,
                "reason": "restore preserved Blueprint pin default",
            })
    connections = graph.get("connections") if isinstance(graph.get("connections"), list) else []
    for edge in connections:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("from_node") or edge.get("source") or "")
        target = str(edge.get("to_node") or edge.get("target") or "")
        if source not in known_names or target not in known_names:
            unsupported.append({"connection": edge, "reason": "connection references an unavailable node"})
            continue
        operations.append({
            "op": "connect_pins", "graph": str(graph.get("name") or "EventGraph"),
            "from_node": source, "from_pin": str(edge.get("from_pin") or edge.get("source_pin") or ""),
            "to_node": target, "to_pin": str(edge.get("to_pin") or edge.get("target_pin") or ""),
            "reason": "restore preserved Blueprint pin connection",
        })
    return operations, unsupported


def _blueprint_graph_spec(graph: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    nodes: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for index, row in enumerate(graph.get("nodes") or []):
        if not isinstance(row, dict):
            continue
        node_id = str(row.get("name") or row.get("id") or row.get("node_id") or f"ImportedNode_{index}")
        node_class = str(row.get("class") or row.get("node_class") or row.get("type") or "")
        palette = _blueprint_palette(row, node_class)
        if not palette:
            errors.append({"node": node_id, "class": node_class, "reason": "no reproducible Blueprint palette action"})
            continue
        position = row.get("position") if isinstance(row.get("position"), (list, tuple)) else []
        pin_values: dict[str, Any] = {}
        for pin in row.get("pins") or []:
            if not isinstance(pin, dict):
                continue
            value = pin.get("default_value", pin.get("value"))
            if value not in (None, "") and "output" not in str(pin.get("direction") or "").lower():
                pin_values[str(pin.get("name") or "")] = value
        nodes.append({
            "id": node_id,
            "palette_action": palette,
            "x": float(row.get("x", position[0] if len(position) > 0 else 0.0) or 0.0),
            "y": float(row.get("y", position[1] if len(position) > 1 else 0.0) or 0.0),
            "pin_values": pin_values,
        })
    known = {row["id"] for row in nodes}
    links: list[dict[str, str]] = []
    for edge in graph.get("connections") or []:
        if not isinstance(edge, dict):
            continue
        source = str(edge.get("from_node") or edge.get("source") or "")
        target = str(edge.get("to_node") or edge.get("target") or "")
        if source not in known or target not in known:
            continue
        links.append({
            "source_node": source,
            "source_pin": str(edge.get("from_pin") or edge.get("source_pin") or ""),
            "target_node": target,
            "target_pin": str(edge.get("to_pin") or edge.get("target_pin") or ""),
        })
    variables = []
    for row in graph.get("variables") or []:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        variable_type = _blueprint_basic_type(str(row.get("type") or row.get("variable_type") or ""))
        if not variable_type:
            errors.append({"variable": row.get("name"), "reason": "unsupported Blueprint variable type", "type": row.get("type")})
            continue
        variables.append({
            "name": str(row["name"]), "type": variable_type,
            "is_array": bool(row.get("is_array", False)), "default_value": row.get("default_value"),
        })
    return {"nodes": nodes, "links": links, "variables": variables}, errors


def _blueprint_palette(node: dict[str, Any], node_class: str) -> str:
    explicit = str(node.get("palette_name") or node.get("palette_action") or node.get("menu_name") or "")
    if explicit:
        return explicit
    title = str(node.get("title") or "").strip()
    lowered = title.casefold().replace(" ", "")
    if "K2Node_Event" in node_class and title:
        event_name = title[6:] if title.casefold().startswith("event ") else title
        return "AddEvent|" + "".join(event_name.split())
    if "K2Node_CallFunction" in node_class and lowered in {"printstring", "print"}:
        return "Development|PrintString"
    if "K2Node_CallFunction" in node_class and title:
        return "CallFunction|" + "".join(title.split())
    if "K2Node_IfThenElse" in node_class:
        return "Utilities|Flow Control|Branch"
    if "K2Node_Knot" in node_class:
        return "Utilities|Reroute Node"
    return title


def _blueprint_basic_type(value: str) -> str:
    lowered = str(value or "").casefold()
    for token, result in (
        ("boolean", "bool"), ("bool", "bool"), ("byte", "byte"), ("integer", "int"),
        ("int", "int"), ("double", "real"), ("float", "real"), ("real", "real"),
        ("string", "string"), ("name", "name"), ("text", "text"),
        ("vector", "vector"), ("rotator", "rotator"), ("transform", "transform"),
    ):
        if token in lowered:
            return result
    return ""


def _niagara_requests(payload: dict[str, Any], target_asset: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    requests: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []
    parameters = payload.get("user_parameters") or payload.get("parameters") or {}
    if isinstance(parameters, dict):
        parameters = [{"name": name, "value": value} for name, value in parameters.items()]
    for row in parameters if isinstance(parameters, list) else []:
        if isinstance(row, dict) and row.get("name"):
            requests.append({"operation": "niagara.set_user_parameter", "params": {
                "asset_path": target_asset, "parameter_name": str(row["name"]), "value": row.get("value"),
                "value_type": str(row.get("value_type") or row.get("type") or "auto"),
            }})
    for emitter in payload.get("emitters") or []:
        if not isinstance(emitter, dict):
            continue
        emitter_name = str(emitter.get("name") or emitter.get("emitter_name") or "")
        emitter_properties = dict(emitter.get("properties") or {})
        for key in ("enabled", "simulation_target"):
            if key in emitter:
                emitter_properties.setdefault(key, emitter[key])
        for property_name, value in emitter_properties.items():
            requests.append({"operation": "niagara.set_emitter_property", "params": {
                "system_path": target_asset, "emitter_name": emitter_name,
                "property_name": str(property_name), "value": value,
            }})
        for module in emitter.get("modules") or []:
            if not isinstance(module, dict) or not (module.get("name") or module.get("module_name")):
                continue
            module_name = str(module.get("name") or module.get("module_name") or "")
            inputs = module.get("inputs") or {}
            if isinstance(inputs, list):
                inputs = {
                    str(item.get("name") or ""): item.get("value")
                    for item in inputs if isinstance(item, dict) and item.get("name")
                }
            if not isinstance(inputs, dict):
                unsupported.append({"module": module.get("name"), "reason": "module inputs are not a mapping"})
                continue
            for input_name, value in inputs.items():
                requests.append({"operation": "niagara.set_module_input", "params": {
                    "asset_path": target_asset, "emitter_name": emitter_name,
                    "module_name": module_name, "input_name": str(input_name), "value": value,
                    "script_usage": str(module.get("script_usage") or ""), "value_type": "auto",
                }})
        for renderer_index, renderer in enumerate(emitter.get("renderers") or []):
            if not isinstance(renderer, dict):
                continue
            for property_name, value in dict(renderer.get("properties") or {}).items():
                requests.append({"operation": "niagara.set_renderer_property", "params": {
                    "asset_path": target_asset, "emitter_name": emitter_name, "renderer_index": renderer_index,
                    "property_name": str(property_name), "value": value, "value_type": "auto",
                }})
    if isinstance(payload.get("nodes"), list) and payload.get("nodes"):
        unsupported.append({"reason": "raw Niagara graph nodes require a typed module/stack translation", "count": len(payload["nodes"])})
    requests.append({"operation": "asset.save", "params": {"asset_paths": [target_asset]}})
    return requests, unsupported


def _select_graph(payload: dict[str, Any]) -> dict[str, Any]:
    for key in ("graph", "node_graph", "event_graph", "anim_graph"):
        if isinstance(payload.get(key), dict):
            return dict(payload[key])
    graphs = payload.get("graphs")
    if isinstance(graphs, list) and graphs and isinstance(graphs[0], dict):
        return dict(graphs[0])
    return payload


def _asset_path(payload: dict[str, Any], operation: dict[str, Any]) -> str:
    value = str(
        payload.get("asset_path") or payload.get("object_path") or payload.get("path")
        or operation.get("source_native_id") or ""
    )
    if value.endswith("_C"):
        value = value[:-2]
    if "." in value and value.startswith("/Game/"):
        value = value.split(".", 1)[0]
    return value if value.startswith("/Game/") else ""


def _unwrap(value: Any) -> Any:
    if isinstance(value, dict) and isinstance(value.get("data"), dict):
        return value["data"]
    return value


def _decode(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return value


def _restore_backup(bridge: Any, backup_asset: str, target_asset: str, timeout: float) -> dict[str, Any]:
    restore = getattr(bridge, "restore_blueprint_backup", None)
    if not backup_asset or not callable(restore):
        return {"ok": False, "status": "rollback_adapter_unavailable"}
    result = restore(backup_asset, target_asset, timeout=min(float(timeout), 60.0))
    return result if isinstance(result, dict) else {"ok": bool(result), "result": result}


__all__ = [
    "execute_unreal_procedural_reconstruction", "reconstruct_blueprint_payload",
    "reconstruct_niagara_payload",
]
