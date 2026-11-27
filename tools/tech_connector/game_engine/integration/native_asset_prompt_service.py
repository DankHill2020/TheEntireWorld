"""Context-aware read-only prompt operations for Tech Connector native assets."""

from __future__ import annotations

from dataclasses import asdict
from copy import deepcopy
import hashlib
from typing import Any, Mapping

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.asset_operations_service import AssetOperationsService


NATIVE_ASSET_VALIDATION_SCHEMA = "tech_connector.native_asset_validation.v1"


def validate_native_asset(
    project_root: str,
    database: AssetDatabase,
    asset_id: str,
) -> dict[str, Any]:
    """Validate identity, source data, and dependencies without modifying the asset."""
    record = database.asset(str(asset_id))
    if record is None:
        raise KeyError(f"Unknown native asset: {asset_id}")
    report = AssetOperationsService(project_root, database).validate_asset(record.asset_id)
    issues = [asdict(issue) for issue in report.issues]
    dependency_ids = list(database.dependencies(record.asset_id))
    return {
        "schema": NATIVE_ASSET_VALIDATION_SCHEMA,
        "engine": "tech_connector",
        "asset_id": record.asset_id,
        "asset_type": record.asset_type,
        "asset_path": str(record.source_path),
        "valid": bool(report.valid),
        "issue_count": len(issues),
        "issues": issues,
        "dependencies": dependency_ids,
        "dependency_count": len(dependency_ids),
        "read_only": True,
    }


def format_native_asset_validation(result: Mapping[str, Any]) -> str:
    lines = [
        "Tech Connector native asset validation",
        "",
        f"- Asset: `{result.get('asset_id') or 'unknown'}`",
        f"- Type: `{result.get('asset_type') or 'unknown'}`",
        f"- Valid: {bool(result.get('valid'))}",
        f"- Dependencies checked: {int(result.get('dependency_count') or 0)}",
        f"- Issues: {int(result.get('issue_count') or 0)}",
    ]
    for issue in result.get("issues") or []:
        row = dict(issue) if isinstance(issue, Mapping) else {"message": str(issue)}
        lines.append(
            f"- {str(row.get('severity') or 'info').upper()} `{row.get('code') or 'issue'}`: "
            f"{row.get('message') or ''}"
        )
    lines.append("- Read-only: no native asset or dependency was changed.")
    return "\n".join(lines)


def compile_native_asset(
    project_root: str,
    database: AssetDatabase,
    asset_id: str,
    *,
    target: str = "runtime",
) -> dict[str, Any]:
    """Compile an active native asset to derived data with validation evidence."""
    record = database.asset(str(asset_id))
    if record is None:
        raise KeyError(f"Unknown native asset: {asset_id}")
    if record.asset_type == "tc.gameplay_class":
        from tech_connector.game_engine.assets.gameplay_class_service import GameplayClassService

        artifact = GameplayClassService(project_root, database).compile(record.asset_id)
        diagnostics: list[dict[str, Any]] = []
        operation_count = 0
    else:
        from tech_connector.game_engine.assets.asset_graph_compile_service import AssetGraphCompileService

        receipt = AssetGraphCompileService(database).compile_asset(record.asset_id, target=target)
        artifact = receipt.artifact
        diagnostics = [asdict(item) for item in receipt.diagnostics]
        operation_count = receipt.operation_count
    return {
        "schema": "tech_connector.native_asset_compile.v1",
        "engine": "tech_connector",
        "asset_id": record.asset_id,
        "asset_type": record.asset_type,
        "target": str(target),
        "succeeded": artifact is not None and not any(row.get("severity") == "error" for row in diagnostics),
        "operation_count": operation_count,
        "diagnostics": diagnostics,
        "artifact": ({
            "key": artifact.key,
            "path": str(artifact.path),
            "source_hash": artifact.source_hash,
            "content_hash": artifact.content_hash,
        } if artifact is not None else None),
        "source_modified": False,
    }


def format_native_asset_compile(result: Mapping[str, Any]) -> str:
    lines = [
        "Tech Connector native asset compile",
        "",
        f"- Asset: `{result.get('asset_id') or 'unknown'}`",
        f"- Type: `{result.get('asset_type') or 'unknown'}`",
        f"- Target: `{result.get('target') or 'runtime'}`",
        f"- Succeeded: {bool(result.get('succeeded'))}",
        f"- Source modified: {bool(result.get('source_modified'))}",
    ]
    artifact = dict(result.get("artifact") or {})
    if artifact:
        lines.append(f"- Derived artifact: `{artifact.get('path') or artifact.get('key') or 'created'}`")
    for diagnostic in result.get("diagnostics") or []:
        row = dict(diagnostic) if isinstance(diagnostic, Mapping) else {"message": str(diagnostic)}
        lines.append(f"- {str(row.get('severity') or 'info').upper()} `{row.get('code') or 'compile'}`: {row.get('message') or ''}")
    return "\n".join(lines)


