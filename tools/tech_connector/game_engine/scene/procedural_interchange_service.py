"""Preserve application-specific procedural evidence and plan reconstruction."""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from tech_connector.game_engine.authoring.procedural_generation_service import (
    PROCEDURAL_OPERATIONS,
    ProceduralGraph,
    ProceduralGraphCooker,
)


PROCEDURAL_INTERCHANGE_SCHEMA = "tech_connector.procedural_interchange.v1"

_PROVIDER_HOOKS: dict[str, dict[str, str]] = {
    "maya": {
        "construction_history": "maya.history.reconstruct",
        "node_graph": "maya.dependency_graph.reconstruct",
        "shader_graph": "maya.shading_network.reconstruct",
    },
    "blender": {
        "modifiers": "blender.modifier_stack.reconstruct",
        "geometry_nodes": "blender.geometry_nodes.reconstruct",
        "node_tree": "blender.node_tree.reconstruct",
        "shader_graph": "blender.shader_nodes.reconstruct",
    },
    "houdini": {
        "houdini_asset": "houdini.hda.reconstruct",
        "digital_asset": "houdini.hda.reconstruct",
        "node_graph": "houdini.network.reconstruct",
        "procedural": "houdini.network.reconstruct",
    },
    "unreal": {
        "blueprint": "unreal.blueprint.reconstruct",
        "niagara": "unreal.niagara.reconstruct",
        "shader_graph": "unreal.material_graph.reconstruct",
        "node_graph": "unreal.graph.reconstruct",
    },
    "unity": {
        "components": "unity.component_graph.reconstruct",
        "shader_graph": "unity.shader_graph.reconstruct",
        "visual_scripting": "unity.visual_scripting.reconstruct",
    },
    "3dsmax": {
        "modifiers": "3dsmax.modifier_stack.reconstruct",
        "controller_graph": "3dsmax.controller_graph.reconstruct",
    },
    "motionbuilder": {
        "constraints": "motionbuilder.constraints.reconstruct",
        "relation_graph": "motionbuilder.relation_graph.reconstruct",
    },
}

_FEATURE_KEYS = frozenset(
    key for hooks in _PROVIDER_HOOKS.values() for key in hooks
) | frozenset({
    "modifier", "history", "generator", "procedural", "node_graph",
    "node_tree", "shader_graph", "geometry_nodes", "blueprint", "niagara",
})


def capture_procedural_interchange(
    source_packet: dict[str, Any],
    *,
    provider: str,
    max_entries: int = 512,
    max_depth: int = 16,
) -> dict[str, Any]:
    """Capture bounded native graph fragments without evaluating or rewriting them."""
    provider_key = str(provider or "").strip().lower().split(":", 1)[0]
    if provider_key == "max":
        provider_key = "3dsmax"
    hooks = _PROVIDER_HOOKS.get(provider_key, {})
    entries: list[dict[str, Any]] = []
    pending: list[tuple[str, Any, int, str]] = [("", source_packet, 0, "")]
    while pending and len(entries) < max(0, int(max_entries)):
        path, current, depth, inherited_owner = pending.pop()
        if depth > max(1, int(max_depth)):
            continue
        if isinstance(current, dict):
            owner = str(current.get("native_id") or current.get("id") or inherited_owner)
            for key, child in current.items():
                key_text = str(key)
                child_path = f"{path}.{key_text}" if path else key_text
                normalized_key = key_text.casefold()
                if normalized_key in _FEATURE_KEYS and _has_content(child):
                    hook = hooks.get(normalized_key, "")
                    if normalized_key == "niagara" and isinstance(child, list):
                        payload_rows = list(enumerate(child))
                    elif normalized_key == "blueprint" and isinstance(child, dict) and isinstance(child.get("graphs"), list):
                        payload_rows = [
                            (index, {
                                "asset_path": child.get("asset_path"),
                                "generated_class_path": child.get("generated_class_path"),
                                "capture_errors": copy.deepcopy(child.get("capture_errors") or []),
                                "variables": copy.deepcopy(child.get("variables") or []),
                                "graph": copy.deepcopy(graph),
                            })
                            for index, graph in enumerate(child.get("graphs") or []) if isinstance(graph, dict)
                        ] or [(None, child)]
                    else:
                        payload_rows = [(None, child)]
                    for payload_index, payload_value in payload_rows:
                        payload_path = f"{child_path}[{payload_index}]" if payload_index is not None else child_path
                        entries.append({
                            "path": payload_path,
                            "feature": normalized_key,
                            "source_native_id": owner,
                            "native_payload": copy.deepcopy(payload_value),
                            "portable_graph": build_portable_procedural_graph(payload_value, name=payload_path),
                            "reconstruction_hook": hook,
                            "reconstruction_state": "registered" if hook else "source_only",
                        })
                        if len(entries) >= max_entries:
                            break
                    if len(entries) >= max_entries:
                        break
                if isinstance(child, dict):
                    pending.append((child_path, child, depth + 1, owner))
                elif isinstance(child, list) and child and isinstance(child[0], dict):
                    pending.extend(
                        (f"{child_path}[{index}]", item, depth + 1, owner)
                        for index, item in enumerate(child[:256])
                    )
    return {
        "schema": PROCEDURAL_INTERCHANGE_SCHEMA,
        "source_provider": provider_key,
        "entries": entries,
        "entry_count": len(entries),
        "registered_hook_count": sum(1 for item in entries if item["reconstruction_hook"]),
        "truncated": bool(pending),
        "mutation_policy": "plan_only_until_explicit_writeback_approval",
    }


