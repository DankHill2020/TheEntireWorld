"""Shared producer capabilities for discovery, planning and dispatch.

Keep output selection separate from creation semantics. A reader returning
asset_id does not authorize creation or guarantee a fresh asset.
"""
from __future__ import annotations

from ._result_index import RESULTS

MCP_ROOT = "structured_content"


def structured_field(path):
    """Translate SDK and legacy envelope spellings to a path inside the MCP payload."""
    parts = path.removeprefix("result.").split(".")
    if parts[0] in {MCP_ROOT, "structuredContent", "structured_data"}:
        parts = parts[1:]
    if any(not part for part in parts):
        raise ValueError("Malformed structured output path")
    return ".".join(parts)

# Some bridges share the same entry point. Only identical signatures can
# share an output contract. A new or rebound handler needs fresh evidence.
_BY_HANDLER = {}
for (_, key), (handler, kind, fields) in RESULTS.items():
    shape = (kind, fields)
    if _BY_HANDLER.setdefault((key, handler), shape) != shape:
        raise ValueError(f"Conflicting result declarations for {handler}.{key}")


def result_contract(operation):
    contract = getattr(operation, "invocation_contract", {}) or {}
    kind, fields = _BY_HANDLER.get((getattr(operation, "key", None),
                                    getattr(operation, "function", None)), ("dynamic", ()))
    explicit = contract.get("result_fields") or ()
    inspection = getattr(operation, "inspection", {}) or {}
    readback = (inspection.get("result_params") or {}).values()
    # Explicit allowlists take precedence over incidental implementation fields.
    row = contract.get("row_inspection") or {}
    patterns = [rule["receipt"] for rule in row.get("checks", {}).values()
                if isinstance(rule, dict) and rule.get("receipt")]
    paths = list(dict.fromkeys(p.removeprefix("result.") for p in (explicit or (*readback, *fields, *patterns))))
    if paths:
        return {"result_kind": "record", "result_fields": paths}
    return {"result_kind": kind}


def _catalog_key(catalog, params):
    value = params.get(catalog.get("selector"))
    if not isinstance(value, str) or not value:
        return None
    if catalog.get("projection") == "starter_world":
        from tech_connector.game_engine.authoring.game_template_catalog import resolve_game_template
        try:
            return resolve_game_template(value, params.get("variant_id") or "").qualified_id
        except (KeyError, ValueError):
            return None
    return value if not any(params.get(key) for key in catalog.get("companions", ())) else None


def selected_effect(contract, params):
    """Describe only the selected catalog row, never the surrounding options."""
    catalog = contract.get("planning_catalog") or {}
    return (catalog.get("effects") or {}).get(_catalog_key(catalog, params))


def selected_projection(contract, params):
    """Project only deterministic built-in state. No host calls, writes or invented asset IDs."""
    catalog = contract.get("planning_catalog") or {}
    if catalog.get("projection") != "starter_world" or not selected_effect(contract, params):
        return {}
    from tech_connector.game_engine.authoring.game_template_service import (
        resolve_game_template, resolve_game_quality_profile, _runtime_world)
    recipe = resolve_game_template(_catalog_key(catalog, params))
    style = params.get("visual_style") or recipe.default_visual_style
    if not isinstance(style, str):
        return {}
    try:
        quality = resolve_game_quality_profile(params.get("quality_profile") or "", style)
    except (ValueError, KeyError):
        return {}
    world = _runtime_world(recipe, style, "", None, quality)
    from tech_connector.game_engine.authoring.playable_level_service import PROTOTYPE_GRAPH_SIGNATURES
    def graph_row(node):
        row = {k:node[k] for k in ("node_id","operation") if k in node}
        signature = PROTOTYPE_GRAPH_SIGNATURES.get(node.get("operation"))
        if signature:
            names = signature.replace("[","").replace("]","").split()
            row["inputs"] = dict(zip(names, node.get("arguments", ())))
        return row
    return {
        # Effective defaults from tc_player_build_service._entity_records.
        "entities": [{"position":[0.0]*3, "rotation":[0.0]*3, "scale":[1.0]*3,
                      **{k:e[k] for k in ("name","role") if k in e},
                      **{k:v for k,v in e.get("transform", {}).items() if k in ("position","rotation","scale")}}
                     for e in world["entities"]],
        **{phase: [graph_row(node) for node in world.get(phase, ())]
           for phase in ("tick","begin_play")},
    }


def link_state(kind, fields, path):
    if path == "$" and kind in {"array", "scalar", "mapping", "dynamic"}:
        return "declared"
    if path in fields and "{index}" not in path:
        return "declared"
    for field in fields:
        if "{index}" in field:
            parts = path.split(".")
            pattern = field.split(".")
            if len(parts) == len(pattern) and all(
                    (value.isascii() and value.isdigit()) if name == "{index}" else value == name
                    for name, value in zip(pattern, parts)):
                return "declared"
    if fields or kind in ("record", "delegated", "scalar"):
        return "unsupported"
    if kind == "array" and not (path.split(".")[0].isascii() and path.split(".")[0].isdigit()):
        return "unsupported"
    return "inspect"