def mutate_native_asset(
    project_root: str,
    database: AssetDatabase,
    asset_id: str,
    *,
    operation: str,
    new_name: str = "",
    destination: str = "",
    replacement_asset_id: str = "",
) -> dict[str, Any]:
    """Run one recoverable native asset lifecycle operation with readback."""
    service = AssetOperationsService(project_root, database)
    before = database.asset(str(asset_id))
    if before is None:
        raise KeyError(f"Unknown native asset: {asset_id}")
    operation = str(operation or "").strip().lower()
    if operation == "rename":
        if not new_name:
            raise ValueError("A new asset name is required.")
        receipt = service.rename_asset(before.asset_id, new_name)
        affected_id = before.asset_id
    elif operation == "duplicate":
        receipt = service.duplicate_asset(before.asset_id, destination=destination or None)
        affected_id = receipt.asset_id
    elif operation == "delete":
        receipt = service.delete_asset(before.asset_id, replacement_asset_id=replacement_asset_id)
        affected_id = before.asset_id
    else:
        raise ValueError(f"Unsupported native asset operation: {operation}")
    receipt_data = receipt.to_dict() if hasattr(receipt, "to_dict") else asdict(receipt)
    after = database.asset(affected_id)
    deleted = operation == "delete"
    verified = (after is None) if deleted else bool(after and after.source_path.is_file())
    return {
        "schema": "tech_connector.native_asset_mutation.v1",
        "engine": "tech_connector",
        "operation": operation,
        "target_asset_id": before.asset_id,
        "affected_asset_id": affected_id,
        "before_path": str(before.source_path),
        "after_path": str(after.source_path) if after else "",
        "verified": verified,
        "recoverable": bool(receipt_data.get("recoverable", service.can_undo)),
        "undo_available_in_transaction": service.can_undo,
        "receipt": receipt_data,
    }


def format_native_asset_mutation(result: Mapping[str, Any]) -> str:
    lines = [
        "Tech Connector native asset operation",
        "",
        f"- Operation: `{result.get('operation') or 'unknown'}`",
        f"- Target: `{result.get('target_asset_id') or 'unknown'}`",
        f"- Verified: {bool(result.get('verified'))}",
        f"- Recoverable: {bool(result.get('recoverable'))}",
    ]
    if result.get("before_path"):
        lines.append(f"- Before: `{result.get('before_path')}`")
    if result.get("after_path"):
        lines.append(f"- After: `{result.get('after_path')}`")
    receipt = dict(result.get("receipt") or {})
    if receipt.get("trash_path"):
        lines.append(f"- Recovery copy: `{receipt.get('trash_path')}`")
    return "\n".join(lines)


