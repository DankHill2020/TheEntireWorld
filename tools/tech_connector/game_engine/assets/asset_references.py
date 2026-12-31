"""Find and rename exact references in authored assets, including dictionary keys."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, MutableMapping, Sequence

from .asset_database_service import AssetDatabase, AssetRecord
from .asset_operations_service import AssetValidationReport


def _read_ready_assets(
    database: AssetDatabase, selected: set[str] | None = None,
) -> Iterator[tuple[AssetRecord, Any]]:
    """Skip unavailable sources and binary assets for both search and rename."""
    for record in database.list_assets(status="ready"):
        if selected and record.asset_id not in selected:
            continue
        if not record.source_path.is_file():
            continue
        try:
            payload = json.loads(record.source_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        yield record, payload


def find_asset_references(database: AssetDatabase, target_name: str) -> tuple[dict[str, Any], ...]:
    target = str(target_name)
    matches = []
    for record, payload in _read_ready_assets(database):
        paths = find_reference_paths(payload, target)
        dependency_match = target in {value for value, _kind in database.dependency_edges(record.asset_id)}
        if paths or dependency_match:
            matches.append({
                "asset_id": record.asset_id, "asset_type": record.asset_type,
                "source_path": str(record.source_path), "paths": paths,
                "dependency_match": dependency_match,
            })
    return tuple(matches)


def rename_asset_references(
    database: AssetDatabase,
    old_name: str,
    new_name: str,
    *,
    asset_ids: Sequence[str],
    write_payload: Callable[[Path, Mapping[str, Any]], None],
    validate_asset: Callable[[str], AssetValidationReport],
) -> dict[str, Any]:
    """Restore the original asset bytes and dependencies if any write or validation fails."""
    old = str(old_name)
    new = str(new_name)
    if not old or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", new):
        raise ValueError("Project symbol renames require a non-empty source and identifier-safe destination.")
    selected = set(str(value) for value in asset_ids)
    checkpoints: list[tuple[Any, bytes, tuple[tuple[str, str], ...]]] = []
    changed = []
    try:
        for record, payload in _read_ready_assets(database, selected):
            rewritten, replacements = replace_references(payload, old, new)
            if not replacements:
                continue
            checkpoints.append((record, record.source_path.read_bytes(), database.dependency_edges(record.asset_id)))
            write_payload(record.source_path, rewritten)
            database.register_asset(
                record.source_path, record.asset_type, asset_id=record.asset_id,
                metadata=record.metadata, dependencies=checkpoints[-1][2],
            )
            changed.append({"asset_id": record.asset_id, "source_path": str(record.source_path),
                            "replacement_count": replacements})
        validation_errors = []
        for row in changed:
            validation = validate_asset(row["asset_id"])
            validation_errors.extend(
                f"{row['asset_id']}: {item.message}" for item in validation.issues if item.severity == "error"
            )
        if validation_errors:
            raise ValueError("Renamed project symbols failed validation: " + "; ".join(validation_errors))
    except Exception:
        for record, payload, edges in reversed(checkpoints):
            record.source_path.write_bytes(payload)
            database.register_asset(
                record.source_path, record.asset_type, asset_id=record.asset_id,
                metadata=record.metadata, dependencies=edges,
            )
        raise
    return {"old_name": old, "new_name": new, "changed_assets": changed,
            "replacement_count": sum(row["replacement_count"] for row in changed), "rolled_back": False}


def find_reference_paths(value: Any, target: str, path: str = "$") -> list[str]:
    paths: list[str] = []
    if isinstance(value, Mapping):
        for key, nested in value.items():
            child = f"{path}.{key}"
            if str(key) == target:
                paths.append(child + "#key")
            paths.extend(find_reference_paths(nested, target, child))
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            paths.extend(find_reference_paths(nested, target, f"{path}[{index}]"))
    elif isinstance(value, str) and value == target:
        paths.append(path)
    return paths


def replace_references(value: Any, old: str, new: str) -> tuple[Any, int]:
    if isinstance(value, Mapping):
        result = {}
        replacements = 0
        for key, nested in value.items():
            rewritten, count = replace_references(nested, old, new)
            output_key = new if str(key) == old else str(key)
            replacements += count + int(output_key != str(key))
            result[output_key] = rewritten
        return result, replacements
    if isinstance(value, list):
        result = []
        replacements = 0
        for nested in value:
            rewritten, count = replace_references(nested, old, new)
            result.append(rewritten)
            replacements += count
        return result, replacements
    if isinstance(value, str) and value == old:
        return new, 1
    return deepcopy(value), 0


def set_property_by_name_or_path(target: MutableMapping[str, Any], property_name: str, value: Any) -> None:
    path = [segment for segment in str(property_name).split(".") if segment]
    if not path:
        raise ValueError("Property name is required.")
    if len(path) > 1:
        current: MutableMapping[str, Any] = target
        for segment in path[:-1]:
            child = current.get(segment)
            if not isinstance(child, MutableMapping):
                raise KeyError(f"Unknown nested property path: {property_name}")
            current = child
        if path[-1] not in current:
            raise KeyError(f"Unknown property: {property_name}")
        current[path[-1]] = deepcopy(value)
        return
    name = path[0]
    matches: list[MutableMapping[str, Any]] = []

    def visit(node: MutableMapping[str, Any]) -> None:
        if name in node:
            matches.append(node)
        for child in node.values():
            if isinstance(child, MutableMapping):
                visit(child)

    visit(target)
    if not matches:
        raise KeyError(f"Unknown property: {property_name}")
    if len(matches) > 1:
        raise ValueError(f"Property '{property_name}' is ambiguous; provide its dotted path.")
    matches[0][name] = deepcopy(value)
