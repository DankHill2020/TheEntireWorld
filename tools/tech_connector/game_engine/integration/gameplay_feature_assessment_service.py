"""Read-only feature assessment for Tech Connector native gameplay assets."""

from __future__ import annotations

import json
import re
from typing import Any, Mapping

from tech_connector.game_engine.assets.asset_database_service import AssetDatabase
from tech_connector.game_engine.assets.gameplay_class_service import GameplayClassService


NATIVE_FEATURE_ASSESSMENT_SCHEMA = "tech_connector.native_feature_assessment.v1"
_ABILITY_PATTERN = re.compile(r"\b(?:BP_Ability[A-Za-z0-9_]+|Ability[A-Z][A-Za-z0-9]+)\b")


def assess_native_gameplay_features(
    project_root: str,
    database: AssetDatabase,
    asset_id: str,
    *,
    feature_query: str = "",
    max_related_assets: int = 12,
) -> dict[str, Any]:
    """Trace abilities through native class inheritance and asset references."""
    service = GameplayClassService(project_root, database)
    target = database.asset(asset_id)
    if target is None:
        raise KeyError(f"Unknown native gameplay asset: {asset_id}")
    if target.asset_type != "tc.gameplay_class":
        raise ValueError(f"Native feature assessment requires a Gameplay Class, got: {target.asset_type}")

    queue: list[tuple[str, str]] = [(str(asset_id), "target")]
    queued = {str(asset_id)}
    inspected: list[dict[str, Any]] = []
    evidence: dict[str, list[dict[str, str]]] = {}
    warnings: list[str] = []

    while queue and len(inspected) < max(1, int(max_related_assets or 12)):
        current_id, relationship = queue.pop(0)
        record = database.asset(current_id)
        if record is None:
            warnings.append(f"Related native asset is unavailable: {current_id}")
            continue
        if record.asset_type != "tc.gameplay_class":
            inspected.append({
                "asset_id": current_id,
                "asset_type": record.asset_type,
                "relationship": relationship,
                "node_count": 0,
            })
            _record_ability_matches(
                evidence,
                json.dumps({"asset_id": current_id, "name": record.source_path.stem, "metadata": record.metadata}, default=str),
                asset_id=current_id,
                section="asset_reference",
            )
            continue

        values = service.properties(current_id)
        graph = dict(values.get("event_graph") or {})
        nodes = list(graph.get("nodes") or [])
        row = {
            "asset_id": current_id,
            "asset_type": record.asset_type,
            "relationship": relationship,
            "parent_asset_id": str(values.get("parent_class_id") or ""),
            "node_count": len(nodes),
            "function_count": len(values.get("functions") or []),
            "variable_count": len(values.get("variables") or []),
        }
        inspected.append(row)
        for section in ("variables", "functions", "components", "defaults"):
            _record_ability_matches(
                evidence,
                json.dumps(values.get(section) or [], default=str),
                asset_id=current_id,
                section=section,
            )
        for node in nodes:
            node_data = dict(node) if isinstance(node, Mapping) else {"value": node}
            _record_ability_matches(
                evidence,
                json.dumps(node_data, default=str),
                asset_id=current_id,
                section="event_graph",
                node=str(node_data.get("display_name") or node_data.get("node_id") or node_data.get("operation") or ""),
            )

        parent = str(values.get("parent_class_id") or "")
        if parent and parent not in queued:
            queued.add(parent)
            queue.append((parent, "parent"))
        for dependency in database.dependencies(current_id):
            if dependency not in queued:
                queued.add(dependency)
                queue.append((dependency, "referenced_asset"))

    abilities = [
        {"name": name, "evidence": rows}
        for name, rows in sorted(evidence.items(), key=lambda item: item[0].casefold())
    ]
    if not abilities:
        warnings.append("No native ability bindings were found in the bounded inheritance and reference trace.")
    return {
        "schema": NATIVE_FEATURE_ASSESSMENT_SCHEMA,
        "engine": "tech_connector",
        "asset_id": str(asset_id),
        "asset_path": str(target.source_path),
        "feature_query": str(feature_query or ""),
        "abilities": abilities,
        "ability_count": len(abilities),
        "inspected_assets": inspected,
        "read_only": True,
        "sufficient": bool(abilities),
        "warnings": warnings,
    }


def format_native_feature_assessment(result: Mapping[str, Any]) -> str:
    abilities = list(result.get("abilities") or [])
    inspected = list(result.get("inspected_assets") or [])
    lines = [
        "Tech Connector native gameplay assessment",
        "",
        f"- Asset: `{result.get('asset_id') or 'unknown'}`",
        f"- Abilities found: {len(abilities)}",
    ]
    for ability in abilities:
        row = dict(ability) if isinstance(ability, Mapping) else {"name": str(ability)}
        locations = []
        for evidence in row.get("evidence") or []:
            item = dict(evidence) if isinstance(evidence, Mapping) else {}
            location = " / ".join(
                value for value in (
                    str(item.get("asset_id") or ""),
                    str(item.get("section") or ""),
                    str(item.get("node") or ""),
                ) if value
            )
            if location and location not in locations:
                locations.append(location)
        lines.append(f"- `{row.get('name') or 'unknown'}`" + (f" - {', '.join(locations[:4])}" if locations else ""))
    if inspected:
        lines.extend(["", "Relationship trace:"])
        for row in inspected:
            item = dict(row) if isinstance(row, Mapping) else {}
            lines.append(
                f"- {item.get('relationship') or 'related'}: `{item.get('asset_id') or 'unknown'}` "
                f"({int(item.get('node_count') or 0)} nodes)"
            )
    lines.append("- Read-only: no native asset was compiled, saved, or modified.")
    for warning in result.get("warnings") or []:
        lines.append(f"- Warning: {warning}")
    return "\n".join(lines)


def _record_ability_matches(
    evidence: dict[str, list[dict[str, str]]],
    text: str,
    *,
    asset_id: str,
    section: str,
    node: str = "",
) -> None:
    for match in _ABILITY_PATTERN.findall(str(text or "")):
        # Preserve the authored spelling while deduplicating case-insensitively.
        canonical = next((name for name in evidence if name.casefold() == match.casefold()), match)
        row = {"asset_id": asset_id, "section": section, "node": node}
        evidence.setdefault(canonical, [])
        if row not in evidence[canonical]:
            evidence[canonical].append(row)


__all__ = ["NATIVE_FEATURE_ASSESSMENT_SCHEMA", "assess_native_gameplay_features", "format_native_feature_assessment"]