def procedural_reconstruction_plan(
    interchange: dict[str, Any],
    *,
    target_provider: str,
) -> dict[str, Any]:
    """Choose native reconstruction or evaluated/source-reference fallback per feature."""
    target = str(target_provider or "").strip().lower().split(":", 1)[0]
    if target == "max":
        target = "3dsmax"
    target_hooks = _PROVIDER_HOOKS.get(target, {})
    operations: list[dict[str, Any]] = []
    for entry in interchange.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        feature = str(entry.get("feature") or "")
        hook = str(target_hooks.get(feature) or "")
        portable_graph = copy.deepcopy(entry.get("portable_graph"))
        strategy = (
            "native_reconstruction" if hook else
            "portable_tc_evaluation" if portable_graph else
            "evaluated_bake_or_source_reference"
        )
        operations.append({
            "source_path": str(entry.get("path") or ""),
            "source_native_id": str(entry.get("source_native_id") or ""),
            "feature": feature,
            "target_provider": target,
            "strategy": strategy,
            "hook": hook,
            "source_payload_available": "native_payload" in entry,
            "native_payload": copy.deepcopy(entry.get("native_payload")),
            "portable_graph": portable_graph,
        })
    return {
        "schema": "tech_connector.procedural_reconstruction_plan.v1",
        "source_provider": str(interchange.get("source_provider") or ""),
        "target_provider": target,
        "operations": operations,
        "native_reconstruction_count": sum(
            1 for operation in operations if operation["strategy"] == "native_reconstruction"
        ),
        "fallback_count": sum(
            1 for operation in operations if operation["strategy"] != "native_reconstruction"
        ),
        "portable_evaluation_count": sum(
            1 for operation in operations if operation["strategy"] == "portable_tc_evaluation"
        ),
        "approved": False,
    }