def edit_native_gameplay_class(
    project_root: str,
    database: AssetDatabase,
    asset_id: str,
    *,
    operation: str,
    name: str = "",
    value_type: str = "float",
    default: Any = None,
    node_id: str = "",
    node_operation: str = "",
    parameters: Mapping[str, Any] | None = None,
    source_node: str = "",
    source_pin: str = "result",
    target_node: str = "",
    target_pin: str = "value",
) -> dict[str, Any]:
    """Atomically add a variable or function and roll back invalid edits."""
    from tech_connector.game_engine.assets.gameplay_class_service import GameplayClassService

    record = database.asset(str(asset_id))
    if record is None:
        raise KeyError(f"Unknown native asset: {asset_id}")
    if record.asset_type != "tc.gameplay_class":
        raise ValueError(f"Gameplay class editing requires tc.gameplay_class, got {record.asset_type}")
    service = GameplayClassService(project_root, database)
    before_payload = record.source_path.read_bytes()
    before_hash = hashlib.sha256(before_payload).hexdigest()
    before_edges = database.dependency_edges(record.asset_id)
    values = deepcopy(service.properties(record.asset_id))
    operation = str(operation or "").strip().lower()
    name = str(name or "").strip()
    if operation in {"add_variable", "add_function"} and not name:
        raise ValueError("A stable variable or function name is required.")
    if operation == "add_variable":
        rows = [dict(row) for row in values.get("variables") or []]
        if any(str(row.get("name") or "").casefold() == name.casefold() for row in rows):
            raise ValueError(f"Variable already exists: {name}")
        rows.append({"name": name, "type": str(value_type or "float"), "default": default, "replication": "local"})
        values["variables"] = rows
    elif operation == "add_function":
        rows = [dict(row) for row in values.get("functions") or []]
        if any(str(row.get("name") or "").casefold() == name.casefold() for row in rows):
            raise ValueError(f"Function already exists: {name}")
        rows.append({"name": name, "inputs": [], "outputs": [], "nodes": []})
        values["functions"] = rows
    elif operation == "add_node":
        node_id = str(node_id or name or "").strip()
        node_operation = str(node_operation or "").strip()
        if not node_id or not node_operation:
            raise ValueError("node_id and node_operation are required.")
        graph = deepcopy(dict(values.get("event_graph") or {}))
        rows = [dict(row) for row in graph.get("nodes") or []]
        if any(str(row.get("id") or row.get("node_id") or "").casefold() == node_id.casefold() for row in rows):
            raise ValueError(f"Graph node already exists: {node_id}")
        rows.append({
            "id": node_id,
            "operation": node_operation,
            "title": node_id,
            "parameters": deepcopy(dict(parameters or {})),
        })
        graph["nodes"] = rows
        values["event_graph"] = graph
        name = node_id
    elif operation == "connect_nodes":
        source_node = str(source_node or "").strip()
        target_node = str(target_node or "").strip()
        if not source_node or not target_node:
            raise ValueError("source_node and target_node are required.")
        graph = deepcopy(dict(values.get("event_graph") or {}))
        node_ids = {str(row.get("id") or row.get("node_id") or "") for row in graph.get("nodes") or []}
        if source_node not in node_ids or target_node not in node_ids:
            raise ValueError("Both graph nodes must already exist before they can be connected.")
        connections = [dict(row) for row in graph.get("connections") or []]
        connection = {
            "source": source_node,
            "source_pin": str(source_pin or "result"),
            "target": target_node,
            "target_pin": str(target_pin or "value"),
        }
        if connection not in connections:
            connections.append(connection)
        graph["connections"] = connections
        values["event_graph"] = graph
        name = f"{source_node}.{connection['source_pin']} -> {target_node}.{connection['target_pin']}"
    else:
        raise ValueError(f"Unsupported gameplay class edit: {operation}")
    try:
        service.update(record.asset_id, values, replace=True)
        issues = [item.to_dict() for item in service.validate(record.asset_id)]
        errors = [item for item in issues if item.get("severity") == "error"]
        if errors:
            raise ValueError("Gameplay class validation failed: " + "; ".join(str(item.get("message") or "") for item in errors))
    except Exception:
        record.source_path.write_bytes(before_payload)
        database.register_asset(
            record.source_path,
            record.asset_type,
            asset_id=record.asset_id,
            metadata=record.metadata,
            dependencies=before_edges,
        )
        raise
    after_payload = record.source_path.read_bytes()
    return {
        "schema": "tech_connector.native_gameplay_class_edit.v1",
        "engine": "tech_connector",
        "operation": operation,
        "asset_id": record.asset_id,
        "name": name,
        "value_type": str(value_type or "") if operation == "add_variable" else "",
        "before_hash": before_hash,
        "after_hash": hashlib.sha256(after_payload).hexdigest(),
        "verified": True,
        "compiled": False,
        "saved": True,
        "rollback_snapshot": True,
        "validation_issues": issues,
    }


def format_native_gameplay_class_edit(result: Mapping[str, Any]) -> str:
    noun = {
        "add_variable": "variable",
        "add_function": "function",
        "add_node": "graph node",
        "connect_nodes": "graph connection",
    }.get(str(result.get("operation") or ""), "item")
    return "\n".join([
        "Tech Connector native gameplay class edit",
        "",
        f"- Added {noun}: `{result.get('name') or 'unknown'}`",
        f"- Asset: `{result.get('asset_id') or 'unknown'}`",
        f"- Validated: {bool(result.get('verified'))}",
        f"- Rollback snapshot captured: {bool(result.get('rollback_snapshot'))}",
        "- Compile was not run automatically.",
    ])


__all__ = [
    "NATIVE_ASSET_VALIDATION_SCHEMA",
    "compile_native_asset",
    "format_native_asset_compile",
    "format_native_asset_mutation",
    "format_native_asset_validation",
    "format_native_gameplay_class_edit",
    "edit_native_gameplay_class",
    "mutate_native_asset",
    "validate_native_asset",
]