def execute_procedural_reconstruction(
    plan: dict[str, Any],
    hook_adapters: dict[str, Any],
    *,
    approved: bool,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Invoke registered host hooks only after explicit mutation approval."""
    operations = [
        operation for operation in plan.get("operations") or []
        if isinstance(operation, dict) and operation.get("strategy") in {"native_reconstruction", "portable_tc_evaluation"}
    ]
    if not approved:
        return {"ok": False, "status": "approval_required", "mutated": False}
    missing = sorted({
        str(operation.get("hook") or "") for operation in operations
        if operation.get("strategy") == "native_reconstruction"
        and not callable(hook_adapters.get(str(operation.get("hook") or "")))
    })
    if missing:
        return {
            "ok": False,
            "status": "adapter_unavailable",
            "mutated": False,
            "missing_hooks": missing,
        }
    if dry_run:
        return {
            "ok": True,
            "status": "dry_run",
            "mutated": False,
            "operation_count": len(operations),
        }
    results = []
    failures = []
    for operation in operations:
        if operation.get("strategy") == "portable_tc_evaluation":
            graph = ProceduralGraph.from_dict(dict(operation.get("portable_graph") or {}))
            result = ProceduralGraphCooker().cook(graph)
            portable_result = result.to_dict()
            portable_result["strategy"] = "portable_tc_evaluation"
            results.append(portable_result)
            continue
        hook = str(operation.get("hook") or "")
        result = hook_adapters[hook](copy.deepcopy(operation))
        results.append(result)
        if isinstance(result, dict) and result.get("ok") is False:
            failures.append({"hook": hook, "result": result})
        elif isinstance(result, tuple) and result and result[0] is False:
            failures.append({"hook": hook, "result": result[1] if len(result) > 1 else None})
    return {
        "ok": not failures,
        "status": "applied" if not failures else "apply_failed",
        "mutated": any(operation.get("strategy") == "native_reconstruction" for operation in operations),
        "operation_count": len(operations),
        "results": results,
        "failures": failures,
    }


def provider_reconstruction_hooks(provider: str) -> dict[str, str]:
    key = str(provider or "").strip().lower().split(":", 1)[0]
    return dict(_PROVIDER_HOOKS.get("3dsmax" if key == "max" else key, {}))


def build_portable_procedural_graph(payload: Any, *, name: str = "Imported Procedural Graph") -> dict[str, Any] | None:
    """Translate the portable subset of a native node payload into TC's evaluator vocabulary."""
    if not isinstance(payload, dict):
        return None
    rows = payload.get("nodes")
    if not isinstance(rows, list) or not rows:
        return None
    normalized: list[dict[str, Any]] = []
    aliases: dict[str, str] = {}
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            return None
        node_id = str(row.get("node_id") or row.get("id") or row.get("name") or f"node_{index}")
        raw_operation = str(row.get("operation") or row.get("type") or "").split(".")[-1].lower().replace(" ", "_")
        operation = _PORTABLE_OPERATION_ALIASES.get(raw_operation, raw_operation)
        if operation not in PROCEDURAL_OPERATIONS:
            return None
        aliases[str(row.get("id") or node_id)] = node_id
        normalized.append({
            "node_id": node_id,
            "operation": operation,
            "inputs": [str(item) for item in row.get("inputs") or []],
            "parameters": copy.deepcopy(row.get("parameters") or row.get("properties") or {}),
            "enabled": bool(row.get("enabled", True)),
            "label": str(row.get("label") or row.get("name") or node_id),
            "x": float(row.get("x", 0.0) or 0.0),
            "y": float(row.get("y", 0.0) or 0.0),
        })
    for edge in payload.get("connections") or []:
        if not isinstance(edge, dict):
            continue
        source = aliases.get(str(edge.get("source") or edge.get("from") or ""), str(edge.get("source") or edge.get("from") or ""))
        target = aliases.get(str(edge.get("target") or edge.get("to") or ""), str(edge.get("target") or edge.get("to") or ""))
        for row in normalized:
            if row["node_id"] == target and source and source not in row["inputs"]:
                row["inputs"].append(source)
    for row in normalized:
        row["inputs"] = [aliases.get(item, item) for item in row["inputs"]]
    digest = hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    graph = {
        "schema": "tc.procedural_graph.v1",
        "name": str(name),
        "graph_id": f"imported_{digest[:16]}",
        "seed": int(payload.get("seed", 0) or 0),
        "nodes": normalized,
        "output_node": str(payload.get("output_node") or normalized[-1]["node_id"]),
        "metadata": {"source_graph_sha256": digest, "translation": "portable_exact_subset"},
    }
    try:
        if ProceduralGraph.from_dict(graph).validate():
            return None
    except (TypeError, ValueError, KeyError):
        return None
    return graph


_PORTABLE_OPERATION_ALIASES = {
    "grid": "grid_points", "scatter": "scatter_bounds", "transform": "transform_points",
    "instance": "instance_on_points", "cube": "mesh_cube", "uvsphere": "mesh_uv_sphere",
    "sphere": "mesh_uv_sphere", "joingeometry": "mesh_join", "triangulate": "mesh_triangulate",
    "subdivide": "mesh_subdivide", "bevel": "mesh_bevel_edges", "extrude": "mesh_extrude_faces",
}


def _has_content(value: Any) -> bool:
    if value is None or value == "":
        return False
    if isinstance(value, (list, tuple, dict, set)):
        return bool(value)
    return True
